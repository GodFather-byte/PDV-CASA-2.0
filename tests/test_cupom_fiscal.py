"""O cupom de compra lido da consulta pública da Fazenda, e o casamento dos itens com o cadastro. Nada aqui usa a internet."""
import unittest
from urllib.error import URLError

from src.core import cupom_fiscal as cf
from src.core import nomes_parecidos as np
from src.core.erros import ErroNegocio


def com_digito(chave43: str) -> str:
    soma = sum(int(d) * (2 + i % 8) for i, d in enumerate(reversed(chave43)))
    resto = soma % 11
    return chave43 + str(0 if resto < 2 else 11 - resto)


CHAVE = com_digito("3526121234567800019565001000000123" + "123456789")
NOTA_GRANDE = com_digito("3526121234567800019555001000000123" + "123456789")
DO_RIO = com_digito("3326121234567800019565001000000123" + "123456789")


def linha(n, nome, codigo, qtd, un, unitario, total) -> str:
    """Uma linha de item como a página da Fazenda de São Paulo desenha (nomes e valores inventados)."""
    return f"""<tr id="Item + {n}"><td valign="top">
        <span class="txtTit">{nome}</span><span class="RCod">
            (C&oacute;digo:
            {codigo}
            )</span><br>
        <span class="Rqtd"><strong>Qtde.:</strong>{qtd}</span><span class="RUN"><strong>UN: </strong>{un}</span>
        <span class="RvlUnit"><strong>Vl. Unit.:</strong>&nbsp;
            {unitario}</span></td>
      <td align="right" valign="top" class="txtTit noWrap">Vl. Total<br><span class="valor">{total}</span></td></tr>"""


def pagina(itens, desconto="", emitente="ATACADO MODELO LTDA") -> str:
    abate = f"""<div id="linhaTotal"><label>Descontos R$:</label><span class="totalNumb">{desconto}</span></div>""" if desconto else ""
    return f"""<html><body><form id="Form1"><img src="logo.png"><div id="conteudo"><div class="txtCenter">
      <div id="u20" class="txtTopo">{emitente}</div><div class="text">
        CNPJ:
        12.345.678/0001-95</div><div class="text">Rua das Flores, 10, Centro, SP</div></div>
      <table id="tabResult" data-filter="true">{''.join(itens)}</table>
      <div id="totalNota"><div id="linhaTotal"><label>Qtd. total de itens:</label><span class="totalNumb">9</span></div>{abate}
      <div id="linhaTotal"><label>Valor a pagar R$:</label><span class="totalNumb txtMax">1,00</span></div></div>
      <ul><li><strong>N&uacute;mero: </strong>123<strong> S&eacute;rie: </strong>1<strong> Emiss&atilde;o: </strong>31/12/2026 18:22:10
        - Via Consumidor</li></ul></div></form></body></html>"""


CUPOM = pagina([linha(1, "CERV HEINEKEN 12X350ML", "1001", "2", "FD", "50,00", "100,00"),
                linha(2, "PERNIL C/O SEARA", "1002", "2,664", "Kg", "19,9", "53,01"),
                linha(3, "ENERG RED BULL 250ML", "1003", "1", "UN", "7,49", "7,49"),
                linha(4, "ENERG RED BULL 250ML", "1003", "1", "UN", "7,49", "7,49"),
                linha(5, "WHISKY TESTE 1L", "1004", "1", "UN", "1.234,56", "1.234,56")])


