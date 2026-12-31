"""Caixas separados, cadastro igual: produto e preço mudados uma vez valendo em todos os caixas da rede.

Cada caixa vende sozinho, com o seu banco, o seu estoque e o seu turno: nenhum depende do outro estar ligado. O que junta os
caixas é a nuvem. Aqui ficam:

- espalhar: o dono (ou o fornecedor) salva um produto num caixa e pede para valer nos outros;
- diferenças e igualar: o que um caixa tem e o outro não, e o botão que copia;
- estoque somado: caixas da mesma loja física dividem a mesma prateleira, então o saldo de verdade é a soma deles.

Nada é gravado direto no caixa: tudo vira comando da retaguarda, que o caixa aplica com as regras dele. O produto é
reconhecido pelo código de barras e, sem ele, pelo nome igual. O número (código) não serve: cada caixa numera do seu jeito.
"""
from __future__ import annotations

import re
import unicodedata

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from backend import retaguarda
from backend.database import get_db

LOTE = retaguarda.LIMITE_LOTE
MAX_DIFERENCAS = 400
# O que é próprio de cada caixa e não se copia.
PROPRIOS = frozenset({"codigo", "atalho", "qt_atual", "qt_inicial", "estoque_minimo", "casco_produto_id"})
COMPARADOS = (("preco_cent", "Preço"), ("custo_medio_cent", "Custo"), ("preco_gelada_cent", "Preço gelada"),
              ("preco_atacado_cent", "Preço atacado"))


def norma(texto) -> str:
    sem = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(sem.lower().split())


def _barras(produto: dict) -> str:
    digitos = re.sub(r"\D", "", str(produto.get("cbarra") or ""))
    return digitos if len(digitos) >= 8 else ""


def _int(valor) -> int:
    try:
        return int(valor or 0)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- leitura do espelho de cada caixa
class Caixa:
    """O cadastro de produtos de um caixa, como ele mandou por último."""

    def __init__(self, db: Session, chave: str):
        self.chave = chave
        dados, self.atualizado_em = retaguarda.secao(db, chave, "cadastro:produtos")
        campos = (dados or {}).get("campos") or []
        self.tem_espelho = dados is not None
        self.produtos = [dict(zip(campos, linha)) for linha in (dados or {}).get("linhas") or []]
        self.por_id = {p.get("id"): p for p in self.produtos}
        self._por_barras, self._por_nome = {}, {}
        for p in self.produtos:                       # o ativo ganha do inativo com o mesmo código ou nome
            for mapa, chave_p in ((self._por_barras, _barras(p)), (self._por_nome, norma(p.get("nome")))):
                if chave_p and (chave_p not in mapa or (p.get("ativo") and not mapa[chave_p].get("ativo"))):
                    mapa[chave_p] = p
        esquema, _ = retaguarda.secao(db, chave, "esquema")
        self.lookups = {nome: {i: str(r) for i, r in pares} for nome, pares in ((esquema or {}).get("lookups") or {}).items()}
        entidade = next((e for e in (esquema or {}).get("entidades") or [] if e.get("chave") == "produtos"), {})
        self.campos = {c.get("nome"): c for c in entidade.get("campos") or []}
        subgrupos, _ = retaguarda.secao(db, chave, "cadastro:subgrupos")
        campos_s = (subgrupos or {}).get("campos") or []
        self.subgrupos = {s.get("id"): str(s.get("nome") or "") for s in
                          (dict(zip(campos_s, l)) for l in (subgrupos or {}).get("linhas") or [])}
        unidades, _ = retaguarda.secao(db, chave, "cadastro:unidades")
        campos_u = (unidades or {}).get("campos") or []
        self.unidades = {u.get("id"): str(u.get("abreviatura") or u.get("nome") or "") for u in
                         (dict(zip(campos_u, l)) for l in (unidades or {}).get("linhas") or [])}

    def achar(self, produto: dict) -> dict | None:
        """O mesmo produto neste caixa: pelo código de barras; senão pelo nome, se os dois não tiverem códigos diferentes."""
        barras = _barras(produto)
        if barras and barras in self._por_barras:
            return self._por_barras[barras]
        igual = self._por_nome.get(norma(produto.get("nome")))
        if igual is not None and barras and _barras(igual) and _barras(igual) != barras:
            return None                               # mesmo nome, embalagem diferente (lata e garrafa): são dois produtos
        return igual

    def grupo(self, produto: dict) -> str:
        return self.subgrupos.get(produto.get("subgrupo_id")) or "DIVERSOS"


