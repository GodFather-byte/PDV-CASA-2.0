"""As miniaturas das Configurações: a pessoa vê o resultado antes de salvar. O caixa nas cores escolhidas (Aparência) e a tela do
cliente vendendo e parada (Tela do cliente)."""
from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QSizePolicy, QWidget

from src.controllers.tela_cliente_controller import Linha, Quadro
from src.core import cores_da_casa, visual_da_casa
from src.ui_qt.desenho_cliente import Desenho, Vitrine
from src.ui_qt.painel_mesas import CORES, FONTE
from src.ui_qt.tema import por_logo

ITENS = (("CERVEJA", "8,00", "6", "48,00"), ("GELO", "12,00", "1", "12,00"))


def cores_da_escolha(escolha: str, logo, modo: str) -> dict:
    """As cores da tela de venda se `escolha` fosse salva agora."""
    cor, apoio = visual_da_casa.cor_de(escolha, logo)
    return CORES[modo] if cor is None else cores_da_casa.paleta(cor, apoio)["caixa"][modo]


def bolinha(cor: str) -> QIcon:
    """A cor de cada opção ao lado do nome dela, na lista."""
    imagem = QPixmap(28, 28)
    imagem.fill(Qt.GlobalColor.transparent)
    pintor = QPainter(imagem)
    pintor.setRenderHint(QPainter.RenderHint.Antialiasing)
    pintor.setPen(Qt.PenStyle.NoPen)
    pintor.setBrush(QColor(cor))
    pintor.drawEllipse(3, 3, 22, 22)
    pintor.end()
    return QIcon(imagem)


class AmostraVisual(QWidget):
    """Só desenho: não recebe clique nem foco."""

    def __init__(self):
        super().__init__()
        self.setFixedHeight(168)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("Amostra do caixa com a cor escolhida")
        self._logo = QLabel(self)                          # o mesmo selo do alto do caixa de verdade
        self._logo.move(20, 17)
        self._cores = CORES["escuro"]

    def sizeHint(self) -> QSize:
        return QSize(420, 168)

    def mostrar(self, escolha: str, logo, modo: str) -> None:
        self._cores = cores_da_escolha(escolha, logo, modo)
        por_logo(self._logo, logo, 96, 30, self._cores["quadro"])
        self._logo.adjustSize()
        self.update()

    def paintEvent(self, _evento):
        c, largura = self._cores, min(self.width(), 620)
        pintor = QPainter(self)
        pintor.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)

        def caixa(x, y, w, h, fundo, borda="", raio=8):
            pintor.setPen(QColor(borda) if borda else Qt.PenStyle.NoPen)
            pintor.setBrush(QColor(fundo))
            pintor.drawRoundedRect(QRectF(x + 0.5, y + 0.5, w - 1, h - 1), raio, raio)

        def letra(x, y, w, h, texto, cor, tamanho=12, forte=False, lado=Qt.AlignmentFlag.AlignLeft):
            fonte = QFont(FONTE)
            fonte.setPixelSize(tamanho)
            fonte.setBold(forte)
            pintor.setFont(fonte)
            pintor.setPen(QColor(cor))
            pintor.drawText(QRectF(x, y, w, h), int(lado | Qt.AlignmentFlag.AlignVCenter), texto)

        direita = Qt.AlignmentFlag.AlignRight
        caixa(0, 0, largura, 168, c["fundo"], c["quadro_borda"], 10)
        caixa(8, 8, largura - 16, 48, c["quadro"], c["quadro_borda"])
        inicio = 20 if self._logo.isHidden() else self._logo.width() + 32
        letra(inicio, 8, 200, 48, "Frente de caixa", c["texto"], 15, True)
        lado = 176                                         # a coluna do pagamento
        meio = largura - lado - 24
        caixa(8, 62, meio, 98, c["quadro"], c["quadro_borda"])
        caixa(16, 70, meio - 92, 24, c["campo"], c["foco"], 6)
        letra(24, 70, 120, 24, "CERVEJA", c["texto"])
        caixa(meio - 68, 70, 68, 24, c["acao"], raio=6)
        letra(meio - 68, 70, 68, 24, "Lançar", c["sobre_marca"], 12, True, Qt.AlignmentFlag.AlignHCenter)
        for i, (nome, _preco, quantidade, total) in enumerate(ITENS):
            y, nova = 101 + i * 26, i == len(ITENS) - 1
            if nova:
                caixa(16, y, meio - 16, 24, c["linha_nova"], raio=4)
            cor = c["linha_nova_texto"] if nova else c["texto"]
            letra(24, y, 130, 24, nome, cor, 12, nova)
            letra(24, y, meio - 100, 24, quantidade, cor, 12, nova, direita)
            letra(24, y, meio - 32, 24, total, cor, 12, nova, direita)
        x = largura - lado - 8
        caixa(x, 62, lado, 56, c["resumo"], c["resumo_borda"])
        letra(x + 10, 66, 80, 16, "Total (R$)", c["resumo_texto"], 11)
        letra(x + 10, 84, 90, 28, "60,00", c["resumo_total"], 22, True)
        letra(x + 100, 66, 70, 16, "Troco (R$)", c["resumo_texto"], 11)
        letra(x + 100, 84, 70, 28, "0,00", c["resumo_troco"], 17, True)
        caixa(x, 126, lado, 34, c["acao"], raio=7)
        letra(x, 126, lado, 34, "Fechar venda (F12)", c["sobre_marca"], 13, True, Qt.AlignmentFlag.AlignHCenter)
        pintor.end()


VENDA_DE_EXEMPLO = (Linha("CERVEJA LATA", "6", 450, 2700), Linha("GELO", "1", 1200, 1200), Linha("REFRIGERANTE 2L", "1", 1100, 1100))


class AmostraCliente(QWidget):
    """A tela do cliente em miniatura, lado a lado: durante a venda e com o caixa parado. Só desenho."""

    ESPACO = 12

    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFixedHeight(190)
        self.setAccessibleName("Amostra da tela do cliente")
        self._desenho, self._vitrine, self._itens = Desenho(), Vitrine(), True

    def sizeHint(self) -> QSize:
        return QSize(620, 190)

    def mostrar(self, vitrine: Vitrine, com_itens: bool) -> None:
        self._vitrine, self._itens = vitrine, com_itens
        self.update()

    def quadros(self) -> list[QRect]:
        largura = min((self.width() - self.ESPACO) // 2, 338)
        return [QRect(i * (largura + self.ESPACO), 0, largura, largura * 9 // 16) for i in range(2)]

    def paintEvent(self, _evento):
        venda = Quadro(fase="venda", com_itens=self._itens, linhas=VENDA_DE_EXEMPLO if self._itens else (), nova=2,
                       total_cent=sum(l.total_cent for l in VENDA_DE_EXEMPLO), titulo="")
        pintor = QPainter(self)
        for area, quadro in zip(self.quadros(), (venda, Quadro())):
            pintor.save()
            pintor.setClipRect(area)
            pintor.translate(area.topLeft())
            self._desenho.pintar(pintor, area.width(), area.height(), quadro, self._vitrine)
            pintor.restore()
        pintor.end()
