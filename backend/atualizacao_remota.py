"""Pacote de atualização do programa, por edição e canal.

O instalador grande não deve passar pelo Render (o pedido estoura o tempo e o disco é efêmero).
O manifesto assinado aponta para um HTTPS público (Cloudflare R2 ou equivalente). Se o arquivo
estiver em PDV_ATUALIZACAO_DIR, a própria nuvem também o entrega em /v1/atualizacao/arquivo.
"""
from __future__ import annotations

import hashlib
import os
import threading
import time
from datetime import datetime
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from sqlalchemy import Column, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Session

from backend.database import Base, engine, get_db
from src.atualizacao.manifesto import CANAIS, CHAVE_PUBLICA_HEX, EDICOES, conferir, conferir_zip
from src.versao import chave, mais_nova, valida


class PacoteAtualizacao(Base):
    __tablename__ = "pacotes_atualizacao"
    __table_args__ = (UniqueConstraint("edicao", "canal", "versao", name="ux_pacote_atualizacao"),)
    id = Column(Integer, primary_key=True)
    edicao = Column(String, index=True, nullable=False)
    canal = Column(String, index=True, nullable=False)
    versao = Column(String, nullable=False)
    sha256 = Column(String, nullable=False)
    tamanho = Column(Integer, nullable=False)
    url = Column(String, nullable=False)
    notas = Column(Text, nullable=False, default="")
    obrigatoria = Column(Integer, nullable=False, default=0)
    minima = Column(String, nullable=False, default="")
    assinatura = Column(String, nullable=False)
    publicada_em = Column(String, nullable=False)
    # Pacote rápido (a pasta do programa em .zip, com assinatura própria): o caixa prepara vendendo e troca em segundos.
    zip_url = Column(String, nullable=True)
    zip_sha256 = Column(String, nullable=True)
    zip_tamanho = Column(Integer, nullable=True)
    assinatura_zip = Column(String, nullable=True)


class LiberacaoAtualizacao(Base):
    """Para quem cada versão vale: piloto (só as lojas piloto), liberada (todas) ou recolhida (ninguém; quem já tem
    volta para a anterior). Versão publicada antes desta tabela não tem linha e vale como liberada."""
    __tablename__ = "atualizacao_liberacoes"
    __table_args__ = (UniqueConstraint("edicao", "versao", name="ux_atualizacao_liberacao"),)
    id = Column(Integer, primary_key=True)
    edicao = Column(String, nullable=False, index=True)
    versao = Column(String, nullable=False)
    situacao = Column(String, nullable=False)
    atualizado_em = Column(String, nullable=False)


class ConfigAtualizacao(Base):
    __tablename__ = "atualizacao_config"
    chave = Column(String, primary_key=True)
    valor = Column(Text, nullable=False, default="")


SITUACOES = ("piloto", "liberada", "recolhida")
# A 1.14.63 saiu com loja piloto cadastrada (só a Casa Verde). O instalador já está publicado;
# esta marca libera essa versão para todas as lojas uma vez. Se o dono recolher depois, não liga de novo.
CHAVE_ENTREGA_11463 = "entrega_1_14_63_liberada"
EDICOES_ENTREGA_11463 = ("willpdv", "willadega")
VERSAO_ENTREGA_11463 = "1.14.63"
PREFIXO_ENTREGA_11464 = "entrega_1_14_64_liberada_"
EDICOES_ENTREGA_11464 = ("willpdv", "willadega", "willrestaurante", "willvariedades", "willhotel")
VERSAO_ENTREGA_11464 = "1.14.64"


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def pasta_arquivos() -> Path:
    return Path(os.environ.get("PDV_ATUALIZACAO_DIR") or "atualizacoes")


def _chave_publica() -> str:
    # PDV_ATUALIZACAO_PUBLICA só existe nos testes. No Render ela fica vazia.
    return (os.environ.get("PDV_ATUALIZACAO_PUBLICA") or "").strip() or CHAVE_PUBLICA_HEX


