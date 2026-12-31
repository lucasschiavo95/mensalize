from datetime import UTC, date, datetime
from unittest.mock import patch

from django.test import TestCase
from django.urls import reverse

from apps.financeiro.models import Cobranca
from apps.financeiro.services import gerar_cobrancas
from apps.financeiro.tests import criar_org

from .models import Aluno, Matricula, Plano

HOJE = date(2026, 12, 15)


def hoje_fixo():
    return patch("django.utils.timezone.localdate", return_value=HOJE)


class MatriculaAcoesTest(TestCase):
    def setUp(self):
        self.org, self.user, self.m = criar_org("A")
        self.client.force_login(self.user)

    def acao(self, acao, matricula=None):
        m = matricula or self.m
        return self.client.post(reverse("matricula_acao", args=[m.pk, acao]))

    def test_pausar_e_reativar(self):
        self.acao("pausar")
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, Matricula.Status.PAUSADA)
        with hoje_fixo():
            resp = self.acao("reativar")
        self.assertRedirects(resp, reverse("aluno_detalhe", args=[self.m.aluno_id]))
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, Matricula.Status.ATIVA)
        # volta a cobrar só a partir da reativação, não os meses da pausa
        self.assertEqual(self.m.cobrar_a_partir_de, HOJE)

    def test_reativar_ativa_nao_mexe_em_nada(self):
        antes = self.m.cobrar_a_partir_de
        self.acao("reativar")
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, Matricula.Status.ATIVA)
        self.assertEqual(self.m.cobrar_a_partir_de, antes)

    def test_encerrar_preenche_fim_e_nao_reabre(self):
        with hoje_fixo():
            self.acao("encerrar")
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, Matricula.Status.ENCERRADA)
        self.assertEqual(self.m.fim, HOJE)
        self.acao("reativar")
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, Matricula.Status.ENCERRADA)
        self.assertEqual(gerar_cobrancas(date(2027, 1, 5)), 0)

    def test_encerrar_avisa_cobrancas_pendentes_sem_cancelar(self):
        gerar_cobrancas(date(2026, 12, 5))
        resp = self.acao("encerrar")
        resp = self.client.get(resp.url)
        self.assertContains(resp, "1 cobrança pendente. ")
        self.assertEqual(Cobranca.objects.get().status, Cobranca.Status.PENDENTE)

    def test_acao_desconhecida_e_get_sao_recusados(self):
        self.assertEqual(self.acao("apagar").status_code, 404)
        resp = self.client.get(reverse("matricula_acao", args=[self.m.pk, "pausar"]))
        self.assertEqual(resp.status_code, 405)
        self.m.refresh_from_db()
        self.assertEqual(self.m.status, Matricula.Status.ATIVA)

    def test_nao_mexe_em_matricula_de_outra_org(self):
        _, _, m_b = criar_org("B")
        self.assertEqual(self.acao("encerrar", m_b).status_code, 404)
        self.assertEqual(self.client.get(reverse("matricula_editar", args=[m_b.pk])).status_code, 404)
        m_b.refresh_from_db()
        self.assertEqual(m_b.status, Matricula.Status.ATIVA)


