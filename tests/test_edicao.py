"""Edição do programa: WillPDV (completo) e Will Adega (só adega) a partir do mesmo código."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.core import edicao
from src.core.erros import ErroNegocio
from src.controllers.config_controller import ConfigController
from src.database import conexao
from src.database.conexao import BancoDados

ADEGA = {edicao.VARIAVEL: "willadega"}


def sem_variavel():
    """Ambiente sem PDV_EDICAO (o CI ou quem roda os testes pode tê-la)."""
    return patch.dict(os.environ, {k: v for k, v in os.environ.items() if k != edicao.VARIAVEL}, clear=True)


class TesteEscolhaDaEdicao(unittest.TestCase):
    def test_sem_nada_e_o_willpdv(self):
        with sem_variavel():
            ed = edicao.atual()
        self.assertEqual((ed.chave, ed.nome, ed.pasta_dados), ("willpdv", "WillPDV", "WILL-PDV"))
        self.assertEqual((ed.fixas, ed.perfil, ed.menu_oculto), ({}, None, frozenset({"hotel"})))   # o hotel é só do Will Hotel

    def test_variavel_escolhe_a_adega(self):
        with patch.dict(os.environ, ADEGA):
            ed = edicao.atual()
        self.assertEqual((ed.nome, ed.perfil, ed.pasta_dados), ("Will Adega", "adega", "WILL-ADEGA"))
        self.assertIn("usar_garotas", ed.fora_das_configuracoes())
        self.assertIn("controle_garcom", ed.fora_das_configuracoes())
        for chave in ("usar_mesas", "num_mesas", "limite_comanda"):          # mesa a adega pode ligar
            self.assertNotIn(chave, ed.fora_das_configuracoes())

    def test_nome_desconhecido_e_erro_para_nao_abrir_os_dados_de_outra_edicao(self):
        with patch.dict(os.environ, {edicao.VARIAVEL: "adega"}), self.assertRaises(ValueError):
            edicao.atual()

    def test_executavel_le_o_arquivo_gravado_pelo_build(self):
        with tempfile.TemporaryDirectory() as pasta, sem_variavel():
            (Path(pasta) / edicao.ARQUIVO).write_text("willadega\n", encoding="utf-8")
            with patch.object(edicao.sys, "frozen", True, create=True), \
                    patch.object(edicao.sys, "executable", str(Path(pasta) / "programa.exe")):
                self.assertEqual(edicao.atual().chave, "willadega")

    def test_cada_edicao_tem_a_sua_pasta_de_dados_no_executavel(self):
        with tempfile.TemporaryDirectory() as pasta, patch.object(conexao.sys, "frozen", True, create=True), \
                patch.dict(os.environ, {"LOCALAPPDATA": pasta}):
            with patch.dict(os.environ, ADEGA):
                self.assertEqual(conexao._raiz_dados(), Path(pasta) / "WILL-ADEGA")
            with patch.dict(os.environ, {edicao.VARIAVEL: "willpdv"}):
                self.assertEqual(conexao._raiz_dados(), Path(pasta) / "WILL-PDV")

    def test_icone_e_logotipo_da_adega_existem(self):
        with patch.dict(os.environ, ADEGA):
            ed = edicao.atual()
            pasta = edicao.pasta_recursos()
        self.assertTrue((pasta / ed.icone).is_file())
        self.assertTrue((pasta / ed.logotipo).is_file())

    def test_linha_de_comando_tira_a_edicao_dos_argumentos(self):
        from src.app import _tirar_edicao
        with sem_variavel():
            self.assertEqual(_tirar_edicao(["--edicao", "willadega", "--autoteste", "saida.txt"]),
                             ["--autoteste", "saida.txt"])
            self.assertEqual(os.environ[edicao.VARIAVEL], "willadega")
            self.assertEqual(_tirar_edicao(["--edicao=willpdv"]), [])
            self.assertEqual(os.environ[edicao.VARIAVEL], "willpdv")


class TestePrepararBanco(unittest.TestCase):
    def setUp(self):
        self.banco = BancoDados(":memory:")
        self.addCleanup(self.banco.fechar)

    def test_willpdv_nao_mexe_em_nada(self):
        with sem_variavel():
            self.assertEqual(edicao.preparar(self.banco), [])
        self.assertEqual(self.banco.cfg("perfil_operacao"), "boate")
        self.assertTrue(self.banco.cfg_bool("usar_mesas"))
        self.assertTrue(self.banco.cfg_bool("usar_garotas"))

    def test_adega_aplica_o_perfil_na_primeira_entrada(self):
        with patch.dict(os.environ, ADEGA):
            mudancas = edicao.preparar(self.banco)
        self.assertTrue(mudancas)
        self.assertEqual((self.banco.cfg("perfil_operacao"), self.banco.cfg("edicao")), ("adega", "willadega"))
        for chave in ("usar_mesas", "usar_garotas", "usar_portaria", "usar_rodizio", "usar_prepago"):
            self.assertFalse(self.banco.cfg_bool(chave), chave)
        self.assertTrue(self.banco.cfg_bool("usar_caderneta"))
        self.assertTrue(self.banco.cfg_bool("usar_delivery"))
        self.assertIsNotNone(self.banco.um("SELECT id FROM grupos WHERE nome = 'BEBIDAS'"))

    def taxa_do_credito(self):
        return self.banco.valor("SELECT acrescimo_cent FROM tipos_pagamento WHERE tipo = 'Cartão Crédito'")

    def test_adega_nao_cobra_a_taxa_do_credito_e_recebe_direto(self):
        self.assertEqual(self.taxa_do_credito(), 500)                            # de fábrica (boate)
        with patch.dict(os.environ, ADEGA):
            edicao.preparar(self.banco)
        self.assertEqual(self.taxa_do_credito(), 0)
        self.assertTrue(self.banco.cfg_bool("pagamento_direto"))

    def test_adega_ja_instalada_perde_a_taxa_uma_vez_e_o_dono_decide_depois(self):
        with patch.dict(os.environ, ADEGA):
            self.banco.cfg_set("edicao", "willadega")                            # instalada antes desta versão
            edicao.preparar(self.banco)
            self.assertEqual(self.taxa_do_credito(), 0)
            self.banco.executar("UPDATE tipos_pagamento SET acrescimo_cent = 500 WHERE tipo = 'Cartão Crédito'")
            ConfigController(self.banco).salvar_config({"pagamento_direto": "N"})
            edicao.preparar(self.banco)
        self.assertEqual(self.taxa_do_credito(), 500)                            # o dono pôs de volta: fica
        self.assertFalse(self.banco.cfg_bool("pagamento_direto"))

    def test_adega_mantem_acrescimo_de_outro_valor_e_o_willpdv_mantem_a_taxa(self):
        self.banco.executar("UPDATE tipos_pagamento SET acrescimo_cent = 200 WHERE tipo = 'Cartão Débito'")
        with sem_variavel():
            edicao.preparar(self.banco)
        self.assertEqual(self.taxa_do_credito(), 500)
        self.assertFalse(self.banco.cfg_bool("pagamento_direto"))
        with patch.dict(os.environ, ADEGA):
            edicao.preparar(self.banco)
        self.assertEqual(self.banco.valor("SELECT acrescimo_cent FROM tipos_pagamento WHERE tipo = 'Cartão Débito'"), 200)

    def test_ajuste_do_dono_fica_e_modulo_de_boate_volta_a_desligar(self):
        with patch.dict(os.environ, ADEGA):
            edicao.preparar(self.banco)
            ConfigController(self.banco).salvar_config({"usar_delivery": "N"})     # ajuste do dono: vale
            self.banco.cfg_set("usar_garotas", "S")                               # ligado por fora: não vale
            self.assertEqual(edicao.preparar(self.banco), [])                     # o perfil não é reaplicado
        self.assertFalse(self.banco.cfg_bool("usar_delivery"))
        self.assertFalse(self.banco.cfg_bool("usar_garotas"))

    def test_configuracoes_recusam_ligar_modulo_de_boate_na_adega(self):
        with patch.dict(os.environ, ADEGA):
            edicao.preparar(self.banco)
            config = ConfigController(self.banco)
            with self.assertRaises(ErroNegocio):
                config.salvar_config({"usar_garotas": "S"})
            config.salvar_config({"usar_garotas": "N", "usar_delivery": "S"})     # o mesmo valor fixo passa
            config.salvar_config({"usar_mesas": "S", "num_mesas": "12"})          # mesa a adega pode ligar: cliente que paga na saída
            self.assertTrue(self.banco.cfg_bool("usar_mesas"))
            edicao.preparar(self.banco)                                            # e a próxima entrada não desliga
            self.assertTrue(self.banco.cfg_bool("usar_mesas"))
            config.salvar_config({"usar_mesas": "N"})
        with sem_variavel():
            ConfigController(self.banco).salvar_config({"usar_garotas": "S"})       # no WillPDV continua livre
        self.assertTrue(self.banco.cfg_bool("usar_garotas"))


class TesteConfiguracoesQueALojaNaoTem(unittest.TestCase):
    """O que a loja não usa não aparece nas configurações: nem no caixa, nem na retaguarda da nuvem, nem no copiloto."""
    BOATE = {"usar_garotas", "usar_portaria", "usar_quartos", "usar_rodizio", "usar_prepago", "codigo_comissao",
             "codigo_saida", "codigo_consumo_garota", "codigo_ficha_sangria", "porteiro_ativo", "porteiro_porta",
             "consumacao_minima", "show_valores", "comissao_em_pontos", "quartos_qtd", "usar_hotel", "hotel_checkin_hora"}

    def test_adega_nao_tem_configuracao_de_casa_noturna(self):
        for usa_mesas in (True, False):
            self.assertFalse(self.BOATE - edicao.ocultas_na_loja("willadega", usa_mesas), usa_mesas)

    def test_opcoes_das_mesas_so_existem_com_as_mesas_ligadas(self):
        self.assertFalse(edicao.CHAVES_MESAS & edicao.ocultas_na_loja("willadega", True))
        self.assertTrue(edicao.CHAVES_MESAS <= edicao.ocultas_na_loja("willadega", False))
        self.assertTrue(edicao.CHAVES_MESAS <= edicao.ocultas_na_loja("willpdv", False))     # boate só no balcão: idem
        for chave in ("willadega", "willpdv", "willrestaurante"):
            self.assertNotIn("usar_mesas", edicao.ocultas_na_loja(chave, False), chave)      # a chave de ligar fica

    def test_boate_continua_com_tudo_que_e_dela(self):
        fora = edicao.ocultas_na_loja("willpdv", True)
        self.assertFalse(fora & (self.BOATE - {"usar_hotel", "hotel_checkin_hora"}))
        self.assertEqual(edicao.ocultas_na_loja("edição que não existe", True), fora)       # desconhecida: WillPDV
        self.assertEqual(edicao.ocultas_na_loja("", True), fora)

    def test_edicoes_sem_garotas_nao_mostram_o_codigo_do_consumo_delas(self):
        for chave, ed in edicao.EDICOES.items():
            if ed.fixas.get("usar_garotas") == "N":
                self.assertIn("codigo_consumo_garota", ed.fora_das_configuracoes(), chave)

    def test_regra_segue_o_banco_do_caixa(self):
        banco = BancoDados(":memory:")
        self.addCleanup(banco.fechar)
        with patch.dict(os.environ, ADEGA):
            edicao.preparar(banco)
            self.assertIn("num_mesas", edicao.ocultas_agora(banco))
            self.assertFalse(banco.cfg_bool("porteiro_ativo"))
            banco.cfg_set("usar_mesas", "S")
            self.assertNotIn("num_mesas", edicao.ocultas_agora(banco))
            self.assertIn("porteiro_ativo", edicao.ocultas_agora(banco))
            with self.assertRaises(ErroNegocio):
                ConfigController(banco).salvar_config({"porteiro_ativo": "S"})     # portaria é da casa noturna


class TesteLicencaPorEdicao(unittest.TestCase):
    """Cada edição tem a sua licença: a edição vai dentro do código assinado."""
    SEMENTE = bytes(range(32))

    def setUp(self):
        from src.core import ed25519
        self.publica = ed25519.chave_publica(self.SEMENTE)
        self.banco = BancoDados(":memory:")
        self.banco.cfg_set("licenca_exigir", "S")
        self.addCleanup(self.banco.fechar)
        self.hoje = __import__("datetime").date(2026, 10, 25)

    def codigo(self, edicao_programa="willpdv", loja="ADEGA-1"):
        from src.core import licenca
        return licenca.gerar_licenca(self.SEMENTE, loja, 30, self.hoje, edicao_programa)

    def test_licenca_do_willpdv_continua_sem_o_campo_da_edicao(self):
        import base64, json
        from src.core import licenca
        carga = self.codigo().split(".")[1]
        dados = json.loads(base64.urlsafe_b64decode(carga + "=" * (-len(carga) % 4)))
        self.assertNotIn("edicao", dados)                          # o mesmo formato das licenças já entregues
        self.assertEqual(licenca.ler_licenca(self.codigo(), self.publica)["edicao"], "willpdv")
        self.assertEqual(licenca.ler_licenca(self.codigo("willadega"), self.publica)["edicao"], "willadega")
        with self.assertRaises(ValueError):
            licenca.gerar_licenca(self.SEMENTE, "ADEGA-1", 30, self.hoje, "adega")

    def test_adega_so_aceita_a_licenca_da_adega(self):
        from src.core import licenca
        with patch.dict(os.environ, ADEGA):
            with self.assertRaises(licenca.LicencaInvalida) as erro:
                licenca.ativar(self.banco, self.codigo(), self.hoje, self.publica)
            self.assertIn("WillPDV", str(erro.exception))
            lic = licenca.ativar(self.banco, self.codigo("willadega"), self.hoje, self.publica)
            self.assertEqual(lic["edicao"], "willadega")
            self.assertEqual(licenca.estado(self.banco, self.hoje, self.publica).situacao, "ok")

    def test_willpdv_nao_aceita_a_licenca_da_adega(self):
        from src.core import licenca
        with sem_variavel():
            with self.assertRaises(licenca.LicencaInvalida) as erro:
                licenca.ativar(self.banco, self.codigo("willadega"), self.hoje, self.publica)
            self.assertIn("Will Adega", str(erro.exception))
            self.banco.cfg_set("licenca_token", self.codigo("willadega"))     # gravada por fora: não vale
            estado = licenca.estado(self.banco, self.hoje, self.publica)
        self.assertEqual(estado.situacao, "sem_licenca")
        self.assertIn("Will Adega", estado.mensagem)


try:
    from tests.test_qt_app import BaseQt
    from src.ui_qt.app import App, JanelaPrincipal
    from src.ui_qt.configuracoes import JanelaConfiguracoes
    from src.ui_qt.login import JanelaLogin
except ImportError:                                   # pragma: no cover - sem PySide6 estes testes não rodam
    BaseQt = None

if BaseQt is not None:
    class TesteTelasDaAdega(BaseQt):
        def principal(self):
            app = self.app()
            app.ctx.operador = app.ctx.acesso.autenticar("ADM", "ADM")
            return self.janela(JanelaPrincipal(app))

        def test_menu_com_a_marca_da_adega_e_sem_cozinha(self):
            with patch.dict(os.environ, ADEGA):
                edicao.preparar(self.banco)
                janela = self.principal()
            self.assertTrue(janela.windowTitle().startswith("Will Adega"))       # sem loja cadastrada, só o programa
            self.assertNotIn("Qt piloto", janela.windowTitle())
            self.assertFalse(janela.logo_edicao.pixmap().isNull())
            janela.show()
            janela.filtrar_modulos("")
            self.assertFalse(janela.botoes["cozinha"].isVisible())
            self.assertFalse(janela.botoes["totem"].isVisible())
            self.assertTrue(janela.botoes["caixa"].isVisible())
            self.assertFalse(janela.faixa_noite.isVisible())                 # sem mesas: sem a "noite ao vivo"

        def test_adega_que_liga_a_cozinha_ganha_o_botao_dela_no_menu(self):
            with patch.dict(os.environ, ADEGA):
                edicao.preparar(self.banco)
                self.banco.cfg_set("usar_cozinha_bar", "S")                  # adega que serve lanche e porção
                janela = self.principal()
                janela.show()
                janela.filtrar_modulos("")
                self.assertTrue(janela.botoes["cozinha"].isVisible())
                self.assertTrue(janela.botoes["cozinha"].isEnabled())
                self.banco.cfg_set("usar_cozinha_bar", "N")
                janela.filtrar_modulos("")
                self.assertFalse(janela.botoes["cozinha"].isVisible())

        def test_entrada_da_adega_com_a_marca_will_adega_e_sem_aviso_de_piloto(self):
            from PySide6.QtWidgets import QLabel
            with patch.dict(os.environ, ADEGA):
                login = self.janela(JanelaLogin(self.ctx))
            textos = [r.text() for r in login.findChildren(QLabel)]
            self.assertEqual(login.windowTitle(), "Will Adega • Entrada")
            self.assertIn("WILL ADEGA", textos)
            self.assertNotIn("WILLPDV", textos)
            self.assertFalse(any("Piloto" in t or "Superações" in t for t in textos))
            with sem_variavel():
                login = self.janela(JanelaLogin(self.ctx))
            textos = [r.text() for r in login.findChildren(QLabel)]
            self.assertIn("WILLPDV", textos)
            self.assertIn("Piloto Qt • Interface em validação", textos)

        def test_willpdv_continua_igual(self):
            with sem_variavel():
                janela = self.principal()
                login = self.janela(JanelaLogin(self.ctx))
            self.assertTrue(janela.windowTitle().startswith("WillPDV • "))
            self.assertTrue(janela.windowTitle().endswith(" • Qt piloto"))
            self.assertTrue(janela.logo_edicao.pixmap().isNull())
            self.assertEqual(login.windowTitle(), "WillPDV • Entrada Qt")
            janela.show()
            janela.filtrar_modulos("")
            self.assertTrue(janela.botoes["cozinha"].isVisible())
            self.assertFalse(janela.botoes["totem"].isVisible())

        def test_configuracoes_da_adega_sem_garotas_e_com_a_opcao_de_mesas(self):
            self.admin()
            with patch.dict(os.environ, ADEGA):
                edicao.preparar(self.banco)
                janela = self.janela(JanelaConfiguracoes(self.ctx))
                campos = {chave for secao in janela.campos.values() for chave in secao}
                for chave in ("usar_garotas", "codigo_comissao", "codigo_saida", "controle_garcom", "consumacao_minima",
                              "codigo_consumo_garota", "codigo_ficha_sangria", "porteiro_ativo"):
                    self.assertNotIn(chave, campos)
                for chave in ("usar_caderneta", "usar_delivery", "agrupar_itens_balcao", "tema_visual", "usar_mesas",
                              "bandeira2_ativa"):
                    self.assertIn(chave, campos)
                self.ctx.config.salvar_config(janela._valores("parametros"))     # gravar a aba não esbarra nos fixos

        def test_adega_so_no_balcao_nao_ve_opcao_de_mesa_nem_aba_vazia(self):
            """Antes a adega sem mesas via 10000 comandas, limite da comanda e uma aba inteira só com opções de mesa."""
            from PySide6.QtWidgets import QLabel
            from src.ui_qt.configuracoes import SECOES
            self.admin()
            with patch.dict(os.environ, ADEGA):
                edicao.preparar(self.banco)
                janela = self.janela(JanelaConfiguracoes(self.ctx))
                campos = {chave for secao in janela.campos.values() for chave in secao}
                self.assertFalse(campos & edicao.CHAVES_MESAS)
                self.assertFalse(janela.abas.isTabVisible(SECOES.index("preferencias")))
                self.assertTrue(janela.abas.isTabVisible(SECOES.index("parametros")))
                self.assertEqual(janela.abas.currentIndex(), SECOES.index("loja"))
                textos = " ".join(r.text() for r in janela.findChildren(QLabel)).lower()
                for palavra in ("garota", "porteiro", "portaria", "ficha na comanda", "quarto", "consumação"):
                    self.assertNotIn(palavra, textos)
                janela.abas.setCurrentIndex(SECOES.index("parametros"))
                janela.campos["parametros"]["usar_mesas"].setChecked(True)
                self.assertTrue(janela.salvar())
                self.assertIn("Feche e abra as Configurações", janela.mensagem.text())
                self.assertTrue(self.banco.cfg_bool("usar_mesas"))
                com_mesas = self.janela(JanelaConfiguracoes(self.ctx))
                campos = {chave for secao in com_mesas.campos.values() for chave in secao}
                self.assertTrue(edicao.CHAVES_MESAS <= campos)                     # a adega com mesas ajusta as mesas
                self.assertTrue(com_mesas.abas.isTabVisible(SECOES.index("preferencias")))
                com_mesas.abas.setCurrentIndex(SECOES.index("parametros"))
                com_mesas.campos["parametros"]["num_mesas"].setText("12")
                self.assertTrue(com_mesas.salvar())
                self.assertEqual(com_mesas.mensagem.text(), "Configurações desta aba salvas.")
                self.assertEqual(self.banco.cfg("num_mesas"), "12")

        def test_adega_com_mesas_nao_tem_porteiro_no_menu(self):
            with patch.dict(os.environ, ADEGA):
                edicao.preparar(self.banco)
                self.banco.cfg_set("usar_mesas", "S")
                janela = self.principal()
                janela.show()
                janela.filtrar_modulos("porteiro")
                self.assertFalse(janela.botoes["porteiro"].isVisible())
            with sem_variavel():
                boate = self.principal()
                boate.show()
                boate.filtrar_modulos("porteiro")
                self.assertTrue(boate.botoes["porteiro"].isVisible())               # na boate continua

        def test_caixa_da_adega_so_balcao_e_sem_comissoes(self):
            from src.ui_qt.caixa import JanelaCaixa
            self.admin()
            with patch.dict(os.environ, ADEGA):
                edicao.preparar(self.banco)
                caixa = self.janela(JanelaCaixa(self.ctx))
            caixa.show()
            self.assertFalse(caixa.com_mesas)
            self.assertFalse(caixa.btn_comissoes.isVisible())

        def test_iniciar_o_programa_prepara_a_adega(self):
            with patch.dict(os.environ, ADEGA):
                app = self.app()
                app.iniciar(servicos=False)
            self.assertEqual(self.banco.cfg("perfil_operacao"), "adega")
            self.assertFalse(self.banco.cfg_bool("usar_mesas"))


if __name__ == "__main__":
    unittest.main()
