"""Venda no celular e no tablet: só Pix no aparelho, dinheiro só no caixa central, nada se perde no Wi-Fi."""
import json
import os
import tempfile
import threading
import urllib.error
import urllib.request
from pathlib import Path
from unittest.mock import patch

from src.controllers.caixa_controller import CaixaController
from src.core import seguranca
from src.core.erros import ErroEstoqueInsuficiente, ErroNegocio
from src.database.conexao import BancoDados
from src.movel import servidor as servidor_movel
from src.movel.servico import configurar
from src.movel.servidor import ServidorMovel
from src.movel.vendas import VendasMovel
from src.pagamentos.mercadopago_pix import Cobranca
from tests.test_caixa import BaseCaixa
from tests.test_totem import ProvedorFalso


class ProvedorSemRede(ProvedorFalso):
    def consultar(self, provedor_id):
        return Cobranca(situacao=None)

    cancelar = consultar


class BaseMovel(BaseCaixa):
    def setUp(self):
        super().setUp()
        ambiente = patch.dict(os.environ, {"PDV_EDICAO": "willadega"})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        self.banco.cfg_set("servico_pct", "0")
        self.banco.executar("UPDATE operadores SET senha = ? WHERE id = ?", (seguranca.gerar_hash("caixa1"), self.adm))
        self.banco.executar("INSERT INTO operadores(nome, senha, ativo) VALUES ('BIA', ?, 1)", (seguranca.gerar_hash("venda1"),))
        self.bia = self.banco.valor("SELECT id FROM operadores WHERE nome = 'BIA'")
        self.provedor = ProvedorFalso()
        self.vendas = VendasMovel(self.banco, self.bia, self.provedor)
        self.n = 0

    def ligar_pix(self):
        for chave, valor in (("pix_integrado", "S"), ("pix_mp_token", "TESTE-LOCAL"), ("pix_email_pagador", "loja@exemplo.com.br")):
            self.banco.cfg_set(chave, valor)

    def pedido(self, destino="caixa", **extra):
        self.n += 1
        return {"chave": f"aparelho-de-teste-{self.n}", "destino": destino, "cliente": "João",
                "itens": [{"produto_id": self.skol, "quantidade": 3}], **extra}

    def venda(self, resposta):
        return self.banco.um("SELECT v.* FROM vendas v JOIN movel_vendas m ON m.venda_id = v.id WHERE m.id = ?", (resposta["id"],))

    def pagamentos(self):
        return self.banco.valor("SELECT COUNT(*) FROM pagamentos_venda")


