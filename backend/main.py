"""API de nuvem do PDV (FastAPI): licença das lojas, aviso de versão nova e o painel do dono no celular.

O PDV funciona sozinho em cada loja; a nuvem não é necessária para vender. Ela guarda a lista de lojas e a data até
quando cada uma pagou (Mercado Pago ou lançamento manual; cada loja com o SEU token), entrega a licença e publica as
versões novas do PDV.
Com o painel do dono ligado na loja (opcional), recebe também as vendas fechadas e um retrato do caixa/estoque, que o dono
consulta pelo celular em /painel/ (backend/painel.py). Cadastro das lojas (o token aparece uma única vez):
    python -m backend.lojas criar BOATE-CENTRO "Boate Centro"

Como rodar, na raiz do repositório:
    $env:PDV_API_TOKEN = "um-segredo-longo-e-aleatorio"      # token do ADMINISTRADOR (lista de lojas)
    python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000

O PDV usa o token da loja em Configurações > Nuvem (Token da API) e envia `Authorization: Bearer <token>`. Sem nenhuma
loja e sem PDV_API_TOKEN o servidor recusa tudo (503): não existe token padrão.
"""
from __future__ import annotations

import hashlib
import hmac
import logging
import os
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Optional

from fastapi import Body, Depends, FastAPI, Header, HTTPException, Query, Request
from sqlalchemy import Boolean, Column, Integer, String
from sqlalchemy.orm import Session

from backend.database import Base, SessionLocal, engine
from backend import cobranca_mercadopago as cobranca
from backend import ponte as _ponte     # tabelas e rotas da ponte de licenças (central do fornecedor)
from src.core import ed25519, licenca as licenca_pdv
from src.versao import chave, mais_nova, valida      # a mesma regra de comparação de versões do PDV

log = logging.getLogger("pdv.nuvem")

class Loja(Base):
    """Uma loja cliente da nuvem. Guarda só o SHA-256 do token (aleatório e longo), nunca o token."""
    __tablename__ = "lojas"
    id = Column(Integer, primary_key=True, index=True)
    chave_loja = Column(String, unique=True, index=True, nullable=False)
    nome = Column(String, nullable=False)
    token_hash = Column(String, unique=True, index=True, nullable=False)
    ativa = Column(Boolean, nullable=False, default=True)
    criada_em = Column(String)
    licenca_ate = Column(String, nullable=True)     # AAAA-MM-DD: até quando a assinatura está paga (backend.lojas assinatura)
    edicao = Column(String, nullable=True)          # programa da loja (willpdv, willadega); vazio = WillPDV
    grupo_id = Column(Integer, nullable=True)       # rede do dono (tabela grupos); vazio = loja avulsa
    unidade = Column(String, nullable=True)         # loja física ("Loja 2"): junta no painel os caixas do mesmo lugar
    marca = Column(String, nullable=True)           # marca exclusiva do cliente (backend/marcas.py); vazio = cara padrão


class Versao(Base):
    """Versão do PDV publicada pelo fornecedor (python -m backend.atualizacoes). Os caixas consultam /v1/atualizacoes."""
    __tablename__ = "versoes"
    id = Column(Integer, primary_key=True, index=True)
    versao = Column(String, unique=True, index=True, nullable=False)
    notas = Column(String, nullable=False)
    url_download = Column(String, nullable=True)
    critica = Column(Boolean, nullable=False, default=False)
    publicada_em = Column(String)


def situacao_assinatura(licenca_ate: str | None, hoje: date | None = None) -> str:
    """'paga até 30/11/2026', com o alerta do que precisa de atenção: VENCIDA ou quantos dias faltam (7 ou menos)."""
    if not licenca_ate:
        return "sem assinatura"
    ate = date.fromisoformat(licenca_ate)
    dias = (ate - (hoje or date.today())).days
    texto = f"paga até {ate.strftime('%d/%m/%Y')}"
    if dias <= 0:
        return texto + " (VENCIDA)"
    if dias <= 7:
        return texto + f" (vence em {dias} dia{'s' if dias > 1 else ''})"
    return texto


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


