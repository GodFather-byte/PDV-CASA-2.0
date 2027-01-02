"""Caixa em PySide6 (piloto opt-in). Usa o MESMO fluxo de venda do caixa clássico: tudo passa pelo `CaixaController` e pelo
`TurnoController` do contexto; esta tela só lê o que o operador digita, confirma e mostra o resultado.

O que já funciona aqui: abertura do turno (fundo de caixa), venda de balcão, chamar mesa ou comanda (e retomar as abertas),
lançar produto por código, código de barras, atalho ou nome com quantidade, cancelar item, receber pagamentos (troco e
contra-vale), fechar a venda (cupom), cancelar a venda e trocar o turno. Cancelamentos pedem a senha do supervisor quando
a configuração exige, como no caixa clássico.

Comissão das garotas (código 50): lançada na própria linha de entrada (`comissao_na_linha`, padrão) ou pela janela, paga
(acerto com shows, vale e Pix) e cancelada como no caixa clássico; as telas ficam em `src/ui_qt/comissao.py`. A saída sem
consumo (código 1002) libera a comanda vazia e imprime o ticket.

Adega: balcão sem painel de mesas quando desligadas, quantidade antes do código (6*código), cadastro rápido do leitor,
escolha natural/gelada e cascos. Atacado e agrupamento ficam exclusivamente no controlador.
Cascos são itens separados: ao cancelar uma bebida, confira também o casco (e vice-versa).
As operações complementares usam os mesmos controladores e periféricos do caixa.
"""
from __future__ import annotations

import re
import math
import sys
from string import Template

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QComboBox, QDialog, QFormLayout, QFrame, QGridLayout, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
                               QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy, QSpinBox, QStackedWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from src.database import rede
from src.core import formatacao as fmt
from src.controllers.produto_controller import ProdutoController
from src.controllers import ficha_sangria
from src.controllers.comissao_controller import LIMITE_CONFIRMAR_CENT
from src.core.erros import ErroNegocio
from src.core.posicao import exemplos, parece_posicao, rotulo_do_campo
from src.core.posicao import nome as nome_posicao
from src.hardware.impressora_termica import ErroImpressao
from src.hardware.dispositivos import DispositivoIndisponivel
from src.controllers.caixa_controller import LIMITE_PARTES_DIVISAO
from src.core.valor_pagamento import LIMITE_TROCO_CENT, ler_valor_pagamento
from src.ui_qt import comissao
from src.ui_qt.foto_produto import QuadroFoto
from src.ui_qt.painel_mesas import PainelMesas, cores as cores_do_caixa
from src.ui_qt.relogio import RelogioCaixa
from src.ui_qt.tema import por_logo
from src.ui_qt.grade import Grade

PAGINA_SEM_OPERADOR, PAGINA_ABERTURA, PAGINA_VENDA = range(3)
TENTATIVAS_SUPERVISOR = 3
VERDE, AMBAR, VERMELHO = "verde", "ambar", "vermelho"
COR_COMISSAO, COR_COMISSAO_PAGA = "#fff1d6", "#e8f3ea"      # fundo das linhas de comissão marcada na comanda da garota
QTD_ANTES_DO_CODIGO = re.compile(r"(\d+(?:[.,]\d+)?)\s*\*\s*(\S.*)")
# 113Q3 = garota 113 no quarto 3; 113Q = garota 113, o sistema escolhe o quarto. (G113 / G113Q3 também valem.)
QUARTO_GAROTA = re.compile(r"(\d{1,5})\s*[Qq]\s*(\d{0,2})|[Gg]\s*(\d{1,5})(?:\s*[Qq]\s*(\d{1,2}))?")

# Os cartões desenhados à mão e os controles Qt usam a mesma paleta no caixa.
ESTILO_CAIXA = Template("""
QMainWindow, QWidget#fundo, QStatusBar { background: $fundo; color: $texto; }
QFrame#cartao, QFrame#painel_cartoes { background: $quadro; border: 1px solid $quadro_borda; border-radius: 10px; }
QWidget#linha, QLabel { background: transparent; }
QFrame#cabecalho_caixa { background: $quadro; border: 1px solid $quadro_borda; border-radius: 10px; }
QLabel#nome_caixa { color: $texto; font-size: 21px; font-weight: 700; }
QLabel#turno_caixa { color: $suave; font-size: 12px; }
QLabel#bandeira2 { color: $ambar; border: 2px solid $ambar; border-radius: 6px; padding: 2px 8px; font-size: 11pt;
                   font-weight: 800; }
QLabel#aviso_fechamento { color: $ambar; border: 2px solid $ambar; border-radius: 6px; padding: 2px 8px; font-size: 11pt;
                          font-weight: 800; }
QLabel#aviso_fechamento[sinal="vermelho"] { color: $vermelho; border-color: $vermelho; }
QFrame#relogio { background: transparent; border: none; }
QLabel#relogio_hora { font-size: 18pt; font-weight: 700; }
QLabel#relogio_seg { font-size: 10pt; font-weight: 600; color: $detalhe; padding-bottom: 4px; }
QLabel#relogio_data { font-size: 8pt; color: $suave; }
QLabel#titulo { color: $texto; font-size: 13pt; font-weight: 700; }
QLabel#mudo, QLabel#dica { color: $suave; }
QLabel#alerta, QLabel#status[sinal="ambar"] { color: $ambar; font-weight: 600; }
QLabel#status { color: $verde; padding: 2px 6px; font-weight: 600; }
QLabel#status[sinal="vermelho"] { color: $vermelho; }
QPushButton { background: $cartao; color: $texto; border: 1px solid $borda; border-radius: 6px;
              font-size: 10pt; padding: 3px 7px; min-height: 18px; }
QPushButton:hover { background: $cartao2; }
QPushButton#primario { background: $acao; color: $sobre_marca; border-color: $acao; font-weight: 700; padding: 4px 8px; }
QPushButton#primario:hover { background: $sobre_botao; border-color: $sobre_botao; }
QPushButton#cancelar, QPushButton#perigo { color: $vermelho; }
QPushButton#rosa { color: $rosa; }
QPushButton:focus, QLineEdit:focus, QComboBox:focus, QSpinBox:focus { border: 2px solid $foco; }
QPushButton#primario:focus { border: 2px solid $sobre_marca; }
QPushButton:disabled, QPushButton#primario:disabled, QPushButton#cancelar:disabled,
QPushButton#rosa:disabled, QPushButton#perigo:disabled { background: $cartao; color: $mudo; border-color: $quadro_borda; }
QLineEdit, QComboBox, QSpinBox { background: $campo; color: $texto; border: 1px solid $borda;
                                border-radius: 6px; padding: 4px 6px; min-height: 20px; }
QLineEdit#codigo, QLineEdit#quantidade { font-size: 12pt; min-height: 24px; padding: 2px 6px; }
QLineEdit#quantidade { font-weight: 600; }
QPushButton#passo { min-width: 32px; max-width: 32px; min-height: 24px; padding: 0; font-size: 14pt; }
QLabel#achado { background: $selecao; border-radius: 6px; padding: 5px 8px; color: $texto; }
QFrame#resumo_venda { background: $resumo; border: 1px solid $resumo_borda; border-radius: 8px; }
QFrame#resumo_venda QLabel { color: $resumo_texto; }
QFrame#resumo_venda QLabel#total { color: $resumo_total; font-size: 24pt; font-weight: 700; }
QFrame#resumo_venda QLabel#troco { color: $resumo_troco; font-size: 18pt; font-weight: 700; }
QComboBox#forma { font-size: 11pt; font-weight: 600; min-height: 22px; }
QLineEdit#valor { font-size: 13pt; font-weight: 600; min-height: 24px; padding: 3px; }
QLabel#tecla { background: $cartao; color: $texto; border: 1px solid $borda; border-bottom-width: 2px;
               border-radius: 4px; padding: 0 5px; font-size: 8pt; font-weight: 600; }
QLabel#dica { font-size: 9pt; }
QLabel#estado_nuvem { color: $ambar; padding-left: 6px; font-size: 9pt; }
QLabel#estado_nuvem[estado="desligado"] { color: $suave; }
QLabel#estado_nuvem[estado="em_dia"] { color: $verde; }
QLabel#estado_nuvem[estado="falha"] { color: $vermelho; }
QPushButton#navegar { font-size: 13pt; padding: 0 6px; }
QTableWidget#itens, QListWidget { background: $campo; alternate-background-color: $cartao; color: $texto;
                    border: 1px solid $quadro_borda; border-radius: 6px; selection-background-color: $selecao;
                    selection-color: $texto; }
QTableWidget#itens { font-size: 11pt; }
QTableWidget#itens QHeaderView::section { background: $cartao2; color: $suave; font-weight: 600; padding: 5px; border: 0; }
QLabel#vazio { color: $suave; font-size: 11pt; }
""")

# fundo das linhas de comissão marcada na comanda da garota: (a pagar, paga) e o texto de cada uma, por modo
LINHAS_COMISSAO = {"claro": ("#fbe0ee", "#dcebdf", "#8e1452"), "escuro": ("#4a1240", "#12382a", "#ffc4e4")}   # rosa: comissão
# Consumo da garota (código escolhido nas Configurações): vermelho, para não confundir com a comissão (rosa). (a descontar, descontado, texto)
LINHAS_CONSUMO = {"claro": ("#fde0dc", "#ececec", "#b3261e"), "escuro": ("#5a1414", "#2b2b2b", "#ff8a80")}
# Etiqueta da venda no alto da coluna do meio: (fundo, texto, borda) por tipo e modo. A da garota é rosa, como o cartão dela.
ETIQUETAS = {
    "claro": {"garota": ("#fbe0ee", "#a3215f", "#d6488f"), "balcao": ("#dcefe5", "#0b6648", "#4a9a7a"),
              "comanda": ("#e3eaf7", "#2a4a8f", "#7f96c8"), "mesa": ("#e8e3f5", "#54409e", "#8470c8"),
              "outra": ("#f6ebd0", "#74500a", "#b88a1c")},
    "escuro": {"garota": ("#4a1240", "#ffa3d6", "#ff5fb4"), "balcao": ("#0f2c2a", "#5fe0b0", "#2e8f6c"),
               "comanda": ("#121b45", "#9ab9ff", "#34479a"), "mesa": ("#211c4a", "#c4b1ff", "#7d63d6"),
               "outra": ("#33280f", "#ffcf6e", "#a8832b")},
}
# Só os quatro do dia a dia e com textos curtos: a fileira não pode alargar o caixa num monitor de 1366 pontos (as setas
# de comanda já estão nos botões ◀ ▶ e o F3 no menu de Operações).
TECLAS_DICA = (("Enter", "paga"), ("F12", "fecha"), ("Esc", "volta"), ("Del", "cancela"))


def _fmt_qtd(q) -> str:
    """Quantidade com até 4 casas, sem zeros sobrando: 1 -> '1', 0.5 -> '0,5', 1.2345 -> '1,2345'."""
    texto = fmt.fmt_qtd(q, fmt.CASAS_QTD)
    return texto.rstrip("0").rstrip(",") if "," in texto else texto


def ler_dinheiro(texto: str, permitir_zero: bool = False) -> int:
    """Valor digitado -> centavos, com as mesmas proteções do pagamento do caixa clássico (sem letras, sinal, 1e5...).
    Com `permitir_zero`, vazio ou zero valem 0 (fundo de caixa ou gaveta vazia)."""
    s = (texto or "").strip()
    if permitir_zero and (not s or re.fullmatch(r"(?:R\$\s*)?0+(?:[.,]0{1,2})?", s)):
        return 0
    return ler_valor_pagamento(s)


def _vivo(widget) -> bool:
    try:
        from shiboken6 import isValid
    except ImportError:          # pragma: no cover - shiboken6 vem junto com o PySide6
        return True
    return isValid(widget)


class Dialogos:
    """Janelas de pergunta do caixa (todas em português). Os testes trocam por uma versão roteirizada."""

    def __init__(self, pai: QWidget):
        self.pai = pai

    def _mensagem(self, icone, titulo: str, texto: str) -> None:
        caixa = QMessageBox(icone, titulo, texto, QMessageBox.NoButton, self.pai)
        caixa.addButton("OK", QMessageBox.AcceptRole)
        caixa.exec()

    def aviso(self, titulo: str, texto: str) -> None:
        self._mensagem(QMessageBox.Warning, titulo, texto)

    def erro(self, titulo: str, texto: str) -> None:
        self._mensagem(QMessageBox.Critical, titulo, texto)

    def confirmar(self, titulo: str, texto: str, padrao_sim: bool = True) -> bool:
        caixa = QMessageBox(QMessageBox.Question, titulo, texto, QMessageBox.NoButton, self.pai)
        sim = caixa.addButton("Sim", QMessageBox.YesRole)
        nao = caixa.addButton("Não", QMessageBox.NoRole)
        caixa.setDefaultButton(sim if padrao_sim else nao)
        caixa.setEscapeButton(nao)
        caixa.exec()
        return caixa.clickedButton() is sim

    def produto_novo(self, cbarra: str, sugestao: dict, categorias: list[tuple], **opcoes) -> dict | None:
        """A tela do produto novo (nome, categoria, preços, custo, quantidade). None = desistiu."""
        from src.ui_qt.produto_novo import DialogoProdutoNovo
        dlg = DialogoProdutoNovo(self.pai, cbarra, sugestao, categorias, ler_dinheiro, **opcoes)
        return dlg.resultado if dlg.exec() == QDialog.Accepted else None

    def maquininha(self, maq: dict, lancamentos: list[dict] | None = None) -> bool:
        """Conferência do que foi lançado em cartão e Pix (totais e cada lançamento), antes de contar a gaveta.
        False = o operador disse que não confere (ou desistiu) e o turno não fecha."""
        from src.ui_qt.fechamento_turno import DialogoMaquininha
        return DialogoMaquininha(maq, lancamentos, self.pai).exec() == QDialog.Accepted

    def painel_fechamento(self, ctx, res: dict, vias: int, **ganchos) -> None:
        """O resumo do turno depois de fechado (sobra/falta, recebimentos), com Imprimir, arquivo texto e conferência."""
        from src.ui_qt.fechamento_turno import PainelFechamento
        PainelFechamento(ctx, res, vias, parent=self.pai, **ganchos).exec()

    def _entrada(self, titulo: str, rotulo: str) -> QInputDialog:
        dlg = QInputDialog(self.pai)
        dlg.setWindowTitle(titulo)
        dlg.setLabelText(rotulo)
        dlg.setOkButtonText("OK")
        dlg.setCancelButtonText("Cancelar")
        return dlg

    def pedir_texto(self, titulo: str, rotulo: str, senha: bool = False, padrao: str = "") -> str | None:
        dlg = self._entrada(titulo, rotulo)
        dlg.setTextValue(padrao)
        dlg.setTextEchoMode(QLineEdit.Password if senha else QLineEdit.Normal)
        return dlg.textValue() if dlg.exec() == QDialog.Accepted else None

    def pedir_motivo(self, titulo: str, rotulo: str) -> str | None:
        """Motivo do cancelamento: uma tecla (1 a 6) ou um clique nos comuns; o campo aceita qualquer outro."""
        dlg = MotivoRapido(self.pai, titulo, rotulo)
        return dlg.motivo if dlg.exec() == QDialog.Accepted else None

    def escolher(self, titulo: str, rotulo: str, opcoes: list[tuple]):
        """`opcoes` = [(valor, texto)]. Devolve o valor escolhido ou None."""
        if not opcoes:
            return None
        dlg = self._entrada(titulo, rotulo)
        dlg.setComboBoxItems([t for _, t in opcoes])
        dlg.setComboBoxEditable(False)
        if dlg.exec() != QDialog.Accepted:
            return None
        return next((v for v, t in opcoes if t == dlg.textValue()), None)


QUANTIDADES_RAPIDAS = (1, 2, 3, 6, 12)
MOTIVOS_CANCELAMENTO = ("Cliente desistiu", "Lançado errado", "Quantidade errada", "Troca de produto", "Produto em falta",
                        "Produto com defeito")


class MotivoRapido(QDialog):
    def __init__(self, pai: QWidget | None, titulo: str, rotulo: str):
        super().__init__(pai)
        self.motivo = ""
        self.setWindowTitle(titulo)
        self.setMinimumWidth(420)
        coluna = QVBoxLayout(self)
        aviso = QLabel(rotulo)
        aviso.setWordWrap(True)
        coluna.addWidget(aviso)
        self.botoes = []
        for n, texto in enumerate(MOTIVOS_CANCELAMENTO, 1):
            b = QPushButton(f"{n}   {texto}")
            b.setMinimumHeight(38)
            b.setStyleSheet("text-align: left; padding-left: 12px;")
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, t=texto: self._usar(t))
            coluna.addWidget(b)
            self.botoes.append(b)
        self.campo = QLineEdit()
        self.campo.setPlaceholderText("Outro motivo: escreva e tecle Enter")
        self.campo.setMaxLength(200)
        self.campo.returnPressed.connect(lambda: self._usar(self.campo.text()))
        self.campo.installEventFilter(self)
        coluna.addWidget(self.campo)
        cancelar = QPushButton("Voltar sem cancelar (Esc)")
        cancelar.setAutoDefault(False)
        cancelar.clicked.connect(self.reject)
        coluna.addWidget(cancelar)
        self.campo.setFocus()

    def _usar(self, texto: str) -> None:
        self.motivo = texto.strip()
        if self.motivo:
            self.accept()
        else:
            self.campo.setPlaceholderText("Escolha de 1 a 6 ou escreva o motivo")

    def eventFilter(self, alvo, evento):
        """Com o campo vazio, o número é a escolha; depois de começar a escrever, é texto. Tecla presa não escolhe: o
        operador pode estar com a mesma tecla que abriu a janela ainda apertada."""
        if alvo is self.campo and evento.type() == QEvent.KeyPress and not self.campo.text():
            tecla = evento.text()
            if tecla.isdigit() and 1 <= int(tecla) <= len(MOTIVOS_CANCELAMENTO):
                if not evento.isAutoRepeat():
                    self._usar(MOTIVOS_CANCELAMENTO[int(tecla) - 1])
                return True
        return super().eventFilter(alvo, evento)


class Documento(QDialog):
    """Mostra um cupom ou fechamento na tela (modo de impressão 'tela' ou impressora fora). Não bloqueia o caixa."""

    def __init__(self, pai: QWidget, titulo: str, texto: str):
        super().__init__(pai)
        self.setWindowTitle(titulo)
        self.setAttribute(Qt.WA_DeleteOnClose, True)
        caixa = QVBoxLayout(self)
        self.texto = QPlainTextEdit(texto)
        self.texto.setReadOnly(True)
        self.texto.setObjectName("colunas")  # letra de largura fixa, pelo tema: o cupom é montado em colunas
        self.texto.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        caixa.addWidget(self.texto)
        fechar = QPushButton("Fechar")
        fechar.clicked.connect(self.close)
        caixa.addWidget(fechar, alignment=Qt.AlignRight)
        # A janela acompanha a linha mais larga: cupom de 64 colunas não cabe em 460 px, e linha quebrada desmonta as colunas.
        self.texto.ensurePolished()
        medida = self.texto.fontMetrics()
        largura = max((medida.horizontalAdvance(linha) for linha in texto.splitlines()), default=0)
        self.resize(max(460, largura + 80), 560)


def _cartao() -> tuple[QFrame, QVBoxLayout]:
    quadro = QFrame()
    quadro.setObjectName("cartao")
    caixa = QVBoxLayout(quadro)
    caixa.setContentsMargins(8, 6, 8, 6)
    caixa.setSpacing(4)
    return quadro, caixa


def _rotulo(texto: str = "", nome: str | None = None) -> QLabel:
    lbl = QLabel(texto)
    if nome:
        lbl.setObjectName(nome)
    lbl.setWordWrap(True)
    return lbl


class RotuloAdaptavel(QLabel):
    """Título de campo que mostra uma forma mais curta quando a coluna aperta (tela de 1024 pontos), em vez de ficar
    cortado no meio da palavra. O texto guardado (`text()`) continua o inteiro."""

    CURTOS = {"Código ou nome do produto:": ("Código ou nome:", "Produto:"), "Quantidade:": ("Qtd.:",),
              "Preço da bebida (R$):": ("Preço (R$):",)}

    def texto_exibido(self) -> str:
        texto, medida = self.text(), self.fontMetrics()
        largura = self.contentsRect().width()
        if medida.horizontalAdvance(texto) <= largura:
            return texto
        for curto in self.CURTOS.get(texto, ()):
            if medida.horizontalAdvance(curto) <= largura:
                return curto
        return medida.elidedText(texto, Qt.TextElideMode.ElideRight, largura)

    def paintEvent(self, ev) -> None:
        exibido = self.texto_exibido()
        if exibido == self.text():
            super().paintEvent(ev)
            return
        pintor = QPainter(self)
        self.style().drawItemText(pintor, self.contentsRect(), int(self.alignment()), self.palette(), self.isEnabled(),
                                  exibido, self.foregroundRole())
        pintor.end()

