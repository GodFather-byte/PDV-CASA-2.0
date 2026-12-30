"""Copiloto no caixa: janela de conversa com a IA da loja.

A conversa e as propostas vêm da nuvem, que guarda as chaves das IAs (Claude e Gemini) e o histórico. Nada grava sem o
"Confirmar"; a confirmação vira um comando da retaguarda, que este mesmo caixa aplica na sincronização seguinte.

Quem abre é quem pode mexer no cadastro de produtos. Daí para a frente a IA alcança o que o operador logado alcança:
a janela manda à nuvem a lista do que ele pode (`recursos_do_operador`) e confere de novo antes de cada Confirmar
(`exigir_para_confirmar`), porque o comando da retaguarda é aplicado sem perguntar quem pediu.
"""
from __future__ import annotations

import base64
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtWidgets import (QButtonGroup, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QPlainTextEdit,
                               QPushButton, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget)

from src.core.erros import ErroNegocio, ErroPermissao
from src.sync import copiloto as nuvem
from src.ui_qt import tema
from src.ui_qt.copiloto_texto import formatar

MAX_FOTOS = 3
LADO_MAXIMO = 1280                      # px: dá para ler rótulo e nota, e a foto vai pequena para a nuvem
MAX_ARQUIVO_BYTES = 4_000_000           # PDF e áudio: o mesmo limite da nuvem
EXTENSOES_DE_FOTO = (".jpg", ".jpeg", ".png", ".webp", ".bmp")
TIPOS_DE_AUDIO = {".wav": "audio/wav", ".mp3": "audio/mp3", ".ogg": "audio/ogg", ".flac": "audio/flac",
                  ".aac": "audio/aac", ".m4a": "audio/m4a"}
FILTRO_DE_ARQUIVOS = ("Foto, PDF ou áudio (*.jpg *.jpeg *.png *.webp *.bmp *.pdf *.wav *.mp3 *.ogg *.flac *.aac *.m4a);;"
                      "Todos os arquivos (*)")
MODULO_CONFIG = "cfg_configuracoes"
MODULO_CONTAS = "lanc_contas"
LARGURA_CURTA = 360                     # px: mensagem que cabe nisso fica do tamanho do texto, sem esticar o balão
SUGESTOES = ("Vendas por hora de hoje", "Crie a dose de 50 ml da garrafa ",
             "Na dose de , pergunte qual energético vai e dê baixa no escolhido", "Monte um combo com ",
             "Aumente 10% o preço das cervejas", "Cadastre o cliente ", "Quais contas vencem esta semana?")


class _Sinais(QObject):
    pronto = Signal(str, object, object, int)     # (pedido, resultado ou None, mensagem de erro ou None, conversa)


class _Pedido(QRunnable):
    """A rede fora da thread da tela: recebe só cópias do endereço, do cabeçalho e dos dados."""

    def __init__(self, nome, funcao, argumentos, sinais, geracao=0, extras=None):
        super().__init__()
        self.nome, self.funcao, self.argumentos, self.sinais = nome, funcao, argumentos, sinais
        self.geracao, self.extras = geracao, extras or {}

    def _avisar(self, resultado, erro):
        try:
            self.sinais.pronto.emit(self.nome, resultado, erro, self.geracao)
        except RuntimeError:                              # a janela foi fechada antes de a nuvem responder
            pass

    def run(self):
        try:
            r = self.funcao(*self.argumentos, **self.extras)
        except ErroNegocio as erro:
            self._avisar(None, str(erro))
        except Exception:                                 # noqa: BLE001 - nunca derruba o caixa
            self._avisar(None, "Erro inesperado ao falar com o copiloto. Tente de novo.")
        else:
            self._avisar(r, None)


# ------------------------------------------------------------------ permissão
def exigir_acesso(ctx) -> None:
    """Mesmo direito do cadastro de produtos: o copiloto muda preço e estoque."""
    if ctx.operador is None:
        raise ErroPermissao("Entre no sistema para usar o copiloto.")
    entidade = ctx.cadastros.entidade("produtos")
    ctx.acesso.exigir(ctx.operador, entidade.modulo)


def recursos_do_operador(ctx) -> list[str]:
    """O que o operador logado alcança, no formato que a nuvem entende: a IA fica limitada a isso.

    "cadastros" avisa que este caixa confere a permissão antes de confirmar; "cadastro:<entidade>" para cada cadastro
    que a tela dele abriria; "config" e "contas" para as configurações e as contas a pagar."""
    from src.controllers.cadastro_controller import ENTIDADES
    if ctx.operador is None:
        return []
    recursos = ["cadastros"]
    recursos += [f"cadastro:{chave}" for chave, ent in ENTIDADES.items()
                 if chave != "operadores" and ctx.acesso.pode(ctx.operador, ent.modulo)]
    if ctx.acesso.pode(ctx.operador, MODULO_CONFIG):
        recursos.append("config")
    if ctx.acesso.pode(ctx.operador, MODULO_CONTAS):
        recursos.append("contas")
    return recursos


