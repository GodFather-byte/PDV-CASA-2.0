"""Servidor da loja: caixas independentes que sabem o estoque um do outro, sem contar duas vezes e sem esperar ninguém para vender."""
import os
import random
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from src.controllers.caixa_controller import CaixaController
from src.controllers.cadastro_controller import CadastroController
from src.controllers.estoque_inteligente_controller import EstoqueInteligente
from src.controllers.produto_controller import ProdutoController
from src.controllers.turno_controller import TurnoController
from src.core.erros import ErroEstoqueInsuficiente, ErroNegocio
from src.database.conexao import BancoDados
from src.loja import cofre
from src.loja.conversa import Conversa, ErroConversa, enviar
from src.loja.estoque import EstoqueDaLoja, contagem_repartida
from src.loja.servico import ServicoDaLoja, configurar
from src.loja.servidor import Repasse, ServidorDaLoja, procurar
from src.movel.cozinha import Cozinha

SENHA = "ABCD-EFGH-JKMN"


def porta_livre() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Caixa:
    """Um computador: banco próprio, turno aberto, e a rede que o teste liga e desliga."""

    def __init__(self, caminho, chave, nome, repasse, papel="caixa"):
        self.banco, self.repasse, self.rede = BancoDados(str(caminho)), repasse, True
        for c, v in (("chave_loja", chave), ("loja_nome", nome), ("loja_papel", papel), ("loja_senha", SENHA)):
            self.banco.cfg_set(c, v)
        self.adm = self.banco.valor("SELECT id FROM operadores WHERE nome = 'ADM'")
        TurnoController(self.banco).abrir(self.adm, 1, 0)
        self.caixa = CaixaController(self.banco, self.adm)
        self.conversa = Conversa(self.banco, self._falar)

    def _falar(self, pedido):
        if not self.rede:
            raise ErroConversa("sem rede")
        return self.repasse.conversar(cofre.abrir(SENHA, cofre.fechar(SENHA, pedido, b"pedido"), b"pedido"))

    def produto(self, nome, preco=800, qt=10, cbarra=None, **extra):
        sub = self.banco.valor("SELECT MIN(id) FROM subgrupos")
        un = self.banco.valor("SELECT MIN(id) FROM unidades")
        pid = CadastroController(self.banco).salvar("produtos", {
            "codigo": ProdutoController(self.banco).proximo_codigo(), "nome": nome, "subgrupo_id": sub, "unidade_id": un,
            "preco_cent": f"{preco // 100},{preco % 100:02d}", "cbarra": cbarra, "controla_estoque": "S", **extra})
        self.banco.executar("UPDATE produtos SET qt_atual = ? WHERE id = ?", (qt, pid))
        return pid

    def id(self, nome):
        return self.banco.valor("SELECT id FROM produtos WHERE nome = ?", (nome,))

    def p(self, nome):
        return ProdutoController(self.banco).por_id(self.id(nome))

    def saldo(self, nome):
        return self.p(nome)["qt_atual"]

    def loja(self, nome):
        return EstoqueDaLoja(self.banco).total(self.p(nome))

    def abrir_venda(self, nome, qtd=1):
        vid = self.caixa._nova("balcao")
        self.caixa.adicionar_item(vid, self.id(nome), qtd)
        return vid

    def fechar(self, vid):
        self.caixa.adicionar_pagamento(vid, self.banco.valor("SELECT id FROM tipos_pagamento WHERE tipo = 'Dinheiro'"),
                                       self.caixa.recalcular(vid)["total"])
        self.caixa.fechar(vid)

    def vender(self, nome, qtd=1):
        self.fechar(self.abrir_venda(nome, qtd))

    def contar(self, nome, qtd):
        return EstoqueInteligente(self.banco, self.adm).contar(self.id(nome), qtd)

    def volta(self):
        try:
            return self.conversa.volta()
        except ErroConversa:
            return False


class BaseLoja(unittest.TestCase):
    def setUp(self):
        ambiente = patch.dict(os.environ, {"PDV_EDICAO": "willadega"})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        self.repasse = Repasse(str(self.pasta / "servidor.db"))
        self.addCleanup(self.repasse.fechar)
        self.um, self.dois = self.novo("UM", "Caixa 1"), self.novo("DOIS", "Caixa 2", "servidor")

    def novo(self, chave, nome, papel="caixa"):
        c = Caixa(self.pasta / f"{chave}.db", chave, nome, self.repasse, papel)
        self.addCleanup(c.banco.fechar)
        return c

    def conversar(self, *caixas, vezes=3):
        for _ in range(vezes):
            for c in caixas or (self.um, self.dois):
                c.volta()

    def gin(self, um=3, dois=2):
        self.um.produto("GIN", qt=um)
        self.dois.produto("Gin", qt=dois)
        self.conversar()


