"""O protocolo do conector do Claude, sem banco nem rede: as duas gerações e as recusas."""
from __future__ import annotations

import json
import unittest

from backend import conector_mcp as mcp


def _eco(argumentos):
    if argumentos["texto"] == "recusa":
        raise mcp.ErroFerramenta("Este contato não está liberado.")
    if argumentos["texto"] == "quebra":
        raise RuntimeError("senha-secreta")
    return {"eco": argumentos["texto"]}


SERVIDOR = mcp.Servidor("teste", "1.0", "Como usar.", (mcp.Ferramenta(
    "eco", "Eco", "Devolve o texto.",
    {"type": "object", "properties": {"texto": {"type": "string", "minLength": 1, "maxLength": 10},
                                      "vezes": {"type": "integer", "minimum": 1, "maximum": 5}},
     "required": ["texto"], "additionalProperties": False}, _eco, so_le=True),))
META = {"io.modelcontextprotocol/protocolVersion": mcp.VERSAO_NOVA, "io.modelcontextprotocol/clientCapabilities": {}}


class TesteProtocolo(unittest.TestCase):
    def pedir(self, metodo, parametros=None, cabecalhos=None, **extra):
        pedido = {"jsonrpc": "2.0", "id": 1, "method": metodo, **({"params": parametros} if parametros is not None else {})}
        pedido.update(extra)
        return mcp.responder(SERVIDOR, json.dumps(pedido).encode(), cabecalhos or {})

    def novo(self, metodo, parametros=None, **cabecalhos):
        c = {"mcp-protocol-version": mcp.VERSAO_NOVA, "mcp-method": metodo}
        if metodo == "tools/call":
            c["mcp-name"] = (parametros or {}).get("name")
        c.update({k.replace("_", "-"): v for k, v in cabecalhos.items()})
        return self.pedir(metodo, {**(parametros or {}), "_meta": META}, c)

    def test_geracao_antiga(self):
        status, r = self.pedir("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}})
        self.assertEqual((status, r["result"]["protocolVersion"]), (200, "2025-06-18"))
        self.assertEqual(self.pedir("initialize", {"protocolVersion": "2020-01-01"})[1]["result"]["protocolVersion"],
                         "2025-11-25")
        self.assertEqual(mcp.responder(SERVIDOR, b'{"jsonrpc":"2.0","method":"notifications/initialized"}', {}), (202, None))
        _, r = self.pedir("tools/list", cabecalhos={"mcp-protocol-version": "2025-11-25"})
        self.assertEqual([t["name"] for t in r["result"]["tools"]], ["eco"])
        self.assertTrue(r["result"]["tools"][0]["annotations"]["readOnlyHint"])
        self.assertNotIn("resultType", r["result"])
        self.assertEqual(self.pedir("ping")[1]["result"], {})
        status, r = self.pedir("resources/list")
        self.assertEqual((status, r["error"]["code"]), (200, mcp.SEM_METODO))

    def test_geracao_nova_exige_cabecalhos_iguais_ao_corpo(self):
        status, r = self.novo("server/discover")
        self.assertEqual(status, 200)
        self.assertIn(mcp.VERSAO_NOVA, r["result"]["supportedVersions"])
        self.assertEqual((r["result"]["resultType"], r["result"]["cacheScope"]), ("complete", "private"))
        status, r = self.novo("tools/call", {"name": "eco", "arguments": {"texto": "oi"}})
        self.assertEqual((status, r["result"]["structuredContent"]), (200, {"eco": "oi"}))
        self.assertEqual(self.novo("tools/call", {"name": "eco", "arguments": {"texto": "oi"}},
                                   mcp_name="=?base64?ZWNv?=")[0], 200)
        for errado in ({"mcp_method": "tools/list"}, {"mcp_name": "outra"}, {"mcp_name": "=?base64?%%?="}):
            status, r = self.novo("tools/call", {"name": "eco", "arguments": {"texto": "oi"}}, **errado)
            self.assertEqual((status, r["error"]["code"]), (400, mcp.CABECALHO_DIFERENTE), errado)
        status, r = self.novo("tools/list", mcp_protocol_version="2025-11-25")
        self.assertEqual((status, r["error"]["code"]), (400, mcp.CABECALHO_DIFERENTE))
        status, r = self.pedir("tools/list", {}, {"mcp-protocol-version": mcp.VERSAO_NOVA, "mcp-method": "tools/list"})
        self.assertEqual((status, r["error"]["code"]), (400, mcp.PARAMETROS))
        self.assertEqual(self.novo("ping")[0], 404)

    def test_versao_desconhecida_diz_quais_atende(self):
        status, r = self.pedir("tools/list", cabecalhos={"mcp-protocol-version": "2031-01-01"})
        self.assertEqual((status, r["error"]["code"]), (400, mcp.VERSAO_DESCONHECIDA))
        self.assertEqual(r["error"]["data"]["supported"], list(mcp.VERSOES))

    def test_argumento_fora_do_esquema_nao_chega_na_ferramenta(self):
        for argumentos in (None, {}, {"texto": 3}, {"texto": "grande demais"}, {"texto": " "}, {"texto": "a", "x": 1},
                           {"texto": "a", "vezes": 9}, {"texto": "a", "vezes": True}, [1]):
            _, r = self.pedir("tools/call", {"name": "eco", "arguments": argumentos})
            self.assertTrue(r["result"]["isError"], argumentos)
        self.assertEqual(self.pedir("tools/call", {"name": "outra"})[1]["error"]["code"], mcp.PARAMETROS)

    def test_recusa_mostra_o_motivo_e_falha_nao_mostra_o_detalhe(self):
        _, r = self.pedir("tools/call", {"name": "eco", "arguments": {"texto": "recusa"}})
        self.assertEqual(r["result"]["content"][0]["text"], "Este contato não está liberado.")
        with self.assertLogs("pdv.nuvem.conector", "ERROR") as registro:
            _, r = self.pedir("tools/call", {"name": "eco", "arguments": {"texto": "quebra"}})
        self.assertTrue(r["result"]["isError"])
        self.assertNotIn("senha-secreta", json.dumps(r) + "".join(registro.output))

    def test_corpo_que_nao_serve(self):
        for corpo in (b"", b"{", b"[]", b'[{"jsonrpc":"2.0","id":1,"method":"ping"}]', b'{"id":1,"method":"ping"}',
                      b'{"jsonrpc":"2.0","id":true,"method":"ping"}', b'{"jsonrpc":"2.0","id":1,"method":"ping","params":[]}',
                      b"\xff", b"[" * 60000):
            self.assertEqual(mcp.responder(SERVIDOR, corpo, {})[0], 400, corpo[:40])


if __name__ == "__main__":
    unittest.main()