import backend.erros_caixa as _erros_caixa  # noqa: E402  (registra a tabela antes do create_all)
import backend.atualizacao_remota as _atualizacao_remota_esquema  # noqa: E402,F401  (idem: pacotes e liberações)
import backend.relatorio_diario as _relatorio_diario  # noqa: E402  (idem: tabela relatorios_diarios)
import backend.relatorio_horario as _relatorio_horario  # noqa: E402  (idem: tabela relatorios_horario)
import backend.painel_usuarios as _painel_usuarios  # noqa: E402  (idem: login do dono por e-mail)
import backend.contador as _contador  # noqa: E402  (idem: envio mensal ao contador)
import backend.alertas_fornecedor as _alertas_fornecedor  # noqa: E402  (idem: alertas ao fornecedor)
import backend.central_dois_fatores as _central_dois_fatores  # noqa: E402,F401  (idem: código da central)
import backend.recados as _recados  # noqa: E402  (idem: recado do fornecedor às lojas)
import backend.bandeira2 as _bandeira2  # noqa: E402  (idem: bandeira 2 pelo painel do dono)
import backend.fechamentos as _fechamentos  # noqa: E402,F401  (idem: fechamentos de caixa guardados e por e-mail)
import backend.whatsapp as _whatsapp  # noqa: E402  (idem: mensagens recebidas do WhatsApp)

Base.metadata.create_all(bind=engine)


def _acrescentar_colunas() -> None:
    """create_all não altera tabela existente: colunas novas de tabelas que já existiam entram aqui."""
    from sqlalchemy import inspect, text
    novas = {"lojas": {"licenca_ate": "VARCHAR", "edicao": "VARCHAR", "grupo_id": "INTEGER", "unidade": "VARCHAR",
                       "marca": "VARCHAR"},
             "pacotes_atualizacao": {"zip_url": "VARCHAR", "zip_sha256": "VARCHAR", "zip_tamanho": "INTEGER",
                                     "assinatura_zip": "VARCHAR"},
             "relatorios_horario": {"dois_periodos": "BOOLEAN"}}
    with engine.begin() as con:
        tabelas = set(inspect(con).get_table_names())
        for tabela, colunas in novas.items():
            if tabela not in tabelas:
                continue                                  # nova: o create_all já cria com todas as colunas
            existentes = {c["name"] for c in inspect(con).get_columns(tabela)}
            for nome, tipo in colunas.items():
                if nome not in existentes:
                    con.execute(text(f"ALTER TABLE {tabela} ADD COLUMN {nome} {tipo}"))


_acrescentar_colunas()
cobranca.garantir_esquema(engine)
from backend import grupos as _grupos_esquema  # noqa: E402

_grupos_esquema.garantir_esquema(engine)


@asynccontextmanager
async def _ciclo_de_vida(_aplicacao):
    # A varredura vive neste processo: no Render grátis não há worker separado.
    try:
        cobranca.iniciar_varredura()
    except Exception:
        log.error("Não foi possível iniciar a varredura do Mercado Pago.")
    try:
        from backend.retaguarda import rearmar_pedidos_pendentes
        rearmar_pedidos_pendentes()
    except Exception:
        log.error("Não foi possível rearmar o aviso das alterações que esperam o caixa.")
    try:
        yield
    finally:
        cobranca.parar_varredura()


def _docs_ligados() -> bool:
    """A documentação interativa só abre com PDV_ABRIR_DOCS=1 (máquina de desenvolvimento)."""
    return os.environ.get("PDV_ABRIR_DOCS", "").strip() == "1"


_docs = _docs_ligados()
app = FastAPI(
    title="WillPDV - API de nuvem",
    lifespan=_ciclo_de_vida,
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)


from sqlalchemy.orm.exc import ObjectDeletedError as _ObjetoApagado  # noqa: E402
from sqlalchemy.exc import TimeoutError as _BancoOcupado  # noqa: E402


@app.exception_handler(_ObjetoApagado)
async def _sessao_apagada_no_meio(request, erro):
    """A sessão do painel foi apagada por outra requisição (sair, trocar de loja na rede) enquanto esta rodava.
    Em vez de erro 500, responde 401: o app pede o login de novo."""
    from fastapi.responses import JSONResponse
    if "Sessao" not in str(erro):                 # outro registro sumiu: continua sendo erro do servidor
        log.error("Registro apagado durante a requisição em %s.", request.url.path)
        return JSONResponse(status_code=500, content={"detail": "Erro interno. Tente de novo."})
    log.warning("Sessão apagada durante a requisição em %s.", request.url.path)
    return JSONResponse(status_code=401, content={"detail": "Sessão encerrada. Entre de novo."})


