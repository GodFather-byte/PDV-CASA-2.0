"""Vigia de travamento: tela parada vira episódio com a pilha de onde parou; suspensão do computador não conta."""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from pathlib import Path

from src.core import erros_caixa
from src.core import vigia_travamento as vigia
from tests.base import BaseTeste


class Relogio:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class TesteVigiaTravamento(BaseTeste):
    def setUp(self):
        super().setUp()
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.arquivo = Path(pasta.name) / vigia.NOME_ARQUIVO
        self.relogio = Relogio()
        self.v = vigia.VigiaTravamento(self.arquivo, limite_s=8, relogio=self.relogio,
                                       thread_id=threading.get_ident())

    def passar(self, segundos: float, conferindo: bool = True):
        """Avança o relógio de segundo em segundo, com o vigia conferindo (a tela NÃO bate)."""
        achados = []
        for _ in range(int(segundos)):
            self.relogio.t += 1
            if conferindo:
                achado = self.v.conferir()
                if achado:
                    achados.append(achado)
        return achados

    def test_tela_viva_nao_gera_episodio(self):
        for _ in range(30):
            self.relogio.t += 1
            self.v.bater()
            self.assertIsNone(self.v.conferir())
        self.assertFalse(self.arquivo.exists())

    def test_tela_parada_grava_a_pilha_e_volta_registrando(self):
        achados = self.passar(9)
        self.assertEqual(len(achados), 1)                     # um episódio só, por mais que dure
        self.assertIn("test_vigia_travamento.py", achados[0]["trilha"])         # a pilha mostra onde a tela parou
        self.assertTrue(self.arquivo.exists())
        self.assertEqual(self.passar(20), [])
        gravado = json.loads(self.arquivo.read_text(encoding="utf-8"))
        self.assertGreaterEqual(gravado["segundos"], 18)      # a duração vai sendo atualizada no arquivo
        episodio = self.v.bater()
        self.assertGreaterEqual(episodio["segundos"], 29)
        self.assertNotIn("_desde", episodio)
        self.assertTrue(vigia.registrar_pendente(self.arquivo, self.banco, episodio))
        self.assertFalse(self.arquivo.exists())
        erro = self.banco.um("SELECT * FROM erros_caixa")
        self.assertEqual((erro["nivel"], erro["modulo"]), ("warning", "travamento"))
        self.assertIn("parada por mais de 8 s", erro["mensagem"])
        self.assertIn("parada=29s", erro["contexto"])
        self.assertIsNone(self.v.bater())                     # já registrado: não repete

    def test_programa_fechado_travado_registra_na_proxima_abertura(self):
        self.passar(12)
        self.assertTrue(self.arquivo.exists())
        # o operador fechou o programa: na próxima abertura o arquivo ainda está lá
        self.assertTrue(vigia.registrar_pendente(self.arquivo, self.banco))
        erro = self.banco.um("SELECT * FROM erros_caixa")
        self.assertIn("fechado travado", erro["mensagem"])
        self.assertFalse(self.arquivo.exists())
        self.assertFalse(vigia.registrar_pendente(self.arquivo, self.banco))   # sem arquivo, nada a fazer

    def test_computador_suspenso_nao_conta(self):
        self.relogio.t += 600                                  # o vigia também ficou parado: o PC dormiu
        self.assertIsNone(self.v.conferir())
        self.assertEqual(self.passar(5), [])
        self.assertFalse(self.arquivo.exists())

    def test_pilha_sem_pasta_do_usuario(self):
        trilha = vigia.pilha_da_thread(threading.get_ident())
        self.assertTrue(trilha.splitlines()[0].startswith("src/core/vigia_travamento.py:"))
        self.assertNotIn(str(Path.home()), trilha)

    def test_arquivo_estragado_nao_derruba(self):
        self.arquivo.write_text("{não é json", encoding="utf-8")
        self.assertFalse(vigia.registrar_pendente(self.arquivo, self.banco))
        self.assertFalse(self.arquivo.exists())

    def test_iniciar_e_parar_a_thread(self):
        v = vigia.VigiaTravamento(self.arquivo, intervalo_s=0.01)
        v.iniciar()
        v.parar()
        self.assertIsNone(v._thread)


class TesteSemBanco(unittest.TestCase):
    def test_sem_banco_ligado_nao_levanta(self):
        anterior = erros_caixa._banco
        erros_caixa.ligar(None)
        self.addCleanup(erros_caixa.ligar, anterior)
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = Path(pasta) / vigia.NOME_ARQUIVO
            arquivo.write_text(json.dumps({"segundos": 3, "trilha": "x"}), encoding="utf-8")
            self.assertTrue(vigia.registrar_pendente(arquivo))
            self.assertFalse(arquivo.exists())


if __name__ == "__main__":
    unittest.main()