class TesteVendasMovel(BaseMovel):
    def test_vai_para_a_fila_do_caixa_que_recebe_em_dinheiro(self):
        r = self.vendas.vender(self.pedido())
        self.assertEqual((r["situacao"], r["total_cent"], r["fechada"]), ("no_caixa", 2400, False))
        self.assertEqual(self.pagamentos(), 0)
        venda = self.venda(r)
        self.assertEqual((venda["operador_id"], venda["modalidade"]), (self.bia, "balcao"))
        self.assertIsNone(self.caixa.balcao_aberto())            # não aparece sozinha na tela do caixa
        fila = self.caixa.do_celular()
        self.assertEqual([(e["id"], e["total_cent"], e["quem"]) for e in fila], [(venda["id"], 2400, "BIA · João")])
        self.caixa.retomar_da_espera(venda["id"])
        self.assertEqual(self.caixa.do_celular(), [])
        self.assertEqual(self.caixa.balcao_aberto()["id"], venda["id"])
        self.pagar(venda["id"], "Dinheiro", 2400)
        self.caixa.fechar(venda["id"])
        self.assertEqual(self.venda(r)["turno_id"], self.turno)
        minhas = self.vendas.minhas()
        self.assertEqual((minhas["quantas"], minhas["total_cent"], minhas["pix_cent"]), (1, 2400, 0))

    def test_o_aparelho_nao_recebe_dinheiro(self):
        for destino in ("dinheiro", "pagar", None, "Dinheiro"):
            with self.subTest(destino=destino), self.assertRaises(ErroNegocio):
                self.vendas.vender(self.pedido(destino))
        self.vendas.vender(self.pedido(pagamentos=[{"forma": "Dinheiro", "valor_cent": 2400}], preco_cent=1))
        self.assertEqual(self.pagamentos(), 0)
        self.assertEqual(self.caixa.do_celular()[0]["total_cent"], 2400)

    def test_envio_repetido_nao_vende_duas_vezes(self):
        pedido = self.pedido()
        primeira, segunda = self.vendas.vender(pedido), self.vendas.vender(pedido)
        self.assertEqual(primeira["id"], segunda["id"])
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas"), 1)
        with self.assertRaises(ErroNegocio):
            VendasMovel(self.banco, self.adm, self.provedor).vender(pedido)

    def test_pix_confirmado_fecha_a_venda_uma_vez_so(self):
        self.ligar_pix()
        antes = self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (self.skol,))
        r = self.vendas.vender(self.pedido("pix"))
        self.assertEqual((r["situacao"], r["copia_cola"]), ("aguardando_pix", "000201PIXTESTE"))
        self.assertTrue(self.vendas.qr(r["id"]).startswith(b"\x89PNG"))
        self.assertEqual(self.vendas.consultar(r["id"])["situacao"], "aguardando_pix")
        self.assertEqual(self.caixa.do_celular(), [])
        self.provedor.situacao = "aprovado"
        for _ in range(3):
            pago = self.vendas.consultar(r["id"])
        self.vendas.varrer()
        self.assertEqual((pago["situacao"], pago["fechada"]), ("pago", True))
        self.assertIsNotNone(pago["cupom"])
        self.assertEqual(self.pagamentos(), 1)
        forma = self.banco.valor("SELECT t.tipo FROM pagamentos_venda p JOIN tipos_pagamento t ON t.id = p.tipo_pagamento_id")
        self.assertEqual(forma.upper(), "PIX")
        self.assertEqual(self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (self.skol,)), antes - 3)
        self.assertIsNone(self.vendas.qr(r["id"]))

    def test_sem_pix_ligado_recusa_e_nao_deixa_venda(self):
        self.assertFalse(self.vendas.situacao()["pix"])
        with self.assertRaisesRegex(ErroNegocio, "caixa"):
            self.vendas.vender(self.pedido("pix"))
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas"), 0)

    def test_banco_fora_ao_gerar_o_qr_desfaz_e_deixa_tentar_de_novo(self):
        self.ligar_pix()
        pedido = self.pedido("pix")
        with patch.object(self.provedor, "criar", side_effect=ErroNegocio("sem internet")), self.assertRaises(ErroNegocio):
            self.vendas.vender(pedido)
        self.assertEqual([self.banco.valor(f"SELECT COUNT(*) FROM {t}") for t in ("vendas", "itens_venda", "movel_vendas")], [0, 0, 0])
        self.assertEqual(self.vendas.vender(pedido)["situacao"], "aguardando_pix")

    def test_desistir_do_pix_cancela_ou_manda_para_o_caixa(self):
        self.ligar_pix()
        um = self.vendas.vender(self.pedido("pix"))
        self.assertTrue(self.vendas.cancelar(um["id"])["cancelada"])
        self.provedor.situacao = "pendente"
        dois = self.vendas.vender(self.pedido("pix"))
        self.assertEqual(self.vendas.mandar_para_o_caixa(dois["id"])["situacao"], "no_caixa")
        self.assertEqual(len(self.caixa.do_celular()), 1)
        with self.assertRaisesRegex(ErroNegocio, "caixa"):
            self.vendas.cancelar(dois["id"])

    def test_desistir_depois_que_o_cliente_pagou_fecha_em_vez_de_cancelar(self):
        self.ligar_pix()
        r = self.vendas.vender(self.pedido("pix"))
        self.provedor.situacao = "aprovado"
        self.assertEqual(self.vendas.cancelar(r["id"])["situacao"], "pago")
        self.assertEqual(self.pagamentos(), 1)

    def test_sem_internet_o_pix_nao_e_dado_como_cancelado(self):
        self.ligar_pix()
        r = self.vendas.vender(self.pedido("pix"))
        fora = VendasMovel(self.banco, self.bia, ProvedorSemRede())
        for acao in (fora.cancelar, fora.mandar_para_o_caixa):
            with self.assertRaisesRegex(ErroNegocio, "internet"):
                acao(r["id"])
        self.banco.executar("UPDATE movel_vendas SET criado_em = '2020-01-01 00:00:00'")
        fora.varrer()
        self.assertEqual(self.venda(r)["status"], "aberta")
        fila = self.caixa.do_celular()                            # o caixa enxerga, com o aviso
        self.assertTrue(fila[0]["pix_sem_resposta"])
        self.assertIn("PIX SEM RESPOSTA", fila[0]["resumo"])
        self.caixa.retomar_da_espera(fila[0]["id"])
        self.pagar(fila[0]["id"], "Dinheiro", 2400)
        self.caixa.fechar(fila[0]["id"])
        self.provedor.situacao = "aprovado"                      # o cliente tinha pago: aparece como Pix sem venda, não some
        self.vendas.varrer()
        self.assertEqual(self.pagamentos(), 1)
        self.assertEqual(len(self.vendas._pix().aprovados_sem_pagamento()), 1)

    def test_pix_esquecido_e_encerrado_pelo_caixa(self):
        self.ligar_pix()
        r = self.vendas.vender(self.pedido("pix"))
        self.banco.executar("UPDATE movel_vendas SET criado_em = '2020-01-01 00:00:00'")
        VendasMovel(self.banco, 0, self.provedor).varrer()
        self.assertEqual(self.venda(r)["status"], "cancelada")
        self.assertFalse(self.turnos.venda_em_andamento())

    def test_celular_desligado_com_pix_pago_fecha_pela_conferencia(self):
        self.ligar_pix()
        r = self.vendas.vender(self.pedido("pix"))
        self.provedor.situacao = "aprovado"
        VendasMovel(self.banco, 0, self.provedor).varrer()
        self.assertEqual(self.venda(r)["status"], "fechada")
        self.assertEqual(self.venda(r)["operador_id"], self.bia)

    def test_falta_de_estoque_avisa_antes_do_qr(self):
        self.ligar_pix()
        self.banco.cfg_set("permitir_venda_sem_estoque", "N")
        with self.assertRaises(ErroEstoqueInsuficiente):
            self.vendas.vender(self.pedido("pix", itens=[{"produto_id": self.skol, "quantidade": 101}]))
        self.assertEqual(self.provedor.criados, [])
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas"), 0)

    def test_sem_turno_aberto_nao_vende(self):
        self.turnos.fechar(self.turno, self.adm, 10000)
        self.assertFalse(self.vendas.situacao()["turno"])
        with self.assertRaises(ErroNegocio):
            self.vendas.vender(self.pedido())

    def test_turno_nao_fecha_com_venda_do_celular_aberta(self):
        self.vendas.vender(self.pedido())
        with self.assertRaises(ErroNegocio):
            self.turnos.fechar(self.turno, self.adm, 10000)

    def test_previa_faz_a_conta_e_nao_grava(self):
        conta = self.vendas.previa({"itens": [{"produto_id": self.skol, "quantidade": 2}, {"produto_id": self.agua, "quantidade": 1}]})
        self.assertEqual(conta, {"total_cent": 1950, "itens": [1600, 350]})
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas"), 0)

    def test_item_invalido_nao_deixa_venda_pela_metade(self):
        for ruim in ({"produto_id": 99999}, {"produto_id": self.agua, "quantidade": -1}, {"produto_id": self.agua, "quantidade": True},
                     {"produto_id": "1"}, {"produto_id": self.agua, "quantidade": float("nan")}, "x"):
            with self.subTest(ruim=ruim), self.assertRaises(ErroNegocio):
                self.vendas.vender(self.pedido(itens=[{"produto_id": self.skol, "quantidade": 1}, ruim]))
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas"), 0)

    def test_outro_operador_nao_mexe_na_venda(self):
        r = self.vendas.vender(self.pedido())
        with self.assertRaises(ErroNegocio):
            VendasMovel(self.banco, self.adm, self.provedor).consultar(r["id"])

    def test_gelada_e_catalogo(self):
        self.banco.executar("UPDATE produtos SET preco_gelada_cent = 900, cbarra = '7891991010573' WHERE id = ?", (self.skol,))
        skol = next(p for p in self.vendas.catalogo()["produtos"] if p["id"] == self.skol)
        self.assertEqual((skol["preco_cent"], skol["gelada_cent"]), (800, 900))
        self.assertIn("7891991010573", skol["codigos"])
        r = self.vendas.vender(self.pedido(itens=[{"produto_id": self.skol, "quantidade": 1, "gelada": True}]))
        self.assertEqual(r["total_cent"], 900)

    def test_so_liga_no_will_adega(self):
        with patch.dict(os.environ, {"PDV_EDICAO": "willrestaurante"}), self.assertRaises(ErroNegocio):
            configurar(self.banco, True, 8768, self.adm)
        with self.assertRaises(ErroNegocio):
            configurar(self.banco, True, 80, self.adm)


