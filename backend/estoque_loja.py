"""O estoque no celular do dono: o que contar, o que vai faltar, o que comprar e a compra que entra pelo QR do cupom.

O caixa faz as contas dele e manda a seção `estoque` do espelho (`EstoqueInteligente.para_a_nuvem`). Aqui a nuvem soma os caixas
da mesma loja física, que dividem a prateleira: cada um só baixa o que ele vende, então o saldo de verdade é a soma, e a venda
esperada também. As fórmulas são as mesmas do caixa (`src/core/estoque_inteligente.py`).

Nada muda direto no caixa: contagem e compra viram comando da retaguarda, conferido de novo por ele.
"""
from __future__ import annotations

import json
import math
import re
import time
from datetime import datetime, timedelta
from typing import NamedTuple

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import Column, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Session

from backend.database import Base, get_db, soltar
from src.core import cupom_fiscal, nomes_parecidos
from src.core import estoque_inteligente as ei
from src.core.erros import ErroNegocio

DIAS_PARADO = 3                     # caixa que não manda notícia há mais que isto fica fora da soma: o saldo dele é velho
LIMITE_ITENS = 250
RECUSA_DURA_SEG = 30 * 60
NAO_LANCAR = 0                      # produto_id de um item que a loja disse que não é mercadoria (detergente, sacola)


class CompraVinculo(Base):
    """O que a loja já respondeu sobre um item de um fornecedor: na próxima compra ele vem marcado sozinho."""
    __tablename__ = "compra_vinculos"
    __table_args__ = (UniqueConstraint("chave_loja", "cnpj", "item", name="uq_compra_vinculo"),)
    id = Column(Integer, primary_key=True)
    chave_loja = Column(String, index=True, nullable=False)
    cnpj = Column(String, nullable=False, default="")
    item = Column(String, nullable=False)           # o código do fornecedor; sem código, o nome
    produto_id = Column(Integer, nullable=False)
    fator = Column(Float, nullable=False, default=1)
    atualizado_em = Column(String, nullable=False)


class CompraLancada(Base):
    """Cupom que já virou entrada, para avisar antes de conferir tudo de novo. O caixa também recusa a chave repetida."""
    __tablename__ = "compras_lancadas"
    __table_args__ = (UniqueConstraint("chave_loja", "chave", name="uq_compra_lancada"),)
    id = Column(Integer, primary_key=True)
    chave_loja = Column(String, index=True, nullable=False)
    chave = Column(String, nullable=False)
    comando_id = Column(Integer, nullable=False)
    criado_em = Column(String, nullable=False)


def _agora() -> datetime:
    return datetime.now()


def _texto(momento: datetime) -> str:
    return momento.strftime("%Y-%m-%d %H:%M:%S")


def _num(valor) -> float:
    try:
        return float(valor or 0)
    except (TypeError, ValueError):
        return 0.0


def _int(valor) -> int:
    return int(_num(valor))


# ---------------------------------------------------------------- leitura do espelho
class Foto:
    """O cadastro de produtos e as contas do estoque de um caixa, como ele mandou por último."""

    def __init__(self, db: Session, chave: str, nome: str = ""):
        from backend import retaguarda
        from backend.rede_produtos import _barras, norma
        self.chave, self.nome = chave, nome or chave
        cadastro, self.produtos_em = retaguarda.secao(db, chave, "cadastro:produtos")
        self.contas, self.contas_em = retaguarda.secao(db, chave, "estoque")
        campos = (cadastro or {}).get("campos") or []
        self.produtos = {p.get("id"): p for p in (dict(zip(campos, l)) for l in (cadastro or {}).get("linhas") or [])}
        self.contas = self.contas if isinstance(self.contas, dict) else {}
        bloco = self.contas.get("produtos") or {}
        self.linhas = {l[0]: dict(zip(bloco.get("campos") or [], l)) for l in bloco.get("linhas") or [] if l}
        # O dia da loja agora: o caixa que mandou as contas ontem à noite ainda não sabe que o dia virou.
        self.hoje = str(self.contas.get("hoje") or "")
        self.dia = max(self.hoje, (_agora() - timedelta(hours=min(_int(self.contas.get("virada")), 23))).strftime("%Y-%m-%d"))
        self.atraso = ei.entre(self.hoje, self.dia) if self.hoje else 0          # dias que se passaram desde as contas
        pesos = self.contas.get("pesos") or []
        self.pesos = tuple(_num(p) for p in pesos) if len(pesos) == 7 else (1.0,) * 7
        self._por_barras, self._por_nome = {}, {}
        for p in self.ativos():
            self._por_barras.setdefault(_barras(p), p)
            self._por_nome.setdefault(norma(p.get("nome")), p)
        self._por_barras.pop("", None)
        self._barras, self._norma = _barras, norma

    def ativos(self) -> list[dict]:
        return [p for p in self.produtos.values() if p.get("ativo", 1)]

    def recente(self, agora: datetime) -> bool:
        return bool(self.contas) and str(self.contas_em or "") >= _texto(agora - timedelta(days=DIAS_PARADO))

    def achar(self, produto: dict) -> dict | None:
        """O mesmo produto neste caixa, pelo código de barras ou pelo nome igual."""
        barras = self._barras(produto)
        igual = self._por_barras.get(barras) if barras else None
        if igual is not None:
            return igual
        igual = self._por_nome.get(self._norma(produto.get("nome")))
        return None if igual is not None and barras and self._barras(igual) not in ("", barras) else igual

    def vendedor(self, produto_id: int) -> ei.Vendedor:
        l = self.linhas.get(produto_id) or {}
        return ei.Vendedor(ei.Ritmo(_num(l.get("media")), _num(l.get("variancia")), 0), self.pesos,
                           _num(l.get("vendido_hoje")) if self.hoje == self.dia else 0.0)


