"""Telefone brasileiro com DDD: o dono digita como quiser, o sistema guarda e mostra
sempre no mesmo formato, e o link do WhatsApp usa só os dígitos."""


def digitos(valor: str) -> str:
    """Só os dígitos com DDD, sem o 0 de discagem nem o 55 do país (vazio se não dá)."""
    numeros = "".join(ch for ch in valor or "" if ch.isdigit()).lstrip("0")
    if len(numeros) in (12, 13) and numeros.startswith("55"):
        numeros = numeros[2:]
    return numeros if len(numeros) in (10, 11) else ""


def formatar(valor: str) -> str:
    """ "11999990000" -> "(11) 99999-0000"; o que não for telefone com DDD fica como veio."""
    numeros = digitos(valor)
    if not numeros:
        return valor
    return f"({numeros[:2]}) {numeros[2:-4]}-{numeros[-4:]}"