@app.exception_handler(_BancoOcupado)
async def _sem_conexao_livre(request, erro):
    """Todas as conexões do banco em uso por 10 s: o caixa guarda e tenta de novo, a tela pede para repetir. Não é erro 500."""
    from fastapi.responses import JSONResponse
    log.error("Banco sem conexão livre em %s.", request.url.path)
    return JSONResponse(status_code=503, headers={"Retry-After": "5"},
                        content={"detail": "A nuvem está ocupada agora. Tente de novo em alguns segundos."})


@app.middleware("http")
async def _cache_de_leitura(request, call_next):
    from backend.cache_leitura import tratar
    try:
        _relatorio_diario.disparar_em_segundo_plano()     # só memória; depois das 08:00 manda os relatórios do dia
        _relatorio_horario.disparar_em_segundo_plano()    # só memória; vendas de um horário (a noite) quando ele fecha
        _contador.disparar_em_segundo_plano()             # só memória; no dia 1º manda o mês anterior ao contador
        _alertas_fornecedor.disparar_em_segundo_plano()   # só memória; de carona, caixa caído e erro novo
        _avisos_celular.disparar_resumo()                 # só memória; de manhã, o resumo de ontem no celular
    except Exception:                                     # noqa: BLE001 - nunca atrapalha a requisição
        log.error("Disparo do relatório diário falhou.")
    resposta = await tratar(request, call_next)
    try:
        from backend.porteiro import disparar_gravacao_de_carona
        disparar_gravacao_de_carona()                     # só memória; leva o retrato do porteiro com o banco acordado
    except Exception:                                     # noqa: BLE001
        log.error("Disparo da gravação do porteiro falhou.")
    return resposta


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@dataclass(frozen=True)
class Acesso:
    """Quem chamou: uma loja (pelo token dela) ou o administrador (PDV_API_TOKEN), que tem `loja` None."""
    loja: Optional[str]

    @property
    def admin(self) -> bool:
        return self.loja is None


def autenticar(authorization: Optional[str] = Header(None), db: Session = Depends(get_db)) -> Acesso:
    admin = os.environ.get("PDV_API_TOKEN", "")
    token = authorization[7:].strip() if authorization and authorization.startswith("Bearer ") else ""
    if token:
        if admin and hmac.compare_digest(token.encode("utf-8"), admin.encode("utf-8")):
            return Acesso(None)
        loja = db.query(Loja).filter(Loja.token_hash == hash_token(token)).first()
        if loja is not None:
            from backend.memoria_nuvem import memoria
            memoria.lembrar_token(token, loja.chave_loja)
            if not loja.ativa:
                raise HTTPException(status_code=403, detail="Loja desativada na nuvem.")
            return Acesso(loja.chave_loja)
    if not admin and db.query(Loja.id).first() is None:
        raise HTTPException(status_code=503, detail="Servidor sem lojas cadastradas nem PDV_API_TOKEN configurado.")
    raise HTTPException(status_code=401, detail="Token invalido")


@app.post("/v1/webhooks/mercadopago")
def webhook_mercadopago(request: Request, db: Session = Depends(get_db)):
    """Notificação do Mercado Pago. O corpo não é comprovante: a assinatura cobre data.id na URL."""
    try:
        data_id, evento_id = cobranca.validar_assinatura(
            request.headers.get("x-signature"),
            request.headers.get("x-request-id"),
            request.query_params.get("data.id"))
    except cobranca.WebhookNaoConfigurado:
        raise HTTPException(status_code=503, detail="Webhook Mercado Pago não configurado.") from None
    except cobranca.AssinaturaInvalida:
        raise HTTPException(status_code=401, detail="Assinatura do webhook inválida.") from None
    if request.query_params.get("type") != "payment":
        return {"situacao": "ignorado"}
    if not cobranca.ID_PAGAMENTO.fullmatch(data_id):
        log.info("Notificação Mercado Pago ignorada: id de pagamento não numérico.")
        return {"situacao": "ignorado"}
    try:
        return {"situacao": cobranca.processar_notificacao(db, data_id, evento_id)}
    except cobranca.MercadoPagoIndisponivel:
        db.rollback()
        log.error("Mercado Pago indisponível ao processar o pagamento %s.", data_id)
        raise HTTPException(
            status_code=503, detail="Mercado Pago indisponível; a notificação será reenviada.") from None
    except Exception:
        db.rollback()
        log.error("Falha ao processar notificação Mercado Pago (erro interno).")
        raise HTTPException(status_code=503, detail="Não foi possível processar a notificação.") from None