def exigir_para_confirmar(ctx, proposta: dict) -> None:
    """Confere se o operador logado pode fazer, na tela dele, tudo o que a proposta manda fazer."""
    from src.controllers.cadastro_controller import ENTIDADES
    if ctx.operador is None:
        raise ErroPermissao("Entre no sistema para confirmar.")
    modulos = []
    for comando in proposta.get("comandos") or []:
        comando = comando if isinstance(comando, dict) else {}
        tipo = str(comando.get("tipo") or "")
        dados = comando.get("dados") if isinstance(comando.get("dados"), dict) else {}
        if tipo in ("cadastro.salvar", "cadastro.excluir"):
            chave = str(dados.get("entidade") or "")
            if chave == "operadores" or chave not in ENTIDADES:
                raise ErroPermissao("Esta alteração não pode ser confirmada pelo copiloto.")
            modulos.append(ENTIDADES[chave].modulo)
        elif tipo == "config.salvar":
            modulos.append(MODULO_CONFIG)
        elif tipo.startswith("conta."):
            modulos.append(MODULO_CONTAS)
        elif tipo in ("estoque.movimento", "produtos.importar") or tipo.startswith("produto."):
            modulos.append(ENTIDADES["produtos"].modulo)
        else:
            raise ErroPermissao("Este caixa não conhece esta alteração. Atualize o programa.")
    for modulo in dict.fromkeys(modulos):
        ctx.acesso.exigir(ctx.operador, modulo)


# ------------------------------------------------------------------ anexos
def _em_jpeg(imagem) -> dict:
    from PySide6.QtCore import QBuffer, QIODevice
    if max(imagem.width(), imagem.height()) > LADO_MAXIMO:
        imagem = imagem.scaled(LADO_MAXIMO, LADO_MAXIMO, Qt.AspectRatioMode.KeepAspectRatio,
                               Qt.TransformationMode.SmoothTransformation)
    saida = QBuffer()
    saida.open(QIODevice.OpenModeFlag.WriteOnly)
    if not imagem.save(saida, "JPEG", 80):
        raise ErroNegocio("Não consegui preparar essa foto para enviar.")
    return {"tipo": "image/jpeg", "dados": base64.b64encode(bytes(saida.data())).decode("ascii")}


def reduzir_foto(caminho: str) -> dict:
    """Foto do disco -> {tipo, dados}: JPEG de até 1280 px em base64, pronto para mandar ao copiloto."""
    from PySide6.QtGui import QImageReader
    leitor = QImageReader(caminho)
    leitor.setAutoTransform(True)        # respeita a rotação que o celular grava na foto
    imagem = leitor.read()
    if imagem.isNull():
        raise ErroNegocio("Não consegui abrir essa foto. Use um arquivo JPG ou PNG.")
    return _em_jpeg(imagem)


def ler_arquivo(caminho: str) -> dict:
    """PDF ou áudio do disco -> {tipo, dados, nome}. Recusa o que a nuvem recusaria, com o motivo."""
    arquivo = Path(caminho)
    extensao = arquivo.suffix.lower()
    tipo = "application/pdf" if extensao == ".pdf" else TIPOS_DE_AUDIO.get(extensao)
    if tipo is None:
        raise ErroNegocio("Aceito foto, PDF ou áudio (WAV, MP3, OGG, FLAC, AAC, M4A).")
    try:
        if arquivo.stat().st_size > MAX_ARQUIVO_BYTES:
            raise ErroNegocio(f"{arquivo.name}: o arquivo precisa ter até {MAX_ARQUIVO_BYTES // 1_000_000} MB.")
        bruto = arquivo.read_bytes()
    except OSError as erro:
        raise ErroNegocio(f"Não consegui abrir {arquivo.name}.") from erro
    if not bruto or (tipo == "application/pdf" and not bruto.startswith(b"%PDF")):
        raise ErroNegocio(f"{arquivo.name} não é um PDF de verdade." if tipo == "application/pdf"
                          else f"{arquivo.name} está vazio.")
    return {"tipo": tipo, "dados": base64.b64encode(bruto).decode("ascii"), "nome": arquivo.name[:40]}


def _descartar(widget) -> None:
    """Tira da tela na hora: só `deleteLater` deixaria o widget pintado por cima da conversa até o Qt apagar."""
    if widget is not None:
        widget.hide()
        widget.setParent(None)
        widget.deleteLater()


def _quando(texto) -> str:
    """'2026-12-30 11:42:10' -> '30/12 11:42'."""
    texto = str(texto or "")
    return f"{texto[8:10]}/{texto[5:7]} {texto[11:16]}" if len(texto) >= 16 else texto


def _marca_dos_anexos(fotos: int, pdf: int, audio: int) -> str:
    partes = [f"📷 {fotos} foto(s)"] * bool(fotos) + ["📄 PDF"] * bool(pdf) + ["🎤 áudio"] * bool(audio)
    return " · ".join(partes)


