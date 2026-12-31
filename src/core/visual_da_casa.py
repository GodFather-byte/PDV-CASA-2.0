"""O visual que o caixa está usando: a marca exclusiva do cliente (`src/core/marca.py`) ou, sem ela, a cara da própria casa.

A cara da casa é a logo de Dados da loja e a cor escolhida em Configurações > Aparência ("auto" tira a cor da logo). Troca cor e
desenho nas telas; o nome, o ícone e o atalho continuam os do programa. É o que separa toda loja de um cliente com marca exclusiva.

As telas só perguntam por aqui: `cores` (tema e tela de venda), `logo` e `assinatura` (mudou? então repinta).
"""
from __future__ import annotations

import logging

from src.core import cores_da_casa, marca
from src.core.cores_da_casa import PRONTAS
from src.core.identidade_visual import Logo, analisar, logo_da_loja

log = logging.getLogger("pdv.visual")
CHAVE = "cor_da_casa"
AUTO, CLASSICA = "auto", "classica"
OPCOES = [(AUTO, "A cor da logo da loja"), *((chave, nome) for chave, (nome, _) in PRONTAS.items()),
          (CLASSICA, "Como era antes (fundo verde-azulado)")]

_casa: dict = {"escolha": AUTO, "logo": None}              # antes de o banco abrir (aviso de atualização, falha no início)
_da_marca: dict = {"digital": None, "logo": None}


def vestir(banco) -> None:
    """Relê a cor escolhida e a logo da loja. Chamado ao abrir, ao salvar as configurações e de tempos em tempos."""
    escolha = (banco.cfg(CHAVE) or AUTO).strip()
    _casa["escolha"] = escolha if escolha in dict(OPCOES) else AUTO
    try:
        _casa["logo"] = logo_da_loja(banco)
    except Exception:  # noqa: BLE001 - enfeite não impede o caixa de abrir
        log.exception("A logo da loja não pôde ser lida.")
        _casa["logo"] = None


def despir() -> None:
    """Volta ao que era antes de `vestir`: cada teste começa daqui."""
    _casa.update(escolha=AUTO, logo=None)


def cor_de(escolha: str, logo: Logo | None) -> tuple:
    """(cor, apoio) de uma escolha das Configurações, ou (None, None) para o visual antigo. Sem logo, "auto" é o verde."""
    if escolha == CLASSICA:
        return None, None
    if escolha == AUTO:
        return (logo.cor, logo.apoio) if logo is not None else (PRONTAS["verde"][1], None)
    return PRONTAS.get(escolha, PRONTAS["verde"])[1], None


def cores(parte: str, modo: str) -> dict:
    """As cores trocadas em `parte` ("tema" ou "caixa") no modo "escuro" ou "claro"; vazio no visual antigo."""
    if marca.atual() is not None:
        return marca.cores(parte, modo)
    cor, apoio = cor_de(_casa["escolha"], _casa["logo"])
    return dict(cores_da_casa.paleta(cor, apoio)[parte][modo]) if cor is not None else {}


def logo() -> Logo | None:
    """A logo que vai nas telas: a da marca exclusiva ou a de Dados da loja."""
    propria = marca.atual()
    if propria is None:
        return _casa["logo"]
    if _da_marca["digital"] != propria.digital:
        try:
            with open(propria.logo, "rb") as arquivo:
                _da_marca.update(digital=propria.digital, logo=analisar(arquivo.read()))
        except Exception:  # noqa: BLE001 - idem: sem o desenho, a tela mostra o nome
            log.exception("A logo da marca exclusiva não pôde ser lida.")
            _da_marca.update(digital=propria.digital, logo=None)
    return _da_marca["logo"]


def assinatura() -> str:
    """Muda quando a tela precisa se repintar."""
    if marca.atual() is not None:
        return marca.assinatura()
    desenho = _casa["logo"]
    return f"{_casa['escolha']}:{desenho.digital if desenho is not None else ''}"
