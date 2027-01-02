"""Configurações da loja, por assunto: menu à esquerda, opções do assunto à direita e uma busca que olha tudo.

JanelaConfiguracoes(ctx, parent) usa os campos, as validações e os acessos do ConfigController (cfg_loja para os dados da loja,
cfg_configuracoes para o resto). Onde cada opção aparece, o nome curto e a explicação estão em `src/core/assuntos_config.py`.
Um botão só salva o que mudou, em qualquer assunto. Equipamentos, acessos e Telegram têm janelas próprias.
"""
from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, Signal, Slot
from PySide6.QtGui import QColor, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QFileDialog, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from src.controllers.config_controller import CAMPOS_CONFIG, CAMPOS_LOJA
from src.controllers.integracoes_controller import IntegracoesController
from src.core import assuntos_config as assuntos
from src.core import edicao, visual_da_casa
from src.core.erros import ErroNegocio, ErroPermissao
from src.core.identidade_visual import analisar, preparar_para_tela, preview_logotipo
from src.database.conexao import normalizar
from src.sync import painel_envio, ponte
from src.ui_qt import tema
from src.ui_qt.amostra_visual import AmostraVisual, bolinha, cores_da_escolha
from src.ui_qt.tema import texto


CHAVES_LOJA = tuple(c[0] for c in CAMPOS_LOJA)
SECOES = ("loja", "config")                 # quem guarda e quem autoriza cada campo
AVISO_NOVO_ID = ("Gerar um NOVO ID para este caixa?\n\nUse só se o token do caixa foi perdido ou revogado. O token atual é apagado, a "
                "central do fornecedor fica DESLIGADA neste caixa e o fornecedor precisa aprovar o ID novo e entregar um token "
                "novo. O ID antigo não volta a valer. A licença já gravada continua valendo.")
# Segredos nunca voltam para a tela: campo de senha, vazio mantém o gravado.
SEGREDOS = ("api_token", ponte.CHAVE_TOKEN)
MODULOS = {"loja": "cfg_loja", "config": "cfg_configuracoes"}
CHAVES_VISUAIS = {visual_da_casa.CHAVE, "tema_visual", "logotipo", "caixa_papel_de_parede"}      # valem na hora, sem reabrir nada
CAMPOS = {"loja": tuple(CAMPOS_LOJA), "config": tuple(c for c in CAMPOS_CONFIG if c[3] != "Telegram")}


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


class _Nome(QLabel):
    """O nome da opção. Na de ligar e desligar, clicar no nome vale como clicar na caixinha."""

    def __init__(self, titulo, editor):
        super().__init__(titulo)
        self.setObjectName("opcao")
        self.setWordWrap(True)
        self.setBuddy(editor)
        self._editor = editor if isinstance(editor, QCheckBox) else None

    def mouseReleaseEvent(self, evento):
        if self._editor is not None and self._editor.isEnabled() and evento.button() == Qt.MouseButton.LeftButton:
            self._editor.toggle()
        super().mouseReleaseEvent(evento)


class _Cartao:
    def __init__(self, dados, quadro, corpo):
        self.dados, self.quadro, self.corpo, self.linhas = dados, quadro, corpo, []


