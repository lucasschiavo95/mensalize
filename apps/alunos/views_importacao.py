"""Telas de importar alunos (colar a lista, conferir, importar, desfazer). A leitura da lista fica em importacao.py."""

from datetime import datetime, timedelta

from django.contrib import messages
from django.core.cache import cache
from django.db.models import Q
from django.shortcuts import redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.financeiro.models import Cobranca
from apps.financeiro.services import gerar_cobrancas, primeiro_vencimento, quando_gera
from apps.organizacoes.decorators import requer_organizacao

from . import importacao
from .forms import ImportarForm, primeira_matricula_form
from .models import Aluno, Matricula

TRAVA_IMPORTACAO = 10 * 60  # segundos
PRAZO_DESFAZER = timedelta(hours=24)


@requer_organizacao
def alunos_importar(request):
    """Cola a lista, confere a prévia e só então importa. Sem estado guardado entre os
    passos: a importação relê a lista e confere que é a mesma que estava na prévia."""
    org = request.organizacao
    form = ImportarForm(request.POST or None)
    matricula_form = primeira_matricula_form(request.POST or None, org)
    linhas, conferido, lista_mudou = None, "", False
    if request.method == "POST" and form.is_valid() and (matricula_form is None or matricula_form.is_valid()):
        plano = matricula_form.cleaned_data["plano"] if matricula_form else None
        dia = matricula_form.cleaned_data["dia_vencimento"] if plano else None
        lista = form.cleaned_data["lista"]
        linhas = importacao.ler_lista(lista, Aluno.objects.da(org).values_list("nome", flat=True))
        conferido = importacao.conferencia(lista, plano.pk if plano else "", dia or "")
        if request.POST.get("acao") == "importar":
            if request.POST.get("conferido") == conferido:
                # Trava contra clique duplo (ou duas abas): o segundo envio da mesma lista não
                # importa de novo. No banco, o add espera o primeiro terminar; se ele falhar,
                # a trava some junto (a requisição inteira é uma transação).
                if not cache.add(_chave_importacao(org, conferido), True, timeout=TRAVA_IMPORTACAO):
                    messages.info(request, "Esta lista já foi importada.")
                    return redirect("alunos_lista")
                return _importar(request, linhas, plano, dia, conferido)
            lista_mudou = True
    entram = sum(1 for linha in linhas if linha.entra) if linhas else 0
    contexto = {
        "form": form,
        "matricula_form": matricula_form,
        "linhas": linhas,
        "grupos": [
            ([linha for linha in linhas or () if not linha.entra], "Ficam de fora"),
            ([linha for linha in linhas or () if linha.entra], "Entram"),
        ],
        "entram": entram,
        "fora": len(linhas) - entram if linhas else 0,
        "conferido": conferido,
        "lista_mudou": lista_mudou,
    }
    return render(request, "alunos/importar.html", contexto)


def _chave_importacao(org, conferido):
    return f"importacao:{org.pk}:{conferido}"


def _ultima_importacao(request):
    """A última importação desta sessão, se ainda dá para desfazer: {"ids", "conferido", ...}."""
    dados = request.session.get("ultima_importacao")
    if not dados or dados.get("org") != request.organizacao.pk:
        return None
    if timezone.now() - datetime.fromisoformat(dados["quando"]) > PRAZO_DESFAZER:
        return None
    return dados


def importacao_recente(request):
    """Para o aviso com o botão "Desfazer" na lista de alunos."""
    dados = _ultima_importacao(request)
    if dados is None:
        return None
    return {**dados, "restantes": Aluno.objects.da(request.organizacao).filter(pk__in=dados["ids"]).count()}


def _plural(n, singular, plural):
    return f"{n} {singular if n == 1 else plural}"


def _importar(request, linhas, plano, dia, conferido):
    org = request.organizacao
    hoje = timezone.localdate()
    criados, matriculas, ids = 0, [], []
    for linha in linhas:
        if not linha.entra:
            continue
        aluno = Aluno.objects.create(organizacao=org, nome=linha.nome, telefone=linha.telefone, email=linha.email)
        criados += 1
        ids.append(aluno.pk)
        if plano:
            matriculas.append(
                Matricula.objects.create(organizacao=org, aluno=aluno, plano=plano, dia_vencimento=dia, inicio=hoje).pk
            )
    fora = len(linhas) - criados
    if not criados:
        messages.info(request, "Nenhum aluno importado: todas as linhas têm problema.")
        return redirect("alunos_importar")
    texto = _plural(criados, "aluno importado.", "alunos importados.")
    if matriculas:
        gerar_cobrancas(matriculas=Matricula.objects.filter(pk__in=matriculas))
        vencimento = primeiro_vencimento(Matricula.objects.get(pk=matriculas[0]))
        texto += f" Matrícula em {plano}, vencimento dia {dia}: as primeiras cobranças (vencem {vencimento:%d/%m}) "
        if Cobranca.objects.filter(matricula_id__in=matriculas).exists():
            texto += "já estão em Cobranças, prontas para mandar."
        else:
            texto += f"aparecem em Cobranças em {quando_gera(vencimento):%d/%m}."
    if fora:
        texto += " " + _plural(fora, "linha com problema ficou de fora.", "linhas com problema ficaram de fora.")
    messages.success(request, texto)
    request.session["ultima_importacao"] = {
        "org": org.pk,
        "ids": ids,
        "conferido": conferido,
        "quando": timezone.now().isoformat(),
    }
    return redirect("alunos_lista")


@require_POST
@requer_organizacao
def alunos_importar_desfazer(request):
    """Apaga os alunos da última importação, enquanto nada deles foi pago nem tem Pix."""
    dados = _ultima_importacao(request)
    alunos = Aluno.objects.da(request.organizacao).filter(pk__in=dados["ids"]) if dados else Aluno.objects.none()
    if not alunos.exists():
        request.session.pop("ultima_importacao", None)
        messages.info(request, "Não há importação para desfazer.")
        return redirect("alunos_lista")
    cobrancas = Cobranca.objects.filter(matricula__aluno__in=alunos)
    if cobrancas.filter(Q(status=Cobranca.Status.PAGA) | ~Q(gateway_id="") | ~Q(pix_copia_cola="")).exists():
        request.session.pop("ultima_importacao", None)
        messages.error(
            request,
            "Não dá mais para desfazer a importação: já há cobrança paga ou Pix gerado para alunos dela. "
            "Para tirar alguém da lista, desative o aluno na ficha dele.",
        )
        return redirect("alunos_lista")
    n = alunos.count()
    cobrancas.delete()  # os lembretes enviados (Notificacao) vão junto
    Matricula.objects.filter(aluno__in=alunos).delete()
    alunos.delete()
    cache.delete(_chave_importacao(request.organizacao, dados["conferido"]))
    request.session.pop("ultima_importacao", None)
    messages.success(request, "Importação desfeita: " + _plural(n, "aluno removido.", "alunos removidos."))
    return redirect("alunos_importar")
