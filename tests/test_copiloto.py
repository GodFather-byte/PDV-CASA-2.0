"""Copiloto: conversa com ferramentas (API da IA simulada), propostas assinadas que só gravam ao confirmar, rotas do
caixa, do dono e da central, aplicação no caixa e a janela Qt."""
import re
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import unittest
from pathlib import Path
from unittest import mock

from src.controllers.retaguarda_controller import RetaguardaController
from tests.test_painel_dono import BaseNuvem, TestClient, nuvem

try:
    from backend import central_fornecedor as central, copiloto, ia, retaguarda as nuvem_retaguarda
except (ImportError, RuntimeError):
    copiloto = None

RAIZ = Path(__file__).resolve().parents[1]


def usar(nome, entrada, ident="t1"):
    return {"stop_reason": "tool_use", "usage": {"input_tokens": 1000, "output_tokens": 50},
            "content": [{"type": "tool_use", "id": ident, "name": nome, "input": entrada}]}


def falar(texto):
    return {"stop_reason": "end_turn", "usage": {"input_tokens": 1200, "output_tokens": 80},
            "content": [{"type": "text", "text": texto}]}


@unittest.skipIf(TestClient is None or copiloto is None, "Dependências da nuvem ausentes")
class BaseCopiloto(BaseNuvem):
    def setUp(self):
        super().setUp()
        chave = mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "chave-de-teste"})
        chave.start()
        self.addCleanup(chave.stop)
        with nuvem.SessionLocal() as db:
            for modelo in (ia.IaLoja, ia.IaUso, nuvem_retaguarda.RetaguardaEspelho, nuvem_retaguarda.RetaguardaComando,
                           central.SessaoFornecedor, central.AuditoriaFornecedor):
                db.query(modelo).delete()
            db.commit()
        with central._trava:
            central._tentativas.clear()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.skol_preco = self.banco.valor("SELECT preco_cent FROM produtos WHERE id = ?", (self.skol,))
        from src.sync import retaguarda
        from tests.test_notas_dono import _Ponte
        self.ponte = _Ponte(self.http)
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)
        self.dono = {**self.entrar(), "X-PDV-Painel": "1"}

    def ligar_ia(self, loja="ADEGA-1"):
        with nuvem.SessionLocal() as db:
            r = ia._registro(db, loja)
            r.ativa = True
            db.commit()

    def conversar(self, respostas, texto="oi", rota="/v1/painel/copiloto/mensagem", cabecalhos=None):
        with mock.patch.object(copiloto, "_chamar", side_effect=list(respostas)) as chamar:
            r = self.http.post(rota, json={"mensagens": [{"papel": "usuario", "texto": texto}]},
                               headers=cabecalhos or self.dono)
        return r, chamar


