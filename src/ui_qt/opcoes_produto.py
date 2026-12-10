"""Escolhas do produto: a pergunta do caixa na venda e o cadastro dos grupos (com a baixa de estoque de cada opção)."""
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QGroupBox, QPushButton, QScrollArea, QVBoxLayout,
                               QWidget)
from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.ui_qt.tema import texto


class DialogoEscolherOpcoes(QDialog):
    """A pergunta do caixa ao lançar um produto com escolhas ("Qual energético?"). As teclas 1 a 9 marcam a opção; quando
    há uma pergunta só, de escolha única, a tecla já confirma. A opção que dá baixa no estoque mostra o saldo e também
    pode ser escolhida bipando o produto (a lata do energético).

    O leitor de código de barras "digita" os números muito rápido e termina com Enter. Por isso um número só vale como
    tecla depois de `ESPERA_MS` sem outro número atrás: uma rajada é leitura, nunca a opção 7 seguida de outras."""
    ESPERA_MS = 150

    def __init__(self, banco, produto_id, parent=None):
        super().__init__(parent)
        from src.ui_qt.ficha_produto import qtd_texto
        self.ctrl, self.produto_id = OpcoesProdutoController(banco), produto_id
        grupos = self.ctrl.grupos_venda(produto_id)
        produto = banco.um("SELECT nome, texto_sugestao FROM produtos WHERE id = ?", (produto_id,))
        self._direto = len(grupos) == 1 and grupos[0]["minimo"] == 1 and grupos[0]["maximo"] == 1
        self.setWindowTitle(f"Qual {grupos[0]['nome'].lower()}?" if self._direto else "Adicionais e opções")
        self.resize(520, 520)
        self.opcoes_ids = []
        self.caixas = []                    # (id da opção, QCheckBox), na ordem da tela
        self._por_barras = {}               # código de barras do produto ligado -> QCheckBox da opção
        self._rajada = ""                   # números digitados em sequência (tecla do operador ou leitura do leitor)
        self._relogio = QTimer(self)
        self._relogio.setSingleShot(True)
        self._relogio.setInterval(self.ESPERA_MS)
        self._relogio.timeout.connect(self._fim_da_rajada)
        self._grupo_de = {}                 # QCheckBox -> (caixas do mesmo grupo, máximo de escolhas)
        trava_sem_saldo = not banco.cfg_bool("permitir_venda_sem_estoque", True)
        layout = QVBoxLayout(self)
        if produto is not None:
            layout.addWidget(texto(produto["nome"], "titulo"))
            descricao = (produto["texto_sugestao"] or "").strip()
            if descricao:
                layout.addWidget(texto(descricao, "suave"))
        pagina = QWidget()
        coluna = QVBoxLayout(pagina)
        numero = 0
        for g in grupos:
            if g["minimo"] == g["maximo"] == 1:
                regra = "escolha 1"
            elif g["minimo"] == 0:
                regra = "opcional" if g["maximo"] == 1 else f"opcional, até {g['maximo']}"
            else:
                regra = f"escolha de {g['minimo']} a {g['maximo']}"
            quadro = QGroupBox(f"{g['nome']} — {regra}")
            lista = QVBoxLayout(quadro)
            do_grupo = []
            for o in g["opcoes"]:
                numero += 1
                rotulo = (f"{numero}. " if numero <= 9 else "") + o["nome"]
                if o["preco_cent"]:
                    rotulo += f" · + {fmt.fmt_brl(o['preco_cent'])}"
                caixa = QCheckBox()
                saldo = o.get("estoque")
                if saldo is not None:
                    falta = saldo < o.get("quantidade", 1)
                    rotulo += " · sem estoque" if falta else f" · {qtd_texto(saldo)} em estoque"
                    if falta and trava_sem_saldo:
                        caixa.setEnabled(False)           # a loja não vende sem saldo: nem deixa escolher
                caixa.setText(rotulo)
                caixa.setMinimumHeight(38)                # linha alta: dá para tocar na tela
                caixa.toggled.connect(lambda marcado, c=caixa: self._marcou(c, marcado))
                lista.addWidget(caixa)
                do_grupo.append(caixa)
                self.caixas.append((o["id"], caixa))
                if o.get("barras"):
                    self._por_barras.setdefault(o["barras"], caixa)
            for caixa in do_grupo:
                self._grupo_de[caixa] = (do_grupo, g["maximo"])
            coluna.addWidget(quadro)
        coluna.addStretch(1)
        self.resize(520, min(620, 230 + 44 * numero + 40 * len(grupos)))
        rolagem = QScrollArea()
        rolagem.setWidgetResizable(True)
        rolagem.setWidget(pagina)
        layout.addWidget(rolagem)
        if numero:
            dica = "Tecle o número da opção" + (" para lançar." if self._direto else " e Enter para lançar.")
            if self._por_barras:
                dica += " Ou bipe o produto escolhido."
            layout.addWidget(texto(dica, "suave"))
        self.erro = texto("", "aviso")
        layout.addWidget(self.erro)
        botoes = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        botoes.accepted.connect(self.confirmar)
        botoes.rejected.connect(self.reject)
        layout.addWidget(botoes)

    def _marcou(self, caixa, marcado):
        """Pergunta de escolha única: marcar uma desmarca a outra, sem o operador ter de desfazer antes."""
        do_grupo, maximo = self._grupo_de[caixa]
        if marcado and maximo == 1:
            for outra in do_grupo:
                if outra is not caixa and outra.isChecked():
                    outra.setChecked(False)

    def keyPressEvent(self, evento):
        tecla = evento.text()
        if tecla.isdigit():
            self._rajada += tecla
            self._relogio.start()
            return
        if evento.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._rajada:
            leitura = len(self._rajada) > 1
            self._fim_da_rajada()
            if leitura:                     # o Enter era o fim da leitura do leitor, não o "confirmar" do operador
                return
        super().keyPressEvent(evento)

    def _fim_da_rajada(self):
        """Decide o que foram os números: um só é a tecla da opção; vários seguidos são um código de barras."""
        self._relogio.stop()
        numeros, self._rajada = self._rajada, ""
        if not numeros:
            return
        if len(numeros) == 1:
            posicao = int(numeros)
            caixa = self.caixas[posicao - 1][1] if 1 <= posicao <= min(len(self.caixas), 9) else None
            alternar = True
        else:
            caixa, alternar = self._por_barras.get(numeros), False
            if caixa is None:
                self.erro.setText("Esse código não é de nenhuma opção desta pergunta.")
                return
        if caixa is None or not caixa.isEnabled():
            return
        self.erro.setText("")
        caixa.setChecked(True if self._direto or not alternar else not caixa.isChecked())
        if self._direto:
            self.confirmar()

    def confirmar(self):
        ids = [uid for uid, c in self.caixas if c.isChecked()]
        try:
            self.ctrl.selecionar(self.produto_id, ids)
        except ErroNegocio as exc:
            self.erro.setText(str(exc))
            return
        self.opcoes_ids = ids
        self.accept()


