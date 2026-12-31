"""Pedido online no caixa (Will Adega): o botão "🛵 Pedidos online" acende quando chega pedido do cardápio.

A busca na nuvem roda a cada 30 s em segundo plano (o caixa nunca espera a rede). Pedido novo apita e aparece no botão.
Atender: escolher o pedido, ver os itens e Aceitar (vira a entrega do F6, já preenchida, com o preço do caixa) ou Recusar
com o motivo (o cliente vê no cardápio). Se a nuvem não responder ao aceitar, a entrega fica no caixa e a próxima busca
avisa a nuvem de novo (aceitar é idempotente nos dois lados).
"""
from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QApplication, QPushButton

from src.controllers.pedido_online_controller import detalhe, marca, resumo
from src.database import rede as ligacao
from src.sync import pedidos_online as rede
from src.sync import pix_pedido

_SEM_CAIXA_PRINCIPAL = "Sem ligação com o caixa principal. Os pedidos online tentam de novo em instantes."

INTERVALO_MS = 30_000
INTERVALO_PIX_MS = 10_000          # loja que recebe Pix pelo cardápio: o cliente espera o código na tela dele
INTERVALO_PIX_ESPERANDO_MS = 5_000  # há cliente com o código na mão: confere o pagamento mais depressa


class VigiaPedidosOnline(QObject):
    chegou = Signal(list, str)          # pedidos, erro (vazio = ok); emitido da thread da rede

    def __init__(self, ctx, botao: QPushButton, janela=None, intervalo_ms: int = INTERVALO_MS):
        super().__init__(botao)
        self.ctx = ctx
        self.botoes = [botao]
        self.ouvintes = [janela] if janela is not None else []
        self.pedidos: list[dict] = []
        self.vistos: set[int] = set()
        self.erro = ""
        self._buscando = False
        self._sem_principal = False
        self._intervalo_ms = intervalo_ms
        self.chegou.connect(self._receber)
        self.timer = QTimer(self)
        self.timer.setInterval(intervalo_ms)
        self.timer.timeout.connect(self.buscar)
        self._mostrar()
        if self._sem_principal or self.ligado():
            self.timer.start()
            if not self._sem_principal:
                QTimer.singleShot(1500, self.buscar)

    def registrar(self, botao: QPushButton, janela=None) -> None:
        """O menu principal e a janela do caixa dividem o mesmo vigia, para o apito não sair duas vezes."""
        if botao not in self.botoes:
            self.botoes.append(botao)
        if janela is not None and janela not in self.ouvintes:
            self.ouvintes.append(janela)
        self._mostrar()

    def ligado(self) -> bool:
        self._sem_principal = False
        try:
            with ligacao.consulta_de_tela():
                return rede.ligado(self.ctx.banco)
        except ligacao.ErroLigacao as falha:
            self._sem_principal = True
            self.erro = _SEM_CAIXA_PRINCIPAL
            ligacao.registrar_queda("pedidos online", falha)
            return False
        except Exception:  # noqa: BLE001 - o botão some, o caixa segue
            return False

    def buscar(self, sincrono: bool = False, http=None, provedor=None) -> None:
        try:
            with ligacao.consulta_de_tela():
                if not self.ligado():
                    self.pedidos = []
                    self._mostrar()
                    return
                if self._buscando:
                    return
                origens = rede.fontes(self.ctx.banco)      # nuvem (QR e mesa) e Insta-BDelivery (entrega e retirada)
                try:                                        # token e dados da loja são lidos aqui: a thread não toca no banco
                    self.dados_pix = pix_pedido.preparar(self.ctx.banco)
                except ligacao.ErroLigacao:
                    raise
                except Exception:  # noqa: BLE001 - sem Pix pelo cardápio nesta volta; os outros pedidos seguem
                    self.dados_pix = None
                dados_pix = self.dados_pix
        except ligacao.ErroLigacao as falha:
            self._buscando = False
            self.erro = _SEM_CAIXA_PRINCIPAL
            self._mostrar()
            ligacao.registrar_queda("pedidos online", falha)
            return

        def trabalhar():
            try:
                pedidos, erro = rede.consultar_fontes(origens, http)
                if dados_pix and pedidos:
                    try:                            # gera o código, confere o pagamento e avisa a nuvem (só rede)
                        pix_pedido.processar(dados_pix, pedidos, provedor, http)
                    except Exception:  # noqa: BLE001 - o Pix tenta de novo na próxima volta
                        pass
            except Exception as e:  # noqa: BLE001 - sem rede: tenta de novo na próxima volta
                pedidos, erro = [], str(e)
            try:
                self.chegou.emit(pedidos, erro)
            except RuntimeError:                    # a janela fechou enquanto a nuvem respondia
                pass

        self._buscando = True
        if sincrono:
            trabalhar()
        else:
            threading.Thread(target=trabalhar, name="pedidos-online", daemon=True).start()

    def _receber(self, pedidos: list, erro: str) -> None:
        try:
            with ligacao.consulta_de_tela():
                self._receber_pedidos(pedidos, erro)
        except ligacao.ErroLigacao as falha:
            self._buscando = False
            self.erro = _SEM_CAIXA_PRINCIPAL
            self._mostrar()
            ligacao.registrar_queda("pedidos online", falha)

    def _receber_pedidos(self, pedidos: list, erro: str) -> None:
        self._buscando = False
        self.erro = erro
        # Pix pelo cardápio: enquanto o cliente espera o código ou paga, a busca roda mais depressa.
        dados_pix = getattr(self, "dados_pix", None)
        intervalo = (INTERVALO_PIX_ESPERANDO_MS if pix_pedido.esperando(pedidos)
                     else min(self._intervalo_ms, INTERVALO_PIX_MS) if dados_pix else self._intervalo_ms)
        if self.timer.interval() != intervalo:
            self.timer.setInterval(intervalo)
        # Pedido com Pix pelo cardápio só vai para o caixa depois de pago e conferido no Mercado Pago.
        pedidos = [p for p in pedidos if pix_pedido.pronto_para_o_caixa(p)]
        if erro and not pedidos:                    # com um canal fora do ar, os pedidos do outro seguem na tela
            self._mostrar()
            return
        pendentes = []
        for p in pedidos:
            if self.ctx.pedidos_online.ja_importado(p.get("numero"), p.get("id"), p.get("canal") or ""):
                try:                                    # aceito no caixa, mas a nuvem não soube: avisa de novo
                    rede.aceitar(self.ctx.banco, p["id"])
                    continue
                except RuntimeError:
                    pass
            pendentes.append(p)
        novos = [p for p in pendentes if p["id"] not in self.vistos]
        self.vistos |= {p["id"] for p in pendentes}
        self.pedidos = pendentes
        try:
            rede.empurrar_avisos(self.ctx.banco)
        except ligacao.ErroLigacao:
            raise
        except Exception:  # noqa: BLE001 - o aviso ao cliente espera a próxima busca
            pass
        self._mostrar()
        if novos:
            QApplication.beep()
            texto = f"🛵 Pedido online novo: {resumo(novos[-1])}. Clique em Pedidos online."
            for janela in self.ouvintes:
                avisar = getattr(janela, "avisar", None)
                if callable(avisar):
                    try:
                        avisar(texto)
                    except RuntimeError:            # janela do caixa já destruída: sai da lista
                        self.ouvintes = [o for o in self.ouvintes if o is not janela]

    def _botoes_vivos(self) -> list:
        vivos = []
        for botao in self.botoes:
            try:
                botao.objectName()
            except RuntimeError:
                continue
            vivos.append(botao)
        self.botoes = vivos
        return vivos

    def _mostrar(self) -> None:
        ligado = self.ligado()
        botoes = self._botoes_vivos()
        if not botoes:
            return
        n = len(self.pedidos)
        texto = f"🛵 {n} pedido{'s' if n != 1 else ''} online" if n else "🛵 Pedidos online"
        for botao in botoes:
            botao.setVisible(ligado)
            if not ligado:
                continue
            botao.setText(texto)
            botao.setObjectName("rosa" if n else "neutro")
            botao.style().unpolish(botao)
            botao.style().polish(botao)
            botao.setToolTip(self.erro or "Pedidos feitos no cardápio pelo celular")

    def retirar(self, pedido_id: int) -> None:
        self.pedidos = [p for p in self.pedidos if p["id"] != pedido_id]
        self._mostrar()


