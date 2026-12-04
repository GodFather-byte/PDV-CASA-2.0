"""Tabela do PDV: enche rápido mesmo já aberta na tela.

O defeito que ela evita: com coluna que se mede pelo conteúdo (`ResizeToContents`), o Qt mede de novo TODAS as colunas
automáticas, linha por linha, a cada `setItem` numa tabela visível (o `dataChanged` agenda a medição e o desenho da
célula a executa na hora). O custo cresce com o quadrado das linhas: recarregar a lista de produtos depois de salvar
um cadastro levava 12 s com 150 produtos e 99 s com 400, e o estoque com 500 linhas levava 21 s. Abrir a tela não
sofria, porque a tabela enche antes de aparecer; por isso o defeito só aparecia na loja, ao salvar.

Aqui as colunas automáticas ficam paradas enquanto a tabela enche e voltam a se medir uma vez só, quando o programa
devolve o controle para a tela (antes do próximo desenho). Toda tabela do PDV nasce desta classe: `tests/test_grade.py`
recusa `QTableWidget(` solto em `src/ui_qt`.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import QHeaderView, QTableWidget

_AUTOMATICA = QHeaderView.ResizeMode.ResizeToContents
_PARADA = QHeaderView.ResizeMode.Fixed


class Grade(QTableWidget):
    """`QTableWidget` com as colunas automáticas paradas durante o enchimento. O resto é igual."""

    _encheu = Signal()

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._enchendo = False
        self._paradas: list[int] = []
        # Na fila de eventos comuns: chega antes do pedido de desenho, então a tela já pinta com as larguras certas.
        self._encheu.connect(self.soltar_colunas, Qt.ConnectionType.QueuedConnection)

    def setItem(self, linha, coluna, item):
        if not self._enchendo and self.isVisible():        # escondida, o Qt não mede a cada célula: nada a evitar
            self._parar_colunas()
        super().setItem(linha, coluna, item)

    def setColumnCount(self, colunas):
        self.soltar_colunas()                # coluna nova nasce automática: o próximo `setItem` para todas de novo
        super().setColumnCount(colunas)

    def _parar_colunas(self) -> None:
        cabecalho = self.horizontalHeader()
        self._paradas = [i for i in range(cabecalho.count()) if cabecalho.sectionResizeMode(i) == _AUTOMATICA]
        for i in self._paradas:
            cabecalho.setSectionResizeMode(i, _PARADA)
        self._enchendo = True
        self._encheu.emit()

    @Slot()
    def soltar_colunas(self) -> None:
        """Devolve as colunas ao modo automático; o Qt mede todas uma vez. Roda sozinha quando a tela volta a
        respirar. Quem precisa do modo ou da largura das colunas antes disso (o ajuste de janela do tema) chama."""
        if not self._enchendo:
            return
        self._enchendo = False
        cabecalho = self.horizontalHeader()
        for i in self._paradas:
            # Só a coluna que continua como esta classe deixou: se a tela escolheu outro modo no meio, vale o dela.
            if i < cabecalho.count() and cabecalho.sectionResizeMode(i) == _PARADA:
                cabecalho.setSectionResizeMode(i, _AUTOMATICA)
        self._paradas = []
