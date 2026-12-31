"""Backup diário por e-mail: um por dia, ilegível sem a chave, e que volta de verdade."""

import tempfile
from datetime import datetime
from io import StringIO
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.apps import apps
from django.contrib.auth.models import User
from django.core import mail
from django.core.management import CommandError, call_command
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from apps.alunos.models import Aluno
from apps.financeiro.models import Cobranca, ContaMercadoPago
from apps.financeiro.tests import criar_org

from . import backup
from .models import Backup, Organizacao

CHAVE = Fernet.generate_key().decode()


def retrato():
    """Tudo o que o backup guarda, para comparar antes e depois."""

    def valor(v):
        # O JSON guarda as horas até os milésimos
        return v.isoformat(timespec="milliseconds") if isinstance(v, datetime) else v

    return {
        m._meta.label: [{k: valor(v) for k, v in r.items()} for r in m._base_manager.order_by("pk").values()]
        for m in backup._modelos()
    }


class ComPasta:
    def setUp(self):
        super().setUp()
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        # Sem o .env.producao de quem roda os testes
        ajuste = override_settings(BASE_DIR=self.pasta)
        ajuste.enable()
        self.addCleanup(ajuste.disable)

    def salvar(self, texto):
        caminho = self.pasta / "copia.txt"
        caminho.write_text(texto, encoding="utf-8")
        return caminho

    def restaurar(self, texto, **opcoes):
        saida = StringIO()
        call_command("restaurar_backup", str(self.salvar(texto)), stdout=saida, **opcoes)
        return saida.getvalue()


@override_settings(BACKUP_EMAIL="dona@x.com", CHAVE_CRIPTOGRAFIA=CHAVE)
class EnvioTest(ComPasta, TestCase):
    def test_um_por_dia_e_ilegivel_sem_a_chave(self):
        criar_org("Escola Azul")
        self.assertEqual(backup.enviar_backup_do_dia(), 1)
        self.assertEqual(backup.enviar_backup_do_dia(), 0)
        (m,) = mail.outbox
        self.assertEqual(m.to, ["dona@x.com"])
        nome, conteudo, _ = m.attachments[0]
        self.assertEqual(nome, f"mensalize-backup-{timezone.localdate():%Y-%m-%d}.txt")
        self.assertIn("1 negócio(s)", m.body)
        for texto in (m.body, conteudo):
            self.assertNotIn("Escola Azul", texto)
            self.assertNotIn(CHAVE, texto)
        self.assertIn("Escola Azul", backup.abrir(conteudo)["dados"])

    def test_no_dia_seguinte_manda_outro(self):
        for dia in (1, 2):
            agora = datetime(2027, 1, dia, 9, tzinfo=timezone.get_current_timezone())
            with patch("django.utils.timezone.now", return_value=agora):
                self.assertEqual(backup.enviar_backup_do_dia(), 1)
        self.assertEqual(len(mail.outbox), 2)

    @override_settings(BACKUP_EMAIL="")
    def test_desligado_sem_o_email(self):
        self.assertEqual(backup.enviar_backup_do_dia(), 0)
        self.assertEqual(mail.outbox, [])

    def test_se_o_envio_falha_tenta_de_novo_depois(self):
        with patch("django.core.mail.EmailMessage.send", side_effect=OSError), self.assertRaises(OSError):
            backup.enviar_backup_do_dia()
        self.assertFalse(Backup.objects.exists())
        self.assertEqual(backup.enviar_backup_do_dia(), 1)

    def test_grande_demais_avisa_em_vez_de_mandar(self):
        with patch.object(backup, "TAMANHO_MAXIMO", 10), self.assertRaisesMessage(backup.BackupErro, "não cabe"):
            backup.enviar_backup_do_dia()
        self.assertEqual(mail.outbox, [])

    @override_settings(CHAVE_CRIPTOGRAFIA="")
    def test_sem_chave_nao_manda(self):
        with self.assertRaisesMessage(backup.BackupErro, "CHAVE_CRIPTOGRAFIA"):
            backup.enviar_backup_do_dia()

    def test_leva_o_copia_e_cola_sem_a_imagem_do_qr_code(self):
        _, _, matricula = criar_org("A")
        c = Cobranca.objects.create(
            organizacao=matricula.organizacao,
            matricula=matricula,
            competencia="2030-01-01",
            vencimento="2030-01-05",
            valor_centavos=100,
            pix_copia_cola="COPIA-E-COLA",
            pix_qr_code_base64="IMAGEM",
        )
        dados = backup.abrir(backup.gerar()[0])["dados"]
        self.assertIn("COPIA-E-COLA", dados)
        self.assertNotIn("IMAGEM", dados)
        c.refresh_from_db()
        self.assertEqual(c.pix_qr_code_base64, "IMAGEM")  # no banco, continua lá

    def test_guarda_todos_os_modelos_do_sistema(self):
        # Um app novo precisa entrar em backup.APPS
        do_sistema = {
            m._meta.label for a in apps.get_app_configs() if a.name.startswith("apps.") for m in a.get_models()
        }
        self.assertEqual(do_sistema - {m._meta.label for m in backup._modelos()}, {"organizacoes.Backup"})