class TesteConversa(BaseCopiloto):
    def test_desligado_na_loja_nao_chama_a_ia(self):
        r, chamar = self.conversar([falar("oi")])
        self.assertEqual(r.status_code, 403)
        chamar.assert_not_called()
        info = self.http.get("/v1/painel/copiloto", headers=self.dono).json()
        self.assertFalse(info["ativo"])
        self.assertTrue(info["nome"].startswith("Copiloto "))

    def test_busca_propoe_e_so_grava_ao_confirmar(self):
        self.ligar_ia()
        novo = self.skol_preco + 50
        r, chamar = self.conversar([
            usar("buscar_produtos", {"termo": "skol"}),
            usar("propor_alterar_produtos", {"alteracoes": [{"produto_id": self.skol, "preco_cent": novo}]}, "t2"),
            falar("Preparei a troca de preço. Toque em Confirmar."),
        ], "skol mais 50 centavos")
        self.assertEqual(r.status_code, 200, r.text)
        corpo = r.json()
        self.assertIn("Confirmar", corpo["texto"])
        self.assertEqual(len(corpo["propostas"]), 1)
        proposta = corpo["propostas"][0]
        self.assertIn("→", proposta["linhas"][0])
        # A ferramenta de busca devolveu o produto real ao modelo.
        segunda = chamar.call_args_list[1].args[0]["messages"][2]["content"][0]
        self.assertIn('"id": %d' % self.skol, segunda["content"])
        with nuvem.SessionLocal() as db:
            self.assertEqual(db.query(nuvem_retaguarda.RetaguardaComando).count(), 0)   # nada antes de confirmar
            self.assertEqual(ia._registro(db, "ADEGA-1").usos_mes, 1)
        # Proposta alterada na tela não passa.
        falsa = json.loads(json.dumps(proposta))
        falsa["comandos"][0]["dados"]["valores"]["preco_cent"] = 1
        self.assertEqual(self.http.post("/v1/painel/copiloto/confirmar", json={"proposta": falsa},
                                        headers=self.dono).status_code, 403)
        ok = self.http.post("/v1/painel/copiloto/confirmar", json={"proposta": proposta}, headers=self.dono)
        self.assertEqual(ok.status_code, 200, ok.text)
        from src.sync import retaguarda
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)
        self.assertEqual(self.banco.valor("SELECT preco_cent FROM produtos WHERE id = ?", (self.skol,)), novo)

    def test_ncm_pela_tabela_oficial_so_grava_codigo_que_existe(self):
        self.ligar_ia()
        self.banco.executar("UPDATE produtos SET ncm = NULL WHERE id = ?", (self.skol,))
        r, chamar = self.conversar([
            usar("consultar_ncm", {"termo": "cervejas de malte", "produto": "skol lata"}),
            usar("propor_alterar_produtos", {"alteracoes": [{"produto_id": self.skol, "ncm": "1234.56.78"}]}, "t2"),
            usar("propor_alterar_produtos", {"alteracoes": [{"produto_id": self.skol, "ncm": "2203.00.00"}]}, "t3"),
            falar("Preparei o NCM. Confira com o contador e toque em Confirmar."),
        ], "preenche o ncm da skol")
        self.assertEqual(r.status_code, 200, r.text)
        chamadas = [c.args[0]["messages"] for c in chamar.call_args_list]
        consulta = json.loads(chamadas[1][2]["content"][0]["content"])
        self.assertEqual(consulta["candidatos"][0]["ncm"], "22030000")
        self.assertIn("Vigente", consulta["tabela"])
        self.assertIn("não existe na tabela oficial", chamadas[2][4]["content"][0]["content"])   # código inventado
        (proposta,) = r.json()["propostas"]
        self.assertIn("NCM: — → 22030000 (Cervejas de malte)", proposta["linhas"][0])
        ok = self.http.post("/v1/painel/copiloto/confirmar", json={"proposta": proposta}, headers=self.dono)
        self.assertEqual(ok.status_code, 200, ok.text)
        from src.sync import retaguarda
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)
        self.assertEqual(self.banco.valor("SELECT ncm FROM produtos WHERE id = ?", (self.skol,)), "22030000")

    def test_foto_vai_para_a_ia_so_na_ultima_mensagem_e_arquivo_falso_e_recusado(self):
        import base64
        self.ligar_ia()
        jpeg = base64.b64encode(b"\xff\xd8\xff\xe0" + b"0" * 64).decode()
        conversa = [{"papel": "usuario", "texto": "olha", "imagens": [{}]},
                    {"papel": "copiloto", "texto": "vi"},
                    {"papel": "usuario", "texto": "", "imagens": [{"tipo": "image/jpeg", "dados": jpeg}]}]
        with mock.patch.object(copiloto, "_chamar", side_effect=[falar("É um picolé.")]) as chamar:
            r = self.http.post("/v1/painel/copiloto/mensagem", json={"mensagens": conversa}, headers=self.dono)
        self.assertEqual(r.status_code, 200, r.text)
        enviadas = chamar.call_args.args[0]["messages"]
        self.assertEqual(enviadas[0]["content"], "olha\n[o usuário mandou foto(s) nesta mensagem]")
        ultimo = enviadas[-1]["content"]
        self.assertEqual([b["type"] for b in ultimo], ["image", "text"])
        self.assertEqual(ultimo[0]["source"], {"type": "base64", "media_type": "image/jpeg", "data": jpeg})
        for ruim in ([{"tipo": "image/jpeg", "dados": base64.b64encode(b"MZ programa").decode()}],
                     [{"tipo": "application/pdf", "dados": jpeg}],
                     [{"tipo": "image/jpeg", "dados": jpeg}] * 4):
            with mock.patch.object(copiloto, "_chamar") as chamar:
                r = self.http.post("/v1/painel/copiloto/mensagem",
                                   json={"mensagens": [{"papel": "usuario", "texto": "x", "imagens": ruim}]},
                                   headers=self.dono)
            self.assertEqual(r.status_code, 422, r.text)
            chamar.assert_not_called()

    def test_estoque_e_cadastro_novo_chegam_ao_caixa(self):
        self.ligar_ia()
        antes = self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (self.skol,)) or 0
        r, _ = self.conversar([
            usar("propor_ajuste_estoque", {"ajustes": [{"produto_id": self.skol, "tipo": "entrada", "quantidade": 12}]}),
            usar("propor_cadastrar_produtos", {"produtos": [{"nome": "Gelo de coco 2kg", "preco_cent": 1500,
                                                             "quantidade": 5, "grupo": "Gelo"}]}, "t2"),
            falar("Duas propostas prontas."),
        ])
        self.assertEqual(r.status_code, 200, r.text)
        for p in r.json()["propostas"]:
            ok = self.http.post("/v1/painel/copiloto/confirmar", json={"proposta": p}, headers=self.dono)
            self.assertEqual(ok.status_code, 200, ok.text)
        from src.sync import retaguarda
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)
        self.assertAlmostEqual(self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (self.skol,)), antes + 12)
        novo = self.banco.um("SELECT preco_cent, qt_atual FROM produtos WHERE nome LIKE 'GELO DE COCO%'")
        self.assertIsNotNone(novo)
        self.assertEqual((novo["preco_cent"], novo["qt_atual"]), (1500, 5))

    def test_ferramentas_recusam_o_que_nao_existe(self):
        self.ligar_ia()
        loja = copiloto.Loja(nuvem.SessionLocal(), "ADEGA-1", "Adega")
        self.addCleanup(loja.db.close)
        grupo = copiloto.Propostas(loja)
        self.assertIn("erro", grupo.alterar_produtos([{"produto_id": 999999, "preco_cent": 100}]))
        nome = self.banco.valor("SELECT nome FROM produtos WHERE id = ?", (self.skol,))
        self.assertIn("Já existe", grupo.cadastrar_produtos([{"nome": nome, "preco_cent": 100}])["erro"])
        self.assertIn("Falta o preço", grupo.cadastrar_produtos([{"nome": "Produto inédito"}])["erro"])
        self.assertIn("erro", grupo.ajustar_estoque([{"produto_id": self.skol, "tipo": "roubo", "quantidade": 1}]))
        self.assertEqual(grupo.itens, [])
        self.assertIn("62 dias", copiloto.resumo_vendas(loja, "2026-01-01", "2026-06-01")["erro"])

    def test_caixa_usa_o_token_da_loja(self):
        self.ligar_ia()
        r, _ = self.conversar([falar("Oi do caixa")], rota="/v1/copiloto/mensagem",
                              cabecalhos={"Authorization": "Bearer " + self.banco.cfg("api_token")})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["texto"], "Oi do caixa")


