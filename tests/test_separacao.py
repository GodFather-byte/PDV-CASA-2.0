"""Separação do dinheiro: mercadoria, taxa, comissão, despesa, a conferir e lucro. A conta fecha sempre."""
import unittest
from datetime import date
from unittest import mock

from tests.test_painel_dono import BaseNuvem, TestClient, cabecalho, nuvem

try:
    from backend import avisos_celular, separacao
except (ImportError, RuntimeError):
    separacao = None


def venda(uuid="v1", total=2000, itens=None, pagamentos=None, **k):
    return {"uuid": uuid, "status": "fechada", "dia": "2026-10-03", "fechada_em": "2026-10-03 12:00:00", "total_cent": total,
            "desconto_cent": 0, "modalidade": "balcao", "itens": itens or [], "pagamentos": pagamentos or [], **k}


def item(nome="SKOL", total=2000, custo=1200, **k):
    return {"nome": nome, "quantidade": 1, "total_cent": total, "custo_linha_cent": custo, "cancelado": 0, **k}


@unittest.skipIf(TestClient is None or separacao is None, "fastapi/httpx não instalados")
class TesteConta(unittest.TestCase):
    DIA = date(2026, 10, 3)

    def fecha(self, s):
        self.assertEqual(s["vendas_cent"], sum(p["valor_cent"] for p in s["partes"]), s["partes"])
        return s

    def calcular(self, vendas, dias=True, **cfg):
        return self.fecha(separacao.calcular(vendas, cfg, *((self.DIA, self.DIA) if dias else ())))

    def test_mercadoria_e_lucro(self):
        s = self.calcular([venda(itens=[item()])])
        self.assertEqual((s["mercadoria_cent"], s["lucro_cent"], s["cobertura_pct"]), (1200, 800, 100.0))

    def test_produto_sem_custo_nao_vira_lucro_ate_o_dono_dizer_que_e_servico(self):
        vendas = [venda(total=7000, itens=[item(), item("SHOW", 5000, 0)])]
        s = self.calcular(vendas)
        self.assertEqual((s["conferir_cent"], s["lucro_cent"]), (5000, 800))
        self.assertEqual(s["sem_custo"], [{"nome": "SHOW", "codigo": "", "valor_cent": 5000, "quantidade": 1.0}])
        s = self.calcular(vendas, servicos=["show"])
        self.assertEqual((s["conferir_cent"], s["lucro_cent"], s["sem_custo"]), (0, 5800, []))

    def test_taxa_da_maquininha_por_forma_e_troco_fora(self):
        s = self.calcular([venda(itens=[item()], pagamentos=[{"tipo": "Cartão Débito", "valor_cent": 1000, "troco_cent": 0},
                                                             {"tipo": "Dinheiro", "valor_cent": 5000, "troco_cent": 4000}])],
                          taxas={"cartao debito": 199})
        self.assertEqual((s["taxas_cent"], s["lucro_cent"]), (20, 780))
        self.assertEqual({f["tipo"]: (f["valor_cent"], f["taxa_cent"]) for f in s["formas"]},
                         {"Cartão Débito": (1000, 20), "Dinheiro": (1000, 0)})

    def test_despesa_do_mes_dividida_pelos_dias_que_ja_passaram(self):
        d = [{"nome": "Aluguel", "valor_cent": 310000}]                       # outubro tem 31 dias: R$ 100 por dia
        self.assertEqual(separacao.despesas_do_periodo(d, self.DIA, self.DIA), 10000)
        self.assertEqual(separacao.despesas_do_periodo(d, date(2026, 10, 1), date(2026, 10, 31), self.DIA), 30000)
        self.assertEqual(separacao.despesas_do_periodo(d, date(2026, 9, 30), date(2026, 10, 1)), 10333 + 10000)
        self.assertEqual(self.calcular([venda(itens=[item()])], despesas=d)["lucro_cent"], 800 - 10000)
        self.assertEqual(self.calcular([venda(itens=[item()])], dias=False, despesas=d)["lucro_cent"], 800)   # um turno

    def test_desconto_devolucao_comissao_e_cancelado(self):
        s = self.calcular([venda(total=6300, desconto_cent=700, itens=[item(), item("SHOW", 5000, 0)])])
        self.assertEqual((s["conferir_cent"], s["lucro_cent"]), (4500, 600))
        s = self.calcular([venda(itens=[item(comissao_cent=300), item("ERRO", 9000, 100, cancelado=1)]),
                           {**venda("x", 5000), "status": "cancelada"}])
        self.assertEqual((s["comissoes_cent"], s["lucro_cent"], s["vendas_cent"]), (300, 500, 2000))
        s = self.fecha(separacao.calcular([venda(itens=[item()]), venda("b", itens=[item()])], {}, self.DIA, self.DIA,
                                          {"valor_cent": 2000, "custo_cent": 1200}))
        self.assertEqual((s["vendas_cent"], s["mercadoria_cent"], s["lucro_cent"]), (2000, 1200, 800))

    def test_caixa_antigo_que_so_manda_o_custo_unitario(self):
        s = self.calcular([venda(itens=[{"nome": "SKOL", "quantidade": 2, "total_cent": 2000, "custo_unit_cent": 600}])])
        self.assertEqual(s["mercadoria_cent"], 1200)

    def test_sem_venda_nao_divide_por_zero(self):
        s = separacao.calcular([], {}, self.DIA, self.DIA)
        self.assertEqual((s["lucro_cent"], s["cobertura_pct"], separacao.linhas_de_texto(s)), (0, 100.0, []))

    def test_validacao_do_que_o_dono_digita(self):
        for ruim in ({"taxas": {"Pix": 3001}}, {"taxas": {"Pix": "1"}}, {"despesas": [{"nome": "", "valor_cent": 1}]},
                     {"despesas": [{"nome": "Luz", "valor_cent": 0}]}, {"despesas": "x"}, {"servicos": "x"}):
            with self.assertRaises(separacao.HTTPException, msg=str(ruim)):
                separacao.validar(ruim)
        self.assertEqual(separacao.validar({"taxas": {"Cartão  Débito": 199, "Pix": 0}}), {"taxas": {"cartao debito": 199}})


