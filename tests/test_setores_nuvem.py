"""Cozinha x adega na nuvem: o relatório em PDF do período, o e-mail diário e a IA separam o valor dos lanches do
valor da adega, e o cardápio digital ganha as abas "Lanches e porções" e "Adega". Loja sem cozinha fica como era."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from datetime import datetime

from src.controllers.cadastro_controller import CadastroController
from src.sync import cardapio_envio
from tests.test_caixa import BaseCaixa
from tests.test_copiloto_caixa import BaseVendas, copiloto
from tests.test_painel_dono import TOKENS, TestClient, cabecalho, nuvem, preparar_lojas
from tests.test_relatorio_horario import texto_do_pdf

try:
    from backend import cardapio as cardapio_nuvem, relatorio_diario, relatorio_horario as rh, setores
except (ImportError, RuntimeError):
    cardapio_nuvem = relatorio_diario = rh = setores = None


def criar_cozinha(teste) -> int:
    """Grupo LANCHES com o subgrupo que imprime na cozinha e um X-BURGER de R$ 25,00 nele."""
    cad = CadastroController(teste.banco)
    grupo = cad.salvar("grupos", {"nome": "LANCHES"})
    sub = cad.salvar("subgrupos", {"nome": "HAMBURGUER", "grupo_id": grupo, "impressora_remota": "S"})
    burger = teste.novo_produto("X-BURGER", 2500, codigo="33")
    teste.banco.executar("UPDATE produtos SET subgrupo_id = ? WHERE id = ?", (sub, burger))
    return burger


@unittest.skipIf(setores is None, "Dependências da nuvem ausentes")
class TesteContaPorSetor(unittest.TestCase):
    def test_cozinha_primeiro_principal_depois_e_cancelado_fica_de_fora(self):
        vendas = [
            {"itens": [{"area": "Adega", "cozinha": False, "quantidade": 2, "total_cent": 1600},
                       {"area": "Cozinha", "cozinha": True, "quantidade": 1, "total_cent": 2500},
                       {"area": "Cozinha", "cozinha": True, "quantidade": 1, "total_cent": 2500, "cancelado": 1}]},
            {"itens": [{"area": "  Chapa  ", "cozinha": True, "quantidade": 1.5, "total_cent": 900}]},
        ]
        self.assertEqual(setores.por_setor(vendas), [
            {"nome": "Chapa", "quantidade": 1.5, "valor_cent": 900, "cozinha": True},
            {"nome": "Cozinha", "quantidade": 1.0, "valor_cent": 2500, "cozinha": True},
            {"nome": "Adega", "quantidade": 2.0, "valor_cent": 1600, "cozinha": False}])

    def test_sem_setor_em_nenhum_item_nao_ha_o_que_separar(self):
        self.assertEqual(setores.por_setor([{"itens": [{"nome": "SKOL", "quantidade": 1, "total_cent": 800}]}]), [])
        self.assertEqual(setores.por_setor([]), [])

    def test_venda_antiga_no_meio_do_periodo_aparece_como_sem_setor_e_lixo_nao_derruba(self):
        vendas = [{"itens": [{"area": "Cozinha", "cozinha": True, "quantidade": 1, "total_cent": 2500}]},
                  {"itens": [{"nome": "SKOL", "quantidade": 3, "total_cent": 2400},          # caixa ainda sem a versão nova
                             {"area": "", "cozinha": True, "quantidade": "x", "total_cent": None}, "lixo", None]},
                  {"itens": "não é lista"}, {}]
        self.assertEqual(setores.por_setor(vendas), [
            {"nome": "Cozinha", "quantidade": 1.0, "valor_cent": 2500, "cozinha": True},
            {"nome": setores.SEM_SETOR, "quantidade": 3.0, "valor_cent": 2400, "cozinha": False}])


@unittest.skipIf(TestClient is None or copiloto is None or rh is None, "Dependências da nuvem ausentes")
class TesteRelatoriosPorSetor(BaseVendas):
    PERIODO = (datetime(2026, 10, 3, 20), datetime(2026, 10, 4, 8))

    def noite_com_lanche(self):
        """21h: 1 X-BURGER e 2 AGUA. 22h: 2 X-BURGER no Pix. Um X-BURGER de venda cancelada não conta."""
        self.banco.cfg_set("setor_principal_nome", "Adega")
        burger = criar_cozinha(self)
        self.venda_fechada((burger, 1), (self.agua, 2))
        self.avancar(hours=1)
        self.venda_fechada((burger, 2), forma="Pix")
        desistiu = self.venda_fechada((burger, 1))
        self.caixa.cancelar_venda(desistiu["id"], "cliente desistiu")
        self.subir()
        self.relogio_da_nuvem(datetime(2026, 10, 3, 23, 30))

    def relatorios(self):
        with nuvem.SessionLocal() as db:
            horario = rh.montar(db, "ADEGA-1", *self.PERIODO, agora=datetime(2026, 10, 4, 8, 1))
            _, diario = relatorio_diario.montar(db, "ADEGA-1", "2026-10-03")
        return horario, diario

    def test_pdf_do_periodo_email_diario_e_a_ia_separam_cozinha_e_adega(self):
        self.noite_com_lanche()
        self.assertEqual(self.consultar("resumo_vendas")["setores"], [
            {"setor": "Cozinha", "itens": "3", "valor": "R$ 75,00"}, {"setor": "Adega", "itens": "2", "valor": "R$ 7,00"}])
        horario, diario = self.relatorios()
        completo = horario["texto_completo"]
        linhas = completo.splitlines()
        cabecalho_setor = next(n for n, linha in enumerate(linhas) if linha.startswith("Por setor (valor dos produtos)"))
        self.assertLess(linhas.index("1. RESUMO"), cabecalho_setor)
        self.assertLess(cabecalho_setor, linhas.index("2. FORMAS DE PAGAMENTO"))
        self.assertEqual([linha.split() for linha in linhas[cabecalho_setor + 1:cabecalho_setor + 3]],
                         [["Cozinha", "3", "R$", "75,00", "91%"], ["Adega", "2", "R$", "7,00", "9%"]])
        self.assertLessEqual(max(len(linha) for linha in completo.splitlines()), rh.W)
        self.assertIn("Cozinha", texto_do_pdf(horario["pdf"]))
        for trecho in ("POR SETOR (valor dos produtos)", "- Cozinha: R$ 75,00 em 3 item(ns)", "- Adega: R$ 7,00 em 2 item(ns)"):
            self.assertIn(trecho, horario["texto"])
        for trecho in ("POR SETOR", "- Cozinha: R$ 75,00 em 3 item(ns) (91%)", "- Adega: R$ 7,00 em 2 item(ns) (9%)"):
            self.assertIn(trecho, diario)
        self.assertLess(diario.index("POR SETOR"), diario.index("COMO FOI PAGO"))
        # Os setores somam o mesmo que o faturamento do período (aqui sem desconto, serviço nem taxa).
        self.assertIn("Vendeu R$ 82,00 em 2 venda(s).", horario["texto"])

    def test_painel_do_dono_mostra_cozinha_e_adega_no_bloco_por_setor(self):
        from backend import painel
        self.noite_com_lanche()
        with nuvem.SessionLocal() as db:
            bar = painel.indicadores_bar(painel._vendas_do_dia(db, "ADEGA-1", "2026-10-03"))
        self.assertEqual([(s["nome"], s["valor_cent"], s["quantidade"]) for s in bar["setores"]],
                         [("Cozinha", 7500, 3.0), ("Adega", 700, 2.0)])
        self.assertTrue(bar["setores_sincronizados"])
        # Sem `area` (loja sem cozinha ou caixa antigo) vale o setor de impressão, como sempre foi.
        antigo = painel.indicadores_bar([{"status": "fechada", "itens": [
            {"nome": "SKOL", "quantidade": 1, "total_cent": 800, "setor": ""},
            {"nome": "CAIPIRINHA", "quantidade": 1, "total_cent": 1500, "setor": "Bar"}]}])
        self.assertEqual([s["nome"] for s in antigo["setores"]], ["Bar", "Sem setor"])

    def test_loja_sem_cozinha_fica_com_os_relatorios_de_sempre(self):
        self.noite()
        self.assertEqual(self.consultar("resumo_vendas")["setores"], [])
        horario, diario = self.relatorios()
        self.assertNotIn("Por setor", horario["texto_completo"])
        self.assertNotIn("POR SETOR", horario["texto"])
        self.assertNotIn("POR SETOR", diario)
        self.assertIn("2) COMO FOI PAGO", diario)


@unittest.skipIf(TestClient is None or cardapio_nuvem is None, "Dependências da nuvem ausentes")
class TesteAbasDoCardapio(BaseCaixa):
    def setUp(self):
        super().setUp()
        preparar_lojas()
        self.http = TestClient(nuvem.app)
        for chave, valor in (("api_url", "http://testserver/v1/sincronizar"), ("api_token", TOKENS["ADEGA-1"]),
                             ("chave_loja", "ADEGA-1"), ("cardapio_digital", "S")):
            self.banco.cfg_set(chave, valor)
        self.programa("willadega")

    def programa(self, edicao):
        with nuvem.SessionLocal() as db:
            db.query(nuvem.Loja).filter(nuvem.Loja.chave_loja == "ADEGA-1").update({"edicao": edicao})
            db.commit()

    def publicar(self):
        r = self.http.post("/v1/cardapio/envio", json=cardapio_envio.coletar(self.banco), headers=cabecalho())
        self.assertEqual(r.status_code, 200, r.text)
        resposta = self.http.get("/v1/cardapio", params={"loja": "ADEGA-1"})
        self.assertEqual(resposta.status_code, 200, resposta.text)
        return resposta.json()

    @staticmethod
    def produtos(cardapio):
        return {p["nome"]: p for g in cardapio["grupos"] for s in g["subgrupos"] for p in s["produtos"]}

    def test_adega_com_lanche_ganha_as_duas_abas_e_marca_o_que_e_da_cozinha(self):
        criar_cozinha(self)
        cardapio = self.publicar()
        self.assertEqual(cardapio["areas"], [{"chave": "cozinha", "nome": "Lanches e porções"},
                                             {"chave": "principal", "nome": "Adega"}])
        produtos = self.produtos(cardapio)
        self.assertIs(produtos["X-BURGER"]["cozinha"], True)
        self.assertNotIn("cozinha", produtos["SKOL"])

    def test_com_as_duas_areas_a_comida_vem_antes_da_bebida(self):
        criar_cozinha(self)
        cardapio = self.publicar()
        ordem = [any(p.get("cozinha") for s in g["subgrupos"] for p in s["produtos"]) for g in cardapio["grupos"]]
        self.assertTrue(ordem[0])                                           # o primeiro grupo é da cozinha
        self.assertEqual(ordem, sorted(ordem, reverse=True))                # e nenhuma bebida fica no meio da comida
        from backend import cardapio as modulo
        grupos = [{"nome": "A", "subgrupos": [{"nome": "Cerveja", "produtos": [{"nome": "Skol"}]}]},
                  {"nome": "B", "subgrupos": [{"nome": "Suco", "produtos": [{"nome": "Laranja"}]},
                                              {"nome": "Lanche", "produtos": [{"nome": "X", "cozinha": True}]}]},
                  {"nome": "C", "subgrupos": [{"nome": "Vinho", "produtos": [{"nome": "Tinto"}]}]}]
        novo = modulo.cozinha_primeiro(grupos)
        self.assertEqual([g["nome"] for g in novo], ["B", "A", "C"])        # quem não é da cozinha mantém a ordem
        self.assertEqual([s["nome"] for s in novo[0]["subgrupos"]], ["Lanche", "Suco"])

    def test_lanche_vem_antes_de_combo_batata_e_sobremesa_e_a_descricao_sai_por_extenso(self):
        from backend import cardapio as modulo

        def grupo(nome, cozinha=True):
            return {"nome": nome, "subgrupos": [{"nome": nome, "produtos": [{"nome": "x", "cozinha": cozinha}]}]}
        grupos = [grupo("BATATAS"), grupo("BEBIDAS", False), grupo("COMBOS"), grupo("LANCHES"), grupo("PORÇÕES"),
                  grupo("SOBREMESAS"), grupo("HAMBÚRGUERES")]
        self.assertEqual([g["nome"] for g in modulo.cozinha_primeiro(grupos)],
                         ["LANCHES", "HAMBÚRGUERES", "COMBOS", "BATATAS", "PORÇÕES", "SOBREMESAS", "BEBIDAS"])
        self.assertEqual(modulo.por_extenso("Pão de sal, maionese, 2 carnes, bacon nas duas carnes"),
                         "Pão de sal, maionese, duas carnes, bacon nas duas carnes")
        self.assertEqual(modulo.por_extenso("2 hambúrgueres de 150g, 3 carnes e 1 ovo"),
                         "Dois hambúrgueres de 150g, três carnes e um ovo")
        for igual in ("Coca 2 litros", "Lata 350 ml", "7 Up", "2 em 1", "1/2 porção", "12 unidades", "2,5 kg",
                      "Combo nº 2 da casa", "2x mais queijo", ""):
            self.assertEqual(modulo.por_extenso(igual), igual)
        criar_cozinha(self)
        self.banco.executar("UPDATE produtos SET texto_sugestao = 'Pão, 2 carnes e cheddar' WHERE nome = 'X-BURGER'")
        self.assertEqual(self.produtos(self.publicar())["X-BURGER"]["descricao"], "Pão, duas carnes e cheddar")

    def test_sem_lanche_so_com_lanche_ou_em_outro_programa_o_cardapio_nao_tem_abas(self):
        self.assertEqual(self.publicar()["areas"], [])                       # adega sem cozinha
        criar_cozinha(self)
        self.programa("willrestaurante")
        self.assertEqual(self.publicar()["areas"], [])                       # restaurante: as categorias já bastam
        self.programa("willadega")
        self.banco.executar("UPDATE produtos SET mostrar_no_cardapio = 0 WHERE nome <> 'X-BURGER'")
        cardapio = self.publicar()
        self.assertEqual(list(self.produtos(cardapio)), ["X-BURGER"])
        self.assertEqual(cardapio["areas"], [])                              # só lanche: não há o que separar

    def test_a_pagina_traz_as_abas_e_filtra_os_produtos_pela_aba(self):
        self.assertIn('id="areas"', self.http.get("/cardapio/").text)
        programa = self.http.get("/cardapio/app.js").text
        for trecho in ("dados.areas", "daArea(p)", "aria-pressed"):
            self.assertIn(trecho, programa)
        self.assertIn('.areas button[aria-pressed="true"]', self.http.get("/cardapio/estilo.css").text)

    def test_a_nuvem_so_aceita_a_marca_da_cozinha_como_sim_de_verdade(self):
        base = {"nome": "X-TUDO", "preco_cent": 3000, "grupo": "LANCHES"}
        self.assertIs(cardapio_nuvem.produto_limpo({**base, "cozinha": True})["cozinha"], True)
        for valor in ("sim", 1, "true", None, False):
            self.assertNotIn("cozinha", cardapio_nuvem.produto_limpo({**base, "cozinha": valor}))
