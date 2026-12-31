"""Importação de alunos colando uma lista (de uma planilha, do WhatsApp, do caderno).

Uma linha por aluno. As colunas podem vir separadas por tabulação (copiar e colar de
planilha), ponto e vírgula ou vírgula. A primeira é o nome; das outras, o que tem @ é
e-mail e o que tem número é telefone, em qualquer ordem. O resto é ignorado.

O telefone e o e-mail são procurados dentro de cada coluna, inclusive na do nome:
"5. Ana Souza - 11 99999-0000" e "Ana Souza; Tel: 11 99999-0000 (mãe)" funcionam. CPF,
RG, CNPJ, data e valor são descartados antes, para nunca passarem por telefone.

O telefone e o e-mail também podem vir na linha de baixo do nome (veja _juntar_contatos).
"""

import csv
import hashlib
import re
import unicodedata
from dataclasses import dataclass, replace

from django.core.exceptions import ValidationError
from django.core.validators import validate_email

from apps.organizacoes.chave_pix import cpf_valido

from . import telefone as fone
from .nomes import arrumar_nome

MAX_LINHAS = 500
MAX_LINHA = 2000  # caracteres; o resto da linha é ignorado
CABECALHOS = {"nome", "aluno", "nome do aluno", "alunos", "nomes"}
# Palavras de título das outras colunas: com elas, a 1ª linha é cabeçalho mesmo que a
# 1ª coluna se chame "Nome completo" ou "Aluno(a)"
TITULOS_DE_COLUNA = ("telefone", "celular", "whatsapp", "fone", "e-mail", "email")
MAX_EMAIL = 254  # tamanho do campo no banco


# "5. Ana", "5) Ana", "5 - Ana", "5 Ana", "- Ana", "• Ana": numeração ou marcador antes do nome
MARCADOR = re.compile(r"^\s*(?:\d{1,3}(?:\s*[.)ºª-]+\s*|\s+)|[-•*]\s*)(?=[^\W\d])")
# "Nome: Ana" e o "Tel:" que sobra depois de tirar o número
ROTULO_NOME = re.compile(r"^(?:nome(?: do aluno)?|alun[oa])\s*:\s*", re.IGNORECASE)
ROTULO_CONTATO = re.compile(
    r"(?:^|(?<=[^\w]))(?:tel|telefone|cel|celular|fone|whats|whatsapp|zap|contato|e-?mail|m[ãa]e|pai|respons[áa]vel)[\s.:-]*$",
    re.IGNORECASE,
)
# O ponto que separa o nome do telefone ("Ana. 11 9..."), mas não o de "Jr." nem o de uma inicial
PONTO_FINAL = re.compile(r"(?<!\bjr)(?<!\bsr)(?<!\b\w)\.+$", re.IGNORECASE)
EMAIL = re.compile(r"[^\s<>()\[\];,:/]+@[^\s<>()\[\];,:/]+")
# Com DDD e, se houver, +55 ou 0 na frente. Os sinais entre os números variam muito
TELEFONE = re.compile(r"(?<!\d)(?:\+?55[ .-]*)?\(?0?[1-9][1-9]\)?[ ./-]*(?:9[ .-]?)?\d{4}[ .-]*\d{4}(?!\d)")
# 8 dígitos ou mais que não formam um telefone com DDD: aparecem como problema na prévia
QUASE_TELEFONE = re.compile(r"[+(]*\d(?:[ ().-]*\d){7,}")

