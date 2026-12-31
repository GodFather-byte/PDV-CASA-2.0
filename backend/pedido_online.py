"""Pedido online pelo cardápio (só Will Adega). O cliente monta o pedido no celular, a nuvem guarda e o caixa da adega
busca, aceita (vira uma entrega já preenchida) ou recusa. O WhatsApp do cliente abre com a mensagem pronta para a adega.

Rotas públicas (sem senha, pelo cardápio):
  POST /v1/cardapio/pedido               novo pedido; devolve o número e o link do WhatsApp
  GET  /v1/cardapio/pedido               situação de um pedido (loja + número + telefone)
Rotas do caixa (token da loja):
  GET  /v1/pedidos-online                pedidos novos da loja
  POST /v1/pedidos-online/{id}/aceitar
  POST /v1/pedidos-online/{id}/recusar   {"motivo": "..."}
  POST /v1/pedidos-online/{id}/pix       o caixa informa o Pix do pedido: código gerado, pago ou não pago

Pix pelo cardápio (pedido da mesa, `pagamento = "pix_online"`): a nuvem não guarda token nem fala com o Mercado Pago.
O pedido nasce com `pix.estado = "gerando"`; o caixa da loja gera a cobrança com o token dele e manda o copia e cola
(`aguardando`), depois avisa `pago` (ou que não foi pago, e o pedido é recusado). O caixa só oferece o pedido para
aceitar depois de pago.

A configuração (ligado, WhatsApp, bairros e taxas, mínimo, retirada) chega no envio do cardápio. Só vale para loja da
edição Will Adega: boate mostra o cardápio só para consulta. O preço aqui é uma estimativa; o caixa recalcula ao aceitar.
"""
from __future__ import annotations

import json
import math
import re
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Body, Depends, FastAPI, Header, HTTPException, Query
from sqlalchemy import Column, Integer, String, Text, UniqueConstraint
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.database import Base, engine, get_db
from src.core.formatacao import mult_cent

EDICAO = "willadega"  # migração legada: não atribuir esta edição a restaurantes
EDICOES_PEDIDO = frozenset({"willadega", "willrestaurante"})
# Pedido pelo QR da mesa (cai na conta da mesa): restaurante e adega com mesas (lanches e porções no local).
EDICOES_MESA = frozenset({"willadega", "willrestaurante"})
PAGAMENTOS = {"dinheiro": "Dinheiro", "pix": "Pix na entrega", "cartao": "Cartão na entrega",
              "na_mesa": "Acertar a conta no caixa", "pix_online": "Pix pago pelo cardápio"}
PIX_SEM_CODIGO_MIN = 2          # o caixa não gerou o Pix nesse tempo (fechado, sem internet): o pedido é desfeito
PIX_ESTADOS = ("gerando", "aguardando", "pago")
MAX_LINHAS = 40
MAX_QTD = 99
ABERTOS_POR_TELEFONE = 3        # pedidos ainda não respondidos pelo caixa, por telefone
POR_TELEFONE_HORA = 6
POR_LOJA_HORA = 120
_TEL = re.compile(r"\d{10,13}")
_CODIGO = re.compile(r"\d{1,14}")


class PedidoOnlineConfig(Base):
    """O que o caixa da adega publicou para o pedido online. Sem linha (ou desligado): só consulta."""
    __tablename__ = "pedido_online_config"
    chave_loja = Column(String, primary_key=True)
    dados = Column(Text, nullable=False, default="{}")
    atualizado_em = Column(String, nullable=False)


