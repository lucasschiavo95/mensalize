"""Integração com o Mercado Pago (Pix via API de pagamentos + OAuth).

Cada organização conecta a PRÓPRIA conta do Mercado Pago via OAuth; o dinheiro
cai direto nela. O Mensalize só guarda o token (criptografado) para criar e
consultar cobranças em nome dela.

Documentação:
- OAuth: https://www.mercadopago.com.br/developers/pt/docs/security/oauth
- Webhooks: https://www.mercadopago.com.br/developers/pt/docs/your-integrations/notifications/webhooks
"""

import hashlib
import hmac
import logging
from datetime import datetime, time, timedelta
from decimal import Decimal
from urllib.parse import urlencode

import requests
from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from .base import GatewayErro, PixGerado, PixJaPago, SituacaoPagamento

logger = logging.getLogger(__name__)

API = "https://api.mercadopago.com"
URL_AUTORIZACAO = "https://auth.mercadopago.com.br/authorization"
# Segundos. Cancelar um Pix pode levar duas chamadas, e o Gunicorn corta a requisição aos 30
TIMEOUT = 10

# Quantos dias depois do vencimento (ou de hoje, se já venceu) o QR Code Pix continua válido
DIAS_VALIDADE_APOS_VENCIMENTO = 10
# O Mercado Pago limita a validade do Pix; ficamos abaixo de 30 dias
VALIDADE_MAXIMA = timedelta(days=29)
# A rotina renova o token quando falta menos que isso para expirar (ele vale 180 dias)
RENOVAR_ANTES = timedelta(days=30)
# Só se a rotina ficou parada: renova na hora de usar. É o último recurso, porque aqui pode
# haver uma transação aberta, e se ela for desfeita o token novo se perde
RENOVAR_NA_HORA = timedelta(days=1)


def configurado() -> bool:
    """O servidor tem as credenciais do aplicativo (sem elas, ninguém consegue conectar)."""
    return bool(settings.MERCADOPAGO_CLIENT_ID and settings.MERCADOPAGO_CLIENT_SECRET)


def _ler(resp) -> dict:
    """O corpo da resposta. Se não der para ler (ex.: uma página HTML), é falha do gateway."""
    try:
        dados = resp.json()
    except ValueError:
        dados = None
    if not isinstance(dados, dict):
        logger.warning("Mercado Pago respondeu %s com um corpo ilegível: %s", resp.status_code, resp.text[:500])
        raise GatewayErro("O Mercado Pago respondeu algo inesperado. Tente de novo.")
    return dados


# --------------------------------------------------------------------------- OAuth


def url_autorizacao(state: str, redirect_uri: str) -> str:
    params = {
        "client_id": settings.MERCADOPAGO_CLIENT_ID,
        "response_type": "code",
        "platform_id": "mp",
        "state": state,
        "redirect_uri": redirect_uri,
    }
    return f"{URL_AUTORIZACAO}?{urlencode(params)}"


