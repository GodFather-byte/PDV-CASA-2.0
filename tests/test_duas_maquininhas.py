"""Uma Point só para o Pix e outra só para o cartão, cada uma numa conta do Mercado Pago (o caso da Casa Verde)."""
from __future__ import annotations

import os
from dataclasses import replace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.controllers import point_controller
from src.controllers.point_controller import PointController
from src.core.erros import ErroNegocio
from src.pagamentos.mercadopago_point import MercadoPagoPoint, Terminal
from src.ui_qt import cobranca_cartao as tela
from tests.servidor_point import ServidorPoint
from tests.test_caixa import BaseCaixa
from tests.test_maquininha import BaseTela, ProvedorFalso

DO_CARTAO, DO_PIX = "NEWLAND_N950__N950CARTAO0001", "NEWLAND_N950__N950PIX00000002"
FICHA_PIX, FICHA_CARTAO = "TESTE-LOCAL-PIX", "TESTE-LOCAL-CARTAO"


def ligar_duas(banco):
    for chave, valor in (("point_ativa", "S"), ("point_terminal_id", DO_CARTAO), ("point_pix_terminal_id", DO_PIX),
                         ("pix_mp_token", FICHA_PIX), ("point_mp_token", FICHA_CARTAO)):
        banco.cfg_set(chave, valor)


class TesteDuasContas(BaseCaixa):
    """O caixa falando com dois Mercados Pagos de mentira, um por conta, com as regras da documentação."""

    def setUp(self):
        super().setUp()
        ligar_duas(self.banco)
        self.banco.executar("UPDATE tipos_pagamento SET acrescimo_cent = 0")
        self.mp = {FICHA_PIX: ServidorPoint(), FICHA_CARTAO: ServidorPoint()}
        self.mp[FICHA_PIX].modos, self.mp[FICHA_CARTAO].modos = {DO_PIX: "STANDALONE"}, {DO_CARTAO: "PDV"}
        troca = mock.patch.object(point_controller, "MercadoPagoPoint", lambda ficha: MercadoPagoPoint(ficha, self.mp[ficha]))
        troca.start()
        self.addCleanup(troca.stop)
        self.point = PointController(self.banco)
        self.vid = self.vender((self.skol, 2))           # 16,00

    def cobrar(self, forma, valor=800, venda=None):
        c = self.point.marcar_envio(self.point.preparar(venda or self.vid, valor, self.tipo(forma))["id"])
        self.point.aplicar(c["id"], self.point.enviar(c))
        return self.point.obter(c["id"])

    def orders(self, ficha):
        return [(o["config"]["point"]["terminal_id"], o["config"]["payment_method"]["default_type"], o["status"])
                for o in self.mp[ficha].orders.values()]

    def test_cada_forma_vai_para_a_sua_maquina_e_a_sua_conta(self):
        self.cobrar("Pix")
        self.assertEqual((self.orders(FICHA_PIX), self.orders(FICHA_CARTAO)), ([(DO_PIX, "qr", "created")], []))
        self.cobrar("Cartão Débito")                     # a do Pix está ocupada, a do cartão não
        self.assertEqual(self.orders(FICHA_CARTAO), [(DO_CARTAO, "debit_card", "created")])
        with self.assertRaisesRegex(ErroNegocio, "está com outra cobrança"):
            self.point.preparar(self.vender((self.skol, 1)), 800, self.tipo("Cartão Crédito"))

    def test_acompanha_e_devolve_na_conta_em_que_recebeu(self):
        pix, cartao = self.cobrar("Pix"), self.cobrar("Cartão Crédito")
        self.assertEqual(pix["order_id"], cartao["order_id"])      # o número pode até coincidir: são contas diferentes
        self.mp[FICHA_PIX].mudar("processed")
        for c in (pix, cartao):
            self.point.aplicar(c["id"], self.point.acompanhar(c))
        self.assertEqual([self.point.obter(c["id"])["situacao"] for c in (pix, cartao)], ["aprovado", "enviada"])
        self.assertEqual(self.point.aplicar(pix["id"], self.point.devolver(self.point.obter(pix["id"]))), "devolvido")
        self.assertEqual((self.orders(FICHA_PIX)[0][2], self.orders(FICHA_CARTAO)[0][2]), ("refunded", "created"))
        self.assertEqual(self.point.aplicar(cartao["id"], self.point.pedir_cancelamento(cartao)), "cancelado")

    def test_separar_as_contas_depois_nao_perde_a_cobranca_antiga(self):
        self.banco.cfg_set("point_mp_token", "")                   # as duas máquinas na mesma conta
        self.mp[FICHA_PIX].modos[DO_CARTAO] = "PDV"
        antiga = self.cobrar("Cartão Crédito")
        self.assertEqual(antiga["conta"], "principal")
        ligar_duas(self.banco)
        novo = PointController(self.banco)
        self.mp[FICHA_PIX].mudar("processed")
        self.assertEqual(novo.aplicar(antiga["id"], novo.acompanhar(antiga)), "aprovado")
        self.assertEqual(self.mp[FICHA_CARTAO].chamadas, [])

    def test_uma_maquina_so_continua_como_antes(self):
        for chave in ("point_pix_terminal_id", "point_mp_token"):
            self.banco.cfg_set(chave, "")
        self.assertFalse(self.point.usar_no_recebimento(self.tipo("Pix")))
        self.assertEqual(self.point.nome_da_maquina(self.tipo("Pix")), "maquininha")
        self.banco.cfg_set("point_pix", "S")
        self.cobrar("Pix")
        self.assertEqual(self.orders(FICHA_PIX), [(DO_CARTAO, "qr", "created")])

    def test_falta_uma_das_duas(self):
        self.banco.cfg_set("pix_mp_token", "")
        self.assertEqual([self.point.usar_no_recebimento(self.tipo(f)) for f in ("Pix", "Cartão Débito", "Dinheiro")], [False, True, False])
        ligar_duas(self.banco)
        self.banco.cfg_set("point_terminal_id", "")
        self.assertEqual([self.point.usar_no_recebimento(self.tipo(f)) for f in ("Pix", "Cartão Débito")], [True, False])

    def test_cada_lista_mostra_so_as_maquinas_da_conta(self):
        self.assertEqual([t.id for t in self.point.terminais(self.point.conta_da("pix"))], [DO_PIX])
        self.assertEqual([t.id for t in self.point.terminais(self.point.conta_da("cartao"))], [DO_CARTAO])
        self.assertTrue(self.point.ligar_terminal(Terminal(DO_PIX, "STANDALONE"), self.point.conta_da("pix")))
        self.assertEqual((self.mp[FICHA_PIX].modos[DO_PIX], self.mp[FICHA_CARTAO].modos), ("PDV", {DO_CARTAO: "PDV"}))