class TesteCentral(BaseCopiloto):
    def setUp(self):
        super().setUp()
        self.http = TestClient(nuvem.app, base_url="https://testserver")
        self.addCleanup(self.http.close)

    def central(self):
        r = self.http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                           headers={"X-Central-Login": "1"})
        self.assertEqual(r.status_code, 200, r.text)
        return {"X-Central-CSRF": r.json()["csrf"]}

    def test_copiloto_geral_ve_as_lojas_e_audita(self):
        csrf = self.central()
        r, chamar = self.conversar([
            usar("listar_lojas", {}),
            usar("propor_alterar_produtos", {"loja": "ADEGA-1", "alteracoes": [{"produto_id": self.skol,
                                                                                 "preco_cent": 990}]}, "t2"),
            falar("Feito."),
        ], rota="/v1/fornecedor/copiloto/mensagem", cabecalhos=csrf)
        self.assertEqual(r.status_code, 200, r.text)                 # a central não depende da IA ligada na loja
        resultado = chamar.call_args_list[1].args[0]["messages"][2]["content"][0]["content"]
        self.assertIn("ADEGA-1", resultado)
        proposta = r.json()["propostas"][0]
        self.assertEqual(proposta["loja"], "ADEGA-1")
        ok = self.http.post("/v1/fornecedor/copiloto/confirmar", json={"proposta": proposta}, headers=csrf)
        self.assertEqual(ok.status_code, 200, ok.text)
        with nuvem.SessionLocal() as db:
            self.assertEqual(db.query(central.AuditoriaFornecedor).filter_by(acao="copiloto").count(), 1)
            self.assertEqual(db.query(ia.IaUso).filter_by(chave_loja=copiloto.CHAVE_CENTRAL).count(), 1)
        self.assertEqual(self.http.post("/v1/fornecedor/copiloto/mensagem", json={"mensagens": []},
                                        headers={"X-Central-CSRF": "x"}).status_code, 403)

    def test_copiloto_da_loja_dentro_da_retaguarda_da_central(self):
        csrf = self.central()
        r, _ = self.conversar([falar("Loja certa.")], rota="/v1/fornecedor/lojas/ADEGA-1/copiloto/mensagem",
                              cabecalhos=csrf)
        self.assertEqual(r.status_code, 200, r.text)
        info = self.http.get("/v1/fornecedor/lojas/ADEGA-1/copiloto").json()
        self.assertTrue(info["ativo"])


