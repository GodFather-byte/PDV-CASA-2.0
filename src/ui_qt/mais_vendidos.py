"""Painel dos mais vendidos no caixa da adega (quem usa o mouse não digita) e a janela em que o dono arruma os botões."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QPushButton, QSizePolicy, QVBoxLayout)

from src.controllers.mais_vendidos_controller import LIMITE, MaisVendidosController
from src.controllers.produto_controller import ProdutoController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio

COLUNAS = 2


class PainelMaisVendidos(QFrame):
    escolhido = Signal(int)
    arrumar = Signal()
    LARGURA = 268

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMaximumWidth(self.LARGURA)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Expanding)
        fora = QVBoxLayout(self)
        fora.setSizeConstraint(QVBoxLayout.SizeConstraint.SetNoConstraint)
        fora.setContentsMargins(8, 8, 8, 8)
        fora.setSpacing(5)
        topo = QHBoxLayout()
        titulo = QLabel("Mais vendidos")
        titulo.setObjectName("titulo")
        topo.addWidget(titulo, 1)
        self.btn_arrumar = QPushButton("Arrumar")
        self.btn_arrumar.setFocusPolicy(Qt.NoFocus)
        self.btn_arrumar.setToolTip("Fixar ou esconder produtos (pede supervisor ou ADM)")
        self.btn_arrumar.clicked.connect(self.arrumar)
        topo.addWidget(self.btn_arrumar)
        fora.addLayout(topo)
        self.lbl_vazio = QLabel("Os botões aparecem sozinhos depois das primeiras vendas. Para já escolher os seus, "
                                "use Arrumar.")
        self.lbl_vazio.setObjectName("mudo")
        self.lbl_vazio.setWordWrap(True)
        fora.addWidget(self.lbl_vazio)
        self.grade = QGridLayout()
        self.grade.setSpacing(4)
        fora.addLayout(self.grade, 1)
        self.botoes: list[QPushButton] = []
        for n in range(LIMITE):
            b = QPushButton()
            b.setFocusPolicy(Qt.NoFocus)             # o cursor continua no campo: teclado e leitor seguem valendo
            b.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
            b.setMinimumHeight(30)
            b.setStyleSheet("font-size: 9pt; padding: 1px 3px;")
            b.clicked.connect(lambda _=False, i=n: self._clicado(i))
            b.hide()
            self.grade.addWidget(b, n // COLUNAS, n % COLUNAS)
            self.botoes.append(b)
        self.produtos: list[dict] = []

    def sizeHint(self) -> QSize:
        return QSize(self.LARGURA, 400)

    def minimumSizeHint(self) -> QSize:
        """Não aumenta a janela mínima do caixa: em tela estreita quem some é este painel, não o pagamento."""
        return QSize(0, 0)

    def _clicado(self, n: int) -> None:
        if n < len(self.produtos):
            self.escolhido.emit(int(self.produtos[n]["id"]))

    def mostrar(self, produtos: list[dict], bandeira=None) -> None:
        self.produtos = produtos[:LIMITE]
        self.lbl_vazio.setVisible(not self.produtos)
        largura = (self.LARGURA - 40) // COLUNAS
        for n, b in enumerate(self.botoes):
            b.setVisible(n < len(self.produtos))
            if n >= len(self.produtos):
                continue
            p = self.produtos[n]
            preco = fmt.fmt_brl(ProdutoController.regra_preco_vigente(p, bandeira=bandeira)["preco_cent"])
            nome = b.fontMetrics().elidedText(str(p["nome"]).replace("&", "&&"), Qt.ElideRight, largura)
            b.setText(f"{nome}\n{preco}")
            b.setToolTip(f"{p['nome']} · {preco}" + (" · fixado" if p.get("fixo") else ""))
            b.setAccessibleName(f"{p['nome']} {preco}")


class ArrumarMaisVendidos(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.regra = MaisVendidosController(ctx.banco, ctx.operador_id)
        self.setWindowTitle("Arrumar os botões dos mais vendidos")
        self.resize(620, 520)
        coluna = QVBoxLayout(self)
        aviso = QLabel("Os fixados ficam sempre no começo. O resto se completa sozinho com o que a loja mais vendeu nos "
                       "últimos 30 dias.")
        aviso.setWordWrap(True)
        coluna.addWidget(aviso)
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Procurar produto para fixar (nome ou código)")
        self.busca.returnPressed.connect(self.procurar)
        coluna.addWidget(self.busca)
        self.achados = QListWidget()
        self.achados.setMaximumHeight(130)
        self.achados.itemActivated.connect(lambda _i: self._agir(self.achados, self.regra.fixar))
        coluna.addWidget(self.achados)
        self.btn_fixar_achado = QPushButton("Fixar o produto escolhido acima")
        self.btn_fixar_achado.clicked.connect(lambda: self._agir(self.achados, self.regra.fixar))
        coluna.addWidget(self.btn_fixar_achado)
        coluna.addWidget(QLabel("Botões de agora:"))
        self.atuais = QListWidget()
        coluna.addWidget(self.atuais, 1)
        linha = QHBoxLayout()
        for titulo, acao in (("Fixar", self.regra.fixar), ("Deixar de fixar", self.regra.soltar),
                             ("Esconder", self.regra.esconder)):
            b = QPushButton(titulo)
            b.clicked.connect(lambda _=False, a=acao: self._agir(self.atuais, a))
            linha.addWidget(b)
        automatico = QPushButton("Voltar tudo ao automático")
        automatico.clicked.connect(self._automatico)
        linha.addWidget(automatico)
        coluna.addLayout(linha)
        self.mensagem = QLabel("")
        coluna.addWidget(self.mensagem)
        fechar = QPushButton("Pronto")
        fechar.clicked.connect(self.accept)
        coluna.addWidget(fechar)
        for b in self.findChildren(QPushButton):
            b.setAutoDefault(False)
        self.recarregar()

    @staticmethod
    def _por(lista: QListWidget, produtos: list[dict]) -> None:
        lista.clear()
        for p in produtos:
            item = QListWidgetItem(("Fixado · " if p.get("fixo") else "") + str(p["nome"]))
            item.setData(Qt.UserRole, int(p["id"]))
            lista.addItem(item)

    def recarregar(self) -> None:
        self._por(self.atuais, self.regra.lista())

    def procurar(self) -> None:
        self._por(self.achados, self.ctx.produtos.pesquisar(self.busca.text().strip(), 30))
        self.mensagem.setText("" if self.achados.count() else "Nenhum produto encontrado.")
        self.achados.setCurrentRow(0)

    def _agir(self, lista: QListWidget, acao) -> None:
        item = lista.currentItem()
        if item is None:
            self.mensagem.setText("Escolha um produto na lista.")
            return
        try:
            acao(item.data(Qt.UserRole))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return
        self.mensagem.setText("")
        self.recarregar()

    def _automatico(self) -> None:
        self.regra.voltar_ao_automatico()
        self.recarregar()
