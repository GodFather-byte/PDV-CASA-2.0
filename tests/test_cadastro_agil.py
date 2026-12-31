"""Cadastro rápido de produtos: a base de códigos das lojas na nuvem, as regras (o que falta, margem, gravação) e as duas telas."""
from __future__ import annotations

import base64
import json
import os
import unittest
import zlib
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.controllers import ficha_barras
from src.controllers import foto_produto_controller as fotos
from src.controllers.cadastro_agil import CadastroAgil, preco_sugerido
from src.controllers.cadastro_controller import CadastroController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio, ErroPermissao
from tests.base import BaseTeste
from tests.test_painel_dono import BaseNuvem, TestClient, cabecalho, nuvem
from tests.test_qt_caixa import BaseCaixaQt, QApplication

try:
    from backend import base_produtos, retaguarda as nuvem_retaguarda
except (ImportError, RuntimeError):
    base_produtos = None

SKOL, BRAHMA, INTERNO = "7891149103102", "7891991010856", "2000000000015"
SEM_INTERNET = ErroNegocio("sem internet no teste")


def comprimido(dados) -> str:
    """Como o caixa manda o espelho: JSON em zlib e base64."""
    return base64.b64encode(zlib.compress(json.dumps(dados).encode("utf-8"))).decode("ascii")


@unittest.skipIf(TestClient is None or base_produtos is None, "fastapi/httpx não instalados")
class TesteBaseDasLojas(BaseNuvem):
    """O nome mais usado de cada código, sem dizer de quem veio nem quanto custa."""

    def setUp(self):
        super().setUp()
        base_produtos.esquecer()
        self.addCleanup(base_produtos.esquecer)
        with nuvem.SessionLocal() as db:
            db.query(nuvem_retaguarda.RetaguardaEspelho).delete()
            db.commit()

    def espelho(self, loja, produtos, subgrupos=((1, "CERVEJAS"), (2, "DIVERSOS"))):
        campos = ["id", "nome", "cbarra", "ncm", "subgrupo_id", "preco_cent", "custo_medio_cent", "ativo"]
        with nuvem.SessionLocal() as db:
            for secao, dados in (("cadastro:produtos", {"campos": campos, "linhas": [
                    [p.get(c, 1 if c in ("id", "ativo", "subgrupo_id") else "") for c in campos] for p in produtos]}),
                    ("cadastro:subgrupos", {"campos": ["id", "nome"], "linhas": [list(s) for s in subgrupos]})):
                db.add(nuvem_retaguarda.RetaguardaEspelho(chave_loja=loja, secao=secao, dados=comprimido(dados),
                                                          digital="x", atualizado_em="2026-10-03 10:00:00"))
            db.commit()

    def test_vale_o_nome_mais_usado_e_nada_de_preco_ou_loja(self):
        self.espelho("ADEGA-1", [{"nome": "Skol lata 350ml", "cbarra": SKOL, "ncm": "2203.00.00", "preco_cent": 450,
                                  "custo_medio_cent": 300}])
        self.espelho("ADEGA-2", [{"nome": "SKOL LATA 350ML", "cbarra": SKOL, "subgrupo_id": 1},
                                 {"nome": "CERVEJA SKOL", "cbarra": SKOL, "subgrupo_id": 2}])
        r = self.http.get(f"/v1/produtos/barras/{SKOL}", headers=cabecalho())
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json(), {"nome": "SKOL LATA 350ML", "grupo": "CERVEJAS", "ncm": "22030000"})

    def test_codigo_da_balanca_errado_inativo_ou_desconhecido_fica_de_fora(self):
        self.espelho("ADEGA-1", [{"nome": "QUEIJO DA CASA", "cbarra": INTERNO},          # faixa 2: cada loja imprime o seu
                                 {"nome": "DIGITADO ERRADO", "cbarra": "7891149103103"},
                                 {"nome": "SAIU DE LINHA", "cbarra": BRAHMA, "ativo": 0}])
        for codigo in (INTERNO, "200000000004", "7891149103103", BRAHMA, "123", "abc", "00000000", "20000004"):
            self.assertEqual(self.http.get(f"/v1/produtos/barras/{codigo}", headers=cabecalho()).status_code, 404, codigo)
        self.assertEqual(self.http.get(f"/v1/produtos/barras/{SKOL}").status_code, 401)            # sem token não responde

    def test_o_dono_consulta_na_retaguarda_e_a_base_fica_na_memoria(self):
        self.espelho("ADEGA-2", [{"nome": "BRAHMA LATA", "cbarra": BRAHMA}])
        dono = self.entrar()
        with mock.patch.object(base_produtos, "montar", wraps=base_produtos.montar) as montar:
            for _ in range(3):
                r = self.http.get(f"/v1/painel/retaguarda/barras/{BRAHMA}", headers=dono)
                self.assertEqual(r.json()["nome"], "BRAHMA LATA")
        self.assertEqual(montar.call_count, 1)
        self.assertEqual(self.http.get(f"/v1/painel/retaguarda/barras/{BRAHMA}").status_code, 401)

    def test_upc_com_e_sem_zero_na_frente_e_o_mesmo_produto(self):
        self.espelho("ADEGA-1", [{"nome": "MONSTER 473ML", "cbarra": "070847811169"}])
        for codigo in ("070847811169", "0070847811169"):
            self.assertEqual(self.http.get(f"/v1/produtos/barras/{codigo}", headers=cabecalho()).json()["nome"],
                             "MONSTER 473ML", codigo)

    def test_do_caixa_ate_a_nuvem(self):
        self.espelho("ADEGA-2", [{"nome": "SKOL LATA 350ML", "cbarra": SKOL, "ncm": "22030000"}])
        self.banco.cfg_set("api_token", cabecalho()["Authorization"].split()[1])
        base = ficha_barras.base_da_nuvem(self.banco)
        self.assertEqual(base[0], "http://testserver/v1/produtos/barras/")

        class Rede:
            @staticmethod
            def get(url, headers=None, **_):
                return self.http.get(url, headers=headers)
        with mock.patch.object(fotos, "buscar_produto", side_effect=SEM_INTERNET):
            achado = ficha_barras.buscar(base, SKOL, Rede)
        self.assertEqual({k: achado[k] for k in ("nome", "categoria", "ncm", "fonte")},
                         {"nome": "SKOL LATA 350ML", "categoria": "CERVEJAS", "ncm": "22030000", "fonte": "nuvem"})


