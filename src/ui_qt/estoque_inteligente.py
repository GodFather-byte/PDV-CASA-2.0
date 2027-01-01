"""Estoque inteligente: o que contar hoje, o que vai faltar, o que comprar, o dinheiro perdido e o que consertar no cadastro.

A tela só mostra e pergunta; as contas e as gravações são de `controllers/estoque_inteligente_controller.py`. A contagem é às
cegas: o saldo do sistema não aparece antes de gravar, senão a pessoa digita o número que está vendo em vez de contar.
"""
from __future__ import annotations

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QGuiApplication, QIntValidator, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit,
    QListWidget, QListWidgetItem, QMessageBox, QProgressBar, QPushButton, QScrollArea, QSizePolicy, QStackedWidget,
    QTableWidgetItem, QVBoxLayout, QWidget,
)

from src.controllers.estoque_inteligente_controller import EstoqueInteligente
from src.core.estoque_inteligente import qtd as q
from src.core import estoque_inteligente as ei
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio, ErroPermissao
from src.ui_qt import tema
from src.ui_qt.grade import Grade
from src.ui_qt.tema import texto

MOVIMENTOS = (("Normal", 1.0), ("25% mais forte", 1.25), ("50% mais forte", 1.5), ("O dobro", 2.0), ("Mais fraco", 0.7))
PRAZOS = (("3 dias", 3), ("5 dias", 5), ("7 dias", 7), ("10 dias", 10), ("15 dias", 15), ("30 dias", 30))
FOLGAS = (("Pouca", 0.5), ("Normal", ei.FOLGA), ("Bastante", 1.65))
CHEGADA = (("Hoje", 0), ("Amanhã", 1), ("2 dias", 2), ("3 dias", 3), ("5 dias", 5), ("7 dias", 7), ("10 dias", 10), ("15 dias", 15))
ID = Qt.ItemDataRole.UserRole
DIREITA = Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter


def _cartao() -> tuple[QFrame, QVBoxLayout]:
    quadro = QFrame()
    quadro.setObjectName("cartao")
    coluna = QVBoxLayout(quadro)
    coluna.setContentsMargins(16, 12, 16, 12)
    coluna.setSpacing(6)
    return quadro, coluna


def _botao(rotulo: str, acao, nome: str = "") -> QPushButton:
    b = QPushButton(rotulo)
    if nome:
        b.setObjectName(nome)
    b.setAutoDefault(False)                 # Enter é do campo de contagem, não do botão que estiver com o foco
    b.clicked.connect(lambda _=False: acao())
    return b


def _tabela(colunas: list[str], estica: int = 0) -> Grade:
    t = Grade(0, len(colunas))
    t.setHorizontalHeaderLabels(colunas)
    t.verticalHeader().hide()
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setAlternatingRowColors(True)
    t.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setSectionResizeMode(estica, QHeaderView.ResizeMode.Stretch)
    return t


def _celula(valor: str, direita: bool = False, dado=None) -> QTableWidgetItem:
    c = QTableWidgetItem(valor)
    if direita:
        c.setTextAlignment(DIREITA)
    if dado is not None:
        c.setData(ID, dado)
    return c


def _marcavel(valor: str, dado, marcado: bool = True) -> QTableWidgetItem:
    c = _celula(valor, dado=dado)
    c.setFlags(c.flags() | Qt.ItemFlag.ItemIsUserCheckable)
    c.setCheckState(Qt.CheckState.Checked if marcado else Qt.CheckState.Unchecked)
    return c


def _opcoes(pares, atual=None) -> QComboBox:
    c = QComboBox()
    for rotulo, valor in pares:
        c.addItem(rotulo, valor)
    c.setCurrentIndex(max(c.findData(atual), 0))
    return c


