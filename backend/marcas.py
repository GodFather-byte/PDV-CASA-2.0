"""Marca exclusiva: o sistema com a cara de um cliente (nome, logo, ícone e cores) no caixa, no painel e no aplicativo.

`lojas.marca` diz qual é a de cada loja; vazio é a cara padrão. Só a central muda. O caixa conta no envio do painel qual marca
já tem e a nuvem só manda de novo quando mudar (`para_resposta`). A página do painel lê `/v1/marca/{chave}`: é público porque
a tela de entrada aparece antes do login, e ali só há nome, desenho e cor.

Marca nova: os desenhos em `backend/marcas/` e uma entrada em `MARCAS`. `tests/test_marcas.py` confere o contraste das letras.
"""
from __future__ import annotations

import base64
import hashlib
import json
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, Response
from sqlalchemy.orm import Session

PASTA = Path(__file__).resolve().parent / "marcas"
UM_ANO = "public, max-age=31536000, immutable"          # o endereço leva a digital: desenho novo, endereço novo

# E&A Superações: preto, dourado nos botões e azul nos detalhes, as cores da logo.
_EA = {
    # Folha de estilo de todas as janelas do caixa (src/ui_qt/tema.py).
    "tema": {
        "escuro": {
            "fundo": "#0a0a0c", "painel": "#151518", "campo": "#0f0f12", "controle": "#232329", "sobre": "#32323b",
            "borda": "#34343d", "borda_forte": "#686876", "texto": "#f6f2e9", "suave": "#c2bcae", "acao": "#f2b81c",
            "sobre_acao": "#ffd257", "texto_acao": "#1c1300", "destaque": "#7dbaff", "selecao": "#17396f",
            "texto_selecao": "#eaf3ff", "linha_par": "#151519", "inativo": "#96928a", "fundo_inativo": "#1b1b20",
            "alerta": "#ffb454", "perigo": "#ff9d98", "borda_perigo": "#98504d", "fundo_perigo": "#40211f"},
        "claro": {
            "fundo": "#f4f3ef", "painel": "#ffffff", "campo": "#ffffff", "controle": "#eeece6", "sobre": "#e0ddd4",
            "borda": "#cfcabd", "borda_forte": "#8e8878", "texto": "#17150f", "suave": "#5a5549", "acao": "#f2b81c",
            "sobre_acao": "#dda30c", "texto_acao": "#1c1300", "destaque": "#124a9e", "selecao": "#d5e4fb",
            "texto_selecao": "#0d2f66", "linha_par": "#f7f6f2", "inativo": "#666156", "fundo_inativo": "#e9e7e0",
            "alerta": "#85490b", "perigo": "#9c302e", "borda_perigo": "#c39189", "fundo_perigo": "#f9e5dd"}},
    # A tela de venda (src/ui_qt/painel_mesas.py). O verde continua sendo "certo, em dia"; o dourado é o botão.
    "caixa": {
        "escuro": {
            "fundo": "#0a0a0c", "quadro": "#141417", "quadro_borda": "#33333c", "campo": "#0f0f12", "cartao": "#1f1f25",
            "cartao2": "#2d2d36", "borda": "#575763", "texto": "#f6f2e9", "suave": "#c2bcae", "mudo": "#a8a397",
            "azul": "#7dbaff", "verde": "#6fdc97", "ambar": "#ffb454", "vermelho": "#ff9a98", "rosa": "#efacd1",
            "sobre_marca": "#1c1300", "sobre_botao": "#ffd257", "selecao": "#17396f", "acao": "#f2b81c",
            "foco": "#7dbaff", "detalhe": "#f2b81c", "linha_nova": "#3a2a08", "linha_nova_texto": "#ffd257", "resumo": "#0f2146", "resumo_borda": "#2c5aa8",
            "resumo_texto": "#c9dbf5", "resumo_total": "#ffd257", "resumo_troco": "#8ff0b5"},
        "claro": {
            "fundo": "#f4f3ef", "quadro": "#ffffff", "quadro_borda": "#d6d1c4", "campo": "#ffffff", "cartao": "#f7f6f1",
            "cartao2": "#ebe8df", "borda": "#a39d8d", "texto": "#17150f", "suave": "#5a5549", "mudo": "#6a6557",
            "azul": "#124a9e", "verde": "#11694f", "ambar": "#85490b", "vermelho": "#a33437", "rosa": "#913969",
            "sobre_marca": "#1c1300", "sobre_botao": "#dda30c", "selecao": "#d5e4fb", "acao": "#f2b81c",
            "foco": "#124a9e", "detalhe": "#85490b", "linha_nova": "#fbeec6", "linha_nova_texto": "#6b4300", "resumo": "#0f2146", "resumo_borda": "#2c5aa8",
            "resumo_texto": "#c9dbf5", "resumo_total": "#ffd257", "resumo_troco": "#8ff0b5"}},
    # As variáveis de backend/painel_web/estilo.css.
    "painel": {
        "escuro": {
            "topo": "#09090b", "verde": "#f2b81c", "verde-escuro": "#d99a00", "sobre-verde": "#1c1300",
            "verde-claro": "#17284a", "verde-medio": "#7dbaff", "marca": "#f2b81c", "sobre-marca": "#1c1300",
            "fundo": "#0a0a0c", "superficie": "#17171b", "texto": "#f6f2e9", "texto-suave": "#c2bcae", "borda": "#36363f",
            "barra": "#f2b81c", "barra-fraca": "#33333c", "cartao-1": "#0f2146", "cartao-2": "#17396f",
            "nav-borda": "#2b2b33", "nav-texto": "#c8c3b6", "nav-sobre": "#1f1f25", "nav-ativa": "#17284a",
            "faixa": "#0f2146", "sep-lucro": "#6fdc97", "sep-mercadoria": "#f2b81c"},
        "claro": {
            "topo": "#09090b", "verde": "#f2b81c", "verde-escuro": "#d99a00", "sobre-verde": "#1c1300",
            "verde-claro": "#dfe9fa", "verde-medio": "#124a9e", "marca": "#f2b81c", "sobre-marca": "#1c1300",
            "fundo": "#f4f3ef", "superficie": "#ffffff", "texto": "#17150f", "texto-suave": "#5a5549", "borda": "#d6d1c4",
            "barra": "#124a9e", "barra-fraca": "#d5e4fb", "cartao-1": "#0f2146", "cartao-2": "#17396f",
            "nav-borda": "#2b2b33", "nav-texto": "#c8c3b6", "nav-sobre": "#1f1f25", "nav-ativa": "#17284a",
            "faixa": "#0f2146"}},
}

