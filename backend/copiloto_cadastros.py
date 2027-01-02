"""Copiloto: todos os cadastros, as configurações e as contas a pagar (o que a retaguarda já sabe mandar ao caixa).

Tudo aqui lê o espelho que o caixa manda para a nuvem (`esquema`, `cadastro:<chave>`, `financeiro`) e só prepara
propostas: quem grava é o caixa, depois do Confirmar na tela. Operadores, senhas e permissões ficam de fora de
propósito, e as configurações de nuvem, e-mail e integrações o próprio caixa já não deixa mudar de longe.

Os valores chegam do modelo como texto (`{"campo": ..., "valor": ...}`) porque as duas IAs aceitam esse formato; cada
valor é convertido aqui pelo tipo do campo. Dinheiro é sempre em centavos inteiros (R$ 5,50 = 550).
"""
from __future__ import annotations

from backend.copiloto_caixa import norm as _norm, reais

ENTIDADES_FORA = ("operadores",)        # senha e nível de acesso: só no caixa
DOCUMENTOS = ("cpf", "rg")              # documento de pessoa não vai para a IA: ela só sabe se está preenchido
OCULTO = "preenchido (oculto para a IA; veja no cadastro)"
MAX_REGISTROS = 60
MAX_EXCLUSOES = 30
MAX_CONFIGS = 40
MAX_LINHAS = 40
SIM = ("s", "sim", "true", "1", "verdadeiro", "ligado", "ligar", "on")
NAO = ("n", "nao", "false", "0", "falso", "desligado", "desligar", "off")
SEM_RETAGUARDA = "A loja ainda não ligou a retaguarda no caixa (Configurações > Nuvem), então a nuvem não tem os cadastros."
SEM_ACESSO = "O operador que está no caixa não tem acesso a {}. Quem tem esse acesso precisa entrar no caixa para pedir."


# ------------------------------------------------------------------ o que o operador do caixa pode
def limites_do_caixa(recursos) -> dict:
    """O caixa manda em `recursos` o que o operador logado alcança: "cadastro:<entidade>", "config" e "contas". Aqui
    vira o limite da conversa, para a IA não ler nem propor o que a tela do caixa negaria a esse operador."""
    recursos = [str(r) for r in recursos or [] if isinstance(r, str)][:80]
    return {"entidades": {r[len("cadastro:"):] for r in recursos if r.startswith("cadastro:")},
            "config": "config" in recursos, "contas": "contas" in recursos}


def _limites(loja) -> dict | None:
    """None: dono e fornecedor, que alcançam tudo."""
    return getattr(loja, "limites", None)


def _pode_entidade(loja, chave: str) -> bool:
    limites = _limites(loja)
    return limites is None or chave in limites["entidades"]


def pode_ver_custo(loja) -> bool:
    """O dono e o fornecedor, ou o operador que alcança o cadastro de produtos."""
    return _pode_entidade(loja, "produtos")


def _pode(loja, o_que: str) -> bool:
    limites = _limites(loja)
    return limites is None or bool(limites.get(o_que))


# ------------------------------------------------------------------ leitura do espelho
def _secao(loja, nome: str):
    guardadas = loja.__dict__.setdefault("_secoes", {})
    if nome not in guardadas:
        from backend.retaguarda import secao
        guardadas[nome] = secao(loja.db, loja.chave, nome)[0]
    return guardadas[nome]


def _esquema(loja) -> dict:
    dados = _secao(loja, "esquema")
    return dados if isinstance(dados, dict) else {}


def _entidade(loja, chave) -> dict | None:
    chave = str(chave or "").strip().lower()
    if chave in ENTIDADES_FORA:
        return None
    return next((e for e in _esquema(loja).get("entidades") or [] if e.get("chave") == chave), None)


def _entidade_ou_erro(loja, chave) -> tuple[dict | None, dict | None]:
    """(entidade, None) ou (None, {"erro": ...}): cadastro que não existe, fechado para a IA ou fora do alcance do operador."""
    ent = _entidade(loja, chave)
    if ent is None:
        return None, {"erro": "Cadastro desconhecido ou fechado para o copiloto. Use listar_cadastros."}
    if not _pode_entidade(loja, ent["chave"]):
        return None, {"erro": SEM_ACESSO.format(f"cadastro de {_titulo(ent)}")}
    return ent, None


def _linhas(loja, chave: str) -> list[dict]:
    dados = _secao(loja, f"cadastro:{chave}")
    if not isinstance(dados, dict):
        return []
    campos = dados.get("campos") or []
    return [dict(zip(campos, linha)) for linha in dados.get("linhas") or []]