class _Pagina:
    """Um assunto na tela: o título, os cartões e o botão das opções avançadas."""

    def __init__(self, assunto):
        self.assunto, self.cartoes, self.aberta = assunto, [], False
        self.bloco = QWidget()
        self.bloco.setObjectName("assunto")
        self.coluna = QVBoxLayout(self.bloco)
        self.coluna.setContentsMargins(0, 0, 0, 0)
        self.coluna.setSpacing(10)
        self.coluna.addWidget(texto(assunto.titulo, "titulo"))
        self.coluna.addWidget(texto(assunto.resumo, "suave"))
        self.item = None                    # a linha dele no menu
        self.btn_avancado = None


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
        self._permitidas = dict.fromkeys(SECOES, False)
        self._carregando = False
        self.assunto = None
        self.amostra = None                         # o caixa em miniatura (Aparência)
        self._logo_escolhida = (None, None)         # (arquivo, logo analisada) de uma imagem ainda não salva
        self.setWindowTitle("Configurações da loja")
        self.resize(1000, 720)
        layout = QVBoxLayout(self)
        cabecalho = QHBoxLayout()
        cabecalho.addWidget(texto("Configurações da loja", "titulo_painel"), 1)
        self.busca = QLineEdit()
        self.busca.setPlaceholderText("Procurar em todas as opções  (Ctrl+F)")
        self.busca.setAccessibleName("Procurar em todas as opções")
        self.busca.setClearButtonEnabled(True)
        self.busca.textChanged.connect(self._filtrar)
        cabecalho.addWidget(self.busca, 1)
        layout.addLayout(cabecalho)
        QShortcut(QKeySequence("Ctrl+F"), self).activated.connect(self.busca.setFocus)
        meio = QHBoxLayout()
        meio.setSpacing(14)
        self.lista = QListWidget()
        self.lista.setObjectName("assuntos")
        self.lista.setAccessibleName("Assuntos")
        self.lista.setFixedWidth(232)
        self.lista.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        meio.addWidget(self.lista)
        pagina = QWidget()
        coluna = QVBoxLayout(pagina)
        coluna.setContentsMargins(2, 2, 8, 2)
        coluna.setSpacing(18)
        self.nada = texto("", "suave")
        self.nada.setVisible(False)
        coluna.addWidget(self.nada)
        self._montar(coluna)
        coluna.addStretch()
        self.rolagem = QScrollArea()
        self.rolagem.setWidgetResizable(True)
        # Só rolagem vertical: os textos quebram linha, então nenhum campo fica fora da janela.
        self.rolagem.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.rolagem.setWidget(pagina)
        meio.addWidget(self.rolagem, 1)
        layout.addLayout(meio, 1)
        self.mensagem = texto("", "aviso")
        layout.addWidget(self.mensagem)
        barra = QHBoxLayout()
        self.btn_salvar = QPushButton("Salvar")
        self.btn_salvar.setObjectName("primario")
        self.btn_salvar.setMinimumWidth(170)
        self.btn_recarregar = QPushButton("Descartar alterações")
        self.btn_salvar.clicked.connect(self.salvar)
        self.btn_recarregar.clicked.connect(self.recarregar)
        self.btn_fechar = QPushButton("Fechar")
        self.btn_fechar.clicked.connect(self._fechar_botao)
        self._avisou_ao_fechar = False
        barra.addWidget(self.btn_salvar)
        barra.addWidget(self.btn_recarregar)
        barra.addStretch(1)
        barra.addWidget(self.btn_fechar)
        layout.addLayout(barra)
        for botao in (self.btn_salvar, self.btn_recarregar, self.btn_fechar):
            botao.setAutoDefault(False)             # Enter na busca ou num campo não pode salvar sozinho
        self._aplicar_permissoes(permissoes)
        for secao in SECOES:
            if permissoes[secao]:
                self._carregar(secao)
        self.lista.currentItemChanged.connect(self._escolher)
        self.abrir_assunto(next(c for c, p in self._paginas.items() if not p.item.isHidden()))

    # ---------------------------------------------------------------- montagem
    def _montar(self, coluna):
        # O que a loja não usa não aparece: o que a edição não tem e, com as mesas desligadas, as opções das mesas.
        fora = edicao.ocultas_agora(self.ctx.banco)
        # Quem ligar as mesas nesta tela só vê as opções delas ao abrir a tela de novo: `salvar` avisa.
        self._mesas_escondidas = (not self.ctx.banco.cfg_bool("usar_mesas", True)
                                  and bool(edicao.CHAVES_MESAS - edicao.atual().fora_das_configuracoes()))
        campos = {c[0]: (secao, c) for secao in SECOES for c in CAMPOS[secao] if c[0] not in fora}
        self._paginas = {}
        for assunto in assuntos.ASSUNTOS:
            pagina = _Pagina(assunto)
            for dados in assunto.cartoes:
                chaves = [c for c in dados.chaves if c in campos]
                if not chaves:
                    continue
                cartao = self._cartao(pagina, dados)
                for chave in chaves:
                    secao, campo = campos[chave]
                    self._linha(cartao, secao, campo)
                self._extras(assunto.chave, cartao)
            if not pagina.cartoes:                      # assunto sem nenhuma opção para esta loja não aparece
                pagina.bloco.deleteLater()
                continue
            avancados = sum(len(c.linhas) for c in pagina.cartoes if c.dados.avancado)
            if avancados:
                pagina.btn_avancado = QPushButton()
                pagina.btn_avancado.setObjectName("discreto")
                pagina.btn_avancado.setAutoDefault(False)
                pagina.btn_avancado.clicked.connect(lambda _=False, p=pagina: self._alternar_avancado(p))
                primeiro = next(c.quadro for c in pagina.cartoes if c.dados.avancado)
                pagina.coluna.insertWidget(pagina.coluna.indexOf(primeiro), pagina.btn_avancado,
                                           0, Qt.AlignmentFlag.AlignLeft)
            pagina.item = QListWidgetItem(assunto.titulo)
            pagina.item.setData(Qt.ItemDataRole.UserRole, assunto.chave)
            pagina.item.setToolTip(assunto.resumo)
            self.lista.addItem(pagina.item)
            coluna.addWidget(pagina.bloco)
            self._paginas[assunto.chave] = pagina

    @staticmethod
    def _cartao(pagina, dados):
        quadro = QFrame()
        quadro.setObjectName("cartao")
        corpo = QVBoxLayout(quadro)
        corpo.setContentsMargins(14, 11, 14, 13)
        corpo.setSpacing(11)
        corpo.addWidget(texto(dados.titulo, "secao"))
        pagina.coluna.addWidget(quadro)
        cartao = _Cartao(dados, quadro, corpo)
        pagina.cartoes.append(cartao)
        return cartao

    def _editor(self, campo):
        chave, _rotulo, tipo = campo[:3]
        if tipo == "sn":
            editor = QCheckBox()
            editor.toggled.connect(self._mudou)
        elif tipo == "escolha":
            editor = QComboBox()
            for valor, descricao in campo[4]:
                editor.addItem(descricao, valor)
            editor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            editor.setMinimumContentsLength(12)
            editor.currentIndexChanged.connect(self._mudou)
        else:
            # Texto também para inteiros: validação e limites são do controller.
            editor = QLineEdit()
            if chave in SEGREDOS:
                editor.setEchoMode(QLineEdit.EchoMode.Password)
                editor.setPlaceholderText("Vazio mantém o token atual")
            elif tipo == "segredo":                    # senha do certificado, tokens: não aparecem na tela
                editor.setEchoMode(QLineEdit.EchoMode.Password)
            editor.textChanged.connect(self._mudou)
        return editor

    def _linha(self, cartao, secao, campo):
        """Liga e desliga: caixinha na frente do nome. Número: campo curto à direita. O resto: campo embaixo do nome."""
        chave, rotulo, tipo = campo[:3]
        curto, ajuda = assuntos.textos(chave, rotulo)
        editor = self.campos[secao][chave] = self._editor(campo)
        editor.setAccessibleName(curto)
        linha = QWidget()
        linha.setObjectName("linha")
        linha.setProperty("busca", normalizar(" ".join((curto, ajuda, rotulo, cartao.dados.titulo))))
        escrita = QVBoxLayout()
        escrita.setSpacing(1)
        escrita.addWidget(_Nome(curto, editor))
        if ajuda:
            escrita.addWidget(texto(ajuda, "opcao_ajuda"))
        if tipo == "sn":
            arranjo = QHBoxLayout(linha)
            arranjo.setSpacing(9)
            arranjo.addWidget(editor, 0, Qt.AlignmentFlag.AlignTop)
            arranjo.addLayout(escrita, 1)
        elif tipo in ("int", "decimal"):
            arranjo = QHBoxLayout(linha)
            arranjo.setSpacing(14)
            arranjo.addLayout(escrita, 1)
            editor.setFixedWidth(118)
            arranjo.addWidget(editor, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            arranjo = QVBoxLayout(linha)
            arranjo.setSpacing(4)
            arranjo.addLayout(escrita)
            arranjo.addWidget(editor)
        arranjo.setContentsMargins(0, 0, 0, 0)
        cartao.corpo.addWidget(linha)
        cartao.linhas.append(linha)
        linha.chave = chave

    def _botao(self, titulo, acao, dica=""):
        botao = QPushButton(titulo)
        botao.setToolTip(dica)
        botao.setAutoDefault(False)
        botao.clicked.connect(lambda _=False: acao())
        return botao

    def _atalho(self, cartao, titulo, metodo):
        """Leva à janela que cuida do que não é da loja inteira (a impressora deste computador, os acessos). Só existe quando
        quem abriu esta tela foi o menu."""
        abrir = getattr(self.parent(), metodo, None)
        if callable(abrir):
            cartao.corpo.addWidget(self._botao(titulo, abrir), 0, Qt.AlignmentFlag.AlignLeft)

    def _extras(self, assunto, cartao):
        """Os botões que acompanham as opções de um cartão."""
        chaves = cartao.dados.chaves
        corpo = cartao.corpo
        if "logotipo" in chaves:
            editor = self.campos["loja"]["logotipo"]
            editor.setReadOnly(True)
            self.btn_logo = self._botao("Escolher imagem…", self._selecionar_logotipo)
            self.btn_remover_logo = self._botao("Tirar a imagem", lambda: self.campos["loja"]["logotipo"].clear())
            botoes = QHBoxLayout()
            botoes.addWidget(self.btn_logo)
            botoes.addWidget(self.btn_remover_logo)
            botoes.addStretch()
            corpo.addLayout(botoes)
            self.preview_logo = QLabel()
            corpo.addWidget(self.preview_logo)
            editor.textChanged.connect(self._preview_logotipo)
        elif visual_da_casa.CHAVE in chaves and visual_da_casa.CHAVE in self.campos["config"]:
            self.amostra = AmostraVisual()
            corpo.insertWidget(1, self.amostra)
            for chave in (visual_da_casa.CHAVE, "tema_visual"):
                self.campos["config"][chave].currentIndexChanged.connect(self._mostrar_amostra)
            self.campos["loja"]["logotipo"].textChanged.connect(self._mostrar_amostra)
            corpo.addWidget(self._botao("Trocar a logo da loja…", self._ir_para_a_logo), 0, Qt.AlignmentFlag.AlignLeft)
        elif "nfce_emissao" in chaves:
            self.btn_integracoes = self._botao("O que falta para emitir…", self.mostrar_integracoes)
            corpo.addWidget(self.btn_integracoes, 0, Qt.AlignmentFlag.AlignLeft)
        elif "point_ativa" in chaves:
            self.btn_maquininha = self._botao("Escolher a maquininha…", lambda: self.escolher_maquininha(),
                                              "Procura as maquininhas da conta do Mercado Pago e liga a deste caixa.")
            self.btn_token_mp = self._botao("Access Token do Mercado Pago…", lambda: self.abrir_assunto("pix"),
                                            "É o mesmo do Pix integrado e fica no assunto Pix no caixa.")
            for botao in (self.btn_maquininha, self.btn_token_mp):
                corpo.addWidget(botao, 0, Qt.AlignmentFlag.AlignLeft)
        elif "point_pix_terminal_id" in chaves:
            self.btn_maquina_pix = self._botao("Escolher a máquina do Pix…", lambda: self.escolher_maquininha("pix"),
                                               "Procura na conta do Access Token que está em Pix no caixa.")
            corpo.addWidget(self.btn_maquina_pix, 0, Qt.AlignmentFlag.AlignLeft)
        elif "cardapio_digital" in chaves:
            self.btn_cardapio_qr = self._botao("Folha com o QR das mesas…", self.abrir_cardapio_qr,
                                               "Folha A4 com um QR por mesa, apontando para o cardápio na nuvem.")
            corpo.addWidget(self.btn_cardapio_qr, 0, Qt.AlignmentFlag.AlignLeft)
        elif "imprimir_cupom" in chaves:
            self._atalho(cartao, "Impressora, gaveta e balança deste computador…", "abrir_maquinas")
        elif "exigir_motivo_cancelamento" in chaves:
            self._atalho(cartao, "O que cada nível de acesso pode fazer…", "abrir_acessos")
        elif "whatsapp_dono" in chaves:
            self._atalho(cartao, "Ligar o WhatsApp e testar…", "abrir_whatsapp")
        elif "painel_dono" in chaves:
            self.btn_senha_painel = self._botao(
                "Trocar a senha do painel do dono…", self.trocar_senha_painel,
                "A senha que o dono usa no celular. Usa o endereço e o token já salvos.")
            corpo.addWidget(self.btn_senha_painel, 0, Qt.AlignmentFlag.AlignLeft)
            corpo.addWidget(texto("O envio funciona com o programa aberto. Sem internet, as vendas esperam e sobem depois.",
                                  "opcao_ajuda"))
        elif "api_token" in chaves:
            self.apagar_token = QCheckBox("Apagar o token da nuvem ao salvar")
            self.apagar_token_caixa = QCheckBox("Apagar o token do caixa ao salvar")
            for apagar in (self.apagar_token, self.apagar_token_caixa):
                apagar.toggled.connect(self._mudou)
                corpo.addWidget(apagar)
            self.btn_copiar_caixa = self._botao("Copiar o número", self.copiar_id_caixa,
                                                "O número deste caixa. Passe ao fornecedor; ele devolve o token do caixa.")
            self.btn_testar_central = self._botao("Testar a conexão", self.testar_central_agora)
            self.btn_situacao_central = self._botao("Situação da central…", self.mostrar_situacao_central)
            self.btn_novo_caixa = self._botao("Gerar outro número…", self.gerar_novo_id_caixa,
                                              "Token perdido ou revogado: apaga o token, desliga a central e exige nova aprovação.")
            grade = QGridLayout()                 # dois por linha: quatro lado a lado não cabem em tela pequena
            for indice, botao in enumerate((self.btn_copiar_caixa, self.btn_testar_central,
                                            self.btn_situacao_central, self.btn_novo_caixa)):
                grade.addWidget(botao, indice // 2, indice % 2)
            corpo.addLayout(grade)

    # ---------------------------------------------------------------- o que está na tela
    def abrir_assunto(self, chave):
        """Mostra um assunto (chaves de `assuntos_config.ASSUNTOS`). Devolve False quando a loja ou o acesso não têm."""
        pagina = self._paginas.get(chave)
        if pagina is None or pagina.item.isHidden() and not self.busca.text().strip():
            return False
        self.busca.clear()
        self.lista.setCurrentItem(pagina.item)
        self._escolher(pagina.item)
        return True

    def _escolher(self, item, _anterior=None):
        if item is None:
            return
        chave = item.data(Qt.ItemDataRole.UserRole)
        if self.busca.text().strip():                   # clicou num assunto durante a busca: vai para ele
            self.busca.clear()
        if chave != self.assunto:
            self.assunto = chave
            self._filtrar()
            self.rolagem.verticalScrollBar().setValue(0)

    def _alternar_avancado(self, pagina):
        pagina.aberta = not pagina.aberta
        self._filtrar()

    def _filtrar(self, *_):
        """Sem busca, o assunto escolhido. Com busca, toda opção que combina, em qualquer assunto, também as avançadas."""
        palavras = (normalizar(self.busca.text().strip()) or "").split()
        # Primeiro o que está escrito na própria opção; se nada tiver, os outros nomes do assunto ("motoboy" acha a entrega).
        pelo_assunto = bool(palavras) and not any(
            all(p in linha.property("busca") for p in palavras)
            for chave, pagina in self._paginas.items() if self._permitidas[self._secao_do_assunto(chave)]
            for cartao in pagina.cartoes for linha in cartao.linhas)
        achou = 0
        conteudo = self.rolagem.widget()
        conteudo.setUpdatesEnabled(False)
        try:
            for chave, pagina in self._paginas.items():
                permitida = self._permitidas[self._secao_do_assunto(chave)]
                do_assunto = normalizar(f"{pagina.assunto.titulo} {pagina.assunto.palavras}")
                da_pagina = 0
                for cartao in pagina.cartoes:
                    visiveis = 0
                    for linha in cartao.linhas:
                        onde = do_assunto if pelo_assunto else linha.property("busca")
                        mostrar = all(p in onde for p in palavras)
                        linha.setVisible(mostrar)
                        visiveis += mostrar
                    cartao.quadro.setVisible(bool(visiveis) if palavras else pagina.aberta or not cartao.dados.avancado)
                    da_pagina += visiveis
                pagina.bloco.setVisible(permitida and (bool(da_pagina) if palavras else chave == self.assunto))
                pagina.item.setHidden(not permitida or bool(palavras) and not da_pagina)
                if pagina.btn_avancado is not None:
                    n = sum(len(c.linhas) for c in pagina.cartoes if c.dados.avancado)
                    pagina.btn_avancado.setVisible(not palavras)
                    pagina.btn_avancado.setText("▾  Esconder opções avançadas" if pagina.aberta
                                                else f"▸  Mostrar opções avançadas ({n})")
                achou += da_pagina if permitida else 0
            self.nada.setVisible(bool(palavras) and not achou)
            self.nada.setText(f"Nenhuma opção com “{self.busca.text().strip()}”. Tente outra palavra, como gaveta, senha ou Pix.")
        finally:
            conteudo.setUpdatesEnabled(True)

    @staticmethod
    def _secao_do_assunto(chave):
        return "loja" if chave == "loja" else "config"

    def _mudou(self, *_):
        if self._carregando:
            return
        self._avisou_ao_fechar = False
        self._contar()
        self._marcar_desligados()

    def _contar(self):
        n = self.pendentes()
        self.btn_salvar.setText("Salvar" if not n else f"Salvar {n} alteração" if n == 1 else f"Salvar {n} alterações")

    def pendentes(self):
        """Quantas opções mudaram e ainda não foram salvas."""
        n = sum(len(self._alterados(secao)) for secao in SECOES if self._permitidas[secao])
        return n + sum(c.isChecked() for c in (self.apagar_token, self.apagar_token_caixa))

    def _marcar_desligados(self):
        """No menu, o assunto que a loja não usa fica apagado: dá para ver de longe o que está ligado."""
        for pagina in self._paginas.values():
            liga = self.campos["config"].get(pagina.assunto.liga)
            desligado = liga is not None and not liga.isChecked()
            pagina.item.setText(pagina.assunto.titulo + ("  ·  desligado" if desligado else ""))
            pagina.item.setForeground(QColor(tema.cor("inativo" if desligado else "texto")))

    # ---------------------------------------------------------------- acesso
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
        self._carregando = True
        try:
            for secao in SECOES:
                for editor in self.campos[secao].values():
                    editor.setEnabled(permissoes[secao])
                    if not permissoes[secao]:
                        self._definir(editor, None)
                if not permissoes[secao]:
                    self._originais[secao] = {}
            config = permissoes["config"]
            for controle in (self.apagar_token, self.apagar_token_caixa, self.btn_copiar_caixa, self.btn_situacao_central,
                             self.btn_novo_caixa, self.btn_integracoes, self.btn_cardapio_qr):
                controle.setEnabled(config)
            self.btn_testar_central.setEnabled(config and not self._teste_central_ativo)
            self.btn_senha_painel.setEnabled(config and not self._trocando_senha)
            self.btn_logo.setEnabled(permissoes["loja"])
            self.btn_remover_logo.setEnabled(permissoes["loja"])
            if not config:
                self.apagar_token.setChecked(False)
                self.apagar_token_caixa.setChecked(False)
        finally:
            self._carregando = False
        self.btn_salvar.setEnabled(any(permissoes.values()))
        self.btn_recarregar.setEnabled(any(permissoes.values()))
        if permissoes != self._permitidas:
            self._permitidas = dict(permissoes)
            self._filtrar()
            atual = self._paginas.get(self.assunto)
            if atual is not None and not permissoes[self._secao_do_assunto(self.assunto)]:
                sobra = next((c for c, p in self._paginas.items() if not p.item.isHidden()), None)
                if sobra:
                    self.abrir_assunto(sobra)

    def _autorizar(self, *secoes):
        """Relê o acesso no banco antes de mostrar ou gravar: a sessão aberta não garante nada."""
        tinha = dict(self._permitidas)
        try:
            permissoes = self._permissoes()
        except ErroPermissao:
            self._aplicar_permissoes(dict.fromkeys(SECOES, False))
            raise
        self._aplicar_permissoes(permissoes)
        for secao in SECOES:
            if permissoes[secao] and not self._originais[secao]:
                self._carregar(secao)
        if any(not permissoes[s] for s in secoes) or not any(permissoes.values()):
            raise ErroPermissao("Seu acesso não permite estas configurações.")
        if not secoes and any(tinha[s] and not permissoes[s] for s in SECOES):
            raise ErroPermissao("Seu acesso mudou e parte das configurações saiu da tela. Confira e salve de novo.")

    def showEvent(self, evento):
        super().showEvent(evento)
        try:
            self._autorizar()
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
        else:
            self.mensagem.clear()

    # ---------------------------------------------------------------- valores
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

    def _alterados(self, secao):
        originais = self._originais[secao]
        return {k: v for k, v in self._valores(secao).items() if v != originais.get(k)} if originais else {}

    def _selecionar_logotipo(self):
        try:
            self._autorizar("loja")
            caminho, _ = QFileDialog.getOpenFileName(
                self, "Logotipo da loja", "", "Imagens (*.png *.jpg *.jpeg *.bmp)")
            if not caminho:
                return
            if preview_logotipo(caminho) is None:
                raise ErroNegocio("Escolha uma imagem PNG, JPG/JPEG ou BMP válida, de até 5 MiB e 16 milhões de pixels.")
            self._logo_escolhida = (caminho, analisar(preparar_para_tela(caminho)))       # a amostra usa antes de salvar
            self.campos["loja"]["logotipo"].setText(caminho)
            self.mensagem.setText("Imagem escolhida. Salve para aplicar.")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def _preview_logotipo(self):
        dados = preview_logotipo(self.campos["loja"]["logotipo"].text())
        if dados:
            imagem = QPixmap()
            imagem.loadFromData(dados, "PNG")
            self.preview_logo.setPixmap(imagem)
        else:
            self.preview_logo.setText("Sem imagem: fica a identidade padrão")

    def _ir_para_a_logo(self):
        if self.abrir_assunto("loja"):
            self.btn_logo.setFocus()
            self.rolagem.ensureWidgetVisible(self.preview_logo)

    def _mostrar_amostra(self, *_):
        """O caixa em miniatura com o que está escolhido na tela, ainda sem salvar."""
        if self.amostra is None:
            return
        caminho = self.campos["loja"]["logotipo"].text().strip()
        nova, desenho = self._logo_escolhida
        logo = (desenho if caminho == nova else visual_da_casa.logo()) if caminho else None
        editor = self.campos["config"][visual_da_casa.CHAVE]
        modo = "claro" if self.campos["config"]["tema_visual"].currentData() == "claro" else "escuro"
        for i in range(editor.count()):
            editor.setItemIcon(i, bolinha(cores_da_escolha(editor.itemData(i), logo, modo)["acao"]))
        self.amostra.mostrar(editor.currentData() or visual_da_casa.AUTO, logo, modo)

    def _carregar(self, secao):
        carregar = self.ctx.config.loja if secao == "loja" else self.ctx.config.todas
        dados = carregar()
        self._carregando = True
        try:
            for chave, editor in self.campos[secao].items():
                self._definir(editor, "" if chave in SEGREDOS else dados.get(chave))
            if secao == "config":
                self.apagar_token.setChecked(False)
                self.apagar_token_caixa.setChecked(False)
        finally:
            self._carregando = False
        # O retorno de todas() inclui segredos: nunca o conservamos na janela.
        self._originais[secao] = self._valores(secao)
        self._contar()
        self._marcar_desligados()
        self._mostrar_amostra()

    def recarregar(self):
        try:
            self._autorizar()
            for secao in SECOES:
                if self._permitidas[secao]:
                    self._carregar(secao)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        self.mensagem.setText("Alterações descartadas.")
        return True

    def _mostrar_erro(self, erro, antes=""):
        """A mensagem do controlador com o nome que a pessoa vê e, quando ele diz qual opção recusou, ela na tela, com o cursor."""
        aviso = str(erro)
        citadas = [c for c in (getattr(erro, "campos", None) or {}) if assuntos.onde(c)[0] is not None]
        for chave in citadas:
            aviso = aviso.replace(f"'{chave}'", f"“{assuntos.textos(chave)[0]}”")
        for chave in citadas[:1]:
            assunto, cartao = assuntos.onde(chave)
            editor = next((self.campos[s][chave] for s in SECOES if chave in self.campos[s]), None)
            if editor is None or assunto.chave not in self._paginas:
                break
            self._paginas[assunto.chave].aberta |= cartao.avancado
            self.abrir_assunto(assunto.chave)
            self._filtrar()
            editor.setFocus()
            self.rolagem.ensureWidgetVisible(editor)
        self.mensagem.setText(antes + aviso)

    def salvar(self):
        try:
            self._autorizar()
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        alterados = {secao: self._alterados(secao) for secao in SECOES if self._permitidas[secao]}
        if self.apagar_token.isChecked():
            alterados["config"]["api_token"] = ""
        if self.apagar_token_caixa.isChecked():
            alterados["config"][ponte.CHAVE_TOKEN] = ""
        if not any(alterados.values()):
            self.mensagem.setText("Nenhuma alteração para salvar.")
            return True
        releu = True
        for secao, mudancas in alterados.items():
            if not mudancas:
                continue
            try:
                (self.ctx.config.salvar_loja if secao == "loja" else self.ctx.config.salvar_config)(mudancas)
            except ErroNegocio as erro:
                self._mostrar_erro(erro, "Os dados da loja foram salvos. Falta corrigir: "
                                   if secao == "config" and alterados.get("loja") else "")
                return False
            releu = self._depois_de_salvar(secao, mudancas) and releu
        if not releu:
            self.mensagem.setText("Configurações salvas, mas não foi possível reler os valores. Recarregue a tela.")
            return True
        so_visual = all(set(m) <= CHAVES_VISUAIS for m in alterados.values())
        self.mensagem.setText("Configurações salvas. O visual já mudou nas telas." if so_visual else
                              "Configurações salvas. Reabra o caixa para ele usar as mudanças.")
        if alterados.get("config", {}).get("usar_mesas") == "S" and self._mesas_escondidas:
            self.mensagem.setText("Mesas ligadas. Feche e abra as Configurações para ajustar o número de mesas e "
                                  "comandas, o serviço e o limite da comanda.")
        return True

    def _depois_de_salvar(self, secao, mudancas):
        """Tira os segredos da tela e relê o que o controlador normalizou. False quando não deu para reler."""
        if CHAVES_VISUAIS & set(mudancas):
            self._vestir()
        if secao == "config":
            self._carregando = True
            for chave in SEGREDOS:
                self.campos["config"][chave].clear()
            self.apagar_token.setChecked(False)
            self.apagar_token_caixa.setChecked(False)
            self._carregando = False
        self._originais[secao] = self._valores(secao)
        self._contar()
        try:
            self._carregar(secao)
        except ErroNegocio:
            return False
        return True

    def _vestir(self):
        """As telas abertas trocam de cara na hora: quem repinta tudo é o programa; sem ele (tela avulsa), só as cores."""
        visual_da_casa.vestir(self.ctx.banco)
        programa = getattr(self.parent(), "app", None)
        if programa is not None:
            programa.vestir()
        else:
            tema.aplicar(QApplication.instance(), self.ctx.banco.cfg("tema_visual") or "escuro")

    def mostrar_integracoes(self):
        try:
            self._autorizar("config")
            resumo = IntegracoesController(self.ctx.banco).resumo()
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        QMessageBox.information(self, "Integrações: o que está salvo", resumo)
        return True

    # ------------------------------------------------ central do fornecedor
    def copiar_id_caixa(self):
        """Copia o ID do caixa (o do campo, se for um UUID válido; senão o salvo, criado se faltar)."""
        try:
            self._autorizar("config")
            editor = self.campos["config"][ponte.CHAVE_CAIXA_ID]
            caixa_id = ponte.uuid_valido(editor.text()) or ponte.garantir_caixa_id(self.ctx.banco)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return None
        if not editor.text().strip():
            editor.setText(caixa_id)
            self._originais["config"][ponte.CHAVE_CAIXA_ID] = caixa_id
        QApplication.clipboard().setText(caixa_id)
        self.mensagem.setText(f"ID do caixa copiado: {caixa_id}. Passe ao fornecedor e informe o token do caixa que ele "
                              "devolver (não é o token da API).")
        return caixa_id

    def gerar_novo_id_caixa(self):
        """Novo provisionamento: novo UUID, token apagado e central desligada (a tela é relida do banco)."""
        try:
            self._autorizar("config")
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
            self._carregar("config")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return None
        QApplication.clipboard().setText(novo)
        self.mensagem.setText(f"Novo ID do caixa (copiado): {novo}. Central desligada até o fornecedor aprovar e entregar "
                              "o token novo; as outras alterações não salvas foram descartadas.")
        return novo

    def testar_central_agora(self):
        """Força uma rodada do próprio PDV, ignorando o recuo após falhas."""
        try:
            self._autorizar("config")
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
            self._autorizar("config")
        except ErroNegocio:
            return
        self.btn_testar_central.setEnabled(True)
        self.mensagem.setText(("Central: " + mensagem) if sucesso else ("Falha na central: " + mensagem))
        QMessageBox.information(self, "Teste da central do fornecedor", ponte.resumo(self.ctx.banco))

    def mostrar_situacao_central(self):
        try:
            self._autorizar("config")
            resumo = ponte.resumo(self.ctx.banco)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        QMessageBox.information(self, "Central do fornecedor", resumo)
        return True

    def abrir_cardapio_qr(self):
        try:
            self._autorizar("config")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        from src.ui_qt.cardapio_qr import JanelaCardapioQr
        JanelaCardapioQr(self.ctx.banco, self).exec()
        return True

    def escolher_maquininha(self, maquina: str = "cartao"):
        try:
            self._autorizar("config")
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        from src.controllers.point_controller import PointController
        point, campos = PointController(self.ctx.banco), self.campos["config"]
        if campos["point_mp_token"].text().strip() != (self.ctx.banco.cfg("point_mp_token") or "").strip():
            self.mensagem.setText("Salve o Access Token da conta do cartão antes de escolher a máquina.")
            return False
        if point.conta_da(maquina) == "principal" and not (self.ctx.banco.cfg("pix_mp_token") or "").strip():
            self.abrir_assunto("pix")
            self.mensagem.setText("Cole aqui o Access Token do Mercado Pago, salve e volte para escolher a maquininha.")
            return False
        from src.ui_qt.cobranca_cartao import EscolherMaquininha
        campo = "point_pix_terminal_id" if maquina == "pix" else "point_terminal_id"
        outro = campos["point_terminal_id" if maquina == "pix" else "point_pix_terminal_id"].text().strip()
        janela = EscolherMaquininha(point, campos[campo].text().strip(), self, maquina)
        janela.exec()
        janela.deleteLater()
        if janela.escolhida is None:
            return False
        if janela.escolhida.id == outro:
            self.mensagem.setText("Esta já é a outra máquina deste caixa. Se é uma só para tudo, deixe a máquina do Pix vazia.")
            return False
        campos[campo].setText(janela.escolhida.id)
        campos["point_ativa"].setChecked(True)
        self.mensagem.setText(f"Maquininha {janela.escolhida.nome} escolhida. Salve para valer.")
        return True

    # ------------------------------------------------ senha do painel do dono
    def trocar_senha_painel(self):
        """O dono troca a senha do painel do celular pelo próprio PDV, sem depender do fornecedor. Endereço e token são os
        SALVOS (por isso exige os dois salvos) e a rede roda em outra thread. Em branco, a nuvem gera a senha e ela aparece uma vez."""
        if self._trocando_senha:
            return False
        try:
            self._autorizar("config")
            if (set(self._alterados("config")) & {"api_url", "api_token", "chave_loja"} or self.apagar_token.isChecked()
                    or self.apagar_token_caixa.isChecked()):
                raise ErroNegocio("Salve as alterações antes de trocar a senha do painel: o endereço e o token usados são os "
                                  "que estão salvos.")
            url, token = self.ctx.banco.cfg("api_url").strip(), self.ctx.banco.cfg("api_token").strip()
            if not url or not token:
                raise ErroNegocio("Preencha o endereço da nuvem e o token e salve antes de trocar a senha do painel.")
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

    def _fechar_botao(self):
        """Com alteração sem salvar, o primeiro toque avisa e o segundo fecha: nada de janela no meio do caminho."""
        n = self.pendentes()
        if n and not self._avisou_ao_fechar:
            self._avisou_ao_fechar = True
            self.mensagem.setText(f"{'Há 1 alteração' if n == 1 else f'Há {n} alterações'} sem salvar. "
                                  "Salve ou toque em Fechar de novo para sair sem elas.")
            return
        self.close()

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
            self.campos["config"][chave].clear()
        super().closeEvent(evento)


class JanelaCadastroLoja(JanelaConfiguracoes):
    """Convite do primeiro uso; fechar adia para a próxima entrada."""

    def __init__(self, ctx, parent=None):
        super().__init__(ctx, parent)
        self._autorizar("loja")
        self.setWindowTitle("Cadastro inicial da casa")
        self.abrir_assunto("loja")
        self.lista.setVisible(False)
        self.busca.setVisible(False)
        self.btn_recarregar.setVisible(False)
        self.resize(720, 700)
        self._contar()
        self.mensagem.setText(
            "Informe o nome que sairá nos comprovantes. Fechar adia o cadastro para a próxima entrada.")

    def _contar(self):
        self.btn_salvar.setText("Cadastrar a casa")

    def _fechar_botao(self):
        self.close()

    def salvar(self):
        try:
            self._autorizar("loja")
            self.ctx.config.cadastrar_loja(self._valores("loja"))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return False
        self.accept()
        return True