def publicar(db: Session, pacote: dict) -> PacoteAtualizacao:
    if pacote.get("edicao") not in EDICOES or pacote.get("canal") not in CANAIS:
        raise ValueError("Edição ou canal inválido.")
    if not valida(str(pacote.get("versao") or "")):
        raise ValueError("Versão inválida.")
    minima = str(pacote.get("minima") or "")
    if minima and not valida(minima):
        raise ValueError("Versão mínima inválida.")
    url = str(pacote.get("url") or "").strip()
    if not url.startswith(("/", "https://", "http://")):
        raise ValueError("A URL de download deve ser HTTPS ou um caminho da própria nuvem.")
    sha = str(pacote.get("sha256") or "").lower()
    if len(sha) != 64 or any(c not in "0123456789abcdef" for c in sha):
        raise ValueError("SHA-256 inválido.")
    try:
        tamanho = int(pacote.get("tamanho"))
    except (TypeError, ValueError):
        raise ValueError("Tamanho inválido.") from None
    if tamanho <= 0:
        raise ValueError("Tamanho inválido.")
    limpo = {
        "edicao": pacote["edicao"], "canal": pacote["canal"], "versao": str(pacote["versao"]).strip(),
        "sha256": sha, "tamanho": tamanho, "url": url, "notas": str(pacote.get("notas") or ""),
        "obrigatoria": 1 if pacote.get("obrigatoria") else 0, "minima": minima,
        "assinatura": str(pacote.get("assinatura") or ""),
    }
    if not conferir(limpo, _chave_publica()):
        raise ValueError("Assinatura inválida.")
    if pacote.get("zip_url") or pacote.get("assinatura_zip"):
        extra = {**limpo, "zip_url": str(pacote.get("zip_url") or "").strip(),
                 "zip_sha256": str(pacote.get("zip_sha256") or "").lower(), "zip_tamanho": pacote.get("zip_tamanho"),
                 "assinatura_zip": str(pacote.get("assinatura_zip") or "")}
        if not conferir_zip(extra, _chave_publica()):
            raise ValueError("Assinatura do pacote rápido inválida.")
        limpo.update({c: extra[c] for c in ("zip_url", "zip_sha256", "assinatura_zip")})
        limpo["zip_tamanho"] = int(extra["zip_tamanho"])
    linha = db.query(PacoteAtualizacao).filter_by(
        edicao=limpo["edicao"], canal=limpo["canal"], versao=limpo["versao"]).first()
    if linha is None:
        linha = PacoteAtualizacao(edicao=limpo["edicao"], canal=limpo["canal"], versao=limpo["versao"])
        db.add(linha)
    for campo, valor in limpo.items():
        setattr(linha, campo, valor)
    linha.publicada_em = _agora()
    liberacao = db.query(LiberacaoAtualizacao).filter_by(edicao=limpo["edicao"], versao=limpo["versao"]).first()
    if liberacao is None:
        # Com lojas piloto cadastradas, a versão nova vai primeiro só para elas; sem piloto (ou com liberar=1), para todas.
        situacao = "liberada" if pacote.get("liberar") or not lojas_piloto(db) else "piloto"
        db.add(LiberacaoAtualizacao(edicao=limpo["edicao"], versao=limpo["versao"], situacao=situacao,
                                    atualizado_em=_agora()))
    elif pacote.get("liberar") and liberacao.situacao != "liberada":
        liberacao.situacao = "liberada"
        liberacao.atualizado_em = _agora()
    db.commit()
    limpar_cache()
    return linha


def liberar_entrega_11463(db: Session) -> bool:
    """Libera a 1.14.63 (WillPDV e Will Adega) para todas as lojas, se o pacote já estiver gravado.

    A publicação automática marca a versão como piloto quando existe loja piloto. A Casa Verde
    passou a ver a 1.14.63 e as adegas E&A continuaram na 1.14.61. Devolve True se alterou."""
    if db.get(ConfigAtualizacao, CHAVE_ENTREGA_11463) is not None:
        return False
    achou = False
    for edicao in EDICOES_ENTREGA_11463:
        if db.query(PacoteAtualizacao).filter_by(
                edicao=edicao, canal="estavel", versao=VERSAO_ENTREGA_11463).first() is None:
            continue
        achou = True
        linha = db.query(LiberacaoAtualizacao).filter_by(edicao=edicao, versao=VERSAO_ENTREGA_11463).first()
        if linha is None:
            db.add(LiberacaoAtualizacao(edicao=edicao, versao=VERSAO_ENTREGA_11463, situacao="liberada",
                                        atualizado_em=_agora()))
        elif linha.situacao != "liberada":
            linha.situacao = "liberada"
            linha.atualizado_em = _agora()
    if not achou:
        return False
    db.add(ConfigAtualizacao(chave=CHAVE_ENTREGA_11463, valor="S"))
    db.commit()
    limpar_cache()
    return True