class JanelaCaixa(QMainWindow):
    """Caixa Qt. Contrato: `JanelaCaixa(ctx, parent=None).show()` não bloqueia; quem abre guarda a referência.
    Fechar a janela (inclusive na saída da sessão) nunca encerra o turno nem a venda de balcão: ela fica aberta para
    continuar depois. Durante uma gravação o fechamento é recusado (a janela continua visível)."""

    def __init__(self, ctx, parent: QWidget | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.com_mesas = ctx.banco.cfg_bool("usar_mesas", True)
        self._subgrupo_rapido = None
        self.venda_id: int | None = None
        self._venda_da_forma = -1                  # a venda para a qual a forma inicial de pagamento já foi marcada
        self.dialogos = Dialogos(self)
        self.documentos: list[QDialog] = []
        self._ocupado = False
        self._fechando_venda = False
        self._oferecendo_fechamento = False
        self.modo_comissao = False                 # a linha de entrada está lançando comissão (garota nº + valor), não produto
        self._cancelamento_autorizado = None
        self.comissao_marcada: list[dict] = []     # as comissões da comanda da garota que está na tela
        self.consumo_marcado: list[dict] = []      # os drinks dela na comanda (vermelho), descontados no acerto
        self.lancando = "comissao"                 # no modo da linha de entrada: "comissao" ou "consumo" (drink da garota)
        self._divisao: tuple[int, list[int], int] | None = None    # (venda, partes, parte atual) do "Dividir conta"
        self.janela_comissoes = None
        self.janela_fila = None
        self._quantidade_antes = self._caixa_de_adega()
        self.leitor = self._leitor_da_maquina()     # modo leitor óptico (F3): item sem fração entra com quantidade 1
        self.setWindowTitle(f"Caixa - {self._nome_loja()}")
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self._aplicar_estilo()
        self.resize(1240, 760)
        self._montar()
        from src.ui_qt.estado_nuvem import EstadoNuvem
        self.estado_nuvem = EstadoNuvem(ctx.banco, self)
        self.statusBar().addWidget(self.estado_nuvem, 1)
        self._mostrar_maquininha()
        self.recarregar_tudo()

    def _caixa_de_adega(self) -> bool:
        """Na adega todo produto escolhido no teclado ou no mouse passa pela quantidade antes de lançar, também o da lista
        da busca e com o modo leitor ligado (pedido do dono em 30/12). O código de barras lido continua direto no F3."""
        from src.core import edicao
        return edicao.atual().chave == "willadega" or self.ctx.banco.cfg("perfil_operacao") == "adega"

    def _leitor_da_maquina(self) -> bool:
        try:
            return bool(self.ctx.config.maquina()["leitor_optico"])
        except Exception:  # noqa: BLE001 - configuração da máquina ausente: começa sem o modo leitor
            return False

    def _nome_loja(self) -> str:
        try:
            return self.ctx.config.nome_loja()
        except Exception:  # noqa: BLE001 - o título não pode impedir o caixa de abrir
            from src.core import marca
            return marca.nome()

    # ================================================================ layout
    def _montar(self) -> None:
        fundo = QWidget()
        fundo.setObjectName("fundo")
        geral = QVBoxLayout(fundo)
        geral.setContentsMargins(8, 6, 8, 4)
        geral.setSpacing(5)
        topo = QFrame()
        topo.setObjectName("cabecalho_caixa")
        cabecalho = QHBoxLayout(topo)
        cabecalho.setContentsMargins(12, 3, 8, 3)
        self.logo_loja = QLabel()
        cabecalho.addWidget(self.logo_loja)
        self._mostrar_logo()
        identificacao = QVBoxLayout()
        identificacao.setSpacing(0)
        identificacao.addWidget(_rotulo("Frente de caixa", "nome_caixa"))
        self.lbl_cabecalho = _rotulo("", "turno_caixa")
        identificacao.addWidget(self.lbl_cabecalho)
        cabecalho.addLayout(identificacao, 1)
        self.lbl_bandeira2 = _rotulo("BANDEIRA 2", "bandeira2")
        self.lbl_bandeira2.setToolTip("Preço da noite ligado pelo dono: os produtos que entram na bandeira 2 saem pelo "
                                      "preço dela, sem promoção. Os itens já lançados não mudam.")
        self.lbl_bandeira2.setVisible(False)
        cabecalho.addWidget(self.lbl_bandeira2)
        cabecalho.addSpacing(6)
        self._timer_bandeira2 = QTimer(self)             # o dono liga pelo painel: o aviso aparece sem reabrir o caixa
        self._timer_bandeira2.setInterval(5000)
        self._timer_bandeira2.timeout.connect(rede.tolerar_queda(self.atualizar_bandeira2, "bandeira2"))
        self._timer_bandeira2.start()
        self.atualizar_bandeira2()
        self.lbl_rede = _rotulo("SEM LIGAÇÃO COM O CAIXA PRINCIPAL", "aviso_fechamento")
        self.lbl_rede.setWordWrap(False)
        self.lbl_rede.setToolTip(rede.MSG_FORA)
        self.lbl_rede.setVisible(False)
        cabecalho.addWidget(self.lbl_rede)
        if self.ctx.banco.remoto:                         # lê só a memória da sonda: não vai à rede
            self._timer_rede = QTimer(self)
            self._timer_rede.setInterval(1000)
            self._timer_rede.timeout.connect(self._mostrar_rede)
            self._timer_rede.start()
        self.lbl_fechamento = _rotulo("", "aviso_fechamento")       # fechamento por horário: passou da hora de trocar o turno
        self.lbl_fechamento.setWordWrap(False)            # uma linha só: texto curto, o resto vai na dica e no aviso da venda
        self.lbl_fechamento.setVisible(False)
        cabecalho.addWidget(self.lbl_fechamento)
        cabecalho.addSpacing(6)
        self._timer_fechamento = QTimer(self)             # a hora chega com o caixa parado: o aviso aparece sozinho
        self._timer_fechamento.setInterval(20000)
        self._timer_fechamento.timeout.connect(rede.tolerar_queda(self._relogio_fechamento, "aviso_fechamento"))
        self._timer_fechamento.start()
        self.atualizar_aviso_fechamento()
        QTimer.singleShot(0, self._oferecer_fechamento_automatico)
        self.relogio = RelogioCaixa()                   # em tela cheia a barra do Windows some: a hora fica aqui
        cabecalho.addWidget(self.relogio)
        cabecalho.addSpacing(8)
        self.lbl_leitor = _rotulo("LEITOR ÓPTICO ATIVO" if self.leitor else "", "mudo")
        cabecalho.addWidget(self.lbl_leitor)
        self.btn_tela_cheia = QPushButton("Tela cheia (Ctrl+F)")
        self.btn_tela_cheia.setFocusPolicy(Qt.NoFocus)
        self.btn_tela_cheia.clicked.connect(self.alternar_tela_cheia)
        cabecalho.addWidget(self.btn_tela_cheia)
        self.btn_adm = QPushButton("Entrar como ADM")
        self.btn_adm.setObjectName("btn_adm")
        self.btn_adm.setFocusPolicy(Qt.NoFocus)
        self.btn_adm.setToolTip("Senha do ADM: abre o menu de administração sem fechar o caixa (Ctrl+Shift+A)")
        self.btn_adm.clicked.connect(self.entrar_como_adm)
        operador = self.ctx.operador
        self.btn_adm.setVisible(not (operador is not None and operador.nivel >= 4))   # quem já é ADM não precisa
        cabecalho.addWidget(self.btn_adm)
        self.btn_voltar_menu = QPushButton("Fechar caixa")
        self.btn_voltar_menu.setToolTip("Fecha a janela do caixa e volta ao menu (o turno continua aberto)")
        self.btn_voltar_menu.setFocusPolicy(Qt.NoFocus)
        self.btn_voltar_menu.clicked.connect(self.close)
        cabecalho.addWidget(self.btn_voltar_menu)
        geral.addWidget(topo)
        self.paginas = QStackedWidget()
        self.paginas.addWidget(self._pagina_sem_operador())
        self.paginas.addWidget(self._pagina_abertura())
        self.paginas.addWidget(self._pagina_venda())
        geral.addWidget(self.paginas, 1)
        self.lbl_status = _rotulo("", "status")
        self.lbl_status.hide()
        geral.addWidget(self.lbl_status)
        self.setCentralWidget(fundo)
        self.marca_dagua = None                         # o logotipo da casa como papel de parede (Configurações > Aparência)
        self._atualizar_marca_dagua()
        atalho = QShortcut(QKeySequence("F12"), self)
        atalho.activated.connect(self.fechar_venda)
        for tecla, passo in ((Qt.Key_PageUp, -1), (Qt.Key_PageDown, 1)):
            QShortcut(QKeySequence(tecla), self).activated.connect(lambda p=passo: self.navegar_comanda(p))
        esc = QShortcut(QKeySequence(Qt.Key_Escape), self)
        esc.activated.connect(self.esc_caixa)
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self.alternar_tela_cheia)
        QShortcut(QKeySequence("Ctrl+Q"), self).activated.connect(self.alterar_quantidade)
        for tecla, acao in (("F1", self.consultar_preco), ("F4", self.foco_posicao), ("F5", self.caderneta), ("F6", self.entrega),
                            ("F8", self.pre_conta), ("F9", self.repique),
                            ("F10", self.transferir_mesa), ("F2", self.balanca), ("F11", self.gaveta),
                            ("Ctrl+R", self.rodizio), ("Ctrl+Shift+P", self.recarga),
                            ("F3", self.alternar_leitor), ("F7", self.sangria),
                            ("Ctrl+Shift+A", self.entrar_como_adm)):
            atalho = QShortcut(QKeySequence(tecla), self)
            atalho.activated.connect(acao)

    def _pagina_sem_operador(self) -> QWidget:
        pagina, caixa = _cartao()
        caixa.addWidget(_rotulo("Nenhum operador na sessão. Entre no sistema para usar o caixa.", "titulo"))
        caixa.addStretch(1)
        return pagina

    def _pagina_abertura(self) -> QWidget:
        pagina = QWidget()
        externo = QVBoxLayout(pagina)
        quadro, caixa = _cartao()
        quadro.setMaximumWidth(440)
        caixa.setContentsMargins(24, 20, 24, 20)
        caixa.setSpacing(12)
        caixa.addWidget(_rotulo("Abertura do turno", "titulo"))
        caixa.addWidget(_rotulo("Confira o turno e informe quanto dinheiro há na gaveta antes da primeira venda.", "mudo"))
        form = QFormLayout()
        self.spin_turno = QSpinBox()
        self.spin_turno.setRange(1, 9)
        form.addRow("Turno:", self.spin_turno)
        self.ent_fundo = QLineEdit("0,00")
        form.addRow("Valor inicial (R$):", self.ent_fundo)
        caixa.addLayout(form)
        self.btn_abrir_turno = QPushButton("Abrir turno")
        self.btn_abrir_turno.setObjectName("primario")
        self.btn_abrir_turno.clicked.connect(self.abrir_turno)
        self.ent_fundo.returnPressed.connect(self.abrir_turno)
        caixa.addWidget(self.btn_abrir_turno)
        externo.addStretch(1)
        externo.addWidget(quadro, alignment=Qt.AlignHCenter)
        externo.addStretch(2)
        return pagina

    def _pagina_venda(self) -> QWidget:
        pagina = QWidget()
        grade = QHBoxLayout(pagina)
        grade.setContentsMargins(0, 0, 0, 0)
        grade.setSpacing(8)

        esq, c_esq = _cartao()
        esq.setObjectName("painel_cartoes")
        self.painel_mesas = esq
        c_esq.setContentsMargins(10, 10, 6, 10)
        c_esq.setSpacing(6)
        c_esq.addWidget(_rotulo("Mesas e comandas", "titulo"))
        self.lbl_dica_pos = _rotulo("", "mudo")
        c_esq.addWidget(self.lbl_dica_pos)
        linha = QHBoxLayout()
        self.ent_pos = QLineEdit()
        self.ent_pos.setAccessibleName("Mesa ou comanda a chamar")
        self.ent_pos.setPlaceholderText("Número")
        self.ent_pos.returnPressed.connect(self.chamar_posicao)
        self.ent_pos.installEventFilter(self)
        linha.addWidget(self.ent_pos)
        self.btn_chamar = QPushButton("Chamar")
        self.btn_chamar.clicked.connect(self.chamar_posicao)
        linha.addWidget(self.btn_chamar)
        c_esq.addLayout(linha)
        self.cartoes = PainelMesas(colunas=2, com_comissoes=self.ctx.comissoes.ligada())
        self.cartoes.escolhida.connect(self._tile_escolhido)
        self.cartoes.transferir.connect(self._transferir_do_painel)
        self.cartoes.voltar.connect(self.foco_posicao)
        self.cartoes.digitou.connect(self._digitar_posicao)
        c_esq.addWidget(self.cartoes, 1)
        self._estilo_painel_cartoes()
        self._largura_do_painel_de_mesas()
        grade.addWidget(esq)
        if not self.com_mesas:
            esq.hide()
            self.ent_pos.hide()
            self.btn_chamar.hide()
            self.cartoes.hide()

        self.mais_vendidos = None
        if self._quantidade_antes and self.ctx.banco.cfg_bool("mais_vendidos_caixa", True):
            from src.ui_qt.mais_vendidos import PainelMaisVendidos
            self.mais_vendidos = PainelMaisVendidos(self)
            self.mais_vendidos.setObjectName("cartao")
            self.mais_vendidos.escolhido.connect(self._produto_do_botao)
            self.mais_vendidos.arrumar.connect(self._arrumar_mais_vendidos)
            grade.addWidget(self.mais_vendidos)
            self._carregar_mais_vendidos()
            self._timer_mais_vendidos = QTimer(self)          # preço e ordem mudam: refaz sem reabrir o caixa
            self._timer_mais_vendidos.setInterval(10 * 60 * 1000)
            self._timer_mais_vendidos.timeout.connect(rede.tolerar_queda(self._carregar_mais_vendidos, "mais vendidos"))
            self._timer_mais_vendidos.start()

        # Produtos e pagamento lado a lado; embaixo dos dois, a linha dos quartos (quando o módulo está ligado).
        lado = QVBoxLayout()
        lado.setSpacing(8)
        # Controles compactos cabem junto dos quartos; apenas as listas rolam.
        operacao = QWidget()
        colunas = QHBoxLayout(operacao)
        colunas.setContentsMargins(0, 0, 0, 0)
        self.painel_operacao = operacao
        lado.addWidget(operacao, 1)
        centro, c_cen = _cartao()
        self.lbl_etq_venda = QLabel("BALCÃO")         # o tipo da venda em destaque (rosa na comanda da garota)
        self.lbl_etq_venda.setAlignment(Qt.AlignCenter)
        self.lbl_venda = _rotulo("Balcão", "titulo")
        titulo_venda = QHBoxLayout()
        titulo_venda.addWidget(self.lbl_etq_venda, 0, Qt.AlignVCenter)
        titulo_venda.addWidget(self.lbl_venda, 1)
        self.btn_anterior = QPushButton("‹")
        self.btn_proxima = QPushButton("›")
        for botao, passo, dica in ((self.btn_anterior, -1, "Comanda anterior (seta para a esquerda ou PgUp)"),
                                   (self.btn_proxima, 1, "Próxima comanda (seta para a direita ou PgDn)")):
            botao.setObjectName("navegar")
            botao.setFixedWidth(36)
            botao.setFocusPolicy(Qt.NoFocus)
            botao.setToolTip(dica)
            botao.setAccessibleName(dica)
            botao.clicked.connect(lambda _=False, p=passo: self.navegar_comanda(p))
            titulo_venda.addWidget(botao)
        c_cen.addLayout(titulo_venda)
        if not self.com_mesas:
            self.btn_anterior.hide()
            self.btn_proxima.hide()
        self.lbl_aviso_venda = _rotulo("", "alerta")
        self.lbl_aviso_venda.hide()
        c_cen.addWidget(self.lbl_aviso_venda)
        entrada = QGridLayout()
        self.lbl_cod_titulo = RotuloAdaptavel("Código ou nome do produto:")
        entrada.addWidget(self.lbl_cod_titulo, 0, 0)
        self.lbl_qtd_titulo = RotuloAdaptavel("Quantidade:")
        entrada.addWidget(self.lbl_qtd_titulo, 0, 1)
        for titulo in (self.lbl_cod_titulo, self.lbl_qtd_titulo):     # o título não decide a largura mínima do caixa
            titulo.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.ent_codigo = QLineEdit()
        self.ent_codigo.setObjectName("codigo")
        self.lbl_cod_titulo.setBuddy(self.ent_codigo)
        self.ent_codigo.setPlaceholderText("Passe o leitor ou digite o código, o nome ou 6*código")
        self.ent_codigo.returnPressed.connect(self._enter_codigo)
        self.ent_codigo.installEventFilter(self)
        self.ent_codigo.textEdited.connect(self._esconder_produtos)
        self.ent_codigo.textEdited.connect(self._comissao_nome)
        entrada.addWidget(self.ent_codigo, 1, 0)
        self.ent_qtd = QLineEdit("1")
        self.ent_qtd.setObjectName("quantidade")
        self.lbl_qtd_titulo.setBuddy(self.ent_qtd)
        self.ent_qtd.setAlignment(Qt.AlignCenter)
        self.ent_qtd.setMaximumWidth(80)
        self.ent_qtd.returnPressed.connect(self._enter_quantidade)
        self.ent_qtd.textEdited.connect(self._atualizar_achado)
        self.ent_qtd.installEventFilter(self)           # letra ou Backspace no campo vazio: volta para a busca
        linha_qtd = QHBoxLayout()
        linha_qtd.setSpacing(4)
        self.btn_qtd_menos = QPushButton("−")
        self.btn_qtd_mais = QPushButton("+")
        for botao, passo in ((self.btn_qtd_menos, -1), (self.btn_qtd_mais, 1)):
            botao.setObjectName("passo")
            botao.setFocusPolicy(Qt.NoFocus)
            botao.setToolTip("Diminui a quantidade" if passo < 0 else "Aumenta a quantidade")
            botao.clicked.connect(self._qtd_menos if passo < 0 else self._qtd_mais)
        linha_qtd.addWidget(self.btn_qtd_menos)
        linha_qtd.addWidget(self.ent_qtd)
        linha_qtd.addWidget(self.btn_qtd_mais)
        entrada.addLayout(linha_qtd, 1, 1)
        self.btn_lancar = QPushButton("Lançar")
        self.btn_lancar.setObjectName("primario")
        self.btn_lancar.clicked.connect(lambda _=False: self._clicar_lancar())
        entrada.addWidget(self.btn_lancar, 1, 2)
        self.lbl_comissao_nome = _rotulo("", "alerta")    # no modo comissão: quem é a garota do número digitado
        self.lbl_comissao_nome.hide()
        entrada.addWidget(self.lbl_comissao_nome, 2, 0, 1, 3)
        entrada.setColumnStretch(0, 1)
        c_cen.addLayout(entrada)
        self._achado: dict | None = None              # o produto escolhido, mostrado antes do Enter que lança
        self._achado_texto = ""                       # o que estava no campo do código quando ele foi escolhido
        self.lbl_achado = _rotulo("", "achado")
        self.lbl_achado.hide()
        c_cen.addWidget(self.lbl_achado)
        # Adega: quantidade com um clique. Só aparece com o produto escolhido; o clique já lança aquela quantidade.
        self.linha_qtd_rapida = QWidget()
        self.linha_qtd_rapida.setObjectName("linha")
        rapida = QHBoxLayout(self.linha_qtd_rapida)
        rapida.setContentsMargins(0, 0, 0, 0)
        rapida.addWidget(_rotulo("Lançar:", "mudo"))
        self.btns_qtd_rapida = {}
        for n in QUANTIDADES_RAPIDAS:
            b = QPushButton(str(n))
            b.setFocusPolicy(Qt.NoFocus)
            b.setMinimumHeight(34)
            b.setToolTip(f"Lança {n} unidade(s) do produto escolhido")
            b.clicked.connect(lambda _=False, q=n: self._quantidade_rapida(q))
            rapida.addWidget(b, 1)
            self.btns_qtd_rapida[n] = b
        self.linha_qtd_rapida.hide()
        c_cen.addWidget(self.linha_qtd_rapida)
        # Sugestões sobre a lista de itens: não empurram pagamento nem quartos.
        self.lista_produtos = QListWidget(self)
        self.lista_produtos.setWindowFlags(Qt.Popup)
        self.lista_produtos.itemActivated.connect(
            lambda _item: self.lancar_item(pedir_quantidade=self._quantidade_antes))
        self.lista_produtos.hide()
        self.lista_produtos.installEventFilter(self)     # digitar na lista volta para o campo da busca
        self.tabela = Grade(0, 6)
        self.tabela.setObjectName("itens")
        self.tabela.setAccessibleName("Itens da venda")
        self.tabela.setHorizontalHeaderLabels(["Código", "Produto", "Un.", "Preço", "Qtd.", "Total"])
        for coluna in (0, 1, 2):
            self.tabela.horizontalHeaderItem(coluna).setTextAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        for coluna in (3, 4, 5):
            self.tabela.horizontalHeaderItem(coluna).setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.tabela.setAlternatingRowColors(True)
        self.tabela.setShowGrid(False)
        self.tabela.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)      # o produto se ajusta: sem rolagem para o lado
        self.tabela.verticalHeader().setDefaultSectionSize(34)
        self._ultimo_item_id: int | None = None       # o item que acabou de ser lançado fica verde até o próximo
        vazio = QVBoxLayout(self.tabela.viewport())   # lista vazia: um convite no lugar do branco
        self.lbl_vazio = _rotulo("<b>Nenhum item na venda</b><br>Passe o leitor ou digite um produto.<br>"
                                 "Para lançar 6 unidades do código 101, digite 6*101.", "vazio")
        self.lbl_vazio.setAlignment(Qt.AlignCenter)
        self.lbl_vazio.setAttribute(Qt.WA_TransparentForMouseEvents)
        vazio.addWidget(self.lbl_vazio, 0, Qt.AlignCenter)
        self.tabela.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.tabela.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.tabela.setSelectionMode(QAbstractItemView.SingleSelection)
        self.tabela.itemActivated.connect(self._ativar_linha)
        self.tabela.verticalHeader().setVisible(False)
        cabecalho_itens = self.tabela.horizontalHeader()
        for coluna in (0, 2, 4):                      # código, unidade e quantidade: do tamanho do que mostram
            cabecalho_itens.setSectionResizeMode(coluna, QHeaderView.ResizeToContents)
        for coluna, largura in ((3, 82), (5, 92)):       # estreitas: o Produto fica com o espaço que sobra
            cabecalho_itens.setSectionResizeMode(coluna, QHeaderView.Fixed)
            self.tabela.setColumnWidth(coluna, largura)
        cabecalho_itens.setSectionResizeMode(1, QHeaderView.Stretch)
        self.tabela.installEventFilter(self)          # na tela estreita o código e a unidade cedem lugar ao produto
        c_cen.addWidget(self.tabela, 1)
        self.lbl_dica_nav = QWidget()
        self.lbl_dica_nav.setObjectName("linha")
        dicas = QHBoxLayout(self.lbl_dica_nav)
        dicas.setContentsMargins(0, 2, 0, 2)
        dicas.setSpacing(4)
        # Na tela estreita os últimos pares saem inteiros (ver _acomodar_dicas). Cada par fica na sua caixinha,
        # com o respiro até o próximo: some tudo junto, sem deixar espaço órfão empurrando os outros.
        self._dicas_teclas: list[tuple[QLabel, QLabel]] = []
        self._pares_dicas: list[QWidget] = []
        for tecla, oque in TECLAS_DICA:
            par = QWidget()
            par.setObjectName("linha")
            caixinha = QHBoxLayout(par)
            caixinha.setContentsMargins(0, 0, self.RESPIRO_DICAS, 0)
            caixinha.setSpacing(4)
            rotulo_tecla = QLabel(tecla)
            rotulo_tecla.setObjectName("tecla")
            caixinha.addWidget(rotulo_tecla)
            rotulo_dica = QLabel(oque)
            rotulo_dica.setObjectName("dica")
            caixinha.addWidget(rotulo_dica)
            dicas.addWidget(par)
            self._dicas_teclas.append((rotulo_tecla, rotulo_dica))
            self._pares_dicas.append(par)
        dicas.addStretch(1)
        self.lbl_dica_nav.installEventFilter(self)
        # A fileira cede a largura que for preciso: quem decide o que cabe é o _acomodar_dicas, escondendo pares.
        self.lbl_dica_nav.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        c_cen.addWidget(self.lbl_dica_nav)
        botoes = QHBoxLayout()
        self.btn_cancelar_item = QPushButton("Cancelar item")
        self.btn_cancelar_item.setObjectName("cancelar")
        self.btn_cancelar_item.clicked.connect(self.cancelar_item)
        botoes.addWidget(self.btn_cancelar_item)
        self.btn_cancelar_venda = QPushButton("Cancelar venda")
        self.btn_cancelar_venda.setObjectName("cancelar")
        self.btn_cancelar_venda.clicked.connect(self.cancelar_venda)
        botoes.addWidget(self.btn_cancelar_venda)
        self.btn_espera = QPushButton("Deixar em espera")
        self.btn_espera.setToolTip("Guarda esta venda e abre outra: o cliente foi buscar mais uma coisa")
        self.btn_espera.clicked.connect(self.deixar_em_espera)
        self.btn_espera.setVisible(self._quantidade_antes)
        botoes.addWidget(self.btn_espera)
        self.btn_retomar = QPushButton("")
        self.btn_retomar.setObjectName("rosa")
        self.btn_retomar.clicked.connect(self.retomar_espera)
        self.btn_retomar.hide()
        botoes.addWidget(self.btn_retomar)
        botoes.addStretch(1)
        self.btn_pagar_garota = QPushButton("Pagar garota")
        self.btn_pagar_garota.setObjectName("rosa")
        self.btn_pagar_garota.clicked.connect(lambda: self.pagar_comissao())
        self.btn_pagar_garota.hide()
        self.btn_comissoes = QPushButton("Comissões")
        self.btn_comissoes.setObjectName("rosa")
        self.btn_comissoes.clicked.connect(self.abrir_comissoes)
        self.btn_comissoes.setVisible(self.ctx.banco.cfg_bool("usar_garotas", True))     # só casa com garotas
        self.btn_operacoes = QPushButton("Operações")
        self.btn_operacoes.setToolTip("Operações do caixa: desconto, transferências, sangria, reimpressão e mais")
        self.btn_operacoes.setObjectName("neutro")
        menu = QMenu(self.btn_operacoes)
        self.acoes = {}
        for chave, titulo, acao in (
                ("consultar_preco", "Consultar preço (F1)", self.consultar_preco),
                ("desconto", "Desconto", self.desconto), ("servico", "Serviço manual / automático", self.servico),
                ("observacao", "Observação do item", self.observacao_item),
                ("quantidade", "Alterar quantidade do item (Ctrl+Q)", self.alterar_quantidade),
                ("transferir_mesa", "Transferir mesa / comanda (F10)", self.transferir_mesa),
                ("transferir_varias", "Transferir várias mesas / comandas", self.transferir_varias),
                ("transferir_item", "Transferir item", self.transferir_item),
                ("pre_conta", "Pré-conta / emitir entrega (F8)", self.pre_conta),
                ("caderneta", "Caderneta (F5)", self.caderneta), ("entrega", "Entrega (F6)", self.entrega),
                ("troco_entrega", "Liberar troco da entrega", self.liberar_troco),
                ("sangria", "Sangria / suprimento (F7)", self.sangria), ("repique", "Repique", self.repique),
                ("gaveta", "Abrir gaveta", self.gaveta), ("balanca", "Capturar peso", self.balanca),
                ("reimpressao", "Reimprimir cupom", self.reimprimir),
                ("reimpressao_fechamento", "Reimprimir fechamento de turno", self.reimprimir_fechamento),
                ("nomear", "Nomear comanda", self.nomear_comanda),
                ("leitor", "Leitor óptico liga/desliga (F3)", self.alternar_leitor),
                ("leitura_x", "Leitura X (parcial do turno - gerencial)", self.leitura_x),
                ("reducao_z", "Redução Z (fechamento do dia - gerencial)", self.reducao_z),
                ("fila", "Fila de impressão (ver, reenviar, cancelar)", self.abrir_fila),
                ("maquininha", "Maquininha (cobranças, devolver)", self.abrir_maquininha),
                ("devolucoes", "Devoluções e trocas por cupom", self.abrir_devolucoes),
                ("contagem", "Contagem do dia", self.contagem_do_dia),
                ("consultar_comanda", "Consultar comanda", self.consultar_comanda),
                ("porteiro", "Porteiro no celular", self.abrir_porteiro),
                ("rodizio", "Rodízio da mesa (Ctrl+R)", self.rodizio),
                ("recarga", "Recarga pré-pago (Ctrl+Shift+P)", self.recarga),
                ("modo_cancelar", "Cancelar linhas (Enter; Esc retorna)", self.iniciar_cancelamento)):
            self.acoes[chave] = menu.addAction(titulo)
            self.acoes[chave].triggered.connect(acao)
        self.btn_operacoes.setMenu(menu)
        self.acoes["contagem"].setVisible(False)
        menu.aboutToShow.connect(self._avisar_contagem)
        if not self.com_mesas:
            for chave in ("servico", "transferir_mesa", "transferir_varias", "transferir_item",
                          "repique", "consultar_comanda", "porteiro", "rodizio", "recarga", "nomear"):
                self.acoes[chave].setVisible(False)
            self.acoes["pre_conta"].setText("Emitir pedido de entrega (F8)")
        c_cen.addLayout(botoes)
        # Comissões e Operações numa segunda linha: todos numa linha só não cabem num monitor de 1366 pontos (com o estilo do
        # programa a janela passava da tela e cortava o painel do pagamento).
        linha_operacoes = QHBoxLayout()
        linha_operacoes.addWidget(self.btn_pagar_garota)
        linha_operacoes.addWidget(self.btn_comissoes)
        linha_operacoes.addWidget(self.btn_operacoes, 1)
        # Pedido online do cardápio (só Will Adega com o pedido ligado): o botão acende quando chega pedido.
        from src.ui_qt.pedidos_online import VigiaPedidosOnline, atender
        self.btn_pedidos_online = QPushButton("🛵 Pedidos online")
        self.btn_pedidos_online.setObjectName("neutro")
        vigia_menu = getattr(self.parent(), "vigia_pedidos", None)
        if vigia_menu is not None:
            self.vigia_pedidos = vigia_menu
            vigia_menu.registrar(self.btn_pedidos_online, self)
        else:
            self.vigia_pedidos = VigiaPedidosOnline(self.ctx, self.btn_pedidos_online, self)
        self.btn_pedidos_online.clicked.connect(lambda: self._pode_operar() and atender(self, self.vigia_pedidos))
        linha_operacoes.addWidget(self.btn_pedidos_online)
        # Cartão que ficou na maquininha (foi até o cliente) ou aprovou e não entrou em venda: só aparece quando há.
        from src.ui_qt.cobranca_cartao import VigiaMaquininha
        self.btn_maquininha = QPushButton("")
        self.btn_maquininha.clicked.connect(self.abrir_maquininha)
        self.btn_maquininha.hide()
        linha_operacoes.addWidget(self.btn_maquininha)
        self.vigia_maquininha = VigiaMaquininha(lambda: self.point, self)
        self.vigia_maquininha.aprovada.connect(self._cartao_aprovado)
        self.vigia_maquininha.terminou.connect(self._cartao_terminou)
        self.vigia_maquininha.mudou.connect(self._mostrar_maquininha)
        c_cen.addLayout(linha_operacoes)
        colunas.addWidget(centro, 1)

        dir_, c_dir = _cartao()
        dir_.setFixedWidth(self.LARGURA_PAGAMENTO)
        self.cartao_pagamento = dir_
        # Total e troco lado a lado: sobra altura para a linha dos quartos embaixo.
        resumo = QFrame()
        resumo.setObjectName("resumo_venda")
        valores = QGridLayout(resumo)
        valores.setContentsMargins(10, 4, 10, 4)
        valores.setHorizontalSpacing(10)
        valores.setVerticalSpacing(0)
        self.lbl_total_rotulo = _rotulo("Total (R$)", "mudo")
        valores.addWidget(self.lbl_total_rotulo, 0, 0)
        self.lbl_total = _rotulo("0,00", "total")
        valores.addWidget(self.lbl_total, 1, 0)
        self.lbl_detalhe = _rotulo("", "mudo")
        self.lbl_falta_rotulo = _rotulo("Troco (R$)", "mudo")
        valores.addWidget(self.lbl_falta_rotulo, 0, 1)
        self.lbl_troco = _rotulo("0,00", "troco")
        valores.addWidget(self.lbl_troco, 1, 1)
        valores.setColumnStretch(0, 3)
        valores.setColumnStretch(1, 2)
        c_dir.addWidget(resumo)
        c_dir.addWidget(self.lbl_detalhe)
        c_dir.addWidget(_rotulo("Forma de pagamento (setas, 1-9 ou inicial)", "mudo"))
        self.cmb_forma = QComboBox()
        self.cmb_forma.setObjectName("forma")
        self.cmb_forma.setAccessibleName("Forma de pagamento")
        self.cmb_forma.setPlaceholderText("Escolha a forma")      # aparece quando nenhuma está marcada
        self.cmb_forma.currentIndexChanged.connect(lambda _i: self._sugerir_valor())
        self.cmb_forma.installEventFilter(self)
        c_dir.addWidget(self.cmb_forma)
        c_dir.addWidget(_rotulo("Valor recebido (R$)", "mudo"))
        self.ent_valor = QLineEdit()
        self.ent_valor.setObjectName("valor")
        self.ent_valor.setAccessibleName("Valor recebido em reais")
        self.ent_valor.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.ent_valor.returnPressed.connect(self.receber)
        self.ent_valor.installEventFilter(self)
        self.btn_receber = QPushButton("Receber")
        self.btn_receber.clicked.connect(self.receber)
        recebido = QHBoxLayout()
        recebido.addWidget(self.ent_valor, 1)
        recebido.addWidget(self.btn_receber)
        c_dir.addLayout(recebido)
        self.linha_dinheiro = QWidget()               # adega: a nota que o cliente deu, com um clique
        self.linha_dinheiro.setObjectName("linha")
        notas = QHBoxLayout(self.linha_dinheiro)
        notas.setContentsMargins(0, 0, 0, 0)
        notas.setSpacing(4)
        self.btns_dinheiro = {}
        for cent, texto_nota in ((None, "Valor certo"), (2000, "R$ 20"), (5000, "R$ 50"), (10000, "R$ 100")):
            b = QPushButton(texto_nota)
            b.setFocusPolicy(Qt.NoFocus)
            b.setMinimumHeight(34)
            b.setStyleSheet("padding: 2px 4px;")
            b.setToolTip("Recebe em dinheiro" + ("" if cent is None else " e mostra o troco"))
            b.clicked.connect(lambda _=False, c=cent: self._dinheiro_rapido(c))
            notas.addWidget(b, 1)
            self.btns_dinheiro[cent] = b
        self.linha_dinheiro.setVisible(self._quantidade_antes)
        c_dir.addWidget(self.linha_dinheiro)
        self.lista_pagamentos = QListWidget()
        self.lista_pagamentos.setAccessibleName("Pagamentos recebidos")
        self.lista_pagamentos.setMinimumHeight(28)
        self.lista_pagamentos.setMaximumHeight(72)
        self.lista_pagamentos.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        c_dir.addWidget(self.lista_pagamentos)
        self.btn_remover_pag = QPushButton("Remover pagamento")
        self.btn_remover_pag.clicked.connect(self.remover_pagamento)
        divisao = QHBoxLayout()
        divisao.addWidget(self.btn_remover_pag)
        self.btn_dividir = QPushButton("Dividir conta")
        self.btn_dividir.setToolTip("Divide o que falta em partes iguais (centavos exatos)")
        self.btn_dividir.clicked.connect(self.dividir_conta)
        divisao.addWidget(self.btn_dividir)
        self.btn_pagar_itens = QPushButton("Pagar itens")
        self.btn_pagar_itens.setToolTip("Recebe só os itens escolhidos, vinculando o pagamento a eles")
        self.btn_pagar_itens.clicked.connect(self.pagar_itens)
        divisao.addWidget(self.btn_pagar_itens)
        c_dir.addLayout(divisao)
        self.lbl_msg_pag = _rotulo("", "mudo")
        c_dir.addWidget(self.lbl_msg_pag)
        c_dir.addStretch(1)
        # Foto do último produto lançado, no espaço que sobra (não aumenta a altura mínima do caixa).
        self.foto_item = QuadroFoto(200)
        self.foto_item.setObjectName("foto_item")
        self.foto_item.hide()
        c_dir.addWidget(self.foto_item, 3)
        self.lbl_foto_item = _rotulo("", "mudo")
        self.lbl_foto_item.setAlignment(Qt.AlignCenter)
        self.lbl_foto_item.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.lbl_foto_item.hide()
        c_dir.addWidget(self.lbl_foto_item)
        self.btn_fechar_venda = QPushButton("Fechar venda (F12)")
        self.btn_fechar_venda.setObjectName("primario")
        self.btn_fechar_venda.clicked.connect(self.fechar_venda)
        self.btn_fechar_venda.installEventFilter(self)
        self.btn_trocar_turno = QPushButton("Trocar turno")
        self.btn_trocar_turno.clicked.connect(self.ir_para_fechamento)
        fechamento = QHBoxLayout()
        fechamento.addWidget(self.btn_fechar_venda, 1)
        fechamento.addWidget(self.btn_trocar_turno)
        c_dir.addLayout(fechamento)
        colunas.addWidget(dir_)
        # Quartos (módulo usar_quartos): cartões no desenho das comandas, numa linha embaixo dos produtos e do pagamento;
        # somem com o módulo desligado e a tela volta ao tamanho de sempre.
        from src.ui_qt.quartos import PainelQuartosCaixa
        self.painel_quartos = PainelQuartosCaixa(self.ctx, self, self._modo_visual())
        self.painel_quartos.avisos.resolvido.connect(self.recarregar)
        lado.addWidget(self.painel_quartos)
        grade.addLayout(lado, 1)
        return pagina
    # ========================================================= utilidades
    def avisar(self, texto: str, cor: str = VERDE) -> None:
        self.lbl_status.setText(texto)
        self.lbl_status.setVisible(bool(texto))
        if self.lbl_status.property("sinal") != cor:
            self.lbl_status.setProperty("sinal", cor)
            self.lbl_status.style().unpolish(self.lbl_status)
            self.lbl_status.style().polish(self.lbl_status)

    def _executar(self, funcao, *args, **kwargs):
        """Como `tema.tratar` do caixa clássico: erro de negócio vira mensagem; erro inesperado é registrado e avisado,
        sem derrubar a tela. Devolve (ok, resultado). Enquanto grava, a janela recusa ser fechada."""
        anterior, self._ocupado = self._ocupado, True
        try:
            return True, funcao(*args, **kwargs)
        except ErroNegocio as e:
            self.dialogos.erro("Caixa", str(e))
        except Exception as e:  # noqa: BLE001 - nunca deixar o caixa morrer
            from src.core import registro
            registro.registrar_excecao(*sys.exc_info(), origem=getattr(funcao, "__name__", "caixa_qt"))
            self.dialogos.erro("Erro", f"Erro inesperado: {e}\nO movimento já gravado foi preservado.")
        finally:
            self._ocupado = anterior
        return False, None

    def _autorizar(self, modulo: str, chave_config: str, motivo: str) -> bool:
        """A mesma regra do caixa clássico: se a configuração exige e o operador não tem nível, pede a senha de um
        supervisor (3 tentativas; senhas erradas demais bloqueiam pelo AcessoController)."""
        if not self.ctx.acesso.precisa_senha(self.ctx.operador, modulo, chave_config):
            return True
        # Diz qual opção está pedindo: há uma por operação, e desligar a errada parecia não adiantar.
        from src.controllers.config_controller import CAMPOS_CONFIG
        rotulo = next((c[1] for c in CAMPOS_CONFIG if c[0] == chave_config), "")
        return self._pedir_supervisor(modulo, motivo + (f"\n(Configurações: {rotulo})" if rotulo else ""))

    def _pedir_supervisor(self, modulo: str, motivo: str) -> bool:
        """Autorização obrigatória, inclusive quando as senhas opcionais do caixa estão desligadas."""
        for _ in range(TENTATIVAS_SUPERVISOR):
            senha = self.dialogos.pedir_texto("Autorização", f"{motivo}\nDigite uma senha válida:", senha=True)
            if senha is None:
                return False
            try:
                sup = self.ctx.acesso.validar_supervisor(senha, modulo)
            except ErroNegocio as e:
                self.dialogos.erro("Autorização", str(e))
                return False
            if sup is not None:
                return True
            self.dialogos.erro("Autorização", "Senha inválida ou sem permissão para esta operação.")
        return False

    def _pedir_motivo(self, titulo: str, rotulo: str, padrao: str) -> str | None:
        """Motivo do cancelamento: só é perguntado quando a configuração exige (e então não pode ficar vazio)."""
        if not self.ctx.banco.cfg_bool("exigir_motivo_cancelamento", False):
            return padrao
        while True:
            texto = self.dialogos.pedir_motivo(titulo, rotulo)
            if texto is None:
                return None
            if texto.strip():
                return texto.strip()
            self.dialogos.aviso(titulo, "Informe o motivo.")

    def venda(self) -> dict | None:
        if self.venda_id is None:
            return None
        v = self.ctx.banco.um("SELECT * FROM vendas WHERE id = ?", (self.venda_id,))
        if v is None or v["status"] not in ("aberta", "conta_enviada"):
            self.venda_id = None
            return None
        return dict(v)

    def _turno(self) -> dict | None:
        return self.ctx.turnos.atual()

    def _pronto(self) -> bool:
        """Só vende com operador na sessão, turno aberto e a tela de venda à mostra."""
        if self.ctx.operador is None:
            self.recarregar_tudo()
            return False
        if self._turno() is None:
            self.dialogos.aviso("Caixa", "Não há turno aberto. Abra o turno antes de vender.")
            self.recarregar_tudo()
            return False
        return self.paginas.currentIndex() == PAGINA_VENDA

    # ========================================================= recarregar
    def recarregar_tudo(self) -> None:
        self.atualizar_aviso_fechamento()                 # turno trocado ou operador saiu: o aviso some na hora
        if self.ctx.operador is None:
            self.lbl_cabecalho.setText("Sem operador")
            self.paginas.setCurrentIndex(PAGINA_SEM_OPERADOR)
            return
        turno = self._turno()
        if turno is None:
            self.venda_id = None
            self.lbl_cabecalho.setText(f"{self.ctx.operador.nome}  ·  Sem turno aberto")
            max_turnos = max(self.ctx.banco.cfg_int("num_turnos", 3), 1)
            self.spin_turno.setRange(1, max(max_turnos, 9))
            self.spin_turno.setValue(self.ctx.turnos.numero_sugerido())
            self.ent_fundo.setText("0,00")
            self.paginas.setCurrentIndex(PAGINA_ABERTURA)
            self.ent_fundo.setFocus()
            return
        self.lbl_cabecalho.setText(f"Turno {turno['numero']}  ·  {self.ctx.operador.nome}")
        if self.venda() is None:
            balcao = self.ctx.caixa.balcao_aberto()       # retoma o balcão interrompido (queda de energia, saída do caixa)
            self.venda_id = balcao["id"] if balcao else None
        self.paginas.setCurrentIndex(PAGINA_VENDA)
        padrao = self.ctx.caixa.padrao_posicao()
        comum, outra = exemplos(padrao)
        dica_quartos = "; Q3 = quarto 3" if self.ctx.quartos.ligado() and self.ctx.pode("util_quartos") else ""
        self.lbl_dica_pos.setText(f"{rotulo_do_campo(padrao)}. Ex.: {comum} ou {outra}; 0 volta ao balcão{dica_quartos}.")
        self._carregar_formas()
        self.recarregar()

    def _modo_forma_inicial(self) -> str:
        """Configurações > Caixa > forma que começa marcada a cada venda: `dinheiro` (como sempre foi), `primeira` (a do
        topo da lista, pelo campo Ordem de Tipos de Pagamento) ou `escolher` (nenhuma: o operador escolhe em toda venda)."""
        modo = (self.ctx.banco.cfg("forma_inicial_venda") or "").strip()
        return modo if modo in ("primeira", "escolher") else "dinheiro"

    def _forma_padrao(self) -> None:
        """A forma que começa marcada a cada venda, pela configuração: Dinheiro, a primeira da lista ou nenhuma. Quem recebe
        no Enter sem escolher lança tudo nessa forma, por isso a casa decide qual é. Pedido online já deixa marcada a forma
        que o cliente escolheu no celular."""
        v = self.venda()
        online = {
            "dinheiro": ("dinheiro",),
            "pix": ("pix",),
            "cartao": ("cartao", "cartão", "credito", "crédito", "debito", "débito"),
        }.get((v or {}).get("forma_online") or "")
        modo = self._modo_forma_inicial()
        palavras = online or (("dinheiro",) if modo == "dinheiro" else ())
        i = -1 if modo == "escolher" and not online else 0
        for k in range(self.cmb_forma.count()):
            texto = self.cmb_forma.itemText(k).strip().casefold()
            if any(p in texto for p in palavras):
                i = k
                break
        self.cmb_forma.setCurrentIndex(i)

    def _dica_formas(self) -> str:
        """As teclas das outras formas, para os avisos do recebimento: "D débito, C crédito, P Pix"."""
        dicas = []
        for k in range(self.cmb_forma.count()):
            palavras = self.cmb_forma.itemText(k).split()
            if k != self.cmb_forma.currentIndex() and palavras:
                nome = palavras[-1]
                dicas.append(f"{nome[0].upper()} {nome if len(nome) <= 3 else nome.lower()}")
        return ", ".join(dicas[:6])

    def _carregar_formas(self) -> None:
        atual = self.cmb_forma.currentData()
        self.cmb_forma.blockSignals(True)
        self.cmb_forma.clear()
        for f in self.ctx.caixa.formas_pagamento():
            self.cmb_forma.addItem(f["tipo"], int(f["id"]))
        i = self.cmb_forma.findData(atual) if atual is not None else -1
        # Sem forma marcada para manter: a primeira, ou nenhuma quando a casa manda o operador escolher em toda venda.
        self.cmb_forma.setCurrentIndex(i if i >= 0 else (-1 if self._modo_forma_inicial() == "escolher" else 0))
        self.cmb_forma.blockSignals(False)
    def _mostrar_foto(self, produto: dict | None) -> None:
        """Foto do produto que acabou de ser lançado, para o operador conferir. Sem foto, o espaço fica livre."""
        from src.controllers.foto_produto_controller import FotoProdutoController
        dados = FotoProdutoController(self.ctx.banco).imagem(produto["id"]) if produto else None
        if self.foto_item.definir(dados):
            self.lbl_foto_item.setText(produto["nome"])
            self.foto_item.show()
            self.lbl_foto_item.show()
        else:
            self.foto_item.hide()
            self.lbl_foto_item.hide()

    def recarregar(self) -> None:
        """Atualiza a venda da tela (itens, total, pagamentos) e a lista de mesas e comandas abertas."""
        v = self.venda()
        if (v["id"] if v else None) != self._venda_da_forma:      # outra venda (ou a anterior foi fechada): recomeça na forma inicial
            self._venda_da_forma = v["id"] if v else None
            self._forma_padrao()
        if not self._em_cancelamento():
            self._cancelamento_autorizado = None
        caixa = self.ctx.caixa
        self.tabela.setRowCount(0)
        itens = caixa.itens(v["id"]) if v else []
        if not itens:
            self._mostrar_foto(None)                  # venda nova ou fechada: a foto do último item sai junto
        paleta = cores_do_caixa(self._modo_visual())
        for it in itens:
            linha = self.tabela.rowCount()
            self.tabela.insertRow(linha)
            nome = it["nome"] + (f"  [{' / '.join(it['partes_nomes'])}]" if it["partes_nomes"] else "")
            detalhe_preco = ""
            if self.ctx.banco.cfg("perfil_operacao") == "adega":
                explicacao = ProdutoController.explicacao_preco_adega(it, v["modalidade"])
                if explicacao["rotulo"]:
                    nome += f"  [{explicacao['rotulo']}]"
                detalhe_preco = explicacao["detalhe"]              # a conta inteira fica na dica (parar o mouse na linha)
                if explicacao["economia_cent"]:
                    nome += f"  economia de {fmt.fmt_brl(explicacao['economia_cent'])}"
            if it.get("garota_quarto"):
                garota = self.ctx.quartos.garota_cadastrada(it["garota_quarto"]) or {}
                nome += f"  · garota {it['garota_quarto']} {garota.get('nome', '')}".rstrip()
                if it.get("quarto_pedido"):
                    nome += f" · quarto {it['quarto_pedido']}"
            if it["observacao"]:
                nome += f" — {it['observacao']}"
            codigo = str(it["codigo"] or "")
            if codigo.isdigit():
                codigo = codigo.lstrip("0") or "0"   # o cadastro guarda 13 dígitos ("0000000000101"); na lista basta "101"
            valores = [codigo, nome, it["unidade"], fmt.fmt_num(it["preco_unit_cent"]), _fmt_qtd(it["quantidade"]),
                       fmt.fmt_num(it["total_cent"])]
            nova = int(it["id"]) == self._ultimo_item_id
            for col, texto in enumerate(valores):
                celula = QTableWidgetItem(str(texto))
                if detalhe_preco:
                    celula.setToolTip(detalhe_preco)
                celula.setData(Qt.UserRole, int(it["id"]))
                if nova:                              # o que acabou de ser lançado fica em destaque até o próximo
                    celula.setBackground(QColor(paleta["linha_nova"]))
                    celula.setForeground(QColor(paleta["linha_nova_texto"]))
                    fonte = celula.font()
                    fonte.setBold(True)
                    celula.setFont(fonte)
                if col >= 3:
                    celula.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tabela.setItem(linha, col, celula)
        self.comissao_marcada = self._comissoes_da_comanda(v)
        codigo = self.ctx.comissoes.codigo() or "COM"
        for c in self.comissao_marcada:            # a comissão não é item da venda: a linha leva "c<id>" para não confundir
            linha = self.tabela.rowCount()
            self.tabela.insertRow(linha)
            paga = c["status"] == "paga"
            valores = [codigo, "COMISSÃO (paga)" if paga else "COMISSÃO (a pagar)", "", fmt.fmt_num(c["valor_cent"]), "1",
                       fmt.fmt_num(c["valor_cent"])]
            for col, texto in enumerate(valores):
                celula = QTableWidgetItem(str(texto))
                celula.setData(Qt.UserRole, f"c{c['id']}")
                a_pagar, ja_paga, texto_cor = LINHAS_COMISSAO[self._modo_visual()]
                celula.setBackground(QColor(ja_paga if paga else a_pagar))
                celula.setForeground(QColor(texto_cor))
                if col >= 3:
                    celula.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tabela.setItem(linha, col, celula)
        self.consumo_marcado = self._consumos_da_comanda(v)
        codigo_drink = self.ctx.comissoes.codigo_consumo()
        for c in self.consumo_marcado:             # drink da garota: "d<id>", em vermelho
            linha = self.tabela.rowCount()
            self.tabela.insertRow(linha)
            feito = c["status"] == "descontado"
            valores = [codigo_drink, "CONSUMO (descontado)" if feito else "CONSUMO (descontar)", "",
                       fmt.fmt_num(c["valor_cent"]), "1", f"- {fmt.fmt_num(c['valor_cent'])}"]
            a_descontar, descontado, texto_cor = LINHAS_CONSUMO[self._modo_visual()]
            for col, texto in enumerate(valores):
                celula = QTableWidgetItem(str(texto))
                celula.setData(Qt.UserRole, f"d{c['id']}")
                celula.setBackground(QColor(descontado if feito else a_descontar))
                celula.setForeground(QColor(texto_cor))
                fonte = celula.font()
                fonte.setBold(True)
                celula.setFont(fonte)
                if col >= 3:
                    celula.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.tabela.setItem(linha, col, celula)
        if itens or self.comissao_marcada or self.consumo_marcado:
            self.tabela.scrollToBottom()
        self.lbl_vazio.setVisible(not itens and not self.comissao_marcada and not self.consumo_marcado)
        self._etiqueta_venda(v)
        total = v["total_cent"] if v else 0
        pags = caixa.pagamentos(v["id"]) if v else []
        recebido = sum(p["valor_cent"] for p in pags)
        if v is None or v["modalidade"] == "balcao":
            self.lbl_venda.setText("Venda em andamento" if v else "Nova venda")
        elif v["modalidade"] in ("caderneta", "entrega"):
            cliente = self.ctx.caderneta.obter(v["cliente_id"])
            self.lbl_venda.setText(f"{'Caderneta' if v['modalidade'] == 'caderneta' else 'Entrega ' + str(v['posicao'])}"
                                   f" · {cliente['nome'] if cliente else 'Cliente indisponível'} · {v['status']}")
        else:
            situacao = "Conta enviada" if v["status"] == "conta_enviada" else "Aberta"
            if v["prepago"]:
                situacao += "  ·  " + ("Pré-pago" if caixa.saldo_prepago(v["id"])["saldo"] > 0 else "Sem crédito")
            self.lbl_venda.setText(f"{nome_posicao(v['comanda'], v['posicao'])}  ·  {situacao}")
        if v is not None and v.get("garota_quarto"):
            garota = self.ctx.quartos.garota_cadastrada(v["garota_quarto"]) or {}
            self.lbl_venda.setText(self.lbl_venda.text() + f"  ·  Garota {v['garota_quarto']} {garota.get('nome', '')}"
                                   .rstrip() + (f" · quarto {v['quarto_pedido']}" if v.get("quarto_pedido") else ""))
        self.lbl_total.setText(fmt.fmt_num(total))
        self.lbl_total_rotulo.setText("Total (R$)")
        self.lbl_detalhe.setText(self._detalhe_total(v))
        self.lbl_detalhe.setVisible(bool(self.lbl_detalhe.text()))
        self.lista_pagamentos.clear()
        self.lista_pagamentos.setVisible(bool(pags))
        for p in pags:
            item = QListWidgetItem(f"{p['tipo']}: {fmt.fmt_brl(p['valor_cent'])}")
            item.setData(Qt.UserRole, int(p["id"]))
            self.lista_pagamentos.addItem(item)
        if recebido:
            falta = max(total - recebido, 0)
            self.lbl_falta_rotulo.setText("Falta receber (R$)" if falta else "Troco (R$)")
            self.lbl_troco.setText(fmt.fmt_num(falta if falta else recebido - total))
            self.lbl_msg_pag.setText(f"Recebido: {fmt.fmt_brl(recebido)}")
        else:
            self.lbl_falta_rotulo.setText("Troco (R$)")
            self.lbl_troco.setText("0,00")
            self.lbl_msg_pag.setText("")
        if v and v["prepago"]:                          # pré-pago: o que importa é o saldo do crédito carregado
            s = caixa.saldo_prepago(v["id"])
            self.lbl_falta_rotulo.setText("Saldo do crédito (R$)")
            self.lbl_troco.setText(fmt.fmt_num(s["saldo"]))
            self.lbl_msg_pag.setText(f"Crédito: {fmt.fmt_brl(s['credito'])}\nSaldo: {fmt.fmt_brl(s['saldo'])}")
        if v and v["modalidade"] == "caderneta":
            cliente = self.ctx.caderneta.obter(v["cliente_id"])
            self.lbl_msg_pag.setText(f"Saldo do cliente: {fmt.fmt_brl(cliente['saldo_cent'])}\n"
                                     + ("Venda a prazo: feche para lançar o débito." if itens else
                                        f"Recebido para crédito: {fmt.fmt_brl(recebido)}"))
            if not itens:
                info = caixa.info_credito(v["id"])
                self.lbl_total_rotulo.setText("Recebido para crédito (R$)")
                self.lbl_total.setText(fmt.fmt_num(recebido))
                self.lbl_falta_rotulo.setText("Excedente a decidir (R$)")
                self.lbl_troco.setText(fmt.fmt_num(info["excedente"]))
        self._aviso_comissao(v)
        tem_itens = bool(itens)
        pode_pagar_garota = bool(v) and self._comissao_na_linha() and (
            self._a_pagar_na_comanda() or (not tem_itens and self._comanda_vazia_de_garota(v)))
        self.btn_pagar_garota.setVisible(pode_pagar_garota)
        self.btn_cancelar_item.setEnabled(tem_itens or self._a_pagar_na_comanda())
        self.btn_cancelar_venda.setEnabled(v is not None)
        self.btn_espera.setEnabled(bool(itens) and v["modalidade"] == "balcao" and not pags)
        self._mostrar_espera()
        caderneta = bool(v and v["modalidade"] == "caderneta")
        self.btn_receber.setEnabled(not caderneta if tem_itens else caderneta)
        self.btn_remover_pag.setEnabled(bool(pags))
        self.btn_fechar_venda.setEnabled(tem_itens or caderneta or bool(v and v["prepago"])
                                         or self._comanda_vazia_de_garota(v))      # comanda vazia fecha sem lançamento
        self._sugerir_valor()
        self.carregar_mesas()
        self._modulos_visiveis()

    def _modulos_visiveis(self) -> None:
        """Rodízio e pré-pago só aparecem quando a casa liga o módulo (Configurações > Módulos), como no caixa clássico."""
        for chave, config in (("rodizio", "usar_rodizio"), ("recarga", "usar_prepago")):
            self.acoes[chave].setVisible(self.com_mesas and self.ctx.banco.cfg_bool(config, False))

    def _detalhe_total(self, v: dict | None) -> str:
        if not v:
            return ""
        partes = []
        if v.get("rodizio"):
            partes.append(f"Rodízio: {v['pessoas']} pessoa(s)")
        if v["desconto_cent"]:
            partes.append(f"Desconto: - {fmt.fmt_brl(v['desconto_cent'])}")
        if v["servico_cent"]:
            partes.append(f"Serviço: {fmt.fmt_brl(v['servico_cent'])}")
        if v["taxa_cent"]:
            partes.append(f"{'Compl. consumação' if v['comanda'] else 'Taxa de entrega'}: {fmt.fmt_brl(v['taxa_cent'])}")
        if v["acrescimo_cent"]:
            partes.append(f"Taxa do crédito: {fmt.fmt_brl(v['acrescimo_cent'])}")
        return "\n".join(partes)

    def _comissoes_da_comanda(self, v: dict | None) -> list[dict]:
        """As comissões marcadas na comanda da garota (pendentes de qualquer turno e as pagas neste), como no caixa clássico."""
        if not (v and v["modalidade"] == "mesa" and v["comanda"]):
            return []
        turno = self._turno()
        try:
            return self.ctx.comissoes.marcadas(v["posicao"], turno["id"] if turno else None)
        except (ErroNegocio, ValueError):
            return []

    def _consumos_da_comanda(self, v: dict | None) -> list[dict]:
        """Os drinks da garota na comanda dela: a descontar (de qualquer turno) e os descontados neste turno."""
        if not (v and v["modalidade"] == "mesa" and v["comanda"] and self.ctx.comissoes.ligada()):
            return []
        turno = self._turno()
        try:
            return self.ctx.comissoes.consumos_marcados(v["posicao"], turno["id"] if turno else None)
        except (ErroNegocio, ValueError):
            return []

    def _aviso_comissao(self, v: dict | None) -> None:
        """Comanda de garota com comissão marcada: quanto há a pagar, o que já foi pago neste turno e como pagar."""
        texto = ""
        shows = (self.ctx.comissoes.quantidade_shows_quartos(v["posicao"])
                 if v and v["modalidade"] == "mesa" and v["comanda"] else 0)
        drinks = sum(c["valor_cent"] for c in self.consumo_marcado if c["status"] == "pendente")
        if v and (self.comissao_marcada or shows or drinks):
            a_pagar = sum(c["valor_cent"] for c in self.comissao_marcada if c["status"] == "pendente")
            paga = sum(c["valor_cent"] for c in self.comissao_marcada if c["status"] == "paga")
            nome = self.ctx.comissoes.nome(v["posicao"])
            texto = f"ACERTO DA COMANDA {v['posicao']}{' ' + nome if nome else ''}     Comissão a pagar: {fmt.fmt_brl(a_pagar)}"
            if shows:
                texto += f"     + {shows} show(s) dos quartos (escolha a tarifa no acerto)"
            if drinks:
                texto += f"     Consumo dela: - {fmt.fmt_brl(drinks)}"
            if paga:
                texto += f"     Paga neste turno: {fmt.fmt_brl(paga)}"
            if a_pagar or shows or drinks:
                texto += "     F12 paga a garota" if self._comissao_na_linha() else "     Pague pelo botão Comissões"
        self.lbl_aviso_venda.setText(texto)
        self.lbl_aviso_venda.setVisible(bool(texto))

    def _modo_visual(self) -> str:
        return "claro" if self.ctx.banco.cfg("tema_visual") == "claro" else "escuro"

    def _mostrar_logo(self) -> None:
        """A logo da loja no alto da tela de venda."""
        from src.core import visual_da_casa
        por_logo(self.logo_loja, visual_da_casa.logo(), 176, 54, cores_do_caixa(self._modo_visual())["quadro"])

    def aplicar_tela_cheia(self, ligada: bool) -> None:
        """Caixa ocupando a tela toda (sem moldura) ou de volta à janela comum. O botão do cabeçalho mostra a ação seguinte."""
        if ligada:
            self.showFullScreen()
        else:
            self.showNormal()
        self.btn_tela_cheia.setText("Sair da tela cheia (Ctrl+F)" if ligada else "Tela cheia (Ctrl+F)")

    def alternar_tela_cheia(self) -> None:
        self.aplicar_tela_cheia(not self.isFullScreen())

    def _atualizar_marca_dagua(self) -> None:
        """Papel de parede do caixa: o logotipo da casa bem claro, por cima de tudo e sem receber clique. Refaz quando o
        modo claro/escuro muda (desenho claro no escuro, escuro no claro) e some se a opção estiver desligada."""
        if self.marca_dagua is not None:
            self.marca_dagua.setParent(None)
            self.marca_dagua.deleteLater()
            self.marca_dagua = None
        if not self.ctx.banco.cfg_bool("caixa_papel_de_parede", True):
            return
        from src.core import visual_da_casa
        from src.ui_qt import marca_dagua
        self.marca_dagua = marca_dagua.aplicar(self.centralWidget(), visual_da_casa.logo(), self._modo_visual() == "claro")
        if self.marca_dagua is not None:
            self.marca_dagua.acompanhar()
            self.marca_dagua.show()

    def _aplicar_estilo(self) -> None:
        """Atualiza os controles quando o operador alterna entre claro e escuro ou a cor e a logo da loja mudam."""
        from src.core import visual_da_casa
        modo = self._modo_visual()
        # A cor, a logo e a marca exclusiva podem chegar com o caixa aberto, e o desenho do fundo pode ser desligado.
        cara = (modo, visual_da_casa.assinatura(), self.ctx.banco.cfg_bool("caixa_papel_de_parede", True))
        if cara != getattr(self, "_estilo_cara", None):
            self._estilo_cara = cara
            if hasattr(self, "marca_dagua"):              # a tela já está montada
                self._mostrar_logo()
                self._atualizar_marca_dagua()
            self.setStyleSheet(ESTILO_CAIXA.substitute(cores_do_caixa(modo)))

    def _estilo_painel_cartoes(self) -> None:
        """O painel dos cartões é escuro (o visual da boate) no modo escuro e claro no modo claro, dentro do caixa claro."""
        modo = self._modo_visual()
        c = cores_do_caixa(modo)
        self.cartoes.definir_modo(modo)
        if hasattr(self, "painel_quartos"):
            self.painel_quartos.definir_modo(modo)
        estilo = (
            f"QFrame#painel_cartoes {{ background: {c['quadro']}; border: 1px solid {c['quadro_borda']}; border-radius: 12px; }}"
            f"QFrame#painel_cartoes QLabel {{ background: transparent; color: {c['texto']}; }}"
            f"QFrame#painel_cartoes QLabel#mudo {{ color: {c['suave']}; }}"
            f"QFrame#painel_cartoes QLabel#titulo {{ font-size: 15pt; color: {c['texto']}; }}"
            f"QFrame#painel_cartoes QLineEdit {{ background: {c['campo']}; color: {c['texto']}; border: 1px solid "
            f"{c['borda']}; border-radius: 6px; padding: 6px; }}"
            f"QFrame#painel_cartoes QPushButton {{ background: {c['cartao']}; color: {c['texto']}; border: 1px solid "
            f"{c['borda']}; border-radius: 6px; padding: 6px 12px; }}"
            f"QFrame#painel_cartoes QPushButton:hover {{ background: {c['cartao2']}; }}"
            f"QFrame#painel_cartoes QLineEdit:focus, QFrame#painel_cartoes QPushButton:focus {{ border: 2px solid {c['foco']}; }}"
            f"QFrame#painel_cartoes QWidget#area_mesas, QFrame#painel_cartoes QScrollArea, "
            f"QFrame#painel_cartoes QScrollArea > QWidget > QWidget "
            f"{{ background: transparent; }}")
        # Reaplicar o mesmo estilo faz o Qt recalcular o painel inteiro: isso rodava a cada item lançado.
        if self.painel_mesas.styleSheet() != estilo:
            self.painel_mesas.setStyleSheet(estilo)

    def _chave_atual(self) -> str | None:
        """O cartão da venda que está na tela: '0' (balcão) ou a comanda/mesa na notação da loja; None na caderneta e na entrega."""
        v = self.venda()
        if v is None or v["modalidade"] == "balcao":
            return "0"
        if v["modalidade"] == "mesa":
            return self.ctx.caixa.rotular_posicao(v["comanda"], v["posicao"])
        return None

    def carregar_mesas(self) -> None:
        if not self.com_mesas:
            return
        garotas = []
        if self.ctx.comissoes.ligada() and self.ctx.banco.cfg_bool("painel_mostra_garotas", True):   # garotas a pagar viram cartões
            garotas = [{"rotulo": self.ctx.caixa.rotular_posicao(True, p["garota"]), "total_cent": p["total_cent"],
                        "nome": p["nome"], "marcacoes": p["lancamentos"], "shows_quartos": p.get("shows_quartos", 0)}
                       for p in self.ctx.comissoes.pendentes_por_garota()]
        mesas = self.ctx.caixa.mesas()
        # Somente apresentação: lê pagamentos já registrados, sem recalcular ou fechar vendas.
        recebidos = {r["venda_id"]: r["recebido"] for r in self.ctx.banco.todos(
            """SELECT p.venda_id, SUM(p.valor_cent) AS recebido FROM pagamentos_venda p
               JOIN vendas v ON v.id = p.venda_id
               WHERE v.modalidade = 'mesa' AND v.status IN ('aberta', 'conta_enviada') GROUP BY p.venda_id""")}
        for mesa in mesas:
            mesa["recebido_cent"] = recebidos.get(mesa["id"], 0)
        self._aplicar_estilo()
        self._estilo_painel_cartoes()
        self.cartoes.atualizar(mesas, self.ctx.caixa.balcao_aberto(), self._chave_atual(), garotas)

    def _sugerir_valor(self) -> None:
        """No campo do valor já vem o que falta (com a taxa da forma escolhida, se ela cobrar)."""
        v = self.venda()
        if v is None:
            self.ent_valor.clear()
            return
        pago = sum(p["valor_cent"] for p in self.ctx.caixa.pagamentos(v["id"]))
        if v["modalidade"] == "caderneta" and not self.ctx.caixa.itens(v["id"]):
            falta = max(self.ctx.caixa.info_credito(v["id"])["divida"] - pago, 0)
            self.ent_valor.setText(fmt.fmt_num(falta) if falta else "")
            return
        falta = max(v["total_cent"] - pago, 0)
        if self._divisao and self._divisao[0] == v["id"] and falta:
            _, partes, atual = self._divisao
            self.ent_valor.setText(fmt.fmt_num(partes[atual]))
            self.avisar(f"Dividir conta: parte {atual + 1} de {len(partes)} — {fmt.fmt_brl(partes[atual])}", VERDE)
            return
        forma = self.cmb_forma.currentData()
        if falta and forma is not None:
            falta += self.ctx.caixa.acrescimo_da_forma(v["id"], int(forma))
        self.ent_valor.setText(fmt.fmt_num(falta) if falta else "")

    # ========================================================= turno
    def abrir_turno(self) -> None:
        if self.ctx.operador is None or self._turno() is not None:
            self.recarregar_tudo()
            return
        try:
            valor = ler_dinheiro(self.ent_fundo.text(), permitir_zero=True)
        except ValueError as e:
            self.dialogos.aviso("Abertura do turno", str(e))
            return
        numero = self.spin_turno.value()
        if not self.dialogos.confirmar("Abertura do turno", f"Abrir o turno {numero} com valor inicial de "
                                                            f"{fmt.fmt_brl(valor)}?"):
            return
        ok, _ = self._executar(self.ctx.turnos.abrir, self.ctx.operador_id, numero, valor)
        if ok:
            faltam = self._avisar_contagem()
            self.avisar(f"Turno {numero} aberto com {fmt.fmt_brl(valor)}." + (
                f" Hoje tem {faltam} {'produto' if faltam == 1 else 'produtos'} para contar, em Operações." if faltam else ""))
            self.recarregar_tudo()
            self.ent_codigo.setFocus()
    # ========================================================= itens
    def _pode_operar(self) -> bool:
        return not self._ocupado and not self._fechando_venda and self._pronto()

    def _pedir_convertido(self, titulo, rotulo, converter, padrao=""):
        while True:
            texto = self.dialogos.pedir_texto(titulo, rotulo, padrao=padrao)
            if texto is None:
                return None
            try:
                return converter(texto)
            except ValueError as e:
                self.dialogos.aviso(titulo, str(e))

    def _partes(self, produto: dict) -> list[int] | None:
        def numero(texto):
            if not texto.strip().isdigit() or not 1 <= int(texto) <= produto["partes"]:
                raise ValueError(f"Informe de 1 a {produto['partes']} partes.")
            return int(texto)
        n = self._pedir_convertido(produto["nome"], "Dividir em quantas partes? (1 = sem divisão)", numero, "2")
        if n is None:
            return None
        if n == 1:
            return []
        candidatos = [p for p in self.ctx.cadastros.listar("produtos", apenas_ativos=True)
                      if (p["compoe"] and p["id"] != produto["id"] if produto["composto"] else p["montagem"])]
        if not candidatos:
            self.dialogos.aviso("Montagem", "Não há produtos cadastrados para montar esta divisão.")
            return None
        partes = []
        for i in range(n):
            pid = self.dialogos.escolher(produto["nome"], f"Parte {i + 1} de {n}:",
                                         [(p["id"], p["nome"]) for p in candidatos])
            if pid is None:
                return None
            partes.append(pid)
        return partes

    def observacao_item(self) -> None:
        if not self._pode_operar():
            return
        sel = self._item_selecionado()
        if sel is None:
            return
        item_id, _ = sel
        if not self.ctx.banco.valor("SELECT usa_observacao FROM produtos WHERE id = "
                                    "(SELECT produto_id FROM itens_venda WHERE id = ?)", (item_id,)):
            self.dialogos.aviso("Observação", "Este produto não permite observações (habilite no cadastro).")
            return
        obs = self.ctx.cadastros.listar("observacoes")
        texto = (self.dialogos.escolher("Observação", "Escolha a observação:",
                                        [(r["texto"], f"{r['codigo']} - {r['texto']}") for r in obs]) if obs else
                 self.dialogos.pedir_texto("Observação", "Não há observações cadastradas. Digite a observação do item:"))
        if texto:
            ok, _ = self._executar(self.ctx.caixa.definir_observacao, item_id, texto)
            if ok:
                if not self._cozinha_espera_pagar():
                    self._enviar_remoto([item_id])
                self.recarregar()

    def desconto(self) -> None:
        if not self._pode_operar():
            return
        v = self.venda()
        if not v or not self.ctx.caixa.itens(v["id"]) or not self.ctx.banco.cfg_bool("usar_desconto", False):
            self.dialogos.aviso("Desconto", "O desconto está desligado ou a venda não tem itens.")
            return
        if not self._autorizar("caixa_desconto", "exigir_senha_desconto", "Desconto exige autorização:"):
            return
        modo = self.dialogos.escolher("Desconto", "Informar em:", [("valor", "Valor (R$)"), ("pct", "Percentual (%)")])
        if modo is None:
            return
        if modo == "pct":
            def percentual(texto):
                s = texto.strip().replace(",", ".")
                if not re.fullmatch(r"\d+(?:\.\d+)?", s) or not 0 <= float(s) <= 100:
                    raise ValueError("Informe um percentual de 0 a 100.")
                return float(s)
            valor = self._pedir_convertido("Desconto", "Percentual (0 a 100):", percentual)
        else:
            valor = self._pedir_convertido("Desconto", "Valor (R$; 0 retira):",
                                           lambda t: ler_dinheiro(t, permitir_zero=True))
        if valor is not None:
            self._executar(self.ctx.caixa.definir_desconto, v["id"], **{modo if modo == "pct" else "valor_cent": valor})
            self.recarregar()

    def servico(self) -> None:
        if not self._pode_operar():
            return
        v = self.venda()
        if not v or v["modalidade"] != "mesa":
            self.dialogos.aviso("Serviço", "O serviço manual é definido em mesas e comandas.")
            return
        texto = self.dialogos.pedir_texto("Serviço", "Valor do serviço (R$; 0 dispensa; vazio volta ao automático):")
        if texto is None:
            return
        try:
            cent = ler_dinheiro(texto, permitir_zero=True) if texto.strip() else None
        except ValueError as e:
            self.dialogos.aviso("Serviço", str(e))
            return
        self._executar(self.ctx.caixa.definir_servico, v["id"], cent)
        self.recarregar()

    # ========================================================= operações de mesas e comandas
    def transferir_mesa(self) -> None:
        if not self.com_mesas or not self._pode_operar():
            return
        v = self.venda()
        if not v or v["modalidade"] != "mesa":
            self.dialogos.aviso("Transferência", "Chame a mesa ou comanda que será transferida.")
            return
        destino = self._pedir_posicao("Transferência", "Mesa ou comanda de destino:")
        if destino is not None:
            ok, vid = self._executar(self.ctx.caixa.transferir_mesa, (bool(v["comanda"]), v["posicao"]), destino)
            if ok:
                self._limpar_entrada()
                self._cancelamento_autorizado = None
                self.venda_id = vid
                self.recarregar()

    def transferir_varias(self, destino_chave: str | None = None) -> None:
        if not self._pode_operar():
            return
        if destino_chave:                       # T num cartão do painel: ele é o destino
            try:
                destino = self.ctx.caixa.ler_posicao(destino_chave)
            except ErroNegocio as e:
                self.dialogos.aviso("Transferir várias", str(e))
                return
        else:
            destino = self._pedir_posicao("Transferir várias", "Mesa ou comanda de destino:")
        if destino is None:
            return
        def origens(texto):
            return [self.ctx.caixa.ler_posicao(x.strip()) for x in texto.split(",") if x.strip()]
        fontes = self._pedir_convertido("Transferir várias", "Origens separadas por vírgula:", origens)
        if fontes is not None:
            ok, _ = self._executar(self.ctx.caixa.transferir_varias, fontes, destino)
            if ok:
                self._cancelamento_autorizado = None
                self.recarregar()

    def transferir_item(self) -> None:
        if not self._pode_operar():
            return
        sel, v = self._item_selecionado(), self.venda()
        if not sel or not v or v["modalidade"] != "mesa":
            return
        item_id = sel[0]
        item = next((it for it in self.ctx.caixa.itens(v["id"]) if it["id"] == item_id), None)
        if item is None:
            return
        destino = self._pedir_posicao("Transferir item", "Mesa ou comanda de destino:")
        if destino is None:
            return
        qtd = self._pedir_convertido("Transferir item", "Quantidade a transferir:", fmt.para_qtd, _fmt_qtd(item["quantidade"]))
        if qtd is not None:
            self._executar(self.ctx.caixa.transferir_item, item_id, destino, qtd)
            self.recarregar()

    def _documento_operacao(self, titulo, preparar, nome, tipo, **kwargs) -> None:
        """A gravação já ocorreu: falhas na preparação/impressão não autorizam repetir a operação."""
        ok, texto = self._executar(preparar)
        if ok:
            self._executar(self._emitir, titulo, texto, nome, tipo=tipo, **kwargs)

    def pre_conta(self) -> None:
        if not self._pode_operar():
            return
        v = self.venda()
        if v and v["modalidade"] == "entrega":
            return self.emitir_pedido_entrega()
        if not v or v["modalidade"] != "mesa":
            self.dialogos.aviso("Pré-conta", "A pré-conta é enviada às mesas e comandas. Chame uma delas."
                                if self.com_mesas else "No balcão não há pré-conta. Receba e feche a venda (F12).")
            return
        ok, _ = self._executar(self.ctx.caixa.enviar_conta, v["id"])
        if ok:
            self.venda_id = None
            self._limpar_entrada()
            self.recarregar()
            self._documento_operacao("Pré-conta", lambda: self.ctx.impressao.pre_conta(v["id"]),
                                      f"pre_conta_{'comanda' if v['comanda'] else 'mesa'}_{v['posicao']}", "pre_conta")

    def consultar_comanda(self) -> None:
        if not self._pode_operar():
            return
        pos = self._pedir_posicao("Consulta de comanda", "Comanda ou mesa a consultar:")
        if pos is None:
            return
        ok, s = self._executar(self.ctx.caixa.situacao_posicao, *pos)
        if not ok:
            return
        nome, quando = nome_posicao(*pos), fmt.fmt_datahora(s.get("quando"))[:16]
        situacao = s["situacao"]
        if situacao == "paga":
            texto = f"{nome}: PAGA\nCupom {s['cupom']} - {fmt.fmt_brl(s['total_cent'])}\nem {quando}"
        elif situacao == "aberta":
            texto = (f"{nome}: ABERTA - A PAGAR {fmt.fmt_brl(s['total_cent'])}\n{s['itens']} item(ns), desde {quando}"
                     + ("\nA conta já foi enviada ao cliente." if s["conta_enviada"] else ""))
        elif situacao == "vazia":
            texto = f"{nome}: aberta, sem nenhum consumo."
        elif situacao == "cancelada":
            texto = f"{nome}: a última venda foi CANCELADA ({fmt.fmt_brl(s['total_cent'])}) em {quando}."
        else:
            texto = f"{nome}: nenhum registro."
        a_pagar = self.ctx.comissoes.pendente(pos[1]) if pos[0] else 0
        if a_pagar:
            texto += f"\n\nComissão da garota {pos[1]} a pagar: {fmt.fmt_brl(a_pagar)}."
        self._mostrar("Consulta de comanda", texto)

    def abrir_porteiro(self) -> None:
        """PIN, endereço e QR do celular. A página que o porteiro abre continua só de leitura."""
        if not self._pode_operar():
            return
        from src.ui_qt.porteiro import JanelaPorteiro
        pai = self.parent()
        if getattr(pai, "app", None) is None:
            pai = self
        JanelaPorteiro(self.ctx, pai).exec()

    # ========================================================= caderneta e entrega
    def _exigir_venda_vazia(self) -> bool:
        v = self.venda()
        if v and (self.ctx.caixa.itens(v["id"]) or self.ctx.caixa.pagamentos(v["id"])):
            self.dialogos.aviso("Modalidade", "Conclua, pague ou cancele a venda atual antes de trocar de modalidade.")
            return False
        ok, _ = self._executar(self._descartar_se_vazia)
        if ok:
            self.venda_id = None
            self._cancelamento_autorizado = None
            self._limpar_entrada()
        return ok

    def _escolher_cliente(self) -> int | None:
        texto = self.dialogos.pedir_texto("Cliente", "Número, nome ou telefone (vazio lista os ativos):")
        if texto is None:
            return None
        clientes = self.ctx.caderneta.buscar(texto, limite=200)
        cid = self.dialogos.escolher("Cliente", "Escolha o cliente:", [(c["id"],
              f"{c['numero_consulta']} - {c['nome']} · {c['telefone'] or ''} · {c['bairro'] or ''} · "
              f"Saldo {fmt.fmt_brl(c['saldo_cent'])} · Limite {fmt.fmt_brl(c['limite_cent'])}") for c in clientes]
              + [("novo", "Incluir cliente")])
        if cid == "novo":
            from src.ui_qt.cadastros import FormularioCadastro
            ok, cid = self._executar(self._incluir_cliente, FormularioCadastro)
            return cid if ok else None
        if cid is None:
            return None
        c = self.ctx.caderneta.obter(cid)
        if c and self.dialogos.confirmar("Cliente", f"Confirma {c['numero_consulta']} - {c['nome']}?\n"
                                         f"Saldo {fmt.fmt_brl(c['saldo_cent'])}"):
            return cid
        return None

    def _incluir_cliente(self, formulario) -> int | None:
        dlg = formulario(self.ctx, "clientes", parent=self)
        try:
            return dlg.id_ if dlg.exec() == QDialog.Accepted else None
        finally:
            dlg.deleteLater()

    def caderneta(self) -> None:
        if not self._pode_operar() or not self.ctx.banco.cfg_bool("usar_caderneta", False):
            return
        escolha = self.dialogos.escolher("Caderneta", "Operação:", [
            ("venda", "Venda a prazo / receber dívida"), ("consulta", "Consultar / extrato do cliente"),
            ("devedores", "Consultar devedores")])
        if escolha is None:
            return
        if escolha == "venda" and not self._exigir_venda_vazia():
            return
        if escolha == "devedores":
            cid = self.dialogos.escolher("Caderneta", "Devedores:", [
                (c["id"], f"{c['numero_consulta']} - {c['nome']} · {fmt.fmt_brl(c['saldo_cent'])}")
                for c in self.ctx.caderneta.devedores()])
        else:
            cid = self._escolher_cliente()
        if cid is None:
            return
        if escolha == "venda":
            ok, vid = self._executar(self.ctx.caixa.abrir_caderneta, cid)
            if ok:
                self.venda_id = vid
                self.recarregar()
        else:
            self.consultar_cliente(cid)

    def consultar_cliente(self, cliente_id: int) -> None:
        escolha = self.dialogos.escolher("Caderneta", "Consultar:", [
            ("extrato", "Extrato (tela / impressão)"), ("compras", "Últimas compras"), ("lancamentos", "Débitos / créditos e detalhes")])
        cad = self.ctx.caderneta
        if escolha == "extrato":
            self._documento_operacao("Extrato da caderneta", lambda: cad.texto_extrato(cliente_id, self.ctx.impressao.largura()),
                                      "caderneta", "relatorio")
        elif escolha == "compras":
            texto = "\n".join(f"Cupom {p['cupom']} · {fmt.fmt_data(p['data'])} · {p['nome']} · "
                              f"{_fmt_qtd(p['quantidade'])} · {fmt.fmt_brl(p['total_cent'])}" for p in cad.ultimas_compras(cliente_id))
            self._mostrar("Últimas compras", texto or "Nenhuma compra.")
        elif escolha == "lancamentos":
            linhas = cad.lancamentos(cliente_id)
            lid = self.dialogos.escolher("Caderneta", "Débitos e créditos:", [(l["id"],
                f"{l['criado_em']} · Cupom {l['cupom'] or ''} · {l['tipo']} · {fmt.fmt_brl(l['valor_cent'])} · {l['descricao'] or ''}")
                for l in linhas])
            lanc = next((l for l in linhas if l["id"] == lid), None)
            if lanc and lanc["venda_id"]:
                vid = lanc["venda_id"]
                texto = [f"{p['nome']} · {_fmt_qtd(p['quantidade'])} · {fmt.fmt_brl(p['total_cent'])}" for p in cad.produtos_da_venda(vid)]
                texto += [f"Pagamento em {p['tipo']} · {fmt.fmt_brl(p['valor_cent'])}" for p in cad.pagamentos_da_venda(vid)]
                self._mostrar("Detalhes do lançamento", "\n".join(texto) or "Sem produtos / pagamentos.")

    def entrega(self) -> None:
        if not self._pode_operar() or not self.ctx.banco.cfg_bool("usar_delivery", False):
            return
        escolha = self.dialogos.escolher("Delivery", "Operação:", [
            ("novo", "Novo pedido"), ("lista", "Entregas pendentes (receber / entregador / cancelar)")])
        if escolha is None:
            return
        if escolha == "novo":
            if not self._exigir_venda_vazia():
                return
            cid = self._escolher_cliente()
            if cid is None:
                return
            ok, vid = self._executar(self.ctx.entregas.abrir, cid)
            if ok:
                self.venda_id = vid
        elif escolha == "lista":
            pedidos = self.ctx.entregas.pendentes()
            vid = self.dialogos.escolher("Entregas pendentes", "Escolha o pedido:", [(p["id"],
                f"{p['posicao']} · {p['hora_pedido']} · {p['cliente']} · {p['endereco'] or ''} · {p['bairro'] or ''} · "
                f"{p['t_pedido']} min (rota: {p['t_entrega']} min) · {p['entregador'] or 'Sem entregador'} · {fmt.fmt_brl(p['total_cent'])}")
                for p in pedidos])
            if vid is None:
                return
            acao = self.dialogos.escolher("Pedido", "Operação:", [
                ("receber", "Receber / retomar pedido"), ("entregador", "Atribuir entregador"), ("cancelar", "Cancelar pedido")])
            if acao == "receber":
                if not self._exigir_venda_vazia():
                    return
                self.venda_id = vid
                self._limpar_entrada()
            elif acao == "entregador":
                eid = self._escolher_entregador()
                if eid is not None and self._executar(self.ctx.entregas.atribuir_entregador, vid, eid)[0]:
                    self._avisar_pedido_online()
            elif acao == "cancelar" and self._autorizar(
                    "caixa_cancelamento", "exigir_senha_cancelamento", "Cancelar pedido exige autorização:"):
                if self.dialogos.confirmar("Cancelar pedido", "Cancelar este pedido de entrega?", padrao_sim=False):
                    motivo = self._pedir_motivo("Cancelar pedido", "Motivo:", "pedido de entrega cancelado")
                    if motivo is not None and self._cartao_em_dia({"id": vid}):
                        cartoes = [c for p in self.ctx.caixa.pagamentos(vid) if (c := self.point.do_pagamento(p["id"]))]
                        if self._executar(self.ctx.caixa.cancelar_venda, vid, motivo)[0]:
                            self._avisar_pedido_online()
                            self._oferecer_devolucao(cartoes)
        self.recarregar()

    def _avisar_pedido_online(self) -> None:
        """Saiu, entregue ou cancelado: o cardápio do cliente atualiza sem esperar a próxima busca."""
        try:
            from src.sync import pedidos_online as rede
            rede.empurrar_avisos(self.ctx.banco)
        except Exception:  # noqa: BLE001 - a busca de 30 s tenta de novo
            pass

    def _escolher_entregador(self, opcional=False):
        opcoes = [(r["id"], r["nome"]) for r in self.ctx.cadastros.listar("operadores", apenas_ativos=True) if r["entregador"]]
        if not opcoes and not opcional:
            self.dialogos.aviso("Entregador", "Nenhum entregador cadastrado. Marque 'É entregador' no cadastro de operadores.")
            return None
        return self.dialogos.escolher("Entregador", "Quem leva o pedido?", ([("manter", "Manter entregador / sem entregador")] if opcional else []) + opcoes)

    def liberar_troco(self) -> None:
        if not self._pode_operar():
            return
        v = self.venda()
        if not v or v["modalidade"] != "entrega":
            return
        cent = self._pedir_convertido("Entrega", f"Total {fmt.fmt_brl(v['total_cent'])}. Cliente vai pagar com (R$):",
                                      lambda t: ler_dinheiro(t, permitir_zero=True), fmt.fmt_num(v["troco_para_cent"]))
        if cent is None:
            return
        eid = self._escolher_entregador(opcional=True)
        if eid is None:
            return
        mensagem = self.dialogos.pedir_texto("Entrega", "Mensagem para o pedido:", padrao=v["mensagem"] or "")
        if mensagem is None:
            return
        ok, troco = self._executar(self.ctx.entregas.definir_dados, v["id"], cent, None if eid == "manter" else eid, mensagem)
        if ok:
            self.avisar(f"Dados gravados. Troco a levar: {fmt.fmt_brl(troco)}.")
            self.recarregar()

    def emitir_pedido_entrega(self) -> None:
        if not self._pode_operar():
            return
        v = self.venda()
        if not v or v["modalidade"] != "entrega":
            return
        ok, _ = self._executar(self.ctx.entregas.emitir_pedido, v["id"])
        if ok:
            self.venda_id = None
            self._limpar_entrada()
            self.recarregar()
            self._documento_operacao("Pedido de entrega", lambda: self.ctx.impressao.pedido_entrega(v["id"]),
                                      f"entrega_{v['posicao']}", "entrega")

    # ========================================================= dinheiro e periféricos
    def sangria(self) -> None:
        if not self._pode_operar() or not self._autorizar("caixa_sangria", "exigir_senha_sangria", "Sangria exige autorização:"):
            return
        tipo = self.dialogos.escolher("Movimento financeiro", "Tipo:", [("saida", "Saída (sangria)"), ("entrada", "Entrada (suprimento)")])
        if tipo is None:
            return
        cent = self._pedir_convertido("Movimento financeiro", "Valor (R$):", ler_dinheiro)
        if cent is None:
            return
        desc = self.dialogos.pedir_texto("Movimento financeiro", "Descrição / motivo:")
        if desc is None:
            return
        ok, _ = self._executar(self.ctx.turnos.movimentar, self._turno()["id"], self.ctx.operador_id, tipo, cent, desc)
        if ok:
            self.avisar("Movimento financeiro registrado.")
            self._documento_operacao("Comprovante", lambda: self.ctx.impressao.comprovante_movimento(
                tipo, cent, desc, self.ctx.operador.nome), "sangria", "comprovante", abrir_gaveta=True)

    def repique(self) -> None:
        if not self.com_mesas or not self._pode_operar():
            return
        v = self.venda()
        pos = (bool(v["comanda"]), v["posicao"]) if v and v["modalidade"] == "mesa" else self._pedir_posicao(
            "Repique", "Comanda ou mesa que deixou o repique:")
        if pos is None:
            return
        cent = self._pedir_convertido("Repique", "Valor deixado pelo cliente (R$):", ler_dinheiro)
        if cent is not None:
            ok, _ = self._executar(self.ctx.turnos.repique, self._turno()["id"], self.ctx.operador_id, pos[1], cent, pos[0])
            if ok:
                self.avisar(f"Repique de {fmt.fmt_brl(cent)} registrado.")

    def gaveta(self) -> None:
        if not self._pode_operar() or not self._autorizar("caixa_gaveta", "exigir_senha_gaveta", "Abrir a gaveta exige autorização:"):
            return
        def abrir():
            self.ctx.banco.log("gaveta", "abertura manual", self.ctx.operador_id)
            try:
                self.ctx.gaveta().abrir()
            except DispositivoIndisponivel as e:
                self.dialogos.aviso("Gaveta", f"{e}\nA abertura foi registrada; o hardware não confirmou a abertura.")
                return False
            return True
        ok, abriu = self._executar(abrir)
        if ok and abriu:
            self.avisar("Comando de abertura enviado à gaveta.")

    def balanca(self) -> bool:
        """Põe na quantidade o peso do produto digitado. Devolve True quando o peso veio da balança (e não digitado à
        mão), para o lançamento automático saber que pode seguir."""
        if not self._pode_operar() or self.modo_comissao:
            return False
        p = self._produto_digitado(self.ent_codigo.text().strip())
        if not p:
            return False
        lido = True
        try:
            peso = self.ctx.balanca().ler_peso()
        except DispositivoIndisponivel as e:
            lido = False
            peso = self._pedir_convertido("Balança", f"{e}\nPeso manual (kg):", fmt.para_qtd, self.ent_qtd.text())
            if peso is None:
                return False
        self.ent_qtd.setText(_fmt_qtd(fmt.arred_qtd(peso)))
        self.ent_qtd.setFocus()
        self.ent_qtd.selectAll()
        return lido

    def rodizio(self) -> None:
        """Liga (ou desliga, com 0 pessoas) o rodízio da mesa/comanda na tela, pelo CaixaController."""
        if not self.com_mesas or not self._pode_operar() or not self.ctx.banco.cfg_bool("usar_rodizio", False):
            return
        v = self.venda()
        if not v or v["modalidade"] != "mesa":
            self.dialogos.aviso("Rodízio", "Chame uma mesa ou comanda antes de ligar o rodízio.")
            return
        ligado = bool(v.get("rodizio"))
        minimo = 0 if ligado else 1
        def numero(texto: str) -> int:
            if not texto.strip().isdigit() or not minimo <= int(texto) <= 999:
                raise ValueError(f"Informe de {minimo} a 999 pessoas.")
            return int(texto)
        rotulo = "Quantas pessoas estão no rodízio? (0 desliga o rodízio)" if ligado else \
            "Quantas pessoas estão no rodízio desta mesa?"
        pessoas = self._pedir_convertido("Rodízio", rotulo, numero, str(v["pessoas"] or 1))
        if pessoas is None:
            return
        if pessoas == 0:
            ok, _ = self._executar(self.ctx.caixa.desativar_rodizio, v["id"])
        else:
            ok, _ = self._executar(self.ctx.caixa.ativar_rodizio, v["id"], pessoas)
        self.recarregar()
        if ok:
            self.avisar("Rodízio desligado." if pessoas == 0 else f"Rodízio: {pessoas} pessoa(s).")

    def recarga(self) -> None:
        """Pré-pago: carrega crédito na comanda (ou mesa) da tela, pelo CaixaController; a sobra volta ao cliente no F12."""
        if not self.com_mesas or not self._pode_operar() or not self.ctx.banco.cfg_bool("usar_prepago", False):
            return
        v = self.venda()
        if not v or v["modalidade"] != "mesa":
            self.dialogos.aviso("Recarga", "Chame a comanda do cliente antes de carregar o crédito.")
            return
        onde = nome_posicao(v["comanda"], v["posicao"]).lower()
        valor = self._pedir_convertido("Recarga", f"Crédito a carregar na {onde} (R$):", ler_dinheiro)
        if valor is None:
            return
        forma = self.dialogos.escolher("Recarga", f"Como o cliente pagou os {fmt.fmt_brl(valor)}?",
                                       [(int(f["id"]), f["tipo"]) for f in self.ctx.caixa.formas_pagamento()])
        if forma is None:
            return
        ok, _ = self._executar(self.ctx.caixa.recarregar, v["id"], forma, valor)
        self.recarregar()
        if ok:
            saldo = self.ctx.caixa.saldo_prepago(v["id"])["saldo"]
            self.avisar(f"Crédito de {fmt.fmt_brl(valor)} carregado na {onde}. Saldo: {fmt.fmt_brl(saldo)}.")

    def alternar_leitor(self) -> None:
        """F3: liga/desliga o modo leitor óptico desta tela (como no caixa clássico)."""
        self.leitor = not self.leitor
        self.lbl_leitor.setText("LEITOR ÓPTICO ATIVO" if self.leitor else "")
        self.avisar("Leitor óptico " + ("ativado: cada item entra com quantidade 1." if self.leitor else "desativado."))

    def nomear_comanda(self) -> None:
        """Dá nome à comanda ou mesa da tela (aparece no painel), pelo CaixaController.definir_apelido."""
        if not self.com_mesas or not self._pode_operar():
            return
        v = self.venda()
        if not v or v["modalidade"] != "mesa":
            self.dialogos.aviso("Nome da comanda", "Escolha uma comanda ou mesa para dar nome a ela.")
            return
        texto = self.dialogos.pedir_texto(
            "Nome da comanda", f"Nome de {nome_posicao(v['comanda'], v['posicao']).lower()} "
            "(ex.: Carlos, Aniversário). Vazio tira o nome:", padrao=v["apelido"] or "")
        if texto is None:
            return
        ok, _ = self._executar(self.ctx.caixa.definir_apelido, v["id"], texto)
        self.recarregar()
        if ok:
            self.avisar("Nome da comanda gravado." if texto.strip() else "Nome da comanda removido.")

    def _liberar_numeros_do_turno(self, acao: str) -> bool:
        """Parcial e Redução Z mostram quanto deve haver na gaveta: só supervisor ou ADM, sem opção que desligue. As duas
        têm a mesma trava porque a Z do dia entrega os números que a parcial esconde."""
        return self.ctx.acesso.pode(self.ctx.operador, "rel_caixa") or self._pedir_supervisor(
            "rel_caixa", f"{acao} sempre exige senha de supervisor ou ADM:")

    def leitura_x(self) -> None:
        """Parcial gerencial do turno aberto (não fiscal), como em Impressora > Leitura X do caixa clássico."""
        turno = self._turno() if self._pode_operar() else None
        if turno is None or not self._liberar_numeros_do_turno("Tirar a parcial (Leitura X)"):
            return
        self._documento_operacao("Leitura X", lambda: self.ctx.impressao.leitura_x(turno["id"]), "leitura_x", "fechamento")

    def reducao_z(self) -> None:
        """Fechamento gerencial do dia (não fiscal), como em Impressora > Redução Z do caixa clássico."""
        if not self._pode_operar() or not self._liberar_numeros_do_turno("Tirar a Redução Z"):
            return
        self._documento_operacao("Redução Z", self.ctx.impressao.reducao_z, "reducao_z", "relatorio")

    def abrir_fila(self) -> None:
        """Fila de impressão (ver, reenviar, cancelar); a própria janela confere a permissão do operador."""
        from src.core.erros import ErroPermissao
        from src.ui_qt.fila_impressao import JanelaFilaImpressao
        if self.janela_fila is not None and _vivo(self.janela_fila) and self.janela_fila.isVisible():
            self.janela_fila.raise_()
            self.janela_fila.activateWindow()
            return
        try:
            self.janela_fila = JanelaFilaImpressao(self.ctx, self)
        except ErroPermissao as e:
            self.dialogos.aviso("Fila de impressão", str(e))
            return
        self.janela_fila.show()

    def _avisar_contagem(self) -> int:
        """Mostra a contagem do dia em Operações enquanto faltar produto. O caixa adicional não conta: o estoque é do principal."""
        faltam = 0
        if not getattr(self.ctx.banco, "remoto", False):
            from src.controllers.estoque_inteligente_controller import EstoqueInteligente
            ok, faltam = self._executar(EstoqueInteligente(self.ctx.banco, self.ctx.operador_id).falta_contar)
            faltam = faltam if ok else 0
        self.acoes["contagem"].setText(f"Contagem do dia ({faltam})")
        self.acoes["contagem"].setVisible(faltam > 0)
        return faltam

    def contagem_do_dia(self) -> None:
        if not self._pode_operar():
            return
        from src.ui_qt.estoque_inteligente import JanelaEstoqueInteligente
        ok, janela = self._executar(lambda: JanelaEstoqueInteligente(self.ctx, self, "contar", so_contagem=True))
        if not ok:
            return
        janela.exec()
        self._avisar_contagem()
        self.ent_codigo.setFocus()

    def abrir_devolucoes(self) -> None:
        if not self._pode_operar():
            return
        from src.ui_qt.devolucoes import JanelaDevolucoes
        ok, janela = self._executar(JanelaDevolucoes, self.ctx, self)
        if not ok:
            return
        janela.exec()
        self.recarregar_tudo()

    def reimprimir(self) -> None:
        if not self._pode_operar():
            return
        modo = self.dialogos.escolher("Reimprimir", "Cupom (2ª via, não fiscal):",
                                      [("ultimo", "Último cupom"), ("numero", "Por número")])
        if modo is None:
            return
        if modo == "ultimo":
            vid = self.ctx.banco.valor("SELECT id FROM vendas WHERE cupom IS NOT NULL AND status IN "
                                       "('fechada','cancelada') ORDER BY cupom DESC LIMIT 1")
        else:
            def numero(texto):
                if not texto.strip().isdigit() or int(texto) < 1:
                    raise ValueError("Informe um número de cupom maior que zero.")
                return int(texto)
            n = self._pedir_convertido("Reimprimir", "Número do cupom:", numero)
            if n is None:
                return
            vid = self.ctx.banco.valor("SELECT id FROM vendas WHERE cupom = ? AND status IN ('fechada','cancelada')", (n,))
        if vid is None:
            self.dialogos.aviso("Reimprimir", "Cupom não encontrado entre as vendas fechadas/canceladas.")
            return
        n = self.ctx.caixa.obter(vid)["cupom"]
        self._documento_operacao(f"2ª via cupom {n}", lambda: self.ctx.impressao.cupom(vid, segunda_via=True),
                                  f"2via_cupom_{n}", "cupom", venda_id=vid)

    def reimprimir_fechamento(self) -> None:
        """2ª via da folha de um turno já fechado (a impressora falhou, o papel sumiu), refeita do que o fechamento guardou.
        Mostra os números do turno: quem não tem nível para o relatório de fechamentos precisa da senha de um supervisor."""
        if not self._pode_operar():
            return
        if not self.ctx.acesso.pode(self.ctx.operador, "rel_caixa") and not self._pedir_supervisor(
                "rel_caixa", "Reimprimir o fechamento de um turno sempre exige autorização:"):
            return
        fechados = self.ctx.turnos.fechados_recentes(15)
        if not fechados:
            self.dialogos.aviso("Reimprimir fechamento", "Ainda não há turno fechado neste caixa.")
            return
        varios_caixas = len({t["terminal"] for t in fechados}) > 1
        opcoes = [(t["id"], f"{fmt.fmt_datahora(t['fechado_em'])[:16]}  ·  turno {t['numero']}"
                            + (f" do caixa {t['terminal']}" if varios_caixas else "")
                            + f"  ·  {t['operador'] or 'sem operador'}  (nº {t['id']})") for t in fechados]
        turno_id = self.dialogos.escolher("Reimprimir fechamento", "Turno fechado (2ª via da folha):", opcoes)
        if turno_id is None:
            return
        numero = next(t["numero"] for t in fechados if t["id"] == turno_id)
        self._documento_operacao(f"2ª via do fechamento do turno {numero}",
                                  lambda: self.ctx.impressao.reimpressao_fechamento(turno_id),
                                  f"2via_fechamento_turno_{numero}", "fechamento")

    def iniciar_cancelamento(self) -> None:
        if not self._pode_operar() or not self.venda():
            return
        self._cancelamento_autorizado = None
        if self._autorizar("caixa_cancelamento", "exigir_senha_cancelamento", "Cancelar linhas exige autorização:"):
            self._cancelamento_autorizado = (self.venda_id, self.ctx.operador_id, self._turno()["id"])
            self.tabela.setFocus()
            if self.tabela.rowCount():
                self.tabela.selectRow(self.tabela.rowCount() - 1)
            self.avisar("Selecione a linha e tecle Enter para cancelar. Esc retorna.", AMBAR)

    def _em_cancelamento(self) -> bool:
        turno = self._turno()
        return bool(turno and self._cancelamento_autorizado == (self.venda_id, self.ctx.operador_id, turno["id"]))

    def _ativar_linha(self, _item) -> None:
        if self._em_cancelamento():
            self.cancelar_item()

    def _esconder_produtos(self, _texto: str = "") -> None:
        self.lista_produtos.clear()
        self.lista_produtos.hide()
        self._achado = None
        self.lbl_achado.hide()
        self.linha_qtd_rapida.hide()

    def voltar_a_busca(self, texto: str | None = None) -> None:
        """Desiste do produto achado (ou da lista) sem lançar nada e devolve o cursor ao campo da busca.
        `texto`: o que o operador começou a digitar (substitui a busca); None mantém a busca, toda selecionada."""
        self._esconder_produtos()
        self.ent_qtd.setText("1")
        if texto is not None:
            self.ent_codigo.setText(texto)
            self.ent_codigo.setFocus()
            self.ent_codigo.end(False)
        else:
            self.ent_codigo.setFocus()
            self.ent_codigo.selectAll()
        self.avisar("Digite outra busca e tecle Enter.", AMBAR)

    def _tecla_na_lista(self, ev) -> bool:
        """Na lista dos produtos achados: letras, números e Backspace voltam para o campo da busca, já editando."""
        if ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            return False
        if ev.key() == Qt.Key_Backspace:
            self.voltar_a_busca(self.ent_codigo.text()[:-1])
            return True
        if ev.key() == Qt.Key_Escape:
            self.voltar_a_busca()
            return True
        letra = ev.text()
        if letra and letra.isprintable() and not letra.isspace() or letra == " ":
            self.voltar_a_busca(self.ent_codigo.text() + letra)
            return True
        return False

    def _tecla_na_quantidade(self, ev) -> bool:
        """Com o produto achado e o cursor na quantidade: digitar uma letra começa outra busca, e Backspace com a
        quantidade já vazia volta para a busca. Números continuam sendo a quantidade."""
        if self._achado is None or self.modo_comissao or ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            return False
        if ev.key() == Qt.Key_Backspace and not self.ent_qtd.text():
            self.voltar_a_busca()
            return True
        letra = ev.text()
        if letra and letra.isalpha():
            self.voltar_a_busca(letra)
            return True
        return False

    def _mostrar_achado(self, p: dict) -> None:
        """O produto escolhido pelo código, antes do Enter que lança: nome, estoque (se controla) e quantidade x preço."""
        self._achado = p
        self._achado_texto = self.ent_codigo.text().strip()
        self._achado_extra = self._acompanha(p)
        self._atualizar_achado()

    def _acompanha(self, p: dict) -> str:
        """O que vai junto do produto: a descrição do cadastro e as perguntas que o caixa vai fazer ao lançar."""
        from src.controllers.opcoes_produto_controller import OpcoesProdutoController
        try:
            opcoes = OpcoesProdutoController(self.ctx.banco)
            partes = [" ".join((p.get("texto_sugestao") or "").split()), opcoes.texto_escolhas(opcoes.grupos(p["id"]))]
        except ErroNegocio:
            return ""
        return "  ·  ".join(parte for parte in partes if parte)

    def _atualizar_achado(self, _texto: str = "") -> None:
        p = self._achado
        self.linha_qtd_rapida.setVisible(self._quantidade_antes and p is not None and not p.get("balanca"))
        if p is None:
            self.lbl_achado.hide()
            return
        preco = self.ctx.produtos.preco_vigente(p)
        try:
            qtd = fmt.para_qtd(self.ent_qtd.text() or "1")
        except ValueError:
            qtd = None
        estoque = f"   ·   estoque: {_fmt_qtd(p['qt_atual'])}" if p.get("controla_estoque") else ""
        conta = (f"{_fmt_qtd(qtd)} × {fmt.fmt_brl(preco)} = {fmt.fmt_brl(round(qtd * preco))}" if qtd and qtd > 0
                 else fmt.fmt_brl(preco))
        import html
        extra = getattr(self, "_achado_extra", "")
        self.lbl_achado.setText(f"<b>{p['nome']}</b>{estoque}   →   <b>{conta}</b>"
                                + (f"<br>{html.escape(extra)}" if extra else ""))
        self.lbl_achado.show()

    def _mudar_qtd(self, passo: int) -> None:
        """Os botões − e + da quantidade (nunca abaixo de 1)."""
        try:
            atual = fmt.para_qtd(self.ent_qtd.text() or "1")
        except ValueError:
            atual = 1
        self.ent_qtd.setText(_fmt_qtd(max(1, fmt.arred_qtd(atual + passo))))
        self._atualizar_achado()

    def _qtd_menos(self) -> None:
        self._mudar_qtd(-1)

    def _qtd_mais(self) -> None:
        self._mudar_qtd(1)

    def _etiqueta_venda(self, v: dict | None) -> None:
        """A etiqueta no alto da coluna do meio: BALCÃO, COMANDA, MESA, CADERNETA, ENTREGA ou, em rosa, GAROTA (a comanda com
        comissão marcada ou de uma garota cadastrada)."""
        if v is None or v["modalidade"] == "balcao":
            tipo, texto = "balcao", "BALCÃO"
        elif v["modalidade"] == "mesa" and v["comanda"]:
            garota = self.ctx.comissoes.ligada() and (bool(self.comissao_marcada) or bool(self.consumo_marcado)
                                                      or self.ctx.comissoes.garota(v["posicao"]) is not None)
            tipo, texto = ("garota", "GAROTA") if garota else ("comanda", "COMANDA")
        elif v["modalidade"] == "mesa":
            tipo, texto = "mesa", "MESA"
        else:
            tipo, texto = "outra", "CADERNETA" if v["modalidade"] == "caderneta" else "ENTREGA"
        fundo, letra, borda = ETIQUETAS[self._modo_visual()][tipo]
        self.lbl_etq_venda.setText(texto)
        self.lbl_etq_venda.setStyleSheet(f"background: {fundo}; color: {letra}; border: 1px solid {borda}; border-radius: 10px;"
                                         " padding: 2px 10px; font-size: 9pt; font-weight: bold;")

    def _mostrar_produtos(self, produtos: list[dict]) -> None:
        self.lista_produtos.clear()
        bandeira = self.ctx.produtos.bandeira2()      # uma leitura para a lista toda (no caixa adicional, cada uma é rede)
        for p in produtos:
            preco = ProdutoController.regra_preco_vigente(p, bandeira=bandeira)["preco_cent"]
            item = QListWidgetItem(f"{p['codigo']}  ·  {p['nome']}  ·  {fmt.fmt_brl(preco)}")
            item.setData(Qt.UserRole, int(p["id"]))
            self.lista_produtos.addItem(item)
        ponto = self.ent_codigo.mapToGlobal(QPoint(0, self.ent_codigo.height()))
        tela = self.screen().availableGeometry()
        largura = min(600, tela.width())
        altura = min(150, max(60, len(produtos) * 28 + 8))
        self.lista_produtos.resize(largura, altura)
        self.lista_produtos.move(min(ponto.x(), tela.right() - largura + 1),
                                 min(ponto.y(), tela.bottom() - altura + 1))
        self.lista_produtos.show()
        self.lista_produtos.setCurrentRow(0)
        self.lista_produtos.setFocus()

    def _produto_digitado(self, texto: str, somente_produto: bool = False) -> dict | None | bool:
        """O produto do campo do código: escolhido na lista, pelo código/barras/atalho ou pelo nome. Devolve False quando o
        texto foi tratado de outro jeito (posição, lista para escolher ou operação bloqueada)."""
        escolhido = self.lista_produtos.currentItem() if self.lista_produtos.isVisible() else None
        if escolhido is not None:
            produto_id = int(escolhido.data(Qt.UserRole))
            # A lista é um popup do Qt: enquanto aberta, prende o teclado e o mouse. Fecha já, antes das perguntas
            # do lançamento (gelada/natural, partes, opções, cascos, senha), senão a pergunta abre por baixo dela,
            # não recebe as teclas e o caixa parece travado.
            self._esconder_produtos()
            return self.ctx.produtos.por_id(produto_id)
        if not texto:
            self.avisar("Digite o código ou parte do nome do produto.", AMBAR)
            return False
        if not somente_produto and self.ctx.comissoes.eh_codigo(texto):
            self.ent_codigo.clear()
            self.lancar_comissao()
            return False
        if not somente_produto and self.ctx.comissoes.eh_codigo_consumo(texto):
            self.ent_codigo.clear()
            self.lancar_comissao("consumo")
            return False
        if not somente_produto and self.ctx.caixa.eh_codigo_saida(texto):
            self.ent_codigo.clear()
            self.liberar_saida()
            return False
        p = self.ctx.produtos.buscar_codigo(texto)
        if p is None and not somente_produto and self.com_mesas and parece_posicao(texto):
            self.ent_codigo.clear()
            self.ent_pos.setText(texto)
            self.chamar_posicao()
            return False
        if p is None and not texto.isdigit():
            achados = self.ctx.produtos.pesquisar(texto)
            if len(achados) == 1:
                p = achados[0]
            elif achados:
                self._mostrar_produtos(achados)
                self.avisar(f"{len(achados)} produtos com '{texto}'. Escolha na lista e tecle Enter.", AMBAR)
                return False
        if p is None and texto.isdigit() and len(texto) >= 8:
            p = self._cadastro_rapido(texto)
            if p is None:
                self.ent_codigo.setFocus()
                return False
        if p is None:
            self.avisar(f"Produto '{texto}' não encontrado.", VERMELHO)
            self.ent_codigo.selectAll()
            return False
        return p

    def _cadastro_rapido(self, cbarra: str) -> dict | None:
        """Produto desconhecido no leitor: procura o nome (e a foto) na internet e, numa tela só, o operador confere o
        nome e põe preço, custo e quantidade. Exige a permissão de cadastro ou a autorização de um supervisor."""
        if not self.dialogos.confirmar("Produto novo",
                                       f"O código {cbarra} não está cadastrado.\nCadastrar o produto agora?"):
            return None
        if not self.ctx.acesso.pode(self.ctx.operador, "cad_produtos") and not self._pedir_supervisor(
                "cad_produtos", "Cadastrar produto pelo caixa sempre exige autorização:"):
            return None
        achado = {"categoria": "", "ncm": "", **self._buscar_produto_na_internet(cbarra)}
        achado["fonte"] = achado.get("fonte") or ("internet" if achado.get("nome") else "")
        categorias = [(r["id"], f"{r['nome']} - {r['grupo']}", r["nome"]) for r in self.ctx.banco.todos(
            "SELECT s.id, s.nome, g.nome AS grupo FROM subgrupos s "
            "JOIN grupos g ON g.id = s.grupo_id ORDER BY g.nome, s.nome")]
        from src.core import edicao
        operador = self.ctx.operador
        com_custo = bool(operador and operador.nivel >= 4)       # custo e lucro: só gerente e dono, como no cadastro
        dados = self.dialogos.produto_novo(cbarra, achado, categorias, com_gelada=not edicao.atual().sem_gelada,
                                           com_custo=com_custo, categoria_padrao=self._subgrupo_rapido)
        if not dados:
            return None
        ok, p = self._executar(self.ctx.produtos.cadastrar_rapido, cbarra, dados["nome"], dados["preco_cent"],
                              dados["subgrupo_id"], dados["estoque"], self.ctx.operador_id,
                              preco_gelada_cent=dados["preco_gelada_cent"], custo_cent=dados["custo_cent"],
                              ncm=achado.get("ncm") or "")
        if not ok:
            return None
        self._subgrupo_rapido = p["subgrupo_id"]
        if achado.get("foto") is not None:
            try:                                  # a foto não impede o cadastro: sem ela o produto segue sem foto
                from src.controllers.foto_produto_controller import FotoProdutoController
                FotoProdutoController(self.ctx.banco).gravar(p["id"], achado["foto"])
            except ErroNegocio:
                pass
        return p

    def _buscar_produto_na_internet(self, cbarra: str) -> dict:
        """Nome, categoria, NCM e foto do produto novo pelo código de barras: o que as lojas já cadastraram e, depois, a base
        pública Open Food Facts. Sem internet ou sem achar: segue o cadastro digitando, sem travar o caixa."""
        from src.controllers import ficha_barras
        self.avisar("Buscando o nome e a foto do produto na internet…", AMBAR)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            from src.ui_qt.trabalho import esperar
            base = ficha_barras.base_da_nuvem(self.ctx.banco)
            return esperar(lambda: ficha_barras.buscar(base, cbarra), 8)
        except (ErroNegocio, TimeoutError):
            return dict(ficha_barras.VAZIA)
        finally:
            QApplication.restoreOverrideCursor()
            self.avisar("")

    def _enter_codigo(self) -> None:
        """Enter no campo do código: no modo comissão vai para o valor; senão lança o produto."""
        if self.modo_comissao:
            self._comissao_ir_ao_valor()
        elif not self.ent_codigo.text().strip() and self._pronto() and not self._ocupado:
            self.ir_para_pagamento()
        else:
            self.lancar_item(pedir_quantidade=True)

    def _clicar_lancar(self) -> None:
        """Botão Lançar. Na adega, com o produto ainda não conferido e a quantidade intocada, leva à quantidade primeiro."""
        intocada = self.ent_qtd.text().strip() in ("", "1")
        self.lancar_item(pedir_quantidade=self._quantidade_antes and not self._escolha_valendo() and intocada)

    # ---- adega, para quem usa o mouse: mais vendidos, quantidade e dinheiro com um clique, venda em espera
    def _carregar_mais_vendidos(self) -> None:
        if self.mais_vendidos is None:
            return
        from src.controllers.mais_vendidos_controller import MaisVendidosController
        self.mais_vendidos.mostrar(MaisVendidosController(self.ctx.banco).lista(), self.ctx.produtos.bandeira2())

    def _produto_do_botao(self, produto_id: int) -> None:
        """O botão só escolhe o produto: a quantidade vem antes de lançar, como na busca. Se o operador já tinha digitado
        a quantidade (6 e depois o botão), ela vale e o item entra."""
        if not self._pronto() or self._ocupado:
            return
        p = self.ctx.produtos.por_id(produto_id)
        if p is None or not p["ativo"]:
            self._carregar_mais_vendidos()
            self.avisar("Este produto saiu do cadastro.", VERMELHO)
            return
        digitada = self._achado is None and self.ent_qtd.text().strip() not in ("", "1")
        self._esconder_produtos()
        self.ent_codigo.setText(p["nome"])
        self.lancar_item(pedir_quantidade=not digitada, produto_id=produto_id)

    def consultar_preco(self) -> None:
        """F1: quanto custa, sem lançar. O que estiver digitado no campo do código já entra na consulta."""
        if not self._pode_operar():
            return
        from src.ui_qt.consulta_preco import JanelaConsultaPreco
        digitado = "" if self._achado is not None else self.ent_codigo.text().strip()
        self._esconder_produtos()
        janela = JanelaConsultaPreco(self.ctx, self, digitado)
        escolhidos: list[int] = []
        janela.lancar.connect(escolhidos.append)
        janela.exec()
        janela.deleteLater()
        self.ent_codigo.clear()
        if escolhidos:
            self._produto_do_botao(escolhidos[0])
        else:
            self.ent_codigo.setFocus()

    def _arrumar_mais_vendidos(self) -> None:
        if self.ctx.operador is None or not (self.ctx.acesso.pode(self.ctx.operador, "cad_produtos") or self._pedir_supervisor(
                "cad_produtos", "Arrumar os botões do caixa sempre exige senha de supervisor ou ADM:")):
            return
        from src.ui_qt.mais_vendidos import ArrumarMaisVendidos
        janela = ArrumarMaisVendidos(self.ctx, self)
        janela.exec()
        janela.deleteLater()
        self._carregar_mais_vendidos()
        self.ent_codigo.setFocus()

    def _quantidade_rapida(self, quantidade: int) -> None:
        if self._achado is None or not self._escolha_valendo():
            return
        self.ent_qtd.setText(str(quantidade))
        self.lancar_item()

    def _dinheiro_rapido(self, cent: int | None) -> None:
        """Recebe em dinheiro o valor certo (None) ou a nota que o cliente deu. Nota menor que a conta não entra: seria
        um pagamento pela metade sem o operador perceber."""
        if not self._pode_operar():
            return
        v = self.venda()
        if v is None or not self.ctx.caixa.itens(v["id"]):
            self.dialogos.aviso("Pagamento", "Lance ao menos um item antes de receber.")
            return
        formas = {f["id"]: f for f in self.ctx.caixa.formas_pagamento()}
        indice = next((i for i in range(self.cmb_forma.count())
                       if "dinheiro" in str((formas.get(self.cmb_forma.itemData(i)) or {}).get("tipo") or "").lower()), None)
        if indice is None:
            self.dialogos.aviso("Pagamento", "A loja não tem a forma Dinheiro ativa.")
            return
        self.cmb_forma.setCurrentIndex(indice)
        self._sugerir_valor()
        if cent is not None:
            falta = ler_valor_pagamento(self.ent_valor.text() or "0,00") if self.ent_valor.text() else 0
            if cent < falta:
                self.avisar(f"{fmt.fmt_brl(cent)} não cobre a conta: faltam {fmt.fmt_brl(falta)}.", VERMELHO)
                return
            self.ent_valor.setText(fmt.fmt_num(cent))
        self.receber()

    def _mostrar_espera(self) -> None:
        guardadas = self.ctx.caixa.em_espera() if self._quantidade_antes else []
        self.btn_retomar.setVisible(bool(guardadas))
        self.btn_retomar.setText(f"Em espera ({len(guardadas)})")

    def deixar_em_espera(self) -> bool:
        if not self._pode_operar():
            return False
        v = self.venda()
        if v is None:
            self.avisar("Não há venda para deixar em espera.", AMBAR)
            return False
        ok, _ = self._executar(self.ctx.caixa.por_em_espera, v["id"])
        if ok:
            self.venda_id = None
            self._limpar_entrada()
            self.avisar("Venda em espera. Para voltar a ela, use o botão Em espera.", AMBAR)
            self.recarregar()
            self.ent_codigo.setFocus()
        return ok

    def retomar_espera(self) -> None:
        if not self._pode_operar():
            return
        guardadas = self.ctx.caixa.em_espera()
        if not guardadas:
            self.recarregar()
            return
        escolha = guardadas[0]["id"] if len(guardadas) == 1 else self.dialogos.escolher(
            "Vendas em espera", "Qual venda continuar?",
            [(e["id"], f"{e['em'][11:16]} · {fmt.fmt_brl(e['total_cent'])} · {e['resumo']}") for e in guardadas])
        if escolha is None:
            return
        v = self.venda()
        if v is not None and self.ctx.caixa.itens(v["id"]):
            # A que está na tela troca de lugar com a escolhida: sai uma da espera antes de entrar a outra.
            def trocar():
                with self.ctx.banco.transacao():
                    self.ctx.caixa.retomar_da_espera(escolha)
                    self.ctx.caixa.por_em_espera(v["id"])
            ok, _ = self._executar(trocar)
        else:
            ok, _ = self._executar(self.ctx.caixa.retomar_da_espera, escolha)
        if ok:
            self.venda_id = escolha
            self._limpar_entrada()
            self.avisar("Venda retomada.")
        self.recarregar()
        self.ent_codigo.setFocus()

    def _escolha_valendo(self) -> bool:
        """O produto mostrado ainda é o do campo do código (ninguém trocou o texto depois da escolha)."""
        return self._achado is not None and self.ent_codigo.text().strip() == self._achado_texto

    def _enter_quantidade(self) -> None:
        """Enter na quantidade: lança. Se o que entrou ali foi um código de barras (o operador passou o produto seguinte
        no leitor sem confirmar este), lança o que esperava e segue com o que foi lido, em vez de vender milhões."""
        texto = self.ent_qtd.text().strip()
        if self.modo_comissao or not self._escolha_valendo() or not (texto.isdecimal() and len(texto) >= 8):
            self.lancar_item()
            return
        quantidade, codigo = "1", texto
        if self.ctx.produtos.buscar_codigo(texto) is None and len(texto) > 13 \
                and self.ctx.produtos.buscar_codigo(texto[-13:]) is not None:
            quantidade, codigo = texto[:-13], texto[-13:]         # digitou 3 e passou o leitor em seguida
        elif self.ctx.produtos.buscar_codigo(texto) is None:
            self.ent_qtd.setText("1")
            self.ent_qtd.selectAll()
            self._atualizar_achado()
            self.avisar(f"O código {texto} não está cadastrado e entrou na quantidade. Confirme a quantidade de "
                        f"{self._achado['nome']} e passe o produto de novo.", VERMELHO)
            return
        self.ent_qtd.setText(quantidade)
        self.lancar_item()
        if self._achado is not None:                  # desistiu numa pergunta do lançamento: o seguinte espera
            return
        self.ent_codigo.setText(codigo)
        self._enter_codigo()

    def ir_para_pagamento(self) -> None:
        """Enter com o código vazio, como no caixa clássico, leva ao pagamento pelo teclado: forma (setas, número ou inicial)
        -> Enter -> valor -> Enter -> Enter fecha. Conta já paga por inteiro: o Enter fecha direto."""
        v = self.venda()
        itens = self.ctx.caixa.itens(v["id"]) if v else []
        if v is None or not (itens or v["modalidade"] == "caderneta" or v["prepago"]) or (
                v["modalidade"] == "caderneta" and itens):
            self.fechar_venda()          # nada a receber aqui: comissão da garota, caderneta ou o aviso de sempre (como F12)
            return
        pago = sum(p["valor_cent"] for p in self.ctx.caixa.pagamentos(v["id"]))
        if itens and pago > 0 and pago >= v["total_cent"]:
            self.fechar_venda()
            return
        if self._pagamento_direto():
            self._sugerir_valor()
            falta = self.ent_valor.text() or "0,00"
            if self.cmb_forma.currentIndex() < 0:          # a casa manda escolher a forma em toda venda
                self.avisar(f"Escolha a forma de pagamento: {self._dica_formas()} (ou as setas). "
                            f"Depois o Enter recebe R$ {falta} e fecha.", AMBAR)
            else:
                self.avisar(f"Enter recebe R$ {falta} em {self.cmb_forma.currentText()} e fecha. Recebeu mais? Digite o "
                            f"valor. Outra forma: {self._dica_formas()} (ou as setas).", AMBAR)
            self.ent_valor.setFocus()
            self.ent_valor.selectAll()
            return
        self.avisar("Forma de pagamento: setas, o número ou a inicial. Enter confirma.", AMBAR)
        self.cmb_forma.setFocus()

    def _pagamento_direto(self) -> bool:
        """Recebimento direto (Configurações > Caixa; ligado no Will Adega): o Enter vai ao valor, e a conta paga fecha."""
        return self.ctx.banco.cfg_bool("pagamento_direto")

    def _tecla_valor(self, ev) -> bool:
        """No recebimento direto, o campo do valor também escolhe a forma: a letra inicial ou as setas para cima e para baixo.
        O valor volta ao que falta nessa forma, já selecionado. Devolve True quando tratou a tecla."""
        if not self._pagamento_direto():
            return False
        tecla, total = ev.key(), self.cmb_forma.count()
        if tecla in (Qt.Key_Up, Qt.Key_Down) and total:
            atual = self.cmb_forma.currentIndex()
            if atual < 0:                                 # nenhuma marcada: para baixo começa na primeira, para cima na última
                self.cmb_forma.setCurrentIndex(0 if tecla == Qt.Key_Down else total - 1)
            else:
                self.cmb_forma.setCurrentIndex((atual + (1 if tecla == Qt.Key_Down else -1)) % total)
        elif not self._forma_pela_inicial(ev):
            return False
        self._sugerir_valor()
        self.ent_valor.selectAll()
        if self.cmb_forma.currentIndex() < 0:
            self.avisar(f"Nenhuma forma começa com essa letra. Formas: {self._dica_formas()} (ou as setas).", AMBAR)
        else:
            self.avisar(f"{self.cmb_forma.currentText()}: Enter recebe e fecha.", AMBAR)
        return True

    def _forma_escolhida(self) -> None:
        """Enter (ou o número da forma) na lista de formas: o foco vai para o valor, já selecionado para digitar por cima.
        Conta já paga e o operador escolhe outra forma: errou a forma (Débito em vez de Dinheiro), então oferece trocar."""
        if self._trocar_forma_paga():
            return
        self.ent_valor.setFocus()
        self.ent_valor.selectAll()

    def _trocar_forma_paga(self) -> bool:
        """Troca a forma do último pagamento quando a conta já está paga e o operador escolhe outra forma na lista. Sem isso
        o valor sugerido é zero e o Receber recusa: o caixa só saía cancelando a venda inteira. Devolve True se tratou."""
        v = self.venda()
        if v is None or self._ocupado or self._fechando_venda:
            return False
        pags = self.ctx.caixa.pagamentos(v["id"])
        forma = self.cmb_forma.currentData()
        if not pags or forma is None or sum(p["valor_cent"] for p in pags) < v["total_cent"]:
            return False
        ultimo = pags[-1]
        if int(ultimo["tipo_pagamento_id"]) == int(forma):
            return False                                  # mesma forma: nada a trocar (Enter segue o fluxo normal)
        nova = self.cmb_forma.currentText()
        aviso = ""
        if self.pix.forma_e_pix(int(ultimo["tipo_pagamento_id"])) and self.ctx.banco.um(
                "SELECT 1 FROM pix_cobrancas WHERE pagamento_id = ? AND situacao = 'aprovado'", (ultimo["id"],)):
            aviso = "\n\nAtenção: esse Pix já foi confirmado pelo banco (o dinheiro está na conta)."
        elif self.point.do_pagamento(ultimo["id"]):
            aviso = "\n\nAtenção: esse cartão já foi aprovado na maquininha. Em seguida dá para devolver ao cliente."
        if not self.dialogos.confirmar(
                "Trocar forma de pagamento",
                f"A conta já está paga: {ultimo['tipo']} {fmt.fmt_brl(ultimo['valor_cent'])}.\n"
                f"Trocar para {nova}?{aviso}", padrao_sim=not aviso):
            self.cmb_forma.setFocus()
            return True
        cartao = self.point.do_pagamento(ultimo["id"])
        ok, _ = self._executar(self.ctx.caixa.remover_pagamento, int(ultimo["id"]))
        if ok:
            self._divisao = None
        self.recarregar()
        if ok and cartao is not None:
            self._oferecer_devolucao([cartao])
        indice = self.cmb_forma.findData(forma)
        if indice >= 0:
            self.cmb_forma.setCurrentIndex(indice)        # o recarregar pode ter voltado à forma padrão
        if ok:
            self.avisar(f"{ultimo['tipo']} removido. Confira o valor em {nova} e tecle Enter.", AMBAR)
            self.ent_valor.setFocus()
            self.ent_valor.selectAll()
        return True

    def _tecla_forma(self, ev) -> bool:
        """Teclas da lista de formas: Enter confirma; 1 a 9 escolhe a forma pelo número; uma letra escolhe pela inicial (a da
        última palavra vale primeiro: Cartão Crédito = C, Cartão Débito = D, Pix = P). Devolve True quando tratou a tecla."""
        tecla, texto = ev.key(), ev.text()
        if tecla in (Qt.Key_Return, Qt.Key_Enter):
            self._forma_escolhida()
            return True
        if len(texto) == 1 and texto.isdigit():
            n = int(texto)
            if 1 <= n <= self.cmb_forma.count():
                self.cmb_forma.setCurrentIndex(n - 1)
                self._forma_escolhida()
            return True
        return self._forma_pela_inicial(ev)

    def _forma_pela_inicial(self, ev) -> bool:
        """Uma letra escolhe a forma pela inicial (repetir a letra passa para a seguinte). Devolve True se era uma letra."""
        texto = ev.text()
        if len(texto) == 1 and texto.isalpha() and not ev.modifiers() & (Qt.ControlModifier | Qt.AltModifier):
            letra, total, atual = texto.lower(), self.cmb_forma.count(), self.cmb_forma.currentIndex()
            ordem = [i for i in list(range(atual + 1, total)) + list(range(0, atual + 1))]
            palavras = {i: self.cmb_forma.itemText(i).lower().split() for i in ordem}
            for acerta in (lambda ps: ps[-1].startswith(letra), lambda ps: any(w.startswith(letra) for w in ps)):
                achou = next((i for i in ordem if palavras[i] and acerta(palavras[i])), None)
                if achou is not None:
                    self.cmb_forma.setCurrentIndex(achou)
                    break
            return True
        return False

    def lancar_item(self, pedir_quantidade: bool = False, produto_id: int | None = None) -> None:
        """Lança o produto do campo do código. Com `pedir_quantidade` (Enter no código), como no caixa clássico: o código só
        escolhe o produto e o Enter leva ao campo da quantidade; um segundo Enter (ou o botão Lançar) lança. Não pergunta com o
        modo leitor ligado (F3), com "6*código" ou em produto de balança (que pesa direto). Na adega, o modo leitor só
        dispensa a pergunta no código de barras lido: nome, código curto e item da lista passam pela quantidade."""
        if not self._pronto() or self._ocupado:
            return
        if self.modo_comissao:                        # Enter na quantidade (o valor) ou botão Lançar: grava a comissão
            self._comissao_confirmar()
            return
        texto = self.ent_codigo.text().strip()
        quantidade_codigo = QTD_ANTES_DO_CODIGO.fullmatch(texto)
        resto = quantidade_codigo.group(2).strip() if quantidade_codigo else texto
        quarto_garota = QUARTO_GAROTA.fullmatch(resto) if produto_id is None else None
        if quarto_garota and self.ctx.quartos.pela_comanda():
            if quantidade_codigo:                     # 2*113Q3 = 2 blocos (1h)
                self.ent_qtd.setText(quantidade_codigo.group(1))
            garota = quarto_garota.group(1) or quarto_garota.group(3)
            quarto = quarto_garota.group(2) or quarto_garota.group(4)
            self.lancar_quarto(int(garota), int(quarto) if quarto else None)
            return
        if resto.isdecimal() and len(resto) <= 5 and self.ctx.quartos.pela_comanda() and not self.lista_produtos.isVisible():
            if self._numero_e_da_garota(resto):
                if quantidade_codigo:
                    self.ent_qtd.setText(quantidade_codigo.group(1))
                self.lancar_quarto(int(resto))
                return
        if quantidade_codigo:
            self.ent_qtd.setText(quantidade_codigo.group(1))
            texto = quantidade_codigo.group(2).strip()
        da_lista = self.lista_produtos.isVisible() and self.lista_produtos.currentItem() is not None
        conferido = not pedir_quantidade and not da_lista and self._escolha_valendo()
        if produto_id is not None:                    # botão dos mais vendidos: o produto já é conhecido
            p = self.ctx.produtos.por_id(produto_id)
            conferido = not pedir_quantidade
        elif conferido:            # veio da quantidade: é o produto escolhido, não uma busca nova pelo mesmo texto
            p = self.ctx.produtos.por_id(self._achado["id"])
        else:
            p = self._produto_digitado(texto, somente_produto=quantidade_codigo is not None)
        if p is False:
            return
        if p is None or not p["ativo"]:
            self.avisar("Produto não encontrado.", VERMELHO)
            return
        if self._fechamento_trava_a_venda():
            return
        lido = produto_id is None and not da_lista and texto.isdecimal() and len(texto) >= 8
        if pedir_quantidade and not quantidade_codigo and (not self.leitor or (self._quantidade_antes and not lido)):
            if p.get("balanca"):
                # Produto de balança: pesa direto. Com o peso lido da balança, lança sem pedir outro Enter (desliga em
                # `balanca_lanca_direto`); peso digitado à mão ainda espera a conferência.
                if self.balanca() and self.ctx.banco.cfg_bool("balanca_lanca_direto", True):
                    self.lancar_item()
                elif self._quantidade_antes:
                    self._mostrar_achado(p)           # o Enter (ou o Lançar) seguinte lança este peso, sem pesar de novo
                return
            self.ent_qtd.setText("1")
            self._mostrar_achado(p)
            self.avisar(f"{p['nome']}  ·  {fmt.fmt_brl(self.ctx.produtos.preco_vigente(p))}.  "
                        "Digite a quantidade e tecle Enter. Produto errado? Digite outro nome ou tecle Esc.", AMBAR)
            self.ent_qtd.setFocus()
            self.ent_qtd.selectAll()
            return
        try:
            qtd = fmt.para_qtd(self.ent_qtd.text() or "1")
        except ValueError:
            self.avisar("Quantidade inválida.", VERMELHO)
            self.ent_qtd.setFocus()
            self.ent_qtd.selectAll()
            return
        if not math.isfinite(qtd) or qtd <= 0:
            self.dialogos.erro("Erro", "Informe uma quantidade maior que zero e finita.")
            self.ent_qtd.setFocus()
            self.ent_qtd.selectAll()
            return
        if self.leitor and not conferido and not quantidade_codigo and not p["aceita_decimal"] and p["partes"] <= 1:
            qtd = 1                                   # modo leitor: cada leitura é uma unidade (6*código continua valendo)
        partes = None
        if p["partes"] > 1 and (p["composto"] or self.ctx.banco.valor(
                "SELECT COUNT(*) FROM produtos WHERE montagem = 1 AND ativo = 1")):
            partes = self._partes(p)
            if partes is None:
                return
        opcoes = {}
        from src.controllers.opcoes_produto_controller import OpcoesProdutoController
        if OpcoesProdutoController(self.ctx.banco).grupos(p["id"]):
            from src.ui_qt.opcoes_produto import DialogoEscolherOpcoes
            dialogo = DialogoEscolherOpcoes(self.ctx.banco, p["id"], self)
            try:
                if dialogo.exec() != QDialog.DialogCode.Accepted:
                    return
                opcoes["opcoes_ids"] = dialogo.opcoes_ids
            finally:
                dialogo.deleteLater()
        if p.get("preco_gelada_cent", 0) > 0:
            temperatura = self.dialogos.escolher(
                "Temperatura da bebida", f"{p['nome']}: como o cliente vai levar? "
                "(preço unitário de tabela; atacado automático no balcão)",
                [("natural", f"Natural · {fmt.fmt_brl(self.ctx.produtos.preco_vigente(p))}"),
                 ("gelada", f"Gelada · {fmt.fmt_brl(self.ctx.produtos.preco_gelada_vigente(p))}")])
            if temperatura is None:
                return
            opcoes["temperatura"] = temperatura
        if p.get("casco_produto_id"):
            casco = self.ctx.produtos.por_id(p["casco_produto_id"])
            if casco is None:
                self.dialogos.aviso("Cascos / vasilhames", "Casco não encontrado. Confira o cadastro do produto.")
                return
            maximo = max(0, math.floor(qtd))
            def cascos(texto):
                s = texto.strip()
                if not s.isascii() or not s.isdecimal() or not 0 <= int(s) <= maximo:
                    raise ValueError(f"Informe um número inteiro de 0 a {maximo}.")
                return int(s)
            quantidade_cascos = self._pedir_convertido(
                "Cascos / vasilhames", f"{p['nome']} · {casco['nome']} · {fmt.fmt_brl(casco['preco_cent'])} por casco.\n"
                f"Quantos cascos cobrar? Inteiro de 0 a {maximo} (0 = todas as garrafas são trocas).\n"
                "O casco é um item separado: cancelar a bebida NÃO cancela o casco e vice-versa. "
                "Confira os dois itens ao cancelar:", cascos, "0")
            if quantidade_cascos is None:
                return
            opcoes["quantidade_cascos"] = quantidade_cascos
            venda = self.ctx.caixa.obter(self.venda_id) if self.venda_id else None
            sem_cobrar = maximo - quantidade_cascos
            if venda and venda.get("cliente_id") and sem_cobrar > 0:
                cliente = self.ctx.banco.valor("SELECT nome FROM clientes WHERE id = ?", (venda["cliente_id"],), "")
                def emprestados(texto):
                    s = texto.strip()
                    if not s.isascii() or not s.isdecimal() or not 0 <= int(s) <= sem_cobrar:
                        raise ValueError(f"Informe um número inteiro de 0 a {sem_cobrar}.")
                    return int(s)
                levados = self._pedir_convertido(
                    "Cascos emprestados", f"Das {sem_cobrar} garrafa(s) sem casco cobrado, quantas {cliente} levou SEM "
                    f"trazer o casco?\nFica anotado no nome dele como empréstimo (0 = trouxe todos os cascos).",
                    emprestados, "0")
                if levados is None:
                    return
                if levados:
                    opcoes["cascos_emprestados"] = levados
        eh_ficha = ficha_sangria.eh_ficha(self.ctx.banco, p)
        if eh_ficha:
            preco_ficha = fmt.mult_cent(self.ctx.produtos.preco_vigente(p), qtd)
            if not self._autorizar("caixa_sangria", "exigir_senha_sangria", "Entregar dinheiro em ficha exige autorização:"):
                return
            if not self.dialogos.confirmar("Ficha em dinheiro",
                    f"Entregar {fmt.fmt_brl(preco_ficha)} em dinheiro e lançar na comanda? "
                    "Uma sangria automática será registrada no caixa.", padrao_sim=False):
                return
        if eh_ficha:
            opcoes["confirmar_entrega_ficha"] = True
        ok, item_id = self._executar(self._lancar, p["id"], qtd, partes, **opcoes)
        if ok:
            self._ultimo_item_id = item_id
            self._mostrar_foto(p)
        if not ok:
            self.recarregar()
            self.ent_qtd.setFocus()
            self.ent_qtd.selectAll()
            return
        if eh_ficha:
            mov = ficha_sangria.saida_do_item(self.ctx.banco, item_id)
            if mov:
                comanda = self.ctx.caixa.obter(self.venda_id)["posicao"]
                self._documento_operacao("Comprovante de ficha",
                    lambda: self.ctx.impressao.comprovante_ficha(mov["valor_cent"], comanda, self.ctx.operador.nome, item_id),
                    f"ficha_{item_id}", "sangria", abrir_gaveta=True)
        self.avisar(f"{_fmt_qtd(fmt.arred_qtd(qtd))} x {p['nome']} lançado.")
        self.ent_codigo.clear()
        self.ent_qtd.setText("1")
        self._esconder_produtos()
        self.recarregar()
        self.ent_codigo.setFocus()

    def _lancar(self, produto_id: int, qtd: float, partes: list[int] | None = None, **opcoes) -> int:
        """Abre o balcão se preciso e lança o item na MESMA transação: se o item for recusado, nenhuma venda vazia fica."""
        caixa = self.ctx.caixa
        anterior = self.venda_id
        try:
            with self.ctx.banco.transacao():
                if self.venda_id is None:
                    self.venda_id = caixa.abrir_balcao()
                item_id = caixa.adicionar_item(self.venda_id, produto_id, qtd, partes=partes or None, **opcoes)
        except BaseException:
            self.venda_id = anterior
            raise
        if not self._cozinha_espera_pagar():
            self._enviar_remoto([item_id])
        return item_id

    def _cozinha_espera_pagar(self) -> bool:
        """Balcão que cobra antes de preparar (`cozinha_ao_pagar`): o pedido só vai para a cozinha quando a venda fecha,
        num papel só com tudo o que é dela. Mesa e comanda continuam saindo ao lançar, porque pagam no fim."""
        if not self.ctx.banco.cfg_bool("cozinha_ao_pagar", False) or self.venda_id is None:
            return False
        return self.ctx.banco.valor("SELECT modalidade FROM vendas WHERE id = ?", (self.venda_id,)) == "balcao"

    def _enviar_remoto(self, item_ids: list[int] | None, venda_id: int | None = None) -> None:
        """Manda os itens para a cozinha/bar (`item_ids` None = todos os da venda). Falha da impressora remota não
        bloqueia a venda."""
        try:
            if item_ids is None:             # a venda inteira: um papel por impressora, com tudo o que é dela
                for setor, nome, texto in self.ctx.impressao.pedidos_remotos_da_venda(venda_id or self.venda_id):
                    self.ctx.impressao.enviar_remoto(texto, nome, setor=setor)
                return
            for sub, texto in self.ctx.impressao.pedido_remoto(venda_id or self.venda_id, item_ids).items():
                setor = self.ctx.impressao.setor_do_subgrupo(sub)
                self.ctx.impressao.enviar_remoto(texto, f"pedido_{sub}", setor=setor)
        except ErroImpressao as e:
            self.avisar(f"Impressora da cozinha/bar indisponível: {e}", VERMELHO)

    def _item_selecionado(self) -> tuple[int, str] | None:
        linha = self.tabela.currentRow()
        if linha < 0 or self.tabela.item(linha, 0) is None:
            return None
        chave = self.tabela.item(linha, 0).data(Qt.UserRole)
        if isinstance(chave, str):                    # linha de comissão marcada, não item da venda
            return None
        return int(chave), self.tabela.item(linha, 1).text()

    def _comissao_selecionada(self) -> int | None:
        """O id da comissão marcada escolhida na lista, ou None se a linha é item (ou nada está escolhido)."""
        linha = self.tabela.currentRow()
        item = self.tabela.item(linha, 0) if linha >= 0 else None
        chave = item.data(Qt.UserRole) if item is not None else None
        return int(chave[1:]) if isinstance(chave, str) and chave.startswith("c") else None

    def _consumo_selecionado(self) -> int | None:
        linha = self.tabela.currentRow()
        item = self.tabela.item(linha, 0) if linha >= 0 else None
        chave = item.data(Qt.UserRole) if item is not None else None
        return int(chave[1:]) if isinstance(chave, str) and chave.startswith("d") else None

    def cancelar_item(self) -> None:
        if not self._pronto() or self._ocupado:
            return
        did = self._consumo_selecionado()
        if did is not None:                           # linha do drink da garota: cancela o lançamento
            self._cancelar_consumo(did)
            return
        lid = self._comissao_selecionada()
        if lid is not None:                           # linha de comissão: cancela o lançamento, não um item
            if self._comissao_na_linha():
                self._cancelar_comissao(lid)
            else:
                self.dialogos.aviso("Cancela item", "Para pagar ou cancelar a comissão, use o botão Comissões.")
            return
        sel = self._item_selecionado()
        if sel is None:
            self.dialogos.aviso("Cancela item", "Selecione na lista o item a cancelar.")
            return
        item_id, nome = sel
        if not self._em_cancelamento() and not self._autorizar(
                "caixa_cancelamento", "exigir_senha_cancelamento", "Cancelar item exige autorização:"):
            return
        if not self.dialogos.confirmar("Cancela item", f"Cancelar o item '{nome}'?", padrao_sim=False):
            return
        ok, info = self._executar(self.ctx.caixa.info_cancelamento, item_id)
        if not ok:
            self.recarregar()
            return
        qtd = self._pedir_qtd_cancelar(nome, info)
        if qtd is None:
            return
        parcial = qtd < info["quantidade"]
        if parcial:
            motivo = self._pedir_motivo_obrigatorio("Cancela item", f"Motivo do cancelamento parcial de '{nome}' (obrigatório):")
        else:
            motivo = self._pedir_motivo("Cancela item", f"Motivo do cancelamento de '{nome}':", "")
        if motivo is None:
            return
        ficha = ficha_sangria.saida_do_item(self.ctx.banco, item_id)
        if ficha and parcial:
            self.dialogos.aviso("Ficha em dinheiro", "Cancele a ficha inteira; não é possível estornar apenas parte.")
            return
        if ficha and not self.dialogos.confirmar("Devolução de dinheiro",
                f"Você recebeu de volta {fmt.fmt_brl(ficha['valor_cent'])} em DINHEIRO na gaveta? "
                "O sistema registrará uma entrada para reverter a sangria.", padrao_sim=False):
            return
        ok, _ = self._executar(self.ctx.caixa.cancelar_item, item_id, motivo, qtd if parcial else None,
                              bool(ficha))
        if ok and ficha:
            self._documento_operacao("Estorno de ficha",
                lambda: self.ctx.impressao.comprovante_movimento("entrada", ficha["valor_cent"],
                            f"ESTORNO FICHA ITEM {item_id}", self.ctx.operador.nome),
                f"estorno_ficha_{item_id}", "sangria")
        self.recarregar()
        if ok:
            self.avisar(f"Cancelado {_fmt_qtd(qtd)} de '{nome}'." if parcial else "Item cancelado.", AMBAR)

    def alterar_quantidade(self) -> None:
        """Muda a quantidade do item selecionado. Diminuir exige a mesma autorização e motivo do cancelamento."""
        if not self._pronto() or self._ocupado:
            return
        if self._comissao_selecionada() is not None:
            self.dialogos.aviso("Alterar quantidade", "Comissão não tem quantidade: use o botão Comissões.")
            return
        sel = self._item_selecionado()
        if sel is None:
            self.dialogos.aviso("Alterar quantidade", "Selecione na lista o item cuja quantidade vai mudar.")
            return
        item_id, nome = sel
        ok, info = self._executar(self.ctx.caixa.info_cancelamento, item_id)
        if not ok:
            self.recarregar()
            return
        atual = info["quantidade"]

        def converter(texto: str) -> float:
            q = fmt.validar_qtd(fmt.para_qtd(texto))
            if q <= 0:
                raise ValueError("Informe uma quantidade maior que zero (para tirar tudo, use Cancelar item).")
            if not info["aceita_decimal"] and q != int(q):
                raise ValueError("Este produto não aceita quantidade fracionada.")
            return q
        nova = self._pedir_convertido("Alterar quantidade", f"Nova quantidade de '{nome}' (hoje: {_fmt_qtd(atual)}):",
                                      converter, _fmt_qtd(atual))
        if nova is None or nova == atual:
            return
        motivo = ""
        if nova < atual:
            if not self._em_cancelamento() and not self._autorizar(
                    "caixa_cancelamento", "exigir_senha_cancelamento", "Diminuir a quantidade exige autorização:"):
                return
            motivo = self._pedir_motivo_obrigatorio(
                "Alterar quantidade", f"Motivo para tirar {_fmt_qtd(fmt.arred_qtd(atual - nova))} de '{nome}' (obrigatório):")
            if motivo is None:
                return
        ok, _ = self._executar(self.ctx.caixa.alterar_quantidade, item_id, nova, motivo)
        if ok:
            self._ultimo_item_id = item_id
        self.recarregar()
        if ok:
            self.avisar(f"'{nome}': quantidade {_fmt_qtd(atual)} → {_fmt_qtd(nova)}.", AMBAR if nova < atual else VERDE)

    def _numero_e_da_garota(self, texto: str) -> bool:
        """113 no código, na conta do cliente: a partir de `quartos_garota_minimo` (padrão 100), o número de uma garota
        cadastrada é o show/quarto dela, mesmo se algum produto tiver o mesmo código. Abaixo disso é sempre produto."""
        numero = int(texto)
        if numero < self.ctx.banco.cfg_int("quartos_garota_minimo", 100):
            return False
        garota = self.ctx.quartos.garota_cadastrada(numero)
        if garota is None:
            return False
        v = self.venda()
        if v is not None and v["modalidade"] == "mesa" and int(v.get("posicao") or 0) == garota["numero"]:
            return False                              # dentro da comanda dela: o número não é o quarto
        return True

    def lancar_quarto(self, garota: int, quarto: int | None = None) -> bool:
        """113 (ou 113Q3) na conta do cliente: marca a garota, sem valor. Os shows da conta (produto do show, ex.: 33)
        ficam dela: ao pagar, o tempo vai para o quarto e os shows para a comanda dela."""
        quartos = self.ctx.quartos
        cadastro = quartos.garota_cadastrada(garota)
        if cadastro is None:
            self.avisar(f"Garota {garota} não cadastrada. Cadastre em Comissões.", VERMELHO)
            return False
        anterior = self.venda_id

        def marcar():
            with self.ctx.banco.transacao():
                if self.venda_id is None:
                    self.venda_id = self.ctx.caixa.abrir_balcao()
                return self.ctx.caixa.marcar_garota(self.venda_id, garota, quarto)
        ok, _ = self._executar(marcar)
        if not ok:
            self.venda_id = anterior
            self.recarregar()
            return False
        show = quartos.produto_quarto()
        blocos = self.ctx.banco.valor(
            "SELECT COALESCE(SUM(quantidade), 0) FROM itens_venda WHERE venda_id = ? AND produto_id = ? AND cancelado = 0 "
            "AND garota_quarto = ?", (self.venda_id, show["id"], garota), 0)
        from src.controllers.quartos_controller import fmt_duracao
        texto = f"Garota {garota} {cadastro['nome']} na conta" + (f" · quarto {quarto}" if quarto else "")
        if blocos:
            texto += f": {fmt_duracao(int(blocos) * quartos.config()['minutos_bloco'])} de show. O tempo começa ao pagar."
        else:
            texto += f". Lance o show ({show['nome']})."
        self.avisar(texto)
        self.ent_codigo.clear()
        self.ent_qtd.setText("1")
        self.recarregar()
        self.ent_codigo.setFocus()
        return True

    def _avisar_quartos(self, venda_id: int) -> None:
        """Depois de pagar: qual quarto entregar, quanto tempo somou ou quem ficou esperando quarto livre."""
        from src.controllers.quartos_controller import fmt_duracao
        linhas = []
        for r in self.ctx.quartos.resultados_da_venda(venda_id) if self.ctx.quartos.ligado() else []:
            quem = f"{r['nome'] or 'garota'} ({r['garota']})"
            if r["situacao"] == "iniciado":
                linhas.append(f"QUARTO {r['quarto']}  →  {quem}  ·  {r['duracao']}.  Entregue a chave do {r['quarto']}.")
            elif r["situacao"] == "somado":
                linhas.append(f"+{r['duracao']} no QUARTO {r['quarto']}  ({quem}).")
            elif r["situacao"] == "aguardando":
                linhas.append(f"Sem quarto livre: {quem} aguardando ({r['duracao']} pago). "
                              "Ao liberar um quarto, o caixa oferece começar ali.")
        if linhas:
            self.dialogos.aviso("Quartos", "\n".join(linhas))

    def _pedir_qtd_cancelar(self, nome: str, info: dict) -> float | None:
        """Quanto cancelar: só pergunta com mais de uma unidade ou produto fracionado; sugere a parte ainda não paga."""
        if not info["pergunta_qtd"]:
            return info["quantidade"]
        def converter(texto: str) -> float:
            q = fmt.validar_qtd(fmt.para_qtd(texto))
            if q <= 0 or q > info["quantidade"]:
                raise ValueError(f"Informe de 0 a {_fmt_qtd(info['quantidade'])}.")
            if not info["aceita_decimal"] and q != int(q):
                raise ValueError("Este produto não aceita quantidade fracionada.")
            return q
        pago = f"\nJá pago por item: {_fmt_qtd(info['qtd_paga'])}." if info["qtd_paga"] else ""
        return self._pedir_convertido("Cancela item", f"Quantidade a cancelar de '{nome}' (lançado "
                                      f"{_fmt_qtd(info['quantidade'])}):{pago}", converter,
                                      _fmt_qtd(info["qtd_livre"] if info["qtd_paga"] else info["quantidade"]))

    def _pedir_motivo_obrigatorio(self, titulo: str, rotulo: str) -> str | None:
        while True:
            texto = self.dialogos.pedir_motivo(titulo, rotulo)
            if texto is None:
                return None
            if texto.strip():
                return texto.strip()
            self.dialogos.aviso(titulo, "Informe o motivo.")

    def cancelar_venda(self) -> None:
        if not self._pronto() or self._ocupado:
            return
        v = self.venda()
        if v is None:
            self.dialogos.aviso("Cancela venda", "Não há venda em andamento.")
            return
        if not self._cartao_em_dia(v):
            return
        if not self._autorizar("caixa_cancelamento", "exigir_senha_cancelamento", "Cancelar a venda exige autorização:"):
            return
        if not self.dialogos.confirmar("Cancela venda", "Cancelar a venda inteira?\nTodos os itens lançados serão eliminados.",
                                       padrao_sim=False):
            return
        motivo = self._pedir_motivo("Cancela venda", "Motivo do cancelamento da venda:", "cancelada no caixa")
        if motivo is None:
            return
        fichas = ficha_sangria.fichas_ativas_na_venda(self.ctx.banco, v["id"])
        if fichas:
            total_devolver = sum(f["valor_cent"] for f in fichas)
            if not self.dialogos.confirmar("Devolução de fichas",
                    f"Você recebeu {fmt.fmt_brl(total_devolver)} em DINHEIRO de volta na gaveta? "
                    "A operação registrará entradas para estornar todas as fichas desta comanda.", padrao_sim=False):
                return
        cartoes = [c for p in self.ctx.caixa.pagamentos(v["id"]) if (c := self.point.do_pagamento(p["id"]))]
        ok, _ = self._executar(self.ctx.caixa.cancelar_venda, v["id"], motivo, bool(fichas))
        if ok:
            self.venda_id = None
            self.avisar("Venda cancelada.", AMBAR)
            self._oferecer_devolucao(cartoes)
        self.recarregar()
    # ========================================================= mesas e comandas
    def _descartar_se_vazia(self) -> None:
        """Ao sair de uma mesa ou comanda recém-aberta e sem nada, ela é eliminada para não deixar mesa fantasma."""
        v = self.venda()
        if v and v["modalidade"] == "mesa" and not self.ctx.caixa.itens(v["id"], cancelados=True) \
                and not self.ctx.caixa.pagamentos(v["id"]):
            self.ctx.caixa.cancelar_venda(v["id"], "mesa vazia descartada")
            self.venda_id = None

    def _tile_escolhido(self, chave: str) -> None:
        self.ent_pos.setText(chave)
        self.chamar_posicao()

    def _transferir_do_painel(self, chave: str) -> None:
        """T no painel: pede as origens e transfere várias posições para o cartão escolhido."""
        self.transferir_varias(chave)

    def _digitar_posicao(self, caractere: str) -> None:
        """Com o foco nos cartões, digitar um número ou C já começa a marcar a posição."""
        self.ent_pos.setFocus()
        self.ent_pos.setText(caractere.upper())
        self.ent_pos.setCursorPosition(len(self.ent_pos.text()))

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Resize and obj is getattr(self, "tabela", None):
            self._acomodar_itens(ev.size().width())           # o tamanho novo: a tabela ainda não se reorganizou
        if ev.type() == QEvent.Resize and obj is getattr(self, "lbl_dica_nav", None):
            self._acomodar_dicas(ev.size().width())
        if ev.type() == QEvent.KeyPress:
            tecla = ev.key()
            # Pagamento só no teclado vale com ou sem mesas (adega e restaurante no balcão também):
            # forma -> Enter -> valor -> Enter -> Enter fecha.
            if obj is getattr(self, "cmb_forma", None) and self._tecla_forma(ev):
                return True
            if obj is getattr(self, "ent_valor", None) and self._tecla_valor(ev):
                return True
            if obj is getattr(self, "btn_fechar_venda", None) and tecla in (Qt.Key_Return, Qt.Key_Enter):
                self.fechar_venda()                                          # no botão de fechar, Enter fecha
                return True
            if obj is getattr(self, "lista_produtos", None) and self._tecla_na_lista(ev):
                return True
            if obj is getattr(self, "ent_qtd", None) and self._tecla_na_quantidade(ev):
                return True
        if ev.type() == QEvent.KeyPress and self.com_mesas:
            tecla = ev.key()
            if obj is getattr(self, "ent_pos", None) and tecla == Qt.Key_Down:
                self.cartoes.focar(self._chave_atual())
                return True
            if obj is getattr(self, "ent_codigo", None) and tecla in (Qt.Key_Left, Qt.Key_Right) \
                    and not self.ent_codigo.text() and not self.modo_comissao and not ev.modifiers():
                self.navegar_comanda(-1 if tecla == Qt.Key_Left else 1)      # sem nada digitado, as setas trocam de comanda
                return True
        return super().eventFilter(obj, ev)

    def navegar_comanda(self, passo: int) -> None:
        """Seta para a esquerda/direita (ou ◀ ▶, PgUp/PgDn): vai para a comanda, mesa ou garota anterior ou seguinte da lista dos
        cartões, que respeita a aba e a busca escolhidas. É o jeito de passar pelas contas sem voltar ao campo da posição."""
        if not self.com_mesas or not self._pode_operar():
            return
        self.carregar_mesas()
        atual = self._chave_atual()
        destino = self.cartoes.vizinha(atual, passo)
        if destino is None:
            self.avisar("Não há comandas neste filtro.")
        elif destino == atual:
            self.avisar("Esta é a última comanda da lista." if passo > 0 else "Esta é a primeira comanda da lista.")
        else:
            self._tile_escolhido(destino)
            if self.venda_id is not None or destino == "0":
                self.ent_codigo.setFocus()

    # Abaixo disto o nome do produto some da lista de itens (monitor de 1024 pontos): código e unidade saem da frente.
    LARGURA_MINIMA_PRODUTO = 150
    # Janela mais baixa que isto (notebook com a tela ampliada pelo Windows): a linha dos quartos fica com uma fileira.
    ALTURA_BAIXA = 640
    LARGURA_PAGAMENTO = 360
    RESPIRO_DICAS = 8

    def _largura_do_cartao_de_pagamento(self) -> None:
        """O cartão do pagamento tem largura fixa, medida para a letra do programa. Com letra mais larga (outra
        fonte, tema do Windows) os três botões "Remover pagamento / Dividir conta / Pagar itens" pedem mais: o
        cartão alarga o que eles pedem, em vez de cortar o texto."""
        cartao = getattr(self, "cartao_pagamento", None)
        if cartao is None or cartao.layout() is None:
            return
        largura = max(self.LARGURA_PAGAMENTO, cartao.layout().minimumSize().width())
        if cartao.width() != largura or cartao.minimumWidth() != largura:
            cartao.setFixedWidth(largura)

    def _largura_do_painel_de_mesas(self) -> None:
        """O quadro das mesas tem a largura dos cartões e nada mais. Sem isto, na tela estreita ele ficava com a
        largura do texto de ajuda numa linha só e quem perdia espaço era a lista de itens."""
        margens = self.painel_mesas.layout().contentsMargins()
        largura = self.cartoes.maximumWidth() + margens.left() + margens.right() + 2
        if self.painel_mesas.maximumWidth() != largura:
            self.painel_mesas.setFixedWidth(largura)

    def _acomodar_itens(self, largura: int | None = None) -> None:
        """Esconde o código e a unidade da lista de itens enquanto a largura não der para o nome do produto.
        `largura` é a da tabela (a que ela vai ter, quando chamado no meio de um redimensionamento)."""
        cabecalho = self.tabela.horizontalHeader()
        largura = self.tabela.width() if largura is None else largura
        barra = self.tabela.verticalScrollBar()
        util = largura - 2 * self.tabela.frameWidth() - (barra.width() if barra.isVisible() else 0)
        sempre = sum(cabecalho.sectionSize(coluna) for coluna in (3, 5)) \
            + max(cabecalho.sectionSizeHint(4), self.tabela.sizeHintForColumn(4))
        opcionais = sum(max(cabecalho.sectionSizeHint(coluna), self.tabela.sizeHintForColumn(coluna)) for coluna in (0, 2))
        apertado = util - sempre - opcionais < self.LARGURA_MINIMA_PRODUTO
        for coluna in (0, 2):
            if self.tabela.isColumnHidden(coluna) != apertado:
                self.tabela.setColumnHidden(coluna, apertado)

    def _acomodar_dicas(self, largura: int) -> None:
        """A fileira dos atalhos (Enter paga, F12 fecha...) mostra só os pares que cabem inteiros, do primeiro em
        diante. `largura` é a da própria fileira (a que ela vai ter, quando chamado no meio de um redimensionamento)."""
        linha = self.lbl_dica_nav.layout()
        margens = linha.contentsMargins()
        disponivel = largura - margens.left() - margens.right()
        usado = -max(linha.spacing(), 0)
        for par in self._pares_dicas:
            usado += max(linha.spacing(), 0) + par.sizeHint().width()
            cabe = usado - self.RESPIRO_DICAS <= disponivel          # o respiro do último par pode sobrar fora
            if par.isHidden() == cabe:
                par.setVisible(cabe)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        if getattr(self, "marca_dagua", None) is not None:
            self.marca_dagua.acompanhar()
        if getattr(self, "cartoes", None) is not None:
            self.cartoes.definir_colunas(3 if self.width() >= 1560 else 2 if self.width() >= 1300 else 1)
            self._largura_do_painel_de_mesas()
        if getattr(self, "painel_quartos", None) is not None:
            self.painel_quartos.definir_linhas(1 if self.height() < self.ALTURA_BAIXA else 2)
        self._largura_do_cartao_de_pagamento()
        if getattr(self, "mais_vendidos", None) is not None:       # tela estreita: a lista de itens vem primeiro
            self.mais_vendidos.setVisible(self.width() >= (1420 if self.com_mesas else 1140))

    def atualizar_bandeira2(self) -> None:
        """Mostra o aviso BANDEIRA 2 no cabeçalho enquanto ela estiver ligada (pelo dono, no painel, ou no caixa)."""
        try:
            with rede.consulta_de_tela():
                bandeira = self.ctx.produtos.bandeira2()
                descricao = self.ctx.produtos.descrever_bandeira2(bandeira) if bandeira is not None else ""
        except Exception:  # noqa: BLE001 - banco fechado no fim do expediente não derruba a janela
            return
        ligada = bandeira is not None
        if ligada:
            texto = f"BANDEIRA 2  {descricao}".strip()
            if self.lbl_bandeira2.text() != texto:
                self.lbl_bandeira2.setText(texto)
        if self.lbl_bandeira2.isHidden() == ligada:
            self.lbl_bandeira2.setVisible(ligada)

    def _mostrar_rede(self) -> None:
        fora = rede.principal_fora()
        if self.lbl_rede.isHidden() == fora:
            self.lbl_rede.setVisible(fora)
            if not fora:
                self.avisar("A ligação com o caixa principal voltou.")

    def atualizar_aviso_fechamento(self) -> None:
        """Fechamento por horário: do horário combinado até a troca do turno, o cabeçalho mostra o aviso (âmbar na
        tolerância, vermelho com a venda travada)."""
        try:
            with rede.consulta_de_tela():
                situacao = self.ctx.turnos.fechamento_do_horario() if self.ctx.operador is not None else None
        except Exception:  # noqa: BLE001 - banco fechado no fim do expediente não derruba a janela
            return
        if situacao:
            travado = situacao["travado"]
            if situacao.get("automatico"):
                texto = f"CONTAR A GAVETA · {situacao['horario']}"
            else:
                texto = "TRAVADO · TROCAR O TURNO" if travado else f"TROCAR O TURNO · {situacao['horario']}"
            if self.lbl_fechamento.text() != texto:
                self.lbl_fechamento.setText(texto)
                self.lbl_fechamento.setToolTip(situacao["mensagem"])
            cor = VERMELHO if travado else AMBAR
            if self.lbl_fechamento.property("sinal") != cor:
                self.lbl_fechamento.setProperty("sinal", cor)
                self.lbl_fechamento.style().unpolish(self.lbl_fechamento)
                self.lbl_fechamento.style().polish(self.lbl_fechamento)
        if self.lbl_fechamento.isHidden() == bool(situacao):
            self.lbl_fechamento.setVisible(bool(situacao))

    def _fechamento_trava_a_venda(self) -> bool:
        """Fechamento por horário: passada a tolerância, o caixa não começa venda nova (a regra é do CaixaController).
        Em vez de só recusar o produto, explica e já oferece a troca de turno."""
        situacao = self.ctx.turnos.fechamento_do_horario()
        if not situacao or not situacao["travado"]:
            return False
        v = self.venda()
        if v and v["modalidade"] != "mesa" and self.ctx.caixa.itens(v["id"]):
            return False                                  # a venda que já está no caixa termina normalmente
        self.atualizar_aviso_fechamento()
        if situacao.get("automatico"):
            self._oferecer_fechamento_automatico()
            self.ent_codigo.setFocus()
            self.ent_codigo.selectAll()
            return True
        if self.dialogos.confirmar("Fechamento do caixa", f"{situacao['mensagem']}\n\nTrocar o turno agora?"):
            self.ir_para_fechamento()
        else:
            self.ent_codigo.setFocus()
            self.ent_codigo.selectAll()
        return True

    def ir_para_balcao(self) -> None:
        self.ent_pos.setText("0")
        self.chamar_posicao()

    def foco_posicao(self) -> None:
        """F4 (ou Esc, sem nada pendente): volta ao 'marcar comanda'. Os cartões ficam à vista e o campo da posição, pronto."""
        self._limpar_entrada()
        if not self.com_mesas:
            self.ent_codigo.setFocus()
            return
        self.carregar_mesas()
        self.ent_pos.setFocus()
        self.ent_pos.selectAll()

    def esc_caixa(self) -> None:
        """Esc, do mais perto para o mais longe: desfaz a comissão ou o item que está sendo digitado; no pagamento volta um
        passo (valor -> forma -> itens); sem nada pendente, volta ao 'marcar comanda'; já no campo da posição, volta ao
        balcão (a mesa aberta continua gravada)."""
        if self._cancelamento_autorizado is not None or self.modo_comissao:
            self.cancelar_modo_comissao()
            return
        foco = self.focusWidget()
        if foco is self.ent_valor:
            self.cmb_forma.setFocus()
        elif foco in (self.cmb_forma, self.btn_fechar_venda):
            self.ent_codigo.setFocus()
            self.avisar("")
        elif not self.com_mesas:
            self.cancelar_modo_comissao()
        elif foco is self.ent_pos:
            self._esc_posicao()
        elif foco is not None and self.painel_mesas.isAncestorOf(foco):      # nos cartões ou na busca: volta ao campo da posição
            self.foco_posicao()
        elif self.ent_codigo.text().strip() or self.ent_qtd.text().strip() not in ("", "1"):
            self._limpar_entrada()                                            # primeiro Esc limpa o que estava digitado
            self.ent_codigo.setFocus()
        else:
            self.foco_posicao()

    def _esc_posicao(self) -> None:
        """Segundo Esc, já no campo da posição: volta ao balcão, como no manual. Mesas e comandas abertas ficam gravadas."""
        v = self.venda()
        if v and v["modalidade"] == "mesa":
            nome = nome_posicao(v["comanda"], v["posicao"]).lower()
            tinha_itens = bool(self.ctx.caixa.itens(v["id"]))
            self.ent_pos.setText("0")
            self.chamar_posicao()
            if tinha_itens and self.venda_id != v["id"]:
                self.avisar(f"Balcão. A {nome} continua aberta: tecle Esc e escolha-a para voltar.")
        else:
            self.ent_codigo.setFocus()

    def chamar_posicao(self) -> None:
        if not self.com_mesas:
            self._limpar_entrada()
            self.ent_pos.clear()
            self.ent_codigo.setFocus()
            return
        if not self._pronto() or self._ocupado:
            return
        if self.modo_comissao:                        # trocou de posição no meio da comissão: ela é descartada
            self._limpar_entrada()
        texto = self.ent_pos.text().strip() or "0"
        from src.ui_qt.quartos import ler_atalho_quarto
        quarto = ler_atalho_quarto(texto)
        if quarto is not None and not self.painel_quartos.isHidden():   # Q3: tempo do quarto 3, sem mexer na venda
            self.ent_pos.clear()
            self.painel_quartos.acionar(quarto)
            self.ent_codigo.setFocus()
            return
        try:
            comanda, n = self.ctx.caixa.ler_posicao(texto)
        except ValueError as e:
            self.dialogos.aviso("Mesa ou comanda", str(e))
            return
        atual = self.venda()
        self.ent_pos.clear()
        if atual and atual["modalidade"] == "mesa" and atual["posicao"] == n and bool(atual["comanda"]) == comanda:
            self.ent_codigo.setFocus()
            return
        if atual and n == 0 and atual["modalidade"] == "balcao":
            self.ent_codigo.setFocus()
            return
        if atual and atual["modalidade"] != "mesa" and (
                self.ctx.caixa.itens(atual["id"]) or self.ctx.caixa.pagamentos(atual["id"])):
            self.dialogos.aviso("Mesa ou comanda", "Conclua, pague ou cancele a venda em andamento antes de chamar uma "
                                                   "mesa ou comanda.")
            return
        self._cancelamento_autorizado = None
        ok, _ = self._executar(self._descartar_se_vazia)
        if not ok:
            return
        if n == 0:
            balcao = self.ctx.caixa.balcao_aberto()
            self.venda_id = balcao["id"] if balcao else None
            self.recarregar()
            self.ent_codigo.setFocus()
            return
        pessoas = 0
        existente = self.ctx.banco.valor(
            "SELECT id FROM vendas WHERE modalidade='mesa' AND comanda=? AND posicao=? AND status IN ('aberta','conta_enviada')",
            (int(comanda), n))
        if not existente and not comanda and self.ctx.banco.cfg_bool("pergunta_pessoas"):
            pessoas = self._pedir_pessoas(f"Mesa {n}")
            if pessoas is None:
                self.recarregar()
                return
        ok, res = self._executar(self.ctx.caixa.abrir_mesa, n, pessoas, comanda)
        if ok:
            self.venda_id = res[0]
            self.avisar(f"{nome_posicao(comanda, n)} {'aberta' if res[1] else 'chamada'}.")
        self.recarregar()
        self.ent_codigo.setFocus()

    def _pedir_pessoas(self, titulo: str) -> int | None:
        while True:
            texto = self.dialogos.pedir_texto(titulo, "Número de pessoas na mesa (1 a 999):", padrao="1")
            if texto is None:
                return None
            if texto.strip().isdigit() and 1 <= int(texto) <= 999:
                return int(texto)
            self.dialogos.aviso(titulo, "Digite um número de 1 a 999.")

    # ========================================================= pagamento
    def _receber(self, venda_id: int, forma_id: int, cent: int, cobranca_cartao: int | None = None) -> tuple[int, dict]:
        """Grava o pagamento e confere a conta; se a forma não pode ficar com a sobra (troco), desfaz tudo. O cartão que passou na
        maquininha é ligado à cobrança dele na mesma gravação: ou entram os dois, ou nenhum."""
        caixa = self.ctx.caixa
        pago_antes = sum(p["valor_cent"] for p in caixa.pagamentos(venda_id))
        with self.ctx.banco.transacao():
            pid = caixa.adicionar_pagamento(venda_id, forma_id, cent)
            if cobranca_cartao is not None:
                self.point.vincular(cobranca_cartao, pid)
            total = caixa.obter(venda_id)["total_cent"]       # já com a taxa do crédito, se esta forma a cobra
            try:
                return pid, caixa.liquidar(venda_id, total)
            except ErroNegocio:
                nome = self.cmb_forma.currentText() or "Esta forma"
                raise ErroNegocio(f"{nome} não dá troco: o valor não pode passar do que falta "
                                  f"({fmt.fmt_brl(max(total - pago_antes, 0))}).") from None

    @property
    def pix(self):
        from src.controllers.pix_controller import PixController
        return PixController(self.ctx.banco, self.ctx.operador_id)

    @property
    def point(self):
        from src.controllers.point_controller import PointController
        return PointController(self.ctx.banco, self.ctx.operador_id)

    def _cobrar_cartao(self, venda_id: int, forma_id: int, cent: int, pode_levar: bool = True, cobranca: dict | None = None):
        """Maquininha ligada ao caixa: pergunta o caminho e acompanha. Devolve a janela já fechada (`resultado` e `cobranca`)."""
        from src.ui_qt.cobranca_cartao import JanelaCobrancaCartao
        nome = self.ctx.banco.valor("SELECT tipo FROM tipos_pagamento WHERE id = ?", (forma_id,), "Cartão")
        janela = JanelaCobrancaCartao(self.point, venda_id, forma_id, cent, nome, self, pode_levar, cobranca)
        self.vigia_maquininha.pausada = True               # a cobrança aberta na tela é da tela
        try:
            janela.exec()
        finally:
            self.vigia_maquininha.pausada = False
            janela.deleteLater()                           # uma por cartão: não junta janela fechada até o fim do turno
        self.vigia_maquininha.olhar()
        self._mostrar_maquininha()
        return janela

    def _cartao_em_dia(self, v: dict) -> bool:
        """Antes de receber de outro jeito ou cancelar: esta conta já tem cartão na maquininha? Resolve esse primeiro, para o cliente
        não pagar duas vezes. True = pode seguir."""
        pendente = self.point.da_venda(v["id"])
        if pendente is None:
            return True
        ok, janela = self._executar(self._cobrar_cartao, v["id"], int(pendente["tipo_pagamento_id"]), pendente["valor_cent"], True,
                                    pendente)
        if ok and janela.resultado == "voltar":            # cancelou na maquininha: segue o que o operador ia fazer
            return True
        if ok and janela.resultado == "aprovado":
            ok, _ = self._executar(self.point.lancar, pendente["id"])
        elif ok and janela.resultado == "lancar":
            ok, _ = self._executar(self._receber, v["id"], int(pendente["tipo_pagamento_id"]), pendente["valor_cent"])
        self.recarregar()
        self._mostrar_maquininha()
        if ok and janela.resultado != "depois":
            self.avisar(f"Cartão de {fmt.fmt_brl(pendente['valor_cent'])} lançado. Confira quanto falta.")
        return False

    def _oferecer_devolucao(self, cartoes: list[dict]) -> None:
        """O pagamento saiu da venda, mas o cliente já foi cobrado: devolve agora ou deixa para Operações > Maquininha."""
        if not cartoes:
            return
        from src.ui_qt.trabalho import esperar
        valor = fmt.fmt_brl(sum(c["valor_cent"] for c in cartoes))
        depois = f"O cartão de {valor} continua cobrado do cliente. Resolva em Operações > Maquininha."
        if not self.dialogos.confirmar("Devolver ao cliente", f"{valor} já foram cobrados no cartão do cliente. Devolver agora? Não dá "
                                                              "para desfazer.", padrao_sim=False) or not self._pode_devolver(
                                                                  f"Devolver {valor} no cartão do cliente."):
            self.avisar(depois, AMBAR)
            self._mostrar_maquininha()
            return
        for c in cartoes:
            point = self.point
            c = point.obter(c["id"])
            motivo = point.pode_devolver(c)
            if not motivo:
                try:
                    point.provedor(c["conta"])
                    resposta = esperar(lambda p=point, c=c: p.devolver(c), 45)
                    situacao = point.aplicar(c["id"], resposta)
                    motivo = "" if situacao == "devolvido" else resposta.mensagem or "O Mercado Pago ainda não confirmou."
                except (ErroNegocio, TimeoutError) as erro:
                    motivo = str(erro)
            if motivo:
                self.dialogos.erro("Devolver ao cliente", f"{motivo}\n{depois}")
                break
        else:
            self.avisar(f"{valor} devolvidos no cartão do cliente.")
        self._mostrar_maquininha()

    def _pode_devolver(self, motivo: str) -> bool:
        return self.ctx.acesso.pode(self.ctx.operador, "caixa_cancelamento") or self._pedir_supervisor("caixa_cancelamento", motivo)

    def abrir_maquininha(self) -> None:
        if not self._pode_operar():
            return
        from src.ui_qt.cobranca_cartao import JanelaCobrancas
        turno = self._turno()
        ok, janela = self._executar(
            JanelaCobrancas, self.point, turno["id"] if turno else None, self._pode_devolver,
            lambda titulo, pergunta: self.dialogos.confirmar(titulo, pergunta, padrao_sim=False), self)
        if not ok:
            return
        janela.exec()
        janela.deleteLater()
        self._mostrar_maquininha()
        self.recarregar()

    def _mostrar_maquininha(self) -> None:
        """O botão que lembra: cobrança esperando o cliente ou cartão aprovado que ainda não entrou em venda."""
        try:
            point = self.point
            ligada, soltas = point.ligada(), point.sem_venda()
            esperando = point.esperando_cliente() if ligada else []
        except Exception:  # noqa: BLE001 - é só um lembrete
            return
        self.acoes["maquininha"].setVisible(ligada or bool(soltas))
        if soltas:
            self.btn_maquininha.setText(f"Maquininha: resolver ({len(soltas)})")
        elif esperando:
            self.btn_maquininha.setText(f"Maquininha: {fmt.fmt_brl(sum(c['valor_cent'] for c in esperando))} esperando")
        self.btn_maquininha.setVisible(bool(soltas or esperando))

    def _cartao_aprovado(self, cobranca_id: int) -> None:
        """A maquininha que foi até o cliente aprovou: o pagamento entra na conta dele, seja qual for a que está na tela."""
        if self._ocupado or self._fechando_venda or QApplication.activeModalWidget() is not None:
            QTimer.singleShot(1500, lambda: _vivo(self) and self._cartao_aprovado(cobranca_id))
            return
        try:
            point = self.point
            c = point.obter(cobranca_id)
            if c["pagamento_id"]:
                return
            point.lancar(cobranca_id)
            falta = point.falta(c["venda_id"])
            recado, cor = (f"Cartão aprovado: {fmt.fmt_brl(c['valor_cent'])} em {point.onde(c)}. "
                           + (f"Falta {fmt.fmt_brl(falta)}." if falta else "Conta paga: só falta fechar.")), VERDE
        except ErroNegocio as erro:
            recado, cor = str(erro), AMBAR
        self._mostrar_maquininha()
        self.recarregar()
        self.avisar(recado, cor)

    def _cartao_terminou(self, cobranca_id: int, situacao: str) -> None:
        try:
            c = self.point.obter(cobranca_id)
            onde = self.point.onde(c)
        except ErroNegocio:
            return
        valor = fmt.fmt_brl(c["valor_cent"])
        self.avisar({
            "aprovado": f"A maquininha aprovou {valor} ({onde}) depois que você desistiu. Resolva em Operações > Maquininha.",
            "conferir": f"A maquininha não disse se aprovou {valor} ({onde}). Olhe nela e resolva em Operações > Maquininha.",
        }.get(situacao, f"O cartão de {valor} ({onde}) não passou. {c['mensagem']}".strip()), AMBAR)
        self._mostrar_maquininha()

    def _cobrar_pix(self, venda_id: int, cent: int) -> int | None:
        """Pix integrado ligado: abre o QR Code e espera o banco. Devolve a cobrança aprovada ou None."""
        from src.ui_qt.pix import cobrar
        pix = self.pix
        try:
            return cobrar(pix, venda_id, cent, self, imprimir=pix.imprimir_qr)
        except ErroNegocio as erro:
            self.dialogos.aviso("Pix", str(erro))
            return None

    def receber(self) -> None:
        if not self._pronto() or self._ocupado or self._fechando_venda:
            return
        v = self.venda()
        if v is not None and not self.ctx.caixa.itens(v["id"]) and self._comanda_vazia_de_garota(v):
            self.fechar_venda()                       # nada a receber: comanda vazia só fecha (ou acerta os shows)
            return
        if v is None or (not self.ctx.caixa.itens(v["id"]) and v["modalidade"] != "caderneta"):
            self.dialogos.aviso("Pagamento", "Lance ao menos um item antes de receber.")
            return
        if v["modalidade"] == "caderneta" and self.ctx.caixa.itens(v["id"]):
            self.dialogos.aviso("Caderneta", "Venda em caderneta não recebe pagamento. Use Fechar venda para lançar o débito.")
            return
        forma = self.cmb_forma.currentData()
        if forma is None:
            dica = self._dica_formas()
            self.dialogos.aviso("Pagamento", "Escolha a forma de pagamento" + (f": {dica} (ou as setas)." if dica else "."))
            (self.ent_valor if self._pagamento_direto() else self.cmb_forma).setFocus()
            return
        try:
            cent = ler_valor_pagamento(self.ent_valor.text())
        except ValueError as e:
            self.dialogos.aviso("Pagamento", str(e))
            self.ent_valor.setFocus()
            self.ent_valor.selectAll()
            return
        credito = v["modalidade"] == "caderneta"
        if credito:
            ok, _ = self._executar(self.ctx.caixa.adicionar_pagamento, v["id"], int(forma), cent)
            self.recarregar()
            return
        if not self._cartao_em_dia(v):
            return
        cobranca_pix = None
        if self.pix.usar_no_recebimento(int(forma)) and not self.point.pix_tem_maquina(int(forma)):
            cobranca_pix = self._cobrar_pix(v["id"], cent)
            if cobranca_pix is None:
                self.recarregar()
                self.cmb_forma.setFocus()
                return
        cobranca_cartao = None
        if cobranca_pix is None and self.point.usar_no_recebimento(int(forma)):
            ok, janela = self._executar(self._cobrar_cartao, v["id"], int(forma), cent)
            if not ok or janela.resultado in ("voltar", "depois"):
                self.recarregar()
                if ok and janela.resultado == "depois":
                    self.avisar(f"{fmt.fmt_brl(cent)} na maquininha. O pagamento entra sozinho quando ela aprovar.", VERDE)
                    self.ent_codigo.setFocus()
                else:
                    self.cmb_forma.setFocus()
                return
            cobranca_cartao = janela.cobranca["id"] if janela.resultado == "aprovado" else None
        ok, r = self._executar(self._receber, v["id"], int(forma), cent, cobranca_cartao)
        if not ok:
            if cobranca_cartao is not None:
                self.dialogos.erro("Cartão aprovado", f"A maquininha aprovou {fmt.fmt_brl(cent)}, mas o pagamento não entrou na venda. "
                                                      "Resolva em Operações > Maquininha.")
                self._mostrar_maquininha()
            if cobranca_pix is not None:
                self.dialogos.erro("Pix pago", f"O Pix de {fmt.fmt_brl(cent)} foi confirmado pelo banco, mas não entrou na "
                                               "venda. Lance o pagamento em Pix com esse valor (o dinheiro já está na conta).")
            self.recarregar()
            return
        pid, liq = r
        if cobranca_pix is not None:
            self._executar(self.pix.vincular, cobranca_pix, pid)
        if cobranca_cartao is not None:
            self._mostrar_maquininha()
        if liq.get("troco", 0) > LIMITE_TROCO_CENT and not self.dialogos.confirmar(
                "Troco alto", f"O troco será de {fmt.fmt_brl(liq['troco'])} (recebido: {fmt.fmt_brl(cent)}).\n"
                              "O valor recebido está certo?", padrao_sim=False):
            self._executar(self.ctx.caixa.remover_pagamento, pid)
            self.recarregar()
            return
        if self._divisao and self._divisao[0] == v["id"]:
            _, partes, atual = self._divisao
            self._divisao = None if atual + 1 >= len(partes) or liq.get("falta", 0) <= 0 else (v["id"], partes, atual + 1)
        self.recarregar()
        if liq.get("falta", 0) == 0 and self._pagamento_direto():
            self.fechar_venda()                        # recebimento direto: conta paga fecha sozinha e mostra o troco
        elif liq.get("falta", 0) == 0:
            self.avisar(f"Pagamento completo. Troco {fmt.fmt_brl(liq.get('troco', 0))}. Enter fecha a venda (F12).")
            self.btn_fechar_venda.setFocus()
        elif self._pagamento_direto():
            self.avisar(f"Falta {fmt.fmt_brl(liq['falta'])}. Enter recebe em {self.cmb_forma.currentText()}; a letra troca "
                        "a forma.", AMBAR)
            self.ent_valor.setFocus()
            self.ent_valor.selectAll()
        else:
            self.cmb_forma.setFocus()                  # ainda falta: próxima forma, como na janela de pagamento clássica

    def remover_pagamento(self) -> None:
        if not self._pronto() or self._ocupado or self._fechando_venda:
            return
        item = self.lista_pagamentos.currentItem()
        if item is None and self.lista_pagamentos.count():
            item = self.lista_pagamentos.item(self.lista_pagamentos.count() - 1)   # sem seleção: o último lançado
        if item is None:
            self.avisar("Não há pagamento lançado para remover.", AMBAR)
            return
        cartao = self.point.do_pagamento(int(item.data(Qt.UserRole)))
        if cartao is not None and not self.dialogos.confirmar(
                "Remover pagamento", f"O cartão de {fmt.fmt_brl(cartao['valor_cent'])} já foi aprovado na maquininha. Tirar da venda mesmo "
                                     "assim? Em seguida dá para devolver ao cliente.", padrao_sim=False):
            return
        ok, _ = self._executar(self.ctx.caixa.remover_pagamento, int(item.data(Qt.UserRole)))
        if ok:
            self._divisao = None           # removeu no meio da divisão: recomeça do zero se precisar
        self.recarregar()
        if ok:
            self.avisar("Pagamento removido.", AMBAR)
            self._oferecer_devolucao([cartao] if cartao is not None else [])

    def _venda_para_dividir(self, titulo: str) -> dict | None:
        v = self.venda()
        if v is None or not self.ctx.caixa.itens(v["id"]):
            self.dialogos.aviso(titulo, "Lance ao menos um item antes de dividir a conta.")
            return None
        if v["modalidade"] == "caderneta":
            self.dialogos.aviso(titulo, "Venda em caderneta não recebe pagamento: o valor fica na conta do cliente.")
            return None
        return v

    def dividir_conta(self) -> None:
        """Divisão por valor: o que falta em N partes iguais (a diferença de centavos vai para as primeiras). Cada
        Receber lança a parte da vez; a sugestão volta ao normal ao terminar ou ao remover um pagamento."""
        if not self._pode_operar():
            return
        v = self._venda_para_dividir("Dividir conta")
        if v is None:
            return
        def numero(texto: str) -> int:
            if not texto.strip().isdigit() or not 2 <= int(texto) <= LIMITE_PARTES_DIVISAO:
                raise ValueError(f"Digite um número de 2 a {LIMITE_PARTES_DIVISAO}.")
            return int(texto)
        n = self._pedir_convertido("Dividir conta", "Dividir o restante em quantas partes?", numero, "2")
        if n is None:
            return
        ok, partes = self._executar(self.ctx.caixa.dividir_restante, v["id"], n)
        if not ok:
            return
        self._divisao = (v["id"], partes, 0)
        self.recarregar()
        self.ent_valor.setFocus()
        self.ent_valor.selectAll()

    def pagar_itens(self) -> None:
        """Divisão por item: escolhe os itens (e quanto de cada) e recebe exatamente o valor deles na forma escolhida,
        vinculando o pagamento aos itens (não se paga o mesmo item duas vezes; remover o pagamento libera os itens)."""
        if not self._pode_operar():
            return
        v = self._venda_para_dividir("Pagar itens")
        if v is None:
            return
        if not self._cartao_em_dia(v):
            return
        forma = self.cmb_forma.currentData()
        if forma is None:
            self.dialogos.aviso("Pagar itens", "Escolha a forma de pagamento.")
            return
        ok, livres = self._executar(self.ctx.caixa.itens_para_divisao, v["id"])
        if not ok:
            return
        livres = [d for d in livres if d["qtd_livre"] > 0 and d["valor_livre_cent"] > 0]
        if not livres:
            self.dialogos.aviso("Pagar itens", "Não há itens a pagar: todos já foram pagos por item ou não têm valor próprio.")
            return
        escolhidos: dict[int, float] = {}
        while True:
            opcoes = [("ok", f"Concluir ({len(escolhidos)} item(ns) escolhido(s))")] if escolhidos else []
            for d in livres:
                resta = fmt.arred_qtd(d["qtd_livre"] - escolhidos.get(d["item_id"], 0))
                if resta > 0:
                    opcoes.append((d["item_id"], f"{d['nome']}  -  a pagar: {_fmt_qtd(resta)} "
                                                 f"({fmt.fmt_brl(d['valor_livre_cent'])})  #{d['item_id']}"))
            if len(opcoes) == (1 if escolhidos else 0):
                break
            op = self.dialogos.escolher("Pagar itens", "Escolha o item:", opcoes)
            if op is None:
                return
            if op == "ok":
                break
            d = next(x for x in livres if x["item_id"] == op)
            resta = fmt.arred_qtd(d["qtd_livre"] - escolhidos.get(op, 0))
            if resta == 1 and not escolhidos.get(op):
                q = 1.0
            else:
                def converter(texto: str, resta=resta) -> float:
                    q = fmt.validar_qtd(fmt.para_qtd(texto))
                    if q <= 0 or q > resta:
                        raise ValueError(f"Informe de 0 a {_fmt_qtd(resta)}.")
                    return q
                q = self._pedir_convertido("Pagar itens", f"Quantidade de '{d['nome']}' a pagar:", converter,
                                           _fmt_qtd(resta))
                if q is None:
                    continue
            escolhidos[op] = fmt.arred_qtd(escolhidos.get(op, 0) + q)
        selecao = list(escolhidos.items())
        ok, previa = self._executar(self.ctx.caixa.previa_pagamento_itens, v["id"], selecao)
        if not ok:
            return
        acrescimo = self.ctx.caixa.acrescimo_da_forma(v["id"], int(forma))
        valor = previa["valor_cent"] + acrescimo
        texto = "\n".join(f"{_fmt_qtd(ln['quantidade'])} x {ln['nome']}: {fmt.fmt_brl(ln['valor_cent'])}"
                          for ln in previa["itens"])
        if acrescimo:
            texto += f"\nTaxa da forma: {fmt.fmt_brl(acrescimo)}"
        if not self.dialogos.confirmar("Pagar itens", f"{texto}\n\nReceber {fmt.fmt_brl(valor)} em "
                                                      f"{self.cmb_forma.currentText()}?"):
            return
        cobranca_cartao = None
        if self.point.usar_no_recebimento(int(forma)):
            ok, janela = self._executar(self._cobrar_cartao, v["id"], int(forma), valor, False)
            if not ok or janela.resultado == "voltar":
                self.recarregar()
                return
            cobranca_cartao = janela.cobranca["id"] if janela.resultado == "aprovado" else None

        def gravar() -> None:
            with self.ctx.banco.transacao():
                pid = self.ctx.caixa.pagar_itens(v["id"], int(forma), selecao, valor_esperado_cent=valor)
                if cobranca_cartao is not None:
                    self.point.vincular(cobranca_cartao, pid)
        ok, _ = self._executar(gravar)
        self._mostrar_maquininha()                     # se o cartão aprovou e não entrou, fica em Operações > Maquininha
        self._divisao = None
        self.recarregar()
        if ok:
            falta = self.ctx.caixa.liquidar(v["id"])["falta"]
            self.avisar(f"Itens pagos: {fmt.fmt_brl(valor)}." + (" Feche a venda (F12)." if falta <= 0 else
                                                                  f" Falta {fmt.fmt_brl(falta)}."))
    # ========================================================= fechamento da venda
    def fechar_venda(self) -> None:
        if self._fechando_venda or self._ocupado or not self._pronto():   # duas teclas F12 seguidas não gravam duas vezes
            return
        if self._falta_receber_no_direto():            # F12 antes de receber: no valor, recebe; fora dele, leva ao valor
            self.receber() if self.focusWidget() is self.ent_valor else self.ir_para_pagamento()
            return
        self._fechando_venda = True
        try:
            self._fechar_venda()
        finally:
            self._fechando_venda = False
        self._oferecer_fechamento_automatico()

    def _falta_receber_no_direto(self) -> bool:
        v = self.venda()
        if v is None or v["modalidade"] == "caderneta" or v["prepago"] or not self._pagamento_direto():
            return False
        if not self.ctx.caixa.itens(v["id"]):
            return False
        return sum(p["valor_cent"] for p in self.ctx.caixa.pagamentos(v["id"])) < v["total_cent"]

    def _fechar_venda(self) -> None:
        v = self.venda()
        itens = self.ctx.caixa.itens(v["id"]) if v else []
        if v is None or (not itens and v["modalidade"] != "caderneta" and not v["prepago"]):
            so_comissao = v is not None and self._a_pagar_na_comanda()
            if so_comissao and self._comissao_na_linha():
                self._acertar_e_fechar_comanda(v)     # comanda da garota só com comissão: F12 paga a ela e fecha a comanda
                return
            if v is not None and not so_comissao and self._comanda_vazia_de_garota(v):
                self._fechar_comanda_da_garota_vazia(v)    # garota sem nada lançado: acerta os shows ou só fecha a comanda
                return
            self.dialogos.aviso("Fechar venda", "Esta comanda só tem comissão marcada.\nPara pagar à garota, use o botão "
                                "Comissões." if so_comissao else "Lance ao menos um item antes de fechar a venda.")
            return
        if self._a_pagar_na_comanda() and self._comissao_na_linha():
            a_pagar = sum(c["valor_cent"] for c in self.comissao_marcada if c["status"] == "pendente")
            drinks = sum(c["valor_cent"] for c in self.consumo_marcado if c["status"] == "pendente")
            shows = self.ctx.comissoes.quantidade_shows_quartos(v["posicao"])
            escolha = self.dialogos.escolher("Fechar...", "Esta comanda tem consumo e acerto da garota. Escolha:", [
                ("itens", f"Pagar a comanda (R$ {fmt.fmt_num(v['total_cent'])})"),
                ("comissao", f"Acertar garota: comissão R$ {fmt.fmt_num(a_pagar)}" +
                 (f" + {shows} show(s) dos quartos" if shows else "") +
                 (f" - consumo R$ {fmt.fmt_num(drinks)}" if drinks else ""))])
            if escolha is None:
                return
            if escolha == "comissao":
                self.pagar_comissao(v["posicao"])
                return
        garcom = pessoas = None
        if v["modalidade"] == "mesa":
            if self.ctx.banco.cfg_bool("controle_garcom") and not v["garcom_id"]:
                garcom = self._escolher_garcom()
                if garcom is None:
                    return
            if self.ctx.banco.cfg_bool("pergunta_pessoas") and not v["pessoas"] and not v["comanda"]:
                pessoas = self._pedir_pessoas("Mesa")
                if pessoas is None:
                    return
        if v["prepago"]:
            ok, liq = self._executar(self.ctx.caixa.liquidar, v["id"])
            if not ok:
                return
            if liq["devolucao"] and not self.dialogos.confirmar(
                    "Pré-pago", f"Sobra do crédito pré-pago: devolva {fmt.fmt_brl(liq['troco'] + liq['devolucao'])} "
                                "em dinheiro ao cliente.\nFechar a comanda?"):
                return
        credito = None
        if v["modalidade"] == "caderneta":
            if itens:
                c = self.ctx.caderneta.obter(v["cliente_id"])
                if not self.dialogos.confirmar("Caderneta", f"Lançar {fmt.fmt_brl(v['total_cent'])} na caderneta de {c['nome']}?"):
                    return
            else:
                info = self.ctx.caixa.info_credito(v["id"])
                if info["excedente"] > 0:
                    credito = self.dialogos.confirmar("Caderneta", f"O valor excede a dívida em {fmt.fmt_brl(info['excedente'])}.\n"
                                                       "Acrescentar o excedente ao crédito? (Não = devolver como troco)")
        if not self._pedir_cpf_da_nota(v):
            return
        ok, venda = self._executar(self.ctx.caixa.fechar, v["id"], garcom, pessoas, credito)
        if not ok:
            self.recarregar()
            return
        self.venda_id = None
        self._pos_fechamento(venda)

    def _pedir_cpf_da_nota(self, v: dict) -> bool:
        """Com a NFC-e ligada, pergunta o CPF do cliente antes de fechar. Enter em branco = sem CPF; Esc volta para a
        venda sem fechar. Pagamento de caderneta (sem itens) não gera nota e não pergunta."""
        from src.controllers.fiscal_controller import FiscalController
        fiscal = FiscalController(self.ctx.banco)
        if not fiscal.pede_cpf() or v["total_cent"] <= 0:
            return True
        while True:
            texto = self.dialogos.pedir_texto("CPF ou CNPJ na nota",
                                              "CPF ou CNPJ do cliente (Enter em branco = sem documento):", padrao="")
            if texto is None:
                return False
            ok, _ = self._executar(fiscal.cpf_da_venda, v["id"], texto)
            if ok:
                return True

    def _escolher_garcom(self) -> int | None:
        ativos = self.ctx.cadastros.listar("operadores", apenas_ativos=True)
        garcons = [(r["id"], r["nome"]) for r in ativos if r["garcom"]] or [(r["id"], r["nome"]) for r in ativos]
        return self.dialogos.escolher("Garçom", "Garçom que atendeu:", garcons)

    def _pos_fechamento(self, venda: dict) -> None:
        """A venda já está gravada: falha de impressão só é avisada (o cupom é mostrado na tela, nunca se perde)."""
        if venda.get("modalidade") == "balcao" and venda.get("status") == "fechada" \
                and self.ctx.banco.cfg_bool("cozinha_ao_pagar", False):
            try:
                self._enviar_remoto(None, venda["id"])    # pago: agora a cozinha recebe o pedido, com o número do cupom
            except Exception as e:  # noqa: BLE001 - a venda já está gravada: o cupom do cliente sai de qualquer jeito
                self._registrar_falha(e)
                self.avisar("O pedido não foi para a impressora da cozinha: avise a cozinha.", VERMELHO)
        try:
            saida = self.ctx.impressao.saida_da_venda(venda["id"])
        except Exception as e:  # noqa: BLE001 - a venda já está gravada
            saida = None
            self._registrar_falha(e)
        try:
            if self.ctx.banco.cfg_bool("imprimir_cupom", True):
                op = self.ctx.impressao.opcoes_cupom(venda["id"])
                self._emitir(f"Cupom {venda['cupom']}", self.ctx.impressao.cupom(venda["id"]), f"cupom_{venda['cupom']}",
                             tipo="cupom", abrir_gaveta=op["abrir_gaveta"], copias=op["copias"], venda_id=venda["id"])
            if saida:
                self._emitir("Ticket de saída", saida, f"saida_cupom_{venda['cupom']}", tipo="saida")
        except Exception as e:  # noqa: BLE001 - venda gravada: erro de impressão não derruba o caixa
            self._registrar_falha(e)
            self.dialogos.erro("Impressão", f"A venda foi gravada (cupom {venda['cupom']}), mas não foi possível preparar "
                                            f"a impressão:\n{e}\nReimprima o cupom em Operações do caixa.")
        self.ent_codigo.clear()
        self.ent_qtd.setText("1")
        self._esconder_produtos()
        self.recarregar()
        self.lbl_falta_rotulo.setText("Troco (R$)")
        self.lbl_troco.setText(fmt.fmt_num(venda["troco_cent"]))
        texto = f"Venda {venda['cupom']} fechada. Troco {fmt.fmt_brl(venda['troco_cent'])}."
        if venda.get("vale_cent"):
            texto += f" Contra-vale {fmt.fmt_brl(venda['vale_cent'])}."
        alerta = self._alerta_gaveta()
        self.avisar(f"{texto}   {alerta}" if alerta else texto, AMBAR if alerta else VERDE)
        self._avisar_quartos(venda["id"])
        self._avisar_pedido_online()
        self.ent_codigo.setFocus()

    @staticmethod
    def _registrar_falha(e: Exception) -> None:
        from src.core import registro
        registro.registrar_excecao(type(e), e, e.__traceback__, origem="caixa_qt_impressao")

    def _emitir(self, titulo: str, texto: str, nome: str, tipo: str | None = None, abrir_gaveta: bool = False,
                copias: int = 1, venda_id: int | None = None) -> bool:
        """Como `enviar_ou_mostrar` do caixa clássico: modo 'tela' mostra; senão imprime e, se falhar, mostra com aviso."""
        if self.ctx.impressao.deve_mostrar_na_tela():
            self._mostrar(titulo, texto)
            return False
        try:
            self.ctx.impressao.enviar(texto, nome, tipo=tipo, abrir_gaveta=abrir_gaveta, copias=copias, venda_id=venda_id)
            return True
        except ErroImpressao as e:
            self.dialogos.erro("Impressão", f"Não foi possível imprimir: {e}\nMostrando o documento na tela.")
            self._mostrar(titulo, texto)
            return False

    def _mostrar(self, titulo: str, texto: str) -> None:
        self.documentos = [d for d in self.documentos if _vivo(d) and d.isVisible()]
        doc = Documento(self, titulo, texto)
        self.documentos.append(doc)
        doc.show()

    def _alerta_gaveta(self) -> str:
        turno = self._turno()
        if turno is None:
            return ""
        fechamento = self.ctx.turnos.fechamento_do_horario()
        if fechamento:
            return f"ATENÇÃO: {fechamento['mensagem']}"
        horario = self.ctx.turnos.sangria_do_horario(turno["id"])
        if horario:
            return f"ATENÇÃO: está na hora da sangria das {horario} (Operações do caixa)."
        limite = self.ctx.banco.cfg_int("limite_gaveta", 0) * 100
        if limite <= 0 or self.ctx.turnos.dinheiro_esperado(turno["id"]) <= limite:
            return ""
        return f"ATENÇÃO: a gaveta passou de {fmt.fmt_brl(limite)}. Faça uma sangria (Operações do caixa)."
    # ========================================================= comissão das garotas (código 50)
    def _comissao_na_linha(self) -> bool:
        """Comissão lançada, paga e cancelada na própria tela do caixa (padrão) ou pelas janelas (config desligada)."""
        return self.ctx.banco.cfg_bool("comissao_na_linha", True)

    def _a_pagar_na_comanda(self) -> bool:
        v = self.venda()
        return any(c["status"] == "pendente" for c in self.comissao_marcada + self.consumo_marcado) or bool(
            v and v["modalidade"] == "mesa" and v["comanda"]
            and self.ctx.comissoes.quantidade_shows_quartos(v["posicao"]))

    def _comanda_vazia_de_garota(self, v: dict | None) -> bool:
        """Comanda (não mesa) sem nada lançado, numa casa que usa garotas: pode ser fechada mesmo assim. Qualquer número vale
        como comanda de garota (o cadastro das garotas é opcional), então não depende de a garota estar cadastrada."""
        return bool(v and v["modalidade"] == "mesa" and v["comanda"] and self.ctx.comissoes.ligada())

    def _fechar_comanda_da_garota_vazia(self, v: dict) -> None:
        """F12/Enter na comanda da garota sem consumo nem comissão marcada: abre SEMPRE o acerto (shows, nome, vale, Pix; sem
        nada, fecha a conta dela sem valor), esteja ela cadastrada ou não, e a comanda fecha junto. Desistindo do acerto (Esc),
        pergunta se é para só fechar a comanda (a de um cliente sem consumo também chega aqui)."""
        if self._acertar_e_fechar_comanda(v):           # sempre abre o acerto: cadastrada ou não, com ou sem shows
            return
        nome = self.ctx.comissoes.nome(v["posicao"])
        quem = f"a comanda {v['posicao']}" + (f" ({nome})" if nome else "")
        dica = "" if nome else "\n\nCliente que sai sem consumir: use o código 1002 (imprime o ticket de saída)."
        if not self.dialogos.confirmar("Comanda sem lançamentos", f"Fechar {quem} sem nada lançado?{dica}"):
            self.ent_codigo.setFocus()
            return
        self._tirar_comanda_vazia(v, f"Comanda {v['posicao']} fechada, sem lançamentos.")

    def _acertar_e_fechar_comanda(self, v: dict) -> bool:
        """Acerta a garota da comanda (comissão marcada e/ou shows, ou a conta zerada) e, sem consumo lançado, a comanda dela sai
        dos cartões na mesma hora: antes ela ficava aberta, vazia, depois do acerto. Devolve False se o acerto não aconteceu."""
        pag = comissao.pagar_garota(self, int(v["posicao"]))
        if pag is None:
            self.ent_codigo.setFocus()
            return False
        self._tirar_comanda_vazia(v, comissao.texto_pagamento(pag))
        return True

    def _tirar_comanda_vazia(self, v: dict, texto: str) -> None:
        """Fecha a comanda sem consumo (a venda vazia some; com item cancelado vira cupom cancelado) e volta ao balcão."""
        if not self.ctx.caixa.itens(v["id"]) and not self.ctx.caixa.pagamentos(v["id"]):
            ok, _ = self._executar(self.ctx.caixa.cancelar_venda, v["id"], "comanda de garota fechada sem lançamentos")
            if not ok:
                self.recarregar()
                return
            self.venda_id = None
            self._limpar_entrada()
        self.recarregar()
        self.avisar(texto)
        self.ent_codigo.setFocus()

    def _dialogo_comissao(self, sugerida: str = "") -> tuple[int, int] | None:
        """Ponto de troca dos testes: a janela do código 50. Devolve (número da garota, centavos) ou None."""
        dlg = comissao.DialogoComissao(self, self.ctx, sugerida)
        return dlg.resultado if dlg.exec() == QDialog.Accepted else None

    def _dialogo_acerto(self, numero: int, nome: str, comissao_cent: int, quantidade: int,
                        do_caixa_padrao: bool = False) -> dict | None:
        """Ponto de troca dos testes: a janela do acerto. Devolve {"do_caixa", "shows", "valor_show_cent", "pix_cent",
        "vale_cent"} ou None."""
        dlg = comissao.DialogoAcerto(self, self.ctx, numero, nome, comissao_cent, quantidade, do_caixa_padrao)
        return dlg.resultado if dlg.exec() == QDialog.Accepted else None

    def lancar_comissao(self, tipo: str = "comissao") -> None:
        """Código 50 (comissão) ou o do consumo da garota (Configurações). Com `comissao_na_linha`: na própria linha de entrada, 'Garota nº'
        (já vem o da comanda) e o valor. Desligada: a comissão vai pela janela; o drink é sempre na linha."""
        if self._ocupado:
            return
        drink = tipo == "consumo"
        if not drink and not self._comissao_na_linha():
            self._lancar_comissao_na_janela()
            return
        if not self._autorizar("caixa_comissao", "exigir_senha_comissao",
                               ("Lançar o consumo da garota" if drink else "Lançar comissão") + " exige autorização:"):
            self.ent_codigo.setFocus()
            return
        if self._turno() is None:
            self.dialogos.aviso("Consumo da garota" if drink else "Comissão",
                                "Abra o turno do caixa antes de lançar " + ("o consumo." if drink else "comissão."))
            return
        self._limpar_entrada()
        v = self.venda()
        garota = str(v["posicao"]) if v and v["modalidade"] == "mesa" and v["comanda"] else ""
        self.modo_comissao = True
        self.lancando = tipo
        self.lbl_cod_titulo.setText("Garota nº:")
        self.lbl_qtd_titulo.setText("Preço da bebida (R$):" if drink else f"{self.ctx.comissoes.rotulo_valor()}:")
        self.btn_lancar.setText("Lançar consumo" if drink else "Lançar comissão")
        self.ent_codigo.setText(garota)
        self.ent_qtd.clear()
        self.lbl_comissao_nome.show()
        self._comissao_nome()
        if garota:
            if drink:
                self.avisar(f"Consumo da garota {garota}: digite o preço da bebida e tecle Enter (Esc cancela).", VERMELHO)
            else:
                oque = "os pontos" if self.ctx.comissoes.em_pontos() else "o valor"
                self.avisar(f"Comissão da garota {garota}: digite {oque} e tecle Enter (Esc cancela).", AMBAR)
            self.ent_qtd.setFocus()
        else:
            self.avisar(("Consumo da garota" if drink else "Comissão") + ": digite o número da garota e tecle Enter "
                        "(Esc cancela).", VERMELHO if drink else AMBAR)
            self.ent_codigo.setFocus()

    def _lancar_comissao_na_janela(self) -> None:
        """Com 'comissao_na_linha' desligado: na comanda 180 a garota é a 180 (a janela já vem com o número)."""
        v = self.venda()
        sugerida = str(v["posicao"]) if v and v["modalidade"] == "mesa" and v["comanda"] else ""
        r = comissao.lancar(self, sugerida)
        if r is not None:
            self.avisar(r[1])
        self.recarregar()                             # a comissão nova já aparece na comanda da garota
        self.ent_codigo.setFocus()

    def _comissao_nome(self, _texto: str = "") -> None:
        """No modo comissão, mostra quem é a garota do número digitado."""
        if not self.modo_comissao:
            return
        texto = self.ent_codigo.text().strip()
        try:
            n = self.ctx.comissoes.validar_numero(texto) if texto else None
        except ErroNegocio:
            n = None
        g = self.ctx.comissoes.garota(n) if n is not None else None
        rotulo = "CONSUMO DA GAROTA" if self.lancando == "consumo" else "COMISSÃO"
        if n is None:
            desc = f"{rotulo} - digite a garota"
        elif g is not None:
            desc = f"{rotulo} - {g['nome']}" + ("" if g["ativo"] else " (inativa)")
        else:
            desc = f"{rotulo} - garota {n}"              # sem cadastro: lança direto (o cadastro é opcional)
        self.lbl_comissao_nome.setText(desc)

    def _comissao_ir_ao_valor(self) -> None:
        try:
            self.ctx.comissoes.validar_numero(self.ent_codigo.text())
        except ErroNegocio as e:
            self.avisar(str(e), VERMELHO)
            return
        self.ent_qtd.setFocus()
        self.ent_qtd.selectAll()

    def _comissao_confirmar(self) -> None:
        """Enter no valor: confere (garota, valor, perguntas de exceção), grava, imprime a via da garota e deixa o caixa livre."""
        try:
            numero = self.ctx.comissoes.validar_numero(self.ent_codigo.text())
        except ErroNegocio as e:
            self.avisar(str(e), VERMELHO)
            self.ent_codigo.setFocus()
            return
        if self.lancando == "consumo":
            self._consumo_confirmar(numero)
            return
        try:
            cent = self.ctx.comissoes.para_centavos(self.ent_qtd.text())
        except (ValueError, ErroNegocio) as e:
            self.avisar(str(e) if isinstance(e, ErroNegocio) else "Valor inválido.", VERMELHO)
            self.ent_qtd.setFocus()
            return
        if cent <= 0:
            self.avisar("Informe " + ("os pontos" if self.ctx.comissoes.em_pontos() else "o valor") + " da comissão.",
                        VERMELHO)
            self.ent_qtd.setFocus()
            return
        campo = comissao.conferir_lancamento(self.dialogos, self.ctx, numero, cent)
        if campo is not None:
            (self.ent_codigo if campo == "numero" else self.ent_qtd).setFocus()
            return
        turno = self._turno()
        if turno is None:
            self.dialogos.aviso("Comissão", "Abra o turno do caixa antes de lançar comissão.")
            return
        r = comissao.registrar_comissao(self, turno["id"], numero, cent)
        if r is None:
            self.ent_qtd.setFocus()                   # o erro já foi mostrado: o operador corrige e tenta de novo
            return
        self._limpar_entrada()
        self.recarregar()                             # a comissão nova já aparece na comanda da garota
        self.avisar(r[1])
        self.ent_codigo.setFocus()

    def _consumo_confirmar(self, numero: int) -> None:
        """Enter no preço do drink: grava na comanda da garota (vermelho) e deixa o caixa livre. Sem estoque e sem via."""
        try:
            cent = fmt.para_centavos(self.ent_qtd.text())
        except ValueError:
            cent = 0
        if cent <= 0:
            self.avisar("Digite o preço da bebida. Exemplo: 15,00.", VERMELHO)
            self.ent_qtd.setFocus()
            return
        if cent > LIMITE_CONFIRMAR_CENT and not self.dialogos.confirmar(
                "Confirma o valor", f"Consumo de {fmt.fmt_brl(cent)} para a garota {numero}.\nConfirma?", padrao_sim=False):
            self.ent_qtd.setFocus()
            return
        turno = self._turno()
        if turno is None:
            self.dialogos.aviso("Consumo da garota", "Abra o turno do caixa antes de lançar o consumo.")
            return
        ok, _ = self._executar(self.ctx.comissoes.lancar_consumo, numero, cent, turno["id"], self.ctx.operador_id)
        if not ok:
            self.ent_qtd.setFocus()
            return
        self._limpar_entrada()
        self.recarregar()
        nome = self.ctx.comissoes.nome(numero)
        self.avisar(f"Consumo de {fmt.fmt_brl(cent)} lançado para a garota {numero}{' ' + nome if nome else ''}. "
                    f"A descontar no acerto: {fmt.fmt_brl(self.ctx.comissoes.consumo_pendente(numero))}.", VERMELHO)
        self.ent_codigo.setFocus()

    def _limpar_entrada(self) -> None:
        """Desfaz o modo comissão (se ligado) e devolve a linha de entrada ao produto."""
        if self.modo_comissao:
            self.modo_comissao = False
            self.lancando = "comissao"
            self.lbl_cod_titulo.setText("Código ou nome do produto:")
            self.lbl_qtd_titulo.setText("Quantidade:")
            self.btn_lancar.setText("Lançar")
            self.lbl_comissao_nome.clear()
            self.lbl_comissao_nome.hide()
        self.ent_codigo.clear()
        self.ent_qtd.setText("1")
        self._esconder_produtos()

    def cancelar_modo_comissao(self) -> None:
        """Esc: desiste da comissão que estava sendo digitada (nada foi gravado)."""
        if self._cancelamento_autorizado is not None:
            self._cancelamento_autorizado = None
            self.avisar("")
            self.ent_codigo.setFocus()
        if not self.modo_comissao and self.com_mesas:
            return
        era_comissao, era_drink = self.modo_comissao, self.lancando == "consumo"
        self._limpar_entrada()
        self.avisar(("Consumo descartado." if era_drink else "Comissão descartada.") if era_comissao else "", AMBAR)
        self.ent_codigo.setFocus()

    def pagar_comissao(self, numero: int | None = None) -> None:
        """Acerta a garota `numero` (sem número, a da comanda na tela): comissão marcada, shows, vale e Pix, com recibo e,
        se o dinheiro sair da gaveta, a sangria e o comprovante."""
        if self._ocupado:
            return
        if numero is None:
            v = self.venda()
            if not (v and v["modalidade"] == "mesa" and v["comanda"]):
                self.dialogos.aviso("Comissão", "Chame a comanda da garota para pagar (ou use o botão Comissões).")
                return
            if not self.ctx.caixa.itens(v["id"]):
                self._acertar_e_fechar_comanda(v)      # comanda sem consumo: acerta e a comanda fecha junto
                return
            numero = v["posicao"]
        pag = comissao.pagar_garota(self, int(numero))
        if pag is not None:
            self.recarregar()
            self.avisar(comissao.texto_pagamento(pag))
        self.ent_codigo.setFocus()

    def _cancelar_comissao(self, lancamento_id: int) -> None:
        """Cancelar item numa linha de comissão da comanda da garota."""
        lanc = next((c for c in self.comissao_marcada if c["id"] == lancamento_id), None)
        if lanc is None:
            return
        if lanc["status"] != "pendente":
            self.dialogos.aviso("Comissão", "Esta comissão já foi paga: não pode mais ser cancelada.")
            return
        quem = f"a comissão de {fmt.fmt_brl(lanc['valor_cent'])} da garota {lanc['garota']}"
        if self._em_cancelamento():
            if not self.dialogos.confirmar("Cancelar comissão", f"Cancelar {quem}?\nEle deixa de contar como comissão a pagar.",
                                           padrao_sim=False):
                return
            ok, _ = self._executar(self.ctx.comissoes.cancelar, lanc["id"], self.ctx.operador_id, "cancelado no caixa")
        else:
            ok = comissao.cancelar_lancamento(self, lanc["id"], quem)
        if ok:
            self.recarregar()
            self.avisar("Comissão cancelada.", AMBAR)

    def _cancelar_consumo(self, consumo_id: int) -> None:
        lanc = next((c for c in self.consumo_marcado if c["id"] == consumo_id), None)
        if lanc is None:
            return
        if lanc["status"] != "pendente":
            self.dialogos.aviso("Consumo da garota", "Este consumo já foi descontado no acerto: não pode mais ser cancelado.")
            return
        if not self._em_cancelamento() and not self._autorizar(
                "caixa_cancelamento", "exigir_senha_cancelamento", "Cancelar o consumo exige autorização:"):
            return
        if not self.dialogos.confirmar("Cancelar consumo", f"Cancelar o consumo de {fmt.fmt_brl(lanc['valor_cent'])} da garota "
                                                         f"{lanc['garota']}?\nEle deixa de ser descontado no acerto.",
                                       padrao_sim=False):
            return
        ok, _ = self._executar(self.ctx.comissoes.cancelar_consumo, consumo_id, self.ctx.operador_id, "cancelado no caixa")
        if ok:
            self.recarregar()
            self.avisar("Consumo da garota cancelado.", AMBAR)

    def abrir_comissoes(self):
        """Botão Comissões: o que há a pagar a cada garota, pagamento com recibo e cancelamento de lançamento."""
        j = self.janela_comissoes
        if j is not None and _vivo(j) and j.isVisible():
            j.atualizar()
        else:
            j = self.janela_comissoes = comissao.JanelaComissoes(self)
            j.show()
        j.raise_()
        return j

    # ========================================================= saída sem consumo (1002)
    def _pedir_posicao(self, titulo: str, rotulo: str) -> tuple[bool, int] | None:
        """Pergunta uma comanda ou mesa na notação da loja; devolve (comanda, número) ou None se cancelado."""
        if not self.com_mesas:
            return None
        while True:
            texto = self.dialogos.pedir_texto(titulo, rotulo)
            if texto is None:
                return None
            try:
                return self.ctx.caixa.ler_posicao(texto)
            except ValueError as e:
                self.dialogos.aviso(titulo, str(e))

    def liberar_saida(self) -> None:
        """Código 1002 na comanda do cliente que não consumiu nada: libera a posição e imprime o ticket de saída (comanda,
        data, hora). Sem comanda na tela, pergunta qual."""
        if self._ocupado or not self._pronto():
            return
        v = self.venda()
        if v and v["modalidade"] == "mesa":
            pos = (bool(v["comanda"]), v["posicao"])
        else:
            comum, outra = exemplos(self.ctx.caixa.padrao_posicao())
            pos = self._pedir_posicao("Saída sem consumo", f"Comanda (ex.: {comum}) ou mesa (ex.: {outra}) que vai sair:")
            if pos is None:
                self.ent_codigo.setFocus()
                return
        ok, info = self._executar(self.ctx.caixa.liberar_saida, *pos)
        if not ok:
            self.ent_codigo.setFocus()
            return
        self.venda()                                  # a posição liberada deixa de estar aberta: solta a venda da tela
        try:
            self._emitir("Ticket de saída", self.ctx.impressao.comprovante_saida(info, self.ctx.operador.nome),
                         f"saida_{info['rotulo']}", tipo="saida")
        except Exception as e:  # noqa: BLE001 - a saída já está gravada
            self._registrar_falha(e)
            self.dialogos.erro("Impressão", f"A saída foi liberada, mas o ticket não pôde ser preparado:\n{e}")
        self.recarregar()
        self.avisar(f"Saída liberada: {info['nome']} sem consumo.")
        self.ent_codigo.setFocus()

    # ========================================================= troca de turno
    def _relogio_fechamento(self) -> None:
        """A cada 20 segundos: atualiza o aviso e, no fechamento automático, pede a contagem se a hora já chegou."""
        self.atualizar_aviso_fechamento()
        self._oferecer_fechamento_automatico()

    def _oferecer_fechamento_automatico(self) -> None:
        """Na hora (ou ao ligar o caixa depois dela), pede só o dinheiro contado. Venda em andamento termina antes.
        Cancelar a contagem não libera venda nova: a tela pede de novo."""
        if self._oferecendo_fechamento or self._ocupado or self._fechando_venda or self.ctx.operador is None:
            return
        try:
            with rede.consulta_de_tela():
                situacao = self.ctx.turnos.fechamento_do_horario()
                em_andamento = bool(situacao and situacao.get("automatico") and situacao.get("travado")
                                    and self.ctx.turnos.venda_em_andamento())
        except Exception:  # noqa: BLE001 - banco fechado no fim do expediente não derruba a janela
            return
        if not situacao or not situacao.get("automatico") or not situacao.get("travado"):
            return
        if em_andamento:
            if self.venda() is None:
                self.recarregar_tudo()          # a venda interrompida volta para a tela; o fechamento espera ela
            return
        self._oferecendo_fechamento = True
        try:
            self._fechar_automatico()
        finally:
            self._oferecendo_fechamento = False

    def _fechar_automatico(self) -> None:
        """Contagem cega e fechamento no horário de corte. Não abre o turno seguinte: quem entra informa o fundo."""
        ok, _ = self._executar(self._descartar_se_vazia)
        if not ok:
            return
        self.venda_id = None
        situacao = self.ctx.turnos.fechamento_do_horario()
        if not situacao or not situacao.get("automatico") or not situacao.get("travado"):
            return
        turno = self._turno()
        if turno is None:
            return
        valor = self._pedir_valor_da_gaveta(
            "Fechamento do turno",
            f"O turno encerrou às {situacao['horario']}. Digite só o dinheiro contado na gaveta.\n"
            "O valor do sistema não aparece agora:")
        if valor is None:
            self.recarregar_tudo()
            return
        declaracao = self._declaracao_do_fechamento(turno["id"], valor)
        justificativa = self._justificar_diferenca(turno["id"], declaracao, valor)
        if justificativa is None:
            self.recarregar_tudo()
            return
        ok, res = self._executar(self.ctx.turnos.fechar_no_horario, self.ctx.operador_id, valor,
                                 informados_por_forma=declaracao, justificativa=justificativa)
        if not ok:
            self.recarregar_tudo()
            return
        self._backup_do_fechamento("fechamento automático")
        self._documento_fechamento(res)
        self.recarregar_tudo()
        self.avisar(f"Turno {turno['numero']} encerrado às {situacao['horario']}.", AMBAR)
        if self.ctx.banco.cfg_bool("voltar_login_apos_fechar", True):
            QTimer.singleShot(0, self._voltar_ao_login)

    def _backup_do_fechamento(self, motivo: str) -> None:
        from src.ui_qt.trabalho import backup_por_tras

        def falhou():
            texto = ("O turno foi fechado, mas o BACKUP automático falhou.\n"
                     "Faça um backup manual em Utilitários > Backup de dados e confira a pasta/disco.")
            if _vivo(self) and self.isVisible():
                self.dialogos.aviso("Backup", texto)
            else:                                    # já voltou à tela de entrada: avisa sobre ela
                QMessageBox.warning(QApplication.activeWindow(), "Backup", texto)
        backup_por_tras(self.ctx.banco, self.ctx.operador_id, motivo, falhou)

    def ir_para_fechamento(self) -> None:
        """Troca de turno no modelo clássico: 1) confere a maquininha (totais e cada lançamento de cartão e Pix), 2) o operador
        declara só a gaveta, SEM ver o esperado, 3) confirma (com os avisos), 4) se a gaveta tiver diferença, escreve o motivo,
        5) fecha, faz o backup, imprime as vias e mostra o resumo. Não pede o valor de cada forma separadamente."""
        if not self._pronto() or self._ocupado:
            return
        v = self.venda()
        if v and v["modalidade"] != "mesa" and (
                self.ctx.caixa.itens(v["id"]) or self.ctx.caixa.pagamentos(v["id"])):
            self.dialogos.aviso("Troca de turno", "Há uma venda em andamento. Conclua ou cancele antes de trocar o turno.")
            return
        if self.ctx.caixa.em_espera():
            self.dialogos.aviso("Troca de turno", "Há venda em espera. Abra o botão Em espera e conclua ou cancele antes de "
                                                  "trocar o turno.")
            return
        ok, _ = self._executar(self._descartar_se_vazia)
        if not ok:
            return
        self.venda_id = None
        turno = self._turno()
        if turno is None:
            self.dialogos.aviso("Troca de turno", "Não há turno aberto.")
            self.recarregar_tudo()
            return
        maq = self.ctx.turnos.maquininha(turno["id"])
        if maq["linhas"] and not self.dialogos.maquininha(maq, self.ctx.turnos.maquininha_lancamentos(turno["id"])):
            self.recarregar_tudo()                    # não confere com a maquininha: nada é fechado
            return
        valor = self._pedir_valor_da_gaveta()
        if valor is None:
            self.recarregar_tudo()
            return
        declaracao = self._declaracao_do_fechamento(turno["id"], valor)
        if not self.dialogos.confirmar("Troca de turno", f"Confirma {fmt.fmt_brl(valor)} como valor final?\n"
                                       "Depois de confirmar o turno é encerrado e não pode ser acertado."
                                       + self._avisos_turno(), padrao_sim=False):
            self.recarregar_tudo()
            return
        justificativa = self._justificar_diferenca(turno["id"], declaracao, valor)
        if justificativa is None:
            self.recarregar_tudo()
            return
        ok, res = self._executar(self.ctx.turnos.fechar, turno["id"], self.ctx.operador_id, valor,
                                 informados_por_forma=declaracao, justificativa=justificativa)
        if not ok:
            self.recarregar_tudo()
            return
        self._backup_do_fechamento("troca de turno")
        self._documento_fechamento(res)
        self.recarregar_tudo()
        self.avisar(f"Turno {turno['numero']} encerrado.", AMBAR)
        if self.ctx.banco.cfg_bool("voltar_login_apos_fechar", True):
            QTimer.singleShot(0, self._voltar_ao_login)   # o próximo operador escolhe quem é e abre o turno dele

    def _principal(self):
        pai = self.parent()
        return pai if pai is not None and hasattr(pai, "app") else None

    def _voltar_ao_login(self) -> None:
        """Depois de fechar o caixa: sai da sessão e mostra a tela de selecionar operador (mesas continuam abertas)."""
        principal = self._principal()
        if principal is not None:
            principal.app.encerrar_sessao()

    def entrar_como_adm(self) -> None:
        """Ctrl+Shift+A / botão ADM: a senha de um ADM abre o menu de administração no lugar do caixa, sem fechar turno nem
        venda. Volta ao operador ao sair do modo ADM ou depois de 5 minutos sem mexer."""
        principal = self._principal()
        if principal is not None and not self._ocupado and not self._fechando_venda:
            principal.pedir_adm(self.dialogos)

    def _declaracao_do_fechamento(self, turno_id: int, valor_gaveta: int) -> dict[int, int] | None:
        """O operador só digita a gaveta. Cartão e Pix já foram conferidos na tela da maquininha (ele confirmou que bate), então
        entram como informados iguais ao lançado no sistema; o dinheiro é o valor da gaveta. Com cheque/ticket físico no turno
        não dá para repartir a gaveta: devolve None e só a gaveta é declarada (as outras formas ficam 'não informadas')."""
        formas = self.ctx.turnos.formas_conferencia(turno_id, self.ctx.operador_id)
        if sum(1 for f in formas if f["na_gaveta"] and not f["dinheiro"]):
            return None
        previa = self.ctx.turnos.conferencia_fechamento(turno_id, self.ctx.operador_id, valor_gaveta)
        lancado = {l["tipo_id"]: l["esperado_cent"] for l in previa["linhas"]}
        return {f["tipo_id"]: valor_gaveta if f["dinheiro"] else lancado[f["tipo_id"]] for f in formas}

    def _justificar_diferenca(self, turno_id: int, declaracao: dict[int, int] | None, valor_gaveta: int) -> str | None:
        """Sem diferença: texto vazio. Com diferença na gaveta (sobra ou falta) o fechamento só segue com o motivo escrito; a
        diferença só é mostrada depois de o operador declarar a gaveta. None = desistiu (o turno continua aberto)."""
        previa = self.ctx.turnos.conferencia_fechamento(turno_id, self.ctx.operador_id, valor_gaveta,
                                                        informados_por_forma=declaracao)
        if not previa["tem_diferenca"]:
            return ""
        diferenca = previa["gaveta"]["diferenca_cent"]
        quadro = "SOBRA" if diferenca > 0 else "FALTA"
        pergunta = (f"A gaveta tem {quadro} de {fmt.fmt_brl(abs(diferenca))}.\n"
                    "Escreva o motivo para concluir (ou cancele e conte de novo):")
        while True:
            texto = self.dialogos.pedir_texto("Diferença no caixa", pergunta)
            if texto is None:
                return None
            if texto.strip():
                return texto.strip()
            self.dialogos.aviso("Diferença no caixa", "Informe o motivo da diferença para concluir.")

    def _pedir_valor_da_gaveta(self, titulo: str = "Troca de turno",
                               rotulo: str = "Digite o valor encontrado na gaveta (+ cheques/tickets):") -> int | None:
        """O valor contado na gaveta (+ cheques/tickets), em centavos; pergunta de novo se digitou algo inválido. None = desistiu.
        O rótulo não traz o valor esperado: a contagem é cega."""
        while True:
            texto = self.dialogos.pedir_texto(titulo, rotulo, padrao="0,00")
            if texto is None:
                return None
            try:
                return ler_dinheiro(texto, permitir_zero=True)
            except ValueError as e:
                self.dialogos.aviso("Troca de turno", str(e))

    def _avisos_turno(self) -> str:
        aviso = ""
        abertas = self.ctx.turnos.posicoes_abertas()
        if abertas:
            nomes = ", ".join(p["nome"] for p in abertas[:6]) + (", ..." if len(abertas) > 6 else "")
            aviso = (f"\n\nATENÇÃO: {len(abertas)} mesa(s)/comanda(s) aberta(s), "
                     f"{fmt.fmt_brl(sum(p['total_cent'] for p in abertas))}:\n{nomes}.\nElas continuam abertas no próximo turno.")
        no_cliente = self.point.esperando_cliente()
        if no_cliente:
            aviso += (f"\n\nMaquininha: {fmt.fmt_brl(sum(c['valor_cent'] for c in no_cliente))} ainda esperando o cliente. Se ele pagar "
                      "depois de fechar, o cartão entra no próximo turno.")
        soltas = self.point.sem_venda()
        if soltas:
            aviso += (f"\n\nMaquininha: {fmt.fmt_brl(sum(c['valor_cent'] for c in soltas))} aprovados que não estão em venda nenhuma "
                      f"({len(soltas)}). Resolva em Operações > Maquininha.")
        a_pagar = self.ctx.comissoes.pendentes_por_garota() if self.ctx.comissoes.ligada() else []
        if a_pagar:
            aviso += (f"\n\nComissão das garotas a pagar: {fmt.fmt_brl(sum(p['total_cent'] for p in a_pagar))} "
                      f"({len(a_pagar)} garota(s)).\nSe vai pagar com dinheiro da gaveta, responda Não, pague "
                      "(botão Comissões) e conte o caixa de novo.")
            shows = sum(p.get("shows_quartos", 0) for p in a_pagar)
            if shows:
                aviso += f"\nAlém das comissões, há {shows} show(s) dos quartos pendentes de acerto."
        return aviso

    def _documento_fechamento(self, res: dict) -> None:
        """Ao trocar o turno o fechamento sai sozinho na impressora (as vias configuradas, com a assinatura do caixa e do
        gerente) e o resumo aparece na tela. Erro aqui não desfaz o turno já fechado."""
        vias = 0
        try:
            if self.ctx.banco.cfg_bool("imprimir_fechamento_ao_trocar", True) and not self.ctx.impressao.deve_mostrar_na_tela():
                vias = max(1, min(self.ctx.banco.cfg_int("vias_fechamento", 1), 3))
                try:
                    self.ctx.impressao.enviar(self.ctx.impressao.fechamento(res),
                                              f"fechamento_turno_{res['turno']['numero']}", tipo="fechamento", copias=vias)
                except ErroImpressao as e:
                    vias = 0
                    self.dialogos.erro("Impressão", f"O fechamento não foi impresso: {e}\nUse o botão Imprimir Fechamento.")
            self.dialogos.painel_fechamento(self.ctx, res, vias, emitir=self._emitir, mostrar=self._mostrar,
                                            avisar=self.dialogos.aviso)
        except Exception as e:  # noqa: BLE001 - o turno já está fechado
            self._registrar_falha(e)
            self.dialogos.erro("Fechamento", f"O turno foi fechado, mas o resumo não pôde ser preparado:\n{e}")

    # ========================================================= sair
    def showEvent(self, evento) -> None:
        super().showEvent(evento)
        # Cobrança que ficou na maquininha quando o programa fechou (ou a luz caiu): volta a acompanhar.
        QTimer.singleShot(1500, lambda: _vivo(self) and self.isVisible() and self.vigia_maquininha.olhar())

    def closeEvent(self, evento) -> None:
        """Sair nunca fecha o turno. Venda de balcão com itens fica aberta para continuar depois (pergunta antes);
        mesa ou comanda vazia é descartada. Durante uma gravação o fechamento é recusado."""
        if self._ocupado or self._fechando_venda:
            evento.ignore()
            return
        try:
            v = self.venda() if self.ctx.operador is not None else None
            if v and v["modalidade"] == "balcao" and self.ctx.caixa.itens(v["id"]):
                if not self.dialogos.confirmar("Sair do caixa", "Há uma venda em andamento no balcão.\n"
                                               "Sair mantém a venda aberta para continuar depois. Sair mesmo?"):
                    evento.ignore()
                    return
            else:
                self._descartar_se_vazia()
        except ErroNegocio:
            pass
        for doc in self.documentos:
            if _vivo(doc):
                doc.close()
        self.documentos = []
        if self.janela_comissoes is not None and _vivo(self.janela_comissoes):
            self.janela_comissoes.close()
        self.janela_comissoes = None
        self._cancelamento_autorizado = None
        self.vigia_maquininha.parar()
        evento.accept()
