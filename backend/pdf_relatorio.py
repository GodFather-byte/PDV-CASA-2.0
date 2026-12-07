"""PDF A4 de relatório para anexar em e-mail, sem biblioteca externa.

Tudo em Courier (largura fixa): as colunas alinham por contagem de caracteres, sem tabela de medidas de fonte. O que
este arquivo acrescenta ao PDF simples de `src/core/relatorio.py`: título, negrito, texto cinza, réguas, rodapé com o
número da página, blocos que não se partem entre duas folhas e o cabeçalho da tabela repetido na folha seguinte.

Quem monta o relatório entrega uma lista de pares `(estilo, texto)`:

    titulo      o nome no alto (negrito, grande); ocupa duas linhas
    subtitulo   logo abaixo do título (um ponto maior que o corpo)
    secao       começo de seção: negrito com régua embaixo
    cabecalho   cabeçalho de tabela: negrito; se a seção passar para outra folha, é repetido lá
    negrito     linha em negrito
    cinza       linha em cinza (detalhe de outra linha: os itens de uma venda)
    regua       régua fina de margem a margem
    junto       não é linha: o texto é um número N, e as próximas N linhas ficam na mesma folha
    ""          linha normal (qualquer estilo desconhecido cai aqui)

O corpo é Courier 9 pt: cabem `COLUNAS` caracteres por linha e `LINHAS_POR_PAGINA` linhas por folha. Linha mais comprida
é cortada: quem monta quebra antes.
"""
from __future__ import annotations

import zlib

COLUNAS = 95
LINHAS_POR_PAGINA = 67
COLUNAS_TITULO = 61               # o título é maior: cabem menos letras

_ESQUERDA, _DIREITA, _TOPO, _PASSO = 40, 555, 800, 11
_FONTES = {"": ("F1", 9), "negrito": ("F2", 9), "cinza": ("F1", 9), "cabecalho": ("F2", 9), "secao": ("F2", 10),
           "subtitulo": ("F1", 10), "titulo": ("F2", 14)}
_JUNTO_NO_MAXIMO = 30             # bloco maior que isto não cabe em folha nenhuma: parte normalmente


def _esc(texto: str) -> str:
    """Texto dentro de um literal de PDF, em WinAnsi (cp1252). O que não existe nessa tabela vira "?"; quebra de linha,
    tabulação e outros caracteres de controle viram espaço."""
    limpo = "".join(c if c >= " " else " " for c in texto).encode("cp1252", "replace").decode("cp1252")
    return limpo.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _paginar(linhas: list[tuple[str, str]]) -> list[list[tuple[str, str]]]:
    """Distribui as linhas pelas folhas. Seção nunca começa nas três últimas linhas de uma folha; bloco `junto` vai
    inteiro para a folha seguinte quando não cabe; seção que continua em outra folha leva o nome e o cabeçalho de novo."""
    paginas: list[list[tuple[str, str]]] = [[]]
    ocupadas = 0
    secao = cabecalho = None
    manter = 0                                             # quantas das próximas linhas pertencem a um bloco `junto`

    def altura(estilo: str) -> int:
        return 2 if estilo == "titulo" else 1

    def nova_folha() -> None:
        nonlocal ocupadas
        paginas.append([])
        ocupadas = 0
        if secao:
            paginas[-1].append(("negrito", f"{secao} (continuação)"[:COLUNAS]))
            ocupadas += 1
            if cabecalho:
                paginas[-1].append(("cabecalho", cabecalho))
                ocupadas += 1

    for indice, (estilo, texto) in enumerate(linhas):
        if estilo == "junto":
            try:
                quantas = int(texto)
            except (TypeError, ValueError):
                quantas = 0
            if 1 < quantas <= _JUNTO_NO_MAXIMO:
                precisa = sum(altura(e) for e, _ in linhas[indice + 1: indice + 1 + quantas] if e != "junto")
                if ocupadas and ocupadas + precisa > LINHAS_POR_PAGINA:
                    nova_folha()
                manter = quantas
            continue
        if estilo == "secao":
            if ocupadas and ocupadas + 4 > LINHAS_POR_PAGINA:
                secao = cabecalho = None                   # a seção nova abre a folha: nada de "(continuação)" da anterior
                nova_folha()
            secao, cabecalho = texto, None
        elif estilo == "cabecalho":
            cabecalho = texto[:COLUNAS]
        if manter:
            manter -= 1
        elif ocupadas + altura(estilo) > LINHAS_POR_PAGINA:
            nova_folha()
        paginas[-1].append((estilo, texto))
        ocupadas += altura(estilo)
    return paginas


