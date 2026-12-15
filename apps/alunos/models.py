from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models

from apps.organizacoes.models import DaOrganizacao


class Aluno(DaOrganizacao):
    nome = models.CharField(max_length=150)
    telefone = models.CharField(max_length=20, blank=True)
    email = models.EmailField(blank=True)
    responsavel_nome = models.CharField("responsável financeiro", max_length=150, blank=True)
    responsavel_telefone = models.CharField("telefone do responsável", max_length=20, blank=True)
    responsavel_email = models.EmailField("e-mail do responsável", blank=True)
    ativo = models.BooleanField(default=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["nome"]
        indexes = [models.Index(fields=["organizacao", "nome"])]

    def __str__(self):
        return self.nome

    @property
    def telefone_cobranca(self):
        return self.responsavel_telefone or self.telefone

    @property
    def email_cobranca(self):
        return self.responsavel_email or self.email

    @property
    def nome_pagador(self):
        return self.responsavel_nome or self.nome


class Plano(DaOrganizacao):
    nome = models.CharField(max_length=100)
    valor_centavos = models.PositiveIntegerField("valor (centavos)")
    ativo = models.BooleanField(default=True)

    class Meta:
        ordering = ["nome"]

    def __str__(self):
        return self.nome


class Matricula(DaOrganizacao):
    class Status(models.TextChoices):
        ATIVA = "ativa", "Ativa"
        PAUSADA = "pausada", "Pausada"
        ENCERRADA = "encerrada", "Encerrada"

    aluno = models.ForeignKey(Aluno, on_delete=models.PROTECT, related_name="matriculas")
    plano = models.ForeignKey(Plano, on_delete=models.PROTECT, related_name="matriculas")
    # 1 a 28 evita o problema de meses sem dia 29/30/31
    dia_vencimento = models.PositiveSmallIntegerField(
        validators=[MinValueValidator(1), MaxValueValidator(28)]
    )
    desconto_centavos = models.PositiveIntegerField(default=0)
    inicio = models.DateField()
    fim = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ATIVA)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=models.Q(dia_vencimento__gte=1, dia_vencimento__lte=28),
                name="dia_vencimento_1_a_28",
            ),
        ]
        indexes = [models.Index(fields=["organizacao", "status"])]

    def __str__(self):
        return f"{self.aluno} — {self.plano}"

    @property
    def valor_mensal_centavos(self):
        return max(self.plano.valor_centavos - self.desconto_centavos, 0)