class TesteTabelaNcm(unittest.TestCase):
    def test_tabela_oficial_embutida(self):
        from src.fiscal import ncm, ncm_oficial
        self.assertGreater(len(ncm_oficial.tabela()), 10000)
        self.assertTrue(ncm_oficial.existe("2105.00.10"))
        self.assertFalse(ncm_oficial.existe("12345678"))
        self.assertIn("Sorvetes", ncm_oficial.descricao("21050010"))
        self.assertEqual(ncm_oficial.buscar("cerveja de malte")[0]["ncm"], "22030000")
        self.assertEqual({i["ncm"][:4] for i in ncm_oficial.buscar("2202")}, {"2202"})
        self.assertEqual(ncm_oficial.buscar("de da"), [])
        # As sugestões prontas do sistema e os catálogos só podem trazer código que existe.
        self.assertEqual([c for _, c, _ in ncm.SUGESTOES if c and not ncm_oficial.existe(c)], [])
        from src.controllers.catalogo import CATALOGOS
        fora = sorted({i.ncm for c in CATALOGOS.values() for i in c.itens if i.ncm and not ncm_oficial.existe(i.ncm)})
        self.assertEqual(fora, [])


class TesteClienteDoCaixa(unittest.TestCase):
    def test_rotas_e_erros(self):
        from src.core.erros import ErroNegocio
        from src.sync import copiloto as cli

        class Resp:
            def __init__(self, codigo, dados):
                self.status_code, self._dados = codigo, dados

            def json(self):
                return self._dados

        http = mock.Mock()
        http.post.return_value = Resp(200, {"texto": "ok", "propostas": []})
        r = cli.mensagem("https://n", {"Authorization": "Bearer x"}, [{"papel": "usuario", "texto": "oi", "extra": 1}], http)
        self.assertEqual(r["texto"], "ok")
        url, = http.post.call_args.args
        self.assertEqual(url, "https://n/v1/copiloto/mensagem")
        self.assertEqual(http.post.call_args.kwargs["json"], {"mensagens": [{"papel": "usuario", "texto": "oi"}]})
        http.get.return_value = Resp(403, {"detail": "Não contratado."})
        with self.assertRaisesRegex(ErroNegocio, "Não contratado"):
            cli.info("https://n", {}, http)
        http.post.side_effect = OSError()
        with self.assertRaisesRegex(ErroNegocio, "Sem conexão"):
            cli.confirmar("https://n", {}, {}, http)


