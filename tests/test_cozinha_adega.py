"""Adega com cozinha: o que vai para a impressora da cozinha (lanches, porções) é separado do que é da adega no
fechamento, nos relatórios e no que sobe para a nuvem; e o balcão pode mandar o pedido para a cozinha só depois de pago."""
from unittest import mock

from src.controllers.cadastro_controller import CadastroController
from src.controllers.config_controller import ConfigController
from src.controllers.impressao_controller import ImpressaoController
from src.controllers.preparo_controller import PreparoController
from src.controllers.relatorio_controller import RelatorioController
from src.controllers.turno_controller import TurnoController
from src.core import edicao, setor_venda
from src.sync import cardapio_envio, painel_envio
from tests.test_caixa import BaseCaixa


class BaseCozinha(BaseCaixa):
    def setUp(self):
        super().setUp()
        self.cad = CadastroController(self.banco)
        grupo = self.cad.salvar("grupos", {"nome": "LANCHES"})
        self.sub = self.cad.salvar("subgrupos", {"nome": "HAMBURGUER", "grupo_id": grupo, "impressora_remota": "S"})
        self.burger = self.novo_produto("X-BURGER", 2500, subgrupo_id=self.sub)
        self.fritas = self.novo_produto("PORCAO DE FRITAS", 3000, subgrupo_id=self.sub)

    def novo_produto(self, nome, preco, subgrupo_id=None, **kw):
        pid = super().novo_produto(nome, preco, **kw)
        if subgrupo_id is not None:
            self.banco.executar("UPDATE produtos SET subgrupo_id = ? WHERE id = ?", (subgrupo_id, pid))
        return pid

    def vender_tudo(self):
        """2 X-BURGER + 1 fritas (cozinha: R$ 80,00) e 3 SKOL (adega: R$ 24,00), balcão pago em dinheiro."""
        vid = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(vid, self.burger, 2)
        self.caixa.adicionar_item(vid, self.fritas, 1)
        self.caixa.adicionar_item(vid, self.skol, 3)
        self.pagar(vid, "Dinheiro", self.caixa.recalcular(vid)["total"])
        self.caixa.fechar(vid)
        return vid


