"""A tela do cliente: o que pode aparecer para a fila, a vitrine com preço de agora, o monitor certo e o caixa que vende igual."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from dataclasses import fields
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.controllers import tela_cliente_controller as dados
from src.controllers.mais_vendidos_controller import MaisVendidosController
from src.controllers.tela_cliente_controller import Linha, Oferta, Quadro, montar_link, quadro_da_venda
from src.core import edicao, visual_da_casa
from tests.base import BaseTeste
from tests.test_caixa import BaseCaixa
from tests.test_visual_da_casa import AZUL, BRANCO, DOURADO, PRETO, logo

try:
    from PySide6.QtCore import QCoreApplication, QEvent, QRect, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtWidgets import QApplication
except ImportError:                                          # pragma: no cover
    QApplication = None

RAIZ = Path(__file__).resolve().parents[1]
PIX = "00020126580014br.gov.bcb.pix0136chave520400005303986540510.005802BR6304ABCD"


class TesteOQueAparece(BaseCaixa):
    def quadro(self, vid, **extra):
        return quadro_da_venda(self.banco, self.caixa.obter(vid), self.caixa.itens(vid), self.caixa.pagamentos(vid), **extra)

    def test_balcao_mostra_os_itens_e_o_total(self):
        vid = self.vender((self.skol, 6), (self.agua, 1))
        q = self.quadro(vid)
        self.assertEqual((q.fase, q.total_cent, q.titulo), ("venda", 5150, ""))
        self.assertEqual(q.linhas, (Linha("SKOL", "6", 800, 4800), Linha("AGUA", "1", 350, 350)))
        self.assertEqual((q.pagos, q.falta_cent, q.troco_cent), ((), 0, 0))

    def test_a_linha_que_mudou_e_a_do_ultimo_item(self):
        vid = self.vender((self.skol, 1), (self.agua, 1))
        primeiro = self.caixa.itens(vid)[0]["id"]
        self.assertEqual(self.quadro(vid, ultimo_item=primeiro).nova, 0)
        self.assertEqual(self.quadro(vid, ultimo_item=99999).nova, -1)

    def test_falta_e_troco(self):
        vid = self.vender((self.skol, 2))
        self.pagar(vid, "Dinheiro", 1000)
        q = self.quadro(vid)
        self.assertEqual((q.pagos, q.falta_cent, q.troco_cent), ((("Dinheiro", 1000),), 600, 0))
        self.pagar(vid, "Dinheiro", 1000)
        self.assertEqual((self.quadro(vid).falta_cent, self.quadro(vid).troco_cent), (0, 400))

    def test_economia_soma_promocao_atacado_e_desconto(self):
        promocao = self.novo_produto("RED BULL", 1500, promo_preco_cent="12,00", promo_de="2026-10-01", promo_ate="2026-10-31")
        self.banco.cfg_set("perfil_operacao", "adega")
        atacado = self.novo_produto("HEINEKEN", 900, atacado_qtd="6", preco_atacado_cent="8,00")
        vid = self.vender((promocao, 2), (atacado, 6), (self.agua, 1))
        self.assertEqual(self.quadro(vid).economia_cent, 600 + 600)

    def test_preco_da_noite_nao_vira_economia(self):
        self.banco.cfg_set("bandeira2_ativa", "S")
        self.banco.cfg_set("bandeira2_pct", "20")
        self.assertEqual(self.quadro(self.vender((self.skol, 2))).economia_cent, 0)

    def test_comanda_so_mostra_o_total_e_so_na_hora_de_receber(self):
        vid, _ = self.caixa.abrir_mesa(118, comanda=True)
        self.caixa.adicionar_item(vid, self.skol, 2)
        self.assertEqual(self.quadro(vid), Quadro())                     # chamar a comanda não mostra a conta para a fila
        q = self.quadro(vid, recebendo=True)
        self.assertEqual((q.fase, q.titulo, q.com_itens, q.linhas), ("venda", "Comanda 118", False, ()))
        self.assertEqual(q.total_cent, self.caixa.obter(vid)["total_cent"])
        self.assertIn(("Serviço", self.caixa.obter(vid)["servico_cent"]), q.ajustes)
        self.pagar(vid, "Dinheiro", 500)
        self.assertEqual(self.quadro(vid).fase, "venda")                 # com um pagamento lançado, continua à vista

    def test_a_casa_escolhe_mostrar_os_itens_sempre_ou_nunca(self):
        vid, _ = self.caixa.abrir_mesa(5)
        self.caixa.adicionar_item(vid, self.skol, 2)
        self.banco.cfg_set(dados.ITENS, "sempre")
        self.assertEqual([l.nome for l in self.quadro(vid, recebendo=True).linhas], ["SKOL"])
        self.banco.cfg_set(dados.ITENS, "nunca")
        balcao = self.vender((self.skol, 2))
        self.assertEqual((self.quadro(balcao).linhas, self.quadro(balcao).total_cent), ((), 1600))

    def test_o_que_nao_e_do_cliente_nao_tem_como_aparecer(self):
        """Não é questão de lembrar de esconder: os dados da tela não têm onde pôr observação, garota, custo ou operador."""
        self.assertEqual({f.name for f in fields(Linha)}, {"nome", "quantidade", "unitario_cent", "total_cent"})
        self.assertEqual({f.name for f in fields(Quadro)}, {
            "fase", "titulo", "linhas", "nova", "com_itens", "total_cent", "ajustes", "economia_cent", "pagos", "falta_cent",
            "troco_cent", "pix"})
        self.banco.cfg_set(dados.ITENS, "sempre")
        vid = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(vid, self.skol, 1, observacao="para a mesa do fundo")
        self.assertNotIn("fundo", repr(self.quadro(vid)))

    def test_venda_da_garota_do_quarto_fiado_e_entrega_ficam_na_vitrine(self):
        vid = self.vender((self.skol, 1))
        venda, itens = self.caixa.obter(vid), self.caixa.itens(vid)
        for muda in ({"garota_quarto": 7}, {"modalidade": "caderneta"}, {"modalidade": "entrega"}, {"prepago": 1}):
            self.assertEqual(quadro_da_venda(self.banco, {**venda, **muda}, itens, [], recebendo=True), Quadro(), muda)
        self.assertEqual(quadro_da_venda(self.banco, None, [], []), Quadro())
        self.assertEqual(quadro_da_venda(self.banco, venda, [], []), Quadro())

    def test_sabores_no_nome_e_rodizio_como_ajuste(self):
        vid, _ = self.caixa.abrir_mesa(5)
        self.caixa.adicionar_item(vid, self.agua, 2)
        venda, itens = self.caixa.obter(vid), self.caixa.itens(vid)
        itens[0]["partes_nomes"] = ["CALABRESA", "MUSSARELA"]
        self.banco.cfg_set(dados.ITENS, "sempre")
        q = quadro_da_venda(self.banco, {**venda, "rodizio": 1, "total_cent": venda["total_cent"] + 9000}, itens, [], recebendo=True)
        self.assertEqual(q.linhas[0].nome, "AGUA (CALABRESA / MUSSARELA)")
        self.assertIn(("Rodízio", 9000), q.ajustes)
        self.assertEqual(sum(l.total_cent for l in q.linhas) + sum(valor for _, valor in q.ajustes), q.total_cent)

    def test_quantidade_com_unidade_e_fracao(self):
        kg = self.banco.valor("SELECT id FROM unidades WHERE abreviatura = 'KG'")
        carne = self.novo_produto("PICANHA", 9000, unidade_id=kg, aceita_decimal="S")
        self.assertEqual(self.quadro(self.vender((carne, 0.35))).linhas[0].quantidade, "0,35 kg")


class TesteVitrine(BaseTeste):
    def vender(self, produto, vezes):
        from src.controllers.caixa_controller import CaixaController
        caixa = CaixaController(self.banco, self.operador_adm())
        for _ in range(vezes):
            vid = caixa.abrir_balcao()
            caixa.adicionar_item(vid, produto, 1)
            caixa.adicionar_pagamento(vid, self.tipo(), caixa.obter(vid)["total_cent"])
            caixa.fechar(vid)

    def setUp(self):
        super().setUp()
        from src.controllers.turno_controller import TurnoController
        TurnoController(self.banco).abrir(self.operador_adm(), 1, 0)

    def nomes(self, ofertas):
        return [o.nome for o in ofertas]

    def pedidos(self):
        return dados.mais_pedidos(self.banco, dados.mais_vendidos(self.banco))

    def test_so_a_promocao_que_vale_agora_do_maior_desconto_para_o_menor(self):
        self.novo_produto("RED BULL", 1500, promo_preco_cent="12,00", promo_de="2026-10-01", promo_ate="2026-10-31")
        self.novo_produto("GIN", 10000, promo_preco_cent="50,00", promo_de="2026-10-01", promo_ate="2026-10-05")
        self.novo_produto("VODKA", 9000, promo_preco_cent="60,00", promo_de="2026-09-01", promo_ate="2026-09-30")      # acabou
        self.novo_produto("CHOPE", 1000, hora_preco_cent="7,00", hora_ini="18:00", hora_fim="22:30")
        achadas = dados.promocoes_da_hora(self.banco)
        self.assertEqual(self.nomes(achadas), ["GIN", "CHOPE", "RED BULL"])
        self.assertEqual([(o.preco_cent, o.de_cent, o.ate) for o in achadas],
                         [(5000, 10000, "até 05/10"), (700, 1000, "até 22h30"), (1200, 1500, "até 31/10")])
        self.avancar(hours=2)                                              # 23h: a promoção do chope acabou
        self.assertNotIn("CHOPE", self.nomes(dados.promocoes_da_hora(self.banco)))

    def test_mais_pedidos_com_o_preco_de_agora(self):
        cerveja, agua = self.novo_produto("CERVEJA", 800), self.novo_produto("AGUA", 350)
        self.vender(agua, 1)
        self.vender(cerveja, 3)
        lista = dados.mais_vendidos(self.banco)
        self.assertEqual(self.nomes(dados.mais_pedidos(self.banco, lista)), ["CERVEJA", "AGUA"])
        self.banco.executar("UPDATE produtos SET preco_cent = 950 WHERE id = ?", (cerveja,))
        self.assertEqual(dados.mais_pedidos(self.banco, lista)[0].preco_cent, 950)      # com a mesma lista guardada
        self.banco.cfg_set("bandeira2_ativa", "S")
        self.banco.cfg_set("bandeira2_pct", "10")
        self.assertEqual(dados.mais_pedidos(self.banco, lista)[0].preco_cent, 1045)
        self.banco.executar("UPDATE produtos SET ativo = 0 WHERE id = ?", (cerveja,))
        self.assertEqual(self.nomes(dados.mais_pedidos(self.banco, lista)), ["AGUA"])

    def test_o_que_o_caixa_escondeu_dos_botoes_tambem_nao_aparece(self):
        cerveja = self.novo_produto("CERVEJA", 800)
        self.vender(cerveja, 2)
        MaisVendidosController(self.banco).esconder(cerveja)
        self.assertEqual(self.pedidos(), [])

    def test_fumo_nunca_e_anunciado(self):
        """Propaganda de cigarro e de outros produtos de fumo é proibida (Lei 9.294/1996, art. 3º)."""
        grupo = self.banco.inserir("grupos", {"nome": "TABACARIA"})
        sub = self.banco.inserir("subgrupos", {"nome": "DIVERSOS", "grupo_id": grupo})
        fumo = [self.novo_produto("CIGARRO SOLTO", 100), self.novo_produto("Dunhill Carlton", 1200),
                self.novo_produto("ROSH NARGUILE", 1500), self.novo_produto("ISQUEIRO", 500, subgrupo_id=sub),
                self.novo_produto("MAÇO AZUL", 1000, ncm="24022000")]
        limpo = self.novo_produto("RED BULL", 1500)
        for produto in (*fumo, limpo):
            self.vender(produto, 1)
        self.assertEqual(self.nomes(self.pedidos()), ["RED BULL"])
        self.banco.executar("UPDATE produtos SET promo_preco_cent = 50, promo_de = '2026-10-01', promo_ate = '2026-10-31'")
        self.assertEqual(self.nomes(dados.promocoes_da_hora(self.banco)), ["RED BULL"])

    def test_lancamento_de_acerto_nao_e_propaganda(self):
        for nome in ("PREÇO ADICIONAL REDBULL", "FICHA", "SHOW", "DOSE BEEFEATER (SABOR A CONFIRMAR)"):
            self.vender(self.novo_produto(nome, 1000), 1)
        self.assertEqual(self.pedidos(), [])

    def test_gelada_e_atacado_vao_escritos_junto_do_preco(self):
        produto = self.novo_produto("ORIGINAL", 450, preco_gelada_cent="5,00", atacado_qtd="12", preco_atacado_cent="4,00")
        self.vender(produto, 1)
        self.assertEqual(self.pedidos()[0], Oferta(produto, "ORIGINAL", 450, detalhe="gelada 5,00 · levando 12, sai a 4,00 cada"))

    def test_boate_e_hotel_nao_anunciam_os_mais_vendidos_sozinhos(self):
        for chave, escolha in (("willpdv", "promocoes"), ("willhotel", "promocoes"), ("willadega", "produtos"),
                               ("willvariedades", "produtos"), ("willrestaurante", "produtos")):
            with mock.patch.dict(os.environ, {edicao.VARIAVEL: chave}):
                self.assertEqual(dados.vitrine_escolhida(self.banco), escolha, chave)
        self.banco.cfg_set(dados.VITRINE, "produtos")                      # quem pede, tem
        self.assertEqual(dados.vitrine_escolhida(self.banco), "produtos")
        self.assertEqual(dados.vitrine_escolhida(self.banco, "logo"), "logo")

    def test_o_que_a_pessoa_digita_vira_um_endereco_que_o_celular_abre(self):
        for digitado, endereco, texto in (
                ("", "", ""), ("@casaverde", "https://www.instagram.com/casaverde", "Siga a gente no Instagram"),
                ("instagram.com/loja", "https://instagram.com/loja", "Siga a gente no Instagram"),
                ("(11) 98888-7777", "https://wa.me/5511988887777", "Fale com a gente no WhatsApp"),
                ("https://g.page/r/abc/review", "https://g.page/r/abc/review", "Avalie a gente no Google"),
                ("www.loja.com.br", "https://www.loja.com.br", "Aponte a câmera do celular")):
            self.assertEqual(montar_link(digitado), (endereco, texto), digitado)
        self.assertEqual(montar_link("@x", "Entre no grupo"), ("https://www.instagram.com/x", "Entre no grupo"))


class _Monitor:
    def __init__(self, x, largura=1920, altura=1080):
        self.area = QRect(x, 0, largura, altura)

    def geometry(self):
        return self.area


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteMonitor(unittest.TestCase):
    def test_nunca_o_do_caixa(self):
        from src.ui_qt.tela_cliente import escolher_monitor
        caixa, tv, outra = _Monitor(0), _Monitor(1920), _Monitor(3840)
        self.assertIs(escolher_monitor([caixa, tv], caixa, caixa), tv)
        self.assertIs(escolher_monitor([caixa, tv], None, caixa), tv)              # nenhuma janela aberta ainda
        self.assertIsNone(escolher_monitor([caixa, tv], tv, caixa))                # levaram o caixa para a TV: não cobre nenhum
        self.assertIs(escolher_monitor([caixa, tv, outra], tv, caixa), outra)
        self.assertIsNone(escolher_monitor([caixa], caixa, caixa))
        self.assertIsNone(escolher_monitor([], None, None))
        self.assertIsNone(escolher_monitor([tv], None, None))                      # sem saber onde o caixa está, não abre
        self.assertIsNone(escolher_monitor([caixa, _Monitor(0)], caixa, caixa))    # o Windows repetindo a mesma imagem nos dois
        self.assertIs(escolher_monitor([caixa, tv, outra], caixa, caixa, atual=outra), outra)      # não fica pulando
        self.assertIs(escolher_monitor([caixa, tv], caixa, caixa, atual=outra), tv)                # tiraram o cabo dela


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteDesenho(BaseTeste):
    TAMANHOS = ((1920, 1080), (1366, 768), (1024, 768), (800, 480), (1080, 1920), (338, 190), (30, 20))

    @classmethod
    def setUpClass(cls):
        cls.aplicacao = QApplication.instance() or QApplication([])

    def pintar(self, quadro, tamanho, vitrine=None, pagina=0):
        from src.ui_qt.desenho_cliente import Desenho, Vitrine
        imagem = QImage(*tamanho, QImage.Format.Format_RGB32)
        imagem.fill(QColor("#ff00ff"))
        pintor = QPainter(imagem)
        Desenho().pintar(pintor, *tamanho, quadro, vitrine or Vitrine(nome="ADEGA"), pagina)
        self.assertTrue(pintor.end())
        return imagem

    def cenas(self):
        from src.ui_qt.desenho_cliente import Vitrine
        linhas = tuple(Linha(f"PRODUTO DE NOME BEM COMPRIDO NÚMERO {i} COM 750ML", "12", 1250, 15000) for i in range(30))
        ofertas = [Oferta(i, f"PRODUTO {i}", 1200, 1500, "até 31/10", "gelada 13,00") for i in range(8)]
        cheia = Vitrine(ofertas[:2], ofertas, "Aberto até as 4h", ("https://exemplo.com.br", "Siga a gente"), "ADEGA", "18 anos")
        venda = Quadro(fase="venda", linhas=linhas, total_cent=123456789, economia_cent=1500, ajustes=(("Serviço", 900),),
                       pagos=(("Cartão Débito", 5000),) * 9, falta_cent=5000)
        yield venda, cheia, 0
        yield Quadro(fase="venda", linhas=linhas[:1], total_cent=100, nova=0), cheia, 0
        yield Quadro(fase="venda", com_itens=False, titulo="Comanda 118", total_cent=21780, economia_cent=100,
                     ajustes=(("Serviço", 1980),), pagos=(("Pix", 100),), troco_cent=10), cheia, 0
        yield Quadro(fase="pix", pix=PIX, total_cent=23090, com_itens=False), cheia, 0
        yield Quadro(fase="obrigado", troco_cent=6910, total_cent=23090), cheia, 0
        yield Quadro(fase="obrigado", total_cent=23090), Vitrine(nome="ADEGA"), 0
        for pagina in range(len(cheia.paginas)):
            yield Quadro(), cheia, pagina
        yield Quadro(), Vitrine(nome="ADEGA"), 0

    def test_todas_as_cenas_em_todos_os_tamanhos_com_e_sem_logo(self):
        for desenho in (None, logo(fundo=PRETO, letra=DOURADO, detalhe=AZUL), logo(fundo=BRANCO), logo()):
            with mock.patch.object(visual_da_casa, "logo", lambda desenho=desenho: desenho):
                for quadro, vitrine, pagina in self.cenas():
                    for tamanho in self.TAMANHOS:
                        imagem = self.pintar(quadro, tamanho, vitrine, pagina)
                        if tamanho[0] > 40:                                # a tela inteira foi coberta, até os cantos
                            for x, y in ((0, 0), (tamanho[0] - 1, tamanho[1] - 1)):
                                self.assertNotEqual(imagem.pixelColor(x, y).name(), "#ff00ff", (quadro.fase, tamanho))

    def test_a_linha_nova_fica_a_vista_mesmo_com_muitos_itens(self):
        linhas = tuple(Linha(f"ITEM {i}", "1", 100, 100) for i in range(40))
        fim, comeco = (self.pintar(Quadro(fase="venda", linhas=linhas, nova=n, total_cent=4000), (1600, 900)) for n in (39, 2))
        self.assertNotEqual(fim, comeco)
        cor = QColor(visual_da_casa.cores("caixa", "escuro")["linha_nova"]).name()
        for imagem in (fim, comeco):
            self.assertIn(cor, {imagem.pixelColor(70, y).name() for y in range(60, 860, 4)})

    def test_vitrine_so_troca_quando_algo_mudou(self):
        from src.ui_qt.desenho_cliente import Vitrine
        a = Vitrine([Oferta(1, "GIN", 5000, 9000)], [], "Oi", ("", ""), "ADEGA")
        self.assertEqual(a, Vitrine([Oferta(1, "GIN", 5000, 9000)], [], "Oi", ("", ""), "ADEGA"))
        self.assertNotEqual(a, Vitrine([Oferta(1, "GIN", 5500, 9000)], [], "Oi", ("", ""), "ADEGA"))
        sete = Vitrine((), [Oferta(i, "X", 100) for i in range(7)])
        self.assertEqual([len(ofertas) for _, ofertas in sete.paginas], [6])         # sobrou um: não ganha página só dele


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteNoCaixa(BaseTeste):
    """O programa de verdade com um segundo monitor de mentira."""

    @classmethod
    def setUpClass(cls):
        cls.aplicacao = QApplication.instance() or QApplication([])
        cls.aplicacao.setQuitOnLastWindowClosed(False)

    def setUp(self):
        super().setUp()
        from src.ui_qt import app as modulo
        from src.ui_qt import tela_cliente
        from tests.test_qt_caixa import DialogosFalsos
        for chave in ("imprimir_cupom", "imprimir_saida_ao_pagar"):
            self.banco.cfg_set(chave, "N")
        self.banco.cfg_set("pagamento_direto", "S")
        self.programa = modulo.App(self.banco, self.aplicacao)
        self.addCleanup(self.fechar)
        self.programa.iniciar(servicos=False)
        self.assertIsNone(self.programa.segunda_tela)                      # sem serviços (testes, banco em memória) não abre nada
        self.programa.ctx.operador = self.programa.ctx.acesso.autenticar("ADM", "ADM")
        self.programa.principal = modulo.JanelaPrincipal(self.programa)
        self.programa.ctx.turnos.abrir(self.programa.ctx.operador_id, 1, 10000)
        self.cerveja = self.novo_produto("CERVEJA", 800, codigo="71")
        self.idas = []
        ir = mock.patch.object(tela_cliente.TelaCliente, "ir_para", lambda janela, monitor: self.idas.append(monitor))
        ir.start()
        self.addCleanup(ir.stop)
        self.do_caixa, self.tv = _Monitor(0), _Monitor(1920)
        self.ligados = [self.do_caixa, self.tv]
        self.tela = tela_cliente.SegundaTela(self.banco, monitores=lambda: self.ligados)
        self.tela._monitores_do_caixa = lambda: (self.do_caixa, self.do_caixa)
        self.addCleanup(self.tela.parar)
        self.programa.segunda_tela = self.tela
        self.caixa = self.programa.principal.abrir_caixa()
        self.caixa.dialogos = DialogosFalsos()

    def fechar(self):
        self.caixa.venda_id = None
        self.caixa.close()
        self.caixa.deleteLater()
        self.programa.principal.janelas.clear()
        self.programa.finalizar()
        self.aplicacao.aboutToQuit.disconnect(self.programa._ao_sair)
        self.aplicacao.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def ligar(self):
        self.banco.cfg_set(dados.LIGADA, "S")
        self.tela.conferir()
        return self.tela.janela

    def lancar(self, codigo="71", quantidade="2"):
        self.caixa.ent_codigo.setText(codigo)
        self.caixa.ent_qtd.setText(quantidade)
        self.caixa.btn_lancar.click()

    def receber(self, valor):
        self.caixa.ir_para_pagamento()
        self.caixa.ent_valor.setText(valor)
        self.caixa.receber()

    def fase(self):
        return self.tela.janela.quadro.fase

    def test_so_abre_quando_a_loja_liga_e_so_com_outro_monitor(self):
        self.tela.conferir()
        self.assertFalse(self.tela.aberta)
        self.ligar()
        self.assertEqual(self.idas, [self.tv])
        self.ligados.remove(self.tv)                                       # soltaram o cabo
        self.tela.conferir()
        self.assertFalse(self.tela.aberta)
        self.lancar()                                                      # e o caixa vende igual
        self.assertEqual(self.caixa.venda()["total_cent"], 1600)
        self.ligados.append(self.tv)
        self.tela.conferir()
        self.assertTrue(self.tela.aberta)
        self.banco.cfg_set(dados.LIGADA, "N")
        self.tela.conferir()
        self.assertFalse(self.tela.aberta)

    def test_cabo_solto_esconde_na_hora_antes_de_o_windows_mudar_a_janela_de_lugar(self):
        janela = self.ligar()
        janela.show()
        self.tela._monitores_mudaram()
        self.assertTrue(janela.isHidden())

    def test_a_janela_nao_toma_foco_tecla_nem_segura_o_programa_aberto(self):
        janela = self.ligar()
        marcas = janela.windowFlags()
        for marca in (Qt.WindowType.WindowDoesNotAcceptFocus, Qt.WindowType.FramelessWindowHint, Qt.WindowType.WindowStaysOnTopHint):
            self.assertTrue(marcas & marca)
        self.assertTrue(janela.testAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating))
        self.assertFalse(janela.testAttribute(Qt.WidgetAttribute.WA_QuitOnClose))
        self.assertEqual(janela.focusPolicy(), Qt.FocusPolicy.NoFocus)

    def test_venda_troco_e_volta_a_vitrine(self):
        self.ligar()
        self.assertEqual(self.fase(), "vitrine")
        self.lancar()
        self.assertEqual((self.fase(), self.tela.janela.quadro.total_cent), ("venda", 1600))
        self.receber("20")
        self.assertEqual((self.fase(), self.tela.janela.quadro.troco_cent), ("obrigado", 400))
        self.caixa.recarregar()                                            # o caixa vazio não apaga o troco
        self.assertEqual(self.fase(), "obrigado")
        self.lancar()                                                      # o próximo cliente não espera a despedida acabar
        self.assertEqual(self.fase(), "venda")
        self.receber("16")
        self.tela._fim_da_despedida()
        self.assertEqual(self.fase(), "vitrine")

    def test_despedida_vencida_nao_apaga_a_venda_seguinte(self):
        self.ligar()
        self.lancar()
        self.receber("16")
        self.lancar()
        self.tela._fim_da_despedida()
        self.assertEqual(self.fase(), "venda")

    def test_comanda_aparece_ao_receber_e_some_ao_voltar_a_lancar(self):
        self.ligar()
        self.caixa.ent_pos.setText("118")
        self.caixa.chamar_posicao()
        self.lancar()
        self.assertEqual(self.fase(), "vitrine")
        self.caixa._vai_receber(True)
        self.assertEqual((self.fase(), self.tela.janela.quadro.titulo), ("venda", "Comanda 118"))
        self.caixa._vai_receber(False)
        self.assertEqual(self.fase(), "vitrine")
        self.caixa._vai_receber(True)
        self.caixa.ent_pos.setText("119")                                  # outra comanda com o foco ainda no valor
        self.caixa.chamar_posicao()
        self.lancar()
        self.assertEqual(self.fase(), "vitrine")

    def test_o_foco_no_valor_e_no_codigo_avisa_a_tela(self):
        self.ligar()
        self.lancar()
        for campo, recebendo in ((self.caixa.ent_valor, self.caixa.venda_id), (self.caixa.ent_codigo, None),
                                 (self.caixa.cmb_forma, self.caixa.venda_id)):
            self.caixa.eventFilter(campo, QEvent(QEvent.Type.FocusIn))
            self.assertEqual(self.caixa._recebendo_de, recebendo)

    def test_qr_do_pix_fica_ate_o_caixa_dizer(self):
        from src.ui_qt import pix as modulo
        self.ligar()
        self.lancar()
        vistos = []

        class Dialogo:
            cobranca = {"id": 9, "copia_cola": PIX}
            situacao = "aprovado"

            def __init__(janela, *_a, **_k):
                pass

            def exec(janela):
                self.tela.mostrar(Quadro())                                # nada tira o QR enquanto o cliente paga
                vistos.append(self.tela.janela.quadro)
                return 1

        with mock.patch.object(modulo, "DialogoPix", Dialogo):
            self.assertEqual(self.caixa._cobrar_pix(self.caixa.venda_id, 1600), 9)
        self.assertEqual((vistos[0].fase, vistos[0].pix, vistos[0].total_cent), ("pix", PIX, 1600))
        self.caixa.recarregar()
        self.assertEqual(self.fase(), "venda")

    def test_erro_na_tela_do_cliente_nao_atrapalha_a_venda(self):
        self.ligar()
        with mock.patch("src.ui_qt.caixa.quadro_da_venda", side_effect=RuntimeError("quebrou")), \
                mock.patch.object(type(self.caixa), "_registrar_falha") as anotou:
            self.lancar()
            self.lancar()
            self.receber("32")
        self.assertEqual(anotou.call_count, 1)                             # anota uma vez, não a cada produto
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas WHERE status = 'fechada'"), 1)

    def test_erro_no_desenho_nao_vira_janela_de_erro(self):
        janela = self.ligar()
        janela.resize(400, 300)
        with mock.patch.object(janela.desenho, "pintar", side_effect=RuntimeError("quebrou")), \
                self.assertLogs("pdv.tela_cliente", "ERROR") as registro:
            janela.grab()
            janela.grab()
        self.assertEqual(len(registro.records), 1)

    def test_venda_de_treino_nao_aparece_para_o_cliente(self):
        from src.ui_qt.treino import abrir_caixa_treino
        self.ligar()
        treino = abrir_caixa_treino(self.programa.principal)
        vid = treino.ctx.caixa.abrir_balcao()
        treino.ctx.caixa.adicionar_item(vid, treino.ctx.banco.valor("SELECT MIN(id) FROM produtos WHERE ativo = 1"), 1)
        treino.venda_id = vid
        treino.recarregar()
        self.assertGreater(treino.venda()["total_cent"], 0)
        self.assertEqual(self.fase(), "vitrine")
        treino.venda_id = None
        treino.close()

    def test_fechar_o_caixa_volta_a_vitrine_e_trocar_a_logo_repinta(self):
        janela = self.ligar()
        self.lancar()
        self.caixa.dialogos.confirmacoes = [True]
        self.caixa.close()
        self.assertEqual(self.fase(), "vitrine")
        with mock.patch.object(janela.desenho, "vestir") as vestiu:
            self.programa.vestir()
        vestiu.assert_called_once()

    def test_vitrine_acompanha_o_banco_e_gira_so_parada(self):
        janela = self.ligar()
        self.assertEqual(janela.vitrine.paginas, [])
        self.assertFalse(self.tela._paginas.isActive())
        self.novo_produto("GIN", 9000, promo_preco_cent="60,00", promo_de="2026-10-01", promo_ate="2026-10-31")
        self.novo_produto("RUM", 9000, promo_preco_cent="70,00", promo_de="2026-10-01", promo_ate="2026-10-31")
        self.banco.cfg_set(dados.MENSAGEM, "Aberto até as 4h")
        self.tela.conferir()
        self.assertEqual((len(janela.vitrine.paginas), janela.vitrine.mensagem), (2, "Aberto até as 4h"))
        self.assertTrue(self.tela._paginas.isActive())
        self.tela._virar_pagina()
        self.assertEqual(janela.pagina, 1)
        self.tela._virar_pagina()
        self.assertEqual(janela.pagina, 0)
        self.lancar()
        self.assertFalse(self.tela._paginas.isActive())

    def test_foto_trocada_no_cadastro_aparece_trocada(self):
        from src.controllers.foto_produto_controller import FotoProdutoController, preparar
        from tests.test_visual_da_casa import desenhar
        gin = self.novo_produto("GIN", 9000, promo_preco_cent="60,00", promo_de="2026-10-01", promo_ate="2026-10-31")
        fotos = FotoProdutoController(self.banco)
        janela = self.ligar()
        self.assertEqual(janela.vitrine.fotos, {})
        fotos.gravar(gin, preparar(desenhar(fundo=BRANCO)))
        self.tela.conferir()
        antes = janela.vitrine
        self.assertEqual(list(antes.fotos), [gin])
        fotos.gravar(gin, preparar(desenhar(fundo=AZUL)))
        self.tela.conferir()
        self.assertNotEqual(janela.vitrine, antes)
        fotos.remover(gin)
        self.tela.conferir()
        self.assertEqual(janela.vitrine.fotos, {})

    def test_ligar_pelas_configuracoes_vale_na_hora(self):
        configuracoes = self.programa.principal.abrir_configuracoes()
        self.assertTrue(configuracoes.abrir_assunto("tela_cliente"))
        self.assertIsNotNone(configuracoes.amostra_cliente)
        self.assertEqual(configuracoes.lbl_monitor.text(), "Segundo monitor encontrado (1920 × 1080).")
        configuracoes.campos["config"][dados.LINK].setText("@adega")
        self.assertEqual(configuracoes.amostra_cliente._vitrine.link[0], "https://www.instagram.com/adega")
        configuracoes.amostra_cliente.grab()
        configuracoes.campos["config"][dados.LIGADA].setChecked(True)
        self.assertTrue(configuracoes.salvar())
        self.assertTrue(self.tela.aberta)
        self.assertEqual(self.tela.janela.vitrine.link[0], "https://www.instagram.com/adega")
        configuracoes.close()


DOIS_MONITORES = """
import sys
sys.path.insert(0, {raiz!r})
from PySide6.QtWidgets import QApplication, QLineEdit
aplicacao = QApplication([])
from src.database.conexao import BancoDados
from src.ui_qt.tela_cliente import SegundaTela
banco = BancoDados(":memory:")
banco.cfg_set("tela_cliente", "S")
caixa = QLineEdit()
caixa.setGeometry(10, 40, 600, 60)
caixa.show()
tela = SegundaTela(banco, lambda: caixa)
tela.iniciar()
aplicacao.processEvents()
print(tela.janela.screen().name(), *tela.janela.geometry().getRect(), tela.janela.isVisible())
caixa.setGeometry(1400, 40, 600, 60)
aplicacao.processEvents()
tela.conferir()
print(caixa.screen().name(), tela.aberta, tela.situacao()[:15])
caixa.setGeometry(10, 40, 600, 60)
aplicacao.processEvents()
tela.conferir()
print(caixa.screen().name(), tela.janela.screen().name())
tela.parar()
print(tela.aberta)
"""


@unittest.skipIf(QApplication is None or sys.platform == "win32", "Precisa do Qt com monitores simulados")
class TesteDoisMonitoresDeVerdade(unittest.TestCase):
    def test_ocupa_o_outro_monitor_inteiro_e_some_se_o_caixa_for_para_la(self):
        with tempfile.TemporaryDirectory() as pasta:
            arquivo = Path(pasta) / "monitores.json"
            arquivo.write_text(json.dumps({"screens": [
                {"name": nome, "x": x, "y": 0, "width": largura, "height": altura, "logicalDpi": 96, "logicalBaseDpi": 96, "dpr": 1}
                for nome, x, largura, altura in (("caixa", 0, 1366, 768), ("tv", 1366, 1920, 1080))]}), encoding="utf-8")
            saida = subprocess.run([sys.executable, "-c", DOIS_MONITORES.format(raiz=str(RAIZ))], capture_output=True, text=True,
                                   timeout=90, cwd=RAIZ, env={**os.environ, "QT_QPA_PLATFORM": f"offscreen:configfile={arquivo}"})
        self.assertEqual(saida.stdout.splitlines(), ["tv 1366 0 1920 1080 True", "tv False Há outro monito", "caixa tv", "False"],
                         saida.stderr[-2000:])


FOCO_NO_WINDOWS = """
import ctypes, sys, time
sys.path.insert(0, {raiz!r})
from PySide6.QtWidgets import QApplication, QLineEdit
aplicacao = QApplication([])
from src.ui_qt.tela_cliente import TelaCliente
caixa = QLineEdit()
caixa.show()
caixa.activateWindow()
fim = time.time() + 3
while time.time() < fim and not caixa.isActiveWindow():
    aplicacao.processEvents()
