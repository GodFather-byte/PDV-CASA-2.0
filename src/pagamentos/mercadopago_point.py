"""Maquininha Point do Mercado Pago (API de Orders, https://www.mercadopago.com.br/developers/pt/docs/mp-point).

Cria: `POST /v1/orders` com `type = "point"`, o valor em texto com duas casas, a maquininha em `config.point.terminal_id` e
a forma em `config.payment_method.default_type` (a maquininha só aceita essa). Consulta: `GET /v1/orders/ID`. Cancela:
`POST /v1/orders/ID/cancel` (na maquininha já com o valor na tela, só a Point Smart 1 e 2 cancelam por aqui; nas Pro o
cancelamento é no botão dela). Estorna: `POST /v1/orders/ID/refund`, sempre o valor inteiro, até 90 dias.
Autenticação: `Authorization: Bearer <Access Token da loja>`. O dinheiro cai na conta Mercado Pago da loja.

A documentação desaconselha consultar a order o tempo todo e indica webhook. O caixa não tem endereço público, então
consulta só enquanto a janela da cobrança está aberta, a cada poucos segundos, direto daqui (nada passa pela nuvem).
"""
from __future__ import annotations

import json
import re
import uuid
from decimal import Decimal, InvalidOperation

from src.pagamentos.maquininha import CREDITO, DEBITO, PIX, VALE, Resposta, Terminal

BASE = "https://api.mercadopago.com"

# status da order no Mercado Pago -> situação no caixa
SITUACOES = {"created": "pendente", "processing": "na_maquininha", "at_terminal": "na_maquininha",
             "processed": "aprovado", "failed": "recusado", "canceled": "cancelado", "cancelled": "cancelado",
             "expired": "expirado", "refunded": "estornado", "action_required": "conferir"}
FORMAS = {DEBITO: "debit_card", CREDITO: "credit_card", VALE: "voucher_card", PIX: "qr"}
_FORMAS_DE_VOLTA = {"debit_card": DEBITO, "credit_card": CREDITO, "voucher_card": VALE, "qr": PIX, "bank_transfer": PIX,
                    "pix": PIX}
MOTIVOS = {
    "rejected_by_issuer": "O banco do cartão recusou.", "insufficient_amount": "Cartão sem saldo ou limite.",
    "card_disabled": "Cartão desativado ou bloqueado.", "high_risk": "Recusado por segurança.",
    "required_call_for_authorize": "O cliente precisa autorizar com o banco dele.",
    "max_attempts_exceeded": "Tentativas demais com esse cartão.", "bad_filled_card_data": "Senha ou dados do cartão errados.",
    "amount_limit_exceeded": "O valor passa do limite do cartão.", "canceled_on_terminal": "Cancelado na maquininha.",
    "processing_error": "Erro no processamento.", "check_on_terminal": "Confira o resultado na tela da maquininha.",
}
_ORDER = re.compile(r"\bORD[A-Z0-9]{10,}\b")


def _cent(valor) -> int | None:
    try:
        return int((Decimal(str(valor)) * 100).to_integral_value())
    except (InvalidOperation, ValueError):
        return None


def _nem_saiu(erro: BaseException) -> bool:
    """A conexão nem foi feita (sem internet, nome não resolvido): o Mercado Pago com certeza não recebeu o pedido."""
    texto = f"{type(erro).__name__} {erro!r}"
    return any(n in texto for n in ("ConnectTimeout", "NewConnectionError", "NameResolutionError", "gaierror"))


