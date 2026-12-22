"""Valor em reais, busca sem acento e datas absurdas."""

from decimal import Decimal
from importlib import import_module

from django.apps import apps
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from apps.financeiro.tests import criar_org

from .campos import ler_reais
from .models import Aluno, Matricula, Plano


class LerReaisTest(SimpleTestCase):
    def test_formatos_aceitos(self):
        for texto, esperado in {
            "150": "150",
            "149,90": "149.90",
            "149.90": "149.90",
            "149,9": "149.9",
            "1250,00": "1250.00",
            "1.250": "1250",
            "1.250,00": "1250.00",
            "1,250.00": "1250.00",
            "R$ 149,90": "149.90",
            "r$1.250,00": "1250.00",
            "R$\xa0149,90": "149.90",
            " 0 ": "0",
        }.items():
            with self.subTest(texto):
                self.assertEqual(ler_reais(texto), Decimal(esperado))

    def test_na_duvida_nao_adivinha(self):
        for texto in ("1,250", "149,900", "1.25.00", "1.2500", "149,", ",90", "-5", "abc", "1e5", "NaN", "٣", "R$"):
            with self.subTest(texto):
                self.assertIsNone(ler_reais(texto))


class ValorDoPlanoTest(TestCase):
    def setUp(self):
        self.org, self.user, self.matricula = criar_org("A")
        self.client.force_login(self.user)
        Plano.objects.exclude(pk=self.matricula.plano_id).delete()

    def criar(self, valor):
        return self.client.post(reverse("planos_lista"), {"nome": "Novo", "valor": valor})

    def test_virgula_e_ponto_gravam_o_mesmo_valor(self):
        for valor in ("149,90", "149.90", "R$ 149,90"):
            with self.subTest(valor):
                self.criar(valor)
                self.assertEqual(Plano.objects.get(nome="Novo").valor_centavos, 14990)
                Plano.objects.filter(nome="Novo").delete()

    def test_campo_e_texto_e_mostra_com_virgula(self):
        """<input type=number> descarta a vírgula em navegador que não está em português."""
        resp = self.client.get(reverse("plano_editar", args=[self.matricula.plano_id]))
        self.assertContains(resp, 'value="150,00"')
        self.assertContains(resp, 'inputmode="decimal"')
        self.assertNotContains(resp, 'type="number"')

    def test_valor_invalido_volta_como_foi_digitado(self):
        resp = self.criar("1,250")
        self.assertContains(resp, "por exemplo 149,90")
        self.assertContains(resp, 'value="1,250"')
        self.assertFalse(Plano.objects.filter(nome="Novo").exists())

    def test_valor_acima_do_limite_da_erro_no_campo(self):
        """Acima de 21 milhões, o PostgreSQL recusa o número: era erro 500."""
        for valor in ("100000", "99999999,99"):
            with self.subTest(valor):
                self.assertContains(self.criar(valor), "O valor máximo é R$ 99.999,99.")
        self.criar("99.999,99")
        self.assertEqual(Plano.objects.get(nome="Novo").valor_centavos, 9999999)


class DataAbsurdaTest(TestCase):
    def setUp(self):
        self.org, self.user, self.matricula = criar_org("A")
        self.client.force_login(self.user)

    def test_inicio_com_ano_absurdo(self):
        url = reverse("aluno_detalhe", args=[self.matricula.aluno_id])
        dados = {"plano": self.matricula.plano_id, "dia_vencimento": 10, "desconto": "0"}
        for inicio in ("9999-12-31", "0001-01-01", "0026-03-10"):
            with self.subTest(inicio):
                resp = self.client.post(url, {**dados, "inicio": inicio})
                self.assertContains(resp, "Confira o ano", status_code=resp.status_code)
        self.assertEqual(Matricula.objects.count(), 1)

    def test_fim_com_ano_absurdo(self):
        resp = self.client.post(
            reverse("matricula_editar", args=[self.matricula.pk]),
            {"plano": self.matricula.plano_id, "dia_vencimento": 10, "desconto": "10,00", "fim": "9999-12-31"},
        )
        self.assertContains(resp, "Confira o ano")


class BuscaTest(TestCase):
    def setUp(self):
        self.org, self.user, _ = criar_org("A")
        self.client.force_login(self.user)
        self.zoe = Aluno.objects.create(organizacao=self.org, nome="Zoé D'Ávila Conceição")

    def buscar(self, q):
        return list(self.client.get(reverse("alunos_lista"), {"q": q}).context["alunos"].object_list)

    def test_ignora_acento_e_maiusculas(self):
        for q in ("ZOE", "zoé", "Zoé", "avila", "ÁVILA", "conceicao", "CONCEIÇÃO", "zoe  d'avila", "Zoe\u0301"):
            with self.subTest(q):
                self.assertEqual(self.buscar(q), [self.zoe])
        self.assertEqual(self.buscar("zoo"), [])

    def test_mudar_o_nome_muda_a_busca(self):
        self.zoe.nome = "Íris"
        self.zoe.save(update_fields=["nome"])
        self.assertEqual(self.buscar("iris"), [self.zoe])
        self.assertEqual(self.buscar("zoe"), [])

    def test_migracao_preenche_quem_ja_estava_cadastrado(self):
        Aluno.objects.filter(pk=self.zoe.pk).update(nome_busca="")
        import_module("apps.alunos.migrations.0004_nome_busca").preencher(apps, None)
        self.assertEqual(self.buscar("zoe"), [self.zoe])

    def test_caractere_nulo_no_endereco_da_400(self):
        """O PostgreSQL recusa o caractere nulo: era erro 500."""
        self.assertEqual(self.client.get(reverse("alunos_lista") + "?q=%00").status_code, 400)
        self.assertEqual(self.client.get("/alunos/%00/").status_code, 400)
