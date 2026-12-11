"""Setor de venda de um item: a cozinha (o que sai na impressora remota) ou o setor principal da loja (a adega).

É o que separa "o que foi lanche" de "o que foi adega" no fechamento, nos relatórios e no cardápio. O item é da
cozinha quando o subgrupo dele imprime na impressora remota; o nome é o do setor de impressão do subgrupo ou, sem
setor cadastrado, "Cozinha". O resto é o setor principal, com o nome da loja (Adega, Bar, Loja) ou o que o dono
escrever em Configurações."""

COZINHA = "Cozinha"
_PRINCIPAL_DA_EDICAO = {"willadega": "Adega", "willvariedades": "Loja", "willhotel": "Hotel"}

# Setor de um item em SQL. Espera os apelidos `s` (subgrupos) e `st` (setores_impressao, em LEFT JOIN por
# s.setor_impressao_id); o único parâmetro é o nome do setor principal.
SQL_SETOR = f"CASE WHEN s.impressora_remota = 1 THEN COALESCE(NULLIF(TRIM(st.nome), ''), '{COZINHA}') ELSE ? END"
# 1 quando o item é da cozinha (mesmos apelidos).
SQL_COZINHA = "s.impressora_remota"


def nome_principal(banco) -> str:
    """Nome do setor que não é cozinha: o que o dono configurou ou o da edição do programa."""
    nome = " ".join((banco.cfg("setor_principal_nome", "") or "").split())[:30]
    if nome:
        return nome
    from src.core import edicao
    return _PRINCIPAL_DA_EDICAO.get(edicao.atual().chave, "Bar")


def tem_cozinha(banco) -> bool:
    """A loja tem algo que vai para a cozinha? Sem isso não há o que separar e os relatórios ficam como eram."""
    return bool(banco.valor("SELECT 1 FROM subgrupos WHERE impressora_remota = 1 LIMIT 1"))


def vendas(banco, onde: str, parametros: tuple | list) -> list[dict]:
    """Quantidade e valor dos itens vendidos por setor, para as vendas que casam com `onde` (apelido `v`). A cozinha
    vem primeiro e o setor principal por último, mesmo zerado. Lista vazia quando a loja não tem cozinha."""
    if not tem_cozinha(banco):
        return []
    principal = nome_principal(banco)
    linhas = {r["setor"]: {"nome": r["setor"], "quantidade": r["quantidade"] or 0, "valor": r["valor"] or 0,
                           "cozinha": bool(r["cozinha"])}
              for r in banco.todos(
                  f"""SELECT {SQL_SETOR} AS setor, MAX({SQL_COZINHA}) AS cozinha, SUM(i.quantidade) AS quantidade,
                             SUM(i.total_cent) AS valor
                      FROM itens_venda i JOIN vendas v ON v.id = i.venda_id
                      JOIN produtos_historico pr ON pr.id = i.produto_id JOIN subgrupos s ON s.id = pr.subgrupo_id
                      LEFT JOIN setores_impressao st ON st.id = s.setor_impressao_id
                      WHERE i.cancelado = 0 AND {onde} GROUP BY 1""", (principal, *parametros))}
    linhas.setdefault(principal, {"nome": principal, "quantidade": 0, "valor": 0, "cozinha": False})
    return sorted(linhas.values(), key=lambda s: (not s["cozinha"], s["nome"]))
