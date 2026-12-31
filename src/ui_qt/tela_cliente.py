"""A tela do cliente: um segundo monitor (ou uma TV) virado para quem compra.

Vendendo, mostra os itens, o total e o que foi economizado; no Pix, o QR grande; ao fechar, o troco. Com o caixa parado, vira a
vitrine da loja. O que aparece sai de `tela_cliente_controller`, que já deixa de fora o que não é do cliente; o desenho é de
`desenho_cliente`.

Duas garantias, porque um erro aqui para a loja: a janela nunca recebe foco, tecla nem clique (o leitor de código continua
digitando no caixa) e nunca cobre o caixa: fica fora do monitor em que ele está e do principal do Windows, onde os programas
abrem. Sem outro monitor, ou com o cabo solto, ela some na hora.
"""
from __future__ import annotations

import logging
import sys
import time

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtGui import QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import QWidget

from src.controllers import tela_cliente_controller as dados
from src.controllers.tela_cliente_controller import Quadro
from src.core import edicao
from src.ui_qt.desenho_cliente import Desenho, Vitrine

log = logging.getLogger("pdv.tela_cliente")

PAGINA_MS = 9_000                   # cada página da vitrine
OBRIGADO_MS = 9_000                 # o troco fica à vista, se ninguém começar outra venda antes
CONFERIR_MS = 20_000                # configuração, cabo e promoções (a das 18h começa às 18h)
VENDIDOS_S = 1_800                  # quais são os mais vendidos (30 dias de venda) muda devagar; o preço deles é relido sempre
MENORES = "Venda proibida para menores de 18 anos"
SEM_MONITOR = ("Nenhum segundo monitor agora. Ligue o monitor ou a TV no computador e, no Windows, aperte a tecla Windows + P e "
               "escolha Estender.")


def escolher_monitor(monitores: list, do_caixa, principal, atual=None):
    """O monitor do cliente: nunca o do caixa, nem o principal do Windows, nem um que repita a imagem deles. Fica no mesmo
    enquanto ele existir."""
    ocupados = [m for m in (do_caixa, principal) if m is not None]
    livres = [m for m in monitores if ocupados and not any(m == o or m.geometry().intersects(o.geometry()) for o in ocupados)]
    return atual if atual in livres else livres[0] if livres else None


def manter_aceso(ligado: bool) -> None:
    """Com a tela do cliente aberta, o Windows não apaga os monitores por falta de uso: apagada, ela não anuncia nada."""
    if sys.platform != "win32":
        return
    import ctypes
    continuo, sistema, tela = 0x80000000, 0x1, 0x2
    ctypes.windll.kernel32.SetThreadExecutionState(continuo | sistema | tela if ligado else continuo)


class TelaCliente(QWidget):
    """A janela. Só desenha o quadro que recebe."""

    def __init__(self):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint
                         | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)      # fechar o caixa encerra o programa mesmo com ela aberta
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setCursor(Qt.CursorShape.BlankCursor)
        self.setWindowTitle("Tela do cliente")
        self.setObjectName("tela_cliente")
        self.desenho = Desenho()
        self.quadro, self.vitrine, self.pagina = Quadro(), Vitrine(), 0
        self._falhou = False

    def ir_para(self, monitor) -> None:
        """Ocupa o monitor inteiro. Sem `showFullScreen`: ele pede o foco para a janela, e o foco é do caixa."""
        self.hide()
        self.setWindowState(Qt.WindowState.WindowNoState)
        self.setScreen(monitor)
        self.setGeometry(monitor.geometry())
        self.setWindowState(Qt.WindowState.WindowFullScreen)
        self.setVisible(True)

    def paintEvent(self, _evento) -> None:
        pintor = QPainter(self)
        try:
            self.desenho.pintar(pintor, self.width(), self.height(), self.quadro, self.vitrine, self.pagina)
        except Exception:  # noqa: BLE001 - erro de desenho não pode virar uma janela de erro para o operador a cada pintura
            if not self._falhou:
                log.exception("A tela do cliente não pôde ser desenhada.")
            self._falhou = True
        finally:
            pintor.end()


