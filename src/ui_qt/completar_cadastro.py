"""Completar o cadastro: o que está sem preço, sem custo, sem código de barras..., numa grade que se edita direto.

Funciona como planilha: digita, Enter grava a célula e desce. Com o cursor na coluna do código de barras dá para passar o
leitor produto por produto. Nada vai para o banco antes de Salvar; as regras são as do cadastro completo
(src/controllers/cadastro_agil.py).
"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemDelegate, QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLineEdit, QMessageBox, QPushButton,
    QTableWidgetItem, QVBoxLayout,
)

from src.controllers.cadastro_agil import CadastroAgil, preco_sugerido
from src.core import custo_lucro
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.database.conexao import normalizar
from src.fiscal import ncm as ncm_mod
from src.ui_qt import tema
from src.ui_qt.cadastros import LINHAS_NA_TELA, exigir_acesso
from src.ui_qt.grade import Grade
from src.ui_qt.tema import LinhaFluida, texto

COLUNAS = (("codigo", "Código"), ("nome", "Produto"), ("subgrupo", "Grupo"), ("custo_medio_cent", "Custo (R$)"),
           ("preco_cent", "Preço (R$)"), ("margem", "Margem"), ("cbarra", "Código de barras"), ("ncm", "NCM"),
           ("estoque_minimo", "Estoque mínimo"))
SO_LEITURA = frozenset({"codigo", "nome", "subgrupo", "margem"})
DE_CUSTO = frozenset({"custo_medio_cent", "margem"})
# A coluna em que cada filtro põe o cursor: é a que a pessoa vai preencher.
COLUNA_DO_FILTRO = {"sem_preco": "preco_cent", "abaixo_custo": "preco_cent", "margem_baixa": "preco_cent",
                    "sem_custo": "custo_medio_cent", "sem_codigo_barras": "cbarra", "sem_ncm": "ncm",
                    "sem_minimo": "estoque_minimo"}


class _Planilha(Grade):
    """Enter grava a célula e desce uma linha, como numa planilha."""

    def closeEditor(self, editor, dica):  # noqa: N802 - nome do Qt
        linha, coluna = self.currentRow(), self.currentColumn()
        super().closeEditor(editor, dica)
        if dica == QAbstractItemDelegate.EndEditHint.SubmitModelCache and linha + 1 < self.rowCount():
            self.setCurrentCell(linha + 1, coluna)


class JanelaCompletar(QDialog):
    def __init__(self, ctx, parent=None, filtro: str = ""):
        super().__init__(parent)
        exigir_acesso(ctx, "produtos")
        self.ctx, self._operador_id = ctx, ctx.operador_id
        self.regra = CadastroAgil(ctx.banco, ctx.operador_id)
        self.ve_custo = self.regra.ve_custo()
        self.colunas = [c for c in COLUNAS if self.ve_custo or c[0] not in DE_CUSTO]
        self.filtro = filtro
        self.mudou = False
        self.mudancas: dict[int, dict[str, str]] = {}       # produto -> {campo: o que foi digitado}
        self.erros: dict[int, str] = {}
        self._enchendo = False
        self.setWindowTitle("Completar o cadastro")
        self.resize(1040, 660)
        self._montar()
        self.recarregar()

    def _montar(self) -> None:
        geral = QVBoxLayout(self)
        geral.addWidget(texto("Completar o cadastro", "titulo"))
        geral.addWidget(texto("Escolha o que falta e digite direto na lista. Enter desce para o próximo produto. "
                              "Nada muda até clicar em Salvar.", "suave"))
        self.botoes: dict[str, QPushButton] = {}
        fileira = LinhaFluida(preencher=False)
        for chave, rotulo, ajuda in [("", "Todos", "Todos os produtos ativos")] + [
                (f.chave, f.rotulo, f.ajuda) for f, _ in self.regra.resumo([])]:
            botao = QPushButton(rotulo)
            botao.setCheckable(True)
            botao.setAutoDefault(False)
            botao.setObjectName("filtro_falta")
            botao.setToolTip(ajuda)
            botao.setProperty("rotulo", rotulo)
            botao.clicked.connect(lambda _=False, c=chave: self.filtrar(c))
            self.botoes[chave] = botao
            fileira.addWidget(botao)
        geral.addLayout(fileira)
        linha = QHBoxLayout()
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Buscar por nome, código ou grupo")
        self.busca.setAccessibleName("Buscar por nome, código ou grupo")
        self.busca.setClearButtonEnabled(True)
        self.busca.textChanged.connect(lambda _: self.mostrar())
        linha.addWidget(self.busca, 1)
        self.btn_ncm = QPushButton("Preencher NCM sugerido")
        self.btn_ncm.setAutoDefault(False)
        self.btn_ncm.setToolTip("Põe nas linhas vazias o NCM mais comum para o nome do produto. Confira com o contador.")
        self.btn_ncm.clicked.connect(self.sugerir_ncm)
        linha.addWidget(self.btn_ncm)
        self.margem = QLineEdit()
        self.margem.setPlaceholderText("Margem %")
        self.margem.setAccessibleName("Margem desejada em %")
        self.margem.setMaximumWidth(90)
        self.margem.returnPressed.connect(self.aplicar_margem)
        self.btn_margem = QPushButton("Calcular preço das linhas marcadas")
        self.btn_margem.setAutoDefault(False)
        self.btn_margem.setToolTip("Marque as linhas na lista: o preço sai do custo e da margem, arredondado para cima em "
                                   "10 centavos")
        self.btn_margem.clicked.connect(self.aplicar_margem)
        linha.addWidget(self.margem)
        linha.addWidget(self.btn_margem)
        geral.addLayout(linha)
        self.margem.setVisible(self.ve_custo)
        self.btn_margem.setVisible(self.ve_custo)

        self.grade = _Planilha(0, len(self.colunas))
        self.grade.setHorizontalHeaderLabels([rotulo for _, rotulo in self.colunas])
        self.grade.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectItems)
        self.grade.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.grade.setEditTriggers(QAbstractItemView.EditTrigger.AnyKeyPressed
                                   | QAbstractItemView.EditTrigger.DoubleClicked
                                   | QAbstractItemView.EditTrigger.EditKeyPressed)
        self.grade.setAlternatingRowColors(True)
        self.grade.verticalHeader().setVisible(False)
        cabecalho = self.grade.horizontalHeader()
        cabecalho.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        cabecalho.setSectionResizeMode(self._coluna("nome"), QHeaderView.ResizeMode.Stretch)
        self.grade.itemChanged.connect(self._celula_mudou)
        geral.addWidget(self.grade, 1)

        rodape = QHBoxLayout()
        self.mensagem = texto("", "aviso")
        rodape.addWidget(self.mensagem, 1)
        self.btn_desfazer = QPushButton("Desfazer tudo")
        self.btn_desfazer.setAutoDefault(False)
        self.btn_desfazer.clicked.connect(self.desfazer)
        rodape.addWidget(self.btn_desfazer)
        fechar = QPushButton("Fechar")
        fechar.setAutoDefault(False)
        fechar.clicked.connect(self.reject)
        rodape.addWidget(fechar)
        self.btn_salvar = QPushButton("Salvar")
        self.btn_salvar.setObjectName("primario")
        self.btn_salvar.setAutoDefault(False)
        self.btn_salvar.clicked.connect(self.salvar)
        rodape.addWidget(self.btn_salvar)
        geral.addLayout(rodape)
        QShortcut(QKeySequence("Ctrl+S"), self).activated.connect(self.salvar)
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self.busca.setFocus)

    def _coluna(self, campo: str) -> int:
        return next((i for i, (nome, _) in enumerate(self.colunas) if nome == campo), -1)

    # ------------------------------------------------------------ lista
    def recarregar(self) -> None:
        self.linhas = self.regra.linhas()
        self.por_id = {p["id"]: p for p in self.linhas}
        self._contar()
        self.mostrar()

    def _contar(self) -> None:
        contagem = {"": len(self.linhas), **{f.chave: n for f, n in self.regra.resumo(self.linhas)}}
        for chave, botao in self.botoes.items():
            botao.setText(f"{botao.property('rotulo')} ({contagem.get(chave, 0)})")
            botao.setEnabled(not chave or contagem.get(chave, 0) > 0 or chave == self.filtro)

    def filtrar(self, chave: str) -> None:
        self.filtro = chave
        self.mostrar()
        coluna = self._coluna(COLUNA_DO_FILTRO.get(chave, ""))
        if coluna >= 0 and self.grade.rowCount():
            self.grade.setCurrentCell(0, coluna)
            self.grade.setFocus()

    def _original(self, p: dict, campo: str) -> str:
        if campo == "preco_cent":
            return fmt.fmt_num(p["preco_cent"]) if p["preco_cent"] else ""
        if campo == "custo_medio_cent":
            return fmt.fmt_num(p["custo_cent"]) if p["custo_cent"] else ""
        if campo == "estoque_minimo":
            return fmt.fmt_qtd_curta(p["estoque_minimo"]) if p["estoque_minimo"] else ""
        if campo == "ncm":
            return ncm_mod.formatar(p["ncm"])
        if campo == "codigo":
            return p["codigo"].lstrip("0") or "0"
        return str(p.get(campo) or "")

    def mostrar(self) -> None:
        for chave, botao in self.botoes.items():
            botao.setChecked(chave == self.filtro)
        palavras = normalizar(self.busca.text()).split()
        visiveis = [p for p in self.linhas if not self.filtro or self.filtro in p["faltas"] or p["id"] in self.mudancas]
        if palavras:
            visiveis = [p for p in visiveis if all(
                palavra in normalizar(f"{p['nome']} {p['codigo']} {p['subgrupo']} {p['cbarra'] or ''}")
                for palavra in palavras)]
        total, visiveis = len(visiveis), visiveis[:LINHAS_NA_TELA]
        self._enchendo = True
        try:
            self.grade.setRowCount(len(visiveis))
            for i, p in enumerate(visiveis):
                self._por_linha(i, p)
        finally:
            self._enchendo = False
        self.mensagem.setText("" if total <= len(visiveis) else
                              f"Mostrando {len(visiveis)} de {total}: use a busca ou um dos filtros.")
        if not visiveis:
            self.mensagem.setText("Nada faltando aqui." if self.filtro and not palavras else "Nenhum produto encontrado.")
        self._situacao()

    def _por_linha(self, i: int, p: dict) -> None:
        mudou = self.mudancas.get(p["id"], {})
        for coluna, (campo, _) in enumerate(self.colunas):
            valor = mudou.get(campo, self._original(p, campo)) if campo != "margem" else self._margem(p)
            item = QTableWidgetItem(valor)
            item.setData(Qt.ItemDataRole.UserRole, p["id"])
            fixo = campo in SO_LEITURA or (campo == "custo_medio_cent" and p["composto"])
            if fixo:
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
            if campo == "custo_medio_cent" and p["composto"]:
                item.setToolTip("Feito de outros produtos: o custo vem da composição.")
            if campo in ("custo_medio_cent", "preco_cent", "margem", "estoque_minimo"):
                item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            self.grade.setItem(i, coluna, item)
            self._pintar(item, p["id"], campo)

    def _pintar(self, item, produto_id: int, campo: str) -> None:
        """Célula mudada fica com o fundo de seleção; a que não pôde ser gravada, com o de perigo e o motivo na dica."""
        if campo in self.mudancas.get(produto_id, {}):
            erro = self.erros.get(produto_id, "")
            item.setBackground(QBrush(QColor(tema.cor("fundo_perigo" if erro else "selecao"))))
            item.setForeground(QBrush(QColor(tema.cor("perigo" if erro else "texto_selecao"))))
            item.setToolTip(erro)
        else:
            item.setData(Qt.ItemDataRole.BackgroundRole, None)
            item.setData(Qt.ItemDataRole.ForegroundRole, None)

    def _centavos(self, p: dict, campo: str) -> int:
        digitado = self.mudancas.get(p["id"], {}).get(campo)
        if digitado is None:
            return (p["custo_cent"] if campo == "custo_medio_cent" else p["preco_cent"]) or 0
        try:
            return max(fmt.para_centavos(digitado), 0) if digitado.strip() else 0
        except ValueError:
            return 0

    def _margem(self, p: dict) -> str:
        custo, preco = self._centavos(p, "custo_medio_cent"), self._centavos(p, "preco_cent")
        return custo_lucro.margem_texto(preco, custo) if custo and preco else ""

    # ------------------------------------------------------------ editar
    def _celula_mudou(self, item) -> None:
        if self._enchendo:
            return
        campo = self.colunas[item.column()][0]
        p = self.por_id[item.data(Qt.ItemDataRole.UserRole)]
        self._anotar(p, campo, item.text().strip())
        self._refazer(item.row(), p)
        self._situacao()

    def _anotar(self, p: dict, campo: str, valor: str) -> None:
        if campo == "cbarra":
            valor = re.sub(r"\s", "", valor)
        mudou = self.mudancas.setdefault(p["id"], {})
        if valor == self._original(p, campo):
            mudou.pop(campo, None)
        else:
            mudou[campo] = valor
        self.erros.pop(p["id"], None)
        if not mudou:
            self.mudancas.pop(p["id"])

    def _refazer(self, linha: int, p: dict) -> None:
        self._enchendo = True
        try:
            for coluna, (campo, _) in enumerate(self.colunas):
                item = self.grade.item(linha, coluna)
                if campo == "margem":
                    item.setText(self._margem(p))
                self._pintar(item, p["id"], campo)
        finally:
            self._enchendo = False

    def _situacao(self) -> None:
        n = len(self.mudancas)
        self.btn_salvar.setText(f"Salvar {n} produto{'s' if n != 1 else ''}" if n else "Salvar")
        self.btn_salvar.setEnabled(n > 0)
        self.btn_desfazer.setEnabled(n > 0)

    def _na_tela(self) -> list[tuple[int, dict]]:
        return [(i, self.por_id[self.grade.item(i, 0).data(Qt.ItemDataRole.UserRole)]) for i in range(self.grade.rowCount())]

    def sugerir_ncm(self) -> int:
        n = 0
        for linha, p in self._na_tela():
            if self.mudancas.get(p["id"], {}).get("ncm", self._original(p, "ncm")):
                continue
            sugestao = ncm_mod.sugerir(p["nome"])
            if sugestao:
                self._anotar(p, "ncm", ncm_mod.formatar(sugestao[0]))
                self._por_nova(linha, p)
                n += 1
        self._situacao()
        self.mensagem.setText(f"{n} NCM sugerido(s) pelo nome. Confira antes de salvar; na dúvida, pergunte ao contador."
                              if n else "Nenhum produto da lista tem NCM conhecido pelo nome.")
        return n

    def _por_nova(self, linha: int, p: dict) -> None:
        self._enchendo = True
        try:
            self._por_linha(linha, p)
        finally:
            self._enchendo = False

    def aplicar_margem(self) -> int:
        bruto = self.margem.text().strip().rstrip("%").strip()
        if not bruto.isdigit() or not 0 < int(bruto) < 100:
            self.mensagem.setText("Digite a margem desejada: um número inteiro de 1 a 99.")
            self.margem.setFocus()
            return 0
        marcadas = {i.row() for i in self.grade.selectedIndexes()}
        n = sem_custo = 0
        for linha, p in self._na_tela():
            if linha not in marcadas:
                continue
            custo = self._centavos(p, "custo_medio_cent")
            if not custo:
                sem_custo += 1
                continue
            self._anotar(p, "preco_cent", fmt.fmt_num(preco_sugerido(custo, int(bruto))))
            self._por_nova(linha, p)
            n += 1
        self._situacao()
        if not marcadas:
            self.mensagem.setText("Marque na lista as linhas que vão receber o preço (Ctrl+A marca todas).")
        else:
            self.mensagem.setText(f"{n} preço(s) calculado(s). Confira antes de salvar."
                                  + (f" {sem_custo} sem custo ficaram de fora." if sem_custo else ""))
        return n

    def desfazer(self) -> None:
        self.mudancas.clear()
        self.erros.clear()
        self.mostrar()

    # ------------------------------------------------------------ gravar
    def salvar(self) -> bool:
        """Grava produto por produto: o que tem erro fica na tela, com o motivo, e não segura os outros."""
        if not self.mudancas:
            return True
        try:
            if self.ctx.operador_id != self._operador_id:
                raise ErroNegocio("A sessão mudou. Abra a tela novamente.")
            exigir_acesso(self.ctx, "produtos")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        feitos = 0
        self.erros.clear()
        for produto_id, valores in list(self.mudancas.items()):
            try:
                self.regra.corrigir(produto_id, valores)
            except ErroNegocio as erro:
                self.erros[produto_id] = str(erro)
                continue
            del self.mudancas[produto_id]
            feitos += 1
        self.mudou = self.mudou or feitos > 0
        self.recarregar()
        if self.erros:
            nome = self.por_id.get(next(iter(self.erros)), {}).get("nome", "")
            self.mensagem.setText(f"{feitos} salvo(s). Não deu em {len(self.erros)}: {nome}: {next(iter(self.erros.values()))}")
            return False
        self.mensagem.setText(f"{feitos} produto{'s' if feitos != 1 else ''} salvo{'s' if feitos != 1 else ''}.")
        return True

    def _pode_sair(self) -> bool:
        if not self.mudancas:
            return True
        pergunta = QMessageBox(QMessageBox.Icon.Question, "Alterações sem salvar",
                               f"{len(self.mudancas)} produto(s) com alteração que ainda não foi salva.", parent=self)
        salvar = pergunta.addButton("Salvar", QMessageBox.ButtonRole.AcceptRole)
        descartar = pergunta.addButton("Descartar", QMessageBox.ButtonRole.DestructiveRole)
        pergunta.addButton("Voltar", QMessageBox.ButtonRole.RejectRole)
        pergunta.exec()
        if pergunta.clickedButton() is salvar:
            return self.salvar()
        if pergunta.clickedButton() is descartar:
            self.mudancas.clear()
            return True
        return False

    def reject(self):
        if self._pode_sair():
            super().reject()

    def closeEvent(self, evento):  # noqa: N802 - nome do Qt
        if self._pode_sair():
            super().closeEvent(evento)
        else:
            evento.ignore()
