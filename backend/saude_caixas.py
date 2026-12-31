"""Saúde dos caixas para a central: quais lojas travaram, quantas vezes e por quê, em palavras.

Lê os registros que o vigia de travamento do caixa já manda (`erros_caixa`, módulo "travamento"). A causa sai da trilha: o
lugar do programa em que a tela estava parada."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

from fastapi import FastAPI, Query

from sqlalchemy.orm import Session

MODULO = "travamento"
CAUSAS = (                               # a primeira que aparecer na trilha
    ("database/rede.py", "Esperando o caixa principal pela rede",
     "Ligue este caixa por cabo de rede e confira se o caixa principal não desliga nem entra em suspensão."),
    ("rede_caixas.py", "Esperando o caixa principal pela rede",
     "Ligue este caixa por cabo de rede e confira se o caixa principal não desliga nem entra em suspensão."),
    ("atualizacao/cliente.py", "Baixando atualização", "Corrigido na 1.14.70: atualize a loja."),
    ("backup", "Fazendo backup", "Corrigido na 1.14.71: atualize a loja. Se continuar, confira o disco do computador."),
    ("foto_produto", "Buscando foto do produto na internet", "Corrigido na 1.14.71: atualize a loja."),
    ("pix", "Esperando a resposta do Pix", "Confira a internet da loja."),
    ("impress", "Esperando a impressora", "Confira o cabo, o papel e a impressora padrão do Windows."),
)
SEM_CAUSA = ("O programa não estava fazendo nada demorado",
             "Costuma ser o computador: pouca memória, disco cheio ou lento, antivírus ou outro programa pesado.")
CONTEXTO = re.compile(r"versao=(\S+).*?parada=(\d+)s", re.S)


def causa(trilha: str) -> tuple[str, str]:
    trilha = (trilha or "").replace("\\", "/").lower()
    for pista, nome, conselho in CAUSAS:
        if pista in trilha:
            return nome, conselho
    return SEM_CAUSA


def resumo(db: Session, dias: int = 14, agora: datetime | None = None) -> list[dict]:
    from sqlalchemy import func
    from backend.erros_caixa import ErroCaixa as E
    from backend.main import Loja
    corte = ((agora or datetime.now()) - timedelta(days=dias)).strftime("%Y-%m-%d %H:%M:%S")
    lojas = {chave: {"chave": chave, "nome": nome, "travadas": 0, "ultima": "", "pior_seg": 0, "causas": {}, "erros": 0}
             for chave, nome in db.query(Loja.chave_loja, Loja.nome).filter_by(ativa=True)}
    for chave, modulo, nivel, vezes, quando, contexto, trilha in db.query(
            E.chave_loja, E.modulo, E.nivel, E.vezes, E.atualizado_em, E.contexto, func.substr(E.traceback, 1, 1500)).filter(
            E.atualizado_em >= corte):
        loja = lojas.get(chave)
        if loja is None:
            continue
        if modulo != MODULO:
            loja["erros"] += int(vezes or 0) if nivel == "error" else 0
            continue
        nome, conselho = causa(trilha)
        item = loja["causas"].setdefault(nome, {"nome": nome, "conselho": conselho, "vezes": 0, "ultima": "", "versao": ""})
        achado = CONTEXTO.search(contexto or "")
        item["vezes"] += int(vezes or 0)
        if quando >= item["ultima"]:
            item["ultima"], item["versao"] = quando, achado.group(1) if achado else ""
        loja["travadas"] += int(vezes or 0)
        loja["ultima"] = max(loja["ultima"], quando)
        loja["pior_seg"] = max(loja["pior_seg"], int(achado.group(2)) if achado else 0)
    for loja in lojas.values():
        loja["causas"] = sorted(loja["causas"].values(), key=lambda c: -c["vezes"])
    return sorted(lojas.values(), key=lambda l: (-l["travadas"], -l["erros"], l["nome"]))


def instalar_fornecedor(app: FastAPI, sessao, get_db, auditar, texto) -> None:
    from fastapi import Body, Depends

    @app.get("/v1/fornecedor/saude-caixas")
    def saude(dias: int = Query(14, ge=1, le=30), _=Depends(sessao), db: Session = Depends(get_db)):
        return {"dias": dias, "lojas": resumo(db, dias)}

    @app.post("/v1/fornecedor/atualizar-todas")
    def atualizar_todas(dados: dict = Body(...), _=Depends(sessao), db: Session = Depends(get_db)):
        """O mesmo "Atualizar o caixa agora", para todas as lojas ativas. Venda, mesa ou comanda aberta seguram a
        instalação naquela loja; versão em piloto continua só nas lojas piloto."""
        from backend.main import Loja
        from backend.memoria_nuvem import memoria
        motivo = texto(dados, "motivo", 500)
        chaves = [c for (c,) in db.query(Loja.chave_loja).filter_by(ativa=True)]
        for chave in chaves:
            memoria.pedir_atualizacao(chave)
        auditar(db, "atualizar_todas_as_lojas", None, f"{len(chaves)} loja(s): {motivo}"[:500])
        db.commit()
        return {"lojas": len(chaves)}
