"""Ficha do produto: composição fixa, escolha que dá baixa no estoque (a dose pergunta qual energético vai),
dose criada a partir da garrafa, cópia para outros produtos e os comandos da retaguarda."""
import json
from uuid import uuid4

from src.controllers.cadastro_controller import CadastroController
from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.controllers.retaguarda_controller import RetaguardaController
from src.core import opcoes_produto
from src.core.erros import ErroEstoqueInsuficiente, ErroNegocio
from tests.test_caixa import BaseCaixa


class BaseFicha(BaseCaixa):
    def setUp(self):
        super().setUp()
        self.opcoes = OpcoesProdutoController(self.banco)
        self.produtos = self.caixa.produtos
        self.garrafa = self.novo_produto("BLACK LABEL 1L", 18000, estoque=True, qt=10)
        self.rb = self.novo_produto("RED BULL TRADICIONAL", 1200, estoque=True, qt=5)
        self.tropical = self.novo_produto("RED BULL TROPICAL", 1200)             # ainda não controla estoque
        self.banco.executar("UPDATE produtos SET ult_preco_cent = 10000 WHERE id = ?", (self.garrafa,))
        self.banco.executar("UPDATE produtos SET ult_preco_cent = 600 WHERE id IN (?, ?)", (self.rb, self.tropical))
        self.dose = self.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        self.o_rb, self.o_tropical, self.o_sem = (str(uuid4()) for _ in range(3))
        self.grupos = [{"id": str(uuid4()), "nome": "Energético", "minimo": 1, "maximo": 1, "opcoes": [
            {"id": self.o_rb, "nome": "Red Bull", "preco_cent": 0, "produto_id": self.rb, "quantidade": 1},
            {"id": self.o_tropical, "nome": "Red Bull Tropical", "preco_cent": 0, "produto_id": self.tropical},
            {"id": self.o_sem, "nome": "Sem energético", "preco_cent": 0}]}]
        self.opcoes.salvar(self.dose, self.grupos)

    def qt(self, pid):
        return self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (pid,))

    def vender_dose(self, opcao, quantidade=1, fechar=True):
        vid = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(vid, self.dose, quantidade, opcoes_ids=[opcao])
        if fechar:
            self.pagar(vid, "Dinheiro", self.caixa.recalcular(vid)["total"])
            self.caixa.fechar(vid)
        return vid


