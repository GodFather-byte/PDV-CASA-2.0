"""Código de barras para o que não tem embalagem, e o catálogo que o caixa bipa (cigarro solto, dose, combo, bala).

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


# Como o catálogo impresso se divide. Muita loja põe tudo em DIVERSOS, então vale o nome do produto antes do grupo.
_SECOES = (("Doses", r"doses?"), ("Combos", r"combos?"), ("Drinks", r"drinks?|caipirinhas?"),
           ("Avulsos", r"solt[oa]s?|avuls[oa]s?|fichas?"), ("Gelo, copo e balde", r"copos?|baldes?|gelo"),
           ("Balas e chicletes", r"balas?|chicletes?|pirulitos?|chocolatinhos?|dadinhos?|bubbaloo|tortuguita"),
           ("Lanches e adicionais", r"adiciona(l|is)|batatas?|porcao|porcoes|lanches?"))


def _digito(doze: str) -> str:
    return str((10 - sum(int(n) * (3 if i % 2 else 1) for i, n in enumerate(doze)) % 10) % 10)


def codigo_de_verdade(valor) -> str:
    """Os números do código, ou vazio. Número interno com zeros na frente (0000000000211) não conta: nenhuma embalagem o
    tem, e no caixa ele ainda pode ser o número de outro produto."""
    numeros = re.sub(r"\D", "", str(valor or ""))
    return "" if len(numeros) < 8 or numeros.startswith("000000") else numeros


def da_loja(codigo: str) -> bool:
    """Código impresso pela loja (faixa 20 a 29), no caixa ou aqui."""
    return len(codigo) == 13 and codigo[0] == "2"


def sem_embalagem(nome) -> bool:
    return bool(_SEM_EMBALAGEM.search(norma(nome)))


def pacote(nome) -> bool:
    """Caixa, fardo ou 'com 8': o fechado pela fábrica tem código próprio; o montado na loja, não."""
    return bool(_PACOTE.search(norma(nome)))


def secao_do_catalogo(nome, grupo: str) -> str:
    limpo = norma(nome)
    return next((titulo for titulo, regra in _SECOES if re.search(rf"\b({regra})\b", limpo)),
                "Caixas e fardos" if pacote(nome) else (grupo or "Outros").capitalize())


def gerar(nome: str, ocupados: dict[str, str]) -> str:
    """O código do produto com este nome. `ocupados`: {código: nome} do que já existe na rede; se outro produto ficou com
    o número (mudou de nome depois), tenta o seguinte."""
    limpo = norma(nome)
    for volta in range(50):
        semente = f"{limpo}#{volta}" if volta else limpo
        doze = PREFIXO + str(int.from_bytes(hashlib.sha256(semente.encode()).digest()[:8], "big") % 10 ** 10).zfill(10)
        codigo = doze + _digito(doze)
        if ocupados.get(codigo, limpo) == limpo:
            return codigo
    raise HTTPException(status_code=409, detail=f"Não consegui gerar um código livre para {nome}.")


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
        if dados.get("entidade") == "produtos" and "cbarra" in (dados.get("valores") or {}):
            fila[dados.get("id")] = codigo_de_verdade(dados["valores"]["cbarra"])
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
            codigo = filas[caixa.chave].get(p.get("id")) or codigo_de_verdade(p.get("cbarra"))
            if codigo:
                achados.setdefault(norma(p.get("nome")), set()).add(codigo)
    return {nome: next(iter(codigos)) for nome, codigos in achados.items() if len(codigos) == 1}


def listar(db: Session, chave: str, outras: list[str]) -> dict:
    aqui, la, filas = _carregar(db, chave, outras)
    de_la = _codigos_por_nome(la, filas)
    produtos = []
    for p in _ativos(aqui):
        nome = str(p.get("nome") or "")
        esperando = filas[chave].get(p.get("id"))
        codigo = esperando or codigo_de_verdade(p.get("cbarra"))
        produtos.append({
            "id": p.get("id"), "nome": nome, "grupo": aqui.grupo(p), "preco_cent": p.get("preco_cent") or 0, "codigo": codigo,
            "esperando": bool(esperando), "da_loja": da_loja(codigo), "sem_embalagem": sem_embalagem(nome), "pacote": pacote(nome),
            "secao": secao_do_catalogo(nome, aqui.grupo(p)),
            "outro_caixa": "" if codigo else de_la.get(norma(nome), "")})
    produtos.sort(key=lambda i: (norma(i["grupo"]), norma(i["nome"])))
    return {"produtos": produtos, "outros_caixas": len(la), "atualizado_em": aqui.atualizado_em, "limite": LIMITE}


def dar_codigos(db: Session, chave: str, outras: list[str], corpo: dict, autor: str, ao_criar=None) -> dict:
    """Dá código aos produtos escolhidos que não têm. Se outro caixa da rede já tem o código daquele nome, usa o mesmo.
    `todas`: vale também nos outros caixas, para quem lá tem o mesmo nome e está sem código. Quem já tem código não muda."""
    ids = corpo.get("ids")
    if (not isinstance(ids, list) or not 0 < len(ids) <= LIMITE or any(type(i) is not int for i in ids)
            or len(set(ids)) != len(ids)):
        raise HTTPException(status_code=422, detail=f"Escolha de 1 a {LIMITE} produtos por vez.")
    aqui, la, filas = _carregar(db, chave, outras)
    ocupados = {codigo_de_verdade(p.get("cbarra")): norma(p.get("nome")) for c in [*la, aqui] for p in c.produtos
                if codigo_de_verdade(p.get("cbarra"))}
    de_la = _codigos_por_nome(la, filas)
    envios: dict[str, list[tuple[int, str, str]]] = {c.chave: [] for c in [aqui, *la]}
    usados: dict[str, set] = {c.chave: {codigo_de_verdade(p.get("cbarra")) for p in c.produtos} | set(filas[c.chave].values())
                              for c in [aqui, *la]}
    feitos, repetidos = {}, []

    def por(caixa: Caixa, p: dict, codigo: str) -> bool:
        if codigo in usados[caixa.chave]:              # o caixa não aceita o mesmo código em dois produtos
            return False
        usados[caixa.chave].add(codigo)
        envios[caixa.chave].append((p["id"], str(p.get("nome") or ""), codigo))
        return True

    for ident in ids:
        p = aqui.por_id.get(ident)
        if p is None or not p.get("ativo", 1):
            raise HTTPException(status_code=404, detail="Um dos produtos não está mais no cadastro. Recarregue a página.")
        if filas[chave].get(ident) or codigo_de_verdade(p.get("cbarra")):
            continue
        nome = norma(p.get("nome"))
        codigo = de_la.get(nome) or gerar(p.get("nome"), ocupados)
        ocupados[codigo] = nome
        if not por(aqui, p, codigo):
            repetidos.append(str(p.get("nome") or ""))
            continue
        feitos[ident] = codigo
        if corpo.get("todas"):
            for caixa in la:
                igual = next((q for q in _ativos(caixa) if norma(q.get("nome")) == nome), None)
                if igual is not None and not filas[caixa.chave].get(igual["id"]) and not codigo_de_verdade(igual.get("cbarra")):
                    por(caixa, igual, codigo)

    # Confere tudo antes de mandar o primeiro: metade do catálogo sem código é pior do que nenhum.
    for destino, itens in envios.items():
        if itens and retaguarda.pendentes(db, destino) + len(itens) > retaguarda.LIMITE_PENDENTES:
            raise HTTPException(status_code=409, detail="Há alterações demais esperando o caixa. Aguarde a loja aplicar as que já "
                                                        "estão na fila, ou escolha menos produtos.")
    for destino, itens in envios.items():
        comando = None
        for ident, nome, codigo in itens:
            comando = retaguarda.criar(db, destino, {
                "tipo": "cadastro.salvar", "dados": {"entidade": "produtos", "id": ident, "valores": {"cbarra": codigo}},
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
