import logging
from datetime import date, datetime, time, timedelta
from functools import partial

from django.conf import settings
from django.db import IntegrityError, transaction
from django.db.models import Max, Q
from django.utils import timezone

from apps.alunos.models import Matricula

from . import avisos
from .gateways.base import GatewayErro, PixJaPago, PixNaoConfigurado
from .gateways.mercadopago import RENOVAR_ANTES, MercadoPagoGateway, renovar_token
from .models import Cobranca, ContaMercadoPago, EventoWebhook
from .templatetags.dinheiro import reais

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


def _a_cobrar(matriculas):
    """Matrículas que geram cobrança: ativas, de aluno ativo."""
    return (
        matriculas.filter(status=Matricula.Status.ATIVA, aluno__ativo=True)
        .select_related("plano", "aluno")
        .annotate(ultima_competencia=Max("cobrancas__competencia"))
    )


def _vencimento_a_gerar(matricula) -> date | None:
    """Vencimento da próxima cobrança a criar (de uma matrícula de _a_cobrar), ou None se já acabou."""
    m = matricula
    inicio = max(m.inicio, m.cobrar_a_partir_de or m.inicio)
    if m.ultima_competencia:
        # mês seguinte ao da última cobrança, a partir do dia 1
        inicio = max(inicio, _mes_seguinte(m.ultima_competencia, 1))
    vencimento = proximo_vencimento(m.dia_vencimento, inicio)
    return None if m.fim and vencimento > m.fim else vencimento


def proxima_a_sair(organizacao) -> dict | None:
    """A próxima cobrança que a rotina vai criar. Explica uma lista vazia a quem acabou de
    matricular: a cobrança só aparece alguns dias antes do vencimento."""
    previstas = [(v, m) for m in _a_cobrar(Matricula.objects.da(organizacao)) if (v := _vencimento_a_gerar(m))]
    if not previstas:
        return None
    vencimento, matricula = min(previstas, key=lambda p: (p[0], p[1].pk))
    return {
        "matricula": matricula,
        "vencimento": vencimento,
        "sai_em": max(quando_gera(vencimento), timezone.localdate()),
    }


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

    for m in _a_cobrar(Matricula.objects.all() if matriculas is None else matriculas).iterator():
        vencimento = _vencimento_a_gerar(m)
        meses = 0
        while (
            vencimento
            and vencimento <= limite
            and (not m.fim or vencimento <= m.fim)
            and meses < MAX_MESES_POR_EXECUCAO
        ):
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


def salvar_matricula_editada(matricula, dia_antigo: int) -> Cobranca | None:
    """Salva a edição (plano, dia, desconto, fim) sem nunca criar uma cobrança já vencida.

    O que já devia ter saído sai antes, com os dados antigos; dali em diante, só se cobra de
    hoje para a frente. Devolve a cobrança deste mês, se ela ficou com o dia antigo.
    """
    so_esta = Matricula.objects.filter(pk=matricula.pk)
    gerar_cobrancas(matriculas=so_esta)
    comeco = matricula.cobrar_a_partir_de
    matricula.cobrar_a_partir_de = max(comeco, timezone.localdate())
    matricula.save()
    mantida = _manter_vencimento_do_mes(matricula, dia_antigo, comeco)
    gerar_cobrancas(matriculas=so_esta)  # o que vence nos próximos dias já aparece
    return mantida


def _manter_vencimento_do_mes(matricula, dia_antigo: int, comeco: date) -> Cobranca | None:
    """Se a cobrança deste mês ainda não saiu e o dia novo já passou, ela sai com o dia
    antigo; o novo vale a partir do mês que vem."""
    hoje = timezone.localdate()
    if matricula.status != Matricula.Status.ATIVA or not matricula.aluno.ativo:
        return None
    if not matricula.dia_vencimento < hoje.day <= dia_antigo:
        return None
    if hoje.replace(day=matricula.dia_vencimento) < comeco:
        return None  # matrícula nova: com o dia certo, a primeira já seria a do mês que vem
    vencimento = hoje.replace(day=dia_antigo)
    if matricula.fim and matricula.fim < vencimento:
        return None
    if matricula.cobrancas.filter(competencia__gte=hoje.replace(day=1)).exists():
        return None
    return Cobranca.objects.create(
        organizacao_id=matricula.organizacao_id,
        matricula=matricula,
        competencia=hoje.replace(day=1),
        valor_centavos=matricula.valor_mensal_centavos,
        vencimento=vencimento,
    )


