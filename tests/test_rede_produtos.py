"""Caixas separados com o cadastro igual (backend/rede_produtos.py): dois caixas de verdade falando com a API."""
import unittest

from src.controllers.cadastro_controller import CadastroController
from src.database.conexao import BancoDados
from src.sync import retaguarda
from tests.test_notas_dono import _Ponte
from tests.test_painel_dono import BaseNuvem, TOKENS, TestClient, nuvem, painel

try:
    from backend import grupos, rede_produtos, retaguarda as nuvem_retaguarda
except (ImportError, RuntimeError):
    rede_produtos = None


@unittest.skipIf(TestClient is None or rede_produtos is None, "fastapi/httpx não instalados")
class TesteCaixasSeparados(BaseNuvem):
    def setUp(self):
        super().setUp()
        with nuvem.SessionLocal() as db:
            for modelo in (nuvem_retaguarda.RetaguardaEspelho, nuvem_retaguarda.RetaguardaComando, grupos.Grupo):
                db.query(modelo).delete()
            db.commit()
            self.rede, _ = grupos.criar(db, "E&A", "REDE-EA", "senha-da-rede-1", temporaria=False)
            for chave in ("ADEGA-1", "ADEGA-2"):
                db.query(nuvem.Loja).filter_by(chave_loja=chave).update({"grupo_id": self.rede.id, "unidade": "Loja 2"})
            db.commit()
        self.addCleanup(self._sem_rede)
        self.ponte = _Ponte(self.http)
        self.outro = BancoDados(":memory:")
        self.addCleanup(self.outro.fechar)
        for banco, chave in ((self.banco, "ADEGA-1"), (self.outro, "ADEGA-2")):
            for nome, valor in (("retaguarda_nuvem", "S"), ("painel_dono", "S"), ("api_token", TOKENS[chave]),
                                ("api_url", "http://testserver/v1/sincronizar")):
                banco.cfg_set(nome, valor)
        self.skol = self.novo_produto("SKOL LATA", preco=400, codigo="77", cbarra="7891149101108")
        self.banco.executar("UPDATE produtos SET custo_medio_cent = 250 WHERE id = ?", (self.skol,))
        self.gelo = self.novo_produto("GELO", preco=1000, codigo="78")
        principal, self.banco = self.banco, self.outro
        try:                                            # no outro caixa os números são outros, de propósito
            self.novo_produto("OUTRA COISA", preco=100, codigo="77")
            self.skol2 = self.novo_produto("CERVEJA SKOL", preco=350, codigo="5", cbarra="7891149101108")
        finally:
            self.banco = principal
        self.sincronizar()
        r = self.http.post("/v1/painel/login", json={"loja": "REDE-EA", "senha": "senha-da-rede-1"},
                           headers={"X-PDV-Painel": "1", "X-Forwarded-Proto": "https"})
        self.assertEqual(r.status_code, 200, r.text)
        self.nav = {"X-PDV-Painel": "1"}
        r = self.http.post("/v1/painel/grupo/entrar", json={"loja": "ADEGA-1"}, headers=self.nav)
        self.assertEqual(r.status_code, 200, r.text)

    @staticmethod
    def _sem_rede():
        with nuvem.SessionLocal() as db:
            db.query(nuvem.Loja).update({"grupo_id": None, "unidade": None}, synchronize_session=False)
            db.query(grupos.Grupo).delete()
            db.commit()
        painel.tentativas.acertou("REDE-EA")

    def sincronizar(self):
        for banco in (self.banco, self.outro):
            banco.cfg_set(retaguarda.CHAVE_AVISO, "S")
            retaguarda.sincronizar(banco, self.ponte, forcar=True)

    def salvar(self, dados, **extra):
        r = self.http.post("/v1/painel/retaguarda/comandos", headers=self.nav, json={
            "tipo": "cadastro.salvar", "dados": {"entidade": "produtos", **dados}, "resumo": "Produto", **extra})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_preco_mudado_uma_vez_vale_nos_dois_caixas(self):
        self.assertEqual(self.http.get("/v1/painel/retaguarda", headers=self.nav).json()["outros_caixas"], 1)
        r = self.salvar({"id": self.skol, "valores": {"preco_cent": 499, "codigo": "77"}}, todas=True)
        self.assertEqual(r["outros_caixas"], [{"loja": "ADEGA-2", "situacao": "enviado"}])
        self.sincronizar()
        self.assertEqual(self.banco.valor("SELECT preco_cent FROM produtos WHERE id = ?", (self.skol,)), 499)
        la = dict(self.outro.um("SELECT * FROM produtos WHERE id = ?", (self.skol2,)))
        self.assertEqual((la["preco_cent"], la["nome"], int(la["codigo"])), (499, "CERVEJA SKOL", 5))    # número e nome de lá ficam
        self.assertEqual(self.outro.valor("SELECT preco_cent FROM produtos WHERE nome = 'OUTRA COISA'"), 100)

    def test_sem_pedir_so_muda_no_caixa_aberto(self):
        self.assertNotIn("outros_caixas", self.salvar({"id": self.skol, "valores": {"preco_cent": 499}}))
        self.sincronizar()
        self.assertEqual(self.outro.valor("SELECT preco_cent FROM produtos WHERE id = ?", (self.skol2,)), 350)

    def test_produto_novo_nasce_nos_dois_com_o_grupo_e_sem_mexer_no_estoque(self):
        sub = self.banco.um("SELECT id, nome FROM subgrupos ORDER BY id DESC LIMIT 1")
        un = self.banco.valor("SELECT id FROM unidades WHERE abreviatura = 'UN'")
        r = self.salvar({"id": None, "estoque_inicial": 12, "valores": {
            "codigo": CadastroController(self.banco).proximo_codigo_produto(), "nome": "RED BULL 250ML", "preco_cent": 1200,
            "custo_medio_cent": 700, "cbarra": "9002490100070", "subgrupo_id": sub["id"], "unidade_id": un,
            "controla_estoque": "S"}}, todas=True)
        self.assertEqual(r["outros_caixas"][0]["situacao"], "novo")
        self.sincronizar()
        la = self.outro.um("SELECT p.*, s.nome AS sub FROM produtos p JOIN subgrupos s ON s.id = p.subgrupo_id "
                           "WHERE p.cbarra = '9002490100070'")
        self.assertEqual((la["nome"], la["preco_cent"], la["custo_medio_cent"], la["sub"]), ("RED BULL 250ML", 1200, 700, sub["nome"]))
        self.assertEqual(self.banco.valor("SELECT qt_atual FROM produtos WHERE cbarra = '9002490100070'"), 12)
        self.assertEqual(la["qt_atual"], 0)

    def test_diferencas_e_igualar(self):
        url = "/v1/painel/rede/diferencas?base=ADEGA-1&outra=ADEGA-2"
        d = self.http.get(url, headers=self.nav).json()
        self.assertIn("GELO", [p["nome"] for p in d["faltam"]])
        self.assertEqual([p["nome"] for p in d["so_la"]], ["OUTRA COISA"])
        mudou = {c["campo"]: (c["aqui_cent"], c["la_cent"]) for c in next(p for p in d["mudam"] if p["nome"] == "SKOL LATA")["campos"]}
        self.assertEqual(mudou, {"Preço": (400, 350), "Custo": (250, 0)})
        r = self.http.post("/v1/painel/rede/igualar", json={"base": "ADEGA-1", "outra": "ADEGA-2"}, headers=self.nav)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertGreaterEqual(r.json()["enviados"], 2)
        self.sincronizar()
        d = self.http.get(url, headers=self.nav).json()
        self.assertEqual((d["total_faltam"], d["total_mudam"], d["total_so_la"]), (0, 0, 1))
        la = dict(self.outro.um("SELECT * FROM produtos WHERE id = ?", (self.skol2,)))
        self.assertEqual((la["nome"], la["preco_cent"], la["custo_medio_cent"]), ("CERVEJA SKOL", 400, 250))

    def test_estoque_e_a_soma_dos_caixas_da_mesma_loja(self):
        """A compra entra no caixa 1 e o caixa 2 vende: separado parece errado, somado é o que está na prateleira."""
        self.banco.executar("UPDATE produtos SET controla_estoque = 1, qt_atual = 100, estoque_minimo = 10 WHERE id = ?", (self.skol,))
        self.outro.executar("UPDATE produtos SET controla_estoque = 1, qt_atual = -93 WHERE id = ?", (self.skol2,))
        self.sincronizar()
        r = self.http.get("/v1/painel/rede/estoque?loja=loja 2&acabando=1", headers=self.nav).json()
        self.assertEqual((r["produtos"][0]["nome"], r["produtos"][0]["saldo"], r["acabando"]), ("SKOL LATA", 7.0, 1))
        self.assertEqual(sorted(r["produtos"][0]["caixas"].values()), [-93, 100])

    def test_rede_mostra_os_caixas_da_mesma_loja_juntos_e_so_o_fornecedor_da_o_nome(self):
        self.http.post("/v1/painel/grupo/voltar", json={}, headers=self.nav)
        r = self.http.get("/v1/painel/rede?de=2026-10-03&ate=2026-10-03", headers=self.nav).json()
        self.assertEqual({l["unidade"] for l in r["por_loja"]}, {"Loja 2"})
        self.assertIn("separacao", r)
        self.assertEqual(self.http.post("/v1/fornecedor/lojas/ADEGA-1/unidade", json={"unidade": "X"}, headers=self.nav).status_code, 401)

    def test_gerente_de_uma_loja_nao_mexe_nas_outras(self):
        """O login próprio da loja (gerente) não carrega a rede: nem vê as diferenças nem espalha preço."""
        gerente = TestClient(nuvem.app)
        with nuvem.SessionLocal() as db:
            painel.definir_senha(db, "ADEGA-1", "senha-forte-1")
        token = gerente.post("/v1/painel/login", json={"loja": "ADEGA-1", "senha": "senha-forte-1"}).json()["token"]
        h = {"Authorization": "Bearer " + token}
        self.assertEqual(gerente.get("/v1/painel/rede/caixas", headers=h).status_code, 404)
        r = gerente.post("/v1/painel/retaguarda/comandos", headers=h, json={"tipo": "cadastro.salvar", "todas": True, "dados": {
            "entidade": "produtos", "id": self.skol, "valores": {"preco_cent": 1}}}).json()
        self.assertNotIn("outros_caixas", r)
        with nuvem.SessionLocal() as db:
            self.assertEqual(nuvem_retaguarda.pendentes(db, "ADEGA-2"), 0)


if __name__ == "__main__":
    unittest.main()