class TesteSaldoDaLoja(BaseLoja):
    def test_cada_um_ve_a_soma_e_a_venda_de_um_aparece_no_outro(self):
        self.gin()
        self.assertEqual((self.um.loja("GIN"), self.dois.loja("Gin")), (5, 5))
        self.assertEqual(EstoqueDaLoja(self.um.banco).frase(self.um.p("GIN")), "5 na loja (3 aqui, 2 no Caixa 2)")
        self.dois.vender("Gin")
        self.conversar(vezes=1)
        self.conversar(vezes=1)
        self.assertEqual((self.um.loja("GIN"), self.um.saldo("GIN")), (4, 3))

    def test_sem_rede_os_dois_vendem_e_a_volta_acerta_sem_contar_dobrado(self):
        self.gin(10, 10)
        self.um.rede = False
        for _ in range(3):
            self.um.vender("GIN")
            self.conversar(vezes=1)
        self.dois.vender("Gin", 2)
        self.assertEqual(self.dois.loja("Gin"), 18)
        self.um.rede = True
        self.conversar(vezes=5)
        self.assertEqual((self.um.loja("GIN"), self.dois.loja("Gin")), (15, 15))

    def test_programa_reaberto_e_servidor_apagado_dao_no_mesmo(self):
        self.gin()
        self.um.conversa = Conversa(self.um.banco, self.um._falar)
        self.conversar()
        self.assertEqual(self.um.loja("GIN"), 5)
        novo = Repasse(str(self.pasta / "outro.db"))
        self.addCleanup(novo.fechar)
        self.um.repasse = self.dois.repasse = novo
        self.um.vender("GIN")
        self.conversar(vezes=4)
        self.assertEqual((self.um.loja("GIN"), self.dois.loja("Gin")), (4, 4))

    def test_resposta_perdida_no_caminho_nao_estraga(self):
        self.gin()
        bom = self.um._falar

        def perde(pedido):
            bom(pedido)
            raise ErroConversa("caiu na volta")
        self.um.conversa.falar = perde
        self.um.vender("GIN")
        self.um.volta()
        self.um.conversa.falar = bom
        self.dois.vender("Gin")
        self.conversar()
        self.assertEqual((self.um.loja("GIN"), self.dois.loja("Gin")), (3, 3))

    def test_casa_por_codigo_de_barras_e_nao_mistura_codigos_diferentes(self):
        self.um.produto("BEEFEATER 750", qt=1, cbarra="5000299605004")
        self.dois.produto("GIN BEEFEATER", qt=4, cbarra="5000299605004")
        self.um.produto("RED BULL", qt=7, cbarra="9002490100070")
        self.dois.produto("RED BULL", qt=9, cbarra="9002490214852")
        self.conversar()
        self.assertEqual((self.um.loja("BEEFEATER 750"), self.um.loja("RED BULL")), (5, 7))

    def test_trava_de_estoque_olha_a_loja_e_nao_so_este_caixa(self):
        self.gin(0, 2)
        self.um.banco.cfg_set("permitir_venda_sem_estoque", "N")
        self.um.vender("GIN", 2)
        self.assertEqual(self.um.saldo("GIN"), -2)
        self.conversar()
        self.assertEqual(self.dois.loja("Gin"), 0)
        vid = self.um.abrir_venda("GIN")
        with self.assertRaises(ErroEstoqueInsuficiente):
            self.um.caixa.estoque.baixar_venda(vid)

    def test_tres_caixas_e_um_que_saiu_da_loja(self):
        self.gin()
        tres = self.novo("TRES", "Caixa 3")
        tres.produto("GIN", qt=10)
        self.conversar(self.um, self.dois, tres)
        self.assertEqual([c.loja(n) for c, n in ((self.um, "GIN"), (self.dois, "Gin"), (tres, "GIN"))], [15, 15, 15])
        self.repasse.esquecer("TRES")
        self.conversar()
        self.assertEqual((self.um.loja("GIN"), self.dois.loja("Gin")), (5, 5))
        self.dois.vender("Gin")
        self.conversar()
        self.assertEqual(self.um.loja("GIN"), 4)

    def test_produto_apagado_no_outro_deixa_de_contar(self):
        self.gin()
        self.dois.banco.executar("UPDATE produtos SET ativo = 0 WHERE nome = 'Gin'")
        self.conversar()
        self.assertEqual(self.um.loja("GIN"), 3)

    def test_desligado_nao_muda_nada(self):
        self.gin()
        self.um.banco.cfg_set("loja_papel", "")
        self.assertEqual(EstoqueDaLoja(self.um.banco).frase(self.um.p("GIN")), "3")
        self.assertEqual(self.um.contar("GIN", 1)["antes"], 3)


