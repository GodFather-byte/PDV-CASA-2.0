"""Vendas de um horário do dia por e-mail, em PDF: quando o horário fecha, a loja com o envio ligado recebe o que foi
vendido naquele intervalo. Nasceu para o turno da noite: das 20h de um dia às 8h do outro, entregue às 8h.

- O horário é por loja (hora de início e de fim; o fim pode ser no dia seguinte). O dono liga no painel, aba Relatórios.
  Sem e-mail próprio, vai para os do relatório diário.
- O corpo do e-mail traz o resumo; o PDF anexo traz tudo: formas de pagamento, hora a hora, operadores, produtos, venda
  por venda com os itens, cancelamentos, descontos e o caixa (sangrias, fechamentos e o turno aberto).
- O caixa manda as vendas de 15 em 15 minutos e, parado, nem isso. Por isso, quando o horário fecha, a nuvem pede ao
  caixa que mande já o que tem (o mesmo pedido do botão "Atualizar agora" do painel, que o caixa lê a cada 25 segundos)
  e o relatório sai assim que todo caixa da loja falou depois do fim do horário (pelo relógio DELE, que é o que
  carimba as vendas): em geral, um a dois minutos depois. Caixa que não responde (desligado, sem internet) segura o
  relatório por 20 minutos, e ele sai com o aviso. Loja que ficou sem internet a noite inteira recebe quando voltar,
  até 12 horas depois; passou disso, não sai sozinho.
- O disparo segue o do relatório diário: qualquer requisição chama `disparar_em_segundo_plano()`, que só olha a memória
  e, quando chega a hora, confere em outra linha de execução se alguma loja tem relatório para sair. A hora marcada é
  o fim do próximo horário (ou um minuto depois, enquanto alguma loja espera o caixa ou o e-mail falhou); fora dela,
  só confere de carona, a cada 5 minutos e com o banco já acordado por outra requisição: é assim que a loja que
  estava sem internet recebe quando volta. Sozinho, este arquivo não acorda o banco fora da hora marcada.
  O agendamento do GitHub que acorda a nuvem às 08:05 serve para este também.
- Cada horário sai uma vez: a linha é reservada no banco antes do envio (vale com mais de um processo) e volta a ficar
  pendente se o e-mail falhar, até 4 tentativas com 5 minutos entre elas.
- As horas são as de Brasília, as mesmas do relógio dos caixas das lojas de hoje. Loja em outro fuso recebe o relatório
  pelo horário de Brasília.
"""
from __future__ import annotations

import html as html_lib
import json
import logging
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import Boolean, Column, Integer, String, func, update
from sqlalchemy.orm import Session

from backend import pdf_relatorio
from backend.database import Base, soltar

log = logging.getLogger("pdv.relatorio_horario")

FORMATO = "%Y-%m-%d %H:%M:%S"
ESPERA_DADOS_SEG = 20 * 60        # quanto o relatório espera o caixa mandar as últimas vendas do horário
VALIDADE_H = 12                   # horário que fechou há mais que isto não sai sozinho
OLHAR_CADA_SEG = 60               # com loja esperando o caixa (ou e-mail que falhou), confere de minuto em minuto
OLHAR_PARADO_SEG = 300            # sem ninguém esperando: no fim do próximo horário; antes disso, de carona a cada 5 min
OLHAR_SEM_LOJA_SEG = 600          # sem loja ligada, só de carona, para perceber quando uma ligar
BANCO_ACORDADO_SEG = 120          # "de carona": o banco foi usado por outra requisição há menos que isto
PEDIR_DE_NOVO_SEG = 180           # o caixa não respondeu ao pedido de envio: pede outra vez depois disto
ANTECEDENCIA_TROCA_MIN = 120      # turno aberto até duas horas antes da troca de caixa já é o do período seguinte
MAX_PEDIDOS = 3                   # pedidos de envio por loja a cada horário
TENTAR_DE_NOVO_SEG = 300
MAX_TENTATIVAS = 4
DESVIO_RELOGIO_MIN = 5            # relógio do caixa fora do da nuvem por mais que isto vira ponto de atenção
VENDAS_NO_PDF = 600
PRODUTOS_NO_PDF = 150
W = pdf_relatorio.COLUNAS


class RelatorioHorario(Base):
    __tablename__ = "relatorios_horario"
    chave_loja = Column(String, primary_key=True)
    ativo = Column(Boolean, nullable=False, default=False)
    emails = Column(String(300), nullable=False, default="")       # vazio: os e-mails do relatório diário
    hora_inicio = Column(Integer, nullable=False, default=20)
    hora_fim = Column(Integer, nullable=False, default=8)
    # O dia em dois períodos: além do horário acima, manda o que sobra do dia (das 8h às 20h), quando ele fecha. É a
    # loja que troca de caixa nas duas horas. Coluna que entrou depois da tabela: `backend.main._acrescentar_colunas`.
    dois_periodos = Column(Boolean, nullable=True, default=False)
    ultimo_fim = Column(String(13), nullable=True)                 # "AAAA-MM-DD HH" do fim do último horário enviado
    ultimo_status = Column(String(200), nullable=False, default="")
    atualizado_em = Column(String(19), nullable=False, default="")


# ---------------------------------------------------------------- pequenos
def _agora() -> datetime:
    """Hora de Brasília, sem fuso: a mesma das vendas e do relógio da nuvem."""
    from backend.relatorio_diario import agora_brasilia
    return agora_brasilia().replace(tzinfo=None)


def _tique() -> float:
    """Relógio que só anda para a frente, para os intervalos entre tentativas e entre passadas."""
    return time.monotonic()


def _banco_acordado() -> bool:
    from backend.database import banco_acordado
    return banco_acordado(BANCO_ACORDADO_SEG)


def _int(valor, padrao: int = 0) -> int:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return padrao


def _num(valor) -> float:
    try:
        return float(valor or 0)
    except (TypeError, ValueError):
        return 0.0


def _dinheiro(cent) -> str:
    from backend.relatorio_diario import _dinheiro as formatar
    return formatar(_int(cent))


def _qtd(valor) -> str:
    from backend.relatorio_diario import _qtd as formatar
    return formatar(_num(valor))


def _hora(valor, padrao: int) -> int:
    hora = _int(valor, padrao)
    if not 0 <= hora <= 23:
        raise ValueError("A hora vai de 0 a 23.")
    return hora


def _quando(texto) -> datetime | None:
    try:
        return datetime.strptime(str(texto or "")[:19], FORMATO)
    except ValueError:
        return None


