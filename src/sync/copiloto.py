"""Copiloto no caixa: a conversa vai para a nuvem (que guarda a chave da IA e confere se a loja contratou).

O caixa não grava nada aqui: a confirmação de uma proposta vira um comando da retaguarda na nuvem, e o próprio caixa
o aplica na sincronização seguinte (segundos, com internet), como qualquer alteração feita de longe.
As funções de rede recebem só o endereço e o cabeçalho, para rodarem fora da thread da tela sem tocar no banco.
"""
from __future__ import annotations

from src.core.erros import ErroNegocio


def credenciais(banco) -> tuple[str, dict]:
    """(endereço base da nuvem, cabeçalho de autorização) lidos na thread da tela."""
    from src.core.endereco_nuvem import autorizar
    from src.sync.painel_envio import _base_nuvem
    url = (banco.cfg("api_url") or "").strip()
    token = (banco.cfg("api_token") or "").strip()
    if not url or not token:
        raise ErroNegocio("O copiloto precisa da nuvem configurada neste caixa (Configurações > Nuvem).")
    base = _base_nuvem(url)
    cabecalho = autorizar(base + "/v1/copiloto", token)
    if cabecalho is None:
        raise ErroNegocio("O endereço da nuvem precisa ser HTTPS para usar o copiloto.")
    return base, cabecalho


def _pedir(base: str, cabecalho: dict, metodo: str, rota: str, corpo: dict | None = None, http=None,
           timeout=(5, 120)) -> dict:
    if http is None:
        import requests as http
    url = base + rota
    try:
        if metodo == "GET":
            r = http.get(url, headers=cabecalho, timeout=timeout)
        else:
            r = http.post(url, json=corpo, headers=cabecalho, timeout=timeout)
    except OSError as e:
        raise ErroNegocio("Sem conexão com a nuvem agora. O caixa continua vendendo normalmente.") from e
    if r.status_code == 404:
        raise ErroNegocio("A nuvem ainda não tem o copiloto. Tente de novo mais tarde.")
    try:
        dados = r.json()
    except ValueError:
        dados = {}
    if r.status_code != 200:
        detalhe = dados.get("detail") if isinstance(dados, dict) and isinstance(dados.get("detail"), str) else ""
        raise ErroNegocio(detalhe or f"O copiloto não respondeu (HTTP {r.status_code}).")
    if not isinstance(dados, dict):
        raise ErroNegocio("Resposta inválida do copiloto.")
    return dados


def info(base: str, cabecalho: dict, http=None) -> dict:
    """{nome, ativo, restantes, motivo}."""
    return _pedir(base, cabecalho, "GET", "/v1/copiloto", http=http, timeout=(5, 15))


def mensagem(base: str, cabecalho: dict, mensagens: list[dict], http=None) -> dict:
    """Manda a conversa (papel usuario/copiloto + texto) e devolve {texto, propostas}. Só a última mensagem leva as
    fotos (`imagens`: [{tipo, dados em base64}]); das anteriores vai só a marca de que havia foto."""
    recentes = mensagens[-24:]
    corpo = []
    for posicao, m in enumerate(recentes):
        item = {"papel": m["papel"], "texto": m["texto"]}
        if m.get("imagens"):
            item["imagens"] = m["imagens"] if posicao == len(recentes) - 1 else [{}]
        corpo.append(item)
    return _pedir(base, cabecalho, "POST", "/v1/copiloto/mensagem", {"mensagens": corpo}, http)


def confirmar(base: str, cabecalho: dict, proposta: dict, http=None) -> dict:
    """A proposta confirmada vira comando da retaguarda; o caixa aplica na próxima sincronização."""
    return _pedir(base, cabecalho, "POST", "/v1/copiloto/confirmar", {"proposta": proposta}, http, timeout=(5, 30))
