from datetime import date
from io import BytesIO
from unittest.mock import patch
from urllib.parse import urlencode
from wsgiref.util import setup_testing_defaults

import sentry_sdk
from django.core.handlers.wsgi import WSGIHandler
from django.core.signals import request_finished, request_started
from django.db import OperationalError, close_old_connections
from django.test import TestCase, override_settings
from django.urls import reverse
from sentry_sdk.transport import Transport

from apps.financeiro.models import Cobranca
from apps.financeiro.services import gerar_cobrancas
from apps.financeiro.tests import criar_org
from config import sentry


class SaudeTest(TestCase):
    def test_ok(self):
        resp = self.client.get("/saude/")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.content, b"ok")
        self.assertEqual(resp["Cache-Control"], "no-store")

    @override_settings(SECURE_SSL_REDIRECT=True, ALLOWED_HOSTS=["mensalize.com.br"])
    def test_responde_por_http_e_a_qualquer_host(self):
        # o healthcheck do Docker chama http://127.0.0.1:8000/saude/
        self.assertEqual(self.client.get("/saude/", HTTP_HOST="127.0.0.1:8000").status_code, 200)
        # o resto do site continua exigindo HTTPS e o domínio certo
        self.assertEqual(self.client.get("/entrar/", HTTP_HOST="mensalize.com.br").status_code, 301)
        self.assertEqual(self.client.get("/entrar/", HTTP_HOST="127.0.0.1:8000", secure=True).status_code, 400)

    def test_banco_fora_do_ar(self):
        with patch("config.saude.connection.cursor", side_effect=OperationalError("senha errada para o usuário x")):
            resp = self.client.get("/saude/")
        self.assertEqual(resp.status_code, 503)
        self.assertNotContains(resp, "senha", status_code=503)  # detalhes só no log

    def test_conexao_aberta_que_caiu(self):
        # o banco reiniciou: abrir o cursor funciona, a consulta não
        with patch("config.saude.connection.cursor") as cursor:
            cursor.return_value.__enter__.return_value.execute.side_effect = OperationalError("conexão fechada")
            self.assertEqual(self.client.get("/saude/").status_code, 503)

    def test_redis_fora_do_ar(self):
        with patch("config.saude.cache.get", side_effect=ConnectionError("redis")):
            self.assertEqual(self.client.get("/saude/").status_code, 503)

    def test_outras_paginas_nao_sao_afetadas(self):
        self.assertEqual(self.client.get("/saude/x/").status_code, 404)


class Capturador(Transport):
    def __init__(self, options=None):
        super().__init__(options)
        self.eventos = []

    def capture_envelope(self, envelope):
        self.eventos += [item.payload.json for item in envelope.items if item.type == "event"]


def desligar_sentry():
    sentry_sdk.get_client().close()
    sentry_sdk.get_global_scope().set_client(None)


