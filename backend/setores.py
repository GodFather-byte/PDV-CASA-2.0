"""Vendas separadas por setor na nuvem: a cozinha (lanches, porções) e o setor principal da loja (a adega).

O caixa manda em cada item vendido o campo `area` (nome do setor) e `cozinha` (sim/não). Só loja que tem cozinha
manda; venda anterior à atualização do caixa não tem o campo. Sem nenhum item com `area` no período, não há o que
separar e os relatórios ficam como eram."""
SEM_SETOR = "Sem setor informado"


def por_setor(vendas_fechadas: list[dict]) -> list[dict]:
    """[{nome, quantidade, valor_cent, cozinha}] dos itens não cancelados, a cozinha primeiro e o setor principal por
    último. Lista vazia quando nenhum item do período traz o setor."""
    setores: dict[str, dict] = {}
    com_setor = False
    for venda in vendas_fechadas:
        itens = venda.get("itens")
        for item in itens if isinstance(itens, list) else []:
            if not isinstance(item, dict) or _inteiro(item.get("cancelado")):
                continue
            nome = " ".join(str(item.get("area") or "").split())[:40]
            com_setor = com_setor or bool(nome)
            bloco = setores.setdefault(nome or SEM_SETOR, {"nome": nome or SEM_SETOR, "quantidade": 0.0, "valor_cent": 0,
                                                           "cozinha": False})
            bloco["quantidade"] += _numero(item.get("quantidade"))
            bloco["valor_cent"] += _inteiro(item.get("total_cent"))
            bloco["cozinha"] = bloco["cozinha"] or (bool(nome) and item.get("cozinha") is True)
    if not com_setor:
        return []
    return sorted(setores.values(), key=lambda s: (not s["cozinha"], s["nome"] == SEM_SETOR, s["nome"]))


def _inteiro(valor) -> int:
    try:
        return int(valor or 0)
    except (TypeError, ValueError):
        return 0


def _numero(valor) -> float:
    try:
        return float(valor or 0)
    except (TypeError, ValueError):
        return 0.0
