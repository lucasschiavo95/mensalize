import logging
from urllib.parse import quote

from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_GET, require_POST

from apps.organizacoes.decorators import requer_organizacao
from apps.organizacoes.paginacao import paginar

from .gateways.base import GatewayErro, PixNaoConfigurado
from .models import Cobranca, ContaMercadoPago
from .services import BaixaInvalida, cancelar_cobranca, criar_pix, dar_baixa_manual, desfazer_baixa
from .templatetags.dinheiro import reais

logger = logging.getLogger(__name__)


@requer_organizacao
def cobrancas_lista(request):
    cobrancas = (
        Cobranca.objects.da(request.organizacao)
        .select_related("matricula__aluno", "matricula__plano")
        .prefetch_related("notificacoes")
        .order_by("-vencimento", "matricula__aluno__nome", "pk")
    )
    status = request.GET.get("status", "")
    hoje = timezone.localdate()
    if status == "vencidas":
        cobrancas = cobrancas.filter(status=Cobranca.Status.PENDENTE, vencimento__lt=hoje)
    elif status in Cobranca.Status.values:
        cobrancas = cobrancas.filter(status=status)
    cobrancas = paginar(request, cobrancas)
    com_pix = tem_pix(request.organizacao)
    for c in cobrancas:
        c.link_whatsapp = _link_whatsapp(request, c, com_pix)
    return render(request, "financeiro/cobrancas.html", {"cobrancas": cobrancas, "status": status})


def _linha(request, cobranca, erro="", escolher_forma=False):
    """Renderiza a linha de uma cobrança (usada pelas ações via HTMX)."""
    cobranca.link_whatsapp = _link_whatsapp(request, cobranca, tem_pix(request.organizacao))
    dados = request.POST if request.method == "POST" else request.GET
    contexto = "aluno" if dados.get("contexto") == "aluno" else ""
    return render(
        request,
        "financeiro/_linha_cobranca.html",
        {"c": cobranca, "contexto": contexto, "erro": erro, "escolher_forma": escolher_forma},
    )


def _cobranca_da_org(request, pk):
    return get_object_or_404(
        Cobranca.objects.da(request.organizacao).select_related("matricula__aluno", "matricula__plano"), pk=pk
    )


@require_GET
@requer_organizacao
def cobranca_linha(request, pk):
    """A linha de novo; com ?escolher=forma, pergunta como foi recebido (passo antes da baixa)."""
    cobranca = _cobranca_da_org(request, pk)
    # O template só pergunta em cobrança pendente
    return _linha(request, cobranca, escolher_forma=request.GET.get("escolher") == "forma")


@require_POST
@requer_organizacao
def cobranca_baixa(request, pk):
    cobranca = _cobranca_da_org(request, pk)
    forma = request.POST.get("forma", Cobranca.FormaPagamento.DINHEIRO)
    if forma not in Cobranca.FormaPagamento.values:
        return HttpResponseBadRequest("Forma de pagamento inválida.")
    aviso = ""
    try:
        aviso = dar_baixa_manual(cobranca, forma)
    except BaixaInvalida as e:
        # Já paga ou cancelada (ex.: outra aba, ou o Pix caiu antes): mostra a situação atual
        aviso = str(e)
    cobranca.refresh_from_db()
    return _linha(request, cobranca, aviso)


@require_POST
@requer_organizacao
def cobranca_desfazer_baixa(request, pk):
    cobranca = _cobranca_da_org(request, pk)
    erro = ""
    try:
        desfazer_baixa(cobranca)
    except BaixaInvalida as e:
        erro = str(e)
    cobranca.refresh_from_db()
    return _linha(request, cobranca, erro)


@require_POST
@requer_organizacao
def cobranca_cancelar(request, pk):
    cobranca = _cobranca_da_org(request, pk)
    erro = ""
    try:
        cancelar_cobranca(cobranca)
    except (BaixaInvalida, GatewayErro) as e:
        erro = str(e)
    cobranca.refresh_from_db()
    return _linha(request, cobranca, erro)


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


def tem_pix(organizacao):
    """O negócio conectou o Mercado Pago (as cobranças saem com Pix)."""
    return ContaMercadoPago.objects.filter(organizacao=organizacao).exists()


def _link_whatsapp(request, c, com_pix):
    telefone = "".join(ch for ch in c.matricula.aluno.telefone_cobranca if ch.isdigit())
    if not telefone:
        return ""
    if not telefone.startswith("55"):
        telefone = "55" + telefone
    texto = f"Olá! A mensalidade de {c.matricula.aluno.nome} ({reais(c.valor_centavos)}) "
    texto += "venceu" if c.vencida else "vence"
    texto += f" em {c.vencimento:%d/%m}."
    if com_pix:
        texto += " Para pagar via Pix: " + request.build_absolute_uri(reverse("pagar", args=[c.token_publico]))
    else:
        # Sem Pix, a página só diria para combinar o pagamento: melhor não mandar link
        texto += " Qualquer dúvida, é só responder esta mensagem."
    return f"https://wa.me/{telefone}?text={quote(texto)}"
