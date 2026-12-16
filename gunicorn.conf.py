"""Configuração do Gunicorn. Ele lê este arquivo sozinho ao iniciar nesta pasta,
então o comando de início em qualquer hospedagem é só:

    gunicorn

Antes de abrir as portas, prepara tudo (veja on_starting): arquivos estáticos,
verificação de produção e migrações do banco. Se algo falhar, o sistema não sobe
e o log diz o que corrigir; na maioria das hospedagens a versão anterior continua no ar.
"""

import os

wsgi_app = "config.wsgi"
# A hospedagem diz a porta na variável PORT
bind = f"0.0.0.0:{os.environ.get('PORT', '8000')}"
# Processos atendendo em paralelo. 2 dá conta de um MVP com folga e usa pouca memória.
workers = int(os.environ.get("WEB_CONCURRENCY", "2"))
# Um aviso do Mercado Pago lento não deve prender o processo para sempre
timeout = 30
accesslog = "-"


def on_starting(server):
    import django

    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
    django.setup()

    from django.core.management import call_command
    from django.db import connections

    # 1. CSS e JS com hash no nome (precisa vir antes do check, que confere o manifesto)
    call_command("collectstatic", interactive=False, verbosity=0)
    # 2. Configuração de produção: HTTPS, chaves, e-mail, termos...
    call_command("check", deploy=True, fail_level="WARNING")
    # 3. Banco na versão do código
    call_command("migrate", interactive=False, verbosity=1)
    # Os processos que atendem abrem as conexões deles; não herdam esta.
    connections.close_all()
