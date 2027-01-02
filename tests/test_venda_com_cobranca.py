"""Conta com Pix, pedido do totem, quarto ou nota: juntar, descartar e limpar não esbarram nas tabelas ligadas à venda."""
from __future__ import annotations

import tempfile

from src.controllers.caixa_controller import DA_CONTA
from src.controllers.utilitario_controller import UtilitarioController
from src.core import formatacao as fmt
from tests.test_caixa import BaseCaixa


class BaseLigada(BaseCaixa):
    def comanda(self, numero, *itens):
        vid, _ = self.caixa.abrir_mesa(numero, comanda=True)
        for pid, qtd in itens:
            self.caixa.adicionar_item(vid, pid, qtd)
        return vid

    def pix(self, vid, situacao="cancelado"):
        return self.banco.inserir("pix_cobrancas", {
            "venda_id": vid, "valor_cent": 800, "referencia": f"ref-{vid}-{situacao}", "situacao": situacao,
            "criada_em": fmt.agora()})

    def cartao(self, vid, situacao="recusado"):
        return self.banco.inserir("point_cobrancas", {
            "venda_id": vid, "tipo_pagamento_id": self.tipo("Cartão Crédito"), "valor_cent": 800, "terminal_id": "T",
            "referencia": f"point-{vid}-{situacao}", "situacao": situacao, "criada_em": fmt.agora()})

    def totem(self, vid, cobranca=None):
        return self.banco.inserir("totem_pedidos", {
            "senha": 7, "venda_id": vid, "origem": "autoatendimento", "situacao": "aberto", "cobranca_id": cobranca,
            "segredo": "s", "criado_em": fmt.agora()})

    def existe(self, vid):
        return self.banco.um("SELECT status FROM vendas WHERE id = ?", (vid,)) is not None

    def de(self, tabela):
        return [r[0] for r in self.banco.todos(f"SELECT venda_id FROM {tabela} ORDER BY venda_id")]


class TesteJuntarComandas(BaseLigada):
    def test_a_tentativa_de_pix_e_a_de_cartao_vao_com_a_conta(self):
        origem, destino = self.comanda(12, (self.skol, 1)), self.comanda(15, (self.agua, 1))
        self.pix(origem)
        self.cartao(origem)
        self.assertEqual(self.caixa.transferir_mesa((True, 12), (True, 15)), destino)
        self.assertFalse(self.existe(origem))
        self.assertEqual((self.de("pix_cobrancas"), self.de("point_cobrancas")), ([destino], [destino]))

    def test_o_pedido_do_totem_e_o_do_celular_continuam_ligados(self):
        origem, destino = self.comanda(12, (self.skol, 1)), self.comanda(15, (self.agua, 1))
        self.totem(origem, self.pix(origem, "aprovado"))
        self.banco.executar("INSERT INTO pedidos_mesa_importados(pedido_id, venda_id, criado_em) VALUES (91, ?, ?)",
                            (origem, fmt.agora()))
        self.caixa.transferir_varias([(True, 12)], (True, 15))
        self.assertEqual((self.de("totem_pedidos"), self.de("pedidos_mesa_importados")), ([destino], [destino]))


class TesteContaVazia(BaseLigada):
    def esvaziar(self, origem):
        self.caixa.transferir_item(self.caixa.itens(origem)[0]["id"], (True, 15), 1)

    def test_some_com_a_tentativa_que_nao_foi_paga(self):
        origem = self.comanda(12, (self.skol, 1))
        self.pix(origem)
        self.cartao(origem)
        self.esvaziar(origem)
        self.caixa.cancelar_venda(origem, "mesa vazia descartada")
        self.assertFalse(self.existe(origem))
        self.assertEqual((self.de("pix_cobrancas"), self.de("point_cobrancas")), ([], []))

    def test_com_dinheiro_recebido_vira_venda_cancelada_e_o_registro_fica(self):
        for registro, situacao, tabela in ((self.pix, "aprovado", "pix_cobrancas"), (self.cartao, "aprovado", "point_cobrancas"),
                                           (self.cartao, "na_maquininha", "point_cobrancas")):
            with self.subTest(tabela, situacao=situacao):
                origem = self.comanda(12, (self.skol, 1))
                registro(origem, situacao)
                self.esvaziar(origem)
                self.caixa.cancelar_venda(origem, "mesa vazia descartada")
                self.assertEqual(self.banco.valor("SELECT status FROM vendas WHERE id = ?", (origem,)), "cancelada")
                self.assertIn(origem, self.de(tabela))


