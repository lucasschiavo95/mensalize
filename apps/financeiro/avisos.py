"""Avisos por e-mail para o dono do negócio (os lembretes, para quem paga, ficam em lembretes.py)."""

import logging

from django.core.mail import send_mail
from django.template.loader import render_to_string

from .models import Cobranca

logger = logging.getLogger(__name__)


def avisar_pagamento_em_dobro(cobranca_id: int) -> None:
    """O Pix caiu numa cobrança que já tinha baixa manual. Falha no envio não pode
    derrubar o webhook: o aviso também fica na linha da cobrança."""
    cobranca = Cobranca.objects.select_related("organizacao", "matricula__aluno", "matricula__plano").get(
        pk=cobranca_id
    )
    destino = cobranca.organizacao.email_do_dono
    if not destino:
        logger.warning("Pagamento em dobro na cobrança %s, e o dono não tem e-mail.", cobranca_id)
        return
    aluno = " ".join(cobranca.matricula.aluno.nome.split())
    try:
        send_mail(
            f"Pagamento em dobro: {aluno}, {cobranca.competencia:%m/%Y}",
            render_to_string("financeiro/email_pagamento_em_dobro.txt", {"c": cobranca}),
            None,
            [destino],
        )
    except Exception:
        logger.exception("Aviso de pagamento em dobro da cobrança %s não enviado", cobranca_id)