class MatriculaEditarTest(TestCase):
    def setUp(self):
        self.org, self.user, self.m = criar_org("A")
        self.client.force_login(self.user)
        self.url = reverse("matricula_editar", args=[self.m.pk])

    def dados(self, **kw):
        d = {"plano": self.m.plano_id, "dia_vencimento": 20, "desconto": "0", "fim": ""}
        d.update(kw)
        return d

    # Salvar também roda a rotina: sem fixar a data, a partir de janeiro ela já criaria a de janeiro
    @patch("django.utils.timezone.now", return_value=datetime(2026, 12, 5, 15, tzinfo=UTC))
    def test_mudanca_vale_so_para_proximas_cobrancas(self, _now):
        gerar_cobrancas(date(2026, 12, 5))
        resp = self.client.post(self.url, self.dados())
        self.assertRedirects(resp, reverse("aluno_detalhe", args=[self.m.aluno_id]))
        dezembro = Cobranca.objects.get()
        self.assertEqual((dezembro.vencimento, dezembro.valor_centavos), (date(2026, 12, 10), 14000))
        gerar_cobrancas(date(2027, 1, 15))
        janeiro = Cobranca.objects.get(competencia=date(2027, 1, 1))
        self.assertEqual((janeiro.vencimento, janeiro.valor_centavos), (date(2027, 1, 20), 15000))

    def test_fim_antes_do_inicio_e_recusado(self):
        resp = self.client.post(self.url, self.dados(fim="2025-01-01"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "antes do início")

    def test_dia_29_e_recusado(self):
        resp = self.client.post(self.url, self.dados(dia_vencimento=29))
        self.assertEqual(resp.status_code, 200)
        self.m.refresh_from_db()
        self.assertEqual(self.m.dia_vencimento, 10)

    def test_nao_aceita_plano_de_outra_org(self):
        _, _, m_b = criar_org("B")
        resp = self.client.post(self.url, self.dados(plano=m_b.plano_id))
        self.assertEqual(resp.status_code, 200)
        self.m.refresh_from_db()
        self.assertNotEqual(self.m.plano_id, m_b.plano_id)

    def test_plano_inativo_atual_continua_valido(self):
        Plano.objects.filter(pk=self.m.plano_id).update(ativo=False)
        resp = self.client.post(self.url, self.dados())
        self.assertEqual(resp.status_code, 302)

    def test_encerrada_nao_edita(self):
        self.m.status = Matricula.Status.ENCERRADA
        self.m.save()
        resp = self.client.post(self.url, self.dados())
        self.assertEqual(resp.status_code, 302)
        self.m.refresh_from_db()
        self.assertEqual(self.m.dia_vencimento, 10)


class PlanoEditarTest(TestCase):
    def setUp(self):
        self.org, self.user, self.m = criar_org("A")
        self.client.force_login(self.user)
        self.plano = self.m.plano

    def test_muda_valor_e_desativa(self):
        # campo type=number: o navegador sempre manda com ponto
        resp = self.client.post(reverse("plano_editar", args=[self.plano.pk]), {"nome": "Mensal", "valor": "180.00"})
        self.assertRedirects(resp, reverse("planos_lista"))
        self.plano.refresh_from_db()
        self.assertEqual(self.plano.valor_centavos, 18000)
        self.assertFalse(self.plano.ativo)
        # plano inativo some da nova matrícula, mas a matrícula existente segue cobrando
        resp = self.client.get(reverse("aluno_detalhe", args=[self.m.aluno_id]))
        self.assertNotIn(self.plano, resp.context["form"].fields["plano"].queryset)
        self.assertEqual(gerar_cobrancas(date(2026, 12, 5)), 1)
        self.assertEqual(Cobranca.objects.get().valor_centavos, 17000)

    def test_lista_mostra_inativo_e_link_de_edicao(self):
        Plano.objects.filter(pk=self.plano.pk).update(ativo=False)
        resp = self.client.get(reverse("planos_lista"))
        self.assertContains(resp, "Inativo")
        self.assertContains(resp, reverse("plano_editar", args=[self.plano.pk]))

    def test_nao_edita_plano_de_outra_org(self):
        _, _, m_b = criar_org("B")
        self.assertEqual(self.client.get(reverse("plano_editar", args=[m_b.plano_id])).status_code, 404)


class HistoricoAlunoTest(TestCase):
    def setUp(self):
        self.org, self.user, self.m = criar_org("A", cobrar_a_partir_de=date(2026, 10, 1))
        self.client.force_login(self.user)
        gerar_cobrancas(date(2026, 12, 5))  # out, nov, dez

    def test_mostra_historico_e_totais(self):
        Cobranca.objects.filter(competencia=date(2026, 10, 1)).update(status=Cobranca.Status.PAGA)
        with hoje_fixo():
            resp = self.client.get(reverse("aluno_detalhe", args=[self.m.aluno_id]))
        self.assertEqual(len(resp.context["cobrancas"]), 3)
        self.assertContains(resp, "12/2026")
        self.assertContains(resp, "10/2026")
        r = resp.context["resumo"]
        self.assertEqual(r["em_aberto"], 28000)  # nov + dez
        self.assertEqual(r["atrasado"], 28000)  # ambas vencidas em 15/12
        self.assertEqual(r["pago"], 14000)

    def test_nao_mostra_cobranca_de_outro_aluno(self):
        # outro aluno da MESMA escola, e um de outra escola
        outro = Aluno.objects.create(organizacao=self.org, nome="Outro aluno")
        Matricula.objects.create(
            organizacao=self.org,
            aluno=outro,
            plano=self.m.plano,
            dia_vencimento=10,
            inicio=date(2026, 1, 1),
            cobrar_a_partir_de=date(2026, 12, 1),
        )
        criar_org("B", cobrar_a_partir_de=date(2026, 12, 1))
        gerar_cobrancas(date(2026, 12, 5))
        self.assertEqual(Cobranca.objects.count(), 5)
        resp = self.client.get(reverse("aluno_detalhe", args=[self.m.aluno_id]))
        self.assertTrue(all(c.matricula_id == self.m.pk for c in resp.context["cobrancas"]))
