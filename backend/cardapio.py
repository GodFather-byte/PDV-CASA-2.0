"""Cardápio digital. O caixa publica o catálogo (POST /v1/cardapio/envio, token da loja) e o celular abre
/cardapio/?loja=CHAVE&mesa=N sem senha. Não há custo nem estoque. Na boate é só consulta; no Will Adega com o pedido
online ligado, o cliente monta o pedido aqui (backend/pedido_online.py).

A nuvem guarda o catálogo da loja e troca pelo próximo envio. O preço de promoção e de happy hour
é calculado na consulta, no horário de Brasília.
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Column, String, Text
from sqlalchemy.orm import Session

from backend.database import Base, engine, get_db
from src.cardapio.preco import agora_local, preco_para_cardapio

PASTA_WEB = Path(__file__).resolve().parent / "cardapio_web"
MAX_PRODUTOS = 2000
CHAVE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
DATA_RE = re.compile(r"\d{4}-\d{2}-\d{2}")
HORA_RE = re.compile(r"\d{2}:\d{2}")
_FOTO_MAX = 300
_FOTO_EMBUTIDA_MAX = 12000      # miniatura do produto enviada pelo caixa (foto escolhida de arquivo)
_LOGO_MAX = 60000
_FOTO_EMBUTIDA = re.compile(r"data:image/jpeg;base64,[A-Za-z0-9+/]+={0,2}")


class CardapioLoja(Base):
    """Um catálogo por loja. Reenviar substitui. Não guarda histórico nem custo."""
    __tablename__ = "cardapio_lojas"
    chave_loja = Column(String, primary_key=True)
    nome = Column(String, nullable=False, default="")
    logo = Column(Text, nullable=False, default="")
    produtos = Column(Text, nullable=False, default="[]")
    atualizado_em = Column(String, nullable=False)


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _txt(valor, limite: int) -> str:
    return str(valor or "")[:limite]


def _int(valor, padrao: int = 0) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return padrao


def _data(valor) -> str:
    texto = str(valor or "")[:10]
    return texto if DATA_RE.fullmatch(texto) else ""


def _hora(valor) -> str:
    texto = str(valor or "")[:5]
    return texto if HORA_RE.fullmatch(texto) else ""


def _dia(valor) -> int | None:
    n = _int(valor, -1)
    return n if 1 <= n <= 7 else None


def _url(valor) -> str:
    texto = str(valor or "").strip()
    if texto.startswith("data:"):
        return texto if len(texto) <= _FOTO_EMBUTIDA_MAX and _FOTO_EMBUTIDA.fullmatch(texto) else ""
    if len(texto) > _FOTO_MAX or not texto.lower().startswith(("https://", "http://")):
        return ""
    return texto


def _logo(valor) -> str:
    texto = str(valor or "").strip()
    if not texto.startswith("data:image/") or len(texto) > _LOGO_MAX:
        return ""
    return texto


def produto_limpo(item: dict) -> dict | None:
    """Só os campos do cardápio. Custo, estoque e o que mais vier no JSON são ignorados."""
    if not isinstance(item, dict):
        return None
    nome = _txt(item.get("nome"), 80).strip()
    preco = _int(item.get("preco_cent"), -1)
    if not nome or preco < 0 or preco > 10_000_000:
        return None
    limpo = {
        "nome": nome,
        "grupo": _txt(item.get("grupo"), 40).strip() or "Outros",
        "subgrupo": _txt(item.get("subgrupo"), 40).strip() or "Geral",
        "preco_cent": preco,
        "promo_de": _data(item.get("promo_de")), "promo_ate": _data(item.get("promo_ate")),
        "promo_preco_cent": max(_int(item.get("promo_preco_cent")), 0),
        "sem_inicial": _dia(item.get("sem_inicial")), "sem_final": _dia(item.get("sem_final")),
        "sem_preco_cent": max(_int(item.get("sem_preco_cent")), 0),
        "hora_ini": _hora(item.get("hora_ini")), "hora_fim": _hora(item.get("hora_fim")),
        "hora_preco_cent": max(_int(item.get("hora_preco_cent")), 0),
    }
    if item.get("grupos_opcoes"):
        from src.core.opcoes_produto import catalogo
        try:
            limpo["grupos_opcoes"] = catalogo(item["grupos_opcoes"])
        except (ValueError, KeyError, TypeError):
            raise HTTPException(status_code=422, detail="Cadastro de opções do produto inválido.") from None
    descricao = " ".join(_txt(item.get("descricao"), 240).split())
    if descricao:
        limpo["descricao"] = descricao
    codigo = _txt(item.get("codigo"), 14).strip()
    if codigo.isdigit():
        limpo["codigo"] = codigo
    foto = _url(item.get("foto"))
    if foto:
        limpo["foto"] = foto
    gelada = max(_int(item.get("preco_gelada_cent")), 0)
    if 0 < gelada <= 10_000_000:
        limpo["preco_gelada_cent"] = gelada
        limpo["promo_gelada_cent"] = max(_int(item.get("promo_gelada_cent")), 0)
        limpo["sem_gelada_cent"] = max(_int(item.get("sem_gelada_cent")), 0)
        limpo["hora_gelada_cent"] = max(_int(item.get("hora_gelada_cent")), 0)
    if item.get("fracionado"):
        limpo["fracionado"] = True
    if item.get("retornavel"):
        limpo["retornavel"] = True
    if item.get("esgotado") is True:
        limpo["esgotado"] = True
    if item.get("cozinha") is True:
        limpo["cozinha"] = True                 # lanche ou porção: o cardápio separa do que é da adega
    return limpo


def areas(grupos: list[dict], edicao: str) -> list[dict]:
    """As abas do cardápio da adega que também vende comida: "Lanches e porções" e "Adega". Lista vazia quando o
    cardápio só tem um dos dois (ou em outra edição): aí não há o que separar e a página fica como era."""
    if edicao != "willadega":
        return []
    produtos = [p for g in grupos for s in g["subgrupos"] for p in s["produtos"]]
    if not any(p.get("cozinha") for p in produtos) or all(p.get("cozinha") for p in produtos):
        return []
    return [{"chave": "cozinha", "nome": "Lanches e porções"}, {"chave": "principal", "nome": "Adega"}]


_SEM_ACENTO = str.maketrans("áàâãäéèêëíìîïóòôõöúùûüç", "aaaaaeeeeiiiiooooouuuuc")
# Depois do prato principal: combos, depois o que acompanha, e a sobremesa por último. O que não casa é prato principal.
_ORDEM_COZINHA = ((1, ("combo",)),
                  (2, ("porc", "batata", "frita", "petisco", "acompanh", "entrada", "adicion")),
                  (3, ("sobremesa", "doce", "acai", "sorvete")))


def _posto(nome: str) -> int:
    chave = (nome or "").lower().translate(_SEM_ACENTO)
    return next((posto for posto, trechos in _ORDEM_COZINHA if any(t in chave for t in trechos)), 0)


def cozinha_primeiro(grupos: list[dict]) -> list[dict]:
    """A comida antes da bebida, e dentro da comida o lanche antes do combo, da porção e da sobremesa. Vale para os
    grupos e, dentro deles, para os subgrupos; entre os iguais a ordem do caixa não muda. Usado só quando o cardápio
    tem as duas áreas."""
    def tem(sub: dict) -> bool:
        return any(p.get("cozinha") for p in sub["produtos"])

    def chave(nome: str, da_cozinha: bool) -> tuple:
        return (0, _posto(nome)) if da_cozinha else (1, 0)
    for g in grupos:
        g["subgrupos"].sort(key=lambda s: chave(s["nome"], tem(s)))
    return sorted(grupos, key=lambda g: chave(g["nome"], any(tem(s) for s in g["subgrupos"])))


_NUMEROS = {1: ("um", "uma"), 2: ("dois", "duas"), 3: ("três", "três"), 4: ("quatro", "quatro"),
            5: ("cinco", "cinco"), 6: ("seis", "seis"), 7: ("sete", "sete"), 8: ("oito", "oito"),
            9: ("nove", "nove"), 10: ("dez", "dez")}
_UNIDADES = {"gramas", "grama", "litro", "litros", "kilo", "quilo", "quilos", "unid", "und"}
_FEMININAS = ("carne", "fatia", "salsicha", "linguica", "porcao", "porcoes", "bola", "colher", "unidade", "pessoa",
              "camada", "rodela", "tira", "torrada", "folha", "azeitona", "batata", "coxinha", "esfiha", "pizza",
              "lata", "garrafa", "dose", "bebida", "cerveja", "pecas", "peca", "asa", "coxa", "almondega", "panqueca",
              "tapioca", "empada", "bolinha", "metade", "opcoes", "opcao", "escolha", "calabresa", "mussarela")
_NUMERO_SOLTO = re.compile(r"(?<![\w.,/#º°-])(?<![º°] )(\d{1,2})(?= ([A-Za-zÀ-ÿ]{3,}))")


def por_extenso(texto: str) -> str:
    """Descrição do cardápio com a quantidade escrita: "2 carnes" vira "duas carnes". Só número de 1 a 10, sozinho e
    seguido de palavra; medida (150g, 2 litros, 350 ml), código e fração ficam como estão."""
    def trocar(achado: re.Match) -> str:
        numero, palavra = int(achado.group(1)), achado.group(2).lower().translate(_SEM_ACENTO)
        if numero not in _NUMEROS or palavra in _UNIDADES:
            return achado.group(0)
        escrito = _NUMEROS[numero][1 if palavra.startswith(_FEMININAS) else 0]
        return escrito.capitalize() if achado.start() == 0 else escrito
    return _NUMERO_SOLTO.sub(trocar, texto or "")


def _ler_produtos(bruto: str) -> list[dict]:
    try:
        dados = json.loads(bruto or "[]")
    except ValueError:
        return []
    if not isinstance(dados, list):
        return []
    return [p for p in (produto_limpo(i) for i in dados) if p]


def agrupar(produtos: list[dict], quando: datetime | None = None) -> list[dict]:
    """Grupos e subgrupos na ordem em que o caixa mandou, com o preço daquele momento."""
    grupos: list[dict] = []
    indice: dict[tuple[str, str], dict] = {}
    for item in produtos:
        chave = (item["grupo"], item["subgrupo"])
        bloco = indice.get(chave)
        if bloco is None:
            grupo = next((g for g in grupos if g["nome"] == item["grupo"]), None)
            if grupo is None:
                grupo = {"nome": item["grupo"], "subgrupos": []}
                grupos.append(grupo)
            bloco = {"nome": item["subgrupo"], "produtos": []}
            grupo["subgrupos"].append(bloco)
            indice[chave] = bloco
        preco = preco_para_cardapio(item, quando)
        publico = {"nome": item["nome"], **preco}
        if item.get("grupos_opcoes"):
            publico["grupos_opcoes"] = item["grupos_opcoes"]
        if item.get("descricao"):
            publico["descricao"] = por_extenso(item["descricao"])
        if item.get("foto"):
            publico["foto"] = item["foto"]
        if item.get("codigo"):
            publico["codigo"] = item["codigo"]
        if item.get("preco_gelada_cent"):
            from src.controllers.produto_controller import ProdutoController
            publico["preco_gelada_cent"] = int(ProdutoController.regra_preco_gelada(item, quando)["preco_cent"])
        if item.get("fracionado"):
            publico["fracionado"] = True
        if item.get("retornavel"):
            publico["retornavel"] = True
        if item.get("esgotado"):
            publico["esgotado"] = True
        if item.get("cozinha"):
            publico["cozinha"] = True
        bloco["produtos"].append(publico)
    return grupos


def _mesa(mesa: str | None) -> int | None:
    if mesa is None or mesa == "":
        return None
    if not str(mesa).isdigit() or not 1 <= int(mesa) <= 999:
        raise HTTPException(status_code=422, detail="Informe a mesa de 1 a 999.")
    return int(mesa)


def instalar(app: FastAPI, Loja, autenticar) -> APIRouter:
    Base.metadata.create_all(bind=engine)
    router = APIRouter()

    def _loja_ativa(db: Session, chave: str):
        if not CHAVE_RE.fullmatch(chave or ""):
            raise HTTPException(status_code=404, detail="Cardápio não publicado.")
        loja = db.query(Loja).filter(Loja.chave_loja == chave).first()
        if loja is None or not loja.ativa:
            raise HTTPException(status_code=404, detail="Cardápio não publicado.")
        return loja

    @router.post("/v1/cardapio/envio")
    def envio(dados: dict = Body(...), acesso=Depends(autenticar), db: Session = Depends(get_db)):
        if acesso.admin:
            raise HTTPException(status_code=403, detail="Use o token da loja para publicar o cardápio.")
        bruto = dados.get("produtos")
        if not isinstance(bruto, list) or len(bruto) > MAX_PRODUTOS:
            raise HTTPException(status_code=422, detail=f"Envie uma lista de até {MAX_PRODUTOS} produtos.")
        produtos = [p for p in (produto_limpo(i) for i in bruto) if p]
        linha = db.get(CardapioLoja, acesso.loja)
        if linha is None:
            linha = CardapioLoja(chave_loja=acesso.loja)
            db.add(linha)
        linha.nome = _txt(dados.get("loja_nome"), 80).strip()
        linha.logo = _logo(dados.get("logo"))
        linha.produtos = json.dumps(produtos, ensure_ascii=False)
        linha.atualizado_em = _txt(dados.get("enviado_em"), 19) or _agora()
        from backend import pedido_online
        cadastro = db.query(Loja).filter(Loja.chave_loja == acesso.loja).first()
        pedido = pedido_online.gravar_config(db, cadastro, dados.get("pedido"), dados.get("edicao")) \
            if cadastro is not None else {"ligado": False}
        db.commit()
        return {"produtos": len(produtos), "pedido_online": bool(pedido.get("ligado"))}

    @router.get("/v1/cardapio")
    def consultar(loja: str = Query(..., max_length=64), mesa: str | None = Query(None, max_length=4),
                  db: Session = Depends(get_db)):
        cadastro = _loja_ativa(db, loja.strip())
        linha = db.get(CardapioLoja, cadastro.chave_loja)
        if linha is None:
            raise HTTPException(status_code=404, detail="O cardápio ainda não foi publicado.")
        numero = _mesa(mesa)
        from backend import pedido_online
        grupos = agrupar(_ler_produtos(linha.produtos), agora_local())
        edicao = pedido_online._edicao_cadastrada(cadastro)
        abas = areas(grupos, edicao)
        if abas:
            grupos = cozinha_primeiro(grupos)           # lanches e porções primeiro, bebidas depois
        elif edicao == "willrestaurante":
            from src.cardapio.ordem import ordenar_grupos
            grupos = ordenar_grupos(grupos)
        return {
            "pedido": pedido_online.config_publica(db, cadastro),
            "loja": {"chave": cadastro.chave_loja, "nome": linha.nome or cadastro.nome},
            "logo": linha.logo or "",
            "mesa": numero,
            "atualizado_em": linha.atualizado_em,
            "grupos": grupos,
            "areas": abas,
        }

    def _catalogo(db: Session, cadastro) -> tuple[str, dict[str, dict]]:
        """Nome da loja e os produtos que têm código (os únicos que entram num pedido)."""
        linha = db.get(CardapioLoja, cadastro.chave_loja)
        if linha is None:
            raise HTTPException(status_code=404, detail="O cardápio ainda não foi publicado.")
        return linha.nome or cadastro.nome, {p["codigo"]: p for p in _ler_produtos(linha.produtos) if p.get("codigo")}

    from backend import pedido_online
    pedido_online.instalar(app, Loja, autenticar, _loja_ativa, _catalogo)
    app.include_router(router)
    if PASTA_WEB.is_dir():
        @app.get("/cardapio", include_in_schema=False)
        def cardapio_raiz():
            return RedirectResponse(url="/cardapio/")

        @app.get("/cardapio/", include_in_schema=False)
        def cardapio_index():
            return FileResponse(PASTA_WEB / "index.html", headers={"Cache-Control": "no-cache"})

        app.mount("/cardapio", StaticFiles(directory=str(PASTA_WEB)), name="cardapio")
    return router