class TesteEscolhaComBaixa(BaseFicha):
    def test_dose_baixa_a_fracao_da_garrafa_e_o_energetico_escolhido(self):
        self.vender_dose(self.o_rb, 2)
        self.assertEqual((self.qt(self.garrafa), self.qt(self.rb), self.qt(self.tropical)), (9.9, 3, 0))

    def test_opcao_sem_vinculo_so_baixa_a_garrafa(self):
        self.vender_dose(self.o_sem)
        self.assertEqual((self.qt(self.garrafa), self.qt(self.rb)), (9.95, 5))

    def test_retrato_do_item_guarda_o_vinculo_e_vale_mesmo_se_o_cadastro_mudar(self):
        vid = self.vender_dose(self.o_rb, fechar=False)
        retrato = json.loads(self.banco.valor("SELECT opcoes_json FROM itens_venda WHERE venda_id = ?", (vid,)))
        self.assertEqual((retrato[0]["produto_id"], retrato[0]["quantidade"]), (self.rb, 1))
        self.opcoes.salvar(self.dose, [])                           # o dono tirou as escolhas com a venda aberta
        self.pagar(vid, "Dinheiro", 3500)
        self.caixa.fechar(vid)
        self.assertEqual(self.qt(self.rb), 4)

    def test_cancelar_a_venda_fechada_devolve_a_garrafa_e_o_energetico(self):
        vid = self.vender_dose(self.o_rb)
        self.caixa.cancelar_venda(vid, "teste")
        self.assertEqual((self.qt(self.garrafa), self.qt(self.rb)), (10, 5))

    def test_devolucao_do_item_devolve_a_escolha(self):
        vid = self.vender_dose(self.o_rb, 2)
        item = self.caixa.itens(vid)[0]["id"]
        self.caixa.devolver(vid, [{"item_id": item, "quantidade": 1, "retorna_estoque": True}], "cliente desistiu",
                            self.adm, "dinheiro_gaveta", str(uuid4()))
        self.assertEqual((self.qt(self.garrafa), self.qt(self.rb)), (9.95, 4))

    def test_custo_da_venda_soma_a_garrafa_e_a_escolha(self):
        vid = self.vender_dose(self.o_rb, 2)
        custo = self.banco.valor(
            "SELECT c.custo_cent FROM itens_venda_custos c JOIN itens_venda i ON i.id = c.item_id WHERE i.venda_id = ?", (vid,))
        self.assertEqual(custo, 2 * (500 + 600))                    # 50 ml de R$ 100,00 o litro + a lata de R$ 6,00

    def test_loja_que_nao_vende_sem_estoque_recusa_a_escolha_zerada(self):
        self.banco.cfg_set("permitir_venda_sem_estoque", "N")
        vid = self.vender_dose(self.o_tropical, fechar=False)
        self.pagar(vid, "Dinheiro", 3500)
        with self.assertRaises(ErroEstoqueInsuficiente) as erro:
            self.caixa.fechar(vid)
        self.assertEqual([f["nome"] for f in erro.exception.faltas], ["RED BULL TROPICAL"])
        self.assertEqual(self.qt(self.garrafa), 10)

    def test_opcao_com_baixa_liga_o_controle_de_estoque_do_produto(self):
        self.assertEqual(self.banco.valor("SELECT controla_estoque FROM produtos WHERE id = ?", (self.tropical,)), 1)
        saldos = {o["nome"]: o.get("estoque", "-") for o in self.opcoes.grupos_venda(self.dose)[0]["opcoes"]}
        self.assertEqual(saldos, {"Red Bull": 5, "Red Bull Tropical": 0, "Sem energético": "-"})

    def test_vinculo_invalido_e_recusado_sem_gravar(self):
        inativo = self.novo_produto("MONSTER", 1000, estoque=True)
        self.banco.executar("UPDATE produtos SET ativo = 0 WHERE id = ?", (inativo,))
        for alvo, quantidade in ((self.dose, 1), (999999, 1), (inativo, 1), (self.rb, 0), (self.rb, "2"), (self.rb, True),
                                 ("7", 1), (-1, 1)):
            grupos = [{"id": str(uuid4()), "nome": "Energético", "minimo": 0, "maximo": 1, "opcoes": [
                {"id": str(uuid4()), "nome": "X", "preco_cent": 0, "produto_id": alvo, "quantidade": quantidade}]}]
            with self.assertRaises(ErroNegocio, msg=(alvo, quantidade)):
                self.opcoes.salvar(self.dose, grupos)
        self.assertEqual(len(self.opcoes.grupos(self.dose)[0]["opcoes"]), 3)
        # A garrafa não pode ser opção de si mesma por dentro: a dose é feita dela.
        with self.assertRaises(ErroNegocio):
            self.opcoes.salvar(self.garrafa, [{"id": str(uuid4()), "nome": "G", "minimo": 0, "maximo": 1, "opcoes": [
                {"id": str(uuid4()), "nome": "Dose", "preco_cent": 0, "produto_id": self.dose}]}])

    def test_produto_que_e_opcao_nao_sai_do_cadastro(self):
        with self.assertRaises(ErroNegocio) as erro:
            CadastroController(self.banco).excluir("produtos", self.rb)
        self.assertIn("opção de escolha", str(erro.exception))
        self.opcoes.salvar(self.dose, [])
        CadastroController(self.banco).excluir("produtos", self.rb)

    def test_cardapio_digital_nao_recebe_o_vinculo_com_o_estoque(self):
        publicos = opcoes_produto.publico(self.opcoes.grupos(self.dose))
        self.assertEqual([sorted(o) for o in publicos[0]["opcoes"]], [["id", "nome", "preco_cent"]] * 3)
        self.assertEqual(opcoes_produto.catalogo(publicos), publicos)          # a nuvem aceita o que o caixa manda

    def test_resumo_do_que_o_caixa_pergunta(self):
        self.assertEqual(self.opcoes.texto_escolhas(self.opcoes.grupos(self.dose)), "Energético à escolha")
        self.assertEqual(self.opcoes.texto_escolhas([{"nome": "Gelo", "minimo": 0}]), "Gelo (opcional)")

    def test_via_de_preparo_traz_a_escolha_sem_preco_quando_e_gratis(self):
        from src.controllers.impressao_controller import ImpressaoController
        self.banco.executar("UPDATE subgrupos SET impressora_remota = 1")
        vid = self.vender_dose(self.o_rb, fechar=False)
        via = "\n".join(ImpressaoController(self.banco).pedido_remoto(vid).values())
        self.assertIn(" + Red Bull\n", via + "\n")
        self.assertNotIn("0,00", via)
        self.assertIn("(Red Bull)", self.caixa.itens(vid)[0]["nome"])            # e na tela da venda, junto do nome

    def test_retrato_estragado_no_item_nao_trava_a_venda(self):
        self.assertEqual(opcoes_produto.consumos("{não é json", 1), [])
        self.assertEqual(opcoes_produto.consumos([{"produto_id": "x"}, "y", {"produto_id": 3, "quantidade": 2}], 2), [(3, 4)])


