from django.core.management.base import BaseCommand

from apps.financeiro.lembretes import enviar_lembretes


class Command(BaseCommand):
    help = "Envia os lembretes de cobrança por e-mail devidos agora (o Celery faz isso de hora em hora)."

    def handle(self, *args, **options):
        enviados = enviar_lembretes()
        self.stdout.write(self.style.SUCCESS(f"{enviados} lembrete(s) enviado(s)."))
