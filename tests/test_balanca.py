"""Leitura da balança serial sem hardware: uma balança simulada que se comporta como a Toledo Prix 3 Fit
(protocolo P05: só responde ao ENQ, na velocidade em que foi configurada)."""
from __future__ import annotations

import sys
import types
import unittest
from unittest import mock

from src.hardware import dispositivos
from src.hardware.dispositivos import Balanca, DispositivoIndisponivel, PesoInstavel, interpretar_peso


class BalancaSimulada:
    """Faz o papel da porta serial. `respostas` saem uma por ENQ recebido; em outra velocidade, fica muda."""

    def __init__(self, respostas, velocidade=2400, continua=b""):
        self.respostas, self.velocidade, self.continua = list(respostas), velocidade, continua
        self.aberturas, self.perguntas = [], 0
        self._atual, self._pendente = None, b""

    def abrir(self, porta, velocidade, timeout=None):
        self.aberturas.append(velocidade)
        self._atual = velocidade
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def reset_input_buffer(self):
        self._pendente = b""

    def write(self, dado):
        if dado == dispositivos.ENQ and self._atual == self.velocidade:
            self.perguntas += 1
            self._pendente = self.respostas.pop(0) if len(self.respostas) > 1 else self.respostas[0]

    def read(self, n):
        if self.continua and self._atual == self.velocidade and not self._pendente:
            return self.continua                       # modo contínuo: manda sem ninguém pedir
        dado, self._pendente = self._pendente, b""
        return dado


def modulo_serial():
    mod = types.ModuleType("serial")
    mod.SerialException = type("SerialException", (Exception,), {})
    mod.Serial = None
    return mod


class TesteBalanca(unittest.TestCase):
    def setUp(self):
        dispositivos._velocidade_que_funcionou.clear()
        self.addCleanup(dispositivos._velocidade_que_funcionou.clear)

    def ler(self, simulada, modelo="Toledo"):
        with mock.patch.dict(sys.modules, {"serial": modulo_serial()}):
            return Balanca(modelo, "COM3", abrir=simulada.abrir, esperar=lambda _: None).ler_peso()

    def test_interpreta_as_respostas_do_protocolo(self):
        self.assertEqual(interpretar_peso(b"\x0201234\x03"), 1.234)
        self.assertEqual(interpretar_peso(b"lixo\x02012500\x03"), 12.5)
        self.assertEqual(interpretar_peso(b"\x0200100\x03\x0200350\x03"), 0.35)      # vale a última resposta inteira
        self.assertEqual(interpretar_peso(b"\x0200,485\x03"), 0.485)                # peso já em kg, com vírgula
        self.assertEqual(interpretar_peso(b"\x021.250\x03"), 1.25)
        self.assertEqual(interpretar_peso(b"\x0200485;01390;00674\x03"), 0.485)      # peso, preço/kg e total
        self.assertIsNone(interpretar_peso(b"\x0200485"))                           # ainda chegando: sem fim
        self.assertIsNone(interpretar_peso(b""))
        self.assertIsNone(interpretar_peso(b"\x02012"))                               # resposta pela metade
        self.assertIsNone(interpretar_peso(b"\x02ABCDE\x03"))
        with self.assertRaises(PesoInstavel):
            interpretar_peso(b"\x02IIIII\x03")
        with self.assertRaisesRegex(DispositivoIndisponivel, "negativo"):
            interpretar_peso(b"\x02NNNNN\x03")
        with self.assertRaisesRegex(DispositivoIndisponivel, "acima do limite"):
            interpretar_peso(b"\x02SSSSS\x03")

    def test_prix_3_fit_so_responde_ao_enq_e_na_velocidade_dela(self):
        prix = BalancaSimulada([b"\x0200485\x03"], velocidade=2400)       # 485 g de sorvete
        self.assertEqual(self.ler(prix), 0.485)
        self.assertEqual((prix.aberturas, prix.perguntas), ([2400], 1))
        ajustada = BalancaSimulada([b"\x0201250\x03"], velocidade=4800)   # o técnico deixou em 4800
        self.assertEqual(self.ler(ajustada), 1.25)
        self.assertEqual(ajustada.aberturas, [2400, 9600, 4800])
        self.assertEqual(self.ler(ajustada), 1.25)                         # da segunda vez vai direto na que funcionou
        self.assertEqual(ajustada.aberturas[3:], [4800])

    def test_peso_oscilando_pergunta_de_novo_e_desiste_com_aviso(self):
        parou = BalancaSimulada([b"\x02IIIII\x03", b"\x02IIIII\x03", b"\x0200730\x03"])
        self.assertEqual(self.ler(parou), 0.73)
        self.assertEqual(parou.perguntas, 3)
        with self.assertRaisesRegex(DispositivoIndisponivel, "oscilando"):
            self.ler(BalancaSimulada([b"\x02IIIII\x03"]))

    def test_prato_vazio_negativo_e_balanca_muda(self):
        with self.assertRaisesRegex(DispositivoIndisponivel, "marcando zero"):
            self.ler(BalancaSimulada([b"\x0200000\x03"]))
        with self.assertRaisesRegex(DispositivoIndisponivel, "negativo"):
            self.ler(BalancaSimulada([b"\x02NNNNN\x03"]))
        muda = BalancaSimulada([b""])
        with self.assertRaisesRegex(DispositivoIndisponivel, "não respondeu.*C14 em P05A"):
            self.ler(muda)
        self.assertEqual(muda.aberturas, [2400, 9600, 4800])

    def test_balanca_em_modo_continuo_e_dados_estranhos_aparecem_no_aviso(self):
        continua = BalancaSimulada([b""], velocidade=9600, continua=b"\x0200640\x03\x0200640\x03")
        self.assertEqual(self.ler(continua), 0.64)                         # manda sozinha, sem ENQ
        estranha = BalancaSimulada([b"\x02)0 001250000000\r"], velocidade=4800)
        with self.assertRaisesRegex(DispositivoIndisponivel, r"não entendeu.*4800: 02 29 30 20 30 30 31 32 35"):
            self.ler(estranha)
        with self.assertRaisesRegex(DispositivoIndisponivel, "Nada chegou pela porta"):
            self.ler(BalancaSimulada([b""]))

    def test_resposta_real_da_prix_3_fit_do_delicioz(self):
        """Copiada do teste do sistema antigo da loja (COM3, 4800): STX, "00.434" e CR no fim, sem ETX."""
        self.assertEqual(interpretar_peso(b"\x0200.434\r"), 0.434)
        prix = BalancaSimulada([b"\x0200.434\r"], velocidade=4800)
        self.assertEqual(self.ler(prix), 0.434)

    def test_porta_que_nao_abre(self):
        def abrir(*a, **kw):
            raise OSError("could not open port 'COM3'")
        with mock.patch.dict(sys.modules, {"serial": modulo_serial()}):
            with self.assertRaisesRegex(DispositivoIndisponivel, "abrir a porta COM3"):
                Balanca("Toledo", "COM3", abrir=abrir).ler_peso()

    def test_sem_pyserial_avisa_em_vez_de_quebrar(self):
        with mock.patch.dict(sys.modules, {"serial": None}):
            with self.assertRaisesRegex(DispositivoIndisponivel, "pyserial"):
                Balanca("Toledo", "COM1").ler_peso()

    def test_nao_configurada(self):
        with self.assertRaises(DispositivoIndisponivel):
            Balanca().ler_peso()


if __name__ == "__main__":
    unittest.main()
