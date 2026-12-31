"""Nome digitado todo em minúsculas ou todo em maiúsculas: o nome sai na cobrança e no
WhatsApp de quem paga, então vale arrumar. Com maiúsculas e minúsculas, foi escolha da pessoa."""

import re

PARTICULAS = {"da", "das", "de", "do", "dos", "e"}
ROMANOS = {"II", "III", "IV"}
VOGAIS = re.compile(r"[aeiouyáàâãéêíóôõúü]", re.IGNORECASE)
# Começo da palavra e depois de hífen ou apóstrofo (reto ou curvo): Ana-Lu, D'Ávila
INICIAIS = re.compile(r"(?:^|(?<=[-'\u2019]))\w")


def arrumar_nome(nome: str) -> str:
    """ "maria clara dos santos" -> "Maria Clara dos Santos"."""
    nome = " ".join(nome.split())
    if nome not in (nome.lower(), nome.upper()):
        return nome
    return " ".join(_palavra(p, primeira=i == 0) for i, p in enumerate(nome.split()))


def _palavra(palavra, primeira):
    minuscula = palavra.lower()
    if minuscula in PARTICULAS and not primeira:
        return minuscula
    if palavra.upper() in ROMANOS:
        return palavra.upper()
    if palavra != minuscula and not VOGAIS.search(palavra):
        return palavra  # sigla: JP
    return INICIAIS.sub(lambda m: m[0].upper(), minuscula)
