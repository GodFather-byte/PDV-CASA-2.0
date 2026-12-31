"""As configurações por assunto (src/core/assuntos_config.py): nenhuma opção fica sem lugar, sem nome ou repetida."""
import unittest
from collections import Counter

from src.controllers.config_controller import CAMPOS_CONFIG, CAMPOS_LOJA
from src.core import assuntos_config as assuntos
from src.core import edicao


class TesteAssuntos(unittest.TestCase):
    def test_toda_opcao_tem_um_lugar_so_e_um_nome_curto(self):
        reais = [c[0] for c in CAMPOS_LOJA] + [c[0] for c in CAMPOS_CONFIG if c[3] != "Telegram"]
        postas = Counter(chave for a in assuntos.ASSUNTOS for c in a.cartoes for chave in c.chaves)
        self.assertEqual([c for c, n in postas.items() if n > 1], [])
        self.assertEqual(set(reais) - set(postas), set(), "opção nova sem assunto")
        self.assertEqual(set(postas) - set(reais), set(), "assunto com opção que não existe mais")
        self.assertEqual(set(reais) - set(assuntos.TEXTOS), set(), "opção nova sem nome curto")
        for chave, (curto, ajuda) in assuntos.TEXTOS.items():
            self.assertLessEqual(len(curto), 58, chave)
            self.assertLessEqual(len(ajuda), 190, chave)
            self.assertFalse(curto.endswith("."), chave)

    def test_o_que_liga_o_assunto_esta_nele(self):
        for assunto in assuntos.ASSUNTOS:
            if assunto.liga:
                self.assertIn(assunto.liga, {c for cartao in assunto.cartoes for c in cartao.chaves}, assunto.chave)

    def test_adega_nao_fica_com_assunto_de_boate(self):
        fora = edicao.ocultas_na_loja("willadega", False)
        for nome in ("noite", "quartos", "hotel"):
            chaves = {c for cartao in assuntos.POR_CHAVE[nome].cartoes for c in cartao.chaves}
            self.assertEqual(chaves - fora, set(), nome)

    def test_o_que_vai_para_a_nuvem(self):
        campo = next(c for c in CAMPOS_CONFIG if c[0] == "nfce_cbs_aliquota")
        self.assertEqual(assuntos.publico(campo), {
            "curto": "CBS (%)", "ajuda": "Em 2026, 0.90.", "assunto": "fiscal", "cartao": "Impostos padrão dos produtos",
            "avancado": True})
        self.assertEqual(assuntos.publico(("inventada", "Opção nova", "sn", "Caixa")), {"curto": "Opção nova", "ajuda": ""})

    def test_a_retaguarda_recebe_na_ordem_da_tela_mesmo_de_caixa_antigo(self):
        try:
            from backend.retaguarda import com_assuntos
        except (ImportError, RuntimeError):
            self.skipTest("fastapi não instalado")
        antigo = {"edicao": "willadega", "config": {"valores": {"usar_delivery": "S"}, "campos": [
            {"chave": "usar_delivery", "rotulo": "Delivery", "tipo": "sn", "secao": "Módulos", "opcoes": None},
            {"chave": "do_futuro", "rotulo": "Opção que a nuvem não conhece", "tipo": "sn", "secao": "Caixa", "opcoes": None},
            {"chave": "limite_gaveta", "rotulo": "Avisar", "tipo": "int", "secao": "Caixa", "opcoes": None}]}}
        config = com_assuntos(antigo)["config"]
        self.assertEqual([c["chave"] for c in config["campos"]], ["limite_gaveta", "usar_delivery", "do_futuro"])
        self.assertEqual([a["chave"] for a in config["assuntos"]], ["turno", "entrega"])
        self.assertEqual(config["campos"][2]["curto"], "Opção que a nuvem não conhece")
        self.assertNotIn("assunto", config["campos"][2])
        self.assertEqual(config["valores"], {"usar_delivery": "S"})
        self.assertNotIn("assuntos", antigo["config"])                       # o espelho guardado não é alterado
        self.assertIsNone(com_assuntos(None))


if __name__ == "__main__":
    unittest.main()
