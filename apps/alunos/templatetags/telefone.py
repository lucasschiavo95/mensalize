from django import template

from ..telefone import formatar

register = template.Library()


@register.filter
def telefone(valor):
    return formatar(valor) if valor else valor
