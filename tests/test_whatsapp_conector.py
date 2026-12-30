"""Conector do Claude e fechamento por WhatsApp: desligado de fábrica, OAuth, contatos liberados, limites e envio."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import unittest
import urllib.error
from datetime import datetime, timedelta
from unittest import mock
from urllib.parse import parse_qs, urlsplit

try:
    from fastapi.testclient import TestClient
    from tests.test_nuvem import nuvem, preparar_lojas
    from backend import central_fornecedor as central, fechamentos, whatsapp, whatsapp_conector as conector
    from backend import whatsapp_envios as envios
except (ImportError, RuntimeError):
    TestClient = nuvem = None

VERIFICADOR = "v" * 64
DESAFIO = base64.urlsafe_b64encode(hashlib.sha256(VERIFICADOR.encode()).digest()).rstrip(b"=").decode()
MEUS = ("WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_ACCESS_TOKEN", "PUBLIC_BASE_URL", "PDV_CENTRAL_EMAIL")


class _Resposta:
    def __init__(self, corpo: bytes):
        self._corpo = corpo

    def read(self, _tamanho=-1):
        return self._corpo

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


@unittest.skipIf(TestClient is None, "Dependências da nuvem ausentes")
class BaseConector(unittest.TestCase):
    def setUp(self):
        preparar_lojas()
        guardadas = {nome: os.environ.get(nome) for nome in MEUS}

        def devolver():
            for nome, valor in guardadas.items():
                os.environ.pop(nome, None) if valor is None else os.environ.__setitem__(nome, valor)
        self.addCleanup(devolver)
        for nome in MEUS:
            os.environ.pop(nome, None)
        os.environ.update(WHATSAPP_PHONE_NUMBER_ID="123456789", WHATSAPP_ACCESS_TOKEN="token-meta-teste")
        self.limpar()
        self.addCleanup(self.limpar)
        with central._trava:
            central._tentativas.clear()
        self.http = TestClient(nuvem.app, base_url="https://testserver")
        self.addCleanup(self.http.close)
        r = self.http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"}, headers={"X-Central-Login": "1"})
        self.csrf = {"X-Central-CSRF": r.json()["csrf"]}
        self.saidas = []                                   # o que foi para a Meta, na ordem
        self.meta = mock.patch.object(whatsapp, "_abrir_meta", side_effect=self.responder_meta)
        self.meta.start()
        self.addCleanup(self.meta.stop)
        self.erro_meta = None

    def limpar(self):
        with nuvem.SessionLocal() as db:
            for modelo in (envios.WhatsappConfig, envios.WhatsappContato, envios.WhatsappEnvio, conector.WhatsappAcesso,
                           whatsapp.WhatsappMensagem, whatsapp.WhatsappStatus, fechamentos.PainelFechamento,
                           fechamentos.FechamentoAviso, central.SessaoFornecedor, central.AuditoriaFornecedor):
                db.query(modelo).delete()
            db.commit()
        envios.esquecer_chave()

    def responder_meta(self, pedido):
        self.saidas.append(json.loads(pedido.data))
        if self.erro_meta is not None:
            raise self.erro_meta
        return _Resposta(json.dumps({"messages": [{"id": f"wamid.SAIDA{len(self.saidas):05d}"}]}).encode())

    def recusar(self, codigo):
        return urllib.error.HTTPError("https://graph", 400, "x", {}, io.BytesIO(
            json.dumps({"error": {"code": codigo, "message": "x"}}).encode()))

    def central(self, rota, dados=None, esperado=200):
        rota = "/v1/fornecedor/conector" + rota
        r = self.http.get(rota) if dados is None else self.http.post(rota, json=dados, headers=self.csrf)
        self.assertEqual(r.status_code, esperado, r.text)
        return r.json()

    def liberar(self, nome="Ana", numero="11 99999-0001", lojas=(), **extra):
        r = self.central("/contatos", {"nome": nome, "numero": numero, "lojas": list(lojas), "aceitou": True, **extra})
        return next(c for c in r["contatos"] if c["nome"] == nome)

    def escreveu(self, wa_id="5511999990001", ha=timedelta(minutes=5), texto="oi", n=1):
        quando = (datetime.now() - ha).strftime(envios.FORMATO)
        with nuvem.SessionLocal() as db:
            db.add(whatsapp.WhatsappMensagem(wamid=f"wamid.ENTRADA{wa_id}{n}", wa_id=wa_id, nome="Perfil", tipo="text",
                                             texto=texto, ocorrido_em=quando, recebido_em=quando, sentido="entrada"))
            db.commit()

    # ---- caminho do Claude
    def pedir_codigo(self, **trocas):
        campos = {"client_id": conector.CLIENTE, "redirect_uri": conector.RETORNO, "response_type": "code",
                  "code_challenge": DESAFIO, "code_challenge_method": "S256", "state": "estado-1",
                  "resource": conector.recurso(), **trocas}
        return self.http.get("/v1/whatsapp/oauth/autorizar", params=campos, follow_redirects=False)

    def codigo(self):
        r = self.pedir_codigo()
        self.assertEqual(r.status_code, 303, r.text)
        destino = r.headers["location"]
        self.assertTrue(destino.startswith("https://willpdv.com.br/central/#conector="), destino)
        volta = self.central("/autorizar", {"pedido": destino.split("=", 1)[1]})["destino"]
        self.assertTrue(volta.startswith(conector.RETORNO + "?"))
        q = parse_qs(urlsplit(volta).query)
        self.assertEqual((q["state"], q["iss"]), (["estado-1"], ["https://willpdv.com.br"]))
        return q["code"][0]

    def token(self, **campos):
        return self.http.post("/v1/whatsapp/oauth/token", data={"client_id": conector.CLIENTE, **campos})

    def trocar_codigo(self, codigo, **trocas):
        return self.token(**{"grant_type": "authorization_code", "code": codigo, "redirect_uri": conector.RETORNO,
                             "code_verifier": VERIFICADOR, "resource": conector.recurso(), **trocas})

    def conectar(self):
        self.central("/config", {"conector_ligado": True})
        r = self.trocar_codigo(self.codigo())
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def mcp(self, metodo, parametros=None, acesso=None, **cabecalhos):
        return self.http.post("/v1/whatsapp/mcp", json={"jsonrpc": "2.0", "id": 1, "method": metodo, "params": parametros or {}},
                              headers={**({"Authorization": "Bearer " + acesso} if acesso else {}), **cabecalhos})

    def ferramenta(self, acesso, nome, **argumentos):
        r = self.mcp("tools/call", {"name": nome, "arguments": argumentos}, acesso)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["result"]


class TesteAcesso(BaseConector):
    def test_nasce_desligado_e_nada_responde(self):
        self.assertFalse(self.central("")["conector_ligado"])
        self.assertEqual(self.mcp("tools/list").status_code, 404)
        self.assertEqual(self.mcp("tools/list", acesso="x" * 40).status_code, 404)
        for rota in ("/.well-known/oauth-authorization-server", "/.well-known/oauth-protected-resource",
                     "/.well-known/oauth-protected-resource/v1/whatsapp/mcp"):
            self.assertEqual(self.http.get(rota).status_code, 404, rota)
        self.assertEqual(self.pedir_codigo().status_code, 404)
        self.assertEqual(self.token(grant_type="refresh_token", refresh_token="x" * 40).status_code, 404)
        self.assertEqual(self.http.post("/v1/whatsapp/oauth/registrar", json={}).status_code, 404)

    def test_rotas_da_central_exigem_sessao_e_csrf(self):
        rotas = ("/config", "/contatos", "/contatos/1/apagar", "/desconectar", "/numero", "/pedido", "/autorizar")
        for rota in rotas:
            self.assertEqual(self.http.post("/v1/fornecedor/conector" + rota, json={}).status_code, 403, rota)
        with TestClient(nuvem.app, base_url="https://testserver") as fora:
            self.assertEqual(fora.get("/v1/fornecedor/conector").status_code, 401)
            for rota in rotas:
                self.assertEqual(fora.post("/v1/fornecedor/conector" + rota, json={}, headers=self.csrf).status_code, 401, rota)

    def test_caminho_completo_do_claude(self):
        self.central("/config", {"conector_ligado": True})
        r = self.mcp("tools/list")
        self.assertEqual(r.status_code, 401)
        self.assertIn('resource_metadata="https://willpdv.com.br/.well-known/oauth-protected-resource/v1/whatsapp/mcp"',
                      r.headers["www-authenticate"])
        dados = self.http.get("/.well-known/oauth-protected-resource/v1/whatsapp/mcp").json()
        self.assertEqual(dados["resource"], "https://willpdv.com.br/v1/whatsapp/mcp")
        servidor = self.http.get("/.well-known/oauth-authorization-server").json()
        self.assertEqual([servidor["issuer"]], dados["authorization_servers"])
        self.assertEqual(servidor["code_challenge_methods_supported"], ["S256"])
        r = self.http.post("/v1/whatsapp/oauth/registrar", json={"redirect_uris": [conector.RETORNO]})
        self.assertEqual((r.status_code, r.json()["client_id"]), (201, conector.CLIENTE))
        for outro in (["https://exemplo.com/volta"], [], None, "x"):
            self.assertEqual(self.http.post("/v1/whatsapp/oauth/registrar", json={"redirect_uris": outro}).status_code, 400)
        acesso = self.conectar()["access_token"]
        nomes = [t["name"] for t in self.mcp("tools/list", acesso=acesso).json()["result"]["tools"]]
        self.assertEqual(nomes, ["listar_contatos", "ler_mensagens", "enviar_mensagem", "enviar_fechamento"])
        self.assertTrue(self.central("")["conectado"])
        self.assertEqual(self.mcp("tools/list", acesso=acesso, Origin="https://exemplo.com").status_code, 403)
        self.assertEqual(self.mcp("tools/list", acesso=acesso, Origin="https://claude.ai").status_code, 200)
        self.assertEqual(self.http.get("/v1/whatsapp/mcp").status_code, 405)
        with nuvem.SessionLocal() as db:                   # o banco não guarda o valor de nenhum acesso
            self.assertFalse(any(acesso in (l.resumo, l.familia) for l in db.query(conector.WhatsappAcesso)))

    def test_pedido_errado_ou_vencido_nao_vira_codigo(self):
        self.central("/config", {"conector_ligado": True})
        for troca in ({"redirect_uri": "https://exemplo.com/"}, {"client_id": "outro"}, {"code_challenge": "curto"},
                      {"code_challenge_method": "plain"}, {"state": ""}, {"resource": "https://exemplo.com"}):
            self.assertEqual(self.pedir_codigo(**troca).status_code, 400, troca)
        pedido = conector.fechar_pedido("e", DESAFIO)
        self.central("/pedido", {"pedido": pedido})
        for ruim in (pedido[:-2] + "AA", "a.b", "", None, 3, "é.x"):
            self.central("/autorizar", {"pedido": ruim}, 400)
        with mock.patch.object(conector.time, "time", return_value=conector.time.time() + conector.VALE_PEDIDO_SEG + 5):
            self.central("/autorizar", {"pedido": pedido}, 400)

    def test_codigo_vale_uma_vez_e_so_com_o_verificador(self):
        self.central("/config", {"conector_ligado": True})
        codigo = self.codigo()
        for troca in ({"code_verifier": "w" * 64}, {"redirect_uri": "https://exemplo.com"}, {"client_id": "outro"},
                      {"resource": "https://exemplo.com"}, {"grant_type": "password"}):
            self.assertIn(self.trocar_codigo(codigo, **troca).status_code, (400, 401), troca)
        r = self.trocar_codigo(codigo)
        self.assertEqual(r.status_code, 200, r.text)
        acesso = r.json()["access_token"]
        self.assertEqual(self.mcp("ping", acesso=acesso).status_code, 200)
        r = self.trocar_codigo(codigo)                     # segunda vez: recusa e derruba o que o código tinha emitido
        self.assertEqual((r.status_code, r.json()["error"]), (400, "invalid_grant"))
        self.assertEqual(self.mcp("ping", acesso=acesso).status_code, 401)

    def test_renovacao_troca_e_a_antiga_derruba_a_conexao(self):
        primeiro = self.conectar()
        renovar = lambda valor: self.token(grant_type="refresh_token", refresh_token=valor)  # noqa: E731
        segundo = renovar(primeiro["refresh_token"])
        self.assertEqual(segundo.status_code, 200, segundo.text)
        self.assertNotEqual(segundo.json()["refresh_token"], primeiro["refresh_token"])
        self.assertEqual(renovar(primeiro["refresh_token"]).status_code, 200)      # resposta perdida: pede de novo logo
        with nuvem.SessionLocal() as db:
            db.query(conector.WhatsappAcesso).filter(conector.WhatsappAcesso.usado_em != "").update(
                {"usado_em": "2020-01-01 00:00:00"})
            db.commit()
        self.assertEqual(renovar(primeiro["refresh_token"]).status_code, 400)
        self.assertEqual(self.mcp("ping", acesso=segundo.json()["access_token"]).status_code, 401)

    def test_acesso_acaba_ao_vencer_desconectar_desligar_ou_trocar_a_credencial(self):
        dados = self.conectar()
        acesso = dados["access_token"]
        self.assertEqual(self.mcp("ping", acesso=dados["refresh_token"]).status_code, 401)
        with mock.patch.object(conector, "_agora", return_value=datetime.now() + timedelta(hours=2)):
            self.assertEqual(self.mcp("ping", acesso=acesso).status_code, 401)
        with mock.patch.dict(os.environ, {"PDV_API_TOKEN": "outra-credencial"}):
            self.assertEqual(self.mcp("ping", acesso=acesso).status_code, 401)
        self.central("/config", {"conector_ligado": False})
        self.assertEqual(self.mcp("ping", acesso=acesso).status_code, 404)
        self.central("/config", {"conector_ligado": True})
        self.assertEqual(self.mcp("ping", acesso=acesso).status_code, 200)
        self.assertFalse(self.central("/desconectar", {})["conectado"])
        self.assertEqual(self.mcp("ping", acesso=acesso).status_code, 401)


class TesteFerramentas(BaseConector):
    def test_so_manda_para_quem_foi_liberado_e_escreveu_ha_pouco(self):
        acesso = self.conectar()["access_token"]
        ana = self.liberar()
        r = self.ferramenta(acesso, "enviar_mensagem", contato_id=999, texto="oi")
        self.assertIn("não está liberado", r["content"][0]["text"])
        r = self.ferramenta(acesso, "enviar_mensagem", contato_id=ana["id"], texto="oi")
        self.assertIn("últimas 24 horas", r["content"][0]["text"])
        self.assertEqual(self.saidas, [])
        self.escreveu()
        self.assertTrue(self.ferramenta(acesso, "listar_contatos")["structuredContent"]["contatos"][0]["aceita_texto_agora"])
        r = self.ferramenta(acesso, "enviar_mensagem", contato_id=ana["id"], texto="Chego às 10h")
        self.assertFalse(r["isError"], r)
        self.assertEqual((self.saidas[0]["to"], self.saidas[0]["text"]["body"]), ("5511999990001", "Chego às 10h"))
        r = self.ferramenta(acesso, "enviar_mensagem", contato_id=ana["id"], texto="Chego às 10h")
        self.assertTrue(r["isError"])                      # a mesma mensagem de novo não sai
        self.assertEqual(len(self.saidas), 1)
        self.central("/contatos", {"id": ana["id"], "nome": "Ana", "numero": ana["numero"], "lojas": [], "aceitou": True,
                                   "ativo": False})
        self.assertTrue(self.ferramenta(acesso, "enviar_mensagem", contato_id=ana["id"], texto="outra")["isError"])
        self.assertEqual(len(self.saidas), 1)
        with nuvem.SessionLocal() as db:                   # o registro não leva o texto
            self.assertFalse(any("10h" in (e.detalhe + e.chave) for e in db.query(envios.WhatsappEnvio)))
        self.assertNotIn("token-meta-teste", json.dumps(self.central("")))

    def test_limite_por_hora_segura(self):
        acesso = self.conectar()["access_token"]
        ana = self.liberar()
        self.escreveu()
        self.central("/config", {"limite_hora": 2})
        saiu = [not self.ferramenta(acesso, "enviar_mensagem", contato_id=ana["id"], texto=f"aviso {n}")["isError"]
                for n in range(4)]
        self.assertEqual(saiu, [True, True, False, False])
        self.central("/config", {"limite_hora": 0}, 422)
        self.central("/config", {"limite_dia": 5000}, 422)
        self.central("/config", {"conector_ligado": "sim"}, 422)

    def test_le_so_os_contatos_liberados_ate_o_dono_abrir_o_resto(self):
        acesso = self.conectar()["access_token"]
        ana = self.liberar()
        self.escreveu("551199990001", texto="sem o nono dígito")
        self.escreveu("5511988887777", texto="cliente qualquer")
        ler = lambda **a: [m["texto"] for m in self.ferramenta(acesso, "ler_mensagens", **a)["structuredContent"]["mensagens"]]  # noqa: E731,E501
        self.assertEqual(ler(), ["sem o nono dígito"])
        self.assertEqual(ler(contato_id=ana["id"]), ["sem o nono dígito"])
        self.central("/config", {"ler_todas": True})
        self.assertEqual(sorted(ler()), ["cliente qualquer", "sem o nono dígito"])
        self.assertEqual(ler(desde="2099-01-01"), [])
        self.assertTrue(self.ferramenta(acesso, "ler_mensagens", desde="ontem")["isError"])
        with nuvem.SessionLocal() as db:
            self.assertEqual({m.lida for m in db.query(whatsapp.WhatsappMensagem)}, {0})

    def test_contato_so_entra_com_numero_valido_aceite_e_loja_que_existe(self):
        base = {"nome": "Ana", "numero": "11999990001", "lojas": [], "aceitou": True}
        for troca in ({"numero": "123"}, {"nome": " "}, {"aceitou": False}, {"lojas": ["NAO-EXISTE"]}, {"id": 999}):
            self.central("/contatos", {**base, **troca}, 422)
        self.assertEqual(self.liberar()["numero"], "5511999990001")
        self.central("/contatos", {**base, "nome": "Bia", "numero": "551199990001"}, 422)      # o mesmo, sem o nono dígito
        ana = self.central("")["contatos"][0]
        self.assertEqual(self.central(f"/contatos/{ana['id']}/apagar", {})["contatos"], [])

    def test_consulta_do_numero_na_meta_nao_manda_nada(self):
        corpo = {"display_phone_number": "+55 11 90000-0000", "verified_name": "Loja", "platform_type": "CLOUD_API",
                 "is_on_biz_app": False, "quality_rating": "GREEN"}
        with mock.patch.object(whatsapp, "_abrir_meta", return_value=_Resposta(json.dumps(corpo).encode())) as chamada:
            r = self.central("/numero", {})
        self.assertEqual((r["na_api"], r["no_aplicativo"]), (True, False))
        self.assertEqual(chamada.call_args.args[0].get_method(), "GET")
        with mock.patch.object(whatsapp, "_abrir_meta", side_effect=self.recusar(190)):
            self.central("/numero", {}, 502)


class TesteFechamento(BaseConector):
    FORMAS = [{"tipo": "Dinheiro", "esperado_cent": 15700}, {"tipo": "Cartão Débito", "esperado_cent": 4000},
              {"tipo": "Cartão Crédito", "esperado_cent": 6300}, {"tipo": "Pix", "esperado_cent": 50600}]

    def fechar(self, turno=1, loja="LOJA-1", ha=timedelta(minutes=2), formas=None, **dados):
        quando = (datetime.now() - ha).strftime(envios.FORMATO)
        f = {"valor_inicial_cent": 4800, "esperado_cent": 15700, "sangrias_cent": 0, "suprimentos_cent": 0,
             "formas": self.FORMAS if formas is None else formas, **dados}
        with nuvem.SessionLocal() as db:
            linha = fechamentos.PainelFechamento(
                chave_loja=loja, turno_numero=turno, dia=quando[:10], aberto_em=quando, fechado_em=quando, operador="ANA  B",
                dados=json.dumps(f), recebido_em=quando, resultado_cent=0)
            db.add(linha)
            db.commit()
            return linha.id

    def ligar(self, **extra):
        """Liga como se fosse ontem: os fechamentos destes testes chegam depois."""
        self.central("/config", {"fechamento_ligado": True})
        contato = self.liberar(lojas=["LOJA-1"], **extra)
        with nuvem.SessionLocal() as db:
            ontem = (datetime.now() - timedelta(days=1)).strftime(envios.FORMATO)
            db.query(envios.WhatsappConfig).update({"fechamento_desde": ontem})
            db.query(envios.WhatsappContato).update({"fechamentos_desde": ontem})
            db.commit()
        return contato

    def rodar(self):
        with mock.patch.object(fechamentos, "_agendar"), mock.patch.object(fechamentos, "_guardar_textos"):
            fechamentos.enviar_pendentes(enviar=lambda *a: None)

    def situacoes(self):
        with nuvem.SessionLocal() as db:
            return [(e.situacao, e.tentativas) for e in db.query(envios.WhatsappEnvio).order_by(envios.WhatsappEnvio.id)]

    def test_desligado_ou_antigo_nao_sai(self):
        self.liberar(lojas=["LOJA-1"])
        self.fechar()
        self.rodar()
        self.assertEqual(self.saidas, [])
        self.central("/config", {"fechamento_ligado": True})      # ligou agora: o que já tinha chegado não sai
        self.rodar()
        self.assertEqual(self.saidas, [])

    def test_sai_uma_vez_pelo_modelo_com_os_valores_certos(self):
        self.ligar()
        self.fechar()
        self.fechar(turno=2, loja="LOJA-2")                       # loja que o contato não recebe
        self.fechar(turno=3, ha=timedelta(hours=20))              # velho demais
        with nuvem.SessionLocal() as db:
            self.assertTrue(fechamentos.ha_pendentes(db))
        self.rodar()
        self.rodar()
        self.assertEqual(len(self.saidas), 1)
        modelo = self.saidas[0]["template"]
        self.assertEqual((modelo["name"], modelo["language"]["code"]), (envios.MODELO_NOME, "pt_BR"))
        valores = [p["text"] for p in modelo["components"][0]["parameters"]]
        self.assertEqual(valores[:2] + valores[3:], ["LOJA-1", "ANA B", "718,00", "109,00", "609,00"])
        self.assertRegex(valores[2], r"^\d\d/\d\d às \d\d:\d\d$")
        self.assertEqual(self.situacoes(), [("enviado", 1)])
        with nuvem.SessionLocal() as db:
            self.assertFalse(fechamentos.ha_pendentes(db))
            historico = db.query(whatsapp.WhatsappMensagem).filter_by(sentido="saida").one()
        self.assertNotIn("718", historico.texto)

    def test_quem_escreveu_ha_pouco_recebe_o_mesmo_texto_sem_modelo(self):
        self.ligar()
        self.escreveu()
        self.fechar(formas=[{"tipo": "DINHEIRO", "esperado_cent": 15700}, {"tipo": "Pix", "esperado_cent": 100}])
        self.rodar()
        texto = self.saidas[0]["text"]["body"]
        self.assertIn("Total do sistema: R$ 110,00\nTotal do dinheiro: R$ 109,00\nTotal da maquininha: R$ 1,00", texto)
        self.assertNotIn("{{", texto)

    def test_recusa_tenta_de_novo_com_intervalo_e_para_em_tres(self):
        self.ligar()
        self.fechar()
        self.erro_meta = self.recusar(132001)
        self.rodar()
        self.assertEqual(self.situacoes(), [("pendente", 1)])
        self.rodar()                                              # antes do intervalo: nada
        self.assertEqual(len(self.saidas), 1)
        for minutos in (10, 20, 30):
            self.erro_meta = self.recusar(132001)
            with mock.patch.object(envios, "_agora", return_value=datetime.now() + timedelta(minutes=minutos)):
                self.rodar()
        self.assertEqual(self.situacoes(), [("falhou", 3)])
        self.assertEqual(len(self.saidas), 3)
        self.assertIn("não foi aprovado", self.central("")["envios"][0]["detalhe"])

    def test_resposta_incerta_nao_repete(self):
        self.ligar()
        self.fechar()
        self.erro_meta = TimeoutError()
        self.rodar()
        self.erro_meta = None
        with mock.patch.object(envios, "_agora", return_value=datetime.now() + timedelta(minutes=30)):
            self.rodar()
        self.assertEqual((self.situacoes(), len(self.saidas)), ([("incerto", 1)], 1))

    def test_erro_no_whatsapp_nao_segura_o_email(self):
        self.ligar()
        self.fechar()
        with nuvem.SessionLocal() as db:
            db.add(fechamentos.FechamentoAviso(chave_loja="LOJA-1", ativo=True, emails="dono@exemplo.com"))
            db.query(fechamentos.PainelFechamento).update({"email_situacao": "pendente"})
            db.commit()
        mandados = []
        with mock.patch.object(envios, "enviar_fechamentos", side_effect=RuntimeError("x")), \
                mock.patch.object(fechamentos, "_agendar"), mock.patch.object(fechamentos, "_guardar_textos"):
            r = fechamentos.enviar_pendentes(enviar=lambda *a: mandados.append(a))
        self.assertEqual((r["enviados"], len(mandados)), (1, 1))

    def test_a_pedido_so_a_loja_do_contato_e_sem_repetir(self):
        acesso = self.conectar()["access_token"]
        ana = self.liberar(lojas=["LOJA-1"])
        self.fechar(turno=7)
        self.assertTrue(self.ferramenta(acesso, "enviar_fechamento", contato_id=ana["id"], loja="LOJA-2")["isError"])
        r = self.ferramenta(acesso, "enviar_fechamento", contato_id=ana["id"], loja="LOJA-1")
        self.assertEqual((r["isError"], r["structuredContent"]["turno"]), (False, 7))
        self.assertTrue(self.ferramenta(acesso, "enviar_fechamento", contato_id=ana["id"])["isError"])
        self.assertEqual(len(self.saidas), 1)
        with mock.patch.object(envios, "_agora", return_value=datetime.now() + timedelta(minutes=2)):
            self.assertFalse(self.ferramenta(acesso, "enviar_fechamento", contato_id=ana["id"], repetir=True)["isError"])

    def test_modelo_segue_as_regras_da_meta(self):
        self.assertEqual([f"{{{{{n}}}}}" in envios.MODELO_TEXTO for n in range(1, 8)], [True] * 6 + [False])
        self.assertFalse(envios.MODELO_TEXTO.startswith("{{") or envios.MODELO_TEXTO.rstrip().endswith("}}"))
        self.assertLessEqual(len(envios.MODELO_TEXTO), 1024)


if __name__ == "__main__":
    unittest.main()
