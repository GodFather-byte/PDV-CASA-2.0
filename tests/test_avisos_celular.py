"""Notificação no celular, saúde dos caixas e "atualizar todas" na central."""
import base64
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock

from tests.test_painel_dono import BaseNuvem, TestClient, cabecalho, nuvem

try:
    from backend import alertas_fornecedor, avisos_celular as avisos, saude_caixas
    from backend.erros_caixa import ErroCaixa
    from backend.memoria_nuvem import memoria
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
except (ImportError, RuntimeError):
    avisos = None


def b64(dados):
    return base64.urlsafe_b64encode(dados).decode().rstrip("=")


@unittest.skipIf(TestClient is None or avisos is None, "fastapi/httpx não instalados")
class BaseAvisos(BaseNuvem):
    def setUp(self):
        super().setUp()
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        chave = os.path.join(pasta.name, "licenca.key")
        with open(chave, "w") as arquivo:
            arquivo.write("11" * 32)
        ambiente = mock.patch.dict(os.environ, {"PDV_LICENCA_CHAVE": chave})
        ambiente.start()
        self.addCleanup(ambiente.stop)
        self.limpar()
        self.addCleanup(self.limpar)
        self.privada = ec.generate_private_key(ec.SECP256R1())
        self.segredo = b"0123456789abcdef"

    @staticmethod
    def limpar():
        with nuvem.SessionLocal() as db:
            for modelo in (avisos.Aparelho, avisos.ConfigAvisos, avisos.Enviado, ErroCaixa):
                db.query(modelo).delete()
            db.commit()
        avisos.esquecer()

    def aparelho(self, nome="a", host="fcm.googleapis.com"):
        ponto = self.privada.public_key().public_bytes(serialization.Encoding.X962,
                                                       serialization.PublicFormat.UncompressedPoint)
        return {"endpoint": f"https://{host}/fcm/send/{nome}", "keys": {"p256dh": b64(ponto), "auth": b64(self.segredo)}}

    def ligar(self, sessao, **k):
        r = self.http.post("/v1/painel/avisos/ligar", json=self.aparelho(**k), headers=sessao)
        self.assertEqual(r.status_code, 200, r.text)


class TesteAparelho(BaseAvisos):
    def test_chave_do_servidor_e_sempre_a_mesma_e_nao_e_a_da_licenca(self):
        chave = avisos.chave_publica()
        self.assertEqual((chave, len(base64.urlsafe_b64decode(chave + "="))), (avisos.chave_publica(), 65))
        self.assertNotIn("11" * 32, str(avisos._chave().private_numbers().private_value))

    def test_endereco_que_nao_e_de_navegador_e_recusado(self):
        dono = self.entrar()
        for ruim in ("http://fcm.googleapis.com/x", "https://127.0.0.1/x", "https://fcm.googleapis.com.mau.com/x",
                     "https://user@fcm.googleapis.com/x", "https://fcm.googleapis.com:8443/x", "https://evilpush.apple.com/x"):
            r = self.http.post("/v1/painel/avisos/ligar", json={**self.aparelho(), "endpoint": ruim}, headers=dono)
            self.assertEqual(r.status_code, 422, ruim)
        self.assertEqual(self.http.post("/v1/painel/avisos/ligar", json=self.aparelho()).status_code, 401)

    def test_mensagem_chega_cifrada_e_so_o_aparelho_abre(self):
        import http_ece
        self.ligar(self.entrar())
        with mock.patch("requests.post", return_value=mock.Mock(status_code=201, text="")) as post, \
                mock.patch("requests.Session.post", return_value=mock.Mock(status_code=201, text="")) as sessao_post, \
                nuvem.SessionLocal() as db:
            self.assertEqual(avisos.mandar(db, ["loja:ADEGA-1"], "Caixa fechado", "Faltou R$ 20,00", "/painel/"), 1)
        chamada = post.call_args or sessao_post.call_args
        corpo = chamada.kwargs["data"]
        self.assertNotIn(b"Faltou", corpo)
        claro = json.loads(http_ece.decrypt(corpo, private_key=self.privada, auth_secret=self.segredo, version="aes128gcm"))
        self.assertEqual((claro["titulo"], claro["texto"]), ("Caixa fechado", "Faltou R$ 20,00"))
        self.assertTrue(any(k.lower() == "authorization" and v.startswith("vapid") for k, v in chamada.kwargs["headers"].items()))

    def test_aparelho_que_saiu_e_apagado(self):
        self.ligar(self.entrar())
        with mock.patch.object(avisos, "_entregar", return_value=410), nuvem.SessionLocal() as db:
            self.assertEqual(avisos.mandar(db, ["loja:ADEGA-1"], "t", "x", "/"), 0)
            self.assertEqual(db.query(avisos.Aparelho).count(), 0)

    def test_entrega_nao_segura_conexao_do_banco(self):
        """A nuvem tem quatro conexões ao todo: esperar o celular com uma na mão travaria o envio das lojas."""
        self.ligar(self.entrar())
        presas = []
        with nuvem.SessionLocal() as db:
            def entregar(*_):
                presas.append(db.in_transaction())
                return 201
            with mock.patch.object(avisos, "_entregar", side_effect=entregar):
                avisos.mandar(db, ["loja:ADEGA-1"], "t", "x", "/", "evento|1")
                avisos.mandar(db, ["loja:ADEGA-1"], "t", "x", "/")
        self.assertEqual(presas, [False, False])

    def test_desligar_e_isolamento_entre_lojas(self):
        um, dois = self.entrar(), self.entrar("ADEGA-2", "senha-forte-2")
        self.ligar(um)
        self.http.post("/v1/painel/avisos/desligar", json={"endpoint": self.aparelho()["endpoint"]}, headers=dois)
        self.assertEqual(self.http.get("/v1/painel/avisos", headers=um).json()["aparelhos"], 1)
        self.assertEqual(self.http.get("/v1/painel/avisos", headers=dois).json()["aparelhos"], 0)
        self.http.post("/v1/painel/avisos/desligar", json={"endpoint": self.aparelho()["endpoint"]}, headers=um)
        self.assertEqual(self.http.get("/v1/painel/avisos", headers=um).json()["aparelhos"], 0)


