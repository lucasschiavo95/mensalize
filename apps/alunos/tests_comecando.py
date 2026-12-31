"""Tropeços de quem está começando: aluno antes do plano, aluno repetido, nome em minúsculas."""

from datetime import date

from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.financeiro.tests import criar_org

from .importacao import ler_lista
from .models import Aluno, Matricula, Plano
from .nomes import arrumar_nome


class ArrumarNomeTest(SimpleTestCase):
    def test_so_mexe_no_que_veio_todo_igual(self):
        for digitado, esperado in (
            ("maria clara dos santos", "Maria Clara dos Santos"),
            ("  JOÃO   DA SILVA E SOUZA ", "João da Silva e Souza"),
            ("zoé d'ávila", "Zoé D'Ávila"),
            ("ana-lu", "Ana-Lu"),
            ("pedro costa ii", "Pedro Costa II"),
            ("JP", "JP"),
            ("ANA", "Ana"),
            ("de paula", "De Paula"),
            ("Maria de Souza", "Maria de Souza"),
            ("DJ Kiko", "DJ Kiko"),
            ("ana maria McDonald", "ana maria McDonald"),
            ("", ""),
        ):
            with self.subTest(digitado=digitado):
                self.assertEqual(arrumar_nome(digitado), esperado)

    def test_na_lista_importada(self):
        self.assertEqual([linha.nome for linha in ler_lista("ana souza\nBRUNO LIMA")], ["Ana Souza", "Bruno Lima"])


class ComecandoTest(TestCase):
    def setUp(self):
        self.org, self.user, matricula = criar_org("A")
        matricula.delete()
        Aluno.objects.all().delete()
        Plano.objects.all().delete()
        self.client.force_login(self.user)

    def cadastrar(self, nome="maria clara", **extra):
        return self.client.post(reverse("aluno_novo"), {"nome": nome, **extra}, follow=True)

    def test_aluno_antes_do_plano_leva_ao_plano_e_volta(self):
        resp = self.cadastrar()
        aluno = Aluno.objects.get()
        criar_plano = f"{reverse('planos_lista')}?aluno={aluno.pk}"
        self.assertContains(resp, "Cadastro de Maria Clara feito. Agora crie um plano para matricular.")
        self.assertContains(resp, f'href="{criar_plano}"')
        self.assertNotContains(resp, "Selecione")
        resp = self.client.post(criar_plano, {"nome": "Mensal", "valor": "150"}, follow=True)
        self.assertRedirects(resp, reverse("aluno_detalhe", args=[aluno.pk]))
        self.assertContains(resp, "Plano Mensal criado. Agora escolha o plano em Nova matrícula.")
        self.assertContains(resp, "Matricular</button>")

    def test_plano_inativo_nao_conta(self):
        Plano.objects.create(organizacao=self.org, nome="Antigo", valor_centavos=100, ativo=False)
        self.assertContains(self.cadastrar(), "Criar plano</a>")

    def test_aluno_de_outro_negocio_ou_invalido_no_endereco(self):
        _, _, m = criar_org("B")
        for n, valor in enumerate((m.aluno_id, "x", "9" * 30, "-1", "²")):
            with self.subTest(valor=valor):
                resp = self.client.post(f"{reverse('planos_lista')}?aluno={valor}", {"nome": f"P{n}", "valor": "10"})
                self.assertRedirects(resp, reverse("planos_lista"))

    def test_plano_criado_diz_o_proximo_passo(self):
        def criar():
            return self.client.post(reverse("planos_lista"), {"nome": "<b>Mensal", "valor": "150"}, follow=True)

        self.assertContains(criar(), f'Próximo passo: <a href="{reverse("aluno_novo")}"')
        ana = Aluno.objects.create(organizacao=self.org, nome="<i>Ana")
        resp = criar()
        self.assertContains(resp, f'<a href="{reverse("aluno_detalhe", args=[ana.pk])}"')
        self.assertContains(resp, "matricule &lt;i&gt;Ana</a>")
        self.assertContains(resp, "Plano &lt;b&gt;Mensal criado.")
        Aluno.objects.create(organizacao=self.org, nome="Bia")
        self.assertContains(criar(), "matricule os alunos</a>")
        Matricula.objects.create(
            organizacao=self.org, aluno=ana, plano=Plano.objects.first(), dia_vencimento=5, inicio=date(2026, 1, 1)
        )
        resp = criar()
        self.assertContains(resp, "Mensal criado.")
        self.assertNotContains(resp, "Próximo passo")

    def test_aluno_repetido_avisa_e_deixa_cadastrar(self):
        self.cadastrar("José Lima", telefone="11 98888-7777")
        resp = self.cadastrar("jose  LIMA", email="outro@exemplo.com")
        self.assertContains(resp, "<strong>José Lima</strong> já está no seu cadastro, com o telefone")
        self.assertContains(resp, 'value="outro@exemplo.com"')  # o que foi digitado continua lá
        self.assertEqual(Aluno.objects.count(), 1)
        self.cadastrar("jose  LIMA", mesmo_nome="jose lima")
        self.assertEqual(Aluno.objects.count(), 2)

    def test_mudou_o_nome_depois_do_aviso_confere_de_novo(self):
        self.cadastrar("Ana")
        self.cadastrar("Bia")
        self.assertContains(self.cadastrar("Bia", mesmo_nome="ana"), "<strong>Bia</strong> já está")
        self.cadastrar("Carla", mesmo_nome="ana")
        self.assertEqual(Aluno.objects.count(), 3)

    def test_repetido_so_no_mesmo_negocio_e_so_ao_cadastrar(self):
        outra, _, _ = criar_org("B")
        Aluno.objects.create(organizacao=outra, nome="Ana")
        self.assertNotContains(self.cadastrar("Ana"), "já está no seu cadastro")
        ana = Aluno.objects.get(organizacao=self.org)
        resp = self.client.post(reverse("aluno_editar", args=[ana.pk]), {"nome": "Ana", "ativo": "on"}, follow=True)
        self.assertContains(resp, "Dados do aluno atualizados.")

    def test_ficha_diz_quem_paga(self):
        resp = self.cadastrar(responsavel_nome="joana", responsavel_telefone="11977776666", telefone="11988887777")
        self.assertRegex(
            resp.content.decode(), r"Quem paga: <strong[^>]*>Joana</strong> · <span[^>]*>\(11\) 97777-6666<"
        )
        self.assertContains(resp, "Contato do aluno: <span")
        self.assertContains(resp, "(11) 98888-7777</span>")

    def test_ficha_sem_responsavel(self):
        resp = self.cadastrar(telefone="11988887777")
        self.assertContains(resp, "(11) 98888-7777")
        self.assertNotContains(resp, "Quem paga")
        self.assertNotContains(resp, "Contato do aluno")

    def test_excluir_quem_nao_tem_matricula(self):
        self.cadastrar("Ana")
        url = reverse("aluno_excluir", args=[Aluno.objects.get().pk])
        self.assertContains(self.client.get(url), "Isto apaga o cadastro. <strong>")
        self.assertContains(self.client.post(url, follow=True), "O cadastro de Ana foi excluído")
