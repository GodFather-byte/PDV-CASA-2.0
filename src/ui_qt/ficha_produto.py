"""Ficha do produto no cadastro: o que sai do estoque em toda venda (composição) e o que o caixa pergunta na venda
(escolhas; cada opção pode dar baixa num produto do estoque). Também o achador de produto e as telas de criar dose
e de copiar a ficha para outros produtos."""
import uuid

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout,
                               QHeaderView, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
                               QScrollArea, QSpinBox, QTableWidgetItem, QVBoxLayout, QWidget)

from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.core import custo_lucro
from src.core import formatacao as fmt
from src.core import opcoes_produto
from src.core.erros import ErroNegocio
from src.ui_qt.grade import Grade
from src.ui_qt.tema import texto

PAPEL = Qt.ItemDataRole.UserRole
SEM_BAIXA = "não baixa estoque"


def qtd_texto(quantidade) -> str:
    """A quantidade com as 4 casas do estoque, sem zeros sobrando: 0,05 · 0,0667 · 1. (O formato comum arredonda
    para 3 casas e mudaria a composição de quem só abriu e salvou.)"""
    return f"{float(quantidade):.4f}".rstrip("0").rstrip(".").replace(".", ",") or "0"


def _fixa(celula: QTableWidgetItem) -> QTableWidgetItem:
    celula.setFlags(celula.flags() & ~Qt.ItemFlag.ItemIsEditable)
    return celula


class DialogoAcharProduto(QDialog):
    """Acha um produto ativo pelo nome, código ou código de barras. `produto` fica com o escolhido."""

    def __init__(self, ctx, parent=None, titulo="Escolher produto", fora=()):
        super().__init__(parent)
        self.ctx, self.fora, self.produto = ctx, set(fora), None
        self.setWindowTitle(titulo)
        self.resize(520, 480)
        layout = QVBoxLayout(self)
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Nome, código ou código de barras")
        self.busca.setAccessibleName("Buscar produto")
        self.busca.setClearButtonEnabled(True)
        self.busca.textChanged.connect(lambda _t: self.buscar())
        layout.addWidget(self.busca)
        self.lista = QListWidget()
        self.lista.itemDoubleClicked.connect(lambda _i: self.confirmar())
        layout.addWidget(self.lista, 1)
        self.mensagem = texto("", "aviso")
        layout.addWidget(self.mensagem)
        botoes = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        botoes.accepted.connect(self.confirmar)
        botoes.rejected.connect(self.reject)
        layout.addWidget(botoes)
        self.buscar()

    def buscar(self):
        self.lista.clear()
        for p in self.ctx.produtos.achar_no_cadastro(self.busca.text()):
            if p["id"] in self.fora:
                continue
            saldo = f"  ·  {qtd_texto(p['qt_atual'])} {p['unidade']} em estoque" if p["controla_estoque"] else ""
            item = QListWidgetItem(p["nome"] + saldo)
            item.setData(PAPEL, p)
            self.lista.addItem(item)
        if self.lista.count():
            self.lista.setCurrentRow(0)
        self.mensagem.setText("" if self.lista.count() else "Nenhum produto ativo encontrado.")

    def confirmar(self):
        item = self.lista.currentItem()
        if item is None:
            self.mensagem.setText("Selecione um produto.")
            return
        self.produto = item.data(PAPEL)
        self.accept()


def achar_produto(ctx, parent, titulo, fora=()):
    dialogo = DialogoAcharProduto(ctx, parent, titulo, fora)
    try:
        return dialogo.produto if dialogo.exec() == QDialog.DialogCode.Accepted else None
    finally:
        dialogo.deleteLater()


