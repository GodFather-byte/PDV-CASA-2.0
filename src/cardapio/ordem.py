"""Ordem das categorias do cardápio do Will Restaurante.

O nome cadastrado não muda. Só a posição: lanches e combos no topo, o resto da comida,
depois bebidas, e por último Diversos e o que não é comida nem bebida. Dentro da mesma
faixa, a ordem é alfabética, para um nome personalizado não pular de lugar.
"""
from __future__ import annotations

_SEM_ACENTO = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüç", "aaaaaeeeeiiiiooooouuuuc")

# A primeira faixa que casar ganha. "Combo bebida" fica com os combos, não com as bebidas.
_FAIXAS = (
    (0, ("lanche", "sanduich")),
    (1, ("combo",)),
    (2, ("hamburgu", "hamburger", "burger", "pizza", "porc", "prato", "salgad", "pastel", "esfiha",
         "batata", "frita", "petisco", "entrada", "acompanh", "sobremes", "doce", "acai", "sorvete",
         "comida", "refeic", "marmit", "cachorro", "hotdog", "wrap", "tapioca", "crepe", "massa",
         "sushi", "temaki", "yakisoba", "churras", "espeto")),
    (3, ("bebida", "drink", "suco", "refriger", "refri", "cervej", "chopp", "chope", "vinho", "agua",
         "whisky", "whiskey", "dose", "caipir", "cachaca", "energet", "milkshake", "milk", "shake",
         "cafe", "cha")),
    (4, ("diverso", "geral", "outro")),
)


def _texto(nome: str) -> str:
    return " ".join((nome or "").strip().lower().translate(_SEM_ACENTO).split())


def _casa(texto: str, trecho: str) -> bool:
    """Trecho curto só vale como palavra, para 'cha' não pegar 'chapa'."""
    if len(trecho) >= 4:
        return trecho in texto
    return f" {trecho} " in f" {texto} "


def faixa(nome: str) -> int:
    """0 lanches, 1 combos, 2 outra comida, 3 bebidas, 4 diversos/geral, 5 o resto."""
    texto = _texto(nome)
    if not texto:
        return 5
    for posto, trechos in _FAIXAS:
        if any(_casa(texto, trecho) for trecho in trechos):
            return posto
    return 5


def chave_categoria(nome: str) -> tuple:
    """Chave de ordenação: a faixa e, dentro dela, o nome sem acento."""
    return (faixa(nome), _texto(nome), nome or "")


def ordenar_nomes(nomes: list[str]) -> list[str]:
    return sorted(nomes, key=chave_categoria)


def ordenar_grupos(grupos: list[dict]) -> list[dict]:
    """Grupos e, dentro de cada um, os subgrupos. Os produtos ficam na ordem em que o caixa mandou."""
    saida = []
    for grupo in sorted(grupos, key=lambda g: chave_categoria(g.get("nome") or "")):
        copia = dict(grupo)
        if copia.get("subgrupos"):
            copia["subgrupos"] = sorted(copia["subgrupos"], key=lambda s: chave_categoria(s.get("nome") or ""))
        saida.append(copia)
    return saida