def _reais(cent) -> str:
    cent = _int(cent)
    return f"{'-' if cent < 0 else ''}{abs(cent) // 100},{abs(cent) % 100:02d}"


def linha_para_importar(caixa: Caixa, p: dict) -> dict:
    """O produto deste caixa no formato da importação. Sem código (cada caixa numera o seu) e sem quantidade: o estoque do
    outro caixa não é mexido."""
    linha = {"nome": str(p.get("nome") or "")[:50], "preco": _reais(p.get("preco_cent")), "grupo": caixa.grupo(p),
             "unidade": caixa.unidades.get(p.get("unidade_id")) or "UN", "ativo": "S" if p.get("ativo", 1) else "N"}
    if _int(p.get("custo_medio_cent")) > 0:
        linha["custo"] = _reais(p.get("custo_medio_cent"))
    if _barras(p):
        linha["codigo_barras"] = _barras(p)
    if _int(p.get("preco_gelada_cent")) > 0:
        linha["preco_gelada"] = _reais(p.get("preco_gelada_cent"))
    try:
        atacado = float(str(p.get("atacado_qtd") or 0).replace(",", "."))
    except ValueError:
        atacado = 0
    if atacado > 0 and _int(p.get("preco_atacado_cent")) > 0:
        linha["atacado_qtd"] = f"{atacado:g}".replace(".", ",")
        linha["preco_atacado"] = _reais(p.get("preco_atacado_cent"))
    if str(p.get("ncm") or "").strip():
        linha["ncm"] = str(p["ncm"])
    return linha


# ---------------------------------------------------------------- espalhar uma alteração
def _valores_no_destino(origem: Caixa, destino: Caixa, valores: dict) -> dict:
    """Os campos alterados, com as listas (subgrupo, unidade) trocadas pelo id que elas têm no outro caixa."""
    prontos = {}
    for nome, valor in valores.items():
        if nome in PROPRIOS or (destino.campos and nome not in destino.campos):
            continue
        campo = origem.campos.get(nome) or destino.campos.get(nome) or {}
        if campo.get("lookup"):
            rotulo = norma((origem.lookups.get(campo["lookup"]) or {}).get(valor))
            valor = next((i for i, r in (destino.lookups.get(campo["lookup"]) or {}).items() if rotulo and norma(r) == rotulo), None)
            if valor is None:
                continue
        prontos[nome] = valor
    return prontos


def espalhar(db: Session, origem: str, destinos: list[str], dados: dict, autor: str, resumo: str, ao_criar=None) -> list[dict]:
    """Repete nos outros caixas o que foi salvo neste (`cadastro.salvar` de produtos). Um caixa com problema não impede os
    outros: cada um devolve a sua situação."""
    if dados.get("entidade") != "produtos" or not isinstance(dados.get("valores"), dict):
        return []
    base = Caixa(db, origem)
    antes = base.por_id.get(dados.get("id")) if dados.get("id") is not None else None
    depois = {**(antes or {}), **dados["valores"]}
    saida = []
    for chave in destinos:
        if chave == origem:
            continue
        outro = Caixa(db, chave)
        achado = outro.achar(antes) if antes else outro.achar(depois)
        try:
            if achado is not None:
                valores = _valores_no_destino(base, outro, dados["valores"])
                if not valores:
                    saida.append({"loja": chave, "situacao": "igual"})
                    continue
                corpo = {"tipo": "cadastro.salvar", "dados": {"entidade": "produtos", "id": achado["id"], "valores": valores}}
            else:
                corpo = {"tipo": "produtos.importar", "dados": {"linhas": [linha_para_importar(base, depois)],
                                                                "casar_barras": True, "modo_quantidade": "somar"}}
            comando = retaguarda.criar(db, chave, {**corpo, "resumo": f"{resumo} (de {origem})"[:200]}, autor,
                                       liberar_importacao=True)
            if ao_criar is not None:
                ao_criar(db, chave, comando)
            saida.append({"loja": chave, "situacao": "enviado" if achado is not None else "novo"})
        except HTTPException as erro:
            saida.append({"loja": chave, "situacao": "erro", "detalhe": str(erro.detail)})
    return saida