class BaixaInvalida(Exception):
    pass


def _momento_do_pagamento(recebido_em: date | None):
    hoje = timezone.localdate()
    if recebido_em is None or recebido_em == hoje:
        return timezone.now()
    if recebido_em > hoje:
        raise BaixaInvalida("A data do pagamento não pode estar no futuro.")
    if recebido_em.year < 2000:
        raise BaixaInvalida("Confira o ano da data do pagamento.")
    return timezone.make_aware(datetime.combine(recebido_em, time(12)))


def dar_baixa_manual(cobranca: Cobranca, forma: str, recebido_em: date | None = None) -> str:
    """Marca como paga uma cobrança PENDENTE. Recusa cobrança paga/cancelada e forma inválida.

    `recebido_em` é o dia em que o dinheiro entrou (vazio = agora): define em que mês o
    valor conta como recebido.

    Se ela tiver Pix no gateway, cancela, para ninguém pagar de novo. Devolve um
    aviso para quem deu a baixa, se houver:

    - o Pix já tinha sido pago: a cobrança fica paga por Pix, não pela forma escolhida;
    - o gateway não respondeu: a baixa vale, e a rotina tenta cancelar o Pix depois.
    """
    if forma not in Cobranca.FormaPagamento.values:
        raise BaixaInvalida(f"Forma de pagamento inválida: {forma!r}.")
    pago_em = _momento_do_pagamento(recebido_em)
    aviso = ""
    with transaction.atomic():
        atual = Cobranca.objects.select_for_update().select_related("organizacao").get(pk=cobranca.pk)
        if atual.status != Cobranca.Status.PENDENTE:
            raise BaixaInvalida(
                f"A cobrança está {atual.get_status_display().lower()}; só dá para dar baixa em pendente."
            )
        try:
            if _cancelar_pix(atual):
                atual.limpar_pix()
            elif atual.pix_valido:
                aviso = PIX_AINDA_VALE
        except PixJaPago as e:
            return _pagar_com_pix(atual, e.situacao)
        except GatewayErro as e:
            logger.warning("Pix da cobrança %s não cancelado na baixa manual: %s", atual.pk, e)
            aviso = PIX_AINDA_VALE if atual.pix_valido else ""
        atual.status = Cobranca.Status.PAGA
        atual.forma_pagamento = forma
        atual.pago_em = pago_em
        atual.baixa_manual = True
        atual.save(update_fields=["status", "forma_pagamento", "pago_em", "baixa_manual", *Cobranca.CAMPOS_PIX])
    return aviso


PIX_AINDA_VALE = "Feito, mas o Pix ainda pode ser pago. Avise quem paga para não usar o código."


def _cancelar_pix(cobranca: Cobranca) -> bool:
    """Cancela no gateway o Pix da cobrança, se houver. False se não dá para cancelar
    porque o gateway foi desconectado. Levanta PixJaPago ou GatewayErro."""
    if not cobranca.gateway_id:
        return True
    gateway = gateway_da_organizacao(cobranca.organizacao)
    if gateway is None:
        return False
    gateway.cancelar(cobranca.gateway_id)
    return True


def _pagar_com_pix(cobranca: Cobranca, situacao) -> str:
    """O Pix foi pago antes de chegar o aviso do gateway: registra agora e diz isso a quem clicou."""
    problema = _aplicar_situacao(cobranca, situacao)
    if problema:
        raise BaixaInvalida(problema)
    return "O Pix desta cobrança já tinha sido pago: ela foi marcada como paga por Pix."


def pix_sobrando():
    """Cobranças com baixa manual ou canceladas cujo Pix ainda vale, porque o gateway falhou
    ou estava desconectado na hora de cancelar."""
    return (
        Cobranca.objects.filter(
            Q(status=Cobranca.Status.PAGA, baixa_manual=True) | Q(status=Cobranca.Status.CANCELADA),
            pago_em_dobro_em__isnull=True,
            organizacao__conta_mercadopago__isnull=False,
        )
        .exclude(pix_copia_cola="")
        .filter(Q(pix_expira_em__isnull=True) | Q(pix_expira_em__gt=timezone.now()))
    )


