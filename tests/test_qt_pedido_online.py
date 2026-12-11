"""Pedido online no caixa Qt (Will Adega): o botão acende com pedido novo; aceitar vira entrega e recusar avisa a nuvem."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest import mock

from tests.test_qt_caixa import BaseCaixaQt, QApplication

if QApplication is not None:
    from src.controllers.perfil_controller import PerfilController


class TestePedidoOnlineNoCaixa(BaseCaixaQt):
    def setUp(self):
        super().setUp()
        edicao = mock.patch.dict(os.environ, {"PDV_EDICAO": "willadega"})
        edicao.start()
        self.addCleanup(edicao.stop)
        PerfilController(self.banco, self.ctx.operador_id).aplicar("adega")
        for chave, valor in (("pedido_online", "S"), ("pedido_online_whatsapp", "11987654321"), ("cardapio_digital", "S"),
                             ("usar_delivery", "S"), ("api_url", "https://nuvem.exemplo/v1/sincronizar"),
                             ("api_token", "tk")):
            self.banco.cfg_set(chave, valor)
        self.abrir_turno()
        self.skol = self.novo_produto("SKOL", 450, codigo="101")
        self.na_nuvem = [{"id": 31, "numero": 5, "nome": "Maria", "telefone": "11955550000", "retirada": False,
                          "endereco": "Rua B, 20", "bairro": "", "pagamento": "pix", "troco_para_cent": 0,
                          "observacao": "", "itens": [{"codigo": "101", "nome": "SKOL", "qtd": 12}],
                          "total_cent": 5400}]
        self.respostas = []
        rede = "src.ui_qt.pedidos_online.rede."
        for nome, falso in (("consultar", lambda base, token, http=None: list(self.na_nuvem)),
                            ("aceitar", lambda banco, pid, http=None: self.respostas.append(("aceitar", pid))),
                            ("recusar", lambda banco, pid, motivo, http=None: self.respostas.append(("recusar", pid,
                                                                                                    motivo)))):
            p = mock.patch(rede + nome, side_effect=falso)
            p.start()
            self.addCleanup(p.stop)
        bip = mock.patch("src.ui_qt.pedidos_online.QApplication.beep")
        self.bip = bip.start()
        self.addCleanup(bip.stop)
        self.j = self.janela()
        self.j.vigia_pedidos.timer.stop()

    def test_botao_acende_aceitar_vira_entrega_e_avisa_a_nuvem(self):
        v = self.j.vigia_pedidos
        self.assertTrue(self.j.btn_pedidos_online.isVisibleTo(self.j))
        v.buscar(sincrono=True)
        self.assertEqual(self.j.btn_pedidos_online.text(), "🛵 1 pedido online")
        self.assertEqual(self.bip.call_count, 1)
        self.assertIn("Pedido online novo: #5 · Maria", self.j.lbl_status.text())
        v.buscar(sincrono=True)
        self.assertEqual(self.bip.call_count, 1)                             # o mesmo pedido não apita de novo
        self.j.dialogos.escolhas = [31, "aceitar"]
        self.j.btn_pedidos_online.click()
        venda = self.banco.um("SELECT * FROM vendas WHERE mensagem LIKE 'Pedido online #5 ·%'")
        self.assertEqual(venda["status"], "conta_enviada")
        self.assertEqual((venda["modalidade"], venda["forma_online"]), ("entrega", "pix"))
        self.assertEqual(venda["total_cent"], 12 * 450 + venda["taxa_cent"])
        self.assertIn("Pedido online #5", venda["mensagem"])
        self.assertEqual(self.respostas, [("aceitar", 31)])
        self.j.venda_id = venda["id"]
        self.j._forma_padrao()
        self.assertIn("pix", self.j.cmb_forma.currentText().casefold())
        self.assertEqual(self.j.btn_pedidos_online.text(), "🛵 Pedidos online")
        self.respostas.clear()
        v.buscar(sincrono=True)                                              # a nuvem ainda o lista: só reavisa
        self.assertEqual((self.respostas, v.pedidos), ([("aceitar", 31)], []))

    def test_recusar_com_motivo(self):
        self.j.vigia_pedidos.buscar(sincrono=True)
        self.j.dialogos.escolhas = [31, "recusar"]
        self.j.dialogos.textos = ["Acabou a Skol"]
        self.j.btn_pedidos_online.click()
        self.assertEqual(self.respostas, [("recusar", 31, "Acabou a Skol")])
        self.assertIsNone(self.j.venda_id)
        self.assertIn("#5 recusado", self.j.lbl_status.text())

    def test_menu_principal_avisa_mesmo_sem_a_janela_do_caixa(self):
        from types import SimpleNamespace
        from src.ui_qt.app import JanelaPrincipal
        aplicacao = SimpleNamespace(ctx=self.ctx, servicos=[], estado_servicos=[])
        principal = JanelaPrincipal(aplicacao)
        for timer in (principal.vigia_pedidos.timer, principal._timer, principal._primeiro_uso_timer,
                      principal._atualizacoes_timer):
            timer.stop()
        principal.show()
        self.aplicacao.processEvents()
        self.assertTrue(principal.btn_pedidos_online.isVisibleTo(principal))
        with mock.patch.dict(os.environ, {"PDV_EDICAO": "willpdv"}):
            principal.vigia_pedidos.buscar(sincrono=True)
            self.assertFalse(principal.btn_pedidos_online.isVisibleTo(principal))
        principal._fechamento_autorizado = True
        principal.close()

    def test_pedido_com_lanche_manda_o_papel_para_a_cozinha_ao_aceitar_e_uma_vez_so(self):
        from src.controllers.cadastro_controller import CadastroController
        from src.controllers.impressao_controller import ImpressaoController
        cad = CadastroController(self.banco)
        grupo = cad.salvar("grupos", {"nome": "LANCHES"})
        sub = cad.salvar("subgrupos", {"nome": "HAMBURGUER", "grupo_id": grupo, "impressora_remota": "S"})
        burger = self.novo_produto("X-BURGER", 2500, codigo="102")
        self.banco.executar("UPDATE produtos SET subgrupo_id = ? WHERE id = ?", (sub, burger))
        self.na_nuvem[0].update(observacao="sem cebola", total_cent=3400, itens=[
            {"codigo": "101", "nome": "SKOL", "qtd": 2}, {"codigo": "102", "nome": "X-BURGER", "qtd": 1}])
        with mock.patch.object(ImpressaoController, "enviar_remoto", autospec=True) as cozinha:
            self.j.vigia_pedidos.buscar(sincrono=True)
            self.j.dialogos.escolhas = [31, "aceitar"]
            self.j.btn_pedidos_online.click()
            papel, = [" ".join(chamada.args[1].split()) for chamada in cozinha.call_args_list]   # o recado quebra a linha
            for trecho in ("PEDIDO - HAMBURGUER", "Entrega pedido", "1 x X-BURGER", "Pedido online #5", "sem cebola"):
                self.assertIn(trecho, papel)
            self.assertNotIn("SKOL", papel)                                  # o que é da adega não sobe para a cozinha
            # O aviso à nuvem falhou e o pedido voltou para a lista: aceitar de novo não imprime outro papel na cozinha.
            self.j.vigia_pedidos.buscar(sincrono=True)
            self.j.dialogos.escolhas = [31, "aceitar"]
            self.j.btn_pedidos_online.click()
            self.assertEqual(cozinha.call_count, 1)
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas WHERE modalidade = 'entrega'"), 1)

    def test_pedido_so_de_bebida_nao_manda_nada_para_a_cozinha(self):
        from src.controllers.impressao_controller import ImpressaoController
        with mock.patch.object(ImpressaoController, "enviar_remoto", autospec=True) as cozinha:
            self.j.vigia_pedidos.buscar(sincrono=True)
            self.j.dialogos.escolhas = [31, "aceitar"]
            self.j.btn_pedidos_online.click()
        cozinha.assert_not_called()
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas WHERE modalidade = 'entrega'"), 1)

    def test_some_fora_do_will_adega_ou_desligado(self):
        with mock.patch.dict(os.environ, {"PDV_EDICAO": "willpdv"}):
            self.j.vigia_pedidos.buscar(sincrono=True)
            self.assertFalse(self.j.btn_pedidos_online.isVisibleTo(self.j))
        self.banco.cfg_set("pedido_online", "N")
        self.j.vigia_pedidos.buscar(sincrono=True)
        self.assertFalse(self.j.btn_pedidos_online.isVisibleTo(self.j))

    def test_restaurante_lanca_na_mesa_sem_emitir_entrega(self):
        from src.core import edicao
        with mock.patch.dict(os.environ, {"PDV_EDICAO": "willrestaurante"}):
            edicao.preparar(self.banco)
            self.j = self.janela()
            self.j.vigia_pedidos.timer.stop()
            self.na_nuvem[0]["mesa"] = 2
            self.j.vigia_pedidos.buscar(sincrono=True)
            self.j.dialogos.escolhas = [31, "aceitar"]
            with mock.patch.object(self.ctx.entregas, "emitir_pedido") as entrega, \
                    mock.patch.object(self.j, "_enviar_remoto") as cozinha:
                self.j.btn_pedidos_online.click()
            entrega.assert_not_called()
            cozinha.assert_called_once()
            venda = self.ctx.caixa.obter(self.j.venda_id)
            self.assertEqual((venda["modalidade"], venda["posicao"], venda["comanda"]), ("mesa", 2, 0))
            self.assertEqual(self.respostas, [("aceitar", 31)])
