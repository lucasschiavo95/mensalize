"""Gera as variáveis de ambiente de produção, com as chaves secretas já sorteadas.

    python scripts/variaveis_producao.py

Copie o bloco e cole no editor de variáveis da hospedagem (no Railway: Variables >
Raw Editor). Depois troque os valores marcados com TROQUE. Rodar de novo sorteia
chaves novas: use só na primeira vez. Depois do deploy, trocar a
CHAVE_CRIPTOGRAFIA obriga cada negócio a conectar o Mercado Pago de novo.

Não salve a saída em arquivo do projeto nem mande por chat: ela tem as chaves.
"""

import base64
import secrets

variaveis = {
    "SECRET_KEY": secrets.token_urlsafe(50),
    # Chave Fernet: 32 bytes aleatórios em base64 (o mesmo que Fernet.generate_key())
    "CHAVE_CRIPTOGRAFIA": base64.urlsafe_b64encode(secrets.token_bytes(32)).decode(),
    "DEBUG": "False",
    "HTTPS": "True",
    "STATIC_COMPRIMIDO": "True",
    "ADMIN_URL": f"painel-{secrets.token_hex(4)}/",
    "URL_PUBLICA": "https://TROQUE.up.railway.app",
    "DATABASE_URL": "${{Postgres.DATABASE_URL}}",
    "EMAIL_URL": "smtp+tls://TROQUE_USUARIO:TROQUE_SENHA@smtp-relay.brevo.com:587",
    "EMAIL_REMETENTE": "Mensalize <TROQUE@seudominio.com.br>",
    "CONTROLADOR": "TROQUE: Nome Sobrenome, CPF 000.000.000-00",
    "CONTATO_EMAIL": "TROQUE@seudominio.com.br",
}

if __name__ == "__main__":
    print("# Cole no editor de variáveis e troque o que diz TROQUE (veja docs/deploy.md).")
    print("# O DATABASE_URL abaixo é a referência do Railway ao banco chamado Postgres;")
    print("# em outra hospedagem, use o endereço que ela der para o banco.")
    print("# Enquanto tiver TROQUE, o sistema não sobe e o log diz qual variável falta.\n")
    for nome, valor in variaveis.items():
        print(f"{nome}={valor}")
