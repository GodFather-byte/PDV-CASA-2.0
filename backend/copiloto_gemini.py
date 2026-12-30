"""Gemini como a segunda IA do copiloto.

O laço da conversa (`copiloto.conversar`) fala o formato da Anthropic: mensagens com blocos `text`, `image`, `document`,
`tool_use` e `tool_result`. Este módulo converte isso para a API do Gemini e devolve a resposta no mesmo formato, para
o laço não precisar saber qual IA respondeu.

- A chave fica só na nuvem (GEMINI_API_KEY); o caixa nunca a vê. O modelo é GEMINI_MODELO (padrão: o Flash-Lite).
- Assinaturas de pensamento: os modelos 3 e 4 recusam a continuação se a resposta com chamada de função não voltar
  como veio. Por isso a resposta traz um bloco `gemini_partes` com as partes originais, que `_conteudos` devolve sem
  tocar. O laço ignora esse bloco (não é texto nem ferramenta) e só o carrega no histórico da pergunta.
- Só o Gemini entende áudio: `transcrever` serve para o Claude responder a um pedido falado.
"""
from __future__ import annotations

import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from fastapi import HTTPException

URL_API = "https://generativelanguage.googleapis.com/v1beta/models/{modelo}:generateContent"
# Escolha do dono (30/12/2026): o Flash-Lite, que lê áudio, foto e PDF, chama ferramenta e custa uma fração do Flash.
# Para mais qualidade, GEMINI_MODELO=gemini-3.8-flash na nuvem.
MODELO_PADRAO = "gemini-3.5-flash-lite"
PENSAMENTO_PADRAO = "low"               # pergunta de loja não precisa de raciocínio longo; "" deixa o padrão do modelo
MAX_SAIDA = 16000                       # o pensamento conta na saída: sobra para a resposta não acabar no meio
BLOCOS_DE_ARQUIVO = ("image", "document", "audio")


class ErroDoGemini(HTTPException):
    """O Gemini não respondeu. `codigo` é o do Google (429 = cota; 0 = sem conexão ou resposta vazia): o copiloto usa
    para decidir se o Claude assume a pergunta."""

    def __init__(self, detalhe: str, codigo: int = 0):
        super().__init__(status_code=502, detail=detalhe)
        self.codigo = codigo


def configurado() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY"))


def modelo() -> str:
    return (os.environ.get("GEMINI_MODELO") or MODELO_PADRAO).strip()


# ------------------------------------------------------------------ do formato da Anthropic para o do Gemini
def _esquema(esquema):
    """O JSON Schema das ferramentas no subconjunto que o Gemini aceita: sem enum vazio e sem lista `required` vazia."""
    if not isinstance(esquema, dict):
        return esquema
    saida = {}
    for chave, valor in esquema.items():
        if chave == "properties" and isinstance(valor, dict):
            saida[chave] = {nome: _esquema(p) for nome, p in valor.items()}
        elif chave == "items":
            saida[chave] = _esquema(valor)
        elif chave == "enum" and isinstance(valor, list):
            opcoes = [o for o in valor if o != ""]
            if opcoes:
                saida[chave] = opcoes
        elif chave == "required":
            if valor:
                saida[chave] = list(valor)
        elif chave in ("type", "description"):
            saida[chave] = valor
    return saida


def _declaracoes(ferramentas: list) -> list[dict]:
    declaracoes = []
    for f in ferramentas or []:
        d = {"name": f["name"], "description": f.get("description") or ""}
        esquema = f.get("input_schema") or {}
        if esquema.get("properties"):                # ferramenta sem parâmetro: o Gemini recusa objeto sem propriedade
            d["parameters"] = _esquema(esquema)
        declaracoes.append(d)
    return [{"functionDeclarations": declaracoes}] if declaracoes else []


def _resposta_de_funcao(bloco: dict, chamadas: dict) -> dict:
    nome, ident = chamadas.get(bloco.get("tool_use_id"), ("ferramenta", None))
    bruto = bloco.get("content")
    try:
        dados = json.loads(bruto) if isinstance(bruto, str) else bruto
    except ValueError:
        dados = bruto                                 # resultado grande cortado no meio: vai como texto
    resposta = dados if isinstance(dados, dict) else {"result": dados}
    funcao = {"name": nome, "response": resposta}
    if ident:
        funcao["id"] = ident
    return {"functionResponse": funcao}


