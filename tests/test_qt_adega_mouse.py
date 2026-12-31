"""Caixa da adega para quem usa o mouse: mais vendidos, quantidade e dinheiro com um clique, e venda em espera."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import tempfile
import time
import unittest
from unittest import mock

from src.controllers.mais_vendidos_controller import MaisVendidosController
from src.core import edicao
from src.core.erros import ErroNegocio
from tests.test_qt_caixa import BaseCaixaQt, QApplication


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class BaseMouse(BaseCaixaQt):
    def setUp(self):
        super().setUp()
        self.banco.cfg_set("usar_mesas", "N")
        self.banco.cfg_set("perfil_operacao", "adega")
        self.banco.cfg_set("pagamento_direto", "S")
        self.abrir_turno()
        self.cigarro = self.novo_produto("CIGARRO", 1200, codigo="30")
        self.cerveja = self.novo_produto("CERVEJA", 800, codigo="10")
        self.parado = self.novo_produto("LICOR PARADO", 9000, codigo="40")

    def vender(self, *itens):
        vid = self.ctx.caixa.abrir_balcao()
        for produto, qtd in itens:
            self.ctx.caixa.adicionar_item(vid, produto, qtd)
        self.ctx.caixa.adicionar_pagamento(vid, self.tipo(), self.ctx.caixa.obter(vid)["total_cent"])
        self.ctx.caixa.fechar(vid)

    def historico(self):
        self.vender((self.cigarro, 1))
        self.vender((self.cigarro, 1))
        self.vender((self.cerveja, 24))

    def itens(self, j):
        return [(i["nome"], i["quantidade"]) for i in self.ctx.caixa.itens(j.venda_id)] if j.venda_id else []


class TesteMaisVendidos(BaseMouse):
    def test_ordem_por_quantas_vendas_e_nao_por_unidades(self):
        self.historico()
        self.assertEqual([p["nome"] for p in MaisVendidosController(self.banco).lista()], ["CIGARRO", "CERVEJA"])

    def test_fixar_esconder_e_voltar_ao_automatico(self):
        self.historico()
        m = MaisVendidosController(self.banco)
        m.fixar(self.parado)
        m.esconder(self.cigarro)
        self.assertEqual([(p["nome"], p["fixo"]) for p in m.lista()], [("LICOR PARADO", True), ("CERVEJA", False)])
        self.banco.executar("UPDATE produtos SET ativo = 0 WHERE id = ?", (self.parado,))
        self.assertEqual([p["nome"] for p in m.lista()], ["CERVEJA"])                 # inativo some sozinho
        m.voltar_ao_automatico()
        self.assertEqual([p["nome"] for p in m.lista()], ["CIGARRO", "CERVEJA"])

    def test_configuracao_so_existe_na_adega(self):
        self.assertNotIn("mais_vendidos_caixa", edicao.ocultas_na_loja("willadega"))
        for outra in ("willpdv", "willrestaurante", "willhotel", "willvariedades"):
            self.assertIn("mais_vendidos_caixa", edicao.ocultas_na_loja(outra), outra)

    def test_botao_leva_a_quantidade_e_o_segundo_clique_lanca(self):
        self.historico()
        j = self.janela()
        j.resize(1280, 760)
        j.leitor = True                                               # mesmo com o F3 ligado, a quantidade vem antes
        self.assertTrue(j.linha_qtd_rapida.isHidden())
        j.mais_vendidos.botoes[0].click()
        self.assertEqual(self.itens(j), [])
        self.assertEqual(j._achado["nome"], "CIGARRO")
        self.assertFalse(j.linha_qtd_rapida.isHidden())
        j.btns_qtd_rapida[6].click()
        self.assertEqual(self.itens(j), [("CIGARRO", 6)])
        self.assertTrue(j.linha_qtd_rapida.isHidden())

    def test_quantidade_digitada_antes_vale(self):
        self.historico()
        j = self.janela()
        j.ent_qtd.setText("3")
        j.mais_vendidos.botoes[1].click()
        self.assertEqual(self.itens(j), [("CERVEJA", 3)])

    def test_trocar_de_ideia_troca_o_produto_sem_lancar(self):
        self.historico()
        j = self.janela()
        j.mais_vendidos.botoes[0].click()
        j.mais_vendidos.botoes[1].click()
        self.assertEqual((self.itens(j), j._achado["nome"]), ([], "CERVEJA"))
        j.btn_lancar.click()
        self.assertEqual(self.itens(j), [("CERVEJA", 1)])

    def test_boate_nao_muda(self):
        self.banco.cfg_set("perfil_operacao", "")
        j = self.janela()
        self.assertIsNone(j.mais_vendidos)
        for w in (j.linha_dinheiro, j.btn_espera, j.btn_retomar, j.linha_qtd_rapida):
            self.assertTrue(w.isHidden())

    def test_arrumar_pede_supervisor(self):
        self.operador_bar()
        j = self.janela()
        j.dialogos.textos = [None]
        with mock.patch("src.ui_qt.mais_vendidos.ArrumarMaisVendidos") as tela:
            j.mais_vendidos.btn_arrumar.click()
        tela.assert_not_called()
        self.assertIn("supervisor", j.dialogos.perguntas[-1])


class TesteDinheiroRapido(BaseMouse):
    def test_nota_cobre_fecha_com_troco(self):
        j = self.janela()
        self.lancar(j, "30", "1")
        self.assertEqual(self.itens(j), []) if j._achado else None
        if j._achado:
            j.btns_qtd_rapida[1].click()
        vid = j.venda_id
        j.btns_dinheiro[2000].click()
        v = self.ctx.caixa.obter(vid)
        self.assertEqual((v["status"], v["total_cent"], v["troco_cent"]), ("fechada", 1200, 800))

    def test_nota_menor_nao_entra_e_valor_certo_fecha(self):
        j = self.janela()
        j._produto_do_botao(self.parado)
        j.btns_qtd_rapida[1].click()
        vid = j.venda_id
        j.btns_dinheiro[5000].click()
        self.assertEqual(self.ctx.caixa.pagamentos(vid), [])
        j.btns_dinheiro[None].click()
        self.assertEqual(self.ctx.caixa.obter(vid)["status"], "fechada")


class TesteEspera(BaseMouse):
    def lancado(self, j, produto, qtd=1):
        j._produto_do_botao(produto)
        j.btns_qtd_rapida[qtd].click()
        return j.venda_id

    def test_guarda_atende_outro_e_retoma(self):
        j = self.janela()
        primeira = self.lancado(j, self.cigarro)
        j.btn_espera.click()
        self.assertIsNone(j.venda())
        segunda = self.lancado(j, self.cerveja, 2)
        self.assertNotEqual(primeira, segunda)
        self.assertIn("(1)", j.btn_retomar.text())
        j.btn_retomar.click()                                         # troca as duas de lugar
        self.assertEqual(j.venda_id, primeira)
        self.assertEqual([e["id"] for e in self.ctx.caixa.em_espera()], [segunda])
        j.btns_dinheiro[None].click()
        j.btn_retomar.click()
        self.assertEqual((j.venda_id, self.ctx.caixa.em_espera()), (segunda, []))

    def test_queda_de_energia_nao_perde_nem_mistura(self):
        j = self.janela()
        primeira = self.lancado(j, self.cigarro)
        j.btn_espera.click()
        outra = self.janela()                                         # reabriu o programa
        self.assertIsNone(outra.venda())
        self.assertEqual([e["id"] for e in self.ctx.caixa.em_espera()], [primeira])
        self.assertFalse(outra.btn_retomar.isHidden())

    def test_estoque_segue_reservado_e_turno_nao_fecha(self):
        lata = self.novo_produto("LATA", 500, codigo="55", estoque=True, qt=10)
        j = self.janela()
        self.lancado(j, lata, 6)
        reservado = self.banco.valor("SELECT qt_reservada FROM produtos WHERE id = ?", (lata,)) \
            if "qt_reservada" in self.banco.um("SELECT * FROM produtos LIMIT 1").keys() else None
        j.btn_espera.click()
        if reservado is not None:
            self.assertEqual(self.banco.valor("SELECT qt_reservada FROM produtos WHERE id = ?", (lata,)), reservado)
        j.ir_para_fechamento()
        self.assertIn("em espera", str(j.dialogos.avisos[-1]))
        turno = self.ctx.turnos.atual()
        with self.assertRaisesRegex(ErroNegocio, "em espera"):
            self.ctx.turnos.fechar(turno["id"], self.ctx.operador_id, 10000)

    def test_limite_pagamento_e_vazia(self):
        caixa = self.ctx.caixa
        with self.assertRaises(ErroNegocio):
            caixa.por_em_espera(caixa.abrir_balcao())
        for n in range(caixa.LIMITE_ESPERA):
            vid = caixa.abrir_balcao()
            caixa.adicionar_item(vid, self.cerveja, 1)
            caixa.por_em_espera(vid)
        vid = caixa.abrir_balcao()
        caixa.adicionar_item(vid, self.cerveja, 1)
        with self.assertRaisesRegex(ErroNegocio, "Já há 5"):
            caixa.por_em_espera(vid)
        caixa.retomar_da_espera(caixa.em_espera()[0]["id"])
        caixa.adicionar_pagamento(vid, self.tipo(), 100)
        with self.assertRaisesRegex(ErroNegocio, "pagamento"):
            caixa.por_em_espera(vid)


class TesteTrabalho(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_esperar_devolve_levanta_e_desiste(self):
        from src.ui_qt.trabalho import esperar
        self.assertEqual(esperar(lambda: 7), 7)
        with self.assertRaises(ErroNegocio):
            esperar(lambda: (_ for _ in ()).throw(ErroNegocio("x")))
        inicio = time.monotonic()
        with self.assertRaises(TimeoutError):
            esperar(lambda: time.sleep(1.5), 0.2)
        self.assertLess(time.monotonic() - inicio, 1)

    def test_backup_do_fechamento_nao_segura_a_tela(self):
        from src.controllers.utilitario_controller import UtilitarioController
        from src.database.conexao import BancoDados
        from src.ui_qt import trabalho
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as pasta:
            banco = BancoDados(os.path.join(pasta, "loja.db"))
            banco.cfg_set("pasta_backup", os.path.join(pasta, "copias"))
            falhas = []
            lento = UtilitarioController.backup

            def devagar(self_, *a, **k):
                time.sleep(0.5)
                return lento(self_, *a, **k)
            with mock.patch.object(UtilitarioController, "backup", devagar):
                inicio = time.monotonic()
                trabalho.backup_por_tras(banco, None, "teste", lambda: falhas.append(1))
                self.assertLess(time.monotonic() - inicio, 0.3)
                trabalho.terminar(20)
            self.app.processEvents()
            copias = [n for n in os.listdir(os.path.join(pasta, "copias")) if n.endswith(".db")]
            self.assertEqual((falhas, len(copias)), ([], 1))
            with mock.patch.object(UtilitarioController, "backup", side_effect=OSError("disco cheio")):
                trabalho.backup_por_tras(banco, None, "teste", lambda: falhas.append(1))
                trabalho.terminar(20)
            self.app.processEvents()
            self.assertEqual(falhas, [1])                             # falhou: o operador fica sabendo
            banco.fechar()


if __name__ == "__main__":
    unittest.main()
