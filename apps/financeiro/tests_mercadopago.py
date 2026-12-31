"""Testes da integração com o Mercado Pago. Toda chamada HTTP é simulada."""

import hashlib
import hmac
import json
from datetime import date, timedelta
from io import StringIO
from unittest.mock import MagicMock, patch

from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .gateways import mercadopago as mp
from .gateways.base import GatewayErro
from .models import Cobranca, ContaMercadoPago, EventoWebhook
from .services import (
    criar_pix,
    gerar_cobrancas,
    gerar_pix_pendentes,
    renovar_tokens_vencendo,
    reprocessar_webhooks_pendentes,
)
from .tests import criar_org

MP_SETTINGS = dict(
    MERCADOPAGO_CLIENT_ID="123",
    MERCADOPAGO_CLIENT_SECRET="segredo-app",
    MERCADOPAGO_WEBHOOK_SECRET="segredo-webhook",
    URL_PUBLICA="https://mensalize.exemplo.com",
)


def resposta(status=200, dados=None):
    r = MagicMock(status_code=status, text=json.dumps(dados or {}))
    r.json.return_value = dados or {}
    return r


def conectar(org, user_id="9001", token="APP_USR-token-a"):
    conta = ContaMercadoPago(organizacao=org, mp_user_id=user_id, expira_em=timezone.now() + timedelta(days=170))
    conta.access_token = token
    conta.refresh_token = "TG-refresh"
    conta.save()
    return conta


def pagamento_mp(pid="555", status="pending", valor=140.0, ref="cobranca:1", aprovado_em=None):
    return {
        "id": int(pid),
        "status": status,
        "transaction_amount": valor,
        "external_reference": ref,
        "date_approved": aprovado_em,
        "date_of_expiration": (timezone.localtime() + timedelta(days=20)).isoformat(timespec="milliseconds"),
        "point_of_interaction": {"transaction_data": {"qr_code": "00020126...PIX", "qr_code_base64": "iVBORw0KGgo="}},
    }


