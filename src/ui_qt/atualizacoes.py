"""Avisos de atualização em Qt; nada é instalado ou aberto automaticamente.

Integração: mantenha uma JanelaAtualizacoes(ctx, parent) e ligue o timer da
aplicação a consultar_automaticamente(). Ela permanece invisível, respeita o
intervalo do serviço e emite aviso_alterado(aviso ou None) sem popup. O menu
pode chamar exigir_acesso(), show() e raise_() na mesma instância.
Ao sair da sessão, pare o timer e chame cancelar_consulta(); fechar/reject
também descarta respostas em trânsito. Uma próxima chamada pode iniciar nova
consulta invisível. consultar() força a consulta manual.
"""
from __future__ import annotations

import logging
import webbrowser

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, Qt, Signal, Slot
from PySide6.QtWidgets import QDialog, QPlainTextEdit, QPushButton, QVBoxLayout

from src.core.erros import ErroPermissao
from src.sync import atualizacoes
from src.ui_qt.tema import LinhaFluida, texto
from src.versao import VERSAO, mais_nova

log = logging.getLogger("pdv.atualizacao")


class _Sinais(QObject):
    concluida = Signal(int, object, object)
    instalada = Signal(object, object)


def consultar_pacote(url: str, loja: str) -> dict | None:
    """A mesma consulta da instalação (rota do pacote assinado, com a chave da loja). Assim o Verificar mostra a versão que
    o Instalar com o caixa livre vai instalar, inclusive na loja piloto, quando as outras lojas ainda esperam."""
    try:
        import requests
    except ImportError:
        return None
    from src.atualizacao.cliente import consultar
    return consultar(url, requests, loja=loja)


class _Consulta(QRunnable):
    """Recebe apenas cópias da configuração e o canal de retorno."""

    def __init__(self, numero, url, token, sinais, loja=""):
        super().__init__()
        self.numero, self.url, self.token, self.sinais, self.loja = numero, url, token, sinais, loja

    def run(self):
        try:
            dados = atualizacoes.consultar(self.url, self.token)
        except Exception:
            self.sinais.concluida.emit(
                self.numero, None,
                "Erro inesperado ao consultar atualizações. Tente novamente.")
            return
        try:
            pacote = consultar_pacote(self.url, self.loja)
        except Exception:                           # a consulta do pacote é um extra: falhar nela não esconde o aviso
            pacote = None
        self.sinais.concluida.emit(self.numero, (dados, pacote), None)


def instalar_agora(banco) -> dict:
    """Uma rodada pedida na tela: consulta, baixa e instala se o caixa seguir livre no fim do download."""
    from src.atualizacao import rapida
    from src.atualizacao.cliente import disparar_instalacao, rodada
    try:
        import requests
    except ImportError:
        requests = None
    return rodada(banco, requests, forcar=True, instalar=disparar_instalacao,
                  preparar=rapida.pedir_preparo, trocar=rapida.disparar_troca) or {}


class _Instalacao(QRunnable):
    """O download passa de 100 MB: na linha da tela ele congelava o caixa. Aqui o banco é outra ligação com o mesmo
    arquivo (a do caixa pertence à linha da tela)."""

    def __init__(self, caminho, sinais):
        super().__init__()
        self.caminho, self.sinais = caminho, sinais

    def run(self):
        from src.database.conexao import BancoDados
        banco = None
        try:
            banco = BancoDados(self.caminho, semear=False)
            resultado, erro = instalar_agora(banco), None
        except Exception:
            log.exception("Falha ao instalar a atualização pedida na tela.")
            resultado, erro = {}, "Não foi possível baixar a atualização agora. Confira a internet e tente de novo."
        finally:
            if banco is not None:
                banco.fechar()
        self.sinais.instalada.emit(resultado, erro)