def _dia_por_extenso(momento: datetime) -> str:
    from backend.relatorio_diario import DIAS_SEMANA
    return f"{DIAS_SEMANA[momento.weekday()]}, {momento.strftime('%d/%m/%Y')}"


def horario(agora: datetime, hora_inicio: int, hora_fim: int, dois_periodos: bool = False) -> tuple[datetime, datetime]:
    """(início, fim) do horário mais recente que já fechou. Início e fim iguais dão as 24 horas até o fim. Com o dia em
    dois períodos, vale o que fechou por último: o horário da loja ou o que sobra do dia (do fim ao início)."""
    agora = agora.replace(tzinfo=None, second=0, microsecond=0)
    fim = agora.replace(hour=hora_fim, minute=0)
    if fim > agora:
        fim -= timedelta(days=1)
    inicio = fim.replace(hour=hora_inicio)
    if inicio >= fim:
        inicio -= timedelta(days=1)
    if dois_periodos and hora_inicio != hora_fim:
        outro = horario(agora, hora_fim, hora_inicio)
        if outro[1] > fim:
            return outro
    return inicio, fim


def proximo_fim(agora: datetime, hora_inicio: int, hora_fim: int, dois_periodos: bool = False) -> datetime:
    """Quando fecha o próximo horário da loja: é a hora marcada da próxima passada."""
    agora = agora.replace(tzinfo=None)
    fins = []
    for hora in {hora_fim, hora_inicio} if dois_periodos else {hora_fim}:
        fim = agora.replace(hour=hora, minute=0, second=0, microsecond=0)
        fins.append(fim if fim > agora else fim + timedelta(days=1))
    return min(fins)


def _chave(fim: datetime) -> str:
    return fim.strftime("%Y-%m-%d %H")


def _dias(inicio: datetime, fim: datetime) -> str:
    """"06/12 a 07/12" para o horário que vira o dia; "07/12" para o que cabe num dia só."""
    um = inicio.strftime("%d/%m")
    return um if inicio.date() == fim.date() else f"{um} a {fim.strftime('%d/%m')}"


def nome_do_horario(hora_inicio: int, hora_fim: int, dois_periodos: bool = False) -> str:
    um = f"das {hora_inicio}h às {hora_fim}h"
    return f"{um} e das {hora_fim}h às {hora_inicio}h" if dois_periodos and hora_inicio != hora_fim else um


# ---------------------------------------------------------------- configuração da loja
def _emails_do_diario(db: Session, chave_loja: str) -> list[str]:
    from backend.relatorio_diario import RelatorioDiario
    diario = db.get(RelatorioDiario, chave_loja)
    return diario.emails.split(",") if diario is not None and diario.emails else []


def destinatarios(db: Session, linha: RelatorioHorario | None) -> list[str]:
    """Para onde vai o relatório da loja: os e-mails dele ou, sem eles, os do relatório diário."""
    if linha is None:
        return []
    return linha.emails.split(",") if linha.emails else _emails_do_diario(db, linha.chave_loja)


def emails_da_loja(db: Session, chave_loja: str) -> list[str]:
    """O mesmo, pela chave: vale também para a loja que ainda não salvou nada (vai para os do relatório diário)."""
    linha = db.get(RelatorioHorario, chave_loja)
    return destinatarios(db, linha) if linha is not None else _emails_do_diario(db, chave_loja)


def config(db: Session, chave_loja: str) -> dict:
    from backend.cobranca_mercadopago import brevo_configurado, smtp_configurado
    linha = db.get(RelatorioHorario, chave_loja)
    inicio, fim, dois = (linha.hora_inicio, linha.hora_fim, bool(linha.dois_periodos)) if linha else (20, 8, False)
    return {"ativo": bool(linha.ativo) if linha else False,
            "emails": linha.emails.split(",") if linha and linha.emails else [],
            "emails_do_relatorio": _emails_do_diario(db, chave_loja),
            "hora_inicio": inicio, "hora_fim": fim, "dois_periodos": dois, "horario": nome_do_horario(inicio, fim, dois),
            "ultimo_status": linha.ultimo_status if linha else "",
            "email_configurado": brevo_configurado() or smtp_configurado()}


def salvar(db: Session, chave_loja: str, ativo: bool, emails_texto: str = "", hora_inicio=20, hora_fim=8,
           dois_periodos: bool | None = None) -> dict:
    """`dois_periodos` None deixa como está: é o que manda a tela antiga do painel, que não conhece a opção."""
    from backend.relatorio_diario import limpar_emails
    emails = limpar_emails(emails_texto)
    hora_inicio, hora_fim = _hora(hora_inicio, 20), _hora(hora_fim, 8)
    if ativo and not emails and not _emails_do_diario(db, chave_loja):
        raise ValueError("Informe pelo menos um e-mail para receber o relatório.")
    linha = db.get(RelatorioHorario, chave_loja)
    dois_periodos = bool(linha.dois_periodos if dois_periodos is None and linha is not None else dois_periodos)
    recomeca = (linha is None or (bool(ativo) and not linha.ativo)
                or (linha.hora_inicio, linha.hora_fim, bool(linha.dois_periodos)) != (hora_inicio, hora_fim, dois_periodos))
    if linha is None:
        linha = RelatorioHorario(chave_loja=chave_loja)
        db.add(linha)
    linha.ativo, linha.emails = bool(ativo), ",".join(emails)
    linha.hora_inicio, linha.hora_fim, linha.dois_periodos = hora_inicio, hora_fim, dois_periodos
    if recomeca:
        # Ligado (ou com o horário trocado) agora: o horário que já fechou não sai sozinho (há o "Enviar agora"); o
        # próximo, sim.
        linha.ultimo_fim = _chave(horario(_agora(), hora_inicio, hora_fim, dois_periodos)[1])
    linha.atualizado_em = _agora().strftime(FORMATO)
    db.commit()
    acordar()
    return config(db, chave_loja)


# ---------------------------------------------------------------- o que a nuvem sabe do horário
def _vendas(db: Session, chave_loja: str, inicio: str, fim: str) -> list[dict]:
    """As vendas fechadas e canceladas com a hora dentro do horário, da mais antiga para a mais nova."""
    from backend.painel import PainelVenda
    saida = []
    consulta = db.query(PainelVenda.dados, PainelVenda.status, PainelVenda.fechada_em).filter(
        PainelVenda.chave_loja == chave_loja, PainelVenda.fechada_em >= inicio, PainelVenda.fechada_em < fim,
        PainelVenda.status.in_(("fechada", "cancelada"))).order_by(PainelVenda.fechada_em, PainelVenda.id)
    for dados, status, fechada_em in consulta:
        try:
            v = json.loads(dados)
        except ValueError:
            continue
        if not isinstance(v, dict):
            continue
        v["status"], v["fechada_em"] = status, fechada_em
        v["itens"] = [i for i in v.get("itens") or [] if isinstance(i, dict)]
        v["pagamentos"] = [p for p in v.get("pagamentos") or [] if isinstance(p, dict)]
        saida.append(v)
    return saida


