"""Troca rápida da versão: prepara a versão nova com o caixa vendendo e troca o programa em segundos.

Como funciona (Windows, programa instalado):
1. O caixa baixa o pacote rápido (a pasta do programa em .zip, com assinatura própria) e pede à tarefa do SISTEMA
   para **preparar**: ela confere tudo, extrai a versão nova em `<Programa>.proxima` (ao lado da pasta do programa, em
   Arquivos de Programas, onde só o administrador escreve) e guarda uma cópia da versão atual em `<Programa>.anterior`.
   O caixa continua vendendo o tempo todo.
2. Na hora certa (sem venda aberta; com o turno fechado ou o caixa parado na tela de entrada), o caixa pede para
   **trocar**: a tarefa fecha o programa, copia a pasta preparada por cima (segundos, não o minuto do instalador),
   confere se a versão nova abre e, se não abrir, devolve a cópia anterior. O programa reabre sozinho.
3. Se a central recolher uma versão com problema, o caixa pede para **voltar**: a tarefa devolve `<Programa>.anterior`.

Sem o pacote rápido (publicação antiga) ou se algo falhar na preparação, vale o instalador, como sempre.
O lado do SISTEMA não confia na pasta de pedidos (o usuário pode alterá-la): confere a assinatura do pacote e do zip,
a edição, a versão e o SHA-256; a pasta preparada fica onde o usuário comum não escreve.
"""
from __future__ import annotations

import json
import logging
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

from src.atualizacao import tarefa
from src.atualizacao.manifesto import CAMPOS, CAMPOS_ZIP, conferir, conferir_zip
from src.versao import mais_nova, valida

log = logging.getLogger("pdv.atualizacao")

MARCA = "versao-preparada.txt"
LIMITE_ZIP = 1024 * 1024 * 1024          # 1 GB: o programa extraído tem poucas centenas de MB


def pasta_proxima(programa: Path) -> Path:
    return programa.parent / (programa.name + ".proxima")


def pasta_anterior(programa: Path) -> Path:
    return programa.parent / (programa.name + ".anterior")


def zip_valido(pacote: dict, publica_hex: str | None = None) -> bool:
    if not isinstance(pacote, dict):
        return False
    return conferir_zip(pacote, publica_hex) if publica_hex else conferir_zip(pacote)


def versao_preparada(programa: Path) -> str:
    """A versão que está pronta em `<Programa>.proxima` (o operador consegue ler, só não alterar)."""
    try:
        return (pasta_proxima(programa) / MARCA).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def versao_anterior(programa: Path) -> str:
    try:
        return (pasta_anterior(programa) / MARCA).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def tem_anterior(programa: Path, exe: str) -> bool:
    return (pasta_anterior(programa) / exe).is_file()


# ------------------------------------------------------------------ lado do operador (sem administrador)
def montar_pedido(modo: str, pacote: dict | None, zip_arquivo: Path | None = None, pasta: Path | None = None) -> tuple[Path, str]:
    """Grava o pedido para a tarefa. Devolve (pasta, id)."""
    if modo not in tarefa.MODOS_RAPIDOS:
        raise ValueError("Modo de troca inválido.")
    pasta = pasta or tarefa.pasta_pedidos()
    pasta.mkdir(parents=True, exist_ok=True)
    ident = secrets.token_hex(8)
    for antigo in pasta.glob("resultado-*.txt"):
        antigo.unlink(missing_ok=True)
    dados: dict = {"modo": modo, "id": ident}
    if pacote is not None:
        dados.update({campo: pacote[campo] for campo in CAMPOS})
        dados["assinatura"] = pacote["assinatura"]
    if modo == "preparar":
        if zip_arquivo is None or pacote is None:
            raise ValueError("Preparar exige o pacote rápido.")
        dados.update({campo: pacote[campo] for campo in CAMPOS_ZIP})
        dados["assinatura_zip"] = pacote["assinatura_zip"]
        temporario = pasta / (tarefa.PACOTE_ZIP + ".parcial")
        shutil.copyfile(zip_arquivo, temporario)
        temporario.replace(pasta / tarefa.PACOTE_ZIP)
    (pasta / tarefa.PEDIDO).write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
    return pasta, ident


