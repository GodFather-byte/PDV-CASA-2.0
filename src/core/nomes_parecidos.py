"""Achar o mesmo produto escrito de outro jeito: a dose e a garrafa dela, o item do cupom e o produto do cadastro.

Palavra que só diz o tipo ("cerveja", "lata", "garrafa") pesa pouco; marca e sabor decidem. Volume diferente é produto
diferente: lata de 269 ml não é lata de 350 ml.
"""
from __future__ import annotations

import difflib
import re
import unicodedata
from functools import lru_cache
from typing import Iterable, Mapping

_VOLUME = re.compile(r"(\d+(?:[.,]\d+)?)\s*(ML|LITROS?|LTS?|L|KG|G|GR|GRS)\b")
# Para a dose, o tipo da bebida e o jeito de servir não identificam nada.
_SEM_PESO = {"DOSE", "DOSES", "COMBO", "DE", "DO", "DA", "COM", "A", "O", "E", "OU", "SABOR", "SABORES", "GARRAFA", "GIN", "WHISKY",
             "WHISKEY", "WHISK", "VODKA", "LITRO", "UN", "ML", "PURO", "PURA", "TRADICIONAL"}
_DETALHES = {"PURO", "PURA", "TRADICIONAL"}
# Como os cupons abreviam.
_POR_EXTENSO = {
    "CERV": "CERVEJA", "CERVEJ": "CERVEJA", "REFRIG": "REFRIGERANTE", "REFRI": "REFRIGERANTE", "REF": "REFRIGERANTE", "LT": "LATA",
    "LTA": "LATA", "GF": "GARRAFA", "GFA": "GARRAFA", "GRF": "GARRAFA", "LN": "LONGNECK", "LONG": "LONGNECK", "ENERG": "ENERGETICO", "ENER": "ENERGETICO",
    "AG": "AGUA", "MIN": "MINERAL", "WHISK": "WHISKY", "WHISKEY": "WHISKY", "UISQUE": "WHISKY", "CHOC": "CHOCOLATE", "BISC": "BISCOITO",
    "SALG": "SALGADINHO", "CIG": "CIGARRO", "TRAD": "TRADICIONAL", "MAR": "MARACUJA", "MARAC": "MARACUJA", "MELANC": "MELANCIA",
    "MORANG": "MORANGO", "TROP": "TROPICAL", "PESS": "PESSEGO", "COCACOLA": "COCA", "RETORN": "RETORNAVEL"}
_JUNTAS = ((r"\bLONG\s+NECK\b", "LONGNECK"), (r"\bCOCA[\s-]*COLA\b", "COCA"), (r"\bRED\s*BULL\b", "REDBULL"), (r"\bS/\s*G(AS)?\b", "SEMGAS"),
           (r"\bJ\.?\s*W(ALKER)?\b", "JOHNNIE WALKER"), (r"\bC/\s*G(AS)?\b", "COMGAS"), (r"\bSEM\s+GAS\b", "SEMGAS"), (r"\bCOM\s+GAS\b", "COMGAS"))
_GENERICAS = {"CERVEJA", "REFRIGERANTE", "LATA", "GARRAFA", "LONGNECK", "ENERGETICO", "MINERAL", "WHISKY", "GIN", "VODKA", "CHOCOLATE",
              "BISCOITO", "SALGADINHO", "CIGARRO", "TRADICIONAL", "PET", "VIDRO", "PILSEN", "PURO", "PURA", "BEBIDA", "DRINK"}
# Lata e long neck da mesma marca são produtos diferentes. Só a lata dá para supor quando o cadastro não diz.
_RECIPIENTES = {"LATA", "GARRAFA", "LONGNECK", "PET", "RETORNAVEL", "BARRIL"}
_RUIDO = {"DE", "DO", "DA", "COM", "C", "UN", "UND", "UNID", "CX", "FD", "FARDO", "CAIXA", "PCT", "PACK", "PK", "E", "A", "O", "ML", "L"}


def sem_acento(texto: str) -> str:
    plano = unicodedata.normalize("NFKD", str(texto or ""))
    return "".join(c for c in plano if not unicodedata.combining(c)).upper().replace("'", "").replace("’", "")


@lru_cache(maxsize=4096)
def palavras(nome: str) -> tuple[str, ...]:
    """As palavras que identificam a bebida: sem o que está entre parênteses, sem o volume e sem "dose", "garrafa", "de"."""
    texto = re.sub(r"\(.*?(\)|$)", " ", sem_acento(nome))
    texto = re.sub(r"\d+(?:[.,]\d+)?\s*(ML|LITROS?|LTS?|L)\b", " ", texto)
    return tuple(p for p in re.findall(r"[A-Z0-9]+", texto) if p not in _SEM_PESO and len(p) > 1)


