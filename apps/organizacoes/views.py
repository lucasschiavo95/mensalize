from datetime import date

from django.conf import settings
from django.contrib.auth import login
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.contrib.auth.views import LoginView, PasswordResetConfirmView, PasswordResetView
from django.db import IntegrityError, transaction
from django.db.models import Count, Q, Sum
from django.http import HttpResponseRedirect
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone

from apps.alunos.models import Aluno, Matricula, Plano
from apps.financeiro.gateways import mercadopago
from apps.financeiro.models import Cobranca
from apps.financeiro.services import proxima_a_sair
from apps.financeiro.whatsapp import por_link_whatsapp, tem_pix

from .decorators import requer_organizacao
from .forms import CadastroForm, EntrarForm, EsqueciSenhaForm, NovaSenhaForm, OnboardingForm
from .models import TERMOS_VERSAO, Organizacao
from .seguranca import limpar_falhas, login_bloqueado, nome_de_login, pode_pedir_nova_senha


class EntrarView(LoginView):
    """Login pelo e-mail, com mensagem clara quando a conta está bloqueada por tentativas."""

    authentication_form = EntrarForm

    def post(self, request, *args, **kwargs):
        if login_bloqueado(nome_de_login(request.POST.get("username", ""))):
            contexto = self.get_context_data(
                form=self.get_form_class()(request, initial={"username": request.POST.get("username", "")}),
                bloqueado_minutos=settings.LOGIN_BLOQUEIO_MINUTOS,
            )
            return self.render_to_response(contexto, status=429)
        return super().post(request, *args, **kwargs)


def _validade_do_link():
    horas = settings.PASSWORD_RESET_TIMEOUT // 3600
    return "1 hora" if horas == 1 else f"{horas} horas"


class EsqueciSenhaView(PasswordResetView):
    """Pede o e-mail e manda o link de nova senha.

    A resposta é sempre a mesma, exista ou não uma conta com o e-mail: assim
    a tela não serve para descobrir quem é cliente.
    """

    form_class = EsqueciSenhaForm
    email_template_name = "registration/email_nova_senha.txt"
    subject_template_name = "registration/email_nova_senha_assunto.txt"

    def get_extra_email_context(self):
        return {"validade": _validade_do_link()}

    def form_valid(self, form):
        if not pode_pedir_nova_senha(form.cleaned_data["email"]):
            # passou do limite: não envia, mas responde igual
            return HttpResponseRedirect(self.get_success_url())
        self.extra_email_context = self.get_extra_email_context()
        return super().form_valid(form)


class NovaSenhaView(PasswordResetConfirmView):
    form_class = NovaSenhaForm

    def form_valid(self, form):
        resposta = super().form_valid(form)
        # quem trocou a senha pelo e-mail não continua bloqueado pelas tentativas erradas
        limpar_falhas(form.user.get_username())
        return resposta

    def get_context_data(self, **kwargs):
        return {**super().get_context_data(**kwargs), "validade": _validade_do_link()}


def cadastro(request):
    form = CadastroForm(request.POST or None)
    if form.is_valid():
        try:
            with transaction.atomic():
                usuario = form.save()
        except IntegrityError:
            # Outro pedido criou a conta neste instante: valida de novo, e o e-mail já aparece em uso
            form = CadastroForm(request.POST)
        else:
            login(request, usuario)
            return redirect("onboarding")
    return render(request, "registration/cadastro.html", {"form": form})


@login_required
def onboarding(request):
    if request.organizacao:
        return redirect("dashboard")
    form = OnboardingForm(request.POST or None)
    if form.is_valid():
        # Um pedido de cada vez por pessoa: dois ao mesmo tempo criariam dois negócios
        dono = User.objects.select_for_update().get(pk=request.user.pk)
        if not dono.membros.exists():
            Organizacao.criar(form.cleaned_data["nome"], dono)
        return redirect("dashboard")
    return render(request, "organizacoes/onboarding.html", {"form": form})


def inicio(request):
    """Página inicial: apresentação para quem não está logado; painel para quem está."""
    if not request.user.is_authenticated:
        # Só promete a baixa automática quando dá para conectar o Mercado Pago
        return render(request, "organizacoes/inicio.html", {"pix_automatico": mercadopago.configurado()})
    return dashboard(request)


def ajuda(request):
    return render(
        request,
        "organizacoes/ajuda.html",
        {
            "pix_automatico": mercadopago.configurado(),
            "contato_email": settings.CONTATO_EMAIL,
            "antecedencia": settings.DIAS_ANTECEDENCIA_COBRANCA,
        },
    )


