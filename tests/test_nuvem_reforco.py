"""Reforço da nuvem: conexões do banco, esperas longas e as consultas que liam a tabela inteira."""
import unittest
from unittest import mock

from tests.test_painel_dono import BaseNuvem, TestClient, nuvem, painel

try:
    from sqlalchemy import inspect, text
    from sqlalchemy.exc import TimeoutError as BancoOcupado
    from backend import copiloto, database
except (ImportError, RuntimeError):
    database = None


@unittest.skipIf(TestClient is None or database is None, "fastapi/httpx não instalados")
class TesteReforco(BaseNuvem):
    def test_conexoes_cabem_no_supabase_mesmo_na_publicacao(self):
        pool = database.argumentos_engine("postgresql+psycopg://u:p@h/db")
        por_processo = pool["pool_size"] + pool["max_overflow"]
        self.assertGreaterEqual(por_processo, 6)
        self.assertLessEqual(2 * por_processo + 1, 15)          # a versão velha e a nova juntas, mais a cópia diária
        self.assertLessEqual(pool["pool_timeout"], 10)

    def test_sem_conexao_livre_responde_ocupada_e_nao_erro_500(self):
        http = TestClient(nuvem.app, raise_server_exceptions=False)
        with mock.patch.object(nuvem, "hash_token", side_effect=BancoOcupado("QueuePool limit")):
            r = http.get("/v1/licenca", headers={"Authorization": "Bearer x"})
        self.assertEqual((r.status_code, r.headers["Retry-After"]), (503, "5"))
        self.assertIn("ocupada", r.json()["detail"])

    def test_a_conexao_volta_antes_de_esperar_a_ia(self):
        presas = []
        with nuvem.SessionLocal() as db:
            db.execute(text("SELECT 1"))
            self.assertTrue(db.in_transaction())

            def ia_responde(*_a, **_k):
                presas.append(db.in_transaction())
                return {"stop_reason": "end_turn", "content": [{"type": "text", "text": "oi"}], "usage": {}}
            registro = mock.Mock()
            with mock.patch.object(copiloto, "_chamar", ia_responde), mock.patch.object(copiloto.ia, "_anotar"), \
                    mock.patch.object(copiloto, "_escolher_ia", return_value="claude"), \
                    mock.patch.object(copiloto.caixa, "contexto_do_dia", side_effect=lambda *_: db.execute(text("SELECT 1")) and ""):
                r = copiloto.conversar(db, nome="Loja", origem="dono", mensagens=[{"papel": "usuario", "texto": "oi"}],
                                       abrir_loja=lambda _c: mock.Mock(), registro=registro)
        self.assertEqual((presas, r["texto"]), ([False], "oi"))

    def test_banco_antigo_ganha_os_indices_e_perde_o_repetido(self):
        with nuvem.engine.begin() as con:
            for nome in painel.INDICES_DAS_VENDAS:
                con.execute(text(f"DROP INDEX IF EXISTS {nome}"))
            con.execute(text("CREATE INDEX ix_painel_vendas_chave_loja ON painel_vendas (chave_loja)"))
        painel._indices_das_vendas()
        painel._indices_das_vendas()                             # pode rodar a cada partida
        nomes = {i["name"] for i in inspect(nuvem.engine).get_indexes("painel_vendas")}
        self.assertTrue(set(painel.INDICES_DAS_VENDAS) <= nomes)
        self.assertNotIn("ix_painel_vendas_chave_loja", nomes)


if __name__ == "__main__":
    unittest.main()
