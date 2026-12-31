"""Marca exclusiva do cliente: nuvem (backend/marcas.py), caixa (src/core/marca.py), janelas e página do painel."""
import base64
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core import marca
from tests.base import BaseTeste
from tests.test_painel_dono import BaseNuvem, TestClient, cabecalho, nuvem

try:
    from backend import central_fornecedor, grupos, marcas
except (ImportError, RuntimeError):
    marcas = None
try:
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

RAIZ = Path(__file__).resolve().parents[1]


def _luz(cor: str) -> float:
    partes = []
    for i in (1, 3, 5):
        c = int(cor[i:i + 2], 16) / 255
        partes.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * partes[0] + 0.7152 * partes[1] + 0.0722 * partes[2]


def contraste(a: str, b: str) -> float:
    claro, escuro = sorted((_luz(a), _luz(b)), reverse=True)
    return (claro + 0.05) / (escuro + 0.05)


class PastaDaMarca:
    """Cada teste com a pasta de dados dele: a marca nunca encosta na pasta de quem está programando."""

    def usar_pasta(self):
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        ambiente = patch.dict(os.environ, {"PDV_DB": str(Path(pasta.name) / "loja.db")})
        ambiente.start()
        self.addCleanup(self.esquecer)
        self.addCleanup(ambiente.stop)
        self.esquecer()
        return Path(pasta.name).resolve()

    @staticmethod
    def esquecer():
        marca._memoria.update(marca=None, lida=False, sinal=None)


@unittest.skipIf(marcas is None, "fastapi não instalado")
class TesteCatalogo(unittest.TestCase):
    def test_desenhos_existem_e_a_digital_e_estavel(self):
        for chave in marcas.MARCAS:
            for desenho in marcas.DESENHOS.values():
                self.assertTrue(marcas._arquivo(chave, desenho).is_file(), (chave, desenho))
            self.assertEqual(marcas.digital(chave), marcas.digital(chave))
        self.assertNotEqual(marcas.digital("ea"), marcas.digital("ea2"))       # a logo da loja 2 é outra

    def test_cores_conhecidas_e_letra_legivel(self):
        from src.ui_qt import painel_mesas, tema
        css = (RAIZ / "backend" / "painel_web" / "estilo.css").read_text(encoding="utf-8")
        pares_tema = (("texto", "fundo"), ("texto", "painel"), ("texto", "campo"), ("texto", "controle"), ("suave", "painel"),
                      ("texto_acao", "acao"), ("texto_acao", "sobre_acao"), ("destaque", "painel"),
                      ("texto_selecao", "selecao"), ("perigo", "painel"), ("perigo", "fundo_perigo"), ("alerta", "painel"),
                      ("inativo", "fundo_inativo"))
        pares_caixa = (("texto", "quadro"), ("texto", "campo"), ("texto", "cartao"), ("suave", "quadro"), ("mudo", "cartao"),
                       ("sobre_marca", "acao"), ("sobre_marca", "sobre_botao"), ("texto", "selecao"), ("verde", "quadro"),
                       ("ambar", "fundo"), ("vermelho", "cartao"), ("rosa", "cartao"), ("resumo_total", "resumo"),
                       ("resumo_troco", "resumo"), ("resumo_texto", "resumo"), ("detalhe", "quadro"))
        pares_painel = (("texto", "fundo"), ("texto", "superficie"), ("texto-suave", "superficie"), ("sobre-verde", "verde"),
                        ("sobre-verde", "verde-escuro"), ("sobre-marca", "marca"), ("verde-medio", "superficie"),
                        ("marca", "topo"), ("marca", "cartao-2"), ("nav-texto", "topo"), ("marca", "nav-ativa"))
        for chave, m in marcas.MARCAS.items():
            for modo in ("escuro", "claro"):
                cores = m["cores"]
                self.assertEqual(set(cores["tema"][modo]) - set(tema._CORES), set(), (chave, modo))
                self.assertEqual(set(cores["caixa"][modo]) - set(painel_mesas.CORES[modo]), set(), (chave, modo))
                for nome in cores["painel"][modo]:
                    self.assertIn(f"--{nome}:", css, (chave, modo, nome))
                for parte, pares in (("tema", pares_tema), ("caixa", pares_caixa), ("painel", pares_painel)):
                    for letra, fundo in pares:
                        with self.subTest(marca=chave, modo=modo, parte=parte, letra=letra, fundo=fundo):
                            self.assertGreaterEqual(contraste(cores[parte][modo][letra], cores[parte][modo][fundo]), 4.5)

    def test_marca_da_rede_so_quando_e_uma_familia(self):
        self.assertEqual(marcas.da_rede(["ea2", "ea2", None]), "ea")
        self.assertEqual(marcas.da_rede(["ea", "ea2"]), "ea")
        self.assertEqual(marcas.da_rede([None, "", "inventada"]), "")


