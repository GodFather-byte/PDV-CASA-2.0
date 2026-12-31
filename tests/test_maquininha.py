"""Maquininha integrada (Point, do Mercado Pago): o valor vai para ela, a venda só recebe o que foi aprovado e nada é cobrado
duas vezes. O servidor do Mercado Pago é simulado (tests/servidor_point.py)."""
from __future__ import annotations

import os
import time
import unittest
from types import SimpleNamespace
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.controllers.config_controller import ConfigController
from src.controllers.maquininha_controller import MaquininhaController
from src.core.erros import ErroNegocio
from src.pagamentos.maquininha import CREDITO, DEBITO, PIX, Resposta, provedor
from src.pagamentos.mercadopago_point import MercadoPagoPoint
from tests.servidor_point import TERMINAL, SemInternet, ServidorPoint
from tests.test_caixa import BaseCaixa
from tests.test_qt_caixa import BaseCaixaQt, QApplication

FALSO = "de-mentira"                       # no lugar do Access Token


class TestePoint(unittest.TestCase):
    def setUp(self):
        self.mp = ServidorPoint()
        self.point = MercadoPagoPoint(f" {FALSO} ", self.mp)

    def test_criar_manda_valor_maquininha_forma_e_chave(self):
        r = self.point.criar(1050, "ref-1", TERMINAL, DEBITO, "WillPDV", 5, True)
        _, _, kw = self.mp.chamadas[0]
        self.assertEqual(kw["headers"]["Authorization"].split(), ["Bearer", FALSO])
        self.assertEqual(kw["headers"]["X-Idempotency-Key"], "ref-1")
        self.assertEqual(kw["json"], {
            "type": "point", "external_reference": "ref-1", "expiration_time": "PT5M",
            "transactions": {"payments": [{"amount": "10.50"}]},
            "config": {"point": {"terminal_id": TERMINAL, "print_on_terminal": "seller_ticket"},
                       "payment_method": {"default_type": "debit_card"}}, "description": "WillPDV"})
        self.assertEqual((r.situacao, r.referencia, r.valor_cent, bool(r.provedor_id)), ("pendente", "ref-1", 1050, True))
        for forma, esperado in ((CREDITO, "credit_card"), (PIX, "qr")):
            self.mp.mudar("canceled")
            self.point.criar(5, f"ref-{forma}", TERMINAL, forma, imprimir=False)
            corpo = self.mp.chamadas[-1][2]["json"]
            self.assertEqual(corpo["config"]["payment_method"]["default_type"], esperado)
            self.assertEqual(corpo["config"]["point"]["print_on_terminal"], "no_ticket")
            self.assertEqual(corpo["transactions"]["payments"][0]["amount"], "0.05")

    def test_traducao_dos_status(self):
        oid = self.point.criar(800, "r", TERMINAL, DEBITO).provedor_id
        for status, esperado in (("created", "pendente"), ("at_terminal", "na_maquininha"), ("processed", "aprovado"),
                                 ("failed", "recusado"), ("canceled", "cancelado"), ("expired", "expirado"),
                                 ("refunded", "estornado"), ("action_required", "conferir"), ("novidade", "pendente")):
            self.mp.mudar(status)
            self.assertEqual(self.point.consultar(oid).situacao, esperado, status)
        self.mp.mudar("failed", "insufficient_amount")
        self.assertIn("saldo", self.point.consultar(oid).mensagem)

    def test_sem_resposta_nunca_vira_resultado(self):
        oid = self.point.criar(800, "r", TERMINAL, DEBITO).provedor_id
        for codigo in (0, 401, 404, 408, 423, 429, 500, 503):
            http = SimpleNamespace(get=lambda *a, codigo=codigo, **k: SimpleNamespace(status_code=codigo, json=lambda: {}))
            self.assertIsNone(MercadoPagoPoint(FALSO, http).consultar(oid).situacao, codigo)
        self.mp.falhas = [SemInternet(), TimeoutError("ReadTimeout")]
        self.assertFalse(self.point.consultar(oid).saiu)
        self.assertTrue(self.point.consultar(oid).saiu)

    def test_reenviar_acha_a_mesma_cobranca(self):
        for repetida in ("mesma", "409"):
            self.mp = ServidorPoint()
            self.point = MercadoPagoPoint(FALSO, self.mp)
            self.mp.repetida, self.mp.perde_resposta = repetida, True
            self.assertIsNone(self.point.criar(800, "ref-9", TERMINAL, DEBITO).situacao)
            r = self.point.criar(800, "ref-9", TERMINAL, DEBITO)
            self.assertEqual((r.situacao, r.referencia, len(self.mp.orders)), ("pendente", "ref-9", 1), repetida)
        self.mp.busca_funciona = False                      # a busca não achou: não sabe, e não "não existe"
        self.assertIsNone(self.point.criar(800, "ref-9", TERMINAL, DEBITO).situacao)

    def test_maquininha_ocupada(self):
        primeira = self.point.criar(800, "a", TERMINAL, DEBITO).provedor_id
        r = self.point.criar(900, "b", TERMINAL, DEBITO)
        self.assertEqual((r.situacao, r.ocupada_por, len(self.mp.orders)), ("ocupada", primeira, 1))

    def test_cancelar_por_modelo(self):
        oid = self.point.criar(800, "a", TERMINAL, DEBITO).provedor_id
        self.assertEqual(self.point.cancelar(oid).situacao, "cancelado")
        oid = self.point.criar(800, "b", TERMINAL, DEBITO).provedor_id
        self.mp.mudar("at_terminal")
        r = self.point.cancelar(oid)                        # Smart: aceitou o pedido, mas ainda não cancelou
        self.assertEqual((r.situacao, r.pediu_cancelar), ("na_maquininha", True))
        self.mp.modelo_cancela = False                      # Pro: só no botão dela
        self.mp.mudar("at_terminal")
        r = self.point.cancelar(oid)
        self.assertEqual((r.situacao, r.pediu_cancelar), ("na_maquininha", False))
        self.mp.mudar("processed")                          # pagou no instante do cancelamento
        self.assertEqual(self.point.cancelar(oid).situacao, "aprovado")

    def test_estornar_uma_vez_so(self):
        oid = self.point.criar(800, "a", TERMINAL, DEBITO).provedor_id
        self.assertEqual(self.point.estornar(oid).situacao, "erro")
        self.mp.mudar("processed")
        self.assertEqual(self.point.estornar(oid).situacao, "estornado")
        self.assertEqual(self.point.estornar(oid).situacao, "estornado")      # de novo: recusado lá, e já consta estornada

    def test_lista_e_integra_a_maquininha(self):
        achadas = self.point.terminais()
        self.assertEqual([(t.id, t.integrado) for t in achadas], [(TERMINAL, False)])
        self.assertIn("N950NCB801293324", achadas[0].nome)
        self.assertEqual(self.point.integrar(TERMINAL).situacao, "integrado")
        self.assertTrue(self.point.terminais()[0].integrado)
        self.mp.falhas = [SemInternet()]
        self.assertIsNone(self.point.terminais().situacao)

    def test_contrato_e_credencial(self):
        self.assertIsInstance(provedor("mercadopago", FALSO), MercadoPagoPoint)
        for nome, token in (("mercadopago", " "), ("outra", FALSO)):
            with self.assertRaises(ValueError):
                provedor(nome, token)


