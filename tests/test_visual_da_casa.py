"""O visual de cada loja: a cor tirada da logo, a logo guardada no banco, as telas que se repintam e a troca pela retaguarda."""
import base64
import io
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image, ImageDraw

from src.controllers.config_controller import ConfigController
from src.controllers.retaguarda_controller import RetaguardaController
from src.core import cores_da_casa, edicao, identidade_visual as identidade, marca, visual_da_casa
from src.core.cores_da_casa import Cor, contraste, paleta
from src.sync import retaguarda
from tests.base import BaseTeste
from tests.test_notas_dono import _Ponte
from tests.test_painel_dono import BaseNuvem, nuvem

try:
    from backend import retaguarda as nuvem_retaguarda
except (ImportError, RuntimeError):                          # pragma: no cover
    nuvem_retaguarda = None
try:
    from PySide6.QtWidgets import QApplication
except ImportError:                                          # pragma: no cover
    QApplication = None

PARES = {
    "tema": (("texto", "fundo"), ("texto", "painel"), ("texto", "campo"), ("texto", "controle"), ("suave", "painel"),
             ("texto_acao", "acao"), ("texto_acao", "sobre_acao"), ("destaque", "painel"), ("texto_selecao", "selecao"),
             ("perigo", "painel"), ("perigo", "fundo_perigo"), ("alerta", "painel"), ("inativo", "fundo_inativo")),
    "caixa": (("texto", "quadro"), ("texto", "campo"), ("texto", "cartao"), ("suave", "quadro"), ("mudo", "cartao"),
              ("sobre_marca", "acao"), ("sobre_marca", "sobre_botao"), ("texto", "selecao"), ("verde", "quadro"),
              ("ambar", "fundo"), ("vermelho", "cartao"), ("rosa", "cartao"), ("azul", "cartao"), ("resumo_total", "resumo"),
              ("resumo_troco", "resumo"), ("resumo_texto", "resumo"), ("detalhe", "quadro"), ("linha_nova_texto", "linha_nova"))}


def desenhar(fundo=(0, 0, 0, 0), letra=(200, 40, 40, 255), detalhe=None, tamanho=(600, 400)) -> bytes:
    """Uma logo de mentira: um retângulo com uma faixa embaixo, no meio do fundo."""
    imagem = Image.new("RGBA", tamanho, fundo)
    pincel = ImageDraw.Draw(imagem)
    largura, altura = tamanho
    pincel.rectangle((largura * 0.3, altura * 0.3, largura * 0.7, altura * 0.55), fill=letra)
    pincel.rectangle((largura * 0.3, altura * 0.6, largura * 0.7, altura * 0.7), fill=detalhe or letra)
    saida = io.BytesIO()
    imagem.save(saida, format="PNG")
    return saida.getvalue()


def logo(**muda) -> identidade.Logo:
    return identidade.analisar(identidade.preparar_para_tela(desenhar(**muda)))


PRETO, BRANCO, DOURADO, AZUL = (6, 6, 8, 255), (255, 255, 255, 255), (214, 166, 60, 255), (30, 90, 210, 255)


