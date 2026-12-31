"""Maquininha Mercado Pago Point ligada ao caixa.

Vem desligada (`point_ativa = N`); liga por loja em Configurações > Maquininha de cartão, com o mesmo Access Token do Pix integrado.
Ligada, receber no cartão pergunta: mandar para a maquininha (o valor vai sozinho e o pagamento só entra quando ela aprova) ou só
lançar no sistema, como sempre foi (maquininha de outra marca, ou cobrada longe do caixa). Os dois caminhos ficam sempre à mão.

A tela chama `preparar` (banco), `enviar`/`consultar`/`pedir_cancelamento` (só rede, noutra linha) e `aplicar` (banco): a ligação
SQLite é da linha que a abriu. Dinheiro aprovado nunca some: se não entrou em venda nenhuma, fica em `sem_venda()` até alguém lançar
ou devolver.
"""
from __future__ import annotations

import uuid
from datetime import timedelta

from src.controllers.caixa_controller import ABERTAS, CaixaController
from src.controllers.turno_controller import TurnoController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.core.posicao import nome as nome_posicao
from src.fiscal import nfce
from src.pagamentos.mercadopago_point import NAO_ACHOU, ErroPoint, MercadoPagoPoint, Resposta, Terminal, referencia_valida

# forma fiscal (tPag da NFC-e) -> o que a maquininha aceita nesta cobrança. Assim o débito não passa como crédito.
TIPOS = {"03": "credit_card", "04": "debit_card", "10": "voucher_card", "11": "voucher_card", "17": "qr"}
NO_CAMINHO = ("enviando", "enviada", "na_maquininha")       # ainda pode aprovar
FINAIS = ("aprovado", "recusado", "cancelado", "vencida", "devolvido", "erro")
VALIDADE_MIN = 30                  # tempo de levar a maquininha até o quarto ou a mesa
DIAS_VIGIADOS = 3                  # a de ontem à noite, com a loja sem internet, ainda conta o que aconteceu