def ligar(banco):
    banco.cfg_set("maquininha_integrada", "S")
    ConfigController(banco).salvar_maquina({"maquininha_terminal": TERMINAL})


class BaseMaquininha(BaseCaixa):
    def setUp(self):
        super().setUp()
        ligar(self.banco)
        self.mp = ServidorPoint()
        self.maq = MaquininhaController(self.banco, self.adm, MercadoPagoPoint(FALSO, self.mp))
        self.vid = self.vender((self.skol, 2))              # 16,00

    def preparar(self, forma="Cartão Débito", cent=1600, vid=None):
        return self.maq.preparar(vid or self.vid, self.tipo(forma), cent)

    def enviar(self, cobranca):
        antes = self.maq.marcar_envio(cobranca["id"])
        return self.maq.aplicar(cobranca["id"], self.maq.rede_enviar(cobranca), antes)

    def consultar(self, cobranca):
        return self.maq.aplicar(cobranca["id"], self.maq.rede_consultar(self.maq.obter(cobranca["id"])))


class TesteCobranca(BaseMaquininha):
    def test_quando_usa_a_maquininha(self):
        for forma, esperado in (("Cartão Débito", True), ("Cartão Crédito", True), ("Pix", True), ("Dinheiro", False)):
            self.assertEqual(self.maq.usar_no_recebimento(self.tipo(forma)), esperado, forma)
        self.banco.cfg_set("maquininha_pix", "N")
        self.assertFalse(self.maq.usar_no_recebimento(self.tipo("Pix")))
        ConfigController(self.banco).salvar_maquina({"maquininha_terminal": ""})
        self.assertFalse(self.maq.usar_no_recebimento(self.tipo("Cartão Débito")))       # caixa sem maquininha: à mão
        ligar(self.banco)
        self.banco.cfg_set("maquininha_integrada", "N")
        self.assertFalse(self.maq.usar_no_recebimento(self.tipo("Cartão Débito")))

    def test_vem_desligada_e_cada_caixa_tem_a_sua(self):
        from src.database.sementes import CONFIG_PADRAO
        self.assertEqual((CONFIG_PADRAO["maquininha_integrada"], CONFIG_PADRAO["maquininha_mp_token"]), ("N", ""))
        self.banco.cfg_set("terminal", "2")                 # o segundo computador ainda não escolheu a dele
        self.assertEqual(self.maq.desta_maquina(), "")

    def test_usa_a_credencial_do_pix_quando_nao_tem_a_propria(self):
        maq = MaquininhaController(self.banco)
        with self.assertRaisesRegex(ErroNegocio, "Access Token"):
            maq.provedor()
        self.banco.cfg_set("pix_mp_token", "do-pix")
        self.assertTrue(maq.provedor().cabecalho["Authorization"].endswith(" do-pix"))
        self.banco.cfg_set("maquininha_mp_token", "dela")
        self.assertTrue(MaquininhaController(self.banco).provedor().cabecalho["Authorization"].endswith(" dela"))

    def test_treino_nunca_cobra(self):
        from src.controllers import treino
        self.banco.cfg_set("maquininha_mp_token", FALSO)
        banco, _ = treino.criar_banco(self.banco)
        self.addCleanup(banco.fechar)
        self.assertFalse(MaquininhaController(banco).ligada())
        self.assertEqual(banco.cfg("maquininha_mp_token"), "")

    def test_aprovada_so_depois_de_a_empresa_dizer(self):
        c = self.enviar(self.preparar())
        self.assertEqual((c["situacao"], c["forma"], c["maquininha"], c["terminal"]), ("pendente", DEBITO, TERMINAL, 1))
        self.assertTrue(c["provedor_id"])
        self.mp.mudar("at_terminal")
        self.assertEqual(self.consultar(c)["situacao"], "pendente")
        with self.assertRaisesRegex(ErroNegocio, "aprovada"):
            self.maq.vincular(c["id"], 1)
        self.mp.mudar("processed")
        c = self.consultar(c)
        self.assertEqual((c["situacao"], c["confirmacao"]), ("aprovado", "provedor"))
        self.assertEqual([x["id"] for x in self.maq.aprovadas_sem_pagamento(self.vid)], [c["id"]])
        pid = self.caixa.adicionar_pagamento(self.vid, self.tipo("Cartão Débito"), 1600)
        self.maq.vincular(c["id"], pid)
        self.assertEqual(self.maq.aprovadas_sem_pagamento(), [])
        self.assertEqual(self.maq.do_pagamento(pid)["id"], c["id"])
        with self.assertRaisesRegex(ErroNegocio, "já está lançada"):
            self.maq.vincular(c["id"], pid + 1)

    def test_resultado_final_nao_volta_atras(self):
        c = self.enviar(self.preparar())
        self.mp.mudar("processed")
        self.consultar(c)
        for atrasada in ("cancelado", "recusado", "pendente", None, "conferir"):
            self.assertEqual(self.maq.aplicar(c["id"], Resposta(atrasada))["situacao"], "aprovado")

    def test_valor_ou_referencia_diferente_nao_entra(self):
        c = self.enviar(self.preparar())
        order = self.mp.mudar("processed")
        order["transactions"]["payments"][0]["amount"] = "1.60"
        self.assertEqual(self.consultar(c)["situacao"], "conferir")
        order["transactions"]["payments"][0]["amount"] = "16.00"
        order["external_reference"] = "de-outra-venda"
        self.assertEqual(self.consultar(c)["situacao"], "conferir")
        self.assertEqual(self.maq.aprovadas_sem_pagamento(), [])

    def test_nao_passa_do_que_falta_e_soma_a_taxa_da_forma(self):
        with self.assertRaisesRegex(ErroNegocio, "não dá troco"):
            self.preparar(cent=1700)
        self.banco.executar("UPDATE tipos_pagamento SET acrescimo_cent = 500 WHERE id = ?", (self.tipo("Cartão Crédito"),))
        self.assertEqual(self.preparar("Cartão Crédito", 2100)["valor_cent"], 2100)
        self.assertEqual(self.mp.chamadas, [])              # preparar não manda nada

    def test_uma_cobranca_por_venda_de_cada_vez(self):
        self.enviar(self.preparar())
        with self.assertRaisesRegex(ErroNegocio, "sem resultado"):
            self.preparar()
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM maquininha_cobrancas"), 1)

    def test_resposta_perdida_no_envio_nao_cobra_de_novo(self):
        c = self.preparar()
        self.mp.perde_resposta = True
        c = self.enviar(c)
        self.assertEqual((c["situacao"], c["provedor_id"], c["enviada"]), ("pendente", None, 1))
        c = self.enviar(c)                                  # a janela manda de novo, com a mesma chave
        self.assertTrue(c["provedor_id"])
        self.assertEqual(len(self.mp.orders), 1)

    def test_caixa_que_caiu_no_meio_acha_a_cobranca_sem_mandar_outra(self):
        c = self.preparar()
        self.maq.marcar_envio(c["id"])
        self.maq.rede_enviar(c)                             # foi, e a luz caiu antes de gravar a resposta
        self.mp.mudar("processed")
        [pendente] = self.maq.sem_resultado(self.vid)
        self.assertEqual(self.maq.revisar(pendente)["situacao"], "aprovado")
        self.assertEqual(len(self.mp.criadas()), 1)

    def test_sem_internet_antes_de_sair(self):
        c = self.preparar()
        self.mp.falhas = [SemInternet(), SemInternet()]
        self.enviar(c)
        c = self.enviar(c)
        self.assertEqual((c["situacao"], c["enviada"]), ("pendente", 0))
        self.assertEqual(self.maq.desistir_sem_envio(c["id"])["situacao"], "cancelado")
        self.assertEqual((self.maq.sem_resultado(self.vid), self.maq.duvidosas(self.vid)), ([], []))
        # se alguma tentativa pode ter chegado, a desistência não basta
        d = self.preparar()
        self.mp.falhas = [TimeoutError("ReadTimeout"), SemInternet()]
        self.enviar(d)
        d = self.enviar(d)
        self.assertEqual(d["enviada"], 1)
        self.assertEqual(self.maq.desistir_sem_envio(d["id"])["situacao"], "pendente")

    def test_recusada_libera_a_venda_para_outra_tentativa(self):
        c = self.enviar(self.preparar())
        self.mp.mudar("failed", "rejected_by_issuer")
        self.assertEqual(self.consultar(c)["situacao"], "recusado")
        d = self.enviar(self.preparar())
        self.assertNotEqual(d["referencia"], c["referencia"])
        self.assertEqual(len(self.mp.orders), 2)

    def test_credencial_errada_e_erro_na_hora(self):
        self.mp.post = lambda *a, **k: SimpleNamespace(status_code=401, json=lambda: {})
        c = self.enviar(self.preparar())
        self.assertEqual((c["situacao"], self.maq.sem_resultado(self.vid)), ("erro", []))
        self.assertIn("Access Token", c["mensagem"])

    def test_recusa_no_reenvio_nao_apaga_a_primeira_tentativa(self):
        c = self.preparar()
        self.mp.perde_resposta = True
        self.enviar(c)                                      # chegou lá, mas a resposta se perdeu
        original, self.mp.post = self.mp.post, lambda *a, **k: SimpleNamespace(status_code=401, json=lambda: {})
        c = self.enviar(c)
        self.assertEqual((c["situacao"], c["enviada"]), ("pendente", 1))
        self.mp.post = original
        self.mp.mudar("processed")
        self.assertEqual(self.maq.revisar(self.maq.obter(c["id"]))["situacao"], "aprovado")

    def test_a_mao_fica_marcado_e_e_conferido_depois(self):
        c = self.enviar(self.preparar())
        self.mp.falhas = [SemInternet()]
        self.assertEqual(self.consultar(c)["situacao"], "pendente")
        c = self.maq.resolver_a_mao(c["id"], True)
        self.assertEqual((c["situacao"], c["confirmacao"]), ("aprovado", "manual"))
        pid = self.caixa.adicionar_pagamento(self.vid, self.tipo("Cartão Débito"), 1600)
        self.maq.vincular(c["id"], pid)
        self.assertEqual(len(self.maq.conferir_pendencias()), 1)              # a empresa ainda não disse nada
        self.mp.mudar("processed")
        self.assertEqual(self.maq.conferir_pendencias(), [])
        self.assertEqual(self.maq.obter(c["id"])["confirmacao"], "provedor")

    def test_a_mao_errado_aparece_na_troca_de_turno(self):
        c = self.enviar(self.preparar())
        c = self.maq.resolver_a_mao(c["id"], True)
        self.maq.vincular(c["id"], self.caixa.adicionar_pagamento(self.vid, self.tipo("Cartão Débito"), 1600))
        self.mp.mudar("canceled")
        [aviso] = self.maq.conferir_pendencias()
        self.assertIn("não foi pago", aviso)
        self.assertIn("R$ 16,00", aviso)

    def test_troca_de_turno_sem_internet_nao_fica_insistindo(self):
        for vid in (self.vid, self.vender((self.skol, 2), mesa=7), self.vender((self.skol, 2), mesa=8)):
            c = self.preparar(vid=vid)
            self.maq.marcar_envio(c["id"])
            self.maq.aplicar(c["id"], Resposta("pendente", provedor_id=f"ORD{c['id']:026d}"))
        self.mp.falhas = [SemInternet() for _ in range(9)]
        self.assertEqual(len(self.maq.conferir_pendencias()), 3)
        self.assertEqual(len(self.mp.chamadas), 1)

    def test_disse_que_nao_cobrou_mas_a_maquininha_aprovou(self):
        c = self.enviar(self.preparar())
        c = self.maq.resolver_a_mao(c["id"], False)
        self.mp.mudar("processed")
        [duvida] = self.maq.duvidosas(self.vid)
        self.assertEqual(self.maq.revisar(duvida)["situacao"], "aprovado")
        self.assertEqual([x["id"] for x in self.maq.aprovadas_sem_pagamento(self.vid)], [c["id"]])

    def test_estorno_devolve_antes_de_sair_da_venda(self):
        c = self.enviar(self.preparar())
        self.mp.mudar("processed")
        self.consultar(c)
        self.mp.falhas = [SemInternet()]
        with self.assertRaisesRegex(ErroNegocio, "Estorne na própria maquininha"):
            self.maq.estornar(c["id"])
        self.assertEqual(self.maq.obter(c["id"])["situacao"], "aprovado")
        self.assertEqual(self.maq.estornar(c["id"])["situacao"], "estornado")
        self.assertEqual(self.mp.ultima()["status"], "refunded")
        self.assertEqual(self.maq.aprovadas_sem_pagamento(), [])

    def test_removido_sem_estorno_nao_e_lancado_sozinho(self):
        c = self.enviar(self.preparar())
        self.mp.mudar("processed")
        self.consultar(c)
        self.maq.soltar(c["id"])
        self.assertEqual((self.maq.aprovadas_sem_pagamento(self.vid), self.maq.pendencias()), ([], []))

    def test_pagamento_de_turno_fechado_nao_e_estornado_para_remover(self):
        pid = self.caixa.adicionar_pagamento(self.vid, self.tipo("Cartão Débito"), 800)
        self.assertTrue(self.caixa.pode_remover_pagamento(pid))
        self.banco.executar("UPDATE pagamentos_venda SET turno_id = NULL WHERE id = ?", (pid,))
        self.assertTrue(self.caixa.pode_remover_pagamento(pid))
        self.assertFalse(self.caixa.pode_remover_pagamento(pid + 99))

    def test_junta_de_mesas_leva_a_cobranca_junto(self):
        origem, destino = self.vender((self.skol, 1), mesa=3), self.vender((self.agua, 1), mesa=4)
        c = self.enviar(self.preparar(cent=800, vid=origem))
        self.caixa.transferir_mesa(3, 4)
        self.assertEqual([x["id"] for x in self.maq.sem_resultado(destino)], [c["id"]])

    def test_banco_antigo_ganha_a_tabela_e_a_coluna(self):
        import sqlite3
        import tempfile
        from pathlib import Path
        from src.database.conexao import BancoDados
        with tempfile.TemporaryDirectory() as pasta:
            caminho = str(Path(pasta) / "loja.db")
            BancoDados(caminho).fechar()
            con = sqlite3.connect(caminho)
            con.execute("DROP TABLE maquininha_cobrancas")
            for (gatilho,) in con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger' AND sql LIKE '%maquinas%'"
                                          ).fetchall():
                con.execute(f"DROP TRIGGER {gatilho}")
            con.execute("ALTER TABLE maquinas DROP COLUMN maquininha_terminal")
            con.execute("PRAGMA user_version = 65")
            con.commit()
            con.close()
            banco = BancoDados(caminho)
            try:
                self.assertEqual(MaquininhaController(banco).desta_maquina(), "")
                self.assertEqual(MaquininhaController(banco).pendencias(), [])
            finally:
                banco.fechar()


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteCaixaComMaquininha(BaseCaixaQt):
    """O caixa de verdade, com a janela da maquininha rodando (thread e relógio), contra o servidor simulado."""

    def setUp(self):
        super().setUp()
        ligar(self.banco)
        self.abrir_turno()
        self.novo_produto("SKOL", 800, codigo="10")
        self.j = self.janela()
        self.lancar(self.j, "10")
        self.mp = ServidorPoint()
        original = MaquininhaController.__init__

        def com_falso(maq, banco, operador_id=None, provedor=None):
            original(maq, banco, operador_id, provedor or MercadoPagoPoint(FALSO, self.mp))
        p = mock.patch.object(MaquininhaController, "__init__", com_falso)
        p.start()
        self.addCleanup(p.stop)
        self.vistas = []

    def receber(self, forma="Cartão Débito", valor="8,00", roteiro=None):
        """Recebe com `roteiro(janela)` fazendo o papel do cliente e do operador; a janela roda até fechar sozinha."""
        from src.ui_qt import maquininha as tela
        roteiros = roteiro if isinstance(roteiro, list) else [roteiro]

        def rodar(janela):
            self.vistas.append(janela.cobranca["id"])
            passo = roteiros.pop(0) if roteiros else None
            limite = time.monotonic() + 15
            janela.show()
            while janela.relogio.isActive():
                self.assertLess(time.monotonic(), limite, f"a janela não fechou: {janela.estado.text()}")
                self.aplicacao.processEvents()
                janela._apressar()
                if passo is not None and janela.relogio.isActive():
                    passo(janela)
                time.sleep(0.005)
            return janela.result()

        self.forma(self.j, forma)
        self.j.ent_valor.setText(valor)
        with mock.patch.object(tela.DialogoMaquininha, "exec", rodar), mock.patch.object(tela, "TIQUE_MS", 1):
            self.j.receber()

    def paga(self, janela):
        if self.mp.orders and self.mp.ultima()["status"] == "created":
            self.assertEqual(self.pagamentos(), [])          # valor na maquininha, nada recebido ainda
            self.mp.mudar("processed")

    def pagamentos(self):
        return [dict(p) for p in self.banco.todos("SELECT * FROM pagamentos_venda ORDER BY id")]

    def cobrancas(self):
        return [dict(c) for c in self.banco.todos("SELECT * FROM maquininha_cobrancas ORDER BY id")]

    def test_debito_carrega_o_valor_e_recebe_quando_aprova(self):
        self.receber(roteiro=self.paga)
        [p], [c] = self.pagamentos(), self.cobrancas()
        self.assertEqual((p["valor_cent"], p["tipo_pagamento_id"]), (800, self.tipo("Cartão Débito")))
        self.assertEqual((c["situacao"], c["pagamento_id"]), ("aprovado", p["id"]))
        self.assertEqual(self.mp.criadas()[0][2]["json"]["transactions"]["payments"][0]["amount"], "8.00")

    def test_recebimento_direto_fecha_a_venda_sozinho(self):
        self.banco.cfg_set("pagamento_direto", "S")
        self.receber(roteiro=self.paga)
        self.assertEqual(self.banco.valor("SELECT status FROM vendas"), "fechada")

    def test_desligada_ou_dinheiro_recebe_como_sempre(self):
        self.receber("Dinheiro")
        self.assertEqual((len(self.pagamentos()), self.mp.chamadas), (1, []))
        self.j.remover_pagamento()
        self.banco.cfg_set("maquininha_integrada", "N")
        self.receber()
        self.assertEqual((len(self.pagamentos()), self.mp.chamadas, self.vistas), (1, [], []))

    def test_recusada_nao_recebe_e_avisa(self):
        def recusa(_janela):
            if self.mp.orders and self.mp.ultima()["status"] == "created":
                self.mp.mudar("failed", "insufficient_amount")
        self.receber(roteiro=recusa)
        self.assertEqual(self.pagamentos(), [])
        self.assertIn("saldo", self.j.dialogos.avisos[-1])
        self.receber(roteiro=self.paga)                      # outro cartão
        self.assertEqual(len(self.pagamentos()), 1)

    def test_cancelar_espera_a_maquininha(self):
        passos = []

        def desiste(janela):
            order = self.mp.ultima() if self.mp.orders else None
            if order and order["status"] == "created" and janela.cobranca["provedor_id"]:
                self.mp.mudar("at_terminal")
                janela.reject()
                self.assertTrue(janela.relogio.isActive())   # não fecha na hora
                passos.append("pediu")
            elif passos and order["transactions"]["payments"][0]["status_detail"] == "cancellation_requested" \
                    and "Cancelando" in janela.estado.text():
                self.mp.mudar("canceled", "canceled_on_terminal")
        self.receber(roteiro=desiste)
        self.assertEqual((self.pagamentos(), self.cobrancas()[0]["situacao"], passos), ([], "cancelado", ["pediu"]))

    def test_pagou_no_instante_do_cancelamento_vale_o_pagamento(self):
        def desiste_tarde(janela):
            if self.mp.orders and self.mp.ultima()["status"] == "created" and janela.cobranca["provedor_id"]:
                self.mp.mudar("processed")
                janela.reject()
        self.receber(roteiro=desiste_tarde)
        self.assertEqual((len(self.pagamentos()), self.cobrancas()[0]["situacao"]), (1, "aprovado"))

    def test_enter_repetido_nao_cobra_duas_vezes(self):
        def aperta(janela):
            self.j.receber()                                 # a janela está aberta: não entra de novo
            self.paga(janela)
        self.receber(roteiro=aperta)
        self.assertEqual((len(self.mp.orders), len(self.pagamentos())), (1, 1))

    def test_sem_internet_desde_o_comeco_da_para_sair(self):
        self.mp.falhas = [SemInternet() for _ in range(5000)]

        def desiste(janela):
            if "não foi para a maquininha" in janela.estado.text():
                self.assertFalse(janela.btn_aprovou.isVisible())
                janela.reject()
        self.receber(roteiro=desiste)
        self.assertEqual((self.pagamentos(), self.cobrancas()[0]["situacao"]), ([], "cancelado"))
        self.mp.falhas = []
        self.receber("Dinheiro")
        self.assertEqual(len(self.pagamentos()), 1)

    def test_internet_cai_com_o_valor_na_maquininha(self):
        def cai(janela):
            if janela.cobranca["provedor_id"] and not self.mp.falhas:
                self.mp.falhas = [SemInternet() for _ in range(5000)]
            if janela.btn_aprovou.isVisible():
                janela._confirmar = lambda texto: True
                janela.btn_aprovou.click()
        self.receber(roteiro=cai)
        self.assertEqual((len(self.pagamentos()), self.cobrancas()[0]["confirmacao"]), (1, "manual"))

    def test_sobra_de_uma_queda_e_lancada_sem_cobrar_de_novo(self):
        maq = self.j.maquininha
        c = maq.preparar(self.j.venda_id, self.tipo("Cartão Débito"), 800)
        maq.marcar_envio(c["id"])
        maq.aplicar(c["id"], maq.rede_enviar(c), False)      # o caixa caiu aqui; o cliente pagou
        self.mp.mudar("processed")
        self.receber("Dinheiro")                             # o operador ia receber em dinheiro
        [p] = self.pagamentos()
        self.assertEqual((p["tipo_pagamento_id"], p["valor_cent"]), (self.tipo("Cartão Débito"), 800))
        self.assertEqual((len(self.mp.orders), len(self.mp.criadas())), (1, 1))
        self.assertIn("já tinha pago", self.j.dialogos.avisos[-1])

    def test_maquininha_presa_com_sobra_deste_caixa(self):
        maq = self.j.maquininha
        c = maq.preparar(self.j.venda_id, self.tipo("Cartão Débito"), 800)
        maq.marcar_envio(c["id"])
        maq.aplicar(c["id"], maq.rede_enviar(c), False)
        self.banco.executar("UPDATE maquininha_cobrancas SET venda_id = NULL")       # de uma venda que nem está na tela

        def cancela(janela):
            if janela.cobranca["id"] == c["id"] and not janela.cancelando:
                janela.reject()
        self.receber(roteiro=[None, cancela, self.paga])
        self.assertEqual([x["situacao"] for x in self.cobrancas()], ["cancelado", "erro", "aprovado"])
        self.assertEqual(len(self.pagamentos()), 1)

    def test_remover_pagamento_estorna_antes(self):
        self.receber(roteiro=self.paga)
        self.j.dialogos.confirmacoes = [False]
        self.j.remover_pagamento()
        self.assertEqual((len(self.pagamentos()), self.mp.ultima()["status"]), (1, "processed"))
        self.j.dialogos.confirmacoes = [True]
        self.j.remover_pagamento()
        self.assertEqual((self.pagamentos(), self.mp.ultima()["status"]), ([], "refunded"))
        self.assertEqual(self.cobrancas()[0]["situacao"], "estornado")

    def test_cancelar_a_venda_estorna_antes(self):
        self.receber(roteiro=self.paga)
        self.mp.falhas = [SemInternet()]
        self.j.dialogos.confirmacoes = [True, True, False]   # cancelar; estornar (falha); tirar sem estorno? não
        self.j.cancelar_venda()
        self.assertEqual(self.banco.valor("SELECT status FROM vendas"), "aberta")
        self.j.dialogos.confirmacoes = [True, True]
        self.j.cancelar_venda()
        self.assertEqual((self.banco.valor("SELECT status FROM vendas"), self.mp.ultima()["status"]), ("cancelada", "refunded"))

    def test_escolher_a_maquininha_e_integrar(self):
        from src.ui_qt.maquininha import escolher_maquininha
        d = self.j.dialogos
        d.escolhas, d.confirmacoes = [TERMINAL], [True]
        self.assertEqual(escolher_maquininha(self.j.maquininha, d), TERMINAL)
        self.assertEqual(self.mp.modos[TERMINAL], "PDV")
        self.assertIn("Reinicie", d.avisos[-1])
        self.mp.modos = {}
        with self.assertRaisesRegex(ErroNegocio, "Nenhuma maquininha"):
            escolher_maquininha(self.j.maquininha, d)


if __name__ == "__main__":
    unittest.main()
