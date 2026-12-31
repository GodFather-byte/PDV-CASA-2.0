"""Fechamentos de caixa guardados na nuvem e avisados por e-mail na hora em que o turno fecha.

- Cada turno fechado chega no retrato do caixa (`fechamentos`, os últimos 31 dias). Aqui ele vira uma linha em
  `painel_fechamentos`, que fica mesmo depois de sair do retrato: é o arquivo digital do fechamento.
- O caixa novo manda também a folha que saiu na impressora (texto), no mesmo envio ou quando a nuvem pede
  (`fechamentos_folhas` na resposta do envio). Caixa antigo não manda: a nuvem monta uma folha com os dados que tem.
- Com o aviso ligado (painel do dono, aba Relatórios), cada fechamento novo sai por e-mail em seguida: a folha, os
  detalhes do turno (vendas, hora a hora, produtos, cancelamentos, descontos, sangrias) e o PDF para imprimir.
  Fechamento que chega velho (mais de 12 h) só é guardado.
- O envio roda depois da resposta ao caixa. A linha é reservada no banco antes (não duplica com outro processo) e volta
  para a fila se o e-mail falhar, até 4 tentativas.
- As vendas ficam 120 dias na nuvem e o fechamento, mais de um ano. Por isso o texto completo (folha e detalhes) é
  guardado na linha: quando o e-mail sai ou, para a loja sem aviso, uns minutos depois de o fechamento chegar.
"""
from __future__ import annotations

import html as html_lib
import json
import logging
import textwrap
import threading
from datetime import datetime, timedelta

from sqlalchemy import Boolean, Column, Integer, String, Text, UniqueConstraint, and_, or_, update
from sqlalchemy.dialects.postgresql import insert as inserir_postgres
from sqlalchemy.dialects.sqlite import insert as inserir_sqlite
from sqlalchemy.orm import Session

from backend.database import Base, soltar

log = logging.getLogger("pdv.fechamentos")

FORMATO = "%Y-%m-%d %H:%M:%S"
JANELA_AVISO_H = 12            # fechamento mais velho que isto quando chega não vira e-mail (caixa que ficou dias sem internet)
ESPERA_FOLHA_SEG = 180         # quanto o e-mail espera a folha de um caixa que sabe mandar, ou o resto das vendas
GUARDAR_TEXTO_APOS_SEG = 900   # sem e-mail, o texto completo é guardado 15 min depois (deu tempo de a folha chegar)
GUARDAR_TEXTO_CADA_SEG = 600
GUARDAR_TEXTO_POR_VEZ = 20
REFAZER_ENVIO_SEG = 600        # reserva parada há mais que isto (processo caiu no meio) volta para a fila
MAX_TENTATIVAS = 4
TENTAR_DE_NOVO_SEG = 300       # intervalo entre as tentativas de um e-mail que falhou
OLHAR_FILA_SEG = 60            # com fechamento na fila, o despertador olha de novo neste intervalo
MAX_PEDIDOS = 3                # vezes que a nuvem pede a mesma folha antes de desistir
PEDIR_POR_VEZ = 5
LIMITE_FOLHA = 20_000
LIMITE_DADOS = 30_000
RETENCAO_DIAS = 400
LARGURA = 48
COLUNAS_PDF = 95
PRODUTOS_NO_EMAIL = 80
NA_FILA = ("pendente", "esperando", "aguardando", "enviando")


class PainelFechamento(Base):
    """Um turno fechado. A identidade é o que o turno tem de seu (número, abertura e fechamento): com vários caixas no
    mesmo banco, cada um manda o mesmo fechamento e a nuvem guarda uma vez só."""
    __tablename__ = "painel_fechamentos"
    __table_args__ = (UniqueConstraint("chave_loja", "turno_numero", "aberto_em", "fechado_em", name="ux_painel_fechamento"),)
    id = Column(Integer, primary_key=True)
    chave_loja = Column(String, index=True, nullable=False)
    terminal_id = Column(String, nullable=False, default="")       # o caixa que mandou primeiro
    caixa = Column(String(60), nullable=False, default="")
    turno_numero = Column(Integer, nullable=False, default=0)
    dia = Column(String(10), index=True, nullable=False, default="")
    aberto_em = Column(String(19), nullable=False, default="")
    fechado_em = Column(String(19), nullable=False, default="")
    operador = Column(String(60), nullable=False, default="")
    resultado_cent = Column(Integer, nullable=False, default=0)
    dados = Column(Text, nullable=False, default="{}")             # o fechamento como veio, mais as sangrias do turno
    fita = Column(Text)                                            # a folha da impressora; vazio = o caixa não mandou
    pedidos = Column(Integer, nullable=False, default=0)           # quantas vezes a folha foi pedida ao caixa
    texto = Column(Text)                                           # o e-mail como foi mandado (folha e detalhes)
    recebido_em = Column(String(19), nullable=False, default="")
    email_situacao = Column(String(12), index=True, nullable=False, default="")   # "", esperando (a folha), aguardando
    email_status = Column(String(200), nullable=False, default="")                # (as vendas), pendente, enviando,
    #                                                                               enviado, falhou, antigo
    email_tentativas = Column(Integer, nullable=False, default=0)
    email_em = Column(String(19), nullable=False, default="")


class FechamentoAviso(Base):
    """Se a loja quer o e-mail de cada fechamento e para onde. Sem e-mails próprios, valem os do relatório diário."""
    __tablename__ = "fechamentos_avisos"
    chave_loja = Column(String, primary_key=True)
    ativo = Column(Boolean, nullable=False, default=False)
    emails = Column(String(300), nullable=False, default="")
    atualizado_em = Column(String(19), nullable=False, default="")


# ---------------------------------------------------------------- utilidades
def _agora() -> datetime:
    return datetime.now()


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


def _valor(cent) -> str:
    """Como na fita do caixa: sem o R$."""
    return _dinheiro(cent).replace("R$ ", "")


def _qtd(valor) -> str:
    from backend.relatorio_diario import _qtd as formatar
    return formatar(_num(valor))


def _data_hora(texto) -> str:
    """2026-12-06 02:15:33 -> 06/12/2026 02:15."""
    texto = str(texto or "")
    try:
        return datetime.strptime(texto[:16], "%Y-%m-%d %H:%M").strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return texto[:16]


def _lr(esquerda, direita, largura: int = LARGURA) -> str:
    esquerda, direita = str(esquerda), str(direita)
    return esquerda + " " * max(largura - len(esquerda) - len(direita), 1) + direita


def _resultado(cent: int) -> str:
    if cent > 0:
        return f"SOBROU {_dinheiro(cent)}"
    return f"FALTOU {_dinheiro(-cent)}" if cent < 0 else "CAIXA CONFERIDO"


