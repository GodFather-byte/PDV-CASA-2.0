"""A janela do estoque inteligente com controlador real: contar às cegas, autorizar, comprar e consertar o cadastro."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import timedelta
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QApplication

from src.controllers.contexto import Contexto
from src.controllers.estoque_inteligente_controller import EstoqueInteligente
from src.core.erros import ErroNegocio, ErroPermissao
from src.ui_qt import estoque_inteligente as tela
from src.ui_qt.tema import aplicar
from tests.test_estoque_inteligente import BaseLoja


class BaseJanela(BaseLoja):
    @classmethod
    def setUpClass(cls):
        cls.aplicacao = QApplication.instance() or QApplication([])
        cls.aplicacao.setQuitOnLastWindowClosed(False)
        aplicar(cls.aplicacao)

    def setUp(self):
        super().setUp()
        self.ctx = Contexto(self.banco)
        self.ctx.operador = self.ctx.acesso.operador(self.adm)
        self.janelas = []
        self.addCleanup(self._fechar)

    def _fechar(self):
        for j in self.janelas:
            j.close()
            j.deleteLater()
        self.aplicacao.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def janela(self, pagina="hoje", **extra):
        j = tela.JanelaEstoqueInteligente(self.ctx, pagina=pagina, **extra)
        self.janelas.append(j)
        return j

    def entrar_como(self, nivel):
        oid = self.banco.inserir("operadores", {"nome": f"NIVEL{nivel}", "senha": "x", "nivel": nivel})
        self.ctx.operador = self.ctx.acesso.operador(oid)


class TesteContar(BaseJanela):
    def digitar(self, pagina, valor):
        pagina.campo.setText(valor)
        pagina.gravar()

    def test_conta_um_por_um_sem_mostrar_o_saldo_e_termina(self):
        a, b = self.produto("CERVEJA", qt=-30), self.produto("AGUA", qt=-2)
        self.historia(a, 20)
        self.historia(b, 1)
        p = self.janela("contar").paginas["contar"]
        self.assertEqual((p.nome.text(), p.progresso.text()), ("CERVEJA", "1 de 2"))
        self.digitar(p, "")
        self.assertIn("digite 0", p.recado.text())
        self.assertEqual(self.saldo(a), -30)
        self.digitar(p, "24")
        self.assertEqual(self.saldo(a), 24)
        self.assertIn("saldo acertado para 24", p.recado.text())
        self.assertEqual((p.nome.text(), p.progresso.text()), ("AGUA", "2 de 2"))
        p.pular()
        self.assertEqual(p.nome.text(), "Contagem de hoje pronta")
        self.assertTrue(p.campo.isHidden())
        self.assertEqual(self.saldo(b), -2)

    def test_diferenca_grande_pede_para_contar_de_novo_sem_dizer_o_numero(self):
        pid = self.produto("VODKA", qt=0, custo=5000)
        self.historia(pid, 1, ate=20)
        self.esperto().contar(pid, 20)
        self._hora["t"] += timedelta(days=8)
        p = self.janela("contar").paginas["contar"]
        self.digitar(p, "9")
        self.assertEqual(self.saldo(pid), 20)
        self.assertIn("Conte mais uma vez", p.recado.text())
        self.assertNotIn("20", p.recado.text())
        self.digitar(p, "9")
        self.assertEqual(self.saldo(pid), 9)
        self.assertEqual(p.recado.text(), "VODKA: faltaram 11 (R$ 550,00).")

    def test_operador_do_caixa_conta_e_o_gerente_autoriza_uma_vez(self):
        a, b = self.produto("CERVEJA", qt=-30), self.produto("AGUA", qt=-2)
        self.historia(a, 20)
        self.historia(b, 1)
        self.entrar_como(1)
        with self.assertRaises(ErroPermissao):
            self.janela()
        j = self.janela("contar", so_contagem=True)
        self.assertEqual(list(j.paginas), ["contar"])
        self.assertTrue(j.menu.isHidden())
        p = j.paginas["contar"]
        with patch.object(j, "pedir_senha", return_value=None):
            self.digitar(p, "24")
        self.assertEqual(self.saldo(a), -30)
        self.assertIn("precisa de gerente", p.recado.text())
        with patch.object(j, "pedir_senha", return_value="errada"), patch.object(j, "avisar") as aviso:
            self.digitar(p, "24")
        aviso.assert_called_once()
        self.assertEqual(self.saldo(a), -30)
        with patch.object(j, "pedir_senha", return_value="ADM") as senha:
            self.digitar(p, "24")
            self.digitar(p, "6")
        self.assertEqual((self.saldo(a), self.saldo(b), senha.call_count), (24, 6, 1))
        quem = self.banco.valor("SELECT operador_id FROM contagem_do_dia WHERE produto_id = ?", (a,))
        self.assertEqual(quem, self.adm)

    def test_contar_outro_produto_pelo_nome(self):
        pid = self.produto("LICOR", qt=4)
        self.produto("LICOR DE CAFE", qt=4)
        self.produto("RUM", qt=1)
        p = self.janela("contar").paginas["contar"]
        p.busca.setText("licor")
        p.procurar()
        self.assertEqual(p.achados.count(), 2)
        p.avulso(pid)
        self.assertEqual((p.nome.text(), p.progresso.text()), ("LICOR", "Fora da lista de hoje"))
        self.digitar(p, "5")
        self.assertEqual(self.saldo(pid), 5)
        p.busca.setText("rum")
        p.procurar()
        self.assertEqual(p.nome.text(), "RUM")
        p.busca.setText("nada parecido")
        p.procurar()
        self.assertIn("Nenhum produto", p.recado.text())


class TesteComprar(BaseJanela):
    def test_desmarca_quem_tem_saldo_errado_edita_soma_e_copia(self):
        bom, ruim = self.produto("CERVEJA", qt=10, custo=300), self.produto("AGUA", qt=-5, custo=100)
        self.historia(bom, 10)
        self.historia(ruim, 10)
        p = self.janela("comprar").paginas["comprar"]
        self.assertEqual([i["nome"] for i in p.escolhidos()], ["CERVEJA"])
        self.assertIn("desmarcados", p.recado.text())
        p.tabela.item(0, 3).setText("12")
        self.assertEqual(p.resumo.text(), "1 produto, R$ 36,00")
        self.assertEqual(p.tabela.item(0, 6).text(), "36,00")
        p.tabela.item(0, 3).setText("abc")
        self.assertEqual(p.tabela.item(0, 3).text(), "12")
        p.copiar()
        texto = QApplication.clipboard().text()
        self.assertIn("12 un de CERVEJA", texto)
        self.assertNotIn("AGUA", texto)
        self.assertIn("CERVEJA", p.relatorio())
        p.criar_pedido()
        self.assertIn("Escolha o fornecedor", p.recado.text())
        self.banco.inserir("fornecedores", {"nome": "DISTRIBUIDORA"})
        p.mostrar()
        p.criar_pedido()
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM lancamentos_estoque WHERE tipo = 'pedido'"), 0)

    def test_orcamento_avisa_quantos_dias_cobre(self):
        pid = self.produto("CERVEJA", custo=300)
        self.est.registrar_rapido(pid, "entrada", 1)
        self.historia(pid, 10, pesos={})
        p = self.janela("comprar").paginas["comprar"]
        p.orcamento.setText("100,00")
        p.calcular()
        self.assertRegex(p.recado.text(), r"cobre \d dias? de tudo, não 7")
        p.orcamento.setText("0,50")
        p.calcular()
        self.assertIn("não compra nem um dia", p.recado.text())
        self.assertFalse(p.btn_copiar.isEnabled())
        p.orcamento.setText("x")
        p.calcular()
        self.assertTrue(p.recado.text())


class TesteRaioXNaTela(BaseJanela):
    def test_liga_as_doses_marcadas(self):
        dose = self.produto("DOSE KYRIOS", qt=-18, preco=1500)
        garrafa = self.produto("GIN KYRIOS 950ML", qt=3)
        sem = self.produto("DOSE SEM GARRAFA", qt=-1)
        p = self.janela("raio_x").paginas["raio_x"]
        self.assertEqual(p.atual["chave"], "doses")
        linhas = {p.tabela.item(i, 0).text(): i for i in range(p.tabela.rowCount())}
        self.assertEqual(p.tabela.item(linhas["DOSE SEM GARRAFA"], 0).checkState(), Qt.CheckState.Unchecked)
        self.assertEqual(p.tabela.cellWidget(linhas["DOSE KYRIOS"], 2).text(), "950")
        p.consertar()
        self.assertIn("1 dose ligada", p.recado.text())
        self.assertEqual(self.est.produtos.consumos(dose, 19), [(garrafa, 0.9994)])
        self.assertEqual(self.banco.valor("SELECT controla_estoque FROM produtos WHERE id = ?", (sem,)), 1)
        p.tabela.item(0, 0).setCheckState(Qt.CheckState.Checked)
        p.consertar()
        self.assertIn("Escolha a garrafa", p.recado.text())

    def test_zera_so_os_marcados_depois_de_confirmar(self):
        a, b = self.produto("A", qt=-5), self.produto("B", qt=-9)
        j = self.janela("hoje")
        j.abrir_raio_x("negativos")
        p = j.paginas["raio_x"]
        p.tabela.item([p.tabela.item(i, 0).text() for i in range(2)].index("A"), 0).setCheckState(Qt.CheckState.Unchecked)
        with patch.object(j, "confirmar", return_value=False):
            p.consertar()
        self.assertEqual(self.saldo(b), -9)
        with patch.object(j, "confirmar", return_value=True):
            p.consertar()
        self.assertEqual((self.saldo(a), self.saldo(b)), (-5, 0))

    def test_servico_para_de_controlar_e_nada_errado_mostra_o_recado(self):
        pid = self.produto("ROSH NARGUILE", qt=0)
        self.historia(pid, 3, ate=10)
        p = self.janela("raio_x").paginas["raio_x"]
        p.parar_de_controlar()
        self.assertIn("Marque o que não é mercadoria", p.recado.text())
        p.tabela.item(0, 0).setCheckState(Qt.CheckState.Checked)
        p.parar_de_controlar()
        self.assertEqual(self.banco.valor("SELECT controla_estoque FROM produtos WHERE id = ?", (pid,)), 0)
        self.assertIn("Nada errado", p.explica.text())
        self.assertTrue(p.tabela.isHidden())


class TestePrateleiraDividida(BaseJanela):
    def test_conta_pelo_celular_do_dono_e_diz_que_so_ve_uma_parte(self):
        from src.controllers.estoque_inteligente_controller import CHAVE_PRATELEIRA
        from src.ui_qt.tema import texto
        pid = self.produto("CERVEJA", qt=-9)
        self.historia(pid, 5)
        self.banco.cfg_set(CHAVE_PRATELEIRA, "CAIXA DE CIMA")
        j = self.janela("contar")
        p = j.paginas["contar"]
        self.assertIn("celular do dono", p.nome.text())
        self.assertIn("CAIXA DE CIMA", p.motivo.text())
        for escondido in (p.lado, p.campo, p.pergunta, p.btn_gravar):
            self.assertTrue(escondido.isHidden())
        p.avulso(pid)
        self.assertTrue(p.campo.isHidden())
        j.abrir("hoje")
        self.assertTrue(j.paginas["hoje"].btn_contar.isHidden())
        self.assertIn("só deste caixa", j.paginas["hoje"].plano.text())
        self.assertNotIn("negativos", {a["chave"] for a in j.loja.raio_x()})             # quem julga o negativo é a soma
        with self.assertRaises(ErroNegocio):
            j.loja.zerar_negativos()
        self.assertTrue(any("divide a prateleira com CAIXA DE CIMA" in w.text() for w in j.findChildren(type(texto("")))))
        self.banco.cfg_set(CHAVE_PRATELEIRA, "")
        self.assertFalse(self.janela("contar").paginas["contar"].campo.isHidden())


class TestePaginas(BaseJanela):
    def test_todas_abrem_com_loja_cheia_vazia_e_cabem_em_1024(self):
        j = self.janela()
        for chave, *_ in tela.JanelaEstoqueInteligente.PAGINAS:
            j.abrir(chave)
        for n in range(8):
            pid = self.produto(f"CERVEJA DE NOME BEM COMPRIDO NUMERO {n} 350ML", qt=n * 10 - 20)
            self.historia(pid, 3 + n, ate=12)
        self.produto("DOSE VODKA", qt=-4)
        self.produto("VODKA 1L", qt=2)
        j.atualizar()
        j.resize(1024, 640)
        j.show()
        for chave, *_ in tela.JanelaEstoqueInteligente.PAGINAS:
            j.abrir(chave)
            self.aplicacao.processEvents()
            self.assertLessEqual(j.width(), 1024, chave)
            self.assertLessEqual(j.minimumSizeHint().width(), 1024, chave)
        self.assertIn("%", j.paginas["hoje"].nota.text())

    def test_a_contagem_entra_em_operacoes_do_caixa_e_some_quando_acaba(self):
        from src.ui_qt.caixa import JanelaCaixa
        for n in range(5):
            pid = self.produto(f"PRODUTO {n}", qt=-1)
            self.historia(pid, 3, ate=10)
        caixa = JanelaCaixa(self.ctx)
        self.janelas.append(caixa)
        self.assertFalse(caixa.acoes["contagem"].isVisible())
        self.assertEqual(caixa._avisar_contagem(), 5)
        self.assertEqual(caixa.acoes["contagem"].text(), "Contagem do dia (5)")
        loja = EstoqueInteligente(self.banco, self.adm)
        for c in loja.contagem_do_dia():
            loja.contar(c["produto_id"], 4)
        self.assertEqual(caixa._avisar_contagem(), 0)
        self.assertFalse(caixa.acoes["contagem"].isVisible())
