"""Tela "O que mudou": depois de atualizar, conta em poucas linhas o que a versão nova trouxe para quem está entrando.

Os textos ficam em src/core/novidades.py. Cada operador vê uma vez cada versão (configuração `novidades_vistas`), e a tela também abre
em Atualizações do programa, com as versões anteriores. Loja nova, sem história, não vê nada: para ela tudo é novo.
"""
from __future__ import annotations

import json

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QFrame, QHBoxLayout, QPushButton, QScrollArea, QVBoxLayout, QWidget

from src.core import edicao, marca, novidades
from src.core import formatacao as fmt
from src.ui_qt.tema import texto
from src.versao import VERSAO, chave, valida

CHAVE_VISTAS = "novidades_vistas"            # JSON {id do operador: última versão que ele viu}


def _vistas(banco) -> dict:
    try:
        dados = json.loads(banco.cfg(CHAVE_VISTAS) or "{}")
    except ValueError:
        return {}
    return dados if isinstance(dados, dict) else {}


def marcar_vista(banco, operador_id: int | None, versao: str = VERSAO) -> None:
    vistas = _vistas(banco)
    vistas[str(operador_id or 0)] = versao
    banco.cfg_set(CHAVE_VISTAS, json.dumps(vistas))


def a_mostrar(banco, operador, versao: str = VERSAO) -> list:
    """As novidades que este operador ainda não viu. Lista vazia: não há nada para mostrar agora."""
    if operador is None:
        return []
    vistas = _vistas(banco)
    antes = str(vistas.get(str(operador.id)) or "")
    if valida(antes) and chave(antes) >= chave(versao):
        return []
    if not vistas and not banco.valor("SELECT 1 FROM vendas LIMIT 1", (), 0):
        marcar_vista(banco, operador.id, versao)            # loja que está começando: nada mudou para ela
        return []
    if not antes:                                           # primeira vez desta pessoa: conta a partir da versão que a loja usava
        from src.atualizacao.cliente import CHAVE_DE_ANTES
        antes = banco.cfg(CHAVE_DE_ANTES) or ""
    return novidades.entre(antes, versao, edicao.atual().chave, "caixa", operador.nivel)


class JanelaNovidades(QDialog):
    def __init__(self, lista: list, parent=None, titulo: str = ""):
        super().__init__(parent)
        self.setWindowTitle("O que mudou")
        self.resize(620, 560)
        geral = QVBoxLayout(self)
        geral.setContentsMargins(20, 18, 20, 16)
        geral.setSpacing(10)
        geral.addWidget(texto(titulo or f"O que mudou no {marca.nome()}", "titulo"))
        rolagem = QScrollArea()
        rolagem.setWidgetResizable(True)
        rolagem.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        miolo = QWidget()
        coluna = QVBoxLayout(miolo)
        coluna.setContentsMargins(0, 0, 8, 0)
        coluna.setSpacing(8)
        for versao, itens in lista:
            coluna.addWidget(texto(f"Versão {versao.versao}, de {fmt.fmt_data(versao.data)}", "legenda"))
            for item in itens:
                cartao = QFrame()
                cartao.setObjectName("cartao")
                dentro = QVBoxLayout(cartao)
                dentro.setContentsMargins(14, 10, 14, 12)
                dentro.setSpacing(3)
                dentro.addWidget(texto(item.titulo, "secao"))
                dentro.addWidget(texto(item.texto, "suave"))
                coluna.addWidget(cartao)
        if not lista:
            coluna.addWidget(texto("Esta versão só tem correções internas.", "suave"))
        coluna.addStretch(1)
        rolagem.setWidget(miolo)
        geral.addWidget(rolagem, 1)
        rodape = QHBoxLayout()
        rodape.addStretch(1)
        self.btn_fechar = QPushButton("Entendi")
        self.btn_fechar.setObjectName("primario")
        self.btn_fechar.setMinimumWidth(130)
        self.btn_fechar.clicked.connect(self.accept)
        rodape.addWidget(self.btn_fechar)
        geral.addLayout(rodape)
        self.btn_fechar.setDefault(True)
        self.btn_fechar.setFocus()


def historico(ctx, parent=None) -> JanelaNovidades:
    """A tela aberta pela pessoa: tudo o que este programa já tem, da versão instalada para trás."""
    nivel = ctx.operador.nivel if ctx.operador is not None else 0
    return JanelaNovidades(novidades.historico(VERSAO, edicao.atual().chave, "caixa", nivel), parent)
