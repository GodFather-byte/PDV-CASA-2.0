"""Maquininha Mercado Pago Point ligada ao caixa: cobrança, acompanhamento, cancelamento e o dinheiro que nunca se perde."""
from __future__ import annotations

import io
import os
import threading
import time
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import requests
from urllib3.exceptions import MaxRetryError, NewConnectionError, ProtocolError

from src.controllers import point_controller
from src.controllers.point_controller import PointController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.pagamentos.mercadopago_point import (NAO_ACHOU, SEM_CONEXAO, ErroPoint, MercadoPagoPoint, Resposta, Terminal,
                                              valor_em_reais)
from src.ui_qt import cobranca_cartao as tela
from tests.servidor_point import TERMINAL, SemInternet, ServidorPoint
from tests.test_caixa import BaseCaixa
from tests.test_qt_caixa import BaseCaixaQt

FICHA = "TESTE-LOCAL"                       # não é credencial: aqui ninguém fala com o Mercado Pago de verdade


class HttpFalso:
    """Devolve, em ordem, as respostas combinadas e guarda o que foi pedido."""

    def __init__(self, *respostas):
        self.respostas = list(respostas)
        self.pedidos = []

    def _pedir(self, metodo, url, headers=None, timeout=None, **kw):
        self.pedidos.append(SimpleNamespace(metodo=metodo, url=url, cabecalho=headers or {}, **kw))
        resposta = self.respostas.pop(0)
        if isinstance(resposta, Exception):
            raise resposta
        codigo, corpo = resposta
        return SimpleNamespace(status_code=codigo, json=lambda: corpo)

    def __getattr__(self, metodo):
        if metodo not in ("get", "post", "patch"):
            raise AttributeError(metodo)
        return lambda url, **kw: self._pedir(metodo, url, **kw)


def ordem(status, detalhe="", **pagamento):
    return {"id": "ORD1", "status": status, "transactions": {"payments": [
        {"id": "PAY1", "amount": "24.00", "status": status, "status_detail": detalhe or status, **pagamento}]}}


class TesteProvedor(unittest.TestCase):
    def point(self, *respostas):
        self.http = HttpFalso(*respostas)
        return MercadoPagoPoint(f" {FICHA} ", self.http)

    def test_cobranca_vai_com_o_valor_certo_e_so_o_cartao_escolhido(self):
        r = self.point((201, ordem("created"))).criar(2405, "ref 1/ç", TERMINAL, "debit_card", "Adega - Balcão", 30)
        self.assertEqual((r.situacao, r.order_id), ("enviada", "ORD1"))
        pedido = self.http.pedidos[0]
        self.assertEqual((pedido.metodo, pedido.url), ("post", "https://api.mercadopago.com/v1/orders"))
        self.assertTrue(pedido.cabecalho["Authorization"].endswith(f" {FICHA}"))
        self.assertEqual(pedido.cabecalho["X-Idempotency-Key"], "ref 1/ç")
        self.assertEqual(pedido.json, {
            "type": "point", "external_reference": "ref-1--", "expiration_time": "PT30M",
            "transactions": {"payments": [{"amount": "24.05"}]},
            "config": {"point": {"terminal_id": TERMINAL, "print_on_terminal": "no_ticket"},
                       "payment_method": {"default_type": "debit_card"}},
            "description": "Adega - Balcão"})

    def test_centavos_viram_texto_sem_conta_com_virgula(self):
        self.assertEqual([valor_em_reais(c) for c in (1, 10, 100, 1999, 123456, 29)],
                         ["0.01", "0.10", "1.00", "19.99", "1234.56", "0.29"])

    def test_cada_situacao_do_mercado_pago(self):
        esperado = {"created": "enviada", "at_terminal": "na_maquininha", "processed": "aprovado", "action_required": "conferir",
                    "failed": "recusado", "canceled": "cancelado", "expired": "vencida", "refunded": "devolvido"}
        for status, situacao in esperado.items():
            self.assertEqual(self.point((200, ordem(status))).consultar("ORD1").situacao, situacao, status)

    def test_aprovado_traz_bandeira_parcelas_e_numero(self):
        r = self.point((200, ordem("processed", "accredited", reference_id="12345678",
                                   payment_method={"type": "credit_card", "installments": 3, "id": "master"}))).consultar("ORD1")
        self.assertEqual((r.tipo, r.bandeira, r.parcelas, r.pagamento_mp), ("credit_card", "master", 3, "12345678"))

    def test_recusa_vem_com_o_motivo_em_portugues(self):
        r = self.point((200, ordem("failed", "insufficient_amount"))).consultar("ORD1")
        self.assertEqual((r.situacao, r.mensagem), ("recusado", "Saldo ou limite insuficiente."))

    def test_sem_internet_ou_servico_fora_nao_vira_recusa(self):
        for resposta in (OSError("sem rede"), (503, {}), (429, {})):
            self.assertIsNone(self.point(resposta).consultar("ORD1").situacao)

    def test_erros_conhecidos_dizem_o_que_fazer(self):
        for nome in ("already_queued_order_for_terminal", "already_queued_order_on_terminal"):
            r = self.point((409, {"errors": [{"code": nome, "message": "There is already a queued order"}]})).criar(100, "r", TERMINAL)
            self.assertEqual((r.situacao, r.codigo), ("erro", nome))
            self.assertIn("já tem uma cobrança esperando", r.mensagem)
        self.assertIn("Access Token", self.point((401, {"message": "unauthorized"})).criar(100, "r", TERMINAL).mensagem)

    def test_lista_as_maquininhas_e_liga_no_modo_do_caixa(self):
        lista = {"data": {"terminals": [{"id": TERMINAL, "operating_mode": "STANDALONE", "store_id": 1, "pos_id": 2}]}}
        point = self.point((200, lista), (200, {"terminals": [{"id": TERMINAL, "operating_mode": "PDV"}]}), (412, {}))
        terminal = point.terminais()[0]
        self.assertEqual((terminal.nome, terminal.ligado_ao_caixa), ("N950, final 3324", False))
        point.mudar_modo(terminal.id)
        self.assertEqual(self.http.pedidos[1].json, {"terminals": [{"id": TERMINAL, "operating_mode": "PDV"}]})
        with self.assertRaisesRegex(ErroPoint, "já tem outra ligada"):
            point.mudar_modo(terminal.id)

    def test_sem_token_nao_cria(self):
        with self.assertRaisesRegex(ValueError, "Access Token"):
            MercadoPagoPoint("  ")


