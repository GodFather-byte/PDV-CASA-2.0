"""Janela da maquininha integrada: manda o valor, espera o cliente pagar e fecha sozinha com o resultado.

Toda conversa com a empresa roda numa thread (a tela não trava); o resultado é gravado na thread principal. A janela só
fecha com um resultado: aprovado, não pago, ou o que o operador leu na maquininha quando a empresa não responde. Esc ou
Cancelar pede o cancelamento e espera a resposta; se o cliente pagou no meio, vale o pagamento.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from time import monotonic

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QVBoxLayout

from src.controllers.maquininha_controller import NOMES, SEM_RESULTADO
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio

TIQUE_MS = 300
CONSULTA_S = 3.0                   # entre uma consulta e outra no primeiro minuto
CONSULTA_LENTA_S = 6.0             # depois disso, para não consultar à toa
AJUDA_CANCELAR = ("Cancele na maquininha: na Point Smart, saia da tela de pagamento e confirme; na Point Pro, segure o "
                  "botão vermelho. Esta janela fecha sozinha.")


class DialogoMaquininha(QDialog):
    """`cobranca` vem de `MaquininhaController.preparar` (nova) ou do banco (`retomada`: ficou sem resultado)."""

    def __init__(self, maquininha, cobranca: dict, parent=None, retomada: bool = False, imprimir: bool = True):
        super().__init__(parent)
        self.maquininha = maquininha
        self.cobranca = cobranca
        self.imprimir = imprimir
        self.ocupada_por = ""
        self.cancelando = False
        self._reenviar = not retomada and not cobranca["provedor_id"]   # retomada nunca manda de novo
        self._enviada_antes = True
        self._pedido = None                    # (futuro, é envio?)
        self._executor = ThreadPoolExecutor(max_workers=1)
        self._inicio, self._proxima = monotonic(), 0.0
        self.setWindowTitle("Maquininha")
        self.setModal(True)
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setSpacing(14)
        titulo = QLabel(f"{NOMES.get(cobranca['forma'], 'Cartão')} de {fmt.fmt_brl(cobranca['valor_cent'])}")
        titulo.setObjectName("titulo")
        titulo.setAlignment(Qt.AlignCenter)
        layout.addWidget(titulo)
        self.estado = QLabel("Perguntando o resultado da cobrança anterior…" if retomada else
                             "Mandando o valor para a maquininha…")
        self.estado.setWordWrap(True)
        self.estado.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.estado)
        a_mao = QHBoxLayout()
        self.btn_aprovou = QPushButton("A maquininha aprovou")
        self.btn_aprovou.clicked.connect(lambda: self.resolver_a_mao(True))
        self.btn_nao_cobrou = QPushButton("Não foi cobrado")
        self.btn_nao_cobrou.clicked.connect(lambda: self.resolver_a_mao(False))
        for botao in (self.btn_aprovou, self.btn_nao_cobrou):
            botao.setAutoDefault(False)
            botao.hide()
            a_mao.addWidget(botao)
        layout.addLayout(a_mao)
        botoes = QHBoxLayout()
        self.btn_conferir = QPushButton("Conferir agora")
        self.btn_conferir.setAutoDefault(False)
        self.btn_conferir.clicked.connect(self._apressar)
        self.btn_cancelar = QPushButton("Cancelar (Esc)")
        self.btn_cancelar.setAutoDefault(False)          # Enter repetido no caixa não pode cancelar a cobrança
        self.btn_cancelar.clicked.connect(self.reject)
        botoes.addWidget(self.btn_conferir)
        botoes.addWidget(self.btn_cancelar)
        layout.addLayout(botoes)
        self.relogio = QTimer(self)
        self.relogio.timeout.connect(self._tique)
        self.relogio.start(TIQUE_MS)

    # ------------------------------------------------------------ conversa com a empresa
    def _apressar(self) -> None:
        self._proxima = 0.0

    def _tique(self) -> None:
        if self._pedido is not None:
            futuro, envio = self._pedido
            if not futuro.done():
                return
            self._pedido = None
            try:
                resposta = futuro.result()
            except Exception as erro:  # noqa: BLE001 - resposta fora do esperado: continua sem saber, tenta de novo
                from src.core import registro
                registro.registrar_excecao(type(erro), erro, erro.__traceback__, origem="maquininha")
                self._agendar()
                self._mostrar_a_mao(f"Não entendi a resposta do Mercado Pago ({type(erro).__name__}). Tentando de novo…")
                return
            self.tratar(resposta, envio)
            return
        if self.relogio.isActive() and monotonic() >= self._proxima:
            self._pedir()

    def _pedir(self) -> None:
        """O próximo pedido: cancelar (se o operador desistiu), mandar (até a empresa dar o número) ou consultar."""
        if self.cancelando == "pedir":
            self.cancelando = True
            self._pedido = (self._executor.submit(self.maquininha.rede_cancelar, self.cobranca), False)
        elif self._reenviar and not self.cobranca["provedor_id"] and not self.cancelando:
            self._enviada_antes = self.maquininha.marcar_envio(self.cobranca["id"])
            self._pedido = (self._executor.submit(self.maquininha.rede_enviar, self.cobranca, self.imprimir), True)
        else:
            self._pedido = (self._executor.submit(self.maquininha.rede_consultar, self.cobranca), False)

    def _agendar(self) -> None:
        self._proxima = monotonic() + (CONSULTA_S if monotonic() - self._inicio < 60 else CONSULTA_LENTA_S)

    def tratar(self, resposta, envio: bool = False) -> None:
        """Grava a resposta e atualiza a janela."""
        self.cobranca = self.maquininha.aplicar(self.cobranca["id"], resposta, self._enviada_antes if envio else True)
        self._agendar()
        situacao = self.cobranca["situacao"]
        if situacao == "aprovado":
            self._terminar(True)
        elif situacao not in SEM_RESULTADO:
            self.ocupada_por = resposta.ocupada_por
            self._terminar(False)
        elif situacao == "conferir":
            self._mostrar_a_mao(f"{self.cobranca['mensagem'] or 'Confira o resultado na maquininha.'}\n"
                                "Olhe a tela ou o comprovante dela e diga o que aconteceu.")
        elif resposta.situacao in (None, "erro", "ocupada"):
            if self.cancelando and not self.cobranca["enviada"]:
                self._desistir_sem_envio()
                return
            self._mostrar_a_mao(f"{resposta.mensagem}\nContinuo tentando. Se a maquininha já mostrou o resultado, diga qual foi."
                                if self.cobranca["enviada"] else
                                f"{resposta.mensagem}\nO valor ainda não foi para a maquininha. Continuo tentando.",
                                self.cobranca["enviada"])
        else:
            self._mostrar_a_mao("", False)
            if self.cancelando:
                self.estado.setText("Cancelando na maquininha…" if resposta.pediu_cancelar else AJUDA_CANCELAR)
            elif resposta.situacao == "na_maquininha":
                self.estado.setText("O valor está na maquininha. Aguardando o cliente pagar…")
            else:
                self.estado.setText("Enviado. Se o valor não aparecer na maquininha, aperte Atualizar nela.")

    def _mostrar_a_mao(self, texto: str, mostrar=True) -> None:
        if texto:
            self.estado.setText(texto)
        for botao in (self.btn_aprovou, self.btn_nao_cobrou):
            botao.setVisible(bool(mostrar))

    # ------------------------------------------------------------ saída
    def _confirmar(self, texto: str) -> bool:
        """Ponto de troca dos testes."""
        caixa = QMessageBox(QMessageBox.Question, "Maquininha", texto, QMessageBox.NoButton, self)
        sim = caixa.addButton("Sim", QMessageBox.YesRole)
        nao = caixa.addButton("Não", QMessageBox.NoRole)
        caixa.setDefaultButton(nao)
        caixa.setEscapeButton(nao)
        caixa.exec()
        return caixa.clickedButton() is sim

    def resolver_a_mao(self, aprovada: bool) -> None:
        valor = fmt.fmt_brl(self.cobranca["valor_cent"])
        if not self._confirmar(
                f"A maquininha mostrou APROVADO, no valor de {valor}?\nSó responda Sim olhando a tela ou o comprovante dela."
                if aprovada else
                f"Tem certeza de que os {valor} NÃO foram cobrados?\nSe houver dúvida, veja em Atividade na maquininha antes."):
            return
        if self.cobranca["situacao"] not in SEM_RESULTADO:      # a resposta chegou enquanto a pergunta estava aberta
            return
        self.cobranca = self.maquininha.resolver_a_mao(self.cobranca["id"], aprovada)
        self._terminar(self.cobranca["situacao"] == "aprovado")

    def _desistir_sem_envio(self) -> None:
        self.cobranca = self.maquininha.desistir_sem_envio(self.cobranca["id"])
        self._terminar(False)

    def _terminar(self, aprovado: bool) -> None:
        self.relogio.stop()
        self._executor.shutdown(wait=False, cancel_futures=True)
        super().accept() if aprovado else super().reject()

    def reject(self) -> None:
        """Esc, X ou Cancelar: pede o cancelamento e espera. A janela só fecha com um resultado."""
        if self.cobranca["situacao"] not in SEM_RESULTADO:
            self._terminar(False)
            return
        if self._pedido is None and not self.maquininha.obter(self.cobranca["id"])["enviada"]:
            self._desistir_sem_envio()
            return
        if self.cancelando is not True:
            self.estado.setText("Cancelando…")
        self.cancelando = "pedir"
        self._apressar()


def cobrar(maquininha, cobranca: dict, parent=None, retomada: bool = False, imprimir: bool = True) -> DialogoMaquininha:
    """Abre a janela e devolve-a já fechada, com a `cobranca` como ficou."""
    maquininha.provedor()                                # na thread principal: lê a credencial do banco uma vez
    dialogo = DialogoMaquininha(maquininha, cobranca, parent, retomada, imprimir)
    dialogo.exec()
    dialogo.deleteLater()
    return dialogo


def escolher_maquininha(maquininha, dialogos) -> str | None:
    """Lista as maquininhas da conta e devolve a escolhida, já pronta para obedecer ao caixa. ErroNegocio se não deu."""
    provedor = maquininha.provedor()
    achadas = provedor.terminais()
    if not isinstance(achadas, list):
        raise ErroNegocio(achadas.mensagem)
    if not achadas:
        raise ErroNegocio("Nenhuma maquininha nesta conta do Mercado Pago. Entre com a conta da loja na maquininha e "
                          "associe-a a uma loja e a um caixa no aplicativo do Mercado Pago.")
    escolhida = dialogos.escolher("Maquininha", "Qual maquininha fica neste caixa? O número de série está na etiqueta de trás.",
                                  [(t.id, f"{t.nome}{'' if t.integrado else ' - ainda não integrada'}") for t in achadas])
    if escolhida is None:
        return None
    terminal = next(t for t in achadas if t.id == escolhida)
    if not terminal.integrado:
        if not dialogos.confirmar(
                "Maquininha", "Esta maquininha ainda funciona sozinha. Integrar agora?\nDepois disso ela só cobra o que o "
                              "caixa mandar, e para digitar valor nela é preciso desligar a integração nas configurações dela.",
                padrao_sim=False):
            return None
        resposta = provedor.integrar(escolhida)
        if resposta.situacao != "integrado":
            raise ErroNegocio(resposta.mensagem)
        dialogos.aviso("Maquininha", resposta.mensagem)
    return escolhida
