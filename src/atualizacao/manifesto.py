"""Manifesto assinado de uma atualização do programa.

A chave pública vai no PDV. A semente privada fica só no GitHub Secret `PDV_ATUALIZACAO_CHAVE`
(ou na máquina de quem publica). Não é a chave da licença.
"""
from __future__ import annotations

import json

from src.core import ed25519

# Troque este valor só junto com a semente privada, e só antes do último instalador manual.
CHAVE_PUBLICA_HEX = "2dbf1db570be8be3ecdb591f3025db2c7742269a817f79b1e99ab4e973f9409e"
EDICOES = ("willpdv", "willadega", "willrestaurante", "willvariedades", "willhotel", "bar")
CANAIS = ("estavel",)
CAMPOS = ("canal", "edicao", "minima", "notas", "obrigatoria", "sha256", "tamanho", "url", "versao")


def nucleo(pacote: dict) -> dict:
    return {chave: pacote[chave] for chave in CAMPOS}


def mensagem(pacote: dict) -> bytes:
    return json.dumps(nucleo(pacote), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def assinar(semente: bytes, pacote: dict) -> str:
    return ed25519.assinar(semente, mensagem(pacote)).hex()


def conferir(pacote: dict, publica_hex: str = CHAVE_PUBLICA_HEX) -> bool:
    try:
        assinatura = bytes.fromhex(str(pacote.get("assinatura") or ""))
        publica = bytes.fromhex(publica_hex)
        nucleo(pacote)
    except (ValueError, KeyError):
        return False
    return ed25519.verificar(publica, mensagem(pacote), assinatura)


# Pacote rápido (a pasta do programa em .zip): assinatura própria, separada da do instalador. Caixa antigo ignora estes
# campos e continua usando o instalador; o novo prepara a pasta com o caixa vendendo e troca em segundos.
CAMPOS_ZIP = ("edicao", "versao", "zip_sha256", "zip_tamanho", "zip_url")


def mensagem_zip(pacote: dict) -> bytes:
    return json.dumps({chave: pacote[chave] for chave in CAMPOS_ZIP}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False).encode("utf-8")


def assinar_zip(semente: bytes, pacote: dict) -> str:
    return ed25519.assinar(semente, mensagem_zip(pacote)).hex()


def conferir_zip(pacote: dict, publica_hex: str = CHAVE_PUBLICA_HEX) -> bool:
    """O pacote traz o zip assinado? Sem os campos ou com assinatura errada: False (usa o instalador)."""
    try:
        assinatura = bytes.fromhex(str(pacote.get("assinatura_zip") or ""))
        publica = bytes.fromhex(publica_hex)
        if not assinatura or not str(pacote.get("zip_url") or "").startswith(("https://", "http://")):
            return False
        int(pacote["zip_tamanho"])
        mensagem = mensagem_zip(pacote)
    except (ValueError, KeyError, TypeError):
        return False
    return ed25519.verificar(publica, mensagem, assinatura)
