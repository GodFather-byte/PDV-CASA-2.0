"""Loja com milhares de produtos: as telas mostram só o começo da lista e continuam achando tudo pela busca."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication

from src.controllers.contexto import Contexto
from src.controllers.produto_controller import ProdutoController, _instante_valido
from src.ui_qt import cadastros, estoque
from src.ui_qt.tema import aplicar
from tests.base import BaseTeste


class TestLojaGrande(BaseTeste):
    @classmethod
    def setUpClass(cls):
        cls.aplicacao = QApplication.instance() or QApplication([])
        cls.aplicacao.setQuitOnLastWindowClosed(False)
        aplicar(cls.aplicacao)

    def setUp(self):
        super().setUp()
        self.ctx = Contexto(self.banco)
        self.ctx.operador = self.ctx.acesso.operador(self.operador_adm())
        self.janelas = []
        self.addCleanup(self._fechar)
        subgrupo = self.banco.valor("SELECT id FROM subgrupos ORDER BY id LIMIT 1")
        unidade = self.banco.valor("SELECT id FROM unidades ORDER BY id LIMIT 1")
        self.antes = self.banco.valor("SELECT COUNT(*) FROM produtos", padrao=0)
        with self.banco.transacao():
            for n in range(1, 26):
                self.banco.inserir("produtos", {
                    "codigo": str(900000 + n), "nome": f"ITEM GRANDE {n:03d}", "subgrupo_id": subgrupo,
                    "unidade_id": unidade, "preco_cent": 1000 + n, "controla_estoque": 1})

    def _fechar(self):
        for janela in self.janelas:
            janela.close()
            janela.deleteLater()
        self.aplicacao.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def test_consulta_do_cadastro_corta_no_banco_e_sabe_contar(self):
        total = self.antes + 25
        self.assertEqual(self.ctx.cadastros.contar("produtos"), total)
        self.assertEqual(len(self.ctx.cadastros.listar("produtos", limite=10)), 10)
        self.assertEqual(len(self.ctx.cadastros.listar("produtos")), total)
        self.assertEqual(self.ctx.cadastros.contar("produtos", "item grande 02"), 6)         # 020 a 025, sem acento/caixa
        self.assertEqual([p["nome"] for p in self.ctx.cadastros.listar("produtos", "item grande 025", limite=10)],
                         ["ITEM GRANDE 025"])

    def test_cadastro_mostra_o_comeco_e_avisa_quantos_sao(self):
        with patch.object(cadastros, "LINHAS_NA_TELA", 10):
            janela = cadastros.JanelaCadastro(self.ctx, "produtos")
            self.janelas.append(janela)
            self.assertEqual(janela.grade.rowCount(), 10)
            self.assertIn(f"{self.antes + 25} registro(s)", janela.mensagem.text())
            self.assertIn("Mostrando os 10 primeiros", janela.mensagem.text())
            janela.busca.setText("ITEM GRANDE 025")
            self.assertTrue(janela.atualizar())
            self.assertEqual(janela.grade.rowCount(), 1)                       # o que ficou fora da grade se acha na busca
            self.assertNotIn("Mostrando", janela.mensagem.text())

    def test_estoque_mostra_o_comeco_mas_guarda_a_lista_inteira(self):
        with patch.object(estoque, "LINHAS_NA_TELA", 10):
            janela = estoque.JanelaEstoque(self.ctx)
            self.janelas.append(janela)
            self.assertEqual(janela.grade.rowCount(), 10)
            self.assertGreaterEqual(len(janela.linhas), 25)                    # pedido e lista de compras usam todas
            self.assertIn("Mostrando os 10 primeiros", janela.mensagem.text())
            janela.grade.selectRow(3)
            self.assertEqual(janela.produto["id"], janela.linhas[3]["id"])     # linha da grade = mesma posição da lista
            janela.busca.setText("ITEM GRANDE 025")
            self.assertTrue(janela.atualizar())
            self.assertEqual(janela.grade.rowCount(), 1)

    def test_data_do_retrato_de_preco_continua_exigente(self):
        self.assertTrue(_instante_valido("2026-12-03 10:15:00"))
        for ruim in ("2026-12-03", "2026-12-03 10:15", "2026-2-3 10:15:00", "03/12/2026 10:15:00", "", None, 20261203):
            self.assertFalse(_instante_valido(ruim), ruim)
        self.assertIsNone(ProdutoController.ler_regra_preco({"regra_preco_json": '{"versao": 1}'}))