def mesmo_lugar(db: Session, chave: str) -> list:
    """Os outros caixas ativos do mesmo endereço. Vale pelo endereço, não por quem entrou: a prateleira é uma só, e contar ou ver só a
    parte de um caixa daria número errado também para o gerente que tem o acesso de uma loja."""
    from backend.main import Loja
    from backend.rede_produtos import norma
    esta = db.query(Loja).filter_by(chave_loja=chave).first()
    if esta is None or not esta.grupo_id or not norma(esta.unidade):
        return []
    return [l for l in db.query(Loja).filter(Loja.grupo_id == esta.grupo_id, Loja.ativa.is_(True), Loja.chave_loja != chave)
            .order_by(Loja.chave_loja) if norma(l.unidade) == norma(esta.unidade)]


def fotos_da_loja(db: Session, chave: str) -> tuple[Foto, list[Foto], list[dict]]:
    """(este caixa, os outros do mesmo endereço que estão em dia, os que ficaram de fora com a data da última notícia)."""
    from backend.main import Loja
    esta = db.query(Loja).filter_by(chave_loja=chave).first()
    principal = Foto(db, chave, esta.nome if esta else "")
    juntos, fora = [], []
    for loja in mesmo_lugar(db, chave):
        foto = Foto(db, loja.chave_loja, loja.nome)
        if foto.recente(_agora()):
            juntos.append(foto)
        else:
            fora.append({"nome": loja.nome, "desde": foto.contas_em or foto.produtos_em})
    return principal, juntos, fora


def vizinhos(db: Session, chave: str) -> list[str]:
    """Os nomes dos outros caixas da mesma prateleira que estão em dia, para o caixa saber que sozinho ele só vê uma parte."""
    from backend.retaguarda import RetaguardaEspelho
    nomes = {l.chave_loja: l.nome or l.chave_loja for l in mesmo_lugar(db, chave)}
    if not nomes:
        return []
    desde = _texto(_agora() - timedelta(days=DIAS_PARADO))
    return sorted(nomes[c] for (c,) in db.query(RetaguardaEspelho.chave_loja).filter(
        RetaguardaEspelho.chave_loja.in_(list(nomes)), RetaguardaEspelho.secao == "estoque", RetaguardaEspelho.atualizado_em >= desde))


class Conta(NamedTuple):
    item: ei.Item
    situacao: ei.Situacao
    fracao: bool

    @property
    def motivo(self) -> tuple[str, int] | None:
        return ei.por_que_contar(self.situacao)


def contas(principal: Foto, juntos: list[Foto]) -> list[Conta]:
    """Os produtos deste caixa com o saldo e a venda dos outros caixas da loja somados. Sozinho, vale o que o caixa disse do saldo;
    somado, a dúvida é refeita: a compra entra num caixa e o outro só vende, então um fica negativo sem nada estar errado."""
    brutas = []
    for p in principal.ativos():
        if not p.get("controla_estoque") or not ei.tem_prateleira(str(p.get("nome") or "")):
            continue
        partes = [(principal, p)]
        for outro in juntos:
            la = outro.achar(p)
            if la is not None and la.get("controla_estoque"):
                partes.append((outro, la))
        brutas.append((p, partes, [(f, f.linhas[q["id"]]) for f, q in partes if q["id"] in f.linhas]))
    classes = ei.classes_abc({p["id"]: sum(_int(l.get("valor_dia_cent")) for _, l in linhas) for p, _, linhas in brutas})
    saida = []
    for p, partes, linhas in brutas:
        conta = principal.linhas.get(p["id"]) or {}
        saldo = round(sum(_num(q.get("qt_atual")) for _, q in partes), 3)
        sem_contar = [None if l.get("sem_contar") is None else _int(l["sem_contar"]) + f.atraso for f, l in linhas]
        vendem = [l for _, l in linhas if _num(l.get("media")) > 0]
        parado = min((_int(l.get("parado")) for l in vendem), default=0)
        s = ei.Situacao(
            saldo, sum(_num(l.get("media")) for l in vendem), sum(_int(l.get("valor_dia_cent")) for _, l in linhas), classes[p["id"]],
            None if not sem_contar or None in sem_contar else max(sem_contar), round(sum(_num(l.get("diferenca")) for _, l in linhas), 3),
            parado, math.prod(_num(l.get("acaso", 1)) for l in vendem) if parado else 1.0, any(l.get("entrou") for _, l in linhas))
        motivo = ei.por_que_contar(s)
        duvidoso = motivo is not None and motivo[0] in ei.SALDO_ERRADO if juntos else bool(conta.get("duvidoso")) or saldo < 0
        saida.append(Conta(ei.Item(
            p["id"], str(p.get("nome") or ""), saldo, [f.vendedor(q["id"]) for f, q in partes], "UN", str(p.get("codigo") or ""),
            _num(p.get("estoque_minimo")), _int(p.get("custo_medio_cent")) or _int(p.get("ult_preco_cent")), s.valor_dia, duvidoso,
            _num(conta.get("a_caminho")), str(conta.get("fardo") or ""), _int(conta.get("por_fardo")), None,
            str(conta.get("fornecedor") or "")), s, bool(conta.get("fracao"))))
    return saida