class TesteSetoresNoFechamento(BaseCozinha):
    def test_resumo_do_turno_separa_cozinha_e_adega_e_fecha_com_o_total_de_produtos(self):
        with mock.patch.object(edicao, "atual", return_value=edicao.EDICOES["willadega"]):
            self.vender_tudo()
            resumo = TurnoController(self.banco).resumo(self.turno)
        setores = resumo["setores"]
        self.assertEqual([(s["nome"], s["quantidade"], s["valor"]) for s in setores],
                         [("Cozinha", 3, 8000), ("Adega", 3, 2400)])
        self.assertEqual(sum(s["valor"] for s in setores), resumo["venda"])
        fita = ImpressaoController(self.banco).fechamento(resumo)
        produtos = fita.index("Produtos")
        self.assertLess(produtos, fita.index("  Cozinha (3 itens)"))
        self.assertLess(fita.index("  Cozinha (3 itens)"), fita.index("  Adega (3 itens)"))
        linha = next(l for l in fita.splitlines() if l.startswith("  Cozinha"))
        self.assertTrue(linha.rstrip().endswith("80,00"), linha)

    def test_item_cancelado_e_venda_cancelada_ficam_fora(self):
        vid = self.caixa.abrir_balcao()
        fora = self.caixa.adicionar_item(vid, self.burger, 1)
        self.caixa.adicionar_item(vid, self.fritas, 1)
        self.caixa.cancelar_item(fora, "errou")
        self.pagar(vid, "Dinheiro", 3000)
        self.caixa.fechar(vid)
        self.caixa.cancelar_venda(self.vender_tudo(), "teste")
        setores = {s["nome"]: s["valor"] for s in TurnoController(self.banco).resumo(self.turno)["setores"]}
        self.assertEqual(setores, {"Cozinha": 3000, "Bar": 0})                 # fora da adega o setor principal é o Bar

    def test_setor_de_impressao_e_nome_configurado_dao_os_nomes(self):
        self.banco.cfg_set("usar_cozinha_bar", "S")
        setor = self.cad.salvar("setores_impressao", {"nome": "Chapa", "conexao": "pasta"})
        self.banco.executar("UPDATE subgrupos SET setor_impressao_id = ? WHERE id = ?", (setor, self.sub))
        ConfigController(self.banco).salvar_config({"setor_principal_nome": "  Bebidas   e gelo "})
        self.vender_tudo()
        nomes = [s["nome"] for s in TurnoController(self.banco).resumo(self.turno)["setores"]]
        self.assertEqual(nomes, ["Chapa", "Bebidas e gelo"])

    def test_lista_de_produtos_do_fechamento_vem_por_setor_com_o_total_de_cada_um(self):
        self.banco.cfg_set("setor_principal_nome", "Adega")
        self.vender_tudo()
        resumo = TurnoController(self.banco).resumo(self.turno)
        self.assertEqual([(p["produto"], p["setor"], p["total_cent"]) for p in resumo["produtos_vendidos"]],
                         [("X-BURGER", "Cozinha", 5000), ("PORCAO DE FRITAS", "Cozinha", 3000), ("SKOL", "Adega", 2400)])
        fita = ImpressaoController(self.banco).fechamento(resumo).splitlines()
        inicio = next(n for n, linha in enumerate(fita) if "PRODUTOS VENDIDOS (3)" in linha)
        self.assertEqual([" ".join(linha.split()) for linha in fita[inicio + 1:inicio + 9]], [
            "Cozinha:", "2x X-BURGER 50,00", "1x PORCAO DE FRITAS 30,00", "Total Cozinha 80,00",
            "Adega:", "3x SKOL 24,00", "Total Adega 24,00", "Total dos produtos 104,00"])
        self.assertLessEqual(max(len(linha) for linha in fita), 40)

    def test_loja_sem_cozinha_nao_ganha_linha_nova(self):
        self.banco.executar("UPDATE subgrupos SET impressora_remota = 0")
        self.vender_tudo()
        resumo = TurnoController(self.banco).resumo(self.turno)
        self.assertEqual(resumo["setores"], [])
        fita = ImpressaoController(self.banco).fechamento(resumo)
        self.assertNotIn("itens)", fita)
        self.assertNotIn("setor", resumo["produtos_vendidos"][0])
        self.assertNotIn("Total Bar", fita)
        self.assertIn("PRODUTOS VENDIDOS (3)", fita)
        self.assertFalse(setor_venda.tem_cozinha(self.banco))

    def test_fechamento_antigo_sem_a_chave_continua_imprimindo(self):
        self.vender_tudo()
        resumo = TurnoController(self.banco).resumo(self.turno)
        resumo.pop("setores")
        for produto in resumo["produtos_vendidos"]:
            produto.pop("setor")                       # fechamento gravado antes desta versão
        fita = ImpressaoController(self.banco).fechamento(resumo)
        self.assertIn("Produtos", fita)
        self.assertIn("  2x X-BURGER", fita)
        self.assertNotIn("Total Cozinha", fita)

    def test_relatorio_por_setor_lista_os_produtos_e_o_percentual(self):
        self.vender_tudo()
        rel = RelatorioController(self.banco).vendas_por_setor({"de": "2026-10-03", "ate": "2026-10-04"})
        linhas = [tuple(l[:4]) for l in rel.linhas]
        self.assertEqual(linhas[0][0], "Cozinha")
        self.assertIn(("Total Cozinha", "3,000", "80,00", "76,92"), linhas)
        self.assertIn(("Total Bar", "3,000", "24,00", "23,08"), linhas)
        self.assertEqual(linhas[-1][:3], ("TOTAL DE VENDAS", "", "104,00"))


