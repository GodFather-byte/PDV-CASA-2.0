"""Botões dos produtos mais vendidos no caixa da adega: a lista sai do que a loja vendeu, e o dono pode fixar ou esconder.

Conta em quantas vendas o produto entrou, não quantas unidades: um fardo de 24 não passa na frente do cigarro que sai
o dia todo. Fixados vêm primeiro, na ordem em que foram postos."""
from __future__ import annotations

import json
from datetime import timedelta

from src.core import formatacao as fmt
from src.core.erros import ErroNegocio

CHAVE_LIGADO = "mais_vendidos_caixa"
CHAVE_ESCOLHAS = "mais_vendidos_escolhas"      # {"fixos": [ids], "ocultos": [ids]}
LIMITE = 24
DIAS = 30


class MaisVendidosController:
    def __init__(self, banco, operador_id: int | None = None):
        self.banco, self.operador_id = banco, operador_id

    def ligado(self) -> bool:
        return self.banco.cfg_bool(CHAVE_LIGADO, True)

    def escolhas(self) -> dict[str, list[int]]:
        try:
            dados = json.loads(self.banco.cfg(CHAVE_ESCOLHAS) or "{}")
        except ValueError:
            dados = {}
        dados = dados if isinstance(dados, dict) else {}
        return {nome: [i for i in dados.get(nome) or [] if type(i) is int] if isinstance(dados.get(nome), list) else []
                for nome in ("fixos", "ocultos")}

    def lista(self, limite: int = LIMITE) -> list[dict]:
        """Os produtos dos botões, com o cadastro inteiro (o preço de agora sai da regra de preço do caixa)."""
        e = self.escolhas()
        desde = (fmt.agora_dt() - timedelta(days=DIAS)).strftime("%Y-%m-%d %H:%M:%S")
        vendidos = [int(l["produto_id"]) for l in self.banco.todos(
            """SELECT i.produto_id, COUNT(DISTINCT i.venda_id) AS vezes FROM itens_venda i
               JOIN vendas v ON v.id = i.venda_id
               WHERE v.status = 'fechada' AND v.fechada_em >= ? AND i.cancelado = 0
                 AND i.produto_id NOT IN (SELECT casco_produto_id FROM produtos WHERE casco_produto_id IS NOT NULL)
               GROUP BY i.produto_id ORDER BY vezes DESC, i.produto_id LIMIT ?""",
            (desde, limite + len(e["ocultos"]) + 20))]
        ordem = list(dict.fromkeys(e["fixos"] + [p for p in vendidos if p not in e["ocultos"]]))
        if not ordem:
            return []
        marcas = ",".join("?" * len(ordem))
        achados = {int(p["id"]): dict(p) for p in self.banco.todos(
            f"SELECT * FROM produtos WHERE ativo = 1 AND preco_cent > 0 AND id IN ({marcas})", tuple(ordem))}
        return [{**achados[i], "fixo": i in e["fixos"]} for i in ordem if i in achados][:limite]

    def _gravar(self, e: dict) -> None:
        self.banco.cfg_set(CHAVE_ESCOLHAS, json.dumps(e, separators=(",", ":")))

    def fixar(self, produto_id: int) -> None:
        e = self.escolhas()
        if produto_id in e["fixos"]:
            return
        if len(e["fixos"]) >= LIMITE:
            raise ErroNegocio(f"Já há {LIMITE} produtos fixados. Tire um antes de pôr outro.")
        e["fixos"].append(int(produto_id))
        e["ocultos"] = [i for i in e["ocultos"] if i != produto_id]
        self._gravar(e)

    def soltar(self, produto_id: int) -> None:
        """Deixa de ser fixo: volta a aparecer só se estiver entre os mais vendidos."""
        e = self.escolhas()
        e["fixos"] = [i for i in e["fixos"] if i != produto_id]
        self._gravar(e)

    def esconder(self, produto_id: int) -> None:
        e = self.escolhas()
        e["fixos"] = [i for i in e["fixos"] if i != produto_id]
        if produto_id not in e["ocultos"]:
            e["ocultos"].append(int(produto_id))
        self._gravar(e)

    def voltar_ao_automatico(self) -> None:
        self._gravar({"fixos": [], "ocultos": []})