def _desenhar(pagina: list[tuple[str, str]], rodape: str, numero: int, total: int) -> bytes:
    comandos: list[str] = []
    y = _TOPO
    for estilo, texto in pagina:
        if estilo == "regua":
            comandos.append(f"0.55 G 0.5 w {_ESQUERDA} {y + 3:.1f} m {_DIREITA} {y + 3:.1f} l S")
            y -= _PASSO
            continue
        fonte, tamanho = _FONTES.get(estilo, _FONTES[""])
        if estilo == "titulo":
            y -= 5                                         # a letra grande desce um pouco dentro das duas linhas dela
            texto = texto[:COLUNAS_TITULO]
        else:
            texto = texto[:COLUNAS]
        if texto.strip():
            cor = "0.38" if estilo == "cinza" else "0"
            comandos.append(f"{cor} g BT /{fonte} {tamanho} Tf 1 0 0 1 {_ESQUERDA} {y:.1f} Tm ({_esc(texto)}) Tj ET")
        if estilo == "secao":
            comandos.append(f"0.55 G 0.5 w {_ESQUERDA} {y - 3:.1f} m {_DIREITA} {y - 3:.1f} l S")
        y -= _PASSO + (6 if estilo == "titulo" else 0)
    comandos.append(f"0.55 G 0.5 w {_ESQUERDA} 46 m {_DIREITA} 46 l S")
    folha = f"Página {numero} de {total}"
    comandos.append(f"0.38 g BT /F1 8 Tf 1 0 0 1 {_ESQUERDA} 34 Tm ({_esc(rodape[:88])}) Tj ET")
    comandos.append(f"0.38 g BT /F1 8 Tf 1 0 0 1 {_DIREITA - len(folha) * 4.8:.1f} 34 Tm ({_esc(folha)}) Tj ET")
    return "\n".join(comandos).encode("cp1252", "replace")


def gerar(linhas: list[tuple[str, str]], rodape: str = "", titulo: str = "") -> bytes:
    """O PDF das `linhas` (pares estilo e texto; ver o topo do arquivo). `rodape` sai em toda folha, à esquerda do número
    da página; `titulo` é o nome que o leitor de PDF mostra na janela."""
    paginas = _paginar([(str(e or ""), str(t or "")) for e, t in linhas])
    fluxos = [zlib.compress(_desenhar(p, rodape, n, len(paginas))) for n, p in enumerate(paginas, start=1)]
    n_pag = len(fluxos)
    # Objetos: 1 catálogo, 2 páginas, 3 e 4 fontes, 5 informações, depois os conteúdos e, por fim, as folhas.
    ids_fluxo = list(range(6, 6 + n_pag))
    ids_pagina = list(range(6 + n_pag, 6 + 2 * n_pag))
    pecas = [b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n"]
    posicoes: list[int] = []

    def objeto(numero: int, corpo: bytes) -> None:
        posicoes.append(sum(len(p) for p in pecas))
        pecas.append(f"{numero} 0 obj\n".encode() + corpo + b"\nendobj\n")

    objeto(1, b"<< /Type /Catalog /Pages 2 0 R >>")
    objeto(2, f"<< /Type /Pages /Count {n_pag} /Kids [{' '.join(f'{i} 0 R' for i in ids_pagina)}] >>".encode())
    objeto(3, b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier /Encoding /WinAnsiEncoding >>")
    objeto(4, b"<< /Type /Font /Subtype /Type1 /BaseFont /Courier-Bold /Encoding /WinAnsiEncoding >>")
    nome = (b"\xfe\xff" + (titulo or "Relatório")[:120].encode("utf-16-be")).hex().upper()
    objeto(5, f"<< /Title <{nome}> /Producer (WillPDV) >>".encode())
    for numero, fluxo in zip(ids_fluxo, fluxos):
        objeto(numero, f"<< /Length {len(fluxo)} /Filter /FlateDecode >>\nstream\n".encode() + fluxo + b"\nendstream")
    for numero, fluxo in zip(ids_pagina, ids_fluxo):
        objeto(numero, (f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents {fluxo} 0 R "
                        "/Resources << /Font << /F1 3 0 R /F2 4 0 R >> >> >>").encode())
    inicio_xref = sum(len(p) for p in pecas)
    total = len(posicoes) + 1
    tabela = [f"xref\n0 {total}\n", "0000000000 65535 f \n"] + [f"{p:010d} 00000 n \n" for p in posicoes]
    pecas.append("".join(tabela).encode())
    pecas.append(f"trailer\n<< /Size {total} /Root 1 0 R /Info 5 0 R >>\nstartxref\n{inicio_xref}\n%%EOF\n".encode())
    return b"".join(pecas)
