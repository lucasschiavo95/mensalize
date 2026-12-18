import logging
from datetime import date, timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max
from django.utils import timezone

from apps.alunos.models import Matricula

from .gateways.base import GatewayErro, PixNaoConfigurado
from .gateways.mercadopago import MercadoPagoGateway, renovar_token
from .models import Cobranca, ContaMercadoPago, EventoWebhook

logger = logging.getLogger(__name__)


def proximo_vencimento(dia: int, hoje: date) -> date:
    """Próxima data com o dia de vencimento a partir de hoje (inclusive)."""
    candidato = hoje.replace(day=dia)
    if candidato >= hoje:
        return candidato
    ano, mes = (hoje.year + 1, 1) if hoje.month == 12 else (hoje.year, hoje.month + 1)
    return date(ano, mes, dia)


def _mes_seguinte(d: date, dia: int) -> date:
    ano, mes = (d.year + 1, 1) if d.month == 12 else (d.year, d.month + 1)
    return date(ano, mes, dia)


# Teto de segurança: no máximo isto de meses recuperados por matrícula numa execução
MAX_MESES_POR_EXECUCAO = 12


def primeiro_vencimento(matricula) -> date:
    """Vencimento da primeira cobrança de uma matrícula nova (ou reativada)."""
    return proximo_vencimento(matricula.dia_vencimento, max(matricula.inicio, matricula.cobrar_a_partir_de))


def quando_gera(vencimento: date) -> date:
    """Dia em que a rotina cria a cobrança deste vencimento."""
    return vencimento - timedelta(days=settings.DIAS_ANTECEDENCIA_COBRANCA)


def gerar_cobrancas(hoje: date | None = None, matriculas=None) -> int:
    """Cria as cobranças que vencem até hoje + antecedência, inclusive meses perdidos.

    Para cada matrícula ativa de aluno ativo, parte da competência seguinte à
    última cobrança (ou de `cobrar_a_partir_de`, se ainda não houver nenhuma) e
    cria uma cobrança por mês até o limite. Assim, se a tarefa ficar parada, os
    meses que passaram são recuperados na próxima execução.

    Nunca cobra antes de `cobrar_a_partir_de` (data do cadastro ou da reativação),
    nem depois do fim da matrícula. Idempotente: a constraint única
    (matricula, competencia) impede duplicatas.

    `matriculas` restringe a algumas (ex.: a que acabou de ser criada, para a
    primeira cobrança aparecer na hora em vez de esperar a rotina).
    """
    hoje = hoje or timezone.localdate()
    limite = hoje + timedelta(days=settings.DIAS_ANTECEDENCIA_COBRANCA)
    criadas = 0

    matriculas = (
        (Matricula.objects.all() if matriculas is None else matriculas)
        .filter(status=Matricula.Status.ATIVA, aluno__ativo=True)
        .select_related("plano")
        .annotate(ultima_competencia=Max("cobrancas__competencia"))
    )
    for m in matriculas.iterator():
        inicio = max(m.inicio, m.cobrar_a_partir_de or m.inicio)
        if m.ultima_competencia:
            # mês seguinte ao da última cobrança, a partir do dia 1
            inicio = max(inicio, _mes_seguinte(m.ultima_competencia, 1))
        vencimento = proximo_vencimento(m.dia_vencimento, inicio)
        meses = 0
        while vencimento <= limite and (not m.fim or vencimento <= m.fim) and meses < MAX_MESES_POR_EXECUCAO:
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
                if vencimento < hoje:
                    logger.warning("Cobrança recuperada (mês perdido): matrícula %s, vencimento %s", m.pk, vencimento)
            except IntegrityError:
                pass  # já existe cobrança desta competência
            vencimento = _mes_seguinte(vencimento, m.dia_vencimento)
            meses += 1
    return criadas


FORMAS_BAIXA_MANUAL = {
    Cobranca.FormaPagamento.DINHEIRO,
    Cobranca.FormaPagamento.TRANSFERENCIA,
    Cobranca.FormaPagamento.PIX,
    Cobranca.FormaPagamento.OUTRO,
}


class BaixaInvalida(Exception):
    pass


def dar_baixa_manual(cobranca: Cobranca, forma: str) -> None:
    """Marca como paga uma cobrança PENDENTE. Recusa cobrança paga/cancelada e forma inválida."""
    if forma not in FORMAS_BAIXA_MANUAL:
        raise BaixaInvalida(f"Forma de pagamento inválida: {forma!r}.")
    with transaction.atomic():
        atual = Cobranca.objects.select_for_update().get(pk=cobranca.pk)
        if atual.status != Cobranca.Status.PENDENTE:
            raise BaixaInvalida(
                f"A cobrança está {atual.get_status_display().lower()}; só dá para dar baixa em pendente."
            )
        _marcar_paga(cobranca, forma)