class TesteUltimaUnidade(BaseLoja):
    def aviso(self, c, nome, vid):
        return EstoqueDaLoja(c.banco).aviso_da_venda(c.p(nome), c.caixa.estoque._consumos_venda(vid)[c.id(nome)])

    def test_avisa_a_ultima_e_deixa_vender(self):
        self.gin(1, 0)
        vid = self.um.abrir_venda("GIN")
        self.assertIn("É a última", self.aviso(self.um, "GIN", vid))
        self.um.fechar(vid)
        self.conversar()
        outro = self.dois.abrir_venda("Gin")
        self.assertIn("0 na loja", self.aviso(self.dois, "Gin", outro))
        self.dois.fechar(outro)

    def test_avisa_quando_o_outro_esta_com_a_mesma_na_tela(self):
        self.gin(1, 0)
        self.um.abrir_venda("GIN")
        self.conversar()
        vid = self.dois.abrir_venda("Gin")
        self.assertIn("Caixa 1 também está vendendo", self.aviso(self.dois, "Gin", vid))

    def test_com_sobra_nao_incomoda(self):
        self.gin(3, 2)
        self.assertEqual(self.aviso(self.um, "GIN", self.um.abrir_venda("GIN")), "")


class TesteContagem(BaseLoja):
    def test_contar_em_um_acerta_a_loja_toda(self):
        for um, dois, contado in ((3, 2, 9), (3, 2, 4), (3, 2, 1), (3, 2, 0), (0, 7, 3), (-40, 60, 18), (60, -40, 18), (-3, -2, 6)):
            with self.subTest(um=um, dois=dois, contado=contado):
                nome = f"P {um} {dois} {contado}"
                self.um.produto(nome, qt=um)
                self.dois.produto(nome, qt=dois)
                self.conversar()
                r = self.um.contar(nome, contado)
                self.assertEqual((r["antes"], r["ficou"], r["diferenca"]), (um + dois, contado, contado - um - dois))
                self.assertEqual(self.um.loja(nome), contado)                 # na hora, antes de o outro responder
                self.conversar()
                self.assertEqual((self.um.loja(nome), self.dois.loja(nome)), (contado, contado))

    def test_outro_sem_rede_vende_depois_da_contagem_e_a_venda_vale(self):
        self.gin(3, 8)
        self.dois.rede = False
        self.um.contar("GIN", 5)
        self.dois.vender("Gin", 2)
        self.conversar()
        self.assertEqual(self.um.loja("GIN"), 5)
        self.dois.rede = True
        self.conversar(vezes=5)
        self.assertEqual((self.um.loja("GIN"), self.dois.loja("Gin")), (3, 3))

    def test_acerto_vale_uma_vez_mesmo_repetido(self):
        self.gin(0, 8)
        self.um.contar("GIN", 5)
        self.conversar(vezes=6)
        self.dois.conversa = Conversa(self.dois.banco, self.dois._falar)
        self.conversar(vezes=6)
        self.assertEqual(self.dois.saldo("Gin"), 5)
        self.assertEqual(self.dois.banco.valor("SELECT COUNT(*) FROM movimentos_estoque WHERE ref_tipo = 'loja_acerto'"), 1)

    def test_parte_que_a_nuvem_ja_dividiu_vale_so_para_o_caixa(self):
        self.gin(3, 8)
        with contagem_repartida(self.um.banco):
            self.um.contar("GIN", 4)
        self.assertEqual((self.um.saldo("GIN"), self.um.loja("GIN")), (4, 12))


