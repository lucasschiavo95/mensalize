from django.apps import AppConfig


class OrganizacoesConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "apps.organizacoes"

    def ready(self):
        import config.checks  # noqa: F401  (registra as verificações de produção)
