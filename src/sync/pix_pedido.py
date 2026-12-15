"""Pix pelo cardápio (pedido da mesa): o caixa gera a cobrança, mostra o código ao cliente pela nuvem e confere o pagamento.

O Access Token do Mercado Pago fica só no caixa. A nuvem guarda o estado do pedido (`pix.estado`): "gerando" (o cliente
acabou de pedir), "aguardando" (o código está na tela dele) e "pago". Aqui é só rede: roda na thread da busca de pedidos,
sem tocar no banco. Quem lê o token e os dados da loja é `preparar`, na thread da tela.

Um Pix por pedido: a referência (`referencia_pix`) é a chave de idempotência no Mercado Pago, então dois caixas da mesma
loja (ou uma segunda tentativa depois de a rede cair) recebem a mesma cobrança, não duas.
"""
from __future__ import annotations

from datetime import datetime

from src.controllers.pedido_mesa_controller import referencia_pix
from src.pagamentos.mercadopago_pix import Cobranca, MercadoPagoPix
from src.sync import pedidos_online as rede

VALIDADE_MIN = 45      # contada da meia hora cheia: o cliente tem de 15 a 45 minutos para pagar


def preparar(banco) -> dict | None:
    """O que a thread da rede precisa para cobrar. None = esta loja não recebe Pix pelo cardápio (ou falta o e-mail)."""
    from src.controllers.pix_controller import PixController
    from src.core.erros import ErroNegocio
    from src.sync.cardapio_envio import pix_pelo_cardapio
    if not rede.nuvem_ligada(banco) or not pix_pelo_cardapio(banco):
        return None
    try:
        email = PixController(banco).email_pagador()
    except ErroNegocio:
        return None
    loja = banco.valor("SELECT COALESCE(NULLIF(nome_fantasia, ''), razao_social, '') FROM loja WHERE id = 1") or "Loja"
    base, token = rede.acesso(banco)
    return {"token_mp": banco.cfg("pix_mp_token") or "", "email": email, "loja": loja, "base": base, "token": token}


def _meia_hora(agora: datetime | None = None) -> datetime:
    """A validade parte de um horário fixo, para duas tentativas do mesmo pedido mandarem o mesmo corpo ao Mercado Pago."""
    agora = agora or datetime.now()
    return agora.replace(minute=0 if agora.minute < 30 else 30, second=0, microsecond=0)


def _valor_pago(resposta: Cobranca) -> int:
    try:
        return int(round(float(resposta.dados.get("transaction_amount") or 0) * 100))
    except (TypeError, ValueError):
        return 0


def conferido(resposta: Cobranca, pedido: dict) -> bool:
    """O pagamento é mesmo deste pedido: aprovado, com a nossa referência e pelo menos o valor do pedido."""
    return (resposta.situacao == "aprovado" and resposta.dados.get("external_reference") == referencia_pix(pedido["id"])
            and _valor_pago(resposta) >= int(pedido.get("total_cent") or 0) > 0)


def processar(dados: dict, pedidos: list[dict], provedor=None, http=None, agora: datetime | None = None) -> None:
    """Anda com o Pix de cada pedido e deixa em `pedido["pix"]` o estado novo. Marca `conferido` no que o Mercado Pago
    confirmou nesta volta: só esses o caixa oferece para aceitar. Falha de rede: fica como estava e tenta na próxima."""
    mp = provedor or MercadoPagoPix(dados["token_mp"])

    def avisar(pedido: dict, corpo: dict) -> None:
        try:
            resposta = rede._pedir(dados["base"], dados["token"], "POST", f"/v1/pedidos-online/{pedido['id']}/pix", http, corpo)
        except RuntimeError:
            return                                              # a nuvem não soube: a próxima volta repete o aviso
        if resposta.get("estado"):
            pedido["pix"]["estado"] = resposta["estado"]

    for pedido in pedidos:
        pix = pedido.get("pix")
        if not isinstance(pix, dict) or pedido.get("canal") or pedido.get("mesa") is None:
            continue
        estado = pix.get("estado")
        if estado == "gerando":
            total = int(pedido.get("total_cent") or 0)
            if total <= 0:
                avisar(pedido, {"estado": "falhou", "motivo": "Pedido sem valor."})
                continue
            r = mp.criar(total, f"{dados['loja']} - pedido online {pedido.get('numero')} (mesa {pedido['mesa']})",
                         referencia_pix(pedido["id"]), dados["email"], VALIDADE_MIN, _meia_hora(agora))
            if r.situacao in (None, "erro") or not r.copia_cola or not r.provedor_id:
                # Não desfaz o pedido daqui: outro caixa da loja pode ter gerado o código agora mesmo. Sem código em
                # alguns minutos, a nuvem desfaz sozinha e avisa o cliente para pagar no caixa.
                continue
            pix.update({"copia_cola": r.copia_cola, "provedor_id": r.provedor_id})
            avisar(pedido, {"estado": "aguardando", "copia_cola": r.copia_cola, "provedor_id": r.provedor_id})
            if conferido(r, pedido):                            # raro: a mesma cobrança já estava paga
                estado = "aguardando"
            else:
                continue
        if estado in ("aguardando", "pago") and pix.get("provedor_id"):
            r = mp.consultar(str(pix["provedor_id"]))
            if conferido(r, pedido):
                pix.update({"pago_cent": _valor_pago(r), "conferido": True})
                if estado != "pago":
                    avisar(pedido, {"estado": "pago", "provedor_id": str(pix["provedor_id"]), "valor_cent": pix["pago_cent"]})
                    pix["estado"] = "pago"                      # o caixa viu o dinheiro: vale mesmo se a nuvem não ouviu
            elif estado == "aguardando" and r.situacao in ("cancelado", "expirado"):
                avisar(pedido, {"estado": "falhou", "motivo": "O Pix não foi pago a tempo."})
                pix["estado"] = "falhou"


def esperando(pedidos: list[dict]) -> bool:
    """Há cliente com o código na mão (ou esperando o código): a busca passa a rodar mais depressa."""
    return any(isinstance(p.get("pix"), dict) and p["pix"].get("estado") in ("gerando", "aguardando") for p in pedidos)


def pronto_para_o_caixa(pedido: dict) -> bool:
    """Pedido sem Pix pelo cardápio, ou já pago e conferido no Mercado Pago."""
    pix = pedido.get("pix")
    return not isinstance(pix, dict) or (pix.get("estado") == "pago" and bool(pix.get("conferido")))


def devolver(dados: dict, pedido: dict, provedor=None) -> Cobranca:
    """O caixa recusou um pedido já pago: o Pix volta inteiro para o cliente."""
    mp = provedor or MercadoPagoPix(dados["token_mp"])
    return mp.devolver(str(pedido["pix"]["provedor_id"]), referencia_pix(pedido["id"]))
