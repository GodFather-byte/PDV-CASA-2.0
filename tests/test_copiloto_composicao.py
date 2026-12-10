"""Copiloto montando composição, pergunta do caixa, dose, combo e cópia por conversa: a IA só propõe, o dono confirma
no cartão e o caixa aplica na rodada seguinte."""
import json
import unittest

from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.controllers.produto_controller import ProdutoController
from src.sync import retaguarda
from tests.test_copiloto import BaseCopiloto, TestClient, copiloto, falar, nuvem, nuvem_retaguarda, usar


@unittest.skipIf(TestClient is None or copiloto is None, "Dependências da nuvem ausentes")
class TesteCopilotoComposicao(BaseCopiloto):
    def setUp(self):
        super().setUp()
        self.ligar_ia()
        self.produtos, self.opcoes = ProdutoController(self.banco), OpcoesProdutoController(self.banco)
        self.garrafa = self.novo_produto("BLACK LABEL 1L", 18000, estoque=True, qt=10)
        self.rb = self.novo_produto("RED BULL", 1200, estoque=True, qt=5)
        self.tropical = self.novo_produto("RED BULL TROPICAL", 1200, estoque=True, qt=5)
        self.rodada()

    def rodada(self):
        return retaguarda.sincronizar(self.banco, self.ponte, forcar=True)

    def confirmar(self, proposta):
        r = self.http.post("/v1/painel/copiloto/confirmar", json={"proposta": proposta}, headers=self.dono)
        self.assertEqual(r.status_code, 200, r.text)
        return self.rodada()

    def pergunta(self):
        return [{"nome": "Energético", "minimo": 1, "maximo": 1, "opcoes": [
            {"nome": "Red Bull", "produto_id": self.rb}, {"nome": "Red Bull Tropical", "produto_id": self.tropical,
                                                           "preco_cent": 200, "quantidade": 1},
            {"nome": "Sem energético"}]}]

    def test_conversa_cria_a_dose_e_depois_a_pergunta_com_baixa(self):
        r, _ = self.conversar([
            usar("buscar_produtos", {"termo": "black label"}),
            usar("propor_criar_doses", {"doses": [{"garrafa_id": self.garrafa, "volume_ml": 1000, "dose_ml": 50,
                                                   "preco_cent": 3500}]}, "t2"),
            falar("Preparei a dose. Toque em Confirmar."),
        ], "cria a dose de black label a 35")
        proposta = r.json()["propostas"][0]
        self.assertEqual(proposta["titulo"], "Criar DOSE BLACK LABEL 1L")
        self.assertIn("20 doses por garrafa", proposta["linhas"][0])
        self.assertIsNone(self.banco.um("SELECT 1 FROM produtos WHERE nome = 'DOSE BLACK LABEL 1L'"))   # só ao confirmar
        self.assertEqual(self.confirmar(proposta)["aplicados"], 1)
        dose = self.banco.valor("SELECT id FROM produtos WHERE nome = 'DOSE BLACK LABEL 1L'")
        self.assertEqual(self.produtos.composicao(dose)[0]["quantidade"], 0.05)
        self.rodada()                                                  # o espelho sobe com a dose nova
        r, chamar = self.conversar([
            usar("ver_composicao", {"produto_id": dose}),
            usar("propor_composicao", {"produto_id": dose, "perguntas": self.pergunta()}, "t2"),
            falar("Preparei a pergunta do energético. Toque em Confirmar."),
        ], "na dose pergunta qual red bull vai e da baixa")
        visto = json.loads(chamar.call_args_list[1].args[0]["messages"][2]["content"][0]["content"])
        self.assertEqual(visto["sai_do_estoque_em_toda_venda"][0]["produto_id"], self.garrafa)
        proposta = r.json()["propostas"][0]
        self.assertIn("Red Bull [baixa 1 x RED BULL]", proposta["linhas"][0])
        self.assertIn("Red Bull Tropical (+R$ 2,00)", proposta["linhas"][0])
        self.assertEqual(self.confirmar(proposta)["aplicados"], 1)
        grupo = self.opcoes.grupos(dose)[0]
        self.assertEqual([(o["nome"], o.get("produto_id"), o["preco_cent"]) for o in grupo["opcoes"]],
                         [("Red Bull", self.rb, 0), ("Red Bull Tropical", self.tropical, 200), ("Sem energético", None, 0)])
        self.assertEqual(self.produtos.composicao(dose)[0]["quantidade"], 0.05)      # os itens fixos não mudaram
        # Mexer de novo na mesma pergunta guarda o identificador de cada opção que continua.
        self.rodada()
        antes = {o["nome"]: o["id"] for o in grupo["opcoes"]}
        nova = self.pergunta()
        nova[0]["opcoes"].pop(1)
        nova[0]["opcoes"].append({"nome": "Monster"})
        r = self.propostas().composicao(dose, perguntas=nova)
        opcoes = self.propostas_de(r)[0]["dados"]["grupos"][0]["opcoes"]
        self.assertEqual([o["id"] for o in opcoes[:2]], [antes["Red Bull"], antes["Sem energético"]])
        self.assertNotIn(opcoes[2]["id"], antes.values())

    def propostas_de(self, resposta):
        self.assertNotIn("erro", resposta, resposta)
        return self._grupo.itens[-1]["comandos"]

    def propostas(self):
        """As propostas direto das ferramentas, sem passar pelo modelo."""
        db = nuvem.SessionLocal()
        self.addCleanup(db.close)
        self._grupo = copiloto.Propostas(copiloto.Loja(db, "ADEGA-1", "Adega"))
        return self._grupo

    def test_combo_copia_e_descricao_chegam_ao_caixa(self):
        grupo = self.propostas()
        r = grupo.criar_combo("balde 6 red bull", 6000, [{"produto_id": self.rb, "quantidade": 6}])
        self.assertIn("separado sairia R$ 72,00", r["resumo"][0])
        self.assertEqual(self.confirmar(grupo.itens[-1])["aplicados"], 1)
        combo = self.banco.valor("SELECT id FROM produtos WHERE nome = 'BALDE 6 RED BULL'")
        self.assertEqual([(c["insumo_id"], c["quantidade"]) for c in self.produtos.composicao(combo)], [(self.rb, 6)])
        a = self.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        b = self.novo_produto("DOSE AVULSA", 2000)
        self.rodada()
        grupo = self.propostas()
        grupo.composicao(a, perguntas=self.pergunta())
        self.confirmar(grupo.itens[-1])
        self.rodada()
        grupo = self.propostas()
        r = grupo.copiar_composicao(a, [b, b])
        self.assertIn("para 1 produto(s)", r["resumo"][0])
        grupo.alterar_produtos([{"produto_id": a, "texto_sugestao": "Acompanha   gelo e copo"}])
        for proposta in grupo.itens:
            self.confirmar(proposta)
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(b)], ["Energético"])
        self.assertEqual(self.banco.valor("SELECT texto_sugestao FROM produtos WHERE id = ?", (a,)), "Acompanha gelo e copo")

    def test_pedido_errado_volta_com_o_motivo_e_nao_vira_proposta(self):
        dose = self.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        self.rodada()
        grupo = self.propostas()
        ruins = [
            grupo.composicao(999999, itens=[]), grupo.composicao(dose),
            grupo.composicao(dose, itens=[{"produto_id": dose, "quantidade": 1}]),
            grupo.composicao(dose, itens=[{"produto_id": self.rb, "quantidade": 0}]),
            grupo.composicao(dose, itens=[{"produto_id": self.rb, "quantidade": 1}] * 2),
            grupo.composicao(dose, perguntas=[{"nome": "", "opcoes": [{"nome": "x"}]}]),
            grupo.composicao(dose, perguntas=[{"nome": "E", "opcoes": []}]),
            grupo.composicao(dose, perguntas=[{"nome": "E", "minimo": 2, "maximo": 1, "opcoes": [{"nome": "x"}]}]),
            grupo.composicao(dose, perguntas=[{"nome": "E", "opcoes": [{"nome": "x", "produto_id": dose}]}]),
            grupo.composicao(dose, perguntas=[{"nome": "E", "opcoes": [{"nome": "x", "produto_id": 999999}]}]),
            grupo.composicao(dose, perguntas=[{"nome": "E", "opcoes": [{"nome": "x"}, {"nome": "X"}]}]),
            grupo.composicao(dose, perguntas="tudo"),
            grupo.criar_doses([]), grupo.criar_doses([{"garrafa_id": 999999}]),
            grupo.criar_doses([{"garrafa_id": self.garrafa, "volume_ml": 1000, "dose_ml": 600, "preco_cent": 100}]),
            grupo.criar_doses([{"garrafa_id": self.garrafa, "volume_ml": 1000, "dose_ml": 50, "preco_cent": 3500}]),
            grupo.criar_doses([{"garrafa_id": self.garrafa, "volume_ml": 1000, "dose_ml": 50, "preco_cent": 3500,
                                "nome": "Dose nova", "copiar_perguntas_de": self.rb}]),
            grupo.criar_combo("", 100, [{"produto_id": self.rb, "quantidade": 1}]),
            grupo.criar_combo("RED BULL", 100, [{"produto_id": self.rb, "quantidade": 1}]),
            grupo.criar_combo("COMBO", 0, [{"produto_id": self.rb, "quantidade": 1}]),
            grupo.criar_combo("COMBO", 100, []),
            grupo.copiar_composicao(dose, []), grupo.copiar_composicao(dose, [dose]),
            grupo.copiar_composicao(self.rb, [dose]), grupo.copiar_composicao(dose, [self.rb], False, False),
        ]
        for i, r in enumerate(ruins):
            self.assertIn("erro", r, i)
        self.assertEqual(grupo.itens, [])

    def test_loja_com_caixa_antigo_recebe_o_aviso_em_vez_da_proposta(self):
        with nuvem.SessionLocal() as db:
            db.query(nuvem_retaguarda.RetaguardaEspelho).filter_by(secao="fichas").delete()
            db.commit()
        grupo = self.propostas()
        for r in (grupo.composicao(self.garrafa, itens=[]), grupo.copiar_composicao(self.garrafa, [self.rb]),
                  grupo.criar_doses([{"garrafa_id": self.garrafa, "volume_ml": 1000, "dose_ml": 50, "preco_cent": 100}])):
            self.assertIn("atualizar o programa da loja", r["erro"])
        self.assertIn("aviso", copiloto.ver_composicao(grupo.loja))
        self.assertNotIn("erro", grupo.criar_combo("COMBO VELHO", 500, [{"produto_id": self.rb, "quantidade": 2}]))

    def test_lista_geral_e_instrucoes_falam_de_composicao(self):
        self.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        self.rodada()
        geral = copiloto.ver_composicao(self.propostas().loja)
        self.assertEqual([p["nome"] for p in geral["produtos"]], ["DOSE BLACK LABEL 1L"])
        nomes = {f["name"] for f in copiloto._ferramentas(False)}
        self.assertTrue({"ver_composicao", "propor_composicao", "propor_criar_doses", "propor_criar_combo",
                         "propor_copiar_composicao"} <= nomes)
        sistema = copiloto._sistema("Adega", False, "dono")
        for trecho in ("propor_criar_doses", "propor_copiar_composicao", "não vende", "texto_sugestao"):
            self.assertIn(trecho, sistema)
