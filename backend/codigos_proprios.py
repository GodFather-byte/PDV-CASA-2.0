"""Código de barras para o que não tem, e a folha ou o livro que o caixa bipa em dia de movimento.

O dono ou o fornecedor faz tudo de longe, pela retaguarda: escolhe os produtos, a nuvem dá o código e manda ao caixa como
qualquer outra mudança de cadastro (`cadastro.salvar`), então vale para caixa de qualquer versão. A folha para imprimir é
desenhada na página (`retaguarda_web/codigos.js`).

O caixa também sabe gerar código (Etiquetas, `etiqueta_controller.codigo_interno`), mas a partir do número do produto
naquele computador: em dois caixas da mesma loja, o mesmo código abriria produtos diferentes. Aqui o código sai do nome:
é o mesmo em todos os caixas da rede, e pedir de novo antes de o caixa responder devolve o mesmo código.
"""
from __future__ import annotations

import hashlib
import json
import re

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session

from backend import retaguarda
from backend.database import get_db
from backend.rede_produtos import Caixa, norma

# Faixa 20 a 29 do EAN-13: uso interno, nunca é de fabricante. O 200 é do caixa (etiquetas); o 21 é daqui.
PREFIXO = "21"
LIMITE = 150                                 # produtos por pedido: a fila do caixa aceita 300 alterações
# O que se vende sem embalagem ou é montado na loja. É só a sugestão que vem marcada: quem decide é a pessoa.
_SEM_EMBALAGEM = re.compile(
    r"\b(doses?|combos?|adiciona(l|is)|copos?|batatas?|porcao|porcoes|baldes?|solt[oa]s?|avuls[oa]s?|balas?|chicletes?|pirulitos?|"
    r"chocolatinhos?|dadinhos?|bubbaloo|tortuguita|gelo sabor|fichas?|drinks?|caipirinhas?|lanches?|taxa|couvert)\b")
_PACOTE = re.compile(r"\b(cx|caixa|fardo|pack)\b|\b(com|c/) ?\d+")


# Como o livro impresso se divide. Muita loja põe tudo em DIVERSOS, então vale o nome do produto antes do grupo. A ordem é a da
# conferência: "dose de gin" é dose, "gelo de coco" não é coco, "Coca-Cola original" não é cerveja.
_SECOES = tuple((titulo, re.compile(rf"(?<!\w)({regra})(?!\w)")) for titulo, regra in (
    ("Doses", r"doses?"), ("Combos", r"combos?"), ("Energéticos", r"energ\w+|red ?bull|monster|bal+y|vibe|tnt"),
    ("Drinks", r"drinks?|caipir\w+"), ("Avulsos", r"solt[oa]s?|avuls[oa]s?|fichas?"),
    ("Lanches e adicionais", r"adiciona(l|is)|batatas?|porcao|porcoes|lanches?|hamburguer\w*|x-(salada|tudo|burguer|bacon|egg|frango)"),
    ("Tabacaria", r"tabacaria|cigarr\w+|seda|sedas|sadhu|piteiras?|isqueiros?|ess+encias?|narguiles?|carvao|carvoes|rosh|fumos?|tabacos?|"
                  r"cuias?|dichavador\w*|palheiros?|charutos?|rothmans|ma?r?lboro|malboro|chesterfield|dunhill|l ?(&|e) ?m"),
    ("Gelo, copo e balde", r"copos?|baldes?|gelos?"),
    ("Doces e salgadinhos", r"doces?|petiscos?|balas?|chicletes?|goma|pirulitos?|chocolat\w*|dadinhos?|bubbaloo|tortuguita|trident|halls|drops?|"
                            r"bombom|bombons|salgadinhos?|amendo\w*|pacoqu?\w*|doritos|ruffles|cheetos|fandangos?|cebolitos|baconzitos|fini|"
                            r"tic tac|mentos|bis|kit ?kat|snickers|m&ms?|prestigio|baton|trento|twix|suflair|chokito"),
    ("Refrigerantes, água e sucos", r"refrigerantes?|coca|coca-cola|guarana|fanta|sprite?|itubaina|dolly|pepsi|aguas?|sucos?|nectar|del valle|"
                                    r"schweppes|tonica|kombucha|h2oh?|gatorade"),
    ("Vinhos e espumantes", r"vinhos?|espumantes?|sidra|coquetel"),
    ("Bebidas prontas", r"beb|bebida mista|ice|corotes?|xeque mate|cabare|smirnoff 275ml"),
    ("Cervejas", r"cervejas?|heineken|skol|brahma|amstel|budweiser|original \d+ml|corona|itaipava|imperio|spaten|stella|eisenbahn|petra|chopp?"),
    ("Garrafas e destilados", r"destilados?|garrafas?|gin|vodka|whisky?|whiskey|cachaca|tequila|licor|conhaque|rum|campari|pinga|velho barreiro|"
                              r"jack|label|ballantine\S*|cavalo branco|tanqueray|beefeater|absolut|ciroc|smirnoff|chanceler|ypioca|bossa nova|"
                              r"old parr|chivas|buchanan\S*|grey goose|busca brisa|brisa magica"),
))


