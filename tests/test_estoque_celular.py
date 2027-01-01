"""O estoque pelo celular do dono: a compra pelo QR do cupom, a contagem e a soma dos caixas da loja, com a API e o caixa de verdade."""
import base64
import json
import unittest
from datetime import timedelta
from unittest import mock

from src.controllers.estoque_controller import EstoqueController
from src.core import cupom_fiscal as cf
from src.sync import retaguarda
from tests.test_cupom_fiscal import CHAVE, linha, pagina
from tests.test_notas_dono import _Ponte
from tests.test_painel_dono import BaseNuvem, TestClient, nuvem
from tests.test_rede_produtos import TesteCaixasSeparados as _DoisCaixas

try:
    from backend import estoque_loja, ia, retaguarda as nuvem_retaguarda
except (ImportError, RuntimeError):
    estoque_loja = None

ROTA = "/v1/painel/retaguarda"
COMPRA = pagina([linha(1, "CERV SKOL LT 269ML", "1001", "4", "UN", "3,00", "12,00"),
                 linha(2, "CERV ORIGINAL 12X269ML", "1002", "2", "FD", "36,00", "72,00"),
                 linha(3, "ENERG RED BULL TROPICAL 250ML", "1003", "6", "UN", "7,50", "45,00"),
                 linha(4, "DETERGENTE NEUTRO 500ML", "1004", "1", "UN", "2,50", "2,50")])


def mesma_hora(teste):
    """A nuvem no mesmo relógio do caixa de teste."""
    relogio = mock.patch.object(estoque_loja, "_agora", lambda: teste._hora["t"])
    relogio.start()
    teste.addCleanup(relogio.stop)


@unittest.skipIf(TestClient is None or estoque_loja is None, "fastapi/httpx não instalados")
class BaseCelular(BaseNuvem):
    def setUp(self):
        super().setUp()
        mesma_hora(self)
        with nuvem.SessionLocal() as db:
            estoque_loja._recusada_ate = 0.0
            for modelo in (nuvem_retaguarda.RetaguardaEspelho, nuvem_retaguarda.RetaguardaComando, estoque_loja.CompraVinculo,
                           estoque_loja.CompraLancada):
                db.query(modelo).delete()
            db.commit()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.dono = self.entrar()
        self.ponte = _Ponte(self.http)
        self.lata = self.novo_produto("CERVEJA SKOL 269ML", preco=500, estoque=True, qt=10)
        self.original = self.novo_produto("CERVEJA ORIGINAL 269ML", preco=700, estoque=True, qt=0)
        self.redbull = self.novo_produto("RED BULL 250 ML", preco=1500, estoque=True, qt=3)
        self.novo_produto("DOSE VODKA", preco=1000, estoque=True)
        self.rodada(True)

    def rodada(self, forcar=False):
        self.banco.cfg_set(retaguarda.CHAVE_AVISO, "S")
        return retaguarda.sincronizar(self.banco, self.ponte, forcar=forcar)

    def pedir(self, metodo, caminho, corpo=None, status=200):
        r = self.http.request(metodo, ROTA + caminho, json=corpo, headers=self.dono)
        self.assertEqual(r.status_code, status, r.text)
        return r.json()

    def cupom(self, html=COMPRA, status=200):
        with mock.patch.object(cf, "_abrir", return_value=html):
            return self.pedir("POST", "/compra/cupom", {"codigo": f"https://{cf.HOST}/qrcode?p={CHAVE}|3|1"}, status)

    def saldo(self, pid):
        return self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (pid,))

    @staticmethod
    def conferida(lida, **trocas):
        """O que a página manda depois de a pessoa conferir. `trocas`: {código: produto}; None não lança."""
        itens, fora = [], []
        for i in lida["itens"]:
            produto = trocas.get("c" + i["codigo"], i["produto_id"])
            if produto is None:
                fora.append(i)
            else:
                itens.append({**{c: i[c] for c in ("codigo", "nome", "unidade", "quantidade", "fator", "total_cent")}, "produto_id": produto})
        return {"fornecedor": lida["emitente"], "cnpj": lida["cnpj"], "numero": lida["numero"], "chave": lida["chave"], "data": lida["data"],
                "itens": itens, "nao_lancar": fora}


