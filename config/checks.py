"""Verificações extras de produção, rodadas por `manage.py check --deploy`.

Complementam as do Django (HTTPS, cookies, SECRET_KEY) com o que é
específico do Mensalize. O Dockerfile roda esta verificação antes de subir.
"""

from pathlib import Path

from cryptography.fernet import Fernet
from django.conf import settings
from django.core.checks import Error, Info, Tags, register

GERAR_CHAVE = 'python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"'


@register(Tags.security, deploy=True)
def verificar_producao(app_configs, **kwargs):
    erros = []

    chave = settings.CHAVE_CRIPTOGRAFIA
    if not chave:
        erros.append(Error(
            "CHAVE_CRIPTOGRAFIA não está definida.",
            hint="Sem ela, os tokens do Mercado Pago são criptografados com uma chave derivada "
                 "do SECRET_KEY, e trocar o SECRET_KEY torna todos ilegíveis. Gere uma com: " + GERAR_CHAVE,
            id="mensalize.E001",
        ))
    else:
        try:
            Fernet(chave.encode())
        except ValueError:
            erros.append(Error("CHAVE_CRIPTOGRAFIA não é uma chave Fernet válida.",
                               hint="Gere uma com: " + GERAR_CHAVE, id="mensalize.E002"))

    url = settings.URL_PUBLICA
    if url and not url.startswith("https://"):
        erros.append(Error(f"URL_PUBLICA ({url}) não usa HTTPS.",
                           hint="Os links de pagamento e o webhook precisam de HTTPS.", id="mensalize.E003"))

    if settings.MERCADOPAGO_CLIENT_ID:
        if not settings.MERCADOPAGO_WEBHOOK_SECRET:
            erros.append(Error(
                "MERCADOPAGO_WEBHOOK_SECRET não está definido.",
                hint="Sem ele, todo aviso de pagamento é recusado e nenhum Pix é baixado sozinho. "
                     "Copie a assinatura secreta em Suas integrações > Webhooks.",
                id="mensalize.E004",
            ))
        if not url:
            erros.append(Error("URL_PUBLICA não está definida, mas o Mercado Pago está configurado.",
                               hint="Ela é usada no retorno da conexão e no endereço do webhook.",
                               id="mensalize.E005"))

    if settings.STATIC_COMPRIMIDO and not (Path(settings.STATIC_ROOT) / "staticfiles.json").exists():
        erros.append(Error(
            "STATIC_COMPRIMIDO está ligado, mas o collectstatic não foi rodado.",
            hint="Sem o manifesto, toda página dá erro 500. Rode: python manage.py collectstatic --noinput",
            id="mensalize.E006",
        ))

    if settings.ADMIN_URL == "admin/":
        erros.append(Info("O admin está no endereço padrão /admin/.",
                          hint="Defina ADMIN_URL com um caminho difícil de adivinhar.", id="mensalize.I001"))
    return erros
