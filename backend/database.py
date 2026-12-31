import hashlib
import os
import sqlite3
import time

from sqlalchemy import create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import declarative_base
from sqlalchemy.orm import sessionmaker


def normalizar_url(url: str) -> str:
    """O endereço do PostgreSQL como o Neon, o Render e o Supabase entregam ('postgres://...' ou 'postgresql://...') vira o
    do driver instalado (psycopg 3). Os demais endereços passam sem mudança."""
    for prefixo in ("postgres://", "postgresql://"):
        if url.startswith(prefixo):
            return "postgresql+psycopg://" + url[len(prefixo):]
    return url


# Padrão: SQLite local (./pdv_casa.db). Em produção use PDV_NUVEM_DB_URL, por exemplo
# postgresql://usuario:senha@servidor/pdv (o endereço que o Neon/Render mostram, colado do jeito que vem)
SQLALCHEMY_DATABASE_URL = normalizar_url(os.environ.get("PDV_NUVEM_DB_URL") or "sqlite:///./pdv_casa.db")


def argumentos_engine(url: str) -> dict:
    """SQLite local não precisa de pool. No Postgres a conexão ociosa se fecha sozinha: não há laço de keepalive.
    pool_pre_ping só testa na hora de usar, quando já vai ter consulta.

    O Supabase gratuito dá 15 conexões ao projeto inteiro. São no máximo 7 aqui: na publicação a nuvem velha e a nova
    rodam juntas por um instante (14) e ainda sobra uma para a cópia diária. Quem não consegue conexão em 10 s recebe
    "ocupada, tente de novo" (503), em vez de prender a tela 30 s."""
    if url.startswith("sqlite"):
        return {"connect_args": {"check_same_thread": False}, "pool_pre_ping": True}
    return {
        "pool_pre_ping": True,
        "pool_recycle": 300,
        "pool_size": 5,
        "max_overflow": 2,
        "pool_timeout": 10,
        "pool_use_lifo": True,
    }


engine = create_engine(SQLALCHEMY_DATABASE_URL, **argumentos_engine(SQLALCHEMY_DATABASE_URL))


@event.listens_for(Engine, "connect")
def _md5_no_sqlite(conexao, _registro):
    """O PostgreSQL já tem md5(); o SQLite (desenvolvimento e testes) ganha a mesma função. Ver leitura_economica."""
    if isinstance(conexao, sqlite3.Connection):
        conexao.create_function("md5", 1, lambda texto: None if texto is None else hashlib.md5(
            str(texto).encode("utf-8"), usedforsecurity=False).hexdigest(), deterministic=True)


# Quando este processo usou o banco pela última vez (relógio monotônico). Serve para as tarefas "de carona":
# o Neon dorme 5 min depois da última consulta, então o que não tem pressa espera o banco já estar acordado por
# um envio de verdade, em vez de acordá-lo sozinho.
_ultimo_uso = 0.0


@event.listens_for(engine, "checkout")
def _marcar_uso(*_args):
    global _ultimo_uso
    _ultimo_uso = time.monotonic()


def banco_acordado(janela_seg: float = 60) -> bool:
    """True se este processo pegou uma conexão do banco nos últimos `janela_seg` segundos. Só memória."""
    return bool(_ultimo_uso) and time.monotonic() - _ultimo_uso < janela_seg


def esquecer_uso() -> None:
    """Testes: volta ao estado de processo recém-iniciado."""
    global _ultimo_uso
    _ultimo_uso = 0.0
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

Base = declarative_base()


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def soltar(db) -> None:
    """Devolve a conexão antes de uma espera longa (IA, e-mail, serviço de fora). A sessão continua valendo: a próxima
    consulta pega outra conexão. Sem isto, quatro perguntas à IA ao mesmo tempo paravam a nuvem de todas as lojas."""
    db.commit()


@event.listens_for(engine, "connect")
def _limites_no_postgres(conexao, _registro):
    """Uma consulta presa ou uma transação esquecida não pode segurar uma das poucas conexões para sempre."""
    if isinstance(conexao, sqlite3.Connection):
        return
    antes = conexao.autocommit
    conexao.autocommit = True
    try:
        with conexao.cursor() as cursor:
            cursor.execute("SET statement_timeout = '60s'")
            cursor.execute("SET idle_in_transaction_session_timeout = '5min'")
    finally:
        conexao.autocommit = antes