@app.get("/v1/admin/cobrancas/operacao")
def admin_operacao_cobrancas(acesso: Acesso = Depends(autenticar), db: Session = Depends(get_db)):
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador vê a operação de cobrança.")
    return cobranca.estado(db)


def _erro_cobranca(erro: cobranca.ErroCobranca) -> HTTPException:
    codigo = 404 if str(erro).startswith("Loja não encontrada") else 422
    return HTTPException(status_code=codigo, detail=str(erro))


@app.post("/v1/admin/cobrancas/assinatura")
def admin_assinatura(dados: dict = Body(...), acesso: Acesso = Depends(autenticar), db: Session = Depends(get_db)):
    """Cadastra a mensalidade recorrente. Exige o token do administrador (PDV_API_TOKEN)."""
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador cadastra assinatura.")
    try:
        situacao = cobranca.definir_assinatura_de_pedido(db, dados)
        chave = str(dados.get("chave_loja") or "").strip()
        emitidas = cobranca.gerar_recorrencias(db, chave=chave)
        plano = db.query(cobranca.Plano).filter_by(chave_loja=chave).one()
    except cobranca.ErroCobranca as erro:
        db.rollback()
        raise _erro_cobranca(erro) from None
    return {"situacao": situacao, "emitidas": emitidas, **cobranca.resumo_assinatura(plano)}


@app.post("/v1/admin/cobrancas/teste-email")
def admin_teste_email(dados: dict = Body(...), acesso: Acesso = Depends(autenticar), db: Session = Depends(get_db)):
    """Envia o mesmo aviso da cobrança só para `destino`. Não cria pagamento nem escreve para o e-mail da loja."""
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador envia e-mail de teste.")
    if not isinstance(dados, dict):
        raise HTTPException(status_code=422, detail="Corpo inválido.")
    chave = dados.get("chave_loja")
    destino = dados.get("destino")
    if not isinstance(chave, str) or not chave.strip():
        raise HTTPException(status_code=422, detail="Informe chave_loja.")
    if not isinstance(destino, str) or not destino.strip():
        raise HTTPException(status_code=422, detail="Informe destino.")
    try:
        return cobranca.enviar_email_teste(db, chave.strip(), destino.strip())
    except cobranca.ErroCobranca as erro:
        db.rollback()
        raise _erro_cobranca(erro) from None


@app.post("/v1/admin/cobrancas/reenviar")
def admin_reenviar(dados: dict = Body(...), acesso: Acesso = Depends(autenticar), db: Session = Depends(get_db)):
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador reenvia cobrança.")
    chave = dados.get("chave_loja") if isinstance(dados, dict) else None
    if not isinstance(chave, str) or not chave.strip():
        raise HTTPException(status_code=422, detail="Informe chave_loja.")
    try:
        return cobranca.reenviar(db, chave.strip())
    except cobranca.ErroCobranca as erro:
        db.rollback()
        raise _erro_cobranca(erro) from None


def _erro_grupo(erro) -> HTTPException:
    from backend.grupos import ErroGrupo
    codigo = 404 if "não encontrada" in str(erro) else 422
    return HTTPException(status_code=codigo, detail=str(erro))


@app.get("/v1/admin/grupos")
def admin_listar_grupos(acesso: Acesso = Depends(autenticar), db: Session = Depends(get_db)):
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador lista as redes.")
    from backend import grupos
    return {"grupos": grupos.listar(db)}


