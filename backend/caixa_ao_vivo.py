"""Caixa ao vivo na retaguarda: quem está com o turno aberto e a parcial (Leitura X) tirada de longe.

A parcial é um comando da retaguarda (`caixa.parcial`) que não altera nada na loja: o caixa monta a mesma folha da
Leitura X que sairia na impressora e devolve o texto junto com o resultado. Não imprime e não aparece na tela de venda.
O pedido vale por alguns minutos: caixa desligado não responde amanhã com uma parcial que ninguém espera mais.

Os números de cima da tela vêm do último envio do caixa (o retrato), sem consulta às vendas.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy.orm import Session

from backend.database import get_db

TIPO = "caixa.parcial"
VERSAO_MINIMA = "1.14.70"
VALIDADE_MIN = 15
LIMITE_TEXTO = 60_000
TIPO_CUPOM = "cupom.ler"             # o caixa lê o cupom de compra na Fazenda e devolve a lista (estoque_loja.py)
LIMITE_CUPOM = 250_000
COM_RESULTADO = {TIPO: LIMITE_TEXTO, TIPO_CUPOM: LIMITE_CUPOM}
ULTIMAS = 10
SEM_CONTATO_MIN = 35                 # mesmo prazo do "online" da central


def _inteiro(valor) -> int:
    return valor if isinstance(valor, int) and not isinstance(valor, bool) else 0


def _lista(valor) -> list[dict]:
    return [v for v in valor if isinstance(v, dict)] if isinstance(valor, list) else []


def _minutos(quando: str | None) -> int | None:
    try:
        return max(int((datetime.now() - datetime.strptime(str(quando), "%Y-%m-%d %H:%M:%S")).total_seconds() // 60), 0)
    except ValueError:
        return None


def caixas(db: Session, chave_loja: str) -> list[dict]:
    from backend.leitura_economica import retratos
    from backend.painel import PainelCaixa
    saida = []
    for linha in retratos(db, PainelCaixa.chave_loja == chave_loja, ordem=(PainelCaixa.terminal,)):
        try:
            foto = json.loads(linha.dados)
        except ValueError:
            foto = {}
        if not isinstance(foto, dict):
            foto = {}
        turno = foto.get("caixa") if isinstance(foto.get("caixa"), dict) else None
        saida.append({
            "terminal": linha.terminal, "rotulo": str(foto.get("terminal_rotulo") or f"Caixa {linha.terminal or ''}").strip(),
            "momento": linha.momento, "minutos": _minutos(linha.recebido_em),
            "versao": str(foto.get("versao_programa") or ""), "aceita_parcial": bool(foto.get("aceita_parcial")),
            "comandas": len(_lista(foto.get("comandas"))),
            "comandas_cent": sum(_inteiro(c.get("devido_cent")) for c in _lista(foto.get("comandas"))),
            "turno": None if turno is None else {
                "numero": turno.get("turno_numero"), "operador": str(turno.get("operador") or ""),
                "aberto_em": turno.get("aberto_em"),
                **{c: _inteiro(turno.get(c)) for c in ("valor_inicial_cent", "recebido_cent", "esperado_gaveta_cent",
                                                       "sangrias_cent", "suprimentos_cent", "tc", "tm_cent",
                                                       "cancelamentos")},
                "recebimentos": [{"tipo": str(r.get("tipo") or ""), "valor_cent": _inteiro(r.get("valor_cent"))}
                                 for r in _lista(turno.get("recebimentos"))]}})
    return saida


def vencer(db: Session, chave_loja: str) -> None:
    """Tira da fila a parcial e a leitura de cupom que o caixa não respondeu a tempo."""
    from backend.retaguarda import RetaguardaComando as C
    corte = (datetime.now() - timedelta(minutes=VALIDADE_MIN)).strftime("%Y-%m-%d %H:%M:%S")
    apagadas = (db.query(C).filter(C.chave_loja == chave_loja, C.tipo.in_(tuple(COM_RESULTADO)), C.situacao == "pendente",
                                   C.criado_em < corte).delete(synchronize_session=False))
    ontem = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d %H:%M:%S")      # cupom lido: a compra já foi conferida ou esquecida
    apagadas += db.query(C).filter(C.chave_loja == chave_loja, C.tipo == TIPO_CUPOM, C.criado_em < ontem).delete(synchronize_session=False)
    if apagadas:
        db.commit()


def preparar(db: Session, chave_loja: str):
    """Antes de pôr a parcial na fila: recusa loja com o programa antigo e devolve o pedido que já está esperando."""
    from backend.retaguarda import RetaguardaComando as C
    if not any(c["aceita_parcial"] for c in caixas(db, chave_loja)):
        raise HTTPException(status_code=409, detail=f"O caixa desta loja precisa da versão {VERSAO_MINIMA} ou mais nova "
                                                    "para mandar a parcial. Atualize o programa e tente de novo.")
    vencer(db, chave_loja)
    return db.query(C).filter_by(chave_loja=chave_loja, tipo=TIPO, situacao="pendente").first()


def _da_loja(db: Session, chave_loja: str, ident: int):
    from backend.retaguarda import RetaguardaComando as C
    comando = db.query(C).filter_by(id=ident, chave_loja=chave_loja, tipo=TIPO).first()
    if comando is None:
        raise HTTPException(status_code=404, detail="O caixa não respondeu a tempo ou esta parcial já saiu da lista.")
    return comando


def folha(db: Session, chave_loja: str, ident: int) -> dict:
    from backend.retaguarda import _ler_json
    c = _da_loja(db, chave_loja, ident)
    texto = ""
    if c.situacao == "aplicado" and c.resultado:
        try:
            texto = str(_ler_json(c.resultado))
        except Exception:                                    # noqa: BLE001 - texto estragado: a página diz que não veio
            texto = ""
    return {"id": c.id, "criado_em": c.criado_em, "situacao": c.situacao, "situacao_em": c.situacao_em,
            "detalhe": c.detalhe, "autor": c.autor, "texto": texto}


def rotas(router: APIRouter, prefixo: str, loja_da_sessao) -> None:
    @router.get(prefixo + "/caixa")
    def ver_caixa(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        from backend.retaguarda import RetaguardaComando as C
        vencer(db, chave_loja)
        ultimas = (db.query(C.id, C.criado_em, C.situacao, C.situacao_em, C.detalhe, C.autor)
                   .filter(C.chave_loja == chave_loja, C.tipo == TIPO).order_by(C.id.desc()).limit(ULTIMAS).all())
        return {"caixas": caixas(db, chave_loja), "versao_minima": VERSAO_MINIMA, "sem_contato_min": SEM_CONTATO_MIN,
                "parciais": [dict(u._mapping) for u in ultimas]}

    @router.post(prefixo + "/caixa/atualizar")
    def pedir_envio(chave_loja: str = Depends(loja_da_sessao)):
        """Os números de agora: o caixa ligado manda o retrato em segundos."""
        from backend.retaguarda import avisar_caixa
        avisar_caixa(chave_loja)
        return {"pedido": True}

    @router.get(prefixo + "/caixa/parcial/{ident}")
    def ver_parcial(ident: int, chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        return folha(db, chave_loja, ident)

    @router.get(prefixo + "/caixa/parcial/{ident}/pdf")
    def parcial_em_pdf(ident: int, chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        from backend.fechamentos import _pdf
        achada = folha(db, chave_loja, ident)
        if not achada["texto"]:
            raise HTTPException(status_code=404, detail="Esta parcial não tem folha.")
        nome = f"parcial-{achada['situacao_em'][:16].replace(' ', '-').replace(':', 'h')}.pdf"
        return Response(content=_pdf(achada["texto"]), media_type="application/pdf", headers={
            "Content-Disposition": f'attachment; filename="{nome}"', "Cache-Control": "no-store"})