def cancelar_um_pix_sobrando(pk: int) -> bool:
    """Cancela o Pix de uma cobrança de pix_sobrando(). False se não havia mais o que cancelar
    ou se ele já tinha sido pago (a cobrança registra o pagamento). Levanta GatewayErro."""
    with transaction.atomic():
        cobranca = Cobranca.objects.select_for_update().select_related("organizacao").get(pk=pk)
        if not pix_sobrando().filter(pk=pk).exists():
            return False  # desfizeram a baixa ou reabriram agora há pouco: o Pix volta a valer
        try:
            if not _cancelar_pix(cobranca):
                return False
        except PixJaPago as e:
            _aplicar_situacao(cobranca, e.situacao)
            return False
        cobranca.limpar_pix()
        cobranca.save(update_fields=Cobranca.CAMPOS_PIX)
        return True


def cancelar_pix_sobrando() -> int:
    """Tenta de novo cancelar os Pix que sobraram (o gateway falhou na hora)."""
    cancelados = 0
    for pk in list(pix_sobrando().values_list("pk", flat=True)):
        try:
            cancelados += cancelar_um_pix_sobrando(pk)
        except GatewayErro as e:
            logger.warning("Pix da cobrança %s ainda não cancelado: %s", pk, e)
    return cancelados


def desfazer_baixa(cobranca: Cobranca) -> None:
    """Desfaz uma baixa manual (ex.: baixa no aluno errado): a cobrança volta para pendente.

    Se o Pix também foi pago, ela continua paga, só que pelo Pix."""
    with transaction.atomic():
        atual = Cobranca.objects.select_for_update().get(pk=cobranca.pk)
        if atual.status != Cobranca.Status.PAGA or not atual.baixa_manual:
            raise BaixaInvalida("Só dá para desfazer uma baixa feita manualmente.")
        if atual.pago_em_dobro_em:
            atual.pago_em = atual.pago_em_dobro_em
            atual.forma_pagamento = Cobranca.FormaPagamento.PIX
            atual.pago_em_dobro_em = None
        else:
            atual.status = Cobranca.Status.PENDENTE
            atual.pago_em = None
            atual.forma_pagamento = ""
        atual.baixa_manual = False
        atual.save(update_fields=["status", "pago_em", "forma_pagamento", "baixa_manual", "pago_em_dobro_em"])


def cancelar_cobranca(cobranca: Cobranca) -> str:
    """Cancela uma cobrança pendente. Se houver Pix no gateway, cancela lá primeiro.

    Devolve um aviso para quem cancelou, se houver. Se o Pix já tinha sido pago, a cobrança
    fica paga; se o gateway não responder, levanta GatewayErro e ela continua pendente.
    """
    aviso = ""
    with transaction.atomic():
        atual = Cobranca.objects.select_for_update().select_related("organizacao").get(pk=cobranca.pk)
        if atual.status != Cobranca.Status.PENDENTE:
            raise BaixaInvalida("Só dá para cancelar uma cobrança pendente.")
        try:
            if _cancelar_pix(atual):
                atual.apagar_codigo_pix()
            elif atual.pix_valido:
                aviso = PIX_AINDA_VALE
        except PixJaPago as e:
            return _pagar_com_pix(atual, e.situacao)
        atual.status = Cobranca.Status.CANCELADA
        atual.cancelada_em = timezone.now()
        atual.save(update_fields=["status", "cancelada_em", *Cobranca.CAMPOS_PIX])
    return aviso


def reabrir_cobranca(cobranca: Cobranca) -> None:
    """Volta uma cobrança cancelada para pendente (cancelaram por engano: a rotina não cria
    outra para o mesmo mês)."""
    with transaction.atomic():
        atual = Cobranca.objects.select_for_update().get(pk=cobranca.pk)
        if atual.status != Cobranca.Status.CANCELADA:
            raise BaixaInvalida("Só dá para reabrir uma cobrança cancelada.")
        if not atual.pix_valido:  # se o Pix não pôde ser cancelado, ele continua valendo
            atual.limpar_pix()
        atual.status = Cobranca.Status.PENDENTE
        atual.cancelada_em = None
        atual.save(update_fields=["status", "cancelada_em", *Cobranca.CAMPOS_PIX])


