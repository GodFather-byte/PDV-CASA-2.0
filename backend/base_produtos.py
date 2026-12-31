"""Base de produtos por código de barras, feita do que as lojas já cadastraram.

Quem cadastra um produto novo no caixa passa o leitor e recebe o nome, o grupo e o NCM que as outras lojas usam para aquele
código. Só isso: preço, custo, estoque e de qual loja veio nunca saem daqui. Vale o nome mais usado; no empate, o mais
completo.

Não há tabela própria: a base é lida dos espelhos que os caixas já mandam (`retaguarda_espelhos`) e fica dez minutos na
memória. Só entra código de barras de verdade (dígito verificador certo e fora da faixa 2, que cada loja imprime).
"""
from __future__ import annotations

import re
import threading
import time
from collections import Counter

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from sqlalchemy.orm import Session

from backend.database import get_db

VALIDADE_SEG = 600
GTIN = re.compile(r"\d{8}|\d{12,14}")
_base: dict = {"em": 0.0, "produtos": {}}
_trava = threading.Lock()


def limpar(codigo) -> str:
    """O código na forma única de 14 números, se for um GTIN de verdade; senão, vazio. O mesmo produto pode estar com 12
    números numa loja (UPC) e com o zero na frente em outra: aqui vira o mesmo."""
    numeros = re.sub(r"\D", "", str(codigo or ""))
    if not GTIN.fullmatch(numeros) or not numeros.strip("0"):
        return ""
    corpo, digito = numeros[:-1], int(numeros[-1])
    soma = sum(int(n) * (3 if i % 2 == 0 else 1) for i, n in enumerate(reversed(corpo)))
    if (10 - soma % 10) % 10 != digito:
        return ""
    unico = numeros.zfill(14)
    # Faixas de uso interno (balança, etiqueta da loja): 2, 02 e 04; no código curto de 8, 0 e 2.
    da_loja = numeros[0] in "02" if len(numeros) == 8 else unico[0] == "0" and re.match(r"2|02|04", unico[1:])
    return "" if da_loja else unico


def _nome(valor) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[<>\x00-\x1f]", " ", str(valor or ""))).strip().upper()[:50]


def montar(db: Session) -> dict:
    """{código: {"nome", "grupo", "ncm", "lojas"}} com o que está nos espelhos das lojas."""
    from backend import retaguarda
    nomes: dict[str, Counter] = {}
    grupos: dict[str, Counter] = {}
    ncms: dict[str, Counter] = {}
    lojas = [c for (c,) in db.query(retaguarda.RetaguardaEspelho.chave_loja).filter_by(secao="cadastro:produtos")]
    for loja in lojas:
        dados, _ = retaguarda.secao(db, loja, "cadastro:produtos")
        subgrupos, _ = retaguarda.secao(db, loja, "cadastro:subgrupos")
        campos = (dados or {}).get("campos") or []
        if not {"nome", "cbarra"} <= set(campos):
            continue
        nome_do_grupo = {}
        campos_sub = (subgrupos or {}).get("campos") or []
        if {"id", "nome"} <= set(campos_sub):
            i, n = campos_sub.index("id"), campos_sub.index("nome")
            nome_do_grupo = {l[i]: l[n] for l in subgrupos.get("linhas") or []}
        for linha in dados.get("linhas") or []:
            p = dict(zip(campos, linha))
            codigo, nome = limpar(p.get("cbarra")), _nome(p.get("nome"))
            if not codigo or len(nome) < 3 or not p.get("ativo", 1):
                continue
            nomes.setdefault(codigo, Counter())[nome] += 1
            grupo = _nome(nome_do_grupo.get(p.get("subgrupo_id")))
            if grupo:
                grupos.setdefault(codigo, Counter())[grupo] += 1
            ncm = re.sub(r"\D", "", str(p.get("ncm") or ""))
            if len(ncm) == 8:
                ncms.setdefault(codigo, Counter())[ncm] += 1

    def maior(contagem: Counter | None) -> str:
        return max(contagem.items(), key=lambda x: (x[1], len(x[0]), x[0]))[0] if contagem else ""

    return {codigo: {"nome": maior(c), "grupo": maior(grupos.get(codigo)), "ncm": maior(ncms.get(codigo)),
                     "lojas": sum(c.values())} for codigo, c in nomes.items()}


def esquecer() -> None:
    _base.update(em=0.0, produtos={})


def achar(db: Session, codigo) -> dict | None:
    limpo = limpar(codigo)
    if not limpo:
        return None
    with _trava:                                    # dois caixas juntos não montam a base duas vezes
        if time.monotonic() - _base["em"] > VALIDADE_SEG or not _base["em"]:
            _base.update(produtos=montar(db), em=time.monotonic())
        return _base["produtos"].get(limpo)


def responder(db: Session, codigo: str) -> dict:
    achado = achar(db, codigo[:20])
    if achado is None:
        raise HTTPException(status_code=404, detail="Nenhuma loja cadastrou este código ainda.")
    return {c: achado[c] for c in ("nome", "grupo", "ncm")}


def instalar(app: FastAPI, autenticar) -> APIRouter:
    """A rota do caixa. A da retaguarda (dono e fornecedor) está em backend/retaguarda.py, junto das outras de lá."""
    router = APIRouter(tags=["produtos"])

    @router.get("/v1/produtos/barras/{codigo}")
    def do_caixa(codigo: str, _=Depends(autenticar), db: Session = Depends(get_db)):
        return responder(db, codigo)

    app.include_router(router)
    return router