class TesteContraOServidor(unittest.TestCase):
    """A classe que fala com o Mercado Pago contra um servidor de mentira com as regras da documentação: idempotência, uma cobrança
    por maquininha, cancelamento por modelo e devolução inteira."""

    def setUp(self):
        self.mp = ServidorPoint()
        self.point = MercadoPagoPoint(FICHA, self.mp)

    def criar(self, valor=1234, referencia="venda-1"):
        return self.point.criar(valor, referencia, TERMINAL, "debit_card", "Loja", 30)

    def test_resposta_perdida_nao_cria_outra_cobranca(self):
        for repetida in ("mesma", "409"):                # as duas formas de o Mercado Pago responder à chave repetida
            with self.subTest(repetida):
                self.setUp()
                self.mp.repetida, self.mp.perde_resposta = repetida, True
                self.assertIsNone(self.criar().situacao)
                r = self.criar()
                self.assertEqual((r.situacao, r.valor_cent, r.referencia, len(self.mp.orders)), ("enviada", 1234, "venda-1", 1))
                self.assertTrue(r.order_id)

    def test_busca_que_nao_acha_nao_diz_que_nao_existe(self):
        """A documentação só garante a busca das vendas de internet. Se ela não trouxer a da maquininha, quem responde é o operador."""
        self.mp.repetida, self.mp.perde_resposta, self.mp.busca_funciona = "409", True, False
        self.criar()
        r = self.criar()                                 # a chave repetida prova que a primeira chegou lá
        self.assertEqual(r.situacao, "conferir")
        self.assertIn("Olhe na maquininha", r.mensagem)
        procurada = self.point.procurar("venda-1")
        self.assertEqual((procurada.situacao, procurada.codigo), (None, NAO_ACHOU))
        self.mp.falhas = [SemInternet()]
        self.assertEqual(self.point.procurar("venda-1").codigo, "")                    # sem internet não é "não achou"

    def test_so_diz_que_nao_saiu_quando_a_conexao_nem_abriu(self):
        erros = requests.exceptions
        nem_abriu = erros.ConnectionError(MaxRetryError(None, "/v1/orders", NewConnectionError(None, "sem rede")))
        caiu_no_meio = erros.ConnectionError(ProtocolError("Connection aborted.", ConnectionResetError(104, "reset")))
        for falha, esperado in ((nem_abriu, ("erro", SEM_CONEXAO)), (erros.ConnectTimeout(), ("erro", SEM_CONEXAO)),
                                (caiu_no_meio, (None, "")), (erros.ReadTimeout(), (None, ""))):
            with self.subTest(type(falha).__name__):
                self.mp.falhas = [falha]
                r = self.criar()
                self.assertEqual((r.situacao, r.codigo), esperado)
        self.mp.falhas = [nem_abriu]
        self.assertIsNone(self.point.consultar("ORD1").situacao)                       # ao consultar, sem internet é "não sei"

    def test_resposta_sem_situacao_nao_vira_cobranca_enviada(self):
        point = MercadoPagoPoint(FICHA, HttpFalso((200, {}), (200, {"id": "ORD1"})))
        self.assertIsNone(point.criar(100, "r", TERMINAL).situacao)
        self.assertIsNone(point.consultar("ORD1").situacao)

    def test_maquininha_ocupada_por_outra_e_pela_propria(self):
        primeira = self.criar()
        r = self.criar(500, "venda-2")
        self.assertEqual((r.situacao, r.codigo), ("erro", "already_queued_order_on_terminal"))
        self.mp.chaves.clear()                           # o servidor esqueceu a chave: a fila diz que é a nossa
        self.assertEqual(self.criar().order_id, primeira.order_id)

    def test_cancela_no_modelo_que_deixa_e_explica_no_que_nao_deixa(self):
        r = self.criar()
        self.assertEqual(self.point.cancelar(r.order_id).situacao, "cancelado")
        r = self.criar(500, "venda-2")
        self.mp.mudar("at_terminal")
        pedido = self.point.cancelar(r.order_id)
        self.assertEqual((pedido.situacao, pedido.cancelando), ("na_maquininha", True))
        self.mp.modelo_cancela = False
        self.mp.mudar("at_terminal")
        negado = self.point.cancelar(r.order_id)
        self.assertEqual((negado.situacao, negado.codigo), ("erro", "cannot_cancel_order"))
        self.mp.mudar("processed")
        self.assertEqual(self.point.cancelar(r.order_id).situacao, "aprovado")         # passou o cartão antes: vale

    def test_devolve_uma_vez_so(self):
        r = self.criar()
        self.assertEqual(self.point.devolver(r.order_id).situacao, "erro")             # nada foi pago ainda
        self.mp.mudar("processed")
        self.assertEqual(self.point.devolver(r.order_id).situacao, "devolvido")
        self.assertEqual(self.point.devolver(r.order_id).situacao, "devolvido")        # pedir de novo não devolve de novo


    def test_a_prova_com_o_terminal_virtual_passa_e_so_aceita_credencial_de_teste(self):
        """`python -m tools.testar_point` roda na conta de teste do dono; aqui, contra o servidor de mentira."""
        from tools import testar_point

        def rodar():
            with mock.patch.dict(os.environ, {"MP_POINT_TOKEN_TESTE": FICHA}), redirect_stdout(io.StringIO()) as saida, \
                    mock.patch.object(testar_point, "MercadoPagoPoint", lambda ficha: MercadoPagoPoint(ficha, self.mp)):
                return testar_point.main(), saida.getvalue()
        self.mp.prefixo = "ORDTST"
        codigo, saida = rodar()
        self.assertEqual(codigo, 0, saida)
        self.assertIn("6 de 6 cenários passaram", saida)
        self.assertNotIn(FICHA, saida)
        self.mp = ServidorPoint()                        # credencial de verdade: cancela a cobrança e para
        codigo, saida = rodar()
        self.assertEqual((codigo, len(self.mp.orders), self.mp.ultima()["status"]), (1, 1, "canceled"))


class ProvedorFalso:
    """Uma maquininha de mentira: o teste diz o que ela responde. Aprovação sem valor nem referência ganha os da última cobrança."""

    def __init__(self):
        self.criadas, self.canceladas, self.devolvidas, self.procuradas = [], [], [], []
        self.ao_procurar = Resposta(None, "O Mercado Pago não disse se a cobrança chegou à maquininha.")
        self.ao_criar = Resposta("enviada", order_id="ORD1")
        self.ao_consultar = Resposta("na_maquininha", order_id="ORD1")
        self.ao_cancelar = Resposta("cancelado", "Cancelado no caixa.", order_id="ORD1")
        self.ao_devolver = Resposta("devolvido", order_id="ORD1")
        self.lista = [Terminal(TERMINAL, "PDV")]
        self.modos = []

    def _certa(self, resposta):
        if resposta.situacao == "aprovado" and resposta.valor_cent is None:
            return replace(resposta, valor_cent=self.criadas[-1][0], referencia=self.criadas[-1][1])
        return resposta

    def criar(self, valor, referencia, terminal, tipo="", descricao="", expira_min=15, imprimir=False):
        self.criadas.append((valor, referencia, terminal, tipo, descricao, expira_min, imprimir))
        return self._certa(self.ao_criar)

    def consultar(self, order_id):
        return self._certa(self.ao_consultar)

    def procurar(self, referencia):
        self.procuradas.append(referencia)
        return self.ao_procurar

    def cancelar(self, order_id):
        self.canceladas.append(order_id)
        return self._certa(self.ao_cancelar)

    def devolver(self, order_id):
        self.devolvidas.append(order_id)
        return self.ao_devolver

    def terminais(self):
        return self.lista

    def mudar_modo(self, terminal, ligado=True):
        self.modos.append((terminal, ligado))


APROVADO = Resposta("aprovado", order_id="ORD1", tipo="credit_card", bandeira="visa", parcelas=1, pagamento_mp="999")


def ligar(banco):
    for chave, valor in (("point_ativa", "S"), ("point_terminal_id", TERMINAL), ("pix_mp_token", FICHA)):
        banco.cfg_set(chave, valor)


class BasePoint(BaseCaixa):
    def setUp(self):
        super().setUp()
        ligar(self.banco)
        self.banco.executar("UPDATE loja SET nome_fantasia = 'ADEGA' WHERE id = 1")
        self.provedor = ProvedorFalso()
        self.point = PointController(self.banco, provedor=self.provedor)
        self.vid = self.vender((self.skol, 2))           # 16,00
        self.credito = self.tipo("Cartão Crédito")
        self.banco.executar("UPDATE tipos_pagamento SET acrescimo_cent = 0")

    def cobrar(self, valor=1600, forma=None):
        """Até a maquininha receber a cobrança."""
        c = self.point.marcar_envio(self.point.preparar(self.vid, valor, forma or self.credito)["id"])
        self.point.aplicar(c["id"], self.point.enviar(c))
        return self.point.obter(c["id"])

    def aprovar(self, c, **mudou):
        """A maquininha aprovou esta cobrança."""
        return self.point.aplicar(c["id"], replace(APROVADO, valor_cent=c["valor_cent"], referencia=c["referencia"], **mudou))


