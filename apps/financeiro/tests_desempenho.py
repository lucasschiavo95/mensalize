"""As telas fazem o mesmo número de consultas ao banco com poucos ou muitos alunos.

Se um destes testes falhar, alguma tela passou a consultar o banco uma vez por
linha (o problema "N+1"): rápido com 5 alunos, lento com 500. Normalmente se
resolve com select_related/prefetch_related na consulta da view.
"""

from datetime import date

from django.contrib.auth.models import User
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from apps.alunos.models import Aluno, Matricula, Plano
from apps.organizacoes.models import Membro, Organizacao

from .models import Cobranca, Notificacao

MESES = [date(2026, 10, 1), date(2026, 11, 1), date(2026, 12, 1)]


def negocio(n_alunos, n_meses=3, sufixo=""):
    """Negócio com n alunos, cada um com cobranças pagas, pendentes e lembretes enviados."""
    org = Organizacao.objects.create(nome=f"Negócio {sufixo}", slug=f"negocio-{sufixo}", lembretes_email=True)
    dono = User.objects.create_user(f"dono-{sufixo}", password="senha-forte-123", email="dono@example.com")
    Membro.objects.create(organizacao=org, usuario=dono)
    planos = [Plano.objects.create(organizacao=org, nome=f"Plano {i}", valor_centavos=10000 + i) for i in range(3)]
    for i in range(n_alunos):
        aluno = Aluno.objects.create(
            organizacao=org, nome=f"Aluno {i:03d}", telefone="11999990000", email=f"a{i}@example.com"
        )
        matricula = Matricula.objects.create(
            organizacao=org,
            aluno=aluno,
            plano=planos[i % 3],
            dia_vencimento=10,
            inicio=date(2024, 1, 1),
            cobrar_a_partir_de=date(2024, 1, 1),
        )
        for k in range(n_meses):
            competencia = date(2024 + k // 12, k % 12 + 1, 1) if n_meses > 3 else MESES[k]
            paga = k % 3 == 0
            cobranca = Cobranca.objects.create(
                organizacao=org,
                matricula=matricula,
                competencia=competencia,
                valor_centavos=10000,
                vencimento=competencia.replace(day=10),
                status=Cobranca.Status.PAGA if paga else Cobranca.Status.PENDENTE,
                pago_em=timezone.now() if paga else None,
                baixa_manual=paga,
                forma_pagamento="dinheiro" if paga else "",
            )
            if not paga:
                Notificacao.objects.create(organizacao=org, cobranca=cobranca, tipo="atraso", enviado_em=timezone.now())
    return org, dono


class ConsultasNaoCrescemTest(TestCase):
    def consultas(self, cliente, url):
        with CaptureQueriesContext(connection) as ctx:
            resp = cliente.get(url)
        self.assertEqual(resp.status_code, 200, url)
        return len(ctx.captured_queries)

    def medir(self, n_alunos, sufixo):
        org, dono = negocio(n_alunos, sufixo=sufixo)
        self.client.force_login(dono)
        primeiro = Aluno.objects.filter(organizacao=org).order_by("pk").first()
        pendente = Cobranca.objects.filter(organizacao=org, status=Cobranca.Status.PENDENTE).first()
        urls = {
            "painel": "/",
            "alunos": "/alunos/",
            "planos": "/planos/",
            "cobranças": "/cobrancas/",
            "vencidas": "/cobrancas/?status=vencidas",
            "pagas": "/cobrancas/?status=paga",
            "aluno": f"/alunos/{primeiro.pk}/",
            "configurações": "/configuracoes/",
            "pagar": f"/pagar/{pendente.token_publico}/",
        }
        return {nome: self.consultas(self.client, url) for nome, url in urls.items()}

    def test_telas_com_poucos_e_muitos_alunos(self):
        poucos = self.medir(2, "poucos")
        muitos = self.medir(25, "muitos")
        self.assertEqual(poucos, muitos)

    def test_pagina_do_aluno_com_historico_longo(self):
        contagens = []
        for n_meses in (3, 30):
            org, dono = negocio(1, n_meses=n_meses, sufixo=f"hist-{n_meses}")
            self.client.force_login(dono)
            aluno = Aluno.objects.get(organizacao=org)
            contagens.append(self.consultas(self.client, f"/alunos/{aluno.pk}/"))
        self.assertEqual(contagens[0], contagens[1])

    def test_pagina_do_aluno_com_varias_matriculas(self):
        contagens = []
        for n_matriculas in (1, 6):
            org, dono = negocio(1, sufixo=f"mat-{n_matriculas}")
            self.client.force_login(dono)
            aluno = Aluno.objects.get(organizacao=org)
            for i in range(n_matriculas - 1):
                plano = Plano.objects.create(organizacao=org, nome=f"Extra {i}", valor_centavos=5000)
                Matricula.objects.create(
                    organizacao=org, aluno=aluno, plano=plano, dia_vencimento=5, inicio=date(2026, 1, 1)
                )
            contagens.append(self.consultas(self.client, f"/alunos/{aluno.pk}/"))
        self.assertEqual(contagens[0], contagens[1])

    def test_planos_com_poucos_e_muitos_planos(self):
        contagens = []
        for n_planos in (1, 8):
            org, dono = negocio(2, sufixo=f"planos-{n_planos}")
            self.client.force_login(dono)
            for i in range(n_planos):
                Plano.objects.create(organizacao=org, nome=f"Extra {i}", valor_centavos=5000)
            contagens.append(self.consultas(self.client, "/planos/"))
        self.assertEqual(contagens[0], contagens[1])
        # A contagem vem da própria consulta (annotate), não de uma consulta por plano.
        resp = self.client.get("/planos/")
        self.assertContains(resp, "1 matrícula ativa", count=2)
        self.assertContains(resp, "0 matrículas ativas", count=9)