class JanelaCopiloto(QWidget):
    def __init__(self, ctx, parent=None, executar=None):
        super().__init__(parent, Qt.WindowType.Window)
        self.ctx = ctx
        self.mensagens: list[dict] = []      # a conversa como vai para a nuvem
        self.fotos: list[dict] = []          # fotos anexadas que vão na próxima mensagem
        self.arquivos: list[dict] = []       # PDF e áudio da próxima mensagem: {tipo, dados, nome}
        self.conversa = None                 # id da conversa guardada na nuvem (None: ainda não foi guardada)
        self.ias: list[dict] = []
        self.ia = ""
        self.recursos: list[str] = []
        self.ocupado = False
        self.ativo = False
        self.nome = "Copiloto"
        self.restantes = None
        self._geracao = 0                    # muda a cada conversa nova ou aberta: resposta atrasada é ignorada
        self._pensando = None
        self._ancora = None                  # resposta que acabou de chegar: a rolagem para no começo dela
        self._cartoes: dict = {}
        self._executar = executar or (lambda tarefa: QThreadPool.globalInstance().start(tarefa))
        self.sinais = _Sinais(self)
        self.sinais.pronto.connect(self._resposta)
        self.setWindowTitle("Copiloto")
        self.resize(780, 760)
        self.setMinimumSize(520, 480)
        self.setAcceptDrops(True)
        self._montar()
        self._credenciais = None
        try:
            exigir_acesso(ctx)
            base, cabecalho = nuvem.credenciais(ctx.banco)
            # O número do operador separa as conversas guardadas: cada um vê só as suas.
            self._credenciais = (base, {**cabecalho, "X-PDV-Operador": str(int(ctx.operador.id))})
            self.recursos = recursos_do_operador(ctx)
        except ErroNegocio as erro:
            self._indisponivel(str(erro))
        else:
            self._pedir("info", nuvem.info)
        self._saudar()

    # ------------------------------------------------------------ montagem
    def _montar(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)
        topo = QHBoxLayout()
        self.titulo = tema.texto("Copiloto", "titulo", quebra=False)
        topo.addWidget(self.titulo, 1)
        self.btn_conversas = QPushButton("☰ Conversas")
        self.btn_conversas.setObjectName("discreto")
        self.btn_conversas.setToolTip("Abrir uma conversa guardada")
        self.btn_conversas.clicked.connect(self.mostrar_conversas)
        topo.addWidget(self.btn_conversas)
        self.btn_nova = QPushButton("＋ Nova conversa")
        self.btn_nova.setObjectName("discreto")
        self.btn_nova.clicked.connect(self.nova_conversa)
        topo.addWidget(self.btn_nova)
        layout.addLayout(topo)

        self.paginas = QStackedWidget()
        layout.addWidget(self.paginas, 1)
        # Página 0: a conversa.
        self.rolagem = QScrollArea()
        self.rolagem.setWidgetResizable(True)
        self.rolagem.setFrameShape(QFrame.Shape.NoFrame)
        self.area = QWidget()
        self.lista = QVBoxLayout(self.area)
        self.lista.setContentsMargins(0, 0, 6, 0)
        self.lista.setSpacing(8)
        self.lista.addStretch(1)
        self.rolagem.setWidget(self.area)
        # A altura da conversa só muda depois que o Qt arruma os balões: a rolagem acompanha nessa hora.
        self.rolagem.verticalScrollBar().rangeChanged.connect(lambda *_: self._rolar())
        self.paginas.addWidget(self.rolagem)
        # Página 1: as conversas guardadas.
        guardadas = QWidget()
        coluna = QVBoxLayout(guardadas)
        coluna.setContentsMargins(0, 0, 0, 0)
        coluna.addWidget(tema.texto("Conversas guardadas", "subtitulo"))
        self.aviso_conversas = tema.texto("", "legenda")
        coluna.addWidget(self.aviso_conversas)
        self.lista_conversas = QListWidget()
        self.lista_conversas.setObjectName("copiloto_conversas")
        self.lista_conversas.setAccessibleName("Conversas guardadas")
        self.lista_conversas.itemActivated.connect(lambda *_: self.abrir_conversa())
        self.lista_conversas.itemDoubleClicked.connect(lambda *_: self.abrir_conversa())
        coluna.addWidget(self.lista_conversas, 1)
        botoes = QHBoxLayout()
        self.btn_abrir = QPushButton("Abrir")
        self.btn_abrir.setObjectName("primario")
        self.btn_abrir.clicked.connect(lambda: self.abrir_conversa())
        self.btn_apagar = QPushButton("Apagar")
        self.btn_apagar.setObjectName("perigo")
        self.btn_apagar.clicked.connect(lambda: self.apagar_conversa())
        voltar = QPushButton("Voltar para a conversa")
        voltar.clicked.connect(lambda: self.paginas.setCurrentIndex(0))
        botoes.addWidget(self.btn_abrir)
        botoes.addWidget(self.btn_apagar)
        botoes.addStretch(1)
        botoes.addWidget(voltar)
        coluna.addLayout(botoes)
        self.paginas.addWidget(guardadas)

        # Barra de escrever: anexos, campo e, embaixo, quem responde e quantas perguntas restam.
        barra = QFrame()
        barra.setObjectName("copiloto_barra")
        caixa = QVBoxLayout(barra)
        caixa.setContentsMargins(10, 10, 10, 8)
        caixa.setSpacing(8)
        self.quadro_anexos = QWidget()
        self.linha_anexos = tema.LinhaFluida(preencher=False)
        self.quadro_anexos.setLayout(self.linha_anexos)
        self.quadro_anexos.setVisible(False)
        caixa.addWidget(self.quadro_anexos)
        escrever = QHBoxLayout()
        self.campo = QPlainTextEdit()
        self.campo.setPlaceholderText("Pergunte ou peça. Enter envia; Shift+Enter pula linha.")
        self.campo.setFixedHeight(64)
        self.campo.setAccessibleName("Mensagem para o copiloto")
        self.campo.installEventFilter(self)
        escrever.addWidget(self.campo, 1)
        self.enviar = QPushButton("Enviar")
        self.enviar.setObjectName("primario")
        self.enviar.setFixedHeight(64)
        self.enviar.setMinimumWidth(92)
        self.enviar.clicked.connect(self.mandar)
        escrever.addWidget(self.enviar)
        caixa.addLayout(escrever)
        rodape = QHBoxLayout()
        rodape.setSpacing(6)
        self.foto = QPushButton("📎 Anexar")
        self.foto.setObjectName("discreto")
        self.foto.setToolTip(f"Anexar até {MAX_FOTOS} fotos, um PDF ou um áudio. Também dá para arrastar o arquivo para "
                             "cá ou colar uma imagem com Ctrl+V.")
        self.foto.clicked.connect(self.escolher_fotos)
        rodape.addWidget(self.foto)
        self.grupo_ias = QButtonGroup(self)
        self.grupo_ias.setExclusive(True)
        self.quadro_ias = QWidget()
        self.linha_ias = QHBoxLayout(self.quadro_ias)
        self.linha_ias.setContentsMargins(0, 0, 0, 0)
        self.linha_ias.setSpacing(4)
        self.quadro_ias.setVisible(False)
        rodape.addWidget(self.quadro_ias)
        self.situacao = tema.texto("", "legenda")
        rodape.addWidget(self.situacao, 1)
        self.resto = tema.texto("", "legenda", quebra=False)
        rodape.addWidget(self.resto)
        caixa.addLayout(rodape)
        layout.addWidget(barra)

    # ------------------------------------------------------------ rede
    def _pedir(self, nome, funcao, *argumentos, **extras):
        base, cabecalho = self._credenciais
        self._executar(_Pedido(nome, funcao, (base, cabecalho, *argumentos), self.sinais, self._geracao, extras))

    def _indisponivel(self, motivo: str):
        self.ativo = False
        self.situacao.setText(motivo)
        for controle in (self.enviar, self.campo, self.foto, self.btn_conversas, self.btn_nova):
            controle.setEnabled(False)

    @Slot(str, object, object, int)
    def _resposta(self, nome, resultado, erro, geracao=0):
        if nome == "info":
            return self._chegou_info(resultado, erro)
        if nome == "mensagem":
            return self._chegou_mensagem(resultado, erro, geracao)
        if nome == "conversas":
            return self._chegou_lista(resultado, erro)
        if nome == "abrir":
            return self._chegou_conversa(resultado, erro, geracao)
        if nome == "apagar":
            if erro:
                self.aviso_conversas.setText(erro)
                return None
            return self.mostrar_conversas()
        if nome.startswith("confirmar:"):
            cartao = self._cartoes.get(nome)
            if cartao is None:
                return None
            botoes, rotulo = cartao
            if erro:
                rotulo.setText(erro)
                for b in botoes:
                    b.setEnabled(True)
                return None
            rotulo.setText("Confirmado: o caixa aplica em instantes.")
            for b in botoes:
                b.setVisible(False)
        return None

    def _chegou_info(self, resultado, erro):
        if erro:
            return self._indisponivel(erro)
        self.nome = resultado.get("nome") or "Copiloto"
        self.titulo.setText(self.nome)
        self.setWindowTitle(self.nome)
        if not resultado.get("ativo"):
            return self._indisponivel(resultado.get("motivo") or "O copiloto não está disponível agora.")
        self.ativo = True
        self.restantes = resultado.get("restantes")
        self.ias = [i for i in resultado.get("ias") or [] if isinstance(i, dict) and i.get("id")]
        lembrada = (self.ctx.banco.cfg("copiloto_ia") or "").strip()
        ids = [i["id"] for i in self.ias]
        self.ia = lembrada if lembrada in ids else (resultado.get("ia_padrao") if resultado.get("ia_padrao") in ids
                                                    else (ids[0] if ids else ""))
        self._montar_ias()
        self._rodape()
        self._saudar()
        return None

    def _chegou_mensagem(self, resultado, erro, geracao):
        if geracao != self._geracao:           # a resposta é de uma conversa que já saiu da tela
            return None
        self.ocupado = False
        self.enviar.setEnabled(True)
        self._tirar_pensando()
        if erro:
            self._erro(erro)
            return None
        texto = resultado.get("texto") or "Pronto."
        ia = str(resultado.get("ia") or "")
        # Já foi respondida: o anexo não volta a subir nem fica na memória. Troca a mensagem em vez de mexer nela,
        # porque o pedido que acabou de voltar ainda aponta para a original.
        self.mensagens = [{**m, **{chave: [{}] for chave in ("imagens", "arquivos") if m.get(chave)}}
                          for m in self.mensagens]
        self.mensagens.append({"papel": "copiloto", "texto": texto})
        guardada = resultado.get("conversa")
        if isinstance(guardada, dict) and guardada.get("id"):
            self.conversa = guardada["id"]
        if resultado.get("ouvido"):
            self._nota("🎤 Entendi: " + str(resultado["ouvido"]))
        if resultado.get("aviso"):                 # o Gemini recusou e o Claude assumiu a pergunta
            self._nota(str(resultado["aviso"]))
        self._ancora = self._balao(texto, meu=False, ia=ia)
        for p in resultado.get("propostas") or []:
            self._cartao(p)
        if isinstance(self.restantes, int) and self.restantes > 0:
            self.restantes -= 1
        self._rodape()
        self.campo.setFocus()
        return None

    # ------------------------------------------------------------ as duas IAs
    def _ia_atual(self) -> dict | None:
        return next((i for i in self.ias if i["id"] == self.ia), None)

    def _montar_ias(self):
        for botao in self.grupo_ias.buttons():
            self.grupo_ias.removeButton(botao)
            _descartar(botao)
        for ia in self.ias:
            botao = QPushButton(str(ia.get("nome") or ia["id"]))
            botao.setObjectName("copiloto_ia")
            botao.setCheckable(True)
            botao.setChecked(ia["id"] == self.ia)
            botao.setToolTip(str(ia.get("descricao") or ""))
            botao.setAccessibleName("Responder com " + str(ia.get("nome") or ia["id"]))
            botao.setProperty("ia", ia["id"])
            botao.clicked.connect(lambda _=False, ident=ia["id"]: self.escolher_ia(ident))
            self.grupo_ias.addButton(botao)
            self.linha_ias.addWidget(botao)
        self.quadro_ias.setVisible(len(self.ias) > 1)

    def escolher_ia(self, ident: str):
        if ident not in [i["id"] for i in self.ias]:
            return
        self.ia = ident
        for botao in self.grupo_ias.buttons():
            botao.setChecked(botao.property("ia") == ident)
        try:
            self.ctx.banco.cfg_set("copiloto_ia", ident)     # a próxima abertura começa na mesma IA
        except Exception:                                    # noqa: BLE001 - preferência: não vale travar a conversa
            pass
        if not (self._ia_atual() or {}).get("audio") and any(a["tipo"].startswith("audio/") for a in self.arquivos):
            self.arquivos = [a for a in self.arquivos if not a["tipo"].startswith("audio/")]
            self._desenhar_anexos()
        self._rodape()

    def _rodape(self, aviso: str = ""):
        ia = self._ia_atual()
        dica = "" if ia is None else ("" if len(self.ias) > 1 else str(ia.get("nome") or "") + ". ") \
            + str(ia.get("descricao") or "")
        self.situacao.setText(aviso or dica)
        self.situacao.setProperty("tom", "alerta" if aviso else "")
        self.situacao.style().unpolish(self.situacao)
        self.situacao.style().polish(self.situacao)
        self.resto.setText(f"{self.restantes} restantes no mês" if isinstance(self.restantes, int) else "")

    # ------------------------------------------------------------ conversa
    def eventFilter(self, objeto, evento):
        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeySequence
        if objeto is self.campo and evento.type() == QEvent.Type.KeyPress:
            if evento.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                    and not evento.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                self.mandar()
                return True
            if evento.matches(QKeySequence.StandardKey.Paste) and self.colar_imagem():
                return True
        return super().eventFilter(objeto, evento)

    def dragEnterEvent(self, evento):
        if evento.mimeData().hasUrls():
            evento.acceptProposedAction()

    def dropEvent(self, evento):
        caminhos = [u.toLocalFile() for u in evento.mimeData().urls() if u.isLocalFile()]
        if caminhos and self.ativo:
            self.anexar(caminhos)
            evento.acceptProposedAction()

    def colar_imagem(self) -> bool:
        """Ctrl+V com uma imagem na área de transferência (um print da tela) anexa a imagem."""
        from PySide6.QtGui import QGuiApplication
        area = QGuiApplication.clipboard()
        if not self.ativo or area is None or not area.mimeData().hasImage():
            return False
        imagem = area.image()
        if imagem.isNull():
            return False
        if len(self.fotos) >= MAX_FOTOS:
            self._rodape(f"No máximo {MAX_FOTOS} fotos por mensagem.")
            return True
        try:
            self.fotos.append(_em_jpeg(imagem))
        except ErroNegocio as erro:
            self._rodape(str(erro))
        self._desenhar_anexos()
        return True

    def escolher_fotos(self):
        from PySide6.QtWidgets import QFileDialog
        caminhos, _ = QFileDialog.getOpenFileNames(self, "Anexar ao copiloto", "", FILTRO_DE_ARQUIVOS)
        return self.anexar(caminhos)

    def anexar_fotos(self, caminhos) -> int:
        """Junta as fotos à próxima mensagem. Devolve quantas estão anexadas."""
        self.anexar(caminhos, so_fotos=True)
        return len(self.fotos)

    def anexar(self, caminhos, so_fotos: bool = False) -> int:
        """Junta fotos, PDF e áudio à próxima mensagem. Devolve quantos anexos ficaram."""
        aviso = ""
        for caminho in caminhos or []:
            caminho = str(caminho)
            extensao = Path(caminho).suffix.lower()
            try:
                if so_fotos or extensao in EXTENSOES_DE_FOTO:
                    if len(self.fotos) >= MAX_FOTOS:
                        aviso = f"No máximo {MAX_FOTOS} fotos por mensagem."
                        break
                    self.fotos.append(reduzir_foto(caminho))
                    continue
                arquivo = ler_arquivo(caminho)
                audio = arquivo["tipo"].startswith("audio/")
                if audio and not (self._ia_atual() or {}).get("audio"):
                    raise ErroNegocio("Áudio precisa do Gemini ligado na nuvem.")
                if any(a["tipo"].startswith("audio/") == audio for a in self.arquivos):
                    raise ErroNegocio("Um áudio por mensagem." if audio else "Um PDF por mensagem.")
                self.arquivos.append(arquivo)
            except ErroNegocio as erro:
                aviso = str(erro)
                break
        self._desenhar_anexos()
        self._rodape(aviso)
        return len(self.fotos) + len(self.arquivos)

    def _desenhar_anexos(self):
        while self.linha_anexos.count():
            _descartar(self.linha_anexos.takeAt(0).widget())
        fichas = [(f"📷 foto {n + 1}", self.fotos, n) for n in range(len(self.fotos))]
        fichas += [(("🎤 " if a["tipo"].startswith("audio/") else "📄 ") + a["nome"], self.arquivos, n)
                   for n, a in enumerate(self.arquivos)]
        for rotulo, lista, posicao in fichas:
            ficha = QPushButton(rotulo + "  ✕")
            ficha.setObjectName("copiloto_anexo")
            ficha.setToolTip("Tirar este anexo")
            ficha.setAccessibleName("Tirar " + rotulo)
            ficha.clicked.connect(lambda _=False, onde=lista, n=posicao: self._tirar_anexo(onde, n))
            self.linha_anexos.addWidget(ficha)
        self.quadro_anexos.setVisible(bool(fichas))

    def _tirar_anexo(self, lista, posicao):
        if 0 <= posicao < len(lista):
            del lista[posicao]
        self._desenhar_anexos()
        self._rodape()

    def mandar(self):
        texto = self.campo.toPlainText().strip()
        tem_anexo = bool(self.fotos or self.arquivos)
        if (not texto and not tem_anexo) or self.ocupado or self._credenciais is None or not self.enviar.isEnabled():
            return False
        self.paginas.setCurrentIndex(0)
        self._tirar_sugestoes()
        self.campo.clear()
        fotos, self.fotos = self.fotos, []
        arquivos, self.arquivos = self.arquivos, []
        tem_audio = any(a["tipo"].startswith("audio/") for a in arquivos)
        tem_pdf = any(a["tipo"] == "application/pdf" for a in arquivos)
        mensagem = {"papel": "usuario", "texto": texto[:3000]}
        if not texto:
            mensagem["texto"] = ("Ouça o áudio e atenda ao pedido." if tem_audio
                                 else "Veja a(s) foto(s)." if fotos and not arquivos else "Veja o arquivo.")
        if fotos:
            mensagem["imagens"] = fotos
        if arquivos:
            mensagem["arquivos"] = [{"tipo": a["tipo"], "dados": a["dados"]} for a in arquivos]
        self.mensagens.append(mensagem)
        self._ancora = None
        marca = _marca_dos_anexos(len(fotos), tem_pdf, tem_audio)
        self._balao("\n".join(p for p in (marca, texto) if p), meu=True)
        self._desenhar_anexos()
        self._enviar_conversa()
        return True

    def _enviar_conversa(self):
        self.ocupado = True
        self.enviar.setEnabled(False)
        self._rodape()
        self._pensando = self._balao("Pensando…", meu=False, simples=True)
        self._pedir("mensagem", nuvem.mensagem, list(self.mensagens), ia=self.ia, conversa=self.conversa,
                    recursos=list(self.recursos), formatado=True)

    def tentar_de_novo(self):
        """Depois de um erro: manda de novo a mesma pergunta (ela continua no fim da conversa)."""
        if self.ocupado or not self.mensagens or self.mensagens[-1]["papel"] != "usuario":
            return False
        self._ancora = None
        self._tirar_erros()
        self._enviar_conversa()
        return True

    def nova_conversa(self):
        self._geracao += 1
        self.ocupado = False
        self.enviar.setEnabled(self.ativo)
        self.mensagens.clear()
        self.fotos.clear()
        self.arquivos.clear()
        self.conversa = None
        self._pensando = None
        self._ancora = None
        self._cartoes.clear()
        self._limpar_tela()
        self._desenhar_anexos()
        self.paginas.setCurrentIndex(0)
        self._rodape()
        self._saudar()

    def _limpar_tela(self):
        while self.lista.count() > 1:
            _descartar(self.lista.takeAt(0).widget())

    # ------------------------------------------------------------ conversas guardadas
    def mostrar_conversas(self):
        if self._credenciais is None:
            return None
        self.paginas.setCurrentIndex(1)
        self.aviso_conversas.setText("Carregando…")
        self.lista_conversas.clear()
        self._pedir("conversas", nuvem.conversas)
        return None

    def _chegou_lista(self, resultado, erro):
        self.lista_conversas.clear()
        if erro:
            self.aviso_conversas.setText(erro)
            return None
        for c in resultado or []:
            item = QListWidgetItem(f"{c.get('titulo') or 'Conversa'}\n{_quando(c.get('atualizado_em'))}")
            item.setData(Qt.ItemDataRole.UserRole, c.get("id"))
            self.lista_conversas.addItem(item)
        vazia = not self.lista_conversas.count()
        self.aviso_conversas.setText("Nenhuma conversa guardada ainda." if vazia
                                     else "As conversas deste caixa ficam guardadas na nuvem. Dois cliques abrem.")
        self.btn_abrir.setEnabled(not vazia)
        self.btn_apagar.setEnabled(not vazia)
        if not vazia:
            self.lista_conversas.setCurrentRow(0)
        return None

    def _escolhida(self):
        item = self.lista_conversas.currentItem()
        return None if item is None else item.data(Qt.ItemDataRole.UserRole)

    def abrir_conversa(self, ident=None):
        ident = ident if ident is not None else self._escolhida()
        if ident is None or self._credenciais is None:
            return False
        self._geracao += 1
        self.aviso_conversas.setText("Abrindo…")
        self._pedir("abrir", nuvem.abrir_conversa, ident)
        return True

    def _chegou_conversa(self, resultado, erro, geracao):
        if geracao != self._geracao:
            return None
        if erro:
            self.aviso_conversas.setText(erro)
            return None
        self.ocupado = False
        self.enviar.setEnabled(self.ativo)
        self.mensagens.clear()
        self.fotos.clear()
        self.arquivos.clear()
        self._cartoes.clear()
        self._pensando = None
        self._ancora = None
        self._limpar_tela()
        self._desenhar_anexos()
        self.conversa = resultado.get("id")
        for m in resultado.get("mensagens") or []:
            if not isinstance(m, dict):
                continue
            texto = str(m.get("texto") or "")
            if m.get("papel") == "usuario":
                anexos = m.get("anexos") if isinstance(m.get("anexos"), dict) else {}
                marca = _marca_dos_anexos(int(anexos.get("fotos") or 0), int(anexos.get("pdf") or 0),
                                          int(anexos.get("audio") or 0))
                self.mensagens.append({"papel": "usuario", "texto": texto or "(anexo)"})
                self._balao("\n".join(p for p in (marca, texto) if p), meu=True)
            else:
                self.mensagens.append({"papel": "copiloto", "texto": texto})
                if m.get("aviso"):
                    self._nota(str(m["aviso"]))
                self._balao(texto, meu=False, ia=str(m.get("ia") or ""))
                for p in m.get("propostas") or []:
                    if isinstance(p, dict):
                        self._cartao(p)
        self.paginas.setCurrentIndex(0)
        self._rodape()
        self.campo.setFocus()
        return None

    def apagar_conversa(self, ident=None, confirmar=None):
        ident = ident if ident is not None else self._escolhida()
        if ident is None or self._credenciais is None:
            return False
        if confirmar is None:
            from PySide6.QtWidgets import QMessageBox
            resposta = QMessageBox.question(self, "Apagar conversa", "Apagar esta conversa guardada? Não tem volta.")
            confirmar = resposta == QMessageBox.StandardButton.Yes
        if not confirmar:
            return False
        if ident == self.conversa:
            self.nova_conversa()
            self.paginas.setCurrentIndex(1)
        self._pedir("apagar", nuvem.apagar_conversa, ident)
        return True

    # ------------------------------------------------------------ o que aparece na conversa
    def _rolar(self):
        """Vai para o fim da conversa; resposta comprida para no começo dela, para ser lida de cima para baixo."""
        barra = self.rolagem.verticalScrollBar()
        alvo = barra.maximum()
        if self._ancora is not None:
            try:
                alvo = min(alvo, max(0, self._ancora.y() - 8))
            except RuntimeError:                          # a resposta já saiu da tela
                self._ancora = None
        barra.setValue(alvo)

    def showEvent(self, evento):
        super().showEvent(evento)
        if self.campo.isEnabled():
            self.campo.setFocus()

    def _por(self, widget: QWidget) -> QWidget:
        self.lista.insertWidget(self.lista.count() - 1, widget)
        QTimer.singleShot(0, self._rolar)
        return widget

    def _linha(self, conteudo: QWidget, meu: bool, estica: bool, marca: str = "") -> QWidget:
        caixa = QWidget()
        caixa.setProperty("copiloto", marca)
        linha = QHBoxLayout(caixa)
        linha.setContentsMargins(0, 0, 0, 0)
        if meu:
            linha.addStretch(1)
        linha.addWidget(conteudo, 5 if estica else 0)
        if not meu:
            linha.addStretch(1)
        return caixa

    def _saudar(self):
        """Conversa vazia: o que o copiloto faz e pedidos prontos para tocar."""
        if self.mensagens or self.lista.count() > 1 and not self._tem("saudacao"):
            return
        self._tirar("saudacao")
        self._tirar("sugestoes")
        self._por(self._linha(self._rotulo(
            f"Oi! Sou o {self.nome}. Pergunte sobre vendas, caixa e estoque, ou peça uma alteração: preço, produto, "
            "dose, combo, pergunta do caixa, cliente, fornecedor, configuração da loja, conta a pagar. Pode anexar "
            "foto, PDF ou áudio. Nada muda no caixa antes de você tocar em Confirmar.", "copiloto_dele"),
            meu=False, estica=True, marca="saudacao"))
        if not self.ativo:
            return
        quadro = QWidget()
        quadro.setProperty("copiloto", "sugestoes")
        fila = tema.LinhaFluida(preencher=False)
        quadro.setLayout(fila)
        for texto in SUGESTOES:
            botao = QPushButton(texto.strip())
            botao.setObjectName("copiloto_sugestao")
            botao.setCursor(Qt.CursorShape.PointingHandCursor)
            botao.clicked.connect(lambda _=False, t=texto: self.sugerir(t))
            fila.addWidget(botao)
        self._por(quadro)

    def sugerir(self, texto: str):
        """Põe o pedido pronto no campo: o que termina sem espaço já está completo; o resto espera o nome."""
        self.campo.setPlainText(texto)
        cursor = self.campo.textCursor()
        posicao = texto.index(" ,") + 1 if " ," in texto else len(texto)
        cursor.setPosition(posicao)
        self.campo.setTextCursor(cursor)
        self.campo.setFocus()

    def _tem(self, marca: str) -> bool:
        return any(self.lista.itemAt(i).widget() is not None and self.lista.itemAt(i).widget().property("copiloto") == marca
                   for i in range(self.lista.count()))

    def _tirar(self, marca: str):
        for i in reversed(range(self.lista.count())):
            widget = self.lista.itemAt(i).widget()
            if widget is not None and widget.property("copiloto") == marca:
                self.lista.takeAt(i)
                _descartar(widget)

    def _tirar_sugestoes(self):
        self._tirar("sugestoes")

    def _tirar_erros(self):
        self._tirar("erro")

    def _tirar_pensando(self):
        if self._pensando is not None:
            self.lista.removeWidget(self._pensando)
            _descartar(self._pensando)
            self._pensando = None

    def _rotulo(self, texto: str, nome: str, rico: bool = False) -> QLabel:
        rotulo = QLabel()
        rotulo.setObjectName(nome)
        rotulo.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        rotulo.setOpenExternalLinks(False)
        if rico:
            rotulo.setTextFormat(Qt.TextFormat.RichText)
            rotulo.setText(formatar(texto, {"borda": tema.cor("borda_forte"), "cabecalho": tema.cor("controle"),
                                            "codigo": tema.cor("controle")}))
        else:
            rotulo.setTextFormat(Qt.TextFormat.PlainText)
            rotulo.setText(texto)
        rotulo.setWordWrap(True)
        return rotulo

    def _curto(self, texto: str, linhas: int = 1) -> bool:
        """Cabe em poucas linhas curtas: o balão fica do tamanho do texto em vez de esticar pela janela."""
        partes = texto.split("\n")
        medir = self.fontMetrics().horizontalAdvance
        return len(partes) <= linhas and all(medir(p) <= LARGURA_CURTA for p in partes)

    def _balao(self, texto: str, meu: bool, ia: str = "", simples: bool = False) -> QWidget:
        """Balão da conversa. O do copiloto mostra negrito, lista e tabela e ganha a linha "quem respondeu · Copiar"."""
        rico = not meu and not simples
        rotulo = self._rotulo(texto, "copiloto_meu" if meu else "copiloto_dele", rico)
        rotulo.setProperty("meu", meu)
        curto = self._curto(texto, 1 if rico else 6)
        if curto:                                  # mensagem curta: o balão fica do tamanho do texto
            rotulo.setWordWrap(False)
            rotulo.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        if not rico:
            return self._por(self._linha(rotulo, meu, estica=not curto))
        bloco = QWidget()
        coluna = QVBoxLayout(bloco)
        coluna.setContentsMargins(0, 0, 0, 0)
        coluna.setSpacing(2)
        coluna.addWidget(self._linha(rotulo, False, estica=not curto))
        acoes = QHBoxLayout()
        acoes.setContentsMargins(4, 0, 0, 0)
        nome_da_ia = next((str(i.get("nome")) for i in self.ias if i["id"] == ia), ia.capitalize())
        if nome_da_ia:
            acoes.addWidget(tema.texto(nome_da_ia, "legenda", quebra=False))
        copiar = QPushButton("Copiar")
        copiar.setObjectName("discreto")
        copiar.setToolTip("Copiar esta resposta")
        copiar.clicked.connect(lambda _=False, t=texto, b=copiar: self._copiar(t, b))
        acoes.addWidget(copiar)
        acoes.addStretch(1)
        coluna.addLayout(acoes)
        return self._por(bloco)

    def _copiar(self, texto: str, botao: QPushButton):
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.clipboard().setText(texto)
        botao.setText("Copiado")
        QTimer.singleShot(1500, lambda: _renomear(botao, "Copiar"))

    def _nota(self, texto: str):
        """Linha discreta no meio da conversa (o que o Gemini entendeu do áudio)."""
        self._por(tema.texto(texto, "legenda"))

    def _erro(self, mensagem: str):
        bloco = QWidget()
        bloco.setProperty("copiloto", "erro")
        coluna = QVBoxLayout(bloco)
        coluna.setContentsMargins(0, 0, 0, 0)
        coluna.setSpacing(2)
        coluna.addWidget(self._linha(self._rotulo("⚠ " + mensagem, "copiloto_erro"), False, estica=not self._curto(mensagem)))
        acoes = QHBoxLayout()
        acoes.setContentsMargins(4, 0, 0, 0)
        de_novo = QPushButton("Tentar de novo")
        de_novo.setObjectName("discreto")
        de_novo.clicked.connect(self.tentar_de_novo)
        acoes.addWidget(de_novo)
        acoes.addStretch(1)
        coluna.addLayout(acoes)
        self._por(bloco)

    def _cartao(self, proposta: dict):
        quadro = QFrame()
        quadro.setObjectName("copiloto_cartao")
        caixa = QVBoxLayout(quadro)
        caixa.setContentsMargins(14, 10, 12, 10)
        caixa.addWidget(tema.texto(str(proposta.get("titulo") or "Alteração"), "subtitulo"))
        linhas = "\n".join("• " + str(l) for l in (proposta.get("linhas") or [])[:60])
        detalhe = tema.texto(linhas)
        detalhe.setTextFormat(Qt.TextFormat.PlainText)
        detalhe.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        caixa.addWidget(detalhe)
        acoes = QHBoxLayout()
        ok = QPushButton("Confirmar")
        ok.setObjectName("primario")
        nao = QPushButton("Descartar")
        nao.setObjectName("discreto")
        rotulo = tema.texto("", "legenda")
        acoes.addWidget(ok)
        acoes.addWidget(nao)
        acoes.addWidget(rotulo, 1)
        caixa.addLayout(acoes)
        nome = f"confirmar:{len(self._cartoes) + 1}"
        self._cartoes[nome] = ((ok, nao), rotulo)
        if proposta.get("situacao"):                # conversa reaberta: o cartão já foi confirmado ou descartado
            ok.setVisible(False)
            nao.setVisible(False)
            rotulo.setText(str(proposta["situacao"]))

        def confirmar():
            try:
                exigir_para_confirmar(self.ctx, proposta)
            except ErroNegocio as erro:
                rotulo.setText(str(erro))
                return
            ok.setEnabled(False)
            nao.setEnabled(False)
            rotulo.setText("Enviando ao caixa…")
            self._pedir(nome, nuvem.confirmar, proposta, conversa=self.conversa)

        def descartar():
            ok.setVisible(False)
            nao.setVisible(False)
            rotulo.setText("Descartado.")
            if self.conversa and proposta.get("assinatura"):      # para o cartão não voltar com os botões
                self._pedir("descartar", nuvem.descartar, self.conversa, str(proposta["assinatura"]))

        ok.clicked.connect(confirmar)
        nao.clicked.connect(descartar)
        return self._por(quadro)


def _renomear(botao: QPushButton, texto: str) -> None:
    try:
        botao.setText(texto)
    except RuntimeError:                                  # a conversa foi limpa antes do tempo
        pass
