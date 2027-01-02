"""Vendas do caixa (manual do Caixa): balcão, mesas, itens, desconto, serviço,
pagamentos, troco/vale, fechamento e cancelamento.

Regras principais:
  * Toda venda pertence a um turno aberto e recebe o nº do cupom ao fechar/cancelar.
  * O estoque só é baixado quando a venda é FECHADA (e estornado se o cupom for cancelado).
  * Desconto incide só sobre os produtos; o serviço (só em mesa) não sofre desconto.
  * Troco sai das formas que permitem troco; excedente em forma que 'emite vale' vira contra-vale.
"""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from uuid import uuid4

from src.controllers import notificacoes, ficha_sangria
from src.controllers.caixa_divisao import DivisaoContaMixin
from src.controllers.config_controller import codigo_especial
from src.controllers.estoque_controller import EstoqueController
from src.controllers.produto_controller import ProdutoController
from src.controllers.turno_controller import TurnoController, proximo_cupom
from src.controllers.conferencia_turno import registrar_transferencia
from src.core import formatacao as fmt
from src.core.posicao import interpretar as interpretar_posicao
from src.core.posicao import nome as nome_posicao
from src.core.posicao import padrao_valido
from src.core.posicao import rotulo as rotulo_posicao
from src.core.erros import ErroEstoqueInsuficiente, ErroNegocio

ABERTAS = ("aberta", "conta_enviada")
# O que pertence à conta e vai junto quando ela é somada a outra. Tabela nova ligada à venda entra aqui.
DA_CONTA = ("itens_venda", "pagamentos_venda", "repiques", "pix_cobrancas", "totem_pedidos", "pedidos_mesa_importados",
            "quartos_vendas")
NUM_COMANDAS_PADRAO = 10000
LIMITE_PARTES_DIVISAO = 30   # dividir a conta entre mais que isso é quase certo erro de digitação
# Teto de quantidade por item (config qtd_maxima_item; 0 = sem limite): barra o código de barras bipado
# no campo Quantidade, que viraria uma venda de bilhões.
QTD_MAXIMA_ITEM = 99_999


# A venda que está com um celular ou esperando na fila dele não é a do balcão (src/movel/).
_FORA_DO_CELULAR = "AND id NOT IN (SELECT venda_id FROM movel_vendas WHERE situacao IN ('aguardando_pix','no_caixa')) "