@unittest.skipIf(TestClient is None or separacao is None, "fastapi/httpx não instalados")
class TesteNoPainel(BaseNuvem):
    def setUp(self):
        super().setUp()
        self.dono = self.entrar()
        r = self.http.post("/v1/painel/envio", headers=cabecalho(), json={"vendas": [
            venda(itens=[item()], pagamentos=[{"tipo": "Pix", "valor_cent": 2000, "troco_cent": 0}])]})
        self.assertEqual(r.status_code, 200, r.text)
        self.addCleanup(self._limpar)

    @staticmethod
    def _limpar():
        with nuvem.SessionLocal() as db:
            db.query(separacao.ConfigSeparacao).delete()
            for m in (avisos_celular.Aparelho, avisos_celular.Enviado, avisos_celular.ConfigAvisos):
                db.query(m).delete()
            db.commit()
        avisos_celular.esquecer()

    def lucro(self):
        return self.http.get("/v1/painel/lucro?de=2026-10-03&ate=2026-10-03", headers=self.dono).json()["separacao"]

    def test_config_vale_no_relatorio_e_no_resumo_do_dia(self):
        self.assertEqual((self.lucro()["mercadoria_cent"], self.lucro()["lucro_cent"]), (1200, 800))
        r = self.http.post("/v1/painel/separacao/config", json={"taxas": {"Pix": 100}, "email": True}, headers=self.dono)
        self.assertEqual((r.status_code, r.json()["config"]["taxas"], r.json()["lojas"]), (200, {"pix": 100}, 1))
        self.http.post("/v1/painel/separacao/config", json={"servicos": ["Show"]}, headers=self.dono)      # não apaga as taxas
        s = self.lucro()
        self.assertEqual((s["taxas_cent"], s["lucro_cent"], s["config"]["servicos"]), (20, 780, ["show"]))
        resumo = self.http.get("/v1/painel/resumo?dia=2026-10-03", headers=self.dono).json()["separacao"]
        self.assertEqual((resumo["lucro_cent"], "sem_custo" in resumo), (780, False))
        self.assertEqual(self.http.post("/v1/painel/separacao/config", json={}, headers=self.dono).status_code, 422)
        self.assertEqual(self.http.post("/v1/painel/separacao/config", json={"email": 1}).status_code, 401)

    def test_custo_informado_depois_vale_para_a_venda_que_ja_saiu(self):
        self.http.post("/v1/painel/envio", headers=cabecalho(), json={"vendas": [
            venda("v2", 3000, [item("GIN DOSE", 3000, 0, quantidade=2)])]})
        self.assertEqual([p["nome"] for p in self.lucro()["sem_custo"]], ["GIN DOSE"])
        r = self.http.post("/v1/painel/separacao/custo", json={"nome": "Gin dose", "custo_cent": 500}, headers=self.dono)
        self.assertEqual((r.status_code, r.json()["enviados"]), (200, 0))              # esta loja não ligou a retaguarda
        s = self.lucro()
        self.assertEqual((s["mercadoria_cent"], s["estimado_cent"], s["conferir_cent"], s["lucro_cent"]), (2200, 1000, 0, 2800))
        self.http.post("/v1/painel/separacao/custo", json={"nome": "GIN DOSE", "servico": True}, headers=self.dono)
        self.assertIn("gin dose", self.lucro()["config"]["servicos"])
        for ruim in ({"nome": "", "custo_cent": 1}, {"nome": "X"}, {"nome": "X", "custo_cent": "5"}):
            self.assertEqual(self.http.post("/v1/painel/separacao/custo", json=ruim, headers=self.dono).status_code, 422)

    def test_resumo_de_ontem_no_celular_uma_vez_com_o_lucro(self):
        with nuvem.SessionLocal() as db:
            db.add(avisos_celular.Aparelho(destino="loja:ADEGA-1", endpoint="https://fcm.googleapis.com/x", endereco_hash="x",
                                           p256dh="p", auth="a", criado_em="2026-10-03 00:00:00"))
            db.commit()
            avisos_celular.esquecer()
            with mock.patch.object(avisos_celular, "_entregar", return_value=201) as entregar, \
                    mock.patch.object(avisos_celular, "_chave", return_value=object()):
                self.assertEqual(avisos_celular.resumo_de_ontem(db, "2026-10-03"), 1)
                self.assertEqual(avisos_celular.resumo_de_ontem(db, "2026-10-03"), 0)
                self.assertEqual(avisos_celular.resumo_de_ontem(db, "2026-10-02"), 0)          # dia sem venda não avisa
        mensagem = entregar.call_args.args[1]
        self.assertIn("Ontem vendeu R$ 20,00", mensagem)
        self.assertIn("lucro R$ 8,00", mensagem)


if __name__ == "__main__":
    unittest.main()
