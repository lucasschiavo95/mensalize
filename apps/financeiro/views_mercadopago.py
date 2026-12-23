import json
import logging
import secrets

from django.conf import settings
from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError
from django.http import HttpResponse, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from apps.alunos.models import Aluno, Matricula
from apps.organizacoes.chave_pix import tipo
from apps.organizacoes.decorators import requer_organizacao
from apps.organizacoes.forms import ChavePixForm
from apps.organizacoes.models import Organizacao

from . import services
from .gateways import mercadopago as mp
from .gateways.base import GatewayErro
from .models import ContaMercadoPago, EventoWebhook
from .views_dados import eh_dono

logger = logging.getLogger(__name__)
SESSAO_STATE = "mp_oauth_state"


def _redirect_uri(request):
    caminho = reverse("mp_retorno")
    if settings.URL_PUBLICA:
        return settings.URL_PUBLICA + caminho
    return request.build_absolute_uri(caminho)


@requer_organizacao
def configuracoes(request):
    return _pagina_configuracoes(request, ChavePixForm(instance=request.organizacao))


def _pagina_configuracoes(request, form_chave):
    org = request.organizacao
    conta = ContaMercadoPago.objects.filter(organizacao=org).first()
    sem_email = (
        Aluno.objects.da(org)
        .filter(ativo=True, matriculas__status=Matricula.Status.ATIVA)
        .filter(email="", responsavel_email="")
        .distinct()
        .count()
    )
    return render(
        request,
        "financeiro/configuracoes.html",
        {
            "conta": conta,
            "mp_configurado": mp.configurado(),
            "email_do_dono": org.email_do_dono,
            "alunos_sem_email": sem_email,
            "eh_dono": eh_dono(request),
            "form_chave": form_chave,
        },
    )


@require_POST
@requer_organizacao
def chave_pix_salvar(request):
    """Só o dono: a chave decide para onde vai o dinheiro."""
    if not eh_dono(request):
        raise PermissionDenied
    # Outra instância: se a chave não valer, a da requisição não pode ficar com o valor recusado
    form = ChavePixForm(request.POST, instance=Organizacao.objects.get(pk=request.organizacao.pk))
    if not form.is_valid():
        return _pagina_configuracoes(request, form)
    org = form.save()
    if org.chave_pix:
        messages.success(
            request,
            f"Chave Pix salva ({tipo(org.chave_pix)}): {org.chave_pix}. Confira se está certa: ela vai nas cobranças.",
        )
    else:
        messages.success(request, "Chave Pix removida. As cobranças saem sem ela.")
    # #top: sem ele o navegador guarda o #chave-pix do formulário e a mensagem fica fora da tela
    return redirect(reverse("configuracoes") + "#top")


@require_POST
@requer_organizacao
def lembretes_alternar(request):
    org = request.organizacao
    org.lembretes_email = request.POST.get("ligar") == "1"
    org.save(update_fields=["lembretes_email"])
    if org.lembretes_email:
        messages.success(request, "Lembretes por e-mail ligados. Os próximos saem no horário comercial.")
    else:
        messages.success(request, "Lembretes por e-mail desligados.")
    return redirect("configuracoes")


@require_POST
@requer_organizacao
def mp_conectar(request):
    if not mp.configurado():
        messages.error(request, "As credenciais do Mercado Pago não estão configuradas no servidor.")
        return redirect("configuracoes")
    # "state" aleatório guardado na sessão: impede que alguém conecte a conta dele na sua organização
    state = secrets.token_urlsafe(24)
    request.session[SESSAO_STATE] = state
    return redirect(mp.url_autorizacao(state, _redirect_uri(request)))


