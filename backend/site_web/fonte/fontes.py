"""Gera as fontes do site a partir das fontes variáveis originais (pacotes @fontsource-variable do npm).

    pip install fonttools brotli
    npm install @fontsource-variable/bricolage-grotesque @fontsource-variable/instrument-sans @fontsource-variable/inconsolata
    python backend/site_web/fonte/fontes.py node_modules/@fontsource-variable

O site usa a Bricolage Grotesque só em título e preço, sempre estreita e pesada: fixar largura 88, peso 800 e tamanho
óptico 48 derruba o arquivo de 131 KB para 22 KB. A Inconsolata (cupom e visor da balança) fica com a largura 88 e os
pesos de 500 a 700. A Instrument Sans vai como veio (só o eixo de peso, 400 a 700).

Trocou a fonte? Troque também o NOME do arquivo (e a rota em backend/site.py e o @font-face em estilo.css): o endereço
da fonte não leva ?v=, então o navegador guardaria a antiga por uma hora.
"""
from __future__ import annotations

import shutil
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
    fixar(base / "bricolage-grotesque/files/bricolage-grotesque-latin-standard-normal.woff2",
          {"wdth": 88, "wght": 800, "opsz": 48}, DESTINO / "bricolage-88-800.woff2")
    fixar(base / "inconsolata/files/inconsolata-latin-standard-normal.woff2",
          {"wdth": 88, "wght": (500, 700)}, DESTINO / "inconsolata-88.woff2")
    shutil.copyfile(base / "instrument-sans/files/instrument-sans-latin-wght-normal.woff2", DESTINO / "instrument-sans.woff2")
    print("instrument-sans.woff2", (DESTINO / "instrument-sans.woff2").stat().st_size, "bytes")


if __name__ == "__main__":
    main()
