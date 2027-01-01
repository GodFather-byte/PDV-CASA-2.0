"""O estoque no celular do dono: o que contar, o que vai faltar, o que comprar e a compra que entra pelo QR do cupom.

O caixa faz as contas dele e manda a seção `estoque` do espelho (`EstoqueInteligente.para_a_nuvem`). Aqui a nuvem soma os caixas
da mesma loja física, que dividem a prateleira: cada um só baixa o que ele vende, então o saldo de verdade é a soma, e a venda
esperada também. As fórmulas são as mesmas do caixa (`src/core/estoque_inteligente.py`).

Nada muda direto no caixa: contagem e compra viram comando da retaguarda, conferido de novo por ele.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends, HTTPException, Query
from sqlalchemy import Column, Float, Integer, String, UniqueConstraint
from sqlalchemy.orm import Session

from backend.database import Base, get_db, soltar
from src.core import cupom_fiscal, nomes_parecidos
from src.core import estoque_inteligente as ei
from src.core.erros import ErroNegocio

DIAS_PARADO = 3                     # caixa que não manda notícia há mais que isto fica fora da soma: o saldo dele é velho
LIMITE_ITENS = 250
LIMITE_CONTAGEM = 250
NAO_LANCAR = 0                      # produto_id de um item que a loja disse que não é mercadoria (detergente, sacola)
FORA_DA_COMPRA = re.compile(r"(DOSES?|COMBO|COPAO|BALDE|DRINK|CAIPI\w*)\b")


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
        return ei.Vendedor(ei.Ritmo(_num(l.get("media")), _num(l.get("variancia")), 0), self.pesos, _num(l.get("vendido_hoje")))


def fotos_da_loja(db: Session, chave: str, irmas: list[str]) -> tuple[Foto, list[Foto], list[dict]]:
    """(este caixa, os outros do mesmo endereço que estão em dia, os que ficaram de fora com a data da última notícia)."""
    from backend.main import Loja
    from backend.rede_produtos import norma
    lojas = {l.chave_loja: l for l in db.query(Loja).filter(Loja.chave_loja.in_([chave, *irmas]))}
    esta = lojas.get(chave)
    principal = Foto(db, chave, esta.nome if esta else "")
    lugar = norma(esta.unidade) if esta is not None and esta.unidade else ""
    juntos, fora = [], []
    for outra in irmas if lugar else []:
        loja = lojas.get(outra)
        if loja is None or not loja.ativa or norma(loja.unidade) != lugar:
            continue
        foto = Foto(db, outra, loja.nome)
        if foto.recente(_agora()):
            juntos.append(foto)
        else:
            fora.append({"nome": loja.nome, "desde": foto.contas_em or foto.produtos_em})
    return principal, juntos, fora


def itens(principal: Foto, juntos: list[Foto]) -> list[ei.Item]:
    """Os produtos deste caixa com o saldo e a venda dos outros caixas da loja somados."""
    saida = []
    for p in principal.ativos():
        if not p.get("controla_estoque") or FORA_DA_COMPRA.match(nomes_parecidos.sem_acento(p.get("nome"))):
            continue
        conta = principal.linhas.get(p["id"]) or {}
        saldo, duvidoso, valor = _num(p.get("qt_atual")), bool(conta.get("duvidoso")), _int(conta.get("valor_dia_cent"))
        vendedores = [principal.vendedor(p["id"])]
        for outro in juntos:
            la = outro.achar(p)
            if la is None or not la.get("controla_estoque"):
                continue
            conta_la = outro.linhas.get(la["id"]) or {}
            saldo += _num(la.get("qt_atual"))
            duvidoso = duvidoso or bool(conta_la.get("duvidoso"))
            valor += _int(conta_la.get("valor_dia_cent"))
            vendedores.append(outro.vendedor(la["id"]))
        saida.append(ei.Item(
            p["id"], str(p.get("nome") or ""), round(saldo, 3), vendedores, "UN", str(p.get("codigo") or ""),
            _num(p.get("estoque_minimo")), _int(p.get("custo_medio_cent")) or _int(p.get("ult_preco_cent")), valor,
            duvidoso or saldo < 0, _num(conta.get("a_caminho")), str(conta.get("fardo") or ""), _int(conta.get("por_fardo")), None,
            str(conta.get("fornecedor") or "")))
    return saida


def quadro(db: Session, chave: str, irmas: list[str]) -> dict:
    """A página inicial do estoque: a nota, a lista de hoje, o que falta, o dinheiro e o que consertar."""
    principal, juntos, fora = fotos_da_loja(db, chave, irmas)
    if not principal.contas:
        return {"pronto": False}
    lista = itens(principal, juntos)
    hoje = str(principal.contas.get("hoje") or _agora().strftime("%Y-%m-%d"))
    compra = ei.montar_compra(lista, hoje)
    contar = [{"produto_id": c.get("id"), "nome": (principal.produtos.get(c.get("id")) or {}).get("nome") or "produto",
               "motivo": str(c.get("motivo") or ""), "situacao": c.get("situacao"), "fracao": bool(c.get("fracao"))}
              for c in principal.contas.get("contar") or [] if isinstance(c, dict)]
    return {"pronto": True, "atualizado_em": principal.contas_em, "hoje": hoje, "conferido": _int(principal.contas.get("conferido")),
            "contar": contar, "faltar": ei.vai_faltar(lista, hoje), "comprar_cent": compra["certo_cent"],
            "comprar_duvidosos": compra["duvidosos"], "dinheiro": principal.contas.get("dinheiro") or {},
            "raio_x": principal.contas.get("raio_x") or [],
            "caixas": [principal.nome, *(f.nome for f in juntos)], "fora": fora}


def lista_de_compra(db: Session, chave: str, irmas: list[str], **opcoes) -> dict:
    principal, juntos, _ = fotos_da_loja(db, chave, irmas)
    if not principal.contas:
        raise HTTPException(status_code=409, detail="O caixa desta loja ainda não manda as contas do estoque. Atualize o programa "
                                                    "da loja e abra o caixa uma vez.")
    hoje = str(principal.contas.get("hoje") or _agora().strftime("%Y-%m-%d"))
    try:
        return {**ei.montar_compra(itens(principal, juntos), hoje, **opcoes), "loja": principal.nome}
    except ErroNegocio as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from None


# ---------------------------------------------------------------- contagem pelo celular
def contar(db: Session, chave: str, irmas: list[str], corpo: dict, autor: str, ao_criar=None) -> dict:
    """Cada produto contado vira um movimento de contagem, com a hora em que a prateleira foi olhada. Loja com dois caixas na
    mesma prateleira: o total contado é dividido entre eles pelo quanto cada um vende, e a soma continua certa."""
    from backend import retaguarda
    pedidos = corpo.get("itens")
    if not isinstance(pedidos, list) or not 0 < len(pedidos) <= LIMITE_CONTAGEM:
        raise HTTPException(status_code=422, detail=f"Envie de 1 a {LIMITE_CONTAGEM} produtos contados por vez.")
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
    principal, juntos, _ = fotos_da_loja(db, chave, irmas)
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
    """O que pode receber uma compra: fora dose, combo e o que é montado com outros produtos."""
    from backend import retaguarda
    foto = Foto(db, chave)
    combos, _ = retaguarda.secao(db, chave, "combos")
    montados = {c.get("id") for c in (combos or {}).get("linhas") or [] if isinstance(c, dict)}
    return {i: p for i, p in foto.produtos.items()
            if p.get("ativo", 1) and i not in montados and not FORA_DA_COMPRA.match(nomes_parecidos.sem_acento(p.get("nome")))}


def _chave_do_item(item: dict) -> str:
    """O código do fornecedor; a nota lida por foto pode vir sem código, e aí vale o nome."""
    return (re.sub(r"[^\w.-]", "", str(item.get("codigo") or "")) or " ".join(nomes_parecidos.sem_acento(item.get("nome")).split()))[:50]


def casar(db: Session, chave: str, compra: dict) -> dict:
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
    compra["ja_lancada"] = bool(compra.get("chave")) and db.query(CompraLancada.id).filter_by(
        chave_loja=chave, chave=compra["chave"]).first() is not None
    return compra


def ler_cupom(db: Session, chave: str, corpo: dict, consultar=None) -> dict:
    try:
        codigo = cupom_fiscal.ler_codigo(str(corpo.get("codigo") or "")[:600])
        soltar(db)                                       # a Fazenda pode demorar: a conexão não espera por ela
        compra = (consultar or cupom_fiscal.consultar)(codigo)
    except cupom_fiscal.CupomForaDoAr as erro:
        raise HTTPException(status_code=502, detail=str(erro)) from None
    except ErroNegocio as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from None
    return casar(db, chave, compra)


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
            "chave": chave, "data": data, "itens": itens_limpos}


def lancar(db: Session, chave: str, corpo: dict, autor: str, ao_criar=None) -> dict:
    """A compra conferida vira um comando só: no caixa ela entra inteira ou não entra."""
    from backend import retaguarda
    dados = validar_compra(corpo)
    produtos = _mercadorias(db, chave)
    estranho = next((i for i in dados["itens"] if i["produto_id"] is not None and i["produto_id"] not in produtos), None)
    if estranho is not None:
        raise HTTPException(status_code=422, detail=f"O produto escolhido para {estranho['nome'] or 'um item'} não está mais no cadastro.")
    if dados["chave"] and db.query(CompraLancada.id).filter_by(chave_loja=chave, chave=dados["chave"]).first() is not None:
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
    def ver(chave_loja: str = Depends(loja_da_sessao), outras: list = Depends(irmas), db: Session = Depends(get_db)):
        return quadro(db, chave_loja, outras)

    @router.get(prefixo + "/estoque/compra")
    def sugestao(dias: int = Query(7, ge=1, le=60), prazo: int = Query(0, ge=0, le=60), movimento: float = Query(1, ge=0.2, le=5),
                 folga: float = Query(ei.FOLGA, ge=0, le=3), orcamento_cent: int = Query(0, ge=0, le=1_000_000_000),
                 chave_loja: str = Depends(loja_da_sessao), outras: list = Depends(irmas), db: Session = Depends(get_db)):
        return lista_de_compra(db, chave_loja, outras, dias=dias, prazo=prazo, movimento=movimento, folga=folga,
                               orcamento_cent=orcamento_cent or None)

    @router.post(prefixo + "/estoque/contar")
    def contagem(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), outras: list = Depends(irmas),
                 db: Session = Depends(get_db)):
        return contar(db, chave_loja, outras, corpo, autor, ao_criar)

    @router.get(prefixo + "/compra/produtos")
    def produtos(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        """Para escolher o produto de um item: id, nome e código de barras do que pode receber compra."""
        return {"produtos": [{"id": i, "nome": p.get("nome") or "", "barras": str(p.get("cbarra") or "").strip(),
                              "codigo": str(p.get("codigo") or "")} for i, p in sorted(
                                  _mercadorias(db, chave_loja).items(), key=lambda par: str(par[1].get("nome") or ""))]}

    @router.post(prefixo + "/compra/cupom")
    def cupom(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return ler_cupom(db, chave_loja, corpo)

    @router.post(prefixo + "/compra/foto")
    def foto(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return ler_foto(db, chave_loja, corpo)

    @router.post(prefixo + "/compra")
    def entrada(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return lancar(db, chave_loja, corpo, autor, ao_criar)
