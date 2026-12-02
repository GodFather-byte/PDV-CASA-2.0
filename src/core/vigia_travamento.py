"""Vigia de travamento da tela: descobre ONDE o caixa parou quando a tela congela.

A tela do caixa roda numa thread só (a do Qt). Se alguma coisa nela demora (rede, banco travado, uma janela de pergunta
escondida), a tela inteira para e o operador acaba fechando o programa. Esse travamento não vira erro: sem este vigia,
ninguém fica sabendo onde foi.

Como funciona:
  * a tela "bate o ponto" a cada segundo (`bater`, chamado por um QTimer);
  * uma thread à parte confere o ponto (`conferir`); se a tela ficou mais de `limite_s` sem bater, ela copia a pilha da
    thread da tela (o lugar exato onde parou) para um arquivo pequeno em logs/;
  * quando a tela volta, o episódio vai para a fila de erros do caixa (sobe no lote da nuvem, como os outros erros) e o
    arquivo some. Se o operador fechou o programa travado, o arquivo fica, e a próxima abertura registra o episódio
    como "fechado travado".

O vigia nunca grava no banco pela thread dele (o SQLite do caixa é da thread da tela): só escreve o arquivo.
Computador em suspensão não conta como travamento (a thread do vigia também para e percebe o salto).
"""
from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
import traceback
from datetime import datetime
from pathlib import Path

log = logging.getLogger("pdv.travamento")

LIMITE_S = 8.0                 # tela parada por mais que isto vira episódio
INTERVALO_S = 1.0              # a cada quanto a thread do vigia confere
REGRAVAR_S = 10.0              # enquanto parada, atualiza a duração no arquivo
MAX_QUADROS = 25               # linhas da pilha guardadas (as mais internas primeiro)
NOME_ARQUIVO = "travamento_pendente.json"
MODULO = "travamento"

_RAIZ = Path(__file__).resolve().parents[2]


def _caminho_curto(arquivo: str) -> str:
    """Só o caminho dentro do programa (src/ui_qt/caixa.py), nunca a pasta do usuário do Windows."""
    try:
        return Path(arquivo).resolve().relative_to(_RAIZ).as_posix()
    except (ValueError, OSError):
        partes = Path(arquivo).parts
        return "/".join(partes[-2:]) if partes else str(arquivo)


def pilha_da_thread(thread_id: int | None) -> str:
    """A pilha da thread, da chamada mais interna para a mais externa (o começo diz onde parou; é o que agrupa os
    episódios iguais na fila de erros)."""
    quadro = sys._current_frames().get(thread_id) if thread_id is not None else None
    if quadro is None:
        return ""
    linhas = []
    for q in reversed(traceback.extract_stack(quadro)[-MAX_QUADROS:]):
        codigo = f" | {q.line.strip()}" if q.line else ""
        linhas.append(f"{_caminho_curto(q.filename)}:{q.lineno} {q.name}{codigo}")
    return "\n".join(linhas)


def _gravar(arquivo: Path, dados: dict) -> None:
    try:
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        temporario = arquivo.with_suffix(".tmp")
        temporario.write_text(json.dumps(dados, ensure_ascii=False), encoding="utf-8")
        os.replace(temporario, arquivo)
    except OSError:
        log.debug("Não foi possível gravar o arquivo do travamento.", exc_info=True)


