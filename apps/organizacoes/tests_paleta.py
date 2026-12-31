"""A paleta (assets/tailwind.css) tem contraste suficiente nos modos claro e escuro (WCAG 2.2 AA)."""

import re

from django.conf import settings
from django.test import SimpleTestCase

FONTE = settings.BASE_DIR / "assets" / "tailwind.css"
# (letra, fundos em que ela aparece)
TEXTOS = (
    ("gray-500", ("fundo", "superficie", "gray-50")),
    ("gray-600", ("fundo", "superficie", "gray-50", "gray-100")),
    ("gray-700", ("fundo", "superficie", "gray-50", "gray-100")),
    ("gray-900", ("fundo", "superficie", "gray-50", "gray-100")),
    ("destaque", ("superficie",)),
    ("marca-texto", ("marca-claro",)),
    ("red-700", ("fundo", "superficie", "gray-50", "red-50")),
    ("green-700", ("superficie", "gray-50")),
    ("amber-700", ("superficie", "gray-50")),
    ("red-800", ("red-50",)),
    ("green-800", ("green-50",)),
    ("amber-900", ("amber-50",)),
    ("#ffffff", ("marca", "marca-escuro", "perigo", "perigo-escuro", "sucesso")),
)


def _luminancia(cor):
    canais = (int(cor[i : i + 2], 16) / 255 for i in (1, 3, 5))
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in canais)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contraste(a, b):
    claro, escuro = sorted((_luminancia(a), _luminancia(b)), reverse=True)
    return (claro + 0.05) / (escuro + 0.05)


class PaletaTest(SimpleTestCase):
    def setUp(self):
        achados = re.findall(
            r"--color-([\w-]+): var\(--claro, (#\w{6})\) var\(--escuro, (#\w{6})\);", FONTE.read_text(encoding="utf-8")
        )
        self.modos = {
            "claro": {nome: claro for nome, claro, _ in achados},
            "escuro": {nome: escuro for nome, _, escuro in achados},
        }

    def _conferir(self, frente, fundos, minimo):
        for modo, cores in self.modos.items():
            for fundo in fundos:
                with self.subTest(modo=modo, frente=frente, fundo=fundo):
                    self.assertGreaterEqual(contraste(cores.get(frente, frente), cores[fundo]), minimo)

    def test_texto(self):
        for letra, fundos in TEXTOS:
            self._conferir(letra, fundos, 4.5)

    def test_borda_dos_campos(self):
        self._conferir("campo", ("superficie", "fundo"), 3)

    def test_nenhuma_cor_de_fora_da_paleta(self):
        """Cor sem valor para o escuro (ex.: bg-white, text-blue-600) ficaria ilegível num dos modos."""
        usadas = set()
        for arquivo in (settings.BASE_DIR / "templates").rglob("*.html"):
            usadas |= set(
                re.findall(
                    r"\b(?:bg|text|border|divide|outline|ring)-((?:[a-z]+-\d{2,3})|white|black)\b",
                    arquivo.read_text(encoding="utf-8"),
                )
            )
        # branco: letra de botão colorido e fundo do QR Code, iguais nos dois modos
        self.assertEqual(usadas - set(self.modos["claro"]), {"white"})
