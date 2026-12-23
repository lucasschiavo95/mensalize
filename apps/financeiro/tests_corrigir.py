"""Corrigir uma cobrança (valor, vencimento, reabrir) e informar a data do pagamento."""

from datetime import date, timedelta
from unittest.mock import patch

import requests
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Cobranca, ContaMercadoPago, Notificacao
from .services import BaixaInvalida, criar_pix, dar_baixa_manual, gerar_cobrancas, gerar_pix_pendentes
from .tests import criar_org
from .tests_mercadopago import ComPixMP, pagamento_mp, resposta

API = "apps.financeiro.gateways.mercadopago.requests"


class Base(TestCase):
    def setUp(self):
        self.org, self.user, self.matricula = criar_org("A")
        gerar_cobrancas(date(2026, 12, 5))
        self.c = Cobranca.objects.get()
        self.client.force_login(self.user)

    def enviar(self, acao, **dados):
        resp = self.client.post(reverse(f"cobranca_{acao}", args=[self.c.pk]), dados)
        self.c.refresh_from_db()
        return resp


class EditarCobrancaTest(Base):
    def test_abre_na_linha_com_os_valores_atuais(self):
        resp = self.client.get(reverse("cobrancas_lista"))
        url = reverse("cobranca_linha", args=[self.c.pk])
        self.assertContains(resp, f'hx-get="{url}?escolher=editar&amp;contexto="')
        resp = self.client.get(url, {"escolher": "editar"})
        self.assertContains(resp, 'value="140,00"')
        self.assertContains(resp, 'value="2026-12-10"')
        self.assertContains(resp, f'hx-post="{reverse("cobranca_cancelar", args=[self.c.pk])}"')

    def test_salva_valor_e_vencimento(self):
        resp = self.enviar("editar", valor="99,90", vencimento="2026-12-20", contexto="aluno")
        self.assertEqual((self.c.valor_centavos, self.c.vencimento), (9990, date(2026, 12, 20)))
        self.assertEqual(self.c.competencia, date(2026, 12, 1))
        self.assertContains(resp, "R$ 99,90")
        self.assertContains(resp, "Mensal")  # continua na versão da ficha do aluno
        self.assertEqual(gerar_cobrancas(date(2026, 12, 15)), 0)  # não cria outra para o mês

    def test_dados_invalidos_ficam_no_formulario(self):
        for dados, erro in (
            ({"valor": "0", "vencimento": "2026-12-20"}, "use Cancelar"),
            ({"valor": "1,250", "vencimento": "2026-12-20"}, "por exemplo 149,90"),
            ({"valor": "50", "vencimento": "9999-12-31"}, "Confira o ano"),
            ({"valor": "50", "vencimento": ""}, "obrigatório"),
        ):
            with self.subTest(dados):
                resp = self.enviar("editar", **dados)
                self.assertContains(resp, erro)
                self.assertContains(resp, "Salvar")
                self.assertEqual((self.c.valor_centavos, self.c.vencimento), (14000, date(2026, 12, 10)))

    def test_paga_ou_cancelada_nao_edita(self):
        for status in ("paga", "cancelada"):
            Cobranca.objects.update(status=status)
            resp = self.enviar("editar", valor="50", vencimento="2026-12-20")
            self.assertContains(resp, "Só dá para editar uma cobrança pendente.")
            self.assertEqual(self.c.valor_centavos, 14000)
            # outra aba já resolveu a cobrança: os erros do formulário não explicariam nada
            self.assertContains(self.enviar("editar", valor="0"), "Só dá para editar uma cobrança pendente.")

    def test_vencimento_novo_libera_os_lembretes(self):
        Notificacao.objects.create(organizacao=self.org, cobranca=self.c, tipo="antes", enviado_em=timezone.now())
        self.enviar("editar", valor="99,90", vencimento="2026-12-10")
        self.assertEqual(self.c.notificacoes.count(), 1)  # só o valor mudou
        self.enviar("editar", valor="99,90", vencimento="2026-12-20")
        self.assertEqual(self.c.notificacoes.count(), 0)

    def test_so_do_proprio_negocio(self):
        self.client.force_login(criar_org("B")[1])
        for acao, dados in (("editar", {"valor": "1", "vencimento": "2026-12-20"}), ("reabrir", {})):
            self.assertEqual(self.enviar(acao, **dados).status_code, 404)


