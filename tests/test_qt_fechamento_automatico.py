"""Tela do fechamento automático: na hora pede só o dinheiro contado, sem o valor esperado e sem a maquininha.
A venda que já está no caixa termina antes da pergunta."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from datetime import datetime
from unittest import mock

from tests.test_qt_caixa import BaseCaixaQt, QApplication


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteFechamentoAutomaticoQt(BaseCaixaQt):
    def setUp(self):
        super().setUp()
        self.banco.cfg_set("fechamento_automatico", "S")
        self.banco.cfg_set("fechamento_horarios", "08:00, 20:00")
        self.turno = self.abrir_turno()
        self.skol = self.novo_produto("SKOL", 800, codigo="10", estoque=True, qt=50)

    def as_(self, dia, hora, minuto=0):
        self._hora["t"] = datetime(2026, 10, dia, hora, minuto)

    def test_na_hora_pede_so_a_gaveta_sem_mostrar_o_esperado(self):
        j = self.janela()
        self.aplicacao.processEvents()                         # esvazia o aviso agendado na abertura, ainda antes da hora
        self.as_(4, 8, 0)
        j.atualizar_aviso_fechamento()
        self.assertEqual(j.lbl_fechamento.text(), "CONTAR A GAVETA · 08:00")
        self.assertEqual(j.lbl_fechamento.property("sinal"), "vermelho")
        j.dialogos.textos = ["100,00"]                                 # o fundo, sem venda: confere
        with mock.patch("src.controllers.utilitario_controller.UtilitarioController.backup_automatico",
                        return_value="ok"):
            j._oferecer_fechamento_automatico()
        self.assertEqual(j.dialogos.maquininhas, [])                   # não passa pela maquininha
        self.assertEqual(len(j.dialogos.perguntas), 1)
        pergunta = j.dialogos.perguntas[0]
        self.assertIn("Digite só o dinheiro contado na gaveta", pergunta)
        self.assertNotIn("esperado", pergunta.lower())
        self.assertNotIn("100,00", pergunta)                           # o valor do sistema não vai na pergunta
        self.assertIsNone(self.ctx.turnos.atual())
        resumo = j.dialogos.paineis[0][0]
        self.assertEqual((resumo["valor_final"], resumo["esperado"], resumo["resultado"]), (10000, 10000, 0))

    def test_cancelar_a_contagem_deixa_o_turno_aberto_e_a_venda_nova_parada(self):
        j = self.janela()
        self.aplicacao.processEvents()
        self.as_(4, 8, 0)
        j.dialogos.textos = [None]
        j._oferecer_fechamento_automatico()
        self.assertEqual(self.ctx.turnos.atual()["id"], self.turno)
        j.dialogos.textos = [None]
        self.lancar(j, "10")                                           # tenta vender: a tela pede a contagem de novo
        self.assertEqual(j.tabela.rowCount(), 0)
        self.assertEqual(self.ctx.turnos.atual()["id"], self.turno)

    def test_venda_em_andamento_termina_antes_da_contagem(self):
        j = self.janela()
        self.aplicacao.processEvents()
        self.as_(4, 7, 50)
        self.lancar(j, "10")
        self.as_(4, 8, 0)
        j._oferecer_fechamento_automatico()                            # o cliente ainda está no caixa
        self.assertEqual(j.dialogos.perguntas, [])
        self.assertEqual(j.tabela.rowCount(), 1)
        self.forma(j, "Dinheiro")
        j.ent_valor.setText("8")
        j.btn_receber.click()
        j.dialogos.textos = ["108,00"]
        with mock.patch("src.controllers.utilitario_controller.UtilitarioController.backup_automatico",
                        return_value="ok"):
            j.btn_fechar_venda.click()                                 # a venda fecha e aí sim pede a gaveta
        self.assertIn("não aparece agora", j.dialogos.perguntas[0])
        self.assertIsNone(self.ctx.turnos.atual())
        self.assertEqual(j.dialogos.paineis[0][0]["resultado"], 0)


if __name__ == "__main__":
    unittest.main()
