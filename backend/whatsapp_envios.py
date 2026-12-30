"""Para quem o WillPDV e o conector do Claude podem mandar WhatsApp, os limites, o registro e o aviso de fechamento.

- Só recebe quem o fornecedor cadastrou na central (`whatsapp_contatos`). Nenhuma rota de fora acrescenta contato.
- Tudo nasce desligado: o conector e o fechamento por WhatsApp têm cada um a sua chave na central.
- O registro (`whatsapp_envios`) diz quando, para quem e no que deu. Não guarda o texto.
- Quem escreveu nas últimas 24 horas recebe texto comum. Fora disso a Meta só aceita um modelo aprovado: o fechamento
  usa o `MODELO_NOME`, que o fornecedor cadastra no WhatsApp Manager com o texto de `MODELO_TEXTO`.
- O fechamento sai de carona na mesma tarefa de fundo do e-mail (`fechamentos.enviar_pendentes`), uma vez por contato.
"""
from __future__ import annotations

import json
import logging
import re
import threading
import time
from datetime import datetime, timedelta

from sqlalchemy import Boolean, Column, Integer, String, Text, update
from sqlalchemy.dialects.postgresql import insert as inserir_postgres
from sqlalchemy.dialects.sqlite import insert as inserir_sqlite
from sqlalchemy.orm import Session

from backend import whatsapp
from backend.database import Base

log = logging.getLogger("pdv.nuvem.whatsapp")

FORMATO = "%Y-%m-%d %H:%M:%S"
JANELA_FECHAMENTO_H = 12       # fechamento mais velho que isto não sai (caixa que ficou dias sem internet)
MAX_TENTATIVAS = 3
TENTAR_DE_NOVO_SEG = 300
PARADO_SEG = 600               # reserva parada há mais que isto (processo caiu no meio): pode ter saído, não repete
POR_VEZ = 20
VALIDADE_CHAVE_SEG = 300       # quanto cada processo confia na chave lida, para não consultar o banco a cada envio
LIMITE_HORA = 20               # mensagens pedidas pelo conector; o fechamento automático não entra na conta
LIMITE_DIA = 100
TETO_HORA, TETO_DIA = 60, 300
MAX_CONTATOS = 50

MODELO_NOME = "fechamento_de_caixa"
MODELO_IDIOMA = "pt_BR"
MODELO_TEXTO = (
    "Fechamento de caixa da loja {{1}}.\n\n"
    "Operador: {{2}}\n"
    "Horário: {{3}}\n"
    "Total do sistema: R$ {{4}}\n"
    "Total do dinheiro: R$ {{5}}\n"
    "Total da maquininha: R$ {{6}}\n\n"
    "Aviso automático do WillPDV.")

MOTIVOS = {
    190: "O token da Meta venceu ou foi trocado. Cole um novo no Render.",
    131026: "O WhatsApp não consegue entregar neste número. Confira se ele tem WhatsApp.",
    131042: "A Meta recusou por falta de forma de pagamento na conta do WhatsApp.",
    131048: "A Meta limitou o número por qualidade. Veja no WhatsApp Manager.",
    131056: "Muitas mensagens seguidas para esta pessoa. Espere um pouco.",
    132000: "O modelo de fechamento na Meta tem outra quantidade de campos.",
    132001: "O modelo de fechamento ainda não existe ou não foi aprovado na Meta.",
    132012: "O modelo de fechamento na Meta tem campos em outro formato.",
    132015: "A Meta pausou o modelo de fechamento.",
    132016: "A Meta desativou o modelo de fechamento.",
    133010: "O número não está registrado na API da Meta.",
}


class WhatsappConfig(Base):
    """Uma linha só (id 1). Sem linha, vale tudo desligado."""
    __tablename__ = "whatsapp_config"
    id = Column(Integer, primary_key=True)
    conector_ligado = Column(Boolean, nullable=False, default=False)
    ler_todas = Column(Boolean, nullable=False, default=False)          # ler também quem não está nos contatos
    fechamento_ligado = Column(Boolean, nullable=False, default=False)
    fechamento_desde = Column(String(19), nullable=False, default="")   # só o que chegar depois de ligar
    limite_hora = Column(Integer, nullable=False, default=LIMITE_HORA)
    limite_dia = Column(Integer, nullable=False, default=LIMITE_DIA)
    atualizado_em = Column(String(19), nullable=False, default="")


