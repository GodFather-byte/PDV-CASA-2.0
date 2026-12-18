"""Texto da comanda da cozinha (58 mm e 80 mm: a largura é a das colunas da máquina)."""
from __future__ import annotations

import textwrap

from src.core import formatacao as fmt


def _lr(esquerda: str, direita: str, largura: int) -> str:
    esquerda, direita = str(esquerda), str(direita)
    if len(esquerda) + 1 + len(direita) <= largura:
        return esquerda + " " * (largura - len(esquerda) - len(direita)) + direita
    return (esquerda + " " + direita)[:largura]


def _qtd(quantidade) -> str:
    return fmt.fmt_qtd(quantidade, 0) if float(quantidade) == int(quantidade) else fmt.fmt_qtd(quantidade)


def texto_comanda(*, colunas: int, senha: int, origem: str, nome: str, mesa: str, comanda: int,
                   quando: str, pago: bool, itens: list[dict], reimpressao: bool = False) -> str:
    """Papel da cozinha: de onde veio, quem pediu, se já pagou, e cada item com adicional e observação."""
    largura = colunas if 24 <= int(colunas) <= 64 else 42
    titulo = "PEDIDO TESTE" if not senha else f"PEDIDO #{int(senha)}"
    quem = "ATENDENTE" if origem == "atendente" else "AUTOATENDIMENTO"
    selo = "** PAGO **" if pago else "** PAGAR DEPOIS **"
    linhas = ["COZINHA".center(largura), titulo.center(largura), "-" * largura,
              _lr(quem, fmt.fmt_datahora(quando)[:16], largura)]
    if reimpressao:
        linhas.append("REIMPRESSAO".center(largura))
    if (nome or "").strip():
        linhas.append(f"Cliente: {nome.strip()}"[:largura])
    if (mesa or "").strip():
        linhas.append(f"Mesa: {mesa.strip()}"[:largura])
    if comanda:
        linhas.append(f"Comanda: {int(comanda)}"[:largura])
    linhas += [selo.center(largura), "-" * largura]
    if not itens:
        linhas.append("Sem itens")
    for item in itens:
        linhas.append(f"{_qtd(item['quantidade'])} x {item['nome']}"[:largura])
        for parte in item.get("componentes") or []:
            texto = f"   - {_qtd(parte['quantidade'])} x {parte['nome']}"
            linhas.extend(textwrap.wrap(texto, largura, subsequent_indent="     ") or [texto[:largura]])
        for opcao in item.get("opcoes") or []:
            extra = f" ({fmt.fmt_brl(opcao['preco_cent'])})" if opcao.get("preco_cent") else ""
            linhas.extend(textwrap.wrap(f" + {opcao['nome']}{extra}", largura) or [""])
        if (item.get("observacao") or "").strip():
            linhas.append(f"   >> {item['observacao'].strip()}"[:largura])
    linhas.append("=" * largura)
    return "\n".join(linhas)
