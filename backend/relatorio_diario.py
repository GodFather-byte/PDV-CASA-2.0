"""Relatório diário de vendas por e-mail: todo dia, a partir das 08:00 (horário de Brasília), cada loja com o envio
ligado recebe o relatório do dia operacional anterior, com tudo explicado.

O dono liga e põe os e-mails no painel (aba Relatórios). Não há worker separado no Render grátis: qualquer requisição
à nuvem chama `disparar_em_segundo_plano()`, que só olha a memória e, depois das 08:00, roda o envio numa linha de
execução à parte. Um agendamento do GitHub também faz uma chamada às 08:00 para acordar o servidor se nenhum caixa
estiver ligado. Cada loja só recebe uma vez por dia: a linha é reservada no banco antes do envio (vale com mais de um
processo) e volta a ficar pendente se o e-mail falhar.

Os números saem das vendas que o caixa já manda ao painel (as mesmas da aba Hoje) e do último retrato de cada caixa
(fechamentos de caixa, sangrias, comissões e estoque).
"""
from __future__ import annotations

import logging
import re
import threading
import time
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import Boolean, Column, String, update
from sqlalchemy.orm import Session

from backend.database import Base, soltar

log = logging.getLogger("pdv.relatorio_diario")

HORA_ENVIO = 8
LIMITE_EMAILS = 3
PRODUTOS_NO_EMAIL = 60
ESPERA_NOVA_TENTATIVA_SEG = 30 * 60
EMAIL_RE = re.compile(r"^[^@\s,;<>]{1,64}@[^@\s,;<>]{1,190}\.[A-Za-z]{2,24}$")
DIAS_SEMANA = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")


class RelatorioDiario(Base):
    __tablename__ = "relatorios_diarios"
    chave_loja = Column(String, primary_key=True)
    emails = Column(String(300), nullable=False, default="")
    ativo = Column(Boolean, nullable=False, default=False)
    ultimo_dia = Column(String(10), nullable=True)            # dia do último relatório enviado (ou reservado)
    ultimo_status = Column(String(200), nullable=False, default="")
    atualizado_em = Column(String(19), nullable=False, default="")


# ---------------------------------------------------------------- horário de Brasília
def agora_brasilia() -> datetime:
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/Sao_Paulo"))
    except Exception:                                     # noqa: BLE001 - sem base de fusos: Brasília é UTC-3
        return datetime.now(timezone(timedelta(hours=-3)))


def dia_do_relatorio(agora: datetime | None = None) -> str | None:
    """O dia que deve ser mandado agora: o de ontem, a partir das 08:00. Antes disso, nada."""
    agora = agora or agora_brasilia()
    if agora.hour < HORA_ENVIO:
        return None
    return (agora.date() - timedelta(days=1)).isoformat()


def virada_da_loja(db: Session, chave_loja: str) -> int:
    """Hora em que o dia da loja vira (0 a 23): a configuração do caixa, que vem no retrato; 6 de fábrica e enquanto a
    loja não mandou nenhum retrato."""
    from backend import painel
    dados, _, _ = painel._retrato(db, chave_loja)
    try:
        hora = int(dados.get("virada_dia_hora"))
    except (TypeError, ValueError):
        hora = 6
    return min(max(hora, 0), 23)


def periodo_do_dia(db: Session, chave_loja: str, dia: str) -> tuple[datetime, datetime]:
    """(início, fim) do dia operacional `dia` na loja: da hora da virada até a mesma hora do dia seguinte."""
    inicio = datetime.fromisoformat(dia) + timedelta(hours=virada_da_loja(db, chave_loja))
    return inicio, inicio + timedelta(days=1)


