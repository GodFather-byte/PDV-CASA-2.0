"""Produto novo pelo código de barras: nome, categoria, NCM e foto sem digitar.

Primeiro a base da nuvem, que junta o que as lojas já cadastraram (backend/base_produtos.py: nunca preço, custo nem loja) e
conhece bem adega e tabacaria. Depois a base pública Open Food Facts, que tem a foto e completa o nome. Nada é gravado aqui;
sem internet ou sem achar, a pessoa digita, como sempre.
"""
from __future__ import annotations

import logging
import re
from urllib.parse import urlsplit

from src.controllers import foto_produto_controller as fotos
from src.core.erros import ErroNegocio

log = logging.getLogger("pdv.produtos")
TEMPO = (3, 5)
VAZIA = {"nome": "", "categoria": "", "ncm": "", "foto": None, "fonte": ""}


def base_da_nuvem(banco) -> tuple[str, dict] | None:
    """(endereço, cabeçalho) da base das lojas, ou None sem nuvem. Lê a configuração, então é chamada na linha da tela;
    a busca em si pode rodar noutra."""
    from src.core.endereco_nuvem import autorizar
    partes = urlsplit((banco.cfg("api_url") or "").strip())
    if not partes.scheme or not partes.netloc:
        return None
    endereco = f"{partes.scheme}://{partes.netloc}/v1/produtos/barras/"
    cabecalho = autorizar(endereco, banco.cfg("api_token"))
    return (endereco, cabecalho) if cabecalho is not None else None


def _da_nuvem(base: tuple[str, dict] | None, gtin: str, http) -> dict:
    """{"nome", "grupo", "ncm"} ou {}. Loja sem nuvem, código desconhecido e queda de rede valem o mesmo: {}."""
    if base is None:
        return {}
    try:
        resposta = http.get(base[0] + gtin, headers=base[1], timeout=TEMPO, allow_redirects=False)
        dados = resposta.json() if resposta.status_code == 200 else {}
    except Exception as erro:  # noqa: BLE001 - rede ou resposta estranha: segue para a base pública
        log.info("Base de produtos da nuvem não respondeu: %s", type(erro).__name__)
        return {}
    return dados if isinstance(dados, dict) else {}


def _texto(valor, limite: int) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[<>\x00-\x1f]", " ", str(valor or ""))).strip().upper()[:limite]


def buscar(base: tuple[str, dict] | None, cbarra: str, http=None) -> dict:
    """{"nome", "categoria", "ncm", "foto", "fonte"}: `fonte` é "nuvem", "internet" ou "" (não achou)."""
    gtin = re.sub(r"\D", "", cbarra or "")
    achado = dict(VAZIA)
    if not fotos.GTIN.fullmatch(gtin):
        return achado
    if base is not None:
        if http is None:
            try:
                import requests as http
            except ImportError:
                return achado
        da_nuvem = _da_nuvem(base, gtin, http)
        nome = _texto(da_nuvem.get("nome"), fotos.NOME_MAX)
        if nome:
            ncm = re.sub(r"\D", "", str(da_nuvem.get("ncm") or ""))
            achado.update(nome=nome, categoria=_texto(da_nuvem.get("grupo"), 40), ncm=ncm if len(ncm) == 8 else "",
                          fonte="nuvem")
    try:
        publico = fotos.buscar_produto(gtin) if http is None else fotos.buscar_produto(gtin, http)
    except ErroNegocio:
        return achado
    achado["foto"] = publico.get("foto")
    if not achado["nome"] and publico.get("nome"):
        achado.update(nome=publico["nome"], fonte="internet")
    return achado