def _marcar_paga(cobranca: Cobranca, forma: str) -> None:
    cobranca.status = Cobranca.Status.PAGA
    cobranca.forma_pagamento = forma
    cobranca.pago_em = timezone.now()
    cobranca.baixa_manual = True
    cobranca.save(update_fields=["status", "forma_pagamento", "pago_em", "baixa_manual"])


def desfazer_baixa(cobranca: Cobranca) -> None:
    """Volta para pendente uma cobrança paga por baixa manual (ex.: baixa no aluno errado)."""
    with transaction.atomic():
        atual = Cobranca.objects.select_for_update().get(pk=cobranca.pk)
        if atual.status != Cobranca.Status.PAGA or not atual.baixa_manual:
            raise BaixaInvalida("Só dá para desfazer uma baixa feita manualmente.")
        atual.status = Cobranca.Status.PENDENTE
        atual.pago_em = None
        atual.forma_pagamento = ""
        atual.baixa_manual = False
        atual.save(update_fields=["status", "pago_em", "forma_pagamento", "baixa_manual"])


def cancelar_cobranca(cobranca: Cobranca) -> None:
    """Cancela uma cobrança pendente. Se houver Pix no gateway, cancela lá primeiro.

    Se o gateway não deixar cancelar (ex.: o Pix acabou de ser pago), levanta
    GatewayErro e a cobrança continua pendente.
    """
    with transaction.atomic():
        atual = Cobranca.objects.select_for_update().select_related("organizacao").get(pk=cobranca.pk)
        if atual.status != Cobranca.Status.PENDENTE:
            raise BaixaInvalida("Só dá para cancelar uma cobrança pendente.")
        if atual.gateway_id:
            gateway = gateway_da_organizacao(atual.organizacao)
            if gateway is not None:
                gateway.cancelar(atual.gateway_id)
        atual.status = Cobranca.Status.CANCELADA
        atual.cancelada_em = timezone.now()
        atual.save(update_fields=["status", "cancelada_em"])


# ------------------------------------------------------------------ Pix (gateway)


def gateway_da_organizacao(organizacao):
    conta = ContaMercadoPago.objects.filter(organizacao=organizacao).first()
    return MercadoPagoGateway(conta) if conta else None


def criar_pix(cobranca_id: int) -> Cobranca:
    """Gera o Pix da cobrança no gateway, se ainda não houver um válido.

    Trava a linha da cobrança para que duas chamadas ao mesmo tempo (a task e a
    página de pagamento, por exemplo) não criem dois pagamentos.
    Levanta GatewayErro se não der para gerar.
    """
    with transaction.atomic():
        cobranca = (
            Cobranca.objects.select_for_update().select_related("matricula__aluno", "organizacao").get(pk=cobranca_id)
        )
        if cobranca.status != Cobranca.Status.PENDENTE or cobranca.pix_valido:
            return cobranca
        gateway = gateway_da_organizacao(cobranca.organizacao)
        if gateway is None:
            raise PixNaoConfigurado("O recebimento por Pix ainda não foi configurado.")
        pix = gateway.criar_pix(cobranca)
        cobranca.gateway_id = pix.gateway_id
        cobranca.pix_copia_cola = pix.copia_cola
        cobranca.pix_qr_code_base64 = pix.qr_code_base64
        cobranca.pix_expira_em = pix.expira_em
        cobranca.save(update_fields=["gateway_id", "pix_copia_cola", "pix_qr_code_base64", "pix_expira_em"])
        return cobranca


def gerar_pix_pendentes() -> int:
    """Gera o Pix das cobranças pendentes de organizações com Mercado Pago conectado."""
    ids = Cobranca.objects.filter(
        status=Cobranca.Status.PENDENTE,
        pix_copia_cola="",
        organizacao__conta_mercadopago__isnull=False,
    ).values_list("pk", flat=True)
    geradas = 0
    for pk in ids:
        try:
            criar_pix(pk)
            geradas += 1
        except GatewayErro as e:
            logger.warning("Pix da cobrança %s não gerado: %s", pk, e)
    return geradas


# ---------------------------------------------------------------------- Webhooks


