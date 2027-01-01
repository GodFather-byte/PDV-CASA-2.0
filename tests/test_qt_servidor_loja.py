"""Servidor da loja nas telas: o saldo da loja no caixa, o aviso da última e a janela de ligação."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest import mock

from src.core import formatacao as fmt
from src.loja.servico import estado
from src.ui_qt.servidor_loja import DialogoServidorLoja
from tests.test_qt_adega_mouse import BaseMouse
from tests.test_qt_caixa import QApplication


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteTelasServidorLoja(BaseMouse):
    def setUp(self):
        super().setUp()
        edicao = mock.patch.dict(os.environ, {"PDV_EDICAO": "willadega"})
        edicao.start()
        self.addCleanup(edicao.stop)

    def ligar(self, aqui, la, aberto=0):
        for chave, valor in (("loja_papel", "caixa"), ("loja_senha", "ABCD-EFGH-JKMN")):
            self.banco.cfg_set(chave, valor)
        self.banco.executar("UPDATE produtos SET controla_estoque = 1, qt_atual = ? WHERE id = ?", (aqui, self.cigarro))
        self.banco.executar("INSERT INTO loja_caixas VALUES ('DOIS', 'Caixa 2', ?)", (fmt.agora(),))
        self.banco.executar("INSERT INTO loja_outros VALUES ('DOIS', 7, 'CIGARRO', '', ?, ?, ?)", (la, aberto, self.cigarro))

    def lancar(self, j):
        j.ent_codigo.setText("30")
        j.ent_codigo.returnPressed.emit()
        mostrado = j.lbl_achado.text()
        j.ent_qtd.returnPressed.emit()
        return mostrado

    def test_caixa_mostra_o_saldo_da_loja_e_avisa_a_ultima(self):
        self.ligar(1, 1)
        j = self.janela()
        with mock.patch.object(j, "avisar", wraps=j.avisar) as avisar:
            self.assertIn("2 na loja (1 aqui, 1 no Caixa 2)", self.lancar(j))
            self.assertEqual(avisar.call_args[0][0], "1 x CIGARRO lançado.")
            self.lancar(j)
        self.assertIn("É a última", avisar.call_args[0][0])
        self.assertEqual(sum(q for _n, q in self.itens(j)), 2)           # avisou e deixou lançar

    def test_sem_o_servidor_a_tela_e_a_de_sempre(self):
        self.banco.executar("UPDATE produtos SET controla_estoque = 1, qt_atual = 1 WHERE id = ?", (self.cigarro,))
        j = self.janela()
        mostrado = self.lancar(j)
        self.assertIn("estoque: 1", mostrado)
        self.assertNotIn("na loja", mostrado)

    def test_janela_cria_a_senha_salva_e_mostra_os_outros(self):
        self.ligar(1, 1)
        d = DialogoServidorLoja(self.ctx)
        self.addCleanup(d.deleteLater)
        d.btn_criar.click()
        d.papel.setCurrentIndex(d.papel.findData("servidor"))
        d.btn_salvar.click()
        self.assertEqual(self.banco.cfg("loja_papel"), "servidor")
        self.assertGreaterEqual(len(self.banco.cfg("loja_senha")), 10)
        with mock.patch.multiple(estado, papel="caixa", ok=False, texto="Não achei o servidor da loja na rede."):
            d.atualizar()
        self.assertIn("vende normal", d.situacao.text())
        self.assertIn("Caixa 2: falando agora, 1 produtos em comum", d.outros.text())
