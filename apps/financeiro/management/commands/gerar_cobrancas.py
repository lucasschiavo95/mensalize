from django.core.management.base import BaseCommand

from apps.financeiro.services import gerar_cobrancas, gerar_pix_pendentes


class Command(BaseCommand):
    help = "Gera as cobranças que vencem dentro da janela de antecedência (idempotente)."

    def handle(self, *args, **options):
        criadas = gerar_cobrancas()
        pix = gerar_pix_pendentes()
        self.stdout.write(self.style.SUCCESS(f"{criadas} cobrança(s) criada(s), {pix} Pix gerado(s)."))
