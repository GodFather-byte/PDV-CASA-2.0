"""O cupom de uma compra (NFC-e, modelo 65): do QR Code impresso nele, ou da chave de 44 números, até a lista de itens.

Lê a consulta pública da Fazenda de São Paulo, a mesma página que abre no celular de quem aponta a câmera para o cupom: abre sem
senha e sem captcha. Só o código do cupom sai daqui para o endereço fixo da Fazenda; link de outro lugar não é aberto.

O código do item na página é o da loja que vendeu, não o de barras. Por isso o produto é achado pelo nome na primeira vez e pelo
código do fornecedor nas seguintes (`nfe_vinculos` no caixa, `compra_vinculos` na nuvem).
"""
from __future__ import annotations

import logging
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html.parser import HTMLParser
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from src.core.erros import ErroNegocio

log = logging.getLogger("pdv.cupom")

HOST = "www.nfce.fazenda.sp.gov.br"
CONSULTAS = (f"https://{HOST}/NFCeConsultaPublica/Paginas/ConsultaQRCode.aspx?p=", f"https://{HOST}/qrcode?p=")
LIMITE_PAGINA = 3 * 1024 * 1024
LIMITE_ITENS = 400
PRAZO_S = 15
_PARAMETRO = re.compile(r"^\d{44}(\|[0-9A-Za-z.,+/=-]{0,400}){0,8}$")       # cupom feito sem internet leva a assinatura no QR


class CupomForaDoAr(ErroNegocio):
    """A Fazenda não respondeu ou recusou a consulta: vale tentar de novo, ou por outro caminho. `recusou`: não deu nem para
    perguntar (bloqueio, rede), e de outra internet pode dar certo; falso quando ela respondeu que não achou o cupom."""
    def __init__(self, mensagem: str, recusou: bool = False):
        super().__init__(mensagem)
        self.recusou = recusou


def chave_valida(chave: str) -> bool:
    """44 números com o dígito verificador certo (módulo 11)."""
    if not re.fullmatch(r"\d{44}", chave or ""):
        return False
    soma = sum(int(d) * (2 + i % 8) for i, d in enumerate(reversed(chave[:43])))
    resto = soma % 11
    return int(chave[43]) == (0 if resto < 2 else 11 - resto)


def ler_codigo(texto: str) -> str:
    """O parâmetro da consulta a partir do que a câmera leu (o link do QR), de um link colado ou da chave digitada."""
    texto = (texto or "").strip()
    if "://" in texto or texto.lower().startswith("www."):
        partes = urlsplit(texto if "://" in texto else "https://" + texto)
        if not (partes.hostname or "").lower().endswith("fazenda.sp.gov.br"):
            raise ErroNegocio("Este QR Code não é de um cupom fiscal de São Paulo.")
        valores = parse_qs(partes.query).get("p") or parse_qs(partes.query).get("chNFe") or [""]
        codigo = valores[0].strip().replace(" ", "+")          # o + da assinatura vira espaço ao separar o link
    else:
        codigo = texto if "|" in texto else re.sub(r"\D", "", texto)
    if re.fullmatch(r"\d{44}", codigo):
        codigo += "|3|1"                           # consulta só pela chave, sem o código de segurança do QR
    if not _PARAMETRO.match(codigo):
        raise ErroNegocio("Não reconheci o código. Aponte para o QR Code do cupom ou digite os 44 números da chave.")
    chave = codigo[:44]
    if not chave_valida(chave):
        raise ErroNegocio("A chave do cupom está com algum número errado. Confira os 44 números.")
    if chave[:2] != "35":
        raise ErroNegocio("Por enquanto só leio cupom de São Paulo. Para este, mande a foto da nota.")
    if chave[20:22] != "65":
        raise ErroNegocio("Esta é uma nota grande (NF-e), não um cupom. Envie o XML dela ou mande a foto.")
    return codigo