def itens(principal: Foto, juntos: list[Foto]) -> list[ei.Item]:
    return [c.item for c in contas(principal, juntos)]


def contar_hoje(principal: Foto, juntos: list[Foto], lista: list[Conta]) -> list[dict]:
    """A lista de contagem do dia. De um caixa só, é a que ele montou. De dois na mesma prateleira, sai daqui com o saldo somado."""
    if not juntos:
        return [{"produto_id": c.get("id"), "nome": (principal.produtos.get(c.get("id")) or {}).get("nome") or "produto",
                 "motivo": str(c.get("motivo") or ""), "situacao": c.get("situacao"), "fracao": bool(c.get("fracao"))}
                for c in principal.contas.get("contar") or [] if isinstance(c, dict)]
    feitas = [c for c in lista if c.situacao.dias_sem_contar == 0]
    maior = max((c.situacao.valor_dia for c in lista), default=0)
    fila = sorted((c for c in lista if c.motivo is not None),
                  key=lambda c: (-c.motivo[1] * ei.importancia(c.situacao.valor_dia, maior), c.item.nome))
    faltam = fila[:max(_int(principal.contas.get("quantas")) - len(feitas), 0)]
    return [{"produto_id": c.item.produto_id, "nome": c.item.nome, "motivo": ei.explicar(c.motivo[0], c.situacao) if c in faltam else "",
             "situacao": "pendente" if c in faltam else "contado", "fracao": c.fracao} for c in feitas + faltam]


def dinheiro(principal: Foto, juntos: list[Foto]) -> dict:
    """O que o estoque custou no mês. Com dois caixas na prateleira: a diferença da contagem é a soma das partes, produto parado é o
    que não sai em nenhum, e a venda perdida por falta fica de fora, porque um caixa zerado não quer dizer prateleira vazia."""
    somas: dict[str, dict[int, list[float]]] = {}
    for foto in [principal, *juntos]:
        de_la = {} if foto is principal else {la["id"]: p["id"] for p in principal.ativos() if (la := foto.achar(p)) is not None}
        for bloco, linhas in (foto.contas.get("dinheiro") or {}).items():
            for l in linhas if isinstance(linhas, list) else []:
                ident = l[0] if foto is principal else de_la.get(l[0])
                if ident is not None:
                    soma = somas.setdefault(bloco, {}).setdefault(ident, [0, 0.0])
                    soma[0] += _int(l[1])
                    soma[1] += _num(l[2])
    custo = {i: _num(p.get("custo_medio_cent")) or _num(p.get("ult_preco_cent")) for i, p in principal.produtos.items()}
    # Somando, quem se anula são as unidades: cada caixa pode ter um custo diferente para o mesmo produto.
    sumiu = {i: [round(-q * custo.get(i, 0)) if juntos else -v, -q] for i, (v, q) in somas.pop("contagens", {}).items() if q < 0}
    blocos = {"faltas": somas.get("faltas", {}), "sumiu": sumiu, "perdas": somas.get("perdas", {}), "parados": somas.get("parados", {})}
    if juntos:
        blocos.pop("faltas")
        vendem = {c.item.produto_id for c in contas(principal, juntos) if c.situacao.media > 0}
        blocos["parados"] = {i: v for i, v in blocos["parados"].items() if i not in vendem}
    nome = {i: str(p.get("nome") or "") for i, p in principal.produtos.items()}
    return {"dias": _int((principal.contas.get("dinheiro") or {}).get("dias")) or 30, **{
        bloco: {"total_cent": sum(v for v, _ in linhas.values()), "maiores": [
            {"nome": nome.get(i, "produto"), "valor_cent": v, "quanto": round(q, 1)}
            for i, (v, q) in sorted(linhas.items(), key=lambda par: -par[1][0])[:6]]} for bloco, linhas in blocos.items()}}


def quadro(db: Session, chave: str) -> dict:
    """A página inicial do estoque: a nota, a lista de hoje, o que falta, o dinheiro e o que consertar."""
    principal, juntos, fora = fotos_da_loja(db, chave)
    if not principal.contas:
        return {"pronto": False}
    lista = contas(principal, juntos)
    hoje = principal.dia
    compra = ei.montar_compra([c.item for c in lista], hoje)
    # Somando dois caixas, saldo negativo e produto sem entrada já foram julgados pela soma: a lista de um só assustaria à toa.
    raio_x = [a for a in principal.contas.get("raio_x") or [] if not juntos or a.get("chave") not in ("negativos", "nunca_entrou")]
    return {"pronto": True, "atualizado_em": principal.contas_em, "hoje": hoje,
            "conferido": ei.conferido(c.situacao for c in lista) if juntos else _int(principal.contas.get("conferido")),
            "contar": contar_hoje(principal, juntos, lista), "contar_de_hoje": bool(juntos) or principal.hoje == hoje,
            "faltar": ei.vai_faltar([c.item for c in lista], hoje), "comprar_cent": compra["certo_cent"],
            "comprar_duvidosos": compra["duvidosos"], "dinheiro": dinheiro(principal, juntos), "raio_x": raio_x,
            "caixas": [principal.nome, *(f.nome for f in juntos)], "fora": fora}