def _lista(loja, nome) -> list:
    return [par for par in (_esquema(loja).get("lookups") or {}).get(nome) or [] if isinstance(par, list) and len(par) == 2]


def _rotulo_da_lista(loja, nome, ident) -> str | None:
    return next((str(rotulo) for i, rotulo in _lista(loja, nome) if i == ident), None)


def _titulo(ent: dict) -> str:
    return str(ent.get("titulo") or ent.get("chave") or "").removeprefix("Cadastro de ")


def _nome_da_linha(ent: dict, linha: dict) -> str:
    for campo in ("nome", "tipo", "descricao", "texto", *(ent.get("busca") or [])):
        if linha.get(campo):
            return str(linha[campo])[:60]
    return f"registro {linha.get('id')}"


def _mostrar(loja, campo: dict, valor) -> str:
    if valor is None or valor == "":
        return "—"
    tipo = campo.get("tipo")
    if tipo == "dinheiro":
        try:
            return reais(int(valor))
        except (TypeError, ValueError):
            return str(valor)
    if tipo == "sn":
        return "sim" if valor in (1, True, "S", "s", "1") else "não"
    if tipo == "lookup":
        return _rotulo_da_lista(loja, campo.get("lookup"), valor) or str(valor)
    if tipo == "escolha":
        return next((str(r) for v, r in campo.get("opcoes") or [] if str(v) == str(valor)), str(valor))
    return str(valor)[:80]


def _descricao_do_campo(campo: dict) -> str:
    tipo = campo.get("tipo")
    extra = {"dinheiro": "dinheiro, em centavos inteiros", "sn": "sim ou não", "int": "número inteiro",
             "decimal": "número", "data": "data AAAA-MM-DD", "hora": "hora HH:MM", "cod13": "até 13 números",
             "texto": "texto" + (f" até {campo['tamanho']} letras" if campo.get("tamanho") else "")}.get(tipo, str(tipo))
    if tipo == "lookup":
        extra = f"id de um registro de {campo.get('lookup')}"
    if tipo == "escolha":
        extra = "uma de: " + ", ".join(f"{v}={r}" for v, r in (campo.get("opcoes") or [])[:14])
    return f"{campo.get('rotulo')} ({extra}{', obrigatório' if campo.get('obrigatorio') else ''})"


def _editaveis(ent: dict) -> dict:
    return {c["nome"]: c for c in ent.get("campos") or [] if c.get("tipo") != "senha" and not c.get("somente_leitura")}


# ------------------------------------------------------------------ consultas
def listar_cadastros(loja) -> dict:
    esquema = _esquema(loja)
    if not esquema:
        return {"erro": SEM_RETAGUARDA}
    abertos = [e for e in esquema.get("entidades") or [] if e.get("chave") not in ENTIDADES_FORA]
    resposta = {"cadastros": [{"entidade": e.get("chave"), "nome": _titulo(e)} for e in abertos
                              if _pode_entidade(loja, e.get("chave"))],
                "secoes_de_configuracao": sorted({str(c.get("secao")) for c in (esquema.get("config") or {}).get("campos") or []})
                if _pode(loja, "config") else [],
                "contas_a_pagar": bool(esquema.get("contas")) and _pode(loja, "contas"),
                "caderneta": bool(esquema.get("caderneta")),
                "fica_no_caixa": "Operadores, senhas e permissões; nuvem, e-mail e integrações."}
    fechados = [_titulo(e) for e in abertos if not _pode_entidade(loja, e.get("chave"))]
    fechados += ["Configurações"] * (not _pode(loja, "config")) + ["Contas a pagar"] * (not _pode(loja, "contas"))
    if fechados:
        resposta["sem_acesso_para_este_operador"] = fechados
    return resposta


