"""Consultar preço (F1): passa o leitor ou digita o nome e vê quanto custa agora, sem lançar nada na venda.

"Quanto é essa?" obrigava a lançar o produto e pedir a senha para cancelar. Mostra o preço que o caixa cobraria neste momento
(com promoção e bandeira 2), o gelado, o de atacado e o saldo. Cada nova leitura troca o produto na tela.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (QDialog, QFrame, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QPushButton,
                               QVBoxLayout)

from src.core import formatacao as fmt
from src.ui_qt.tema import texto

LIMITE = 40


class JanelaConsultaPreco(QDialog):
    lancar = Signal(int)

    def __init__(self, ctx, parent=None, inicial: str = ""):
        super().__init__(parent)
        self.ctx = ctx
        self.produto: dict | None = None
        self.setWindowTitle("Consultar preço")
        self.resize(520, 420)
        geral = QVBoxLayout(self)
        geral.addWidget(texto("Consultar preço", "titulo"))
        self.busca = QLineEdit(inicial)
        self.busca.setPlaceholderText("Passe o produto no leitor ou digite o nome")
        self.busca.setAccessibleName("Produto")
        self.busca.setMinimumHeight(38)
        self.busca.returnPressed.connect(self.procurar)
        geral.addWidget(self.busca)
        self.cartao = QFrame()
        self.cartao.setObjectName("cartao")
        dentro = QVBoxLayout(self.cartao)
        dentro.setContentsMargins(16, 12, 16, 14)
        self.nome = texto("", "subtitulo")
        dentro.addWidget(self.nome)
        self.preco = texto("", "kpi_valor")
        dentro.addWidget(self.preco)
        self.detalhe = texto("", "suave")
        dentro.addWidget(self.detalhe)
        geral.addWidget(self.cartao)
        self.lista = QListWidget()
        self.lista.currentItemChanged.connect(lambda item, _antes: item and self.mostrar(item.data(Qt.ItemDataRole.UserRole)))
        self.lista.itemDoubleClicked.connect(lambda _item: self.pedir_lancamento())
        geral.addWidget(self.lista, 1)
        self.mensagem = texto("", "aviso")
        geral.addWidget(self.mensagem)
        rodape = QHBoxLayout()
        self.btn_lancar = QPushButton("Pôr na venda")
        self.btn_lancar.setToolTip("Fecha a consulta e escolhe este produto no caixa, para dizer a quantidade")
        self.btn_lancar.setAutoDefault(False)
        self.btn_lancar.clicked.connect(self.pedir_lancamento)
        rodape.addWidget(self.btn_lancar)
        rodape.addStretch(1)
        fechar = QPushButton("Fechar (Esc)")
        fechar.setAutoDefault(False)
        fechar.clicked.connect(self.reject)
        rodape.addWidget(fechar)
        geral.addLayout(rodape)
        for tecla, passo in ((Qt.Key.Key_Down, 1), (Qt.Key.Key_Up, -1)):          # as setas andam na lista sem sair do campo
            QShortcut(QKeySequence(tecla), self.busca, context=Qt.ShortcutContext.WidgetShortcut).activated.connect(
                lambda p=passo: self._andar(p))
        self.limpar()
        if inicial.strip():
            self.procurar()
        self.busca.setFocus()

    def limpar(self, recado: str = "") -> None:
        self.produto = None
        self.cartao.hide()
        self.lista.hide()
        self.btn_lancar.setEnabled(False)
        self.mensagem.setText(recado)

    def _andar(self, passo: int) -> None:
        if self.lista.isVisible() and self.lista.count():
            self.lista.setCurrentRow(min(max(self.lista.currentRow() + passo, 0), self.lista.count() - 1))

    def procurar(self) -> bool:
        procurado = self.busca.text().strip()
        self.busca.selectAll()                           # a próxima leitura escreve por cima
        if not procurado:
            self.limpar()
            return False
        direto = self.ctx.produtos.buscar_codigo(procurado)
        achados = [direto] if direto else self.ctx.produtos.pesquisar(procurado, LIMITE)
        self.lista.blockSignals(True)
        self.lista.clear()
        for p in achados:
            item = QListWidgetItem(f"{p['nome']}   {fmt.fmt_brl(self.ctx.produtos.preco_vigente(p))}")
            item.setData(Qt.ItemDataRole.UserRole, p["id"])
            self.lista.addItem(item)
        self.lista.blockSignals(False)
        if not achados:
            self.limpar(f"Nenhum produto com \u201c{procurado}\u201d.")
            return False
        self.mensagem.setText("")
        self.lista.setVisible(len(achados) > 1)
        self.lista.setCurrentRow(0)
        self.mostrar(achados[0]["id"])
        return True

    def mostrar(self, produto_id: int) -> None:
        p = self.produto = self.ctx.produtos.por_id(produto_id)
        self.cartao.show()
        self.btn_lancar.setEnabled(True)
        self.nome.setText(p["nome"])
        regra = self.ctx.produtos.regra_preco_vigente(p, bandeira=self.ctx.produtos.bandeira2())
        self.preco.setText(fmt.fmt_brl(regra["preco_cent"]))
        self.detalhe.setText("\n".join(self.linhas(p, regra)))

    def linhas(self, p: dict, regra: dict) -> list[str]:
        saida = []
        if regra["tipo"] == "promocao":
            saida.append(f"Em promoção. O preço normal é {fmt.fmt_brl(p['preco_cent'])}.")
        elif regra["tipo"] == "bandeira2":
            saida.append(f"Preço da bandeira 2. O normal é {fmt.fmt_brl(p['preco_cent'])}.")
        if (p.get("preco_gelada_cent") or 0) > 0:
            saida.append(f"Gelada: {fmt.fmt_brl(self.ctx.produtos.preco_gelada_vigente(p))}.")
        for rotulo, minimo, preco in (("", p.get("atacado_qtd"), p.get("preco_atacado_cent")),
                                      (" gelada", p.get("atacado_gelada_qtd"), p.get("preco_atacado_gelada_cent"))):
            if (minimo or 0) > 0 and (preco or 0) > 0:
                saida.append(f"A partir de {fmt.fmt_qtd_curta(minimo)}{rotulo}: {fmt.fmt_brl(preco)} cada.")
        if p["controla_estoque"]:
            saida.append(f"Em estoque: {fmt.fmt_qtd_curta(p['qt_atual'])}." if p["qt_atual"] > 0 else "Sem saldo no estoque.")
        return saida

    def pedir_lancamento(self) -> None:
        if self.produto is not None:
            self.lancar.emit(self.produto["id"])
            self.accept()
