"""Leituras pesadas do banco sem baixar de novo o que não mudou.

O banco cobra (e, no plano grátis, limita) os dados que SAEM dele. O retrato de um caixa passa de 100 KB e um mês de
vendas passa de 3 MB; o painel e as tarefas de fundo liam tudo de novo a cada volta. Aqui a consulta traz primeiro só a
marca (md5) do conteúdo, calculada no banco, e baixa o texto apenas quando a marca não está na memória deste processo.

A resposta é a mesma da leitura completa: a marca é do conteúdo que está no banco AGORA, então mudança feita por outro
processo, pela central ou à mão também aparece na leitura seguinte. A memória tem limite, sai primeiro o que está parado
há mais tempo, e um reinício do servidor só faz a primeira leitura ser completa.
"""
from __future__ import annotations

import hashlib
import json
import threading
from collections import OrderedDict
from typing import NamedTuple

from sqlalchemy import BigInteger, JSON, String, case, cast, func, select, type_coerce
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

LIMITE_RETRATOS = 16 * 1024 * 1024      # caracteres guardados (o servidor tem 512 MB)
LIMITE_VENDAS = 32 * 1024 * 1024
CUSTO_POR_VENDA = 600                   # os campos soltos da venda, por alto, além do texto dela


def marca_de(texto: str) -> str:
    """A mesma conta do md5() do PostgreSQL sobre um texto em UTF-8."""
    return hashlib.md5(texto.encode("utf-8"), usedforsecurity=False).hexdigest()


class _Memoria:
    """Dicionário com limite de tamanho: passando dele, sai o que foi usado há mais tempo."""

    def __init__(self, limite: int):
        self.limite = limite
        self._trava = threading.Lock()
        self._itens: OrderedDict = OrderedDict()
        self._total = 0

    def obter(self, chave):
        with self._trava:
            achado = self._itens.get(chave)
            if achado is None:
                return None
            self._itens.move_to_end(chave)
            return achado[0]

    def guardar(self, chave, valor, tamanho: int) -> None:
        with self._trava:
            antigo = self._itens.pop(chave, None)
            if antigo is not None:
                self._total -= antigo[1]
            if tamanho > self.limite:
                return
            self._itens[chave] = (valor, tamanho)
            self._total += tamanho
            while self._total > self.limite:
                _, (_, saiu) = self._itens.popitem(last=False)
                self._total -= saiu

    def limpar(self) -> None:
        with self._trava:
            self._itens.clear()
            self._total = 0


_textos = _Memoria(LIMITE_RETRATOS)     # marca do retrato -> texto
_dias = _Memoria(LIMITE_VENDAS)         # (loja, dia) -> (marca do dia, {id: (marca da venda, Venda)})


def esquecer() -> None:
    """Testes: volta ao estado de processo recém-iniciado."""
    _textos.limpar()
    _dias.limpar()


# ---------------------------------------------------------------- retratos dos caixas
class Retrato(NamedTuple):
    """Uma linha de `painel_caixas`, só para leitura."""
    id: int
    chave_loja: str
    terminal_id: str
    terminal: int | None
    momento: str | None
    recebido_em: str
    dados: str


def lembrar_retrato(texto: str) -> None:
    """O texto que este processo acabou de gravar: a próxima leitura não precisa baixá-lo."""
    _textos.guardar(marca_de(texto), texto, len(texto))


def retratos(db: Session, *filtros, ordem=(), texto_desde: str | None = None) -> list[Retrato]:
    """Os retratos que passam nos filtros. Com `texto_desde`, o caixa calado desde antes disso vem com os dados vazios
    ("{}"): serve a quem só olha a hora do último contato dos caixas parados."""
    from backend.painel import PainelCaixa as C
    leves = db.execute(select(C.id, C.chave_loja, C.terminal_id, C.terminal, C.momento, C.recebido_em,
                              func.md5(C.dados, type_=String).label("marca"))
                       .where(*filtros).order_by(*ordem, C.id)).all()
    textos: dict[int, str] = {}
    faltam = []
    for linha in leves:
        if texto_desde is not None and (linha.recebido_em or "") < texto_desde:
            textos[linha.id] = "{}"
            continue
        texto = _textos.obter(linha.marca)
        if texto is None:
            faltam.append(linha.id)
        else:
            textos[linha.id] = texto
    if faltam:
        for ident, texto in db.execute(select(C.id, C.dados).where(C.id.in_(faltam))):
            textos[ident] = texto
            lembrar_retrato(texto)
    # Caixa apagado entre as duas consultas fica de fora, como se a leitura tivesse sido um instante depois.
    return [Retrato(l.id, l.chave_loja, l.terminal_id, l.terminal, l.momento, l.recebido_em, textos[l.id])
            for l in leves if l.id in textos]


def texto_do_retrato(db: Session, ident: int) -> str:
    from backend.painel import PainelCaixa as C
    achados = retratos(db, C.id == ident)
    return achados[0].dados if achados else "{}"


# ---------------------------------------------------------------- vendas
class Venda(NamedTuple):
    """Uma linha de `painel_vendas` com o que o painel usa, só para leitura."""
    id: int
    uuid: str
    dia: str
    cupom: int | None
    status: str
    modalidade: str
    posicao_rotulo: str | None
    operador: str | None
    fechada_em: str | None
    total_cent: int
    desconto_cent: int
    motivo_cancelamento: str | None
    dados: str


