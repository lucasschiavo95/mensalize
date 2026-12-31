"""E-mail pela API do Brevo (o Railway bloqueia SMTP nos planos abaixo do Pro)."""

from email.header import decode_header, make_header
from email.utils import formataddr
from unittest.mock import patch

import requests
from django.contrib.auth.models import User
from django.core.mail import EmailMessage, mail_admins, send_mail
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from config.checks import verificar_producao
from config.emails import URL, BrevoErro, _endereco

from .tests_deploy import configuracao

BREVO = {"default": {"BACKEND": "config.emails.BrevoBackend", "OPTIONS": {"api_key": "xkeysib-teste"}}}


def resposta(status=201, texto='{"messageId": "1"}'):
    r = requests.Response()
    r.status_code = status
    r._content = texto.encode()
    return r


@override_settings(MAILERS=BREVO, DEFAULT_FROM_EMAIL="Mensalize <avisos@m.com>")
class BrevoTest(TestCase):
    def setUp(self):
        p = patch("requests.Session.post", return_value=resposta())
        self.post = p.start()
        self.addCleanup(p.stop)

    def test_formato_do_lembrete(self):
        remetente = formataddr(("Escola São João via Mensalize", "avisos@m.com"))
        enviados = EmailMessage("Vence amanhã", "Olá!", remetente, ["mae@x.com"], reply_to=["dona@x.com"]).send()
        self.assertEqual(enviados, 1)
        (url,), k = self.post.call_args
        self.assertEqual(url, URL)
        self.assertEqual(k["headers"], {"api-key": "xkeysib-teste"})
        self.assertEqual(k["timeout"], 10)
        self.assertEqual(
            k["json"],
            {
                "sender": {"name": "Escola São João via Mensalize", "email": "avisos@m.com"},
                "to": [{"email": "mae@x.com"}],
                "replyTo": {"email": "dona@x.com"},
                "subject": "Vence amanhã",
                "textContent": "Olá!",
            },
        )

    def test_nome_com_acento_e_virgula_vai_codificado(self):
        # sem isso, o Brevo descarta o nome
        nome = _endereco(formataddr(("Dança, Cia & Ação", "a@m.com")))["name"]
        self.assertTrue(nome.isascii())
        self.assertEqual(str(make_header(decode_header(nome))), "Dança, Cia & Ação")

    def test_html_e_copia(self):
        send_mail("A", "texto", None, ["x@x.com"], html_message="<p>oi</p>")
        self.assertEqual(self.post.call_args.kwargs["json"]["htmlContent"], "<p>oi</p>")
        EmailMessage("A", "b", None, ["x@x.com"], bcc=["y@x.com"], cc=["z@x.com"]).send()
        dados = self.post.call_args.kwargs["json"]
        self.assertEqual((dados["cc"], dados["bcc"]), ([{"email": "z@x.com"}], [{"email": "y@x.com"}]))
        self.assertNotIn("attachment", dados)

    def test_anexo_vai_em_base64(self):
        anexos = [("a.txt", "olá", "text/plain"), ("b.pdf", b"\xff\x00", "application/pdf")]
        EmailMessage("A", "b", None, ["x@x.com"], attachments=anexos).send()
        self.assertEqual(
            self.post.call_args.kwargs["json"]["attachment"],
            [{"name": "a.txt", "content": "b2zDoQ=="}, {"name": "b.pdf", "content": "/wA="}],
        )

    def test_recusa_e_queda_viram_erro_sem_a_chave(self):
        self.post.return_value = resposta(401, '{"code": "unauthorized", "message": "Key not found"}')
        with self.assertRaisesMessage(BrevoErro, "O Brevo recusou o e-mail (401)") as c:
            send_mail("A", "b", None, ["x@x.com"])
        self.assertIn("Key not found", str(c.exception))
        self.post.side_effect = requests.ConnectTimeout("x")
        with self.assertRaisesMessage(BrevoErro, "Sem resposta do Brevo (ConnectTimeout)") as c:
            send_mail("A", "b", None, ["x@x.com"])
        self.assertNotIn("xkeysib", str(c.exception))

    @override_settings(ADMINS=["dono@m.com"])
    def test_aviso_de_erro_e_recuperacao_de_senha(self):
        mail_admins("Teste", "corpo")
        self.assertEqual(self.post.call_args.kwargs["json"]["to"], [{"email": "dono@m.com"}])
        User.objects.create_user("rita", "rita@x.com", "Senha-certa-123")
        self.client.post(reverse("password_reset"), {"email": "rita@x.com"})
        dados = self.post.call_args.kwargs["json"]
        self.assertEqual(dados["to"], [{"email": "rita@x.com"}])
        self.assertIn("/senha/nova/", dados["textContent"])


class ConfiguracaoDoBrevoTest(SimpleTestCase):
    def test_chave_liga_a_api_e_sem_ela_vale_o_smtp(self):
        smtp = "smtp+tls://u:s@smtp.x.com:587"
        self.assertIn("BrevoBackend", configuracao("MAILERS", BREVO_API_KEY="xkeysib-1", EMAIL_URL=smtp))
        self.assertIn("smtp.EmailBackend", configuracao("MAILERS", BREVO_API_KEY="", EMAIL_URL=smtp))

    def test_check_reconhece_o_exemplo_sem_trocar(self):
        exemplo = {"default": {**BREVO["default"], "OPTIONS": {"api_key": "TROQUE"}}}
        with self.settings(MAILERS=exemplo):
            erros = [e for e in verificar_producao(None) if "BREVO_API_KEY" in e.msg]
            self.assertEqual([e.id for e in erros], ["mensalize.E010"])
        with self.settings(MAILERS=BREVO):
            self.assertNotIn("mensalize.E007", [e.id for e in verificar_producao(None)])