class PointController:
    def __init__(self, banco, operador_id: int | None = None, provedor=None):
        self.banco = banco
        self.operador_id = operador_id
        self._provedor = provedor

    # ------------------------------------------------------------ estado
    @property
    def terminal(self) -> str:
        return (self.banco.cfg("point_terminal_id") or "").strip()

    def ligada(self) -> bool:
        return (self.banco.cfg_bool("point_ativa", False) and bool(self.terminal)
                and bool((self.banco.cfg("pix_mp_token") or "").strip()))

    def tipo_da_forma(self, tipo_pagamento_id: int) -> str:
        forma = self.banco.um("SELECT tipo, forma_fiscal FROM tipos_pagamento WHERE id = ?", (tipo_pagamento_id,))
        return TIPOS.get(nfce.forma_fiscal(forma["tipo"], forma["forma_fiscal"]), "") if forma is not None else ""

    def usar_no_recebimento(self, tipo_pagamento_id: int) -> bool:
        if not self.ligada():
            return False
        tipo = self.tipo_da_forma(tipo_pagamento_id)
        return bool(tipo) and (tipo != "qr" or self.banco.cfg_bool("point_pix", False))

    def provedor(self) -> MercadoPagoPoint:
        if self._provedor is None:
            try:
                self._provedor = MercadoPagoPoint(self.banco.cfg("pix_mp_token") or "")
            except ValueError as erro:
                raise ErroNegocio(str(erro)) from None
        return self._provedor

    def obter(self, cobranca_id: int) -> dict:
        linha = self.banco.um("SELECT * FROM point_cobrancas WHERE id = ?", (cobranca_id,))
        if linha is None:
            raise ErroNegocio("Cobrança da maquininha não encontrada.")
        return dict(linha)

    def onde(self, cobranca: dict) -> str:
        """De qual conta é a cobrança: Comanda 12, Mesa 3, Balcão ou o número do cupom."""
        v = self.banco.um("SELECT modalidade, comanda, posicao, cupom FROM vendas WHERE id = ?", (cobranca["venda_id"],))
        if v is None:
            return "venda apagada"
        if v["modalidade"] == "mesa":
            return nome_posicao(v["comanda"], v["posicao"])
        return f"Cupom {v['cupom']}" if v["cupom"] else {"entrega": "Entrega", "balcao": "Balcão"}.get(v["modalidade"], "Venda")

    # ------------------------------------------------------------ cobrança
    def preparar(self, venda_id: int, valor_cent: int, tipo_pagamento_id: int) -> dict:
        """Confere tudo antes de mexer no cartão do cliente e grava a cobrança. Não usa a rede."""
        tipo = self.tipo_da_forma(tipo_pagamento_id)
        if not tipo:
            raise ErroNegocio("Esta forma de pagamento não passa na maquininha.")
        if not self.ligada():
            raise ErroNegocio("A maquininha não está ligada ao caixa. Veja em Configurações > Maquininha de cartão.")
        venda = self.banco.um("SELECT id, status, total_cent, uuid FROM vendas WHERE id = ?", (venda_id,))
        if venda is None or venda["status"] not in ABERTAS:
            raise ErroNegocio("A venda não está aberta.")
        if valor_cent <= 0:
            raise ErroNegocio("Informe um valor maior que zero.")
        falta = self.falta(venda_id, tipo_pagamento_id)
        if valor_cent > falta:
            raise ErroNegocio(f"Cartão não dá troco: o valor não pode passar do que falta ({fmt.fmt_brl(falta)}).")
        self.provedor()                                      # sem Access Token: avisa antes de gravar
        presa = next((c for c in self.no_caminho() if not c["desistiu"] and c["terminal_id"] == self.terminal and not self._venceu(c)),
                     None)
        if presa is not None:
            raise ErroNegocio(f"A maquininha está com outra cobrança: {fmt.fmt_brl(presa['valor_cent'])}, {self.onde(presa)}. "
                              "Espere ela terminar ou cancele em Operações > Maquininha.")
        loja = self.banco.valor("SELECT COALESCE(NULLIF(nome_fantasia, ''), razao_social, '') FROM loja WHERE id = 1")
        return self.obter(self.banco.inserir("point_cobrancas", {
            "venda_id": venda_id, "tipo_pagamento_id": tipo_pagamento_id, "valor_cent": valor_cent,
            "referencia": str(uuid.uuid4()), "terminal_id": self.terminal, "situacao": "enviando", "tipo": tipo,
            "descricao": f"{loja or 'Loja'} - {self.onde({'venda_id': venda_id})}"[:80],
            "imprimir": int(self.banco.cfg_bool("point_imprimir", False)),
            "operador_id": self.operador_id, "criada_em": fmt.agora()}))

    def falta(self, venda_id: int, tipo_pagamento_id: int | None = None) -> int:
        """O que falta pagar na conta; com a forma, já com a taxa que ela acrescenta."""
        caixa = CaixaController(self.banco, self.operador_id)
        pago = sum(p["valor_cent"] for p in caixa.pagamentos(venda_id))
        taxa = caixa.acrescimo_da_forma(venda_id, tipo_pagamento_id) if tipo_pagamento_id else 0
        return max(caixa.obter(venda_id)["total_cent"] - pago + taxa, 0)

    def marcar_envio(self, cobranca_id: int) -> dict:
        """Chame antes de cada `enviar`: se o caixa cair no meio, fica gravado que o pedido pode ter saído."""
        self.banco.executar("UPDATE point_cobrancas SET envios = envios + 1, enviada_em = ? WHERE id = ?", (fmt.agora(), cobranca_id))
        return self.obter(cobranca_id)

    def enviar(self, cobranca: dict) -> Resposta:
        """Só rede. Repetir depois de uma queda manda o mesmo pedido com a mesma referência: não cobra duas vezes."""
        return self.provedor().criar(cobranca["valor_cent"], cobranca["referencia"], cobranca["terminal_id"], cobranca["tipo"],
                                     cobranca["descricao"], VALIDADE_MIN, bool(cobranca["imprimir"]))

    def consultar(self, order_id: str) -> Resposta:
        """Só rede."""
        return self.provedor().consultar(order_id)

    def pedir_cancelamento(self, cobranca: dict) -> Resposta:
        """Só rede."""
        return self.provedor().cancelar(cobranca["order_id"])

    def acompanhar(self, cobranca: dict) -> Resposta:
        """Só rede: como está a cobrança que ficou para trás. A que perdeu a resposta do envio é procurada pela referência (nunca
        mandada de novo: a maquininha pode estar com outro cliente); a que o operador largou, cancelada."""
        r = self.provedor().consultar(cobranca["order_id"]) if cobranca["order_id"] else self.provedor().procurar(cobranca["referencia"])
        if cobranca["desistiu"] and r.situacao in ("enviada", "na_maquininha") and r.order_id:
            return self.provedor().cancelar(r.order_id)
        return r

    def aplicar(self, cobranca_id: int, r: Resposta) -> str:
        """Grava o que o Mercado Pago respondeu e devolve a situação. Resposta desconhecida não muda nada; situação final só muda
        para aprovado (o cliente passou o cartão no meio do cancelamento) ou devolvido."""
        atual = self.obter(cobranca_id)
        campos: dict = {}
        if r.order_id and not atual["order_id"]:
            campos["order_id"] = r.order_id
        nova, mensagem = r.situacao, r.mensagem
        if nova == "erro":
            # A recusa do primeiro envio encerra a cobrança. A de um reenvio não (o primeiro pode ter chegado lá), nem a de cancelar
            # ou consultar.
            nova = "erro" if atual["situacao"] == "enviando" and not atual["order_id"] and atual["envios"] <= 1 else None
            campos["mensagem"] = r.mensagem[:300]
        elif nova == "aprovado" and (r.valor_cent, r.referencia) != (atual["valor_cent"], referencia_valida(atual["referencia"])):
            nova, mensagem = "conferir", "O Mercado Pago aprovou outro valor ou outra venda. Confira o comprovante."
        elif r.codigo == NAO_ACHOU and atual["situacao"] == "enviando" and self._venceu(atual):
            nova, mensagem = "conferir", "O Mercado Pago não respondeu ao mandar. Veja na maquininha ou no aplicativo deles se aprovou."
        final = atual["situacao"] in FINAIS
        if (nova is None or nova == atual["situacao"] or atual["situacao"] == "devolvido"
                or final and nova not in ("aprovado", "devolvido") or atual["situacao"] == "conferir" and nova in NO_CAMINHO):
            nova = atual["situacao"]
        if nova != atual["situacao"]:
            campos.update(situacao=nova, mensagem=mensagem[:300])
            if nova == "aprovado":
                campos.update(aprovada_em=fmt.agora(), bandeira=r.bandeira[:20], parcelas=r.parcelas,
                              pagamento_mp=r.pagamento_mp[:40], tipo=r.tipo or atual["tipo"])
            elif nova == "devolvido":
                campos["devolvida_em"] = fmt.agora()
        if campos:
            self._gravar(cobranca_id, **campos)
        return nova

    def desistir(self, cobranca_id: int) -> None:
        """O operador seguiu por outro caminho e a cobrança não pôde ser cancelada. Ela continua vigiada: some se cancelar ou vencer e,
        se aprovar, avisa em vez de entrar sozinha na conta."""
        if self.obter(cobranca_id)["situacao"] in NO_CAMINHO:
            self._gravar(cobranca_id, desistiu=1)

    @staticmethod
    def _venceu(cobranca: dict) -> bool:
        """Já passou do prazo na maquininha: ninguém mais consegue pagar esta cobrança nela."""
        prazo = fmt.agora_dt() - timedelta(minutes=VALIDADE_MIN + 5)
        return (cobranca["enviada_em"] or cobranca["criada_em"]) < prazo.strftime("%Y-%m-%d %H:%M:%S")

    def conferir_no_olho(self, cobranca_id: int, aprovou: bool) -> str:
        """A maquininha não disse o resultado e o operador olhou nela."""
        atual = self.obter(cobranca_id)
        if atual["situacao"] not in (*NO_CAMINHO, "conferir"):
            return atual["situacao"]
        if aprovou:
            self._gravar(cobranca_id, situacao="aprovado", aprovada_em=fmt.agora(), confirmada_por=self.operador_id,
                         mensagem="O operador viu a aprovação na maquininha.")
            self.banco.registrar_auditoria("point_cobrancas", cobranca_id, "aprovada_no_olho", operador_id=self.operador_id,
                                           depois={"valor_cent": atual["valor_cent"], "venda_id": atual["venda_id"]})
            return "aprovado"
        self._gravar(cobranca_id, situacao="recusado", confirmada_por=self.operador_id,
                     mensagem="O operador viu que não aprovou na maquininha.")
        return "recusado"

    # ------------------------------------------------------------ venda
    def vincular(self, cobranca_id: int, pagamento_id: int) -> None:
        if self.obter(cobranca_id)["situacao"] != "aprovado":
            raise ErroNegocio("Só cartão aprovado entra na venda.")
        self._gravar(cobranca_id, pagamento_id=pagamento_id)

    def lancar(self, cobranca_id: int) -> int:
        """Põe na venda o cartão que aprovou depois (a maquininha foi até o cliente). Devolve o pagamento."""
        with self.banco.transacao():                         # tudo ou nada, e chamar duas vezes não lança duas vezes
            c = self.obter(cobranca_id)
            if c["situacao"] != "aprovado":
                raise ErroNegocio("Só cartão aprovado entra na venda.")
            if c["pagamento_id"]:
                return int(c["pagamento_id"])
            valor, venda = fmt.fmt_brl(c["valor_cent"]), self.banco.um("SELECT status FROM vendas WHERE id = ?", (c["venda_id"],))
            if venda is None or venda["status"] not in ABERTAS:
                raise ErroNegocio(f"O cartão de {valor} aprovou, mas a conta ({self.onde(c)}) já foi encerrada. "
                                  "Devolva em Operações > Maquininha ou confira com o supervisor.")
            if c["valor_cent"] > self.falta(c["venda_id"], c["tipo_pagamento_id"]):
                raise ErroNegocio(f"O cartão de {valor} aprovou, mas passa do que falta em {self.onde(c)}: a conta já recebeu de "
                                  "outro jeito. Tire o pagamento repetido ou devolva em Operações > Maquininha.")
            pid = CaixaController(self.banco, self.operador_id).adicionar_pagamento(c["venda_id"], c["tipo_pagamento_id"], c["valor_cent"])
            self._gravar(cobranca_id, pagamento_id=pid)
        return pid

    def do_pagamento(self, pagamento_id: int) -> dict | None:
        """A cobrança aprovada que está por trás de um pagamento, se houver."""
        linha = self.banco.um("SELECT * FROM point_cobrancas WHERE pagamento_id = ? AND situacao = 'aprovado'", (pagamento_id,))
        return dict(linha) if linha is not None else None

    def da_venda(self, venda_id: int) -> dict | None:
        """A cobrança desta conta que ainda não tem resultado: receber de outro jeito agora é arriscar cobrar duas vezes."""
        linha = self.banco.um("SELECT * FROM point_cobrancas WHERE venda_id = ? AND desistiu = 0 AND envios > 0 AND situacao IN "
                              "('enviando','enviada','na_maquininha','conferir') ORDER BY id DESC LIMIT 1", (venda_id,))
        return dict(linha) if linha is not None else None

    # ------------------------------------------------------------ o que ficou para trás
    def no_caminho(self) -> list[dict]:
        """As que ainda não têm resultado, inclusive as de antes de o programa fechar. O Mercado Pago dá o fim de cada uma na primeira
        pergunta depois de vencer, então a lista se esvazia sozinha."""
        desde = (fmt.agora_dt() - timedelta(days=DIAS_VIGIADOS)).strftime("%Y-%m-%d %H:%M:%S")
        return [dict(l) for l in self.banco.todos(
            "SELECT * FROM point_cobrancas WHERE situacao IN ('enviando','enviada','na_maquininha') AND envios > 0 "
            "AND criada_em >= ? ORDER BY id", (desde,))]

    def esperando_cliente(self) -> list[dict]:
        """As que foram até o cliente e ele ainda pode pagar."""
        return [c for c in self.no_caminho() if c["order_id"] and not c["desistiu"]]

    def sem_venda(self) -> list[dict]:
        """Dinheiro na conta que não está em venda nenhuma (nunca entrou, foi tirado ou a venda foi cancelada) e o que a maquininha
        deixou para conferir."""
        return [dict(l) for l in self.banco.todos(
            "SELECT c.* FROM point_cobrancas c JOIN vendas v ON v.id = c.venda_id WHERE c.situacao = 'conferir' "
            "OR (c.situacao = 'aprovado' AND (c.pagamento_id IS NULL OR v.status = 'cancelada')) ORDER BY c.id DESC LIMIT 50")]

    def do_turno(self, turno_id: int) -> dict:
        """Quanto do cartão deste turno a maquininha confirmou e quanto foi lançado à mão."""
        total = {"confirmado_cent": 0, "confirmados": 0, "a_mao_cent": 0, "a_mao": 0}
        for l in TurnoController(self.banco).maquininha_lancamentos(turno_id):
            if self.tipo_da_forma(l["tipo_id"]) not in ("", "qr"):
                lado = ("confirmado_cent", "confirmados") if l["confirmado"] else ("a_mao_cent", "a_mao")
                total[lado[0]] += l["valor"]
                total[lado[1]] += 1
        return total

    def recentes(self, limite: int = 60) -> list[dict]:
        return [dict(l) for l in self.banco.todos("SELECT * FROM point_cobrancas ORDER BY id DESC LIMIT ?", (limite,))]

    # ------------------------------------------------------------ devolver
    def pode_devolver(self, cobranca: dict) -> str:
        """Vazio = pode. Senão, o motivo."""
        if cobranca["situacao"] != "aprovado":
            return "Só se devolve cartão aprovado."
        if not cobranca["order_id"]:
            return "Esta cobrança não tem o número do Mercado Pago. Devolva pelo aplicativo deles."
        if cobranca["pagamento_id"]:
            v = self.banco.um("SELECT status FROM vendas WHERE id = ?", (cobranca["venda_id"],))
            if v is not None and v["status"] != "cancelada":
                return "O pagamento ainda está na venda. Tire o pagamento ou cancele a venda antes de devolver."
        return ""

    def devolver(self, cobranca: dict) -> Resposta:
        """Só rede: devolve o valor inteiro no cartão do cliente. Chame `aplicar` com a resposta."""
        return self.provedor().devolver(cobranca["order_id"])

    # ------------------------------------------------------------ configuração
    def terminais(self) -> list[Terminal]:
        """Só rede."""
        try:
            return self.provedor().terminais()
        except ErroPoint as erro:
            raise ErroNegocio(str(erro)) from None

    def ligar_terminal(self, terminal: Terminal) -> bool:
        """Só rede: põe a maquininha para receber as cobranças do caixa. True = mudou, e ela precisa ser desligada e ligada."""
        if terminal.ligado_ao_caixa:
            return False
        try:
            self.provedor().mudar_modo(terminal.id, True)
        except ErroPoint as erro:
            raise ErroNegocio(str(erro)) from None
        return True

    def _gravar(self, cobranca_id: int, **campos) -> None:
        sets = ", ".join(f"{c} = ?" for c in campos)
        self.banco.executar(f"UPDATE point_cobrancas SET {sets} WHERE id = ?", (*campos.values(), cobranca_id))
