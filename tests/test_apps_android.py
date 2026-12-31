"""Aplicativos Android (apps/android): a assinatura não pode mudar, e o site e o projeto têm de falar dos mesmos pacotes."""
import re
import unittest
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree

try:
    from backend import aplicativos, marcas
    from tests.test_painel_dono import TestClient, nuvem
except (ImportError, RuntimeError):
    aplicativos = TestClient = None

RAIZ = Path(__file__).resolve().parents[1]
APPS = RAIZ / "apps" / "android" / "app"
ANDROID = "{http://schemas.android.com/apk/res/android}"


@unittest.skipIf(aplicativos is None or TestClient is None, "fastapi/httpx não instalados")
class TesteAppsAndroid(unittest.TestCase):
    def test_a_chave_calculada_nunca_muda(self):
        """Se este teste falhar, o aplicativo novo não atualiza o antigo: o conserto é no código, nunca no teste."""
        from tools import chave_android
        cert = chave_android.certificado(chave_android.chave("ab" * 32, 2048))
        self.assertEqual(chave_android.impressao(cert), "7F:44:09:98:6F:63:5B:36:68:0F:61:47:96:5F:68:77:64:7D:72:60:FD:34:2E:6A:B7:2D:04:23:65:B7:67:FD")
        self.assertRegex(chave_android.impressao(cert), aplicativos.FORMATO)
        for ruim in ("", "xyz", "ab" * 31):
            with self.assertRaises(SystemExit):
                chave_android.chave(ruim)

    def test_o_site_publica_uma_impressao_de_verdade(self):
        self.assertRegex(aplicativos.IMPRESSAO_DIGITAL, aplicativos.FORMATO)
        self.assertEqual(aplicativos.digitais()[0], aplicativos.IMPRESSAO_DIGITAL)

    def test_a_pagina_oferece_e_nao_insiste(self):
        web = RAIZ / "backend" / "painel_web"
        pagina = (web / "index.html").read_text(encoding="utf-8")
        for trecho in ('id="oferta-app"', 'id="oferta-app-depois"', "data-baixar-android", "aplicativo.js"):
            self.assertIn(trecho, pagina)
        self.assertIn('"./aplicativo.js"', (web / "sw.js").read_text(encoding="utf-8"))
        for marca in marcas.MARCAS.values():
            self.assertIn(marca["aplicativo"], aplicativos.APLICATIVOS)

    def test_cracha_do_site_com_os_pacotes_do_projeto(self):
        gradle = (APPS / "build.gradle").read_text(encoding="utf-8")
        self.assertEqual(set(re.findall(r'applicationId "([^"]+)"', gradle)),
                         {a["pacote"] for a in aplicativos.APLICATIVOS.values()})
        http = TestClient(nuvem.app)
        with patch.object(aplicativos, "IMPRESSAO_DIGITAL", "AA:" * 31 + "BB"), \
                patch.dict("os.environ", {"PDV_ANDROID_DIGITAIS": "cc:" * 31 + "dd, lixo"}):
            links = http.get("/.well-known/assetlinks.json").json()
        self.assertEqual({l["target"]["package_name"] for l in links}, {a["pacote"] for a in aplicativos.APLICATIVOS.values()})
        self.assertEqual(links[0]["target"]["sha256_cert_fingerprints"], ["AA:" * 31 + "BB", "CC:" * 31 + "DD"])

    def test_endereco_nome_e_cor_de_cada_um(self):
        for sabor, dados in aplicativos.APLICATIVOS.items():
            recurso = ElementTree.parse(APPS / "src" / sabor / "res" / "values" / "programa.xml").getroot()
            valores = {e.get("name"): (e.text or "") for e in recurso}
            self.assertEqual(valores["nome"], dados["nome"])
            self.assertTrue(valores["endereco"].startswith("https://willpdv.com.br/"), sabor)
            for pasta in ("mipmap-xxxhdpi/ic_launcher.png", "mipmap-anydpi-v26/ic_launcher.xml", "drawable-nodpi/abertura.png",
                          "drawable/ic_monocromatico.xml"):
                self.assertTrue((APPS / "src" / sabor / "res" / pasta).is_file(), (sabor, pasta))
        ea = (APPS / "src" / "ea" / "res" / "values" / "programa.xml").read_text(encoding="utf-8")
        self.assertIn("marca=ea", ea)
        self.assertIn(marcas.MARCAS["ea"]["cores"]["painel"]["escuro"]["topo"].upper(), ea)

    def test_manifesto_do_android_entrega_o_aviso_no_nome_do_aplicativo(self):
        raiz = ElementTree.parse(APPS / "src" / "main" / "AndroidManifest.xml").getroot()
        self.assertIn("android.permission.POST_NOTIFICATIONS", {p.get(ANDROID + "name") for p in raiz.iter("uses-permission")})
        telas = {a.get(ANDROID + "name").rsplit(".", 1)[-1] for a in raiz.iter("activity")}
        self.assertLessEqual({"LauncherActivity", "FocusActivity", "ManageDataLauncherActivity",      # sem uma delas ele cai
                              "NotificationPermissionRequestActivity"}, telas)
        servico = next(raiz.iter("service"))
        self.assertEqual(servico.get(ANDROID + "name"), "com.google.androidbrowserhelper.trusted.DelegationService")
        filtros = {d.get(ANDROID + "host") for d in raiz.iter("data")}
        self.assertEqual(filtros, {"willpdv.com.br"})

    def test_baixar_vai_para_as_releases(self):
        http = TestClient(nuvem.app, follow_redirects=False)
        r = http.get("/baixar/android/painel")
        self.assertEqual((r.status_code, r.headers["location"]), (302, aplicativos.endereco("painel")))
        self.assertEqual(http.get("/baixar/android/outro").headers["location"], "/")


if __name__ == "__main__":
    unittest.main()