def _duracao(aberto_em, fechado_em) -> tuple[str, float]:
    """("8h13", horas) do turno; ("", 0) se as datas não servem."""
    try:
        minutos = int((datetime.strptime(str(fechado_em)[:19], FORMATO)
                       - datetime.strptime(str(aberto_em)[:19], FORMATO)).total_seconds() // 60)
    except ValueError:
        return "", 0.0
    if minutos < 0:
        return "", 0.0
    dias, resto = divmod(minutos, 1440)
    horas, minutos_restantes = divmod(resto, 60)
    texto = f"{horas}h{minutos_restantes:02d}"
    if dias:
        texto = f"{dias} dia{'s' if dias > 1 else ''} e {texto}"
    return texto, (dias * 1440 + resto) / 60


# ---------------------------------------------------------------- configuração da loja
class FechamentoCozinha(Base):
    """E-mails de quem toca a cozinha (o restaurante dentro da adega): recebem, a cada fechamento, só a parte dela."""
    __tablename__ = "fechamentos_cozinha"
    chave_loja = Column(String, primary_key=True)
    emails = Column(String(300), nullable=False, default="")
    atualizado_em = Column(String(19), nullable=False, default="")


def destinatarios_cozinha(db: Session, chave_loja: str) -> list[str]:
    linha = db.get(FechamentoCozinha, chave_loja)
    return linha.emails.split(",") if linha is not None and linha.emails else []


def destinatarios(db: Session, chave_loja: str) -> list[str]:
    """Para onde vai o fechamento desta loja: os e-mails do aviso ou, sem eles, os do relatório diário. Desligado = []."""
    from backend.relatorio_diario import RelatorioDiario
    aviso = db.get(FechamentoAviso, chave_loja)
    if aviso is None or not aviso.ativo:
        return []
    if aviso.emails:
        return aviso.emails.split(",")
    diario = db.get(RelatorioDiario, chave_loja)
    return diario.emails.split(",") if diario is not None and diario.emails else []


def config(db: Session, chave_loja: str) -> dict:
    from backend.cobranca_mercadopago import brevo_configurado, smtp_configurado
    from backend.relatorio_diario import RelatorioDiario
    aviso = db.get(FechamentoAviso, chave_loja)
    diario = db.get(RelatorioDiario, chave_loja)
    return {"ativo": bool(aviso.ativo) if aviso else False,
            "emails": aviso.emails.split(",") if aviso and aviso.emails else [],
            "emails_do_relatorio": diario.emails.split(",") if diario is not None and diario.emails else [],
            "emails_cozinha": destinatarios_cozinha(db, chave_loja),
            "email_configurado": brevo_configurado() or smtp_configurado()}


def salvar(db: Session, chave_loja: str, ativo: bool, emails_texto: str = "", cozinha_texto: str | None = None) -> dict:
    from backend.relatorio_diario import RelatorioDiario, limpar_emails
    emails = limpar_emails(emails_texto)
    if cozinha_texto is not None:                    # None: a tela antiga não manda o campo e não apaga o que está salvo
        cozinha = db.get(FechamentoCozinha, chave_loja)
        if cozinha is None:
            cozinha = FechamentoCozinha(chave_loja=chave_loja)
            db.add(cozinha)
        cozinha.emails = ",".join(limpar_emails(cozinha_texto))
        cozinha.atualizado_em = _agora().strftime(FORMATO)
    diario = db.get(RelatorioDiario, chave_loja)
    if ativo and not emails and not (diario is not None and diario.emails):
        raise ValueError("Informe pelo menos um e-mail para receber os fechamentos.")
    aviso = db.get(FechamentoAviso, chave_loja)
    if aviso is None:
        aviso = FechamentoAviso(chave_loja=chave_loja)
        db.add(aviso)
    aviso.ativo = bool(ativo)
    aviso.emails = ",".join(emails)
    aviso.atualizado_em = _agora().strftime(FORMATO)
    db.commit()
    return config(db, chave_loja)


# ---------------------------------------------------------------- chegada pelo envio do caixa
_limpo_em: str | None = None


def _limpar_antigos(db: Session, hoje: datetime) -> None:
    """Uma vez por dia por processo: o arquivo guarda pouco mais de um ano."""
    global _limpo_em
    dia = hoje.strftime("%Y-%m-%d")
    if _limpo_em == dia:
        return
    _limpo_em = dia
    corte = (hoje - timedelta(days=RETENCAO_DIAS)).strftime("%Y-%m-%d")
    db.query(PainelFechamento).filter(PainelFechamento.dia < corte, PainelFechamento.dia != "").delete(
        synchronize_session=False)


def _sem_nulo(texto) -> str:
    """Texto que veio do caixa, sem o caractere nulo (o PostgreSQL recusa a linha inteira por causa dele)."""
    return str(texto or "").replace("\x00", "")


def _chave(turno_numero, aberto_em, fechado_em) -> tuple[int, str, str]:
    return _int(turno_numero), _sem_nulo(aberto_em)[:19], _sem_nulo(fechado_em)[:19]


def _formas_conferidas(bruto) -> list[dict]:
    """A conferência por forma que o caixa manda no fechamento, só com o que a nuvem usa e em tamanho limitado."""
    saida = []
    for x in (bruto if isinstance(bruto, list) else [])[:30]:
        if isinstance(x, dict):
            saida.append({"tipo": str(x.get("tipo") or "")[:40], "esperado_cent": _int(x.get("esperado_cent")),
                          "informado_cent": None if x.get("informado_cent") is None else _int(x.get("informado_cent"))})
    return saida


def registrar(db: Session, chave_loja: str, retrato, folhas=None, vendas_no_envio: int = 0) -> list[dict]:
    """Guarda os fechamentos que o retrato trouxe e as folhas que o caixa mandou neste envio. Devolve as folhas que
    faltam, para pedir ao caixa na resposta. Não faz commit. Roda a cada envio de cada caixa: no caso comum (nada novo)
    é uma consulta leve, sem carregar folha nem texto. `vendas_no_envio` é quantas vendas vieram junto: se o caixa
    ainda tem mais para mandar (ficou sem internet), o e-mail espera por elas."""
    from backend import painel
    if not isinstance(retrato, dict):
        return []
    publicos = painel._fechamentos_publicos(retrato)
    if not publicos:
        return []
    agora = _agora()
    _limpar_antigos(db, agora)
    sabe_mandar = bool(retrato.get("manda_folha"))
    recebidas = {}
    for folha in (folhas if isinstance(folhas, list) else [])[:40]:
        if isinstance(folha, dict) and isinstance(folha.get("folha"), str):
            recebidas[(_int(folha.get("turno_numero")), str(folha.get("fechado_em") or "")[:19])] = _sem_nulo(folha["folha"])
    mais_antigo = min(f["fechado_em"] for f in publicos)
    M = PainelFechamento
    guardados = {_chave(numero, aberto, fechado): {"id": id_, "tem_folha": tem_folha, "pedidos": pedidos or 0,
                                                    "situacao": situacao}
                 for id_, numero, aberto, fechado, tem_folha, pedidos, situacao in db.query(
                     M.id, M.turno_numero, M.aberto_em, M.fechado_em, M.fita.isnot(None), M.pedidos, M.email_situacao
                 ).filter(M.chave_loja == chave_loja, M.fechado_em >= mais_antigo)}
    brutos = sangrias = avisar = None                      # só são precisos quando aparece um fechamento novo
    faltam_vendas = _int(retrato.get("vendas_pendentes_envio")) > max(_int(vendas_no_envio), 0)
    limite_aviso = (agora - timedelta(hours=JANELA_AVISO_H)).strftime(FORMATO)
    pedir = []
    for f in sorted(publicos, key=lambda f: f["fechado_em"], reverse=True):
        chave = _chave(f["turno_numero"], f["aberto_em"], f["fechado_em"])
        if not chave[2]:
            continue
        folha = recebidas.get((chave[0], chave[2]))
        linha = guardados.get(chave)
        if linha is None:
            if brutos is None:
                brutos = {_chave(b.get("turno_numero"), b.get("aberto_em"), b.get("fechado_em")): b
                          for b in retrato.get("fechamentos") or [] if isinstance(b, dict)}
                sangrias = painel._sangrias_publicas(retrato) or []
                avisar = bool(destinatarios(db, chave_loja) or destinatarios_cozinha(db, chave_loja))
            bruto = brutos.get(chave, {})
            # O caixa novo diz de qual terminal é o turno. O antigo não diz: vale o terminal de quem mandou, que num
            # banco compartilhado pode ser outro caixa (por isso `terminal_certo`).
            do_turno = _int(bruto.get("terminal"), 0)
            dados = {**f, "terminal": do_turno or _int(retrato.get("terminal"), 1), "terminal_certo": do_turno > 0,
                     "formas": _formas_conferidas(bruto.get("formas")),
                     "justificativa": str(bruto.get("justificativa") or "")[:300],
                     "sangrias_do_turno": [s for s in sangrias if s["turno_numero"] == f["turno_numero"]
                                           and f["aberto_em"] <= s["criado_em"] <= f["fechado_em"]][:60]}
            corpo = json.dumps(dados, ensure_ascii=False)
            if len(corpo) > LIMITE_DADOS:                  # nunca corta o JSON no meio: sai o que é só detalhe
                dados["sangrias_do_turno"] = []
                corpo = json.dumps(dados, ensure_ascii=False)
            if not avisar:
                situacao = ""
            elif f["fechado_em"] < limite_aviso:
                situacao = "antigo"
            elif faltam_vendas:
                situacao = "aguardando"
            else:
                situacao = "pendente" if folha is not None or not sabe_mandar else "esperando"
            rotulo = _sem_nulo(retrato.get("terminal_rotulo")).strip()[:60]
            if not rotulo or (do_turno and do_turno != _int(retrato.get("terminal"), 1)):
                rotulo = f"Caixa {dados['terminal']}"
            # Dois caixas do mesmo banco mandam o mesmo fechamento quase juntos: quem chega depois não insere de novo.
            inserir = inserir_sqlite if db.get_bind().dialect.name == "sqlite" else inserir_postgres
            db.execute(inserir(M).values(
                chave_loja=chave_loja, terminal_id=_sem_nulo(painel._id_do_caixa(retrato)), caixa=rotulo,
                turno_numero=chave[0], dia=f["dia"], aberto_em=chave[1], fechado_em=chave[2],
                operador=_sem_nulo(f["operador"]), resultado_cent=f["resultado_cent"], dados=corpo,
                pedidos=0, recebido_em=agora.strftime(FORMATO), email_situacao=situacao, email_status="",
                email_tentativas=0, email_em="",
            ).on_conflict_do_nothing(index_elements=["chave_loja", "turno_numero", "aberto_em", "fechado_em"]))
            id_, tem_folha, pedidos, situacao = db.query(M.id, M.fita.isnot(None), M.pedidos, M.email_situacao).filter(
                M.chave_loja == chave_loja, M.turno_numero == chave[0], M.aberto_em == chave[1],
                M.fechado_em == chave[2]).one()
            linha = guardados[chave] = {"id": id_, "tem_folha": tem_folha, "pedidos": pedidos or 0, "situacao": situacao}
        mudar = {}
        if folha is not None and not linha["tem_folha"]:
            if linha["situacao"] == "esperando":
                mudar["email_situacao"] = "pendente"
            if folha:
                mudar.update(fita=folha[:LIMITE_FOLHA], texto=None)   # o texto montado sem a folha deixa de valer
                linha["tem_folha"] = True
            else:
                mudar["pedidos"] = linha["pedidos"] = MAX_PEDIDOS   # o caixa respondeu que não tem como refazer a folha
        if sabe_mandar and not linha["tem_folha"] and linha["pedidos"] < MAX_PEDIDOS and len(pedir) < PEDIR_POR_VEZ:
            mudar["pedidos"] = linha["pedidos"] = linha["pedidos"] + 1
            pedir.append({"turno_numero": chave[0], "fechado_em": chave[2]})
        if mudar:
            db.execute(update(M).where(M.id == linha["id"]).values(**mudar))
    return pedir


_texto_guardado_em: datetime | None = None


def _hora_de_guardar_textos(agora: datetime) -> bool:
    """De tempos em tempos, por processo: a tarefa de fundo guarda o texto dos fechamentos que não viraram e-mail."""
    global _texto_guardado_em
    if _texto_guardado_em is not None and 0 <= (agora - _texto_guardado_em).total_seconds() < GUARDAR_TEXTO_CADA_SEG:
        return False
    _texto_guardado_em = agora
    return True


def guardar_do_envio(db: Session, chave_loja: str, retrato, folhas=None, vendas_no_envio: int = 0) -> tuple[list[dict], bool]:
    """O que a rota de envio chama, DEPOIS do commit das vendas: `registrar` em transação própria. Devolve as folhas a
    pedir e se há trabalho para a tarefa de fundo (e-mail na fila ou texto a guardar). Qualquer erro aqui fica aqui: as
    vendas do envio já estão guardadas."""
    try:
        pedir = registrar(db, chave_loja, retrato, folhas, vendas_no_envio)
        db.commit()
        return pedir, ha_pendentes(db) or _hora_de_guardar_textos(_agora())
    except Exception as erro:                              # noqa: BLE001 - o envio do caixa não pode falhar por isto
        db.rollback()
        log.error("Fechamentos de %s não guardados neste envio: %s", chave_loja, type(erro).__name__)
        return [], False


def ha_pendentes(db: Session) -> bool:
    return db.query(PainelFechamento.id).filter(
        PainelFechamento.email_situacao.in_(NA_FILA)).first() is not None


# ---------------------------------------------------------------- o e-mail
def _vendas_do_turno(db: Session, linha: PainelFechamento, f: dict) -> list[dict]:
    """As vendas (fechadas e canceladas) do turno que estão na nuvem: pela hora, pelo número do turno e pelo terminal.
    Fechamento de caixa antigo não diz o terminal do turno: se o terminal de quem mandou não tem venda nenhuma no
    intervalo, o turno era de outro caixa do mesmo banco e valem as vendas achadas pela hora e pelo número."""
    from backend.painel import PainelVenda
    if not linha.aberto_em or not linha.fechado_em:
        return []
    saida, do_terminal = [], []
    terminal = _int(f.get("terminal"), 0)
    # O dia (com um de folga, pela virada da madrugada) não muda o resultado: é ele que usa o índice.
    try:
        de = (datetime.fromisoformat(linha.aberto_em[:19]) - timedelta(days=1)).strftime("%Y-%m-%d")
        ate = (datetime.fromisoformat(linha.fechado_em[:19]) + timedelta(days=1)).strftime("%Y-%m-%d")
    except ValueError:
        return []
    consulta = db.query(PainelVenda.dados, PainelVenda.status, PainelVenda.fechada_em).filter(
        PainelVenda.chave_loja == linha.chave_loja, PainelVenda.dia >= de, PainelVenda.dia <= ate,
        PainelVenda.fechada_em >= linha.aberto_em,
        PainelVenda.fechada_em <= linha.fechado_em).order_by(PainelVenda.fechada_em)
    for dados, status, fechada_em in consulta:
        try:
            v = json.loads(dados)
        except ValueError:
            continue
        if not isinstance(v, dict) or _int(v.get("turno_numero")) != linha.turno_numero:
            continue
        v["status"], v["fechada_em"] = status, fechada_em
        v["itens"] = [i for i in v.get("itens") or [] if isinstance(i, dict)]
        v["pagamentos"] = [p for p in v.get("pagamentos") or [] if isinstance(p, dict)]
        saida.append(v)
        if not terminal or v.get("terminal") is None or _int(v["terminal"]) == terminal:
            do_terminal.append(v)
    return do_terminal if do_terminal or f.get("terminal_certo") else saida


def _formas(vendas: list[dict]) -> list[dict]:
    """Recebido por forma nas vendas fechadas, já sem o troco."""
    formas: dict[str, dict] = {}
    for v in vendas:
        if v["status"] != "fechada":
            continue
        for p in v["pagamentos"]:
            f = formas.setdefault(str(p.get("tipo") or "Sem forma")[:40], {"valor": 0, "vezes": 0})
            f["valor"] += _int(p.get("valor_cent")) - _int(p.get("troco_cent"))
            f["vezes"] += 1
    return [{"tipo": tipo, **f} for tipo, f in sorted(formas.items(), key=lambda kv: -kv[1]["valor"])]


def folha_montada(nome: str, linha: PainelFechamento, f: dict, vendas: list[dict]) -> list[str]:
    """A folha do fechamento montada pela nuvem, no jeito da fita do caixa, para a loja que ainda não manda a dela."""
    w = LARGURA
    inicial, esperado = _int(f.get("valor_inicial_cent")), _int(f.get("esperado_cent"))
    sangrias, suprimentos = _int(f.get("sangrias_cent")), _int(f.get("suprimentos_cent"))
    declarado = _int(f.get("valor_final_cent"))
    linhas = ["=" * w, nome[:w].center(w), "FECHAMENTO DE TURNO".center(w), "=" * w,
              _lr(f"Turno: {linha.turno_numero}", f"Caixa: {linha.operador}" if linha.operador else ""),
              _lr("Abertura:", _data_hora(linha.aberto_em)), _lr("Fechamento:", _data_hora(linha.fechado_em)),
              "", "CONFERÊNCIA DA GAVETA", _lr("Fundo de caixa (+)", _valor(inicial)),
              _lr("Recebido em dinheiro (+)", _valor(esperado - inicial - suprimentos + sangrias))]
    if suprimentos:
        linhas.append(_lr("Suprimentos (+)", _valor(suprimentos)))
    if sangrias:
        linhas.append(_lr("Sangrias e saídas (-)", _valor(sangrias)))
    linhas += [_lr("", "-" * 12), _lr("ESPERADO NA GAVETA", _valor(esperado)),
               _lr("DECLARADO PELO CAIXA", _valor(declarado)), "=" * w, _resultado(linha.resultado_cent).center(w), "=" * w]
    formas = _formas(vendas)
    if formas:
        linhas += ["", "FORMAS DE PAGAMENTO"]
        linhas += [_lr(f"{x['tipo']} ({x['vezes']})", _valor(x["valor"])) for x in formas]
        linhas.append(_lr("TOTAL RECEBIDO", _valor(sum(x["valor"] for x in formas))))
    conferidas = [x for x in f.get("formas") or [] if isinstance(x, dict)]
    if conferidas:
        linhas += ["", "CONFERIDO NO FECHAMENTO"]
        for x in conferidas:
            informado = f" · informado {_valor(x['informado_cent'])}" if x.get("informado_cent") is not None else ""
            linhas.append(f"{str(x.get('tipo') or '')[:20]}: sistema {_valor(x.get('esperado_cent'))}{informado}")
    return linhas


def detalhar(linha: PainelFechamento, f: dict, vendas: list[dict]) -> list[str]:
    """O que a folha não traz: vendas, hora a hora, produtos, cancelamentos, descontos, sangrias e o que merece atenção."""
    fechadas = [v for v in vendas if v["status"] == "fechada"]
    canceladas = [v for v in vendas if v["status"] == "cancelada"]
    faturamento = sum(_int(v.get("total_cent")) for v in fechadas)
    linhas: list[str] = ["DETALHES DO TURNO", ""]
    add = linhas.append
    duracao, horas_aberto = _duracao(linha.aberto_em, linha.fechado_em)

    add("1) VENDAS")
    if fechadas:
        add(f"{len(fechadas)} venda(s) fechada(s), {_dinheiro(faturamento)}. Ticket médio "
            f"{_dinheiro(round(faturamento / len(fechadas)))}." + (f" Turno de {duracao}." if duracao else ""))
        formas = _formas(vendas)
        recebido = sum(x["valor"] for x in formas) or 1
        for x in formas:
            add(f"- {x['tipo']}: {_dinheiro(x['valor'])} em {x['vezes']} pagamento(s) ({x['valor'] * 100 / recebido:.0f}%)")
        for campo, nome in (("servico_cent", "Serviço"), ("taxa_cent", "Taxa de entrega"), ("acrescimo_cent", "Acréscimos")):
            soma = sum(_int(v.get(campo)) for v in fechadas)
            if soma:
                add(f"{nome}: {_dinheiro(soma)}.")
    else:
        add("Nenhuma venda deste turno está na nuvem." + (f" Turno de {duracao}." if duracao else ""))
    add("")

    por_hora: dict[str, list] = {}
    for v in fechadas:
        bloco = por_hora.setdefault(str(v.get("fechada_em") or "")[:13], [0, 0])
        bloco[0] += 1
        bloco[1] += _int(v.get("total_cent"))
    add("2) HORA A HORA")
    varios_dias = len({hora[:10] for hora in por_hora}) > 1
    for hora in sorted(por_hora):
        quantas, valor = por_hora[hora]
        rotulo = (f"{hora[8:10]}/{hora[5:7]} " if varios_dias else "") + f"{hora[11:13]}h"
        add(f"{rotulo}: {quantas} venda(s), {_dinheiro(valor)}")
    if por_hora:
        pico = max(por_hora, key=lambda h: por_hora[h][1])
        add(f"Hora mais forte: {pico[11:13]}h ({_dinheiro(por_hora[pico][1])}).")
    else:
        add("Sem vendas.")
    add("")

    produtos: dict[str, list] = {}
    itens_cancelados = []
    for v in fechadas:
        for i in v["itens"]:
            nome = str(i.get("nome") or "Sem nome")[:50]
            if _int(i.get("cancelado")):
                itens_cancelados.append((v, i))
                continue
            p = produtos.setdefault(nome, [0.0, 0])
            p[0] += _num(i.get("quantidade"))
            p[1] += _int(i.get("total_cent"))
    ordenados = sorted(produtos.items(), key=lambda kv: (-kv[1][1], kv[0]))
    add(f"3) PRODUTOS VENDIDOS ({len(ordenados)})")
    for n, (nome, (quantidade, valor)) in enumerate(ordenados[:PRODUTOS_NO_EMAIL], start=1):
        add(f"{n:>2}. {nome} — {_qtd(quantidade)} un. — {_dinheiro(valor)}")
    if len(ordenados) > PRODUTOS_NO_EMAIL:
        resto = ordenados[PRODUTOS_NO_EMAIL:]
        add(f"    e mais {len(resto)} produtos somando {_dinheiro(sum(valor for _, (_, valor) in resto))}.")
    if not ordenados:
        add("Nenhum produto.")
    add("")

    add("4) CANCELAMENTOS")
    for v in canceladas[:30]:
        add(f"- Cupom {v.get('cupom') or '?'}, {str(v.get('fechada_em') or '')[11:16]}, {_dinheiro(v.get('total_cent'))}"
            + (f", cancelado por {v['cancelada_por']}" if v.get("cancelada_por") else "")
            + f". Motivo: {str(v.get('motivo_cancelamento') or 'não informado')[:120]}")
    if itens_cancelados:
        add(f"Itens cancelados dentro de vendas fechadas: {len(itens_cancelados)} "
            f"({_dinheiro(sum(_int(i.get('total_cent')) for _, i in itens_cancelados))}).")
        for v, i in itens_cancelados[:20]:
            add(f"   - {_qtd(i.get('quantidade'))} x {str(i.get('nome') or '')[:40]} (cupom {v.get('cupom') or '?'}, "
                f"{str(v.get('fechada_em') or '')[11:16]})")
    if not canceladas and not itens_cancelados:
        add("Nenhuma venda e nenhum item cancelado.")
    add("")

    com_desconto = [v for v in fechadas if _int(v.get("desconto_cent")) > 0]
    add("5) DESCONTOS")
    for v in com_desconto[:30]:
        add(f"- Cupom {v.get('cupom') or '?'}, {str(v.get('fechada_em') or '')[11:16]}: desconto de "
            f"{_dinheiro(v.get('desconto_cent'))} numa venda de {_dinheiro(v.get('total_cent'))}"
            + (f" ({v['operador']})" if v.get("operador") else ""))
    if not com_desconto:
        add("Nenhum desconto.")
    add("")

    sangrias = [s for s in f.get("sangrias_do_turno") or [] if isinstance(s, dict)]
    add("6) SANGRIAS (DINHEIRO RETIRADO DA GAVETA)")
    for s in sangrias:
        add(f"- {str(s.get('criado_em') or '')[11:16]}: {_dinheiro(s.get('valor_cent'))}"
            + (f" — {s['descricao']}" if s.get("descricao") else "") + (f" ({s['operador']})" if s.get("operador") else ""))
    if not sangrias:
        add("Nenhuma sangria." if not _int(f.get("sangrias_cent")) else f"Total de {_dinheiro(f.get('sangrias_cent'))}.")
    if _int(f.get("suprimentos_cent")):
        add(f"Suprimentos (dinheiro colocado na gaveta): {_dinheiro(f.get('suprimentos_cent'))}.")
    add("")

    atencao = []
    if linha.resultado_cent < 0:
        atencao.append(f"Faltou {_dinheiro(-linha.resultado_cent)} na gaveta.")
    elif linha.resultado_cent > 0:
        atencao.append(f"Sobrou {_dinheiro(linha.resultado_cent)} na gaveta.")
    if _int(f.get("esperado_cent")) > 0 and _int(f.get("valor_final_cent")) == 0:
        atencao.append("O operador declarou R$ 0,00 na gaveta: tudo indica que o dinheiro não foi contado.")
    if f.get("justificativa"):
        atencao.append(f"Motivo que o operador escreveu para a diferença: {f['justificativa']}")
    if horas_aberto > 24:
        atencao.append(f"O turno ficou aberto por {duracao}. Fechando todo dia, a diferença aparece no dia em que nasceu.")
    if canceladas:
        atencao.append(f"{len(canceladas)} venda(s) cancelada(s), somando "
                       f"{_dinheiro(sum(_int(v.get('total_cent')) for v in canceladas))}.")
    if faturamento and sum(_int(v.get("desconto_cent")) for v in fechadas) * 10 > faturamento:
        atencao.append("Os descontos passaram de 10% do faturamento do turno.")
    nomes: dict[str, set] = {}
    for x in _formas(vendas):
        nomes.setdefault(x["tipo"].strip().casefold(), set()).add(x["tipo"])
    for iguais in nomes.values():
        if len(iguais) > 1:
            atencao.append(f"Há formas de pagamento com o mesmo nome ({' e '.join(sorted(iguais))}): o valor fica dividido "
                           "em duas linhas. Desative uma delas em Formas de pagamento.")
    if not vendas:
        atencao.append("As vendas deste turno não chegaram à nuvem: confira se o painel do dono está ligado no caixa.")
    add("PONTOS DE ATENÇÃO")
    linhas += [f"- {ponto}" for ponto in atencao] or ["Nada fora do normal."]
    return linhas


def montar(db: Session, linha: PainelFechamento, com_pdf: bool = True) -> dict:
    """O e-mail do fechamento: assunto, texto, a versão com a folha em letra de largura fixa e o PDF para imprimir."""
    from backend.main import Loja
    try:
        f = json.loads(linha.dados)
    except ValueError:
        f = {}
    f = f if isinstance(f, dict) else {}
    loja = db.query(Loja).filter(Loja.chave_loja == linha.chave_loja).first()
    nome = (loja.nome if loja is not None else "") or linha.chave_loja
    vendas = _vendas_do_turno(db, linha, f)
    resultado = _resultado(linha.resultado_cent)
    assunto = (f"{nome}: fechamento do turno {linha.turno_numero}"
               + (f" ({linha.operador})" if linha.operador else "") + f" — {resultado}")[:150]
    nome_pdf = f"fechamento-{linha.dia or linha.fechado_em[:10]}-turno-{linha.turno_numero}.pdf"
    if linha.texto and not vendas:
        # As vendas ficam 120 dias na nuvem e o fechamento, mais de um ano: depois disso vale o que foi mandado na época.
        return {"assunto": assunto, "texto": linha.texto, "pdf": _pdf(linha.texto) if com_pdf else b"",
                "nome_pdf": nome_pdf, "html": '<pre style="font-family:Consolas,\'Courier New\',monospace;font-size:13px;line-height:1.3">'
                        f"{html_lib.escape(linha.texto)}</pre>"}
    if linha.fita:
        folha, origem = linha.fita.split("\n"), "Folha do fechamento, como saiu na impressora do caixa:"
    else:
        folha, origem = folha_montada(nome, linha, f, vendas), (
            "Folha montada pela nuvem com os dados do fechamento (o caixa desta loja ainda não manda a folha da "
            "impressora; passa a mandar depois de atualizar o programa):")
    cabeca = [f"FECHAMENTO DE CAIXA — {nome}",
              f"Turno {linha.turno_numero}" + (f", operador {linha.operador}" if linha.operador else "")
              + (f", {linha.caixa}" if linha.caixa else "") + f". Fechado em {_data_hora(linha.fechado_em)}.",
              f"Resultado: {resultado}. Esperado na gaveta {_dinheiro(f.get('esperado_cent'))}, contado "
              f"{_dinheiro(f.get('valor_final_cent'))}."]
    detalhes = detalhar(linha, f, vendas)
    from backend import separacao
    cfg = separacao.config(db, linha.chave_loja)
    if cfg["email"]:                     # só quando o dono pediu: o e-mail do fechamento pode ir para o gerente
        separada = separacao.linhas_de_texto(separacao.calcular(
            vendas, cfg, conhecidos=separacao.custos_conhecidos(db, linha.chave_loja, cfg)))
        detalhes = (separada + [""] if separada else []) + detalhes
    rodape = ["", "Este fechamento fica guardado no painel do dono (aba Relatórios), com a folha para ver ou mandar de novo.",
              "Aviso automático do WillPDV · WB Sistemas. Para parar de receber, desligue no painel, aba Relatórios."]
    texto = "\n".join(cabeca + ["", origem, ""] + folha + ["", ""] + detalhes + rodape)
    cor = "#b00020" if linha.resultado_cent < 0 else "#1b6e3c" if linha.resultado_cent == 0 else "#8a5a00"
    escapar = html_lib.escape
    corpo_html = (
        '<div style="font-family:Arial,Helvetica,sans-serif;font-size:14px;color:#111;line-height:1.45">'
        f"<p><b>{escapar(cabeca[0])}</b><br>{escapar(cabeca[1])}<br>"
        f'<b style="color:{cor}">{escapar(resultado)}</b>. Esperado na gaveta {escapar(_dinheiro(f.get("esperado_cent")))}, '
        f"contado {escapar(_dinheiro(f.get('valor_final_cent')))}.</p>"
        f'<p style="color:#555">{escapar(origem)}</p>'
        '<pre style="font-family:Consolas,\'Courier New\',monospace;font-size:13px;line-height:1.3;background:#f6f6f6;'
        f'padding:12px;border-radius:6px;overflow-x:auto">{escapar(chr(10).join(folha))}</pre>'
        '<pre style="font-family:Arial,Helvetica,sans-serif;font-size:14px;line-height:1.45;white-space:pre-wrap">'
        f"{escapar(chr(10).join(detalhes))}</pre>"
        f'<p style="color:#555">{escapar(rodape[1])} O PDF em anexo é para imprimir ou guardar.<br>{escapar(rodape[2])}</p>'
        "</div>")
    return {"assunto": assunto, "texto": texto, "html": corpo_html, "pdf": _pdf(texto) if com_pdf else b"",
            "nome_pdf": nome_pdf}


def montar_cozinha(db: Session, linha: PainelFechamento) -> dict | None:
    """O e-mail de quem toca a cozinha: só o que foi vendido dela no turno. None quando o caixa da loja não separa a
    cozinha (nenhum item do turno diz o setor) e não há o que mandar."""
    from backend.main import Loja
    from backend.setores import por_setor
    try:
        f = json.loads(linha.dados)
    except ValueError:
        f = {}
    vendas = [v for v in _vendas_do_turno(db, linha, f if isinstance(f, dict) else {}) if v["status"] == "fechada"]
    if not por_setor(vendas):
        return None
    loja = db.query(Loja).filter(Loja.chave_loja == linha.chave_loja).first()
    nome = (loja.nome if loja is not None else "") or linha.chave_loja
    produtos: dict[str, list] = {}
    formas: dict[str, int] = {}
    total = so_cozinha = mistas = valor_misto = 0
    for v in vendas:
        itens = [i for i in v["itens"] if not _int(i.get("cancelado"))]
        dela = [i for i in itens if i.get("cozinha") is True]
        if not dela:
            continue
        valor = sum(_int(i.get("total_cent")) for i in dela)
        total += valor
        for i in dela:
            p = produtos.setdefault(str(i.get("nome") or "Sem nome")[:50], [0.0, 0])
            p[0] += _num(i.get("quantidade"))
            p[1] += _int(i.get("total_cent"))
        if len(dela) == len(itens):                  # venda só da cozinha: a forma de pagamento é toda dela
            so_cozinha += 1
            for pg in v["pagamentos"]:
                tipo = str(pg.get("tipo") or "Sem forma")[:40]
                formas[tipo] = formas.get(tipo, 0) + _int(pg.get("valor_cent")) - _int(pg.get("troco_cent"))
        else:
            mistas += 1
            valor_misto += valor
    linhas = [f"FECHAMENTO DA COZINHA — {nome}",
              f"Turno {linha.turno_numero}" + (f", operador {linha.operador}" if linha.operador else "")
              + f". Aberto em {_data_hora(linha.aberto_em)}, fechado em {_data_hora(linha.fechado_em)}.", ""]
    add = linhas.append
    if not produtos:
        add("Nenhum item da cozinha foi vendido neste turno.")
    else:
        add(f"TOTAL DA COZINHA: {_dinheiro(total)} em {so_cozinha + mistas} venda(s).")
        add("")
        add("PRODUTOS VENDIDOS")
        for produto, (qtd, valor) in sorted(produtos.items(), key=lambda kv: -kv[1][1]):
            add(_lr(f"{_qtd(qtd)} x {produto}", _valor(valor)))
        add(_lr("Total", _valor(total)))
        add("")
        add("COMO FOI PAGO")
        if so_cozinha:
            add(f"{so_cozinha} venda(s) só da cozinha:")
            for tipo, valor in sorted(formas.items(), key=lambda kv: -kv[1]):
                add(f"- {tipo}: {_dinheiro(valor)}")
        if mistas:
            add(f"{mistas} venda(s) com itens da cozinha e do outro setor juntos: {_dinheiro(valor_misto)} da cozinha. "
                "O pagamento dessas vendas é um só, então a forma (Pix, cartão, dinheiro) não dá para separar.")
        add("")
        add("O valor é o dos produtos, antes de desconto na venda, taxa de serviço e taxa de entrega.")
    add("")
    add("Aviso automático do WillPDV · WB Sistemas. Quem cadastra este e-mail é o dono da loja, no painel (aba Relatórios).")
    texto = "\n".join(linhas)
    assunto = f"{nome}: cozinha no turno {linha.turno_numero} — {_dinheiro(total)}"[:150]
    corpo_html = ('<pre style="font-family:Consolas,\'Courier New\',monospace;font-size:13px;line-height:1.35">'
                  f"{html_lib.escape(texto)}</pre>")
    return {"assunto": assunto, "texto": texto, "html": corpo_html, "pdf": _pdf(texto),
            "nome_pdf": f"cozinha-{linha.dia or linha.fechado_em[:10]}-turno-{linha.turno_numero}.pdf"}


def _pdf(texto: str) -> bytes:
    """O texto do e-mail em PDF A4: linha comprida demais para a folha continua na de baixo."""
    from src.core.relatorio import pdf_do_texto
    linhas = []
    for parte in texto.split("\n"):
        linhas += textwrap.wrap(parte, COLUNAS_PDF, subsequent_indent="   ", break_long_words=True,
                                replace_whitespace=False, drop_whitespace=False) or [""]
    return pdf_do_texto("\n".join(linhas), 68)


def _enviar(destino: str, assunto: str, texto: str, corpo_html: str, anexos: list) -> None:
    """Manda a versão completa (formatada e com o PDF). Se o serviço de e-mail recusar, manda só o texto, que leva a folha
    e os detalhes do mesmo jeito: o dono não fica sem o fechamento por causa do anexo."""
    from backend.cobranca_mercadopago import ErroCobranca, enviar_email
    try:
        enviar_email(destino, assunto, texto, corpo_html, anexos)
    except ErroCobranca as erro:
        log.warning("Fechamento por e-mail: a versão com PDF foi recusada (%s); indo só o texto.", type(erro).__name__)
        enviar_email(destino, assunto, texto)


_trava = threading.Lock()


_despertador_em: datetime | None = None                  # quando o despertador armado toca (None = nenhum)


def _agendar(segundos: float) -> None:
    """Arma um despertador neste processo para olhar a fila de novo. Sem ele, o fechamento que ficou esperando (a folha,
    o resto das vendas, outra tentativa de e-mail) só sairia quando algum caixa mandasse dados outra vez, e a loja que
    fechou o turno costuma desligar o computador em seguida. Um despertador por vez."""
    global _despertador_em
    agora = datetime.now()
    if _despertador_em is not None and agora < _despertador_em <= agora + timedelta(seconds=segundos):
        return
    _despertador_em = agora + timedelta(seconds=segundos)
    relogio = threading.Timer(segundos, _despertar)
    relogio.daemon = True
    relogio.start()


def _despertar() -> None:
    global _despertador_em
    _despertador_em = None
    enviar_pendentes()


def enviar_pendentes(enviar=None) -> dict:
    """Tarefa de fundo do envio do caixa (e do despertador): manda os fechamentos na fila de qualquer loja. Um por vez
    neste processo. Enquanto sobrar fechamento na fila, deixa o despertador armado."""
    if not _trava.acquire(blocking=False):
        return {"enviados": 0, "falhas": 0}
    try:
        from backend.main import SessionLocal
        with SessionLocal() as db:
            resultado = _enviar_fila(db, enviar)
            _guardar_textos(db)
            if ha_pendentes(db):
                _agendar(OLHAR_FILA_SEG)
            return resultado
    except Exception as erro:                              # noqa: BLE001 - erro aqui não pode derrubar o envio do caixa
        log.error("Fila de fechamentos por e-mail falhou: %s", type(erro).__name__)
        return {"enviados": 0, "falhas": 1}
    finally:
        _trava.release()


def _enviar_fila(db: Session, enviar=None) -> dict:
    agora = _agora()
    espera = (agora - timedelta(seconds=ESPERA_FOLHA_SEG)).strftime(FORMATO)
    parado = (agora - timedelta(seconds=REFAZER_ENVIO_SEG)).strftime(FORMATO)
    de_novo = (agora - timedelta(seconds=TENTAR_DE_NOVO_SEG)).strftime(FORMATO)
    fila = db.query(PainelFechamento).filter(or_(
        # Primeira tentativa: já. As seguintes: com intervalo, para uma queda do serviço de e-mail não gastar as quatro
        # tentativas em um minuto.
        and_(PainelFechamento.email_situacao == "pendente",
             or_(PainelFechamento.email_tentativas == 0, PainelFechamento.email_em <= de_novo)),
        and_(PainelFechamento.email_situacao.in_(("esperando", "aguardando")), PainelFechamento.recebido_em <= espera),
        and_(PainelFechamento.email_situacao == "enviando", PainelFechamento.email_em <= parado),
    )).order_by(PainelFechamento.id).limit(20).all()
    enviados = falhas = 0
    for linha in fila:
        reservado = db.execute(update(PainelFechamento)
                               .where(PainelFechamento.id == linha.id,
                                      PainelFechamento.email_situacao == linha.email_situacao,
                                      PainelFechamento.email_em == linha.email_em)
                               .values(email_situacao="enviando", email_em=agora.strftime(FORMATO))).rowcount
        db.commit()
        if reservado != 1:
            continue                                       # outro processo pegou este fechamento
        db.refresh(linha)
        tentativas = (linha.email_tentativas or 0) + 1
        texto = None
        try:
            destinos = destinatarios(db, linha.chave_loja)
            da_cozinha = destinatarios_cozinha(db, linha.chave_loja)
            email_cozinha = montar_cozinha(db, linha) if da_cozinha else None
            remessas = []                                  # (destino, e-mail): o dono recebe o inteiro; a cozinha, o dela
            if destinos:
                email = montar(db, linha)
                remessas += [(destino, email) for destino in destinos]
            if email_cozinha:
                remessas += [(destino, email_cozinha) for destino in da_cozinha]
            if remessas:
                recusados = []
                soltar(db)
                for destino, carta in remessas:
                    try:
                        (enviar or _enviar)(destino, carta["assunto"], carta["texto"], carta["html"],
                                            [(carta["nome_pdf"], carta["pdf"])])
                    except Exception as erro:              # noqa: BLE001 - um endereço ruim não repete o e-mail dos outros
                        recusados.append(erro)
                if len(recusados) == len(remessas):
                    raise recusados[0]
                situacao = "enviado"
                if destinos:
                    texto = email["texto"]
                status = (f"Enviado em {agora.strftime('%d/%m %H:%M')} para {len(remessas) - len(recusados)} e-mail(s)."
                          + (f" {len(recusados)} endereço(s) não aceitou(aram)." if recusados else ""))
                enviados += 1
            elif da_cozinha:
                situacao, status = "", "Sem venda separada por setor neste turno: nada foi mandado à cozinha."
            else:
                situacao, status = "", "O aviso foi desligado antes do envio."
        except Exception as erro:                          # noqa: BLE001 - um fechamento com problema não para os outros
            log.error("Fechamento de %s não enviado por e-mail: %s", linha.chave_loja, type(erro).__name__)
            db.rollback()
            situacao = "pendente" if tentativas < MAX_TENTATIVAS else "falhou"
            status = f"Falhou em {agora.strftime('%d/%m %H:%M')}: {str(erro)[:120]}"
            falhas += 1
        valores = {"email_situacao": situacao, "email_status": status[:200], "email_tentativas": tentativas}
        if texto is not None:
            valores["texto"] = texto
        db.execute(update(PainelFechamento).where(PainelFechamento.id == linha.id).values(**valores))
        db.commit()
    return {"enviados": enviados, "falhas": falhas}


def _guardar_textos(db: Session) -> int:
    """Fechamento que não virou e-mail (loja sem aviso, chegou velho, falhou) também guarda o texto completo enquanto as
    vendas do turno ainda estão na nuvem. Poucos por vez; o que der erro fica com texto vazio e é montado ao abrir."""
    corte = (_agora() - timedelta(seconds=GUARDAR_TEXTO_APOS_SEG)).strftime(FORMATO)
    M = PainelFechamento
    linhas = db.query(M).filter(M.texto.is_(None), M.recebido_em <= corte, M.email_situacao.notin_(NA_FILA)).order_by(
        M.id.desc()).limit(GUARDAR_TEXTO_POR_VEZ).all()
    for linha in linhas:
        try:
            texto = montar(db, linha, com_pdf=False)["texto"]
        except Exception as erro:                          # noqa: BLE001 - um fechamento estranho não trava os outros
            log.error("Texto do fechamento %s de %s não montado: %s", linha.id, linha.chave_loja, type(erro).__name__)
            texto = ""
        db.execute(update(M).where(M.id == linha.id, M.texto.is_(None)).values(texto=texto))
    db.commit()
    return len(linhas)


# ---------------------------------------------------------------- painel do dono
def _resumo(linha: PainelFechamento) -> dict:
    try:
        f = json.loads(linha.dados)
    except ValueError:
        f = {}
    f = f if isinstance(f, dict) else {}
    return {"id": linha.id, "dia": linha.dia, "caixa": linha.caixa, "turno_numero": linha.turno_numero,
            "operador": linha.operador, "aberto_em": linha.aberto_em, "fechado_em": linha.fechado_em,
            "esperado_cent": _int(f.get("esperado_cent")), "valor_final_cent": _int(f.get("valor_final_cent")),
            "resultado_cent": linha.resultado_cent, "tem_folha": bool(linha.fita),
            "email_situacao": linha.email_situacao, "email_status": linha.email_status}


def listar(db: Session, chave_loja: str, limite: int = 40) -> list[dict]:
    linhas = db.query(PainelFechamento).filter(PainelFechamento.chave_loja == chave_loja).order_by(
        PainelFechamento.fechado_em.desc(), PainelFechamento.id.desc()).limit(min(max(_int(limite, 40), 1), 200)).all()
    return [_resumo(l) for l in linhas]


def _da_loja(db: Session, chave_loja: str, fechamento_id) -> PainelFechamento | None:
    linha = db.get(PainelFechamento, _int(fechamento_id))
    return linha if linha is not None and linha.chave_loja == chave_loja else None


def existe(db: Session, chave_loja: str, fechamento_id) -> bool:
    return _da_loja(db, chave_loja, fechamento_id) is not None


def detalhe(db: Session, chave_loja: str, fechamento_id) -> dict | None:
    """O fechamento com o texto inteiro (folha e detalhes): o que foi mandado ou, se nada foi, montado agora."""
    linha = _da_loja(db, chave_loja, fechamento_id)
    if linha is None:
        return None
    return {**_resumo(linha), "texto": linha.texto or montar(db, linha, com_pdf=False)["texto"]}


def pdf(db: Session, chave_loja: str, fechamento_id) -> tuple[str, bytes] | None:
    """(nome do arquivo, PDF) do fechamento, para baixar e imprimir; None se o fechamento não é da loja."""
    linha = _da_loja(db, chave_loja, fechamento_id)
    if linha is None:
        return None
    email = montar(db, linha)
    return email["nome_pdf"], email["pdf"]


def reenviar(db: Session, chave_loja: str, fechamento_id, emails: list[str], enviar=None) -> str | None:
    """Manda de novo, agora, para os e-mails dados. Devolve o texto do status ou None se o fechamento não é da loja."""
    linha = _da_loja(db, chave_loja, fechamento_id)
    if linha is None:
        return None
    email = montar(db, linha)
    soltar(db)
    for destino in emails:
        (enviar or _enviar)(destino, email["assunto"], email["texto"], email["html"], [(email["nome_pdf"], email["pdf"])])
    linha.email_status = f"Reenviado em {_agora().strftime('%d/%m %H:%M')} para {len(emails)} e-mail(s)."
    if not linha.texto:
        linha.texto = email["texto"]
    db.commit()
    return linha.email_status