def _digito(corpo: str) -> str:
    return str((10 - sum(int(n) * (1 if i % 2 else 3) for i, n in enumerate(reversed(corpo))) % 10) % 10)


def codigo_de_verdade(valor) -> str:
    """Os números do código, ou vazio. Número interno com zeros na frente (0000000000211) não conta: nenhuma embalagem o
    tem, e no caixa ele ainda pode ser o número de outro produto."""
    numeros = re.sub(r"\D", "", str(valor or ""))
    return "" if len(numeros) < 8 or numeros.startswith("000000") else numeros


def da_loja(codigo: str) -> bool:
    """Código impresso pela loja (faixa 20 a 29), no caixa ou aqui."""
    return len(codigo) in (8, 13) and codigo[0] == "2"


def sem_embalagem(nome) -> bool:
    return bool(_SEM_EMBALAGEM.search(norma(nome)))


def pacote(nome) -> bool:
    """Caixa, fardo ou 'com 8': o fechado pela fábrica tem código próprio; o montado na loja, não."""
    return bool(_PACOTE.search(norma(nome)))


def secao_do_livro(nome, *grupos: str) -> str:
    """A seção pelo nome; senão pelo grupo do cadastro, aqui ou no outro caixa da rede (DIVERSOS não diz nada)."""
    for texto in (nome, *grupos):
        limpo = norma(texto)
        achada = next((titulo for titulo, regra in _SECOES if regra.search(limpo)), None)
        if achada:
            return achada
    grupo = next((g for g in grupos if g and norma(g) != "diversos"), "")
    return grupo.capitalize() if grupo else "Outros"


def gerar(nome: str, ocupados: dict[str, str], curto: bool = False) -> str:
    """O código do produto com este nome. `ocupados`: {código: nome} do que já existe na rede; se outro produto ficou com
    o número (mudou de nome depois), tenta o seguinte. `curto`: EAN-8, o que cabe no campo atalho do cadastro."""
    limpo = norma(nome)
    for volta in range(50):
        semente = f"{limpo}#{volta}" if volta else limpo
        numero = int.from_bytes(hashlib.sha256(semente.encode()).digest()[:8], "big")
        corpo = "2" + str(numero % 10 ** 6).zfill(6) if curto else PREFIXO + str(numero % 10 ** 10).zfill(10)
        codigo = corpo + _digito(corpo)
        if ocupados.get(codigo, limpo) == limpo:
            return codigo
    raise HTTPException(status_code=409, detail=f"Não consegui gerar um código livre para {nome}.")


def codigo_curto(atalho) -> str:
    """O EAN-8 da loja guardado no atalho do produto, ou vazio (atalho que a pessoa escolheu não é código)."""
    texto = str(atalho or "").strip()
    return texto if re.fullmatch(r"2\d{7}", texto) and _digito(texto[:-1]) == texto[-1] else ""


def codigo_do_produto(p: dict) -> str:
    """O que o livro imprime: o código de barras de verdade; sem ele, o curto da loja."""
    return codigo_de_verdade(p.get("cbarra")) or codigo_curto(p.get("atalho"))


