"""Tela do caixa com a cozinha: balcão que cobra antes só manda o pedido para a impressora da cozinha depois de pago."""
from unittest import mock

from src.controllers.cadastro_controller import CadastroController
from src.controllers.impressao_controller import ImpressaoController
from src.ui_qt.fechamento_turno import dados_financeiros
from tests.test_qt_caixa import BaseCaixaQt


class TesteCozinhaNoCaixaQt(BaseCaixaQt):
    def setUp(self):
        super().setUp()
        self.turno = self.abrir_turno()
        self.skol = self.novo_produto("SKOL", 800, codigo="10", estoque=True, qt=10)
        cad = CadastroController(self.banco)
        grupo = cad.salvar("grupos", {"nome": "LANCHES"})
        sub = cad.salvar("subgrupos", {"nome": "HAMBURGUER", "grupo_id": grupo, "impressora_remota": "S"})
        self.burger = self.novo_produto("X-BURGER", 2500, codigo="33")
        self.banco.executar("UPDATE produtos SET subgrupo_id = ? WHERE id = ?", (sub, self.burger))
        envio = mock.patch.object(ImpressaoController, "enviar_remoto", autospec=True)
        self.enviados = envio.start()
        self.addCleanup(envio.stop)

    def textos(self):
        return [chamada.args[1] for chamada in self.enviados.call_args_list]

    def pagar_e_fechar(self, j, valor):
        self.forma(j, "Dinheiro")
        j.ent_valor.setText(valor)
        j.btn_receber.click()
        j.btn_fechar_venda.click()

    def test_sem_a_opcao_o_pedido_sai_ao_lancar_como_sempre(self):
        j = self.janela()
        self.lancar(j, "33")
        self.assertEqual(len(self.textos()), 1)
        self.assertIn("1 x X-BURGER", self.textos()[0])
        self.lancar(j, "10")
        self.pagar_e_fechar(j, "33")
        self.assertEqual(len(self.textos()), 1)                          # fechar não manda de novo

    def test_balcao_que_cobra_antes_so_manda_depois_de_pago_num_papel_so(self):
        self.banco.cfg_set("cozinha_ao_pagar", "S")
        j = self.janela()
        self.lancar(j, "33")
        self.lancar(j, "33")
        self.lancar(j, "10")
        self.assertEqual(self.textos(), [])                              # ninguém prepara lanche que não foi pago
        venda_id = j.venda_id
        self.pagar_e_fechar(j, "58")
        cupom = self.ctx.caixa.obter(venda_id)["cupom"]
        self.assertIsNotNone(cupom)
        self.assertEqual(len(self.textos()), 1)
        self.assertIn(f"cupom {cupom} (pago)", self.textos()[0])
        self.assertIn("2 x X-BURGER", self.textos()[0])
        self.assertNotIn("SKOL", self.textos()[0])                       # o que é da adega não sobe

    def test_no_recebimento_direto_da_adega_o_papel_sobe_quando_a_conta_fecha_sozinha(self):
        self.banco.cfg_set("cozinha_ao_pagar", "S")
        self.banco.cfg_set("pagamento_direto", "S")                      # como o Will Adega trabalha: pagou, fechou
        j = self.janela()
        self.lancar(j, "33")
        self.lancar(j, "10")
        venda_id = j.venda_id
        self.forma(j, "Dinheiro")
        j.ent_valor.setText("50")
        j.btn_receber.click()                                            # paga com R$ 50,00: fecha e mostra o troco
        self.assertIsNone(j.venda_id)
        venda = self.ctx.caixa.obter(venda_id)
        self.assertEqual(venda["status"], "fechada")
        papel, = self.textos()
        self.assertIn(f"cupom {venda['cupom']} (pago)", papel)
        self.assertIn("1 x X-BURGER", papel)

    def test_lanche_e_porcao_de_subgrupos_diferentes_sobem_juntos_num_papel(self):
        cad = CadastroController(self.banco)
        grupo = cad.salvar("grupos", {"nome": "PORCOES"})
        sub = cad.salvar("subgrupos", {"nome": "PETISCOS", "grupo_id": grupo, "impressora_remota": "S"})
        fritas = self.novo_produto("PORCAO DE FRITAS", 3000, codigo="34")
        self.banco.executar("UPDATE produtos SET subgrupo_id = ? WHERE id = ?", (sub, fritas))
        self.banco.cfg_set("cozinha_ao_pagar", "S")
        j = self.janela()
        self.lancar(j, "33")
        self.lancar(j, "34")
        self.pagar_e_fechar(j, "55")
        papel, = self.textos()                                           # a mesma impressora: um papel com os dois
        for trecho in ("HAMBURGUER:", "1 x X-BURGER", "PETISCOS:", "1 x PORCAO DE FRITAS", "(pago)"):
            self.assertIn(trecho, papel)

    def test_venda_do_balcao_cancelada_antes_de_pagar_nao_chega_na_cozinha(self):
        self.banco.cfg_set("cozinha_ao_pagar", "S")
        j = self.janela()
        self.lancar(j, "33")
        self.ctx.caixa.cancelar_venda(j.venda_id, "desistiu")
        self.assertEqual(self.textos(), [])

    def test_mesa_continua_saindo_ao_lancar_mesmo_com_a_opcao(self):
        self.banco.cfg_set("cozinha_ao_pagar", "S")
        j = self.janela()
        mesa, _ = self.ctx.caixa.abrir_mesa(4)
        j.venda_id = mesa
        self.lancar(j, "33")
        self.assertEqual(len(self.textos()), 1)
        self.assertNotIn("pago", self.textos()[0])

    def test_tela_do_fechamento_mostra_cozinha_e_o_setor_principal_embaixo_da_venda(self):
        j = self.janela()
        self.lancar(j, "33")
        self.lancar(j, "10")
        self.pagar_e_fechar(j, "33")
        resumo = self.ctx.turnos.resumo(self.turno)
        linhas = [(rotulo, valor) for rotulo, valor, _ in dados_financeiros(self.ctx, resumo)]
        posicao = linhas.index(("Venda (+)", "33,00"))
        self.assertEqual(linhas[posicao + 1:posicao + 3], [("  Cozinha", "25,00"), ("  Bar", "8,00")])
