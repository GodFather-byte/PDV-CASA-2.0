"""Alertas ao fornecedor por e-mail, sem precisar abrir a central.

Os casos:
- caixa que parou de mandar dados com o turno aberto (caiu no meio do expediente: luz, internet ou o programa fechou);
- erro novo recebido de um caixa (só nível "error"; aviso fica de fora);
- atualização que não subiu num caixa (a troca automática fica parada até alguém conferir);
- caixa que trocou de versão (só no celular, vários num aviso só);
- pedido de ajuda que o dono abriu pelo painel (sai na hora, por `avisar_pedido_de_ajuda`).

Vai para PDV_CENTRAL_EMAIL, ou para o destino do resumo de vencimentos (PDV_AVISOS_EMAIL / EMAIL_FROM).
Cada acontecimento sai uma vez só (tabela `fornecedor_alertas`). A varredura roda fora da requisição, no máximo a cada
10 minutos por processo, e junta tudo num e-mail. E-mail fora do ar: fica no log e tenta na próxima varredura.

A varredura não acorda o Neon sozinha (antes ela rodava a cada 10 min o dia todo e deixava o banco ligado 24 h).
Ela vai "de carona": só roda quando este processo acabou de usar o banco (um caixa mandou vendas, o painel abriu).
Para não perder a queda da única loja aberta, há um vigia só de memória: quando uma loja que sondava a nuvem
(GET /v1/sync/pedido a cada 25 s) fica calada MINUTOS_CAIDO, a varredura roda uma vez por conta própria.

Caixa parado não é caixa caído. Com o turno aberto e sem venda há 15 min, o caixa fica ocioso e para de mandar o
retrato de propósito (src/sync/ociosidade.py), para o banco dormir; só a virada do dia (por volta de 06:15) manda
um retrato. Ele continua sondando a nuvem a cada 25 s, e isso só mexe na memória. Por isso a loja que sondou há
menos de MINUTOS_SONDAGEM_VIVA não entra como caída: a queda de verdade (luz, internet, programa fechado) também
cala a sondagem. Depois de um deploy a memória zera; nos primeiros CARENCIA_SEG não se avisa queda nenhuma, para os
caixas terem tempo de perguntar de novo. Limite: a sondagem é por loja, não por caixa (loja com dois caixas e só um
caído não é avisada enquanto o outro sondar).
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import Column, String

from backend.database import Base

log = logging.getLogger("pdv.nuvem")

MINUTOS_CAIDO = 60          # o retrato sai a cada 15 min; uma hora sem nada com o turno aberto é queda
HORAS_CAIDO_MAX = 24        # mais velho que isso não é novidade (o PC ficou desligado), não avisa
HORAS_ERRO = 2
INTERVALO_SEG = 600
DIAS_GUARDAR = 60
JANELA_CARONA_SEG = 60      # o banco foi usado há menos de 1 min: ainda está acordado, a varredura não custa nada
MINUTOS_SONDAGEM_VIVA = 10  # a loja sondou a nuvem há menos que isso: o caixa está ligado, só ocioso
CARENCIA_SEG = 5 * 60       # depois de um deploy a memória das sondagens está vazia: espera os caixas perguntarem

_trava = threading.Lock()
_proxima = 0.0
_ultima_varredura = 0.0     # relógio monotônico do início da última varredura deste processo
_inicio = time.monotonic()  # quando este processo subiu (a memória das sondagens começa vazia)


class AlertaFornecedor(Base):
    __tablename__ = "fornecedor_alertas"
    chave = Column(String(200), primary_key=True)     # identifica o acontecimento: avisa uma vez só
    tipo = Column(String(20), nullable=False)
    loja = Column(String(64), nullable=False, index=True)
    criado_em = Column(String(19), nullable=False, index=True)


def destino() -> str:
    from backend import avisos_fornecedor
    return (os.environ.get("PDV_CENTRAL_EMAIL") or "").strip() or avisos_fornecedor.destino()


def _fmt(momento: datetime) -> str:
    return momento.strftime("%Y-%m-%d %H:%M:%S")


def _ja_avisado(db, chave: str) -> bool:
    return db.get(AlertaFornecedor, chave[:200]) is not None


def lojas_sondando(agora: float | None = None) -> set[str] | None:
    """Lojas que sondaram a nuvem há menos de MINUTOS_SONDAGEM_VIVA (caixa ligado). Só memória.
    None durante a carência depois de um deploy: ainda não dá para saber quem está ligado."""
    from backend.memoria_nuvem import memoria
    agora = time.monotonic() if agora is None else agora
    if agora - _inicio < CARENCIA_SEG:
        return None
    return {chave for chave, ultima in memoria.sondagens().items() if agora - ultima < MINUTOS_SONDAGEM_VIVA * 60}


def caixas_caidos(db, agora: datetime, sondando: set[str] | None = None) -> list[dict]:
    """Caixas de lojas ativas cujo último retrato tinha turno aberto, que estão calados há mais de uma hora e cuja
    loja também parou de sondar a nuvem. `sondando` são as lojas com sondagem recente (padrão: a memória)."""
    from backend.main import Loja
    from backend.leitura_economica import retratos
    from backend.painel import PainelCaixa
    if sondando is None:
        sondando = lojas_sondando()
        if sondando is None:
            return []                                   # carência depois do deploy: não sabe quem está ligado
    nomes = {l.chave_loja: l.nome for l in db.query(Loja).filter_by(ativa=True)}
    limite, velho = _fmt(agora - timedelta(minutes=MINUTOS_CAIDO)), _fmt(agora - timedelta(hours=HORAS_CAIDO_MAX))
    saida = []
    for c in retratos(db, PainelCaixa.recebido_em <= limite, PainelCaixa.recebido_em >= velho):
        if c.chave_loja not in nomes or c.chave_loja in sondando:
            continue                                    # loja inativa, ou caixa ligado e só ocioso (ainda sonda)
        try:
            foto = json.loads(c.dados)
        except (TypeError, ValueError):
            continue
        caixa = foto.get("caixa") if isinstance(foto, dict) else None
        if not isinstance(caixa, dict):
            continue                                    # turno fechado: o caixa desligou no fim do dia, normal
        chave = f"caido|{c.chave_loja}|{c.terminal_id}|{c.recebido_em}"
        if _ja_avisado(db, chave):
            continue
        saida.append({"chave": chave, "tipo": "caido", "loja": c.chave_loja, "texto":
                      f"{nomes[c.chave_loja]} ({c.chave_loja}): o caixa {c.terminal or ''} parou de mandar dados com o "
                      f"turno aberto (operador {str(caixa.get('operador') or '?')[:40]}). Último contato "
                      f"{c.recebido_em[11:16]} de {c.recebido_em[8:10]}/{c.recebido_em[5:7]}."})
    return saida


def erros_novos(db, agora: datetime) -> list[dict]:
    from backend.erros_caixa import ErroCaixa
    from backend.main import Loja
    nomes = {l.chave_loja: l.nome for l in db.query(Loja).filter_by(ativa=True)}
    saida = []
    for e in (db.query(ErroCaixa).filter(ErroCaixa.atualizado_em >= _fmt(agora - timedelta(hours=HORAS_ERRO)),
                                         ErroCaixa.nivel == "error").order_by(ErroCaixa.atualizado_em)):
        if e.chave_loja not in nomes:
            continue
        chave = f"erro|{e.chave_loja}|{e.assinatura}"
        if _ja_avisado(db, chave):
            continue
        saida.append({"chave": chave, "tipo": "erro", "loja": e.chave_loja, "texto":
                      f"{nomes[e.chave_loja]} ({e.chave_loja}): erro novo em {e.modulo or 'módulo ?'}: "
                      f"{(e.mensagem or '').strip()[:200]}"})
    return saida


def trocas_de_versao(db, agora: datetime) -> tuple[list[dict], list[dict]]:
    """(as que não subiram, as que deram certo nas últimas 24 h) entre os caixas que falaram com a nuvem de ontem para cá."""
    from backend.leitura_economica import retratos
    from backend.main import Loja
    from backend.painel import PainelCaixa
    nomes = {l.chave_loja: l.nome for l in db.query(Loja).filter_by(ativa=True)}
    ontem = _fmt(agora - timedelta(hours=24))
    falhas, feitas = [], []
    for c in retratos(db, PainelCaixa.recebido_em >= ontem):
        if c.chave_loja not in nomes:
            continue
        try:
            foto = json.loads(c.dados)
        except (TypeError, ValueError):
            continue
        if not isinstance(foto, dict):
            continue
        nome, caixa = nomes[c.chave_loja], f" (caixa {c.terminal})" if (c.terminal or 1) != 1 else ""
        parada = foto.get("atualizacao_travada")
        if isinstance(parada, dict) and parada.get("versao"):
            versao = str(parada["versao"])[:20]
            chave = f"travada|{c.chave_loja}|{c.terminal_id}|{versao}"
            if not _ja_avisado(db, chave):
                falhas.append({"chave": chave, "tipo": "travada", "loja": c.chave_loja, "texto":
                               f"{nome}{caixa}: a atualização para a {versao} não subiu"
                               f" ({str(parada.get('detalhe') or parada.get('situacao') or 'sem detalhe')[:120]})."})
        versao, desde = str(foto.get("versao_programa") or "")[:20], str(foto.get("versao_desde") or "")
        if versao and desde >= ontem:                       # caixa que não manda desde quando roda fica de fora
            chave = f"atualizou|{c.chave_loja}|{c.terminal_id}|{versao}"
            if not _ja_avisado(db, chave):
                feitas.append({"chave": chave, "tipo": "atualizou", "loja": c.chave_loja, "nome": nome + caixa, "versao": versao})
    return falhas, feitas


def _avisar_trocas(db, feitas: list[dict], agora: datetime) -> int:
    """Um aviso por versão com todos os caixas que entraram nela, no celular do fornecedor. Não vira e-mail."""
    from backend import avisos_celular
    if not feitas or not avisos_celular.ha_central(db):
        return 0
    mandados = 0
    for versao in sorted({f["versao"] for f in feitas}):
        desta = [f for f in feitas if f["versao"] == versao]
        nomes = [f["nome"] for f in desta]
        texto_ = ", ".join(nomes[:5]) + (f" e mais {len(nomes) - 5}" if len(nomes) > 5 else "") + f" na versão {versao}."
        mandados += bool(avisos_celular.mandar(db, [avisos_celular.CENTRAL], "Caixa atualizado" if len(desta) == 1 else
                                               f"{len(desta)} caixas atualizados", texto_, "/central/", "c|" + desta[0]["chave"]))
        for f in desta:
            db.merge(AlertaFornecedor(chave=f["chave"][:200], tipo="atualizou", loja=f["loja"][:64], criado_em=_fmt(agora)))
    db.commit()
    return mandados


def texto(itens: list[dict], agora: datetime) -> tuple[str, str]:
    caidos = sum(1 for i in itens if i["tipo"] == "caido")
    erros = sum(1 for i in itens if i["tipo"] == "erro")
    travadas = sum(1 for i in itens if i["tipo"] == "travada")
    partes = ([f"{caidos} caixa(s) caído(s)"] if caidos else []) + ([f"{erros} erro(s) novo(s)"] if erros else []) \
        + ([f"{travadas} atualização(ões) parada(s)"] if travadas else [])
    assunto = "WillPDV: " + " e ".join(partes) + f" — {agora.strftime('%d/%m %H:%M')}"
    linhas = ["Alertas das suas lojas:", ""]
    linhas += ["- " + i["texto"] for i in itens]
    linhas += ["", "Abra a central (endereço da nuvem + /central/) para ver o detalhe da loja.",
               "Cada acontecimento é avisado uma vez só."]
    return assunto, "\n".join(linhas)


def varrer(db, agora: datetime | None = None, enviar=None) -> dict:
    """Procura acontecimentos novos e manda um e-mail com todos. Devolve {"enviados", "motivo"}."""
    agora = agora or datetime.now()
    from backend import avisos_celular
    para = destino()
    if not para and not avisos_celular.ha_central(db):
        return {"enviados": 0, "motivo": "Sem e-mail de destino."}
    paradas, feitas = trocas_de_versao(db, agora)
    _avisar_trocas(db, feitas, agora)
    itens = caixas_caidos(db, agora) + erros_novos(db, agora) + paradas
    if not itens:
        return {"enviados": 0, "motivo": "Nada novo."}
    itens = itens[:30]
    avisos_celular.a_central(db, itens)
    if not para:
        return {"enviados": 0, "motivo": "Sem e-mail de destino."}
    if enviar is None:
        from backend.cobranca_mercadopago import enviar_email as enviar
    assunto, corpo = texto(itens, agora)
    try:
        enviar(para, assunto, corpo)
    except Exception as erro:  # noqa: BLE001 - e-mail fora do ar tenta de novo na próxima varredura
        log.error("Alertas ao fornecedor não enviados: %s", type(erro).__name__)
        return {"enviados": 0, "motivo": "E-mail não enviado."}
    for i in itens:
        db.merge(AlertaFornecedor(chave=i["chave"][:200], tipo=i["tipo"], loja=i["loja"][:64], criado_em=_fmt(agora)))
    db.query(AlertaFornecedor).filter(
        AlertaFornecedor.criado_em < _fmt(agora - timedelta(days=DIAS_GUARDAR))).delete(synchronize_session=False)
    db.commit()
    return {"enviados": len(itens), "motivo": f"Alertas enviados para {para}."}


def avisar_pedido_de_ajuda(db, chave_loja: str, nome_loja: str, titulo: str, descricao: str, chamado_id: int,
                           enviar=None) -> bool:
    """O dono pediu ajuda pelo painel: avisa na hora. Devolve True se o e-mail saiu."""
    from backend import avisos_celular
    try:
        avisos_celular.a_central(db, [{"tipo": "ajuda", "chave": f"ajuda|{chamado_id}", "texto": f"{nome_loja}: {titulo}"}])
    except Exception as erro:  # noqa: BLE001 - o e-mail e o chamado seguem
        log.error("Pedido de ajuda não foi para o celular: %s", type(erro).__name__)
    para = destino()
    if not para:
        return False
    if enviar is None:
        from backend.cobranca_mercadopago import enviar_email as enviar
    try:
        enviar(para, f"WillPDV: {nome_loja} pediu ajuda — {titulo[:80]}", "\n".join([
            f"A loja {nome_loja} ({chave_loja}) abriu um pedido de ajuda pelo painel do dono.", "",
            f"Assunto: {titulo}", "", descricao, "",
            f"Chamado #{chamado_id}. Responda na central: abra a loja > Suporte > Chamados de suporte."]))
    except Exception as erro:  # noqa: BLE001
        log.error("Aviso de pedido de ajuda não enviado: %s", type(erro).__name__)
        return False
    db.merge(AlertaFornecedor(chave=f"ajuda|{chamado_id}", tipo="ajuda", loja=chave_loja[:64],
                              criado_em=_fmt(datetime.now())))
    db.commit()
    return True


def _loja_calou_desde_a_ultima_varredura(agora: float) -> bool:
    """Vigia: alguma loja parou de sondar há MINUTOS_CAIDO e ainda não houve varredura depois disso. Só memória."""
    from backend.memoria_nuvem import memoria
    silencio = MINUTOS_CAIDO * 60
    return any(ultima + silencio > _ultima_varredura for ultima in memoria.lojas_caladas(silencio, agora).values())


def deve_varrer(agora: float | None = None) -> bool:
    """Só memória. True quando a varredura pode rodar sem acordar o banco à toa."""
    from backend.database import banco_acordado
    agora = time.monotonic() if agora is None else agora
    if agora < _proxima:
        return False
    return banco_acordado(JANELA_CARONA_SEG) or _loja_calou_desde_a_ultima_varredura(agora)


def _celular_da_central() -> bool:
    """Só memória: há celular do fornecedor cadastrado, até onde este processo sabe."""
    from backend import avisos_celular
    guardado = avisos_celular._destinos
    return guardado is not None and avisos_celular.CENTRAL in guardado[1]


def disparar_em_segundo_plano() -> bool:
    """Chamado em toda requisição: só memória. Roda a varredura no máximo a cada 10 minutos neste processo, e só de
    carona (banco recém-usado) ou quando uma loja calou."""
    global _proxima, _ultima_varredura
    if not (destino() or _celular_da_central()) or not deve_varrer() or not _trava.acquire(blocking=False):
        return False
    _proxima = time.monotonic() + INTERVALO_SEG
    _ultima_varredura = time.monotonic()

    def rodar():
        try:
            from backend.main import SessionLocal
            with SessionLocal() as db:
                varrer(db)
        except Exception:  # noqa: BLE001
            log.error("Varredura de alertas falhou (erro interno).")
        finally:
            _trava.release()

    threading.Thread(target=rodar, name="alertas-fornecedor", daemon=True).start()
    return True
