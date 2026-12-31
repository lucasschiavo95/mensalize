"""Backup diário do banco, criptografado, por e-mail.

O Railway só faz backup automático no plano Pro. Aqui a rotina manda uma cópia por
dia para o BACKUP_EMAIL (vazio = desligado). O anexo só abre com a
CHAVE_CRIPTOGRAFIA: quem ler o e-mail sem ela não vê nada.

Para conferir ou restaurar: python manage.py restaurar_backup ARQUIVO
"""

import gzip
import json
import re
from collections import Counter

from cryptography.fernet import Fernet, InvalidToken
from django.apps import apps
from django.conf import settings
from django.core import serializers
from django.core.mail import EmailMessage
from django.db import connection, transaction
from django.utils import timezone

from .models import Backup

APPS = ["auth", "organizacoes", "alunos", "financeiro"]
# As permissões o migrate recria; o registro dos backups não faz falta
FORA = {"auth.permission", "organizacoes.backup"}
# O Brevo recomenda anexos de até 4 MB
TAMANHO_MAXIMO = 4_000_000


class BackupErro(Exception):
    pass


def _modelos():
    por_app = [
        (app, [m for m in app.get_models() if m._meta.label_lower not in FORA])
        for app in map(apps.get_app_config, APPS)
    ]
    return serializers.sort_dependencies(por_app)


def gerar() -> tuple[str, Counter]:
    """O arquivo criptografado e quantos registros de cada tipo ele tem."""
    if not settings.CHAVE_CRIPTOGRAFIA:
        raise BackupErro("O backup precisa da CHAVE_CRIPTOGRAFIA.")
    foto_unica = connection.vendor == "postgresql" and not connection.in_atomic_block
    with transaction.atomic():
        if foto_unica:
            # Todas as tabelas no mesmo instante, mesmo com alguém usando o sistema
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
        registros = [r for m in _modelos() for r in m._base_manager.order_by("pk")]
        for r in registros:
            if hasattr(r, "pix_qr_code_base64"):
                # A imagem do QR Code é quase todo o peso, e o copia e cola paga o mesmo Pix
                r.pix_qr_code_base64 = ""
        dados = serializers.serialize("json", registros, use_natural_foreign_keys=True)
    conteudo = json.dumps({"gerado_em": timezone.localtime().isoformat(timespec="minutes"), "dados": dados})
    arquivo = Fernet(settings.CHAVE_CRIPTOGRAFIA.encode()).encrypt(gzip.compress(conteudo.encode())).decode()
    return arquivo, Counter(r._meta.label_lower for r in registros)


def _chaves():
    """A deste sistema e, no computador do dono, a de produção (guardada no .env.producao)."""
    if settings.CHAVE_CRIPTOGRAFIA:
        yield settings.CHAVE_CRIPTOGRAFIA
    producao = settings.BASE_DIR / ".env.producao"
    if producao.exists():
        texto = producao.read_text(encoding="utf-8-sig")
        yield from re.findall(r"^CHAVE_CRIPTOGRAFIA=[\"']?([\w=-]+)", texto, flags=re.M)


def abrir(arquivo: str) -> dict:
    """{"gerado_em": ..., "dados": ...}, com os dados no formato do loaddata."""
    for chave in _chaves():
        try:
            return json.loads(gzip.decompress(Fernet(chave.encode()).decrypt(arquivo.strip().encode())))
        except (InvalidToken, ValueError):
            continue
    raise BackupErro(
        "Não abriu: o arquivo está incompleto ou a CHAVE_CRIPTOGRAFIA não é a mesma de quando o backup foi feito."
    )


def resumo(total) -> str:
    nomes = {
        "organizacoes.organizacao": "negócio(s)",
        "auth.user": "conta(s)",
        "alunos.aluno": "aluno(s)",
        "financeiro.cobranca": "cobrança(s)",
    }
    return ", ".join(f"{total[modelo]} {nome}" for modelo, nome in nomes.items())


def enviar_backup_do_dia() -> int:
    """Manda o backup de hoje, se ainda não foi. Se o envio falhar, a próxima rotina tenta de novo."""
    hoje = timezone.localdate()
    if not settings.BACKUP_EMAIL or Backup.objects.filter(dia=hoje).exists():
        return 0
    arquivo, total = gerar()
    if len(arquivo) > TAMANHO_MAXIMO:
        raise BackupErro(
            f"O backup ficou com {len(arquivo) / 1e6:.1f} MB e não cabe mais num e-mail. "
            "É hora do backup da hospedagem (docs/producao.md)."
        )
    nome = f"mensalize-backup-{hoje:%Y-%m-%d}.txt"
    EmailMessage(
        f"Backup do Mensalize de {hoje:%d/%m/%Y}",
        f"A cópia de hoje do banco está no anexo: {resumo(total)}.\n\n"
        "Ela está criptografada: só abre com a CHAVE_CRIPTOGRAFIA, que está no Railway e no arquivo "
        ".env.producao do seu computador. Guarde essa chave também em outro lugar seguro. Sem ela, "
        "nenhum backup abre.\n\n"
        "Para conferir se abre, na pasta do projeto:\n"
        f"python manage.py restaurar_backup {nome} --conferir\n\n"
        "Apague os backups com mais de 30 dias: é o prazo prometido na política de privacidade.\n",
        None,
        [settings.BACKUP_EMAIL],
        attachments=[(nome, arquivo, "text/plain")],
    ).send()
    Backup.objects.create(dia=hoje, tamanho=len(arquivo))
    return 1
