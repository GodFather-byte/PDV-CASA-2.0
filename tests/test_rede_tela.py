"""A tela do caixa adicional não fica parada quando o caixa principal demora ou não responde.

Venda e recebimento continuam com a espera longa (trava de escrita do SQLite). O que a tela faz sozinha
(menu, pedidos, relógio) desiste dentro de um limite curto e o caixa segue aberto.
"""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import socket
import threading
import time
import unittest
from unittest import mock

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from src.controllers.acesso_controller import AcessoController
from src.database import rede
from src.ui_qt.app import App, JanelaPrincipal
from tests.test_rede_caixas import BaseRede


def _mudo():
    """Socket ligado a alguém que aceita os bytes e nunca responde."""
    escuta = socket.socket()
    escuta.bind(("127.0.0.1", 0))
    escuta.listen(1)
    porta = escuta.getsockname()[1]

    def drenar():
        try:
            conn, _ = escuta.accept()
        except OSError:
            return
        try:
            while conn.recv(65536):
                pass
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    threading.Thread(target=drenar, name="rede-mudo", daemon=True).start()
    cliente = socket.create_connection(("127.0.0.1", porta), timeout=2)
    cliente.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    # O timeout=2 vale só para ligar. create_connection deixa esse prazo no socket; no Windows
    # ele vence junto com o join(2) do teste da venda e a thread parece ter acabado. A ligação
    # de verdade, depois de pronta, espera TEMPO_RESPOSTA (a venda), não o prazo de conectar.
    cliente.settimeout(rede.TEMPO_RESPOSTA)
    return escuta, cliente


class TesteTelaNaoTrava(BaseRede):
    def setUp(self):
        super().setUp()
        rede._pausa_automaticas_ate = 0.0
        self.addCleanup(setattr, rede, "_pausa_automaticas_ate", 0.0)

    def test_cfg_e_permissao_nao_repetem_a_rede(self):
        """O login fazia dezenas de consultas iguais. Com o espelho, são duas idas à rede."""
        banco = self.adicional()
        acesso = AcessoController(banco)
        operador = acesso.autenticar("ADM", "ADM")
        modulo = banco.valor("SELECT modulo FROM acessos ORDER BY modulo LIMIT 1")
        banco._espelho_cfg = None
        banco._espelho_acessos = None
        original = banco.conexao._chamar
        chamadas = []

        def conta(mensagem):
            chamadas.append(mensagem.get("s"))
            time.sleep(0.05)
            return original(mensagem)

        banco.conexao._chamar = conta
        inicio = time.monotonic()
        for _ in range(40):
            banco.cfg("tema_visual", "")
            banco.cfg_bool("usar_mesas", True)
            acesso.nivel_modulo(modulo)
            acesso.pode(operador, modulo)
        duracao = time.monotonic() - inicio
        self.assertEqual(len(chamadas), 2, chamadas)
        self.assertLess(duracao, 1.0)
        self.assertEqual(acesso.nivel_modulo(modulo),
                         self.principal.valor("SELECT nivel FROM acessos WHERE modulo = ?", (modulo,)))

    def test_gravacao_desfeita_nao_fica_no_espelho(self):
        banco = self.adicional()
        banco.recarregar_espelho()
        with self.assertRaises(RuntimeError):
            with banco.transacao():
                banco.cfg_set("chave_teste_tela", "sujo")
                self.assertEqual(banco.cfg("chave_teste_tela"), "sujo")
                raise RuntimeError("desfaz")
        self.assertEqual(banco.cfg("chave_teste_tela", ""), "")
        banco.cfg_set("chave_teste_tela", "limpo")
        self.assertEqual(banco.cfg("chave_teste_tela"), "limpo")
        self.assertEqual(self.principal.cfg("chave_teste_tela"), "limpo")

    def test_servidor_lento_nao_acumula_consultas_na_tela(self):
        banco = self.adicional()
        original = banco.conexao._chamar
        chamadas = []

        def lento(mensagem):
            time.sleep(0.4)
            chamadas.append(1)
            return original(mensagem)

        banco.conexao._chamar = lento
        inicio = time.monotonic()
        with self.assertRaises(rede.ErroLigacao):
            with rede.consulta_de_tela():
                for _ in range(30):
                    banco.valor("SELECT 1")
        duracao = time.monotonic() - inicio
        self.assertLess(duracao, rede.ORCAMENTO_TELA + 1.2)
        self.assertLess(len(chamadas), 15)
        self.assertGreater(len(chamadas), 1)

    def test_servidor_mudo_nao_segura_a_consulta_da_tela(self):
        banco = self.adicional()
        self.assertEqual(banco.valor("SELECT 1"), 1)
        escuta, cliente = _mudo()
        self.addCleanup(escuta.close)
        self.addCleanup(cliente.close)
        original = banco.conexao._canal.sock
        self.addCleanup(original.close)
        banco.conexao._canal.sock = cliente
        inicio = time.monotonic()
        with self.assertRaises(rede.ErroLigacao) as erro:
            with rede.consulta_de_tela():
                banco.valor("SELECT 1")
        duracao = time.monotonic() - inicio
        self.assertLess(duracao, rede.TEMPO_TELA + 1.0)
        self.assertIn("não respondeu a tempo", str(erro.exception))
        self.assertEqual(banco.valor("SELECT 1"), 1)

    def test_ligar_em_quem_nao_responde_nao_passa_do_limite(self):
        escuta = socket.socket()
        escuta.bind(("127.0.0.1", 0))
        escuta.listen(1)
        self.addCleanup(escuta.close)

        def segurar():
            try:
                conn, _ = escuta.accept()
            except OSError:
                return
            time.sleep(30)
            try:
                conn.close()
            except OSError:
                pass

        threading.Thread(target=segurar, daemon=True).start()
        conexao = rede.ConexaoRemota(["127.0.0.1"], escuta.getsockname()[1], rede.nova_chave(), 2, "pc-teste")
        self.addCleanup(conexao.close)
        inicio = time.monotonic()
        with self.assertRaises(rede.ErroLigacao):
            with rede.consulta_de_tela():
                conexao.execute("SELECT 1")
        self.assertLess(time.monotonic() - inicio, rede.TEMPO_TELA + 1.0)

    def test_venda_continua_com_a_espera_longa(self):
        """Fora da atualização da tela, um principal mudo não é cortado no limite curto: a venda ainda espera."""
        banco = self.adicional()
        self.assertEqual(banco.valor("SELECT 1"), 1)
        escuta, cliente = _mudo()
        self.addCleanup(escuta.close)
        self.addCleanup(cliente.close)
        original = banco.conexao._canal.sock
        self.addCleanup(original.close)
        banco.conexao._canal.sock = cliente
        entrou = threading.Event()
        resultado = []

        def trabalhar():
            entrou.set()
            try:
                banco.valor("SELECT 1")
                resultado.append("ok")
            except Exception as erro:  # noqa: BLE001 - o teste olha a mensagem
                resultado.append(str(erro))

        thread = threading.Thread(target=trabalhar)
        thread.start()
        self.assertTrue(entrou.wait(2))
        thread.join(2.0)
        self.assertTrue(thread.is_alive())
        # Fechar o socket de outra thread nem sempre acorda o recv (no Linux ele espera o timeout).
        # shutdown corta a ligação na hora, que é o que o teste quer observar.
        try:
            cliente.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        cliente.close()
        thread.join(5)
        self.assertFalse(thread.is_alive())
        self.assertTrue(resultado)
        self.assertIn("caiu durante a operação", resultado[0])

    def test_orcamento_estoura_sem_nova_consulta(self):
        banco = self.adicional()
        envios = []
        enviar = banco.conexao._canal.enviar

        def conta_envio(mensagem):
            envios.append(mensagem.get("s"))
            return enviar(mensagem)

        banco.conexao._canal.enviar = conta_envio
        agora = {"t": 1000.0}
        with mock.patch.object(rede, "_relogio", lambda: agora["t"]):
            with self.assertRaises(rede.ErroLigacao):
                with rede.consulta_de_tela():
                    banco.valor("SELECT 1")
                    agora["t"] = 1000.0 + rede.ORCAMENTO_TELA
                    banco.valor("SELECT 1")
        self.assertEqual(envios, ["SELECT 1"])