def ver_cadastro(loja, entidade, termo: str = "", registro_id=None, limite=None) -> dict:
    """Os registros de um cadastro (ou um só, completo) e os campos que dá para mudar."""
    if not _esquema(loja):
        return {"erro": SEM_RETAGUARDA}
    ent, erro = _entidade_ou_erro(loja, entidade)
    if erro:
        return erro
    campos = _editaveis(ent)
    linhas = _linhas(loja, ent["chave"])
    total = len(linhas)
    resposta: dict = {"cadastro": _titulo(ent), "entidade": ent["chave"],
                      "campos": {nome: _descricao_do_campo(c) for nome, c in campos.items()}}

    def publica(linha: dict, completa: bool) -> dict:
        saida = {"id": linha.get("id")}
        for nome, c in campos.items():
            valor = linha.get(nome)
            if not completa and (not c.get("na_grade") or valor in (None, "")):
                continue
            saida[nome] = OCULTO if nome in DOCUMENTOS and valor not in (None, "") else valor
            if c.get("tipo") == "lookup" and valor is not None:
                saida[nome.removesuffix("_id") + "_nome"] = _rotulo_da_lista(loja, c.get("lookup"), valor)
        return saida

    if registro_id is not None:
        linha = next((l for l in linhas if l.get("id") == registro_id), None)
        if linha is None:
            return {"erro": f"Registro {registro_id} não existe em {_titulo(ent)}."}
        return {**resposta, "registro": publica(linha, True)}
    palavras = _norm(termo).split()
    if palavras:
        alvos = [c for c in ("nome", "tipo", "descricao", "codigo", *(ent.get("busca") or [])) if c in campos or c == "codigo"]
        linhas = [l for l in linhas if all(w in _norm(" ".join(str(l.get(c) or "") for c in alvos)) for w in palavras)]
    try:
        limite = max(1, min(int(limite or MAX_LINHAS), 80))
    except (TypeError, ValueError):
        limite = MAX_LINHAS
    return {**resposta, "total_no_cadastro": total, "encontrados": len(linhas),
            "registros": [publica(l, False) for l in linhas[:limite]], "mostrando": min(len(linhas), limite)}


def ver_configuracoes(loja, busca: str = "", secao: str = "") -> dict:
    esquema = _esquema(loja)
    if not esquema:
        return {"erro": SEM_RETAGUARDA}
    if not _pode(loja, "config"):
        return {"erro": SEM_ACESSO.format("configurações")}
    config = esquema.get("config") or {}
    valores = config.get("valores") or {}
    palavras, alvo_secao = _norm(busca).split(), _norm(secao)
    itens = []
    for c in config.get("campos") or []:
        if alvo_secao and alvo_secao not in _norm(c.get("secao")):
            continue
        if palavras and not all(w in _norm(f"{c.get('rotulo')} {c.get('chave')} {c.get('secao')}") for w in palavras):
            continue
        item = {"chave": c.get("chave"), "nome": c.get("rotulo"), "secao": c.get("secao"), "tipo": c.get("tipo"),
                "valor": valores.get(c.get("chave"))}
        if c.get("opcoes"):
            item["opcoes"] = [f"{v}={r}" for v, r in c["opcoes"][:14]]
        itens.append(item)
    return {"encontradas": len(itens), "configuracoes": itens[:MAX_CONFIGS],
            "como_ler": "tipo sn: S = ligado, N = desligado.",
            **({"aviso": f"Mostrando {MAX_CONFIGS} de {len(itens)}: refine a busca ou passe a seção."}
               if len(itens) > MAX_CONFIGS else {})}


def contas_a_pagar(loja) -> dict:
    """Contas em aberto (com o id, para quitar) e as listas que uma conta nova precisa."""
    from backend.retaguarda import secao
    if not _pode(loja, "contas"):
        return {"erro": SEM_ACESSO.format("contas a pagar")}
    dados, quando = secao(loja.db, loja.chave, "financeiro")
    dados = dados if isinstance(dados, dict) else {}
    contas = [c for c in dados.get("contas") or [] if not c.get("dt_quitacao")]
    contas.sort(key=lambda c: str(c.get("dt_vencimento") or "9999"))
    resposta = {"atualizado_em": quando, "em_aberto": len(contas),
                "total": reais(sum(int(c.get("valor_cent") or 0) for c in contas)),
                "contas": [{"id": c.get("id"), "descricao": c.get("descricao"), "valor": reais(c.get("valor_cent")),
                            "vencimento": c.get("dt_vencimento"),
                            "fornecedor": _rotulo_da_lista(loja, "fornecedores", c.get("fornecedor_id")),
                            "previsao": bool(c.get("previsao"))} for c in contas[:40]],
                "devedores_caderneta": [{"nome": d.get("nome"), "deve": reais(-int(d.get("saldo_cent") or 0))}
                                        for d in (dados.get("devedores") or [])[:40]]}
    if _esquema(loja).get("contas"):
        resposta["para_conta_nova"] = {
            "planos": [{"subplano_id": i, "nome": r} for i, r in _lista(loja, "subplanos")[:60]],
            "formas_de_pagamento": [{"forma_id": i, "nome": r} for i, r in _lista(loja, "tipos_pagamento")[:30]],
            "fornecedores": [{"fornecedor_id": i, "nome": r} for i, r in _lista(loja, "fornecedores")[:60]]}
    return resposta