def espera_do_dia(db: Session, chave_loja: str, dia: str, agora: datetime) -> int:
    """Quantos segundos o relatório de `dia` ainda tem de esperar nesta loja; 0 = pode sair.

    Loja cujo dia vira antes das 08:00 não espera: quando o envio começa, o dia fechou faz tempo e as vendas já
    chegaram. A que vira às 08:00 ou depois (a adega que troca de caixa às 8h e fecha o dia junto) tem o fim do dia
    em cima do envio: o relatório espera o dia fechar e o caixa mandar as últimas vendas, como o relatório de
    horário: pede o envio ao caixa e aguarda até 20 minutos. Loja que não fala com a nuvem há um dia não é esperada."""
    inicio, fim = periodo_do_dia(db, chave_loja, dia)
    if inicio.hour < HORA_ENVIO:
        return 0
    if agora < fim:
        return int((fim - agora).total_seconds()) + 1
    from backend import relatorio_horario as horario
    caixas = horario.situacao_dos_caixas(db, chave_loja, inicio, fim)
    if (not caixas["vivo"] or (agora - fim).total_seconds() >= horario.ESPERA_DADOS_SEG
            or (caixas["completo"] and not caixas["pendentes"])):
        return 0
    horario._pedir_envio(chave_loja, f"dia {dia}")
    return horario.OLHAR_CADA_SEG


# ---------------------------------------------------------------- configuração da loja
def _dicionarios(lista) -> list[dict]:
    """Itens e pagamentos de uma venda como vieram do caixa: só o que tem o formato esperado."""
    return [x for x in lista if isinstance(x, dict)] if isinstance(lista, list) else []


def limpar_emails(texto: str) -> list[str]:
    emails = []
    for parte in re.split(r"[,;\s]+", texto or ""):
        parte = parte.strip().lower()
        if not parte:
            continue
        if not EMAIL_RE.fullmatch(parte):
            raise ValueError(f"E-mail inválido: {parte[:60]}")
        if parte not in emails:
            emails.append(parte)
    if len(emails) > LIMITE_EMAILS:
        raise ValueError(f"Use no máximo {LIMITE_EMAILS} e-mails.")
    return emails


def config(db: Session, chave_loja: str) -> dict:
    linha = db.get(RelatorioDiario, chave_loja)
    from backend.cobranca_mercadopago import brevo_configurado, smtp_configurado
    return {"emails": (linha.emails if linha else "").split(",") if linha and linha.emails else [],
            "ativo": bool(linha.ativo) if linha else False, "ultimo_dia": linha.ultimo_dia if linha else None,
            "ultimo_status": linha.ultimo_status if linha else "", "hora": f"{HORA_ENVIO:02d}:00",
            "email_configurado": brevo_configurado() or smtp_configurado()}


def salvar(db: Session, chave_loja: str, emails_texto: str, ativo: bool) -> dict:
    emails = limpar_emails(emails_texto)
    if ativo and not emails:
        raise ValueError("Informe pelo menos um e-mail para ligar o relatório.")
    linha = db.get(RelatorioDiario, chave_loja)
    if linha is None:
        linha = RelatorioDiario(chave_loja=chave_loja)
        db.add(linha)
        # Ligado hoje depois das 08:00: o relatório de ontem não sai sozinho (use "Enviar agora"), o de amanhã sim.
        linha.ultimo_dia = dia_do_relatorio()
    linha.emails = ",".join(emails)
    linha.ativo = bool(ativo)
    linha.atualizado_em = agora_brasilia().strftime("%Y-%m-%d %H:%M:%S")
    db.commit()
    return config(db, chave_loja)


# ---------------------------------------------------------------- o relatório
def _dinheiro(cent: int) -> str:
    valor = f"{abs(int(cent)) / 100:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-R$ " if cent < 0 else "R$ ") + valor


def _qtd(valor) -> str:
    numero = float(valor or 0)
    return str(int(numero)) if numero == int(numero) else f"{numero:.3f}".rstrip("0").replace(".", ",")


def _custo(vendas: list[dict]) -> tuple[int, bool]:
    """Custo dos produtos vendidos (CMV) com o que o caixa mandou; False se algum item veio sem custo."""
    total, completo = 0, True
    for v in vendas:
        if v.get("status") != "fechada":
            continue
        for i in v.get("itens") or []:
            if i.get("cancelado"):
                continue
            if i.get("custo_linha_cent") is None:
                completo = False
                continue
            total += int(i.get("custo_linha_cent") or 0)
    return total, completo


