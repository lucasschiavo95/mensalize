import secrets

from django.db import models
from django.utils import timezone

from apps.alunos.models import Matricula
from apps.organizacoes.models import DaOrganizacao, DaOrganizacaoQuerySet, Organizacao

from .cripto import criptografar, descriptografar


def gerar_token():
    return secrets.token_urlsafe(16)


class CobrancaQuerySet(DaOrganizacaoQuerySet):
    def pendentes(self):
        return self.filter(status=Cobranca.Status.PENDENTE)

    def vencidas(self):
        return self.pendentes().filter(vencimento__lt=timezone.localdate())


class Cobranca(DaOrganizacao):
    class Status(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        PAGA = "paga", "Paga"
        CANCELADA = "cancelada", "Cancelada"

    class FormaPagamento(models.TextChoices):
        PIX = "pix", "Pix"
        DINHEIRO = "dinheiro", "Dinheiro"
        # Pix para a chave do dono (fora do Mercado Pago), TED ou depósito
        TRANSFERENCIA = "transferencia", "Transferência"
        OUTRO = "outro", "Outro"

    matricula = models.ForeignKey(Matricula, on_delete=models.PROTECT, related_name="cobrancas")
    competencia = models.DateField(help_text="Sempre o dia 1 do mês de referência")
    valor_centavos = models.PositiveIntegerField()
    vencimento = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDENTE)

    # Gateway de pagamento (preenchido na integração)
    gateway_id = models.CharField(max_length=100, blank=True, db_index=True)
    pix_copia_cola = models.TextField(blank=True)
    pix_qr_code_base64 = models.TextField(blank=True)
    pix_expira_em = models.DateTimeField(null=True, blank=True)
    # Quantos Pix desta cobrança já foram descartados. Entra na chave de idempotência:
    # sem isso, o Mercado Pago devolveria o Pix cancelado no lugar de criar outro
    pix_descartados = models.PositiveSmallIntegerField(default=0)

    token_publico = models.CharField(max_length=32, unique=True, default=gerar_token)
    pago_em = models.DateTimeField(null=True, blank=True)
    forma_pagamento = models.CharField(max_length=20, choices=FormaPagamento.choices, blank=True)
    # True quando alguém deu baixa pela tela; só essa baixa pode ser desfeita
    baixa_manual = models.BooleanField(default=False)
    # O Pix caiu numa cobrança que já tinha baixa manual: alguém precisa devolver um dos valores
    pago_em_dobro_em = models.DateTimeField(null=True, blank=True)
    cancelada_em = models.DateTimeField(null=True, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    objects = CobrancaQuerySet.as_manager()

    class Meta:
        ordering = ["-vencimento"]
        constraints = [
            # Impede cobrança duplicada mesmo se o job rodar duas vezes
            models.UniqueConstraint(fields=["matricula", "competencia"], name="cobranca_unica_por_mes"),
        ]
        indexes = [models.Index(fields=["organizacao", "status", "vencimento"])]

    def __str__(self):
        return f"{self.matricula.aluno} — {self.competencia:%m/%Y}"

    @property
    def vencida(self):
        return self.status == self.Status.PENDENTE and self.vencimento < timezone.localdate()

    @property
    def pix_valido(self):
        return bool(self.pix_copia_cola) and (self.pix_expira_em is None or self.pix_expira_em > timezone.now())

    @property
    def ultimo_lembrete_em(self):
        """Data do último lembrete enviado. Usa o prefetch de notificacoes, se houver."""
        datas = [n.enviado_em for n in self.notificacoes.all() if n.enviado_em]
        return max(datas) if datas else None

    CAMPOS_PIX = ["gateway_id", "pix_copia_cola", "pix_qr_code_base64", "pix_expira_em", "pix_descartados"]

    def limpar_pix(self):
        """Esquece o Pix atual (sem salvar). O próximo será outro pagamento."""
        if self.gateway_id:
            self.pix_descartados += 1
        self.gateway_id = ""
        self.apagar_codigo_pix()

    def apagar_codigo_pix(self):
        """O código não vale mais, mas o gateway_id fica: se o Pix for pago mesmo assim, o
        webhook ainda acha a cobrança."""
        self.pix_copia_cola = ""
        self.pix_qr_code_base64 = ""
        self.pix_expira_em = None


class ContaMercadoPago(models.Model):
    """Conta do Mercado Pago de uma organização, conectada via OAuth.

    Os tokens dão acesso à conta do cliente: ficam criptografados no banco.
    """

    organizacao = models.OneToOneField(Organizacao, on_delete=models.CASCADE, related_name="conta_mercadopago")
    mp_user_id = models.CharField("ID do usuário no Mercado Pago", max_length=40, unique=True)
    access_token_cripto = models.TextField()
    refresh_token_cripto = models.TextField()
    expira_em = models.DateTimeField()
    live_mode = models.BooleanField(default=True)
    conectado_em = models.DateTimeField(auto_now_add=True)
    atualizado_em = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "conta do Mercado Pago"
        verbose_name_plural = "contas do Mercado Pago"

    def __str__(self):
        return f"{self.organizacao} (MP {self.mp_user_id})"

    @property
    def access_token(self):
        return descriptografar(self.access_token_cripto)

    @access_token.setter
    def access_token(self, valor):
        self.access_token_cripto = criptografar(valor)

    @property
    def refresh_token(self):
        return descriptografar(self.refresh_token_cripto)

    @refresh_token.setter
    def refresh_token(self, valor):
        self.refresh_token_cripto = criptografar(valor)


class EventoWebhook(models.Model):
    """Guarda cada webhook recebido. O id único torna o processamento idempotente."""

    gateway = models.CharField(max_length=20, default="mercadopago")
    gateway_event_id = models.CharField(max_length=100, unique=True)
    payload = models.JSONField()
    recebido_em = models.DateTimeField(auto_now_add=True)
    processado_em = models.DateTimeField(null=True, blank=True)
    erro = models.TextField(blank=True)

    def __str__(self):
        return self.gateway_event_id


class Notificacao(DaOrganizacao):
    """Lembrete de uma cobrança. Uma linha por (cobrança, canal, tipo): nunca envia duas vezes."""

    class Tipo(models.TextChoices):
        ANTES = "antes", "Antes do vencimento"
        NO_DIA = "no_dia", "No dia"
        ATRASO = "atraso", "Em atraso"

    cobranca = models.ForeignKey(Cobranca, on_delete=models.CASCADE, related_name="notificacoes")
    canal = models.CharField(max_length=20, default="email")
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    destinatario = models.CharField(max_length=254, blank=True)
    criada_em = models.DateTimeField(default=timezone.now, editable=False)
    # vazio enquanto não foi enviada (ex.: o servidor de e-mail falhou)
    enviado_em = models.DateTimeField(null=True, blank=True)
    tentativas = models.PositiveSmallIntegerField(default=0)
    erro = models.TextField(blank=True)

    class Meta:
        verbose_name = "notificação"
        verbose_name_plural = "notificações"
        constraints = [
            models.UniqueConstraint(fields=["cobranca", "canal", "tipo"], name="notificacao_unica"),
        ]

    def __str__(self):
        return f"{self.get_tipo_display()} · {self.cobranca}"
