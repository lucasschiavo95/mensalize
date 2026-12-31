import logging

from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, render
from django.utils import timezone
from django.utils.cache import patch_vary_headers
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_GET, require_POST

from apps.alunos.busca import normalizar
from apps.organizacoes.decorators import requer_organizacao
from apps.organizacoes.paginacao import paginar

from .forms import CobrancaForm
from .gateways.base import GatewayErro, PixNaoConfigurado
from .models import Cobranca
from .services import (
    SO_EDITA_PENDENTE,
    BaixaInvalida,
    cancelar_cobranca,
    criar_pix,
    dar_baixa_manual,
    desfazer_baixa,
    editar_cobranca,
    proxima_a_sair,
    reabrir_cobranca,
)
from .whatsapp import por_link_whatsapp

logger = logging.getLogger(__name__)

# ?status= -> rótulo. "vencidas" não é um status: é pendente com a data passada
FILTROS = (
    ("", "Todas"),
    ("pendente", "Pendentes"),
    ("vencidas", "Vencidas"),
    ("paga", "Pagas"),
    ("cancelada", "Canceladas"),
)


@requer_organizacao
def cobrancas_lista(request):
    cobrancas = (
        Cobranca.objects.da(request.organizacao)
        .select_related("matricula__aluno", "matricula__plano")
        .prefetch_related("notificacoes")
        .order_by("-vencimento", "matricula__aluno__nome", "pk")
    )
    busca = request.GET.get("q", "").strip()
    if busca:
        cobrancas = cobrancas.filter(matricula__aluno__nome_busca__contains=normalizar(busca))
    total_vencidas = cobrancas.vencidas().count()
    status = request.GET.get("status", "")
    if status == "vencidas":
        cobrancas = cobrancas.vencidas().order_by("vencimento", "matricula__aluno__nome", "pk")  # a mais antiga antes
    elif status in Cobranca.Status.values:
        cobrancas = cobrancas.filter(status=status)
    cobrancas = paginar(request, cobrancas)
    por_link_whatsapp(request, cobrancas)
    contexto = {
        "cobrancas": cobrancas,
        "status": status,
        "busca": busca,
        "filtros": FILTROS,
        "total_vencidas": total_vencidas,
        "comecando": not (cobrancas or busca or status),  # nenhuma cobrança ainda: busca e filtros só atrapalham
    }
    if not cobrancas and not busca and status in ("", Cobranca.Status.PENDENTE):
        contexto["proxima"] = proxima_a_sair(request.organizacao)
    template = "financeiro/_lista_cobrancas.html" if request.htmx else "financeiro/cobrancas.html"
    resposta = render(request, template, contexto)
    # A busca põe o próprio endereço na barra: ao voltar, o navegador não pode mostrar só o pedaço
    patch_vary_headers(resposta, ["HX-Request"])
    return resposta


def _linha(request, cobranca, aviso="", passo="", form=None):
    """Renderiza a linha de uma cobrança (usada pelas ações via HTMX).

    passo: "forma" pergunta como e quando foi recebido (antes da baixa); "editar" abre o
    formulário de correção. O template só atende em cobrança pendente."""
    por_link_whatsapp(request, [cobranca])
    dados = request.POST if request.method == "POST" else request.GET
    contexto = "aluno" if dados.get("contexto") == "aluno" else ""
    return render(
        request,
        "financeiro/_linha_cobranca.html",
        {
            "c": cobranca,
            "contexto": contexto,
            "aviso": aviso,
            "passo": passo,
            "form": form,
            "hoje": timezone.localdate(),
        },
    )


def _cobranca_da_org(request, pk):
    return get_object_or_404(
        Cobranca.objects.da(request.organizacao).select_related("matricula__aluno", "matricula__plano"), pk=pk
    )


@require_GET
@requer_organizacao
def cobranca_linha(request, pk):
    """A linha de novo, com o passo pedido em ?escolher= (veja _linha)."""
    cobranca = _cobranca_da_org(request, pk)
    passo = request.GET.get("escolher", "")
    form = CobrancaForm(cobranca=cobranca) if passo == "editar" else None
    return _linha(request, cobranca, passo=passo, form=form)


