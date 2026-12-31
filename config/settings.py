import sys
from pathlib import Path
from urllib.parse import urlsplit

import environ

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(DEBUG=(bool, False))
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY")
DEBUG = env("DEBUG")
# Endereço público do sistema (HTTPS): vai nos links de pagamento, no retorno do
# OAuth e nos webhooks. Em desenvolvimento, use um túnel (ngrok, cloudflared)
# apontando para a porta 8000.
URL_PUBLICA = env("URL_PUBLICA", default="").rstrip("/")

# O domínio da URL_PUBLICA já é aceito: em produção, basta configurar ela.
# ALLOWED_HOSTS e CSRF_TRUSTED_ORIGINS só para domínios a mais.
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])
if URL_PUBLICA:
    _url = urlsplit(URL_PUBLICA)
    if _url.hostname and _url.hostname not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_url.hostname)
    _origem = f"{_url.scheme}://{_url.netloc}"
    if _url.netloc and _origem not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_origem)

# Endereço do admin. Em produção, troque por algo difícil de adivinhar.
ADMIN_URL = env("ADMIN_URL", default="admin/").strip("/") + "/"

# Continua conectado por 60 dias, contados do último uso: quem entra uma vez por mês, no
# celular, não precisa digitar a senha toda vez
SESSION_COOKIE_AGE = 60 * 60 * 24 * 60
SESSION_SAVE_EVERY_REQUEST = True

# ------------------------------------------------------------------ HTTPS
# Em produção, ligue HTTPS=True. Fica desligado por padrão para o
# desenvolvimento local (http://localhost) e os testes funcionarem.
HTTPS = env.bool("HTTPS", default=False)
if HTTPS:
    SECURE_SSL_REDIRECT = True
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    # Quase toda hospedagem (Render, Railway, Fly, Heroku, Nginx) termina o
    # HTTPS num proxy e avisa o Django por este cabeçalho. Desligue
    # (PROXY_HTTPS=False) só se o Gunicorn receber o HTTPS direto.
    if env.bool("PROXY_HTTPS", default=True):
        SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    # HSTS: o navegador passa a recusar HTTP no domínio pelo tempo definido.
    # Comece com 1 hora; depois de confirmar que tudo funciona em HTTPS,
    # aumente para 31536000 (1 ano). Diminuir depois não desfaz nos navegadores.
    SECURE_HSTS_SECONDS = env.int("HSTS_SEGUNDOS", default=3600)
    SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("HSTS_SUBDOMINIOS", default=False)

# HSTS em subdomínios e "preload" são escolhas do dono do domínio, não
# padrões seguros: podem quebrar outros subdomínios em HTTP, e o preload é
# quase irreversível. Por isso esses dois avisos não barram a subida.
SILENCED_SYSTEM_CHECKS = ["security.W005", "security.W021"]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.forms",  # templates dos campos de formulário, para o FORM_RENDERER
    "django_htmx",
    "apps.organizacoes",
    "apps.alunos",
    "apps.financeiro",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Serve os arquivos estáticos (CSS, JS) também em produção, sem Nginx
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "apps.organizacoes.middleware.CaractereNuloMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "apps.organizacoes.middleware.OrganizacaoMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.organizacoes.context_processors.secao",
            ],
        },
    },
]

# Formulários com os templates do projeto (rótulo sem dois-pontos, campos opcionais marcados)
FORM_RENDERER = "config.formularios.Formularios"

WSGI_APPLICATION = "config.wsgi.application"

# Vazio = SQLite (bom para desenvolver). Em produção, PostgreSQL.
DATABASES = {"default": env.db_url_config(env("DATABASE_URL", default="") or f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}
DATABASES["default"]["ATOMIC_REQUESTS"] = True
if DATABASES["default"]["ENGINE"] == "django.db.backends.sqlite3":
    # Sem isso, duas gravações ao mesmo tempo dão "database is locked" na hora, em vez
    # de uma esperar a outra. O PostgreSQL não precisa.
    DATABASES["default"].setdefault("OPTIONS", {}).update({"transaction_mode": "IMMEDIATE", "timeout": 20})

# Cache: guarda as tentativas de login e de recuperar senha. Fica numa tabela
# do próprio banco (criada sozinha pelo migrate), assim o limite vale para
# todos os processos do Gunicorn sem precisar de Redis.
CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "cache_mensalize"}}

