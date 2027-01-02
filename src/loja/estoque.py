"""O estoque da loja visto deste caixa: o que os outros contaram, guardado no banco daqui. Ler isto nunca usa a rede.

Contagem: quem conta vê a prateleira inteira. Este caixa fica com o contado menos o que os outros têm; só quando os outros têm mais que
o contado (ou estão negativos) vai um acerto para eles. O acerto é uma diferença ("tire 3"), não um saldo: se o outro vendeu sem rede
depois da contagem, a venda dele continua valendo.
"""
from __future__ import annotations

import re
import unicodedata
from contextlib import contextmanager
from uuid import uuid4

from src.core import edicao
from src.core import formatacao as fmt

EDICOES = ("willadega",)
PAPEIS = ("servidor", "caixa")


def papel(banco) -> str:
    """"servidor", "caixa" ou "" quando a loja não usa."""
    valor = (banco.cfg("loja_papel") or "").strip()
    if valor not in PAPEIS or edicao.atual().chave not in EDICOES or banco.remoto:
        return ""
    return valor if len(" ".join(banco.cfg("loja_senha").split())) >= 10 else ""


def ligada(banco) -> bool:
    return bool(papel(banco))


def norma(nome) -> str:
    texto = unicodedata.normalize("NFKD", str(nome or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", texto).split())


def barras(codigo) -> str:
    """O código de barras, se for um: número interno com zeros na frente não serve para casar produto de dois caixas."""
    texto = str(codigo or "").strip()
    return "" if not texto.isdigit() or len(texto) < 8 or texto.startswith("000000") else texto.lstrip("0")


@contextmanager
def contagem_repartida(banco):
    """A nuvem já dividiu a contagem entre os caixas (`backend/estoque_loja.dividir`): cada parte vale só para o caixa dela."""
    antes, banco._contagem_repartida = getattr(banco, "_contagem_repartida", False), True
    try:
        yield
    finally:
        banco._contagem_repartida = antes


class EstoqueDaLoja:
    def __init__(self, banco):
        self.banco = banco
        self.ligada = ligada(banco)

    def outros(self, produto_id: int) -> list[dict]:
        """[{caixa, nome, saldo, aberto, ha_minutos}] dos outros caixas, com os acertos que ainda estão a caminho já descontados."""
        if not self.ligada:
            return []
        linhas = self.banco.todos(
            """SELECT o.caixa, c.nome, o.produto_id, o.saldo, o.aberto, c.visto_em,
                      (SELECT COALESCE(SUM(a.delta), 0) FROM loja_acertos a WHERE a.caixa = o.caixa AND a.produto_id = o.produto_id
                       AND a.feito = 0) AS a_caminho
               FROM loja_outros o JOIN loja_caixas c ON c.id = o.caixa
               WHERE o.meu_id = ? AND o.saldo IS NOT NULL ORDER BY c.nome""", (produto_id,))
        return [{"caixa": r["caixa"], "nome": r["nome"], "produto_id": r["produto_id"], "visto_em": r["visto_em"],
                 "saldo": fmt.arred_qtd(r["saldo"] + r["a_caminho"]), "aberto": r["aberto"]} for r in linhas]

    def nos_outros(self, produto_id: int) -> float:
        return fmt.arred_qtd(sum(o["saldo"] for o in self.outros(produto_id)))

    def total(self, produto: dict) -> float:
        return fmt.arred_qtd(float(produto["qt_atual"] or 0) + self.nos_outros(produto["id"]))

    def livre(self, produto: dict) -> float:
        """O da loja menos o que está na tela dos outros caixas agora, em venda que ainda não fechou."""
        return fmt.arred_qtd(float(produto["qt_atual"] or 0) + sum(o["saldo"] - o["aberto"] for o in self.outros(produto["id"])))

    def frase(self, produto: dict) -> str:
        """"5 na loja (3 aqui, 2 no Caixa 1)"; só o número quando nenhum outro caixa tem este produto."""
        q = fmt.fmt_qtd_curta
        outros = self.outros(produto["id"])
        if not outros:
            return q(produto["qt_atual"])
        partes = [f"{q(produto['qt_atual'])} aqui"] + [f"{q(o['saldo'])} no {o['nome']}" for o in outros]
        return f"{q(self.total(produto))} na loja ({', '.join(partes)})"

    def aviso_da_venda(self, produto: dict, lancado: float) -> str:
        """O que dizer ao lançar quando a loja está no fim. Avisa e deixa vender: a garrafa está na mão do cliente."""
        outros = self.outros(produto["id"]) if produto.get("controla_estoque") else []
        if not outros:
            return ""
        sobra = fmt.arred_qtd(self.livre(produto) - lancado)
        if sobra > 0:
            return ""
        q = fmt.fmt_qtd_curta
        na_tela = [o for o in outros if o["aberto"] > 0]
        if na_tela:
            return (f"Atenção: {na_tela[0]['nome']} também está vendendo {produto['nome']} agora, e o sistema conta "
                    f"{q(self.total(produto))} na loja.")
        if sobra == 0:
            return f"É a última: depois desta venda, {produto['nome']} acaba na loja."
        return f"O sistema conta {self.frase(produto)} de {produto['nome']}. Confira a prateleira."

    def repartir_contagem(self, produto_id: int, contado: float) -> float:
        """Quanto fica neste caixa quando a prateleira inteira tem `contado`. Chamar dentro da transação da contagem."""
        outros = self.outros(produto_id)
        if not outros or getattr(self.banco, "_contagem_repartida", False):
            return contado
        acertos = {n: -o["saldo"] for n, o in enumerate(outros) if o["saldo"] < 0}        # negativo é venda de quem não deu entrada
        sobra = fmt.arred_qtd(contado - sum(max(o["saldo"], 0) for o in outros))
        for n in sorted(range(len(outros)), key=lambda n: -outros[n]["saldo"]):
            if sobra >= 0:
                break
            tira = min(max(outros[n]["saldo"], 0), -sobra)
            if tira > 0:
                acertos[n] = -tira
                sobra = fmt.arred_qtd(sobra + tira)
        for n, delta in acertos.items():
            self.banco.inserir("loja_acertos", {"id": uuid4().hex, "caixa": outros[n]["caixa"], "produto_id": outros[n]["produto_id"],
                                                "delta": fmt.arred_qtd(delta), "criado_em": fmt.agora()})
        return max(sobra, 0.0)