class TesteControlador(BasePoint):
    def test_so_cartao_e_so_com_a_maquininha_escolhida(self):
        self.assertTrue(self.point.usar_no_recebimento(self.credito))
        self.assertEqual(self.point.tipo_da_forma(self.tipo("Cartão Débito")), "debit_card")
        for forma in ("Dinheiro", "Pix"):
            self.assertFalse(self.point.usar_no_recebimento(self.tipo(forma)), forma)
        for chave, antes in (("point_ativa", "S"), ("point_terminal_id", TERMINAL), ("pix_mp_token", FICHA)):
            self.banco.cfg_set(chave, "N" if chave == "point_ativa" else "")
            self.assertFalse(self.point.ligada(), chave)
            self.banco.cfg_set(chave, antes)

    def test_manda_o_valor_e_acompanha_ate_aprovar(self):
        c = self.cobrar()
        valor, referencia, terminal, tipo, descricao, expira, imprimir = self.provedor.criadas[0]
        self.assertEqual((valor, referencia, terminal, tipo, expira, imprimir), (1600, c["referencia"], TERMINAL, "credit_card", 30, True))
        self.assertEqual(descricao, "ADEGA - Balcão")
        self.assertEqual((c["situacao"], c["order_id"]), ("enviada", "ORD1"))
        self.assertEqual(self.point.aplicar(c["id"], Resposta("na_maquininha", order_id="ORD1")), "na_maquininha")
        self.assertEqual(self.aprovar(c), "aprovado")
        c = self.point.obter(c["id"])
        self.assertEqual((c["bandeira"], c["parcelas"], c["pagamento_mp"]), ("visa", 1, "999"))
        self.assertTrue(c["aprovada_em"])

    def test_confere_antes_de_mexer_no_cartao(self):
        with self.assertRaisesRegex(ErroNegocio, "não dá troco"):
            self.point.preparar(self.vid, 1601, self.credito)
        with self.assertRaisesRegex(ErroNegocio, "maior que zero"):
            self.point.preparar(self.vid, 0, self.credito)
        with self.assertRaisesRegex(ErroNegocio, "não passa na maquininha"):
            self.point.preparar(self.vid, 1600, self.tipo("Dinheiro"))
        self.assertEqual(self.provedor.criadas, [])
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM point_cobrancas"), 0)

    def test_taxa_do_cartao_entra_no_valor(self):
        self.banco.executar("UPDATE tipos_pagamento SET acrescimo_cent = 500 WHERE id = ?", (self.credito,))
        c = self.cobrar(2100)                            # 16,00 mais 5,00 da taxa do crédito
        self.aprovar(c)
        self.point.lancar(c["id"])
        self.assertEqual(self.caixa.liquidar(self.vid)["falta"], 0)

    def test_uma_cobranca_por_vez_na_mesma_maquininha(self):
        self.cobrar(1000)
        with self.assertRaisesRegex(ErroNegocio, "outra cobrança: R\\$ 10,00, Balcão"):
            self.point.preparar(self.vid, 600, self.credito)

    def test_queda_da_internet_nao_cobra_duas_vezes(self):
        self.provedor.ao_criar = Resposta(None, "Sem conexão")
        c = self.cobrar()
        self.assertEqual(c["situacao"], "enviando")      # não se sabe se chegou: não é recusa
        self.provedor.ao_criar = Resposta("erro", "O Mercado Pago recusou o Access Token.")
        c = self.point.marcar_envio(c["id"])
        self.assertEqual(self.point.aplicar(c["id"], self.point.enviar(c)), "enviando")       # a primeira pode ter chegado lá
        self.provedor.ao_criar = Resposta("enviada", order_id="ORD1")
        c = self.point.marcar_envio(c["id"])
        self.point.aplicar(c["id"], self.point.enviar(c))
        self.assertEqual(len(set(self.provedor.criadas)), 1)                      # sempre a mesma chave e o mesmo pedido
        self.assertEqual(self.point.obter(c["id"])["situacao"], "enviada")

    def test_recusa_ao_criar_encerra_e_libera_a_maquininha(self):
        self.provedor.ao_criar = Resposta("erro", "A maquininha já tem uma cobrança esperando.", "already_queued_order_for_terminal")
        c = self.cobrar()
        self.assertEqual((c["situacao"], c["mensagem"]), ("erro", "A maquininha já tem uma cobrança esperando."))
        self.assertEqual(self.point.no_caminho(), [])

    def test_cancelar_recusado_pela_maquininha_nao_encerra(self):
        c = self.cobrar()
        self.point.aplicar(c["id"], Resposta("na_maquininha", order_id="ORD1"))
        self.assertEqual(self.point.aplicar(c["id"], Resposta("erro", "só ela cancela", "cannot_cancel_order")), "na_maquininha")
        self.assertEqual(self.point.aplicar(c["id"], Resposta("erro", "HTTP 404", "not_found")), "na_maquininha")
        self.assertEqual(len(self.point.no_caminho()), 1)

    def test_desistir_libera_o_caixa_e_a_cobranca_segue_vigiada(self):
        c = self.cobrar()
        self.point.desistir(c["id"])
        self.assertEqual([x["id"] for x in self.point.no_caminho()], [c["id"]])
        self.assertIsNone(self.point.da_venda(self.vid))                                    # a conta fica livre
        self.point.preparar(self.vid, 1600, self.credito)                                   # e a maquininha também
        self.point.acompanhar({**self.point.obter(c["id"]), "situacao": "enviada"})
        self.aprovar(c)
        self.assertEqual([x["id"] for x in self.point.sem_venda()], [c["id"]])              # o dinheiro aparece para resolver

    def test_sem_internet_a_cobranca_que_nao_saiu_nao_deixa_duvida(self):
        nem_saiu = Resposta("erro", "Sem internet no caixa: a cobrança não saiu daqui.", SEM_CONEXAO)
        self.provedor.ao_criar = nem_saiu
        self.assertEqual((self.cobrar()["situacao"], self.point.no_caminho()), ("erro", []))
        self.provedor.ao_criar = Resposta(None, "Sem conexão")
        c = self.point.marcar_envio(self.cobrar()["id"])                          # esta pode ter chegado: o reenvio não a encerra
        self.assertEqual(self.point.aplicar(c["id"], nem_saiu), "enviando")

    def test_a_que_perdeu_a_resposta_e_procurada_e_nunca_esquecida(self):
        """A luz cai no envio e a maquininha, com chip próprio, aprova. O caixa só volta horas depois."""
        self.provedor.ao_criar = Resposta(None, "Sem conexão")
        c = self.cobrar()
        nao_achou = Resposta(None, "O Mercado Pago não disse se a cobrança chegou à maquininha.", NAO_ACHOU)
        self.provedor.ao_procurar = nao_achou
        self.assertEqual(self.point.aplicar(c["id"], self.point.acompanhar(c)), "enviando")                  # ainda dá para pagar nela
        self.assertEqual((self.provedor.procuradas, len(self.provedor.criadas)), ([c["referencia"]], 1))     # nunca manda de novo
        self.banco.executar("UPDATE point_cobrancas SET criada_em = ?, enviada_em = ?", (fmt.somar_dias(fmt.hoje(), -1) + " 22:00:00",) * 2)
        self.assertEqual(self.point.aplicar(c["id"], Resposta(None, "Sem conexão")), "enviando")             # sem internet: continua
        self.assertEqual([x["id"] for x in self.point.no_caminho()], [c["id"]])
        self.assertEqual(self.point.aplicar(c["id"], nao_achou), "conferir")                                 # ninguém sabe: pergunta
        self.assertEqual([x["id"] for x in self.point.sem_venda()], [c["id"]])
        self.assertIn("aplicativo deles", self.point.obter(c["id"])["mensagem"])
        self.assertEqual(self.aprovar(c), "aprovado")                                                        # e se aparecer, vale

    def test_o_prazo_conta_do_ultimo_envio(self):
        self.provedor.ao_criar = Resposta(None, "Sem conexão")
        c = self.cobrar()
        self.banco.executar("UPDATE point_cobrancas SET criada_em = ?, enviada_em = criada_em", (fmt.hoje() + " 00:00:01",))
        c = self.point.marcar_envio(c["id"])
        self.assertEqual(self.point.aplicar(c["id"], Resposta(None, "", NAO_ACHOU)), "enviando")

    def test_trocar_de_maquininha_nao_esquece_a_cobranca_da_antiga(self):
        c = self.cobrar(1000)
        self.banco.cfg_set("point_terminal_id", "OUTRA__0001")
        self.assertEqual([x["id"] for x in self.point.no_caminho()], [c["id"]])
        self.point.preparar(self.vid, 600, self.credito)                          # a nova está livre

    def test_aprovacao_de_outro_valor_ou_outra_venda_nao_entra(self):
        for mudou in ({"valor_cent": 1}, {"referencia": "outra"}):
            c = self.cobrar()
            r = replace(APROVADO, **{"valor_cent": 1600, "referencia": c["referencia"], **mudou})
            self.assertEqual(self.point.aplicar(c["id"], r), "conferir")
            self.assertIn("outro valor ou outra venda", self.point.obter(c["id"])["mensagem"])
            self.point.conferir_no_olho(c["id"], False)

    def test_a_conta_com_cartao_pendente_e_a_transferida(self):
        self.assertIsNone(self.point.da_venda(self.vid))
        c = self.cobrar()
        self.assertEqual(self.point.da_venda(self.vid)["id"], c["id"])
        origem, destino = self.vender((self.skol, 1), mesa=5), self.vender((self.skol, 1), mesa=6)
        self.banco.executar("UPDATE point_cobrancas SET venda_id = ? WHERE id = ?", (origem, c["id"]))
        self.caixa.transferir_mesa(5, 6)
        self.assertEqual(self.point.obter(c["id"])["venda_id"], destino)       # o cartão vai junto com a conta

    def test_pix_na_maquininha_so_para_quem_liga(self):
        self.assertFalse(self.point.usar_no_recebimento(self.tipo("Pix")))
        self.banco.cfg_set("point_pix", "S")
        self.assertTrue(self.point.usar_no_recebimento(self.tipo("Pix")))
        self.cobrar(forma=self.tipo("Pix"))
        self.assertEqual(self.provedor.criadas[0][3], "qr")

    def test_aprovou_no_meio_do_cancelamento_vale_a_aprovacao(self):
        c = self.cobrar()
        self.point.aplicar(c["id"], Resposta("cancelado", order_id="ORD1"))
        self.assertEqual(self.point.aplicar(c["id"], Resposta("na_maquininha", order_id="ORD1")), "cancelado")     # não volta atrás
        self.assertEqual(self.aprovar(c), "aprovado")
        self.assertEqual([x["id"] for x in self.point.sem_venda()], [c["id"]])
        self.assertEqual(self.point.aplicar(c["id"], Resposta("cancelado", order_id="ORD1")), "aprovado")

    def test_aprovada_longe_do_caixa_entra_na_conta_certa(self):
        c = self.cobrar()
        with self.assertRaisesRegex(ErroNegocio, "aprovado"):
            self.point.lancar(c["id"])
        self.aprovar(c)
        pid = self.point.lancar(c["id"])
        self.assertEqual(self.point.lancar(c["id"]), pid)                         # chamar de novo não lança outra vez
        pagamentos = self.caixa.pagamentos(self.vid)
        self.assertEqual([(p["id"], p["valor_cent"]) for p in pagamentos], [(pid, 1600)])
        self.assertEqual(self.point.do_pagamento(pid)["id"], c["id"])
        self.assertEqual(self.point.sem_venda(), [])

    def test_conta_encerrada_ou_ja_paga_nao_perde_o_dinheiro(self):
        c = self.cobrar()
        self.aprovar(c)
        dinheiro = self.caixa.adicionar_pagamento(self.vid, self.tipo("Dinheiro"), 1600)
        with self.assertRaisesRegex(ErroNegocio, "já recebeu de outro jeito"):
            self.point.lancar(c["id"])
        self.assertEqual([p["id"] for p in self.caixa.pagamentos(self.vid)], [dinheiro])      # nada ficou pela metade
        self.caixa.fechar(self.vid)
        with self.assertRaisesRegex(ErroNegocio, "já foi encerrada"):
            self.point.lancar(c["id"])
        self.assertEqual([x["id"] for x in self.point.sem_venda()], [c["id"]])

    def test_pagamento_removido_volta_a_pendencia_e_pode_devolver(self):
        c = self.cobrar()
        self.aprovar(c)
        pid = self.point.lancar(c["id"])
        self.assertIn("ainda está na venda", self.point.pode_devolver(self.point.obter(c["id"])))
        self.caixa.remover_pagamento(pid)
        c = self.point.obter(c["id"])
        self.assertIsNone(c["pagamento_id"])
        self.assertEqual(self.point.pode_devolver(c), "")
        self.assertEqual(self.point.aplicar(c["id"], self.point.devolver(c)), "devolvido")
        self.assertEqual(self.provedor.devolvidas, ["ORD1"])
        self.assertEqual(self.point.sem_venda(), [])
        self.assertIn("aprovado", self.point.pode_devolver(self.point.obter(c["id"])))        # uma vez só

    def test_maquininha_muda_e_o_operador_olha_nela(self):
        c = self.cobrar()
        self.assertEqual(self.point.aplicar(c["id"], Resposta("conferir", order_id="ORD1")), "conferir")
        self.assertEqual([x["id"] for x in self.point.sem_venda()], [c["id"]])
        self.assertEqual(self.point.conferir_no_olho(c["id"], True), "aprovado")
        self.assertEqual(self.point.conferir_no_olho(c["id"], False), "aprovado")            # já decidido
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM auditoria_eventos WHERE acao = 'aprovada_no_olho'"), 1)
        self.point.lancar(c["id"])

    def test_separa_o_confirmado_do_lancado_a_mao(self):
        c = self.cobrar(1000)
        self.aprovar(c)
        self.point.lancar(c["id"])
        self.caixa.adicionar_pagamento(self.vid, self.tipo("Cartão Débito"), 400)
        self.caixa.adicionar_pagamento(self.vid, self.tipo("Dinheiro"), 200)
        turno = self.banco.valor("SELECT id FROM turnos WHERE fechado_em IS NULL")
        self.assertEqual(self.point.do_turno(turno), {"confirmado_cent": 1000, "confirmados": 1, "a_mao_cent": 400, "a_mao": 1})
        self.banco.executar("UPDATE point_cobrancas SET confirmada_por = 1")               # quem disse foi o operador, não o Mercado Pago
        self.assertEqual(self.point.do_turno(turno)["a_mao_cent"], 1400)

    def test_ligar_a_maquininha_muda_o_modo_uma_vez(self):
        self.assertFalse(self.point.ligar_terminal(Terminal(TERMINAL, "PDV")))
        self.assertTrue(self.point.ligar_terminal(Terminal(TERMINAL, "STANDALONE")))
        self.assertEqual(self.provedor.modos, [(TERMINAL, True)])

    def test_venda_com_cartao_aprovado_nao_se_apaga_como_teste(self):
        from src.controllers.vendas_teste_controller import VendasTesteController
        c = self.cobrar()
        self.aprovar(c)
        self.point.lancar(c["id"])
        self.caixa.fechar(self.vid)
        venda = self.caixa.obter(self.vid)
        candidatas = VendasTesteController(self.banco).candidatas(venda["fechada_em"][:10], venda["fechada_em"][:10])
        self.assertIn("maquininha", next(v for v in candidatas if v["id"] == self.vid)["bloqueio"])