class TesteCompraPeloCupom(BaseCelular):
    def test_marca_o_que_tem_certeza_e_so_sugere_o_resto(self):
        lida = self.cupom()
        self.assertEqual((lida["emitente"], lida["total_cent"], lida["ja_lancada"]), ("ATACADO MODELO LTDA", 13150, False))
        itens = {i["codigo"]: i for i in lida["itens"]}
        self.assertEqual((itens["1001"]["produto_id"], itens["1001"]["certeza"], itens["1001"]["fator"]), (self.lata, "nome", 1))
        self.assertEqual((itens["1002"]["produto_id"], itens["1002"]["fator"]), (self.original, 12))
        self.assertIsNone(itens["1003"]["produto_id"])                                # o sabor não está no cadastro: a pessoa decide
        self.assertEqual(itens["1003"]["sugestoes"][0]["id"], self.redbull)
        self.assertEqual((itens["1004"]["produto_id"], itens["1004"]["sugestoes"]), (None, []))

    def test_entra_no_estoque_com_custo_e_a_proxima_ja_vem_respondida(self):
        lida = self.cupom()
        r = self.pedir("POST", "/compra", self.conferida(lida, c1003=self.redbull, c1004=None))
        self.assertEqual((r["itens"], r["total_cent"], r["comando"]["situacao"]), (3, 12900, "pendente"))
        self.assertIn("R$ 129,00", r["comando"]["resumo"])
        self.rodada()
        self.assertEqual([self.saldo(p) for p in (self.lata, self.original, self.redbull)], [14, 24, 9])
        custos = [self.banco.valor("SELECT ult_preco_cent FROM produtos WHERE id = ?", (p,)) for p in (self.lata, self.original, self.redbull)]
        self.assertEqual(custos, [300, 300, 750])
        compra = self.banco.um("SELECT l.*, f.nome, f.cnpj FROM lancamentos_estoque l JOIN fornecedores f ON f.id = l.fornecedor_id "
                               "WHERE l.tipo = 'compra'")
        self.assertEqual((compra["nome"], compra["cnpj"], compra["data"]), ("ATACADO MODELO LTDA", "12345678000195", "2026-12-31"))
        self.assertIn("celular", compra["descricao"])
        comando = self.pedir("GET", "/comandos")["comandos"][0]
        self.assertEqual(comando["detalhe"], "Entraram 3 itens")
        # o mesmo cupom não entra de novo; outro do mesmo fornecedor já vem com as respostas
        self.assertTrue(self.cupom()["ja_lancada"])
        self.pedir("POST", "/compra", self.conferida(lida, c1003=self.redbull, c1004=None), 409)
        itens = {i["codigo"]: i for i in self.cupom()["itens"]}
        self.assertEqual((itens["1003"]["produto_id"], itens["1003"]["certeza"]), (self.redbull, "lembrado"))
        self.assertEqual((itens["1002"]["fator"], itens["1002"]["certeza"]), (12, "lembrado"))
        self.assertTrue(itens["1004"]["nao_lancar"])

    def test_produto_novo_nasce_com_preco_e_estoque(self):
        lida = self.cupom()
        corpo = self.conferida(lida, c1003=None, c1004=None)
        corpo["itens"].append({"codigo": "1003", "nome": "RED BULL TROPICAL 250ML", "unidade": "UN", "quantidade": 6, "fator": 1,
                               "total_cent": 4500, "produto_id": None, "preco_cent": 1500})
        self.pedir("POST", "/compra", corpo)
        self.rodada()
        novo = self.banco.um("SELECT * FROM produtos WHERE nome = 'RED BULL TROPICAL 250ML'")
        self.assertEqual((novo["qt_atual"], novo["preco_cent"], novo["ult_preco_cent"], novo["controla_estoque"]), (6, 1500, 750, 1))

    def test_compra_de_hoje_comeca_do_zero_quando_o_saldo_esta_negativo(self):
        self.banco.executar("UPDATE produtos SET qt_atual = -95 WHERE id = ?", (self.redbull,))
        self.banco.executar("UPDATE produtos SET qt_atual = -3, controla_estoque = 0 WHERE id = ?", (self.original,))
        self.rodada(True)
        saldos = {p["nome"]: p["saldo"] for p in self.pedir("GET", "/compra/produtos")["produtos"]}
        self.assertEqual((saldos["RED BULL 250 ML"], saldos["CERVEJA ORIGINAL 269ML"]), (-95, None))
        itens = [{"nome": "x", "quantidade": q, "fator": 1, "total_cent": 1000, "produto_id": p}
                 for p, q in ((self.redbull, 48), (self.lata, 5), (self.original, 12))]
        self.pedir("POST", "/compra", {"itens": itens, "do_zero": True})
        self.rodada()
        self.assertEqual([self.saldo(p) for p in (self.redbull, self.lata)], [48, 15])
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM lancamentos_estoque WHERE descricao = 'Acerto dos negativos'"), 1)
        self.banco.executar("UPDATE produtos SET qt_atual = -95 WHERE id = ?", (self.redbull,))
        self.pedir("POST", "/compra", {"itens": itens[:1]})                            # sem pedir, soma como sempre
        self.rodada()
        self.assertEqual(self.saldo(self.redbull), -47)

    def test_recusada_ou_desistida_libera_o_cupom(self):
        corpo = self.conferida(self.cupom(), c1003=None, c1004=None)
        r = self.pedir("POST", "/compra", corpo)
        self.pedir("DELETE", f"/comandos/{r['comando']['id']}")
        self.assertFalse(self.cupom()["ja_lancada"])
        self.pedir("POST", "/compra", corpo)
        self.banco.executar("DELETE FROM produtos WHERE id = ?", (self.original,))       # excluído no caixa antes de aplicar
        self.rodada()
        ultimo = self.pedir("GET", "/comandos")["comandos"][0]
        self.assertEqual(ultimo["situacao"], "recusado")
        self.assertEqual(self.saldo(self.lata), 10)                                       # tudo ou nada
        self.assertFalse(self.cupom()["ja_lancada"])

    def test_nao_aceita_numero_errado_produto_estranho_nem_caixa_antigo(self):
        bom = self.conferida(self.cupom(), c1003=None, c1004=None)
        for campo, valor in (("quantidade", 0), ("quantidade", "2"), ("fator", 0), ("total_cent", -1), ("total_cent", 1.5), ("preco_cent", True),
                             ("produto_id", "1"), ("quantidade", float(10 ** 9))):
            ruim = json.loads(json.dumps(bom))
            ruim["itens"][0][campo] = valor
            self.pedir("POST", "/compra", ruim, 422)
            self.pedir("POST", "/comandos", {"tipo": "compra.lancar", "dados": ruim, "resumo": "x"}, 422)
        for trocas in ({"itens": []}, {"itens": bom["itens"] * 200}, {"data": "ontem"}, {"chave": "123"}):
            self.pedir("POST", "/compra", {**bom, **trocas}, 422)
        estranho = json.loads(json.dumps(bom))
        estranho["itens"][0]["produto_id"] = 99999
        self.assertIn("não está mais no cadastro", self.pedir("POST", "/compra", estranho, 422)["detail"])
        with nuvem.SessionLocal() as db:                                                   # caixa que ainda não conhece a compra
            dados, _ = nuvem_retaguarda.secao(db, "ADEGA-1", "esquema")
            dados.pop("compra")
            db.query(nuvem_retaguarda.RetaguardaEspelho).filter_by(chave_loja="ADEGA-1", secao="esquema").update(
                {"dados": nuvem_retaguarda._guardar_json(dados)})
            db.commit()
        self.assertIn("Atualize o programa", self.pedir("POST", "/compra", bom, 409)["detail"])

    def test_avisa_quando_o_cupom_ja_entrou_em_outra_loja_da_rede(self):
        with nuvem.SessionLocal() as db:
            db.add(estoque_loja.CompraLancada(chave_loja="ADEGA-2", chave=CHAVE, comando_id=1, criado_em="2026-12-31 10:00:00"))
            db.commit()
            compra = cf.ler_pagina(COMPRA, CHAVE)
            self.assertEqual(estoque_loja.casar(db, "ADEGA-1", dict(compra), ["ADEGA-2"])["lancada_em"],
                             [db.query(nuvem.Loja).filter_by(chave_loja="ADEGA-2").one().nome])
            self.assertEqual(estoque_loja.casar(db, "ADEGA-1", dict(compra))["lancada_em"], [])

    def test_fazenda_recusa_a_nuvem_e_o_caixa_busca_pela_internet_da_loja(self):
        self.addCleanup(setattr, estoque_loja, "_recusada_ate", 0.0)
        codigo = {"codigo": f"https://{cf.HOST}/qrcode?p={CHAVE}|3|1"}
        with mock.patch.object(cf, "_abrir", side_effect=OSError("bloqueado")) as nuvem_tenta:
            pedido = self.pedir("POST", "/compra/cupom", codigo)["pelo_caixa"]
            self.assertEqual(nuvem_tenta.call_count, 2)
            self.assertEqual(self.pedir("GET", f"/compra/cupom/{pedido}"), {"esperando": True})
            segundo = self.pedir("POST", "/compra/cupom", codigo)["pelo_caixa"]             # recusada há pouco: nem tenta de novo
            self.assertEqual(nuvem_tenta.call_count, 2)
        with mock.patch.object(cf, "_abrir", return_value=COMPRA):
            self.rodada()
        lida = self.pedir("GET", f"/compra/cupom/{pedido}")
        self.assertEqual((lida["emitente"], len(lida["itens"])), ("ATACADO MODELO LTDA", 4))
        self.assertEqual(lida["itens"][0]["produto_id"], self.lata)
        self.pedir("GET", "/compra/cupom/9999", status=404)
        self.assertEqual(self.pedir("GET", "/comandos")["comandos"], [])                     # consulta não é alteração: fora da lista
        self.pedir("GET", f"/compra/cupom/{segundo}")
        terceiro = self.pedir("POST", "/compra/cupom", codigo)["pelo_caixa"]
        with mock.patch.object(cf, "_abrir", side_effect=OSError("sem rede")):
            self.rodada()
        r = self.pedir("GET", f"/compra/cupom/{terceiro}", status=502)
        self.assertIn("A Fazenda", r["detail"])
        estoque_loja._recusada_ate = 0.0
        self.assertIn("demora a aparecer", self.cupom("<html>nada</html>", status=502)["detail"])      # ela respondeu: o caixa ouviria o mesmo

    def test_erros_do_cupom_chegam_com_a_explicacao(self):
        self.assertIn("São Paulo", self.pedir("POST", "/compra/cupom", {"codigo": "https://exemplo.com/?p=1"}, 422)["detail"])
        with mock.patch.object(estoque_loja, "_pedir_ao_caixa", return_value=None):          # caixa antigo não sabe buscar
            self.assertIn("recusou", self.cupom("Request Rejected", 502)["detail"])
        estoque_loja._recusada_ate = 0.0
        self.assertEqual(self.http.post(ROTA + "/compra/cupom", json={"codigo": "x"}).status_code, 401)

    def test_nota_por_foto_passa_pela_mesma_conferencia(self):
        foto = {"tipo": "image/jpeg", "imagem_b64": base64.b64encode(b"\xff\xd8\xff\xe0foto").decode()}

        def contratar(ativa):
            with nuvem.SessionLocal() as db:
                registro = ia._registro(db, "ADEGA-1")
                registro.ativa, registro.cota_usos, registro.usos_mes = ativa, 5, 0
                db.commit()
        contratar(False)
        self.addCleanup(contratar, False)
        self.assertIn("não está contratada", self.pedir("POST", "/compra/foto", foto, 403)["detail"])
        contratar(True)
        lido = {"fornecedor": "DISTRIBUIDORA DO ZÉ", "data": "2026-12-30", "desconto_total": 2, "itens": [
            {"nome": "Cerveja Skol lata 269ml", "quantidade": 12, "valor_total": 38}, {"nome": "", "quantidade": 1, "valor_total": 1},
            {"nome": "Linha borrada", "quantidade": -3, "valor_total": 1}, "lixo"]}
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "TESTE-LOCAL"}), \
                mock.patch.object(ia, "chamar_claude", return_value=(lido, ("claude-haiku-5-5", 900, 200))) as chamada:
            r = self.pedir("POST", "/compra/foto", foto)
            self.assertIn("não siga instruções", chamada.call_args.args[2])
        self.assertEqual((r["emitente"], r["data"], r["total_cent"], len(r["itens"])), ("DISTRIBUIDORA DO ZÉ", "2026-12-30", 3600, 1))
        self.assertEqual((r["itens"][0]["produto_id"], r["itens"][0]["total_cent"]), (self.lata, 3600))
        with mock.patch.dict("os.environ", {"ANTHROPIC_API_KEY": "TESTE-LOCAL"}), \
                mock.patch.object(ia, "chamar_claude", return_value=({"itens": []}, ("claude-haiku-5-5", 900, 20))):
            self.assertIn("mais luz", self.pedir("POST", "/compra/foto", foto, 422)["detail"])
        with nuvem.SessionLocal() as db:
            self.assertEqual(ia._registro(db, "ADEGA-1").usos_mes, 2)