class TesteAcontecimentos(BaseAvisos):
    AGORA = datetime(2026, 10, 3, 22, 0)

    def lista(self, retrato=None, vendas=None, **c):
        return [(t, x) for _, t, x in avisos.acontecimentos("ADEGA-1", retrato or {}, vendas or [], {**avisos.PADRAO, **c},
                                                             self.AGORA)]

    def fechamento(self, resultado, quando="2026-10-03 21:50:00"):
        return {"fechamentos": [{"dia": "2026-10-03", "turno_numero": 2, "operador": "ANA", "aberto_em": "2026-10-03 09:00:00",
                                 "fechado_em": quando, "esperado_cent": 50000, "valor_final_cent": 50000 + resultado,
                                 "resultado_cent": resultado}]}

    def test_fechamento_so_com_diferenca_que_interessa(self):
        self.assertIn("faltou R$ 20,00", self.lista(self.fechamento(-2000))[0][0])
        self.assertIn("sobrou", self.lista(self.fechamento(2000))[0][0])
        self.assertEqual(self.lista(self.fechamento(-500)), [])
        self.assertEqual(self.lista(self.fechamento(-2000, "2026-10-03 12:00:00")), [])       # ficou sem internet: passou
        self.assertIn("sem diferença", self.lista(self.fechamento(0), fechamento="todos")[0][0])
        self.assertEqual(self.lista(self.fechamento(-9000), fechamento="nao"), [])

    def test_sangria_e_cancelamento_pelos_limites(self):
        r = {"sangrias": [{"dia": "2026-10-03", "criado_em": "2026-10-03 21:00:00", "valor_cent": v, "operador": "ANA",
                           "descricao": "cofre", "turno_numero": 1} for v in (49999, 80000)]}
        self.assertEqual([t for t, _ in self.lista(r)], ["Sangria de R$ 800,00"])
        self.assertEqual(self.lista(r, sangria_cent=0), [])
        v = [{"uuid": "u", "status": s, "total_cent": 15000, "fechada_em": "2026-10-03 21:30:00", "operador": "ANA",
              "motivo_cancelamento": "Cliente desistiu"} for s in ("fechada", "cancelada")]
        self.assertEqual(self.lista(vendas=v), [("Venda cancelada de R$ 150,00",
                                                  "ANA, às 21:30. Motivo: Cliente desistiu.")])

    def test_mesmo_envio_repetido_avisa_uma_vez(self):
        dono = self.entrar()
        self.ligar(dono)
        agora = datetime.now()
        retrato = self.fechamento(-5000, (agora - timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S"))
        with mock.patch.object(avisos, "_entregar", return_value=201) as entregar:
            avisos.do_envio("ADEGA-1", retrato, [])
            avisos.do_envio("ADEGA-1", retrato, [])
            avisos.do_envio("ADEGA-2", retrato, [])
        self.assertEqual(entregar.call_count, 1)
        self.assertIn("faltou R$ 50,00", entregar.call_args.args[1])

    def test_limites_pelo_painel(self):
        dono = self.entrar()
        novo = {"fechamento": "todos", "diferenca_cent": 0, "sangria_cent": 100, "cancelamento_cent": 0, "resumo": False}
        r = self.http.post("/v1/painel/avisos/config", json=novo, headers=dono)
        self.assertEqual(r.json()["config"], novo)
        for ruim in ({**novo, "fechamento": "x"}, {**novo, "sangria_cent": -1}, {**novo, "sangria_cent": "10"}):
            self.assertEqual(self.http.post("/v1/painel/avisos/config", json=ruim, headers=dono).status_code, 422)

    def test_envio_do_caixa_sem_aparelho_nao_consulta_nada_alem_do_primeiro(self):
        with nuvem.SessionLocal() as db:
            avisos.destinos_com_aparelho(db)
        with mock.patch.object(avisos, "config") as config:
            r = self.http.post("/v1/painel/envio", json={"vendas": []}, headers=cabecalho())
        self.assertEqual(r.status_code, 200)
        config.assert_not_called()


class TesteCentral(BaseAvisos):
    def test_caixa_caido_vai_para_o_celular_do_fornecedor_uma_vez_mesmo_sem_email(self):
        with nuvem.SessionLocal() as db:
            avisos.inscrever(db, avisos.CENTRAL, self.aparelho())
            item = {"chave": "caido|x", "tipo": "caido", "loja": "ADEGA-1", "texto": "Adega 1 parou"}
            with mock.patch.object(alertas_fornecedor, "destino", return_value=""), \
                    mock.patch.object(alertas_fornecedor, "caixas_caidos", return_value=[item]), \
                    mock.patch.object(alertas_fornecedor, "erros_novos", return_value=[]), \
                    mock.patch.object(avisos, "_entregar", return_value=201) as entregar:
                alertas_fornecedor.varrer(db)
                alertas_fornecedor.varrer(db)
        self.assertEqual(entregar.call_count, 1)

    def test_rotas_da_central_exigem_a_central(self):
        for metodo, rota in (("get", "saude-caixas"), ("get", "avisos-celular"), ("post", "atualizar-todas"),
                             ("post", "avisos-celular/ligar")):
            r = getattr(self.http, metodo)("/v1/fornecedor/" + rota, **({"json": {}} if metodo == "post" else {}))
            self.assertEqual(r.status_code, 401, rota)

    def test_saude_diz_a_causa_em_palavras(self):
        agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        trilhas = (("a" * 64, "socket.py:850 create\ndatabase\\rede.py:536 _ligar", 51), ("b" * 64, "ui_qt/app.py:1 main", 3),
                   ("c" * 64, "controllers/utilitario_controller.py:49 backup", 2))
        with nuvem.SessionLocal() as db:
            for assinatura, trilha, vezes in trilhas:
                db.add(ErroCaixa(chave_loja="ADEGA-1", assinatura=assinatura, nivel="warning", modulo="travamento",
                                 traceback=trilha, contexto="versao=1.14.63 parada=12s inicio=x", vezes=vezes,
                                 criado_em=agora, atualizado_em=agora))
            db.commit()
            loja = saude_caixas.resumo(db)[0]
        self.assertEqual((loja["chave"], loja["travadas"], loja["pior_seg"]), ("ADEGA-1", 56, 12))
        self.assertEqual([c["nome"] for c in loja["causas"]], ["Esperando o caixa principal pela rede",
                                                                saude_caixas.SEM_CAUSA[0], "Fazendo backup"])

    def test_atualizar_todas_pede_para_cada_loja_ativa(self):
        memoria.zerar()
        pedidas = []
        app = nuvem.app
        rota = next(r for r in self._rotas(app) if getattr(r, "path", "") == "/v1/fornecedor/atualizar-todas")
        with nuvem.SessionLocal() as db:                                    # a suíte inteira divide o banco da nuvem
            ativas = sorted(c for (c,) in db.query(nuvem.Loja.chave_loja).filter_by(ativa=True))
        self.assertIn("ADEGA-1", ativas)
        with nuvem.SessionLocal() as db, mock.patch.object(memoria, "pedir_atualizacao", side_effect=pedidas.append):
            r = rota.endpoint(dados={"motivo": "versão nova"}, _=None, db=db)
        self.assertEqual(sorted(pedidas), ativas)
        self.assertEqual(r["lojas"], len(ativas))

    @staticmethod
    def _rotas(app):
        fila = list(app.routes)
        while fila:
            r = fila.pop()
            fila += list(getattr(r, "routes", None) or [])
            yield r


if __name__ == "__main__":
    unittest.main()
