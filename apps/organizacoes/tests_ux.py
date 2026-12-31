"""Uso no dia a dia: primeiro acesso, retorno das ações e o que cada tela mostra."""

import re
from datetime import date, datetime, timedelta
from unittest import mock
from urllib.parse import unquote

from django.contrib.auth.models import User
from django.db import DatabaseError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from apps.alunos.models import Aluno, Matricula, Plano
from apps.alunos.telefone import formatar
from apps.financeiro import services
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

    def test_cobranca_no_prazo_aparece_na_hora(self):
        aluno, plano = self.aluno(), self.plano()
        resp = self.matricular(aluno, plano, self.hoje.day if self.hoje.day <= 28 else 1)  # vence já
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
        self.plano()
        resp = self.client.post(reverse("aluno_novo"), {"nome": "Bia", "telefone": "", "ativo": "on"}, follow=True)
        self.assertContains(resp, "Cadastro de Bia feito. Agora escolha o plano em Nova matrícula.")

    def test_formulario_de_matricula_recolhido_quando_ja_tem_matricula(self):
        aluno, plano = self.aluno(), self.plano()
        url = reverse("aluno_detalhe", args=[aluno.pk])
        self.assertContains(
            self.client.get(url), '<details class="bg-superficie rounded-xl shadow-cartao self-start group" open>'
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
        self.assertContains(resp, "Atrasado</span>")
        self.assertContains(resp, "R$ 150,00</span>")
        self.assertContains(resp, "Em dia")
        self.assertContains(resp, "Matricular")  # Caio, sem matrícula
        self.assertContains(resp, "Inativo")
        self.assertContains(resp, "Futebol 2x", count=2)

    def test_lista_vazia_convida_a_cadastrar(self):
        self.assertContains(self.client.get(reverse("alunos_lista")), "Cadastre o primeiro")


class MenuTest(Base):
    def _marcadas(self, url):
        """Seções marcadas como atuais: menu do topo (computador) e barra de baixo (celular)."""
        html = self.client.get(url).content.decode()
        links = re.findall(r'<a [^>]*aria-current="page"[^>]*>(.*?)</a>', html, re.S)
        return [re.sub(r"<[^>]+>|\s", "", link) for link in links]

    def test_marca_a_secao_atual_nos_dois_menus(self):
        self.assertEqual(self._marcadas(reverse("alunos_lista")), ["Alunos", "Alunos"])
        self.assertEqual(self._marcadas("/"), ["Painel", "Painel"])

    def test_paginas_de_matricula_contam_como_alunos(self):
        m = self.matricula(self.aluno(), self.plano())
        self.assertEqual(self._marcadas(reverse("matricula_editar", args=[m.pk])), ["Alunos", "Alunos"])


class TituloTest(Base):
    def test_cada_tela_tem_o_seu(self):
        """A aba do navegador e o leitor de tela precisam dizer que página é."""
        m = self.matricula(self.aluno(), self.plano())
        urls = ["/", "/ajuda/", "/termos/", "/privacidade/"] + [
            reverse(nome)
            for nome in [
                "alunos_lista",
                "aluno_novo",
                "alunos_importar",
                "planos_lista",
                "cobrancas_lista",
                "configuracoes",
                "conta_encerrar",
                "password_change",
            ]
        ]
        urls += [reverse(nome, args=[m.aluno_id]) for nome in ("aluno_detalhe", "aluno_editar", "aluno_excluir")]
        urls += [reverse("matricula_editar", args=[m.pk]), reverse("plano_editar", args=[m.plano_id])]
        titulos = [self._titulo(u) for u in urls]
        self.client.logout()
        titulos += [self._titulo(reverse(nome)) for nome in ("login", "cadastro", "password_reset")]
        self.assertEqual(len(set(titulos)), len(titulos), titulos)
        self.assertNotIn("Mensalize", titulos)

    def _titulo(self, url):
        return re.search(r"<title>(.*?)</title>", self.client.get(url).content.decode())[1]


class SemCobrancaTest(Base):
    """Quem acabou de matricular vê a lista vazia: ela diz quando a cobrança aparece."""

    def setUp(self):
        super().setUp()
        agora = datetime(2026, 12, 30, 12, tzinfo=timezone.get_current_timezone())
        p = mock.patch("django.utils.timezone.now", return_value=agora)
        p.start()
        self.addCleanup(p.stop)
        self.client.force_login(self.user)

    def test_diz_quando_a_proxima_aparece(self):
        plano = self.plano()
        self.matricula(self.aluno("Bia"), plano, dia=28)
        self.matricula(self.aluno("Ana"), plano, dia=20)
        for url in ("/cobrancas/", "/cobrancas/?status=pendente", "/"):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertContains(resp, "A próxima aparece aqui em <strong>13/01</strong>: Ana, R$ 150,00")
                self.assertContains(resp, "vencimento em 20/01")

    def test_bate_com_o_dia_em_que_a_rotina_cria(self):
        self.matricula(self.aluno(), self.plano(), dia=20)
        sai_em = services.proxima_a_sair(self.org)["sai_em"]
        self.assertEqual(services.gerar_cobrancas(sai_em - timedelta(days=1)), 0)
        self.assertEqual(services.gerar_cobrancas(sai_em), 1)
        # com janeiro gerada, a próxima é a de fevereiro
        self.assertEqual(services.proxima_a_sair(self.org)["vencimento"], date(2027, 2, 20))

    def test_quem_nao_gera_cobranca_nao_conta(self):
        plano = self.plano()
        for campos in ({"status": Matricula.Status.PAUSADA}, {"fim": date(2027, 1, 5)}):
            m = self.matricula(self.aluno(), plano, dia=20)
            Matricula.objects.filter(pk=m.pk).update(**campos)
        self.matricula(self.aluno(ativo=False), plano, dia=20)
        outra = Organizacao.objects.create(nome="Outra", slug="outra")
        Matricula.objects.create(
            organizacao=outra, aluno=self.aluno(), plano=plano, dia_vencimento=20, inicio=date(2026, 1, 1)
        )
        self.assertIsNone(services.proxima_a_sair(self.org))
        self.assertContains(self.client.get("/cobrancas/"), "para cada aluno matriculado num plano")

    def test_filtro_vazio_diz_qual(self):
        self.matricula(self.aluno(), self.plano(), dia=20)
        for status, texto in (("vencidas", "vencida"), ("paga", "paga ainda"), ("cancelada", "cancelada")):
            self.assertContains(self.client.get(f"/cobrancas/?status={status}"), f"Nenhuma cobrança {texto}.")


@override_settings(CONTATO_EMAIL="contato@exemplo.com")
class AjudaTest(Base):
    def test_abre_com_e_sem_login_e_tem_contato(self):
        for _ in range(2):
            resp = self.client.get("/ajuda/")
            self.assertContains(resp, 'href="mailto:contato@exemplo.com')
            self.assertContains(resp, "7 dias antes do vencimento")
            self.client.logout()

    def test_link_no_rodape_menos_para_quem_paga(self):
        c = self.cobranca(self.matricula(self.aluno(), self.plano()), self.hoje)
        self.assertContains(self.client.get("/alunos/"), 'href="/ajuda/"')
        self.assertNotContains(self.client.get(reverse("pagar", args=[c.token_publico])), 'href="/ajuda/"')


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


class TemaTest(Base):
    def test_botao_e_script_em_toda_pagina(self):
        """O script vem antes do CSS e sem defer: a página não pisca na cor errada."""
        c = self.cobranca(self.matricula(self.aluno(), self.plano()), self.hoje)
        pagar = reverse("pagar", args=[c.token_publico])
        for url in ("/", "/ajuda/", pagar):
            self._conferir(url)
        self.client.logout()
        for url in ("/", "/entrar/", "/cadastro/", "/termos/", pagar):
            self._conferir(url)

    def _conferir(self, url):
        with self.subTest(url=url):
            html = self.client.get(url).content.decode()
            self.assertEqual(html.count("data-tema-alternar"), 1)
            self.assertRegex(html, r'<script src="[^"]*js/tema[^"]*\.js"></script>')
            self.assertLess(html.index("js/tema"), html.index("css/app"))

    def test_pagina_de_erro_tambem(self):
        self.assertContains(self.client.get("/nao-existe/"), "js/tema", status_code=404)

    def test_opcoes_em_configuracoes(self):
        resp = self.client.get("/configuracoes/")
        for valor in ("", "claro", "escuro"):
            self.assertContains(resp, f'name="tema" value="{valor}"')


class BuscaCobrancasTest(Base):
    def setUp(self):
        super().setUp()
        plano = self.plano()
        self.jose = self.cobranca(self.matricula(self.aluno("José Lima"), plano), self.hoje - timedelta(days=40))
        self.ana = self.cobranca(self.matricula(self.aluno("Ana Reis"), plano), self.hoje + timedelta(days=3))

    def test_por_nome_sem_acento(self):
        resp = self.client.get("/cobrancas/?q=jose")
        self.assertContains(resp, "José Lima")
        self.assertNotContains(resp, "Ana Reis")

    def test_filtro_mantem_a_busca_e_a_busca_mantem_o_filtro(self):
        resp = self.client.get("/cobrancas/?q=ana&status=pendente&pagina=1")
        self.assertContains(resp, 'href="?q=ana&amp;status=vencidas"')
        self.assertContains(resp, 'href="?q=ana"')
        self.assertContains(resp, 'id="status-atual" value="pendente"')
        self.assertContains(self.client.get("/cobrancas/?q=ana&status=vencidas"), "Nenhuma cobrança com “ana”")

    def test_vencidas_mostra_quantas(self):
        self.assertRegex(self.client.get("/cobrancas/").content.decode(), r"Vencidas<span[^>]*>1</span>")
        self.assertNotRegex(self.client.get("/cobrancas/?q=ana").content.decode(), r"Vencidas<span")

    def test_conta_nova_nao_mostra_busca_nem_filtros(self):
        type(self.jose).objects.all().delete()
        self.assertNotContains(self.client.get("/cobrancas/"), 'type="search"')
        self.assertNotContains(self.client.get("/cobrancas/"), "Filtrar por situação")
        self.assertContains(self.client.get("/cobrancas/?status=paga"), "Filtrar por situação")
        self.assertContains(self.client.get("/alunos/"), 'type="search"')
        Matricula.objects.all().delete()
        self.org.aluno_set.all().delete()
        self.assertNotContains(self.client.get("/alunos/"), 'type="search"')
        self.assertContains(self.client.get("/alunos/?q=x"), 'type="search"')

    def test_htmx_recebe_so_a_lista(self):
        resp = self.client.get("/cobrancas/?q=ana", headers={"HX-Request": "true"})
        self.assertNotContains(resp, "<html")
        self.assertContains(resp, "Ana Reis")
        self.assertIn("HX-Request", resp["Vary"])

    def test_nao_acha_de_outro_negocio(self):
        outra = Organizacao.objects.create(nome="Outra", slug="outra")
        type(self.jose).objects.filter(pk=self.jose.pk).update(organizacao=outra)
        self.assertNotContains(self.client.get("/cobrancas/?q=jose"), "José Lima")
