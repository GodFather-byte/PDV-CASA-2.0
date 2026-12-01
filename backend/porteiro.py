"""Consulta da portaria na nuvem: o celular no 4G lê o retrato que o caixa enviou.

O caixa manda, com o token da loja, só as comandas e mesas abertas e o hash do PIN (POST /v1/porteiro/retrato).
O porteiro entra com a chave da loja e o mesmo PIN do caixa; a resposta é só leitura e não atravessa lojas.
Cada caixa substitui o próprio retrato. Na hora de consultar vale o mais novo, e um caixa parado não segura
uma conta que o caixa que acabou de falar já não mostra.

A página em /porteiro/ é a mesma do caixa. No plano grátis o serviço dorme: a primeira abertura depois de um
tempo parado espera ele acordar.

O retrato vive na memória do Render (`retratos`). O caixa manda um retrato a cada mudança e o celular lê a cada
minuto: se tudo isso fosse ao Neon, o banco nunca dormiria. O banco só recebe o retrato na hora quando ele traz
algo que precisa sobreviver a um reinício (caixa novo, PIN ou endereço da rede mudou); o resto vai "de carona",
quando o banco já foi acordado por um envio de vendas. Depois de um deploy a memória começa do que está no banco.
"""
from __future__ import annotations

import hashlib
import json
import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from fastapi import APIRouter, Body, Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from sqlalchemy import Column, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Session

from backend.database import Base, SessionLocal, engine, get_db
from src.core import formatacao as fmt
from src.core import seguranca
from src.core.posicao import interpretar, nome as nome_posicao
from src.porteiro.consulta import frescura

PASTA_WEB = Path(__file__).resolve().parents[1] / "src" / "porteiro" / "web"
SESSAO_SEGUNDOS = 12 * 60 * 60
MAX_FALHAS = 5
BLOQUEIO_SEGUNDOS = 60
MAX_POSICOES = 500
MAX_ITENS = 80
JANELA_CAIXAS_SEG = 180
ID_RE = re.compile(r"[A-Za-z0-9_-]{1,40}")
CHAVE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_CAMPOS = ("situacao", "titulo", "motivo", "detalhe", "cabecalho", "rotulo", "nome", "apelido",
           "comanda", "numero", "devido_cent", "total_cent", "pago_cent", "valor_txt", "itens", "cupom",
           "garota", "aberta_em", "aberta_txt")
MAX_FALHAS_LOJA = 20
JANELA_CARONA_SEG = 60      # banco usado há menos de 1 min: ainda acordado, gravar o retrato não custa nada
INTERVALO_GRAVACAO_SEG = 120


def _origem_permitida(request: Request) -> str | None:
    """A página no mesmo host, ou o porteiro do caixa em HTTP na rede local. Nunca '*'."""
    from urllib.parse import urlsplit
    from src.core.endereco_nuvem import aceita_credencial
    origem = (request.headers.get("origin") or "").strip()
    if not origem or any(c in origem for c in "\r\n\\"):
        return None
    try:
        partes = urlsplit(origem)
    except ValueError:
        return None
    host = (partes.hostname or "").lower()
    if not host or partes.scheme not in ("http", "https"):
        return None
    if host == (request.url.hostname or "").lower():
        return origem
    if partes.scheme == "http" and aceita_credencial(origem):
        return origem
    return None


def _cors(request: Request) -> dict:
    origem = _origem_permitida(request)
    if not origem:
        return {}
    return {
        "Access-Control-Allow-Origin": origem,
        "Access-Control-Allow-Headers": "Authorization, Content-Type",
        "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
        "Vary": "Origin",
    }