def liberar_entrega_11464(db: Session) -> bool:
    """Libera a 1.14.64 das cinco edições para todas as lojas, uma vez por edição publicada.

    Guarda uma marca por edição para não travar as demais caso algum instalador termine de publicar
    depois da subida da nuvem, e sem religar se o fornecedor recolher mais tarde."""
    alterou = False
    for edicao in EDICOES_ENTREGA_11464:
        marca = PREFIXO_ENTREGA_11464 + edicao
        if db.get(ConfigAtualizacao, marca) is not None:
            continue
        if db.query(PacoteAtualizacao).filter_by(
                edicao=edicao, canal="estavel", versao=VERSAO_ENTREGA_11464).first() is None:
            continue
        linha = db.query(LiberacaoAtualizacao).filter_by(edicao=edicao, versao=VERSAO_ENTREGA_11464).first()
        if linha is None:
            db.add(LiberacaoAtualizacao(edicao=edicao, versao=VERSAO_ENTREGA_11464, situacao="liberada",
                                        atualizado_em=_agora()))
        elif linha.situacao != "liberada":
            linha.situacao = "liberada"
            linha.atualizado_em = _agora()
        db.add(ConfigAtualizacao(chave=marca, valor="S"))
        alterou = True
    if not alterou:
        return False
    db.commit()
    limpar_cache()
    return True


def lojas_piloto(db: Session) -> list[str]:
    linha = db.get(ConfigAtualizacao, "lojas_piloto")
    return [c.strip().upper() for c in ((linha.valor if linha else "") or "").split(",") if c.strip()]


def definir_piloto(db: Session, lojas: str) -> list[str]:
    limpas = []
    for c in str(lojas or "").replace(";", ",").replace("\n", ",").split(","):
        c = c.strip().upper()[:64]
        if c and c not in limpas:
            limpas.append(c)
    linha = db.get(ConfigAtualizacao, "lojas_piloto")
    if linha is None:
        linha = ConfigAtualizacao(chave="lojas_piloto", valor="")
        db.add(linha)
    linha.valor = ",".join(limpas[:20])
    db.commit()
    limpar_cache()
    return limpas[:20]


def definir_situacao(db: Session, edicao: str, versao: str, situacao: str) -> None:
    if situacao not in SITUACOES:
        raise ValueError("Situação inválida: use piloto, liberada ou recolhida.")
    if db.query(PacoteAtualizacao).filter_by(edicao=edicao, versao=versao).first() is None:
        raise ValueError("Versão não publicada para esta edição.")
    linha = db.query(LiberacaoAtualizacao).filter_by(edicao=edicao, versao=versao).first()
    if linha is None:
        linha = LiberacaoAtualizacao(edicao=edicao, versao=versao, situacao=situacao, atualizado_em=_agora())
        db.add(linha)
    linha.situacao, linha.atualizado_em = situacao, _agora()
    db.commit()
    limpar_cache()


def situacoes(db: Session) -> dict[tuple[str, str], str]:
    return {(l.edicao, l.versao): l.situacao for l in db.query(LiberacaoAtualizacao)}


def ultima(db: Session, edicao: str, canal: str) -> PacoteAtualizacao | None:
    linhas = db.query(PacoteAtualizacao).filter_by(edicao=edicao, canal=canal).all()
    if not linhas:
        return None
    return max(linhas, key=lambda linha: chave(linha.versao))


