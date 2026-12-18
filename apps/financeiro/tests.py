from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.alunos.models import Aluno, Matricula, Plano
from apps.organizacoes.models import Membro, Organizacao

from .models import Cobranca
from .services import gerar_cobrancas, proximo_vencimento
from .templatetags.dinheiro import reais


def criar_org(nome, cobrar_a_partir_de=date(2026, 12, 1)):
    org = Organizacao.objects.create(nome=nome, slug=nome.lower())
    user = User.objects.create_user(username=f"dono-{nome}", password="senha-forte-123")
    Membro.objects.create(organizacao=org, usuario=user)
    plano = Plano.objects.create(organizacao=org, nome="Mensal", valor_centavos=15000)
    aluno = Aluno.objects.create(organizacao=org, nome=f"Aluno {nome}", telefone="11999999999")
    matricula = Matricula.objects.create(
        organizacao=org,
        aluno=aluno,
        plano=plano,
        dia_vencimento=10,
        desconto_centavos=1000,
        inicio=date(2026, 1, 1),
        # simula uma matrícula cadastrada nesta data (os testes usam datas fixas)
        cobrar_a_partir_de=cobrar_a_partir_de,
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
        _, user, _ = criar_org("A")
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
            organizacao=org,
            matricula=m,
            competencia=mes_passado.replace(day=1),
            valor_centavos=10000,
            vencimento=mes_passado,
            status=Cobranca.Status.PAGA,
            pago_em=agora,
        )
        # Cobrança deste mês paga no mês passado (adiantada): não entra
        Cobranca.objects.create(
            organizacao=org,
            matricula=m,
            competencia=hoje.replace(day=1),
            valor_centavos=5000,
            vencimento=hoje.replace(day=10),
            status=Cobranca.Status.PAGA,
            pago_em=agora - timedelta(days=40),
        )
        self.client.force_login(user)
        resumo = self.client.get(reverse("dashboard")).context["resumo"]
        self.assertEqual(resumo["recebido"], 10000)
        self.assertEqual(resumo["pendente"], 0)


@override_settings(DIAS_ANTECEDENCIA_COBRANCA=7)
class AlunoInativoTest(TestCase):
    """Bug 1: aluno inativo não pode continuar sendo cobrado."""

    def test_aluno_inativo_nao_gera_cobranca(self):
        _, _, m = criar_org("A")
        m.aluno.ativo = False
        m.aluno.save()
        self.assertEqual(gerar_cobrancas(date(2026, 12, 5)), 0)

    def test_aluno_reativado_volta_a_gerar(self):
        _, _, m = criar_org("A")
        m.aluno.ativo = False
        m.aluno.save()
        gerar_cobrancas(date(2026, 12, 5))
        m.aluno.ativo = True
        m.aluno.save()
        self.assertEqual(gerar_cobrancas(date(2026, 12, 6)), 1)


@override_settings(DIAS_ANTECEDENCIA_COBRANCA=7)
class MesesPerdidosTest(TestCase):
    """Bug 2: se a tarefa ficar parada, os meses que passaram não podem sumir."""

    def competencias(self):
        return sorted(c.strftime("%m/%Y") for c in Cobranca.objects.values_list("competencia", flat=True))

    def test_recupera_meses_quando_a_tarefa_volta(self):
        criar_org("A")
        gerar_cobrancas(date(2026, 12, 5))  # gera dezembro
        # tarefa parada até 20/03: janeiro, fevereiro e março tinham vencido
        self.assertEqual(gerar_cobrancas(date(2027, 3, 20)), 3)
        self.assertEqual(self.competencias(), ["01/2027", "02/2027", "03/2027", "12/2026"])

    def test_primeira_execucao_atrasada_recupera_desde_o_cadastro(self):
        criar_org("A", cobrar_a_partir_de=date(2026, 12, 1))
        # nada rodou desde o cadastro; em 15/01 dezembro e janeiro já venceram
        self.assertEqual(gerar_cobrancas(date(2027, 1, 15)), 2)

    def test_nao_cobra_meses_antes_do_cadastro(self):
        # aluno começou em janeiro, mas só foi cadastrado em dezembro
        criar_org("A", cobrar_a_partir_de=date(2026, 12, 1))
        gerar_cobrancas(date(2026, 12, 5))
        self.assertEqual(self.competencias(), ["12/2026"])

    def test_cadastro_novo_cobra_a_partir_de_hoje(self):
        from django.utils import timezone

        _, _, m = criar_org("A", cobrar_a_partir_de=None)
        self.assertEqual(m.cobrar_a_partir_de, timezone.localdate())

    def test_reativar_matricula_nao_cobra_meses_da_pausa(self):
        from unittest.mock import patch

        _, _, m = criar_org("A")
        gerar_cobrancas(date(2026, 12, 5))  # dezembro
        m.status = Matricula.Status.PAUSADA
        m.save()
        # reativada em 05/04/2027 (janeiro a março ficaram em pausa)
        with patch("apps.alunos.models.timezone.localdate", return_value=date(2027, 4, 5)):
            m = Matricula.objects.get(pk=m.pk)
            m.status = Matricula.Status.ATIVA
            m.save()
        self.assertEqual(m.cobrar_a_partir_de, date(2027, 4, 5))
        gerar_cobrancas(date(2027, 4, 5))
        self.assertEqual(self.competencias(), ["04/2027", "12/2026"])

    def test_respeita_fim_da_matricula(self):
        _, _, m = criar_org("A")
        m.fim = date(2027, 1, 31)
        m.save()
        gerar_cobrancas(date(2027, 5, 1))
        self.assertEqual(self.competencias(), ["01/2027", "12/2026"])

    def test_teto_de_meses_por_execucao(self):
        from .services import MAX_MESES_POR_EXECUCAO

        criar_org("A")
        self.assertEqual(gerar_cobrancas(date(2029, 12, 1)), MAX_MESES_POR_EXECUCAO)