def montar(db: Session, chave_loja: str, dia: str) -> tuple[str, str]:
    """(assunto, corpo) do relatório de `dia` para a loja. Texto simples, que todo e-mail abre bem no celular."""
    from backend import painel
    from backend import painel_devolucoes as devolucoes
    from backend.main import Loja
    loja = db.query(Loja).filter(Loja.chave_loja == chave_loja).first()
    nome = (loja.nome if loja is not None else "") or chave_loja
    data = date.fromisoformat(dia)
    vendas = painel._vendas_do_dia(db, chave_loja, dia)
    r = painel.resumo_do_dia(vendas)
    v = r["vendas"]
    devol = devolucoes.resumo(db, chave_loja, dia, dia)
    anterior = painel.resumo_do_dia(painel._vendas_do_dia(db, chave_loja, (data - timedelta(days=7)).isoformat()))
    custo, custo_completo = _custo(vendas)
    liquido = v["faturamento_cent"] - devol["valor_cent"]
    linhas: list[str] = []
    add = linhas.append
    secao = iter(range(1, 20))

    def titulo(texto: str) -> None:
        add(f"{next(secao)}) {texto}")
    add(f"RELATÓRIO DE VENDAS — {nome}")
    inicio, fim = periodo_do_dia(db, chave_loja, dia)
    add(f"{DIAS_SEMANA[data.weekday()]}, {data.strftime('%d/%m/%Y')}: das {inicio.strftime('%H:%M de %d/%m')} às "
        f"{fim.strftime('%H:%M de %d/%m')} (a hora em que o dia vira é a das configurações do caixa)")
    add("")
    titulo("RESUMO DO DIA")
    add(f"Faturamento: {_dinheiro(v['faturamento_cent'])} em {v['quantidade']} venda(s).")
    ant = anterior["vendas"]["faturamento_cent"]
    if ant:
        pct = (v["faturamento_cent"] - ant) * 100 / ant
        add(f"   Comparado com o mesmo dia da semana passada ({_dinheiro(ant)}): "
            f"{abs(pct):.0f}% {'a mais' if pct >= 0 else 'a menos'}.")
    else:
        add("   Sem vendas no mesmo dia da semana passada para comparar.")
    add(f"Ticket médio: {_dinheiro(v['ticket_medio_cent'])} (quanto cada venda deixou, em média).")
    unidades = sum(float(i.get("quantidade") or 0) for x in vendas if x.get("status") == "fechada"
                   for i in _dicionarios(x.get("itens")) if not i.get("cancelado"))
    add(f"Unidades vendidas: {_qtd(unidades)}.")
    if devol["valor_cent"]:
        add(f"Devoluções: {_dinheiro(devol['valor_cent'])}. Faturamento líquido: {_dinheiro(liquido)}.")
    if v["desconto_cent"]:
        add(f"Descontos dados: {_dinheiro(v['desconto_cent'])} (já descontados do faturamento).")
    if r.get("atacado_economia_cent"):
        add(f"Preço de atacado/promoção: os clientes economizaram {_dinheiro(r['atacado_economia_cent'])}.")
    if v["canceladas"]:
        add(f"Vendas canceladas: {v['canceladas']} ({_dinheiro(v['canceladas_cent'])}). Confira o motivo de cada uma "
            "no painel, aba Vendas.")
    if custo and v["faturamento_cent"]:
        lucro = v["faturamento_cent"] - custo
        add(f"Custo dos produtos vendidos: {_dinheiro(custo)}. Lucro bruto: {_dinheiro(lucro)} "
            f"({lucro * 100 / v['faturamento_cent']:.0f}% de margem)"
            + ("" if custo_completo else ". Atenção: há produtos sem custo cadastrado, o lucro real é menor") + ".")
    elif v["faturamento_cent"]:
        add("Lucro: sem custo cadastrado nos produtos vendidos. Cadastre o preço de custo para ver o lucro aqui.")
    add("")
    fechadas = [x for x in vendas if x.get("status") == "fechada"]
    canceladas = [x for x in vendas if x.get("status") == "cancelada"]
    from backend.setores import por_setor
    setores = por_setor(fechadas)
    if setores:                    # cozinha (lanches, porções) x setor principal (a adega)
        titulo("POR SETOR")
        total_setores = sum(s["valor_cent"] for s in setores)
        for s in setores:
            parte = s["valor_cent"] * 100 / total_setores if total_setores else 0
            add(f"- {s['nome']}: {_dinheiro(s['valor_cent'])} em {_qtd(s['quantidade'])} item(ns) ({parte:.0f}%)")
        add("   Valor dos produtos, antes de desconto, serviço e taxa de entrega.")
        add("")
    titulo("COMO FOI PAGO")
    if r["formas"]:
        vezes: dict[str, int] = defaultdict(int)
        for x in fechadas:
            for pg in _dicionarios(x.get("pagamentos")):
                vezes[str(pg.get("tipo") or "")] += 1
        for f in r["formas"]:
            parte = f["valor_cent"] * 100 / v["faturamento_cent"] if v["faturamento_cent"] else 0
            add(f"- {f['tipo']}: {_dinheiro(f['valor_cent'])} em {vezes.get(f['tipo'], 0)} pagamento(s) ({parte:.0f}%)")
        add("   O dinheiro em espécie é o que deve estar na gaveta (menos troco inicial e sangrias).")
    else:
        add("Nenhum pagamento no dia.")
    add("")
    titulo("HORA A HORA")
    por_hora: dict[str, list] = defaultdict(lambda: [0, 0])
    for x in fechadas:
        bloco = por_hora[str(x.get("fechada_em") or "")[:13]]           # a hora de verdade: a madrugada fica no fim
        bloco[0] += 1
        bloco[1] += int(x.get("total_cent") or 0)
    for hora in sorted(por_hora):
        add(f"{hora[11:13]}h: {por_hora[hora][0]} venda(s), {_dinheiro(por_hora[hora][1])}")
    if por_hora:
        pico = max(por_hora, key=lambda h: por_hora[h][1])
        add(f"   Horário mais forte: {pico[11:13]}h ({_dinheiro(por_hora[pico][1])} em {por_hora[pico][0]} venda(s)).")
    else:
        add("Sem vendas.")
    add("")
    produtos: dict[str, list] = defaultdict(lambda: [0.0, 0])
    itens_cancelados = []
    for x in fechadas:
        for i in _dicionarios(x.get("itens")):
            if i.get("cancelado"):
                itens_cancelados.append((x, i))
                continue
            prod = produtos[str(i.get("nome") or "Sem nome")[:50]]
            prod[0] += float(i.get("quantidade") or 0)
            prod[1] += int(i.get("total_cent") or 0)
    ordenados = sorted(produtos.items(), key=lambda kv: (-kv[1][1], kv[0]))
    titulo(f"PRODUTOS VENDIDOS ({len(ordenados)})")
    for n, (nome_produto, (quantidade, valor)) in enumerate(ordenados[:PRODUTOS_NO_EMAIL], start=1):
        add(f"{n:>2}. {nome_produto} — {_qtd(quantidade)} un. — {_dinheiro(valor)}")
    if len(ordenados) > PRODUTOS_NO_EMAIL:
        resto = ordenados[PRODUTOS_NO_EMAIL:]
        add(f"    e mais {len(resto)} produtos somando {_dinheiro(sum(valor for _, (_, valor) in resto))}.")
    if not ordenados:
        add("Nenhum produto vendido.")
    add("")
    titulo("QUEM VENDEU")
    operadores: dict[str, list] = defaultdict(lambda: [0, 0, 0])
    for x in fechadas:
        quem = operadores[str(x.get("operador") or "Sem operador")[:40]]
        quem[0] += 1
        quem[1] += int(x.get("total_cent") or 0)
        quem[2] += int(x.get("desconto_cent") or 0)
    for nome_operador, (quantas, valor, desconto) in sorted(operadores.items(), key=lambda kv: -kv[1][1]):
        add(f"- {nome_operador}: {quantas} venda(s), {_dinheiro(valor)}"
            + (f", {_dinheiro(desconto)} em descontos" if desconto else ""))
    if not operadores:
        add("Ninguém vendeu.")
    add("")
    titulo("CANCELAMENTOS E DESCONTOS")
    for x in canceladas[:30]:
        add(f"- Cancelada: cupom {x.get('cupom') or '?'}, {str(x.get('fechada_em') or '')[11:16]}, "
            f"{_dinheiro(int(x.get('total_cent') or 0))}"
            + (f", por {x['cancelada_por']}" if x.get("cancelada_por") else "")
            + f". Motivo: {str(x.get('motivo_cancelamento') or 'não informado')[:120]}")
    if itens_cancelados:
        add(f"Itens cancelados dentro de vendas fechadas: {len(itens_cancelados)} "
            f"({_dinheiro(sum(int(i.get('total_cent') or 0) for _, i in itens_cancelados))}).")
        for x, i in itens_cancelados[:15]:
            add(f"   - {_qtd(i.get('quantidade'))} x {str(i.get('nome') or '')[:40]} (cupom {x.get('cupom') or '?'}, "
                f"{str(x.get('fechada_em') or '')[11:16]})")
    for x in [x for x in fechadas if int(x.get("desconto_cent") or 0) > 0][:30]:
        add(f"- Desconto: cupom {x.get('cupom') or '?'}, {str(x.get('fechada_em') or '')[11:16]}, "
            f"{_dinheiro(int(x['desconto_cent']))} numa venda de {_dinheiro(int(x.get('total_cent') or 0))}"
            + (f" ({x['operador']})" if x.get("operador") else ""))
    if not canceladas and not itens_cancelados and not v["desconto_cent"]:
        add("Nenhum cancelamento e nenhum desconto.")
    add("")
    pares = painel._ler_caixas(db, chave_loja)
    fechamentos, sangrias, acertos, estoque, abertos = [], [], [], {}, []
    for linha, dados in pares:
        turno_aberto = dados.get("caixa") if isinstance(dados.get("caixa"), dict) else None
        if turno_aberto and turno_aberto.get("aberto_em"):
            abertos.append((turno_aberto, linha.recebido_em, dados.get("momento")))
        fechamentos += [f for f in (painel._fechamentos_publicos(dados) or []) if f["dia"] == dia]
        sangrias += [s for s in (painel._sangrias_publicas(dados) or []) if s["dia"] == dia]
        bloco = painel._comissoes_publicas(dados) or {}
        acertos += [a for a in (bloco.get("acertos") or []) if a.get("dia") == dia]
        if isinstance(dados.get("estoque"), dict) and not estoque:
            estoque = dados["estoque"]
    titulo("CAIXA (FECHAMENTOS E SANGRIAS)")
    if fechamentos:
        for f in sorted(fechamentos, key=lambda f: f["fechado_em"]):
            diferenca = f["resultado_cent"]
            situacao = ("bateu certinho" if diferenca == 0 else
                        f"SOBROU {_dinheiro(diferenca)}" if diferenca > 0 else f"FALTOU {_dinheiro(-diferenca)}")
            add(f"- Turno {f['turno_numero']} ({f['operador'] or 'sem operador'}), aberto {f['aberto_em'][11:16]} e fechado "
                f"{f['fechado_em'][11:16]}: fundo {_dinheiro(f['valor_inicial_cent'])}, esperado "
                f"{_dinheiro(f['esperado_cent'])}, contado {_dinheiro(f['valor_final_cent'])} — {situacao}.")
        add("   'Esperado' é o que o sistema calcula que deveria ter na gaveta; 'contado' é o que o operador contou.")
    else:
        add("Nenhum turno fechado neste dia (ou o caixa ainda não mandou o fechamento).")
    if sangrias:
        total = sum(s["valor_cent"] for s in sangrias)
        add(f"Sangrias (dinheiro retirado da gaveta): {len(sangrias)}, total {_dinheiro(total)}.")
        for s in sangrias[:30]:
            add(f"   - {s['criado_em'][11:16]}: {_dinheiro(s['valor_cent'])} {('— ' + s['descricao']) if s['descricao'] else ''}"
                f"{(' (' + s['operador'] + ')') if s['operador'] else ''}")
    add("")
    if acertos:
        por_garota: dict[str, int] = defaultdict(int)
        for a in acertos:
            por_garota[f"{a['garota']} {a.get('nome') or ''}".strip()] += a["total_cent"]
        titulo("GAROTAS (COMISSÕES PAGAS)")
        add(f"Pago no dia: {_dinheiro(sum(a['dinheiro_cent'] + a['pix_cent'] for a in acertos))} "
            f"(dinheiro {_dinheiro(sum(a['dinheiro_cent'] for a in acertos))}, "
            f"Pix {_dinheiro(sum(a['pix_cent'] for a in acertos))}).")
        for quem, total in sorted(por_garota.items(), key=lambda kv: -kv[1])[:15]:
            add(f"   - {quem}: {_dinheiro(total)}")
        add("")
    titulo("ESTOQUE (AGORA)")
    abaixo = estoque.get("abaixo_minimo") or []
    if estoque:
        add(f"Produtos zerados: {estoque.get('zerados', 0)}. No mínimo ou abaixo: "
            f"{estoque.get('abaixo_minimo_total', len(abaixo))}.")
        for p in abaixo[:15]:
            add(f"   - {p.get('nome')}: {_qtd(p.get('qt_atual'))} {p.get('unidade') or ''} "
                f"(mínimo {_qtd(p.get('estoque_minimo'))})")
        if abaixo:
            add("   Estes são os produtos para repor primeiro.")
    else:
        add("O caixa ainda não mandou o estoque.")
    add("")
    atencao = []
    if v["canceladas"]:
        atencao.append(f"{v['canceladas']} venda(s) cancelada(s)")
    if any(f["resultado_cent"] < 0 for f in fechamentos):
        atencao.append("faltou dinheiro no fechamento de caixa")
    if any(f["esperado_cent"] > 0 and f["valor_final_cent"] == 0 for f in fechamentos):
        atencao.append("um operador declarou R$ 0,00 na gaveta (tudo indica que não contou o dinheiro)")
    for turno_aberto, recebido_em, momento in abertos:
        # As duas horas são do relógio do caixa (sem fuso no meio). Caixa que parou de mandar há mais de um dia fica de
        # fora: o turno pode ter sido fechado sem a nuvem saber.
        try:
            formato = "%Y-%m-%d %H:%M:%S"
            if (datetime.now() - datetime.strptime(str(recebido_em)[:19], formato)).total_seconds() > 86400:
                continue
            horas = (datetime.strptime(str(momento)[:19], formato)
                     - datetime.strptime(str(turno_aberto["aberto_em"])[:19], formato)).total_seconds() / 3600
        except ValueError:
            continue
        if horas > 30:
            atencao.append(f"o turno de {turno_aberto.get('operador') or 'um caixa'} está aberto há {int(horas // 24)} dia(s): "
                           "sem fechar todo dia, a diferença de caixa acumula")
    if v["faturamento_cent"] and v["desconto_cent"] * 10 > v["faturamento_cent"]:
        atencao.append("descontos acima de 10% do faturamento")
    if not vendas:
        atencao.append("nenhuma venda chegou: confira se o caixa abriu e está ligado à internet")
    add("PONTOS DE ATENÇÃO: " + ("; ".join(atencao) + "." if atencao else "nada fora do normal."))
    add("")
    add("Detalhes de cada venda: abra o painel do dono (aba Vendas).")
    add("Relatório automático do WillPDV · WB Sistemas. Para parar de receber, desligue no painel, aba Relatórios.")
    assunto = f"{nome}: vendas de {data.strftime('%d/%m')} — {_dinheiro(v['faturamento_cent'])}"
    return assunto[:150], "\n".join(linhas)


