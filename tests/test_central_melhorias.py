"""Melhorias da central: recado às lojas, pedido de ajuda do dono, alertas por e-mail, financeiro, abas e RustDesk."""
from __future__ import annotations

import json
import os
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

from src.sync import recado_nuvem
from tests.base import BaseTeste
from tests.test_painel_dono import BaseNuvem, TestClient, nuvem

RAIZ = Path(__file__).resolve().parents[1]


class TesteRecadoNoCaixa(BaseTeste):
    def test_guarda_mostra_e_apaga(self):
        self.assertFalse(recado_nuvem.anotar_resposta(self.banco, {"outra": 1}))      # nuvem antiga: não mexe
        ate = (datetime.now() + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
        self.assertTrue(recado_nuvem.anotar_resposta(
            self.banco, {"recado": {"id": 3, "texto": "  Manutenção   às 23h ", "nivel": "alerta", "ate": ate}}))
        r = recado_nuvem.vigente(self.banco)
        self.assertEqual((r["texto"], r["nivel"]), ("Manutenção às 23h", "alerta"))
        self.assertFalse(recado_nuvem.anotar_resposta(
            self.banco, {"recado": {"id": 3, "texto": "Manutenção às 23h", "nivel": "alerta", "ate": ate}}))
        self.assertIsNone(recado_nuvem.vigente(self.banco, datetime.now() + timedelta(hours=3)))   # venceu
        self.assertTrue(recado_nuvem.anotar_resposta(self.banco, {"recado": {}}))                  # encerrado
        self.assertIsNone(recado_nuvem.vigente(self.banco))

    def test_texto_comprido_e_nivel_estranho(self):
        recado_nuvem.anotar_resposta(self.banco, {"recado": {"texto": "x" * 900, "nivel": "<b>", "ate": ""}})
        r = recado_nuvem.vigente(self.banco)
        self.assertEqual(len(r["texto"]), recado_nuvem.LIMITE)
        self.assertEqual(r["nivel"], "info")


@unittest.skipIf(TestClient is None, "fastapi/httpx não instalados")
class TesteCentralMelhorias(BaseNuvem):
    def setUp(self):
        super().setUp()
        from backend import alertas_fornecedor, central_fornecedor, recados
        from backend.cobranca_mercadopago import Cobranca, Plano
        from backend.erros_caixa import ErroCaixa
        from backend.painel import PainelCaixa
        from backend.retaguarda import RetaguardaServico
        self.modelos = (recados.Recado, alertas_fornecedor.AlertaFornecedor, central_fornecedor.ChamadoFornecedor,
                        central_fornecedor.SessaoFornecedor, ErroCaixa, PainelCaixa, Cobranca, Plano, RetaguardaServico)
        self.limpar()
        self.addCleanup(self.limpar)
        with central_fornecedor._trava:
            central_fornecedor._tentativas.clear()
        self.emails = []
        envio = patch("backend.cobranca_mercadopago.enviar_email",
                      side_effect=lambda para, assunto, corpo: self.emails.append((para, assunto, corpo)))
        envio.start()
        self.addCleanup(envio.stop)
        ambiente = patch.dict(os.environ, {"PDV_CENTRAL_EMAIL": "", "PDV_AVISOS_EMAIL": "suporte@exemplo.com"})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        self.central = TestClient(nuvem.app, base_url="https://testserver")
        self.addCleanup(self.central.close)
        r = self.central.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                              headers={"X-Central-Login": "1"})
        self.assertEqual(r.status_code, 200, r.text)
        self.csrf = r.json()["csrf"]

    def limpar(self):
        with nuvem.SessionLocal() as db:
            for modelo in self.modelos:
                db.query(modelo).delete()
            db.commit()

    def post_central(self, rota, dados):
        return self.central.post("/v1/fornecedor" + rota, json=dados, headers={"X-Central-CSRF": self.csrf})

    # ---------------------------------------------------------------- recado
    def test_recado_chega_no_painel_e_no_caixa_e_some_ao_encerrar(self):
        self.assertEqual(self.post_central("/recados", {"texto": "oi", "nivel": "info", "horas": 24}).status_code, 422)
        self.assertEqual(self.post_central("/recados", {"texto": "Manutenção", "nivel": "info", "horas": 0}).status_code, 422)
        r = self.post_central("/recados", {"texto": "Manutenção hoje às 23h", "nivel": "alerta", "horas": 24})
        self.assertEqual(r.status_code, 200, r.text)
        sessao = self.entrar()
        self.assertEqual(self.http.get("/v1/painel/recado", headers=sessao).json()["recado"]["texto"],
                         "Manutenção hoje às 23h")
        self.subir()
        self.assertEqual(recado_nuvem.vigente(self.banco)["texto"], "Manutenção hoje às 23h")
        # Um recado novo encerra o anterior.
        self.post_central("/recados", {"texto": "Suporte em horário especial", "nivel": "info", "horas": 6})
        historico = self.central.get("/v1/fornecedor/recados").json()["historico"]
        self.assertEqual(len(historico), 2)
        self.assertTrue(historico[1]["encerrado_em"])
        self.post_central("/recados/encerrar", {})
        self.assertEqual(self.http.get("/v1/painel/recado", headers=sessao).json()["recado"], {})
        self.subir()
        self.assertIsNone(recado_nuvem.vigente(self.banco))

    def test_recado_exige_a_central(self):
        self.assertEqual(self.http.post("/v1/fornecedor/recados", json={"texto": "x" * 10, "horas": 1}).status_code, 401)

    # ---------------------------------------------------------------- pedido de ajuda
    def test_dono_pede_ajuda_vira_chamado_e_avisa_na_hora(self):
        sessao = self.entrar()
        self.assertEqual(self.http.post("/v1/painel/ajuda", json={"titulo": "a", "descricao": "b"},
                                        headers=sessao).status_code, 422)
        r = self.http.post("/v1/painel/ajuda", json={"titulo": "Impressora parou",
                                                     "descricao": "Não sai o cupom no caixa 2 desde as 20h."},
                           headers=sessao)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["avisado"])
        self.assertEqual(self.emails[-1][0], "suporte@exemplo.com")
        self.assertIn("Impressora parou", self.emails[-1][1])
        chamados = self.central.get("/v1/fornecedor/lojas/ADEGA-1").json()["chamados"]
        self.assertEqual(chamados[0]["titulo"], "[Dono] Impressora parou")
        self.assertEqual(self.http.get("/v1/painel/ajuda", headers=sessao).json()["pedidos"][0]["titulo"], "Impressora parou")
        for _ in range(2):
            self.http.post("/v1/painel/ajuda", json={"titulo": "De novo", "descricao": "Mais um pedido aqui."},
                           headers=sessao)
        quarto = self.http.post("/v1/painel/ajuda", json={"titulo": "De novo", "descricao": "Mais um pedido aqui."},
                                headers=sessao)
        self.assertEqual(quarto.status_code, 429)

    # ---------------------------------------------------------------- alertas
    def test_alerta_de_caixa_caido_com_turno_aberto_sai_uma_vez(self):
        import time
        from backend import alertas_fornecedor
        from backend.memoria_nuvem import memoria
        from backend.erros_caixa import ErroCaixa
        from backend.painel import PainelCaixa
        agora = datetime(2026, 11, 29, 22, 0, 0)
        with nuvem.SessionLocal() as db:
            db.add(PainelCaixa(chave_loja="ADEGA-1", terminal_id="t1", terminal=1, recebido_em="2026-11-29 20:30:00",
                               dados=json.dumps({"caixa": {"operador": "Ana"}})))
            db.add(PainelCaixa(chave_loja="ADEGA-2", terminal_id="t2", terminal=1, recebido_em="2026-11-29 20:30:00",
                               dados=json.dumps({"caixa": None})))       # turno fechado: desligou no fim do dia
            db.add(PainelCaixa(chave_loja="ADEGA-2", terminal_id="t3", terminal=2, recebido_em="2026-11-29 21:50:00",
                               dados=json.dumps({"caixa": {"operador": "Bia"}})))   # mandou há 10 min: ok
            db.add(ErroCaixa(chave_loja="ADEGA-1", assinatura="a" * 20, nivel="error", modulo="impressao",
                             mensagem="Impressora não respondeu", criado_em="2026-11-29 21:00:00",
                             atualizado_em="2026-11-29 21:30:00"))
            db.add(ErroCaixa(chave_loja="ADEGA-1", assinatura="b" * 20, nivel="warning", modulo="rede",
                             mensagem="Lento", criado_em="2026-11-29 21:00:00", atualizado_em="2026-11-29 21:30:00"))
            db.commit()
            memoria.zerar()                                # outro teste pode ter deixado ADEGA-1 sondando
            self.addCleanup(memoria.zerar)
            with patch.object(alertas_fornecedor, "_inicio", time.monotonic() - 3600):   # fora da carência do deploy
                r = alertas_fornecedor.varrer(db, agora)
            self.assertEqual(r["enviados"], 2)
            corpo = self.emails[-1][2]
            self.assertIn("ADEGA-1", corpo)
            self.assertIn("operador Ana", corpo)
            self.assertIn("Impressora não respondeu", corpo)
            self.assertNotIn("Lento", corpo)
            self.assertNotIn("Bia", corpo)
            quantos = len(self.emails)
            self.assertEqual(alertas_fornecedor.varrer(db, agora + timedelta(minutes=10))["enviados"], 0)
            self.assertEqual(len(self.emails), quantos)

    def _retrato_parado(self, db, loja="ADEGA-1"):
        from backend.painel import PainelCaixa
        db.add(PainelCaixa(chave_loja=loja, terminal_id="t1", terminal=1, recebido_em="2026-12-04 06:15:09",
                           dados=json.dumps({"caixa": {"operador": "ADM"}})))   # turno aberto, sem venda desde ontem
        db.commit()

    def test_caixa_ocioso_que_ainda_sonda_nao_e_caido(self):
        """Caixa ligado e parado (sem venda) não manda retrato, mas sonda a nuvem: não é queda."""
        import time
        from backend import alertas_fornecedor
        from backend.memoria_nuvem import memoria
        memoria.zerar()
        self.addCleanup(memoria.zerar)
        memoria.lembrar_token("token-adega", "ADEGA-1")
        memoria.consultar_loja("token-adega")                              # o caixa sondou agora há pouco
        with nuvem.SessionLocal() as db, patch.object(alertas_fornecedor, "_inicio", time.monotonic() - 3600):
            self._retrato_parado(db)
            r = alertas_fornecedor.varrer(db, datetime(2026, 12, 4, 7, 21, 0))
        self.assertEqual(r["enviados"], 0)
        self.assertEqual(self.emails, [])

    def test_caixa_que_parou_de_sondar_e_caido(self):
        """Luz, internet ou programa fechado: a sondagem também cala, e aí avisa."""
        import time
        from backend import alertas_fornecedor
        from backend.memoria_nuvem import memoria
        memoria.zerar()
        self.addCleanup(memoria.zerar)
        memoria.lembrar_token("token-adega", "ADEGA-1")
        memoria.consultar_loja("token-adega")
        memoria._sondagens["ADEGA-1"] = time.monotonic() - (alertas_fornecedor.MINUTOS_SONDAGEM_VIVA + 1) * 60
        with nuvem.SessionLocal() as db, patch.object(alertas_fornecedor, "_inicio", time.monotonic() - 3600):
            self._retrato_parado(db)
            r = alertas_fornecedor.varrer(db, datetime(2026, 12, 4, 7, 21, 0))
        self.assertEqual(r["enviados"], 1)
        self.assertIn("ADEGA-1", self.emails[-1][2])

    def test_logo_depois_do_deploy_nao_avisa_queda(self):
        """A memória das sondagens começa vazia: nos primeiros minutos não dá para saber quem está ligado."""
        import time
        from backend import alertas_fornecedor
        from backend.memoria_nuvem import memoria
        memoria.zerar()
        self.addCleanup(memoria.zerar)
        with patch.object(alertas_fornecedor, "_inicio", time.monotonic()):
            self.assertIsNone(alertas_fornecedor.lojas_sondando())
            with nuvem.SessionLocal() as db:
                self._retrato_parado(db)
                self.assertEqual(alertas_fornecedor.caixas_caidos(db, datetime(2026, 12, 4, 7, 21, 0)), [])

    def test_alerta_sem_destino_nao_envia(self):
        from backend import alertas_fornecedor
        with patch.dict(os.environ, {"PDV_AVISOS_EMAIL": "", "EMAIL_FROM": "", "PDV_CENTRAL_EMAIL": ""}), \
                nuvem.SessionLocal() as db:
            self.assertEqual(alertas_fornecedor.varrer(db)["enviados"], 0)

    # ---------------------------------------------------------------- financeiro
    def test_financeiro_separa_pago_atrasado_e_previsao(self):
        from backend.cobranca_mercadopago import Cobranca, Plano
        from backend.retaguarda import RetaguardaServico
        hoje = date.today()
        mes = hoje.strftime("%Y-%m")
        ontem = (hoje - timedelta(days=1)).isoformat() if hoje.day > 1 else hoje.isoformat()
        with nuvem.SessionLocal() as db:
            db.add(Plano(id="p1", chave_loja="ADEGA-1", valor_cent=9900, email_pagador="a@x.com", criado_em="2026-01-01",
                         whatsapp="(11) 98888-7777"))
            db.add(Plano(id="p2", chave_loja="ADEGA-2", valor_cent=14900, email_pagador="b@x.com", criado_em="2026-01-01"))
            base = dict(criada_em="2026-01-01 00:00:00", consultada_em="2026-01-01 00:00:00")
            db.add(Cobranca(id="c1", plano="p1", chave_loja="ADEGA-1", chave_vencimento="c1", valor_cent=9900,
                            vencimento=mes + "-01", status="aprovada", **base))
            db.add(Cobranca(id="c2", plano="p1", chave_loja="ADEGA-1", chave_vencimento="c2", valor_cent=9900,
                            vencimento="2020-01-10", status="pendente", **base))
            db.add(Cobranca(id="c3", plano="p2", chave_loja="ADEGA-2", chave_vencimento="c3", valor_cent=14900,
                            vencimento=(hoje + timedelta(days=40)).isoformat(), status="pendente", **base))
            db.add(RetaguardaServico(chave_loja="ADEGA-1", descricao="Cadastro", valor_cent=5000,
                                     criado_em=ontem + " 10:00:00", pago_em=hoje.isoformat() + " 10:00:00"))
            db.add(RetaguardaServico(chave_loja="ADEGA-2", descricao="Ajuste", valor_cent=3000,
                                     criado_em=ontem + " 10:00:00"))
            db.commit()
        r = self.central.get("/v1/fornecedor/financeiro?mes=" + mes)
        self.assertEqual(r.status_code, 200, r.text)
        f = r.json()
        self.assertEqual(f["mensalidades"]["pago_cent"], 9900)
        self.assertEqual(f["servicos"], {"pago_cent": 5000, "em_aberto_cent": 3000})
        self.assertEqual(f["recebido_cent"], 14900)
        self.assertEqual(f["devido_total_cent"], 9900)
        self.assertEqual(f["devedores"][0]["chave"], "ADEGA-1")
        self.assertEqual(f["devedores"][0]["whatsapp"], "11988887777")
        self.assertEqual(f["previsao"]["valor_cent"], 9900 + 14900)
        self.assertEqual(len(f["historico"]), 6)
        self.assertEqual(f["historico"][-1]["mes"], mes)
        self.assertEqual(self.central.get("/v1/fornecedor/financeiro?mes=2026-13").status_code, 422)
        self.assertEqual(self.http.get("/v1/fornecedor/financeiro").status_code, 401)