class TesteCores(unittest.TestCase):
    def test_da_para_ler_com_qualquer_cor_nos_dois_modos(self):
        for matiz in range(0, 360, 10):
            for forca in (0.0, 0.3, 0.7, 1.0):
                for apoio in (None, Cor((matiz + 120) % 360), Cor((matiz + 200) % 360, 0.5)):
                    pronta = paleta(Cor(matiz, forca), apoio)
                    for parte, pares in PARES.items():
                        for modo in ("escuro", "claro"):
                            for letra, fundo in pares:
                                valor = contraste(pronta[parte][modo][letra], pronta[parte][modo][fundo])
                                if valor < 4.5:
                                    self.fail(f"{parte}/{modo}: {letra} em {fundo} tem {valor:.2f} (matiz {matiz}, {forca}, {apoio})")

    def test_a_paleta_tem_exatamente_as_cores_que_as_telas_usam(self):
        from src.ui_qt import painel_mesas, tema
        for chave, (_, cor) in cores_da_casa.PRONTAS.items():
            pronta = paleta(cor)
            for modo in ("escuro", "claro"):
                self.assertEqual(set(pronta["tema"][modo]), set(tema._CORES), (chave, modo))
                self.assertEqual(set(pronta["caixa"][modo]), set(painel_mesas.CORES[modo]), (chave, modo))

    def test_total_e_troco_nao_se_confundem_no_verde(self):
        verde = paleta(cores_da_casa.PRONTAS["verde"][1])["caixa"]["escuro"]
        self.assertGreater(contraste(verde["resumo_total"], "#000000"), contraste(verde["resumo_troco"], "#000000") + 3)
        self.assertNotEqual(paleta(cores_da_casa.PRONTAS["dourado"][1])["caixa"]["escuro"]["resumo_total"], verde["resumo_total"])

    def test_cor_da_logo(self):
        def da(**muda):
            achada = logo(**muda)
            return achada.cor, achada.apoio
        cor, apoio = da(fundo=PRETO, letra=DOURADO)
        self.assertTrue(70 < cor.matiz < 100 and cor.forca > 0.9, cor)       # dourado de verdade, não bege
        self.assertIsNone(apoio)
        cor, _ = da(fundo=BRANCO, letra=(200, 30, 35, 255), detalhe=(20, 20, 20, 255))
        self.assertTrue(cor.matiz < 40, cor)                                 # o preto e o branco da logo não contam
        self.assertEqual(da(fundo=BRANCO, letra=(20, 20, 20, 255)), (cores_da_casa.PRONTAS["prata"][1], None))
        cor, apoio = da(fundo=PRETO, letra=AZUL, detalhe=DOURADO)
        self.assertTrue(70 < cor.matiz < 100 and 240 < apoio.matiz < 280, (cor, apoio))     # a luminosa vai para o botão


