"""Caixa adicional: com o caixa principal mudo, a tela não fica presa esperando resposta (EA Superações, dezembro)."""
import socket
import threading
import time
import unittest
from unittest import mock

from src.database import rede
from tests.test_rede_caixas import BaseRede


class TesteSonda(BaseRede):
    def setUp(self):
        super().setUp()
        self.banco = self.adicional()
        self.sonda = rede.SondaPrincipal(self.url)
        self.sonda.TEMPO = 0.3
        rede._sonda = self.sonda
        self.addCleanup(setattr, rede, "_sonda", None)
        self.addCleanup(self.sonda.parar)

    def test_principal_vivo_responde_e_nada_muda(self):
        self.assertTrue(self.sonda.perguntar())
        self.assertFalse(rede.principal_fora())
        self.assertEqual(self.banco.valor("SELECT 1"), 1)

    def test_uma_ou_duas_falhas_nao_derrubam_ninguem(self):
        self.sonda.perguntar()
        with mock.patch.object(rede.ConexaoRemota, "perguntar", side_effect=rede.ErroLigacao("x")):
            self.sonda.perguntar()
            self.sonda.perguntar()
        self.assertFalse(rede.principal_fora())
        self.assertEqual(self.banco.valor("SELECT 1"), 1)

    def test_operacao_presa_termina_quando_a_sonda_conclui_e_a_transacao_nao_grava(self):
        """O principal para no meio (computador travado, cabo solto): a ligação existe, mas a resposta nunca vem."""
        self.sonda.perguntar()
        parado = threading.Event()
        self.addCleanup(parado.set)
        original = rede._Canal.receber

        def mudo(canal, *a, **k):
            if threading.current_thread().name.startswith("rede-caixa-"):
                mensagem = original(canal, *a, **k)
                parado.wait(20)
                return mensagem
            return original(canal, *a, **k)
        saiu = {}

        def operar():
            inicio = time.monotonic()
            try:
                self.banco.valor("SELECT COUNT(*) FROM vendas")
            except rede.ErroLigacao as erro:
                saiu.update(erro=str(erro), tempo=time.monotonic() - inicio)
        # No Windows o shutdown não acorda quem espera: o teste vale para os dois sistemas.
        with mock.patch.object(rede._Canal, "receber", mudo), \
                mock.patch.object(socket.socket, "shutdown", lambda *_: None):
            self.banco.valor("SELECT 1")                    # esta ainda passa: o servidor já esperava a mensagem
            self.sonda.perguntar()
            linha = threading.Thread(target=operar)
            linha.start()
            for _ in range(rede.SondaPrincipal.FALHAS):
                self.sonda.perguntar()
            linha.join(5)
            self.assertFalse(linha.is_alive())
        self.assertTrue(rede.principal_fora())
        self.assertLess(saiu["tempo"], 5)                    # eram 25 s
        inicio = time.monotonic()
        with self.assertRaisesRegex(rede.ErroLigacao, "volta a vender sozinho"):
            self.banco.valor("SELECT 1")                     # e o toque seguinte falha na hora
        self.assertLess(time.monotonic() - inicio, 0.2)
        parado.set()

    def test_volta_sozinho(self):
        self.sonda.perguntar()
        self.servidor.parar()
        for _ in range(rede.SondaPrincipal.FALHAS):
            self.assertFalse(self.sonda.perguntar())
        self.assertTrue(rede.principal_fora())
        porta = int(self.url.rsplit(":", 1)[1])
        novo = rede.ServidorBanco(self.caminho, self.chave, porta=porta, host="127.0.0.1")
        novo.iniciar()
        self.addCleanup(novo.parar)
        self.assertTrue(self.sonda.perguntar())
        self.assertFalse(rede.principal_fora())
        self.assertEqual(self.banco.valor("SELECT 1"), 1)

    def test_principal_que_reiniciou_depressa_nao_da_erro_no_primeiro_toque(self):
        """Atualizou e voltou antes de a sonda notar: a ligação antiga morreu parada e o caixa abre outra calado."""
        self.assertEqual(self.banco.valor("SELECT 1"), 1)
        self.servidor.parar()
        porta = int(self.url.rsplit(":", 1)[1])
        novo = rede.ServidorBanco(self.caminho, self.chave, porta=porta, host="127.0.0.1")
        novo.iniciar()
        self.addCleanup(novo.parar)
        time.sleep(0.2)
        self.assertEqual(self.banco.valor("SELECT 1"), 1)

    def test_versao_diferente_nao_e_queda(self):
        with mock.patch.object(rede.ConexaoRemota, "perguntar", side_effect=rede.ErroVersaoDiferente("v", "9.9.9")):
            for _ in range(5):
                self.assertTrue(self.sonda.perguntar())
        self.assertFalse(rede.principal_fora())
        self.assertEqual(self.sonda.versao_diferente.versao_principal, "9.9.9")

    def test_atualizacao_da_tela_desiste_sem_tentar(self):
        self.sonda.fora = True
        with rede.consulta_de_tela(), mock.patch.object(socket, "create_connection") as ligar:
            with self.assertRaises(rede.ErroLigacao):
                self.banco.valor("SELECT 1")
        ligar.assert_not_called()
        self.sonda.fora = False


if __name__ == "__main__":
    unittest.main()