# ------------------------------------------------------------------ conversão dos valores
def _converter(loja, campo: dict, bruto):
    """(valor que vai no comando, texto para o cartão). ValueError diz o que está errado."""
    rotulo = campo.get("rotulo") or campo.get("nome")
    if isinstance(bruto, bool):
        bruto = "sim" if bruto else "não"
    texto = " ".join(str(bruto).split()) if bruto is not None else None
    if texto is None or texto == "":
        if campo.get("obrigatorio"):
            raise ValueError(f"{rotulo} não pode ficar vazio.")
        return "", "(vazio)"
    tipo = campo.get("tipo")
    if tipo == "sn":
        chave = _norm(texto)
        if chave not in SIM + NAO:
            raise ValueError(f"{rotulo}: responda sim ou não.")
        return ("S", "sim") if chave in SIM else ("N", "não")
    if tipo in ("dinheiro", "int", "lookup"):
        try:
            numero = float(str(texto).replace(",", "."))
            if numero != int(numero):
                raise ValueError
            numero = int(numero)
        except (TypeError, ValueError):
            raise ValueError(f"{rotulo}: mande " + ("o valor em centavos inteiros (R$ 5,50 = 550)." if tipo == "dinheiro"
                                                     else "um número inteiro.")) from None
        if tipo == "dinheiro":
            if abs(numero) > 100_000_000:
                raise ValueError(f"{rotulo}: valor fora do limite.")
            return numero, reais(numero)
        if tipo == "lookup":
            opcoes = _lista(loja, campo.get("lookup"))
            nome = _rotulo_da_lista(loja, campo.get("lookup"), numero)
            if opcoes and nome is None:
                raise ValueError(f"{rotulo}: não existe o id {numero} em {campo.get('lookup')} (consulte o cadastro).")
            return numero, nome or str(numero)
        return numero, str(numero)
    if tipo == "decimal":
        try:
            numero = round(float(str(texto).replace(",", ".")), 4)
        except (TypeError, ValueError):
            raise ValueError(f"{rotulo}: número inválido.") from None
        return numero, f"{numero:g}".replace(".", ",")
    if tipo == "escolha":
        for valor, nome in campo.get("opcoes") or []:
            if str(valor) == str(texto) or _norm(nome) == _norm(texto):
                return valor, str(nome)
        raise ValueError(f"{rotulo}: escolha uma das opções ({', '.join(str(r) for _, r in (campo.get('opcoes') or [])[:10])}).")
    if tipo == "cod13" and (not str(texto).isdigit() or len(str(texto)) > 13):
        raise ValueError(f"{rotulo}: só números, até 13.")
    texto = str(texto)
    if campo.get("tamanho") and len(texto) > int(campo["tamanho"]):
        raise ValueError(f"{rotulo}: no máximo {campo['tamanho']} letras.")
    return texto, texto[:80]


def _pares(itens, nome_chave: str) -> list[tuple[str, object]]:
    """[{campo, valor}] do modelo -> [(campo, valor)], aceitando também o objeto solto {campo: valor}."""
    if isinstance(itens, dict):
        return [(str(k), v) for k, v in itens.items()]
    return [(str(i.get(nome_chave) or ""), i.get("valor")) for i in itens or [] if isinstance(i, dict)]


