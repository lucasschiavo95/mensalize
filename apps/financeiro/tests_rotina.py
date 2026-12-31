from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import TestCase

from .models import Cobranca
from .tests import criar_org

ETAPAS = [
    "apps.financeiro.services.renovar_tokens_vencendo",
    "apps.financeiro.services.gerar_cobrancas",
    "apps.financeiro.services.cancelar_pix_sobrando",
    "apps.financeiro.services.gerar_pix_pendentes",
    "apps.financeiro.lembretes.enviar_lembretes",
    "apps.financeiro.services.reprocessar_webhooks_pendentes",
    "apps.organizacoes.backup.enviar_backup_do_dia",
]


class RotinaTest(TestCase):
    def rodar(self):
        saida = StringIO()
        call_command("rotina", stdout=saida)
        return saida.getvalue()

    def test_roda_todas_as_etapas_em_ordem(self):
        chamadas = []
        with (
            patch(ETAPAS[1], side_effect=lambda: chamadas.append("cobrancas") or 3),
            patch(ETAPAS[2], side_effect=lambda: chamadas.append("baixas") or 4),
            patch(ETAPAS[3], side_effect=lambda: chamadas.append("pix") or 2),
            patch(ETAPAS[4], side_effect=lambda: chamadas.append("lembretes") or 5),
            patch(ETAPAS[5], side_effect=lambda: chamadas.append("webhooks") or 1),
            patch(ETAPAS[0], side_effect=lambda: chamadas.append("tokens") or 0),
            patch(ETAPAS[6], side_effect=lambda: chamadas.append("backup") or 1),
        ):
            saida = self.rodar()
        self.assertEqual(chamadas, ["tokens", "cobrancas", "baixas", "pix", "lembretes", "webhooks", "backup"])
        for trecho in (
            "3 cobrança(s) criada(s)",
            "4 Pix cancelado(s) de cobranças já pagas ou canceladas",
            "2 Pix gerado(s)",
            "5 lembrete(s) enviado(s)",
            "1 webhook(s) reprocessado(s)",
            "1 backup(s) enviado(s)",
            "0 token(s) do Mercado Pago renovado(s)",
            "Rotina concluída.",
        ):
            self.assertIn(trecho, saida)

    def test_uma_etapa_com_erro_nao_impede_as_outras(self):
        with (
            patch(ETAPAS[0], return_value=0),
            patch(ETAPAS[1], side_effect=RuntimeError("banco caiu")),
            patch(ETAPAS[2], return_value=0),
            patch(ETAPAS[3], return_value=0),
            patch(ETAPAS[4], return_value=4) as lembretes,
            patch(ETAPAS[5], return_value=0) as webhooks,
            self.assertRaisesMessage(CommandError, "gerar_cobrancas"),
        ):
            self.rodar()
        lembretes.assert_called_once()
        webhooks.assert_called_once()

    def test_de_verdade_gera_as_cobrancas_e_e_idempotente(self):
        org, _, _ = criar_org("R")
        self.rodar()
        criadas = Cobranca.objects.filter(organizacao=org).count()
        self.assertGreater(criadas, 0)
        self.rodar()
        self.assertEqual(Cobranca.objects.filter(organizacao=org).count(), criadas)
