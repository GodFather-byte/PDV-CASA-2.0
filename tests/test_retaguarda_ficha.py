"""Composição e escolhas pela retaguarda na nuvem: o caixa sobe o que cada produto leva, o dono monta pelo celular
(composição, pergunta com baixa de estoque, dose, cópia) e o caixa aplica na rodada seguinte."""
from pathlib import Path
from uuid import uuid4

from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.controllers.produto_controller import ProdutoController
from src.sync import retaguarda
from tests.test_notas_dono import _Ponte
from tests.test_painel_dono import BaseNuvem, nuvem

try:
    from backend import retaguarda as nuvem_retaguarda
except (ImportError, RuntimeError):
    nuvem_retaguarda = None

RAIZ = Path(__file__).resolve().parents[1]
BASE = "/v1/painel/retaguarda"


class TesteFichaPelaNuvem(BaseNuvem):
    def setUp(self):
        super().setUp()
        with nuvem.SessionLocal() as db:
            db.query(nuvem_retaguarda.RetaguardaEspelho).delete()
            db.query(nuvem_retaguarda.RetaguardaComando).delete()
            db.commit()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.dono = self.entrar()
        self.ponte = _Ponte(self.http)
        self.produtos, self.opcoes = ProdutoController(self.banco), OpcoesProdutoController(self.banco)
        self.garrafa = self.novo_produto("BLACK LABEL 1L", 18000, estoque=True, qt=10)
        self.rb = self.novo_produto("RED BULL", 1200, estoque=True, qt=5)
        self.dose = self.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        self.avulsa = self.novo_produto("DOSE AVULSA", 2000)
        self.pergunta = [{"id": str(uuid4()), "nome": "Energético", "minimo": 1, "maximo": 1, "opcoes": [
            {"id": str(uuid4()), "nome": "Red Bull", "preco_cent": 0, "produto_id": self.rb, "quantidade": 1},
            {"id": str(uuid4()), "nome": "Sem energético", "preco_cent": 0}]}]
        self.opcoes.salvar(self.avulsa, self.pergunta)                 # só escolhas, sem composição
        self.rodada(forcar=True)

    def rodada(self, forcar=False):
        return retaguarda.sincronizar(self.banco, self.ponte, forcar=forcar)

    def pedir(self, tipo, dados):
        return self.http.post(BASE + "/comandos", json={"tipo": tipo, "dados": dados, "resumo": "teste"}, headers=self.dono)

    def test_lista_junta_a_composicao_e_as_escolhas_de_cada_produto(self):
        r = self.http.get(BASE + "/fichas", headers=self.dono)
        self.assertEqual(r.status_code, 200, r.text)
        corpo = r.json()
        self.assertTrue(corpo["sincronizado"])
        por_nome = {l["nome"]: l for l in corpo["linhas"]}
        self.assertEqual(sorted(por_nome), ["DOSE AVULSA", "DOSE BLACK LABEL 1L"])
        dose, avulsa = por_nome["DOSE BLACK LABEL 1L"], por_nome["DOSE AVULSA"]
        self.assertEqual([(i["produto_id"], i["quantidade"]) for i in dose["itens"]], [(self.garrafa, 0.05)])
        self.assertEqual((dose["grupos"], dose["preco_cent"], dose["fardo"]), ([], 3500, False))
        self.assertEqual((avulsa["id"], avulsa["itens"], avulsa["preco_cent"]), (self.avulsa, [], 2000))
        self.assertEqual([o.get("produto_id") for o in avulsa["grupos"][0]["opcoes"]], [self.rb, None])
        self.assertEqual(self.http.get(BASE + "/fichas").status_code, 401)

    def test_caixa_antigo_que_nao_manda_as_escolhas_fica_sem_edicao(self):
        with nuvem.SessionLocal() as db:
            db.query(nuvem_retaguarda.RetaguardaEspelho).filter_by(secao="fichas").delete()
            db.commit()
        corpo = self.http.get(BASE + "/fichas", headers=self.dono).json()
        self.assertFalse(corpo["sincronizado"])
        self.assertEqual([l["nome"] for l in corpo["linhas"]], ["DOSE BLACK LABEL 1L"])      # a composição ainda aparece
        for tipo, dados in (("produto.ficha", {"produto_id": self.dose, "grupos": []}),
                            ("produto.dose", {"garrafa_id": self.garrafa, "volume_ml": 1000, "dose_ml": 50, "preco_cent": 100}),
                            ("produto.copiar_ficha", {"origem_id": self.avulsa, "destinos": [self.dose]})):
            r = self.pedir(tipo, dados)                                 # avisa na hora, em vez de recusar só na loja
            self.assertEqual(r.status_code, 409, tipo)
            self.assertIn("Atualize o programa da loja", r.json()["detail"])
        self.assertEqual(self.http.get(BASE + "/comandos", headers=self.dono).json()["comandos"], [])

    def test_nuvem_recusa_pedido_fora_do_tamanho(self):
        item = {"produto_id": self.garrafa, "quantidade": 1}
        for tipo, dados in (("produto.ficha", {"produto_id": self.dose, "itens": [item] * 41}),
                            ("produto.ficha", {"produto_id": self.dose, "grupos": self.pergunta * 13}),
                            ("produto.ficha", {"produto_id": self.dose, "itens": "tudo"}),
                            ("produto.copiar_ficha", {"origem_id": self.avulsa, "destinos": []}),
                            ("produto.copiar_ficha", {"origem_id": self.avulsa, "destinos": list(range(1, 202))})):
            self.assertEqual(self.pedir(tipo, dados).status_code, 422, (tipo, str(dados)[:60]))
        self.assertEqual(self.http.get(BASE + "/comandos", headers=self.dono).json()["comandos"], [])

    def test_dono_monta_pelo_celular_e_o_caixa_aplica(self):
        r = self.pedir("produto.ficha", {"produto_id": self.dose, "grupos": self.pergunta,
                                         "itens": [{"produto_id": self.garrafa, "quantidade": 0.06}]})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(self.produtos.composicao(self.dose)[0]["quantidade"], 0.05)       # nada muda até o caixa buscar
        self.assertEqual(self.rodada(forcar=True)["aplicados"], 1)
        self.assertEqual(self.produtos.composicao(self.dose)[0]["quantidade"], 0.06)
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(self.dose)], ["Energético"])
        self.rodada(forcar=True)                                        # o espelho sobe de novo com a mudança
        dose = next(l for l in self.http.get(BASE + "/fichas", headers=self.dono).json()["linhas"] if l["id"] == self.dose)
        self.assertEqual((dose["itens"][0]["quantidade"], [g["nome"] for g in dose["grupos"]]), (0.06, ["Energético"]))

    def test_dose_e_copia_pelo_celular(self):
        red = self.novo_produto("RED LABEL 750ML", 9000, estoque=True, qt=4)
        self.assertEqual(self.pedir("produto.dose", {"garrafa_id": red, "volume_ml": 750, "dose_ml": 50, "preco_cent": 2000,
                                                     "nome": "DOSE RED", "copiar_escolhas_de": self.avulsa}).status_code, 200)
        self.assertEqual(self.pedir("produto.copiar_ficha", {"origem_id": self.avulsa, "destinos": [self.dose]}).status_code, 200)
        self.assertEqual(self.rodada(forcar=True)["aplicados"], 2)
        nova = self.banco.valor("SELECT id FROM produtos WHERE nome = 'DOSE RED'")
        self.assertEqual(self.produtos.composicao(nova)[0]["quantidade"], 0.0667)
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(nova)], ["Energético"])
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(self.dose)], ["Energético"])

    def test_pedido_invalido_volta_recusado_com_o_motivo(self):
        ruim = [dict(self.pergunta[0], opcoes=[dict(self.pergunta[0]["opcoes"][0], produto_id=self.dose)])]
        self.assertEqual(self.pedir("produto.ficha", {"produto_id": self.dose, "grupos": ruim}).status_code, 200)
        self.assertEqual(self.rodada(forcar=True)["aplicados"], 1)
        fila = self.http.get(BASE + "/comandos", headers=self.dono).json()["comandos"]
        self.assertEqual(fila[0]["situacao"], "recusado")
        self.assertIn("próprio produto", fila[0]["detalhe"])
        self.assertEqual(self.opcoes.grupos(self.dose), [])

    def test_pagina_tem_a_tela_e_manda_os_tres_pedidos(self):
        tela = (RAIZ / "backend" / "retaguarda_web" / "app.js").read_text(encoding="utf-8")
        for trecho in ('botao("fichas", "Composição e escolhas")', 'api("/fichas")', 'pedir("produto.ficha"',
                       'pedir("produto.dose"', 'pedir("produto.copiar_ficha"', "O caixa pergunta na venda",
                       "Sai do estoque em toda venda", "dados.sincronizado"):
            self.assertIn(trecho, tela, trecho)
        # O produto que já estava ligado numa opção não é desligado só porque saiu da lista de ativos.
        self.assertIn("o._original && o._original.nome === ligado", tela)
