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
    """{nome, ativo, restantes, motivo, ias, ia_padrao, anexos}."""
    return _pedir(base, cabecalho, "GET", "/v1/copiloto", http=http, timeout=(5, 15))


SEM_CONVERSA = object()                 # não pede para a nuvem guardar a conversa (jeito antigo)


def mensagem(base: str, cabecalho: dict, mensagens: list[dict], http=None, *, ia: str = "", conversa=SEM_CONVERSA,
             recursos: list[str] | None = None, formatado: bool = False) -> dict:
    """Manda a conversa (papel usuario/copiloto + texto) e devolve {texto, propostas, ia, conversa}. Só a última
    mensagem leva os anexos (`imagens` e `arquivos`: [{tipo, dados em base64}]); das anteriores vai só a marca.

    `ia`: "claude" ou "gemini" (vazio = a padrão da nuvem). `conversa`: id da conversa guardada, ou None para a nuvem
    abrir uma nova. `recursos`: o que o operador logado alcança (a nuvem limita a IA a isso). `formatado`: pede a
    resposta com negrito, lista e tabela, que a janela sabe mostrar."""
    recentes = mensagens[-24:]
    corpo = []
    for posicao, m in enumerate(recentes):
        item = {"papel": m["papel"], "texto": m["texto"]}
        ultima = posicao == len(recentes) - 1
        if m.get("imagens"):
            item["imagens"] = m["imagens"] if ultima else [{}]
        if m.get("arquivos"):
            item["arquivos"] = m["arquivos"] if ultima else [{}]
        corpo.append(item)
    pedido: dict = {"mensagens": corpo}
    if ia:
        pedido["ia"] = ia
    if formatado:
        pedido["formato"] = "markdown"
    if conversa is not SEM_CONVERSA:
        pedido["conversa"] = conversa
    if recursos:
        pedido["recursos"] = list(recursos)
    return _pedir(base, cabecalho, "POST", "/v1/copiloto/mensagem", pedido, http, timeout=(5, 180))


def confirmar(base: str, cabecalho: dict, proposta: dict, http=None, conversa=None) -> dict:
    """A proposta confirmada vira comando da retaguarda; o caixa aplica na próxima sincronização."""
    corpo = {"proposta": proposta, **({"conversa": conversa} if conversa else {})}
    return _pedir(base, cabecalho, "POST", "/v1/copiloto/confirmar", corpo, http, timeout=(5, 30))


def descartar(base: str, cabecalho: dict, conversa, assinatura: str, http=None) -> dict:
    """Marca o cartão como descartado na conversa guardada, para ele não voltar com os botões."""
    return _pedir(base, cabecalho, "POST", "/v1/copiloto/descartar",
                  {"conversa": conversa, "assinatura": assinatura}, http, timeout=(5, 15))


def conversas(base: str, cabecalho: dict, http=None) -> list[dict]:
    """As conversas guardadas deste caixa: [{id, titulo, atualizado_em}], da mais recente para a mais antiga."""
    dados = _pedir(base, cabecalho, "GET", "/v1/copiloto/conversas", http=http, timeout=(5, 15))
    return [c for c in dados.get("conversas") or [] if isinstance(c, dict)]


def abrir_conversa(base: str, cabecalho: dict, ident: int, http=None) -> dict:
    """{id, titulo, mensagens: [{papel, texto, ia?, anexos?, propostas?}]}."""
    return _pedir(base, cabecalho, "GET", f"/v1/copiloto/conversas/{int(ident)}", http=http, timeout=(5, 20))


def apagar_conversa(base: str, cabecalho: dict, ident: int, http=None) -> dict:
    return _pedir(base, cabecalho, "POST", "/v1/copiloto/conversas/apagar", {"id": int(ident)}, http, timeout=(5, 15))
