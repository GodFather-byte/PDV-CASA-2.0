"""Separa o dinheiro das vendas: o que é da mercadoria (para repor), taxa da maquininha, comissão, despesa da loja e lucro.

A conta fecha sempre, em centavos inteiros:

    vendeu = mercadoria + taxas + comissões + despesas + a conferir + lucro

- mercadoria: o custo congelado em cada venda (`custo_linha_cent`), menos o que voltou em devolução;
- a conferir: o que foi vendido de produto SEM custo cadastrado. Não entra no lucro: contar como lucro enganaria o dono.
  Serviço de verdade (show, entrada, gelo da casa) o dono marca como "não tem custo" e aí sim vira lucro. Custo informado
  depois da venda vale para ela também, como estimativa (`custos_conhecidos`);
- taxas: a porcentagem que o dono informou para cada forma de pagamento;
- despesas: aluguel, salário, luz... por mês, repartidas pelos dias do período que já passaram.

Só leitura das vendas que já estão na nuvem. O que o dono informa fica em `separacao_config`, uma linha por loja.
"""
from __future__ import annotations

import calendar
import json
import re
import unicodedata
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from sqlalchemy import Column, String, Text
from sqlalchemy.orm import Session

from backend.database import Base, engine, get_db

MAX_DESPESAS = 30
MAX_SERVICOS = 300
MAX_TAXA_BP = 3000                  # 30%: acima disso é engano de digitação
MAX_CENT = 1_000_000_000
MAX_CUSTOS = 500
PADRAO = {"taxas": {}, "despesas": [], "servicos": [], "custos": {}, "email": False}
NOMES = {"mercadoria": "Mercadoria", "taxas": "Taxa da maquininha", "comissoes": "Comissões", "despesas": "Despesas da loja",
         "conferir": "Falta informar o custo", "lucro": "Lucro"}


class ConfigSeparacao(Base):
    __tablename__ = "separacao_config"
    chave_loja = Column(String(64), primary_key=True)
    dados = Column(Text, nullable=False)
    atualizado_em = Column(String(19), nullable=False)


def _int(valor) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return 0


def norma(texto) -> str:
    """Nome para comparar: sem acento, sem espaço repetido, minúsculo."""
    sem = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    return " ".join(sem.lower().split())


