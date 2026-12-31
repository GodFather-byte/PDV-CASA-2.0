"""Motivo do cancelamento com uma tecla, e o download da atualização fora da linha da tela."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog

from src.controllers.contexto import Contexto
from src.database.conexao import BancoDados
from src.ui_qt import atualizacoes
from src.ui_qt.caixa import MOTIVOS_CANCELAMENTO, MotivoRapido
from tests.base import BaseTeste


class TesteMotivoRapido(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.dlg = MotivoRapido(None, "Cancela item", "Motivo:")
        self.dlg.show()
        self.addCleanup(self.dlg.deleteLater)

    def test_uma_tecla_escolhe(self):
        QTest.keyClick(self.dlg.campo, Qt.Key_2)
        self.assertEqual((self.dlg.result(), self.dlg.motivo), (QDialog.Accepted, MOTIVOS_CANCELAMENTO[1]))

    def test_tecla_presa_nao_escolhe(self):
        self.app.sendEvent(self.dlg.campo, QKeyEvent(QEvent.KeyPress, Qt.Key_1, Qt.NoModifier, "1", True))
        self.assertEqual((self.dlg.result(), self.dlg.motivo, self.dlg.campo.text()), (QDialog.Rejected, "", ""))

    def test_texto_livre_aceita_numero_depois_da_letra_e_vazio_nao_passa(self):
        QTest.keyClick(self.dlg.campo, Qt.Key_Return)
        self.assertTrue(self.dlg.isVisible())
        QTest.keyClicks(self.dlg.campo, "mesa 2")
        QTest.keyClick(self.dlg.campo, Qt.Key_Return)
        self.assertEqual(self.dlg.motivo, "mesa 2")

    def test_esc_desiste(self):
        QTest.keyClick(self.dlg.campo, Qt.Key_Escape)
        self.assertEqual((self.dlg.result(), self.dlg.motivo), (QDialog.Rejected, ""))


class TesteAtualizacaoSemCongelar(BaseTeste):
    def test_download_roda_fora_da_tela_e_o_segundo_clique_nao_repete(self):
        app = QApplication.instance() or QApplication([])
        pasta = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(pasta.cleanup)
        banco = BancoDados(os.path.join(pasta.name, "loja.db"))          # em arquivo, como no caixa de verdade
        self.addCleanup(banco.fechar)
        ctx = Contexto(banco)
        ctx.operador = ctx.acesso.operador(banco.valor("SELECT id FROM operadores WHERE nome = 'ADM'"))
        janela = atualizacoes.JanelaAtualizacoes(ctx)
        self.addCleanup(janela.deleteLater)
        solta, usados = threading.Event(), []

        def demora(outro):
            usados.append((threading.current_thread() is threading.main_thread(), outro is ctx.banco))
            solta.wait(5)
            return {"acao": "esperar", "versao": "9.9.9", "motivo": "há venda aberta"}

        with mock.patch.object(atualizacoes, "instalar_agora", side_effect=demora), \
                mock.patch("src.atualizacao.cliente.caixa_ocupado", return_value=""):
            inicio = time.monotonic()
            self.assertTrue(janela.instalar_se_livre())
            self.assertLess(time.monotonic() - inicio, 1)                 # a tela não espera o download
            self.assertFalse(janela.instalar_se_livre())
            solta.set()
            limite = time.monotonic() + 5
            while not janela.btn_instalar.isEnabled() and time.monotonic() < limite:
                app.processEvents()
                time.sleep(0.01)
        self.assertEqual(usados, [(False, False)])
        self.assertIn("9.9.9 já está baixada", janela.mensagem.text())


if __name__ == "__main__":
    unittest.main()
