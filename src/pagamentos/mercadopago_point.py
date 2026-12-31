"""Maquininha Point do Mercado Pago ligada ao caixa (API de orders, https://www.mercadopago.com.br/developers/pt/docs/mp-point).

O caixa cria a cobrança com o valor certo (`POST /v1/orders`, `type: point`), ela aparece sozinha na maquininha e o caixa acompanha
por `GET /v1/orders/ID` até o fim. Cancelar é `POST /v1/orders/ID/cancel` (a cobrança que já está na tela da maquininha precisa do
cabeçalho `x-allow-cancelable-status`, e nem todo modelo aceita); devolver é `POST /v1/orders/ID/refund`, sempre o valor inteiro, até
90 dias. A maquininha precisa estar no modo PDV (`PATCH /terminals/v1/setup`) e ser religada depois da mudança.

O número do cartão nunca passa por aqui: quem lê o cartão é a maquininha. O dinheiro cai na conta Mercado Pago da loja.
Aqui só tem rede: nada toca no banco, para a tela chamar noutra linha.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

BASE = "https://api.mercadopago.com"

# status da order -> situação da cobrança no PDV
SITUACOES = {"created": "enviada", "at_terminal": "na_maquininha", "processed": "aprovado", "action_required": "conferir",
             "failed": "recusado", "canceled": "cancelado", "cancelled": "cancelado", "expired": "vencida", "refunded": "devolvido"}

MOTIVOS = {
    "bad_filled_card_data": "Dados do cartão não conferem.",
    "high_risk": "O Mercado Pago recusou por segurança.",
    "rejected_by_issuer": "O banco do cartão recusou.",
    "required_call_for_authorize": "O banco pede que o cliente ligue para liberar a compra.",
    "max_attempts_exceeded": "Passou do número de tentativas.",
    "card_disabled": "Cartão bloqueado ou desativado.",
    "insufficient_amount": "Saldo ou limite insuficiente.",
    "amount_limit_exceeded": "O valor passa do limite do cartão.",
    "processing_error": "Erro na hora de processar. Tente de novo.",
    "invalid_installments": "O cartão não aceita esse número de parcelas.",
    "canceled_on_terminal": "Cancelado na maquininha.",
    "canceled_by_api": "Cancelado no caixa.",
}

ERROS = {
    "already_queued_order_for_terminal": "A maquininha já tem uma cobrança esperando. Termine ou cancele nela e tente de novo.",
    "forbidden_checking_terminal_owner": "Esta maquininha não é da conta do Mercado Pago deste Access Token.",
    "store_pos_not_found": "A maquininha ainda não tem loja e caixa no Mercado Pago. Ligue os dois no aplicativo ou no site deles.",
    "terminal_not_allowed_action": "Este modelo de maquininha não aceita ficar ligado ao caixa.",
    "cannot_cancel_order": "A cobrança já está na maquininha e só ela cancela.",
}


@dataclass
class Resposta:
    """O que o Mercado Pago respondeu, já traduzido. `situacao` None = não deu para saber (sem internet, serviço fora)."""
    situacao: str | None
    mensagem: str = ""
    codigo: str = ""
    order_id: str = ""
    tipo: str = ""
    bandeira: str = ""
    parcelas: int = 0
    pagamento_mp: str = ""
    cancelando: bool = False
    dados: dict = field(default_factory=dict)


@dataclass
class Terminal:
    id: str
    modo: str = ""
    loja: str = ""
    caixa: str = ""

    @property
    def ligado_ao_caixa(self) -> bool:
        return self.modo.upper() == "PDV"

    @property
    def nome(self) -> str:
        """`NEWLAND_N950__N950NCB801293324` vira "N950, final 3324": o final é o número impresso na etiqueta de trás."""
        modelo, _, serie = self.id.partition("__")
        modelo = modelo.split("_")[-1] or "Point"
        return f"{modelo}, final {serie[-4:]}" if serie else self.id


class ErroPoint(Exception):
    """Mensagem pronta para o operador."""


def valor_em_reais(cent: int) -> str:
    """O Mercado Pago exige texto com duas casas ("24.00"). Só inteiro: nada de conta com vírgula flutuante."""
    return f"{cent // 100}.{cent % 100:02d}"


class MercadoPagoPoint:
    def __init__(self, token: str, http=None):
        if not (token or "").strip():
            raise ValueError("Falta o Access Token do Mercado Pago (Configurações > Pix e maquininha).")
        self.cabecalho = {"Authorization": f"Bearer {token.strip()}", "Content-Type": "application/json"}
        if http is None:
            import requests as http
        self.http = http

    # ------------------------------------------------------------ rede
    def _chamar(self, metodo: str, caminho: str, chave: str = "", cabecalho: dict | None = None, **kw) -> tuple[int, dict, str]:
        """(código HTTP, corpo, erro de rede). Código 0 = não chegou lá."""
        extras = {"X-Idempotency-Key": chave} if chave else {}
        try:
            r = getattr(self.http, metodo)(BASE + caminho, headers={**self.cabecalho, **extras, **(cabecalho or {})},
                                           timeout=(8, 20), **kw)
        except (OSError, ValueError) as erro:
            return 0, {}, f"Sem conexão com o Mercado Pago ({type(erro).__name__})."
        try:
            dados = r.json()
        except (ValueError, AttributeError):
            dados = {}
        return int(getattr(r, "status_code", 0) or 0), dados if isinstance(dados, dict) else {}, ""

    @staticmethod
    def _erro(codigo: int, dados: dict) -> tuple[str, str]:
        """(código do erro, mensagem para o operador)."""
        lista = dados.get("errors")
        primeiro = lista[0] if isinstance(lista, list) and lista and isinstance(lista[0], dict) else {}
        nome = str(primeiro.get("code") or dados.get("code") or dados.get("error") or "")
        if codigo == 401:
            return nome or "unauthorized", "O Mercado Pago recusou o Access Token. Confira em Configurações > Pix e maquininha."
        if nome in ERROS:
            return nome, ERROS[nome]
        detalhe = str(primeiro.get("message") or dados.get("message") or nome or f"HTTP {codigo}")
        return nome, f"O Mercado Pago recusou: {detalhe}"[:300]

    def _ordem(self, codigo: int, dados: dict, erro: str) -> Resposta:
        if erro:
            return Resposta(None, erro)
        if codigo >= 500 or codigo in (0, 429):
            return Resposta(None, f"Mercado Pago indisponível agora (HTTP {codigo}).", dados=dados)
        if codigo >= 400:
            nome, mensagem = self._erro(codigo, dados)
            return Resposta("erro", mensagem, nome, dados=dados)
        pagamentos = (dados.get("transactions") or {}).get("payments") or []
        pagamento = pagamentos[0] if pagamentos and isinstance(pagamentos[0], dict) else {}
        meio = pagamento.get("payment_method") or {}
        detalhe = str(pagamento.get("status_detail") or dados.get("status_detail") or "")
        situacao = SITUACOES.get(str(dados.get("status") or ""), "enviada")
        parcelas = str(meio.get("installments") or "")
        return Resposta(
            situacao, MOTIVOS.get(detalhe, ""), detalhe, str(dados.get("id") or ""), str(meio.get("type") or ""),
            str(meio.get("id") or ""), int(parcelas) if parcelas.isdigit() else 0, str(pagamento.get("reference_id") or ""),
            detalhe == "cancellation_requested", dados)

    # ------------------------------------------------------------ cobrança
    def criar(self, valor_cent: int, referencia: str, terminal: str, tipo: str = "", descricao: str = "",
              expira_min: int = 15, imprimir: bool = False) -> Resposta:
        """Manda a cobrança. Repetir com a mesma `referencia` não cobra duas vezes: ela é a chave de idempotência."""
        config: dict = {"point": {"terminal_id": terminal, "print_on_terminal": "seller_ticket" if imprimir else "no_ticket"}}
        if tipo:
            config["payment_method"] = {"default_type": tipo}
        corpo = {
            "type": "point",
            "external_reference": re.sub(r"[^A-Za-z0-9_-]", "-", referencia)[:64],
            "expiration_time": f"PT{min(max(int(expira_min), 1), 180)}M",
            "transactions": {"payments": [{"amount": valor_em_reais(valor_cent)}]},
            "config": config,
            "description": (descricao or "Venda")[:80],
        }
        return self._ordem(*self._chamar("post", "/v1/orders", referencia, json=corpo))

    def consultar(self, order_id: str) -> Resposta:
        return self._ordem(*self._chamar("get", f"/v1/orders/{order_id}"))

    def cancelar(self, order_id: str, chave: str) -> Resposta:
        """200 = cancelada. 202 = a maquininha recebeu o pedido e pode ainda aprovar: `cancelando`, continue consultando."""
        codigo, dados, erro = self._chamar("post", f"/v1/orders/{order_id}/cancel", f"cancelar-{chave}",
                                           {"x-allow-cancelable-status": "at_terminal"})
        r = self._ordem(codigo, dados, erro)
        if codigo == 202:
            r.cancelando = True
        return r

    def devolver(self, order_id: str, chave: str) -> Resposta:
        return self._ordem(*self._chamar("post", f"/v1/orders/{order_id}/refund", f"devolver-{chave}"))

    # ------------------------------------------------------------ maquininhas da conta
    def terminais(self) -> list[Terminal]:
        codigo, dados, erro = self._chamar("get", "/terminals/v1/list", params={"limit": 50, "offset": 0})
        if erro or codigo >= 500 or codigo in (0, 429):
            raise ErroPoint(erro or f"Mercado Pago indisponível agora (HTTP {codigo}).")
        if codigo >= 400:
            raise ErroPoint(self._erro(codigo, dados)[1])
        lista = (dados.get("data") or {}).get("terminals") or []
        return [Terminal(str(t["id"]), str(t.get("operating_mode") or ""), str(t.get("store_id") or ""), str(t.get("pos_id") or ""))
                for t in lista if isinstance(t, dict) and t.get("id")]

    def mudar_modo(self, terminal: str, ligado_ao_caixa: bool = True) -> None:
        """Modo PDV (recebe as cobranças do caixa) ou avulso. A maquininha precisa ser desligada e ligada para valer."""
        codigo, dados, erro = self._chamar("patch", "/terminals/v1/setup", json={
            "terminals": [{"id": terminal, "operating_mode": "PDV" if ligado_ao_caixa else "STANDALONE"}]})
        if erro or codigo >= 500 or codigo in (0, 429):
            raise ErroPoint(erro or f"Mercado Pago indisponível agora (HTTP {codigo}).")
        if codigo == 412:
            raise ErroPoint("O caixa desta maquininha no Mercado Pago já tem outra ligada. Cada caixa de lá aceita uma só.")
        if codigo >= 400:
            raise ErroPoint(self._erro(codigo, dados)[1])