# ------------------------------------------------------------------ propostas
def salvar_cadastro(grupo, entidade, registros) -> dict:
    loja = grupo.loja
    if not _esquema(loja):
        return {"erro": SEM_RETAGUARDA}
    ent, erro = _entidade_ou_erro(loja, entidade)
    if erro:
        return erro
    if not isinstance(registros, list) or not 0 < len(registros) <= MAX_REGISTROS:
        return {"erro": f"Informe de 1 a {MAX_REGISTROS} registros."}
    campos = _editaveis(ent)
    atuais = {l.get("id"): l for l in _linhas(loja, ent["chave"])}
    comandos, linhas, erros, nomes, novos = [], [], [], [], 0
    for registro in registros:
        if not isinstance(registro, dict):
            continue
        ident = registro.get("id")
        atual = None
        if ident is not None:
            atual = atuais.get(ident)
            if atual is None:
                erros.append(f"registro {ident} não existe em {_titulo(ent)} (consulte antes)")
                continue
        prontos, partes, falhou = {}, [], False
        for nome, valor in _pares(registro.get("campos"), "campo"):
            campo = campos.get(nome)
            if campo is None:
                erros.append(f"campo '{nome}' não existe em {_titulo(ent)} ou não pode ser mudado")
                falhou = True
                continue
            try:
                pronto, mostrado = _converter(loja, campo, valor)
            except ValueError as erro:
                erros.append(str(erro))
                falhou = True
                continue
            prontos[nome] = pronto
            if pronto == OCULTO:
                erros.append(f"{campo.get('rotulo')}: você não vê o valor atual; só mande esse campo com o número "
                             "que o usuário informou")
                falhou = True
                continue
            antes = "" if not atual else ("já preenchido" if atual.get(nome) not in (None, "") else "—") \
                if nome in DOCUMENTOS else _mostrar(loja, campo, atual.get(nome))
            partes.append(f"{campo.get('rotulo')}: {antes} → {mostrado}" if atual
                          else f"{campo.get('rotulo')}: {mostrado}")
        if falhou or not prontos:
            continue
        if atual is None:
            faltando = [c.get("rotulo") for nome, c in campos.items()
                        if c.get("obrigatorio") and c.get("padrao") is None and prontos.get(nome) in (None, "")]
            if faltando:
                erros.append("registro novo sem: " + ", ".join(str(f) for f in faltando))
                continue
            novos += 1
        nome_do_registro = _nome_da_linha(ent, atual or prontos)
        quem = nome_do_registro if atual else "Novo: " + nome_do_registro
        dados = {"entidade": ent["chave"], "valores": prontos, **({"id": ident} if atual else {})}
        comandos.append({"tipo": "cadastro.salvar", "dados": dados,
                         "resumo": f"Copiloto: {_titulo(ent)}, {quem}"[:200]})
        linhas.append(f"{quem}: " + "; ".join(partes))
        nomes.append(nome_do_registro)
    if not comandos:
        return {"erro": "Nada para gravar. " + "; ".join(erros[:6])}
    acao = "Cadastrar" if novos == len(comandos) else "Alterar"
    titulo = f"{acao} em {_titulo(ent)}: " + (nomes[0] if len(nomes) == 1 else f"{len(nomes)} registros")
    resposta = grupo._nova(titulo, linhas, comandos)
    if erros:
        resposta["ignorados"] = erros[:10]
    return resposta


def excluir_cadastro(grupo, entidade, ids) -> dict:
    loja = grupo.loja
    if not _esquema(loja):
        return {"erro": SEM_RETAGUARDA}
    ent, erro = _entidade_ou_erro(loja, entidade)
    if erro:
        return erro
    if not isinstance(ids, list) or not 0 < len(ids) <= MAX_EXCLUSOES:
        return {"erro": f"Informe de 1 a {MAX_EXCLUSOES} registros para excluir."}
    atuais = {l.get("id"): l for l in _linhas(loja, ent["chave"])}
    alvos = [atuais.get(i) for i in dict.fromkeys(ids)]
    if any(a is None for a in alvos):
        return {"erro": f"Um dos registros não existe em {_titulo(ent)} (consulte antes)."}
    linhas = [f"Excluir: {_nome_da_linha(ent, a)}" for a in alvos]
    linhas.append("Não tem volta. Registro já usado em venda ou em outro cadastro o caixa recusa; nesse caso, desative.")
    comandos = [{"tipo": "cadastro.excluir", "dados": {"entidade": ent["chave"], "id": a["id"]},
                 "resumo": f"Copiloto: excluir de {_titulo(ent)}, {_nome_da_linha(ent, a)}"[:200]} for a in alvos]
    return grupo._nova(f"Excluir de {_titulo(ent)}: "
                       + (_nome_da_linha(ent, alvos[0]) if len(alvos) == 1 else f"{len(alvos)} registros"), linhas, comandos)


