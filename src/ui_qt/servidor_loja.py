"""Servidor da loja: escolher o papel deste caixa, a senha da ligação e ver com quem ele está falando."""
from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLineEdit, QMessageBox, QPushButton,
                               QVBoxLayout)

from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.loja import cofre
from src.loja.conversa import nome_do_caixa
from src.loja.servico import configurar, estado
from src.ui_qt import sinais
from src.ui_qt.tema import texto


def resumo(banco) -> list[dict]:
    """Os outros caixas: nome, há quanto tempo falaram, quantos produtos bateram com os daqui e quantos não."""
    linhas = []
    for c in banco.todos("SELECT * FROM loja_caixas ORDER BY nome"):
        r = banco.um("SELECT COUNT(*) AS n, SUM(meu_id IS NULL) AS sem FROM loja_outros WHERE caixa = ? AND saldo IS NOT NULL", (c["id"],))
        linhas.append({"id": c["id"], "nome": c["nome"], "minutos": fmt.minutos_entre(c["visto_em"]), "produtos": r["n"], "sem_par": r["sem"] or 0})
    return linhas


def ha(minutos: int) -> str:
    if minutos < 2:
        return "falando agora"
    return f"última notícia há {minutos} min" if minutos < 120 else f"última notícia há {minutos // 60} h" if minutos < 2880 \
        else f"última notícia há {minutos // 1440} dias"


class DialogoServidorLoja(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx, banco = ctx, ctx.banco
        self.setWindowTitle("Servidor da loja")
        self.resize(720, 560)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(10)
        layout.addWidget(texto("Servidor da loja", "titulo"))
        explica = texto("Os caixas continuam separados: cada um vende no banco dele, mesmo com o servidor desligado. Pelo cabo ou Wi-Fi da "
                        "loja, sem usar a internet, um fica sabendo quanto o outro tem de cada produto. Preço, código de barras e produto "
                        "novo mudados num caixa passam para o outro.", "suave")
        explica.setWordWrap(True)
        layout.addWidget(explica)
        quadro = QGroupBox("Este computador")
        form = QFormLayout(quadro)
        self.papel = QComboBox()
        for rotulo, valor in (("Não usar", ""), ("É o servidor da loja (fica sempre ligado)", "servidor"), ("É outro caixa da loja", "caixa")):
            self.papel.addItem(rotulo, valor)
        self.papel.setCurrentIndex(max(0, self.papel.findData(banco.cfg("loja_papel"))))
        self.nome = QLineEdit(banco.cfg("loja_nome") or nome_do_caixa(banco))
        self.nome.setMaxLength(30)
        self.senha = QLineEdit(banco.cfg("loja_senha"))
        self.senha.setPlaceholderText("A mesma em todos os caixas")
        linha = QHBoxLayout()
        linha.addWidget(self.senha, 1)
        self.btn_criar = QPushButton("Criar senha")
        self.btn_criar.clicked.connect(lambda: self.senha.setText(cofre.nova_senha()))
        linha.addWidget(self.btn_criar)
        self.endereco = QLineEdit(banco.cfg("loja_endereco"))
        self.endereco.setPlaceholderText("Vazio: procura sozinho na rede")
        form.addRow("Papel", self.papel)
        form.addRow("Nome deste caixa", self.nome)
        form.addRow("Senha da ligação", linha)
        form.addRow("Endereço do servidor", self.endereco)
        layout.addWidget(quadro)
        quadro = QGroupBox("Ligação")
        coluna = QVBoxLayout(quadro)
        self.situacao = texto("")
        self.situacao.setWordWrap(True)
        self.outros = texto("")
        self.outros.setWordWrap(True)
        coluna.addWidget(self.situacao)
        coluna.addWidget(self.outros)
        self.btn_esquecer = QPushButton("Tirar um caixa da conta...")
        self.btn_esquecer.clicked.connect(self.esquecer)
        coluna.addWidget(self.btn_esquecer)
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
        pode = not banco.remoto and ctx.operador is not None and ctx.pode("cfg_configuracoes")
        for campo in (self.papel, self.nome, self.senha, self.btn_criar, self.endereco, self.btn_salvar):
            campo.setEnabled(pode)
        if not pode:
            self.senha.setEchoMode(QLineEdit.EchoMode.Password)
            self.mensagem.setText("Para mudar, entre com acesso de configuração.")
        self._relogio = QTimer(self)
        self._relogio.setInterval(2000)
        sinais.ligar_metodo(self._relogio.timeout, self, "atualizar")
        self._relogio.start()
        self.atualizar()

    def atualizar(self) -> None:
        if not estado.papel:
            self.situacao.setText("Desligado.")
        elif estado.ok:
            self.situacao.setText("Ligado. Este caixa é o servidor." if estado.papel == "servidor" else f"Ligado ao servidor em {estado.endereco}.")
        else:
            self.situacao.setText(f"{estado.texto} Este caixa vende normal e acerta tudo quando a ligação voltar.")
        linhas = resumo(self.ctx.banco) if estado.papel else []
        self.outros.setText("\n".join(
            f"{r['nome']}: {ha(r['minutos'])}, {r['produtos'] - r['sem_par']} produtos em comum"
            + (f", {r['sem_par']} só lá" if r["sem_par"] else "") for r in linhas)
            or ("Nenhum outro caixa falou ainda." if estado.papel else ""))
        self.btn_esquecer.setVisible(estado.papel == "servidor" and bool(linhas))

    def salvar(self) -> None:
        try:
            configurar(self.ctx.banco, self.papel.currentData(), self.senha.text(), self.nome.text(), self.endereco.text(), self.ctx.operador_id)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return
        self.mensagem.setText("Salvo. Ponha a mesma senha nos outros caixas." if self.papel.currentData() else "Salvo. Este caixa ficou por conta própria.")

    def esquecer(self) -> None:
        from PySide6.QtWidgets import QInputDialog
        linhas = resumo(self.ctx.banco)
        servidor = estado.servico.servidor if estado.servico else None
        if not linhas or servidor is None:
            return
        nome, ok = QInputDialog.getItem(self, "Tirar da conta", "Computador que não está mais na loja:", [r["nome"] for r in linhas], 0, False)
        if not ok or QMessageBox.question(self, "Tirar da conta", f"O saldo do {nome} deixa de contar na loja. Se ele voltar a falar, volta "
                                          "a contar. Continuar?") != QMessageBox.StandardButton.Yes:
            return
        servidor.repasse.esquecer(next(r["id"] for r in linhas if r["nome"] == nome))
        self.mensagem.setText(f"{nome} saiu da conta.")