def lista_de_compra(db: Session, chave: str, **opcoes) -> dict:
    principal, juntos, _ = fotos_da_loja(db, chave)
    if not principal.contas:
        raise HTTPException(status_code=409, detail="O caixa desta loja ainda não manda as contas do estoque. Atualize o programa "
                                                    "da loja e abra o caixa uma vez.")
    try:
        return {**ei.montar_compra(itens(principal, juntos), principal.dia, **opcoes), "loja": principal.nome}
    except ErroNegocio as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from None


def acabando(db: Session, chave: str, ate: int = 1) -> list[str]:
    """Os que mais vendem, têm saldo confiável e acabam até `ate` dias (1 = amanhã): vira aviso no celular. Quem já está em zero
    não entra, senão o mesmo aviso voltaria todo dia."""
    principal, juntos, _ = fotos_da_loja(db, chave)
    if not principal.recente(_agora()):
        return []
    lista = itens(principal, juntos)
    classes = ei.classes_abc({i.produto_id: i.valor_dia_cent for i in lista})
    return [f["nome"] for f in ei.vai_faltar(lista, principal.dia, ate)
            if not f["duvidoso"] and f["saldo"] > 0 and f["acaba"] is not None and f["acaba"] <= ate
            and classes.get(f["produto_id"]) in ("A", "B")]


def para_a_ia(db: Session, chave: str, ver: str, dias=7, orcamento_cent=None, movimento=1) -> dict:
    """As mesmas contas em poucas linhas, para o copiloto responder "o que eu compro com R$ 2.000?"."""
    from backend.copiloto_caixa import reais
    principal, juntos, fora = fotos_da_loja(db, chave)
    if not principal.contas:
        return {"erro": "O caixa desta loja ainda não manda as contas do estoque: o programa precisa atualizar, ou nenhum produto "
                        "está com \"Controla estoque\" marcado."}
    feitas = contas(principal, juntos)
    lista, hoje, n = [c.item for c in feitas], principal.dia, ei.qtd
    saida = {"calculado_em": principal.contas_em,
             "saldo_conferido_pct": ei.conferido(c.situacao for c in feitas) if juntos else _int(principal.contas.get("conferido")),
             "caixas_somados": [principal.nome, *(f.nome for f in juntos)]}
    if fora:
        saida["fora_da_soma"] = [f"{f['nome']}, sem notícia desde {f['desde'] or 'nunca'}" for f in fora]
    dias = min(max(_int(dias) or 7, 1), 60)
    movimento = min(max(_num(movimento) or 1, 0.2), 5)
    if ver == "comprar":
        r = ei.montar_compra(lista, hoje, dias=dias, movimento=movimento, orcamento_cent=_int(orcamento_cent) or None)
        certos = [i for i in r["itens"] if not i["duvidoso"]]
        return {**saida, "dias_cobertos": r["dias"], "dias_pedidos": r["pedidos"], "total": reais(r["certo_cent"]),
                "comprar": [{"produto_id": i["produto_id"], "nome": i["nome"], "tem": n(i["saldo"]), "deve_vender": n(i["previsto"]),
                             "comprar": n(i["comprar"]) + (f" ({i['fardos']} x {i['fardo']})" if i["fardos"] else ""),
                             "custo": reais(i["total_cent"]) if i["total_cent"] else "sem custo cadastrado",
                             **({"fornecedor": i["fornecedor"]} if i["fornecedor"] else {})} for i in certos[:60]],
                "contar_antes_porque_o_saldo_esta_errado": [i["nome"] for i in r["itens"] if i["duvidoso"]][:40],
                "itens_fora_da_lista": max(len(certos) - 60, 0)}
    if ver == "contar":
        return {**saida, "contar_hoje": [{c: linha[c] for c in ("nome", "motivo", "situacao")} for linha in contar_hoje(principal, juntos, feitas)]}
    if ver == "dinheiro":
        d = dinheiro(principal, juntos)
        nomes = {"faltas": "deixou_de_vender_por_falta", "sumiu": "sumiu_entre_contagens", "perdas": "perda_lancada",
                 "parados": "parado_na_prateleira"}
        return {**saida, "dias": d["dias"], **{nome: {"total": reais(d[c]["total_cent"]), "maiores": [
            f"{m['nome']}: {reais(m['valor_cent'])}" for m in d[c]["maiores"]]} for c, nome in nomes.items() if c in d}}
    faltar = ei.vai_faltar(lista, hoje, dias, movimento)
    certos = [f for f in faltar if not f["duvidoso"]]
    return {**saida, "vai_faltar": [{"produto_id": f["produto_id"], "nome": f["nome"], "tem": n(f["saldo"]),
                                     "sai_por_dia": n(round(f["media"], 1)), "quando": ", ".join(filter(None, (f["quando"], f["talvez"])))}
                                    for f in certos[:60]],
            "saldo_errado_contar_antes": [f["nome"] for f in faltar if f["duvidoso"]][:40]}


