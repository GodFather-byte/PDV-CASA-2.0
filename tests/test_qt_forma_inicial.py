"""Caixa Qt: a forma de pagamento que começa marcada a cada venda (Configurações > Caixa) e a 2ª via da folha de
fechamento de turno (Operações > Reimprimir fechamento de turno).

Quem recebe no Enter sem escolher lança tudo na forma que começa marcada: com ela fixa em Dinheiro, cartão e Pix viravam
dinheiro e o esperado na gaveta inflava. A casa escolhe entre Dinheiro (como sempre foi), a primeira da lista (campo
Ordem de Tipos de Pagamento) e nenhuma (o operador escolhe em toda venda)."""
import unittest
from unittest.mock import patch

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeyEvent

from src.controllers.config_controller import ConfigController
from src.core.erros import ErroNegocio
from tests.test_qt_caixa import BaseCaixaQt


def tecla(codigo, texto=""):
    return QKeyEvent(QKeyEvent.KeyPress, codigo, Qt.NoModifier, texto)


class BaseFormaInicial(BaseCaixaQt):
    def setUp(self):
        super().setUp()
        self.banco.cfg_set("pagamento_direto", "S")
        self.abrir_turno()
        self.novo_produto("CERVEJA", 800, codigo="71")

    def debito_primeiro_dinheiro_por_ultimo(self):
        for tipo, ordem in (("Cartão Débito", 1), ("Cartão Crédito", 2), ("Pix", 3), ("Dinheiro", 9)):
            self.banco.executar("UPDATE tipos_pagamento SET ordem = ? WHERE tipo = ?", (ordem, tipo))

    def com_venda(self):
        j = self.janela()
        self.lancar(j, "71", "1")
        return j

    def pagamentos(self):
        return [(p["tipo"], p["valor_cent"]) for p in self.banco.todos(
            "SELECT t.tipo, p.valor_cent FROM pagamentos_venda p JOIN tipos_pagamento t ON t.id = p.tipo_pagamento_id "
            "ORDER BY p.id")]

    def fechadas(self):
        return self.banco.valor("SELECT COUNT(*) FROM vendas WHERE status = 'fechada'")