class TesteLimpeza(BaseLigada):
    def setUp(self):
        super().setUp()
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.banco.cfg_set("pasta_backup", pasta.name)
        self.util = UtilitarioController(self.banco, self.adm)
        self.turnos.fechar(self.turno, self.adm, 10000, justificativa="teste")
        self.avancar(days=-10)
        turno = self.turnos.abrir(self.adm, 2, 0)
        self.vendas = []
        for _ in range(5):
            vid = self.vender((self.skol, 1))
            self.pagar(vid, "Dinheiro", 800)
            self.caixa.fechar(vid)
            self.vendas.append(vid)
        self.antigo = turno
        self.turnos.fechar(turno, self.adm, 4000, justificativa="teste")
        self.avancar(days=10)
        self.corte = fmt.fmt_data(fmt.somar_dias(fmt.hoje(), -7))

    def test_limpa_venda_com_pix_totem_e_quarto_e_guarda_a_que_tem_nota(self):
        com_pix, do_totem, de_quarto, nota_com_erro, com_nota = self.vendas
        self.pix(com_pix, "aprovado")
        self.cartao(com_pix, "aprovado")
        self.totem(do_totem, self.pix(do_totem, "aprovado"))
        self.banco.inserir("quartos_vendas", {"venda_id": de_quarto, "garota": 101, "blocos": 1, "situacao": "somado",
                                              "criado_em": fmt.agora()})
        for vid, situacao in ((nota_com_erro, "erro"), (com_nota, "autorizada")):
            self.banco.inserir("nfce_notas", {"venda_id": vid, "ref": f"r{vid}", "ambiente": "producao",
                                              "situacao": situacao, "criada_em": fmt.agora()})
        resultado = self.util.limpar_movimento(self.corte)
        self.assertEqual([r[0] for r in self.banco.todos("SELECT id FROM vendas")], [com_nota])
        self.assertEqual((resultado["vendas"], resultado["com_nota"], resultado["turnos"]), (4, 1, 0))
        self.assertEqual(self.banco.conexao.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_drinks_das_garotas_nao_travam_a_limpeza(self):
        """O descontado sai com o acerto antigo; o que ela ainda deve e o descontado num turno que fica continuam."""
        def drink(garota, **campos):
            return self.banco.inserir("consumos_garotas", {
                "garota": garota, "valor_cent": 2500, "turno_id": self.antigo, "criado_em": fmt.agora(), **campos})

        def acerto(turno):
            return self.banco.inserir("acertos_garotas", {"garota": 101, "turno_id": turno, "criado_em": fmt.agora(),
                                                          "total_cent": 100})
        novo = self.turnos.abrir(self.adm, 3, 0)
        drink(101, status="descontado", acerto_id=acerto(self.antigo), descontado_turno_id=self.antigo)
        drink(102, status="cancelado")
        devendo = drink(103)
        depois = drink(104, status="descontado", acerto_id=acerto(novo), descontado_turno_id=novo)
        self.assertEqual(self.util.limpar_movimento(self.corte)["turnos"], 1)
        self.assertEqual([tuple(r) for r in self.banco.todos("SELECT id, turno_id FROM consumos_garotas ORDER BY id")],
                         [(devendo, None), (depois, None)])
        self.assertEqual(self.banco.conexao.execute("PRAGMA foreign_key_check").fetchall(), [])


class TesteTabelasLigadas(BaseLigada):
    # Tabela que aponta para a venda ou para o turno e não apaga em cascata: quem cria uma nova decide aqui o que acontece ao juntar
    # contas (caixa_controller.DA_CONTA), ao descartar conta vazia (_nada_preso) e na limpeza (limpar_movimento).
    CONHECIDAS = {
        "vendas": {"devolucoes", "devolucoes_trocas", "nfce_notas", "pix_cobrancas", "point_cobrancas", "totem_pedidos",
                   "repiques", "caderneta", "quartos_vendas"},
        "turnos": {"devolucoes", "vendas", "pagamentos_venda", "movimentos_caixa", "repiques", "comissoes_garotas",
                   "acertos_garotas", "consumos_garotas"},
    }

    def test_tabela_nova_ligada_a_venda_ou_ao_turno_foi_tratada(self):
        con = self.banco.conexao
        achadas = {"vendas": set(), "turnos": set()}
        for (tabela,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
            for chave in con.execute(f"PRAGMA foreign_key_list({tabela})").fetchall():
                if chave[2] in achadas and chave[6] not in ("CASCADE", "SET NULL"):
                    achadas[chave[2]].add(tabela)
        self.assertEqual(achadas, self.CONHECIDAS)

    def test_tudo_o_que_e_da_conta_acompanha_a_conta(self):
        """Fora das que só existem depois da conta fechada (nota, devolução, caderneta)."""
        self.assertLessEqual(self.CONHECIDAS["vendas"] - set(DA_CONTA),
                             {"devolucoes", "devolucoes_trocas", "nfce_notas", "caderneta"})