class WhatsappContato(Base):
    __tablename__ = "whatsapp_contatos"
    id = Column(Integer, primary_key=True)
    nome = Column(String(80), nullable=False)
    wa_id = Column(String(20), nullable=False, unique=True)
    ativo = Column(Boolean, nullable=False, default=True)
    lojas = Column(Text, nullable=False, default="")                    # de quais lojas recebe o fechamento
    fechamentos_desde = Column(String(19), nullable=False, default="")  # quando a lista de lojas mudou
    criado_em = Column(String(19), nullable=False, default="")


class WhatsappEnvio(Base):
    __tablename__ = "whatsapp_envios"
    id = Column(Integer, primary_key=True)
    chave = Column(String(80), nullable=False, unique=True)             # impede o mesmo envio duas vezes
    origem = Column(String(12), nullable=False, default="")             # conector | fechamento
    contato_id = Column(Integer, nullable=False, index=True)
    fechamento_id = Column(Integer, nullable=True)
    situacao = Column(String(10), nullable=False, default="enviando")   # enviando, pendente, enviado, incerto, falhou
    detalhe = Column(String(200), nullable=False, default="")
    wamid = Column(String(512), nullable=False, default="", index=True)
    tentativas = Column(Integer, nullable=False, default=0)
    criado_em = Column(String(19), nullable=False, index=True)
    atualizado_em = Column(String(19), nullable=False)


class ErroPedido(Exception):
    """O pedido não pode ser atendido. O texto é seguro para mostrar."""


# ---------------------------------------------------------------- utilidades
def _agora() -> datetime:
    return datetime.now()


def _texto(quando: datetime) -> str:
    return quando.strftime(FORMATO)


def normalizar_numero(valor) -> str:
    """Só dígitos, com o 55 na frente quando vier só DDD e número."""
    digitos = re.sub(r"\D", "", str(valor or "")).lstrip("0")
    if len(digitos) in (10, 11):
        digitos = "55" + digitos
    if not 12 <= len(digitos) <= 15:
        raise ErroPedido("Número inválido. Use DDD e número, como 11 99999-9999.")
    return digitos


def variantes(wa_id: str) -> list[str]:
    """O mesmo celular do Brasil com e sem o nono dígito: o WhatsApp às vezes identifica a pessoa sem ele."""
    if len(wa_id) == 13 and wa_id.startswith("55") and wa_id[4] == "9":
        return [wa_id, wa_id[:4] + wa_id[5:]]
    if len(wa_id) == 12 and wa_id.startswith("55") and wa_id[4] in "6789":
        return [wa_id, wa_id[:4] + "9" + wa_id[4:]]
    return [wa_id]


def numero_curto(wa_id: str) -> str:
    return "final " + wa_id[-4:]


def lojas_do(contato: WhatsappContato) -> list[str]:
    return [c for c in (contato.lojas or "").split(",") if c]


def config(db: Session) -> WhatsappConfig:
    linha = db.get(WhatsappConfig, 1)
    if linha is None:
        linha = WhatsappConfig(id=1, conector_ligado=False, ler_todas=False, fechamento_ligado=False,
                               fechamento_desde="", limite_hora=LIMITE_HORA, limite_dia=LIMITE_DIA, atualizado_em="")
    return linha


def janela_aberta(db: Session, contato: WhatsappContato) -> bool:
    return any(whatsapp.dentro_da_janela(db, wa) for wa in variantes(contato.wa_id))


def _wa_da_conversa(db: Session, contato: WhatsappContato) -> str:
    """O número como ele já aparece em Conversas, para a resposta cair na mesma conversa."""
    M = whatsapp.WhatsappMensagem
    linha = db.query(M.wa_id).filter(M.wa_id.in_(variantes(contato.wa_id))).order_by(M.id.desc()).first()
    return linha[0] if linha else contato.wa_id


