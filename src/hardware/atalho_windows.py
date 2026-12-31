"""Atalho na área de trabalho com o nome e o ícone da marca exclusiva do cliente ("E&A Superações").

O instalador cria o atalho com o nome técnico do programa; o do cliente nasce aqui, uma vez por marca, quando ela chega da
nuvem. Quem apagar o atalho não o vê voltar. Só no programa instalado, no Windows; em qualquer outro lugar não faz nada.
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

log = logging.getLogger("pdv.atalho")
TEMPO = 30
# Os textos entram pelo ambiente, nunca colados no script: nome com aspas ou cifrão não vira comando.
_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$pasta = $env:WILL_ATALHO_PASTA
if (-not $pasta) { $pasta = [Environment]::GetFolderPath('Desktop') }
$atalho = (New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $pasta ($env:WILL_ATALHO_NOME + '.lnk')))
$atalho.TargetPath = $env:WILL_ATALHO_ALVO
$atalho.WorkingDirectory = Split-Path -Parent $env:WILL_ATALHO_ALVO
$atalho.IconLocation = $env:WILL_ATALHO_ICONE + ',0'
$atalho.Save()
"""


def _nome_de_arquivo(nome: str) -> str:
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', " ", nome).strip(" .")[:60] or "Will"


def _icone(marca, destino: Path) -> Path:
    """O .ico que o Windows pede no atalho, feito do PNG da marca. Fica fora da pasta dela: se a marca sair, o atalho
    não perde o desenho."""
    from PIL import Image
    destino.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(marca.icone) as imagem:
        imagem.convert("RGBA").save(destino, format="ICO", sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 192)])
    return destino


def criar(marca, *, alvo: str | None = None, pasta: Path | None = None, executar=None) -> bool:
    """Cria (ou refaz) o atalho da marca. Devolve True quando criou agora."""
    guardado = marca.pasta.parent / "identidade"
    anotado = guardado / "atalho_marca.txt"
    try:
        if anotado.read_text(encoding="utf-8").strip() == marca.chave:
            return False
    except OSError:
        pass
    icone = _icone(marca, guardado / "atalho_marca.ico")
    ambiente = {**os.environ, "WILL_ATALHO_NOME": _nome_de_arquivo(marca.nome), "WILL_ATALHO_ICONE": str(icone),
                "WILL_ATALHO_ALVO": str(alvo or sys.executable), "WILL_ATALHO_PASTA": str(pasta or "")}
    r = (executar or subprocess.run)(
        ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", _SCRIPT],
        capture_output=True, text=True, timeout=TEMPO, env=ambiente,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if r.returncode != 0:
        raise RuntimeError((r.stderr or "").strip()[-200:] or "o PowerShell não criou o atalho")
    anotado.write_text(marca.chave, encoding="utf-8")
    return True


def criar_em_segundo_plano(marca) -> None:
    """O PowerShell leva um ou dois segundos: fora da linha da tela, e a falha dele só vai para o log."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return

    def trabalho():
        try:
            criar(marca)
        except Exception as erro:  # noqa: BLE001 - atalho é enfeite
            log.warning("Atalho da marca não criado: %s", str(erro)[:200])

    threading.Thread(target=trabalho, name="atalho-marca", daemon=True).start()