# ---------------------------------------------------------------- contagem pelo celular
def produtos_da_contagem(db: Session, chave: str) -> dict:
    """A lista da contagem com a câmera. Com dois caixas na prateleira, o saldo que se compara é a soma."""
    from backend import retaguarda
    resposta = retaguarda.produtos_para_contagem(db, chave)
    if mesmo_lugar(db, chave):
        principal, juntos, _ = fotos_da_loja(db, chave)
        saldos = {c.item.produto_id: c.item.saldo for c in contas(principal, juntos)} if juntos else {}
        for p in resposta["produtos"]:
            p["estoque"] = saldos.get(p["id"], p["estoque"])
    return resposta


def contar(db: Session, chave: str, corpo: dict, autor: str, ao_criar=None) -> dict:
    """Cada produto contado vira um movimento de contagem, com a hora em que a prateleira foi olhada. Loja com dois caixas na
    mesma prateleira: o total contado é dividido entre eles pelo quanto cada um vende, e a soma continua certa."""
    from backend import retaguarda
    pedidos = corpo.get("itens")
    if not isinstance(pedidos, list) or not 0 < len(pedidos) <= retaguarda.LIMITE_CONTAGEM:
        raise HTTPException(status_code=422, detail=f"Envie de 1 a {retaguarda.LIMITE_CONTAGEM} produtos contados por vez.")
    descricao = (re.sub(r"\s+", " ", str(corpo.get("descricao") or "")).strip() or "Contagem pelo celular")[:80]
    vistos, prontos, agora = set(), [], _agora()
    for item in pedidos:
        produto, quantidade = (item.get("produto_id"), item.get("quantidade")) if isinstance(item, dict) else (None, None)
        atras = (item.get("ha_segundos") or 0) if isinstance(item, dict) else 0
        if (isinstance(produto, bool) or not isinstance(produto, int) or produto in vistos or isinstance(quantidade, bool)
                or not isinstance(quantidade, (int, float)) or not 0 <= quantidade <= 1_000_000
                or isinstance(atras, bool) or not isinstance(atras, (int, float)) or not 0 <= atras <= 24 * 3600):
            raise HTTPException(status_code=422, detail="Contagem inválida: confira os produtos e as quantidades.")
        vistos.add(produto)
        prontos.append((produto, quantidade, str(item.get("nome") or ""), _texto(agora - timedelta(seconds=atras))))
    principal, juntos, _ = fotos_da_loja(db, chave)
    fila: dict[str, list[dict]] = {}
    for produto, quantidade, nome, contado_em in prontos:
        p = principal.produtos.get(produto) or {}
        nome = re.sub(r"\s+", " ", str(p.get("nome") or nome or f"produto {produto}"))[:60]
        for loja, pid, parte in dividir(principal, juntos, produto, quantidade):
            resumo = f"Contagem: {nome} = {quantidade:g}" + (f" (parte deste caixa: {parte:g})" if parte != quantidade else "")
            fila.setdefault(loja, []).append({
                "tipo": "estoque.movimento", "resumo": resumo,
                "dados": {"produto_id": pid, "tipo": "contagem", "quantidade": parte, "descricao": descricao,
                          "contado_em": contado_em}})
    for loja, comandos in fila.items():
        if retaguarda.pendentes(db, loja) + len(comandos) > retaguarda.LIMITE_PENDENTES:
            raise HTTPException(status_code=409, detail="Há alterações demais esperando o caixa. Aguarde a loja aplicar as que já "
                                                        "estão na fila e envie a contagem de novo.")
    for loja, comandos in fila.items():
        ultimo = None
        for comando in comandos:
            ultimo = retaguarda.criar(db, loja, comando, autor)
        if ao_criar is not None:
            ao_criar(db, loja, ultimo)
    return {"enviados": len(prontos), "caixas": len(fila)}


def dividir(principal: Foto, juntos: list[Foto], produto_id: int, quantidade: float) -> list[tuple[str, int, float]]:
    """[(caixa, produto, parte)]: a soma das partes é o que foi contado."""
    donos = [(principal.chave, produto_id, principal.vendedor(produto_id).ritmo.media)]
    p = principal.produtos.get(produto_id)
    for outro in juntos if p is not None else []:
        la = outro.achar(p)
        if la is not None and la.get("controla_estoque"):
            donos.append((outro.chave, la["id"], outro.vendedor(la["id"]).ritmo.media))
    total = sum(media for *_, media in donos)
    if len(donos) == 1 or total <= 0:
        return [(loja, pid, float(quantidade) if n == 0 else 0.0) for n, (loja, pid, _) in enumerate(donos)]
    inteiro = float(quantidade).is_integer()
    partes = [float(int(quantidade * media / total)) if inteiro else round(quantidade * media / total, 3) for *_, media in donos]
    partes[max(range(len(donos)), key=lambda n: donos[n][2])] += round(quantidade - sum(partes), 3)      # a sobra fica com quem vende mais
    return [(loja, pid, round(parte, 3)) for (loja, pid, _), parte in zip(donos, partes)]


