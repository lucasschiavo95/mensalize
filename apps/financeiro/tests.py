from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.alunos.models import Aluno, Matricula, Plano
from apps.organizacoes.models import Membro, Organizacao

from .models import Cobranca
from .services import gerar_cobrancas, proximo_vencimento
from .templatetags.dinheiro import reais


def criar_org(nome):
    org = Organizacao.objects.create(nome=nome, slug=nome.lower())
    user = User.objects.create_user(username=f"dono-{nome}", password="senha-forte-123")
    Membro.objects.create(organizacao=org, usuario=user)
    plano = Plano.objects.create(organizacao=org, nome="Mensal", valor_centavos=15000)
    aluno = Aluno.objects.create(organizacao=org, nome=f"Aluno {nome}", telefone="11999999999")
    matricula = Matricula.objects.create(
        organizacao=org, aluno=aluno, plano=plano, dia_vencimento=10,
        desconto_centavos=1000, inicio=date(2026, 1, 1),
    )
    return org, user, matricula


class ProximoVencimentoTest(TestCase):
    def test_mesmo_mes(self):
        self.assertEqual(proximo_vencimento(10, date(2026, 12, 5)), date(2026, 12, 10))

    def test_vira_o_ano(self):
        self.assertEqual(proximo_vencimento(5, date(2026, 12, 20)), date(2027, 1, 5))


@override_settings(DIAS_ANTECEDENCIA_COBRANCA=7)
class GerarCobrancasTest(TestCase):
    def setUp(self):
        self.org, self.user, self.matricula = criar_org("A")

    def test_gera_dentro_da_janela_com_desconto(self):
        self.assertEqual(gerar_cobrancas(date(2026, 12, 5)), 1)
        c = Cobranca.objects.get()
        self.assertEqual(c.vencimento, date(2026, 12, 10))
        self.assertEqual(c.competencia, date(2026, 12, 1))
        self.assertEqual(c.valor_centavos, 14000)

    def test_fora_da_janela_nao_gera(self):
        self.assertEqual(gerar_cobrancas(date(2026, 12, 1)), 0)

    def test_idempotente(self):
        gerar_cobrancas(date(2026, 12, 5))
        gerar_cobrancas(date(2026, 12, 6))
        self.assertEqual(Cobranca.objects.count(), 1)

    def test_matricula_pausada_nao_gera(self):
        self.matricula.status = Matricula.Status.PAUSADA
        self.matricula.save()
        self.assertEqual(gerar_cobrancas(date(2026, 12, 5)), 0)


class IsolamentoEntreOrganizacoesTest(TestCase):
    """Um cliente nunca pode ver ou alterar dados de outro."""

    def setUp(self):
        self.org_a, self.user_a, _ = criar_org("A")
        self.org_b, _, self.matricula_b = criar_org("B")
        gerar_cobrancas(date(2026, 12, 5))
        self.cobranca_b = Cobranca.objects.get(organizacao=self.org_b)
        self.client.force_login(self.user_a)

    def test_lista_de_alunos_so_mostra_os_seus(self):
        resp = self.client.get(reverse("alunos_lista"))
        self.assertContains(resp, "Aluno A")
        self.assertNotContains(resp, "Aluno B")

    def test_nao_abre_aluno_de_outra_org(self):
        resp = self.client.get(reverse("aluno_detalhe", args=[self.matricula_b.aluno_id]))
        self.assertEqual(resp.status_code, 404)

    def test_nao_da_baixa_em_cobranca_de_outra_org(self):
        resp = self.client.post(reverse("cobranca_baixa", args=[self.cobranca_b.pk]))
        self.assertEqual(resp.status_code, 404)
        self.cobranca_b.refresh_from_db()
        self.assertEqual(self.cobranca_b.status, Cobranca.Status.PENDENTE)


class FluxoTelasTest(TestCase):
    def test_baixa_manual_via_htmx(self):
        org, user, _ = criar_org("A")
        gerar_cobrancas(date(2026, 12, 5))
        c = Cobranca.objects.get()
        self.client.force_login(user)
        resp = self.client.post(reverse("cobranca_baixa", args=[c.pk]), {"forma": "dinheiro"}, HTTP_HX_REQUEST="true")
        self.assertContains(resp, "Paga")
        c.refresh_from_db()
        self.assertEqual(c.status, Cobranca.Status.PAGA)

    def test_pagina_publica(self):
        criar_org("A")
        gerar_cobrancas(date(2026, 12, 5))
        c = Cobranca.objects.get()
        resp = self.client.get(reverse("pagar", args=[c.token_publico]))
        self.assertContains(resp, "R$ 140,00")

    def test_usuario_sem_org_vai_para_onboarding(self):
        user = User.objects.create_user(username="novo", password="senha-forte-123")
        self.client.force_login(user)
        self.assertRedirects(self.client.get(reverse("dashboard")), reverse("onboarding"))


class ReaisTest(TestCase):
    def test_formato(self):
        self.assertEqual(reais(1234567), "R$ 12.345,67")
        self.assertEqual(reais(5), "R$ 0,05")


class DashboardRecebidoTest(TestCase):
    """O 'Recebido' do painel soma pelo mês do pagamento, não do vencimento."""

    def test_recebido_usa_data_do_pagamento(self):
        from datetime import timedelta

        from django.utils import timezone

        org, user, m = criar_org("A")
        agora = timezone.now()
        hoje = timezone.localdate()
        mes_passado = (hoje.replace(day=1) - timedelta(days=1)).replace(day=10)
        # Cobrança do mês passado paga agora: entra no recebido
        Cobranca.objects.create(
            organizacao=org, matricula=m, competencia=mes_passado.replace(day=1),
            valor_centavos=10000, vencimento=mes_passado,
            status=Cobranca.Status.PAGA, pago_em=agora,
        )
        # Cobrança deste mês paga no mês passado (adiantada): não entra
        Cobranca.objects.create(
            organizacao=org, matricula=m, competencia=hoje.replace(day=1),
            valor_centavos=5000, vencimento=hoje.replace(day=10),
            status=Cobranca.Status.PAGA, pago_em=agora - timedelta(days=40),
        )
        self.client.force_login(user)
        resumo = self.client.get(reverse("dashboard")).context["resumo"]
        self.assertEqual(resumo["recebido"], 10000)
        self.assertEqual(resumo["pendente"], 0)
