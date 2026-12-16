import logging
from contextlib import contextmanager
from io import StringIO
from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.core.management import CommandError, call_command
from django.test import Client, TestCase, override_settings

ADMINS = ["dono@exemplo.com"]


@contextmanager
def logs_como_em_producao():
    """Nos testes o log fica em CRITICAL (settings.LOG_LEVEL); aqui volta a ERROR, sem sujar a saída."""
    loggers = [logging.getLogger(), logging.getLogger("django")]
    niveis = [lg.level for lg in loggers]
    consoles = [h for lg in loggers for h in lg.handlers if type(h) is logging.StreamHandler]
    niveis_console = [h.level for h in consoles]
    for lg in loggers:
        lg.setLevel(logging.ERROR)
    for h in consoles:
        h.setLevel(logging.CRITICAL + 1)
    try:
        yield
    finally:
        for lg, nivel in zip(loggers, niveis, strict=True):
            lg.setLevel(nivel)
        for h, nivel in zip(consoles, niveis_console, strict=True):
            h.setLevel(nivel)


@override_settings(ADMINS=ADMINS, DEBUG=False)
class AvisoDeErroTest(TestCase):
    def setUp(self):
        cache.clear()
        self.cliente = Client(raise_request_exception=False)

    def pagina_quebrada(self, erro=None):
        erro = erro or RuntimeError("quebrou")
        with logs_como_em_producao(), patch("apps.organizacoes.views.render", side_effect=erro):
            return self.cliente.get("/")

    def test_erro_500_manda_email_com_os_detalhes(self):
        resp = self.pagina_quebrada()
        self.assertEqual(resp.status_code, 500)
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.to, ADMINS)
        self.assertTrue(email.subject.startswith("[Mensalize] ERROR"))
        self.assertIn("RuntimeError", email.body)
        self.assertIn("quebrou", email.body)

    @override_settings(
        CHAVE_CRIPTOGRAFIA="chave-fernet-que-nao-pode-vazar",
        MERCADOPAGO_CLIENT_SECRET="segredo-que-nao-pode-vazar",
        SECRET_KEY="secret-key-que-nao-pode-vazar-" + "x" * 40,
    )
    def test_email_nao_mostra_segredos(self):
        self.pagina_quebrada()
        corpo = mail.outbox[0].body
        self.assertIn("CHAVE_CRIPTOGRAFIA = '********************'", corpo)
        for segredo in ("chave-fernet", "segredo-que-nao", "secret-key-que"):
            self.assertNotIn(segredo, corpo)

    def test_mesmo_erro_repetido_avisa_uma_vez(self):
        for _ in range(3):
            self.pagina_quebrada()
        self.assertEqual(len(mail.outbox), 1)

    def test_outro_erro_avisa_de_novo(self):
        self.pagina_quebrada(RuntimeError("um"))
        self.pagina_quebrada(ValueError("outro"))
        self.assertEqual(len(mail.outbox), 2)

    def test_depois_do_intervalo_avisa_de_novo(self):
        self.pagina_quebrada()
        cache.clear()  # simula o fim dos 10 minutos
        self.pagina_quebrada()
        self.assertEqual(len(mail.outbox), 2)

    def test_dominio_desconhecido_nao_avisa(self):
        # robôs mandam Host inventado o tempo todo: responde 400 e não vira alarme
        with logs_como_em_producao():
            resp = self.cliente.get("/entrar/", HTTP_HOST="robo.invalido")
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(mail.outbox, [])

    @override_settings(DEBUG=True)
    def test_em_desenvolvimento_nao_manda(self):
        self.pagina_quebrada()
        self.assertEqual(mail.outbox, [])

    def test_falha_no_envio_nao_derruba_a_pagina(self):
        with (
            patch("django.core.mail.mail_admins", side_effect=OSError("SMTP fora do ar")),
            patch.object(logging, "raiseExceptions", False),
        ):
            resp = self.pagina_quebrada()
        self.assertEqual(resp.status_code, 500)  # a página de erro normal, não uma exceção a mais

    @override_settings(URL_PUBLICA="https://m.exemplo.com")
    def test_falha_no_envio_nao_interrompe_a_rotina(self):
        with (
            logs_como_em_producao(),
            patch.object(logging, "raiseExceptions", False),
            patch("django.core.mail.mail_admins", side_effect=OSError("SMTP fora do ar")),
            patch("apps.financeiro.services.gerar_cobrancas", side_effect=RuntimeError("rotina quebrou")),
            patch("apps.financeiro.lembretes.enviar_lembretes", return_value=0) as lembretes,
            self.assertRaisesMessage(CommandError, "gerar_cobrancas"),
        ):
            call_command("rotina", stdout=StringIO())
        lembretes.assert_called_once()  # as etapas seguintes rodaram

    def test_sem_cache_avisa_mesmo_assim(self):
        with patch("config.avisos.cache.add", side_effect=Exception("banco fora do ar")):
            self.pagina_quebrada()
            self.pagina_quebrada()
        self.assertEqual(len(mail.outbox), 2)

    @override_settings(URL_PUBLICA="https://m.exemplo.com")  # sem ela, os lembretes também avisam (com razão)
    def test_falha_na_rotina_avisa(self):
        with (
            logs_como_em_producao(),
            patch("apps.financeiro.services.gerar_cobrancas", side_effect=RuntimeError("rotina quebrou")),
            self.assertRaises(CommandError),
        ):
            call_command("rotina", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Rotina: falha em gerar_cobrancas", mail.outbox[0].subject)
        self.assertIn("rotina quebrou", mail.outbox[0].body)

    def test_erro_sem_excecao_agrupa_pela_mensagem(self):
        log = logging.getLogger("apps.financeiro.services")
        with logs_como_em_producao():
            log.error("Não foi possível renovar o token do Mercado Pago de %s: %s", "Negócio A", "erro")
            log.error("Não foi possível renovar o token do Mercado Pago de %s: %s", "Negócio B", "erro")
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("Negócio A", mail.outbox[0].subject)


class ComandoTestarAvisoTest(TestCase):
    @override_settings(ADMINS=ADMINS)
    def test_manda_email_de_teste(self):
        saida = StringIO()
        call_command("testar_aviso_erro", stdout=saida)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ADMINS)
        self.assertEqual(mail.outbox[0].subject, "[Mensalize] Teste do aviso de erros")
        self.assertIn("dono@exemplo.com", saida.getvalue())

    @override_settings(ADMINS=[])
    def test_sem_destinatario_explica(self):
        with self.assertRaisesMessage(CommandError, "AVISO_ERROS_EMAIL"):
            call_command("testar_aviso_erro")