def _parte(valor: int, bp: int) -> int:
    """`bp` centésimos de por cento de `valor`, arredondado para o centavo."""
    bruto = abs(valor) * bp
    return (1 if valor >= 0 else -1) * ((bruto + 5000) // 10000)


# ---------------------------------------------------------------- o que o dono informou
def config(db: Session, chave_loja: str) -> dict:
    linha = db.get(ConfigSeparacao, chave_loja)
    try:
        dados = json.loads(linha.dados) if linha else {}
    except ValueError:
        dados = {}
    return {**PADRAO, **{c: v for c, v in dados.items() if c in PADRAO}}


def validar(corpo: dict) -> dict:
    """Só o que a tela mandou; o que faltar fica como estava (quem chama junta com o atual)."""
    novo = {}
    if "taxas" in corpo:
        taxas = corpo["taxas"]
        if not isinstance(taxas, dict) or len(taxas) > 40:
            raise HTTPException(status_code=422, detail="Taxas inválidas.")
        novo["taxas"] = {}
        for forma, bp in taxas.items():
            if type(bp) is not int or not 0 <= bp <= MAX_TAXA_BP:
                raise HTTPException(status_code=422, detail="A taxa vai de 0 a 30%. Ex.: 3,15.")
            if bp:
                novo["taxas"][norma(forma)[:40]] = bp
    if "despesas" in corpo:
        despesas = corpo["despesas"]
        if not isinstance(despesas, list) or len(despesas) > MAX_DESPESAS:
            raise HTTPException(status_code=422, detail=f"Cadastre até {MAX_DESPESAS} despesas.")
        novo["despesas"] = []
        for d in despesas:
            nome = re.sub(r"\s+", " ", str((d or {}).get("nome") if isinstance(d, dict) else "")).strip()[:40]
            valor = d.get("valor_cent") if isinstance(d, dict) else None
            if not nome or type(valor) is not int or not 0 < valor <= MAX_CENT:
                raise HTTPException(status_code=422, detail="Cada despesa precisa de um nome e do valor por mês.")
            novo["despesas"].append({"nome": nome, "valor_cent": valor})
    if "servicos" in corpo:
        servicos = corpo["servicos"]
        if not isinstance(servicos, list) or len(servicos) > MAX_SERVICOS:
            raise HTTPException(status_code=422, detail="Itens demais na lista do que não tem custo.")
        novo["servicos"] = sorted({norma(s)[:80] for s in servicos if norma(s)})
    if "custos" in corpo:
        custos = corpo["custos"]
        if not isinstance(custos, dict) or len(custos) > MAX_CUSTOS or not all(
                type(c) is int and 0 <= c <= MAX_CENT for c in custos.values()):
            raise HTTPException(status_code=422, detail="Custo inválido.")
        novo["custos"] = {norma(n)[:80]: c for n, c in custos.items() if norma(n) and c}
    if "email" in corpo:
        novo["email"] = bool(corpo["email"])
    return novo


def salvar(db: Session, chaves: list[str], corpo: dict) -> dict:
    novo = validar(corpo if isinstance(corpo, dict) else {})
    if not novo:
        raise HTTPException(status_code=422, detail="Nada para salvar.")
    for chave in chaves:
        dados = {**config(db, chave), **novo}
        db.merge(ConfigSeparacao(chave_loja=chave, dados=json.dumps(dados, ensure_ascii=False),
                                 atualizado_em=datetime.now().strftime("%Y-%m-%d %H:%M:%S")))
    db.commit()
    return config(db, chaves[0])


# ---------------------------------------------------------------- a conta
def despesas_do_periodo(despesas: list[dict], inicio: date, fim: date, hoje: date | None = None) -> int:
    """Cada despesa do mês dividida pelos dias daquele mês e somada nos dias do período que já chegaram."""
    fim = min(fim, hoje) if hoje else fim
    mensal = sum(_int(d.get("valor_cent")) for d in despesas)
    if not mensal or fim < inicio:
        return 0
    total, dia = 0.0, inicio
    while dia <= fim:
        no_mes = calendar.monthrange(dia.year, dia.month)[1]
        ate = min(fim, dia.replace(day=no_mes))
        total += mensal * ((ate - dia).days + 1) / no_mes
        dia = ate + timedelta(days=1)
    return round(total)


def custos_conhecidos(db: Session, chave_loja: str, cfg: dict) -> dict:
    """Nome -> custo de hoje, para a venda que saiu sem custo: o do cadastro que o caixa mandou e o que o dono acabou de
    informar no painel (o caixa leva alguns instantes para devolver o cadastro novo)."""
    from backend import retaguarda
    dados, _ = retaguarda.secao(db, chave_loja, "cadastro:produtos")
    campos = (dados or {}).get("campos") or []
    conhecidos = {}
    if "nome" in campos and "custo_medio_cent" in campos:
        nome, custo = campos.index("nome"), campos.index("custo_medio_cent")
        conhecidos = {norma(l[nome]): _int(l[custo]) for l in dados.get("linhas") or [] if _int(l[custo]) > 0}
    return {**conhecidos, **{n: _int(c) for n, c in (cfg.get("custos") or {}).items() if _int(c) > 0}}


def _venda(v: dict, cfg: dict, servicos: frozenset, formas: dict, sem_custo: dict, conhecidos: dict) -> dict:
    """Uma venda fechada repartida (sem as despesas, que são do período)."""
    total = _int(v.get("total_cent"))
    mercadoria = comissoes = soma = sem = estimado = 0
    da_venda = {}
    for i in v.get("itens") or []:
        if not isinstance(i, dict) or _int(i.get("cancelado")):
            continue
        valor = _int(i.get("total_cent"))
        custo = _int(i.get("custo_linha_cent"))
        if not custo and i.get("custo_linha_cent") is None:
            custo = int(round(float(i.get("quantidade") or 0) * _int(i.get("custo_unit_cent"))))
        soma += valor
        comissoes += _int(i.get("comissao_cent"))
        if custo <= 0 and norma(i.get("nome")) in conhecidos:
            custo = int(round(float(i.get("quantidade") or 0) * conhecidos[norma(i.get("nome"))]))
            estimado += custo
        if custo > 0:
            mercadoria += custo
        elif valor > 0 and norma(i.get("nome")) not in servicos:
            sem += valor
            nome = str(i.get("nome") or "Sem nome")[:60]
            parte = da_venda.setdefault(nome, [0, 0.0, str(i.get("codigo") or "")[:20]])
            parte[0] += valor
            parte[1] += float(i.get("quantidade") or 0)
    # O desconto da venda diminui também o que está a conferir: a soma nunca passa do que o cliente pagou.
    desconto = max(_int(v.get("desconto_cent")), 0)
    if sem and soma > 0:
        sem = min(round(sem * max(soma - desconto, 0) / soma), max(total, 0))
    for nome, (valor, qtd, codigo) in da_venda.items():
        bloco = sem_custo.setdefault(nome, {"nome": nome, "codigo": codigo, "valor_cent": 0, "quantidade": 0.0})
        bloco["valor_cent"] += valor
        bloco["quantidade"] += qtd
    taxas = 0
    for p in v.get("pagamentos") or []:
        if not isinstance(p, dict):
            continue
        parte = _int(p.get("valor_cent")) - _int(p.get("troco_cent"))
        if parte <= 0:
            continue
        forma = str(p.get("tipo") or "Sem forma")[:40]
        bp = _int(cfg["taxas"].get(norma(forma)))
        taxa = _parte(parte, bp)
        taxas += taxa
        bloco = formas.setdefault(forma, {"tipo": forma, "valor_cent": 0, "taxa_bp": bp, "taxa_cent": 0})
        bloco["valor_cent"] += parte
        bloco["taxa_cent"] += taxa
    return {"vendas_cent": total, "mercadoria_cent": mercadoria, "comissoes_cent": comissoes, "taxas_cent": taxas,
            "conferir_cent": sem, "itens_cent": soma, "estimado_cent": estimado}


SOMAS = ("vendas_cent", "mercadoria_cent", "comissoes_cent", "taxas_cent", "conferir_cent", "itens_cent", "estimado_cent")


def fechar(blocos: dict) -> dict:
    """Completa com o lucro, a porcentagem de cada parte e quanto separar para repor a mercadoria."""
    vendeu = blocos["vendas_cent"]
    blocos["lucro_cent"] = (vendeu - blocos["mercadoria_cent"] - blocos["taxas_cent"] - blocos["comissoes_cent"]
                            - blocos["despesas_cent"] - blocos["conferir_cent"])
    blocos["partes"] = [{"chave": c, "nome": NOMES[c], "valor_cent": blocos[c + "_cent"],
                         "pct": round(blocos[c + "_cent"] * 100 / vendeu, 1) if vendeu > 0 else 0.0}
                        for c in NOMES if blocos[c + "_cent"] or c in ("mercadoria", "lucro")]
    itens = blocos["itens_cent"]
    blocos["cobertura_pct"] = round(100 - min(blocos["conferir_cent"], itens) * 100 / itens, 1) if itens > 0 else 100.0
    return blocos


def calcular(vendas: list[dict], cfg: dict, inicio: date | None = None, fim: date | None = None,
             devolvido: dict | None = None, hoje: date | None = None, conhecidos: dict | None = None) -> dict:
    """As vendas do período (com `status`, `total_cent`, `itens` e `pagamentos`) repartidas. Sem `inicio`, sem despesas:
    é o caso de um turno, em que a despesa do mês não faz sentido."""
    cfg = {**PADRAO, **(cfg or {})}
    servicos = frozenset(cfg["servicos"])
    formas, sem_custo, dias = {}, {}, {}
    total = dict.fromkeys(SOMAS, 0)
    for v in vendas:
        if v.get("status") != "fechada":
            continue
        partes = _venda(v, cfg, servicos, formas, sem_custo, conhecidos or {})
        dia = str(v.get("dia") or v.get("fechada_em") or "")[:10]
        do_dia = dias.setdefault(dia, dict.fromkeys(SOMAS, 0)) if dia else None
        for c in SOMAS:
            total[c] += partes[c]
            if do_dia is not None:
                do_dia[c] += partes[c]
    voltou = devolvido or {}
    total["vendas_cent"] -= _int(voltou.get("valor_cent"))
    total["mercadoria_cent"] -= _int(voltou.get("custo_cent"))
    total["despesas_cent"] = despesas_do_periodo(cfg["despesas"], inicio, fim, hoje) if inicio and fim else 0
    fechar(total)
    por_dia = []
    for dia in sorted(dias):
        bloco = dias[dia]
        try:
            quando = date.fromisoformat(dia)
            bloco["despesas_cent"] = despesas_do_periodo(cfg["despesas"], quando, quando) if inicio else 0
        except ValueError:
            bloco["despesas_cent"] = 0
        fechar(bloco)
        por_dia.append({"dia": dia, **{c: bloco[c] for c in ("vendas_cent", "mercadoria_cent", "conferir_cent", "lucro_cent")}})
    falta = sorted(sem_custo.values(), key=lambda b: -b["valor_cent"])
    return {**total, "formas": sorted(formas.values(), key=lambda f: -f["valor_cent"]),
            "sem_custo": [{**b, "quantidade": round(b["quantidade"], 3)} for b in falta[:40]], "sem_custo_total": len(falta),
            "por_dia": por_dia[-62:], "devolvido_cent": _int(voltou.get("valor_cent"))}


def somar(partes: list[dict]) -> dict:
    """A rede: cada loja com a sua configuração, somadas."""
    total = dict.fromkeys(SOMAS + ("despesas_cent",), 0)
    for p in partes:
        for c in total:
            total[c] += p[c]
    return fechar(total)


def devolvido(db: Session, chave_loja: str, inicio: date, fim: date) -> dict:
    from backend import painel_devolucoes
    r = painel_devolucoes.resumo(db, chave_loja, inicio.isoformat(), fim.isoformat())
    return {"valor_cent": r["valor_cent"], "custo_cent": r["custo_recuperado_cent"]}


def enxuta(s: dict) -> dict:
    """Para a aba Hoje e o aviso no celular: só os totais."""
    return {c: s[c] for c in ("vendas_cent", "mercadoria_cent", "taxas_cent", "comissoes_cent", "despesas_cent", "conferir_cent",
                              "lucro_cent", "partes", "cobertura_pct")}


def linhas_de_texto(s: dict) -> list[str]:
    """A separação em texto, para o e-mail do fechamento."""
    from src.core.formatacao import fmt_brl
    if s["vendas_cent"] <= 0 or not s["mercadoria_cent"]:
        return []
    largura = max(len(p["nome"]) for p in s["partes"])
    linhas = ["SEPARAÇÃO DO DINHEIRO", f"{'Vendeu'.ljust(largura)}  {fmt_brl(s['vendas_cent'])}"]
    linhas += [f"{p['nome'].ljust(largura)}  {fmt_brl(p['valor_cent'])}  ({str(p['pct']).replace('.', ',')}%)" for p in s["partes"]]
    linhas.append(f"Separe {fmt_brl(max(s['mercadoria_cent'], 0))} para repor a mercadoria.")
    if s["conferir_cent"]:
        linhas.append("O que está sem custo cadastrado não entrou no lucro. Informe o custo no painel, aba Relatórios.")
    return linhas


# ---------------------------------------------------------------- rotas
def instalar(app) -> None:
    from backend.painel import PainelSessao, lojas_do_dono, sessao_do_dono
    Base.metadata.create_all(bind=engine, tables=[ConfigSeparacao.__table__])
    router = APIRouter()

    @router.post("/v1/painel/separacao/config")
    def gravar(request: Request, corpo: dict = Body(...), sessao: PainelSessao = Depends(sessao_do_dono),
               db: Session = Depends(get_db)):
        """`todas`: na rede, as mesmas taxas, despesas e marcações valem para todas as lojas dela."""
        if sessao.grupo_id:
            raise HTTPException(status_code=422, detail="Abra uma loja para configurar a separação dela.")
        chaves = lojas_do_dono(request, sessao, db) if corpo.get("todas") else [sessao.chave_loja]
        return {"config": salvar(db, chaves, corpo), "lojas": len(chaves)}

    @router.post("/v1/painel/separacao/custo")
    def informar_custo(request: Request, corpo: dict = Body(...), sessao: PainelSessao = Depends(sessao_do_dono),
                       db: Session = Depends(get_db)):
        """O dono viu "falta informar o custo" e digitou: vale já no relatório e vai para o cadastro do caixa (e dos outros
        caixas da rede), para as próximas vendas saírem certas. `servico`: este produto não tem custo."""
        from backend import rede_produtos, retaguarda
        if sessao.grupo_id:
            raise HTTPException(status_code=422, detail="Abra uma loja para informar o custo.")
        nome = str(corpo.get("nome") or "").strip()[:80]
        chaves = lojas_do_dono(request, sessao, db)
        if not norma(nome):
            raise HTTPException(status_code=422, detail="Diga qual é o produto.")
        if corpo.get("servico"):
            for chave in chaves:
                atual = config(db, chave)
                salvar(db, [chave], {"servicos": [*atual["servicos"], nome][-MAX_SERVICOS:]})
            return {"config": config(db, sessao.chave_loja), "enviados": 0}
        custo = corpo.get("custo_cent")
        if type(custo) is not int or not 0 < custo <= MAX_CENT:
            raise HTTPException(status_code=422, detail="Digite o custo de uma unidade, como 3,50.")
        enviados = 0
        for chave in chaves:
            atual = config(db, chave)["custos"]
            atual.pop(norma(nome), None)
            salvar(db, [chave], {"custos": {**dict(list(atual.items())[-(MAX_CUSTOS - 1):]), nome: custo}})
            produto = rede_produtos.Caixa(db, chave).achar({"nome": nome})
            if produto is None:
                continue
            try:
                retaguarda.criar(db, chave, {"tipo": "cadastro.salvar", "resumo": f"Custo de {nome[:60]}", "dados": {
                    "entidade": "produtos", "id": produto["id"], "valores": {"custo_medio_cent": custo}}}, "dono")
                enviados += 1
            except HTTPException:                    # caixa sem a retaguarda ligada: o relatório já usa o custo daqui
                continue
        return {"config": config(db, sessao.chave_loja), "enviados": enviados}

    app.include_router(router)