class TesteComposicaoDoseECopia(BaseFicha):
    def test_criar_dose_calcula_a_fracao_e_confere_os_numeros(self):
        ficha = self.produtos.ficha(self.dose)
        self.assertEqual([(i["insumo_id"], i["quantidade"], i["custo_cent"]) for i in ficha["itens"]],
                         [(self.garrafa, 0.05, 500)])
        linha = self.banco.um("SELECT nome, preco_cent, controla_estoque FROM produtos WHERE id = ?", (self.dose,))
        self.assertEqual(tuple(linha), ("DOSE BLACK LABEL 1L", 3500, 0))
        for volume, dose, preco in ((1000, 600, 3500), (40, 20, 3500), (1000, 4, 3500), (1000, 50, 0), (1000.0, 50, 3500)):
            with self.assertRaises(ErroNegocio, msg=(volume, dose, preco)):
                self.produtos.criar_dose(self.garrafa, volume, dose, preco, nome="DOSE X")
        self.assertIsNone(self.banco.um("SELECT 1 FROM produtos WHERE nome = 'DOSE X'"))

    def test_dose_nova_pode_nascer_com_as_escolhas_de_outra(self):
        red = self.novo_produto("RED LABEL 1L", 9000, estoque=True, qt=4)
        nova = self.produtos.criar_dose(red, 1000, 50, 2000, copiar_escolhas_de=self.dose)
        copia = self.opcoes.grupos(nova)[0]
        original = self.opcoes.grupos(self.dose)[0]
        self.assertEqual([(o["nome"], o.get("produto_id")) for o in copia["opcoes"]],
                         [(o["nome"], o.get("produto_id")) for o in original["opcoes"]])
        self.assertFalse({o["id"] for o in copia["opcoes"]} & {o["id"] for o in original["opcoes"]})

    def test_definir_composicao_troca_a_lista_inteira_ou_nada(self):
        gelo = self.novo_produto("GELO SACO", 800)
        self.produtos.definir_composicao(self.dose, [(self.garrafa, 0.05), (gelo, 0.1)])
        self.assertEqual(self.banco.valor("SELECT controla_estoque FROM produtos WHERE id = ?", (gelo,)), 1)
        self.produtos.definir_composicao(self.dose, [(self.garrafa, 0.1)])
        self.assertEqual([(c["insumo_id"], c["quantidade"]) for c in self.produtos.composicao(self.dose)],
                         [(self.garrafa, 0.1)])
        for itens in ([(self.garrafa, 0.1), (self.garrafa, 0.2)], [(gelo, 1), (self.dose, 1)], [(gelo, 0)], [(999999, 1)],
                      [(gelo, "x")]):
            with self.assertRaises(ErroNegocio, msg=itens):
                self.produtos.definir_composicao(self.dose, itens)
        self.assertEqual([(c["insumo_id"], c["quantidade"]) for c in self.produtos.composicao(self.dose)],
                         [(self.garrafa, 0.1)])
        with self.assertRaises(ErroNegocio):                        # a garrafa não pode ser feita da própria dose
            self.produtos.definir_composicao(self.garrafa, [(self.dose, 1)])
        self.produtos.definir_composicao(self.dose, [])
        self.assertEqual(self.produtos.composicao(self.dose), [])

    def test_copiar_leva_as_escolhas_e_a_composicao_para_varios_produtos(self):
        a, b = self.novo_produto("DOSE A", 2000), self.novo_produto("DOSE B", 2000)
        self.assertEqual(self.produtos.copiar_ficha(self.dose, [a, b, a, self.dose], composicao=True), 2)
        for destino in (a, b):
            self.assertEqual([g["nome"] for g in self.opcoes.grupos(destino)], ["Energético"])
            self.assertEqual([(c["insumo_id"], c["quantidade"]) for c in self.produtos.composicao(destino)],
                             [(self.garrafa, 0.05)])
        vid = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(vid, a, 1, opcoes_ids=[self.opcoes.grupos(a)[0]["opcoes"][0]["id"]])
        for destinos, kw in (([], {}), ([999999], {}), ([a], {"escolhas": False})):
            with self.assertRaises(ErroNegocio):
                self.produtos.copiar_ficha(self.dose, destinos, **kw)