def situacao_dos_caixas(db: Session, chave_loja: str, inicio: datetime, fim: datetime) -> dict:
    """O que os retratos dizem sobre o horário: se os dados estão completos, o último contato, relógio fora de hora,
    vendas que o caixa avisou e ainda não chegaram, sangrias do intervalo e os turnos abertos."""
    from backend import painel
    inicio_s, fim_s = inicio.strftime(FORMATO), fim.strftime(FORMATO)
    vivo_desde = (fim - timedelta(hours=24)).strftime(FORMATO)
    pares = painel._ler_caixas(db, chave_loja, texto_desde=vivo_desde)     # do caixa parado só interessa a hora
    vivos = [(linha, dados) for linha, dados in pares if (linha.recebido_em or "") >= vivo_desde]
    desvios, sangrias, abertos = [], [], []
    faltam = 0
    for linha, dados in vivos:
        avisadas = _int(dados.get("vendas_pendentes_envio"))
        if avisadas > 0:
            # O retrato conta a fila de ANTES do envio que o trouxe: as vendas que chegaram junto com ele, ou depois,
            # já não faltam. (Com mais de um caixa a conta é da loja: pode dar menos do que falta, nunca mais.)
            chegaram = db.query(func.count(painel.PainelVenda.id)).filter(
                painel.PainelVenda.chave_loja == chave_loja,
                painel.PainelVenda.recebida_em >= (linha.recebido_em or "")).scalar()
            faltam += max(avisadas - _int(chegaram), 0)
        momento, recebido = _quando(linha.momento), _quando(linha.recebido_em)
        if momento and recebido:
            minutos = round((momento - recebido).total_seconds() / 60)
            if abs(minutos) >= DESVIO_RELOGIO_MIN:
                desvios.append((painel._rotulo_do_caixa(linha, dados), minutos))
        for s in painel._sangrias_publicas(dados) or []:
            if inicio_s <= s["criado_em"] < fim_s:
                sangrias.append(s)
        turno = dados.get("caixa")
        if isinstance(turno, dict) and turno.get("aberto_em"):
            abertos.append({"rotulo": painel._rotulo_do_caixa(linha, dados), "momento": linha.momento or "", **turno})
    return {
        # Completo: todo caixa vivo já passou do fim do horário pelo relógio dele (o que carimba as vendas) e mandou.
        "completo": bool(vivos) and all((linha.momento or "") >= fim_s for linha, _ in vivos),
        "vivo": bool(vivos),
        "falou_no_horario": any((linha.recebido_em or "") >= inicio_s for linha, _ in pares),
        "ultimo_contato": max((linha.recebido_em or "" for linha, _ in pares), default=""),
        "pendentes": faltam,
        "desvios": desvios, "sangrias": sorted(sangrias, key=lambda s: s["criado_em"]), "abertos": abertos,
    }


def _formas(fechadas: list[dict]) -> list[dict]:
    """Recebido por forma, já sem o troco."""
    formas: dict[str, dict] = {}
    for v in fechadas:
        for p in v["pagamentos"]:
            f = formas.setdefault(str(p.get("tipo") or "Sem forma")[:40], {"valor": 0, "vezes": 0})
            f["valor"] += _int(p.get("valor_cent")) - _int(p.get("troco_cent"))
            f["vezes"] += 1
    return [{"tipo": tipo, **f} for tipo, f in sorted(formas.items(), key=lambda kv: (-kv[1]["valor"], kv[0]))]


def _pagamento(v: dict) -> str:
    """Como a venda foi paga, em uma linha curta."""
    partes = [(str(p.get("tipo") or "Sem forma")[:24], _int(p.get("valor_cent")) - _int(p.get("troco_cent")))
              for p in v["pagamentos"]]
    if not partes:
        return "sem pagamento"
    if len(partes) == 1:
        return partes[0][0]
    return " + ".join(f"{tipo} {_dinheiro(valor).replace('R$ ', '')}" for tipo, valor in partes)


