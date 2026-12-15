"""Compila o CSS do Tailwind sem Node.

    python scripts/tailwind.py build   # gera static/css/app.css (minificado)
    python scripts/tailwind.py watch   # recompila a cada mudança nos templates
    python scripts/tailwind.py check   # falha se o app.css estiver desatualizado

Na primeira vez, baixa o executável oficial do Tailwind (GitHub, versão fixa
abaixo) para a pasta .tailwind/ e confere o SHA-256 antes de usar.
Para atualizar a versão: troque VERSAO e os hashes pelos do arquivo
sha256sums.txt da release nova.
"""

import hashlib
import platform
import stat
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

VERSAO = "4.3.5"
SHA256 = {
    "tailwindcss-linux-arm64": "ffcd0d21dbd7c605dc12743ff0c0b47debc963c86b399674084c1c8f2c96ecad",
    "tailwindcss-linux-x64": "e47695cee3f0d90623a91f3939b08bdee610eb5ad99340adff9d4145b284d6cc",
    "tailwindcss-macos-arm64": "f3f4f5d1727e2b693b8f1c9a1492b5dd87008c86ea286bee1589cb458e6235fc",
    "tailwindcss-macos-x64": "a63702686a3ed048b3135d84a73be49ea9d47f880c9b20e54b3ef60934ad8cdf",
    "tailwindcss-windows-x64.exe": "2803583268c53f4713e89943e211081fddb186c0a4a7d07b5c342c6ae853ec95",
}

RAIZ = Path(__file__).resolve().parent.parent
ENTRADA = RAIZ / "assets" / "tailwind.css"
SAIDA = RAIZ / "static" / "css" / "app.css"
PASTA_BINARIO = RAIZ / ".tailwind"


def nome_do_binario() -> str:
    sistema = {"win32": "windows", "linux": "linux", "darwin": "macos"}.get(sys.platform)
    arquitetura = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(
        platform.machine().lower()
    )
    nome = f"tailwindcss-{sistema}-{arquitetura}" + (".exe" if sistema == "windows" else "")
    if nome not in SHA256:
        sys.exit(f"Sistema não suportado: {sys.platform} {platform.machine()}.")
    return nome


def sha256(caminho: Path) -> str:
    h = hashlib.sha256()
    with caminho.open("rb") as f:
        for bloco in iter(lambda: f.read(1 << 20), b""):
            h.update(bloco)
    return h.hexdigest()


def binario() -> Path:
    nome = nome_do_binario()
    destino = PASTA_BINARIO / f"{VERSAO}-{nome}"
    if destino.exists() and sha256(destino) == SHA256[nome]:
        return destino
    url = f"https://github.com/tailwindlabs/tailwindcss/releases/download/v{VERSAO}/{nome}"
    print(f"Baixando Tailwind {VERSAO} ({nome})...")
    PASTA_BINARIO.mkdir(exist_ok=True)
    temporario = destino.with_suffix(".baixando")
    with urllib.request.urlopen(url, timeout=120) as resposta, temporario.open("wb") as f:
        while bloco := resposta.read(1 << 20):
            f.write(bloco)
    if sha256(temporario) != SHA256[nome]:
        temporario.unlink()
        sys.exit("O arquivo baixado não confere com o SHA-256 esperado. Nada foi instalado.")
    temporario.replace(destino)
    destino.chmod(destino.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return destino


def compilar(saida: Path, *extras: str) -> int:
    comando = [str(binario()), "-i", str(ENTRADA), "-o", str(saida), "--minify", *extras]
    return subprocess.call(comando, cwd=RAIZ)


def main() -> int:
    acao = sys.argv[1] if len(sys.argv) > 1 else "build"
    if acao == "build":
        return compilar(SAIDA)
    if acao == "watch":
        try:
            return compilar(SAIDA, "--watch")
        except KeyboardInterrupt:
            return 0
    if acao == "check":
        with tempfile.TemporaryDirectory() as pasta:
            novo = Path(pasta) / "app.css"
            if compilar(novo) != 0:
                return 1
            if not SAIDA.exists() or novo.read_bytes() != SAIDA.read_bytes():
                print("static/css/app.css está desatualizado. Rode: python scripts/tailwind.py build")
                return 1
        print("static/css/app.css está em dia.")
        return 0
    sys.exit(__doc__)


if __name__ == "__main__":
    sys.exit(main())
