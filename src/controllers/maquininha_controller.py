"""Maquininha integrada no caixa: manda o valor, espera o resultado e só então o pagamento entra na venda.

Vem desligada (`maquininha_integrada = N`); liga por loja em Configurações > Integrações, com a credencial da própria
loja, e em cada computador se escolhe a maquininha dele (Máquinas e periféricos). Caixa sem maquininha escolhida recebe
cartão como sempre, à mão.

As garantias, e onde ficam:

- não cobrar duas vezes: a cobrança é gravada antes do envio e reenviar usa a mesma `referencia` (idempotência); uma venda
  com cobrança sem resultado não recebe mais nada até ela ser resolvida (`sem_resultado`);
- não dar por pago sem confirmação: só entra na venda o que a empresa aprovou, com o valor e a referência conferidos
  (`aplicar`), ou o que o operador confirmou olhando a maquininha quando não há como perguntar à empresa
  (`resolver_a_mao`); isso fica marcado e é conferido depois (`revisar`);
- aviso repetido ou atrasado não faz efeito: resultado final não volta atrás (`aplicar`).

A parte de rede (`rede_*`) não toca no banco: a tela a roda numa thread e grava o resultado com `aplicar()` na thread
principal (a conexão SQLite é da thread que a abriu).
"""
from __future__ import annotations

import uuid

from src.controllers.caixa_controller import ABERTAS, CaixaController
from src.controllers.config_controller import ConfigController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.fiscal import nfce
from src.pagamentos import maquininha as contrato
from src.pagamentos.maquininha import Resposta

PROVEDOR = "mercadopago"
EXPIRA_MIN = 5                     # a cobrança some sozinha da maquininha depois disso
FORMAS = {"03": contrato.CREDITO, "04": contrato.DEBITO, "10": contrato.VALE, "11": contrato.VALE, "17": contrato.PIX}
NOMES = {contrato.CREDITO: "Crédito", contrato.DEBITO: "Débito", contrato.VALE: "Vale", contrato.PIX: "Pix"}
SEM_RESULTADO = ("pendente", "conferir")


