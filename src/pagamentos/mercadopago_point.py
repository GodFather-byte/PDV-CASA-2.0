"""Maquininha Point do Mercado Pago ligada ao caixa (API de orders, https://www.mercadopago.com.br/developers/pt/docs/mp-point).

O caixa cria a cobrança com o valor certo (`POST /v1/orders`, `type: point`), ela aparece sozinha na maquininha e o caixa acompanha
por `GET /v1/orders/ID` até o fim. Cancelar é `POST /v1/orders/ID/cancel` (a cobrança que já está na tela da maquininha precisa do
cabeçalho `x-allow-cancelable-status`, e nem todo modelo aceita); devolver é `POST /v1/orders/ID/refund`, sempre o valor inteiro, até
90 dias. A maquininha precisa estar no modo PDV (`PATCH /terminals/v1/setup`) e ser religada depois da mudança.

O número do cartão nunca passa por aqui: quem lê o cartão é a maquininha. O dinheiro cai na conta Mercado Pago da loja.
Aqui só tem rede: nada toca no banco, para a tela chamar noutra linha. O contrato foi lido em 31/12/2026; a prova contra o terminal
virtual do Mercado Pago é `python -m tools.testar_point`.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

BASE = "https://api.mercadopago.com"

# status da order -> situação da cobrança no PDV
SITUACOES = {"created": "enviada", "at_terminal": "na_maquininha", "processing": "na_maquininha", "processed": "aprovado",
             "action_required": "conferir", "failed": "recusado", "canceled": "cancelado", "cancelled": "cancelado",
             "expired": "vencida", "refunded": "devolvido"}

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
    "in_review": "O Mercado Pago não disse o motivo. Olhe na maquininha antes de cobrar de novo.",
}

OCUPADA = ("already_queued_order_on_terminal", "already_queued_order_for_terminal")       # a documentação usa os dois nomes
ERROS = {
    **dict.fromkeys(OCUPADA, "A maquininha já tem uma cobrança esperando. Termine ou cancele nela e tente de novo."),
    "forbidden_checking_terminal_owner": "Esta maquininha não é da conta do Mercado Pago deste Access Token.",
    "store_pos_not_found": "A maquininha ainda não tem loja e caixa no Mercado Pago. Ligue os dois no aplicativo ou no site deles.",
    "terminal_not_allowed_action": "Este modelo de maquininha não aceita ficar ligado ao caixa.",
    "cannot_cancel_order": "A cobrança já está na maquininha e só ela cancela.",
}
SEM_CONEXAO = "sem_conexao"        # a cobrança nem saiu do computador: não existe, e dá para mandar outra
NAO_ACHOU = "nao_achou"            # a busca respondeu e não trouxe a cobrança (a documentação só garante a busca nas de internet)
NEM_SAIU = -1                      # no lugar do código HTTP: a conexão nem abriu

_ORDEM = re.compile(r"\bORD[A-Z0-9]{8,}\b")


@dataclass
class Resposta:
    """O que o Mercado Pago respondeu, já traduzido. `situacao` None = não deu para saber (sem internet, serviço fora).
    `referencia` e `valor_cent` são os que ele guardou, para o caixa conferir que a aprovação é da cobrança certa."""
    situacao: str | None
    mensagem: str = ""
    codigo: str = ""
    order_id: str = ""
    referencia: str = ""
    valor_cent: int | None = None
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


def _centavos(reais) -> int | None:
    try:
        return int((Decimal(str(reais)) * 100).to_integral_value())
    except (InvalidOperation, ValueError):
        return None


def _nem_saiu(erro: Exception) -> bool:
    """A conexão nem abriu (sem internet, endereço não achado): o pedido não saiu do computador. Na dúvida, False: queda depois de
    conectar pode ter entregado a cobrança."""
    motivo = getattr(erro.args[0], "reason", None) if erro.args else None
    return bool({type(erro).__name__, type(motivo).__name__}
                & {"ConnectTimeout", "ConnectTimeoutError", "NewConnectionError", "NameResolutionError"})


def referencia_valida(referencia: str) -> str:
    """Letras, números, hífen e sublinhado, até 64: o que o Mercado Pago aceita."""
    return re.sub(r"[^A-Za-z0-9_-]", "-", referencia)[:64]


class MercadoPagoPoint:
    def __init__(self, token: str, http=None):
        if not (token or "").strip():
            raise ValueError("Falta o Access Token do Mercado Pago (Configurações > Pix no caixa).")
        self.cabecalho = {"Authorization": f"Bearer {token.strip()}", "Content-Type": "application/json"}
        if http is None:
            import requests as http
        self.http = http

    # ------------------------------------------------------------ rede
    def _chamar(self, metodo: str, caminho: str, chave: str = "", cabecalho: dict | None = None, **kw) -> tuple[int, dict, str]:
        """(código HTTP, corpo, erro de rede). Código 0 = caiu no caminho e não dá para saber se chegou; NEM_SAIU = não chegou."""
        extras = {"X-Idempotency-Key": chave} if chave else {}
        try:
            r = getattr(self.http, metodo)(BASE + caminho, headers={**self.cabecalho, **extras, **(cabecalho or {})},
                                           timeout=(8, 20), **kw)
        except (OSError, ValueError) as erro:
            return NEM_SAIU if _nem_saiu(erro) else 0, {}, f"Sem conexão com o Mercado Pago ({type(erro).__name__})."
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
            return nome or "unauthorized", "O Mercado Pago recusou o Access Token. Confira em Configurações > Pix no caixa."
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
        if not dados.get("status"):
            return Resposta(None, "O Mercado Pago respondeu sem dizer a situação da cobrança.", dados=dados)
        pagamentos = (dados.get("transactions") or {}).get("payments") or []
        pagamento = pagamentos[0] if pagamentos and isinstance(pagamentos[0], dict) else {}
        meio = pagamento.get("payment_method") or {}
        detalhe = str(pagamento.get("status_detail") or dados.get("status_detail") or "")
        situacao = SITUACOES.get(str(dados["status"]), "enviada")
        parcelas = str(meio.get("installments") or "")
        return Resposta(
            situacao, MOTIVOS.get(detalhe, ""), detalhe, str(dados.get("id") or ""), str(dados.get("external_reference") or ""),
            _centavos(pagamento["amount"]) if pagamento.get("amount") is not None else None, str(meio.get("type") or ""),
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
            "external_reference": referencia_valida(referencia),
            "expiration_time": f"PT{min(max(int(expira_min), 1), 180)}M",
            "transactions": {"payments": [{"amount": valor_em_reais(valor_cent)}]},
            "config": config,
            "description": (descricao or "Venda")[:80],
        }
        codigo, dados, erro = self._chamar("post", "/v1/orders", referencia, json=corpo)
        if codigo == NEM_SAIU:
            return Resposta("erro", "Sem internet no caixa: a cobrança não saiu daqui.", SEM_CONEXAO)
        r = self._ordem(codigo, dados, erro)
        if r.codigo == "idempotency_key_already_used":       # a tentativa anterior chegou lá e a resposta dela se perdeu
            achada = self.procurar(referencia)
            if achada.codigo != NAO_ACHOU:
                return achada
            return Resposta("conferir", "A cobrança já tinha chegado ao Mercado Pago. Olhe na maquininha: ela foi aprovada?", r.codigo)
        if r.codigo in OCUPADA:
            achada = _ORDEM.search(json.dumps(r.dados))
            if achada:
                atual = self.consultar(achada.group(0))
                if atual.situacao is None or atual.referencia == referencia_valida(referencia):
                    return atual                             # é a nossa (ou pode ser): não diz que é de outra
        return r

    def procurar(self, referencia: str) -> Resposta:
        """A cobrança pela referência do caixa, quando a resposta da criação se perdeu. Não achar é "não sei", nunca "não existe"."""
        agora, formato = datetime.now(timezone.utc), "%Y-%m-%dT%H:%M:%SZ"
        codigo, dados, erro = self._chamar("get", "/v1/orders", params={      # com folga: relógio de computador de loja erra
            "external_reference": referencia_valida(referencia), "begin_date": (agora - timedelta(days=5)).strftime(formato),
            "end_date": (agora + timedelta(days=1)).strftime(formato)})
        lista = dados.get("data") if 0 < codigo < 400 else None
        for ordem in lista if isinstance(lista, list) else []:
            if isinstance(ordem, dict) and ordem.get("external_reference") == referencia_valida(referencia) and ordem.get("id"):
                return self.consultar(str(ordem["id"]))
        return Resposta(None, erro or "O Mercado Pago não disse se a cobrança chegou à maquininha.",
                        NAO_ACHOU if isinstance(lista, list) else "")

    def consultar(self, order_id: str) -> Resposta:
        return self._ordem(*self._chamar("get", f"/v1/orders/{order_id}"))

    def cancelar(self, order_id: str) -> Resposta:
        """Pede o cancelamento e diz como a cobrança ficou. `cancelando` = a maquininha recebeu o pedido e ainda pode aprovar:
        continue consultando. "erro" com `cannot_cancel_order` = só no botão dela."""
        codigo, dados, erro = self._chamar("post", f"/v1/orders/{order_id}/cancel", str(uuid.uuid4()),
                                           {"x-allow-cancelable-status": "at_terminal"})
        r = self._ordem(codigo, dados, erro)
        r.order_id = r.order_id or order_id
        if r.situacao in (None, "cancelado"):
            return r
        atual = self.consultar(order_id)
        if atual.situacao in ("enviada", "na_maquininha", None):
            if codigo >= 400:
                return r
            atual.situacao, atual.cancelando, atual.order_id = atual.situacao or "na_maquininha", True, order_id
        return atual                                         # aprovou, venceu ou já estava cancelada

    def devolver(self, order_id: str) -> Resposta:
        """Sempre o valor inteiro. Pedir de novo não devolve duas vezes: a já devolvida é recusada, e a consulta diz isso."""
        r = self._ordem(*self._chamar("post", f"/v1/orders/{order_id}/refund", str(uuid.uuid4())))
        if r.situacao in (None, "devolvido"):
            return r
        atual = self.consultar(order_id)
        return atual if atual.situacao == "devolvido" or r.situacao != "erro" else r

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