class TesteCodigo(unittest.TestCase):
    def test_le_o_link_do_qr_a_chave_digitada_e_o_codigo_solto(self):
        com_hash = f"{CHAVE}|2|1|1|ABCDEF0123"
        for lido in (f"https://www.nfce.fazenda.sp.gov.br/qrcode?p={com_hash}",
                     f"https://www.nfce.fazenda.sp.gov.br/NFCeConsultaPublica/Paginas/ConsultaQRCode.aspx?p={com_hash}",
                     f"HTTPS://WWW.NFCE.FAZENDA.SP.GOV.BR/qrcode?p={com_hash.replace('|', '%7C')}", com_hash):
            self.assertEqual(cf.ler_codigo(lido), com_hash)
        espacada = " ".join(CHAVE[i:i + 4] for i in range(0, 44, 4))
        self.assertEqual(cf.ler_codigo(espacada), CHAVE + "|3|1")

    def test_recusa_com_o_motivo_certo(self):
        errada = CHAVE[:-1] + str((int(CHAVE[-1]) + 1) % 10)
        for lido, motivo in ((errada, "número errado"), (DO_RIO, "São Paulo"), (NOTA_GRANDE, "NF-e"), ("123", "44 números"), ("", "44 números"),
                             (f"https://exemplo.com/qrcode?p={CHAVE}|3|1", "São Paulo"),
                             (f"https://fazenda.sp.gov.br.exemplo.com/?p={CHAVE}|3|1", "São Paulo"),
                             (f"{CHAVE}|3|1|<script>", "44 números")):
            with self.assertRaises(ErroNegocio, msg=lido) as erro:
                cf.ler_codigo(lido)
            self.assertIn(motivo, str(erro.exception))


class TesteConsulta(unittest.TestCase):
    def test_so_fala_com_a_fazenda_e_manda_a_barra_codificada(self):
        pedidos = []

        def abrir(url):
            pedidos.append(url)
            return CUPOM
        r = cf.consultar(f"{CHAVE}|3|1", abrir)
        self.assertEqual(r["chave"], CHAVE)
        self.assertEqual(len(pedidos), 1)
        self.assertTrue(pedidos[0].startswith(f"https://{cf.HOST}/"))
        self.assertIn("%7C3%7C1", pedidos[0])
        self.assertNotIn("|", pedidos[0])

    def test_tenta_o_segundo_endereco_e_explica_quando_nao_da(self):
        respostas = iter([URLError("fora"), CUPOM])

        def abrir(_url):
            r = next(respostas)
            if isinstance(r, Exception):
                raise r
            return r
        self.assertEqual(cf.consultar(f"{CHAVE}|3|1", abrir)["emitente"], "ATACADO MODELO LTDA")
        with self.assertRaises(cf.CupomForaDoAr) as erro:
            cf.consultar(f"{CHAVE}|3|1", lambda _u: "<html>Request Rejected</html>")
        self.assertIn("recusou", str(erro.exception))
        with self.assertRaises(cf.CupomForaDoAr) as erro:
            cf.consultar(f"{CHAVE}|3|1", lambda _u: "<html>nada</html>")
        self.assertIn("poucos minutos", str(erro.exception))

    def test_desvio_para_fora_da_fazenda_e_recusado(self):
        from email.message import Message
        from urllib.error import HTTPError
        from urllib.request import Request
        desvio = cf._SemDesvio()
        pedido = Request(f"https://{cf.HOST}/qrcode?p=x")
        for destino in ("https://exemplo.com/", f"http://{cf.HOST}/x", "file:///etc/passwd"):
            with self.assertRaises(HTTPError):
                desvio.redirect_request(pedido, None, 302, "", Message(), destino)
        self.assertEqual(desvio.redirect_request(pedido, None, 302, "", Message(), f"https://{cf.HOST}/y").full_url, f"https://{cf.HOST}/y")


