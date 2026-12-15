"""Cardápio lido pela IA (PDF ou foto): vira a prévia da importação de produtos e, depois de importado, os adicionais.

A leitura é da nuvem (`src/sync/ia.py`); aqui nada fala com a rede. O lojista confere tudo na prévia antes de gravar.
"""
from __future__ import annotations

from uuid import uuid4

from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.core import formatacao as fmt

NOME_GRUPO = "Adicionais"
POR_GRUPO = 20                      # limite de opções por grupo no cadastro de adicionais
MAX_GRUPOS = 12


def tabela(cardapio: dict) -> list[dict]:
    """Produtos da IA no formato da planilha de importação, com a descrição e a marca da cozinha."""
    linhas = []
    for n, p in enumerate(cardapio.get("produtos") or [], start=1):
        linha = {"_linha": n, "nome": str(p["nome"])[:50], "preco": fmt.fmt_num(int(p.get("preco_cent") or 0)),
                 "grupo": str(p.get("grupo") or "")}
        if p.get("descricao"):
            linha["descricao_cardapio"] = str(p["descricao"])
        if p.get("cozinha"):
            linha["cozinha"] = "S"
        linhas.append(linha)
    return linhas


def _grupos(opcoes: list[dict]) -> list[dict]:
    partes = [opcoes[i:i + POR_GRUPO] for i in range(0, len(opcoes), POR_GRUPO)][:MAX_GRUPOS]
    return [{"id": str(uuid4()), "nome": NOME_GRUPO if n == 0 else f"{NOME_GRUPO} {n + 1}", "minimo": 0,
             "maximo": len(parte), "opcoes": [{"id": str(uuid4()), "nome": o["nome"], "preco_cent": o["preco_cent"]}
                                              for o in parte]} for n, parte in enumerate(partes)]


def adicionais_de(linha, adicionais: list[dict]) -> list[dict]:
    """Os adicionais que valem para a linha: os do grupo dela; adicional sem grupo vale para o que é da cozinha."""
    grupo, saida, vistos = (linha.grupo or "").casefold(), [], set()
    for a in adicionais:
        nome = " ".join(str(a.get("nome") or "").split())[:60]
        onde = [str(g).casefold() for g in a.get("grupos") or []]
        if not nome or nome.casefold() in vistos or not (grupo in onde if onde else linha.cozinha):
            continue
        try:
            preco = int(a.get("preco_cent") or 0)
        except (TypeError, ValueError):
            continue
        if not 0 <= preco <= 10_000_000:
            continue
        vistos.add(nome.casefold())
        saida.append({"nome": nome, "preco_cent": preco})
    return saida


def quantos_recebem(previa, adicionais: list[dict]) -> int:
    return sum(1 for l in previa.importaveis if adicionais_de(l, adicionais))


def aplicar_adicionais(banco, previa, ids: dict, adicionais: list[dict], operador_id=None) -> int:
    """Grava os adicionais nos produtos importados. Produto que já tem adicionais cadastrados fica como está.
    Devolve quantos produtos receberam."""
    opcoes, feitos = OpcoesProdutoController(banco), 0
    for linha in previa.importaveis:
        produto_id = ids.get(linha.linha)
        validos = adicionais_de(linha, adicionais)
        if not produto_id or not validos or opcoes.grupos(produto_id):
            continue
        opcoes.salvar(produto_id, _grupos(validos), operador_id)
        feitos += 1
    return feitos