class BaseTela(BaseCaixaQt):
    """O caixa de verdade na tela, com a maquininha de mentira respondendo na hora."""

    def setUp(self):
        super().setUp()
        ligar(self.banco)
        self.banco.executar("UPDATE tipos_pagamento SET acrescimo_cent = 0")
        self.provedor = ProvedorFalso()
        # O Mercado Pago é trocado na ponta: quem ler o Access Token (banco) na linha da rede falha aqui, como falharia na loja.
        for alvo, nome, valor in ((point_controller, "MercadoPagoPoint", lambda _ficha: self.provedor), (tela.Rede, "sincrona", True)):
            troca = mock.patch.object(alvo, nome, valor)
            troca.start()
            self.addCleanup(troca.stop)
        self.abrir_turno()
        self.novo_produto("SKOL", 800, codigo="10")
        self.j = self.janela()
        self.lancar(self.j, "10", "2")                   # 16,00

    def receber(self, roteiro, forma="Cartão Crédito", valor="16,00"):
        self.j.cmb_forma.setCurrentIndex(self.j.cmb_forma.findText(forma))
        self.j.ent_valor.setText(valor)
        with mock.patch.object(tela.JanelaCobrancaCartao, "exec", roteiro):
            self.j.receber()

    def pagamentos(self, venda=None):
        return [(p["valor_cent"], p["id"]) for p in self.banco.todos(
            "SELECT * FROM pagamentos_venda WHERE venda_id = ? ORDER BY id", (venda or self.j.venda_id,))]

    def cobranca(self):
        return dict(self.banco.um("SELECT * FROM point_cobrancas ORDER BY id DESC LIMIT 1"))

    def descartar(self, janela):
        """Fecha e destrói no fim do teste. Janela sem pai só fechada morre depois do QApplication e derruba o processo ao sair."""
        self.addCleanup(janela.deleteLater)
        self.addCleanup(janela.close)

    def tirar_pagamento(self, devolve=False):
        self.j.dialogos.confirmacoes = [True, devolve]             # tirar mesmo assim? devolver agora?
        self.j.remover_pagamento()

    @staticmethod
    def a_vista(janela):
        return {chave for chave, botao in janela.botoes.items() if not botao.isHidden()}


