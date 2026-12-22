from datetime import date
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.financeiro.tests import criar_org

from .models import Matricula


class FormularioMatriculaTest(TestCase):
    def setUp(self):
        self.org, self.user, self.m = criar_org("A")  # plano de R$ 150,00, desconto de R$ 10,00
        self.client.force_login(self.user)
        self.url = reverse("aluno_detalhe", args=[self.m.aluno_id])

    def test_tudo_em_portugues(self):
        resp = self.client.get(self.url)
        self.assertContains(resp, "Selecione…")
        self.assertNotContains(resp, "Select an option")
        for rotulo in ("Dia do vencimento", "Início", "Desconto mensal (R$)"):
            self.assertContains(resp, rotulo)

    def test_inicio_vem_com_hoje(self):
        with patch("django.utils.timezone.localdate", return_value=date(2026, 12, 15)):
            resp = self.client.get(self.url)
        self.assertContains(resp, 'name="inicio" value="2026-12-15"')

    def matricular(self, desconto):
        dados = {"plano": self.m.plano_id, "dia_vencimento": 5, "desconto": desconto, "inicio": "2026-12-01"}
        return self.client.post(self.url, dados)

    def test_desconto_em_reais_vira_centavos(self):
        self.assertEqual(self.matricular("25.50").status_code, 302)
        self.assertEqual(Matricula.objects.latest("pk").desconto_centavos, 2550)

    def test_sem_desconto(self):
        self.matricular("")
        self.assertEqual(Matricula.objects.latest("pk").desconto_centavos, 0)

    def test_desconto_maior_que_o_plano(self):
        resp = self.matricular("150.01")
        self.assertContains(resp, "O desconto não pode ser maior que o valor do plano.")
        self.assertEqual(Matricula.objects.count(), 1)

    def test_editar_mostra_e_salva_em_reais(self):
        url = reverse("matricula_editar", args=[self.m.pk])
        self.assertContains(self.client.get(url), 'value="10,00"')
        dados = {"plano": self.m.plano_id, "dia_vencimento": 10, "desconto": "0", "fim": ""}
        self.assertEqual(self.client.post(url, dados).status_code, 302)
        self.m.refresh_from_db()
        self.assertEqual(self.m.desconto_centavos, 0)
