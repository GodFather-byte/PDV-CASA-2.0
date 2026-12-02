"""Caixa: depois de buscar um produto dá para apagar e buscar outro, sem lançar e cancelar o item."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from tests.test_qt_caixa import BaseCaixaQt, QApplication

if QApplication is not None:
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest


class TesteBuscaDeNovo(BaseCaixaQt):
    def setUp(self):
        super().setUp()
        self.banco.cfg_set("usar_mesas", "N")
        self.banco.cfg_set("perfil_operacao", "adega")
        self.abrir_turno()
        self.cerveja = self.novo_produto("CERVEJA", 800, codigo="10")
        self.cerveja_lata = self.novo_produto("CERVEJA LATA", 500, codigo="12")
        self.refri = self.novo_produto("REFRIGERANTE", 600, codigo="20")
        self.j = self.janela()
        self.j.activateWindow()
        self.aplicacao.processEvents()

    def itens(self):
        return self.ctx.caixa.itens(self.j.venda_id) if self.j.venda_id else []

    def buscar(self, texto):
        self.j.ent_codigo.setFocus()
        self.j.ent_codigo.clear()
        QTest.keyClicks(self.j.ent_codigo, texto)
        QTest.keyClick(self.j.ent_codigo, Qt.Key_Return)
        self.aplicacao.processEvents()

    def test_produto_achado_letra_na_quantidade_comeca_outra_busca(self):
        self.buscar("refri")
        self.assertIsNotNone(self.j._achado)                         # achou um só: o cursor foi para a quantidade
        QTest.keyClicks(self.j.ent_qtd, "c")                         # era outro: começa a digitar o nome
        self.aplicacao.processEvents()
        self.assertIsNone(self.j._achado)
        self.assertEqual(self.j.ent_codigo.text(), "c")
        self.assertIs(self.aplicacao.focusWidget(), self.j.ent_codigo)
        QTest.keyClicks(self.j.ent_codigo, "erveja lata")
        QTest.keyClick(self.j.ent_codigo, Qt.Key_Return)
        QTest.keyClick(self.j.ent_qtd, Qt.Key_Return)
        self.assertEqual([i["produto_id"] for i in self.itens()], [self.cerveja_lata])   # nada lançado por engano

    def test_backspace_na_quantidade_vazia_volta_para_a_busca(self):
        self.buscar("refri")
        self.j.ent_qtd.clear()
        QTest.keyClick(self.j.ent_qtd, Qt.Key_Backspace)
        self.aplicacao.processEvents()
        self.assertIsNone(self.j._achado)
        self.assertEqual(self.j.ent_codigo.text(), "refri")
        self.assertEqual(self.j.ent_codigo.selectedText(), "refri")   # toda selecionada: digitar substitui
        self.assertEqual(self.itens(), [])

    def test_numero_na_quantidade_continua_sendo_quantidade(self):
        self.buscar("refri")
        QTest.keyClicks(self.j.ent_qtd, "3")
        QTest.keyClick(self.j.ent_qtd, Qt.Key_Return)
        self.assertEqual([(i["produto_id"], i["quantidade"]) for i in self.itens()], [(self.refri, 3)])

    def test_digitar_na_lista_volta_a_editar_a_busca(self):
        self.buscar("cerv")
        self.assertTrue(self.j.lista_produtos.isVisible())           # dois produtos: abriu a lista
        QTest.keyClick(self.j.lista_produtos, Qt.Key_Backspace)
        self.aplicacao.processEvents()
        self.assertFalse(self.j.lista_produtos.isVisible())
        self.assertEqual(self.j.ent_codigo.text(), "cer")
        self.buscar("cerv")
        QTest.keyClicks(self.j.lista_produtos, "a")
        self.aplicacao.processEvents()
        self.assertEqual(self.j.ent_codigo.text(), "cerva")
        self.assertIs(self.aplicacao.focusWidget(), self.j.ent_codigo)
        self.assertEqual(self.itens(), [])

    def test_esc_desiste_do_produto_achado(self):
        self.buscar("refri")
        QTest.keyClick(self.j.ent_qtd, Qt.Key_Escape)
        self.aplicacao.processEvents()
        self.assertIsNone(self.j._achado)
        self.assertEqual(self.itens(), [])

    def test_lista_fecha_antes_da_pergunta_do_lancamento(self):
        """A lista é um popup que prende o teclado: se ficasse aberta, a pergunta (gelada/natural, partes, senha) abria
        por baixo dela sem receber as teclas, e o caixa parecia travado."""
        self.banco.executar("UPDATE produtos SET preco_gelada_cent = 900 WHERE id = ?", (self.cerveja_lata,))
        lista_aberta_na_pergunta = []
        escolher = self.j.dialogos.escolher

        def escolher_conferindo(titulo, rotulo, opcoes):
            lista_aberta_na_pergunta.append(self.j.lista_produtos.isVisible())
            return escolher(titulo, rotulo, opcoes)

        self.j.dialogos.escolher = escolher_conferindo
        self.j.dialogos.escolhas = ["gelada"]
        self.buscar("cerv")
        self.assertTrue(self.j.lista_produtos.isVisible())
        self.j.lista_produtos.setCurrentRow(1)                       # CERVEJA LATA (ordem por nome)
        QTest.keyClick(self.j.lista_produtos, Qt.Key_Return)
        self.aplicacao.processEvents()
        self.assertEqual(lista_aberta_na_pergunta, [False])
        self.assertEqual([i["produto_id"] for i in self.itens()], [self.cerveja_lata])
