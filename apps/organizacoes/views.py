from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.db.models import Count, Q, Sum
from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.text import slugify

from apps.financeiro.models import Cobranca

from .decorators import requer_organizacao
from .forms import CadastroForm, OnboardingForm
from .models import Membro, Organizacao


def cadastro(request):
    form = CadastroForm(request.POST or None)
    if form.is_valid():
        usuario = form.save()
        login(request, usuario)
        return redirect("onboarding")
    return render(request, "registration/cadastro.html", {"form": form})


@login_required
def onboarding(request):
    if request.organizacao:
        return redirect("dashboard")
    form = OnboardingForm(request.POST or None)
    if form.is_valid():
        nome = form.cleaned_data["nome"]
        base = slugify(nome) or "org"
        slug, n = base, 1
        while Organizacao.objects.filter(slug=slug).exists():
            n += 1
            slug = f"{base}-{n}"
        org = Organizacao.objects.create(nome=nome, slug=slug)
        Membro.objects.create(organizacao=org, usuario=request.user, papel=Membro.Papel.DONO)
        return redirect("dashboard")
    return render(request, "organizacoes/onboarding.html", {"form": form})


@requer_organizacao
def dashboard(request):
    hoje = timezone.localdate()
    inicio_mes = hoje.replace(day=1)
    cobrancas = Cobranca.objects.da(request.organizacao)
    do_mes = cobrancas.filter(vencimento__gte=inicio_mes, vencimento__year=hoje.year, vencimento__month=hoje.month)
    resumo = do_mes.aggregate(
        recebido=Sum("valor_centavos", filter=Q(status=Cobranca.Status.PAGA), default=0),
        pendente=Sum("valor_centavos", filter=Q(status=Cobranca.Status.PENDENTE), default=0),
    )
    vencidas = cobrancas.filter(status=Cobranca.Status.PENDENTE, vencimento__lt=hoje).select_related("matricula__aluno")
    resumo["inadimplentes"] = vencidas.aggregate(n=Count("matricula__aluno", distinct=True))["n"]
    proximas = cobrancas.filter(
        status=Cobranca.Status.PENDENTE, vencimento__gte=hoje
    ).select_related("matricula__aluno").order_by("vencimento")[:10]
    return render(
        request,
        "organizacoes/dashboard.html",
        {"resumo": resumo, "vencidas": vencidas[:10], "proximas": proximas},
    )