class TesteTelaDuasMaquinas(BaseTela):
    def setUp(self):
        super().setUp()
        ligar_duas(self.banco)
        self.contas = {FICHA_PIX: ProvedorFalso(), FICHA_CARTAO: ProvedorFalso()}
        self.contas[FICHA_PIX].lista, self.contas[FICHA_CARTAO].lista = [Terminal(DO_PIX, "PDV")], [Terminal(DO_CARTAO, "PDV")]
        troca = mock.patch.object(point_controller, "MercadoPagoPoint", lambda ficha: self.contas[ficha])
        troca.start()
        self.addCleanup(troca.stop)

    def aprova(self, ficha, textos):
        def roteiro(janela):
            textos.append(janela.botoes["mandar"].text())
            janela.mandar()
            textos.append(janela.lbl_estado.text())
            provedor = self.contas[ficha]
            provedor.ao_consultar = replace(provedor.ao_consultar, situacao="aprovado")
            janela.consultar()
            return janela.result()
        return roteiro

    def test_pix_vai_para_a_maquina_dele_mesmo_com_o_qr_da_tela_ligado(self):
        self.banco.cfg_set("pix_integrado", "S")
        textos = []
        with mock.patch.object(self.j, "_cobrar_pix") as na_tela:
            self.receber(self.aprova(FICHA_PIX, textos), "Pix")
        na_tela.assert_not_called()
        self.assertEqual(textos, ["Mandar para a máquina do Pix (Enter)", "Esperando a máquina do Pix…"])
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        self.assertEqual((len(self.contas[FICHA_PIX].criadas), self.contas[FICHA_CARTAO].criadas), (1, []))

    def test_cartao_vai_para_a_outra(self):
        textos = []
        self.receber(self.aprova(FICHA_CARTAO, textos))
        self.assertEqual(textos[0], "Mandar para a máquina do cartão (Enter)")
        self.assertEqual((self.contas[FICHA_PIX].criadas, self.contas[FICHA_CARTAO].criadas[0][2]), ([], DO_CARTAO))

    def test_vigia_acompanha_as_duas_contas(self):
        def leva(janela):
            janela.mandar()
            janela.deixar_para_depois()
            return janela.result()
        self.receber(leva, "Pix", "6,00")
        pix = self.cobranca()
        self.assertEqual((pix["situacao"] in ("enviada", "na_maquininha"), pix["conta"]), (True, "principal"))
        provedor = self.contas[FICHA_PIX]
        provedor.ao_consultar = replace(provedor.ao_consultar, situacao="aprovado")
        self.banco.cfg_set("point_mp_token", "")                   # sumiu a chave do cartão: a do Pix segue vigiada
        self.j.vigia_maquininha.olhar()
        self.assertEqual([v for v, _ in self.pagamentos()], [600])

    def test_escolher_nas_configuracoes(self):
        from tests.test_maquininha import TesteFechamentoEConfiguracoes
        janela = TesteFechamentoEConfiguracoes.configuracoes(self)
        campos = janela.campos["config"]
        for chave in ("point_terminal_id", "point_pix_terminal_id"):
            campos[chave].setText("")

        def escolhe(dialogo):
            dialogo.ligar()
            return dialogo.result()
        with mock.patch.object(tela.EscolherMaquininha, "exec", escolhe):
            self.assertTrue(janela.escolher_maquininha("pix"))
            self.assertTrue(janela.escolher_maquininha())
            self.assertEqual((campos["point_pix_terminal_id"].text(), campos["point_terminal_id"].text()), (DO_PIX, DO_CARTAO))
            self.contas[FICHA_CARTAO].lista = [Terminal(DO_PIX, "PDV")]
            self.assertFalse(janela.escolher_maquininha())          # a mesma nas duas
            campos["point_mp_token"].setText("outra")
            self.assertFalse(janela.escolher_maquininha())
        self.assertIn("Salve o Access Token", janela.mensagem.text())