class DialogoCadastroOpcoes(QDialog):
    """Escolhas de um produto já cadastrado (botão "Adicionais e opções" da lista). No cadastro do produto, a aba
    Composição mostra o mesmo editor junto dos itens fixos."""

    def __init__(self, ctx, produto_id, parent=None):
        super().__init__(parent)
        from src.ui_qt.cadastros import exigir_acesso
        from src.ui_qt.ficha_produto import EditorEscolhas
        exigir_acesso(ctx, "produtos")
        self.ctx, self.produto_id = ctx, produto_id
        self.ctrl = OpcoesProdutoController(ctx.banco)
        self.setWindowTitle("Adicionais e opções do produto")
        self.resize(760, 640)
        layout = QVBoxLayout(self)
        layout.addWidget(texto("O caixa pergunta estas escolhas ao lançar o produto. Preço a mais por unidade (bacon "
                               "extra); a opção ligada ao estoque dá baixa no produto escolhido (o energético da dose).",
                               "suave"))
        self.editor = EditorEscolhas(ctx, ctx.produtos.ficha(produto_id)["grupos"], produto_id)
        self.grupos = self.editor.grupos
        novo = QPushButton("Adicionar pergunta")
        novo.setAutoDefault(False)
        novo.clicked.connect(lambda: self.editor.adicionar_grupo())
        layout.addWidget(novo, 0, Qt.AlignmentFlag.AlignLeft)
        pagina = QWidget()
        coluna = QVBoxLayout(pagina)
        coluna.addWidget(self.editor)
        coluna.addStretch(1)
        rolagem = QScrollArea()
        rolagem.setWidgetResizable(True)
        rolagem.setWidget(pagina)
        layout.addWidget(rolagem)
        self.erro = texto("", "aviso")
        layout.addWidget(self.erro)
        botoes = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        botoes.accepted.connect(self.salvar)
        botoes.rejected.connect(self.reject)
        layout.addWidget(botoes)

    def adicionar_grupo(self, dados=None):
        return self.editor.adicionar_grupo(dados)

    def salvar(self):
        try:
            from src.ui_qt.cadastros import exigir_acesso
            exigir_acesso(self.ctx, "produtos")
            self.ctrl.salvar(self.produto_id, self.editor.dados(), self.ctx.operador_id)
        except (ErroNegocio, ValueError) as exc:
            self.erro.setText(str(exc))
            return
        self.accept()
