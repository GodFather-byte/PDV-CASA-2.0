"""Correções: data da licença que nunca diminui no recálculo, sessão apagada no meio da requisição vira 401,
estoque inicial no cadastro novo da retaguarda e o tipo de assinatura na central."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from pathlib import Path
from unittest.mock import patch

from src.controllers.retaguarda_controller import RetaguardaController
from tests.base import BaseTeste
from tests.test_nuvem import TestClient, nuvem, preparar_lojas

RAIZ = Path(__file__).resolve().parents[1]


class TesteEstoqueInicial(BaseTeste):
    def setUp(self):
        super().setUp()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.controle = RetaguardaController(self.banco)
        self.base = dict(self.banco.um("SELECT * FROM produtos WHERE id = ?", (self.novo_produto("SKOL", preco=800),)))

    def aplicar(self, ident, dados):
        return self.controle.aplicar({"id": ident, "tipo": "cadastro.salvar", "dados": dados, "resumo": "t", "autor": "dono"})

    def valores(self, codigo, nome):
        return {"codigo": codigo, "nome": nome, "subgrupo_id": self.base["subgrupo_id"],
                "unidade_id": self.base["unidade_id"], "preco_cent": 599}

    def test_produto_novo_ja_entra_com_estoque(self):
        r = self.aplicar(1, {"entidade": "produtos", "valores": self.valores("701", "BRAHMA LATA"), "estoque_inicial": 24})
        self.assertEqual(r["situacao"], "aplicado", r)
        self.assertEqual(self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (r["novo_id"],)), 24)

    def test_sem_estoque_continua_como_antes(self):
        r = self.aplicar(2, {"entidade": "produtos", "valores": self.valores("702", "HEINEKEN LATA")})
        self.assertEqual(r["situacao"], "aplicado", r)
        self.assertEqual(self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (r["novo_id"],)), 0)

    def test_estoque_invalido_recusa_sem_criar_o_produto(self):
        r = self.aplicar(3, {"entidade": "produtos", "valores": self.valores("703", "ORIGINAL"), "estoque_inicial": -5})
        self.assertEqual(r["situacao"], "recusado")
        self.assertIsNone(self.banco.um("SELECT id FROM produtos WHERE nome = 'ORIGINAL'"))

    def test_alterar_produto_ignora_estoque_inicial(self):
        r = self.aplicar(4, {"entidade": "produtos", "id": self.base["id"], "valores": {"preco_cent": 900},
                             "estoque_inicial": 50})
        self.assertEqual(r["situacao"], "aplicado", r)
        self.assertEqual(self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (self.base["id"],)),
                         self.base["qt_atual"])


@unittest.skipIf(TestClient is None, "Dependências da nuvem ausentes")
class TesteDataDaLicenca(unittest.TestCase):
    def setUp(self):
        from backend import cobranca_mercadopago as cobranca
        self.cobranca = cobranca
        preparar_lojas()
        self.limpar()
        self.addCleanup(self.limpar)

    def limpar(self):
        with nuvem.SessionLocal() as db:
            db.query(self.cobranca.Cobranca).delete()
            db.query(self.cobranca.Plano).delete()
            for loja in db.query(nuvem.Loja):
                loja.grupo_id = None
            db.commit()

    def test_regra(self):
        f = self.cobranca.data_sem_reduzir
        self.assertEqual(f("2027-06-30", "2026-12-01"), "2027-06-30")
        self.assertEqual(f("2026-01-01", "2026-12-01"), "2026-12-01")
        self.assertEqual(f(None, "2026-12-01"), "2026-12-01")
        self.assertEqual(f("2027-06-30", None), "2027-06-30")
        self.assertEqual(f("2027-06-30", "2026-12-01", pode_reduzir=True), "2026-12-01")

    def test_rede_nao_apaga_licenca_liberada_a_mao(self):
        with nuvem.SessionLocal() as db:
            manual, outra = db.query(nuvem.Loja).filter_by(chave_loja="LOJA-1").one(), \
                db.query(nuvem.Loja).filter_by(chave_loja="LOJA-2").one()
            manual.grupo_id = outra.grupo_id = 77
            manual.licenca_ate, outra.licenca_ate = "2027-06-30", None
            plano = self.cobranca.Plano(id="rede77", chave_loja="REDE-77", grupo_id=77, valor_cent=19900,
                                        email_pagador="r@x.com", criado_em="2026-11-01", validade_anterior="2026-12-01")
            db.add(plano)
            db.commit()
            self.cobranca.recalcular(db, plano)
            db.commit()
            self.assertEqual(manual.licenca_ate, "2027-06-30")
            self.assertEqual(outra.licenca_ate, "2026-12-01")
            # Estorno: o dinheiro saiu, então a data pode voltar.
            db.add(self.cobranca.Cobranca(id="e1", plano="rede77", chave_loja="REDE-77", chave_vencimento="e1",
                                          valor_cent=19900, vencimento="2026-11-10", status="estornada",
                                          criada_em="2026-11-01 00:00:00", consultada_em="2026-11-01 00:00:00"))
            db.commit()
            self.cobranca.recalcular(db, plano)
            db.commit()
            self.assertEqual(manual.licenca_ate, "2026-12-01")


@unittest.skipIf(TestClient is None, "Dependências da nuvem ausentes")
class TesteSessaoApagada(unittest.TestCase):
    def test_sessao_apagada_no_meio_vira_401(self):
        from sqlalchemy.orm import attributes
        from sqlalchemy.orm.exc import ObjectDeletedError
        from backend import painel
        preparar_lojas()
        with nuvem.SessionLocal() as db:
            painel.definir_senha(db, "LOJA-1", "senha-forte-1")
        http = TestClient(nuvem.app)
        self.addCleanup(http.close)
        token = http.post("/v1/painel/login", json={"loja": "LOJA-1", "senha": "senha-forte-1"}).json()["token"]
        erro = ObjectDeletedError(attributes.instance_state(painel.PainelSessao()))
        with patch.object(painel, "_retrato", side_effect=erro):
            r = http.get("/v1/painel/produtos", headers={"Authorization": "Bearer " + token})
        self.assertEqual(r.status_code, 401, r.text)
        self.assertIn("Entre de novo", r.json()["detail"])


class TesteTelas(unittest.TestCase):
    def test_retaguarda_tem_estoque_no_novo_e_central_mostra_assinatura(self):
        js = (RAIZ / "backend/retaguarda_web/app.js").read_text(encoding="utf-8")
        self.assertIn("dados.estoque_inicial = qt", js)
        central = (RAIZ / "backend/central_web/app.js").read_text(encoding="utf-8")
        self.assertIn("Sem assinatura", central)
        self.assertIn("Plano da rede", central)


if __name__ == "__main__":
    unittest.main()