class TesteFicha(BaseTeste):
    def test_sem_nuvem_vale_a_base_publica_e_sem_nada_a_pessoa_digita(self):
        self.assertIsNone(ficha_barras.base_da_nuvem(self.banco))
        with mock.patch.object(fotos, "buscar_produto", return_value={"nome": "SKOL 350 ML", "foto": None}):
            self.assertEqual(ficha_barras.buscar(None, SKOL)["fonte"], "internet")
        with mock.patch.object(fotos, "buscar_produto", side_effect=SEM_INTERNET):
            self.assertEqual(ficha_barras.buscar(None, SKOL), ficha_barras.VAZIA)

    def test_nuvem_fora_do_ar_ou_estranha_nao_atrapalha(self):
        class Rede:
            def __init__(self, erro=None, corpo=None):
                self.erro, self.corpo, self.status_code = erro, corpo, 200

            def get(self, *_, **__):
                if self.erro:
                    raise self.erro
                return self

            def json(self):
                return self.corpo
        base = ("https://exemplo.invalid/v1/produtos/barras/", {})
        with mock.patch.object(fotos, "buscar_produto", side_effect=SEM_INTERNET):
            for rede in (Rede(OSError("caiu")), Rede(corpo=["?"]), Rede(corpo={"nome": ""}), Rede(corpo={"nome": None})):
                self.assertEqual(ficha_barras.buscar(base, SKOL, rede)["nome"], "")
            sujo = ficha_barras.buscar(base, SKOL, Rede(corpo={"nome": "skol <b>lata</b>\n" + "x" * 90, "ncm": "123"}))
        self.assertEqual((sujo["nome"][:14], len(sujo["nome"]), sujo["ncm"]), ("SKOL B LATA /B", 50, ""))


