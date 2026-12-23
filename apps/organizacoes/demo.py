"""Dados de demonstração: uma escolinha fictícia com alunos, planos e cobranças.

Usado pelo comando criar_demo. As datas são relativas a hoje, então o painel
sempre mostra o mês atual com cobranças pagas, a vencer e vencidas.
"""

import random
from datetime import date, datetime, time, timedelta

from django.contrib.auth.models import User
from django.db import transaction
from django.utils import timezone

from apps.alunos.models import Aluno, Matricula, Plano
from apps.financeiro.models import Cobranca, Notificacao

from .models import Membro, Organizacao

NOME_ORGANIZACAO = "Escolinha Bola na Rede"

# Nomes inventados; responsável quando o aluno é criança
ALUNOS = [
    ("Arthur Nogueira", "Patrícia Nogueira"),
    ("Beatriz Campos", "Ricardo Campos"),
    ("Caio Ferraz", ""),
    ("Davi Martins", "Juliana Martins"),
    ("Enzo Albuquerque", "Marcelo Albuquerque"),
    ("Felipe Duarte", ""),
    ("Gabriel Moreira", "Simone Moreira"),
    ("Heloísa Prado", "André Prado"),
    ("Isadora Rezende", "Camila Rezende"),
    ("João Pedro Siqueira", "Fernanda Siqueira"),
    ("Kauã Teixeira", ""),
    ("Laura Bittencourt", "Roberto Bittencourt"),
    ("Lucas Vasconcelos", ""),
    ("Manuela Coutinho", "Tatiane Coutinho"),
    ("Miguel Andrade", "Rodrigo Andrade"),
    ("Nicolas Peixoto", "Aline Peixoto"),
    ("Otávio Ramos", ""),
    ("Pietra Cardoso", "Vanessa Cardoso"),
    ("Rafael Monteiro", "Gustavo Monteiro"),
    ("Sofia Lacerda", "Daniela Lacerda"),
    ("Theo Barreto", "Leonardo Barreto"),
    ("Valentina Brandão", "Priscila Brandão"),
]

PLANOS = [
    ("Futebol 2x por semana", 16000),
    ("Futebol 3x por semana", 21000),
    ("Treino de goleiro", 12000),
]


def _email(nome: str) -> str:
    # example.com é reservado para exemplos: nenhum e-mail sai para alguém de verdade
    return nome.split()[0].lower().translate(str.maketrans("áâãéêíóôõúç", "aaaeeiooouc")) + "@example.com"


def _mes(hoje: date, deslocamento: int) -> date:
    total = hoje.year * 12 + hoje.month - 1 + deslocamento
    return date(total // 12, total % 12 + 1, 1)


def _momento(dia: date, hora: int) -> datetime:
    momento = timezone.make_aware(datetime.combine(dia, time(hora, 0)))
    return min(momento, timezone.now()) if dia == timezone.localdate() else momento  # nada no futuro


@transaction.atomic
def criar_demo(usuario: str, senha: str, hoje: date | None = None) -> Organizacao:
    hoje = hoje or timezone.localdate()
    aleatorio = random.Random(2026)  # sempre os mesmos dados

    org = Organizacao.objects.create(
        nome=NOME_ORGANIZACAO, slug=f"demo-{usuario}", lembretes_email=True, chave_pix="pix@example.com"
    )
    dono = User.objects.create_user(usuario, f"{usuario}@example.com", senha, first_name="Demonstração")
    Membro.objects.create(organizacao=org, usuario=dono, papel=Membro.Papel.DONO)

    planos = [Plano.objects.create(organizacao=org, nome=nome, valor_centavos=valor) for nome, valor in PLANOS]
    Plano.objects.create(organizacao=org, nome="Férias de julho (antigo)", valor_centavos=9000, ativo=False)

    inicio = _mes(hoje, -3)
    for i, (nome, responsavel) in enumerate(ALUNOS):
        aluno = Aluno.objects.create(
            organizacao=org,
            nome=nome,
            telefone=f"(11) 90000-{i:04d}",
            email="" if responsavel else _email(nome),
            responsavel_nome=responsavel,
            responsavel_email=_email(responsavel) if responsavel else "",
            responsavel_telefone=f"(11) 90001-{i:04d}" if responsavel else "",
        )
        plano = planos[0] if i % 3 else planos[1]
        if i in (4, 15):
            plano = planos[2]
        status = Matricula.Status.ATIVA
        if i == 10:
            status = Matricula.Status.PAUSADA
        matricula = Matricula.objects.create(
            organizacao=org,
            aluno=aluno,
            plano=plano,
            dia_vencimento=(5, 10, 15, 20)[i % 4],
            desconto_centavos=2000 if i in (3, 12) else 0,  # irmãos, bolsa
            inicio=inicio,
            status=status,
        )
        Matricula.objects.filter(pk=matricula.pk).update(cobrar_a_partir_de=inicio)
        if i == 16:  # saiu da escolinha
            aluno.ativo = False
            aluno.save(update_fields=["ativo"])
            Matricula.objects.filter(pk=matricula.pk).update(status=Matricula.Status.ENCERRADA, fim=_mes(hoje, -1))

        meses = (-2, -1) if i in (10, 16) else (-2, -1, 0)
        for deslocamento in meses:
            competencia = _mes(hoje, deslocamento)
            vencimento = competencia.replace(day=matricula.dia_vencimento)
            atraso = (hoje - vencimento).days
            chance_de_pago = 0.92 if atraso > 20 else 0.72 if atraso > 0 else 0.25
            pago = aleatorio.random() < chance_de_pago
            cobranca = Cobranca(
                organizacao=org,
                matricula=matricula,
                competencia=competencia,
                vencimento=vencimento,
                valor_centavos=plano.valor_centavos - matricula.desconto_centavos,
            )
            if pago:
                dia = min(hoje, vencimento + timedelta(days=aleatorio.randint(-4, 3)))
                cobranca.status = Cobranca.Status.PAGA
                cobranca.pago_em = _momento(dia, aleatorio.randint(8, 21))
                dinheiro = aleatorio.random() < 0.25
                cobranca.forma_pagamento = Cobranca.FormaPagamento.DINHEIRO if dinheiro else Cobranca.FormaPagamento.PIX
                cobranca.baixa_manual = dinheiro
            cobranca.save()

            # Lembrete por e-mail já enviado para quem está perto do vencimento ou atrasado
            if not pago and -3 <= atraso <= 10:
                tipo = (
                    Notificacao.Tipo.ATRASO
                    if atraso >= 3
                    else Notificacao.Tipo.NO_DIA
                    if atraso >= 0
                    else Notificacao.Tipo.ANTES
                )
                Notificacao.objects.create(
                    organizacao=org,
                    cobranca=cobranca,
                    tipo=tipo,
                    destinatario=aluno.email_cobranca,
                    enviado_em=_momento(min(hoje, vencimento + timedelta(days=max(atraso, -3))), 9),
                    tentativas=1,
                )
    return org
