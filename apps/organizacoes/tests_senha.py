import re
from datetime import datetime, timedelta
from unittest.mock import patch

from django.contrib.auth.models import User
from django.contrib.auth.tokens import default_token_generator
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse


@override_settings(LOGIN_MAX_TENTATIVAS=3, RECUPERAR_SENHA_MAX_POR_HORA=3)
class RecuperarSenhaTest(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user("rita", email="rita@exemplo.com", password="Senha-antiga-123")

    def pedir(self, email="rita@exemplo.com", **kw):
        return self.client.post(reverse("password_reset"), {"email": email}, **kw)

    def link(self):
        return re.search(r"https?://testserver(/senha/nova/\S+/)", mail.outbox[-1].body).group(1)

    def trocar(self, link, senha="Senha-nova-456"):
        resp = self.client.get(link)  # o Django troca o token da URL pela sessão
        return self.client.post(resp.url, {"new_password1": senha, "new_password2": senha})

    def entra(self, senha, client=None):
        return (client or self.client).post(
            reverse("login"), {"username": "rita", "password": senha}
        ).status_code == 302

    def test_fluxo_completo(self):
        resp = self.pedir()
        self.assertRedirects(resp, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 1)
        email = mail.outbox[0]
        self.assertEqual(email.to, ["rita@exemplo.com"])
        self.assertEqual(email.subject, "Nova senha no Mensalize")
        self.assertIn("Para entrar, use o e-mail rita@exemplo.com (ou o nome de usuário rita).", email.body)
        self.assertIn("vale por 1 hora", email.body)
        resp = self.trocar(self.link())
        self.assertRedirects(resp, reverse("password_reset_complete"))
        self.assertTrue(self.entra("Senha-nova-456"))
        self.client.logout()
        self.assertFalse(self.entra("Senha-antiga-123"))

    def test_email_desconhecido_responde_igual_e_nao_envia(self):
        resp = self.pedir("ninguem@exemplo.com")
        self.assertRedirects(resp, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 0)

    def test_email_com_maiusculas_acha_a_conta(self):
        self.pedir("RITA@Exemplo.com")
        self.assertEqual(len(mail.outbox), 1)

    def test_usuario_inativo_nao_recebe(self):
        self.user.is_active = False
        self.user.save()
        self.pedir()
        self.assertEqual(len(mail.outbox), 0)

    def test_limite_de_pedidos_por_hora(self):
        for _ in range(5):
            resp = self.pedir()
            self.assertRedirects(resp, reverse("password_reset_done"))
        self.assertEqual(len(mail.outbox), 3)

    def test_link_so_vale_uma_vez(self):
        self.pedir()
        link = self.link()
        self.trocar(link)
        resp = self.client.get(link, follow=True)
        self.assertContains(resp, "Este link não vale mais")

    def test_link_expira_em_1_hora(self):
        self.pedir()
        link = self.link()
        # o gerador de tokens usa a hora local sem fuso (datetime.now())
        agora = datetime.now()  # noqa: DTZ005
        with patch.object(default_token_generator, "_now", return_value=agora + timedelta(minutes=50)):
            self.assertContains(self.client.get(link, follow=True), "Salvar senha")
        self.client = Client()
        with patch.object(default_token_generator, "_now", return_value=agora + timedelta(minutes=70)):
            resp = self.client.get(link, follow=True)
        self.assertContains(resp, "Este link não vale mais")
        self.assertContains(resp, "expira em 1 hora")

    def test_link_adulterado_nao_vale(self):
        self.pedir()
        link = self.link()
        resp = self.client.get(link[:-3] + "zz/", follow=True)
        self.assertContains(resp, "Este link não vale mais")

    def test_link_usa_https_quando_o_site_esta_em_https(self):
        self.pedir(secure=True)
        self.assertIn("https://testserver/senha/nova/", mail.outbox[0].body)

    def test_nova_senha_libera_usuario_bloqueado(self):
        for _ in range(3):
            self.entra("errada")
        self.assertEqual(self.client.post(reverse("login"), {"username": "rita", "password": "x"}).status_code, 429)
        self.pedir()
        self.trocar(self.link())
        self.assertTrue(self.entra("Senha-nova-456"))

    def test_nova_senha_desconecta_outras_sessoes(self):
        outro = Client()
        outro.force_login(self.user)
        self.assertEqual(outro.get(reverse("password_change")).status_code, 200)
        self.pedir()
        self.trocar(self.link())
        self.assertEqual(outro.get(reverse("password_change")).status_code, 302)

    def test_senha_fraca_e_recusada(self):
        self.pedir()
        resp = self.trocar(self.link(), senha="12345678")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(self.entra("12345678"))

    def test_login_tem_link_para_recuperar(self):
        self.assertContains(self.client.get(reverse("login")), reverse("password_reset"))


class AlterarSenhaTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("rita", email="rita@exemplo.com", password="Senha-antiga-123")
        self.client.force_login(self.user)

    def test_altera_e_continua_conectado(self):
        resp = self.client.post(
            reverse("password_change"),
            {
                "old_password": "Senha-antiga-123",
                "new_password1": "Senha-nova-456",
                "new_password2": "Senha-nova-456",
            },
        )
        self.assertRedirects(resp, reverse("password_change_done"))
        self.assertEqual(self.client.get(reverse("password_change")).status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Senha-nova-456"))

    def test_exige_a_senha_atual(self):
        resp = self.client.post(
            reverse("password_change"),
            {
                "old_password": "errada",
                "new_password1": "Senha-nova-456",
                "new_password2": "Senha-nova-456",
            },
        )
        self.assertEqual(resp.status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password("Senha-antiga-123"))

    def test_sem_login_vai_para_o_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("password_change")).status_code, 302)