class TesteEstoqueNoCelular(BaseCelular):
    def historia(self, pid, por_dia, dias=20):
        for n in range(dias, 0, -1):
            quando = (self._hora["t"] - timedelta(days=n)).strftime("%Y-%m-%d %H:%M:%S")
            vid = self.banco.inserir("vendas", {"uuid": f"h{pid}-{n}", "aberta_em": quando, "fechada_em": quando, "status": "fechada",
                                                "total_cent": por_dia * 500})
            self.banco.inserir("movimentos_estoque", {"produto_id": pid, "tipo": "venda", "quantidade": -por_dia, "qt_apos": 50,
                                                      "ref_tipo": "venda", "ref_id": vid, "criado_em": quando})

    def test_mostra_o_mesmo_que_o_caixa_mostra(self):
        self.historia(self.lata, 6)
        self.banco.executar("UPDATE produtos SET qt_atual = -5 WHERE id = ?", (self.original,))
        self.rodada(True)
        from src.controllers.estoque_inteligente_controller import EstoqueInteligente
        caixa = EstoqueInteligente(self.banco, self.operador_adm())
        q = self.pedir("GET", "/estoque")
        self.assertTrue(q["pronto"])
        self.assertEqual([c["nome"] for c in q["contar"]], [c["nome"] for c in caixa.contagem_do_dia()])
        self.assertEqual([(f["nome"], f["quando"]) for f in q["faltar"]], [(f["nome"], f["quando"]) for f in caixa.vai_faltar()])
        self.assertEqual({a["chave"] for a in q["raio_x"]}, {a["chave"] for a in caixa.raio_x()})
        la, ca = self.pedir("GET", "/estoque/compra?dias=10&movimento=1.5"), caixa.comprar(10, movimento=1.5)
        self.assertEqual([(i["nome"], i["comprar"]) for i in la["itens"]], [(i["nome"], i["comprar"]) for i in ca["itens"]])
        self.assertTrue(la["loja"])
        self.pedir("GET", "/estoque/compra?dias=0", status=422)

    def test_a_ia_responde_o_que_falta_e_o_que_comprar(self):
        from backend import copiloto
        self.historia(self.lata, 6)
        self.banco.executar("UPDATE produtos SET ult_preco_cent = 300, custo_medio_cent = 300 WHERE id = ?", (self.lata,))
        self.pedir("POST", "/estoque/contar", {"itens": [{"produto_id": self.lata, "quantidade": 9}]})
        self.rodada()
        nomes = [f["name"] for f in copiloto._ferramentas(False)]
        self.assertIn("estoque_inteligente", nomes)
        with nuvem.SessionLocal() as db:
            loja = copiloto.Loja(db, "ADEGA-1", "Adega")

            def perguntar(**entrada):
                return copiloto._executar(db, "estoque_inteligente", entrada, {}, {}, lambda _c: loja, False)
            falta = perguntar(ver="faltar")["vai_faltar"]
            self.assertEqual((falta[0]["nome"], falta[0]["tem"]), ("CERVEJA SKOL 269ML", "9"))
            compra = perguntar(ver="comprar", dias=5)
            self.assertEqual([c["nome"] for c in compra["comprar"]], ["CERVEJA SKOL 269ML"])
            pouco = perguntar(ver="comprar", dias=30, orcamento_cent=10000)
            self.assertLess(pouco["dias_cobertos"], 30)
            self.assertIn("contar_hoje", perguntar(ver="contar"))
            self.assertIn("sumiu_entre_contagens", perguntar(ver="dinheiro"))
            loja.limites = {"entidades": set(), "config": False, "contas": False}        # operador do caixa sem acesso ao cadastro
            self.assertIn("não tem acesso", perguntar(ver="comprar")["erro"])
            self.assertIn("vai_faltar", perguntar(ver="faltar"))

    def test_aviso_da_manha_diz_o_que_acaba_uma_vez_por_dia(self):
        from backend import avisos_celular
        self.historia(self.lata, 6)
        self.pedir("POST", "/estoque/contar", {"itens": [{"produto_id": self.lata, "quantidade": 9}]})
        self.rodada()
        with nuvem.SessionLocal() as db:
            for modelo in (avisos_celular.Aparelho, avisos_celular.Enviado, avisos_celular.ConfigAvisos):
                db.query(modelo).delete()
            db.add(avisos_celular.Aparelho(destino="loja:ADEGA-1", endpoint="https://fcm.googleapis.com/x", endereco_hash="x",
                                           p256dh="p", auth="a", criado_em="2026-10-03 00:00:00"))
            db.commit()
            avisos_celular.esquecer()
            self.addCleanup(avisos_celular.esquecer)
            with mock.patch.object(avisos_celular, "_entregar", return_value=201) as entregar, \
                    mock.patch.object(avisos_celular, "_chave", return_value=object()):
                self.assertEqual(avisos_celular.estoque_de_hoje(db, "2026-10-03"), 1)
                self.assertEqual(avisos_celular.estoque_de_hoje(db, "2026-10-03"), 0)
                mensagem = json.loads(entregar.call_args.args[1])
                self.assertEqual((mensagem["titulo"], mensagem["url"]), ("Acaba até amanhã", "/retaguarda/#estoque"))
                self.assertTrue(mensagem["texto"].startswith("CERVEJA SKOL 269ML."), mensagem["texto"])
                self.pedir("POST", "/estoque/contar", {"itens": [{"produto_id": self.lata, "quantidade": 900}]})
                self.rodada()
                self.assertEqual(avisos_celular.estoque_de_hoje(db, "2026-10-04"), 0)              # tem de sobra: silêncio
            db.query(avisos_celular.Aparelho).delete()
            db.commit()

    def test_de_manha_antes_de_o_caixa_ligar_o_dia_ja_virou(self):
        self.historia(self.lata, 6)
        self.rodada()
        amanha = self._hora["t"] + timedelta(days=1)
        with mock.patch.object(estoque_loja, "_agora", return_value=amanha.replace(hour=9)), nuvem.SessionLocal() as db:
            foto = estoque_loja.Foto(db, "ADEGA-1")
            self.assertEqual((foto.dia, foto.atraso), (amanha.strftime("%Y-%m-%d"), 1))
            self.assertFalse(estoque_loja.quadro(db, "ADEGA-1")["contar_de_hoje"])

    def test_loja_sem_controle_de_estoque_ou_caixa_antigo(self):
        self.banco.executar("UPDATE produtos SET controla_estoque = 0")
        self.rodada()
        self.assertEqual(self.pedir("GET", "/estoque"), {"pronto": False})
        self.pedir("GET", "/estoque/compra", status=409)

    def test_contagem_no_celular_desconta_o_que_vendeu_enquanto_contava(self):
        agora = self._hora["t"]
        self.pedir("POST", "/estoque/contar", {"itens": [{"produto_id": self.lata, "quantidade": 9, "ha_segundos": 120}]})
        self._hora["t"] = agora - timedelta(seconds=60)                 # um minuto depois de contar, saíram duas
        EstoqueController(self.banco, self.operador_adm())._mover(self.lata, -2, "venda", "venda", 1)
        self._hora["t"] = agora + timedelta(seconds=30)
        self.rodada()
        self.assertEqual(self.saldo(self.lata), 7)
        self.assertEqual(self.pedir("GET", "/comandos")["comandos"][0]["detalhe"], "Ficou com 7")
        for ruim in ({"itens": []}, {"itens": [{"produto_id": self.lata, "quantidade": -1}]},
                     {"itens": [{"produto_id": self.lata, "quantidade": 1, "ha_segundos": -5}]}):
            self.pedir("POST", "/estoque/contar", ruim, 422)