def _conteudos(historico: list) -> list[dict]:
    chamadas: dict = {}                               # id do bloco tool_use -> (nome da função, id que o Gemini deu)
    saida = []
    for mensagem in historico:
        blocos = mensagem.get("content")
        if isinstance(blocos, str):
            blocos = [{"type": "text", "text": blocos}]
        blocos = [b for b in blocos or [] if isinstance(b, dict)]
        for b in blocos:
            if b.get("type") == "tool_use":
                chamadas[b.get("id")] = (str(b.get("name") or ""), b.get("_gemini_id"))
        originais = next((b.get("partes") for b in blocos if b.get("type") == "gemini_partes"), None)
        if mensagem.get("role") == "assistant" and originais:
            saida.append({"role": "model", "parts": originais})
            continue
        partes = []
        for b in blocos:
            tipo = b.get("type")
            if tipo == "text" and b.get("text"):
                partes.append({"text": b["text"]})
            elif tipo in BLOCOS_DE_ARQUIVO:
                fonte = b.get("source") or {}
                partes.append({"inlineData": {"mimeType": fonte.get("media_type"), "data": fonte.get("data")}})
            elif tipo == "tool_use":
                funcao = {"name": b.get("name"), "args": b.get("input") or {}}
                if b.get("_gemini_id"):
                    funcao["id"] = b["_gemini_id"]
                partes.append({"functionCall": funcao})
            elif tipo == "tool_result":
                partes.append(_resposta_de_funcao(b, chamadas))
        if partes:
            saida.append({"role": "model" if mensagem.get("role") == "assistant" else "user", "parts": partes})
    return saida


def sem_marcas(historico: list) -> list:
    """A conversa sem o que só o Gemini entende (as partes originais e o id que ele deu a cada chamada), para o Claude
    continuar a mesma pergunta de onde ela parou."""
    limpo = []
    for mensagem in historico:
        blocos = mensagem.get("content")
        if isinstance(blocos, list):
            blocos = [{k: v for k, v in b.items() if k != "_gemini_id"} for b in blocos
                      if isinstance(b, dict) and b.get("type") != "gemini_partes"]
        limpo.append({**mensagem, "content": blocos})
    return limpo


# ------------------------------------------------------------------ chamada
def _mensagem_de_erro(codigo: int, corpo: bytes) -> str:
    try:
        detalhe = str(((json.loads(corpo.decode("utf-8")) or {}).get("error") or {}).get("message") or "")
    except (ValueError, AttributeError, UnicodeDecodeError):
        detalhe = ""
    detalhe = " ".join(detalhe.split())[:220]
    if codigo == 429:
        return ("O Gemini recusou por limite de uso da chave (cota do Google). Tente daqui a pouco ou escolha a outra "
                "IA.")
    if codigo in (401, 403):
        return "A chave do Gemini não foi aceita pelo Google. Confira a GEMINI_API_KEY na nuvem."
    if codigo == 404:
        return f"O Google não conhece o modelo {modelo()}. Confira a GEMINI_MODELO na nuvem."
    return f"O Gemini respondeu com erro ({codigo})." + (f" {detalhe}" if detalhe else " Tente de novo.")


def _pedir(corpo: dict, nome_modelo: str, abrir=urlopen) -> dict:
    def enviar(dados: dict) -> dict:
        pedido = Request(URL_API.format(modelo=nome_modelo), data=json.dumps(dados).encode("utf-8"), method="POST",
                         headers={"x-goog-api-key": os.environ.get("GEMINI_API_KEY", ""),
                                  "content-type": "application/json"})
        with abrir(pedido, timeout=90) as resposta:
            return json.loads(resposta.read().decode("utf-8"))
    try:
        try:
            return enviar(corpo)
        except HTTPError as erro:
            config = corpo.get("generationConfig") or {}
            if erro.code != 400 or "thinkingConfig" not in config:
                raise
            # Modelo que não aceita o nível de pensamento pedido: tenta de novo com o padrão dele.
            sem = {**corpo, "generationConfig": {k: v for k, v in config.items() if k != "thinkingConfig"}}
            return enviar(sem)
    except HTTPError as erro:
        try:
            texto = erro.read()
        except (OSError, AttributeError):
            texto = b""
        raise ErroDoGemini(_mensagem_de_erro(erro.code, texto), erro.code) from None
    except (URLError, OSError, ValueError):
        raise ErroDoGemini("Sem resposta do Gemini agora. Tente de novo.") from None


