from django.conf import settings
from django.core.mail import mail_admins
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = "Manda um e-mail de teste para quem recebe os avisos de erro (AVISO_ERROS_EMAIL ou CONTATO_EMAIL)."

    def handle(self, *args, **options):
        if not settings.ADMINS:
            raise CommandError("Ninguém recebe os avisos: defina AVISO_ERROS_EMAIL ou CONTATO_EMAIL.")
        try:
            mail_admins(
                "Teste do aviso de erros",
                "Se você recebeu este e-mail, os avisos de erro do Mensalize estão funcionando.\n\n"
                "Quando acontecer um erro em produção, chega um e-mail como este, com o que deu errado.",
            )
        except Exception as e:
            raise CommandError(
                f"O e-mail não saiu: {e}. Confira BREVO_API_KEY (ou EMAIL_URL) e EMAIL_REMETENTE."
            ) from e
        destino = ", ".join(settings.ADMINS)
        self.stdout.write(self.style.SUCCESS(f"E-mail de teste enviado para {destino}. Confira também o spam."))
