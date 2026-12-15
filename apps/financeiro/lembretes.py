"""Lembretes de cobrança por e-mail para quem paga.

Três lembretes por cobrança pendente: antes do vencimento, no dia e em atraso.
A tarefa roda de hora em hora; cada lembrete sai uma vez só (Notificacao é
única por cobrança e tipo) e só no horário comercial.
"""

import logging
from datetime import date, timedelta
from email.utils import formataddr, parseaddr

from django.conf import settings
from django.core.mail import EmailMessage
from django.db import transaction
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from .models import Cobranca, ContaMercadoPago, Notificacao

logger = logging.getLogger(__name__)

# (tipo, primeiro dia, último dia), contados a partir do vencimento.
# Janelas em vez de um dia exato: se a tarefa ficar parada um dia, o lembrete
# ainda sai, mas um atraso antigo não gera e-mail quando o recurso é ligado.
JANELAS = [
    (Notificacao.Tipo.ANTES, -3, -1),
    (Notificacao.Tipo.NO_DIA, 0, 0),
    (Notificacao.Tipo.ATRASO, 3, 10),
]
MAX_TENTATIVAS = 3


def tipo_do_dia(vencimento: date, hoje: date):
    dias = (hoje - vencimento).days
    for tipo, de, ate in JANELAS:
        if de <= dias <= ate:
            return tipo
    return None


def _url_publica() -> str:
    if settings.URL_PUBLICA:
        return settings.URL_PUBLICA
    return "http://localhost:8000" if settings.DEBUG else ""


def _sem_quebra(texto: str) -> str:
    return " ".join(texto.split())


def montar_email(cobranca: Cobranca, tipo: str, hoje: date, url_publica: str, tem_pix: bool) -> EmailMessage:
    org = cobranca.organizacao
    aluno = cobranca.matricula.aluno
    dias = (cobranca.vencimento - hoje).days
    resposta = org.email_do_dono
    contexto = {
        "c": cobranca,
        "aluno": aluno,
        "org": org,
        "tipo": tipo,
        "dias": dias,
        "tem_pix": tem_pix,
        "pode_responder": bool(resposta),
        "link": url_publica + reverse("pagar", args=[cobranca.token_publico]),
    }
    assunto = _sem_quebra(render_to_string("financeiro/email_lembrete_assunto.txt", contexto))
    corpo = render_to_string("financeiro/email_lembrete.txt", contexto)
    remetente = formataddr((_sem_quebra(f"{org.nome} via Mensalize"), parseaddr(settings.DEFAULT_FROM_EMAIL)[1]))
    return EmailMessage(assunto, corpo, remetente, [aluno.email_cobranca], reply_to=[resposta] if resposta else None)


def enviar_lembretes(agora=None) -> int:
    """Envia os lembretes devidos agora. Devolve quantos e-mails saíram."""
    agora = timezone.localtime(agora)
    if not settings.LEMBRETES_HORA_INICIO <= agora.hour < settings.LEMBRETES_HORA_FIM:
        return 0
    url_publica = _url_publica()
    if not url_publica:
        logger.error("Lembretes não enviados: URL_PUBLICA não está definida.")
        return 0
    hoje = agora.date()
    menor_dia = min(de for _, de, _ in JANELAS)
    maior_dia = max(ate for _, _, ate in JANELAS)
    candidatas = (
        Cobranca.objects.filter(
            status=Cobranca.Status.PENDENTE,
            organizacao__lembretes_email=True,
            vencimento__gte=hoje - timedelta(days=maior_dia),
            vencimento__lte=hoje - timedelta(days=menor_dia),
        )
        .select_related("organizacao", "matricula__aluno", "matricula__plano")
        .order_by("pk")
    )
    com_pix = set(ContaMercadoPago.objects.values_list("organizacao_id", flat=True))
    enviados = 0
    for cobranca in candidatas:
        tipo = tipo_do_dia(cobranca.vencimento, hoje)
        if tipo is None or not cobranca.matricula.aluno.email_cobranca:
            continue
        if _enviar(cobranca, tipo, hoje, url_publica, cobranca.organizacao_id in com_pix):
            enviados += 1
    return enviados


def _enviar(cobranca, tipo, hoje, url_publica, tem_pix) -> bool:
    with transaction.atomic():
        notificacao, _ = Notificacao.objects.select_for_update().get_or_create(
            cobranca=cobranca,
            canal="email",
            tipo=tipo,
            defaults={"organizacao": cobranca.organizacao},
        )
        if notificacao.enviado_em or notificacao.tentativas >= MAX_TENTATIVAS:
            return False
        # confere de novo dentro da trava: pode ter sido paga ou cancelada agora há pouco
        if not Cobranca.objects.filter(pk=cobranca.pk, status=Cobranca.Status.PENDENTE).exists():
            return False
        email = montar_email(cobranca, tipo, hoje, url_publica, tem_pix)
        notificacao.tentativas += 1
        notificacao.destinatario = email.to[0]
        try:
            email.send()
        except Exception as e:  # SMTP fora do ar, endereço recusado...
            notificacao.erro = f"{type(e).__name__}: {e}"[:1000]
            notificacao.save(update_fields=["tentativas", "destinatario", "erro"])
            logger.warning("Lembrete %s da cobrança %s não enviado: %s", tipo, cobranca.pk, e)
            return False
        notificacao.enviado_em = timezone.now()
        notificacao.erro = ""
        notificacao.save(update_fields=["tentativas", "destinatario", "erro", "enviado_em"])
        return True
