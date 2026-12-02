"""Vendas do caderno: a loja anotava tudo no caderno antes de usar o sistema; a retaguarda sobe essas vendas de uma
vez, por planilha, para os relatórios e o painel ficarem completos.

Planilha (Excel .xlsx ou CSV), uma linha por produto vendido. Títulos reconhecidos (sem ligar para acento ou
maiúscula):
- Data (obrigatória): 15/10/2026, 15/10/26 ou 2026-10-15; data do Excel também serve.
- Hora (opcional, padrão 12:00).
- Venda (opcional): o número da venda no caderno. Linhas com a mesma data e o mesmo número viram uma venda só.
  Sem esta coluna, cada linha é uma venda.
- Produto (nome como está no caixa) ou Código.
- Quantidade (padrão 1).
- Preço (unitário) ou Total (da linha). Sem os dois, vale o preço do cadastro.
- Pagamento (opcional): dinheiro, pix, débito, crédito... Padrão: dinheiro.

Aqui só lemos e conferimos (prévia). Quem lança é o caixa, pelo comando `vendas.caderno` (sem turno, sem cupom, sem
baixa de estoque e sem NFC-e).
"""
from __future__ import annotations

import base64
import re
import unicodedata
from datetime import date, datetime, timedelta

from fastapi import HTTPException

LIMITE_BYTES = 3 * 1024 * 1024
LIMITE_LINHAS = 5000

COLUNAS = {
    "data": ("data", "dia", "data da venda"),
    "hora": ("hora", "horario"),
    "numero": ("venda", "n", "no", "numero", "num", "pedido", "comanda", "n venda", "numero da venda"),
    "produto": ("produto", "item", "descricao", "nome", "mercadoria"),
    "codigo": ("codigo", "cod", "codigo do produto"),
    "quantidade": ("quantidade", "qtd", "qtde", "quant", "qt"),
    "preco": ("preco", "preco unitario", "valor unitario", "unitario", "valor", "preco unit", "vl unit"),
    "total": ("total", "valor total", "subtotal", "total da linha"),
    "pagamento": ("pagamento", "forma", "forma de pagamento", "pgto", "pago com"),
}


def _chave(texto) -> str:
    texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", texto).strip()


def _coluna(titulo: str) -> str | None:
    alvo = _chave(titulo)
    for campo, nomes in COLUNAS.items():
        if alvo in nomes:
            return campo
    return None


def _data(texto: str, hoje: date) -> str | None:
    t = str(texto or "").strip()
    if not t:
        return None
    if re.fullmatch(r"\d{5}(\.0+)?", t):                         # data do Excel (dias desde 1899-12-30)
        try:
            return (date(1899, 12, 30) + timedelta(days=int(float(t)))).isoformat()
        except (ValueError, OverflowError):
            return None
    t = t.split(" ")[0].split("T")[0]
    for formato in ("%d/%m/%Y", "%d/%m/%y", "%Y-%m-%d", "%d-%m-%Y", "%d.%m.%Y"):
        try:
            d = datetime.strptime(t, formato).date()
        except ValueError:
            continue
        return d.isoformat() if date(2000, 1, 1) <= d <= hoje else None
    return None


def _hora(texto: str) -> str | None:
    t = str(texto or "").strip()
    if not t:
        return "12:00"
    if re.fullmatch(r"0?\.\d+", t):                               # hora do Excel (fração do dia)
        minutos = round(float(t) * 24 * 60)
        return f"{minutos // 60 % 24:02d}:{minutos % 60:02d}"
    m = re.fullmatch(r"(\d{1,2})[:hH](\d{2})?(:\d{2})?", t)
    if not m or int(m.group(1)) > 23 or int(m.group(2) or 0) > 59:
        return None
    return f"{int(m.group(1)):02d}:{int(m.group(2) or 0):02d}"


def _centavos(texto: str) -> int | None:
    t = re.sub(r"[R$\s]", "", str(texto or ""))
    if not t:
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        valor = round(float(t) * 100)
    except ValueError:
        return -1
    return valor if valor >= 0 else -1


def _quantidade(texto: str) -> float | None:
    t = str(texto or "").strip().replace(",", ".")
    if not t:
        return 1.0
    try:
        q = round(float(t), 4)
    except ValueError:
        return None
    return q if 0 < q <= 100000 else None