def _na_fila(db: Session, chave: str) -> dict[int, str]:
    """{produto: código} do que já foi mandado e o caixa ainda não aplicou."""
    fila = {}
    for (texto,) in (db.query(retaguarda.RetaguardaComando.dados)
                     .filter_by(chave_loja=chave, tipo="cadastro.salvar", situacao="pendente")
                     .order_by(retaguarda.RetaguardaComando.id)):
        try:
            dados = json.loads(texto)
        except ValueError:
            continue
        codigo = codigo_do_produto(dados.get("valores") or {}) if dados.get("entidade") == "produtos" else ""
        if codigo:
            fila[dados.get("id")] = codigo
    return fila


def _carregar(db: Session, chave: str, outras: list[str]) -> tuple[Caixa, list[Caixa], dict[str, dict]]:
    """Este caixa, os outros da rede que já mandaram cadastro, e a fila de cada um."""
    aqui = Caixa(db, chave)
    if not aqui.tem_espelho:
        raise HTTPException(status_code=409, detail="O caixa ainda não enviou o cadastro de produtos.")
    la = [c for c in (Caixa(db, o) for o in outras if o != chave) if c.tem_espelho]
    return aqui, la, {c.chave: _na_fila(db, c.chave) for c in [aqui, *la]}


def _ativos(caixa: Caixa) -> list[dict]:
    return [p for p in caixa.produtos if p.get("ativo", 1) and p.get("venda", 1)]


def _codigos_por_nome(caixas: list[Caixa], filas: dict[str, dict]) -> dict[str, str]:
    """{nome: código} do que já tem código num desses caixas. Nome com dois códigos diferentes fica de fora: pode ser lata e
    garrafa, e aí só a embalagem responde."""
    achados: dict[str, set] = {}
    for caixa in caixas:
        for p in _ativos(caixa):
            codigo = filas[caixa.chave].get(p.get("id")) or codigo_do_produto(p)
            if codigo:
                achados.setdefault(norma(p.get("nome")), set()).add(codigo)
    return {nome: next(iter(codigos)) for nome, codigos in achados.items() if len(codigos) == 1}


def listar(db: Session, chave: str, outras: list[str]) -> dict:
    aqui, la, filas = _carregar(db, chave, outras)
    de_la = _codigos_por_nome(la, filas)
    grupo_la = {}
    for caixa in la:
        for p in _ativos(caixa):
            if norma(caixa.grupo(p)) != "diversos":
                grupo_la.setdefault(norma(p.get("nome")), caixa.grupo(p))
    produtos = []
    for p in _ativos(aqui):
        nome = str(p.get("nome") or "")
        esperando = filas[chave].get(p.get("id"))
        codigo = esperando or codigo_do_produto(p)
        produtos.append({
            "id": p.get("id"), "nome": nome, "grupo": aqui.grupo(p), "preco_cent": p.get("preco_cent") or 0, "codigo": codigo,
            "esperando": bool(esperando), "da_loja": da_loja(codigo), "sem_embalagem": sem_embalagem(nome), "pacote": pacote(nome),
            "secao": secao_do_livro(nome, aqui.grupo(p), grupo_la.get(norma(nome), "")),
            "outro_caixa": "" if codigo else de_la.get(norma(nome), "")})
    produtos.sort(key=lambda i: (norma(i["grupo"]), norma(i["nome"])))
    return {"produtos": produtos, "outros_caixas": len(la), "atualizado_em": aqui.atualizado_em, "limite": LIMITE}