# ---------------------------------------------------------------- comparar e igualar
def diferencas(base: Caixa, outro: Caixa) -> dict:
    """O que está diferente entre dois caixas, olhando do `base`. Produto inativo dos dois lados não interessa."""
    faltam, mudam, vistos = [], [], set()
    for p in base.produtos:
        if not p.get("ativo", 1) or not p.get("venda", 1):
            continue
        igual = outro.achar(p)
        if igual is not None:
            vistos.add(igual.get("id"))
        if igual is None or not igual.get("ativo", 1):
            faltam.append({"id": p.get("id"), "nome": p.get("nome") or "", "preco_cent": _int(p.get("preco_cent"))})
            continue
        campos = [{"campo": rotulo, "aqui_cent": _int(p.get(c)), "la_cent": _int(igual.get(c))}
                  for c, rotulo in COMPARADOS if _int(p.get(c)) != _int(igual.get(c))
                  and not (c == "custo_medio_cent" and _int(p.get(c)) == 0)]      # custo vazio aqui não apaga o de lá
        if campos:
            mudam.append({"id": p.get("id"), "nome": p.get("nome") or "", "campos": campos})
    so_la = [{"id": q.get("id"), "nome": q.get("nome") or "", "preco_cent": _int(q.get("preco_cent"))}
             for q in outro.produtos if q.get("ativo", 1) and q.get("venda", 1) and q.get("id") not in vistos
             and base.achar(q) is None]
    return {"faltam": faltam[:MAX_DIFERENCAS], "mudam": mudam[:MAX_DIFERENCAS], "so_la": so_la[:MAX_DIFERENCAS],
            "total_faltam": len(faltam), "total_mudam": len(mudam), "total_so_la": len(so_la),
            "aqui_em": base.atualizado_em, "la_em": outro.atualizado_em, "sincronizado": base.tem_espelho and outro.tem_espelho}


def igualar(db: Session, base: Caixa, outro: Caixa, ids: list[int] | None, autor: str, ao_criar=None) -> dict:
    """Copia do `base` para o outro caixa os produtos que faltam e os que estão diferentes (todos, ou só os `ids`)."""
    conta = diferencas(base, outro)
    if not conta["sincronizado"]:
        raise HTTPException(status_code=409, detail="Um dos caixas ainda não mandou o cadastro. Ligue a retaguarda nele e "
                                                    "abra o programa uma vez.")
    escolhidos = {i for i in ids if type(i) is int} if ids is not None else None
    novos, valores = [], []
    for p in base.produtos:
        if not p.get("ativo", 1) or not p.get("venda", 1) or (escolhidos is not None and p.get("id") not in escolhidos):
            continue
        igual = outro.achar(p)
        if igual is None or not igual.get("ativo", 1):
            novos.append(linha_para_importar(base, p))
        elif any(_int(p.get(c)) != _int(igual.get(c)) for c, _ in COMPARADOS if c != "custo_medio_cent" or _int(p.get(c))):
            # Vai com o nome de lá: quem casa é o código de barras ou o nome, e o nome do outro caixa é escolha dele.
            valores.append({**linha_para_importar(base, p), "nome": str(igual.get("nome") or p.get("nome"))[:50],
                            "grupo": outro.grupo(igual), "unidade": outro.unidades.get(igual.get("unidade_id")) or "UN",
                            **({"codigo_barras": _barras(igual)} if _barras(igual) else {})})
    linhas = novos + valores
    if not linhas:
        return {"enviados": 0, "novos": 0, "alterados": 0}
    for i in range(0, len(linhas), LOTE):
        parte = linhas[i:i + LOTE]
        comando = retaguarda.criar(db, outro.chave, {
            "tipo": "produtos.importar", "dados": {"linhas": parte, "casar_barras": True, "modo_quantidade": "somar"},
            "resumo": f"Igualar com {base.chave}: {len(parte)} produto(s)"}, autor, liberar_importacao=True)
        if ao_criar is not None:
            ao_criar(db, outro.chave, comando)
    return {"enviados": len(linhas), "novos": len(novos), "alterados": len(valores)}