# ---------------------------------------------------------------- o relatório
def montar(db: Session, chave_loja: str, inicio: datetime, fim: datetime, agora: datetime | None = None) -> dict:
    """O relatório do horário: assunto, corpo curto do e-mail (texto e HTML), o texto completo e o PDF."""
    from backend import fechamentos as arquivo
    from backend.main import Loja
    agora = agora or _agora()
    loja = db.query(Loja).filter(Loja.chave_loja == chave_loja).first()
    nome = (loja.nome if loja is not None else "") or chave_loja
    inicio_s, fim_s = inicio.strftime(FORMATO), fim.strftime(FORMATO)
    vendas = _vendas(db, chave_loja, inicio_s, fim_s)
    fechadas = [v for v in vendas if v["status"] == "fechada"]
    canceladas = [v for v in vendas if v["status"] == "cancelada"]
    caixas = situacao_dos_caixas(db, chave_loja, inicio, fim)
    faturamento = sum(_int(v.get("total_cent")) for v in fechadas)
    descontos = sum(_int(v.get("desconto_cent")) for v in fechadas)
    com_desconto = [v for v in fechadas if _int(v.get("desconto_cent")) > 0]
    unidades = sum(_num(i.get("quantidade")) for v in fechadas for i in v["itens"] if not _int(i.get("cancelado")))
    itens_cancelados = [(v, i) for v in fechadas for i in v["itens"] if _int(i.get("cancelado"))]
    formas = _formas(fechadas)
    recebido = sum(f["valor"] for f in formas)
    varios_dias = inicio.date() != fim.date()
    from backend.setores import por_setor
    setores = por_setor(fechadas)

    def hora_da(v: dict, com_dia: bool = varios_dias) -> str:
        momento = str(v.get("fechada_em") or "")
        return (f"{momento[8:10]}/{momento[5:7]} " if com_dia else "") + momento[11:16]

    periodo = (f"Vendas das {inicio.strftime('%H:%M')} de {_dia_por_extenso(inicio)}, às {fim.strftime('%H:%M')} de "
               f"{_dia_por_extenso(fim)}" if varios_dias else
               f"Vendas das {inicio.strftime('%H:%M')} às {fim.strftime('%H:%M')} de {_dia_por_extenso(inicio)}")
    contato = _quando(caixas["ultimo_contato"])
    gerado = (f"Relatório gerado em {agora.strftime('%d/%m/%Y %H:%M')}."
              + (f" Último contato do caixa com a nuvem: {contato.strftime('%d/%m %H:%M')}." if contato else ""))

    # ---- pontos de atenção
    atencao: list[str] = []
    if not caixas["completo"]:
        if contato is None or caixas["ultimo_contato"] < inicio_s:
            atencao.append("O caixa não falou com a nuvem durante este horário: se a loja vendeu, as vendas ainda não "
                           "chegaram e não estão neste relatório.")
        elif not caixas["desvios"]:
            atencao.append(f"O caixa falou com a nuvem pela última vez às {contato.strftime('%H:%M de %d/%m')}. Se a loja "
                           "vendeu depois disso, essas vendas ainda não chegaram e não estão neste relatório.")
    if caixas["pendentes"]:
        atencao.append(f"O caixa avisou que ainda tem {caixas['pendentes']} venda(s) para mandar à nuvem.")
    for rotulo, minutos in caixas["desvios"]:
        atencao.append(f"O relógio do computador ({rotulo}) está {abs(minutos)} min "
                       f"{'adiantado' if minutos > 0 else 'atrasado'} em relação à hora certa: a hora das vendas sai "
                       "errada e o corte do horário também. Acerte o relógio do Windows.")
    if canceladas:
        atencao.append(f"{len(canceladas)} venda(s) cancelada(s), somando "
                       f"{_dinheiro(sum(_int(v.get('total_cent')) for v in canceladas))}. Veja os motivos na seção 7.")
    if itens_cancelados:
        atencao.append(f"{len(itens_cancelados)} item(ns) cancelado(s) dentro de vendas fechadas, somando "
                       f"{_dinheiro(sum(_int(i.get('total_cent')) for _, i in itens_cancelados))}.")
    if descontos:
        atencao.append(f"Descontos: {_dinheiro(descontos)} em {len(com_desconto)} venda(s).")
    if len(vendas) >= 5 and {str(v.get("operador") or "").strip().upper() for v in vendas} == {"ADM"}:
        atencao.append("Todas as vendas saíram no login ADM. Com um operador para cada pessoa do caixa, este relatório "
                       "passa a mostrar quem vendeu e quem cancelou.")
    da_loja = db.get(RelatorioHorario, chave_loja)
    troca_de_caixa = bool(da_loja is not None and da_loja.dois_periodos)     # a loja troca de caixa nas duas horas
    for turno in caixas["abertos"]:
        aberto, visto = _quando(turno.get("aberto_em")), _quando(turno.get("momento"))
        if troca_de_caixa and aberto and aberto < inicio - timedelta(minutes=ANTECEDENCIA_TROCA_MIN):
            # O turno já estava aberto antes de este período começar: ninguém fechou o caixa na troca.
            atencao.append(f"O caixa não foi fechado na troca das {inicio.strftime('%H:%M de %d/%m')}: o turno aberto em "
                           f"{aberto.strftime('%d/%m às %H:%M')} continua aberto. Sem fechar a cada troca, não dá para "
                           "conferir a gaveta de quem trabalhou neste período.")
        elif aberto and visto and (visto - aberto).total_seconds() > 30 * 3600:
            atencao.append(f"O turno do caixa está aberto desde {aberto.strftime('%d/%m %H:%M')} "
                           f"({int((visto - aberto).total_seconds() // 86400)} dia(s)): sem fechar o turno a cada troca de "
                           "operador, não dá para conferir a gaveta de quem trabalhou neste horário.")

    # ---- comparação com o mesmo horário, uma semana antes
    antes = [v for v in _vendas(db, chave_loja, (inicio - timedelta(days=7)).strftime(FORMATO),
                                (fim - timedelta(days=7)).strftime(FORMATO)) if v["status"] == "fechada"]
    comparacao = ""
    if antes:
        valor_antes = sum(_int(v.get("total_cent")) for v in antes)
        variacao = f" ({(faturamento - valor_antes) * 100 / valor_antes:+.0f}%)" if valor_antes else ""
        comparacao = (f"Mesmo horário uma semana antes: {_dinheiro(valor_antes)} em {len(antes)} venda(s){variacao}.")

    # ---- o PDF, linha a linha
    L: list[tuple[str, str]] = []

    def add(texto: str = "", estilo: str = "") -> None:
        L.append((estilo, texto))

    def frase(texto: str, estilo: str = "", recuo: str = "   ") -> None:
        """Frase solta: quebra na largura da folha (em vez de ser cortada) e não se parte entre duas folhas."""
        partes = _quebrar(texto, W, recuo)
        if len(partes) > 1:
            add(str(len(partes)), "junto")
        for parte in partes:
            add(parte, estilo)

    def par(rotulo_a: str, valor_a: str, rotulo_b: str = "", valor_b: str = "") -> None:
        add(f"{rotulo_a:<24}{valor_a:>20}" + (f"      {rotulo_b:<24}{valor_b:>20}" if rotulo_b else ""))

    add(nome, "titulo")
    add(periodo, "subtitulo")
    add(gerado, "cinza")
    add()
    add("1. RESUMO", "secao")
    par("Vendas fechadas", str(len(fechadas)), "Faturamento", _dinheiro(faturamento))
    par("Ticket médio", _dinheiro(round(faturamento / len(fechadas))) if fechadas else "-",
        "Unidades vendidas", _qtd(unidades))
    par("Vendas canceladas", f"{len(canceladas)} ({_dinheiro(sum(_int(v.get('total_cent')) for v in canceladas))})"
        if canceladas else "0", "Descontos", _dinheiro(descontos))
    for campo, rotulo in (("servico_cent", "Serviço"), ("taxa_cent", "Taxa de entrega"), ("acrescimo_cent", "Acréscimos")):
        soma = sum(_int(v.get(campo)) for v in fechadas)
        if soma:
            par(rotulo, _dinheiro(soma))
    if comparacao:
        frase(comparacao)
    if not fechadas:
        add("Nenhuma venda fechada neste horário está na nuvem.", "negrito")
    if setores:                    # cozinha (lanches, porções) x setor principal (a adega)
        total_setores = sum(s["valor_cent"] for s in setores)
        add()
        add(f"{'Por setor (valor dos produtos)':<40}{'Itens':>12}{'Valor':>18}{'Parte':>10}", "cabecalho")
        for s in setores:
            parte = f"{s['valor_cent'] * 100 / total_setores:.0f}%" if total_setores else "-"
            add(f"{s['nome']:<40}{_qtd(s['quantidade']):>12}{_dinheiro(s['valor_cent']):>18}{parte:>10}")
        add("Antes de desconto, serviço e taxa de entrega. Cozinha é o que sai na impressora da cozinha.", "cinza")
    add()

    add("2. FORMAS DE PAGAMENTO", "secao")
    if formas:
        add(f"{'Forma':<40}{'Pagamentos':>12}{'Valor':>18}{'Parte':>10}", "cabecalho")
        for f in formas:
            parte = f"{f['valor'] * 100 / recebido:.0f}%" if recebido else "-"
            add(f"{f['tipo']:<40}{f['vezes']:>12}{_dinheiro(f['valor']):>18}{parte:>10}")
        add(f"{'Total recebido':<40}{sum(f['vezes'] for f in formas):>12}{_dinheiro(recebido):>18}{'100%':>10}", "negrito")
        add("Valores já sem o troco. O dinheiro é o que entrou na gaveta neste horário.", "cinza")
    else:
        add("Nenhum pagamento.")
    add()

    add("3. HORA A HORA", "secao")
    por_hora: dict[str, list] = {}
    for v in fechadas:
        bloco = por_hora.setdefault(str(v.get("fechada_em") or "")[:13], [0, 0])
        bloco[0] += 1
        bloco[1] += _int(v.get("total_cent"))
    maior = max((valor for _, valor in por_hora.values()), default=0)
    add(f"{'Hora':<12}{'Vendas':>8}{'Valor':>18}", "cabecalho")
    cursor = inicio
    while cursor < fim:                                    # toda hora do horário aparece, mesmo sem venda
        quantas, valor = por_hora.get(cursor.strftime("%Y-%m-%d %H"), (0, 0))
        barra = "#" * max(round(valor * 34 / maior), 1) if valor and maior else ""
        rotulo = (cursor.strftime("%d/%m ") if varios_dias else "") + cursor.strftime("%Hh")
        add(f"{rotulo:<12}{quantas:>8}{_dinheiro(valor):>18}   {barra}", "" if quantas else "cinza")
        cursor += timedelta(hours=1)
    if por_hora:
        pico = max(por_hora, key=lambda h: por_hora[h][1])
        add(f"Hora mais forte: {pico[11:13]}h, com {_dinheiro(por_hora[pico][1])} em {por_hora[pico][0]} venda(s).", "cinza")
    add()

    add("4. OPERADORES", "secao")
    operadores: dict[str, list] = {}
    for v in vendas:
        quem = operadores.setdefault(str(v.get("operador") or "Sem operador")[:28], [0, 0, 0, 0])
        if v["status"] == "fechada":
            quem[0] += 1
            quem[1] += _int(v.get("total_cent"))
            quem[2] += _int(v.get("desconto_cent"))
        else:
            quem[3] += 1
    if operadores:
        add(f"{'Operador':<30}{'Vendas':>8}{'Valor':>18}{'Descontos':>16}{'Canceladas':>12}", "cabecalho")
        for quem, (quantas, valor, desconto, cancelou) in sorted(operadores.items(), key=lambda kv: (-kv[1][1], kv[0])):
            add(f"{quem:<30}{quantas:>8}{_dinheiro(valor):>18}{_dinheiro(desconto):>16}{cancelou:>12}")
    else:
        add("Ninguém vendeu.")
    add()

    produtos: dict[str, list] = {}
    for v in fechadas:
        for i in v["itens"]:
            if _int(i.get("cancelado")):
                continue
            p = produtos.setdefault(str(i.get("nome") or "Sem nome")[:54], [0.0, 0])
            p[0] += _num(i.get("quantidade"))
            p[1] += _int(i.get("total_cent"))
    ordenados = sorted(produtos.items(), key=lambda kv: (-kv[1][1], kv[0]))
    add(f"5. PRODUTOS VENDIDOS ({len(ordenados)})", "secao")
    if ordenados:
        add(f"{'#':>3}  {'Produto':<56}{'Quantidade':>12}{'Valor':>18}", "cabecalho")
        for n, (produto, (quantidade, valor)) in enumerate(ordenados[:PRODUTOS_NO_PDF], start=1):
            add(f"{n:>3}  {produto:<56}{_qtd(quantidade):>12}{_dinheiro(valor):>18}")
        if len(ordenados) > PRODUTOS_NO_PDF:
            resto = ordenados[PRODUTOS_NO_PDF:]
            add(f"     e mais {len(resto)} produtos, somando {_dinheiro(sum(valor for _, (_, valor) in resto))}.", "cinza")
    else:
        add("Nenhum produto vendido.")
    add()

    add(f"6. VENDA POR VENDA ({len(vendas)})", "secao")
    if vendas:
        add(f"{'Hora':<13}{'Cupom':>7}  {'Operador':<17}{'Pagamento':<38}{'Total':>18}", "cabecalho")
        for v in vendas[:VENDAS_NO_PDF]:
            cancelada = v["status"] == "cancelada"
            itens = v["itens"][:40]
            pagamento = "CANCELADA" if cancelada else _pagamento(v)
            extras = []
            if len(pagamento) > 37:                        # pago em várias formas: o detalhe vai na linha de baixo
                extras += _quebrar(f"{'':<13}pago com {pagamento}", W, " " * 15)
                pagamento = f"{len(v['pagamentos'])} formas"
            lugar = str(v.get("posicao_rotulo") or "").strip()
            if lugar and str(v.get("modalidade") or "balcao") != "balcao":
                extras.append(f"{'':<13}{lugar}"[:W])
            if _int(v.get("desconto_cent")) and not cancelada:
                extras.append(f"{'':<13}{'desconto':<64}{'-' + _dinheiro(v.get('desconto_cent')):>18}")
            if cancelada:
                extras += _quebrar(f"{'':<13}cancelada" + (f" por {v['cancelada_por']}" if v.get("cancelada_por") else "")
                                   + f": {_uma_linha(v.get('motivo_cancelamento')) or 'motivo não informado'}", W, " " * 15)
            add(str(1 + len(itens) + len(extras)), "junto")
            add(f"{hora_da(v):<13}{str(v.get('cupom') or '-'):>7}  {str(v.get('operador') or '')[:16]:<17}"
                f"{pagamento:<38}{_dinheiro(v.get('total_cent')):>18}", "negrito" if cancelada else "")
            for i in itens:
                descricao = f"{_qtd(i.get('quantidade'))} x {str(i.get('nome') or 'Sem nome')}"
                if _int(i.get("cancelado")):
                    descricao += " (item cancelado)"
                add(f"{'':<13}{descricao[:62]:<64}{_dinheiro(i.get('total_cent')):>18}", "cinza")
            for extra in extras:
                add(extra, "cinza")
        if len(vendas) > VENDAS_NO_PDF:
            add(f"E mais {len(vendas) - VENDAS_NO_PDF} venda(s) que não couberam neste PDF.", "negrito")
    else:
        add("Nenhuma venda.")
    add()

    add("7. CANCELAMENTOS E DESCONTOS", "secao")
    for v in canceladas[:60]:
        frase(f"Cancelada: cupom {v.get('cupom') or '-'}, {hora_da(v)}, {_dinheiro(v.get('total_cent'))}"
              + (f", por {v['cancelada_por']}" if v.get("cancelada_por") else "")
              + f". Motivo: {_uma_linha(v.get('motivo_cancelamento')) or 'não informado'}")
    for v, i in itens_cancelados[:60]:
        frase(f"Item cancelado: {_qtd(i.get('quantidade'))} x {_uma_linha(i.get('nome'))[:40]}, "
              f"{_dinheiro(i.get('total_cent'))} (cupom {v.get('cupom') or '-'}, {hora_da(v)})")
    for v in com_desconto[:60]:
        frase(f"Desconto: cupom {v.get('cupom') or '-'}, {hora_da(v)}, {_dinheiro(v.get('desconto_cent'))}"
              + (f", por {v['operador']}" if v.get("operador") else "")
              + f". A venda ficou em {_dinheiro(v.get('total_cent'))}.")
    if not canceladas and not itens_cancelados and not com_desconto:
        add("Nenhum cancelamento e nenhum desconto.")
    add()

    add("8. CAIXA", "secao")
    if caixas["sangrias"]:
        add(f"Sangrias e saídas no horário: {_dinheiro(sum(s['valor_cent'] for s in caixas['sangrias']))} em "
            f"{len(caixas['sangrias'])} retirada(s).")
        for s in caixas["sangrias"][:40]:
            frase(f"   {s['criado_em'][8:10]}/{s['criado_em'][5:7]} {s['criado_em'][11:16]}  {_dinheiro(s['valor_cent']):>14}  "
                  f"{_uma_linha(s['descricao']) or 'sem descrição'}" + (f" ({s['operador']})" if s["operador"] else ""),
                  recuo=" " * 32)
    else:
        add("Nenhuma sangria ou saída de dinheiro no horário.")
    fechados = db.query(arquivo.PainelFechamento).filter(
        arquivo.PainelFechamento.chave_loja == chave_loja, arquivo.PainelFechamento.fechado_em >= inicio_s,
        arquivo.PainelFechamento.fechado_em < fim_s).order_by(arquivo.PainelFechamento.fechado_em).all()
    for f in fechados:
        try:
            dados = json.loads(f.dados)
        except ValueError:
            dados = {}
        dados = dados if isinstance(dados, dict) else {}
        justificativa = _uma_linha(dados.get("justificativa"))
        frase(f"Turno {f.turno_numero}" + (f" ({f.operador})" if f.operador else "")
              + (f", aberto em {f.aberto_em[8:10]}/{f.aberto_em[5:7]} {f.aberto_em[11:16]} e" if f.aberto_em else "")
              + f" fechado em {f.fechado_em[8:10]}/{f.fechado_em[5:7]} {f.fechado_em[11:16]}: esperado "
              f"{_dinheiro(dados.get('esperado_cent'))}, declarado {_dinheiro(dados.get('valor_final_cent'))}, "
              f"{arquivo._resultado(f.resultado_cent)}." + (f" Justificativa: {justificativa}" if justificativa else ""))
    if not fechados:
        add("Nenhum turno foi fechado neste horário.")
    for turno in caixas["abertos"]:
        aberto, visto = _quando(turno.get("aberto_em")), _quando(turno.get("momento"))
        frase(f"Turno aberto ({turno['rotulo']}): nº {_int(turno.get('turno_numero'))}"
              + (f", operador {turno['operador']}" if turno.get("operador") else "")
              + (f", desde {aberto.strftime('%d/%m %H:%M')}" if aberto else "") + ".")
        if visto:
            frase(f"   Pelo sistema, a gaveta tinha {_dinheiro(turno.get('esperado_gaveta_cent'))} às "
                  f"{visto.strftime('%H:%M de %d/%m')} (fundo, mais dinheiro recebido e suprimentos, menos sangrias).")
    add()

    if atencao:
        add("PONTOS DE ATENÇÃO", "secao")
        for ponto in atencao:
            frase("- " + ponto, recuo="  ")
        add()
    frase("Relatório automático do WillPDV · WB Sistemas. Para mudar o horário ou parar de receber: painel do dono, aba "
          "Relatórios.", "cinza", recuo="")

    # ---- o e-mail
    marca = f"{inicio.strftime('%d/%m %Hh')} a {fim.strftime('%d/%m %Hh')}"
    assunto = (f"{nome}: vendas {nome_do_horario(inicio.hour, fim.hour)} ({_dias(inicio, fim)}) — "
               f"{_dinheiro(faturamento)} em {len(fechadas)} venda(s)")[:150]
    corpo = [nome, periodo, ""]
    if fechadas:
        corpo.append(f"Vendeu {_dinheiro(faturamento)} em {len(fechadas)} venda(s). Ticket médio "
                     f"{_dinheiro(round(faturamento / len(fechadas)))}.")
    else:
        corpo.append("Nenhuma venda fechada neste horário está na nuvem.")
    if comparacao:
        corpo.append(comparacao)
    if setores:
        corpo += ["", "POR SETOR (valor dos produtos)"]
        corpo += [f"- {s['nome']}: {_dinheiro(s['valor_cent'])} em {_qtd(s['quantidade'])} item(ns)" for s in setores]
    if formas:
        corpo += ["", "COMO FOI PAGO"]
        corpo += [f"- {f['tipo']}: {_dinheiro(f['valor'])} em {f['vezes']} pagamento(s)"
                  + (f" ({f['valor'] * 100 / recebido:.0f}%)" if recebido else "") for f in formas]
    if por_hora:
        corpo += ["", "HORA A HORA"]
        corpo += [(f"{h[8:10]}/{h[5:7]} " if varios_dias else "") + f"{h[11:13]}h: {por_hora[h][0]} venda(s), "
                  f"{_dinheiro(por_hora[h][1])}" for h in sorted(por_hora)]
    if atencao:
        corpo += ["", "PONTOS DE ATENÇÃO"] + [f"- {ponto}" for ponto in atencao]
    corpo += ["", "O relatório completo está no PDF anexo: operadores, produtos, venda por venda com os itens, "
                  "cancelamentos, descontos e o caixa.",
              "", "Relatório automático do WillPDV · WB Sistemas. Para mudar o horário ou parar de receber: painel do "
                  "dono, aba Relatórios."]
    texto = "\n".join(corpo)
    completo = "\n".join(("-" * W if estilo == "regua" else conteudo) for estilo, conteudo in L if estilo != "junto")
    escapar = html_lib.escape
    corpo_html = ('<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#111;line-height:1.45">'
                  f"<p><b>{escapar(nome)}</b><br>{escapar(periodo)}</p>"
                  '<pre style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.45;'
                  f'white-space:pre-wrap">{escapar(chr(10).join(corpo[3:]))}</pre></div>')
    return {
        "assunto": assunto, "texto": texto, "texto_completo": completo, "html": corpo_html,
        "pdf": pdf_relatorio.gerar(L, f"{nome[:44]} · vendas de {marca}", f"Vendas {marca} - {nome}"),
        "nome_pdf": f"vendas-{inicio.strftime('%Y-%m-%d-%Hh')}-a-{fim.strftime('%Y-%m-%d-%Hh')}.pdf",
        "vendas": len(fechadas), "faturamento_cent": faturamento,
    }