class PedidoOnline(Base):
    __tablename__ = "pedidos_online"
    __table_args__ = (UniqueConstraint("chave_loja", "numero", name="ux_pedido_online_numero"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    chave_loja = Column(String, nullable=False, index=True)
    numero = Column(Integer, nullable=False)
    telefone = Column(String, nullable=False, index=True)
    situacao = Column(String, nullable=False, default="novo")        # novo, aceito, recusado
    dados = Column(Text, nullable=False, default="{}")
    motivo = Column(String, nullable=True)
    criado_em = Column(String, nullable=False, index=True)
    atualizado_em = Column(String, nullable=False)


class _SemPedidos:
    """Lojas que acabaram de responder "nenhum pedido novo". Só memória deste processo."""
    TTL_SEG = 60

    def __init__(self):
        self._trava = threading.Lock()
        self._ate: dict[str, float] = {}
        self._chegadas = 0

    def vale(self, chave: str) -> bool:
        with self._trava:
            return self._ate.get(chave, 0) > time.monotonic()

    def antes_de_ler(self) -> int:
        with self._trava:
            return self._chegadas

    def anotar(self, chave: str, marca: int) -> None:
        with self._trava:
            if marca == self._chegadas:             # chegou pedido enquanto o banco era lido: não guarda o vazio
                self._ate[chave] = time.monotonic() + self.TTL_SEG

    def chegou(self, chave: str) -> None:
        with self._trava:
            self._chegadas += 1
            self._ate.pop(chave, None)

    def zerar(self) -> None:
        with self._trava:
            self._ate.clear()


sem_pedidos = _SemPedidos()


def _agora() -> datetime:
    return datetime.now()


def _txt(valor, limite: int) -> str:
    return " ".join(str(valor or "").split())[:limite]


def _int(valor, padrao: int = 0) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return padrao


def _so_digitos(valor) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def reais(cent: int) -> str:
    inteiro, centavos = divmod(abs(int(cent)), 100)
    return ("-" if cent < 0 else "") + "R$ " + f"{inteiro:,}".replace(",", ".") + f",{centavos:02d}"


def config_limpa(bruto) -> dict:
    """Só o que o cardápio mostra; nada do que vier a mais."""
    if not isinstance(bruto, dict) or not bruto.get("ligado"):
        return {"ligado": False}
    bairros = []
    for b in (bruto.get("bairros") or [])[:300]:
        if isinstance(b, dict) and _txt(b.get("nome"), 60):
            bairros.append({"nome": _txt(b.get("nome"), 60), "taxa_cent": max(0, min(_int(b.get("taxa_cent")), 100000))})
    whatsapp = _so_digitos(bruto.get("whatsapp"))
    return {
        "ligado": True,
        "whatsapp": whatsapp if _TEL.fullmatch(whatsapp) else "",
        "minimo_cent": max(0, min(_int(bruto.get("minimo_cent")), 10_000_000)),
        "taxa_padrao_cent": max(0, min(_int(bruto.get("taxa_padrao_cent")), 100000)),
        "retirada": bool(bruto.get("retirada", True)),
        "mesas": min(999, max(0, _int(bruto.get("mesas")))),
        "pix_online": bool(bruto.get("pix_online")),      # o caixa tem o Pix integrado ligado e aceita pagar pelo cardápio
        "bairros": bairros,
    }


def _edicao_cadastrada(loja) -> str:
    """Vazio na central é WillPDV, como no resto da nuvem. Pedido online exige willadega explícito."""
    from backend.licencas_fornecedor import edicao_da_loja
    return edicao_da_loja(loja)


def pode_pedir(loja, edicao_enviada) -> bool:
    """Os dois lados dizem Will Adega. Edição vazia ou willpdv não recebe pedido."""
    enviada = str(edicao_enviada or "").strip().lower()
    return enviada in EDICOES_PEDIDO and _edicao_cadastrada(loja) == enviada


def gravar_config(db: Session, loja, bruto, edicao_enviada) -> dict:
    """Chamado no envio do cardápio. Boate (ou cadastro de outra edição) fica sempre desligada."""
    cfg = config_limpa(bruto) if pode_pedir(loja, edicao_enviada) else {"ligado": False}
    if _edicao_cadastrada(loja) not in EDICOES_MESA and cfg.get("ligado"):
        cfg["mesas"] = 0
    linha = db.get(PedidoOnlineConfig, loja.chave_loja)
    if linha is None:
        linha = PedidoOnlineConfig(chave_loja=loja.chave_loja)
        db.add(linha)
    linha.dados = json.dumps(cfg, ensure_ascii=False)
    linha.atualizado_em = _agora().strftime("%Y-%m-%d %H:%M:%S")
    return cfg


def config_da_loja(db: Session, loja) -> dict:
    linha = db.get(PedidoOnlineConfig, loja.chave_loja)
    if linha is None:
        return {"ligado": False}
    try:
        cfg = json.loads(linha.dados or "{}")
    except ValueError:
        return {"ligado": False}
    if not isinstance(cfg, dict) or not cfg.get("ligado") or _edicao_cadastrada(loja) not in EDICOES_PEDIDO:
        return {"ligado": False}
    if _edicao_cadastrada(loja) not in EDICOES_MESA:
        cfg["mesas"] = 0
    return cfg


def config_publica(db: Session, loja) -> dict | None:
    """Para o cardápio: None quando não há pedido online (boate, desligado ou sem WhatsApp)."""
    cfg = config_da_loja(db, loja)
    if not cfg.get("ligado") or not cfg.get("whatsapp"):
        return None
    return {k: cfg[k] for k in ("minimo_cent", "taxa_padrao_cent", "retirada", "bairros")} | {
        "mesas": cfg.get("mesas", 0) if _edicao_cadastrada(loja) in EDICOES_MESA else 0,
        "pix_online": bool(cfg.get("pix_online")),
        "pagamentos": [{"chave": k, "nome": v} for k, v in PAGAMENTOS.items() if k not in ("na_mesa", "pix_online")]}


def texto_whatsapp(nome_loja: str, numero: int, d: dict) -> str:
    linhas = [f"*Pedido #{numero}* - {nome_loja}".strip(" -"), ""]
    for i in d["itens"]:
        qtd = i["qtd"]
        texto_qtd = str(int(qtd)) if float(qtd) == int(qtd) else str(qtd).replace(".", ",")
        temp = " gelada" if i.get("temperatura") == "gelada" else ""
        linhas.append(f"{texto_qtd}x {i['nome']}{temp} - {reais(mult_cent(i['preco_cent'], qtd))}")
        for o in i.get("opcoes", []):
            linhas.append(f"  + {o['nome']} ({reais(o['preco_cent'])})")
    linhas.append("")
    if d.get("mesa") and d.get("pagamento") == "pix_online":
        linhas.append(f"Mesa {d['mesa']} — pedido pago no Pix pelo cardápio")
    elif d.get("mesa"):
        linhas.append(f"Mesa {d['mesa']} — pedido aguardando confirmação do caixa")
    elif d["retirada"]:
        linhas.append("Retirar na loja")
    else:
        linhas.append(f"Entrega: {d['endereco']} - {d['bairro'] or 'bairro não informado'}")
        linhas.append(f"Taxa de entrega: {reais(d['taxa_cent'])}")
    if d.get("aviso"):
        linhas.append(d["aviso"])
    linhas.append(f"*Total: {reais(d['total_cent'])}*")
    pagamento = PAGAMENTOS[d["pagamento"]]
    if d["pagamento"] == "dinheiro" and d.get("troco_para_cent"):
        pagamento += f" (troco para {reais(d['troco_para_cent'])})"
    linhas.append(f"Pagamento: {pagamento}")
    if d.get("observacao"):
        linhas.append(f"Obs.: {d['observacao']}")
    linhas.append(f"{d['nome']} - {d['telefone']}")
    return "\n".join(linhas)


def montar_pedido(cfg: dict, catalogo: dict[str, dict], corpo: dict, quando: datetime | None = None) -> dict:
    """Valida o que o cliente mandou e calcula o total estimado com o preço do cardápio naquele momento."""
    from src.cardapio.preco import preco_para_cardapio
    mesa = corpo.get("mesa")
    if mesa is not None and (type(mesa) is not int or not 1 <= mesa <= cfg.get("mesas", 0)):
        raise HTTPException(status_code=422, detail="Esta mesa não está disponível para pedido online.")
    nome = _txt(corpo.get("nome"), 60)
    telefone = _so_digitos(corpo.get("telefone"))
    retirada = mesa is not None or (bool(corpo.get("retirada")) and cfg.get("retirada", True))
    endereco = _txt(corpo.get("endereco"), 160)
    bairro = _txt(corpo.get("bairro"), 60)
    pagamento = "na_mesa" if mesa is not None else str(corpo.get("pagamento") or "")
    if str(corpo.get("pagamento") or "") == "pix_online":
        # Por enquanto só no pedido da mesa: o Pix pago entra na conta dela quando o caixa aceita.
        if mesa is None or not cfg.get("pix_online"):
            raise HTTPException(status_code=422, detail="Esta loja não recebe Pix pelo cardápio neste pedido.")
        pagamento = "pix_online"
    if len(nome) < 2:
        raise HTTPException(status_code=422, detail="Informe o seu nome.")
    if not _TEL.fullmatch(telefone):
        raise HTTPException(status_code=422, detail="Informe o telefone com DDD (só números).")
    if not retirada and len(endereco) < 5:
        raise HTTPException(status_code=422, detail="Informe o endereço de entrega.")
    if pagamento not in PAGAMENTOS or (mesa is None and pagamento in ("na_mesa", "pix_online")):
        raise HTTPException(status_code=422, detail="Escolha a forma de pagamento.")
    linhas = corpo.get("itens")
    if not isinstance(linhas, list) or not linhas:
        raise HTTPException(status_code=422, detail="O carrinho está vazio.")
    if len(linhas) > MAX_LINHAS:
        raise HTTPException(status_code=422, detail=f"No máximo {MAX_LINHAS} produtos diferentes por pedido.")
    itens: dict[str, dict] = {}
    for linha in linhas:
        if not isinstance(linha, dict):
            raise HTTPException(status_code=422, detail="Item inválido.")
        codigo = str(linha.get("codigo") or "").strip()
        produto = catalogo.get(codigo) if _CODIGO.fullmatch(codigo) else None
        if produto is None:
            raise HTTPException(status_code=422, detail="Um produto do carrinho saiu do cardápio. Atualize a página.")
        if produto.get("esgotado"):
            raise HTTPException(status_code=422, detail=f"{produto['nome']} esgotou. Tire do carrinho para continuar.")
        fracionado = bool(produto.get("fracionado"))
        temperatura = str(linha.get("temperatura") or "natural")
        if temperatura not in ("natural", "gelada"):
            raise HTTPException(status_code=422, detail="Escolha natural ou gelada.")
        if temperatura == "gelada" and not produto.get("preco_gelada_cent"):
            raise HTTPException(status_code=422, detail=f"{produto['nome']} não tem preço gelado.")
        try:
            qtd = float(linha.get("qtd"))
        except (TypeError, ValueError):
            qtd = 0
        if isinstance(linha.get("qtd"), bool) or not math.isfinite(qtd):
            raise HTTPException(status_code=422, detail="Quantidade inválida.")
        if not fracionado:
            if qtd != int(qtd):
                raise HTTPException(status_code=422, detail=f"{produto['nome']} não aceita quantidade fracionada.")
            qtd = int(qtd)
        else:
            qtd = round(qtd, 4)
        if not 0 < qtd <= MAX_QTD:
            raise HTTPException(status_code=422, detail=f"Quantidade de 1 a {MAX_QTD} por produto.")
        cascos = _int(linha.get("cascos"), 0)
        if cascos < 0 or cascos > int(qtd):
            raise HTTPException(status_code=422, detail="Os cascos devolvidos não podem passar da quantidade.")
        if cascos and not produto.get("retornavel"):
            raise HTTPException(status_code=422, detail=f"{produto['nome']} não trabalha com casco.")
        if temperatura == "gelada":
            from src.controllers.produto_controller import ProdutoController
            preco = int(ProdutoController.regra_preco_gelada(produto, quando)["preco_cent"])
        else:
            preco = preco_para_cardapio(produto, quando)["preco_cent"]
        from src.core.opcoes_produto import selecionar
        try:
            escolhas = selecionar(produto.get("grupos_opcoes", []), linha.get("opcoes_ids"))
        except (ValueError, KeyError, TypeError) as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from None
        preco += sum(o["preco_cent"] for o in escolhas)
        ids = sorted(o["id"] for o in escolhas)
        chave_item = f"{codigo}|{temperatura}|" + ",".join(ids)
        atual = itens.get(chave_item)
        if atual:
            atual["qtd"] = min(MAX_QTD, round(atual["qtd"] + qtd, 4))
            atual["cascos"] = min(int(atual["qtd"]), atual["cascos"] + cascos)
        else:
            itens[chave_item] = {"codigo": codigo, "nome": produto["nome"], "qtd": qtd, "preco_cent": preco,
                                 "temperatura": temperatura, "cascos": cascos, "opcoes_ids": ids, "opcoes": escolhas}
    subtotal = sum(mult_cent(i["preco_cent"], i["qtd"]) for i in itens.values())
    if subtotal < cfg.get("minimo_cent", 0):
        raise HTTPException(status_code=422, detail=f"O pedido mínimo é {reais(cfg['minimo_cent'])}.")
    taxa = 0
    aviso = ""
    if not retirada:
        achado = next((b for b in cfg.get("bairros", []) if b["nome"].lower() == bairro.lower()), None)
        taxa = achado["taxa_cent"] if achado else cfg.get("taxa_padrao_cent", 0)
        if achado:
            bairro = achado["nome"]
        elif bairro:
            aviso = "Bairro não cadastrado: a entrega usa a taxa padrão."
        else:
            aviso = "Bairro não informado: a entrega usa a taxa padrão."
    troco = max(0, _int(corpo.get("troco_para_cent"))) if pagamento == "dinheiro" else 0
    total = subtotal + taxa
    if troco and troco < total:
        raise HTTPException(status_code=422, detail="O valor para troco é menor que o total.")
    return {
        **({"mesa": mesa} if mesa is not None else {}),
        "nome": nome, "telefone": telefone, "retirada": retirada, "endereco": "" if retirada else endereco,
        "bairro": "" if retirada else bairro, "pagamento": pagamento, "troco_para_cent": troco,
        "observacao": _txt(corpo.get("observacao"), 200), "aviso": aviso, "itens": list(itens.values()),
        "subtotal_cent": subtotal, "taxa_cent": taxa, "total_cent": total,
        **({"pix": {"estado": "gerando"}} if pagamento == "pix_online" else {}),
    }


def _dados(p: PedidoOnline) -> dict:
    try:
        dados = json.loads(p.dados or "{}")
    except ValueError:
        dados = {}
    return dados if isinstance(dados, dict) else {}


def _desfazer_pix(p: PedidoOnline, dados: dict, motivo: str) -> None:
    """O Pix não vai acontecer (não gerou, venceu, foi cancelado): o pedido sai da fila e o cliente vê o motivo."""
    dados["pix"] = {**(dados.get("pix") or {}), "estado": "falhou"}
    p.dados = json.dumps(dados, ensure_ascii=False)
    p.situacao = "recusado"
    p.motivo = motivo
    p.atualizado_em = _agora().strftime("%Y-%m-%d %H:%M:%S")


def vencer_pix_sem_codigo(db: Session, p: PedidoOnline) -> None:
    """Pedido esperando o caixa gerar o Pix há tempo demais: desfaz, para o cliente não ficar olhando a tela."""
    dados = _dados(p)
    pix = dados.get("pix") or {}
    if p.situacao != "novo" or pix.get("estado") != "gerando":
        return
    limite = (_agora() - timedelta(minutes=PIX_SEM_CODIGO_MIN)).strftime("%Y-%m-%d %H:%M:%S")
    if p.criado_em <= limite:
        _desfazer_pix(p, dados, "Não foi possível gerar o Pix agora. Faça o pedido de novo ou pague no caixa.")
        db.commit()


def pix_publico(dados: dict) -> dict | None:
    """O que o cliente vê do Pix: o estado e o copia e cola. Nada do Mercado Pago além disso."""
    pix = dados.get("pix")
    if not isinstance(pix, dict):
        return None
    return {"estado": pix.get("estado") or "gerando", "copia_cola": pix.get("copia_cola") or "",
            "valor_cent": int(dados.get("total_cent") or 0)}


def _publico(p: PedidoOnline) -> dict:
    return {"id": p.id, "numero": p.numero, "situacao": p.situacao, "criado_em": p.criado_em,
            "motivo": p.motivo or "", **_dados(p)}


def marcar_lojas_adega(db: Session) -> int:
    """Loja sem edição na central vira willadega quando a última licença publicada é dessa edição,
    ou quando o cardápio dela já estava recebendo pedido. WillPDV explícito não muda."""
    from backend.licencas_fornecedor import edicao_do_codigo
    from backend.ponte import PonteLicenca
    from sqlalchemy import inspect
    from backend.database import engine as motor
    if not inspect(motor).has_table("lojas"):
        return 0
    from backend.main import Loja as Cadastro
    marcadas = 0
    for loja in db.query(Cadastro).all():
        if (getattr(loja, "edicao", None) or "").strip():
            continue
        ultima = (db.query(PonteLicenca).filter(PonteLicenca.chave_loja == loja.chave_loja)
                  .order_by(PonteLicenca.seq.desc()).first()) if inspect(motor).has_table("ponte_licencas") else None
        if ultima is not None and edicao_do_codigo(ultima.codigo) == EDICAO:
            loja.edicao = EDICAO
            marcadas += 1
            continue
        cfg = db.get(PedidoOnlineConfig, loja.chave_loja)
        if cfg is None:
            continue
        try:
            dados = json.loads(cfg.dados or "{}")
        except ValueError:
            dados = {}
        if isinstance(dados, dict) and dados.get("ligado"):
            loja.edicao = EDICAO
            marcadas += 1
    if marcadas:
        db.commit()
    return marcadas


def _garantir_indice() -> None:
    """create_all não cria índice único numa tabela que já existia."""
    import logging
    from sqlalchemy import inspect, text
    from backend.database import engine as motor
    if not inspect(motor).has_table("pedidos_online"):
        return
    nomes = {i["name"] for i in inspect(motor).get_indexes("pedidos_online")}
    if "ux_pedido_online_numero" in nomes:
        return
    try:
        with motor.begin() as con:
            con.execute(text(
                "CREATE UNIQUE INDEX IF NOT EXISTS ux_pedido_online_numero ON pedidos_online (chave_loja, numero)"))
    except Exception:
        logging.getLogger("pdv.nuvem").exception(
            "Não criei o índice único do pedido online. Confira números repetidos em pedidos_online.")


def instalar(app: FastAPI, Loja, autenticar, loja_ativa, catalogo_da_loja) -> APIRouter:
    """`loja_ativa(db, chave)` e `catalogo_da_loja(db, chave)` vêm do cardápio (mesma validação e mesmo catálogo)."""
    Base.metadata.create_all(bind=engine)
    _garantir_indice()
    from backend.database import SessionLocal
    db = SessionLocal()
    try:
        marcar_lojas_adega(db)
    finally:
        db.close()
    router = APIRouter()

    @router.post("/v1/cardapio/pedido")
    def novo(corpo: dict = Body(...), db: Session = Depends(get_db)):
        loja = loja_ativa(db, str(corpo.get("loja") or "").strip())
        cfg = config_publica(db, loja)
        if cfg is None:
            raise HTTPException(status_code=404, detail="Esta loja não recebe pedidos online.")
        cfg = config_da_loja(db, loja)
        nome_loja, catalogo = catalogo_da_loja(db, loja)
        from backend.cardapio import agora_local
        dados = montar_pedido(cfg, catalogo, corpo, agora_local())
        agora = _agora()
        hora_atras = (agora - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        base = db.query(PedidoOnline).filter(PedidoOnline.chave_loja == loja.chave_loja)
        if base.filter(PedidoOnline.telefone == dados["telefone"], PedidoOnline.situacao == "novo").count() \
                >= ABERTOS_POR_TELEFONE or base.filter(PedidoOnline.telefone == dados["telefone"],
                                                        PedidoOnline.criado_em >= hora_atras).count() >= POR_TELEFONE_HORA:
            raise HTTPException(status_code=429, detail="Você já tem pedidos aguardando. Fale com a loja pelo WhatsApp.")
        if base.filter(PedidoOnline.criado_em >= hora_atras).count() >= POR_LOJA_HORA:
            raise HTTPException(status_code=429, detail="A loja está com muitos pedidos agora. Tente em instantes.")
        quando = agora.strftime("%Y-%m-%d %H:%M:%S")
        pedido = None
        for _ in range(3):
            numero = (db.query(PedidoOnline.numero).filter(PedidoOnline.chave_loja == loja.chave_loja)
                      .order_by(PedidoOnline.numero.desc()).limit(1).scalar() or 0) + 1
            pedido = PedidoOnline(chave_loja=loja.chave_loja, numero=numero, telefone=dados["telefone"],
                                  situacao="novo", dados=json.dumps(dados, ensure_ascii=False),
                                  criado_em=quando, atualizado_em=quando)
            db.add(pedido)
            try:
                db.commit()
                sem_pedidos.chegou(loja.chave_loja)
                break
            except IntegrityError:
                db.rollback()
                pedido = None
        if pedido is None:
            raise HTTPException(status_code=503, detail="Não foi possível numerar o pedido. Tente de novo.")
        numero = pedido.numero
        texto = texto_whatsapp(nome_loja, numero, dados)
        return {"numero": numero, "total_cent": dados["total_cent"], "texto": texto, "aviso": dados.get("aviso") or "",
                "whatsapp_url": f"https://wa.me/{cfg['whatsapp']}?text={quote(texto)}",
                **({"pix": pix_publico(dados)} if dados.get("pix") else {})}

    @router.get("/v1/cardapio/pedido")
    def situacao(loja: str = Query(..., max_length=64), numero: int = Query(..., ge=1),
                 telefone: str = Query(..., max_length=20), db: Session = Depends(get_db)):
        cadastro = loja_ativa(db, loja.strip())
        p = (db.query(PedidoOnline).filter(PedidoOnline.chave_loja == cadastro.chave_loja,
                                           PedidoOnline.numero == numero,
                                           PedidoOnline.telefone == _so_digitos(telefone)).first())
        if p is None:
            raise HTTPException(status_code=404, detail="Pedido não encontrado.")
        vencer_pix_sem_codigo(db, p)
        pix = pix_publico(_dados(p))
        return {"numero": p.numero, "situacao": p.situacao, "motivo": p.motivo or "", **({"pix": pix} if pix else {})}

    def _do_caixa(acesso, db: Session) -> str:
        if acesso.admin:
            raise HTTPException(status_code=403, detail="Use o token da loja.")
        loja = db.query(Loja).filter(Loja.chave_loja == acesso.loja).first()
        if loja is None or _edicao_cadastrada(loja) not in EDICOES_PEDIDO:
            raise HTTPException(status_code=403, detail="Pedido online disponível no Will Adega e no Will Restaurante.")
        return acesso.loja

    @router.get("/v1/pedidos-online")
    def listar(authorization: str | None = Header(None), db: Session = Depends(get_db)):
        """O caixa pergunta a cada 10 a 30 segundos e quase sempre não há pedido: a resposta vazia fica um minuto na
        memória e não vai ao banco. Pedido novo limpa a marca na hora, então ele não espera esse minuto."""
        from backend.memoria_nuvem import memoria, token_do_cabecalho
        conhecida = memoria.chave_do_token(token_do_cabecalho(authorization))
        if conhecida and sem_pedidos.vale(conhecida):
            return {"pedidos": []}
        chave = _do_caixa(autenticar(authorization, db), db)
        marca = sem_pedidos.antes_de_ler()
        pedidos = (db.query(PedidoOnline).filter(PedidoOnline.chave_loja == chave, PedidoOnline.situacao == "novo")
                   .order_by(PedidoOnline.id).limit(50).all())
        if not pedidos:
            sem_pedidos.anotar(chave, marca)
        return {"pedidos": [_publico(p) for p in pedidos]}

    @router.post("/v1/pedidos-online/{pedido_id}/pix")
    def informar_pix(pedido_id: int, corpo: dict = Body(default={}), acesso=Depends(autenticar),
                     db: Session = Depends(get_db)):
        """O caixa conta o que houve com o Pix do pedido. Só anda para a frente: gerando > aguardando > pago.
        Repetir o mesmo aviso é inofensivo (dois caixas da loja, ou a rede caiu no meio)."""
        chave = _do_caixa(acesso, db)
        p = db.get(PedidoOnline, pedido_id)
        if p is None or p.chave_loja != chave:
            raise HTTPException(status_code=404, detail="Pedido não encontrado.")
        dados = _dados(p)
        pix = dados.get("pix")
        if not isinstance(pix, dict):
            raise HTTPException(status_code=409, detail="Este pedido não é pago por Pix no cardápio.")
        novo_estado = str((corpo or {}).get("estado") or "")
        if novo_estado not in ("aguardando", "pago", "falhou"):
            raise HTTPException(status_code=422, detail="Estado do Pix inválido.")
        atual = pix.get("estado") or "gerando"
        if p.situacao != "novo" or atual in ("pago", "falhou"):
            return {"estado": atual, "situacao": p.situacao}          # já decidido: nada muda
        if novo_estado == "falhou":
            _desfazer_pix(p, dados, _txt((corpo or {}).get("motivo"), 160) or "O Pix não foi pago a tempo.")
            db.commit()
            return {"estado": "falhou", "situacao": p.situacao}
        provedor_id = _txt((corpo or {}).get("provedor_id"), 40)
        if novo_estado == "aguardando":
            if atual == "aguardando":
                return {"estado": atual, "situacao": p.situacao}      # o primeiro código vale
            copia = str((corpo or {}).get("copia_cola") or "").strip()
            if not 20 <= len(copia) <= 600 or not provedor_id:
                raise HTTPException(status_code=422, detail="Faltou o código do Pix.")
            pix.update({"estado": "aguardando", "copia_cola": copia, "provedor_id": provedor_id})
        else:
            if provedor_id and pix.get("provedor_id") and provedor_id != pix["provedor_id"]:
                raise HTTPException(status_code=409, detail="Este pagamento não é o Pix deste pedido.")
            pix.update({"estado": "pago", "pago_cent": max(0, _int((corpo or {}).get("valor_cent"))),
                        **({"provedor_id": provedor_id} if provedor_id else {})})
        dados["pix"] = pix
        p.dados = json.dumps(dados, ensure_ascii=False)
        p.atualizado_em = _agora().strftime("%Y-%m-%d %H:%M:%S")
        db.commit()
        return {"estado": pix["estado"], "situacao": p.situacao}

    def _responder(pedido_id: int, acesso, db: Session, situacao_nova: str, motivo: str | None = None) -> dict:
        chave = _do_caixa(acesso, db)
        p = db.get(PedidoOnline, pedido_id)
        if p is None or p.chave_loja != chave:
            raise HTTPException(status_code=404, detail="Pedido não encontrado.")
        if p.situacao != "novo":
            if situacao_nova == "aceito" and p.situacao in {"aceito", "saiu", "entregue", "cancelado"}:
                return {"situacao": p.situacao}
            if p.situacao == situacao_nova:
                return {"situacao": p.situacao}          # repetir é inofensivo (o caixa tenta de novo sem rede)
            raise HTTPException(status_code=409, detail=f"Este pedido já foi {p.situacao}.")
        p.situacao = situacao_nova
        p.motivo = motivo
        p.atualizado_em = _agora().strftime("%Y-%m-%d %H:%M:%S")
        db.commit()
        return {"situacao": p.situacao}

    @router.post("/v1/pedidos-online/{pedido_id}/aceitar")
    def aceitar(pedido_id: int, acesso=Depends(autenticar), db: Session = Depends(get_db)):
        return _responder(pedido_id, acesso, db, "aceito")

    @router.post("/v1/pedidos-online/{pedido_id}/recusar")
    def recusar(pedido_id: int, corpo: dict = Body(default={}), acesso=Depends(autenticar),
                db: Session = Depends(get_db)):
        motivo = _txt((corpo or {}).get("motivo"), 160)
        if not motivo:
            raise HTTPException(status_code=422, detail="Informe o motivo da recusa.")
        return _responder(pedido_id, acesso, db, "recusado", motivo)

    _SEGUINTES = {"aceito": {"saiu", "entregue", "cancelado"}, "saiu": {"entregue", "cancelado"}}

    @router.post("/v1/pedidos-online/{pedido_id}/situacao")
    def andar(pedido_id: int, corpo: dict = Body(default={}), acesso=Depends(autenticar),
              db: Session = Depends(get_db)):
        """Depois de aceito: saiu para entrega, entregue ou cancelado. O cliente vê no cardápio."""
        chave = _do_caixa(acesso, db)
        nova = str((corpo or {}).get("situacao") or "")
        if nova not in ("saiu", "entregue", "cancelado"):
            raise HTTPException(status_code=422, detail="Situação inválida.")
        p = db.get(PedidoOnline, pedido_id)
        if p is None or p.chave_loja != chave:
            raise HTTPException(status_code=404, detail="Pedido não encontrado.")
        if p.situacao == nova:
            return {"situacao": p.situacao}
        if nova not in _SEGUINTES.get(p.situacao, ()):
            raise HTTPException(status_code=409, detail=f"Este pedido já foi {p.situacao}.")
        p.situacao = nova
        motivo = _txt((corpo or {}).get("motivo"), 160)
        if motivo:
            p.motivo = motivo
        p.atualizado_em = _agora().strftime("%Y-%m-%d %H:%M:%S")
        db.commit()
        return {"situacao": p.situacao}

    app.include_router(router)
    return router