class TesteCadastro(BaseLoja):
    def mudar(self, c, nome, **valores):
        CadastroController(c.banco).salvar("produtos", valores, c.id(nome))

    def test_diferenca_que_ja_existia_nao_viaja(self):
        self.um.produto("GIN", preco=9000)
        self.dois.produto("GIN", preco=9900)
        self.conversar()
        self.assertEqual((self.um.p("GIN")["preco_cent"], self.dois.p("GIN")["preco_cent"]), (9000, 9900))

    def test_preco_e_codigo_mudados_passam_para_o_outro(self):
        self.gin()
        self.mudar(self.um, "GIN", preco_cent="12,50", cbarra="5000299605004")
        self.conversar()
        daqui = self.dois.p("Gin")
        self.assertEqual((daqui["preco_cent"], daqui["cbarra"], daqui["nome"]), (1250, "5000299605004", "Gin"))
        self.assertEqual(self.dois.loja("Gin"), 5)

    def test_os_dois_mudam_e_vale_a_ultima_sem_ficar_trocando(self):
        self.gin()
        self.um.rede = self.dois.rede = False
        self.mudar(self.um, "GIN", preco_cent="10,00")
        self.conversar(vezes=1)
        with patch("src.loja.conversa.time.time", return_value=time.time() + 60):
            self.mudar(self.dois, "Gin", preco_cent="11,00")
            self.conversar(vezes=1)
        self.um.rede = self.dois.rede = True
        self.conversar(vezes=5)
        self.assertEqual((self.um.p("GIN")["preco_cent"], self.dois.p("Gin")["preco_cent"]), (1100, 1100))
        antes = self.um.banco.valor("SELECT COUNT(*) FROM log_operacoes") if self.um.banco.um(
            "SELECT 1 FROM sqlite_master WHERE name = 'log_operacoes'") else 0
        self.conversar(vezes=5)
        if antes:
            self.assertEqual(self.um.banco.valor("SELECT COUNT(*) FROM log_operacoes"), antes)

    def test_codigo_que_ja_e_de_outro_produto_nao_atropela(self):
        self.dois.produto("VODKA", cbarra="5000299605004")       # já estava lá antes de ligar os caixas: não viaja
        self.gin()
        self.mudar(self.um, "GIN", cbarra="5000299605004")
        self.conversar()
        self.assertFalse(self.dois.p("Gin")["cbarra"])

    def test_produto_novo_nasce_no_outro_com_saldo_zero(self):
        self.gin()
        self.um.produto("TÔNICA", preco=600, qt=12, cbarra="7894900050011")
        self.conversar()
        la = self.dois.p("TÔNICA")
        self.assertEqual((la["preco_cent"], la["cbarra"], la["qt_atual"], self.dois.loja("TÔNICA")), (600, "7894900050011", 0, 12))
        self.assertEqual(self.um.banco.valor("SELECT COUNT(*) FROM produtos WHERE nome = 'TÔNICA'"), 1)
        self.dois.banco.executar("UPDATE produtos SET ativo = 0 WHERE nome = 'TÔNICA'")          # apagado aqui não ressuscita
        self.mudar(self.um, "TÔNICA", preco_cent="7,00")
        self.conversar(vezes=4)
        self.assertEqual(self.dois.banco.valor("SELECT COUNT(*) FROM produtos WHERE nome = 'TÔNICA'"), 1)


