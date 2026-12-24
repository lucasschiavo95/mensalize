"""Preparação do deploy: variáveis geradas, domínio vindo da URL_PUBLICA e o
gunicorn.conf.py, que prepara tudo antes de abrir as portas."""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet
from django.conf import settings
from django.test import SimpleTestCase

RAIZ = Path(settings.BASE_DIR)


def rodar(*args, entrada=None, **env):
    """Roda um Python novo (as configurações são lidas uma vez, ao iniciar)."""
    ambiente = {k: v for k, v in os.environ.items() if k not in ("ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS")}
    ambiente.update({"SECRET_KEY": "x", "DJANGO_SETTINGS_MODULE": "config.settings", **env})
    return subprocess.run(
        [sys.executable, *args], cwd=RAIZ, env=ambiente, capture_output=True, text=True, input=entrada
    )


def configuracao(nome, **env):
    r = rodar("-c", f"import django; django.setup(); from django.conf import settings; print(settings.{nome})", **env)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


class DominioDaUrlPublicaTest(SimpleTestCase):
    def test_url_publica_libera_o_dominio_e_o_csrf(self):
        env = {"URL_PUBLICA": "https://mensalize.up.railway.app/"}
        self.assertIn("'mensalize.up.railway.app'", configuracao("ALLOWED_HOSTS", **env))
        self.assertIn("'https://mensalize.up.railway.app'", configuracao("CSRF_TRUSTED_ORIGINS", **env))

    def test_sem_url_publica_fica_so_o_local(self):
        self.assertEqual(configuracao("ALLOWED_HOSTS", URL_PUBLICA=""), "['localhost', '127.0.0.1']")
        self.assertEqual(configuracao("CSRF_TRUSTED_ORIGINS", URL_PUBLICA=""), "[]")

    def test_dominios_a_mais_continuam_valendo(self):
        env = {"URL_PUBLICA": "https://mensalize.com.br", "ALLOWED_HOSTS": "www.mensalize.com.br"}
        self.assertEqual(configuracao("ALLOWED_HOSTS", **env), "['www.mensalize.com.br', 'mensalize.com.br']")


class VariaveisDeProducaoTest(SimpleTestCase):
    def gerar(self):
        r = rodar("scripts/variaveis_producao.py")
        self.assertEqual(r.returncode, 0, r.stderr)
        linhas = [linha for linha in r.stdout.splitlines() if linha and not linha.startswith("#")]
        return dict(linha.split("=", 1) for linha in linhas)

    def test_chaves_sorteadas_e_validas(self):
        a, b = self.gerar(), self.gerar()
        Fernet(a["CHAVE_CRIPTOGRAFIA"].encode())  # erro se não for uma chave válida
        self.assertGreaterEqual(len(a["SECRET_KEY"]), 50)
        self.assertNotEqual(a["SECRET_KEY"], b["SECRET_KEY"])
        self.assertNotEqual(a["CHAVE_CRIPTOGRAFIA"], b["CHAVE_CRIPTOGRAFIA"])
        self.assertNotEqual(a["ADMIN_URL"], "admin/")

    def test_producao_ligada(self):
        v = self.gerar()
        self.assertEqual((v["DEBUG"], v["HTTPS"], v["STATIC_COMPRIMIDO"]), ("False", "True", "True"))

    def test_sem_trocar_os_exemplos_o_sistema_nao_sobe(self):
        v = self.gerar()
        v.pop("DATABASE_URL")  # a referência do Railway só existe lá
        r = rodar("manage.py", "check", "--deploy", "--fail-level", "WARNING", **v)
        self.assertNotEqual(r.returncode, 0)
        for nome in ("URL_PUBLICA", "BREVO_API_KEY", "EMAIL_REMETENTE", "CONTROLADOR", "CONTATO_EMAIL"):
            self.assertIn(f"{nome} ainda tem o valor de exemplo", r.stderr)

    def test_trocando_os_exemplos_passa_no_check_de_producao(self):
        v = self.gerar()
        v.pop("DATABASE_URL")
        v.update(
            URL_PUBLICA="https://mensalize.up.railway.app",
            BREVO_API_KEY="xkeysib-teste",
            EMAIL_REMETENTE="Mensalize <nao-responda@mensalize.com.br>",
            CONTROLADOR="Fulano de Tal, CPF 000.000.000-00",
            CONTATO_EMAIL="contato@mensalize.com.br",
            STATIC_COMPRIMIDO="False",  # o collectstatic é do gunicorn.conf.py; aqui só a configuração
        )
        r = rodar("manage.py", "check", "--deploy", "--fail-level", "WARNING", **v)
        self.assertEqual(r.returncode, 0, r.stderr)