def _quebrar(texto: str, largura: int, recuo: str = "  ") -> list[str]:
    """O texto em linhas de até `largura` letras, partindo nos espaços; da segunda linha em diante, com o `recuo`."""
    import textwrap
    return textwrap.wrap(texto, largura, subsequent_indent=recuo, break_long_words=True) or [""]


def _uma_linha(valor) -> str:
    """Texto digitado no caixa (motivo, descrição) sem quebra de linha nem espaço repetido."""
    return " ".join(str(valor or "").split())


# ---------------------------------------------------------------- envio
def _enviar(destino: str, email: dict) -> None:
    """Manda o resumo com o PDF anexo. Se o serviço de e-mail recusar o anexo, vai o relatório inteiro em texto."""
    from backend.cobranca_mercadopago import ErroCobranca, enviar_email
    try:
        enviar_email(destino, email["assunto"], email["texto"], email["html"], [(email["nome_pdf"], email["pdf"])])
    except ErroCobranca as erro:
        log.warning("Relatório de horário: a versão com PDF foi recusada (%s); indo o texto completo.", type(erro).__name__)
        enviar_email(destino, email["assunto"], email["texto_completo"])


def enviar_para(db: Session, chave_loja: str, inicio: datetime, fim: datetime, emails: list[str], enviar=None) -> str:
    """Monta e manda o relatório do horário para os e-mails. Um endereço recusado não impede os outros; se todos
    falharem, sobe o erro."""
    email = montar(db, chave_loja, inicio, fim)
    recusados = []
    soltar(db)
    for destino in emails:
        try:
            (enviar or _enviar)(destino, email)
        except Exception as erro:                          # noqa: BLE001 - um endereço ruim não segura os outros
            recusados.append(erro)
    if emails and len(recusados) == len(emails):
        raise recusados[0]
    return (f"Enviado em {_agora().strftime('%d/%m %H:%M')} para {len(emails) - len(recusados)} e-mail(s): "
            f"{fim.strftime('%d/%m')}, {_dinheiro(email['faturamento_cent'])} em {email['vendas']} venda(s)."
            + (f" {len(recusados)} endereço(s) não aceitou(aram)." if recusados else ""))