@requer_organizacao
def mp_retorno(request):
    state_esperado = request.session.pop(SESSAO_STATE, None)
    state = request.GET.get("state", "")
    # Em bytes: compare_digest não aceita texto com acento
    if not state_esperado or not secrets.compare_digest(state_esperado.encode(), state.encode(errors="replace")):
        messages.error(request, "A autorização expirou ou é inválida. Tente conectar de novo.")
        return redirect("configuracoes")
    code = request.GET.get("code")
    if not code:
        messages.error(request, "A conexão com o Mercado Pago foi cancelada.")
        return redirect("configuracoes")
    try:
        dados = mp.trocar_codigo(code, _redirect_uri(request))
    except GatewayErro as e:
        messages.error(request, str(e))
        return redirect("configuracoes")

    outra = ContaMercadoPago.objects.filter(mp_user_id=str(dados["user_id"])).exclude(organizacao=request.organizacao)
    if outra.exists():
        messages.error(request, "Esta conta do Mercado Pago já está conectada a outro negócio no Mensalize.")
        return redirect("configuracoes")

    conta = ContaMercadoPago.objects.filter(organizacao=request.organizacao).first() or ContaMercadoPago(
        organizacao=request.organizacao
    )
    mp.aplicar_token(conta, dados)
    try:
        conta.save()
    except IntegrityError:
        messages.error(request, "Esta conta do Mercado Pago já está conectada a outro negócio no Mensalize.")
        return redirect("configuracoes")
    messages.success(request, "Mercado Pago conectado! As próximas cobranças já saem com Pix.")
    return redirect("configuracoes")


@require_POST
@requer_organizacao
def mp_desconectar(request):
    ContaMercadoPago.objects.filter(organizacao=request.organizacao).delete()
    messages.success(request, "Mercado Pago desconectado.")
    return redirect("configuracoes")


@csrf_exempt
@require_POST
def webhook_mercadopago(request):
    """Recebe notificações do Mercado Pago: valida, grava e processa na hora."""
    try:
        payload = json.loads(request.body or b"{}")
    except (ValueError, RecursionError):  # não é JSON, não é UTF-8, ou aninhado sem fim
        return HttpResponseBadRequest("JSON inválido")
    # O endereço é público: qualquer um manda qualquer coisa, e isso não pode virar erro 500
    dados = payload.get("data") or {} if isinstance(payload, dict) else None
    if not isinstance(dados, dict):
        return HttpResponseBadRequest("formato inesperado")

    data_id = request.GET.get("data.id") or str(dados.get("id", ""))
    segredo = settings.MERCADOPAGO_WEBHOOK_SECRET
    if segredo:
        if not mp.assinatura_valida(
            request.headers.get("x-signature", ""), request.headers.get("x-request-id", ""), data_id, segredo
        ):
            return HttpResponse("assinatura inválida", status=401)
    elif not settings.DEBUG:
        # Só é problema para quem usa o Mercado Pago; sem ele, é visita de robô
        nivel = logging.ERROR if settings.MERCADOPAGO_CLIENT_ID else logging.INFO
        logger.log(nivel, "Webhook do Mercado Pago recusado: MERCADOPAGO_WEBHOOK_SECRET não configurado.")
        return HttpResponse("webhook não configurado", status=503)

    tipo = payload.get("type") or request.GET.get("type")
    if tipo != "payment" or not data_id:
        return HttpResponse("ignorado")  # outros tipos de notificação não interessam

    evento_id = str(payload.get("id") or f"{data_id}:{request.headers.get('x-request-id', '')}")
    evento, criado = EventoWebhook.objects.get_or_create(
        gateway_event_id=f"mp:{evento_id}",
        defaults={"gateway": "mercadopago", "payload": payload},
    )
    if criado:
        try:
            services.processar_evento_webhook(evento.pk)
        except GatewayErro as e:
            # O evento já está gravado: a rotina de hora em hora tenta de novo
            # (e dá para reprocessar pelo admin). Responde 200 mesmo assim, para
            # o Mercado Pago não reenviar a mesma notificação.
            logger.warning("Webhook %s não processado agora: %s", evento, e)
    return HttpResponse("ok")
