"""Caixa adicional: as atualizações automáticas da tela não viram erro quando a ligação com o principal pisca."""
from __future__ import annotations

import unittest
from unittest import mock
from pathlib import Path

from src.database import rede


class TesteTolerarQueda(unittest.TestCase):
    def setUp(self):
        rede._pausa_automaticas_ate = 0.0
        self.addCleanup(setattr, rede, "_pausa_automaticas_ate", 0.0)
        self.agora = 1000.0
        patcher = mock.patch.object(rede, "_relogio", lambda: self.agora)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_queda_pula_a_rodada_e_a_proxima_roda_depois_da_pausa(self):
        chamadas = []

        def atualizar():
            chamadas.append(1)
            if len(chamadas) == 1:
                raise rede.ErroLigacao("A ligação com o caixa principal caiu durante a operação.")
            return "ok"

        rodada = rede.tolerar_queda(atualizar, "teste")
        with self.assertLogs("pdv.rede", level="WARNING") as log:
            self.assertIsNone(rodada())
        self.assertIn("Atualização automática pulada (teste)", log.output[0])
        self.agora += rede.PAUSA_QUEDA_S + 1
        self.assertEqual(rodada(), "ok")

    def test_depois_da_queda_os_outros_relogios_nao_batem_na_porta(self):
        """Com o principal fora, cada tentativa espera a rede: os relógios da tela param juntos por um tempo, para a tela
        não congelar."""
        def cai():
            raise rede.ErroLigacao("sem ligação")

        outros = []
        with self.assertLogs("pdv.rede", level="WARNING"):
            rede.tolerar_queda(cai, "bandeira2")()
        outro = rede.tolerar_queda(lambda: outros.append(1) or "ok", "menu")
        self.agora += rede.PAUSA_QUEDA_S - 1
        self.assertIsNone(outro())
        self.assertEqual(outros, [])                      # nem tentou: ainda na pausa
        self.agora += 2
        self.assertEqual(outro(), "ok")
        self.assertEqual(outros, [1])

    def test_versao_diferente_e_outros_erros_continuam_subindo(self):
        def versao():
            raise rede.ErroVersaoDiferente("versão diferente", versao_principal="9.9.9")

        def outro():
            raise ValueError("bug de verdade")

        with self.assertRaises(rede.ErroVersaoDiferente):
            rede.tolerar_queda(versao)()
        with self.assertRaises(ValueError):
            rede.tolerar_queda(outro)()

    def test_relogios_da_tela_usam_a_tolerancia(self):
        raiz = Path(__file__).resolve().parents[1] / "src" / "ui_qt"
        esperado = {"quartos.py": 4, "app.py": 1, "caixa.py": 1, "cozinha.py": 1, "estado_nuvem.py": 1, "hotel.py": 1}
        for arquivo, quantos in esperado.items():
            self.assertEqual((raiz / arquivo).read_text(encoding="utf-8").count("rede.tolerar_queda("), quantos, arquivo)


if __name__ == "__main__":
    unittest.main()
