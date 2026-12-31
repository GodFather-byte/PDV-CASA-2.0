"""Troca de versão com o caixa parado, mesmo com alguém logado e o turno aberto.

A loja que nunca volta para a tela de entrada (a boate, por exemplo) ficava dias na versão velha com a nova pronta ao lado. Agora,
sem ninguém mexer no computador há alguns minutos, sem venda aberta e sem janela esperando resposta, aparece um aviso com contagem:
se alguém estiver ali, toca em Agora não; se não estiver, o programa troca em segundos e volta na tela de entrada.
As regras de quando pode estão em src/atualizacao/cliente.py (`hora_de_trocar`).
"""
from __future__ import annotations

import logging
import time

from PySide6.QtCore import QObject, Qt, QTimer
from PySide6.QtWidgets import QApplication, QDialog, QHBoxLayout, QProgressBar, QPushButton, QVBoxLayout

from src.atualizacao import cliente
from src.hardware.ociosidade import segundos_parado
from src.ui_qt.tema import texto

log = logging.getLogger("pdv.atualizacao")
CONTAGEM_S = 60
DE_NOVO_S = 2 * 60 * 60            # "Agora não": só volta a perguntar depois disto


def trocar_agora(caminho: str) -> dict:
    """Pede a troca noutra ligação com o banco (a do caixa é da linha da tela). Só o que já está no computador: sem rede."""
    from src.atualizacao import rapida
    from src.database.conexao import BancoDados
    banco = BancoDados(caminho, semear=False)
    try:
        return cliente.rodada(banco, somente_local=True, imediata=True, instalar=cliente.disparar_instalacao,
                              trocar=rapida.disparar_troca) or {}
    finally:
        banco.fechar()


class AvisoTroca(QDialog):
    """A contagem. Enter e o leitor de código caem em Agora não: quem chegou para vender não perde o caixa."""

    def __init__(self, versao: str, parent=None, segundos: int = CONTAGEM_S):
        super().__init__(parent)
        self.setWindowTitle("Atualização do programa")
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, True)
        self.setModal(True)
        self.setMinimumWidth(440)
        self.faltam = segundos
        geral = QVBoxLayout(self)
        geral.setContentsMargins(24, 20, 24, 18)
        geral.setSpacing(10)
        geral.addWidget(texto(f"Versão {versao} pronta", "titulo"))
        geral.addWidget(texto("Ninguém está usando o caixa, então o programa vai trocar de versão e voltar em menos de um minuto. "
                              "As vendas e o turno continuam como estão.", "suave"))
        self.barra = QProgressBar()
        self.barra.setRange(0, segundos)
        self.barra.setValue(segundos)
        self.barra.setTextVisible(False)
        self.barra.setFixedHeight(6)
        geral.addWidget(self.barra)
        self.contagem = texto("", "aviso")
        geral.addWidget(self.contagem)
        linha = QHBoxLayout()
        ja = QPushButton("Trocar já")
        ja.setAutoDefault(False)
        ja.clicked.connect(self.accept)
        linha.addWidget(ja)
        linha.addStretch(1)
        self.btn_depois = QPushButton("Agora não")
        self.btn_depois.setObjectName("primario")
        self.btn_depois.setDefault(True)
        self.btn_depois.clicked.connect(self.reject)
        linha.addWidget(self.btn_depois)
        geral.addLayout(linha)
        self._relogio = QTimer(self)
        self._relogio.setInterval(1000)
        self._relogio.timeout.connect(self.passar)
        self._mostrar()
        self.btn_depois.setFocus()

    def _mostrar(self) -> None:
        self.barra.setValue(self.faltam)
        self.contagem.setText(f"Troca em {self.faltam} segundo{'s' if self.faltam != 1 else ''}.")

    def passar(self) -> None:
        self.faltam -= 1
        self._mostrar()
        if self.faltam <= 0:
            self.accept()

    def exec(self) -> int:
        self._relogio.start()
        return super().exec()

    def done(self, resultado) -> None:
        self._relogio.stop()
        super().done(resultado)


class HoraDeAtualizar(QObject):
    """Olha a cada meio minuto se é hora. `app` é o App (src/ui_qt/app.py): dá o banco, a janela e sabe encerrar."""

    def __init__(self, app, parado=segundos_parado, trocar=trocar_agora, perguntar=None):
        super().__init__()
        self.app, self._parado, self._trocar = app, parado, trocar
        self._perguntar = perguntar or (lambda versao: AvisoTroca(versao, app.principal).exec() == QDialog.DialogCode.Accepted)
        self._nao_antes = 0.0
        self._ocupado = False
        self._timer = QTimer(self)
        self._timer.setInterval(30_000)
        self._timer.timeout.connect(self.conferir)

    def iniciar(self) -> None:
        self._timer.start()

    def parar(self) -> None:
        self._timer.stop()

    def conferir(self) -> bool:
        """True quando a troca foi disparada e o programa está fechando."""
        # Na tela de entrada (sem janela principal) quem troca é o serviço de fundo, em dois minutos e sem perguntar.
        if self._ocupado or self.app.principal is None or time.monotonic() < self._nao_antes:
            return False
        if QApplication.activeModalWidget() is not None:            # alguém deixou uma pergunta aberta: não passa por cima
            return False
        try:
            versao = cliente.hora_de_trocar(self.app.banco, self._parado())
        except Exception:  # noqa: BLE001 - atualização nunca atrapalha a venda
            log.exception("Não consegui ver se é hora de atualizar.")
            return False
        if not versao:
            return False
        self._ocupado = True
        try:
            if not self._perguntar(versao):
                self._nao_antes = time.monotonic() + DE_NOVO_S
                return False
            return self.trocar()
        finally:
            self._ocupado = False

    def trocar(self) -> bool:
        """Dispara a troca e fecha o programa por conta própria, com calma, antes de o Windows fechá-lo."""
        try:
            motivo = cliente.caixa_ocupado(self.app.banco)
            resultado = {"acao": "esperar", "motivo": motivo} if motivo else self._trocar(self.app.banco.caminho)
        except Exception:  # noqa: BLE001
            log.exception("A troca de versão não começou.")
            resultado = {}
        if resultado.get("acao") in ("trocar", "instalar"):
            self.app.fechar_para_atualizar()
            return True
        self._nao_antes = time.monotonic() + DE_NOVO_S
        return False