class TesteCaixaComMaquininha(BaseTela):
    def test_dinheiro_e_maquininha_desligada_nao_abrem_nada(self):
        def nunca(_janela):
            raise AssertionError("não era para abrir")
        self.receber(nunca, "Dinheiro")
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        self.j.remover_pagamento()
        self.banco.cfg_set("point_ativa", "N")
        self.receber(nunca)
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        self.assertEqual(self.provedor.criadas, [])

    def test_manda_espera_e_so_recebe_quando_aprova(self):
        def roteiro(janela):
            self.assertEqual(self.a_vista(janela), {"mandar", "lancar", "sair"})
            janela.botoes["mandar"].click()
            self.assertEqual((janela.estado, self.pagamentos()), ("esperando", []))
            self.assertEqual(self.a_vista(janela), {"depois", "lancar", "sair"})
            janela.consultar()
            self.assertIn("já pode passar", janela.lbl_estado.text())
            self.provedor.ao_consultar = APROVADO
            janela.consultar()
            self.assertEqual(janela.resultado, "aprovado")
            return janela.result()
        self.receber(roteiro)
        (valor, pid), = self.pagamentos()
        c = self.cobranca()
        self.assertEqual((valor, c["pagamento_id"], c["situacao"], self.provedor.criadas[0][3]), (1600, pid, "aprovado", "credit_card"))
        self.assertTrue(self.j.btn_maquininha.isHidden())

    def test_so_lancar_no_sistema_nao_chama_a_maquininha(self):
        self.receber(lambda janela: janela.botoes["lancar"].click())
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        self.assertEqual((self.provedor.criadas, self.contar("point_cobrancas")), ([], 0))

    def test_voltar_nao_recebe(self):
        self.receber(lambda janela: janela.reject())
        self.assertEqual(self.pagamentos(), [])

    def test_recusado_tenta_de_novo_com_cobranca_nova(self):
        def roteiro(janela):
            janela.mandar()
            self.provedor.ao_consultar = Resposta("recusado", "Saldo ou limite insuficiente.", order_id="ORD1")
            janela.consultar()
            self.assertEqual((janela.estado, janela.lbl_dica.text()), ("falhou", "Saldo ou limite insuficiente."))
            self.provedor.ao_criar = APROVADO
            janela.botoes["mandar"].click()
        self.receber(roteiro)
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        self.assertNotEqual(self.provedor.criadas[0][1], self.provedor.criadas[1][1])

    def test_sem_internet_repete_a_mesma_cobranca(self):
        def roteiro(janela):
            self.provedor.ao_criar = Resposta(None, "Sem conexão com o Mercado Pago (ConnectionError).")
            janela.mandar()
            self.assertEqual(janela.estado, "sem_resposta")
            self.provedor.ao_criar = APROVADO
            janela.mandar()
        self.receber(roteiro)
        self.assertEqual(self.provedor.criadas[0], self.provedor.criadas[1])
        self.assertEqual((len(self.pagamentos()), self.contar("point_cobrancas")), (1, 1))

    def test_cancelar_solta_a_maquininha_antes_de_seguir(self):
        def roteiro(janela):
            janela.mandar()
            janela.botoes["lancar"].click()              # mudou de ideia: lança à mão, mas cancela a cobrança antes
        self.receber(roteiro)
        self.assertEqual(len(self.provedor.canceladas), 1)
        self.assertEqual(([v for v, _ in self.pagamentos()], self.cobranca()["situacao"]), ([1600], "cancelado"))

    def test_aprovou_enquanto_cancelava_vale_o_cartao(self):
        def roteiro(janela):
            janela.mandar()
            self.provedor.ao_cancelar = Resposta("na_maquininha", order_id="ORD1", cancelando=True)
            janela.reject()
            self.assertEqual((janela.estado, self.a_vista(janela)), ("cancelando", set()))
            self.provedor.ao_consultar = APROVADO
            janela.consultar()
        self.receber(roteiro)
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])

    def test_maquininha_que_nao_cancela_daqui_diz_o_que_fazer(self):
        def roteiro(janela):
            janela.mandar()
            self.provedor.ao_cancelar = Resposta("erro", "", "cannot_cancel_order")
            janela.reject()
            self.assertEqual((janela.estado, self.a_vista(janela)), ("presa", {"lancar", "sair"}))
            self.assertIn("Cancele nela", janela.lbl_dica.text())
            janela.consultar()                           # continua olhando
            self.assertEqual(janela.estado, "presa")
            self.provedor.ao_consultar = Resposta("cancelado", "Cancelado na maquininha.", order_id="ORD1")
            janela.consultar()
            self.assertEqual(janela.resultado, "voltar")
        self.receber(roteiro)
        self.assertEqual((self.pagamentos(), self.cobranca()["situacao"]), ([], "cancelado"))

    def test_leva_ate_o_cliente_e_o_pagamento_entra_na_conta_certa(self):
        """A boate: a maquininha vai ao quarto, o caixa atende outra pessoa e o cartão entra na conta de quem pagou."""
        self.receber(lambda janela: (janela.mandar(), janela.botoes["depois"].click()))
        primeira = self.j.venda_id
        self.assertEqual(self.pagamentos(), [])
        self.assertIn("16,00 esperando", self.j.btn_maquininha.text())
        self.assertFalse(self.j.btn_maquininha.isHidden())
        self.banco.executar("UPDATE vendas SET modalidade = 'mesa', comanda = 1, posicao = 12 WHERE id = ?", (primeira,))
        self.j.venda_id = None
        self.lancar(self.j, "10")
        self.assertNotEqual(self.j.venda_id, primeira)
        self.provedor.ao_consultar = APROVADO
        self.j.vigia_maquininha.olhar()
        self.assertEqual([v for v, _ in self.pagamentos(primeira)], [1600])
        self.assertEqual(self.pagamentos(), [])
        self.assertIn("16,00 em Comanda 12. Conta paga: só falta fechar.", self.j.lbl_status.text())
        self.assertTrue(self.j.btn_maquininha.isHidden())

    def test_parte_da_conta_paga_longe_diz_quanto_falta(self):
        self.receber(lambda janela: (janela.mandar(), janela.deixar_para_depois()), valor="10,00")
        self.provedor.ao_consultar = APROVADO
        self.j.vigia_maquininha.olhar()
        self.assertIn("10,00 em Balcão. Falta R$ 6,00.", self.j.lbl_status.text())

    def test_sem_internet_diz_que_nada_saiu_e_lanca_a_mao(self):
        def roteiro(janela):
            self.provedor.ao_criar = Resposta("erro", "Sem internet no caixa: a cobrança não saiu daqui.", SEM_CONEXAO)
            janela.mandar()
            self.assertEqual((janela.estado, self.a_vista(janela)), ("falhou", {"mandar", "lancar", "sair"}))
            self.assertIn("não saiu daqui", janela.lbl_dica.text())
            janela.botoes["lancar"].click()
        self.receber(roteiro)
        self.assertEqual(([v for v, _ in self.pagamentos()], self.cobranca()["situacao"]), ([1600], "erro"))
        self.assertTrue(self.j.btn_maquininha.isHidden())                          # nada fica para resolver

    def test_vigia_continua_depois_de_um_erro_e_uma_cobranca_nao_esconde_a_outra(self):
        self.receber(lambda janela: (janela.mandar(), janela.deixar_para_depois()))
        vigia = self.j.vigia_maquininha
        with mock.patch.object(PointController, "no_caminho", side_effect=OSError("banco ocupado")), self.assertLogs("pdv.maquininha"):
            vigia.olhar()
        self.assertTrue(vigia._relogio.isActive())
        point, boa = self.j.point, self.cobranca()
        point.desistir(boa["id"])
        ruim = point.marcar_envio(point.preparar(self.j.venda_id, 100, self.tipo("Cartão Crédito"))["id"])
        point.aplicar(ruim["id"], Resposta("enviada", order_id="ORD-RUIM"))
        self.banco.executar("UPDATE point_cobrancas SET desistiu = 0, order_id = 'ORD-BOA' WHERE id = ?", (boa["id"],))

        def consultar(order_id):
            if order_id == "ORD-RUIM":
                raise AttributeError("resposta estranha")
            return replace(APROVADO, order_id=order_id, valor_cent=1600, referencia=boa["referencia"])
        with mock.patch.object(self.provedor, "consultar", consultar), self.assertLogs("pdv.maquininha"):
            vigia.olhar()
        self.assertEqual(([v for v, _ in self.pagamentos()], point.obter(ruim["id"])["situacao"]), ([1600], "enviada"))

    def test_recusado_longe_do_caixa_avisa(self):
        self.receber(lambda janela: (janela.mandar(), janela.deixar_para_depois()))
        self.provedor.ao_consultar = Resposta("recusado", "O banco do cartão recusou.", order_id="ORD1")
        self.j.vigia_maquininha.olhar()
        self.assertIn("não passou. O banco do cartão recusou.", self.j.lbl_status.text())
        self.assertEqual(self.pagamentos(), [])

    def test_sem_cobranca_para_tras_a_vigia_nao_usa_a_internet(self):
        with mock.patch.object(PointController, "consultar") as consultar:
            self.j.vigia_maquininha.olhar()
        consultar.assert_not_called()
        self.assertFalse(self.j.vigia_maquininha._relogio.isActive())

    def test_aprovada_depois_de_desistir_fica_para_resolver(self):
        def roteiro(janela):
            janela.mandar()
            self.provedor.ao_cancelar = Resposta(None, "Sem conexão")
            janela.botoes["lancar"].click()
            self.assertEqual(janela.estado, "presa")
            janela.botoes["lancar"].click()              # lança assim mesmo
        self.receber(roteiro)
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        self.provedor.ao_cancelar = APROVADO
        self.j.vigia_maquininha.olhar()
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])            # não entrou de novo na conta
        self.assertIn("resolver (1)", self.j.btn_maquininha.text())
        self.assertIn("depois que você desistiu", self.j.lbl_status.text())

    def test_divisao_por_item_passa_na_maquininha_e_nao_deixa_para_depois(self):
        def roteiro(janela):
            janela.mandar()
            self.assertEqual(self.a_vista(janela), {"lancar", "sair"})       # sem "levar": o pagamento casa com os itens na hora
            self.provedor.ao_consultar = APROVADO
            janela.consultar()
        item = self.banco.valor("SELECT id FROM itens_venda WHERE venda_id = ?", (self.j.venda_id,))
        self.j.cmb_forma.setCurrentIndex(self.j.cmb_forma.findText("Cartão Crédito"))
        self.j.dialogos.escolhas = [item, "ok"]
        self.j.dialogos.textos = ["1"]
        self.j.dialogos.confirmacoes = [True]
        with mock.patch.object(tela.JanelaCobrancaCartao, "exec", roteiro):
            self.j.pagar_itens()
        (valor, pid), = self.pagamentos()
        self.assertEqual((valor, self.cobranca()["pagamento_id"], self.provedor.criadas[0][0]), (800, pid, 800))
        self.assertEqual(self.contar("pagamentos_itens"), 1)

    def test_conferir_na_maquininha(self):
        def roteiro(janela):
            janela.mandar()
            self.provedor.ao_consultar = Resposta("conferir", order_id="ORD1")
            janela.consultar()
            self.assertEqual(self.a_vista(janela), {"aprovou", "nao"})
            janela.reject()                              # tem de dizer se aprovou: Esc não some com a pergunta
            self.assertEqual(janela.estado, "conferir")
            janela.botoes["aprovou"].click()
        self.receber(roteiro)
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])


    def test_tirar_o_pagamento_avisa_e_oferece_devolver(self):
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        self.j.dialogos.confirmacoes = [False]
        self.j.remover_pagamento()
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        self.tirar_pagamento()                                     # tira e deixa a devolução para depois
        self.assertEqual((self.pagamentos(), self.provedor.devolvidas), ([], []))
        self.assertIn("Resolva em Operações > Maquininha", self.j.lbl_status.text())
        self.assertIn("resolver (1)", self.j.btn_maquininha.text())

    def test_tirar_e_devolver_na_hora(self):
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        self.tirar_pagamento(devolve=True)
        self.assertEqual((self.provedor.devolvidas, self.cobranca()["situacao"]), (["ORD1"], "devolvido"))
        self.assertIn("devolvidos no cartão", self.j.lbl_status.text())
        self.assertTrue(self.j.btn_maquininha.isHidden())

    def test_devolucao_que_falha_fica_para_resolver(self):
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        self.provedor.ao_devolver = Resposta(None, "Sem conexão com o Mercado Pago (Timeout).")
        self.tirar_pagamento(devolve=True)
        self.assertEqual(self.cobranca()["situacao"], "aprovado")
        self.assertIn("Sem conexão", self.j.dialogos.erros[0])
        self.assertIn("resolver (1)", self.j.btn_maquininha.text())

    def test_devolver_pede_supervisor_para_quem_nao_pode(self):
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        with mock.patch.object(self.ctx.acesso, "pode", return_value=False), \
                mock.patch.object(self.j, "_pedir_supervisor", return_value=False) as supervisor:
            self.tirar_pagamento(devolve=True)
        supervisor.assert_called_once()
        self.assertEqual((self.provedor.devolvidas, self.cobranca()["situacao"]), ([], "aprovado"))

    def cancelar_venda(self, *confirmacoes, roteiro=None):
        self.j.dialogos.confirmacoes = list(confirmacoes)
        with mock.patch.object(self.j, "_pedir_motivo", return_value="teste"), \
                mock.patch.object(tela.JanelaCobrancaCartao, "exec", roteiro or (lambda _j: self.fail("não era para abrir"))):
            self.j.cancelar_venda()

    def test_venda_cancelada_com_cartao_aprovado_fica_para_devolver(self):
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        venda = self.j.venda_id
        self.cancelar_venda(True, False)
        self.assertEqual(self.banco.valor("SELECT status FROM vendas WHERE id = ?", (venda,)), "cancelada")
        self.assertIn("16,00 continua cobrado", self.j.lbl_status.text())
        point = self.j.point
        self.assertEqual([c["id"] for c in point.sem_venda()], [self.cobranca()["id"]])
        self.assertEqual(point.pode_devolver(self.cobranca()), "")

    def test_cancelar_a_venda_devolve_na_hora(self):
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        self.cancelar_venda(True, True)
        self.assertEqual((self.provedor.devolvidas, self.cobranca()["situacao"]), (["ORD1"], "devolvido"))

    def deixar_na_maquininha(self):
        self.receber(lambda janela: (janela.mandar(), janela.deixar_para_depois()))

    def test_conta_com_cartao_na_maquininha_nao_recebe_em_dinheiro_sem_cancelar(self):
        self.deixar_na_maquininha()

        def roteiro(janela):
            self.assertEqual((janela.estado, janela.valor_cent), ("esperando", 1600))
            self.assertEqual(self.pagamentos(), [])
            janela.reject()
        self.receber(roteiro, "Dinheiro", "20,00")
        self.assertEqual((self.provedor.canceladas, self.cobranca()["situacao"]), (["ORD1"], "cancelado"))
        self.assertEqual([v for v, _ in self.pagamentos()], [2000])            # e o dinheiro entra, como ele queria

    def test_sem_access_token_a_conta_presa_ainda_pode_receber(self):
        self.receber(lambda janela: (janela.mandar(), janela.deixar_para_depois()))
        self.banco.cfg_set("pix_mp_token", "")

        def roteiro(janela):
            self.assertEqual((janela.estado, self.a_vista(janela)), ("presa", {"lancar", "sair"}))
            self.assertIn("Falta o Access Token", janela.lbl_dica.text())
            janela.botoes["sair"].click()
        with mock.patch.object(point_controller, "MercadoPagoPoint", MercadoPagoPoint):
            self.receber(roteiro, "Dinheiro")
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])

    def test_conta_que_o_cartao_ja_pagou_nao_recebe_de_novo(self):
        self.deixar_na_maquininha()

        def roteiro(janela):
            self.provedor.ao_consultar = APROVADO
            janela.consultar()
        self.receber(roteiro, "Dinheiro", "16,00")
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        self.assertEqual(self.cobranca()["pagamento_id"], self.pagamentos()[0][1])
        self.assertIn("lançado. Confira", self.j.lbl_status.text())

    def test_cancelar_a_venda_resolve_antes_o_cartao_que_esta_na_maquininha(self):
        self.deixar_na_maquininha()
        venda = self.j.venda_id
        self.cancelar_venda(roteiro=lambda janela: janela.deixar_para_depois())
        self.assertEqual(self.banco.valor("SELECT status FROM vendas WHERE id = ?", (venda,)), "aberta")
        self.cancelar_venda(True, roteiro=lambda janela: janela.reject())
        self.assertEqual(self.banco.valor("SELECT status FROM vendas WHERE id = ?", (venda,)), "cancelada")
        self.assertEqual(self.cobranca()["situacao"], "cancelado")

    def test_programa_que_caiu_no_meio_volta_a_acompanhar(self):
        """A luz caiu com a cobrança na maquininha: ao abrir o caixa de novo, o cartão aprovado entra na conta."""
        self.deixar_na_maquininha()
        venda = self.j.venda_id
        self.j.vigia_maquininha.parar()
        self.provedor.ao_consultar = APROVADO
        outra = self.janela()
        outra.vigia_maquininha.olhar()
        self.assertEqual([v for v, _ in self.pagamentos(venda)], [1600])

    def test_pix_na_maquininha_nao_cobra_duas_vezes_com_o_pix_da_tela(self):
        self.banco.cfg_set("point_pix", "S")
        self.banco.cfg_set("pix_integrado", "S")
        from src.controllers.pix_controller import PixController
        with mock.patch.object(self.j, "_cobrar_pix", return_value=1) as na_tela, mock.patch.object(PixController, "vincular"):
            self.receber(lambda _janela: self.fail("o Pix já foi cobrado na tela"), "Pix")
        na_tela.assert_called_once()
        self.assertEqual(([v for v, _ in self.pagamentos()], self.provedor.criadas), ([1600], []))