class ComPasta:
    """O arquivo do cupom de cada teste numa pasta dele, nunca na do programa."""

    def usar_pasta(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.pasta = Path(pasta.name)
        raiz = patch("src.core.identidade_visual.RAIZ", self.pasta)
        raiz.start()
        self.addCleanup(raiz.stop)


class TesteLogo(ComPasta, BaseTeste):
    def setUp(self):
        super().setUp()
        self.usar_pasta()
        self.config = ConfigController(self.banco)

    def arquivo(self, nome="logo.png", **muda) -> str:
        caminho = self.pasta / nome
        caminho.write_bytes(desenhar(**muda))
        return str(caminho)

    def test_o_que_ha_em_volta_do_desenho(self):
        self.assertEqual(logo().fundo, "")
        self.assertEqual(logo(fundo=BRANCO).fundo, "#ffffff")
        self.assertTrue(logo(fundo=PRETO, letra=DOURADO).fundo_escuro())
        self.assertFalse(logo(fundo=(190, 20, 30, 255), letra=BRANCO).fundo_escuro())
        self.assertTrue(logo(letra=BRANCO).clara)
        self.assertFalse(logo(fundo=BRANCO, letra=(20, 20, 20, 255)).clara)
        foto = Image.linear_gradient("L").resize((300, 200)).convert("RGB")
        saida = io.BytesIO()
        foto.save(saida, format="JPEG")
        self.assertEqual(identidade.analisar(identidade.preparar_para_tela(saida.getvalue())).fundo, "foto")

    def test_a_da_tela_e_aparada_grande_e_guarda_a_transparencia(self):
        pronta = Image.open(io.BytesIO(identidade.preparar_para_tela(desenhar(tamanho=(3000, 2000)))))
        self.assertEqual(max(pronta.size), 900)
        self.assertLess(pronta.getpixel((0, 0))[3], 60)
        cheio = pronta.getbbox()
        self.assertGreater((cheio[2] - cheio[0]) / pronta.width, 0.8)         # o desenho ocupava 40% da largura
        ruido = Image.effect_noise((1600, 1600), 90).convert("RGB")           # foto que não comprime: cabe mesmo assim
        saida = io.BytesIO()
        ruido.save(saida, format="JPEG", quality=90)
        self.assertLessEqual(len(identidade.preparar_para_tela(saida.getvalue())), identidade.LIMITE_NO_BANCO)

    def test_salvar_trocar_e_tirar(self):
        self.config.salvar_loja({"logotipo": self.arquivo()})
        primeira = identidade.logo_da_loja(self.banco)
        self.assertIsNotNone(primeira)
        self.assertTrue(Path(self.config.loja()["logotipo"]).is_file())       # o BMP do cupom continua existindo
        self.config.salvar_loja({"telefone": "11 99999-0000"})                # mexer em outro campo não toca na logo
        self.assertIs(identidade.logo_da_loja(self.banco), primeira)
        self.config.trocar_logotipo(desenhar(letra=DOURADO))
        self.assertNotEqual(identidade.logo_da_loja(self.banco).digital, primeira.digital)
        self.config.salvar_loja({"logotipo": ""})
        self.assertIsNone(identidade.logo_da_loja(self.banco))
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM loja_imagens"), 0)

    def test_imagem_ruim_nao_troca_nada(self):
        self.config.salvar_loja({"logotipo": self.arquivo()})
        antes = self.config.loja()["logotipo"], identidade.logo_da_loja(self.banco).digital
        for ruim in (b"", b"nao e imagem", b"GIF89a" + b"0" * 60):
            with self.assertRaises(identidade.ErroNegocio):
                self.config.trocar_logotipo(ruim)
        self.assertEqual((self.config.loja()["logotipo"], identidade.logo_da_loja(self.banco).digital), antes)

    def test_banco_levado_para_outro_computador_refaz_o_arquivo_do_cupom(self):
        self.config.salvar_loja({"logotipo": self.arquivo()})
        cor = identidade.logo_da_loja(self.banco).cor
        Path(self.config.loja()["logotipo"]).unlink()
        self.banco.executar("UPDATE loja SET logotipo = 'C:\\outro\\pc\\logo.bmp'")
        self.banco.executar("UPDATE loja_imagens SET arquivo = 'C:\\outro\\pc\\logo.bmp'")
        identidade.cuidar_da_logo(self.banco)
        self.assertTrue(Path(self.config.loja()["logotipo"]).is_file())
        self.assertEqual(identidade.logo_da_loja(self.banco).cor, cor)

    def test_logo_de_antes_desta_versao_passa_a_morar_no_banco(self):
        antiga = identidade.importar_logotipo(self.arquivo(fundo=BRANCO), self.banco)
        self.banco.executar("UPDATE loja SET logotipo = ?", (antiga,))
        self.assertIsNotNone(identidade.logo_da_loja(self.banco))             # já aparece, lida do arquivo
        identidade.cuidar_da_logo(self.banco)
        self.assertEqual(self.banco.valor("SELECT arquivo FROM loja_imagens"), antiga)
        # Voltou para a versão anterior do programa e trocou a logo por lá: ela só conhece o arquivo, e é ele que vale.
        outra = identidade.importar_logotipo(self.arquivo("nova.png", fundo=BRANCO, letra=AZUL), self.banco)
        self.banco.executar("UPDATE loja SET logotipo = ?", (outra,))
        self.assertTrue(230 < identidade.logo_da_loja(self.banco).cor.matiz < 290)
        identidade.cuidar_da_logo(self.banco)
        self.assertEqual(self.banco.valor("SELECT arquivo FROM loja_imagens"), outra)

    def test_sem_logo_ou_com_arquivo_sumido_nada_quebra(self):
        identidade.cuidar_da_logo(self.banco)
        self.assertIsNone(identidade.logo_da_loja(self.banco))
        self.banco.executar("UPDATE loja SET logotipo = ?", (str(self.pasta / "sumiu.bmp"),))
        identidade.cuidar_da_logo(self.banco)
        self.assertIsNone(identidade.logo_da_loja(self.banco))
        quebrada = self.pasta / "quebrada.bmp"
        quebrada.write_bytes(b"nada")
        self.banco.executar("UPDATE loja SET logotipo = ?", (str(quebrada),))
        identidade.cuidar_da_logo(self.banco)
        self.assertIsNone(identidade.logo_da_loja(self.banco))

    def test_escolha_da_cor(self):
        verde = paleta(cores_da_casa.PRONTAS["verde"][1])["tema"]["escuro"]
        visual_da_casa.vestir(self.banco)
        self.assertEqual(visual_da_casa.cores("tema", "escuro"), verde)       # loja sem logo e sem escolha
        self.config.trocar_logotipo(desenhar(fundo=PRETO, letra=DOURADO))
        antes = visual_da_casa.assinatura()
        visual_da_casa.vestir(self.banco)
        self.assertNotEqual(visual_da_casa.assinatura(), antes)
        self.assertNotEqual(visual_da_casa.cores("tema", "escuro"), verde)
        for escolha, esperada in (("roxo", paleta(cores_da_casa.PRONTAS["roxo"][1])["caixa"]["claro"]), ("classica", {})):
            self.config.salvar_config({"cor_da_casa": escolha})
            visual_da_casa.vestir(self.banco)
            self.assertEqual(visual_da_casa.cores("caixa", "claro"), esperada)
        self.assertIsNotNone(visual_da_casa.logo())                           # quem quer as cores de antes continua com a logo
        self.banco.cfg_set("cor_da_casa", "cor-que-nao-existe")
        visual_da_casa.vestir(self.banco)
        self.assertTrue(visual_da_casa.cores("caixa", "claro"))

    def test_marca_exclusiva_vale_mais_e_tira_a_escolha_da_tela(self):
        self.banco.cfg_set("cor_da_casa", "roxo")
        visual_da_casa.vestir(self.banco)
        desenho = self.pasta / "marca"
        desenho.mkdir()
        (desenho / "logo.png").write_bytes(desenhar(letra=DOURADO))
        propria = marca.Marca("ea", "digital1", "E&A", "E&A", "", {"escuro": {"acao": "#f2b81c"}, "claro": {}},
                              {"escuro": {"acao": "#f2b81c"}, "claro": {}}, desenho)
        with patch.object(marca, "atual", return_value=propria):
            self.assertEqual(visual_da_casa.cores("tema", "escuro"), {"acao": "#f2b81c"})
            self.assertEqual(visual_da_casa.assinatura(), "digital1")
            self.assertEqual(visual_da_casa.logo().fundo, "")
            self.assertIn("cor_da_casa", edicao.ocultas_agora(self.banco))
        self.assertNotIn("cor_da_casa", edicao.ocultas_agora(self.banco))


class TesteRetaguardaNoCaixa(ComPasta, BaseTeste):
    """A mesma troca, pedida pelo celular do dono ou pela central."""

    def setUp(self):
        super().setUp()
        self.usar_pasta()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.controle = RetaguardaController(self.banco)

    def aplicar(self, ident, **dados):
        return self.controle.aplicar({"id": ident, "tipo": "loja.logotipo", "dados": dados, "resumo": "Logo", "autor": "dono"})

    def test_envia_mostra_a_miniatura_e_tira(self):
        self.assertEqual(self.controle.esquema()["logo"], {"miniatura": ""})
        imagem = base64.b64encode(desenhar(letra=DOURADO)).decode()
        self.assertEqual(self.aplicar(1, origem="arquivo", imagem_b64=imagem)["situacao"], "aplicado")
        miniatura = self.controle.esquema()["logo"]["miniatura"]
        self.assertTrue(miniatura.startswith("data:image/png;base64,"))
        self.assertLess(len(miniatura), 20_000)
        self.assertEqual(self.controle.esquema()["logo"]["miniatura"], miniatura)       # estável: não reenvia o espelho à toa
        for ident, ruim in enumerate(({"origem": "arquivo", "imagem_b64": "@@"}, {"origem": "arquivo"}, {"origem": "link"}), 2):
            self.assertEqual(self.aplicar(ident, **ruim)["situacao"], "recusado", ruim)
        self.assertIsNotNone(identidade.logo_da_loja(self.banco))
        self.assertEqual(self.aplicar(9, origem="remover")["situacao"], "aplicado")
        self.assertIsNone(identidade.logo_da_loja(self.banco))
        self.assertIn("cor_da_casa", {c["chave"] for c in self.controle.esquema()["config"]["campos"]})


@unittest.skipIf(nuvem_retaguarda is None, "fastapi não instalado")
class TesteRetaguardaPelaNuvem(ComPasta, BaseNuvem):
    """Do celular do dono até a tela: a página manda, o caixa aplica e a nuvem não guarda a imagem."""

    def setUp(self):
        super().setUp()
        self.usar_pasta()
        with nuvem.SessionLocal() as db:
            db.query(nuvem_retaguarda.RetaguardaEspelho).delete()
            db.query(nuvem_retaguarda.RetaguardaComando).delete()
            db.commit()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.dono, self.ponte = self.entrar(), _Ponte(self.http)

    def pedir(self, **dados):
        return self.http.post("/v1/painel/retaguarda/comandos", headers=self.dono,
                              json={"tipo": "loja.logotipo", "dados": dados, "resumo": "Logo da loja"})

    def test_troca_de_ponta_a_ponta(self):
        retaguarda.sincronizar(self.banco, self.ponte)
        imagem = base64.b64encode(desenhar(fundo=PRETO, letra=DOURADO, tamanho=(900, 900))).decode()
        r = self.pedir(origem="arquivo", imagem_b64=imagem)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertNotIn(imagem[:60], r.text)                                 # a página não recebe a imagem de volta
        self.assertEqual(retaguarda.sincronizar(self.banco, self.ponte, forcar=True)["aplicados"], 1)
        self.assertIsNotNone(identidade.logo_da_loja(self.banco))
        with nuvem.SessionLocal() as db:
            comando = db.query(nuvem_retaguarda.RetaguardaComando).one()
            self.assertEqual((comando.situacao, json.loads(comando.dados)["imagem_b64"]), ("aplicado", ""))
        esquema = self.http.get("/v1/painel/retaguarda", headers=self.dono).json()["esquema"]
        self.assertTrue(esquema["logo"]["miniatura"].startswith("data:image/png"))
        cor = next(c for c in esquema["config"]["campos"] if c["chave"] == "cor_da_casa")
        self.assertEqual((cor["assunto"], cor["opcoes"][0][0]), ("aparencia", "auto"))

    def test_recusas_da_nuvem(self):
        self.assertEqual(self.pedir(origem="remover").status_code, 409)        # a loja nem ligou a retaguarda
        with patch.object(RetaguardaController, "_logo_publica", return_value=None):
            retaguarda.sincronizar(self.banco, self.ponte)
        r = self.pedir(origem="remover")                                      # caixa de antes desta versão
        self.assertEqual(r.status_code, 409)
        self.assertIn("Atualize", r.json()["detail"])
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)
        for dados in ({"origem": "arquivo"}, {"origem": "link", "imagem_b64": "aaaa"}, {"origem": "remover", "imagem_b64": "aaaa"}):
            self.assertEqual(self.pedir(**dados).status_code, 422, dados)
        self.assertEqual(self.pedir(origem="arquivo", imagem_b64="a" * 500_000).status_code, 413)


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteTelas(ComPasta, BaseTeste):
    @classmethod
    def setUpClass(cls):
        cls.aplicacao = QApplication.instance() or QApplication([])
        cls.aplicacao.setQuitOnLastWindowClosed(False)

    def setUp(self):
        super().setUp()
        self.usar_pasta()
        from src.ui_qt import app as modulo, tema
        self.addCleanup(tema.aplicar, self.aplicacao)
        self.programa = modulo.App(self.banco, self.aplicacao)
        self.addCleanup(self.fechar)
        self.programa.iniciar(servicos=False)
        self.config = self.programa.ctx.config
        self.config.cadastrar_loja({"nome_fantasia": "Casa Verde"})

    def fechar(self):
        from PySide6.QtCore import QCoreApplication, QEvent
        principal = self.programa.principal
        for janela in list(principal.janelas.values()) if principal is not None else ():
            janela.venda_id = None
            janela.close()
            janela.deleteLater()
        self.programa.finalizar()
        self.aplicacao.aboutToQuit.disconnect(self.programa._ao_sair)
        self.aplicacao.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)

    def menu(self):
        from src.ui_qt.app import JanelaPrincipal
        self.programa.ctx.operador = self.programa.ctx.acesso.autenticar("ADM", "ADM")
        self.programa.principal = JanelaPrincipal(self.programa)
        return self.programa.principal

    def test_logo_chega_com_tudo_aberto(self):
        entrada, menu = self.programa.login, self.menu()
        caixa = menu.abrir_caixa()
        self.assertTrue(menu.logo_loja.isHidden())
        self.assertTrue(caixa.logo_loja.isHidden())
        self.assertIsNone(caixa.marca_dagua)
        self.assertFalse(self.programa.conferir_marca())                      # nada mudou: não repinta
        self.config.trocar_logotipo(desenhar(fundo=PRETO, letra=DOURADO))     # veio da retaguarda
        self.assertTrue(self.programa.conferir_marca())
        dourado = visual_da_casa.cores("caixa", "escuro")["acao"]
        self.assertIn(dourado, caixa.styleSheet())
        self.assertIn(visual_da_casa.cores("tema", "escuro")["acao"], self.aplicacao.styleSheet())
        self.assertFalse(caixa.logo_loja.pixmap().isNull())
        self.assertIsNotNone(caixa.marca_dagua)
        self.assertFalse(menu.logo_loja.pixmap().isNull())
        for capa in (entrada.capa, menu.capa):
            self.assertTrue(capa.tem_logo())
            capa.resize(380, 460)
            self.assertFalse(capa.grab().isNull())
        self.assertNotIn("Casa Verde • Casa Verde", menu.windowTitle())
        self.assertIn("WillPDV", menu.windowTitle())                          # sem exclusividade: o nome do programa fica
        self.banco.cfg_set("caixa_papel_de_parede", "N")                      # tirou só o desenho do fundo
        self.programa.vestir()
        self.assertIsNone(caixa.marca_dagua)
        self.assertFalse(caixa.logo_loja.pixmap().isNull())
        self.config.trocar_logotipo(None)
        self.assertTrue(self.programa.conferir_marca())
        self.assertTrue(caixa.logo_loja.pixmap().isNull())

    def test_logo_de_todo_tipo_cabe_na_capa_e_no_alto_do_caixa(self):
        from PySide6.QtGui import QColor
        from PySide6.QtWidgets import QLabel
        from src.ui_qt import tema
        capa = tema.CapaBalcao(vertical=True)
        self.addCleanup(capa.deleteLater)
        capa.resize(400, 470)
        verde_escuro = (10, 42, 26, 255)
        for fundo, letra in (((0, 0, 0, 0), DOURADO), ((0, 0, 0, 0), (12, 12, 12, 255)), (BRANCO, AZUL), (PRETO, DOURADO),
                             (verde_escuro, BRANCO), ((190, 20, 30, 255), BRANCO)):
            with self.subTest(fundo=fundo, letra=letra):
                desenho = logo(fundo=fundo, letra=letra)
                with patch.object(visual_da_casa, "logo", return_value=desenho):
                    capa.recarregar()
                imagem = capa.grab().toImage()
                # O que é da logo aparece na capa: a letra dela, ou a placa clara quando ela é preta e recortada.
                meio = imagem.pixelColor(200, 160)
                self.assertGreater(abs(meio.lightness() - QColor(capa.FUNDO).lightness()), 20 if letra[0] > 20 else -1)
                canto = imagem.pixelColor(200, 460)
                self.assertLess(canto.lightness(), 60)                        # o nome da loja, branco, continua legível
                for tela in ("#141417", "#ffffff"):
                    rotulo = QLabel()
                    self.assertTrue(tema.por_logo(rotulo, desenho, 176, 54, tela))
                    self.assertTrue(0 < rotulo.pixmap().height() <= 54 and rotulo.pixmap().width() <= 176)

    def test_configuracoes_mostram_a_amostra_e_pintam_ao_salvar(self):
        menu = self.menu()
        caixa, janela = menu.abrir_caixa(), menu.abrir_configuracoes()
        janela.abrir_assunto("aparencia")
        cor = janela.campos["config"]["cor_da_casa"]
        self.assertFalse(any(cor.itemIcon(i).isNull() for i in range(cor.count())))
        antes = janela.amostra.grab().toImage()
        cor.setCurrentIndex(cor.findData("vermelho"))
        self.assertNotEqual(janela.amostra.grab().toImage(), antes)           # aparece antes de salvar...
        self.assertNotIn(paleta(cores_da_casa.PRONTAS["vermelho"][1])["caixa"]["escuro"]["acao"], caixa.styleSheet())
        self.assertTrue(janela.salvar())                                      # ...e só vale depois
        self.assertIn(paleta(cores_da_casa.PRONTAS["vermelho"][1])["caixa"]["escuro"]["acao"], caixa.styleSheet())
        self.assertIn("já mudou", janela.mensagem.text())
        self.assertFalse(self.programa.conferir_marca())                      # já pintado: o relógio não repete

    def test_logo_escolhida_aparece_na_amostra_antes_de_salvar(self):
        janela = self.menu().abrir_configuracoes()
        arquivo = self.pasta / "minha.png"
        arquivo.write_bytes(desenhar(fundo=PRETO, letra=DOURADO))
        antes = janela.amostra.grab().toImage()
        with patch("src.ui_qt.configuracoes.QFileDialog.getOpenFileName", return_value=(str(arquivo), "")):
            janela.btn_logo.click()
        self.assertNotEqual(janela.amostra.grab().toImage(), antes)
        self.assertIsNone(visual_da_casa.logo())
        self.assertTrue(janela.salvar())
        self.assertIsNotNone(visual_da_casa.logo())

    def test_repintar_nao_joga_fora_o_que_esta_sendo_digitado(self):
        janela = self.menu().abrir_configuracoes()
        janela.campos["loja"]["telefone"].setText("11 98888-7777")
        self.config.trocar_logotipo(desenhar())
        self.assertTrue(self.programa.conferir_marca())
        self.assertEqual(janela.campos["loja"]["telefone"].text(), "11 98888-7777")

    def test_comanda_aberta_fica_no_tom_da_tela_e_o_que_pede_atencao_tem_cor(self):
        from src.ui_qt.painel_mesas import ESTADOS, estados
        for modo in ("escuro", "claro"):
            novos = estados(modo)
            self.assertEqual(novos["consumindo"]["fundo"], visual_da_casa.cores("caixa", modo)["cartao"])
            self.assertEqual({k: v for k, v in novos.items() if k != "consumindo"},
                             {k: v for k, v in ESTADOS[modo].items() if k != "consumindo"})
            self.assertGreaterEqual(contraste(novos["consumindo"]["texto"], novos["consumindo"]["fundo"]), 4.5)
        self.banco.cfg_set("cor_da_casa", "classica")
        visual_da_casa.vestir(self.banco)
        self.assertEqual(estados("escuro"), ESTADOS["escuro"])


if __name__ == "__main__":
    unittest.main()