# Login: após este número de senhas erradas para o mesmo usuário, bloqueia
# novas tentativas por LOGIN_BLOQUEIO_MINUTOS.
# ------------------------------------------------------------------ E-mail
# Usado na recuperação de senha. Em desenvolvimento (EMAIL_URL vazio), o
# e-mail não é enviado: aparece no terminal onde o runserver está rodando.
# Produção: BREVO_API_KEY (envia por HTTPS; funciona em qualquer hospedagem) ou SMTP,
# ex.: EMAIL_URL=smtp+tls://USUARIO:SENHA@smtp-relay.brevo.com:587
_email = env.email_url_config(env("EMAIL_URL", default="") or "consolemail://")
_OPCOES_EMAIL = {  # nome no django-environ -> opção do backend
    "EMAIL_HOST": "host",
    "EMAIL_PORT": "port",
    "EMAIL_HOST_USER": "username",
    "EMAIL_HOST_PASSWORD": "password",
    "EMAIL_USE_TLS": "use_tls",
    "EMAIL_USE_SSL": "use_ssl",
}
MAILERS = {
    "default": {
        "BACKEND": _email["EMAIL_BACKEND"],
        "OPTIONS": {_OPCOES_EMAIL[k]: v for k, v in _email.items() if k in _OPCOES_EMAIL and v not in (None, "")},
    }
}
if MAILERS["default"]["BACKEND"].endswith(".smtp.EmailBackend"):
    MAILERS["default"]["OPTIONS"]["timeout"] = 10
if _brevo := env("BREVO_API_KEY", default="").strip():
    MAILERS = {"default": {"BACKEND": "config.emails.BrevoBackend", "OPTIONS": {"api_key": _brevo}}}
DEFAULT_FROM_EMAIL = env("EMAIL_REMETENTE", default="Mensalize <nao-responda@localhost>")

# Link de "esqueci minha senha": vale por 1 hora e deixa de valer quando é usado
PASSWORD_RESET_TIMEOUT = 60 * 60
# Pedidos de nova senha para o mesmo e-mail, por hora (evita encher a caixa de alguém)
RECUPERAR_SENHA_MAX_POR_HORA = env.int("RECUPERAR_SENHA_MAX_POR_HORA", default=3)

AUTHENTICATION_BACKENDS = ["apps.organizacoes.seguranca.ModelBackendComLimite"]
LOGIN_MAX_TENTATIVAS = env.int("LOGIN_MAX_TENTATIVAS", default=5)
LOGIN_BLOQUEIO_MINUTOS = env.int("LOGIN_BLOQUEIO_MINUTOS", default=15)

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "pt-br"
TIME_ZONE = "America/Sao_Paulo"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"
# Em produção (STATIC_COMPRIMIDO=True), o collectstatic gera arquivos com
# hash no nome (cache de 1 ano no navegador) e versões .gz/.br. Fora dela,
# os arquivos são servidos como estão.
STATIC_COMPRIMIDO = env.bool("STATIC_COMPRIMIDO", default=False)
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        if STATIC_COMPRIMIDO
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "dashboard"
LOGOUT_REDIRECT_URL = "login"

# Lembretes por e-mail só saem neste horário (hora local, fim exclusivo)
LEMBRETES_HORA_INICIO = env.int("LEMBRETES_HORA_INICIO", default=8)
LEMBRETES_HORA_FIM = env.int("LEMBRETES_HORA_FIM", default=20)

# Quantos dias antes do vencimento a cobrança é gerada
DIAS_ANTECEDENCIA_COBRANCA = env.int("DIAS_ANTECEDENCIA_COBRANCA", default=7)

