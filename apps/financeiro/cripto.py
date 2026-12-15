"""Criptografia simétrica para guardar segredos (tokens de clientes) no banco."""

import base64
import hashlib
from functools import lru_cache

from cryptography.fernet import Fernet
from django.conf import settings


@lru_cache(maxsize=1)
def _fernet() -> Fernet:
    chave = settings.CHAVE_CRIPTOGRAFIA
    if not chave:
        # Só para desenvolvimento: deriva uma chave do SECRET_KEY
        chave = base64.urlsafe_b64encode(hashlib.sha256(settings.SECRET_KEY.encode()).digest()).decode()
    return Fernet(chave.encode())


def criptografar(texto: str) -> str:
    return _fernet().encrypt(texto.encode()).decode() if texto else ""


def descriptografar(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode() if token else ""
