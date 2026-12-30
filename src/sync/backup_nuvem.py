"""Backup do caixa na nuvem: manda o backup local mais novo (o mesmo arquivo de Utilitários > Backup) compactado, e
recupera a loja inteira num computador novo.

Envio: no máximo a cada INTERVALO_HORAS, sempre que há um backup local mais novo que o último enviado (o caixa faz
backup na troca de turno, na saída e no início). Caixa adicional (banco remoto) não envia: o banco é do principal.
Recuperação: baixa da nuvem, confere o SHA-256 e o banco, mantém o endereço, o token e a licença desta instalação e
marca a restauração para o próximo início (o mesmo caminho do backup local, com cópia de segurança do banco atual).

Chave do backup: a nuvem guarda uma por loja e o caixa pede antes de cifrar e antes de abrir (`_chave_da_nuvem`). Ela
não muda com o código de instalação, então o computador novo, instalado com um código novo, abre o backup do antigo.
Até a 1.14.65 a chave era o token da loja: esses backups só abrem com o token daquela época, e por isso a recuperação
aceita o código de instalação antigo (`CodigoAntigoNecessario`).
"""
from __future__ import annotations

import gzip
import hashlib
import logging
import shutil
import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from src.core import formatacao as fmt
from src.core.erros import ErroNegocio

log = logging.getLogger("pdv.backup_nuvem")

INTERVALO_HORAS = 3
CHAVE_ULTIMO = "backup_nuvem_ultimo"          # quando a nuvem confirmou
CHAVE_ARQUIVO = "backup_nuvem_arquivo"        # nome do último arquivo enviado
CHAVE_ERRO = "backup_nuvem_erro"
CHAVE_MODO = "backup_nuvem_modo"              # com que chave foi a última tentativa ("1" token, "2" chave da loja)
MODO_TOKEN, MODO_CHAVE_DA_LOJA = "1", "2"
# O que é desta instalação e não pode voltar antigo junto com o banco recuperado.
CHAVES_DA_INSTALACAO = ("api_url", "api_token", "chave_loja", "painel_dono", "licenca_token", "licenca_ultimo_uso")


def configurado(banco) -> bool:
    return (not getattr(banco, "remoto", False) and banco.caminho != ":memory:"
            and bool((banco.cfg("api_url") or "").strip()) and bool((banco.cfg("api_token") or "").strip()))


def _mais_novo(banco) -> Path | None:
    from src.controllers.utilitario_controller import UtilitarioController
    backups = [p for p in UtilitarioController(banco).listar_backups() if "recuperado" not in p.name
               and "nuvem" not in p.name]
    return max(backups, key=lambda p: p.stat().st_mtime) if backups else None


def ha_pendente(banco) -> bool:
    if not configurado(banco):
        return False
    novo = _mais_novo(banco)
    if novo is None:
        return False
    if not banco.cfg(CHAVE_MODO):
        return True          # o último envio foi de uma versão que cifrava com o token: manda já um que sobrevive à troca
    if novo.name == banco.cfg(CHAVE_ARQUIVO):
        return False
    ultimo = banco.cfg(CHAVE_ULTIMO)
    if not ultimo:
        return True
    try:
        horas = (datetime.fromisoformat(fmt.agora()) - datetime.fromisoformat(ultimo)).total_seconds() / 3600
    except ValueError:
        return True
    return horas >= INTERVALO_HORAS


def _base(banco) -> tuple[str, dict] | None:
    """Endereço e cabeçalho, ou None se o endereço não pode receber o token (HTTP público)."""
    from src.core.endereco_nuvem import autorizar
    from src.sync.painel_envio import _base_nuvem
    base = _base_nuvem(banco.cfg("api_url"))
    cabecalho = autorizar(base, banco.cfg("api_token"))
    if cabecalho is None:
        return None
    return base, cabecalho


def _esquema(caminho: Path) -> int:
    conexao = sqlite3.connect(f"file:{caminho}?mode=ro", uri=True)
    try:
        return int(conexao.execute("PRAGMA user_version").fetchone()[0])
    finally:
        conexao.close()


SEM_CHAVE_NA_NUVEM = (404, 409, 422)          # nuvem antiga (sem a rota) ou servidor sem a chave da licença


def _chave_da_nuvem(base: str, cabecalho: dict, http) -> str | None:
    """A chave dos backups desta loja, guardada na nuvem. None só quando a nuvem diz que não tem chave: aí o backup
    segue com o token. Qualquer outra resposta é falha (ErroNegocio): cifrar com o token por causa de um tropeço do
    servidor deixaria o backup preso ao código de instalação de hoje sem ninguém saber."""
    r = http.get(f"{base}/v1/backup/chave", headers=cabecalho, timeout=(5, 30))
    if r.status_code in SEM_CHAVE_NA_NUVEM:
        return None
    if r.status_code != 200:
        raise ErroNegocio(f"A nuvem não entregou a chave do backup (HTTP {r.status_code}). Tente de novo.")
    try:
        chave = r.json().get("chave")
    except (ValueError, AttributeError):
        chave = None
    if not isinstance(chave, str) or len(chave) < 32:
        raise ErroNegocio("A nuvem mandou uma chave de backup inválida. Tente de novo.")
    return chave