MARCAS = {
    "ea": {"nome": "E&A Superações", "curto": "E&A", "frase": "Adega e Tabacaria", "logo": "ea1.png",
           "icone": "ea-icone", "cores": _EA, "aplicativo": "ea", "rotulo": "E&A Superações (loja 1 e rede)"},
    "ea2": {"nome": "E&A Superações", "curto": "E&A", "frase": "Adega e Tabacaria", "logo": "ea2.png",
            "icone": "ea-icone", "cores": _EA, "aplicativo": "ea", "rotulo": "E&A Superações (loja 2)", "rede": "ea"},
}
DESENHOS = {"logo.png": "logo", "icone-192.png": "192", "icone-512.png": "512", "icone-maskable-192.png": "maskable-192",
            "icone-maskable-512.png": "maskable-512"}


def _arquivo(chave: str, desenho: str) -> Path:
    marca = MARCAS[chave]
    return PASTA / (marca["logo"] if desenho == "logo" else f"{marca['icone']}-{desenho}.png")


@lru_cache(maxsize=16)
def digital(chave: str) -> str:
    """Muda quando o nome, uma cor ou um desenho muda: é por ela que o caixa e o navegador sabem que há marca nova."""
    soma = hashlib.sha256(json.dumps(MARCAS[chave], sort_keys=True, ensure_ascii=False).encode("utf-8"))
    for desenho in ("logo", "192", "512", "maskable-512"):
        soma.update(_arquivo(chave, desenho).read_bytes())
    return soma.hexdigest()[:16]


def valida(chave) -> str:
    """A chave se ela existe; texto vazio para tudo que não for uma marca conhecida."""
    texto = str(chave or "").strip().lower()
    return texto if texto in MARCAS else ""


def da_rede(marcas) -> str:
    """A marca da tela "todas as lojas": a da rede quando todas as lojas marcadas são da mesma família."""
    familias = {MARCAS[m].get("rede", m) for m in map(valida, marcas) if m}
    return familias.pop() if len(familias) == 1 else ""


@lru_cache(maxsize=16)
def para_o_caixa(chave: str) -> dict:
    """O pacote inteiro (cerca de 200 KB), que o caixa guarda na pasta dos dados e usa sem internet."""
    marca = MARCAS[chave]
    return {"chave": chave, "digital": digital(chave), "nome": marca["nome"], "curto": marca["curto"],
            "frase": marca["frase"], "tema": marca["cores"]["tema"], "caixa": marca["cores"]["caixa"],
            "logo": base64.b64encode(_arquivo(chave, "logo").read_bytes()).decode("ascii"),
            "icone": base64.b64encode(_arquivo(chave, "192").read_bytes()).decode("ascii")}