class TesteNuvemEPedido(BaseCozinha):
    def test_cada_item_sobe_para_a_nuvem_com_o_setor(self):
        self.vender_tudo()
        venda = painel_envio.coletar_vendas(self.banco)[-1]
        self.assertEqual([(i["nome"], i["area"], i["cozinha"]) for i in venda["itens"]],
                         [("X-BURGER", "Cozinha", True), ("PORCAO DE FRITAS", "Cozinha", True), ("SKOL", "Bar", False)])
        self.assertFalse(any("_remota" in i for i in venda["itens"]))
        self.banco.executar("UPDATE subgrupos SET impressora_remota = 0")
        self.banco.executar("UPDATE vendas SET sincronizado = 0")
        self.assertFalse(any("area" in i for i in painel_envio.coletar_vendas(self.banco)[-1]["itens"]))

    def test_cardapio_marca_o_que_e_da_cozinha(self):
        produtos = {p["nome"]: p for p in cardapio_envio.coletar(self.banco)["produtos"]}
        self.assertTrue(produtos["X-BURGER"]["cozinha"])
        self.assertNotIn("cozinha", produtos["SKOL"])

    def test_papel_da_cozinha_do_balcao_pago_traz_o_cupom_e_junta_os_iguais(self):
        vid = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(vid, self.burger, 1)
        self.caixa.adicionar_item(vid, self.burger, 1)
        self.caixa.adicionar_item(vid, self.fritas, 1, observacao="sem sal")
        imp = ImpressaoController(self.banco)
        aberto = imp.pedido_remoto(vid)["HAMBURGUER"]
        self.assertIn("Balcão", aberto)
        self.assertNotIn("cupom", aberto)
        self.pagar(vid, "Dinheiro", 8000)
        cupom = self.caixa.fechar(vid)["cupom"]
        pago = imp.pedido_remoto(vid)["HAMBURGUER"]
        self.assertIn(f"Balcão - cupom {cupom} (pago)", pago)
        self.assertIn("2 x X-BURGER", pago)
        self.assertEqual(pago.count("X-BURGER"), 1)
        self.assertIn(">> sem sal", pago)
        um = imp.pedido_remoto(vid, [self.caixa.itens(vid)[0]["id"]])["HAMBURGUER"]      # um item só: a quantidade dele
        self.assertIn("1 x X-BURGER", um)

    def venda_com_lanche_e_porcao_em_subgrupos_diferentes(self):
        grupo = self.cad.salvar("grupos", {"nome": "PORCOES"})
        self.sub_porcoes = self.cad.salvar("subgrupos", {"nome": "PETISCOS", "grupo_id": grupo, "impressora_remota": "S"})
        calabresa = self.novo_produto("CALABRESA ACEBOLADA", 3800, subgrupo_id=self.sub_porcoes)
        vid = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(vid, self.burger, 2)
        self.caixa.adicionar_item(vid, calabresa, 1, observacao="bem passada")
        self.caixa.adicionar_item(vid, self.skol, 1)
        self.pagar(vid, "Dinheiro", self.caixa.recalcular(vid)["total"])
        return vid, self.caixa.fechar(vid)["cupom"]

    def test_pedido_pago_com_lanche_e_porcao_sai_num_papel_so_na_mesma_impressora(self):
        vid, cupom = self.venda_com_lanche_e_porcao_em_subgrupos_diferentes()
        (setor, nome, papel), = ImpressaoController(self.banco).pedidos_remotos_da_venda(vid)
        self.assertIsNone(setor)                                             # sem setor: a impressora remota da máquina
        self.assertEqual(nome, "pedido_COZINHA_BAR")
        linhas = [" ".join(linha.split()) for linha in papel.splitlines()]
        self.assertEqual(linhas[0], "PEDIDO - COZINHA/BAR")
        self.assertTrue(linhas[1].startswith(f"Balcão - cupom {cupom} (pago)"), linhas[1])
        self.assertEqual(linhas[3:], ["HAMBURGUER:", "2 x X-BURGER", "PETISCOS:", "1 x CALABRESA ACEBOLADA",
                                      ">> bem passada"])
        self.assertNotIn("SKOL", papel)

    def test_cada_impressora_recebe_so_o_que_e_dela_e_o_mesmo_setor_junta_os_subgrupos(self):
        self.banco.cfg_set("usar_cozinha_bar", "S")
        chapa = self.cad.salvar("setores_impressao", {"nome": "Chapa", "conexao": "pasta"})
        fritadeira = self.cad.salvar("setores_impressao", {"nome": "Fritadeira", "conexao": "pasta"})
        vid, _ = self.venda_com_lanche_e_porcao_em_subgrupos_diferentes()
        self.banco.executar("UPDATE subgrupos SET setor_impressao_id = ? WHERE id = ?", (chapa, self.sub))
        self.banco.executar("UPDATE subgrupos SET setor_impressao_id = ? WHERE id = ?", (fritadeira, self.sub_porcoes))
        imp = ImpressaoController(self.banco)
        papeis = {setor["nome"]: (nome, texto) for setor, nome, texto in imp.pedidos_remotos_da_venda(vid)}
        self.assertEqual(sorted(papeis), ["Chapa", "Fritadeira"])
        self.assertEqual(papeis["Chapa"][0], "pedido_HAMBURGUER")              # um subgrupo só: o papel de sempre
        self.assertIn("PEDIDO - HAMBURGUER", papeis["Chapa"][1])
        self.assertNotIn("CALABRESA", papeis["Chapa"][1])
        self.assertIn("1 x CALABRESA ACEBOLADA", papeis["Fritadeira"][1])
        self.banco.executar("UPDATE subgrupos SET setor_impressao_id = ? WHERE id = ?", (chapa, self.sub_porcoes))
        (setor, nome, texto), = imp.pedidos_remotos_da_venda(vid)
        self.assertEqual((setor["nome"], nome), ("Chapa", "pedido_Chapa"))
        self.assertIn("PEDIDO - Chapa", texto)
        self.assertLess(texto.index("HAMBURGUER:"), texto.index("PETISCOS:"))

    def test_venda_sem_nada_da_cozinha_nao_gera_papel(self):
        vid = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(vid, self.skol, 2)
        self.assertEqual(ImpressaoController(self.banco).pedidos_remotos_da_venda(vid), [])

    def test_painel_da_cozinha_so_mostra_o_balcao_depois_de_pago_quando_a_loja_cobra_antes(self):
        preparo = PreparoController(self.banco)
        vid = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(vid, self.burger, 1)
        mesa, _ = self.caixa.abrir_mesa(7)
        self.caixa.adicionar_item(mesa, self.fritas, 1)
        self.assertEqual(sorted(i["produto"] for i in preparo.fila()), ["PORCAO DE FRITAS", "X-BURGER"])
        self.banco.cfg_set("cozinha_ao_pagar", "S")
        self.assertEqual([i["produto"] for i in preparo.fila()], ["PORCAO DE FRITAS"])       # a mesa paga no fim
        self.pagar(vid, "Dinheiro", 2500)
        self.caixa.fechar(vid)
        self.assertEqual(sorted(i["produto"] for i in preparo.fila()), ["PORCAO DE FRITAS", "X-BURGER"])

    def test_adega_enxerga_o_modulo_da_cozinha(self):
        adega = edicao.EDICOES["willadega"]
        self.assertNotIn("cozinha", adega.menu_oculto)
        self.assertNotIn("usar_cozinha_bar", adega.fora_das_configuracoes())
        self.assertNotIn("cozinha_ao_pagar", adega.fora_das_configuracoes())
        self.assertIn("cozinha", edicao.EDICOES["willvariedades"].menu_oculto)
