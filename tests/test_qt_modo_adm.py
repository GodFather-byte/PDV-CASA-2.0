"""Caixa: depois de fechar o caixa volta à tela de operador, e o ADM entra por cima do caixa sem fechar turno nem
venda, voltando sozinho ao operador."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from unittest.mock import patch

from tests.test_qt_app import BaseQt
from src.ui_qt.app import JanelaPrincipal


class _Dialogos:
    def __init__(self, textos):
        self.textos, self.erros = list(textos), []

    def pedir_texto(self, *_a, **_k):
        return self.textos.pop(0) if self.textos else None

    def erro(self, titulo, texto):
        self.erros.append(texto)


class TesteModoAdm(BaseQt):
    def preparar(self):
        app = self.app()
        id_ = self.ctx.cadastros.salvar("operadores", {"nome": "CAIXA", "senha": "Segura123", "nivel": 0})
        app.ctx.operador = app.ctx.acesso.operador(id_)
        app.principal = JanelaPrincipal(app)
        caixa = app.principal.abrir_caixa()
        return app, caixa

    def test_adm_entra_por_cima_do_caixa_e_volta(self):
        app, caixa = self.preparar()
        caixa.dialogos = _Dialogos(["senha-errada"])
        caixa.entrar_como_adm()
        self.assertIn("não é ADM", caixa.dialogos.erros[-1])
        self.assertEqual(app.ctx.operador.nome, "CAIXA")
        caixa.dialogos = _Dialogos(["ADM"])
        caixa.entrar_como_adm()
        principal = app.principal
        self.assertEqual(app.ctx.operador.nome, "ADM")
        self.assertFalse(caixa.isEnabled())                       # o caixa fica parado enquanto o ADM mexe
        self.assertTrue(principal.btn_voltar_operador.isVisibleTo(principal))
        self.assertIn("CAIXA", principal.btn_voltar_operador.text())
        self.assertTrue(principal._timer_adm.isActive())
        principal.btn_voltar_operador.click()
        self.assertEqual(app.ctx.operador.nome, "CAIXA")
        self.assertTrue(caixa.isEnabled())
        self.assertFalse(principal._timer_adm.isActive())
        eventos = [r["evento"] for r in self.banco.todos("SELECT evento FROM log_eventos ORDER BY id")] \
            if self.banco.valor("SELECT COUNT(*) FROM sqlite_master WHERE name = 'log_eventos'", (), 0) else []
        if eventos:
            self.assertIn("adm_entrou_no_caixa", eventos)
            self.assertIn("adm_saiu_do_caixa", eventos)

    def test_caixa_em_tela_cheia_sai_da_frente_do_menu_e_volta_como_estava(self):
        """No Windows a janela filha fica sempre sobre a mãe: o caixa em tela cheia cobria o menu do ADM."""
        app, caixa = self.preparar()
        self.assertTrue(caixa.isFullScreen())
        caixa.dialogos = _Dialogos(["ADM"])
        caixa.entrar_como_adm()
        self.assertFalse(caixa.isVisible())
        self.assertTrue(app.principal.isVisible())
        self.assertFalse(app.principal.btn_entrar_adm.isVisible())
        self.assertIs(app.principal.abrir_caixa(), caixa)          # "Caixa" no menu devolve ao operador, não abre outro
        self.assertEqual(app.ctx.operador.nome, "CAIXA")
        self.assertTrue(caixa.isVisible() and caixa.isEnabled() and caixa.isFullScreen())

    def test_adm_mexe_em_cadastro_e_operadores_com_venda_aberta_e_o_x_volta_ao_caixa(self):
        app, caixa = self.preparar()
        principal = app.principal
        self.assertFalse(app.ctx.pode("cad_operadores"))
        caixa.dialogos = _Dialogos(["ADM"])
        caixa.entrar_como_adm()
        self.assertTrue(app.ctx.pode("cad_operadores"))
        self.assertIsNotNone(principal.abrir_cadastro("operadores"))
        with patch.object(app, "encerrar") as encerrar:
            principal.close()
        encerrar.assert_not_called()                               # o X não fecha o sistema no modo ADM
        self.assertTrue(principal.isVisible())
        self.assertEqual(app.ctx.operador.nome, "CAIXA")
        self.assertEqual(list(principal.janelas), ["caixa"])       # as telas do ADM fecharam, o caixa ficou
        self.assertTrue(caixa.isVisible())

    def test_adm_entra_pelo_menu_sem_caixa_aberto(self):
        app, caixa = self.preparar()
        principal = app.principal
        caixa.close()
        principal.janelas.pop("caixa", None)
        principal.show()
        principal.atualizar()
        self.assertTrue(principal.btn_entrar_adm.isVisible())
        self.assertFalse(principal.pedir_adm(_Dialogos([])))        # desistiu da senha
        self.assertEqual(app.ctx.operador.nome, "CAIXA")
        self.assertTrue(principal.pedir_adm(_Dialogos(["ADM"])))
        self.assertEqual((app.ctx.operador.nome, principal.btn_voltar_operador.text()), ("ADM", "Voltar para CAIXA"))
        principal.btn_voltar_operador.click()
        self.assertEqual(app.ctx.operador.nome, "CAIXA")
        self.assertFalse(principal.pedir_adm(_Dialogos(["errada"])))
        app.ctx.operador = app.ctx.acesso.autenticar("ADM", "ADM")
        principal.atualizar()
        self.assertFalse(principal.btn_entrar_adm.isVisible())     # quem já é ADM não vê o botão

    def test_volta_sozinho_depois_do_tempo(self):
        app, caixa = self.preparar()
        caixa.dialogos = _Dialogos(["ADM"])
        caixa.entrar_como_adm()
        app.principal._timer_adm.timeout.emit()                  # passaram 5 minutos sem mexer
        self.assertEqual(app.ctx.operador.nome, "CAIXA")
        self.assertTrue(caixa.isEnabled())

    def test_depois_de_fechar_o_caixa_volta_para_a_tela_de_operador(self):
        app, caixa = self.preparar()
        with patch.object(app, "encerrar_sessao") as encerrar:
            caixa._voltar_ao_login()
        encerrar.assert_called_once()
        self.assertTrue(self.banco.cfg_bool("voltar_login_apos_fechar", True))
