"""Pedidos do totem e do atendente: comanda de verdade, Pix do caixa e comanda da cozinha.

Não cria um tipo novo de venda. Cada pedido abre uma comanda livre, lança os itens pelo CaixaController
e, quando é pago, fecha pelo mesmo caminho do caixa (turno, cupom, estoque e serviço). Pagar depois
deixa a comanda aberta para o caixa acertar.

Combo cadastrado no caixa entra como o produto do combo: preço fixo, baixa de cada componente e a
comanda da cozinha lista o que vai dentro (batata, refrigerante, observação e adicional).
"""
from __future__ import annotations

import hmac
import json
import secrets
import sqlite3
import threading
from datetime import timedelta

from src.cardapio.ordem import chave_categoria
from src.controllers.caixa_controller import ABERTAS, CaixaController
from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.controllers.pix_controller import PixController
from src.core import formatacao as fmt
from src.core.erros import ErroEstoqueInsuficiente, ErroNegocio
from src.fiscal import nfce
from src.totem.comanda import texto_comanda
from src.totem.impressao import colunas, enviar

_ORIGENS = {"autoatendimento", "atendente"}
_MODOS_PUBLICOS = {"depois", "pix"}


def forma_pix(banco) -> int | None:
    for linha in banco.todos("SELECT id, tipo, forma_fiscal, caixa FROM tipos_pagamento WHERE ativo = 1"):
        if linha["caixa"] and nfce.forma_fiscal(linha["tipo"], linha["forma_fiscal"]) == "17":
            return linha["id"]
    return None


def _mesmo(guardado: str, informado) -> bool:
    if not isinstance(informado, str) or not isinstance(guardado, str) or len(informado) != len(guardado):
        return False
    return hmac.compare_digest(guardado, informado)


