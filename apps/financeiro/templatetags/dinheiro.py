from django import template

register = template.Library()


@register.filter
def reais(centavos):
    """1234567 -> 'R$ 12.345,67'"""
    if centavos is None:
        return "—"
    reais, cents = divmod(int(centavos), 100)
    return f"R$ {reais:,}".replace(",", ".") + f",{cents:02d}"
