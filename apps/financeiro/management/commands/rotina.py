"""Tarefas periódicas do Mensalize. Agende para rodar de hora em hora.

    python manage.py rotina

Tudo aqui é idempotente: rodar duas vezes seguidas não duplica cobrança,
Pix nem lembrete. Se uma etapa falhar, as outras rodam mesmo assim, e o
comando termina com erro (código 1) para o agendador avisar.
"""

import logging

from django.core.management.base import BaseCommand, CommandError

from apps.financeiro import lembretes, services
from apps.organizacoes import backup

logger = logging.getLogger(__name__)

# (módulo, função, o que ela devolve). Os tokens vêm primeiro, para as outras etapas
# usarem os novos. A cobrança vem antes do Pix e dos
# lembretes, para os alunos já receberem o lembrete da cobrança nova.
ETAPAS = [
    (services, "renovar_tokens_vencendo", "token(s) do Mercado Pago renovado(s)"),
    (services, "gerar_cobrancas", "cobrança(s) criada(s)"),
    (services, "cancelar_pix_sobrando", "Pix cancelado(s) de cobranças já pagas ou canceladas"),
    (services, "gerar_pix_pendentes", "Pix gerado(s)"),
    (lembretes, "enviar_lembretes", "lembrete(s) enviado(s)"),
    (services, "reprocessar_webhooks_pendentes", "webhook(s) reprocessado(s)"),
    (backup, "enviar_backup_do_dia", "backup(s) enviado(s)"),
]


class Command(BaseCommand):
    help = "Renova tokens, gera cobranças e Pix, envia lembretes, reprocessa webhooks e manda o backup do dia. Rode de hora em hora."

    def handle(self, *args, **options):
        falhas = []
        for modulo, nome, descricao in ETAPAS:
            try:
                total = getattr(modulo, nome)()
            except Exception:
                logger.exception("Rotina: falha em %s", nome)
                falhas.append(nome)
                continue
            self.stdout.write(f"{total} {descricao}")
        if falhas:
            raise CommandError(f"Falhou: {', '.join(falhas)} (detalhes no log acima).")
        self.stdout.write(self.style.SUCCESS("Rotina concluída."))