tinha = caixa.isActiveWindow()
tela = TelaCliente()
tela.ir_para(aplicacao.primaryScreen())
fim = time.time() + 1
while time.time() < fim:
    aplicacao.processEvents()
ler = ctypes.windll.user32.GetWindowLongPtrW
ler.restype, ler.argtypes = ctypes.c_ssize_t, (ctypes.c_void_p, ctypes.c_int)
estilo = ler(int(tela.winId()), -20)
print(bool(estilo & 0x08000000), bool(estilo & 0x8), tela.isVisible(), tela.geometry() == aplicacao.primaryScreen().geometry(),
      not tinha or (caixa.isActiveWindow() and caixa.hasFocus()))
tela.hide()
"""


@unittest.skipUnless(sys.platform == "win32" and QApplication is not None, "Só no Windows de verdade")
class TesteFocoNoWindows(unittest.TestCase):
    def test_abrir_a_tela_do_cliente_nao_tira_o_leitor_do_caixa(self):
        saida = subprocess.run([sys.executable, "-c", FOCO_NO_WINDOWS.format(raiz=str(RAIZ))], capture_output=True, text=True,
                               timeout=120, cwd=RAIZ, env={**os.environ, "QT_QPA_PLATFORM": "windows"})
        self.assertEqual(saida.stdout.strip(), "True True True True True", saida.stderr[-2000:])


if __name__ == "__main__":
    unittest.main()
