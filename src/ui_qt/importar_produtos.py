"""Importação Qt de produtos; leitura, validação e gravação pertencem ao controlador."""
from pathlib import Path
import re
import sqlite3

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QFileDialog, QLineEdit,
    QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPushButton, QRadioButton,
    QTableWidgetItem, QVBoxLayout,
)

from src.controllers.importacao_produtos import ImportacaoNFe, ImportacaoProdutos, Previa, PreviaNFe, ler_tabela
from src.controllers.config_controller import modulos_desligados
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio, ErroPermissao
from src.ui_qt import tema
from src.ui_qt.tema import texto
from src.ui_qt.grade import Grade


class _SinaisIA(QObject):
    pronto = Signal(str, object, object)          # (arquivo, cardápio lido ou None, mensagem de erro ou None)


class _LeituraCardapio(QRunnable):
    """A leitura do cardápio demora (a IA lê o PDF inteiro): roda fora da thread da tela, só com cópias."""

    def __init__(self, acesso, caminho, sinais):
        super().__init__()
        self.acesso, self.caminho, self.sinais = acesso, caminho, sinais

    def run(self):
        from src.sync import ia
        try:
            cardapio = ia.cardapio_do_arquivo(self.acesso, self.caminho)
        except ErroNegocio as erro:
            self.sinais.pronto.emit(self.caminho, None, str(erro))
        except Exception:                                 # noqa: BLE001 - a tela nunca cai por causa da rede
            self.sinais.pronto.emit(self.caminho, None, "Erro inesperado ao ler o cardápio. Tente de novo.")
        else:
            self.sinais.pronto.emit(self.caminho, cardapio, None)


ROTULOS_ACAO = {"criar": "Criar", "atualizar": "Atualizar", "recusar": "Recusado"}
FILTRO_PLANILHAS = "Planilhas (Excel ou CSV) (*.xlsx *.xlsm *.csv *.txt)"


