"""Chave Pix do próprio negócio: vai na cobrança quando não há Mercado Pago.

Só confere se a chave pode existir (formato e dígitos verificadores). Um erro de digitação
mandaria o dinheiro para outra pessoa. A chave fica guardada como o dono digitou.
"""

import re

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from apps.alunos import telefone

TAMANHO_MAXIMO = 77  # o maior tamanho de chave do Banco Central (e-mail)
ALEATORIA = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)


def _digito(valores, pesos) -> int:
    resto = sum(v * p for v, p in zip(valores, pesos, strict=True)) % 11
    return 0 if resto < 2 else 11 - resto


def cpf_valido(texto) -> bool:
    if not re.fullmatch(r"[0-9]{11}", texto) or len(set(texto)) == 1:
        return False
    n = [int(c) for c in texto]
    return n[9] == _digito(n[:9], range(10, 1, -1)) and n[10] == _digito(n[:10], range(11, 1, -1))


def _cnpj(texto) -> bool:
    """Também o CNPJ com letras, que existe desde julho de 2026: cada letra vale o código ASCII - 48."""
    texto = texto.upper()
    if not re.fullmatch(r"[0-9A-Z]{12}[0-9]{2}", texto) or len(set(texto)) == 1:
        return False
    n = [ord(c) - 48 for c in texto]
    pesos = [6, 5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    return n[12] == _digito(n[:12], pesos[1:]) and n[13] == _digito(n[:13], pesos)


def _celular(texto) -> bool:
    numeros = telefone.digitos(texto)
    return len(numeros) == 11 and numeros[2] == "9" and re.fullmatch(r"[0-9 ()+-]+", texto) is not None


def tipo(chave: str) -> str:
    """Como o banco leria a chave. Vazio se ela não pode existir."""
    if "@" in chave:
        try:
            validate_email(chave)
        except ValidationError:
            return ""
        return "e-mail"
    if ALEATORIA.fullmatch(chave):
        return "chave aleatória"
    sem_sinais = re.sub(r"[ ./-]", "", chave)
    if cpf_valido(sem_sinais):
        return "CPF"
    if _cnpj(sem_sinais):
        return "CNPJ"
    # Com ponto é CPF ou CNPJ. Sem isto, um CPF errado (529.982.247-26) passaria por celular do DDD 52
    if "." not in chave and _celular(chave):
        return "celular"
    return ""


def validar(chave: str) -> None:
    if not tipo(chave):
        raise ValidationError(
            "Confira a chave: ela precisa ser um CPF, CNPJ, celular com DDD, e-mail ou chave aleatória."
        )