def _pedir_token(dados: dict) -> dict:
    corpo = {
        "client_id": settings.MERCADOPAGO_CLIENT_ID,
        "client_secret": settings.MERCADOPAGO_CLIENT_SECRET,
        **dados,
    }
    try:
        resp = requests.post(f"{API}/oauth/token", json=corpo, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise GatewayErro("Não foi possível falar com o Mercado Pago. Tente de novo.") from e
    if resp.status_code != 200:
        logger.warning("Mercado Pago /oauth/token respondeu %s: %s", resp.status_code, resp.text[:500])
        raise GatewayErro("O Mercado Pago recusou a autorização. Tente conectar de novo.")
    recebidos = _ler(resp)
    faltam = [c for c in ("user_id", "access_token", "refresh_token") if not recebidos.get(c)]
    if faltam:
        # Só os nomes: o resto da resposta pode ter tokens. O refresh_token só vem se o
        # aplicativo tiver a permissão "offline_access"
        logger.error("Mercado Pago /oauth/token respondeu sem %s.", ", ".join(faltam))
        raise GatewayErro("O Mercado Pago não enviou a autorização completa. Tente conectar de novo.")
    return recebidos


def trocar_codigo(code: str, redirect_uri: str) -> dict:
    """Troca o código do retorno do OAuth por access/refresh token."""
    return _pedir_token({"grant_type": "authorization_code", "code": code, "redirect_uri": redirect_uri})


def aplicar_token(conta, dados: dict) -> None:
    """Grava na ContaMercadoPago os dados devolvidos por /oauth/token (sem salvar)."""
    conta.mp_user_id = str(dados["user_id"])
    conta.access_token = dados["access_token"]
    # O refresh token é de uso único: sempre guardar o novo
    conta.refresh_token = dados["refresh_token"]
    conta.expira_em = timezone.now() + timedelta(seconds=int(dados.get("expires_in") or 15552000))
    conta.live_mode = bool(dados.get("live_mode", True))


def renovar_token(conta) -> None:
    dados = _pedir_token({"grant_type": "refresh_token", "refresh_token": conta.refresh_token})
    aplicar_token(conta, dados)
    conta.save()


# ------------------------------------------------------------------- Pagamentos


class MercadoPagoGateway:
    def __init__(self, conta):
        self.conta = conta

    def _headers(self, extra=None):
        if self.conta.expira_em - timezone.now() < RENOVAR_NA_HORA:
            renovar_token(self.conta)
        return {"Authorization": f"Bearer {self.conta.access_token}", **(extra or {})}

    def criar_pix(self, cobranca) -> PixGerado:
        aluno = cobranca.matricula.aluno
        email = aluno.email_cobranca
        if not email:
            raise GatewayErro(f"Cadastre o e-mail de {aluno.nome} ou do responsável para gerar o Pix.")

        expira_em = self._calcular_expiracao(cobranca)
        corpo = {
            "transaction_amount": float(Decimal(cobranca.valor_centavos) / 100),
            "description": f"Mensalidade {cobranca.competencia:%m/%Y} - {aluno.nome}"[:255],
            "payment_method_id": "pix",
            "external_reference": f"cobranca:{cobranca.pk}",
            "date_of_expiration": expira_em.isoformat(timespec="milliseconds"),
            "payer": {"email": email, "first_name": aluno.nome_pagador[:60]},
        }
        if settings.URL_PUBLICA.startswith("https://"):
            corpo["notification_url"] = f"{settings.URL_PUBLICA}/webhooks/mercadopago/"

        # Mesma chave = mesmo pagamento: protege contra cobrança duplicada em retentativas
        chave = f"mensalize-{cobranca.pk}-{expira_em:%Y%m%d}"
        if cobranca.pix_descartados:  # o anterior foi cancelado: este precisa ser um pagamento novo
            chave += f"-{cobranca.pix_descartados}"
        try:
            resp = requests.post(
                f"{API}/v1/payments",
                json=corpo,
                timeout=TIMEOUT,
                headers=self._headers({"X-Idempotency-Key": chave}),
            )
        except requests.RequestException as e:
            raise GatewayErro("Não foi possível falar com o Mercado Pago. Tente de novo.") from e
        if resp.status_code not in (200, 201):
            logger.warning("Mercado Pago /v1/payments respondeu %s: %s", resp.status_code, resp.text[:500])
            raise GatewayErro("O Mercado Pago não aceitou gerar o Pix desta cobrança.")

        dados = _ler(resp)
        pix = (dados.get("point_of_interaction") or {}).get("transaction_data") or {}
        if not (pix.get("qr_code") and dados.get("id")):
            raise GatewayErro("O Mercado Pago não devolveu o código Pix.")
        return PixGerado(
            gateway_id=str(dados["id"]),
            copia_cola=pix["qr_code"],
            qr_code_base64=pix.get("qr_code_base64", ""),
            expira_em=parse_datetime(dados["date_of_expiration"]) if dados.get("date_of_expiration") else expira_em,
        )

    def consultar(self, gateway_id: str) -> SituacaoPagamento:
        try:
            resp = requests.get(f"{API}/v1/payments/{gateway_id}", headers=self._headers(), timeout=TIMEOUT)
        except requests.RequestException as e:
            raise GatewayErro("Não foi possível consultar o pagamento no Mercado Pago.") from e
        if resp.status_code != 200:
            raise GatewayErro(f"Consulta do pagamento {gateway_id} respondeu {resp.status_code}.")
        d = _ler(resp)
        status = d.get("status", "")
        return SituacaoPagamento(
            gateway_id=gateway_id,
            status=status,
            aprovado=status == "approved",
            estornado=status in ("refunded", "charged_back"),
            cancelado=status in ("cancelled", "rejected"),
            valor_centavos=int((Decimal(str(d.get("transaction_amount") or 0)) * 100).quantize(Decimal("1"))),
            pago_em=parse_datetime(d["date_approved"]) if d.get("date_approved") else None,
            referencia_externa=d.get("external_reference") or "",
        )

    def cancelar(self, gateway_id: str) -> None:
        """Cancela um Pix pendente, para o QR Code antigo deixar de aceitar pagamento."""
        try:
            resp = requests.put(
                f"{API}/v1/payments/{gateway_id}",
                json={"status": "cancelled"},
                headers=self._headers(),
                timeout=TIMEOUT,
            )
        except requests.RequestException as e:
            raise GatewayErro("Não foi possível falar com o Mercado Pago para cancelar o Pix.") from e
        if resp.status_code == 200:
            return
        # Já pago? Então não dá para cancelar: quem chamou precisa saber
        situacao = self.consultar(gateway_id)
        if situacao.cancelado:
            return
        if situacao.aprovado:
            raise PixJaPago("Este Pix já foi pago no Mercado Pago; não dá para cancelar a cobrança.", situacao)
        logger.warning(
            "Mercado Pago PUT /v1/payments/%s respondeu %s: %s", gateway_id, resp.status_code, resp.text[:500]
        )
        raise GatewayErro("O Mercado Pago não aceitou cancelar o Pix desta cobrança.")

    @staticmethod
    def _calcular_expiracao(cobranca) -> datetime:
        # Muito atrasada: conta a partir de hoje, senão o Pix já nasceria vencido
        base = max(cobranca.vencimento, timezone.localdate())
        fim_do_dia = datetime.combine(base + timedelta(days=DIAS_VALIDADE_APOS_VENCIMENTO), time(23, 59, 59))
        expira = timezone.make_aware(fim_do_dia)
        return min(expira, timezone.localtime() + VALIDADE_MAXIMA).replace(microsecond=0)


# --------------------------------------------------------------------- Webhooks


def assinatura_valida(x_signature: str, x_request_id: str, data_id: str, segredo: str) -> bool:
    """Valida o header x-signature (HMAC-SHA256), conforme a documentação do Mercado Pago.

    Manifest: "id:{data.id};request-id:{x-request-id};ts:{ts};"
    """
    if not (x_signature and segredo):
        return False
    partes = dict(p.strip().split("=", 1) for p in x_signature.split(",") if "=" in p)
    ts, v1 = partes.get("ts"), partes.get("v1")
    if not (ts and v1):
        return False
    manifest = ""
    if data_id:
        # IDs alfanuméricos são enviados em minúsculas no manifest
        manifest += f"id:{data_id.lower() if not data_id.isdigit() else data_id};"
    if x_request_id:
        manifest += f"request-id:{x_request_id};"
    manifest += f"ts:{ts};"
    esperado = hmac.new(segredo.encode(), manifest.encode(errors="replace"), hashlib.sha256).hexdigest()
    return hmac.compare_digest(esperado.encode(), v1.encode())  # em bytes: v1 pode vir com qualquer coisa
