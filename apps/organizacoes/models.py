import secrets

from django.conf import settings
from django.db import IntegrityError, models, transaction
from django.utils.text import slugify

from . import chave_pix


class Organizacao(models.Model):
    """O cliente do SaaS (escolinha, professor, personal). Cada um é um tenant."""

    nome = models.CharField(max_length=120)
    slug = models.SlugField(unique=True)
    # Lembretes automáticos por e-mail para quem paga (desligado até o dono ligar)
    lembretes_email = models.BooleanField("lembretes por e-mail", default=False)
    # Do próprio dono: vai na cobrança quando não há Mercado Pago (a baixa é manual)
    chave_pix = models.CharField("chave Pix", max_length=chave_pix.TAMANHO_MAXIMO, blank=True)
    criado_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "organização"
        verbose_name_plural = "organizações"

    def __str__(self):
        return self.nome

    @classmethod
    def criar(cls, nome, dono):
        """O negócio e o seu dono. O slug sai do nome; se já existir, ganha um final sorteado."""
        base = slugify(nome)[:40] or "org"
        slug = base
        while True:
            try:
                with transaction.atomic():
                    org = cls.objects.create(nome=nome, slug=slug)
                break
            except IntegrityError:
                slug = f"{base}-{secrets.token_hex(3)}"
        Membro.objects.create(organizacao=org, usuario=dono, papel=Membro.Papel.DONO)
        return org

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


# Data da versão atual dos termos de uso e da política de privacidade. Ao mudar
# o texto de templates/legal/, atualize esta data: o aceite guarda a versão.
TERMOS_VERSAO = "2026-12-23"


class AceiteTermos(models.Model):
    """Registro de que a pessoa aceitou os termos e a política de privacidade, e qual versão."""

    usuario = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name="aceites_termos")
    versao = models.CharField(max_length=10)
    aceito_em = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "aceite dos termos"
        verbose_name_plural = "aceites dos termos"

    def __str__(self):
        return f"{self.usuario}, versão {self.versao}"
