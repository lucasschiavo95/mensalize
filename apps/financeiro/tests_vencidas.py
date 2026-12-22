from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Cobranca
from .tests import criar_org


class VencidasTest(TestCase):
    """ "Vencida" é a pendente que passou do vencimento: nem a paga, nem a cancelada, nem a que vence hoje."""

    def setUp(self):
        self.org, self.user, matricula = criar_org("A")
        self.client.force_login(self.user)
        hoje = timezone.localdate()
        casos = [("pendente", -40), ("paga", -75), ("cancelada", -110), ("pendente", 0), ("pendente", 40)]
        self.vencida, *self.outras = [
            Cobranca.objects.create(
                organizacao=self.org,
                matricula=matricula,
                competencia=(hoje.replace(day=1) + timedelta(days=dias)).replace(day=1),
                vencimento=hoje + timedelta(days=dias),
                valor_centavos=14000,
                status=status,
                pago_em=timezone.now() if status == "paga" else None,
            )
            for status, dias in casos
        ]

    def test_filtro_na_lista_e_no_painel(self):
        self.assertEqual([c.pk for c in Cobranca.objects.vencidas()], [self.vencida.pk])
        lista = self.client.get(reverse("cobrancas_lista"), {"status": "vencidas"}).context["cobrancas"]
        self.assertEqual([c.pk for c in lista], [self.vencida.pk])
        painel = self.client.get(reverse("dashboard")).context
        self.assertEqual([c.pk for c in painel["vencidas"]], [self.vencida.pk])
        self.assertEqual({c.pk for c in painel["proximas"]}, {self.outras[2].pk, self.outras[3].pk})
