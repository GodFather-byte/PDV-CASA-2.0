"""Códigos e catálogo da retaguarda (backend/codigos_proprios.py): o código gerado de longe vale em todos os caixas da rede."""
import re
from pathlib import Path

from src.controllers.etiqueta_controller import codigo_interno, ean_valido
from src.controllers.produto_controller import ProdutoController
from tests.test_rede_produtos import TesteCaixasSeparados as _Rede
from tests.test_rede_produtos import nuvem, nuvem_retaguarda, unittest

try:
    from backend import codigos_proprios
except (ImportError, RuntimeError):
    codigos_proprios = None
WEB = Path(__file__).resolve().parents[1] / "backend" / "retaguarda_web"
URL = "/v1/painel/retaguarda/codigos-proprios"


@unittest.skipIf(codigos_proprios is None, "fastapi não instalado")
class TesteRegras(unittest.TestCase):
    def test_codigo_sai_do_nome_e_nunca_bate_com_o_de_fabrica_nem_com_o_do_caixa(self):
        um = codigos_proprios.gerar("Cigarro Solto", {})
        self.assertEqual(um, codigos_proprios.gerar("  CIGARRO  SOLTO ", {}))
        self.assertTrue(ean_valido(um), um)
        self.assertTrue(um.startswith("21"))
        self.assertFalse(codigo_interno(5).startswith("21"))
        todos = {codigos_proprios.gerar(f"PRODUTO {i}", {}) for i in range(3000)}
        self.assertEqual(len(todos), 3000)
        self.assertTrue(all(ean_valido(c) for c in todos))

    def test_numero_ocupado_por_outro_produto_pula_para_o_seguinte(self):
        um = codigos_proprios.gerar("DOSE 51", {})
        outro = codigos_proprios.gerar("DOSE 51", {um: "dose velha"})
        self.assertNotEqual(um, outro)
        self.assertTrue(ean_valido(outro))

    def test_numero_interno_com_zeros_nao_e_codigo_de_barras(self):
        for falso in ("0000000000211", "", None, "77", "000000123457"):
            self.assertEqual(codigos_proprios.codigo_de_verdade(falso), "", falso)
        for certo in ("7891149101108", "611269991000", "78947467", "0082184008751"):
            self.assertEqual(codigos_proprios.codigo_de_verdade(certo), certo)

    def test_sugestao_do_que_vai_para_o_catalogo(self):
        for nome in ("CIGARRO SOLTO", "DOSE BLACK LABEL", "COMBO GIN", "BALA BOLETE", "COPO + GELO", "ADICIONAL BACON"):
            self.assertTrue(codigos_proprios.sem_embalagem(nome), nome)
        for nome in ("CIGARRO MARLBORO", "GARRAFA BALLANTINE'S", "COCA LATA 350ML", "SKOL LATA"):
            self.assertFalse(codigos_proprios.sem_embalagem(nome), nome)
        self.assertTrue(codigos_proprios.pacote("CERVEJA ORIGINAL CX C/ 8"))
        self.assertFalse(codigos_proprios.pacote("DOSE CHANCELER C/ RED BULL"))

    def test_secao_do_livro_vem_do_nome_e_depois_do_grupo(self):
        secao = codigos_proprios.secao_do_livro
        for nome, certa in (("DOSE 51", "Doses"), ("COCA COLA ORIGINAL 2L", "Refrigerantes, água e sucos"), ("PITEIRA GELO MEGA", "Tabacaria"),
                            ("CERVEJA ORIGINAL", "Cervejas"), ("ENERGY DRINK 2L VIBE", "Energéticos"), ("SEDA SADHU X-LARGE", "Tabacaria")):
            self.assertEqual(secao(nome, "DIVERSOS"), certa, nome)
        self.assertEqual(secao("O CRIA", "DIVERSOS", "LANCHES"), "Lanches e adicionais")
        self.assertEqual((secao("KING", "DIVERSOS", "CONVENIÊNCIA"), secao("KING", "DIVERSOS", "")), ("Conveniência", "Outros"))

    def test_codigo_curto_cabe_no_atalho_e_atalho_da_pessoa_nao_e_codigo(self):
        curto = codigos_proprios.gerar("TANQUERAY", {}, curto=True)
        self.assertTrue(ean_valido(curto) and len(curto) == 8 and curto[0] == "2", curto)
        self.assertEqual(codigos_proprios.codigo_curto(curto), curto)
        for outro in ("TQ", "20000000", "", None, "77"):
            self.assertEqual(codigos_proprios.codigo_curto(outro), "", outro)