class TesteTelaCobrancas(BaseTela):
    def abrir(self, autoriza=True, confirma=True):
        self.pedidos = []
        janela = tela.JanelaCobrancas(self.j.point, self.j._turno()["id"], lambda m: self.pedidos.append(m) or autoriza,
                                      lambda _t, _p: confirma, self.j)
        self.addCleanup(janela.close)
        return janela

    def test_mostra_o_turno_e_devolve_so_com_supervisor(self):
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        janela = self.abrir()
        self.assertIn("16,00 confirmados pela maquininha (1)", janela.resumo.text())
        self.assertEqual([janela.tabela.item(0, c).text() for c in (1, 2, 3, 4)], ["Balcão", "R$ 16,00", "Crédito Visa", "Aprovado"])
        self.assertFalse(janela.botoes["devolver"].isEnabled())                # o pagamento ainda está na venda
        self.tirar_pagamento()
        janela.recarregar()
        self.assertIn("1 para resolver", janela.aviso.text())
        self.assertTrue(janela.botoes["lancar"].isEnabled())
        negada = self.abrir(autoriza=False)
        self.assertIn("aprovado", negada.point.obter(self.cobranca()["id"])["situacao"])
        negada.devolver()
        self.assertEqual((self.provedor.devolvidas, len(self.pedidos)), ([], 1))
        janela = self.abrir()
        janela.devolver()
        self.assertEqual((len(self.provedor.devolvidas), self.cobranca()["situacao"]), (1, "devolvido"))
        self.assertIn("devolvidos", janela.aviso.text())
        self.assertFalse(janela.botoes["devolver"].isEnabled())

    def test_poe_na_conta_a_que_ficou_solta(self):
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        self.tirar_pagamento()
        janela = self.abrir()
        janela.lancar()
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        self.assertTrue(janela.aviso.isHidden())

    def test_a_que_ficou_sem_resposta_se_resolve_na_lista(self):
        for aprovou, esperado in ((True, "aprovado"), (False, "recusado")):
            self.receber(lambda janela: (janela.mandar(), janela.deixar_para_depois()))
            self.provedor.ao_consultar = Resposta("conferir", order_id="ORD1")
            self.j.vigia_maquininha.olhar()
            self.assertIn("não disse se aprovou", self.j.lbl_status.text())
            janela = self.abrir()
            self.assertEqual((janela.botoes["lancar"].text(), janela.botoes["cancelar"].text()), ("Aprovou: pôr na conta", "Não aprovou"))
            janela.lancar() if aprovou else janela.cancelar()
            self.assertEqual((self.cobranca()["situacao"], len(self.pagamentos())), (esperado, int(aprovou)))
            self.j.recarregar()                          # o caixa faz isso ao fechar a lista
            if aprovou:
                self.tirar_pagamento()
            self.provedor.ao_consultar = Resposta("na_maquininha", order_id="ORD1")

    def test_conferir_a_que_se_perdeu_pergunta_ao_operador(self):
        self.provedor.ao_criar = Resposta(None, "Sem conexão")
        self.receber(lambda janela: (janela.mandar(), janela.reject()))
        self.provedor.ao_procurar = Resposta(None, "O Mercado Pago não disse se a cobrança chegou à maquininha.", NAO_ACHOU)
        janela = self.abrir()
        janela.conferir()
        self.assertEqual((janela.aviso.text(), self.cobranca()["situacao"]), (self.provedor.ao_procurar.mensagem, "enviando"))
        self.banco.executar("UPDATE point_cobrancas SET enviada_em = ?", (fmt.somar_dias(fmt.hoje(), -1) + " 22:00:00",))
        janela.conferir()
        self.assertEqual((self.cobranca()["situacao"], janela.botoes["cancelar"].text()), ("conferir", "Não aprovou"))
        self.assertIn("1 para resolver", janela.aviso.text())

    def test_erro_ao_devolver_nao_some_com_o_dinheiro(self):
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        self.tirar_pagamento()
        for resposta in (Resposta(None, "Sem conexão com o Mercado Pago."), Resposta("erro", "O Mercado Pago recusou: prazo vencido")):
            self.provedor.ao_devolver = resposta
            janela = self.abrir()
            janela.devolver()
            self.assertEqual((janela.aviso.text(), self.cobranca()["situacao"]), (resposta.mensagem, "aprovado"))


