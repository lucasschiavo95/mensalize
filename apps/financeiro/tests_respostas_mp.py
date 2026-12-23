"""O Mercado Pago (ou algo no caminho) responde coisa estranha: vira aviso, nunca erro 500."""

from unittest.mock import patch

import requests
from django.urls import reverse

from .gateways.base import GatewayErro
from .models import Cobranca, ContaMercadoPago
from .services import gateway_da_organizacao
from .tests_mercadopago import BaseMP, conectar, pagamento_mp, resposta

API = "apps.financeiro.gateways.mercadopago.requests"


def ilegivel():
    r = resposta(200)
    r.json.side_effect = requests.exceptions.JSONDecodeError("Expecting value", "<html>", 0)
    return r


def com_corpo(corpo):
    r = resposta(200)
    r.json.return_value = corpo
    return r


class RetornoDaConexaoTest(BaseMP):
    def retorno(self, resp_mp, state=None):
        self.client.force_login(self.user)
        self.client.post(reverse("mp_conectar"))
        state = state or self.client.session["mp_oauth_state"]
        with patch(f"{API}.post", return_value=resp_mp) as post:
            resp = self.client.get(reverse("mp_retorno"), {"code": "c", "state": state}, follow=True)
        self.assertFalse(ContaMercadoPago.objects.exists())
        return resp, post

    def test_autorizacao_incompleta(self):
        completa = {"access_token": "APP_USR-segredo", "refresh_token": "TG-segredo", "user_id": 7}
        for falta in completa:
            corpo = {k: v for k, v in completa.items() if k != falta}
            with self.subTest(falta), self.assertLogs("apps.financeiro", "ERROR") as log:
                self.assertContains(self.retorno(resposta(200, corpo))[0], "não enviou a autorização completa")
                self.assertIn(falta, log.output[0])
                self.assertNotIn("segredo", log.output[0])  # tokens não vão para o log nem para o e-mail

    def test_corpo_ilegivel(self):
        for r in (ilegivel(), com_corpo([])):
            self.assertContains(self.retorno(r)[0], "respondeu algo inesperado")

    def test_state_com_acento_ou_simbolo(self):
        for state in ("é", "😀"):
            resp, post = self.retorno(resposta(200), state=state)
            self.assertContains(resp, "expirou ou é inválida")
            post.assert_not_called()


class RespostaDoPagamentoTest(BaseMP):
    def setUp(self):
        super().setUp()
        conectar(self.org)

    def test_pagina_de_pagamento_continua_abrindo(self):
        sem_id = pagamento_mp()
        del sem_id["id"]
        for r in (ilegivel(), com_corpo(None), resposta(200, sem_id)):
            with patch(f"{API}.post", return_value=r):
                resp = self.client.get(reverse("pagar", args=[self.cobranca.token_publico]))
            self.assertEqual(resp.status_code, 200)
            self.assertTrue(resp.context["erro_pix"])
            self.assertEqual(Cobranca.objects.get().gateway_id, "")

    def test_consulta(self):
        gateway = gateway_da_organizacao(self.org)
        with patch(f"{API}.get", return_value=ilegivel()), self.assertRaises(GatewayErro):
            gateway.consultar("555")
        with patch(f"{API}.get", return_value=resposta(200, {"status": "pending", "transaction_amount": None})):
            self.assertEqual(gateway.consultar("555").valor_centavos, 0)