def dar_codigos(db: Session, chave: str, outras: list[str], corpo: dict, autor: str, ao_criar=None) -> dict:
    """Dá código aos produtos escolhidos que não têm. Se outro caixa da rede já tem o código daquele nome, usa o mesmo.
    `todas`: vale também nos outros caixas, para quem lá tem o mesmo nome e está sem código. Quem já tem código não muda.

    O que não tem embalagem ganha o EAN-13 no código de barras. O que vem de fábrica ganha o curto, no atalho: o caixa bipa
    pelos dois, e o código de barras fica livre para o número da embalagem, que continua valendo junto com o do livro."""
    ids = corpo.get("ids")
    if (not isinstance(ids, list) or not 0 < len(ids) <= LIMITE or any(type(i) is not int for i in ids)
            or len(set(ids)) != len(ids)):
        raise HTTPException(status_code=422, detail=f"Escolha de 1 a {LIMITE} produtos por vez.")
    aqui, la, filas = _carregar(db, chave, outras)
    todos = [*la, aqui]
    ocupados = {c: norma(p.get("nome")) for caixa in todos for p in caixa.produtos
                for c in (codigo_de_verdade(p.get("cbarra")), str(p.get("atalho") or "").strip()) if c}
    de_la = _codigos_por_nome(la, filas)
    envios: dict[str, list[tuple[int, str, str, str]]] = {c.chave: [] for c in [aqui, *la]}
    usados: dict[str, set] = {
        c.chave: {x for p in c.produtos for x in (codigo_de_verdade(p.get("cbarra")), str(p.get("atalho") or "").strip())}
        | set(filas[c.chave].values()) for c in todos}
    feitos, repetidos = {}, []

    def por(caixa: Caixa, p: dict, codigo: str) -> bool:
        if codigo in usados[caixa.chave]:              # o caixa não aceita o mesmo código em dois produtos
            return False
        campo = "atalho" if codigo_curto(codigo) and not str(p.get("atalho") or "").strip() else "cbarra"
        usados[caixa.chave].add(codigo)
        envios[caixa.chave].append((p["id"], str(p.get("nome") or ""), codigo, campo))
        return True

    for ident in ids:
        p = aqui.por_id.get(ident)
        if p is None or not p.get("ativo", 1):
            raise HTTPException(status_code=404, detail="Um dos produtos não está mais no cadastro. Recarregue a página.")
        if filas[chave].get(ident) or codigo_do_produto(p):
            continue
        nome = norma(p.get("nome"))
        curto = not sem_embalagem(nome) and not str(p.get("atalho") or "").strip()
        codigo = de_la.get(nome, "")
        if not codigo or codigo in usados[chave]:      # lá é "Itaipava"; aqui esse código já é da "Itaipava 269ml"
            codigo = gerar(p.get("nome"), ocupados, curto)
        ocupados[codigo] = nome
        if not por(aqui, p, codigo):
            repetidos.append(str(p.get("nome") or ""))
            continue
        feitos[ident] = codigo
        if corpo.get("todas"):
            for caixa in la:
                igual = next((q for q in _ativos(caixa) if norma(q.get("nome")) == nome), None)
                if igual is not None and not filas[caixa.chave].get(igual["id"]) and not codigo_do_produto(igual):
                    por(caixa, igual, codigo)

    # Confere tudo antes de mandar o primeiro: metade do catálogo sem código é pior do que nenhum.
    for destino, itens in envios.items():
        if itens and retaguarda.pendentes(db, destino) + len(itens) > retaguarda.LIMITE_PENDENTES:
            raise HTTPException(status_code=409, detail="Há alterações demais esperando o caixa. Aguarde a loja aplicar as que já "
                                                        "estão na fila, ou escolha menos produtos.")
    for destino, itens in envios.items():
        comando = None
        for ident, nome, codigo, campo in itens:
            comando = retaguarda.criar(db, destino, {
                "tipo": "cadastro.salvar", "dados": {"entidade": "produtos", "id": ident, "valores": {campo: codigo}},
                "resumo": f"Código de barras: {nome[:60]} = {codigo}"}, autor)
        if comando is not None and ao_criar is not None:
            ao_criar(db, destino, comando)
    return {"codigos": feitos, "enviados": len(envios[chave]), "nos_outros": sum(len(envios[c.chave]) for c in la),
            "repetidos": repetidos}


def rotas(router: APIRouter, prefixo: str, loja_da_sessao, autor: str, ao_criar, irmas) -> None:
    @router.get(prefixo + "/codigos-proprios")
    def ver(chave_loja: str = Depends(loja_da_sessao), outras: list = Depends(irmas), db: Session = Depends(get_db)):
        return listar(db, chave_loja, outras)

    @router.post(prefixo + "/codigos-proprios")
    def dar(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), outras: list = Depends(irmas),
            db: Session = Depends(get_db)):
        return dar_codigos(db, chave_loja, outras, corpo, autor, ao_criar)
