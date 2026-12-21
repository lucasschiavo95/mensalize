"""Verificações extras de produção, rodadas por `manage.py check --deploy`.

Complementam as do Django (HTTPS, cookies, SECRET_KEY) com o que é
específico do Mensalize. O comando de início em produção roda esta verificação
antes do Gunicorn: com algum erro, o sistema não sobe.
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
        erros.append(
            Error(
                "CHAVE_CRIPTOGRAFIA não está definida.",
                hint="Sem ela, os tokens do Mercado Pago são criptografados com uma chave derivada "
                "do SECRET_KEY, e trocar o SECRET_KEY torna todos ilegíveis. Gere uma com: " + GERAR_CHAVE,
                id="mensalize.E001",
            )
        )
    else:
        try:
            Fernet(chave.encode())
        except ValueError:
            erros.append(
                Error(
                    "CHAVE_CRIPTOGRAFIA não é uma chave Fernet válida.",
                    hint="Gere uma com: " + GERAR_CHAVE,
                    id="mensalize.E002",
                )
            )

    url = settings.URL_PUBLICA
    if not url:
        erros.append(
            Error(
                "URL_PUBLICA não está definida.",
                hint="Ela vai nos links de pagamento dos lembretes por e-mail e no retorno e "
                "webhook do Mercado Pago. Ex.: https://mensalize.com.br",
                id="mensalize.E005",
            )
        )
    elif not url.startswith("https://"):
        erros.append(
            Error(
                f"URL_PUBLICA ({url}) não usa HTTPS.",
                hint="Os links de pagamento e o webhook precisam de HTTPS.",
                id="mensalize.E003",
            )
        )

    if settings.MERCADOPAGO_CLIENT_ID and not settings.MERCADOPAGO_WEBHOOK_SECRET:
        erros.append(
            Error(
                "MERCADOPAGO_WEBHOOK_SECRET não está definido.",
                hint="Sem ele, todo aviso de pagamento é recusado e nenhum Pix é baixado sozinho. "
                "Copie a assinatura secreta em Suas integrações > Webhooks.",
                id="mensalize.E004",
            )
        )

    if settings.STATIC_COMPRIMIDO and not (Path(settings.STATIC_ROOT) / "staticfiles.json").exists():
        erros.append(
            Error(
                "STATIC_COMPRIMIDO está ligado, mas o collectstatic não foi rodado.",
                hint="Sem o manifesto, toda página dá erro 500. Rode: python manage.py collectstatic --noinput",
                id="mensalize.E006",
            )
        )

    if settings.MAILERS["default"]["BACKEND"].rsplit(".", 2)[-2] in ("console", "locmem", "dummy", "filebased"):
        erros.append(
            Error(
                "Nenhum servidor de e-mail configurado: a recuperação de senha não chega a ninguém.",
                hint="Defina BREVO_API_KEY, ou EMAIL_URL, ex.: smtp+tls://USUARIO:SENHA@smtp-relay.brevo.com:587",
                id="mensalize.E007",
            )
        )
    if settings.DEFAULT_FROM_EMAIL.rstrip(">").endswith("@localhost"):
        erros.append(
            Error(
                "EMAIL_REMETENTE não está definido.",
                hint='Use um endereço do seu domínio, ex.: "Mensalize <nao-responda@seudominio.com.br>"',
                id="mensalize.E008",
            )
        )

    if not settings.CONTROLADOR or not settings.CONTATO_EMAIL:
        erros.append(
            Error(
                "CONTROLADOR e CONTATO_EMAIL precisam estar definidos.",
                hint="Eles aparecem nos termos de uso e na política de privacidade: a LGPD exige "
                "dizer quem trata os dados e como falar com essa pessoa. "
                'Ex.: CONTROLADOR="Nome Sobrenome, CPF 000.000.000-00" e CONTATO_EMAIL=contato@seudominio.com.br',
                id="mensalize.E009",
            )
        )

    # Valores de exemplo de scripts/variaveis_producao.py que ficaram sem trocar
    email = settings.MAILERS["default"]
    variavel_email = "BREVO_API_KEY" if email["BACKEND"].endswith(".BrevoBackend") else "EMAIL_URL"
    exemplos = {
        "URL_PUBLICA": settings.URL_PUBLICA,
        variavel_email: " ".join(str(v) for v in email.get("OPTIONS", {}).values()),
        "EMAIL_REMETENTE": settings.DEFAULT_FROM_EMAIL,
        "CONTROLADOR": settings.CONTROLADOR,
        "CONTATO_EMAIL": settings.CONTATO_EMAIL,
    }
    for nome, valor in exemplos.items():
        if "TROQUE" in valor:
            erros.append(
                Error(
                    f"{nome} ainda tem o valor de exemplo.",
                    hint="Troque o trecho TROQUE pelo valor de verdade (veja docs/deploy.md).",
                    id="mensalize.E010",
                )
            )

    if settings.ADMIN_URL == "admin/":
        erros.append(
            Info(
                "O admin está no endereço padrão /admin/.",
                hint="Defina ADMIN_URL com um caminho difícil de adivinhar.",
                id="mensalize.I001",
            )
        )
    return erros
