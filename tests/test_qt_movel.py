"""A venda do celular na tela do caixa: o botão aparece sozinho, o caixa recebe, e o turno não troca com ela na fila."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest import mock

from src.movel.vendas import VendasMovel
from src.ui_qt.movel import DialogoMovel
from tests.test_qt_adega_mouse import BaseMouse
from tests.test_qt_caixa import QApplication
from tests.test_totem import ProvedorFalso


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteCaixaRecebeDoCelular(BaseMouse):
    def setUp(self):
        super().setUp()
        edicao = mock.patch.dict(os.environ, {"PDV_EDICAO": "willadega"})
        edicao.start()
        self.addCleanup(edicao.stop)
        self.movel = VendasMovel(self.banco, self.ctx.operador_id, ProvedorFalso())

    def mandar(self, n=1, produto=None):
        r = self.movel.vender({"chave": f"aparelho-na-tela-{n}", "destino": "caixa", "cliente": "Ana",
                               "itens": [{"produto_id": produto or self.cigarro, "quantidade": 2}]})
        return self.banco.valor("SELECT venda_id FROM movel_vendas WHERE id = ?", (r["id"],))

    def test_botao_aparece_avisa_e_traz_a_venda(self):
        j = self.janela()
        self.assertTrue(j.btn_celular.isHidden())
        vid = self.mandar()
        j._timer_celular.timeout.emit()
        self.assertFalse(j.btn_celular.isHidden())
        self.assertEqual(j.btn_celular.text(), "Do celular (1)")
        self.assertIsNone(j.venda())                                # não entra sozinha no meio do atendimento
        j.btn_celular.click()
        self.assertEqual(j.venda()["id"], vid)
        self.assertEqual(self.itens(j), [("CIGARRO", 2)])
        self.assertTrue(j.btn_celular.isHidden())

    def test_venda_na_tela_troca_de_lugar_e_nao_se_mistura(self):
        j = self.janela()
        aqui = self.ctx.caixa.abrir_balcao()
        self.ctx.caixa.adicionar_item(aqui, self.cerveja, 1)
        j.venda_id = aqui
        j.recarregar()
        vid = self.mandar()
        j._mostrar_do_celular()
        j.btn_celular.click()
        self.assertEqual(j.venda()["id"], vid)
        self.assertEqual([e["id"] for e in self.ctx.caixa.em_espera()], [aqui])

    def test_duas_na_fila_pergunta_qual(self):
        j = self.janela()
        self.mandar(1)
        segunda = self.mandar(2, self.cerveja)
        j._mostrar_do_celular()
        with mock.patch.object(j.dialogos, "escolher", return_value=segunda) as escolher:
            j.btn_celular.click()
        self.assertEqual(len(escolher.call_args[0][2]), 2)
        self.assertEqual(j.venda()["id"], segunda)

    def test_janela_de_configuracao_liga_e_mostra_o_qr(self):
        d = DialogoMovel(self.ctx)
        self.addCleanup(d.deleteLater)
        self.assertTrue(d.qr.pixmap().isNull())
        self.assertIn("Mercado Pago", d.pix.text())
        d.ativo.setChecked(True)
        d.btn_salvar.click()
        self.assertTrue(self.banco.cfg_bool("movel_ativo"))
        self.assertFalse(d.qr.pixmap().isNull())
        self.assertIn(":8768/vender/", d.endereco.text())