_falhas: dict[str, tuple[str, int, float]] = {}          # loja -> (horário, tentativas, quando pode tentar de novo)


def enviar_pendentes(db: Session, agora: datetime | None = None, enviar=None) -> dict:
    """Manda o relatório de cada loja ligada cujo horário fechou e ainda não saiu. Devolve também quantas lojas estão
    esperando (`esperando`: o caixa mandar as últimas vendas, ou o intervalo para tentar de novo um e-mail que falhou;
    quem chama olha de novo em um minuto) e em quantos segundos fecha o próximo horário (`proximo_seg`)."""
    agora = (agora or _agora()).replace(tzinfo=None)
    enviados = falhas = esperando = 0
    ligadas = db.query(RelatorioHorario).filter(RelatorioHorario.ativo.is_(True)).all()
    proximos = []                                          # quanto falta para o próximo horário de cada loja fechar
    for linha in ligadas:
        dois = bool(linha.dois_periodos)
        inicio, fim = horario(agora, linha.hora_inicio, linha.hora_fim, dois)
        chave, loja, anterior = _chave(fim), linha.chave_loja, linha.ultimo_fim
        proximos.append((proximo_fim(agora, linha.hora_inicio, linha.hora_fim, dois) - agora).total_seconds())
        if anterior == chave:
            continue
        emails = destinatarios(db, linha)
        if not emails:
            continue
        passou = (agora - fim).total_seconds()
        caixas = situacao_dos_caixas(db, loja, inicio, fim)
        if passou > VALIDADE_H * 3600:
            motivo = ("a loja não mandou dados a tempo." if not caixas["falou_no_horario"]
                      else "passaram mais de 12 horas do fim do horário.")
            db.execute(update(RelatorioHorario).where(RelatorioHorario.chave_loja == loja)
                       .values(ultimo_fim=chave, ultimo_status=f"Horário de {fim.strftime('%d/%m')} não enviado: {motivo}"))
            db.commit()
            continue
        if not caixas["completo"] or caixas["pendentes"]:
            # Faltam as últimas vendas (ou o caixa está parado e não disse nada depois do fim do horário): pede que ele
            # mande já e espera até 20 minutos. Loja sem contato desde antes do horário (sem internet, ou fechada há
            # dias) não tem o que esperar agora: sai quando ela voltar, até a validade.
            if passou < ESPERA_DADOS_SEG and caixas["vivo"]:
                _pedir_envio(loja, chave)
                esperando += 1
                continue
            if not caixas["falou_no_horario"]:
                continue
        falha = _falhas.get(loja)
        if falha and falha[0] == chave and _tique() < falha[2]:
            esperando += 1                                 # o e-mail falhou há pouco: tenta de novo quando der o intervalo
            continue
        reservado = db.execute(update(RelatorioHorario).where(
            RelatorioHorario.chave_loja == loja,
            RelatorioHorario.ultimo_fim.is_(None) if anterior is None else RelatorioHorario.ultimo_fim == anterior,
        ).values(ultimo_fim=chave)).rowcount
        db.commit()
        if reservado != 1:
            continue                                       # outro processo pegou esta loja
        try:
            status = enviar_para(db, loja, inicio, fim, emails, enviar)
            _falhas.pop(loja, None)
            enviados += 1
            devolver = chave
        except Exception as erro:                          # noqa: BLE001 - uma loja com problema não para as outras
            log.error("Relatório de horário de %s não enviado: %s", loja, type(erro).__name__)
            db.rollback()
            tentativas = (falha[1] if falha and falha[0] == chave else 0) + 1
            _falhas[loja] = (chave, tentativas, _tique() + TENTAR_DE_NOVO_SEG)
            status = f"Falhou em {agora.strftime('%d/%m %H:%M')}: {str(erro)[:120]}"
            devolver = chave if tentativas >= MAX_TENTATIVAS else anterior     # na quarta falha, desiste deste horário
            falhas += 1
        db.execute(update(RelatorioHorario).where(RelatorioHorario.chave_loja == loja)
                   .values(ultimo_fim=devolver, ultimo_status=status[:200]))
        db.commit()
    return {"enviados": enviados, "falhas": falhas, "esperando": esperando, "ligadas": len(ligadas),
            "proximo_seg": int(min(proximos, default=0))}


