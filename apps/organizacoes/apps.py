from django.apps import AppConfig
from django.core.management import call_command
from django.db.models import fields
from django.db.models.signals import post_migrate


def criar_tabela_de_cache(using, **kwargs):
    # O cache fica numa tabela do banco (settings.CACHES); assim o migrate já
    # deixa tudo pronto, sem um passo a mais no deploy. Se a tabela já existe,
    # não faz nada.
    call_command("createcachetable", database=using, verbosity=0)


class OrganizacoesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.organizacoes"

    def ready(self):
        import config.checks  # noqa: F401  (registra as verificações de produção)

        post_migrate.connect(criar_tabela_de_cache, sender=self)

        # Django 6.1 trocou "---------" por "- Select an option -" nos campos de
        # escolha e ainda não traduziu para o português; o próprio Django indica
        # trocar aqui.
        fields.BLANK_CHOICE_LABEL = "Selecione…"
