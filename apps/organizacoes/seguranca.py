"""Limite de tentativas de login.

Fica no backend de autenticação, então vale para qualquer tela que use
authenticate(): o login do sistema e o do admin.
"""

import hashlib

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.core.cache import cache
from django.core.exceptions import PermissionDenied


def nome_de_login(digitado: str) -> str:
    """O nome de usuário de quem digitou o e-mail. Contas antigas (e a demonstração)
    continuam entrando pelo nome de usuário: o que não tem @, ou não é e-mail de
    exatamente uma conta, segue como foi digitado."""
    digitado = (digitado or "").replace("\x00", "").strip()
    if "@" in digitado:
        contas = get_user_model().objects.filter(email__iexact=digitado)
        nomes = list(contas.values_list("username", flat=True)[:2])
        if len(nomes) == 1:
            return nomes[0]
    return digitado


def _chave(username: str) -> str:
    # hash: o nome digitado pode ter qualquer caractere, e não vai cru para o cache
    normalizado = (username or "").strip().lower()
    return "login-falhas:" + hashlib.sha256(normalizado.encode()).hexdigest()


def login_bloqueado(username: str) -> bool:
    return cache.get(_chave(username), 0) >= settings.LOGIN_MAX_TENTATIVAS


def registrar_falha(username: str) -> None:
    chave = _chave(username)
    # O prazo conta a partir da primeira falha e não é renovado a cada nova
    cache.add(chave, 0, timeout=settings.LOGIN_BLOQUEIO_MINUTOS * 60)
    try:
        cache.incr(chave)
    except ValueError:  # expirou entre o add e o incr
        cache.set(chave, 1, timeout=settings.LOGIN_BLOQUEIO_MINUTOS * 60)


def limpar_falhas(username: str) -> None:
    cache.delete(_chave(username))


def pode_pedir_nova_senha(email: str) -> bool:
    """Conta um pedido de nova senha para o e-mail; False se passou do limite da hora."""
    chave = "nova-senha:" + hashlib.sha256((email or "").strip().lower().encode()).hexdigest()
    cache.add(chave, 0, timeout=60 * 60)
    try:
        pedidos = cache.incr(chave)
    except ValueError:
        cache.set(chave, 1, timeout=60 * 60)
        pedidos = 1
    return pedidos <= settings.RECUPERAR_SENHA_MAX_POR_HORA


class ModelBackendComLimite(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        if username is None:
            username = kwargs.get("username")
        if username is None or password is None:
            return None
        # Bloqueio pela conta, não pelo que foi digitado: e-mail e nome de usuário somam juntos
        username = nome_de_login(username)
        if login_bloqueado(username):
            # PermissionDenied interrompe a autenticação (nenhum outro backend tenta)
            raise PermissionDenied
        usuario = super().authenticate(request, username=username, password=password, **kwargs)
        if usuario is None:
            registrar_falha(username)
        else:
            limpar_falhas(username)
        return usuario