def enviar(banco, http=None) -> bool:
    """Manda o backup local mais novo. Devolve True se a nuvem confirmou. Erro de rede vira aviso, não exceção."""
    if not ha_pendente(banco):
        return False
    arquivo = _mais_novo(banco)
    if http is None:
        import requests as http
    acesso = _base(banco)
    if acesso is None:
        banco.cfg_set(CHAVE_ERRO, f"{fmt.agora()} o endereço da nuvem precisa ser HTTPS")
        return False
    base, cabecalho = acesso
    try:
        try:
            chave = _chave_da_nuvem(base, cabecalho, http)
        except ErroNegocio:
            banco.cfg_set(CHAVE_ERRO, f"{fmt.agora()} a nuvem não entregou a chave do backup")
            return False
        modo = MODO_CHAVE_DA_LOJA if chave else MODO_TOKEN
        with tempfile.TemporaryDirectory(prefix="willpdv_backup_nuvem_") as pasta:
            gz = Path(pasta) / "backup.db.gz"
            with open(arquivo, "rb") as origem, gzip.open(gz, "wb", compresslevel=6) as destino:
                shutil.copyfileobj(origem, destino, 1024 * 1024)
            claro = gz.read_bytes()
        from src.core import backup_seguro
        dados = backup_seguro.criptografar_bytes(claro, chave or banco.cfg("api_token").strip())
        feito_em = datetime.fromtimestamp(arquivo.stat().st_mtime).strftime("%Y-%m-%d %H:%M:%S")
        r = http.post(f"{base}/v1/backup", data=dados, timeout=(5, 180), headers={
            **cabecalho, "Content-Type": "application/octet-stream", "X-Backup-Feito-Em": feito_em,
            "X-Backup-Esquema": str(_esquema(arquivo)), "X-Backup-Cifrado": modo,
            "X-Backup-Bytes-Claros": str(len(claro)),
            "X-Backup-Sha256": hashlib.sha256(dados).hexdigest()})
    except OSError as e:
        banco.cfg_set(CHAVE_ERRO, f"{fmt.agora()} sem conexão com a nuvem")
        log.warning("Backup na nuvem: %s", e)
        return False
    # A nuvem respondeu: daqui em diante vale o intervalo normal, mesmo que ela tenha recusado (senão um backup grande
    # demais seria compactado, cifrado e enviado de novo a cada rodada).
    banco.cfg_set(CHAVE_MODO, modo)
    if r.status_code == 404:
        return False                                     # nuvem antiga: tenta de novo em outra rodada
    if r.status_code != 200:
        banco.cfg_set(CHAVE_ERRO, f"{fmt.agora()} a nuvem respondeu HTTP {r.status_code}")
        return False
    banco.cfg_set(CHAVE_ULTIMO, fmt.agora())
    banco.cfg_set(CHAVE_ARQUIVO, arquivo.name)
    banco.cfg_set(CHAVE_ERRO, "")
    log.info("Backup na nuvem: %s (%d bytes, chave %s)", arquivo.name, len(dados),
             "da loja" if modo == MODO_CHAVE_DA_LOJA else "do token")
    return True


def situacao(banco) -> tuple[str, str]:
    """(nível, texto) para Utilitários."""
    if getattr(banco, "remoto", False):
        return "ok", "Caixa adicional: o backup na nuvem é feito pelo caixa principal."
    if not configurado(banco):
        return "sem", "Backup na nuvem desligado: este caixa não está ligado à nuvem."
    ultimo, erro = banco.cfg(CHAVE_ULTIMO), banco.cfg(CHAVE_ERRO)
    if not ultimo:
        return "aviso", "Backup na nuvem: ainda não enviado. " + (f"Último problema: {erro}." if erro else "")
    texto = f"Backup na nuvem: último enviado em {fmt.fmt_datahora(ultimo)}."
    return ("aviso", texto + f" Último problema: {erro}.") if erro else ("ok", texto)


