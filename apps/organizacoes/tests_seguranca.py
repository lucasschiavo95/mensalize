from pathlib import Path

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
    CHAVE_CRIPTOGRAFIA=CHAVE_OK,
    URL_PUBLICA="https://m.exemplo.com",
    ADMIN_URL="painel-x/",
    MERCADOPAGO_CLIENT_ID="1",
    MERCADOPAGO_WEBHOOK_SECRET="s",
    MAILERS={"default": {"BACKEND": "django.core.mail.backends.smtp.EmailBackend"}},
    DEFAULT_FROM_EMAIL="Mensalize <nao-responda@m.exemplo.com>",
    CONTROLADOR="Fulano de Tal, CPF 000.000.000-00",
    CONTATO_EMAIL="contato@m.exemplo.com",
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

    def test_sem_url_publica(self):
        # exigida mesmo sem Mercado Pago: vai nos links dos lembretes
        self.assertEqual(self.ids(URL_PUBLICA="", MERCADOPAGO_CLIENT_ID=""), ["mensalize.E005"])

    def test_sem_mercado_pago_nao_exige_webhook(self):
        self.assertEqual(self.ids(MERCADOPAGO_CLIENT_ID="", MERCADOPAGO_WEBHOOK_SECRET=""), [])

    def test_estaticos_comprimidos_sem_collectstatic(self):
        with self.settings(STATIC_ROOT="/caminho/que/nao/existe"):
            self.assertEqual(self.ids(STATIC_COMPRIMIDO=True), ["mensalize.E006"])

    def test_sem_servidor_de_email(self):
        backend = "django.core.mail.backends.console.EmailBackend"
        self.assertEqual(self.ids(MAILERS={"default": {"BACKEND": backend}}), ["mensalize.E007"])

    def test_remetente_padrao(self):
        self.assertEqual(self.ids(DEFAULT_FROM_EMAIL="Mensalize <nao-responda@localhost>"), ["mensalize.E008"])

    def test_sem_controlador_ou_contato(self):
        self.assertEqual(self.ids(CONTROLADOR=""), ["mensalize.E009"])
        self.assertEqual(self.ids(CONTATO_EMAIL=""), ["mensalize.E009"])

    def test_valores_de_exemplo_sem_trocar(self):
        # os que scripts/variaveis_producao.py deixa para a pessoa preencher
        self.assertEqual(self.ids(URL_PUBLICA="https://TROQUE.up.railway.app"), ["mensalize.E010"])
        self.assertEqual(self.ids(CONTROLADOR="TROQUE: Nome Sobrenome"), ["mensalize.E010"])
        self.assertEqual(self.ids(CONTATO_EMAIL="TROQUE@seudominio.com.br"), ["mensalize.E010"])
        self.assertEqual(self.ids(DEFAULT_FROM_EMAIL="Mensalize <TROQUE@x.com.br>"), ["mensalize.E010"])
        smtp = {
            "BACKEND": "django.core.mail.backends.smtp.EmailBackend",
            "OPTIONS": {"host": "smtp-relay.brevo.com", "username": "TROQUE_USUARIO", "password": "TROQUE_SENHA"},
        }
        self.assertEqual(self.ids(MAILERS={"default": smtp}), ["mensalize.E010"])

    def test_admin_no_endereco_padrao_so_informa(self):
        self.assertEqual(self.ids(ADMIN_URL="admin/"), ["mensalize.I001"])


class SemScriptsDeForaTest(TestCase):
    """CSS e JS são servidos pelo próprio sistema: nenhum CDN pode trocar o código."""

    def test_pagina_so_usa_arquivos_proprios(self):
        resp = self.client.get(reverse("login"))
        self.assertContains(resp, "/static/css/app.css")
        self.assertContains(resp, "/static/js/htmx.min.js")
        self.assertNotRegex(resp.content.decode(), r"(src|href)=\"https?://")

    def test_css_compilado_existe_e_tem_as_classes(self):
        from django.contrib.staticfiles import finders

        css = Path(finders.find("css/app.css")).read_text(encoding="utf-8")
        for classe in (".bg-gray-50", ".sm\\:table-cell", ".text-red-700", ".errorlist"):
            self.assertIn(classe, css)

    @override_settings(WHITENOISE_USE_FINDERS=True)
    def test_estaticos_servidos_sem_runserver(self):
        # Em produção quem serve o CSS é o WhiteNoise (o Gunicorn não serve estáticos)
        resp = self.client.get("/static/css/app.css")
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp["Content-Type"].split(";")[0], "text/css")
        resp.close()

    def test_htmx_e_a_versao_oficial(self):
        import base64
        import hashlib

        from django.contrib.staticfiles import finders

        dados = Path(finders.find("js/htmx.min.js")).read_bytes()
        sri = base64.b64encode(hashlib.sha384(dados).digest()).decode()
        # hash publicado pelo projeto htmx para a 2.0.4
        self.assertEqual(sri, "HGfztofotfshcF7+8n44JQL2oJmowVChPTg48S+jvZoztPfvwD79OC/LTtG6dMp+")
