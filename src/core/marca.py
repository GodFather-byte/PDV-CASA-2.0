"""Marca exclusiva: o programa com a cara de um cliente (nome, logo, ícone e cores), no lugar da cara padrão.

Quem decide é a nuvem (`backend/marcas.py`, escolhida na central). O caixa guarda a cópia numa pasta ao lado do banco porque a
cor entra na tela antes de o banco abrir, e a loja sem internet continua com a cara dela.

Só muda o que se vê. Edição, licença, pasta dos dados, atualização e regras de venda continuam com o nome técnico do programa
(`edicao.atual()`): trocar aquilo faria o caixa procurar os dados em outro lugar.
"""
from __future__ import annotations

import base64
import binascii
import json
import logging
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from src.core import edicao

log = logging.getLogger("pdv.marca")
ARQUIVO = "marca.json"
LIMITE_DESENHO = 600 * 1024
LIMITE_PIXELS = 1024
COR = re.compile(r"#[0-9a-fA-F]{6}")
MODOS = ("escuro", "claro")


@dataclass(frozen=True)
class Marca:
    chave: str
    digital: str
    nome: str
    curto: str
    frase: str
    tema: dict                          # {"escuro": {"acao": "#f2b81c", ...}, "claro": {...}}: src/ui_qt/tema.py
    caixa: dict                         # idem para a tela de venda: src/ui_qt/painel_mesas.py
    pasta: Path

    @property
    def logo(self) -> str:
        return str(self.pasta / "logo.png")

    @property
    def icone(self) -> str:
        return str(self.pasta / "icone.png")


_memoria: dict = {"marca": None, "lida": False, "sinal": None}


def pasta() -> Path:
    from src.database.conexao import caminho_local
    return Path(caminho_local()).resolve().parent / "marca"


def _sinal() -> tuple | None:
    """Muda quando o arquivo muda: a sincronização pode rodar em outro processo (--sync)."""
    try:
        estado = (pasta() / ARQUIVO).stat()
        return estado.st_mtime_ns, estado.st_size
    except OSError:
        return None


def _cores(bloco) -> dict:
    """Só cor de verdade entra na folha de estilo; o que vier estranho fica com a cor padrão."""
    limpo = {}
    for modo in MODOS:
        parte = bloco.get(modo) if isinstance(bloco, dict) else None
        limpo[modo] = {str(k): v.lower() for k, v in parte.items() if isinstance(v, str) and COR.fullmatch(v)} \
            if isinstance(parte, dict) else {}
    return limpo


def _texto(valor, limite: int) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[<>\x00-\x1f]", " ", str(valor or ""))).strip()[:limite]


def _ler() -> Marca | None:
    onde = pasta()
    try:
        dados = json.loads((onde / ARQUIVO).read_text(encoding="utf-8"))
        marca = Marca(_texto(dados["chave"], 40), _texto(dados["digital"], 40), _texto(dados["nome"], 40),
                      _texto(dados.get("curto"), 16), _texto(dados.get("frase"), 60), _cores(dados.get("tema")),
                      _cores(dados.get("caixa")), onde)
        return marca if marca.nome and Path(marca.logo).is_file() else None
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return None


def atual() -> Marca | None:
    """A marca exclusiva desta loja, ou None (cara padrão). Lida uma vez; `mudou()` diz quando reler."""
    if not _memoria["lida"]:
        recarregar()
    return _memoria["marca"]


def recarregar() -> Marca | None:
    _memoria.update(sinal=_sinal(), marca=_ler(), lida=True)
    return _memoria["marca"]


def mudou() -> bool:
    """A nuvem trocou a marca desde a última leitura? Só olha a data do arquivo: serve para perguntar a toda hora."""
    return _memoria["lida"] and _sinal() != _memoria["sinal"]


def nome() -> str:
    """O nome do programa nas janelas: o da marca do cliente ou o da edição."""
    marca = atual()
    return marca.nome if marca is not None else edicao.atual().nome


def cores(parte: str, modo: str) -> dict:
    """As cores que a marca troca em `parte` ("tema" ou "caixa"); vazio quando não há marca."""
    marca = atual()
    return dict(getattr(marca, parte).get(modo) or {}) if marca is not None else {}


def assinatura() -> str:
    """Identifica a cara em uso, para a tela saber que precisa se repintar."""
    marca = atual()
    return marca.digital if marca is not None else ""


# ------------------------------------------------------------------ o que vem da nuvem
def para_envio() -> dict:
    """Vai em todo envio do painel: a nuvem responde só quando a marca da loja não é esta."""
    recarregar() if mudou() else atual()
    return {"marca": assinatura()}


def _desenho(texto) -> bytes | None:
    """PNG de verdade, de tamanho razoável. Nada que venha da rede vai para o disco sem passar por aqui."""
    try:
        bruto = base64.b64decode(str(texto or ""), validate=True)
    except (binascii.Error, ValueError):
        return None
    if not bruto.startswith(b"\x89PNG\r\n\x1a\n") or len(bruto) > LIMITE_DESENHO or len(bruto) < 33:
        return None
    largura, altura = int.from_bytes(bruto[16:20], "big"), int.from_bytes(bruto[20:24], "big")
    return bruto if 0 < largura <= LIMITE_PIXELS and 0 < altura <= LIMITE_PIXELS else None


def anotar_resposta(dados: dict) -> bool:
    """Guarda (ou tira) a marca que veio na resposta do envio. Devolve True quando mudou. Resposta sem a chave não mexe."""
    if not isinstance(dados, dict) or "marca" not in dados:
        return False
    bloco = dados["marca"]
    if bloco is None:
        return apagar()
    if not isinstance(bloco, dict):
        return False
    logo, icone = _desenho(bloco.get("logo")), _desenho(bloco.get("icone"))
    if logo is None or not _texto(bloco.get("nome"), 40) or not _texto(bloco.get("digital"), 40):
        log.warning("Marca recebida com defeito: o caixa continua com a cara que tem.")
        return False
    guardado = {"chave": _texto(bloco.get("chave"), 40), "digital": _texto(bloco["digital"], 40),
                "nome": _texto(bloco["nome"], 40), "curto": _texto(bloco.get("curto"), 16),
                "frase": _texto(bloco.get("frase"), 60), "tema": _cores(bloco.get("tema")),
                "caixa": _cores(bloco.get("caixa"))}
    destino = pasta()
    try:
        destino.mkdir(parents=True, exist_ok=True)
        _gravar(destino / "logo.png", logo)
        _gravar(destino / "icone.png", icone or logo)
        # O .json por último: enquanto ele não muda, a cara antiga continua inteira.
        _gravar(destino / ARQUIVO, json.dumps(guardado, ensure_ascii=False).encode("utf-8"))
    except OSError:
        log.exception("Não deu para guardar a marca exclusiva.")
        return False
    return True


def _gravar(alvo: Path, dados: bytes) -> None:
    with tempfile.NamedTemporaryFile(dir=alvo.parent, suffix=".tmp", delete=False) as arquivo:
        arquivo.write(dados)
    try:
        os.replace(arquivo.name, alvo)
    except OSError:
        os.unlink(arquivo.name)
        raise


def apagar() -> bool:
    destino = pasta()
    if not destino.is_dir():
        return False
    shutil.rmtree(destino, ignore_errors=True)
    return True
