"""Atendente com IA do site: só fala do que está publicado, respeita os limites e fica calado sem a chave."""
from __future__ import annotations

import os
import unittest
from unittest import mock

from tests.test_nuvem import TestClient, nuvem

try:
    from backend import copiloto, site_atendente, site_precos
    from src.core.formatacao import fmt_brl
except (ImportError, RuntimeError):
    site_atendente = None


def falar(texto):
    return {"stop_reason": "end_turn", "content": [{"type": "text", "text": texto}]}


@unittest.skipIf(TestClient is None or site_atendente is None, "fastapi/httpx não instalados")
class TesteAtendenteDoSite(unittest.TestCase):
    def setUp(self):
        self.http = TestClient(nuvem.app, base_url="https://testserver")
        ambiente = mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "chave-de-teste", "PDV_SITE_ATENDENTE": "1"})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        site_atendente._por_ip.clear()
        site_atendente._do_dia.update(dia="", total=0)

    def perguntar(self, texto="tenho uma pizzaria, serve?", respostas=None):
        with mock.patch.object(copiloto, "_chamar", side_effect=respostas or [falar("Serve: Will Restaurante.")]) as ia:
            r = self.http.post("/v1/site/atendente", json={"mensagens": [{"papel": "visitante", "texto": texto}]})
        return r, ia

    def test_responde_com_os_fatos_publicados_e_sem_ferramentas(self):
        r, ia = self.perguntar()
        self.assertEqual((r.status_code, r.json()["texto"]), (200, "Serve: Will Restaurante."))
        corpo = ia.call_args.args[0]
        self.assertNotIn("tools", corpo)                                   # o atendente não mexe em nada
        self.assertLessEqual(corpo["max_tokens"], 400)
        sistema = corpo["system"]
        for cent in (site_precos.ADEGA_MENSAL_CENT, site_precos.RESTAURANTE_MENSAL_CENT, site_precos.BOATE_MENSAL_CENT):
            self.assertIn(fmt_brl(cent), sistema)
            self.assertIn(fmt_brl(site_precos.anual_cent(cent)), sistema)
        self.assertIn("Nunca invente preço", sistema)
        self.assertIn("(11) 92738-2887", sistema)
        self.assertNotIn("SEFAZ", sistema)                                 # nota fiscal própria ainda não é promessa
        self.assertEqual(self.http.get("/v1/site/atendente").json(), {"ativo": True})

    def test_limite_por_visitante_e_teto_do_dia(self):
        with mock.patch.object(site_atendente, "MENSAGENS_POR_IP_HORA", 2):
            self.assertEqual(self.perguntar()[0].status_code, 200)
            self.assertEqual(self.perguntar()[0].status_code, 200)
            r, ia = self.perguntar()
            self.assertEqual(r.status_code, 429)
            ia.assert_not_called()
        site_atendente._por_ip.clear()
        with mock.patch.dict(os.environ, {"PDV_SITE_ATENDENTE_DIA": "2"}):
            r, ia = self.perguntar()
            self.assertEqual(r.status_code, 429)                             # as duas de cima já contaram no dia
            ia.assert_not_called()

    def test_sem_chave_ou_desligado_nao_chama_a_ia(self):
        for ambiente in ({"ANTHROPIC_API_KEY": ""}, {"PDV_SITE_ATENDENTE": "0"}):
            with mock.patch.dict(os.environ, ambiente):
                r, ia = self.perguntar()
                self.assertEqual(r.status_code, 503)
                ia.assert_not_called()
                self.assertEqual(self.http.get("/v1/site/atendente").json(), {"ativo": False})

    def test_pergunta_vazia_e_historico_curto(self):
        r, ia = self.perguntar(texto="   ")
        self.assertEqual(r.status_code, 422)
        ia.assert_not_called()
        longa = [{"papel": "visitante" if i % 2 == 0 else "atendente", "texto": f"m{i} " + "x" * 900} for i in range(41)]
        with mock.patch.object(copiloto, "_chamar", side_effect=[falar("ok")]) as ia:
            self.assertEqual(self.http.post("/v1/site/atendente", json={"mensagens": longa}).status_code, 200)
        enviadas = ia.call_args.args[0]["messages"]
        self.assertLessEqual(len(enviadas), site_atendente.MAX_MENSAGENS)
        self.assertTrue(all(len(m["content"]) <= site_atendente.MAX_TEXTO for m in enviadas))
        self.assertEqual((enviadas[0]["role"], enviadas[-1]["role"]), ("user", "user"))

    def test_pagina_traz_o_balao_escondido_e_o_script(self):
        texto = self.http.get("/").text
        self.assertIn('id="atendente" class="atendente" hidden', texto)
        self.assertRegex(texto, r'src="/site/atendente\.js\?v=[0-9a-f]{10}"')
        self.assertEqual(self.http.get("/site/atendente.js").status_code, 200)


if __name__ == "__main__":
    unittest.main()