class BaixaManualTest(TestCase):
    """Bug 3: baixa só em cobrança pendente e com forma de pagamento válida."""

    def setUp(self):
        self.org, self.user, _ = criar_org("A")
        gerar_cobrancas(date(2026, 12, 5))
        self.c = Cobranca.objects.get()
        self.client.force_login(self.user)

    def baixa(self, forma="dinheiro"):
        return self.client.post(reverse("cobranca_baixa", args=[self.c.pk]), {"forma": forma}, HTTP_HX_REQUEST="true")

    def test_nao_da_baixa_em_cobranca_cancelada(self):
        self.c.status = Cobranca.Status.CANCELADA
        self.c.save()
        resp = self.baixa()
        self.assertEqual(resp.status_code, 200)
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, Cobranca.Status.CANCELADA)
        self.assertIsNone(self.c.pago_em)

    def test_baixa_repetida_nao_muda_a_primeira(self):
        self.baixa("pix")
        self.c.refresh_from_db()
        pago_em = self.c.pago_em
        self.baixa("dinheiro")
        self.c.refresh_from_db()
        self.assertEqual(self.c.forma_pagamento, "pix")
        self.assertEqual(self.c.pago_em, pago_em)

    def test_forma_invalida_e_recusada(self):
        resp = self.baixa("qualquer-coisa")
        self.assertEqual(resp.status_code, 400)
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, Cobranca.Status.PENDENTE)

    def test_servico_recusa_forma_invalida(self):
        from .services import BaixaInvalida, dar_baixa_manual

        with self.assertRaises(BaixaInvalida):
            dar_baixa_manual(self.c, "qualquer-c")


class DesfazerECancelarTest(TestCase):
    def setUp(self):
        self.org, self.user, _ = criar_org("A")
        gerar_cobrancas(date(2026, 12, 5))
        self.c = Cobranca.objects.get()
        self.client.force_login(self.user)

    def post(self, nome, contexto=""):
        return self.client.post(reverse(nome, args=[self.c.pk]), {"contexto": contexto}, HTTP_HX_REQUEST="true")

    def test_desfazer_baixa_manual(self):
        self.client.post(reverse("cobranca_baixa", args=[self.c.pk]), {"forma": "dinheiro"}, HTTP_HX_REQUEST="true")
        self.c.refresh_from_db()
        self.assertTrue(self.c.baixa_manual)
        resp = self.post("cobranca_desfazer_baixa")
        self.assertContains(resp, "Dar baixa")
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, Cobranca.Status.PENDENTE)
        self.assertIsNone(self.c.pago_em)
        self.assertEqual(self.c.forma_pagamento, "")
        self.assertFalse(self.c.baixa_manual)

    def test_nao_desfaz_pagamento_que_veio_do_gateway(self):
        self.c.status = Cobranca.Status.PAGA
        self.c.forma_pagamento = "pix"
        self.c.baixa_manual = False
        self.c.save()
        resp = self.post("cobranca_desfazer_baixa")
        self.assertContains(resp, "manualmente")
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, Cobranca.Status.PAGA)

    def test_cancelar_sem_pix(self):
        resp = self.post("cobranca_cancelar")
        self.assertContains(resp, "Cancelada")
        self.assertNotContains(resp, "Dar baixa")
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, Cobranca.Status.CANCELADA)
        self.assertIsNotNone(self.c.cancelada_em)
        # mês cancelado não é gerado de novo
        self.assertEqual(gerar_cobrancas(date(2026, 12, 6)), 0)

    def test_nao_cancela_cobranca_paga(self):
        self.c.status = Cobranca.Status.PAGA
        self.c.save()
        resp = self.post("cobranca_cancelar")
        self.assertContains(resp, "pendente")
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, Cobranca.Status.PAGA)

    def test_contexto_aluno_mostra_o_mes(self):
        resp = self.post("cobranca_cancelar", contexto="aluno")
        self.assertContains(resp, "12/2026")
        self.assertNotContains(resp, "Aluno A")

    def test_contexto_estranho_vira_padrao(self):
        # desfazer em pendente devolve a linha com os botões, que levam o contexto
        resp = self.post("cobranca_desfazer_baixa", contexto='"><script>')
        self.assertNotContains(resp, "<script>")
        self.assertNotContains(resp, "script")
        self.assertContains(resp, "Aluno A")

    def test_nao_mexe_em_cobranca_de_outra_org(self):
        _, user_b, _ = criar_org("B")
        self.client.force_login(user_b)
        self.assertEqual(self.post("cobranca_cancelar").status_code, 404)
        self.assertEqual(self.post("cobranca_desfazer_baixa").status_code, 404)
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, Cobranca.Status.PENDENTE)

    def test_lista_geral_abre_com_cobrancas(self):
        # regressão: a linha da tabela quebrava (erro 500) fora da página do aluno
        resp = self.client.get(reverse("cobrancas_lista"))
        self.assertContains(resp, reverse("aluno_detalhe", args=[self.c.matricula.aluno_id]))
        self.assertContains(resp, "Cancelar")

    def test_get_e_recusado(self):
        self.assertEqual(self.client.get(reverse("cobranca_cancelar", args=[self.c.pk])).status_code, 405)


