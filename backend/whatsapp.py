"""Webhook do WhatsApp Business (Cloud API da Meta) e a tela Conversas do painel.

O webhook grava. A resposta no WhatsApp sai apenas quando o fornecedor clica Enviar
na central (/central/). O painel das lojas (/painel/) não mostra essa tela.

Se WHATSAPP_NOTIFY_URL e WHATSAPP_NOTIFY_TOKEN estiverem as duas preenchidas, cada
mensagem nova de cliente dispara um POST curto para essa URL, em outra thread.
O corpo não leva texto, telefone nem nome. Status de entrega/leitura e mensagem
repetida não avisam. Faltando uma das duas, não faz nada.

Variáveis (nada disso vai para o git):
- WHATSAPP_WEBHOOK_VERIFY_TOKEN: o hub.verify_token da verificação.
- WHATSAPP_APP_SECRET: App Secret, HMAC-SHA256 do corpo bruto (cabeçalho X-Hub-Signature-256).
  Sem ela, o POST é aceito e o log avisa.
- WHATSAPP_INBOX_TOKEN: Bearer de GET /v1/whatsapp/mensagens. Sem ela, a listagem responde 401.
- WHATSAPP_PHONE_NUMBER_ID e WHATSAPP_ACCESS_TOKEN: envio pela central.
- WHATSAPP_NOTIFY_URL e WHATSAPP_NOTIFY_TOKEN: aviso opcional para um assistente.
  As duas juntas. O POST leva só evento, quantidade e hora.

WHATSAPP_API_URL e WHATSAPP_API_TOKEN são de outro fluxo (o bot que a cobrança usa para enviar).
Não servem aqui.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

from fastapi import APIRouter, Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import Response
from sqlalchemy import Column, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects.postgresql import insert as inserir_postgres
from sqlalchemy.dialects.sqlite import insert as inserir_sqlite
from sqlalchemy.orm import Session

from backend.database import Base, engine, get_db

log = logging.getLogger("pdv.nuvem.whatsapp")

LIMITE_CORPO = 1_000_000
LIMITE_TEXTO = 4000
LIMITE_PAYLOAD = 200_000
LIMITE_LISTA = 200
_DESAFIO = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_WAMID = re.compile(r"^[A-Za-z0-9+/=._-]{8,512}$")
_MEDIA = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
_TIPO = re.compile(r"[a-z0-9_]{1,40}")
_MIDIA = {"image", "video", "audio", "document", "sticker"}
_STATUS = {"sent": 1, "delivered": 2, "read": 3, "failed": 4}
_JANELA = timedelta(hours=24)
_GRAPH = "https://graph.facebook.com/v21.0/"
_INTERVALO_AVISO_S = 5.0
_TIMEOUT_AVISO_S = 5
_trava_aviso = threading.Lock()
_ultimo_aviso_em: float | None = None
_thread_aviso: threading.Thread | None = None
MSG_JANELA = ("Passou da janela de 24 horas desde a última mensagem desta pessoa. "
              "Nesse período o WhatsApp só aceita um modelo (template), e este painel não envia modelo.")
MSG_ENVIO = "O envio pelo WhatsApp não está configurado na nuvem."


class WhatsappMensagem(Base):
    """Uma mensagem recebida. wamid é o id da Meta: o mesmo POST de novo não cria outra linha."""
    __tablename__ = "whatsapp_mensagens"
    id = Column(Integer, primary_key=True)
    wamid = Column(String(512), unique=True, nullable=False)
    wa_id = Column(String(20), nullable=False, index=True)
    nome = Column(String(120), nullable=False, default="")
    tipo = Column(String(40), nullable=False, default="")
    texto = Column(Text, nullable=False, default="")
    media_id = Column(String(128), nullable=False, default="")
    timestamp_wa = Column(String(13), nullable=False, default="")
    ocorrido_em = Column(String(19), nullable=False, index=True)
    recebido_em = Column(String(19), nullable=False)
    payload = Column(Text, nullable=False, default="{}")
    status = Column(String(20), nullable=False, default="")
    status_em = Column(String(19), nullable=False, default="")
    status_erro = Column(String(200), nullable=False, default="")
    sentido = Column(String(10), nullable=False, default="entrada")   # entrada | saida
    lida = Column(Integer, nullable=False, default=0)


class WhatsappStatus(Base):
    """Histórico de sent/delivered/read/failed. Uma linha por wamid e status."""
    __tablename__ = "whatsapp_status"
    __table_args__ = (UniqueConstraint("wamid", "status", name="uq_whatsapp_status"),)
    id = Column(Integer, primary_key=True)
    wamid = Column(String(512), nullable=False, index=True)
    status = Column(String(20), nullable=False)
    ocorrido_em = Column(String(19), nullable=False, default="")
    destinatario = Column(String(20), nullable=False, default="")
    erro = Column(String(200), nullable=False, default="")
    payload = Column(Text, nullable=False, default="{}")


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _limpo(valor, limite: int, uma_linha: bool = False) -> str:
    texto = str(valor or "").replace("\x00", "")
    if uma_linha:
        texto = re.sub(r"\s+", " ", texto).strip()
    return texto[:limite]


def _igual(recebido: str, esperado: str) -> bool:
    """Compara o resumo dos dois textos. O tamanho do segredo não decide o resultado no meio da comparação."""
    resumo_recebido = hashlib.sha256(recebido.encode("utf-8")).digest()
    resumo_esperado = hashlib.sha256((esperado or "").encode("utf-8")).digest()
    return bool(esperado) and hmac.compare_digest(resumo_recebido, resumo_esperado)


def _bearer(authorization: str | None) -> str:
    if not authorization:
        return ""
    esquema, _, resto = authorization.partition(" ")
    if esquema.lower() != "bearer":
        return ""
    return resto.strip()


def inbox_autorizado(authorization: str | None) -> bool:
    esperado = os.environ.get("WHATSAPP_INBOX_TOKEN", "").strip()
    return _igual(_bearer(authorization), esperado)


def assinatura_confere(corpo: bytes, cabecalho: str | None) -> bool:
    """HMAC-SHA256 do corpo bruto. Sem WHATSAPP_APP_SECRET, aceita e avisa (não grava o corpo no log)."""
    segredo = os.environ.get("WHATSAPP_APP_SECRET", "").strip()
    if not segredo:
        log.warning("WHATSAPP_APP_SECRET não definido; webhook do WhatsApp aceito sem assinatura.")
        return True
    digest = hmac.new(segredo.encode("utf-8"), corpo, hashlib.sha256).hexdigest()
    recebido = (cabecalho or "").strip()
    combinou = re.fullmatch(r"sha256=([0-9a-fA-F]{64})", recebido)
    candidato = combinou.group(1).lower() if combinou else ("0" * 64)
    ok = hmac.compare_digest(candidato, digest)
    return combinou is not None and ok


def verificacao_aceita(modo: str | None, token: str | None, desafio: str | None) -> str | None:
    esperado = os.environ.get("WHATSAPP_WEBHOOK_VERIFY_TOKEN", "").strip()
    if not _igual(token or "", esperado):
        return None
    if modo != "subscribe" or not desafio or not _DESAFIO.fullmatch(desafio):
        return None
    return desafio


def _json(valor) -> str:
    try:
        texto = json.dumps(valor, ensure_ascii=False, separators=(",", ":"))
    except (TypeError, ValueError):
        return "{}"
    if len(texto) > LIMITE_PAYLOAD:
        return '{"cortado":true}'
    return texto


def _wa(valor) -> str:
    digitos = re.sub(r"\D", "", str(valor or ""))
    if 8 <= len(digitos) <= 20:
        return digitos
    return ""


def _wamid(valor) -> str:
    texto = str(valor or "").strip()
    if not _WAMID.fullmatch(texto):
        if len(texto) > 512:
            log.warning("Mensagem do WhatsApp ignorada: identificador com %s caracteres.", len(texto))
        return ""
    return texto


def _tipo(valor) -> str:
    texto = str(valor or "")[:40]
    if _TIPO.fullmatch(texto):
        return texto
    return "desconhecido"


def _quando(timestamp) -> tuple[str, str]:
    """(unix em texto, ISO local). Timestamp ausente ou inválido usa a hora de agora no ISO."""
    bruto = str(timestamp or "").strip()
    agora = _agora()
    if not re.fullmatch(r"\d{9,13}", bruto):
        return "", agora
    instante = int(bruto)
    if instante > 10**11:
        instante //= 1000
    try:
        quando = datetime.fromtimestamp(instante).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return bruto[:13], agora
    return bruto[:13], quando


def _texto_da_mensagem(msg: dict, tipo: str) -> str:
    if tipo == "text" and isinstance(msg.get("text"), dict):
        return _limpo(msg["text"].get("body"), LIMITE_TEXTO)
    if tipo == "button" and isinstance(msg.get("button"), dict):
        return _limpo(msg["button"].get("text"), LIMITE_TEXTO)
    if tipo == "interactive" and isinstance(msg.get("interactive"), dict):
        inter = msg["interactive"]
        for chave in ("button_reply", "list_reply"):
            item = inter.get(chave)
            if isinstance(item, dict) and item.get("title"):
                return _limpo(item.get("title"), LIMITE_TEXTO)
    if tipo == "reaction" and isinstance(msg.get("reaction"), dict):
        return _limpo(msg["reaction"].get("emoji"), 32)
    if tipo == "location" and isinstance(msg.get("location"), dict):
        local = msg["location"]
        return _limpo(local.get("name") or local.get("address"), LIMITE_TEXTO)
    bloco = msg.get(tipo)
    if isinstance(bloco, dict):
        return _limpo(bloco.get("caption"), LIMITE_TEXTO)
    return ""


def _media(msg: dict, tipo: str) -> str:
    if tipo not in _MIDIA or not isinstance(msg.get(tipo), dict):
        return ""
    bruto = str(msg[tipo].get("id") or "")
    return bruto if _MEDIA.fullmatch(bruto) else ""


def _nomes(contatos) -> dict[str, str]:
    nomes: dict[str, str] = {}
    if not isinstance(contatos, list):
        return nomes
    for contato in contatos:
        if not isinstance(contato, dict):
            continue
        wa = _wa(contato.get("wa_id"))
        perfil = contato.get("profile") if isinstance(contato.get("profile"), dict) else {}
        nome = _limpo(perfil.get("name"), 120, uma_linha=True)
        if wa and nome:
            nomes[wa] = nome
    return nomes


def _mensagem(msg, nomes: dict[str, str]) -> dict | None:
    if not isinstance(msg, dict):
        return None
    wamid = _wamid(msg.get("id"))
    wa_id = _wa(msg.get("from"))
    if not wamid or not wa_id:
        return None
    tipo = _tipo(msg.get("type"))
    timestamp_wa, ocorrido_em = _quando(msg.get("timestamp"))
    return {
        "wamid": wamid,
        "wa_id": wa_id,
        "nome": nomes.get(wa_id, ""),
        "tipo": tipo,
        "texto": _texto_da_mensagem(msg, tipo),
        "media_id": _media(msg, tipo),
        "timestamp_wa": timestamp_wa,
        "ocorrido_em": ocorrido_em,
        "payload": _json(msg),
    }


def _erro_status(item: dict) -> str:
    erros = item.get("errors")
    if not isinstance(erros, list) or not erros or not isinstance(erros[0], dict):
        return ""
    primeiro = erros[0]
    return _limpo(f"{primeiro.get('code') or ''} {primeiro.get('title') or ''}".strip(), 200, uma_linha=True)


def _status(item) -> dict | None:
    if not isinstance(item, dict):
        return None
    wamid = _wamid(item.get("id"))
    status = str(item.get("status") or "")
    if not wamid or status not in _STATUS:
        return None
    _, ocorrido_em = _quando(item.get("timestamp"))
    return {
        "wamid": wamid,
        "status": status,
        "ocorrido_em": ocorrido_em,
        "destinatario": _wa(item.get("recipient_id")),
        "erro": _erro_status(item),
        "payload": _json(item),
    }


def extrair(dados: dict) -> tuple[list[dict], list[dict]]:
    """Mensagens e status de um corpo já decodificado. No máximo 100 de cada."""
    mensagens: list[dict] = []
    statuses: list[dict] = []
    entradas = dados.get("entry")
    if not isinstance(entradas, list):
        return mensagens, statuses
    for entrada in entradas:
        if not isinstance(entrada, dict):
            continue
        changes = entrada.get("changes")
        if not isinstance(changes, list):
            continue
        for change in changes:
            if not isinstance(change, dict):
                continue
            valor = change.get("value")
            if not isinstance(valor, dict):
                continue
            nomes = _nomes(valor.get("contacts"))
            brutas = valor.get("messages")
            if isinstance(brutas, list):
                for msg in brutas:
                    item = _mensagem(msg, nomes)
                    if item is not None:
                        mensagens.append(item)
            brutos = valor.get("statuses")
            if isinstance(brutos, list):
                for st in brutos:
                    item = _status(st)
                    if item is not None:
                        statuses.append(item)
    if len(mensagens) > 100 or len(statuses) > 100:
        log.warning("Webhook do WhatsApp com %s mensagens e %s status; gravando até 100 de cada.",
                    len(mensagens), len(statuses))
    return mensagens[:100], statuses[:100]


def _inserir(db: Session):
    return inserir_sqlite if db.get_bind().dialect.name == "sqlite" else inserir_postgres


def _espelhar_status(db: Session, wamid: str) -> None:
    """A coluna da mensagem acompanha o status mais novo. O histórico fica em whatsapp_status."""
    linha = db.query(WhatsappMensagem).filter_by(wamid=wamid).first()
    if linha is None:
        return
    melhor = None
    chave = None
    for evento in db.query(WhatsappStatus).filter_by(wamid=wamid):
        atual = (evento.ocorrido_em, _STATUS.get(evento.status, 0))
        if chave is None or atual > chave:
            melhor = evento
            chave = atual
    if melhor is None:
        return
    linha.status = melhor.status
    linha.status_em = melhor.ocorrido_em
    linha.status_erro = melhor.erro


def gravar(db: Session, dados: dict) -> int:
    """Grava mensagens (idempotente por wamid) e status. Devolve quantas mensagens novas entrou.

    Status e wamid repetido não contam. Não envia nada.
    """
    if dados.get("object") not in (None, "whatsapp_business_account"):
        return 0
    mensagens, statuses = extrair(dados)
    recebido_em = _agora()
    inserir = _inserir(db)
    novas = 0
    for item in mensagens:
        comando = inserir(WhatsappMensagem).values(
            wamid=item["wamid"], wa_id=item["wa_id"], nome=item["nome"], tipo=item["tipo"],
            texto=item["texto"], media_id=item["media_id"], timestamp_wa=item["timestamp_wa"],
            ocorrido_em=item["ocorrido_em"], recebido_em=recebido_em, payload=item["payload"],
            status="", status_em="", status_erro="", sentido="entrada", lida=0,
        ).on_conflict_do_nothing(index_elements=["wamid"]).returning(WhatsappMensagem.wamid)
        linha = db.execute(comando).first()
        if linha is not None and linha[0]:
            novas += 1
        _espelhar_status(db, item["wamid"])
    for item in statuses:
        comando = inserir(WhatsappStatus)
        db.execute(comando.values(
            wamid=item["wamid"], status=item["status"], ocorrido_em=item["ocorrido_em"],
            destinatario=item["destinatario"], erro=item["erro"], payload=item["payload"],
        ).on_conflict_do_update(
            index_elements=["wamid", "status"],
            set_={"ocorrido_em": comando.excluded.ocorrido_em, "destinatario": comando.excluded.destinatario,
                  "erro": comando.excluded.erro, "payload": comando.excluded.payload},
            where=WhatsappStatus.ocorrido_em < comando.excluded.ocorrido_em))
        _espelhar_status(db, item["wamid"])
    return novas


class _AvisoSemRedirecionamento(urllib.request.HTTPRedirectHandler):
    """O Bearer do aviso não segue para outro endereço."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise OSError("redirecionamento recusado")