def configuracoes(grupo, alteracoes) -> dict:
    loja = grupo.loja
    config = _esquema(loja).get("config") or {}
    if not config:
        return {"erro": SEM_RETAGUARDA}
    if not _pode(loja, "config"):
        return {"erro": SEM_ACESSO.format("configurações")}
    campos = {c.get("chave"): c for c in config.get("campos") or []}
    valores = config.get("valores") or {}
    pares = _pares(alteracoes, "chave")
    if not 0 < len(pares) <= MAX_CONFIGS:
        return {"erro": f"Informe de 1 a {MAX_CONFIGS} configurações."}
    prontos, linhas, erros = {}, [], []
    for chave, valor in pares:
        c = campos.get(chave)
        if c is None:
            erros.append(f"'{chave}' não existe ou só pode ser mudada no próprio caixa (use ver_configuracoes)")
            continue
        tipo = {"sn": "sn", "int": "int", "decimal": "decimal", "escolha": "escolha"}.get(c.get("tipo"), "texto")
        try:
            pronto, mostrado = _converter(loja, {"rotulo": c.get("rotulo"), "tipo": tipo, "opcoes": c.get("opcoes"),
                                                 "tamanho": 200}, valor)
        except ValueError as erro:
            erros.append(str(erro))
            continue
        antes = valores.get(chave)
        antes = {"S": "sim", "N": "não"}.get(antes, antes) if c.get("tipo") == "sn" else antes
        prontos[chave] = pronto
        linhas.append(f"{c.get('rotulo')} ({c.get('secao')}): {antes if antes not in (None, '') else '—'} → {mostrado}")
    if not prontos:
        return {"erro": "Nada para mudar. " + "; ".join(erros[:6])}
    resposta = grupo._nova("Configuração: " + (linhas[0].split(":")[0] if len(linhas) == 1 else f"{len(linhas)} ajustes"),
                           linhas, [{"tipo": "config.salvar", "dados": {"valores": prontos},
                                     "resumo": f"Copiloto: configurações ({', '.join(prontos)})"[:200]}])
    if erros:
        resposta["ignorados"] = erros[:10]
    return resposta


def _data(texto, rotulo: str, obrigatoria: bool = False) -> str | None:
    import re
    from datetime import date
    texto = str(texto or "").strip()
    if not texto:
        if obrigatoria:
            raise ValueError(f"Informe {rotulo} (AAAA-MM-DD).")
        return None
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", texto):
        raise ValueError(f"{rotulo}: use AAAA-MM-DD.")
    try:
        date.fromisoformat(texto)
    except ValueError:
        raise ValueError(f"{rotulo}: data que não existe.") from None
    return texto


def incluir_contas(grupo, contas) -> dict:
    loja = grupo.loja
    if not _pode(loja, "contas"):
        return {"erro": SEM_ACESSO.format("contas a pagar")}
    if not _esquema(loja).get("contas"):
        return {"erro": "O módulo de contas a pagar está desligado nesta loja (ou a retaguarda não está ligada)."}
    if not isinstance(contas, list) or not 0 < len(contas) <= MAX_REGISTROS:
        return {"erro": f"Informe de 1 a {MAX_REGISTROS} contas."}
    comandos, linhas = [], []
    for c in contas:
        if not isinstance(c, dict):
            continue
        descricao = " ".join(str(c.get("descricao") or "").split())[:80]
        try:
            if not descricao:
                raise ValueError("Cada conta precisa de descrição.")
            valor = c.get("valor_cent")
            if isinstance(valor, bool) or not isinstance(valor, int) or not 0 < valor <= 1_000_000_000:
                raise ValueError(f"{descricao}: informe o valor em centavos inteiros.")
            plano, forma = c.get("subplano_id"), c.get("forma_id")
            if _rotulo_da_lista(loja, "subplanos", plano) is None:
                raise ValueError(f"{descricao}: escolha o plano de contas (subplano_id de contas_a_pagar).")
            if _rotulo_da_lista(loja, "tipos_pagamento", forma) is None:
                raise ValueError(f"{descricao}: escolha a forma de pagamento (forma_id de contas_a_pagar).")
            fornecedor = c.get("fornecedor_id")
            if fornecedor is not None and _rotulo_da_lista(loja, "fornecedores", fornecedor) is None:
                raise ValueError(f"{descricao}: fornecedor não encontrado.")
            vencimento = _data(c.get("vencimento"), f"{descricao}: o vencimento", True)
            meses = c.get("meses") if isinstance(c.get("meses"), int) and not isinstance(c.get("meses"), bool) else 1
            if not 1 <= meses <= 60:
                raise ValueError(f"{descricao}: de 1 a 60 meses.")
        except ValueError as erro:
            return {"erro": str(erro)}
        dados = {"subplano_id": plano, "descricao": descricao, "tipo_pagamento_id": forma, "valor_cent": valor,
                 "dt_vencimento": vencimento, "meses": meses, "previsao": bool(c.get("previsao"))}
        if fornecedor is not None:
            dados["fornecedor_id"] = fornecedor
        for origem, destino in (("documento", "documento"), ("observacao", "nota")):
            if c.get(origem):
                dados[destino] = " ".join(str(c[origem]).split())[:80]
        comandos.append({"tipo": "conta.incluir", "dados": dados, "resumo": f"Copiloto: conta {descricao}"[:200]})
        linhas.append(f"{descricao}: {reais(valor)}" + (f" por mês, durante {meses} meses" if meses > 1 else "")
                      + f", {'primeiro vencimento' if meses > 1 else 'vence'} {vencimento[8:]}/{vencimento[5:7]}/{vencimento[:4]}, "
                      + f"{_rotulo_da_lista(loja, 'subplanos', plano)}, {_rotulo_da_lista(loja, 'tipos_pagamento', forma)}"
                      + (f", {_rotulo_da_lista(loja, 'fornecedores', fornecedor)}" if fornecedor is not None else ""))
    if not comandos:
        return {"erro": "Nenhuma conta válida."}
    return grupo._nova("Lançar " + (linhas[0].split(":")[0] if len(linhas) == 1 else f"{len(linhas)} contas a pagar"),
                       linhas, comandos)


