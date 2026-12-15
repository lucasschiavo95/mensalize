from urllib.parse import quote

from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.organizacoes.decorators import requer_organizacao

from .models import Cobranca
from .services import dar_baixa_manual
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
    dar_baixa_manual(cobranca, request.POST.get("forma", Cobranca.FormaPagamento.DINHEIRO))
    cobranca.link_whatsapp = _link_whatsapp(request, cobranca)
    return render(request, "financeiro/_linha_cobranca.html", {"c": cobranca})


def pagar(request, token):
    """Página pública que o aluno/responsável abre para pagar."""
    cobranca = get_object_or_404(Cobranca.objects.select_related("matricula__aluno", "organizacao"), token_publico=token)
    return render(request, "financeiro/pagar.html", {"c": cobranca})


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
