"""Copiloto: a IA que conversa com o dono, o caixa e o fornecedor e mexe na loja pela retaguarda.

- Ele consulta o que a nuvem já tem da loja (espelho da retaguarda, vendas do painel, caixas) e responde em português.
  As consultas de vendas e do caixa (hora a hora, cupom por cupom, turno, fechamentos) ficam em `copiloto_caixa.py`.
- Ele não grava nada sozinho: as alterações viram propostas assinadas. A tela mostra cada uma com "Confirmar"; só a
  confirmação vira comando da retaguarda, que o caixa aplica como qualquer outra alteração feita de longe.
- Fica de fora de propósito o que mexe com dinheiro e fisco no balcão: vender, cancelar, turno, sangria e NFC-e.
- Custo: cada pergunta conta um uso na cota de IA da loja (central do fornecedor). O uso do fornecedor na central
  conta numa cota própria, "CENTRAL".
- Duas IAs, escolhidas na tela a cada pergunta: Claude (ANTHROPIC_API_KEY, modelo COPILOTO_MODELO) e Gemini
  (GEMINI_API_KEY, modelo GEMINI_MODELO; `copiloto_gemini.py`). As chaves ficam só na nuvem. O laço da conversa é um
  só, no formato da Anthropic; o Gemini entra por um adaptador. Áudio só o Gemini entende: com o Claude escolhido, o
  Gemini transcreve e o Claude responde.
- Os outros cadastros, as configurações e as contas a pagar ficam em `copiloto_cadastros.py`; o histórico das
  conversas, em `copiloto_conversas.py`.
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
from fastapi import Request as PedidoHttp          # `Request` aqui é o da urllib, usado para chamar a IA
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session

from backend import copiloto_cadastros as cadastros
from backend import copiloto_caixa as caixa
from backend import copiloto_conversas as conversas
from backend import copiloto_gemini as gemini
from backend import ia
from backend.copiloto_caixa import norm as _norm, qtd as _qtd, reais
from backend.database import get_db, soltar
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
TIPOS_PERMITIDOS = ("cadastro.salvar", "estoque.movimento", "produtos.importar", "produto.ficha", "produto.dose",
                    "produto.combo", "produto.copiar_ficha", "cadastro.excluir", "config.salvar", "conta.incluir",
                    "conta.quitar")
CAMPOS_PRODUTO = {"nome": str, "preco_cent": int, "custo_medio_cent": int, "preco_gelada_cent": int,
                  "estoque_minimo": float, "cbarra": str, "ativo": int, "controla_estoque": int, "ncm": str,
                  "texto_sugestao": str}          # a descrição do produto ("Acompanha gelo e copo")
NOME_DO_CAMPO = {"nome": "nome", "preco_cent": "preço", "custo_medio_cent": "custo", "preco_gelada_cent": "preço gelada",
                 "estoque_minimo": "estoque mínimo", "cbarra": "código de barras", "ativo": "ativo",
                 "controla_estoque": "controla estoque"}        # como o campo aparece no cartão
MAX_ITENS_FICHA, MAX_PERGUNTAS, MAX_OPCOES = 40, 12, 20
MAX_IMAGENS = 3                        # fotos por mensagem (só a última mensagem do usuário leva foto)
MAX_IMAGEM_BYTES = 1_500_000           # depois de reduzida no caixa/navegador uma foto fica bem abaixo disso
TIPOS_IMAGEM = ("image/jpeg", "image/png", "image/webp")
MAX_ARQUIVOS = 2                       # PDF e áudio por mensagem, além das fotos
MAX_PDF_BYTES = 4_000_000
MAX_AUDIO_BYTES = 4_000_000            # um pedido falado de 2 minutos em WAV de 16 kHz cabe com folga
TIPO_PDF = "application/pdf"
TIPOS_AUDIO = {"audio/wav": "audio/wav", "audio/x-wav": "audio/wav", "audio/wave": "audio/wav", "audio/mp3": "audio/mp3",
               "audio/mpeg": "audio/mp3", "audio/ogg": "audio/ogg", "audio/flac": "audio/flac", "audio/aac": "audio/aac",
               "audio/m4a": "audio/m4a", "audio/x-m4a": "audio/m4a", "audio/mp4": "audio/mp4", "audio/webm": "audio/webm",
               "audio/aiff": "audio/aiff"}
NOMES_DAS_IAS = {"claude": "Claude", "gemini": "Gemini"}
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


# ------------------------------------------------------------------ as duas IAs
def ias_disponiveis() -> list[dict]:
    """As IAs com chave configurada na nuvem, na ordem em que a tela mostra."""
    tem_gemini = gemini.configurado()
    lista = []
    if os.environ.get("ANTHROPIC_API_KEY"):
        lista.append({"id": "claude", "nome": "Claude", "audio": tem_gemini, "pdf": True,
                      "descricao": "Mais preciso em números e alterações."
                                   + (" O áudio passa pelo Gemini." if tem_gemini else " Lê foto e PDF.")})
    if tem_gemini:
        lista.append({"id": "gemini", "nome": "Gemini", "audio": True, "pdf": True,
                      "descricao": "Entende áudio direto, além de foto e PDF."})
    return lista


def ia_padrao() -> str:
    ids = [i["id"] for i in ias_disponiveis()]
    preferida = (os.environ.get("COPILOTO_IA_PADRAO") or "claude").strip().lower()
    return preferida if preferida in ids else (ids[0] if ids else "")


def _escolher_ia(pedida) -> str:
    ids = [i["id"] for i in ias_disponiveis()]
    if not ids:
        raise HTTPException(status_code=503, detail="A IA ainda não foi configurada na nuvem.")
    pedida = str(pedida or "").strip().lower()
    if not pedida:
        return ia_padrao()
    if pedida not in NOMES_DAS_IAS:
        raise HTTPException(status_code=422, detail="IA desconhecida. Escolha Claude ou Gemini.")
    if pedida not in ids:
        raise HTTPException(status_code=503, detail=f"O {NOMES_DAS_IAS[pedida]} ainda não foi configurado na nuvem. "
                                                    "Escolha a outra IA.")
    return pedida


# ------------------------------------------------------------------ o que o copiloto lê da loja
class Loja:
    """O que a nuvem sabe de uma loja, lido sob demanda pelas ferramentas."""

    def __init__(self, db: Session, chave: str, nome: str):
        self.db, self.chave, self.nome = db, chave, nome
        self._produtos = None
        self.limites = None                    # no caixa: o que o operador logado alcança (copiloto_cadastros)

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

    def fichas(self) -> dict:
        """O que cada produto leva junto (itens fixos e perguntas do caixa) e se o caixa da loja já recebe isso."""
        if getattr(self, "_fichas", None) is None:
            from backend.retaguarda import fichas_da_loja
            self._fichas = fichas_da_loja(self.db, self.chave)
        return self._fichas

    def ficha(self, ident) -> dict | None:
        return next((f for f in self.fichas().get("linhas") or [] if f.get("id") == ident), None)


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


def _ficha_publica(f: dict) -> dict:
    return {"produto_id": f.get("id"), "nome": f.get("nome"), "preco": reais(f.get("preco_cent")),
            "sai_do_estoque_em_toda_venda": [{"produto_id": i.get("produto_id"), "nome": i.get("nome"),
                                              "quantidade": i.get("quantidade")} for i in f.get("itens") or []],
            "perguntas": [{"nome": g.get("nome"), "minimo": g.get("minimo"), "maximo": g.get("maximo"),
                           "opcoes": [{"nome": o.get("nome"), "preco_cent": o.get("preco_cent"),
                                       **({"produto_id": o["produto_id"], "quantidade": o.get("quantidade", 1)}
                                          if o.get("produto_id") else {})} for o in g.get("opcoes") or []]}
                          for g in f.get("grupos") or []]}


def ver_composicao(loja: Loja, produto_id=None) -> dict:
    """A composição e as perguntas de um produto, ou a lista de todos os produtos que têm alguma."""
    fichas = loja.fichas()
    aviso = {} if fichas.get("sincronizado") else {
        "aviso": "O caixa desta loja ainda não recebe composição, perguntas e doses pela nuvem: precisa atualizar o "
                 "programa da loja. Combo ele já recebe."}
    if produto_id is not None:
        p = loja.produto(produto_id)
        if p is None:
            return {"erro": "Produto não encontrado (busque antes)."}
        f = loja.ficha(produto_id) or {"id": p["id"], "nome": p.get("nome"), "preco_cent": p.get("preco_cent")}
        return {**_ficha_publica(f), "descricao": p.get("texto_sugestao") or "", **aviso}
    linhas = [f for f in fichas.get("linhas") or [] if not f.get("fardo")]
    return {"produtos": [_ficha_publica(f) for f in linhas[:60]], "total": len(linhas), **aviso}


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


contas_a_pagar = cadastros.contas_a_pagar


def previsao_do_estoque(loja: Loja, entrada: dict) -> dict:
    from backend import estoque_loja
    from backend.rede_produtos import irmas_da_loja
    ver = str(entrada.get("ver") or "faltar")
    if ver in ("comprar", "dinheiro") and not cadastros.pode_ver_custo(loja):      # no caixa: custo e perda são do gerente
        return {"erro": cadastros.SEM_ACESSO.format("custo de mercadoria")}
    return estoque_loja.para_a_ia(loja.db, loja.chave, irmas_da_loja(loja.db, loja.chave), ver, entrada.get("dias"),
                                  entrada.get("orcamento_cent"), entrada.get("movimento"))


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
                    valor = tipo(valor) if tipo is not str else " ".join(str(valor).split())[
                        :120 if campo == "texto_sugestao" else 50]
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
                rotulo = NOME_DO_CAMPO.get(campo, campo.replace("_", " "))
                if campo.endswith("_cent"):
                    partes.append(f"{rotulo}: {reais(antes)} → {reais(valor)}")
                elif campo in ("ativo", "controla_estoque"):
                    partes.append(f"{rotulo}: {'sim' if valor else 'não'}")
                elif campo == "texto_sugestao":
                    partes.append(f"descrição: {antes or '—'} → {valor or '—'}")
                else:
                    partes.append(f"{rotulo}: {antes or '—'} → {valor}")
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


    # ---------------------------------------------- composição, perguntas, doses e combos
    def _precisa_caixa_novo(self) -> dict | None:
        if not self.loja.fichas().get("sincronizado"):
            return {"erro": "O caixa desta loja ainda não recebe composição, perguntas e doses pela nuvem. É preciso "
                            "atualizar o programa da loja e abrir o caixa uma vez."}
        return None

    def _itens_fixos(self, itens, dono_id=None) -> tuple[list[dict], list[str]]:
        """[{produto_id, quantidade}] conferidos + as linhas para o cartão. Lança ValueError com o que está errado."""
        if not isinstance(itens, list) or len(itens) > MAX_ITENS_FICHA:
            raise ValueError(f"A composição aceita até {MAX_ITENS_FICHA} itens.")
        limpos, linhas, vistos = [], [], set()
        for item in itens:
            p = self.loja.produto(item.get("produto_id")) if isinstance(item, dict) else None
            if p is None:
                raise ValueError("Item da composição não existe no cadastro (busque o produto antes).")
            try:
                quantidade = round(float(item.get("quantidade")), 4)
            except (TypeError, ValueError):
                raise ValueError(f"{p['nome']}: quantidade inválida.") from None
            if not 0 < quantidade <= 100_000:
                raise ValueError(f"{p['nome']}: quantidade inválida.")
            if p["id"] == dono_id or p["id"] in vistos:
                raise ValueError(f"{p['nome']}: não pode entrar duas vezes nem ser item de si mesmo.")
            vistos.add(p["id"])
            limpos.append({"produto_id": p["id"], "quantidade": quantidade})
            linhas.append(f"{_qtd(quantidade)} x {p['nome']}")
        return limpos, linhas

    def composicao(self, produto_id, itens=None, perguntas=None) -> dict:
        """`produto.ficha`: troca os itens fixos e/ou as perguntas do produto. O que não vier fica como está."""
        from uuid import uuid4
        bloqueio = self._precisa_caixa_novo()
        if bloqueio:
            return bloqueio
        p = self.loja.produto(produto_id)
        if p is None:
            return {"erro": "Produto não encontrado (busque antes)."}
        if itens is None and perguntas is None:
            return {"erro": "Diga os itens que saem do estoque, as perguntas do caixa, ou os dois."}
        atual = self.loja.ficha(produto_id) or {}
        dados, linhas = {"produto_id": p["id"]}, []
        try:
            if itens is not None:
                dados["itens"], textos = self._itens_fixos(itens, p["id"])
                linhas.append("Sai do estoque em toda venda: " + (", ".join(textos) or "nada (tira os itens)"))
            if perguntas is not None:
                if not isinstance(perguntas, list) or len(perguntas) > MAX_PERGUNTAS:
                    raise ValueError(f"No máximo {MAX_PERGUNTAS} perguntas por produto.")
                # Pergunta e opção que já existem (mesmo nome) guardam o identificador: pedido de mesa em aberto
                # e cardápio continuam apontando para a mesma opção.
                antigos = {_norm(g.get("nome")): g for g in atual.get("grupos") or []}
                grupos = []
                for g in perguntas:
                    nome = " ".join(str((g or {}).get("nome") or "").split())[:60] if isinstance(g, dict) else ""
                    opcoes = g.get("opcoes") if isinstance(g, dict) else None
                    if not nome or not isinstance(opcoes, list) or not 0 < len(opcoes) <= MAX_OPCOES:
                        raise ValueError(f"Cada pergunta precisa de nome e de 1 a {MAX_OPCOES} opções.")
                    minimo = int(g.get("minimo", 1))
                    maximo = int(g.get("maximo", max(minimo, 1)))
                    if not 0 <= minimo <= maximo <= MAX_OPCOES or minimo > len(opcoes) or maximo < 1:
                        raise ValueError(f"{nome}: mínimo e máximo de escolhas inválidos.")
                    antigo = antigos.get(_norm(nome)) or {}
                    ids = {_norm(o.get("nome")): o.get("id") for o in antigo.get("opcoes") or []}
                    limpas, textos = [], []
                    for o in opcoes:
                        rotulo = " ".join(str((o or {}).get("nome") or "").split())[:60] if isinstance(o, dict) else ""
                        if not rotulo:
                            raise ValueError(f"{nome}: cada opção precisa de nome.")
                        preco = int(o.get("preco_cent") or 0)
                        if not 0 <= preco <= 10_000_000:
                            raise ValueError(f"{nome} › {rotulo}: preço inválido.")
                        opcao = {"id": ids.get(_norm(rotulo)) or str(uuid4()), "nome": rotulo, "preco_cent": preco}
                        texto = rotulo + (f" (+{reais(preco)})" if preco else "")
                        if o.get("produto_id") is not None:
                            alvo = self.loja.produto(o.get("produto_id"))
                            if alvo is None or alvo["id"] == p["id"]:
                                raise ValueError(f"{nome} › {rotulo}: o produto do estoque não existe ou é o próprio.")
                            quantidade = round(float(o.get("quantidade") or 1), 4)
                            if not 0 < quantidade <= 9999:
                                raise ValueError(f"{nome} › {rotulo}: quantidade da baixa inválida.")
                            opcao["produto_id"], opcao["quantidade"] = alvo["id"], quantidade
                            texto += f" [baixa {_qtd(quantidade)} x {alvo['nome']}]"
                        limpas.append(opcao)
                        textos.append(texto)
                    if len({_norm(o["nome"]) for o in limpas}) != len(limpas):
                        raise ValueError(f"{nome}: há duas opções com o mesmo nome.")
                    grupos.append({"id": antigo.get("id") or str(uuid4()), "nome": nome, "minimo": minimo,
                                   "maximo": maximo, "opcoes": limpas})
                    regra = "escolha 1" if minimo == maximo == 1 else f"de {minimo} a {maximo}"
                    linhas.append(f"Pergunta {nome} ({regra}): " + "; ".join(textos))
                if len({_norm(g["nome"]) for g in grupos}) != len(grupos):
                    raise ValueError("Há duas perguntas com o mesmo nome.")
                dados["grupos"] = grupos
                if not grupos:
                    linhas.append("Tira todas as perguntas do caixa")
        except (TypeError, ValueError, AttributeError) as e:
            return {"erro": str(e) or "Composição inválida."}
        return self._nova(f"Composição de {p['nome']}", linhas, [{
            "tipo": "produto.ficha", "dados": dados, "resumo": f"Copiloto: composição de {p['nome']}"[:200]}])

    def criar_doses(self, doses) -> dict:
        bloqueio = self._precisa_caixa_novo()
        if bloqueio:
            return bloqueio
        if not isinstance(doses, list) or not 0 < len(doses) <= MAX_ALTERACOES:
            return {"erro": f"Informe de 1 a {MAX_ALTERACOES} doses."}
        existentes = {_norm(p.get("nome")) for p in self.loja.produtos()}
        comandos, linhas = [], []
        for d in doses:
            g = self.loja.produto(d.get("garrafa_id")) if isinstance(d, dict) else None
            if g is None:
                return {"erro": "Garrafa não encontrada (busque antes)."}
            try:
                volume, dose, preco = int(d.get("volume_ml")), int(d.get("dose_ml")), int(d.get("preco_cent"))
            except (TypeError, ValueError):
                return {"erro": f"{g['nome']}: informe os ml da garrafa, os ml da dose e o preço da dose."}
            if not 50 <= volume <= 50_000 or not 5 <= dose <= volume // 2 or not 0 < preco <= 100_000_000:
                return {"erro": f"{g['nome']}: garrafa de 50 a 50.000 ml, dose de 5 ml até metade da garrafa e preço "
                                "maior que zero."}
            nome = (" ".join(str(d.get("nome") or "").split()) or f"DOSE {g['nome']}").upper()[:50]
            if _norm(nome) in existentes:
                return {"erro": f"Já existe um produto chamado {nome}. Use propor_composicao para mudar a dose que "
                                "já existe."}
            existentes.add(_norm(nome))
            dados = {"garrafa_id": g["id"], "volume_ml": volume, "dose_ml": dose, "preco_cent": preco, "nome": nome}
            extra = ""
            if d.get("copiar_perguntas_de") is not None:
                origem = self.loja.produto(d.get("copiar_perguntas_de"))
                if origem is None or not (self.loja.ficha(origem["id"]) or {}).get("grupos"):
                    return {"erro": f"{nome}: o produto de onde copiar as perguntas não existe ou não tem perguntas."}
                dados["copiar_escolhas_de"] = origem["id"]
                extra = f", com as perguntas de {origem['nome']}"
            comandos.append({"tipo": "produto.dose", "dados": dados, "resumo": f"Copiloto: dose {nome}"[:200]})
            linhas.append(f"{nome}: {reais(preco)}, {dose} ml de {g['nome']} ({volume} ml, {volume // dose} doses "
                          f"por garrafa){extra}")
        return self._nova("Criar " + (linhas[0].split(":")[0] if len(linhas) == 1 else f"{len(linhas)} doses"),
                          linhas, comandos)

    def criar_combo(self, nome, preco_cent, itens) -> dict:
        nome = " ".join(str(nome or "").split()).upper()[:50]
        if not nome:
            return {"erro": "Dê um nome ao combo."}
        if _norm(nome) in {_norm(p.get("nome")) for p in self.loja.produtos()}:
            return {"erro": f"Já existe um produto chamado {nome}."}
        try:
            preco = int(preco_cent)
            if not 0 < preco <= 100_000_000:
                raise ValueError("Informe o preço do combo.")
            if not isinstance(itens, list) or not 1 <= len(itens) <= 30:
                raise ValueError("O combo leva de 1 a 30 produtos.")
            limpos, textos = self._itens_fixos(itens)
        except (TypeError, ValueError) as e:
            return {"erro": str(e) or "Combo inválido."}
        avulso = sum(round((self.loja.produto(i["produto_id"]).get("preco_cent") or 0) * i["quantidade"])
                     for i in limpos)
        return self._nova(f"Criar combo {nome}", [f"{nome}: {reais(preco)} (separado sairia {reais(avulso)})",
                                                  "Leva: " + ", ".join(textos)],
                          [{"tipo": "produto.combo", "dados": {"nome": nome, "preco_cent": preco, "itens": limpos},
                            "resumo": f"Copiloto: combo {nome}"[:200]}])

    def copiar_composicao(self, origem_id, destinos, perguntas=True, itens=False) -> dict:
        bloqueio = self._precisa_caixa_novo()
        if bloqueio:
            return bloqueio
        origem = self.loja.produto(origem_id)
        if origem is None:
            return {"erro": "Produto de origem não encontrado (busque antes)."}
        if not isinstance(destinos, list) or not 0 < len(destinos) <= 200:
            return {"erro": "Informe de 1 a 200 produtos para receber a cópia."}
        alvos = [self.loja.produto(d) for d in dict.fromkeys(destinos)]
        if any(a is None for a in alvos) or any(a["id"] == origem["id"] for a in alvos):
            return {"erro": "Um dos produtos de destino não existe ou é o próprio produto de origem."}
        if not perguntas and not itens:
            return {"erro": "Diga o que copiar: as perguntas, os itens fixos ou os dois."}
        ficha = self.loja.ficha(origem["id"]) or {}
        if (perguntas and not ficha.get("grupos")) and (not itens or not ficha.get("itens")):
            return {"erro": f"{origem['nome']} não tem o que copiar."}
        oque = " e ".join(x for x in ("as perguntas" if perguntas else "", "os itens fixos" if itens else "") if x)
        linhas = [f"Copia {oque} de {origem['nome']} para {len(alvos)} produto(s); o que eles tinham é trocado"]
        linhas += [a["nome"] for a in alvos[:40]]
        return self._nova(f"Copiar composição de {origem['nome']}", linhas, [{
            "tipo": "produto.copiar_ficha",
            "dados": {"origem_id": origem["id"], "destinos": [a["id"] for a in alvos], "escolhas": bool(perguntas),
                      "composicao": bool(itens)},
            "resumo": f"Copiloto: copiar composição de {origem['nome']} para {len(alvos)} produto(s)"[:200]}])


# ------------------------------------------------------------------ ferramentas que o modelo enxerga
def _ferramentas(central: bool, completo: bool = True) -> list[dict]:
    """`completo=False`: caixa antigo, que não confere a permissão do operador para cadastros e configurações."""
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
                           "devoluções, formas de pagamento, operadores, categorias, setores (cozinha: lanches e "
                           "porções; e o setor principal: a adega), os 15 mais vendidos e, com mais de "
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
        f("estoque_inteligente", "Previsão do estoque, pela venda de cada dia da semana. ver='faltar': o que acaba nos próximos "
                                 "dias e quando; 'comprar': quanto comprar de cada produto para durar 'dias' (com folga), e com "
                                 "orcamento_cent quantos dias o dinheiro cobre; 'contar': o que contar hoje na prateleira e por quê; "
                                 "'dinheiro': venda perdida por falta, o que sumiu entre contagens, perdas e mercadoria parada. Use "
                                 "para 'o que vai faltar', 'o que eu compro', 'tenho R$ 2.000, compro o quê'.",
          {"ver": {"type": "string", "enum": ["faltar", "comprar", "contar", "dinheiro"]},
           "dias": {"type": "integer", "description": "1 a 60 (padrão 7)."},
           "orcamento_cent": {"type": "integer", "description": "Quanto há para gastar, em centavos."},
           "movimento": {"type": "number", "description": "1 = normal; 1.5 = 50% mais forte (feriado, evento, sol); 0.7 = mais fraco."}},
          ["ver"]),
        f("comandas_abertas", "Comandas e mesas abertas agora (bares e restaurantes): total, pago, quanto falta "
                              "pagar, há quanto tempo está aberta e os itens."),
        f("contas_a_pagar", "Contas a pagar em aberto (com o id de cada uma) e quem deve na caderneta. Traz também as "
                            "listas de plano de contas, forma de pagamento e fornecedor para lançar conta nova."),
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
              "texto_sugestao": {"type": "string", "description": "Descrição do produto, até 120 letras: o caixa vê "
                                                                  "na venda e o cliente no cardápio. Ex.: 'Acompanha "
                                                                  "gelo e copo'."},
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
        f("ver_composicao", "O que um produto leva junto: os itens que saem do estoque em toda venda (dose = fração da "
                            "garrafa; combo = cada item) e as perguntas que o caixa faz na venda, com as opções e a "
                            "baixa de cada uma. Sem produto_id, lista todos os produtos que têm composição ou "
                            "pergunta. Use antes de mudar a composição de um produto.",
          {"produto_id": numero_produto}),
        f("propor_composicao", "Prepara a composição de UM produto que já existe. 'itens': o que sai do estoque em "
                               "toda venda (lista completa; [] tira tudo). 'perguntas': o que o caixa pergunta na "
                               "venda (lista completa; [] tira tudo); cada opção pode cobrar a mais (preco_cent) e dar "
                               "baixa num produto do estoque (produto_id + quantidade; sem produto_id é opção só "
                               "comercial, como 'Sem energético'). O que você não mandar fica como está. Pergunta "
                               "obrigatória de uma escolha: minimo 1, maximo 1; opcional: minimo 0. Não grava: o "
                               "usuário confirma na tela.",
          {"produto_id": numero_produto,
           "itens": {"type": "array", "items": {"type": "object", "properties": {
               "produto_id": numero_produto, "quantidade": {"type": "number", "description": "Dose: ml da dose "
                                                            "dividido pelos ml da garrafa (50 ml de 1 L = 0.05)."}},
               "required": ["produto_id", "quantidade"]}},
           "perguntas": {"type": "array", "items": {"type": "object", "properties": {
               "nome": {"type": "string", "description": "Ex.: Energético."},
               "minimo": {"type": "integer"}, "maximo": {"type": "integer"},
               "opcoes": {"type": "array", "items": {"type": "object", "properties": {
                   "nome": {"type": "string"}, "preco_cent": {"type": "integer"},
                   "produto_id": {"type": "integer", "description": "Produto do estoque que a opção baixa."},
                   "quantidade": {"type": "number"}}, "required": ["nome"]}}},
               "required": ["nome", "opcoes"]}}}, ["produto_id"]),
        f("propor_criar_doses", "Prepara a criação de doses: cada uma vira um produto novo que baixa a fração da "
                                "garrafa no estoque. Informe os ml da garrafa (leia do nome quando ele diz, senão "
                                "pergunte), os ml da dose (padrão 50) e o preço da dose. copiar_perguntas_de: id de "
                                "um produto que já tem as perguntas certas (ex.: outra dose com Energético). Não "
                                "grava: o usuário confirma na tela.",
          {"doses": {"type": "array", "items": {"type": "object", "properties": {
              "garrafa_id": numero_produto, "volume_ml": {"type": "integer"}, "dose_ml": {"type": "integer"},
              "preco_cent": {"type": "integer"}, "nome": {"type": "string"},
              "copiar_perguntas_de": {"type": "integer"}},
              "required": ["garrafa_id", "volume_ml", "dose_ml", "preco_cent"]}}}, ["doses"]),
        f("propor_criar_combo", "Prepara um combo novo (produto de preço fechado que baixa cada item do estoque): "
                                "nome, preço e os itens com a quantidade. Para mudar um combo que já existe use "
                                "propor_composicao (itens) e propor_alterar_produtos (preço). Não grava: o usuário "
                                "confirma na tela.",
          {"nome": {"type": "string"}, "preco_cent": {"type": "integer"},
           "itens": {"type": "array", "items": {"type": "object", "properties": {
               "produto_id": numero_produto, "quantidade": {"type": "number"}},
               "required": ["produto_id", "quantidade"]}}}, ["nome", "preco_cent", "itens"]),
        f("propor_copiar_composicao", "Prepara a cópia das perguntas (e, se pedido, dos itens fixos) de um produto "
                                      "para outros, trocando o que eles tinham. É como se deixa todas as doses com "
                                      "as mesmas opções de energético. Não grava: o usuário confirma na tela.",
          {"origem_id": numero_produto, "destinos": {"type": "array", "items": {"type": "integer"}},
           "perguntas": {"type": "boolean"}, "itens": {"type": "boolean"}}, ["origem_id", "destinos"]),
    ]
    if completo:
        lista += cadastros.ferramentas(f)
    if central:
        lista.insert(0, {"name": "listar_lojas", "description": "Todas as lojas do fornecedor: chave, nome, programa, "
                                                                "licença, versão e último contato dos caixas.",
                         "input_schema": {"type": "object", "properties": {}}})
    return lista


TEXTO_SIMPLES = ("Escreva em texto simples: a tela não mostra negrito, título nem tabela. Não use asterisco, cerquilha nem "
                 "barra vertical; ponha um item por linha e uma linha em branco entre os blocos.\n")
TEXTO_FORMATADO = ("Formate com Markdown simples, que a tela mostra: negrito (dois asteriscos) para totais e nomes "
                   "importantes, lista com hífen e, quando comparar números em colunas (vendas por hora, produtos "
                   "vendidos, formas de pagamento, lista de preços), tabela com barras verticais. Não use título com "
                   "cerquilha nem HTML. Resposta curta continua simples, sem enfeite.\n")
OUTROS_CADASTROS = (
    "Outros cadastros (grupos, subgrupos, clientes, fornecedores, formas de pagamento, bairros de entrega, unidades, "
    "observações, plano de contas): listar_cadastros mostra quais a loja tem, ver_cadastro consulta e diz os campos, "
    "propor_salvar_cadastro cria ou altera e propor_excluir_cadastro apaga (prefira desativar). Para um campo de "
    "produto que não está em propor_alterar_produtos (grupo, comissão, atacado, cardápio), use ver_cadastro e "
    "propor_salvar_cadastro com a entidade produtos. Configurações da loja (módulos, caixa, mesas e serviço, "
    "estoque, impressão, aparência): ver_configuracoes e propor_configuracoes; antes de propor, diga em uma frase o "
    "que muda no dia a dia do caixa. Contas a pagar: contas_a_pagar mostra as abertas com o id e as listas de plano, "
    "forma e fornecedor; propor_contas_a_pagar lança e propor_quitar_contas dá baixa. CPF e RG de pessoa "
    "você não vê (só se está preenchido): para conferir, é no cadastro; para gravar, use o número que o usuário "
    "informar. Operadores, senhas, permissões, nuvem, e-mail e integrações você não mexe: diga que é no próprio "
    "caixa.\n")


def _sistema(nome: str, central: bool, origem: str, dia_da_loja: str = "", formato: str = "",
             completo: bool = True) -> str:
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
        "turno e operador de agora: situacao_caixas. Fechamento, sobra, falta e sangria: fechamentos_e_sangrias. O que vai "
        "faltar, o que comprar e quanto, o que contar: estoque_inteligente (não calcule compra de cabeça). "
        "Comandas e mesas abertas: comandas_abertas. Diga sempre o período consultado e, quando a ferramenta "
        "informar, até que horas a nuvem está em dia. Se a ferramenta avisar que encurtou uma lista, diga o que ficou "
        "de fora e como pedir. Pergunta simples continua com resposta curta.\n"
        + (TEXTO_FORMATADO if formato == "markdown" else TEXTO_SIMPLES) +
        "Para mudar algo (preço, custo, nome, descrição, estoque, cadastro novo, composição, pergunta do caixa, dose, "
        "combo) use as ferramentas propor_*: elas NÃO gravam, "
        "só preparam. Depois de propor, diga em uma frase o que vai mudar e peça para o usuário tocar em Confirmar no "
        "cartão que aparece na tela. Antes de propor, busque o produto para ter o id certo; se houver mais de um "
        "parecido, pergunte qual. Reajuste em massa (ex.: 'aumente 10% as cervejas'): busque, calcule cada preço "
        "arredondando para os 10 centavos e proponha tudo numa proposta só.\n"
        "Composição, doses e combos: você monta tudo o que o produto leva junto. Dose de garrafa: propor_criar_doses "
        "(a dose baixa a fração da garrafa). Combo novo: propor_criar_combo. O que um produto existente leva ou "
        "pergunta: veja com ver_composicao e mude com propor_composicao. Quando o cliente escolhe algo que sai do "
        "estoque (qual energético vai na dose), crie uma pergunta com uma opção para cada produto, cada uma dando "
        "baixa no seu produto, mais a opção 'Sem ...' sem baixa quando fizer sentido. Para deixar vários produtos "
        "iguais (todas as doses com o mesmo energético), monte um e use propor_copiar_composicao. O que só acompanha "
        "e não tem estoque (gelo, copo) vai na descrição do produto (texto_sugestao em propor_alterar_produtos). "
        "Pedido grande ('cadastre a dose de todos os whiskies com energético'): busque os produtos, faça as contas e "
        "proponha em poucas propostas, na ordem em que o caixa deve aplicar; o que depende de um produto que ainda "
        "não existe (a pergunta de uma dose que você acabou de propor) fica para depois de o usuário confirmar e o "
        "caixa aplicar. Se faltar um número que você não pode adivinhar (preço, ml da garrafa sem estar no nome), "
        "pergunte tudo de uma vez.\n"
        "NCM (classificação fiscal da nota): para preencher, busque os produtos (filtro sem_ncm), use consultar_ncm "
        "para cada tipo de produto e proponha com propor_alterar_produtos (campo ncm). Só proponha código que veio de "
        "consultar_ncm. Se ficar em dúvida entre dois códigos, diga a dúvida e pergunte em vez de chutar. Sempre "
        "avise em uma frase que o contador da loja deve conferir, porque NCM errado muda o imposto.\n"
        + (OUTROS_CADASTROS if completo else "")
        + ("No caixa você alcança só o que o operador logado alcança. Se uma ferramenta disser que ele não tem acesso, "
           "diga isso em uma frase e não tente outro caminho.\n" if completo and origem == "caixa" else "") +
        "Fotos: o usuário pode mandar foto de produto, prateleira, nota de compra ou lista escrita. Leia o que der "
        "(nome, marca, volume, código de barras, preço) e use para achar o produto, sugerir o NCM ou preparar um "
        "cadastro. Se a foto estiver ilegível, peça outra. Não descreva pessoas que apareçam na foto. PDF (nota de "
        "compra, lista de preços do fornecedor, cardápio) você lê do mesmo jeito. Áudio: o pedido pode vir falado; "
        "atenda como se estivesse escrito e, se não der para entender, peça para repetir.\n"
        "Vendas, turno, fechamento e sangria você consulta e explica, mas não executa: você não vende, não cancela "
        "venda, não abre nem fecha turno, não faz sangria, não emite nota fiscal e não mexe em senhas e permissões; "
        "diga que isso é feito no próprio caixa. Os dados da nuvem podem estar alguns "
        "minutos atrasados em relação ao caixa; as alterações confirmadas chegam ao caixa em segundos se ele estiver "
        "ligado e com internet.")


def _executar(db: Session, nome: str, entrada: dict, lojas: dict, propostas: dict, abrir_loja, central: bool,
              origem: str = "", completo: bool = True) -> dict:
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
        if nome == "estoque_inteligente":
            return previsao_do_estoque(loja, entrada)
        if nome == "comandas_abertas":
            return caixa.comandas_abertas(loja)
        if nome == "contas_a_pagar":
            return contas_a_pagar(loja)
        if nome in cadastros.NOMES:
            return cadastros.executar(nome, entrada, loja, grupo) if completo else {"erro": "Ferramenta desconhecida."}
        if nome == "alteracoes_recentes":
            return alteracoes_recentes(loja)
        if nome == "propor_alterar_produtos":
            return grupo.alterar_produtos(entrada.get("alteracoes"))
        if nome == "propor_ajuste_estoque":
            return grupo.ajustar_estoque(entrada.get("ajustes"))
        if nome == "propor_cadastrar_produtos":
            return grupo.cadastrar_produtos(entrada.get("produtos"))
        if nome == "ver_composicao":
            return ver_composicao(loja, entrada.get("produto_id"))
        if nome == "propor_composicao":
            return grupo.composicao(entrada.get("produto_id"), entrada.get("itens"), entrada.get("perguntas"))
        if nome == "propor_criar_doses":
            return grupo.criar_doses(entrada.get("doses"))
        if nome == "propor_criar_combo":
            return grupo.criar_combo(entrada.get("nome"), entrada.get("preco_cent"), entrada.get("itens"))
        if nome == "propor_copiar_composicao":
            return grupo.copiar_composicao(entrada.get("origem_id"), entrada.get("destinos"),
                                           entrada.get("perguntas") is not False, entrada.get("itens") is True)
    except (TypeError, ValueError, KeyError) as e:
        return {"erro": f"Não consegui fazer isso: {e}"}
    return {"erro": "Ferramenta desconhecida."}


def listar_lojas(db: Session) -> list[dict]:
    from backend.main import Loja as LojaNuvem
    from backend.leitura_economica import retratos
    caixas: dict[str, list] = {}
    for c in retratos(db):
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


def _arquivos(mensagem: dict) -> list[dict]:
    """PDF e áudio da mensagem ([{tipo, dados em base64}]) -> blocos `document` e `audio`. Recusa o resto."""
    import base64
    import binascii
    arquivos = mensagem.get("arquivos")
    if not arquivos:
        return []
    if not isinstance(arquivos, list) or len(arquivos) > MAX_ARQUIVOS:
        raise HTTPException(status_code=422, detail=f"Mande no máximo {MAX_ARQUIVOS} arquivos (PDF ou áudio) por "
                                                    "mensagem.")
    blocos = []
    for arquivo in arquivos:
        tipo = str((arquivo or {}).get("tipo") or "").split(";")[0].strip().lower() if isinstance(arquivo, dict) else ""
        dados = "".join(str((arquivo or {}).get("dados") or "").split()) if isinstance(arquivo, dict) else ""
        if (tipo != TIPO_PDF and tipo not in TIPOS_AUDIO) or not dados:
            raise HTTPException(status_code=422, detail="Arquivo em formato não aceito (use PDF ou áudio).")
        try:
            bruto = base64.b64decode(dados, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=422, detail="Arquivo corrompido. Envie de novo.") from None
        if tipo == TIPO_PDF:
            if not bruto.startswith(b"%PDF") or len(bruto) > MAX_PDF_BYTES:
                raise HTTPException(status_code=422, detail="O PDF precisa ser um PDF de verdade, com até "
                                                            f"{MAX_PDF_BYTES // 1_000_000} MB.")
            blocos.append({"type": "document", "source": {"type": "base64", "media_type": TIPO_PDF, "data": dados}})
        else:
            if not bruto or len(bruto) > MAX_AUDIO_BYTES:
                raise HTTPException(status_code=422, detail="Áudio grande demais. Grave um pedido de até 2 minutos.")
            blocos.append({"type": "audio", "source": {"type": "base64", "media_type": TIPOS_AUDIO[tipo], "data": dados}})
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
        fotos = (_imagens(m) + _arquivos(m)) if ultima and m["papel"] == "usuario" else []
        if not fotos and m.get("imagens") and m["papel"] == "usuario":
            texto = (texto + "\n" if texto else "") + "[o usuário mandou foto(s) nesta mensagem]"
        if not fotos and m.get("arquivos") and m["papel"] == "usuario":
            texto = (texto + "\n" if texto else "") + "[o usuário mandou PDF ou áudio nesta mensagem]"
        if fotos and not texto:
            texto = ("Ouça o áudio e atenda ao pedido." if any(b["type"] == "audio" for b in fotos)
                     else "Veja a(s) foto(s)." if all(b["type"] == "image" for b in fotos) else "Veja o arquivo.")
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


def _ouvir(db: Session, registro, historico: list, abrir) -> str:
    """Claude não entende áudio: o Gemini transcreve o pedido falado e o texto entra no lugar. Devolve a transcrição."""
    ultimo = historico[-1]
    blocos = ultimo["content"] if isinstance(ultimo["content"], list) else []
    audios = [b for b in blocos if b.get("type") == "audio"]
    if not audios:
        return ""
    if not gemini.configurado():
        raise HTTPException(status_code=422, detail="Para mandar áudio, o Gemini precisa estar configurado na nuvem. "
                                                    "Escreva o pedido.")
    soltar(db)
    falado, uso = gemini.transcrever(audios, abrir)
    ia._anotar(db, registro, "copiloto_audio", uso, bool(falado), contar=False)
    if not falado or "inaudível" in falado.lower():
        raise HTTPException(status_code=422, detail="Não consegui entender o áudio. Grave de novo, mais perto do "
                                                    "microfone, ou escreva o pedido.")
    resto = [b for b in blocos if b.get("type") != "audio"]
    padrao = "Ouça o áudio e atenda ao pedido."
    resto = [b for b in resto if not (b.get("type") == "text" and b.get("text") == padrao)]
    ultimo["content"] = [*resto, {"type": "text", "text": "[Pedido falado pelo usuário, transcrito do áudio]: " + falado}]
    return falado


def _tem_audio(historico: list) -> bool:
    return any(isinstance(b, dict) and b.get("type") == "audio"
               for m in historico if isinstance(m.get("content"), list) for b in m["content"])


def conversar(db: Session, *, nome: str, origem: str, mensagens, abrir_loja, registro, central: bool = False,
              abrir=urlopen, ia_pedida: str = "", formato: str = "", completo: bool = True) -> dict:
    """Uma pergunta do usuário: o modelo consulta e propõe com as ferramentas até responder em texto.

    Reserva: se o Gemini recusar (a cota gratuita acabou, a chave caiu, o Google está fora do ar) e o Claude estiver
    configurado, o Claude assume a mesma pergunta de onde ela parou e a resposta avisa. O contrário não acontece: o
    que o usuário mandou para o Claude não vai sozinho para o Google."""
    provedor = _escolher_ia(ia_pedida)
    historico = _historico(mensagens)
    falado = _ouvir(db, registro, historico, abrir) if provedor == "claude" else ""
    modelo_claude = os.environ.get("COPILOTO_MODELO") or MODELO_PADRAO
    if provedor == "gemini":
        modelo, chamar = gemini.modelo(), gemini.chamar
    else:
        modelo, chamar = modelo_claude, _chamar
    ferramentas = _ferramentas(central, completo)
    dia_da_loja = ""
    if not central:
        try:
            dia_da_loja = caixa.contexto_do_dia(abrir_loja(None))
        except HTTPException:
            dia_da_loja = ""
    sistema = _sistema(nome, central, origem, dia_da_loja, formato, completo)
    lojas: dict = {}
    propostas: dict = {}
    entrada = saida = 0
    texto = aviso = ""
    for _ in range(MAX_RODADAS):
        pedido = {"model": modelo, "max_tokens": MAX_RESPOSTA, "system": sistema, "tools": ferramentas,
                  "messages": historico}
        try:
            soltar(db)                             # a IA leva segundos: a conexão volta para quem está vendendo
            dados = chamar(pedido, abrir)
        except gemini.ErroDoGemini as erro:
            if not os.environ.get("ANTHROPIC_API_KEY") or _tem_audio(historico):
                raise                              # sem reserva; e áudio só o Gemini entende
            if entrada or saida:                   # o que o Gemini já gastou nesta pergunta fica na conta dele
                ia._anotar(db, registro, "copiloto", (modelo, entrada, saida), False, contar=False)
                entrada = saida = 0
            motivo = "ficou sem cota agora" if erro.codigo == 429 else "não respondeu agora"
            aviso = f"O Gemini {motivo}, então quem respondeu foi o Claude."
            if origem == "fornecedor" and erro.codigo != 429:      # só o fornecedor conserta chave e modelo
                aviso += f" Motivo: {erro.detail}"
            provedor, modelo, chamar = "claude", modelo_claude, _chamar
            historico = gemini.sem_marcas(historico)
            dados = chamar({**pedido, "model": modelo, "messages": historico}, abrir)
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
            r = _executar(db, str(b.get("name")), b.get("input"), lojas, propostas, abrir_loja, central, origem,
                          completo)
            resultados.append({"type": "tool_result", "tool_use_id": b.get("id"),
                               "content": json.dumps(r, ensure_ascii=False, default=str)[:30000]})
        historico.append({"role": "user", "content": resultados})
    else:
        texto = texto or "Precisei de muitas consultas para isso. Pode dividir o pedido em partes menores?"
    ia._anotar(db, registro, "copiloto", (modelo, entrada, saida), bool(texto))
    cartoes = [{k: p[k] for k in ("id", "loja", "titulo", "linhas", "comandos", "assinatura")}
               for grupo in propostas.values() for p in grupo.itens]
    return {"texto": texto or "Pronto.", "propostas": cartoes, "ia": provedor, **({"ouvido": falado} if falado else {}),
            **({"aviso": aviso} if aviso else {})}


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
    if not ias_disponiveis():
        raise HTTPException(status_code=503, detail="A IA ainda não foi configurada na nuvem (ANTHROPIC_API_KEY ou "
                                                    "GEMINI_API_KEY).")
    return r


def _info_das_ias() -> dict:
    """O que a tela precisa para montar o seletor de IA e os botões de anexo."""
    return {"ias": ias_disponiveis(), "ia_padrao": ia_padrao(),
            "anexos": {"fotos": MAX_IMAGENS, "pdf_mb": MAX_PDF_BYTES // 1_000_000,
                       "audio_mb": MAX_AUDIO_BYTES // 1_000_000}}


def _pergunta_guardada(corpo: dict, resposta: dict) -> dict:
    """A última mensagem do usuário como fica no histórico: o texto e a marca dos anexos (o arquivo não é guardado)."""
    mensagens = corpo.get("mensagens") if isinstance(corpo.get("mensagens"), list) else []
    ultima = mensagens[-1] if mensagens and isinstance(mensagens[-1], dict) else {}
    arquivos = [a for a in ultima.get("arquivos") or [] if isinstance(a, dict)]
    anexos = {"fotos": len(ultima.get("imagens") or []),
              "pdf": sum(1 for a in arquivos if str(a.get("tipo") or "").startswith(TIPO_PDF)),
              "audio": sum(1 for a in arquivos if str(a.get("tipo") or "").startswith("audio/"))}
    texto = str(ultima.get("texto") or "").strip()
    if resposta.get("ouvido"):
        texto = (texto + "\n" if texto else "") + "🎤 " + resposta["ouvido"]
    return {"texto": texto, "anexos": {k: v for k, v in anexos.items() if v}}


def _responder(db: Session, corpo: dict, escopo: str, origem: str, gaveta: str = "", **argumentos) -> dict:
    """Conversa e, quando a tela manda o campo `conversa` (as telas novas mandam), guarda a pergunta e a resposta na
    `gaveta` de quem conversa (por padrão, a própria origem)."""
    r = conversar(db, origem=origem, mensagens=corpo.get("mensagens"), ia_pedida=str(corpo.get("ia") or ""),
                  formato="markdown" if corpo.get("formato") == "markdown" else "", **argumentos)
    if "conversa" in corpo:
        r["conversa"] = conversas.gravar(db, escopo, gaveta or origem, corpo.get("conversa"),
                                         _pergunta_guardada(corpo, r), r)
        db.commit()
    return r


def gaveta_de(autor: str):
    """Dependência que diz onde as conversas de um pedido ficam guardadas. No caixa cada operador tem a sua gaveta
    (o caixa manda o número dele no cabeçalho X-PDV-Operador): o que o gerente perguntou não aparece para quem entra
    depois com um acesso menor. Dono e fornecedor têm uma gaveta só."""
    def gaveta(request: PedidoHttp) -> str:
        operador = (request.headers.get("x-pdv-operador") or "").strip() if autor == "caixa" else ""
        return f"{autor}:{operador}" if operador.isdigit() and len(operador) <= 9 else autor
    return gaveta


def _rotas_do_historico(router: APIRouter, prefixo: str, escopo_da_sessao, gaveta_da_sessao, ao_apagar=None) -> None:
    """Conversas guardadas: listar, abrir, apagar e marcar a proposta descartada. Só GET e POST (as três páginas e o
    caixa já sabem fazer esses dois). `ao_apagar(db, escopo, título)`: a central registra na auditoria."""
    @router.get(prefixo + "/conversas")
    def listar_conversas(escopo: str = Depends(escopo_da_sessao), gaveta: str = Depends(gaveta_da_sessao),
                         db: Session = Depends(get_db)):
        return {"conversas": conversas.listar(db, escopo, gaveta)}

    @router.get(prefixo + "/conversas/{conversa_id}")
    def abrir_conversa(conversa_id: int, escopo: str = Depends(escopo_da_sessao),
                       gaveta: str = Depends(gaveta_da_sessao), db: Session = Depends(get_db)):
        conversa = conversas.abrir(db, escopo, gaveta, conversa_id)
        if conversa is None:
            raise HTTPException(status_code=404, detail="Conversa não encontrada.")
        return conversa

    @router.post(prefixo + "/conversas/apagar")
    def apagar_conversa(corpo: dict = Body(...), escopo: str = Depends(escopo_da_sessao),
                        gaveta: str = Depends(gaveta_da_sessao), db: Session = Depends(get_db)):
        conversa = conversas.abrir(db, escopo, gaveta, corpo.get("id"))
        if conversa is None or not conversas.apagar(db, escopo, gaveta, corpo.get("id")):
            raise HTTPException(status_code=404, detail="Conversa não encontrada.")
        if ao_apagar is not None:
            ao_apagar(db, escopo, conversa["titulo"])
        return {"ok": True}

    @router.post(prefixo + "/descartar")
    def descartar(corpo: dict = Body(...), escopo: str = Depends(escopo_da_sessao),
                  gaveta: str = Depends(gaveta_da_sessao), db: Session = Depends(get_db)):
        return {"ok": conversas.marcar_proposta(db, escopo, gaveta, corpo.get("conversa"),
                                                str(corpo.get("assinatura") or ""), "Descartado.")}


def _rotas_da_loja(router: APIRouter, prefixo: str, loja_da_sessao, autor: str, cobrar_da_loja: bool,
                   ao_confirmar=None, ao_apagar=None) -> None:
    def abridor(db: Session, chave_loja: str, limites=None):
        nome = _nome_loja(db, chave_loja)

        def abrir(_=None):
            loja = Loja(db, chave_loja, nome)
            loja.limites = limites                 # None: tudo (dono e fornecedor); no caixa, o que o operador alcança
            return loja
        return abrir

    @router.get(prefixo)
    def ver(chave_loja: str = Depends(loja_da_sessao), db: Session = Depends(get_db)):
        nome = _nome_loja(db, chave_loja)
        configurada = bool(ias_disponiveis())
        if cobrar_da_loja:
            s = ia.situacao(db, chave_loja)
            db.commit()
            motivo = ("" if s["ativa"] and configurada else
                      "O copiloto não está contratado nesta loja. Fale com o fornecedor do sistema." if not s["ativa"]
                      else "A IA ainda não foi configurada na nuvem.")
            return {"nome": nome_copiloto(nome), "ativo": s["ativa"] and configurada, "restantes": s["restantes"],
                    "motivo": motivo, **_info_das_ias()}
        return {"nome": nome_copiloto(nome), "ativo": configurada, "restantes": None, "motivo": "",
                **_info_das_ias()}

    gaveta_da_sessao = gaveta_de(autor)

    @router.post(prefixo + "/mensagem")
    def mensagem(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao),
                 gaveta: str = Depends(gaveta_da_sessao), db: Session = Depends(get_db)):
        registro = ia._liberar(db, chave_loja, exigir_chave=False) if cobrar_da_loja else _liberar_central(db)
        # O caixa novo manda em `recursos` o que o operador logado alcança (e confere de novo antes de confirmar):
        # a IA fica com esse limite. O caixa antigo não manda nada e continua só com o que já tinha.
        recursos = corpo.get("recursos") if isinstance(corpo.get("recursos"), list) else []
        completo = autor != "caixa" or "cadastros" in recursos
        limites = cadastros.limites_do_caixa(recursos) if autor == "caixa" and completo else None
        try:
            return _responder(db, corpo, chave_loja, autor, gaveta, nome=nome_copiloto(_nome_loja(db, chave_loja)),
                              abrir_loja=abridor(db, chave_loja, limites), registro=registro, completo=completo)
        except HTTPException:
            db.rollback()
            raise

    @router.post(prefixo + "/confirmar")
    def confirmar_rota(corpo: dict = Body(...), chave_loja: str = Depends(loja_da_sessao),
                       gaveta: str = Depends(gaveta_da_sessao), db: Session = Depends(get_db)):
        r = confirmar(db, chave_loja, corpo.get("proposta"), autor)
        if ao_confirmar is not None:
            ao_confirmar(db, chave_loja, r)
        if corpo.get("conversa"):
            conversas.marcar_proposta(db, chave_loja, gaveta, corpo.get("conversa"),
                                      str(corpo["proposta"].get("assinatura") or ""),
                                      "Confirmado: o caixa aplica em instantes.")
        return r

    _rotas_do_historico(router, prefixo, loja_da_sessao, gaveta_da_sessao, ao_apagar)


def instalar(app: FastAPI, autenticar) -> APIRouter:
    """Rotas do caixa (token da loja) e do dono (sessão do painel)."""
    from backend.database import Base, engine
    from backend.painel import sessao_do_dono
    Base.metadata.create_all(bind=engine)             # a tabela das conversas guardadas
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

    def auditar_conversa_apagada(db: Session, escopo: str, titulo: str) -> None:
        auditar(db, "copiloto", escopo, f"conversa apagada: {titulo}"[:500])
        db.commit()

    _rotas_da_loja(router, "/v1/fornecedor/lojas/{chave}/copiloto", loja_escolhida, "fornecedor", False,
                   auditar_confirmacao, auditar_conversa_apagada)

    def central(_=Depends(sessao)) -> str:
        return CHAVE_CENTRAL

    @router.get("/v1/fornecedor/copiloto")
    def ver(_=Depends(sessao)):
        ids = [i["id"] for i in ias_disponiveis()]
        # Só o fornecedor lê este recado: é ele quem cola as chaves na nuvem.
        falta = {"claude": "ANTHROPIC_API_KEY", "gemini": "GEMINI_API_KEY"}
        recado = " ".join(f"{NOMES_DAS_IAS[i]} desligado: falta {falta[i]} no Render." for i in falta if i not in ids)
        return {"nome": "Copiloto WB Sistemas", "ativo": bool(ids), "restantes": None,
                "motivo": "" if ids else "Falta a chave ANTHROPIC_API_KEY ou GEMINI_API_KEY no Render.",
                "recado": recado if ids else "", **_info_das_ias()}

    @router.post("/v1/fornecedor/copiloto/mensagem")
    def mensagem(corpo: dict = Body(...), _=Depends(sessao), db: Session = Depends(get_db)):
        registro = _liberar_central(db)

        def abrir_loja(chave):
            if not chave:
                raise HTTPException(status_code=422, detail="Diga de qual loja (use listar_lojas).")
            loja = obter(db, str(chave).strip().upper())
            return Loja(db, loja.chave_loja, loja.nome)

        try:
            return _responder(db, corpo, CHAVE_CENTRAL, "fornecedor", nome="Copiloto WB Sistemas",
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
        if corpo.get("conversa"):
            conversas.marcar_proposta(db, CHAVE_CENTRAL, "fornecedor", corpo.get("conversa"),
                                      str(proposta.get("assinatura") or ""), "Confirmado: o caixa aplica em instantes.")
        return r

    _rotas_do_historico(router, "/v1/fornecedor/copiloto", central, gaveta_de("fornecedor"), auditar_conversa_apagada)

    app.include_router(router)
    return router