def quitar_contas(grupo, ids, data=None) -> dict:
    loja = grupo.loja
    if not _pode(loja, "contas"):
        return {"erro": SEM_ACESSO.format("contas a pagar")}
    from backend.retaguarda import secao
    dados, _ = secao(loja.db, loja.chave, "financeiro")
    abertas = {c.get("id"): c for c in (dados or {}).get("contas") or [] if not c.get("dt_quitacao")}
    if not isinstance(ids, list) or not 0 < len(ids) <= MAX_REGISTROS:
        return {"erro": f"Informe de 1 a {MAX_REGISTROS} contas para quitar."}
    alvos = [abertas.get(i) for i in dict.fromkeys(ids)]
    if any(a is None for a in alvos):
        return {"erro": "Uma das contas não existe ou já está quitada (veja contas_a_pagar)."}
    try:
        quando = _data(data, "A data do pagamento")
    except ValueError as erro:
        return {"erro": str(erro)}
    comandos = [{"tipo": "conta.quitar", "dados": {"id": a["id"], **({"data": quando} if quando else {})},
                 "resumo": f"Copiloto: quitar {a.get('descricao')}"[:200]} for a in alvos]
    linhas = [f"Quitar: {a.get('descricao')} ({reais(a.get('valor_cent'))}, vencimento {a.get('dt_vencimento') or '—'})"
              for a in alvos]
    if quando:
        linhas.append(f"Data do pagamento: {quando[8:]}/{quando[5:7]}/{quando[:4]}")
    total = sum(int(a.get("valor_cent") or 0) for a in alvos)
    return grupo._nova("Quitar " + (str(alvos[0].get("descricao")) if len(alvos) == 1
                                    else f"{len(alvos)} contas ({reais(total)})"), linhas, comandos)


