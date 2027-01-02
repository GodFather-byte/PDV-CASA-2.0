"""Cartão na maquininha Point, na tela do caixa.

`JanelaCobrancaCartao` abre ao receber no cartão e dá sempre os dois caminhos: mandar para a maquininha (o valor vai sozinho e o
pagamento só entra quando ela aprova) ou só lançar no sistema. Enquanto o cliente não passa o cartão, dá para levar a maquininha até
ele e seguir atendendo: `VigiaMaquininha` acompanha por trás e o pagamento entra na conta certa quando aprovar.
`JanelaCobrancas` (Operações > Maquininha) mostra o que passou, o que ficou para resolver e devolve ao cliente.

A rede roda sempre noutra linha; o banco só é tocado na linha da tela.
"""
from __future__ import annotations

import logging
import time
from concurrent.futures import Future
from threading import Thread

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import (QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QListWidget, QListWidgetItem, QProgressBar,
                               QPushButton, QTableWidgetItem, QVBoxLayout)

from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.database import rede
from src.ui_qt.grade import Grade
from src.ui_qt.tema import texto

log = logging.getLogger("pdv.maquininha")
CONSULTA_S = 2.5                   # de quanto em quanto tempo pergunta pela cobrança aberta na tela
VIGIA_S = 5.0                      # e pela que foi até o cliente
VIGIA_LARGADA_S = 30.0             # as que o operador largou ou que perderam a resposta podem esperar mais
DEMORA_S = 20                      # sem aparecer na maquininha depois disto, a tela diz o que fazer
CANCELE_NELA = ("Esta maquininha não deixa cancelar daqui. Cancele nela: na Point Smart, saia da tela da cobrança; na Point Pro, "
                "segure o botão vermelho.")
SITUACAO = {"enviando": "Sem resposta", "enviada": "Indo para a maquininha", "na_maquininha": "Na maquininha",
            "conferir": "Conferir na maquininha", "aprovado": "Aprovado", "recusado": "Não passou", "cancelado": "Cancelada",
            "vencida": "Venceu", "devolvido": "Devolvida ao cliente", "erro": "Não foi"}
TIPO = {"credit_card": "Crédito", "debit_card": "Débito", "voucher_card": "Vale", "qr": "QR Code"}


class Rede(QObject):
    """Uma chamada de rede por vez, fora da linha da tela. `depois(valor, erro)` volta na linha da tela. A linha é `daemon`: pedido
    pendurado sem internet não segura o programa na hora de fechar ou de trocar de versão."""
    sincrona = False               # os testes ligam: responde na hora (mas de outra linha, como na loja)

    def __init__(self, pai=None):
        super().__init__(pai)
        self._atual = None
        self._relogio = QTimer(self)
        self._relogio.setInterval(120)
        self._relogio.timeout.connect(self._olhar)

    @property
    def ocupada(self) -> bool:
        return self._atual is not None

    def rodar(self, funcao, depois) -> bool:
        if self._atual is not None:
            return False
        futuro: Future = Future()
        Thread(target=self._trabalhar, args=(funcao, futuro), name="maquininha", daemon=True).start()
        if self.sincrona:
            self._responder(futuro, depois)
            return True
        self._atual = (futuro, depois)
        self._relogio.start()
        return True

    @staticmethod
    def _trabalhar(funcao, futuro: Future) -> None:
        try:
            futuro.set_result(funcao())
        except Exception as falha:  # noqa: BLE001 - quem chamou decide
            futuro.set_exception(falha)

    def _olhar(self) -> None:
        if self._atual is None:
            self._relogio.stop()
            return
        futuro, depois = self._atual
        if not futuro.done():
            return
        self._atual = None
        self._relogio.stop()
        self._responder(futuro, depois)

    @staticmethod
    def _responder(futuro: Future, depois) -> None:
        erro = futuro.exception()
        depois(None if erro is not None else futuro.result(), erro)

    def parar(self) -> None:
        """Quem está no ar termina sozinho e a resposta é descartada."""
        self._relogio.stop()
        self._atual = None


