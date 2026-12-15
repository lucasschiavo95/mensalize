from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from config.checks import verificar_producao

CHAVE_OK = "q3Fg8aZx4l3d0nYH2c3R6l3o1zX8m3bQ2r0Tq5yWcV0="


@override_settings(LOGIN_MAX_TENTATIVAS=3, LOGIN_BLOQUEIO_MINUTOS=15)
class LimiteDeLoginTest(TestCase):
    def setUp(self):
        cache.clear()
        User.objects.create_user("rita", password="Senha-certa-123")

    def entrar(self, senha, usuario="rita"):
        return self.client.post(reverse("login"), {"username": usuario, "password": senha})

    def test_bloqueia_depois_de_errar_varias_vezes(self):
        for _ in range(3):
            self.assertEqual(self.entrar("errada").status_code, 200)
        resp = self.entrar("Senha-certa-123")  # nem a senha certa entra
        self.assertEqual(resp.status_code, 429)
        self.assertContains(resp, "Muitas tentativas", status_code=429)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_acertar_antes_do_limite_zera_a_contagem(self):
        self.entrar("errada")
        self.entrar("errada")
        self.assertEqual(self.entrar("Senha-certa-123").status_code, 302)
        self.client.logout()
        self.entrar("errada")
        self.entrar("errada")
        self.assertEqual(self.entrar("Senha-certa-123").status_code, 302)

    def test_maiusculas_e_espacos_contam_como_o_mesmo_usuario(self):
        for nome in ("rita", "RITA", " Rita "):
            self.entrar("errada", usuario=nome)
        self.assertEqual(self.entrar("Senha-certa-123").status_code, 429)

    def test_bloqueio_de_um_usuario_nao_afeta_outro(self):
        User.objects.create_user("bruno", password="Senha-certa-456")
        for _ in range(3):
            self.entrar("errada")
        self.assertEqual(self.entrar("Senha-certa-456", usuario="bruno").status_code, 302)

    def test_vale_tambem_para_o_admin(self):
        User.objects.create_superuser("chefe", password="Senha-certa-789")
        url = reverse("admin:login")
        for _ in range(3):
            self.client.post(url, {"username": "chefe", "password": "errada"})
        self.client.post(url, {"username": "chefe", "password": "Senha-certa-789"})
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_bloqueio_expira(self):
        for _ in range(3):
            self.entrar("errada")
        cache.clear()  # simula o fim do prazo
        self.assertEqual(self.entrar("Senha-certa-123").status_code, 302)


PRODUCAO = dict(
    CHAVE_CRIPTOGRAFIA=CHAVE_OK, URL_PUBLICA="https://m.exemplo.com", ADMIN_URL="painel-x/",
    MERCADOPAGO_CLIENT_ID="1", MERCADOPAGO_WEBHOOK_SECRET="s",
)


class VerificacoesDeProducaoTest(TestCase):
    def ids(self, **ajustes):
        with override_settings(**{**PRODUCAO, **ajustes}):
            return [m.id for m in verificar_producao(None)]

    def test_configuracao_completa_passa(self):
        self.assertEqual(self.ids(), [])

    def test_sem_chave_de_criptografia(self):
        self.assertEqual(self.ids(CHAVE_CRIPTOGRAFIA=""), ["mensalize.E001"])

    def test_chave_invalida(self):
        self.assertEqual(self.ids(CHAVE_CRIPTOGRAFIA="abc"), ["mensalize.E002"])

    def test_url_publica_sem_https(self):
        self.assertEqual(self.ids(URL_PUBLICA="http://m.exemplo.com"), ["mensalize.E003"])

    def test_mercado_pago_sem_segredo_do_webhook(self):
        self.assertEqual(self.ids(MERCADOPAGO_WEBHOOK_SECRET=""), ["mensalize.E004"])

    def test_mercado_pago_sem_url_publica(self):
        self.assertEqual(self.ids(URL_PUBLICA=""), ["mensalize.E005"])

    def test_sem_mercado_pago_nao_exige_webhook(self):
        self.assertEqual(self.ids(MERCADOPAGO_CLIENT_ID="", MERCADOPAGO_WEBHOOK_SECRET="", URL_PUBLICA=""), [])

    def test_admin_no_endereco_padrao_so_informa(self):
        self.assertEqual(self.ids(ADMIN_URL="admin/"), ["mensalize.I001"])


class IntegridadeDoHtmxTest(TestCase):
    def test_script_do_cdn_tem_integrity(self):
        resp = self.client.get(reverse("login"))
        self.assertContains(resp, 'htmx.org@2.0.4/dist/htmx.min.js" integrity="sha384-')
