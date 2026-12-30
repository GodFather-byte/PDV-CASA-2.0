"""Histórico das conversas do copiloto, guardado na nuvem para continuar depois ou em outro aparelho.

Cada conversa é de uma loja (a central usa a chave "CENTRAL") e de uma origem (caixa, dono, fornecedor): o caixa não
vê a conversa do dono, nem o contrário. No caixa a origem leva o número do operador ("caixa:7"): cada um vê as suas. Fica só o texto, os cartões de proposta e a marca de que houve anexo; foto,
PDF e áudio não são guardados. As mais antigas saem sozinhas.
"""
from __future__ import annotations

import json
from datetime import datetime

from sqlalchemy import Column, Integer, String, Text
from sqlalchemy.orm import Session

from backend.database import Base

MAX_CONVERSAS = 40                      # por loja e origem
MAX_GUARDADAS = 80                      # mensagens por conversa
MAX_BYTES = 600_000
CAMPOS_DA_PROPOSTA = ("id", "loja", "titulo", "linhas", "comandos", "assinatura", "situacao")


class CopilotoConversa(Base):
    __tablename__ = "copiloto_conversas"
    id = Column(Integer, primary_key=True)
    chave_loja = Column(String, index=True, nullable=False)
    origem = Column(String(20), nullable=False)
    titulo = Column(String(120), nullable=False, default="")
    mensagens = Column(Text, nullable=False, default="[]")
    criado_em = Column(String(19), nullable=False, default="")
    atualizado_em = Column(String(19), index=True, nullable=False, default="")


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _ler(linha: CopilotoConversa) -> list[dict]:
    try:
        dados = json.loads(linha.mensagens or "[]")
    except ValueError:
        return []
    return [m for m in dados if isinstance(m, dict)] if isinstance(dados, list) else []


def _da_loja(db: Session, chave_loja: str, origem: str, conversa_id) -> CopilotoConversa | None:
    try:
        ident = int(conversa_id)
    except (TypeError, ValueError):
        return None
    return db.query(CopilotoConversa).filter_by(id=ident, chave_loja=chave_loja, origem=origem).first()


def _titulo(pergunta: dict) -> str:
    texto = " ".join(str(pergunta.get("texto") or "").split())
    if not texto or texto == "Veja o(s) anexo(s).":
        anexos = pergunta.get("anexos") or {}
        texto = "Áudio" if anexos.get("audio") else "PDF" if anexos.get("pdf") else "Foto" if anexos.get("fotos") else "Conversa"
    return texto[:60]


def listar(db: Session, chave_loja: str, origem: str) -> list[dict]:
    linhas = (db.query(CopilotoConversa.id, CopilotoConversa.titulo, CopilotoConversa.atualizado_em)
              .filter_by(chave_loja=chave_loja, origem=origem)
              .order_by(CopilotoConversa.atualizado_em.desc(), CopilotoConversa.id.desc()).limit(MAX_CONVERSAS).all())
    return [{"id": i, "titulo": titulo or "Conversa", "atualizado_em": quando} for i, titulo, quando in linhas]


def abrir(db: Session, chave_loja: str, origem: str, conversa_id) -> dict | None:
    linha = _da_loja(db, chave_loja, origem, conversa_id)
    if linha is None:
        return None
    return {"id": linha.id, "titulo": linha.titulo or "Conversa", "atualizado_em": linha.atualizado_em,
            "mensagens": _ler(linha)}


def apagar(db: Session, chave_loja: str, origem: str, conversa_id) -> bool:
    linha = _da_loja(db, chave_loja, origem, conversa_id)
    if linha is None:
        return False
    db.delete(linha)
    db.commit()
    return True


def _limpar_antigas(db: Session, chave_loja: str, origem: str) -> None:
    ids = [i for (i,) in db.query(CopilotoConversa.id).filter_by(chave_loja=chave_loja, origem=origem)
           .order_by(CopilotoConversa.atualizado_em.desc(), CopilotoConversa.id.desc()).offset(MAX_CONVERSAS).all()]
    if ids:
        db.query(CopilotoConversa).filter(CopilotoConversa.id.in_(ids)).delete(synchronize_session=False)


def gravar(db: Session, chave_loja: str, origem: str, conversa_id, pergunta: dict, resposta: dict) -> dict:
    """Junta a pergunta e a resposta à conversa (cria se não existir ou não for desta loja). Devolve {id, titulo}."""
    agora = _agora()
    linha = _da_loja(db, chave_loja, origem, conversa_id) if conversa_id else None
    if linha is None:
        linha = CopilotoConversa(chave_loja=chave_loja, origem=origem, titulo=_titulo(pergunta), mensagens="[]",
                                 criado_em=agora, atualizado_em=agora)
        db.add(linha)
    mensagens = _ler(linha)
    mensagens.append({"papel": "usuario", "texto": str(pergunta.get("texto") or "")[:4000], "quando": agora,
                      **({"anexos": pergunta["anexos"]} if pergunta.get("anexos") else {})})
    propostas = [{k: p.get(k) for k in CAMPOS_DA_PROPOSTA if k in p} for p in resposta.get("propostas") or []]
    mensagens.append({"papel": "copiloto", "texto": str(resposta.get("texto") or ""), "quando": agora,
                      "ia": resposta.get("ia") or "", **({"propostas": propostas} if propostas else {}),
                      **({"aviso": str(resposta["aviso"])[:300]} if resposta.get("aviso") else {})})
    mensagens = mensagens[-MAX_GUARDADAS:]
    texto = json.dumps(mensagens, ensure_ascii=False, separators=(",", ":"))
    while len(texto.encode("utf-8")) > MAX_BYTES and len(mensagens) > 2:
        mensagens = mensagens[2:]
        texto = json.dumps(mensagens, ensure_ascii=False, separators=(",", ":"))
    linha.mensagens, linha.atualizado_em = texto, agora
    db.flush()
    _limpar_antigas(db, chave_loja, origem)
    return {"id": linha.id, "titulo": linha.titulo or "Conversa"}


def marcar_proposta(db: Session, chave_loja: str, origem: str, conversa_id, assinatura: str, situacao: str) -> bool:
    """A proposta confirmada (ou descartada) fica marcada na conversa guardada, para não ser oferecida de novo."""
    linha = _da_loja(db, chave_loja, origem, conversa_id)
    if linha is None or not assinatura:
        return False
    mensagens, achou = _ler(linha), False
    for m in mensagens:
        for p in m.get("propostas") or []:
            if isinstance(p, dict) and p.get("assinatura") == assinatura and not p.get("situacao"):
                p["situacao"], achou = str(situacao)[:80], True
    if achou:
        linha.mensagens = json.dumps(mensagens, ensure_ascii=False, separators=(",", ":"))
        db.commit()
    return achou