class TestFormaInicial(BaseFormaInicial):
    def test_sem_configurar_continua_dinheiro_mesmo_com_ele_por_ultimo_na_lista(self):
        """Loja que só mudou a ordem (ou cadastrou uma forma nova, que nasce com ordem 0) não muda de comportamento."""
        self.debito_primeiro_dinheiro_por_ultimo()
        j = self.com_venda()
        self.assertEqual([j.cmb_forma.itemText(i) for i in range(j.cmb_forma.count())],
                         ["Cartão Débito", "Cartão Crédito", "Pix", "Dinheiro"])
        self.assertEqual(j.cmb_forma.currentText(), "Dinheiro")

    def test_primeira_da_lista_comeca_marcada_e_o_enter_recebe_nela(self):
        self.debito_primeiro_dinheiro_por_ultimo()
        self.banco.cfg_set("forma_inicial_venda", "primeira")
        j = self.com_venda()
        self.assertEqual(j.cmb_forma.currentText(), "Cartão Débito")
        j.ir_para_pagamento()
        aviso = j.lbl_status.text()
        self.assertIn("Enter recebe R$ 8,00 em Cartão Débito e fecha", aviso)
        self.assertIn("Outra forma: C crédito, P Pix, D dinheiro (ou as setas)", aviso)
        j.receber()
        self.assertEqual((self.pagamentos(), self.fechadas()), ([("Cartão Débito", 800)], 1))
        # O cliente da venda seguinte paga em dinheiro: a letra troca, e a venda depois dela volta ao débito.
        self.lancar(j, "71", "1")
        j.ir_para_pagamento()
        self.assertTrue(j._tecla_valor(tecla(Qt.Key_D, "d")))
        self.assertEqual(j.cmb_forma.currentText(), "Dinheiro")
        j.receber()
        self.lancar(j, "71", "1")
        self.assertEqual(j.cmb_forma.currentText(), "Cartão Débito")
        self.assertEqual(self.pagamentos()[-1], ("Dinheiro", 800))

    def test_aviso_do_recebimento_nao_muda_para_a_loja_que_fica_em_dinheiro(self):
        j = self.com_venda()
        j.ir_para_pagamento()
        self.assertIn("Enter recebe R$ 8,00 em Dinheiro e fecha", j.lbl_status.text())
        self.assertIn("Outra forma: D débito, C crédito, P Pix (ou as setas)", j.lbl_status.text())

    def test_escolher_nao_marca_nenhuma_e_o_enter_nao_recebe_sem_forma(self):
        self.banco.cfg_set("forma_inicial_venda", "escolher")
        j = self.com_venda()
        self.assertEqual((j.cmb_forma.currentIndex(), j.cmb_forma.currentText()), (-1, ""))
        j.ir_para_pagamento()
        self.assertIn("Escolha a forma de pagamento: D dinheiro, D débito, C crédito, P Pix", j.lbl_status.text())
        self.assertEqual(j.ent_valor.text(), "8,00")
        j.receber()                                           # o Enter de costume, sem ter escolhido
        self.assertIn("Escolha a forma de pagamento", j.dialogos.avisos[-1])
        self.assertEqual((self.pagamentos(), self.fechadas()), ([], 0))
        self.assertTrue(j._tecla_valor(tecla(Qt.Key_P, "p")))
        self.assertEqual((j.cmb_forma.currentText(), j.ent_valor.text()), ("Pix", "8,00"))
        j.receber()
        self.assertEqual((self.pagamentos(), self.fechadas()), ([("Pix", 800)], 1))
        self.lancar(j, "71", "1")                             # venda nova: de novo sem forma marcada
        self.assertEqual(j.cmb_forma.currentIndex(), -1)

    def test_escolher_continua_sem_forma_depois_de_recarregar_a_tela(self):
        self.banco.cfg_set("forma_inicial_venda", "escolher")
        j = self.com_venda()
        j.recarregar_tudo()
        self.assertEqual(j.cmb_forma.currentIndex(), -1)
        self.assertTrue(j._tecla_valor(tecla(Qt.Key_Down)))   # seta para baixo: a primeira da lista
        self.assertEqual(j.cmb_forma.currentText(), "Dinheiro")
        j.recarregar_tudo()                                   # a forma que o operador escolheu fica
        self.assertEqual(j.cmb_forma.currentText(), "Dinheiro")

    def test_escolher_seta_para_cima_vai_a_ultima_e_letra_sem_forma_avisa(self):
        self.banco.cfg_set("forma_inicial_venda", "escolher")
        j = self.com_venda()
        j.ir_para_pagamento()
        self.assertTrue(j._tecla_valor(tecla(Qt.Key_Z, "z")))
        self.assertEqual(j.cmb_forma.currentIndex(), -1)
        self.assertIn("Nenhuma forma começa com essa letra", j.lbl_status.text())
        self.assertTrue(j._tecla_valor(tecla(Qt.Key_Up)))
        self.assertEqual(j.cmb_forma.currentText(), "Pix")

    def test_pedido_online_marca_a_forma_do_cliente_em_qualquer_modo(self):
        for modo in ("dinheiro", "primeira", "escolher"):
            with self.subTest(modo=modo):
                self.banco.cfg_set("forma_inicial_venda", modo)
                j = self.com_venda()
                self.banco.executar("UPDATE vendas SET forma_online = 'pix' WHERE id = ?", (j.venda()["id"],))
                j._venda_da_forma = -1
                j.recarregar()
                self.assertEqual(j.cmb_forma.currentText(), "Pix")
                j.ir_para_pagamento()
                j.receber()

    def test_configuracao_aceita_so_as_tres_opcoes_e_nasce_em_dinheiro(self):
        config = ConfigController(self.banco)
        self.assertEqual(self.banco.cfg("forma_inicial_venda"), "dinheiro")
        config.salvar_config({"forma_inicial_venda": "primeira"})
        self.assertEqual(self.banco.cfg("forma_inicial_venda"), "primeira")
        with self.assertRaises(ErroNegocio):
            config.salvar_config({"forma_inicial_venda": "cartao"})
        self.banco.cfg_set("forma_inicial_venda", "qualquer coisa")   # valor estranho no banco: vale Dinheiro
        self.assertEqual(self.com_venda().cmb_forma.currentText(), "Dinheiro")


class TestFormaInicialAoAtualizar(BaseFormaInicial):
    """A chave nasce quando a loja abre a versão nova. Quem já tinha posto o dinheiro por último na lista (tentando tirar
    a venda do dinheiro, sem conseguir no caixa antigo) passa a começar na primeira; para os outros nada muda."""

    def ao_atualizar(self) -> str:
        from src.database import sementes
        self.banco.executar("DELETE FROM config WHERE chave = 'forma_inicial_venda'")
        sementes.aplicar(self.banco)
        return self.banco.cfg("forma_inicial_venda")

    def test_lista_de_fabrica_continua_em_dinheiro(self):
        self.assertEqual(self.ao_atualizar(), "dinheiro")

    def test_forma_nova_com_ordem_zero_na_frente_nao_tira_a_venda_do_dinheiro(self):
        self.banco.inserir("tipos_pagamento", {"tipo": "Vale Presente", "ordem": 0})
        self.assertEqual(self.ao_atualizar(), "dinheiro")
        self.assertEqual(self.com_venda().cmb_forma.currentText(), "Dinheiro")

    def test_dinheiro_por_ultimo_na_lista_passa_a_comecar_na_primeira(self):
        self.debito_primeiro_dinheiro_por_ultimo()
        self.assertEqual(self.ao_atualizar(), "primeira")
        self.assertEqual(self.com_venda().cmb_forma.currentText(), "Cartão Débito")

    def test_dinheiro_desativado_e_outro_criado_no_fim_da_lista_tambem_vale(self):
        """Como uma loja fez de verdade: desativou o Dinheiro e criou DINHEIRO com ordem 14."""
        self.banco.executar("UPDATE tipos_pagamento SET ativo = 0 WHERE tipo = 'Dinheiro'")
        self.banco.inserir("tipos_pagamento", {"tipo": "DINHEIRO", "ordem": 14, "permite_troco": 1, "na_gaveta": 1})
        self.assertEqual(self.ao_atualizar(), "primeira")
        j = self.com_venda()
        self.assertEqual(j.cmb_forma.currentText(), "Cartão Débito")
        j.ir_para_pagamento()
        self.assertIn("Outra forma: C crédito, P Pix, D dinheiro", j.lbl_status.text())

    def test_escolha_que_a_loja_ja_fez_nao_e_trocada(self):
        self.debito_primeiro_dinheiro_por_ultimo()
        self.banco.cfg_set("forma_inicial_venda", "escolher")
        from src.database import sementes
        sementes.aplicar(self.banco)
        self.assertEqual(self.banco.cfg("forma_inicial_venda"), "escolher")


