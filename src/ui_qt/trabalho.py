"""Trabalho demorado fora da linha da tela. `esperar` é para o que a tela precisa da resposta (internet): a janela segue
desenhando e os relógios andam, mas clique e tecla esperam. `por_tras` é para o que não precisa (backup)."""
from __future__ import annotations

import logging
import threading
import time

from PySide6.QtCore import QEventLoop, QObject, QTimer, Signal

log = logging.getLogger("pdv.qt")
_em_curso: list[threading.Thread] = []


def esperar(funcao, limite_s: float = 12.0):
    """Roda `funcao` noutra linha e devolve o que ela devolver (ou levanta o erro dela). Passou do limite: TimeoutError;
    o trabalho termina sozinho e a resposta é ignorada."""
    resultado: dict = {}

    def rodar():
        try:
            resultado["valor"] = funcao()
        except BaseException as erro:  # noqa: BLE001 - quem chamou recebe o erro
            resultado["erro"] = erro
    linha = threading.Thread(target=rodar, name="trabalho-da-tela", daemon=True)
    linha.start()
    volta = QEventLoop()
    relogio = QTimer()
    relogio.setInterval(30)
    fim = time.monotonic() + limite_s
    relogio.timeout.connect(lambda: volta.quit() if not linha.is_alive() or time.monotonic() > fim else None)
    relogio.start()
    volta.exec(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
    relogio.stop()
    if linha.is_alive():
        raise TimeoutError("demorou demais")
    if "erro" in resultado:
        raise resultado["erro"]
    return resultado.get("valor")


class _Aviso(QObject):
    pronto = Signal(object)


def por_tras(funcao, ao_terminar=None) -> threading.Thread:
    """Roda `funcao` noutra linha. `ao_terminar(resultado)` volta na linha da tela; erro vira None."""
    aviso = _Aviso()
    if ao_terminar is not None:
        aviso.pronto.connect(ao_terminar)

    def rodar():
        try:
            valor = funcao()
        except Exception:  # noqa: BLE001 - já registrado; quem espera recebe None
            log.exception("Falha num trabalho em segundo plano.")
            valor = None
        try:
            aviso.pronto.emit(valor)
        except RuntimeError:                         # o programa já fechou a tela
            pass
    linha = threading.Thread(target=rodar, name="trabalho-por-tras", daemon=False)
    linha.aviso = aviso                              # segura o QObject até o fim
    _em_curso[:] = [t for t in _em_curso if t.is_alive()] + [linha]
    linha.start()
    return linha


def terminar(limite_s: float = 60.0) -> None:
    """Fechando o programa: espera o backup que ainda está gravando."""
    fim = time.monotonic() + limite_s
    for linha in list(_em_curso):
        linha.join(max(fim - time.monotonic(), 0))


def backup_por_tras(banco, operador_id, motivo: str, ao_falhar) -> None:
    """O backup do fechamento sem parar a tela. Usa outra ligação com o mesmo arquivo: a do caixa é da linha da tela."""
    from src.controllers.utilitario_controller import UtilitarioController
    if banco.caminho == ":memory:" or banco.remoto:
        if UtilitarioController(banco, operador_id).backup_automatico(motivo) is None:
            ao_falhar()
        return
    caminho = banco.caminho

    def fazer():
        from src.database.conexao import BancoDados
        outro = BancoDados(caminho, semear=False)
        try:
            return UtilitarioController(outro, operador_id).backup_automatico(motivo)
        finally:
            outro.fechar()
    por_tras(fazer, lambda resultado: ao_falhar() if resultado is None else None)
