"""Cadastrar produtos pelo leitor, um atrás do outro, numa tela só.

Passa o produto no leitor: se ele já existe, abre para corrigir; se é novo, o nome, o grupo, o NCM e a foto vêm sozinhos
(src/controllers/ficha_barras.py) e a pessoa só põe custo, preço e quantidade. Enter anda para o próximo campo e, no último,
salva e volta para o leitor. A busca roda por trás: dá para ir digitando enquanto ela não chega.
"""
from __future__ import annotations

import re

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox,
    QPushButton, QVBoxLayout,
)

from src.controllers import ficha_barras
from src.controllers.cadastro_agil import CadastroAgil, preco_sugerido
from src.controllers.estoque_controller import EstoqueController
from src.core import custo_lucro, edicao
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.fiscal import ncm as ncm_mod
from src.ui_qt.cadastros import exigir_acesso
from src.ui_qt.foto_produto import QuadroFoto
from src.ui_qt.tema import texto

DICA = "Passe o produto no leitor. Se ele já existe, abre para corrigir."
FONTES = {"nuvem": "Achado: é o nome que as lojas usam para este código. Confira e ponha o preço.",
          "internet": "Achado na internet. Confira o nome e ponha o preço.",
          "": "Código novo por aqui: digite o nome."}
AVISO_CUSTO = "O custo está igual ou maior que o preço. Confira; para gravar assim mesmo, salve de novo."


def _por_tras(base, codigo: str, ao_chegar) -> None:
    from src.ui_qt.trabalho import por_tras
    por_tras(lambda: ficha_barras.buscar(base, codigo), ao_chegar)