class JanelaCobrancaCartao(QDialog):
    """`resultado`: "aprovado" (com `cobranca`), "lancar" (só no sistema), "depois" (a vigia acompanha) ou "voltar"."""

    def __init__(self, point, venda_id: int, forma_id: int, valor_cent: int, nome_forma: str, parent=None,
                 pode_levar: bool = True, cobranca: dict | None = None):
        """`cobranca`: volta a acompanhar uma que esta conta já tem na maquininha, em vez de perguntar o caminho."""
        super().__init__(parent)
        self.point, self.venda_id, self.forma_id, self.valor_cent = point, venda_id, forma_id, valor_cent
        self.pode_levar = pode_levar       # divisão por item: o pagamento precisa casar com os itens na hora
        self.cobranca: dict | None = None
        self.resultado = "voltar"
        self.estado = ""
        self._ao_cancelar = ""             # "voltar" ou "lancar": para onde ir quando a maquininha soltar a cobrança
        self._nao_cancela = False
        self._desde = 0.0
        self._rede = Rede(self)
        self._relogio = QTimer(self)
        self._relogio.setInterval(int(CONSULTA_S * 1000))
        self._relogio.timeout.connect(self.consultar)
        self.maquina = point.nome_da_maquina(forma_id)      # com duas, o operador precisa saber qual pegar
        self.e_pix = point.tipo_da_forma(forma_id) == "qr"
        self.setWindowTitle("Pix" if self.e_pix else "Cartão")
        self.setModal(True)
        self.setMinimumWidth(460)
        geral = QVBoxLayout(self)
        geral.setContentsMargins(26, 20, 26, 20)
        geral.setSpacing(10)
        geral.addWidget(texto(nome_forma, "subtitulo"))
        geral.addWidget(texto(fmt.fmt_brl(valor_cent), "kpi_valor"))
        self.lbl_estado = texto("", "titulo")
        geral.addWidget(self.lbl_estado)
        self.barra = QProgressBar()
        self.barra.setRange(0, 0)
        self.barra.setTextVisible(False)
        self.barra.setFixedHeight(5)
        geral.addWidget(self.barra)
        self.lbl_dica = texto("", "suave")
        geral.addWidget(self.lbl_dica)
        geral.addSpacing(4)
        self.botoes: dict[str, QPushButton] = {}
        for chave, rotulo, acao in (
                ("mandar", f"Mandar para a {self.maquina} (Enter)", self.mandar),
                ("aprovou", "Aprovou, pode lançar (A)", lambda: self.conferir(True)),
                ("nao", "Não aprovou (N)", lambda: self.conferir(False)),
                ("depois", "Levar até o cliente e seguir atendendo (F)", self.deixar_para_depois),
                ("lancar", "Só lançar no sistema (L)", self.so_lancar),
                ("sair", "Voltar (Esc)", self.reject)):
            botao = QPushButton(rotulo)
            botao.setMinimumHeight(42)
            botao.setAutoDefault(False)
            botao.clicked.connect(acao)
            geral.addWidget(botao)
            self.botoes[chave] = botao
        self.botoes["mandar"].setObjectName("primario")
        self.botoes["aprovou"].setObjectName("primario")
        if cobranca is None:
            self._mostrar("escolha", "Como o cliente vai pagar?", "Só lançar serve para maquininha de outra marca ou já passada.")
        else:
            self._retomar(cobranca)

    # ------------------------------------------------------------ tela
    BOTOES = {"escolha": ("mandar", "lancar", "sair"), "enviando": ("sair",), "esperando": ("depois", "lancar", "sair"),
              "cancelando": (), "presa": ("lancar", "sair"), "falhou": ("mandar", "lancar", "sair"),
              "sem_resposta": ("mandar", "lancar", "sair"), "conferir": ("aprovou", "nao")}

    def _mostrar(self, estado: str, frase: str, dica: str = "") -> None:
        self.estado = estado
        self.lbl_estado.setText(frase)
        self.lbl_dica.setText(dica)
        self.lbl_dica.setVisible(bool(dica))
        self.barra.setVisible(estado in ("enviando", "esperando", "cancelando", "presa"))
        visiveis = [b for b in self.BOTOES[estado] if b != "depois" or self.pode_levar]
        for chave, botao in self.botoes.items():
            botao.setVisible(chave in visiveis)
            botao.setDefault(False)
        self.botoes["mandar"].setText(f"Mandar para a {self.maquina} (Enter)" if estado == "escolha" else "Tentar de novo (Enter)")
        self.botoes["lancar"].setText("Lançar no sistema assim mesmo (L)" if estado == "presa" else "Só lançar no sistema (L)")
        self.botoes["sair"].setText({"escolha": "Voltar (Esc)", "falhou": "Escolher outra forma (Esc)",
                                     "presa": "Sair e deixar na maquininha (Esc)"}.get(estado, "Cancelar a cobrança (Esc)"))
        if "mandar" in visiveis:
            self.botoes["mandar"].setDefault(True)
            self.botoes["mandar"].setFocus()
        else:
            self.setFocus()                    # Enter do leitor ou apertado por hábito não cancela nem lança nada
        self.adjustSize()

    def keyPressEvent(self, evento) -> None:
        tecla = evento.key()
        atalho = {Qt.Key.Key_L: "lancar", Qt.Key.Key_F: "depois", Qt.Key.Key_A: "aprovou", Qt.Key.Key_N: "nao"}.get(tecla)
        if atalho is not None and self.botoes[atalho].isVisible():
            self.botoes[atalho].click()
            return
        if tecla in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.botoes["mandar"].isVisible():
                self.botoes["mandar"].click()
            return
        super().keyPressEvent(evento)

    def _retomar(self, cobranca: dict) -> None:
        self.cobranca = cobranca
        try:
            self.point.provedor(cobranca["conta"])     # lê o Access Token na linha da tela: a rede não toca no banco
        except ErroNegocio as erro:
            self._mostrar("presa", "Cancele na maquininha", f"Esta conta tem uma cobrança nela. {erro}")
            return
        if cobranca["situacao"] == "conferir":
            self._perguntar_se_aprovou()
        elif not cobranca["order_id"]:
            self._sem_resposta("Esta conta já tem uma cobrança que saiu para a maquininha.")
        else:
            self._desde = time.monotonic()
            self._esperar(cobranca["situacao"])
            QTimer.singleShot(0, self.consultar)

    # ------------------------------------------------------------ mandar
    def mandar(self) -> None:
        if self._rede.ocupada:
            return
        self._ao_cancelar, self._nao_cancela = "", False
        if self.estado != "sem_resposta":          # sem resposta: repete a mesma cobrança, que o Mercado Pago não duplica
            try:
                self.cobranca = self.point.preparar(self.venda_id, self.valor_cent, self.forma_id)
            except ErroNegocio as erro:
                self._mostrar("falhou", "Não foi para a maquininha", str(erro))
                return
        self._mostrar("enviando", f"Mandando para a {self.maquina}…")
        self.cobranca = cobranca = self.point.marcar_envio(self.cobranca["id"])
        self._rede.rodar(lambda: self.point.enviar(cobranca), self._mandou)

    def _mandou(self, resposta, erro) -> None:
        if erro is not None or resposta is None or (resposta.situacao is None and not resposta.order_id):
            if self._ao_cancelar:
                self._sair_sem_resposta()
            else:
                self._sem_resposta(resposta.mensagem if resposta is not None else str(erro))
            return
        self._desde = time.monotonic()
        self._aplicar(resposta)
        if self._ao_cancelar and self.estado == "cancelando":        # Esc apertado enquanto ela ainda ia
            self._cancelar()

    def _sem_resposta(self, motivo: str) -> None:
        self._mostrar("sem_resposta", "Sem resposta do Mercado Pago", f"{motivo} Veja a internet. Se a cobrança apareceu na maquininha, "
                                                                      "tente de novo: ela não cobra duas vezes.")

    def _perguntar_se_aprovou(self) -> None:
        self._relogio.stop()
        self._mostrar("conferir", "Olhe na maquininha", self.cobranca["mensagem"] or
                      "Ela não disse o resultado ao Mercado Pago. A compra foi aprovada?")

    def _aplicar(self, resposta) -> None:
        situacao = self.point.aplicar(self.cobranca["id"], resposta)
        self.cobranca = self.point.obter(self.cobranca["id"])
        if situacao == "aprovado":
            self._terminar("aprovado")
        elif situacao == "conferir":
            self._perguntar_se_aprovou()
        elif situacao == "enviando":               # o reenvio foi recusado, mas o primeiro pode ter chegado
            if self._ao_cancelar:
                self._sair_sem_resposta()
            else:
                self._sem_resposta(resposta.mensagem)
        elif situacao in ("recusado", "vencida", "erro", "devolvido"):
            self._relogio.stop()
            if self._ao_cancelar:
                self._terminar(self._ao_cancelar)
                return
            frase = {"recusado": "Não passou", "vencida": "A cobrança venceu"}.get(situacao, "Não foi para a maquininha")
            self._mostrar("falhou", frase, self.cobranca["mensagem"] or "Tente de novo ou use outra forma.")
        elif situacao == "cancelado":
            self._relogio.stop()
            if self._ao_cancelar:
                self._terminar(self._ao_cancelar)
            else:
                self._mostrar("falhou", "Cancelado na maquininha", "Mande de novo ou escolha outra forma.")
        elif self._nao_cancela:
            self._mostrar("presa", "Cancele na maquininha", CANCELE_NELA)
            self._relogio.start()
        elif self._ao_cancelar:
            self._mostrar("cancelando", "Cancelando na maquininha…")
            self._relogio.start()
        else:
            self._esperar(situacao)

    def _esperar(self, situacao: str) -> None:
        demorou = situacao != "na_maquininha" and time.monotonic() - self._desde > DEMORA_S
        pronto = "O cliente já pode ler o QR Code" if self.e_pix else "O cliente já pode passar o cartão"
        frase = pronto if situacao == "na_maquininha" else f"Esperando a {self.maquina}…"
        dica = ("Não apareceu nela? Toque em Atualizar na maquininha e veja se ela está com internet." if demorou else
                "O pagamento entra sozinho quando ela aprovar.")
        if self.estado != "esperando":
            self._mostrar("esperando", frase, dica)
        else:
            self.lbl_estado.setText(frase)
            self.lbl_dica.setText(dica)
        self._relogio.start()

    # ------------------------------------------------------------ acompanhar
    def consultar(self) -> None:
        if self.cobranca is None or not self.cobranca["order_id"] or self._rede.ocupada:
            return
        cobranca = self.cobranca
        self._rede.rodar(lambda: self.point.consultar(cobranca), self._consultou)

    def _consultou(self, resposta, erro) -> None:
        if erro is not None or resposta is None or resposta.situacao is None:
            self.lbl_dica.setText("Sem internet no caixa. A maquininha pode aprovar assim mesmo: olhe nela. Tentando de novo…")
            self.lbl_dica.show()
            return
        self._aplicar(resposta)

    def conferir(self, aprovou: bool) -> None:
        if self.point.conferir_no_olho(self.cobranca["id"], aprovou) == "aprovado":
            self.cobranca = self.point.obter(self.cobranca["id"])
            self._terminar("aprovado")
        else:
            self._mostrar("falhou", "Não passou", "Mande de novo ou escolha outra forma.")

    # ------------------------------------------------------------ sair por outro caminho
    def deixar_para_depois(self) -> None:
        if self.estado == "esperando":
            self._terminar("depois")

    def so_lancar(self) -> None:
        self._seguir_para("lancar")

    def reject(self) -> None:
        self._seguir_para("voltar")

    def _seguir_para(self, destino: str) -> None:
        """Larga a cobrança (se houver) antes de ir: o cliente não pode pagar na maquininha o que o caixa recebeu de outro jeito."""
        if self.estado in ("escolha", "falhou"):
            self._terminar(destino)
        elif self.estado == "sem_resposta":
            self._ao_cancelar = destino
            self._sair_sem_resposta()
        elif self.estado == "presa":
            self.point.desistir(self.cobranca["id"])
            self._terminar(destino)
        elif self.estado == "enviando":
            self._ao_cancelar = destino
            self.lbl_estado.setText("Cancelando…")
        elif self.estado == "esperando":
            self._ao_cancelar = destino
            self._cancelar()

    def _sair_sem_resposta(self) -> None:
        self.point.desistir(self.cobranca["id"])
        self._terminar(self._ao_cancelar)

    def _cancelar(self) -> None:
        if self.estado == "fim":
            return
        self._mostrar("cancelando", "Cancelando na maquininha…")
        if self._rede.ocupada:                     # há uma consulta no ar: pede logo depois dela
            QTimer.singleShot(200, self._cancelar)
            return
        cobranca = self.cobranca
        self._rede.rodar(lambda: self.point.pedir_cancelamento(cobranca), self._pediu_cancelamento)

    def _pediu_cancelamento(self, resposta, erro) -> None:
        if erro is not None or resposta is None or resposta.situacao is None:
            self._nao_cancela = True
            self._mostrar("presa", "Sem internet para cancelar", "Cancele na própria maquininha, para o cliente não pagar duas vezes.")
            self._relogio.start()
            return
        self._nao_cancela = resposta.situacao == "erro"
        self._aplicar(resposta)

    def _terminar(self, resultado: str) -> None:
        self.estado, self.resultado = "fim", resultado
        self._relogio.stop()
        self._rede.parar()
        self.done(QDialog.DialogCode.Accepted if resultado != "voltar" else QDialog.DialogCode.Rejected)


