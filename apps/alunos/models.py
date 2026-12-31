from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

from apps.organizacoes.models import DaOrganizacao

from .busca import normalizar


class Aluno(DaOrganizacao):
    nome = models.CharField(max_length=150)
    # Cópia do nome sem acento e em minúsculas, para a busca. Preenchida sozinha no save
    nome_busca = models.TextField(editable=False, default="")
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

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        obj = super().from_db(db, field_names, values, **kwargs)
        if "ativo" in field_names:
            obj._ativo_original = obj.ativo
        return obj

    def save(self, *args, **kwargs):
        self.nome_busca = normalizar(self.nome)
        if kwargs.get("update_fields") is not None and "nome" in kwargs["update_fields"]:
            kwargs["update_fields"] = {*kwargs["update_fields"], "nome_busca"}
        super().save(*args, **kwargs)
        if self.ativo and not getattr(self, "_ativo_original", True):
            # Voltou: não cobra os meses em que ficou inativo (como ao reativar uma matrícula)
            hoje = timezone.localdate()
            for matricula in self.matriculas.filter(status=Matricula.Status.ATIVA):
                matricula.cobrar_a_partir_de = max(matricula.inicio, hoje)
                matricula.save(update_fields=["cobrar_a_partir_de"])
        self._ativo_original = self.ativo

    @property
    def telefone_cobranca(self):
        return self.responsavel_telefone or self.telefone

    @property
    def email_cobranca(self):
        return self.responsavel_email or self.email

    @property
    def tem_responsavel(self):
        return bool(self.responsavel_nome or self.responsavel_telefone or self.responsavel_email)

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
    dia_vencimento = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(28)])
    desconto_centavos = models.PositiveIntegerField(default=0)
    inicio = models.DateField()
    fim = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ATIVA)
    # Primeiro dia que pode ser cobrado. No cadastro: o mais tardio entre o início
    # e a data do cadastro (não cobra meses anteriores ao cadastro). Ao reativar
    # uma matrícula pausada ou um aluno inativo: a data da reativação (não cobra os
    # meses em que ficou parado).
    cobrar_a_partir_de = models.DateField(null=True, blank=True, editable=False)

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

    @classmethod
    def from_db(cls, db, field_names, values, **kwargs):
        obj = super().from_db(db, field_names, values, **kwargs)
        obj._status_original = obj.status
        return obj

    def save(self, *args, **kwargs):
        hoje = timezone.localdate()
        if self.cobrar_a_partir_de is None:
            self.cobrar_a_partir_de = max(self.inicio, hoje)
        elif getattr(self, "_status_original", self.status) != self.Status.ATIVA and self.status == self.Status.ATIVA:
            self.cobrar_a_partir_de = max(self.inicio, hoje)
            if "update_fields" in kwargs and kwargs["update_fields"] is not None:
                kwargs["update_fields"] = {*kwargs["update_fields"], "cobrar_a_partir_de"}
        super().save(*args, **kwargs)
        self._status_original = self.status

    @property
    def valor_mensal_centavos(self):
        return max(self.plano.valor_centavos - self.desconto_centavos, 0)
