"""Copiloto com duas IAs: o adaptador do Gemini (ferramentas, assinaturas de pensamento, erros), a escolha da IA na
conversa, PDF e áudio (o Gemini transcreve para o Claude) e o histórico das conversas guardado na nuvem.
Nenhuma chamada real: a API das duas IAs é simulada."""
import base64
import io
import json
import os
import unittest
from unittest import mock
from urllib.error import HTTPError

from tests.test_copiloto import BaseCopiloto, TestClient, copiloto, falar, nuvem, usar

try:
    from backend import copiloto_conversas as conversas, copiloto_gemini as gemini, ia
    from fastapi import HTTPException
except (ImportError, RuntimeError):
    gemini = None

PDF = base64.b64encode(b"%PDF-1.4\n" + b"0" * 80).decode()
WAV = base64.b64encode(b"RIFF" + b"0" * 80).decode()


class _Resposta(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False


def chamada_gemini(nome, argumentos, ident="fc-1", assinatura="ASSINATURA-A"):
    return {"candidates": [{"finishReason": "STOP", "content": {"role": "model", "parts": [
        {"functionCall": {"id": ident, "name": nome, "args": argumentos}, "thoughtSignature": assinatura}]}}],
        "usageMetadata": {"promptTokenCount": 900, "candidatesTokenCount": 30, "thoughtsTokenCount": 20}}


def texto_gemini(texto, motivo="STOP"):
    return {"candidates": [{"finishReason": motivo, "content": {"role": "model", "parts": [
        {"text": "raciocínio", "thought": True}, {"text": texto, "thoughtSignature": "ASSINATURA-FINAL"}]}}],
        "usageMetadata": {"promptTokenCount": 1100, "candidatesTokenCount": 60, "thoughtsTokenCount": 10}}


@unittest.skipIf(gemini is None, "Dependências da nuvem ausentes")
class TesteAdaptadorGemini(unittest.TestCase):
    def setUp(self):
        chave = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "chave-gemini"})
        chave.start()
        self.addCleanup(chave.stop)

    def test_ferramentas_viram_declaracoes_que_o_gemini_aceita(self):
        declaracoes = gemini._declaracoes(copiloto._ferramentas(True))[0]["functionDeclarations"]
        por_nome = {d["name"]: d for d in declaracoes}
        self.assertNotIn("parameters", por_nome["listar_lojas"])            # objeto sem propriedade é recusado
        filtro = por_nome["buscar_produtos"]["parameters"]["properties"]["filtro"]
        self.assertNotIn("", filtro["enum"])                                # enum vazio é recusado
        self.assertIn("estoque_baixo", filtro["enum"])
        self.assertEqual(por_nome["buscar_produtos"]["parameters"]["required"], ["loja"])
        texto = json.dumps(declaracoes)
        for proibido in ('"input_schema"', '"additionalProperties"', '"required": []'):
            self.assertNotIn(proibido, texto)
        # Todo objeto do esquema tem propriedades: o Gemini não aceita objeto livre.
        def conferir(esquema, onde):
            if esquema.get("type") == "object":
                self.assertTrue(esquema.get("properties"), onde)
            for nome, filho in (esquema.get("properties") or {}).items():
                conferir(filho, f"{onde}.{nome}")
            if isinstance(esquema.get("items"), dict):
                conferir(esquema["items"], onde + "[]")
        for d in declaracoes:
            if "parameters" in d:
                conferir(d["parameters"], d["name"])

    def test_resposta_volta_no_formato_do_laco_e_a_continuacao_devolve_as_partes_como_vieram(self):
        pedidos = []

        def abrir(pedido, timeout=0):
            pedidos.append((pedido.full_url, dict(pedido.header_items()), json.loads(pedido.data)))
            return _Resposta(json.dumps(chamada_gemini("buscar_produtos", {"termo": "skol"})).encode())
        corpo = {"model": "gemini-3.8-flash", "max_tokens": 6000, "system": "Você é o copiloto.",
                 "tools": copiloto._ferramentas(False), "messages": [{"role": "user", "content": [
                     {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": "QUJD"}},
                     {"type": "text", "text": "tem skol?"}]}]}
        r = gemini.chamar(corpo, abrir)
        url, cabecalho, enviado = pedidos[0]
        self.assertTrue(url.endswith("/models/gemini-3.8-flash:generateContent"))
        self.assertEqual(cabecalho.get("X-goog-api-key"), "chave-gemini")
        self.assertNotIn("chave-gemini", url)                                # a chave vai no cabeçalho, nunca no endereço
        self.assertEqual(enviado["systemInstruction"], {"parts": [{"text": "Você é o copiloto."}]})
        self.assertEqual(enviado["contents"][0]["parts"][0], {"inlineData": {"mimeType": "image/jpeg", "data": "QUJD"}})
        self.assertEqual(enviado["generationConfig"]["thinkingConfig"], {"thinkingLevel": "low"})
        self.assertEqual(r["stop_reason"], "tool_use")
        self.assertEqual(r["usage"], {"input_tokens": 900, "output_tokens": 50})       # o pensamento conta na saída
        uso, originais = r["content"]
        self.assertEqual((uso["type"], uso["name"], uso["input"], uso["_gemini_id"]),
                         ("tool_use", "buscar_produtos", {"termo": "skol"}, "fc-1"))
        self.assertEqual(originais["type"], "gemini_partes")
        # A rodada seguinte, como o laço monta: a resposta do modelo e o resultado da ferramenta.
        historico = corpo["messages"] + [
            {"role": "assistant", "content": r["content"]},
            {"role": "user", "content": [{"type": "tool_result", "tool_use_id": uso["id"],
                                          "content": json.dumps({"encontrados": 1, "produtos": [{"id": 7}]})}]}]
        conteudos = gemini._conteudos(historico)
        self.assertEqual([c["role"] for c in conteudos], ["user", "model", "user"])
        self.assertEqual(conteudos[1]["parts"], [{"functionCall": {"id": "fc-1", "name": "buscar_produtos",
                                                                   "args": {"termo": "skol"}},
                                                  "thoughtSignature": "ASSINATURA-A"}])
        self.assertEqual(conteudos[2]["parts"], [{"functionResponse": {
            "id": "fc-1", "name": "buscar_produtos", "response": {"encontrados": 1, "produtos": [{"id": 7}]}}}])
        # Resultado cortado no meio (lista enorme) não é JSON: vai como texto, sem quebrar.
        historico[-1]["content"][0]["content"] = '{"produtos": [{"id": 7'
        self.assertEqual(gemini._conteudos(historico)[2]["parts"][0]["functionResponse"]["response"],
                         {"result": '{"produtos": [{"id": 7'})

    def test_texto_final_ignora_o_raciocinio_e_resposta_vazia_vira_erro_claro(self):
        r = gemini.chamar({"messages": [{"role": "user", "content": "oi"}]},
                          lambda p, timeout=0: _Resposta(json.dumps(texto_gemini("Oi!")).encode()))
        self.assertEqual([b["text"] for b in r["content"] if b["type"] == "text"], ["Oi!"])
        self.assertEqual(r["stop_reason"], "end_turn")
        cortada = gemini.chamar({"messages": [{"role": "user", "content": "oi"}]},
                                lambda p, timeout=0: _Resposta(json.dumps(texto_gemini("Lista…", "MAX_TOKENS")).encode()))
        self.assertEqual(cortada["stop_reason"], "max_tokens")
        vazia = {"candidates": [{"finishReason": "SAFETY", "content": {"parts": []}}]}
        with self.assertRaises(HTTPException) as erro:
            gemini.chamar({"messages": [{"role": "user", "content": "oi"}]},
                          lambda p, timeout=0: _Resposta(json.dumps(vazia).encode()))
        self.assertIn("SAFETY", erro.exception.detail)

    def test_erros_do_google_viram_mensagem_em_portugues_e_o_nivel_de_pensamento_recusado_e_tentado_sem(self):
        def falha(codigo, mensagem="x"):
            def abrir(pedido, timeout=0):
                raise HTTPError(pedido.full_url, codigo, "erro", {}, io.BytesIO(json.dumps({"error": {"message": mensagem}}).encode()))
            return abrir
        for codigo, trecho in ((429, "limite de uso"), (403, "chave do Gemini"), (404, "não conhece o modelo"),
                               (500, "erro (500)")):
            with self.assertRaises(HTTPException) as erro:
                gemini.chamar({"messages": [{"role": "user", "content": "oi"}]}, falha(codigo))
            self.assertIn(trecho, erro.exception.detail)
            self.assertNotIn("chave-gemini", erro.exception.detail)
        tentativas = []

        def abrir(pedido, timeout=0):
            corpo = json.loads(pedido.data)
            tentativas.append("thinkingConfig" in corpo["generationConfig"])
            if tentativas[-1]:
                raise HTTPError(pedido.full_url, 400, "erro", {}, io.BytesIO(b'{"error": {"message": "thinking_level"}}'))
            return _Resposta(json.dumps(texto_gemini("Pronto.")).encode())
        r = gemini.chamar({"messages": [{"role": "user", "content": "oi"}]}, abrir)
        self.assertEqual(tentativas, [True, False])
        self.assertEqual(r["content"][0]["text"], "Pronto.")

    def test_modelo_padrao_e_o_flash_lite_e_a_variavel_troca(self):
        self.assertEqual(gemini.MODELO_PADRAO, "gemini-3.5-flash-lite")
        with mock.patch.dict(os.environ, {"GEMINI_MODELO": ""}):
            self.assertEqual(gemini.modelo(), "gemini-3.5-flash-lite")
        with mock.patch.dict(os.environ, {"GEMINI_MODELO": " gemini-3.8-flash "}):
            self.assertEqual(gemini.modelo(), "gemini-3.8-flash")
        self.assertEqual(ia.custo_nano("gemini-3.5-flash-lite", 1_000_000, 1_000_000), 300_000_000 + 2_500_000_000)

    def test_transcricao_do_audio(self):
        vistos = []

        def abrir(pedido, timeout=0):
            vistos.append(json.loads(pedido.data))
            return _Resposta(json.dumps(texto_gemini("aumente a skol para seis reais")).encode())
        texto, uso = gemini.transcrever([{"type": "audio", "source": {"media_type": "audio/wav", "data": WAV}}], abrir)
        self.assertEqual(texto, "aumente a skol para seis reais")
        self.assertEqual(uso, (gemini.MODELO_PADRAO, 1100, 70))
        self.assertEqual(vistos[0]["contents"][0]["parts"][0], {"inlineData": {"mimeType": "audio/wav", "data": WAV}})


@unittest.skipIf(TestClient is None or gemini is None, "Dependências da nuvem ausentes")
class TesteDuasIas(BaseCopiloto):
    def setUp(self):
        super().setUp()
        chave = mock.patch.dict(os.environ, {"GEMINI_API_KEY": "chave-gemini"})
        chave.start()
        self.addCleanup(chave.stop)
        with nuvem.SessionLocal() as db:
            db.query(conversas.CopilotoConversa).delete()
            db.commit()
        self.ligar_ia()

    def mandar(self, corpo, rota="/v1/painel/copiloto/mensagem", cabecalhos=None):
        return self.http.post(rota, json=corpo, headers=cabecalhos or self.dono)

    def test_tela_recebe_as_ias_ligadas_e_o_padrao(self):
        info = self.http.get("/v1/painel/copiloto", headers=self.dono).json()
        self.assertTrue(info["ativo"])
        self.assertEqual([i["id"] for i in info["ias"]], ["claude", "gemini"])
        self.assertEqual(info["ia_padrao"], "claude")
        self.assertTrue(all(i["audio"] for i in info["ias"]))
        self.assertEqual(info["anexos"]["fotos"], 3)
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            so_claude = self.http.get("/v1/painel/copiloto", headers=self.dono).json()
            self.assertEqual([(i["id"], i["audio"]) for i in so_claude["ias"]], [("claude", False)])
            self.assertEqual(self.mandar({"mensagens": [{"papel": "usuario", "texto": "oi"}], "ia": "gemini"}).status_code, 503)
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
            so_gemini = self.http.get("/v1/painel/copiloto", headers=self.dono).json()
            self.assertTrue(so_gemini["ativo"])                               # uma das duas basta
            self.assertEqual(so_gemini["ia_padrao"], "gemini")
        self.assertEqual(self.mandar({"mensagens": [{"papel": "usuario", "texto": "oi"}], "ia": "gpt"}).status_code, 422)

    def test_central_diz_ao_fornecedor_qual_chave_falta_e_a_loja_nao_ve_esse_recado(self):
        central = TestClient(nuvem.app, base_url="https://testserver")            # a central só aceita HTTPS
        self.addCleanup(central.close)
        entrada = central.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                               headers={"X-Central-Login": "1"})
        self.assertEqual(entrada.status_code, 200, entrada.text)
        self.assertEqual(central.get("/v1/fornecedor/copiloto").json()["recado"], "")         # as duas ligadas
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}):
            info = central.get("/v1/fornecedor/copiloto").json()
            self.assertEqual(info["recado"], "Gemini desligado: falta GEMINI_API_KEY no Render.")
            self.assertTrue(info["ativo"])
            self.assertNotIn("recado", self.http.get("/v1/painel/copiloto", headers=self.dono).json())
            self.assertNotIn("recado", central.get("/v1/fornecedor/lojas/ADEGA-1/copiloto").json())

    def test_central_guarda_a_conversa_exige_csrf_e_audita_quando_apaga(self):
        from backend import central_fornecedor
        central = TestClient(nuvem.app, base_url="https://testserver")
        self.addCleanup(central.close)
        entrada = central.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                               headers={"X-Central-Login": "1"})
        csrf = {"X-Central-CSRF": entrada.json()["csrf"]}
        with mock.patch.object(copiloto, "_chamar", side_effect=[falar("Duas lojas.")]):
            r = central.post("/v1/fornecedor/copiloto/mensagem", headers=csrf, json={
                "mensagens": [{"papel": "usuario", "texto": "quantas lojas eu tenho?"}], "conversa": None})
        self.assertEqual(r.status_code, 200, r.text)
        guardada = r.json()["conversa"]
        self.assertEqual(central.get("/v1/fornecedor/copiloto/conversas").json()["conversas"][0]["id"], guardada["id"])
        # A conversa da central não aparece para o dono de loja nenhuma.
        self.assertEqual(self.http.get("/v1/painel/copiloto/conversas", headers=self.dono).json()["conversas"], [])
        sem_csrf = central.post("/v1/fornecedor/copiloto/conversas/apagar", json={"id": guardada["id"]})
        self.assertEqual(sem_csrf.status_code, 403, sem_csrf.text)
        ok = central.post("/v1/fornecedor/copiloto/conversas/apagar", json={"id": guardada["id"]}, headers=csrf)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(central.get("/v1/fornecedor/copiloto/conversas").json()["conversas"], [])
        with nuvem.SessionLocal() as db:
            motivos = [a.motivo for a in db.query(central_fornecedor.AuditoriaFornecedor).filter_by(acao="copiloto")]
        self.assertIn("conversa apagada: quantas lojas eu tenho?", motivos)

    def test_gemini_consulta_propoe_e_o_custo_fica_no_modelo_dele(self):
        novo = self.skol_preco + 100
        respostas = [chamada_gemini("buscar_produtos", {"termo": "skol"}),
                     chamada_gemini("propor_alterar_produtos",
                                    {"alteracoes": [{"produto_id": self.skol, "preco_cent": novo}]}, "fc-2", "ASSINATURA-B"),
                     texto_gemini("Preparei o preço novo. Toque em Confirmar.")]
        with mock.patch.object(gemini, "_pedir", side_effect=respostas) as pedir, \
                mock.patch.object(copiloto, "_chamar") as claude:
            r = self.mandar({"mensagens": [{"papel": "usuario", "texto": "skol mais um real"}], "ia": "gemini"})
        self.assertEqual(r.status_code, 200, r.text)
        claude.assert_not_called()
        corpo = r.json()
        self.assertEqual((corpo["ia"], corpo["texto"]), ("gemini", "Preparei o preço novo. Toque em Confirmar."))
        self.assertEqual(len(corpo["propostas"]), 1)
        terceira = pedir.call_args_list[2].args[0]["contents"]
        self.assertEqual([c["role"] for c in terceira], ["user", "model", "user", "model", "user"])
        self.assertEqual(terceira[1]["parts"][0]["thoughtSignature"], "ASSINATURA-A")       # voltou como veio
        self.assertEqual(terceira[3]["parts"][0]["thoughtSignature"], "ASSINATURA-B")
        resposta = terceira[2]["parts"][0]["functionResponse"]
        self.assertEqual((resposta["id"], resposta["name"]), ("fc-1", "buscar_produtos"))
        self.assertEqual(resposta["response"]["produtos"][0]["id"], self.skol)             # o produto de verdade
        self.assertNotIn("gemini_partes", json.dumps(corpo))
        ok = self.http.post("/v1/painel/copiloto/confirmar", json={"proposta": corpo["propostas"][0]}, headers=self.dono)
        self.assertEqual(ok.status_code, 200, ok.text)
        from src.sync import retaguarda
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)
        self.assertEqual(self.banco.valor("SELECT preco_cent FROM produtos WHERE id = ?", (self.skol,)), novo)
        with nuvem.SessionLocal() as db:
            uso = db.query(ia.IaUso).filter_by(chave_loja="ADEGA-1").one()
            self.assertEqual((uso.modelo, uso.tokens_entrada, uso.tokens_saida), (gemini.MODELO_PADRAO, 2900, 170))
            self.assertEqual(uso.custo_nano, 2900 * 300 + 170 * 2500)        # preço do Flash-Lite
            self.assertEqual(ia._registro(db, "ADEGA-1").usos_mes, 1)

    def test_audio_com_o_claude_escolhido_o_gemini_transcreve_e_conta_um_uso_so(self):
        pergunta = {"mensagens": [{"papel": "usuario", "texto": "", "arquivos": [{"tipo": "audio/wav", "dados": WAV}]}],
                    "ia": "claude"}
        with mock.patch.object(gemini, "transcrever", return_value=("quanto vendeu hoje", ("gemini-3.8-flash", 300, 12))) \
                as ouvir, mock.patch.object(copiloto, "_chamar", side_effect=[falar("Vendeu R$ 100,00.")]) as claude:
            r = self.mandar(pergunta)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["ia"], r.json()["ouvido"]), ("claude", "quanto vendeu hoje"))
        self.assertEqual(ouvir.call_args.args[0][0]["source"]["media_type"], "audio/wav")
        ultimo = claude.call_args.args[0]["messages"][-1]["content"]
        self.assertEqual(ultimo, [{"type": "text", "text": "[Pedido falado pelo usuário, transcrito do áudio]: "
                                                           "quanto vendeu hoje"}])                # o Claude não recebe áudio
        with nuvem.SessionLocal() as db:
            self.assertEqual(ia._registro(db, "ADEGA-1").usos_mes, 1)                      # a transcrição não gasta a cota
            self.assertEqual({u.acao for u in db.query(ia.IaUso).filter_by(chave_loja="ADEGA-1")},
                             {"copiloto", "copiloto_audio"})
        # Áudio que ninguém entende não vira pergunta; sem o Gemini configurado, o Claude não aceita áudio.
        with mock.patch.object(gemini, "transcrever", return_value=("(áudio inaudível)", ("gemini-3.8-flash", 300, 5))), \
                mock.patch.object(copiloto, "_chamar") as claude:
            self.assertEqual(self.mandar(pergunta).status_code, 422)
            claude.assert_not_called()
        with mock.patch.dict(os.environ, {"GEMINI_API_KEY": ""}), mock.patch.object(copiloto, "_chamar") as claude:
            r = self.mandar(pergunta)
            self.assertEqual(r.status_code, 422)
            self.assertIn("Gemini", r.json()["detail"])
            claude.assert_not_called()

    def test_gemini_recebe_o_audio_direto_e_o_claude_recebe_o_pdf(self):
        with mock.patch.object(gemini, "_pedir", side_effect=[texto_gemini("Entendi o pedido.")]) as pedir:
            r = self.mandar({"mensagens": [{"papel": "usuario", "texto": "", "arquivos": [{"tipo": "audio/mpeg", "dados": WAV}]}],
                             "ia": "gemini"})
        self.assertEqual(r.status_code, 200, r.text)
        partes = pedir.call_args.args[0]["contents"][-1]["parts"]
        self.assertEqual(partes[0], {"inlineData": {"mimeType": "audio/mp3", "data": WAV}})
        self.assertEqual(partes[1], {"text": "Ouça o áudio e atenda ao pedido."})
        with mock.patch.object(copiloto, "_chamar", side_effect=[falar("É a nota da Ambev.")]) as claude:
            r = self.mandar({"mensagens": [{"papel": "usuario", "texto": "cadastre o que está nesta nota",
                                            "arquivos": [{"tipo": "application/pdf", "dados": PDF}]}]})
        self.assertEqual(r.status_code, 200, r.text)
        ultimo = claude.call_args.args[0]["messages"][-1]["content"]
        self.assertEqual([b["type"] for b in ultimo], ["document", "text"])
        self.assertEqual(ultimo[0]["source"]["media_type"], "application/pdf")
        for ruim in ([{"tipo": "application/pdf", "dados": WAV}],                      # não é PDF de verdade
                     [{"tipo": "application/zip", "dados": PDF}],
                     [{"tipo": "application/pdf", "dados": PDF}] * 3,
                     [{"tipo": "audio/wav", "dados": "%%%"}]):
            with mock.patch.object(copiloto, "_chamar") as claude:
                r = self.mandar({"mensagens": [{"papel": "usuario", "texto": "x", "arquivos": ruim}]})
            self.assertEqual(r.status_code, 422, r.text)
            claude.assert_not_called()

    def test_formato_da_resposta_e_pedido_pela_tela(self):
        with mock.patch.object(copiloto, "_chamar", side_effect=[falar("ok"), falar("ok")]) as claude:
            self.mandar({"mensagens": [{"papel": "usuario", "texto": "oi"}], "formato": "markdown"})
            self.mandar({"mensagens": [{"papel": "usuario", "texto": "oi"}]})
        com, sem = (c.args[0]["system"] for c in claude.call_args_list)
        self.assertIn("Formate com Markdown simples", com)
        self.assertNotIn("texto simples: a tela não mostra", com)
        self.assertIn("texto simples: a tela não mostra", sem)                  # tela antiga continua sem asterisco

    def test_conversa_fica_guardada_e_cada_origem_ve_so_as_suas(self):
        novo = self.skol_preco + 10
        with mock.patch.object(copiloto, "_chamar", side_effect=[
                usar("propor_alterar_produtos", {"alteracoes": [{"produto_id": self.skol, "preco_cent": novo}]}),
                falar("Toque em Confirmar."), falar("De nada.")]):
            primeira = self.mandar({"mensagens": [{"papel": "usuario", "texto": "skol mais dez centavos",
                                                   "imagens": [{"tipo": "image/jpeg",
                                                                "dados": base64.b64encode(b"\xff\xd8\xff" + b"0" * 40).decode()}]}],
                                    "conversa": None}).json()
            conversa = primeira["conversa"]
            self.assertEqual(conversa["titulo"], "skol mais dez centavos")
            segunda = self.mandar({"mensagens": [{"papel": "usuario", "texto": "skol mais dez centavos"},
                                                 {"papel": "copiloto", "texto": "Toque em Confirmar."},
                                                 {"papel": "usuario", "texto": "obrigado"}],
                                   "conversa": conversa["id"]}).json()
        self.assertEqual(segunda["conversa"]["id"], conversa["id"])
        lista = self.http.get("/v1/painel/copiloto/conversas", headers=self.dono).json()["conversas"]
        self.assertEqual([(c["id"], c["titulo"]) for c in lista], [(conversa["id"], "skol mais dez centavos")])
        aberta = self.http.get(f"/v1/painel/copiloto/conversas/{conversa['id']}", headers=self.dono).json()
        self.assertEqual([(m["papel"], m["texto"]) for m in aberta["mensagens"]],
                         [("usuario", "skol mais dez centavos"), ("copiloto", "Toque em Confirmar."),
                          ("usuario", "obrigado"), ("copiloto", "De nada.")])
        self.assertEqual(aberta["mensagens"][0]["anexos"], {"fotos": 1})
        self.assertNotIn("imagens", aberta["mensagens"][0])                       # a foto não fica guardada
        self.assertNotIn("/9j/", json.dumps(aberta))
        self.assertEqual(aberta["mensagens"][1]["ia"], "claude")
        proposta = aberta["mensagens"][1]["propostas"][0]
        self.assertNotIn("situacao", proposta)
        # Confirmar pela conversa guardada marca o cartão: reabrir não oferece de novo.
        ok = self.http.post("/v1/painel/copiloto/confirmar", json={"proposta": proposta, "conversa": conversa["id"]},
                            headers=self.dono)
        self.assertEqual(ok.status_code, 200, ok.text)
        aberta = self.http.get(f"/v1/painel/copiloto/conversas/{conversa['id']}", headers=self.dono).json()
        self.assertIn("Confirmado", aberta["mensagens"][1]["propostas"][0]["situacao"])
        # O caixa da mesma loja não vê a conversa do dono, e a tela antiga (sem o campo) não guarda nada.
        caixa = {"Authorization": "Bearer " + self.banco.cfg("api_token")}
        self.assertEqual(self.http.get("/v1/copiloto/conversas", headers=caixa).json()["conversas"], [])
        self.assertEqual(self.http.get(f"/v1/copiloto/conversas/{conversa['id']}", headers=caixa).status_code, 404)
        with mock.patch.object(copiloto, "_chamar", side_effect=[falar("Oi.")]):
            antiga = self.mandar({"mensagens": [{"papel": "usuario", "texto": "oi"}]}, "/v1/copiloto/mensagem", caixa).json()
        self.assertNotIn("conversa", antiga)
        self.assertEqual(self.http.get("/v1/copiloto/conversas", headers=caixa).json()["conversas"], [])
        apagar = self.http.post("/v1/painel/copiloto/conversas/apagar", json={"id": conversa["id"]}, headers=self.dono)
        self.assertEqual(apagar.status_code, 200, apagar.text)
        self.assertEqual(self.http.get("/v1/painel/copiloto/conversas", headers=self.dono).json()["conversas"], [])
        self.assertEqual(self.http.post("/v1/painel/copiloto/conversas/apagar", json={"id": conversa["id"]},
                                        headers=self.dono).status_code, 404)

    def usos(self):
        with nuvem.SessionLocal() as db:
            linhas = [(u.acao, u.modelo, u.tokens_entrada, u.tokens_saida, u.ok) for u in db.query(ia.IaUso).order_by(ia.IaUso.id)]
            return linhas, ia._registro(db, "ADEGA-1").usos_mes

    def test_gemini_sem_cota_o_claude_assume_a_mesma_pergunta_e_avisa(self):
        sem_cota = gemini.ErroDoGemini("O Gemini recusou por limite de uso da chave (cota do Google).", 429)
        with mock.patch.object(gemini, "_pedir", side_effect=sem_cota) as pedir, \
                mock.patch.object(copiloto, "_chamar", side_effect=[falar("Vendeu R$ 500,00.")]) as claude:
            r = self.mandar({"mensagens": [{"papel": "usuario", "texto": "quanto vendeu hoje?"}], "ia": "gemini",
                             "conversa": None})
        self.assertEqual(r.status_code, 200, r.text)
        corpo = r.json()
        self.assertEqual((corpo["ia"], corpo["texto"]), ("claude", "Vendeu R$ 500,00."))
        self.assertEqual(corpo["aviso"], "O Gemini ficou sem cota agora, então quem respondeu foi o Claude.")
        self.assertEqual((pedir.call_count, claude.call_count), (1, 1))
        self.assertEqual(claude.call_args.args[0]["model"], copiloto.MODELO_PADRAO)
        linhas, usos = self.usos()
        self.assertEqual(linhas, [("copiloto", copiloto.MODELO_PADRAO, 1200, 80, True)])
        self.assertEqual(usos, 1)                                                   # uma pergunta, um uso
        aberta = self.http.get(f"/v1/painel/copiloto/conversas/{corpo['conversa']['id']}", headers=self.dono).json()
        self.assertEqual((aberta["mensagens"][1]["ia"], aberta["mensagens"][1]["aviso"]), ("claude", corpo["aviso"]))

    def test_reserva_no_meio_da_pergunta_continua_de_onde_o_gemini_parou(self):
        novo = self.skol_preco + 100
        do_gemini = [chamada_gemini("buscar_produtos", {"termo": "skol"}),
                     gemini.ErroDoGemini("O Gemini recusou por limite de uso da chave (cota do Google).", 429)]
        do_claude = [usar("propor_alterar_produtos", {"alteracoes": [{"produto_id": self.skol, "preco_cent": novo}]}, "t9"),
                     falar("Preparei. Toque em Confirmar.")]
        with mock.patch.object(gemini, "_pedir", side_effect=do_gemini), \
                mock.patch.object(copiloto, "_chamar", side_effect=do_claude) as claude:
            r = self.mandar({"mensagens": [{"papel": "usuario", "texto": "skol mais um real"}], "ia": "gemini"})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["ia"], len(r.json()["propostas"])), ("claude", 1))
        recebido = claude.call_args_list[0].args[0]["messages"]
        # O Claude recebe a consulta que o Gemini já tinha feito, sem nada que só o Gemini entende.
        self.assertEqual([m["role"] for m in recebido[:3]], ["user", "assistant", "user"])
        chamada = recebido[1]["content"]
        self.assertEqual([b["type"] for b in chamada], ["tool_use"])
        self.assertEqual(set(chamada[0]), {"type", "id", "name", "input"})
        self.assertEqual(recebido[2]["content"][0]["tool_use_id"], chamada[0]["id"])
        self.assertIn('"id": %d' % self.skol, recebido[2]["content"][0]["content"])   # o produto de verdade
        self.assertNotIn("gemini_partes", json.dumps(recebido))
        linhas, usos = self.usos()
        self.assertEqual(linhas[0], ("copiloto", gemini.MODELO_PADRAO, 900, 50, False))   # o que o Gemini gastou
        self.assertEqual(linhas[1][:2], ("copiloto", copiloto.MODELO_PADRAO))
        self.assertEqual((len(linhas), usos), (2, 1))

    def test_reserva_nao_vale_para_audio_sem_claude_nem_do_claude_para_o_google(self):
        fora = gemini.ErroDoGemini("Sem resposta do Gemini agora. Tente de novo.")
        pergunta = {"mensagens": [{"papel": "usuario", "texto": "oi"}], "ia": "gemini"}
        falada = {"mensagens": [{"papel": "usuario", "texto": "", "arquivos": [{"tipo": "audio/wav", "dados": WAV}]}],
                  "ia": "gemini"}
        with mock.patch.object(gemini, "_pedir", side_effect=fora), mock.patch.object(copiloto, "_chamar") as claude:
            r = self.mandar(falada)                                # áudio: o Claude não ouve, então o erro aparece
            self.assertEqual((r.status_code, r.json()["detail"]), (502, "Sem resposta do Gemini agora. Tente de novo."))
            with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": ""}):
                self.assertEqual(self.mandar(pergunta).status_code, 502)       # sem a chave do Claude não há reserva
            claude.assert_not_called()
        # O contrário não existe: o que foi para o Claude não vai sozinho para o Google.
        with mock.patch.object(copiloto, "_chamar", side_effect=copiloto.HTTPException(status_code=502, detail="A IA respondeu com erro (529). Tente de novo.")), \
                mock.patch.object(gemini, "_pedir") as pedir:
            r = self.mandar({"mensagens": [{"papel": "usuario", "texto": "oi"}], "ia": "claude"})
        self.assertEqual(r.status_code, 502)
        pedir.assert_not_called()
        # O motivo técnico (chave, modelo) só o fornecedor lê.
        chave_ruim = gemini.ErroDoGemini("A chave do Gemini não foi aceita pelo Google. Confira a GEMINI_API_KEY na nuvem.", 403)
        with mock.patch.object(gemini, "_pedir", side_effect=chave_ruim), \
                mock.patch.object(copiloto, "_chamar", side_effect=[falar("Oi."), falar("Oi.")]):
            do_dono = self.mandar(pergunta).json()["aviso"]
            central = TestClient(nuvem.app, base_url="https://testserver")
            self.addCleanup(central.close)
            entrada = central.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                                   headers={"X-Central-Login": "1"})
            do_fornecedor = central.post("/v1/fornecedor/copiloto/mensagem", json=pergunta,
                                         headers={"X-Central-CSRF": entrada.json()["csrf"]}).json()["aviso"]
        self.assertEqual(do_dono, "O Gemini não respondeu agora, então quem respondeu foi o Claude.")
        self.assertIn("GEMINI_API_KEY", do_fornecedor)

    def test_no_caixa_cada_operador_tem_as_suas_conversas(self):
        caixa = {"Authorization": "Bearer " + self.banco.cfg("api_token")}
        gerente, estoquista = {**caixa, "X-PDV-Operador": "3"}, {**caixa, "X-PDV-Operador": "8"}
        novo = self.skol_preco + 10
        with mock.patch.object(copiloto, "_chamar", side_effect=[
                usar("propor_alterar_produtos", {"alteracoes": [{"produto_id": self.skol, "preco_cent": novo}]}),
                falar("Toque em Confirmar.")]):
            r = self.mandar({"mensagens": [{"papel": "usuario", "texto": "quanto devo aos fornecedores?"}],
                             "conversa": None}, "/v1/copiloto/mensagem", gerente)
        self.assertEqual(r.status_code, 200, r.text)
        conversa, proposta = r.json()["conversa"]["id"], r.json()["propostas"][0]
        do_gerente = self.http.get("/v1/copiloto/conversas", headers=gerente).json()["conversas"]
        self.assertEqual([c["id"] for c in do_gerente], [conversa])
        # Quem entra depois, com outro usuário, não lista, não abre, não apaga e não mexe no cartão do gerente.
        self.assertEqual(self.http.get("/v1/copiloto/conversas", headers=estoquista).json()["conversas"], [])
        self.assertEqual(self.http.get(f"/v1/copiloto/conversas/{conversa}", headers=estoquista).status_code, 404)
        self.assertEqual(self.http.post("/v1/copiloto/conversas/apagar", json={"id": conversa},
                                        headers=estoquista).status_code, 404)
        self.assertFalse(self.http.post("/v1/copiloto/descartar", headers=estoquista, json={
            "conversa": conversa, "assinatura": proposta["assinatura"]}).json()["ok"])
        self.assertEqual(self.http.get("/v1/copiloto/conversas", headers=caixa).json()["conversas"], [])   # sem número
        for invalido in ("abc", "3; DROP", "1234567890", " "):
            lista = self.http.get("/v1/copiloto/conversas", headers={**caixa, "X-PDV-Operador": invalido})
            self.assertEqual(lista.json()["conversas"], [], invalido)
        # O gerente confirma pela conversa dele e o cartão fica marcado.
        ok = self.http.post("/v1/copiloto/confirmar", json={"proposta": proposta, "conversa": conversa}, headers=gerente)
        self.assertEqual(ok.status_code, 200, ok.text)
        aberta = self.http.get(f"/v1/copiloto/conversas/{conversa}", headers=gerente).json()
        self.assertIn("Confirmado", aberta["mensagens"][1]["propostas"][0]["situacao"])
        with nuvem.SessionLocal() as db:
            self.assertEqual([c.origem for c in db.query(conversas.CopilotoConversa).all()], ["caixa:3"])
        # O número do operador não muda quem a IA acha que está falando, nem vale para o dono.
        self.assertEqual(copiloto.gaveta_de("dono")(mock.Mock(headers={"x-pdv-operador": "3"})), "dono")
        self.assertEqual(copiloto.gaveta_de("caixa")(mock.Mock(headers={"x-pdv-operador": "3"})), "caixa:3")

    def test_descartar_marca_o_cartao_e_o_historico_tem_limite(self):
        with mock.patch.object(copiloto, "_chamar", side_effect=[
                usar("propor_ajuste_estoque", {"ajustes": [{"produto_id": self.skol, "tipo": "entrada", "quantidade": 3}]}),
                falar("Confirma?")]):
            r = self.mandar({"mensagens": [{"papel": "usuario", "texto": "chegaram 3 skol"}], "conversa": None}).json()
        ident, assinatura = r["conversa"]["id"], r["propostas"][0]["assinatura"]
        ok = self.http.post("/v1/painel/copiloto/descartar", json={"conversa": ident, "assinatura": assinatura},
                            headers=self.dono)
        self.assertEqual(ok.json(), {"ok": True})
        aberta = self.http.get(f"/v1/painel/copiloto/conversas/{ident}", headers=self.dono).json()
        self.assertEqual(aberta["mensagens"][1]["propostas"][0]["situacao"], "Descartado.")
        with nuvem.SessionLocal() as db:
            for n in range(conversas.MAX_CONVERSAS + 5):
                conversas.gravar(db, "ADEGA-1", "dono", None, {"texto": f"pergunta {n}"}, {"texto": "resposta"})
            db.commit()
            self.assertEqual(len(conversas.listar(db, "ADEGA-1", "dono")), conversas.MAX_CONVERSAS)
            self.assertEqual(db.query(conversas.CopilotoConversa).filter_by(chave_loja="ADEGA-1").count(),
                             conversas.MAX_CONVERSAS)
            longa = conversas.gravar(db, "ADEGA-1", "dono", None, {"texto": "a"}, {"texto": "b"})["id"]
            for _ in range(conversas.MAX_GUARDADAS):
                conversas.gravar(db, "ADEGA-1", "dono", longa, {"texto": "a"}, {"texto": "b"})
            self.assertEqual(len(conversas.abrir(db, "ADEGA-1", "dono", longa)["mensagens"]), conversas.MAX_GUARDADAS)
            # Conversa de outra loja não é continuada: vira uma nova desta loja.
            outra = conversas.gravar(db, "OUTRA-LOJA", "dono", longa, {"texto": "x"}, {"texto": "y"})["id"]
            self.assertNotEqual(outra, longa)