class MaquininhaController:
    def __init__(self, banco, operador_id: int | None = None, provedor=None):
        self.banco = banco
        self.operador_id = operador_id
        self._provedor = provedor

    # ------------------------------------------------------------ estado
    def ligada(self) -> bool:
        return self.banco.cfg_bool("maquininha_integrada", False)

    def desta_maquina(self) -> str:
        """A maquininha escolhida para este computador (vazio = nenhuma)."""
        return (ConfigController(self.banco).maquina().get("maquininha_terminal") or "").strip()

    def forma(self, tipo_pagamento_id: int) -> str | None:
        """Débito, crédito, vale ou Pix, pela forma fiscal ou pelo nome do tipo de pagamento. None = não passa nela."""
        tipo = self.banco.um("SELECT tipo, forma_fiscal FROM tipos_pagamento WHERE id = ?", (tipo_pagamento_id,))
        return FORMAS.get(nfce.forma_fiscal(tipo["tipo"], tipo["forma_fiscal"])) if tipo is not None else None

    def usar_no_recebimento(self, tipo_pagamento_id: int) -> bool:
        if not self.ligada():
            return False
        forma = self.forma(tipo_pagamento_id)
        if forma is None or (forma == contrato.PIX and not self.banco.cfg_bool("maquininha_pix", True)):
            return False
        return bool(self.desta_maquina())

    def provedor(self):
        if self._provedor is None:
            token = (self.banco.cfg("maquininha_mp_token") or "").strip() or self.banco.cfg("pix_mp_token")
            try:
                self._provedor = contrato.provedor(PROVEDOR, token or "")
            except ValueError as erro:
                raise ErroNegocio(str(erro)) from None
        return self._provedor

    def obter(self, cobranca_id: int) -> dict:
        linha = self.banco.um("SELECT * FROM maquininha_cobrancas WHERE id = ?", (cobranca_id,))
        if linha is None:
            raise ErroNegocio("Cobrança da maquininha não encontrada.")
        return dict(linha)

    def do_pagamento(self, pagamento_id: int) -> dict | None:
        """A cobrança aprovada que está por trás de um pagamento da venda, se ele passou na maquininha integrada."""
        linha = self.banco.um("SELECT * FROM maquininha_cobrancas WHERE pagamento_id = ? AND situacao = 'aprovado'",
                              (pagamento_id,))
        return dict(linha) if linha is not None else None

    def da_venda(self, venda_id: int) -> list[dict]:
        """As cobranças aprovadas que estão nos pagamentos da venda (para estornar antes de cancelar)."""
        return self._listar("situacao = 'aprovado' AND pagamento_id IN (SELECT id FROM pagamentos_venda WHERE venda_id = ?)",
                            venda_id)

    def tem_pendencia(self, venda_id: int) -> bool:
        """Uma consulta só, para o recebimento comum não ficar mais lento."""
        return self.banco.um("SELECT 1 FROM maquininha_cobrancas WHERE venda_id = ? AND pagamento_id IS NULL AND situacao "
                             "IN ('pendente', 'conferir', 'cancelado', 'aprovado') LIMIT 1", (venda_id,)) is not None

    def sem_resultado(self, venda_id: int) -> list[dict]:
        """Cobranças que ninguém sabe se foram pagas: a venda não recebe mais nada até resolver."""
        return self._listar("venda_id = ? AND situacao IN ('pendente', 'conferir')", venda_id)

    def duvidosas(self, venda_id: int) -> list[dict]:
        """O operador disse que não foi paga, sem a empresa confirmar: se ela aprovou depois, cobrar de novo seria cobrar
        duas vezes. Antes de receber outra vez, vale perguntar (`revisar`)."""
        return self._listar("venda_id = ? AND situacao = 'cancelado' AND confirmacao = 'manual'", venda_id)

    def abandonada(self, provedor_id: str) -> dict | None:
        """A cobrança que ocupa a maquininha, se é deste caixa e ficou para trás (a janela é uma só: não há outra em uso)."""
        linha = self.banco.um("SELECT * FROM maquininha_cobrancas WHERE provedor_id = ? AND terminal = ? AND situacao IN "
                              "('pendente', 'conferir')", (provedor_id, self.banco.cfg_int("terminal", 1)))
        return dict(linha) if linha is not None else None

    def aprovadas_sem_pagamento(self, venda_id: int | None = None) -> list[dict]:
        """Dinheiro que entrou e não está em venda nenhuma (o caixa caiu entre a aprovação e o lançamento)."""
        onde = "situacao = 'aprovado' AND pagamento_id IS NULL AND confirmacao <> 'removido'"
        return self._listar(onde + " AND venda_id = ?", venda_id) if venda_id is not None else self._listar(onde)

    def _listar(self, onde: str, *parametros) -> list[dict]:
        return [dict(l) for l in self.banco.todos(
            f"SELECT * FROM maquininha_cobrancas WHERE {onde} ORDER BY id", parametros)]

    # ------------------------------------------------------------ cobrança
    def preparar(self, venda_id: int, tipo_pagamento_id: int, valor_cent: int) -> dict:
        """Confere e grava a cobrança, ainda sem mandar nada. O envio é `rede_enviar`."""
        venda = self.banco.um("SELECT id, status, total_cent FROM vendas WHERE id = ?", (venda_id,))
        if venda is None or venda["status"] not in ABERTAS:
            raise ErroNegocio("A venda não está aberta.")
        if valor_cent <= 0:
            raise ErroNegocio("Informe um valor maior que zero.")
        forma = self.forma(tipo_pagamento_id)
        terminal = self.desta_maquina()
        if forma is None or not terminal:
            raise ErroNegocio("Escolha a maquininha deste caixa em Máquinas e periféricos.")
        pago = int(self.banco.valor("SELECT COALESCE(SUM(valor_cent), 0) FROM pagamentos_venda WHERE venda_id = ?",
                                    (venda_id,)) or 0)
        falta = (int(venda["total_cent"]) - pago
                 + CaixaController(self.banco, self.operador_id).acrescimo_da_forma(venda_id, tipo_pagamento_id))
        if valor_cent > falta:
            raise ErroNegocio(f"Cartão não dá troco: o valor não pode passar do que falta ({fmt.fmt_brl(max(falta, 0))}).")
        self.provedor()                                   # credencial faltando: avisa antes de gravar
        with self.banco.transacao():
            if self.sem_resultado(venda_id):
                raise ErroNegocio("Esta venda já tem uma cobrança na maquininha sem resultado. Resolva essa primeiro.")
            cobranca_id = self.banco.inserir("maquininha_cobrancas", {
                "venda_id": venda_id, "tipo_pagamento_id": tipo_pagamento_id, "valor_cent": valor_cent, "forma": forma,
                "provedor": PROVEDOR, "maquininha": terminal, "terminal": self.banco.cfg_int("terminal", 1),
                "referencia": str(uuid.uuid4()), "operador_id": self.operador_id,
                "criada_em": fmt.agora()})
        return self.obter(cobranca_id)

    def marcar_envio(self, cobranca_id: int) -> bool:
        """Chamar antes de cada `rede_enviar`: se o caixa cair no meio, fica gravado que o pedido pode ter saído. Devolve
        se alguma tentativa anterior já podia ter saído (vai para `aplicar`)."""
        antes = bool(self.obter(cobranca_id)["enviada"])
        self._gravar(cobranca_id, enviada=1)
        return antes

    # ---- só rede, sem banco: podem rodar numa thread
    def rede_enviar(self, cobranca: dict, imprimir: bool = True) -> Resposta:
        """Manda (ou manda de novo, com a mesma chave) a cobrança para a maquininha."""
        return self.provedor().criar(cobranca["valor_cent"], cobranca["referencia"], cobranca["maquininha"],
                                     cobranca["forma"], "WillPDV", EXPIRA_MIN, imprimir)

    def rede_consultar(self, cobranca: dict) -> Resposta:
        """Pergunta o resultado. Sem o número da cobrança (a resposta do envio se perdeu), procura pela referência; nunca
        manda de novo, porque a maquininha pode já estar com outro cliente."""
        if cobranca["provedor_id"]:
            return self.provedor().consultar(cobranca["provedor_id"])
        return self.provedor().procurar(cobranca["referencia"])

    def rede_cancelar(self, cobranca: dict) -> Resposta:
        provedor_id = cobranca["provedor_id"]
        if not provedor_id:
            achada = self.provedor().procurar(cobranca["referencia"])
            if achada.situacao not in ("pendente", "na_maquininha"):
                return achada
            provedor_id = achada.provedor_id
        return self.provedor().cancelar(provedor_id)

    # ---- grava na thread principal
    def aplicar(self, cobranca_id: int, resposta: Resposta, enviada_antes: bool = True) -> dict:
        """Grava o que a empresa respondeu e devolve a cobrança como ficou. Resultado final não muda mais.
        `enviada_antes` só interessa à resposta de um envio (o que `marcar_envio` devolveu)."""
        atual = self.obter(cobranca_id)
        if atual["situacao"] not in SEM_RESULTADO:
            return atual
        campos = {"mensagem": (resposta.mensagem or "")[:300]}
        if not atual["provedor_id"] and resposta.provedor_id and resposta.situacao not in (None, "ocupada", "erro"):
            campos["provedor_id"] = resposta.provedor_id
        if resposta.situacao is None:
            if not resposta.saiu and not enviada_antes and not atual["provedor_id"]:
                campos["enviada"] = 0                     # nenhuma tentativa saiu do computador: com certeza não cobrou
        elif resposta.situacao == "aprovado":
            certo = (resposta.valor_cent == atual["valor_cent"] and resposta.referencia == atual["referencia"])
            if certo:
                campos.update(situacao="aprovado", confirmacao="provedor", resolvida_em=fmt.agora())
            else:
                campos.update(situacao="conferir", mensagem="A maquininha aprovou uma cobrança com outro valor ou de outra "
                                                            "venda. Confira o comprovante.")
        elif resposta.situacao == "conferir":
            campos["situacao"] = "conferir"
        elif resposta.situacao in ("ocupada", "erro"):
            # A recusa vale para ESTA tentativa. Se uma anterior pode ter chegado lá, a cobrança pode existir: continua sem
            # resultado, até a empresa ou o operador dizer.
            if not atual["provedor_id"] and not enviada_antes:
                campos.update(situacao="erro", confirmacao="provedor", enviada=0, resolvida_em=fmt.agora())
        elif resposta.situacao in ("recusado", "cancelado", "expirado", "estornado"):
            campos.update(situacao=resposta.situacao, confirmacao="provedor", resolvida_em=fmt.agora())
        self._gravar(cobranca_id, **campos)
        return self.obter(cobranca_id)

    def desistir_sem_envio(self, cobranca_id: int) -> dict:
        """Cancelar o que comprovadamente nem saiu do computador (sem internet): não há o que perguntar a ninguém."""
        atual = self.obter(cobranca_id)
        if atual["situacao"] in SEM_RESULTADO and not atual["enviada"]:
            self._gravar(cobranca_id, situacao="cancelado", confirmacao="provedor", resolvida_em=fmt.agora(),
                         mensagem="Sem internet: não chegou a ser enviada.")
        return self.obter(cobranca_id)

    def resolver_a_mao(self, cobranca_id: int, aprovada: bool) -> dict:
        """O operador leu o resultado na maquininha, porque a empresa não responde (ou respondeu "confira na maquininha").
        Fica marcado como manual, para a empresa confirmar depois (`revisar`)."""
        atual = self.obter(cobranca_id)
        if atual["situacao"] not in SEM_RESULTADO:
            return atual
        self._gravar(cobranca_id, situacao="aprovado" if aprovada else "cancelado", confirmacao="manual",
                     resolvida_em=fmt.agora(), mensagem="Aprovada, disse o operador ao olhar a maquininha." if aprovada else
                     "Não foi cobrada, disse o operador ao olhar a maquininha.")
        self.banco.registrar_auditoria("maquininha_cobrancas", cobranca_id, "resultado_a_mao",
                                       depois={"aprovada": bool(aprovada), "valor_cent": atual["valor_cent"],
                                               "venda_id": atual["venda_id"]}, operador_id=self.operador_id)
        return self.obter(cobranca_id)

    def vincular(self, cobranca_id: int, pagamento_id: int) -> None:
        atual = self.obter(cobranca_id)
        if atual["situacao"] != "aprovado":
            raise ErroNegocio("Só cobrança aprovada entra na venda.")
        if atual["pagamento_id"] is not None and atual["pagamento_id"] != pagamento_id:
            raise ErroNegocio("Esta cobrança já está lançada na venda.")
        self._gravar(cobranca_id, pagamento_id=pagamento_id)

    # ------------------------------------------------------------ estorno
    def estornar(self, cobranca_id: int) -> dict:
        """Devolve o valor inteiro ao cliente. Levanta ErroNegocio se não devolveu; aí nada muda na venda."""
        atual = self.obter(cobranca_id)
        if atual["situacao"] == "estornado":
            return atual
        if atual["situacao"] != "aprovado":
            raise ErroNegocio("Só cobrança aprovada pode ser estornada.")
        resposta = (self.provedor().estornar(atual["provedor_id"]) if atual["provedor_id"] else
                    Resposta("erro", "Esta cobrança foi confirmada à mão e o caixa não tem o número dela."))
        if resposta.situacao != "estornado":
            raise ErroNegocio(f"Não consegui estornar: {resposta.mensagem} Estorne na própria maquininha "
                              "(Mais opções > Atividade > Devolver dinheiro).")
        self._gravar(cobranca_id, situacao="estornado", resolvida_em=fmt.agora(), mensagem="Estornada pelo caixa.")
        self.banco.registrar_auditoria("maquininha_cobrancas", cobranca_id, "estornada",
                                       depois={"valor_cent": atual["valor_cent"], "venda_id": atual["venda_id"]},
                                       operador_id=self.operador_id)
        return self.obter(cobranca_id)

    def soltar(self, cobranca_id: int) -> None:
        """O pagamento vai sair da venda sem estorno, por decisão do operador: não volta a ser lançado sozinho."""
        self._gravar(cobranca_id, confirmacao="removido", mensagem="Saiu da venda sem estorno.")
        self.banco.registrar_auditoria("maquininha_cobrancas", cobranca_id, "removida_sem_estorno",
                                       operador_id=self.operador_id)

    # ------------------------------------------------------------ conferência depois
    def revisar(self, cobranca: dict, resposta: Resposta | None = None) -> dict:
        """Pergunta à empresa (na hora, sem thread) o resultado do que ficou sem resposta ou foi resolvido à mão."""
        resposta = resposta or self.rede_consultar(cobranca)
        if cobranca["situacao"] in SEM_RESULTADO:
            return self.aplicar(cobranca["id"], resposta)
        if cobranca["confirmacao"] != "manual" or resposta.situacao in (None, "pendente", "na_maquininha", "conferir"):
            return self.obter(cobranca["id"])
        campos = {"provedor_id": cobranca["provedor_id"] or resposta.provedor_id or None}
        aprovada = (resposta.situacao == "aprovado" and resposta.valor_cent == cobranca["valor_cent"]
                    and resposta.referencia == cobranca["referencia"])
        if aprovada == (cobranca["situacao"] == "aprovado"):
            campos["confirmacao"] = "provedor"            # o operador leu certo
        elif aprovada:                                    # ele disse que não, mas o dinheiro entrou
            campos.update(situacao="aprovado", confirmacao="provedor",
                          mensagem="A maquininha aprovou depois de o caixa desistir.")
        else:                                             # está na venda, mas o dinheiro não entrou
            campos.update(confirmacao="divergente", mensagem=f"Lançada à mão, mas consta como {resposta.situacao}.")
        self._gravar(cobranca["id"], **campos)
        return self.obter(cobranca["id"])

    def pendencias(self, dias: int = 3) -> list[dict]:
        """O que dos últimos dias ainda precisa de alguém, de qualquer venda: sem resultado, resolvido à mão sem
        conferência, aprovado fora de venda e divergente."""
        from datetime import timedelta
        desde = (fmt.agora_dt() - timedelta(days=dias)).strftime("%Y-%m-%d %H:%M:%S")
        return self._listar(
            "criada_em >= ? AND (situacao IN ('pendente', 'conferir') OR confirmacao IN ('manual', 'divergente') "
            "OR (situacao = 'aprovado' AND pagamento_id IS NULL AND confirmacao <> 'removido'))", desde)

    def conferir_pendencias(self, limite: int = 10) -> list[str]:
        """Na troca de turno: tenta resolver o que ficou para trás e devolve, em frases, o que sobrou para o operador."""
        avisos, tentar = [], True
        for cobranca in self.pendencias()[-limite:]:
            if tentar and (cobranca["situacao"] in SEM_RESULTADO or cobranca["confirmacao"] == "manual"):
                try:
                    resposta = self.rede_consultar(cobranca)
                    tentar = resposta.conectou            # sem internet: não segura a troca de turno insistindo
                    cobranca = self.revisar(cobranca, resposta)
                except ErroNegocio:                       # sem credencial: fica o que o caixa já sabe
                    tentar = False
            valor = f"{NOMES.get(cobranca['forma'], 'Cartão')} de {fmt.fmt_brl(cobranca['valor_cent'])}, às " \
                    f"{cobranca['criada_em'][11:16]}"
            if cobranca["confirmacao"] == "divergente":
                avisos.append(f"{valor}: está na venda, mas o Mercado Pago diz que não foi pago.")
            elif cobranca["situacao"] in SEM_RESULTADO:
                avisos.append(f"{valor}: ainda sem resultado. Confira na maquininha.")
            elif cobranca["situacao"] == "aprovado" and cobranca["pagamento_id"] is None:
                avisos.append(f"{valor}: foi pago, mas não está em nenhuma venda.")
            elif cobranca["confirmacao"] == "manual" and cobranca["situacao"] == "aprovado":
                avisos.append(f"{valor}: lançado à mão, o Mercado Pago ainda não confirmou.")
        return avisos

    def _gravar(self, cobranca_id: int, **campos) -> None:
        sets = ", ".join(f"{c} = ?" for c in campos)
        self.banco.executar(f"UPDATE maquininha_cobrancas SET {sets} WHERE id = ?", (*campos.values(), cobranca_id))