class TesteJanela(BaseNuvem):
    def setUp(self):
        super().setUp()
        from src.controllers.contexto import Contexto
        self.ctx = Contexto(self.banco)
        self.ctx.operador = self.ctx.acesso.operador(self.operador_adm())

    def test_conversa_e_confirmacao_na_janela(self):
        from PySide6.QtWidgets import QApplication, QPushButton
        from src.ui_qt import copiloto as tela
        QApplication.instance() or QApplication([])
        self.banco.cfg_set("api_url", "https://nuvem.exemplo/v1/sincronizar")
        self.banco.cfg_set("api_token", "token-da-loja")
        rodadas = []

        def executar(tarefa):
            rodadas.append(tarefa.nome)
            tarefa.run()

        proposta = {"id": "P1", "loja": "ADEGA-1", "titulo": "Alterar SKOL", "linhas": ["SKOL: R$ 5,00 → R$ 5,50"],
                    "comandos": [], "assinatura": "x"}
        with mock.patch.object(tela.nuvem, "info", return_value={"nome": "Copiloto Adega", "ativo": True,
                                                                 "restantes": 10}), \
                mock.patch.object(tela.nuvem, "mensagem", return_value={"texto": "Pronto", "propostas": [proposta]}), \
                mock.patch.object(tela.nuvem, "confirmar", return_value={"comandos": [{}]}) as confirmar:
            janela = tela.JanelaCopiloto(self.ctx, None, executar)
            self.addCleanup(janela.deleteLater)
            self.assertEqual(janela.titulo.text(), "Copiloto Adega")
            janela.campo.setPlainText("aumenta a skol")
            self.assertTrue(janela.mandar())
            self.assertEqual([m["papel"] for m in janela.mensagens], ["usuario", "copiloto"])
            botao = next(b for b in janela.area.findChildren(QPushButton) if b.text() == "Confirmar")
            botao.click()
            confirmar.assert_called_once()
            self.assertEqual(rodadas, ["info", "mensagem", "confirmar:1"])

    def test_foto_anexada_vai_reduzida_na_mensagem(self):
        import base64
        import tempfile
        from PySide6.QtGui import QImage
        from PySide6.QtWidgets import QApplication
        from src.ui_qt import copiloto as tela
        QApplication.instance() or QApplication([])
        self.banco.cfg_set("api_url", "https://nuvem.exemplo/v1/sincronizar")
        self.banco.cfg_set("api_token", "token-da-loja")
        pasta = tempfile.mkdtemp()
        grande = str(Path(pasta) / "nota.png")
        imagem = QImage(3000, 1500, QImage.Format.Format_RGB32)
        imagem.fill(0x336699)
        self.assertTrue(imagem.save(grande))
        (Path(pasta) / "nao_e_foto.jpg").write_bytes(b"texto")
        with mock.patch.object(tela.nuvem, "info", return_value={"nome": "Copiloto", "ativo": True, "restantes": 5}), \
                mock.patch.object(tela.nuvem, "mensagem", return_value={"texto": "Li a nota", "propostas": []}) as envio:
            janela = tela.JanelaCopiloto(self.ctx, None, lambda tarefa: tarefa.run())
            self.addCleanup(janela.deleteLater)
            self.assertEqual(janela.anexar_fotos([str(Path(pasta) / "nao_e_foto.jpg")]), 0)
            self.assertIn("Não consegui abrir", janela.situacao.text())
            self.assertEqual(janela.anexar_fotos([grande] * 5), tela.MAX_FOTOS)
            self.assertTrue(janela.mandar())                               # sem texto: a foto basta
            mandadas = envio.call_args.args[2]
            fotos = mandadas[0]["imagens"]
            self.assertEqual(len(fotos), tela.MAX_FOTOS)
            reduzida = QImage.fromData(base64.b64decode(fotos[0]["dados"]))
            self.assertEqual((fotos[0]["tipo"], reduzida.width(), reduzida.height()), ("image/jpeg", 1280, 640))
            self.assertEqual(janela.fotos, [])

    def test_sem_permissao_ou_sem_nuvem_fica_desligada(self):
        from PySide6.QtWidgets import QApplication
        from src.ui_qt import copiloto as tela
        QApplication.instance() or QApplication([])
        self.banco.cfg_set("api_token", "")
        janela = tela.JanelaCopiloto(self.ctx, None, lambda t: self.fail("não devia chamar a nuvem"))
        self.addCleanup(janela.deleteLater)
        self.assertFalse(janela.enviar.isEnabled())
        self.assertIn("nuvem", janela.situacao.text())


