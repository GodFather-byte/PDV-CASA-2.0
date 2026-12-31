"""O que mudou em cada versão, para o painel do dono e para a central. Os textos são os de src/core/novidades.py, os mesmos que o
caixa mostra depois de atualizar; aqui não se escreve nada."""
from __future__ import annotations

from collections import Counter

from fastapi import APIRouter, Depends, Query

from src.core import novidades
from src.versao import chave, valida


def do_caixa(edicao: str, ate: str) -> list[dict]:
    """O que o caixa do dono já tem ou está para receber (`ate` é a versão instalada ou a que já baixou): versão que ainda não
    chegou à loja não aparece."""
    return novidades.como_dados(novidades.historico(ate, edicao, "caixa")) if valida(ate) else []


def na_central(versao: str, edicao: str) -> list[dict]:
    return [{"titulo": i.titulo, "texto": i.texto} for i in novidades.itens(versao, edicao, "caixa")]


def quantos_em(lojas: list[dict]) -> dict[str, dict]:
    """Por edição: quantos caixas falam com a nuvem e quantos estão em cada versão."""
    saida: dict[str, dict] = {}
    for caixa in lojas:
        if not valida(caixa.get("versao") or ""):
            continue
        dados = saida.setdefault(caixa["edicao"] or "willpdv", {"total": 0, "versoes": Counter()})
        dados["total"] += 1
        dados["versoes"][caixa["versao"]] += 1
    return {e: {"total": d["total"], "versoes": dict(sorted(d["versoes"].items(), key=lambda x: chave(x[0]), reverse=True))}
            for e, d in saida.items()}


def instalar(app) -> None:
    from backend.painel import PainelSessao, sessao_do_dono
    router = APIRouter()

    @router.get("/v1/painel/novidades")
    def do_dono(edicao: str = Query("willpdv", max_length=20), ate: str = Query("", max_length=20),
                _: PainelSessao = Depends(sessao_do_dono)):
        ultima = novidades.VERSOES[0].versao
        return {"painel": novidades.como_dados(novidades.historico(ultima, edicao, "painel")), "caixa": do_caixa(edicao, ate)}

    app.include_router(router)