def motivo(erro: whatsapp.ErroEnvio) -> str:
    return MOTIVOS.get(erro.codigo) or str(erro) + (f" (código {erro.codigo})" if erro.codigo else "")


# ---------------------------------------------------------------- o que a central muda
_ligado_em: tuple[float, bool] | None = None


def esquecer_chave() -> None:
    global _ligado_em
    _ligado_em = None


def _fechamento_ligado(db: Session) -> bool:
    """A chave do fechamento, lida do banco no máximo a cada 5 minutos: isto roda a cada envio de cada caixa."""
    global _ligado_em
    agora = time.monotonic()
    if _ligado_em is None or agora - _ligado_em[0] > VALIDADE_CHAVE_SEG:
        linha = db.query(WhatsappConfig.fechamento_ligado).filter(WhatsappConfig.id == 1).first()
        _ligado_em = (agora, bool(linha and linha[0]))
    return _ligado_em[1]


def salvar_config(db: Session, dados: dict) -> WhatsappConfig:
    linha = config(db)
    db.add(linha)
    agora = _texto(_agora())
    for campo in ("conector_ligado", "ler_todas", "fechamento_ligado"):
        if campo in dados:
            if not isinstance(dados[campo], bool):
                raise ErroPedido("Valor inválido para ligar ou desligar.")
            if campo == "fechamento_ligado" and dados[campo] and not linha.fechamento_ligado:
                linha.fechamento_desde = agora
            setattr(linha, campo, dados[campo])
    for campo, teto in (("limite_hora", TETO_HORA), ("limite_dia", TETO_DIA)):
        if campo in dados:
            valor = dados[campo]
            if isinstance(valor, bool) or not isinstance(valor, int) or not 1 <= valor <= teto:
                raise ErroPedido(f"O limite vai de 1 a {teto} mensagens.")
            setattr(linha, campo, valor)
    linha.atualizado_em = agora
    return linha


def salvar_contato(db: Session, dados: dict) -> WhatsappContato:
    from backend.main import Loja
    nome = re.sub(r"\s+", " ", str(dados.get("nome") or "").replace("\x00", "")).strip()
    if not 1 <= len(nome) <= 80:
        raise ErroPedido("Informe o nome do contato.")
    wa_id = normalizar_numero(dados.get("numero"))
    if dados.get("aceitou") is not True:
        raise ErroPedido("A Meta exige que a pessoa tenha aceitado receber. Confirme isso para salvar.")
    pedidas = dados.get("lojas") or []
    if not isinstance(pedidas, list) or len(pedidas) > 100:
        raise ErroPedido("Lista de lojas inválida.")
    pedidas = sorted({str(c) for c in pedidas})
    existem = {c for (c,) in db.query(Loja.chave_loja).filter(Loja.chave_loja.in_(pedidas))} if pedidas else set()
    if set(pedidas) != existem:
        raise ErroPedido("Uma das lojas escolhidas não existe.")
    repetido = db.query(WhatsappContato).filter(WhatsappContato.wa_id.in_(variantes(wa_id))).first()
    if dados.get("id") is None:
        if repetido is not None:
            raise ErroPedido("Este número já está nos contatos.")
        if db.query(WhatsappContato).count() >= MAX_CONTATOS:
            raise ErroPedido(f"O máximo é de {MAX_CONTATOS} contatos.")
        contato = WhatsappContato(criado_em=_texto(_agora()), lojas="", fechamentos_desde="")
        db.add(contato)
    else:
        contato = db.get(WhatsappContato, dados["id"]) if isinstance(dados["id"], int) else None
        if contato is None:
            raise ErroPedido("Contato não encontrado.")
        if repetido is not None and repetido.id != contato.id:
            raise ErroPedido("Este número já está nos contatos.")
    ativo = dados.get("ativo", True) is not False
    if ",".join(pedidas) != contato.lojas or contato.wa_id != wa_id or (ativo and contato.ativo is False):
        contato.fechamentos_desde = _texto(_agora())
    contato.nome, contato.wa_id, contato.ativo, contato.lojas = nome, wa_id, ativo, ",".join(pedidas)
    db.flush()
    return contato


