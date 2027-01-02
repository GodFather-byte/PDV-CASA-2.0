"""O logotipo da loja: a cópia do cupom (BMP pequeno, fundo branco) e a da tela (grande, com a transparência que tiver).

A da tela mora no banco (`loja_imagens`): entra no backup, vai junto quando a loja troca de computador e chega ao caixa adicional,
que não enxerga os arquivos do principal. O arquivo do cupom é refeito a partir dela quando some (`cuidar_da_logo`).
"""
from __future__ import annotations

import hashlib
import io
import os
import tempfile
import warnings
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.core import formatacao as fmt
from src.core.cores_da_casa import Cor, da_logo, medir
from src.core.erros import ErroNegocio
from src.database.conexao import RAIZ

LIMITE_BYTES = 5 * 1024 * 1024
LIMITE_PIXELS = 16_000_000
DIMENSOES = (384, 192)
LADO_DA_TELA, LADO_MENOR = 900, 384       # diminui até caber em LIMITE_NO_BANCO
LIMITE_NO_BANCO = 700 * 1024
FORMATOS = ("PNG", "JPEG", "BMP")
CHAVE_LOGO = "logo"


def _abrir(origem):
    """A imagem inteira, em RGBA, de um caminho ou dos bytes dela. Tudo que chega de fora passa por estes limites."""
    try:
        from PIL import Image, ImageOps
    except ImportError:
        raise ErroNegocio("Instale as dependências do PDV para configurar o logotipo (Pillow).") from None
    try:
        if isinstance(origem, (bytes, bytearray, memoryview)):
            dados = bytes(origem)
        else:
            with open(origem, "rb") as arquivo:
                dados = arquivo.read(LIMITE_BYTES + 1)
        if len(dados) > LIMITE_BYTES:
            raise ErroNegocio("O logotipo deve ter no máximo 5 MiB.")
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(dados), formats=FORMATOS) as imagem:
                if imagem.width * imagem.height > LIMITE_PIXELS:
                    raise ErroNegocio("O logotipo deve ter no máximo 16 milhões de pixels.")
                imagem.load()
                return ImageOps.exif_transpose(imagem).convert("RGBA")
    except ErroNegocio:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise ErroNegocio("Não foi possível abrir o logotipo. Escolha uma imagem PNG, JPG/JPEG ou BMP válida.") from None


def _imagem(origem, fundo: str = "white"):
    """No tamanho do cupom e sem transparência: sobre branco, que é a cor do papel."""
    rgba = _abrir(origem)                                  # primeiro: sem o Pillow, é aqui que vira mensagem
    from PIL import Image
    rgba.thumbnail(DIMENSOES, Image.Resampling.LANCZOS)
    chapada = Image.new("RGB", rgba.size, fundo)
    chapada.paste(rgba, mask=rgba.getchannel("A"))
    return chapada


def importar_logotipo(origem, banco) -> str:
    """Cópia normalizada e imutável junto aos dados, independente do arquivo original."""
    imagem = _imagem(origem)
    saida = io.BytesIO()
    imagem.save(saida, format="BMP")
    dados = saida.getvalue()
    raiz = Path(banco.caminho).resolve().parent if banco.caminho != ":memory:" else RAIZ
    destino = raiz / "identidade"
    temporario = None
    try:
        destino.mkdir(parents=True, exist_ok=True)
        alvo = destino / (hashlib.sha256(dados).hexdigest() + ".bmp")
        with tempfile.NamedTemporaryFile(dir=destino, suffix=".tmp", delete=False) as arquivo:
            temporario = arquivo.name
            arquivo.write(dados)
        os.replace(temporario, alvo)
        return str(alvo)
    except OSError:
        raise ErroNegocio("Não foi possível guardar o logotipo na pasta de dados. Verifique as permissões.") from None
    finally:
        if temporario and os.path.exists(temporario):
            os.unlink(temporario)


def preview_logotipo(caminho, tamanho=(160, 72)) -> bytes | None:
    """PNG para a interface Qt; arquivo ausente, inválido ou suporte indisponível mantém a identidade textual."""
    if not caminho:
        return None
    try:
        imagem = _imagem(caminho)
        imagem.thumbnail(tamanho)
        saida = io.BytesIO()
        imagem.save(saida, format="PNG")
        return saida.getvalue()
    except ErroNegocio:
        return None


