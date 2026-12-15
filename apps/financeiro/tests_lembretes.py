from datetime import date, datetime, timedelta
from smtplib import SMTPException
from unittest.mock import patch

from django.conf import settings
from django.core import mail
from django.core.management import call_command
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .lembretes import MAX_TENTATIVAS, enviar_lembretes, tipo_do_dia
from .models import Cobranca, Notificacao
from .services import gerar_cobrancas
from .tests import criar_org
from .tests_mercadopago import conectar

VENCIMENTO = date(2026, 12, 10)  # cobrança de dezembro criada por criar_org


def em(dia, hora=10):
    return datetime(dia.year, dia.month, dia.day, hora, tzinfo=timezone.get_current_timezone())


def dia(delta):
    return VENCIMENTO + timedelta(days=delta)


@override_settings(
    URL_PUBLICA="https://m.exemplo.com",
    LEMBRETES_HORA_INICIO=8,
    LEMBRETES_HORA_FIM=20,
    DEFAULT_FROM_EMAIL="Mensalize <nao-responda@m.exemplo.com>",
)
class LembretesTest(TestCase):
    def setUp(self):
        self.org, self.user, self.m = criar_org("Escolinha")
        self.org.lembretes_email = True
        self.org.save()
        self.user.email = "dono@escolinha.com"
        self.user.save()
        aluno = self.m.aluno
        aluno.responsavel_nome = "Carla"
        aluno.responsavel_email = "carla@exemplo.com"
        aluno.save()
        gerar_cobrancas(date(2026, 12, 5))
        self.c = Cobranca.objects.get()

    def test_janelas(self):
        esperado = {
            -4: None,
            -3: "antes",
            -1: "antes",
            0: "no_dia",
            1: None,
            2: None,
            3: "atraso",
            10: "atraso",
            11: None,
        }
        for delta, tipo in esperado.items():
            self.assertEqual(tipo_do_dia(VENCIMENTO, dia(delta)), tipo, delta)

    def test_conteudo_do_lembrete_antes(self):
        self.assertEqual(enviar_lembretes(em(dia(-3))), 1)
        email = mail.outbox[0]
        self.assertEqual(email.subject, "Mensalidade de Aluno Escolinha vence em 3 dias")
        self.assertEqual(email.to, ["carla@exemplo.com"])
        self.assertEqual(email.reply_to, ["dono@escolinha.com"])
        self.assertEqual(email.from_email, "Escolinha via Mensalize <nao-responda@m.exemplo.com>")
        self.assertIn("Olá, Carla!", email.body)
        self.assertIn("R$ 140,00", email.body)
        self.assertIn("Vencimento: 10/12/2026", email.body)
        # sem Mercado Pago conectado: não manda para a página do Pix
        self.assertNotIn("/pagar/", email.body)
        self.assertIn("responder este e-mail", email.body)

    def test_com_pix_manda_o_link(self):
        conectar(self.org)
        enviar_lembretes(em(dia(0)))
        self.assertEqual(mail.outbox[0].subject, "Mensalidade de Aluno Escolinha vence hoje")
        self.assertIn(f"https://m.exemplo.com/pagar/{self.c.token_publico}/", mail.outbox[0].body)

    def test_vespera_diz_amanha(self):
        enviar_lembretes(em(dia(-1)))
        self.assertEqual(mail.outbox[0].subject, "Mensalidade de Aluno Escolinha vence amanhã")

    def test_sequencia_completa_manda_tres(self):
        for delta in range(-5, 15):
            for hora in (9, 14):
                enviar_lembretes(em(dia(delta), hora))
        self.assertEqual(
            [e.subject.split(" ", 4)[-1] for e in mail.outbox], ["vence em 3 dias", "vence hoje", "em atraso"]
        )
        self.assertEqual(Notificacao.objects.filter(enviado_em__isnull=False).count(), 3)

    def test_tarefa_parada_ainda_manda_o_atraso(self):
        enviar_lembretes(em(dia(6)))
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("venceu em 10/12", mail.outbox[0].body)

    def test_fora_do_horario(self):
        self.assertEqual(enviar_lembretes(em(dia(-3), 7)), 0)
        self.assertEqual(enviar_lembretes(em(dia(-3), 20)), 0)
        self.assertEqual(enviar_lembretes(em(dia(-3), 8)), 1)

    def test_paga_ou_cancelada_nao_recebe(self):
        for status in (Cobranca.Status.PAGA, Cobranca.Status.CANCELADA):
            Cobranca.objects.filter(pk=self.c.pk).update(status=status)
            self.assertEqual(enviar_lembretes(em(dia(3))), 0)

    def test_negocio_que_nao_ligou_nao_envia(self):
        self.org.lembretes_email = False
        self.org.save()
        outra, _, m_b = criar_org("Outra")
        outra.lembretes_email = True
        outra.save()
        m_b.aluno.email = "b@exemplo.com"
        m_b.aluno.save()
        gerar_cobrancas(date(2026, 12, 5))
        self.assertEqual(Cobranca.objects.count(), 2)
        enviar_lembretes(em(dia(0)))
        self.assertEqual([e.to for e in mail.outbox], [["b@exemplo.com"]])

    def test_aluno_sem_email(self):
        self.m.aluno.responsavel_email = ""
        self.m.aluno.save()
        self.assertEqual(enviar_lembretes(em(dia(0))), 0)
        self.assertFalse(Notificacao.objects.exists())

    def test_falha_tenta_de_novo_e_desiste(self):
        with patch("django.core.mail.EmailMessage.send", side_effect=SMTPException("fora do ar")):
            for _ in range(MAX_TENTATIVAS + 2):
                self.assertEqual(enviar_lembretes(em(dia(0))), 0)
        n = Notificacao.objects.get()
        self.assertEqual(n.tentativas, MAX_TENTATIVAS)
        self.assertIsNone(n.enviado_em)
        self.assertIn("fora do ar", n.erro)
        self.assertEqual(enviar_lembretes(em(dia(0))), 0)  # desistiu

    def test_falha_e_depois_envia(self):
        with patch("django.core.mail.EmailMessage.send", side_effect=SMTPException("fora do ar")):
            enviar_lembretes(em(dia(0)))
        self.assertEqual(enviar_lembretes(em(dia(0), 11)), 1)
        n = Notificacao.objects.get()
        self.assertIsNotNone(n.enviado_em)
        self.assertEqual((n.tentativas, n.erro), (2, ""))

    @override_settings(URL_PUBLICA="", DEBUG=False)
    def test_sem_url_publica_nao_envia(self):
        self.assertEqual(enviar_lembretes(em(dia(0))), 0)

    def test_dono_sem_email(self):
        self.user.email = ""
        self.user.save()
        enviar_lembretes(em(dia(0)))
        self.assertEqual(mail.outbox[0].reply_to, [])
        self.assertIn("fale com Escolinha", mail.outbox[0].body)
        self.assertNotIn("responder", mail.outbox[0].body)

    def test_quebra_de_linha_no_nome_nao_vira_cabecalho(self):
        self.m.aluno.nome = "Ana\nBcc: intruso@exemplo.com"
        self.m.aluno.save()
        self.org.nome = "Escola\r\nBcc: x@y.com"
        self.org.save()
        enviar_lembretes(em(dia(0)))
        msg = mail.outbox[0].message()
        self.assertNotIn("\n", msg["Subject"])
        self.assertIsNone(msg["Bcc"])
        self.assertEqual(mail.outbox[0].recipients(), ["carla@exemplo.com"])

    def test_linha_mostra_ultimo_lembrete(self):
        enviar_lembretes(em(dia(-3)))
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("aluno_detalhe", args=[self.m.aluno_id])), "Lembrete enviado")
        self.assertContains(self.client.get(reverse("cobrancas_lista")), "Lembrete enviado")


