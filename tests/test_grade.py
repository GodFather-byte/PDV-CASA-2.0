"""Tabela que enche rápido já aberta na tela (`src/ui_qt/grade.py`).

O Qt mede todas as colunas automáticas a cada célula gravada numa tabela visível; a `Grade` para as colunas enquanto
enche e mede uma vez no fim. Os testes contam as medições (cada uma passa pelo `sizeHint` do desenhista da célula),
em vez de cronometrar: o número não depende da máquina."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import re
import unittest
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import (
    QApplication, QHeaderView, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from src.controllers.contexto import Contexto
from src.ui_qt import cadastros, estoque, tema
from src.ui_qt.grade import Grade
from tests.base import BaseTeste

AUTOMATICA = QHeaderView.ResizeMode.ResizeToContents
PARADA = QHeaderView.ResizeMode.Fixed
LINHAS, COLUNAS = 40, 6
UMA_MEDICAO = LINHAS * COLUNAS            # medir todas as colunas uma vez: um `sizeHint` por célula


class _Conta(QStyledItemDelegate):
    """Desenhista de célula que conta quantas vezes o Qt perguntou o tamanho de uma célula."""

    def __init__(self, pai):
        super().__init__(pai)
        self.medidas = 0

    def sizeHint(self, opcao, indice):
        self.medidas += 1
        return super().sizeHint(opcao, indice)


def _encher(tabela, texto="valor", linhas=LINHAS, colunas=COLUNAS):
    tabela.setRowCount(linhas)
    for linha in range(linhas):
        for coluna in range(colunas):
            tabela.setItem(linha, coluna, QTableWidgetItem(f"{texto} {linha} {coluna}"))


def _modos(tabela):
    cabecalho = tabela.horizontalHeader()
    return [cabecalho.sectionResizeMode(i) for i in range(cabecalho.count())]


class _ComJanelas(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.aplicacao = QApplication.instance() or QApplication([])
        cls.aplicacao.setQuitOnLastWindowClosed(False)
        tema.aplicar(cls.aplicacao)

    def setUp(self):
        super().setUp()
        self.janelas = []
        self.addCleanup(self._fechar)

    def _fechar(self):
        for janela in self.janelas:
            janela.close()
            janela.deleteLater()
        self.aplicacao.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def _mostrar(self, janela):
        self.janelas.append(janela)
        janela.show()
        self.aplicacao.processEvents()
        return janela

    def _tabela(self, classe, aberta=True):
        """Tabela com todas as colunas automáticas, já cheia; `aberta` a põe na tela como numa janela do PDV."""
        janela = QWidget()
        janela.resize(900, 500)
        tabela = classe(0, COLUNAS)
        tabela.horizontalHeader().setSectionResizeMode(AUTOMATICA)
        QVBoxLayout(janela).addWidget(tabela)
        conta = _Conta(tabela)
        tabela.setItemDelegate(conta)
        _encher(tabela)
        if aberta:
            self._mostrar(janela)
        else:
            self.janelas.append(janela)
        conta.medidas = 0
        return tabela, conta


class TestGrade(_ComJanelas):
    def test_recarregar_tabela_aberta_mede_as_colunas_uma_vez_e_nao_a_cada_celula(self):
        tabela, conta = self._tabela(Grade)
        _encher(tabela, "outro")
        self.aplicacao.processEvents()
        self.assertGreater(conta.medidas, 0)                       # mediu: as larguras acompanham o conteúdo novo
        self.assertLessEqual(conta.medidas, 3 * UMA_MEDICAO)

    def test_o_defeito_que_a_grade_evita_existe_na_tabela_comum_do_qt(self):
        """Controle do teste de cima. Se falhar depois de trocar a versão do Qt, o Qt deixou de medir a cada célula
        e a `Grade` pode ser revista; enquanto passar, tabela nova do PDV tem de nascer de `Grade`."""
        tabela, conta = self._tabela(QTableWidget)
        _encher(tabela, "outro")
        self.aplicacao.processEvents()
        self.assertGreater(conta.medidas, 30 * UMA_MEDICAO)

    def test_colunas_param_durante_o_enchimento_e_voltam_a_acompanhar_o_conteudo(self):
        tabela, _ = self._tabela(Grade)
        largura = tabela.columnWidth(1)
        tabela.setItem(0, 1, QTableWidgetItem("UM NOME DE PRODUTO BEM MAIS COMPRIDO QUE TODOS OS OUTROS DA LISTA"))
        self.assertEqual(set(_modos(tabela)), {PARADA})
        self.assertEqual(tabela.columnWidth(1), largura)           # parada: não mediu ainda
        self.aplicacao.processEvents()
        self.assertEqual(set(_modos(tabela)), {AUTOMATICA})
        self.assertGreater(tabela.columnWidth(1), largura)

    def test_soltar_colunas_mede_na_hora_sem_esperar_a_tela(self):
        tabela, _ = self._tabela(Grade)
        largura = tabela.columnWidth(2)
        tabela.setItem(3, 2, QTableWidgetItem("TEXTO LARGO O BASTANTE PARA A COLUNA PRECISAR CRESCER BASTANTE"))
        tabela.soltar_colunas()
        self.assertEqual(set(_modos(tabela)), {AUTOMATICA})
        self.assertGreater(tabela.columnWidth(2), largura)         # pedir a largura já faz o Qt medir
        tabela.soltar_colunas()                                    # de novo não faz nada
        self.assertEqual(set(_modos(tabela)), {AUTOMATICA})

    def test_coluna_elastica_e_a_que_a_tela_mudou_no_meio_ficam_como_a_tela_quis(self):
        tabela, _ = self._tabela(Grade)
        cabecalho = tabela.horizontalHeader()
        cabecalho.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.aplicacao.processEvents()
        tabela.setItem(0, 3, QTableWidgetItem("x"))
        self.assertEqual(cabecalho.sectionResizeMode(0), QHeaderView.ResizeMode.Stretch)       # só para a automática
        cabecalho.setSectionResizeMode(4, QHeaderView.ResizeMode.Interactive)                  # a tela decidiu no meio
        self.aplicacao.processEvents()
        self.assertEqual(_modos(tabela), [QHeaderView.ResizeMode.Stretch, AUTOMATICA, AUTOMATICA, AUTOMATICA,
                                          QHeaderView.ResizeMode.Interactive, AUTOMATICA])

    def test_tabela_escondida_enche_como_sempre(self):
        tabela, conta = self._tabela(Grade, aberta=False)
        tabela.setItem(0, 0, QTableWidgetItem("x"))
        self.assertEqual(set(_modos(tabela)), {AUTOMATICA})        # o Qt não mede a cada célula escondida: nada a parar
        _encher(tabela, "outro")
        self.assertLessEqual(conta.medidas, 3 * UMA_MEDICAO)

    def test_trocar_o_numero_de_colunas_no_meio_do_enchimento(self):
        tabela, conta = self._tabela(Grade)
        tabela.setItem(0, 0, QTableWidgetItem("x"))
        tabela.setColumnCount(COLUNAS + 2)                         # relatório que troca as colunas a cada consulta
        self.assertEqual(set(_modos(tabela)), {AUTOMATICA})
        conta.medidas = 0
        _encher(tabela, "outro", colunas=COLUNAS + 2)
        self.assertEqual(set(_modos(tabela)), {PARADA})            # as colunas novas também pararam
        self.aplicacao.processEvents()
        self.assertEqual(set(_modos(tabela)), {AUTOMATICA})
        self.assertLessEqual(conta.medidas, 3 * LINHAS * (COLUNAS + 2))

    def test_ajuste_de_janela_do_tema_decide_pelo_modo_de_verdade(self):
        tabela, _ = self._tabela(Grade)
        tabela.setItem(0, 0, QTableWidgetItem("x"))
        self.assertEqual(set(_modos(tabela)), {PARADA})
        tema.ajustar_tabelas(tabela.window())
        self.assertEqual(set(_modos(tabela)), {AUTOMATICA})

    def test_toda_tabela_do_pdv_nasce_de_grade(self):
        soltas = []
        for arquivo in sorted((Path(__file__).resolve().parent.parent / "src").rglob("*.py")):
            if arquivo.name == "grade.py":
                continue
            for numero, linha in enumerate(arquivo.read_text(encoding="utf-8").splitlines(), 1):
                if re.search(r"\bQTableWidget\(", linha):
                    soltas.append(f"{arquivo.name}:{numero}")
        self.assertEqual(soltas, [], "Use Grade (src/ui_qt/grade.py) no lugar de QTableWidget: a tabela comum do Qt "
                                     "trava ao recarregar aberta na tela.")


class TestTelasRecarregam(_ComJanelas, BaseTeste):
    """As duas telas que travavam na loja: salvar um produto com a lista aberta e mexer no estoque."""

    def setUp(self):
        super().setUp()
        self.ctx = Contexto(self.banco)
        self.ctx.operador = self.ctx.acesso.operador(self.operador_adm())
        subgrupo = self.banco.valor("SELECT id FROM subgrupos ORDER BY id LIMIT 1")
        unidade = self.banco.valor("SELECT id FROM unidades ORDER BY id LIMIT 1")
        with self.banco.transacao():
            for n in range(1, 41):
                self.banco.inserir("produtos", {
                    "codigo": str(910000 + n), "nome": f"CERVEJA LATA {n:03d} 350ML", "subgrupo_id": subgrupo,
                    "unidade_id": unidade, "preco_cent": 500 + n, "controla_estoque": 1})

    def _recarregar_contando(self, janela):
        self._mostrar(janela)
        self.assertTrue(janela.grade.isVisible())
        conta = _Conta(janela.grade)
        janela.grade.setItemDelegate(conta)
        self.aplicacao.processEvents()
        conta.medidas = 0
        janela.atualizar()
        self.aplicacao.processEvents()
        return conta.medidas, janela.grade.rowCount() * janela.grade.columnCount()

    def test_lista_de_produtos_recarrega_sem_medir_a_cada_celula(self):
        medidas, celulas = self._recarregar_contando(cadastros.JanelaCadastro(self.ctx, "produtos"))
        self.assertGreaterEqual(celulas, 40 * 10)
        self.assertLessEqual(medidas, 3 * celulas)

    def test_estoque_recarrega_sem_medir_a_cada_celula(self):
        medidas, celulas = self._recarregar_contando(estoque.JanelaEstoque(self.ctx))
        self.assertGreaterEqual(celulas, 40 * 10)
        self.assertLessEqual(medidas, 3 * celulas)


if __name__ == "__main__":
    unittest.main()
