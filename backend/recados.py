"""Recado do fornecedor para todas as lojas (ou para uma só), e pedido de ajuda do dono para o fornecedor.

Recado: a central publica um texto curto ("manutenção hoje às 23h") com validade. Ele aparece no painel de todos os
donos e no caixa (vai na resposta do envio do painel; o caixa guarda e mostra uma faixa até vencer ou ser encerrado).
Vale um recado geral por vez e um por loja: publicar outro encerra o anterior do mesmo destino. A loja que tem recado
próprio e geral vê o mais novo dos dois.

Pedido de ajuda: o dono descreve o problema no painel; vira um chamado na central e sai um e-mail na hora
(alertas_fornecedor). No máximo 3 por loja a cada hora.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException
from sqlalchemy import Column, Integer, String, inspect, or_, text
from sqlalchemy.orm import Session

from backend.database import Base, engine, get_db

LIMITE_TEXTO = 300
NIVEIS = ("info", "alerta")
MAX_DIAS = 30
AJUDAS_POR_HORA = 3


class Recado(Base):
    __tablename__ = "fornecedor_recados"
    id = Column(Integer, primary_key=True)
    texto = Column(String(LIMITE_TEXTO), nullable=False)
    nivel = Column(String(10), nullable=False, default="info")
    criado_em = Column(String(19), nullable=False)
    ate = Column(String(19), nullable=False, index=True)
    encerrado_em = Column(String(19), nullable=True)
    loja = Column(String(64), nullable=True)               # vazio = todas


def garantir_coluna(bind=None) -> None:
    with (bind or engine).begin() as con:
        inspetor = inspect(con)
        if (inspetor.has_table(Recado.__tablename__)
                and "loja" not in {c["name"] for c in inspetor.get_columns(Recado.__tablename__)}):
            con.execute(text(f"ALTER TABLE {Recado.__tablename__} ADD COLUMN loja VARCHAR(64)"))


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _limpo(valor, limite: int) -> str:
    return re.sub(r"\s+", " ", str(valor or "")).strip()[:limite]


def _valendo(db: Session):
    return db.query(Recado).filter(Recado.encerrado_em.is_(None), Recado.ate > _agora()).order_by(Recado.id.desc())


def vigente(db: Session, loja: str | None = None) -> Recado | None:
    """O recado geral, ou, com `loja`, o que aquela loja deve ver."""
    destino = Recado.loja.is_(None)
    return _valendo(db).filter(or_(destino, Recado.loja == loja) if loja else destino).first()


def publico(r: Recado | None) -> dict:
    if r is None:
        return {}
    return {"id": r.id, "texto": r.texto, "nivel": r.nivel, "ate": r.ate}


def publicar(db: Session, texto: str, nivel: str, horas: int, loja: str | None = None) -> Recado:
    texto = _limpo(texto, LIMITE_TEXTO)
    if len(texto) < 3:
        raise ValueError("Escreva o recado (até 300 letras).")
    if nivel not in NIVEIS:
        raise ValueError("Tipo de recado inválido.")
    if not isinstance(horas, int) or isinstance(horas, bool) or not 1 <= horas <= MAX_DIAS * 24:
        raise ValueError("Validade entre 1 hora e 30 dias.")
    agora = _agora()
    mesmo_destino = Recado.loja == loja if loja else Recado.loja.is_(None)
    db.query(Recado).filter(Recado.encerrado_em.is_(None), mesmo_destino).update({"encerrado_em": agora}, synchronize_session=False)
    r = Recado(texto=texto, nivel=nivel, criado_em=agora, loja=loja,
               ate=(datetime.now() + timedelta(hours=horas)).strftime("%Y-%m-%d %H:%M:%S"))
    db.add(r)
    db.flush()
    return r


def para_resposta(db: Session, dados: dict | None = None, loja: str | None = None) -> dict:
    """No envio do painel: o caixa conta qual recado tem (recado_id, 0 = nenhum). Se for outro, a nuvem devolve o que
    vale agora, ou vazio para o caixa apagar o que tinha. Igual: nada vai na resposta."""
    atual = vigente(db, loja)
    try:
        do_caixa = int((dados or {}).get("recado_id") or 0)
    except (TypeError, ValueError):
        do_caixa = 0
    if do_caixa == (atual.id if atual else 0):
        return {}
    return {"recado": publico(atual)}


def instalar_fornecedor(app: FastAPI, sessao, obter, auditar) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/fornecedor/recados")
    def listar(_=Depends(sessao), db: Session = Depends(get_db)):
        atual = vigente(db)
        historico = [{**publico(r), "loja": r.loja, "criado_em": r.criado_em, "encerrado_em": r.encerrado_em}
                     for r in db.query(Recado).order_by(Recado.id.desc()).limit(10)]
        return {"vigente": publico(atual), "historico": historico,
                "por_loja": [{**publico(r), "loja": r.loja} for r in _valendo(db).filter(Recado.loja.isnot(None)).limit(50)]}

    @router.post("/v1/fornecedor/recados")
    def novo(dados: dict = Body(...), _=Depends(sessao), db: Session = Depends(get_db)):
        loja = str(dados.get("loja") or "").strip() or None
        if loja:
            loja = obter(db, loja).chave_loja
        try:
            r = publicar(db, dados.get("texto"), str(dados.get("nivel") or "info"), dados.get("horas"), loja)
        except ValueError as erro:
            raise HTTPException(422, str(erro)) from None
        auditar(db, "publicar_recado", loja, r.texto)
        db.commit()
        try:
            from backend.memoria_nuvem import memoria
            from backend.main import Loja
            for chave in [loja] if loja else [c for (c,) in db.query(Loja.chave_loja).filter_by(ativa=True)]:
                memoria.pedir(chave)            # acorda os caixas ligados: o recado chega em segundos
        except Exception:                        # noqa: BLE001 - sem o aviso, chega no próximo envio
            pass
        return {"vigente": publico(r)}

    @router.post("/v1/fornecedor/recados/encerrar")
    def encerrar(dados: dict = Body(default={}), _=Depends(sessao), db: Session = Depends(get_db)):
        """Sem `loja`, encerra o recado geral; com ela, o recado próprio daquela loja."""
        loja = str(dados.get("loja") or "").strip() or None
        r = _valendo(db).filter(Recado.loja == loja).first() if loja else vigente(db)
        if r is not None:
            r.encerrado_em = _agora()
            auditar(db, "encerrar_recado", r.loja, r.texto)
            db.commit()
        return {"vigente": {}}

    app.include_router(router)
    return router


def instalar(app: FastAPI, Loja) -> APIRouter:
    from backend.painel import PainelSessao, sessao_do_dono
    garantir_coluna()
    router = APIRouter()

    @router.get("/v1/painel/recado")
    def recado(sessao: PainelSessao = Depends(sessao_do_dono), db: Session = Depends(get_db)):
        return {"recado": publico(vigente(db, sessao.chave_loja or None))}

    @router.post("/v1/painel/ajuda")
    def pedir_ajuda(dados: dict = Body(...), sessao: PainelSessao = Depends(sessao_do_dono),
                    db: Session = Depends(get_db)):
        from backend.central_fornecedor import ChamadoFornecedor
        from backend import alertas_fornecedor
        if sessao.grupo_id:
            raise HTTPException(422, "Abra a loja que precisa de ajuda e peça por ela.")
        loja = db.query(Loja).filter(Loja.chave_loja == sessao.chave_loja).first()
        if loja is None:
            raise HTTPException(401, "Abra uma loja para pedir ajuda.")
        titulo, descricao = _limpo(dados.get("titulo"), 160), str(dados.get("descricao") or "").strip()[:4000]
        if len(titulo) < 3 or len(descricao) < 5:
            raise HTTPException(422, "Diga em poucas palavras o problema e descreva o que aconteceu.")
        corte = (datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        recentes = (db.query(ChamadoFornecedor).filter(ChamadoFornecedor.loja == loja.chave_loja,
                                                       ChamadoFornecedor.criado_em >= corte,
                                                       ChamadoFornecedor.titulo.like("[Dono] %")).count())
        if recentes >= AJUDAS_POR_HORA:
            raise HTTPException(429, "Você já mandou 3 pedidos na última hora. O suporte já foi avisado.")
        agora = _agora()
        chamado = ChamadoFornecedor(loja=loja.chave_loja, titulo=("[Dono] " + titulo)[:160], descricao=descricao,
                                    estado="aberto", resolucao="", criado_em=agora, atualizado_em=agora)
        db.add(chamado)
        db.commit()
        avisado = alertas_fornecedor.avisar_pedido_de_ajuda(db, loja.chave_loja, loja.nome, titulo, descricao, chamado.id)
        return {"ok": True, "chamado": chamado.id, "avisado": avisado}

    @router.get("/v1/painel/ajuda")
    def meus_pedidos(sessao: PainelSessao = Depends(sessao_do_dono), db: Session = Depends(get_db)):
        from backend.central_fornecedor import ChamadoFornecedor
        linhas = (db.query(ChamadoFornecedor).filter(ChamadoFornecedor.loja == sessao.chave_loja,
                                                     ChamadoFornecedor.titulo.like("[Dono] %"))
                  .order_by(ChamadoFornecedor.id.desc()).limit(5))
        return {"pedidos": [{"id": c.id, "titulo": c.titulo[7:], "estado": c.estado, "resposta": c.resolucao,
                             "criado_em": c.criado_em, "atualizado_em": c.atualizado_em} for c in linhas]}

    app.include_router(router)
    return router