class ConfiguracaoLembretesTest(TestCase):
    def setUp(self):
        self.org, self.user, self.m = criar_org("A")
        self.client.force_login(self.user)

    def test_liga_e_desliga(self):
        self.client.post(reverse("lembretes_alternar"), {"ligar": "1"})
        self.org.refresh_from_db()
        self.assertTrue(self.org.lembretes_email)
        self.client.post(reverse("lembretes_alternar"), {"ligar": "0"})
        self.org.refresh_from_db()
        self.assertFalse(self.org.lembretes_email)

    def test_so_muda_o_proprio_negocio(self):
        outra, _, _ = criar_org("B")
        self.client.post(reverse("lembretes_alternar"), {"ligar": "1"})
        outra.refresh_from_db()
        self.assertFalse(outra.lembretes_email)

    def test_get_nao_muda(self):
        self.assertEqual(self.client.get(reverse("lembretes_alternar")).status_code, 405)

    def test_avisa_alunos_sem_email(self):
        resp = self.client.get(reverse("configuracoes"))
        self.assertContains(resp, "1 aluno com matrícula ativa sem e-mail não vai receber")
        self.assertContains(resp, "Sua conta não tem e-mail")


class AgendaTest(TestCase):
    def test_tarefa_no_celery_beat(self):
        tarefas = [t["task"] for t in settings.CELERY_BEAT_SCHEDULE.values()]
        self.assertIn("apps.financeiro.tasks.enviar_lembretes", tarefas)

    def test_comando(self):
        with patch("apps.financeiro.management.commands.enviar_lembretes.enviar_lembretes", return_value=2):
            from io import StringIO

            saida = StringIO()
            call_command("enviar_lembretes", stdout=saida)
        self.assertIn("2 lembrete(s) enviado(s)", saida.getvalue())
