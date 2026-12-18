"""Manda a comanda da cozinha para a térmica USB do caixa.

Com nome em `totem_impressora`, usa o spooler do Windows (o mesmo caminho do cupom USB).
Sem nome, cai na impressora do cupom pela fila que o caixa já usa. O teste não grava a configuração.
"""
from __future__ import annotations

from src.controllers.acesso_controller import AcessoController
from src.controllers.config_controller import ConfigController
from src.controllers.fila_impressao_controller import FilaImpressao
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.hardware import impressora_termica as term
from src.hardware.impressora_termica import ImpressoraTermica
from src.totem.comanda import texto_comanda

_DESTAQUE = ("** PAGO **", "** PAGAR DEPOIS **", "COZINHA", "PEDIDO")


def colunas(banco) -> int:
    maquina = ConfigController(banco).maquina()
    try:
        numero = int(maquina.get("colunas_fita") or 42)
    except (TypeError, ValueError):
        numero = 42
    return numero if 24 <= numero <= 64 else 42


def nome_configurado(banco) -> str:
    return " ".join((banco.cfg("totem_impressora") or "").split())


def bytes_da_comanda(banco, texto: str) -> bytes:
    impressora = ImpressoraTermica.da_maquina(ConfigController(banco).maquina())
    return impressora.montar(texto, grande_prefixos=_DESTAQUE, negrito_prefixos=_DESTAQUE)


def enviar(banco, texto: str, venda_id: int | None, enviador=None, impressora: str | None = None) -> dict:
    """Envia o texto. `enviador`, quando existe, recebe (texto, bytes, nome) e não toca em hardware."""
    dados = bytes_da_comanda(banco, texto)
    nome = nome_configurado(banco) if impressora is None else " ".join(str(impressora or "").split())
    if enviador is not None:
        enviador(texto, dados, nome)
        return {"impresso": True, "impressora": nome, "aviso": ""}
    if nome:
        try:
            term.enviar_spooler(nome, dados, "PDV Cozinha")
            return {"impresso": True, "impressora": nome, "aviso": ""}
        except ErroNegocio as exc:
            FilaImpressao(banco).enfileirar("caixa", "Comanda cozinha", dados, "totem", venda_id)
            return {"impresso": False, "impressora": nome, "aviso": str(exc)}
    FilaImpressao(banco).enfileirar("caixa", "Comanda cozinha", dados, "totem", venda_id)
    return {"impresso": True, "impressora": "", "aviso": ""}


def texto_teste(banco) -> str:
    return texto_comanda(
        colunas=colunas(banco), senha=0, origem="autoatendimento", nome="Teste", mesa="1", comanda=0,
        quando=fmt.agora(), pago=True, itens=[{
            "quantidade": 1, "nome": "X-BURGER TESTE", "observacao": "Sem cebola",
            "opcoes": [{"nome": "Bacon", "preco_cent": 0}]}])


def imprimir_teste(banco, nome: str, autor_id: int, enviador=None) -> dict:
    if banco.remoto:
        raise ErroNegocio("Teste a impressão da cozinha no caixa principal.")
    acesso = AcessoController(banco)
    autor = banco.um("SELECT id FROM operadores WHERE id = ? AND ativo = 1", (autor_id,))
    if autor is None:
        raise ErroNegocio("Operador inativo.")
    acesso.exigir(acesso.operador(autor_id), "cfg_configuracoes")
    nome = " ".join(str(nome or "").split())
    if len(nome) > 128:
        raise ErroNegocio("O nome da impressora é longo demais.")
    return enviar(banco, texto_teste(banco), None, enviador=enviador, impressora=nome)
