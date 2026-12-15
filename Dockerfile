FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
# Commit do deploy (vai para o Sentry, para saber qual versão causou um erro)
ARG VERSAO=""
ENV VERSAO=$VERSAO
# Junta os estáticos em /app/staticfiles com hash no nome e compressão.
# A SECRET_KEY aqui só existe para o comando rodar; não é usada em produção.
ENV STATIC_COMPRIMIDO=True
RUN SECRET_KEY=so-para-o-collectstatic python manage.py collectstatic --noinput -v0
# Roda sem root: se algo for explorado, não tem poder de root no container
RUN useradd --create-home --uid 1000 app
USER app
# Antes de subir, recusa configuração insegura de produção (DEBUG ligado,
# SECRET_KEY fraca, sem HTTPS, sem CHAVE_CRIPTOGRAFIA...). Veja o README.
CMD ["sh", "-c", "python manage.py check --deploy --fail-level WARNING && exec gunicorn config.wsgi --bind 0.0.0.0:8000 --access-logfile -"]