def _uso(dados: dict) -> tuple[int, int]:
    uso = dados.get("usageMetadata") or {}
    entrada = int(uso.get("promptTokenCount") or 0)
    saida = int(uso.get("candidatesTokenCount") or 0) + int(uso.get("thoughtsTokenCount") or 0)
    return entrada, saida


def chamar(corpo: dict, abrir=urlopen) -> dict:
    """Mesmo contrato de `copiloto._chamar`: recebe o pedido no formato da Anthropic (model, max_tokens, system,
    tools, messages) e devolve {stop_reason, usage, content} com blocos `text` e `tool_use`."""
    geracao: dict = {"maxOutputTokens": min(MAX_SAIDA, int(corpo.get("max_tokens") or 4096) * 2)}
    nivel = os.environ.get("GEMINI_PENSAMENTO", PENSAMENTO_PADRAO).strip()
    if nivel:
        geracao["thinkingConfig"] = {"thinkingLevel": nivel}
    pedido = {"contents": _conteudos(corpo.get("messages") or []), "generationConfig": geracao}
    if corpo.get("system"):
        pedido["systemInstruction"] = {"parts": [{"text": corpo["system"]}]}
    ferramentas = _declaracoes(corpo.get("tools") or [])
    if ferramentas:
        pedido["tools"] = ferramentas
    dados = _pedir(pedido, str(corpo.get("model") or modelo()), abrir)
    candidato = next((c for c in dados.get("candidates") or [] if isinstance(c, dict)), {})
    partes = [p for p in (candidato.get("content") or {}).get("parts") or [] if isinstance(p, dict)]
    blocos = []
    for parte in partes:
        if parte.get("thought"):                      # resumo do raciocínio: não é resposta
            continue
        funcao = parte.get("functionCall")
        if isinstance(funcao, dict):
            blocos.append({"type": "tool_use", "id": "g" + uuid4().hex[:16], "name": str(funcao.get("name") or ""),
                           "input": funcao.get("args") if isinstance(funcao.get("args"), dict) else {},
                           "_gemini_id": funcao.get("id")})
        elif parte.get("text"):
            blocos.append({"type": "text", "text": str(parte["text"])})
    motivo = str(candidato.get("finishReason") or "")
    if not blocos:
        bloqueio = str((dados.get("promptFeedback") or {}).get("blockReason") or motivo or "sem conteúdo")
        raise ErroDoGemini(f"O Gemini não devolveu resposta ({bloqueio}). Tente de novo, escreva o pedido de outro "
                           "jeito ou escolha a outra IA.")
    tem_chamada = any(b["type"] == "tool_use" for b in blocos)
    blocos.append({"type": "gemini_partes", "partes": partes})
    entrada, saida = _uso(dados)
    return {"stop_reason": "tool_use" if tem_chamada else "max_tokens" if motivo == "MAX_TOKENS" else "end_turn",
            "usage": {"input_tokens": entrada, "output_tokens": saida}, "content": blocos}


def transcrever(audios: list[dict], abrir=urlopen) -> tuple[str, tuple]:
    """Áudio(s) -> o que a pessoa falou, em texto. Devolve (texto, (modelo, tokens de entrada, tokens de saída))."""
    nome_modelo = modelo()
    partes = [{"inlineData": {"mimeType": (a.get("source") or {}).get("media_type"),
                              "data": (a.get("source") or {}).get("data")}} for a in audios]
    partes.append({"text": "Transcreva em português exatamente o que a pessoa fala neste áudio. Devolva só a "
                           "transcrição, sem comentário. Se não der para entender nada, devolva: (áudio inaudível)."})
    geracao: dict = {"maxOutputTokens": 4000}
    if os.environ.get("GEMINI_PENSAMENTO", PENSAMENTO_PADRAO).strip():
        geracao["thinkingConfig"] = {"thinkingLevel": "low"}        # transcrever não pede raciocínio
    dados = _pedir({"contents": [{"role": "user", "parts": partes}], "generationConfig": geracao}, nome_modelo, abrir)
    candidato = next((c for c in dados.get("candidates") or [] if isinstance(c, dict)), {})
    texto = " ".join(str(p.get("text") or "") for p in (candidato.get("content") or {}).get("parts") or []
                     if isinstance(p, dict) and not p.get("thought")).strip()
    entrada, saida = _uso(dados)
    return texto[:4000], (nome_modelo, entrada, saida)