class TesteMarcaNoCaixa(PastaDaMarca, unittest.TestCase):
    def setUp(self):
        self.pasta = self.usar_pasta()

    def bloco(self, **muda):
        from PIL import Image
        import io
        saida = io.BytesIO()
        Image.new("RGBA", (64, 48), (200, 120, 0, 255)).save(saida, format="PNG")
        png = base64.b64encode(saida.getvalue()).decode()
        return {"chave": "ea2", "digital": "abc123", "nome": "E&A Superações", "curto": "E&A", "frase": "Adega",
                "tema": {"escuro": {"acao": "#F2B81C"}, "claro": {}}, "caixa": {"escuro": {"acao": "#f2b81c"}, "claro": {}},
                "logo": png, "icone": png, **muda}

    def test_guarda_le_e_tira(self):
        self.assertIsNone(marca.atual())
        self.assertEqual(marca.nome(), "WillPDV")
        self.assertEqual(marca.para_envio(), {"marca": ""})
        self.assertFalse(marca.anotar_resposta({"recado": {}}))                 # nuvem antiga: não mexe
        self.assertTrue(marca.anotar_resposta({"marca": self.bloco()}))
        self.assertTrue(marca.mudou())
        self.assertEqual(marca.para_envio(), {"marca": "abc123"})               # já conta a nova à nuvem
        self.assertEqual((marca.nome(), marca.cores("tema", "escuro")), ("E&A Superações", {"acao": "#f2b81c"}))
        self.assertTrue(Path(marca.atual().logo).is_file())
        self.assertEqual(marca.atual().pasta, self.pasta / "marca")
        self.assertTrue(marca.anotar_resposta({"marca": None}))
        self.assertTrue(marca.mudou())
        self.assertEqual(marca.para_envio(), {"marca": ""})
        self.assertFalse(marca.anotar_resposta({"marca": None}))                # já não tinha: nada mudou

    def test_so_entra_o_que_e_seguro(self):
        for ruim in ({"logo": "isto não é base64"}, {"logo": base64.b64encode(b"GIF89a" + b"0" * 60).decode()},
                     {"nome": ""}, {"digital": ""}):
            self.assertFalse(marca.anotar_resposta({"marca": self.bloco(**ruim)}), ruim)
        self.assertFalse((self.pasta / "marca" / "marca.json").exists())
        gigante = base64.b64encode(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR" + (9000).to_bytes(4, "big") * 2 + b"0" * 40).decode()
        self.assertFalse(marca.anotar_resposta({"marca": self.bloco(logo=gigante)}))
        self.assertTrue(marca.anotar_resposta({"marca": self.bloco(
            nome="E&A <b>\n Superações", tema={"escuro": {"acao": "red; } QWidget { color: red", "fundo": "#000"}, "claro": 3})}))
        marca.recarregar()
        self.assertEqual(marca.nome(), "E&A b Superações")
        self.assertEqual(marca.cores("tema", "escuro"), {})                     # nada que não seja #rrggbb vai para o estilo
        self.assertEqual(marca.cores("tema", "claro"), {})

    def test_arquivo_estragado_volta_ao_padrao(self):
        marca.anotar_resposta({"marca": self.bloco()})
        (self.pasta / "marca" / "marca.json").write_text("{", encoding="utf-8")
        self.assertIsNone(marca.recarregar())
        self.assertEqual(marca.nome(), "WillPDV")

    def test_atalho_nasce_uma_vez_e_o_nome_nao_vira_comando(self):
        from src.hardware import atalho_windows
        marca.anotar_resposta({"marca": self.bloco(nome='E&A $(calc) "x"')})
        marca.recarregar()
        chamadas = []

        class Pronto:
            returncode, stderr = 0, ""

        def executar(comando, **opcoes):
            chamadas.append((comando, opcoes))
            return Pronto()

        self.assertTrue(atalho_windows.criar(marca.atual(), alvo=r"C:\Will\WillAdega.exe", executar=executar))
        self.assertFalse(atalho_windows.criar(marca.atual(), alvo=r"C:\Will\WillAdega.exe", executar=executar))
        self.assertEqual(len(chamadas), 1)
        comando, opcoes = chamadas[0]
        self.assertNotIn("calc", " ".join(comando))
        self.assertEqual(opcoes["env"]["WILL_ATALHO_NOME"], "E&A $(calc)  x")
        self.assertTrue(Path(opcoes["env"]["WILL_ATALHO_ICONE"]).is_file())

    @unittest.skipUnless(os.name == "nt", "o atalho .lnk só existe no Windows")
    def test_atalho_de_verdade_no_windows(self):
        import sys
        from src.hardware import atalho_windows
        marca.anotar_resposta({"marca": self.bloco()})
        marca.recarregar()
        self.assertTrue(atalho_windows.criar(marca.atual(), alvo=sys.executable, pasta=self.pasta))
        self.assertTrue((self.pasta / "E&A Superações.lnk").is_file())


@unittest.skipIf(TestClient is None or marcas is None, "fastapi/httpx não instalados")
class TesteMarcaNaNuvem(PastaDaMarca, BaseNuvem):
    def setUp(self):
        super().setUp()
        self.addCleanup(self._sem_marca)

    @staticmethod
    def _sem_marca():
        with nuvem.SessionLocal() as db:
            db.query(nuvem.Loja).update({"marca": None, "grupo_id": None}, synchronize_session=False)
            db.query(grupos.Grupo).delete()
            db.query(central_fornecedor.SessaoFornecedor).delete()
            db.commit()

    def marcar(self, chave_marca, loja="ADEGA-1"):
        with nuvem.SessionLocal() as db:
            db.query(nuvem.Loja).filter_by(chave_loja=loja).update({"marca": chave_marca})
            db.commit()

    def envio(self, **corpo):
        r = self.http.post("/v1/painel/envio", json={"vendas": [], "enviado_em": "2026-12-31 12:00:00", **corpo},
                           headers=cabecalho())
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def test_o_caixa_recebe_so_quando_muda(self):
        self.usar_pasta()
        self.assertNotIn("marca", self.envio(marca=""))                          # loja comum
        self.marcar("ea2")
        self.assertNotIn("marca", self.envio())                                  # caixa antigo não pergunta
        resposta = self.envio(marca="")
        self.assertEqual(resposta["marca"]["nome"], "E&A Superações")
        self.assertTrue(marca.anotar_resposta(resposta))                         # o pacote passa nas travas do caixa
        self.assertNotIn("marca", self.envio(**marca.para_envio()))              # já tem: não manda de novo
        self.marcar(None)
        volta = self.envio(**marca.para_envio())
        self.assertIsNone(volta["marca"])
        self.assertTrue(marca.anotar_resposta(volta))
        self.assertIsNone(marca.recarregar())

    def test_o_envio_de_verdade_leva_e_traz(self):
        from src.sync import painel_envio
        from tests.test_painel_dono import TOKENS, _ClienteSemTimeout
        self.usar_pasta()
        self.marcar("ea")
        for nome, valor in (("painel_dono", "S"), ("api_token", TOKENS["ADEGA-1"]),
                            ("api_url", "http://testserver/v1/sincronizar")):
            self.banco.cfg_set(nome, valor)
        painel_envio.enviar(self.banco, _ClienteSemTimeout(self.http))
        self.assertTrue(marca.mudou() or marca.recarregar())
        self.assertEqual(marca.recarregar().chave, "ea")

    def test_pagina_le_nome_cores_desenhos_e_manifesto(self):
        r = self.http.get("/v1/marca/ea2")
        self.assertEqual(r.status_code, 200)
        dados = r.json()
        self.assertEqual((dados["nome"], dados["curto"]), ("E&A Superações", "E&A"))
        self.assertNotIn("tema", dados)
        logo = self.http.get(dados["logo"])
        self.assertEqual((logo.status_code, logo.headers["content-type"]), (200, "image/png"))
        self.assertIn("immutable", logo.headers["cache-control"])
        self.assertNotIn("immutable", self.http.get("/v1/marca/ea2/logo.png?d=velha").headers["cache-control"])
        manifesto = self.http.get(dados["manifesto"]).json()
        self.assertEqual((manifesto["name"], manifesto["start_url"]), ("E&A Superações", "/painel/?marca=ea2"))
        for icone in manifesto["icons"]:
            self.assertEqual(self.http.get(icone["src"]).status_code, 200)
        for caminho in ("/v1/marca/outra", "/v1/marca/ea/ea1.png", "/v1/marca/ea/..%2fmain.py", "/v1/marca/outra/logo.png"):
            self.assertEqual(self.http.get(caminho).status_code, 404, caminho)

    def test_painel_sabe_a_marca_da_loja_e_da_rede(self):
        self.marcar("ea2")
        with nuvem.SessionLocal() as db:
            rede, _ = grupos.criar(db, "E&A", "REDE-EA", "senha-da-rede-1", temporaria=False)
            db.query(nuvem.Loja).filter(nuvem.Loja.chave_loja.in_(("ADEGA-1", "ADEGA-2"))).update({"grupo_id": rede.id})
            db.commit()
        nav = {"X-PDV-Painel": "1", "X-Forwarded-Proto": "https"}
        r = self.http.post("/v1/painel/login", json={"loja": "REDE-EA", "senha": "senha-da-rede-1"}, headers=nav)
        self.assertEqual(r.json()["grupo"]["marca"], "ea", r.text)
        r = self.http.post("/v1/painel/grupo/entrar", json={"loja": "ADEGA-1"}, headers=nav)
        self.assertEqual(r.json()["loja"]["marca"], "ea2")
        eu = self.http.get("/v1/painel/eu", headers=nav).json()
        self.assertEqual((eu["loja"]["marca"], eu["rede"]["marca"]), ("ea2", "ea"))
        r = self.http.post("/v1/painel/grupo/entrar", json={"loja": "ADEGA-2"}, headers=nav)
        manifesto = self.http.get("/painel/rede.webmanifest?grupo=" + eu["rede"]["chave"]).json()
        self.assertEqual(manifesto["name"], "E&A Superações")
        self.assertIn("marca=ea", manifesto["start_url"])

    def test_aviso_do_celular_sai_com_a_logo_do_cliente(self):
        self.marcar("ea2")
        with nuvem.SessionLocal() as db:
            icone = marcas.icone_dos_destinos(db, ["loja:ADEGA-1", "rede:3"])
            self.assertEqual(marcas.icone_dos_destinos(db, ["loja:ADEGA-2"]), "")
            self.assertEqual(marcas.icone_dos_destinos(db, ["central"]), "")
        self.assertEqual(self.http.get(icone).status_code, 200)
        self.assertRegex(icone, r"^/v1/marca/[a-z0-9-]+/icone-192\.png\?d=[0-9a-f]+$")       # o formato que o sw.js aceita

    def test_a_central_escolhe_e_fica_na_auditoria(self):
        with central_fornecedor._trava:
            central_fornecedor._tentativas.clear()
        with patch.dict(os.environ, {"PDV_CENTRAL_EMAIL": ""}):
            central = TestClient(nuvem.app, base_url="https://testserver")
            self.addCleanup(central.close)
            r = central.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"}, headers={"X-Central-Login": "1"})
            csrf = {"X-Central-CSRF": r.json()["csrf"]}
            self.assertEqual({m["chave"] for m in central.get("/v1/fornecedor/marcas").json()["marcas"]}, set(marcas.MARCAS))
            r = central.post("/v1/fornecedor/lojas/ADEGA-1/marca", json={"marca": "ea2"}, headers=csrf)
            self.assertEqual((r.status_code, r.json().get("marca")), (200, "ea2"), r.text)
            r = central.post("/v1/fornecedor/lojas/ADEGA-1/marca", json={"marca": "../x"}, headers=csrf)
            self.assertEqual(r.status_code, 422)
            r = central.get("/v1/fornecedor/lojas").json()
            lojas = r["lojas"] if isinstance(r, dict) else r
            self.assertEqual(next(l["marca"] for l in lojas if l["chave"] == "ADEGA-1"), "ea2")
            r = central.post("/v1/fornecedor/lojas/ADEGA-1/marca", json={"marca": ""}, headers=csrf)
            self.assertEqual(r.json()["marca"], "")
        self.assertEqual(self.http.post("/v1/fornecedor/lojas/ADEGA-1/marca", json={"marca": "ea"}).status_code, 401)
        with nuvem.SessionLocal() as db:
            acoes = [a.motivo for a in db.query(central_fornecedor.AuditoriaFornecedor).filter_by(acao="marca_exclusiva")]
        self.assertIn("E&A Superações (loja 2)", acoes)


@unittest.skipIf(QApplication is None or marcas is None, "PySide6 ou fastapi não instalados")
class TesteJanelasComMarca(PastaDaMarca, BaseTeste):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.aplicacao = QApplication.instance() or QApplication([])

    def setUp(self):
        self.usar_pasta()
        super().setUp()
        from src.ui_qt import tema
        self.addCleanup(tema.aplicar, self.aplicacao)
        self.addCleanup(self.esquecer)

    def test_chega_com_o_programa_aberto_e_volta_ao_padrao(self):
        from src.ui_qt import app as modulo, painel_mesas, tema
        programa = modulo.App(self.banco, self.aplicacao)
        self.addCleanup(programa.finalizar)
        programa.iniciar(servicos=False)
        entrada = programa.login
        padrao = self.aplicacao.styleSheet()
        self.assertEqual(padrao, tema.ESTILO)
        self.assertFalse(programa.conferir_marca())                              # loja comum: nada a fazer
        self.banco.cfg_set("tema_visual", "claro")
        marca.anotar_resposta({"marca": marcas.para_o_caixa("ea2")})
        self.assertTrue(programa.conferir_marca())
        self.assertIn("#f2b81c", self.aplicacao.styleSheet())
        self.assertEqual(self.banco.cfg("tema_visual"), "escuro")                 # nasce no fundo preto da marca
        self.assertTrue(entrada.windowTitle().startswith("E&A Superações"))
        self.assertTrue(entrada.capa.tem_logo())
        self.assertEqual(painel_mesas.cores("escuro")["acao"], "#f2b81c")
        self.assertEqual(painel_mesas.CORES["escuro"]["acao"], "#55dfb0")        # a paleta padrão não é tocada
        entrada.capa.resize(380, 460)
        self.assertFalse(entrada.capa.grab().isNull())
        self.banco.cfg_set("tema_visual", "claro")                               # o operador escolheu o claro: fica
        programa._cara = ""
        self.assertTrue(programa.conferir_marca())
        self.assertEqual(self.banco.cfg("tema_visual"), "claro")
        self.banco.cfg_set("tema_visual", "escuro")
        marca.anotar_resposta({"marca": None})
        self.assertTrue(programa.conferir_marca())
        self.assertEqual(self.aplicacao.styleSheet(), padrao)
        self.assertFalse(entrada.capa.tem_logo())
        self.assertNotIn("E&A", entrada.windowTitle())

    def test_menu_mostra_a_marca(self):
        from src.ui_qt import app as modulo
        marca.anotar_resposta({"marca": marcas.para_o_caixa("ea")})
        programa = modulo.App(self.banco, self.aplicacao)
        self.addCleanup(programa.finalizar)
        programa.iniciar(servicos=False)
        programa.ctx.operador = programa.ctx.acesso.autenticar("ADM", "ADM")
        programa.principal = modulo.JanelaPrincipal(programa)
        menu = programa.principal
        self.assertEqual(menu.lbl_marca.text(), "E&A Superações")
        self.assertIn("E&A Superações", menu.windowTitle())
        self.assertIn("E&A Superações", menu.lbl_credito.text())
        self.assertEqual(menu.logo_loja.objectName(), "logo_marca")
        self.assertFalse(menu.logo_loja.pixmap().isNull())


class TestePagina(unittest.TestCase):
    def test_marca_js_entra_antes_do_corpo_e_no_aplicativo_guardado(self):
        web = RAIZ / "backend" / "painel_web"
        pagina = (web / "index.html").read_text(encoding="utf-8")
        self.assertLess(pagina.index("marca.js"), pagina.index("<body>"))
        self.assertIn('"./marca.js"', (web / "sw.js").read_text(encoding="utf-8"))
        self.assertNotIn("innerHTML", (web / "marca.js").read_text(encoding="utf-8"))
        json.loads((web / "manifest.webmanifest").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