class CaixaController(DivisaoContaMixin):
    def __init__(self, banco, operador_id: int | None = None):
        self.banco = banco
        self.operador_id = operador_id
        self.turnos = TurnoController(banco)
        self.estoque = EstoqueController(banco, operador_id)
        self.produtos = ProdutoController(banco)

    # ============================================================ consulta
    def obter(self, venda_id: int) -> dict:
        r = self.banco.um("SELECT * FROM vendas WHERE id = ?", (venda_id,))
        if r is None:
            raise ErroNegocio("Venda não encontrada.")
        return dict(r)

    def itens(self, venda_id: int, cancelados: bool = False) -> list[dict]:
        sql = """SELECT i.*, p.codigo, p.nome, u.abreviatura AS unidade, s.rodizio_incluso,
                        pv.preco_gelada_cent, pv.atacado_qtd, pv.atacado_gelada_qtd
                 FROM itens_venda i JOIN produtos_historico p ON p.id = i.produto_id
                 LEFT JOIN produtos pv ON pv.id = i.produto_id
                 JOIN unidades u ON u.id = p.unidade_id JOIN subgrupos s ON s.id = p.subgrupo_id
                 WHERE i.venda_id = ?"""
        if not cancelados:
            sql += " AND i.cancelado = 0"
        linhas = [dict(r) for r in self.banco.todos(sql + " ORDER BY i.id", (venda_id,))]
        # As partes de todos os itens numa consulta só (antes era uma por item: numa comanda de 100 itens, 100 idas ao
        # banco a cada lançamento; no caixa adicional, cada ida é uma volta pela rede).
        partes: dict[int, list[str]] = {}
        if linhas:
            for r in self.banco.todos(
                    "SELECT x.item_id, p.nome FROM itens_venda_partes x JOIN produtos_historico p ON p.id = x.produto_id "
                    "WHERE x.item_id IN (SELECT id FROM itens_venda WHERE venda_id = ?) ORDER BY x.id", (venda_id,)):
                partes.setdefault(int(r[0]), []).append(r[1])
        for ln in linhas:
            ln["opcoes"] = json.loads(ln.get("opcoes_json") or "[]")
            if ln["opcoes"]:
                ln["nome"] += " (" + ", ".join(o["nome"] for o in ln["opcoes"]) + ")"
            ln["partes_nomes"] = partes.get(int(ln["id"]), [])
        return linhas

    def pagamentos(self, venda_id: int) -> list[dict]:
        return [dict(r) for r in self.banco.todos(
            """SELECT p.*, t.tipo, t.permite_troco, t.emite_vale, t.na_gaveta, t.acrescimo_cent FROM pagamentos_venda p
               JOIN tipos_pagamento t ON t.id = p.tipo_pagamento_id WHERE p.venda_id = ? ORDER BY p.id""",
            (venda_id,))]

    def formas_pagamento(self) -> list[dict]:
        return [dict(r) for r in self.banco.todos(
            "SELECT * FROM tipos_pagamento WHERE ativo = 1 AND caixa = 1 ORDER BY ordem, tipo")]

    def _aberta(self, venda_id: int) -> dict:
        v = self.obter(venda_id)
        if v["status"] not in ABERTAS:
            raise ErroNegocio("Esta venda já foi encerrada.")
        return v

    # ============================================================ abertura
    def _nova(self, modalidade: str, posicao: int = 0, **extra) -> int:
        turno = self.turnos.exigir_aberto()
        agora = fmt.agora()
        dados = {"uuid": str(uuid4()), "turno_id": None, "terminal": turno["terminal"],
                 "operador_id": self.operador_id, "modalidade": modalidade, "posicao": posicao,
                 "aberta_em": agora, "ultimo_lancamento_em": agora}
        dados.update(extra)
        return self.banco.inserir("vendas", dados)

    def balcao_aberto(self) -> dict | None:
        """A venda de balcão em andamento NESTE caixa, se houver (a que ele retoma após uma queda de energia). Com
        vários caixas na loja, cada um tem a sua: o caixa 2 não pega a venda que o caixa 1 está lançando."""
        guardadas = [e["id"] for e in self._espera()]
        fora = f"AND id NOT IN ({','.join('?' * len(guardadas))}) " if guardadas else ""
        r = self.banco.um(
            "SELECT * FROM vendas WHERE modalidade = 'balcao' AND status = 'aberta' AND terminal = ? " + fora + _FORA_DO_CELULAR +
            "ORDER BY id DESC LIMIT 1", (self.turnos.terminal, *guardadas))
        return dict(r) if r else None

    # ---- venda em espera (balcão): continua aberta no banco, com o estoque reservado; só sai da frente do operador
    LIMITE_ESPERA = 5

    def _chave_espera(self) -> str:
        return f"caixa_espera_{self.turnos.terminal}"

    def _espera(self) -> list[dict]:
        try:
            dados = json.loads(self.banco.cfg(self._chave_espera()) or "[]")
        except ValueError:
            return []
        return [e for e in dados if isinstance(e, dict) and type(e.get("id")) is int] if isinstance(dados, list) else []

    def em_espera(self) -> list[dict]:
        """As vendas guardadas neste caixa, da mais antiga para a mais nova: {id, em, total_cent, resumo}."""
        saida = []
        for e in self._espera():
            v = self.banco.um("SELECT id, total_cent FROM vendas WHERE id = ? AND status = 'aberta' "
                              "AND modalidade = 'balcao'", (e["id"],))
            if v is None:
                continue
            nomes = [i["nome"] for i in self.itens(e["id"])]
            saida.append({"id": e["id"], "em": str(e.get("em") or ""), "total_cent": int(v["total_cent"]),
                          "resumo": (nomes[0] if nomes else "sem itens") + (f" +{len(nomes) - 1}" if len(nomes) > 1 else "")})
        return saida

    def do_celular(self) -> list[dict]:
        """O que os celulares mandaram receber aqui, do mais antigo para o mais novo. O Pix que passou da hora sem resposta do
        banco entra também: sem internet, só o caixa pode resolver."""
        corte = (fmt.agora_dt() - timedelta(minutes=max(1, self.banco.cfg_int("pix_expira_min", 15)))).strftime("%Y-%m-%d %H:%M:%S")
        saida = []
        for r in self.banco.todos(
                """SELECT m.venda_id, m.cliente, m.criado_em, m.situacao, v.total_cent, o.nome AS operador FROM movel_vendas m
                   JOIN vendas v ON v.id = m.venda_id LEFT JOIN operadores o ON o.id = m.operador_id
                   WHERE v.status = 'aberta' AND (m.situacao = 'no_caixa' OR (m.situacao = 'aguardando_pix' AND m.criado_em < ?))
                   ORDER BY m.id""", (corte,)):
            nomes = [i["nome"] for i in self.itens(r["venda_id"])]
            quem = " · ".join(x for x in (r["operador"], r["cliente"]) if x)
            saida.append({"id": r["venda_id"], "em": r["criado_em"], "total_cent": int(r["total_cent"]), "quem": quem,
                          "pix_sem_resposta": r["situacao"] == "aguardando_pix",
                          "resumo": f"{quem}: " + (nomes[0] if nomes else "sem itens")
                                    + (f" +{len(nomes) - 1}" if len(nomes) > 1 else "")
                                    + (" · PIX SEM RESPOSTA, confira no banco" if r["situacao"] == "aguardando_pix" else "")})
        return saida

    def por_em_espera(self, venda_id: int) -> None:
        with self.banco.transacao():
            v = self._aberta(venda_id)
            if v["modalidade"] != "balcao" or v["terminal"] != self.turnos.terminal:
                raise ErroNegocio("Só a venda de balcão deste caixa fica em espera.")
            if not self.itens(venda_id):
                raise ErroNegocio("Lance ao menos um item antes de deixar a venda em espera.")
            if self.pagamentos(venda_id):
                raise ErroNegocio("Esta venda já tem pagamento. Termine de receber ou remova o pagamento antes.")
            guardadas = [{"id": e["id"], "em": e["em"]} for e in self.em_espera() if e["id"] != venda_id]
            if len(guardadas) >= self.LIMITE_ESPERA:
                raise ErroNegocio(f"Já há {self.LIMITE_ESPERA} vendas em espera. Retome ou cancele uma antes.")
            guardadas.append({"id": venda_id, "em": fmt.agora()})
            self.banco.cfg_set(self._chave_espera(), json.dumps(guardadas))

    def retomar_da_espera(self, venda_id: int) -> int:
        with self.banco.transacao():
            self._aberta(venda_id)
            restantes = [e for e in self._espera() if e["id"] != venda_id]
            self.banco.cfg_set(self._chave_espera(), json.dumps(restantes))
            self.banco.executar("UPDATE movel_vendas SET situacao = 'assumida' WHERE venda_id = ? "
                                "AND situacao IN ('no_caixa','aguardando_pix')", (venda_id,))
        return venda_id

    def abrir_balcao(self) -> int:
        """Retoma a venda de balcão em andamento (ex.: após queda de energia) ou abre outra."""
        self.turnos.exigir_aberto()
        r = self.balcao_aberto()
        return r["id"] if r else self._nova("balcao")

    def abrir_caderneta(self, cliente_id: int) -> int:
        """Venda a prazo ou recebimento de dívida do cliente (a mesma tela serve aos dois:
        com itens é débito, sem itens é crédito). Reaproveita a que estiver aberta."""
        self.turnos.exigir_aberto()
        c = self.banco.um("SELECT ativo FROM clientes WHERE id = ?", (cliente_id,))
        if c is None or not c["ativo"]:
            raise ErroNegocio("Cliente inativo ou inexistente.")
        r = self.banco.valor(
            "SELECT id FROM vendas WHERE modalidade = 'caderneta' AND cliente_id = ? AND status = 'aberta'",
            (cliente_id,))
        return r or self._nova("caderneta", cliente_id=cliente_id)

    # ------------------------------------------------------- notação das posições
    def padrao_posicao(self) -> str:
        """'comanda': o número sem letra é a comanda e a mesa é M5. 'mesa': o número sem letra é a mesa e a comanda é C2."""
        return padrao_valido(self.banco.cfg("posicao_padrao", "comanda"))

    def ler_posicao(self, texto) -> tuple[bool, int]:
        """O que o operador digitou ('123', 'M5', 'C2') como (comanda, número), na notação da loja. 0 é o balcão."""
        return interpretar_posicao(texto, self.padrao_posicao())

    def rotular_posicao(self, comanda, posicao) -> str:
        """Como a posição aparece nas telas e listas: na mesma notação em que se digita."""
        return rotulo_posicao(comanda, posicao, self.padrao_posicao())

    def validar_mesa(self, posicao: int, comanda: bool = False) -> None:
        if comanda:
            maximo = self.banco.cfg_int("num_comandas", NUM_COMANDAS_PADRAO)
            if maximo < 1:
                raise ErroNegocio("As comandas estão desligadas (Configurações > Número de comandas).")
            if not 1 <= posicao <= maximo:
                raise ErroNegocio(f"Comanda inválida. Use de 1 a {maximo}.")
            return
        maximo = self.banco.cfg_int("num_mesas", 50)
        if not 1 <= posicao <= maximo:
            raise ErroNegocio(f"Mesa inválida. Use de 1 a {maximo}.")

    def abrir_mesa(self, posicao: int, pessoas: int = 0, comanda: bool = False) -> tuple[int, bool]:
        """Chama a mesa (ou comanda) se já estiver aberta; senão abre. Retorna (venda_id, criada)."""
        if not self.banco.cfg_bool("usar_mesas", True):
            raise ErroNegocio("Este caixa vende só no balcão: mesas e comandas estão desligadas (Configurações > Módulos).")
        self.validar_mesa(posicao, comanda)
        r = self.banco.valor(
            "SELECT id FROM vendas WHERE modalidade = 'mesa' AND comanda = ? AND posicao = ? "
            "AND status IN ('aberta','conta_enviada')", (int(comanda), posicao))
        if r:
            return r, False
        return self._nova("mesa", posicao, pessoas=max(pessoas, 0), comanda=int(comanda)), True

    def mesas(self) -> list[dict]:
        """Mesas e comandas abertas (mesas primeiro). `rotulo` é o que a tela mostra, na notação da loja: '123' e 'M5'
        (ou '5' e 'C2', se o número sem letra for a mesa)."""
        limite = self.banco.cfg_int("tempo_inatividade_min", 30)
        padrao = self.padrao_posicao()
        linhas = [dict(r) for r in self.banco.todos(
            """SELECT v.*, (SELECT COUNT(*) FROM itens_venda i WHERE i.venda_id = v.id AND i.cancelado = 0) AS n_itens
               FROM vendas v WHERE modalidade = 'mesa' AND status IN ('aberta','conta_enviada')
               ORDER BY comanda, posicao""")]
        for m in linhas:
            m["rotulo"] = rotulo_posicao(m["comanda"], m["posicao"], padrao)
            m["minutos_parada"] = fmt.minutos_entre(m["ultimo_lancamento_em"] or m["aberta_em"])
            m["inativa"] = bool(limite > 0 and m["status"] == "aberta" and m["minutos_parada"] >= limite)
        return linhas

    def situacao_posicao(self, comanda: bool, numero: int) -> dict:
        """A consulta da saída da casa: o que se sabe de uma mesa ou comanda agora. A venda mais recente daquele número manda
        (a comanda de papel é reutilizada a noite toda): 'aberta' (consumo a pagar), 'paga' (com o cupom e a hora), 'cancelada',
        'vazia' (aberta, sem consumo) ou 'sem_registro'."""
        v = self.banco.um("SELECT * FROM vendas WHERE modalidade = 'mesa' AND comanda = ? AND posicao = ? ORDER BY id DESC LIMIT 1",
                          (int(comanda), numero))
        if v is None:
            return {"situacao": "sem_registro"}
        if v["status"] in ("aberta", "conta_enviada"):
            itens = self.banco.valor("SELECT COUNT(*) FROM itens_venda WHERE venda_id = ? AND cancelado = 0", (v["id"],), 0)
            if not itens:
                return {"situacao": "vazia"}
            return {"situacao": "aberta", "total_cent": v["total_cent"], "itens": itens, "quando": v["aberta_em"],
                    "conta_enviada": v["status"] == "conta_enviada"}
        if v["status"] == "fechada":
            return {"situacao": "paga", "total_cent": v["total_cent"], "cupom": v["cupom"], "quando": v["fechada_em"]}
        return {"situacao": "cancelada", "total_cent": v["total_cent"], "quando": v["fechada_em"] or v["aberta_em"]}

    # ------------------------------------------------- saída sem consumo (1002)
    def codigo_saida(self) -> str:
        """O código que, digitado na comanda, libera a saída de quem não consumiu (configuração `codigo_saida`, 1002; vazio ou
        portaria desligada: nenhum)."""
        return codigo_especial(self.banco, "codigo_saida")

    def eh_codigo_saida(self, texto) -> bool:
        cod, t = self.codigo_saida(), ("" if texto is None else str(texto)).strip()
        if not cod or not t:
            return False
        if cod.isdigit() and t.isdigit():
            return int(cod) == int(t)
        return cod.lower() == t.lower()

    def liberar_saida(self, comanda: bool, numero: int) -> dict:
        """Libera a saída do cliente cuja comanda (ou mesa) não consumiu nada: fecha a posição vazia e registra a saída no
        turno (aparece no fechamento). Com consumo ou pagamento lançado, recusa: a conta precisa ser fechada."""
        self.validar_mesa(numero, comanda)
        turno = self.turnos.exigir_aberto()
        nome = nome_posicao(comanda, numero)
        v = self.banco.um("SELECT * FROM vendas WHERE modalidade = 'mesa' AND comanda = ? AND posicao = ? "
                          "AND status IN ('aberta','conta_enviada')", (int(comanda), numero))
        with self.banco.transacao():
            if v is not None:
                if self.itens(v["id"]):
                    a_pagar = self.recalcular(v["id"])["total"]                # com o serviço: o que o cliente deve
                    raise ErroNegocio(f"A {nome.lower()} tem consumo de {fmt.fmt_brl(a_pagar)}: feche a conta antes de "
                                      "liberar a saída.")
                if self.pagamentos(v["id"]):
                    raise ErroNegocio(f"A {nome.lower()} tem pagamento lançado: feche ou cancele a conta antes de liberar a saída.")
                self.cancelar_venda(v["id"], "saída liberada sem consumo")
            quando = fmt.agora()
            rotulo = self.rotular_posicao(comanda, numero)
            # Nº do ticket de saída: sequência própria, guardada na configuração (a limpeza do movimento não a reinicia).
            ticket = self.banco.cfg_int("ultimo_ticket_saida", 0) + 1
            self.banco.cfg_set("ultimo_ticket_saida", str(ticket))
            self.banco.log("saida_liberada", json.dumps({"turno_id": turno["id"], "comanda": int(comanda), "posicao": numero,
                                                         "rotulo": rotulo, "ticket": ticket}), self.operador_id)
        return {"nome": nome, "rotulo": rotulo, "quando": quando, "turno": turno["numero"], "comanda": bool(comanda),
                "numero": numero, "ticket": ticket}

    def saidas_liberadas(self, turno_id: int) -> list[dict]:
        """As saídas sem consumo liberadas no turno, com a hora e quem liberou."""
        return [dict(r) for r in self.banco.todos(
            """SELECT l.quando, json_extract(l.detalhe, '$.rotulo') AS rotulo, o.nome AS operador FROM log_eventos l
               LEFT JOIN operadores o ON o.id = l.operador_id
               WHERE l.evento = 'saida_liberada' AND json_extract(l.detalhe, '$.turno_id') = ? ORDER BY l.id""", (turno_id,))]

    APELIDO_MAXIMO = 24

    def definir_apelido(self, venda_id: int, texto: str | None) -> str:
        """Dá um nome à mesa ou comanda aberta ("Carlos", "Aniversário"), para achá-la no painel sem decorar o número. Texto vazio
        tira o nome. Só mesas e comandas têm nome: o balcão, a caderneta e a entrega já se identificam sozinhos."""
        v = self._aberta(venda_id)
        if v["modalidade"] != "mesa":
            raise ErroNegocio("Só mesas e comandas podem ter nome.")
        apelido = " ".join((texto or "").split())
        if len(apelido) > self.APELIDO_MAXIMO:
            raise ErroNegocio(f"O nome vai até {self.APELIDO_MAXIMO} letras.")
        self.banco.executar("UPDATE vendas SET apelido = ? WHERE id = ?", (apelido or None, venda_id))
        self.banco.log("apelido", f"venda {venda_id}: {apelido or '(sem nome)'}", self.operador_id)
        return apelido

    def definir_pessoas(self, venda_id: int, pessoas: int) -> None:
        self._aberta(venda_id)
        self.banco.executar("UPDATE vendas SET pessoas = ? WHERE id = ?", (max(int(pessoas), 0), venda_id))

    # ============================================================== itens
    def adicionar_item(self, venda_id: int, produto_id: int, quantidade: float, observacao: str | None = None,
                       partes: list[int] | None = None, *, temperatura: str = "natural",
                       quantidade_cascos: int = 0, confirmar_entrega_ficha: bool = False,
                       cascos_emprestados: int = 0, garota_quarto: int | None = None,
                       quarto_pedido: int | None = None, opcoes_ids: list[str] | None = None) -> int:
        v = self._aberta(venda_id)
        self._conferir_fechamento_do_horario(v)
        p = self.produtos.por_id(produto_id)
        if p is None or not p["ativo"]:
            raise ErroNegocio("Produto não encontrado.")
        if not p["venda"]:
            raise ErroNegocio(f"'{p['nome']}' não está liberado para venda.")
        from src.controllers.opcoes_produto_controller import OpcoesProdutoController
        escolhas = OpcoesProdutoController(self.banco).selecionar(produto_id, opcoes_ids)
        adicionais = sum(o["preco_cent"] for o in escolhas)
        ficha_credito = ficha_sangria.eh_ficha(self.banco, p)
        if ficha_credito and escolhas:
            raise ErroNegocio("Ficha em dinheiro não admite adicionais.")
        if ficha_credito and not confirmar_entrega_ficha:
            raise ErroNegocio("Confirme a entrega física do dinheiro para lançar esta ficha.")
        if ficha_credito and (v["modalidade"] != "mesa" or not v["comanda"]):
            raise ErroNegocio("Ficha com sangria só pode ser lançada em comanda.")
        if ficha_credito and (partes or temperatura != "natural" or quantidade_cascos):
            raise ErroNegocio("Ficha não admite montagem, cascos nem preço gelado.")
        if temperatura not in ("natural", "gelada"):
            raise ErroNegocio("Temperatura inválida: escolha natural ou gelada.")
        if temperatura == "gelada" and (not p["preco_gelada_cent"] or partes):
            raise ErroNegocio("Este produto não tem preço gelado disponível para este lançamento.")
        try:
            quantidade = fmt.validar_qtd(quantidade)
        except ValueError as exc:
            raise ErroNegocio(str(exc).capitalize() + ".") from None
        if quantidade <= 0:
            raise ErroNegocio("Informe uma quantidade maior que zero.")
        maximo = self.banco.cfg_int("qtd_maxima_item", QTD_MAXIMA_ITEM)
        if 0 < maximo < quantidade:
            raise ErroNegocio(f"Quantidade acima do limite de {maximo} por item. "
                              "Confira se um código de barras não foi digitado no campo Quantidade.")
        if not p["aceita_decimal"] and quantidade != int(quantidade):
            raise ErroNegocio(f"'{p['nome']}' não aceita quantidade fracionada.")
        if (isinstance(quantidade_cascos, bool) or not isinstance(quantidade_cascos, int)
                or not 0 <= quantidade_cascos <= quantidade):
            raise ErroNegocio("Informe uma quantidade inteira de cascos entre zero e a quantidade de bebidas.")
        if quantidade_cascos:
            casco = self.produtos.por_id(p["casco_produto_id"]) if p["casco_produto_id"] else None
            if (casco is None or not casco["ativo"] or not casco["venda"]
                    or casco["id"] == produto_id or casco["casco_produto_id"] or partes):
                raise ErroNegocio("Cadastre um casco válido e disponível para venda neste produto.")
        if v["modalidade"] == "caderneta" and v["cliente_id"] is None:
            raise ErroNegocio("Selecione o cliente da caderneta antes de lançar itens.")
        if isinstance(cascos_emprestados, bool) or not isinstance(cascos_emprestados, int) or cascos_emprestados < 0:
            raise ErroNegocio("Informe uma quantidade inteira de cascos levados sem devolver.")
        if cascos_emprestados:
            if not p["casco_produto_id"] or partes:
                raise ErroNegocio("Só bebida retornável (com casco cadastrado) anota casco emprestado.")
            if not v["cliente_id"]:
                raise ErroNegocio("Para anotar casco emprestado, a venda precisa ter o cliente (caderneta ou entrega).")
            if cascos_emprestados > int(quantidade) - quantidade_cascos:
                raise ErroNegocio("Os cascos emprestados não podem passar das garrafas sem casco cobrado.")
        if (garota_quarto is None and v.get("garota_quarto") and self._quartos().pela_comanda()
                and self._quartos().eh_produto_quarto(produto_id)):
            garota_quarto = v["garota_quarto"]           # show lançado depois do número dela: já é dela
            quarto_pedido = quarto_pedido if quarto_pedido is not None else v.get("quarto_pedido")
        if garota_quarto is not None or quarto_pedido is not None:
            if escolhas:
                raise ErroNegocio("Lançamento de quarto não admite adicionais comerciais.")
            self._validar_quarto_lancado(p, quantidade, garota_quarto, quarto_pedido)
        self._conferir_limite_comanda(v)

        quando = fmt.agora_dt()
        agora = quando.strftime("%Y-%m-%d %H:%M:%S")
        if partes:
            qtd_partes = len(partes)
            if qtd_partes > p["partes"]:
                raise ErroNegocio(f"'{p['nome']}' pode ser dividido em no máximo {p['partes']} partes.")
            componentes = []
            for pid in partes:
                c = self.produtos.por_id(pid)
                if c is None or not c["ativo"]:
                    raise ErroNegocio("Produto de montagem não encontrado.")
                if not (c["compoe"] if p["composto"] else c["montagem"]):
                    raise ErroNegocio(f"'{c['nome']}' não pode compor '{p['nome']}'.")
                componentes.append(c)
            preco = self.produtos.preco_partes(p, componentes)
            base = {"tipo": "partes", "preco_cent": preco, "avaliado_em": agora,
                    "criterio": "composto" if p["composto"] else "maior" if p["maior"] else "média"}
        else:
            componentes = []
            bandeira = self.produtos.bandeira2()           # preço da noite ligado pelo dono
            if temperatura == "gelada":                # promoção da gelada nas mesmas janelas da natural
                base = self.produtos.regra_preco_gelada(p, quando, bandeira=bandeira)
                preco = base["preco_cent"]
            else:
                preco = self.produtos.preco_vigente(p, quando)
                base = self.produtos.regra_preco_vigente(p, quando, bandeira=bandeira)
        if preco <= 0:
            raise ErroNegocio(f"'{p['nome']}' está sem preço de venda. Defina o preço no cadastro antes de vender.")

        retrato = {"versao": 1, "tipo": base["tipo"], "temperatura": temperatura,
                   "preco_base_cent": preco, "preco_unit_cent": preco, "base": base,
                   "minimo_qtd": None, "preco_faixa_cent": None, "faixa_atingida": False,
                   "quantidade_grupo": quantidade, "tem_preco_gelada": bool(p["preco_gelada_cent"]),
                   "aplicado_em": agora, "leituras": [{"quantidade": quantidade, "base": base}]}

        observacao = self._observacao_temperatura(observacao, temperatura)

        preco_sem_opcoes = preco
        preco += adicionais
        retrato["preco_unit_cent"] = preco
        total = fmt.mult_cent(preco, quantidade)
        with self.banco.transacao():
            existente = None
            if (v["modalidade"] == "balcao" and not partes and not escolhas and garota_quarto is None
                    and self.banco.cfg_bool("agrupar_itens_balcao", False)
                    and not self.banco.valor("SELECT impressora_remota FROM subgrupos WHERE id = ?", (p["subgrupo_id"],))):
                existente = self.banco.um(
                    """SELECT i.* FROM itens_venda i WHERE i.venda_id = ? AND i.produto_id = ?
                       AND i.cancelado = 0 AND i.temperatura = ? AND i.preco_base_cent = ?
                       AND i.observacao IS ? AND i.operador_id IS ? AND i.cobra_servico = ?
                       AND i.status_preparo = 'pendente' AND i.partes = 1 AND i.opcoes_json = '[]'
                       AND NOT EXISTS (SELECT 1 FROM itens_venda_partes x WHERE x.item_id = i.id)
                       ORDER BY i.id DESC LIMIT 1""",
                    (venda_id, produto_id, temperatura, preco, observacao, self.operador_id, p["cobrar_servico"]))
                if existente and 0 < maximo < fmt.arred_qtd(existente["quantidade"] + quantidade):
                    existente = None
                if existente and self._qtd_paga(existente["id"]) > 0:
                    existente = None        # linha já paga por item não recebe leitura nova: o vínculo não cobre o novo
            if garota_quarto is not None:
                # 113 de novo na mesma conta: mais meia hora na mesma linha (o pagamento já somaria; assim a tela mostra).
                existente = self.banco.um(
                    """SELECT * FROM itens_venda WHERE venda_id = ? AND produto_id = ? AND cancelado = 0
                       AND garota_quarto = ? AND quarto_pedido IS ? ORDER BY id DESC LIMIT 1""",
                    (venda_id, produto_id, garota_quarto, quarto_pedido))
                if existente and (self._qtd_paga(existente["id"]) > 0
                                  or 0 < maximo < fmt.arred_qtd(existente["quantidade"] + quantidade)):
                    existente = None
            if existente:
                item_id = existente["id"]
                nova_qtd = fmt.arred_qtd(existente["quantidade"] + quantidade)
                novo_total = fmt.mult_cent(existente["preco_unit_cent"], nova_qtd)
                self.banco.executar("UPDATE itens_venda SET quantidade = ?, cascos_emprestados = cascos_emprestados + ?, "
                                    "total_cent = ?, comissao_cent = ? WHERE id = ?",
                                    (nova_qtd, cascos_emprestados, novo_total, fmt.pct_de(novo_total, p["comissao_pct"]),
                                     item_id))
                anterior = self.produtos.ler_regra_preco(dict(existente))
                if anterior is None:
                    base_legada = {"tipo": "legado", "preco_cent": existente["preco_base_cent"]}
                    anterior = {**retrato, "tipo": "legado", "base": base_legada,
                                "leituras": [{"quantidade": existente["quantidade"], "base": base_legada}]}
                anterior["leituras"].extend(retrato["leituras"])
                anterior["aplicado_em"] = agora
                self.banco.atualizar("itens_venda", item_id, {
                    "regra_preco_json": json.dumps(anterior, ensure_ascii=False)})
            else:
                item_id = self.banco.inserir("itens_venda", {
                    "venda_id": venda_id, "produto_id": produto_id, "quantidade": quantidade,
                    "preco_unit_cent": preco, "preco_base_cent": None if partes else preco_sem_opcoes,
                    "opcoes_json": json.dumps(escolhas, ensure_ascii=False), "adicionais_cent": adicionais,
                    "regra_preco_json": json.dumps(retrato, ensure_ascii=False),
                    "temperatura": temperatura, "total_cent": total, "cobra_servico": 0 if ficha_credito else p["cobrar_servico"],
                    "observacao": observacao, "comissao_cent": 0 if ficha_credito else fmt.pct_de(total, p["comissao_pct"]),
                    "partes": max(len(componentes), 1), "operador_id": self.operador_id, "criado_em": agora,
                    "cascos_emprestados": cascos_emprestados, "garota_quarto": garota_quarto,
                    "quarto_pedido": quarto_pedido})
            for c in componentes:
                self.banco.inserir("itens_venda_partes", {
                    "item_id": item_id, "produto_id": c["id"], "fracao": 1 / len(componentes)})
            self.banco.executar(
                "UPDATE vendas SET ultimo_lancamento_em = ?, status = 'aberta' WHERE id = ?", (agora, venda_id))
            self._reprecificar_balcao(venda_id)
            if quantidade_cascos:
                self.adicionar_item(venda_id, p["casco_produto_id"], quantidade_cascos)
            self.recalcular(venda_id)
            self._conferir_vinculos(venda_id)
            if v["prepago"]:
                self._conferir_credito(venda_id, v["total_cent"] - v["taxa_cent"])
            if ficha_credito:
                ficha_sangria.registrar_saida(self.banco, self.turnos, item_id, v, total, self.operador_id)
        return item_id

    def _conferir_fechamento_do_horario(self, v: dict) -> None:
        """Fechamento por horário (`TurnoController.fechamento_do_horario`): passada a tolerância, não entra item em venda
        nova. A venda de balcão ou de caderneta que já tem item termina normalmente (o cliente está no caixa); mesa e
        comanda não recebem lançamento até a troca do turno. Receber e fechar conta continuam liberados."""
        situacao = self.turnos.fechamento_do_horario()
        if not situacao or not situacao["travado"]:
            return
        if v["modalidade"] != "mesa" and self.itens(v["id"]):
            return
        raise ErroNegocio(situacao["mensagem"])

    def previa_cascos(self, venda_id: int | None, casco: dict, quantidade: int) -> int:
        """Variação dos itens de casco, incluindo promoção e reprecificação dos já lançados; sem taxas/desconto global."""
        if quantidade == 0:
            return 0
        base = self.produtos.preco_vigente(casco)
        if venda_id is not None and self.obter(venda_id)["modalidade"] != "balcao":
            return fmt.mult_cent(base, quantidade)
        anteriores = self.banco.todos(
            """SELECT i.* FROM itens_venda i WHERE i.venda_id = ? AND i.produto_id = ?
               AND i.cancelado = 0 AND i.temperatura = 'natural' AND i.preco_base_cent IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM itens_venda_partes x WHERE x.item_id = i.id)""",
            (venda_id, casco["id"])) if venda_id is not None else []
        total_qtd = fmt.arred_qtd(quantidade + sum(i["quantidade"] for i in anteriores))
        preco = self.produtos.preco_por_quantidade_adega(casco, base, total_qtd)
        impacto = fmt.mult_cent(preco, quantidade)
        for item in anteriores:
            novo = self.produtos.preco_por_quantidade_adega(casco, item["preco_base_cent"], total_qtd)
            impacto += fmt.mult_cent(novo, item["quantidade"]) - item["total_cent"]
        return impacto

    def _reprecificar_balcao(self, venda_id: int) -> None:
        """Reavalia o mínimo por produto e temperatura sem perder o preço-base de cada leitura."""
        venda = self.obter(venda_id)
        if venda["modalidade"] != "balcao" or venda["status"] not in ABERTAS:
            return
        # Quantidade já paga por item vem na mesma consulta (uma só ida ao banco por reprecificação).
        paga_sql = ("(SELECT COALESCE(SUM(x.quantidade), 0) FROM pagamentos_itens x WHERE x.item_id = i.id)"
                    if self._tem_vinculos() else "0")
        itens = self.banco.todos(
            f"""SELECT i.*, p.atacado_qtd, p.preco_atacado_cent, p.atacado_gelada_qtd,
                      p.preco_atacado_gelada_cent, p.comissao_pct, p.nome AS nome_produto, {paga_sql} AS qtd_paga_item
               FROM itens_venda i JOIN produtos p ON p.id = i.produto_id
               WHERE i.venda_id = ? AND i.cancelado = 0 AND i.preco_base_cent IS NOT NULL
               AND NOT EXISTS (SELECT 1 FROM itens_venda_partes x WHERE x.item_id = i.id)""", (venda_id,))
        quantidades: dict[tuple[int, str], float] = {}
        for i in itens:
            chave = (i["produto_id"], i["temperatura"])
            quantidades[chave] = fmt.arred_qtd(quantidades.get(chave, 0) + i["quantidade"])
        for i in itens:
            retrato = self.produtos.ler_regra_preco(dict(i))
            if (retrato or {}).get("base", {}).get("tipo") == "bandeira2":
                preco = i["preco_base_cent"] + i["adicionais_cent"]      # na bandeira 2 o atacado fica suspenso
            else:
                preco = self.produtos.preco_por_quantidade_adega(
                    i, i["preco_base_cent"], quantidades[(i["produto_id"], i["temperatura"])],
                    i["temperatura"]) + i["adicionais_cent"]
            total = fmt.mult_cent(preco, i["quantidade"])
            if i["qtd_paga_item"] > 0:
                # Linha já paga por item não muda: nem preço (recusa) nem o total exato que foi pago.
                if preco == i["preco_unit_cent"]:
                    continue
                raise ErroNegocio(
                    f"'{i['nome_produto']}' já foi pago na divisão por item e esta mudança alteraria o preço dele "
                    f"(faixa de atacado: {fmt.fmt_brl(i['preco_unit_cent'])} para {fmt.fmt_brl(preco)}). "
                    "Remova o pagamento desse item antes.")
            mudou_preco = preco != i["preco_unit_cent"] or total != i["total_cent"]
            if retrato is not None or mudou_preco:
                # Uma reprecificação de legado prova a faixa atual, não a origem da base antiga.
                retrato = retrato or {
                    "versao": 1, "temperatura": i["temperatura"], "tem_preco_gelada": False,
                    "preco_base_cent": i["preco_base_cent"], "leituras": [],
                    "base": {"tipo": "legado", "preco_cent": i["preco_base_cent"]}}
                gelada = i["temperatura"] == "gelada"
                minimo = i["atacado_gelada_qtd" if gelada else "atacado_qtd"]
                faixa = i["preco_atacado_gelada_cent" if gelada else "preco_atacado_cent"]
                quantidade_grupo = quantidades[(i["produto_id"], i["temperatura"])]
                novos = {"tipo": "atacado" if preco - i["adicionais_cent"] < i["preco_base_cent"] else retrato["base"]["tipo"],
                         "preco_unit_cent": preco, "minimo_qtd": minimo, "preco_faixa_cent": faixa,
                         "quantidade_grupo": quantidade_grupo,
                         "faixa_atingida": minimo > 0 and faixa > 0 and quantidade_grupo >= minimo}
                if mudou_preco or any(retrato.get(c) != valor for c, valor in novos.items()):
                    retrato.update(novos)
                    retrato["aplicado_em"] = fmt.agora()
                    self.banco.atualizar("itens_venda", i["id"], {
                        "regra_preco_json": json.dumps(retrato, ensure_ascii=False)})
            if preco != i["preco_unit_cent"] or total != i["total_cent"]:
                self.banco.executar(
                    "UPDATE itens_venda SET preco_unit_cent = ?, total_cent = ?, comissao_cent = ? WHERE id = ?",
                    (preco, total, fmt.pct_de(total, i["comissao_pct"]), i["id"]))

    # ============================================================ pré-pago
    def recarregar(self, venda_id: int, tipo_pagamento_id: int, valor_cent: int) -> int:
        """Pré-pago: carrega crédito na comanda (ou mesa) do cliente. É um pagamento adiantado marcado como recarga; a partir da
        primeira, a comanda só consome até o crédito, e na saída a sobra volta ao cliente."""
        if not self.banco.cfg_bool("usar_prepago", False):
            raise ErroNegocio("O pré-pago está desligado (Configurações > Módulos).")
        v = self._aberta(venda_id)
        if v["modalidade"] != "mesa":
            raise ErroNegocio("A recarga é feita na comanda (ou mesa) do cliente.")
        with self.banco.transacao():
            pid = self.adicionar_pagamento(venda_id, tipo_pagamento_id, valor_cent)
            self.banco.executar("UPDATE pagamentos_venda SET recarga = 1 WHERE id = ?", (pid,))
            self.banco.executar("UPDATE vendas SET prepago = 1 WHERE id = ?", (venda_id,))
            self.banco.log("recarga", f"{nome_posicao(v['comanda'], v['posicao'])} {fmt.fmt_brl(valor_cent)}", self.operador_id)
        return pid

    def saldo_prepago(self, venda_id: int) -> dict:
        """Crédito carregado, consumo e saldo da comanda. O consumo é a conta sem o complemento da consumação mínima, que não
        trava o lançamento: é acertado na saída, como em qualquer comanda."""
        v = self.obter(venda_id)
        credito = sum(p["valor_cent"] for p in self.pagamentos(venda_id))
        consumo = v["total_cent"] - v["taxa_cent"]
        return {"credito": credito, "consumo": consumo, "saldo": credito - consumo}

    def _conferir_credito(self, venda_id: int, consumo_antes: int) -> None:
        """Comanda pré-paga não consome além do crédito: o lançamento (ou a transferência) que passar dele é desfeito até uma
        nova recarga. Chamado dentro da transação, depois de recalcular."""
        s = self.saldo_prepago(venda_id)
        if s["saldo"] < 0:
            raise ErroNegocio(f"Crédito insuficiente: o saldo é {fmt.fmt_brl(max(s['credito'] - consumo_antes, 0))} e isto "
                              f"custa {fmt.fmt_brl(s['consumo'] - consumo_antes)}. Faça uma recarga antes de lançar.")

    LIMITE_COMANDA_PADRAO = 200

    def _conferir_limite_comanda(self, v: dict) -> None:
        """Limite de consumo da comanda do cliente (Configurações > Mesas e serviço, padrão R$ 200,00; 0 = sem limite): quando o
        consumo chega ao limite, não deixa lançar mais nada até a comanda ser acertada. Vale só para comanda (não para mesa, balcão
        ou caderneta) e na mesma faixa de números da consumação mínima, para deixar de fora as comandas das garotas. Comanda
        pré-paga não usa este limite: quem trava é o crédito carregado."""
        if v["modalidade"] != "mesa" or not v.get("comanda") or v.get("prepago"):
            return
        limite = self.banco.cfg_int("limite_comanda", self.LIMITE_COMANDA_PADRAO) * 100
        if limite <= 0:
            return
        de, ate = self.banco.cfg_int("consumacao_minima_de", 0), self.banco.cfg_int("consumacao_minima_ate", 0)
        if v["posicao"] < de or (ate and v["posicao"] > ate):
            return
        consumo = self.banco.valor("SELECT COALESCE(SUM(total_cent), 0) FROM itens_venda WHERE venda_id = ? AND cancelado = 0",
                                   (v["id"],))
        if consumo >= limite:
            raise ErroNegocio(f"A comanda chegou ao limite de {fmt.fmt_brl(limite)}. "
                              "Não dá para lançar mais: é preciso acertar a comanda.")

    def cancelar_item(self, item_id: int, motivo: str = "", quantidade: float | None = None,
                      devolucao_ficha_confirmada: bool = False) -> int:
        """Cancela o item inteiro ou só parte da quantidade (cancelamento parcial). Devolve o id da linha cancelada.

        Parcial: a linha é cindida (como em `transferir_item`); a original continua ativa com o resto e uma linha nova,
        marcada como cancelada, guarda a quantidade cancelada, o total e a comissão proporcionais (somam exatamente os
        originais). O motivo é obrigatório e fica na auditoria. Só se cancela o que NÃO foi pago: a quantidade já paga
        na divisão por item é protegida, e um cancelamento que deixasse a conta abaixo do que já foi pago por valor é
        recusado (o dinheiro recebido não tem item atribuído, então não dá para saber qual parte ele cobre)."""
        motivo = (motivo or "").strip()
        item = self.banco.um("SELECT * FROM itens_venda WHERE id = ?", (item_id,))
        if item is None or item["cancelado"]:
            raise ErroNegocio("Item não encontrado ou já cancelado.")
        movimento_ficha = ficha_sangria.saida_do_item(self.banco, item_id)
        if movimento_ficha and not devolucao_ficha_confirmada:
            raise ErroNegocio("Esta ficha retirou dinheiro da gaveta. Confirme primeiro a devolução física do valor.")
        parcial = False
        if quantidade is not None:
            try:
                quantidade = fmt.validar_qtd(quantidade)
            except ValueError as exc:
                raise ErroNegocio(str(exc).capitalize() + ".") from None
            if quantidade <= 0:
                raise ErroNegocio("Informe uma quantidade maior que zero para cancelar.")
            if quantidade > item["quantidade"]:
                raise ErroNegocio(f"Quantidade acima da lançada (máximo {fmt.fmt_qtd(item['quantidade'], 3)}).")
            parcial = quantidade < item["quantidade"]
        if parcial and movimento_ficha:
            raise ErroNegocio("Não é permitido cancelar parte de ficha que já retirou dinheiro.")
        if parcial and not motivo:
            raise ErroNegocio("Informe o motivo do cancelamento parcial.")
        if not motivo and self.banco.cfg_bool("exigir_motivo_cancelamento", False):
            raise ErroNegocio("Informe o motivo do cancelamento.")
        if parcial:
            aceita = self.banco.valor("SELECT aceita_decimal FROM produtos WHERE id = ?", (item["produto_id"],), 0)
            if not aceita and quantidade != int(quantidade):
                raise ErroNegocio("Este produto não aceita quantidade fracionada.")
        v = self._aberta(item["venda_id"])
        paga = self._qtd_paga(item_id)
        livre = fmt.arred_qtd(item["quantidade"] - paga)
        cancelar = quantidade if parcial else item["quantidade"]
        if paga > 0 and cancelar > livre:
            if livre <= 0:
                raise ErroNegocio("Este item já foi pago na divisão por item. Remova o pagamento antes de cancelar.")
            raise ErroNegocio(f"Parte deste item já foi paga ({fmt.fmt_qtd(paga, 3)}). Só dá para cancelar até "
                              f"{fmt.fmt_qtd(livre, 3)}, a quantidade ainda não paga.")
        pago_valor = sum(p["valor_cent"] for p in self.pagamentos(v["id"]) if not p["recarga"])
        agora = fmt.agora()
        with self.banco.transacao():
            if movimento_ficha:
                ficha_sangria.registrar_estorno(self.banco, self.turnos, item_id, self.operador_id)
            if parcial:
                resto = fmt.arred_qtd(item["quantidade"] - quantidade)
                total_resto = self._total_resto(item, resto, paga)
                comissao_resto = fmt.arredondar(
                    fmt._dec(item["comissao_cent"]) * fmt._dec(resto) / fmt._dec(item["quantidade"]))
                self.banco.executar("UPDATE itens_venda SET quantidade = ?, total_cent = ?, comissao_cent = ? WHERE id = ?",
                                    (resto, total_resto, comissao_resto, item_id))
                linha = dict(item)
                linha.pop("id")
                linha.update(quantidade=quantidade, total_cent=item["total_cent"] - total_resto,
                             comissao_cent=item["comissao_cent"] - comissao_resto, cancelado=1, cancelado_em=agora)
                cancelado_id = self.banco.inserir("itens_venda", linha)
                for pt in self.banco.todos("SELECT produto_id, fracao FROM itens_venda_partes WHERE item_id = ?", (item_id,)):
                    self.banco.inserir("itens_venda_partes",
                                       {"item_id": cancelado_id, "produto_id": pt["produto_id"], "fracao": pt["fracao"]})
            else:
                cancelado_id = item_id
                self.banco.executar("UPDATE itens_venda SET cancelado = 1, cancelado_em = ? WHERE id = ?", (agora, item_id))
            self._reprecificar_balcao(v["id"])
            calc = self.recalcular(v["id"])
            if calc["total"] < min(v["total_cent"], pago_valor):
                raise ErroNegocio(
                    f"A conta já tem {fmt.fmt_brl(pago_valor)} pago por valor, sem item atribuído. Cancelar isto deixaria a "
                    f"conta em {fmt.fmt_brl(calc['total'])}, abaixo do que já foi pago. Remova o pagamento antes de cancelar.")
            self._conferir_vinculos(v["id"])
            detalhe = f"venda {v['id']} item {cancelado_id}"
            if parcial:
                detalhe += f" (parcial de {item_id}: {fmt.fmt_qtd(quantidade, 3)} de {fmt.fmt_qtd(item['quantidade'], 3)})"
            self.banco.log("item_cancelado", detalhe + (f" motivo: {motivo}"[:200] if motivo else ""), self.operador_id)
            if parcial:
                self.banco.registrar_auditoria(
                    "itens_venda", item_id, "cancelamento_parcial",
                    antes={"quantidade": item["quantidade"], "total_cent": item["total_cent"],
                           "comissao_cent": item["comissao_cent"]},
                    depois={"quantidade": resto, "total_cent": total_resto, "comissao_cent": comissao_resto,
                            "linha_cancelada_id": cancelado_id, "quantidade_cancelada": quantidade,
                            "valor_cancelado_cent": item["total_cent"] - total_resto, "venda_id": v["id"],
                            "motivo": motivo},
                    operador_id=self.operador_id)
        notificacoes.avisar(self.banco, "item", "item_cancelado", cancelado_id, motivo, self.operador_id)
        return cancelado_id

    def alterar_quantidade(self, item_id: int, nova: float, motivo: str = "") -> int:
        """Muda a quantidade de uma linha da conta aberta, recalculando preço e atacado. Devolve o id da linha.

        Diminuir é um cancelamento parcial (motivo obrigatório, auditoria e as mesmas travas de pagamento). Aumentar soma
        na mesma linha, como uma leitura repetida: só em linha simples (sem montagem, casco, ficha, cozinha ou pagamento
        por item), senão a pessoa lança o produto de novo e responde o que o lançamento pergunta. O estoque só baixa no
        fechamento da venda, então nada muda nele aqui."""
        item = self.banco.um("SELECT * FROM itens_venda WHERE id = ?", (item_id,))
        if item is None or item["cancelado"]:
            raise ErroNegocio("Item não encontrado ou já cancelado.")
        try:
            nova = fmt.validar_qtd(nova)
        except ValueError as exc:
            raise ErroNegocio(str(exc).capitalize() + ".") from None
        if nova <= 0:
            raise ErroNegocio("Para tirar o item inteiro, use Cancelar item.")
        p = self.produtos.por_id(item["produto_id"])
        if p is None:
            raise ErroNegocio("Produto não encontrado.")
        if not p["aceita_decimal"] and nova != int(nova):
            raise ErroNegocio(f"'{p['nome']}' não aceita quantidade fracionada.")
        atual = item["quantidade"]
        if nova == atual:
            return item_id
        if nova < atual:
            if not (motivo or "").strip():
                raise ErroNegocio("Informe o motivo para diminuir a quantidade.")
            self.cancelar_item(item_id, motivo, fmt.arred_qtd(atual - nova))
            return item_id
        v = self._aberta(item["venda_id"])
        maximo = self.banco.cfg_int("qtd_maxima_item", QTD_MAXIMA_ITEM)
        if 0 < maximo < nova:
            raise ErroNegocio(f"Quantidade acima do limite de {maximo} por item.")
        if (item["partes"] != 1 or self.banco.um("SELECT 1 FROM itens_venda_partes WHERE item_id = ?", (item_id,))
                or p["casco_produto_id"] or ficha_sangria.eh_ficha(self.banco, p)
                or item["status_preparo"] != "pendente"
                or self.banco.valor("SELECT impressora_remota FROM subgrupos WHERE id = ?", (p["subgrupo_id"],))):
            raise ErroNegocio("Para aumentar este item, lance o produto de novo (ele pergunta cascos, montagem ou "
                              "manda para a cozinha).")
        if self._qtd_paga(item_id) > 0:
            raise ErroNegocio("Este item já tem parte paga na divisão por item. Lance o produto de novo para somar.")
        self._conferir_limite_comanda(v)
        diferenca = fmt.arred_qtd(nova - atual)
        agora = fmt.agora()
        with self.banco.transacao():
            total = fmt.mult_cent(item["preco_unit_cent"], nova)
            self.banco.executar(
                "UPDATE itens_venda SET quantidade = ?, total_cent = ?, comissao_cent = ? WHERE id = ?",
                (nova, total, fmt.pct_de(total, p["comissao_pct"]), item_id))
            retrato = self.produtos.ler_regra_preco(dict(item))
            if retrato is not None:
                base = retrato.get("base") or {"tipo": "legado", "preco_cent": item["preco_base_cent"]}
                retrato.setdefault("leituras", []).append({"quantidade": diferenca, "base": base, "ajuste": "quantidade"})
                retrato["aplicado_em"] = agora
                self.banco.atualizar("itens_venda", item_id, {"regra_preco_json": json.dumps(retrato, ensure_ascii=False)})
            self.banco.executar("UPDATE vendas SET ultimo_lancamento_em = ? WHERE id = ?", (agora, v["id"]))
            self._reprecificar_balcao(v["id"])
            self.recalcular(v["id"])
            self._conferir_vinculos(v["id"])
            if v["prepago"]:
                self._conferir_credito(v["id"], v["total_cent"] - v["taxa_cent"])
            self.banco.registrar_auditoria(
                "itens_venda", item_id, "quantidade_aumentada",
                antes={"quantidade": atual, "total_cent": item["total_cent"]},
                depois={"quantidade": nova, "venda_id": v["id"]}, operador_id=self.operador_id)
        return item_id

    def info_cancelamento(self, item_id: int) -> dict:
        """O que as telas precisam para perguntar a quantidade a cancelar: lançada, já paga por item, livre e se o
        produto aceita fração. `pergunta_qtd` diz se vale perguntar (mais de uma
        unidade, quantidade fracionada ou parte já paga); uma unidade inteira cancela direto, como antes."""
        item = self.banco.um("SELECT * FROM itens_venda WHERE id = ?", (item_id,))
        if item is None or item["cancelado"]:
            raise ErroNegocio("Item não encontrado ou já cancelado.")
        aceita = bool(self.banco.valor("SELECT aceita_decimal FROM produtos WHERE id = ?", (item["produto_id"],), 0))
        paga = self._qtd_paga(item_id)
        livre = max(fmt.arred_qtd(item["quantidade"] - paga), 0)
        return {"quantidade": item["quantidade"], "qtd_paga": paga, "qtd_livre": livre, "aceita_decimal": aceita,
                "pergunta_qtd": item["quantidade"] > 1 or item["quantidade"] != int(item["quantidade"]) or paga > 0}

    # ------------------------------------------------- divisão da conta por item
    def definir_observacao(self, item_id: int, texto: str | None) -> None:
        item = self.banco.um("SELECT venda_id, temperatura FROM itens_venda WHERE id = ?", (item_id,))
        if item is None:
            raise ErroNegocio("Item não encontrado.")
        self._aberta(item["venda_id"])                 # cupom já emitido não muda
        self.banco.executar("UPDATE itens_venda SET observacao = ? WHERE id = ?",
                            (self._observacao_temperatura(texto, item["temperatura"]), item_id))

    @staticmethod
    def _observacao_temperatura(texto: str | None, temperatura: str) -> str | None:
        texto = (texto or "").strip() or None
        if temperatura == "gelada" and texto != "Gelada" and not (texto or "").startswith("Gelada - "):
            return "Gelada" + (f" - {texto}" if texto else "")
        return texto

    # ============================================================== totais
    def calcular(self, v: dict, itens: list[dict] | None = None) -> dict:
        from src.controllers.caixa_totais import calcular
        return calcular(self, v, itens)

    def acrescimo_pagamento(self, v: dict) -> int:
        """Acréscimo das formas de pagamento lançadas na venda (taxa do crédito, R$ 5,00): cobrado UMA vez por venda, o maior
        entre as formas usadas, e some se o pagamento for removido. A caderneta não paga na hora, então não tem acréscimo."""
        if v["modalidade"] == "caderneta":
            return 0
        return self.banco.valor(
            """SELECT COALESCE(MAX(t.acrescimo_cent), 0) FROM pagamentos_venda p
               JOIN tipos_pagamento t ON t.id = p.tipo_pagamento_id WHERE p.venda_id = ?""", (v["id"],), 0)

    def acrescimo_da_forma(self, venda_id: int, tipo_pagamento_id: int) -> int:
        """Quanto a venda passa a custar a mais se receber esta forma agora (0 se a forma não tem acréscimo ou se a venda já
        cobra um igual ou maior). A tela soma isso ao valor sugerido, para o cartão já passar com a taxa."""
        v = self.obter(venda_id)
        if v["modalidade"] == "caderneta":
            return 0
        forma = self.banco.valor("SELECT acrescimo_cent FROM tipos_pagamento WHERE id = ?", (tipo_pagamento_id,), 0) or 0
        return max(forma - self.acrescimo_pagamento(v), 0)

    def complemento_consumacao(self, numero_comanda: int, consumo_cent: int) -> int:
        """Consumação mínima: quanto falta para a comanda chegar ao mínimo (Configurações > Mesas e serviço). É cobrado como
        um acréscimo no total (guardado em `taxa_cent`, que comanda não usa para entrega). Só vale para comanda COM consumo,
        dentro da faixa de números configurada: comanda vazia (a da garota, por exemplo) nunca é cobrada."""
        minimo = self.banco.cfg_int("consumacao_minima", 0) * 100
        if minimo <= 0 or consumo_cent <= 0 or consumo_cent >= minimo:
            return 0
        de, ate = self.banco.cfg_int("consumacao_minima_de", 0), self.banco.cfg_int("consumacao_minima_ate", 0)
        if numero_comanda < de or (ate and numero_comanda > ate):
            return 0
        return minimo - consumo_cent

    def recalcular(self, venda_id: int) -> dict:
        v = self.obter(venda_id)
        c = self.calcular(v)
        self.banco.executar(
            "UPDATE vendas SET subtotal_cent = ?, desconto_cent = ?, servico_cent = ?, taxa_cent = ?, acrescimo_cent = ?, "
            "rodizio_total_cent = ?, total_cent = ? WHERE id = ?",
            (c["subtotal"], c["desconto"], c["servico"], c["taxa"], c["acrescimo"], c["rodizio_total"], c["total"],
             venda_id))
        return c

    def definir_desconto(self, venda_id: int, pct: float | None = None, valor_cent: int | None = None) -> dict:
        v = self._aberta(venda_id)
        if not self.banco.cfg_bool("usar_desconto", False) and (pct or valor_cent):
            raise ErroNegocio("O desconto está desligado (Configurações > Caixa > Permitir desconto).")
        if pct is not None and valor_cent is not None:
            raise ErroNegocio("Informe o desconto em percentual OU em valor, não os dois.")
        if pct is not None:
            if not 0 <= pct <= 100:
                raise ErroNegocio("O percentual de desconto deve estar entre 0 e 100.")
            v.update(desconto_pct=pct, desconto_cent=0)
        else:
            valor_cent = valor_cent or 0
            if valor_cent < 0:
                raise ErroNegocio("O desconto não pode ser negativo.")
            if valor_cent > v["subtotal_cent"]:
                raise ErroNegocio("O desconto não pode ser maior que o total dos produtos.")
            v.update(desconto_pct=0, desconto_cent=valor_cent)
        calculo = self.calcular(v)
        with self.banco.transacao():
            self.banco.atualizar("vendas", venda_id, {
                "desconto_pct": v["desconto_pct"], "desconto_cent": calculo["desconto"],
                "subtotal_cent": calculo["subtotal"], "servico_cent": calculo["servico"],
                "taxa_cent": calculo["taxa"], "acrescimo_cent": calculo["acrescimo"],
                "total_cent": calculo["total"]})
            self._conferir_vinculos(venda_id)
            self.banco.log("desconto", f"venda {venda_id}: pct={pct} valor={valor_cent}", self.operador_id)
        return calculo

    def definir_servico(self, venda_id: int, valor_cent: int | None) -> dict:
        """None volta ao cálculo automático. O cliente pode pagar menos (ou zero): serviço não é obrigatório."""
        self._aberta(venda_id)
        if valor_cent is not None and valor_cent < 0:
            raise ErroNegocio("O serviço não pode ser negativo.")
        with self.banco.transacao():
            if valor_cent is None:
                self.banco.executar("UPDATE vendas SET servico_manual = 0, servico_cent = 0 WHERE id = ?", (venda_id,))
            else:
                self.banco.executar("UPDATE vendas SET servico_manual = 1, servico_cent = ? WHERE id = ?",
                                    (valor_cent, venda_id))
            return self._recalcular_protegido(venda_id)

    def ativar_rodizio(self, venda_id: int, pessoas: int) -> dict:
        """Liga o rodízio nesta mesa/comanda: os produtos de subgrupo "incluso" passam a entrar na conta
        pelo preço fixo por pessoa (valor_rodizio_pessoa), não pelo preço do item. Opt-in por mesa: a casa
        pode ter mesa à la carte e mesa em rodízio ao mesmo tempo."""
        if not self.banco.cfg_bool("usar_rodizio", False):
            raise ErroNegocio("O rodízio está desligado (Configurações > Módulos).")
        v = self._aberta(venda_id)
        if v["modalidade"] != "mesa":
            raise ErroNegocio("Rodízio só vale para mesa ou comanda.")
        if pessoas < 1:
            raise ErroNegocio("Informe quantas pessoas estão no rodízio.")
        with self.banco.transacao():
            self.banco.executar("UPDATE vendas SET rodizio = 1, pessoas = ? WHERE id = ?", (pessoas, venda_id))
            return self._recalcular_protegido(venda_id)

    def desativar_rodizio(self, venda_id: int) -> dict:
        self._aberta(venda_id)
        with self.banco.transacao():
            self.banco.executar("UPDATE vendas SET rodizio = 0 WHERE id = ?", (venda_id,))
            return self._recalcular_protegido(venda_id)

    def _recalcular_protegido(self, venda_id: int) -> dict:
        """Recalcula e confere os vínculos da divisão por item (use dentro de uma transação)."""
        calculo = self.recalcular(venda_id)
        self._conferir_vinculos(venda_id)
        return calculo

    # ========================================================== pagamentos
    def adicionar_pagamento(self, venda_id: int, tipo_pagamento_id: int, valor_cent: int) -> int:
        v = self._aberta(venda_id)
        forma = self.banco.um("SELECT * FROM tipos_pagamento WHERE id = ? AND ativo = 1", (tipo_pagamento_id,))
        if forma is None or not forma["caixa"]:
            raise ErroNegocio("Esta forma de pagamento não está habilitada para o caixa.")
        if valor_cent <= 0:
            raise ErroNegocio("Informe um valor maior que zero.")
        if v["modalidade"] == "caderneta" and self.itens(venda_id):
            raise ErroNegocio("Venda em caderneta não recebe pagamento: o valor fica na conta do cliente.")
        turno = self.turnos.exigir_aberto()
        with self.banco.transacao():
            pid = self.banco.inserir("pagamentos_venda", {
                "venda_id": venda_id, "tipo_pagamento_id": tipo_pagamento_id,
                "valor_cent": valor_cent, "criado_em": fmt.agora(), "turno_id": turno["id"]})
            if forma["acrescimo_cent"]:
                self.recalcular(venda_id)              # o crédito acrescenta a taxa ao total da venda
        return pid

    def remover_pagamento(self, pagamento_id: int) -> None:
        p = self.banco.um("SELECT venda_id, turno_id FROM pagamentos_venda WHERE id = ?", (pagamento_id,))
        if p is None:
            raise ErroNegocio("Pagamento não encontrado.")
        self._aberta(p["venda_id"])
        if self._de_outro_turno(p["turno_id"], self.turnos.atual()):
            raise ErroNegocio("Este pagamento foi recebido em um turno que já foi fechado e conferido; ele não pode "
                              "ser removido. Se for preciso devolver o valor, cancele a conta.")
        with self.banco.transacao():
            vinculos = self.itens_do_pagamento(pagamento_id)
            if vinculos:                               # libera os itens da divisão por item para outro pagamento
                self.banco.executar("DELETE FROM pagamentos_itens WHERE pagamento_id = ?", (pagamento_id,))
                self.banco.registrar_auditoria(
                    "pagamentos_venda", pagamento_id, "vinculo_itens_liberado",
                    antes={"venda_id": p["venda_id"],
                           "itens": [{k: x[k] for k in ("item_id", "quantidade", "valor_cent")} for x in vinculos]},
                    operador_id=self.operador_id)
            self.banco.executar("DELETE FROM pagamentos_venda WHERE id = ?", (pagamento_id,))
            self.recalcular(p["venda_id"])             # sem o crédito, a taxa sai do total

    @staticmethod
    def _de_outro_turno(turno_id: int | None, atual: dict | None) -> bool:
        """Pagamento recebido em um turno que não é o aberto agora (pagamento antigo sem turno conta como do atual)."""
        return turno_id is not None and (atual is None or turno_id != atual["id"])

    def liquidar(self, venda_id: int, total: int | None = None) -> dict:
        """Confronta pagamentos x total. Devolve pago, falta, troco, vale, devolução (sobra da recarga do pré-pago) e o
        rateio do troco por pagamento. Levanta erro se o excesso não puder virar troco, devolução nem vale."""
        pags = self.pagamentos(venda_id)
        if total is None:
            total = self.obter(venda_id)["total_cent"]
        pago = sum(p["valor_cent"] for p in pags)
        out = {"total": total, "pago": pago, "falta": max(total - pago, 0), "troco": 0, "vale": 0, "devolucao": 0,
               "rateio": {}}
        excesso = pago - total
        if excesso <= 0:
            return out
        atual = self.turnos.atual()

        def recarga_fora(p) -> bool:
            # Recarga que não vira troco (veio por Pix/cartão, ou em dinheiro num turno já fechado): a sobra dela volta ao
            # cliente da gaveta de agora como uma saída registrada (ver `fechar`). Só recarga: Pix pago a mais na saída não.
            return bool(p["recarga"]) and (not p["permite_troco"] or self._de_outro_turno(p["turno_id"], atual))
        dao_troco = [p for p in pags if p["permite_troco"] and not recarga_fora(p)]
        troco = min(excesso, sum(p["valor_cent"] for p in dao_troco))
        devolucao = min(excesso - troco, sum(p["valor_cent"] for p in pags if recarga_fora(p)))
        vale = min(excesso - troco - devolucao, sum(p["valor_cent"] for p in pags if p["emite_vale"]))
        if excesso - troco - devolucao - vale > 0:
            raise ErroNegocio("O valor pago excede o total e a forma de pagamento não permite troco.")
        # O troco é dado agora, da gaveta do turno aberto: sai primeiro dos pagamentos recebidos neste turno, para não
        # mexer na conferência de um turno já fechado. Só se eles não bastarem (alguém pagou a mais num turno anterior
        # e deixou a conta aberta) o resto recai sobre os pagamentos antigos.
        restante = troco
        for p in sorted(dao_troco, key=lambda p: (self._de_outro_turno(p["turno_id"], atual), p["id"])):
            if restante > 0:
                parte = min(restante, p["valor_cent"])
                out["rateio"][p["id"]] = parte
                restante -= parte
        out.update(troco=troco, vale=vale, devolucao=devolucao)
        return out

    def dividir_restante(self, venda_id: int, partes: int) -> list[int]:
        """Divide o que falta pagar (liquidar()['falta']) em `partes` iguais, em centavos, sem
        perder nem sobrar: as primeiras parcelas recebem o centavo que não divide exato."""
        if not 2 <= partes <= LIMITE_PARTES_DIVISAO:
            raise ErroNegocio(f"Divida entre 2 e {LIMITE_PARTES_DIVISAO} partes.")
        falta = self.liquidar(venda_id)["falta"]
        if falta <= 0:
            raise ErroNegocio("Não há valor em aberto para dividir.")
        base, resto = divmod(falta, partes)
        return [base + (1 if i < resto else 0) for i in range(partes)]

    def info_credito(self, venda_id: int) -> dict:
        """Recebimento de dívida na caderneta: dívida atual, valor pago e excedente."""
        v = self.obter(venda_id)
        saldo = self.banco.valor("SELECT saldo_cent FROM clientes WHERE id = ?", (v["cliente_id"],), 0)
        pago = sum(p["valor_cent"] for p in self.pagamentos(venda_id))
        divida = max(-saldo, 0)
        return {"divida": divida, "pago": pago, "excedente": max(pago - divida, 0) if divida else 0}

    # =========================================================== fechamento
    def proximo_cupom(self) -> int:
        return proximo_cupom(self.banco)

    def fechar(self, venda_id: int, garcom_id: int | None = None, pessoas: int | None = None,
               excesso_como_credito: bool | None = None) -> dict:
        self.ultimos_quartos = []
        v = self._aberta(venda_id)
        self._conferir_shows_com_garota(v)
        turno = self.turnos.exigir_aberto()
        itens = self.itens(venda_id)
        sem_preco = self.banco.um(
            """SELECT pr.nome FROM itens_venda i JOIN produtos_historico pr ON pr.id = i.produto_id
               WHERE i.venda_id = ? AND i.cancelado = 0
                 AND (i.preco_unit_cent <= 0 OR i.total_cent <= 0) LIMIT 1""", (venda_id,))
        if sem_preco:
            raise ErroNegocio(
                f"'{sem_preco['nome']}' está sem preço de venda. Defina o preço no cadastro antes de finalizar.")
        eh_credito = v["modalidade"] == "caderneta" and not itens
        eh_debito = v["modalidade"] == "caderneta" and bool(itens)
        if not itens and not eh_credito and not v["prepago"]:       # pré-pago sem consumo fecha devolvendo a recarga
            raise ErroNegocio("A venda não tem itens.")
        if v["modalidade"] == "caderneta" and not v["cliente_id"]:
            raise ErroNegocio("Selecione o cliente da caderneta.")
        if v["modalidade"] == "mesa" and self.banco.cfg_bool("controle_garcom") and not (garcom_id or v["garcom_id"]):
            raise ErroNegocio("Informe o garçom que atendeu a mesa.")

        try:
            with self.banco.transacao():
                self.banco.executar("UPDATE pagamentos_venda SET turno_id = ? WHERE venda_id = ? AND turno_id IS NULL",
                                    (turno["id"], venda_id))
                calc = self.recalcular(venda_id)
                total = calc["total"]
                troco = vale = devolucao = 0
                rateio: dict = {}
                if eh_credito:
                    info = self.info_credito(venda_id)
                    if info["pago"] <= 0:
                        raise ErroNegocio("Informe a forma de pagamento e o valor recebido.")
                    creditar = info["pago"]
                    if info["excedente"] > 0 and excesso_como_credito is not True:
                        if excesso_como_credito is None:
                            raise ErroNegocio("O valor excede a dívida do cliente: defina se o troco vira crédito.")
                        creditar = info["divida"]
                        liq = self.liquidar(venda_id, creditar)
                        troco, vale, rateio = liq["troco"], liq["vale"], liq["rateio"]
                    total = creditar
                elif eh_debito:
                    if self.pagamentos(venda_id):
                        raise ErroNegocio("Venda em caderneta não recebe pagamento. Remova os pagamentos lançados.")
                    self._debitar_caderneta(v["cliente_id"], total)
                else:
                    liq = self.liquidar(venda_id, total)
                    if liq["falta"] > 0:
                        raise ErroNegocio(f"Faltam {fmt.fmt_brl(liq['falta'])} para completar o pagamento.")
                    troco, vale, rateio, devolucao = liq["troco"], liq["vale"], liq["rateio"], liq["devolucao"]

                for pag_id, parte in rateio.items():
                    self.banco.executar("UPDATE pagamentos_venda SET troco_cent = ? WHERE id = ?", (parte, pag_id))
                if devolucao:
                    self.turnos.movimentar(turno["id"], self.operador_id, "saida", devolucao,
                                           f"Devolução do crédito pré-pago da {nome_posicao(v['comanda'], v['posicao']).lower()}")
                pago = sum(p["valor_cent"] for p in self.pagamentos(venda_id))
                agora = fmt.agora()
                self.banco.atualizar("vendas", venda_id, {
                    "turno_id": turno["id"], "cupom": self.proximo_cupom(), "status": "fechada", "fechada_em": agora,
                    "total_cent": total, "pago_cent": pago, "troco_cent": troco, "vale_cent": vale,
                    "garcom_id": garcom_id or v["garcom_id"],
                    "pessoas": 0 if eh_credito else (pessoas if pessoas is not None else (v["pessoas"] or 1)),
                    "sincronizado": 0})
                if eh_credito:
                    self._creditar_caderneta(v["cliente_id"], venda_id, total)
                elif itens:
                    from src.controllers.custos_venda import registrar as registrar_custos
                    registrar_custos(self.banco, venda_id, self.produtos, self.estoque)
                    self.estoque.baixar_venda(venda_id)
                    if v["modalidade"] == "entrega":
                        self.marcar_aviso_online(venda_id, "entregue")
                    self._cascos_emprestados(v, "emprestimo")
                    if self._quartos().pela_comanda():
                        self.ultimos_quartos = self._quartos().registrar_venda(self.obter(venda_id))
                if eh_debito:
                    self.banco.inserir("caderneta", {
                        "cliente_id": v["cliente_id"], "venda_id": venda_id, "tipo": "debito", "valor_cent": total,
                        "descricao": "Venda em caderneta", "criado_em": agora})
        except ErroEstoqueInsuficiente as exc:
            self.banco.registrar_auditoria(
                "vendas", v["uuid"], "venda_sem_estoque",
                antes={"status": v["status"]},
                depois={"resultado": "recusada", "faltas": exc.faltas},
                operador_id=self.operador_id if self.operador_id is not None else self.banco._operador_auditoria)
            raise
        notificacoes.avisar(self.banco, "venda", "venda_fechada", venda_id)      # fora da transação: só avisa o que ficou gravado
        return self.obter(venda_id)

    def registrar_venda_caderno(self, momento: str, itens: list[dict], tipo_pagamento_id: int, numero: str = "",
                                uuid: str | None = None) -> int | None:
        """Venda antiga, anotada no caderno antes de a loja usar o sistema, lançada depois (pela retaguarda).

        Fica fechada no dia e hora em que aconteceu, marcada com origem 'caderno': entra nos relatórios e no painel
        daquele dia, mas não entra em turno (nem no dinheiro da gaveta), não tem cupom, não baixa estoque (o estoque de
        hoje já é o da prateleira) e não emite NFC-e. `itens`: [{produto_id, quantidade, preco_cent}].
        Com o mesmo `uuid` não lança duas vezes (devolve None)."""
        if uuid and self.banco.valor("SELECT id FROM vendas WHERE uuid = ?", (uuid,)):
            return None
        try:
            datetime.strptime(momento, "%Y-%m-%d %H:%M:%S")
        except (TypeError, ValueError):
            raise ErroNegocio("Data da venda inválida.") from None
        if momento > fmt.agora():
            raise ErroNegocio("A venda do caderno não pode ter data no futuro.")
        if not itens:
            raise ErroNegocio("A venda do caderno precisa de pelo menos um produto.")
        if not self.banco.valor("SELECT id FROM tipos_pagamento WHERE id = ?", (tipo_pagamento_id,)):
            raise ErroNegocio("Forma de pagamento inválida.")
        linhas, total = [], 0
        for item in itens:
            quantidade = round(float(item["quantidade"]), 4)
            preco = int(item["preco_cent"])
            if quantidade <= 0 or preco < 0:
                raise ErroNegocio("Quantidade e preço da venda do caderno precisam ser positivos.")
            linha_total = round(quantidade * preco)
            total += linha_total
            linhas.append((int(item["produto_id"]), quantidade, preco, linha_total))
        terminal = self.banco.cfg_int("terminal", 1)
        with self.banco.transacao():
            venda_id = self.banco.inserir("vendas", {
                "uuid": uuid or str(uuid4()), "turno_id": None, "cupom": None, "terminal": terminal,
                "operador_id": self.operador_id, "modalidade": "balcao", "posicao": 0, "status": "fechada",
                "aberta_em": momento, "ultimo_lancamento_em": momento, "fechada_em": momento, "pessoas": 1,
                "subtotal_cent": total, "total_cent": total, "pago_cent": total,
                "apelido": (f"Caderno nº {numero}" if numero else "Caderno")[:40], "origem": "caderno",
                "sincronizado": 0})
            for produto_id, quantidade, preco, linha_total in linhas:
                self.banco.inserir("itens_venda", {
                    "venda_id": venda_id, "produto_id": produto_id, "quantidade": quantidade,
                    "preco_unit_cent": preco, "total_cent": linha_total, "cobra_servico": 0,
                    "operador_id": self.operador_id, "criado_em": momento, "status_preparo": "entregue"})
            self.banco.inserir("pagamentos_venda", {"venda_id": venda_id, "tipo_pagamento_id": tipo_pagamento_id,
                                                    "valor_cent": total, "criado_em": momento, "turno_id": None})
            from src.controllers.custos_venda import registrar as registrar_custos
            registrar_custos(self.banco, venda_id, self.produtos, self.estoque)     # margem; sem baixa de estoque
        return venda_id

    def _debitar_caderneta(self, cliente_id: int, total: int) -> None:
        c = self.banco.um("SELECT nome, saldo_cent, limite_cent, ativo FROM clientes WHERE id = ?", (cliente_id,))
        if c is None or not c["ativo"]:
            raise ErroNegocio("Cliente da caderneta inativo ou inexistente.")
        if total <= 0:
            raise ErroNegocio("O total da venda em caderneta deve ser maior que zero.")
        novo = c["saldo_cent"] - total
        if c["limite_cent"] > 0 and novo < -c["limite_cent"]:
            raise ErroNegocio(f"Limite de crédito excedido para {c['nome']}: limite {fmt.fmt_brl(c['limite_cent'])}, "
                              f"dívida após a venda {fmt.fmt_brl(-novo)}.")
        self.banco.executar("UPDATE clientes SET saldo_cent = ? WHERE id = ?", (novo, cliente_id))

    def _creditar_caderneta(self, cliente_id: int, venda_id: int, valor: int) -> None:
        if valor <= 0:
            return
        self.banco.executar("UPDATE clientes SET saldo_cent = saldo_cent + ? WHERE id = ?", (valor, cliente_id))
        self.banco.inserir("caderneta", {
            "cliente_id": cliente_id, "venda_id": venda_id, "tipo": "credito", "valor_cent": valor,
            "descricao": "Pagamento / crédito", "criado_em": fmt.agora()})

    # ========================================================== devoluções
    def devolucoes(self):
        """Devolução/troca de venda FECHADA (docs/DEVOLUCOES.md). A gravação passa sempre por este controller."""
        from src.controllers.devolucoes_controller import DevolucoesController
        return DevolucoesController(self.banco, self.operador_id, caixa=self)

    def situacao_devolucao(self, venda_id: int) -> dict:
        return self.devolucoes().situacao(venda_id)

    def previa_devolucao(self, venda_id: int, selecao, reembolsar_extras: bool = True) -> dict:
        return self.devolucoes().previa(venda_id, selecao, reembolsar_extras)

    def devolver(self, venda_id: int, selecao, motivo: str, autorizado_por: int, reembolso_modo: str, uuid: str,
                 tipo_pagamento_id: int | None = None, referencia_externa: str | None = None, troca: bool = False,
                 reembolsar_extras: bool = True) -> dict:
        return self.devolucoes().registrar(venda_id, selecao, motivo, autorizado_por, reembolso_modo, uuid,
                                           tipo_pagamento_id, referencia_externa, troca, reembolsar_extras)

    def abrir_troca(self, devolucao_id: int) -> int:
        return self.devolucoes().abrir_troca(devolucao_id)

    # ============================================================ cancelar
    def cancelar_venda(self, venda_id: int, motivo: str = "",
                       devolucao_ficha_confirmada: bool = False) -> None:
        motivo = (motivo or "").strip()
        if not motivo and self.banco.cfg_bool("exigir_motivo_cancelamento", False):
            raise ErroNegocio("Informe o motivo do cancelamento.")
        """Venda aberta: some se estiver vazia; senão vira cupom cancelado. Cupom fechado:
        só no turno ainda aberto; estorna estoque e caderneta."""
        v = self.obter(venda_id)
        fichas = ficha_sangria.fichas_ativas_na_venda(self.banco, venda_id)
        if fichas and v["status"] == "fechada":
            raise ErroNegocio("Cupom com ficha em dinheiro: realize a devolução pelo procedimento financeiro específico.")
        if fichas and not devolucao_ficha_confirmada:
            raise ErroNegocio("Esta comanda tem fichas em dinheiro. Confirme a devolução física dos valores.")
        agora = fmt.agora()
        with self.banco.transacao():
            self.estoque.liberar_reserva(venda_id)
            if v.get("pedido_online_id") or self.banco.um(
                    "SELECT 1 FROM pedidos_mesa_importados WHERE venda_id = ?", (venda_id,)):
                self.marcar_aviso_online(venda_id, "cancelado")
            for ficha in fichas:
                ficha_sangria.registrar_estorno(self.banco, self.turnos, ficha["item_id"], self.operador_id)
            if v["status"] in ABERTAS:
                if not self.itens(venda_id, cancelados=True) and not self.pagamentos(venda_id) and self._nada_preso(venda_id):
                    self.banco.executar("DELETE FROM vendas WHERE id = ?", (venda_id,))
                    return
                turno = self.turnos.exigir_aberto()
                self.banco.atualizar("vendas", venda_id, {
                    "status": "cancelada", "cupom": self.proximo_cupom(), "fechada_em": agora,
                    "turno_id": turno["id"],
                    "cancelada_por": self.operador_id, "motivo_cancelamento": motivo, "sincronizado": 0})
                self._devolver_adiantamentos(venda_id, turno)
                # O recebido neste turno é devolvido da própria gaveta: sai da venda, como sempre. O de turno anterior
                # fica registrado (aquele turno o recebeu e já foi conferido com ele).
                if self._tem_vinculos():
                    self.banco.executar(
                        "DELETE FROM pagamentos_itens WHERE pagamento_id IN (SELECT id FROM pagamentos_venda "
                        "WHERE venda_id = ? AND (turno_id IS NULL OR turno_id = ?))", (venda_id, turno["id"]))
                self.banco.executar("DELETE FROM pagamentos_venda WHERE venda_id = ? AND (turno_id IS NULL OR turno_id = ?)",
                                    (venda_id, turno["id"]))
            elif v["status"] == "fechada":
                if self.banco.valor("SELECT 1 FROM devolucoes WHERE venda_id = ? LIMIT 1", (venda_id,)) is not None:
                    raise ErroNegocio("Este cupom já tem devolução registrada: não pode ser cancelado. "
                                      "Devolva o saldo restante pela tela de devoluções.")
                turno = self.turnos.atual()
                if turno is None or v["turno_id"] != turno["id"]:
                    raise ErroNegocio("Só é possível cancelar cupons do turno atual. Este turno já foi fechado.")
                self._devolver_adiantamentos(venda_id, turno)
                self.estoque.estornar_venda(venda_id)
                self._estornar_caderneta(v)
                self._cascos_emprestados(v, "devolucao")
                self._quartos().desfazer_venda(venda_id)
                self.banco.atualizar("vendas", venda_id, {
                    "status": "cancelada", "cancelada_por": self.operador_id, "motivo_cancelamento": motivo,
                    "sincronizado": 0})
            else:
                raise ErroNegocio("Este cupom já está cancelado.")
            self.banco.log("venda_cancelada", f"venda {venda_id} cupom {v['cupom']} {motivo}".strip(), self.operador_id)
        notificacoes.avisar(self.banco, "cancelamento", "venda_cancelada", venda_id)

    def _nada_preso(self, venda_id: int) -> bool:
        """Conta vazia some do banco, e a tentativa de Pix que não foi paga sai com ela. Com Pix pago ou pedido do totem ela
        fica como venda cancelada: o dinheiro e o pedido não perdem a história."""
        if self.banco.um("SELECT 1 FROM pix_cobrancas WHERE venda_id = ? AND situacao IN ('pendente','aprovado') "
                         "UNION ALL SELECT 1 FROM totem_pedidos WHERE venda_id = ? LIMIT 1", (venda_id, venda_id)):
            return False
        self.banco.executar("DELETE FROM pix_cobrancas WHERE venda_id = ?", (venda_id,))
        return True

    def marcar_aviso_online(self, venda_id: int, situacao: str) -> None:
        """O cliente acompanha no cardápio. A nuvem é avisada depois (o caixa não espera a rede aqui)."""
        self.banco.executar(
            "UPDATE pedidos_mesa_importados SET aviso = ?, aviso_ok = 0 WHERE venda_id = ? "
            "AND (aviso <> 'cancelado' OR ? = 'cancelado')", (situacao, venda_id, situacao))
        linha = self.banco.um(
            "SELECT pedido_online_id, pedido_online_aviso FROM vendas WHERE id = ?", (venda_id,))
        if linha is None or not linha["pedido_online_id"]:
            return
        if linha["pedido_online_aviso"] == "cancelado" and situacao != "cancelado":
            return
        if linha["pedido_online_aviso"] == "entregue" and situacao not in ("entregue", "cancelado"):
            return
        self.banco.executar(
            "UPDATE vendas SET pedido_online_aviso = ?, pedido_online_aviso_ok = 0 WHERE id = ?",
            (situacao, venda_id))

    ultimos_quartos: list[dict] = []          # o que o último fechamento fez nos quartos (para a tela avisar)

    def _quartos(self):
        from src.controllers.quartos_controller import QuartosController
        return QuartosController(self.banco, self.operador_id)

    def marcar_garota(self, venda_id: int, garota: int, quarto: int | None = None) -> int:
        """O número da garota digitado na conta do cliente: não tem valor; diz de quem são os shows da conta (ao pagar, o
        tempo vai para o quarto e os shows para a comanda dela). Liga a ela os shows já lançados sem garota e os
        próximos. Devolve quantas linhas de show foram ligadas agora."""
        v = self._aberta(venda_id)
        quartos = self._quartos()
        if not quartos.pela_comanda():
            raise ErroNegocio("O quarto pela comanda está desligado: marque o quarto no painel dos quartos.")
        if isinstance(garota, bool) or not isinstance(garota, int) or not quartos.garota_cadastrada(garota):
            raise ErroNegocio(f"Garota {garota} não cadastrada. Cadastre em Comissões.")
        if quarto is not None and (isinstance(quarto, bool) or not isinstance(quarto, int)
                                   or not 1 <= quarto <= quartos.config()["quartos"]):
            raise ErroNegocio("Quarto inexistente.")
        show = quartos.produto_quarto()
        with self.banco.transacao():
            self.banco.executar("UPDATE vendas SET garota_quarto = ?, quarto_pedido = ? WHERE id = ?",
                                (garota, quarto, venda_id))
            ligadas = self.banco.executar(
                "UPDATE itens_venda SET garota_quarto = ?, quarto_pedido = COALESCE(?, quarto_pedido) "
                "WHERE venda_id = ? AND produto_id = ? AND cancelado = 0 AND garota_quarto IS NULL",
                (garota, quarto, venda_id, show["id"])).rowcount
            self.banco.log("garota_na_conta", f"venda {v['id']}: garota {garota}" + (f" quarto {quarto}" if quarto else ""),
                           self.operador_id)
        return ligadas

    def _conferir_shows_com_garota(self, v: dict) -> None:
        """Show na conta sem o número da garota: liga à garota marcada; sem nenhuma, não deixa fechar (o show é dela)."""
        quartos = self._quartos()
        if not quartos.pela_comanda():
            return
        show = quartos._produto_show_configurado() or self.produtos.por_id(self.banco.cfg_int("quartos_produto", 0))
        if show is None or not self.banco.um(
                "SELECT 1 FROM itens_venda WHERE venda_id = ? AND produto_id = ? AND cancelado = 0 AND garota_quarto IS NULL",
                (v["id"], show["id"])):
            return
        if not v.get("garota_quarto"):
            raise ErroNegocio(f"Falta o número da garota para o {show['nome']}: digite o número dela (ex.: 113) na conta "
                              "antes de receber.")
        self.banco.executar(
            "UPDATE itens_venda SET garota_quarto = ?, quarto_pedido = COALESCE(quarto_pedido, ?) "
            "WHERE venda_id = ? AND produto_id = ? AND cancelado = 0 AND garota_quarto IS NULL",
            (v["garota_quarto"], v.get("quarto_pedido"), v["id"], show["id"]))

    def _validar_quarto_lancado(self, p: dict, quantidade: float, garota, quarto) -> None:
        """Show/quarto na comanda do cliente: produto do quarto, garota cadastrada, blocos inteiros, quarto existente."""
        quartos = self._quartos()
        if not quartos.ligado():
            raise ErroNegocio("O módulo Quartos está desligado (Configurações > Módulos).")
        if not quartos.pela_comanda():
            raise ErroNegocio("O quarto pela comanda está desligado: marque o quarto no painel dos quartos.")
        if not quartos.eh_produto_quarto(p["id"]):
            raise ErroNegocio("Só o produto do quarto leva o número da garota.")
        if garota is None or isinstance(garota, bool) or not isinstance(garota, int) or not quartos.garota_cadastrada(garota):
            raise ErroNegocio("Informe o número de uma garota cadastrada (Comissões) para o quarto."
                              if garota is None else f"Garota {garota} não cadastrada. Cadastre em Comissões.")
        if quantidade != int(quantidade):
            raise ErroNegocio("O quarto é vendido em blocos inteiros de tempo.")
        if quarto is not None:
            if isinstance(quarto, bool) or not isinstance(quarto, int) or not 1 <= quarto <= quartos.config()["quartos"]:
                raise ErroNegocio("Quarto inexistente.")

    def _cascos_emprestados(self, v: dict, tipo: str) -> None:
        """Fechamento: anota no cliente os cascos que ele levou sem trazer. Cancelamento do cupom: desfaz a anotação."""
        if not v.get("cliente_id"):
            return
        por_casco: dict[int, int] = {}
        for r in self.banco.todos(
                """SELECT p.casco_produto_id, i.cascos_emprestados, i.quantidade FROM itens_venda i
                   JOIN produtos p ON p.id = i.produto_id
                   WHERE i.venda_id = ? AND i.cancelado = 0 AND i.cascos_emprestados > 0
                     AND p.casco_produto_id IS NOT NULL""", (v["id"],)):
            por_casco[r["casco_produto_id"]] = por_casco.get(r["casco_produto_id"], 0) + min(
                r["cascos_emprestados"], int(r["quantidade"]))
        if not por_casco:
            return
        from src.controllers.retornaveis_controller import RetornaveisController
        retornaveis = RetornaveisController(self.banco, self.operador_id)
        rotulo = self.obter(v["id"])["cupom"] or v["id"]
        for casco_id, quantidade in por_casco.items():
            motivo = (f"Venda {rotulo}: levou sem trazer o casco" if tipo == "emprestimo"
                      else f"Cancelamento da venda {rotulo}: casco não foi emprestado")
            retornaveis.registrar_pelo_caixa(v["cliente_id"], casco_id, tipo, quantidade, motivo)

    def _devolver_adiantamentos(self, venda_id: int, turno: dict) -> int:
        """Cancelamento de conta que recebeu dinheiro em um turno já fechado: aquele turno continua com o valor (ele
        entrou lá e foi conferido), e a devolução ao cliente sai da gaveta do turno atual como uma saída registrada.
        Pix e cartão não passam pela gaveta: o estorno deles é feito na maquininha ou no banco. Devolve o valor."""
        valor = sum(p["valor_cent"] - p["troco_cent"] for p in self.pagamentos(venda_id)
                    if p["na_gaveta"] and self._de_outro_turno(p["turno_id"], turno))
        if valor > 0:
            self.turnos.movimentar(turno["id"], self.operador_id, "saida", valor,
                                   f"Devolução de adiantamento da venda {venda_id} (recebido em turno anterior)")
        return valor

    def _estornar_caderneta(self, v: dict) -> None:
        for lan in self.banco.todos("SELECT * FROM caderneta WHERE venda_id = ?", (v["id"],)):
            sinal = 1 if lan["tipo"] == "debito" else -1
            self.banco.executar("UPDATE clientes SET saldo_cent = saldo_cent + ? WHERE id = ?",
                                (sinal * lan["valor_cent"], lan["cliente_id"]))
        self.banco.executar("DELETE FROM caderneta WHERE venda_id = ?", (v["id"],))

    # ====================================================== mesas / contas
    def enviar_conta(self, venda_id: int) -> dict:
        """Marca a mesa como 'conta enviada' (bandeja) e devolve os totais para a pré-conta."""
        v = self._aberta(venda_id)
        if v["modalidade"] != "mesa":
            raise ErroNegocio("Somente mesas enviam conta.")
        if not self.itens(venda_id):
            raise ErroNegocio("A mesa não tem itens.")
        self.banco.executar("UPDATE vendas SET status = 'conta_enviada' WHERE id = ?", (venda_id,))
        return self.recalcular(venda_id)

    def _mover_itens(self, origem_id: int, destino_id: int) -> None:
        """Junta a venda de origem na de destino e apaga a origem. Tudo o que pertence à origem vai junto: sem isso, o
        adiantamento já pago na mesa sumiria (os pagamentos são apagados em cascata com a venda) e um repique ligado a
        ela travaria a transferência. Cada pagamento mantém o turno em que entrou."""
        for tabela in DA_CONTA:
            self.banco.executar(f"UPDATE {tabela} SET venda_id = ? WHERE venda_id = ?", (destino_id, origem_id))
        # O desconto dado na origem vale também na conta juntada: soma ao do destino, em valor (o percentual de cada uma
        # vira o valor que ele dava, que é o que o cliente já viu na pré-conta).
        desconto = self.banco.valor("SELECT desconto_cent FROM vendas WHERE id = ?", (origem_id,), 0)
        if desconto > 0:
            self.banco.executar("UPDATE vendas SET desconto_cent = desconto_cent + ?, desconto_pct = 0 WHERE id = ?",
                                (desconto, destino_id))
        pessoas = self.banco.valor("SELECT pessoas FROM vendas WHERE id = ?", (origem_id,), 0)
        self.banco.executar("UPDATE vendas SET pessoas = pessoas + ?, ultimo_lancamento_em = ?, status = 'aberta' "
                            "WHERE id = ?", (pessoas, fmt.agora(), destino_id))
        self.banco.executar("DELETE FROM vendas WHERE id = ?", (origem_id,))

    def _par(self, posicao_ou_par) -> tuple[bool, int]:
        """Aceita 5 (número inteiro: mesa), (True, 2) (comanda) ou o texto digitado, na notação da loja ('123', 'M5', 'C2').
        Devolve (comanda, número)."""
        if isinstance(posicao_ou_par, tuple):
            return bool(posicao_ou_par[0]), int(posicao_ou_par[1])
        if isinstance(posicao_ou_par, str):
            return self.ler_posicao(posicao_ou_par)
        return False, int(posicao_ou_par)

    def _mesa_aberta(self, numero: int, comanda: bool = False) -> dict:
        r = self.banco.um(
            "SELECT * FROM vendas WHERE modalidade = 'mesa' AND comanda = ? AND posicao = ? "
            "AND status IN ('aberta','conta_enviada')", (int(comanda), numero))
        if r is None:
            raise ErroNegocio(f"A {nome_posicao(comanda, numero).lower()} não está aberta.")
        return dict(r)

    def transferir_mesa(self, origem, destino) -> int:
        """Mesa ou comanda inteira para outra posição (mesa->mesa, mesa->comanda, comanda->comanda...).
        Se o destino já estiver aberto, os itens se somam. Aceita 5, 'C2' ou (True, 2)."""
        c_origem, n_origem = self._par(origem)
        c_destino, n_destino = self._par(destino)
        self.validar_mesa(n_destino, c_destino)
        if (c_origem, n_origem) == (c_destino, n_destino):
            raise ErroNegocio(f"Origem e destino são a mesma {'comanda' if c_destino else 'mesa'}.")
        with self.banco.transacao():
            o = self._mesa_aberta(n_origem, c_origem)
            if ficha_sangria.fichas_ativas_na_venda(self.banco, o["id"]):
                raise ErroNegocio("Comanda com ficha em dinheiro não pode ser transferida sem acerto.")
            d = self.banco.um("SELECT id FROM vendas WHERE modalidade = 'mesa' AND comanda = ? AND posicao = ? "
                              "AND status IN ('aberta','conta_enviada')", (int(c_destino), n_destino))
            if d is None:
                self.banco.executar("UPDATE vendas SET posicao = ?, comanda = ?, status = 'aberta' WHERE id = ?",
                                    (n_destino, int(c_destino), o["id"]))
                destino_id = o["id"]
            else:
                destino_id = d["id"]
                antes = self.obter(destino_id)
                self._mover_itens(o["id"], destino_id)
            self._recalcular_protegido(destino_id)
            if d is not None and antes["prepago"]:
                self._conferir_credito(destino_id, antes["total_cent"] - antes["taxa_cent"])
            registrar_transferencia(self.banco, self.operador_id, "mesa", rotulo_posicao(c_origem, n_origem),
                                    rotulo_posicao(c_destino, n_destino), o["subtotal_cent"])
        return destino_id

    def transferir_varias(self, origens: list, destino) -> int:
        """Várias mesas/comandas para uma só (tecla T no caixa). Origens: 5, 'C2' ou (True, 2)."""
        c_destino, n_destino = self._par(destino)
        self.validar_mesa(n_destino, c_destino)
        pares = [p for p in dict.fromkeys(self._par(o) for o in origens) if p != (c_destino, n_destino)]
        if not pares:
            raise ErroNegocio("Informe ao menos uma mesa ou comanda de origem.")
        with self.banco.transacao():
            for c, n in pares:
                self._mesa_aberta(n, c)
            destino_id, _ = self.abrir_mesa(n_destino, comanda=c_destino)
            antes = self.obter(destino_id)
            for c, n in pares:
                o = self._mesa_aberta(n, c)
                if ficha_sangria.fichas_ativas_na_venda(self.banco, o["id"]):
                    raise ErroNegocio("Comanda com ficha em dinheiro não pode ser transferida sem acerto.")
                self._mover_itens(o["id"], destino_id)
                registrar_transferencia(self.banco, self.operador_id, "mesa", rotulo_posicao(c, n),
                                        rotulo_posicao(c_destino, n_destino), o["subtotal_cent"])
            self._recalcular_protegido(destino_id)
            if antes["prepago"]:
                self._conferir_credito(destino_id, antes["total_cent"] - antes["taxa_cent"])
        return destino_id

    def transferir_item(self, item_id: int, destino, quantidade: float) -> None:
        """Parte dos produtos de uma mesa ou comanda para outra (destino: 5, 'C2' ou (True, 2))."""
        c_destino, n_destino = self._par(destino)
        quantidade = fmt.arred_qtd(quantidade)
        item = self.banco.um("SELECT * FROM itens_venda WHERE id = ? AND cancelado = 0", (item_id,))
        if item is None:
            raise ErroNegocio("Item não encontrado.")
        origem = self._aberta(item["venda_id"])
        if origem["modalidade"] != "mesa":
            raise ErroNegocio("Só é possível transferir itens entre mesas e comandas.")
        if (bool(origem["comanda"]), origem["posicao"]) == (c_destino, n_destino):
            raise ErroNegocio(f"Origem e destino são a mesma {'comanda' if c_destino else 'mesa'}.")
        if not 0 < quantidade <= item["quantidade"]:
            raise ErroNegocio(f"Quantidade inválida (máximo {fmt.fmt_qtd(item['quantidade'], 3)}).")
        if ficha_sangria.saida_do_item(self.banco, item_id):
            raise ErroNegocio("Ficha já entregue em dinheiro não pode ser transferida isoladamente.")
        paga = self._qtd_paga(item_id)
        if quantidade > fmt.arred_qtd(item["quantidade"] - paga):
            raise ErroNegocio(f"Parte deste item já foi paga nesta conta ({fmt.fmt_qtd(paga, 3)}). Só dá para transferir "
                              f"até {fmt.fmt_qtd(max(item['quantidade'] - paga, 0), 3)}.")
        with self.banco.transacao():
            destino_id, _ = self.abrir_mesa(n_destino, comanda=c_destino)
            antes = self.obter(destino_id)
            if quantidade == item["quantidade"]:
                self.banco.executar("UPDATE itens_venda SET venda_id = ? WHERE id = ?", (destino_id, item_id))
                valor_movido = item["total_cent"]
            else:
                resto = fmt.arred_qtd(item["quantidade"] - quantidade)
                total_resto = self._total_resto(item, resto, paga)
                valor_movido = item["total_cent"] - total_resto
                comissao_resto = fmt.arredondar(
                    fmt._dec(item["comissao_cent"]) * fmt._dec(resto) / fmt._dec(item["quantidade"]))
                # As duas partes somam exatamente o total e a comissão originais (sem duplicar nem perder centavo).
                self.banco.executar("UPDATE itens_venda SET quantidade = ?, total_cent = ?, comissao_cent = ? WHERE id = ?",
                                    (resto, total_resto, comissao_resto, item_id))
                novo = dict(item)
                novo.pop("id")
                novo.update(venda_id=destino_id, quantidade=quantidade, total_cent=item["total_cent"] - total_resto,
                            comissao_cent=item["comissao_cent"] - comissao_resto)
                novo_id = self.banco.inserir("itens_venda", novo)
                for pt in self.banco.todos("SELECT produto_id, fracao FROM itens_venda_partes WHERE item_id = ?", (item_id,)):
                    self.banco.inserir("itens_venda_partes", {"item_id": novo_id, "produto_id": pt["produto_id"], "fracao": pt["fracao"]})
            self.banco.executar("UPDATE vendas SET ultimo_lancamento_em = ?, status = 'aberta' WHERE id = ?",
                                (fmt.agora(), destino_id))
            self._recalcular_protegido(origem["id"])
            self._recalcular_protegido(destino_id)
            if antes["prepago"]:
                self._conferir_credito(destino_id, antes["total_cent"] - antes["taxa_cent"])
            registrar_transferencia(
                self.banco, self.operador_id, "item", rotulo_posicao(origem["comanda"], origem["posicao"]),
                rotulo_posicao(c_destino, n_destino), valor_movido, quantidade=quantidade,
                produto=self.banco.valor("SELECT nome FROM produtos WHERE id = ?", (item["produto_id"],)))
