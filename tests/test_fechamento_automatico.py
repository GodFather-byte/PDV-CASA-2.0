"""Fechamento automático do caixa (adegas E&A): às 08:00 e às 20:00, no fuso de Brasília, o turno aberto
encerra sozinho. O operador só informa o dinheiro contado (sem ver o esperado). Se o caixa estava desligado,
o horário gravado é o do corte, e a venda seguinte cai no turno novo. As outras lojas não mudam."""
import unittest
from datetime import datetime
from zoneinfo import ZoneInfo

from src.controllers.config_controller import ConfigController
from src.controllers.turno_controller import (
    CHAVE_FECHAMENTO_AUTOMATICO_APLICADO, FUSO_LOJA, aplicar_fechamento_automatico, agora_da_loja)
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.database.sementes import CONFIG_PADRAO
from src.sync.painel_envio import _fechamentos_e_sangrias
from tests.test_caixa import BaseCaixa


class TesteFechamentoAutomatico(BaseCaixa):
    """A base abre o turno 1 em 03/10/2026 às 21:00, com fundo de R$ 100,00."""

    def ligar(self, horarios="08:00, 20:00"):
        self.banco.cfg_set("fechamento_automatico", "S")
        self.banco.cfg_set("fechamento_horarios", horarios)

    def as_(self, dia, hora, minuto=0, segundo=0):
        self._hora["t"] = datetime(2026, 10, dia, hora, minuto, segundo)

    def venda_fechada(self, *itens):
        venda = self.caixa.abrir_balcao()
        for produto, quantidade in itens:
            self.caixa.adicionar_item(venda, produto, quantidade)
        self.pagar(venda, "Dinheiro", self.caixa.obter(venda)["total_cent"])
        return self.caixa.fechar(venda)

    def test_na_hora_trava_grava_o_corte_e_a_diferenca_e_nao_abre_o_proximo(self):
        self.ligar()
        self.as_(4, 7, 50)
        venda = self.venda_fechada((self.skol, 1))                 # R$ 8,00 em dinheiro, antes do corte
        self.assertEqual(venda["turno_id"], self.turno)
        self.as_(4, 8, 0)
        situacao = self.turnos.fechamento_do_horario()
        self.assertEqual((situacao["automatico"], situacao["travado"], situacao["horario"]), (True, True, "08:00"))
        self.assertEqual(situacao["quando"], datetime(2026, 10, 4, 8, 0))
        self.assertIn("Conte o dinheiro da gaveta", situacao["mensagem"])
        with self.assertRaises(ErroNegocio):
            self.caixa.adicionar_item(self.caixa.abrir_balcao(), self.skol, 1)
        resumo = self.turnos.fechar_no_horario(self.adm, 10000, justificativa="faltou conferir o troco")
        turno = self.turnos.obter(self.turno)
        self.assertEqual(turno["status"], "fechado")
        self.assertEqual(turno["fechado_em"], "2026-10-04 08:00:00")   # o corte, não a hora da contagem
        self.assertEqual((turno["valor_final_cent"], turno["esperado_cent"], turno["resultado_cent"]),
                         (10000, 10800, -800))
        self.assertEqual(resumo["resultado"], -800)
        self.assertIsNone(self.turnos.atual())                         # o próximo turno não abre sozinho
        novo = self.turnos.abrir(self.adm, 2, 5000)                    # fundo de troco informado na abertura
        self.as_(4, 8, 5)
        seguinte = self.venda_fechada((self.agua, 1))
        self.assertEqual(seguinte["turno_id"], novo)
        self.assertNotEqual(seguinte["turno_id"], self.turno)

    def test_desligado_na_hora_fecha_no_corte_sem_misturar_o_turno_seguinte(self):
        self.ligar()
        self.as_(4, 7, 40)
        venda = self.venda_fechada((self.skol, 1))
        self.as_(4, 10, 30)                                            # o caixa voltou duas horas e meia depois
        self.assertEqual(self.turnos.fechamento_do_horario()["quando"], datetime(2026, 10, 4, 8, 0))
        with self.assertRaises(ErroNegocio):
            self.venda_fechada((self.agua, 1))                        # venda nova não entra no turno da noite
        self.turnos.fechar_no_horario(self.adm, 10800, justificativa="")
        self.assertEqual(self.turnos.obter(self.turno)["fechado_em"], "2026-10-04 08:00:00")
        self.assertEqual(self.turnos.obter(self.turno)["resultado_cent"], 0)
        self.assertEqual(self.banco.valor("SELECT turno_id FROM vendas WHERE id = ?", (venda["id"],)), self.turno)
        novo = self.turnos.abrir(self.adm, 2, 10800)
        manha = self.venda_fechada((self.agua, 1))
        self.assertEqual(manha["turno_id"], novo)
        fechamentos, _ = _fechamentos_e_sangrias(self.banco, 6, "2026-10-04")
        enviado = next(f for f in fechamentos if f["turno_numero"] == 1)
        self.assertEqual((enviado["fechado_em"], enviado["valor_final_cent"], enviado["esperado_cent"],
                          enviado["resultado_cent"]), ("2026-10-04 08:00:00", 10800, 10800, 0))

    def test_venda_em_andamento_termina_antes_e_a_que_passa_do_corte_fica_no_turno(self):
        self.ligar()
        self.as_(4, 7, 59)
        venda = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(venda, self.skol, 1)
        self.as_(4, 8, 0)
        self.caixa.adicionar_item(venda, self.agua, 1)                 # a mesma venda continua
        with self.assertRaises(ErroNegocio) as recusa:
            self.turnos.fechar_no_horario(self.adm, 0, justificativa="ainda no caixa")
        self.assertIn("venda em andamento", str(recusa.exception))
        self.as_(4, 8, 4)
        self.pagar(venda, "Dinheiro", self.caixa.obter(venda)["total_cent"])
        self.assertEqual(self.caixa.fechar(venda)["turno_id"], self.turno)
        self.turnos.fechar_no_horario(self.adm, 11150, justificativa="")   # fundo 100 + 8 + 3,50
        self.assertEqual(self.turnos.obter(self.turno)["fechado_em"], "2026-10-04 08:04:00")
        self.assertEqual(self.turnos.obter(self.turno)["resultado_cent"], 0)
        with self.assertRaises(ErroNegocio):
            self.caixa.adicionar_item(self.caixa.abrir_balcao(), self.skol, 1)

    def test_outra_loja_nao_muda_e_so_as_duas_adegas_ligam_sozinhas(self):
        self.assertEqual(CONFIG_PADRAO["fechamento_automatico"], "N")
        self.banco.cfg_set("chave_loja", "OUTRA-LOJA")
        aplicar_fechamento_automatico(self.banco)
        self.assertEqual(self.banco.cfg("fechamento_automatico"), "N")
        self.assertEqual(self.banco.cfg(CHAVE_FECHAMENTO_AUTOMATICO_APLICADO), "OUTRA-LOJA")
        self.banco.cfg_set("fechamento_horarios", "08:00, 20:00")
        self.as_(4, 8, 0)
        situacao = self.turnos.fechamento_do_horario()
        self.assertEqual((situacao["automatico"], situacao["travado"]), (False, False))
        self.venda_fechada((self.skol, 1))                            # na tolerância, como antes
        with self.assertRaises(ErroNegocio):
            self.turnos.fechar_no_horario(self.adm, 10800, justificativa="")
        for chave in ("EA-SUPERACOES", "ea-superacoes2"):
            with self.subTest(chave=chave):
                self.banco.cfg_set("chave_loja", chave)
                self.banco.cfg_set(CHAVE_FECHAMENTO_AUTOMATICO_APLICADO, "")
                self.banco.cfg_set("fechamento_automatico", "N")
                self.banco.cfg_set("fechamento_horarios", "")
                aplicar_fechamento_automatico(self.banco)
                self.assertEqual(self.banco.cfg("fechamento_automatico"), "S")
                self.assertEqual(self.banco.cfg("fechamento_horarios"), "08:00, 20:00")
                self.banco.cfg_set("fechamento_automatico", "N")       # o dono desligou
                aplicar_fechamento_automatico(self.banco)              # não liga de novo
                self.assertEqual(self.banco.cfg("fechamento_automatico"), "N")

    def test_ligar_agora_vale_do_proximo_horario_e_a_retaguarda_pode_ligar(self):
        self.banco.cfg_set("fechamento_horarios", "")
        ConfigController(self.banco).salvar_config({"fechamento_automatico": "S"})
        self.assertEqual(self.banco.cfg("fechamento_horarios"), "08:00, 20:00")
        desde = self.banco.cfg("fechamento_desde")
        self.assertEqual(desde, "2026-10-03 21:00:00")
        self.assertIsNone(self.turnos.fechamento_do_horario())         # o turno das 21h não fecha na hora
        ConfigController(self.banco).salvar_config({"fechamento_automatico": "S", "fechamento_horarios": "08:00, 20:00"})
        self.assertEqual(self.banco.cfg("fechamento_desde"), desde)    # salvar de novo não empurra o prazo
        self.as_(4, 8, 0)
        self.assertTrue(self.turnos.fechamento_do_horario()["automatico"])
        from src.controllers.retaguarda_controller import RetaguardaController
        self.banco.cfg_set("fechamento_automatico", "N")
        self.banco.cfg_set("fechamento_horarios", "")
        RetaguardaController(self.banco)._salvar_config({"valores": {"fechamento_automatico": "S"}})
        self.assertEqual((self.banco.cfg("fechamento_automatico"), self.banco.cfg("fechamento_horarios")),
                         ("S", "08:00, 20:00"))

    def test_horarios_em_branco_no_automatico_valem_8_e_20_e_a_hora_real_e_brasilia(self):
        self.ligar("")
        self.as_(4, 7, 59)
        self.assertIsNone(self.turnos.fechamento_do_horario())
        self.as_(4, 8, 0)
        self.assertEqual(self.turnos.fechamento_do_horario()["horario"], "08:00")
        fmt.definir_relogio(None)
        try:
            obtido = agora_da_loja()
            esperado = datetime.now(ZoneInfo(FUSO_LOJA)).replace(tzinfo=None, microsecond=0)
            self.assertLess(abs((obtido - esperado).total_seconds()), 2)
        finally:
            fmt.definir_relogio(lambda: self._hora["t"])


if __name__ == "__main__":
    unittest.main()
