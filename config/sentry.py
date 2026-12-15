"""Sentry: avisa por e-mail/painel quando acontece um erro em produção.

Só liga com SENTRY_DSN definido. Os dados dos alunos (nomes, telefones,
e-mails) não saem do servidor: não envia corpo de formulários nem de
webhooks, cookies, dados do usuário logado, variáveis locais nem os
parâmetros das consultas SQL. Vai o erro, a linha do código e a URL.
"""

import re

import sentry_sdk
from sentry_sdk.integrations.celery import CeleryIntegration

# O token do link de pagamento abre a página com nome e valor da cobrança
_TOKEN_PAGAR = re.compile(r"/pagar/[^/?#]+")

COLETA_DE_DADOS = {
    "user_info": False,  # sem e-mail, nome de usuário e IP
    "cookies": {"mode": "off"},
    "http_bodies": [],  # formulários e webhooks ficam de fora
    "stack_frame_variables": False,
    "database_query_data": False,
}


def _sem_token(evento, _hint):
    pedido = evento.get("request") or {}
    if pedido.get("url"):
        pedido["url"] = _TOKEN_PAGAR.sub("/pagar/[token]", pedido["url"])
    return evento


def iniciar(dsn: str, *, ambiente: str, versao: str = "", amostra_traces: float = 0.1, **extras) -> bool:
    if not dsn:
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=ambiente,
        release=versao or None,
        traces_sample_rate=amostra_traces,
        data_collection=COLETA_DE_DADOS,
        before_send=_sem_token,
        # Cria um monitor (Crons) para cada tarefa agendada do Celery beat: o Sentry
        # avisa se a geração diária de cobranças falhar ou simplesmente não rodar.
        integrations=[CeleryIntegration(monitor_beat_tasks=True)],
        **extras,
    )
    return True