# ------------------------------------------------------------------ a logo da tela
@dataclass(frozen=True)
class Logo:
    """A logo pronta para a tela e o que a tela precisa saber para não a deixar solta num fundo que não combina."""
    png: bytes
    digital: str
    fundo: str                          # "" recortada (transparente), "#rrggbb" fundo liso, "foto" quando não há fundo
    clara: bool                         # o desenho é claro: some no branco
    cor: Cor
    apoio: Cor | None

    def fundo_escuro(self, limite: float = 0.27) -> bool:
        """Fundo liso quase preto: no visual escuro a logo se funde com a tela, sem moldura."""
        return self.fundo.startswith("#") and medir(*_partes(self.fundo))[0] < limite


def _partes(cor: str) -> tuple[int, int, int]:
    return int(cor[1:3], 16), int(cor[3:5], 16), int(cor[5:7], 16)


def _distancia(a, b) -> int:
    return max(abs(x - y) for x, y in zip(a, b))


def _fundo(miniatura) -> str:
    """O que há em volta do desenho, olhando a borda da imagem."""
    largura, altura = miniatura.size
    ponto = miniatura.getpixel
    borda = [ponto((x, y)) for x in range(largura) for y in (0, altura - 1)] + \
            [ponto((x, y)) for y in range(altura) for x in (0, largura - 1)]
    if sum(1 for p in borda if p[3] < 60) >= 0.6 * len(borda):
        return ""
    cheios = [p[:3] for p in borda if p[3] >= 60]
    meio = tuple(sorted(p[i] for p in cheios)[len(cheios) // 2] for i in range(3))
    if sum(1 for p in cheios if _distancia(p, meio) <= 30) >= 0.8 * len(cheios):
        return "#%02x%02x%02x" % meio
    return "foto"


def _aparar(rgba, fundo: str):
    """Tira a sobra lisa em volta do desenho: muita logo vem com o desenho pequeno no meio de um quadrado branco."""
    from PIL import Image, ImageChops
    if fundo == "foto":
        return rgba
    if fundo:
        diferenca = ImageChops.difference(rgba.convert("RGB"), Image.new("RGB", rgba.size, fundo)).convert("L")
    else:
        diferenca = rgba.getchannel("A")
    caixa = diferenca.point(lambda v: 255 if v > 28 else 0).getbbox()
    if caixa is None:
        return rgba
    folga = round(0.03 * max(rgba.size))
    return rgba.crop((max(0, caixa[0] - folga), max(0, caixa[1] - folga),
                      min(rgba.width, caixa[2] + folga), min(rgba.height, caixa[3] + folga)))


def _miniatura(rgba, lado: int = 96):
    from PIL import Image
    pequena = rgba.copy()
    pequena.thumbnail((lado, lado), Image.Resampling.LANCZOS)
    return pequena


def preparar_para_tela(origem) -> bytes:
    """O PNG que vai para o banco: aparado, no maior tamanho que cabe no limite, sem os dados que o celular grava na foto."""
    inteira = _abrir(origem)
    from PIL import Image
    inteira = _aparar(inteira, _fundo(_miniatura(inteira)))
    lado = LADO_DA_TELA
    while True:
        copia = inteira.copy()
        copia.thumbnail((lado, lado), Image.Resampling.LANCZOS)
        saida = io.BytesIO()
        copia.save(saida, format="PNG")
        if saida.tell() <= LIMITE_NO_BANCO or lado == LADO_MENOR:
            return saida.getvalue()
        # Já no tamanho que deve caber: gravar PNG é o que mais demora aqui, e o computador da loja pode ser antigo.
        lado = max(LADO_MENOR, int(lado * min(0.92, 0.94 * (LIMITE_NO_BANCO / saida.tell()) ** 0.5)))


@lru_cache(maxsize=2)
def miniatura(png: bytes) -> bytes:
    """Poucos KB, para mostrar na retaguarda qual logo está valendo. Guardada: o espelho da loja é montado a toda hora."""
    pequena = _miniatura(_abrir(png), 160)
    saida = io.BytesIO()
    pequena.quantize(96, method=2).save(saida, format="PNG", optimize=True)        # 2: o que aceita transparência
    return saida.getvalue()


def analisar(png: bytes) -> Logo:
    """As cores da logo e o que há em volta dela. Olha uma miniatura: poucos milhares de pontos, em qualquer computador."""
    pequena = _miniatura(_abrir(png))
    fundo = _fundo(pequena)
    bruto = pequena.tobytes()
    contas: dict = {}
    for i in range(0, len(bruto), 4):
        if bruto[i + 3] >= 128:
            cor = (bruto[i] & 0xF8, bruto[i + 1] & 0xF8, bruto[i + 2] & 0xF8)
            contas[cor] = contas.get(cor, 0) + 1
    meio = _partes(fundo) if fundo.startswith("#") else None
    desenho = [(n, medir(*cor)[0]) for cor, n in contas.items() if meio is None or _distancia(cor, meio) > 40]
    total = sum(n for n, _ in desenho)
    cor, apoio = da_logo([(n, cor) for cor, n in contas.items()])
    return Logo(png, hashlib.sha256(png).hexdigest()[:16], fundo,
                bool(total) and sum(n * claridade for n, claridade in desenho) / total > 0.6, cor, apoio)


_memoria: dict = {"chave": None, "logo": None}


def _caminho(banco) -> str:
    return (banco.valor("SELECT logotipo FROM loja WHERE id = 1") or "").strip()


def logo_da_loja(banco) -> Logo | None:
    """A logo cadastrada em Dados da loja, ou None. Só lê a imagem de novo quando ela muda."""
    caminho = _caminho(banco)
    if not caminho:
        return None
    # A do banco só vale para o arquivo que está no cadastro: uma versão antiga do programa troca um e não conhece o outro.
    sha = banco.valor("SELECT sha256 FROM loja_imagens WHERE chave = ? AND arquivo = ?", (CHAVE_LOGO, caminho)) or ""
    chave = (sha, caminho)
    if _memoria["chave"] != chave:
        logo = None
        try:
            guardada = banco.valor("SELECT imagem FROM loja_imagens WHERE chave = ?", (CHAVE_LOGO,)) if sha else None
            logo = analisar(bytes(guardada) if guardada else preparar_para_tela(caminho))
        except ErroNegocio:
            pass                                           # arquivo sumiu ou estragou: a tela fica com o nome da loja
        _memoria.update(chave=chave, logo=logo)
    return _memoria["logo"]


def guardar_logo(banco, origem, arquivo: str) -> None:
    """A cópia da tela, no banco. `origem` é o arquivo que a pessoa escolheu ou os bytes que vieram do celular dela; `arquivo`,
    o BMP do cupom feito da mesma imagem."""
    png = preparar_para_tela(origem)
    banco.executar("""INSERT INTO loja_imagens(chave, imagem, sha256, arquivo, atualizado_em) VALUES (?,?,?,?,?)
                      ON CONFLICT(chave) DO UPDATE SET imagem = excluded.imagem, sha256 = excluded.sha256,
                      arquivo = excluded.arquivo, atualizado_em = excluded.atualizado_em""",
                   (CHAVE_LOGO, png, hashlib.sha256(png).hexdigest(), arquivo, fmt.agora()))


def tirar_logo(banco) -> None:
    banco.executar("DELETE FROM loja_imagens WHERE chave = ?", (CHAVE_LOGO,))


def cuidar_da_logo(banco) -> None:
    """Ao abrir o programa: a logo que só existia em arquivo passa a morar no banco, e o arquivo do cupom que sumiu (banco
    levado para outro computador) é refeito. No caixa adicional o banco é do principal, e quem cuida é ele."""
    caminho = "" if getattr(banco, "remoto", False) else _caminho(banco)
    if not caminho:
        return
    guardada = banco.valor("SELECT imagem FROM loja_imagens WHERE chave = ? AND arquivo = ?", (CHAVE_LOGO, caminho))
    existe = Path(caminho).is_file()
    try:
        if guardada is None and existe:
            guardar_logo(banco, caminho, caminho)
        elif guardada is not None and not existe:
            novo = importar_logotipo(bytes(guardada), banco)
            banco.atualizar("loja", 1, {"logotipo": novo})
            banco.executar("UPDATE loja_imagens SET arquivo = ? WHERE chave = ?", (novo, CHAVE_LOGO))
    except ErroNegocio:
        pass                                               # imagem estragada: fica como está, sem logo na tela nem no cupom