def listar(banco, http=None) -> list[dict]:
    if not configurado(banco):
        raise ErroNegocio("Ligue este caixa à nuvem (código de instalação) para ver os backups da loja.")
    if http is None:
        import requests as http
    acesso = _base(banco)
    if acesso is None:
        raise ErroNegocio("O endereço da nuvem precisa ser HTTPS para ver os backups.")
    base, cabecalho = acesso
    try:
        r = http.get(f"{base}/v1/backup/lista", headers=cabecalho, timeout=(5, 30))
    except OSError as e:
        raise ErroNegocio("Sem conexão com a nuvem.") from e
    if r.status_code != 200:
        raise ErroNegocio(f"A nuvem não listou os backups (HTTP {r.status_code}).")
    return [b for b in (r.json().get("backups") or []) if isinstance(b, dict)]


def _identidade_do_caixa(banco, conexao) -> dict:
    """O caixa continua sendo o mesmo na central: a identidade é desta instalação, não do banco que voltou. A que veio
    no backup (a do computador antigo) entra na lista do que este caixa substitui, e ele se apresenta de novo à nuvem,
    que então tira o antigo da lista de caixas em vez de mostrar os dois."""
    from src.sync import painel_envio as painel

    def do_backup(chave: str) -> str:
        linha = conexao.execute("SELECT valor FROM config WHERE chave = ?", (chave,)).fetchone()
        return (linha[0] or "").strip() if linha else ""

    daqui, antigo = banco.cfg(painel.CHAVE_CAIXA_ID).strip(), do_backup(painel.CHAVE_CAIXA_ID)
    substitui = [i for i in do_backup(painel.CHAVE_CAIXA_SUBSTITUI).split(",") if i.strip()]
    valores = {painel.CHAVE_CAIXA_APRESENTADO: ""}
    if daqui:
        if antigo and antigo != daqui:
            substitui.append(antigo)
        valores[painel.CHAVE_CAIXA_ID] = daqui
        valores[painel.CHAVE_CAIXA_COMPUTADOR] = banco.cfg(painel.CHAVE_CAIXA_COMPUTADOR)
    valores[painel.CHAVE_CAIXA_SUBSTITUI] = ",".join(
        list(dict.fromkeys(i for i in substitui if i != daqui))[-painel.MAX_SUBSTITUIDOS:])
    return valores


RECENTES = 5


def recomendado(backups: list[dict]) -> dict | None:
    """Qual backup da lista (do mais novo ao mais velho) recuperar: o mais novo, a não ser que ele seja o banco quase
    vazio de um caixa recém-instalado. Banco com menos da metade do maior entre os últimos é isso; aí vale o mais novo
    dos que têm a loja dentro."""
    recentes = backups[:RECENTES]
    maior = max((int(b.get("tamanho_banco") or 0) for b in recentes), default=0)
    return next((b for b in recentes if int(b.get("tamanho_banco") or 0) * 2 >= maior), None)


def para_caixa_novo(banco, http=None) -> dict | None:
    """O backup a recuperar, quando este caixa acabou de ser instalado (ainda sem venda nenhuma): é a hora de oferecer
    a recuperação, antes de alguém começar a vender num banco vazio. Sem rede, sem backup ou caixa que já tem
    movimento: None, e nada é oferecido."""
    if not configurado(banco) or banco.valor("SELECT 1 FROM vendas LIMIT 1", (), 0):
        return None
    try:
        return recomendado(listar(banco, http))
    except ErroNegocio:
        return None


def _manter_instalacao(banco, recuperado: Path) -> None:
    """Grava no banco recuperado o endereço, o token e a licença desta instalação (o código de instalação novo), e a
    identidade deste caixa na nuvem."""
    valores = {c: banco.cfg(c) for c in CHAVES_DA_INSTALACAO if (banco.cfg(c) or "").strip()}
    conexao = sqlite3.connect(recuperado)
    try:
        valores.update(_identidade_do_caixa(banco, conexao))
        # O que o backup diz do último envio à nuvem é do caixa antigo: este manda o dele assim que fizer um backup.
        valores.update({CHAVE_ULTIMO: "", CHAVE_ARQUIVO: "", CHAVE_ERRO: "", CHAVE_MODO: banco.cfg(CHAVE_MODO)})
        with conexao:
            for chave, valor in valores.items():
                conexao.execute("INSERT INTO config(chave, valor) VALUES (?, ?) "
                                "ON CONFLICT(chave) DO UPDATE SET valor = excluded.valor", (chave, valor))
    finally:
        conexao.close()


class CodigoAntigoNecessario(ErroNegocio):
    """O backup foi cifrado com o token que a loja tinha antes: só abre com o código de instalação daquela época."""


def _token_do_codigo(texto: str) -> str:
    """O token dentro de um código de instalação colado (ou o próprio token, se foi isso que colaram)."""
    from src.core import codigo_instalacao
    if codigo_instalacao.parece_codigo(texto):
        return codigo_instalacao.ler(texto)["token"]
    return "".join((texto or "").split())


