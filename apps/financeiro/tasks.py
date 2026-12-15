from celery import shared_task

from . import lembretes, services


@shared_task
def gerar_cobrancas_do_dia():
    criadas = services.gerar_cobrancas()
    pix = services.gerar_pix_pendentes()
    return {"cobrancas": criadas, "pix": pix}


@shared_task(autoretry_for=(services.GatewayErro,), retry_backoff=60, max_retries=5)
def processar_webhook_mercadopago(evento_id):
    services.processar_evento_webhook(evento_id)


@shared_task
def renovar_tokens_mercadopago():
    return services.renovar_tokens_vencendo()


@shared_task
def enviar_lembretes():
    return lembretes.enviar_lembretes()