def _pagina_legal(template):
    def view(request):
        return render(
            request,
            template,
            {
                "controlador": settings.CONTROLADOR,
                "contato_email": settings.CONTATO_EMAIL,
                "versao": date.fromisoformat(TERMOS_VERSAO),
            },
        )

    return view


termos = _pagina_legal("legal/termos.html")
privacidade = _pagina_legal("legal/privacidade.html")


@requer_organizacao
def dashboard(request):
    hoje = timezone.localdate()
    cobrancas = Cobranca.objects.da(request.organizacao)
    resumo = cobrancas.aggregate(
        # Recebido: pagamentos feitos neste mês, mesmo de cobranças de meses anteriores
        recebido=Sum(
            "valor_centavos",
            filter=Q(status=Cobranca.Status.PAGA, pago_em__year=hoje.year, pago_em__month=hoje.month),
            default=0,
        ),
        # Tudo o que está em aberto, de qualquer mês: ou ainda vai vencer, ou está em atraso
        a_vencer=Sum("valor_centavos", filter=Q(status=Cobranca.Status.PENDENTE, vencimento__gte=hoje), default=0),
    )
    vencidas = cobrancas.vencidas().select_related("matricula__aluno")
    resumo |= vencidas.aggregate(
        atrasado=Sum("valor_centavos", default=0), inadimplentes=Count("matricula__aluno", distinct=True)
    )
    proximas = list(
        cobrancas.pendentes()
        .filter(vencimento__gte=hoje)
        .select_related("matricula__aluno")
        .order_by("vencimento")[:10]
    )
    com_pix = tem_pix(request.organizacao)
    mp_disponivel = mercadopago.configurado()
    passos = _primeiros_passos(request.organizacao, mp_disponivel=mp_disponivel, com_pix=com_pix)
    vencidas_lista = list(
        vencidas.order_by("vencimento", "matricula__aluno__nome", "pk")[:10]
    )  # quem deve há mais tempo
    por_link_whatsapp(request, vencidas_lista)
    return render(
        request,
        "organizacoes/dashboard.html",
        {
            "resumo": resumo,
            "vencidas": vencidas_lista,
            "proximas": proximas,
            "proxima": None if proximas else proxima_a_sair(request.organizacao),
            "passos": passos,
            # Enquanto há primeiros passos, o convite ao Mercado Pago é o passo 4
            "convidar_mercadopago": mp_disponivel and not com_pix and not passos,
            "convidar_chave_pix": not (mp_disponivel or com_pix or passos or request.organizacao.chave_pix),
        },
    )


def _primeiros_passos(org, mp_disponivel=False, com_pix=False):
    """Roteiro de quem acabou de chegar. Some quando há uma matrícula ativa."""
    if Matricula.objects.da(org).filter(status=Matricula.Status.ATIVA).exists():
        return None
    tem_plano = Plano.objects.da(org).exists()
    aluno = Aluno.objects.da(org).order_by("pk").first()
    passos = [
        {
            "feito": tem_plano,
            "titulo": "Crie um plano",
            "texto": "Nome e valor da mensalidade.",
            "url": reverse("planos_lista"),
        },
        {
            "feito": aluno is not None,
            "titulo": "Cadastre um aluno",
            "texto": "Nome e telefone de quem paga. Se quiser, já escolha o plano.",
            "url": reverse("aluno_novo"),
        },
        {
            "feito": False,
            "titulo": "Matricule o aluno no plano",
            "texto": "Na ficha do aluno, com o dia do vencimento. A cobrança sai sozinha todo mês.",
            "url": reverse("aluno_detalhe", args=[aluno.pk]) if aluno else reverse("alunos_lista"),
        },
    ]
    if mp_disponivel:
        # É a promessa da página inicial (Pix e baixa automática), mas dá para começar sem
        passos.append(
            {
                "feito": com_pix,
                "titulo": "Receba por Pix (opcional)",
                "texto": "Conecte o Mercado Pago: a cobrança sai com QR Code e a baixa é automática.",
                "url": reverse("configuracoes"),
            }
        )
    else:
        passos.append(
            {
                "feito": bool(org.chave_pix),
                "titulo": "Cadastre sua chave Pix (opcional)",
                "texto": "Ela vai junto na cobrança, para quem paga não precisar perguntar.",
                "url": reverse("configuracoes") + "#chave-pix",
            }
        )
    return passos
