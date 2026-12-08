"""Fechamento por horário na tela do caixa (Qt): o aviso no cabeçalho quando passa a hora de trocar o turno, a venda
nova recusada depois da tolerância com a oferta de trocar o turno na hora, e a venda que já estava no caixa terminando
normalmente. A regra em si está em test_fechamento_horario."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from datetime import datetime
from unittest import mock

from tests.test_qt_caixa import BaseCaixaQt, QApplication


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteFechamentoPorHorarioQt(BaseCaixaQt):
    """O turno é aberto em 03/10/2026 às 21:00 (relógio do teste), com fechamento às 08:00 e às 20:00."""

    def setUp(self):
        super().setUp()
        self.banco.cfg_set("fechamento_horarios", "08:00, 20:00")
        self.turno = self.abrir_turno()
        self.skol = self.novo_produto("SKOL", 800, codigo="10", estoque=True, qt=50)
        self.agua = self.novo_produto("AGUA", 350, codigo="20")

    def as_(self, dia, hora, minuto=0):
        self._hora["t"] = datetime(2026, 10, dia, hora, minuto)

    def test_aviso_no_cabecalho_aparece_na_hora_fica_vermelho_na_trava_e_some_com_a_troca(self):
        j = self.janela()
        self.assertTrue(j.lbl_fechamento.isHidden())                    # dentro do período: nada
        self.as_(4, 8, 0)
        j.atualizar_aviso_fechamento()                                  # o relógio da tela chama isto a cada 20 segundos
        self.assertFalse(j.lbl_fechamento.isHidden())
        self.assertEqual(j.lbl_fechamento.text(), "TROCAR O TURNO · 08:00")
        self.assertEqual(j.lbl_fechamento.property("sinal"), "ambar")
        self.assertIn("Às 08:30 o caixa para de lançar venda nova", j.lbl_fechamento.toolTip())
        self.as_(4, 8, 30)
        j.atualizar_aviso_fechamento()
        self.assertEqual(j.lbl_fechamento.text(), "TRAVADO · TROCAR O TURNO")
        self.assertEqual(j.lbl_fechamento.property("sinal"), "vermelho")
        # Trocou o turno: a tela recarrega e o aviso some sem esperar o relógio.
        self.ctx.turnos.fechar(self.turno, self.ctx.operador_id, self.ctx.turnos.resumo(self.turno)["esperado"])
        j.recarregar_tudo()
        self.assertTrue(j.lbl_fechamento.isHidden())
        self.ctx.turnos.abrir(self.ctx.operador_id, 2, 10000)
        j.recarregar_tudo()
        self.assertTrue(j.lbl_fechamento.isHidden())

    def test_o_relogio_da_tela_confere_o_aviso_sozinho(self):
        j = self.janela()
        self.assertTrue(j._timer_fechamento.isActive())
        self.assertLessEqual(j._timer_fechamento.interval(), 30000)

    def test_sem_horario_configurado_a_tela_nao_mostra_nada_nem_pergunta(self):
        self.banco.cfg_set("fechamento_horarios", "")
        j = self.janela()
        self.as_(9, 12)
        j.atualizar_aviso_fechamento()
        self.assertTrue(j.lbl_fechamento.isHidden())
        self.lancar(j, "10")
        self.assertEqual(j.tabela.rowCount(), 1)

    def test_depois_da_tolerancia_o_produto_nao_entra_e_a_tela_oferece_a_troca_de_turno(self):
        j = self.janela()
        self.as_(4, 8, 31)
        j.dialogos.confirmacoes = [False]                               # "Trocar o turno agora?" Não
        with mock.patch.object(j, "ir_para_fechamento") as troca:
            self.lancar(j, "10")
        troca.assert_not_called()
        self.assertEqual(len(j.dialogos.perguntas), 1)
        self.assertIn("Passou das 08:00 e o turno aberto em 03/10 às 21:00 não foi trocado.", j.dialogos.perguntas[0])
        self.assertTrue(j.dialogos.perguntas[0].endswith("Trocar o turno agora?"))
        self.assertEqual(j.tabela.rowCount(), 0)
        self.assertEqual(self.contar("itens_venda"), 0)
        self.assertEqual(j.dialogos.erros, [])
        self.assertEqual(j.lbl_fechamento.text(), "TRAVADO · TROCAR O TURNO")                    # e o aviso já aparece
        j.dialogos.confirmacoes = [True]                                # agora aceita: vai direto para a troca
        with mock.patch.object(j, "ir_para_fechamento") as troca:
            self.lancar(j, "10")
        troca.assert_called_once_with()
        self.assertEqual(self.contar("itens_venda"), 0)

    def test_na_tolerancia_vende_normalmente_e_o_aviso_vem_junto_do_troco(self):
        j = self.janela()
        self.as_(4, 8, 10)
        self.lancar(j, "10")
        self.assertEqual(j.dialogos.perguntas, [])
        self.forma(j, "Dinheiro")
        j.ent_valor.setText("10")
        j.btn_receber.click()
        j.btn_fechar_venda.click()
        self.assertIn("Troco R$ 2,00", j.lbl_status.text())
        self.assertIn("ATENÇÃO: Passou das 08:00: hora de trocar o turno. Às 08:30 o caixa para de lançar venda nova",
                      j.lbl_status.text())
        self.assertEqual(j.lbl_status.property("sinal"), "ambar")

    def test_a_venda_que_ja_estava_no_caixa_termina_depois_da_tolerancia(self):
        j = self.janela()
        self.as_(4, 8, 25)
        self.lancar(j, "10")
        venda_id = j.venda_id
        self.as_(4, 8, 35)                                              # a tolerância acabou com o cliente no caixa
        self.lancar(j, "20", "2")                                       # mais um item da mesma venda: sem pergunta
        self.assertEqual(j.dialogos.perguntas, [])
        self.assertEqual(j.tabela.rowCount(), 2)
        self.forma(j, "Dinheiro")
        j.ent_valor.setText("15")
        j.btn_receber.click()
        j.btn_fechar_venda.click()
        self.assertEqual(self.ctx.caixa.obter(venda_id)["status"], "fechada")
        j.dialogos.confirmacoes = [False]                               # a próxima venda já não começa
        self.lancar(j, "10")
        self.assertEqual(len(j.dialogos.perguntas), 1)
        self.assertEqual(self.contar("itens_venda"), 2)


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteAvisoCabeNoMonitor(BaseCaixaQt):
    """O aviso divide o cabeçalho com a bandeira 2 e o relógio: no monitor de 1366 pontos do balcão, tudo tem de caber."""

    def tearDown(self):
        self.aplicacao.setStyleSheet("")                 # o estilo do programa não pode vazar para os outros testes
        super().tearDown()

    def test_aviso_mais_comprido_com_a_bandeira_2_ligada_cabe_em_1366_nos_dois_modos(self):
        from src.ui_qt import tema
        self.banco.cfg_set("fechamento_horarios", "08:00, 20:00")
        self.banco.cfg_set("bandeira2_ativa", "S")
        self.banco.cfg_set("bandeira2_pct", "10")
        self.abrir_turno()
        self._hora["t"] = datetime(2026, 10, 4, 9, 0)                    # passou da tolerância: o texto mais comprido
        for modo in ("claro", "escuro"):
            tema.aplicar(self.aplicacao, modo)           # mede com o estilo de verdade do programa
            self.banco.cfg_set("tema_visual", modo)
            j = self.janela()
            j.resize(1366, 768)
            j.atualizar_bandeira2()
            j.atualizar_aviso_fechamento()
            self.aplicacao.processEvents()
            self.assertTrue(j.lbl_fechamento.isVisibleTo(j), modo)
            self.assertEqual(j.lbl_fechamento.text(), "TRAVADO · TROCAR O TURNO")
            self.assertTrue(j.lbl_bandeira2.isVisibleTo(j), modo)
            # Uma linha só, inteira: o aviso não quebra nem é cortado.
            self.assertGreaterEqual(j.lbl_fechamento.width(),
                                    j.lbl_fechamento.fontMetrics().horizontalAdvance(j.lbl_fechamento.text()), modo)
            self.assertLessEqual(j.minimumSizeHint().width(), 1260, f"aviso de fechamento, modo {modo}")   # cabe até em 1280
            self.assertLessEqual(j.width(), 1366)
            j.close()


if __name__ == "__main__":
    unittest.main()