class PedidosTotem:
    def __init__(self, banco, operador_id: int, enviador=None, provedor=None, trava: threading.Lock | None = None):
        self.banco = banco
        self.operador_id = operador_id
        self.enviador = enviador
        self.provedor = provedor
        self.trava = trava or threading.RLock()
        self.caixa = CaixaController(banco, operador_id)

    # ---------------------------------------------------------------- consulta
    def catalogo(self) -> dict:
        self.varrer_pix()
        loja = self.banco.um("SELECT nome_fantasia, razao_social FROM loja WHERE id = 1")
        loja = dict(loja) if loja else {}
        nome = (loja.get("nome_fantasia") or loja.get("razao_social") or "Will Restaurante").strip()
        produtos = []
        opcoes = OpcoesProdutoController(self.banco)
        for linha in self.banco.todos(
                """SELECT p.id, p.nome, p.texto_sugestao, p.aceita_decimal,
                          g.nome AS grupo, CASE WHEN f.produto_id IS NULL THEN 0 ELSE 1 END AS tem_foto
                   FROM produtos p
                   JOIN subgrupos s ON s.id = p.subgrupo_id
                   JOIN grupos g ON g.id = s.grupo_id
                   LEFT JOIN produto_fotos f ON f.produto_id = p.id
                   WHERE p.ativo = 1 AND p.venda = 1 AND p.mostrar_no_cardapio = 1
                   ORDER BY p.nome"""):
            produto = self.caixa.produtos.por_id(linha["id"])
            if produto is None:
                continue
            try:
                cadastro = opcoes.grupos(linha["id"])
            except ErroNegocio:
                cadastro = []
            componentes = self._componentes_combo(produto["id"])
            produtos.append({
                "id": linha["id"], "nome": linha["nome"],
                "preco_cent": int(self.caixa.produtos.preco_vigente(produto)),
                "descricao": " ".join((linha["texto_sugestao"] or "").split())[:240],
                "grupo": linha["grupo"], "foto": bool(linha["tem_foto"]),
                "decimal": bool(linha["aceita_decimal"]),
                "servico": bool(produto["cobrar_servico"]),
                "combo": bool(componentes),
                "disponivel": self._combo_disponivel(produto["id"], componentes),
                "componentes": [{"nome": c["nome"], "quantidade": c["quantidade"]} for c in componentes],
                "opcoes": [{
                    "id": g["id"], "nome": g["nome"], "minimo": g["minimo"], "maximo": g["maximo"],
                    "escolhas": [{"id": o["id"], "nome": o["nome"], "preco_cent": int(o["preco_cent"])}
                                 for o in g["opcoes"]],
                } for g in cadastro],
            })
        produtos.sort(key=lambda p: (chave_categoria(p["grupo"]), p["nome"]))
        grupos = []
        for item in produtos:
            if item["grupo"] not in grupos:
                grupos.append(item["grupo"])
        servico = 0
        if self.banco.cfg_bool("cobra_servico_comanda", True):
            try:
                servico = int(float(str(self.banco.cfg("servico_pct", "10") or "0").replace(",", ".")))
            except ValueError:
                servico = 0
        return {
            "loja": nome, "grupos": grupos, "produtos": produtos,
            "pix": bool(self._pix_disponivel()), "servico_pct": max(servico, 0),
            "observacoes": [r["texto"] for r in self.banco.todos(
                "SELECT texto FROM observacoes ORDER BY codigo LIMIT 20")],
        }

    def foto(self, produto_id: int) -> bytes | None:
        if type(produto_id) is not int or produto_id <= 0:
            return None
        linha = self.banco.um(
            """SELECT f.miniatura FROM produto_fotos f
               JOIN produtos p ON p.id = f.produto_id
               WHERE p.id = ? AND p.ativo = 1 AND p.venda = 1 AND p.mostrar_no_cardapio = 1""",
            (produto_id,))
        return bytes(linha["miniatura"]) if linha and linha["miniatura"] else None

    def recentes(self, limite: int = 30) -> list[dict]:
        limite = 30 if type(limite) is not int or not 1 <= limite <= 50 else limite
        return [self._resumo(dict(r), incluir_total=True) for r in self.banco.todos(
            """SELECT t.*, v.posicao AS comanda, v.status AS venda_status, v.total_cent, v.cupom
               FROM totem_pedidos t JOIN vendas v ON v.id = t.venda_id
               ORDER BY t.id DESC LIMIT ?""", (limite,))]

    # ---------------------------------------------------------------- pedido
    def criar(self, dados: dict, origem: str) -> dict:
        if origem not in _ORIGENS:
            raise ErroNegocio("Origem do pedido inválida.")
        self.varrer_pix()
        nome, mesa, modo, itens, tipo_id = self._validar(dados, origem)
        venda_id = None
        try:
            venda_id, comanda = self._abrir_comanda()
            apelido = (f"{nome} {mesa}".strip() if mesa else nome)[:CaixaController.APELIDO_MAXIMO].strip()
            self.caixa.definir_apelido(venda_id, apelido)
            self._lancar(venda_id, itens)
            self.banco.executar(
                "UPDATE vendas SET mensagem = ? WHERE id = ?",
                (self._mensagem(origem, mesa), venda_id))
            total = int(self.caixa.recalcular(venda_id)["total"])
            if total <= 0:
                raise ErroNegocio("O pedido ficou sem valor. Confira os preços no cadastro.")
            self._conferir_estoque(venda_id)
        except Exception:
            self._desfazer_se_aberta(venda_id)
            raise
        if modo == "depois":
            return self._concluir_aberto(venda_id, comanda, origem, nome, mesa, total)
        if modo == "pix" or self._escolheu_pix(tipo_id):
            return self._iniciar_pix(venda_id, comanda, origem, nome, mesa, total)
        return self._concluir_pago(venda_id, comanda, origem, nome, mesa, total, tipo_id)

    def consultar(self, pedido_id: int, segredo: str) -> dict:
        pedido = self._exigir(pedido_id, segredo)
        if pedido["situacao"] == "pago":
            return self._publico(pedido)
        if pedido["situacao"] != "aguardando_pix":
            return self._publico(pedido)
        situacao = self._pix().verificar(pedido["cobranca_id"])
        if situacao != "aprovado":
            publico = self._publico(pedido)
            publico["situacao_pix"] = situacao
            cobranca = self._pix().obter(pedido["cobranca_id"])
            publico["copia_cola"] = cobranca.get("copia_cola") or ""
            return publico
        resultado = self._quitar(pedido)
        publico = self._publico(self._ler(pedido_id))
        publico["impresso"] = resultado["impresso"]
        publico["aviso"] = resultado["aviso"]
        return publico

    def cancelar(self, pedido_id: int, segredo: str) -> dict:
        pedido = self._exigir(pedido_id, segredo)
        if pedido["situacao"] == "pago":
            return self._publico(pedido)
        if pedido["situacao"] != "aguardando_pix":
            raise ErroNegocio("Este pedido não pode ser cancelado.")
        situacao = self._pix().cancelar(pedido["cobranca_id"])
        if situacao == "aprovado":
            self._quitar(pedido)
            return self._publico(self._ler(pedido_id))
        with self.trava:
            pedido = self._ler(pedido_id)
            if pedido["situacao"] == "pago":
                return self._publico(pedido)
            if self._pix().obter(pedido["cobranca_id"])["situacao"] == "aprovado":
                self._quitar(pedido)
                return self._publico(self._ler(pedido_id))
            self._cancelar_local(pedido, "Pix do autoatendimento não concluído")
        return {"situacao": "cancelado", "senha": pedido["senha"]}

    def reimprimir(self, pedido_id: int) -> dict:
        if type(pedido_id) is not int or pedido_id <= 0:
            raise ErroNegocio("Pedido não encontrado.")
        pedido = self._ler(pedido_id)
        if pedido is None or pedido["situacao"] == "cancelado":
            raise ErroNegocio("Pedido não encontrado.")
        texto = pedido["ticket"] or self._montar_texto(pedido, reimpressao=False)
        if not texto.startswith("REIMPRESSAO"):
            texto = "REIMPRESSAO\n" + texto
        resultado = enviar(self.banco, texto, pedido["venda_id"], enviador=self.enviador)
        self._marcar_impresso(pedido["id"], resultado["impresso"])
        return {**self._publico(pedido), "impresso": resultado["impresso"], "aviso": resultado["aviso"]}

    def varrer_pix(self) -> None:
        """Pix esquecido na mesa: se o banco já aprovou, fecha a venda; se passou da validade, cancela a comanda."""
        minutos = max(1, self.banco.cfg_int("pix_expira_min", 15))
        corte = (fmt.agora_dt() - timedelta(minutes=minutos)).strftime("%Y-%m-%d %H:%M:%S")
        ids = [r["id"] for r in self.banco.todos(
            "SELECT id FROM totem_pedidos WHERE situacao = 'aguardando_pix' AND criado_em < ?", (corte,))]
        for pedido_id in ids:
            pedido = self._ler(pedido_id)
            if pedido is None or pedido["situacao"] != "aguardando_pix" or not pedido["cobranca_id"]:
                continue
            try:
                situacao = self._pix().verificar(pedido["cobranca_id"])
            except ErroNegocio:
                continue
            if situacao == "aprovado":
                self._quitar(pedido)
            elif situacao in ("cancelado", "expirado", "pendente", "erro"):
                try:
                    if situacao == "pendente":
                        atual = self._pix().cancelar(pedido["cobranca_id"])
                        if atual == "aprovado":
                            self._quitar(pedido)
                            continue
                except ErroNegocio:
                    pass
                fresco = self._ler(pedido_id)
                if fresco and fresco["situacao"] == "aguardando_pix":
                    self._cancelar_local(fresco, "Pix do autoatendimento expirou")

    # ---------------------------------------------------------------- passos
    def _concluir_aberto(self, venda_id, comanda, origem, nome, mesa, total) -> dict:
        pedido = self._gravar(venda_id, origem, nome, mesa, "aberto", None)
        return self._imprimir_e_responder(pedido, comanda, total, pago=False)

    def _concluir_pago(self, venda_id, comanda, origem, nome, mesa, total, tipo_id) -> dict:
        pedido = self._gravar(venda_id, origem, nome, mesa, "aberto", None)
        try:
            self._pagar_e_fechar(venda_id, tipo_id, total, None)
        except Exception:
            self._desfazer_se_aberta(venda_id)
            self.banco.executar("UPDATE totem_pedidos SET situacao = 'cancelado' WHERE id = ?", (pedido["id"],))
            raise
        self.banco.executar("UPDATE totem_pedidos SET situacao = 'pago' WHERE id = ?", (pedido["id"],))
        pedido = self._ler(pedido["id"])
        return self._imprimir_e_responder(pedido, comanda, total, pago=True)

    def _iniciar_pix(self, venda_id, comanda, origem, nome, mesa, total) -> dict:
        if not self._pix_disponivel():
            self._desfazer_se_aberta(venda_id)
            raise ErroNegocio("O Pix na tela está desligado. Peça e pague no caixa, ou ligue o Pix em "
                              "Configurações > Integrações.")
        try:
            cobranca = self._pix().iniciar(venda_id, total)
        except Exception:
            self._desfazer_se_aberta(venda_id)
            raise
        pedido = self._gravar(venda_id, origem, nome, mesa, "aguardando_pix", cobranca["id"])
        return {
            "pedido_id": pedido["id"], "senha": pedido["senha"], "comanda": comanda, "segredo": pedido["segredo"],
            "situacao": "aguardando_pix", "valor_cent": total, "nome": nome, "mesa": mesa,
            "copia_cola": cobranca.get("copia_cola") or "", "imagem_base64": cobranca.get("imagem_base64") or "",
        }

    def _quitar(self, pedido: dict) -> dict:
        texto = ""
        with self.trava:
            atual = self._ler(pedido["id"])
            if atual is None or atual["situacao"] == "pago":
                gravado = None if atual is None else atual.get("impresso")
                return {"impresso": True if gravado is None else bool(gravado), "aviso": ""}
            if atual["situacao"] != "aguardando_pix":
                raise ErroNegocio("Este pedido não está aguardando Pix.")
            cobranca = self._pix().obter(atual["cobranca_id"])
            if cobranca["situacao"] != "aprovado":
                return {"impresso": False, "aviso": ""}
            venda = self.caixa.obter(atual["venda_id"])
            if venda["status"] in ABERTAS:
                total = int(self.caixa.recalcular(atual["venda_id"])["total"])
                pago = sum(p["valor_cent"] for p in self.caixa.pagamentos(atual["venda_id"]))
                falta = total - pago
                if falta > 0:
                    if cobranca.get("pagamento_id"):
                        raise ErroNegocio("O Pix foi confirmado, mas o pagamento não fechou a conta. Acerte no caixa.")
                    tipo = forma_pix(self.banco)
                    if not tipo:
                        raise ErroNegocio("O Pix foi confirmado, mas não há forma Pix habilitada no caixa. "
                                          "Lance o pagamento à mão.")
                    pagamento = self.caixa.adicionar_pagamento(atual["venda_id"], tipo, falta)
                    self._pix().vincular(atual["cobranca_id"], pagamento)
                self.caixa.fechar(atual["venda_id"], garcom_id=self.operador_id)
            elif venda["status"] != "fechada":
                raise ErroNegocio("A comanda deste Pix não está mais aberta. Confira no caixa.")
            self.banco.executar("UPDATE totem_pedidos SET situacao = 'pago' WHERE id = ?", (atual["id"],))
            fresco = self._ler(atual["id"])
            texto = self._montar_texto(fresco, reimpressao=False)
            self.banco.executar("UPDATE totem_pedidos SET ticket = ? WHERE id = ?", (texto, fresco["id"]))
        if not texto:
            return {"impresso": True, "aviso": ""}
        resultado = enviar(self.banco, texto, pedido["venda_id"], enviador=self.enviador)
        self._marcar_impresso(pedido["id"], resultado["impresso"])
        return resultado

    def _imprimir_e_responder(self, pedido, comanda, total, pago: bool) -> dict:
        texto = self._montar_texto(pedido, reimpressao=False, pago=pago)
        self.banco.executar("UPDATE totem_pedidos SET ticket = ? WHERE id = ?", (texto, pedido["id"]))
        resultado = enviar(self.banco, texto, pedido["venda_id"], enviador=self.enviador)
        self._marcar_impresso(pedido["id"], resultado["impresso"])
        return {
            "pedido_id": pedido["id"], "senha": pedido["senha"], "comanda": comanda,
            "situacao": "pago" if pago else "aberto", "valor_cent": total, "nome": pedido["nome"],
            "mesa": pedido["mesa"], "impresso": resultado["impresso"], "aviso": resultado["aviso"],
        }

    def _montar_texto(self, pedido, reimpressao: bool, pago: bool | None = None) -> str:
        venda = self.caixa.obter(pedido["venda_id"])
        if pago is None:
            pago = pedido["situacao"] == "pago" or venda["status"] == "fechada"
        return texto_comanda(
            colunas=colunas(self.banco), senha=pedido["senha"], origem=pedido["origem"], nome=pedido["nome"],
            mesa=pedido["mesa"], comanda=int(venda["posicao"] or 0), quando=pedido["criado_em"], pago=pago,
            itens=self._itens(pedido["venda_id"]), reimpressao=reimpressao)

    def _componentes_combo(self, produto_id: int) -> list[dict]:
        """Itens fixos do combo do caixa. Dose (fração de uma garrafa) e ficha só de insumo ficam de fora."""
        produtos = self.caixa.produtos
        comps = produtos.composicao(produto_id)
        if not comps:
            return []
        if len(comps) == 1 and sum(c["quantidade"] for c in comps) < 2:
            return []
        insumos = []
        for parte in comps:
            insumo = produtos.por_id(parte["insumo_id"])
            if insumo is None:
                continue
            insumos.append({"nome": insumo["nome"], "quantidade": parte["quantidade"], "venda": bool(insumo["venda"])})
        if not insumos or not any(item["venda"] for item in insumos):
            return []
        return [{"nome": item["nome"], "quantidade": item["quantidade"]} for item in insumos]

    def _combo_disponivel(self, produto_id: int, componentes: list[dict]) -> bool:
        """Com a venda sem saldo desligada, o combo some do botão quando falta um componente para 1 unidade."""
        if not componentes or self.banco.cfg_bool("permitir_venda_sem_estoque", True):
            return True
        for parte in self.caixa.produtos.composicao(produto_id):
            insumo = self.caixa.produtos.por_id(parte["insumo_id"])
            if insumo and insumo["controla_estoque"] and insumo["qt_atual"] < parte["quantidade"]:
                return False
        return True

    def _conferir_estoque(self, venda_id: int) -> None:
        """A mesma trava do fechamento, antes de cobrar ou mandar para a cozinha."""
        if self.banco.cfg_bool("permitir_venda_sem_estoque", True):
            return
        faltas = self.caixa.estoque._faltas_estoque(self.caixa.estoque._consumos_venda(venda_id))
        if faltas:
            raise ErroEstoqueInsuficiente(faltas)

    def _componentes_impressos(self, produto_id: int, quantidade) -> list[dict]:
        return [{"nome": parte["nome"], "quantidade": fmt.arred_qtd(parte["quantidade"] * float(quantidade))}
                for parte in self._componentes_combo(produto_id)]

    def _marcar_impresso(self, pedido_id: int, impresso: bool) -> None:
        self.banco.executar("UPDATE totem_pedidos SET impresso = ? WHERE id = ?", (1 if impresso else 0, pedido_id))

    def _itens(self, venda_id: int) -> list[dict]:
        saida = []
        for linha in self.banco.todos(
                """SELECT i.produto_id, i.quantidade, i.observacao, i.opcoes_json, pr.nome
                   FROM itens_venda i JOIN produtos_historico pr ON pr.id = i.produto_id
                   WHERE i.venda_id = ? AND i.cancelado = 0 ORDER BY i.id""", (venda_id,)):
            try:
                opcoes = json.loads(linha["opcoes_json"] or "[]")
            except ValueError:
                opcoes = []
            saida.append({
                "quantidade": linha["quantidade"], "nome": linha["nome"],
                "observacao": linha["observacao"] or "",
                "componentes": self._componentes_impressos(linha["produto_id"], linha["quantidade"]),
                "opcoes": [{"nome": o.get("nome") or "", "preco_cent": int(o.get("preco_cent") or 0)}
                           for o in opcoes if isinstance(o, dict)],
            })
        return saida

    def _gravar(self, venda_id, origem, nome, mesa, situacao, cobranca_id) -> dict:
        with self.trava:
            return self._gravar_numero(venda_id, origem, nome, mesa, situacao, cobranca_id)

    def _gravar_numero(self, venda_id, origem, nome, mesa, situacao, cobranca_id) -> dict:
        hoje = fmt.agora()[:10]
        senha = int(self.banco.valor(
            "SELECT COALESCE(MAX(senha), 0) FROM totem_pedidos WHERE substr(criado_em, 1, 10) = ?", (hoje,)) or 0) + 1
        pedido_id = self.banco.inserir("totem_pedidos", {
            "senha": senha, "venda_id": venda_id, "origem": origem, "nome": nome, "mesa": mesa,
            "situacao": situacao, "cobranca_id": cobranca_id, "segredo": secrets.token_urlsafe(24),
            "ticket": "", "criado_em": fmt.agora(), "operador_id": self.operador_id})
        return self._ler(pedido_id)

    def _abrir_comanda(self) -> tuple[int, int]:
        if not self.banco.cfg_bool("usar_mesas", True):
            raise ErroNegocio("Ligue Mesas e comandas para o autoatendimento gravar o pedido.")
        maximo = self.banco.cfg_int("num_comandas", 10000)
        if maximo < 1:
            raise ErroNegocio("As comandas estão desligadas (Configurações > Número de comandas).")
        with self.trava:
            ocupadas = {r["posicao"] for r in self.banco.todos(
                "SELECT posicao FROM vendas WHERE modalidade = 'mesa' AND comanda = 1 "
                "AND status IN ('aberta','conta_enviada')")}
            for numero in range(1, maximo + 1):
                if numero in ocupadas:
                    continue
                try:
                    venda_id, criada = self.caixa.abrir_mesa(numero, comanda=True)
                except sqlite3.IntegrityError:
                    ocupadas.add(numero)
                    continue
                if not criada:
                    # Outro caixa ficou com este número no meio do caminho: não lança o pedido na conta dele.
                    ocupadas.add(numero)
                    continue
                return venda_id, numero
        raise ErroNegocio("Não há comanda livre. Feche uma conta no caixa para liberar um número.")

    def _lancar(self, venda_id: int, itens: list[dict]) -> None:
        for item in itens:
            self.caixa.adicionar_item(
                venda_id, item["produto_id"], item["quantidade"],
                observacao=item["observacao"] or None, opcoes_ids=item["opcoes"] or None)

    def _validar(self, dados: dict, origem: str):
        if not isinstance(dados, dict):
            raise ErroNegocio("Pedido inválido.")
        nome = " ".join(str(dados.get("nome") or "").split())
        if not nome or len(nome) > 40:
            raise ErroNegocio("Informe o nome do cliente (até 40 letras).")
        mesa = " ".join(str(dados.get("mesa") or "").split())
        if len(mesa) > 12 or any(not (c.isalnum() or c == " ") for c in mesa):
            raise ErroNegocio("Informe a mesa só com letras e números, ou deixe em branco.")
        modo = dados.get("modo")
        if origem == "autoatendimento":
            if modo not in _MODOS_PUBLICOS:
                raise ErroNegocio("Escolha pagar no Pix ou pagar depois no caixa.")
        elif modo not in (_MODOS_PUBLICOS | {"pago"}):
            raise ErroNegocio("Escolha pago agora ou pagar depois.")
        itens = dados.get("itens")
        if not isinstance(itens, list) or not itens or len(itens) > 40:
            raise ErroNegocio("Inclua os itens do pedido.")
        limpos = [self._item(item) for item in itens]
        tipo_id = dados.get("tipo_pagamento_id")
        if modo == "pago":
            if type(tipo_id) is not int or tipo_id <= 0:
                raise ErroNegocio("Escolha a forma de pagamento.")
        else:
            tipo_id = None
        return nome, mesa, modo, limpos, tipo_id

    def _item(self, item) -> dict:
        if not isinstance(item, dict):
            raise ErroNegocio("Item inválido.")
        produto_id = item.get("produto_id")
        if type(produto_id) is not int or produto_id <= 0:
            raise ErroNegocio("Produto inválido.")
        if not self.banco.um(
                "SELECT id FROM produtos WHERE id = ? AND ativo = 1 AND venda = 1 AND mostrar_no_cardapio = 1",
                (produto_id,)):
            raise ErroNegocio("Um item saiu do cardápio. Atualize a página e monte o pedido de novo.")
        quantidade = item.get("quantidade", 1)
        if isinstance(quantidade, bool) or not isinstance(quantidade, (int, float)):
            raise ErroNegocio("Quantidade inválida.")
        observacao = " ".join(str(item.get("observacao") or "").split())[:80]
        opcoes = item.get("opcoes") or []
        if not isinstance(opcoes, list) or len(opcoes) > 30 or any(
                not isinstance(opcao, str) or len(opcao) > 40 for opcao in opcoes):
            raise ErroNegocio("Adicional inválido.")
        return {"produto_id": produto_id, "quantidade": quantidade, "observacao": observacao, "opcoes": opcoes}

    def _escolheu_pix(self, tipo_id) -> bool:
        return bool(tipo_id) and tipo_id == forma_pix(self.banco) and self._pix_disponivel()

    def _pix_disponivel(self) -> bool:
        pix = self._pix()
        return pix.ligado() and bool((self.banco.cfg("pix_mp_token") or "").strip()) and forma_pix(self.banco) is not None

    def _pix(self) -> PixController:
        return PixController(self.banco, self.operador_id, self.provedor)

    def _pagar_e_fechar(self, venda_id, tipo_id, total, cobranca_id) -> None:
        pagamento = self.caixa.adicionar_pagamento(venda_id, tipo_id, total)
        if cobranca_id:
            self._pix().vincular(cobranca_id, pagamento)
        self.caixa.fechar(venda_id, garcom_id=self.operador_id)

    def _cancelar_local(self, pedido: dict, motivo: str) -> None:
        self._desfazer_se_aberta(pedido["venda_id"], motivo)
        self.banco.executar(
            "UPDATE totem_pedidos SET situacao = 'cancelado' WHERE id = ? AND situacao = 'aguardando_pix'",
            (pedido["id"],))

    def _desfazer_se_aberta(self, venda_id, motivo: str = "Pedido do autoatendimento desfeito") -> None:
        if not venda_id:
            return
        venda = self.banco.um("SELECT status FROM vendas WHERE id = ?", (venda_id,))
        if venda is None or venda["status"] not in ABERTAS:
            return
        try:
            self.caixa.cancelar_venda(venda_id, motivo)
        except ErroNegocio:
            pass

    def _exigir(self, pedido_id: int, segredo: str) -> dict:
        if type(pedido_id) is not int or pedido_id <= 0:
            raise ErroNegocio("Pedido não encontrado.")
        pedido = self._ler(pedido_id)
        if pedido is None or not _mesmo(pedido["segredo"], segredo):
            raise ErroNegocio("Pedido não encontrado.")
        return pedido

    def _ler(self, pedido_id: int) -> dict | None:
        linha = self.banco.um(
            """SELECT t.*, v.posicao AS comanda, v.status AS venda_status, v.total_cent, v.cupom
               FROM totem_pedidos t JOIN vendas v ON v.id = t.venda_id WHERE t.id = ?""", (pedido_id,))
        return dict(linha) if linha else None

    def _publico(self, pedido: dict) -> dict:
        return self._resumo(pedido, incluir_total=True)

    def _resumo(self, pedido: dict, incluir_total: bool) -> dict:
        saida = {
            "pedido_id": pedido["id"], "senha": pedido["senha"], "comanda": pedido.get("comanda"),
            "nome": pedido["nome"], "mesa": pedido["mesa"], "situacao": pedido["situacao"],
            "origem": pedido["origem"], "criado_em": pedido["criado_em"],
            "venda_status": pedido.get("venda_status"), "cupom": pedido.get("cupom"),
            "impresso": None if pedido.get("impresso") is None else bool(pedido.get("impresso")),
        }
        if incluir_total:
            saida["total_cent"] = int(pedido.get("total_cent") or 0)
        return saida

    @staticmethod
    def _mensagem(origem: str, mesa: str) -> str:
        texto = "Totem autoatendimento" if origem == "autoatendimento" else "Totem atendente"
        if mesa:
            texto += f" · Mesa {mesa}"
        return texto
