from django.forms.renderers import TemplatesSetting


class Formularios(TemplatesSetting):
    """Usa os templates do projeto nos formulários. O campo (templates/campos/campo.html)
    tira os dois-pontos do rótulo e marca os campos opcionais."""

    field_template_name = "campos/campo.html"