class MercadoPagoPoint:
    nome = "mercadopago"
    titulo = "Mercado Pago"

    def __init__(self, token: str, http=None):
        if not (token or "").strip():
            raise ValueError("Falta o Access Token do Mercado Pago da maquininha (Configurações > Integrações).")
        self.cabecalho = {"Authorization": f"Bearer {token.strip()}"}
        if http is None:
            import requests as http
        self.http = http

    # ------------------------------------------------------------ rede
    def _chamar(self, metodo: str, caminho: str, cabecalho: dict | None = None, **kw) -> tuple[int, dict, Resposta | None]:
        """(código HTTP, corpo, falha). `falha` preenchida = não há o que ler: sem resposta, credencial recusada..."""
        try:
            r = getattr(self.http, metodo)(BASE + caminho, headers={**self.cabecalho, **(cabecalho or {})},
                                           timeout=(6, 15), **kw)
        except (OSError, ValueError) as erro:
            return 0, {}, Resposta(None, f"Sem conexão com o Mercado Pago ({type(erro).__name__}).",
                                   saiu=not _nem_saiu(erro), conectou=False)
        try:
            dados = r.json()
        except (ValueError, AttributeError):
            dados = {}
        dados = dados if isinstance(dados, dict) else {}
        codigo = int(getattr(r, "status_code", 0) or 0)
        if codigo >= 500 or codigo in (0, 408, 423, 429):
            return codigo, dados, Resposta(None, f"Mercado Pago indisponível agora (HTTP {codigo}).", dados=dados)
        if codigo == 401:
            return codigo, dados, Resposta("erro", "O Mercado Pago recusou o Access Token da maquininha. Confira em "
                                                   "Configurações > Integrações.", dados=dados)
        return codigo, dados, None

    @staticmethod
    def _erro(codigo: int, dados: dict) -> tuple[str, str]:
        """(código do erro, mensagem) de uma resposta 4xx."""
        erros = dados.get("errors")
        primeiro = erros[0] if isinstance(erros, list) and erros and isinstance(erros[0], dict) else dados
        nome = str(primeiro.get("code") or primeiro.get("error") or "")
        return nome, str(primeiro.get("message") or nome or f"HTTP {codigo}")

    @staticmethod
    def _ler(dados: dict) -> Resposta:
        status = str(dados.get("status") or "")
        pagamentos = (dados.get("transactions") or {}).get("payments") or [{}]
        pago = pagamentos[0] if isinstance(pagamentos[0], dict) else {}
        meio = pago.get("payment_method") or {}
        detalhe = str(pago.get("status_detail") or dados.get("status_detail") or status)
        return Resposta(
            SITUACOES.get(status, "pendente"), MOTIVOS.get(detalhe, detalhe), str(dados.get("id") or ""),
            str(dados.get("external_reference") or ""),
            _cent(pago["amount"]) if pago.get("amount") is not None else None,
            _FORMAS_DE_VOLTA.get(str(meio.get("type") or ""), ""), str(meio.get("id") or ""),
            pediu_cancelar=detalhe == "cancellation_requested", dados=dados)

    # ------------------------------------------------------------ cobrança
    def criar(self, valor_cent: int, referencia: str, terminal: str, forma: str, descricao: str = "",
              expira_min: int = 5, imprimir: bool = True) -> Resposta:
        corpo = {
            "type": "point",
            "external_reference": referencia,
            "expiration_time": f"PT{max(int(expira_min), 1)}M",
            "transactions": {"payments": [{"amount": f"{valor_cent // 100}.{valor_cent % 100:02d}"}]},
            "config": {"point": {"terminal_id": terminal,
                                 "print_on_terminal": "seller_ticket" if imprimir else "no_ticket"},
                       "payment_method": {"default_type": FORMAS[forma]}},
            "description": descricao[:150],
        }
        codigo, dados, falha = self._chamar("post", "/v1/orders", {"X-Idempotency-Key": referencia}, json=corpo)
        if falha is not None:
            return falha
        if codigo < 400:
            return self._ler(dados)
        nome, mensagem = self._erro(codigo, dados)
        if nome == "idempotency_key_already_used":       # a tentativa anterior chegou lá: procura a order que ela criou
            return self.procurar(referencia)
        if nome == "already_queued_order_on_terminal":
            achada = _ORDER.search(json.dumps(dados))
            outra = achada.group(0) if achada else ""
            if outra:
                atual = self.consultar(outra)
                if atual.situacao is None:               # pode ser a nossa: sem confirmar, não diz que é de outra
                    return Resposta(None, atual.mensagem, conectou=atual.conectou)
                if atual.referencia == referencia:       # é a nossa: a resposta da primeira tentativa se perdeu
                    return atual
            return Resposta("ocupada", "A maquininha ainda está com outra cobrança.", ocupada_por=outra, dados=dados)
        if nome == "forbidden_checking_terminal_owner":
            mensagem = ("Essa maquininha não é da conta Mercado Pago deste Access Token. Confira em Máquinas e "
                        "periféricos e em Configurações > Integrações.")
        return Resposta("erro", f"O Mercado Pago recusou a cobrança: {mensagem}"[:300], dados=dados)

    def procurar(self, referencia: str) -> Resposta:
        """A order pela referência do caixa, quando a resposta da criação se perdeu. A busca por referência é documentada
        para as vendas on-line; se aqui não achar, o resultado é "não sei" (None), nunca "não existe"."""
        from datetime import datetime, timedelta, timezone
        agora = datetime.now(timezone.utc)
        formato = "%Y-%m-%dT%H:%M:%SZ"
        codigo, dados, falha = self._chamar("get", "/v1/orders", params={
            "external_reference": referencia, "begin_date": (agora - timedelta(days=5)).strftime(formato),
            "end_date": agora.strftime(formato)})
        if falha is not None and falha.situacao is None:
            return falha
        lista = dados.get("data") if codigo and codigo < 400 else None
        for order in lista if isinstance(lista, list) else []:
            if isinstance(order, dict) and order.get("external_reference") == referencia and order.get("id"):
                return self.consultar(str(order["id"]))
        return Resposta(None, "O Mercado Pago não disse se a cobrança chegou à maquininha.")

    def consultar(self, provedor_id: str) -> Resposta:
        codigo, dados, falha = self._chamar("get", f"/v1/orders/{provedor_id}")
        if falha is not None:
            # credencial recusada na consulta não diz nada sobre o pagamento: continua sem saber
            return Resposta(None, falha.mensagem, provedor_id, saiu=falha.saiu, conectou=falha.conectou, dados=falha.dados)
        if codigo >= 400:
            return Resposta(None, f"O Mercado Pago não achou a cobrança: {self._erro(codigo, dados)[1]}"[:300], provedor_id,
                            dados=dados)
        return self._ler(dados)

    def cancelar(self, provedor_id: str) -> Resposta:
        """Pede o cancelamento e devolve a situação de agora. Só `cancelado` quer dizer cancelado."""
        codigo, dados, falha = self._chamar(
            "post", f"/v1/orders/{provedor_id}/cancel",
            {"X-Idempotency-Key": str(uuid.uuid4()), "x-allow-cancelable-status": "at_terminal"})
        if falha is not None and falha.situacao is None:
            return Resposta(None, falha.mensagem, provedor_id, saiu=falha.saiu, conectou=falha.conectou, dados=falha.dados)
        if codigo == 200 and dados.get("status"):
            return self._ler(dados)
        atual = self.consultar(provedor_id)               # 202 (pedido aceito) ou 409 (só no botão da maquininha)
        if codigo == 202 and atual.situacao in ("pendente", "na_maquininha"):
            atual.pediu_cancelar = True
        return atual

    def estornar(self, provedor_id: str) -> Resposta:
        """Devolve o valor inteiro ao cliente. `estornado` = devolvido; qualquer outra coisa = não devolveu. Pedir de novo
        não devolve duas vezes: a order já estornada é recusada e a consulta diz `estornado`."""
        codigo, dados, falha = self._chamar("post", f"/v1/orders/{provedor_id}/refund",
                                            {"X-Idempotency-Key": str(uuid.uuid4())})
        if falha is not None:
            return falha
        if codigo < 400 and dados.get("status") == "refunded":
            return self._ler(dados)
        atual = self.consultar(provedor_id)               # já estornada na própria maquininha?
        if atual.situacao == "estornado" or codigo < 400:
            return atual
        return Resposta("erro", f"O Mercado Pago não estornou: {self._erro(codigo, dados)[1]}"[:300], provedor_id, dados=dados)

    # ------------------------------------------------------------ maquininhas da conta
    def terminais(self) -> list[Terminal] | Resposta:
        """As maquininhas da conta, ou a `Resposta` com o motivo de não ter conseguido listar."""
        codigo, dados, falha = self._chamar("get", "/terminals/v1/list", params={"limit": 50, "offset": 0})
        if falha is not None:
            return falha
        if codigo >= 400:
            return Resposta("erro", f"O Mercado Pago não listou as maquininhas: {self._erro(codigo, dados)[1]}"[:300], dados=dados)
        achados = []
        for t in (dados.get("data") or {}).get("terminals") or []:
            if not t.get("id"):
                continue
            modelo, _, serie = str(t["id"]).partition("__")
            achados.append(Terminal(str(t["id"]), f"nº de série {serie or '?'} ({modelo})", t.get("operating_mode") == "PDV"))
        return achados

    def integrar(self, terminal: str) -> Resposta:
        """Põe a maquininha no modo PDV (só cobra o que o caixa manda). Vale depois de reiniciar a maquininha."""
        codigo, dados, falha = self._chamar("patch", "/terminals/v1/setup",
                                            json={"terminals": [{"id": terminal, "operating_mode": "PDV"}]})
        if falha is not None:
            return falha
        if codigo >= 400:
            return Resposta("erro", f"O Mercado Pago não mudou a maquininha: {self._erro(codigo, dados)[1]}"[:300], dados=dados)
        return Resposta("integrado", "Reinicie a maquininha para o modo novo valer.")
