"""Configurações Qt pelos mesmos campos e validações do controlador.

JanelaConfiguracoes(ctx, parent) usa as APIs do ConfigController e os acessos
cfg_loja/cfg_configuracoes. Cada aba grava separadamente, apenas alterações.
Equipamentos, acessos e Telegram possuem janelas próprias.
"""
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
    QFileDialog, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QTabWidget, QVBoxLayout, QWidget,
)

from src.controllers.config_controller import CAMPOS_CONFIG, CAMPOS_LOJA
from src.controllers.integracoes_controller import IntegracoesController
from src.core import edicao
from src.core.erros import ErroNegocio, ErroPermissao
from src.core.identidade_visual import preview_logotipo
from src.sync import painel_envio, ponte
from src.ui_qt.tema import texto


CHAVES_LOJA = tuple(c[0] for c in CAMPOS_LOJA)
CHAVES_PREFERENCIAS = (
    "posicao_padrao", "tempo_inatividade_min", "pergunta_pessoas",
    "painel_mesas_fixo", "painel_mostra_garotas",
)
SECOES = ("loja", "preferencias", "parametros", "nuvem")
AVISO_NOVO_ID = ("Gerar um NOVO ID para este caixa?\n\nUse só se o token do caixa foi perdido ou revogado. O token atual é apagado, a "
                "central do fornecedor fica DESLIGADA neste caixa e o fornecedor precisa aprovar o ID novo e entregar um token "
                "novo. O ID antigo não volta a valer. A licença já gravada continua valendo.")
# Segredos nunca voltam para a tela: campo de senha, vazio mantém o gravado.
SEGREDOS = ("api_token", ponte.CHAVE_TOKEN)
MODULOS = {secao: "cfg_loja" if secao == "loja" else "cfg_configuracoes"
           for secao in SECOES}
CAMPOS = {
    "loja": tuple(CAMPOS_LOJA),
    "preferencias": tuple(c for c in CAMPOS_CONFIG if c[0] in CHAVES_PREFERENCIAS),
    "parametros": tuple(c for c in CAMPOS_CONFIG
                        if c[0] not in CHAVES_PREFERENCIAS and c[3] not in ("Nuvem", "Telegram")),
    "nuvem": tuple(c for c in CAMPOS_CONFIG if c[3] == "Nuvem"),
}


class _SinaisSenha(QObject):
    concluida = Signal(object, object)          # (senha gerada pela nuvem ou None, mensagem de erro ou None)


class _TrocaSenha(QRunnable):
    """A rede fora da thread da tela: recebe só cópias do endereço, do token e da senha."""

    def __init__(self, url, token, senha, sinais):
        super().__init__()
        self.url, self.token, self.senha, self.sinais = url, token, senha, sinais

    def run(self):
        try:
            gerada = painel_envio.trocar_senha_na_nuvem(self.url, self.token, self.senha)
        except ErroNegocio as erro:
            self.sinais.concluida.emit(None, str(erro))
        except Exception:
            self.sinais.concluida.emit(None, "Erro inesperado ao falar com a nuvem. A senha NÃO foi trocada.")
        else:
            self.sinais.concluida.emit(gerada, None)


class _SinaisTesteCentral(QObject):
    concluido = Signal(bool, str)


class _TesteCentral(QRunnable):
    """Teste real da ponte em thread, sem travar a interface e sem revelar tokens."""

    def __init__(self, caminho_banco, sinais):
        super().__init__()
        self.caminho_banco = caminho_banco
        self.sinais = sinais

    def run(self):
        from src.database.conexao import BancoDados
        banco = None
        try:
            banco = BancoDados(self.caminho_banco, semear=False)
            resultado = ponte.rodada(banco, forcar=True)
            if resultado is None:
                self.sinais.concluido.emit(False, "Central desligada. Habilite-a e salve a aba.")
            else:
                self.sinais.concluido.emit(resultado.sucesso, resultado.erro or "Contato com a central confirmado.")
        except Exception:
            self.sinais.concluido.emit(False, "Teste não concluído. Confira a conexão e o registro de erros.")
        finally:
            if banco is not None:
                banco.fechar()


# Nomes dos cartões: o controlador guarda o grupo sem acento em alguns casos.
GRUPOS = {"Impressao": "Impressão", "Caixa": "Caixa e autorizações", "Módulos": "Módulos da loja"}