class TestePagina(unittest.TestCase):
    def test_cabecalho_itens_e_linhas_repetidas_juntas(self):
        r = cf.ler_pagina(CUPOM, CHAVE)
        self.assertEqual((r["emitente"], r["cnpj"], r["numero"], r["data"]), ("ATACADO MODELO LTDA", "12345678000195", "123", "2026-12-31"))
        self.assertEqual([(i["codigo"], i["nome"], i["unidade"], i["quantidade"], i["total_cent"]) for i in r["itens"]],
                         [("1001", "CERV HEINEKEN 12X350ML", "FD", 2, 10000), ("1002", "PERNIL C/O SEARA", "KG", 2.664, 5301),
                          ("1003", "ENERG RED BULL 250ML", "UN", 2, 1498), ("1004", "WHISKY TESTE 1L", "UN", 1, 123456)])
        self.assertEqual((r["total_cent"], r["desconto_cent"]), (140255, 0))

    def test_desconto_do_cupom_sai_do_custo_de_cada_item(self):
        r = cf.ler_pagina(pagina([linha(1, "A", "1", "1", "UN", "30,00", "30,00"), linha(2, "B", "2", "1", "UN", "60,00", "60,00"),
                                  linha(3, "C", "3", "1", "UN", "0,10", "0,10")], desconto="9,01"))
        self.assertEqual([i["total_cent"] for i in r["itens"]], [2700, 5400, 9])
        self.assertEqual((r["total_cent"], r["desconto_cent"]), (8109, 901))
        tudo = cf.ler_pagina(pagina([linha(1, "A", "1", "1", "UN", "3,00", "3,00")], desconto="50,00"))
        self.assertEqual(tudo["itens"][0]["total_cent"], 0)

    def test_cupom_cancelado_nao_entra(self):
        script = "<script>if ($('#hdfNotaCancelada').length) { }</script>"                  # a página toda tem este código; não quer dizer nada
        bom = script + pagina([linha(1, "SKOL", "1", "1", "UN", "3,00", "3,00")])
        self.assertEqual(len(cf.ler_pagina(bom)["itens"]), 1)
        with self.assertRaisesRegex(ErroNegocio, "cancelado"):
            cf.ler_pagina(bom + '<input type="hidden" id="hdfNotaCancelada" value="1">')

    def test_pagina_sem_item_nao_vira_compra_vazia(self):
        with self.assertRaises(ErroNegocio):
            cf.ler_pagina(pagina([]))

    def test_unidades_na_embalagem(self):
        for nome, un, quantas in (("CERV HEINEKEN 12X350ML", "FD", 12), ("RED BULL 250ML C/24", "CX", 24), ("CERV SKOL LT 350ML", "UN", 1),
                                  ("AGUA 500ML FD 12", "FD", 12), ("HALLS CX 21UN 28G", "CX", 21), ("COCA COLA 2L", "UN", 1),
                                  ("GELO COCO 190G 10UN", "UN", 10), ("WHISKY 12 ANOS 1L", "UN", 1), ("OVOS", "DZ", 12)):
            self.assertEqual(cf.unidades_na_embalagem(nome, un), quantas, nome)
        self.assertTrue(cf.vem_fechado("cx"))
        self.assertFalse(cf.vem_fechado("UN"))


class TesteNomesDoCupom(unittest.TestCase):
    def test_abreviado_e_o_mesmo_volume_diferente_nao_e(self):
        self.assertGreaterEqual(np.mesmo_produto("CERV SKOL LT 269ML", "CERVEJA SKOL 269ML"), np.CERTEZA)
        self.assertGreaterEqual(np.mesmo_produto("REFRIG COCA COLA LT 350ML", "COCA LATA 350ML"), np.CERTEZA)
        self.assertLess(np.mesmo_produto("CERV SKOL LT 269ML", "CERVEJA SKOL 350ML"), 0.6)
        self.assertLess(np.mesmo_produto("RED BULL TROPICAL 250ML", "RED BULL 250 ML"), np.CERTEZA)       # sabor é outro produto
        self.assertEqual(np.candidatos("DETERGENTE YPE 500ML", {1: "CERVEJA SKOL", 2: "GIN KYRIOS 950ML"}), [])

    def test_volume(self):
        self.assertEqual(np.volume("CERV 12X350ML"), (350, "ML"))
        self.assertEqual(np.volume("COCA 2L"), (2000, "ML"))
        self.assertEqual(np.volume("CARVAO 2,5KG"), (2500, "G"))
        self.assertIsNone(np.volume("CERVEJA"))


if __name__ == "__main__":
    unittest.main()
