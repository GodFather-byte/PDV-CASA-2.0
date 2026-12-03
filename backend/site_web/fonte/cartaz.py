"""Tira as fotos de espera da cena 3D do topo: cena-alta.webp (celular) e cena-larga.webp (computador).

São a própria cena parada (como em "movimento reduzido"): a página abre com elas e a cena viva entra por cima.
Rode de novo sempre que mexer em fonte/cena.mjs, senão a foto e a cena ficam diferentes.

    pip install playwright pillow && playwright install chromium
    DATABASE_URL=sqlite:////tmp/site.db PDV_API_TOKEN=x python -m uvicorn backend.main:app --port 8800 &
    python backend/site_web/fonte/cartaz.py http://127.0.0.1:8800/
"""
from __future__ import annotations

import asyncio
import io
import sys
from pathlib import Path

from PIL import Image
from playwright.async_api import async_playwright

DESTINO = Path(__file__).resolve().parent.parent
FOTOS = (
    ("cena-alta", dict(viewport={"width": 416, "height": 900}, device_scale_factor=2, is_mobile=True, has_touch=True), (760, 800)),
    ("cena-larga", dict(viewport={"width": 1440, "height": 1000}, device_scale_factor=1.5), (1770, 952)),
)


async def main(endereco: str) -> None:
    async with async_playwright() as p:
        # swiftshader: WebGL por software, para rodar em máquina sem placa de vídeo
        navegador = await p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        for nome, aparelho, tamanho in FOTOS:
            contexto = await navegador.new_context(reduced_motion="reduce", bypass_csp=True, **aparelho)
            pagina = await contexto.new_page()
            await pagina.goto(endereco, wait_until="load")
            await pagina.add_style_tag(content=".palco{border-radius:0 !important} .doca{display:none !important}")
            await pagina.evaluate("document.querySelector('.palco').scrollIntoView({block:'center'})")
            await pagina.wait_for_function("document.querySelector('.palco').classList.contains('cena-pronta')", timeout=30000)
            await pagina.evaluate("document.fonts.ready")
            await pagina.wait_for_timeout(1500)
            await pagina.evaluate("window.dispatchEvent(new Event('resize'))")      # repinta a tela já com a letra do site
            await pagina.wait_for_timeout(600)
            foto = Image.open(io.BytesIO(await pagina.locator(".palco").screenshot())).convert("RGB")
            foto.resize(tamanho, Image.LANCZOS).save(DESTINO / f"{nome}.webp", "WEBP", quality=80, method=6)
            print(nome, tamanho, (DESTINO / f"{nome}.webp").stat().st_size, "bytes")
            await contexto.close()
        await navegador.close()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8800/"))
