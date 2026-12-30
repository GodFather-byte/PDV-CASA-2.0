"""O protocolo do conector do Claude (MCP por HTTP), sem banco e sem rede.

Só traduz: recebe o corpo e os cabeçalhos de um POST já autenticado e devolve (status HTTP, resposta). Quem confere o
acesso é `whatsapp_conector.py`; o que cada ferramenta faz também está lá.

Fala as duas gerações do protocolo:
- até 2025-11-25: `initialize` e depois as chamadas, sem sessão guardada aqui;
- 2026-07-28: sem `initialize`; a versão vem em cada pedido, no `_meta` e nos cabeçalhos, e os dois têm de bater.
"""
from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass

log = logging.getLogger("pdv.nuvem.conector")

VERSAO_NOVA = "2026-07-28"
VERSOES_ANTIGAS = ("2025-11-25", "2025-06-18", "2025-03-26")
VERSOES = (VERSAO_NOVA, *VERSOES_ANTIGAS)
_META_VERSAO = "io.modelcontextprotocol/protocolVersion"
_META_CAPACIDADES = "io.modelcontextprotocol/clientCapabilities"
_META_SERVIDOR = "io.modelcontextprotocol/serverInfo"
VALIDADE_LISTA_MS = 300_000

ERRO_JSON = -32700
PEDIDO_INVALIDO = -32600
SEM_METODO = -32601
PARAMETROS = -32602
CABECALHO_DIFERENTE = -32020
VERSAO_DESCONHECIDA = -32022


class ErroFerramenta(Exception):
    """A ferramenta não pôde fazer o pedido. O texto é seguro para mostrar a quem pediu."""


@dataclass(frozen=True)
class Ferramenta:
    nome: str
    titulo: str
    descricao: str
    parametros: dict
    executar: Callable[[dict], dict]
    so_le: bool = False

    def publica(self) -> dict:
        return {
            "name": self.nome, "title": self.titulo, "description": self.descricao,
            "inputSchema": self.parametros,
            "annotations": {"title": self.titulo, "readOnlyHint": self.so_le, "destructiveHint": not self.so_le,
                            "idempotentHint": self.so_le, "openWorldHint": True},
        }


@dataclass(frozen=True)
class Servidor:
    nome: str
    versao: str
    instrucoes: str
    ferramentas: tuple[Ferramenta, ...]

    def identidade(self) -> dict:
        return {"name": self.nome, "version": self.versao}


def _erro(id_, codigo: int, mensagem: str, dados: dict | None = None) -> dict:
    erro = {"code": codigo, "message": mensagem}
    if dados is not None:
        erro["data"] = dados
    return {"jsonrpc": "2.0", "id": id_, "error": erro}


def _cabecalho(valor: str | None) -> str | None:
    """Nome fora do ASCII vem em base64, no formato =?base64?...?= do protocolo."""
    if valor is None or not (valor.startswith("=?base64?") and valor.endswith("?=")):
        return valor
    try:
        return base64.b64decode(valor[len("=?base64?"):-2], validate=True).decode("utf-8")
    except ValueError:
        return None


def _tipo_confere(valor, tipo: str) -> bool:
    if tipo == "integer":
        return isinstance(valor, int) and not isinstance(valor, bool)
    if tipo == "boolean":
        return isinstance(valor, bool)
    return isinstance(valor, str)


def conferir_argumentos(parametros: dict, argumentos) -> dict:
    """Confere os argumentos com o esquema da ferramenta (só o que as daqui usam: tipo, tamanho, limites e obrigatório)."""
    if argumentos is None:
        argumentos = {}
    if not isinstance(argumentos, dict):
        raise ErroFerramenta("Os argumentos devem ser um objeto.")
    campos = parametros.get("properties") or {}
    sobrando = sorted(set(argumentos) - set(campos))
    if sobrando:
        raise ErroFerramenta("Argumento desconhecido: " + ", ".join(str(s)[:40] for s in sobrando[:5]) + ".")
    for nome in parametros.get("required") or []:
        if argumentos.get(nome) is None:
            raise ErroFerramenta(f"Falta o argumento {nome}.")
    saida = {}
    for nome, valor in argumentos.items():
        if valor is None:
            continue
        regra = campos[nome]
        if not _tipo_confere(valor, regra.get("type", "string")):
            raise ErroFerramenta(f"O argumento {nome} é do tipo errado.")
        if isinstance(valor, str):
            if len(valor) > regra.get("maxLength", 200) or len(valor.strip()) < regra.get("minLength", 0):
                raise ErroFerramenta(f"O argumento {nome} tem tamanho inválido.")
        elif not isinstance(valor, bool):
            if not regra.get("minimum", 0) <= valor <= regra.get("maximum", 2**31 - 1):
                raise ErroFerramenta(f"O argumento {nome} está fora do limite.")
        saida[nome] = valor
    return saida


