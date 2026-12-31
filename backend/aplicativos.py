"""Aplicativos Android: o "crachá" que o site mostra ao celular e a página de instalar.

O aplicativo (`apps/android`) abre o painel ou a central numa janela própria. O Android só esconde a barra de endereço se os dois
lados se confirmarem: o aplicativo aponta para willpdv.com.br e o site devolve, em `/.well-known/assetlinks.json`, o nome e a
impressão digital de quem o assinou. A impressão é pública; a chave só existe durante a montagem no GitHub
(`tools/chave_android.py`).

`PDV_ANDROID_DIGITAIS` acrescenta outras impressões (separadas por vírgula): na Play Store quem assina é o Google, com outra
chave, e o painel de lá mostra qual é.
"""
from __future__ import annotations

import os
import re

from fastapi import FastAPI
from fastapi.responses import JSONResponse, RedirectResponse

IMPRESSAO_DIGITAL = ("DB:10:A1:DC:28:E3:2B:FB:56:CF:23:A0:BA:6B:7E:C0:"
                     "E4:FE:DB:67:47:75:EA:1B:DC:30:82:4D:A8:52:4F:9E")
FORMATO = re.compile(r"(?:[0-9A-F]{2}:){31}[0-9A-F]{2}")
APLICATIVOS = {
    "painel": {"pacote": "br.com.willpdv.painel", "nome": "Will Painel", "etiqueta": "app-android-painel",
               "arquivo": "WillPainel.apk"},
    "central": {"pacote": "br.com.willpdv.central", "nome": "Central WB", "etiqueta": "app-android-central",
                "arquivo": "CentralWB.apk"},
    "ea": {"pacote": "br.com.willpdv.ea", "nome": "E&A Superações", "etiqueta": "app-android-ea", "arquivo": "EA.apk"},
}
DOWNLOADS = "https://github.com/GodFather-byte/willpdv-downloads/releases/download"


def digitais() -> list[str]:
    extras = [d.strip().upper() for d in (os.environ.get("PDV_ANDROID_DIGITAIS") or "").split(",")]
    return list(dict.fromkeys(d for d in [IMPRESSAO_DIGITAL, *extras] if FORMATO.fullmatch(d)))


def assetlinks() -> list[dict]:
    provas = digitais()
    if not provas:
        return []
    return [{"relation": ["delegate_permission/common.handle_all_urls"],
             "target": {"namespace": "android_app", "package_name": app["pacote"], "sha256_cert_fingerprints": provas}}
            for app in APLICATIVOS.values()]


def endereco(app: str) -> str:
    dados = APLICATIVOS[app]
    return f"{DOWNLOADS}/{dados['etiqueta']}/{dados['arquivo']}"


def instalar(app: FastAPI) -> None:
    @app.get("/.well-known/assetlinks.json", include_in_schema=False)
    def cracha():
        return JSONResponse(assetlinks(), headers={"Cache-Control": "public, max-age=3600"})

    @app.get("/baixar/android/{programa}", include_in_schema=False)
    def baixar(programa: str):
        """Endereço curto para mandar no WhatsApp: willpdv.com.br/baixar/android/painel."""
        if programa not in APLICATIVOS:
            return RedirectResponse("/", status_code=302)
        return RedirectResponse(endereco(programa), status_code=302)
