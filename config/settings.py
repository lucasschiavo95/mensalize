import sys
from pathlib import Path

import environ

from config import sentry

BASE_DIR = Path(__file__).resolve().parent.parent

env = environ.Env(DEBUG=(bool, False))
environ.Env.read_env(BASE_DIR / ".env")

SECRET_KEY = env("SECRET_KEY")
DEBUG = env("DEBUG")
ALLOWED_HOSTS = env.list("ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("CSRF_TRUSTED_ORIGINS", default=[])

# Endereço do admin. Em produção, troque por algo difícil de adivinhar.
ADMIN_URL = env("ADMIN_URL", default="admin/").strip("/") + "/"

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
    "django_htmx",
    "apps.organizacoes",
    "apps.alunos",
    "apps.financeiro",
]

MIDDLEWARE = [
    # /saude/ para o healthcheck do Docker; responde antes de todos
    "config.saude.SaudeMiddleware",
    "django.middleware.security.SecurityMiddleware",
    # Serve os arquivos estáticos (CSS, JS) também em produção, sem Nginx
    "whitenoise.middleware.WhiteNoiseMiddleware",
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
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {"default": env.db("DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}")}
DATABASES["default"]["ATOMIC_REQUESTS"] = True

# Cache: usado no limite de tentativas de login. Em produção com mais de um
# processo do Gunicorn, use o Redis (CACHE_URL=rediscache://redis:6379/1)
# para o limite valer entre todos eles.
# (vazio, como vem no .env.example, também significa memória do processo)
CACHES = {"default": env.cache_url_config(env("CACHE_URL", default="") or "locmemcache://")}

# Login: após este número de senhas erradas para o mesmo usuário, bloqueia
# novas tentativas por LOGIN_BLOQUEIO_MINUTOS.
# ------------------------------------------------------------------ E-mail
# Usado na recuperação de senha. Em desenvolvimento (EMAIL_URL vazio), o
# e-mail não é enviado: aparece no terminal onde o runserver está rodando.
# Produção, ex.: EMAIL_URL=smtp+tls://USUARIO:SENHA@smtp-relay.brevo.com:587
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
# Na imagem Docker (STATIC_COMPRIMIDO=True), o collectstatic gera arquivos com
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

# Celery
CELERY_BROKER_URL = env("REDIS_URL", default="redis://localhost:6379/0")
CELERY_TIMEZONE = TIME_ZONE
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=False)
CELERY_BEAT_SCHEDULE = {
    "gerar-cobrancas": {
        "task": "apps.financeiro.tasks.gerar_cobrancas_do_dia",
        "schedule": 60 * 60,  # de hora em hora; a task é idempotente
    },
    "enviar-lembretes": {
        "task": "apps.financeiro.tasks.enviar_lembretes",
        "schedule": 60 * 60,  # de hora em hora; cada lembrete sai uma vez só
    },
    "renovar-tokens-mercadopago": {
        "task": "apps.financeiro.tasks.renovar_tokens_mercadopago",
        "schedule": 60 * 60 * 24,
    },
}

# Lembretes por e-mail só saem neste horário (hora local, fim exclusivo)
LEMBRETES_HORA_INICIO = env.int("LEMBRETES_HORA_INICIO", default=8)
LEMBRETES_HORA_FIM = env.int("LEMBRETES_HORA_FIM", default=20)

# Quantos dias antes do vencimento a cobrança é gerada
DIAS_ANTECEDENCIA_COBRANCA = env.int("DIAS_ANTECEDENCIA_COBRANCA", default=7)

# Endereço público do sistema (HTTPS), usado no retorno do OAuth e nos webhooks.
# Em desenvolvimento, use um túnel (ngrok, cloudflared) apontando para a porta 8000.
URL_PUBLICA = env("URL_PUBLICA", default="").rstrip("/")

# Chave usada para criptografar os tokens dos clientes no banco.
# Gere com: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# Sem ela, deriva uma chave do SECRET_KEY (aceitável só em desenvolvimento).
CHAVE_CRIPTOGRAFIA = env("CHAVE_CRIPTOGRAFIA", default="")

# Mercado Pago: credenciais da SUA aplicação (painel de desenvolvedores do Mercado Pago)
MERCADOPAGO_CLIENT_ID = env("MERCADOPAGO_CLIENT_ID", default="")
MERCADOPAGO_CLIENT_SECRET = env("MERCADOPAGO_CLIENT_SECRET", default="")
MERCADOPAGO_WEBHOOK_SECRET = env("MERCADOPAGO_WEBHOOK_SECRET", default="")

# Listas (alunos, cobranças, histórico do aluno): itens por página
ITENS_POR_PAGINA = env.int("ITENS_POR_PAGINA", default=30)

# ------------------------------------------------------------------ Logs
# Tudo vai para o terminal (no Docker: docker compose logs). LOG_LEVEL=DEBUG
# mostra mais detalhes; WARNING, menos.
# Nos testes (manage.py test), só o que for crítico, para não poluir a saída.
LOG_LEVEL = env("LOG_LEVEL", default="CRITICAL" if sys.argv[1:2] == ["test"] else "INFO").upper()
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"simples": {"format": "{asctime} {levelname} {name}: {message}", "style": "{"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "simples"}},
    "root": {"handlers": ["console"], "level": LOG_LEVEL},
    # Sem isso, em produção (DEBUG=False) os erros 500 não aparecem em lugar nenhum
    "loggers": {"django": {"handlers": ["console"], "level": LOG_LEVEL, "propagate": False}},
}

# ------------------------------------------------------------------ Sentry
# Avisa quando acontece um erro em produção (conta grátis em sentry.io).
# Vazio = desligado. Veja config/sentry.py para o que é (e não é) enviado.
SENTRY_DSN = env("SENTRY_DSN", default="")
VERSAO = env("VERSAO", default="")  # commit do deploy; o Dockerfile preenche
SENTRY_LIGADO = sentry.iniciar(
    SENTRY_DSN,
    ambiente=env("SENTRY_AMBIENTE", default="producao"),
    versao=VERSAO,
    # Fração das requisições medidas para desempenho (0 a 1): mostra a requisição
    # em volta de cada erro e onde o tempo foi gasto. 0 = só erros.
    amostra_traces=env.float("SENTRY_AMOSTRA_TRACES", default=0.1),
)