def _acao_na_linha(request, pk, acao, *args, se_recusar=""):
    """Executa a ação do serviço e devolve a linha com a situação atual. O aviso é o que a
    ação devolveu ou o motivo da recusa (ex.: outra aba já deu baixa, ou o Pix caiu antes).

    se_recusar: passo que fica aberto na recusa, para corrigir sem recomeçar (veja _linha)."""
    cobranca = _cobranca_da_org(request, pk)
    passo = ""
    try:
        aviso = acao(cobranca, *args)
    except (BaixaInvalida, GatewayErro) as e:
        aviso, passo = str(e), se_recusar
    cobranca.refresh_from_db()
    return _linha(request, cobranca, aviso, passo=passo)


@require_POST
@requer_organizacao
def cobranca_baixa(request, pk):
    forma = request.POST.get("forma", Cobranca.FormaPagamento.DINHEIRO)
    if forma not in Cobranca.FormaPagamento.values:
        return HttpResponseBadRequest("Forma de pagamento inválida.")
    try:
        recebido_em = parse_date(request.POST.get("recebido_em", ""))
        invalida = recebido_em is None and bool(request.POST.get("recebido_em"))
    except ValueError:  # formato certo, dia que não existe (30/02)
        invalida = True
    if invalida:
        return _linha(request, _cobranca_da_org(request, pk), "Confira a data do pagamento.", passo="forma")
    return _acao_na_linha(request, pk, dar_baixa_manual, forma, recebido_em, se_recusar="forma")


@require_POST
@requer_organizacao
def cobranca_desfazer_baixa(request, pk):
    return _acao_na_linha(request, pk, desfazer_baixa)


@require_POST
@requer_organizacao
def cobranca_cancelar(request, pk):
    return _acao_na_linha(request, pk, cancelar_cobranca)


@require_POST
@requer_organizacao
def cobranca_reabrir(request, pk):
    return _acao_na_linha(request, pk, reabrir_cobranca)


@require_POST
@requer_organizacao
def cobranca_editar(request, pk):
    cobranca = _cobranca_da_org(request, pk)
    if cobranca.status != Cobranca.Status.PENDENTE:  # antes dos erros do formulário, que nem apareceria
        return _linha(request, cobranca, SO_EDITA_PENDENTE)
    form = CobrancaForm(request.POST, cobranca=cobranca)
    if not form.is_valid():
        return _linha(request, cobranca, passo="editar", form=form)
    return _acao_na_linha(request, pk, editar_cobranca, form.valor_centavos, form.cleaned_data["vencimento"])


def pagar(request, token):
    """Página pública que o aluno/responsável abre para pagar."""
    cobranca = get_object_or_404(
        Cobranca.objects.select_related("matricula__aluno", "organizacao"), token_publico=token
    )
    sem_pix = erro_pix = False
    if cobranca.status == Cobranca.Status.PENDENTE and not cobranca.pix_valido:
        # Gera (ou regenera, se expirou) o Pix na hora em que a pessoa abre a página
        try:
            cobranca = criar_pix(cobranca.pk)
        except PixNaoConfigurado:
            sem_pix = True
        except GatewayErro as e:
            # O motivo (ex.: falta o e-mail do aluno) é para quem cobra, não para quem paga
            logger.warning("Pix da cobrança %s não gerado na página de pagamento: %s", cobranca.pk, e)
            erro_pix = True
    return render(request, "financeiro/pagar.html", {"c": cobranca, "sem_pix": sem_pix, "erro_pix": erro_pix})


def pagar_situacao(request, token):
    """Consultada pela página de pagamento a cada poucos segundos. Enquanto a cobrança
    está pendente, responde 204 (o htmx não troca nada); paga ou cancelada, manda o aviso."""
    cobranca = get_object_or_404(Cobranca.objects.only("status"), token_publico=token)
    if cobranca.status == Cobranca.Status.PENDENTE:
        return HttpResponse(status=204)
    return render(request, "financeiro/_pagar_situacao.html", {"c": cobranca})
