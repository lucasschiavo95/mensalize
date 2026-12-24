"""Pergunta o que falta e deixa as variáveis de produção prontas para colar.

    python scripts/preparar_deploy.py

Lê o .env.producao (que o .gitignore deixa fora do GitHub), pergunta só o que
faltar nele, sorteia as chaves secretas e copia tudo: no Railway, é só abrir
Variables > Raw Editor e colar. Nada é enviado pela internet. Para mudar um valor,
edite o arquivo e rode de novo: o que já está nele é mantido.
"""

import base64
import re
import shutil
import subprocess
import sys
from pathlib import Path

from variaveis_producao import variaveis

ARQUIVO = Path(__file__).resolve().parent.parent / ".env.producao"


def limpar(texto, nome=""):
    """Tira espaços, aspas e o "NOME=" que vêm junto quando se copia a linha inteira."""
    texto = texto.strip()
    if nome:
        texto = re.sub(rf"^{nome}\s*=\s*", "", texto)
    return texto.strip("\"'` ")


def endereco(texto):
    dominio = re.sub(r"^https?://", "", limpar(texto, "URL_PUBLICA").lower()).split("/")[0]
    if not re.fullmatch(r"([a-z0-9]([a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}", dominio):
        raise ValueError("Não parece um endereço. Exemplo: mensalize-production.up.railway.app")
    return f"https://{dominio}"


def chave_brevo(texto):
    chave = limpar(texto, "BREVO_API_KEY")
    if chave.startswith("xsmtpsib-"):
        raise ValueError("Essa é a chave de SMTP. Gere uma em https://app.brevo.com/settings/keys/api")
    if not re.fullmatch(r"xkeysib-[A-Za-z0-9-]{20,}", chave):
        raise ValueError("A chave do Brevo começa com xkeysib- e vai inteira, sem espaços.")
    return chave


def email(texto):
    e = limpar(texto)
    if not re.fullmatch(r"[^\s@<>,;]+@[^\s@<>,;]+\.[^\s@<>,;.]+", e):
        raise ValueError("Não parece um e-mail. Exemplo: voce@gmail.com")
    return e


def remetente(texto):
    texto = limpar(texto, "EMAIL_REMETENTE")
    entre_sinais = re.search(r"<([^<>]*)>$", texto)
    return f"Mensalize <{email(entre_sinais[1] if entre_sinais else texto)}>"


def contato(texto):
    return email(limpar(texto, "CONTATO_EMAIL"))


def controlador(texto):
    """Nome e, se vier, o CPF ou CNPJ formatado."""
    t = limpar(texto, "CONTROLADOR")
    nome = re.sub(r"[\d./-]+", " ", re.sub(r"\b(CPF|CNPJ)\b", " ", t, flags=re.I))
    nome = " ".join(re.sub(r"[,:;]", " ", nome).split())
    d = re.sub(r"\D", "", t)
    if len(nome.split()) < 2 or len(d) not in (0, 11, 14):
        raise ValueError("Escreva nome e sobrenome, com CPF ou CNPJ se quiser. Exemplo: Ana Souza, 000.000.000-00")
    if len(d) == 11:
        return f"{nome}, CPF {d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    if len(d) == 14:
        return f"{nome}, CNPJ {d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    return nome


PERGUNTAS = {
    "URL_PUBLICA": ("Qual endereço o Railway gerou?", endereco),
    "EMAIL_REMETENTE": ("Qual e-mail está confirmado como remetente no Brevo?", remetente),
    "CONTATO_EMAIL": ("Qual e-mail recebe os contatos e os avisos de erro?", contato),
    "CONTROLADOR": ("Quem é responsável pelo sistema? Nome completo, e CPF ou CNPJ se quiser.", controlador),
    "BREVO_API_KEY": ("Cole a chave de API do Brevo (começa com xkeysib-):", chave_brevo),
}


def perguntar(pergunta, conferir):
    while True:
        print(f"\n{pergunta}")
        try:
            return conferir(input("> "))
        except ValueError as e:
            print(f"  {e}")


def copiar(texto):
    """Põe o texto na área de transferência. Devolve False se não der."""
    if sys.platform == "win32":
        # Em base64, para os acentos não dependerem da codificação do terminal
        comando = (
            "$b = [Console]::In.ReadToEnd().Trim(); "
            "Set-Clipboard -Value ([Text.Encoding]::UTF8.GetString([Convert]::FromBase64String($b)))"
        )
        programas = [["powershell", "-NoProfile", "-Command", comando]]
        entrada = base64.b64encode(texto.encode())
    else:
        programas = [["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]]
        entrada = texto.encode()
    for programa in programas:
        if shutil.which(programa[0]):
            try:
                r = subprocess.run(
                    programa, input=entrada, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30
                )
            except (OSError, subprocess.TimeoutExpired):
                continue
            if r.returncode == 0:
                return True
    return False


def ler(arquivo):
    """O que já está preenchido no arquivo."""
    if not arquivo.exists():
        return {}
    linhas = [li.strip() for li in arquivo.read_text(encoding="utf-8-sig").splitlines()]
    pares = [li.split("=", 1) for li in linhas if "=" in li and not li.startswith("#")]
    return {nome.strip(): limpar(valor) for nome, valor in pares if limpar(valor) and "TROQUE" not in valor}


def main(arquivo):
    salvas = ler(arquivo)
    v = variaveis | salvas
    print("Para colar neste terminal: botão direito do mouse ou Shift + Insert.")
    for nome, (pergunta, conferir) in PERGUNTAS.items():
        if nome in salvas:
            try:
                v[nome] = conferir(salvas[nome])
                continue
            except ValueError as e:
                print(f"\n{nome} no {arquivo.name}: {e}")
        v[nome] = perguntar(pergunta, conferir)

    texto = "\n".join(f"{nome}={valor}" for nome, valor in v.items())
    arquivo.write_text(texto + "\n", encoding="utf-8")
    if copiar(texto):
        aviso = "As variáveis já estão copiadas."
    else:
        aviso = f"Abra o arquivo {arquivo.name}, na pasta do projeto, e copie tudo (Ctrl + A, Ctrl + C)."
    # Limpa a tela, para a chave não aparecer num print
    print("\033[2J\033[3J\033[H", end="")
    print(f"Pronto! {aviso}\n")
    print("Agora, no Railway: mensalize > Variables > Raw Editor.")
    print("Apague o que estiver lá (Ctrl + A), cole (Ctrl + V) e salve.")
    print("Cole SOMENTE no Railway, nunca em chat: o texto tem as senhas do sistema.")
    print(f"Uma cópia fica em {arquivo.name}, só no seu computador: ele não vai para o GitHub.")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]) if len(sys.argv) > 1 else ARQUIVO)
    except (KeyboardInterrupt, EOFError):
        print("\nCancelado. Nada foi salvo.")
        sys.exit(1)
