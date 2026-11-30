"""Webhook do WhatsApp Business: verificação, assinatura, idempotência e a listagem."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import os
import urllib.error
from datetime import datetime, timedelta
from unittest import mock

from tests.base import BaseTeste

try:
    from fastapi.testclient import TestClient
    from tests.test_nuvem import nuvem, preparar_lojas
except (ImportError, RuntimeError):
    TestClient = nuvem = preparar_lojas = None


def _envelope(messages=None, statuses=None, contacts=None, objeto="whatsapp_business_account"):
    valor = {"messaging_product": "whatsapp", "metadata": {"phone_number_id": "1"}}
    if contacts is not None:
        valor["contacts"] = contacts
    if messages is not None:
        valor["messages"] = messages
    if statuses is not None:
        valor["statuses"] = statuses
    return {"object": objeto, "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": valor}]}]}


def _mensagem(wamid="wamid.TESTE0001", texto="Oi, gelo não", timestamp="1764460800", tipo="text", extra=None,
              origem="5511999990000"):
    msg = {"from": origem, "id": wamid, "timestamp": timestamp, "type": tipo}
    if tipo == "text":
        msg["text"] = {"body": texto}
    if extra:
        msg.update(extra)
    return msg


CONTATO = [{"profile": {"name": "Ana"}, "wa_id": "5511999990000"}]
SEGREDO = "segredo-app-teste"
TOKEN_VERIFY = "token-verificacao-teste"
TOKEN_INBOX = "token-inbox-teste"


if TestClient is not None:
    from backend.whatsapp import WhatsappMensagem, WhatsappStatus

    class TesteWebhookWhatsApp(BaseTeste):
        def setUp(self):
            super().setUp()
            preparar_lojas()
            self.http = TestClient(nuvem.app, base_url="https://testserver")
            self.ambiente = mock.patch.dict(os.environ, {
                "WHATSAPP_WEBHOOK_VERIFY_TOKEN": TOKEN_VERIFY,
                "WHATSAPP_APP_SECRET": SEGREDO,
                "WHATSAPP_INBOX_TOKEN": TOKEN_INBOX,
            })
            self.ambiente.start()
            self.addCleanup(self.ambiente.stop)
            self.addCleanup(self._limpar)

        def _limpar(self):
            db = nuvem.SessionLocal()
            try:
                db.query(WhatsappStatus).delete()
                db.query(WhatsappMensagem).delete()
                db.commit()
            finally:
                db.close()

        def _corpo(self, payload) -> bytes:
            return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        def _assinatura(self, corpo: bytes, segredo: str = SEGREDO, maiuscula: bool = False) -> str:
            digest = hmac.new(segredo.encode("utf-8"), corpo, hashlib.sha256).hexdigest()
            if maiuscula:
                digest = digest.upper()
            return "sha256=" + digest

        def _post(self, payload, assinatura=None, segredo=SEGREDO, sem_assinatura=False, maiuscula=False):
            corpo = self._corpo(payload)
            headers = {"Content-Type": "application/json"}
            if not sem_assinatura:
                headers["X-Hub-Signature-256"] = assinatura if assinatura is not None else self._assinatura(
                    corpo, segredo, maiuscula)
            return self.http.post("/v1/whatsapp/webhook", content=corpo, headers=headers)

        def _linhas(self):
            db = nuvem.SessionLocal()
            try:
                return db.query(WhatsappMensagem).order_by(WhatsappMensagem.id).all()
            finally:
                db.close()

        def _status(self):
            db = nuvem.SessionLocal()
            try:
                return db.query(WhatsappStatus).order_by(WhatsappStatus.id).all()
            finally:
                db.close()

        def test_verificacao_devolve_o_desafio_em_texto(self):
            r = self.http.get("/v1/whatsapp/webhook", params={
                "hub.mode": "subscribe", "hub.verify_token": TOKEN_VERIFY, "hub.challenge": "1234567890"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.text, "1234567890")
            self.assertIn("text/plain", r.headers["content-type"])
            self.assertNotIn(TOKEN_VERIFY, r.text)

        def test_verificacao_recusa_token_modo_e_variavel_vazia(self):
            params = {"hub.mode": "subscribe", "hub.verify_token": TOKEN_VERIFY, "hub.challenge": "1234567890"}
            errado = dict(params, **{"hub.verify_token": "outro"})
            self.assertEqual(self.http.get("/v1/whatsapp/webhook", params=errado).status_code, 403)
            self.assertEqual(self.http.get("/v1/whatsapp/webhook", params=dict(params, **{"hub.mode": "unsubscribe"})).status_code, 403)
            self.assertEqual(self.http.get("/v1/whatsapp/webhook", params={"hub.challenge": "<script>"}).status_code, 403)
            os.environ["WHATSAPP_WEBHOOK_VERIFY_TOKEN"] = ""
            recusa = self.http.get("/v1/whatsapp/webhook", params=params)
            self.assertEqual(recusa.status_code, 403)
            self.assertNotIn(TOKEN_VERIFY, recusa.text)

        def test_post_com_assinatura_valida_grava_texto_nome_e_nao_repete(self):
            payload = _envelope(messages=[_mensagem()], contacts=CONTATO)
            r = self._post(payload, maiuscula=True)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json(), {"ok": True})
            linhas = self._linhas()
            self.assertEqual(len(linhas), 1)
            self.assertEqual(linhas[0].wamid, "wamid.TESTE0001")
            self.assertEqual(linhas[0].wa_id, "5511999990000")
            self.assertEqual(linhas[0].nome, "Ana")
            self.assertEqual(linhas[0].tipo, "text")
            self.assertEqual(linhas[0].texto, "Oi, gelo não")
            self.assertEqual(linhas[0].ocorrido_em, datetime.fromtimestamp(1764460800).strftime("%Y-%m-%d %H:%M:%S"))
            self.assertIn("gelo não", linhas[0].payload)
            de_novo = _envelope(messages=[_mensagem(texto="segunda vez")], contacts=CONTATO)
            self.assertEqual(self._post(de_novo).status_code, 200)
            linhas = self._linhas()
            self.assertEqual(len(linhas), 1)
            self.assertEqual(linhas[0].texto, "Oi, gelo não")

        def test_assinatura_invalida_nao_grava(self):
            payload = _envelope(messages=[_mensagem()])
            corpo = self._corpo(payload)
            ruim = "sha256=" + ("ab" * 32)
            r = self._post(payload, assinatura=ruim)
            self.assertEqual(r.status_code, 403, r.text)
            self.assertEqual(self._linhas(), [])
            sem = self.http.post("/v1/whatsapp/webhook", content=corpo, headers={"Content-Type": "application/json"})
            self.assertEqual(sem.status_code, 403)
            self.assertEqual(self._linhas(), [])
            self.assertNotIn(SEGREDO, r.text)

        def test_sem_segredo_aceita_e_avisa(self):
            os.environ["WHATSAPP_APP_SECRET"] = ""
            payload = _envelope(messages=[_mensagem(wamid="wamid.SEMSEGREDO1")])
            with self.assertLogs("pdv.nuvem.whatsapp", level="WARNING") as saida:
                r = self._post(payload, sem_assinatura=True)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(len(self._linhas()), 1)
            self.assertTrue(any("WHATSAPP_APP_SECRET" in linha for linha in saida.output))
            self.assertNotIn(TOKEN_INBOX, " ".join(saida.output))

        def test_imagem_guarda_legenda_e_id_da_midia(self):
            msg = _mensagem(wamid="wamid.IMG000001", tipo="image", timestamp="1764460900")
            msg["image"] = {"id": "media-123", "caption": "foto do balcão", "mime_type": "image/jpeg"}
            r = self._post(_envelope(messages=[msg], contacts=CONTATO))
            self.assertEqual(r.status_code, 200, r.text)
            linha = self._linhas()[0]
            self.assertEqual(linha.tipo, "image")
            self.assertEqual(linha.texto, "foto do balcão")
            self.assertEqual(linha.media_id, "media-123")

        def test_status_atualiza_a_mensagem_e_nao_duplica(self):
            self._post(_envelope(messages=[_mensagem()], contacts=CONTATO))
            entregue = {"id": "wamid.TESTE0001", "status": "delivered", "timestamp": "1764461000",
                        "recipient_id": "5511999990000"}
            lido = {"id": "wamid.TESTE0001", "status": "read", "timestamp": "1764461100",
                    "recipient_id": "5511999990000"}
            self.assertEqual(self._post(_envelope(statuses=[entregue])).status_code, 200)
            self.assertEqual(self._post(_envelope(statuses=[lido, entregue])).status_code, 200)
            self.assertEqual(self._post(_envelope(statuses=[entregue])).status_code, 200)
            linha = self._linhas()[0]
            self.assertEqual(linha.status, "read")
            eventos = self._status()
            self.assertEqual(sorted(e.status for e in eventos), ["delivered", "read"])
            falha = {"id": "wamid.SAIDA0001", "status": "failed", "timestamp": "1764461200",
                     "recipient_id": "5511999990000",
                     "errors": [{"code": 131047, "title": "Re-engagement message", "message": "texto longo do erro"}]}
            self._post(_envelope(statuses=[falha]))
            saida = [e for e in self._status() if e.wamid == "wamid.SAIDA0001"]
            self.assertEqual(len(saida), 1)
            self.assertEqual(saida[0].status, "failed")
            self.assertIn("131047", saida[0].erro)
            self.assertNotIn("texto longo", saida[0].erro)
            self.assertFalse(any(m.wamid == "wamid.SAIDA0001" for m in self._linhas()))
            self._post(_envelope(statuses=[{
                "id": "wamid.DEPOIS0001", "status": "sent", "timestamp": "1764461300",
                "recipient_id": "5511999990000"}]))
            self._post(_envelope(messages=[_mensagem(wamid="wamid.DEPOIS0001", timestamp="1764461300")]))
            depois = next(m for m in self._linhas() if m.wamid == "wamid.DEPOIS0001")
            self.assertEqual(depois.status, "sent")

        def test_listagem_exige_o_token_da_caixa_de_entrada(self):
            self._post(_envelope(messages=[
                _mensagem(wamid="wamid.ANTIGA0001", texto="antiga", timestamp="1764460800"),
                _mensagem(wamid="wamid.NOVA000001", texto="nova", timestamp="1764462000"),
            ], contacts=CONTATO))
            self.assertEqual(self.http.get("/v1/whatsapp/mensagens").status_code, 401)
            self.assertEqual(self.http.get("/v1/whatsapp/mensagens", headers={"Authorization": "Bearer errado"}).status_code, 401)
            self.assertEqual(self.http.get("/v1/whatsapp/mensagens", headers={"Authorization": "Bearer token-de-teste"}).status_code, 401)
            os.environ["WHATSAPP_INBOX_TOKEN"] = ""
            vazia = self.http.get("/v1/whatsapp/mensagens", headers={"Authorization": f"Bearer {TOKEN_INBOX}"})
            self.assertEqual(vazia.status_code, 401)
            self.assertNotIn(TOKEN_INBOX, vazia.text)
            os.environ["WHATSAPP_INBOX_TOKEN"] = TOKEN_INBOX
            quando = datetime.fromtimestamp(1764460800).strftime("%Y-%m-%d %H:%M:%S")
            lista = self.http.get("/v1/whatsapp/mensagens", params={"desde": quando, "limite": 10},
                                  headers={"Authorization": f"Bearer {TOKEN_INBOX}"})
            self.assertEqual(lista.status_code, 200, lista.text)
            mensagens = lista.json()["mensagens"]
            self.assertEqual([m["wamid"] for m in mensagens], ["wamid.NOVA000001", "wamid.ANTIGA0001"])
            self.assertEqual(mensagens[0]["texto"], "nova")
            self.assertNotIn("payload", mensagens[0])
            self.assertNotIn(SEGREDO, lista.text)
            corte = datetime.fromtimestamp(1764462000).strftime("%Y-%m-%d %H:%M:%S")
            so_nova = self.http.get("/v1/whatsapp/mensagens", params={"desde": corte},
                                    headers={"Authorization": f"Bearer {TOKEN_INBOX}"})
            self.assertEqual([m["wamid"] for m in so_nova.json()["mensagens"]], ["wamid.NOVA000001"])

        def test_objeto_alheio_nao_grava(self):
            r = self._post(_envelope(messages=[_mensagem()], objeto="instagram"))
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(self._linhas(), [])

        def _central(self):
            r = self.http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                               headers={"X-Central-Login": "1"})
            self.assertEqual(r.status_code, 200, r.text)
            return {"X-Central-CSRF": r.json()["csrf"]}

        def test_webhook_nao_envia_mensagem(self):
            with mock.patch("backend.whatsapp._abrir_meta") as envio:
                r = self._post(_envelope(messages=[_mensagem(wamid="wamid.NAOENVIA01")], contacts=CONTATO))
            self.assertEqual(r.status_code, 200, r.text)
            envio.assert_not_called()

        def test_loja_nao_ve_e_a_central_le_e_responde(self):
            agora = str(int(datetime.now().timestamp()))
            self._post(_envelope(messages=[_mensagem(wamid="wamid.DONO000001", timestamp=agora)], contacts=CONTATO))
            self.assertEqual(self.http.get("/v1/painel/whatsapp/conversas").status_code, 404)
            self.assertEqual(self.http.get("/v1/fornecedor/whatsapp/conversas").status_code, 401)
            self.assertEqual(self.http.get("/v1/fornecedor/whatsapp/conversas",
                                           headers={"Authorization": "Bearer token-da-loja-1"}).status_code, 401)
            os.environ["WHATSAPP_PHONE_NUMBER_ID"] = "123456789"
            os.environ["WHATSAPP_ACCESS_TOKEN"] = "token-acesso-teste"
            csrf = self._central()
            lista = self.http.get("/v1/fornecedor/whatsapp/conversas")
            self.assertEqual(lista.status_code, 200, lista.text)
            self.assertEqual(lista.json()["conversas"][0]["nao_lidas"], 1)
            self.assertEqual(lista.json()["conversas"][0]["nome"], "Ana")
            self.assertNotIn("token-acesso-teste", lista.text)
            aberta = self.http.get("/v1/fornecedor/whatsapp/conversas/5511999990000")
            self.assertEqual(aberta.status_code, 200, aberta.text)
            self.assertEqual(aberta.json()["mensagens"][0]["sentido"], "entrada")
            self.assertTrue(aberta.json()["pode_responder"])
            de_novo = self.http.get("/v1/fornecedor/whatsapp/conversas")
            self.assertEqual(de_novo.json()["conversas"][0]["nao_lidas"], 0)
            sem_csrf = self.http.post("/v1/fornecedor/whatsapp/conversas/5511999990000/mensagem", json={"texto": "oi"})
            self.assertEqual(sem_csrf.status_code, 403)
            corpo = b'{"messages":[{"id":"wamid.ENVIADA0001"}]}'
            with mock.patch("backend.whatsapp._abrir_meta", return_value=_Resposta(corpo)) as envio:
                r = self.http.post("/v1/fornecedor/whatsapp/conversas/5511999990000/mensagem",
                                   json={"texto": "Olá, já te respondo"}, headers=csrf)
            self.assertEqual(r.status_code, 200, r.text)
            envio.assert_called_once()
            pedido = envio.call_args.args[0]
            self.assertEqual(pedido.full_url, "https://graph.facebook.com/v21.0/123456789/messages")
            self.assertEqual(pedido.get_header("Authorization"), "Bearer token-acesso-teste")
            self.assertIn("Olá, já te respondo", pedido.data.decode())
            self.assertNotIn("token-acesso-teste", r.text)
            historico = self.http.get("/v1/fornecedor/whatsapp/conversas/5511999990000").json()["mensagens"]
            self.assertEqual(historico[-1]["sentido"], "saida")
            self.assertEqual(historico[-1]["status"], "sent")
            self.assertEqual(historico[-1]["texto"], "Olá, já te respondo")

        def test_fora_da_janela_nao_chama_a_api(self):
            antigo = str(int((datetime.now() - timedelta(hours=25)).timestamp()))
            self._post(_envelope(messages=[_mensagem(wamid="wamid.ANTIGA0002", timestamp=antigo)], contacts=CONTATO))
            os.environ["WHATSAPP_PHONE_NUMBER_ID"] = "123456789"
            os.environ["WHATSAPP_ACCESS_TOKEN"] = "token-acesso-teste"
            csrf = self._central()
            with mock.patch("backend.whatsapp._abrir_meta") as envio:
                r = self.http.post("/v1/fornecedor/whatsapp/conversas/5511999990000/mensagem",
                                   json={"texto": "oi"}, headers=csrf)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertIn("template", r.text)
            envio.assert_not_called()
            self.assertNotIn("token-acesso-teste", r.text)
            agora = str(int(datetime.now().timestamp()))
            self._post(_envelope(messages=[_mensagem(wamid="wamid.RECENTE001", timestamp=agora)], contacts=CONTATO))

            def recusou(pedido):
                raise urllib.error.HTTPError(
                    pedido.full_url, 400, "bad", {}, io.BytesIO(b'{"error":{"code":131047,"message":"Re-engagement"}}'))

            with mock.patch("backend.whatsapp._abrir_meta", side_effect=recusou):
                r = self.http.post("/v1/fornecedor/whatsapp/conversas/5511999990000/mensagem",
                                   json={"texto": "oi de novo"}, headers=csrf)
            self.assertEqual(r.status_code, 409, r.text)
            self.assertIn("template", r.text)
            self.assertFalse(any(m.sentido == "saida" for m in self._linhas()))

        def test_sem_token_de_envio_nao_chama_a_api(self):
            agora = str(int(datetime.now().timestamp()))
            self._post(_envelope(messages=[_mensagem(wamid="wamid.SEMTOKEN01", timestamp=agora)], contacts=CONTATO))
            os.environ["WHATSAPP_PHONE_NUMBER_ID"] = "123456789"
            os.environ["WHATSAPP_ACCESS_TOKEN"] = ""
            csrf = self._central()
            with mock.patch("backend.whatsapp._abrir_meta") as envio:
                r = self.http.post("/v1/fornecedor/whatsapp/conversas/5511999990000/mensagem",
                                   json={"texto": "oi"}, headers=csrf)
            self.assertEqual(r.status_code, 502, r.text)
            envio.assert_not_called()
            self.assertNotIn("123456789", r.text)


class _Resposta:
    def __init__(self, corpo: bytes):
        self._corpo = corpo

    def read(self):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False
