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
        QTest.keyClick(self.j.ent_qtd, Qt.Key_Return)                # na adega a quantidade vem antes
        self.assertEqual(lista_aberta_na_pergunta, [False])
        self.assertEqual([i["produto_id"] for i in self.itens()], [self.cerveja_lata])


class TesteQuantidadeAntesNaAdega(TesteBuscaDeNovo):
    """Adega (pedido do dono em 30/12): escolher o produto, no teclado ou no mouse, leva à quantidade; só depois lança."""

    def setUp(self):
        super().setUp()
        self.ean, self.outro_ean = "7891234567895", "7899999999990"
        self.vinho = self.novo_produto("VINHO", 3000, codigo=self.ean)
        self.gin = self.novo_produto("GIN", 9000, codigo=self.outro_ean)

    def lancados(self):
        return [(i["produto_id"], i["quantidade"]) for i in self.itens()]

    def na_quantidade(self, produto):
        self.aplicacao.processEvents()
        self.assertEqual(self.itens(), [])
        self.assertFalse(self.j.lista_produtos.isVisible())
        self.assertEqual(self.j._achado["id"], produto)
        self.assertIs(self.aplicacao.focusWidget(), self.j.ent_qtd)
        self.assertEqual(self.j.ent_qtd.selectedText(), "1")

    def test_enter_na_lista_vai_para_a_quantidade_do_produto_escolhido(self):
        for leitor in (False, True):
            with self.subTest(leitor=leitor):
                self.j.leitor = leitor
                antes = len(self.itens())
                self.buscar("cerv")
                QTest.keyClick(self.j.lista_produtos, Qt.Key_Down)
                QTest.keyClick(self.j.lista_produtos, Qt.Key_Return)
                self.aplicacao.processEvents()
                self.assertEqual(len(self.itens()), antes)
                self.assertIs(self.aplicacao.focusWidget(), self.j.ent_qtd)
                QTest.keyClicks(self.j.ent_qtd, "4")
                QTest.keyClick(self.j.ent_qtd, Qt.Key_Return)          # "cerv" não é buscado de novo
                self.assertEqual(self.lancados()[-1], (self.cerveja_lata, 4))
                self.assertIs(self.aplicacao.focusWidget(), self.j.ent_codigo)

    def test_mouse_na_lista_vai_para_a_quantidade_e_o_botao_lanca(self):
        self.buscar("cerv")
        lista = self.j.lista_produtos
        ponto = lista.visualItemRect(lista.item(1)).center()
        QTest.mouseClick(lista.viewport(), Qt.LeftButton, pos=ponto)
        QTest.mouseDClick(lista.viewport(), Qt.LeftButton, pos=ponto)
        self.na_quantidade(self.cerveja_lata)
        self.j.btn_qtd_mais.click()
        self.j.btn_lancar.click()
        self.assertEqual(self.lancados(), [(self.cerveja_lata, 2)])

    def test_botao_lancar_pergunta_uma_vez_e_respeita_quantidade_ja_posta(self):
        self.j.ent_codigo.setText("10")
        self.j.btn_lancar.click()
        self.na_quantidade(self.cerveja)
        self.j.btn_lancar.click()
        self.assertEqual(self.lancados(), [(self.cerveja, 1)])
        self.j.ent_codigo.setText("20")
        self.j.ent_qtd.setText("5")
        self.j.btn_lancar.click()
        self.assertEqual(self.lancados()[-1], (self.refri, 5))

    def test_modo_leitor_lanca_direto_so_o_codigo_de_barras(self):
        self.j.leitor = True
        self.buscar(self.ean)
        self.assertEqual(self.lancados(), [(self.vinho, 1)])
        self.buscar("10")
        self.assertEqual(len(self.itens()), 1)
        QTest.keyClicks(self.j.ent_qtd, "3")
        QTest.keyClick(self.j.ent_qtd, Qt.Key_Return)
        self.assertEqual(self.lancados()[-1], (self.cerveja, 3))     # antes o modo leitor trocava por 1

    def test_leitor_passado_na_quantidade_nao_vira_quantidade(self):
        self.buscar(self.ean)
        self.na_quantidade(self.vinho)
        QTest.keyClicks(self.j.ent_qtd, self.outro_ean)
        QTest.keyClick(self.j.ent_qtd, Qt.Key_Return)
        self.assertEqual(self.lancados(), [(self.vinho, 1)])
        self.assertEqual(self.j._achado["id"], self.gin)
        QTest.keyClicks(self.j.ent_qtd, "3" + self.ean)              # digitou 3 e já passou o próximo
        QTest.keyClick(self.j.ent_qtd, Qt.Key_Return)
        self.assertEqual(self.lancados(), [(self.vinho, 1), (self.gin, 3)])
        QTest.keyClicks(self.j.ent_qtd, "7890000000001")             # não cadastrado: não lança nada
        QTest.keyClick(self.j.ent_qtd, Qt.Key_Return)
        self.assertEqual(len(self.itens()), 2)
        self.assertIn("não está cadastrado", self.j.lbl_status.text())
        self.assertEqual(self.j.ent_qtd.text(), "1")

    def test_seis_asterisco_continua_direto(self):
        self.buscar("6*10")
        self.assertEqual(self.lancados(), [(self.cerveja, 6)])

    def test_boate_continua_como_era(self):
        self.banco.cfg_set("perfil_operacao", "boate")
        self.j = self.janela()
        self.j.ent_codigo.setText("cerv")
        self.j.lancar_item()
        self.j.lista_produtos.itemActivated.emit(self.j.lista_produtos.item(0))
        self.assertEqual(len(self.itens()), 1)


for _nome in [n for n in dir(TesteBuscaDeNovo) if n.startswith("test_")]:
    if _nome not in TesteQuantidadeAntesNaAdega.__dict__:
        setattr(TesteQuantidadeAntesNaAdega, _nome, None)            # já rodam na classe delas