# ---------------------------------------------------------------- compra
def _mercadorias(db: Session, chave: str) -> dict[int, dict]:
    """O que pode receber uma compra: fora dose, combo, cobrança (taxa, adicional) e o que é montado com outros produtos."""
    from backend import retaguarda
    foto = Foto(db, chave)
    combos, _ = retaguarda.secao(db, chave, "combos")
    montados = {c.get("id") for c in (combos or {}).get("linhas") or [] if isinstance(c, dict)}
    return {i: p for i, p in foto.produtos.items()
            if p.get("ativo", 1) and i not in montados and ei.tem_prateleira(str(p.get("nome") or ""))}


def _chave_do_item(item: dict) -> str:
    """O código do fornecedor; a nota lida por foto pode vir sem código, e aí vale o nome."""
    return (re.sub(r"[^\w.-]", "", str(item.get("codigo") or "")) or " ".join(nomes_parecidos.sem_acento(item.get("nome")).split()))[:50]


def casar(db: Session, chave: str, compra: dict, irmas: list[str] = ()) -> dict:
    """Põe em cada item o produto da loja: o que ela já respondeu antes, o código de barras ou o nome parecido. Palpite fica para a
    pessoa confirmar; só vem marcado o que tem certeza."""
    produtos = _mercadorias(db, chave)
    if not produtos:
        raise HTTPException(status_code=409, detail="A loja ainda não enviou o cadastro de produtos.")
    por_barras = {re.sub(r"\D", "", str(p.get("cbarra") or "")).lstrip("0"): i for i, p in produtos.items() if p.get("cbarra")}
    # Produto do cadastro que já é a caixa fechada ("CERVEJA C/ 15") perde para a unidade quando os dois se parecem.
    nomes = {i: str(p.get("nome") or "") for i, p in produtos.items()}
    fechados = {i for i, n in nomes.items() if cupom_fiscal.unidades_na_embalagem(n) > 1}
    lembrados = {v.item: v for v in db.query(CompraVinculo).filter_by(chave_loja=chave, cnpj=compra.get("cnpj") or "")}
    for item in compra["itens"]:
        item["fator"] = cupom_fiscal.unidades_na_embalagem(item["nome"], item["unidade"])
        item["perguntar_fator"] = item["fator"] == 1 and cupom_fiscal.vem_fechado(item["unidade"])
        item.update(produto_id=None, certeza="", nao_lancar=False)
        candidatos = sorted(((i, nota * (0.8 if i in fechados else 1)) for i, nota in
                             nomes_parecidos.candidatos(item["nome"], nomes, 12)), key=lambda c: -c[1])[:5]
        lembrado = lembrados.get(_chave_do_item(item))
        barras = str(item.get("codigo") or "").lstrip("0")
        if lembrado is not None and (lembrado.produto_id == NAO_LANCAR or lembrado.produto_id in produtos):
            item["certeza"] = "lembrado"
            item["nao_lancar"] = lembrado.produto_id == NAO_LANCAR
            item["produto_id"] = lembrado.produto_id or None
            item["fator"], item["perguntar_fator"] = lembrado.fator or 1, False
        elif len(barras) >= 8 and barras in por_barras:
            item["produto_id"], item["certeza"] = por_barras[barras], "barras"
        elif candidatos and candidatos[0][1] >= nomes_parecidos.CERTEZA:
            item["produto_id"], item["certeza"] = candidatos[0][0], "nome"
        item["sugestoes"] = [{"id": i, "nome": nomes[i]} for i, _ in candidatos]
    aqui = _deste_lugar(db, chave)
    onde = {c for (c,) in db.query(CompraLancada.chave_loja).filter(
        CompraLancada.chave == compra["chave"], CompraLancada.chave_loja.in_([*aqui, *irmas]))} if compra.get("chave") else set()
    compra["ja_lancada"] = bool(onde & aqui)
    # Em outra loja da rede só avisa: dá para dividir uma compra entre duas lojas marcando o que não é desta.
    compra["lancada_em"] = [] if compra["ja_lancada"] or not onde else _nomes(db, onde)
    return compra


def _deste_lugar(db: Session, chave: str) -> set[str]:
    """Este caixa e os outros da mesma prateleira: o cupom que um deles lançou já entrou para todos."""
    return {chave, *(l.chave_loja for l in mesmo_lugar(db, chave))}


def _nomes(db: Session, chaves) -> list[str]:
    from backend.main import Loja
    return [l.nome or l.chave_loja for l in db.query(Loja).filter(Loja.chave_loja.in_(list(chaves))).order_by(Loja.nome)]


_recusada_ate = 0.0                 # relógio monotônico: a Fazenda recusou a nuvem há pouco, então o caixa pergunta direto


def ler_cupom(db: Session, chave: str, corpo: dict, autor: str, irmas: list[str] = ()) -> dict:
    """A compra do cupom, ou {"pelo_caixa": pedido} quando a Fazenda não atende a nuvem e o caixa da loja foi perguntar."""
    global _recusada_ate
    try:
        codigo = cupom_fiscal.ler_codigo(str(corpo.get("codigo") or "")[:600])
        if time.monotonic() < _recusada_ate and (pedido := _pedir_ao_caixa(db, chave, codigo, autor)):
            return {"pelo_caixa": pedido}
        soltar(db)                                       # a Fazenda pode demorar: a conexão não espera por ela
        compra = cupom_fiscal.consultar(codigo)
        _recusada_ate = 0.0
    except cupom_fiscal.CupomForaDoAr as erro:
        if erro.recusou:
            _recusada_ate = time.monotonic() + RECUSA_DURA_SEG
            if pedido := _pedir_ao_caixa(db, chave, codigo, autor):
                return {"pelo_caixa": pedido}
        raise HTTPException(status_code=502, detail=str(erro)) from None
    except ErroNegocio as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from None
    return casar(db, chave, compra, irmas)


