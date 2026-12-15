from urllib.parse import quote

from django.http import HttpResponseBadRequest
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.organizacoes.decorators import requer_organizacao

from .gateways.base import GatewayErro
from .models import Cobranca
from .services import BaixaInvalida, criar_pix, dar_baixa_manual
from .templatetags.dinheiro import reais


@requer_organizacao
def cobrancas_lista(request):
    cobrancas = Cobranca.objects.da(request.organizacao).select_related("matricula__aluno", "matricula__plano")
    status = request.GET.get("status", "")
    hoje = timezone.localdate()
    if status == "vencidas":
        cobrancas = cobrancas.filter(status=Cobranca.Status.PENDENTE, vencimento__lt=hoje)
    elif status in Cobranca.Status.values:
        cobrancas = cobrancas.filter(status=status)
    for c in cobrancas:
        c.link_whatsapp = _link_whatsapp(request, c)
    return render(request, "financeiro/cobrancas.html", {"cobrancas": cobrancas, "status": status})


@require_POST
@requer_organizacao
def cobranca_baixa(request, pk):
    cobranca = get_object_or_404(Cobranca.objects.da(request.organizacao), pk=pk)
    forma = request.POST.get("forma", Cobranca.FormaPagamento.DINHEIRO)
    if forma not in Cobranca.FormaPagamento.values:
        return HttpResponseBadRequest("Forma de pagamento inválida.")
    try:
        dar_baixa_manual(cobranca, forma)
    except BaixaInvalida:
        # Já paga ou cancelada (ex.: outra aba, ou o Pix caiu antes): mostra a situação atual
        cobranca.refresh_from_db()
    cobranca.link_whatsapp = _link_whatsapp(request, cobranca)
    return render(request, "financeiro/_linha_cobranca.html", {"c": cobranca})


def pagar(request, token):
    """Página pública que o aluno/responsável abre para pagar."""
    cobranca = get_object_or_404(Cobranca.objects.select_related("matricula__aluno", "organizacao"), token_publico=token)
    erro_pix = ""
    if cobranca.status == Cobranca.Status.PENDENTE and not cobranca.pix_valido:
        # Gera (ou regenera, se expirou) o Pix na hora em que a pessoa abre a página
        try:
            cobranca = criar_pix(cobranca.pk)
        except GatewayErro as e:
            erro_pix = str(e)
    return render(request, "financeiro/pagar.html", {"c": cobranca, "erro_pix": erro_pix})


def _link_whatsapp(request, c):
    telefone = "".join(ch for ch in c.matricula.aluno.telefone_cobranca if ch.isdigit())
    if not telefone:
        return ""
    if not telefone.startswith("55"):
        telefone = "55" + telefone
    url = request.build_absolute_uri(reverse("pagar", args=[c.token_publico]))
    texto = (
        f"Olá! A mensalidade de {c.matricula.aluno.nome} ({reais(c.valor_centavos)}) "
        f"vence em {c.vencimento:%d/%m}. Para pagar via Pix: {url}"
    )
    return f"https://wa.me/{telefone}?text={quote(texto)}"