class TesteMenuAvisado(BaseRede):
    @classmethod
    def setUpClass(cls):
        cls.aplicacao = QApplication.instance() or QApplication([])
        cls.aplicacao.setQuitOnLastWindowClosed(False)

    def setUp(self):
        super().setUp()
        rede._pausa_automaticas_ate = 0.0
        self.addCleanup(setattr, rede, "_pausa_automaticas_ate", 0.0)

    def test_menu_nao_trava_e_avisa_quando_o_principal_nao_responde(self):
        remoto = self.adicional()
        app = App(remoto, self.aplicacao)
        self.addCleanup(self.aplicacao.aboutToQuit.disconnect, app._ao_sair)
        self.addCleanup(app.finalizar)
        with mock.patch("src.ui_qt.app.ServicoFilaImpressao"), \
                mock.patch("src.controllers.utilitario_controller.UtilitarioController.backup_automatico"):
            app.iniciar()
            vigia = getattr(app, "_vigia_principal", None)
            if vigia is not None:
                vigia.stop()
            app.ctx.operador = app.ctx.acesso.autenticar("ADM", "ADM")
            principal = JanelaPrincipal(app)
            principal._fechamento_autorizado = True
            principal._timer.stop()
            principal.vigia_pedidos.timer.stop()
            principal.vigia_pedidos._buscando = True
            self.assertTrue(principal.aviso_rede.isHidden())
            escuta, cliente = _mudo()
            self.addCleanup(escuta.close)
            self.addCleanup(cliente.close)
            original = remoto.conexao._canal.sock
            self.addCleanup(original.close)
            remoto.conexao._canal.sock = cliente
            inicio = time.monotonic()
            principal.atualizar()
            duracao = time.monotonic() - inicio
        self.assertLess(duracao, rede.TEMPO_TELA + 1.0)
        self.assertFalse(principal.aviso_rede.isHidden())
        self.assertIn("continua aberto", principal.aviso_rede.text())
        bateu = []
        QTimer.singleShot(0, lambda: bateu.append(1))
        self.aplicacao.processEvents()
        self.assertEqual(bateu, [1])


if __name__ == "__main__":
    unittest.main()
