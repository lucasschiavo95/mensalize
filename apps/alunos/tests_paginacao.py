from datetime import date

from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from apps.financeiro.models import Cobranca
from apps.financeiro.tests import criar_org

from .models import Aluno


def criar_cobrancas(matricula, meses, status=Cobranca.Status.PENDENTE):
    """Uma cobrança por mês de 2026 (1 = janeiro)."""
    return [
        Cobranca.objects.create(
            organizacao=matricula.organizacao,
            matricula=matricula,
            competencia=date(2026, mes, 1),
            vencimento=date(2026, mes, 10),
            valor_centavos=10000,
            status=status,
        )
        for mes in meses
    ]


@override_settings(ITENS_POR_PAGINA=2)
class PaginacaoAlunosTest(TestCase):
    def setUp(self):
        self.org, self.user, _ = criar_org("A")  # cria o "Aluno A"
        for nome in ("Bruno", "Carla", "Bruna", "Daniel"):
            Aluno.objects.create(organizacao=self.org, nome=nome)
        criar_org("Outra")  # aluno de outra organização não entra na contagem
        self.client.force_login(self.user)

    def nomes(self, **params):
        resp = self.client.get(reverse("alunos_lista"), params)
        return [a.nome for a in resp.context["alunos"]], resp

    def test_paginas_em_ordem_alfabetica(self):
        self.assertEqual(self.nomes()[0], ["Aluno A", "Bruna"])
        self.assertEqual(self.nomes(pagina=2)[0], ["Bruno", "Carla"])
        nomes, resp = self.nomes(pagina=3)
        self.assertEqual(nomes, ["Daniel"])
        self.assertContains(resp, "Página 3 de 3")
        self.assertContains(resp, "5 alunos")

    def test_pagina_invalida_ou_alem_do_fim(self):
        self.assertEqual(self.nomes(pagina="abc")[0], ["Aluno A", "Bruna"])
        self.assertEqual(self.nomes(pagina=0)[0], ["Daniel"])
        self.assertEqual(self.nomes(pagina=99)[0], ["Daniel"])

    def test_links_de_navegacao(self):
        _, resp = self.nomes(pagina=2)
        self.assertContains(resp, 'href="?pagina=1"')
        self.assertContains(resp, 'href="?pagina=3"')
        _, resp = self.nomes()
        self.assertNotContains(resp, 'rel="prev"')
        self.assertContains(resp, 'href="?pagina=2"')

    def test_busca_pelo_htmx_mantem_o_termo_nos_links(self):
        resp = self.client.get(reverse("alunos_lista"), {"q": "brun"}, headers={"HX-Request": "true"})
        self.assertEqual([a.nome for a in resp.context["alunos"]], ["Bruna", "Bruno"])
        self.assertNotContains(resp, "Paginação")  # só 2 resultados: uma página
        Aluno.objects.create(organizacao=self.org, nome="Brunella")
        resp = self.client.get(reverse("alunos_lista"), {"q": "brun"}, headers={"HX-Request": "true"})
        self.assertTemplateNotUsed(resp, "alunos/lista.html")
        self.assertContains(resp, 'href="?q=brun&amp;pagina=2"')

    def test_uma_pagina_so_nao_mostra_navegacao(self):
        with self.settings(ITENS_POR_PAGINA=30):
            _, resp = self.nomes()
        self.assertNotContains(resp, "Paginação")

    def test_nomes_iguais_nao_repetem_nem_somem_entre_paginas(self):
        Aluno.objects.filter(organizacao=self.org).update(nome="Igual")
        vistos = []
        for pagina in (1, 2, 3):
            resp = self.client.get(reverse("alunos_lista"), {"pagina": pagina})
            vistos += [a.pk for a in resp.context["alunos"]]
        self.assertCountEqual(vistos, Aluno.objects.filter(organizacao=self.org).values_list("pk", flat=True))