class VigiaTravamento:
    def __init__(self, arquivo: Path, limite_s: float = LIMITE_S, intervalo_s: float = INTERVALO_S,
                 relogio=time.monotonic, thread_id: int | None = None):
        self.arquivo = Path(arquivo)
        self.limite_s = limite_s
        self.intervalo_s = intervalo_s
        self.relogio = relogio
        self.thread_id = thread_id if thread_id is not None else threading.get_ident()
        self._trava = threading.Lock()
        self._batida = relogio()
        self._conferida = self._batida
        self._episodio: dict | None = None
        self._gravado_em = 0.0
        self._parar = threading.Event()
        self._thread: threading.Thread | None = None

    # ------------------------------------------------------------ thread da tela
    def bater(self) -> dict | None:
        """A tela está viva. Devolve o episódio que acabou de terminar (para registrar), ou None."""
        agora = self.relogio()
        with self._trava:
            self._batida = agora
            episodio, self._episodio = self._episodio, None
        if episodio is None:
            return None
        episodio["segundos"] = max(episodio["segundos"], int(agora - episodio["_desde"]))
        episodio.pop("_desde", None)
        log.warning("A tela do caixa voltou depois de %s s parada.", episodio["segundos"])
        return episodio

    # ------------------------------------------------------------ thread do vigia
    def conferir(self) -> dict | None:
        """Uma conferência. Devolve o episódio quando ele acabou de ser detectado (para teste/log), senão None."""
        agora = self.relogio()
        with self._trava:
            pulo = agora - self._conferida
            self._conferida = agora
            if pulo > self.limite_s:
                # O vigia também ficou parado: o computador dormiu. Não é a tela.
                self._batida = agora
                return None
            parada = agora - self._batida
            if parada <= self.limite_s:
                return None
            if self._episodio is None:
                self._episodio = {"inicio": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                                  "segundos": int(parada), "trilha": pilha_da_thread(self.thread_id),
                                  "_desde": self._batida}
                novo = dict(self._episodio)
            else:
                self._episodio["segundos"] = int(parada)
                novo = None
                if agora - self._gravado_em < REGRAVAR_S:
                    return None
            self._gravado_em = agora
            # Grava ainda com a trava: a tela que volta (bater) não pode apagar o arquivo e vê-lo regravado depois.
            _gravar(self.arquivo, {k: v for k, v in self._episodio.items() if not k.startswith("_")})
        if novo is not None:
            primeira = novo["trilha"].splitlines()[:1]
            log.warning("Tela do caixa parada há %s s; parou em: %s", novo["segundos"],
                        primeira[0] if primeira else "(pilha indisponível)")
        return novo

    def _rodar(self) -> None:
        while not self._parar.wait(self.intervalo_s):
            try:
                self.conferir()
            except Exception:  # noqa: BLE001 - o vigia nunca pode derrubar o caixa
                log.debug("Falha na conferência do vigia de travamento.", exc_info=True)

    def iniciar(self) -> None:
        if self._thread is not None:
            return
        with self._trava:
            self._batida = self._conferida = self.relogio()
        self._parar.clear()
        self._thread = threading.Thread(target=self._rodar, name="vigia-travamento", daemon=True)
        self._thread.start()

    def parar(self, timeout: float = 2.0) -> None:
        self._parar.set()
        if self._thread is not None:
            self._thread.join(timeout)
            self._thread = None


def registrar_pendente(arquivo: Path, banco=None, episodio: dict | None = None, fechado_travado: bool = False) -> bool:
    """Leva o episódio para a fila de erros do caixa e apaga o arquivo. Sem `episodio`, lê o arquivo que ficou de um
    programa fechado travado. Nunca levanta."""
    arquivo = Path(arquivo)
    try:
        if episodio is None:
            if not arquivo.exists():
                return False
            episodio = json.loads(arquivo.read_text(encoding="utf-8"))
            fechado_travado = True
        if not isinstance(episodio, dict):
            raise ValueError("arquivo do travamento inválido")
        from src.core.erros_caixa import registrar
        mensagem = ("Tela do caixa travou e o programa foi fechado travado" if fechado_travado
                    else f"Tela do caixa ficou parada por mais de {int(LIMITE_S)} s")
        segundos = int(episodio.get("segundos") or 0)
        registrar("warning", MODULO, mensagem, str(episodio.get("trilha") or ""),
                  f"parada={segundos}s inicio={str(episodio.get('inicio') or '')[:19]}", banco=banco)
        return True
    except Exception:  # noqa: BLE001 - registro de diagnóstico nunca atrapalha o caixa
        log.debug("Não foi possível registrar o travamento.", exc_info=True)
        return False
    finally:
        try:
            arquivo.unlink()
        except OSError:
            pass