class SegundaTela(QObject):
    """Abre, fecha e atualiza a tela do cliente. Uma por programa; o caixa avisa o que está vendendo."""

    def __init__(self, banco, janela_do_caixa=lambda: None, monitores=QGuiApplication.screens):
        super().__init__()
        self.banco, self._janela_do_caixa, self._monitores = banco, janela_do_caixa, monitores
        self.janela: TelaCliente | None = None
        self._monitor = None
        self._no_pix = False
        self._vendidos: tuple = (0.0, None, [])          # quando leu, com qual escolha, o que leu
        self._fotos: dict = {}
        self._relogio = self._novo_relogio(CONFERIR_MS, self.conferir)
        self._paginas = self._novo_relogio(PAGINA_MS, self._virar_pagina)
        self._despedida = self._novo_relogio(OBRIGADO_MS, self._fim_da_despedida, uma_vez=True)
        aplicacao = QGuiApplication.instance()
        for sinal in (aplicacao.screenAdded, aplicacao.screenRemoved, aplicacao.primaryScreenChanged):
            sinal.connect(self._monitores_mudaram)

    def _novo_relogio(self, ms: int, acao, uma_vez: bool = False) -> QTimer:
        relogio = QTimer(self)
        relogio.setInterval(ms)
        relogio.setSingleShot(uma_vez)
        relogio.timeout.connect(acao)
        return relogio

    # -------------------------------------------------------------- ligar e desligar
    def iniciar(self) -> None:
        self._relogio.start()
        self.conferir()

    def parar(self) -> None:
        for relogio in (self._relogio, self._paginas, self._despedida):
            relogio.stop()
        self._fechar()

    @property
    def aberta(self) -> bool:
        return self.janela is not None

    def _monitores_mudaram(self, *_) -> None:
        """Cabo ligado ou solto. O Windows joga a janela do monitor que sumiu para o do caixa: ela some antes de cobrir a venda."""
        if self.janela is not None:
            self.janela.hide()
        if self._relogio.isActive():
            QTimer.singleShot(0, self.conferir)

    def _monitores_do_caixa(self) -> tuple:
        """(onde está a janela que o operador usa, o principal do Windows)."""
        janela = self._janela_do_caixa()
        return janela.screen() if janela is not None else None, QGuiApplication.primaryScreen()

    def monitor_livre(self):
        """Onde a tela abriria agora, ou None (sem outro monitor, ou com o Windows repetindo a mesma imagem nos dois)."""
        return escolher_monitor(list(self._monitores()), *self._monitores_do_caixa(), self._monitor)

    def situacao(self) -> str:
        """Para as Configurações: se há onde a tela aparecer e, se não há, o que fazer."""
        monitor = self.monitor_livre()
        if monitor is not None:
            return f"Segundo monitor encontrado ({monitor.geometry().width()} × {monitor.geometry().height()})."
        if len(self._monitores()) > 1:
            return ("Há outro monitor, mas o caixa está aberto nele. Deixe o caixa no monitor principal do Windows; o outro fica "
                    "para o cliente.")
        return SEM_MONITOR

    def conferir(self) -> None:
        """Deixa a tela do jeito que a configuração e os cabos mandam agora. Enfeite: se falhar, o caixa segue sem ela."""
        try:
            monitor = self.monitor_livre() if dados.ligada(self.banco) else None
            if monitor is None:
                self._fechar()
                return
            if self.janela is None:
                self.janela = TelaCliente()
                manter_aceso(True)
            if monitor != self._monitor or not self.janela.isVisible() or self.janela.geometry() != monitor.geometry():
                self._monitor = monitor
                self.janela.ir_para(monitor)
            self._reler()
        except Exception:  # noqa: BLE001
            log.exception("A tela do cliente não pôde ser aberta.")
            self._fechar()

    def _fechar(self) -> None:
        self._monitor = None
        self._no_pix = False
        self._paginas.stop()
        if self.janela is not None:
            self.janela.hide()
            self.janela.deleteLater()
            self.janela = None
            manter_aceso(False)

    def vestir(self) -> None:
        """A logo ou a cor da loja mudou."""
        if self.janela is not None:
            self.janela.desenho.vestir()
            self.janela.update()

    # -------------------------------------------------------------- vitrine
    def _reler(self) -> None:
        nova = montar_vitrine(self.banco, self._mais_vendidos(), self._fotos)
        if nova != self.janela.vitrine:
            self.janela.vitrine, self.janela.pagina = nova, 0
            self.janela.update()
        self._girar()

    def _mais_vendidos(self) -> list:
        escolha = dados.vitrine_escolhida(self.banco)
        quando, com, produtos = self._vendidos
        if com != escolha or time.monotonic() - quando > VENDIDOS_S:
            produtos = dados.mais_vendidos(self.banco) if escolha == "produtos" else []
            self._vendidos = (time.monotonic(), escolha, produtos)
        return dados.mais_pedidos(self.banco, produtos)

    def _girar(self) -> None:
        gira = self.janela is not None and self.janela.quadro.fase == "vitrine" and len(self.janela.vitrine.paginas) > 1
        if gira != self._paginas.isActive():
            self._paginas.start() if gira else self._paginas.stop()

    def _virar_pagina(self) -> None:
        if self.janela is not None and self.janela.vitrine.paginas:
            self.janela.pagina = (self.janela.pagina + 1) % len(self.janela.vitrine.paginas)
            self.janela.update()

    # -------------------------------------------------------------- o que o caixa avisa
    def mostrar(self, quadro: Quadro) -> None:
        """A venda da vez. O QR do Pix não sai da tela até o caixa dizer, e o caixa vazio não apaga o troco."""
        if self.janela is None or self._no_pix:
            return
        if quadro.fase == "vitrine" and self.janela.quadro.fase == "obrigado" and self._despedida.isActive():
            return
        self._por(quadro)

    def _por(self, quadro: Quadro) -> None:
        self._despedida.stop()
        if quadro.fase == "obrigado":
            self._despedida.start()
        if quadro != self.janela.quadro:
            self.janela.quadro = quadro
            self.janela.update()
        self._girar()

    def pix(self, copia_cola: str, valor_cent: int) -> None:
        if self.janela is not None and copia_cola:
            self._por(dados.quadro_do_pix(copia_cola, valor_cent))
            self._no_pix = True

    def fim_do_pix(self) -> None:
        self._no_pix = False

    def obrigado(self, venda: dict) -> None:
        if self.janela is not None and venda.get("modalidade") in ("balcao", "mesa") and venda.get("total_cent"):
            self._por(dados.quadro_de_obrigado(venda))

    def _fim_da_despedida(self) -> None:
        if self.janela is not None and self.janela.quadro.fase == "obrigado":
            self._por(Quadro())