class FormaDaBaixaTest(TestCase):
    """Dar baixa pergunta como o dinheiro chegou: dinheiro, ou Pix direto/transferência."""

    def setUp(self):
        self.org, self.user, _ = criar_org("A")
        gerar_cobrancas(date(2026, 12, 5))
        self.c = Cobranca.objects.get()
        self.client.force_login(self.user)

    def linha(self, **params):
        return self.client.get(reverse("cobranca_linha", args=[self.c.pk]), params, HTTP_HX_REQUEST="true")

    def test_dar_baixa_primeiro_pergunta_a_forma(self):
        resp = self.client.get(reverse("cobrancas_lista"))
        url = reverse("cobranca_linha", args=[self.c.pk])
        self.assertContains(resp, f'hx-get="{url}?escolher=forma&amp;contexto="')
        resp = self.linha(escolher="forma")
        self.assertContains(resp, "Recebeu como?")
        self.assertContains(resp, "autofocus")
        self.assertContains(resp, '"forma": "dinheiro"')
        self.assertContains(resp, '"forma": "transferencia"')
        self.assertContains(resp, "Pix direto ou transferência")
        self.assertNotContains(resp, "Cancelar</button>")  # na escolha, só as formas e Voltar
        self.c.refresh_from_db()
        self.assertEqual(self.c.status, Cobranca.Status.PENDENTE)  # perguntar não grava nada

    def test_voltar_mostra_a_linha_de_antes(self):
        resp = self.linha()
        self.assertContains(resp, "Dar baixa")
        self.assertNotContains(resp, "Recebeu como?")

    def test_contexto_da_pagina_do_aluno_e_mantido(self):
        resp = self.linha(escolher="forma", contexto="aluno")
        self.assertContains(resp, "12/2026")  # 1ª coluna com o mês, como na página do aluno
        self.assertContains(resp, '"contexto": "aluno"')
        self.assertContains(resp, "?contexto=aluno")

    def test_baixa_por_transferencia(self):
        resp = self.client.post(
            reverse("cobranca_baixa", args=[self.c.pk]), {"forma": "transferencia"}, HTTP_HX_REQUEST="true"
        )
        self.assertContains(resp, "transferência")
        self.c.refresh_from_db()
        self.assertEqual((self.c.status, self.c.forma_pagamento), (Cobranca.Status.PAGA, "transferencia"))
        self.assertTrue(self.c.baixa_manual)

    def test_cobranca_ja_paga_nao_pergunta(self):
        self.c.status = Cobranca.Status.PAGA
        self.c.save()
        self.assertNotContains(self.linha(escolher="forma"), "Recebeu como?")

    def test_linha_de_outro_negocio_nao_aparece(self):
        _, outro, _ = criar_org("B")
        self.client.force_login(outro)
        self.assertEqual(self.linha().status_code, 404)

    def test_linha_so_por_get(self):
        resp = self.client.post(reverse("cobranca_linha", args=[self.c.pk]), HTTP_HX_REQUEST="true")
        self.assertEqual(resp.status_code, 405)