# ------------------------------------------------------------------ o que o modelo enxerga
def ferramentas(f) -> list[dict]:
    """`f(nome, descricao, props, obrigatorios)` é o montador de `copiloto._ferramentas` (põe o campo `loja` na central)."""
    par = lambda chave, descricao: {"type": "array", "items": {"type": "object", "properties": {       # noqa: E731
        chave: {"type": "string"}, "valor": {"type": "string", "description": descricao}}, "required": [chave, "valor"]}}
    return [
        f("listar_cadastros", "Os cadastros que a loja tem além de produtos (grupos, subgrupos, clientes, fornecedores, "
                              "formas de pagamento, bairros de entrega, unidades, observações, plano de contas...) e as "
                              "seções de configuração. Use para saber o nome da entidade antes de consultar."),
        f("ver_cadastro", "Registros de um cadastro e os campos que dá para mudar em cada um. Com registro_id devolve "
                          "o registro inteiro. termo filtra por nome ou código. Serve também para produtos, quando o "
                          "campo que você precisa não está em buscar_produtos (comissão, atacado, cardápio, grupo).",
          {"entidade": {"type": "string", "description": "Ex.: grupos, subgrupos, clientes, fornecedores, tipos_pagamento."},
           "termo": {"type": "string"}, "registro_id": {"type": "integer"}, "limite": {"type": "integer"}}, ["entidade"]),
        f("propor_salvar_cadastro", "Prepara a criação ou a alteração de registros de QUALQUER cadastro (menos "
                                    "operadores). Com id altera; sem id cria. Em cada registro, 'campos' é a lista "
                                    "{campo, valor} com os nomes de campo de ver_cadastro. Valor sempre como texto: "
                                    "dinheiro em centavos inteiros ('550' = R$ 5,50), sim/não, número, data AAAA-MM-DD, "
                                    "e para campo de lista o id do registro escolhido. Produto novo comum: prefira "
                                    "propor_cadastrar_produtos. Não grava: o usuário confirma na tela.",
          {"entidade": {"type": "string"},
           "registros": {"type": "array", "items": {"type": "object", "properties": {
               "id": {"type": "integer", "description": "id do registro a alterar; sem id, cria um novo."},
               "campos": par("campo", "Valor novo, como texto.")}, "required": ["campos"]}}},
          ["entidade", "registros"]),
        f("propor_excluir_cadastro", "Prepara a exclusão de registros de um cadastro. Não tem volta e o caixa recusa "
                                     "o que já foi usado: para tirar de uso sem apagar, prefira desativar (campo "
                                     "ativo). Não grava: o usuário confirma na tela.",
          {"entidade": {"type": "string"}, "ids": {"type": "array", "items": {"type": "integer"}}}, ["entidade", "ids"]),
        f("ver_configuracoes", "Configurações da loja que podem ser mudadas de longe (módulos ligados, caixa, mesas e "
                               "serviço, estoque, impressão, aparência), com o valor de agora. busca filtra pelo nome; "
                               "secao pela seção.", {"busca": {"type": "string"}, "secao": {"type": "string"}}),
        f("propor_configuracoes", "Prepara a mudança de configurações da loja: lista {chave, valor} com as chaves de "
                                  "ver_configuracoes. Liga/desliga: 'sim' ou 'não'. Não grava: o usuário confirma na "
                                  "tela.", {"alteracoes": par("chave", "Valor novo, como texto.")}, ["alteracoes"]),
        f("propor_contas_a_pagar", "Prepara o lançamento de contas a pagar novas. Use os ids de plano, forma de "
                                   "pagamento e fornecedor que vêm em contas_a_pagar (para_conta_nova). meses > 1 é "
                                   "conta mensal: repete o MESMO valor todo mês (para dividir um total em parcelas, "
                                   "mande o valor de cada parcela). Não grava: o usuário confirma na tela.",
          {"contas": {"type": "array", "items": {"type": "object", "properties": {
              "descricao": {"type": "string"}, "valor_cent": {"type": "integer"},
              "vencimento": {"type": "string", "description": "AAAA-MM-DD"},
              "subplano_id": {"type": "integer"}, "forma_id": {"type": "integer"},
              "fornecedor_id": {"type": "integer"}, "meses": {"type": "integer"},
              "documento": {"type": "string"}, "observacao": {"type": "string"},
              "previsao": {"type": "boolean", "description": "Conta ainda prevista, sem valor fechado."}},
              "required": ["descricao", "valor_cent", "vencimento", "subplano_id", "forma_id"]}}}, ["contas"]),
        f("propor_quitar_contas", "Prepara a quitação (dar como paga) de contas em aberto, pelos ids de "
                                  "contas_a_pagar. data: dia do pagamento (AAAA-MM-DD; sem ela, hoje). Não grava: o "
                                  "usuário confirma na tela.",
          {"ids": {"type": "array", "items": {"type": "integer"}}, "data": {"type": "string"}}, ["ids"]),
    ]


NOMES = ("listar_cadastros", "ver_cadastro", "propor_salvar_cadastro", "propor_excluir_cadastro", "ver_configuracoes",
         "propor_configuracoes", "propor_contas_a_pagar", "propor_quitar_contas")


def executar(nome: str, entrada: dict, loja, grupo) -> dict:
    if nome == "listar_cadastros":
        return listar_cadastros(loja)
    if nome == "ver_cadastro":
        return ver_cadastro(loja, entrada.get("entidade"), str(entrada.get("termo") or ""), entrada.get("registro_id"),
                            entrada.get("limite"))
    if nome == "propor_salvar_cadastro":
        return salvar_cadastro(grupo, entrada.get("entidade"), entrada.get("registros"))
    if nome == "propor_excluir_cadastro":
        return excluir_cadastro(grupo, entrada.get("entidade"), entrada.get("ids"))
    if nome == "ver_configuracoes":
        return ver_configuracoes(loja, str(entrada.get("busca") or ""), str(entrada.get("secao") or ""))
    if nome == "propor_configuracoes":
        return configuracoes(grupo, entrada.get("alteracoes"))
    if nome == "propor_contas_a_pagar":
        return incluir_contas(grupo, entrada.get("contas"))
    if nome == "propor_quitar_contas":
        return quitar_contas(grupo, entrada.get("ids"), entrada.get("data"))
    return {"erro": "Ferramenta desconhecida."}