@lru_cache(maxsize=32768)
def _mesma(a: str, b: str) -> bool:
    """ETERNETY e ETERNITY são a mesma; palavra curta ou de tamanho bem diferente tem de ser igual."""
    return a == b or (min(len(a), len(b)) >= 4 and abs(len(a) - len(b)) <= 2
                      and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)


def semelhanca(dose: str, garrafa: str) -> float:
    """1 quando todas as palavras da dose estão na garrafa; cada palavra a mais da garrafa tira um pouco."""
    d, g = palavras(dose), palavras(garrafa)
    if not d or not g:
        return 0.0
    achadas = sum(any(_mesma(x, y) for y in g) for x in d)
    detalhe = set(sem_acento(dose).split()) & set(sem_acento(garrafa).split()) & _DETALHES      # puro com puro
    return achadas / len(d) - 0.15 * sum(not any(_mesma(x, y) for x in d) for y in g) + (0.05 if detalhe else 0)


# ---------------------------------------------------------------- item do cupom x produto do cadastro
def volume(nome: str) -> tuple[float, str] | None:
    """(350.0, 'ML') ou (37.0, 'G'), lido do nome; litro vira ml e quilo vira grama. '12X350ML' é 350 ml."""
    achado = _VOLUME.search(re.sub(r"\b\d{1,3}\s*X\s*(?=\d)", " ", sem_acento(nome)))
    if not achado:
        return None
    valor, medida = float(achado.group(1).replace(",", ".")), achado.group(2)
    if medida in ("KG",) or medida.startswith("L"):
        valor *= 1000
    return valor, "G" if medida in ("KG", "G", "GR", "GRS") else "ML"


@lru_cache(maxsize=8192)
def _marcas(nome: str) -> tuple[tuple[str, float], ...]:
    """As palavras do nome com o peso de cada uma: marca e sabor 1, tipo de produto 0,1."""
    texto = re.sub(r"\b\d{1,3}\s*X\s*(?=\d)", " ", sem_acento(nome))
    texto = _VOLUME.sub(" ", texto)
    for padrao, junta in _JUNTAS:
        texto = re.sub(padrao, junta, texto)
    texto = re.sub(r"\b(?:C/|CX|FD|PACK|PCT)\s*\d{1,3}\b|\b\d{1,3}\s*(?:UN|UND|UNID)\b", " ", texto)
    saida: dict[str, float] = {}
    for p in re.findall(r"[A-Z0-9]+", texto):
        p = _POR_EXTENSO.get(p, p)
        if p in _RUIDO or len(p) < 2:
            continue
        saida[p] = 0.1 if p in _GENERICAS else 1.0
    return tuple(saida.items())


def _casa(a: str, b: str) -> bool:
    """Igual, com erro de digitação ou abreviada: HEINEK é HEINEKEN."""
    curta, longa = sorted((a, b), key=len)
    return _mesma(a, b) or (len(curta) >= 4 and longa.startswith(curta))


def mesmo_produto(nota: str, cadastro: str) -> float:
    """0 a 1: quanto o item do cupom parece ser este produto."""
    a, b = _marcas(nota), _marcas(cadastro)
    if not a or not b:
        return 0.0
    total = sum(p for _, p in a) + sum(p for _, p in b)
    casado = sum(p for x, p in a if any(_casa(x, y) for y, _ in b)) + sum(p for y, p in b if any(_casa(x, y) for x, _ in a))
    nota_final = casado / total
    va, vb = volume(nota), volume(cadastro)
    if va and vb:
        if va[1] != vb[1] or abs(va[0] - vb[0]) > 0.02 * max(va[0], vb[0]):
            return round(nota_final * 0.5, 3)
    elif va or vb:
        nota_final *= 0.95
    ra, rb = ({p for p, _ in m} & _RECIPIENTES for m in (a, b))
    if ra and rb and not ra & rb:
        nota_final *= 0.6
    elif (ra | rb) - {"LATA"} and ra != rb:
        nota_final *= 0.9
    return round(nota_final, 3)


CERTEZA = 0.9               # a partir daqui o sistema já deixa marcado
PALPITE = 0.45              # daqui para baixo nem sugere


def candidatos(nota: str, cadastro: Mapping[int, str] | Iterable[tuple[int, str]], limite: int = 5) -> list[tuple[int, float]]:
    """Os produtos mais parecidos com o item: [(id, nota)], do melhor para o pior."""
    pares = cadastro.items() if isinstance(cadastro, Mapping) else cadastro
    notas = [(ident, mesmo_produto(nota, nome)) for ident, nome in pares]
    return sorted((p for p in notas if p[1] >= PALPITE), key=lambda p: (-p[1], p[0]))[:limite]