class EditorEscolhas(QWidget):
    """Os grupos de escolha de um produto. Cada grupo é uma pergunta do caixa ("Qual energético?"); cada opção pode
    cobrar a mais e dar baixa num produto do estoque. `grupos` é a lista de tuplas (id, quadro, nome, mínimo, máximo,
    tabela) e `ao_mudar` avisa quem mostra o custo."""

    def __init__(self, ctx, grupos=None, produto_id=None, ao_mudar=None, parent=None):
        super().__init__(parent)
        self.ctx, self.produto_id, self.ao_mudar = ctx, produto_id, ao_mudar or (lambda: None)
        self.grupos = []
        self.coluna = QVBoxLayout(self)
        self.coluna.setContentsMargins(0, 0, 0, 0)
        for g in grupos or []:
            self.adicionar_grupo(g)

    def adicionar_grupo(self, dados=None):
        dados = dados or {"id": str(uuid.uuid4()), "nome": "", "minimo": 1, "maximo": 1, "opcoes": []}
        quadro = QGroupBox("Pergunta do caixa")
        coluna = QVBoxLayout(quadro)
        form = QFormLayout()
        nome = QLineEdit(dados["nome"])
        nome.setMaxLength(60)
        nome.setPlaceholderText("Ex.: Energético, Ponto da carne, Adicionais")
        minimo, maximo = QSpinBox(), QSpinBox()
        for campo in (minimo, maximo):
            campo.setRange(0, 20)
        minimo.setValue(dados["minimo"])
        maximo.setValue(dados["maximo"])
        form.addRow("Nome (o caixa vê na venda)", nome)
        form.addRow("Mínimo de escolhas (0 = opcional)", minimo)
        form.addRow("Máximo de escolhas", maximo)
        coluna.addLayout(form)
        tabela = Grade(0, 4)
        tabela.setHorizontalHeaderLabels(["Opção", "A mais (R$)", "Baixa do estoque", "Qtd."])
        tabela.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        tabela.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        tabela.setColumnWidth(1, 110)
        tabela.setColumnWidth(3, 70)
        tabela.setMinimumHeight(150)
        for o in dados["opcoes"]:
            self._linha(tabela, o)
        tabela.itemChanged.connect(lambda _i: self.ao_mudar())
        coluna.addWidget(tabela)
        grupo = (dados["id"], quadro, nome, minimo, maximo, tabela)
        acoes = QHBoxLayout()
        for rotulo, acao in (("Opção do estoque…", lambda: self.opcao_do_estoque(tabela)),
                             ("Opção sem baixa", lambda: self._linha(tabela)),
                             ("Ligar ao estoque…", lambda: self.ligar(tabela)),
                             ("Desligar do estoque", lambda: self.desligar(tabela)),
                             ("Remover opção", lambda: self._remover_linha(tabela)),
                             ("Remover pergunta", lambda: self._remover_grupo(grupo))):
            botao = QPushButton(rotulo)
            botao.setAutoDefault(False)
            botao.clicked.connect(acao)
            acoes.addWidget(botao)
        coluna.addLayout(acoes)
        self.coluna.addWidget(quadro)
        self.grupos.append(grupo)
        self.ao_mudar()
        return grupo

    def _linha(self, tabela, opcao=None):
        opcao = opcao or {"id": str(uuid.uuid4()), "nome": "", "preco_cent": 0}
        i = tabela.rowCount()
        tabela.insertRow(i)
        nome = QTableWidgetItem(opcao["nome"])
        nome.setData(PAPEL, opcao["id"])
        tabela.setItem(i, 0, nome)
        tabela.setItem(i, 1, QTableWidgetItem(fmt.fmt_num(opcao["preco_cent"])))
        self._vincular(tabela, i, opcao.get("produto_id"), opcao.get("produto_nome"), opcao.get("quantidade", 1))
        return i

    def _vincular(self, tabela, i, produto_id, nome=None, quantidade=1):
        if produto_id is not None and nome is None:
            linha = self.ctx.produtos.por_id(produto_id)
            nome = linha["nome"] if linha else "(produto excluído)"
        celula = _fixa(QTableWidgetItem(nome if produto_id is not None else SEM_BAIXA))
        celula.setData(PAPEL, produto_id)
        tabela.setItem(i, 2, celula)
        tabela.setItem(i, 3, QTableWidgetItem(qtd_texto(quantidade) if produto_id is not None else ""))
        self.ao_mudar()

    def _fora(self):
        return () if self.produto_id is None else (self.produto_id,)

    def opcao_do_estoque(self, tabela, produto=None):
        """Opção nova já com o nome do produto e dando baixa de 1 nele (o caso do energético da dose)."""
        produto = produto or achar_produto(self.ctx, self, "Qual produto do estoque vira opção?", self._fora())
        if produto is None:
            return None
        return self._linha(tabela, {"id": str(uuid.uuid4()), "nome": produto["nome"].title(), "preco_cent": 0,
                                    "produto_id": produto["id"], "produto_nome": produto["nome"], "quantidade": 1})

    def ligar(self, tabela, produto=None):
        i = tabela.currentRow()
        if i < 0:
            return
        produto = produto or achar_produto(self.ctx, self, "De qual produto esta opção dá baixa?", self._fora())
        if produto is not None:
            self._vincular(tabela, i, produto["id"], produto["nome"])

    def desligar(self, tabela):
        if tabela.currentRow() >= 0:
            self._vincular(tabela, tabela.currentRow(), None)

    def _remover_linha(self, tabela):
        if tabela.currentRow() >= 0:
            tabela.removeRow(tabela.currentRow())
            self.ao_mudar()

    def _remover_grupo(self, grupo):
        self.grupos.remove(grupo)
        grupo[1].setParent(None)
        grupo[1].deleteLater()
        self.ao_mudar()

    def limpar(self):
        for grupo in list(self.grupos):
            self._remover_grupo(grupo)

    def dados(self) -> list[dict]:
        """Os grupos como estão na tela. Lança ValueError com o que falta preencher."""
        saida = []
        for uid, _quadro, nome, minimo, maximo, tabela in self.grupos:
            opcoes = []
            for i in range(tabela.rowCount()):
                a, b, c, d = (tabela.item(i, coluna) for coluna in range(4))
                if a is None or b is None:
                    raise ValueError("Preencha nome e preço de cada opção.")
                opcao = {"id": a.data(PAPEL), "nome": a.text(), "preco_cent": fmt.para_centavos(b.text())}
                produto = c.data(PAPEL) if c is not None else None
                if produto is not None:
                    opcao["produto_id"] = produto
                    opcao["quantidade"] = fmt.para_qtd(((d.text() if d is not None else "") or "1"))
                opcoes.append(opcao)
            saida.append({"id": uid, "nome": nome.text(), "minimo": minimo.value(), "maximo": maximo.value(),
                          "opcoes": opcoes})
        return saida


