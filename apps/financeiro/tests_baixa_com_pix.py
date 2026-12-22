"""Baixa manual em cobrança que tem Pix no Mercado Pago: ninguém pode pagar duas vezes sem aviso."""

import json
from datetime import timedelta
from unittest.mock import patch

import requests
from django.core import mail
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Cobranca, ContaMercadoPago, EventoWebhook
from .services import BaixaInvalida, cancelar_pix_de_baixas, criar_pix, dar_baixa_manual, desfazer_baixa
from .tests_mercadopago import MP_SETTINGS, BaseMP, ComPixMP, pagamento_mp, resposta

API = "apps.financeiro.gateways.mercadopago.requests"


class BaixaComPixTest(ComPixMP):
    def setUp(self):
        super().setUp()
        self.user.email = "dono@exemplo.com"
        self.user.save()
        self.client.force_login(self.user)
        self.put = self.simular("put", resposta(200, {}))
        self.get = self.simular("get", resposta(200, {}))

    def simular(self, metodo, retorno):
        simulador = patch(f"{API}.{metodo}", return_value=retorno)
        self.addCleanup(simulador.stop)
        return simulador.start()

    def situacao(self, status):
        return resposta(200, pagamento_mp(status=status, ref=f"cobranca:{self.cobranca.pk}"))

    def baixa(self):
        resp = self.client.post(reverse("cobranca_baixa", args=[self.cobranca.pk]), {"forma": "dinheiro"})
        self.cobranca.refresh_from_db()
        return resp

    def test_cancela_o_pix(self):
        resp = self.baixa()
        self.assertEqual(self.put.call_args.kwargs["json"], {"status": "cancelled"})
        self.assertTrue(self.put.call_args.args[0].endswith("/v1/payments/555"))
        self.assertEqual((self.cobranca.status, self.cobranca.forma_pagamento), ("paga", "dinheiro"))
        self.assertEqual((self.cobranca.gateway_id, self.cobranca.pix_copia_cola), ("", ""))
        self.assertNotContains(resp, "ainda pode ser pago")

    def test_pix_ja_pago_vira_paga_por_pix(self):
        """O aviso do Mercado Pago ainda não tinha chegado quando deram a baixa."""
        self.put.return_value = resposta(400, {})
        self.get.return_value = self.situacao("approved")
        self.assertContains(self.baixa(), "já tinha sido pago")
        self.assertEqual((self.cobranca.status, self.cobranca.forma_pagamento), ("paga", "pix"))
        self.assertFalse(self.cobranca.baixa_manual)
        self.assertIsNone(self.cobranca.pago_em_dobro_em)

    def test_pix_pago_com_valor_errado_nao_da_baixa(self):
        self.put.return_value = resposta(400, {})
        self.get.return_value = resposta(
            200, pagamento_mp(status="approved", valor=1.0, ref=f"cobranca:{self.cobranca.pk}")
        )
        with self.assertRaisesMessage(BaixaInvalida, "diferente do cobrado"):
            dar_baixa_manual(self.cobranca, "dinheiro")
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, "pendente")

    def test_mercado_pago_fora_do_ar_avisa_e_a_rotina_cancela_depois(self):
        self.put.side_effect = requests.ConnectionError()
        self.assertContains(self.baixa(), "o Pix ainda pode ser pago")
        self.assertEqual((self.cobranca.status, self.cobranca.gateway_id), ("paga", "555"))

        self.assertEqual(cancelar_pix_de_baixas(), 0)  # continua fora do ar
        self.put.side_effect = None
        self.assertEqual(cancelar_pix_de_baixas(), 1)
        self.assertEqual(cancelar_pix_de_baixas(), 0)
        self.cobranca.refresh_from_db()
        self.assertEqual((self.cobranca.status, self.cobranca.gateway_id), ("paga", ""))

    def test_rotina_nao_mexe_em_pix_pago_nem_vencido(self):
        Cobranca.objects.update(status="paga", forma_pagamento="pix")  # paga pelo próprio Pix
        self.assertEqual(cancelar_pix_de_baixas(), 0)
        Cobranca.objects.update(baixa_manual=True, pix_expira_em=timezone.now() - timedelta(hours=1))
        self.assertEqual(cancelar_pix_de_baixas(), 0)
        self.put.assert_not_called()

    def test_mercado_pago_desconectado(self):
        ContaMercadoPago.objects.all().delete()
        self.assertContains(self.baixa(), "o Pix ainda pode ser pago")
        self.assertEqual(self.cobranca.status, "paga")
        self.put.assert_not_called()

    def pagar_em_dobro(self):
        self.put.side_effect = requests.ConnectionError()  # o Pix ficou vivo
        self.baixa()
        self.put.side_effect = None
        self.get.return_value = self.situacao("approved")
        with self.captureOnCommitCallbacks(execute=True):
            self.notificar(notif_id="n-1")
        with self.captureOnCommitCallbacks(execute=True):
            self.notificar(notif_id="n-2")  # o Mercado Pago avisa mais de uma vez
        self.cobranca.refresh_from_db()

    def test_pagamento_em_dobro_avisa_na_tela_e_por_email(self):
        self.pagar_em_dobro()
        self.assertEqual((self.cobranca.status, self.cobranca.forma_pagamento), ("paga", "dinheiro"))
        self.assertIsNotNone(self.cobranca.pago_em_dobro_em)
        self.assertContains(self.client.get(reverse("cobrancas_lista")), "Paga duas vezes")
        self.assertIn("em dobro", EventoWebhook.objects.get(gateway_event_id="mp:n-1").erro)
        self.assertEqual([m.to for m in mail.outbox], [["dono@exemplo.com"]])
        self.assertIn("Pagamento em dobro", mail.outbox[0].subject)
        self.assertIn("R$ 140,00", mail.outbox[0].body)
        self.assertIn("(dinheiro)", mail.outbox[0].body)

    def test_falha_no_email_nao_derruba_o_webhook(self):
        with patch("apps.financeiro.avisos.send_mail", side_effect=OSError("smtp")):
            self.pagar_em_dobro()
        self.assertIsNotNone(self.cobranca.pago_em_dobro_em)

    def test_rotina_descobre_o_pagamento_em_dobro(self):
        self.put.side_effect = requests.ConnectionError()
        self.baixa()
        self.put.side_effect = None
        self.put.return_value = resposta(400, {})
        self.get.return_value = self.situacao("approved")
        cancelar_pix_de_baixas()
        self.cobranca.refresh_from_db()
        self.assertIsNotNone(self.cobranca.pago_em_dobro_em)

    def test_devolver_o_pix_deixa_so_a_baixa(self):
        self.pagar_em_dobro()
        self.get.return_value = self.situacao("refunded")
        self.notificar(notif_id="n-3")
        self.cobranca.refresh_from_db()
        self.assertEqual((self.cobranca.status, self.cobranca.forma_pagamento), ("paga", "dinheiro"))
        self.assertIsNone(self.cobranca.pago_em_dobro_em)

    def test_ficar_com_o_pix(self):
        self.pagar_em_dobro()
        self.assertContains(self.client.get(reverse("cobrancas_lista")), "Ficar com o Pix")
        self.client.post(reverse("cobranca_desfazer_baixa", args=[self.cobranca.pk]))
        self.cobranca.refresh_from_db()
        self.assertEqual((self.cobranca.status, self.cobranca.forma_pagamento), ("paga", "pix"))
        self.assertFalse(self.cobranca.baixa_manual)
        self.assertIsNone(self.cobranca.pago_em_dobro_em)