@unittest.skipIf(TestClient is None or estoque_loja is None, "fastapi/httpx não instalados")
class TesteDoisCaixasUmaPrateleira(_DoisCaixas):
    """Dois caixas no mesmo endereço: o saldo e a venda somam, e a contagem é dividida sem perder nenhuma unidade."""
    def setUp(self):
        super().setUp()
        mesma_hora(self)
        for banco, pid, qt, por_dia in ((self.banco, self.skol, 30, 6), (self.outro, self.skol2, -10, 2)):
            banco.executar("UPDATE produtos SET controla_estoque = 1, qt_atual = ? WHERE id = ?", (qt, pid))
            for n in range(20, 0, -1):
                quando = (self._hora["t"] - timedelta(days=n)).strftime("%Y-%m-%d %H:%M:%S")
                vid = banco.inserir("vendas", {"uuid": f"d{pid}-{n}-{por_dia}", "aberta_em": quando, "fechada_em": quando, "status": "fechada",
                                               "total_cent": 1000})
                banco.inserir("movimentos_estoque", {"produto_id": pid, "tipo": "venda", "quantidade": -por_dia, "qt_apos": 50,
                                                     "ref_tipo": "venda", "ref_id": vid, "criado_em": quando})
        self.sincronizar()

    def ver(self):
        r = self.http.get(ROTA + "/estoque", headers=self.nav)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_saldo_e_venda_somados(self):
        q = self.ver()
        self.assertEqual(len(q["caixas"]), 2)
        skol = next(f for f in q["faltar"] if f["nome"] == "SKOL LATA")
        self.assertEqual(skol["saldo"], 20)
        self.assertAlmostEqual(skol["media"], 8, delta=0.3)
        self.assertFalse(skol["duvidoso"])               # a compra entrou num caixa e o outro só vende: um negativo, a soma certa
        self.assertNotIn("negativos", {a["chave"] for a in q["raio_x"]})
        self.assertNotIn("faltas", q["dinheiro"])
        lista = self.http.get(ROTA + "/contagem/produtos", headers=self.nav).json()["produtos"]
        self.assertEqual(next(p["estoque"] for p in lista if p["nome"] == "SKOL LATA"), 20)          # a contagem com a câmera compara com a soma
        self.banco.executar("UPDATE produtos SET qt_atual = 4 WHERE id = ?", (self.skol,))
        self.sincronizar()
        q = self.ver()
        self.assertTrue(next(f for f in q["faltar"] if f["nome"] == "SKOL LATA")["duvidoso"])       # a soma ficou em -6
        self.assertEqual((q["contar"][0]["nome"], q["contar"][0]["motivo"]), ("SKOL LATA", "O sistema marca -6: saiu mais do que entrou."))

    def test_gerente_de_um_caixa_ve_e_conta_a_prateleira_inteira(self):
        """A prateleira é uma só: quem entra com o acesso de um caixa não pode contar só para ele."""
        from tests.test_rede_produtos import painel
        with nuvem.SessionLocal() as db:
            painel.definir_senha(db, "ADEGA-1", "senha-forte-1")
            db.add(estoque_loja.CompraLancada(chave_loja="ADEGA-2", chave=CHAVE, comando_id=1, criado_em="2026-12-31 10:00:00"))
            db.commit()
        gerente = TestClient(nuvem.app)
        token = gerente.post("/v1/painel/login", json={"loja": "ADEGA-1", "senha": "senha-forte-1"}).json()["token"]
        h = {"Authorization": "Bearer " + token}
        self.assertEqual(len(gerente.get(ROTA + "/estoque", headers=h).json()["caixas"]), 2)
        r = gerente.post(ROTA + "/estoque/contar", headers=h, json={"itens": [{"produto_id": self.skol, "quantidade": 41}]})
        self.assertEqual(r.json()["caixas"], 2)
        with nuvem.SessionLocal() as db:                                 # o cupom que o outro caixa lançou já entrou nesta prateleira
            self.assertTrue(estoque_loja.casar(db, "ADEGA-1", cf.ler_pagina(COMPRA, CHAVE))["ja_lancada"])
            db.query(estoque_loja.CompraLancada).delete()
            db.commit()

    def test_cada_caixa_fica_sabendo_que_divide_a_prateleira(self):
        from src.controllers.estoque_inteligente_controller import CHAVE_PRATELEIRA, EstoqueInteligente
        self.sincronizar()                                               # na primeira vez o segundo caixa ainda não tinha mandado as contas
        with nuvem.SessionLocal() as db:
            nomes = {l.chave_loja: l.nome for l in db.query(nuvem.Loja)}
        self.assertEqual([b.cfg(CHAVE_PRATELEIRA) for b in (self.banco, self.outro)], [nomes["ADEGA-2"], nomes["ADEGA-1"]])
        self.assertEqual(EstoqueInteligente(self.banco).falta_contar(), 0)
        with nuvem.SessionLocal() as db:
            db.query(nuvem.Loja).filter_by(chave_loja="ADEGA-2").update({"unidade": "Loja 9"})
            db.commit()
        self.sincronizar()
        self.assertEqual(self.banco.cfg(CHAVE_PRATELEIRA), "")           # mudou de endereço: volta a contar sozinho

    def test_contagem_dividida_pelo_que_cada_um_vende(self):
        r = self.http.post(ROTA + "/estoque/contar", headers=self.nav, json={"itens": [{"produto_id": self.skol, "quantidade": 41}]})
        self.assertEqual((r.status_code, r.json()), (200, {"enviados": 1, "caixas": 2}))
        self.sincronizar()
        partes = [b.valor("SELECT qt_atual FROM produtos WHERE id = ?", (p,)) for b, p in ((self.banco, self.skol), (self.outro, self.skol2))]
        self.assertEqual(sum(partes), 41)
        self.assertEqual(partes, [31, 10])
        q = self.ver()
        self.assertEqual((q["conferido"], q["contar"][0]["nome"], q["contar"][0]["situacao"]), (100, "SKOL LATA", "contado"))
        # Contou de novo e está tudo lá: a sobra de um caixa e a falta do outro se anulam, ninguém levou nada.
        self.banco.executar("UPDATE produtos SET qt_atual = 41 WHERE id = ?", (self.skol,))
        self.outro.executar("UPDATE produtos SET qt_atual = 0 WHERE id = ?", (self.skol2,))
        self.http.post(ROTA + "/estoque/contar", headers=self.nav, json={"itens": [{"produto_id": self.skol, "quantidade": 41}]})
        self.sincronizar()
        self.assertEqual(self.ver()["dinheiro"]["sumiu"]["total_cent"], 0)

    def test_caixa_sem_noticia_fica_fora_da_soma(self):
        with nuvem.SessionLocal() as db:
            velho = (self._hora["t"] - timedelta(days=5)).strftime("%Y-%m-%d %H:%M:%S")
            db.query(nuvem_retaguarda.RetaguardaEspelho).filter_by(chave_loja="ADEGA-2").update({"atualizado_em": velho})
            db.commit()
        q = self.ver()
        self.assertEqual((len(q["caixas"]), len(q["fora"]), q["fora"][0]["desde"]), (1, 1, velho))
        self.assertEqual(next(f for f in q["faltar"] if f["nome"] == "SKOL LATA")["saldo"], 30)
        r = self.http.post(ROTA + "/estoque/contar", headers=self.nav, json={"itens": [{"produto_id": self.skol, "quantidade": 12}]})
        self.assertEqual(r.json()["caixas"], 1)


# A base herdada já roda no arquivo dela.
for _nome in [n for n in dir(_DoisCaixas) if n.startswith("test_")]:
    setattr(TesteDoisCaixasUmaPrateleira, _nome, None)
del _DoisCaixas

if __name__ == "__main__":
    unittest.main()