class EditorFicha(QWidget):
    """Aba "Composição" do cadastro do produto. Nada é gravado até o Salvar do formulário chamar `aplicar`.
    `preco_cent` devolve o preço que está no formulário (ou None), para a conta da margem."""

    def __init__(self, ctx, produto_id=None, preco_cent=None, parent=None):
        super().__init__(parent)
        self.ctx, self.produto_id, self.preco_cent = ctx, produto_id, preco_cent or (lambda: None)
        self._carregando = True
        self.ao_custo = None                 # o formulário pede para saber quando o custo da composição muda
        self._custo_total = None             # itens fixos + a escolha mais cara; None quando não há composição
        self._ve_custo = ctx.pode("rel_custo")
        ficha = ctx.produtos.ficha(produto_id) if produto_id is not None else {"itens": [], "grupos": []}
        self._grupos_gravados = opcoes_produto.catalogo(ficha["grupos"])
        fora = QVBoxLayout(self)
        fora.setContentsMargins(0, 0, 0, 0)
        pagina = QWidget()
        layout = QVBoxLayout(pagina)
        rolagem = QScrollArea()
        rolagem.setWidgetResizable(True)
        rolagem.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)     # o conteúdo acompanha a largura
        rolagem.setWidget(pagina)
        fora.addWidget(rolagem)

        layout.addWidget(texto("Sai do estoque em toda venda", "titulo"))
        layout.addWidget(texto("O que este produto leva sempre. Dose: a fração da garrafa (50 ml de 1 litro = 0,05). "
                               "Combo: cada item e a quantidade.", "suave"))
        self.itens = Grade(0, 4)
        self.itens.setHorizontalHeaderLabels(["Produto", "Quantidade", "Un.", "Custo"])
        self.itens.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.itens.setMinimumHeight(120)
        self.itens.setMaximumHeight(220)
        self.itens.setColumnHidden(3, not self._ve_custo)
        self.itens.itemChanged.connect(self._item_mudou)
        layout.addWidget(self.itens)
        linha = QHBoxLayout()
        for rotulo, acao in (("Adicionar produto…", lambda: self.incluir_item()), ("Tirar o selecionado", self.tirar_item),
                             ("Copiar de outro produto…", lambda: self.copiar_de())):
            botao = QPushButton(rotulo)
            botao.setAutoDefault(False)
            botao.clicked.connect(acao)
            linha.addWidget(botao)
        linha.addStretch(1)
        layout.addLayout(linha)

        layout.addWidget(texto("O caixa pergunta na venda", "titulo"))
        layout.addWidget(texto("Escolhas do cliente: qual energético vai na dose, ponto da carne, adicionais. A opção "
                               "ligada ao estoque dá baixa no produto escolhido.", "suave"))
        self.escolhas = EditorEscolhas(ctx, ficha["grupos"], produto_id, self._resumir)
        layout.addWidget(self.escolhas)
        nova = QPushButton("Adicionar pergunta")
        nova.setAutoDefault(False)
        nova.clicked.connect(lambda: self.escolhas.adicionar_grupo())
        layout.addWidget(nova, 0, Qt.AlignmentFlag.AlignLeft)
        self.resumo = texto("", "aviso")
        layout.addWidget(self.resumo)
        layout.addStretch(1)
        for item in ficha["itens"]:
            self._linha_item(item["insumo_id"], item["nome"], item["quantidade"], item["unidade"])
        self._carregando = False
        self._resumir()

    # ------------------------------------------------------------ itens fixos
    def _linha_item(self, produto_id, nome, quantidade, unidade):
        antes, self._carregando = self._carregando, True       # encher a linha não é mudança do usuário
        i = self.itens.rowCount()
        self.itens.insertRow(i)
        celula = _fixa(QTableWidgetItem(nome))
        celula.setData(PAPEL, produto_id)
        celula.setData(PAPEL + 1, self.ctx.produtos.custo(produto_id))          # custo de 1 unidade, para a conta
        self.itens.setItem(i, 0, celula)
        self.itens.setItem(i, 1, QTableWidgetItem(qtd_texto(quantidade)))
        self.itens.setItem(i, 2, _fixa(QTableWidgetItem(unidade)))
        self.itens.setItem(i, 3, _fixa(QTableWidgetItem("")))
        self._carregando = antes
        return i

    def incluir_item(self, produto=None, quantidade=1):
        fora = {self.itens.item(i, 0).data(PAPEL) for i in range(self.itens.rowCount())}
        if self.produto_id is not None:
            fora.add(self.produto_id)
        produto = produto or achar_produto(self.ctx, self, "O que sai do estoque junto?", fora)
        if produto is None or produto["id"] in fora:
            return None
        i = self._linha_item(produto["id"], produto["nome"], quantidade, produto["unidade"])
        self._resumir()
        self.itens.setCurrentCell(i, 1)
        return i

    def tirar_item(self):
        if self.itens.currentRow() >= 0:
            self.itens.removeRow(self.itens.currentRow())
            self._resumir()

    def _item_mudou(self, celula):
        if not self._carregando and celula.column() == 1:
            self._resumir()

    def itens_dados(self) -> list[tuple[int, float]]:
        saida = []
        for i in range(self.itens.rowCount()):
            nome, qtd = self.itens.item(i, 0), self.itens.item(i, 1)
            try:
                quantidade = fmt.para_qtd(qtd.text() if qtd is not None else "")
            except ValueError:
                raise ValueError(f"Quantidade inválida em '{nome.text()}'.") from None
            saida.append((nome.data(PAPEL), quantidade))
        return saida

    def copiar_de(self, produto=None):
        """Traz para a tela a composição e as escolhas de outro produto (nada grava até Salvar)."""
        produto = produto or achar_produto(self.ctx, self, "Copiar a composição e as escolhas de qual produto?",
                                           () if self.produto_id is None else (self.produto_id,))
        if produto is None:
            return False
        if (self.itens.rowCount() or self.escolhas.grupos) and QMessageBox.question(
                self, "Copiar de outro produto", "Trocar o que está nesta aba pelo que o outro produto tem?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return False
        ficha = self.ctx.produtos.ficha(produto["id"])
        self._carregando = True
        self.itens.setRowCount(0)
        self.escolhas.limpar()
        for item in ficha["itens"]:
            if item["insumo_id"] != self.produto_id:
                self._linha_item(item["insumo_id"], item["nome"], item["quantidade"], item["unidade"])
        for grupo in opcoes_produto.clonar(ficha["grupos"]):
            self.escolhas.adicionar_grupo(grupo)
        self._carregando = False
        self._resumir()
        return True

    # ------------------------------------------------------------ custo e gravação
    def _resumir(self):
        if self._carregando or not hasattr(self, "resumo"):
            return
        fixo = 0
        self._carregando = True                               # escrever o custo na grade não é mudança do usuário
        for i in range(self.itens.rowCount()):
            nome, qtd = self.itens.item(i, 0), self.itens.item(i, 1)
            try:
                custo = fmt.mult_cent(nome.data(PAPEL + 1) or 0, fmt.para_qtd(qtd.text() if qtd is not None else ""))
            except ValueError:
                custo = 0
            fixo += custo
            self.itens.item(i, 3).setText(fmt.fmt_brl(custo))
        self._carregando = False
        escolha = 0
        for _uid, _quadro, _nome, _minimo, maximo, tabela in self.escolhas.grupos:
            custos = []
            for i in range(tabela.rowCount()):
                produto, qtd = tabela.item(i, 2), tabela.item(i, 3)
                if produto is None or produto.data(PAPEL) is None:
                    continue
                try:
                    custos.append(fmt.mult_cent(self.ctx.produtos.custo(produto.data(PAPEL)),
                                                fmt.para_qtd((qtd.text() if qtd is not None else "") or "1")))
                except ValueError:
                    pass
            escolha += sum(sorted(custos, reverse=True)[:max(maximo.value(), 1)])
        self._custo_total = fixo + escolha if (self.itens.rowCount() or escolha) else None
        if self.ao_custo is not None:
            self.ao_custo()
        if not self.itens.rowCount() and not self.escolhas.grupos:
            self.resumo.setText("Sem composição: a venda baixa só o próprio produto (se ele controla estoque).")
            return
        if not self._ve_custo:
            self.resumo.setText("A venda dá baixa nos itens acima e na opção que o cliente escolher.")
            return
        partes = [f"Custo dos itens fixos: {fmt.fmt_brl(fixo)}"]
        if escolha:
            partes.append(f"escolha mais cara: {fmt.fmt_brl(escolha)}")
        try:
            preco = self.preco_cent()
        except ValueError:
            preco = None
        if preco:
            partes.append(f"preço {fmt.fmt_brl(preco)}: lucro {fmt.fmt_brl(custo_lucro.lucro_cent(preco, fixo + escolha))}"
                          f", margem {custo_lucro.margem_texto(preco, fixo + escolha)}")
        self.resumo.setText("  ·  ".join(partes))

    def atualizar_resumo(self, *_):
        self._resumir()

    def custo_cent(self) -> int | None:
        """Custo do produto pela composição (itens fixos + a escolha mais cara) ou None quando ele não tem composição."""
        return self._custo_total

    def aplicar(self, produto_id: int) -> None:
        """Grava a composição e as escolhas do produto já salvo. Lança ErroNegocio sem gravar pela metade."""
        try:
            itens = self.itens_dados()
            grupos = opcoes_produto.catalogo(self.escolhas.dados())
        except ValueError as erro:
            raise ErroNegocio(str(erro)) from None
        with self.ctx.banco.transacao():
            self.ctx.produtos.definir_composicao(produto_id, itens, self.ctx.operador_id)
            if grupos != self._grupos_gravados:
                OpcoesProdutoController(self.ctx.banco).salvar(produto_id, grupos, self.ctx.operador_id)
        self.produto_id, self._grupos_gravados = produto_id, grupos


class FormularioDose(QDialog):
    """Cria a dose de uma garrafa: vender 1 dose baixa a fração da garrafa no estoque."""

    def __init__(self, ctx, garrafa_id, parent=None):
        super().__init__(parent)
        from src.ui_qt.cadastros import exigir_acesso
        exigir_acesso(ctx, "produtos")
        self.ctx, self.garrafa_id, self.id_ = ctx, garrafa_id, None
        self.garrafa = ctx.produtos.por_id(garrafa_id)
        if self.garrafa is None:
            raise ErroNegocio("Produto não encontrado.")
        self.setWindowTitle("Criar dose")
        self.resize(560, 420)
        layout = QVBoxLayout(self)
        layout.addWidget(texto(f"Dose de {self.garrafa['nome']}", "titulo"))
        layout.addWidget(texto("A dose vira um produto novo. Vender 1 dose tira a fração da garrafa do estoque; a "
                               "garrafa passa a controlar estoque.", "suave"))
        form = QFormLayout()
        volume = ctx.produtos.volume_ml_pelo_nome(self.garrafa["nome"])
        self.volume, self.dose = QSpinBox(), QSpinBox()
        self.volume.setRange(50, 50_000)
        self.volume.setValue(volume or 1000)
        self.dose.setRange(5, 25_000)
        self.dose.setValue(50)
        for campo in (self.volume, self.dose):
            campo.setSuffix(" ml")
            campo.valueChanged.connect(lambda _v: self._resumir())
        self.nome = QLineEdit(f"DOSE {self.garrafa['nome']}"[:50])
        self.nome.setMaxLength(50)
        self.preco = QLineEdit()
        self.preco.setPlaceholderText("0,00")
        self.preco.textEdited.connect(lambda _t: self._resumir())
        self.copiar = QComboBox()
        self.copiar.addItem("Sem escolhas", None)
        for r in ctx.banco.todos(
                """SELECT p.id, p.nome FROM produto_opcoes o JOIN produtos p ON p.id = o.produto_id
                   WHERE p.ativo = 1 AND o.grupos_json NOT IN ('', '[]') ORDER BY p.nome"""):
            self.copiar.addItem(f"As mesmas de {r['nome']}", r["id"])
        for rotulo, editor in (("Conteúdo da garrafa *", self.volume), ("Tamanho da dose *", self.dose),
                               ("Nome da dose *", self.nome), ("Preço da dose (R$) *", self.preco),
                               ("Perguntas na venda (energético etc.)", self.copiar)):
            form.addRow(rotulo, editor)
        layout.addLayout(form)
        self.resumo = texto("", "suave")
        layout.addWidget(self.resumo)
        self.mensagem = texto("", "aviso")
        layout.addWidget(self.mensagem)
        botoes = QDialogButtonBox()
        botoes.addButton("Criar dose", QDialogButtonBox.ButtonRole.AcceptRole)
        botoes.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole)
        botoes.accepted.connect(self.salvar)
        botoes.rejected.connect(self.reject)
        layout.addWidget(botoes)
        self._resumir()

    def _resumir(self):
        volume, dose = self.volume.value(), self.dose.value()
        custo = fmt.mult_cent(self.ctx.produtos.custo(self.garrafa_id), dose / volume)
        partes = [f"{volume // dose} doses por garrafa"]
        try:
            preco = fmt.para_centavos(self.preco.text()) if self.preco.text().strip() else 0
        except ValueError:
            preco = 0
        if self.ctx.pode("rel_custo"):
            partes.append(f"custo da dose {fmt.fmt_brl(custo)}")
            if preco:
                partes.append(f"margem {custo_lucro.margem_texto(preco, custo)}")
        self.resumo.setText("  ·  ".join(partes))

    def salvar(self):
        try:
            from src.ui_qt.cadastros import exigir_acesso
            exigir_acesso(self.ctx, "produtos")
            try:
                preco = fmt.para_centavos(self.preco.text())
            except ValueError:
                raise ErroNegocio("Informe o preço da dose.") from None
            self.id_ = self.ctx.produtos.criar_dose(
                self.garrafa_id, self.volume.value(), self.dose.value(), preco, nome=self.nome.text(),
                copiar_escolhas_de=self.copiar.currentData(), operador_id=self.ctx.operador_id)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return
        self.accept()


