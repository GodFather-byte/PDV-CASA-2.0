"""Ícones dos aplicativos: Will Painel (dono), Central WB (fornecedor) e E&A Superações (rede com marca própria).

    python -m tools.gerar_icones_app            # precisa do Pillow

O desenho é um "W" que também é uma linha de vendas subindo. No painel ele termina num ponto de luz (o dia de hoje); na central
os cinco vértices viram pontos: as lojas ligadas. A E&A usa a própria logo (só o punho e o E&A, que se leem pequenos).
Grava os PNG das páginas (`backend/painel_web/icones`, `backend/central_web`) e os recursos do Android (`apps/android`).
"""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

RAIZ = Path(__file__).resolve().parents[1]
PETROLEO, JADE, LUZ = (16, 28, 32), (85, 223, 176), (240, 255, 249)
W = [(30, 43), (41.5, 68), (53, 47), (64, 68), (79, 35)]        # numa grade de 108, como o ícone adaptável do Android
ESCALA = 8                                                       # desenha maior e reduz: borda lisa
MIPMAPS = {"mdpi": 48, "hdpi": 72, "xhdpi": 96, "xxhdpi": 144, "xxxhdpi": 192}


def _w(desenho: ImageDraw.ImageDraw, k: float, dx: float, cor, espessura: float) -> None:
    pontos = [((x + dx) * k, (y + dx) * k) for x, y in W]
    desenho.line(pontos, fill=cor, width=round(espessura * k), joint="curve")
    r = espessura * k / 2
    for x, y in pontos:
        desenho.ellipse((x - r, y - r, x + r, y + r), fill=cor)


def _bolas(desenho, k, dx, pontos, raio, cor):
    for x, y in pontos:
        x, y = (x + dx) * k, (y + dx) * k
        desenho.ellipse((x - raio * k, y - raio * k, x + raio * k, y + raio * k), fill=cor)


def desenhar(app: str, lado: int, forma: str) -> Image.Image:
    """`forma`: "arredondado" (ícone comum), "cheio" (maskable: o sistema recorta) ou "redondo"."""
    grande = lado * ESCALA
    folga = 0 if forma == "cheio" else 15                        # fora do maskable o W pode ocupar mais do quadro
    k, dx = grande / (108 - 2 * folga), -folga
    fundo = PETROLEO if app == "painel" else JADE
    imagem = Image.new("RGBA", (grande, grande), (*fundo, 255) if forma == "cheio" else (0, 0, 0, 0))
    d = ImageDraw.Draw(imagem)
    if forma == "arredondado":
        d.rounded_rectangle((0, 0, grande - 1, grande - 1), radius=grande * 0.23, fill=fundo)
    elif forma == "redondo":
        d.ellipse((0, 0, grande - 1, grande - 1), fill=fundo)
    if app == "painel":
        _w(d, k, dx, JADE, 8.4)
        _bolas(d, k, dx, W[-1:], 6.4, PETROLEO)
        _bolas(d, k, dx, W[-1:], 4.4, LUZ)
    else:
        _w(d, k, dx, PETROLEO, 5)
        _bolas(d, k, dx, W, 6.6, PETROLEO)
        _bolas(d, k, dx, W, 3.1, LUZ)
    return imagem.resize((lado, lado), Image.Resampling.LANCZOS)


def _logo_ea(lado: int, proporcao: float, forma: str) -> Image.Image:
    """O punho com o E&A no meio de um quadro preto, ocupando `proporcao` do lado."""
    logo = Image.open(RAIZ / "backend" / "marcas" / "ea1.png").convert("RGBA")
    larg, alt = logo.size
    recorte = logo.crop((round(larg * .10), 0, round(larg * .92), round(alt * .556)))
    grande = lado * 2
    escala = grande * proporcao / recorte.width
    recorte = recorte.resize((round(recorte.width * escala), round(recorte.height * escala)), Image.Resampling.LANCZOS)
    quadro = Image.new("RGBA", (grande, grande), (9, 9, 11, 255) if forma == "cheio" else (0, 0, 0, 0))
    d = ImageDraw.Draw(quadro)
    if forma == "arredondado":
        d.rounded_rectangle((0, 0, grande - 1, grande - 1), radius=grande * 0.23, fill=(9, 9, 11, 255))
    elif forma == "redondo":
        d.ellipse((0, 0, grande - 1, grande - 1), fill=(9, 9, 11, 255))
    quadro.alpha_composite(recorte, ((grande - recorte.width) // 2, (grande - recorte.height) // 2))
    return quadro.resize((lado, lado), Image.Resampling.LANCZOS)


def _aviso(lado: int = 96) -> Image.Image:
    """O desenho pequeno da barra do Android: só o contorno conta (o sistema pinta), então é branco no transparente."""
    grande = lado * ESCALA
    imagem = Image.new("RGBA", (grande, grande), (0, 0, 0, 0))
    _w(ImageDraw.Draw(imagem), grande / 62, -23, (255, 255, 255, 255), 8.4)
    return imagem.resize((lado, lado), Image.Resampling.LANCZOS)


def _salvar(imagem: Image.Image, destino: Path) -> None:
    destino.parent.mkdir(parents=True, exist_ok=True)
    imagem.save(destino, optimize=True)


def main() -> None:
    paginas = {"painel": RAIZ / "backend/painel_web/icones", "central": RAIZ / "backend/central_web/icones"}
    for app, pasta in paginas.items():
        _salvar(_aviso(), pasta / "aviso.png")
        for lado in (192, 512):
            _salvar(desenhar(app, lado, "arredondado"), pasta / f"icone-{lado}.png")
            _salvar(desenhar(app, lado, "cheio"), pasta / f"icone-maskable-{lado}.png")
    for lado in (192, 512):
        _salvar(_logo_ea(lado, .92, "arredondado"), RAIZ / f"backend/marcas/ea-icone-{lado}.png")
        _salvar(_logo_ea(lado, .70, "cheio"), RAIZ / f"backend/marcas/ea-icone-maskable-{lado}.png")
    android = RAIZ / "apps/android/app/src"
    for app in ("painel", "central", "ea"):
        for densidade, lado in MIPMAPS.items():
            quadrado = _logo_ea(lado, .92, "arredondado") if app == "ea" else desenhar(app, lado, "arredondado")
            redondo = _logo_ea(lado, .78, "redondo") if app == "ea" else desenhar(app, lado, "redondo")
            _salvar(quadrado, android / app / "res" / f"mipmap-{densidade}" / "ic_launcher.png")
            _salvar(redondo, android / app / "res" / f"mipmap-{densidade}" / "ic_launcher_round.png")
        abertura = _logo_ea(768, .98, "transparente") if app == "ea" else desenhar(app, 512, "arredondado")
        _salvar(abertura, android / app / "res" / "drawable-nodpi" / "abertura.png")
    for densidade, lado in {"mdpi": 108, "hdpi": 162, "xhdpi": 216, "xxhdpi": 324, "xxxhdpi": 432}.items():
        _salvar(_logo_ea(lado, .60, "transparente"), android / "ea" / "res" / f"mipmap-{densidade}" / "ic_launcher_foreground.png")


if __name__ == "__main__":
    main()
