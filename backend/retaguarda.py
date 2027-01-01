"""Retaguarda na nuvem: o dono (painel) e o fornecedor (central) alteram a loja de longe; o caixa aplica.

A nuvem guarda duas coisas por loja:

- o **espelho** que o caixa sobe (`retaguarda_espelhos`): o esquema das telas, as linhas de cada cadastro e o
  financeiro. É só leitura: serve para a página mostrar o que existe na loja. Senha e token não sobem;
- a **fila de comandos** (`retaguarda_comandos`): cada alteração pedida na página vira um comando `pendente`, que o
  caixa busca, aplica pelas regras do PDV e devolve como `aplicado` ou `recusado` (com o motivo).

A nuvem não valida regra de negócio nem altera o espelho: quem decide é o caixa (src/controllers/retaguarda_controller.py),
e o espelho novo sobe depois que ele aplica. A loja precisa ter ligado a retaguarda no próprio caixa.
"""
from __future__ import annotations

import base64
import json
import re
import unicodedata
import zlib
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Column, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Session, deferred

from backend import caixa_ao_vivo
from backend.database import Base, engine, get_db

PASTA_WEB = Path(__file__).resolve().parent / "retaguarda_web"
LIMITE_SECAO_BYTES = 6 * 1024 * 1024        # JSON de uma seção do espelho
LIMITE_SECOES = 60
LIMITE_COMANDO_BYTES = 64 * 1024
LIMITE_LOGO_BYTES = 420 * 1024              # a logo precisa ficar nítida na entrada do caixa; sai do banco assim que ele aplica
LIMITE_PENDENTES = 300                      # comandos esperando o caixa, por loja
LOTE_ENTREGA = 20
PAGINA = 100
DIAS_HISTORICO = 90
SECAO_VALIDA = re.compile(r"^(esquema|financeiro|combos|fichas|impressora|estoque|cadastro:[a-z_]{1,40})$")
TIPOS_COMANDO = ("cadastro.salvar", "cadastro.excluir", "estoque.movimento", "config.salvar", "produtos.importar",
                 "produtos.desfazer", "produto.foto", "produto.combo", "impressora.ajustar", "conta.incluir",
                 "conta.alterar", "conta.quitar", "conta.desfazer", "conta.excluir", "vendas.caderno",
                 "produto.ficha", "produto.dose", "produto.copiar_ficha", "caixa.parcial", "loja.logotipo", "compra.lancar",
                 "cupom.ler")
TIPOS_DA_FICHA = ("produto.ficha", "produto.dose", "produto.copiar_ficha")     # só caixa que manda a seção `fichas`
SITUACOES_FINAIS = ("aplicado", "recusado")
SO_FORNECEDOR = ("produtos.importar",)      # pela rota genérica, o lote continua serviço do fornecedor
LIMITE_PLANILHA_BYTES = 3 * 1024 * 1024
LIMITE_LOTE = 200                           # produtos por comando (o caixa aplica numa transação só)
LIMITE_CONTAGEM = 250                       # produtos por contagem enviada do celular
CAMPOS_LOTE = ("codigo", "nome", "preco", "custo", "comissao", "comissao_pct", "grupo", "unidade", "quantidade",
               "estoque_minimo", "codigo_barras", "atalho", "controla_estoque", "preco_gelada", "atacado_qtd",
               "preco_atacado", "ncm", "ativo")


class RetaguardaEspelho(Base):
    __tablename__ = "retaguarda_espelhos"
    __table_args__ = (UniqueConstraint("chave_loja", "secao", name="ux_retaguarda_espelho"),)
    id = Column(Integer, primary_key=True)
    chave_loja = Column(String, index=True, nullable=False)
    secao = Column(String, nullable=False)
    digital = Column(String, nullable=False, default="")
    dados = Column(Text, nullable=False)                # JSON comprimido (zlib) em base64
    atualizado_em = Column(String, nullable=False)


class RetaguardaServico(Base):
    """Serviço avulso do fornecedor numa loja (ex.: cadastro de 120 produtos), para cobrar à parte da mensalidade."""
    __tablename__ = "retaguarda_servicos"
    id = Column(Integer, primary_key=True)
    chave_loja = Column(String, index=True, nullable=False)
    descricao = Column(String, nullable=False)
    valor_cent = Column(Integer, nullable=False)
    criado_em = Column(String, nullable=False)
    pago_em = Column(String, nullable=True)
    pix_id = Column(String, nullable=True)
    pix_copia_cola = Column(Text, nullable=True)
    pix_url = Column(String, nullable=True)


class PrecoServico(Base):
    """Tabela de preços dos serviços do fornecedor (vale para todas as lojas). `por_unidade`: o valor é multiplicado
    pela quantidade informada no lançamento (ex.: R$ 1,50 por produto cadastrado)."""
    __tablename__ = "retaguarda_precos_servico"
    id = Column(Integer, primary_key=True)
    descricao = Column(String, nullable=False)
    valor_cent = Column(Integer, nullable=False)
    por_unidade = Column(Integer, nullable=False, default=0)


COLUNAS_NOVAS = {"retaguarda_servicos": {"pix_id": "VARCHAR", "pix_copia_cola": "TEXT", "pix_url": "VARCHAR"},
                 "retaguarda_comandos": {"resultado": "TEXT"}}


def garantir_colunas(bind=None) -> None:
    from sqlalchemy import inspect, text
    alvo = bind or engine
    with alvo.begin() as con:
        inspetor = inspect(con)
        for tabela, colunas in COLUNAS_NOVAS.items():
            if not inspetor.has_table(tabela):
                continue
            existentes = {c["name"] for c in inspetor.get_columns(tabela)}
            for nome, tipo in colunas.items():
                if nome not in existentes:
                    con.execute(text(f"ALTER TABLE {tabela} ADD COLUMN {nome} {tipo}"))


