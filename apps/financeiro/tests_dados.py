"""Levar uma cópia dos dados, excluir um aluno e encerrar a conta."""

import csv
import io
import zipfile
from datetime import date
from unittest.mock import patch

import requests
from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils.dateparse import parse_datetime

from apps.alunos.models import Aluno, Matricula, Plano
from apps.organizacoes.models import AceiteTermos, Membro, Organizacao

from .models import Cobranca, ContaMercadoPago, Notificacao
from .services import (
    cancelar_cobranca,
    cancelar_pix_sobrando,
    cancelar_um_pix_sobrando,
    dar_baixa_manual,
    gerar_cobrancas,
)
from .tests import criar_org
from .tests_mercadopago import ComPixMP, conectar, pagamento_mp, resposta

API = "apps.financeiro.gateways.mercadopago.requests"


class DoisNegocios(TestCase):
    """Tudo aqui mexe com dados do negócio A; os do B não podem aparecer nem mudar."""

    def setUp(self):
        self.org, self.user, self.matricula = criar_org("A")
        self.org_b, self.user_b, self.matricula_b = criar_org("B")
        gerar_cobrancas(date(2026, 12, 5))
        for c in Cobranca.objects.all():
            Notificacao.objects.create(organizacao=c.organizacao, cobranca=c, tipo="antes", destinatario="x@y.com")
        self.client.force_login(self.user)

    def conferir_b_intacto(self):
        for modelo in (Aluno, Plano, Matricula, Cobranca, Notificacao, Membro):
            self.assertEqual(modelo.objects.filter(organizacao=self.org_b).count(), 1, modelo.__name__)
        self.assertTrue(User.objects.filter(pk=self.user_b.pk).exists())


class BaixarDadosTest(DoisNegocios):
    def baixar(self):
        resp = self.client.get(reverse("dados_baixar"))
        self.assertEqual(resp["Content-Type"], "application/zip")
        self.assertIn('attachment; filename="mensalize-a-', resp["Content-Disposition"])
        with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
            return {
                n: list(csv.reader(io.StringIO(z.read(n).decode("utf-8-sig")), delimiter=";")) for n in z.namelist()
            }

    def test_planilhas(self):
        Cobranca.objects.filter(organizacao=self.org).update(
            status="paga", forma_pagamento="dinheiro", pago_em=parse_datetime("2026-12-09T23:00:00-03:00")
        )
        dados = self.baixar()
        self.assertEqual(set(dados), {"alunos.csv", "planos.csv", "matriculas.csv", "cobrancas.csv"})
        self.assertEqual([linha[0] for linha in dados["alunos.csv"]], ["Nome", "Aluno A"])
        self.assertEqual(dados["planos.csv"][1], ["Mensal", "150,00", "Sim"])
        self.assertEqual(
            dados["matriculas.csv"][1], ["Aluno A", "Mensal", "150,00", "10,00", "10", "01/01/2026", "", "Ativa"]
        )
        self.assertEqual(
            dados["cobrancas.csv"][1:],
            [["Aluno A", "Mensal", "12/2026", "10/12/2026", "140,00", "Paga", "09/12/2026", "Dinheiro", ""]],
        )

    def test_abre_no_excel_com_acento_e_sem_formula(self):
        Aluno.objects.filter(organizacao=self.org).update(nome="=HYPERLINK(1);João", telefone="+55 1")
        resp = self.client.get(reverse("dados_baixar"))
        with zipfile.ZipFile(io.BytesIO(resp.content)) as z:
            self.assertTrue(z.read("alunos.csv").startswith(b"\xef\xbb\xbf"))
        self.assertEqual(self.baixar()["alunos.csv"][1][:2], ["'=HYPERLINK(1);João", "'+55 1"])

    def test_so_o_dono(self):
        Membro.objects.filter(usuario=self.user).update(papel="admin")
        self.assertEqual(self.client.get(reverse("dados_baixar")).status_code, 403)
        self.assertEqual(self.client.get(reverse("conta_encerrar")).status_code, 403)
        self.assertNotContains(self.client.get(reverse("configuracoes")), "Encerrar a conta")
        self.client.logout()
        self.assertEqual(self.client.get(reverse("dados_baixar")).status_code, 302)


class ExcluirAlunoTest(DoisNegocios):
    def url(self, matricula=None):
        return reverse("aluno_excluir", args=[(matricula or self.matricula).aluno_id])

    def test_mostra_o_que_some_antes_de_apagar(self):
        self.assertContains(
            self.client.get(reverse("aluno_editar", args=[self.matricula.aluno_id])), f'href="{self.url()}"'
        )
        resp = self.client.get(self.url())
        self.assertContains(resp, "1 matrícula e 1 cobrança, inclusive R$ 140,00 em aberto")
        self.assertNotContains(resp, "já pagou")
        Cobranca.objects.update(status="paga")
        self.assertContains(self.client.get(self.url()), "Aluno A já pagou R$ 140,00")
        self.assertTrue(Aluno.objects.filter(pk=self.matricula.aluno_id).exists())

    def test_apaga_tudo_do_aluno_e_so_dele(self):
        outro = Aluno.objects.create(organizacao=self.org, nome="Outro")
        resp = self.client.post(self.url(), follow=True)
        self.assertContains(resp, "O cadastro de Aluno A foi excluído")
        self.assertEqual(list(Aluno.objects.filter(organizacao=self.org)), [outro])
        for modelo in (Matricula, Cobranca, Notificacao):
            self.assertFalse(modelo.objects.filter(organizacao=self.org).exists())
        self.assertTrue(Plano.objects.filter(organizacao=self.org).exists())
        self.conferir_b_intacto()

    def test_aluno_de_outro_negocio(self):
        self.assertEqual(self.client.post(self.url(self.matricula_b)).status_code, 404)
        self.conferir_b_intacto()


