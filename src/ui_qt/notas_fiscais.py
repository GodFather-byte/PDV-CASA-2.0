"""Notas fiscais (NFC-e): a lista do que foi emitido, com período, busca, chave de acesso, reenviar, cancelar,
CPF/CNPJ na nota e reimpressão. As ações menos usadas ficam no botão "Opções da NFC-e".

A emissão em si roda no `ServicoFiscal`, em segundo plano. Esta janela só mostra a situação e dá as ações do
gerente. Ligar a emissão (homologação ou produção) também é por aqui, para gravar a hora em que começou.
"""
from PySide6.QtCore import QDate, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDateEdit, QDialog, QHBoxLayout, QInputDialog, QLineEdit, QMenu, QMessageBox,
    QPushButton, QTableWidgetItem, QVBoxLayout,
)

from src.controllers.fiscal_controller import FiscalController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.ui_qt.tema import LinhaFluida, texto
from src.ui_qt.grade import Grade

SITUACOES = {
    "pendente": "Aguardando envio", "processando": "Na SEFAZ", "autorizada": "Autorizada",
    "rejeitada": "Rejeitada", "erro": "Cadastro incompleto", "cancelada": "Cancelada",
}


def _situacao(nota) -> str:
    chaves = nota.keys() if hasattr(nota, "keys") else ()
    if "inutilizada_em" in chaves and nota["inutilizada_em"]:
        return "Número inutilizado"
    if "contingencia_em" in chaves and nota["contingencia_em"] and nota["situacao"] == "pendente":
        return "Contingência (a transmitir)"
    return SITUACOES.get(nota["situacao"], nota["situacao"])


def _mensagem(nota) -> str:
    """Texto da coluna Mensagem. Nota autorizada não mostra o erro de uma tentativa antiga (ex.: "Sem conexão")."""
    texto_nota = nota["mensagem"] or ""
    if nota["situacao"] == "autorizada" and not texto_nota.startswith(("100", "150")):
        return "Autorizado o uso da NF-e"
    return texto_nota


AMBIENTES = {"desligada": "Desligada", "homologacao": "Homologação (teste, sem valor fiscal)",
             "producao": "Produção (vale como nota)"}