class JanelaCadastroAgil(QDialog):
    """`buscar(base, codigo, ao_chegar)` procura o código por trás; os testes trocam por uma resposta pronta."""

    def __init__(self, ctx, parent=None, buscar=None):
        super().__init__(parent)
        self.ctx = ctx
        self._operador_id = ctx.operador_id
        exigir_acesso(ctx, "produtos")
        self.regra = CadastroAgil(ctx.banco, ctx.operador_id)
        self.ve_custo = self.regra.ve_custo()
        self._buscar = buscar or _por_tras
        self._base = ficha_barras.base_da_nuvem(ctx.banco)
        self._aberta = True
        self.mudou = False                          # algum produto gravado: quem abriu atualiza a lista
        self.produto: dict | None = None            # preenchido = corrigindo um que já existe
        self._codigo = ""                           # o código do formulário (o campo do leitor pode já ter outro)
        self._foto = None
        self._preco_digitado = self._grupo_escolhido = False
        self.setWindowTitle("Cadastrar pelo leitor")
        self.resize(940, 540)
        self._montar()
        self.limpar()

    # ------------------------------------------------------------ tela
    def _montar(self) -> None:
        geral = QVBoxLayout(self)
        geral.addWidget(texto("Cadastrar pelo leitor", "titulo"))
        linha = QHBoxLayout()
        self.barras = QLineEdit()
        self.barras.setObjectName("agil_barras")
        self.barras.setMaxLength(14)
        self.barras.setPlaceholderText("Código de barras")
        self.barras.setAccessibleName("Código de barras")
        self.barras.setMinimumHeight(38)
        self.barras.returnPressed.connect(self.ler_codigo)
        linha.addWidget(self.barras, 1)
        self.btn_sem_codigo = QPushButton("Produto sem código")
        self.btn_sem_codigo.setToolTip("Gelo, porção, dose: o que não tem código de barras")
        self.btn_sem_codigo.clicked.connect(self.sem_codigo)
        linha.addWidget(self.btn_sem_codigo)
        geral.addLayout(linha)
        self.situacao = texto(DICA, "suave")
        geral.addWidget(self.situacao)

        corpo = QHBoxLayout()
        ficha = QFrame()
        ficha.setObjectName("cartao")
        grade = QGridLayout(ficha)
        grade.setHorizontalSpacing(12)
        grade.setVerticalSpacing(10)
        grade.setColumnStretch(1, 1)
        grade.setColumnStretch(3, 1)

        def por(rotulo: str, campo, fila: int, coluna: int = 0, largura: int = 1):
            etiqueta = QLabel(rotulo)
            etiqueta.setBuddy(campo)
            grade.addWidget(etiqueta, fila, coluna)
            grade.addWidget(campo, fila, coluna + 1, 1, largura)
            campo.setAccessibleName(rotulo)
            return campo

        self.nome = por("Nome", QLineEdit(), 0, largura=3)
        self.nome.setMaxLength(50)
        self.grupo = por("Grupo", QComboBox(), 1, largura=3)
        for r in self.ctx.banco.todos("SELECT s.id, s.nome, g.nome AS grupo FROM subgrupos s "
                                      "JOIN grupos g ON g.id = s.grupo_id ORDER BY g.nome, s.nome"):
            self.grupo.addItem(f"{r['nome']} - {r['grupo']}", r["id"])
        self.grupo.activated.connect(self._grupo_mudou)
        self.custo = self.margem = None
        fila = 2
        if self.ve_custo:
            self.custo = por("Custo (R$)", self._numero("o que pagou"), fila)
            self.margem = por("Margem (%)", self._numero("ex.: 35"), fila, 2)
            self.custo.textEdited.connect(self._custo_mudou)
            self.margem.textEdited.connect(self._margem_mudou)
            fila += 1
        self.preco = por("Preço de venda (R$)", self._numero("0,00"), fila)
        self.preco.textEdited.connect(self._preco_mudou)
        self.gelada = None
        if not edicao.atual().sem_gelada:
            self.gelada = por("Preço gelada (R$)", self._numero("se tiver"), fila, 2)
        self.quantidade = por("Quantidade na loja", self._numero("opcional"), fila + 1)
        self.quantidade.setToolTip("Quanto tem agora. Num produto que já existe, o número vira a contagem do estoque.")
        self.minimo = por("Avisar quando chegar em", self._numero("opcional"), fila + 1, 2)
        self.ncm = por("NCM", QLineEdit(), fila + 2)
        self.ncm.setPlaceholderText("nota fiscal")
        self.ncm.setMaxLength(10)
        self.nome.editingFinished.connect(self._sugerir_ncm)
        self.lucro = texto("", "suave")
        grade.addWidget(self.lucro, fila + 2, 2, 1, 2)
        grade.setRowStretch(fila + 3, 1)
        corpo.addWidget(ficha, 5)

        lado = QVBoxLayout()
        self.foto = QuadroFoto(150)
        self.foto.setMinimumHeight(120)
        lado.addWidget(self.foto)
        self.titulo_feitos = texto("Feitos agora", "subtitulo")
        lado.addWidget(self.titulo_feitos)
        self.feitos = QListWidget()
        self.feitos.setToolTip("Dois cliques para corrigir")
        self.feitos.itemDoubleClicked.connect(lambda item: self.abrir_produto(item.data(Qt.ItemDataRole.UserRole)))
        lado.addWidget(self.feitos, 1)
        corpo.addLayout(lado, 2)
        geral.addLayout(corpo, 1)

        self.mensagem = texto("", "aviso")
        geral.addWidget(self.mensagem)
        rodape = QHBoxLayout()
        fechar = QPushButton("Fechar")
        fechar.setAutoDefault(False)
        fechar.clicked.connect(self.reject)
        rodape.addWidget(fechar)
        self.btn_completo = QPushButton("Cadastro completo")
        self.btn_completo.setAutoDefault(False)
        self.btn_completo.setToolTip("Promoção, composição, atacado e o resto das opções deste produto")
        self.btn_completo.clicked.connect(self.abrir_completo)
        rodape.addWidget(self.btn_completo)
        rodape.addStretch(1)
        self.btn_limpar = QPushButton("Limpar")
        self.btn_limpar.setAutoDefault(False)
        self.btn_limpar.clicked.connect(lambda: self.limpar())
        rodape.addWidget(self.btn_limpar)
        self.btn_salvar = QPushButton("Salvar e próximo (F2)")
        self.btn_salvar.setObjectName("primario")
        self.btn_salvar.setAutoDefault(False)
        self.btn_salvar.clicked.connect(self.salvar)
        rodape.addWidget(self.btn_salvar)
        geral.addLayout(rodape)
        QShortcut(QKeySequence("F2"), self).activated.connect(self.salvar)
        self.btn_sem_codigo.setAutoDefault(False)

        campos = [c for c in (self.nome, self.custo, self.margem, self.preco, self.gelada, self.quantidade) if c is not None]
        for atual, proximo in zip(campos, campos[1:]):         # Enter passa para o próximo; no último, salva
            atual.returnPressed.connect(lambda c=proximo: self._ir(c))
        self.quantidade.returnPressed.connect(self.salvar)
        self.minimo.returnPressed.connect(self.salvar)
        self.ncm.returnPressed.connect(self.salvar)
        for campo in campos + [self.minimo, self.ncm]:
            campo.installEventFilter(self)

    @staticmethod
    def _numero(dica: str) -> QLineEdit:
        campo = QLineEdit()
        campo.setPlaceholderText(dica)
        campo.setAlignment(Qt.AlignmentFlag.AlignRight)
        return campo

    @staticmethod
    def _ir(campo) -> None:
        campo.setFocus()
        campo.selectAll()

    def eventFilter(self, objeto, evento):  # noqa: N802 - nome do Qt
        # Quem chega no campo com Tab ou clique também digita por cima do valor sugerido.
        if evento.type() == QEvent.Type.FocusIn and isinstance(objeto, QLineEdit) and objeto is not self.nome:
            if evento.reason() == Qt.FocusReason.TabFocusReason:
                objeto.selectAll()
        return super().eventFilter(objeto, evento)

    # ------------------------------------------------------------ começar um produto
    def limpar(self, recado: str = "") -> None:
        self.produto, self._codigo, self._foto = None, "", None
        self._preco_digitado = self._grupo_escolhido = False
        self._ncm_sugerido = self._nome_do_ncm = ""
        for campo in (self.nome, self.custo, self.margem, self.preco, self.gelada, self.quantidade, self.minimo, self.ncm):
            if campo is not None:
                campo.clear()
                campo.setEnabled(True)
        self.ncm.setPlaceholderText("nota fiscal")
        self.ncm.setToolTip("")
        if self.custo is not None:
            self.custo.setPlaceholderText("o que pagou")
        self.quantidade.setPlaceholderText("opcional")
        self.foto.definir(None)
        self.lucro.setText("")
        self.barras.clear()
        self.situacao.setText(recado or DICA)
        self.mensagem.setText("")
        self.btn_salvar.setText("Salvar e próximo (F2)")
        self._ligar(False)
        self.barras.setFocus()

    def _ligar(self, ligado: bool) -> None:
        for campo in (self.nome, self.grupo, self.custo, self.margem, self.preco, self.gelada, self.quantidade, self.minimo,
                      self.ncm):
            if campo is not None:
                campo.setEnabled(ligado)
        self.btn_salvar.setEnabled(ligado)
        self.btn_limpar.setEnabled(ligado)
        self.btn_completo.setEnabled(self.produto is not None)

    def _tem_digitado(self) -> bool:
        """Há algo no formulário que se perderia ao abrir outro produto?"""
        if self.produto is None:
            return bool(self._codigo or self.nome.isEnabled()) and bool(
                self.preco.text().strip() or (self.custo is not None and self.custo.text().strip())
                or self.quantidade.text().strip())
        return bool(self._mudancas_simples()) or bool(self.quantidade.text().strip())

    def _pode_trocar(self) -> bool:
        if not self._tem_digitado():
            return True
        nome = self.nome.text().strip() or "o produto da tela"
        resposta = QMessageBox(QMessageBox.Icon.Question, "Produto sem salvar", f"{nome} ainda não foi salvo.", parent=self)
        salvar = resposta.addButton("Salvar", QMessageBox.ButtonRole.AcceptRole)
        descartar = resposta.addButton("Descartar", QMessageBox.ButtonRole.DestructiveRole)
        resposta.addButton("Voltar", QMessageBox.ButtonRole.RejectRole)
        resposta.exec()
        if resposta.clickedButton() is salvar:
            return self.salvar()
        return resposta.clickedButton() is descartar

    def ler_codigo(self) -> bool:
        codigo = self.barras.text().strip()
        if not codigo:
            return False
        if codigo != self._codigo and not self._pode_trocar():
            self.barras.setText(self._codigo)
            return False
        existente = self.ctx.produtos.buscar_codigo(codigo, apenas_venda=False)
        if existente:
            return self.abrir_produto(existente["id"], codigo)
        if not re.fullmatch(r"\d{1,14}", codigo):
            self.limpar()
            self.mensagem.setText("O código de barras só tem números. Para o que não tem código, use Produto sem código.")
            return False
        self.limpar()
        self.barras.setText(codigo)
        self._codigo = codigo
        self._novo()
        if len(codigo) >= 8:
            self.situacao.setText("Procurando este código…")
            self._buscar(self._base, codigo, lambda achado: self._chegou(codigo, achado))
        else:
            self.situacao.setText(FONTES[""])
        return True

    def sem_codigo(self) -> None:
        if self._pode_trocar():
            self.limpar("Produto sem código de barras: o caixa acha pelo nome ou pelo código interno.")
            self._novo()

    def _novo(self) -> None:
        self._ligar(True)
        if self.margem is not None:
            self.margem.setText(str(self.regra.margem_do_grupo(self.grupo.currentData())))
        self.nome.setFocus()

    def _chegou(self, codigo: str, achado: dict | None) -> None:
        """A resposta da busca. Só preenche o que a pessoa ainda não digitou."""
        if not self._aberta or codigo != self._codigo or self.produto is not None:
            return
        achado = achado or dict(ficha_barras.VAZIA)
        self.situacao.setText(FONTES.get(achado.get("fonte", ""), FONTES[""]))
        if achado.get("foto") is not None:
            self._foto = achado["foto"]
            self.foto.definir(self._foto.miniatura)
        if not achado.get("nome"):
            return
        no_nome = self.nome.hasFocus()
        if not self.nome.text().strip():
            self.nome.setText(achado["nome"])
            if no_nome:
                self._ir(self.custo if self.custo is not None else self.preco)
        grupo = self.regra.subgrupo_pelo_nome(achado.get("categoria", ""))
        if grupo is not None and not self._grupo_escolhido:
            self.grupo.setCurrentIndex(self.grupo.findData(grupo))
            self._margem_do_grupo()
        if achado.get("ncm") and self.ncm.text().strip() in ("", self._ncm_sugerido):
            self.ncm.setText(ncm_mod.formatar(achado["ncm"]))        # o que as lojas usam vale mais que o palpite pelo nome
            self._ncm_sugerido = "-"
        self._sugerir_ncm()

    def abrir_produto(self, produto_id: int, codigo: str = "") -> bool:
        p = self.ctx.produtos.por_id(produto_id)
        if p is None:
            self.mensagem.setText("O produto não existe mais.")
            return False
        self.limpar()
        self.produto, self._codigo = p, codigo or (p["cbarra"] or "")
        self.barras.setText(self._codigo)
        self._ligar(True)
        self.nome.setText(p["nome"])
        self.grupo.setCurrentIndex(max(0, self.grupo.findData(p["subgrupo_id"])))
        self.preco.setText(fmt.fmt_num(p["preco_cent"]))
        if self.gelada is not None and p["preco_gelada_cent"]:
            self.gelada.setText(fmt.fmt_num(p["preco_gelada_cent"]))
        if self.custo is not None:
            composto = bool(self.ctx.produtos.composicao(p["id"]))
            custo = self.ctx.produtos.custo(p["id"])
            self.custo.setText(fmt.fmt_num(custo) if custo else "")
            self.custo.setEnabled(not composto)
            if composto:
                self.custo.setPlaceholderText("da composição")
        if p["estoque_minimo"]:
            self.minimo.setText(fmt.fmt_qtd_curta(p["estoque_minimo"]))
        self.ncm.setText(ncm_mod.formatar(p["ncm"]))
        self._sugerir_ncm()
        if p["controla_estoque"]:
            self.quantidade.setPlaceholderText(f"tem {fmt.fmt_qtd_curta(p['qt_atual'])}")
        self.foto.definir(self._foto_guardada(p["id"]))
        self._preco_digitado = self._grupo_escolhido = True
        self._mostrar_lucro(da_margem=False)
        self.situacao.setText(f"{p['nome']} já está cadastrado (código {p['codigo'].lstrip('0') or '0'}). Mude o que precisar e salve.")
        self.btn_salvar.setText("Salvar e próximo (F2)")
        self._ir(self.custo if self.custo is not None and self.custo.isEnabled() else self.preco)
        self._inicial = self._valores()
        return True

    def _foto_guardada(self, produto_id: int):
        from src.controllers.foto_produto_controller import FotoProdutoController
        return FotoProdutoController(self.ctx.banco).imagem(produto_id)

    # ------------------------------------------------------------ custo, margem e preço
    @staticmethod
    def _centavos(campo) -> int:
        """O valor digitado, ou 0 enquanto ele não é um número."""
        try:
            return max(fmt.para_centavos(campo.text()), 0) if campo is not None and campo.text().strip() else 0
        except ValueError:
            return 0

    def _pct(self) -> int:
        bruto = self.margem.text().strip().rstrip("%").strip() if self.margem is not None else ""
        return int(bruto) if bruto.isdigit() and 0 < int(bruto) < 100 else 0

    def _sugerir_preco(self) -> None:
        custo, pct = self._centavos(self.custo), self._pct()
        if custo and pct:
            self.preco.setText(fmt.fmt_num(preco_sugerido(custo, pct)))
        self._mostrar_lucro(da_margem=False)

    def _custo_mudou(self, *_):
        if self._preco_digitado:
            self._mostrar_lucro()
        else:
            self._sugerir_preco()

    def _margem_mudou(self, *_):
        self._preco_digitado = False
        self._sugerir_preco()

    def _preco_mudou(self, *_):
        self._preco_digitado = bool(self.preco.text().strip())
        self._mostrar_lucro()

    def _margem_do_grupo(self) -> None:
        if self.margem is not None and not self._preco_digitado:
            self.margem.setText(str(self.regra.margem_do_grupo(self.grupo.currentData())))
            self._sugerir_preco()

    def _grupo_mudou(self, *_):
        self._grupo_escolhido = True
        if self.produto is None:
            self._margem_do_grupo()

    def _mostrar_lucro(self, da_margem: bool = True) -> None:
        """O lucro por unidade e, quando o preço foi digitado, a margem que ele dá."""
        if self.custo is None:
            return
        custo, preco = self._centavos(self.custo), self._centavos(self.preco)
        if not custo or not preco:
            self.lucro.setText("")
            return
        bp = custo_lucro.margem_bp(preco, custo)
        if (da_margem or self.produto is not None) and self.margem is not None:
            self.margem.setText(str(round(bp / 100)) if bp > 0 else "")
        if preco <= custo:
            self.lucro.setText(f"Sem lucro: o custo é {fmt.fmt_brl(custo)}.")
        else:
            self.lucro.setText(f"Sobram {fmt.fmt_brl(preco - custo)} em cada um ({custo_lucro.margem_texto(preco, custo)}).")

    def _sugerir_ncm(self) -> None:
        """Produto novo: o NCM mais comum para o nome entra no campo, à vista, e troca junto com o nome enquanto a pessoa
        não puser outro. Num produto que já existe, a sugestão fica só apagada, ao fundo."""
        nome = self.nome.text().strip()
        if nome == self._nome_do_ncm:                       # quem apagou a sugestão de propósito não a recebe de volta
            return
        self._nome_do_ncm = nome
        sugestao = ncm_mod.sugerir(nome)
        numero = ncm_mod.formatar(sugestao[0]) if sugestao else ""
        if self.produto is not None:
            self.ncm.setPlaceholderText(numero or "nota fiscal")
            self.ncm.setToolTip(f"Sugestão pelo nome: {numero} ({sugestao[1]})" if sugestao else "")
        elif self.ncm.text().strip() in ("", self._ncm_sugerido):
            self.ncm.setText(numero)
            self.ncm.setToolTip(f"Sugerido pelo nome: {sugestao[1]}. Confira com o contador." if sugestao else "")
            self._ncm_sugerido = numero

    # ------------------------------------------------------------ gravar
    def _ler_dinheiro(self, campo, rotulo: str) -> int:
        if campo is None or not campo.text().strip():
            return 0
        from src.ui_qt.caixa import ler_dinheiro
        try:
            return ler_dinheiro(campo.text(), permitir_zero=True)
        except ValueError as erro:
            self._ir(campo)
            raise ErroNegocio(f"{rotulo}: {erro}") from None

    def _ler_quantidade(self, campo, rotulo: str) -> float | None:
        if not campo.text().strip():
            return None
        try:
            valor = fmt.para_qtd(campo.text())
            if valor < 0:
                raise ValueError("não pode ser negativa.")
        except ValueError as erro:
            self._ir(campo)
            raise ErroNegocio(f"{rotulo}: {erro}") from None
        return valor

    def _valores(self) -> dict:
        """O formulário como texto, para saber o que mudou num produto que já existe."""
        dados = {"nome": self.nome.text().strip(), "subgrupo_id": self.grupo.currentData(),
                 "preco_cent": self.preco.text().strip(), "estoque_minimo": self.minimo.text().strip(),
                 "ncm": self.ncm.text().strip()}
        if self.gelada is not None:
            dados["preco_gelada_cent"] = self.gelada.text().strip()
        if self.custo is not None and self.custo.isEnabled():
            dados["custo_medio_cent"] = self.custo.text().strip()
        return dados

    def _mudancas_simples(self) -> dict:
        agora = self._valores()
        return {chave: valor for chave, valor in agora.items() if valor != self._inicial.get(chave)}

    def salvar(self) -> bool:
        if not self.btn_salvar.isEnabled():
            return False
        try:
            if self.ctx.operador_id != self._operador_id:
                raise ErroNegocio("A sessão mudou. Abra a tela novamente.")
            exigir_acesso(self.ctx, "produtos")
            nome = self.nome.text().strip()
            if not nome:
                self.nome.setFocus()
                raise ErroNegocio("Digite o nome do produto.")
            preco = self._ler_dinheiro(self.preco, "Preço de venda")
            if preco <= 0:
                self._ir(self.preco)
                raise ErroNegocio("Informe o preço de venda.")
            custo = self._ler_dinheiro(self.custo, "Custo")
            gelada = self._ler_dinheiro(self.gelada, "Preço gelada")
            quantidade = self._ler_quantidade(self.quantidade, "Quantidade")
            minimo = self._ler_quantidade(self.minimo, "Estoque mínimo")
            self._sugerir_ncm()                                  # salvou com F2, sem sair do campo do nome
            ncm_mod.validar(self.ncm.text())
            if custo >= preco and self.mensagem.text() != AVISO_CUSTO:
                self.mensagem.setText(AVISO_CUSTO)              # avisa uma vez; salvar de novo confirma
                return False
            if self.produto is None:
                gravado = self.regra.cadastrar(
                    self._codigo, nome, preco, self.grupo.currentData(), custo_cent=custo, preco_gelada_cent=gelada,
                    ncm=self.ncm.text().strip(), estoque=quantidade, estoque_minimo=minimo, foto=self._foto)
                recado = f"Cadastrado: {gravado['nome']}, {fmt.fmt_brl(gravado['preco_cent'])}. Pode passar o próximo."
            else:
                mudancas = self._mudancas_simples()
                with self.ctx.banco.transacao():
                    gravado = self.regra.corrigir(self.produto["id"], mudancas) if mudancas else self.produto
                    if quantidade is not None:
                        EstoqueController(self.ctx.banco, self.ctx.operador_id).registrar_rapido(
                            self.produto["id"], "contagem", quantidade)
                recado = (f"Corrigido: {gravado['nome']}, {fmt.fmt_brl(gravado['preco_cent'])}. Pode passar o próximo."
                          if mudancas or quantidade is not None else "Nada mudou neste produto. Pode passar o próximo.")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        self.mudou = True
        self._anotar(gravado)
        self.limpar(recado)
        return True

    def _anotar(self, produto: dict) -> None:
        for i in range(self.feitos.count()):
            if self.feitos.item(i).data(Qt.ItemDataRole.UserRole) == produto["id"]:
                self.feitos.takeItem(i)
                break
        item = QListWidgetItem(f"{produto['nome']}\n{fmt.fmt_brl(produto['preco_cent'])}")
        item.setData(Qt.ItemDataRole.UserRole, produto["id"])
        self.feitos.insertItem(0, item)
        self.titulo_feitos.setText(f"Feitos agora ({self.feitos.count()})")

    # ------------------------------------------------------------ sair
    def abrir_completo(self):
        from src.ui_qt.cadastros import FormularioCadastro
        if self.produto is None:
            return
        produto_id = self.produto["id"]
        try:
            dialogo = FormularioCadastro(self.ctx, "produtos", produto_id, self)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return
        dialogo.exec()
        dialogo.deleteLater()
        self.mudou = True
        self.abrir_produto(produto_id)

    def reject(self):
        if self._pode_trocar():
            self._aberta = False
            super().reject()

    def closeEvent(self, evento):  # noqa: N802 - nome do Qt
        if self._aberta and not self._pode_trocar():
            evento.ignore()
            return
        self._aberta = False
        super().closeEvent(evento)