class TesteTelasDaCentral(unittest.TestCase):
    def setUp(self):
        self.html = (RAIZ / "backend/central_web/index.html").read_text(encoding="utf-8")
        self.js = (RAIZ / "backend/central_web/app.js").read_text(encoding="utf-8")

    def test_janela_da_loja_em_quatro_abas(self):
        for aba in ("financeiro", "acesso", "recursos", "suporte"):
            self.assertIn(f'id="tab-{aba}"', self.html)
            self.assertIn(f'data-tab="{aba}"', self.html)
        acesso = self.html[self.html.index('id="tab-acesso"'):self.html.index('id="tab-recursos"')]
        self.assertIn('id="acessosEmail"', acesso)
        recursos = self.html[self.html.index('id="tab-recursos"'):self.html.index('id="tab-suporte"')]
        for bloco in ('id="iaLoja"', 'id="instaLoja"', 'id="xmlsLoja"', 'id="backupsLoja"'):
            self.assertIn(bloco, recursos)

    def test_rustdesk_financeiro_recados_e_codigo(self):
        self.assertIn("rustdesk://connection/new/", self.js)
        self.assertIn("Copiar ID", self.js)
        for vista in ("financeiro", "recados"):
            self.assertIn(f'data-view="{vista}"', self.html)
            self.assertIn(f'id="view-{vista}"', self.html)
        self.assertIn('id="formCodigo"', self.html)
        self.assertIn("'/login/codigo'", self.js)

    def test_painel_tem_recado_e_ajuda(self):
        html = (RAIZ / "backend/painel_web/index.html").read_text(encoding="utf-8")
        js = (RAIZ / "backend/painel_web/app.js").read_text(encoding="utf-8")
        self.assertIn('id="recado-fornecedor"', html)
        self.assertIn('id="form-ajuda"', html)
        self.assertIn('chamarApi("/ajuda"', js)


if __name__ == "__main__":
    unittest.main()
