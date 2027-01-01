"""A cozinha em outro andar: a lista do que preparar e a comanda que sai sozinha na impressora do computador de lá.

O que vai para a cozinha é o de sempre: subgrupo com "Imprimir em outra impressora" e, com `cozinha_ao_pagar`, só depois de pago.
`cozinha_comandas` guarda o que já saiu no papel: dois aparelhos abertos, ou uma página recarregada, não imprimem duas vezes.
"""
from __future__ import annotations

from datetime import timedelta

from src.controllers.impressao_controller import ImpressaoController
from src.controllers.preparo_controller import STATUS_PREPARO, PreparoController
from src.core import formatacao as fmt
from src.core import setor_venda
from src.core.erros import ErroNegocio

HORAS = 12                  # o que ficou sem baixa de outro dia não volta para a tela


class Cozinha:
    def __init__(self, banco, operador_id: int):
        self.banco, self.operador_id = banco, operador_id

    def pedidos(self) -> dict:
        corte = (fmt.agora_dt() - timedelta(hours=HORAS)).strftime("%Y-%m-%d %H:%M:%S")
        pedidos: dict[int, dict] = {}
        for i in PreparoController(self.banco).fila():
            if i["criado_em"] < corte:
                continue
            p = pedidos.get(i["venda_id"])
            if p is None:
                v = self.banco.um(
                    """SELECT v.status, v.cupom, m.cliente, c.impressa_em FROM vendas v LEFT JOIN movel_vendas m ON m.venda_id = v.id
                       LEFT JOIN cozinha_comandas c ON c.venda_id = v.id WHERE v.id = ?""", (i["venda_id"],))
                if v["status"] == "cancelada":
                    continue
                p = pedidos[i["venda_id"]] = {
                    "venda_id": i["venda_id"], "onde": i["posicao_rotulo"], "cliente": v["cliente"] or "", "cupom": v["cupom"],
                    "pago": v["status"] == "fechada", "minutos": i["minutos"], "impressa": bool(v["impressa_em"]), "itens": []}
            p["minutos"] = max(p["minutos"], i["minutos"])
            p["itens"].append({"nome": i["produto"], "quantidade": i["quantidade"], "observacao": i["observacao"] or "",
                               "situacao": i["status_preparo"]})
        for p in pedidos.values():
            p["situacao"] = "em_preparo" if any(i["situacao"] == "em_preparo" for i in p["itens"]) else "pendente"
        return {"pedidos": list(pedidos.values()), "tem_cozinha": setor_venda.tem_cozinha(self.banco)}

    def marcar(self, venda_id: int, situacao: str) -> dict:
        """O pedido inteiro de uma vez: quem está com a mão na chapa dá um toque só."""
        if situacao not in STATUS_PREPARO:
            raise ErroNegocio("Situação de preparo inválida.")
        self._texto(venda_id)
        with self.banco.transacao():
            self.banco.executar(
                """UPDATE itens_venda SET status_preparo = ?, preparo_atualizado_em = ?, preparo_operador_id = ?
                   WHERE venda_id = ? AND cancelado = 0 AND produto_id IN (SELECT pr.id FROM produtos_historico pr
                         JOIN subgrupos s ON s.id = pr.subgrupo_id WHERE s.impressora_remota = 1)""",
                (situacao, fmt.agora(), self.operador_id, venda_id))
        return self.pedidos()

    def comanda(self, venda_id: int, de_novo: bool = False) -> dict:
        """O texto para imprimir. Sem `de_novo`, só quem chega primeiro recebe; os outros recebem vazio."""
        texto = self._texto(venda_id)
        primeira = self.banco.executar("INSERT OR IGNORE INTO cozinha_comandas (venda_id, impressa_em) VALUES (?, ?)",
                                       (venda_id, fmt.agora())).rowcount > 0
        if not primeira and not de_novo:
            return {"texto": ""}
        if not primeira:
            self.banco.log("cozinha_reimpressao", f"venda {venda_id}", self.operador_id)
        return {"texto": texto if primeira else "*** 2a VIA ***\n" + texto}

    def ligar_impressao(self) -> dict:
        """Ligou a impressora agora: o que já estava na tela foi atendido de outro jeito, não sai tudo de uma vez."""
        with self.banco.transacao():
            for p in self.pedidos()["pedidos"]:
                self.banco.executar("INSERT OR IGNORE INTO cozinha_comandas (venda_id, impressa_em) VALUES (?, ?)",
                                    (p["venda_id"], fmt.agora()))
        return {"ok": True}

    def _texto(self, venda_id: int) -> str:
        papeis = []
        if self.banco.um("SELECT 1 FROM vendas WHERE id = ? AND status <> 'cancelada'", (venda_id,)):
            papeis = ImpressaoController(self.banco).pedidos_remotos_da_venda(venda_id)
        if not papeis:
            raise ErroNegocio("Este pedido não tem nada para a cozinha.")
        return "\n\n".join(texto for _setor, _nome, texto in papeis)