class BaseServidorMovel(BaseMovel):
    """A página de verdade, por HTTP, com o banco em arquivo e vários aparelhos ao mesmo tempo."""

    def setUp(self):
        super().setUp()
        configurar(self.banco, True, 8768, self.adm)
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.arquivo = str(Path(pasta.name) / "loja.db")
        copia = BancoDados(self.arquivo)
        self.banco.conexao.backup(copia.conexao)
        copia.fechar()
        self.servidor = ServidorMovel(self.arquivo, 0, "127.0.0.1", self.provedor)
        self.servidor.iniciar()
        self.addCleanup(self.servidor.parar)
        self.base = f"http://127.0.0.1:{self.servidor.porta}/vender/"

    def pedir(self, caminho, dados=None, cookie="", **cabecalhos):
        cab = {"Cookie": cookie, **cabecalhos}
        if dados is not None:
            cab = {"Content-Type": "application/json", "X-Totem-Acao": "1", **cab}
        pedido = urllib.request.Request(self.base + caminho, None if dados is None else json.dumps(dados).encode(), cab)
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(pedido, timeout=20) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as erro:
            return erro.code, erro.read(), erro.headers

    def entrar(self, nome="BIA", senha="venda1"):
        status, _corpo, cab = self.pedir("api/entrar", {"nome": nome, "senha": senha})
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", cab["Set-Cookie"])
        return cab["Set-Cookie"].split(";")[0]