class TesteCozinhaDeVariosCaixas(BaseLoja):
    """A página da cozinha fica aberta no caixa 2; o lanche vendido no caixa 1 aparece nela."""

    def setUp(self):
        super().setUp()
        for c in (self.um, self.dois):
            c.banco.cfg_set("cozinha_ao_pagar", "S")
            sub = c.banco.inserir("subgrupos", {"nome": "LANCHES", "impressora_remota": 1, "grupo_id": c.banco.valor("SELECT MIN(id) FROM grupos")})
            c.banco.executar("UPDATE produtos SET subgrupo_id = ? WHERE id = ?", (sub, c.produto("X-SALADA", 2800)))
        self.conversar()
        self.cozinha = Cozinha(self.dois.banco, self.dois.adm)

    def tela(self):
        return self.cozinha.pedidos()["pedidos"]

    def test_lanche_do_outro_caixa_aparece_imprime_uma_vez_e_fica_pronto_la(self):
        aberta = self.um.abrir_venda("X-SALADA", 2)
        self.conversar()
        self.assertEqual(self.tela(), [])                                   # ainda não pagou
        self.um.fechar(aberta)
        self.dois.vender("X-SALADA")
        self.conversar()
        self.assertEqual(sorted((p["caixa"], p["caixa_nome"]) for p in self.tela()), [("", "Caixa 2"), ("UM", "Caixa 1")])
        p = next(p for p in self.tela() if p["caixa"])
        papel = self.cozinha.comanda(p["venda_id"], caixa="UM")["texto"]
        self.assertTrue(papel.startswith("CAIXA 1\n"))
        self.assertIn("2 x X-SALADA", papel)
        self.assertEqual(self.cozinha.comanda(p["venda_id"], caixa="UM")["texto"], "")
        self.conversar()
        self.assertEqual(self.um.banco.valor("SELECT COUNT(*) FROM cozinha_comandas"), 1)
        self.assertEqual(self.cozinha.comanda(p["venda_id"], caixa="UM")["texto"], "")
        self.assertIn("2a VIA", self.cozinha.comanda(p["venda_id"], True, "UM")["texto"])
        self.assertEqual(next(p for p in self.cozinha.marcar(p["venda_id"], "em_preparo", "UM")["pedidos"] if p["caixa"])["situacao"], "em_preparo")
        self.conversar()
        self.assertEqual(next(p for p in self.tela() if p["caixa"])["situacao"], "em_preparo")
        self.cozinha.marcar(p["venda_id"], "entregue", "UM")
        self.assertEqual([p["caixa"] for p in self.tela()], [""])           # some na hora, antes de o caixa 1 saber
        self.conversar()
        self.assertEqual([p["caixa"] for p in self.tela()], [""])
        self.assertEqual(self.um.banco.valor("SELECT status_preparo FROM itens_venda WHERE venda_id = ?", (p["venda_id"],)), "entregue")

    def test_caixa_sem_rede_manda_o_lanche_quando_volta(self):
        self.um.rede = False
        self.um.vender("X-SALADA")
        self.conversar()
        self.assertEqual(self.tela(), [])
        self.um.rede = True
        self.conversar()
        self.assertEqual(len(self.tela()), 1)
        self.cozinha.marcar(self.tela()[0]["venda_id"], "entregue", "UM")
        self.um.rede = False
        self.conversar(vezes=5)
        self.assertEqual(self.tela(), [])
        self.um.rede = True
        self.conversar(vezes=5)
        self.assertEqual(self.tela(), [])

    def test_ligar_a_impressora_vale_para_os_dois_caixas(self):
        self.um.vender("X-SALADA")
        self.dois.vender("X-SALADA")
        self.conversar()
        self.cozinha.ligar_impressao()
        self.assertEqual([p["impressa"] for p in self.tela()], [True, True])

    def test_cozinha_parada_nao_fica_reenviando(self):
        self.um.vender("X-SALADA")
        self.conversar()
        mandados = []
        falar = self.um._falar
        self.um.conversa.falar = lambda pedido: (mandados.append(pedido["cozinha"]), falar(pedido))[1]
        self.conversar(vezes=4)
        self.assertEqual(mandados, [None] * 4)


class TesteTudoJunto(BaseLoja):
    def test_mil_acontecimentos_com_a_rede_caindo_batem_no_fim(self):
        """Vendas, entradas, contagens, quedas e reaberturas sorteadas: no fim, todos veem o que há de verdade na prateleira."""
        sorte = random.Random(20270101)
        tres = self.novo("TRES", "Caixa 3")
        caixas, nomes = [self.um, self.dois, tres], ["A", "B", "C"]
        for c in caixas:
            for n in nomes:
                c.produto(n, qt=50)
        self.conversar(*caixas)
        prateleira = {n: 150 for n in nomes}
        for passo in range(350):
            c, n, que = sorte.choice(caixas), sorte.choice(nomes), sorte.random()
            if que < .5:
                q = sorte.randint(1, 3)
                c.caixa.estoque._mover(c.id(n), -q, "venda", permitir_negativo=True)
                prateleira[n] -= q
            elif que < .6:
                c.caixa.estoque._mover(c.id(n), 12, "entrada")
                prateleira[n] += 12
            elif que < .68:
                c.rede = not c.rede
            elif que < .72:
                c.conversa = Conversa(c.banco, c._falar)
            elif que < .76 and all(x.rede for x in caixas):      # contar só faz sentido com todos em dia
                self.conversar(*caixas, vezes=3)
                prateleira[n] = max(prateleira[n] + sorte.randint(-4, 4), 0)
                c.contar(n, prateleira[n])
            else:
                c.volta()
        for c in caixas:
            c.rede = True
        self.conversar(*caixas, vezes=5)
        for n in nomes:
            self.assertEqual([c.loja(n) for c in caixas], [prateleira[n]] * 3, n)


