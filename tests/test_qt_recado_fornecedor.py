"""Caixa: o recado do fornecedor aparece numa faixa na visão geral e some quando é encerrado."""
from __future__ import annotations

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from datetime import datetime, timedelta

from src.sync import recado_nuvem
from src.ui_qt.app import JanelaPrincipal
from tests.test_qt_app import BaseQt


class TesteRecadoNaTela(BaseQt):
    def test_faixa_aparece_e_some(self):
        app = self.app()
        id_ = self.ctx.cadastros.salvar("operadores", {"nome": "GERENTE", "senha": "Segura123", "nivel": 4})
        app.ctx.operador = app.ctx.acesso.operador(id_)
        principal = JanelaPrincipal(app)
        principal.mostrar_recado()
        self.assertTrue(principal.recado_nuvem.isHidden())
        ate = (datetime.now() + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
        recado_nuvem.anotar_resposta(self.ctx.banco, {"recado": {"id": 1, "texto": "Manutenção às 23h",
                                                                 "nivel": "alerta", "ate": ate}})
        principal.mostrar_recado()
        self.assertFalse(principal.recado_nuvem.isHidden())
        self.assertEqual(principal.recado_nuvem.text(), "IMPORTANTE · Recado do suporte: Manutenção às 23h")
        recado_nuvem.anotar_resposta(self.ctx.banco, {"recado": {}})
        principal.mostrar_recado()
        self.assertTrue(principal.recado_nuvem.isHidden())