def _rolavel(conteudo: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setWidgetResizable(True)
    area.setWidget(conteudo)
    return area


class _Pagina(QWidget):
    def __init__(self, janela: "JanelaEstoqueInteligente"):
        super().__init__()
        self.janela = janela
        self.coluna = QVBoxLayout(self)
        self.coluna.setContentsMargins(0, 0, 0, 0)
        self.coluna.setSpacing(10)

    @property
    def loja(self) -> EstoqueInteligente:
        return self.janela.loja

    def mostrar(self) -> None:
        raise NotImplementedError


class PaginaHoje(_Pagina):
    def __init__(self, janela):
        super().__init__(janela)
        quadro, coluna = _cartao()
        linha = QHBoxLayout()
        self.nota = texto("", "titulo_painel", False)
        linha.addWidget(self.nota)
        linha.addWidget(texto("do que a loja vende está com o saldo conferido", "secao"), 1)
        coluna.addLayout(linha)
        self.barra = QProgressBar()
        self.barra.setTextVisible(False)
        self.barra.setFixedHeight(10)
        coluna.addWidget(self.barra)
        self.plano = texto("", "suave")
        coluna.addWidget(self.plano)
        self.btn_contar = _botao("", lambda: janela.abrir("contar"), "primario")
        coluna.addWidget(self.btn_contar, 0, Qt.AlignmentFlag.AlignLeft)
        self.coluna.addWidget(quadro)
        numeros = QGridLayout()
        numeros.setSpacing(8)
        self.numeros = {}
        for n, (chave, rotulo, pagina) in enumerate((
                ("faltar", "Acabam em 7 dias", "faltar"), ("comprar", "Compra para 7 dias", "comprar"),
                ("faltas", "Deixou de vender em 30 dias", "dinheiro"), ("sumiu", "Sumiu em 30 dias", "dinheiro"))):
            quadro, coluna = _cartao()
            coluna.addWidget(texto(rotulo, "legenda"))
            valor = texto("", "kpi_valor", False)
            coluna.addWidget(valor)
            coluna.addWidget(_botao("Ver", lambda p=pagina: janela.abrir(p)), 0, Qt.AlignmentFlag.AlignLeft)
            self.numeros[chave] = valor
            numeros.addWidget(quadro, 0, n)
        self.coluna.addLayout(numeros)
        self.coluna.addWidget(texto("O que está atrapalhando o saldo", "secao"))
        self.achados = QVBoxLayout()
        self.achados.setSpacing(8)
        conteudo = QWidget()
        fora = QVBoxLayout(conteudo)
        fora.setContentsMargins(0, 0, 0, 0)
        fora.addLayout(self.achados)
        fora.addStretch(1)
        self.coluna.addWidget(_rolavel(conteudo), 1)

    def mostrar(self) -> None:
        loja = self.loja
        nota = loja.conferido()
        self.nota.setText(f"{nota}%")
        self.barra.setValue(nota)
        lista = loja.contagem_do_dia()
        faltam = sum(c["situacao"] == "pendente" for c in lista)
        principais = sum(p.situacao.classe == "A" and p.motivo is not None for p in loja.mercadorias)
        por_dia = loja.contagem_ligada()
        if loja.prateleira_com():
            self.plano.setText("Esta nota é só deste caixa. A da loja inteira está no celular do dono.")
        elif not loja.produtos:
            self.plano.setText("Nenhum produto controla estoque ainda. Marque \"Controla estoque\" no cadastro dos que mais vendem.")
        elif principais and por_dia:
            dias = -(-principais // por_dia)
            self.plano.setText(f"{principais} produtos fazem quase toda a venda e precisam de contagem. Contando {por_dia} por dia, "
                               f"ficam prontos em {dias} {'dia' if dias == 1 else 'dias'}.")
        else:
            self.plano.setText("Os produtos que mais vendem estão em dia.")
        self.btn_contar.setVisible(not loja.prateleira_com())
        self.btn_contar.setText(f"Contar {faltam} {'produto' if faltam == 1 else 'produtos'} de hoje" if faltam else "Contar um produto")
        compra, dinheiro = loja.comprar(), loja.dinheiro()
        self.numeros["faltar"].setText(str(sum(not f["duvidoso"] for f in loja.vai_faltar())))
        self.numeros["comprar"].setText(fmt.fmt_brl(compra["certo_cent"]))
        self.numeros["faltas"].setText(fmt.fmt_brl(dinheiro["faltas_cent"]))
        self.numeros["sumiu"].setText(fmt.fmt_brl(dinheiro["sumiu_cent"]))
        while self.achados.count():
            velho = self.achados.takeAt(0).widget()
            if velho is not None:
                velho.deleteLater()
        achados = loja.raio_x()
        for a in achados:
            quadro, coluna = _cartao()
            linha = QHBoxLayout()
            linha.addWidget(texto(a["titulo"], "opcao"), 1)
            linha.addWidget(_botao("Resolver", lambda c=a["chave"]: self.janela.abrir_raio_x(c)))
            coluna.addLayout(linha)
            coluna.addWidget(texto(a["texto"], "opcao_ajuda"))
            self.achados.addWidget(quadro)
        if not achados:
            self.achados.addWidget(texto("Nada errado no cadastro. Agora é só manter a contagem do dia.", "suave"))


class PaginaContar(_Pagina):
    """Um produto por vez, letra grande, Enter grava e passa para o próximo."""
    def __init__(self, janela):
        super().__init__(janela)
        self.produto: dict | None = None
        self.conferindo: float | None = None     # a primeira contagem, quando o sistema pediu para contar de novo
        corpo = QHBoxLayout()
        corpo.setSpacing(12)
        quadro, coluna = _cartao()
        self.progresso = texto("", "legenda")
        coluna.addWidget(self.progresso)
        self.nome = QLabel()
        self.nome.setObjectName("titulo_painel")
        self.nome.setWordWrap(True)
        coluna.addWidget(self.nome)
        self.motivo = texto("", "suave")
        coluna.addWidget(self.motivo)
        coluna.addSpacing(8)
        self.pergunta = texto("Quantos tem na prateleira, no freezer e no depósito?", "secao")
        coluna.addWidget(self.pergunta)
        entrada = QHBoxLayout()
        self.campo = QLineEdit()
        self.campo.setMaximumWidth(190)
        self.campo.setMinimumHeight(54)
        self.campo.setStyleSheet("font-size: 26px; font-weight: 700;")
        self.campo.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.campo.returnPressed.connect(self.gravar)
        entrada.addWidget(self.campo)
        self.unidade = texto("", "secao", False)
        entrada.addWidget(self.unidade)
        entrada.addStretch(1)
        coluna.addLayout(entrada)
        self.recado = texto("", "aviso")
        self.recado.setMinimumHeight(40)
        coluna.addWidget(self.recado)
        botoes = QHBoxLayout()
        self.btn_gravar = _botao("Gravar (Enter)", self.gravar, "primario")
        self.btn_pular = _botao("Hoje não dá", self.pular)
        botoes.addWidget(self.btn_gravar)
        botoes.addWidget(self.btn_pular)
        botoes.addStretch(1)
        coluna.addLayout(botoes)
        coluna.addStretch(1)
        corpo.addWidget(quadro, 3)
        self.lado, coluna = _cartao()
        coluna.addWidget(texto("Lista de hoje", "secao"))
        self.lista = QListWidget()
        self.lista.setSpacing(3)
        self.lista.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.lista.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.lista.itemClicked.connect(lambda item: self.escolher(item.data(ID)))
        coluna.addWidget(self.lista, 1)
        coluna.addWidget(texto("Contar outro produto", "legenda"))
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Nome, código ou leitor")
        self.busca.returnPressed.connect(self.procurar)
        coluna.addWidget(self.busca)
        self.achados = QListWidget()
        self.achados.setMaximumHeight(120)
        self.achados.itemActivated.connect(lambda item: self.avulso(item.data(ID)))
        self.achados.itemClicked.connect(lambda item: self.avulso(item.data(ID)))
        self.achados.hide()
        coluna.addWidget(self.achados)
        corpo.addWidget(self.lado, 2)
        self.coluna.addLayout(corpo, 1)

    def mostrar(self) -> None:
        outro = self.loja.prateleira_com()
        self.lado.setVisible(not outro)
        if outro:
            self.itens = []
            self.nome.setText("Conte pelo celular do dono")
            self.progresso.clear()
            self.motivo.setText(f"{outro} vende da mesma prateleira. No celular, em Estoque, a contagem é dividida entre os caixas e a "
                                "soma fecha.")
            self._ligar(False)
            return
        self.itens = self.loja.contagem_do_dia()
        self.lista.clear()
        sinais = {"contado": "✓", "pulado": "–", "pendente": "○"}
        for c in self.itens:
            resto = ""
            if c["situacao"] == "contado":
                resto = f"  {q(c['quantidade'])}" + (f"  ({'+' if c['diferenca'] > 0 else ''}{q(c['diferenca'])})" if c["diferenca"] else "")
            item = QListWidgetItem(f"{sinais[c['situacao']]}  {c['nome']}{resto}")
            item.setData(ID, c["produto_id"])
            self.lista.addItem(item)
        self._proximo()

    def _proximo(self) -> None:
        pendentes = [c for c in self.itens if c["situacao"] == "pendente"]
        if pendentes:
            self._por(pendentes[0])
            return
        self.produto = None
        feitos = sum(c["situacao"] == "contado" for c in self.itens)
        self.nome.setText("Contagem de hoje pronta" if feitos else "Nada para contar hoje")
        self.progresso.setText("")
        self.motivo.setText(f"{feitos} {'produto conferido' if feitos == 1 else 'produtos conferidos'}. Para adiantar, procure "
                            "outro produto ao lado." if feitos else "Os produtos que mais vendem estão em dia.")
        self._ligar(False)

    def _ligar(self, ligado: bool) -> None:
        for w in (self.pergunta, self.campo, self.unidade, self.btn_gravar, self.btn_pular):
            w.setVisible(ligado)
        if ligado:
            self.campo.setFocus()

    def _por(self, item: dict) -> None:
        self.produto, self.conferindo = item, None
        ordem = [c["produto_id"] for c in self.itens]
        feitos = sum(c["situacao"] != "pendente" for c in self.itens)
        self.progresso.setText(f"{feitos + 1} de {len(self.itens)}" if item["produto_id"] in ordem and item["situacao"] == "pendente"
                               else "Fora da lista de hoje")
        self.nome.setText(item["nome"])
        self.motivo.setText(item["motivo"])
        self.unidade.setText((item["unidade"] or "un").lower())
        self.campo.clear()
        self.campo.setPlaceholderText("2,5" if item["fracao"] else "0")
        self._ligar(True)

    def escolher(self, produto_id: int) -> None:
        item = next((c for c in self.itens if c["produto_id"] == produto_id), None)
        if item is not None:
            self.recado.clear()
            self._por(item)

    def procurar(self) -> None:
        termo = self.busca.text().strip()
        if not termo:
            return
        achados = [p for p in self.loja.estoque.produtos.achar_no_cadastro(termo, 20) if p["controla_estoque"]]
        self.achados.clear()
        if len(achados) == 1:
            self.avulso(achados[0]["id"])
            return
        for p in achados:
            item = QListWidgetItem(p["nome"])
            item.setData(ID, p["id"])
            self.achados.addItem(item)
        self.achados.setVisible(bool(achados))
        self.recado.setText("" if achados else f"Nenhum produto com estoque controlado parecido com \"{termo}\".")

    def avulso(self, produto_id: int) -> None:
        if self.loja.prateleira_com():
            return
        p = next((p for p in self.loja.produtos if p.id == produto_id), None)
        if p is None:
            return
        self.busca.clear()
        self.achados.hide()
        self.recado.clear()
        self._por({"produto_id": p.id, "nome": p.nome, "unidade": p.unidade, "fracao": p.fracao, "motivo": p.explicar(),
                   "situacao": "avulso"})

    def gravar(self) -> None:
        if self.produto is None:
            return
        try:
            quantidade = fmt.para_qtd(self.campo.text())
            if not self.campo.text().strip() or quantidade < 0:
                raise ValueError("Digite quantos você contou. Se não tem nenhum, digite 0.")
        except ValueError as erro:
            self.recado.setText(str(erro))
            self.campo.setFocus()
            return
        p = next((p for p in self.loja.produtos if p.id == self.produto["produto_id"]), None)
        # Diferença grande num produto já contado antes: pede mais uma olhada, sem dizer o número que o sistema esperava.
        if (p is not None and p.situacao.dias_sem_contar is not None and self.conferindo is None
                and abs(quantidade - p.saldo) >= max(3.0, 0.3 * max(p.saldo, 0))):
            self.conferindo = quantidade
            self.recado.setText("Deu bem diferente do que o sistema esperava. Conte mais uma vez e digite de novo.")
            self.campo.clear()
            self.campo.setFocus()
            return
        loja = self.janela.loja_de_gerente("Gravar a contagem muda o saldo do produto.")
        if loja is None:
            self.recado.setText("Não gravei: a contagem precisa de gerente ou ADM.")
            return
        try:
            r = loja.contar(self.produto["produto_id"], quantidade)
        except ErroNegocio as erro:
            self.recado.setText(str(erro))
            return
        self.janela.recarregar()
        self.mostrar()
        self.recado.setText(self.resultado(r))

    @staticmethod
    def resultado(r: dict) -> str:
        if not r["diferenca"]:
            return f"{r['nome']}: bateu certinho."
        if r["primeira"]:
            return f"{r['nome']}: saldo acertado para {q(r['ficou'])}. Da próxima contagem em diante dá para ver se some."
        valor = f" ({fmt.fmt_brl(abs(r['valor_cent']))})" if r["valor_cent"] else ""
        return f"{r['nome']}: {'faltaram' if r['diferenca'] < 0 else 'sobraram'} {q(abs(r['diferenca']))}{valor}."

    def pular(self) -> None:
        if self.produto is not None and self.produto["situacao"] == "pendente":
            self.loja.pular(self.produto["produto_id"])
        self.recado.clear()
        self.mostrar()


class PaginaFaltar(_Pagina):
    def __init__(self, janela):
        super().__init__(janela)
        linha = QHBoxLayout()
        linha.addWidget(texto("Acabam nos próximos", "secao", False))
        self.dias = _opcoes(PRAZOS, 7)
        self.dias.currentIndexChanged.connect(lambda _: self.mostrar())
        linha.addWidget(self.dias)
        linha.addStretch(1)
        linha.addWidget(_botao("Montar a compra", lambda: janela.abrir("comprar"), "primario"))
        self.coluna.addLayout(linha)
        self.coluna.addWidget(texto("A conta usa o que cada produto vendeu nas últimas oito semanas e o peso de cada dia: sábado não "
                                    "é segunda-feira.", "suave"))
        self.tabela = _tabela(["Produto", "Tem", "Vende por dia", "Quando acaba", "Perde por dia sem ele"])
        self.coluna.addWidget(self.tabela, 1)
        self.recado = texto("", "suave")
        self.coluna.addWidget(self.recado)

    def mostrar(self) -> None:
        linhas = self.loja.vai_faltar(self.dias.currentData())
        self.tabela.setRowCount(len(linhas))
        for i, f in enumerate(linhas):
            self.tabela.setItem(i, 0, _celula(f["nome"], dado=f["produto_id"]))
            self.tabela.setItem(i, 1, _celula(f"{q(f['saldo'])} {f['unidade'].lower()}", True))
            self.tabela.setItem(i, 2, _celula(f"{f['media']:.1f}".replace(".", ","), True))
            quando = f["quando"] + (f", {f['talvez']}" if f["talvez"] else "")
            self.tabela.setItem(i, 3, _celula("saldo errado: conte primeiro" if f["duvidoso"] else quando))
            self.tabela.setItem(i, 4, _celula(fmt.fmt_brl(f["valor_dia_cent"]), True))
        duvidosos = sum(f["duvidoso"] for f in linhas)
        self.recado.setText("Nenhum produto acaba nesse prazo." if not linhas else
                            f"{duvidosos} com o saldo errado ficaram no fim: a data deles só vale depois de contar." if duvidosos else "")


class PaginaComprar(_Pagina):
    def __init__(self, janela):
        super().__init__(janela)
        filtros = tema.LinhaFluida(preencher=False)
        self.dias, self.prazo, self.movimento = _opcoes(PRAZOS, 7), _opcoes(CHEGADA, 0), _opcoes(MOVIMENTOS, 1.0)
        self.folga = _opcoes(FOLGAS, ei.FOLGA)
        self.folga.setToolTip("Quanto a mais comprar para não faltar numa semana forte")
        self.fornecedor = QComboBox()
        self.orcamento = QLineEdit()
        self.orcamento.setPlaceholderText("sem limite")
        self.orcamento.setMaximumWidth(110)
        for rotulo, campo in (("Estoque para", self.dias), ("Chega em", self.prazo), ("Movimento", self.movimento),
                              ("Folga", self.folga), ("Fornecedor", self.fornecedor), ("Tenho para gastar R$", self.orcamento)):
            par = QWidget()
            par.setObjectName("linha")
            linha = QHBoxLayout(par)
            linha.setContentsMargins(0, 0, 8, 0)
            linha.addWidget(texto(rotulo, "legenda", False))
            linha.addWidget(campo)
            filtros.addWidget(par)
        self.coluna.addLayout(filtros)
        self.resumo = texto("", "secao")
        self.coluna.addWidget(self.resumo)
        self.tabela = _tabela(["Produto", "Tem", "Deve vender", "Comprar", "Fardos", "Custo", "Total", "Fornecedor"])
        self.tabela.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.AnyKeyPressed
                                    | QAbstractItemView.EditTrigger.SelectedClicked)
        self.tabela.itemChanged.connect(self._mudou)
        self.coluna.addWidget(self.tabela, 1)
        self.recado = texto("", "aviso")
        self.coluna.addWidget(self.recado)
        botoes = QHBoxLayout()
        self.btn_copiar = _botao("Copiar para o WhatsApp", self.copiar, "primario")
        self.btn_pedido = _botao("Criar o pedido", self.criar_pedido)
        self.btn_imprimir = _botao("Ver e imprimir", self.imprimir)
        for b in (self.btn_copiar, self.btn_pedido, self.btn_imprimir):
            botoes.addWidget(b)
        botoes.addStretch(1)
        self.coluna.addLayout(botoes)
        self._enchendo = False
        self.itens: list[dict] = []
        self._espera = QTimer(self)                  # calcula quando a pessoa para de mexer, não a cada tecla
        self._espera.setSingleShot(True)
        self._espera.setInterval(250)
        self._espera.timeout.connect(self.calcular)
        for sinal in (self.dias.currentIndexChanged, self.prazo.currentIndexChanged, self.movimento.currentIndexChanged,
                      self.folga.currentIndexChanged, self.fornecedor.currentIndexChanged, self.orcamento.textChanged):
            sinal.connect(lambda *_: None if self._enchendo else self._espera.start())

    def mostrar(self) -> None:
        self._enchendo = True
        atual = self.fornecedor.currentData()
        self.fornecedor.clear()
        self.fornecedor.addItem("Todos", None)
        for f in self.loja.estoque.fornecedores_giro():
            self.fornecedor.addItem(f["nome"], f["id"])
        self.fornecedor.setCurrentIndex(max(self.fornecedor.findData(atual), 0))
        self._enchendo = False
        self.calcular()

    def calcular(self) -> None:
        self._espera.stop()
        try:
            limite = self.orcamento.text().strip()
            orcamento = fmt.para_centavos(limite) if limite else None
            r = self.loja.comprar(self.dias.currentData(), self.prazo.currentData(), self.movimento.currentData(),
                                  self.fornecedor.currentData(), orcamento, self.folga.currentData())
        except (ValueError, ErroNegocio) as erro:
            self.recado.setText(str(erro))
            return
        self.itens = r["itens"]
        self._enchendo = True
        self.tabela.setRowCount(len(self.itens))
        for i, p in enumerate(self.itens):
            self.tabela.setItem(i, 0, _marcavel(("(conte antes)  " if p["duvidoso"] else "") + p["nome"], i, not p["duvidoso"]))
            for coluna, valor in ((1, q(p["saldo"])), (2, q(p["previsto"])), (4, self._fardos(p)), (5, fmt.fmt_num(p["custo_cent"])),
                                  (6, fmt.fmt_num(p["total_cent"])), (7, p["fornecedor"])):
                celula = _celula(valor, coluna != 7)
                celula.setFlags(celula.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.tabela.setItem(i, coluna, celula)
            self.tabela.item(i, 0).setFlags(self.tabela.item(i, 0).flags() & ~Qt.ItemFlag.ItemIsEditable)
            comprar = _celula(q(p["comprar"]), True)
            comprar.setToolTip(self.explicar(p))
            self.tabela.setItem(i, 3, comprar)
        self.tabela.setColumnHidden(4, not any(p["fardos"] for p in self.itens))
        self.tabela.setColumnHidden(7, not any(p["fornecedor"] for p in self.itens))
        self._enchendo = False
        avisos = []
        if r["dias"] < r["pedidos"] and self.itens:
            avisos.append(f"Esse dinheiro cobre {r['dias']} {'dia' if r['dias'] == 1 else 'dias'} de tudo, não {r['pedidos']}.")
        elif orcamento is not None and not self.itens:
            avisos.append("Esse dinheiro não compra nem um dia do produto mais barato da lista.")
        if r["duvidosos"]:
            avisos.append(f"{r['duvidosos']} com o saldo errado ficaram desmarcados: conte antes, para não comprar o que já tem.")
        if r["sem_custo"]:
            avisos.append(f"{r['sem_custo']} sem custo cadastrado: não entram no total.")
        self.recado.setText(" ".join(avisos))
        self._somar()

    @staticmethod
    def explicar(p: dict) -> str:
        conta = f"Deve vender {q(p['previsto'])}; com a folga, {q(p['com_folga'])}. Tem {q(max(p['saldo'], 0))}"
        return conta + (f" e {q(p['a_caminho'])} a caminho." if p["a_caminho"] else ".")

    @staticmethod
    def _fardos(p: dict) -> str:
        return f"{p['fardos']} x {p['por_fardo']}" if p["fardos"] else ""

    def _mudou(self, item) -> None:
        if self._enchendo:
            return
        p = self.itens[item.row()]
        if item.column() == 3:
            try:
                quantidade = fmt.para_qtd(item.text())
                if quantidade < 0:
                    raise ValueError
            except ValueError:
                quantidade = p["comprar"]
            p["comprar"] = quantidade
            p["fardos"] = int(quantidade // p["por_fardo"]) if p["por_fardo"] and quantidade % p["por_fardo"] == 0 else 0
            p["total_cent"] = fmt.mult_cent(p["custo_cent"], quantidade)
            self._enchendo = True
            item.setText(q(quantidade))
            self.tabela.item(item.row(), 4).setText(self._fardos(p))
            self.tabela.item(item.row(), 6).setText(fmt.fmt_num(p["total_cent"]))
            self._enchendo = False
        self._somar()

    def escolhidos(self) -> list[dict]:
        return [p for i, p in enumerate(self.itens)
                if self.tabela.item(i, 0).checkState() == Qt.CheckState.Checked and p["comprar"] > 0]

    def _somar(self) -> None:
        escolhidos = self.escolhidos()
        total = sum(p["total_cent"] for p in escolhidos)
        n = len(escolhidos)
        self.resumo.setText(f"{n} {'produto' if n == 1 else 'produtos'}, {fmt.fmt_brl(total)}" if self.itens
                            else "Nada para comprar nesse prazo.")
        for b in (self.btn_copiar, self.btn_pedido, self.btn_imprimir):
            b.setEnabled(bool(escolhidos))

    def copiar(self) -> None:
        try:
            pedido = self.loja.mensagem_ao_fornecedor(self.escolhidos(), self.janela.ctx.config.nome_loja())
        except ErroNegocio as erro:
            self.recado.setText(str(erro))
            return
        QGuiApplication.clipboard().setText(pedido)
        self.recado.setText("Pedido copiado. Cole na conversa do fornecedor.")

    def criar_pedido(self) -> None:
        fornecedor = self.fornecedor.currentData()
        itens = self.escolhidos()
        if fornecedor is None:
            habituais = {p["fornecedor_id"] for p in itens}
            fornecedor = habituais.pop() if len(habituais) == 1 else None
        if fornecedor is None:
            self.recado.setText("Escolha o fornecedor no alto: cada pedido é de um só.")
            return
        try:
            numero = self.loja.criar_pedido(fornecedor, [(p["produto_id"], p["comprar"]) for p in itens])
        except ErroNegocio as erro:
            self.recado.setText(str(erro))
            return
        self.janela.recarregar()
        self.mostrar()
        self.recado.setText(f"Pedido {numero} criado. Quando a mercadoria chegar, confirme em Lançamentos de estoque.")

    def relatorio(self) -> str:
        itens = self.escolhidos()
        linhas = [f"COMPRA PARA {self.dias.currentData()} DIAS - {fmt.fmt_data(fmt.hoje())}", "-" * 70,
                  f"{'Produto':<34}{'Tem':>8}{'Vende':>9}{'Comprar':>9}{'Total':>10}", "-" * 70]
        linhas += [f"{p['nome'][:33]:<34}{q(p['saldo']):>8}{q(p['previsto']):>9}{q(p['comprar']):>9}{fmt.fmt_num(p['total_cent']):>10}"
                   for p in itens]
        return "\n".join(linhas + ["-" * 70, f"{'TOTAL':<60}{fmt.fmt_num(sum(p['total_cent'] for p in itens)):>10}"])

    def imprimir(self) -> None:
        from src.ui_qt.visualizador import JanelaVisualizador
        JanelaVisualizador(self.janela.ctx, "Compra pela previsão", self.relatorio(), parent=self.janela,
                           modulo="lanc_estoque", nome="compra_previsao", tipo="lista_de_compras").exec()


class PaginaDinheiro(_Pagina):
    BLOCOS = (("faltas", "Deixou de vender por falta", "Dias em que o produto estava zerado, pelo que ele costuma vender."),
              ("sumiu", "Sumiu entre uma contagem e outra", "Saiu da prateleira sem passar no caixa."),
              ("perdas", "Perda lançada", "Quebra, vencido e descarte registrados."),
              ("parados", "Parado na prateleira", "Tem estoque e não vende há 30 dias."))

    def __init__(self, janela):
        super().__init__(janela)
        grade = QGridLayout()
        grade.setSpacing(10)
        self.blocos = {}
        for n, (chave, titulo, ajuda) in enumerate(self.BLOCOS):
            quadro, coluna = _cartao()
            linha = QHBoxLayout()
            linha.addWidget(texto(titulo, "secao"), 1)
            total = texto("", "kpi_valor", False)
            linha.addWidget(total)
            coluna.addLayout(linha)
            coluna.addWidget(texto(ajuda, "opcao_ajuda"))
            tabela = _tabela(["Produto", "Quanto", "Valor"])
            tabela.horizontalHeader().hide()
            tabela.setShowGrid(False)
            coluna.addWidget(tabela, 1)
            vazio = texto("Nada no período.", "suave")
            vazio.setAlignment(Qt.AlignmentFlag.AlignTop)
            coluna.addWidget(vazio, 1)
            self.blocos[chave] = (total, tabela, vazio)
            grade.addWidget(quadro, n // 2, n % 2)
        self.coluna.addLayout(grade, 1)

    def mostrar(self) -> None:
        d = self.loja.dinheiro()
        quanto = {"faltas": lambda l: f"{l['dias']} {'dia' if l['dias'] == 1 else 'dias'} sem",
                  "sumiu": lambda l: f"{q(l['unidades'])} un", "perdas": lambda l: f"{q(l['unidades'])} un",
                  "parados": lambda l: f"{q(l['qt_atual'])} un"}
        for chave, (total, tabela, vazio) in self.blocos.items():
            total.setText(fmt.fmt_brl(d[f"{chave}_cent"]))
            tabela.setVisible(bool(d[chave]))
            vazio.setVisible(not d[chave])
            tabela.setRowCount(len(d[chave]))
            for i, l in enumerate(d[chave]):
                tabela.setItem(i, 0, _celula(l["nome"]))
                tabela.setItem(i, 1, _celula(quanto[chave](l), True))
                tabela.setItem(i, 2, _celula(fmt.fmt_brl(l["valor_cent"]), True))


class PaginaRaioX(_Pagina):
    def __init__(self, janela):
        super().__init__(janela)
        linha = QHBoxLayout()
        self.qual = QComboBox()
        self.qual.currentIndexChanged.connect(lambda _: self._trocar())
        linha.addWidget(self.qual, 1)
        self.coluna.addLayout(linha)
        self.explica = texto("", "suave")
        self.coluna.addWidget(self.explica)
        self.tabela = _tabela(["Produto", "Saldo"])
        self.coluna.addWidget(self.tabela, 1)
        self.recado = texto("", "aviso")
        self.coluna.addWidget(self.recado)
        botoes = QHBoxLayout()
        self.btn = _botao("", self.consertar, "primario")
        botoes.addWidget(self.btn)
        self.btn_servico = _botao("Não são mercadoria: parar de controlar", self.parar_de_controlar)
        botoes.addWidget(self.btn_servico)
        botoes.addStretch(1)
        self.coluna.addLayout(botoes)
        self.achados: list[dict] = []

    def mostrar(self, chave: str | None = None) -> None:
        chave = chave or self.qual.currentData()
        self.achados = self.loja.raio_x()
        self.qual.blockSignals(True)
        self.qual.clear()
        for a in self.achados:
            self.qual.addItem(a["titulo"], a["chave"])
        self.qual.setCurrentIndex(max(self.qual.findData(chave), 0) if self.achados else -1)
        self.qual.blockSignals(False)
        self._trocar()

    @property
    def atual(self) -> dict | None:
        return next((a for a in self.achados if a["chave"] == self.qual.currentData()), None)

    def _trocar(self) -> None:
        a = self.atual
        self.recado.clear()
        for w in (self.qual, self.tabela, self.btn):
            w.setVisible(a is not None)
        self.btn_servico.setVisible(a is not None and a["chave"] == "nunca_entrou")
        if a is None:
            self.explica.setText("Nada errado no cadastro. Agora é só manter a contagem do dia.")
            return
        self.explica.setText(a["texto"])
        self.btn.setText({"doses": "Ligar as marcadas", "nunca_entrou": "Contar agora"}.get(a["chave"], a["conserto"]))
        self.tabela.clear()
        if a["chave"] == "doses":
            self._doses(a["produtos"])
            return
        self.tabela.setColumnCount(2)
        self.tabela.setHorizontalHeaderLabels(["Produto", "Preço" if a["chave"] == "sem_custo" else "Saldo no sistema"])
        self._larguras()
        self.tabela.setRowCount(len(a["produtos"]))
        for i, p in enumerate(a["produtos"]):
            marca = a["chave"] in ("negativos", "nunca_entrou", "servicos")
            self.tabela.setItem(i, 0, _marcavel(p["nome"], p["produto_id"], a["chave"] != "nunca_entrou") if marca
                                else _celula(p["nome"], dado=p["produto_id"]))
            self.tabela.setItem(i, 1, _celula(p["detalhe"], True))

    def _larguras(self) -> None:
        cabecalho = self.tabela.horizontalHeader()
        cabecalho.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        cabecalho.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)

    def _doses(self, doses: list[dict]) -> None:
        self.tabela.setColumnCount(5)
        self.tabela.setHorizontalHeaderLabels(["Dose", "Sai da garrafa", "Garrafa (ml)", "Dose (ml)", "Vendidas em 30 dias"])
        self._larguras()
        self.tabela.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.tabela.setRowCount(len(doses))
        self.tabela.verticalHeader().setDefaultSectionSize(38)
        for i, d in enumerate(doses):
            self.tabela.setItem(i, 0, _marcavel(d["nome"], d["produto_id"], bool(d["garrafas"])))
            escolha = QComboBox()
            for g in d["garrafas"]:
                escolha.addItem(g["nome"], g["id"])
            escolha.addItem("Outra garrafa...", None)
            escolha.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            escolha.activated.connect(lambda _n, linha=i: self._outra_garrafa(linha))
            self.tabela.setCellWidget(i, 1, escolha)
            for coluna, valor in ((2, d["volume_ml"]), (3, d["dose_ml"])):
                campo = QLineEdit(str(valor))
                campo.setValidator(QIntValidator(5, 50_000, campo))
                campo.setAlignment(DIREITA)
                campo.setMaximumWidth(84)
                self.tabela.setCellWidget(i, coluna, campo)
            self.tabela.setItem(i, 4, _celula(q(d["vendidas"]), True))

    def _outra_garrafa(self, linha: int) -> None:
        escolha = self.tabela.cellWidget(linha, 1)
        if escolha.currentData() is not None:
            return
        from src.ui_qt.ficha_produto import achar_produto
        garrafa = achar_produto(self.janela.ctx, self, "De qual garrafa sai a dose?", fora=(self.tabela.item(linha, 0).data(ID),))
        if garrafa is not None:
            escolha.insertItem(0, garrafa["nome"], garrafa["id"])
            escolha.setCurrentIndex(0)
            self.tabela.item(linha, 0).setCheckState(Qt.CheckState.Checked)

    def marcados(self) -> list[int]:
        return [i for i in range(self.tabela.rowCount()) if self.tabela.item(i, 0).checkState() == Qt.CheckState.Checked]

    def consertar(self) -> None:
        a = self.atual
        if a is not None:
            {"doses": self.ligar_doses, "negativos": self.zerar, "combos": self.compor, "nunca_entrou": self.contar_marcado,
             "sem_custo": self.informar_custo, "servicos": self.parar_de_controlar}[a["chave"]]()

    def _feito(self, recado: str) -> None:
        self.janela.recarregar()
        self.mostrar()
        self.recado.setText(recado)

    def ligar_doses(self) -> None:
        pares = [(self.tabela.item(i, 0).data(ID), self.tabela.cellWidget(i, 1).currentData(),
                  int(self.tabela.cellWidget(i, 2).text() or 0), int(self.tabela.cellWidget(i, 3).text() or 0),
                  self.tabela.item(i, 0).text()) for i in self.marcados()]
        if not pares:
            self.recado.setText("Marque as doses que quer ligar.")
            return
        if any(garrafa is None for _, garrafa, *_ in pares):
            self.recado.setText("Escolha a garrafa de cada dose marcada, ou desmarque a que não tem.")
            return
        loja = self.janela.loja_de_gerente("Ligar a dose muda o que a venda tira do estoque.")
        if loja is None:
            return
        ligadas = 0
        for dose, garrafa, volume, ml, nome in pares:
            try:
                loja.ligar_dose(dose, garrafa, volume, ml)
                ligadas += 1
            except ErroNegocio as erro:
                self._feito(f"{ligadas} ligadas. Parei em {nome}: {erro}")
                return
        self._feito(f"{ligadas} {'dose ligada' if ligadas == 1 else 'doses ligadas'}. A partir de agora cada dose vendida desce a garrafa. "
                    "Conte as garrafas, inclusive a aberta (meia garrafa é 0,5).")

    def zerar(self) -> None:
        ids = [self.tabela.item(i, 0).data(ID) for i in self.marcados()]
        if not ids:
            self.recado.setText("Marque os produtos que quer zerar.")
            return
        if not self.janela.confirmar("Zerar os negativos", f"{len(ids)} produtos passam a ter saldo 0. Depois, conte cada um ou lance a "
                                                          "próxima compra. Continuar?"):
            return
        loja = self.janela.loja_de_gerente("Zerar muda o saldo dos produtos.")
        if loja is None:
            return
        try:
            n = loja.zerar_negativos(ids)
        except ErroNegocio as erro:
            self.recado.setText(str(erro))
            return
        self._feito(f"{n} {'produto zerado' if n == 1 else 'produtos zerados'}. A próxima compra já entra certa.")

    def contar_marcado(self) -> None:
        linha = next(iter(self.marcados()), self.tabela.currentRow())
        if linha < 0:
            self.recado.setText("Marque o produto que quer contar.")
            return
        produto = self.tabela.item(linha, 0).data(ID)
        self.janela.abrir("contar")
        self.janela.paginas["contar"].avulso(produto)

    def parar_de_controlar(self) -> None:
        linhas = self.marcados()
        if not linhas:
            self.recado.setText("Marque o que não é mercadoria: serviço, gelo do copo, cortesia.")
            return
        loja = self.janela.loja_de_gerente("Parar de controlar tira o saldo do produto.")
        if loja is None:
            return
        try:
            for i in linhas:
                loja.parar_de_controlar(self.tabela.item(i, 0).data(ID))
        except ErroNegocio as erro:
            self.recado.setText(str(erro))
            return
        self._feito(f"{len(linhas)} sem controle de estoque. Continuam vendendo normalmente.")

    def compor(self) -> None:
        linha = max(self.tabela.currentRow(), 0)
        from src.ui_qt.composicao import JanelaComposicao
        try:
            JanelaComposicao(self.janela.ctx, self.tabela.item(linha, 0).data(ID), self.janela).exec()
        except ErroNegocio as erro:
            self.recado.setText(str(erro))
            return
        self._feito("")

    def informar_custo(self) -> None:
        from src.ui_qt.completar_cadastro import JanelaCompletar
        try:
            JanelaCompletar(self.janela.ctx, self.janela, filtro="sem_custo").exec()
        except ErroNegocio as erro:
            self.recado.setText(str(erro))
            return
        self._feito("")


class JanelaEstoqueInteligente(QDialog):
    PAGINAS = (("hoje", "Hoje", PaginaHoje), ("contar", "Contar", PaginaContar), ("faltar", "Vai faltar", PaginaFaltar),
               ("comprar", "Comprar", PaginaComprar), ("dinheiro", "Dinheiro", PaginaDinheiro), ("raio_x", "Raio-x", PaginaRaioX))

    def __init__(self, ctx, parent=None, pagina: str = "hoje", so_contagem: bool = False):
        """`so_contagem`: aberta pelo caixa, para qualquer operador. Ele conta às cegas e um gerente autoriza a gravação."""
        super().__init__(parent)
        self.ctx, self.so_contagem = ctx, so_contagem
        self.exigir_acesso()
        self._gerente_id: int | None = None
        self.loja = EstoqueInteligente(ctx.banco, ctx.operador_id)
        titulo = "Contagem do dia" if so_contagem else "Estoque inteligente"
        self.setWindowTitle(titulo)
        self.resize(*((860, 560) if so_contagem else (1060, 680)))
        fora = QVBoxLayout(self)
        fora.setContentsMargins(16, 12, 16, 12)
        topo = QHBoxLayout()
        topo.addWidget(texto(titulo, "titulo", False), 1)
        topo.addWidget(_botao("Atualizar (F5)", self.atualizar))
        topo.addWidget(_botao("Fechar", self.reject))
        fora.addLayout(topo)
        outro = self.loja.prateleira_com()
        if outro and not so_contagem:
            fora.addWidget(texto(f"Este caixa divide a prateleira com {outro}. Aqui aparece só a parte deste. A soma, a contagem do dia e a "
                                 "lista de compra ficam no celular do dono, em Estoque.", "aviso"))
        corpo = QHBoxLayout()
        corpo.setSpacing(14)
        self.menu = QListWidget()
        self.menu.setObjectName("assuntos")
        self.menu.setFixedWidth(132)
        self.pilha = QStackedWidget()
        self.paginas = {}
        for chave, rotulo, classe in self._paginas():
            item = QListWidgetItem(rotulo)
            item.setData(ID, chave)
            self.menu.addItem(item)
            self.paginas[chave] = classe(self)
            self.pilha.addWidget(self.paginas[chave])
        corpo.addWidget(self.menu)
        corpo.addWidget(self.pilha, 1)
        fora.addLayout(corpo, 1)
        self.menu.currentRowChanged.connect(self._trocou)
        QShortcut(QKeySequence("F5"), self, activated=self.atualizar)
        self.menu.setVisible(not so_contagem)
        self.menu.setFocus()
        self.abrir(pagina)

    def _paginas(self):
        return tuple(p for p in self.PAGINAS if p[0] == "contar") if self.so_contagem else self.PAGINAS

    def exigir_acesso(self) -> None:
        if self.ctx.operador is None:
            raise ErroPermissao("Entre com um operador para ver o estoque.")
        if not self.so_contagem and not self.ctx.pode("lanc_estoque"):
            raise ErroPermissao("Seu acesso não permite ver o estoque.")

    # ---- navegação
    def _trocou(self, linha: int) -> None:
        if linha >= 0:
            self.pilha.setCurrentIndex(linha)
            self.pilha.currentWidget().mostrar()

    def abrir(self, chave: str) -> None:
        linha = next((i for i, p in enumerate(self._paginas()) if p[0] == chave), 0)
        if self.menu.currentRow() == linha:
            self._trocou(linha)
        else:
            self.menu.setCurrentRow(linha)

    def abrir_raio_x(self, chave: str) -> None:
        self.abrir("raio_x")
        self.paginas["raio_x"].mostrar(chave)

    def recarregar(self) -> None:
        """Lê o banco de novo na próxima consulta."""
        self.loja = EstoqueInteligente(self.ctx.banco, self.ctx.operador_id)

    def atualizar(self) -> bool:
        self.exigir_acesso()
        self.recarregar()
        self.pilha.currentWidget().mostrar()
        return True

    # ---- permissão para mudar saldo
    def loja_de_gerente(self, motivo: str) -> EstoqueInteligente | None:
        """Quem é nível 4 grava direto. Os outros pedem a senha de um gerente uma vez, e ela vale até fechar esta janela: a
        contagem fica no nome de quem autorizou."""
        operador = self.ctx.acesso.operador(self.ctx.operador_id)
        if operador is not None and operador.nivel >= 4:
            return self.loja
        if self._gerente_id is None:
            senha = self.pedir_senha(motivo)
            if senha is None:
                return None
            try:
                gerente = self.ctx.acesso.validar_supervisor(senha, "lanc_estoque")
            except ErroNegocio as erro:
                self.avisar(str(erro))
                return None
            if gerente is None or gerente.nivel < 4:
                self.avisar("Senha inválida, ou de quem não é gerente nem ADM.")
                return None
            self._gerente_id = gerente.id
        return EstoqueInteligente(self.ctx.banco, self._gerente_id)

    def pedir_senha(self, motivo: str) -> str | None:
        senha, ok = QInputDialog.getText(self, "Autorização", f"{motivo}\nSenha de gerente ou ADM:", QLineEdit.EchoMode.Password)
        return senha if ok else None

    def confirmar(self, titulo: str, pergunta: str) -> bool:
        return QMessageBox.question(self, titulo, pergunta) == QMessageBox.StandardButton.Yes

    def avisar(self, recado: str) -> None:
        QMessageBox.warning(self, "Estoque inteligente", recado)
