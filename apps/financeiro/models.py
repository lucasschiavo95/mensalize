import secrets

from django.db import models

from apps.alunos.models import Matricula
from apps.organizacoes.models import DaOrganizacao


def gerar_token():
    return secrets.token_urlsafe(16)


class Cobranca(DaOrganizacao):
    class Status(models.TextChoices):
        PENDENTE = "pendente", "Pendente"
        PAGA = "paga", "Paga"
        CANCELADA = "cancelada", "Cancelada"

    class FormaPagamento(models.TextChoices):
        PIX = "pix", "Pix"
        DINHEIRO = "dinheiro", "Dinheiro"
        OUTRO = "outro", "Outro"

    matricula = models.ForeignKey(Matricula, on_delete=models.PROTECT, related_name="cobrancas")
    competencia = models.DateField(help_text="Sempre o dia 1 do mês de referência")
    valor_centavos = models.PositiveIntegerField()
    vencimento = models.DateField()
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDENTE)

    # Gateway de pagamento (preenchido na integração)
    gateway_id = models.CharField(max_length=100, blank=True, db_index=True)
    pix_copia_cola = models.TextField(blank=True)

    token_publico = models.CharField(max_length=32, unique=True, default=gerar_token)
    pago_em = models.DateTimeField(null=True, blank=True)
    forma_pagamento = models.CharField(max_length=10, choices=FormaPagamento.choices, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)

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
        from django.utils import timezone

        return self.status == self.Status.PENDENTE and self.vencimento < timezone.localdate()


class EventoWebhook(models.Model):
    """Guarda cada webhook recebido. O id único torna o processamento idempotente."""

    gateway_event_id = models.CharField(max_length=100, unique=True)
    payload = models.JSONField()
    recebido_em = models.DateTimeField(auto_now_add=True)
    processado_em = models.DateTimeField(null=True, blank=True)
    erro = models.TextField(blank=True)

    def __str__(self):
        return self.gateway_event_id


class Notificacao(DaOrganizacao):
    class Tipo(models.TextChoices):
        ANTES = "antes", "Antes do vencimento"
        NO_DIA = "no_dia", "No dia"
        ATRASO = "atraso", "Em atraso"

    cobranca = models.ForeignKey(Cobranca, on_delete=models.CASCADE, related_name="notificacoes")
    canal = models.CharField(max_length=20, default="email")
    tipo = models.CharField(max_length=10, choices=Tipo.choices)
    enviado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["cobranca", "canal", "tipo"], name="notificacao_unica"),
        ]