class TesteServidorMovel(BaseServidorMovel):
    def test_pagina_abre_e_dados_so_com_login(self):
        for arquivo in ("", "app.js", "estilo.css", "cores.css", "manifest.json"):
            self.assertEqual(self.pedir(arquivo)[0], 200, arquivo)
        for caminho in ("api/inicio", "api/catalogo", "api/minhas", "foto/1", "qr/1", "api/venda/1"):
            self.assertEqual(self.pedir(caminho)[0], 401, caminho)
        self.assertEqual(self.pedir("api/vender", {})[0], 401)
        self.assertEqual(self.pedir("../loja.db")[0], 404)
        self.assertEqual(self.pedir("%2e%2e/servidor.py")[0], 404)

    def test_login_errado_nao_conta_quem_existe(self):
        errada, nao_existe = self.pedir("api/entrar", {"nome": "BIA", "senha": "x"}), self.pedir("api/entrar", {"nome": "ZE", "senha": "x"})
        self.assertEqual((errada[0], errada[1]), (401, nao_existe[1]))

    def test_pedido_de_outro_site_e_recusado(self):
        cookie = self.entrar()
        self.assertEqual(self.pedir("api/vender", self.pedido(), cookie, Origin="http://outro.site")[0], 403)
        self.assertEqual(self.pedir("api/vender", self.pedido(), cookie, **{"X-Totem-Acao": "0"})[0], 403)

    def test_operador_desativado_perde_o_acesso_na_hora(self):
        cookie = self.entrar()
        self.assertEqual(self.pedir("api/inicio", cookie=cookie)[0], 200)
        banco = BancoDados(self.arquivo, semear=False)
        banco.executar("UPDATE operadores SET ativo = 0 WHERE nome = 'BIA'")
        banco.fechar()
        self.assertEqual(self.pedir("api/inicio", cookie=cookie)[0], 401)

    def test_sair_encerra_a_sessao(self):
        cookie = self.entrar()
        self.assertEqual(self.pedir("api/sair", {}, cookie)[0], 200)
        self.assertEqual(self.pedir("api/inicio", cookie=cookie)[0], 401)

    def test_varios_aparelhos_vendendo_juntos(self):
        cookies, erros = [self.entrar(), self.entrar("ADM", "caixa1")], []

        def vender(n):
            pedido = {"chave": f"aparelho-junto-{n:04d}", "destino": "caixa", "itens": [{"produto_id": self.skol, "quantidade": 1}]}
            for _ in range(2):                                   # cada um manda duas vezes, como num Wi-Fi ruim
                status, corpo, _c = self.pedir("api/vender", pedido, cookies[n % 2])
                if status != 200:
                    erros.append((status, corpo))
        fios = [threading.Thread(target=vender, args=(n,)) for n in range(12)]
        for f in fios:
            f.start()
        for f in fios:
            f.join(60)
        self.assertEqual(erros, [])
        banco = BancoDados(self.arquivo, semear=False)
        self.addCleanup(banco.fechar)
        self.assertEqual(banco.valor("SELECT COUNT(*) FROM vendas"), 12)
        self.assertEqual(len(CaixaController(banco, self.adm).do_celular()), 12)

    def test_duas_conferencias_ao_mesmo_tempo_lancam_um_pagamento(self):
        banco = BancoDados(self.arquivo, semear=False)
        self.addCleanup(banco.fechar)
        for chave, valor in (("pix_integrado", "S"), ("pix_mp_token", "TESTE-LOCAL"), ("pix_email_pagador", "loja@exemplo.com.br")):
            banco.cfg_set(chave, valor)
        cookie = self.entrar()
        status, corpo, _ = self.pedir("api/vender", self.pedido("pix"), cookie)
        self.assertEqual(status, 200)
        numero = json.loads(corpo)["id"]
        self.assertEqual(self.pedir(f"qr/{numero}", cookie=cookie)[2]["Content-Type"], "image/png")
        self.provedor.situacao = "aprovado"
        saidas = []
        fios = [threading.Thread(target=lambda: saidas.append(self.pedir(f"api/venda/{numero}", cookie=cookie)[0])) for _ in range(6)]
        for f in fios:
            f.start()
        for f in fios:
            f.join(60)
        self.assertEqual(saidas, [200] * 6)
        self.assertEqual(banco.valor("SELECT COUNT(*) FROM pagamentos_venda"), 1)

    def test_desligar_no_caixa_fecha_a_porta_para_todos(self):
        cookie = self.entrar()
        banco = BancoDados(self.arquivo, semear=False)
        banco.cfg_set("movel_ativo", "N")
        banco.fechar()
        self.assertEqual(self.pedir("api/inicio", cookie=cookie)[0], 403)

    def test_cores_da_casa_sao_so_cores(self):
        css = servidor_movel.cores_css()
        self.assertIn("--acao:#", css)
        self.assertEqual(css.count("prefers-color-scheme:dark"), 1)
