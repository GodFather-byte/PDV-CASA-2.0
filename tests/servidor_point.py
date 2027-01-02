"""O Mercado Pago de mentira dos testes da maquininha: guarda as orders e responde com as regras da documentação da Point
(idempotência, uma order por maquininha, cancelamento por modelo, estorno total)."""
from __future__ import annotations

from types import SimpleNamespace

TERMINAL = "NEWLAND_N950__N950NCB801293324"


class SemInternet(OSError):
    """Como a biblioteca de rede quando nem conecta."""

    def __repr__(self):
        return "NewConnectionError(sem rede)"


class ServidorPoint:
    def __init__(self, modelo_cancela=True):
        self.orders, self.chaves, self.chamadas = {}, {}, []
        self.modelo_cancela = modelo_cancela       # Smart 1 e 2 cancelam pela API com a order na tela; as Pro, não
        self.falhas = []                           # exceções a levantar, uma por chamada
        self.perde_resposta = False                # processa e a resposta se perde no caminho
        self.busca_funciona = True
        self.prefixo = "ORD"                       # credencial de teste devolve números que começam por ORDTST
        self.repetida = "mesma"                    # chave repetida: devolve a mesma order ou "409"
        self.modos = {TERMINAL: "STANDALONE"}

    # ---- o que acontece na maquininha
    def ultima(self):
        return list(self.orders.values())[-1]

    def mudar(self, status, detalhe=None, order=None):
        order = order or self.ultima()
        order["status"] = order["status_detail"] = status
        order["transactions"]["payments"][0].update(status=status, status_detail=detalhe or status)
        if status == "processed":
            tipo = order["config"]["payment_method"]["default_type"]
            order["transactions"]["payments"][0].update(
                paid_amount=order["transactions"]["payments"][0]["amount"], status_detail="accredited",
                payment_method={"type": tipo, "id": "debvisa", "installments": 1})
        return order

    def criadas(self):
        return [c for c in self.chamadas if c[:2] == ("post", "/v1/orders")]

    # ---- HTTP
    def _responder(self, codigo, corpo):
        return SimpleNamespace(status_code=codigo, json=lambda: corpo)

    def _erro(self, codigo, nome, detalhes=None):
        return self._responder(codigo, {"errors": [{"code": nome, "message": nome, "details": detalhes or []}]})

    def _chegou(self, metodo, url, kw):
        self.chamadas.append((metodo, url.replace("https://api.mercadopago.com", ""), kw))
        if self.falhas:
            falha = self.falhas.pop(0)
            if falha is not None:
                raise falha

    def post(self, url, **kw):
        self._chegou("post", url, kw)
        if url.endswith("/v1/orders"):
            resposta = self._criar(kw["headers"]["X-Idempotency-Key"], kw["json"])
        else:
            _, order_id, acao = url.rsplit("/", 2)
            order = self.orders[order_id]
            if acao == "events":                   # só com credencial de teste: diz o que aconteceu na maquininha
                corpo = kw["json"]
                resposta = self._responder(204, self.mudar(corpo["status"], corpo.get("status_detail"), order) and {})
            else:
                resposta = getattr(self, f"_{acao}")(order, kw["headers"])
        if self.perde_resposta:
            self.perde_resposta = False
            raise TimeoutError("ReadTimeout")
        return resposta

    def _criar(self, chave, corpo):
        if chave in self.chaves:
            if self.repetida == "409":
                return self._erro(409, "idempotency_key_already_used")
            return self._responder(200, self.chaves[chave])
        for order in self.orders.values():
            if order["status"] in ("created", "at_terminal") \
                    and order["config"]["point"]["terminal_id"] == corpo["config"]["point"]["terminal_id"]:
                return self._erro(409, "already_queued_order_on_terminal",
                                  [{"order_id": order["id"], "status": order["status"]}])
        numero = f"{self.prefixo}{len(self.orders) + 1:020d}"
        order = {**corpo, "id": numero, "status": "created", "status_detail": "created",
                 "transactions": {"payments": [{"id": f"PAY{numero}", "status": "created",
                                                **corpo["transactions"]["payments"][0]}]}}
        self.orders[numero] = order
        self.chaves[chave] = {**order, "transactions": {"payments": [dict(order["transactions"]["payments"][0])]}}
        return self._responder(200, order)

    def _cancel(self, order, cabecalho):
        if order["status"] == "created":
            return self._responder(200, self.mudar("canceled", "canceled_by_api", order))
        if order["status"] == "at_terminal" and self.modelo_cancela \
                and cabecalho.get("x-allow-cancelable-status") == "at_terminal":
            order["transactions"]["payments"][0]["status_detail"] = "cancellation_requested"
            return self._responder(202, order)
        return self._erro(409, "cannot_cancel_order")

    def _refund(self, order, _cabecalho):
        if order["status"] != "processed":
            return self._erro(409, "cannot_refund_order")
        self.mudar("refunded", "refunded", order)
        return self._responder(200, {"id": order["id"], "status": "refunded", "status_detail": "refunded",
                                     "transactions": {"refunds": [{"status": "processed"}]}})

    def get(self, url, **kw):
        self._chegou("get", url, kw)
        if url.endswith("/terminals/v1/list"):
            return self._responder(200, {"data": {"terminals": [
                {"id": t, "operating_mode": m} for t, m in self.modos.items()]}, "paging": {"total": len(self.modos)}})
        if url.endswith("/v1/orders"):
            referencia = kw["params"]["external_reference"]
            return self._responder(200, {"data": [o for o in self.orders.values() if self.busca_funciona
                                                  and o["external_reference"] == referencia]})
        order = self.orders.get(url.rsplit("/", 1)[1])
        return self._responder(200, order) if order else self._erro(404, "order_not_found")

    def patch(self, url, **kw):
        self._chegou("patch", url, kw)
        for t in kw["json"]["terminals"]:
            self.modos[t["id"]] = t["operating_mode"]
        return self._responder(200, kw["json"])
