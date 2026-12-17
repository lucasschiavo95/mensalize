"""Importar alunos colando uma lista: leitura das linhas, prévia e importação."""

from datetime import timedelta

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.financeiro.models import Cobranca
from apps.organizacoes.models import Membro, Organizacao

from .importacao import MAX_LINHAS, conferencia, ler_lista
from .models import Aluno, Plano


class LerListaTest(TestCase):
    def test_colado_da_planilha_com_tabulacao_e_cabecalho(self):
        linhas = ler_lista("Nome\tTelefone\tE-mail\nAna Souza\t11999990000\tana@ex.com\n")
        self.assertEqual(len(linhas), 1)
        ana = linhas[0]
        self.assertEqual(
            (ana.numero, ana.nome, ana.telefone, ana.email), (2, "Ana Souza", "(11) 99999-0000", "ana@ex.com")
        )
        self.assertTrue(ana.entra)

    def test_ponto_e_virgula_virgula_e_colunas_em_qualquer_ordem(self):
        linhas = ler_lista("Ana; ana@ex.com; (21) 98765-4321\nBruno, 11 3333-4444\nCaio")
        self.assertEqual(
            [(linha.nome, linha.telefone, linha.email) for linha in linhas],
            [
                ("Ana", "(21) 98765-4321", "ana@ex.com"),
                ("Bruno", "(11) 3333-4444", ""),
                ("Caio", "", ""),
            ],
        )

    def test_linhas_em_branco_e_espacos_sobrando(self):
        linhas = ler_lista("\n   Ana    Souza  \n\n\t\n")
        self.assertEqual([(linha.numero, linha.nome) for linha in linhas], [(2, "Ana Souza")])

    def test_problemas_de_cada_linha(self):
        texto = "Ana\nana\nBia; 9999-0000\nCaio; caio@\n; 11999990000\nDora"
        problemas = {linha.numero: linha.problema for linha in ler_lista(texto, nomes_cadastrados=["Dora"])}
        self.assertEqual(
            problemas,
            {
                1: "",
                2: "Repetido na lista.",
                3: "Telefone sem DDD.",
                4: "E-mail inválido.",
                5: "Sem nome.",
                6: "Já cadastrado.",
            },
        )

    def test_telefone_valido_sai_formatado_mesmo_em_linha_recusada(self):
        (ana,) = ler_lista("Ana; 11999990000", nomes_cadastrados=["Ana"])
        self.assertEqual((ana.problema, ana.telefone), ("Já cadastrado.", "(11) 99999-0000"))

    def test_conferencia_muda_quando_muda_a_lista_ou_o_plano(self):
        base = conferencia("Ana", 1, 10)
        self.assertEqual(base, conferencia("Ana", 1, 10))
        self.assertNotEqual(base, conferencia("Ana\nBia", 1, 10))
        self.assertNotEqual(base, conferencia("Ana", 2, 10))
        self.assertNotEqual(base, conferencia("Ana", 1, 11))


class ImportarTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("dona", password="senha-forte-123")
        self.org = Organizacao.objects.create(nome="Studio", slug="studio")
        Membro.objects.create(organizacao=self.org, usuario=self.user)
        self.client.force_login(self.user)
        self.url = reverse("alunos_importar")

    def previa(self, lista, **extra):
        return self.client.post(self.url, {"lista": lista, "acao": "previa", **extra})

    def importar(self, lista, **extra):
        conferido = self.previa(lista, **extra).context["conferido"]
        return self.client.post(
            self.url, {"lista": lista, "acao": "importar", "conferido": conferido, **extra}, follow=True
        )

    def test_previa_nao_grava_nada(self):
        resp = self.previa("Ana; 11999990000\nAna\nBia; 123")
        self.assertContains(resp, "1 aluno pronto para importar · 2 linhas com problema ficam de fora")
        self.assertContains(resp, "Repetido na lista.")
        self.assertContains(resp, "Linha 1 · (11) 99999-0000")
        self.assertContains(resp, "Importar 1 aluno</button>")
        self.assertFalse(Aluno.objects.exists())

    def test_importa_so_as_linhas_boas(self):
        resp = self.importar("Ana; 11999990000; ana@ex.com\nBia\nBia")
        self.assertRedirects(resp, reverse("alunos_lista"))
        self.assertContains(resp, "2 alunos importados. 1 linha com problema ficou de fora.")
        ana = Aluno.objects.get(nome="Ana")
        self.assertEqual(
            (ana.organizacao, ana.telefone, ana.email, ana.ativo), (self.org, "(11) 99999-0000", "ana@ex.com", True)
        )
        self.assertEqual(Aluno.objects.count(), 2)

    def test_lista_mudada_depois_da_previa_pede_nova_conferencia(self):
        conferido = self.previa("Ana").context["conferido"]
        resp = self.client.post(self.url, {"lista": "Ana\nBia", "acao": "importar", "conferido": conferido})
        self.assertContains(resp, "A lista ou o plano mudou depois da prévia")
        self.assertFalse(Aluno.objects.exists())

    def test_importar_sem_previa_nao_grava(self):
        self.client.post(self.url, {"lista": "Ana", "acao": "importar"})
        self.assertFalse(Aluno.objects.exists())

    def test_nome_ja_cadastrado_em_outro_negocio_nao_conta(self):
        outra = Organizacao.objects.create(nome="Outra", slug="outra")
        Aluno.objects.create(organizacao=outra, nome="Ana")
        Aluno.objects.create(organizacao=self.org, nome="Bia")
        self.importar("Ana\nBia")
        self.assertEqual(Aluno.objects.filter(organizacao=self.org).count(), 2)  # Bia não duplicou

    @override_settings(DIAS_ANTECEDENCIA_COBRANCA=40)
    def test_matricula_todos_no_plano_e_gera_as_cobrancas_no_prazo(self):
        plano = Plano.objects.create(organizacao=self.org, nome="Mensal", valor_centavos=15000)
        resp = self.importar("Ana\nBia", **{"matricula-plano": plano.pk, "matricula-dia_vencimento": 10})
        self.assertContains(resp, "2 alunos importados. Matrícula em Mensal, vencimento dia 10")
        self.assertContains(resp, "já estão em Cobranças")
        for aluno in Aluno.objects.all():
            self.assertEqual(aluno.matriculas.get().plano, plano)
        self.assertEqual(Cobranca.objects.count(), 2)

    @override_settings(DIAS_ANTECEDENCIA_COBRANCA=0)
    def test_cobranca_fora_do_prazo_diz_quando_aparece(self):
        plano = Plano.objects.create(organizacao=self.org, nome="Mensal", valor_centavos=15000)
        amanha = timezone.localdate() + timedelta(days=1)
        dia = amanha.day if amanha.day <= 28 else 1  # sempre um vencimento no futuro
        resp = self.importar("Ana", **{"matricula-plano": plano.pk, "matricula-dia_vencimento": dia})
        self.assertContains(resp, "aparecem em Cobranças em")
        self.assertFalse(Cobranca.objects.exists())

    def test_plano_de_outro_negocio_e_recusado(self):
        Plano.objects.create(organizacao=self.org, nome="Meu", valor_centavos=100)
        outra = Organizacao.objects.create(nome="Outra", slug="outra")
        alheio = Plano.objects.create(organizacao=outra, nome="Alheio", valor_centavos=100)
        resp = self.client.post(
            self.url, {"lista": "Ana", "acao": "previa", "matricula-plano": alheio.pk, "matricula-dia_vencimento": 10}
        )
        self.assertIsNone(resp.context["linhas"])
        self.assertTrue(resp.context["matricula_form"].errors)

    def test_tudo_com_problema(self):
        resp = self.client.post(self.url, {"lista": "Ana; 123", "acao": "previa"})
        self.assertNotContains(resp, 'value="importar"')
        conferido = resp.context["conferido"]
        resp = self.client.post(
            self.url, {"lista": "Ana; 123", "acao": "importar", "conferido": conferido}, follow=True
        )
        self.assertContains(resp, "Nenhum aluno importado")
        self.assertFalse(Aluno.objects.exists())

    def test_limite_de_linhas(self):
        resp = self.previa("\n".join(f"Aluno {i}" for i in range(MAX_LINHAS + 1)))
        self.assertContains(resp, f"Cole no máximo {MAX_LINHAS} alunos de cada vez.")

    def test_caminhos_para_a_importacao(self):
        self.assertContains(self.client.get(reverse("alunos_lista")), f'href="{self.url}"', count=2)
        self.assertContains(self.client.get(reverse("aluno_novo")), f'href="{self.url}"')

    def test_precisa_estar_logado(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url).status_code, 302)