class PrepararDeployTest(SimpleTestCase):
    CHAVE = "xkeysib-" + "a1b2" * 16 + "-AbCdEf123"

    def setUp(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.arquivo = Path(pasta.name) / ".env.producao"

    def responder(self, *respostas):
        # PATH vazio: não acha o programa de copiar, e o texto fica só no arquivo
        args = ("scripts/preparar_deploy.py", str(self.arquivo))
        r = rodar(*args, entrada="\n".join(respostas) + "\n", PATH="", PYTHONUTF8="1")
        if not self.arquivo.exists():
            return r, {}
        linhas = self.arquivo.read_text(encoding="utf-8").splitlines()
        return r, dict(linha.split("=", 1) for linha in linhas)

    def test_respostas_certas_passam_no_check_de_producao(self):
        r, v = self.responder(
            "mensalize.up.railway.app", "ana@gmail.com", "ana@gmail.com", "Ana Conceição, CPF 52998224725", self.CHAVE
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(v["URL_PUBLICA"], "https://mensalize.up.railway.app")
        self.assertEqual(v["EMAIL_REMETENTE"], "Mensalize <ana@gmail.com>")
        self.assertEqual(v["CONTATO_EMAIL"], "ana@gmail.com")
        self.assertEqual(v["CONTROLADOR"], "Ana Conceição, CPF 529.982.247-25")
        self.assertEqual(v["DATABASE_URL"], "${{Postgres.DATABASE_URL}}")
        self.assertNotIn("TROQUE", "".join(v.values()))
        v.pop("DATABASE_URL")
        v["STATIC_COMPRIMIDO"] = "False"
        r = rodar("manage.py", "check", "--deploy", "--fail-level", "ERROR", **v)
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_resposta_errada_pergunta_de_novo(self):
        r, v = self.responder(
            "não sei",
            "https://mensalize.up.railway.app/cadastro/",
            "ana",
            "Ana <ana@gmail.com>",
            "contato@gmail.com",
            "Ana",
            "Escola da Ana 11.222.333/0001-81",
            self.CHAVE.replace("xkeysib", "xsmtpsib"),
            "xkeysib-curta",
            f' BREVO_API_KEY="{self.CHAVE}" ',
        )
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("chave de SMTP", r.stdout)
        self.assertEqual(v["URL_PUBLICA"], "https://mensalize.up.railway.app")
        self.assertEqual(v["CONTROLADOR"], "Escola da Ana, CNPJ 11.222.333/0001-81")
        self.assertEqual(v["BREVO_API_KEY"], self.CHAVE)

    def test_cancelar_no_meio_nao_salva(self):
        r, v = self.responder("mensalize.up.railway.app")
        self.assertEqual((r.returncode, v), (1, {}))
        self.assertIn("Cancelado", r.stdout)

    def test_rodar_de_novo_mantem_as_chaves_sorteadas(self):
        respostas = ("a.up.railway.app", "ana@gmail.com", "ana@gmail.com", "Ana Souza", self.CHAVE)
        _, antes = self.responder(*respostas)
        self.arquivo.write_text(
            self.arquivo.read_text(encoding="utf-8").replace("https://a.", "https://b."), encoding="utf-8"
        )
        r, depois = self.responder()
        self.assertEqual(depois["URL_PUBLICA"], "https://b.up.railway.app")
        for nome in ("SECRET_KEY", "CHAVE_CRIPTOGRAFIA", "ADMIN_URL"):
            self.assertEqual(antes[nome], depois[nome])
            self.assertNotIn(antes[nome], r.stdout)

    def test_pergunta_so_o_que_falta_no_arquivo(self):
        self.arquivo.write_text(
            "URL_PUBLICA=https://a.up.railway.app\nBREVO_API_KEY=\nEMAIL_REMETENTE=Mensalize <ana@gmail.com>\n"
            "CONTROLADOR=Ana Souza\nCONTATO_EMAIL=ana@gmail.com\n",
            encoding="utf-8",
        )
        r, v = self.responder(self.CHAVE)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(v["BREVO_API_KEY"], self.CHAVE)
        self.assertEqual(v["EMAIL_REMETENTE"], "Mensalize <ana@gmail.com>")
        self.assertEqual(v["CONTROLADOR"], "Ana Souza")
        self.assertGreaterEqual(len(v["SECRET_KEY"]), 50)

    def test_arquivo_com_as_chaves_fica_fora_do_git(self):
        ignorados = (RAIZ / ".gitignore").read_text(encoding="utf-8").splitlines()
        self.assertIn(".env.*", ignorados)
