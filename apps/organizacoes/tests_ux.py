"""Uso no dia a dia: primeiro acesso, retorno das ações e o que cada tela mostra."""

from datetime import date, timedelta
from unittest import mock
from urllib.parse import unquote

from django.contrib.auth.models import User
from django.db import DatabaseError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.alunos.models import Aluno, Matricula, Plano
from apps.alunos.telefone import formatar
from apps.financeiro.models import Cobranca
from apps.financeiro.tests_mercadopago import conectar

from .models import Membro, Organizacao


class Base(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("dona", password="senha-forte-123")
        self.org = Organizacao.objects.create(nome="Studio", slug="studio")
        Membro.objects.create(organizacao=self.org, usuario=self.user)
        self.client.force_login(self.user)
        self.hoje = timezone.localdate()

    def plano(self, valor=15000):
        return Plano.objects.create(organizacao=self.org, nome="Mensal", valor_centavos=valor)

    def aluno(self, nome="Ana", **campos):
        return Aluno.objects.create(organizacao=self.org, nome=nome, telefone="11999990000", **campos)

    def matricula(self, aluno, plano, dia=10):
        return Matricula.objects.create(
            organizacao=self.org, aluno=aluno, plano=plano, dia_vencimento=dia, inicio=date(2026, 1, 1)
        )

    def cobranca(self, matricula, vencimento, status=Cobranca.Status.PENDENTE):
        return Cobranca.objects.create(
            organizacao=self.org,
            matricula=matricula,
            competencia=vencimento.replace(day=1),
            valor_centavos=matricula.plano.valor_centavos,
            vencimento=vencimento,
            status=status,
        )


class PrimeirosPassosTest(Base):
    def test_negocio_novo_ve_os_tres_passos(self):
        resp = self.client.get("/")
        self.assertContains(resp, "Primeiros passos")
        self.assertContains(resp, reverse("planos_lista"))
        self.assertContains(resp, reverse("aluno_novo"))

    def test_passos_feitos_ficam_marcados(self):
        self.plano()
        aluno = self.aluno()
        resp = self.client.get("/")
        self.assertContains(resp, "(feito)", count=2)
        # o terceiro passo leva direto à ficha do aluno, onde se matricula
        self.assertContains(resp, reverse("aluno_detalhe", args=[aluno.pk]))

    def test_some_depois_da_primeira_matricula(self):
        self.matricula(self.aluno(), self.plano())
        self.assertNotContains(self.client.get("/"), "Primeiros passos")


class MatricularTest(Base):
    def matricular(self, aluno, plano, dia):
        url = reverse("aluno_detalhe", args=[aluno.pk])
        dados = {"plano": plano.pk, "dia_vencimento": dia, "desconto": "0", "inicio": self.hoje.isoformat()}
        return self.client.post(url, dados, follow=True)

    @override_settings(DIAS_ANTECEDENCIA_COBRANCA=40)
    def test_cobranca_no_prazo_aparece_na_hora(self):
        aluno, plano = self.aluno(), self.plano()
        resp = self.matricular(aluno, plano, 10)
        self.assertEqual(Cobranca.objects.filter(matricula__aluno=aluno).count(), 1)
        self.assertContains(resp, "Matrícula criada. A primeira cobrança (R$ 150,00")
        self.assertContains(resp, "já está no histórico abaixo")

    @override_settings(DIAS_ANTECEDENCIA_COBRANCA=0)
    def test_cobranca_fora_do_prazo_diz_quando_aparece(self):
        aluno, plano = self.aluno(), self.plano()
        dia = self.hoje.day + 1 if self.hoje.day < 28 else 1  # vence depois de hoje
        resp = self.matricular(aluno, plano, dia)
        self.assertFalse(Cobranca.objects.filter(matricula__aluno=aluno).exists())
        vencimento = Matricula.objects.get(aluno=aluno).cobrar_a_partir_de
        primeiro = (
            self.hoje.replace(day=dia)
            if dia > self.hoje.day
            else date(self.hoje.year + (self.hoje.month == 12), self.hoje.month % 12 + 1, dia)
        )
        self.assertEqual(vencimento, self.hoje)
        self.assertContains(resp, f"vence {primeiro:%d/%m}) aparece aqui em {primeiro:%d/%m}")

    def test_aluno_inativo_avisa_que_nao_cobra(self):
        aluno, plano = self.aluno(ativo=False), self.plano()
        resp = self.matricular(aluno, plano, 10)
        self.assertContains(resp, "O cadastro está inativo")
        self.assertFalse(Cobranca.objects.exists())

    def test_cadastrar_aluno_diz_o_proximo_passo(self):
        resp = self.client.post(reverse("aluno_novo"), {"nome": "Bia", "telefone": "", "ativo": "on"}, follow=True)
        self.assertContains(resp, "Cadastro de Bia feito. Agora escolha o plano em Nova matrícula.")

    def test_formulario_de_matricula_recolhido_quando_ja_tem_matricula(self):
        aluno, plano = self.aluno(), self.plano()
        url = reverse("aluno_detalhe", args=[aluno.pk])
        self.assertContains(
            self.client.get(url), '<details class="bg-white rounded-xl shadow-sm self-start group" open>'
        )
        self.matricula(aluno, plano)
        self.assertNotContains(self.client.get(url), 'self-start group" open>')


class PainelEmAtrasoTest(Base):
    def setUp(self):
        super().setUp()
        self.ana = self.aluno()
        self.vencida = self.cobranca(self.matricula(self.ana, self.plano()), self.hoje - timedelta(days=3))

    def test_atrasado_leva_ao_aluno_e_tem_whatsapp(self):
        resp = self.client.get("/")
        self.assertContains(resp, reverse("aluno_detalhe", args=[self.ana.pk]) + "#historico")
        self.assertContains(resp, "https://wa.me/5511999990000")
        self.assertContains(resp, reverse("cobrancas_lista") + "?status=vencidas")

    def test_whatsapp_sem_pix_nao_manda_link_de_pagamento(self):
        texto = unquote(self.client.get("/").content.decode())
        self.assertIn(f"venceu em {self.vencida.vencimento:%d/%m}. Qualquer dúvida", texto)
        self.assertNotIn("/pagar/", texto)

    def test_whatsapp_com_pix_manda_o_link(self):
        conectar(self.org)
        texto = unquote(self.client.get("/").content.decode())
        self.assertIn(f"Para pagar via Pix: http://testserver/pagar/{self.vencida.token_publico}/", texto)


class PaginaDePagamentoTest(Base):
    def test_sem_pix_explica_como_pagar_sem_parecer_erro(self):
        c = self.cobranca(self.matricula(self.aluno(), self.plano()), self.hoje + timedelta(days=5))
        self.client.logout()
        resp = self.client.get(reverse("pagar", args=[c.token_publico]))
        self.assertContains(resp, "Para pagar, combine a forma de pagamento com Studio.")
        self.assertNotContains(resp, "não foi configurado")


class ListaDeAlunosTest(Base):
    def test_mostra_plano_e_situacao(self):
        plano = Plano.objects.create(organizacao=self.org, nome="Futebol 2x", valor_centavos=15000)
        atrasada = self.matricula(self.aluno("Ana"), plano)
        self.cobranca(atrasada, self.hoje - timedelta(days=2))
        self.matricula(self.aluno("Bia"), plano)
        self.aluno("Caio")
        self.aluno("Duda", ativo=False)
        resp = self.client.get(reverse("alunos_lista"))
        self.assertContains(resp, "Atrasado</span> R$ 150,00")
        self.assertContains(resp, "Em dia")
        self.assertContains(resp, "Matricular")  # Caio, sem matrícula
        self.assertContains(resp, "Inativo")
        self.assertContains(resp, "Futebol 2x", count=2)

    def test_lista_vazia_convida_a_cadastrar(self):
        self.assertContains(self.client.get(reverse("alunos_lista")), "Cadastre o primeiro")


class MenuTest(Base):
    def test_marca_a_secao_atual_nos_dois_menus(self):
        resp = self.client.get(reverse("alunos_lista"))
        # menu do topo (computador) e barra de baixo (celular)
        self.assertContains(resp, 'aria-current="page">Alunos</a>', count=2)
        self.assertNotContains(resp, 'aria-current="page">Planos</a>')

    def test_paginas_de_matricula_contam_como_alunos(self):
        m = self.matricula(self.aluno(), self.plano())
        resp = self.client.get(reverse("matricula_editar", args=[m.pk]))
        self.assertContains(resp, 'aria-current="page">Alunos</a>', count=2)

    def test_painel_no_celular(self):
        self.assertContains(self.client.get("/"), 'aria-current="page">Painel</a>')


class TelefoneTest(Base):
    def test_formata_o_que_o_dono_digitar(self):
        for digitado, esperado in [
            ("11999990000", "(11) 99999-0000"),
            ("+55 (21) 98765 4321", "(21) 98765-4321"),
            ("011 3333-4444", "(11) 3333-4444"),
            ("1234", "1234"),  # não é telefone com DDD: fica como veio
        ]:
            self.assertEqual(formatar(digitado), esperado)

    def test_cadastro_guarda_formatado_e_ficha_mostra(self):
        resp = self.client.post(reverse("aluno_novo"), {"nome": "Bia", "telefone": "+55 21 987654321"}, follow=True)
        self.assertEqual(Aluno.objects.get(nome="Bia").telefone, "(21) 98765-4321")
        self.assertContains(resp, "(21) 98765-4321")

    def test_telefone_sem_ddd_e_recusado(self):
        resp = self.client.post(reverse("aluno_novo"), {"nome": "Bia", "telefone": "98765-4321"})
        self.assertContains(resp, "Digite o telefone com DDD")
        self.assertFalse(Aluno.objects.filter(nome="Bia").exists())

    def test_cadastro_antigo_so_com_digitos_aparece_formatado(self):
        aluno = self.aluno()  # telefone "11999990000"
        self.assertContains(self.client.get(reverse("aluno_detalhe", args=[aluno.pk])), "(11) 99999-0000")
        self.assertContains(self.client.get(reverse("aluno_editar", args=[aluno.pk])), 'value="(11) 99999-0000"')


class FormulariosTest(Base):
    def test_rotulo_sem_dois_pontos_e_opcionais_marcados(self):
        html = self.client.get(reverse("aluno_novo")).content.decode()
        self.assertNotIn(":</label>", html)
        self.assertIn('<label for="id_nome">Nome</label>', html)
        self.assertIn('E-mail <span class="text-gray-500">(opcional)</span>', html)

    def test_ativo_so_aparece_ao_editar(self):
        aluno, plano = self.aluno(), self.plano()
        self.assertNotContains(self.client.get(reverse("aluno_novo")), 'name="ativo"')
        self.assertNotContains(self.client.get(reverse("planos_lista")), 'name="ativo"')
        self.assertContains(self.client.get(reverse("aluno_editar", args=[aluno.pk])), 'name="ativo"')
        self.assertContains(self.client.get(reverse("plano_editar", args=[plano.pk])), 'name="ativo"')
        self.client.post(reverse("aluno_novo"), {"nome": "Bia"})
        self.assertTrue(Aluno.objects.get(nome="Bia").ativo)

    def test_responsavel_recolhido_so_quando_vazio(self):
        aberto = '<details class="group mb-3 rounded-lg border border-gray-200" open>'
        aluno = self.aluno()
        novo = self.client.get(reverse("aluno_novo"))
        self.assertNotContains(novo, aberto)
        for campo in novo.context["form"].fields:  # recolhido, mas nenhum campo some da página
            self.assertContains(novo, f'name="{campo}"')
        Aluno.objects.filter(pk=aluno.pk).update(responsavel_nome="Rita")
        self.assertContains(self.client.get(reverse("aluno_editar", args=[aluno.pk])), aberto)
        # O erro não pode ficar escondido
        com_erro = self.client.post(reverse("aluno_novo"), {"nome": "Bia", "responsavel_telefone": "123"})
        self.assertContains(com_erro, aberto)
        self.assertContains(com_erro, "Digite o telefone com DDD")

    def test_cancelar_volta_para_onde_veio(self):
        aluno = self.aluno()
        novo = self.client.get(reverse("aluno_novo")).content.decode()
        self.assertIn(f'href="{reverse("alunos_lista")}" class="acao-discreta">Cancelar', novo)
        editar = self.client.get(reverse("aluno_editar", args=[aluno.pk])).content.decode()
        self.assertIn(f'href="{reverse("aluno_detalhe", args=[aluno.pk])}" class="acao-discreta">Cancelar', editar)


class CadastroComPlanoTest(Base):
    def test_cadastra_e_matricula_na_mesma_tela(self):
        plano = self.plano()
        dados = {"nome": "Bia", "matricula-plano": plano.pk, "matricula-dia_vencimento": 10}
        resp = self.client.post(reverse("aluno_novo"), dados, follow=True)
        aluno = Aluno.objects.get(nome="Bia")
        self.assertRedirects(resp, reverse("aluno_detalhe", args=[aluno.pk]))
        matricula = aluno.matriculas.get()
        self.assertEqual((matricula.plano, matricula.dia_vencimento, matricula.inicio), (plano, 10, self.hoje))
        self.assertContains(resp, "Cadastro e matrícula de Bia feitos. A primeira cobrança (R$ 150,00, vence")

    def test_plano_sem_dia_nao_cadastra_nada(self):
        plano = self.plano()
        dados = {"nome": "Bia", "matricula-plano": plano.pk, "matricula-dia_vencimento": ""}
        resp = self.client.post(reverse("aluno_novo"), dados)
        self.assertContains(resp, "Escolha o dia do vencimento.")
        self.assertFalse(Aluno.objects.filter(nome="Bia").exists())

    def test_se_a_matricula_falhar_o_aluno_nao_fica_pela_metade(self):
        plano = self.plano()
        dados = {"nome": "Bia", "matricula-plano": plano.pk, "matricula-dia_vencimento": 10}
        criar = mock.patch("apps.alunos.views.Matricula.objects.create", side_effect=DatabaseError("caiu"))
        with criar, self.assertRaises(DatabaseError):
            self.client.post(reverse("aluno_novo"), dados)
        self.assertFalse(Aluno.objects.filter(nome="Bia").exists())

    def test_sem_plano_so_cadastra(self):
        self.plano()
        self.client.post(reverse("aluno_novo"), {"nome": "Bia", "matricula-plano": "", "matricula-dia_vencimento": 10})
        self.assertFalse(Aluno.objects.get(nome="Bia").matriculas.exists())

    def test_secao_do_plano_so_aparece_ao_cadastrar_e_com_plano_ativo(self):
        self.assertNotContains(self.client.get(reverse("aluno_novo")), "matricula-plano")  # ainda sem plano
        plano = self.plano()
        resp = self.client.get(reverse("aluno_novo"))
        self.assertContains(resp, 'name="matricula-plano"')
        self.assertContains(resp, "Escolher depois")
        self.assertNotContains(resp, "Dia do vencimento <span")  # a seção já diz que é opcional
        self.assertNotContains(self.client.get(reverse("aluno_editar", args=[self.aluno().pk])), "matricula-plano")
        plano.ativo = False
        plano.save()
        self.assertNotContains(self.client.get(reverse("aluno_novo")), "matricula-plano")


class ConfirmacaoDoPagamentoTest(Base):
    def setUp(self):
        super().setUp()
        self.c = self.cobranca(self.matricula(self.aluno(), self.plano()), self.hoje + timedelta(days=5))
        self.c.pix_copia_cola = "00020126-codigo-pix"
        self.c.pix_expira_em = timezone.now() + timedelta(days=1)
        self.c.save()
        self.client.logout()
        self.situacao = reverse("pagar_situacao", args=[self.c.token_publico])

    def test_pagina_com_pix_consulta_a_situacao_sozinha(self):
        resp = self.client.get(reverse("pagar", args=[self.c.token_publico]))
        self.assertContains(resp, f'hx-get="{self.situacao}" hx-trigger="every 5s"')
        self.assertContains(resp, "Pague com Pix")
        self.assertContains(resp, '<p class="font-semibold">Studio</p>')  # para quem está pagando
        self.assertNotContains(resp, "Recarregue")

    def test_pendente_nao_troca_nada(self):
        self.assertEqual(self.client.get(self.situacao).status_code, 204)

    def test_paga_mostra_a_confirmacao(self):
        self.c.status = Cobranca.Status.PAGA
        self.c.save()
        self.assertContains(self.client.get(self.situacao), "Pagamento confirmado")

    def test_cancelada_avisa(self):
        self.c.status = Cobranca.Status.CANCELADA
        self.c.save()
        self.assertContains(self.client.get(self.situacao), "Esta cobrança foi cancelada.")

    def test_token_inexistente(self):
        self.assertEqual(self.client.get(reverse("pagar_situacao", args=["nao-existe"])).status_code, 404)


class MarcaTest(Base):
    def test_favicon_e_logo(self):
        self.client.logout()
        self.assertContains(self.client.get(reverse("dashboard")), 'rel="icon" href="/static/img/logo.svg"')
        self.assertContains(self.client.get(reverse("login")), "img/logo.svg")
