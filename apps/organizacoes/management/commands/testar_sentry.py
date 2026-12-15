import sentry_sdk
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Envia um evento de teste para o Sentry (confere se o SENTRY_DSN está certo)."

    def handle(self, *args, **opts):
        if not settings.SENTRY_LIGADO:
            raise CommandError('Sentry desligado: defina SENTRY_DSN (veja "Sentry" no README).')
        evento = sentry_sdk.capture_message("Teste do Mensalize: o Sentry está recebendo os erros.", level="info")
        if not sentry_sdk.flush(timeout=10) and evento:
            self.stderr.write("Não deu tempo de confirmar o envio; confira o painel do Sentry.")
        self.stdout.write(self.style.SUCCESS(f"Evento {evento} enviado. Ele aparece em Issues no painel do Sentry."))