# Os caixas perguntam a cada hora. O pacote só muda quando se publica, então a resposta fica guardada em memória
# por um tempo e a pergunta não acorda o Neon. Publicar aqui limpa na hora.
TTL_ULTIMA_SEG = 30 * 60
_cache_ultima: dict[tuple[str, str], tuple[float, dict | None]] = {}
_trava_cache = threading.Lock()


def limpar_cache() -> None:
    with _trava_cache:
        _cache_ultima.clear()


def _em_cache(db: Session, edicao: str, canal: str) -> dict:
    """Pacotes da edição (do mais novo ao mais velho), situações e lojas piloto, com cache curto."""
    agora = time.monotonic()
    with _trava_cache:
        achado = _cache_ultima.get((edicao, canal))
    if achado is not None and achado[0] > agora:
        return achado[1]
    dados = _carregar(db, edicao, canal)
    with _trava_cache:
        _cache_ultima[(edicao, canal)] = (agora + TTL_ULTIMA_SEG, dados)
    return dados


def _carregar(db: Session, edicao: str, canal: str) -> dict:
    linhas = sorted(db.query(PacoteAtualizacao).filter_by(edicao=edicao, canal=canal).all(),
                    key=lambda linha: chave(linha.versao), reverse=True)
    return {"pacotes": [{campo: getattr(linha, campo) for campo in CAMPOS_PUBLICOS + CAMPOS_ZIP} for linha in linhas],
            "situacoes": {v: s for (e, v), s in situacoes(db).items() if e == edicao},
            "piloto": set(lojas_piloto(db))}


def escolher(db: Session, edicao: str, canal: str, loja: str = "", versao_instalada: str = "") -> tuple[dict | None, bool]:
    """O pacote que esta loja deve ter e se ela precisa voltar (a versão instalada foi recolhida)."""
    dados = _em_cache(db, edicao, canal)
    piloto = (loja or "").strip().upper() in dados["piloto"]
    escolhido = None
    for pacote in dados["pacotes"]:
        situacao = dados["situacoes"].get(pacote["versao"], "liberada")
        if situacao == "liberada" or (situacao == "piloto" and piloto):
            escolhido = pacote
            break
    voltar = bool(versao_instalada) and dados["situacoes"].get(versao_instalada) == "recolhida"
    return escolhido, voltar


def ultima_em_cache(db: Session, edicao: str, canal: str) -> dict | None:
    """O pacote mais novo liberado para todas as lojas (compatibilidade)."""
    return escolher(db, edicao, canal)[0]


CAMPOS_PUBLICOS = ("edicao", "canal", "versao", "sha256", "tamanho", "url", "notas", "obrigatoria", "minima", "assinatura")
CAMPOS_ZIP = ("zip_url", "zip_sha256", "zip_tamanho", "assinatura_zip")


def resposta_publica(linha, versao_instalada: str | None) -> dict:
    """`linha` é a linha do banco ou o dicionário guardado em cache."""
    ler = linha.get if isinstance(linha, dict) else (lambda campo: getattr(linha, campo, None))
    pacote = {
        "edicao": ler("edicao"), "canal": ler("canal"), "versao": ler("versao"), "sha256": ler("sha256"),
        "tamanho": ler("tamanho"), "url": ler("url"), "notas": ler("notas") or "",
        "obrigatoria": int(ler("obrigatoria") or 0), "minima": ler("minima") or "",
        "assinatura": ler("assinatura"),
    }
    if ler("zip_url") and ler("assinatura_zip"):           # pacote rápido: caixa antigo ignora estes campos
        pacote.update({"zip_url": ler("zip_url"), "zip_sha256": ler("zip_sha256"),
                       "zip_tamanho": int(ler("zip_tamanho") or 0), "assinatura_zip": ler("assinatura_zip")})
    # Campos assinados não podem mudar conforme a versão de quem consulta.
    disponivel = not versao_instalada or not valida(versao_instalada) or mais_nova(pacote["versao"], versao_instalada)
    return {"disponivel": disponivel, "pacote": pacote}