_pedidos: dict[str, dict] = {}        # loja -> {"quando": tique do último pedido, "feitos": {motivo: quantos pedidos}}


def _pedir_envio(loja: str, motivo: str) -> bool:
    """Pede ao caixa da loja que fale com a nuvem agora, pelo caminho do botão "Atualizar agora" do painel: um aviso na
    memória que o caixa lê a cada 25 segundos, mesmo parado. `motivo` é o que está esperando o caixa (o horário que
    fechou; o relatório diário passa o dia): cada um pede poucas vezes, e a loja não recebe dois pedidos em menos de
    três minutos, venha de onde vier. Caixa desligado não responde, e caixa com o relógio um pouco atrasado precisa de
    uma segunda chamada."""
    feito = _pedidos.setdefault(loja, {"quando": None, "feitos": {}})
    quantos = feito["feitos"].get(motivo, 0)
    if quantos >= MAX_PEDIDOS or (feito["quando"] is not None and _tique() - feito["quando"] < PEDIR_DE_NOVO_SEG):
        return False
    from backend.memoria_nuvem import memoria
    memoria.pedir(loja)
    if motivo not in feito["feitos"] and len(feito["feitos"]) >= 6:
        feito["feitos"].clear()                            # motivos de dias que já passaram
    feito["feitos"][motivo] = quantos + 1
    feito["quando"] = _tique()
    return True