class JanelaAtualizacoes(QDialog):
    aviso_alterado = Signal(object)

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self._sequencia = 0
        self._solicitacao = None
        self._fechado = False
        self.aviso = None
        self.pacote = None                          # versão que a instalação enxerga (rota do pacote), da última consulta
        self.exigir_acesso()
        self.setWindowTitle("Atualizações do PDV")
        self.resize(660, 480)
        layout = QVBoxLayout(self)
        self.titulo = texto("Atualizações do PDV", "titulo")
        self.titulo.setWordWrap(True)
        layout.addWidget(self.titulo)
        self.notas = QPlainTextEdit()
        self.notas.setReadOnly(True)
        layout.addWidget(self.notas)
        self.mensagem = texto("", "aviso")
        self.mensagem.setWordWrap(True)
        layout.addWidget(self.mensagem)
        barra = LinhaFluida(preencher=False)
        self.btn_consultar = QPushButton("Verificar atualizações")
        self.btn_consultar.clicked.connect(lambda: self.consultar())
        self.btn_baixar = QPushButton("Baixar a atualização")
        self.btn_baixar.clicked.connect(self.baixar)
        self.btn_dispensar = QPushButton("Não avisar desta versão")
        self.btn_dispensar.clicked.connect(self.dispensar)
        self.btn_adiar = QPushButton("Adiar um dia")
        self.btn_adiar.clicked.connect(self.adiar)
        self.btn_instalar = QPushButton("Instalar com o caixa livre")
        self.btn_instalar.clicked.connect(self.instalar_se_livre)
        self.btn_novidades = QPushButton("O que mudou")
        self.btn_novidades.setToolTip("O que cada versão deste programa trouxe")
        self.btn_novidades.clicked.connect(self.abrir_novidades)
        fechar = QPushButton("Fechar")
        fechar.clicked.connect(self.reject)
        for botao in (self.btn_consultar, self.btn_novidades, self.btn_baixar, self.btn_dispensar, self.btn_adiar,
                      self.btn_instalar, fechar):
            barra.addWidget(botao)
        layout.addLayout(barra)
        self._sinais = _Sinais()
        self._sinais.concluida.connect(
            self._receber, Qt.ConnectionType.QueuedConnection)
        self._sinais.instalada.connect(self._instalada, Qt.ConnectionType.QueuedConnection)
        self._limite = QTimer(self)
        self._limite.setSingleShot(True)
        self._limite.setInterval(15000)
        self._limite.timeout.connect(self._expirar)
        self._mostrar_pendente()

    def exigir_acesso(self):
        """O aviso não exige módulo: basta uma sessão ativa, de qualquer nível."""
        try:
            operador_id = self.ctx.operador_id
            cadastro = (self.ctx.cadastros.obter("operadores", operador_id)
                        if operador_id is not None else None)
            if cadastro is None or not cadastro["ativo"]:
                raise ErroPermissao("Entre novamente para consultar as atualizações.")
            return operador_id
        except ErroPermissao:
            if hasattr(self, "notas"):
                self.cancelar_consulta()
                self.aviso = None
                self.notas.clear()
                self.titulo.setText("Atualizações do PDV")
                self.btn_baixar.setEnabled(False)
                self.btn_dispensar.setEnabled(False)
                self.btn_consultar.setEnabled(False)
            raise

    def _mostrar_pendente(self):
        self.aviso = atualizacoes.pendente(self.ctx.banco)
        aviso = self.aviso
        try:
            from src.atualizacao.cliente import falha_pendente
            falha = falha_pendente(self.ctx.banco)
        except Exception:
            falha = None
        if falha:                                   # a última tentativa não subiu: a automática está parada
            self.mensagem.setText(
                f"A atualização para a {falha['versao']} não foi concluída ({falha.get('detalhe') or falha.get('situacao')}). "
                "Com o caixa livre, use Instalar com o caixa livre para tentar de novo.")
        self.btn_baixar.setEnabled(bool(aviso and aviso.get("url_download")))
        self.btn_dispensar.setEnabled(bool(aviso and not aviso["critica"]))
        if aviso is None and self.pacote is not None:
            self.titulo.setText(f"Versão {self.pacote['versao']} disponível. Você usa a {VERSAO}.")
            self.notas.setPlainText(f"Versão {self.pacote['versao']}\n{self.pacote.get('notas') or ''}")
            if not falha:
                self.mensagem.setText("Para instalar agora, use Instalar com o caixa livre (sem venda, mesa ou comanda "
                                      "aberta). Com o turno fechado, o programa também instala sozinho.")
        elif aviso is None:
            self.titulo.setText("Nenhuma atualização pendente.")
            from src.core import edicao, novidades
            self.notas.setPlainText(f"Você usa a versão {VERSAO}.\n\n"
                                    + novidades.notas(VERSAO, edicao.atual().chave).replace("\n", "\n\n"))
        else:
            self.titulo.setText(
                f"Versão {aviso['ultima']} disponível. Você usa a {aviso['versao_instalada']}."
                + ("\nEsta atualização é IMPORTANTE: corrige problemas de dinheiro ou de dados."
                   if aviso["critica"] else ""))
            partes = [
                f"Versão {v['versao']}{' (importante)' if v.get('critica') else ''}\n"
                f"{v.get('notas') or ''}" for v in aviso["versoes"][:5]
            ]
            if not aviso.get("url_download"):
                partes.append("Peça o arquivo da atualização ao fornecedor do sistema.")
            self.notas.setPlainText("\n\n".join(partes))
        self.aviso_alterado.emit(aviso)

    def consultar_automaticamente(self):
        """Callback de timer: consulta silenciosa, no máximo a cada seis horas."""
        return self.consultar(forcar=False)

    def consultar(self, forcar=True):
        try:
            operador_id = self.exigir_acesso()
        except ErroPermissao as erro:
            self.mensagem.setText(str(erro))
            return False
        if self._solicitacao is not None:
            return False
        banco = self.ctx.banco
        url, token = banco.cfg("api_url"), banco.cfg("api_token")
        if not url.strip() or not token.strip():
            self.mensagem.setText("Configure o endereço da nuvem e o token da loja.")
            return False
        if not forcar and not atualizacoes.precisa_consultar(banco):
            self._mostrar_pendente()
            return False
        self._sequencia += 1
        self._fechado = False
        self._solicitacao = (self._sequencia, operador_id, url, token)
        self.btn_consultar.setEnabled(False)
        self.mensagem.setText("Consultando atualizações…")
        self._limite.start()
        QThreadPool.globalInstance().start(
            _Consulta(self._sequencia, url, token, self._sinais, (banco.cfg("chave_loja") or "").strip()))
        return True

    @Slot(int, object, object)
    def _receber(self, numero, dados, erro=None):
        pedido = self._solicitacao
        if self._fechado or pedido is None or pedido[0] != numero:
            return
        self.cancelar_consulta()
        try:
            operador_id = self.exigir_acesso()
        except ErroPermissao as erro:
            self.mensagem.setText(str(erro))
            return
        banco = self.ctx.banco
        if (operador_id, banco.cfg("api_url"), banco.cfg("api_token")) != pedido[1:]:
            self.mensagem.setText("A sessão ou a configuração mudou; consulte novamente.")
            return
        if erro is not None:
            self.mensagem.setText(erro)
            return
        dados, pacote = dados if isinstance(dados, tuple) else (dados, None)
        atualizacoes.gravar(banco, dados)
        self.pacote = self._pacote_novo(pacote)
        self.mensagem.setText(
            "Consulta concluída." if dados is not None or self.pacote is not None else
            "Não foi possível consultar a nuvem. O aviso anterior foi preservado.")
        self._mostrar_pendente()

    @staticmethod
    def _pacote_novo(dados) -> dict | None:
        """O pacote oferecido, se for válido (assinado, desta edição) e mais novo que a versão instalada."""
        from src.atualizacao.cliente import pacote_valido
        try:
            if dados and pacote_valido(dados) and mais_nova(dados["pacote"]["versao"], VERSAO):
                return dados["pacote"]
        except Exception:                           # resposta estranha da nuvem: só não mostra
            return None
        return None

    def cancelar_consulta(self):
        """Invalida o retorno, sem aguardar a rede (timeout HTTP permanece 3/10 s)."""
        self._solicitacao = None
        self._limite.stop()
        self.btn_consultar.setEnabled(True)

    def _expirar(self):
        self.cancelar_consulta()
        self.mensagem.setText("A consulta demorou demais. Tente novamente.")

    def abrir_novidades(self):
        from src.ui_qt import novidades
        try:
            self.exigir_acesso()
        except ErroPermissao as erro:
            self.mensagem.setText(str(erro))
            return None
        janela = novidades.historico(self.ctx, self)
        janela.exec()
        janela.deleteLater()
        return janela

    def baixar(self):
        try:
            self.exigir_acesso()
        except ErroPermissao as erro:
            self.mensagem.setText(str(erro))
            return False
        self._mostrar_pendente()
        if self.aviso and self.aviso.get("url_download"):
            webbrowser.open(self.aviso["url_download"])
            return True
        return False

    def adiar(self):
        from src.atualizacao.cliente import adiar, aviso
        try:
            self.exigir_acesso()
        except ErroPermissao as erro:
            self.mensagem.setText(str(erro))
            return False
        atual = aviso(self.ctx.banco)
        if not atual or not atual["adiavel"]:
            self.mensagem.setText("Esta atualização é obrigatória e não pode ser adiada.")
            return False
        adiar(self.ctx.banco, atual["ultima"])
        self.mensagem.setText(f"A versão {atual['ultima']} fica para depois. O caixa avisa de novo amanhã.")
        return True

    def instalar_se_livre(self):
        from src.atualizacao.cliente import caixa_ocupado
        try:
            self.exigir_acesso()
        except ErroPermissao as erro:
            self.mensagem.setText(str(erro))
            return False
        motivo = caixa_ocupado(self.ctx.banco)
        if motivo:
            self.mensagem.setText(f"Ainda não: {motivo}. A instalação espera o caixa ficar livre.")
            return False
        if not self.btn_instalar.isEnabled():
            return False                            # já está baixando
        caminho = getattr(self.ctx.banco, "caminho", ":memory:")
        if caminho == ":memory:" or getattr(self.ctx.banco, "remoto", False):
            return self._instalada(instalar_agora(self.ctx.banco))
        self.btn_instalar.setEnabled(False)
        self.mensagem.setText("Baixando a atualização. Pode continuar usando o caixa: se houver venda aberta quando "
                              "terminar, a instalação espera.")
        QThreadPool.globalInstance().start(_Instalacao(caminho, self._sinais))
        return True

    @Slot(object, object)
    def _instalada(self, resultado, erro=None) -> bool:
        self.btn_instalar.setEnabled(True)
        if erro:
            self.mensagem.setText(erro)
            return False
        if resultado.get("acao") == "esperar":
            self.mensagem.setText(f"A versão {resultado['versao']} já está baixada. A instalação espera o caixa ficar "
                                  f"livre ({resultado['motivo']}).")
            return False
        if resultado.get("acao") == "trocar":
            self.mensagem.setText(f"Trocando para a versão {resultado['versao']}. O programa fecha e volta em segundos.")
            return True
        if resultado.get("acao") == "instalar":
            self.mensagem.setText(f"Instalando a versão {resultado['versao']}. O programa vai fechar e abrir de novo.")
            return True
        self.mensagem.setText("Nada novo para instalar, ou a nuvem não respondeu.")
        return False

    def dispensar(self):
        try:
            self.exigir_acesso()
        except ErroPermissao as erro:
            self.mensagem.setText(str(erro))
            return False
        self._mostrar_pendente()
        if not self.aviso or self.aviso["critica"]:
            return False
        atualizacoes.dispensar(self.ctx.banco, self.aviso)
        self._mostrar_pendente()
        return True

    def showEvent(self, evento):
        super().showEvent(evento)
        self._fechado = False
        try:
            self.exigir_acesso()
        except ErroPermissao as erro:
            self.mensagem.setText(str(erro))
            return
        self.btn_consultar.setEnabled(self._solicitacao is None)
        self._mostrar_pendente()

    def done(self, resultado):
        self.cancelar_consulta()
        self._fechado = True
        super().done(resultado)

    def closeEvent(self, evento):
        self.cancelar_consulta()
        self._fechado = True
        super().closeEvent(evento)