class VigiaMaquininha(QObject):
    """Acompanha por trás as cobranças que ficaram na maquininha: a que foi até o cliente e a de antes de o programa fechar.
    Sem nenhuma, não pergunta nada ao Mercado Pago."""
    aprovada = Signal(int)
    terminou = Signal(int, str)
    mudou = Signal()

    def __init__(self, point_de, pai=None):
        super().__init__(pai)
        self._point_de = point_de          # função: o operador do momento muda
        self.pausada = False               # com a janela da cobrança aberta, quem acompanha é ela
        self._rede = Rede(self)
        self._relogio = QTimer(self)
        self._relogio.setInterval(int(VIGIA_S * 1000))
        self._relogio.timeout.connect(self.olhar)

    def parar(self) -> None:
        self._relogio.stop()
        self._rede.parar()

    def olhar(self) -> None:
        if self.pausada:
            return
        try:
            with rede.consulta_de_tela():
                point = self._point_de()
                cobrancas = point.no_caminho() if point.ligada() else []
                for conta in {c["conta"] for c in cobrancas}:
                    try:
                        point.provedor(conta)                  # lê o token na linha da tela: a rede não toca no banco
                    except ErroNegocio:                        # tiraram o Access Token desta conta: as da outra seguem vigiadas
                        cobrancas = [c for c in cobrancas if c["conta"] != conta]
        except Exception:  # noqa: BLE001 - a vigia nunca atrapalha a venda; olha de novo na próxima volta
            log.warning("Não consegui ver as cobranças da maquininha.", exc_info=True)
            self._relogio.start(int(VIGIA_LARGADA_S * 1000))
            return
        if not cobrancas:
            self._relogio.stop()
            return
        alguem_espera = any(c["order_id"] and not c["desistiu"] for c in cobrancas)
        self._relogio.start(int((VIGIA_S if alguem_espera else VIGIA_LARGADA_S) * 1000))
        self._rede.rodar(lambda: self._perguntar(point, cobrancas), self._chegou)

    @staticmethod
    def _perguntar(point, cobrancas: list[dict]) -> list[tuple]:
        """Só rede. Uma cobrança com defeito não esconde as outras."""
        respostas = []
        for c in cobrancas:
            try:
                respostas.append((c, point.acompanhar(c)))
            except Exception:  # noqa: BLE001
                log.exception("Não consegui perguntar pela cobrança %s.", c["id"])
        return respostas

    def _chegou(self, respostas, erro) -> None:
        if erro is not None:
            log.info("A maquininha não respondeu à vigia: %s", erro)
            return
        point = self._point_de()
        for antes, resposta in respostas or ():
            try:
                situacao = point.aplicar(antes["id"], resposta)
            except Exception:  # noqa: BLE001 - uma cobrança com defeito não esconde as outras
                log.exception("A cobrança %s não foi gravada.", antes["id"])
                continue
            if situacao == antes["situacao"]:
                continue
            if situacao == "aprovado" and not antes["desistiu"]:
                self.aprovada.emit(antes["id"])
            elif situacao not in ("enviada", "na_maquininha"):
                self.terminou.emit(antes["id"], situacao)
            self.mudou.emit()


