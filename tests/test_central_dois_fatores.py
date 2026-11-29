"""Entrada da central com código por e-mail em aparelho novo (PDV_CENTRAL_EMAIL)."""
import os
import re
import unittest
from unittest.mock import patch

from tests.test_nuvem import TestClient, nuvem, preparar_lojas
from backend import central_fornecedor as central, central_dois_fatores as dois

CABECALHO = {"X-Central-Login": "1"}


@unittest.skipIf(TestClient is None, "Dependências da nuvem ausentes")
class TesteDoisFatores(unittest.TestCase):
    def setUp(self):
        preparar_lojas()
        self.limpar()
        with central._trava:
            central._tentativas.clear()
        self.enviados = []
        envio = patch("backend.cobranca_mercadopago.enviar_email",
                      side_effect=lambda para, assunto, corpo: self.enviados.append((para, assunto, corpo)))
        envio.start()
        self.addCleanup(envio.stop)
        self.http = TestClient(nuvem.app, base_url="https://testserver")
        self.addCleanup(self.http.close)
        self.addCleanup(self.limpar)

    def limpar(self):
        with nuvem.SessionLocal() as db:
            for modelo in (central.SessaoFornecedor, dois.AparelhoFornecedor, dois.CodigoFornecedor):
                db.query(modelo).delete()
            db.commit()

    def codigo_do_email(self):
        return re.search(r"\b(\d{6})\b", self.enviados[-1][2]).group(1)

    def test_sem_email_configurado_entra_so_com_a_credencial(self):
        with patch.dict(os.environ, {"PDV_CENTRAL_EMAIL": ""}):
            r = self.http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"}, headers=CABECALHO)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("csrf", r.json())
        self.assertFalse(r.json()["dois_fatores"])
        self.assertEqual(self.enviados, [])

    def test_aparelho_novo_pede_codigo_e_depois_fica_lembrado(self):
        with patch.dict(os.environ, {"PDV_CENTRAL_EMAIL": "dono@exemplo.com"}):
            r = self.http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"}, headers=CABECALHO)
            self.assertEqual(r.status_code, 200, r.text)
            corpo = r.json()
            self.assertTrue(corpo["precisa_codigo"])
            self.assertNotIn("csrf", corpo)
            self.assertEqual(corpo["email"], "d***@exemplo.com")
            self.assertEqual(self.enviados[-1][0], "dono@exemplo.com")
            # Sem o código a central não abre.
            self.assertEqual(self.http.get("/v1/fornecedor/lojas").status_code, 401)
            errado = self.http.post("/v1/fornecedor/login/codigo", json={"desafio": corpo["desafio"], "codigo": "000000"
                                    if self.codigo_do_email() != "000000" else "111111"}, headers=CABECALHO)
            self.assertEqual(errado.status_code, 401)
            self.assertIn("Restam 4", errado.json()["detail"])
            certo = self.http.post("/v1/fornecedor/login/codigo",
                                   json={"desafio": corpo["desafio"], "codigo": self.codigo_do_email()}, headers=CABECALHO)
            self.assertEqual(certo.status_code, 200, certo.text)
            self.assertTrue(certo.json()["dois_fatores"])
            self.assertEqual(self.http.get("/v1/fornecedor/lojas").status_code, 200)
            # O mesmo código não serve duas vezes.
            again = self.http.post("/v1/fornecedor/login/codigo",
                                   json={"desafio": corpo["desafio"], "codigo": self.codigo_do_email()}, headers=CABECALHO)
            self.assertEqual(again.status_code, 401)
            # Aparelho lembrado: a próxima entrada não pede código.
            self.http.post("/v1/fornecedor/sair", headers={"X-Central-CSRF": certo.json()["csrf"]})
            quantos = len(self.enviados)
            de_novo = self.http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"}, headers=CABECALHO)
            self.assertEqual(de_novo.status_code, 200, de_novo.text)
            self.assertIn("csrf", de_novo.json())
            self.assertEqual(len(self.enviados), quantos)

    def test_credencial_errada_nao_manda_codigo(self):
        with patch.dict(os.environ, {"PDV_CENTRAL_EMAIL": "dono@exemplo.com"}):
            r = self.http.post("/v1/fornecedor/login", json={"credencial": "errada"}, headers=CABECALHO)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.enviados, [])

    def test_cinco_erros_queimam_o_codigo(self):
        with patch.dict(os.environ, {"PDV_CENTRAL_EMAIL": "dono@exemplo.com"}):
            desafio = self.http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                                     headers=CABECALHO).json()["desafio"]
            certo = self.codigo_do_email()
            errado = "123456" if certo != "123456" else "654321"
            for _ in range(dois.TENTATIVAS):
                self.http.post("/v1/fornecedor/login/codigo", json={"desafio": desafio, "codigo": errado}, headers=CABECALHO)
            r = self.http.post("/v1/fornecedor/login/codigo", json={"desafio": desafio, "codigo": certo}, headers=CABECALHO)
        self.assertEqual(r.status_code, 401)
        self.assertIn("Muitas tentativas", r.json()["detail"])

    def test_email_fora_do_ar_explica_como_sair(self):
        with patch.dict(os.environ, {"PDV_CENTRAL_EMAIL": "dono@exemplo.com"}), \
                patch("backend.cobranca_mercadopago.enviar_email", side_effect=RuntimeError("smtp")):
            r = self.http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"}, headers=CABECALHO)
        self.assertEqual(r.status_code, 503)
        self.assertIn("PDV_CENTRAL_EMAIL", r.json()["detail"])

    def test_rota_do_codigo_exige_a_pagina(self):
        r = self.http.post("/v1/fornecedor/login/codigo", json={"desafio": "x", "codigo": "123456"})
        self.assertEqual(r.status_code, 403)


if __name__ == "__main__":
    unittest.main()