class PorteiroRetrato(Base):
    """Último retrato de um caixa. (chave_loja, terminal_id) substitui o anterior; não guarda histórico."""
    __tablename__ = "porteiro_retratos"
    __table_args__ = (UniqueConstraint("chave_loja", "terminal_id", name="ux_porteiro_retrato"),)
    id = Column(Integer, primary_key=True)
    chave_loja = Column(String, index=True, nullable=False)
    terminal_id = Column(String, nullable=False)
    pin_hash = Column(String, nullable=False)
    momento = Column(String, nullable=False)
    url_lan = Column(String)
    dados = Column(Text, nullable=False)
    recebido_em = Column(String, nullable=False)


@dataclass
class RetratoMemoria:
    """Mesmos campos de PorteiroRetrato, guardados no processo. `gravado` diz se o banco já tem esta versão."""
    chave_loja: str
    terminal_id: str
    pin_hash: str
    momento: str
    url_lan: str
    dados: str
    recebido_em: str
    gravado: bool = field(default=True)


class _Retratos:
    """Último retrato de cada caixa, por loja. Uma loja só é lida do banco na primeira vez depois do reinício."""

    def __init__(self):
        self._lock = threading.Lock()
        self._lojas: dict[str, dict[str, RetratoMemoria]] = {}

    def zerar(self) -> None:
        with self._lock:
            self._lojas.clear()

    def carregada(self, chave: str) -> bool:
        with self._lock:
            return chave in self._lojas

    def carregar(self, chave: str, linhas) -> None:
        """Põe na memória o que o banco tem, sem passar por cima de um retrato mais novo que já chegou."""
        with self._lock:
            loja = self._lojas.setdefault(chave, {})
            for linha in linhas:
                if linha.terminal_id not in loja:
                    loja[linha.terminal_id] = RetratoMemoria(
                        linha.chave_loja, linha.terminal_id, linha.pin_hash, linha.momento, linha.url_lan or "",
                        linha.dados, linha.recebido_em, gravado=True)

    def anterior(self, chave: str, terminal: str) -> RetratoMemoria | None:
        with self._lock:
            return self._lojas.get(chave, {}).get(terminal)

    def guardar(self, retrato: RetratoMemoria) -> None:
        with self._lock:
            self._lojas.setdefault(retrato.chave_loja, {})[retrato.terminal_id] = retrato

    def linhas(self, chave: str) -> list[RetratoMemoria]:
        with self._lock:
            return list(self._lojas.get(chave, {}).values())

    def pendentes(self) -> list[RetratoMemoria]:
        with self._lock:
            return [r for loja in self._lojas.values() for r in loja.values() if not r.gravado]

    def marcar_gravado(self, retrato: RetratoMemoria) -> None:
        """Só marca se ninguém trocou o retrato enquanto ele ia para o banco."""
        with self._lock:
            atual = self._lojas.get(retrato.chave_loja, {}).get(retrato.terminal_id)
            if atual is retrato:
                atual.gravado = True


retratos = _Retratos()
_trava_gravacao = threading.Lock()
_proxima_gravacao = 0.0


