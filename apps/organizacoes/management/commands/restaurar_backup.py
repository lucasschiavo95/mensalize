"""Abre um backup recebido por e-mail e devolve os dados a um banco vazio.

python manage.py restaurar_backup mensalize-backup-2026-12-31.txt --conferir
python manage.py restaurar_backup mensalize-backup-2026-12-31.txt
"""

import io
import json
import sys
from collections import Counter
from pathlib import Path

from django.contrib.auth.models import User
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.utils.dateparse import parse_datetime

from apps.organizacoes import backup


class Command(BaseCommand):
    help = "Restaura um backup num banco vazio. Com --conferir, só mostra o que há nele."

    def add_arguments(self, parser):
        parser.add_argument("arquivo", type=Path)
        parser.add_argument("--conferir", action="store_true", help="só abre e mostra o conteúdo, sem mudar nada")

    def handle(self, *args, arquivo, conferir, **options):
        try:
            conteudo = backup.abrir(arquivo.read_text(encoding="utf-8-sig"))
        except FileNotFoundError as e:
            raise CommandError(f"Não achei o arquivo {arquivo}.") from e
        except (backup.BackupErro, UnicodeDecodeError) as e:
            raise CommandError(str(e)) from e
        total = Counter(r["model"] for r in json.loads(conteudo["dados"]))
        gerado = parse_datetime(conteudo["gerado_em"])
        self.stdout.write(f"Backup de {gerado:%d/%m/%Y às %H:%M}: {backup.resumo(total)}.")
        if conferir:
            self.stdout.write(self.style.SUCCESS("O backup está bom. Nada foi alterado."))
            return
        if User.objects.exists():
            raise CommandError("Este banco já tem contas. Para não misturar dados, restaure só num banco vazio.")
        # Pela entrada padrão, para os dados abertos não passarem pelo disco
        entrada, sys.stdin = sys.stdin, io.StringIO(conteudo["dados"])
        try:
            call_command("loaddata", "-", format="json", verbosity=0)
        finally:
            sys.stdin = entrada
        self.stdout.write(self.style.SUCCESS("Dados restaurados."))
