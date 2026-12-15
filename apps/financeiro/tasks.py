from celery import shared_task

from .services import gerar_cobrancas


@shared_task
def gerar_cobrancas_do_dia():
    return gerar_cobrancas()