def enviar_agora(db: Session, chave_loja: str, enviar=None) -> str:
    """O botão do painel: manda de novo o horário mais recente que já fechou, para os e-mails da loja."""
    linha = db.get(RelatorioHorario, chave_loja)
    emails = emails_da_loja(db, chave_loja)
    if not emails:
        raise ValueError("Salve pelo menos um e-mail antes de enviar.")
    inicio, fim = horario(_agora(), *((linha.hora_inicio, linha.hora_fim, bool(linha.dois_periodos)) if linha else (20, 8)))
    return enviar_para(db, chave_loja, inicio, fim, emails, enviar)


def pdf_do_ultimo(db: Session, chave_loja: str) -> tuple[str, bytes]:
    """(nome do arquivo, PDF) do horário mais recente que já fechou, para baixar no painel."""
    linha = db.get(RelatorioHorario, chave_loja)
    inicio, fim = horario(_agora(), *((linha.hora_inicio, linha.hora_fim, bool(linha.dois_periodos)) if linha else (20, 8)))
    email = montar(db, chave_loja, inicio, fim)
    return email["nome_pdf"], email["pdf"]


# ---------------------------------------------------------------- disparo
_trava = threading.Lock()
_proxima_olhada = 0.0                       # antes disto não confere de novo
_obrigatoria: float | None = None           # a hora marcada: daqui em diante confere mesmo com o banco dormindo
_despertador_armado = False


def _agendar() -> None:
    """Com loja esperando o caixa mandar as últimas vendas, olha de novo em um minuto mesmo que nenhuma requisição
    chegue. Um despertador por vez neste processo."""
    global _despertador_armado
    if _despertador_armado:
        return
    _despertador_armado = True
    relogio = threading.Timer(OLHAR_CADA_SEG, _despertar)
    relogio.daemon = True
    relogio.start()


def _despertar() -> None:
    global _despertador_armado
    _despertador_armado = False
    _olhar()


def _olhar() -> None:
    """Uma passada pela lista de lojas, em linha de execução própria, e a marcação de quando será a próxima."""
    global _proxima_olhada, _obrigatoria
    if not _trava.acquire(blocking=False):
        return
    espera, marcada = OLHAR_CADA_SEG, (OLHAR_CADA_SEG if _obrigatoria is not None else None)
    try:
        from backend.main import SessionLocal
        with SessionLocal() as db:
            resultado = enviar_pendentes(db)
        if resultado["esperando"]:
            _agendar()
        if resultado["esperando"] or resultado["falhas"]:
            marcada = OLHAR_CADA_SEG                       # loja esperando o caixa, ou e-mail que falhou: em um minuto
        elif resultado["ligadas"]:
            # Ninguém esperando: a hora marcada é o fim do próximo horário. Antes disso, só de carona, para a loja que
            # estava sem internet e voltou (o envio dela acorda o banco).
            marcada = max(resultado["proximo_seg"], 1)
            espera = min(marcada, OLHAR_PARADO_SEG)
        else:
            espera, marcada = OLHAR_SEM_LOJA_SEG, None     # nenhuma loja ligada: só de carona
    except Exception as erro:                              # noqa: BLE001 - não derruba a requisição que deu carona
        log.error("Relatório de horário falhou: %s", type(erro).__name__)
    finally:
        agora = _tique()
        _proxima_olhada = agora + espera
        _obrigatoria = None if marcada is None else agora + marcada
        _trava.release()


def acordar() -> None:
    """Uma loja acabou de ligar ou mudar o relatório: a próxima requisição já confere, sem esperar o intervalo."""
    global _proxima_olhada, _obrigatoria
    _proxima_olhada = _obrigatoria = 0.0


def disparar_em_segundo_plano() -> bool:
    """Chamado em toda requisição: só memória. Na hora marcada (ver `_olhar`), confere fora da requisição se alguma loja
    tem relatório para sair; fora dela, só de carona, com o banco já acordado. Devolve True se disparou."""
    global _proxima_olhada
    agora = _tique()
    if agora < _proxima_olhada or _trava.locked():
        return False
    if (_obrigatoria is None or agora < _obrigatoria) and not _banco_acordado():
        return False
    _proxima_olhada = agora + OLHAR_CADA_SEG
    threading.Thread(target=_olhar, name="relatorio-horario", daemon=True).start()
    return True
