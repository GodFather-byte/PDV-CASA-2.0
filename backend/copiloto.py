"""Copiloto: a IA que conversa com o dono, o caixa e o fornecedor e mexe na loja pela retaguarda.

- Ele consulta o que a nuvem já tem da loja (espelho da retaguarda, vendas do painel, caixas) e responde em português.
  As consultas de vendas e do caixa (hora a hora, cupom por cupom, turno, fechamentos) ficam em `copiloto_caixa.py`.
- Ele não grava nada sozinho: as alterações viram propostas assinadas. A tela mostra cada uma com "Confirmar"; só a
  confirmação vira comando da retaguarda, que o caixa aplica como qualquer outra alteração feita de longe.
- Fica de fora de propósito o que mexe com dinheiro e fisco no balcão: vender, cancelar, turno, sangria e NFC-e.
- Custo: cada pergunta conta um uso na cota de IA da loja (central do fornecedor). O uso do fornecedor na central
  conta numa cota própria, "CENTRAL".
- A chave da Anthropic fica só na nuvem (ANTHROPIC_API_KEY). O modelo é COPILOTO_MODELO (padrão: o mais barato).
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from datetime import datetime
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from pathlib import Path

from fastapi import APIRouter, Body, Depends, FastAPI, HTTPException
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from backend import copiloto_caixa as caixa
from backend import ia
from backend.copiloto_caixa import norm as _norm, qtd as _qtd, reais
from backend.database import get_db
from src.fiscal import ncm as ncm_sugestoes
from src.fiscal import ncm_oficial

PASTA_WEB = Path(__file__).resolve().parent / "copiloto_web"
MODELO_PADRAO = "claude-haiku-5-5"
CHAVE_CENTRAL = "CENTRAL"
MAX_MENSAGENS = 24
MAX_TEXTO = 4000
MAX_RODADAS = 8
MAX_RESPOSTA = 6000                    # tokens: hora a hora com os produtos de um dia cheio passou de 4 mil em uso real;
#                                        mais que isto não cabe nos 90 s da chamada (o caixa espera 120 s)
MAX_ALTERACOES = 60
TIPOS_PERMITIDOS = ("cadastro.salvar", "estoque.movimento", "produtos.importar")
CAMPOS_PRODUTO = {"nome": str, "preco_cent": int, "custo_medio_cent": int, "preco_gelada_cent": int,
                  "estoque_minimo": float, "cbarra": str, "ativo": int, "controla_estoque": int, "ncm": str}
MAX_IMAGENS = 3                        # fotos por mensagem (só a última mensagem do usuário leva foto)
MAX_IMAGEM_BYTES = 1_500_000           # depois de reduzida no caixa/navegador uma foto fica bem abaixo disso
TIPOS_IMAGEM = ("image/jpeg", "image/png", "image/webp")
TIPOS_ESTOQUE = ("entrada", "saida", "contagem", "quebra", "descarte")
PERIODO = ("Datas AAAA-MM-DD, 'hoje' ou 'ontem'; sem datas = hoje (o dia de trabalho da loja); só 'de' = um dia. "
           "Máximo 62 dias.")


# ------------------------------------------------------------------ utilidades
def _segredo() -> bytes:
    base = os.environ.get("COPILOTO_SEGREDO") or os.environ.get("PDV_API_TOKEN") or "copiloto-sem-segredo"
    return hashlib.sha256(("copiloto:" + base).encode("utf-8")).digest()


def assinar(chave_loja: str, comandos: list) -> str:
    corpo = json.dumps({"loja": chave_loja, "comandos": comandos}, ensure_ascii=False, sort_keys=True,
                       separators=(",", ":"))
    return hmac.new(_segredo(), corpo.encode("utf-8"), hashlib.sha256).hexdigest()


# ------------------------------------------------------------------ o que o copiloto lê da loja
class Loja:
    """O que a nuvem sabe de uma loja, lido sob demanda pelas ferramentas."""

    def __init__(self, db: Session, chave: str, nome: str):
        self.db, self.chave, self.nome = db, chave, nome
        self._produtos = None

    def produtos(self) -> list[dict]:
        if self._produtos is None:
            from backend.retaguarda import secao
            dados, _ = secao(self.db, self.chave, "cadastro:produtos")
            if not dados:
                self._produtos = []
            else:
                campos = dados.get("campos") or []
                self._produtos = [dict(zip(campos, l)) for l in dados.get("linhas") or []]
        return self._produtos

    def produto(self, ident) -> dict | None:
        return next((p for p in self.produtos() if p.get("id") == ident), None)


def _produto_publico(p: dict) -> dict:
    return {"id": p.get("id"), "codigo": p.get("codigo"), "nome": p.get("nome"), "preco": reais(p.get("preco_cent")),
            "preco_cent": p.get("preco_cent"), "custo": reais(p.get("custo_medio_cent")),
            "estoque": p.get("qt_atual"), "estoque_minimo": p.get("estoque_minimo"),
            "controla_estoque": bool(p.get("controla_estoque")), "ativo": bool(p.get("ativo", 1)),
            "codigo_barras": p.get("cbarra") or "", "ncm": p.get("ncm") or ""}


def buscar_produtos(loja: Loja, termo: str = "", filtro: str = "", limite: int = 25) -> dict:
    from backend.retaguarda import FILTROS_PRODUTO
    lista = loja.produtos()
    if not lista:
        return {"erro": "A loja ainda não mandou o cadastro de produtos para a nuvem (ligar a retaguarda no caixa)."}
    if filtro:
        teste = FILTROS_PRODUTO.get(filtro)
        if teste is None:
            return {"erro": "Filtro desconhecido. Use: " + ", ".join(FILTROS_PRODUTO)}
        lista = [p for p in lista if teste(p)]
    palavras = _norm(termo).split()
    if palavras:
        def nota(p):
            alvo = _norm(" ".join(str(p.get(c) or "") for c in ("nome", "codigo", "cbarra", "atalho")))
            return sum(1 for w in palavras if w in alvo)
        com_nota = [(nota(p), p) for p in lista]
        maximo = max((n for n, _ in com_nota), default=0)
        lista = [p for n, p in com_nota if n and n == maximo] if maximo else []
    limite = max(1, min(int(limite or 25), 80))
    return {"encontrados": len(lista), "produtos": [_produto_publico(p) for p in lista[:limite]],
            "mostrando": min(len(lista), limite)}


resumo_vendas = caixa.resumo_vendas


def consultar_ncm(termo: str = "", produto: str = "") -> dict:
    """Procura na tabela oficial de NCM embutida no programa. `termo`: palavras da descrição oficial ou o começo do
    código; `produto`: nome comercial, para a sugestão pronta do sistema (cerveja, água, picolé...)."""
    resposta: dict = {"tabela": ncm_oficial.vigencia(), "candidatos": ncm_oficial.buscar(termo, 12) if termo else []}
    for item in resposta["candidatos"]:
        item["descricao"] = item["descricao"][:260]
    sugestao = ncm_sugestoes.sugerir(produto or termo)
    if sugestao and ncm_oficial.existe(sugestao[0]):
        resposta["sugestao_do_sistema"] = {"ncm": sugestao[0], "para": sugestao[1],
                                           "descricao": ncm_oficial.descricao(sugestao[0])[:260]}
    if not resposta["candidatos"] and "sugestao_do_sistema" not in resposta:
        resposta["aviso"] = ("Nada achado. A tabela usa os termos oficiais (ex.: refrigerante é 'águas adicionadas de "
                             "açúcar', posição 2202). Tente outras palavras ou os 4 primeiros números.")
    return resposta


def contas_a_pagar(loja: Loja) -> dict:
    from backend.retaguarda import secao
    dados, quando = secao(loja.db, loja.chave, "financeiro")
    contas = [c for c in (dados or {}).get("contas") or [] if not c.get("dt_quitacao")]
    contas.sort(key=lambda c: str(c.get("dt_vencimento") or "9999"))
    return {"atualizado_em": quando, "em_aberto": len(contas),
            "total": reais(sum(int(c.get("valor_cent") or 0) for c in contas)),
            "contas": [{"descricao": c.get("descricao"), "valor": reais(c.get("valor_cent")),
                        "vencimento": c.get("dt_vencimento")} for c in contas[:40]],
            "devedores_caderneta": [{"nome": d.get("nome"), "deve": reais(-int(d.get("saldo_cent") or 0))}
                                    for d in ((dados or {}).get("devedores") or [])[:40]]}


def alteracoes_recentes(loja: Loja) -> dict:
    from backend.retaguarda import historico
    itens = historico(loja.db, loja.chave)["comandos"][:20]
    return {"alteracoes": [{"resumo": c["resumo"], "situacao": c["situacao"], "pedido_em": c["criado_em"],
                            "detalhe": c["detalhe"]} for c in itens]}


# ------------------------------------------------------------------ propostas (o usuário confirma na tela)
class Propostas:
    def __init__(self, loja: Loja):
        self.loja = loja
        self.itens: list[dict] = []

    def _nova(self, titulo: str, linhas: list[str], comandos: list[dict]) -> dict:
        proposta = {"id": f"P{len(self.itens) + 1}", "loja": self.loja.chave, "titulo": titulo[:160],
                    "linhas": [l[:200] for l in linhas][:MAX_ALTERACOES], "comandos": comandos}
        proposta["assinatura"] = assinar(self.loja.chave, comandos)
        self.itens.append(proposta)
        return {"proposta": proposta["id"], "situacao": "aguardando o usuário confirmar na tela",
                "resumo": linhas[:10]}

    def alterar_produtos(self, alteracoes: list) -> dict:
        if not isinstance(alteracoes, list) or not alteracoes:
            return {"erro": "Nenhuma alteração informada."}
        if len(alteracoes) > MAX_ALTERACOES:
            return {"erro": f"No máximo {MAX_ALTERACOES} produtos por proposta."}
        comandos, linhas, erros = [], [], []
        for alt in alteracoes:
            if not isinstance(alt, dict):
                continue
            p = self.loja.produto(alt.get("produto_id"))
            if p is None:
                erros.append(f"produto {alt.get('produto_id')} não existe (busque antes)")
                continue
            valores, partes = {}, []
            for campo, tipo in CAMPOS_PRODUTO.items():
                if campo not in alt or alt[campo] is None:
                    continue
                valor = alt[campo]
                try:
                    valor = tipo(valor) if tipo is not str else " ".join(str(valor).split())[:50]
                except (TypeError, ValueError):
                    erros.append(f"{p['nome']}: {campo} inválido")
                    continue
                if tipo is int and campo.endswith("_cent") and not 0 <= valor <= 100_000_000:
                    erros.append(f"{p['nome']}: valor fora do limite")
                    continue
                if campo == "nome" and not valor:
                    continue
                if campo == "ncm":
                    valor = ncm_oficial.limpar(valor)
                    if not ncm_oficial.existe(valor):
                        erros.append(f"{p['nome']}: NCM {valor or '(vazio)'} não existe na tabela oficial "
                                     "(use consultar_ncm)")
                        continue
                    valores[campo] = valor
                    partes.append(f"NCM: {p.get('ncm') or '—'} → {valor} ({ncm_oficial.descricao(valor)[:90]})")
                    continue
                if campo in ("ativo", "controla_estoque"):
                    valor = 1 if valor else 0
                valores[campo] = valor
                antes = p.get(campo)
                if campo.endswith("_cent"):
                    partes.append(f"{campo.replace('_cent', '').replace('_medio', '').replace('_', ' ')}: "
                                  f"{reais(antes)} → {reais(valor)}")
                elif campo in ("ativo", "controla_estoque"):
                    partes.append(f"{campo.replace('_', ' ')}: {'sim' if valor else 'não'}")
                else:
                    partes.append(f"{campo.replace('_', ' ')}: {antes or '—'} → {valor}")
            if not valores:
                continue
            comandos.append({"tipo": "cadastro.salvar",
                             "dados": {"entidade": "produtos", "id": p["id"], "valores": valores},
                             "resumo": f"Copiloto: {p['nome']} ({', '.join(valores)})"[:200]})
            linhas.append(f"{p['nome']}: " + "; ".join(partes))
        if not comandos:
            return {"erro": "Nada para alterar. " + "; ".join(erros[:5])}
        titulo = "Alterar " + (linhas[0].split(":")[0] if len(linhas) == 1 else f"{len(linhas)} produtos")
        r = self._nova(titulo, linhas, comandos)
        if erros:
            r["ignorados"] = erros[:10]
        return r

    def ajustar_estoque(self, ajustes: list) -> dict:
        if not isinstance(ajustes, list) or not ajustes:
            return {"erro": "Nenhum ajuste informado."}
        if len(ajustes) > MAX_ALTERACOES:
            return {"erro": f"No máximo {MAX_ALTERACOES} ajustes por proposta."}
        comandos, linhas, erros = [], [], []
        nomes = {"entrada": "entrada de", "saida": "saída de", "contagem": "contagem: fica com",
                 "quebra": "quebra de", "descarte": "descarte de"}
        for a in ajustes:
            if not isinstance(a, dict):
                continue
            p = self.loja.produto(a.get("produto_id"))
            tipo = str(a.get("tipo") or "")
            try:
                quantidade = round(float(a.get("quantidade")), 4)
            except (TypeError, ValueError):
                quantidade = -1
            if p is None or tipo not in TIPOS_ESTOQUE or quantidade < 0 or quantidade > 1_000_000 \
                    or (quantidade == 0 and tipo != "contagem"):
                erros.append(f"ajuste inválido para o produto {a.get('produto_id')}")
                continue
            motivo = " ".join(str(a.get("motivo") or "").split())[:60] or "Ajuste pelo copiloto"
            comandos.append({"tipo": "estoque.movimento",
                             "dados": {"produto_id": p["id"], "tipo": tipo, "quantidade": quantidade,
                                       "descricao": motivo},
                             "resumo": f"Copiloto: estoque de {p['nome']} ({tipo} {_qtd(quantidade)})"[:200]})
            linhas.append(f"{p['nome']}: {nomes[tipo]} {_qtd(quantidade)} (hoje {_qtd(p.get('qt_atual'))})")
        if not comandos:
            return {"erro": "Nenhum ajuste válido. " + "; ".join(erros[:5])}
        r = self._nova("Estoque de " + (linhas[0].split(":")[0] if len(linhas) == 1 else f"{len(linhas)} produtos"),
                       linhas, comandos)
        if erros:
            r["ignorados"] = erros[:10]
        return r

    def cadastrar_produtos(self, produtos: list) -> dict:
        if not isinstance(produtos, list) or not produtos:
            return {"erro": "Nenhum produto informado."}
        if len(produtos) > MAX_ALTERACOES:
            return {"erro": f"No máximo {MAX_ALTERACOES} produtos por proposta."}
        limpos = ia.limpar_produtos({"produtos": produtos})
        existentes = {_norm(p.get("nome")) for p in self.loja.produtos()}
        repetidos = [p["nome"] for p in limpos if _norm(p["nome"]) in existentes]
        if repetidos:
            return {"erro": "Já existe produto com este nome: " + ", ".join(repetidos[:5])
                            + ". Para mudar preço ou estoque de um produto existente use as outras ferramentas."}
        if not limpos:
            return {"erro": "Informe ao menos o nome de cada produto."}
        sem_preco = [p["nome"] for p in limpos if not p["preco_cent"]]
        if sem_preco:
            return {"erro": "Falta o preço de venda de: " + ", ".join(sem_preco[:5]) + ". Pergunte ao usuário."}
        linhas = [f"{p['nome']}: {reais(p['preco_cent'])}"
                  + (f", custo {reais(p['custo_cent'])}" if p["custo_cent"] else "")
                  + (f", estoque inicial {_qtd(p['quantidade'])}" if p["quantidade"] else "")
                  + (f", grupo {p['grupo']}" if p["grupo"] else "") for p in limpos]
        comandos = [{"tipo": "produtos.importar",
                     "dados": {"linhas": ia.linhas_para_importar(limpos), "modo_quantidade": "somar",
                               "atualizar_existentes": False, "casar_barras": True},
                     "resumo": f"Copiloto: cadastro de {len(limpos)} produto(s)"}]
        return self._nova("Cadastrar " + (limpos[0]["nome"] if len(limpos) == 1 else f"{len(limpos)} produtos"),
                          linhas, comandos)


# ------------------------------------------------------------------ ferramentas que o modelo enxerga
def _ferramentas(central: bool) -> list[dict]:
    loja = {"loja": {"type": "string", "description": "Chave da loja (veja listar_lojas)."}} if central else {}
    req = ["loja"] if central else []

    def f(nome, descricao, props=None, obrig=None):
        return {"name": nome, "description": descricao,
                "input_schema": {"type": "object", "properties": {**loja, **(props or {})},
                                 "required": req + (obrig or [])}}

    numero_produto = {"type": "integer", "description": "id do produto (de buscar_produtos)."}
    datas = {"de": {"type": "string"}, "ate": {"type": "string"}}
    faixa = {"hora_de": {"type": "integer", "description": "Hora inicial, 0 a 23."},
             "hora_ate": {"type": "integer", "description": "Hora final, 0 a 23, inteira: 23 vai até 23:59."}}
    lista = [
        f("buscar_produtos", "Procura produtos da loja por nome, código ou código de barras, ou por filtro. "
                             "Devolve id, preço, custo e estoque. Use antes de propor qualquer alteração.",
          {"termo": {"type": "string"},
           "filtro": {"type": "string", "enum": ["", "estoque_baixo", "sem_estoque", "sem_preco", "abaixo_custo",
                                                 "sem_ncm", "sem_codigo_barras", "sem_foto"]},
           "limite": {"type": "integer"}}),
        f("resumo_vendas", "Resumo das vendas fechadas num período: faturamento, ticket médio, descontos, canceladas, "
                           "devoluções, formas de pagamento, operadores, categorias, os 15 mais vendidos e, com mais de "
                           "um dia, o total de cada dia. " + PERIODO, datas),
        f("vendas_por_hora", "Vendas hora a hora, com os produtos vendidos em cada hora (quantidade e valor de cada "
                             "um). Use para 'vendas por hora', 'o que vendeu às 22h', 'qual o horário mais forte' e "
                             "'em que hora sai mais tal produto'. Com mais de um dia, cada hora soma os dias. "
                             "hora_de e hora_ate (0 a 23) limitam a faixa; produto filtra pelo nome. " + PERIODO,
          {**datas, **faixa, "produto": {"type": "string"},
           "limite_produtos": {"type": "integer", "description": "Produtos por hora. Sem isto, vêm todos os que "
                                                                 "cabem numa resposta."}}),
        f("produtos_vendidos", "Tudo o que vendeu no período, produto por produto: quantidade, valor e categoria, "
                               "mais o total por categoria. É a lista completa (o resumo só traz os 15 primeiros). "
                               "termo filtra pelo nome; categoria pelo grupo; ordem: valor, quantidade ou nome. "
                               + PERIODO,
          {**datas, "termo": {"type": "string"}, "categoria": {"type": "string"},
           "ordem": {"type": "string", "enum": ["valor", "quantidade", "nome"]},
           "limite": {"type": "integer", "description": "Produtos na lista (padrão 80, máximo 300)."}}),
        f("listar_vendas", "Vendas uma a uma (cupom por cupom): hora, operador, onde foi (balcão, comanda, mesa, "
                           "entrega), total, pagamentos, itens, desconto e, nas canceladas, o motivo e quem cancelou. "
                           "Filtros: operador, forma de pagamento, situacao, produto, cupom, com_desconto, valor "
                           "mínimo e faixa de hora. 20 por página, da mais recente para a mais antiga; ordem "
                           "'maiores' põe as de maior valor primeiro. " + PERIODO,
          {**datas, **faixa, "operador": {"type": "string"},
           "forma": {"type": "string", "description": "Forma de pagamento: dinheiro, pix, débito, crédito..."},
           "situacao": {"type": "string", "enum": ["", "fechada", "cancelada"]}, "produto": {"type": "string"},
           "cupom": {"type": "integer"}, "com_desconto": {"type": "boolean"},
           "valor_minimo_cent": {"type": "integer", "description": "Só vendas a partir deste total, em centavos."},
           "ordem": {"type": "string", "enum": ["recentes", "antigas", "maiores"]}, "pagina": {"type": "integer"}}),
        f("situacao_caixas", "Cada caixa da loja agora: versão do programa, último contato com a nuvem e o turno "
                             "aberto (operador, hora da abertura, valor inicial, vendas, recebido por forma de "
                             "pagamento, sangrias, suprimentos e valor esperado na gaveta)."),
        f("fechamentos_e_sangrias", "Turnos fechados (operador, abertura e fechamento, valor inicial, contado, "
                                    "esperado, sobra ou falta, formas conferidas) e sangrias (valor, motivo, hora, "
                                    "operador) de um período. Sem datas = últimos 7 dias; guarda cerca de 31 dias. "
                                    "Datas AAAA-MM-DD, 'hoje' ou 'ontem'.", datas),
        f("comandas_abertas", "Comandas e mesas abertas agora (bares e restaurantes): total, pago, quanto falta "
                              "pagar, há quanto tempo está aberta e os itens."),
        f("contas_a_pagar", "Contas a pagar em aberto e quem deve na caderneta."),
        f("alteracoes_recentes", "Últimas alterações pedidas pela retaguarda/copiloto e se o caixa já aplicou."),
        f("consultar_ncm", "Procura o NCM (classificação fiscal, 8 números) na tabela oficial que vem no programa. "
                           "'termo': palavras da descrição oficial ou o começo do código (ex.: '2202'); 'produto': "
                           "nome comercial para a sugestão pronta do sistema. Use sempre antes de propor um NCM.",
          {"termo": {"type": "string"}, "produto": {"type": "string"}}),
        f("propor_alterar_produtos", "Prepara a alteração de produtos existentes (preço, custo, nome, estoque "
                                     "mínimo, código de barras, ativo, NCM). Não grava: o usuário confirma na tela. "
                                     "Valores em centavos inteiros (R$ 5,50 = 550). NCM: 8 números que existam na "
                                     "tabela oficial.",
          {"alteracoes": {"type": "array", "items": {"type": "object", "properties": {
              "produto_id": numero_produto, "nome": {"type": "string"}, "preco_cent": {"type": "integer"},
              "custo_medio_cent": {"type": "integer"}, "preco_gelada_cent": {"type": "integer"},
              "estoque_minimo": {"type": "number"}, "cbarra": {"type": "string"}, "ativo": {"type": "boolean"},
              "ncm": {"type": "string"},
              "controla_estoque": {"type": "boolean"}}, "required": ["produto_id"]}}}, ["alteracoes"]),
        f("propor_ajuste_estoque", "Prepara movimentos de estoque: entrada (chegou mercadoria), saida, contagem "
                                   "(o estoque passa a ser exatamente a quantidade), quebra ou descarte. Não grava: o "
                                   "usuário confirma na tela.",
          {"ajustes": {"type": "array", "items": {"type": "object", "properties": {
              "produto_id": numero_produto, "tipo": {"type": "string", "enum": list(TIPOS_ESTOQUE)},
              "quantidade": {"type": "number"}, "motivo": {"type": "string"}},
              "required": ["produto_id", "tipo", "quantidade"]}}}, ["ajustes"]),
        f("propor_cadastrar_produtos", "Prepara o cadastro de produtos novos (nome completo, preço de venda, custo, "
                                       "estoque inicial, grupo, unidade, código de barras). Não grava: o usuário "
                                       "confirma na tela. Centavos inteiros.",
          {"produtos": {"type": "array", "items": {"type": "object", "properties": {
              "nome": {"type": "string"}, "preco_cent": {"type": "integer"}, "custo_cent": {"type": "integer"},
              "quantidade": {"type": "number"}, "grupo": {"type": "string"}, "unidade": {"type": "string"},
              "codigo_barras": {"type": "string"}}, "required": ["nome", "preco_cent"]}}}, ["produtos"]),
    ]
    if central:
        lista.insert(0, {"name": "listar_lojas", "description": "Todas as lojas do fornecedor: chave, nome, programa, "
                                                                "licença, versão e último contato dos caixas.",
                         "input_schema": {"type": "object", "properties": {}}})
    return lista


def _sistema(nome: str, central: bool, origem: str, dia_da_loja: str = "") -> str:
    hoje = datetime.now().strftime("%Y-%m-%d (%A) %H:%M")
    dia = dia_da_loja or ("Cada loja tem o seu dia de trabalho, que vira de madrugada: nas ferramentas use 'hoje' e "
                          "'ontem' e confira o período que elas devolvem.")
    quem = {"caixa": "o operador no caixa da loja", "dono": "o dono da loja pelo celular ou computador",
            "fornecedor": "o fornecedor do sistema (WB Sistemas), dono do WillPDV"}.get(origem, "o usuário")
    escopo = ("Você atende todas as lojas do fornecedor: use listar_lojas para achar a chave e passe 'loja' em cada "
              "ferramenta." if central else f"Você atende só a loja {nome}.")
    return (
        f"Você é o {nome}, o copiloto do WillPDV (sistema de caixa de bares, adegas, restaurantes, hotéis e lojas). "
        f"Quem fala com você agora é {quem}. {escopo} Agora é {hoje}. {dia}\n"
        "Responda sempre em português do Brasil, direto, como um gerente experiente. Dinheiro em R$ com vírgula. Use "
        "as ferramentas para consultar dados reais; nunca invente produto, preço, estoque ou venda. Se o dado não "
        "está em nenhuma ferramenta, diga que a nuvem não guarda isso e que dá para ver no próprio caixa.\n"
        "Vendas e caixa: responda completo e específico, com os números exatos que a ferramenta devolveu (valores, "
        "quantidades, horas, cupons, nomes de produto e de operador). Não troque por resumo o que foi pedido em "
        "detalhe, não arredonde e não deixe linha de fora. Vendas por hora: use vendas_por_hora e escreva um bloco "
        "por hora, na ordem recebida: a hora, quantas vendas e o total, e embaixo cada produto com a quantidade e o "
        "valor; feche com o total do período e a hora mais forte. O que vendeu, produto por produto: "
        "produtos_vendidos. Uma venda, um cupom, um cancelamento ou um desconto: listar_vendas. Dinheiro no caixa, "
        "turno e operador de agora: situacao_caixas. Fechamento, sobra, falta e sangria: fechamentos_e_sangrias. "
        "Comandas e mesas abertas: comandas_abertas. Diga sempre o período consultado e, quando a ferramenta "
        "informar, até que horas a nuvem está em dia. Se a ferramenta avisar que encurtou uma lista, diga o que ficou "
        "de fora e como pedir. Pergunta simples continua com resposta curta.\n"
        "Escreva em texto simples: a tela não mostra negrito, título nem tabela. Não use asterisco, cerquilha nem "
        "barra vertical; ponha um item por linha e uma linha em branco entre os blocos.\n"
        "Para mudar algo (preço, custo, nome, estoque, cadastro novo) use as ferramentas propor_*: elas NÃO gravam, "
        "só preparam. Depois de propor, diga em uma frase o que vai mudar e peça para o usuário tocar em Confirmar no "
        "cartão que aparece na tela. Antes de propor, busque o produto para ter o id certo; se houver mais de um "
        "parecido, pergunte qual. Reajuste em massa (ex.: 'aumente 10% as cervejas'): busque, calcule cada preço "
        "arredondando para os 10 centavos e proponha tudo numa proposta só.\n"
        "NCM (classificação fiscal da nota): para preencher, busque os produtos (filtro sem_ncm), use consultar_ncm "
        "para cada tipo de produto e proponha com propor_alterar_produtos (campo ncm). Só proponha código que veio de "
        "consultar_ncm. Se ficar em dúvida entre dois códigos, diga a dúvida e pergunte em vez de chutar. Sempre "
        "avise em uma frase que o contador da loja deve conferir, porque NCM errado muda o imposto.\n"
        "Fotos: o usuário pode mandar foto de produto, prateleira, nota de compra ou lista escrita. Leia o que der "
        "(nome, marca, volume, código de barras, preço) e use para achar o produto, sugerir o NCM ou preparar um "
        "cadastro. Se a foto estiver ilegível, peça outra. Não descreva pessoas que apareçam na foto.\n"
        "Vendas, turno, fechamento e sangria você consulta e explica, mas não executa: você não vende, não cancela "
        "venda, não abre nem fecha turno, não faz sangria, não emite nota fiscal e não mexe em senhas e permissões; "
        "diga que isso é feito no próprio caixa. Os dados da nuvem podem estar alguns "
        "minutos atrasados em relação ao caixa; as alterações confirmadas chegam ao caixa em segundos se ele estiver "
        "ligado e com internet.")


def _executar(db: Session, nome: str, entrada: dict, lojas: dict, propostas: dict, abrir_loja, central: bool,
              origem: str = "") -> dict:
    entrada = entrada if isinstance(entrada, dict) else {}
    if nome == "listar_lojas":
        return {"lojas": listar_lojas(db)} if central else {"erro": "Ferramenta desconhecida."}
    if nome == "consultar_ncm":
        return consultar_ncm(str(entrada.get("termo") or ""), str(entrada.get("produto") or ""))
    try:
        loja = abrir_loja(entrada.get("loja") if central else None)
    except HTTPException as e:
        return {"erro": str(e.detail)}
    lojas[loja.chave] = loja
    grupo = propostas.setdefault(loja.chave, Propostas(loja))
    try:
        if nome == "buscar_produtos":
            return buscar_produtos(loja, str(entrada.get("termo") or ""), str(entrada.get("filtro") or ""),
                                   entrada.get("limite") or 25)
        de, ate = str(entrada.get("de") or ""), str(entrada.get("ate") or "")
        if nome == "resumo_vendas":
            return caixa.resumo_vendas(loja, de, ate)
        if nome == "vendas_por_hora":
            return caixa.vendas_por_hora(loja, de, ate, entrada.get("hora_de"), entrada.get("hora_ate"),
                                         str(entrada.get("produto") or ""), entrada.get("limite_produtos"))
        if nome == "produtos_vendidos":
            return caixa.produtos_vendidos(loja, de, ate, str(entrada.get("termo") or ""),
                                           str(entrada.get("categoria") or ""), str(entrada.get("ordem") or ""),
                                           entrada.get("limite"))
        if nome == "listar_vendas":
            return caixa.listar_vendas(
                loja, de, ate, entrada.get("hora_de"), entrada.get("hora_ate"), str(entrada.get("operador") or ""),
                str(entrada.get("forma") or ""), str(entrada.get("situacao") or ""), str(entrada.get("produto") or ""),
                entrada.get("cupom"), bool(entrada.get("com_desconto")), entrada.get("valor_minimo_cent"),
                str(entrada.get("ordem") or ""), entrada.get("pagina"))
        if nome == "situacao_caixas":
            return caixa.situacao_caixas(loja, origem)
        if nome == "fechamentos_e_sangrias":
            return caixa.fechamentos_e_sangrias(loja, de, ate)
        if nome == "comandas_abertas":
            return caixa.comandas_abertas(loja)
        if nome == "contas_a_pagar":
            return contas_a_pagar(loja)
        if nome == "alteracoes_recentes":
            return alteracoes_recentes(loja)
        if nome == "propor_alterar_produtos":
            return grupo.alterar_produtos(entrada.get("alteracoes"))
        if nome == "propor_ajuste_estoque":
            return grupo.ajustar_estoque(entrada.get("ajustes"))
        if nome == "propor_cadastrar_produtos":
            return grupo.cadastrar_produtos(entrada.get("produtos"))
    except (TypeError, ValueError, KeyError) as e:
        return {"erro": f"Não consegui fazer isso: {e}"}
    return {"erro": "Ferramenta desconhecida."}


def listar_lojas(db: Session) -> list[dict]:
    from backend.main import Loja as LojaNuvem
    from backend.painel import PainelCaixa
    caixas: dict[str, list] = {}
    for c in db.query(PainelCaixa).all():
        try:
            versao = (json.loads(c.dados) or {}).get("versao_programa") or ""
        except (TypeError, ValueError, AttributeError):
            versao = ""
        caixas.setdefault(c.chave_loja, []).append({"terminal": c.terminal, "versao": versao,
                                                    "ultimo_contato": c.recebido_em})
    return [{"chave": l.chave_loja, "nome": l.nome, "ativa": bool(l.ativa), "programa": l.edicao or "willpdv",
             "licenca_ate": l.licenca_ate, "caixas": caixas.get(l.chave_loja, [])}
            for l in db.query(LojaNuvem).order_by(LojaNuvem.nome).all()]


# ------------------------------------------------------------------ conversa com a API
def _chamar(corpo: dict, abrir=urlopen) -> dict:
    pedido = Request(ia.URL_API, data=json.dumps(corpo).encode("utf-8"), method="POST", headers={
        "x-api-key": os.environ.get("ANTHROPIC_API_KEY", ""), "anthropic-version": "2023-06-01",
        "content-type": "application/json"})
    try:
        with abrir(pedido, timeout=90) as resposta:
            return json.loads(resposta.read().decode("utf-8"))
    except HTTPError as e:
        raise HTTPException(status_code=502, detail=f"A IA respondeu com erro ({e.code}). Tente de novo.") from None
    except (URLError, OSError, ValueError):
        raise HTTPException(status_code=502, detail="Sem resposta da IA agora. Tente de novo.") from None


def _imagens(mensagem: dict) -> list[dict]:
    """Fotos da mensagem no formato da API: [{tipo, dados em base64}] -> blocos `image`. Recusa o que não é imagem."""
    import base64
    import binascii
    fotos = mensagem.get("imagens")
    if not fotos:
        return []
    if not isinstance(fotos, list) or len(fotos) > MAX_IMAGENS:
        raise HTTPException(status_code=422, detail=f"Mande no máximo {MAX_IMAGENS} fotos por mensagem.")
    blocos = []
    for foto in fotos:
        tipo = str((foto or {}).get("tipo") or "") if isinstance(foto, dict) else ""
        dados = "".join(str((foto or {}).get("dados") or "").split()) if isinstance(foto, dict) else ""
        if tipo not in TIPOS_IMAGEM or not dados:
            raise HTTPException(status_code=422, detail="Foto em formato não aceito (use JPG ou PNG).")
        try:
            bruto = base64.b64decode(dados, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=422, detail="Foto corrompida. Tire outra.") from None
        if not bruto or len(bruto) > MAX_IMAGEM_BYTES:
            raise HTTPException(status_code=422, detail="Foto grande demais. Tire outra mais de perto.")
        assinaturas = {"image/jpeg": (b"\xff\xd8\xff",), "image/png": (b"\x89PNG\r\n\x1a\n",), "image/webp": (b"RIFF",)}
        if not bruto.startswith(assinaturas[tipo]):
            raise HTTPException(status_code=422, detail="O arquivo enviado não é uma foto.")
        blocos.append({"type": "image", "source": {"type": "base64", "media_type": tipo, "data": dados}})
    return blocos


def _historico(mensagens) -> list[dict]:
    if not isinstance(mensagens, list) or not mensagens:
        raise HTTPException(status_code=422, detail="Escreva uma mensagem.")
    recentes = [m for m in mensagens[-MAX_MENSAGENS:] if isinstance(m, dict) and m.get("papel") in ("usuario", "copiloto")]
    saida = []
    for posicao, m in enumerate(recentes):
        texto = str(m.get("texto") or "").strip()[:MAX_TEXTO]
        # Só a última mensagem (a pergunta de agora) leva foto: as antigas viram um aviso, para não pagar de novo.
        ultima = posicao == len(recentes) - 1
        fotos = _imagens(m) if ultima and m["papel"] == "usuario" else []
        if not fotos and m.get("imagens") and m["papel"] == "usuario":
            texto = (texto + "\n" if texto else "") + "[o usuário mandou foto(s) nesta mensagem]"
        if fotos and not texto:
            texto = "Veja a(s) foto(s)."
        if not texto:
            continue
        papel = "user" if m["papel"] == "usuario" else "assistant"
        if saida and saida[-1]["role"] == papel and isinstance(saida[-1]["content"], str) and not fotos:
            saida[-1]["content"] += "\n" + texto
        elif saida and saida[-1]["role"] == papel and fotos:
            saida[-1]["content"] = [*fotos, {"type": "text", "text": saida[-1]["content"] + "\n" + texto}]
        else:
            saida.append({"role": papel, "content": [*fotos, {"type": "text", "text": texto}] if fotos else texto})
    while saida and saida[0]["role"] != "user":
        saida.pop(0)
    if not saida or saida[-1]["role"] != "user":
        raise HTTPException(status_code=422, detail="Escreva uma mensagem.")
    return saida


def conversar(db: Session, *, nome: str, origem: str, mensagens, abrir_loja, registro, central: bool = False,
              abrir=urlopen) -> dict:
    """Uma pergunta do usuário: o modelo consulta e propõe com as ferramentas até responder em texto."""
    historico = _historico(mensagens)
    modelo = os.environ.get("COPILOTO_MODELO") or MODELO_PADRAO
    ferramentas = _ferramentas(central)
    dia_da_loja = ""
    if not central:
        try:
            dia_da_loja = caixa.contexto_do_dia(abrir_loja(None))
        except HTTPException:
            dia_da_loja = ""
    sistema = _sistema(nome, central, origem, dia_da_loja)
    lojas: dict = {}
    propostas: dict = {}
    entrada = saida = 0
    texto = ""
    for _ in range(MAX_RODADAS):
        dados = _chamar({"model": modelo, "max_tokens": MAX_RESPOSTA, "system": sistema, "tools": ferramentas,
                         "messages": historico}, abrir)
        uso = dados.get("usage") or {}
        entrada += int(uso.get("input_tokens") or 0) + int(uso.get("cache_read_input_tokens") or 0) \
            + int(uso.get("cache_creation_input_tokens") or 0)
        saida += int(uso.get("output_tokens") or 0)
        blocos = [b for b in dados.get("content") or [] if isinstance(b, dict)]
        texto = "\n".join(b.get("text", "") for b in blocos if b.get("type") == "text").strip()
        chamadas = [b for b in blocos if b.get("type") == "tool_use"]
        if dados.get("stop_reason") == "max_tokens" and texto:
            # Sem o aviso, a lista acabaria no meio de uma linha e o usuário acharia que aquilo era tudo.
            texto += ("\n\n(A resposta ficou longa e parou aqui. Peça a continuação, um período menor ou uma parte "
                      "de cada vez.)")
        if dados.get("stop_reason") != "tool_use" or not chamadas:
            break
        historico.append({"role": "assistant", "content": blocos})
        resultados = []
        for b in chamadas:
            r = _executar(db, str(b.get("name")), b.get("input"), lojas, propostas, abrir_loja, central, origem)
            resultados.append({"type": "tool_result", "tool_use_id": b.get("id"),
                               "content": json.dumps(r, ensure_ascii=False, default=str)[:30000]})
        historico.append({"role": "user", "content": resultados})
    else:
        texto = texto or "Precisei de muitas consultas para isso. Pode dividir o pedido em partes menores?"
    ia._anotar(db, registro, "copiloto", (modelo, entrada, saida), bool(texto))
    cartoes = [{k: p[k] for k in ("id", "loja", "titulo", "linhas", "comandos", "assinatura")}
               for grupo in propostas.values() for p in grupo.itens]
    return {"texto": texto or "Pronto.", "propostas": cartoes}


def confirmar(db: Session, chave_loja: str, proposta: dict, autor: str) -> dict:
    """A proposta volta da tela: confere a assinatura e vira comando(s) da retaguarda."""
    from backend import retaguarda
    if not isinstance(proposta, dict):
        raise HTTPException(status_code=422, detail="Proposta inválida.")
    comandos = proposta.get("comandos")
    if not isinstance(comandos, list) or not 0 < len(comandos) <= MAX_ALTERACOES:
        raise HTTPException(status_code=422, detail="Proposta inválida.")
    if proposta.get("loja") != chave_loja or not hmac.compare_digest(
            str(proposta.get("assinatura") or ""), assinar(chave_loja, comandos)):
        raise HTTPException(status_code=403, detail="Esta proposta não é desta loja ou foi alterada. Peça de novo ao "
                                                    "copiloto.")
    if any(not isinstance(c, dict) or c.get("tipo") not in TIPOS_PERMITIDOS for c in comandos):
        raise HTTPException(status_code=422, detail="Proposta inválida.")
    criados = []
    for c in comandos:
        comando = retaguarda.criar(db, chave_loja, {"tipo": c["tipo"], "dados": dict(c["dados"]),
                                                    "resumo": c.get("resumo")},
                                   autor, liberar_importacao=c["tipo"] == "produtos.importar")
        criados.append(retaguarda.publico(comando))
    return {"comandos": criados}


# ------------------------------------------------------------------ rotas
def _nome_loja(db: Session, chave_loja: str) -> str:
    from backend.main import Loja as LojaNuvem
    loja = db.query(LojaNuvem).filter_by(chave_loja=chave_loja).first()
    return (loja.nome if loja else chave_loja) or chave_loja


def nome_copiloto(nome_loja: str) -> str:
    return "Copiloto " + " ".join(str(nome_loja or "").split())[:60]


def _liberar_central(db: Session):
    r = ia._registro(db, CHAVE_CENTRAL)
    if not r.ativa:
        r.ativa = True
        r.cota_usos = max(r.cota_usos, 2000)
    if r.usos_mes >= r.cota_usos:
        raise HTTPException(status_code=429, detail="A cota do copiloto da central acabou neste mês.")
    if not os.environ.get("ANTHROPIC_API_KEY"):
        raise HTTPException(status_code=503, detail="A IA ainda não foi configurada na nuvem (ANTHROPIC_API_KEY).")
    return r


def _rotas_da_loja(router: APIRouter, prefixo: str, loja_da_sessao, autor: str, cobrar_da_loja: bool,
                   ao_confirmar=None) -> None:
    def abridor(db: Session, chave_loja: str):
        nome = _nome_loja(db, chave_loja)
        return lambda _=None: Loja(db, chave_loja, nome)

    @router.get(prefixo)
    def ver(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        nome = _nome_loja(db, chave_loja)
        if cobrar_da_loja:
            s = ia.situacao(db, chave_loja)
            db.commit()
            return {"nome": nome_copiloto(nome), "ativo": s["ativa"] and s["configurada"],
                    "restantes": s["restantes"], "motivo": "" if s["ativa"] else
                    "O copiloto não está contratado nesta loja. Fale com o fornecedor do sistema."}
        return {"nome": nome_copiloto(nome), "ativo": bool(os.environ.get("ANTHROPIC_API_KEY")), "restantes": None,
                "motivo": ""}

    @router.post(prefixo + "/mensagem")
    def mensagem(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        registro = ia._liberar(db, chave_loja) if cobrar_da_loja else _liberar_central(db)
        try:
            return conversar(db, nome=nome_copiloto(_nome_loja(db, chave_loja)), origem=autor,
                             mensagens=corpo.get("mensagens"), abrir_loja=abridor(db, chave_loja),
                             registro=registro)
        except HTTPException:
            db.rollback()
            raise

    @router.post(prefixo + "/confirmar")
    def confirmar_rota(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao),
                       db: Session = Depends(get_db)):
        r = confirmar(db, chave_loja, corpo.get("proposta"), autor)
        if ao_confirmar is not None:
            ao_confirmar(db, chave_loja, r)
        return r


def instalar(app: FastAPI, autenticar) -> APIRouter:
    """Rotas do caixa (token da loja) e do dono (sessão do painel)."""
    from backend.painel import sessao_do_dono
    router = APIRouter()

    def loja_do_caixa(acesso=Depends(autenticar)) -> str:
        if acesso.admin:
            raise HTTPException(status_code=403, detail="Use o token da loja.")
        return acesso.loja

    def loja_do_dono(sessao=Depends(sessao_do_dono)) -> str:
        return sessao.chave_loja

    _rotas_da_loja(router, "/v1/copiloto", loja_do_caixa, "caixa", True)
    _rotas_da_loja(router, "/v1/painel/copiloto", loja_do_dono, "dono", True)
    app.include_router(router)
    # O botão e a janela de conversa, os mesmos para a central, a retaguarda e o painel do dono.
    app.mount("/copiloto", StaticFiles(directory=str(PASTA_WEB)), name="copiloto")
    return router


def instalar_fornecedor(app: FastAPI, sessao, obter, auditar) -> APIRouter:
    """Central: copiloto de uma loja (dentro da retaguarda) e o copiloto geral, que enxerga todas as lojas."""
    router = APIRouter()

    def loja_escolhida(chave: str, _=Depends(sessao), db: Session = Depends(get_db)) -> str:
        return obter(db, chave).chave_loja

    def auditar_confirmacao(db: Session, chave_loja: str, r: dict) -> None:
        for c in r["comandos"]:
            auditar(db, "copiloto", chave_loja, f"{c['tipo']}: {c['resumo']}"[:500])
        db.commit()

    _rotas_da_loja(router, "/v1/fornecedor/lojas/{chave}/copiloto", loja_escolhida, "fornecedor", False,
                   auditar_confirmacao)

    @router.get("/v1/fornecedor/copiloto")
    def ver(_=Depends(sessao)):
        return {"nome": "Copiloto WB Sistemas", "ativo": bool(os.environ.get("ANTHROPIC_API_KEY")), "restantes": None,
                "motivo": "" if os.environ.get("ANTHROPIC_API_KEY") else
                "Falta a chave ANTHROPIC_API_KEY no Render."}

    @router.post("/v1/fornecedor/copiloto/mensagem")
    def mensagem(corpo: dict = Body(...), _=Depends(sessao), db: Session = Depends(get_db)):
        registro = _liberar_central(db)

        def abrir_loja(chave):
            if not chave:
                raise HTTPException(status_code=422, detail="Diga de qual loja (use listar_lojas).")
            loja = obter(db, str(chave).strip().upper())
            return Loja(db, loja.chave_loja, loja.nome)

        try:
            return conversar(db, nome="Copiloto WB Sistemas", origem="fornecedor", mensagens=corpo.get("mensagens"),
                             abrir_loja=abrir_loja, registro=registro, central=True)
        except HTTPException:
            db.rollback()
            raise

    @router.post("/v1/fornecedor/copiloto/confirmar")
    def confirmar_geral(corpo: dict = Body(...), _=Depends(sessao), db: Session = Depends(get_db)):
        proposta = corpo.get("proposta") if isinstance(corpo.get("proposta"), dict) else {}
        chave = obter(db, str(proposta.get("loja") or "")).chave_loja
        r = confirmar(db, chave, proposta, "fornecedor")
        auditar_confirmacao(db, chave, r)
        return r

    app.include_router(router)
    return router