class _SemDesvio(HTTPRedirectHandler):
    """Segue desvio só dentro da própria Fazenda."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urlsplit(newurl).scheme != "https" or (urlsplit(newurl).hostname or "") != HOST:
            raise HTTPError(req.full_url, code, "desvio para fora da consulta", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _abrir(url: str) -> str:
    pedido = Request(url, headers={
        "User-Agent": "Mozilla/5.0 (compatible; WillPDV; leitura do proprio cupom de compra)",
        "Accept": "text/html,application/xhtml+xml", "Accept-Language": "pt-BR,pt;q=0.9"})
    with build_opener(_SemDesvio).open(pedido, timeout=PRAZO_S) as resposta:
        dados = resposta.read(LIMITE_PAGINA + 1)
        letras = resposta.headers.get_content_charset() or "utf-8"
    if len(dados) > LIMITE_PAGINA:
        raise ValueError("página grande demais")
    return dados.decode(letras, errors="replace")


def consultar(codigo: str, abrir=None) -> dict:
    """Busca e lê o cupom. `codigo` vem de `ler_codigo`. Tenta os dois endereços da consulta antes de desistir."""
    abrir = abrir or _abrir
    recusou = falhou = False
    for base in CONSULTAS:
        try:
            pagina = abrir(base + quote(codigo, safe=""))          # com a barra vertical crua a Fazenda recusa o pedido
        except (HTTPError, URLError, OSError, ValueError, LookupError) as erro:
            # Sem a chave do cupom no registro: ela abre a compra inteira de alguém.
            log.warning("Cupom: %s não abriu (%s %s).", urlsplit(base).path, type(erro).__name__, getattr(erro, "code", "") or getattr(erro, "reason", ""))
            falhou = True
            continue
        if "tabResult" in pagina:
            return ler_pagina(pagina, codigo[:44])
        recusada = "request rejected" in pagina.lower()
        log.warning("Cupom: %s respondeu sem os itens (%d letras%s).", urlsplit(base).path, len(pagina), ", pedido recusado" if recusada else "")
        recusou = recusou or recusada
    raise CupomForaDoAr("A Fazenda recusou a consulta agora. Tente de novo em alguns minutos." if recusou else
                        "A Fazenda não devolveu este cupom. Compra de poucos minutos atrás demora a aparecer: tente de novo daqui a "
                        "pouco, ou mande a foto.", recusou or falhou)


# ---------------------------------------------------------------- leitura da página
_SEM_FIM = {"br", "img", "input", "meta", "link", "hr", "area", "base", "col", "embed", "source", "track", "wbr"}


class _Pagina(HTMLParser):
    """Junta o texto de cada elemento que interessa, na ordem da página: [(linha do item ou None, classe, texto)]."""
    CLASSES = ("txtTit", "RCod", "Rqtd", "RUN", "RvlUnit", "valor", "txtTopo", "text", "chave", "totalNumb")

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.pilha: list[tuple[str, dict | None]] = []
        self.achados: list[dict] = []
        self.item = 0
        self.itens = 0
        self.texto: list[str] = []
        self.rotulo = ""

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "tr" and re.match(r"item\b", (attrs.get("id") or "").strip(), re.I):
            self.itens += 1
            self.item = self.itens
        if tag in _SEM_FIM:
            return
        classes = (attrs.get("class") or "").split()
        classe = next((c for c in self.CLASSES if c in classes), None)
        achado = None
        if classe and not (classe == "txtTit" and tag != "span"):         # a coluna do total também usa a classe do título
            achado = {"item": self.item, "classe": classe, "texto": "", "rotulo": self.rotulo}
            self.achados.append(achado)
        elif tag == "label":
            achado = {"item": 0, "classe": "rotulo", "texto": "", "rotulo": ""}
        self.pilha.append((tag, achado))

    def handle_endtag(self, tag):
        if not any(t == tag for t, _ in self.pilha):
            return
        while self.pilha:
            aberta, achado = self.pilha.pop()
            if achado is not None and achado["classe"] == "rotulo":
                self.rotulo = " ".join(achado["texto"].split())
            if aberta == tag:
                break
        if tag == "tr":
            self.item = 0

    def handle_data(self, dados):
        self.texto.append(dados)
        for _, achado in self.pilha:
            if achado is not None:
                achado["texto"] += dados


def _numero(texto: str) -> Decimal:
    """'Qtde.:2,664' -> 2.664; '1.234,56' -> 1234.56."""
    achado = re.search(r"-?\d[\d.]*(?:,\d+)?", texto.replace("\xa0", " ").split(":")[-1])
    if not achado:
        raise InvalidOperation
    return Decimal(achado.group(0).replace(".", "").replace(",", "."))


def _cent(valor: Decimal) -> int:
    return int((valor * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))


def ler_pagina(html: str, chave: str = "") -> dict:
    """{emitente, cnpj, numero, data, chave, total_cent, desconto_cent, itens}: cada item com codigo, nome, unidade, quantidade e
    total_cent já com o desconto do cupom repartido. Linhas do mesmo produto pelo mesmo preço viram uma só."""
    if re.search(r"""\bid=["']?hdfNota(Cancelada|Denegada)\b""", html):
        raise ErroNegocio("A Fazenda diz que este cupom foi cancelado. Confira com quem vendeu.")
    pagina = _Pagina()
    pagina.feed(html)
    pagina.close()
    linhas: dict[int, dict[str, str]] = {}
    for a in pagina.achados:
        if a["item"]:
            linhas.setdefault(a["item"], {}).setdefault(a["classe"], " ".join(a["texto"].split()))
    itens: dict[tuple, dict] = {}
    for n in sorted(linhas):
        l = linhas[n]
        nome = l.get("txtTit", "")
        if not nome:
            continue
        try:
            quantidade = _numero(l.get("Rqtd", ""))
            total = _numero(l["valor"]) if l.get("valor") else quantidade * _numero(l.get("RvlUnit", ""))
        except (InvalidOperation, KeyError):
            continue
        if quantidade <= 0 or total < 0:
            continue
        codigo = re.sub(r"\D", "", l.get("RCod", ""))[:60]
        unidade = re.sub(r"[^A-Za-z0-9]", "", l.get("RUN", "").split(":")[-1]).upper()[:6] or "UN"
        juntar = (codigo or nome, unidade, l.get("RvlUnit", ""))
        item = itens.setdefault(juntar, {"codigo": codigo, "nome": nome[:120], "unidade": unidade, "quantidade": Decimal(0),
                                         "total_cent": 0})
        item["quantidade"] += quantidade
        item["total_cent"] += _cent(total)
    lista = list(itens.values())[:LIMITE_ITENS]
    if not lista:
        raise ErroNegocio("Achei o cupom, mas não consegui ler os itens dele. Mande a foto da nota.")
    texto = " ".join("".join(pagina.texto).split())
    somado = sum(i["total_cent"] for i in lista)
    desconto = next((_cent(_numero(a["texto"])) for a in pagina.achados if a["classe"] == "totalNumb"
                     and a["rotulo"].lower().startswith("desconto")), 0)
    repartir_desconto(lista, desconto)
    for i in lista:
        i["quantidade"] = float(i["quantidade"])
    topo = {c: next((" ".join(a["texto"].split()) for a in pagina.achados if a["classe"] == c), "") for c in ("txtTopo", "chave")}
    cnpj = re.search(r"CNPJ:?\s*([\d./-]{14,18})", texto)
    emissao = re.search(r"Emiss[ãa]o:?\s*(\d{2})/(\d{2})/(\d{4})", texto)
    numero = re.search(r"N[úu]mero:?\s*(\d{1,9})", texto)
    return {"emitente": topo["txtTopo"][:80] or "Fornecedor do cupom", "cnpj": re.sub(r"\D", "", cnpj.group(1)) if cnpj else "",
            "numero": numero.group(1) if numero else "", "chave": chave or re.sub(r"\D", "", topo["chave"])[:44],
            "data": f"{emissao.group(3)}-{emissao.group(2)}-{emissao.group(1)}" if emissao else "",
            "total_cent": somado - min(desconto, somado), "desconto_cent": min(desconto, somado), "itens": lista}