# ---------------------------------------------------------------- estoque somado dos caixas da mesma loja
def estoque_somado(caixas: list[Caixa], nomes: dict, busca: str = "", so_acabando: bool = False, limite: int = 200) -> dict:
    """Saldo de cada produto somado nos caixas dados. Compra lançada num caixa e venda feita no outro se compensam aqui."""
    juntos: dict[str, dict] = {}
    por_nome: dict[str, str] = {}
    for caixa in caixas:
        for p in caixa.produtos:
            if not p.get("ativo", 1) or not p.get("controla_estoque"):
                continue
            nome = norma(p.get("nome"))
            chave = _barras(p) or por_nome.get(nome) or nome
            por_nome.setdefault(nome, chave)
            bloco = juntos.setdefault(chave, {"nome": p.get("nome") or "", "saldo": 0.0, "minimo": 0.0, "caixas": {}})
            try:
                saldo, minimo = float(p.get("qt_atual") or 0), float(p.get("estoque_minimo") or 0)
            except (TypeError, ValueError):
                saldo, minimo = 0.0, 0.0
            bloco["saldo"] += saldo
            bloco["minimo"] = max(bloco["minimo"], minimo)
            bloco["caixas"][nomes.get(caixa.chave, caixa.chave)] = round(saldo, 3)
    termo = norma(busca)
    lista = [b for b in juntos.values() if (not termo or termo in norma(b["nome"]))]
    acabando = [b for b in lista if b["saldo"] <= max(b["minimo"], 0)]
    escolhidos = acabando if so_acabando else lista
    escolhidos.sort(key=lambda b: (b["saldo"] - b["minimo"], norma(b["nome"])))
    return {"produtos": [{**b, "saldo": round(b["saldo"], 3), "acabando": b["saldo"] <= max(b["minimo"], 0)}
                         for b in escolhidos[:limite]],
            "total": len(lista), "acabando": len(acabando),
            "atualizado_em": min((c.atualizado_em for c in caixas if c.atualizado_em), default=None)}


# ---------------------------------------------------------------- rotas do dono
def instalar(app) -> None:
    from backend.main import Loja
    from backend.painel import PainelSessao, lojas_do_dono, sessao_do_dono
    router = APIRouter()

    def da_rede(request: Request, sessao: PainelSessao = Depends(sessao_do_dono), db: Session = Depends(get_db)) -> list:
        lojas = [l for l in db.query(Loja).filter(Loja.chave_loja.in_(lojas_do_dono(request, sessao, db)))]
        if len(lojas) < 2:
            raise HTTPException(status_code=404, detail="Esta loja não tem outro caixa na rede.")
        return sorted(lojas, key=lambda l: (l.chave_loja != sessao.chave_loja, l.nome or l.chave_loja))

    def par(lojas: list, base: str, outra: str) -> tuple[str, str]:
        chaves = {l.chave_loja for l in lojas}
        if base not in chaves or outra not in chaves or base == outra:
            raise HTTPException(status_code=404, detail="Escolha dois caixas da sua rede.")
        return base, outra

    @router.get("/v1/painel/rede/caixas")
    def caixas(lojas: list = Depends(da_rede)):
        return {"caixas": [{"chave": l.chave_loja, "nome": l.nome, "loja": l.unidade or ""} for l in lojas]}

    @router.get("/v1/painel/rede/diferencas")
    def ver(base: str = Query(..., max_length=64), outra: str = Query(..., max_length=64), lojas: list = Depends(da_rede),
            db: Session = Depends(get_db)):
        a, b = par(lojas, base, outra)
        return diferencas(Caixa(db, a), Caixa(db, b))

    @router.post("/v1/painel/rede/igualar")
    def copiar(corpo: dict = Body(...), lojas: list = Depends(da_rede), db: Session = Depends(get_db)):
        a, b = par(lojas, str(corpo.get("base") or ""), str(corpo.get("outra") or ""))
        ids = corpo.get("ids")
        if ids is not None and (not isinstance(ids, list) or len(ids) > 5000):
            raise HTTPException(status_code=422, detail="Lista de produtos inválida.")
        return igualar(db, Caixa(db, a), Caixa(db, b), ids, "dono")

    @router.get("/v1/painel/rede/estoque")
    def estoque(loja: str = Query("", max_length=60), busca: str = Query("", max_length=60), acabando: int = Query(0),
                lojas: list = Depends(da_rede), db: Session = Depends(get_db)):
        """`loja`: o nome da loja física (os caixas dela). Vazio: a rede inteira."""
        do_lugar = [l for l in lojas if not loja or norma(l.unidade) == norma(loja)]
        if not do_lugar:
            raise HTTPException(status_code=404, detail="Nenhum caixa nesta loja.")
        return estoque_somado([Caixa(db, l.chave_loja) for l in do_lugar], {l.chave_loja: l.nome for l in do_lugar}, busca,
                              bool(acabando))

    app.include_router(router)


def irmas_da_loja(db: Session, chave_loja: str) -> list[str]:
    """Para o fornecedor: as outras lojas ativas da mesma rede."""
    from backend.main import Loja
    loja = db.query(Loja).filter_by(chave_loja=chave_loja).first()
    if loja is None or not loja.grupo_id:
        return []
    return [c for (c,) in db.query(Loja.chave_loja).filter(Loja.grupo_id == loja.grupo_id, Loja.ativa.is_(True),
                                                           Loja.chave_loja != chave_loja).order_by(Loja.chave_loja)]
