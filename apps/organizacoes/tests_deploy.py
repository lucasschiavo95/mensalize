"""Preparação do deploy: variáveis geradas, domínio vindo da URL_PUBLICA e o
gunicorn.conf.py, que prepara tudo antes de abrir as portas."""

import os
import subprocess
import sys
from pathlib import Path

from cryptography.fernet import Fernet
from django.conf import settings
from django.test import SimpleTestCase

RAIZ = Path(settings.BASE_DIR)


def rodar(*args, **env):
    """Roda um Python novo (as configurações são lidas uma vez, ao iniciar)."""
    ambiente = {k: v for k, v in os.environ.items() if k not in ("ALLOWED_HOSTS", "CSRF_TRUSTED_ORIGINS")}
    ambiente.update({"SECRET_KEY": "x", "DJANGO_SETTINGS_MODULE": "config.settings", **env})
    return subprocess.run([sys.executable, *args], cwd=RAIZ, env=ambiente, capture_output=True, text=True)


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
        for nome in ("URL_PUBLICA", "EMAIL_URL", "EMAIL_REMETENTE", "CONTROLADOR", "CONTATO_EMAIL"):
            self.assertIn(f"{nome} ainda tem o valor de exemplo", r.stderr)

    def test_trocando_os_exemplos_passa_no_check_de_producao(self):
        v = self.gerar()
        v.pop("DATABASE_URL")
        v.update(
            URL_PUBLICA="https://mensalize.up.railway.app",
            EMAIL_URL="smtp+tls://usuario:senha@smtp-relay.brevo.com:587",
            EMAIL_REMETENTE="Mensalize <nao-responda@mensalize.com.br>",
            CONTROLADOR="Fulano de Tal, CPF 000.000.000-00",
            CONTATO_EMAIL="contato@mensalize.com.br",
            STATIC_COMPRIMIDO="False",  # o collectstatic é do gunicorn.conf.py; aqui só a configuração
        )
        r = rodar("manage.py", "check", "--deploy", "--fail-level", "WARNING", **v)
        self.assertEqual(r.returncode, 0, r.stderr)