def ler_resultado(ident: str, pasta: Path | None = None) -> str:
    """O que a tarefa respondeu ao pedido (vazio enquanto não terminou)."""
    if not ident:
        return ""
    arquivo = tarefa.arquivo_resultado(pasta or tarefa.pasta_pedidos(), ident)
    try:
        return arquivo.read_text(encoding="utf-8").strip() if arquivo.is_file() else ""
    except OSError:
        return ""


def pedir_preparo(zip_arquivo: Path, pacote: dict, iniciar=None) -> str:
    """Pede à tarefa para preparar a versão nova. O caixa segue vendendo. Devolve o id do pedido ("" se não deu)."""
    if not (getattr(sys, "frozen", False) and os.name == "nt"):
        return ""
    pasta, ident = montar_pedido("preparar", pacote, zip_arquivo)
    if not (iniciar or tarefa.pedir_ao_windows)():
        for nome in (tarefa.PEDIDO, tarefa.PACOTE_ZIP):
            (pasta / nome).unlink(missing_ok=True)
        return ""
    return ident


def disparar_troca(pacote: dict, modo: str = "trocar", iniciar=None) -> str:
    """Pede a troca (ou a volta) e deixa o script de espera reabrindo o programa. Devolve o id do pedido."""
    pasta, ident = montar_pedido(modo, pacote if modo == "trocar" else None)
    programa = Path(sys.executable).resolve().parent
    espera = pasta / f"esperar-{ident}.cmd"
    espera.write_text(tarefa.script_espera(pasta, ident, programa, Path(sys.executable).name, minutos=10),
                      encoding="utf-8", newline="")
    if not (iniciar or tarefa.pedir_ao_windows)():
        espera.unlink(missing_ok=True)
        (pasta / tarefa.PEDIDO).unlink(missing_ok=True)
        raise RuntimeError("A tarefa de atualização do Windows não iniciou.")
    subprocess.Popen(["cmd", "/c", str(espera)], close_fds=True,
                     creationflags=getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return ident


# ------------------------------------------------------------------ lado do SISTEMA (tarefa agendada)
def _ler(pasta: Path) -> dict:
    try:
        pedido = json.loads((pasta / tarefa.PEDIDO).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        raise tarefa.PedidoRecusado("sem pedido válido") from None
    if not isinstance(pedido, dict) or not tarefa._ID.match(str(pedido.get("id") or "")):
        raise tarefa.PedidoRecusado("pedido sem identificação")
    return pedido


def _conferir_versao(pedido: dict, versao_instalada: str, edicao: str, publica_hex: str | None) -> None:
    if not (conferir(pedido, publica_hex) if publica_hex else conferir(pedido)):
        raise tarefa.PedidoRecusado("assinatura inválida")
    if pedido["edicao"] != edicao:
        raise tarefa.PedidoRecusado(f"pacote de outra edição ({pedido['edicao']})")
    if not valida(str(pedido["versao"])) or not mais_nova(pedido["versao"], versao_instalada):
        raise tarefa.PedidoRecusado(f"a versão {pedido['versao']} não é mais nova que a instalada ({versao_instalada})")


def _extrair(zip_arquivo: Path, destino: Path, exe: str) -> None:
    """Extrai para uma pasta temporária ao lado e só então troca o nome: nunca deixa meia pasta preparada."""
    parcial = destino.parent / (destino.name + ".parcial")
    shutil.rmtree(parcial, ignore_errors=True)
    parcial.mkdir(parents=True)
    with zipfile.ZipFile(zip_arquivo) as arquivo:
        total = 0
        for item in arquivo.infolist():
            nome = item.filename.replace("\\", "/")
            if nome.startswith("/") or ".." in nome.split("/"):
                raise tarefa.PedidoRecusado("o pacote tem um caminho inválido")
            total += item.file_size
            if total > LIMITE_ZIP:
                raise tarefa.PedidoRecusado("o pacote extraído é grande demais")
        arquivo.extractall(parcial)
    raiz = parcial
    if not (raiz / exe).is_file():                  # o zip do build traz a pasta do programa dentro (WillPDV\...)
        internas = [p for p in parcial.iterdir() if p.is_dir() and (p / exe).is_file()]
        if len(internas) != 1:
            shutil.rmtree(parcial, ignore_errors=True)
            raise tarefa.PedidoRecusado(f"o pacote não tem o {exe}")
        raiz = internas[0]
    shutil.rmtree(destino, ignore_errors=True)
    raiz.replace(destino)
    shutil.rmtree(parcial, ignore_errors=True)


def preparar(pasta: Path, programa: Path, exe: str, versao_instalada: str, edicao: str,
             publica_hex: str | None = None) -> str:
    """Confere o pedido, extrai a versão nova em `.proxima` e copia a atual para `.anterior`. Devolve a versão."""
    pedido = _ler(pasta)
    _conferir_versao(pedido, versao_instalada, edicao, publica_hex)
    if not zip_valido(pedido, publica_hex):
        raise tarefa.PedidoRecusado("assinatura do pacote rápido inválida")
    zip_arquivo = pasta / tarefa.PACOTE_ZIP
    # Copia para uma pasta só do SISTEMA antes de conferir: o usuário não consegue trocar o arquivo no meio.
    temporaria = Path(tempfile.mkdtemp(prefix="preparo-"))
    try:
        copia = temporaria / "pacote.zip"
        try:
            shutil.copyfile(zip_arquivo, copia)
        except OSError:
            raise tarefa.PedidoRecusado("o pacote rápido não está na pasta do pedido") from None
        if copia.stat().st_size != int(pedido["zip_tamanho"]) or \
                tarefa._sha256(copia).lower() != str(pedido["zip_sha256"]).lower():
            raise tarefa.PedidoRecusado("o pacote rápido não confere com a assinatura")
        proxima = pasta_proxima(programa)
        _extrair(copia, proxima, exe)
        (proxima / MARCA).write_text(str(pedido["versao"]) + "\n", encoding="utf-8")
    finally:
        shutil.rmtree(temporaria, ignore_errors=True)
    anterior = pasta_anterior(programa)                 # a cópia que volta se a nova não abrir
    shutil.rmtree(anterior, ignore_errors=True)
    shutil.copytree(programa, anterior)
    (anterior / MARCA).write_text(versao_instalada + "\n", encoding="utf-8")
    for nome in (tarefa.PEDIDO, tarefa.PACOTE_ZIP):
        (pasta / nome).unlink(missing_ok=True)
    return str(pedido["versao"])


def script_troca(origem: Path, programa: Path, anterior: Path, exe: str, esperada: str, resultado: Path,
                 confirmacao: Path, volta: bool = False) -> str:
    """Fecha o programa, copia a pasta preparada por cima, confere se a versão nova abre e, se não, devolve a anterior.
    `volta`: a origem já é a cópia anterior (central recolheu a versão); não confere versão, só copia."""
    def q(caminho: Path) -> str:
        return str(caminho).replace('"', "").replace("%", "%%")
    copiar = (f'robocopy "{q(origem)}" "{q(programa)}" /E /IS /IT /R:5 /W:2 /NFL /NDL /NJH /NJS /NP '
              f'/XF {MARCA} >nul')
    restaurar = (f'robocopy "{q(anterior)}" "{q(programa)}" /E /IS /IT /R:5 /W:2 /NFL /NDL /NJH /NJS /NP '
                 f'/XF {MARCA} >nul')
    fechar = [
        "ping -n 3 127.0.0.1 >nul",                     # deixa a tarefa (este mesmo .exe) terminar
        f'taskkill /IM "{exe}" >nul 2>&1',              # pede para fechar
        "ping -n 6 127.0.0.1 >nul",
        f'taskkill /F /IM "{exe}" >nul 2>&1',           # sem venda aberta: o que sobrou é fechado à força
        "ping -n 3 127.0.0.1 >nul",
    ]
    if volta:
        return "\r\n".join(["@echo off", "chcp 65001 >nul", "setlocal DisableDelayedExpansion", *fechar,
                            copiar, "if errorlevel 8 goto falha",
                            f'echo revertida>"{q(resultado)}"', "exit /b 0", ":falha",
                            f'echo falha_na_restauracao>"{q(resultado)}"', "exit /b 2"]) + "\r\n"
    return "\r\n".join([
        "@echo off", "chcp 65001 >nul", "setlocal DisableDelayedExpansion", *fechar,
        f'if exist "{q(confirmacao)}" del /Q "{q(confirmacao)}"',
        copiar, "if errorlevel 8 goto restaurar",
        "cmd /d /c exit 0",                             # robocopy deixa errorlevel 1 (copiou): zera antes de conferir
        f'call "{q(programa / exe)}" --confirmar-atualizacao "{esperada}" "{q(confirmacao)}" --sem-banco',
        "if errorlevel 1 goto restaurar",
        f'if not exist "{q(confirmacao)}" goto restaurar',
        f'findstr /X /L /C:"{esperada}" < "{q(confirmacao)}" >nul',
        "if errorlevel 1 goto restaurar",
        f'rmdir /S /Q "{q(origem)}"',
        f'echo instalada>"{q(resultado)}"',
        "exit /b 0", ":restaurar",
        restaurar, "if errorlevel 8 goto falha",
        f'echo restaurada>"{q(resultado)}"',
        "exit /b 1", ":falha",
        f'echo falha_na_restauracao>"{q(resultado)}"',
        "exit /b 2",
    ]) + "\r\n"


def preparar_troca(modo: str, pasta: Path, programa: Path, exe: str, versao_instalada: str, edicao: str,
                   publica_hex: str | None = None) -> tuple[Path, str]:
    """Confere o pedido de troca (ou volta) e grava o script numa pasta só do SISTEMA. Devolve (script, id)."""
    pedido = _ler(pasta)
    ident = pedido["id"]
    anterior = pasta_anterior(programa)
    if modo == "trocar":
        _conferir_versao(pedido, versao_instalada, edicao, publica_hex)
        if versao_preparada(programa) != str(pedido["versao"]) or not (pasta_proxima(programa) / exe).is_file():
            raise tarefa.PedidoRecusado(f"a versão {pedido['versao']} não está preparada")
        if not (anterior / exe).is_file():
            raise tarefa.PedidoRecusado("sem a cópia da versão atual para voltar se der erro")
        origem, esperada = pasta_proxima(programa), str(pedido["versao"])
    else:
        if not (anterior / exe).is_file():
            raise tarefa.PedidoRecusado("não há versão anterior guardada neste computador")
        origem, esperada = anterior, ""
    destino = Path(tempfile.mkdtemp(prefix="troca-"))
    script = destino / "trocar.cmd"
    script.write_text(script_troca(origem, programa, anterior, exe, esperada, tarefa.arquivo_resultado(pasta, ident),
                                   destino / "confirmacao.txt", volta=(modo == "voltar")),
                      encoding="utf-8", newline="")
    (pasta / tarefa.PEDIDO).unlink(missing_ok=True)
    return script, ident


def aplicar_como_sistema(modo: str, pasta: Path, programa: Path, exe: str, versao_instalada: str, edicao: str,
                         publica_hex: str | None = None, executar=None) -> int:
    """Lado da tarefa do SISTEMA para os três pedidos da troca rápida. Grava sempre o resultado para o caixa ler."""
    ident = "recusado"
    try:
        bruto = json.loads((pasta / tarefa.PEDIDO).read_text(encoding="utf-8-sig"))
        if isinstance(bruto, dict) and tarefa._ID.match(str(bruto.get("id") or "")):
            ident = bruto["id"]
    except (OSError, ValueError):
        pass
    resultado = tarefa.arquivo_resultado(pasta, ident)
    try:
        if modo == "preparar":
            versao = preparar(pasta, programa, exe, versao_instalada, edicao, publica_hex)
            resultado.write_text(f"preparada {versao}\n", encoding="utf-8")
            return 0
        script, _ = preparar_troca(modo, pasta, programa, exe, versao_instalada, edicao, publica_hex)
    except tarefa.PedidoRecusado as erro:
        pasta.mkdir(parents=True, exist_ok=True)
        resultado.write_text(f"recusada: {erro}\n", encoding="utf-8")
        log.warning("Troca rápida recusada (%s): %s.", modo, erro)
        return 1
    except Exception as erro:  # noqa: BLE001 - disco cheio, antivírus segurando arquivo...
        log.exception("Troca rápida falhou (%s).", modo)
        resultado.write_text(f"recusada: {type(erro).__name__}\n", encoding="utf-8")
        return 1
    # O script fecha todos os <Programa>.exe, inclusive este: quem copia e confere é o cmd, separado.
    (executar or subprocess.Popen)(["cmd", "/c", str(script)], creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                                   | getattr(subprocess, "CREATE_NO_WINDOW", 0), close_fds=True)
    return 0
