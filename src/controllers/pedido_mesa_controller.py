"""Importação idempotente de pedidos online de mesa, sempre pelo CaixaController."""
from src.core import edicao, formatacao as fmt
from src.core.erros import ErroNegocio


def referencia_pix(pedido_id) -> str:
    """A mesma no Mercado Pago (chave de idempotência e referência externa) e em `pix_cobrancas`: um Pix por pedido."""
    return f"willpdv-pedido-online-{int(pedido_id)}"


def _lancar_pix(ctrl, pedido, venda_id) -> None:
    """O pedido chegou pago pelo cardápio: o Pix entra como pagamento na conta da mesa, na mesma transação dos itens.
    Só vale o que o caixa conferiu no Mercado Pago (`pix.conferido`, posto por `src/sync/pix_pedido.py`)."""
    pix = pedido.get("pix")
    if not isinstance(pix, dict):
        return
    b = ctrl.banco
    valor = pix.get("pago_cent")
    if pix.get("estado") != "pago" or not pix.get("conferido") or type(valor) is not int or valor <= 0:
        raise ErroNegocio("O Pix deste pedido ainda não foi confirmado pelo Mercado Pago. Espere a confirmação.")
    from src.fiscal import nfce
    forma = next((f["id"] for f in b.todos("SELECT id, tipo, forma_fiscal FROM tipos_pagamento WHERE ativo = 1 AND caixa = 1 "
                                           "ORDER BY id") if nfce.forma_fiscal(f["tipo"], f["forma_fiscal"]) == "17"), None)
    if forma is None:
        raise ErroNegocio("Não há forma de pagamento Pix ativa no caixa para lançar o Pix deste pedido "
                          "(Cadastros > Formas de pagamento).")
    pagamento_id = ctrl.caixa.adicionar_pagamento(venda_id, forma, valor)
    b.inserir("pix_cobrancas", {
        "venda_id": venda_id, "valor_cent": valor, "referencia": referencia_pix(pedido["id"]),
        "provedor_id": str(pix.get("provedor_id") or "") or None, "situacao": "aprovado",
        "mensagem": f"Pago pelo cardápio (pedido online {pedido.get('numero')})"[:300], "pagamento_id": pagamento_id,
        "operador_id": ctrl.operador_id, "criada_em": fmt.agora(), "aprovada_em": fmt.agora()})


def _fechar_pago(ctrl, venda_id) -> str:
    """Pedido pago pelo cardápio numa mesa sem conta: a venda fecha na hora (o cliente já pagou e o caixa só confere).
    Não cobra serviço: o cliente pagou o total que o cardápio mostrou. Devolve "" quando fechou, ou o motivo de a
    conta ter ficado aberta (sem turno, garçom obrigatório...), para a tela avisar."""
    b = ctrl.banco
    try:
        with b.transacao():
            b.executar("UPDATE vendas SET servico_manual = 1, servico_cent = 0 WHERE id = ?", (venda_id,))
            ctrl.caixa.fechar(venda_id)
    except ErroNegocio as e:
        return str(e)
    return ""


def importar(ctrl, pedido):
    b = ctrl.banco
    mesa, pedido_id = pedido.get("mesa"), pedido.get("id")
    if edicao.atual().chave not in {"willrestaurante", "willadega"} or not b.cfg_bool("usar_mesas"):
        raise ErroNegocio("Pedido online de mesa não está disponível nesta edição.")
    if type(mesa) is not int or not 1 <= mesa <= b.cfg_int("num_mesas", 0):
        raise ErroNegocio("Mesa fora da configuração da loja.")
    if type(pedido_id) is not int or pedido_id <= 0:
        raise ErroNegocio("Pedido de mesa sem identificação da nuvem.")
    with b.transacao():
        existente = b.um("SELECT venda_id FROM pedidos_mesa_importados WHERE pedido_id = ?", (pedido_id,))
        if existente:
            return {"venda_id": existente["venda_id"], "faltando": [], "ja_existia": True}
        itens = pedido.get("itens")
        if not isinstance(itens, list) or not itens:
            raise ErroNegocio("Pedido de mesa sem itens.")
        venda_id, conta_nova = ctrl.caixa.abrir_mesa(mesa, comanda=False)
        item_ids = []
        for i in itens:
            p = ctrl.produtos.buscar_codigo(str(i.get("codigo") or ""))
            if p is None:
                raise ErroNegocio("Produto do pedido não encontrado. Recuse e confira com o cliente.")
            try:
                qtd = fmt.validar_qtd(i.get("qtd"))
            except (ValueError, TypeError):
                raise ErroNegocio("Quantidade inválida no pedido.") from None
            from src.controllers.opcoes_produto_controller import OpcoesProdutoController
            opcoes_ids = OpcoesProdutoController(b).conferir_pedido(p["id"], i)
            item_ids.append(ctrl.caixa.adicionar_item(venda_id, p["id"], qtd,
                                     observacao=(pedido.get("observacao") or "")[:200],
                                     temperatura=i.get("temperatura") or "natural",
                                     opcoes_ids=opcoes_ids))
        b.executar("INSERT INTO pedidos_mesa_importados(pedido_id, venda_id, criado_em) VALUES (?,?,?)",
                   (pedido_id, venda_id, fmt.agora()))
        _lancar_pix(ctrl, pedido, venda_id)
        b.log("pedido_mesa_aceito", f"Pedido {pedido_id}: mesa {mesa}, venda {venda_id}", ctrl.operador_id)
    resultado = {"venda_id": venda_id, "faltando": [], "ja_existia": False, "item_ids": item_ids}
    if isinstance(pedido.get("pix"), dict):
        # Já pago: não fica nada para receber. Mesa que já tinha conta continua aberta, com o Pix abatido.
        motivo = _fechar_pago(ctrl, venda_id) if conta_nova else "a mesa já tinha conta aberta; o Pix entrou como pagamento nela."
        resultado.update(pago=True, fechada=not motivo, motivo_aberta=motivo)
    return resultado