@app.post("/v1/admin/grupos")
def admin_criar_grupo(dados: dict = Body(...), acesso: Acesso = Depends(autenticar), db: Session = Depends(get_db)):
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador cria uma rede.")
    from backend import grupos
    try:
        grupo, senha = grupos.criar(db, str(dados.get("nome") or ""), str(dados.get("chave") or ""),
                                    str(dados.get("senha") or ""), temporaria=bool(dados.get("temporaria", True)))
    except grupos.ErroGrupo as erro:
        db.rollback()
        raise _erro_grupo(erro) from None
    corpo = grupos.resumo(db, grupo)
    corpo["senha"] = senha
    return corpo


@app.post("/v1/admin/grupos/{chave}/lojas")
def admin_grupo_loja(chave: str, dados: dict = Body(...), acesso: Acesso = Depends(autenticar),
                     db: Session = Depends(get_db)):
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador altera a rede.")
    from backend import grupos
    try:
        grupo = grupos.obter(db, chave)
        grupos.adicionar_loja(db, grupo, str(dados.get("chave_loja") or ""))
    except grupos.ErroGrupo as erro:
        db.rollback()
        raise _erro_grupo(erro) from None
    return grupos.resumo(db, grupo)


@app.delete("/v1/admin/grupos/{chave}/lojas/{loja}")
def admin_grupo_remover_loja(chave: str, loja: str, acesso: Acesso = Depends(autenticar),
                             db: Session = Depends(get_db)):
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador altera a rede.")
    from backend import grupos
    try:
        grupo = grupos.obter(db, chave)
        grupos.remover_loja(db, grupo, loja)
    except grupos.ErroGrupo as erro:
        db.rollback()
        raise _erro_grupo(erro) from None
    return grupos.resumo(db, grupo)


@app.post("/v1/admin/grupos/{chave}/senha")
def admin_grupo_senha(chave: str, dados: dict = Body(default={}), acesso: Acesso = Depends(autenticar),
                      db: Session = Depends(get_db)):
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador define a senha da rede.")
    from backend import grupos
    try:
        grupo = grupos.obter(db, chave)
        senha = grupos.definir_senha(db, grupo, str((dados or {}).get("senha") or ""),
                                     temporaria=bool((dados or {}).get("temporaria", True)))
    except grupos.ErroGrupo as erro:
        db.rollback()
        raise _erro_grupo(erro) from None
    return {"chave": grupo.chave, "senha": senha, "deve_trocar_senha": bool(grupo.deve_trocar_senha),
            "link": f"/painel/?grupo={grupo.chave}"}


@app.post("/v1/admin/grupos/{chave}/assinatura")
def admin_grupo_assinatura(chave: str, dados: dict = Body(...), acesso: Acesso = Depends(autenticar),
                           db: Session = Depends(get_db)):
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o administrador cadastra a mensalidade da rede.")
    from backend import grupos
    try:
        grupo = grupos.obter(db, chave)
        situacao = grupos.definir_assinatura(db, grupo, dados)
        emitidas = cobranca.gerar_recorrencias(db, chave=grupo.chave)
    except grupos.ErroGrupo as erro:
        db.rollback()
        raise _erro_grupo(erro) from None
    except cobranca.ErroCobranca as erro:
        db.rollback()
        raise _erro_cobranca(erro) from None
    return {"situacao": situacao, "emitidas": emitidas, "chave": grupo.chave}


@app.get("/health")
@app.get("/v1/saude")
def saude():
    """Pronto para o balanceador. Não abre banco: um health check não pode acordar o Neon."""
    return {"status": "ok"}


def _sync_sem_banco(request: Request, authorization: Optional[str]):
    from backend.memoria_nuvem import memoria, token_do_cabecalho
    from backend.painel import COOKIE_PAINEL, navegador_do_painel
    token = token_do_cabecalho(authorization)
    if not token:
        cookie = request.cookies.get(COOKIE_PAINEL, "")
        if cookie and (request.method in ("GET", "HEAD") or navegador_do_painel(request)):
            token = cookie
    return memoria, token