def _config_aviso() -> tuple[str, str] | None:
    """URL e token, ou None se faltar um dos dois ou se a URL não for http(s)."""
    url = os.environ.get("WHATSAPP_NOTIFY_URL", "").strip()
    token = os.environ.get("WHATSAPP_NOTIFY_TOKEN", "").strip()
    if not url or not token:
        return None
    if not url.lower().startswith(("http://", "https://")) or any(c in "\r\n\x00" for c in url + token):
        log.error("Aviso de WhatsApp ignorado: URL ou token inválido.")
        return None
    return url, token


def _pode_avisar() -> bool:
    """No máximo um aviso a cada 5 segundos neste processo. O primeiro sempre passa."""
    global _ultimo_aviso_em
    agora = time.monotonic()
    with _trava_aviso:
        if _ultimo_aviso_em is not None and agora - _ultimo_aviso_em < _INTERVALO_AVISO_S:
            return False
        _ultimo_aviso_em = agora
        return True


def _corpo_aviso(quantidade: int, recebido_em: str) -> bytes:
    return json.dumps({
        "evento": "whatsapp_mensagem",
        "quantidade": quantidade,
        "recebido_em": recebido_em,
    }, ensure_ascii=False).encode("utf-8")


def _abrir_aviso(pedido: urllib.request.Request):
    return urllib.request.build_opener(_AvisoSemRedirecionamento).open(pedido, timeout=_TIMEOUT_AVISO_S)