def repartir_desconto(itens: list[dict], desconto_cent: int) -> None:
    """O desconto do cupom inteiro sai de cada item na proporção do valor dele, para o custo ficar o que foi pago de verdade."""
    total = sum(i["total_cent"] for i in itens)
    desconto = min(max(desconto_cent, 0), total)
    if not desconto:
        return
    falta = desconto
    for n, i in enumerate(itens):
        parte = falta if n == len(itens) - 1 else min(falta, int(Decimal(desconto) * i["total_cent"] / total))
        parte = min(parte, i["total_cent"])
        i["total_cent"] -= parte
        falta -= parte


# ---------------------------------------------------------------- embalagem
_EMBALAGEM = {"CX", "FD", "FDO", "PCT", "PK", "PACK", "DP", "DZ", "ENG", "CJ", "KIT"}


def unidades_na_embalagem(nome: str, unidade: str = "") -> int:
    """Quantas unidades vêm em cada uma do cupom: 'CERV HEINEKEN 12X350ML' -> 12. Devolve 1 quando o nome não diz."""
    texto = " " + re.sub(r"\s+", " ", (nome or "").upper()) + " "
    for padrao in (r"(\d{1,3})\s*X\s*\d+(?:[.,]\d+)?\s*(?:ML|L|LT|G|GR|KG)\b",            # 12X350ML
                   r"\b(?:C/|COM|CX|FD|FARDO|CAIXA|PACK|PCT|PK)\s*/?\s*C?/?\s*(\d{1,3})\s*(?:UN|UND|UNID|LT|LATAS)?\b(?!\s*(?:ML|L|G|KG)\b)",
                   r"\b(\d{1,3})\s*(?:UN|UND|UNID|UNIDADES|LATAS)\b"):
        achado = re.search(padrao, texto)
        if achado and 2 <= int(achado.group(1)) <= 200:
            return int(achado.group(1))
    junto = re.fullmatch(r"(?:CX|FD|FDO|PC|PCT|PK|PACK|DP|CJ|KIT|EMB)0*(\d{1,3})", (unidade or "").upper())      # CX12, FD06
    if junto and 2 <= int(junto.group(1)) <= 200:
        return int(junto.group(1))
    return 12 if (unidade or "").upper() == "DZ" else 1


def vem_fechado(unidade: str) -> bool:
    """A unidade do cupom é uma embalagem (CX, FD): sem o número no nome, é preciso perguntar quantas vêm dentro."""
    return (unidade or "").upper() in _EMBALAGEM
