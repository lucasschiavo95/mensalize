"""Envio de e-mail pela API do Brevo, em vez de SMTP.

O Railway bloqueia SMTP nos planos abaixo do Pro (a conexão só expira), então lá o
e-mail precisa sair por HTTPS. Ligado quando BREVO_API_KEY está definida; sem ela,
vale o EMAIL_URL (SMTP).
"""

import base64
from email.header import Header, decode_header, make_header
from email.utils import parseaddr

import requests
from django.core.mail.backends.base import BaseEmailBackend

URL = "https://api.brevo.com/v3/smtp/email"


class BrevoErro(Exception):
    pass


def _endereco(texto: str) -> dict:
    """ "Nome <a@b.com>" no formato da API: {"name": ..., "email": ...}."""
    nome, email = parseaddr(texto)
    nome = str(make_header(decode_header(nome)))  # formataddr codifica nomes com acento
    if not nome:
        return {"email": email}
    if not nome.isascii() and any(c in nome for c in '()<>[]:;@\\,."'):
        # O Brevo descarta o nome que tem acento e vírgula (ou outro sinal especial);
        # codificado, passa
        nome = Header(nome, "utf-8", maxlinelen=10_000).encode()
    return {"name": nome, "email": email}


def _anexo(anexo) -> dict:
    nome, conteudo, _ = anexo  # (nome, conteúdo, tipo); o Brevo deduz o tipo pela extensão
    if isinstance(conteudo, str):
        conteudo = conteudo.encode()
    return {"name": nome, "content": base64.b64encode(conteudo).decode()}


class BrevoBackend(BaseEmailBackend):
    def __init__(self, api_key, timeout=10, **kwargs):
        super().__init__(**kwargs)
        self.api_key = api_key
        self.timeout = timeout

    def send_messages(self, email_messages):
        enviados = 0
        with requests.Session() as sessao:
            for mensagem in email_messages:
                if mensagem.recipients():
                    self._enviar(sessao, mensagem)
                    enviados += 1
        return enviados

    def _enviar(self, sessao, mensagem):
        try:
            resp = sessao.post(URL, json=self._dados(mensagem), headers={"api-key": self.api_key}, timeout=self.timeout)
        except requests.RequestException as e:
            raise BrevoErro(f"Sem resposta do Brevo ({type(e).__name__})") from e
        if not resp.ok:
            # Ex.: {"code": "unauthorized", "message": "Key not found"}
            raise BrevoErro(f"O Brevo recusou o e-mail ({resp.status_code}): {resp.text[:300]}")

    def _dados(self, mensagem) -> dict:
        dados = {"sender": _endereco(mensagem.from_email), "subject": mensagem.subject}
        for campo in ("to", "cc", "bcc"):
            if enderecos := getattr(mensagem, campo):
                dados[campo] = [_endereco(e) for e in enderecos]
        if mensagem.reply_to:
            dados["replyTo"] = _endereco(mensagem.reply_to[0])  # a API só aceita um
        if mensagem.body:
            dados["textContent"] = mensagem.body
        for alternativa in getattr(mensagem, "alternatives", []):
            if alternativa.mimetype == "text/html":
                dados["htmlContent"] = alternativa.content
        if mensagem.attachments:
            dados["attachment"] = [_anexo(a) for a in mensagem.attachments]
        return dados
