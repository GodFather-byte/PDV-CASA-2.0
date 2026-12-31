"""Janelas dentro da tela: ajuste automático de tamanho e Configurações sem campo cortado."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog, QLabel, QScrollArea, QVBoxLayout

from src.controllers.contexto import Contexto
from src.ui_qt import tema
from src.ui_qt.configuracoes import JanelaConfiguracoes
from tests.base import BaseTeste


class BaseJanelas(BaseTeste):
    @classmethod
    def setUpClass(cls):
        cls.aplicacao = QApplication.instance() or QApplication([])
        cls.aplicacao.setQuitOnLastWindowClosed(False)
        tema.aplicar(cls.aplicacao)

    def setUp(self):
        super().setUp()
        self.janelas = []
        self.addCleanup(self._fechar)
        self.area = self.aplicacao.primaryScreen().availableGeometry()

    def _fechar(self):
        for janela in self.janelas:
            janela.close()
            janela.deleteLater()
        self.aplicacao.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def nova(self, janela):
        self.janelas.append(janela)
        return janela

    def assertCabe(self, janela):
        self.assertLessEqual(janela.width(), self.area.width() - tema.RESERVA_LARGURA)
        self.assertLessEqual(janela.height(), self.area.height() - tema.RESERVA_ALTURA)
        self.assertGreaterEqual(janela.x(), self.area.left())
        self.assertGreaterEqual(janela.y(), self.area.top())
        self.assertLessEqual(janela.x() + janela.width(), self.area.right() + 1)
        self.assertLessEqual(janela.y() + janela.height(), self.area.bottom() + 1)


class TesteAjusteDeJanelas(BaseJanelas):
    def test_janela_maior_que_a_tela_e_reduzida_e_fica_inteira_dentro_dela(self):
        janela = self.nova(QDialog())
        QVBoxLayout(janela).addWidget(QLabel("conteúdo"))
        janela.resize(self.area.width() + 600, self.area.height() + 400)
        tema.ajustar_janela(janela)
        self.assertCabe(janela)
        self.assertIsNone(getattr(janela, "_will_rolagem", None))        # conteúdo pequeno não precisa de rolagem

    def test_janela_pequena_mantem_o_tamanho(self):
        janela = self.nova(QDialog())
        janela.resize(420, 300)
        tema.ajustar_janela(janela)
        self.assertEqual((janela.width(), janela.height()), (420, 300))
        self.assertCabe(janela)

    def test_conteudo_que_nao_cabe_ganha_rolagem_em_vez_de_ser_cortado(self):
        class Alta(QDialog):
            pass
        Alta.__module__ = "src.ui_qt.exemplo"                           # só as telas do sistema são embrulhadas
        janela = self.nova(Alta())
        campo = QLabel("campo alto")
        campo.setMinimumSize(300, self.area.height() + 500)
        QVBoxLayout(janela).addWidget(campo)
        tema.ajustar_janela(janela)
        self.assertCabe(janela)
        self.assertIsInstance(janela._will_rolagem, QScrollArea)
        self.assertIs(campo.window(), janela)                            # o campo continua na mesma janela
        tema.ajustar_janela(janela)                                      # repetir não embrulha de novo
        self.assertEqual(len(janela.findChildren(QScrollArea)), 1)

    def test_ajusta_na_primeira_exibicao_e_respeita_o_tamanho_que_o_usuario_escolher_depois(self):
        janela = self.nova(QDialog())
        janela.resize(self.area.width() + 300, 400)
        self.assertTrue(tema.ajustar_na_primeira_exibicao(janela))
        self.assertCabe(janela)
        janela.resize(500, 350)
        janela.move(self.area.left(), self.area.top())
        self.assertFalse(tema.ajustar_na_primeira_exibicao(janela))
        self.assertEqual((janela.x(), janela.y()), (self.area.left(), self.area.top()))
        filho = QLabel("não é janela", janela)
        self.assertFalse(tema.ajustar_na_primeira_exibicao(filho))

    def test_foco_em_janela_nova_dispara_o_ajuste_so_quando_ligado(self):
        self.addCleanup(tema.instalar_ajuste_de_janelas, self.aplicacao)
        tema.instalar_ajuste_de_janelas(self.aplicacao)
        self.assertFalse(tema._ajuste["ativo"])                          # tela fictícia dos testes: desligado
        janela = self.nova(QDialog())
        janela.resize(self.area.width() + 300, 400)
        janela.show()
        self.aplicacao.processEvents()
        tema._foco_mudou(janela.windowHandle())
        self.assertGreater(janela.width(), self.area.width())
        tema.instalar_ajuste_de_janelas(self.aplicacao, forcar=True)
        self.assertTrue(tema._ajuste["ativo"])
        tema._foco_mudou(janela.windowHandle())
        self.assertCabe(janela)
        tema._foco_mudou(None)                                           # foco saindo de todas as janelas: nada a fazer

    def test_desligar_no_encerramento_para_de_ouvir_o_foco(self):
        self.addCleanup(tema.instalar_ajuste_de_janelas, self.aplicacao)
        tema.instalar_ajuste_de_janelas(self.aplicacao, forcar=True)
        tema._desligar_ajuste()
        self.assertEqual(tema._ajuste, {"ativo": False, "ligado": False})
        tema._desligar_ajuste()                                          # repetir não quebra


    def test_encerramento_destroi_as_janelas_que_sobraram(self):
        from shiboken6 import isValid
        self.addCleanup(tema.instalar_ajuste_de_janelas, self.aplicacao)
        esquecida = QDialog()
        QVBoxLayout(esquecida).addWidget(QLabel("ficou aberta"))
        esquecida.show()
        tema.encerrar_janelas_restantes()
        self.assertFalse(isValid(esquecida))
        self.assertFalse(tema._ajuste["ligado"])


class TesteConfiguracoesCabem(BaseJanelas):
    def janela(self):
        ctx = Contexto(self.banco)
        ctx.operador = ctx.acesso.operador(self.operador_adm())
        return self.nova(JanelaConfiguracoes(ctx))

    def test_nenhum_assunto_rola_para_o_lado_nem_deixa_campo_fora_da_janela(self):
        janela = self.janela()
        janela.resize(700, 520)                                          # menor que um notebook de 1024x600
        janela.show()
        for assunto, dados in janela._paginas.items():
            dados.aberta = True                                          # com as opções avançadas à mostra
            janela.abrir_assunto(assunto)
            janela._filtrar()
            self.aplicacao.processEvents()
            self.assertEqual(janela.rolagem.horizontalScrollBar().maximum(), 0, assunto)
            pagina = janela.rolagem.widget()
            self.assertLessEqual(pagina.width(), janela.rolagem.viewport().width(), assunto)
            for secao in janela.campos.values():
                for chave, editor in secao.items():
                    if editor.isVisible():
                        self.assertLessEqual(editor.mapTo(pagina, editor.rect().topRight()).x(), pagina.width(), chave)

    def test_cada_assunto_mostra_so_as_opcoes_dele(self):
        janela = self.janela()
        janela.show()
        campos = janela.campos["config"]
        janela.abrir_assunto("mesas")
        self.assertTrue(campos["usar_rodizio"].isVisible())
        self.assertFalse(campos["usar_delivery"].isVisible())
        janela.busca.setText("rodízio")
        self.assertTrue(campos["usar_rodizio"].isVisible())
        self.assertFalse(campos["num_mesas"].isVisible())
        janela.busca.clear()
        self.assertTrue(campos["num_mesas"].isVisible())