class ExcluirAlunoComPixTest(ComPixMP):
    def excluir(self):
        self.client.force_login(self.user)
        return self.client.post(reverse("aluno_excluir", args=[self.matricula.aluno_id]), follow=True)

    @patch(f"{API}.put")
    def test_cancela_o_pix(self, put):
        put.return_value = resposta(200, {})
        self.excluir()
        self.assertTrue(put.call_args.args[0].endswith("/v1/payments/555"))
        self.assertFalse(Aluno.objects.exists())

    @patch(f"{API}.put", side_effect=requests.ConnectionError())
    def test_mercado_pago_fora_do_ar_nao_apaga(self, _):
        self.assertContains(self.excluir(), "Não foi possível falar com o Mercado Pago")
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, "pendente")

    @patch(f"{API}.get")
    @patch(f"{API}.put")
    def test_pix_ja_pago_para_e_avisa_uma_vez(self, put, get):
        put.return_value = resposta(400, {})
        get.return_value = resposta(200, pagamento_mp(status="approved", ref=f"cobranca:{self.cobranca.pk}"))
        self.assertContains(self.excluir(), "o Pix de 12/2026 já tinha sido pago")
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, "paga")
        self.excluir()  # avisado, pediu de novo
        self.assertFalse(Aluno.objects.exists())

    @patch(f"{API}.get")
    @patch(f"{API}.put")
    def test_cancela_o_pix_que_sobrou_de_uma_baixa(self, put, get):
        """A baixa vale mesmo com o Mercado Pago fora do ar, mas o Pix continua pagável."""
        put.side_effect = requests.ConnectionError()
        dar_baixa_manual(self.cobranca, "dinheiro")
        self.assertContains(self.excluir(), "Não foi possível falar com o Mercado Pago")
        self.assertTrue(Aluno.objects.exists())
        put.side_effect = None
        put.return_value = resposta(200, {})
        put.reset_mock()
        self.excluir()
        put.assert_called_once()
        self.assertFalse(Aluno.objects.exists())

    @patch(f"{API}.get")
    @patch(f"{API}.put")
    def test_pix_que_sobrou_e_foi_pago_avisa_uma_vez(self, put, get):
        put.side_effect = requests.ConnectionError()
        dar_baixa_manual(self.cobranca, "dinheiro")
        put.side_effect = None
        put.return_value = resposta(400, {})
        get.return_value = resposta(200, pagamento_mp(status="approved", ref=f"cobranca:{self.cobranca.pk}"))
        self.assertContains(self.excluir(), "já tinha sido pago")
        self.cobranca.refresh_from_db()
        self.assertIsNotNone(self.cobranca.pago_em_dobro_em)
        self.excluir()
        self.assertFalse(Aluno.objects.exists())

    @patch(f"{API}.put")
    def test_cancela_o_pix_de_cobranca_cancelada_com_a_conta_desconectada(self, put):
        ContaMercadoPago.objects.all().delete()
        cancelar_cobranca(self.cobranca)
        conectar(self.org)
        put.return_value = resposta(200, {})
        self.assertEqual(cancelar_pix_sobrando(), 1)  # a rotina também cuida disso
        self.assertEqual(cancelar_pix_sobrando(), 0)
        put.assert_called_once()

    @patch(f"{API}.put")
    def test_nao_cancela_o_pix_que_voltou_a_valer(self, put):
        """Desfizeram a baixa depois de a rotina listar a cobrança e antes de chegar nela."""
        self.assertFalse(cancelar_um_pix_sobrando(self.cobranca.pk))
        put.assert_not_called()
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.gateway_id, "555")


class EncerrarContaTest(DoisNegocios):
    SENHA = "senha-forte-123"

    def encerrar(self, senha=SENHA):
        return self.client.post(reverse("conta_encerrar"), {"senha": senha}, follow=True)

    def test_apaga_o_negocio_e_o_usuario(self):
        conectar(self.org)
        AceiteTermos.objects.create(usuario=self.user, versao="2026-12-16")
        resp = self.client.get(reverse("conta_encerrar"))
        self.assertContains(resp, "1 aluno, 1 cobrança")
        self.assertContains(resp, "Os Pix já enviados continuam valendo")
        self.assertContains(self.encerrar(), "Conta encerrada.")
        self.assertEqual(list(Organizacao.objects.all()), [self.org_b])
        self.assertFalse(User.objects.filter(pk=self.user.pk).exists())
        self.assertFalse(ContaMercadoPago.objects.exists())
        self.assertNotIn("_auth_user_id", self.client.session)
        self.conferir_b_intacto()

    def test_senha_errada_nao_apaga(self):
        for senha in ("errada", "", "\x00"):
            self.assertContains(self.encerrar(senha), "Senha incorreta. Nada foi apagado.")
        self.assertTrue(Organizacao.objects.filter(pk=self.org.pk).exists())

    @override_settings(LOGIN_MAX_TENTATIVAS=2)
    def test_vale_o_limite_de_tentativas(self):
        self.encerrar("errada")
        self.encerrar("errada")
        self.encerrar()  # certa, mas a conta está bloqueada
        self.assertTrue(Organizacao.objects.filter(pk=self.org.pk).exists())

    def test_equipe_continua_com_o_acesso_ao_admin(self):
        User.objects.filter(pk=self.user.pk).update(is_staff=True)
        self.encerrar()
        self.assertFalse(Organizacao.objects.filter(pk=self.org.pk).exists())
        self.assertTrue(User.objects.filter(pk=self.user.pk).exists())
