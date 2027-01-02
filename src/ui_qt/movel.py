"""Celular e tablet: liga a venda pelo Wi-Fi da loja e mostra o QR Code para o aparelho abrir a página."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QCheckBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QPushButton,
                               QVBoxLayout)

from src.core.erros import ErroNegocio
from src.movel.servico import PORTA_PADRAO, configurar, urls
from src.movel.vendas import VendasMovel
from src.porteiro.servico import png_qr
from src.ui_qt.tema import texto


class DialogoMovel(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Celular e tablet")
        self.resize(680, 520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        layout.addWidget(texto("Vender pelo celular ou tablet", "titulo"))
        explica = texto("Cada operador entra com o mesmo login do caixa. No aparelho ele recebe só no Pix com QR Code; dinheiro e "
                        "cartão vão para a fila deste caixa. O aparelho usa o Wi-Fi da loja e este computador precisa ficar com o "
                        "PDV aberto.", "suave")
        explica.setWordWrap(True)
        layout.addWidget(explica)
        quadro = QGroupBox("Neste caixa")
        form = QFormLayout(quadro)
        self.ativo = QCheckBox("Ligado")
        self.ativo.setChecked(ctx.banco.cfg_bool("movel_ativo"))
        self.porta = QLineEdit(ctx.banco.cfg("movel_porta", str(PORTA_PADRAO)))
        form.addRow("Venda no celular", self.ativo)
        form.addRow("Porta", self.porta)
        layout.addWidget(quadro)
        self.pix = texto("", "suave")
        self.pix.setWordWrap(True)
        layout.addWidget(self.pix)
        quadro = QGroupBox("Abrir no aparelho")
        linha = QHBoxLayout(quadro)
        self.endereco = texto("")
        self.endereco.setWordWrap(True)
        self.endereco.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        linha.addWidget(self.endereco, 1)
        self.qr = QLabel()
        linha.addWidget(self.qr)
        layout.addWidget(quadro, 1)
        self.mensagem = texto("", "aviso")
        self.mensagem.setWordWrap(True)
        layout.addWidget(self.mensagem)
        linha = QHBoxLayout()
        self.btn_salvar, fechar = QPushButton("Salvar"), QPushButton("Fechar")
        self.btn_salvar.setObjectName("primario")
        self.btn_salvar.clicked.connect(self.salvar)
        fechar.clicked.connect(self.accept)
        linha.addStretch()
        linha.addWidget(fechar)
        linha.addWidget(self.btn_salvar)
        layout.addLayout(linha)
        pode = not ctx.banco.remoto and ctx.operador is not None and ctx.pode("cfg_configuracoes")
        for campo in (self.ativo, self.porta, self.btn_salvar):
            campo.setEnabled(pode)
        if not pode:
            self.mensagem.setText("Altere no caixa principal, com acesso de configuração.")
        self.mostrar()

    def mostrar(self) -> None:
        banco = self.ctx.banco
        if VendasMovel(banco, self.ctx.operador_id or 0).pix_disponivel():
            self.pix.setText("Pix no aparelho: ligado. O dinheiro cai na conta Mercado Pago da loja e a venda fecha sozinha.")
        else:
            self.pix.setText("Pix no aparelho: falta ligar o Pix integrado e colar o Access Token do Mercado Pago em "
                             "Configurações > Integrações. Até lá, toda venda do celular vai para o caixa receber.")
        self.qr.clear()
        if not banco.cfg_bool("movel_ativo"):
            self.endereco.setText("Desligado. Marque Ligado e salve para aparecer o QR Code.")
            return
        enderecos = urls(banco.cfg_int("movel_porta", PORTA_PADRAO))
        imagem = QPixmap()
        imagem.loadFromData(png_qr(enderecos[0]))
        self.qr.setPixmap(imagem.scaledToWidth(180, Qt.TransformationMode.SmoothTransformation))
        self.endereco.setText("Aponte a câmera do aparelho, no Wi-Fi da loja:\n" + "\n".join(enderecos) +
                              "\n\nSe o Windows perguntar, permita o acesso em redes privadas.")

    def salvar(self) -> None:
        try:
            configurar(self.ctx.banco, self.ativo.isChecked(), self.porta.text(), self.ctx.operador_id)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return
        self.mensagem.setText("Salvo. Vale em até 2 segundos.")
        self.mostrar()