def _devolver_pix(janela, vigia: VigiaPedidosOnline, pedido: dict) -> bool:
    """Recusar um pedido já pago devolve o Pix. Sem a devolução confirmada, o pedido não é recusado: o dinheiro do
    cliente não pode ficar sem dono."""
    from src.core import formatacao as fmt
    dialogos = janela.dialogos
    valor = fmt.fmt_brl(int(pedido["pix"].get("pago_cent") or pedido.get("total_cent") or 0))
    if not dialogos.confirmar("Pedido já pago", f"Este pedido foi pago no Pix ({valor}).\n"
                              "Ao recusar, o valor é devolvido ao cliente pelo Mercado Pago.\n\nDevolver e recusar?"):
        return False
    dados = getattr(vigia, "dados_pix", None) or pix_pedido.preparar(janela.ctx.banco)
    try:
        resposta = pix_pedido.devolver(dados, pedido) if dados else None
    except Exception:  # noqa: BLE001 - a tela explica; nada é recusado
        resposta = None
    if resposta is None or resposta.situacao != "devolvido":
        dialogos.erro("Pedido já pago", "Não consegui devolver o Pix agora"
                      + (f": {resposta.mensagem}" if resposta is not None and resposta.mensagem else ".")
                      + "\nO pedido continua na lista. Tente de novo, ou devolva pelo aplicativo do Mercado Pago "
                        "antes de recusar.")
        return False
    janela.ctx.banco.log("pedido_online_pix_devolvido",
                         f"Pedido {pedido.get('numero')}: Pix {pedido['pix'].get('provedor_id')} devolvido ({valor})",
                         getattr(janela.ctx, "operador_id", None))
    return True


