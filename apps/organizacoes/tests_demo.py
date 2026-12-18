from datetime import date
from io import StringIO
from unittest.mock import patch

from django.core.management import CommandError, call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.alunos.models import Aluno, Matricula
from apps.financeiro.models import Cobranca, Notificacao
from apps.financeiro.services import gerar_cobrancas

from .demo import ALUNOS, criar_demo

HOJE = date(2026, 12, 15)


class CriarDemoTest(TestCase):
    def setUp(self):
        self.org = criar_demo("demo", "senha-demo-123", hoje=HOJE)
        self.cobrancas = Cobranca.objects.da(self.org)

    def test_cobrancas_dos_ultimos_tres_meses_com_todos_os_status(self):
        self.assertEqual(Aluno.objects.da(self.org).count(), len(ALUNOS))
        competencias = set(self.cobrancas.values_list("competencia", flat=True))
        self.assertEqual(competencias, {date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1)})
        pendentes = self.cobrancas.filter(status=Cobranca.Status.PENDENTE)
        self.assertTrue(pendentes.filter(vencimento__lt=HOJE).exists())  # vencidas
        self.assertTrue(pendentes.filter(vencimento__gte=HOJE).exists())  # a vencer
        self.assertTrue(self.cobrancas.filter(status=Cobranca.Status.PAGA, baixa_manual=True).exists())
        self.assertTrue(self.cobrancas.filter(status=Cobranca.Status.PAGA, forma_pagamento="pix").exists())

    def test_dados_coerentes(self):
        for c in self.cobrancas.filter(status=Cobranca.Status.PAGA):
            self.assertLessEqual(timezone.localtime(c.pago_em).date(), HOJE)  # nada pago no futuro
        self.assertFalse(self.cobrancas.filter(status=Cobranca.Status.PAGA, notificacoes__isnull=False).exists())
        self.assertTrue(Notificacao.objects.da(self.org).exists())
        self.assertFalse(Notificacao.objects.da(self.org).filter(enviado_em__date__gt=HOJE).exists())
        # pausada e encerrada não têm cobrança do mês atual
        for status in (Matricula.Status.PAUSADA, Matricula.Status.ENCERRADA):
            m = Matricula.objects.da(self.org).get(status=status)
            self.assertFalse(m.cobrancas.filter(competencia=date(2026, 12, 1)).exists())
        # e-mails só em example.com (domínio reservado para exemplos)
        emails = [a.email_cobranca for a in Aluno.objects.da(self.org)]
        self.assertTrue(all(e.endswith("@example.com") for e in emails), emails)

    def test_tarefa_diaria_nao_duplica_nem_cobra_meses_antigos(self):
        with patch("django.utils.timezone.localdate", return_value=HOJE):
            gerar_cobrancas(HOJE)
        novas = self.cobrancas.exclude(competencia__in=[date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1)])
        self.assertEqual(set(novas.values_list("competencia", flat=True)), {date(2027, 1, 1)} if novas else set())

    def test_entra_e_ve_o_painel(self):
        self.assertTrue(self.client.login(username="demo", password="senha-demo-123"))
        resp = self.client.get(reverse("dashboard"))
        self.assertContains(resp, "Escolinha Bola na Rede")
        self.assertEqual(self.client.get(reverse("cobrancas_lista")).status_code, 200)

    def test_sempre_os_mesmos_dados(self):
        outra = criar_demo("demo2", "x", hoje=HOJE)
        resumo = lambda org: list(  # noqa: E731
            Cobranca.objects.da(org)
            .order_by("matricula__aluno__nome", "competencia")
            .values_list("status", "valor_centavos")
        )
        self.assertEqual(resumo(self.org), resumo(outra))


class ComandoCriarDemoTest(TestCase):
    def test_recusa_em_producao(self):
        with self.assertRaisesMessage(CommandError, "Só em desenvolvimento"):
            call_command("criar_demo")
        self.assertFalse(Aluno.objects.exists())

    @override_settings(DEBUG=True)
    def test_cria_e_nao_repete(self):
        saida = StringIO()
        call_command("criar_demo", stdout=saida)
        self.assertIn("e-mail demo@example.com (ou só demo) e a senha demo-mensalize", saida.getvalue())
        with self.assertRaisesMessage(CommandError, 'O usuário "demo" já existe'):
            call_command("criar_demo")