class TesteCodigosNaRede(_Rede):
    """Dois caixas de verdade, que numeram os produtos cada um do seu jeito."""

    def setUp(self):
        super().setUp()
        self.solto = self.novo_produto("CIGARRO SOLTO", preco=100, codigo="80")
        self.dose = self.novo_produto("DOSE 51", preco=600, codigo="81", cbarra="0000000000211")
        principal, self.banco = self.banco, self.outro
        try:
            self.novo_produto("BALA", preco=50, codigo="80")
            self.solto2 = self.novo_produto("Cigarro  solto", preco=100, codigo="90")
            self.novo_produto("DOSE 51", preco=600, codigo="91")
        finally:
            self.banco = principal
        self.sincronizar()

    def dar(self, ids, **extra):
        return self.http.post(URL, json={"ids": ids, **extra}, headers=self.nav)

    def lista(self):
        r = self.http.get(URL, headers=self.nav)
        self.assertEqual(r.status_code, 200, r.text)
        return {p["nome"]: p for p in r.json()["produtos"]}

    def test_mesmo_codigo_abre_o_mesmo_produto_nos_dois_caixas(self):
        r = self.dar([self.solto, self.dose], todas=True)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual((r.json()["enviados"], r.json()["nos_outros"], r.json()["repetidos"]), (2, 2, []))
        self.sincronizar()
        for ident, nome in ((self.solto, "CIGARRO SOLTO"), (self.dose, "DOSE 51")):
            codigo = r.json()["codigos"][str(ident)]
            for banco in (self.banco, self.outro):
                achado = ProdutoController(banco).buscar_codigo(codigo)
                self.assertEqual(" ".join(achado["nome"].upper().split()), nome)
        self.assertEqual(self.banco.valor("SELECT preco_cent FROM produtos WHERE id = ?", (self.dose,)), 600)

    def test_ja_aparece_para_imprimir_antes_de_o_caixa_receber_e_nao_repete(self):
        codigo = self.dar([self.solto]).json()["codigos"][str(self.solto)]
        p = self.lista()["CIGARRO SOLTO"]
        self.assertEqual((p["codigo"], p["esperando"], p["da_loja"]), (codigo, True, True))
        self.assertEqual(self.dar([self.solto]).json()["enviados"], 0)
        self.sincronizar()
        p = self.lista()["CIGARRO SOLTO"]
        self.assertEqual((p["codigo"], p["esperando"]), (codigo, False))

    def test_sem_marcar_a_rede_o_outro_caixa_nao_muda(self):
        self.dar([self.solto])
        self.sincronizar()
        self.assertFalse(self.outro.valor("SELECT cbarra FROM produtos WHERE id = ?", (self.solto2,)))

    def test_copia_o_codigo_de_fabrica_que_o_outro_caixa_ja_tem(self):
        self.outro.executar("UPDATE produtos SET cbarra = '7891149103102' WHERE id = ?", (self.solto2,))
        self.sincronizar()
        self.assertEqual(self.lista()["CIGARRO SOLTO"]["outro_caixa"], "7891149103102")
        self.assertEqual(self.dar([self.solto]).json()["codigos"][str(self.solto)], "7891149103102")

    def test_garrafa_vende_pelo_livro_e_pela_embalagem(self):
        gin = self.novo_produto("GIN TANQUERAY 750ML", preco=14000, codigo="82")
        self.sincronizar()
        curto = self.dar([gin], todas=True).json()["codigos"][str(gin)]
        self.assertEqual(len(curto), 8)
        self.assertEqual(self.lista()["GIN TANQUERAY 750ML"]["codigo"], curto)                    # já na fila
        self.sincronizar()
        linha = self.banco.um("SELECT cbarra, atalho FROM produtos WHERE id = ?", (gin,))
        self.assertEqual((linha["cbarra"] or "", linha["atalho"]), ("", curto))
        self.banco.executar("UPDATE produtos SET cbarra = '5000291020706' WHERE id = ?", (gin,))  # alguém bipou a garrafa depois
        for lido in (curto, "5000291020706"):
            self.assertEqual(ProdutoController(self.banco).buscar_codigo(lido)["id"], gin, lido)

    def test_atalho_escolhido_pela_pessoa_nao_e_trocado(self):
        gin = self.novo_produto("GIN ROCKS", preco=3500, codigo="83")
        self.banco.executar("UPDATE produtos SET atalho = 'RK' WHERE id = ?", (gin,))
        self.sincronizar()
        codigo = self.dar([gin]).json()["codigos"][str(gin)]
        self.sincronizar()
        linha = self.banco.um("SELECT cbarra, atalho FROM produtos WHERE id = ?", (gin,))
        self.assertEqual((linha["cbarra"], linha["atalho"], len(codigo)), (codigo, "RK", 13))

    def test_codigo_do_outro_caixa_que_aqui_ja_e_de_outro_produto(self):
        """Lá 'CIGARRO SOLTO' tem o código que aqui é da SKOL LATA: ganha um próprio em vez de ficar sem."""
        self.outro.executar("UPDATE produtos SET cbarra = NULL WHERE id = ?", (self.skol2,))
        self.outro.executar("UPDATE produtos SET cbarra = '7891149101108' WHERE id = ?", (self.solto2,))
        self.sincronizar()
        r = self.dar([self.solto]).json()
        self.assertEqual((r["repetidos"], r["codigos"][str(self.solto)][:2]), ([], "21"))

    def test_quem_tem_codigo_de_fabrica_nao_muda(self):
        self.assertEqual(self.dar([self.skol]).json()["enviados"], 0)
        self.sincronizar()
        self.assertEqual(self.banco.valor("SELECT cbarra FROM produtos WHERE id = ?", (self.skol,)), "7891149101108")

    def test_pedido_errado_e_fila_cheia_nao_mandam_nada(self):
        for ids in ([], "1", [True], [self.solto, self.solto], list(range(1, 200))):
            self.assertEqual(self.dar(ids).status_code, 422, ids)
        self.assertEqual(self.dar([self.solto, 999999]).status_code, 404)
        limite, nuvem_retaguarda.LIMITE_PENDENTES = nuvem_retaguarda.LIMITE_PENDENTES, 1
        try:
            self.assertEqual(self.dar([self.solto, self.dose], todas=True).status_code, 409)
        finally:
            nuvem_retaguarda.LIMITE_PENDENTES = limite
        with nuvem.SessionLocal() as db:
            self.assertEqual(db.query(nuvem_retaguarda.RetaguardaComando).filter_by(situacao="pendente").count(), 0)

    def test_sem_sessao_nao_entra(self):
        self.http.cookies.clear()
        self.assertEqual(self.http.get(URL).status_code, 401)


# A classe base já roda no arquivo dela: aqui só os testes novos.
for _nome in [n for n in dir(_Rede) if n.startswith("test_") and n not in vars(TesteCodigosNaRede)]:
    setattr(TesteCodigosNaRede, _nome, None)
del _Rede


class TestePagina(unittest.TestCase):
    def test_tela_ligada_no_menu_e_sem_estilo_no_codigo(self):
        js = (WEB / "codigos.js").read_text(encoding="utf-8")
        app = (WEB / "app.js").read_text(encoding="utf-8")
        self.assertIn('botao("codigos", "Códigos e catálogo")', app)
        self.assertIn('estado.secao === "codigos") return', app)           # a atualização automática apagaria o que foi marcado
        self.assertLess((WEB / "index.html").read_text(encoding="utf-8").index("codigos.js"),
                        (WEB / "index.html").read_text(encoding="utf-8").index('"app.js"'))
        self.assertIsNone(re.search(r"innerHTML|\.style\b", js))           # a política da página barra estilo no elemento
        self.assertIn("window.print()", js)
        self.assertIn("montarLivro(prontos", js)


if __name__ == "__main__":
    unittest.main()