class TestePaginas(unittest.TestCase):
    def test_botao_nas_tres_paginas(self):
        for pasta in ("central_web", "retaguarda_web", "painel_web"):
            html = (RAIZ / "backend" / pasta / "index.html").read_text(encoding="utf-8")
            self.assertIn("/copiloto/copiloto.js", html, pasta)
            self.assertIn("/copiloto/copiloto.css", html, pasta)
            js = (RAIZ / "backend" / pasta / "app.js").read_text(encoding="utf-8")
            self.assertIn("CopilotoWill.montar", js, pasta)
        widget = (RAIZ / "backend" / "copiloto_web" / "copiloto.js").read_text(encoding="utf-8")
        self.assertNotIn("innerHTML", widget)                    # texto da IA nunca vira HTML
        self.assertNotIn(".style.", widget)                      # CSP sem estilo inline

    def test_copiloto_fica_no_cabecalho_sem_cobrir_o_celular(self):
        """No painel e na retaguarda o botão entra na barra, não flutua sobre card, preço ou navegação."""
        widget = (RAIZ / "backend" / "copiloto_web" / "copiloto.js").read_text(encoding="utf-8")
        css = (RAIZ / "backend" / "copiloto_web" / "copiloto.css").read_text(encoding="utf-8")
        self.assertIn("data-copiloto-ancora", widget)
        self.assertIn("copiloto-na-barra", widget)
        self.assertIn("encaixar()", widget)
        self.assertIn(".copiloto-na-barra", css)
        self.assertIn("position: static", css)
        self.assertIn("safe-area-inset-bottom", css)
        self.assertIn("100dvh", css)
        self.assertIn("font-size: 16px", css)
        for pasta in ("retaguarda_web", "painel_web"):
            html = (RAIZ / "backend" / pasta / "index.html").read_text(encoding="utf-8")
            self.assertIn("data-copiloto-ancora", html, pasta)
            self.assertIn("viewport-fit=cover", html, pasta)
            self.assertIn("interactive-widget=resizes-content", html, pasta)
        painel = (RAIZ / "backend" / "painel_web" / "app.js").read_text(encoding="utf-8")
        self.assertIn("CopilotoWill.encaixar", painel)
        # A central não tem âncora: o botão continua flutuante, como antes.
        central = (RAIZ / "backend" / "central_web" / "index.html").read_text(encoding="utf-8")
        self.assertNotIn("data-copiloto-ancora", central)

    def test_retaguarda_nao_troca_o_endereco_da_tela_enquanto_a_ia_responde(self):
        """A IA demora dezenas de segundos. Trocar `estado.base` nesse intervalo mandava os outros pedidos da tela
        (lista de produtos, salvar) para `/copiloto/...` e, com dois pedidos cruzados, deixava o endereço errado."""
        js = (RAIZ / "backend" / "retaguarda_web" / "app.js").read_text(encoding="utf-8")
        self.assertIsNone(re.search(r"estado\.base\s*=[^=]", js))
        self.assertIn("async function api(caminho, metodo, corpo, base)", js)
        self.assertIn("fetch((base || estado.base) + caminho, opcoes)", js)
        self.assertIn('return api(caminho, metodo, corpo, estado.base.replace(/\\/retaguarda$/, "/copiloto"));', js)
        self.assertIn('return api(caminho, metodo, corpo, "/v1/fornecedor/servicos");', js)


if __name__ == "__main__":
    unittest.main()