class TestReimprimirFechamento(BaseCaixaQt):
    def fechar_um_turno(self):
        """Turno 1 com uma venda de R$ 8,00 em dinheiro, fechado com R$ 5,00 a menos e o motivo escrito."""
        turno = self.abrir_turno()
        self.novo_produto("SKOL", 800, codigo="10")
        j = self.janela()
        self.lancar(j, "10")
        j.ent_valor.setText("8,00")
        j.btn_receber.click()
        j.btn_fechar_venda.click()
        self.ctx.turnos.fechar(turno, self.ctx.operador_id, 10300, justificativa="troco errado")
        original = self.ctx.impressao.fechamento(self.ctx.turnos.resumo(turno))
        self.ctx.turnos.abrir(self.ctx.operador_id, 2, 5000)
        j.recarregar_tudo()
        return j, turno, original

    def test_segunda_via_traz_a_mesma_folha_do_fechamento(self):
        j, turno, original = self.fechar_um_turno()
        self.assertIn("reimpressao_fechamento", j.acoes)
        j.dialogos.escolhas = [turno]
        with patch.object(type(self.ctx.impressao), "deve_mostrar_na_tela", return_value=True):
            j.acoes["reimpressao_fechamento"].trigger()
        texto = j.documentos[-1].texto.toPlainText()
        self.assertEqual(texto.split("\n")[0].strip(), "** SEGUNDA VIA - REIMPRESSÃO **")
        self.assertEqual(texto.split("\n")[1:], original.split("\n"))
        for trecho in ("FECHAMENTO DE TURNO", "Turno: 1", "ESPERADO NA GAVETA", "108,00", "DECLARADO PELO CAIXA", "103,00",
                       "FALTOU R$ 5,00"):
            self.assertIn(trecho, texto)

    def test_folha_e_a_do_fechamento_mesmo_que_as_vendas_mudem_depois(self):
        """A 2ª via sai do resumo guardado na auditoria do fechamento, não de uma conta refeita com o banco de hoje."""
        j, turno, original = self.fechar_um_turno()
        self.banco.executar("UPDATE vendas SET total_cent = 99900, subtotal_cent = 99900 WHERE turno_id = ?", (turno,))
        self.assertEqual(self.ctx.impressao.reimpressao_fechamento(turno).split("\n")[1:], original.split("\n"))

    def test_operador_sem_nivel_precisa_da_senha_do_supervisor(self):
        j, turno, _ = self.fechar_um_turno()
        self.operador_bar()
        j.dialogos.textos = [None]                            # desistiu de pedir a senha
        j.dialogos.escolhas = [turno]
        with patch.object(type(self.ctx.impressao), "deve_mostrar_na_tela", return_value=True):
            j.reimprimir_fechamento()
            self.assertEqual(len(j.documentos), 0)
            self.assertIn("Reimprimir o fechamento de um turno sempre exige autorização", j.dialogos.perguntas[-1])
            j.dialogos.textos = ["ADM"]                       # a senha de um supervisor libera
            j.reimprimir_fechamento()
        self.assertEqual(len(j.documentos), 1)

    def test_turno_aberto_nao_tem_folha_de_fechamento_e_sem_turno_fechado_avisa(self):
        turno = self.abrir_turno()
        j = self.janela()
        j.reimprimir_fechamento()
        self.assertIn("Ainda não há turno fechado", j.dialogos.avisos[-1])
        with self.assertRaises(ErroNegocio):
            self.ctx.impressao.reimpressao_fechamento(turno)
        self.assertEqual(self.ctx.turnos.fechados_recentes(), [])


if __name__ == "__main__":
    unittest.main()