class RetaguardaComando(Base):
    __tablename__ = "retaguarda_comandos"
    id = Column(Integer, primary_key=True)
    chave_loja = Column(String, index=True, nullable=False)
    tipo = Column(String, nullable=False)
    dados = Column(Text, nullable=False)                # JSON; a senha sai daqui quando o caixa confirma
    resumo = Column(String, nullable=False, default="")
    autor = Column(String, nullable=False, default="")  # "dono" ou "fornecedor"
    criado_em = Column(String, nullable=False)
    situacao = Column(String, nullable=False, default="pendente")
    situacao_em = Column(String, nullable=False)
    detalhe = Column(String, nullable=False, default="")
    novo_id = Column(Integer, nullable=True)
    # Texto que o caixa devolveu (a folha da parcial), comprimido. `deferred`: só sai do banco quando alguém abre a folha.
    resultado = deferred(Column(Text, nullable=True))


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _guardar_json(dados) -> str:
    bruto = json.dumps(dados, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(zlib.compress(bruto, 6)).decode("ascii")


def _ler_json(texto: str):
    return json.loads(zlib.decompress(base64.b64decode(texto)).decode("utf-8"))


def _norm(texto) -> str:
    sem = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode("ascii")
    return sem.lower().strip()


def pendentes(db: Session, chave_loja: str) -> int:
    """Quantos comandos esperam o caixa. O envio do painel devolve este número: o caixa só busca se houver."""
    return db.query(RetaguardaComando.id).filter_by(chave_loja=chave_loja, situacao="pendente").count()


def config_da_edicao(esquema):
    """O esquema só com as configurações que a loja tem (src/core/edicao.ocultas_na_loja): numa adega, nada de garotas,
    portaria, quartos ou hotel, e sem as opções de mesa enquanto as mesas estiverem desligadas. O caixa atualizado já
    não manda o resto; isto vale para o que ainda não se atualizou, e a página e o copiloto leem por aqui."""
    config = esquema.get("config") if isinstance(esquema, dict) else None
    if not isinstance(config, dict) or not isinstance(config.get("campos"), list):
        return esquema
    from src.core import edicao
    valores = config.get("valores") if isinstance(config.get("valores"), dict) else {}
    usa_mesas = str(valores.get("usar_mesas", "S")).strip().upper() != "N"
    fora = edicao.ocultas_na_loja(str(esquema.get("edicao") or ""), usa_mesas)
    campos = [c for c in config["campos"] if not (isinstance(c, dict) and c.get("chave") in fora)]
    if len(campos) == len(config["campos"]):
        return esquema
    return {**esquema, "config": {**config, "campos": campos,
                                  "valores": {c: v for c, v in valores.items() if c not in fora}}}


def secao(db: Session, chave_loja: str, nome: str):
    linha = db.query(RetaguardaEspelho).filter_by(chave_loja=chave_loja, secao=nome).first()
    if linha is None:
        return None, None
    try:
        dados = _ler_json(linha.dados)
    except (ValueError, zlib.error):
        return None, None
    return (config_da_edicao(dados) if nome == "esquema" else dados), linha.atualizado_em


def _sem_senha(dados: dict) -> dict:
    """Cópia do comando sem a senha digitada (a lista da página e o histórico nunca mostram senha) e sem a imagem, que só
    interessa ao caixa e pesaria no banco por meses."""
    valores = dados.get("valores")
    if isinstance(valores, dict) and "senha" in valores:
        dados = {**dados, "valores": {**valores, "senha": "***"}}
    if dados.get("imagem_b64"):
        dados = {**dados, "imagem_b64": ""}
    return dados


def publico(c: RetaguardaComando) -> dict:
    try:
        dados = json.loads(c.dados)
    except ValueError:
        dados = {}
    return {"id": c.id, "tipo": c.tipo, "dados": _sem_senha(dados), "resumo": c.resumo, "autor": c.autor,
            "criado_em": c.criado_em, "situacao": c.situacao, "situacao_em": c.situacao_em, "detalhe": c.detalhe,
            "novo_id": c.novo_id}


def limpar_antigos(db: Session, chave_loja: str) -> None:
    corte = (datetime.now() - timedelta(days=DIAS_HISTORICO)).strftime("%Y-%m-%d %H:%M:%S")
    db.query(RetaguardaComando).filter(RetaguardaComando.chave_loja == chave_loja,
                                       RetaguardaComando.situacao.in_(SITUACOES_FINAIS),
                                       RetaguardaComando.situacao_em < corte).delete(synchronize_session=False)


# ------------------------------------------------------------------ leitura (dono e fornecedor usam as mesmas)
def com_assuntos(esquema):
    """As configurações com o assunto, o nome curto e a explicação de cada uma (src/core/assuntos_config.py), na ordem da tela
    do caixa. Feito aqui, e não no caixa: vale na hora para todas as lojas, atualizadas ou não."""
    config = esquema.get("config") if isinstance(esquema, dict) else None
    if not isinstance(config, dict) or not isinstance(config.get("campos"), list):
        return esquema
    from src.core import assuntos_config as assuntos
    campos = [{**c, **assuntos.publico((c.get("chave"), c.get("rotulo") or c.get("chave"), c.get("tipo"), c.get("secao")))}
              for c in config["campos"] if isinstance(c, dict)]
    ordem = {chave: i for i, chave in enumerate(c for a in assuntos.ASSUNTOS for cartao in a.cartoes for c in cartao.chaves)}
    campos.sort(key=lambda c: ordem.get(c.get("chave"), len(ordem)))
    usados = {c.get("assunto") for c in campos}
    lista = [{"chave": a.chave, "titulo": a.titulo, "resumo": a.resumo, "liga": a.liga, "palavras": a.palavras}
             for a in assuntos.ASSUNTOS if a.chave in usados]
    return {**esquema, "config": {**config, "campos": campos, "assuntos": lista}}


def visao(db: Session, chave_loja: str) -> dict:
    """O que a página precisa para abrir: o esquema das telas, quantas linhas há em cada cadastro e a fila."""
    esquema, quando = secao(db, chave_loja, "esquema")
    esquema = com_assuntos(esquema)
    linhas = db.query(RetaguardaEspelho.secao, RetaguardaEspelho.atualizado_em).filter_by(chave_loja=chave_loja).all()
    return {"ligada": esquema is not None, "esquema": esquema, "atualizado_em": quando,
            "secoes": {nome: em for nome, em in linhas}, "pendentes": pendentes(db, chave_loja)}


def _num(valor) -> float:
    try:
        return float(valor)
    except (TypeError, ValueError):
        return 0.0


# Filtros prontos da lista de produtos: o que o dono mais procura de longe. Cada um olha só campos que o espelho tem.
FILTROS_PRODUTO = {
    "estoque_baixo": lambda l: bool(l.get("controla_estoque", 1)) and _num(l.get("estoque_minimo")) > 0
                               and _num(l.get("qt_atual")) <= _num(l.get("estoque_minimo")),
    "sem_estoque": lambda l: bool(l.get("controla_estoque", 1)) and _num(l.get("qt_atual")) <= 0,
    "sem_preco": lambda l: _num(l.get("preco_cent")) <= 0,
    "abaixo_custo": lambda l: _num(l.get("custo_medio_cent")) > 0 and _num(l.get("preco_cent")) < _num(l.get("custo_medio_cent")),
    "sem_custo": lambda l: _num(l.get("custo_medio_cent")) <= 0,
    "margem_baixa": lambda l: _margem_baixa(l),
    "sem_ncm": lambda l: not str(l.get("ncm") or "").strip(),
    "sem_codigo_barras": lambda l: not str(l.get("cbarra") or "").strip(),
    "sem_foto": lambda l: "tem_foto" in l and not l.get("tem_foto"),
}
LIMITE_EXPORTACAO = 20000
MARGEM_BAIXA_BP = 1500          # 15,00%: margem sobre o preço, em centésimos de ponto percentual


def _margem_baixa(linha: dict) -> bool:
    """Preço e custo positivos, vendendo acima do custo, com margem menor que 15%."""
    venda = int(_num(linha.get("preco_cent")))
    custo = int(_num(linha.get("custo_medio_cent")))
    if venda <= 0 or custo <= 0 or venda <= custo:
        return False
    from src.core.custo_lucro import margem_bp
    bp = margem_bp(venda, custo)
    return bp is not None and bp < MARGEM_BAIXA_BP


def _alertas_produtos(campos: list, linhas: list) -> dict:
    chaves = ("sem_custo", "sem_preco", "abaixo_custo", "margem_baixa", "estoque_baixo")
    contas = {k: 0 for k in chaves}
    for linha in linhas:
        item = dict(zip(campos, linha))
        for chave in chaves:
            if FILTROS_PRODUTO[chave](item):
                contas[chave] += 1
    return contas


def _distancia_nome(a: str, b: str) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > 2:
        return 3
    anterior = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        atual = [i]
        for j, cb in enumerate(b, start=1):
            atual.append(min(atual[-1] + 1, anterior[j] + 1, anterior[j - 1] + (ca != cb)))
        anterior = atual
    return anterior[-1]


def achar_duplicados(produtos: list[dict]) -> list[dict]:
    """Mesmo código de barras, mesmo nome ou nome quase igual. Não apaga nem junta nada."""
    def resumo(p: dict) -> dict:
        return {"id": p.get("id"), "codigo": str(p.get("codigo") or ""), "nome": p.get("nome") or "",
                "barras": re.sub(r"\D", "", str(p.get("cbarra") or ""))}

    grupos: list[dict] = []
    por_barras: dict[str, list] = {}
    for p in produtos:
        barras = re.sub(r"\D", "", str(p.get("cbarra") or ""))
        if len(barras) >= 8:
            por_barras.setdefault(barras, []).append(p)
    for barras, lista in por_barras.items():
        if len({p.get("id") for p in lista}) > 1:
            grupos.append({"tipo": "codigo_barras", "chave": barras, "produtos": [resumo(p) for p in lista]})
    por_nome: dict[str, list] = {}
    for p in produtos:
        nome = _norm(p.get("nome"))
        if nome:
            por_nome.setdefault(nome, []).append(p)
    exatos = set()
    for nome, lista in por_nome.items():
        if len({p.get("id") for p in lista}) > 1:
            exatos.add(nome)
            grupos.append({"tipo": "nome", "chave": lista[0].get("nome") or nome, "produtos": [resumo(p) for p in lista]})
    baldes: dict[str, list] = {}
    for p in produtos:
        nome = _norm(p.get("nome"))
        if len(nome) >= 8:
            baldes.setdefault(nome[:4], []).append((nome, p))
    vistos = set()
    for lista in baldes.values():
        for i, (na, pa) in enumerate(lista):
            for nb, pb in lista[i + 1:]:
                if na == nb or na in exatos or nb in exatos or _distancia_nome(na, nb) > 2:
                    continue
                chave = tuple(sorted((pa.get("id"), pb.get("id"))))
                if chave in vistos:
                    continue
                vistos.add(chave)
                grupos.append({"tipo": "parecido", "chave": f"{pa.get('nome')} / {pb.get('nome')}",
                               "produtos": [resumo(pa), resumo(pb)]})
                if len(grupos) >= 50:
                    return grupos
    return grupos


def _ordenar(campos: list, linhas: list, ordem: str, desc: bool) -> list:
    if ordem not in campos:
        return linhas
    i = campos.index(ordem)
    numericos = all(isinstance(l[i], (int, float)) or l[i] is None for l in linhas)
    vazios = [l for l in linhas if l[i] in (None, "")]
    cheios = [l for l in linhas if l[i] not in (None, "")]
    chave = (lambda l: l[i]) if numericos else (lambda l: _norm(str(l[i])))
    return sorted(cheios, key=chave, reverse=desc) + vazios               # vazio sempre no fim


def cadastro(db: Session, chave_loja: str, entidade: str, busca: str = "", pagina: int = 1,
             inativos: bool = True, filtro: str = "", ordem: str = "", desc: bool = False,
             todas: bool = False) -> dict:
    if not re.fullmatch(r"[a-z_]{1,40}", entidade or ""):
        raise HTTPException(status_code=404, detail="Cadastro não encontrado.")
    dados, quando = secao(db, chave_loja, f"cadastro:{entidade}")
    if dados is None:
        raise HTTPException(status_code=404, detail="A loja ainda não enviou este cadastro.")
    campos, linhas = dados.get("campos") or [], dados.get("linhas") or []
    if not inativos and "ativo" in campos:
        posicao = campos.index("ativo")
        linhas = [l for l in linhas if l[posicao]]
    base_alertas = linhas
    termo = _norm(busca)
    if termo:
        linhas = [l for l in linhas if any(termo in _norm(v) for v in l if isinstance(v, str))]
    if filtro:
        if entidade != "produtos" or filtro not in FILTROS_PRODUTO:
            raise HTTPException(status_code=422, detail="Filtro inválido.")
        teste = FILTROS_PRODUTO[filtro]
        linhas = [l for l in linhas if teste(dict(zip(campos, l)))]
    linhas = _ordenar(campos, linhas, ordem, desc)
    extra = {"alertas": _alertas_produtos(campos, base_alertas)} if entidade == "produtos" else {}
    if todas:                                            # exportar: a lista filtrada inteira, sem página
        return {"campos": campos, "linhas": linhas[:LIMITE_EXPORTACAO], "encontradas": len(linhas),
                "total": dados.get("total", len(dados.get("linhas") or [])), "atualizado_em": quando, **extra}
    pagina = max(int(pagina or 1), 1)
    fila = (db.query(RetaguardaComando).filter_by(chave_loja=chave_loja, situacao="pendente")
            .filter(RetaguardaComando.tipo.in_(("cadastro.salvar", "cadastro.excluir", "estoque.movimento")))
            .order_by(RetaguardaComando.id).all())
    return {"campos": campos, "linhas": linhas[(pagina - 1) * PAGINA: pagina * PAGINA], "encontradas": len(linhas),
            "total": dados.get("total", len(dados.get("linhas") or [])), "pagina": pagina, "por_pagina": PAGINA,
            "atualizado_em": quando, "pendentes": [publico(c) for c in fila], **extra}


def fichas_da_loja(db: Session, chave_loja: str) -> dict:
    """Produtos que levam algo junto: composição fixa (sobe na seção `combos`) e/ou escolhas que o caixa pergunta na
    venda (seção `fichas`). A seção `fichas` só sobe de caixa que sabe aplicar `produto.ficha` e `produto.dose`: sem
    ela `sincronizado` vem falso e a página não deixa montar daqui."""
    escolhas, quando = secao(db, chave_loja, "fichas")
    combos, _ = secao(db, chave_loja, "combos")
    sincronizado = isinstance(escolhas, dict) and isinstance(escolhas.get("linhas"), list)
    por_id = {}
    for c in (combos or {}).get("linhas") or [] if isinstance(combos, dict) else []:
        if isinstance(c, dict) and isinstance(c.get("id"), int):
            por_id[c["id"]] = {"id": c["id"], "nome": c.get("nome") or "", "preco_cent": c.get("preco_cent") or 0,
                               "fardo": bool(c.get("fardo")), "itens": c.get("itens") or [], "grupos": []}
    cadastro = None
    for f in escolhas["linhas"] if sincronizado else []:
        if not isinstance(f, dict) or not isinstance(f.get("id"), int) or not isinstance(f.get("grupos"), list):
            continue
        linha = por_id.get(f["id"])
        if linha is None:                                       # só tem escolhas: nome e preço vêm do cadastro
            if cadastro is None:
                dados, _ = secao(db, chave_loja, "cadastro:produtos")
                campos = (dados or {}).get("campos") or []
                cadastro = {p.get("id"): p for p in (dict(zip(campos, l)) for l in (dados or {}).get("linhas") or [])}
            produto = cadastro.get(f["id"]) or {}
            linha = por_id[f["id"]] = {"id": f["id"], "nome": produto.get("nome") or f"produto {f['id']}",
                                       "preco_cent": produto.get("preco_cent") or 0, "fardo": False, "itens": [], "grupos": []}
        linha["grupos"] = f["grupos"]
    return {"linhas": sorted(por_id.values(), key=lambda l: str(l["nome"])), "sincronizado": sincronizado,
            "atualizado_em": quando}


def produtos_para_contagem(db: Session, chave_loja: str) -> dict:
    """Lista enxuta dos produtos ativos para a contagem pelo celular: a página acha o produto pelo código de barras
    (ou pelo código do cadastro) sem ir à nuvem a cada leitura. Fardo e combo ficam de fora: conta-se a unidade."""
    dados, quando = secao(db, chave_loja, "cadastro:produtos")
    if dados is None:
        raise HTTPException(status_code=404, detail="A loja ainda não enviou o cadastro de produtos.")
    combos, _ = secao(db, chave_loja, "combos")
    compostos = {c.get("id") for c in (combos or {}).get("linhas") or []}
    campos = dados.get("campos") or []
    produtos = []
    for linha in dados.get("linhas") or []:
        p = dict(zip(campos, linha))
        if not p.get("ativo", 1) or p.get("id") in compostos:
            continue
        produtos.append({"id": p.get("id"), "codigo": str(p.get("codigo") or ""), "nome": p.get("nome") or "",
                         "barras": str(p.get("cbarra") or "").strip(), "estoque": _num(p.get("qt_atual")),
                         "controla": bool(p.get("controla_estoque", 1))})
    return {"produtos": produtos, "atualizado_em": quando, "limite": LIMITE_CONTAGEM}


def financeiro(db: Session, chave_loja: str) -> dict:
    dados, quando = secao(db, chave_loja, "financeiro")
    fila = (db.query(RetaguardaComando).filter_by(chave_loja=chave_loja, situacao="pendente")
            .filter(RetaguardaComando.tipo.like("conta.%")).order_by(RetaguardaComando.id).all())
    return {"contas": (dados or {}).get("contas") or [], "devedores": (dados or {}).get("devedores") or [],
            "atualizado_em": quando, "pendentes": [publico(c) for c in fila]}


def historico(db: Session, chave_loja: str) -> dict:
    limpar_antigos(db, chave_loja)
    db.commit()
    comandos = (db.query(RetaguardaComando).filter(RetaguardaComando.chave_loja == chave_loja,
                                                   RetaguardaComando.tipo != caixa_ao_vivo.TIPO_CUPOM)      # consulta, não alteração
                .order_by(RetaguardaComando.id.desc()).limit(150).all())
    return {"comandos": [publico(c) for c in comandos]}


# ------------------------------------------------------------------ escrita (vira comando para o caixa)
def criar(db: Session, chave_loja: str, corpo: dict, autor: str, *, liberar_importacao: bool = False) -> RetaguardaComando:
    tipo = corpo.get("tipo")
    dados = corpo.get("dados")
    if tipo not in TIPOS_COMANDO or not isinstance(dados, dict):
        raise HTTPException(status_code=422, detail="Alteração inválida.")
    # O dono importa pela rota do painel (`liberar_importacao`), que grava a prévia e o histórico.
    # A rota genérica de comandos continua restrita ao fornecedor.
    if tipo in SO_FORNECEDOR and autor != "fornecedor" and not (liberar_importacao and tipo == "produtos.importar"):
        raise HTTPException(status_code=403, detail="O cadastro em massa é feito pelo suporte.")
    if tipo == "produtos.importar":
        linhas = dados.get("linhas")
        if not isinstance(linhas, list) or not 0 < len(linhas) <= LIMITE_LOTE or not all(isinstance(l, dict) for l in linhas):
            raise HTTPException(status_code=422, detail=f"Envie de 1 a {LIMITE_LOTE} produtos por vez.")
        # Sem a marca, o caixa criaria outro produto quando o código de barras já existe. O padrão é atualizar.
        if "casar_barras" not in dados:
            dados["casar_barras"] = True
        modo = dados.get("modo_quantidade", "substituir")
        if modo not in ("substituir", "somar"):
            raise HTTPException(status_code=422, detail="Modo de quantidade inválido: use substituir ou somar.")
    if tipo == "vendas.caderno":
        vendas = dados.get("vendas")
        if not isinstance(vendas, list) or not 0 < len(vendas) <= 300 or not all(isinstance(v, dict) for v in vendas):
            raise HTTPException(status_code=422, detail="Envie de 1 a 300 vendas do caderno por vez.")
    if tipo == "produtos.desfazer":
        itens = dados.get("itens")
        if not isinstance(itens, list) or not 0 < len(itens) <= LIMITE_LOTE or not all(isinstance(i, dict) for i in itens):
            raise HTTPException(status_code=422, detail=f"Envie de 1 a {LIMITE_LOTE} itens para desfazer.")
    if tipo in TIPOS_DA_FICHA:
        # Caixa antigo recusaria o pedido só na loja ("atualize o programa"): avisa já aqui, antes de pôr na fila.
        escolhas, _ = secao(db, chave_loja, "fichas")
        if not isinstance(escolhas, dict):
            raise HTTPException(status_code=409, detail="O caixa desta loja ainda não recebe composição e escolhas pela "
                                                        "retaguarda. Atualize o programa da loja e abra o caixa uma vez.")
        itens, grupos, destinos = dados.get("itens", []), dados.get("grupos", []), dados.get("destinos")
        if tipo == "produto.ficha" and (not isinstance(itens, list) or len(itens) > 40
                                        or not isinstance(grupos, list) or len(grupos) > 12):
            raise HTTPException(status_code=422, detail="A composição aceita até 40 itens e 12 perguntas.")
        if tipo == "produto.copiar_ficha" and (not isinstance(destinos, list) or not 0 < len(destinos) <= 200):
            raise HTTPException(status_code=422, detail="Escolha de 1 a 200 produtos para receber a cópia.")
    if tipo == "compra.lancar":
        from backend import estoque_loja
        dados = estoque_loja.validar_compra(dados)
    if tipo == caixa_ao_vivo.TIPO_CUPOM:
        from src.core import cupom_fiscal
        from src.core.erros import ErroNegocio
        try:
            dados = {"codigo": cupom_fiscal.ler_codigo(str(dados.get("codigo") or "")[:600])}
        except ErroNegocio as erro:
            raise HTTPException(status_code=422, detail=str(erro)) from None
    texto = json.dumps(dados, ensure_ascii=False, separators=(",", ":"))
    if len(texto.encode("utf-8")) > (LIMITE_LOGO_BYTES if tipo == "loja.logotipo" else LIMITE_COMANDO_BYTES):
        raise HTTPException(status_code=413, detail="Alteração grande demais.")
    esquema, _ = secao(db, chave_loja, "esquema")
    if esquema is None:
        raise HTTPException(status_code=409, detail="A loja ainda não ligou a retaguarda no caixa (Configurações > Nuvem).")
    if (tipo == "compra.lancar" and not esquema.get("compra")) or (tipo == caixa_ao_vivo.TIPO_CUPOM and not esquema.get("cupom")):
        raise HTTPException(status_code=409, detail="O caixa desta loja ainda não recebe compra pelo celular. Atualize o programa da "
                                                    "loja e abra o caixa uma vez.")
    if tipo == "loja.logotipo":
        if not isinstance(esquema.get("logo"), dict):
            raise HTTPException(status_code=409, detail="O caixa desta loja ainda não recebe a logo pela retaguarda. "
                                                        "Atualize o programa da loja e abra o caixa uma vez.")
        if dados.get("origem") not in ("arquivo", "remover") or (dados["origem"] == "arquivo") != bool(dados.get("imagem_b64")):
            raise HTTPException(status_code=422, detail="Escolha a imagem da logo.")
    if tipo == "config.salvar" and isinstance(dados.get("valores"), dict):
        # Só o que o esquema da loja mostra: página aberta antes de uma atualização não liga, numa adega, opção de boate.
        conhecidas = {c.get("chave") for c in (esquema.get("config") or {}).get("campos") or [] if isinstance(c, dict)}
        estranha = next((c for c in dados["valores"] if c not in conhecidas), None)
        if conhecidas and estranha is not None:
            raise HTTPException(status_code=422, detail="A retaguarda desta loja não mexe na configuração "
                                                        f"{str(estranha)[:60]}. Recarregue a página.")
    if tipo == caixa_ao_vivo.TIPO:
        ja = caixa_ao_vivo.preparar(db, chave_loja)       # toque repetido devolve o pedido que já espera o caixa
        if ja is not None:
            avisar_caixa(chave_loja)
            return ja
        texto = "{}"
    if pendentes(db, chave_loja) >= LIMITE_PENDENTES:
        raise HTTPException(status_code=409, detail="Há alterações demais esperando o caixa. Aguarde a loja aplicar as que já estão na fila.")
    agora = _agora()
    resumo = re.sub(r"\s+", " ", str(corpo.get("resumo") or "")).strip()[:200] or tipo
    comando = RetaguardaComando(chave_loja=chave_loja, tipo=tipo, dados=texto, resumo=resumo, autor=autor[:60],
                                criado_em=agora, situacao="pendente", situacao_em=agora, detalhe="")
    db.add(comando)
    db.commit()
    avisar_caixa(chave_loja)
    return comando


def avisar_caixa(chave_loja: str) -> None:
    """O caixa já pergunta, a cada poucos segundos, se o celular pediu envio. Esse pedido fica só na memória
    do Render (não acorda o banco). Assim o lote não espera o ciclo de 15 minutos."""
    try:
        from backend.memoria_nuvem import memoria
        memoria.pedir(chave_loja)
    except Exception:
        pass


def rearmar_pedidos_pendentes() -> int:
    """Depois de um deploy a memória zera e o aviso de 90 s some. Loja com comando pendente ganha o aviso
    de novo, senão um caixa ocioso (que só pergunta na memória) não busca a fila."""
    from backend.memoria_nuvem import memoria
    chaves = [c for (c,) in db_chaves_pendentes()]
    for chave in chaves:
        memoria.pedir(chave)
    return len(chaves)


def db_chaves_pendentes() -> list:
    from backend.database import SessionLocal
    db = SessionLocal()
    try:
        return db.query(RetaguardaComando.chave_loja).filter_by(situacao="pendente").distinct().all()
    finally:
        db.close()


TIPOS_REENVIAR = ("produtos.importar", "produtos.desfazer")


def reenviar(db: Session, chave_loja: str, comando_id: int, autor: str) -> RetaguardaComando:
    """Copia uma importação que o caixa recusou e coloca de novo na fila. O custo continua no comando."""
    comando = db.query(RetaguardaComando).filter_by(id=comando_id, chave_loja=chave_loja).first()
    if comando is None:
        raise HTTPException(status_code=404, detail="Alteração não encontrada.")
    if comando.situacao != "recusado":
        raise HTTPException(status_code=409, detail="Só dá para reenviar uma alteração que o caixa recusou.")
    if comando.tipo not in TIPOS_REENVIAR:
        raise HTTPException(status_code=422, detail="Esta alteração não se reenvia por aqui.")
    try:
        dados = json.loads(comando.dados)
    except ValueError:
        raise HTTPException(status_code=422, detail="Não consegui ler a alteração recusada.") from None
    if not isinstance(dados, dict):
        raise HTTPException(status_code=422, detail="Não consegui ler a alteração recusada.")
    resumo = ("Reenvio: " + (comando.resumo or comando.tipo)).strip()
    return criar(db, chave_loja, {"tipo": comando.tipo, "dados": dados, "resumo": resumo[:200]}, autor,
                 liberar_importacao=comando.tipo == "produtos.importar")


def _liberar_cupom(db: Session, comando: RetaguardaComando) -> None:
    """Compra recusada ou desistida: o mesmo cupom pode ser mandado de novo."""
    if comando.tipo == "compra.lancar":
        from backend import estoque_loja
        estoque_loja.recusada(db, comando.chave_loja, comando.id)


def cancelar(db: Session, chave_loja: str, comando_id: int) -> None:
    comando = db.query(RetaguardaComando).filter_by(id=comando_id, chave_loja=chave_loja).first()
    if comando is None:
        raise HTTPException(status_code=404, detail="Alteração não encontrada.")
    if comando.situacao != "pendente":
        raise HTTPException(status_code=409, detail="O caixa já recebeu esta alteração.")
    _liberar_cupom(db, comando)
    db.delete(comando)
    db.commit()


# ------------------------------------------------------------------ código de barras (base pública Open Food Facts)
URL_GTIN = ("https://world.openfoodfacts.org/api/v2/product/{gtin}.json"
            "?fields=product_name_pt,product_name,brands,quantity,image_front_small_url,image_front_url")
GTIN_RE = re.compile(r"\d{8,14}")
LIMITE_MINIATURA = 300 * 1024
_cache_gtin: dict[str, tuple[datetime, dict]] = {}


def _baixar_url(url: str, limite: int) -> bytes:
    from urllib.request import Request as Pedido, urlopen
    pedido = Pedido(url, headers={"User-Agent": "WillPDV-retaguarda (cadastro de produto pelo código de barras)"})
    with urlopen(pedido, timeout=8) as resposta:                     # noqa: S310 - só https da base pública
        if resposta.status != 200:
            return b""
        dados = resposta.read(limite + 1)
    if len(dados) > limite:
        raise ValueError("grande demais")
    return dados


def consultar_gtin(gtin: str, baixar=None) -> dict:
    """Nome sugerido e a miniatura (data URL, para a página mostrar sem sair do próprio site) pelo código de barras.
    Não grava nada: a foto de verdade o caixa baixa sozinho quando o dono confirma (comando `produto.foto`)."""
    from src.controllers.foto_produto_controller import _host_permitido, _nome_do_produto
    gtin = re.sub(r"\D", "", gtin or "")
    if not GTIN_RE.fullmatch(gtin):
        raise HTTPException(status_code=422, detail="Use um código de barras de 8 a 14 números.")
    agora = datetime.now()
    guardado = _cache_gtin.get(gtin)
    if guardado and guardado[0] > agora:
        return guardado[1]
    baixar = baixar or _baixar_url
    try:
        bruto = baixar(URL_GTIN.format(gtin=gtin), 512 * 1024)
        produto = (json.loads(bruto.decode("utf-8")) if bruto else {}).get("product") or {}
    except Exception:                                                   # noqa: BLE001 - rede ou resposta estranha
        raise HTTPException(status_code=502, detail="A base de produtos não respondeu agora. Tente de novo.") from None
    if not isinstance(produto, dict):
        produto = {}
    nome = _nome_do_produto(produto)
    url = next((u for u in (produto.get("image_front_small_url"), produto.get("image_front_url"))
                if isinstance(u, str) and u.strip()), "").strip()
    miniatura = ""
    if url and _host_permitido(url):
        try:
            imagem = baixar(url, LIMITE_MINIATURA)
        except Exception:                                               # noqa: BLE001 - sem miniatura, segue o nome
            imagem = b""
        if imagem[:3] == b"\xff\xd8\xff":
            miniatura = "data:image/jpeg;base64," + base64.b64encode(imagem).decode("ascii")
        elif imagem[:8] == b"\x89PNG\r\n\x1a\n":
            miniatura = "data:image/png;base64," + base64.b64encode(imagem).decode("ascii")
    if not nome and not miniatura:
        raise HTTPException(status_code=404, detail="Este código não está na base pública. Cadastre digitando o nome.")
    resposta = {"gtin": gtin, "nome": nome, "miniatura": miniatura, "tem_foto": bool(url)}
    if len(_cache_gtin) > 500:
        _cache_gtin.clear()
    _cache_gtin[gtin] = (agora + timedelta(hours=12), resposta)
    return resposta


def _rotas_de_leitura_e_escrita(router: APIRouter, prefixo: str, loja_da_sessao, autor: str, ao_criar=None,
                                irmas=None) -> None:
    """As mesmas rotas para o dono (`/v1/painel/retaguarda`) e o fornecedor (`/v1/fornecedor/lojas/{chave}/retaguarda`).
    `irmas`: dependência com os outros caixas da rede em que esta pessoa pode mexer (rede_produtos.py)."""
    from backend import estoque_loja                  # import tardio: ele usa este módulo
    from backend import codigos_proprios              # import tardio: ele usa este módulo
    irmas = irmas or (lambda: [])

    @router.get(prefixo)
    def abrir(chave_loja: str = Depends(loja_da_sessao), outras: list = Depends(irmas), db: Session = Depends(get_db)):
        return {**visao(db, chave_loja), "outros_caixas": len(outras)}

    @router.get(prefixo + "/barras/{codigo}")
    def produto_pelo_codigo(codigo: str, _loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        """Nome, grupo e NCM que as lojas usam para um código de barras (backend/base_produtos.py)."""
        from backend import base_produtos
        return base_produtos.responder(db, codigo)

    @router.get(prefixo + "/duplicados")
    def duplicados(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        dados, quando = secao(db, chave_loja, "cadastro:produtos")
        if dados is None:
            raise HTTPException(status_code=404, detail="A loja ainda não enviou o cadastro de produtos.")
        campos = dados.get("campos") or []
        produtos = [dict(zip(campos, linha)) for linha in (dados.get("linhas") or []) if isinstance(linha, (list, tuple))]
        return {"grupos": achar_duplicados(produtos), "atualizado_em": quando}

    @router.get(prefixo + "/cadastro/{entidade}")
    def listar(entidade: str, busca: str = "", pagina: int = 1, inativos: int = 1, filtro: str = "", ordem: str = "",
               desc: int = 0, todas: int = 0,
               chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return cadastro(db, chave_loja, entidade, busca[:80], pagina, bool(inativos), filtro[:30], ordem[:40],
                        bool(desc), bool(todas))

    @router.get(prefixo + "/codigo-barras/{gtin}")
    def codigo_barras(gtin: str, chave_loja: str = Depends(loja_da_sessao)):
        return consultar_gtin(gtin[:20])

    @router.get(prefixo + "/impressora")
    def impressora(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        dados, quando = secao(db, chave_loja, "impressora")
        return {"impressora": dados or {}, "sincronizado": dados is not None, "atualizado_em": quando}

    @router.get(prefixo + "/combos")
    def combos(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        """Combos e montagens que o caixa mandou. Caixa antes da 1.14.27 não manda: lista vazia e `sincronizado` falso."""
        dados, quando = secao(db, chave_loja, "combos")
        linhas = (dados or {}).get("linhas") if isinstance(dados, dict) else None
        return {"linhas": linhas if isinstance(linhas, list) else [], "sincronizado": isinstance(linhas, list),
                "atualizado_em": quando}

    @router.get(prefixo + "/fichas")
    def fichas(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return fichas_da_loja(db, chave_loja)

    # ---- IA (mesma cota da loja que o caixa usa; o fornecedor liga e define a cota na central)
    @router.get(prefixo + "/ia")
    def ia_situacao(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        from backend import ia
        dados = ia.situacao(db, chave_loja)
        db.commit()
        if autor != "fornecedor":
            dados.pop("custo_mes_usd", None)        # custo é assunto do fornecedor
        return dados

    @router.post(prefixo + "/ia/foto")
    def ia_foto(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        """Foto de nota de compra, lista de preços ou prateleira -> linhas para conferir e mandar ao caixa."""
        from backend import ia
        lido = ia.ler_foto(db, chave_loja, corpo)
        return {"tipo_imagem": lido["tipo_imagem"], "linhas": ia.linhas_para_importar(lido["produtos"])}

    @router.post(prefixo + "/ia/nomes")
    def ia_nomes(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        from backend import ia
        return ia.padronizar_nomes(db, chave_loja, corpo)

    @router.post(prefixo + "/ia/enviar")
    def ia_enviar(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        """Manda ao caixa os produtos lidos pela IA, já conferidos na tela (mesma importação da planilha)."""
        linhas = corpo.get("linhas")
        if not isinstance(linhas, list) or not all(isinstance(l, dict) for l in linhas):
            raise HTTPException(status_code=422, detail="Nada para enviar.")
        limpas = [{c: re.sub(r"\s+", " ", str(l.get(c) or "")).strip()[:150] for c in CAMPOS_LOTE} for l in linhas]
        limpas = [l for l in limpas if l["nome"]]
        modo = corpo.get("modo_quantidade") or "substituir"
        comando = criar(db, chave_loja, {"tipo": "produtos.importar",
                                         "dados": {"linhas": limpas, "modo_quantidade": modo},
                                         "resumo": f"Cadastro com IA: {len(limpas)} produto(s)"},
                        autor, liberar_importacao=True)
        if ao_criar is not None:
            ao_criar(db, chave_loja, comando)
        return {"comando": publico(comando)}

    @router.get(prefixo + "/financeiro")
    def contas(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return financeiro(db, chave_loja)

    @router.post(prefixo + "/caderno/planilha")
    def caderno_planilha(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        """Prévia das vendas do caderno: lê a planilha e confere os produtos com o cadastro do caixa."""
        from backend import vendas_caderno
        lido = vendas_caderno.ler(corpo.get("nome", ""), corpo.get("conteudo", ""))
        espelho, _ = secao(db, chave_loja, "cadastro:produtos")
        lido.update(vendas_caderno.conferir_produtos(lido["vendas"], espelho))
        return lido

    caixa_ao_vivo.rotas(router, prefixo, loja_da_sessao)
    codigos_proprios.rotas(router, prefixo, loja_da_sessao, autor, ao_criar, irmas)

    @router.get(prefixo + "/comandos")
    def fila(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return historico(db, chave_loja)

    @router.post(prefixo + "/comandos")
    def pedir(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), outras: list = Depends(irmas),
              db: Session = Depends(get_db)):
        """`todas`: o produto salvo aqui vale também nos outros caixas da rede."""
        comando = criar(db, chave_loja, corpo, autor)
        if ao_criar is not None:
            ao_criar(db, chave_loja, comando)
        resposta = {"comando": publico(comando)}
        if corpo.get("todas") and outras and corpo.get("tipo") == "cadastro.salvar":
            from backend import rede_produtos
            resposta["outros_caixas"] = rede_produtos.espalhar(db, chave_loja, outras, corpo["dados"], autor,
                                                               comando.resumo, ao_criar)
        return resposta

    @router.get(prefixo + "/contagem/produtos")
    def produtos_da_contagem(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return estoque_loja.produtos_da_contagem(db, chave_loja)

    @router.post(prefixo + "/contagem")
    def aplicar_contagem(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao),
                         db: Session = Depends(get_db)):
        """Contagem feita no celular (a câmera lê o código de barras): a quantidade é o que existe de verdade na prateleira. Confere
        tudo antes de pôr o primeiro na fila: contagem com erro, ou que não cabe na fila, não entra pela metade."""
        return estoque_loja.contar(db, chave_loja, corpo, autor, ao_criar)

    estoque_loja.rotas(router, prefixo, loja_da_sessao, autor, ao_criar, irmas)

    @router.delete(prefixo + "/comandos/{comando_id}")
    def desistir(comando_id: int, chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        cancelar(db, chave_loja, comando_id)
        return {"cancelado": True}

    @router.post(prefixo + "/comandos/{comando_id}/reenviar")
    def reenviar_comando(comando_id: int, chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        comando = reenviar(db, chave_loja, comando_id, autor)
        if ao_criar is not None:
            ao_criar(db, chave_loja, comando)
        return {"comando": publico(comando)}


def instalar(app: FastAPI, Loja, autenticar) -> APIRouter:
    """Rotas do dono e do caixa. As do fornecedor entram por `instalar_fornecedor`, chamada pela central."""
    from backend import estoque_loja                  # traz as tabelas da compra antes do create_all
    from backend.painel import PainelSessao, lojas_do_dono, sessao_do_dono
    Base.metadata.create_all(bind=engine)
    garantir_colunas()
    router = APIRouter()

    def loja_do_dono(sessao: PainelSessao = Depends(sessao_do_dono), db: Session = Depends(get_db)) -> str:
        loja = db.query(Loja).filter(Loja.chave_loja == sessao.chave_loja).first()
        if loja is None or not loja.ativa:
            raise HTTPException(status_code=401, detail="Sessão inválida ou vencida. Entre de novo.")
        return sessao.chave_loja

    def loja_do_caixa(acesso=Depends(autenticar)) -> str:
        if acesso.admin:
            raise HTTPException(status_code=403, detail="Use o token da loja para a retaguarda.")
        return acesso.loja

    def outras_do_dono(request: Request, sessao: PainelSessao = Depends(sessao_do_dono), db: Session = Depends(get_db)) -> list:
        return [c for c in lojas_do_dono(request, sessao, db) if c != sessao.chave_loja]

    _rotas_de_leitura_e_escrita(router, "/v1/painel/retaguarda", loja_do_dono, "dono", irmas=outras_do_dono)

    # ---- caixa da loja (token da loja)
    @router.post("/v1/retaguarda/espelho")
    async def subir_espelho(request: Request, chave_loja: str = Depends(loja_do_caixa), db: Session = Depends(get_db)):
        """Uma seção por chamada: {secao, digital, dados}. Ou {remover: [seções]} para o que a loja deixou de usar."""
        bruto = await request.body()
        if len(bruto) > LIMITE_SECAO_BYTES + 4096:
            raise HTTPException(status_code=413, detail="Seção do espelho grande demais.")
        try:
            corpo = json.loads(bruto)
        except ValueError:
            raise HTTPException(status_code=422, detail="Espelho inválido.") from None
        if not isinstance(corpo, dict):
            raise HTTPException(status_code=422, detail="Espelho inválido.")
        remover = corpo.get("remover")
        if isinstance(remover, list):
            nomes = [n for n in remover if isinstance(n, str) and SECAO_VALIDA.match(n)]
            if nomes:
                db.query(RetaguardaEspelho).filter(RetaguardaEspelho.chave_loja == chave_loja,
                                                   RetaguardaEspelho.secao.in_(nomes)).delete(synchronize_session=False)
        nome = corpo.get("secao")
        if nome is not None:
            if not isinstance(nome, str) or not SECAO_VALIDA.match(nome) or not isinstance(corpo.get("dados"), dict):
                raise HTTPException(status_code=422, detail="Seção do espelho inválida.")
            linha = db.query(RetaguardaEspelho).filter_by(chave_loja=chave_loja, secao=nome).first()
            if linha is None:
                if db.query(RetaguardaEspelho.id).filter_by(chave_loja=chave_loja).count() >= LIMITE_SECOES:
                    raise HTTPException(status_code=409, detail="Seções demais no espelho desta loja.")
                linha = RetaguardaEspelho(chave_loja=chave_loja, secao=nome, dados="", atualizado_em=_agora())
                db.add(linha)
            linha.dados = _guardar_json(corpo["dados"])
            linha.digital = str(corpo.get("digital") or "")[:64]
            linha.atualizado_em = _agora()
        db.commit()
        resposta = {"guardada": True, "retaguarda_pendentes": pendentes(db, chave_loja)}
        if nome == "estoque":                            # o caixa precisa saber se divide a prateleira com outro
            resposta["prateleira"] = estoque_loja.vizinhos(db, chave_loja)
        return resposta

    @router.get("/v1/retaguarda/comandos")
    def buscar(chave_loja: str = Depends(loja_do_caixa), db: Session = Depends(get_db)):
        """Os comandos pendentes, mais antigos primeiro. Continuam pendentes até o caixa contar o resultado."""
        caixa_ao_vivo.vencer(db, chave_loja)
        fila = (db.query(RetaguardaComando).filter_by(chave_loja=chave_loja, situacao="pendente")
                .order_by(RetaguardaComando.id).limit(LOTE_ENTREGA).all())
        saida = []
        for c in fila:
            try:
                dados = json.loads(c.dados)
            except ValueError:
                dados = {}
            saida.append({"id": c.id, "tipo": c.tipo, "dados": dados, "resumo": c.resumo, "autor": c.autor,
                          "criado_em": c.criado_em})
        return {"comandos": saida, "restantes": max(pendentes(db, chave_loja) - len(saida), 0)}

    @router.post("/v1/retaguarda/confirmar")
    def confirmar(corpo: dict = Body(...), chave_loja: str = Depends(loja_do_caixa), db: Session = Depends(get_db)):
        """`resultados`: [{id, situacao: aplicado|recusado, detalhe, novo_id}]."""
        resultados = corpo.get("resultados") or []
        if not isinstance(resultados, list) or len(resultados) > 200:
            raise HTTPException(status_code=422, detail="Confirmação inválida.")
        agora, confirmados = _agora(), []
        for item in resultados:
            if not isinstance(item, dict) or type(item.get("id")) is not int or item.get("situacao") not in SITUACOES_FINAIS:
                continue
            comando = db.query(RetaguardaComando).filter_by(id=item["id"], chave_loja=chave_loja).first()
            if comando is None:
                confirmados.append(item["id"])           # cancelado na nuvem: o caixa pode parar de avisar
                continue
            if comando.situacao == "pendente":
                comando.situacao, comando.situacao_em = item["situacao"], agora
                comando.detalhe = str(item.get("detalhe") or "")[:300]
                comando.novo_id = item["novo_id"] if type(item.get("novo_id")) is int else None
                if comando.situacao == "recusado":
                    _liberar_cupom(db, comando)
                limite = caixa_ao_vivo.COM_RESULTADO.get(comando.tipo)
                if limite and isinstance(item.get("resultado"), str):
                    comando.resultado = _guardar_json(item["resultado"][:limite])
                try:                                     # a senha digitada não fica guardada depois de entregue
                    comando.dados = json.dumps(_sem_senha(json.loads(comando.dados)), ensure_ascii=False,
                                               separators=(",", ":"))
                except ValueError:
                    pass
            confirmados.append(item["id"])
        db.commit()
        return {"confirmados": list(dict.fromkeys(confirmados))}

    app.include_router(router)

    # ---- a página: /retaguarda/ serve ao dono (sessão do painel) e ao fornecedor (/retaguarda/?loja=CHAVE, sessão da central).
    if PASTA_WEB.is_dir():
        @app.get("/retaguarda", include_in_schema=False)
        def retaguarda_raiz():
            return RedirectResponse(url="/retaguarda/")

        @app.get("/retaguarda/", include_in_schema=False)
        def retaguarda_index():
            return FileResponse(PASTA_WEB / "index.html", headers={"Cache-Control": "no-cache"})

        app.mount("/retaguarda", StaticFiles(directory=str(PASTA_WEB)), name="retaguarda")
    return router


def ler_planilha(nome: str, conteudo_b64: str) -> list[dict]:
    """Planilha (CSV ou Excel) enviada pela central -> linhas com as colunas que o caixa importa. Pelas mesmas regras de
    leitura do caixa (títulos reconhecidos: Produto, Preço, Quantidade...)."""
    from src.controllers.importacao_produtos import ler_tabela_dados, promover_codigo_de_barras
    from src.core.erros import ErroNegocio
    try:
        dados = base64.b64decode(conteudo_b64 or "", validate=True)
    except ValueError:
        raise HTTPException(status_code=422, detail="Arquivo inválido.") from None
    if not dados or len(dados) > LIMITE_PLANILHA_BYTES:
        raise HTTPException(status_code=413, detail="Planilha vazia ou maior que 3 MB.")
    try:
        tabela = promover_codigo_de_barras(ler_tabela_dados(dados, str(nome or "planilha.csv")))
    except ErroNegocio as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from None
    return [{c: str(l.get(c) or "") for c in CAMPOS_LOTE} for l in tabela]


def _servico_publico(s: RetaguardaServico) -> dict:
    return {"id": s.id, "descricao": s.descricao, "valor_cent": s.valor_cent, "criado_em": s.criado_em,
            "pago_em": s.pago_em, "pix_copia_cola": s.pix_copia_cola, "pix_url": s.pix_url}


REFERENCIA_SERVICO = "servico-"


def _texto_servico(nome_loja: str, s: RetaguardaServico) -> str:
    valor = f"R$ {s.valor_cent / 100:.2f}".replace(".", ",")
    linhas = [f"WB SISTEMAS: {s.descricao}", f"Loja: {nome_loja}", f"Valor: {valor}"]
    if s.pix_copia_cola:
        linhas += ["Pix copia e cola:", s.pix_copia_cola]
    return "\n".join(linhas)


def gerar_pix_servico(db: Session, servico: RetaguardaServico) -> RetaguardaServico:
    """Pix do Mercado Pago para o serviço, uma vez só (idempotente). O pagador é o e-mail do plano da loja."""
    from backend import cobranca_mercadopago as mp
    if servico.pago_em:
        raise HTTPException(status_code=409, detail="Este serviço já foi pago.")
    if servico.pix_copia_cola:
        return servico
    plano = db.query(mp.Plano).filter_by(chave_loja=servico.chave_loja).first()
    if plano is None or not plano.email_pagador:
        raise HTTPException(status_code=422, detail="Loja sem e-mail de cobrança: cadastre a mensalidade dela primeiro.")
    referencia = f"{REFERENCIA_SERVICO}{servico.id}"
    corpo = {
        "transaction_amount": mp.reais(servico.valor_cent),
        "description": f"Serviço WillPDV {servico.chave_loja}: {servico.descricao}"[:200],
        "payment_method_id": "pix",
        "date_of_expiration": mp._iso_mp(datetime.now().astimezone() + timedelta(days=7)),
        "external_reference": referencia,
        "payer": {"email": plano.email_pagador},
        "metadata": {"chave_loja": servico.chave_loja, "servico": servico.id},
    }
    notificacao = mp.url_notificacao()
    if notificacao:
        corpo["notification_url"] = notificacao
    try:
        resposta = mp.requisitar("POST", "/v1/payments", corpo, idempotencia=f"willpdv-{referencia}")
    except mp.ErroCobranca as erro:
        raise HTTPException(status_code=502, detail=str(erro)[:200]) from None
    transacao = ((resposta.get("point_of_interaction") or {}).get("transaction_data") or {})
    codigo = transacao.get("qr_code")
    if not isinstance(codigo, str) or len(codigo) < 10:
        raise HTTPException(status_code=502, detail="Mercado Pago não devolveu o Pix copia e cola.")
    servico.pix_id = mp._id_pagamento(resposta.get("id"))
    servico.pix_copia_cola = codigo
    servico.pix_url = mp._https(transacao.get("ticket_url"))
    db.commit()
    return servico


def aplicar_pagamento_servico(db: Session, dados: dict) -> str:
    """Webhook ou conferência: dá baixa no serviço quando o Pix aprovado tem o valor certo. Chamada pela cobrança."""
    from backend import cobranca_mercadopago as mp
    referencia = str(dados.get("external_reference") or "")
    try:
        ident = int(referencia[len(REFERENCIA_SERVICO):])
    except ValueError:
        return "desconhecida"
    servico = db.get(RetaguardaServico, ident)
    if servico is None:
        return "desconhecida"
    try:
        valor = mp.centavos(dados.get("transaction_amount"))
    except mp.ErroCobranca:
        valor = 0
    aprovado = (dados.get("status") == mp.APROVADO and not mp._estornado(dados) and valor == servico.valor_cent
                and dados.get("currency_id", "BRL") == "BRL")
    if aprovado and not servico.pago_em:
        servico.pago_em = _agora()
        db.commit()
    return "processado" if aprovado else "pendente"


def _preco_publico(p: PrecoServico) -> dict:
    return {"id": p.id, "descricao": p.descricao, "valor_cent": p.valor_cent, "por_unidade": bool(p.por_unidade)}


def _valor_valido(valor) -> bool:
    return isinstance(valor, int) and not isinstance(valor, bool) and 0 < valor <= 10_000_000


def instalar_fornecedor(app: FastAPI, sessao, obter, auditar) -> APIRouter:
    """Rotas da central: o fornecedor mexe em qualquer loja. Cada alteração pedida entra na auditoria da central."""
    router = APIRouter()
    prefixo = "/v1/fornecedor/lojas/{chave}/retaguarda"

    def loja_escolhida(chave: str, _=Depends(sessao), db: Session = Depends(get_db)) -> str:
        return obter(db, chave).chave_loja

    def registrar(db: Session, chave_loja: str, comando: RetaguardaComando) -> None:
        auditar(db, "retaguarda", chave_loja, f"{comando.tipo}: {comando.resumo}"[:500])
        db.commit()

    @router.post(prefixo + "/planilha")
    def planilha(corpo: dict = Body(...), chave_loja: str = Depends(loja_escolhida)):
        linhas = ler_planilha(corpo.get("nome", ""), corpo.get("conteudo", ""))
        return {"linhas": linhas, "lote": LIMITE_LOTE}

    @router.get(prefixo + "/servicos")
    def servicos(chave_loja: str = Depends(loja_escolhida), db: Session = Depends(get_db)):
        lista = (db.query(RetaguardaServico).filter_by(chave_loja=chave_loja)
                 .order_by(RetaguardaServico.id.desc()).limit(100).all())
        return {"servicos": [_servico_publico(s) for s in lista],
                "a_receber_cent": sum(s.valor_cent for s in lista if not s.pago_em)}

    @router.post(prefixo + "/servicos")
    def novo_servico(corpo: dict = Body(...), chave_loja: str = Depends(loja_escolhida), db: Session = Depends(get_db)):
        descricao = re.sub(r"\s+", " ", str(corpo.get("descricao") or "")).strip()[:200]
        valor = corpo.get("valor_cent")
        if not descricao or not isinstance(valor, int) or isinstance(valor, bool) or not 0 < valor <= 10_000_000:
            raise HTTPException(status_code=422, detail="Informe a descrição e um valor maior que zero.")
        servico = RetaguardaServico(chave_loja=chave_loja, descricao=descricao, valor_cent=valor, criado_em=_agora())
        db.add(servico)
        db.commit()
        auditar(db, "servico", chave_loja, f"{descricao} ({valor / 100:.2f})"[:500])
        db.commit()
        return {"servico": _servico_publico(servico)}

    @router.get("/v1/fornecedor/servicos/a-receber")
    def a_receber(_=Depends(sessao), db: Session = Depends(get_db)):
        """Serviços ainda não pagos de todas as lojas, somados por loja (para a tela inicial da central)."""
        from sqlalchemy import func
        linhas = (db.query(RetaguardaServico.chave_loja, func.count(RetaguardaServico.id), func.sum(RetaguardaServico.valor_cent))
                  .filter(RetaguardaServico.pago_em.is_(None)).group_by(RetaguardaServico.chave_loja).all())
        lojas = [{"chave": c, "servicos": n, "valor_cent": int(v or 0)} for c, n, v in linhas]
        return {"lojas": sorted(lojas, key=lambda x: -x["valor_cent"]), "total_cent": sum(l["valor_cent"] for l in lojas)}

    @router.get("/v1/fornecedor/servicos/catalogo")
    def catalogo(tipo: str = "adega", _=Depends(sessao)):
        from src.controllers.catalogo import CATALOGOS
        if tipo not in CATALOGOS:
            raise HTTPException(422, "Catálogo desconhecido: " + ", ".join(CATALOGOS) + ".")
        linhas = [{**{c: "" for c in CAMPOS_LOTE}, "nome": i.nome, "grupo": i.subgrupo, "ncm": i.ncm, "unidade": "UN"}
                  for i in CATALOGOS[tipo].itens]
        return {"linhas": linhas}

    @router.get("/v1/fornecedor/servicos/precos")
    def precos(_=Depends(sessao), db: Session = Depends(get_db)):
        return {"precos": [_preco_publico(p) for p in db.query(PrecoServico).order_by(PrecoServico.descricao).all()]}

    @router.post("/v1/fornecedor/servicos/precos")
    def novo_preco(corpo: dict = Body(...), _=Depends(sessao), db: Session = Depends(get_db)):
        descricao = re.sub(r"\s+", " ", str(corpo.get("descricao") or "")).strip()[:120]
        if not descricao or not _valor_valido(corpo.get("valor_cent")):
            raise HTTPException(status_code=422, detail="Informe a descrição e um valor maior que zero.")
        preco = PrecoServico(descricao=descricao, valor_cent=corpo["valor_cent"], por_unidade=int(bool(corpo.get("por_unidade"))))
        db.add(preco)
        db.commit()
        return {"preco": _preco_publico(preco)}

    @router.post("/v1/fornecedor/servicos/precos/{preco_id}/excluir")
    def excluir_preco(preco_id: int, _=Depends(sessao), db: Session = Depends(get_db)):
        db.query(PrecoServico).filter_by(id=preco_id).delete()
        db.commit()
        return {"excluido": True}

    @router.post(prefixo + "/servicos/{servico_id}/pix")
    def pix_do_servico(servico_id: int, chave_loja: str = Depends(loja_escolhida), db: Session = Depends(get_db)):
        servico = db.query(RetaguardaServico).filter_by(id=servico_id, chave_loja=chave_loja).first()
        if servico is None:
            raise HTTPException(status_code=404, detail="Serviço não encontrado.")
        servico = gerar_pix_servico(db, servico)
        from backend import cobranca_mercadopago as mp
        plano = db.query(mp.Plano).filter_by(chave_loja=chave_loja).first()
        texto = _texto_servico(obter(db, chave_loja).nome or chave_loja, servico)
        whatsapp = mp.link_whatsapp(plano.whatsapp, texto) if plano is not None and plano.whatsapp else None
        return {"servico": _servico_publico(servico), "texto": texto, "whatsapp": whatsapp}

    @router.post(prefixo + "/servicos/{servico_id}/conferir")
    def conferir_servico(servico_id: int, chave_loja: str = Depends(loja_escolhida), db: Session = Depends(get_db)):
        from backend import cobranca_mercadopago as mp
        servico = db.query(RetaguardaServico).filter_by(id=servico_id, chave_loja=chave_loja).first()
        if servico is None:
            raise HTTPException(status_code=404, detail="Serviço não encontrado.")
        if servico.pix_id and not servico.pago_em:
            try:
                aplicar_pagamento_servico(db, mp.obter_pagamento(servico.pix_id))
            except mp.ErroCobranca as erro:
                raise HTTPException(status_code=502, detail=str(erro)[:200]) from None
        return {"servico": _servico_publico(servico)}

    @router.post(prefixo + "/servicos/{servico_id}/pago")
    def servico_pago(servico_id: int, chave_loja: str = Depends(loja_escolhida), db: Session = Depends(get_db)):
        servico = db.query(RetaguardaServico).filter_by(id=servico_id, chave_loja=chave_loja).first()
        if servico is None:
            raise HTTPException(status_code=404, detail="Serviço não encontrado.")
        if not servico.pago_em:
            servico.pago_em = _agora()
            auditar(db, "servico_pago", chave_loja, servico.descricao[:500])
            db.commit()
        return {"servico": _servico_publico(servico)}

    def outras_da_rede(chave_loja: str = Depends(loja_escolhida), db: Session = Depends(get_db)) -> list:
        from backend.rede_produtos import irmas_da_loja
        return irmas_da_loja(db, chave_loja)

    _rotas_de_leitura_e_escrita(router, prefixo, loja_escolhida, "fornecedor", registrar, irmas=outras_da_rede)
    app.include_router(router)
    return router