class JanelaConfiguracoes(QDialog):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._trocando_senha = False
        self._sinais_senha = _SinaisSenha()
        self._sinais_teste = _SinaisTesteCentral()
        self._sinais_teste.concluido.connect(self._teste_central_concluido)
        self._teste_central_ativo = False
        self._sinais_senha.concluida.connect(self._senha_trocada)
        permissoes = self._permissoes()
        if not any(permissoes.values()):
            raise ErroPermissao("Seu acesso não permite as configurações gerais.")
        self.campos = {secao: {} for secao in SECOES}
        self._originais = {secao: {} for secao in SECOES}
        self.setWindowTitle("Configurações da loja")
        self.resize(900, 700)
        layout = QVBoxLayout(self)
        cabecalho = QHBoxLayout()
        cabecalho.addWidget(texto("Configurações da loja", "titulo"), 1)
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Buscar uma opção nesta aba")
        self.busca.setAccessibleName("Buscar uma opção nesta aba")
        self.busca.setClearButtonEnabled(True)
        self.busca.textChanged.connect(self._filtrar)
        cabecalho.addWidget(self.busca, 1)
        layout.addLayout(cabecalho)
        layout.addWidget(texto("Salve as alterações de cada aba e reabra o caixa para aplicá-las.", "suave"))
        self.abas = QTabWidget()
        # O que a loja não usa não aparece: o que a edição não tem e, com as mesas desligadas, as opções das mesas.
        fora_da_edicao = edicao.ocultas_agora(ctx.banco)
        # Quem ligar as mesas nesta tela só vê as opções delas ao abrir a tela de novo: `salvar` avisa.
        self._mesas_escondidas = (not ctx.banco.cfg_bool("usar_mesas", True)
                                  and bool(edicao.CHAVES_MESAS - edicao.atual().fora_das_configuracoes()))
        vazias = []
        for secao, titulo in (("loja", "Identificação e contatos"),
                              ("preferencias", "Preferências de venda/caixa"),
                              ("parametros", "Parâmetros e módulos"),
                              ("nuvem", "Conexão com a nuvem")):
            pagina = QWidget()
            coluna = QVBoxLayout(pagina)
            coluna.setSpacing(10)
            cartoes = {}
            campos = [c for c in CAMPOS[secao] if c[0] not in fora_da_edicao]   # adega: sem mesas, garotas...
            if not campos:
                vazias.append(secao)
            if secao == "parametros":                 # os módulos primeiro: é por eles que a instalação começa
                campos.sort(key=lambda c: c[3] != "Módulos")
            for campo in campos:
                chave, rotulo, tipo = campo[:3]
                grupo = GRUPOS.get(campo[3], campo[3]) if len(campo) > 3 else titulo
                if tipo == "sn":
                    editor = QCheckBox()
                elif tipo == "escolha":
                    editor = QComboBox()
                    for valor, descricao in campo[4]:
                        editor.addItem(descricao, valor)
                else:
                    # Texto também para inteiros: validação e limites são do controller.
                    editor = QLineEdit()
                    if chave in SEGREDOS:
                        editor.setEchoMode(QLineEdit.EchoMode.Password)
                        editor.setPlaceholderText("Vazio mantém o token atual")
                    elif tipo == "segredo":                    # senha do certificado, tokens: não aparecem na tela
                        editor.setEchoMode(QLineEdit.EchoMode.Password)
                editor.setAccessibleName(rotulo)
                self.campos[secao][chave] = editor
                corpo = self._cartao(coluna, cartoes, grupo)
                self._linha(corpo, f"{rotulo} {grupo}".lower(), rotulo, editor, tipo)
                if chave == "logotipo":
                    editor.setReadOnly(True)
                    self.btn_logo = QPushButton("Selecionar logotipo…")
                    self.btn_remover_logo = QPushButton("Remover / restaurar padrão")
                    self.btn_logo.clicked.connect(self._selecionar_logotipo)
                    self.btn_remover_logo.clicked.connect(
                        lambda: self.campos["loja"]["logotipo"].clear())
                    botoes_logo = QHBoxLayout()
                    botoes_logo.addWidget(self.btn_logo)
                    botoes_logo.addWidget(self.btn_remover_logo)
                    corpo.addLayout(botoes_logo)
                    self.preview_logo = QLabel()
                    corpo.addWidget(self.preview_logo)
                    editor.textChanged.connect(self._preview_logotipo)
            if secao == "parametros":
                self.btn_integracoes = QPushButton("Pendências das integrações…")
                self.btn_integracoes.clicked.connect(self.mostrar_integracoes)
                self._cartao(coluna, cartoes, "Integrações").addWidget(self.btn_integracoes)
            if secao == "nuvem":
                acoes = self._cartao(coluna, cartoes, "Tokens e central do fornecedor")
                self.apagar_token = QCheckBox("Apagar o token salvo ao salvar esta aba")
                acoes.addWidget(self.apagar_token)
                self.apagar_token_caixa = QCheckBox("Apagar o token do caixa (central do fornecedor) ao salvar esta aba")
                acoes.addWidget(self.apagar_token_caixa)
                self.btn_copiar_caixa = QPushButton("Copiar o ID deste caixa")
                self.btn_copiar_caixa.setToolTip("Passe este ID ao fornecedor; ele devolve o token do caixa.")
                self.btn_copiar_caixa.clicked.connect(self.copiar_id_caixa)
                self.btn_situacao_central = QPushButton("Situação da central do fornecedor…")
                self.btn_testar_central = QPushButton("Testar conexão agora")
                self.btn_testar_central.clicked.connect(self.testar_central_agora)
                self.btn_situacao_central.clicked.connect(self.mostrar_situacao_central)
                self.btn_novo_caixa = QPushButton("Gerar novo ID do caixa…")
                self.btn_novo_caixa.setToolTip("Token perdido ou revogado: apaga o token, desliga a central e exige nova aprovação.")
                self.btn_novo_caixa.clicked.connect(self.gerar_novo_id_caixa)
                grade = QGridLayout()                 # dois por linha: quatro lado a lado não cabem em tela pequena
                for indice, botao in enumerate((self.btn_copiar_caixa, self.btn_testar_central,
                                                self.btn_situacao_central, self.btn_novo_caixa)):
                    grade.addWidget(botao, indice // 2, indice % 2)
                acoes.addLayout(grade)
                dono = self._cartao(coluna, cartoes, "Painel do dono e cardápio")
                self.btn_senha_painel = QPushButton("Trocar a senha do painel do dono…")
                self.btn_senha_painel.setToolTip(
                    "Muda a senha que o dono usa no celular (painel da nuvem). Usa o endereço e o token já salvos.")
                self.btn_senha_painel.clicked.connect(self.trocar_senha_painel)
                dono.addWidget(self.btn_senha_painel)
                self.btn_cardapio_qr = QPushButton("QR do cardápio das mesas…")
                self.btn_cardapio_qr.setToolTip(
                    "Gera a folha A4 com um QR por mesa, apontando para o cardápio na nuvem.")
                self.btn_cardapio_qr.clicked.connect(self.abrir_cardapio_qr)
                dono.addWidget(self.btn_cardapio_qr)
                porteiro = ("" if "porteiro" in edicao.atual().menu_oculto else
                            "Para enviar comandas abertas ao porteiro, habilite o porteiro e defina o PIN. ")
                dono.addWidget(texto(
                    "Para enviar vendas, caixa e estoque, habilite também o Painel do dono. " + porteiro +
                    "O envio automático funciona com o PDV aberto. Sem internet, as vendas aguardam nova tentativa; "
                    "o prazo depende da conexão e da disponibilidade da nuvem.", "suave"))
            coluna.addStretch()
            rolagem = QScrollArea()
            rolagem.setWidgetResizable(True)
            # Só rolagem vertical: os textos quebram linha, então nenhum campo fica fora da janela.
            rolagem.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            rolagem.setWidget(pagina)
            self.abas.addTab(rolagem, titulo)
        layout.addWidget(self.abas)
        self.mensagem = texto("", "aviso")
        layout.addWidget(self.mensagem)
        barra = QHBoxLayout()
        self.btn_salvar = QPushButton("Salvar esta aba")
        self.btn_salvar.setObjectName("primario")
        self.btn_recarregar = QPushButton("Descartar alterações desta aba")
        self.btn_salvar.clicked.connect(self.salvar)
        self.btn_recarregar.clicked.connect(self.recarregar)
        fechar = QPushButton("Fechar")
        fechar.clicked.connect(self.close)
        barra.addWidget(self.btn_salvar)
        barra.addWidget(self.btn_recarregar)
        barra.addStretch(1)
        barra.addWidget(fechar)
        layout.addLayout(barra)
        self._aplicar_permissoes(permissoes)
        for secao in SECOES:
            if permissoes[secao]:
                self._carregar(secao)
        for secao in vazias:                        # aba sem nenhuma opção para esta loja não aparece
            self.abas.setTabVisible(SECOES.index(secao), False)
        self.abas.setCurrentIndex(next((i for i, s in enumerate(SECOES) if permissoes[s] and s not in vazias),
                                       next(i for i, s in enumerate(SECOES) if permissoes[s])))
        self.abas.currentChanged.connect(self._trocar_aba)
        self.abas.currentChanged.connect(self._filtrar)

    @staticmethod
    def _cartao(coluna, cartoes, grupo):
        """Um cartão por assunto; devolve o layout onde entram as linhas."""
        if grupo not in cartoes:
            quadro = QFrame()
            quadro.setObjectName("cartao")
            corpo = QVBoxLayout(quadro)
            corpo.setSpacing(8)
            corpo.addWidget(texto(grupo, "secao"))
            coluna.addWidget(quadro)
            cartoes[grupo] = corpo
        return cartoes[grupo]

    @staticmethod
    def _linha(corpo, busca, rotulo, editor, tipo):
        """Sim/não: caixa e texto na mesma linha. Demais: texto em cima e campo embaixo, na largura toda."""
        linha = QWidget()
        linha.setObjectName("linha")
        linha.setProperty("busca", busca)
        descricao = QLabel(rotulo)
        descricao.setWordWrap(True)
        descricao.setBuddy(editor)
        if tipo == "sn":
            arranjo = QHBoxLayout(linha)
            arranjo.addWidget(editor, 0, Qt.AlignmentFlag.AlignTop)
            arranjo.addWidget(descricao, 1)
        else:
            arranjo = QVBoxLayout(linha)
            arranjo.setSpacing(3)
            arranjo.addWidget(descricao)
            arranjo.addWidget(editor)
        arranjo.setContentsMargins(0, 0, 0, 0)
        corpo.addWidget(linha)
        return linha

    def _filtrar(self, *_):
        """Mostra só as opções da aba atual que contêm o texto buscado; cartão sem opção visível some junto."""
        termo = self.busca.text().strip().lower()
        pagina = self.abas.currentWidget().widget()
        for cartao in pagina.findChildren(QFrame, "cartao"):
            linhas = cartao.findChildren(QWidget, "linha")
            alguma = False
            for linha in linhas:
                mostrar = termo in (linha.property("busca") or "")
                linha.setVisible(mostrar)
                alguma = alguma or mostrar
            cartao.setVisible(alguma or not termo)

    def _permissoes(self):
        if self.ctx.operador is None:
            raise ErroPermissao("Entre novamente para acessar as configurações.")
        cadastro = self.ctx.cadastros.obter("operadores", self.ctx.operador_id)
        if cadastro is None or not cadastro["ativo"]:
            raise ErroPermissao("Operador inativo. Encerre a sessão.")
        operador = self.ctx.acesso.operador(self.ctx.operador_id)
        permissoes = {}
        for secao, modulo in MODULOS.items():
            try:
                self.ctx.acesso.exigir(operador, modulo)
            except ErroPermissao:
                permissoes[secao] = False
            else:
                permissoes[secao] = True
        return permissoes

    def _aplicar_permissoes(self, permissoes):
        for secao in SECOES:
            for editor in self.campos[secao].values():
                editor.setEnabled(permissoes[secao])
                if not permissoes[secao]:
                    self._definir(editor, None)
            if not permissoes[secao]:
                self._originais[secao] = {}
        self.btn_salvar.setEnabled(permissoes[SECOES[self.abas.currentIndex()]])
        self.apagar_token.setEnabled(permissoes["nuvem"])
        self.apagar_token_caixa.setEnabled(permissoes["nuvem"])
        self.btn_copiar_caixa.setEnabled(permissoes["nuvem"])
        self.btn_situacao_central.setEnabled(permissoes["nuvem"])
        self.btn_testar_central.setEnabled(permissoes["nuvem"] and not self._teste_central_ativo)
        self.btn_novo_caixa.setEnabled(permissoes["nuvem"])
        self.btn_integracoes.setEnabled(permissoes["parametros"])
        self.btn_senha_painel.setEnabled(permissoes["nuvem"] and not self._trocando_senha)
        self.btn_logo.setEnabled(permissoes["loja"])
        self.btn_remover_logo.setEnabled(permissoes["loja"])
        if not permissoes["nuvem"]:
            self.apagar_token.setChecked(False)
            self.apagar_token_caixa.setChecked(False)

    def _autorizar(self, secao):
        try:
            permissoes = self._permissoes()
        except ErroPermissao:
            self._aplicar_permissoes(dict.fromkeys(SECOES, False))
            raise
        self._aplicar_permissoes(permissoes)
        if not permissoes[secao]:
            raise ErroPermissao("Seu acesso não permite esta aba de configurações.")
        if not self._originais[secao]:
            self._carregar(secao)

    def showEvent(self, evento):
        super().showEvent(evento)
        self._trocar_aba(self.abas.currentIndex())

    @staticmethod
    def _definir(editor, valor):
        if isinstance(editor, QCheckBox):
            editor.setChecked(str(valor).strip().upper() in ("S", "1", "SIM", "TRUE"))
        elif isinstance(editor, QComboBox):
            editor.setCurrentIndex(editor.findData(valor))
        else:
            editor.setText("" if valor is None else str(valor))

    def _valores(self, secao):
        valores = {}
        for chave, editor in self.campos[secao].items():      # só os campos que esta edição mostra
            if isinstance(editor, QCheckBox):
                valor = "S" if editor.isChecked() else "N"
            elif isinstance(editor, QComboBox):
                valor = editor.currentData()
            else:
                valor = editor.text()
            valores[chave] = valor
        return valores

    def _selecionar_logotipo(self):
        try:
            self._autorizar("loja")
            caminho, _ = QFileDialog.getOpenFileName(
                self, "Logotipo da adega", "", "Imagens (*.png *.jpg *.jpeg *.bmp)")
            if not caminho:
                return
            if preview_logotipo(caminho) is None:
                raise ErroNegocio("Escolha uma imagem PNG, JPG/JPEG ou BMP válida, de até 5 MiB e 16 milhões de pixels.")
            self.campos["loja"]["logotipo"].setText(caminho)
            self.mensagem.setText("Preview atualizado. Salve esta aba para aplicar o logotipo.")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def _preview_logotipo(self):
        dados = preview_logotipo(self.campos["loja"]["logotipo"].text())
        if dados:
            imagem = QPixmap()
            imagem.loadFromData(dados, "PNG")
            self.preview_logo.setPixmap(imagem)
        else:
            self.preview_logo.setText("Sem logotipo — identidade padrão")

    def _carregar(self, secao):
        carregar = self.ctx.config.loja if secao == "loja" else self.ctx.config.todas
        dados = carregar()
        for chave, editor in self.campos[secao].items():
            self._definir(editor, "" if chave in SEGREDOS else dados.get(chave))
        if secao == "nuvem":
            self.apagar_token.setChecked(False)
            self.apagar_token_caixa.setChecked(False)
        # O retorno de todas() inclui segredos: nunca o conservamos na janela.
        self._originais[secao] = self._valores(secao)

    def _trocar_aba(self, _indice):
        try:
            self._autorizar(SECOES[self.abas.currentIndex()])
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
        else:
            self.mensagem.clear()

    def recarregar(self):
        secao = SECOES[self.abas.currentIndex()]
        try:
            self._autorizar(secao)
            self._carregar(secao)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        self.mensagem.setText("Aba recarregada; alterações não salvas foram descartadas.")
        return True

    def salvar(self):
        secao = SECOES[self.abas.currentIndex()]
        try:
            self._autorizar(secao)
            alterados = {k: v for k, v in self._valores(secao).items()
                         if v != self._originais[secao].get(k)}
            if secao == "nuvem" and self.apagar_token.isChecked():
                alterados["api_token"] = ""
            if secao == "nuvem" and self.apagar_token_caixa.isChecked():
                alterados[ponte.CHAVE_TOKEN] = ""
            if not alterados:
                self.mensagem.setText("Nenhuma alteração nesta aba.")
                return True
            salvar = self.ctx.config.salvar_loja if secao == "loja" else self.ctx.config.salvar_config
            salvar(alterados)
            if "tema_visual" in alterados:
                from src.ui_qt import tema
                tema.aplicar(QApplication.instance(), self.ctx.banco.cfg("tema_visual"))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        # Normalizações são relidas do controller, não reproduzidas pela interface.
        if secao == "nuvem":
            for chave in SEGREDOS:
                self.campos["nuvem"][chave].clear()
            self.apagar_token.setChecked(False)
            self.apagar_token_caixa.setChecked(False)
        self._originais[secao] = self._valores(secao)
        try:
            self._carregar(secao)
        except ErroNegocio:
            self.mensagem.setText("Aba salva, mas não foi possível reler os valores. Recarregue a aba.")
            return True
        self.mensagem.setText("Configurações desta aba salvas.")
        if alterados.get("usar_mesas") == "S" and self._mesas_escondidas:
            self.mensagem.setText("Mesas ligadas. Feche e abra as Configurações para ajustar o número de mesas e "
                                  "comandas, o serviço e o limite da comanda.")
        return True

    def mostrar_integracoes(self):
        try:
            self._autorizar("parametros")
            resumo = IntegracoesController(self.ctx.banco).resumo()
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        QMessageBox.information(self, "Integrações — configuração salva", resumo)
        return True

    # ------------------------------------------------ central do fornecedor
    def copiar_id_caixa(self):
        """Copia o ID do caixa (o do campo, se for um UUID válido; senão o salvo, criado se faltar)."""
        try:
            self._autorizar("nuvem")
            editor = self.campos["nuvem"][ponte.CHAVE_CAIXA_ID]
            caixa_id = ponte.uuid_valido(editor.text()) or ponte.garantir_caixa_id(self.ctx.banco)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return None
        if not editor.text().strip():
            editor.setText(caixa_id)
            self._originais["nuvem"][ponte.CHAVE_CAIXA_ID] = caixa_id
        QApplication.clipboard().setText(caixa_id)
        self.mensagem.setText(f"ID do caixa copiado: {caixa_id}. Passe ao fornecedor e informe o token do caixa que ele "
                              "devolver (não é o token da API).")
        return caixa_id

    def gerar_novo_id_caixa(self):
        """Novo provisionamento: novo UUID, token apagado e central desligada (a aba é relida do banco)."""
        try:
            self._autorizar("nuvem")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return None
        resposta = QMessageBox.question(self, "Central do fornecedor", AVISO_NOVO_ID,
                                        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                        QMessageBox.StandardButton.No)
        if resposta != QMessageBox.StandardButton.Yes:
            return None
        try:
            novo = ponte.novo_caixa(self.ctx.banco)
            self._carregar("nuvem")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return None
        QApplication.clipboard().setText(novo)
        self.mensagem.setText(f"Novo ID do caixa (copiado): {novo}. Central desligada até o fornecedor aprovar e entregar "
                              "o token novo; outras alterações não salvas desta aba foram descartadas.")
        return novo

    def testar_central_agora(self):
        """Força uma rodada do próprio PDV, ignorando o recuo após falhas."""
        try:
            self._autorizar("nuvem")
            if self._teste_central_ativo:
                return
            if not ponte.ativa(self.ctx.banco):
                self.mensagem.setText("Habilite a central e salve as configurações primeiro.")
                return
            ponte.validar_configuracao(self.ctx.banco)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return
        self._teste_central_ativo = True
        self.btn_testar_central.setEnabled(False)
        self.mensagem.setText("Testando a central agora (sem esperar a próxima tentativa automática)…")
        QThreadPool.globalInstance().start(_TesteCentral(self.ctx.banco.caminho, self._sinais_teste))

    def _teste_central_concluido(self, sucesso, mensagem):
        self._teste_central_ativo = False
        try:
            self._autorizar("nuvem")
        except ErroNegocio:
            return
        self.btn_testar_central.setEnabled(True)
        self.mensagem.setText(("Central: " + mensagem) if sucesso else ("Falha na central: " + mensagem))
        QMessageBox.information(self, "Teste da central do fornecedor", ponte.resumo(self.ctx.banco))

    def mostrar_situacao_central(self):
        try:
            self._autorizar("nuvem")
            resumo = ponte.resumo(self.ctx.banco)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        QMessageBox.information(self, "Central do fornecedor", resumo)
        return True

    def abrir_cardapio_qr(self):
        try:
            self._autorizar("nuvem")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        from src.ui_qt.cardapio_qr import JanelaCardapioQr
        JanelaCardapioQr(self.ctx.banco, self).exec()
        return True

    # ------------------------------------------------ senha do painel do dono
    def trocar_senha_painel(self):
        """O dono troca a senha do painel do celular pelo próprio PDV, sem depender do fornecedor. Endereço e token são os
        SALVOS (por isso exige a aba salva) e a rede roda em outra thread. Em branco, a nuvem gera a senha e ela aparece uma vez."""
        if self._trocando_senha:
            return False
        try:
            self._autorizar("nuvem")
            if (self._valores("nuvem") != self._originais["nuvem"] or self.apagar_token.isChecked()
                    or self.apagar_token_caixa.isChecked()):
                raise ErroNegocio("Salve as alterações desta aba antes de trocar a senha do painel: o endereço e o token "
                                  "usados são os que estão salvos.")
            url, token = self.ctx.banco.cfg("api_url").strip(), self.ctx.banco.cfg("api_token").strip()
            if not url or not token:
                raise ErroNegocio("Preencha o endereço da nuvem e o token da API e salve a aba antes de trocar a senha do painel.")
            nova = self._pedir_senha_nova()
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        if nova is None:
            return False
        self._trocando_senha = True
        self.btn_senha_painel.setEnabled(False)
        self.mensagem.setText("Trocando a senha na nuvem… isto pode levar alguns segundos.")
        QThreadPool.globalInstance().start(_TrocaSenha(url, token, nova or None, self._sinais_senha))
        return True

    def _pedir_senha_nova(self):
        """None = cancelou; "" = pediu para a nuvem gerar; senão a senha escolhida, já conferida."""
        senha, aceito = QInputDialog.getText(
            self, "Senha do painel do dono",
            f"Senha nova do painel (mínimo {painel_envio.SENHA_MINIMA} caracteres).\n"
            "Deixe em branco para a nuvem gerar uma:", QLineEdit.EchoMode.Password)
        if not aceito:
            return None
        senha = senha.strip()
        if not senha:
            return ""
        painel_envio.validar_senha(senha)
        repetida, aceito = QInputDialog.getText(
            self, "Senha do painel do dono", "Digite a senha nova de novo:", QLineEdit.EchoMode.Password)
        if not aceito:
            return None
        if repetida.strip() != senha:
            raise ErroNegocio("As senhas não conferem.")
        return senha

    @Slot(object, object)
    def _senha_trocada(self, gerada, erro):
        self._trocando_senha = False
        try:
            self._aplicar_permissoes(self._permissoes())
        except ErroNegocio:
            self._aplicar_permissoes(dict.fromkeys(SECOES, False))
        if erro is not None:
            self.mensagem.setText(erro)
            return
        painel_envio.registrar_troca_de_senha(self.ctx.banco, bool(gerada), self.ctx.operador_id)
        aviso = "O celular do dono precisa entrar de novo com a senha nova."
        if gerada:
            self.mensagem.setText("Senha do painel trocada (a nova aparece uma única vez).")
            QMessageBox.information(
                self, "Senha do painel do dono",
                f"Senha do painel trocada.\n\nA senha nova é:\n\n        {gerada}\n\nAnote agora: ela não aparece de novo. {aviso}")
        else:
            self.mensagem.setText(f"Senha do painel trocada. {aviso}")

    def reject(self):
        if self._trocando_senha:                 # a resposta da nuvem ainda vai chegar: não fecha antes de mostrá-la
            self.mensagem.setText("Aguarde a nuvem responder antes de fechar.")
            return
        super().reject()

    def closeEvent(self, evento):
        if self._trocando_senha:
            self.mensagem.setText("Aguarde a nuvem responder antes de fechar.")
            evento.ignore()
            return
        for chave in SEGREDOS:
            self.campos["nuvem"][chave].clear()
        super().closeEvent(evento)


class JanelaCadastroLoja(JanelaConfiguracoes):
    """Convite do primeiro uso; fechar adia para a próxima entrada."""

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self._autorizar("loja")
        self.setWindowTitle("Cadastro inicial da casa")
        for indice in range(1, self.abas.count()):
            self.abas.setTabVisible(indice, False)
        self.abas.setCurrentIndex(0)
        self.btn_salvar.setText("Cadastrar a casa")
        self.mensagem.setText(
            "Informe o nome que sairá nos comprovantes. Fechar adia o cadastro para a próxima entrada.")

    def salvar(self):
        try:
            self._autorizar("loja")
            self.ctx.config.cadastrar_loja(self._valores("loja"))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        self.accept()
        return True