def processar_evento_webhook(evento_id: int) -> None:
    """Processa uma notificação de pagamento do Mercado Pago.

    Nunca confia no corpo do webhook: consulta o pagamento na API, com o token
    da organização dona da cobrança, e confere a referência e o valor.
    """
    evento = EventoWebhook.objects.get(pk=evento_id)
    if evento.processado_em:
        return
    try:
        payment_id = str((evento.payload.get("data") or {}).get("id", ""))
        cobranca = (
            Cobranca.objects.select_related("organizacao").filter(gateway_id=payment_id).first() if payment_id else None
        )
        if cobranca is None:
            evento.erro = "Pagamento não corresponde a nenhuma cobrança."
        else:
            gateway = gateway_da_organizacao(cobranca.organizacao)
            if gateway is None:
                raise GatewayErro("Organização sem Mercado Pago conectado.")
            situacao = gateway.consultar(payment_id)
            evento.erro = _aplicar_situacao(cobranca, situacao)
    except GatewayErro as e:
        evento.erro = str(e)
        evento.save(update_fields=["erro"])
        raise  # o evento fica sem processado_em e a rotina tenta de novo depois
    evento.processado_em = timezone.now()
    evento.save(update_fields=["processado_em", "erro"])


def _aplicar_situacao(cobranca: Cobranca, situacao) -> str:
    """Atualiza a cobrança conforme o status no gateway. Devolve um aviso, se houver."""
    if situacao.referencia_externa != f"cobranca:{cobranca.pk}":
        return f"Referência {situacao.referencia_externa!r} não confere com a cobrança {cobranca.pk}."
    with transaction.atomic():
        cobranca = Cobranca.objects.select_for_update().get(pk=cobranca.pk)
        if situacao.aprovado and cobranca.status in (Cobranca.Status.PENDENTE, Cobranca.Status.CANCELADA):
            if situacao.valor_centavos != cobranca.valor_centavos:
                return f"Valor pago ({situacao.valor_centavos}) diferente do cobrado ({cobranca.valor_centavos})."
            aviso = ""
            if cobranca.status == Cobranca.Status.CANCELADA:
                # O dinheiro entrou: a cobrança é reaberta como paga e o dono é avisado no log
                aviso = "Pix pago depois de a cobrança ser cancelada: marcada como paga."
            cobranca.status = Cobranca.Status.PAGA
            cobranca.forma_pagamento = Cobranca.FormaPagamento.PIX
            cobranca.pago_em = situacao.pago_em or timezone.now()
            cobranca.baixa_manual = False
            cobranca.save(update_fields=["status", "forma_pagamento", "pago_em", "baixa_manual"])
            return aviso
        elif situacao.estornado and cobranca.status == Cobranca.Status.PAGA and not cobranca.baixa_manual:
            cobranca.status = Cobranca.Status.PENDENTE
            cobranca.pago_em = None
            cobranca.forma_pagamento = ""
            cobranca.limpar_pix()
            cobranca.save()
            return f"Pagamento {situacao.status}: cobrança voltou para pendente."
        elif situacao.cancelado and cobranca.status == Cobranca.Status.PENDENTE:
            # Pix expirado/cancelado: libera para gerar um novo
            cobranca.limpar_pix()
            cobranca.save(update_fields=["gateway_id", "pix_copia_cola", "pix_qr_code_base64", "pix_expira_em"])
    return ""


# Eventos que falharam (Mercado Pago fora do ar, por exemplo) são tentados de
# novo pela rotina de hora em hora, por até 3 dias. Os recém-chegados ficam de
# fora: podem estar sendo processados agora pelo próprio webhook.
REPROCESSAR_WEBHOOKS_POR = timedelta(days=3)
REPROCESSAR_WEBHOOKS_APOS = timedelta(minutes=2)


def reprocessar_webhooks_pendentes() -> int:
    agora = timezone.now()
    pendentes = EventoWebhook.objects.filter(
        processado_em__isnull=True,
        recebido_em__gte=agora - REPROCESSAR_WEBHOOKS_POR,
        recebido_em__lte=agora - REPROCESSAR_WEBHOOKS_APOS,
    ).order_by("recebido_em", "pk")
    processados = 0
    for evento in pendentes:
        try:
            processar_evento_webhook(evento.pk)
            processados += 1
        except GatewayErro as e:
            logger.warning("Webhook %s ainda não processado: %s", evento, e)
    return processados


def renovar_tokens_vencendo() -> int:
    limite = timezone.now() + timedelta(days=30)
    renovados = 0
    for conta in ContaMercadoPago.objects.filter(expira_em__lt=limite):
        try:
            renovar_token(conta)
            renovados += 1
        except GatewayErro as e:
            logger.error("Não foi possível renovar o token do Mercado Pago de %s: %s", conta.organizacao, e)
    return renovados
