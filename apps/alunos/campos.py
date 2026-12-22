"""Campo de valor em reais.

O <input type="number"> depende do idioma do navegador: num navegador em inglês,
digitar "149,90" descartava a vírgula sem avisar e gravava 14.990. Aqui o campo é
texto e quem interpreta é o servidor, igual em qualquer navegador.
"""

import re
from decimal import Decimal

from django import forms

VALOR_MAXIMO = Decimal("99999.99")

_SIMPLES = re.compile(r"\d+([.,]\d{1,2})?")  # 150 | 149,9 | 149,90 | 149.90
_BRASILEIRO = re.compile(r"\d{1,3}(\.\d{3})+(,\d{1,2})?")  # 1.250 | 1.250,00
_AMERICANO = re.compile(r"\d{1,3}(,\d{3})+\.\d{1,2}")  # 1,250.00


def ler_reais(texto: str) -> Decimal | None:
    """ "1.250,00" -> Decimal("1250.00"). None se não der para ter certeza do valor
    (ex.: "1,250"): melhor perguntar de novo do que gravar errado."""
    texto = re.sub(r"^R\$", "", texto.strip(), flags=re.I)
    texto = "".join(texto.split())
    if not texto.isascii():
        return None
    if _SIMPLES.fullmatch(texto):
        return Decimal(texto.replace(",", "."))
    if _BRASILEIRO.fullmatch(texto):
        return Decimal(texto.replace(".", "").replace(",", "."))
    if _AMERICANO.fullmatch(texto):
        return Decimal(texto.replace(",", ""))
    return None


class CampoReais(forms.DecimalField):
    default_error_messages = {
        "invalid": "Digite um valor em reais, por exemplo 149,90.",
        "max_value": "O valor máximo é R$ 99.999,99.",
    }

    def __init__(self, **kwargs):
        kwargs.setdefault("widget", forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off"}))
        super().__init__(min_value=0, max_value=VALOR_MAXIMO, decimal_places=2, **kwargs)

    def to_python(self, value):
        if isinstance(value, str) and value.strip():
            valor = ler_reais(value)
            if valor is None:
                raise forms.ValidationError(self.error_messages["invalid"], code="invalid")
            return valor
        return super().to_python(value)

    def prepare_value(self, value):
        """O valor do banco aparece como se escreve aqui: 149,90. O que a pessoa digitou volta igual."""
        if isinstance(value, int | Decimal):
            return f"{value:.2f}".replace(".", ",")
        return value
