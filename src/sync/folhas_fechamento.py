"""A folha do fechamento de caixa (a mesma que sai na impressora) para a nuvem guardar e mandar por e-mail.

Vai no envio do painel do dono que leva o retrato (é no retrato que a nuvem conhece os fechamentos):

- a folha de cada turno fechado desde que este recurso existe no caixa e que ainda não foi entregue. Se a internet
  caiu na hora do fechamento, vai no primeiro envio que der certo;
- as folhas que a nuvem pediu na resposta do envio anterior (`fechamentos_folhas`): fechamentos de antes da
  atualização, ou folha que se perdeu.

A folha é refeita do resumo que o fechamento guardou na auditoria (`TurnoController.resumo` de um turno fechado), do
mesmo jeito que a reimpressão no caixa. Quando não dá para refazer, vai vazia: a nuvem para de pedir e monta a dela.

As chaves de configuração começam com `painel_`: não invalidam o retrato (`esquema._gatilhos_painel`).
"""
from __future__ import annotations

import json
import logging
from datetime import timedelta

from src.core import formatacao as fmt

log = logging.getLogger("pdv.painel")

CHAVE_DESDE = "painel_folhas_desde"            # a partir de quando a folha vai sem a nuvem pedir
CHAVE_ENTREGUES = "painel_folhas_entregues"    # as últimas entregues, como "numero|fechado_em"
CHAVE_PEDIDAS = "painel_folhas_pedidas"        # o que a nuvem pediu e ainda não foi
POR_ENVIO = 6
OLHAR = 80                                     # os fechamentos mais novos que podem estar por entregar
LEMBRAR = 200                                  # entregues que ficam na lista: os que se olha e os antigos que a nuvem pediu
LIMITE_FOLHA = 20_000
FOLGA_MIN = 30                                 # na primeira vez, vale o turno fechado até meia hora antes


def _lista(banco, chave: str) -> list:
    try:
        dados = json.loads(banco.cfg(chave) or "[]")
    except ValueError:
        return []
    return dados if isinstance(dados, list) else []


def _marca(numero, fechado_em) -> str:
    return f"{int(numero)}|{str(fechado_em or '')[:19]}"


def _desde(banco) -> str:
    desde = (banco.cfg(CHAVE_DESDE) or "").strip()
    if not desde:
        desde = (fmt.agora_dt() - timedelta(minutes=FOLGA_MIN)).strftime("%Y-%m-%d %H:%M:%S")
        banco.cfg_set(CHAVE_DESDE, desde)
    return desde


def texto(banco, turno_id: int) -> str:
    """A folha do fechamento do turno, como sai na impressora. Vazio quando não dá para refazer."""
    try:
        from src.controllers.impressao_controller import ImpressaoController
        from src.controllers.turno_controller import TurnoController
        resumo = TurnoController(banco).resumo(turno_id)
        if "valor_final" not in resumo:
            return ""                                    # turno ainda aberto: a folha seria só a parcial
        return ImpressaoController(banco).fechamento(resumo)[:LIMITE_FOLHA]
    except Exception:                                    # noqa: BLE001 - a folha não pode derrubar o envio das vendas
        log.exception("Painel do dono: não deu para refazer a folha do fechamento do turno %s.", turno_id)
        return ""


def _pedidas(banco) -> list[tuple[int, str]]:
    saida = []
    for item in _lista(banco, CHAVE_PEDIDAS):
        if isinstance(item, dict):
            try:
                saida.append((int(item.get("turno_numero")), str(item.get("fechado_em") or "")[:19]))
            except (TypeError, ValueError):
                continue
    return saida


def para_envio(banco) -> list[dict]:
    """As folhas que vão neste envio: `[{"turno_numero", "fechado_em", "folha"}]`, no máximo `POR_ENVIO`. Primeiro as
    dos fechamentos que a nuvem ainda não recebeu (o mais novo na frente), depois as que ela pediu."""
    entregues = set(_lista(banco, CHAVE_ENTREGUES))
    alvos: list[tuple[int, str, int | None]] = []        # (número, fechado_em, id do turno ou None)
    for t in banco.todos(
            "SELECT id, numero, fechado_em FROM turnos WHERE status = 'fechado' AND fechado_em >= ? "
            "ORDER BY fechado_em DESC, id DESC LIMIT ?", (_desde(banco), OLHAR)):
        if _marca(t["numero"], t["fechado_em"]) not in entregues:
            alvos.append((int(t["numero"]), str(t["fechado_em"])[:19], int(t["id"])))
    ja = {(numero, fechado_em) for numero, fechado_em, _ in alvos}
    for numero, fechado_em in _pedidas(banco):
        if (numero, fechado_em) not in ja:
            ja.add((numero, fechado_em))
            turno_id = banco.valor(
                "SELECT id FROM turnos WHERE status = 'fechado' AND numero = ? AND substr(fechado_em, 1, 19) = ? "
                "ORDER BY id DESC LIMIT 1", (numero, fechado_em))
            alvos.append((numero, fechado_em, turno_id))
    return [{"turno_numero": numero, "fechado_em": fechado_em,
             "folha": texto(banco, turno_id) if turno_id is not None else ""}
            for numero, fechado_em, turno_id in alvos[:POR_ENVIO]]


def confirmar(banco, enviadas: list[dict], resposta: dict) -> None:
    """Depois de um envio aceito pela nuvem: marca as folhas como entregues e guarda o que ela pediu para o próximo."""
    if enviadas:
        entregues = _lista(banco, CHAVE_ENTREGUES)
        for folha in enviadas:
            marca = _marca(folha["turno_numero"], folha["fechado_em"])
            if marca not in entregues:
                entregues.append(marca)
        banco.cfg_set(CHAVE_ENTREGUES, json.dumps(entregues[-LEMBRAR:]))
    pedidas = resposta.get("fechamentos_folhas") if isinstance(resposta, dict) else None
    novas = []
    for item in pedidas if isinstance(pedidas, list) else []:
        if isinstance(item, dict) and item.get("fechado_em"):
            try:
                novas.append({"turno_numero": int(item.get("turno_numero")), "fechado_em": str(item["fechado_em"])[:19]})
            except (TypeError, ValueError):
                continue
    texto_novo = json.dumps(novas[:20]) if novas else ""
    if (banco.cfg(CHAVE_PEDIDAS) or "") != texto_novo:
        banco.cfg_set(CHAVE_PEDIDAS, texto_novo)
