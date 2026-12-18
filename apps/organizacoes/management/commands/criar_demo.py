from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError

from apps.alunos.models import Aluno
from apps.financeiro.models import Cobranca
from apps.organizacoes.demo import NOME_ORGANIZACAO, criar_demo


class Command(BaseCommand):
    help = "Cria uma escolinha de demonstração com alunos, planos e cobranças (só em desenvolvimento)."

    def add_arguments(self, parser):
        parser.add_argument("--usuario", default="demo")
        parser.add_argument("--senha", default="demo-mensalize")

    def handle(self, *args, usuario, senha, **opts):
        if not settings.DEBUG:
            raise CommandError("Só em desenvolvimento (DEBUG=True): o usuário de demonstração tem senha conhecida.")
        if User.objects.filter(username=usuario).exists():
            raise CommandError(f'O usuário "{usuario}" já existe. Use --usuario com outro nome.')
        org = criar_demo(usuario, senha)
        self.stdout.write(
            self.style.SUCCESS(
                f"{NOME_ORGANIZACAO} criada com {Aluno.objects.da(org).count()} alunos "
                f"e {Cobranca.objects.da(org).count()} cobranças.\n"
                f"Entre em /entrar/ com o e-mail {usuario}@example.com (ou só {usuario}) e a senha {senha}."
            )
        )