SO_EDITA_PENDENTE = "Só dá para editar uma cobrança pendente."


def editar_cobranca(cobranca: Cobranca, valor_centavos: int, vencimento: date) -> str:
    """Corrige o valor e o vencimento de uma cobrança pendente. Devolve um aviso, se houver.

    Se o valor muda, o Pix antigo é cancelado (a página de pagamento gera outro). Se ele já
    tinha sido pago, a cobrança fica paga e nada muda; se o gateway não responder, levanta
    GatewayErro e nada muda.
    """
    aviso = ""
    with transaction.atomic():
        atual = Cobranca.objects.select_for_update().select_related("organizacao").get(pk=cobranca.pk)
        if atual.status != Cobranca.Status.PENDENTE:
            raise BaixaInvalida(SO_EDITA_PENDENTE)
        if valor_centavos != atual.valor_centavos:
            try:
                if not _cancelar_pix(atual) and atual.pix_valido:
                    aviso = PIX_AINDA_VALE
            except PixJaPago as e:
                return _pagar_com_pix(atual, e.situacao)
            atual.limpar_pix()
        if vencimento != atual.vencimento:
            atual.notificacoes.all().delete()  # os lembretes saem de novo, com a data nova
        atual.valor_centavos = valor_centavos
        atual.vencimento = vencimento
        atual.save(update_fields=["valor_centavos", "vencimento", *Cobranca.CAMPOS_PIX])
    return aviso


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
        cobranca.save(update_fields=Cobranca.CAMPOS_PIX)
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
                return (
                    f"Valor pago ({reais(situacao.valor_centavos)}) diferente do cobrado "
                    f"({reais(cobranca.valor_centavos)})."
                )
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
        if situacao.aprovado and cobranca.status == Cobranca.Status.PAGA and cobranca.baixa_manual:
            if cobranca.pago_em_dobro_em:
                return ""  # notificação repetida do mesmo Pix
            cobranca.pago_em_dobro_em = situacao.pago_em or timezone.now()
            cobranca.save(update_fields=["pago_em_dobro_em"])
            # Só depois de gravar: o e-mail não pode sair se a transação for desfeita
            transaction.on_commit(partial(avisos.avisar_pagamento_em_dobro, cobranca.pk))
            return "Pix pago numa cobrança que já tinha baixa manual: pagamento em dobro."
        if situacao.estornado and cobranca.pago_em_dobro_em:
            # O dono devolveu o Pix: resta a baixa manual
            cobranca.pago_em_dobro_em = None
            cobranca.limpar_pix()
            cobranca.save(update_fields=["pago_em_dobro_em", *Cobranca.CAMPOS_PIX])
            return "Pix pago em dobro foi devolvido."
        if situacao.estornado and cobranca.status == Cobranca.Status.PAGA and not cobranca.baixa_manual:
            cobranca.status = Cobranca.Status.PENDENTE
            cobranca.pago_em = None
            cobranca.forma_pagamento = ""
            cobranca.limpar_pix()
            cobranca.save()
            return f"Pagamento {situacao.status}: cobrança voltou para pendente."
        if situacao.cancelado and cobranca.status == Cobranca.Status.PENDENTE:
            # Pix expirado/cancelado: libera para gerar um novo
            cobranca.limpar_pix()
            cobranca.save(update_fields=Cobranca.CAMPOS_PIX)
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
    """Fora de transação de propósito: o refresh token só vale uma vez, e se o novo se
    perdesse num rollback o negócio teria de conectar o Mercado Pago de novo."""
    limite = timezone.now() + RENOVAR_ANTES
    renovados = 0
    for conta in ContaMercadoPago.objects.filter(expira_em__lt=limite):
        try:
            renovar_token(conta)
            renovados += 1
        except GatewayErro as e:
            logger.error("Não foi possível renovar o token do Mercado Pago de %s: %s", conta.organizacao, e)
    return renovados