class PixDepoisDeDesfazerTest(ComPixMP):
    @patch(f"{API}.post")
    @patch(f"{API}.put")
    def test_novo_pix_usa_outra_chave(self, put, post):
        """Com a mesma chave de idempotência, o Mercado Pago devolveria o Pix cancelado."""
        put.return_value = resposta(200, {})
        post.return_value = resposta(201, pagamento_mp(pid="777"))
        Cobranca.objects.update(gateway_id="", pix_copia_cola="")
        chaves = []
        for _ in range(3):
            criar_pix(self.cobranca.pk)
            chaves.append(post.call_args.kwargs["headers"]["X-Idempotency-Key"])
            dar_baixa_manual(self.cobranca, "dinheiro")
            desfazer_baixa(self.cobranca)
        self.assertEqual(len(set(chaves)), 3)

    def test_cobranca_muito_atrasada_ganha_pix_valido(self):
        from .gateways.mercadopago import MercadoPagoGateway

        self.cobranca.vencimento = timezone.localdate() - timedelta(days=60)
        self.assertGreater(MercadoPagoGateway._calcular_expiracao(self.cobranca), timezone.now() + timedelta(days=9))


class WebhookMalformadoTest(BaseMP):
    """O endereço do webhook é público: corpo estranho não pode virar erro 500."""

    CORPOS = (
        b"[]",
        b"1",
        b'"x"',
        b"null",
        b'{"data":1}',
        b'{"data":"x"}',
        b'{"data":[1]}',
        b"\xff",
        b"{",
        b"[" * 200000,
    )

    def enviar(self, corpo, **cabecalhos):
        return self.client.post(
            reverse("webhook_mercadopago"), data=corpo, content_type="application/json", **cabecalhos
        )

    def test_responde_400(self):
        for corpo in self.CORPOS:
            with self.subTest(corpo[:20]):
                self.assertEqual(self.enviar(corpo).status_code, 400)
        with override_settings(MERCADOPAGO_WEBHOOK_SECRET="", DEBUG=False):
            self.assertEqual(self.enviar(b"[]").status_code, 400)

    def test_assinatura_com_caractere_estranho_da_401(self):
        self.assertEqual(self.enviar(b"{}", HTTP_X_SIGNATURE="ts=1,v1=\xe9").status_code, 401)
        corpo = json.dumps({"type": "payment", "data": {"id": "\ud800"}}).encode()
        self.assertEqual(self.enviar(corpo, HTTP_X_SIGNATURE="ts=1,v1=a").status_code, 401)

    def test_sem_dados_e_ignorado(self):
        for corpo in (b"", b"{}", b'{"data":null}'):
            resp = self.enviar(corpo, HTTP_X_SIGNATURE=self.assinatura_vazia(), HTTP_X_REQUEST_ID="r")
            self.assertEqual((resp.status_code, resp.content), (200, b"ignorado"))

    @staticmethod
    def assinatura_vazia():
        import hashlib
        import hmac

        v1 = hmac.new(MP_SETTINGS["MERCADOPAGO_WEBHOOK_SECRET"].encode(), b"request-id:r;ts:1;", hashlib.sha256)
        return f"ts=1,v1={v1.hexdigest()}"