@app.get("/v1/sync/pedido")
def sync_pedido(request: Request, authorization: Optional[str] = Header(None)):
    """O caixa pergunta se o celular pediu envio. A memória basta quando o token já é conhecido.

    Depois de um deploy a memória zera. Aí a primeira pergunta de cada token olha a loja no banco
    uma vez e guarda o resultado: as seguintes não acordam o Neon, e o aviso da retaguarda volta a valer."""
    memoria, token = _sync_sem_banco(request, authorization)
    visto = memoria.consultar_loja(token)
    if visto.get("conhecido") or not token or memoria.token_ja_descartado(token):
        return visto
    from backend.database import SessionLocal
    db = SessionLocal()
    try:
        loja = db.query(Loja).filter(Loja.token_hash == hash_token(token), Loja.ativa.is_(True)).first()
        chave = loja.chave_loja if loja is not None else None
    finally:
        db.close()
    if not chave:
        memoria.descartar_token(token)
        return visto
    memoria.lembrar_token(token, chave)
    return memoria.consultar_loja(token)


@app.post("/v1/sync/pedido")
def sync_pedir(request: Request, authorization: Optional[str] = Header(None)):
    """O painel ou o porteiro pede um envio agora. A sessão precisa já estar na memória."""
    memoria, token = _sync_sem_banco(request, authorization)
    chave = memoria.chave_da_sessao(token)
    if not chave:
        try:
            from backend.porteiro import sessoes
            achado = sessoes.ler(token)
            chave = achado[0] if achado else None
        except Exception:
            chave = None
    if not chave:
        return {"conhecido": False, "pedido": False}
    return memoria.pedir(chave)


@app.post("/v1/sync/concluido")
def sync_concluido(request: Request, dados: Optional[dict] = Body(None), authorization: Optional[str] = Header(None)):
    """O caixa avisa que o lote subiu. O celular lê isso sem tocar no banco."""
    memoria, token = _sync_sem_banco(request, authorization)
    ident = dados.get("id") if isinstance(dados, dict) else None
    try:
        ident = int(ident) if ident is not None else None
    except (TypeError, ValueError):
        ident = None
    momento = dados.get("momento") if isinstance(dados, dict) else ""
    return memoria.concluir(token, str(momento or ""), ident)


@app.get("/v1/sync/estado")
def sync_estado(request: Request, authorization: Optional[str] = Header(None)):
    memoria, token = _sync_sem_banco(request, authorization)
    return memoria.estado(token)


@app.get("/v1/versao")
def versao_publicada():
    """Identificação pública da compilação para conferir o deploy, sem configurações ou credenciais."""
    import re
    from src.versao import VERSAO
    commit = os.environ.get("RENDER_GIT_COMMIT", "")
    return {"versao": VERSAO, "commit": commit if re.fullmatch(r"[0-9a-f]{40}", commit) else None}


@app.get("/v1/admin/erros-caixa")
def admin_erros_caixa(loja: str = Query("", max_length=64), desde: str = Query("", max_length=19),
                      nivel: str = Query("", max_length=20), limite: int = Query(50, ge=1, le=200),
                      acesso: Acesso = Depends(autenticar), db: Session = Depends(get_db)):
    """Erros do caixa, só com o token do administrador. Não devolve segredo que o caixa já tirou do texto."""
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o token do administrador vê os erros do caixa.")
    from backend.erros_caixa import listar
    return {"erros": listar(db, loja.strip() or None, desde.strip() or None, nivel.strip() or None, limite)}


@app.get("/v1/admin/lojas")
def admin_lojas(acesso: Acesso = Depends(autenticar), db: Session = Depends(get_db)):
    """Lista do fornecedor (só com o PDV_API_TOKEN): cada loja, se está ativa e até quando pagou. É o 'lojas listar' na
    tela, para quem não tem terminal no servidor (ex.: Render grátis)."""
    if not acesso.admin:
        raise HTTPException(status_code=403, detail="Só o token do administrador vê a lista de lojas.")
    hoje = date.today()
    return {"lojas": [
        {"chave_loja": l.chave_loja, "nome": l.nome, "ativa": bool(l.ativa), "licenca_ate": l.licenca_ate,
         "dias_restantes": (date.fromisoformat(l.licenca_ate) - hoje).days if l.licenca_ate else None,
         "situacao": situacao_assinatura(l.licenca_ate, hoje)}
        for l in db.query(Loja).order_by(Loja.chave_loja).all()]}