class TesteRegras(BaseTeste):
    def setUp(self):
        super().setUp()
        self.adm = self.operador_adm()
        self.banco.definir_operador_auditoria(self.adm)
        self.regra = CadastroAgil(self.banco, self.adm)
        self.sub = self.banco.valor("SELECT MIN(id) FROM subgrupos")

    def novo(self, nome, preco, custo=0, cbarra="", **extra):
        return self.regra.cadastrar(cbarra, nome, preco, self.sub, custo_cent=custo, **extra)

    def faltas(self, produto_id):
        return next(p["faltas"] for p in self.regra.linhas() if p["id"] == produto_id)

    def test_preco_sugerido_arredonda_para_cima_em_dez_centavos(self):
        self.assertEqual([preco_sugerido(c, m) for c, m in ((600, 40), (613, 40), (350, 35), (0, 30), (1, 1))],
                         [1000, 1030, 540, 0, 10])

    def test_quantidade_curta_volta_igual_do_campo(self):
        for q, texto in ((24, "24"), (2.5, "2,5"), (0, "0"), (None, "0"), (1500, "1500"), (0.125, "0,125")):
            self.assertEqual(fmt.fmt_qtd_curta(q), texto)
            self.assertEqual(fmt.para_qtd(texto), float(q or 0))

    def test_o_que_falta_em_cada_produto(self):
        completo = self.novo("SKOL LATA", 500, 300, SKOL, ncm="22030000", estoque=10, estoque_minimo=3)
        self.assertEqual(self.faltas(completo["id"]), set())
        self.assertEqual((completo["estoque_minimo"], completo["qt_atual"]), (3, 10))
        nu = self.novo("GELO 5KG", 1500)
        self.assertEqual(self.faltas(nu["id"]), {"sem_custo", "sem_codigo_barras", "sem_ncm"})
        prejuizo = self.novo("VODKA", 900, 1000, ncm="22086000")
        self.assertEqual(self.faltas(prejuizo["id"]), {"abaixo_custo", "sem_codigo_barras"})
        magro = self.novo("CARVAO", 1000, 900, ncm="44029000", estoque=1)
        self.assertEqual(self.faltas(magro["id"]), {"margem_baixa", "sem_codigo_barras", "sem_minimo"})
        resumo = {f.chave: n for f, n in self.regra.resumo()}
        self.assertEqual((resumo["sem_custo"], resumo["abaixo_custo"], resumo["margem_baixa"], resumo["sem_preco"]), (1, 1, 1, 0))
        self.banco.executar("UPDATE produtos SET preco_cent = 0 WHERE id = ?", (nu["id"],))
        self.assertIn("sem_preco", self.faltas(nu["id"]))
        self.banco.executar("UPDATE produtos SET ativo = 0 WHERE id = ?", (nu["id"],))
        self.assertNotIn(nu["id"], [p["id"] for p in self.regra.linhas()])

    def test_combo_tem_o_custo_da_composicao_e_nao_pede_codigo(self):
        lata = self.novo("SKOL LATA", 500, 300, SKOL, ncm="22030000", estoque=24, estoque_minimo=6)
        combo = self.novo("BALDE 6 LATAS", 2500, ncm="22030000")
        self.regra.produtos.incluir_composicao(combo["id"], lata["id"], 6)
        linha = next(p for p in self.regra.linhas() if p["id"] == combo["id"])
        self.assertEqual((linha["custo_cent"], linha["composto"], linha["faltas"]), (1800, True, set()))

    def test_corrigir_so_mexe_no_que_veio_e_usa_as_regras_do_cadastro(self):
        p = self.novo("SKOL LATA", 500, 300, SKOL)
        outro = self.novo("BRAHMA LATA", 480, 300, BRAHMA)
        depois = self.regra.corrigir(p["id"], {"preco_cent": "5,50", "ncm": "2203.00.00", "estoque_minimo": "6"})
        self.assertEqual((depois["preco_cent"], depois["ncm"], depois["estoque_minimo"], depois["cbarra"], depois["custo_medio_cent"]),
                         (550, "22030000", 6, SKOL, 300))
        with self.assertRaisesRegex(ErroNegocio, "já é do produto 'BRAHMA LATA'"):
            self.regra.corrigir(p["id"], {"cbarra": BRAHMA})
        self.assertEqual(self.regra.corrigir(p["id"], {"cbarra": SKOL})["cbarra"], SKOL)       # o próprio código não é repetido
        with self.assertRaisesRegex(ErroNegocio, "8 números"):
            self.regra.corrigir(p["id"], {"ncm": "123"})
        with self.assertRaisesRegex(ErroNegocio, "não se edita aqui"):
            self.regra.corrigir(p["id"], {"qt_atual": "9"})
        self.assertEqual(self.regra.corrigir(outro["id"], {"cbarra": ""})["cbarra"], None)

    def test_quem_nao_e_gerente_nao_ve_nem_grava_custo(self):
        p = self.novo("SKOL LATA", 500, 300, SKOL)
        caixa = CadastroController(self.banco).salvar("operadores", {"nome": "BAR", "senha": "1234", "nivel": 2})
        self.banco.definir_operador_auditoria(caixa)
        regra = CadastroAgil(self.banco, caixa)
        linha = next(x for x in regra.linhas() if x["id"] == p["id"])
        self.assertEqual((linha["custo_cent"], linha["margem"]), (None, ""))
        self.assertFalse({"sem_custo", "abaixo_custo", "margem_baixa"} & {f.chave for f, _ in regra.resumo()})
        with self.assertRaises(ErroPermissao):
            regra.corrigir(p["id"], {"custo_medio_cent": "1,00"})
        self.assertEqual(regra.cadastrar(BRAHMA, "BRAHMA", 500, self.sub, custo_cent=999)["custo_medio_cent"], 0)

    def test_margem_usual_do_grupo_e_a_do_meio(self):
        self.assertEqual(self.regra.margem_do_grupo(self.sub), 35)                  # loja sem produto: a sugestão de fábrica
        for i, (preco, custo) in enumerate(((1000, 600), (1000, 700), (1000, 100))):
            self.novo(f"P{i}", preco, custo)
        self.assertEqual(self.regra.margem_do_grupo(self.sub), 40)
        outro = self.banco.valor("SELECT MAX(id) FROM subgrupos")
        self.assertEqual(self.regra.margem_do_grupo(outro), 40)                     # grupo novo: vale o costume da loja


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteTelaEmSerie(BaseCaixaQt):
    def setUp(self):
        super().setUp()
        self.banco.inserir("subgrupos", {"nome": "CERVEJAS", "grupo_id": self.banco.valor("SELECT MIN(id) FROM grupos")})
        self.grupos = [r["id"] for r in self.banco.todos("SELECT id FROM subgrupos ORDER BY id")]
        self.resposta = dict(ficha_barras.VAZIA)
        self.esperando = []

    def tela(self, na_hora=True):
        from src.ui_qt.cadastro_agil import JanelaCadastroAgil

        def buscar(_base, codigo, chegou):
            self.esperando.append((codigo, chegou))
            if na_hora:
                chegou(self.resposta)
        j = JanelaCadastroAgil(self.ctx, buscar=buscar)
        j.show()
        self.addCleanup(j.deleteLater)
        return j

    @staticmethod
    def digitar(campo, valor):
        campo.setText(valor)
        campo.textEdited.emit(valor)

    def bipar(self, j, codigo):
        j.barras.setText(codigo)
        return j.ler_codigo()

    def test_passa_o_leitor_poe_o_custo_e_o_preco_sai_da_margem(self):
        cervejas = self.grupos[-1]
        self.resposta = {"nome": "SKOL LATA 350ML", "categoria": "cervejas", "ncm": "22030000", "foto": None,
                         "fonte": "nuvem"}
        j = self.tela()
        self.assertFalse(j.btn_salvar.isEnabled())
        self.assertTrue(self.bipar(j, SKOL))
        self.assertEqual((j.nome.text(), j.grupo.currentData(), j.ncm.text(), j.margem.text()),
                         ("SKOL LATA 350ML", cervejas, "2203.00.00", "35"))
        self.assertIn("lojas usam", j.situacao.text())
        self.digitar(j.custo, "3,50")
        self.assertEqual(j.preco.text(), "5,40")
        self.digitar(j.margem, "40")
        self.assertEqual(j.preco.text(), "5,90")
        self.assertIn("Sobram R$ 2,40", j.lucro.text())
        self.digitar(j.preco, "7,00")                                      # preço digitado manda: a margem acompanha
        self.assertEqual(j.margem.text(), "50")
        self.digitar(j.custo, "3,00")
        self.assertEqual(j.preco.text(), "7,00")
        j.quantidade.setText("24")
        j.minimo.setText("6")
        self.assertTrue(j.salvar())
        p = self.banco.um("SELECT * FROM produtos WHERE cbarra = ?", (SKOL,))
        self.assertEqual((p["nome"], p["preco_cent"], p["custo_medio_cent"], p["qt_atual"], p["estoque_minimo"], p["ncm"],
                          p["subgrupo_id"]), ("SKOL LATA 350ML", 700, 300, 24, 6, "22030000", cervejas))
        self.assertEqual((j.barras.text(), j.nome.text(), j.feitos.count()), ("", "", 1))        # pronta para o próximo
        self.assertFalse(j.btn_salvar.isEnabled())
        self.assertTrue(j.mudou)

    def test_codigo_que_ja_existe_abre_para_corrigir(self):
        p = CadastroAgil(self.banco, self.ctx.operador_id).cadastrar(SKOL, "SKOL", 500, self.grupos[0], custo_cent=300, estoque=10)
        j = self.tela()
        self.assertTrue(self.bipar(j, SKOL))
        self.assertEqual(self.esperando, [])                               # nada de internet para o que já é da loja
        self.assertEqual((j.nome.text(), j.custo.text(), j.preco.text(), j.margem.text(), j.quantidade.placeholderText()),
                         ("SKOL", "3,00", "5,00", "40", "tem 10"))
        self.digitar(j.preco, "5,50")
        j.quantidade.setText("8")
        self.assertTrue(j.salvar())
        q = self.banco.um("SELECT * FROM produtos WHERE id = ?", (p["id"],))
        self.assertEqual((q["preco_cent"], q["qt_atual"], q["custo_medio_cent"], q["cbarra"]), (550, 8, 300, SKOL))
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM produtos WHERE cbarra = ?", (SKOL,)), 1)
        self.assertTrue(self.bipar(j, SKOL))
        self.assertTrue(j.salvar())
        self.assertIn("Nada mudou", j.situacao.text())

    def test_busca_que_demora_nao_apaga_o_que_a_pessoa_digitou(self):
        j = self.tela(na_hora=False)
        self.bipar(j, SKOL)
        self.assertIn("Procurando", j.situacao.text())
        j.nome.setText("CERVEJA DO JEITO DELA")
        codigo, chegou = self.esperando[0]
        chegou({"nome": "SKOL LATA", "categoria": "", "ncm": "", "foto": None, "fonte": "nuvem"})
        self.assertEqual(j.nome.text(), "CERVEJA DO JEITO DELA")
        j.limpar()
        self.bipar(j, BRAHMA)
        chegou({"nome": "SKOL LATA", "categoria": "", "ncm": "", "foto": None, "fonte": "nuvem"})     # resposta do anterior
        self.assertEqual(j.nome.text(), "")
        self.esperando[1][1](None)                                         # a busca falhou: segue digitando
        self.assertIn("digite o nome", j.situacao.text())

    def test_sem_codigo_recusas_e_custo_acima_do_preco(self):
        j = self.tela()
        self.assertFalse(self.bipar(j, "ABC-1"))
        self.assertIn("só tem números", j.mensagem.text())
        j.sem_codigo()
        self.assertFalse(j.salvar())
        self.assertIn("nome do produto", j.mensagem.text())
        j.nome.setText("GELO 5KG")
        self.assertFalse(j.salvar())
        self.assertIn("preço de venda", j.mensagem.text())
        self.digitar(j.preco, "10,00")
        self.digitar(j.custo, "12,00")
        self.assertIn("Sem lucro", j.lucro.text())
        self.assertFalse(j.salvar())                                       # avisa uma vez
        self.assertTrue(j.salvar())                                        # insistiu: grava
        p = self.banco.um("SELECT * FROM produtos WHERE nome = 'GELO 5KG'")
        self.assertEqual((p["cbarra"], p["custo_medio_cent"], p["ncm"]), (None, 1200, "22019000"))

    def test_ncm_do_nome_aparece_e_quem_apaga_nao_o_recebe_de_volta(self):
        j = self.tela()
        j.sem_codigo()
        j.nome.setText("CERVEJA ARTESANAL")
        j.nome.editingFinished.emit()
        self.assertEqual(j.ncm.text(), "2203.00.00")
        j.nome.setText("VODKA ARTESANAL")
        j.nome.editingFinished.emit()
        self.assertEqual(j.ncm.text(), "2208.60.00")
        j.ncm.clear()
        self.digitar(j.preco, "10,00")
        self.assertTrue(j.salvar())
        self.assertIsNone(self.banco.valor("SELECT ncm FROM produtos WHERE nome = 'VODKA ARTESANAL'"))

    def test_quem_nao_e_gerente_cadastra_sem_ver_custo(self):
        oid = CadastroController(self.banco).salvar("operadores", {"nome": "BAR", "senha": "1234", "nivel": "3"})
        self.ctx.operador = self.ctx.acesso.operador(oid)
        self.ctx.acesso.alterar_nivel_modulo("cad_produtos", 3)
        j = self.tela()
        self.assertIsNone(j.custo)
        self.bipar(j, SKOL)
        j.nome.setText("SKOL")
        self.digitar(j.preco, "5,00")
        self.assertTrue(j.salvar(), j.mensagem.text())
        self.assertEqual(self.banco.valor("SELECT preco_cent FROM produtos WHERE cbarra = ?", (SKOL,)), 500)

    def test_enter_anda_e_no_ultimo_campo_salva(self):
        self.resposta = {"nome": "SKOL LATA", "categoria": "", "ncm": "", "foto": None, "fonte": "internet"}
        j = self.tela()
        self.bipar(j, SKOL)
        self.digitar(j.custo, "3,00")
        for campo in (j.custo, j.margem, j.preco, j.gelada, j.quantidade):
            if campo is not None:
                campo.returnPressed.emit()
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM produtos WHERE cbarra = ?", (SKOL,)), 1)


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteTelaCompletar(BaseCaixaQt):
    def setUp(self):
        super().setUp()
        self.banco.executar("UPDATE produtos SET ativo = 0")
        regra = CadastroAgil(self.banco, self.ctx.operador_id)
        sub = self.banco.valor("SELECT MIN(id) FROM subgrupos")
        self.skol = regra.cadastrar(SKOL, "SKOL LATA", 500, sub, custo_cent=300, ncm="22030000")["id"]
        self.gelo = regra.cadastrar("", "GELO 5KG", 1500, sub)["id"]
        self.carvao = regra.cadastrar("", "CARVAO 3KG", 1000, sub, custo_cent=950)["id"]

    def tela(self, filtro=""):
        from src.ui_qt.completar_cadastro import JanelaCompletar
        j = JanelaCompletar(self.ctx, filtro=filtro)
        j.show()
        self.addCleanup(j.deleteLater)
        self.addCleanup(j.mudancas.clear)
        return j

    def por(self, j, nome, campo, valor):
        for i in range(j.grade.rowCount()):
            if j.grade.item(i, j._coluna("nome")).text() == nome:
                j.grade.item(i, j._coluna(campo)).setText(valor)
                return i
        self.fail(f"{nome} não está na lista")

    def nomes(self, j):
        return [j.grade.item(i, j._coluna("nome")).text() for i in range(j.grade.rowCount())]

    def test_filtros_contam_e_a_busca_acha_por_qualquer_palavra(self):
        j = self.tela()
        self.assertEqual(j.botoes[""].text(), "Todos (3)")
        self.assertEqual(j.botoes["sem_custo"].text(), "Sem custo (1)")
        self.assertFalse(j.botoes["sem_preco"].isEnabled())
        j.filtrar("margem_baixa")
        self.assertEqual(self.nomes(j), ["CARVAO 3KG"])
        j.filtrar("")
        j.busca.setText("5kg gelo")
        self.assertEqual(self.nomes(j), ["GELO 5KG"])
        j.busca.setText("nada disso")
        self.assertIn("Nenhum produto", j.mensagem.text())

    def test_edita_varios_e_salva_de_uma_vez(self):
        j = self.tela()
        self.assertFalse(j.btn_salvar.isEnabled())
        self.por(j, "GELO 5KG", "custo_medio_cent", "7,50")
        linha = self.por(j, "SKOL LATA", "preco_cent", "6,00")
        self.assertEqual(j.grade.item(linha, j._coluna("margem")).text(), "50,00%")
        self.por(j, "GELO 5KG", "cbarra", BRAHMA)
        self.assertEqual(j.btn_salvar.text(), "Salvar 2 produtos")
        self.assertEqual(self.banco.valor("SELECT preco_cent FROM produtos WHERE id = ?", (self.skol,)), 500)   # ainda não gravou
        self.por(j, "SKOL LATA", "preco_cent", "5,00")                     # voltou ao que era: deixa de ser mudança
        self.assertEqual(j.btn_salvar.text(), "Salvar 1 produto")
        self.assertTrue(j.salvar())
        gelo = self.banco.um("SELECT * FROM produtos WHERE id = ?", (self.gelo,))
        self.assertEqual((gelo["custo_medio_cent"], gelo["cbarra"]), (750, BRAHMA))
        self.assertTrue(j.mudou)
        self.assertEqual(j.botoes["sem_custo"].text(), "Sem custo (0)")

    def test_o_que_tem_erro_fica_marcado_e_os_outros_salvam(self):
        j = self.tela()
        self.por(j, "GELO 5KG", "cbarra", SKOL)                            # já é da Skol
        self.por(j, "CARVAO 3KG", "preco_cent", "15,00")
        self.assertFalse(j.salvar())
        self.assertIn("1 salvo(s). Não deu em 1: GELO 5KG", j.mensagem.text())
        self.assertEqual(self.banco.valor("SELECT preco_cent FROM produtos WHERE id = ?", (self.carvao,)), 1500)
        self.assertEqual(list(j.mudancas), [self.gelo])
        self.por(j, "GELO 5KG", "cbarra", "")
        self.assertEqual(j.mudancas, {})

    def test_ncm_sugerido_e_preco_pela_margem(self):
        j = self.tela("sem_ncm")
        self.assertEqual(j.sugerir_ncm(), 2)
        self.assertTrue(j.salvar())
        self.assertEqual(self.banco.valor("SELECT ncm FROM produtos WHERE id = ?", (self.gelo,)), "22019000")
        j.filtrar("")
        self.assertEqual(j.aplicar_margem(), 0)
        self.assertIn("1 a 99", j.mensagem.text())
        j.margem.setText("30")
        j.grade.clearSelection()
        self.assertEqual(j.aplicar_margem(), 0)
        self.assertIn("Marque na lista", j.mensagem.text())
        j.grade.selectAll()
        self.assertEqual(j.aplicar_margem(), 2)                            # o gelo não tem custo
        self.assertIn("1 sem custo", j.mensagem.text())
        self.assertTrue(j.salvar())
        self.assertEqual(self.banco.valor("SELECT preco_cent FROM produtos WHERE id = ?", (self.carvao,)), 1360)

    def test_enter_grava_a_celula_e_desce(self):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        j = self.tela()
        coluna = j._coluna("cbarra")
        j.grade.setCurrentCell(0, coluna)
        j.grade.setFocus()
        j.grade.editItem(j.grade.item(0, coluna))
        editor = j.grade.focusWidget() if j.grade.focusWidget() is not j.grade else QApplication.focusWidget()
        editor.setText(BRAHMA)
        QTest.keyClick(editor, Qt.Key.Key_Return)
        QApplication.processEvents()
        self.assertEqual(j.grade.item(0, coluna).text(), BRAHMA)
        self.assertEqual((j.grade.currentRow(), j.grade.currentColumn()), (1, coluna))

    def test_botoes_no_cadastro_de_produtos(self):
        from PySide6.QtWidgets import QPushButton
        from src.ui_qt.cadastros import JanelaCadastro
        janela = JanelaCadastro(self.ctx, "produtos")
        self.addCleanup(janela.deleteLater)
        textos = [b.text() for b in janela.findChildren(QPushButton)]
        self.assertIn("Cadastrar pelo leitor", textos)
        self.assertIn("Completar o cadastro", textos)
        abertas = []
        janela.formulario_aberto.connect(lambda d: (abertas.append(type(d).__name__), d.done(0)))
        with mock.patch("src.ui_qt.cadastro_agil.JanelaCadastroAgil.exec"), \
                mock.patch("src.ui_qt.completar_cadastro.JanelaCompletar.exec"):
            janela.cadastrar_pelo_leitor()
            janela.completar("sem_custo")
        self.assertEqual(abertas, ["JanelaCadastroAgil", "JanelaCompletar"])


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteConsultaDePreco(BaseCaixaQt):
    """F1: responde quanto custa sem criar venda nem item."""

    def setUp(self):
        super().setUp()
        self.abrir_turno()
        sub = self.banco.valor("SELECT MIN(id) FROM subgrupos")
        regra = CadastroAgil(self.banco, self.ctx.operador_id)
        self.lata = regra.cadastrar(SKOL, "SKOL LATA 350ML", 500, sub, estoque=24, preco_gelada_cent=600)["id"]
        self.litrao = regra.cadastrar("", "SKOL LITRAO", 1200, sub)["id"]

    def consulta(self, texto=""):
        from src.ui_qt.consulta_preco import JanelaConsultaPreco
        j = JanelaConsultaPreco(self.ctx, inicial=texto)
        self.addCleanup(j.deleteLater)
        j.show()
        return j

    def test_leitor_mostra_preco_gelada_e_saldo_sem_mexer_na_venda(self):
        j = self.consulta(SKOL)
        self.assertEqual((j.nome.text(), j.preco.text()), ("SKOL LATA 350ML", "R$ 5,00"))
        self.assertEqual(j.detalhe.text(), "Gelada: R$ 6,00.\nEm estoque: 24.")
        self.assertFalse(j.lista.isVisible())
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas"), 0)

    def test_nome_lista_os_parecidos_e_as_setas_trocam(self):
        j = self.consulta("skol")
        self.assertEqual(j.lista.count(), 2)
        self.assertEqual(j.nome.text(), "SKOL LATA 350ML")
        j._andar(1)
        self.assertEqual((j.nome.text(), j.preco.text()), ("SKOL LITRAO", "R$ 12,00"))
        j.busca.setText("nada parecido")
        self.assertFalse(j.procurar())
        self.assertIn("Nenhum produto", j.mensagem.text())
        self.assertFalse(j.btn_lancar.isEnabled())

    def test_promocao_e_atacado_aparecem(self):
        self.banco.executar("UPDATE produtos SET promo_de = '2000-01-01', promo_ate = '2099-12-31', promo_preco_cent = 400, "
                            "atacado_qtd = 12, preco_atacado_cent = 380 WHERE id = ?", (self.lata,))
        j = self.consulta(SKOL)
        self.assertEqual(j.preco.text(), "R$ 4,00")
        self.assertIn("O preço normal é R$ 5,00", j.detalhe.text())
        self.assertIn("A partir de 12: R$ 3,80 cada.", j.detalhe.text())

    def test_f1_no_caixa_leva_o_que_foi_digitado_e_pode_por_na_venda(self):
        from src.ui_qt import consulta_preco
        caixa = self.janela()
        abertas = []

        def exec_falso(janela):
            abertas.append(janela.nome.text())
            janela.pedir_lancamento()
            return 1
        caixa.ent_codigo.setText("litrao")
        with mock.patch.object(consulta_preco.JanelaConsultaPreco, "exec", exec_falso), \
                mock.patch.object(caixa, "_produto_do_botao") as lancou:
            caixa.consultar_preco()
        self.assertEqual(abertas, ["SKOL LITRAO"])
        lancou.assert_called_once_with(self.litrao)
        self.assertEqual(caixa.acoes["consultar_preco"].text(), "Consultar preço (F1)")


if __name__ == "__main__":
    unittest.main()