# ---------------------------------------------------------------- registro e limites
_trava = threading.Lock()


def _reservar(db: Session, chave: str, origem: str, contato_id: int, fechamento_id: int | None = None) -> int | None:
    """Uma linha por envio, gravada antes de chamar a Meta. None: este envio já existe."""
    agora = _texto(_agora())
    inserir = inserir_sqlite if db.get_bind().dialect.name == "sqlite" else inserir_postgres
    linha = db.execute(inserir(WhatsappEnvio).values(
        chave=chave, origem=origem, contato_id=contato_id, fechamento_id=fechamento_id, situacao="enviando", detalhe="",
        wamid="", tentativas=1, criado_em=agora, atualizado_em=agora,
    ).on_conflict_do_nothing(index_elements=["chave"]).returning(WhatsappEnvio.id)).first()
    db.commit()
    return linha[0] if linha else None


def _anotar(db: Session, envio_id: int, situacao: str, detalhe: str = "", wamid: str = "") -> None:
    db.execute(update(WhatsappEnvio).where(WhatsappEnvio.id == envio_id).values(
        situacao=situacao, detalhe=detalhe[:200], wamid=wamid, atualizado_em=_texto(_agora())))
    db.commit()


def usados(db: Session, horas: int) -> int:
    corte = _texto(_agora() - timedelta(hours=horas))
    return db.query(WhatsappEnvio).filter(
        WhatsappEnvio.origem == "conector", WhatsappEnvio.criado_em > corte,
        WhatsappEnvio.situacao.in_(("enviando", "enviado", "incerto"))).count()


def _contato_ativo(db: Session, contato_id: int) -> WhatsappContato:
    contato = db.get(WhatsappContato, contato_id)
    if contato is None or not contato.ativo:
        raise ErroPedido("Este contato não está liberado. Só o fornecedor libera, na central.")
    return contato


def _enviar_registrado(db: Session, envio_id: int, mandar) -> str:
    """Chama a Meta e anota no que deu. `mandar` devolve (número da conversa, texto do histórico, tipo, wamid)."""
    try:
        wa_id, historico, tipo, wamid = mandar()
    except whatsapp.EnvioIncerto as erro:
        _anotar(db, envio_id, "incerto", str(erro))
        raise ErroPedido("Não deu para confirmar se a mensagem saiu. Confira em Conversas antes de repetir.") from None
    except whatsapp.ErroEnvio as erro:
        _anotar(db, envio_id, "falhou", motivo(erro))
        raise ErroPedido(motivo(erro)) from None
    except ErroPedido as erro:
        _anotar(db, envio_id, "falhou", str(erro))
        raise
    _anotar(db, envio_id, "enviado", wamid=wamid)
    try:
        whatsapp.gravar_saida(db, wa_id, historico, wamid, tipo)
        db.commit()
    except Exception as erro:                              # noqa: BLE001 - a mensagem já saiu; falta só o histórico
        db.rollback()
        log.error("Mensagem enviada sem entrar em Conversas (%s).", type(erro).__name__)
    return wamid


def _reservar_no_limite(db: Session, chave: str, contato_id: int, fechamento_id: int | None = None) -> int:
    ajuste = config(db)
    with _trava:                                           # conta e reserva sem outro pedido no meio
        if usados(db, 1) >= ajuste.limite_hora:
            raise ErroPedido("O limite de mensagens por hora foi atingido. Tente mais tarde.")
        if usados(db, 24) >= ajuste.limite_dia:
            raise ErroPedido("O limite de mensagens por dia foi atingido.")
        envio_id = _reservar(db, chave, "conector", contato_id, fechamento_id)
    if envio_id is None:
        raise ErroPedido("Esta mesma mensagem já foi mandada para esta pessoa há pouco. Não repeti.")
    return envio_id