class EditarComPixTest(ComPixMP):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def editar(self, valor="99,90", vencimento="2026-12-10"):
        url = reverse("cobranca_editar", args=[self.cobranca.pk])
        resp = self.client.post(url, {"valor": valor, "vencimento": vencimento})
        self.cobranca.refresh_from_db()
        return resp

    @patch(f"{API}.post")
    @patch(f"{API}.put")
    def test_valor_novo_troca_o_pix(self, put, post):
        put.return_value = resposta(200, {})
        post.return_value = resposta(201, pagamento_mp(pid="777"))
        self.editar()
        self.assertTrue(put.call_args.args[0].endswith("/v1/payments/555"))
        self.assertEqual((self.cobranca.gateway_id, self.cobranca.pix_copia_cola), ("", ""))
        criar_pix(self.cobranca.pk)
        self.assertEqual(post.call_args.kwargs["json"]["transaction_amount"], 99.9)

    @patch(f"{API}.put")
    def test_so_o_vencimento_mantem_o_pix(self, put):
        self.editar(valor="140,00", vencimento="2026-12-20")
        put.assert_not_called()
        self.assertEqual(self.cobranca.gateway_id, "555")
        self.assertEqual(self.cobranca.vencimento, date(2026, 12, 20))

    @patch(f"{API}.put", side_effect=requests.ConnectionError())
    def test_mercado_pago_fora_do_ar_nao_muda_nada(self, _):
        self.assertContains(self.editar(), "Não foi possível falar com o Mercado Pago")
        self.assertEqual((self.cobranca.valor_centavos, self.cobranca.gateway_id), (14000, "555"))

    @patch(f"{API}.get")
    @patch(f"{API}.put")
    def test_pix_ja_pago_vira_paga_com_o_valor_antigo(self, put, get):
        put.return_value = resposta(400, {})
        get.return_value = resposta(200, pagamento_mp(status="approved", ref=f"cobranca:{self.cobranca.pk}"))
        self.assertContains(self.editar(), "já tinha sido pago")
        self.assertEqual((self.cobranca.status, self.cobranca.valor_centavos), ("paga", 14000))

    def test_mercado_pago_desconectado_avisa_e_esquece_o_pix_antigo(self):
        """O código antigo cobraria o valor antigo na página de pagamento."""
        ContaMercadoPago.objects.all().delete()
        self.assertContains(self.editar(), "o Pix ainda pode ser pago")
        self.assertEqual((self.cobranca.valor_centavos, self.cobranca.pix_copia_cola), (9990, ""))

    @patch(f"{API}.post")
    @patch(f"{API}.put")
    def test_reabrir_gera_outro_pix(self, put, post):
        put.return_value = resposta(200, {})
        post.return_value = resposta(201, pagamento_mp(pid="777"))
        self.client.post(reverse("cobranca_cancelar", args=[self.cobranca.pk]))
        self.cobranca.refresh_from_db()
        self.assertEqual((self.cobranca.gateway_id, self.cobranca.pix_copia_cola), ("555", ""))
        resp = self.client.post(reverse("cobranca_reabrir", args=[self.cobranca.pk]))
        self.assertContains(resp, "Dar baixa")
        self.assertEqual(gerar_pix_pendentes(), 1)
        self.cobranca.refresh_from_db()
        self.assertEqual((self.cobranca.status, self.cobranca.gateway_id), ("pendente", "777"))
        self.assertTrue(post.call_args.kwargs["headers"]["X-Idempotency-Key"].endswith("-1"))

    def test_reabrir_mantem_o_pix_que_nao_pode_ser_cancelado(self):
        ContaMercadoPago.objects.all().delete()
        self.client.post(reverse("cobranca_cancelar", args=[self.cobranca.pk]))
        self.client.post(reverse("cobranca_reabrir", args=[self.cobranca.pk]))
        self.cobranca.refresh_from_db()
        self.assertEqual((self.cobranca.status, self.cobranca.gateway_id), ("pendente", "555"))


class ReabrirTest(Base):
    def test_cancelada_volta_para_pendente(self):
        self.assertContains(self.enviar("cancelar"), "Reabrir")
        self.assertNotContains(self.enviar("reabrir"), "Reabrir")
        self.assertEqual((self.c.status, self.c.cancelada_em), ("pendente", None))

    def test_so_cancelada(self):
        self.assertContains(self.enviar("reabrir"), "Só dá para reabrir uma cobrança cancelada.")


class DataDoPagamentoTest(Base):
    def baixa(self, **dados):
        return self.enviar("baixa", forma="dinheiro", **dados)

    def test_pergunta_com_hoje_preenchido(self):
        resp = self.client.get(reverse("cobranca_linha", args=[self.c.pk]), {"escolher": "forma"})
        hoje = f"{timezone.localdate():%Y-%m-%d}"
        self.assertContains(resp, f'name="recebido_em" value="{hoje}" max="{hoje}"')

    def test_conta_no_mes_em_que_entrou(self):
        mes_passado = timezone.localdate().replace(day=1) - timedelta(days=1)
        self.baixa(recebido_em=mes_passado.isoformat())
        self.assertEqual(self.c.status, "paga")
        self.assertEqual(timezone.localtime(self.c.pago_em).date(), mes_passado)
        self.assertEqual(self.client.get(reverse("dashboard")).context["resumo"]["recebido"], 0)

    def test_hoje_ou_vazio_guarda_a_hora(self):
        for dados in ({}, {"recebido_em": ""}, {"recebido_em": timezone.localdate().isoformat()}):
            with self.subTest(dados):
                Cobranca.objects.update(status="pendente", pago_em=None)
                self.baixa(**dados)
                self.assertLess(timezone.now() - self.c.pago_em, timedelta(minutes=1))

    def test_data_invalida_pergunta_de_novo(self):
        for data in ("2026-02-30", "ontem", "\x00"):
            with self.subTest(data):
                resp = self.baixa(recebido_em=data)
                self.assertContains(resp, "Confira a data do pagamento.")
                self.assertContains(resp, "Recebeu como?")
                self.assertEqual(self.c.status, "pendente")

    def test_futuro_pergunta_de_novo(self):
        resp = self.baixa(recebido_em=(timezone.localdate() + timedelta(days=1)).isoformat())
        self.assertContains(resp, "não pode estar no futuro")
        self.assertContains(resp, "Recebeu como?")

    def test_baixa_repetida_mostra_a_linha_paga(self):
        self.baixa()
        resp = self.baixa()
        self.assertContains(resp, "só dá para dar baixa em pendente")
        self.assertNotContains(resp, "Recebeu como?")

    def test_futuro_ou_ano_absurdo_nao_da_baixa(self):
        for dia in (timezone.localdate() + timedelta(days=1), date(26, 12, 1)):
            with self.subTest(dia), self.assertRaises(BaixaInvalida):
                dar_baixa_manual(self.c, "dinheiro", dia)
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, "pendente")