# Início de cada mensagem copiada do WhatsApp: "[20/12/2026 10:31] Marina: "
_DATA, _HORA = r"\d{1,2}/\d{1,2}/\d{2,4}", r"\d{1,2}:\d{2}(?::\d{2})?"
MENSAGEM = re.compile(rf"^\s*\[?(?:{_DATA},?\s+{_HORA}|{_HORA},\s+{_DATA})\]?[\s-]+[^:]{{1,60}}:\s*")
NAO_E_TELEFONE = re.compile(
    r"(?:\b(?:cpf|rg|cnpj|nasc|nascimento)[\s.:]*)?(?<!\d)(?:"
    r"\d{1,3}(?:\.\d{3}){2}(?:/\d{4})?-[\dXx]{1,2}"  # CPF, RG e CNPJ
    r"|\d{1,2}/\d{1,2}/\d{2,4}|\d{2}-\d{2}-\d{4}|\d{4}-\d{2}-\d{2}"  # data
    r")(?!\d)"
    r"|R\$\s*\d[\d.]*(?:,\d{2})?"
    r"|(?<=[\t;,])\s*\d{1,4},\d{2}\s*(?=[\t;,]|$)",  # valor sozinho na coluna: 150,00
    re.IGNORECASE,
)
HIFENS = str.maketrans(dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-"))


@dataclass
class Linha:
    numero: int
    nome: str
    telefone: str = ""
    email: str = ""
    problema: str = ""
    so_contato: bool = False  # a linha inteira é um telefone ou e-mail, sem coluna de nome vazia

    @property
    def entra(self):
        return not self.problema


def _limpar(texto):
    """Tira o que vem escondido ao copiar do WhatsApp (marcas de direção, hífen especial) e
    o que poderia passar por telefone."""
    texto = unicodedata.normalize("NFC", texto[:MAX_LINHA]).translate(HIFENS)
    texto = "".join(" " if unicodedata.category(ch) == "Zs" else ch for ch in texto if unicodedata.category(ch) != "Cf")
    return NAO_E_TELEFONE.sub(" ", MENSAGEM.sub("", texto))


def _colunas(texto):
    separador = "\t" if "\t" in texto else ";" if ";" in texto else ","
    if texto.count('"') % 2:  # aspas sem par: não são de planilha
        texto = texto.replace('"', "")
    return [parte.strip() for parte in next(csv.reader([texto], delimiter=separador, skipinitialspace=True), [])]


def _so_numero(valor):
    """Só número e sinais de telefone. Um número curto demais também conta: assim ele
    aparece como problema na prévia, em vez de sumir sem aviso. Até 2 dígitos é outra
    coisa (o dia do vencimento, a numeração da lista)."""
    return sum(ch.isdigit() for ch in valor) > 2 and all(ch.isdigit() or ch in " ()+-./" for ch in valor)


def _telefones(coluna, primeira=False):
    achados = TELEFONE.findall(coluna) or QUASE_TELEFONE.findall(coluna)
    if achados:
        return [achado.strip() for achado in achados]
    # Na primeira coluna, "1001" é o código do aluno; nas outras, um telefone incompleto
    return [coluna] if _so_numero(coluna) and not primeira else []


def _emails(coluna, primeira=False):
    achados = [achado.strip(".") for achado in EMAIL.findall(coluna)]
    # Na primeira coluna, "Ana @ana" é o nome; nas outras, um e-mail incompleto
    return achados or ([coluna] if "@" in coluna and not primeira else [])


def _nome(coluna):
    """O que há antes do telefone e do e-mail (ou depois, se a coluna começa por eles)."""
    achados = [*TELEFONE.finditer(coluna), *QUASE_TELEFONE.finditer(coluna), *EMAIL.finditer(coluna)]
    if achados:
        antes = _aparar(coluna[: min(a.start() for a in achados)])
        antes = PONTO_FINAL.sub("", _aparar(ROTULO_CONTATO.sub("", antes)))
        coluna = antes or coluna[max(a.end() for a in achados) :]
    return _aparar(ROTULO_NOME.sub("", _aparar(MARCADOR.sub("", coluna))))


def _aparar(texto):
    """Sem emoji, asterisco ou traço em volta. No fim ficam o ponto (Jr.) e o parêntese."""
    return " ".join(re.sub(r"^[^\w(]+|(?:[^\w).]|_)+$", "", texto).split())


def _escolher_telefone(candidatos):
    """O primeiro que vale; sem nenhum, o primeiro que veio (para a prévia dizer o problema)."""
    return next((c for c in candidatos if not _problema_do_telefone(c)), candidatos[0] if candidatos else "")


def _problema_do_telefone(valor):
    if not valor:
        return ""
    numeros = "".join(ch for ch in valor if ch.isdigit())
    if len(numeros) < 10:
        return "Telefone sem DDD."
    if valor.isdigit() and cpf_valido(valor):
        return "Pode ser um CPF. Se for telefone, escreva como (11) 99999-0000."
    if not TELEFONE.fullmatch(valor):
        return "Confira o telefone."
    return ""


def _cabecalho(nome, colunas):
    if nome.casefold() in CABECALHOS:
        return True
    # Uma linha de dados tem telefone ou e-mail de verdade; a de títulos tem só os nomes deles
    if any(_emails(coluna) or _telefones(coluna) for coluna in colunas):
        return False
    return any(
        titulo in coluna.casefold() and not re.search(r"\b(sem|não|nao)\b", coluna, re.IGNORECASE)
        for coluna in colunas[1:]
        for titulo in TITULOS_DE_COLUNA
    )


def _juntar_contatos(linhas):
    """Lista com o nome numa linha e o telefone (ou o e-mail) na de baixo: completa o aluno.

    Se o contato pode ser do nome de baixo (a lista começa pelo telefone, ou o aluno de cima
    já tem o dele na própria linha), não junta nada: cobrar a pessoa errada é pior do que
    pedir para arrumar a lista."""
    juntas, completados = [], {}
    for linha in linhas:
        if not linha.so_contato:
            juntas.append(linha)
            continue
        if not juntas:
            return linhas
        # Um contato que sobrou no meio (o segundo telefone) não fecha o aluno de cima
        aluno = next(anterior for anterior in reversed(juntas) if not anterior.so_contato)
        novo = completados.get(aluno.numero, aluno)
        if linha.telefone and aluno.telefone:
            return linhas
        if (linha.telefone and novo.telefone) or (linha.email and novo.email):
            juntas.append(linha)
            continue
        completados[aluno.numero] = replace(
            novo, telefone=novo.telefone or linha.telefone, email=novo.email or linha.email
        )
    return [completados.get(linha.numero, linha) for linha in juntas]


def ler_lista(texto, nomes_cadastrados=()):
    """Devolve uma Linha para cada aluno (ou linha com problema, já com o motivo)."""
    linhas = []
    for numero, bruta in enumerate(texto.splitlines(), 1):
        if not bruta.strip():
            continue
        colunas = _colunas(_limpar(bruta))
        # A primeira coluna com letras: a planilha pode começar pela numeração
        nome = next((n for n in map(_nome, colunas) if any(ch.isalpha() for ch in n)), "")
        if not linhas and _cabecalho(nome, colunas):
            continue  # linha de títulos da planilha
        emails = [email for i, coluna in enumerate(colunas) for email in _emails(coluna, primeira=i == 0)]
        telefones = [telefone for i, coluna in enumerate(colunas) for telefone in _telefones(coluna, primeira=i == 0)]
        linha = Linha(numero, arrumar_nome(nome), _escolher_telefone(telefones), emails[0] if emails else "")
        linha.so_contato = not nome and bool(colunas and colunas[0]) and bool(telefones or emails)
        linhas.append(linha)

    linhas = _juntar_contatos(linhas)
    cadastrados = {nome.casefold() for nome in nomes_cadastrados}
    na_lista = set()
    for linha in linhas:
        linha.problema = _problema(linha, cadastrados, na_lista)
        if not _problema_do_telefone(linha.telefone):  # o que não vale aparece como veio
            linha.telefone = fone.formatar(linha.telefone)
        na_lista.add(linha.nome.casefold())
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
    if problema := _problema_do_telefone(linha.telefone):
        return problema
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