class DialogoCopiarFicha(QDialog):
    """Leva as escolhas (e, se marcado, os itens fixos) de um produto para vários outros de uma vez."""

    def __init__(self, ctx, origem_id, parent=None):
        super().__init__(parent)
        from src.ui_qt.cadastros import exigir_acesso
        exigir_acesso(ctx, "produtos")
        self.ctx, self.origem_id, self.copiados = ctx, origem_id, 0
        origem = ctx.produtos.por_id(origem_id)
        if origem is None:
            raise ErroNegocio("Produto não encontrado.")
        self.setWindowTitle("Copiar composição e escolhas")
        self.resize(560, 600)
        layout = QVBoxLayout(self)
        layout.addWidget(texto(f"Copiar de {origem['nome']}", "titulo"))
        layout.addWidget(texto("Marque os produtos que vão ficar iguais a este. O que eles tinham é trocado.", "suave"))
        self.escolhas = QCheckBox("Copiar as perguntas do caixa (escolhas)")
        self.escolhas.setChecked(True)
        self.composicao = QCheckBox("Copiar também o que sai do estoque em toda venda (itens fixos)")
        layout.addWidget(self.escolhas)
        layout.addWidget(self.composicao)
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Filtrar pelo nome. Ex.: DOSE")
        self.busca.setClearButtonEnabled(True)
        self.busca.textChanged.connect(self._filtrar)
        layout.addWidget(self.busca)
        self.lista = QListWidget()
        for r in ctx.banco.todos("SELECT id, nome FROM produtos WHERE ativo = 1 AND id <> ? ORDER BY nome", (origem_id,)):
            item = QListWidgetItem(r["nome"])
            item.setData(PAPEL, r["id"])
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.lista.addItem(item)
        layout.addWidget(self.lista, 1)
        marcar = QPushButton("Marcar todos os que aparecem")
        marcar.setAutoDefault(False)
        marcar.clicked.connect(self.marcar_visiveis)
        layout.addWidget(marcar, 0, Qt.AlignmentFlag.AlignLeft)
        self.mensagem = texto("", "aviso")
        layout.addWidget(self.mensagem)
        botoes = QDialogButtonBox()
        botoes.addButton("Copiar", QDialogButtonBox.ButtonRole.AcceptRole)
        botoes.addButton("Cancelar", QDialogButtonBox.ButtonRole.RejectRole)
        botoes.accepted.connect(self.salvar)
        botoes.rejected.connect(self.reject)
        layout.addWidget(botoes)

    def _filtrar(self, termo):
        termo = termo.strip().lower()
        for i in range(self.lista.count()):
            item = self.lista.item(i)
            item.setHidden(bool(termo) and termo not in item.text().lower())

    def marcar_visiveis(self):
        for i in range(self.lista.count()):
            item = self.lista.item(i)
            if not item.isHidden():
                item.setCheckState(Qt.CheckState.Checked)

    def destinos(self) -> list[int]:
        return [self.lista.item(i).data(PAPEL) for i in range(self.lista.count())
                if self.lista.item(i).checkState() == Qt.CheckState.Checked]

    def salvar(self):
        try:
            from src.ui_qt.cadastros import exigir_acesso
            exigir_acesso(self.ctx, "produtos")
            self.copiados = self.ctx.produtos.copiar_ficha(
                self.origem_id, self.destinos(), composicao=self.composicao.isChecked(),
                escolhas=self.escolhas.isChecked(), operador_id=self.ctx.operador_id)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return
        self.accept()