class TesteEscolher(BaseTela):
    def test_escolhe_e_avisa_para_religar(self):
        self.provedor.lista = [Terminal("NEWLAND_N950__AAA0001", "PDV"), Terminal(TERMINAL, "STANDALONE")]
        janela = tela.EscolherMaquininha(self.j.point, TERMINAL, self.j)
        self.addCleanup(janela.close)
        self.assertEqual([janela.lista.item(i).text() for i in range(2)],
                         ["N950, final 0001   já ligada ao caixa", "N950, final 3324   avulsa"])
        self.assertEqual(janela.lista.currentRow(), 1)
        janela.ligar()
        self.assertEqual((janela.escolhida.id, self.provedor.modos), (TERMINAL, [(TERMINAL, True)]))
        self.assertIn("desligue e ligue", janela.recado.text())

    def test_sem_access_token_diz_o_que_falta(self):
        self.banco.cfg_set("pix_mp_token", "")
        with mock.patch.object(point_controller, "MercadoPagoPoint", MercadoPagoPoint):
            janela = tela.EscolherMaquininha(self.j.point, "", self.j)
        self.addCleanup(janela.close)
        self.assertIn("Falta o Access Token", janela.recado.text())

    def test_conta_sem_maquininha_e_sem_internet(self):
        self.provedor.lista = []
        janela = tela.EscolherMaquininha(self.j.point, "", self.j)
        self.addCleanup(janela.close)
        self.assertIn("Nenhuma maquininha", janela.recado.text())
        self.assertFalse(janela.btn_ligar.isEnabled())
        with mock.patch.object(self.provedor, "terminais", side_effect=ErroPoint("Sem conexão com o Mercado Pago (Timeout).")):
            outra = tela.EscolherMaquininha(self.j.point, "", self.j)
        self.addCleanup(outra.close)
        self.assertIn("Sem conexão", outra.recado.text())


class BaseRedeNoutraLinha(BaseTela):
    """O mesmo caminho com a rede de verdade noutra linha: a tela não trava e a resposta volta para a linha da tela."""

    def setUp(self):
        super().setUp()
        for alvo, nome, valor in ((tela.Rede, "sincrona", False), (tela, "CONSULTA_S", 0.05)):
            troca = mock.patch.object(alvo, nome, valor)
            troca.start()
            self.addCleanup(troca.stop)

    def ate(self, condicao, segundos=8):
        fim = time.monotonic() + segundos
        while not condicao() and time.monotonic() < fim:
            self.aplicacao.processEvents()
            time.sleep(0.01)
        self.assertTrue(condicao())


class TesteRedeNoutraLinha(BaseRedeNoutraLinha):
    def janela_aberta(self):
        janela = tela.JanelaCobrancaCartao(self.j.point, self.j.venda_id, self.tipo("Cartão Crédito"), 1600, "Cartão Crédito", self.j)
        janela.show()
        self.addCleanup(janela._rede.parar)
        self.addCleanup(janela.deleteLater)
        return janela

    def test_manda_consulta_e_fecha_sozinha(self):
        linhas = set()
        original = self.provedor.consultar

        def consultar(order_id):
            linhas.add(threading.current_thread().name)
            return original(order_id)
        self.provedor.consultar = consultar
        janela = self.janela_aberta()
        janela.mandar()
        self.assertEqual(janela.estado, "enviando")
        self.ate(lambda: janela.estado == "esperando" and "já pode passar" in janela.lbl_estado.text())
        self.provedor.ao_consultar = APROVADO
        self.ate(lambda: janela.estado == "fim")
        self.assertEqual((janela.resultado, janela.isVisible()), ("aprovado", False))
        self.assertTrue(all(nome.startswith("maquininha") for nome in linhas), linhas)

    def test_esc_enquanto_ainda_estava_mandando(self):
        solta = threading.Event()
        self.addCleanup(solta.set)
        original = self.provedor.criar

        def criar(*a, **k):
            solta.wait(5)
            return original(*a, **k)
        self.provedor.criar = criar
        janela = self.janela_aberta()
        janela.mandar()
        janela.reject()
        self.assertEqual((janela.estado, janela.lbl_estado.text()), ("enviando", "Cancelando…"))
        solta.set()
        self.ate(lambda: janela.estado == "fim")
        self.assertEqual((janela.resultado, len(self.provedor.canceladas), self.cobranca()["situacao"]), ("voltar", 1, "cancelado"))


