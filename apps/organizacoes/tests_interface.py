from datetime import date

from django.contrib.auth.models import User
from django.test import TestCase, override_settings
from django.urls import reverse

from apps.alunos.models import Aluno, Matricula, Plano
from apps.financeiro.tests_mercadopago import conectar

from .models import Membro, Organizacao

COM_MP = dict(MERCADOPAGO_CLIENT_ID="123", MERCADOPAGO_CLIENT_SECRET="segredo")
SEM_MP = dict(MERCADOPAGO_CLIENT_ID="", MERCADOPAGO_CLIENT_SECRET="")
CONVITE = "Receba por Pix automaticamente"


class AvisoMercadoPagoTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("dono", password="senha-forte-123")
        self.org = Organizacao.objects.create(nome="Negócio", slug="negocio")
        Membro.objects.create(organizacao=self.org, usuario=self.user)
        self.client.force_login(self.user)

    def com_aluno_matriculado(self):
        plano = Plano.objects.create(organizacao=self.org, nome="Mensal", valor_centavos=10000)
        aluno = Aluno.objects.create(organizacao=self.org, nome="Ana")
        Matricula.objects.create(
            organizacao=self.org, aluno=aluno, plano=plano, dia_vencimento=10, inicio=date(2026, 1, 1)
        )

    @override_settings(**COM_MP)
    def test_painel_convida_a_conectar(self):
        self.com_aluno_matriculado()
        self.assertContains(self.client.get("/"), CONVITE)

    @override_settings(**COM_MP)
    def test_negocio_novo_ve_o_convite_como_passo_4(self):
        resp = self.client.get("/")
        self.assertContains(resp, "Receba por Pix (opcional)")
        self.assertContains(resp, f'href="{reverse("configuracoes")}"')
        self.assertNotContains(resp, CONVITE)  # sem repetir o convite logo abaixo

    @override_settings(**SEM_MP)
    def test_sem_mercado_pago_no_servidor_nao_ha_passo_4(self):
        self.assertNotContains(self.client.get("/"), "Receba por Pix (opcional)")

    @override_settings(**COM_MP)
    def test_painel_nao_convida_quem_ja_conectou(self):
        self.com_aluno_matriculado()
        conectar(self.org)
        self.assertNotContains(self.client.get("/"), CONVITE)

    @override_settings(**SEM_MP)
    def test_painel_nao_convida_se_o_servidor_nao_tem_mercado_pago(self):
        # O convite levaria a uma tela onde não dá para conectar
        self.assertNotContains(self.client.get("/"), CONVITE)

    @override_settings(**SEM_MP)
    def test_configuracoes_sem_mercado_pago_explica_sem_termos_tecnicos(self):
        resp = self.client.get(reverse("configuracoes"))
        self.assertContains(resp, "O recebimento por Pix ainda não está disponível")
        self.assertNotContains(resp, "MERCADOPAGO_CLIENT_ID")

    @override_settings(**SEM_MP)
    def test_equipe_ve_o_que_configurar(self):
        self.user.is_staff = True
        self.user.save()
        self.assertContains(self.client.get(reverse("configuracoes")), "MERCADOPAGO_CLIENT_ID")


class TemplatesTest(TestCase):
    def test_nenhum_comentario_de_template_em_varias_linhas(self):
        # {# ... #} do Django só vale numa linha; em várias, o texto aparece na página.
        # Para comentários longos, use {% comment %} ... {% endcomment %}.
        from pathlib import Path

        from django.conf import settings

        problemas = []
        for arquivo in sorted(Path(settings.BASE_DIR, "templates").rglob("*.*")):
            for n, linha in enumerate(arquivo.read_text(encoding="utf-8").splitlines(), 1):
                inicio = linha.rfind("{#")
                if inicio != -1 and "#}" not in linha[inicio:]:
                    problemas.append(f"{arquivo.relative_to(settings.BASE_DIR)}:{n}")
        self.assertEqual(problemas, [])

    def test_nenhum_texto_cinza_claro_demais(self):
        # Os cinzas 100 a 400 do Tailwind sobre branco têm contraste abaixo de 4,5:1
        # (WCAG AA): quem enxerga pouco ou usa o celular no sol não consegue ler.
        # Use o cinza 500 ou mais escuro. (Escrito sem formar o nome da classe, senão
        # o Tailwind encontra o nome aqui e gera o CSS dela.)
        import re
        from pathlib import Path

        from django.conf import settings

        problemas = []
        for arquivo in sorted(Path(settings.BASE_DIR, "templates").rglob("*.html")):
            for n, linha in enumerate(arquivo.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\btext-gr[a]y-[1-4]00\b", linha):
                    problemas.append(f"{arquivo.relative_to(settings.BASE_DIR)}:{n}")
        self.assertEqual(problemas, [])

    def test_botoes_e_destaques_usam_a_cor_da_marca(self):
        # A cor principal é a "marca" (assets/tailwind.css). Fundo preto e o azul-claro
        # do céu voltariam a misturar cores; o azul-claro com texto branco nem tem
        # contraste. (Escrito sem formar o nome da classe, pelo mesmo motivo acima.)
        import re
        from pathlib import Path

        from django.conf import settings

        problemas = []
        for arquivo in sorted(Path(settings.BASE_DIR, "templates").rglob("*.html")):
            for n, linha in enumerate(arquivo.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\b(bg|border)-bl[a]ck\b|\b(bg|text|border)-sk[y]-", linha):
                    problemas.append(f"{arquivo.relative_to(settings.BASE_DIR)}:{n}")
        self.assertEqual(problemas, [])


class AcessibilidadeTest(TestCase):
    def setUp(self):
        self.user = User.objects.create_user("dono", password="senha-forte-123")
        self.org = Organizacao.objects.create(nome="Negócio", slug="negocio")
        Membro.objects.create(organizacao=self.org, usuario=self.user)
        self.client.force_login(self.user)

    def test_mensagens_sao_anunciadas_por_leitores_de_tela(self):
        from apps.alunos.models import Plano

        plano = Plano.objects.create(organizacao=self.org, nome="Mensal", valor_centavos=10000)
        resp = self.client.post(
            reverse("plano_editar", args=[plano.pk]), {"nome": "Mensal", "valor": "100", "ativo": "on"}, follow=True
        )
        self.assertContains(resp, 'role="status"')
        self.assertContains(resp, "Plano atualizado.")

    def test_foco_volta_para_a_linha_trocada_pelo_htmx(self):
        # static/js/app.js põe o foco na linha nova depois de "Dar baixa" etc.
        resp = self.client.get(reverse("dashboard"))
        self.assertContains(resp, "js/app.js")
