"""Recado do fornecedor para todas as lojas ("manutenção hoje às 23h").

O caixa conta no envio do painel qual recado já tem; quando muda, a nuvem devolve o que vale agora (ou vazio quando foi
encerrado). O caixa guarda em
`recado_nuvem` e mostra uma faixa na visão geral até a validade passar. Resposta sem a chave "recado" (nuvem antiga)
não mexe no que está guardado.
"""
from __future__ import annotations

import json
from datetime import datetime

CHAVE = "recado_nuvem"
LIMITE = 300


def para_envio(banco) -> dict:
    """Conta à nuvem qual recado o caixa já tem (0 = nenhum): ela só manda de novo quando mudar."""
    bruto = banco.cfg(CHAVE, "") or ""
    try:
        return {"recado_id": int(json.loads(bruto).get("id") or 0) if bruto else 0}
    except (ValueError, AttributeError, TypeError):
        return {"recado_id": 0}


def anotar_resposta(banco, dados: dict) -> bool:
    """Guarda o recado que veio da nuvem. Devolve True quando mudou."""
    if not isinstance(dados, dict) or "recado" not in dados:
        return False
    bloco = dados.get("recado")
    novo = ""
    if isinstance(bloco, dict) and isinstance(bloco.get("texto"), str) and bloco["texto"].strip():
        novo = json.dumps({"id": int(bloco.get("id") or 0) if str(bloco.get("id") or "0").isdigit() else 0,
                           "texto": " ".join(bloco["texto"].split())[:LIMITE],
                           "nivel": "alerta" if bloco.get("nivel") == "alerta" else "info",
                           "ate": str(bloco.get("ate") or "")[:19]}, ensure_ascii=False)
    if novo == (banco.cfg(CHAVE, "") or ""):
        return False
    banco.cfg_set(CHAVE, novo)
    if novo:
        banco.log("recado_fornecedor", json.loads(novo)["texto"][:200])
    return True


def vigente(banco, agora: datetime | None = None) -> dict | None:
    """O recado para mostrar agora, ou None (sem recado, vencido ou guardado com defeito)."""
    bruto = banco.cfg(CHAVE, "") or ""
    if not bruto:
        return None
    try:
        recado = json.loads(bruto)
    except ValueError:
        return None
    if not isinstance(recado, dict) or not recado.get("texto"):
        return None
    momento = (agora or datetime.now()).strftime("%Y-%m-%d %H:%M:%S")
    if recado.get("ate") and recado["ate"] <= momento:
        return None
    return recado
