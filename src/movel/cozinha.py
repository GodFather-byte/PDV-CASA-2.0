"""A cozinha em outro andar: a lista do que preparar e a comanda que sai sozinha na impressora do computador de lá.

O que vai para a cozinha é o de sempre: subgrupo com "Imprimir em outra impressora" e, com `cozinha_ao_pagar`, só depois de pago.
`cozinha_comandas` guarda o que já saiu no papel: dois aparelhos abertos, ou uma página recarregada, não imprimem duas vezes.

Com o servidor da loja (src/loja/), a mesma tela mostra os lanches dos outros caixas. O que a cozinha faz neles volta como recado, e o
caixa que vendeu é quem grava; enquanto o recado não chega, a tela já mostra como vai ficar.
"""
from __future__ import annotations

import json
import time
from datetime import timedelta
from uuid import uuid4

from src.controllers.impressao_controller import ImpressaoController
from src.controllers.preparo_controller import STATUS_PREPARO, PreparoController
from src.core import formatacao as fmt
from src.core import setor_venda
from src.core.erros import ErroNegocio
from src.loja.estoque import ligada

HORAS = 12                  # o que ficou sem baixa de outro dia não volta para a tela
IMPRESSA = "impressa"


class Cozinha:
    def __init__(self, banco, operador_id: int | None):
        self.banco, self.operador_id = banco, operador_id

    # ---------------------------------------------------------------- a tela
    def pedidos(self) -> dict:
        nome = self._nome_daqui()
        pedidos = [{**p, "caixa": "", "caixa_nome": nome} for p in self.daqui()] + self._dos_outros()
        for p in pedidos:
            p.pop("criado_em", None)
            p.pop("texto", None)
        return {"pedidos": sorted(pedidos, key=lambda p: -p["minutos"]),
                "tem_cozinha": bool(pedidos) or setor_venda.tem_cozinha(self.banco)}

    def daqui(self) -> list[dict]:
        """Os pedidos vendidos neste caixa."""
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
                    "pago": v["status"] == "fechada", "minutos": i["minutos"], "criado_em": i["criado_em"],
                    "impressa": bool(v["impressa_em"]), "itens": []}
            p["minutos"], p["criado_em"] = max(p["minutos"], i["minutos"]), min(p["criado_em"], i["criado_em"])
            p["itens"].append({"nome": i["produto"], "quantidade": i["quantidade"], "observacao": i["observacao"] or "",
                               "situacao": i["status_preparo"]})
        for p in pedidos.values():
            p["situacao"] = "em_preparo" if any(i["situacao"] == "em_preparo" for i in p["itens"]) else "pendente"
        return list(pedidos.values())

    def _dos_outros(self) -> list[dict]:
        if not ligada(self.banco):
            return []
        agora = time.time() + float(self.banco.cfg("loja_relogio") or 0)
        a_caminho = {(r["caixa"], r["venda_id"], r["que"] == IMPRESSA): r["que"] for r in self.banco.todos(
            "SELECT caixa, venda_id, que FROM loja_recados WHERE feito = 0 ORDER BY rowid")}
        impressas = {(r["caixa"], r["venda_id"]) for r in self.banco.todos("SELECT caixa, venda_id FROM loja_comandas")}
        saida = []
        for linha in self.banco.todos("SELECT z.caixa, z.dados, c.nome FROM loja_cozinha z JOIN loja_caixas c ON c.id = z.caixa"):
            for p in json.loads(linha["dados"]):
                chave = (linha["caixa"], p["venda_id"])
                situacao = a_caminho.get((*chave, False), p["situacao"])
                if situacao == "entregue" or agora - p["quando"] > HORAS * 3600:
                    continue
                saida.append({**p, "caixa": linha["caixa"], "caixa_nome": linha["nome"], "situacao": situacao,
                              "impressa": p["impressa"] or chave in impressas, "minutos": max(0, int((agora - p["quando"]) // 60))})
        return saida

    # ---------------------------------------------------------------- o que a cozinha faz
    def marcar(self, venda_id: int, situacao: str, caixa: str = "") -> dict:
        """O pedido inteiro de uma vez: quem está com a mão na chapa dá um toque só."""
        if situacao not in STATUS_PREPARO:
            raise ErroNegocio("Situação de preparo inválida.")
        if caixa:
            self._de_outro(caixa, venda_id)
            self._recado(caixa, venda_id, situacao)
        else:
            self.texto(venda_id)
            self._gravar(venda_id, situacao)
        return self.pedidos()

    def comanda(self, venda_id: int, de_novo: bool = False, caixa: str = "") -> dict:
        """O texto para imprimir. Sem `de_novo`, só quem chega primeiro recebe; os outros recebem vazio."""
        with self.banco.transacao():
            if caixa:
                p = self._de_outro(caixa, venda_id)
                primeira = not p["impressa"] and self.banco.executar(
                    "INSERT OR IGNORE INTO loja_comandas VALUES (?, ?, ?)", (caixa, venda_id, fmt.agora())).rowcount > 0
                if primeira:
                    self._recado(caixa, venda_id, IMPRESSA)
                texto, nome = p["texto"], p["caixa_nome"]
            else:
                texto, nome = self.texto(venda_id), self._nome_daqui()
                primeira = self._impressa(venda_id)
        if not primeira and not de_novo:
            return {"texto": ""}
        if nome:                                         # dois caixas têm o cupom 8: o papel diz de qual é
            texto = f"{nome.upper()}\n{texto}"
        if not primeira:
            self.banco.log("cozinha_reimpressao", f"venda {venda_id} {nome}".strip(), self.operador_id)
        return {"texto": texto if primeira else "*** 2a VIA ***\n" + texto}

    def ligar_impressao(self) -> dict:
        """Ligou a impressora agora: o que já estava na tela foi atendido de outro jeito, não sai tudo de uma vez."""
        with self.banco.transacao():
            for p in self.pedidos()["pedidos"]:
                self.comanda(p["venda_id"], caixa=p["caixa"])
        return {"ok": True}

    def de_longe(self, venda_id: int, que: str) -> None:
        """O recado da cozinha chegou ao caixa que vendeu. Venda cancelada no meio tempo não tem o que gravar."""
        if self.banco.um("SELECT 1 FROM vendas WHERE id = ?", (venda_id,)) is None:
            return
        if que == IMPRESSA:
            self._impressa(venda_id)
        elif que in STATUS_PREPARO:
            self._gravar(venda_id, que)

    def texto(self, venda_id: int) -> str:
        papeis = []
        if self.banco.um("SELECT 1 FROM vendas WHERE id = ? AND status <> 'cancelada'", (venda_id,)):
            papeis = ImpressaoController(self.banco).pedidos_remotos_da_venda(venda_id)
        if not papeis:
            raise ErroNegocio("Este pedido não tem nada para a cozinha.")
        return "\n\n".join(texto for _setor, _nome, texto in papeis)

    # ---------------------------------------------------------------- por dentro
    def _nome_daqui(self) -> str:
        from src.loja.conversa import nome_do_caixa      # import tardio: a conversa usa esta cozinha
        return nome_do_caixa(self.banco) if ligada(self.banco) else ""

    def _gravar(self, venda_id: int, situacao: str) -> None:
        self.banco.executar(
            """UPDATE itens_venda SET status_preparo = ?, preparo_atualizado_em = ?, preparo_operador_id = ?
               WHERE venda_id = ? AND cancelado = 0 AND produto_id IN (SELECT pr.id FROM produtos_historico pr
                     JOIN subgrupos s ON s.id = pr.subgrupo_id WHERE s.impressora_remota = 1)""",
            (situacao, fmt.agora(), self.operador_id, venda_id))

    def _impressa(self, venda_id: int) -> bool:
        return self.banco.executar("INSERT OR IGNORE INTO cozinha_comandas (venda_id, impressa_em) VALUES (?, ?)",
                                   (venda_id, fmt.agora())).rowcount > 0

    def _de_outro(self, caixa: str, venda_id: int) -> dict:
        p = next((p for p in self._dos_outros() if (p["caixa"], p["venda_id"]) == (caixa, venda_id)), None)
        if p is None:
            raise ErroNegocio("Este pedido não está mais na cozinha.")
        return p

    def _recado(self, caixa: str, venda_id: int, que: str) -> None:
        self.banco.inserir("loja_recados", {"id": uuid4().hex, "caixa": caixa, "venda_id": venda_id, "que": que, "criado_em": fmt.agora()})