def assinar(data_id, request_id, ts="1700000000", segredo="segredo-webhook"):
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    v1 = hmac.new(segredo.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return f"ts={ts},v1={v1}"


@override_settings(**MP_SETTINGS, DIAS_ANTECEDENCIA_COBRANCA=7)
class BaseMP(TestCase):
    def setUp(self):
        self.org, self.user, self.matricula = criar_org("A")
        self.matricula.aluno.responsavel_email = "mae@exemplo.com"
        self.matricula.aluno.save()
        gerar_cobrancas(date(2026, 12, 5))
        self.cobranca = Cobranca.objects.get()


class TokensTest(BaseMP):
    def test_tokens_ficam_criptografados_no_banco(self):
        conta = conectar(self.org, token="APP_USR-segredo-real")
        bruto = ContaMercadoPago.objects.filter(pk=conta.pk).values_list("access_token_cripto", flat=True)[0]
        self.assertNotIn("APP_USR-segredo-real", bruto)
        self.assertEqual(ContaMercadoPago.objects.get(pk=conta.pk).access_token, "APP_USR-segredo-real")

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_renova_token_perto_de_expirar_e_guarda_novo_refresh(self, post):
        conta = conectar(self.org)
        conta.expira_em = timezone.now() + timedelta(days=5)
        conta.save()
        post.return_value = resposta(
            200,
            {
                "access_token": "APP_USR-novo",
                "refresh_token": "TG-novo",
                "user_id": 9001,
                "expires_in": 15552000,
            },
        )
        self.assertEqual(renovar_tokens_vencendo(), 1)
        enviado = post.call_args.kwargs["json"]
        self.assertEqual(enviado["grant_type"], "refresh_token")
        self.assertEqual(enviado["refresh_token"], "TG-refresh")
        conta.refresh_from_db()
        self.assertEqual(conta.access_token, "APP_USR-novo")
        self.assertEqual(conta.refresh_token, "TG-novo")
        self.assertGreater(conta.expira_em, timezone.now() + timedelta(days=170))

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_pix_recusado_nao_perde_o_token_novo(self, post):
        """O refresh token só vale uma vez. Renovar no meio da geração do Pix perdia o novo
        quando o Mercado Pago recusava a cobrança (a transação é desfeita)."""
        conta = conectar(self.org)
        conta.expira_em = timezone.now() + timedelta(days=29)
        conta.save()
        novo = {"access_token": "APP_USR-novo", "refresh_token": "TG-novo", "user_id": 9001, "expires_in": 15552000}

        def responder(url, **_):
            return resposta(200, novo) if url.endswith("/oauth/token") else resposta(400, {"message": "recusado"})

        post.side_effect = responder
        self.assertEqual(gerar_pix_pendentes(), 0)  # ainda faltam 29 dias: usa o token atual
        self.assertEqual([c.args[0].endswith("/v1/payments") for c in post.call_args_list], [True])

        call_command("rotina", stdout=StringIO())
        conta.refresh_from_db()
        self.assertEqual((conta.access_token, conta.refresh_token), ("APP_USR-novo", "TG-novo"))
        # A rotina renova primeiro, e o Pix já sai com o token novo
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer APP_USR-novo")

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_token_quase_vencido_renova_na_hora(self, post):
        """Último recurso, se a rotina ficou parada."""
        conta = conectar(self.org)
        conta.expira_em = timezone.now() + timedelta(hours=2)
        conta.save()
        novo = {"access_token": "APP_USR-novo", "refresh_token": "TG-novo", "user_id": 9001, "expires_in": 15552000}
        post.side_effect = [resposta(200, novo), resposta(201, pagamento_mp())]
        criar_pix(self.cobranca.pk)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer APP_USR-novo")


class OAuthTest(BaseMP):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.user)

    def test_conectar_redireciona_com_state(self):
        resp = self.client.post(reverse("mp_conectar"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("auth.mercadopago.com.br/authorization", resp.url)
        self.assertIn("client_id=123", resp.url)
        self.assertIn("state=" + self.client.session["mp_oauth_state"], resp.url)
        self.assertIn(
            "redirect_uri=https%3A%2F%2Fmensalize.exemplo.com%2Fintegracoes%2Fmercadopago%2Fretorno%2F", resp.url
        )

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_retorno_com_state_errado_nao_conecta(self, post):
        self.client.post(reverse("mp_conectar"))
        self.client.get(reverse("mp_retorno"), {"code": "TG-abc", "state": "forjado"})
        post.assert_not_called()
        self.assertFalse(ContaMercadoPago.objects.exists())

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_retorno_valido_conecta(self, post):
        post.return_value = resposta(
            200,
            {
                "access_token": "APP_USR-x",
                "refresh_token": "TG-y",
                "user_id": 777,
                "expires_in": 15552000,
                "live_mode": True,
            },
        )
        self.client.post(reverse("mp_conectar"))
        state = self.client.session["mp_oauth_state"]
        resp = self.client.get(reverse("mp_retorno"), {"code": "TG-abc", "state": state}, follow=True)
        self.assertContains(resp, "Mercado Pago conectado")
        self.assertEqual(post.call_args.kwargs["json"]["code"], "TG-abc")
        conta = ContaMercadoPago.objects.get(organizacao=self.org)
        self.assertEqual(conta.mp_user_id, "777")
        self.assertEqual(conta.access_token, "APP_USR-x")

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_mesma_conta_mp_nao_conecta_em_dois_negocios(self, post):
        org_b, _, _ = criar_org("B")
        conectar(org_b, user_id="777")
        post.return_value = resposta(
            200, {"access_token": "a", "refresh_token": "b", "user_id": 777, "expires_in": 100}
        )
        self.client.post(reverse("mp_conectar"))
        state = self.client.session["mp_oauth_state"]
        resp = self.client.get(reverse("mp_retorno"), {"code": "c", "state": state}, follow=True)
        self.assertContains(resp, "já está conectada a outro negócio")
        self.assertFalse(ContaMercadoPago.objects.filter(organizacao=self.org).exists())

    def test_desconectar(self):
        conectar(self.org)
        self.client.post(reverse("mp_desconectar"))
        self.assertFalse(ContaMercadoPago.objects.exists())


class CriarPixTest(BaseMP):
    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_cria_pix_com_dados_certos(self, post):
        conectar(self.org, token="APP_USR-da-escolinha")
        post.return_value = resposta(201, pagamento_mp(ref=f"cobranca:{self.cobranca.pk}"))
        c = criar_pix(self.cobranca.pk)
        self.assertEqual(c.gateway_id, "555")
        self.assertEqual(c.pix_copia_cola, "00020126...PIX")
        self.assertTrue(c.pix_qr_code_base64)
        kw = post.call_args.kwargs
        self.assertEqual(kw["headers"]["Authorization"], "Bearer APP_USR-da-escolinha")
        self.assertTrue(kw["headers"]["X-Idempotency-Key"].startswith(f"mensalize-{self.cobranca.pk}-"))
        corpo = kw["json"]
        self.assertEqual(corpo["transaction_amount"], 140.0)
        self.assertEqual(corpo["payment_method_id"], "pix")
        self.assertEqual(corpo["external_reference"], f"cobranca:{self.cobranca.pk}")
        self.assertEqual(corpo["payer"]["email"], "mae@exemplo.com")
        self.assertEqual(corpo["notification_url"], "https://mensalize.exemplo.com/webhooks/mercadopago/")

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_nao_cria_de_novo_se_ja_tem_pix_valido(self, post):
        conectar(self.org)
        post.return_value = resposta(201, pagamento_mp())
        criar_pix(self.cobranca.pk)
        criar_pix(self.cobranca.pk)
        self.assertEqual(post.call_count, 1)

    def test_expiracao_respeita_limite_do_mercado_pago(self):
        self.cobranca.vencimento = timezone.localdate() + timedelta(days=60)
        expira = mp.MercadoPagoGateway._calcular_expiracao(self.cobranca)
        self.assertLessEqual(expira, timezone.now() + timedelta(days=29, minutes=1))

    def test_sem_email_explica_o_que_falta(self):
        conectar(self.org)
        aluno = self.matricula.aluno
        aluno.email = aluno.responsavel_email = ""
        aluno.save()
        with self.assertRaisesMessage(GatewayErro, "Cadastre o e-mail"):
            criar_pix(self.cobranca.pk)

    def test_sem_mercado_pago_conectado(self):
        with self.assertRaises(GatewayErro):
            criar_pix(self.cobranca.pk)

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_gerar_pix_pendentes_so_para_quem_conectou(self, post):
        org_b, _, _ = criar_org("B")
        gerar_cobrancas(date(2026, 12, 5))
        conectar(self.org)
        post.return_value = resposta(201, pagamento_mp())
        self.assertEqual(gerar_pix_pendentes(), 1)
        self.assertEqual(Cobranca.objects.get(organizacao=org_b).pix_copia_cola, "")

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_pagina_publica_gera_pix_na_hora(self, post):
        conectar(self.org)
        post.return_value = resposta(201, pagamento_mp())
        resp = self.client.get(reverse("pagar", args=[self.cobranca.token_publico]))
        self.assertContains(resp, "00020126...PIX")
        self.assertContains(resp, "data:image/png;base64,iVBORw0KGgo=")

    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_pagina_publica_com_erro_do_gateway_nao_quebra(self, post):
        conectar(self.org)
        post.return_value = resposta(400, {"message": "erro"})
        with self.assertLogs("apps.financeiro.views", "WARNING") as logs:
            resp = self.client.get(reverse("pagar", args=[self.cobranca.token_publico]))
        self.assertEqual(resp.status_code, 200)
        # quem paga vê uma mensagem simples; o motivo técnico fica no log para quem cobra
        self.assertContains(resp, "Não deu para gerar o código Pix agora")
        self.assertNotContains(resp, "não aceitou gerar o Pix")
        self.assertIn("não aceitou gerar o Pix", logs.output[0])


class AssinaturaTest(TestCase):
    def test_assinatura_valida(self):
        self.assertTrue(mp.assinatura_valida(assinar("123", "req-1"), "req-1", "123", "segredo-webhook"))

    def test_assinatura_com_segredo_errado(self):
        self.assertFalse(
            mp.assinatura_valida(assinar("123", "req-1", segredo="outro"), "req-1", "123", "segredo-webhook")
        )

    def test_assinatura_de_outro_pagamento(self):
        self.assertFalse(mp.assinatura_valida(assinar("123", "req-1"), "req-1", "999", "segredo-webhook"))

    def test_sem_header(self):
        self.assertFalse(mp.assinatura_valida("", "req-1", "123", "segredo-webhook"))


class ComPixMP(BaseMP):
    """Cobrança com Pix já gerado numa conta Mercado Pago conectada."""

    def setUp(self):
        super().setUp()
        conectar(self.org, token="APP_USR-da-escolinha")
        self.cobranca.gateway_id = "555"
        self.cobranca.pix_copia_cola = "00020126...PIX"
        self.cobranca.save()

    def notificar(self, data_id="555", notif_id="n-1", assinatura=None, tipo="payment"):
        corpo = {"id": notif_id, "type": tipo, "action": "payment.updated", "data": {"id": data_id}}
        return self.client.post(
            f"{reverse('webhook_mercadopago')}?data.id={data_id}&type={tipo}",
            data=json.dumps(corpo),
            content_type="application/json",
            HTTP_X_SIGNATURE=assinatura if assinatura is not None else assinar(data_id, "req-1"),
            HTTP_X_REQUEST_ID="req-1",
        )


class WebhookTest(ComPixMP):
    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_pagamento_aprovado_da_baixa(self, get):
        get.return_value = resposta(
            200,
            pagamento_mp(
                status="approved",
                ref=f"cobranca:{self.cobranca.pk}",
                aprovado_em="2026-12-12T10:30:00.000-03:00",
            ),
        )
        resp = self.notificar()
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer APP_USR-da-escolinha")
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PAGA)
        self.assertEqual(self.cobranca.forma_pagamento, "pix")
        self.assertEqual(timezone.localtime(self.cobranca.pago_em).strftime("%d/%m %H:%M"), "12/12 10:30")
        self.assertIsNotNone(EventoWebhook.objects.get().processado_em)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_assinatura_invalida_e_recusada(self, get):
        resp = self.notificar(assinatura="ts=1,v1=falsa")
        self.assertEqual(resp.status_code, 401)
        get.assert_not_called()
        self.assertFalse(EventoWebhook.objects.exists())

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_notificacao_repetida_processa_uma_vez(self, get):
        get.return_value = resposta(200, pagamento_mp(status="approved", ref=f"cobranca:{self.cobranca.pk}"))
        self.notificar()
        self.notificar()
        self.assertEqual(get.call_count, 1)
        self.assertEqual(EventoWebhook.objects.count(), 1)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_nao_confia_no_corpo_consulta_a_api(self, get):
        # O webhook diz "payment.updated", mas a API diz que ainda está pendente
        get.return_value = resposta(200, pagamento_mp(status="pending", ref=f"cobranca:{self.cobranca.pk}"))
        self.notificar()
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PENDENTE)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_valor_diferente_nao_da_baixa(self, get):
        get.return_value = resposta(200, pagamento_mp(status="approved", valor=1.0, ref=f"cobranca:{self.cobranca.pk}"))
        self.notificar()
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PENDENTE)
        self.assertIn("diferente", EventoWebhook.objects.get().erro)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_referencia_de_outra_cobranca_nao_da_baixa(self, get):
        get.return_value = resposta(200, pagamento_mp(status="approved", ref="cobranca:99999"))
        self.notificar()
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PENDENTE)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_pix_cancelado_libera_novo(self, get):
        get.return_value = resposta(200, pagamento_mp(status="cancelled", ref=f"cobranca:{self.cobranca.pk}"))
        self.notificar()
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.gateway_id, "")
        self.assertEqual(self.cobranca.pix_copia_cola, "")

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_estorno_volta_para_pendente(self, get):
        get.return_value = resposta(200, pagamento_mp(status="approved", ref=f"cobranca:{self.cobranca.pk}"))
        self.notificar(notif_id="n-1")
        get.return_value = resposta(200, pagamento_mp(status="refunded", ref=f"cobranca:{self.cobranca.pk}"))
        self.notificar(notif_id="n-2")
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PENDENTE)

    def test_outros_tipos_sao_ignorados(self):
        resp = self.notificar(tipo="merchant_order", assinatura=assinar("555", "req-1"))
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(EventoWebhook.objects.exists())

    def test_pagamento_desconhecido_nao_quebra(self):
        resp = self.notificar(data_id="123456", assinatura=assinar("123456", "req-1"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("nenhuma cobrança", EventoWebhook.objects.get().erro)

    @override_settings(MERCADOPAGO_WEBHOOK_SECRET="", DEBUG=False)
    def test_sem_segredo_em_producao_recusa(self):
        self.assertEqual(self.notificar().status_code, 503)


class WebhookComFalhaTest(ComPixMP):
    """Mercado Pago fora do ar: o evento fica guardado e a rotina tenta de novo."""

    def aprovado(self):
        return resposta(200, pagamento_mp(status="approved", ref=f"cobranca:{self.cobranca.pk}"))

    def receber_com_falha(self, ha=timedelta(minutes=10)):
        with patch("apps.financeiro.gateways.mercadopago.requests.get", return_value=resposta(500)):
            resp = self.notificar()
        evento = EventoWebhook.objects.get()
        EventoWebhook.objects.filter(pk=evento.pk).update(recebido_em=timezone.now() - ha)
        return resp, evento

    def test_responde_200_e_guarda_o_erro(self):
        resp, evento = self.receber_com_falha()
        self.assertEqual(resp.status_code, 200)  # senão o Mercado Pago reenvia a mesma notificação
        evento.refresh_from_db()
        self.assertIsNone(evento.processado_em)
        self.assertTrue(evento.erro)
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PENDENTE)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_rotina_processa_quando_a_api_volta(self, get):
        _, evento = self.receber_com_falha()
        get.return_value = self.aprovado()
        self.assertEqual(reprocessar_webhooks_pendentes(), 1)
        evento.refresh_from_db()
        self.assertIsNotNone(evento.processado_em)
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PAGA)
        # Já processado: não consulta de novo
        self.assertEqual(reprocessar_webhooks_pendentes(), 0)
        self.assertEqual(get.call_count, 1)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_api_ainda_fora_nao_quebra(self, get):
        self.receber_com_falha()
        get.return_value = resposta(500)
        self.assertEqual(reprocessar_webhooks_pendentes(), 0)
        self.assertIsNone(EventoWebhook.objects.get().processado_em)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_recem_chegado_fica_para_depois(self, get):
        self.receber_com_falha(ha=timedelta(seconds=30))
        get.return_value = self.aprovado()
        self.assertEqual(reprocessar_webhooks_pendentes(), 0)
        get.assert_not_called()

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_desiste_depois_de_3_dias(self, get):
        self.receber_com_falha(ha=timedelta(days=3, minutes=1))
        get.return_value = self.aprovado()
        self.assertEqual(reprocessar_webhooks_pendentes(), 0)
        get.assert_not_called()


