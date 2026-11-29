"""Segunda etapa na entrada da central do fornecedor: código por e-mail num aparelho novo.

Liga só quando PDV_CENTRAL_EMAIL está definida no servidor (o e-mail do fornecedor). Sem ela a central continua
entrando só com a credencial, como antes, e mostra um aviso. Assim um e-mail fora do ar nunca tranca o fornecedor:
basta apagar a variável no Render para voltar ao login antigo.

Fluxo: credencial certa num aparelho sem o cookie `will_central_aparelho` → a nuvem manda um código de 6 dígitos
(vale 10 minutos, 5 tentativas) e devolve um desafio. O código certo abre a sessão e lembra o aparelho por 30 dias.
Nada aqui guarda o código ou o token em claro: só o hash.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
from datetime import datetime, timedelta

from sqlalchemy import Column, Integer, String

from backend.database import Base

COOKIE_APARELHO = "will_central_aparelho"
DIAS_APARELHO = 30
MINUTOS_CODIGO = 10
TENTATIVAS = 5


class AparelhoFornecedor(Base):
    __tablename__ = "fornecedor_aparelhos"
    token_hash = Column(String(64), primary_key=True)
    criado_em = Column(String(19), nullable=False)
    expira_em = Column(String(19), nullable=False, index=True)
    ultimo_uso = Column(String(19), nullable=True)


class CodigoFornecedor(Base):
    __tablename__ = "fornecedor_codigos"
    desafio_hash = Column(String(64), primary_key=True)
    codigo_hash = Column(String(64), nullable=False)
    expira_em = Column(String(19), nullable=False, index=True)
    tentativas = Column(Integer, nullable=False, default=0)
    usado_em = Column(String(19), nullable=True)


class ErroCodigo(Exception):
    pass


def _hash(valor: str) -> str:
    return hashlib.sha256(valor.encode("utf-8")).hexdigest()


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _daqui(**delta) -> str:
    return (datetime.now() + timedelta(**delta)).strftime("%Y-%m-%d %H:%M:%S")


def destino() -> str:
    """E-mail que recebe o código. Vazio = segunda etapa desligada."""
    valor = (os.environ.get("PDV_CENTRAL_EMAIL") or "").strip()
    return valor if "@" in valor and len(valor) <= 254 else ""


def ligada() -> bool:
    return bool(destino())


def mascarar(email: str) -> str:
    return re.sub(r"(^.).*(@.*$)", r"\1***\2", email)


def aparelho_lembrado(db, token: str) -> bool:
    if not token or len(token) > 100:
        return False
    linha = db.get(AparelhoFornecedor, _hash(token))
    if linha is None or linha.expira_em <= _agora():
        return False
    linha.ultimo_uso = _agora()
    return True


def lembrar_aparelho(db) -> str:
    token = secrets.token_urlsafe(32)
    db.query(AparelhoFornecedor).filter(AparelhoFornecedor.expira_em <= _agora()).delete(synchronize_session=False)
    db.add(AparelhoFornecedor(token_hash=_hash(token), criado_em=_agora(), expira_em=_daqui(days=DIAS_APARELHO)))
    return token


def mandar_codigo(db, ip: str = "", enviar=None) -> str:
    """Gera e envia o código. Devolve o desafio (vai para a página, não serve sem o código)."""
    para = destino()
    codigo = f"{secrets.randbelow(1_000_000):06d}"
    desafio = secrets.token_urlsafe(32)
    db.query(CodigoFornecedor).filter(CodigoFornecedor.expira_em <= _agora()).delete(synchronize_session=False)
    db.query(CodigoFornecedor).filter(CodigoFornecedor.usado_em.is_(None)).update(
        {"usado_em": _agora()}, synchronize_session=False)        # um código novo derruba os anteriores
    db.add(CodigoFornecedor(desafio_hash=_hash(desafio), codigo_hash=_hash(codigo),
                            expira_em=_daqui(minutes=MINUTOS_CODIGO), tentativas=0))
    if enviar is None:
        from backend.cobranca_mercadopago import enviar_email as enviar
    enviar(para, f"{codigo} é o código da sua central WillPDV", "\n".join([
        f"Código para entrar na central do fornecedor: {codigo}",
        "",
        "Vale por 10 minutos. Depois de confirmar, este aparelho fica lembrado por 30 dias.",
        f"Pedido feito do endereço {ip or 'desconhecido'}.",
        "Se não foi você, troque a credencial administrativa (PDV_API_TOKEN) no servidor.",
        "",
        "WillPDV · WB Sistemas",
    ]))
    db.commit()
    return desafio


def conferir(db, desafio: str, codigo: str) -> None:
    """Confere o código. Levanta ErroCodigo com a mensagem para a tela quando não serve."""
    if not isinstance(desafio, str) or not desafio or len(desafio) > 100:
        raise ErroCodigo("Entre de novo para receber outro código.")
    linha = db.get(CodigoFornecedor, _hash(desafio))
    if linha is None or linha.usado_em or linha.expira_em <= _agora():
        raise ErroCodigo("O código venceu. Entre de novo para receber outro.")
    if linha.tentativas >= TENTATIVAS:
        raise ErroCodigo("Muitas tentativas. Entre de novo para receber outro código.")
    linha.tentativas += 1
    digitos = re.sub(r"\D", "", codigo if isinstance(codigo, str) else "")
    if len(digitos) != 6 or _hash(digitos) != linha.codigo_hash:
        db.commit()
        restam = TENTATIVAS - linha.tentativas
        raise ErroCodigo("Código errado." + (f" Restam {restam} tentativa(s)." if restam
                                             else " Entre de novo para receber outro código."))
    linha.usado_em = _agora()