@override_settings(ITENS_POR_PAGINA=2)
class PaginacaoCobrancasTest(TestCase):
    def setUp(self):
        self.org, self.user, self.m = criar_org("A")
        self.client.force_login(self.user)

    def test_todas_aparecem_uma_vez(self):
        criadas = criar_cobrancas(self.m, range(1, 6))
        _, _, outra = criar_org("Outra")
        criar_cobrancas(outra, [1, 2])
        vistas = []
        for pagina in (1, 2, 3):
            resp = self.client.get(reverse("cobrancas_lista"), {"pagina": pagina})
            vistas += [c.pk for c in resp.context["cobrancas"]]
        self.assertEqual(vistas, [c.pk for c in reversed(criadas)])  # vencimento mais recente primeiro
        self.assertContains(resp, "5 cobranças")

    def test_filtro_de_status_fica_nos_links(self):
        criar_cobrancas(self.m, range(1, 6))
        criar_cobrancas(self.m, range(6, 8), status=Cobranca.Status.PAGA)
        resp = self.client.get(reverse("cobrancas_lista"), {"status": "paga"})
        self.assertNotContains(resp, "Paginação")
        resp = self.client.get(reverse("cobrancas_lista"), {"status": "pendente"})
        self.assertContains(resp, "Página 1 de 3")
        self.assertContains(resp, 'href="?status=pendente&amp;pagina=2"')

    def test_link_whatsapp_nas_linhas_da_pagina(self):
        criar_cobrancas(self.m, range(1, 4))
        resp = self.client.get(reverse("cobrancas_lista"), {"pagina": 2})
        self.assertContains(resp, "https://wa.me/", count=1)


@override_settings(ITENS_POR_PAGINA=2)
class PaginacaoHistoricoDoAlunoTest(TestCase):
    def setUp(self):
        self.org, self.user, self.m = criar_org("A")
        self.client.force_login(self.user)
        criar_cobrancas(self.m, range(1, 5))
        criar_cobrancas(self.m, [5], status=Cobranca.Status.PAGA)

    def test_historico_paginado_com_ancora(self):
        url = reverse("aluno_detalhe", args=[self.m.aluno_id])
        resp = self.client.get(url)
        self.assertEqual([c.competencia.month for c in resp.context["cobrancas"]], [5, 4])
        self.assertContains(resp, 'href="?pagina=2#historico"')
        resp = self.client.get(url, {"pagina": 3})
        self.assertEqual([c.competencia.month for c in resp.context["cobrancas"]], [1])

    def test_resumo_soma_todas_as_paginas(self):
        resp = self.client.get(reverse("aluno_detalhe", args=[self.m.aluno_id]), {"pagina": 3})
        self.assertEqual(resp.context["resumo"]["em_aberto"], 40000)
        self.assertEqual(resp.context["resumo"]["pago"], 10000)


@override_settings(ITENS_POR_PAGINA=2)
class ConsultasPaginadasTest(TestCase):
    """Cada lista busca no banco só a página (LIMIT) e com ordem total (termina na chave)."""

    def setUp(self):
        self.org, self.user, self.m = criar_org("A")
        self.client.force_login(self.user)
        criar_cobrancas(self.m, range(1, 6))
        for nome in ("B", "C", "D"):
            Aluno.objects.create(organizacao=self.org, nome=nome)

    def consulta_da_lista(self, url, tabela):
        with CaptureQueriesContext(connection) as consultas:
            self.client.get(url)
        selects = [q["sql"] for q in consultas if q["sql"].startswith("SELECT") and f'FROM "{tabela}"' in q["sql"]]
        return [sql for sql in selects if "ORDER BY" in sql and "COUNT(" not in sql]

    def verificar(self, url, tabela, desempate):
        (sql,) = self.consulta_da_lista(url, tabela)
        self.assertIn("LIMIT 2", sql)
        self.assertTrue(sql.rstrip().split(" LIMIT")[0].endswith(desempate), sql)

    def test_alunos(self):
        self.verificar(reverse("alunos_lista"), "alunos_aluno", '"alunos_aluno"."id" ASC')

    def test_cobrancas(self):
        self.verificar(reverse("cobrancas_lista"), "financeiro_cobranca", '"financeiro_cobranca"."id" ASC')

    def test_historico_do_aluno(self):
        self.verificar(
            reverse("aluno_detalhe", args=[self.m.aluno_id]), "financeiro_cobranca", '"financeiro_cobranca"."id" DESC'
        )
