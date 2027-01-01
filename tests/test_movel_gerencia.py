"""Supervisor e cozinha pelo celular: o saldo muda no caixa com o nível certo, e a comanda sai uma vez só."""
import json
import ssl
import tempfile
import urllib.request
from pathlib import Path

from src.core.erros import ErroNegocio, ErroPermissao
from src.database.conexao import BancoDados
from src.movel import tls
from src.movel.cozinha import Cozinha
from src.movel.gerencia import Gerencia
from tests.test_movel import BaseMovel, BaseServidorMovel


class TesteGerencia(BaseMovel):
    def setUp(self):
        super().setUp()
        self.g = Gerencia(self.banco, self.adm)

    def saldo(self, pid):
        return self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (pid,))

    def test_contar_muda_o_saldo_e_guarda_quem_contou(self):
        r = self.g.contar({"produto_id": self.skol, "quantidade": 93})
        self.assertEqual((r["antes"], r["ficou"], r["diferenca"]), (100, 93, -7))
        self.assertEqual(self.saldo(self.skol), 93)
        self.assertEqual(self.g.contar({"produto_id": self.skol, "quantidade": 0})["ficou"], 0)

    def test_entrada_e_perda(self):
        self.assertEqual(self.g.mover({"tipo": "entrada", "produto_id": self.skol, "quantidade": 24})["ficou"], 124)
        self.assertEqual(self.g.mover({"tipo": "quebra", "produto_id": self.skol, "quantidade": 4})["ficou"], 120)
        for ruim in ({"tipo": "compra", "quantidade": 1}, {"tipo": "entrada", "quantidade": 0}, {"tipo": "entrada", "quantidade": "1"}):
            with self.assertRaises(ErroNegocio):
                self.g.mover({"produto_id": self.skol, **ruim})

    def test_caixa_sem_nivel_nao_mexe_em_nada(self):
        bia = Gerencia(self.banco, self.bia)
        dados = {"produto_id": self.skol, "quantidade": 1, "preco_cent": 1, "codigo": "7891149103102", "tipo": "entrada"}
        for acao in ("contar", "mover", "preco", "barras", "cadastrar", "achar", "pesquisar"):
            with self.subTest(acao=acao), self.assertRaises(ErroPermissao):
                getattr(bia, acao)(dados)
        self.assertEqual(self.saldo(self.skol), 100)

    def test_preco_codigo_e_produto_novo(self):
        self.assertEqual(self.g.preco({"produto_id": self.skol, "preco_cent": 1250})["preco_cent"], 1250)
        self.g.barras({"produto_id": self.skol, "codigo": "7891149103102"})
        self.assertEqual(self.g.achar({"codigo": "7891149103102"})["id"], self.skol)
        with self.assertRaisesRegex(ErroNegocio, "SKOL"):
            self.g.barras({"produto_id": self.agua, "codigo": "7891149103102"})
        sub = self.banco.valor("SELECT MIN(id) FROM subgrupos")
        novo = self.g.cadastrar({"nome": "Tônica", "codigo": "7894900050011", "preco_cent": 600, "categoria_id": sub, "quantidade": 12})
        self.assertEqual((novo["preco_cent"], novo["saldo"], novo["barras"]), (600, 12, "7894900050011"))
        for ruim in (0, -5, 1.5, None, "600", 10**9):
            with self.assertRaises(ErroNegocio):
                self.g.preco({"produto_id": self.skol, "preco_cent": ruim})


class TesteCozinhaMovel(BaseMovel):
    def setUp(self):
        super().setUp()
        grupo = self.banco.inserir("grupos", {"nome": "LANCHES"})
        sub = self.banco.inserir("subgrupos", {"nome": "LANCHES", "grupo_id": grupo, "impressora_remota": 1})
        self.lanche = self.novo_produto("X-SALADA", 2800, subgrupo_id=sub)
        self.banco.cfg_set("cozinha_ao_pagar", "S")
        self.cozinha = Cozinha(self.banco, self.adm)

    def vender(self, pagar=True):
        r = self.vendas.vender(self.pedido(itens=[{"produto_id": self.lanche, "quantidade": 2, "observacao": "sem cebola"},
                                                  {"produto_id": self.skol, "quantidade": 1}]))
        vid = self.venda(r)["id"]
        if pagar:
            self.caixa.retomar_da_espera(vid)
            self.pagar(vid, "Dinheiro", r["total_cent"])
            self.caixa.fechar(vid)
        return r, vid

    def test_so_o_lanche_e_so_depois_de_pago(self):
        _r, vid = self.vender(pagar=False)
        self.assertEqual(self.cozinha.pedidos()["pedidos"], [])
        self.caixa.retomar_da_espera(vid)
        self.pagar(vid, "Dinheiro", 6400)
        self.caixa.fechar(vid)
        p = self.cozinha.pedidos()["pedidos"][0]
        self.assertEqual((p["cliente"], p["pago"], p["situacao"]), ("João", True, "pendente"))
        self.assertEqual([(i["nome"], i["quantidade"], i["observacao"]) for i in p["itens"]], [("X-SALADA", 2, "sem cebola")])

    def test_comanda_sai_uma_vez_e_reimprime_quando_pedem(self):
        _r, vid = self.vender()
        texto = self.cozinha.comanda(vid)["texto"]
        self.assertIn("X-SALADA", texto)
        self.assertIn("Cliente: João", texto)
        self.assertNotIn("SKOL", texto)
        self.assertEqual(self.cozinha.comanda(vid)["texto"], "")
        self.assertIn("2a VIA", self.cozinha.comanda(vid, de_novo=True)["texto"])
        self.assertTrue(self.cozinha.pedidos()["pedidos"][0]["impressa"])

    def test_ligar_a_impressora_nao_despeja_o_que_ja_estava_na_tela(self):
        _r, velho = self.vender()
        self.cozinha.ligar_impressao()
        self.assertEqual(self.cozinha.comanda(velho)["texto"], "")
        _r, novo = self.vender()
        self.assertNotEqual(self.cozinha.comanda(novo)["texto"], "")

    def test_pronto_sai_da_tela_e_avisa_quem_vendeu(self):
        r, vid = self.vender()
        self.assertEqual(self.vendas.consultar(r["id"])["cozinha"], "na fila")
        self.cozinha.marcar(vid, "em_preparo")
        self.assertEqual(self.vendas.consultar(r["id"])["cozinha"], "preparando")
        self.assertEqual(self.cozinha.marcar(vid, "entregue")["pedidos"], [])
        self.assertEqual(self.vendas.consultar(r["id"])["cozinha"], "pronto")

    def test_pedido_de_ontem_e_cancelado_nao_aparecem(self):
        _r, ontem = self.vender()
        self.banco.executar("UPDATE itens_venda SET criado_em = '2020-01-01 00:00:00' WHERE venda_id = ?", (ontem,))
        self.banco.cfg_set("cozinha_ao_pagar", "N")
        _r, cancelada = self.vender(pagar=False)
        self.caixa.retomar_da_espera(cancelada)
        self.caixa.cancelar_venda(cancelada, "teste")
        self.assertEqual(self.cozinha.pedidos()["pedidos"], [])
        with self.assertRaises(ErroNegocio):
            self.cozinha.comanda(cancelada)