def enviar_mensagem(db: Session, contato_id: int, texto: str, chave: str) -> dict:
    """Texto comum para um contato liberado, só dentro das 24 horas da última mensagem dele."""
    contato = _contato_ativo(db, contato_id)
    texto = texto.replace("\x00", "").strip()
    if not texto:
        raise ErroPedido("Escreva a mensagem.")
    if not janela_aberta(db, contato):
        raise ErroPedido(f"{contato.nome} não escreveu para o número comercial nas últimas 24 horas. Nesse caso o "
                         "WhatsApp só aceita um modelo aprovado, e o único que existe aqui é o do fechamento de caixa.")
    envio_id = _reservar_no_limite(db, chave, contato.id)
    destino = _wa_da_conversa(db, contato)
    _enviar_registrado(db, envio_id, lambda: (destino, texto, "text", whatsapp.enviar_texto(contato.wa_id, texto)))
    return {"enviada": True, "para": contato.nome, "numero": numero_curto(contato.wa_id)}


# ---------------------------------------------------------------- o fechamento
def valores_do_fechamento(db: Session, linha) -> dict:
    """Os seis campos do aviso, em texto. O dinheiro é o registrado nas vendas (sem o fundo de caixa), não o contado na
    gaveta; a maquininha é a soma do que não é dinheiro (débito, crédito, Pix); o sistema é a soma dos dois."""
    from backend import fechamentos
    from backend.main import Loja
    try:
        f = json.loads(linha.dados)
    except ValueError:
        f = {}
    f = f if isinstance(f, dict) else {}
    inteiro = fechamentos._int
    dinheiro = (inteiro(f.get("esperado_cent")) - inteiro(f.get("valor_inicial_cent"))
                - inteiro(f.get("suprimentos_cent")) + inteiro(f.get("sangrias_cent")))
    formas = [(str(x.get("tipo") or ""), inteiro(x.get("esperado_cent")))
              for x in f.get("formas") or [] if isinstance(x, dict)]
    if not formas:                                         # caixa antigo não manda a conferência por forma
        formas = [(x["tipo"], x["valor"]) for x in fechamentos._formas(fechamentos._vendas_do_turno(db, linha, f))]
    if not formas and dinheiro:
        raise ErroPedido("O caixa não mandou as formas de pagamento deste turno.")
    maquininha = sum(valor for tipo, valor in formas if tipo.strip().lower() != "dinheiro")
    loja = db.query(Loja.nome).filter(Loja.chave_loja == linha.chave_loja).first()
    try:
        horario = datetime.strptime(linha.fechado_em[:16], "%Y-%m-%d %H:%M").strftime("%d/%m às %H:%M")
    except ValueError:
        horario = linha.fechado_em[:16] or "não informado"

    def limpo(texto, limite: int) -> str:                  # a Meta recusa quebra de linha e espaços seguidos no campo
        return re.sub(r"\s+", " ", str(texto or "")).strip()[:limite] or "não informado"
    return {"loja": limpo(loja[0] if loja else linha.chave_loja, 60), "operador": limpo(linha.operador, 60),
            "horario": horario, "sistema": fechamentos._valor(dinheiro + maquininha),
            "dinheiro": fechamentos._valor(dinheiro), "maquininha": fechamentos._valor(maquininha)}


def lista_do_modelo(valores: dict) -> list[str]:
    return [valores[c] for c in ("loja", "operador", "horario", "sistema", "dinheiro", "maquininha")]


def texto_do_fechamento(valores: dict) -> str:
    texto = MODELO_TEXTO
    for n, valor in enumerate(lista_do_modelo(valores), start=1):
        texto = texto.replace("{{%d}}" % n, valor)
    return texto