# ------------------------------------------------------------ atualizações
@app.get("/v1/atualizacoes")
def atualizacoes(versao: str = Query(..., max_length=20), acesso: Acesso = Depends(autenticar),
                 db: Session = Depends(get_db)):
    """O que há de novo para um PDV na `versao` informada: as versões mais novas publicadas, da mais nova para a
    mais antiga, com as notas. `critica` diz se alguma delas é correção que não deve esperar."""
    if not valida(versao):
        raise HTTPException(status_code=422, detail="versão inválida")
    novas = sorted((v for v in db.query(Versao).all() if mais_nova(v.versao, versao)),
                   key=lambda v: chave(v.versao), reverse=True)
    return {
        "versao_atual": versao,
        "disponivel": bool(novas),
        "ultima": novas[0].versao if novas else None,
        "critica": any(v.critica for v in novas),
        "url_download": next((v.url_download for v in novas if v.url_download), None),
        "versoes": [{"versao": v.versao, "notas": v.notas, "critica": bool(v.critica), "publicada_em": v.publicada_em}
                    for v in novas[:20]],
    }


# ------------------------------------------------------------- licença
def semente_licenca() -> Optional[bytes]:
    """Chave privada do fornecedor (a mesma de tools.gerar_licenca): PDV_LICENCA_CHAVE ou ~/.pdv-casa/licenca_privada.key."""
    arquivo = Path(os.environ.get("PDV_LICENCA_CHAVE") or Path.home() / ".pdv-casa" / "licenca_privada.key")
    try:
        semente = bytes.fromhex(arquivo.read_text(encoding="ascii").strip())
    except (OSError, ValueError):
        return None
    return semente if len(semente) == 32 else None


@app.get("/v1/licenca")
def licenca(acesso: Acesso = Depends(autenticar), db: Session = Depends(get_db)):
    """Código de licença da loja do token, válido até a data paga (`python -m backend.lojas assinatura`). O PDV renova
    sozinho com ele; se a loja não pagou, a data não avança e a licença vence normalmente no caixa."""
    if acesso.admin:
        raise HTTPException(status_code=403, detail="Use o token da loja.")
    loja = db.query(Loja).filter(Loja.chave_loja == acesso.loja).first()
    from backend.licencas_fornecedor import renovar_ponte
    from backend.avisos_fornecedor import disparar_em_segundo_plano
    disparar_em_segundo_plano()                   # resumo diário ao fornecedor; não atrasa a resposta
    renovar_ponte(db, loja.chave_loja)
    publicada = _ponte.licenca_legado(db, loja.chave_loja)
    if publicada is not None:       # ponte local ou emissão na nuvem explicitamente habilitada pelo fornecedor
        return publicada
    if not loja.licenca_ate:
        raise HTTPException(status_code=404, detail="Nenhuma assinatura registrada para esta loja.")
    ate = date.fromisoformat(loja.licenca_ate)
    hoje = date.today()
    if ate <= hoje:
        raise HTTPException(status_code=409, detail=f"Assinatura paga até {ate.strftime('%d/%m/%Y')}: renove com o fornecedor.")
    semente = semente_licenca()
    if semente is None or ed25519.chave_publica(semente).hex() != licenca_pdv.CHAVE_PUBLICA_HEX:
        log.error("Licença pedida pela loja %s, mas a nuvem não tem a chave privada do fornecedor certa.", loja.chave_loja)
        raise HTTPException(status_code=503, detail="A nuvem não está configurada para emitir licenças.")
    from backend.licencas_fornecedor import assinar_ate, edicao_da_loja
    codigo, expira = assinar_ate(semente, loja.chave_loja, ate, edicao_da_loja(loja), hoje)
    return {"codigo": codigo, "expira_em": expira}


# ------------------------------------------------------- painel do dono
# Opcional por loja (Configurações > Nuvem > painel_dono no PDV): vendas, caixa e estoque para o celular do dono, em
# /painel/. Fica em backend/painel.py; recebe daqui o modelo de loja e a autenticação por token.
from backend import painel as _painel   # noqa: E402  (depois de Loja e autenticar existirem)

_painel.instalar(app, Loja, autenticar)

# Notas de compra que o dono sobe pelo painel e o caixa da loja busca (backend/notas_dono.py).
from backend import notas_dono as _notas_dono  # noqa: E402

_notas_dono.instalar(app, Loja, autenticar)

# Dono com várias lojas: vincular, ver o resumo de todas e trocar de loja no mesmo painel (backend/painel_lojas.py).
from backend import painel_lojas as _painel_lojas  # noqa: E402

