"""Os dados do negócio: levar uma cópia e apagar (LGPD, e o que os termos de uso prometem)."""

import csv
import io
import zipfile

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from apps.alunos.models import Aluno, Matricula, Plano

from .models import Cobranca
from .services import cancelar_cobranca, cancelar_um_pix_sobrando, pix_sobrando

# ---------------------------------------------------------------------- Exportar


def _celula(valor) -> str:
    """Texto que começa com = + - @ vira fórmula ao abrir no Excel: o apóstrofo impede."""
    texto = "" if valor is None else str(valor)
    return "'" + texto if texto[:1] in ("=", "+", "-", "@", "\t", "\r") else texto


def _csv(titulos, linhas) -> bytes:
    saida = io.StringIO()
    escritor = csv.writer(saida, delimiter=";")  # o Excel em português separa por ponto e vírgula
    escritor.writerow(titulos)
    escritor.writerows([_celula(valor) for valor in linha] for linha in linhas)
    return saida.getvalue().encode("utf-8-sig")  # com BOM, senão o Excel erra os acentos


def _valor(centavos) -> str:
    return f"{centavos // 100},{centavos % 100:02d}"


def _data(valor) -> str:
    return f"{valor:%d/%m/%Y}" if valor else ""


def _dia(momento) -> str:
    return _data(timezone.localtime(momento)) if momento else ""


def exportar(organizacao) -> bytes:
    """ZIP com uma planilha (CSV) para cada tipo de dado do negócio."""
    alunos = Aluno.objects.da(organizacao).order_by("nome", "pk")
    planos = Plano.objects.da(organizacao).order_by("nome", "pk")
    matriculas = (
        Matricula.objects.da(organizacao).select_related("aluno", "plano").order_by("aluno__nome", "inicio", "pk")
    )
    cobrancas = (
        Cobranca.objects.da(organizacao)
        .select_related("matricula__aluno", "matricula__plano")
        .order_by("vencimento", "matricula__aluno__nome", "pk")
    )
    planilhas = {
        "alunos.csv": _csv(
            [
                "Nome",
                "Telefone",
                "E-mail",
                "Responsável",
                "Telefone do responsável",
                "E-mail do responsável",
                "Ativo",
                "Cadastrado em",
            ],
            (
                [
                    a.nome,
                    a.telefone,
                    a.email,
                    a.responsavel_nome,
                    a.responsavel_telefone,
                    a.responsavel_email,
                    "Sim" if a.ativo else "Não",
                    _dia(a.criado_em),
                ]
                for a in alunos
            ),
        ),
        "planos.csv": _csv(
            ["Nome", "Valor", "Ativo"],
            ([p.nome, _valor(p.valor_centavos), "Sim" if p.ativo else "Não"] for p in planos),
        ),
        "matriculas.csv": _csv(
            ["Aluno", "Plano", "Valor do plano", "Desconto", "Dia do vencimento", "Início", "Fim", "Situação"],
            (
                [
                    m.aluno.nome,
                    m.plano.nome,
                    _valor(m.plano.valor_centavos),
                    _valor(m.desconto_centavos),
                    m.dia_vencimento,
                    _data(m.inicio),
                    _data(m.fim),
                    m.get_status_display(),
                ]
                for m in matriculas
            ),
        ),
        "cobrancas.csv": _csv(
            [
                "Aluno",
                "Plano",
                "Mês",
                "Vencimento",
                "Valor",
                "Situação",
                "Pago em",
                "Forma de pagamento",
                "Paga de novo por Pix em",
            ],
            (
                [
                    c.matricula.aluno.nome,
                    c.matricula.plano.nome,
                    f"{c.competencia:%m/%Y}",
                    _data(c.vencimento),
                    _valor(c.valor_centavos),
                    c.get_status_display(),
                    _dia(c.pago_em),
                    c.get_forma_pagamento_display(),
                    _dia(c.pago_em_dobro_em),
                ]
                for c in cobrancas
            ),
        ),
    }
    arquivo = io.BytesIO()
    with zipfile.ZipFile(arquivo, "w", zipfile.ZIP_DEFLATED) as z:
        for nome, conteudo in planilhas.items():
            z.writestr(nome, conteudo)
    return arquivo.getvalue()


# ------------------------------------------------------------------------ Apagar


class PixPagoAgora(Exception):
    """Um Pix já tinha sido pago quando iam apagar a cobrança: o dono precisa saber antes."""

    def __init__(self, cobranca):
        super().__init__(
            f"O aluno não foi excluído: o Pix de {cobranca.competencia:%m/%Y} já tinha sido pago. "
            "Confira o pagamento e, se ainda quiser apagar tudo, exclua de novo."
        )


@transaction.atomic
def apagar_alunos(alunos) -> None:
    """Apaga os alunos com tudo o que é deles. Não fala com o Mercado Pago."""
    Cobranca.objects.filter(matricula__aluno__in=alunos).delete()  # os lembretes (Notificacao) vão junto
    Matricula.objects.filter(aluno__in=alunos).delete()
    alunos.delete()


def excluir_aluno(aluno: Aluno) -> None:
    """Cancela os Pix em aberto e apaga o aluno.

    Levanta GatewayErro (Mercado Pago fora do ar) ou PixPagoAgora sem apagar nada; as
    cobranças já canceladas até ali ficam canceladas, aqui e no Mercado Pago."""
    do_aluno = Q(matricula__aluno=aluno)
    for cobranca in Cobranca.objects.pendentes().filter(do_aluno).exclude(gateway_id=""):
        cancelar_cobranca(cobranca)
        cobranca.refresh_from_db()
        if cobranca.status == Cobranca.Status.PAGA:
            raise PixPagoAgora(cobranca)
    for cobranca in pix_sobrando().filter(do_aluno):
        if not cancelar_um_pix_sobrando(cobranca.pk):
            raise PixPagoAgora(cobranca)
    apagar_alunos(Aluno.objects.filter(pk=aluno.pk))


@transaction.atomic
def apagar_organizacao(organizacao) -> None:
    """Apaga o negócio inteiro, inclusive a conexão com o Mercado Pago. As contas de usuário ficam."""
    apagar_alunos(Aluno.objects.da(organizacao))
    Plano.objects.da(organizacao).delete()
    organizacao.delete()