def _abrir(banco, dados: bytes, modo: str, base: str, cabecalho: dict, http, codigo_antigo: str | None) -> bytes:
    """Decifra o backup com a chave que serve para ele: a da loja (guardada na nuvem), o token de agora ou o de um código
    de instalação antigo."""
    from src.core import backup_seguro
    senhas = []
    if modo == MODO_CHAVE_DA_LOJA:
        try:
            senhas.append(_chave_da_nuvem(base, cabecalho, http))
        except OSError as e:
            raise ErroNegocio("Sem conexão com a nuvem para buscar a chave do backup.") from e
    if codigo_antigo and codigo_antigo.strip():
        senhas.append(_token_do_codigo(codigo_antigo))
    senhas.append(banco.cfg("api_token").strip())
    for senha in dict.fromkeys(s for s in senhas if s):
        try:
            return backup_seguro.descriptografar_bytes(dados, senha)
        except ValueError:                      # chave errada (ou curta demais para ser uma): tenta a próxima
            continue
    if modo == MODO_CHAVE_DA_LOJA:
        raise ErroNegocio("Não consegui abrir este backup com a chave guardada na nuvem. Tente outro backup da lista "
                          "e chame o suporte.")
    if codigo_antigo and codigo_antigo.strip():
        raise ErroNegocio("O código informado não abre este backup. Tem de ser o código de instalação que a loja usava "
                          "na data dele.")
    raise CodigoAntigoNecessario(
        "Este backup é de antes da troca do código de instalação da loja e só abre com o código antigo (o que estava "
        "em uso na data dele, começa com WILL1-).")


def restaurar(banco, backup_id: int, operador_id: int | None = None, http=None, codigo_antigo: str | None = None) -> str:
    """Baixa o backup da nuvem e marca a restauração para o próximo início. Devolve a data do backup. Backup cifrado
    com um token anterior levanta `CodigoAntigoNecessario`: chame de novo com `codigo_antigo`."""
    from src.controllers.utilitario_controller import UtilitarioController
    from src.database import protecao
    from src.database import esquema
    if not configurado(banco):
        raise ErroNegocio("Ligue este caixa à nuvem (código de instalação) antes de recuperar o backup.")
    if http is None:
        import requests as http
    acesso = _base(banco)
    if acesso is None:
        raise ErroNegocio("O endereço da nuvem precisa ser HTTPS para recuperar o backup.")
    base, cabecalho = acesso
    try:
        r = http.get(f"{base}/v1/backup/{int(backup_id)}", headers=cabecalho, timeout=(5, 300))
    except OSError as e:
        raise ErroNegocio("Sem conexão com a nuvem para baixar o backup.") from e
    if r.status_code != 200:
        raise ErroNegocio(f"A nuvem não entregou o backup (HTTP {r.status_code}).")
    dados = r.content
    if hashlib.sha256(dados).hexdigest() != (r.headers.get("X-Backup-Sha256") or "").lower():
        raise ErroNegocio("O backup chegou incompleto. Tente de novo.")
    from src.core import backup_seguro
    if dados.startswith(backup_seguro.CABECALHO):
        modo = (r.headers.get("X-Backup-Cifrado") or MODO_TOKEN).strip()
        dados = _abrir(banco, dados, modo, base, cabecalho, http, codigo_antigo)
    util = UtilitarioController(banco, operador_id)
    try:
        with tempfile.TemporaryDirectory(prefix="willpdv_recuperar_nuvem_") as pasta:
            recuperado = Path(pasta) / "recuperado.db"
            with gzip.open(__import__("io").BytesIO(dados)) as origem, open(recuperado, "wb") as destino:
                shutil.copyfileobj(origem, destino, 1024 * 1024)
            if not protecao.backup_valido(recuperado):
                raise ErroNegocio("O backup da nuvem não é um banco válido do caixa.")
            if _esquema(recuperado) > esquema.VERSAO_ESQUEMA:
                raise ErroNegocio("Este backup é de uma versão mais nova do programa. Atualize e tente de novo.")
            _manter_instalacao(banco, recuperado)
            destino = util.pasta_backup()
            destino.mkdir(parents=True, exist_ok=True)
            local = destino / f"loja_offline-recuperado-nuvem-{uuid4().hex}.db"
            shutil.copyfile(recuperado, local)
    except (OSError, EOFError, sqlite3.Error) as e:
        raise ErroNegocio(f"Não foi possível preparar o backup da nuvem: {e}") from e
    try:
        util.pedir_restauracao(str(local))
    except BaseException:
        local.unlink(missing_ok=True)
        raise
    banco.log("backup_nuvem_restaurar", r.headers.get("X-Backup-Feito-Em", ""), operador_id)
    return r.headers.get("X-Backup-Feito-Em", "")