def para_resposta(db: Session, dados: dict, chave_loja: str) -> dict:
    """No envio do painel: o caixa manda `marca` (a digital da que tem, vazio = nenhuma). Caixa antigo não manda e não
    recebe nada."""
    if not isinstance(dados, dict) or "marca" not in dados:
        return {}
    from backend.main import Loja
    linha = db.query(Loja.marca).filter(Loja.chave_loja == chave_loja).first()
    chave = valida(linha[0] if linha else "")
    do_caixa = str(dados.get("marca") or "")
    if do_caixa == (digital(chave) if chave else ""):
        return {}
    return {"marca": para_o_caixa(chave) if chave else None}


def icone_dos_destinos(db: Session, destinos: list[str]) -> str:
    """O ícone da notificação (backend/avisos_celular.py) quando a loja do aviso tem marca exclusiva; vazio = o do painel."""
    from backend.main import Loja
    lojas = [d[5:] for d in destinos if d.startswith("loja:")]
    linha = db.query(Loja.marca).filter(Loja.chave_loja.in_(lojas)).first() if lojas else None
    chave = valida(linha[0]) if linha else ""
    return f"/v1/marca/{chave}/icone-192.png?d={digital(chave)}" if chave else ""


def loja_publica(loja, nome: str | None = None) -> dict:
    """A loja como a página do painel recebe ao entrar: código, nome e a marca, para ela se pintar."""
    return {"chave": loja.chave_loja, "nome": nome or loja.nome, "marca": valida(loja.marca)}


def opcoes() -> list[dict]:
    """Para a central escolher a marca de uma loja."""
    return [{"chave": chave, "rotulo": marca["rotulo"]} for chave, marca in MARCAS.items()]


def para_a_pagina(chave: str) -> dict:
    marca, d = MARCAS[chave], digital(chave)
    return {"chave": chave, "digital": d, "nome": marca["nome"], "curto": marca["curto"], "frase": marca["frase"],
            "cores": marca["cores"]["painel"], "aplicativo": marca.get("aplicativo", ""), "logo": f"/v1/marca/{chave}/logo.png?d={d}",
            "icone": f"/v1/marca/{chave}/icone-192.png?d={d}", "manifesto": f"/v1/marca/{chave}/manifest.webmanifest"}


def manifesto(chave: str, inicio: str | None = None) -> dict:
    marca, d = MARCAS[chave], digital(chave)
    fundo = marca["cores"]["painel"]["escuro"]["topo"]
    icones = [{"src": f"/v1/marca/{chave}/{arquivo}?d={d}", "sizes": f"{lado}x{lado}", "type": "image/png", "purpose": uso}
              for arquivo, lado, uso in (("icone-192.png", 192, "any"), ("icone-512.png", 512, "any"),
                                         ("icone-maskable-192.png", 192, "maskable"),
                                         ("icone-maskable-512.png", 512, "maskable"))]
    inicio = inicio or f"/painel/?marca={chave}"
    return {"id": inicio, "name": marca["nome"], "short_name": marca["curto"], "lang": "pt-BR", "start_url": inicio,
            "description": f"Painel do dono da {marca['nome']}: vendas, caixas, produtos e estoque.",
            "scope": "/painel/", "display": "standalone", "orientation": "portrait", "background_color": fundo,
            "theme_color": fundo, "icons": icones}


def instalar(app: FastAPI) -> APIRouter:
    router = APIRouter(tags=["marca"])

    @router.get("/v1/marca/{chave}")
    def ver(chave: str):
        """Nome, cores e endereços dos desenhos, para a página se pintar antes do login."""
        achada = valida(chave)
        if not achada:
            raise HTTPException(status_code=404, detail="Marca não encontrada.")
        return JSONResponse(para_a_pagina(achada), headers={"Cache-Control": "public, max-age=300"})

    @router.get("/v1/marca/{chave}/manifest.webmanifest")
    def ver_manifesto(chave: str):
        achada = valida(chave)
        if not achada:
            raise HTTPException(status_code=404, detail="Marca não encontrada.")
        return JSONResponse(manifesto(achada), media_type="application/manifest+json", headers={"Cache-Control": "no-cache"})

    @router.get("/v1/marca/{chave}/{desenho}")
    def ver_desenho(chave: str, desenho: str, d: str = "") -> Response:
        achada = valida(chave)
        if not achada or desenho not in DESENHOS:
            raise HTTPException(status_code=404, detail="Desenho não encontrado.")
        cache = UM_ANO if d == digital(achada) else "public, max-age=300"
        return FileResponse(_arquivo(achada, DESENHOS[desenho]), media_type="image/png", headers={"Cache-Control": cache})

    app.include_router(router)
    return router

