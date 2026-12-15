from django.conf import settings
from django.db import models


class Organizacao(models.Model):
    """O cliente do SaaS (escolinha, professor, personal). Cada um é um tenant."""

    nome = models.CharField(max_length=120)
    slug = models.SlugField(unique=True)
    # Lembretes automáticos por e-mail para quem paga (desligado até o dono ligar)
    lembretes_email = models.BooleanField("lembretes por e-mail", default=False)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "organização"
        verbose_name_plural = "organizações"

    def __str__(self):
        return self.nome

    @property
    def email_do_dono(self) -> str:
        """E-mail para onde vão as respostas dos lembretes."""
        membro = (
            self.membros.select_related("usuario")
            .exclude(usuario__email="")
            .order_by(models.Case(models.When(papel="dono", then=0), default=1), "pk")
            .first()
        )
        return membro.usuario.email if membro else ""


class Membro(models.Model):
    class Papel(models.TextChoices):
        DONO = "dono", "Dono"
        ADMIN = "admin", "Administrador"

    organizacao = models.ForeignKey(Organizacao, on_delete=models.CASCADE, related_name="membros")
    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="membros")
    papel = models.CharField(max_length=10, choices=Papel.choices, default=Papel.DONO)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["organizacao", "usuario"], name="membro_unico"),
        ]

    def __str__(self):
        return f"{self.usuario} @ {self.organizacao}"


class DaOrganizacaoQuerySet(models.QuerySet):
    def da(self, organizacao):
        return self.filter(organizacao=organizacao)


class DaOrganizacao(models.Model):
    """Base abstrata: todo dado de negócio pertence a uma organização."""

    organizacao = models.ForeignKey(Organizacao, on_delete=models.CASCADE)

    objects = DaOrganizacaoQuerySet.as_manager()

    class Meta:
        abstract = True
