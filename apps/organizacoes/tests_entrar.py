"""Entrar com o e-mail; contas antigas continuam entrando pelo nome de usuário."""

from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from .forms import CadastroForm
from .models import Membro, Organizacao


@override_settings(LOGIN_MAX_TENTATIVAS=3, LOGIN_BLOQUEIO_MINUTOS=15)
class EntrarComEmailTest(TestCase):
    def setUp(self):
        cache.clear()
        self.rita = User.objects.create_user("rita", "Rita@Exemplo.com", "Senha-certa-123")

    def entrar(self, login, senha="Senha-certa-123"):
        return self.client.post(reverse("login"), {"username": login, "password": senha})

    def test_tela_pede_e_mail(self):
        resp = self.client.get(reverse("login"))
        self.assertContains(resp, ">E-mail</label>")
        self.assertContains(resp, 'autocomplete="username"')
        self.assertContains(resp, 'maxlength="254"')
        self.assertNotContains(resp, "Usuário")

    def test_entra_com_e_mail_em_qualquer_caixa(self):
        resp = self.entrar("  rita@exemplo.COM ")
        self.assertRedirects(resp, reverse("dashboard"), fetch_redirect_response=False)
        self.assertEqual(int(self.client.session["_auth_user_id"]), self.rita.pk)

    def test_conta_antiga_entra_pelo_nome_de_usuario(self):
        resp = self.entrar("rita")
        self.assertEqual(resp.status_code, 302)

    def test_senha_errada_diz_e_mail_ou_senha(self):
        resp = self.entrar("rita@exemplo.com", "errada")
        self.assertContains(resp, "E-mail ou senha incorretos.")

    def test_e_mail_repetido_em_duas_contas_antigas_nao_escolhe_nenhuma(self):
        User.objects.create_user("rita2", "rita@exemplo.com", "Senha-certa-123")
        self.assertEqual(self.entrar("rita@exemplo.com").status_code, 200)
        self.assertEqual(self.entrar("rita").status_code, 302)

    def test_bloqueio_soma_e_mail_e_nome_de_usuario(self):
        self.entrar("rita", "errada")
        self.entrar("rita@exemplo.com", "errada")
        self.entrar("RITA@exemplo.com", "errada")
        resp = self.entrar("rita@exemplo.com")
        self.assertEqual(resp.status_code, 429)
        self.assertContains(resp, "esta conta está bloqueada", status_code=429)
        self.assertEqual(self.entrar("rita").status_code, 429)


class CadastroSemNomeDeUsuarioTest(TestCase):
    DADOS = {
        "email": "Nova@Exemplo.com",
        "password1": "Senha-bem-forte-123",
        "aceite": "on",
    }

    def test_formulario_nao_pede_nome_de_usuario(self):
        resp = self.client.get(reverse("cadastro"))
        self.assertNotContains(resp, 'name="username"')
        self.assertContains(resp, 'name="email"')

    def test_cria_conta_e_entra_depois_com_o_e_mail(self):
        self.assertRedirects(self.client.post(reverse("cadastro"), self.DADOS), reverse("onboarding"))
        usuario = User.objects.get()
        self.assertEqual(
            (usuario.username, usuario.email), ("nova@exemplo.com", "Nova@exemplo.com")
        )  # o Django põe o domínio em minúsculas
        self.client.logout()
        resp = self.client.post(reverse("login"), {"username": "nova@exemplo.com", "password": "Senha-bem-forte-123"})
        self.assertEqual(resp.status_code, 302)

    def test_e_mail_ja_usado_e_recusado(self):
        User.objects.create_user("antiga", "nova@exemplo.com", "x")
        resp = self.client.post(reverse("cadastro"), self.DADOS)
        self.assertContains(resp, "Já existe uma conta com este e-mail.")
        self.assertEqual(User.objects.count(), 1)

    def test_senha_uma_vez_so_com_a_regra_numa_frase(self):
        resp = self.client.get(reverse("cadastro"))
        self.assertContains(resp, 'type="password"', count=1)
        self.assertContains(resp, "8 caracteres ou mais")
        self.assertNotContains(resp, "Sua senha não pode")

    def test_senha_fraca_diz_o_motivo(self):
        for senha, motivo in (("12345678", "inteiramente numérica"), ("abc", "muito curta"), ("", "obrigatório")):
            with self.subTest(senha=senha):
                resp = self.client.post(reverse("cadastro"), {**self.DADOS, "password1": senha})
                self.assertContains(resp, motivo)
        self.assertFalse(User.objects.exists())

    def test_dois_cadastros_no_mesmo_instante(self):
        """O outro pedido grava depois da nossa validação: nem erro 500, nem duas contas."""
        validar = CadastroForm.is_valid

        def outro_grava_em_seguida(form):
            valido = validar(form)
            User.objects.create_user("nova@exemplo.com", "nova@exemplo.com", "x")
            return valido

        # Com o nome de usuário escolhido depois da outra conta (sorteado) e antes (igual)
        for nome in (CadastroForm._nome_de_usuario, lambda form: "nova@exemplo.com"):
            User.objects.all().delete()
            with (
                patch.object(CadastroForm, "is_valid", outro_grava_em_seguida),
                patch.object(CadastroForm, "_nome_de_usuario", nome),
            ):
                resp = self.client.post(reverse("cadastro"), self.DADOS)
            self.assertContains(resp, "Já existe uma conta com este e-mail.")
            self.assertEqual(User.objects.count(), 1)

    def test_e_mail_igual_ao_nome_de_usuario_de_outra_conta(self):
        User.objects.create_user("nova@exemplo.com", "outro@exemplo.com", "x")
        self.client.post(reverse("cadastro"), self.DADOS)
        nova = User.objects.get(email="Nova@exemplo.com")
        self.assertTrue(nova.username.startswith("conta-"))

    def test_senha_parecida_com_o_e_mail_e_recusada(self):
        dados = {
            **self.DADOS,
            "email": "joaquimsilva@exemplo.com",
            "password1": "joaquimsilva",
        }
        resp = self.client.post(reverse("cadastro"), dados)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(User.objects.exists())

    def test_configuracoes_mostram_o_e_mail_da_conta(self):
        self.client.post(reverse("cadastro"), self.DADOS)
        self.client.post(reverse("onboarding"), {"nome": "Studio"})
        resp = self.client.get(reverse("configuracoes"))
        self.assertContains(resp, "Conta <strong>Nova@exemplo.com</strong>")


class CriarNegocioTest(TestCase):
    def test_nomes_iguais_em_contas_diferentes(self):
        for n in range(3):
            self.client.force_login(User.objects.create_user(f"dono{n}"))
            self.assertRedirects(self.client.post(reverse("onboarding"), {"nome": "Escolinha do Zé"}), "/")
        slugs = set(Organizacao.objects.values_list("slug", flat=True))
        self.assertEqual(len(slugs), 3)
        self.assertIn("escolinha-do-ze", slugs)

    def test_nome_sem_letras_ou_comprido(self):
        for n, nome in enumerate(("⚽⚽", "Escola " * 17)):
            dono = User.objects.create_user(f"dono{n}")
            self.assertTrue(Organizacao.criar(nome, dono).slug)
            self.assertEqual(Membro.objects.get(usuario=dono).papel, "dono")