def montar_vitrine(banco, mais_vendidos: list, guardadas: dict | None = None, *, escolha: str | None = None,
                   mensagem: str | None = None, link: tuple[str, str] | None = None) -> Vitrine:
    """A vitrine com as promoções da hora, os textos e as fotos. `guardadas` evita reler a foto que não mudou; os outros
    valem no lugar do que está gravado (a amostra das Configurações)."""
    from src.controllers.config_controller import ConfigController
    promocoes = dados.promocoes_da_hora(banco) if (escolha or dados.vitrine_escolhida(banco)) != "logo" else []
    fotos = _fotos(banco, [o.produto_id for o in (*promocoes, *mais_vendidos)], {} if guardadas is None else guardadas)
    return Vitrine(promocoes, mais_vendidos, dados.mensagem(banco) if mensagem is None else mensagem,
                   dados.link(banco) if link is None else link, ConfigController(banco).nome_loja(),
                   MENORES if edicao.atual().chave in ("willpdv", "willadega") else "", fotos)


def _fotos(banco, produtos: list[int], guardadas: dict) -> dict:
    """produto -> foto. Cada foto guardada lembra o conteúdo dela: trocada no cadastro, aparece a nova."""
    produtos = list(dict.fromkeys(produtos))
    if not produtos:
        return {}
    marcas = ",".join("?" * len(produtos))
    atuais = {int(l["produto_id"]): l["sha256"] for l in banco.todos(
        f"SELECT produto_id, sha256 FROM produto_fotos WHERE produto_id IN ({marcas})", tuple(produtos))}
    for produto in [p for p, (sha, _) in guardadas.items() if atuais.get(p) != sha]:
        del guardadas[produto]
    for produto, sha in atuais.items():
        if produto not in guardadas:
            imagem = QPixmap()
            imagem.loadFromData(bytes(banco.valor("SELECT imagem FROM produto_fotos WHERE produto_id = ?", (produto,)) or b""))
            guardadas[produto] = (sha, imagem)
    return {produto: foto for produto, (_, foto) in guardadas.items() if not foto.isNull()}