def _enviar_aviso(url: str, token: str, quantidade: int, recebido_em: str) -> None:
    pedido = urllib.request.Request(
        url, data=_corpo_aviso(quantidade, recebido_em), method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with _abrir_aviso(pedido) as resposta:
            resposta.read(65536)
    except Exception as erro:
        if isinstance(erro, urllib.error.HTTPError):
            erro.close()
        log.error("Falha ao avisar mensagem nova do WhatsApp (%s).", type(erro).__name__)


def _iniciar_thread(alvo, args) -> None:
    global _thread_aviso
    _thread_aviso = threading.Thread(target=alvo, args=args, name="whatsapp-aviso", daemon=True)
    _thread_aviso.start()


def avisar_mensagens_novas(quantidade: int) -> None:
    """POST em segundo plano. Sem as duas variáveis, ou dentro da janela de 5 segundos, não faz nada."""
    if quantidade < 1:
        return
    config = _config_aviso()
    if config is None or not _pode_avisar():
        return
    url, token = config
    recebido_em = datetime.now().astimezone().isoformat(timespec="seconds")
    _iniciar_thread(_enviar_aviso, (url, token, quantidade, recebido_em))


def _normalizar_desde(valor: str | None) -> str | None:
    if valor is None or valor == "":
        return None
    texto = valor.strip().replace("T", " ")
    if texto.endswith("Z"):
        texto = texto[:-1]
    if "+" in texto:
        texto = texto.split("+", 1)[0].strip()
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}( \d{2}:\d{2}(:\d{2})?)?", texto):
        raise HTTPException(status_code=422, detail="desde deve ser uma data ISO (AAAA-MM-DD ou AAAA-MM-DD HH:MM:SS).")
    try:
        if len(texto) == 10:
            datetime.strptime(texto, "%Y-%m-%d")
        elif len(texto) == 16:
            datetime.strptime(texto, "%Y-%m-%d %H:%M")
            texto += ":00"
        else:
            datetime.strptime(texto, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise HTTPException(status_code=422, detail="desde deve ser uma data ISO (AAAA-MM-DD ou AAAA-MM-DD HH:MM:SS).") from None
    return texto


def _publico(linha: WhatsappMensagem) -> dict:
    return {
        "wamid": linha.wamid,
        "de": linha.wa_id,
        "nome": linha.nome,
        "tipo": linha.tipo,
        "texto": linha.texto,
        "media_id": linha.media_id or None,
        "timestamp": linha.ocorrido_em,
        "timestamp_wa": linha.timestamp_wa,
        "recebido_em": linha.recebido_em,
        "status": linha.status,
        "status_em": linha.status_em,
        "erro": linha.status_erro,
    }


class ErroEnvio(Exception):
    """Falha ao falar com a API da Meta. A mensagem é segura para mostrar no painel. `codigo` é o da Meta (0 = sem)."""

    def __init__(self, mensagem: str, codigo: int = 0):
        super().__init__(mensagem)
        self.codigo = codigo


class ForaDaJanela(ErroEnvio):
    pass


class EnvioIncerto(ErroEnvio):
    """A Meta não respondeu ou não confirmou: a mensagem pode ter saído. Quem repete sozinho não repete esta."""


class _SemRedirecionamento(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ErroEnvio("A API do WhatsApp redirecionou a chamada. Nada foi enviado.")


def _abrir_meta(requisicao: urllib.request.Request):
    return urllib.request.build_opener(_SemRedirecionamento).open(requisicao, timeout=20)


def _config_envio() -> tuple[str, str]:
    numero = os.environ.get("WHATSAPP_PHONE_NUMBER_ID", "").strip()
    token = os.environ.get("WHATSAPP_ACCESS_TOKEN", "").strip()
    if not token or not re.fullmatch(r"\d{5,25}", numero):
        raise ErroEnvio(MSG_ENVIO)
    return numero, token


def enviar_texto(wa_id: str, texto: str) -> str:
    """Manda um texto. Devolve o wamid. Só chega em quem escreveu nas últimas 24 horas."""
    return _enviar(wa_id, "text", {"preview_url": False, "body": texto})


def enviar_modelo(wa_id: str, nome: str, idioma: str, valores: list[str]) -> str:
    """Manda um modelo aprovado pela Meta, com os valores de {{1}}, {{2}}... na ordem. Devolve o wamid."""
    return _enviar(wa_id, "template", {
        "name": nome, "language": {"code": idioma},
        "components": [{"type": "body", "parameters": [{"type": "text", "text": v} for v in valores]}]})


def _enviar(wa_id: str, tipo: str, conteudo: dict) -> str:
    numero, token = _config_envio()
    corpo = json.dumps({
        "messaging_product": "whatsapp",
        "recipient_type": "individual",
        "to": wa_id,
        "type": tipo,
        tipo: conteudo,
    }, ensure_ascii=False).encode("utf-8")
    pedido = urllib.request.Request(
        _GRAPH + numero + "/messages", data=corpo, method="POST",
        headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
    try:
        with _abrir_meta(pedido) as resposta:
            bruto = resposta.read()
    except ForaDaJanela:
        raise
    except ErroEnvio:
        raise
    except urllib.error.HTTPError as erro:
        codigo = 0
        try:
            dados = json.loads(erro.read().decode("utf-8", "replace"))
            bloco = dados.get("error") if isinstance(dados, dict) else None
            if isinstance(bloco, dict):
                codigo = int(bloco.get("code") or 0)
        except (ValueError, TypeError, AttributeError):
            codigo = 0
        if codigo == 131047:
            raise ForaDaJanela(MSG_JANELA, codigo) from None
        log.error("WhatsApp recusou o envio (HTTP %s, código %s).", erro.code, codigo)
        raise ErroEnvio("O WhatsApp recusou a mensagem. Nada foi gravado como enviada.", codigo) from None
    except (urllib.error.URLError, TimeoutError, OSError):
        log.error("Não foi possível falar com a API do WhatsApp.")
        raise EnvioIncerto("Não consegui falar com o WhatsApp. Tente de novo.") from None
    try:
        dados = json.loads(bruto)
        wamid = str(dados["messages"][0]["id"])
    except (ValueError, KeyError, IndexError, TypeError):
        raise EnvioIncerto("O WhatsApp não confirmou a mensagem. Confira no celular antes de enviar de novo.") from None
    if not _wamid(wamid):
        raise EnvioIncerto("O WhatsApp não confirmou a mensagem. Confira no celular antes de enviar de novo.")
    return wamid


def dentro_da_janela(db: Session, wa_id: str) -> bool:
    ultima = (db.query(WhatsappMensagem)
              .filter(WhatsappMensagem.wa_id == wa_id, WhatsappMensagem.sentido == "entrada")
              .order_by(WhatsappMensagem.ocorrido_em.desc(), WhatsappMensagem.id.desc()).first())
    if ultima is None or not ultima.ocorrido_em:
        return False
    try:
        quando = datetime.strptime(ultima.ocorrido_em, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return datetime.now() - quando <= _JANELA


def _nome_da_conversa(db: Session, wa_id: str) -> str:
    linha = (db.query(WhatsappMensagem.nome).filter(WhatsappMensagem.wa_id == wa_id, WhatsappMensagem.nome != "")
             .order_by(WhatsappMensagem.id.desc()).first())
    return linha[0] if linha else ""


def listar_conversas(db: Session) -> list[dict]:
    ultimos = dict(db.query(WhatsappMensagem.wa_id, func.max(WhatsappMensagem.id))
                   .group_by(WhatsappMensagem.wa_id).all())
    if not ultimos:
        return []
    por_id = {m.id: m for m in db.query(WhatsappMensagem).filter(WhatsappMensagem.id.in_(list(ultimos.values())))}
    nao_lidas = dict(db.query(WhatsappMensagem.wa_id, func.count())
                     .filter(WhatsappMensagem.sentido == "entrada", WhatsappMensagem.lida == 0)
                     .group_by(WhatsappMensagem.wa_id).all())
    itens = []
    for wa, ultimo_id in ultimos.items():
        msg = por_id.get(ultimo_id)
        if msg is None:
            continue
        itens.append({
            "de": wa,
            "nome": _nome_da_conversa(db, wa) or msg.nome or wa,
            "texto": msg.texto,
            "tipo": msg.tipo,
            "sentido": msg.sentido,
            "timestamp": msg.ocorrido_em,
            "nao_lidas": int(nao_lidas.get(wa) or 0),
        })
    itens.sort(key=lambda item: (item["timestamp"], item["de"]), reverse=True)
    return itens


def abrir_conversa(db: Session, wa_id: str) -> list[dict]:
    """Marca as recebidas como lidas e devolve o histórico, da mais antiga para a mais nova."""
    (db.query(WhatsappMensagem)
     .filter(WhatsappMensagem.wa_id == wa_id, WhatsappMensagem.sentido == "entrada", WhatsappMensagem.lida == 0)
     .update({WhatsappMensagem.lida: 1}, synchronize_session=False))
    linhas = (db.query(WhatsappMensagem).filter(WhatsappMensagem.wa_id == wa_id)
              .order_by(WhatsappMensagem.ocorrido_em.desc(), WhatsappMensagem.id.desc()).limit(200).all())
    linhas.reverse()
    return [{
        "wamid": m.wamid, "sentido": m.sentido, "texto": m.texto, "tipo": m.tipo,
        "media_id": m.media_id or None, "timestamp": m.ocorrido_em, "status": m.status,
        "erro": m.status_erro, "nome": m.nome,
    } for m in linhas]


def gravar_saida(db: Session, wa_id: str, texto: str, wamid: str, tipo: str = "text") -> None:
    agora = _agora()
    db.add(WhatsappMensagem(
        wamid=wamid, wa_id=wa_id, nome=_nome_da_conversa(db, wa_id), tipo=tipo, texto=texto,
        media_id="", timestamp_wa="", ocorrido_em=agora, recebido_em=agora, payload="{}",
        status="sent", status_em=agora, status_erro="", sentido="saida", lida=1))


def instalar(app: FastAPI) -> None:
    """Tabela nova: create_all cria whatsapp_mensagens e whatsapp_status. Não altera tabela que já existia."""
    Base.metadata.create_all(bind=engine)
    router = APIRouter()

    @router.get("/v1/whatsapp/webhook")
    def verificar(
        modo: str | None = Query(default=None, alias="hub.mode"),
        token: str | None = Query(default=None, alias="hub.verify_token"),
        desafio: str | None = Query(default=None, alias="hub.challenge"),
    ):
        aceito = verificacao_aceita(modo, token, desafio)
        if aceito is None:
            raise HTTPException(status_code=403, detail="Verificação recusada.")
        return Response(content=aceito, media_type="text/plain")

    @router.post("/v1/whatsapp/webhook")
    async def receber(request: Request, db: Session = Depends(get_db)):
        declarado = request.headers.get("content-length") or ""
        if declarado.isdigit() and int(declarado) > LIMITE_CORPO:
            raise HTTPException(status_code=413, detail="Corpo grande demais.")
        corpo = await request.body()
        if len(corpo) > LIMITE_CORPO:
            raise HTTPException(status_code=413, detail="Corpo grande demais.")
        if not assinatura_confere(corpo, request.headers.get("x-hub-signature-256")):
            raise HTTPException(status_code=403, detail="Assinatura inválida.")
        try:
            dados = json.loads(corpo) if corpo else {}
        except (ValueError, UnicodeError):
            log.warning("Webhook do WhatsApp com corpo que não é JSON.")
            return {"ok": True}
        if not isinstance(dados, dict):
            return {"ok": True}
        try:
            novas = gravar(db, dados)
            db.commit()
        except Exception as erro:
            db.rollback()
            log.error("Falha ao gravar o webhook do WhatsApp (%s).", type(erro).__name__)
            raise HTTPException(status_code=500, detail="Não foi possível gravar.") from None
        try:
            avisar_mensagens_novas(novas)
        except Exception as erro:
            log.error("Falha ao avisar mensagem nova do WhatsApp (%s).", type(erro).__name__)
        return {"ok": True}

    @router.get("/v1/whatsapp/mensagens")
    def listar(
        desde: str | None = Query(default=None),
        limite: int = Query(default=50),
        authorization: str | None = Header(default=None),
        db: Session = Depends(get_db),
    ):
        if not inbox_autorizado(authorization):
            raise HTTPException(status_code=401, detail="Não autorizado.")
        inicio = _normalizar_desde(desde)
        teto = 50 if isinstance(limite, bool) else int(limite)
        if teto < 1:
            teto = 1
        elif teto > LIMITE_LISTA:
            teto = LIMITE_LISTA
        consulta = db.query(WhatsappMensagem).filter(WhatsappMensagem.sentido == "entrada")
        if inicio:
            consulta = consulta.filter(WhatsappMensagem.ocorrido_em >= inicio)
        linhas = (consulta.order_by(WhatsappMensagem.ocorrido_em.desc(), WhatsappMensagem.id.desc()).limit(teto))
        return {"mensagens": [_publico(linha) for linha in linhas]}

    app.include_router(router)


def instalar_central(app: FastAPI, sessao) -> None:
    """Conversas na central do fornecedor. A sessão e o CSRF são os que /central já usa."""
    router = APIRouter()

    @router.get("/v1/fornecedor/whatsapp/conversas")
    def conversas(_linha=Depends(sessao), db: Session = Depends(get_db)):
        return {"conversas": listar_conversas(db)}

    @router.get("/v1/fornecedor/whatsapp/conversas/{wa_id}")
    def conversa(wa_id: str, _linha=Depends(sessao), db: Session = Depends(get_db)):
        if not _wa(wa_id):
            raise HTTPException(status_code=404, detail="Conversa não encontrada.")
        mensagens = abrir_conversa(db, wa_id)
        db.commit()
        return {"de": wa_id, "nome": _nome_da_conversa(db, wa_id) or wa_id, "mensagens": mensagens,
                "pode_responder": dentro_da_janela(db, wa_id)}

    @router.post("/v1/fornecedor/whatsapp/conversas/{wa_id}/mensagem")
    def responder(wa_id: str, dados: dict = Body(default={}), _linha=Depends(sessao), db: Session = Depends(get_db)):
        if not _wa(wa_id):
            raise HTTPException(status_code=404, detail="Conversa não encontrada.")
        texto = _limpo((dados or {}).get("texto"), 4096).strip()
        if not texto:
            raise HTTPException(status_code=422, detail="Escreva a mensagem.")
        if not dentro_da_janela(db, wa_id):
            raise HTTPException(status_code=409, detail=MSG_JANELA)
        try:
            wamid = enviar_texto(wa_id, texto)
        except ForaDaJanela:
            raise HTTPException(status_code=409, detail=MSG_JANELA) from None
        except ErroEnvio as erro:
            raise HTTPException(status_code=502, detail=str(erro)) from None
        gravar_saida(db, wa_id, texto, wamid)
        db.commit()
        return {"ok": True, "wamid": wamid}

    app.include_router(router)
