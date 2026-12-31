"""Há quanto tempo ninguém mexe no computador. O Windows já conta isso (teclado, mouse, toque e leitor, que para ele é teclado),
então não é preciso vigiar evento por evento dentro do programa."""
from __future__ import annotations

import logging
import os

log = logging.getLogger("pdv.hardware")


def segundos_parado() -> float | None:
    """None quando o sistema não informa (Linux, área remota): quem pergunta não faz nada sozinho."""
    if os.name != "nt":
        return None
    try:
        import ctypes

        class UltimoUso(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        uso = UltimoUso()
        uso.cbSize = ctypes.sizeof(UltimoUso)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(uso)):
            return None
        # Os dois contadores têm 32 bits e voltam a zero a cada 49 dias: a máscara acerta a conta na virada.
        return ((ctypes.windll.kernel32.GetTickCount() - uso.dwTime) & 0xFFFFFFFF) / 1000
    except Exception as erro:  # noqa: BLE001 - sem a informação, o programa só não troca de versão sozinho
        log.info("Tempo parado indisponível: %s.", erro)
        return None
