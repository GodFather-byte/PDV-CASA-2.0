"""O verificador local (`python -m tools.verificar`) acha os testes que o GitHub vai cobrar."""
import unittest

from tools.verificar import testes_para


class TesteEscolhaDosTestes(unittest.TestCase):
    def test_pelo_nome_e_por_quem_importa(self):
        achados = testes_para(["src/controllers/turno_controller.py"])
        self.assertIn("tests.test_caixa", achados)

    def test_os_que_varrem_o_codigo_sem_importar(self):
        self.assertIn("tests.test_grade", testes_para(["src/ui_qt/fechamento_turno.py"]))      # tabela nasce de Grade
        self.assertIn("tests.test_totem", testes_para(["src/database/esquema.py"]))            # versão do banco
        # Herda a base de test_qt_caixa, sem importar o caixa: uma janela presa nele só aparecia no GitHub.
        self.assertIn("tests.test_qt_caixa_operacoes", testes_para(["src/ui_qt/caixa.py"]))


if __name__ == "__main__":
    unittest.main()
