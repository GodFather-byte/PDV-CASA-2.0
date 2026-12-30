"""Gera as fontes do site a partir das fontes variáveis originais (pacotes @fontsource-variable do npm).

    pip install fonttools brotli
    npm install @fontsource-variable/archivo @fontsource-variable/inconsolata
    python backend/site_web/fonte/fontes.py node_modules/@fontsource-variable

Uma família só, em duas larguras: a Archivo estreita e no peso 900 é a letra de cartaz (título, preço e número grande)
e a Archivo normal, de 400 a 700, é o texto. A Inconsolata (cupom e visor da balança) fica com a largura 88 e os pesos
de 500 a 700.

Trocou a fonte? Troque também o NOME do arquivo (e a rota em backend/site.py e o @font-face em estilo.css): o endereço
da fonte não leva ?v=, então o navegador guardaria a antiga por uma hora.
"""
from __future__ import annotations

import sys
from pathlib import Path

from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

DESTINO = Path(__file__).resolve().parent.parent / "fontes"


def fixar(origem: Path, eixos: dict, destino: Path) -> None:
    fonte = instancer.instantiateVariableFont(TTFont(origem), eixos)
    fonte.flavor = "woff2"
    fonte.save(destino)
    print(destino.name, destino.stat().st_size, "bytes")


def main() -> None:
    base = Path(sys.argv[1] if len(sys.argv) > 1 else "node_modules/@fontsource-variable")
    DESTINO.mkdir(exist_ok=True)
    fixar(base / "archivo/files/archivo-latin-wdth-normal.woff2",
          {"wdth": 70, "wght": 900}, DESTINO / "archivo-cartaz.woff2")
    fixar(base / "archivo/files/archivo-latin-wght-normal.woff2",
          {"wght": (400, 700)}, DESTINO / "archivo-texto.woff2")
    fixar(base / "inconsolata/files/inconsolata-latin-standard-normal.woff2",
          {"wdth": 88, "wght": (500, 700)}, DESTINO / "inconsolata-88.woff2")


if __name__ == "__main__":
    main()