class TesteServidorGerencia(BaseServidorMovel):
    def test_senha_de_supervisor_libera_so_este_aparelho(self):
        bia, outra = self.entrar(), self.entrar()
        conta = {"chave": "conta-1", "produto_id": self.skol, "quantidade": 50}
        self.assertEqual(self.pedir("api/gerencia/contar", conta, bia)[0], 403)
        self.assertEqual(self.pedir("api/gerencia/entrar", {"senha": "errada"}, bia)[0], 400)
        self.assertEqual(self.pedir("api/gerencia/entrar", {"senha": "venda1"}, bia)[0], 400)      # a dela não é de supervisor
        self.assertEqual(self.pedir("api/gerencia/entrar", {"senha": "caixa1"}, bia)[0], 200)
        self.assertEqual(self.pedir("api/gerencia/contar", conta, bia)[0], 200)
        self.assertEqual(self.pedir("api/gerencia/contar", conta, outra)[0], 403)
        self.assertEqual(self.pedir("api/gerencia/sair", {}, bia)[0], 200)
        self.assertEqual(self.pedir("api/gerencia/contar", {**conta, "chave": "conta-2"}, bia)[0], 403)
        banco = BancoDados(self.arquivo, semear=False)
        self.addCleanup(banco.fechar)
        self.assertEqual(banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (self.skol,)), 50)

    def test_senha_vence_e_entrada_repetida_soma_uma_vez(self):
        bia = self.entrar()
        self.pedir("api/gerencia/entrar", {"senha": "caixa1"}, bia)
        chegou = {"chave": "chegou-1", "tipo": "entrada", "produto_id": self.skol, "quantidade": 12}
        for _ in range(3):
            status, corpo, _c = self.pedir("api/gerencia/mover", chegou, bia)
            self.assertEqual((status, json.loads(corpo)["ficou"]), (200, 112))
        token = bia.split("=")[1]
        self.servidor._liberados[token] = (self.servidor._liberados[token][0], 0)
        self.assertEqual(self.pedir("api/gerencia/mover", {**chegou, "chave": "chegou-2"}, bia)[0], 403)

    def test_cozinha_e_leitor_pelo_endereco(self):
        bia = self.entrar()
        self.assertEqual(self.pedir("api/cozinha")[0], 401)
        self.assertEqual(json.loads(self.pedir("api/cozinha", cookie=bia)[1])["pedidos"], [])
        self.assertEqual(self.pedir("api/cozinha/comanda", {"venda_id": 999}, bia)[0], 400)
        _s, corpo, cab = self.pedir("leitor/zxing_reader.wasm")
        self.assertEqual((corpo[:4], cab["Content-Type"]), (b"\0asm", "application/wasm"))

    def test_https_para_a_camera(self):
        self.assertGreater(self.servidor.porta_https, 0)
        contexto = ssl.create_default_context(cafile=str(Path(self.arquivo).parent / "movel_https.pem"))
        contexto.check_hostname = False
        abrir = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=contexto))
        with abrir.open(f"https://127.0.0.1:{self.servidor.porta_https}/vender/", timeout=10) as r:
            self.assertEqual(r.status, 200)


class TesteCertificado(BaseMovel):
    def test_continua_o_mesmo_entre_aberturas(self):
        with tempfile.TemporaryDirectory() as pasta:
            primeiro = tls.arquivo(Path(pasta)).read_bytes()
            self.assertEqual(tls.arquivo(Path(pasta)).read_bytes(), primeiro)
            (Path(pasta) / "movel_https.pem").write_bytes(b"estragado")
            self.assertIn(b"CERTIFICATE", tls.arquivo(Path(pasta)).read_bytes())