# ---------------------------------------------------------------- envio
_envios_manuais: dict[str, list[float]] = {}


def pode_enviar_agora(chave_loja: str, limite: int = 3, janela_seg: int = 3600) -> bool:
    """O botão "Enviar agora" vale no máximo `limite` vezes por hora por loja (é e-mail de verdade)."""
    agora = time.monotonic()
    with _trava_manual:
        vez = [t for t in _envios_manuais.get(chave_loja, []) if agora - t < janela_seg]
        if len(vez) >= limite:
            _envios_manuais[chave_loja] = vez
            return False
        vez.append(agora)
        _envios_manuais[chave_loja] = vez
        return True


_trava_manual = threading.Lock()


def enviar_para(db: Session, chave_loja: str, dia: str, emails: list[str], enviar=None) -> str:
    from backend.cobranca_mercadopago import enviar_email
    assunto, corpo = montar(db, chave_loja, dia)
    for email in emails:
        soltar(db)
        (enviar or enviar_email)(email, assunto, corpo)
    return f"Enviado em {agora_brasilia().strftime('%d/%m %H:%M')} para {len(emails)} e-mail(s)."


def enviar_pendentes(db: Session, dia: str | None = None, enviar=None) -> dict:
    """Manda o relatório de `dia` para cada loja ligada que ainda não recebeu. Reserva a linha antes (sem duplicar com
    outro processo) e devolve a reserva se o e-mail falhar, para a próxima tentativa. Loja cujo dia ainda não fechou
    na nuvem (`espera_do_dia`) fica para a próxima passada: aí o resultado traz `esperando` e `proxima_seg`."""
    dia = dia or dia_do_relatorio()
    if dia is None:
        return {"enviados": 0, "falhas": 0}
    agora = agora_brasilia().replace(tzinfo=None)
    enviados = falhas = esperando = 0
    proxima = None
    candidatos = db.query(RelatorioDiario).filter(RelatorioDiario.ativo.is_(True)).all()
    for linha in candidatos:
        if linha.ultimo_dia == dia or not linha.emails:
            continue
        try:
            espera = espera_do_dia(db, linha.chave_loja, dia, agora)
        except Exception as erro:                         # noqa: BLE001 - na dúvida, o relatório sai como sempre saiu
            log.error("Relatório diário: não consegui conferir o fim do dia de %s (%s).", linha.chave_loja,
                      type(erro).__name__)
            db.rollback()
            espera = 0
        if espera:
            esperando += 1
            proxima = espera if proxima is None else min(proxima, espera)
            continue
        anterior = linha.ultimo_dia
        reservado = db.execute(update(RelatorioDiario)
                               .where(RelatorioDiario.chave_loja == linha.chave_loja,
                                      RelatorioDiario.ultimo_dia.is_(None) if anterior is None
                                      else RelatorioDiario.ultimo_dia == anterior)
                               .values(ultimo_dia=dia)).rowcount
        db.commit()
        if reservado != 1:
            continue                                      # outro processo pegou esta loja
        try:
            status = enviar_para(db, linha.chave_loja, dia, linha.emails.split(","), enviar)
            enviados += 1
        except Exception as erro:                         # noqa: BLE001 - uma loja com problema não para as outras
            log.error("Relatório diário de %s não enviado: %s", linha.chave_loja, type(erro).__name__)
            db.rollback()
            db.execute(update(RelatorioDiario).where(RelatorioDiario.chave_loja == linha.chave_loja)
                       .values(ultimo_dia=anterior))
            status = f"Falhou em {agora_brasilia().strftime('%d/%m %H:%M')}: {str(erro)[:120]}"
            falhas += 1
        db.execute(update(RelatorioDiario).where(RelatorioDiario.chave_loja == linha.chave_loja)
                   .values(ultimo_status=status[:200]))
        db.commit()
    resultado = {"enviados": enviados, "falhas": falhas}
    if esperando:
        resultado.update(esperando=esperando, proxima_seg=proxima)
    return resultado