def _pedir_ao_caixa(db: Session, chave: str, codigo: str, autor: str) -> int | None:
    from backend import caixa_ao_vivo, retaguarda
    esquema, _ = retaguarda.secao(db, chave, "esquema")
    if not (esquema or {}).get("cupom"):
        return None
    return retaguarda.criar(db, chave, {"tipo": caixa_ao_vivo.TIPO_CUPOM, "dados": {"codigo": codigo}, "resumo": "Ler cupom de compra"},
                            autor).id


def cupom_do_caixa(db: Session, chave: str, ident: int, irmas: list[str] = ()) -> dict:
    """A resposta do caixa: {"esperando": True} enquanto não chega. Sai do banco no dia seguinte (`caixa_ao_vivo.vencer`)."""
    from backend import caixa_ao_vivo, retaguarda
    c = db.query(retaguarda.RetaguardaComando).filter_by(id=ident, chave_loja=chave, tipo=caixa_ao_vivo.TIPO_CUPOM).first()
    if c is None:
        raise HTTPException(status_code=404, detail="O caixa não respondeu a tempo. Leia o cupom de novo ou mande a foto da nota.")
    if c.situacao == "pendente":
        return {"esperando": True}
    try:
        compra = json.loads(retaguarda._ler_json(c.resultado)) if c.situacao == "aplicado" and c.resultado else None
    except (TypeError, ValueError):
        compra = None
    if not isinstance(compra, dict) or not isinstance(compra.get("itens"), list) or not compra["itens"]:
        raise HTTPException(status_code=502, detail=c.detalhe or "O caixa não conseguiu ler este cupom. Mande a foto da nota.")
    return casar(db, chave, compra, irmas)


def ler_foto(db: Session, chave: str, corpo: dict) -> dict:
    from backend import ia
    return casar(db, chave, ia.ler_nota(db, chave, corpo))


def validar_compra(dados: dict) -> dict:
    """Só o que o caixa espera, com os limites dele. Vale para qualquer caminho que crie o comando."""
    lista = dados.get("itens")
    if not isinstance(lista, list) or not 0 < len(lista) <= LIMITE_ITENS:
        raise HTTPException(status_code=422, detail=f"A compra precisa ter de 1 a {LIMITE_ITENS} itens.")
    data = str(dados.get("data") or "")[:10]
    if data and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", data):
        raise HTTPException(status_code=422, detail="Data da compra inválida.")
    chave = re.sub(r"\D", "", str(dados.get("chave") or ""))
    if chave and len(chave) != 44:
        raise HTTPException(status_code=422, detail="Chave do cupom inválida.")
    itens_limpos = []
    for n, i in enumerate(lista, start=1):
        i = i if isinstance(i, dict) else {}
        quantidade, fator, total = i.get("quantidade"), i.get("fator", 1), i.get("total_cent")
        preco, produto = i.get("preco_cent") or 0, i.get("produto_id")
        nome = re.sub(r"\s+", " ", str(i.get("nome") or "")).strip()[:50]
        numeros = all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (quantidade, fator))
        inteiros = all(isinstance(v, int) and not isinstance(v, bool) for v in (total, preco))
        if (not numeros or not inteiros or not 0 < quantidade <= 100_000 or not 0 < fator <= 1000 or not 0 <= total <= 100_000_000
                or not 0 <= preco <= 100_000_000 or (produto is None and not nome)
                or (produto is not None and (isinstance(produto, bool) or not isinstance(produto, int)))):
            raise HTTPException(status_code=422, detail=f"Confira o item {n}{f' ({nome})' if nome else ''}: quantidade, valor ou "
                                                        "produto não está certo.")
        itens_limpos.append({"codigo": re.sub(r"[^\w.-]", "", str(i.get("codigo") or ""))[:60], "nome": nome,
                             "unidade": re.sub(r"\W", "", str(i.get("unidade") or "UN")).upper()[:6] or "UN",
                             "quantidade": quantidade, "fator": fator, "total_cent": total, "produto_id": produto, "preco_cent": preco})
    return {"fornecedor": re.sub(r"\s+", " ", str(dados.get("fornecedor") or "")).strip()[:80],
            "cnpj": re.sub(r"\D", "", str(dados.get("cnpj") or ""))[:14], "numero": re.sub(r"\D", "", str(dados.get("numero") or ""))[:9],
            "chave": chave, "data": data, "do_zero": dados.get("do_zero") is True, "itens": itens_limpos}


