"""Importação de alunos colando uma lista (de uma planilha, do WhatsApp, do caderno).

Uma linha por aluno. As colunas podem vir separadas por tabulação (copiar e colar de
planilha), ponto e vírgula ou vírgula. A primeira é o nome; das outras, o que tem @ é
e-mail e o que tem número é telefone, em qualquer ordem. O resto é ignorado.

Sem separador ("5. Ana Souza - 11 99999-0000"), o telefone e o e-mail são tirados de
dentro do nome.
"""

import hashlib
import re
from dataclasses import dataclass

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from . import telefone as fone

MAX_LINHAS = 500
CABECALHOS = {"nome", "aluno", "nome do aluno", "alunos", "nomes"}
# Palavras de título das outras colunas: com elas, a 1ª linha é cabeçalho mesmo que a
# 1ª coluna se chame "Nome completo" ou "Aluno(a)"
TITULOS_DE_COLUNA = ("telefone", "celular", "whatsapp", "fone", "e-mail", "email")
MAX_EMAIL = 254  # tamanho do campo no banco


# "5. Ana", "5) Ana", "5 - Ana", "- Ana", "• Ana": numeração ou marcador antes do nome
MARCADOR = re.compile(r"^\s*(?:\d{1,3}\s*[.)ºª-]+|[-\u2013•*])\s*(?=[^\W\d])")
EMAIL_NO_NOME = re.compile(r"[^\s<>()]+@[^\s<>()]+")
# 8 dígitos ou mais, com os sinais de um telefone no meio
TELEFONE_NO_NOME = re.compile(r"[+(]*\d(?:[ ().-]*\d){7,}")


@dataclass
class Linha:
    numero: int
    nome: str
    telefone: str = ""
    email: str = ""
    problema: str = ""

    @property
    def entra(self):
        return not self.problema


def _colunas(texto):
    separador = "\t" if "\t" in texto else ";" if ";" in texto else ","
    return [parte.strip() for parte in texto.split(separador)]


def _parece_telefone(valor):
    """Só número e sinais de telefone. Um número curto demais também conta: assim ele
    aparece como problema na prévia, em vez de sumir sem aviso."""
    return any(ch.isdigit() for ch in valor) and all(ch.isdigit() or ch in " ()+-." for ch in valor)


def _separar_nome(texto):
    """ "5. Ana Souza - 11 99999-0000" -> ("Ana Souza", ["11 99999-0000"])"""
    texto = MARCADOR.sub("", texto)
    achados = []
    for padrao in (EMAIL_NO_NOME, TELEFONE_NO_NOME):
        achado = padrao.search(texto)
        if achado:
            achados.append(achado[0])
            texto = f"{texto[: achado.start()]} {texto[achado.end() :]}"
    if achados:
        texto = re.sub(r"\(\s*\)|<\s*>", " ", texto).strip(" -\u2013:|/.")
    return " ".join(texto.split()), achados


def _cabecalho(nome, resto):
    if nome.casefold() in CABECALHOS:
        return True
    # Uma linha de dados tem telefone ou e-mail de verdade; a de títulos tem só os nomes deles
    if any("@" in valor or _parece_telefone(valor) for valor in resto):
        return False
    return any(titulo in valor.casefold() for valor in resto for titulo in TITULOS_DE_COLUNA)


def ler_lista(texto, nomes_cadastrados=()):
    """Devolve uma Linha para cada linha com conteúdo, já com o problema (se houver)."""
    cadastrados = {nome.casefold() for nome in nomes_cadastrados}
    na_lista = set()
    linhas = []
    for numero, bruta in enumerate(texto.splitlines(), 1):
        if not bruta.strip():
            continue
        nome, *resto = _colunas(bruta)
        nome, de_dentro_do_nome = _separar_nome(nome)
        resto = de_dentro_do_nome + resto
        if not linhas and _cabecalho(nome, resto):
            continue  # linha de títulos da planilha
        linha = Linha(numero=numero, nome=nome)
        for valor in resto:
            if "@" in valor and not linha.email:
                linha.email = valor
            elif _parece_telefone(valor) and not linha.telefone:
                linha.telefone = valor
        linha.problema = _problema(linha, cadastrados, na_lista)
        linha.telefone = fone.formatar(linha.telefone)  # o que não é telefone válido fica como veio
        na_lista.add(nome.casefold())
        linhas.append(linha)
    return linhas


def _problema(linha, cadastrados, na_lista):
    if not linha.nome:
        return "Sem nome."
    if len(linha.nome) > 150:
        return "Nome longo demais."
    if linha.nome.casefold() in cadastrados:
        return "Nome já cadastrado."
    if linha.nome.casefold() in na_lista:
        return "Nome repetido na lista."
    if linha.telefone and not fone.digitos(linha.telefone):
        return "Telefone sem DDD."
    if linha.email:
        if len(linha.email) > MAX_EMAIL:
            return "E-mail longo demais."
        try:
            validate_email(linha.email)
        except ValidationError:
            return "E-mail inválido."
    return ""


def conferencia(*partes):
    """Marca do que o dono viu na prévia: se a lista mudar depois, a importação pede nova prévia."""
    return hashlib.sha256("\x1f".join(str(p) for p in partes).encode()).hexdigest()[:16]