class SentryTest(TestCase):
    def setUp(self):
        self.transporte = Capturador()
        ligado = sentry.iniciar(
            "https://chave@o0.ingest.sentry.io/0", ambiente="teste", versao="abc123", transport=self.transporte
        )
        self.assertTrue(ligado)
        self.addCleanup(desligar_sentry)
        self.org, self.user, _ = criar_org("A")
        self.user.email = "dono@exemplo.com"
        self.user.save()
        self.client.force_login(self.user)
        self.client.get(reverse("dashboard"))  # recebe o cookie do CSRF

    def wsgi(self, caminho, consulta="", dados=None):
        """Requisição pelo WSGIHandler, como o Gunicorn faz (o Client dos testes não passa pelo Sentry)."""
        corpo = urlencode(dados or {}).encode()
        cookies = self.client.cookies
        environ = {
            "REQUEST_METHOD": "POST" if dados else "GET",
            "PATH_INFO": caminho,
            "QUERY_STRING": consulta,
            "HTTP_HOST": "testserver",
            "HTTP_COOKIE": f"sessionid={cookies['sessionid'].value}; csrftoken={cookies['csrftoken'].value}",
            "HTTP_X_CSRFTOKEN": cookies["csrftoken"].value,
            "CONTENT_TYPE": "application/x-www-form-urlencoded",
            "CONTENT_LENGTH": str(len(corpo)),
            "wsgi.input": BytesIO(corpo),
        }
        setup_testing_defaults(environ)
        status = []
        # Como o Client dos testes: no início e no fim da requisição o Django fecharia
        # a conexão com o banco, e no PostgreSQL isso derruba a transação do teste
        request_started.disconnect(close_old_connections)
        request_finished.disconnect(close_old_connections)
        try:
            resposta = WSGIHandler()(environ, lambda s, h, exc_info=None: status.append(s))
            b"".join(resposta)
            resposta.close()
        finally:
            request_started.connect(close_old_connections)
            request_finished.connect(close_old_connections)
        return int(status[0].split()[0])

    def evento(self):
        sentry_sdk.flush()
        self.assertEqual(len(self.transporte.eventos), 1)
        return self.transporte.eventos[0]

    def test_erro_vai_sem_dados_pessoais(self):
        gerar_cobrancas(date(2026, 12, 5))
        c = Cobranca.objects.get()
        with patch("apps.financeiro.views.dar_baixa_manual", side_effect=RuntimeError("quebrou")):
            status = self.wsgi(reverse("cobranca_baixa", args=[c.pk]), dados={"forma": "dinheiro", "obs": "Aluno A"})
        self.assertEqual(status, 500)
        e = self.evento()
        self.assertEqual(e["exception"]["values"][-1]["type"], "RuntimeError")
        self.assertEqual((e["environment"], e["release"]), ("teste", "abc123"))
        self.assertEqual(e["tags"]["organizacao"], self.org.pk)
        self.assertEqual(e["transaction"], "/cobrancas/{pk}/baixa/")
        self.assertEqual(e["user"], {"id": self.user.pk})  # sem e-mail, usuário nem IP
        pedido = e["request"]
        self.assertEqual(pedido["method"], "POST")
        self.assertNotIn("data", pedido)  # corpo do formulário
        self.assertNotIn("cookies", pedido)
        tudo = str(e)
        sessao = self.client.cookies["sessionid"].value
        for dado in ("dono@exemplo.com", "dono-A", "Aluno A", sessao):
            self.assertNotIn(dado, tudo)

    def test_token_do_link_de_pagamento_nao_vai(self):
        with patch("apps.financeiro.views.get_object_or_404", side_effect=RuntimeError("quebrou")):
            self.assertEqual(self.wsgi("/pagar/TOKEN-SECRETO-123/", "origem=whatsapp"), 500)
        e = self.evento()
        self.assertNotIn("TOKEN-SECRETO-123", str(e))
        self.assertEqual(e["request"]["url"], "http://testserver/pagar/[token]/")

    def test_sem_dsn_fica_desligado(self):
        with patch("config.sentry.sentry_sdk.init") as init:
            self.assertFalse(sentry.iniciar("", ambiente="producao"))
        init.assert_not_called()

    def test_desligado_fora_de_producao(self):
        from django.conf import settings

        self.assertFalse(settings.SENTRY_LIGADO)  # os testes rodam sem SENTRY_DSN


class TestarSentryTest(TestCase):
    def test_sem_dsn_explica_o_que_fazer(self):
        from django.core.management import CommandError, call_command

        with self.assertRaisesMessage(CommandError, "defina SENTRY_DSN"):
            call_command("testar_sentry")

    def test_envia_o_evento(self):
        from io import StringIO

        from django.core.management import call_command

        transporte = Capturador()
        sentry.iniciar("https://chave@o0.ingest.sentry.io/0", ambiente="teste", transport=transporte)
        self.addCleanup(desligar_sentry)
        saida = StringIO()
        with override_settings(SENTRY_LIGADO=True):
            call_command("testar_sentry", stdout=saida)
        self.assertEqual(len(transporte.eventos), 1)
        self.assertIn(transporte.eventos[0]["event_id"], saida.getvalue())