def _mandar_fechamento(db: Session, contato: WhatsappContato, linha) -> tuple[str, str, str, str]:
    valores = valores_do_fechamento(db, linha)
    historico = f"Fechamento enviado: {valores['loja']}, turno {linha.turno_numero}, {valores['horario']}."
    destino = _wa_da_conversa(db, contato)
    if janela_aberta(db, contato):
        try:
            return destino, historico, "text", whatsapp.enviar_texto(contato.wa_id, texto_do_fechamento(valores))
        except whatsapp.ForaDaJanela:
            pass                                           # fechou neste instante: vai pelo modelo
    return destino, historico, "template", whatsapp.enviar_modelo(
        contato.wa_id, MODELO_NOME, MODELO_IDIOMA, lista_do_modelo(valores))


def enviar_ultimo_fechamento(db: Session, contato_id: int, loja: str | None, repetir: bool) -> dict:
    """O fechamento mais novo de uma loja do contato, a pedido. Não repete o que já saiu, a menos que peçam."""
    from backend.fechamentos import PainelFechamento
    contato = _contato_ativo(db, contato_id)
    lojas = lojas_do(contato)
    if loja is not None and loja not in lojas:
        raise ErroPedido("Este contato não recebe o fechamento desta loja. Só o fornecedor muda isso, na central.")
    if not lojas:
        raise ErroPedido("Este contato não recebe o fechamento de nenhuma loja.")
    linha = (db.query(PainelFechamento).filter(PainelFechamento.chave_loja.in_([loja] if loja else lojas))
             .order_by(PainelFechamento.fechado_em.desc(), PainelFechamento.id.desc()).first())
    if linha is None:
        raise ErroPedido("Ainda não há fechamento desta loja na nuvem.")
    anterior = db.query(WhatsappEnvio).filter(
        WhatsappEnvio.fechamento_id == linha.id, WhatsappEnvio.contato_id == contato.id,
        WhatsappEnvio.situacao.in_(("enviando", "pendente", "enviado", "incerto"))).first()
    if anterior is not None and not repetir:
        raise ErroPedido(f"Este fechamento já foi mandado para {contato.nome}. Para mandar de novo, peça para repetir.")
    chave = f"pedido:{linha.id}:{contato.id}:{_agora().strftime('%Y%m%d%H%M')}"
    envio_id = _reservar_no_limite(db, chave, contato.id, linha.id)
    _enviar_registrado(db, envio_id, lambda: _mandar_fechamento(db, contato, linha))
    return {"enviado": True, "para": contato.nome, "numero": numero_curto(contato.wa_id), "loja": linha.chave_loja,
            "turno": linha.turno_numero, "fechado_em": linha.fechado_em}


def _a_mandar(db: Session) -> list[tuple[int, int, int | None]]:
    """(fechamento, contato, envio a repetir ou None) do que ainda falta sair pelo aviso automático."""
    from backend.fechamentos import PainelFechamento as P
    if not _fechamento_ligado(db):
        return []
    ajuste = config(db)
    contatos = [c for c in db.query(WhatsappContato).filter(WhatsappContato.ativo.is_(True), WhatsappContato.lojas != "")]
    if not ajuste.fechamento_ligado or not contatos:
        return []
    corte = _texto(_agora() - timedelta(hours=JANELA_FECHAMENTO_H))
    lojas = sorted({loja for c in contatos for loja in lojas_do(c)})
    fechados = db.query(P.id, P.chave_loja, P.recebido_em).filter(
        P.chave_loja.in_(lojas), P.fechado_em >= corte,
        P.recebido_em >= max(corte, ajuste.fechamento_desde)).order_by(P.id).all()
    if not fechados:
        return []
    feitos = {(e.fechamento_id, e.contato_id): e for e in db.query(WhatsappEnvio).filter(
        WhatsappEnvio.origem == "fechamento", WhatsappEnvio.fechamento_id.in_([f[0] for f in fechados]))}
    falta = []
    for id_, loja, recebido_em in fechados:
        for contato in contatos:
            if loja not in lojas_do(contato) or recebido_em < contato.fechamentos_desde:
                continue
            envio = feitos.get((id_, contato.id))
            if envio is None:
                falta.append((id_, contato.id, None))
            elif envio.situacao == "pendente":
                falta.append((id_, contato.id, envio.id))
    return falta


