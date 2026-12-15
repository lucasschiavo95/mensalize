import calendar
from datetime import date, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from apps.alunos.models import Matricula

from .models import Cobranca


def proximo_vencimento(dia: int, hoje: date) -> date:
    """Próxima data com o dia de vencimento a partir de hoje (inclusive)."""
    candidato = hoje.replace(day=dia)
    if candidato >= hoje:
        return candidato
    ano, mes = (hoje.year + 1, 1) if hoje.month == 12 else (hoje.year, hoje.month + 1)
    return date(ano, mes, dia)


def gerar_cobrancas(hoje: date | None = None) -> int:
    """Cria as cobranças cujo vencimento cai dentro da janela de antecedência.

    Idempotente: pode rodar quantas vezes quiser; a constraint única
    (matricula, competencia) impede duplicatas.
    """
    hoje = hoje or timezone.localdate()
    limite = hoje + timedelta(days=settings.DIAS_ANTECEDENCIA_COBRANCA)
    criadas = 0

    matriculas = Matricula.objects.filter(status=Matricula.Status.ATIVA).select_related("plano")
    for m in matriculas.iterator():
        vencimento = proximo_vencimento(m.dia_vencimento, hoje)
        if vencimento > limite or vencimento < m.inicio:
            continue
        if m.fim and vencimento > m.fim:
            continue
        try:
            with transaction.atomic():
                Cobranca.objects.create(
                    organizacao_id=m.organizacao_id,
                    matricula=m,
                    competencia=vencimento.replace(day=1),
                    valor_centavos=m.valor_mensal_centavos,
                    vencimento=vencimento,
                )
            criadas += 1
        except IntegrityError:
            pass  # já existe cobrança desta competência
    return criadas


def dar_baixa_manual(cobranca: Cobranca, forma: str) -> None:
    cobranca.status = Cobranca.Status.PAGA
    cobranca.forma_pagamento = forma
    cobranca.pago_em = timezone.now()
    cobranca.save(update_fields=["status", "forma_pagamento", "pago_em"])
