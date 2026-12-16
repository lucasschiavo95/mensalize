from django.apps import AppConfig
from django.db.models import fields


class OrganizacoesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.organizacoes"

    def ready(self):
        import config.checks  # noqa: F401  (registra as verificações de produção)

        # Django 6.1 trocou "---------" por "- Select an option -" nos campos de
        # escolha e ainda não traduziu para o português; o próprio Django indica
        # trocar aqui.
        fields.BLANK_CHOICE_LABEL = "Selecione…"