_painel_lojas.instalar(app, Loja)
_painel_usuarios.instalar(app, Loja)
_contador.instalar(app, Loja)
_bandeira2.instalar(app, Loja)
_recados.instalar(app, Loja)

# Notificação no celular do dono e do fornecedor (backend/avisos_celular.py).
from backend import avisos_celular as _avisos_celular  # noqa: E402

_avisos_celular.instalar(app)

# Quanto do que vendeu é mercadoria, taxa, despesa e lucro (backend/separacao.py).
from backend import separacao as _separacao  # noqa: E402

_separacao.instalar(app)

# Caixas separados com o cadastro igual: produto e preço valendo na rede toda (backend/rede_produtos.py).
from backend import (aplicativos as _aplicativos, base_produtos as _base_produtos, marcas as _marcas,  # noqa: E402
                     novidades_web as _novidades_web)

_aplicativos.instalar(app)
_novidades_web.instalar(app)
_base_produtos.instalar(app, autenticar)
_marcas.instalar(app)

from backend import rede_produtos as _rede_produtos  # noqa: E402

_rede_produtos.instalar(app)

# Retaguarda na nuvem: espelho dos cadastros e fila de alterações que o caixa aplica (backend/retaguarda.py).
from backend import retaguarda as _retaguarda  # noqa: E402

_retaguarda.instalar(app, Loja, autenticar)

# XMLs da NFC-e (emissão própria): cópia na nuvem e ZIP do mês para o contador (backend/nfce_xmls.py).
from backend import nfce_xmls as _nfce_xmls  # noqa: E402

_nfce_xmls.instalar(app, Loja, autenticar)

# Vendas de teste apagadas no caixa ou pelo painel, com a senha de segurança do dono (backend/vendas_teste.py).
from backend import vendas_teste as _vendas_teste  # noqa: E402

_vendas_teste.instalar(app, Loja)

# IA nos caixas (recurso pago, ligado por loja na central): backend/ia.py. A chave da API fica só na nuvem.
from backend import ia as _ia  # noqa: E402
_ia.instalar(app, autenticar)

# Copiloto (conversa com IA que consulta a loja e propõe alterações confirmadas na tela): backend/copiloto.py.
from backend import copiloto as _copiloto  # noqa: E402
_copiloto.instalar(app, autenticar)

# Insta-BDelivery ligado pela central (implantação e liberação da IA da vitrine): backend/insta.py.
from backend import insta as _insta  # noqa: E402
_insta.instalar(app)

# Backup do caixa na nuvem para recuperar a loja num computador novo: backend/backup_nuvem.py.
from backend import backup_nuvem as _backup_nuvem  # noqa: E402
_backup_nuvem.instalar(app, autenticar)

_ponte.instalar(app, Loja, hash_token)

# Porteiro no celular pelo 4G: retrato das comandas abertas e a mesma página em /porteiro/.
from backend import porteiro as _porteiro_nuvem  # noqa: E402

_porteiro_nuvem.instalar(app, Loja, autenticar)

# Cardápio digital, só consulta: o caixa publica o catálogo e o QR da mesa abre /cardapio/.
from backend import cardapio as _cardapio  # noqa: E402

_cardapio.instalar(app, Loja, autenticar)

# Atualização do programa Windows: manifesto assinado por edição. O binário fica num HTTPS público.
from backend import atualizacao_remota as _atualizacao_remota  # noqa: E402

_atualizacao_remota.instalar_no_app(app, autenticar)

from backend import central_fornecedor as _central_fornecedor  # noqa: E402

_central_fornecedor.instalar(app, Loja)

# Senha de gerente esquecida: o caixa busca a liberação que a central assinou (backend/recuperacao_senha.py).
from backend import recuperacao_senha as _recuperacao_senha  # noqa: E402

_recuperacao_senha.instalar(app, autenticar)

# WhatsApp Business: só recebe o webhook da Meta e lista a caixa de entrada (backend/whatsapp.py).
_whatsapp.instalar(app)

# Site de vendas na mesma API: / e /site. Rotas explícitas, sem montar arquivo na raiz.
from backend import site as _site  # noqa: E402

_site.instalar(app)

from backend.seguranca_http import instalar as _instalar_seguranca_http  # noqa: E402

_instalar_seguranca_http(app)
