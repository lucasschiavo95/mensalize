from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import TERMOS_VERSAO, AceiteTermos, Membro, Organizacao


class PaginaInicialTest(TestCase):
    def test_visitante_ve_a_apresentacao(self):
        resp = self.client.get("/")
        self.assertEqual(resp.status_code, 200)
        self.assertTemplateUsed(resp, "organizacoes/inicio.html")
        self.assertContains(resp, f'href="{reverse("cadastro")}"')
        self.assertContains(resp, f'href="{reverse("login")}"')
        self.assertContains(resp, f'href="{reverse("privacidade")}"')

    @override_settings(MERCADOPAGO_CLIENT_ID="", MERCADOPAGO_CLIENT_SECRET="")
    def test_sem_mercado_pago_nao_promete_baixa_automatica(self):
        for url in ("/", "/ajuda/"):
            resp = self.client.get(url)
            for promessa in ("Mercado Pago", "baixa sozinho", "baixa automática", "pix-celular"):
                self.assertNotContains(resp, promessa)
        self.assertContains(self.client.get("/"), "com a sua chave Pix")

    @override_settings(MERCADOPAGO_CLIENT_ID="1", MERCADOPAGO_CLIENT_SECRET="x")
    def test_com_mercado_pago_promete(self):
        self.assertContains(self.client.get("/"), "dá baixa sozinho quando o pagamento cai")
        self.assertContains(self.client.get("/ajuda/"), "dá baixa sozinho")

    def test_quem_esta_logado_ve_o_painel(self):
        user = User.objects.create_user("dono", password="senha-forte-123")
        org = Organizacao.objects.create(nome="Negócio", slug="negocio")
        Membro.objects.create(organizacao=org, usuario=user)
        self.client.force_login(user)
        resp = self.client.get("/")
        self.assertTemplateUsed(resp, "organizacoes/dashboard.html")
        self.assertTemplateNotUsed(resp, "organizacoes/inicio.html")

    def test_logado_sem_negocio_vai_para_o_onboarding(self):
        self.client.force_login(User.objects.create_user("novo", password="senha-forte-123"))
        self.assertRedirects(self.client.get("/"), reverse("onboarding"))

    def test_imagens_existem(self):
        nomes = ("painel", "painel-celular", "pix-celular", "chave-celular")
        for caminho in [f"img/{nome}{modo}.png" for nome in nomes for modo in ("", "-escuro")]:
            with self.subTest(caminho=caminho):
                from django.contrib.staticfiles import finders

                self.assertIsNotNone(finders.find(caminho))


@override_settings(CONTROLADOR="Fulano de Tal, CPF 000.000.000-00", CONTATO_EMAIL="contato@exemplo.com")
class PaginasLegaisTest(TestCase):
    def test_termos_e_privacidade_sao_publicos_e_dizem_quem_e_o_responsavel(self):
        for nome in ("termos", "privacidade"):
            with self.subTest(pagina=nome):
                resp = self.client.get(reverse(nome))
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, "Fulano de Tal, CPF 000.000.000-00")
                self.assertContains(resp, 'href="mailto:contato@exemplo.com"')
                self.assertContains(resp, "23 de dezembro de 2026")

    def test_rodape_em_todas_as_paginas(self):
        resp = self.client.get(reverse("login"))
        self.assertContains(resp, f'href="{reverse("termos")}"')
        self.assertContains(resp, f'href="{reverse("privacidade")}"')

    def test_versao_e_uma_data(self):
        from datetime import date

        date.fromisoformat(TERMOS_VERSAO)


class AceiteNoCadastroTest(TestCase):
    DADOS = {
        "email": "nova@exemplo.com",
        "password1": "Senha-bem-forte-123",
    }

    def test_sem_aceite_nao_cria_conta(self):
        resp = self.client.post(reverse("cadastro"), self.DADOS)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "aceite os termos de uso e a política de privacidade")
        self.assertFalse(User.objects.filter(email="nova@exemplo.com").exists())
        self.assertFalse(AceiteTermos.objects.exists())

    def test_com_aceite_registra_a_versao(self):
        resp = self.client.post(reverse("cadastro"), {**self.DADOS, "aceite": "on"})
        self.assertRedirects(resp, reverse("onboarding"))
        aceite = AceiteTermos.objects.get()
        self.assertEqual(aceite.usuario.email, "nova@exemplo.com")
        self.assertEqual(aceite.versao, TERMOS_VERSAO)
        self.assertIsNotNone(aceite.aceito_em)

    def test_formulario_mostra_os_links(self):
        resp = self.client.get(reverse("cadastro"))
        self.assertContains(resp, f'<a href="{reverse("termos")}" target="_blank" class="underline">termos de uso</a>')
        self.assertContains(resp, 'type="checkbox" name="aceite"')