def lancar(db: Session, chave: str, corpo: dict, autor: str, ao_criar=None) -> dict:
    """A compra conferida vira um comando só: no caixa ela entra inteira ou não entra."""
    from backend import retaguarda
    dados = validar_compra(corpo)
    produtos = _mercadorias(db, chave)
    estranho = next((i for i in dados["itens"] if i["produto_id"] is not None and i["produto_id"] not in produtos), None)
    if estranho is not None:
        raise HTTPException(status_code=422, detail=f"O produto escolhido para {estranho['nome'] or 'um item'} não está mais no cadastro.")
    if dados["chave"] and db.query(CompraLancada.id).filter(
            CompraLancada.chave == dados["chave"], CompraLancada.chave_loja.in_(_deste_lugar(db, chave))).first() is not None:
        raise HTTPException(status_code=409, detail="Este cupom já foi lançado nesta loja.")
    total = sum(i["total_cent"] for i in dados["itens"])
    reais = f"{total / 100:,.2f}".replace(",", "_").replace(".", ",").replace("_", ".")
    comando = retaguarda.criar(db, chave, {
        "tipo": "compra.lancar", "dados": dados,
        "resumo": f"Compra: {dados['fornecedor'] or 'sem nota'}, {len(dados['itens'])} itens, R$ {reais}"}, autor)
    fora = [i for i in corpo.get("nao_lancar") or [] if isinstance(i, dict)][:LIMITE_ITENS]
    _lembrar(db, chave, dados["cnpj"], [(i, i["produto_id"], i["fator"]) for i in dados["itens"] if i["produto_id"]]
             + [(i, NAO_LANCAR, 1) for i in fora])
    if dados["chave"]:
        db.add(CompraLancada(chave_loja=chave, chave=dados["chave"], comando_id=comando.id, criado_em=_texto(_agora())))
    db.commit()
    if ao_criar is not None:
        ao_criar(db, chave, comando)
    return {"comando": retaguarda.publico(comando), "itens": len(dados["itens"]), "total_cent": total}


def _lembrar(db: Session, chave: str, cnpj: str, respostas: list[tuple[dict, int, float]]) -> None:
    atuais = {v.item: v for v in db.query(CompraVinculo).filter_by(chave_loja=chave, cnpj=cnpj)}
    for item, produto_id, fator in respostas:
        nome = _chave_do_item(item)
        if not nome:
            continue
        v = atuais.get(nome)
        if v is None:
            v = atuais[nome] = CompraVinculo(chave_loja=chave, cnpj=cnpj, item=nome, produto_id=produto_id, fator=fator,
                                             atualizado_em="")
            db.add(v)
        v.produto_id, v.fator, v.atualizado_em = produto_id, fator, _texto(_agora())


def recusada(db: Session, chave_loja: str, comando_id: int) -> None:
    """O caixa não aceitou a compra, ou o dono desistiu dela: o mesmo cupom pode ser mandado de novo."""
    db.query(CompraLancada).filter_by(chave_loja=chave_loja, comando_id=comando_id).delete(synchronize_session=False)


# ---------------------------------------------------------------- rotas
def rotas(router: APIRouter, prefixo: str, loja_da_sessao, autor: str, ao_criar=None, irmas=None) -> None:
    """As mesmas para o dono e o fornecedor; chamada por `retaguarda._rotas_de_leitura_e_escrita`."""
    @router.get(prefixo + "/estoque")
    def ver(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return quadro(db, chave_loja)

    @router.get(prefixo + "/estoque/compra")
    def sugestao(dias: int = Query(7, ge=1, le=60), prazo: int = Query(0, ge=0, le=60), movimento: float = Query(1, ge=0.2, le=5),
                 folga: float = Query(ei.FOLGA, ge=0, le=3), orcamento_cent: int = Query(0, ge=0, le=1_000_000_000),
                 chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return lista_de_compra(db, chave_loja, dias=dias, prazo=prazo, movimento=movimento, folga=folga,
                               orcamento_cent=orcamento_cent or None)

    @router.post(prefixo + "/estoque/contar")
    def contagem(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return contar(db, chave_loja, corpo, autor, ao_criar)

    @router.get(prefixo + "/compra/produtos")
    def produtos(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        """Para escolher o produto de um item e comparar o custo. `saldo` só de quem controla estoque e tem a prateleira só para si: com
        dois caixas, um negativo sozinho não é erro."""
        divide = bool(vizinhos(db, chave_loja))
        return {"produtos": [{"id": i, "nome": p.get("nome") or "", "barras": str(p.get("cbarra") or "").strip(),
                              "codigo": str(p.get("codigo") or ""), "preco_cent": _int(p.get("preco_cent")),
                              "custo_cent": _int(p.get("ult_preco_cent")) or _int(p.get("custo_medio_cent")),
                              "saldo": _num(p.get("qt_atual")) if p.get("controla_estoque") and not divide else None}
                             for i, p in sorted(_mercadorias(db, chave_loja).items(), key=lambda par: str(par[1].get("nome") or ""))]}

    @router.post(prefixo + "/compra/cupom")
    def cupom(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), outras: list = Depends(irmas),
              db: Session = Depends(get_db)):
        return ler_cupom(db, chave_loja, corpo, autor, outras)

    @router.get(prefixo + "/compra/cupom/{pedido}")
    def cupom_pelo_caixa(pedido: int, chave_loja: str = Depends(loja_da_sessao), outras: list = Depends(irmas),
                         db: Session = Depends(get_db)):
        return cupom_do_caixa(db, chave_loja, pedido, outras)

    @router.post(prefixo + "/compra/foto")
    def foto(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return ler_foto(db, chave_loja, corpo)

    @router.post(prefixo + "/compra")
    def entrada(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return lancar(db, chave_loja, corpo, autor, ao_criar)