class TesteChatDaWeb(unittest.TestCase):
    """O que dá para conferir sem navegador: a tela nova fala com a nuvem do jeito combinado e continua segura."""
    RAIZ = __import__("pathlib").Path(__file__).resolve().parents[1] / "backend"

    def ler(self, caminho):
        return (self.RAIZ / caminho).read_text(encoding="utf-8")

    def test_widget_pede_formato_escolhe_a_ia_guarda_a_conversa_e_nunca_monta_html(self):
        js = self.ler("copiloto_web/copiloto.js")
        for trecho in ('formato: "markdown"', "ia: estado.ia", "conversa: estado.conversa", 'chamar("/conversas")',
                       'chamar("/conversas/apagar"', 'chamar("/descartar"', 'chamar("/confirmar"', "audio/wav",
                       "application/pdf", "MediaRecorder", "Tentar de novo", "Copiar", "info.recado", "r.aviso"):
            self.assertIn(trecho, js, trecho)
        for proibido in ("innerHTML", "insertAdjacentHTML", "outerHTML", ".style.", "eval(", "document.write"):
            self.assertNotIn(proibido, js, proibido)
        self.assertNotIn("localStorage.setItem(\"copiloto:\" + chave", js)          # a conversa não fica no aparelho
        css = self.ler("copiloto_web/copiloto.css")
        for classe in (".copiloto-tabela", ".copiloto-ia-ativa", ".copiloto-gaveta", ".copiloto-grande", ".copiloto-gravando",
                       ".copiloto-ficha"):
            self.assertIn(classe, css, classe)

    def test_as_tres_paginas_passam_uma_funcao_de_api_e_o_painel_troca_o_cache(self):
        for pasta in ("central_web", "retaguarda_web", "painel_web"):
            js = self.ler(pasta + "/app.js")
            self.assertRegex(js, r"CopilotoWill\.montar\(\{[^}]*api:", pasta)
        self.assertIn("aoConfirmar", self.ler("retaguarda_web/app.js"))
        # O widget fica fora do cache do app do painel: sem o número na URL, o navegador poderia juntar a página
        # nova com o copiloto.js antigo. Ao mudar o jeito de montar (`CopilotoWill.montar`), aumente o número.
        for pasta in ("central_web", "retaguarda_web", "painel_web"):
            html = self.ler(pasta + "/index.html")
            self.assertIn('/copiloto/copiloto.js?v=2"', html, pasta)
            self.assertIn('/copiloto/copiloto.css?v=2"', html, pasta)
        self.assertIn('const VERSAO = "painel-v40";', self.ler("painel_web/sw.js"))


@unittest.skipIf(TestClient is None or gemini is None, "Dependências da nuvem ausentes")
class TesteMicrofone(unittest.TestCase):
    def test_microfone_so_e_liberado_nas_paginas_que_tem_o_copiloto(self):
        with TestClient(nuvem.app) as http:
            for caminho in ("/painel/", "/retaguarda/", "/central/"):
                self.assertIn("microphone=(self)", http.get(caminho).headers["permissions-policy"], caminho)
            for caminho in ("/", "/cardapio/", "/v1/painel/copiloto"):
                self.assertIn("microphone=()", http.get(caminho).headers["permissions-policy"], caminho)
            self.assertIn("camera=(self)", http.get("/retaguarda/").headers["permissions-policy"])
            self.assertIn("camera=()", http.get("/painel/").headers["permissions-policy"])


if __name__ == "__main__":
    unittest.main()