def pausada_para(loja: str) -> bool:
    """PDV_ATUALIZACAO_PAUSADA=1 segura a oferta para todas as lojas. PDV_ATUALIZACAO_PILOTO=CHAVE1,CHAVE2 libera só
    essas lojas enquanto a pausa vale, para testar uma versão numa loja antes das outras. Caixa antigo não manda a
    loja, então continua esperando."""
    if os.environ.get("PDV_ATUALIZACAO_PAUSADA", "").strip().lower() not in ("1", "s", "true", "sim"):
        return False
    piloto = {c.strip().upper() for c in os.environ.get("PDV_ATUALIZACAO_PILOTO", "").split(",") if c.strip()}
    return not ((loja or "").strip().upper() in piloto)


def instalar_no_app(app: FastAPI, autenticar) -> None:
    Base.metadata.create_all(bind=engine)
    from backend.database import SessionLocal
    with SessionLocal() as db:
        liberar_entrega_11463(db)
        liberar_entrega_11464(db)

    @app.get("/v1/atualizacao/ultima")
    def ler_ultima(edicao: str = Query(..., max_length=40), canal: str = Query("estavel", max_length=20),
                   versao: str = Query("", max_length=20), loja: str = Query("", max_length=64),
                   db: Session = Depends(get_db)):
        if edicao not in EDICOES or canal not in CANAIS:
            raise HTTPException(status_code=422, detail="Edição ou canal inválido.")
        if pausada_para(loja):
            return {"disponivel": False, "pacote": None, "pausada": True}
        cliente_minimo = os.environ.get("PDV_ATUALIZACAO_CLIENTE_MINIMO", "").strip()
        if cliente_minimo and (not valida(cliente_minimo) or not valida(versao)
                               or chave(versao) < chave(cliente_minimo)):
            return {"disponivel": False, "pacote": None, "instalacao_manual_necessaria": True}
        linha, voltar = escolher(db, edicao, canal, loja, versao if valida(versao) else "")
        resposta = {"disponivel": False, "pacote": None} if linha is None else resposta_publica(linha, versao or None)
        if voltar:
            resposta["voltar"] = True                          # a central recolheu a versão que este caixa tem
        return resposta

    @app.post("/v1/admin/atualizacao")
    def admin_publicar(dados: dict = Body(...), acesso=Depends(autenticar), db: Session = Depends(get_db)):
        if not acesso.admin:
            raise HTTPException(status_code=403, detail="Só o administrador publica atualização.")
        try:
            linha = publicar(db, dados)
        except ValueError as erro:
            raise HTTPException(status_code=422, detail=str(erro)) from None
        if linha.versao == VERSAO_ENTREGA_11464:
            liberar_entrega_11464(db)
        liberacao = db.query(LiberacaoAtualizacao).filter_by(edicao=linha.edicao, versao=linha.versao).first()
        return {"edicao": linha.edicao, "canal": linha.canal, "versao": linha.versao,
                "situacao": liberacao.situacao if liberacao else "liberada"}

    @app.get("/v1/atualizacao/arquivo")
    def arquivo(edicao: str = Query(...), canal: str = Query("estavel"), versao: str = Query(...),
                db: Session = Depends(get_db)):
        linha = db.query(PacoteAtualizacao).filter_by(edicao=edicao, canal=canal, versao=versao).first()
        if linha is None:
            raise HTTPException(status_code=404, detail="Pacote não publicado.")
        caminho = pasta_arquivos() / edicao / canal / f"{versao}.exe"
        if not caminho.is_file():
            raise HTTPException(status_code=404, detail="Arquivo não está neste servidor.")
        digest = hashlib.sha256(caminho.read_bytes()).hexdigest()
        if digest != linha.sha256 or caminho.stat().st_size != int(linha.tamanho):
            raise HTTPException(status_code=409, detail="O arquivo no servidor não confere com o publicado.")
        return FileResponse(caminho, media_type="application/octet-stream", filename=caminho.name)