def _celula(conteudo: str, direita: bool = False) -> QTableWidgetItem:
    item = QTableWidgetItem(conteudo)
    item.setFlags(Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsEnabled)
    if direita:
        item.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    return item


class JanelaCobrancas(QDialog):
    """O que passou na maquininha. `autorizar(motivo) -> bool` pede o supervisor antes de devolver dinheiro."""

    def __init__(self, point, turno_id: int | None, autorizar, confirmar, parent=None):
        super().__init__(parent)
        self.point, self.turno_id, self.autorizar, self.confirmar = point, turno_id, autorizar, confirmar
        self.linhas: list[dict] = []
        self._rede = Rede(self)
        self.setWindowTitle("Maquininha")
        self.resize(860, 520)
        geral = QVBoxLayout(self)
        geral.addWidget(texto("Maquininha", "titulo"))
        self.resumo = texto("", "suave")
        geral.addWidget(self.resumo)
        self.aviso = texto("", "aviso")
        geral.addWidget(self.aviso)
        self.tabela = Grade(0, 6)
        self.tabela.setHorizontalHeaderLabels(["Hora", "Conta", "Valor", "Cartão", "Situação", "Observação"])
        self.tabela.verticalHeader().hide()
        self.tabela.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.tabela.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tabela.horizontalHeader().setSectionResizeMode(5, QHeaderView.ResizeMode.Stretch)
        self.tabela.itemSelectionChanged.connect(self._escolheu)
        geral.addWidget(self.tabela, 1)
        rodape = QHBoxLayout()
        self.botoes: dict[str, QPushButton] = {}
        for chave, rotulo, acao in (("conferir", "Conferir agora", self.conferir), ("lancar", "Pôr na conta", self.lancar),
                                    ("cancelar", "Cancelar a cobrança", self.cancelar),
                                    ("devolver", "Devolver ao cliente", self.devolver)):
            botao = QPushButton(rotulo)
            botao.setAutoDefault(False)
            botao.clicked.connect(acao)
            rodape.addWidget(botao)
            self.botoes[chave] = botao
        self.botoes["devolver"].setObjectName("perigo")
        rodape.addStretch(1)
        fechar = QPushButton("Fechar (Esc)")
        fechar.setAutoDefault(False)
        fechar.clicked.connect(self.reject)
        rodape.addWidget(fechar)
        geral.addLayout(rodape)
        self.recarregar()

    def recarregar(self) -> None:
        escolhida = (self.atual() or {}).get("id")
        self.linhas = self.point.recentes()
        soltas = {c["id"] for c in self.point.sem_venda()}
        self.tabela.setRowCount(len(self.linhas))
        hoje = fmt.hoje()
        for i, c in enumerate(self.linhas):
            quando = c["criada_em"][11:16] if c["criada_em"][:10] == hoje else fmt.fmt_datahora(c["criada_em"])
            cartao = " ".join(p for p in (TIPO.get(c["tipo"], ""), c["bandeira"].capitalize(),
                                          f"{c['parcelas']}x" if c["parcelas"] > 1 else "") if p)
            situacao = SITUACAO.get(c["situacao"], c["situacao"])
            if c["id"] in soltas and c["situacao"] == "aprovado":
                situacao = "Aprovado, venda cancelada" if c["pagamento_id"] else "Aprovado, fora da venda"
            for coluna, item in enumerate((_celula(quando), _celula(self.point.onde(c)), _celula(fmt.fmt_brl(c["valor_cent"]), True),
                                           _celula(cartao), _celula(situacao), _celula(c["mensagem"]))):
                self.tabela.setItem(i, coluna, item)
        for coluna in range(5):
            self.tabela.resizeColumnToContents(coluna)
        pendentes = len(soltas)
        self.aviso.setText("" if not pendentes else f"{pendentes} para resolver: ponha na conta certa ou devolva ao cliente.")
        self.aviso.setVisible(bool(pendentes))
        if self.turno_id is not None:
            t = self.point.do_turno(self.turno_id)
            self.resumo.setText(f"Cartão neste turno: {fmt.fmt_brl(t['confirmado_cent'])} confirmados pela maquininha "
                                f"({t['confirmados']}) e {fmt.fmt_brl(t['a_mao_cent'])} lançados à mão ({t['a_mao']}).")
        self.resumo.setVisible(self.turno_id is not None)
        indice = next((i for i, c in enumerate(self.linhas) if c["id"] == escolhida), 0 if self.linhas else -1)
        if indice >= 0:
            self.tabela.selectRow(indice)
        self._escolheu()

    def atual(self) -> dict | None:
        linha = self.tabela.currentRow()
        return self.linhas[linha] if 0 <= linha < len(self.linhas) else None

    def _escolheu(self) -> None:
        c = self.atual()
        livre = c is not None and not self._rede.ocupada
        situacao = c["situacao"] if c is not None else ""
        no_olho = situacao == "conferir"           # a maquininha não disse: quem responde é o operador, olhando nela
        self.botoes["lancar"].setText("Aprovou: pôr na conta" if no_olho else "Pôr na conta")
        self.botoes["cancelar"].setText("Não aprovou" if no_olho else "Cancelar a cobrança")
        self.botoes["conferir"].setEnabled(livre and situacao != "devolvido")
        self.botoes["cancelar"].setEnabled(livre and (no_olho or situacao in ("enviando", "enviada", "na_maquininha")))
        self.botoes["lancar"].setEnabled(livre and (no_olho or situacao == "aprovado" and not c["pagamento_id"]))
        self.botoes["devolver"].setEnabled(livre and not self.point.pode_devolver(c))

    def _pedir(self, funcao, cobranca: dict, recado: str = "") -> None:
        try:
            self.point.provedor(cobranca["conta"])
        except ErroNegocio as erro:
            self._recado(str(erro))
            return
        self._recado("Falando com o Mercado Pago…")

        def depois(resposta, erro):
            if erro is not None or resposta is None:
                self._recado("Sem conexão com o Mercado Pago. Tente de novo.")
            else:
                situacao = self.point.aplicar(cobranca["id"], resposta)
                self.recarregar()
                if resposta.situacao is None:
                    if situacao == cobranca["situacao"]:
                        self._recado(resposta.mensagem)
                elif resposta.situacao == "erro":
                    self._recado(CANCELE_NELA if resposta.codigo == "cannot_cancel_order" else resposta.mensagem)
                elif recado:
                    self._recado(recado if situacao == "devolvido" else "O Mercado Pago recebeu o pedido e ainda não confirmou. "
                                                                        "Confira em alguns minutos.")
            self._escolheu()
        self._rede.rodar(funcao, depois)
        self._escolheu()

    def _recado(self, frase: str) -> None:
        self.aviso.setText(frase)
        self.aviso.show()

    def conferir(self) -> None:
        c = self.atual()
        if c is not None:
            self._pedir(lambda: self.point.acompanhar({**c, "desistiu": 0}), c)

    def cancelar(self) -> None:
        c = self.atual()
        if c is None:
            return
        if c["situacao"] == "conferir":
            self.point.conferir_no_olho(c["id"], False)
            self.recarregar()
            return
        if not c["order_id"]:
            self.point.desistir(c["id"])
            self.recarregar()
            self._recado("Olhe na maquininha: se a cobrança apareceu lá, cancele nela.")
            return
        self._pedir(lambda: self.point.pedir_cancelamento(c), c)

    def lancar(self) -> None:
        c = self.atual()
        if c is None:
            return
        if c["situacao"] == "conferir":
            if not self.confirmar("Conferir na maquininha", f"Você viu na maquininha que os {fmt.fmt_brl(c['valor_cent'])} foram "
                                                            "aprovados?"):
                return
            self.point.conferir_no_olho(c["id"], True)
        try:
            self.point.lancar(c["id"])
        except ErroNegocio as erro:
            self.recarregar()
            self._recado(str(erro))
            return
        self.recarregar()

    def devolver(self) -> None:
        c = self.atual()
        if c is None or self.point.pode_devolver(c):
            return
        valor = fmt.fmt_brl(c["valor_cent"])
        if not self.confirmar("Devolver ao cliente", f"Devolver {valor} no cartão do cliente? Não dá para desfazer."):
            return
        if not self.autorizar(f"Devolver {valor} no cartão do cliente."):
            return
        self._pedir(lambda: self.point.devolver(c), c, f"{valor} devolvidos. O banco do cliente mostra o estorno na fatura dele.")

    def done(self, resultado) -> None:
        self._rede.parar()
        super().done(resultado)