_trava = threading.Lock()
_feito: str | None = None                                 # dia cujo envio já terminou sem falhas neste processo
_proxima_tentativa = 0.0


def disparar_em_segundo_plano(agora: datetime | None = None) -> bool:
    """Chamado em toda requisição: só memória. Depois das 08:00, roda o envio uma vez por dia neste processo (e de novo
    em 30 min se alguma loja falhou, ou em um minuto enquanto alguma loja espera o dia dela fechar na nuvem). Devolve
    True se disparou."""
    global _proxima_tentativa
    dia = dia_do_relatorio(agora)
    if dia is None or _feito == dia or time.monotonic() < _proxima_tentativa or not _trava.acquire(blocking=False):
        return False

    def rodar():
        global _feito, _proxima_tentativa
        try:
            from backend.main import SessionLocal
            with SessionLocal() as db:
                resultado = enviar_pendentes(db, dia)
            if resultado["falhas"]:
                _proxima_tentativa = time.monotonic() + ESPERA_NOVA_TENTATIVA_SEG
            elif resultado.get("esperando"):
                _proxima_tentativa = time.monotonic() + min(max(resultado.get("proxima_seg") or 60, 5),
                                                            ESPERA_NOVA_TENTATIVA_SEG)
            else:
                _feito = dia
        except Exception:                                 # noqa: BLE001
            log.error("Relatório diário falhou (erro interno).")
            _proxima_tentativa = time.monotonic() + ESPERA_NOVA_TENTATIVA_SEG
        finally:
            _trava.release()

    threading.Thread(target=rodar, name="relatorio-diario", daemon=True).start()
    return True