class JanelaNotasFiscais(QDialog):
    def __init__(self, ctx, parent=None, controller=None):
        super().__init__(parent)
        self.ctx = ctx
        self.ctx.acesso.exigir(self.ctx.acesso.operador(ctx.operador_id), "fiscal_nfce")
        self.fiscal = controller or FiscalController(ctx.banco, operador_id=ctx.operador_id)
        self.setWindowTitle("Notas fiscais (NFC-e)")
        self.resize(1150, 560)
        layout = QVBoxLayout(self)
        linha = QHBoxLayout()
        linha.addWidget(texto("Notas fiscais (NFC-e)", "titulo"), 1)
        self.filtro = QComboBox()
        self.filtro.addItem("Todas", None)
        for chave, nome in SITUACOES.items():
            self.filtro.addItem(nome, chave)
        self.filtro.currentIndexChanged.connect(self.atualizar)
        linha.addWidget(texto("Situação", "suave", False))
        self.filtro.setAccessibleName("Filtrar notas por situação")
        linha.addWidget(self.filtro)
        self.btn_atualizar = QPushButton("Atualizar (F5)")
        self.btn_atualizar.setObjectName("primario")
        self.btn_atualizar.clicked.connect(self.atualizar)
        linha.addWidget(self.btn_atualizar)
        layout.addLayout(linha)
        busca = QHBoxLayout()
        hoje = QDate.fromString(fmt.hoje()[:10], "yyyy-MM-dd")
        self.de, self.ate = QDateEdit(hoje.addDays(-30)), QDateEdit(hoje)
        for campo, nome in ((self.de, "Vendas de"), (self.ate, "até")):
            campo.setCalendarPopup(True)
            campo.setDisplayFormat("dd/MM/yyyy")
            campo.setAccessibleName(f"Período: {nome}")
            campo.dateChanged.connect(self.atualizar)
            busca.addWidget(texto(nome, "suave", False))
            busca.addWidget(campo)
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Buscar por nº do cupom, nº da nota, CPF/CNPJ ou chave")
        self.busca.setClearButtonEnabled(True)
        self.busca.setAccessibleName("Buscar nota")
        self.busca.textChanged.connect(self.atualizar)
        busca.addWidget(self.busca, 1)
        layout.addLayout(busca)
        self.estado = texto("", "secao")
        layout.addWidget(self.estado)
        self.grade = Grade(0, 8)
        self.grade.setHorizontalHeaderLabels(("Cupom", "Venda em", "Total", "Situação", "Nº NFC-e", "CPF/CNPJ",
                                              "Tentativas", "Mensagem"))
        self.grade.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grade.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.grade.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grade.setAlternatingRowColors(True)
        self.grade.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.grade)
        linha_chave = QHBoxLayout()
        linha_chave.addWidget(texto("Chave de acesso", "suave", False))
        self.chave = QLineEdit()
        self.chave.setReadOnly(True)
        self.chave.setPlaceholderText("Selecione uma nota para ver a chave")
        self.chave.setAccessibleName("Chave de acesso da nota selecionada")
        linha_chave.addWidget(self.chave, 1)
        self.btn_copiar = QPushButton("Copiar chave")
        self.btn_copiar.clicked.connect(self.copiar_chave)
        linha_chave.addWidget(self.btn_copiar)
        layout.addLayout(linha_chave)
        self.grade.itemSelectionChanged.connect(self._mostrar_chave)
        self._chaves: dict = {}
        self.mensagem = texto("", "aviso")
        barra = LinhaFluida(preencher=False)
        for atributo, rotulo, acao in (
            ("btn_reenviar", "Reenviar selecionada", self.reenviar),
            ("btn_cpf", "CPF/CNPJ na nota", self.informar_cpf),
            ("btn_reimprimir", "Reimprimir cupom fiscal", self.reimprimir),
            ("btn_cancelar", "Cancelar nota", self.cancelar),
        ):
            botao = QPushButton(rotulo)
            if atributo == "btn_cancelar":
                botao.setObjectName("perigo")
            botao.clicked.connect(acao)
            setattr(self, atributo, botao)
            barra.addWidget(botao)
        layout.addLayout(barra)
        rodape = QHBoxLayout()
        rodape.addWidget(self.mensagem, 1)
        self.btn_opcoes = QPushButton("Opções da NFC-e")
        self.menu_opcoes = QMenu(self)
        self.acoes_menu = {}
        for chave_acao, rotulo, acao in (("testar", "Testar SEFAZ", self.testar_sefaz),
                                         ("ligar", "Ligar / desligar emissão", self.ligar),
                                         ("inutilizar", "Inutilizar número da nota selecionada", self.inutilizar)):
            self.acoes_menu[chave_acao] = self.menu_opcoes.addAction(rotulo, acao)
        self.btn_opcoes.setMenu(self.menu_opcoes)
        rodape.addWidget(self.btn_opcoes)
        self.btn_fechar = QPushButton("Fechar (Esc)")
        self.btn_fechar.clicked.connect(self.close)
        rodape.addWidget(self.btn_fechar)
        layout.addLayout(rodape)
        QShortcut(QKeySequence("F5"), self, activated=self.atualizar)
        self.atualizar()

    # ------------------------------------------------------------ lista
    def atualizar(self):
        ambiente = self.fiscal.ambiente() or "desligada"
        resumo = self.fiscal.resumo()
        partes = [f"{SITUACOES[s]}: {resumo[s]}" for s in SITUACOES if resumo.get(s)]
        cont = self.fiscal.contingencias()
        if cont["pendentes"]:
            partes.append(f"{cont['pendentes']} em contingência desde {fmt.fmt_datahora(cont['desde'])} "
                          "(transmissão automática; prazo: próximo dia útil)")
        if cont.get("atrasadas"):
            partes.append(f"ATENÇÃO: {cont['atrasadas']} contingência(s) com mais de 3 dias sem transmitir. "
                          "Confira a internet e avise o contador")
        self.estado.setText(f"Emissão: {AMBIENTES.get(ambiente, ambiente)}"
                            + (" • " + " • ".join(partes) if partes else ""))
        try:
            notas = self.fiscal.notas(self.filtro.currentData(), de=self.de.date().toString("yyyy-MM-dd"),
                                      ate=self.ate.date().toString("yyyy-MM-dd"), busca=self.busca.text())
        except Exception as erro:
            self.mensagem.setText(f"Não foi possível ler as notas: {erro}")
            return False
        self.grade.setRowCount(len(notas))
        for linha, nota in enumerate(notas):
            valores = (nota["cupom"] or "", fmt.fmt_datahora(nota["fechada_em"]), fmt.fmt_num(nota["total_cent"]),
                       _situacao(nota),
                       f"{nota['numero'] or ''}/{nota['serie'] or ''}".strip("/"), nota["cpf"] or "",
                       nota["tentativas"], _mensagem(nota))
            for coluna, valor in enumerate(valores):
                celula = QTableWidgetItem(str(valor))
                celula.setData(Qt.ItemDataRole.UserRole, nota["id"])
                self.grade.setItem(linha, coluna, celula)
        self._chaves = {nota["id"]: nota.get("chave") or "" for nota in notas}
        self._mostrar_chave()
        self.mensagem.setText(f"{len(notas)} nota(s) no período, das mais novas para as mais antigas.")
        return True

    def _mostrar_chave(self):
        linhas = self.grade.selectionModel().selectedRows() if self.grade.selectionModel() else []
        nota_id = self.grade.item(linhas[0].row(), 0).data(Qt.ItemDataRole.UserRole) if linhas else None
        self.chave.setText(self._chaves.get(nota_id, ""))
        self.btn_copiar.setEnabled(bool(self.chave.text()))

    def copiar_chave(self):
        if self.chave.text():
            QGuiApplication.clipboard().setText(self.chave.text())
            self.mensagem.setText("Chave de acesso copiada.")

    def _selecionada(self):
        linhas = self.grade.selectionModel().selectedRows()
        if not linhas:
            QMessageBox.warning(self, "Notas fiscais", "Selecione uma nota da lista.")
            return None
        return self.grade.item(linhas[0].row(), 0).data(Qt.ItemDataRole.UserRole)

    def _executar(self, acao, *args):
        try:
            resultado = acao(*args)
        except ErroNegocio as erro:
            QMessageBox.warning(self, "Notas fiscais", str(erro))
            return None
        self.atualizar()
        return resultado

    # ------------------------------------------------------------ ações
    def reenviar(self):
        nota_id = self._selecionada()
        if nota_id is not None:
            situacao = self._executar(self.fiscal.reenviar, nota_id)
            if situacao:
                self.mensagem.setText(f"Nota reenviada: {SITUACOES.get(situacao, situacao)}.")

    def informar_cpf(self):
        nota_id = self._selecionada()
        if nota_id is None:
            return
        cpf, ok = QInputDialog.getText(self, "CPF/CNPJ na nota",
                                       "CPF ou CNPJ do consumidor (só para nota ainda não autorizada):")
        if ok:
            self._executar(self.fiscal.informar_cpf, nota_id, cpf)

    def reimprimir(self):
        nota_id = self._selecionada()
        if nota_id is not None and self._executar(self.fiscal.reimprimir, nota_id):
            self.mensagem.setText("Cupom fiscal mandado para a impressora.")

    def cancelar(self):
        nota_id = self._selecionada()
        if nota_id is None:
            return
        motivo, ok = QInputDialog.getText(
            self, "Cancelar NFC-e",
            "Motivo do cancelamento (15 a 255 letras). Só dá até 30 minutos depois da autorização:")
        if ok and self._executar(self.fiscal.cancelar, nota_id, motivo):
            self.mensagem.setText("Nota cancelada na SEFAZ.")

    def testar_sefaz(self):
        mensagem = self._executar(self.fiscal.testar_sefaz)
        if mensagem:
            self.mensagem.setText(mensagem)
            QMessageBox.information(self, "Teste da SEFAZ", mensagem)

    def inutilizar(self):
        nota_id = self._selecionada()
        if nota_id is None:
            return
        motivo, ok = QInputDialog.getText(
            self, "Inutilizar número da NFC-e",
            "Para nota rejeitada que não será corrigida: o número fica registrado na SEFAZ como não usado.\n"
            "Motivo (15 a 255 letras):")
        if ok and self._executar(self.fiscal.inutilizar, nota_id, motivo):
            self.mensagem.setText("Número inutilizado na SEFAZ.")

    def ligar(self):
        opcoes = list(AMBIENTES.values())
        atual = list(AMBIENTES).index(self.fiscal.ambiente() or "desligada")
        escolha, ok = QInputDialog.getItem(self, "Emissão de NFC-e", "Emissão:", opcoes, atual, False)
        if not ok:
            return
        ambiente = list(AMBIENTES)[opcoes.index(escolha)]
        if ambiente == "producao" and QMessageBox.question(
                self, "Emissão de NFC-e",
                "Em produção cada venda vira nota fiscal de verdade. Já testou em homologação e o contador conferiu?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self._executar(self.fiscal.ligar, ambiente)