def _chamar(servidor: Servidor, parametros: dict) -> dict | None:
    """O resultado de tools/call, ou None se a ferramenta não existe. Recusa e falha voltam como resultado com isError,
    para quem chamou ler o motivo."""
    ferramenta = next((f for f in servidor.ferramentas if f.nome == parametros.get("name")), None)
    if ferramenta is None:
        return None
    try:
        saida = ferramenta.executar(conferir_argumentos(ferramenta.parametros, parametros.get("arguments")))
    except ErroFerramenta as erro:
        return {"content": [{"type": "text", "text": str(erro)}], "isError": True}
    except Exception as erro:                              # noqa: BLE001 - o detalhe fica no log, nunca na resposta
        log.error("Ferramenta %s do conector falhou (%s).", ferramenta.nome, type(erro).__name__)
        return {"content": [{"type": "text", "text": "Não consegui concluir. Confira na central antes de repetir."}],
                "isError": True}
    return {"content": [{"type": "text", "text": json.dumps(saida, ensure_ascii=False)}], "structuredContent": saida,
            "isError": False}


def _conferir_novo(pedido: dict, parametros: dict, cabecalhos) -> tuple[int, dict] | None:
    """Regras da versão 2026-07-28: os cabeçalhos repetem o corpo. None se está tudo certo."""
    id_, metodo, meta = pedido.get("id"), pedido["method"], parametros.get("_meta")
    versao = cabecalhos.get("mcp-protocol-version")
    do_corpo = meta.get(_META_VERSAO) if isinstance(meta, dict) else None
    if do_corpo is not None and versao != do_corpo:
        return 400, _erro(id_, CABECALHO_DIFERENTE, "O cabeçalho MCP-Protocol-Version não bate com o corpo.")
    if do_corpo is None or not isinstance(meta.get(_META_CAPACIDADES), dict):
        return 400, _erro(id_, PARAMETROS, "Falta a versão ou as capacidades do cliente em _meta.")
    if cabecalhos.get("mcp-method") != metodo:
        return 400, _erro(id_, CABECALHO_DIFERENTE, "O cabeçalho Mcp-Method não bate com o corpo.")
    if metodo == "tools/call" and _cabecalho(cabecalhos.get("mcp-name")) != parametros.get("name"):
        return 400, _erro(id_, CABECALHO_DIFERENTE, "O cabeçalho Mcp-Name não bate com o corpo.")
    return None


def responder(servidor: Servidor, corpo: bytes, cabecalhos) -> tuple[int, dict | None]:
    """(status, corpo JSON) de um POST. `cabecalhos` tem .get com os nomes em minúsculas."""
    try:
        pedido = json.loads(corpo)
    except (ValueError, UnicodeError, RecursionError):
        return 400, _erro(None, ERRO_JSON, "O corpo não é JSON.")
    if not isinstance(pedido, dict) or pedido.get("jsonrpc") != "2.0" or not isinstance(pedido.get("method"), str):
        return 400, _erro(None, PEDIDO_INVALIDO, "Mande um pedido JSON-RPC 2.0 por vez.")
    id_, metodo = pedido.get("id"), pedido["method"]
    parametros = pedido.get("params")
    if "id" not in pedido:                                 # notificação (initialized, cancelled): só recebida
        return 202, None
    if isinstance(id_, bool) or not isinstance(id_, (str, int)):
        return 400, _erro(None, PEDIDO_INVALIDO, "O id do pedido é inválido.")
    if parametros is None:
        parametros = {}
    if not isinstance(parametros, dict):
        return 400, _erro(id_, PARAMETROS, "Os parâmetros devem ser um objeto.")
    meta = parametros.get("_meta")
    versao = cabecalhos.get("mcp-protocol-version")
    do_corpo = meta.get(_META_VERSAO) if isinstance(meta, dict) else None
    for pedida in (versao, do_corpo):
        if pedida is not None and pedida not in VERSOES and metodo != "initialize":
            return 400, _erro(id_, VERSAO_DESCONHECIDA, "Versão do protocolo não atendida.",
                              {"supported": list(VERSOES), "requested": str(pedida)[:40]})
    novo = metodo != "initialize" and VERSAO_NOVA in (versao, do_corpo)
    if novo:
        recusa = _conferir_novo(pedido, parametros, cabecalhos)
        if recusa is not None:
            return recusa

    if metodo == "initialize" and not novo:
        pedida = parametros.get("protocolVersion")
        resultado = {"protocolVersion": pedida if pedida in VERSOES_ANTIGAS else VERSOES_ANTIGAS[0],
                     "capabilities": {"tools": {}}, "serverInfo": servidor.identidade(),
                     "instructions": servidor.instrucoes}
    elif metodo == "ping" and not novo:
        resultado = {}
    elif metodo == "server/discover" and novo:
        resultado = {"supportedVersions": list(VERSOES), "capabilities": {"tools": {}},
                     "instructions": servidor.instrucoes, "ttlMs": VALIDADE_LISTA_MS, "cacheScope": "private"}
    elif metodo == "tools/list":
        resultado = {"tools": [f.publica() for f in servidor.ferramentas]}
        if novo:
            resultado.update(ttlMs=VALIDADE_LISTA_MS, cacheScope="private")
    elif metodo == "tools/call":
        resultado = _chamar(servidor, parametros)
        if resultado is None:
            return 400 if novo else 200, _erro(id_, PARAMETROS, "Ferramenta desconhecida.")
    else:
        return 404 if novo else 200, _erro(id_, SEM_METODO, "Método não atendido.")
    if novo:
        resultado.update(resultType="complete", _meta={_META_SERVIDOR: servidor.identidade()})
    return 200, {"jsonrpc": "2.0", "id": id_, "result": resultado}