class ComandoTestarMercadoPagoTest(TestCase):
    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    @patch("apps.financeiro.gateways.mercadopago.requests.post")
    def test_comando_roda_e_desfaz(self, post, get):
        def criar(url, json, **kw):
            dados = pagamento_mp(pid="777", ref=json["external_reference"], valor=json["transaction_amount"])
            get.return_value = resposta(200, dados)
            return resposta(201, dados)

        post.side_effect = criar
        saida = StringIO()
        with patch.dict("os.environ", {"MERCADOPAGO_TOKEN_TESTE": "APP_USR-teste"}):
            call_command("testar_mercadopago", stdout=saida)
        texto = saida.getvalue()
        self.assertIn("pagamento 777 criado", texto)
        self.assertIn("Integração respondeu como esperado", texto)
        self.assertEqual(post.call_args.kwargs["headers"]["Authorization"], "Bearer APP_USR-teste")
        self.assertFalse(Cobranca.objects.exists())
        self.assertFalse(ContaMercadoPago.objects.exists())


class CancelarComPixTest(ComPixMP):
    """Cancelar uma cobrança com Pix gerado cancela o Pix no Mercado Pago antes."""

    def cancelar(self):
        from .services import cancelar_cobranca

        cancelar_cobranca(self.cobranca)
        self.cobranca.refresh_from_db()

    @patch("apps.financeiro.gateways.mercadopago.requests.put")
    def test_cancela_no_gateway(self, put):
        put.return_value = resposta(200, pagamento_mp(status="cancelled"))
        self.cancelar()
        self.assertTrue(put.call_args.args[0].endswith("/v1/payments/555"))
        self.assertEqual(put.call_args.kwargs["json"], {"status": "cancelled"})
        self.assertEqual(put.call_args.kwargs["headers"]["Authorization"], "Bearer APP_USR-da-escolinha")
        self.assertEqual(self.cobranca.status, Cobranca.Status.CANCELADA)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    @patch("apps.financeiro.gateways.mercadopago.requests.put")
    def test_pix_ja_pago_vira_paga_em_vez_de_cancelada(self, put, get):
        put.return_value = resposta(400, {"message": "cannot cancel"})
        get.return_value = resposta(200, pagamento_mp(status="approved", ref=f"cobranca:{self.cobranca.pk}"))
        self.client.force_login(self.user)
        resp = self.client.post(reverse("cobranca_cancelar", args=[self.cobranca.pk]))
        self.assertContains(resp, "já tinha sido pago")
        self.cobranca.refresh_from_db()
        self.assertEqual((self.cobranca.status, self.cobranca.forma_pagamento), ("paga", "pix"))

    @patch("apps.financeiro.gateways.mercadopago.requests.put")
    def test_mercado_pago_desconectado_avisa_que_o_pix_ainda_vale(self, put):
        ContaMercadoPago.objects.all().delete()
        self.client.force_login(self.user)
        resp = self.client.post(reverse("cobranca_cancelar", args=[self.cobranca.pk]))
        self.assertContains(resp, "o Pix ainda pode ser pago")
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.CANCELADA)
        put.assert_not_called()

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    @patch("apps.financeiro.gateways.mercadopago.requests.put")
    def test_pix_ja_cancelado_la_segue(self, put, get):
        put.return_value = resposta(400, {})
        get.return_value = resposta(200, pagamento_mp(status="cancelled", ref=f"cobranca:{self.cobranca.pk}"))
        self.cancelar()
        self.assertEqual(self.cobranca.status, Cobranca.Status.CANCELADA)

    @patch("apps.financeiro.gateways.mercadopago.requests.put")
    def test_erro_de_rede_mostra_mensagem_na_linha(self, put):
        import requests

        put.side_effect = requests.ConnectionError()
        self.client.force_login(self.user)
        resp = self.client.post(reverse("cobranca_cancelar", args=[self.cobranca.pk]), HTTP_HX_REQUEST="true")
        self.assertContains(resp, "Não foi possível falar com o Mercado Pago")
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PENDENTE)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    @patch("apps.financeiro.gateways.mercadopago.requests.put")
    def test_pix_pago_depois_de_cancelar_vira_paga(self, put, get):
        put.return_value = resposta(200, {})
        self.cancelar()
        get.return_value = resposta(200, pagamento_mp(status="approved", ref=f"cobranca:{self.cobranca.pk}"))
        self.notificar()
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PAGA)
        self.assertFalse(self.cobranca.baixa_manual)
        self.assertIn("cancelada", EventoWebhook.objects.get().erro)

    @patch("apps.financeiro.gateways.mercadopago.requests.get")
    def test_estorno_nao_desfaz_baixa_manual(self, get):
        from .services import dar_baixa_manual

        dar_baixa_manual(self.cobranca, "dinheiro")
        get.return_value = resposta(200, pagamento_mp(status="refunded", ref=f"cobranca:{self.cobranca.pk}"))
        self.notificar()
        self.cobranca.refresh_from_db()
        self.assertEqual(self.cobranca.status, Cobranca.Status.PAGA)