class TesteRede(BaseLoja):
    def servidor(self, senha=SENHA):
        s = ServidorDaLoja(str(self.pasta / f"{random.random()}.db"), senha, porta_livre(), "127.0.0.1")
        s.iniciar()
        self.addCleanup(s.parar)
        return s

    def pedido(self, **extra):
        return {"caixa": "X", "nome": "X", "ligacao": "a", "contador": 1, "produtos": [], **extra}

    def test_senha_errada_mensagem_repetida_e_lixo_sao_recusados(self):
        s = self.servidor()
        self.assertEqual(enviar("127.0.0.1", s.porta, SENHA, self.pedido())["caixas"], [])
        with self.assertRaisesRegex(ErroConversa, "senha"):
            enviar("127.0.0.1", s.porta, "OUTRA-SENHA-AQUI", self.pedido(contador=2))
        with self.assertRaises(ErroConversa):
            enviar("127.0.0.1", s.porta, SENHA, self.pedido())
        with self.assertRaises(ErroConversa):
            enviar("127.0.0.1", s.porta, SENHA, {"nada": 1})
        pacote = cofre.fechar(SENHA, self.pedido(nome="segredo"), b"pedido")
        self.assertNotIn(b"segredo", pacote)
        with self.assertRaises(cofre.ErroCofre):
            cofre.abrir(SENHA, pacote, b"resposta")

    def test_dois_computadores_com_a_mesma_licenca(self):
        s = self.servidor()
        enviar("127.0.0.1", s.porta, SENHA, self.pedido(ligacao="velho"))
        enviar("127.0.0.1", s.porta, SENHA, self.pedido(ligacao="novo"))
        with self.assertRaisesRegex(ErroConversa, "outro computador"):
            enviar("127.0.0.1", s.porta, SENHA, self.pedido(ligacao="velho", contador=2))
        enviar("127.0.0.1", s.porta, SENHA, self.pedido(ligacao="novo", contador=2))

    def test_acha_o_servidor_sozinho_so_com_a_senha_certa(self):
        s = self.servidor()
        self.assertEqual(procurar(SENHA, s.porta, ["127.0.0.1"], 3), "127.0.0.1")
        self.assertIsNone(procurar("OUTRA-SENHA-AQUI", s.porta, ["127.0.0.1"], .4))

    def test_servicos_de_verdade_e_servidor_que_cai_no_meio(self):
        self.um.produto("GIN", qt=3)
        self.dois.produto("GIN", qt=2)
        self.um.banco.cfg_set("loja_endereco", "127.0.0.1")
        porta = porta_livre()
        servicos = [ServicoDaLoja(c.banco.caminho, porta, "127.0.0.1", ritmo=.05) for c in (self.dois, self.um)]
        for s in servicos:
            s.iniciar()
            self.addCleanup(s.parar)

        def espera(condicao, prazo=20):
            fim = time.monotonic() + prazo
            while time.monotonic() < fim:
                if condicao():
                    return True
                time.sleep(.05)
            return False
        self.assertTrue(espera(lambda: self.um.loja("GIN") == 5 and self.dois.loja("GIN") == 5))
        servicos[0].parar()                                       # o computador servidor desligou
        inicio = time.monotonic()
        self.um.vender("GIN")
        self.assertLess(time.monotonic() - inicio, 2)             # a venda nem percebe
        self.assertEqual(self.um.loja("GIN"), 4)
        servicos[0].iniciar()
        self.assertTrue(espera(lambda: self.dois.loja("GIN") == 4))

    def test_vender_enquanto_o_servico_conversa_nao_trava(self):
        for n in range(300):
            self.um.produto(f"PRODUTO {n}")
        porta = porta_livre()
        self.um.banco.cfg_set("loja_papel", "servidor")
        servico = ServicoDaLoja(self.um.banco.caminho, porta, "127.0.0.1", ritmo=.01)
        servico.iniciar()
        self.addCleanup(servico.parar)
        pior = 0.0
        for n in range(25):
            t = time.monotonic()
            self.um.vender(f"PRODUTO {n}")
            pior = max(pior, time.monotonic() - t)
        self.assertLess(pior, 1.5)

    def test_configurar(self):
        with self.assertRaisesRegex(ErroNegocio, "senha"):
            configurar(self.um.banco, "servidor", "curta", "Caixa", "", self.um.adm)
        configurar(self.um.banco, "servidor", cofre.nova_senha(), "Balcão", "", self.um.adm)
        self.assertEqual(self.um.banco.cfg("loja_papel"), "servidor")
        with patch.dict(os.environ, {"PDV_EDICAO": "willrestaurante"}), self.assertRaises(ErroNegocio):
            configurar(self.um.banco, "servidor", SENHA, "Caixa", "", self.um.adm)