def ler(nome: str, conteudo_b64: str, hoje: date | None = None) -> dict:
    """Planilha -> vendas agrupadas, com os problemas por linha. Não mexe em nada."""
    from src.controllers.importacao_produtos import _ler_csv, _ler_xlsx
    hoje = hoje or date.today()
    try:
        dados = base64.b64decode(conteudo_b64 or "", validate=True)
    except ValueError:
        raise HTTPException(422, "Arquivo inválido.") from None
    if not dados or len(dados) > LIMITE_BYTES:
        raise HTTPException(413, "Planilha vazia ou maior que 3 MB.")
    try:
        linhas = _ler_xlsx(dados) if str(nome).lower().endswith((".xlsx", ".xlsm")) else _ler_csv(dados)
    except Exception:  # noqa: BLE001 - arquivo corrompido ou de outro formato
        raise HTTPException(422, "Não consegui ler a planilha. Salve como Excel (.xlsx) ou CSV.") from None
    linhas = [l for l in linhas if any(str(c).strip() for c in l)]
    if len(linhas) < 2:
        raise HTTPException(422, "A planilha está vazia: a primeira linha traz os títulos e as outras, as vendas.")
    if len(linhas) - 1 > LIMITE_LINHAS:
        raise HTTPException(422, f"A planilha tem mais de {LIMITE_LINHAS} linhas. Divida em arquivos menores.")
    mapa = {i: _coluna(c) for i, c in enumerate(linhas[0])}
    achadas = set(mapa.values())
    if "data" not in achadas or not ({"produto", "codigo"} & achadas):
        raise HTTPException(422, "A planilha precisa das colunas Data e Produto (ou Código) na primeira linha. "
                                 "Baixe o modelo para ver.")
    vendas: dict[tuple, dict] = {}
    erros = []
    for n, bruta in enumerate(linhas[1:], start=2):
        l = {}
        for i, valor in enumerate(bruta):
            campo = mapa.get(i)
            if campo and campo not in l:
                l[campo] = str(valor).strip()
        dia = _data(l.get("data"), hoje)
        hora = _hora(l.get("hora"))
        qtd = _quantidade(l.get("quantidade"))
        preco = _centavos(l.get("preco"))
        total = _centavos(l.get("total"))
        problemas = []
        if dia is None:
            problemas.append("data inválida ou no futuro")
        if hora is None:
            problemas.append("hora inválida")
        if not (l.get("produto") or l.get("codigo")):
            problemas.append("sem produto")
        if qtd is None:
            problemas.append("quantidade inválida")
        if preco == -1 or total == -1:
            problemas.append("valor inválido")
        if problemas:
            erros.append({"linha": n, "problema": ", ".join(problemas)})
            continue
        if preco is None and total is not None:
            preco = round(total / qtd)
        numero = l.get("numero") or ""
        grupo = (dia, numero) if numero else (dia, f"linha-{n}")
        venda = vendas.setdefault(grupo, {"data": dia, "hora": hora, "numero": numero, "pagamento": "",
                                          "itens": [], "linha": n})
        if l.get("pagamento") and not venda["pagamento"]:
            venda["pagamento"] = l["pagamento"][:40]
        venda["itens"].append({"produto": (l.get("produto") or "")[:120], "codigo": (l.get("codigo") or "")[:40],
                               "quantidade": qtd, "preco_cent": preco, "linha": n})
    lista = sorted(vendas.values(), key=lambda v: (v["data"], v["hora"], v["linha"]))
    return {"vendas": lista, "erros": erros[:200], "total_erros": len(erros)}


def conferir_produtos(vendas: list[dict], espelho: dict | None) -> dict:
    """Com o cadastro que o caixa mandou para a nuvem: marca cada item como achado e completa o preço do cadastro."""
    if not espelho or not isinstance(espelho.get("linhas"), list):
        return {"conferido": False, "nao_achados": []}
    campos = espelho.get("campos") or []
    try:
        i_cod, i_nome = campos.index("codigo"), campos.index("nome")
    except ValueError:
        return {"conferido": False, "nao_achados": []}
    i_preco = campos.index("preco_cent") if "preco_cent" in campos else None
    por_codigo, por_nome = {}, {}
    for linha in espelho["linhas"]:
        if linha[i_cod]:
            por_codigo.setdefault(str(linha[i_cod]).strip().lower(), linha)
        por_nome.setdefault(_chave(linha[i_nome]), linha)
    faltam = set()
    for venda in vendas:
        estimado = 0
        for item in venda["itens"]:
            achado = por_codigo.get(item["codigo"].lower()) if item["codigo"] else None
            achado = achado or por_nome.get(_chave(item["produto"]))
            item["achado"] = achado is not None
            if achado is None:
                faltam.add(item["produto"] or item["codigo"])
                continue
            item["nome_caixa"] = achado[i_nome]
            preco = item["preco_cent"] if item["preco_cent"] is not None else (
                achado[i_preco] if i_preco is not None else 0)
            estimado += round(item["quantidade"] * int(preco or 0))
        venda["total_cent"] = estimado
    return {"conferido": True, "nao_achados": sorted(faltam)[:200]}
