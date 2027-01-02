"""Retaguarda na nuvem: o dono (painel) e o fornecedor (central) alteram a loja de longe e o caixa aplica.

Este arquivo é o lado do caixa. Ele faz duas coisas:

- monta o **espelho**: o retrato dos cadastros, das configurações e do financeiro que sobe para a nuvem, para a
  página da retaguarda mostrar o que existe na loja (senha, token e segredo nunca sobem);
- aplica os **comandos** que descem da nuvem, sempre pelas mesmas regras das telas do PDV (`CadastroController`,
  `EstoqueController`, `ConfigController`, `ContasController`). O que a regra recusaria na tela é recusado aqui,
  com a mesma mensagem, e a nuvem mostra o motivo.

Contrato dos valores (igual ao do resto do sistema): dinheiro em centavos inteiros, quantidade em número, sim/não em
0 ou 1, data em `YYYY-MM-DD`. Cada comando é aplicado uma vez só: o id da nuvem fica em `retaguarda_comandos`.
Vale a alteração que chega por último, na retaguarda ou no caixa.
"""
from __future__ import annotations

import re
import time
from contextlib import contextmanager

import hashlib
import json
import logging

from src.controllers.cadastro_controller import CadastroController
from src.controllers.config_controller import CAMPOS_CONFIG, ConfigController, modulos_desligados
from src.controllers.contas_controller import ContasController
from src.controllers.entidades import ENTIDADES
from src.controllers.estoque_controller import EstoqueController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio

log = logging.getLogger(__name__)

CHAVE_LIGADA = "retaguarda_nuvem"
VERSAO_ESPELHO = 1
LIMITE_LINHAS = 20000                       # por cadastro: acima disso sobem os primeiros e o espelho avisa
DIAS_CONTAS = 120                           # contas quitadas há mais tempo não sobem

# Como a página agrupa os cadastros no menu.
GRUPOS = {
    "produtos": "produtos", "grupos": "produtos", "subgrupos": "produtos", "unidades": "produtos",
    "aliquotas": "produtos", "observacoes": "produtos", "setores_impressao": "produtos",
    "operadores": "pessoas", "cargos": "pessoas", "clientes": "pessoas", "fornecedores": "pessoas",
    "garotas": "pessoas", "bairros": "pessoas",
    "tipos_pagamento": "financeiro", "planos_contas": "financeiro", "subplanos": "financeiro",
}
# Configurações que a nuvem não lê nem altera: endereço e credenciais da nuvem, e-mail e pastas do computador da loja.
SECOES_CONFIG_FORA = {"Nuvem", "E-mail", "Utilitários", "Integrações"}
TIPOS_ESTOQUE = ("entrada", "saida", "contagem", "quebra", "descarte")
LIMITE_LOTE_PRODUTOS = 200
CAMPOS_LOTE = ("codigo", "nome", "preco", "custo", "comissao", "comissao_pct", "grupo", "unidade", "quantidade",
               "estoque_minimo", "codigo_barras", "atalho", "controla_estoque", "preco_gelada", "atacado_qtd",
               "preco_atacado", "ncm", "ativo")
TIPOS_COMANDO = ("cadastro.salvar", "cadastro.excluir", "estoque.movimento", "config.salvar", "produtos.importar",
                 "produtos.desfazer", "conta.incluir", "conta.alterar", "conta.quitar", "conta.desfazer", "conta.excluir",
                 "caixa.parcial", "loja.logotipo", "compra.lancar", "cupom.ler")
LIMITE_ITENS_COMPRA = 300
TIPO_PARCIAL = "caixa.parcial"               # não altera nada: a folha vai junto com o resultado (sync/retaguarda.py)
LIMITE_PARCIAL = 60_000
TIPO_CUPOM = "cupom.ler"                     # também não altera nada: a compra lida vai junto com o resultado
ESTOQUE_VALE_SEG = 600
ESTOQUE_FEITO: dict[str, tuple] = {}         # {banco: (marca, quando, seção)}
CUPONS_LIDOS: dict[int, str] = {}            # {comando: compra} à espera do envio. Só memória: se o programa fechar, o dono pede de novo


def _campo_publico(c) -> dict:
    return {"nome": c.nome, "rotulo": c.rotulo, "tipo": c.tipo, "obrigatorio": bool(c.obrigatorio),
            "tamanho": c.tamanho, "padrao": c.padrao, "opcoes": [list(o) for o in (c.opcoes or [])] or None,
            "lookup": c.lookup, "na_grade": bool(c.na_grade), "somente_leitura": bool(c.somente_leitura),
            "secao": c.secao, "minimo": c.minimo, "maximo": c.maximo}


def _reais(centavos) -> str:
    """Centavos do comando -> o texto que o CadastroController converte (ele lê inteiro puro como reais)."""
    if isinstance(centavos, bool) or not isinstance(centavos, int):
        raise ErroNegocio("Valor em dinheiro inválido: informe os centavos em número inteiro.")
    sinal = "-" if centavos < 0 else ""
    return f"{sinal}{abs(centavos) // 100},{abs(centavos) % 100:02d}"


def _inteiro(valor, nome: str) -> int:
    if isinstance(valor, bool) or not isinstance(valor, int):
        raise ErroNegocio(f"{nome}: número inválido.")
    return valor


LIMITE_VENDAS_CADERNO = 300            # por comando; a nuvem divide planilhas maiores