class JanelaImportarProdutos(QDialog):
    """Prévia transacional dos produtos da planilha, sem escrita feita pela interface."""

    COLUNAS = (
        "Linha", "Ação", "Código", "Produto", "Preço", "Comissão",
        "Grupo", "Estoque", "Observação",
    )

    def __init__(self, ctx, parent=None, ao_importar=None):
        super().__init__(parent)
        self.ctx = ctx
        self.ao_importar = ao_importar
        self._exigir_acesso()
        self.imp = ImportacaoProdutos(ctx.banco, ctx.operador_id)
        self.imp_nfe = ImportacaoNFe(ctx.banco, ctx.operador_id)
        self.caminho = None
        self.tabela = None
        self.adicionais = []                    # adicionais do cardápio lido pela IA, gravados depois dos produtos
        self._executar = lambda tarefa: QThreadPool.globalInstance().start(tarefa)
        self._sinais_ia = _SinaisIA(self)
        self._sinais_ia.pronto.connect(self._cardapio_lido)
        self.previa: Previa | None = None
        self.setWindowTitle("Importar produtos")
        self.resize(1120, 760)

        layout = QVBoxLayout(self)
        layout.addWidget(texto("Importar produtos por planilha", "titulo"))
        layout.addWidget(texto(
            "Escolha CSV ou Excel, confira a prévia e confirme para gravar. Dá para digitar ou corrigir o "
            "PREÇO e o ESTOQUE de cada produto direto na prévia (clique na célula e digite; Enter vai para o "
            "próximo). As linhas recusadas não serão importadas.",
            "suave"))

        arquivos = tema.LinhaFluida()         # no monitor estreito a fileira continua na linha de baixo
        self.btn_catalogo = QPushButton("Produtos prontos…")
        self.btn_catalogo.setObjectName("primario")
        from src.controllers.catalogo import catalogo
        self.btn_catalogo.setToolTip(f"Mais de {len(catalogo().itens) // 10 * 10} produtos de {catalogo().titulo} com nome, "
                                     "subgrupo e NCM: é só digitar o preço.")
        self.btn_catalogo.clicked.connect(self.abrir_catalogo)
        arquivos.addWidget(self.btn_catalogo)
        self.btn_escolher = QPushButton("Escolher planilha…")
        self.btn_escolher.clicked.connect(self.escolher_arquivo)
        arquivos.addWidget(self.btn_escolher)
        self.btn_nfe = QPushButton("Importar NF-e XML…")
        self.btn_nfe.clicked.connect(self.escolher_nfe)
        arquivos.addWidget(self.btn_nfe)
        self.btn_foto = QPushButton("Ler foto com IA…")
        self.btn_foto.setToolTip("Foto de lista de preços, nota ou prateleira: a IA monta a prévia e você confere. "
                                 "Recurso pago, ligado pelo fornecedor.")
        self.btn_foto.clicked.connect(self.ler_foto)
        arquivos.addWidget(self.btn_foto)
        self.btn_cardapio = QPushButton("Ler cardápio (PDF) com IA…")
        self.btn_cardapio.setToolTip("PDF ou foto do cardápio: a IA monta a prévia com lanches, porções, bebidas e "
                                     "adicionais, e você confere antes de gravar. Recurso pago, ligado pelo fornecedor.")
        self.btn_cardapio.clicked.connect(self.ler_cardapio)
        arquivos.addWidget(self.btn_cardapio)
        self.arquivo = QLabel("Nenhuma planilha escolhida")
        self.arquivo.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        arquivos.addWidget(self.arquivo, 1)
        self.btn_modelo = QPushButton("Salvar modelo…")
        self.btn_modelo.clicked.connect(self.salvar_modelo)
        arquivos.addWidget(self.btn_modelo)
        self.btn_exportar = QPushButton("Exportar produtos…")
        self.btn_exportar.clicked.connect(self.exportar)
        arquivos.addWidget(self.btn_exportar)
        layout.addLayout(arquivos)

        opcoes = QHBoxLayout()
        self.atualizar_existentes = QCheckBox(
            "Atualizar produtos existentes (por código ou nome)")
        self.atualizar_existentes.setChecked(True)
        opcoes.addWidget(self.atualizar_existentes)
        opcoes.addSpacing(12)
        self.codigo_planilha = QRadioButton("Usar código da planilha")
        self.codigo_planilha.setChecked(True)
        self.codigo_sequencial = QRadioButton("Numerar em sequência a partir de:")
        opcoes.addWidget(self.codigo_planilha)
        opcoes.addWidget(self.codigo_sequencial)
        self.inicio = QLineEdit(str(max(1, self.imp.numero_inicial_sugerido())))
        self.inicio.setMaximumWidth(110)
        self.inicio.setEnabled(False)
        opcoes.addWidget(self.inicio)
        opcoes.addStretch()
        layout.addLayout(opcoes)

        self.maiusculas = QCheckBox("Escrever nomes em MAIÚSCULAS")
        self.maiusculas.setChecked(True)
        layout.addWidget(self.maiusculas)

        self.resumo = texto("Escolha uma planilha para analisar.", "suave")
        self.resumo.setWordWrap(True)
        layout.addWidget(self.resumo)
        self.grade = Grade(0, len(self.COLUNAS))
        self.grade.setHorizontalHeaderLabels(self.COLUNAS)
        # Preço e estoque se editam na própria prévia (planilha feita com IA costuma vir sem preço): o valor digitado
        # volta para a linha da planilha e a prévia é refeita pelas mesmas regras da importação.
        self.grade.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed
                                   | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.grade.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self._preenchendo = False
        self.grade.itemChanged.connect(self._celula_editada)
        self.grade.setAlternatingRowColors(True)
        self.grade.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.grade.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.grade, 1)
        self.mensagem = texto("", "aviso")
        self.mensagem.setWordWrap(True)
        layout.addWidget(self.mensagem)

        botoes = QHBoxLayout()
        botoes.addStretch()
        self.btn_importar = QPushButton("Importar")
        self.btn_importar.setEnabled(False)
        self.btn_importar.clicked.connect(self.importar)
        botoes.addWidget(self.btn_importar)
        fechar = QPushButton("Fechar")
        fechar.clicked.connect(self.reject)
        botoes.addWidget(fechar)
        layout.addLayout(botoes)

        self.atualizar_existentes.toggled.connect(self.analisar)
        self.codigo_planilha.toggled.connect(self._modo_codigo_alterado)
        self.codigo_sequencial.toggled.connect(self._modo_codigo_alterado)
        self.inicio.textChanged.connect(self.analisar)
        self.maiusculas.toggled.connect(self.analisar)
        QShortcut(QKeySequence("Escape"), self, activated=self.reject)

    def _exigir_acesso(self):
        if self.ctx.operador is None:
            raise ErroPermissao("Entre no sistema para importar produtos.")
        cadastro = self.ctx.cadastros.obter("operadores", self.ctx.operador_id)
        if cadastro is None or not cadastro["ativo"]:
            raise ErroPermissao("Operador inativo. Encerre a sessão.")
        self.ctx.operador = self.ctx.acesso.operador(self.ctx.operador_id)
        entidade = self.ctx.cadastros.entidade("produtos")
        if entidade.modulo in modulos_desligados(self.ctx.banco):
            raise ErroPermissao("O cadastro de produtos está desativado.")
        self.ctx.acesso.exigir(self.ctx.operador, entidade.modulo)

    def abrir_catalogo(self):
        """Catálogo de produtos prontos (da adega ou da loja de variedades): o dono marca o que vende e digita o preço."""
        from src.ui_qt.catalogo import JanelaCatalogo
        try:
            janela = JanelaCatalogo(self.ctx, self, ao_adicionar=self.ao_importar)
        except ErroPermissao as erro:
            QMessageBox.warning(self, "Produtos prontos", str(erro))
            return None
        janela.show()
        return janela

    def _modo_codigo_alterado(self, _marcado):
        self.inicio.setEnabled(self.codigo_sequencial.isChecked())
        self.analisar()

    def escolher_arquivo(self):
        caminho, _ = QFileDialog.getOpenFileName(
            self, "Planilha de produtos", "", FILTRO_PLANILHAS)
        if caminho:
            self.carregar(caminho)

    def escolher_nfe(self):
        caminho, _ = QFileDialog.getOpenFileName(self, "Importar NF-e", "", "NF-e XML (*.xml)")
        if not caminho:
            return
        try:
            self._exigir_acesso()
            previa = self.imp_nfe.analisar(caminho)
        except (ErroNegocio, OSError, ValueError) as erro:
            self.mensagem.setText(str(erro))
            return False
        janela = JanelaImportarNFe(self, previa)
        return janela.exec()

    def ler_foto(self, caminho=None):
        """Foto -> IA na nuvem -> mesma prévia da planilha (nada grava antes de Importar)."""
        if not caminho:
            caminho, _ = QFileDialog.getOpenFileName(self, "Foto dos produtos", "",
                                                     "Fotos (*.jpg *.jpeg *.png *.webp)")
        if not caminho:
            return False
        from src.sync import ia
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self._exigir_acesso()
            produtos = ia.produtos_da_foto(self.ctx.banco, caminho)
        except (ErroNegocio, OSError, ValueError) as erro:
            self.mensagem.setText(str(erro))
            return False
        finally:
            QApplication.restoreOverrideCursor()
        self.caminho = str(caminho)
        self.adicionais = []
        self.tabela = ia.para_tabela(produtos)
        self.arquivo.setText(f"{Path(caminho).name}  ({len(self.tabela)} produtos lidos pela IA: confira nome e "
                             "preço antes de importar)")
        self.mensagem.clear()
        return self.analisar()

    def ler_cardapio(self, caminho=None):
        """PDF (ou foto) do cardápio -> IA na nuvem -> mesma prévia da planilha, com a cozinha marcada e os adicionais.
        A leitura roda em segundo plano; nada grava antes de Importar."""
        if not caminho:
            caminho, _ = QFileDialog.getOpenFileName(self, "Cardápio", "",
                                                     "Cardápio (*.pdf *.jpg *.jpeg *.png *.webp)")
        if not caminho:
            return False
        from src.sync import ia
        try:
            self._exigir_acesso()
            if not ia.configurado(self.ctx.banco):
                raise ErroNegocio("A IA precisa da nuvem configurada neste caixa (endereço e token da loja).")
            acesso = ia.Acesso(self.ctx.banco)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        self.btn_cardapio.setEnabled(False)
        self.btn_cardapio.setText("Lendo o cardápio…")
        self.mensagem.clear()
        self.resumo.setText("A IA está lendo o cardápio. Pode levar de um a três minutos; a prévia aparece aqui.")
        self._executar(_LeituraCardapio(acesso, str(caminho), self._sinais_ia))
        return True

    def _cardapio_lido(self, caminho, cardapio, erro):
        from src.controllers import cardapio_ia
        self.btn_cardapio.setEnabled(True)
        self.btn_cardapio.setText("Ler cardápio (PDF) com IA…")
        if erro or not cardapio:
            self.resumo.setText("O cardápio não foi lido.")
            self.mensagem.setText(erro or "A IA não devolveu itens.")
            return
        self.caminho = str(caminho)
        self.tabela = cardapio_ia.tabela(cardapio)
        self.adicionais = list(cardapio.get("adicionais") or [])
        self.arquivo.setText(f"{Path(caminho).name}  ({len(self.tabela)} itens e {len(self.adicionais)} adicionais "
                             "lidos pela IA: confira nome e preço antes de importar)")
        self.mensagem.clear()
        if self.analisar() and self.adicionais and self.previa is not None:
            nomes = ", ".join(a["nome"] for a in self.adicionais[:8]) + ("…" if len(self.adicionais) > 8 else "")
            self.mensagem.setText(f"Adicionais que entram em {cardapio_ia.quantos_recebem(self.previa, self.adicionais)} "
                                  f"produto(s) ao importar: {nomes}. Preço e nomes se ajustam depois, no cadastro do "
                                  "produto.")

    def carregar(self, caminho):
        try:
            self._exigir_acesso()
            tabela = ler_tabela(caminho)
        except (ErroNegocio, OSError, ValueError) as erro:
            self.mensagem.setText(str(erro))
            return False
        self.caminho = str(caminho)
        self.adicionais = []
        self.tabela = tabela
        self.arquivo.setText(f"{Path(caminho).name}  ({len(tabela)} linhas)")
        self.mensagem.clear()
        return self.analisar()

    def analisar(self, *_args):
        if self.tabela is None:
            return False
        try:
            self._exigir_acesso()
            inicio = None
            if self.codigo_sequencial.isChecked():
                texto_inicio = self.inicio.text().strip()
                try:
                    inicio = max(int(texto_inicio), 1)
                except ValueError:
                    raise ValueError(
                        "Digite somente números para iniciar a sequência.") from None
            previa = self.imp.analisar(
                self.tabela,
                atualizar_existentes=self.atualizar_existentes.isChecked(),
                sequencia_a_partir_de=inicio,
                usar_codigo_da_planilha=self.codigo_planilha.isChecked(),
                maiusculas=self.maiusculas.isChecked(),
            )
        except (ErroNegocio, OSError, ValueError) as erro:
            self.previa = None
            self.grade.setRowCount(0)
            self.btn_importar.setEnabled(False)
            self.resumo.setText("Não foi possível analisar a planilha.")
            self.mensagem.setText(str(erro))
            return False

        self.previa = previa
        self._preenchendo = True
        self.grade.setRowCount(len(previa.linhas))
        for linha, item in enumerate(previa.linhas):
            codigo = str(int(item.codigo)) if item.codigo.isdigit() else item.codigo
            preco = fmt.fmt_num(item.preco_cent) if item.acao != "recusar" or item.preco_cent else ""
            comissao = (fmt.fmt_num(round(item.preco_cent * item.comissao_pct / 100))
                        if item.comissao_pct else "")
            estoque = (fmt.fmt_qtd(item.quantidade).rstrip("0").rstrip(",")
                       if item.quantidade is not None else "")
            observacao = item.motivo or " ".join(item.avisos)
            valores = (
                str(item.linha), ROTULOS_ACAO[item.acao], codigo, item.nome,
                preco, comissao, item.grupo, estoque, observacao,
            )
            for coluna, valor in enumerate(valores):
                celula = QTableWidgetItem(valor)
                if coluna in (0, 2, 4, 5, 7):
                    celula.setTextAlignment(
                        Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                if coluna in self.EDITAVEIS:
                    celula.setToolTip("Clique e digite para mudar antes de importar.")
                    if not valor:
                        celula.setBackground(QColor(255, 210, 138, 90))     # falta preencher
                else:
                    celula.setFlags(celula.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.grade.setItem(linha, coluna, celula)
        self._preenchendo = False
        recusados = previa.contar("recusar")
        self.resumo.setText(
            f"Prévia: {previa.resumo()}." +
            (" Os recusados NÃO serão importados; consulte a observação."
             if recusados else ""))
        self.mensagem.clear()
        self.btn_importar.setText(f"Importar {len(previa.importaveis)} produto(s)")
        self.btn_importar.setEnabled(bool(previa.importaveis))
        return True

    EDITAVEIS = {4: "preco", 7: "quantidade"}       # coluna da prévia -> coluna da planilha

    def _celula_editada(self, celula: QTableWidgetItem):
        """Preço ou estoque digitado na prévia: grava na linha da planilha e refaz a prévia (mesmas regras)."""
        if self._preenchendo or self.previa is None or self.tabela is None:
            return
        campo = self.EDITAVEIS.get(celula.column())
        if campo is None or celula.row() >= len(self.previa.linhas):
            return
        numero = self.previa.linhas[celula.row()].linha
        origem = next((l for l in self.tabela if l.get("_linha") == numero), None)
        if origem is None:
            return
        origem[campo] = celula.text().strip()
        linha, coluna = celula.row(), celula.column()
        self.analisar()
        proxima = min(linha + 1, self.grade.rowCount() - 1)      # digitar preço atrás de preço, só com Enter
        if proxima >= 0:
            self.grade.setCurrentCell(proxima, coluna)

    def importar(self):
        previa = self.previa
        if previa is None or not previa.importaveis:
            return False
        try:
            self._exigir_acesso()
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        n = len(previa.importaveis)
        resposta = QMessageBox.question(
            self, "Confirmar importação",
            f"Importar {n} produto(s) agora?\n\n{previa.resumo()}.\n"
            "Se algo falhar, nada será gravado.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if resposta != QMessageBox.StandardButton.Yes:
            return False
        try:
            resultado = self.imp.importar(previa)
        except (ErroNegocio, OSError, ValueError, sqlite3.Error) as erro:
            self.mensagem.setText(f"Importação não concluída: {erro}")
            return False
        com_adicionais = ""
        if self.adicionais:
            from src.controllers import cardapio_ia
            try:
                feitos = cardapio_ia.aplicar_adicionais(self.ctx.banco, previa, previa.ids,
                                                        self.adicionais, self.ctx.operador_id)
                com_adicionais = f"\nAdicionais gravados em {feitos} produto(s)."
            except (ErroNegocio, OSError, ValueError, sqlite3.Error) as erro:
                com_adicionais = f"\nOs produtos entraram, mas os adicionais não foram gravados: {erro}"

        QMessageBox.information(
            self, "Importação concluída",
            f"Pronto: {resultado['criados']} produto(s) criado(s), "
            f"{resultado['atualizados']} atualizado(s)" +
            (f" e {resultado['estoque']} com estoque lançado."
             if resultado["estoque"] else ".") + com_adicionais,
        )
        if self.ao_importar:
            try:
                self.ao_importar()
            except (ErroNegocio, OSError, ValueError, sqlite3.Error) as erro:
                self.mensagem.setText(
                    f"Importação concluída; não foi possível atualizar a lista: {erro}")
        self.tabela = None
        self.adicionais = []
        self.previa = None
        self.caminho = None
        self.grade.setRowCount(0)
        self.arquivo.setText("Nenhuma planilha escolhida")
        self.resumo.setText("Importação concluída. Escolha outra planilha se precisar.")
        self.btn_importar.setText("Importar")
        self.btn_importar.setEnabled(False)
        return True

    def _salvar_csv(self, titulo, nome, conteudo):
        caminho, _ = QFileDialog.getSaveFileName(
            self, titulo, nome, "Planilha CSV (abre no Excel) (*.csv)")
        if not caminho:
            return False
        if not Path(caminho).suffix:
            caminho += ".csv"
        try:
            Path(caminho).write_text(conteudo, encoding="utf-8-sig", newline="")
        except OSError as erro:
            QMessageBox.critical(self, "Falha ao salvar", f"Não consegui salvar o arquivo: {erro}")
            return False
        QMessageBox.information(self, "Arquivo salvo", f"Arquivo salvo em:\n{caminho}")
        return True

    def salvar_modelo(self):
        try:
            self._exigir_acesso()
            return self._salvar_csv("Salvar planilha modelo", "modelo_produtos.csv",
                                    self.imp.modelo())
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False

    def exportar(self):
        try:
            self._exigir_acesso()
            return self._salvar_csv("Exportar produtos", "produtos.csv",
                                    self.imp.exportar())
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False


class JanelaImportarNFe(QDialog):
    """Prévia editável das associações de uma NF-e antes da entrada no estoque."""

    def __init__(self, tela_importacao, previa: PreviaNFe):
        super().__init__(tela_importacao)
        self.tela_importacao, self.previa = tela_importacao, previa
        self.ctx = tela_importacao.ctx
        self.imp_nfe = getattr(tela_importacao, "imp_nfe", None) or ImportacaoNFe(
            self.ctx.banco, self.ctx.operador_id)
        self.setWindowTitle(f"Conferir NF-e {previa.numero}")
        self.resize(1000, 620)
        layout = QVBoxLayout(self)
        layout.addWidget(texto(
            f"NF-e {previa.numero}{(' série ' + previa.serie) if previa.serie else ''} • {previa.emitente}. "
            "Confira o vínculo, o fator (fardo de 12 vira 12 unidades) e o custo novo. "
            "O preço de venda de um produto que já existe não muda.", "titulo"))
        layout.addWidget(texto(
            "A chave de 44 dígitos só confere o cabeçalho deste arquivo. "
            "Baixar a nota na SEFAZ fica para depois: exige certificado digital.", "aviso"))
        self.chave = QLineEdit()
        self.chave.setPlaceholderText("Opcional: chave de 44 dígitos para conferir")
        layout.addWidget(self.chave)
        categoria = QHBoxLayout()
        categoria.addWidget(texto("Categoria para produtos novos:", "suave"))
        self.grupo = QComboBox()
        self.grupo.addItems(("BAR", "ADEGA"))
        categoria.addWidget(self.grupo)
        categoria.addStretch()
        layout.addLayout(categoria)
        self.grade = Grade(len(previa.itens), 9)
        self.grade.setHorizontalHeaderLabels((
            "Produto da nota", "EAN/GTIN", "Quantidade", "Custo novo", "Custo atual",
            "Sugerido (30%)", "Fator", "Associar produto", "Preço manual (R$)"))
        self.grade.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.grade.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.grade.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.grade.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.grade, 1)
        layout.addWidget(texto(
            "Preço manual é opcional e só vale para produtos novos. Sem preço, o produto fica bloqueado para venda.",
            "aviso"))
        botoes = QHBoxLayout()
        self.btn_nomes_ia = QPushButton("Arrumar nomes com IA")
        self.btn_nomes_ia.setToolTip("Os nomes da nota vêm abreviados: a IA sugere nomes completos para os produtos "
                                     "novos. Recurso pago, ligado pelo fornecedor.")
        self.btn_nomes_ia.clicked.connect(self.arrumar_nomes)
        botoes.addWidget(self.btn_nomes_ia)
        botoes.addStretch()
        self.btn_confirmar = QPushButton("Confirmar entrada")
        self.btn_confirmar.clicked.connect(self.confirmar)
        botoes.addWidget(self.btn_confirmar)
        cancelar = QPushButton("Cancelar")
        cancelar.clicked.connect(self.reject)
        botoes.addWidget(cancelar)
        layout.addLayout(botoes)
        self.associacoes = []
        self.precos_venda = []
        self.fatores = []
        for linha, item in enumerate(previa.itens):
            for coluna, valor in enumerate((
                    item.nome, item.codigo_barras or "—", fmt.fmt_qtd(item.quantidade),
                    fmt.fmt_num(item.custo_unit_cent), fmt.fmt_num(item.custo_atual_cent),
                    fmt.fmt_num(item.preco_sugerido_cent))):
                celula = QTableWidgetItem(str(valor))
                self.grade.setItem(linha, coluna, celula)
            fator = QLineEdit()
            fator.setText(str(item.fator).replace(".", ","))
            self.grade.setCellWidget(linha, 6, fator)
            self.fatores.append(fator)
            produtos = {p["id"]: p for p in item.sugestoes}
            if item.produto_id:
                p = self.tela_importacao.ctx.banco.um(
                    "SELECT id, codigo, nome FROM produtos WHERE id = ?", (item.produto_id,))
                if p:
                    produtos[p["id"]] = dict(p)
            associar = QComboBox()
            associar.addItem(f"Criar novo: {item.nome}", None)
            for produto in produtos.values():
                associar.addItem(f"{produto['codigo']} • {produto['nome']}", produto["id"])
            if item.produto_id:
                indice = associar.findData(item.produto_id)
                if indice >= 0:
                    associar.setCurrentIndex(indice)
            self.grade.setCellWidget(linha, 7, associar)
            self.associacoes.append(associar)
            preco = QLineEdit()
            preco.setPlaceholderText("Opcional")
            if item.produto_id is None and item.preco_sugerido_cent:
                preco.setText(fmt.fmt_num(item.preco_sugerido_cent))
            self.grade.setCellWidget(linha, 8, preco)
            self.precos_venda.append(preco)

    def arrumar_nomes(self, http=None):
        """Padroniza (pela IA) o nome dos itens que vão virar produto novo. Só muda a prévia."""
        linhas = [i for i, combo in enumerate(self.associacoes) if combo.currentData() is None]
        if not linhas:
            QMessageBox.information(self, "Nomes", "Todos os itens já estão ligados a produtos do cadastro.")
            return 0
        from src.sync import ia
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            novos = ia.padronizar_nomes(self.ctx.banco, [self.previa.itens[i].nome_xml or self.previa.itens[i].nome
                                                         for i in linhas], http)
        except ErroNegocio as erro:
            QMessageBox.warning(self, "IA", str(erro))
            return 0
        finally:
            QApplication.restoreOverrideCursor()
        trocados = 0
        for i, novo in zip(linhas, novos):
            if not novo:
                continue
            item = self.previa.itens[i]
            item.nome_xml = item.nome_xml or item.nome
            item.nome = novo["nome"]
            self.associacoes[i].setItemText(0, f"Criar novo: {item.nome}")
            self.grade.item(i, 0).setToolTip(f"Na nota: {item.nome_xml}")
            trocados += 1
        self.btn_nomes_ia.setText(f"Nomes arrumados ({trocados})")
        return trocados

    def confirmar(self):
        try:
            self.tela_importacao._exigir_acesso()
        except ErroNegocio as erro:
            QMessageBox.warning(self, "Acesso", str(erro))
            return False
        resposta = QMessageBox.question(
            self, "Confirmar entrada",
            f"Registrar {len(self.previa.itens)} item(ns) da NF-e {self.previa.numero} no estoque?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if resposta != QMessageBox.StandardButton.Yes:
            return False
        digitos = re.sub(r"\D", "", self.chave.text())
        if digitos and (len(digitos) != 44 or digitos != re.sub(r"\D", "", self.previa.chave)):
            QMessageBox.warning(self, "Chave", "A chave precisa ter 44 dígitos e ser a desta NF-e. A SEFAZ não é consultada.")
            return False
        from decimal import Decimal, InvalidOperation
        for item, campo in zip(self.previa.itens, self.fatores):
            texto_fator = campo.text().strip().replace(",", ".") or "1"
            try:
                fator = Decimal(texto_fator)
                if fator <= 0 or fator > 10000:
                    raise InvalidOperation
                item.fator = float(fator)
            except (InvalidOperation, ValueError):
                QMessageBox.warning(self, "Fator", f"Fator inválido para '{item.nome}'. Ex.: 12 para um fardo.")
                return False
        escolhas = {item.numero: combo.currentData() for item, combo in zip(self.previa.itens, self.associacoes)}
        precos = {}
        for item, associacao, campo in zip(self.previa.itens, self.associacoes, self.precos_venda):
            texto_preco = campo.text().strip()
            if associacao.currentData() is None and texto_preco:
                try:
                    centavos = fmt.para_centavos(texto_preco)
                    if centavos < 0:
                        raise ValueError
                    precos[item.numero] = centavos
                except ValueError:
                    QMessageBox.warning(self, "Preço inválido", f"Informe um preço válido para '{item.nome}'.")
                    return False
        try:
            resultado = self.imp_nfe.importar(
                self.previa, self.grupo.currentText(), escolhas, precos)
        except (ErroNegocio, OSError, ValueError, sqlite3.Error) as erro:
            QMessageBox.warning(self, "Importação não concluída", str(erro))
            return False
        mensagem = (f"Entrada concluída: {resultado['criados']} produto(s) criado(s), "
                    f"{resultado['atualizados']} atualizado(s).")
        if resultado["alertas_margem"]:
            nomes = ", ".join(f"{p['nome']} ({p['margem_pct']:.1f}% < {p['minima_pct']:g}%)"
                              for p in resultado["alertas_margem"])
            mensagem += "\nMargem mínima comprometida: " + nomes
        QMessageBox.information(self, "Importação NF-e concluída", mensagem)
        if getattr(self.tela_importacao, "ao_importar", None):
            self.tela_importacao.ao_importar()
        self.accept()
        return True