class EscolherMaquininha(QDialog):
    """Configurações > Maquininha de cartão: as maquininhas da conta do Mercado Pago, para dizer qual é a deste caixa."""

    def __init__(self, point, atual: str = "", parent=None, maquina: str = "cartao"):
        super().__init__(parent)
        self.point, self.escolhida, self._preferida = point, None, atual
        self.conta = point.conta_da(maquina)
        self._rede = Rede(self)
        self.setWindowTitle("Escolher a maquininha")
        self.setMinimumWidth(480)
        geral = QVBoxLayout(self)
        geral.addWidget(texto("Qual é a máquina do Pix?" if maquina == "pix" else "Qual maquininha fica neste caixa?", "titulo"))
        geral.addWidget(texto("O final é o do número na etiqueta de trás dela.", "suave"))
        self.lista = QListWidget()
        self.lista.setMinimumHeight(150)
        self.lista.itemDoubleClicked.connect(lambda _i: self.ligar())
        geral.addWidget(self.lista, 1)
        self.recado = texto("Procurando no Mercado Pago…", "suave")
        geral.addWidget(self.recado)
        linha = QHBoxLayout()
        self.btn_ligar = QPushButton("Ligar esta ao caixa")
        self.btn_ligar.setObjectName("primario")
        self.btn_ligar.setEnabled(False)
        self.btn_ligar.clicked.connect(self.ligar)
        linha.addWidget(self.btn_ligar)
        linha.addStretch(1)
        self.btn_fechar = QPushButton("Fechar")
        self.btn_fechar.setAutoDefault(False)
        self.btn_fechar.clicked.connect(self.reject)
        linha.addWidget(self.btn_fechar)
        geral.addLayout(linha)
        try:
            self.point.provedor(self.conta)        # lê o Access Token na linha da tela: a rede não toca no banco
        except ErroNegocio as erro:
            self.recado.setText(str(erro))
            return
        self._rede.rodar(lambda: self.point.terminais(self.conta), self._listou)

    def _listou(self, terminais, erro) -> None:
        if erro is not None:
            self.recado.setText(str(erro) if isinstance(erro, ErroNegocio) else "Sem conexão com o Mercado Pago. Feche e tente de novo.")
            return
        if not terminais:
            self.recado.setText("Nenhuma maquininha nesta conta. No aplicativo do Mercado Pago, entre com a conta da loja e leia o "
                                "código que aparece ao ligar a maquininha.")
            return
        for t in terminais:
            item = QListWidgetItem(f"{t.nome}   {'já ligada ao caixa' if t.ligado_ao_caixa else 'avulsa'}")
            item.setData(Qt.ItemDataRole.UserRole, t)
            self.lista.addItem(item)
            if t.id == self._preferida:
                self.lista.setCurrentItem(item)
        if self.lista.currentItem() is None:
            self.lista.setCurrentRow(0)
        self.recado.setText("")
        self.btn_ligar.setEnabled(True)

    def ligar(self) -> None:
        item = self.lista.currentItem()
        if item is None or self._rede.ocupada:
            return
        terminal = item.data(Qt.ItemDataRole.UserRole)
        self.btn_ligar.setEnabled(False)
        self.recado.setText("Ligando…")
        self._rede.rodar(lambda: self.point.ligar_terminal(terminal, self.conta), lambda mudou, erro: self._ligou(terminal, mudou, erro))

    def _ligou(self, terminal, mudou, erro) -> None:
        self.btn_ligar.setEnabled(True)
        if erro is not None:
            self.recado.setText(str(erro) if isinstance(erro, ErroNegocio) else "Sem conexão com o Mercado Pago. Tente de novo.")
            return
        self.escolhida = terminal
        if not mudou:
            self.accept()
            return
        self.recado.setText("Pronto. Agora desligue e ligue a maquininha: só depois disso ela recebe as cobranças do caixa.")
        self.btn_ligar.hide()
        self.btn_fechar.setText("Entendi")
        self.btn_fechar.clicked.disconnect()
        self.btn_fechar.clicked.connect(self.accept)

    def done(self, resultado) -> None:
        self._rede.parar()
        super().done(resultado)