# Chave usada para criptografar os tokens dos clientes no banco.
# Gere com: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Sem ela, deriva uma chave do SECRET_KEY (aceitável só em desenvolvimento).
CHAVE_CRIPTOGRAFIA = env("CHAVE_CRIPTOGRAFIA", default="")

# Mercado Pago: credenciais da SUA aplicação (painel de desenvolvedores do Mercado Pago)
MERCADOPAGO_CLIENT_ID = env("MERCADOPAGO_CLIENT_ID", default="")
MERCADOPAGO_CLIENT_SECRET = env("MERCADOPAGO_CLIENT_SECRET", default="")
MERCADOPAGO_WEBHOOK_SECRET = env("MERCADOPAGO_WEBHOOK_SECRET", default="")

# Termos de uso e política de privacidade (páginas /termos/ e /privacidade/).
# Quem opera o Mensalize: nome ou razão social e CPF/CNPJ (a LGPD exige que o
# titular saiba quem trata os dados dele), e um e-mail para pedidos e dúvidas.
CONTROLADOR = env("CONTROLADOR", default="")
CONTATO_EMAIL = env("CONTATO_EMAIL", default="")

# Backup diário, criptografado, por e-mail (apps/organizacoes/backup.py). Vazio = desligado
BACKUP_EMAIL = env("BACKUP_EMAIL", default="").strip()

# Listas (alunos, cobranças, histórico do aluno): itens por página
ITENS_POR_PAGINA = env.int("ITENS_POR_PAGINA", default=30)

# ------------------------------------------------------------------ Logs
# Tudo vai para o terminal (na hospedagem: a aba de logs). LOG_LEVEL=DEBUG
# mostra mais detalhes; WARNING, menos.
# Nos testes (manage.py test), só o que for crítico, para não poluir a saída.
LOG_LEVEL = env("LOG_LEVEL", default="CRITICAL" if sys.argv[1:2] == ["test"] else "INFO").upper()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simples": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"}},
    "filters": {"so_em_producao": {"()": "django.utils.log.RequireDebugFalse"}},
    "handlers": {
        "console": {"class": "logging.StreamHandler", "formatter": "simples"},
        # Erros (ERROR ou pior) também vão por e-mail para ADMINS; veja config/avisos.py
        "aviso_email": {
            "class": "config.avisos.AvisoDeErroPorEmail",
            "level": "ERROR",
            "filters": ["so_em_producao"],
        },
    },
    "root": {"handlers": ["console", "aviso_email"], "level": LOG_LEVEL},
    # Sem isso, em produção (DEBUG=False) os erros 500 não aparecem em lugar nenhum
    "loggers": {
        "django": {"handlers": ["console", "aviso_email"], "level": LOG_LEVEL, "propagate": False},
        # Robôs varrem a internet com domínios inventados no cabeçalho Host. O Django
        # já responde 400; avisar por e-mail a cada um só enche a caixa de alarme falso.
        # O mesmo para os outros pedidos malformados que ele barra (django.security.*).
        "django.security": {"handlers": ["console"], "propagate": False},
    },
}

# ------------------------------------------------------------------ Aviso de erros
# Em produção, cada erro (página com erro 500, falha na rotina, token do Mercado
# Pago que não renovou) manda um e-mail com os detalhes para estes endereços.
# Vazio = vai para o CONTATO_EMAIL. O mesmo erro avisa no máximo 1 vez a cada 10 min.
# Para testar: python manage.py testar_aviso_erro
ADMINS = env.list("AVISO_ERROS_EMAIL", default=[]) or ([CONTATO_EMAIL] if CONTATO_EMAIL else [])
SERVER_EMAIL = DEFAULT_FROM_EMAIL  # remetente dos avisos (o padrão, root@localhost, é recusado pelos SMTPs)
EMAIL_SUBJECT_PREFIX = "[Mensalize] "
# Esconde no relatório de erro também as configurações secretas com nome em português
DEFAULT_EXCEPTION_REPORTER_FILTER = "config.avisos.FiltroDeSegredos"
