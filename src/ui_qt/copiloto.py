"""Copiloto no caixa: janela de conversa com a IA da loja.

A conversa e as propostas vêm da nuvem. Nada grava sem o "Confirmar"; a confirmação vira um comando da retaguarda, que
este mesmo caixa aplica na sincronização seguinte. Só quem pode mexer no cadastro de produtos abre o copiloto, porque
ele altera preço e estoque.
"""
from __future__ import annotations

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)

from src.core.erros import ErroNegocio, ErroPermissao
from src.sync import copiloto as nuvem
from src.ui_qt import tema


class _Sinais(QObject):
    pronto = Signal(str, object, object)          # (pedido, resultado ou None, mensagem de erro ou None)


class _Pedido(QRunnable):
    """A rede fora da thread da tela: recebe só cópias do endereço, do cabeçalho e dos dados."""

    def __init__(self, nome, funcao, argumentos, sinais):
        super().__init__()
        self.nome, self.funcao, self.argumentos, self.sinais = nome, funcao, argumentos, sinais

    def run(self):
        try:
            r = self.funcao(*self.argumentos)
        except ErroNegocio as erro:
            self.sinais.pronto.emit(self.nome, None, str(erro))
        except Exception:                                 # noqa: BLE001 - nunca derruba o caixa
            self.sinais.pronto.emit(self.nome, None, "Erro inesperado ao falar com o copiloto. Tente de novo.")
        else:
            self.sinais.pronto.emit(self.nome, r, None)


def exigir_acesso(ctx) -> None:
    """Mesmo direito do cadastro de produtos: o copiloto muda preço e estoque."""
    if ctx.operador is None:
        raise ErroPermissao("Entre no sistema para usar o copiloto.")
    entidade = ctx.cadastros.entidade("produtos")
    ctx.acesso.exigir(ctx.operador, entidade.modulo)


MAX_FOTOS = 3
LADO_MAXIMO = 1280                      # px: dá para ler rótulo e nota, e a foto vai pequena para a nuvem


