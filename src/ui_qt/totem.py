"""Autoatendimento no tablet: endereço, QR e impressora USB da cozinha."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMessageBox, QPushButton, QVBoxLayout)

from src.core.erros import ErroNegocio
from src.hardware.impressoras_so import listar_impressoras
from src.totem.impressao import imprimir_teste
from src.totem.servico import PORTA_PADRAO, configurar, urls
from src.ui_qt.tema import texto

_CUPOM = "Usar a impressora do cupom"


class DialogoTotem(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Autoatendimento")
        self.resize(680, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(9)
        layout.addWidget(texto("Autoatendimento e funcionário", "titulo"))
        layout.addWidget(texto(
            "O tablet e o celular entram no mesmo Wi-Fi do caixa. Deixe o Will Restaurante aberto. "
            "Não libere esta porta na internet.", "suave"))
        acesso = QGroupBox("Página na rede local")
        form = QFormLayout(acesso)
        self.ativo = QCheckBox("Ligado")
        self.ativo.setChecked(ctx.banco.cfg_bool("totem_ativo"))
        self.porta = QLineEdit(ctx.banco.cfg("totem_porta", str(PORTA_PADRAO)))
        self.operador = QComboBox()
        for linha in ctx.banco.todos("SELECT id, nome FROM operadores WHERE ativo = 1 ORDER BY nome"):
            self.operador.addItem(linha["nome"], linha["id"])
        self.operador.setCurrentIndex(max(0, self.operador.findData(ctx.banco.cfg_int("totem_operador_id", 0))))
        self.impressora = QComboBox()
        self.impressora.setEditable(True)
        self.impressora.addItem(_CUPOM, "")
        for impressora in listar_impressoras():
            if impressora.virtual:
                continue
            self.impressora.addItem(impressora.rotulo, impressora.nome)
        salva = (ctx.banco.cfg("totem_impressora") or "").strip()
        if salva:
            indice = self.impressora.findData(salva)
            if indice < 0:
                self.impressora.addItem(salva, salva)
                indice = self.impressora.findData(salva)
            self.impressora.setCurrentIndex(indice)
        form.addRow("Autoatendimento", self.ativo)
        form.addRow("Porta", self.porta)
        form.addRow("Pedidos do totem em nome de", self.operador)
        form.addRow("Impressora USB da cozinha", self.impressora)
        layout.addWidget(acesso)
        self.pix = texto(self._texto_pix(), "suave")
        self.pix.setWordWrap(True)
        layout.addWidget(self.pix)
        remoto = QGroupBox("Endereço para o tablet e o celular")
        conexao = QHBoxLayout(remoto)
        self.endereco = texto("")
        self.endereco.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.endereco.setWordWrap(True)
        conexao.addWidget(self.endereco, 1)
        self.qr = QLabel()
        self.qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        conexao.addWidget(self.qr)
        layout.addWidget(remoto)
        self.mensagem = texto("", "aviso")
        self.mensagem.setWordWrap(True)
        layout.addWidget(self.mensagem)
        linha = QHBoxLayout()
        self.testar = QPushButton("Testar impressão da cozinha")
        self.testar.clicked.connect(self._testar)
        salvar, fechar = QPushButton("Salvar"), QPushButton("Fechar")
        salvar.setObjectName("primario")
        salvar.clicked.connect(self.salvar)
        fechar.clicked.connect(self.accept)
        linha.addWidget(self.testar)
        linha.addStretch()
        linha.addWidget(fechar)
        linha.addWidget(salvar)
        layout.addLayout(linha)
        self._salvar = salvar
        pode = not ctx.banco.remoto and ctx.operador is not None and ctx.pode("cfg_configuracoes")
        for campo in (self.ativo, self.porta, self.operador, self.impressora, salvar, self.testar):
            campo.setEnabled(pode)
        if not pode:
            self.mensagem.setText("Altere esta configuração no caixa principal, com acesso de configuração.")
        self.mostrar_endereco()

    def _texto_pix(self) -> str:
        ligado = self.ctx.banco.cfg_bool("pix_integrado")
        token = bool((self.ctx.banco.cfg("pix_mp_token") or "").strip())
        if ligado and token:
            return ("Pix integrado ligado. O tablet gera o QR Code com a conta já configurada em "
                    "Configurações > Integrações. O dinheiro cai na conta Mercado Pago da loja.")
        if ligado:
            return "Pix integrado está ligado, mas falta o Access Token em Configurações > Integrações."
        return ("Pix na tela desligado. O cliente ainda pode pedir e pagar depois no caixa. "
                "Para o QR Code no tablet: Configurações > Integrações > Pix integrado.")

    def _nome_impressora(self) -> str:
        nome = (self.impressora.currentText() or "").strip()
        if nome == _CUPOM or nome.lower().startswith("usar a impressora"):
            return ""
        dados = self.impressora.currentData()
        if isinstance(dados, str) and dados and nome.startswith(dados):
            return dados
        return nome

    def mostrar_endereco(self):
        self.qr.clear()
        self.pix.setText(self._texto_pix())
        if self.ctx.banco.remoto:
            self.endereco.setText("Abra esta tela no caixa principal para ver o endereço.")
            return
        if self.ctx.banco.cfg_bool("totem_ativo"):
            porta = self.ctx.banco.cfg_int("totem_porta", PORTA_PADRAO)
            enderecos = urls(porta)
            from src.porteiro.servico import png_qr
            imagem = QPixmap()
            imagem.loadFromData(png_qr(enderecos[0]))
            self.qr.setPixmap(imagem.scaledToWidth(180, Qt.TransformationMode.SmoothTransformation))
            self.endereco.setText("\n".join(enderecos) + "\nNo tablet ou iPhone, abra o endereço e use "
                                  "Adicionar à Tela de Início. A configuração vale em até 2 segundos.")
        else:
            self.endereco.setText("Autoatendimento desligado.")

    def salvar(self):
        try:
            configurar(self.ctx.banco, self.ativo.isChecked(), self.porta.text(),
                       self.operador.currentData(), self._nome_impressora(), self.ctx.operador_id)
        except ErroNegocio as exc:
            self.mensagem.setText(str(exc))
            return
        self.mensagem.setText("Salvo. Abra o endereço no tablet da mesma rede.")
        self.mostrar_endereco()

    def _testar(self):
        resposta = QMessageBox.question(
            self, "Testar impressão da cozinha",
            "Vai sair uma comanda de teste na impressora escolhida. Continuar?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if resposta != QMessageBox.StandardButton.Yes:
            return
        try:
            resultado = imprimir_teste(self.ctx.banco, self._nome_impressora(), self.ctx.operador_id)
        except ErroNegocio as exc:
            self.mensagem.setText(str(exc))
            return
        if resultado["aviso"]:
            self.mensagem.setText(
                f"A impressora não recebeu ({resultado['aviso']}). A comanda de teste foi para a fila do cupom.")
            return
        destino = resultado["impressora"] or "a impressora do cupom"
        self.mensagem.setText(f"Teste enviado para {destino}. Confira se o papel saiu.")