def _rotulo_aceitar(pedido: dict) -> str:
    if not pedido.get("mesa"):
        return "Aceitar: vira entrega no caixa"
    if (pedido.get("pix") or {}).get("estado") == "pago":
        return f"Conferir: já pago no Pix (mesa {pedido['mesa']}), mandar para a cozinha"
    return f"Aceitar: lançar na mesa {pedido['mesa']}"


def atender(janela, vigia: VigiaPedidosOnline) -> None:
    """Botão do caixa: escolhe o pedido e aceita (vira entrega) ou recusa (com o motivo)."""
    dialogos = janela.dialogos
    if not vigia.pedidos:
        vigia.buscar(sincrono=True)
    if not vigia.pedidos:
        dialogos.aviso("Pedidos online", vigia.erro or "Nenhum pedido novo agora.")
        return
    pid = dialogos.escolher("Pedidos online", "Escolha o pedido:", [(p["id"], resumo(p)) for p in vigia.pedidos])
    pedido = next((p for p in vigia.pedidos if p["id"] == pid), None)
    if pedido is None:
        return
    acao = dialogos.escolher(f"Pedido online #{pedido['numero']}", detalhe(pedido) + "\n\nO que fazer?", [
        ("aceitar", _rotulo_aceitar(pedido)), ("recusar", "Recusar e avisar o cliente")])
    if acao == "aceitar":
        atual = janela.ctx.caixa.obter(janela.venda_id) if janela.venda_id else None
        if (not pedido.get("mesa") or (atual and atual["modalidade"] == "balcao")) and not janela._exigir_venda_vazia():
            return
        ok, r = janela._executar(janela.ctx.pedidos_online.importar, pedido)
        if not ok:
            return
        try:
            rede.aceitar(janela.ctx.banco, pedido["id"])
            janela.ctx.banco.executar(
                "UPDATE pedidos_mesa_importados SET aviso_ok = 1 WHERE pedido_id = ? AND aviso = 'aceito'",
                (pedido["id"],))
            janela.ctx.banco.executar(
                "UPDATE vendas SET pedido_online_aviso_ok = 1 WHERE id = ? AND pedido_online_aviso = 'aceito'",
                (r["venda_id"],))
        except RuntimeError as e:
            dialogos.aviso("Pedido online", f"{e}\nO pedido já está no caixa; o cliente fica sabendo na próxima busca.")
        vigia.retirar(pedido["id"])
        nome = marca(pedido["numero"], pedido.get("canal") or "")
        if pedido.get("mesa") and r.get("fechada"):
            # Pago no Pix e conferido: a venda já fechou. A cozinha recebe o papel e o caixa volta ao que estava.
            if r.get("item_ids"):
                janela._enviar_remoto(r["item_ids"], r["venda_id"])
            if janela.venda_id == r["venda_id"]:
                janela.venda_id = None
                janela._limpar_entrada()
            janela.recarregar()
            janela.avisar(f"{nome} da mesa {pedido['mesa']}: pago no Pix e conferido. Venda fechada, nada a receber.")
            return
        janela.venda_id = r["venda_id"]
        janela.recarregar()
        if pedido.get("mesa"):
            if r.get("item_ids"):
                janela._enviar_remoto(r["item_ids"])
            if r.get("pago"):
                janela.avisar(f"{nome} já pago no Pix, lançado na mesa {pedido['mesa']}. A conta ficou aberta: "
                              f"{r.get('motivo_aberta')}")
            else:
                janela.avisar(f"{nome} lançado na mesa {pedido['mesa']}.")
            return
        if not r.get("ja_existia"):
            janela._enviar_remoto(None, r["venda_id"])      # lanche ou porção do pedido: a cozinha recebe o papel dela
        emitido, _ = janela._executar(janela.ctx.entregas.emitir_pedido, r["venda_id"])
        if emitido:
            janela._documento_operacao(
                "Pedido de entrega", lambda: janela.ctx.impressao.pedido_entrega(r["venda_id"]),
                f"entrega_{r['venda_id']}", "entrega")
            janela.venda_id = None
            janela._limpar_entrada()
            janela.recarregar()
        janela.avisar(f"{marca(pedido['numero'], pedido.get('canal') or '')} aceito. O pedido de entrega "
                      f"{'foi impresso' if emitido else 'está na tela: emita com F8'}.")
    elif acao == "recusar":
        motivo = dialogos.pedir_texto("Recusar pedido", "Motivo (o cliente vê no cardápio):", padrao="Produto em falta")
        if not (motivo or "").strip():
            return
        if (pedido.get("pix") or {}).get("estado") == "pago" and not _devolver_pix(janela, vigia, pedido):
            return
        try:
            rede.recusar(janela.ctx.banco, pedido["id"], motivo.strip())
        except RuntimeError as e:
            dialogos.erro("Pedido online", str(e))
            return
        vigia.retirar(pedido["id"])
        janela.avisar(f"{marca(pedido['numero'], pedido.get('canal') or '')} recusado.")