class RetaguardaController:
    def __init__(self, banco, operador_id: int | None = None):
        self.banco = banco
        self.operador_id = operador_id

    def _gerente(self) -> int | None:
        """Quem assina os lançamentos da retaguarda no caixa: o operador da sessão quando ele é gerente; senão o
        primeiro gerente ativo; sem gerente nenhum na loja, o operador da sessão. A autoridade não depende disso: o
        que vem do painel vale como do dono (`_como_gerente`)."""
        if self.operador_id and self.banco.valor("SELECT nivel FROM operadores WHERE id = ?", (self.operador_id,), 0) >= 4:
            return self.operador_id
        gerente = self.banco.valor("SELECT id FROM operadores WHERE ativo = 1 AND nivel >= 4 ORDER BY id LIMIT 1")
        return gerente or self.operador_id

    @contextmanager
    def _como_gerente(self):
        """A alteração veio do dono ou do fornecedor: vale com autoridade de gerente, mesmo que no caixa
        esteja logado um operador. A identidade da sessão volta ao que era, para a tela continuar escondendo
        custo e lucro de quem não é gerente."""
        gerente = self._gerente()
        anterior = getattr(self.banco, "_operador_auditoria", None)
        autoridade_antes = getattr(self.banco, "_autoridade_dono", False)
        trocou = type(gerente) is int and gerente != anterior
        if trocou:
            self.banco.definir_operador_auditoria(gerente)
        # O dono manda mais que o gerente: quem estiver logado no caixa (ou a falta de gerente na loja) não barra o
        # que ele mandou pelo painel, como o custo dos produtos.
        self.banco._autoridade_dono = True
        try:
            yield
        finally:
            self.banco._autoridade_dono = autoridade_antes
            if trocou:
                self.banco.definir_operador_auditoria(anterior)

    # ------------------------------------------------------------ ligada?
    def ligada(self) -> bool:
        return self.banco.cfg_bool(CHAVE_LIGADA, False)

    # ------------------------------------------------------------ espelho
    def entidades(self) -> list:
        """Os cadastros que a casa usa (módulo desligado em Configurações > Módulos não sobe)."""
        fora = modulos_desligados(self.banco)
        return [e for e in ENTIDADES.values() if e.modulo not in fora]

    def _config_publica(self) -> list[tuple]:
        """As configurações que a nuvem vê e pode mexer: as mesmas da tela do caixa nesta loja. O que a edição não tem
        (garotas, portaria e quartos numa adega) e as opções de um módulo desligado (mesas) não sobem nem são aceitas."""
        from src.core import edicao
        fora = edicao.ocultas_agora(self.banco)
        return [c for c in CAMPOS_CONFIG if c[2] != "segredo" and c[3] not in SECOES_CONFIG_FORA and c[0] not in fora]

    def esquema(self) -> dict:
        """Como montar as telas: campos de cada cadastro, opções das listas e as configurações que a nuvem pode mexer."""
        from src.core import edicao
        cadastro = CadastroController(self.banco)
        entidades, lookups = [], {}
        for ent in self.entidades():
            campos = [_campo_publico(c) for c in ent.campos]
            for c in ent.campos:
                if c.lookup and c.lookup not in lookups:
                    lookups[c.lookup] = [[i, str(r)] for i, r in cadastro.opcoes(c.lookup)]
            entidades.append({"chave": ent.chave, "titulo": ent.titulo, "grupo": GRUPOS.get(ent.chave, "outros"),
                              "tem_ativo": bool(ent.tem_ativo), "busca": list(ent.busca), "campos": campos})
        if self.banco.cfg_bool("usar_contas", False):      # a tela de contas a pagar usa estas listas
            for nome in ("subplanos", "tipos_pagamento", "fornecedores"):
                lookups.setdefault(nome, [[i, str(r)] for i, r in cadastro.opcoes(nome)])
        config = [{"chave": c[0], "rotulo": c[1], "tipo": c[2], "secao": c[3],
                   "opcoes": [list(o) for o in c[4]] if len(c) > 4 else None} for c in self._config_publica()]
        ed = edicao.atual()
        return {"versao": VERSAO_ESPELHO, "edicao": getattr(ed, "chave", ""), "programa": ed.nome,
                "loja": ConfigController(self.banco).nome_loja(), "entidades": entidades, "lookups": lookups,
                "config": {"campos": config, "valores": {c["chave"]: self.banco.cfg(c["chave"]) for c in config}},
                "logo": self._logo_publica(),
                "compra": 1,                     # este caixa dá entrada numa compra inteira (`compra.lancar`)
                "cupom": 1,                      # e consulta o cupom na Fazenda pela internet da loja (`cupom.ler`)
                "estoque_tipos": list(TIPOS_ESTOQUE),
                "contas": self.banco.cfg_bool("usar_contas", False),
                "caderneta": self.banco.cfg_bool("usar_caderneta", False)}

    def _logo_publica(self) -> dict:
        """A logo em miniatura, para a página mostrar qual está valendo. A chave existir já diz que este caixa sabe trocar."""
        import base64
        from src.core import identidade_visual as identidade
        try:
            logo = identidade.logo_da_loja(self.banco)
            miniatura = identidade.miniatura(logo.png) if logo is not None else b""
        except Exception:  # noqa: BLE001 - a miniatura não segura o espelho da loja
            log.exception("Retaguarda: a miniatura da logo não pôde ser feita.")
            miniatura = b""
        return {"miniatura": "data:image/png;base64," + base64.b64encode(miniatura).decode("ascii") if miniatura else ""}

    def linhas(self, chave: str) -> dict:
        """Todas as linhas de um cadastro, só com os campos da tela (senha não sobe)."""
        ent = ENTIDADES[chave]
        nomes = ["id"] + [c.nome for c in ent.campos if c.tipo != "senha"]
        total = self.banco.valor(f"SELECT COUNT(*) FROM {ent.tabela}", (), 0)
        colunas = list(nomes)
        if chave == "produtos":            # a retaguarda mostra e filtra quem tem foto (a imagem não sobe)
            colunas.append("EXISTS(SELECT 1 FROM produto_fotos f WHERE f.produto_id = produtos.id) AS tem_foto")
            nomes = nomes + ["tem_foto"]
        consulta = f"SELECT {', '.join(colunas)} FROM {ent.tabela} ORDER BY {ent.ordem}, id LIMIT {LIMITE_LINHAS}"
        return {"campos": nomes, "linhas": [list(l) for l in self.banco.todos(consulta)], "total": total}

    def financeiro(self) -> dict:
        """Contas a pagar em aberto e as quitadas recentes, mais quem deve na caderneta."""
        saida = {"contas": [], "devedores": []}
        if self.banco.cfg_bool("usar_contas", False):
            corte = fmt.somar_dias(fmt.hoje(), -DIAS_CONTAS)
            for c in ContasController(self.banco).listar():
                if c.get("dt_quitacao") and c["dt_quitacao"] < corte:
                    continue
                saida["contas"].append({k: c.get(k) for k in (
                    "id", "descricao", "valor_cent", "dt_entrada", "dt_vencimento", "dt_quitacao", "documento",
                    "nota", "previsao", "parcela", "subplano_id", "tipo_pagamento_id", "fornecedor_id")})
        if self.banco.cfg_bool("usar_caderneta", False):
            saida["devedores"] = [{"id": l["id"], "nome": l["nome"], "saldo_cent": l["saldo_cent"]}
                                  for l in self.banco.todos(
                                      "SELECT id, nome, saldo_cent FROM clientes WHERE saldo_cent < 0 ORDER BY saldo_cent, nome")]
        return saida

    def espelho(self) -> dict:
        """As seções que sobem: `esquema`, `financeiro` e uma `cadastro:<chave>` por cadastro."""
        secoes = {"esquema": self.esquema(), "financeiro": self.financeiro(), "combos": {"linhas": self.combos()},
                  "fichas": {"linhas": self.fichas()}, "impressora": self.impressora()}
        for ent in self.entidades():
            secoes[f"cadastro:{ent.chave}"] = self.linhas(ent.chave)
        estoque = self.estoque_inteligente()
        if estoque:
            secoes["estoque"] = estoque
        return secoes

    def estoque_inteligente(self) -> dict:
        """Contagem do dia, previsão e raio-x (`estoque_inteligente_controller.py`), para quem controla estoque."""
        if not self.banco.um("SELECT 1 FROM produtos WHERE controla_estoque = 1 AND ativo = 1 LIMIT 1"):
            return {}
        from src.controllers.estoque_inteligente_controller import EstoqueInteligente
        try:
            loja = EstoqueInteligente(self.banco, self._gerente())
            # A previsão não muda a cada cerveja vendida: refaz a cada 10 minutos, ou na hora em que entra compra ou contagem.
            marca = (loja.hoje, loja.contagem_ligada(), self.banco.valor("SELECT COALESCE(MAX(id), 0) FROM lancamentos_estoque"),
                     self.banco.valor("SELECT COUNT(*) FROM contagem_do_dia WHERE dia = ? AND situacao <> 'pendente'", (loja.hoje,)))
            feita = ESTOQUE_FEITO.get(self.banco.caminho)
            if feita and feita[0] == marca and time.monotonic() - feita[1] < ESTOQUE_VALE_SEG:
                return feita[2]
            dados = loja.para_a_nuvem()
            if self.banco.caminho != ":memory:":
                ESTOQUE_FEITO[self.banco.caminho] = (marca, time.monotonic(), dados)
            return dados
        except Exception:  # noqa: BLE001 - a conta do estoque não segura o resto do espelho
            log.exception("Retaguarda: o resumo do estoque não pôde ser montado.")
            return {}

    def impressora(self) -> dict:
        """Impressora de cupom do caixa principal (onde a retaguarda chega): papel, letra e colunas."""
        from src.controllers import impressao_assistente
        try:
            return impressao_assistente.situacao_tamanho(self.banco)
        except Exception:                                  # noqa: BLE001 - sem máquina configurada: seção vazia
            return {}

    def combos(self) -> list[dict]:
        """Combos e montagens (produto feito de outros, que baixa cada item na venda): itens, preço e quanto os itens
        custariam separados, para a retaguarda mostrar a economia do cliente."""
        from src.controllers.produto_controller import ProdutoController
        produtos = ProdutoController(self.banco)
        saida = []
        for p in self.banco.todos(
                """SELECT DISTINCT p.id, p.nome, p.preco_cent, p.ativo, p.cbarra FROM produtos p
                   JOIN composicoes c ON c.produto_id = p.id ORDER BY p.nome LIMIT 500"""):
            itens = [{"produto_id": i["insumo_id"], "nome": i["nome"], "quantidade": i["quantidade"]}
                     for i in self.banco.todos(
                         """SELECT c.insumo_id, c.quantidade, i.nome FROM composicoes c
                            JOIN produtos i ON i.id = c.insumo_id WHERE c.produto_id = ? ORDER BY i.nome""", (p["id"],))]
            saida.append({"id": p["id"], "nome": p["nome"], "preco_cent": p["preco_cent"], "ativo": bool(p["ativo"]),
                          "cbarra": p["cbarra"] or "", "itens": itens,
                          "fardo": produtos.embalagem(p["id"]) is not None,
                          "avulso_cent": produtos.preco_avulso([(i["produto_id"], i["quantidade"]) for i in itens])})
        return saida

    def fichas(self) -> list[dict]:
        """As escolhas que o caixa pergunta na venda, por produto (a composição fixa já sobe em `combos`). A seção
        existir no espelho é o que diz à retaguarda que este caixa sabe aplicar `produto.ficha` e `produto.dose`."""
        from src.controllers.opcoes_produto_controller import OpcoesProdutoController
        opcoes, saida = OpcoesProdutoController(self.banco), []
        for r in self.banco.todos(
                """SELECT o.produto_id FROM produto_opcoes o JOIN produtos p ON p.id = o.produto_id
                   WHERE o.grupos_json NOT IN ('', '[]') ORDER BY p.nome LIMIT 500"""):
            try:
                grupos = opcoes.grupos(r["produto_id"])
            except ErroNegocio:
                continue
            if grupos:
                saida.append({"id": r["produto_id"], "grupos": grupos})
        return saida

    @staticmethod
    def resumo_secao(dados) -> str:
        """Impressão digital da seção: o caixa só sobe de novo o que mudou."""
        texto = json.dumps(dados, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(texto.encode("utf-8")).hexdigest()[:32]

    # ------------------------------------------------------------ comandos
    def ja_aplicado(self, comando_id: int) -> dict | None:
        l = self.banco.um("SELECT situacao, detalhe, novo_id FROM retaguarda_comandos WHERE id = ?", (comando_id,))
        return dict(l) if l else None

    def aplicar(self, comando: dict) -> dict:
        """Aplica um comando da nuvem uma única vez e devolve {situacao, detalhe, novo_id}. Nunca lança."""
        try:
            ident = _inteiro(comando.get("id"), "Comando")
        except ErroNegocio:
            return {"situacao": "recusado", "detalhe": "Comando sem identificação.", "novo_id": None}
        anterior = self.ja_aplicado(ident)
        if anterior:
            return anterior
        tipo = str(comando.get("tipo") or "")
        dados = comando.get("dados") if isinstance(comando.get("dados"), dict) else {}
        self._comando_id = ident                     # vendas do caderno: o mesmo comando nunca lança duas vezes
        situacao, detalhe, novo_id = "aplicado", "", None
        self.ultimo_detalhe = ""
        try:
            if not self.ligada():
                raise ErroNegocio("A retaguarda na nuvem está desligada neste caixa (Configurações > Nuvem).")
            with self._como_gerente():
                novo_id = self._executar(tipo, dados)
            detalhe = self.ultimo_detalhe[:300]
        except ErroNegocio as erro:                 # ErroValidacao e ErroPermissao são ErroNegocio
            situacao, detalhe = "recusado", str(erro)[:300]
        except Exception:                           # erro de programa não pode travar a fila: recusa e registra
            log.exception("Retaguarda: falha ao aplicar o comando %s (%s).", ident, tipo)
            situacao, detalhe = "recusado", "O caixa não conseguiu aplicar esta alteração (erro interno registrado)."
        self.banco.executar(
            "INSERT OR REPLACE INTO retaguarda_comandos (id, tipo, resumo, autor, criado_em, aplicado_em, situacao, "
            "detalhe, novo_id, aviso_ok) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 0)",
            (ident, tipo[:40], str(comando.get("resumo") or "")[:200], str(comando.get("autor") or "")[:60],
             str(comando.get("criado_em") or "")[:19] or None, fmt.agora(), situacao, detalhe, novo_id))
        return {"situacao": situacao, "detalhe": detalhe, "novo_id": novo_id}

    def _executar(self, tipo: str, dados: dict):
        if tipo == "cadastro.salvar":
            return self._salvar_cadastro(dados)
        if tipo == "cadastro.excluir":
            ent = self._entidade(dados)
            CadastroController(self.banco).excluir(ent.chave, _inteiro(dados.get("id"), "Registro"))
            return None
        if tipo == "estoque.movimento":
            return self._movimento_estoque(dados)
        if tipo == "compra.lancar":
            return self._compra(dados)
        if tipo == TIPO_CUPOM:
            return self._ler_cupom(dados)
        if tipo == "config.salvar":
            return self._salvar_config(dados)
        if tipo.startswith("conta."):
            return self._conta(tipo, dados)
        if tipo == "produtos.importar":
            return self._importar_produtos(dados)
        if tipo == "produtos.desfazer":
            return self._desfazer_produtos(dados)
        if tipo == "produto.foto":
            return self._foto_produto(dados)
        if tipo == "loja.logotipo":
            return self._logotipo(dados)
        if tipo == "produto.combo":
            return self._criar_combo(dados)
        if tipo == "produto.ficha":
            return self._definir_ficha(dados)
        if tipo == "produto.dose":
            return self._criar_dose(dados)
        if tipo == "produto.copiar_ficha":
            return self._copiar_ficha(dados)
        if tipo == "impressora.ajustar":
            return self._ajustar_impressora(dados)
        if tipo == "vendas.caderno":
            return self._vendas_caderno(dados)
        if tipo == TIPO_PARCIAL:
            self.parcial()                       # só confere que dá para tirar; a folha sai na hora de contar à nuvem
            return None
        raise ErroNegocio("Este caixa não conhece este tipo de alteração. Atualize o programa da loja.")

    def parcial(self) -> str:
        """A Leitura X de cada turno aberto neste banco (um por caixa), como sai na impressora. Só leitura: não fecha
        turno, não imprime e não mexe em número de cupom."""
        from src.controllers.impressao_controller import ImpressaoController
        turnos = self.banco.todos("SELECT id, terminal FROM turnos WHERE status = 'aberto' ORDER BY terminal, id")
        if not turnos:
            raise ErroNegocio("Não há turno aberto no caixa agora.")
        impressao = ImpressaoController(self.banco)
        folhas = [(f"CAIXA {t['terminal']}\n" if len(turnos) > 1 else "") + impressao.leitura_x(t["id"]) for t in turnos]
        return "\n\n\n".join(folhas)[:LIMITE_PARCIAL]

    def _vendas_caderno(self, dados: dict) -> int:
        """Vendas anotadas no caderno antes do sistema, subidas em planilha pela retaguarda. Tudo ou nada: se um
        produto ou uma forma de pagamento não existir no caixa, recusa o lote inteiro dizendo quais."""
        import re
        import unicodedata
        from uuid import NAMESPACE_URL, uuid5
        from src.controllers.caixa_controller import CaixaController

        def chave(texto) -> str:
            texto = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
            return re.sub(r"[^a-z0-9]+", " ", texto).strip()

        vendas = dados.get("vendas")
        if not isinstance(vendas, list) or not 1 <= len(vendas) <= LIMITE_VENDAS_CADERNO:
            raise ErroNegocio(f"Mande de 1 a {LIMITE_VENDAS_CADERNO} vendas por vez.")
        por_codigo, por_nome = {}, {}
        for p in self.banco.todos("SELECT id, codigo, nome, preco_cent FROM produtos"):
            if p["codigo"]:
                por_codigo.setdefault(str(p["codigo"]).strip().lower(), dict(p))
            por_nome.setdefault(chave(p["nome"]), dict(p))
        formas = [dict(f) for f in self.banco.todos("SELECT id, tipo FROM tipos_pagamento ORDER BY ordem, id")]
        dinheiro = next((f["id"] for f in formas if "dinheiro" in chave(f["tipo"])), formas[0]["id"] if formas else None)

        def forma(texto) -> int | None:
            alvo = chave(texto)
            if not alvo:
                return dinheiro
            sinonimos = {"cartao de credito": "credito", "cartao de debito": "debito", "cartao credito": "credito",
                         "cartao debito": "debito", "especie": "dinheiro"}
            alvo = sinonimos.get(alvo, alvo)
            for f in formas:
                if chave(f["tipo"]) == alvo:
                    return f["id"]
            for f in formas:
                if alvo in chave(f["tipo"]):
                    return f["id"]
            return None

        faltas, prontas = [], []
        for n, venda in enumerate(vendas, start=1):
            if not isinstance(venda, dict):
                raise ErroNegocio(f"Venda {n} inválida.")
            rotulo = f"venda {venda.get('numero') or n} de {venda.get('data') or '?'}"
            data = str(venda.get("data") or "")
            hora = str(venda.get("hora") or "12:00")[:5]
            if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", data) or not re.fullmatch(r"\d{2}:\d{2}", hora):
                faltas.append(f"{rotulo}: data ou hora inválida")
                continue
            tipo_pag = forma(venda.get("pagamento"))
            if tipo_pag is None:
                faltas.append(f"{rotulo}: forma de pagamento '{venda.get('pagamento')}' não existe no caixa")
            itens = []
            for item in venda.get("itens") or []:
                if not isinstance(item, dict):
                    continue
                produto = por_codigo.get(str(item.get("codigo") or "").strip().lower()) or por_nome.get(chave(item.get("produto")))
                if produto is None:
                    faltas.append(f"{rotulo}: produto '{item.get('produto') or item.get('codigo')}' não está cadastrado")
                    continue
                preco = item.get("preco_cent")
                preco = produto["preco_cent"] if preco is None or preco == "" else preco
                try:
                    itens.append({"produto_id": produto["id"], "quantidade": float(item.get("quantidade") or 1),
                                  "preco_cent": int(preco)})
                except (TypeError, ValueError):
                    faltas.append(f"{rotulo}: quantidade ou preço inválido")
            if not itens:
                faltas.append(f"{rotulo}: sem produtos")
            prontas.append((venda, f"{data} {hora}:00", itens, tipo_pag))
        if faltas:
            mais = f" (e mais {len(faltas) - 5})" if len(faltas) > 5 else ""
            raise ErroNegocio("Nada foi lançado. Corrija: " + "; ".join(faltas[:5]) + mais + ".")
        caixa = CaixaController(self.banco, self.banco._operador_auditoria)
        lancadas = total = 0
        with self.banco.transacao():
            for i, (venda, momento, itens, tipo_pag) in enumerate(prontas):
                uuid = str(uuid5(NAMESPACE_URL, f"willpdv:caderno:{getattr(self, '_comando_id', 0)}:{i}"))
                novo = caixa.registrar_venda_caderno(momento, itens, tipo_pag, str(venda.get("numero") or "")[:20], uuid)
                if novo:
                    lancadas += 1
                    total += self.banco.valor("SELECT total_cent FROM vendas WHERE id = ?", (novo,), 0)
        self.banco.log("vendas_caderno", f"{lancadas} vendas do caderno ({fmt.fmt_brl(total)})")
        self.ultimo_detalhe = f"{lancadas} vendas do caderno lançadas, {fmt.fmt_brl(total)} no total."
        return lancadas

    def _ajustar_impressora(self, dados: dict) -> int:
        """Tamanho do cupom pela retaguarda (papel e letra) no caixa principal; com `testar`, imprime a página de teste."""
        from src.controllers import impressao_assistente
        try:
            papel = int(dados.get("papel_mm") or 0)
        except (TypeError, ValueError):
            papel = 0
        cortar = dados.get("cortar")
        feito = impressao_assistente.ajustar_e_ligar(self.banco, papel, str(dados.get("letra") or "normal"),
                                                    None if cortar is None else bool(cortar))
        from src.hardware import perfis_impressora
        self.ultimo_detalhe = "Impressora: " + perfis_impressora.descrever(feito["papel_mm"], feito["letra"]) + "."
        if feito["impressora_ligada"]:
            self.ultimo_detalhe += f" Cupom ligado na térmica '{feito['impressora_ligada']}'."
        elif feito["modo"] != "termica":
            self.ultimo_detalhe += " Atenção: o caixa não achou impressora de cupom no Windows; use o assistente no caixa."
        if dados.get("testar"):
            from src.controllers.impressao_controller import ImpressaoController
            try:
                ImpressaoController(self.banco).imprimir_teste()
                self.ultimo_detalhe += " Página de teste enviada."
            except Exception as erro:                      # noqa: BLE001 - o tamanho já ficou gravado
                self.ultimo_detalhe += f" O teste não saiu: {erro}"[:200]
        return 0

    def _criar_combo(self, dados: dict) -> int:
        """Combo montado pela retaguarda: as mesmas regras do "Criar combo" do caixa (ProdutoController.criar_combo)."""
        from src.controllers.produto_controller import ProdutoController
        itens = dados.get("itens")
        if not isinstance(itens, list) or not 1 <= len(itens) <= 30:
            raise ErroNegocio("Inclua de 1 a 30 produtos no combo.")
        pares = []
        for item in itens:
            if not isinstance(item, dict):
                raise ErroNegocio("Item do combo inválido.")
            try:
                quantidade = float(item.get("quantidade"))
            except (TypeError, ValueError):
                raise ErroNegocio("Quantidade inválida no combo.") from None
            pares.append((_inteiro(item.get("produto_id"), "Produto"), quantidade))
        preco = dados.get("preco_cent")
        if type(preco) is not int:
            raise ErroNegocio("Informe o preço do combo.")
        pid = ProdutoController(self.banco).criar_combo(str(dados.get("nome") or ""), preco, pares,
                                                          cbarra=str(dados.get("cbarra") or "") or None,
                                                          operador_id=self.operador_id)
        self.ultimo_detalhe = "Combo criado."
        return pid

    @staticmethod
    def _pares_da_ficha(itens) -> list[tuple[int, float]]:
        if not isinstance(itens, list) or len(itens) > 40:
            raise ErroNegocio("A composição aceita até 40 itens.")
        pares = []
        for item in itens:
            if not isinstance(item, dict):
                raise ErroNegocio("Item da composição inválido.")
            quantidade = item.get("quantidade")
            if isinstance(quantidade, bool) or not isinstance(quantidade, (int, float)):
                raise ErroNegocio("Quantidade inválida na composição.")
            pares.append((_inteiro(item.get("produto_id"), "Produto"), float(quantidade)))
        return pares

    def _definir_ficha(self, dados: dict) -> None:
        """Composição fixa e escolhas de um produto, editadas na retaguarda. Só mexe na parte que veio no comando
        (`itens` e/ou `grupos`); as duas juntas entram ou não entram."""
        from src.controllers.opcoes_produto_controller import OpcoesProdutoController
        from src.controllers.produto_controller import ProdutoController
        produto_id = _inteiro(dados.get("produto_id"), "Produto")
        if "itens" not in dados and "grupos" not in dados:
            raise ErroNegocio("Nada para alterar na composição.")
        with self.banco.transacao():
            if "itens" in dados:
                ProdutoController(self.banco).definir_composicao(produto_id, self._pares_da_ficha(dados["itens"]),
                                                                 self.operador_id)
            if "grupos" in dados:
                OpcoesProdutoController(self.banco).salvar(produto_id, dados["grupos"], self.operador_id)
        self.ultimo_detalhe = "Composição e escolhas atualizadas."

    def _criar_dose(self, dados: dict) -> int:
        from src.controllers.produto_controller import ProdutoController
        copiar = dados.get("copiar_escolhas_de")
        pid = ProdutoController(self.banco).criar_dose(
            _inteiro(dados.get("garrafa_id"), "Garrafa"), _inteiro(dados.get("volume_ml"), "Volume da garrafa"),
            _inteiro(dados.get("dose_ml"), "Tamanho da dose"), _inteiro(dados.get("preco_cent"), "Preço"),
            nome=str(dados.get("nome") or "") or None,
            copiar_escolhas_de=None if copiar is None else _inteiro(copiar, "Produto das escolhas"),
            operador_id=self.operador_id)
        self.ultimo_detalhe = "Dose criada."
        return pid

    def _copiar_ficha(self, dados: dict) -> None:
        from src.controllers.produto_controller import ProdutoController
        destinos = dados.get("destinos")
        if not isinstance(destinos, list) or not 1 <= len(destinos) <= 200:
            raise ErroNegocio("Escolha de 1 a 200 produtos para receber a cópia.")
        total = ProdutoController(self.banco).copiar_ficha(
            _inteiro(dados.get("origem_id"), "Produto de origem"), [_inteiro(d, "Produto") for d in destinos],
            composicao=dados.get("composicao") is True, escolhas=dados.get("escolhas") is not False,
            operador_id=self.operador_id)
        self.ultimo_detalhe = f"Copiado para {total} produto(s)."

    def _produto_do_comando(self, dados: dict) -> int:
        """O produto pelo id ou, para o cadastrado agora pela retaguarda (o id só existe depois), pelo código."""
        if dados.get("produto_id") not in (None, ""):
            return _inteiro(dados.get("produto_id"), "Produto")
        codigo = re.sub(r"\D", "", str(dados.get("codigo") or ""))
        if not codigo or len(codigo) > 13:
            raise ErroNegocio("Informe o produto da foto.")
        achado = self.banco.valor("SELECT id FROM produtos WHERE codigo = ?", (codigo.zfill(13),))
        if achado is None:
            raise ErroNegocio(f"Produto {codigo} não encontrado no caixa.")
        return int(achado)

    def _logotipo(self, dados: dict) -> None:
        """A logo da loja enviada do celular ou da central, ou retirada. Vale para as telas, o cupom e o cardápio."""
        import base64
        import binascii
        controle = ConfigController(self.banco)
        if dados.get("origem") == "remover":
            controle.trocar_logotipo(None)
            self.ultimo_detalhe = "Logo retirada."
            return
        if dados.get("origem") != "arquivo":
            raise ErroNegocio("Pedido de logo inválido.")
        try:
            imagem = base64.b64decode(str(dados.get("imagem_b64") or ""), validate=True)
        except (binascii.Error, ValueError):
            raise ErroNegocio("A imagem da logo chegou estragada. Envie de novo.") from None
        controle.trocar_logotipo(imagem)
        self.ultimo_detalhe = "Logo trocada nas telas do caixa."

    def _foto_produto(self, dados: dict):
        """Foto do produto pedida pela retaguarda: buscada pelo código de barras na base pública (o caixa baixa), enviada
        do celular (JPEG pequeno em base64) ou removida. A imagem passa pelas mesmas regras da foto escolhida no caixa."""
        import base64
        import binascii
        from src.controllers import foto_produto_controller as fotos
        produto_id = self._produto_do_comando(dados)
        controle = fotos.FotoProdutoController(self.banco)
        controle._existe(produto_id)
        origem = str(dados.get("origem") or "")
        if origem == "remover":
            controle.remover(produto_id)
            self.ultimo_detalhe = "Foto removida."
            return produto_id
        if origem == "codigo_barras":
            cbarra = str(dados.get("cbarra") or "") or str(
                self.banco.valor("SELECT cbarra FROM produtos WHERE id = ?", (produto_id,), "") or "")
            controle.gravar(produto_id, fotos.buscar_na_internet(cbarra))
            self.ultimo_detalhe = "Foto baixada pelo código de barras."
            return produto_id
        if origem == "arquivo":
            try:
                imagem = base64.b64decode(str(dados.get("imagem_b64") or ""), validate=True)
            except (binascii.Error, ValueError):
                raise ErroNegocio("A foto enviada está estragada.") from None
            controle.gravar(produto_id, fotos.preparar(imagem))
            self.ultimo_detalhe = "Foto enviada pela retaguarda."
            return produto_id
        raise ErroNegocio("Pedido de foto inválido.")

    def _importar_produtos(self, dados: dict):
        """Lote de produtos (planilha enviada pela central): mesmas regras da importação do caixa, numa transação só.
        Linhas recusadas não travam as outras; o motivo volta no detalhe. Nenhuma importável: recusa o lote."""
        from src.controllers.importacao_produtos import ImportacaoProdutos
        linhas = dados.get("linhas")
        if not isinstance(linhas, list) or not linhas:
            raise ErroNegocio("Lote de produtos vazio.")
        if len(linhas) > LIMITE_LOTE_PRODUTOS:
            raise ErroNegocio(f"Lote grande demais (máximo {LIMITE_LOTE_PRODUTOS} produtos por envio).")
        modo = str(dados.get("modo_quantidade") or "substituir")
        if modo not in ("substituir", "somar"):
            raise ErroNegocio("Modo de quantidade inválido: use substituir ou somar.")
        tabela = []
        for n, linha in enumerate(linhas, start=1):
            if not isinstance(linha, dict):
                raise ErroNegocio("Lote de produtos inválido.")
            item = {c: str(linha.get(c) if linha.get(c) is not None else "").strip() for c in CAMPOS_LOTE}
            item["_linha"] = n
            tabela.append(item)
        if dados.get("casar_barras"):
            self._casar_barras(tabela)
        imp = ImportacaoProdutos(self.banco, self._gerente())
        previa = imp.analisar(tabela, atualizar_existentes=bool(dados.get("atualizar_existentes", True)),
                              usar_codigo_da_planilha=True, maiusculas=True)
        recusadas = [l for l in previa.linhas if l.acao == "recusar"]
        if not previa.importaveis:
            raise ErroNegocio("Nenhum produto importado: " + "; ".join(f"{l.linha}: {l.motivo}" for l in recusadas[:5]))
        with self.banco.transacao():
            resultado = imp.importar(previa, modo_quantidade=modo)
            for item in tabela:                         # NCM do catálogo: só preenche quem ainda não tem
                ncm = re.sub(r"\D", "", item.get("ncm") or "")
                if len(ncm) == 8 and item["nome"]:
                    self.banco.executar(
                        "UPDATE produtos SET ncm = ? WHERE nome = ? COLLATE NOCASE AND COALESCE(ncm, '') = ''",
                        (ncm, item["nome"]))
        self.ultimo_detalhe = (f"{resultado['criados']} criado(s), {resultado['atualizados']} atualizado(s)"
                               + (f"; {len(recusadas)} recusado(s): "
                                  + "; ".join(f"{l.linha} {l.nome or ''}: {l.motivo}" for l in recusadas[:4])
                                  if recusadas else ""))
        return None

    def _casar_barras(self, tabela: list[dict]) -> None:
        """Sem código na linha, o código de barras que já existe na loja atualiza aquele produto (não cria outro)."""
        for item in tabela:
            barras = re.sub(r"\D", "", str(item.get("codigo_barras") or ""))
            if not barras or str(item.get("codigo") or "").strip():
                continue
            dono = self.banco.um(
                "SELECT codigo, nome, ativo FROM produtos WHERE cbarra = ? ORDER BY ativo DESC, id LIMIT 1", (barras,))
            if dono is None:
                continue
            if not dono["ativo"] and str(dono["nome"] or "").casefold() != str(item.get("nome") or "").strip().casefold():
                continue
            codigo = str(dono["codigo"] or "")
            item["codigo"] = str(int(codigo)) if codigo.isdigit() else codigo

    def _desfazer_produtos(self, dados: dict):
        """Desfaz um lote da importação do painel: restaura quem foi atualizado e desativa quem foi criado,
        se esse produto novo ainda não foi vendido."""
        itens = dados.get("itens")
        if not isinstance(itens, list) or not itens:
            raise ErroNegocio("Nada para desfazer.")
        if len(itens) > LIMITE_LOTE_PRODUTOS:
            raise ErroNegocio(f"Lote grande demais (máximo {LIMITE_LOTE_PRODUTOS} itens por envio).")
        with self.banco.transacao():
            desativados, pulados, restaurar = 0, [], []
            for n, item in enumerate(itens, start=1):
                if not isinstance(item, dict):
                    raise ErroNegocio("Desfazer inválido.")
                if item.get("acao") == "atualizar" and isinstance(item.get("anterior"), dict):
                    restaurar.append(self._linha_anterior(item["anterior"], n))
                    continue
                if item.get("acao") != "criar":
                    pulados.append(f"{n}: ação desconhecida")
                    continue
                achado = self._produto_da_importacao(item)
                if achado is None:
                    pulados.append(f"{n}: não achei '{item.get('nome') or item.get('codigo_barras') or ''}'")
                    continue
                if not self._pode_desativar(achado["id"]):
                    pulados.append(f"{n}: '{item.get('nome') or ''}' já foi vendido; ficou como está")
                    continue
                CadastroController(self.banco).salvar("produtos", {"ativo": "N"}, achado["id"])
                desativados += 1
            if restaurar:
                self._importar_produtos({"linhas": restaurar, "casar_barras": True, "modo_quantidade": "substituir",
                                         "atualizar_existentes": True})
            if not desativados and not restaurar:
                raise ErroNegocio("; ".join(pulados[:5]) or "Nada para desfazer.")
        resto = self.ultimo_detalhe if restaurar else ""
        self.ultimo_detalhe = (f"{desativados} desativado(s). {resto}"
                               + (f" Não desfiz: {'; '.join(pulados[:4])}" if pulados else "")).strip()
        return None

    def _linha_anterior(self, ant: dict, n: int) -> dict:
        linha = {"_linha": n, "codigo": str(ant.get("codigo") or ""), "nome": str(ant.get("nome") or ""),
                 "preco": _reais(int(ant.get("preco_cent") or 0)), "grupo": str(ant.get("grupo") or ""),
                 "unidade": str(ant.get("unidade") or "UN"),
                 "codigo_barras": re.sub(r"\D", "", str(ant.get("codigo_barras") or ""))}
        if ant.get("custo_cent") is not None:
            linha["custo"] = _reais(int(ant["custo_cent"]))
        if ant.get("qt_atual") is not None:
            linha["quantidade"] = fmt.fmt_qtd(ant["qt_atual"], 4).rstrip("0").rstrip(",") or "0"
        if "ativo" in ant:
            linha["ativo"] = "S" if ant.get("ativo") in (1, "1", "S", True) else "N"
        return linha

    def _produto_da_importacao(self, item: dict):
        barras = re.sub(r"\D", "", str(item.get("codigo_barras") or ""))
        if barras:
            return self.banco.um(
                "SELECT id FROM produtos WHERE cbarra = ? ORDER BY ativo DESC, id DESC LIMIT 1", (barras,))
        nome = str(item.get("nome") or "").strip()
        if nome:
            return self.banco.um(
                "SELECT id FROM produtos WHERE nome = ? COLLATE NOCASE ORDER BY id DESC LIMIT 1", (nome,))
        return None

    def _pode_desativar(self, produto_id: int) -> bool:
        if self.banco.valor("SELECT 1 FROM itens_venda WHERE produto_id = ? LIMIT 1", (produto_id,)):
            return False
        tipos = {r[0] for r in self.banco.todos(
            "SELECT DISTINCT tipo FROM movimentos_estoque WHERE produto_id = ?", (produto_id,))}
        return tipos <= {"inicial", "entrada"}

    def _entidade(self, dados: dict):
        chave = str(dados.get("entidade") or "")
        permitidas = {e.chave: e for e in self.entidades()}
        if chave not in permitidas:
            raise ErroNegocio("Cadastro desconhecido ou desligado nesta loja.")
        return permitidas[chave]

    def _salvar_cadastro(self, dados: dict) -> int | None:
        ent = self._entidade(dados)
        valores = dados.get("valores")
        if not isinstance(valores, dict) or not valores:
            raise ErroNegocio("Nenhum campo para alterar.")
        ident = dados.get("id")
        if ident is not None:
            ident = _inteiro(ident, "Registro")
        prontos = {}
        for nome, valor in valores.items():
            try:
                campo = ent.campo(nome)
            except KeyError:
                raise ErroNegocio(f"Campo desconhecido em {ent.titulo}: {nome}.") from None
            if campo.somente_leitura:
                continue
            prontos[nome] = _reais(valor) if campo.tipo == "dinheiro" and valor not in (None, "") else valor
        inicial = self._estoque_inicial(dados) if ent.chave == "produtos" and ident is None else None
        with self.banco.transacao():
            novo = CadastroController(self.banco).salvar(ent.chave, prontos, ident)
            if inicial:                                  # produto novo já com a quantidade que a retaguarda mandou
                EstoqueController(self.banco, self._gerente()).registrar_rapido(
                    novo, "entrada", inicial, "Estoque inicial pela retaguarda")
        return novo if ident is None else None

    @staticmethod
    def _estoque_inicial(dados: dict) -> float | None:
        valor = dados.get("estoque_inicial")
        if valor in (None, "", 0):
            return None
        if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not 0 < valor <= 1_000_000:
            raise ErroNegocio("Estoque inicial inválido.")
        return round(float(valor), 4)

    def _movimento_estoque(self, dados: dict) -> int:
        tipo = str(dados.get("tipo") or "")
        if tipo not in TIPOS_ESTOQUE:
            raise ErroNegocio("Tipo de movimento de estoque inválido.")
        quantidade = dados.get("quantidade")
        if isinstance(quantidade, bool) or not isinstance(quantidade, (int, float)):
            raise ErroNegocio("Quantidade inválida.")
        descricao = (str(dados.get("descricao") or "").strip() or "Ajuste pela retaguarda")[:80]
        if tipo == "contagem":
            # `contado_em`: a hora em que a pessoa olhou a prateleira. O que vendeu de lá para cá é descontado.
            from src.controllers.estoque_inteligente_controller import EstoqueInteligente
            from src.loja.estoque import contagem_repartida
            contado_em = str(dados.get("contado_em") or "")[:19]
            if contado_em and not re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}", contado_em):
                raise ErroNegocio("Hora da contagem inválida.")
            with contagem_repartida(self.banco):
                r = EstoqueInteligente(self.banco, self._gerente()).contar(
                    _inteiro(dados.get("produto_id"), "Produto"), float(quantidade), contado_em or None, descricao)
            self.ultimo_detalhe = f"Ficou com {fmt.fmt_qtd_curta(r['ficou'])}"
            if r["diferenca"] and not r["primeira"]:
                self.ultimo_detalhe += f" ({'sobraram' if r['diferenca'] > 0 else 'faltaram'} {fmt.fmt_qtd_curta(abs(r['diferenca']))})"
            return r["lancamento_id"]
        return EstoqueController(self.banco, self._gerente()).registrar_rapido(
            _inteiro(dados.get("produto_id"), "Produto"), tipo, float(quantidade), descricao)

    def _compra(self, dados: dict) -> int:
        """Entrada de uma compra conferida no celular: vira um lançamento de compra, com o custo, e ensina ao caixa qual produto é
        cada código deste fornecedor. Tudo ou nada; cupom já lançado é recusado."""
        from decimal import Decimal
        from uuid import uuid4
        from src.controllers.importacao_produtos import ImportacaoNFe, ItemNFe, PreviaNFe
        from src.core import edicao
        itens = dados.get("itens")
        if not isinstance(itens, list) or not 0 < len(itens) <= LIMITE_ITENS_COMPRA or not all(isinstance(i, dict) for i in itens):
            raise ErroNegocio(f"A compra precisa ter de 1 a {LIMITE_ITENS_COMPRA} itens.")
        data = str(dados.get("data") or "")[:10] or fmt.hoje()
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", data):
            raise ErroNegocio("Data da compra inválida.")
        chave = re.sub(r"\D", "", str(dados.get("chave") or "")) or f"CELULAR-{uuid4().hex}"
        numero = str(dados.get("numero") or "")[:20]
        previa = PreviaNFe(chave, numero, " ".join(str(dados.get("fornecedor") or "").split())[:80] or "COMPRA SEM NOTA",
                           re.sub(r"\D", "", str(dados.get("cnpj") or ""))[:14], data, "celular", [], "",
                           origem=f"Compra pelo celular{f', cupom {numero}' if numero else ''}")
        precos = {}
        for n, i in enumerate(itens, start=1):
            quantidade, fator, total = i.get("quantidade"), i.get("fator") or 1, _inteiro(i.get("total_cent"), "Valor do item")
            if (isinstance(quantidade, bool) or not isinstance(quantidade, (int, float)) or not 0 < quantidade <= 100_000
                    or isinstance(fator, bool) or not isinstance(fator, (int, float)) or not 0 < fator <= 1000 or total < 0):
                raise ErroNegocio(f"Item {n} da compra com quantidade ou valor inválido.")
            produto_id = i.get("produto_id")
            nome = " ".join(str(i.get("nome") or "").split())[:50]
            if produto_id is None and not nome:
                raise ErroNegocio(f"Item {n} da compra sem produto.")
            unidades = fmt.para_qtd(str(Decimal(str(quantidade)) * Decimal(str(fator))))
            previa.itens.append(ItemNFe(
                n, str(i.get("codigo") or "")[:60], nome, str(i.get("unidade") or "UN").upper()[:6], float(quantidade),
                fmt.dividir_cent(total, unidades), total, "", _inteiro(produto_id, "Produto") if produto_id is not None else None,
                [], "", float(fator)))
            if produto_id is None:
                precos[n] = _inteiro(i.get("preco_cent") or 0, "Preço de venda")
        grupo = "ADEGA" if edicao.atual().chave == "willadega" else "BAR"
        with self.banco.transacao():
            if dados.get("do_zero") is True:
                self._zerar_antes_da_compra([i.produto_id for i in previa.itens if i.produto_id is not None])
            r = ImportacaoNFe(self.banco, self._gerente()).importar(previa, grupo, precos_venda=precos)
        n, novos = len(r["itens"]), r["criados"]
        self.ultimo_detalhe = ("Entrou 1 item" if n == 1 else f"Entraram {n} itens") + (
            f", {novos} {'novo' if novos == 1 else 'novos'} no cadastro" if novos else "")
        return self.banco.valor("SELECT lancamento_id FROM importacoes_nfe WHERE chave = ?", (chave,))

    def _ler_cupom(self, dados: dict) -> None:
        """A Fazenda recusou a nuvem (servidor fora do Brasil): o caixa pergunta pela internet da loja."""
        from src.core import cupom_fiscal
        compra = cupom_fiscal.consultar(cupom_fiscal.ler_codigo(str(dados.get("codigo") or "")))
        CUPONS_LIDOS[self._comando_id] = json.dumps(compra, ensure_ascii=False, separators=(",", ":"))

    def _zerar_antes_da_compra(self, ids: list[int]) -> None:
        """Saldo negativo é compra antiga que ninguém lançou. Somada em cima, a mercadoria de hoje sumiria dentro do buraco."""
        from src.controllers.estoque_inteligente_controller import EstoqueInteligente
        negativos = [i for i in dict.fromkeys(ids) if float(self.banco.valor(
            "SELECT qt_atual FROM produtos WHERE id = ? AND controla_estoque = 1 AND ativo = 1", (i,), 0) or 0) < 0]
        loja = EstoqueInteligente(self.banco, self._gerente())
        if negativos and not loja.prateleira_com():            # com dois caixas, o negativo de um é coberto pelo outro
            loja.zerar_negativos(negativos)

    def _salvar_config(self, dados: dict) -> None:
        valores = dados.get("valores")
        if not isinstance(valores, dict) or not valores:
            raise ErroNegocio("Nenhuma configuração para alterar.")
        permitidas = {c[0] for c in self._config_publica()}
        fora = [c for c in valores if c not in permitidas]
        if fora:
            from src.core import edicao
            if fora[0] in edicao.ocultas_agora(self.banco):
                raise ErroNegocio(f"Esta loja não usa esta configuração: {fora[0]}.")
            raise ErroNegocio(f"Esta configuração só pode ser alterada no próprio caixa: {fora[0]}.")
        ConfigController(self.banco).salvar_config({c: "" if v is None else str(v) for c, v in valores.items()})
        return None

    def _conta(self, tipo: str, dados: dict):
        if not self.banco.cfg_bool("usar_contas", False):
            raise ErroNegocio("O módulo de contas está desligado nesta loja.")
        contas = ContasController(self.banco, self._gerente())
        if tipo == "conta.incluir":
            ids = contas.incluir(
                _inteiro(dados.get("subplano_id"), "Sub plano"), str(dados.get("descricao") or ""),
                _inteiro(dados.get("tipo_pagamento_id"), "Forma de pagamento"),
                _inteiro(dados.get("valor_cent"), "Valor"), dados.get("dt_vencimento") or None,
                dados.get("dt_entrada") or None, dados.get("dt_quitacao") or None,
                (str(dados.get("documento") or "").strip() or None), False,
                (str(dados.get("nota") or "").strip() or None), bool(dados.get("previsao")),
                dados.get("fornecedor_id") if isinstance(dados.get("fornecedor_id"), int) else None,
                dados.get("meses") if isinstance(dados.get("meses"), int) else 1)
            return ids[0]
        ident = _inteiro(dados.get("id"), "Conta")
        if tipo == "conta.quitar":
            contas.quitar(ident, dados.get("data") or None)
        elif tipo == "conta.desfazer":
            contas.obter(ident)
            contas.desfazer_quitacao(ident)
        elif tipo == "conta.excluir":
            contas.excluir(ident)
        elif tipo == "conta.alterar":
            campos = dados.get("valores") if isinstance(dados.get("valores"), dict) else {}
            if not campos:
                raise ErroNegocio("Nenhum campo para alterar.")
            if "valor_cent" in campos:
                _inteiro(campos["valor_cent"], "Valor")
            contas.atualizar(ident, **campos)
        else:
            raise ErroNegocio("Este caixa não conhece este tipo de alteração. Atualize o programa da loja.")
        return None

    # ------------------------------------------------------------ histórico no caixa
    def recentes(self, limite: int = 100) -> list[dict]:
        return [dict(l) for l in self.banco.todos(
            "SELECT id, tipo, resumo, autor, criado_em, aplicado_em, situacao, detalhe FROM retaguarda_comandos "
            "ORDER BY aplicado_em DESC, id DESC LIMIT ?", (limite,))]
