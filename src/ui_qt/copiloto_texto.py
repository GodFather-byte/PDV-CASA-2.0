"""Texto do copiloto (Markdown simples) -> HTML que o QLabel sabe mostrar.

As mesmas regras do chat da web (`backend/copiloto_web/copiloto.js`): negrito, itálico, código, lista, tabela e bloco
de código. Tudo o que vem da IA passa por `escape` antes de virar HTML: uma marca ou um link escrito por ela aparece
como texto, nunca como elemento da tela. Não importa nada do Qt, para ser testado sem tela.
"""
from __future__ import annotations

import re
from html import escape

EH_TABELA = re.compile(r"^\s*\|.*\|\s*$")
EH_DIVISORIA = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
EH_ITEM = re.compile(r"^\s*(?:[-*•]|\d+[.)])\s+(.*)$")
EH_NUMERADO = re.compile(r"^\s*\d+[.)]\s+")
EH_CERCA = re.compile(r"^\s*```")
EH_TITULO = re.compile(r"^\s*#{1,6}\s+(.*)$")
EM_LINHA = re.compile(r"\*\*([^*\n]+)\*\*|`([^`\n]+)`|\*([^\s*][^*\n]*)\*")
CORES_PADRAO = {"borda": "#c5d0c8", "cabecalho": "#f0f2ec", "codigo": "#f0f2ec"}
MAX_LETRAS = 40_000                     # resposta maior que isso é cortada antes de formatar: a tela não trava


def _em_linha(texto: str, cores: dict) -> str:
    """**negrito**, *itálico* e `código` de uma linha; o resto vai escapado como veio."""
    saida, fim = [], 0
    for m in EM_LINHA.finditer(texto):
        if m.group(3) is not None and m.group(3)[-1:].isspace():       # "2 * 3 * 4" não é itálico
            continue
        saida.append(escape(texto[fim:m.start()]))
        if m.group(1) is not None:
            saida.append(f"<b>{escape(m.group(1))}</b>")
        elif m.group(2) is not None:
            saida.append(f'<span style="font-family: Consolas, \'Courier New\', monospace; '
                         f'background-color: {cores["codigo"]};">{escape(m.group(2))}</span>')
        else:
            saida.append(f"<i>{escape(m.group(3))}</i>")
        fim = m.end()
    saida.append(escape(texto[fim:]))
    return "".join(saida)


def _celulas(linha: str) -> list[str]:
    linha = linha.strip()
    linha = linha[1:] if linha.startswith("|") else linha
    linha = linha[:-1] if linha.endswith("|") else linha
    return [c.strip() for c in linha.split("|")]


def formatar(texto: str, cores: dict | None = None) -> str:
    """HTML para um QLabel em `Qt.TextFormat.RichText`. `cores`: borda, cabecalho e codigo (hexadecimais do tema)."""
    cores = {**CORES_PADRAO, **(cores or {})}
    linhas = str(texto or "")[:MAX_LETRAS].replace("\r", "").split("\n")
    blocos: list[str] = []
    i = 0
    while i < len(linhas):
        linha = linhas[i]
        if EH_CERCA.match(linha):
            bloco = []
            i += 1
            while i < len(linhas) and not EH_CERCA.match(linhas[i]):
                bloco.append(linhas[i])
                i += 1
            i += 1
            blocos.append(f'<pre style="font-family: Consolas, \'Courier New\', monospace; '
                          f'background-color: {cores["codigo"]};">{escape(chr(10).join(bloco))}</pre>')
        elif EH_TABELA.match(linha):
            cabecalho = i + 1 < len(linhas) and bool(EH_DIVISORIA.match(linhas[i + 1]))
            partes = [f'<table border="1" cellspacing="0" cellpadding="5" style="border-collapse: collapse; '
                      f'border-color: {cores["borda"]}; margin-top: 4px; margin-bottom: 4px;">']
            while i < len(linhas) and EH_TABELA.match(linhas[i]):
                if not EH_DIVISORIA.match(linhas[i]):
                    marca = "th" if cabecalho else "td"
                    fundo = f' bgcolor="{cores["cabecalho"]}" align="left"' if cabecalho else ""
                    partes.append("<tr>" + "".join(f"<{marca}{fundo}>{_em_linha(c, cores)}</{marca}>"
                                                   for c in _celulas(linhas[i])) + "</tr>")
                    cabecalho = False
                i += 1
            partes.append("</table>")
            blocos.append("".join(partes))
        elif EH_ITEM.match(linha):
            marca = "ol" if EH_NUMERADO.match(linha) else "ul"
            itens = []
            while i < len(linhas) and EH_ITEM.match(linhas[i]):
                itens.append(f"<li>{_em_linha(EH_ITEM.match(linhas[i]).group(1), cores)}</li>")
                i += 1
            blocos.append(f'<{marca} style="margin-top: 2px; margin-bottom: 2px; margin-left: -18px;">'
                          + "".join(itens) + f"</{marca}>")
        elif not linha.strip():
            i += 1
        else:
            trecho = []
            while i < len(linhas) and linhas[i].strip() and not EH_TABELA.match(linhas[i]) \
                    and not EH_ITEM.match(linhas[i]) and not EH_CERCA.match(linhas[i]):
                titulo = EH_TITULO.match(linhas[i])
                trecho.append(f"<b>{escape(titulo.group(1).replace('**', ''))}</b>" if titulo
                              else _em_linha(linhas[i], cores))
                i += 1
            blocos.append('<p style="margin-top: 0px; margin-bottom: 6px;">' + "<br>".join(trecho) + "</p>")
    return "".join(blocos)
