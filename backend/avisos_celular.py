"""Notificação no celular (Web Push): o dono recebe fechamento com diferença, sangria alta e cancelamento grande; o
fornecedor recebe caixa que caiu, erro novo e pedido de ajuda.

Quem entrega é o próprio navegador do aparelho (Google, Apple, Mozilla, Microsoft), pela biblioteca pywebpush. O texto vai
cifrado de ponta a ponta. O par de chaves do servidor sai da chave privada da licença, como o do backup: não precisa de
segredo novo no Render nem fica no banco.

Cada acontecimento avisa uma vez (`push_enviados`). Loja sem aparelho cadastrado não custa consulta nenhuma por envio do
caixa: a lista de destinos com aparelho fica na memória por alguns minutos.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import logging
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException
from sqlalchemy import Column, Integer, String, Text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from backend.database import Base, engine, get_db

log = logging.getLogger("pdv.nuvem")

CENTRAL = "central"
MAX_APARELHOS = 10
JANELA_H = 3                      # acontecimento mais velho que isso não é novidade (caixa ficou sem internet)
DIAS_GUARDAR = 30
TTL_DESTINOS_SEG = 5 * 60
PADRAO = {"fechamento": "diferenca", "diferenca_cent": 1000, "sangria_cent": 50000, "cancelamento_cent": 10000,
          "resumo": True, "estoque": True}
FECHAMENTOS = ("diferenca", "todos", "nao")
LIMITE_CENT = 100_000_000
# Só os serviços de entrega dos navegadores: o endereço vem do aparelho e o servidor vai chamá-lo.
ENTREGADORES = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "web.push.apple.com")
SUFIXOS = (".push.services.mozilla.com", ".notify.windows.com", ".push.apple.com")


class Aparelho(Base):
    __tablename__ = "push_aparelhos"
    id = Column(Integer, primary_key=True)
    destino = Column(String(80), nullable=False, index=True)      # loja:CHAVE, rede:ID ou central
    endpoint = Column(Text, nullable=False)
    endereco_hash = Column(String(64), nullable=False, index=True)
    p256dh = Column(String(120), nullable=False)
    auth = Column(String(60), nullable=False)
    criado_em = Column(String(19), nullable=False)


class ConfigAvisos(Base):
    __tablename__ = "push_config"
    destino = Column(String(80), primary_key=True)
    dados = Column(Text, nullable=False)


class Enviado(Base):
    __tablename__ = "push_enviados"
    chave = Column(String(200), primary_key=True)
    criado_em = Column(String(19), nullable=False, index=True)


def _agora() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


# ---------------------------------------------------------------- chaves do servidor
def _b64(dados: bytes) -> str:
    return base64.urlsafe_b64encode(dados).decode("ascii").rstrip("=")


def _chave():
    """A chave privada (P-256) do servidor de avisos, ou None se o servidor não tem de onde tirá-la."""
    from cryptography.hazmat.primitives.asymmetric import ec
    from backend import main as nuvem
    semente = nuvem.semente_licenca()
    if semente is None:
        return None
    ordem = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
    bruto = hmac.new(semente, b"willpdv|avisos-celular|1", hashlib.sha512).digest()
    return ec.derive_private_key(int.from_bytes(bruto, "big") % (ordem - 1) + 1, ec.SECP256R1())


def chave_publica() -> str | None:
    from cryptography.hazmat.primitives import serialization as s
    chave = _chave()
    if chave is None:
        return None
    return _b64(chave.public_key().public_bytes(s.Encoding.X962, s.PublicFormat.UncompressedPoint))


# ---------------------------------------------------------------- aparelhos
_trava = threading.Lock()
_destinos: tuple[float, frozenset] | None = None


def esquecer() -> None:
    global _destinos
    with _trava:
        _destinos = None


def destinos_com_aparelho(db: Session) -> frozenset:
    global _destinos
    with _trava:
        guardado = _destinos
    if guardado is not None and guardado[0] > time.monotonic():
        return guardado[1]
    achados = frozenset(d for (d,) in db.query(Aparelho.destino).distinct())
    with _trava:
        _destinos = (time.monotonic() + TTL_DESTINOS_SEG, achados)
    return achados


def _hash(endpoint: str) -> str:
    return hashlib.sha256(endpoint.encode("utf-8")).hexdigest()


def _endpoint(corpo: dict) -> str:
    endpoint = str(corpo.get("endpoint") or "").strip()
    try:
        partes = urlsplit(endpoint)
        host, porta = (partes.hostname or "").lower(), partes.port
    except ValueError:
        host, porta, partes = "", None, None
    if (partes is None or partes.scheme != "https" or porta not in (None, 443) or partes.username or len(endpoint) > 1000
            or not (host in ENTREGADORES or host.endswith(SUFIXOS))):
        raise HTTPException(status_code=422, detail="Este navegador não entrega notificações por aqui. Use o Chrome, o Edge, "
                                                    "o Firefox ou, no iPhone, o painel instalado na Tela de Início.")
    return endpoint


def _chave_do_aparelho(valor, tamanho: int) -> str:
    texto = str(valor or "").strip().rstrip("=")
    try:
        if len(base64.urlsafe_b64decode(texto + "=" * (-len(texto) % 4))) == tamanho:
            return texto
    except ValueError:
        pass
    raise HTTPException(status_code=422, detail="O aparelho mandou uma inscrição incompleta. Tente ligar de novo.")


def inscrever(db: Session, destino: str, corpo: dict) -> None:
    endpoint = _endpoint(corpo)
    chaves = corpo.get("keys") if isinstance(corpo.get("keys"), dict) else {}
    p256dh, auth = _chave_do_aparelho(chaves.get("p256dh"), 65), _chave_do_aparelho(chaves.get("auth"), 16)
    db.query(Aparelho).filter_by(destino=destino, endereco_hash=_hash(endpoint)).delete()
    if db.query(Aparelho.id).filter_by(destino=destino).count() >= MAX_APARELHOS:
        raise HTTPException(status_code=409, detail=f"Já há {MAX_APARELHOS} aparelhos recebendo avisos. Desligue um deles antes.")
    db.add(Aparelho(destino=destino, endpoint=endpoint, endereco_hash=_hash(endpoint), p256dh=p256dh, auth=auth,
                    criado_em=_agora()))
    db.commit()
    esquecer()


def desligar(db: Session, destino: str, corpo: dict) -> None:
    db.query(Aparelho).filter_by(destino=destino, endereco_hash=_hash(str(corpo.get("endpoint") or "").strip())).delete()
    db.commit()
    esquecer()


# ---------------------------------------------------------------- envio
def _entregar(aparelho, mensagem: str) -> int:
    """Manda um aviso. Devolve o código HTTP de quem entrega (0 = não consegui falar com ele)."""
    from py_vapid import Vapid02
    from pywebpush import WebPushException, webpush
    vapid = Vapid02(private_key=_chave())
    try:
        resposta = webpush({"endpoint": aparelho.endpoint, "keys": {"p256dh": aparelho.p256dh, "auth": aparelho.auth}},
                           mensagem, vapid_private_key=vapid, vapid_claims={"sub": "https://willpdv.com.br"},
                           ttl=JANELA_H * 3600, timeout=10)
        return int(getattr(resposta, "status_code", 201) or 201)
    except WebPushException as erro:
        return int(getattr(erro.response, "status_code", 0) or 0)
    except Exception as erro:  # noqa: BLE001 - rede: o aviso se perde, a venda não
        log.warning("Aviso no celular não entregue: %s", type(erro).__name__)
        return 0


def mandar(db: Session, destinos: list[str], titulo: str, texto: str, url: str, chave: str | None = None) -> int:
    """Avisa todos os aparelhos dos destinos. Com `chave`, uma vez só. Devolve quantos aparelhos aceitaram."""
    linhas = db.query(Aparelho.endereco_hash, Aparelho.endpoint, Aparelho.p256dh, Aparelho.auth).filter(
        Aparelho.destino.in_(destinos)).all() if destinos else []
    aparelhos = {linha.endereco_hash: linha for linha in linhas}      # o mesmo celular na loja e na rede recebe um só
    if not aparelhos or _chave() is None:
        return 0
    if chave is not None:
        try:                                            # quem gravar primeiro avisa; dois envios juntos não repetem
            db.add(Enviado(chave=chave[:200], criado_em=_agora()))
            db.commit()
        except IntegrityError:
            db.rollback()
            return 0
    from backend import marcas
    corpo = {"titulo": titulo[:80], "texto": texto[:240], "url": url, "marca": (chave or "teste")[:200]}
    icone = marcas.icone_dos_destinos(db, destinos)
    if icone:
        corpo["icone"] = icone                          # cliente com marca exclusiva: o aviso sai com a logo dele
    db.commit()           # devolve a conexão: são poucas para a nuvem inteira, e a entrega pode levar 10 s por aparelho
    mensagem = json.dumps(corpo, ensure_ascii=False)
    codigos = {endereco: _entregar(aparelho, mensagem) for endereco, aparelho in aparelhos.items()}
    sairam = [endereco for endereco, codigo in codigos.items() if codigo in (404, 410)]
    if sairam:                                          # desinstalou ou bloqueou: não insiste
        db.query(Aparelho).filter(Aparelho.endereco_hash.in_(sairam)).delete(synchronize_session=False)
        db.commit()
        esquecer()
    return sum(200 <= codigo < 300 for codigo in codigos.values())


# ---------------------------------------------------------------- o que avisar ao dono
def config(db: Session, destino: str) -> dict:
    linha = db.get(ConfigAvisos, destino)
    try:
        dados = json.loads(linha.dados) if linha else {}
    except ValueError:
        dados = {}
    return {**PADRAO, **{c: v for c, v in dados.items() if c in PADRAO}}


def salvar_config(db: Session, destino: str, corpo: dict) -> dict:
    novo = {"fechamento": corpo.get("fechamento")}
    if novo["fechamento"] not in FECHAMENTOS:
        raise HTTPException(status_code=422, detail="Escolha quais fechamentos avisar.")
    for campo in ("diferenca_cent", "sangria_cent", "cancelamento_cent"):
        valor = corpo.get(campo)
        if type(valor) is not int or not 0 <= valor <= LIMITE_CENT:
            raise HTTPException(status_code=422, detail="Informe os valores em reais (0 desliga aquele aviso).")
        novo[campo] = valor
    atual = config(db, destino)
    for campo in ("resumo", "estoque"):                 # página antiga não manda o campo novo: fica como estava
        novo[campo] = bool(corpo.get(campo, atual[campo]))
    db.merge(ConfigAvisos(destino=destino, dados=json.dumps(novo)))
    db.commit()
    return config(db, destino)


def _reais(cent: int) -> str:
    from src.core.formatacao import fmt_brl
    return fmt_brl(cent)


def acontecimentos(chave_loja: str, retrato, vendas, c: dict, agora: datetime | None = None) -> list[tuple[str, str, str]]:
    """(chave, título, texto) do que este envio trouxe de novo e passa dos limites do dono."""
    from backend import painel
    desde = ((agora or datetime.now()) - timedelta(hours=JANELA_H)).strftime("%Y-%m-%d %H:%M:%S")
    saida = []
    retrato = retrato if isinstance(retrato, dict) else {}
    for f in painel._fechamentos_publicos(retrato) or []:
        r = f["resultado_cent"]
        grande = c["diferenca_cent"] > 0 and abs(r) >= c["diferenca_cent"]
        if f["fechado_em"] < desde or c["fechamento"] == "nao" or (c["fechamento"] == "diferenca" and not grande):
            continue
        titulo = ("Caixa fechado sem diferença" if r == 0 else
                  f"Caixa fechado: {'faltou' if r < 0 else 'sobrou'} {_reais(abs(r))}")
        saida.append((f"fechamento|{chave_loja}|{f['turno_numero']}|{f['fechado_em']}", titulo,
                      f"Turno {f['turno_numero']} de {f['operador'] or 'operador não informado'}, às {f['fechado_em'][11:16]}. "
                      f"Esperado {_reais(f['esperado_cent'])}, contado {_reais(f['valor_final_cent'])}."))
    for s in painel._sangrias_publicas(retrato) or []:
        if s["criado_em"] < desde or not 0 < c["sangria_cent"] <= s["valor_cent"]:
            continue
        saida.append((f"sangria|{chave_loja}|{s['criado_em']}|{s['valor_cent']}", f"Sangria de {_reais(s['valor_cent'])}",
                      f"{s['operador'] or 'Operador não informado'}, às {s['criado_em'][11:16]}"
                      + (f": {s['descricao']}" if s["descricao"] else ".")))
    for v in vendas if isinstance(vendas, list) else []:
        if not isinstance(v, dict) or v.get("status") != "cancelada":
            continue
        total, quando = painel._int(v.get("total_cent")), str(v.get("fechada_em") or v.get("aberta_em") or "")[:19]
        if quando < desde or not 0 < c["cancelamento_cent"] <= total:
            continue
        motivo = str(v.get("motivo_cancelamento") or "").strip()[:80]
        saida.append((f"cancelada|{chave_loja}|{v.get('uuid')}", f"Venda cancelada de {_reais(total)}",
                      f"{str(v.get('operador') or 'Operador não informado')[:40]}, às {quando[11:16]}"
                      + (f". Motivo: {motivo.rstrip('.')}." if motivo else ".")))
    return saida[:12]


def do_envio(chave_loja: str, retrato, vendas) -> None:
    """Tarefa de fundo do envio do caixa. Nunca levanta."""
    from backend.database import SessionLocal
    try:
        with SessionLocal() as db:
            com = destinos_com_aparelho(db)
            if not com:
                return
            from backend.main import Loja
            loja = db.query(Loja).filter_by(chave_loja=chave_loja).first()
            if loja is None:
                return
            alvos = [d for d in (f"loja:{chave_loja}", f"rede:{getattr(loja, 'grupo_id', None)}") if d in com]
            if not alvos:
                return
            itens = acontecimentos(chave_loja, retrato, vendas, config(db, f"loja:{chave_loja}"))
            nome = loja.nome or chave_loja
            for chave, titulo, texto in itens:
                if chave.startswith("fechamento|"):
                    _, _, turno, fechado_em = chave.split("|", 3)
                    texto += _separado(db, chave_loja, retrato, vendas, int(turno), fechado_em)
                mandar(db, alvos, titulo, f"{nome}. {texto}", "/painel/", chave)
            if itens:
                corte = (datetime.now() - timedelta(days=DIAS_GUARDAR)).strftime("%Y-%m-%d %H:%M:%S")
                db.query(Enviado).filter(Enviado.criado_em < corte).delete(synchronize_session=False)
                db.commit()
    except Exception:  # noqa: BLE001
        log.exception("Avisos no celular da loja %s falharam.", chave_loja)


def _da_para_dizer(s: dict) -> bool:
    """Com muita venda sem custo cadastrado, o lucro ainda é chute: o aviso não fala dele."""
    return s["mercadoria_cent"] > 0 and s["cobertura_pct"] >= 70 and not (s["lucro_cent"] < 0 and s["conferir_cent"] > 0)


def _separado(db: Session, chave_loja: str, retrato: dict, vendas, turno: int, fechado_em: str) -> str:
    """"Mercadoria R$ X, lucro R$ Y" do turno que fechou. Vazio se ainda falta venda dele chegar ou se a loja quase não tem
    custo cadastrado: número pela metade engana mais do que ajuda."""
    from backend import separacao
    from backend.fechamentos import PainelFechamento, _vendas_do_turno
    from backend.painel import _int
    if _int(retrato.get("vendas_pendentes_envio")) > (len(vendas) if isinstance(vendas, list) else 0):
        return ""
    linha = db.query(PainelFechamento).filter_by(chave_loja=chave_loja, turno_numero=turno, fechado_em=fechado_em).first()
    if linha is None:
        return ""
    try:
        dados = json.loads(linha.dados)
    except ValueError:
        dados = {}
    cfg = separacao.config(db, chave_loja)
    s = separacao.calcular(_vendas_do_turno(db, linha, dados if isinstance(dados, dict) else {}), cfg,
                           conhecidos=separacao.custos_conhecidos(db, chave_loja, cfg))
    if not _da_para_dizer(s):
        return ""
    return f" Vendeu {_reais(s['vendas_cent'])}: mercadoria {_reais(s['mercadoria_cent'])}, lucro {_reais(s['lucro_cent'])}."


# ---------------------------------------------------------------- resumo de ontem, de manhã
def resumo_de_ontem(db: Session, dia: str) -> int:
    """Um aviso por destino com aparelho (a loja, ou a rede inteira num aviso só). Repetir não manda de novo."""
    from datetime import date
    from backend import separacao
    from backend.grupos import Grupo, consolidado
    from backend.main import Loja
    from backend.painel import _linhas_do_periodo
    enviados, quando = 0, date.fromisoformat(dia)
    for destino in sorted(destinos_com_aparelho(db)):
        tipo, _, quem = destino.partition(":")
        if tipo not in ("loja", "rede") or db.get(Enviado, f"resumo|{destino}|{dia}") is not None:
            continue
        if tipo == "loja":
            loja = db.query(Loja).filter_by(chave_loja=quem, ativa=True).first()
            if loja is None or not config(db, destino)["resumo"]:
                continue
            nome, vendas = loja.nome or quem, []
            for _dia, status, total, dados in _linhas_do_periodo(db, quem, dia, dia):
                try:
                    v = json.loads(dados) if isinstance(dados, str) else {}
                except ValueError:
                    v = {}
                vendas.append({**(v if isinstance(v, dict) else {}), "status": status, "total_cent": total, "dia": _dia})
            cfg = separacao.config(db, quem)
            s = separacao.calcular(vendas, cfg, quando, quando, separacao.devolvido(db, quem, quando, quando),
                                   conhecidos=separacao.custos_conhecidos(db, quem, cfg))
        else:
            grupo = db.get(Grupo, int(quem)) if quem.isdigit() else None
            if grupo is None:
                continue
            nome, s = grupo.nome, consolidado(db, grupo, quando, quando)["separacao"]
        if s["vendas_cent"] <= 0:
            continue
        texto = f"{nome}, {quando.strftime('%d/%m')}."
        if _da_para_dizer(s):
            texto += f" Mercadoria para repor {_reais(s['mercadoria_cent'])}, lucro {_reais(s['lucro_cent'])}."
        enviados += bool(mandar(db, [destino], f"Ontem vendeu {_reais(s['vendas_cent'])}", texto, "/painel/",
                                f"resumo|{destino}|{dia}"))
    return enviados


def estoque_de_hoje(db: Session, dia: str) -> int:
    """De manhã: o que mais vende e acaba até amanhã, loja por loja. Loja em dia, ou sem saldo confiável, não recebe nada."""
    from backend import estoque_loja
    from backend.main import Loja
    from backend.rede_produtos import norma
    enviados = 0
    for destino in sorted(destinos_com_aparelho(db)):
        tipo, _, quem = destino.partition(":")
        if tipo not in ("loja", "rede") or (tipo == "loja" and not config(db, destino)["estoque"]):
            continue
        filtro = Loja.chave_loja == quem if tipo == "loja" else Loja.grupo_id == (int(quem) if quem.isdigit() else -1)
        lojas = db.query(Loja).filter(filtro, Loja.ativa.is_(True)).order_by(Loja.chave_loja).all()
        lugares: dict[str, list] = {}
        for loja in lojas:
            lugares.setdefault(norma(loja.unidade) or loja.chave_loja, []).append(loja)
        partes = []
        for caixas in lugares.values():
            chaves = [c.chave_loja for c in caixas]
            # Dois caixas na mesma prateleira: a soma sai de qualquer um deles; vale o primeiro que tiver as contas.
            nomes = next((n for n in (estoque_loja.acabando(db, c, [o for o in chaves if o != c]) for c in chaves) if n), [])
            if nomes:
                lista = ", ".join(nomes[:3]) + (f" e mais {len(nomes) - 3}" if len(nomes) > 3 else "")
                partes.append(lista if len(lugares) == 1 else f"{caixas[0].unidade or caixas[0].nome}: {lista}")
        if partes:
            enviados += bool(mandar(db, [destino], "Acaba até amanhã", ". ".join(partes) + ". Toque para ver o que comprar.",
                                    "/retaguarda/#estoque" if tipo == "loja" else "/painel/", f"estoque|{destino}|{dia}"))
    return enviados


_trava_resumo = threading.Lock()
_resumo_feito: str | None = None


def disparar_resumo(agora: datetime | None = None) -> bool:
    """Chamado em toda requisição: só memória. Depois das 08:00, uma vez por dia neste processo."""
    global _resumo_feito
    from backend.relatorio_diario import dia_do_relatorio
    dia = dia_do_relatorio(agora)
    if dia is None or _resumo_feito == dia or not _trava_resumo.acquire(blocking=False):
        return False

    def rodar():
        global _resumo_feito
        try:
            from backend.database import SessionLocal
            for tarefa in (resumo_de_ontem, estoque_de_hoje):
                try:
                    with SessionLocal() as db:
                        tarefa(db, dia)
                except Exception:  # noqa: BLE001 - um aviso com erro não segura o outro
                    log.exception("Aviso da manhã no celular falhou: %s.", tarefa.__name__)
        finally:
            _resumo_feito = dia                      # com erro, só amanhã: aviso repetido incomoda mais do que falta
            _trava_resumo.release()

    threading.Thread(target=rodar, name="resumo-celular", daemon=True).start()
    return True


def ha_central(db: Session) -> bool:
    return CENTRAL in destinos_com_aparelho(db)


def a_central(db: Session, itens: list[dict]) -> int:
    """Os mesmos acontecimentos do e-mail do fornecedor (alertas_fornecedor), no celular dele."""
    titulos = {"caido": "Caixa sem contato", "erro": "Erro novo num caixa", "ajuda": "Pedido de ajuda",
               "travada": "Atualização parada"}
    if not itens or not ha_central(db):
        return 0
    return sum(bool(mandar(db, [CENTRAL], titulos.get(i["tipo"], "Alerta"), i["texto"], "/central/", "c|" + i["chave"]))
               for i in itens[:10])


# ---------------------------------------------------------------- rotas (as mesmas para o dono e o fornecedor)
def _rotas(router: APIRouter, prefixo: str, destinos_da_sessao, url: str) -> None:
    @router.get(prefixo)
    def ver(destinos: list[str] = Depends(destinos_da_sessao), db: Session = Depends(get_db)):
        return {"chave": chave_publica() or "", "aparelhos": db.query(Aparelho.id).filter_by(destino=destinos[0]).count(),
                "config": config(db, destinos[0]) if destinos[0].startswith("loja:") else None}

    @router.post(prefixo + "/ligar")
    def ligar(corpo: dict = Body(...), destinos: list[str] = Depends(destinos_da_sessao), db: Session = Depends(get_db)):
        if chave_publica() is None:
            raise HTTPException(status_code=503, detail="Os avisos no celular ainda não estão prontos no servidor.")
        inscrever(db, destinos[0], corpo)
        return {"ligado": True}

    @router.post(prefixo + "/desligar")
    def sair(corpo: dict = Body(...), destinos: list[str] = Depends(destinos_da_sessao), db: Session = Depends(get_db)):
        desligar(db, destinos[0], corpo)
        return {"ligado": False}

    @router.post(prefixo + "/teste")
    def testar(destinos: list[str] = Depends(destinos_da_sessao), db: Session = Depends(get_db)):
        aceitos = mandar(db, destinos[:1], "Avisos ligados", "É assim que os avisos vão chegar neste celular.", url)
        if not aceitos:
            raise HTTPException(status_code=502, detail="Nenhum aparelho recebeu. Desligue e ligue os avisos de novo.")
        return {"aparelhos": aceitos}


def instalar(app: FastAPI) -> None:
    from backend.painel import PainelSessao, sessao_do_dono
    Base.metadata.create_all(bind=engine, tables=[Aparelho.__table__, ConfigAvisos.__table__, Enviado.__table__])
    router = APIRouter()

    def do_dono(sessao: PainelSessao = Depends(sessao_do_dono)) -> list[str]:
        return [f"rede:{sessao.grupo_id}" if sessao.grupo_id else f"loja:{sessao.chave_loja}"]

    _rotas(router, "/v1/painel/avisos", do_dono, "/painel/")

    @router.post("/v1/painel/avisos/config")
    def configurar(corpo: dict = Body(...), sessao: PainelSessao = Depends(sessao_do_dono), db: Session = Depends(get_db)):
        if sessao.grupo_id:
            raise HTTPException(status_code=422, detail="Abra uma loja para escolher os limites dela.")
        return {"config": salvar_config(db, f"loja:{sessao.chave_loja}", corpo)}

    app.include_router(router)


def instalar_fornecedor(app: FastAPI, sessao) -> None:
    router = APIRouter()

    def da_central(_=Depends(sessao)) -> list[str]:
        return [CENTRAL]

    _rotas(router, "/v1/fornecedor/avisos-celular", da_central, "/central/")
    app.include_router(router)