# ------------------------------------------------------------------ central de atualizações (fornecedor)
def situacao_das_lojas(db: Session) -> list[dict]:
    """Cada caixa: versão em uso, versão baixada, troca rápida preparada e por que ainda não trocou."""
    import json
    from backend.main import Loja
    from backend.leitura_economica import retratos
    from backend.painel import PainelCaixa
    nomes = {l.chave_loja: (l.nome, bool(l.ativa)) for l in db.query(Loja)}
    saida = []
    for c in retratos(db, ordem=(PainelCaixa.chave_loja, PainelCaixa.terminal)):
        nome, ativa = nomes.get(c.chave_loja, (c.chave_loja, False))
        if not ativa:
            continue
        try:
            foto = json.loads(c.dados)
        except (TypeError, ValueError):
            foto = {}
        if not isinstance(foto, dict):
            foto = {}
        atual = foto.get("atualizacao") if isinstance(foto.get("atualizacao"), dict) else {}
        travada = foto.get("atualizacao_travada") if isinstance(foto.get("atualizacao_travada"), dict) else None
        saida.append({
            "chave": c.chave_loja, "nome": nome, "terminal": c.terminal, "recebido_em": c.recebido_em,
            "edicao": str(foto.get("edicao_programa") or "")[:20], "versao": str(foto.get("versao_programa") or "")[:20],
            "baixada": str(atual.get("baixada") or "")[:20], "rapida": bool(atual.get("rapida")),
            "preparo": str(atual.get("preparo") or "")[:20], "detalhe": str(atual.get("detalhe") or "")[:200],
            "esperando": str(atual.get("esperando") or "")[:200],
            "falha": None if not travada else {k: str(travada.get(k) or "")[:200] for k in ("versao", "situacao", "detalhe")},
        })
    return saida


def instalar_fornecedor(app: FastAPI, sessao, obter, auditar) -> None:
    from fastapi import APIRouter
    router = APIRouter()

    @router.get("/v1/fornecedor/atualizacoes/liberacao")
    def ver(_=Depends(sessao), db: Session = Depends(get_db)):
        from backend import novidades_web
        from src.core import novidades
        sit = situacoes(db)
        lojas = situacao_das_lojas(db)
        em_uso = novidades_web.quantos_em(lojas)
        edicoes: dict[str, list] = {}
        for p in sorted(db.query(PacoteAtualizacao).filter_by(canal="estavel").all(), key=lambda p: chave(p.versao),
                        reverse=True):
            lista = edicoes.setdefault(p.edicao, [])
            if len(lista) < 5:
                lista.append({"versao": p.versao, "situacao": sit.get((p.edicao, p.versao), "liberada"),
                              "publicada_em": p.publicada_em, "rapida": bool(p.zip_url and p.assinatura_zip),
                              "caixas": em_uso.get(p.edicao, {}).get("versoes", {}).get(p.versao, 0),
                              "novidades": novidades_web.na_central(p.versao, p.edicao)})
        return {"piloto": lojas_piloto(db),
                "edicoes": [{"edicao": e, "versoes": v, "caixas": em_uso.get(e, {}).get("total", 0)} for e, v in sorted(edicoes.items())],
                "lojas": lojas,
                "central": novidades.como_dados(novidades.historico(novidades.VERSOES[0].versao, "", "central"))}

    @router.post("/v1/fornecedor/atualizacoes/liberacao")
    def mudar(dados: dict = Body(...), _=Depends(sessao), db: Session = Depends(get_db)):
        edicao, versao, situacao = (str(dados.get(c) or "") for c in ("edicao", "versao", "situacao"))
        try:
            definir_situacao(db, edicao, versao, situacao)
        except ValueError as erro:
            raise HTTPException(422, str(erro)) from None
        auditar(db, "liberacao_atualizacao", None, f"{edicao} {versao}: {situacao}")
        db.commit()
        return {"ok": True}

    @router.post("/v1/fornecedor/atualizacoes/piloto")
    def piloto(dados: dict = Body(...), _=Depends(sessao), db: Session = Depends(get_db)):
        lojas = definir_piloto(db, str(dados.get("lojas") or ""))
        auditar(db, "piloto_atualizacao", None, ", ".join(lojas) or "nenhuma")
        db.commit()
        return {"piloto": lojas}

    app.include_router(router)