class TesteFichaPelaRetaguarda(BaseFicha):
    def setUp(self):
        super().setUp()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.ret = RetaguardaController(self.banco)
        self.numero = 7000

    def aplicar(self, tipo, dados):
        self.numero += 1
        return self.ret.aplicar({"id": self.numero, "tipo": tipo, "dados": dados, "resumo": "teste", "autor": "dono"})

    def test_espelho_sobe_as_escolhas_para_a_retaguarda(self):
        fichas = self.ret.espelho()["fichas"]["linhas"]
        self.assertEqual([(f["id"], [g["nome"] for g in f["grupos"]]) for f in fichas], [(self.dose, ["Energético"])])
        self.assertEqual(fichas[0]["grupos"][0]["opcoes"][0]["produto_id"], self.rb)

    def test_comando_troca_composicao_e_escolhas_juntas_ou_nenhuma(self):
        gelo = self.novo_produto("GELO SACO", 800, estoque=True, qt=3)
        novo = [{"id": str(uuid4()), "nome": "Gelo", "minimo": 0, "maximo": 1, "opcoes": [
            {"id": str(uuid4()), "nome": "Com gelo", "preco_cent": 0, "produto_id": gelo, "quantidade": 0.1}]}]
        r = self.aplicar("produto.ficha", {"produto_id": self.dose, "grupos": novo,
                                           "itens": [{"produto_id": self.garrafa, "quantidade": 0.06}]})
        self.assertEqual(r["situacao"], "aplicado", r)
        self.assertEqual(self.produtos.composicao(self.dose)[0]["quantidade"], 0.06)
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(self.dose)], ["Gelo"])
        ruim = [dict(novo[0], opcoes=[dict(novo[0]["opcoes"][0], produto_id=self.dose)])]
        for dados in ({"produto_id": self.dose, "itens": [{"produto_id": self.garrafa, "quantidade": 0.07}], "grupos": ruim},
                      {"produto_id": self.dose}, {"produto_id": self.dose, "itens": [{"produto_id": gelo, "quantidade": "1"}]},
                      {"produto_id": "x", "grupos": []}):
            self.assertEqual(self.aplicar("produto.ficha", dados)["situacao"], "recusado", dados)
        self.assertEqual(self.produtos.composicao(self.dose)[0]["quantidade"], 0.06)
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(self.dose)], ["Gelo"])

    def test_comando_cria_dose_e_copia_para_outros(self):
        red = self.novo_produto("RED LABEL 1L", 9000, estoque=True, qt=4)
        r = self.aplicar("produto.dose", {"garrafa_id": red, "volume_ml": 1000, "dose_ml": 50, "preco_cent": 2000,
                                          "nome": "DOSE RED", "copiar_escolhas_de": self.dose})
        self.assertEqual(r["situacao"], "aplicado", r)
        nova = r["novo_id"]
        self.assertEqual(self.banco.valor("SELECT nome FROM produtos WHERE id = ?", (nova,)), "DOSE RED")
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(nova)], ["Energético"])
        outra = self.novo_produto("DOSE AVULSA", 1500)
        r = self.aplicar("produto.copiar_ficha", {"origem_id": self.dose, "destinos": [outra]})
        self.assertEqual((r["situacao"], r["detalhe"]), ("aplicado", "Copiado para 1 produto(s)."))
        self.assertEqual(self.produtos.composicao(outra), [])                   # só as escolhas, a menos que peça
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(outra)], ["Energético"])
        for tipo, dados in (("produto.dose", {"garrafa_id": red, "volume_ml": "1000", "dose_ml": 50, "preco_cent": 2000}),
                            ("produto.copiar_ficha", {"origem_id": self.dose, "destinos": []}),
                            ("produto.copiar_ficha", {"origem_id": self.dose, "destinos": ["x"]})):
            self.assertEqual(self.aplicar(tipo, dados)["situacao"], "recusado", dados)