class _Sessoes:
    def __init__(self):
        self._lock = threading.Lock()
        self._tokens: dict[str, tuple[str, str, float]] = {}
        self._falhas: dict[str, tuple[int, float]] = {}

    def bloqueado(self, chave: str) -> int:
        with self._lock:
            _n, ate = self._falhas.get(chave, (0, 0.0))
            falta = ate - time.monotonic()
            return int(falta) + 1 if falta > 0 else 0

    def falhou(self, chave: str, limite: int = MAX_FALHAS) -> int:
        with self._lock:
            n, ate = self._falhas.get(chave, (0, 0.0))
            if ate > time.monotonic():
                return int(ate - time.monotonic()) + 1
            n += 1
            if n >= limite:
                self._falhas[chave] = (0, time.monotonic() + BLOQUEIO_SEGUNDOS)
                return BLOQUEIO_SEGUNDOS
            self._falhas[chave] = (n, 0.0)
            return 0

    def acertou(self, *chaves: str) -> None:
        with self._lock:
            for chave in chaves:
                self._falhas.pop(chave, None)

    def abrir(self, chave: str, selo: str, freio: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            self._tokens[token] = (chave, selo, time.monotonic() + SESSAO_SEGUNDOS)
            self._falhas.pop(freio, None)
        return token

    def ler(self, token: str) -> tuple[str, str] | None:
        if not token or len(token) > 200:
            return None
        with self._lock:
            achado = self._tokens.get(token)
            if achado is None:
                return None
            chave, selo, expira = achado
            if expira < time.monotonic():
                self._tokens.pop(token, None)
                return None
            return chave, selo

    def fechar(self, token: str) -> None:
        with self._lock:
            self._tokens.pop(token, None)

    def zerar(self) -> None:
        with self._lock:
            self._falhas.clear()


sessoes = _Sessoes()


def _selo(hashes: list[str]) -> str:
    return hashlib.sha256("|".join(sorted(hashes)).encode()).hexdigest()[:16]


def _token_do_pedido(authorization: str | None, request: Request) -> str:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return request.cookies.get("porteiro", "")


def _cookie(token: str, request: Request, apagar: bool = False) -> str:
    seguro = "; Secure" if request.url.scheme == "https" else ""
    idade = "0" if apagar else str(SESSAO_SEGUNDOS)
    valor = "" if apagar else token
    return f"porteiro={valor}; HttpOnly; SameSite=Lax; Path=/porteiro; Max-Age={idade}{seguro}"


def _vigentes(linhas: list[PorteiroRetrato]) -> list[PorteiroRetrato]:
    """O caixa que falou por último manda. Outro caixa só entra se falou nos últimos 3 minutos junto com ele."""
    if not linhas:
        return []
    def instante(linha: PorteiroRetrato) -> datetime:
        try:
            return datetime.strptime((linha.momento or "")[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            return datetime.min
    mais = max(instante(linha) for linha in linhas)
    limite = mais - timedelta(seconds=JANELA_CAIXAS_SEG)
    return [linha for linha in linhas if instante(linha) >= limite] or linhas[:1]


def _posicao_limpa(bruta: dict) -> dict | None:
    try:
        numero = int(bruta.get("numero"))
        comanda = bool(bruta.get("comanda"))
    except (TypeError, ValueError):
        return None
    if not 1 <= numero <= 10000 or bruta.get("situacao") not in ("liberada", "devendo"):
        return None
    itens = []
    for item in (bruta.get("itens") or [])[:MAX_ITENS]:
        if isinstance(item, dict) and item.get("nome"):
            itens.append({k: item.get(k) for k in ("nome", "quantidade", "quantidade_txt", "total_cent", "total_txt")})
    limpa = {k: bruta.get(k) for k in _CAMPOS}
    limpa["numero"] = numero
    limpa["comanda"] = comanda
    limpa["garota"] = bruta.get("garota") is True
    aberta = bruta.get("aberta_em")
    limpa["aberta_em"] = aberta[:19] if isinstance(aberta, str) else ""
    hora = bruta.get("aberta_txt")
    limpa["aberta_txt"] = hora[:24] if isinstance(hora, str) else ""
    limpa["itens"] = itens
    return limpa


def _url_lan(texto) -> str:
    texto = (texto or "").strip()
    if texto.startswith(("http://", "https://")) and len(texto) <= 200 and " " not in texto:
        return texto
    return ""


def guardar_retrato(db: Session, chave: str, corpo: dict) -> None:
    terminal = (corpo.get("terminal_id") or "").strip()
    if not ID_RE.fullmatch(terminal):
        raise HTTPException(status_code=422, detail="terminal_id inválido.")
    pin_hash = corpo.get("pin_hash") or ""
    if not isinstance(pin_hash, str) or not pin_hash.startswith("pbkdf2$") or len(pin_hash) > 300:
        raise HTTPException(status_code=422, detail="O retrato precisa do hash do PIN.")
    momento = (corpo.get("momento") or "")[:19]
    try:
        datetime.strptime(momento, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        raise HTTPException(status_code=422, detail="momento inválido.") from None
    brutas = corpo.get("posicoes") or []
    if not isinstance(brutas, list) or len(brutas) > MAX_POSICOES:
        raise HTTPException(status_code=422, detail=f"No máximo {MAX_POSICOES} posições.")
    posicoes = []
    for bruta in brutas:
        if isinstance(bruta, dict):
            limpa = _posicao_limpa(bruta)
            if limpa:
                posicoes.append(limpa)
    padrao = corpo.get("posicao_padrao") if corpo.get("posicao_padrao") in ("comanda", "mesa") else "comanda"
    dados = json.dumps({"posicao_padrao": padrao, "posicoes": posicoes}, ensure_ascii=False)
    novo = RetratoMemoria(chave, terminal, pin_hash, momento, _url_lan(corpo.get("url_lan")), dados, fmt.agora(),
                          gravado=False)
    anterior = retratos.anterior(chave, terminal)
    urgente = anterior is None or anterior.pin_hash != novo.pin_hash or anterior.url_lan != novo.url_lan
    retratos.guardar(novo)
    if urgente:
        # Caixa novo (ou primeiro envio depois de um reinício), PIN ou endereço novos: o banco precisa ter já,
        # senão um reinício do servidor esquece o PIN e o porteiro não entra.
        _gravar(db, [novo])
        if anterior is None:                    # o banco já está acordado: traz os outros caixas desta loja
            retratos.carregar(chave, db.query(PorteiroRetrato).filter_by(chave_loja=chave).all())


def _gravar(db: Session, lista: list[RetratoMemoria]) -> int:
    """Grava os retratos no banco (substitui o do mesmo caixa) e marca como gravados."""
    for r in lista:
        linha = db.query(PorteiroRetrato).filter_by(chave_loja=r.chave_loja, terminal_id=r.terminal_id).first()
        if linha is None:
            linha = PorteiroRetrato(chave_loja=r.chave_loja, terminal_id=r.terminal_id)
            db.add(linha)
        linha.pin_hash = r.pin_hash
        linha.momento = r.momento
        linha.url_lan = r.url_lan
        linha.dados = r.dados
        linha.recebido_em = r.recebido_em
    db.commit()
    for r in lista:
        retratos.marcar_gravado(r)
    return len(lista)


def gravar_pendentes(db: Session) -> int:
    """Leva ao banco os retratos que só estão na memória. Devolve quantos gravou."""
    lista = retratos.pendentes()
    return _gravar(db, lista) if lista else 0


def disparar_gravacao_de_carona() -> bool:
    """Chamado em toda requisição: só memória. Se há retrato só na memória e o banco acabou de ser usado por outra
    coisa (ainda acordado), grava numa thread. Nunca acorda o banco sozinho."""
    global _proxima_gravacao
    from backend.database import banco_acordado
    agora = time.monotonic()
    if agora < _proxima_gravacao or not banco_acordado(JANELA_CARONA_SEG) or not retratos.pendentes():
        return False
    if not _trava_gravacao.acquire(blocking=False):
        return False
    _proxima_gravacao = agora + INTERVALO_GRAVACAO_SEG

    def rodar():
        try:
            with SessionLocal() as db:
                gravar_pendentes(db)
        except Exception:  # noqa: BLE001 - fica na memória e tenta na próxima carona
            import logging
            logging.getLogger("pdv.nuvem").error("Gravação do retrato do porteiro falhou (erro interno).")
        finally:
            _trava_gravacao.release()

    threading.Thread(target=rodar, name="porteiro-gravacao", daemon=True).start()
    return True


def _linhas(db: Session, chave: str) -> list:
    """Retratos da loja: da memória; o banco só na primeira leitura depois de um reinício."""
    if not retratos.carregada(chave):
        retratos.carregar(chave, db.query(PorteiroRetrato).filter_by(chave_loja=chave).all())
    return retratos.linhas(chave)


def _hashes(linhas: list[PorteiroRetrato]) -> list[str]:
    vistos = []
    for linha in linhas:
        if linha.pin_hash and linha.pin_hash not in vistos:
            vistos.append(linha.pin_hash)
    return vistos[:5]


def consultar_chave(db: Session, chave: str, texto: str) -> dict:
    linhas = _vigentes(_linhas(db, chave))
    if not linhas:
        raise HTTPException(status_code=503, detail="O caixa ainda não enviou as comandas.")
    linhas.sort(key=lambda linha: linha.momento or "", reverse=True)
    try:
        pacote = json.loads(linhas[0].dados or "{}")
    except json.JSONDecodeError:
        pacote = {}
    padrao = pacote.get("posicao_padrao") or "comanda"
    try:
        comanda, numero = interpretar(texto, padrao)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    if numero <= 0:
        raise HTTPException(status_code=400, detail="Informe o número da comanda.")
    candidatos = []
    for linha in linhas:
        try:
            foto = json.loads(linha.dados or "{}")
        except json.JSONDecodeError:
            continue
        for pos in foto.get("posicoes") or []:
            if bool(pos.get("comanda")) == bool(comanda) and int(pos.get("numero") or 0) == numero:
                candidatos.append((linha.momento or "", pos))
    if not candidatos:
        nome = nome_posicao(comanda, numero)
        pos = {"situacao": "liberada", "titulo": "LIBERADA", "motivo": "sem_registro",
               "detalhe": f"{nome}: nada em aberto no último envio do caixa.",
               "cabecalho": nome, "nome": nome, "apelido": "", "comanda": bool(comanda), "numero": numero,
               "rotulo": str(numero) if comanda else f"M{numero}",
               "devido_cent": 0, "total_cent": 0, "pago_cent": 0, "valor_txt": "", "itens": [], "cupom": None}
        momento = linhas[0].momento
    else:
        devendo = [c for c in candidatos if c[1].get("situacao") == "devendo"]
        momento, pos = max(devendo or candidatos, key=lambda c: c[0])
        pos = dict(pos)
    pos.update(frescura(momento))
    return pos


def listar_abertas_chave(db: Session, chave: str) -> dict:
    """Comandas abertas do retrato, sem mesa e sem comanda marcada como garota."""
    linhas = _vigentes(_linhas(db, chave))
    if not linhas:
        raise HTTPException(status_code=503, detail="O caixa ainda não enviou as comandas.")
    linhas.sort(key=lambda linha: linha.momento or "", reverse=True)
    escolhidas: dict[int, tuple[str, dict]] = {}
    for linha in linhas:
        try:
            foto = json.loads(linha.dados or "{}")
        except json.JSONDecodeError:
            continue
        for pos in foto.get("posicoes") or []:
            if not isinstance(pos, dict) or not pos.get("comanda") or pos.get("garota") is True:
                continue
            try:
                numero = int(pos.get("numero") or 0)
            except (TypeError, ValueError):
                continue
            if numero <= 0:
                continue
            anterior = escolhidas.get(numero)
            if anterior is None or (linha.momento or "") >= anterior[0]:
                escolhidas[numero] = (linha.momento or "", pos)
    comandas = []
    for numero in escolhidas:
        _momento, pos = escolhidas[numero]
        comandas.append({
            "numero": numero,
            "rotulo": pos.get("rotulo") or str(numero),
            "cabecalho": pos.get("cabecalho") or nome_posicao(True, numero),
            "situacao": pos.get("situacao") or "",
            "titulo": pos.get("titulo") or "",
            "devido_cent": int(pos.get("devido_cent") or 0),
            "total_cent": int(pos.get("total_cent") or 0),
            "pago_cent": int(pos.get("pago_cent") or 0),
            "valor_txt": pos.get("valor_txt") or "",
            "aberta_em": pos.get("aberta_em") or "",
            "aberta_txt": pos.get("aberta_txt") or "",
        })
    comandas.sort(key=lambda item: (0 if item["situacao"] == "devendo" else 1, item["numero"]))
    dados = {"comandas": comandas}
    dados.update(frescura(linhas[0].momento))
    return dados


def instalar(app: FastAPI, Loja, autenticar) -> APIRouter:
    Base.metadata.create_all(bind=engine)
    router = APIRouter()

    def _loja(db: Session, chave: str):
        if not CHAVE_RE.fullmatch(chave or ""):
            raise HTTPException(status_code=422, detail="Chave da loja inválida.")
        loja = db.query(Loja).filter(Loja.chave_loja == chave).first()
        if loja is None:
            raise HTTPException(status_code=404, detail="Loja não encontrada.")
        if not loja.ativa:
            raise HTTPException(status_code=403, detail="Loja desativada na nuvem.")
        return loja

    def _sessao(authorization: str | None, request: Request, db: Session) -> str:
        achado = sessoes.ler(_token_do_pedido(authorization, request))
        if achado is None:
            raise HTTPException(status_code=401, detail="Informe o PIN.")
        chave, selo = achado
        linhas = _linhas(db, chave)
        if _selo(_hashes(linhas)) != selo:
            raise HTTPException(status_code=401, detail="O PIN mudou. Entre de novo.")
        return chave

    def _loja_do_caixa(authorization: str | None = Header(None), db: Session = Depends(get_db)) -> str:
        """Token de loja já visto (memória, 24 h) não consulta o banco. Senão, a autenticação de sempre."""
        from backend.memoria_nuvem import memoria, token_do_cabecalho
        chave = memoria.chave_do_token(token_do_cabecalho(authorization))
        if chave:
            return chave
        acesso = autenticar(authorization, db)
        if acesso.admin:
            raise HTTPException(status_code=403, detail="Use o token da loja para enviar o retrato.")
        return acesso.loja

    @router.post("/v1/porteiro/retrato")
    def retrato(corpo: dict = Body(...), chave: str = Depends(_loja_do_caixa), db: Session = Depends(get_db)):
        guardar_retrato(db, chave, corpo)
        disparar_gravacao_de_carona()
        return {"ok": True}

    def entrar(corpo: dict, request: Request, db: Session):
        chave = (corpo.get("chave") or "").strip()
        loja = _loja(db, chave)
        ip = request.client.host if request.client else "?"
        freio = f"{ip}|{loja.chave_loja}"
        freio_loja = f"loja|{loja.chave_loja}"
        espera = max(sessoes.bloqueado(freio), sessoes.bloqueado(freio_loja))
        if espera:
            raise HTTPException(status_code=429, detail="Muitas tentativas. Espere um minuto e tente de novo.",
                                headers={"Retry-After": str(espera)})
        linhas = _linhas(db, loja.chave_loja)
        hashes = _hashes(linhas)
        if not hashes:
            raise HTTPException(status_code=503, detail="O caixa ainda não enviou o PIN do porteiro.")
        pin = corpo.get("pin", "")
        if isinstance(pin, bool) or not isinstance(pin, (str, int)):
            pin = ""
        pin = str(pin).strip()
        if len(pin) > 32:
            pin = ""
        if not any(seguranca.conferir(pin, guardado) for guardado in hashes):
            travou = sessoes.falhou(freio) or sessoes.falhou(freio_loja, MAX_FALHAS_LOJA)
            if travou:
                raise HTTPException(status_code=429, detail="Muitas tentativas. Espere um minuto e tente de novo.",
                                    headers={"Retry-After": str(BLOQUEIO_SEGUNDOS)})
            raise HTTPException(status_code=401, detail="PIN incorreto.")
        sessoes.acertou(freio_loja)
        token = sessoes.abrir(loja.chave_loja, _selo(hashes), freio)
        from backend.memoria_nuvem import memoria
        memoria.lembrar_sessao(token, loja.chave_loja)
        recente = max(linhas, key=lambda linha: linha.momento or "")
        return {"ok": True, "token": token, "caixa_url": recente.url_lan or ""}, token

    @router.post("/v1/porteiro/entrar")
    def entrar_v1(request: Request, corpo: dict = Body(...), db: Session = Depends(get_db)):
        dados, token = entrar(corpo, request, db)
        resposta = Response(content=json.dumps(dados, ensure_ascii=False), media_type="application/json")
        resposta.headers["Set-Cookie"] = _cookie(token, request)
        return resposta

    @router.post("/porteiro/api/entrar")
    def entrar_pagina(request: Request, corpo: dict = Body(...), db: Session = Depends(get_db)):
        return entrar_v1(request, corpo, db)

    @router.post("/v1/porteiro/sair")
    def sair_v1(request: Request, authorization: str | None = Header(None)):
        sessoes.fechar(_token_do_pedido(authorization, request))
        resposta = Response(content='{"ok": true}', media_type="application/json")
        resposta.headers["Set-Cookie"] = _cookie("", request, apagar=True)
        return resposta

    @router.post("/porteiro/api/sair")
    def sair_pagina(request: Request, authorization: str | None = Header(None)):
        return sair_v1(request, authorization)

    @router.get("/v1/porteiro/sessao")
    def sessao_v1(request: Request, authorization: str | None = Header(None), db: Session = Depends(get_db)):
        _sessao(authorization, request, db)
        return {"ok": True}

    @router.get("/porteiro/api/sessao")
    def sessao_pagina(request: Request, authorization: str | None = Header(None), db: Session = Depends(get_db)):
        return sessao_v1(request, authorization, db)

    @router.get("/v1/porteiro/saude")
    def saude_v1():
        return {"ok": True, "modo": "nuvem"}

    @router.get("/porteiro/api/saude")
    def saude_pagina():
        return saude_v1()

    @router.get("/v1/porteiro/consulta")
    def consulta_v1(request: Request, q: str = Query(""), authorization: str | None = Header(None),
                    db: Session = Depends(get_db)):
        if len(q) > 32:
            raise HTTPException(status_code=400, detail="Número da comanda longo demais.")
        chave = _sessao(authorization, request, db)
        return consultar_chave(db, chave, q)

    @router.get("/porteiro/api/consulta")
    def consulta_pagina(request: Request, q: str = Query(""), authorization: str | None = Header(None),
                        db: Session = Depends(get_db)):
        return consulta_v1(request, q, authorization, db)

    @router.get("/v1/porteiro/abertas")
    def abertas_v1(request: Request, authorization: str | None = Header(None), db: Session = Depends(get_db)):
        chave = _sessao(authorization, request, db)
        return listar_abertas_chave(db, chave)

    @router.get("/porteiro/api/abertas")
    def abertas_pagina(request: Request, authorization: str | None = Header(None),
                       db: Session = Depends(get_db)):
        return abertas_v1(request, authorization, db)

    @app.middleware("http")
    async def cors_porteiro(request: Request, call_next):
        caminho = request.url.path
        if not (caminho.startswith("/porteiro/api/") or caminho.startswith("/v1/porteiro/")):
            return await call_next(request)
        cabecalhos = _cors(request)
        if request.method == "OPTIONS":
            return Response(status_code=204, headers=cabecalhos)
        resposta = await call_next(request)
        for nome, valor in cabecalhos.items():
            resposta.headers[nome] = valor
        return resposta

    app.include_router(router)
    if PASTA_WEB.is_dir():
        @app.get("/porteiro", include_in_schema=False)
        def porteiro_raiz():
            return RedirectResponse(url="/porteiro/")

        @app.get("/porteiro/", include_in_schema=False)
        def porteiro_index():
            return FileResponse(PASTA_WEB / "index.html", headers={"Cache-Control": "no-cache"})

        app.mount("/porteiro", StaticFiles(directory=str(PASTA_WEB)), name="porteiro")
    return router