@override_settings(CHAVE_CRIPTOGRAFIA=CHAVE)
class AbrirTest(ComPasta, TestCase):
    def test_conferir_nao_muda_nada(self):
        criar_org("A")
        arquivo, _ = backup.gerar()
        antes = retrato()
        saida = self.restaurar(arquivo, conferir=True)
        self.assertIn("1 negócio(s)", saida)
        self.assertIn("O backup está bom", saida)
        self.assertEqual(retrato(), antes)

    def test_usa_a_chave_do_env_producao(self):
        arquivo, _ = backup.gerar()
        (self.pasta / ".env.producao").write_text(f"DEBUG=False\nCHAVE_CRIPTOGRAFIA={CHAVE}\n", encoding="utf-8")
        for local in ("", Fernet.generate_key().decode()):
            with override_settings(CHAVE_CRIPTOGRAFIA=local):
                self.assertIn("O backup está bom", self.restaurar(arquivo, conferir=True))

    def test_erros_claros(self):
        arquivo, _ = backup.gerar()
        with (
            override_settings(CHAVE_CRIPTOGRAFIA=Fernet.generate_key().decode()),
            self.assertRaisesMessage(CommandError, "CHAVE_CRIPTOGRAFIA não é a mesma"),
        ):
            self.restaurar(arquivo)
        for ruim in (arquivo[:-50], "", "não é um backup"):
            with self.assertRaisesMessage(CommandError, "Não abriu"):
                self.restaurar(ruim)
        with self.assertRaisesMessage(CommandError, "Não achei o arquivo"):
            call_command("restaurar_backup", str(self.pasta / "nada.txt"))

    def test_recusa_banco_com_contas(self):
        criar_org("A")
        arquivo, _ = backup.gerar()
        antes = retrato()
        with self.assertRaisesMessage(CommandError, "já tem contas"):
            self.restaurar(arquivo)
        self.assertEqual(retrato(), antes)


@override_settings(CHAVE_CRIPTOGRAFIA=CHAVE)
class RestaurarTest(ComPasta, TransactionTestCase):
    """Sem a transação dos testes: usa a foto única do PostgreSQL e as sequências de verdade."""

    def test_perde_o_banco_e_volta_tudo(self):
        with override_settings(DEBUG=True):  # a demonstração só existe em desenvolvimento
            call_command("criar_demo", stdout=StringIO())
        org = Organizacao.objects.first()
        conta = ContaMercadoPago(organizacao=org, mp_user_id="1", expira_em=timezone.now())
        conta.access_token, conta.refresh_token = "TOKEN-A", "TOKEN-R"
        conta.save()
        usuario = User.objects.first()
        usuario.set_password("Senha-Forte-9")
        usuario.save()
        antes = retrato()
        self.assertGreater(len(antes["financeiro.Cobranca"]), 0)
        arquivo, _ = backup.gerar()

        call_command("flush", interactive=False, verbosity=0)
        self.assertFalse(Organizacao.objects.exists())

        self.assertIn("Dados restaurados.", self.restaurar(arquivo))
        self.assertEqual(retrato(), antes)
        self.assertEqual(ContaMercadoPago.objects.get().access_token, "TOKEN-A")
        self.assertTrue(self.client.login(username=usuario.username, password="Senha-Forte-9"))
        self.assertEqual(self.client.get("/cobrancas/").status_code, 200)
        # O próximo cadastro não pode repetir um id
        novo = Aluno.objects.create(organizacao=Organizacao.objects.first(), nome="Depois")
        self.assertGreater(novo.pk, max(a["id"] for a in antes["alunos.Aluno"]))
        self.assertEqual(Cobranca.objects.count(), len(antes["financeiro.Cobranca"]))