def ha_fechamentos(db: Session) -> bool:
    """Erro aqui não pode segurar o e-mail do fechamento, que usa a mesma tarefa."""
    try:
        return bool(_a_mandar(db))
    except Exception as erro:                              # noqa: BLE001
        db.rollback()
        log.error("Não consegui ver os fechamentos a mandar por WhatsApp (%s).", type(erro).__name__)
        return False


def enviar_fechamentos(db: Session) -> dict:
    """Manda os fechamentos que faltam. Recusa da Meta tenta de novo, com intervalo; resposta incerta não repete."""
    from backend.fechamentos import PainelFechamento
    agora = _agora()
    db.execute(update(WhatsappEnvio).where(
        WhatsappEnvio.situacao == "enviando", WhatsappEnvio.atualizado_em <= _texto(agora - timedelta(seconds=PARADO_SEG)),
    ).values(situacao="incerto", detalhe="A nuvem reiniciou no meio deste envio."))
    db.commit()
    resultado = {"enviados": 0, "falhas": 0}
    for fechamento_id, contato_id, envio_id in _a_mandar(db)[:POR_VEZ]:
        if envio_id is None:
            envio_id = _reservar(db, f"auto:{fechamento_id}:{contato_id}", "fechamento", contato_id, fechamento_id)
            if envio_id is None:
                continue                                   # outro processo pegou este
        else:
            de_novo = _texto(agora - timedelta(seconds=TENTAR_DE_NOVO_SEG))
            reservado = db.execute(update(WhatsappEnvio).where(
                WhatsappEnvio.id == envio_id, WhatsappEnvio.situacao == "pendente", WhatsappEnvio.atualizado_em <= de_novo,
            ).values(situacao="enviando", tentativas=WhatsappEnvio.tentativas + 1, atualizado_em=_texto(agora))).rowcount
            db.commit()
            if reservado != 1:
                continue
        contato, linha = db.get(WhatsappContato, contato_id), db.get(PainelFechamento, fechamento_id)
        try:
            _enviar_registrado(db, envio_id, lambda c=contato, f=linha: _mandar_fechamento(db, c, f))
            resultado["enviados"] += 1
        except ErroPedido:
            resultado["falhas"] += 1
            db.execute(update(WhatsappEnvio).where(
                WhatsappEnvio.id == envio_id, WhatsappEnvio.situacao == "falhou",
                WhatsappEnvio.tentativas < MAX_TENTATIVAS).values(situacao="pendente"))
            db.commit()
        except Exception as erro:                          # noqa: BLE001 - um fechamento com problema não para os outros
            db.rollback()
            resultado["falhas"] += 1
            log.error("Fechamento %s não saiu por WhatsApp (%s).", fechamento_id, type(erro).__name__)
            _anotar(db, envio_id, "falhou", "Erro ao montar o aviso.")
    return resultado


def ultimos(db: Session, limite: int = 20) -> list[dict]:
    """Os envios mais novos, com o que a Meta disse depois (entregue, lida ou por que não entregou)."""
    linhas = db.query(WhatsappEnvio).order_by(WhatsappEnvio.id.desc()).limit(limite).all()
    nomes = {c.id: c.nome for c in db.query(WhatsappContato)}
    S, ordem = whatsapp.WhatsappStatus, whatsapp._STATUS
    depois: dict[str, object] = {}
    wamids = [e.wamid for e in linhas if e.wamid]
    for s in db.query(S).filter(S.wamid.in_(wamids)) if wamids else []:
        atual = depois.get(s.wamid)
        if atual is None or ordem.get(s.status, 0) > ordem.get(atual.status, 0):
            depois[s.wamid] = s
    saida = []
    for e in linhas:
        meta = depois.get(e.wamid)
        saida.append({"em": e.criado_em, "para": nomes.get(e.contato_id, "contato apagado"), "origem": e.origem,
                      "situacao": e.situacao, "detalhe": e.detalhe or (meta.erro if meta else ""),
                      "entrega": meta.status if meta else ""})
    return saida
