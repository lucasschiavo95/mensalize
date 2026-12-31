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


def dia_que_vence_ja():
    """Dia de vencimento com uma cobrança, e só uma, dentro da antecedência, seja qual for a data."""
    hoje = timezone.localdate()
    return hoje.day if hoje.day <= 28 else 1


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
                2: "Nome repetido na lista.",
                3: "Telefone sem DDD.",
                4: "E-mail inválido.",
                5: "Sem nome.",
                6: "Nome já cadastrado.",
            },
        )

    def test_telefone_valido_sai_formatado_mesmo_em_linha_recusada(self):
        (ana,) = ler_lista("Ana; 11999990000", nomes_cadastrados=["Ana"])
        self.assertEqual((ana.problema, ana.telefone), ("Nome já cadastrado.", "(11) 99999-0000"))

    def test_cabecalho_reconhecido_pelas_outras_colunas(self):
        for cabecalho in ("Nome completo\tCelular", "Aluno(a); WhatsApp; E-mail", "Estudante, Fone"):
            with self.subTest(cabecalho=cabecalho):
                linhas = ler_lista(cabecalho + "\nAna")
                self.assertEqual([linha.nome for linha in linhas], ["Ana"])

    def test_linha_com_dados_nunca_e_cabecalho(self):
        # Uma coluna com "celular" no texto não faz uma linha de aluno virar título
        linhas = ler_lista("Ana; 11999990000; celular da mãe\nBia; bia@ex.com; e-mail do pai\nCaio")
        self.assertEqual([linha.nome for linha in linhas], ["Ana", "Bia", "Caio"])
        linhas = ler_lista("Bia; bia@ex.com; e-mail do pai\nCaio")
        self.assertEqual([linha.nome for linha in linhas], ["Bia", "Caio"])
        (so_nome,) = ler_lista("Nome completo")
        self.assertEqual(so_nome.nome, "Nome completo")  # sem as outras colunas, não dá para saber
        # cabeçalho só na primeira linha
        self.assertEqual(len(ler_lista("Ana\nNome completo; Telefone")), 2)

    def test_email_longo_demais(self):
        email = "a" * 64 + "@" + ".".join(["b" * 63] * 3) + ".com"  # 260 caracteres, formato válido
        (linha,) = ler_lista(f"Ana; {email}")
        self.assertEqual(linha.problema, "E-mail longo demais.")
        (curto,) = ler_lista("Ana; " + "a" * 64 + "@" + ".".join(["b" * 63] * 2) + ".com")
        self.assertTrue(curto.entra)

    def test_telefone_e_email_colados_no_nome(self):
        """Do jeito que sai do bloco de notas, sem vírgula nem tabulação."""
        for texto, nome, telefone, email in (
            ("Camila Souza (11) 98888-2222", "Camila Souza", "(11) 98888-2222", ""),
            ("Beatriz Lima - 11 98888-1111", "Beatriz Lima", "(11) 98888-1111", ""),
            ("5. Giovana Reis 11988886666", "Giovana Reis", "(11) 98888-6666", ""),
            ("- Ana: +55 11 98888-6666 ana@x.com", "Ana", "(11) 98888-6666", "ana@x.com"),
            ("Helena helena1@x.com", "Helena", "", "helena1@x.com"),
            ("Duda 11 98888-3333, mae@x.com", "Duda", "(11) 98888-3333", "mae@x.com"),
            ("11988883333 Eva", "Eva", "(11) 98888-3333", ""),
        ):
            with self.subTest(texto):
                (linha,) = ler_lista(texto)
                self.assertEqual((linha.nome, linha.telefone, linha.email), (nome, telefone, email))
                self.assertTrue(linha.entra)

    def test_colado_no_nome_tambem_e_conferido(self):
        self.assertEqual(ler_lista("Alice Rocha 11987654321", ["Alice Rocha"])[0].problema, "Nome já cadastrado.")
        self.assertEqual(ler_lista("Isabela Costa 98888-8888")[0].problema, "Telefone sem DDD.")
        self.assertEqual(ler_lista("(11) 98888-2222")[0].problema, "Sem nome.")

    def test_linhas_baguncadas(self):
        """Do jeito que as listas chegam: caderno, planilha com outras colunas, mensagem do WhatsApp."""
        for texto in (
            # rótulo, comentário e segundo telefone
            "Camila Souza, Tel: 11 98888-2222",
            "Camila Souza;cel 11 98888-2222",
            "Camila Souza - WhatsApp: 11 98888-2222",
            "Nome: Camila Souza, Telefone: 11 98888-2222",
            "Camila Souza, (11) 98888-2222 (mãe)",
            "Camila Souza (11) 98888-2222 (mãe)",
            "Camila Souza, mãe Rita 11 98888-2222",
            "Camila Souza, 11988882222 / 11977771111",
            "Camila Souza 11988882222 11977771111",
            "Camila Souza\t(11) 98888-2222 ou (11) 97777-1111",
            "Camila Souza, 9999-0000, 11 98888-2222",
            "Camila Souza, 11/98888-2222",
            # numeração
            "1\tCamila Souza\t11 98888-2222",
            "1001;Camila Souza;11988882222",
            "1 Camila Souza 11 98888-2222",
            # outras colunas: CPF, RG, data, valor, dia do vencimento
            "Camila Souza, 123.456.789-09, 11 98888-2222",
            "Camila Souza, 12345678909, 11 98888-2222",
            "Camila Souza CPF: 123.456.789-09 11 98888-2222",
            "Camila Souza, 12.345.678-9, 11 98888-2222",
            "Camila Souza 12/03/2015 11 98888-2222",
            "Camila Souza, 150,00, 11 98888-2222",
            "Camila Souza, R$ 1.150,00, 11 98888-2222",
            "Camila Souza, 10, 11 98888-2222",
            '"Camila Souza","11 98888-2222"',
            # WhatsApp: cabeçalho da mensagem, negrito, emoji e caracteres invisíveis
            "[20/12/2026 10:31] Marina: Camila Souza 11 98888-2222",
            "[10:31, 20/12/2026] Marina: Camila Souza 11 98888-2222",
            "20/12/2026 10:31 - Marina: Camila Souza, 11 98888-2222",
            "✅ *Camila Souza* 📱 11 98888-2222",
            "Camila Souza \u202a+55 11 98888\u20112222\u202c",
            "Camila\u2060 Sou\u200bza 11 98888-\u20682222",
            "\u200eCamila Souza,\u00a011\u00a098888\u00a02222",
        ):
            with self.subTest(texto):
                (linha,) = ler_lista(texto)
                self.assertEqual((linha.nome, linha.telefone, linha.problema), ("Camila Souza", "(11) 98888-2222", ""))

    def dados(self, texto):
        return [(li.nome, li.telefone, li.email, li.problema) for li in ler_lista(texto)]

    def test_ponto_do_jr_fica(self):
        for texto, nome in (
            ("D'Ávila Jr. 11 98888-2222", "D'Ávila Jr."),
            ("Ana S. - 11 98888-2222", "Ana S."),
            ("Ana. 11 98888-2222", "Ana"),
            ("Leandro. Tel: 11 98888-2222", "Leandro"),
        ):
            with self.subTest(texto):
                self.assertEqual(self.dados(texto), [(nome, "(11) 98888-2222", "", "")])

    def test_telefone_na_linha_de_baixo(self):
        ana, bia = ("Ana", "(11) 98888-2222", "", ""), ("Bia", "(11) 97777-1111", "", "")
        for texto in (
            "Ana\n11 98888-2222\nBia\n11 97777-1111",
            "Ana\nTel: 11 98888-2222\n\nBia\nmãe: 11 97777-1111",
            "1. Ana\n- (11) 98888-2222\n2. Bia\n- (11) 97777-1111",
            "Nome\nAna\n11 98888-2222\nBia 11 97777-1111",
        ):
            with self.subTest(texto):
                self.assertEqual(self.dados(texto), [ana, bia])
        self.assertEqual(
            self.dados("Ana\nBia\nbia@x.com\n11 97777-1111\nCaio\n9 8888-2222"),
            [
                ("Ana", "", "", ""),
                ("Bia", "(11) 97777-1111", "bia@x.com", ""),
                ("Caio", "9 8888-2222", "", "Telefone sem DDD."),
            ],
        )

    def test_segundo_telefone_na_linha_de_baixo_aparece_sem_nome(self):
        self.assertEqual(
            self.dados("Ana\n11 98888-2222\n11 96666-3333\nana@x.com\nBia\n11 97777-1111"),
            [
                ("Ana", "(11) 98888-2222", "ana@x.com", ""),
                ("", "(11) 96666-3333", "", "Sem nome."),
                ("Bia", "(11) 97777-1111", "", ""),
            ],
        )

    def test_na_duvida_de_quem_e_o_telefone_nao_junta(self):
        """Com o telefone antes do nome, juntar com o de cima cobraria a pessoa errada."""
        for texto in (
            "11 98888-2222\nAna\n11 97777-1111\nBia",
            "Eva 11 95555-1111\n11 98888-2222\nAna\n11 97777-1111\nBia",
            "Ana;\n;11 98888-2222",  # planilha com o nome faltando
        ):
            with self.subTest(texto):
                linhas = {li.nome: li.telefone for li in ler_lista(texto) if li.entra}
                self.assertEqual(linhas["Ana"], "")
                self.assertEqual(linhas.get("Bia", ""), "")

    def test_cpf_nunca_vira_telefone(self):
        for texto in ("Ana, 123.456.789-09", "Ana CPF 123.456.789-09", "Ana, 12.345.678/0001-95"):
            with self.subTest(texto):
                self.assertEqual([(li.nome, li.telefone) for li in ler_lista(texto)], [("Ana", "")])
        # Só os números: pode ser as duas coisas, então pergunta em vez de escolher
        for texto in ("Ana, 12345678909", "Ana, 11915345618"):
            with self.subTest(texto):
                self.assertIn("Pode ser um CPF", ler_lista(texto)[0].problema)
                self.assertEqual(ler_lista(texto)[0].telefone, texto[5:])  # como veio, sem cara de telefone
        self.assertTrue(ler_lista("Ana, (11) 91534-5618")[0].entra)

    def test_numero_que_nao_e_telefone_aparece_como_problema(self):
        for texto, problema in (
            ("Ana, +1 305 555 1234", "Confira o telefone."),
            ("Ana, 11 98888-22222", "Confira o telefone."),
            ("Ana, 9 8888-2222", "Telefone sem DDD."),
            ("Ana, 123", "Telefone sem DDD."),
        ):
            with self.subTest(texto):
                self.assertEqual(ler_lista(texto)[0].problema, problema)

    def test_email_com_enfeite(self):
        for texto in ("Ana, <ana@x.com>", "Ana, e-mail: ana@x.com.", "Ana, ana@x.com / pai@x.com", "Ana <ana@x.com>"):
            with self.subTest(texto):
                (linha,) = ler_lista(texto)
                self.assertEqual((linha.nome, linha.email, linha.problema), ("Ana", "ana@x.com", ""))
        self.assertEqual(ler_lista("Ana @ana")[0].nome, "Ana @ana")

    def test_primeira_linha_sem_telefone_nao_e_cabecalho(self):
        self.assertEqual([li.nome for li in ler_lista("Ana; sem telefone\nBia")], ["Ana", "Bia"])

    def test_linha_enorme_nao_derruba_a_importacao(self):
        for texto in ("a" * 200_000, "(" * 200_000, "1 " * 100_000, '"' + "a," * 100_000):
            ler_lista(texto)

    def test_nome_com_numero_ou_sinal_fica_como_esta(self):
        for nome in ("Ana 2", "João Paulo II", "Ana-Clara", "Turma 2015 Bia", "Bia (irmã da Ana)", "D'Ávila Jr."):
            self.assertEqual(ler_lista(nome)[0].nome, nome)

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
        self.assertContains(resp, "Nome repetido na lista.")
        self.assertContains(resp, "Linha 1 · (11) 99999-0000")
        self.assertContains(resp, "Importar 1 aluno</button>")
        self.assertFalse(Aluno.objects.exists())

    def test_previa_mostra_primeiro_o_que_fica_de_fora(self):
        lista = "\n".join(f"Aluno {i}" for i in range(30)) + "\nAluno 3"
        html = self.previa(lista).content.decode()
        html = html[html.index('id="previa"') :]  # a lista colada também aparece no campo, acima
        self.assertIn("Ficam de fora (1)", html)
        self.assertIn("Entram (30)", html)
        self.assertLess(html.index("Nome repetido na lista."), html.index("Aluno 0<"))
        self.assertLess(html.index("Ficam de fora (1)"), html.index("Entram (30)"))

    def test_previa_sem_problema_nao_mostra_grupo_vazio(self):
        resp = self.previa("Ana")
        self.assertNotContains(resp, "Ficam de fora")
        self.assertContains(resp, "Entram (1)")

    def test_segundo_envio_da_mesma_lista_nao_importa_de_novo(self):
        conferido = self.previa("Ana\nBia").context["conferido"]
        dados = {"lista": "Ana\nBia", "acao": "importar", "conferido": conferido}
        self.client.post(self.url, dados)
        # Simula o clique duplo: o segundo envio chega com a mesma conferência
        Aluno.objects.all().update(nome="Outro nome")  # nem a checagem de "já cadastrado" salva aqui
        resp = self.client.post(self.url, dados, follow=True)
        self.assertRedirects(resp, reverse("alunos_lista"))
        self.assertContains(resp, "Esta lista já foi importada.")
        self.assertEqual(Aluno.objects.count(), 2)

    def test_trava_e_por_negocio(self):
        outra = Organizacao.objects.create(nome="Outra", slug="outra")
        outro_user = User.objects.create_user("outra", password="senha-forte-123")
        Membro.objects.create(organizacao=outra, usuario=outro_user)
        self.importar("Ana")
        self.client.force_login(outro_user)
        self.importar("Ana")
        self.assertEqual(Aluno.objects.filter(organizacao=outra).count(), 1)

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

    def test_matricula_todos_no_plano_e_gera_as_cobrancas_no_prazo(self):
        dia = dia_que_vence_ja()
        plano = Plano.objects.create(organizacao=self.org, nome="Mensal", valor_centavos=15000)
        resp = self.importar("Ana\nBia", **{"matricula-plano": plano.pk, "matricula-dia_vencimento": dia})
        self.assertContains(resp, f"2 alunos importados. Matrícula em Mensal, vencimento dia {dia}")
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


class DesfazerImportacaoTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("dona", password="senha-forte-123")
        self.org = Organizacao.objects.create(nome="Studio", slug="studio")
        Membro.objects.create(organizacao=self.org, usuario=self.user)
        self.plano = Plano.objects.create(organizacao=self.org, nome="Mensal", valor_centavos=15000)
        self.client.force_login(self.user)
        self.url = reverse("alunos_importar")
        self.antigo = Aluno.objects.create(organizacao=self.org, nome="Antiga")

    def importar(self, lista="Ana\nBia", **extra):
        dados = {
            "lista": lista,
            "matricula-plano": self.plano.pk,
            "matricula-dia_vencimento": dia_que_vence_ja(),
            **extra,
        }
        conferido = self.client.post(self.url, {**dados, "acao": "previa"}).context["conferido"]
        return self.client.post(self.url, {**dados, "acao": "importar", "conferido": conferido}, follow=True)

    def desfazer(self):
        return self.client.post(reverse("alunos_importar_desfazer"), follow=True)

    def test_desfaz_alunos_matriculas_e_cobrancas_da_importacao(self):
        resp = self.importar()
        self.assertContains(resp, "Você acabou de importar 2 alunos.")
        self.assertContains(resp, "Desfazer importação")
        self.assertEqual(Cobranca.objects.count(), 2)
        resp = self.desfazer()
        self.assertRedirects(resp, self.url)
        self.assertContains(resp, "Importação desfeita: 2 alunos removidos.")
        self.assertEqual(list(Aluno.objects.all()), [self.antigo])  # quem já estava fica
        self.assertFalse(Cobranca.objects.exists())
        self.assertNotContains(self.client.get(reverse("alunos_lista")), "Desfazer importação")

    def test_depois_de_desfazer_da_para_importar_a_mesma_lista(self):
        self.importar()
        self.desfazer()
        self.importar()
        self.assertEqual(Aluno.objects.count(), 3)

    def test_nao_desfaz_com_cobranca_paga(self):
        self.importar()
        Cobranca.objects.filter(matricula__aluno__nome="Bia").update(status=Cobranca.Status.PAGA)
        resp = self.desfazer()
        self.assertContains(resp, "Não dá mais para desfazer a importação")
        self.assertEqual(Aluno.objects.count(), 3)
        self.assertNotContains(resp, "Você acabou de importar")

    def test_nao_desfaz_com_pix_gerado(self):
        for campo in ("gateway_id", "pix_copia_cola"):
            with self.subTest(campo=campo):
                self.importar(lista=f"Ana {campo}\nBia {campo}")
                Cobranca.objects.filter(matricula__aluno__nome=f"Ana {campo}").update(**{campo: "123"})
                self.assertContains(self.desfazer(), "Não dá mais para desfazer a importação")
                self.assertTrue(Aluno.objects.filter(nome=f"Ana {campo}").exists())

    def test_so_a_ultima_importacao_e_so_por_24_horas(self):
        self.importar("Ana")
        self.importar("Bia")
        self.desfazer()
        self.assertEqual(sorted(Aluno.objects.values_list("nome", flat=True)), ["Ana", "Antiga"])
        self.importar("Caio")
        sessao = self.client.session
        dados = sessao["ultima_importacao"]
        dados["quando"] = (timezone.now() - timedelta(hours=25)).isoformat()
        sessao["ultima_importacao"] = dados
        sessao.save()
        self.assertNotContains(self.client.get(reverse("alunos_lista")), "Desfazer importação")
        self.assertContains(self.desfazer(), "Não há importação para desfazer.")
        self.assertTrue(Aluno.objects.filter(nome="Caio").exists())

    def test_nao_apaga_alunos_de_outro_negocio(self):
        self.importar("Ana")
        outra = Organizacao.objects.create(nome="Outra", slug="outra")
        outro_user = User.objects.create_user("outra", password="senha-forte-123")
        Membro.objects.create(organizacao=outra, usuario=outro_user)
        alheio = Aluno.objects.create(organizacao=outra, nome="Alheio")
        sessao = self.client.session
        dados = sessao["ultima_importacao"]
        dados["ids"].append(alheio.pk)
        sessao["ultima_importacao"] = dados
        sessao.save()
        self.desfazer()
        self.assertTrue(Aluno.objects.filter(pk=alheio.pk).exists())

    def test_importacao_guardada_de_outro_negocio_nao_vale(self):
        self.importar("Ana")
        sessao = self.client.session
        dados = sessao["ultima_importacao"]
        dados["org"] = self.org.pk + 1
        sessao["ultima_importacao"] = dados
        sessao.save()
        self.assertNotContains(self.client.get(reverse("alunos_lista")), "Desfazer importação")
        self.assertContains(self.desfazer(), "Não há importação para desfazer.")
        self.assertTrue(Aluno.objects.filter(nome="Ana").exists())

    def test_desfazer_so_por_post(self):
        self.importar("Ana")
        self.assertEqual(self.client.get(reverse("alunos_importar_desfazer")).status_code, 405)
        self.assertTrue(Aluno.objects.filter(nome="Ana").exists())

    def test_confirmacao_antes_de_apagar(self):
        resp = self.importar("Ana")
        self.assertContains(resp, 'data-confirmar="Apagar o aluno desta importação, com matrículas e cobranças?"')
