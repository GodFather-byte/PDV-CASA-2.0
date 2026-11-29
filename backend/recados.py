"""Recado do fornecedor para todas as lojas, e pedido de ajuda do dono para o fornecedor.

Recado: a central publica um texto curto ("manutenção hoje às 23h") com validade. Ele aparece no painel de todos os
donos e no caixa (vai na resposta do envio do painel; o caixa guarda e mostra uma faixa até vencer ou ser encerrado).
Só um recado vale por vez: publicar outro encerra o anterior.

Pedido de ajuda: o dono descreve o problema no painel; vira um chamado na central e sai um e-mail na hora
(alertas_fornecedor). No máximo 3 por loja a cada hora.
"""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException
from sqlalchemy import Column, Integer, String
from sqlalchemy.orm import Session

from backend.database import Base, get_db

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


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _limpo(valor, limite: int) -> str:
    return re.sub(r"\s+", " ", str(valor or "")).strip()[:limite]


def vigente(db: Session) -> Recado | None:
    agora = _agora()
    return (db.query(Recado).filter(Recado.encerrado_em.is_(None), Recado.ate > agora)
            .order_by(Recado.id.desc()).first())


def publico(r: Recado | None) -> dict:
    if r is None:
        return {}
    return {"id": r.id, "texto": r.texto, "nivel": r.nivel, "ate": r.ate}


def publicar(db: Session, texto: str, nivel: str, horas: int) -> Recado:
    texto = _limpo(texto, LIMITE_TEXTO)
    if len(texto) < 3:
        raise ValueError("Escreva o recado (até 300 letras).")
    if nivel not in NIVEIS:
        raise ValueError("Tipo de recado inválido.")
    if not isinstance(horas, int) or isinstance(horas, bool) or not 1 <= horas <= MAX_DIAS * 24:
        raise ValueError("Validade entre 1 hora e 30 dias.")
    agora = _agora()
    db.query(Recado).filter(Recado.encerrado_em.is_(None)).update({"encerrado_em": agora}, synchronize_session=False)
    r = Recado(texto=texto, nivel=nivel, criado_em=agora,
               ate=(datetime.now() + timedelta(hours=horas)).strftime("%Y-%m-%d %H:%M:%S"))
    db.add(r)
    db.flush()
    return r


def para_resposta(db: Session, dados: dict | None = None) -> dict:
    """No envio do painel: o caixa conta qual recado tem (recado_id, 0 = nenhum). Se for outro, a nuvem devolve o que
    vale agora, ou vazio para o caixa apagar o que tinha. Igual: nada vai na resposta."""
    atual = vigente(db)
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
        historico = [{**publico(r), "criado_em": r.criado_em, "encerrado_em": r.encerrado_em}
                     for r in db.query(Recado).order_by(Recado.id.desc()).limit(10)]
        return {"vigente": publico(atual), "historico": historico}

    @router.post("/v1/fornecedor/recados")
    def novo(dados: dict = Body(...), _=Depends(sessao), db: Session = Depends(get_db)):
        try:
            r = publicar(db, dados.get("texto"), str(dados.get("nivel") or "info"), dados.get("horas"))
        except ValueError as erro:
            raise HTTPException(422, str(erro)) from None
        auditar(db, "publicar_recado", None, r.texto)
        db.commit()
        try:
            from backend.memoria_nuvem import memoria
            from backend.main import Loja
            for (chave,) in db.query(Loja.chave_loja).filter_by(ativa=True):
                memoria.pedir(chave)            # acorda os caixas ligados: o recado chega em segundos
        except Exception:                        # noqa: BLE001 - sem o aviso, chega no próximo envio
            pass
        return {"vigente": publico(r)}

    @router.post("/v1/fornecedor/recados/encerrar")
    def encerrar(_=Depends(sessao), db: Session = Depends(get_db)):
        r = vigente(db)
        if r is not None:
            r.encerrado_em = _agora()
            auditar(db, "encerrar_recado", None, r.texto)
            db.commit()
        return {"vigente": {}}

    app.include_router(router)
    return router


def instalar(app: FastAPI, Loja) -> APIRouter:
    from backend.painel import PainelSessao, sessao_do_dono
    router = APIRouter()

    @router.get("/v1/painel/recado")
    def recado(_: PainelSessao = Depends(sessao_do_dono), db: Session = Depends(get_db)):
        return {"recado": publico(vigente(db))}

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