def reduzir_foto(caminho: str) -> dict:
    """Foto do disco -> {tipo, dados}: JPEG de até 1280 px em base64, pronto para mandar ao copiloto."""
    import base64

    from PySide6.QtCore import QBuffer, QIODevice
    from PySide6.QtGui import QImageReader
    leitor = QImageReader(caminho)
    leitor.setAutoTransform(True)        # respeita a rotação que o celular grava na foto
    imagem = leitor.read()
    if imagem.isNull():
        raise ErroNegocio("Não consegui abrir essa foto. Use um arquivo JPG ou PNG.")
    if max(imagem.width(), imagem.height()) > LADO_MAXIMO:
        imagem = imagem.scaled(LADO_MAXIMO, LADO_MAXIMO, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
    saida = QBuffer()
    saida.open(QIODevice.OpenModeFlag.WriteOnly)
    if not imagem.save(saida, "JPEG", 80):
        raise ErroNegocio("Não consegui preparar essa foto para enviar.")
    return {"tipo": "image/jpeg", "dados": base64.b64encode(bytes(saida.data())).decode("ascii")}


class JanelaCopiloto(QWidget):
    def __init__(self, ctx, parent=None, executar=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.ctx = ctx
        self.mensagens: list[dict] = []
        self.fotos: list[dict] = []          # fotos anexadas que vão na próxima mensagem
        self.ocupado = False
        self.nome = "Copiloto"
        self._pensando = None
        self._cartoes: dict = {}
        self._executar = executar or (lambda tarefa: QThreadPool.globalInstance().start(tarefa))
        self.sinais = _Sinais(self)
        self.sinais.pronto.connect(self._resposta)
        self.setWindowTitle("Copiloto")
        self.resize(520, 680)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        topo = QHBoxLayout()
        self.titulo = tema.texto("Copiloto", "titulo_painel", quebra=False)
        topo.addWidget(self.titulo, 1)
        nova = QPushButton("Nova conversa")
        nova.setObjectName("discreto")
        nova.clicked.connect(self.nova_conversa)
        topo.addWidget(nova)
        layout.addLayout(topo)
        self.aviso = tema.texto("Consulto vendas, estoque e preços, cadastro produtos, ajusto preço e estoque e "
                                "preencho o NCM pela tabela oficial. Aceito foto de produto ou de nota de compra. Nada "
                                "muda no caixa antes de você tocar em Confirmar.", "legenda")
        layout.addWidget(self.aviso)
        self.rolagem = QScrollArea()
        self.rolagem.setWidgetResizable(True)
        self.rolagem.setFrameShape(QFrame.Shape.NoFrame)
        self.area = QWidget()
        self.lista = QVBoxLayout(self.area)
        self.lista.setContentsMargins(0, 0, 0, 0)
        self.lista.setSpacing(8)
        self.lista.addStretch(1)
        self.rolagem.setWidget(self.area)
        layout.addWidget(self.rolagem, 1)
        self.campo = QPlainTextEdit()
        self.campo.setPlaceholderText('Ex.: "vendas por hora de hoje e o que vendeu", "Skol lata agora custa 5,50", '
                                      '"chegaram 2 caixas de Heineken"')
        self.campo.setFixedHeight(70)
        self.campo.setAccessibleName("Mensagem para o copiloto")
        self.campo.installEventFilter(self)
        layout.addWidget(self.campo)
        linha = QHBoxLayout()
        self.situacao = tema.texto("", "legenda")
        linha.addWidget(self.situacao, 1)
        self.foto = QPushButton("📷 Foto")
        self.foto.setObjectName("discreto")
        self.foto.setToolTip(f"Anexar até {MAX_FOTOS} fotos (produto, prateleira, nota de compra)")
        self.foto.clicked.connect(self.escolher_fotos)
        linha.addWidget(self.foto)
        self.enviar = QPushButton("Enviar")
        self.enviar.setObjectName("primario")
        self.enviar.clicked.connect(self.mandar)
        linha.addWidget(self.enviar)
        layout.addLayout(linha)
        self._credenciais = None
        try:
            exigir_acesso(ctx)
            self._credenciais = nuvem.credenciais(ctx.banco)
        except ErroNegocio as erro:
            self._indisponivel(str(erro))
        else:
            self._pedir("info", nuvem.info)

    # ------------------------------------------------------------ rede
    def _pedir(self, nome, funcao, *argumentos):
        base, cabecalho = self._credenciais
        self._executar(_Pedido(nome, funcao, (base, cabecalho, *argumentos), self.sinais))

    def _indisponivel(self, motivo: str):
        self.situacao.setText(motivo)
        self.enviar.setEnabled(False)
        self.campo.setEnabled(False)
        self.foto.setEnabled(False)

    @Slot(str, object, object)
    def _resposta(self, nome, resultado, erro):
        if nome == "info":
            if erro:
                return self._indisponivel(erro)
            self.nome = resultado.get("nome") or "Copiloto"
            self.titulo.setText(self.nome)
            self.setWindowTitle(self.nome)
            if not resultado.get("ativo"):
                return self._indisponivel(resultado.get("motivo") or "O copiloto não está disponível agora.")
            restantes = resultado.get("restantes")
            self.situacao.setText(f"{restantes} perguntas restantes neste mês." if isinstance(restantes, int) else "")
            return None
        if nome == "mensagem":
            self.ocupado = False
            self.enviar.setEnabled(True)
            if self._pensando is not None:
                self._pensando.deleteLater()
                self._pensando = None
            if erro:
                self._balao("⚠ " + erro, meu=False)
                return None
            texto = resultado.get("texto") or "Pronto."
            self.mensagens.append({"papel": "copiloto", "texto": texto})
            self._balao(texto, meu=False)
            for p in resultado.get("propostas") or []:
                self._cartao(p)
            self.campo.setFocus()
            return None
        if nome.startswith("confirmar:"):
            cartao = self._cartoes.get(nome)
            if cartao is None:
                return None
            botoes, rotulo = cartao
            if erro:
                rotulo.setText(erro)
                for b in botoes:
                    b.setEnabled(True)
                return None
            rotulo.setText("Confirmado: o caixa aplica em instantes.")
            for b in botoes:
                b.setVisible(False)
        return None

    # ------------------------------------------------------------ conversa
    def eventFilter(self, objeto, evento):
        from PySide6.QtCore import QEvent
        if objeto is self.campo and evento.type() == QEvent.Type.KeyPress \
                and evento.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                and not evento.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.mandar()
            return True
        return super().eventFilter(objeto, evento)

    def escolher_fotos(self):
        from PySide6.QtWidgets import QFileDialog
        caminhos, _ = QFileDialog.getOpenFileNames(self, "Fotos para o copiloto", "",
                                                   "Fotos (*.jpg *.jpeg *.png *.webp *.bmp)")
        return self.anexar_fotos(caminhos)

    def anexar_fotos(self, caminhos) -> int:
        """Junta as fotos à próxima mensagem. Devolve quantas estão anexadas."""
        for caminho in caminhos or []:
            if len(self.fotos) >= MAX_FOTOS:
                self.situacao.setText(f"No máximo {MAX_FOTOS} fotos por mensagem.")
                break
            try:
                self.fotos.append(reduzir_foto(str(caminho)))
            except ErroNegocio as erro:
                self.situacao.setText(str(erro))
                return len(self.fotos)
        else:
            if self.fotos:
                self.situacao.setText(f"{len(self.fotos)} foto(s) anexada(s). Escreva o pedido e toque em Enviar.")
        return len(self.fotos)

    def mandar(self):
        texto = self.campo.toPlainText().strip()
        if (not texto and not self.fotos) or self.ocupado or self._credenciais is None or not self.enviar.isEnabled():
            return False
        self.campo.clear()
        fotos, self.fotos = self.fotos, []
        texto = texto or "Veja a(s) foto(s)."
        mensagem = {"papel": "usuario", "texto": texto[:3000]}
        if fotos:
            mensagem["imagens"] = fotos
            self.situacao.setText("")
            texto = f"📷 {len(fotos)} foto(s)\n{texto}"
        self.mensagens.append(mensagem)
        self._balao(texto, meu=True)
        self.ocupado = True
        self.enviar.setEnabled(False)
        self._pensando = self._balao("Pensando…", meu=False)
        self._pedir("mensagem", nuvem.mensagem, list(self.mensagens))
        return True

    def nova_conversa(self):
        self.mensagens.clear()
        self.fotos.clear()
        while self.lista.count() > 1:
            item = self.lista.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()

    def _rolar(self):
        barra = self.rolagem.verticalScrollBar()
        barra.setValue(barra.maximum())

    def _balao(self, texto: str, meu: bool) -> QLabel:
        rotulo = QLabel(texto)
        rotulo.setWordWrap(True)
        rotulo.setTextFormat(Qt.TextFormat.PlainText)
        rotulo.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rotulo.setObjectName("copiloto_meu" if meu else "copiloto_dele")
        rotulo.setProperty("meu", meu)
        linha = QHBoxLayout()
        if meu:
            linha.addStretch(1)
        linha.addWidget(rotulo, 4)
        if not meu:
            linha.addStretch(1)
        caixa = QWidget()
        caixa.setLayout(linha)
        linha.setContentsMargins(0, 0, 0, 0)
        self.lista.insertWidget(self.lista.count() - 1, caixa)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(0, self._rolar)
        return caixa

    def _cartao(self, proposta: dict):
        quadro = QFrame()
        quadro.setObjectName("kpi")
        caixa = QVBoxLayout(quadro)
        caixa.setContentsMargins(12, 8, 12, 8)
        caixa.addWidget(tema.texto(str(proposta.get("titulo") or "Alteração"), "subtitulo"))
        linhas = "\n".join("• " + str(l) for l in (proposta.get("linhas") or [])[:60])
        detalhe = tema.texto(linhas)
        detalhe.setTextFormat(Qt.TextFormat.PlainText)
        caixa.addWidget(detalhe)
        acoes = QHBoxLayout()
        ok = QPushButton("Confirmar")
        ok.setObjectName("primario")
        nao = QPushButton("Descartar")
        rotulo = tema.texto("", "legenda")
        acoes.addWidget(ok)
        acoes.addWidget(nao)
        acoes.addWidget(rotulo, 1)
        caixa.addLayout(acoes)
        nome = f"confirmar:{len(self._cartoes) + 1}"
        self._cartoes[nome] = ((ok, nao), rotulo)

        def confirmar():
            ok.setEnabled(False)
            nao.setEnabled(False)
            rotulo.setText("Enviando ao caixa…")
            self._pedir(nome, nuvem.confirmar, proposta)

        def descartar():
            ok.setVisible(False)
            nao.setVisible(False)
            rotulo.setText("Descartado.")

        ok.clicked.connect(confirmar)
        nao.clicked.connect(descartar)
        self.lista.insertWidget(self.lista.count() - 1, quadro)
        return quadro
