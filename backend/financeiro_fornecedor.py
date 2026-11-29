"""Financeiro da central: o dinheiro de verdade, não só o valor dos planos cadastrados.

Tudo vem do que a nuvem já guarda: cobranças do Mercado Pago (mensalidades de lojas e redes) e serviços avulsos da
retaguarda. Mês de referência é o do vencimento da cobrança. Licença liberada à mão (sem plano) não entra: não passou
pelo Mercado Pago e a nuvem não sabe se foi paga.
"""
from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from sqlalchemy.orm import Session

from backend.database import get_db

DIAS_PERDIDA = 30


def _mes_valido(mes: str | None, hoje: date) -> str:
    if not mes:
        return hoje.strftime("%Y-%m")
    try:
        date.fromisoformat(mes + "-01")
    except ValueError:
        raise HTTPException(422, "Mês no formato AAAA-MM.") from None
    return mes


def _proximo(mes: str) -> str:
    ano, m = int(mes[:4]), int(mes[5:7])
    return f"{ano + (m == 12):04d}-{(m % 12) + 1:02d}"


def resumo(db: Session, mes: str, hoje: date | None = None) -> dict:
    from backend.cobranca_mercadopago import Cobranca, Plano
    from backend.main import Loja
    from backend.retaguarda import RetaguardaServico
    hoje = hoje or date.today()
    hoje_iso = hoje.isoformat()
    lojas = {l.chave_loja: l for l in db.query(Loja)}
    nome = lambda chave: lojas[chave].nome if chave in lojas else chave   # noqa: E731
    planos = {p.id: p for p in db.query(Plano)}

    pago = aberto = atrasado_mes = 0
    for c in db.query(Cobranca).filter(Cobranca.vencimento.like(mes + "%")):
        if c.status == "aprovada":
            pago += c.valor_cent
        elif c.status in ("estornada", "criando"):
            continue
        elif c.vencimento[:10] < hoje_iso:
            atrasado_mes += c.valor_cent
        else:
            aberto += c.valor_cent

    # Quem deve, de qualquer mês: cobrança vencida e não paga.
    devedores: dict[str, dict] = {}
    for c in (db.query(Cobranca).filter(Cobranca.status.notin_(("aprovada", "estornada", "criando")),
                                        Cobranca.vencimento < hoje_iso).order_by(Cobranca.vencimento)):
        if c.chave_loja in lojas and not lojas[c.chave_loja].ativa:
            continue
        d = devedores.setdefault(c.chave_loja, {"chave": c.chave_loja, "nome": nome(c.chave_loja), "valor_cent": 0,
                                                "cobrancas": 0, "desde": c.vencimento[:10], "whatsapp": ""})
        d["valor_cent"] += c.valor_cent
        d["cobrancas"] += 1
        plano = planos.get(c.plano)
        if plano is not None and plano.whatsapp and not d["whatsapp"]:
            d["whatsapp"] = "".join(ch for ch in plano.whatsapp if ch.isdigit())[:15]
    for d in devedores.values():
        d["dias"] = (hoje - date.fromisoformat(d["desde"])).days

    servicos_pagos = sum(s.valor_cent for s in db.query(RetaguardaServico).filter(RetaguardaServico.pago_em.like(mes + "%")))
    servicos_abertos = sum(s.valor_cent for s in db.query(RetaguardaServico).filter(RetaguardaServico.pago_em.is_(None)))

    # Previsão do mês seguinte: os planos que estão de pé (loja ativa, ou rede).
    previsao = 0
    for p in planos.values():
        if p.grupo_id or (p.chave_loja in lojas and lojas[p.chave_loja].ativa):
            previsao += p.valor_cent

    # Saídas: lojas desativadas, e ativas com licença vencida há mais de 30 dias (na prática, pararam de pagar).
    paradas = []
    for l in lojas.values():
        if not l.ativa:
            paradas.append({"chave": l.chave_loja, "nome": l.nome, "motivo": "Desativada"})
            continue
        try:
            vencida = l.licenca_ate and (hoje - date.fromisoformat(l.licenca_ate[:10])).days > DIAS_PERDIDA
        except ValueError:
            vencida = False
        if vencida:
            paradas.append({"chave": l.chave_loja, "nome": l.nome,
                            "motivo": f"Licença vencida desde {l.licenca_ate[8:10]}/{l.licenca_ate[5:7]}/{l.licenca_ate[:4]}"})

    historico = []
    ano, m = int(mes[:4]), int(mes[5:7])
    for i in range(5, -1, -1):
        mm = m - i
        aa = ano + (mm - 1) // 12
        mm = (mm - 1) % 12 + 1
        chave_mes = f"{aa:04d}-{mm:02d}"
        recebido = sum(c.valor_cent for c in db.query(Cobranca).filter(Cobranca.vencimento.like(chave_mes + "%"),
                                                                         Cobranca.status == "aprovada"))
        recebido += sum(s.valor_cent for s in db.query(RetaguardaServico).filter(RetaguardaServico.pago_em.like(chave_mes + "%")))
        historico.append({"mes": chave_mes, "recebido_cent": recebido})

    return {
        "mes": mes,
        "mensalidades": {"pago_cent": pago, "a_vencer_cent": aberto, "atrasado_cent": atrasado_mes},
        "servicos": {"pago_cent": servicos_pagos, "em_aberto_cent": servicos_abertos},
        "recebido_cent": pago + servicos_pagos,
        "devedores": sorted(devedores.values(), key=lambda d: (-d["valor_cent"], d["nome"])),
        "devido_total_cent": sum(d["valor_cent"] for d in devedores.values()),
        "previsao": {"mes": _proximo(mes), "valor_cent": previsao},
        "paradas": sorted(paradas, key=lambda p: p["nome"]),
        "historico": historico,
    }


def instalar_fornecedor(app: FastAPI, sessao, obter, auditar) -> APIRouter:
    router = APIRouter()

    @router.get("/v1/fornecedor/financeiro")
    def financeiro(mes: str | None = Query(None, max_length=7), _=Depends(sessao), db: Session = Depends(get_db)):
        return resumo(db, _mes_valido(mes, date.today()))

    app.include_router(router)
    return router