class TestePontaAPonta(BaseRedeNoutraLinha):
    """Tudo de verdade, menos o Mercado Pago: a tela do caixa, a rede noutra linha, a classe que fala com a API e um servidor de mentira
    com as regras da documentação."""

    def setUp(self):
        super().setUp()
        self.mp = ServidorPoint()
        for alvo, nome, valor in ((point_controller, "MercadoPagoPoint", lambda ficha: MercadoPagoPoint(ficha, self.mp)),
                                  (tela, "VIGIA_S", 0.05)):
            troca = mock.patch.object(alvo, nome, valor)
            troca.start()
            self.addCleanup(troca.stop)

    def na_tela(self, roteiro):
        def executar(janela):
            janela.show()
            roteiro(janela)
            self.ate(lambda: janela.estado == "fim")
        return executar

    def mandar(self, janela):
        janela.botoes["mandar"].click()
        self.ate(lambda: janela.estado == "esperando")

    def test_escolhe_a_maquininha_cobra_e_devolve(self):
        escolher = tela.EscolherMaquininha(self.j.point, "", self.j)
        self.addCleanup(escolher.close)
        self.ate(lambda: escolher.lista.count() == 1)
        escolher.ligar()
        self.ate(lambda: "desligue e ligue" in escolher.recado.text())
        self.assertEqual((escolher.escolhida.id, self.mp.modos[TERMINAL]), (TERMINAL, "PDV"))

        def paga(janela):
            self.mandar(janela)
            self.mp.mudar("at_terminal")
            self.ate(lambda: "já pode passar" in janela.lbl_estado.text())
            self.mp.mudar("processed")
        self.receber(self.na_tela(paga))
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])
        order, cobranca = self.mp.ultima(), self.cobranca()
        self.assertEqual((order["external_reference"], order["expiration_time"], order["config"]["payment_method"]),
                         (cobranca["referencia"], "PT30M", {"default_type": "credit_card"}))
        self.assertEqual((order["transactions"]["payments"][0]["amount"], order["config"]["point"]),
                         ("16.00", {"terminal_id": TERMINAL, "print_on_terminal": "seller_ticket"}))
        self.assertEqual((cobranca["situacao"], cobranca["order_id"], cobranca["bandeira"]), ("aprovado", order["id"], "debvisa"))
        self.tirar_pagamento(devolve=True)
        self.assertEqual((self.mp.ultima()["status"], self.cobranca()["situacao"], self.pagamentos()), ("refunded", "devolvido", []))

    def test_vai_ate_o_quarto_e_o_cartao_entra_sozinho(self):
        self.receber(self.na_tela(lambda janela: (self.mandar(janela), janela.botoes["depois"].click())))
        self.assertEqual(self.pagamentos(), [])
        self.mp.mudar("at_terminal")
        self.mp.mudar("processed")
        self.ate(lambda: len(self.pagamentos()) == 1)
        self.assertIn("Conta paga", self.j.lbl_status.text())
        self.ate(lambda: not self.j.vigia_maquininha._relogio.isActive())           # nada pendente: para de perguntar

    def test_cliente_desistiu_e_pagou_em_dinheiro(self):
        self.receber(self.na_tela(lambda janela: (self.mandar(janela), janela.botoes["depois"].click())))

        def retoma(janela):
            self.assertEqual(janela.estado, "esperando")                            # a mesma cobrança volta à tela
            janela.botoes["sair"].click()
        self.receber(self.na_tela(retoma), "Dinheiro")
        self.assertEqual((self.mp.ultima()["status"], len(self.mp.orders)), ("canceled", 1))
        self.assertEqual([v for v, _ in self.pagamentos()], [1600])

    def test_resposta_perdida_e_tentar_de_novo_nao_cobra_duas_vezes(self):
        self.mp.perde_resposta = True

        def insiste(janela):
            janela.botoes["mandar"].click()
            self.ate(lambda: janela.estado == "sem_resposta")
            self.mandar(janela)
            self.mp.mudar("processed")
        self.receber(self.na_tela(insiste))
        self.assertEqual((len(self.mp.orders), [v for v, _ in self.pagamentos()]), (1, [1600]))


class TesteFechamentoEConfiguracoes(BaseTela):
    def test_fechamento_separa_o_confirmado_do_lancado_a_mao(self):
        from src.ui_qt.fechamento_turno import DialogoMaquininha
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar(), valor="10,00")
        self.receber(lambda janela: janela.so_lancar(), "Cartão Débito", "6,00")
        turno = self.j._turno()["id"]
        turnos = self.ctx.turnos
        lancamentos = turnos.maquininha_lancamentos(turno)
        self.assertEqual({(l["valor"], l["confirmado"]) for l in lancamentos}, {(1000, True), (600, False)})
        janela = DialogoMaquininha(turnos.maquininha(turno), lancamentos)
        self.descartar(janela)
        self.assertEqual({janela.tabela.item(i, 4).text() for i in range(2)}, {"Mercado Pago", "À mão"})
        antiga = DialogoMaquininha(turnos.maquininha(turno), [{**l, "confirmado": False} for l in lancamentos])
        self.descartar(antiga)
        self.assertEqual(antiga.tabela.columnCount(), 4)                  # loja sem maquininha ligada: a tela de sempre
        folha = self.ctx.impressao.fechamento(turnos.resumo(turno))
        self.assertRegex(folha, r"Mercado Pago confirmou \(1\) +10,00")
        self.assertRegex(folha, r"Lançado à mão \(1\) +6,00")

    def test_folha_de_quem_nao_usa_continua_igual(self):
        self.receber(lambda janela: janela.so_lancar())
        self.assertNotIn("Mercado Pago", self.ctx.impressao.fechamento(self.ctx.turnos.resumo(self.j._turno()["id"])))

    def test_trocar_o_turno_lembra_do_cartao_solto(self):
        self.assertNotIn("Maquininha", self.j._avisos_turno())
        self.provedor.ao_criar = APROVADO
        self.receber(lambda janela: janela.mandar())
        self.tirar_pagamento()
        self.assertIn("Maquininha: R$ 16,00 aprovados que não estão em venda nenhuma (1)", self.j._avisos_turno())

    def test_trocar_o_turno_lembra_do_cartao_que_esta_com_o_cliente(self):
        self.receber(lambda janela: (janela.mandar(), janela.deixar_para_depois()))
        self.assertIn("Maquininha: R$ 16,00 ainda esperando o cliente", self.j._avisos_turno())

    def test_menu_so_mostra_a_maquininha_para_quem_usa(self):
        self.assertTrue(self.j.acoes["maquininha"].isVisible())
        self.banco.cfg_set("point_ativa", "N")
        self.j._mostrar_maquininha()
        self.assertFalse(self.j.acoes["maquininha"].isVisible())

    def configuracoes(self):
        from src.ui_qt.configuracoes import JanelaConfiguracoes
        janela = JanelaConfiguracoes(self.ctx)
        janela.show()
        self.descartar(janela)
        janela.abrir_assunto("maquininha")
        return janela

    def test_escolhe_nas_configuracoes_e_salva(self):
        for chave in ("point_ativa", "point_terminal_id"):
            self.banco.cfg_set(chave, "")
        janela = self.configuracoes()

        def escolhe(dialogo):
            dialogo.ligar()
            return dialogo.result()
        with mock.patch.object(tela.EscolherMaquininha, "exec", escolhe):
            self.assertTrue(janela.escolher_maquininha())
        campos = janela.campos["config"]
        self.assertEqual((campos["point_terminal_id"].text(), campos["point_ativa"].isChecked()), (TERMINAL, True))
        self.assertEqual(self.banco.cfg("point_terminal_id"), "")                              # só vale depois de salvar

    def test_sem_access_token_leva_ao_lugar_de_colar(self):
        self.banco.cfg_set("pix_mp_token", "")
        janela = self.configuracoes()
        self.assertFalse(janela.escolher_maquininha())
        self.assertIn("Access Token", janela.mensagem.text())
        self.assertTrue(janela.campos["config"]["pix_mp_token"].isVisible())


if __name__ == "__main__":
    unittest.main()
