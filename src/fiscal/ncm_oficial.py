"""Tabela oficial de NCM dentro do programa: confere se um código existe e procura código pela descrição.

Os dados ficam em `ncm_oficial_dados.py` (gerado por `tools/atualizar_ncm.py` a partir do Siscomex). A tabela só é
aberta quando alguém consulta. A busca é por palavras: serve para o copiloto e para a tela acharem candidatos; quem
decide o NCM de um produto continua sendo o contador da loja.
"""
from __future__ import annotations

import base64
import re
import unicodedata
import zlib
from functools import lru_cache

PALAVRAS_VAZIAS = {"de", "da", "do", "das", "dos", "e", "ou", "em", "com", "para", "por", "a", "o", "as", "os", "un",
                   "kg", "ml", "lt", "g", "l"}


def _sem_acento(texto: str) -> str:
    return unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()


def _palavras(texto: str) -> list[str]:
    return [p for p in re.findall(r"[a-z]{2,}", _sem_acento(texto)) if p not in PALAVRAS_VAZIAS]


def _raiz(palavra: str) -> str:
    """Tira o plural simples: 'cervejas' e 'cerveja' viram a mesma coisa."""
    for fim, troca in (("oes", "ao"), ("aes", "ao"), ("ais", "al"), ("eis", "el"), ("res", "r"), ("zes", "z"),
                       ("ns", "m"), ("s", "")):
        if palavra.endswith(fim) and len(palavra) - len(fim) >= 3:
            return palavra[:-len(fim)] + troca
    return palavra


@lru_cache(maxsize=1)
def tabela() -> dict[str, str]:
    from src.fiscal.ncm_oficial_dados import PACOTE
    texto = zlib.decompress(base64.b64decode(PACOTE)).decode("utf-8")
    return dict(linha.split("\t", 1) for linha in texto.split("\n") if "\t" in linha)


@lru_cache(maxsize=1)
def _indice() -> list[tuple[str, str, frozenset]]:
    return [(codigo, descricao, frozenset(_raiz(p) for p in _palavras(descricao)))
            for codigo, descricao in tabela().items()]


def vigencia() -> str:
    from src.fiscal.ncm_oficial_dados import ATO, VIGENCIA
    return f"{VIGENCIA} ({ATO})"


def limpar(ncm) -> str:
    return "".join(c for c in str(ncm or "") if c.isdigit())


def existe(ncm) -> bool:
    return limpar(ncm) in tabela()


def descricao(ncm) -> str:
    return tabela().get(limpar(ncm), "")


def buscar(texto: str, limite: int = 15) -> list[dict]:
    """Códigos cuja descrição tem as palavras do texto (ou que começam pelos números informados), melhores primeiro."""
    limite = max(1, min(int(limite or 15), 40))
    numeros = limpar(texto)
    if len(numeros) >= 4 and not _palavras(texto):
        achados = [(c, d) for c, d in tabela().items() if c.startswith(numeros)][:limite]
        return [{"ncm": c, "descricao": d} for c, d in achados]
    procurado = {_raiz(p) for p in _palavras(texto)}
    if not procurado:
        return []
    pontuados = []
    for codigo, desc, palavras in _indice():
        iguais = len(procurado & palavras)
        if iguais:
            # mais palavras achadas primeiro; no empate, a descrição mais curta (mais específica do que foi pedido)
            pontuados.append((-iguais, len(desc), codigo, desc))
    pontuados.sort()
    return [{"ncm": c, "descricao": d} for _, _, c, d in pontuados[:limite]]
