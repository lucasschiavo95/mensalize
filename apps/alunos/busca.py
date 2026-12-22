import unicodedata


def normalizar(texto: str) -> str:
    """Para buscar sem ligar para acento nem maiúscula: "Zoé  D'Ávila" -> "zoe d'avila".

    Feito aqui, e não no banco, para dar o mesmo resultado no SQLite e no PostgreSQL
    (e sem depender da extensão unaccent, que nem toda hospedagem libera)."""
    decomposto = unicodedata.normalize("NFKD", texto)
    sem_acento = "".join(ch for ch in decomposto if not unicodedata.combining(ch))
    return " ".join(sem_acento.casefold().split())
