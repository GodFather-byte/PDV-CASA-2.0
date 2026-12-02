"""Vendas do caderno: a planilha sobe pela retaguarda e o caixa lança cada venda no dia dela, sem turno, sem cupom,
sem baixa de estoque e sem nota fiscal."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import base64
import unittest
from datetime import date

from src.controllers.relatorio_controller import RelatorioController as RelatorioVendas
from src.controllers.retaguarda_controller import RetaguardaController
from src.core import formatacao as fmt
from tests.base import BaseTeste
from tests.test_painel_dono import BaseNuvem, TestClient, nuvem

try:
    from backend import retaguarda as nuvem_retaguarda, vendas_caderno
except (ImportError, RuntimeError):
    nuvem_retaguarda = vendas_caderno = None


def b64(texto: str) -> str:
    return base64.b64encode(texto.encode("utf-8")).decode()


class TesteCaixaLancaOCaderno(BaseTeste):
    def setUp(self):
        super().setUp()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.controle = RetaguardaController(self.banco)
        self.skol = self.novo_produto("SKOL LATA", preco=500)
        self.gelo = self.novo_produto("GELO", preco=800)
        self.banco.executar("UPDATE produtos SET codigo = '77' WHERE id = ?", (self.gelo,))
        self.estoque_antes = self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (self.skol,))

    def aplicar(self, ident, vendas):
        return self.controle.aplicar({"id": ident, "tipo": "vendas.caderno", "dados": {"vendas": vendas},
                                      "resumo": "caderno", "autor": "fornecedor"})

    def vendas_caderno(self):
        return [dict(v) for v in self.banco.todos("SELECT * FROM vendas WHERE origem = 'caderno' ORDER BY fechada_em")]

    def test_lanca_no_dia_certo_sem_turno_estoque_nem_cupom(self):
        d1, d2 = fmt.somar_dias(fmt.hoje(), -40), fmt.somar_dias(fmt.hoje(), -39)
        r = self.aplicar(1, [
            {"data": d1, "hora": "20:30", "numero": "1", "pagamento": "pix",
             "itens": [{"produto": "skol lata", "quantidade": 6, "preco_cent": None},
                       {"codigo": "77", "produto": "", "quantidade": 1, "preco_cent": 1000}]},
            {"data": d2, "hora": "12:00", "numero": "", "pagamento": "",
             "itens": [{"produto": "Gelo", "quantidade": 2, "preco_cent": None}]},
        ])
        self.assertEqual(r["situacao"], "aplicado", r)
        self.assertIn("2 vendas do caderno", r["detalhe"])
        v = self.vendas_caderno()
        self.assertEqual([x["fechada_em"] for x in v], [d1 + " 20:30:00", d2 + " 12:00:00"])
        self.assertEqual([x["total_cent"] for x in v], [6 * 500 + 1000, 1600])
        self.assertTrue(all(x["turno_id"] is None and x["cupom"] is None and x["status"] == "fechada" for x in v))
        self.assertEqual(v[0]["apelido"], "Caderno nº 1")
        pag = self.banco.um("""SELECT t.tipo FROM pagamentos_venda p JOIN tipos_pagamento t ON t.id = p.tipo_pagamento_id
                               WHERE p.venda_id = ?""", (v[0]["id"],))
        self.assertIn("PIX", pag["tipo"].upper())
        self.assertEqual(self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (self.skol,)), self.estoque_antes)
        # Relatório do período pega; o turno de hoje não.
        rel = RelatorioVendas(self.banco)
        do_dia = rel.cupons({"de": d1, "ate": d1})
        self.assertEqual([c["cupom"] for c in do_dia], ["Caderno"])
        self.assertEqual(rel.cupons({"turno_atual": True}), [])
        # O mesmo comando de novo não duplica.
        self.aplicar(1, [{"data": d1, "itens": [{"produto": "GELO", "quantidade": 1}]}])
        self.assertEqual(len(self.vendas_caderno()), 2)

    def test_produto_que_nao_existe_recusa_o_lote_inteiro(self):
        r = self.aplicar(2, [
            {"data": fmt.somar_dias(fmt.hoje(), -40), "itens": [{"produto": "SKOL LATA", "quantidade": 1}]},
            {"data": fmt.somar_dias(fmt.hoje(), -40), "numero": "9", "itens": [{"produto": "CACHAÇA INVENTADA", "quantidade": 1}]},
        ])
        self.assertEqual(r["situacao"], "recusado")
        self.assertIn("CACHAÇA INVENTADA", r["detalhe"])
        self.assertIn("Nada foi lançado", r["detalhe"])
        self.assertEqual(self.vendas_caderno(), [])

    def test_data_no_futuro_e_pagamento_desconhecido_recusam(self):
        amanha = fmt.somar_dias(fmt.hoje(), 1)
        r = self.aplicar(3, [{"data": amanha, "itens": [{"produto": "GELO", "quantidade": 1}]}])
        self.assertEqual(r["situacao"], "recusado")
        self.assertIn("futuro", r["detalhe"])
        r = self.aplicar(4, [{"data": fmt.somar_dias(fmt.hoje(), -40), "pagamento": "cheque pré", "itens": [{"produto": "GELO", "quantidade": 1}]}])
        self.assertEqual(r["situacao"], "recusado")
        self.assertIn("forma de pagamento", r["detalhe"])

    def test_nfce_nao_pega_venda_do_caderno(self):
        from src.controllers.fiscal_controller import FiscalController
        self.banco.cfg_set("nfce_ativada_em", "2026-01-01 00:00:00")
        self.aplicar(5, [{"data": fmt.somar_dias(fmt.hoje(), -40), "itens": [{"produto": "GELO", "quantidade": 1}]}])
        fiscal = FiscalController(self.banco)
        if fiscal.ambiente() is None:
            self.skipTest("NFC-e não configurada neste teste")
        fiscal.registrar_novas()
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM nfce_notas"), 0)


@unittest.skipIf(vendas_caderno is None, "Dependências da nuvem ausentes")
class TesteLeituraDaPlanilha(unittest.TestCase):
    def test_agrupa_por_data_e_numero_e_aponta_os_erros(self):
        csv = ("Data;Hora;Venda;Produto;Qtd;Preço;Pagamento\n"
               "15/10/2026;20:30;1;CERVEJA LATA;6;5,00;Pix\n"
               "15/10/2026;20:30;1;GELO;1;;Pix\n"
               "16/10/26;;;REFRI 2L;2;R$ 12,50;\n"
               "45000;;;AGUA;1;3;dinheiro\n"
               "31/02/2026;;;X;1;1;\n"
               "15/10/2099;;;Y;1;1;\n")
        r = vendas_caderno.ler("caderno.csv", b64(csv), hoje=date(2026, 12, 2))
        self.assertEqual(r["total_erros"], 2)
        self.assertEqual([e["linha"] for e in r["erros"]], [6, 7])
        datas = [(v["data"], len(v["itens"])) for v in r["vendas"]]
        self.assertEqual(datas, [("2023-03-15", 1), ("2026-10-15", 2), ("2026-10-16", 1)])   # 45000 = data do Excel
        primeira = r["vendas"][1]
        self.assertEqual((primeira["hora"], primeira["pagamento"], primeira["numero"]), ("20:30", "Pix", "1"))
        self.assertEqual([i["preco_cent"] for i in primeira["itens"]], [500, None])
        self.assertEqual(r["vendas"][2]["itens"][0]["preco_cent"], 1250)

    def test_total_vira_preco_unitario_e_falta_coluna(self):
        r = vendas_caderno.ler("x.csv", b64("data,produto,quantidade,total\n01/11/2026,GELO,4,32\n"), hoje=date(2026, 12, 2))
        self.assertEqual(r["vendas"][0]["itens"][0]["preco_cent"], 800)
        with self.assertRaises(Exception):
            vendas_caderno.ler("x.csv", b64("produto;quantidade\nGELO;1\n"))

    def test_confere_com_o_cadastro_do_caixa(self):
        vendas = [{"itens": [{"produto": "gelo", "codigo": "", "quantidade": 2, "preco_cent": None},
                             {"produto": "", "codigo": "12", "quantidade": 1, "preco_cent": 300},
                             {"produto": "PINGA", "codigo": "", "quantidade": 1, "preco_cent": 100}]}]
        espelho = {"campos": ["id", "codigo", "nome", "preco_cent"], "linhas": [[1, "11", "GELO", 800], [2, "12", "ÁGUA", 400]]}
        r = vendas_caderno.conferir_produtos(vendas, espelho)
        self.assertTrue(r["conferido"])
        self.assertEqual(r["nao_achados"], ["PINGA"])
        self.assertEqual(vendas[0]["total_cent"], 2 * 800 + 300)
        self.assertEqual(vendas[0]["itens"][1]["nome_caixa"], "ÁGUA")


@unittest.skipIf(TestClient is None or vendas_caderno is None, "fastapi/httpx não instalados")
class TestePrevia(BaseNuvem):
    def test_previa_pela_retaguarda_do_dono(self):
        from tests.test_notas_dono import _Ponte
        from src.sync import retaguarda
        with nuvem.SessionLocal() as db:
            db.query(nuvem_retaguarda.RetaguardaEspelho).delete()
            db.query(nuvem_retaguarda.RetaguardaComando).delete()
            db.commit()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.novo_produto("GELO", preco=800)
        dono = self.entrar()
        retaguarda.sincronizar(self.banco, _Ponte(self.http), forcar=True)
        dia = fmt.fmt_data(fmt.somar_dias(fmt.hoje(), -20))
        r = self.http.post("/v1/painel/retaguarda/caderno/planilha", headers={**dono, "X-PDV-Painel": "1"},
                           json={"nome": "c.csv", "conteudo": b64(f"Data;Produto;Qtd\n{dia};gelo;2\n{dia};PINGA;1\n")})
        self.assertEqual(r.status_code, 200, r.text)
        corpo = r.json()
        self.assertEqual(len(corpo["vendas"]), 2)
        self.assertTrue(corpo["conferido"])
        self.assertEqual(corpo["nao_achados"], ["PINGA"])
        envio = self.http.post("/v1/painel/retaguarda/comandos", headers={**dono, "X-PDV-Painel": "1"},
                               json={"tipo": "vendas.caderno", "dados": {"vendas": [corpo["vendas"][0]]}, "resumo": "caderno"})
        self.assertEqual(envio.status_code, 200, envio.text)
        retaguarda.sincronizar(self.banco, _Ponte(self.http), forcar=True)
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas WHERE origem = 'caderno'"), 1)


class TesteTela(unittest.TestCase):
    def test_tela_na_retaguarda(self):
        from pathlib import Path
        js = (Path(__file__).resolve().parents[1] / "backend/retaguarda_web/app.js").read_text(encoding="utf-8")
        self.assertIn('botao("caderno", "Vendas do caderno")', js)
        self.assertIn('"/caderno/planilha"', js)
        self.assertIn('tipo: "vendas.caderno"', js)


if __name__ == "__main__":
    unittest.main()