def _marca_da_venda(V):
    return func.md5(V.dados + "|" + V.status + "|" + cast(V.total_cent, String) + "|" + func.coalesce(V.fechada_em, ""),
                    type_=String)


def vendas(db: Session, chave_loja: str, de: str, ate: str) -> list[Venda]:
    """As vendas (fechadas e canceladas) dos dias `de` a `ate`, por dia e ordem de chegada. Dia que não mudou custa uma
    linha curta; no dia que mudou, só as vendas novas ou alteradas são baixadas."""
    from backend.painel import PainelVenda as V
    colunas = [getattr(V, campo) for campo in Venda._fields]
    marca = _marca_da_venda(V).label("marca")
    base = (select(V.dia.label("dia"), marca).where(V.chave_loja == chave_loja, V.dia >= de, V.dia <= ate)
            .order_by(V.dia, V.id).subquery())
    por_dia = dict(db.execute(select(base.c.dia, func.md5(func.aggregate_strings(base.c.marca, ""), type_=String))
                              .group_by(base.c.dia)).tuples().all())
    achados: dict[str, dict] = {}
    novos, mudados = [], {}
    for dia, marca_do_dia in por_dia.items():
        guardado = _dias.obter((chave_loja, dia))
        if guardado is None:
            novos.append(dia)
        elif guardado[0] == marca_do_dia:
            achados[dia] = guardado[1]
        else:
            mudados[dia] = guardado[1]
    lidos: dict[str, dict] = {}
    if mudados:
        faltam = []
        for ident, dia, da_venda in db.execute(select(V.id, V.dia, marca).where(
                V.chave_loja == chave_loja, V.dia.in_(list(mudados)))):
            antes = mudados[dia].get(ident)
            if antes is not None and antes[0] == da_venda:
                lidos.setdefault(dia, {})[ident] = antes
            else:
                faltam.append(ident)
        if faltam:
            _ler_vendas(db, select(*colunas, marca).where(V.id.in_(faltam)), lidos)
    if novos:
        _ler_vendas(db, select(*colunas, marca).where(V.chave_loja == chave_loja, V.dia.in_(novos)), lidos)
    for dia, linhas in lidos.items():
        linhas = dict(sorted(linhas.items()))
        achados[dia] = linhas
        # A marca é refeita com o que foi lido: se uma venda chegou no meio, a próxima leitura percebe a diferença.
        _dias.guardar((chave_loja, dia), (marca_de("".join(m for m, _ in linhas.values())), linhas),
                      sum(len(v.dados) + CUSTO_POR_VENDA for _, v in linhas.values()))
    return [venda for dia in sorted(achados) for _, venda in achados[dia].values()]


def _ler_vendas(db: Session, consulta, lidos: dict[str, dict]) -> None:
    for linha in db.execute(consulta):
        venda = Venda(*linha[:-1])
        lidos.setdefault(venda.dia, {})[venda.id] = (linha[-1], venda)


def total_fechado(db: Session, chave_loja: str, de: str, ate: str) -> tuple[int, int]:
    """(faturamento em centavos, quantidade) das vendas fechadas do intervalo, somado no banco."""
    from backend.painel import PainelVenda as V
    soma, quantas = db.execute(select(func.coalesce(func.sum(V.total_cent), 0), func.count(V.id)).where(
        V.chave_loja == chave_loja, V.status == "fechada", V.dia >= de, V.dia <= ate)).one()
    return int(soma), int(quantas)


def totais_por_dia(db: Session, chave_loja: str, de: str, ate: str) -> list[tuple[str, str, int, int]]:
    """(dia, status, total em centavos, quantidade), somado no banco."""
    from backend.painel import PainelVenda as V
    return [(dia, status, int(soma or 0), int(quantas)) for dia, status, soma, quantas in db.execute(
        select(V.dia, V.status, func.sum(V.total_cent), func.count(V.id)).where(
            V.chave_loja == chave_loja, V.dia >= de, V.dia <= ate).group_by(V.dia, V.status))]


def servico_fechado(db: Session, chave_loja: str, de: str, ate: str) -> tuple[int, bool]:
    """(taxa de serviço somada, se o caixa mandou o campo) das vendas fechadas do intervalo, somada no banco."""
    from backend.painel import PainelVenda as V
    venda = type_coerce(V.dados, JSON) if db.get_bind().dialect.name == "sqlite" else cast(V.dados, JSON)
    texto = cast(venda["servico_cent"].as_string(), String)
    valor = case((texto.regexp_match(r"^-?[0-9]{1,15}$"), cast(texto, BigInteger)), else_=0)
    try:
        soma, quantas = db.execute(select(func.coalesce(func.sum(valor), 0), func.count(texto)).where(
            V.chave_loja == chave_loja, V.status == "fechada", V.dia >= de, V.dia <= ate)).one()
        return int(soma), bool(quantas)
    except DBAPIError:                  # uma venda com texto estragado não pode derrubar o painel: soma uma a uma
        db.rollback()
    total, tem = 0, False
    for linha in vendas(db, chave_loja, de, ate):
        try:
            v = json.loads(linha.dados)
            if linha.status == "fechada" and isinstance(v, dict) and "servico_cent" in v:
                tem = True
                total += int(v["servico_cent"] or 0)
        except (TypeError, ValueError):
            continue
    return total, tem
