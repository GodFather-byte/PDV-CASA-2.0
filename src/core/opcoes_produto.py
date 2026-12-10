"""Contrato público das opções: centavos inteiros, limites por grupo e seleção sem preço do cliente.

Uma opção pode apontar para um produto do estoque (`produto_id` + `quantidade`): escolhida na venda, ela dá baixa
nesse produto (a dose pergunta qual energético vai e baixa a lata escolhida). As duas chaves só existem na opção
que tem o vínculo, para o cadastro antigo continuar igual."""
import json
from uuid import UUID

QTD_MAX_VINCULO = 9999


def identificador(valor):
    try:
        return str(UUID(str(valor)))
    except (ValueError, TypeError, AttributeError):
        raise ValueError("Identificador do grupo ou opção inválido.") from None


def vinculo(opcao):
    """(produto_id, quantidade) do produto que sai do estoque com a opção, ou None quando ela é só comercial."""
    produto = opcao.get("produto_id")
    if produto is None:
        return None
    quantidade = opcao.get("quantidade", 1)
    if type(produto) is not int or produto <= 0:
        raise ValueError("Produto do estoque da opção inválido.")
    if isinstance(quantidade, bool) or not isinstance(quantidade, (int, float)) or not 0 < quantidade <= QTD_MAX_VINCULO:
        raise ValueError("Quantidade da baixa da opção inválida.")
    return produto, round(float(quantidade), 4)


def consumos(escolhas, quantidade):
    """[(produto_id, quantidade)] que as escolhas gravadas num item vendido tiram do estoque. Aceita a lista ou o texto
    JSON do item; retrato ilegível ou sem vínculo não baixa nada (a venda nunca trava por causa dele)."""
    if isinstance(escolhas, str):
        try:
            escolhas = json.loads(escolhas or "[]")
        except ValueError:
            return []
    saida = []
    for opcao in escolhas if isinstance(escolhas, list) else []:
        try:
            par = vinculo(opcao) if isinstance(opcao, dict) else None
        except ValueError:
            par = None
        if par:
            saida.append((par[0], round(par[1] * quantidade, 4)))
    return saida


def clonar(grupos):
    """Cópia dos grupos com identificadores novos, para levar as mesmas escolhas a outro produto."""
    from uuid import uuid4
    return [{**g, "id": str(uuid4()), "opcoes": [{**o, "id": str(uuid4())} for o in g["opcoes"]]} for g in grupos]


def publico(grupos):
    """Os grupos como o cliente vê (cardápio digital): sem o vínculo com o estoque da loja."""
    return [{**g, "opcoes": [{k: v for k, v in o.items() if k not in ("produto_id", "quantidade")} for o in g["opcoes"]]}
            for g in grupos]


def catalogo(grupos):
    if not isinstance(grupos, list) or len(grupos) > 12:
        raise ValueError("Cadastre até 12 grupos de opções.")
    saida, usados = [], set()
    for g in grupos:
        if not isinstance(g, dict):
            raise ValueError("Grupo inválido.")
        uid = identificador(g.get("id"))
        nome = str(g.get("nome") or "").strip()
        minimo, maximo = g.get("minimo", 0), g.get("maximo", 1)
        if uid in usados or not nome or len(nome) > 60:
            raise ValueError("Grupo repetido ou nome inválido.")
        usados.add(uid)
        if type(minimo) is not int or type(maximo) is not int or not 0 <= minimo <= maximo <= 20:
            raise ValueError("Limites do grupo inválidos.")
        opcoes = g.get("opcoes")
        if not isinstance(opcoes, list) or not 1 <= len(opcoes) <= 20 or minimo > len(opcoes):
            raise ValueError("Cadastre de 1 a 20 opções por grupo, respeitando o mínimo.")
        limpas = []
        for o in opcoes:
            if not isinstance(o, dict):
                raise ValueError("Opção inválida.")
            oid = identificador(o.get("id"))
            texto, preco = str(o.get("nome") or "").strip(), o.get("preco_cent")
            if oid in usados or not texto or len(texto) > 60:
                raise ValueError("Opção repetida ou nome inválido.")
            if type(preco) is not int or not 0 <= preco <= 10_000_000:
                raise ValueError("Preço da opção inválido; use centavos inteiros não negativos.")
            usados.add(oid)
            limpa = {"id": oid, "nome": texto, "preco_cent": preco}
            par = vinculo(o)
            if par:
                limpa["produto_id"], limpa["quantidade"] = par
            limpas.append(limpa)
        saida.append({"id": uid, "nome": nome, "minimo": minimo, "maximo": maximo, "opcoes": limpas})
    return saida


def selecionar(grupos, ids=None):
    grupos = catalogo(grupos)
    ids = [] if ids is None else ids
    if not isinstance(ids, list) or len(ids) > 100 or any(not isinstance(i, str) for i in ids):
        raise ValueError("Seleção de opções inválida.")
    if len(set(ids)) != len(ids):
        raise ValueError("Uma opção não pode ser selecionada duas vezes.")
    escolhidos, conhecidos = [], set()
    for g in grupos:
        linhas = [o for o in g["opcoes"] if o["id"] in ids]
        if not g["minimo"] <= len(linhas) <= g["maximo"]:
            raise ValueError(f"{g['nome']}: escolha de {g['minimo']} a {g['maximo']} opção(ões).")
        for o in g["opcoes"]:
            conhecidos.add(o["id"])
        for o in linhas:
            escolha = {"id": o["id"], "grupo": g["nome"], "nome": o["nome"], "preco_cent": o["preco_cent"]}
            if "produto_id" in o:
                escolha["produto_id"], escolha["quantidade"] = o["produto_id"], o["quantidade"]
            escolhidos.append(escolha)
    if set(ids) - conhecidos:
        raise ValueError("Uma opção saiu do cadastro. Atualize o produto e escolha novamente.")
    return escolhidos
