"""O desenho da tela do cliente (`src/ui_qt/tela_cliente.py`): pinta um `Quadro` em qualquer tamanho, de um visor de 7" a uma TV em pé.

A janela e a amostra das Configurações usam o mesmo desenho. Aqui não se decide o que aparece: isso é de
`src/controllers/tela_cliente_controller.py`.
"""
from __future__ import annotations

import logging
from collections import OrderedDict

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient

from src.controllers import tela_cliente_controller as dados
from src.controllers.tela_cliente_controller import Linha, Oferta, Quadro
from src.core import formatacao as fmt
from src.core import visual_da_casa
from src.core.cores_da_casa import hexa
from src.ui_qt.painel_mesas import CORES, FONTE

log = logging.getLogger("pdv.tela_cliente")

DEITADA, EM_PE = (1600, 900), (1000, 1500)      # a folha em que tudo é medido; a tela de verdade só muda a escala
ESQUERDA, DIREITA, CENTRO = Qt.AlignmentFlag.AlignLeft, Qt.AlignmentFlag.AlignRight, Qt.AlignmentFlag.AlignHCenter
MEIO = Qt.AlignmentFlag.AlignVCenter
NORMAL, MEDIO, FORTE = QFont.Weight.Normal, QFont.Weight.DemiBold, QFont.Weight.Bold
POR_PAGINA = 6


def pontos_do_qr(texto: str) -> list[list[int]]:
    """As linhas do QR, 1 para ponto escuro."""
    import segno
    return [list(linha) for linha in segno.make(texto, error="m", micro=False).matrix]


class Vitrine:
    """O que passa na tela parada: uma página por promoção e as dos mais pedidos."""

    def __init__(self, promocoes=(), pedidos=(), mensagem: str = "", link: tuple[str, str] = ("", ""), nome: str = "",
                 rodape: str = "", fotos: dict | None = None):
        self.mensagem, self.link, self.nome, self.rodape = mensagem, link, nome, rodape
        self.fotos = fotos or {}
        self.paginas: list[tuple[str, tuple[Oferta, ...]]] = [("promocao", (o,)) for o in promocoes]
        pedidos = tuple(pedidos)
        for i in range(0, len(pedidos), POR_PAGINA):
            if i == 0 or len(pedidos) - i >= 3:                     # uma página com um item sozinho parece erro
                self.paginas.append(("pedidos", pedidos[i:i + POR_PAGINA]))

    def __eq__(self, outra) -> bool:
        return isinstance(outra, Vitrine) and self._partes() == outra._partes()

    def _partes(self) -> tuple:
        return (self.mensagem, self.link, self.nome, self.rodape, self.paginas,
                {produto: foto.cacheKey() for produto, foto in self.fotos.items()})


class Desenho:
    """Pinta um quadro. Não guarda nada da venda: só as cores, a logo e o que é caro refazer (a capa e os pontos do QR)."""

    def __init__(self):
        self._guardados: OrderedDict = OrderedDict()
        self._capa_pronta: tuple = (None, None)
        self.vestir()

    def vestir(self) -> None:
        """A tela do cliente é escura nos dois modos do caixa: destaca o preço e não ofusca a loja à noite."""
        self.cores = {**CORES["escuro"], **visual_da_casa.cores("caixa", "escuro")}
        self.visual = visual_da_casa.logo()
        self.logo = QPixmap()
        if self.visual is not None:
            self.logo.loadFromData(self.visual.png, "PNG")
        self._guardados.clear()
        self._capa_pronta = (None, None)

    # -------------------------------------------------------------- entrada
    def pintar(self, pintor: QPainter, largura: int, altura: int, quadro: Quadro, vitrine: Vitrine, pagina: int = 0) -> None:
        if largura < 40 or altura < 40:
            return
        em_pe = altura > largura * 1.05
        base = EM_PE if em_pe else DEITADA
        self.p, self.u = pintor, min(largura / base[0], altura / base[1])
        self.px = self.u * pintor.device().devicePixelRatioF()              # pontos da tela por unidade da folha
        self.L, self.A = largura / self.u, altura / self.u
        self.vitrine_atual = vitrine
        pintor.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing
                              | QPainter.RenderHint.SmoothPixmapTransform)
        pintor.save()
        pintor.scale(self.u, self.u)
        if quadro.fase == "vitrine":
            self._vitrine(vitrine, pagina, em_pe)
        else:
            pintor.fillRect(QRectF(0, 0, self.L, self.A), QColor(self.cores["fundo"]))
            {"venda": self._venda, "pix": self._pix, "obrigado": self._obrigado}[quadro.fase](quadro, em_pe)
        pintor.restore()

    # -------------------------------------------------------------- peças
    def _guardar(self, chave, fazer):
        if chave not in self._guardados:
            self._guardados[chave] = fazer()
            while len(self._guardados) > 24:
                self._guardados.popitem(last=False)
        self._guardados.move_to_end(chave)
        return self._guardados[chave]

    def _caixa(self, area: QRectF, fundo: str, borda: str = "", raio: float = 26) -> None:
        self.p.setPen(QPen(QColor(borda), 2) if borda else Qt.PenStyle.NoPen)
        self.p.setBrush(QColor(fundo))
        self.p.drawRoundedRect(area.adjusted(1, 1, -1, -1), raio, raio)

    @staticmethod
    def _fonte(tamanho: float, peso=NORMAL) -> QFont:
        fonte = QFont(FONTE)
        fonte.setPixelSize(max(1, round(tamanho)))
        fonte.setWeight(peso)
        return fonte

    def _letra(self, area: QRectF, texto: str, tamanho: float, cor: str, peso=NORMAL, lado=ESQUERDA, minimo: float = 0.62,
               riscado: bool = False) -> float:
        """Uma linha que sempre cabe: encolhe até `minimo` do tamanho e só então corta com reticências. Devolve a largura."""
        fonte = self._fonte(tamanho, peso)
        largura = QFontMetricsF(fonte).horizontalAdvance(texto)
        if largura > area.width() > 0:
            fonte = self._fonte(max(tamanho * area.width() / largura * 0.99, tamanho * minimo), peso)
            texto = QFontMetricsF(fonte).elidedText(texto, Qt.TextElideMode.ElideRight, area.width())
            largura = QFontMetricsF(fonte).horizontalAdvance(texto)
        fonte.setStrikeOut(riscado)
        self.p.setFont(fonte)
        self.p.setPen(QColor(cor))
        self.p.drawText(area, int(lado | MEIO | Qt.TextFlag.TextSingleLine), texto)
        return largura

    def _paragrafo(self, area: QRectF, texto: str, tamanho: float, cor: str, peso=NORMAL, lado=ESQUERDA, topo: bool = False) -> None:
        """Texto que quebra em linhas e encolhe até caber na área."""
        jeito = int(lado | (Qt.AlignmentFlag.AlignTop if topo else MEIO) | Qt.TextFlag.TextWordWrap)
        for escala in (1, 0.88, 0.77, 0.67, 0.58, 0.5):
            fonte = self._fonte(tamanho * escala, peso)
            medida = QFontMetricsF(fonte).boundingRect(QRectF(0, 0, area.width(), 9_999), jeito, texto)
            if medida.height() <= area.height() and medida.width() <= area.width():
                break
        self.p.setFont(fonte)
        self.p.setPen(QColor(cor))
        self.p.drawText(area, jeito, texto)

    def _valor(self, area: QRectF, cent: int, tamanho: float, cor: str, lado=ESQUERDA, suave: str = "", riscado: bool = False) -> float:
        """Um valor em reais com o "R$" pequeno, na mesma linha de base do número. Devolve a largura."""
        numero = fmt.fmt_num(cent)
        while True:
            grande, pequena = self._fonte(tamanho, FORTE), self._fonte(tamanho * 0.42, MEDIO)
            cifra = QFontMetricsF(pequena).horizontalAdvance("R$") + tamanho * 0.14
            inteiro = cifra + QFontMetricsF(grande).horizontalAdvance(numero)
            if inteiro <= area.width() or tamanho < 12:
                break
            tamanho *= max(0.5, area.width() / inteiro * 0.99)
        x = {ESQUERDA: area.left(), DIREITA: area.right() - inteiro, CENTRO: area.center().x() - inteiro / 2}[lado]
        medida = QFontMetricsF(grande)
        base = area.center().y() + medida.capHeight() / 2
        self.p.setPen(QColor(suave or cor))
        self.p.setFont(pequena)
        self.p.drawText(QPointF(x, base), "R$")
        self.p.setPen(QColor(cor))
        self.p.setFont(grande)
        self.p.drawText(QPointF(x + cifra, base), numero)
        if riscado:
            self.p.setPen(QPen(QColor(cor), max(2, tamanho * 0.06)))
            y = base - medida.capHeight() / 2
            self.p.drawLine(QPointF(x - 4, y), QPointF(x + inteiro + 4, y))
        return inteiro

    def _selo(self, x: float, y: float, texto: str, altura: float = 58, lado=ESQUERDA) -> None:
        """Etiqueta cheia na cor da casa."""
        fonte = self._fonte(altura * 0.5, MEDIO)
        largura = QFontMetricsF(fonte).horizontalAdvance(texto) + altura * 0.9
        area = QRectF(x if lado == ESQUERDA else x - largura / 2, y, largura, altura)
        self._caixa(area, self.cores["acao"], raio=altura / 2)
        self._letra(area, texto, altura * 0.5, self.cores["sobre_marca"], MEDIO, CENTRO)

    def _pintar_logo(self, quadro: QRectF, fundo: str, esticar: float = 1.7) -> QRectF:
        """A logo inteira dentro de `quadro`. Fundo quase preto some no da tela; os outros ganham uma placa da cor deles."""
        logo = self.visual
        funde = logo.fundo_escuro()
        preta = logo.fundo == "" and not logo.clara and logo.cor.forca < 0.15
        placa = preta or (logo.fundo.startswith("#") and not funde)
        folga = min(quadro.width(), quadro.height()) * 0.05 if placa else 0
        tamanho = self.logo.size()
        maior = QSize(round(tamanho.width() * esticar / self.px), round(tamanho.height() * esticar / self.px))
        cabe = quadro.adjusted(folga, folga, -folga, -folga).size().toSize()
        tamanho.scale(cabe.boundedTo(maior), Qt.AspectRatioMode.KeepAspectRatio)
        destino = QRectF(0, 0, tamanho.width(), tamanho.height())
        destino.moveCenter(quadro.center())
        if placa:
            self._caixa(destino.adjusted(-folga, -folga, folga, folga), logo.fundo or "#ffffff", raio=20)
        self.p.save()
        if logo.fundo == "foto":
            cantos = QPainterPath()
            cantos.addRoundedRect(destino, 18, 18)
            self.p.setClipPath(cantos, Qt.ClipOperation.IntersectClip)
        if funde:
            self.p.setCompositionMode(QPainter.CompositionMode.CompositionMode_Lighten)
        self.p.drawPixmap(destino, self.logo, QRectF(self.logo.rect()))
        self.p.restore()
        return destino

    def _marca(self, area: QRectF, fundo: str) -> None:
        """A logo da loja ou, sem ela, o nome."""
        if not self.logo.isNull():
            self._pintar_logo(area, fundo)
        else:
            self._paragrafo(area, self.vitrine_atual.nome, min(area.height() * 0.42, 92), self.cores["texto"], FORTE, CENTRO)

    def _qr(self, area: QRectF, texto: str, folga: float = 0.07) -> None:
        """QR desenhado ponto por ponto, nítido em qualquer tamanho, sobre branco."""
        try:
            pontos = self._guardar(texto, lambda: pontos_do_qr(texto))
        except Exception:  # noqa: BLE001 - texto grande demais para um QR
            log.exception("O QR da tela do cliente não pôde ser desenhado.")
            return
        self._caixa(area, "#ffffff", raio=area.width() * 0.05)
        dentro = area.width() * (1 - 2 * folga)
        passo = max(1, int(dentro * self.px / len(pontos))) / self.px   # ponto em pixel inteiro: sem linhas claras entre eles
        inicio_x = round((area.center().x() - passo * len(pontos) / 2) * self.px) / self.px
        inicio_y = round((area.center().y() - passo * len(pontos) / 2) * self.px) / self.px
        self.p.save()
        self.p.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        self.p.setPen(Qt.PenStyle.NoPen)
        self.p.setBrush(QColor("#0b0b0d"))
        for j, linha in enumerate(pontos):
            for i, cheio in enumerate(linha):
                if cheio:
                    self.p.drawRect(QRectF(inicio_x + i * passo, inicio_y + j * passo, passo, passo))
        self.p.restore()

    def _luz(self, area: QRectF, centro: QPointF, raio: float) -> None:
        """O clarão atrás da logo, na cor dela (do laranja ao amarelo, a luz de uma chama)."""
        if self.visual is not None:
            matiz, forca = self.visual.cor.matiz, self.visual.cor.forca
            cor = QColor(hexa(0.74, 0.17 * forca, 58 if 30 <= matiz <= 110 else matiz))
        else:
            cor = QColor(self.cores["acao"])
        luz = QRadialGradient(centro, raio)
        for ponto, opaco in ((0, 74), (0.55, 26), (1, 0)):
            luz.setColorAt(ponto, QColor(cor.red(), cor.green(), cor.blue(), opaco))
        self.p.fillRect(area, luz)

    # -------------------------------------------------------------- venda
    def _venda(self, q: Quadro, em_pe: bool) -> None:
        if not q.com_itens:
            self._so_total(q)
            return
        m = 40
        if em_pe:
            lista = QRectF(m, m, self.L - 2 * m, self.A - 3 * m - 720)
            lado = QRectF(m, lista.bottom() + m, self.L - 2 * m, 720)
        else:
            lado = QRectF(self.L - m - 580, m, 580, self.A - 2 * m)
            lista = QRectF(m, m, lado.left() - 2 * m + 8, self.A - 2 * m)
        self._itens(q, lista)
        self._coluna_do_total(q, lado)

    def _itens(self, q: Quadro, area: QRectF) -> None:
        c = self.cores
        self._caixa(area, c["quadro"], c["quadro_borda"])
        dentro, altura = area.adjusted(18, 18, -18, -18), 92.0
        cabem = max(1, int(dentro.height() // altura))
        nova = q.nova if 0 <= q.nova < len(q.linhas) else len(q.linhas) - 1
        inicio = max(0, len(q.linhas) - cabem)
        if len(q.linhas) > cabem:                           # a linha que acabou de mudar está sempre à vista
            cabem = max(1, int((dentro.height() - 46) // altura))
            inicio = min(max(0, len(q.linhas) - cabem), nova)
        y = dentro.top()
        fora = len(q.linhas) - cabem
        if fora > 0:
            self._letra(QRectF(dentro.left() + 22, y, dentro.width() - 44, 40),
                        f"e mais {fora} {'item' if fora == 1 else 'itens'} nesta compra", 26, c["mudo"])
            y += 46
        for i, linha in enumerate(q.linhas[inicio:inicio + cabem], start=inicio):
            self._linha(linha, QRectF(dentro.left(), y, dentro.width(), altura), i == nova, i > inicio and i - 1 != nova)
            y += altura

    def _linha(self, linha: Linha, area: QRectF, nova: bool, risco: bool) -> None:
        c = self.cores
        if nova:
            self._caixa(area.adjusted(0, 3, 0, -3), c["linha_nova"], raio=16)
        elif risco:
            self.p.setPen(QPen(QColor(c["quadro_borda"]), 1.5))
            self.p.drawLine(QPointF(area.left() + 22, area.top()), QPointF(area.right() - 22, area.top()))
        cor = c["linha_nova_texto"] if nova else c["texto"]
        texto = area.adjusted(22, 0, -22, 0)
        valor = QRectF(texto.right() - 210, area.top(), 210, area.height())
        nome = QRectF(texto.left(), area.top(), texto.width() - 230, area.height())
        varios = linha.quantidade != "1"
        if varios:
            detalhe = QRectF(nome.left(), area.top() + 51, nome.width(), 30)
            self._letra(detalhe, f"{linha.quantidade} × {fmt.fmt_num(linha.unitario_cent)}", 25,
                        c["linha_nova_texto"] if nova else c["suave"])
            nome = QRectF(nome.left(), area.top() + 10, nome.width(), 44)
        self._letra(nome, linha.nome, 33, cor, MEDIO if nova else NORMAL)
        self._letra(valor, fmt.fmt_num(linha.total_cent), 37, cor, FORTE if nova else MEDIO, DIREITA)

    def _coluna_do_total(self, q: Quadro, area: QRectF) -> None:
        c = self.cores
        altura = 300
        total = QRectF(area.left(), area.top(), area.width(), altura)
        self._caixa(total, c["resumo"], c["resumo_borda"])
        dentro = total.adjusted(36, 24, -36, -24)
        self._letra(QRectF(dentro.left(), dentro.top(), dentro.width(), 48), "Total", 36, c["resumo_texto"])
        quantos = len(q.linhas)
        self._letra(QRectF(dentro.left() + 110, dentro.top(), dentro.width() - 110, 48),
                    q.titulo or f"{quantos} {'item' if quantos == 1 else 'itens'}", 28, c["resumo_texto"], lado=DIREITA)
        self._valor(QRectF(dentro.left(), dentro.top() + 54, dentro.width(), dentro.height() - 54), q.total_cent, 146,
                    c["resumo_total"], suave=c["resumo_texto"])
        y = total.bottom() + 22
        for nome, valor in q.ajustes:
            if nome == "Desconto":
                continue                                    # já está em "você economizou"
            faixa = QRectF(area.left() + 14, y, area.width() - 28, 38)
            self._letra(faixa, f"Já com {nome.lower()}", 27, c["suave"])
            self._letra(faixa, fmt.fmt_brl(valor), 27, c["suave"], lado=DIREITA)
            y += 40
        if q.economia_cent:
            self._selo(area.left() if self.L > self.A else area.center().x(), y + 4,
                       f"Você economizou {fmt.fmt_brl(q.economia_cent)}", 64, ESQUERDA if self.L > self.A else CENTRO)
            y += 84
        resto = QRectF(area.left(), y, area.width(), area.bottom() - y)
        if q.pagos:
            self._pagamentos(q, resto)
        elif resto.height() > 150:
            self._rodape_da_venda(resto)

    def _rodape_da_venda(self, area: QRectF) -> None:
        """Sem pagamento ainda: a marca da casa e, se houver, o QR que a loja quer divulgar."""
        endereco, texto = self.vitrine_atual.link
        if endereco and area.height() > 330:
            quadro = QRectF(area.left(), area.bottom() - 178, 178, 178)
            self._qr(quadro, endereco)
            self._paragrafo(QRectF(quadro.right() + 28, quadro.top(), area.width() - 178 - 28, 178),
                            texto or "Aponte a câmera do celular", 32, self.cores["suave"])
            area = area.adjusted(0, 0, 0, -200)
        self._marca(area.adjusted(30, 16, -30, -10), self.cores["fundo"])

    def _pagamentos(self, q: Quadro, area: QRectF) -> None:
        c = self.cores
        fim = 172
        visiveis = q.pagos[-max(1, int((area.height() - fim - 40) // 46)):]
        y = area.bottom() - fim - len(visiveis) * 46 - 14
        for tipo, valor in visiveis:
            faixa = QRectF(area.left() + 14, y, area.width() - 28, 42)
            self._letra(QRectF(faixa.left(), y, faixa.width() - 190, 42), tipo.capitalize(), 30, c["suave"])
            self._letra(faixa, fmt.fmt_brl(valor), 30, c["texto"], MEDIO, DIREITA)
            y += 46
        self._resultado(QRectF(area.left(), area.bottom() - fim, area.width(), fim), q)

    def _resultado(self, area: QRectF, q: Quadro) -> None:
        """Falta ou troco, depois do primeiro pagamento."""
        c = self.cores
        falta = q.falta_cent > 0
        self._caixa(area, c["quadro"] if falta else c["linha_nova"], c["quadro_borda"] if falta else c["acao"])
        dentro = area.adjusted(36, 14, -36, -14)
        nome = "Falta" if falta else "Troco" if q.troco_cent else "Pago"
        cor = c["texto"] if falta else c["linha_nova_texto"]
        self._letra(QRectF(dentro.left(), dentro.top(), dentro.width() * 0.3, dentro.height()), nome, 36, cor)
        self._valor(QRectF(dentro.left() + dentro.width() * 0.3, dentro.top(), dentro.width() * 0.7, dentro.height()),
                    q.falta_cent or q.troco_cent or q.total_cent, 88, cor, DIREITA)

    def _so_total(self, q: Quadro) -> None:
        """Mesa e comanda: quem está atrás na fila não lê o que foi consumido."""
        c = self.cores
        self._luz(QRectF(0, 0, self.L, self.A), QPointF(self.L / 2, self.A * 0.2), self.A * 0.75)
        largura = min(self.L - 160, 1180)
        esquerda, y = (self.L - largura) / 2, 54.0
        self._marca(QRectF(esquerda, y, largura, self.A * 0.2), c["fundo"])
        y += self.A * 0.2 + 34
        fim = 172 if q.pagos else 0
        cartao = QRectF(esquerda, y, largura, self.A - y - 60 - (fim + 26 if fim else 0))
        self._caixa(cartao, c["resumo"], c["resumo_borda"], 34)
        dentro = cartao.adjusted(50, 30, -50, -30)
        self._letra(QRectF(dentro.left(), dentro.top(), dentro.width(), 58), "Total", 44, c["resumo_texto"])
        self._letra(QRectF(dentro.left(), dentro.top(), dentro.width(), 58), q.titulo, 38, c["resumo_texto"], lado=DIREITA)
        incluidos = [f"{nome.lower()} de {fmt.fmt_brl(valor)}" for nome, valor in q.ajustes if nome != "Desconto"]
        baixo = 78 if q.economia_cent or incluidos else 0
        pe = QRectF(dentro.left(), dentro.bottom() - 62, dentro.width(), 62)
        if q.economia_cent:
            self._selo(pe.left(), pe.top(), f"Você economizou {fmt.fmt_brl(q.economia_cent)}", 62)
        if incluidos:
            self._letra(QRectF(pe.center().x() - 60, pe.top(), pe.width() / 2 + 60, 62) if q.economia_cent else pe,
                        "Já com " + " e ".join(incluidos), 30, c["resumo_texto"], lado=DIREITA if q.economia_cent else ESQUERDA)
        self._valor(QRectF(dentro.left(), dentro.top() + 58, dentro.width(), dentro.height() - 58 - baixo), q.total_cent, 250,
                    c["resumo_total"], CENTRO, c["resumo_texto"])
        if fim:
            self._resultado(QRectF(esquerda, self.A - 60 - fim, largura, fim), q)

    # -------------------------------------------------------------- pagamento e despedida
    def _pix(self, q: Quadro, em_pe: bool) -> None:
        c = self.cores
        self._luz(QRectF(0, 0, self.L, self.A), QPointF(self.L * 0.72, self.A * 0.5), self.A * 0.85)
        m = 90
        lado = min(self.A - 2 * m, 700) if not em_pe else min(self.L - 2 * m, 900)
        quadro = QRectF(self.L - m - lado, (self.A - lado) / 2, lado, lado) if not em_pe else QRectF((self.L - lado) / 2, m, lado, lado)
        self._qr(quadro, q.pix) if q.pix else self._caixa(quadro, c["quadro"], c["quadro_borda"])
        texto = (QRectF(m, quadro.top(), quadro.left() - 2 * m, lado) if not em_pe
                 else QRectF(m, quadro.bottom() + 70, self.L - 2 * m, self.A - quadro.bottom() - 70 - m))
        if not em_pe:
            texto.translate(0, max(0, (lado - 610) / 2))            # o texto no meio da altura do QR
        self._letra(QRectF(texto.left(), texto.top(), texto.width(), 80), "Pague com Pix", 62, c["texto"], MEDIO)
        self._valor(QRectF(texto.left(), texto.top() + 92, texto.width(), 170), q.total_cent, 150, c["resumo_troco"],
                    suave=c["suave"])
        y = texto.top() + 306
        for i, passo in enumerate(("Abra o app do seu banco", "Escolha pagar com QR Code", "Confira o nome e pague"), 1):
            bola = QRectF(texto.left(), y, 56, 56)
            self._caixa(bola, c["linha_nova"], c["acao"], 28)
            self._letra(bola, str(i), 28, c["linha_nova_texto"], FORTE, CENTRO)
            self._letra(QRectF(bola.right() + 24, y, texto.width() - 80, 56), passo, 35, c["texto"])
            y += 80
        self._letra(QRectF(texto.left(), y + 24, texto.width(), 50), "Esperando o pagamento", 30, c["suave"])

    def _obrigado(self, q: Quadro, em_pe: bool) -> None:
        c = self.cores
        endereco, legenda = self.vitrine_atual.link
        largura = self.L if em_pe or not endereco else self.L - 520
        meio = largura / 2
        self._luz(QRectF(0, 0, self.L, self.A), QPointF(meio, self.A * 0.3), self.A * 0.9)
        bola = QRectF(meio - 74, self.A * (0.12 if q.troco_cent else 0.2), 148, 148)
        self.p.setPen(Qt.PenStyle.NoPen)
        self.p.setBrush(QColor(c["acao"]))
        self.p.drawEllipse(bola)
        visto = QPainterPath(QPointF(bola.left() + 40, bola.top() + 77))
        visto.lineTo(bola.left() + 65, bola.top() + 101)
        visto.lineTo(bola.left() + 109, bola.top() + 51)
        self.p.setPen(QPen(QColor(c["sobre_marca"]), 13, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        self.p.setBrush(Qt.BrushStyle.NoBrush)
        self.p.drawPath(visto)
        self._paragrafo(QRectF(70, bola.bottom() + 24, largura - 140, 170), dados.DESPEDIDA, 78, c["texto"], MEDIO, CENTRO)
        if q.troco_cent:
            cartao = QRectF(meio - 430, bola.bottom() + 226, 860, 250)
            self._caixa(cartao, c["resumo"], c["resumo_borda"], 32)
            self._letra(QRectF(cartao.left() + 46, cartao.top() + 20, 760, 52), "Seu troco", 40, c["resumo_texto"])
            self._valor(QRectF(cartao.left() + 46, cartao.top() + 70, cartao.width() - 92, 164), q.troco_cent, 150, c["resumo_troco"],
                        suave=c["resumo_texto"])
        elif q.total_cent:
            self._letra(QRectF(70, bola.bottom() + 206, largura - 140, 60), f"Pago {fmt.fmt_brl(q.total_cent)}", 40, c["suave"],
                        lado=CENTRO)
        if endereco:
            lado = 330
            quadro = (QRectF(self.L - 90 - lado, (self.A - lado) / 2 - 50, lado, lado) if not em_pe
                      else QRectF((self.L - lado) / 2, self.A - lado - 200, lado, lado))
            self._qr(quadro, endereco)
            self._paragrafo(QRectF(quadro.left() - 60, quadro.bottom() + 20, lado + 120, 110),
                            legenda or "Aponte a câmera do celular", 32, c["texto"], lado=CENTRO, topo=True)

    # -------------------------------------------------------------- vitrine
    def _vitrine(self, v: Vitrine, pagina: int, em_pe: bool) -> None:
        tela = QRectF(0, 0, self.L, self.A)
        tem = bool(v.paginas)
        if not tem:
            capa, conteudo = tela, QRectF()
        elif em_pe:
            capa = QRectF(0, 0, self.L, self.A * (0.48 if v.link[0] else 0.4))
            conteudo = QRectF(50, capa.bottom() + 10, self.L - 100, self.A - capa.bottom() - 100)
        else:
            capa = QRectF(0, 0, self.L * 0.44, self.A)
            conteudo = QRectF(capa.right() + 10, 60, self.L - capa.right() - 70, self.A - 120)
        self._pintar_capa((tem, em_pe, v.mensagem, v.link, v.nome), lambda: self._capa(v, tela, capa, tem))
        if tem:
            tipo, ofertas = v.paginas[pagina % len(v.paginas)]
            (self._promocao if tipo == "promocao" else self._pedidos)(v, ofertas, conteudo)
            if len(v.paginas) > 1:
                self._bolinhas(QRectF(conteudo.left(), conteudo.bottom() + 14, conteudo.width(), 16), len(v.paginas),
                               pagina % len(v.paginas))
        if v.rodape:
            self._letra(QRectF(40, self.A - 46, capa.width() - 80, 32), v.rodape, 21, self.cores["mudo"],
                        lado=ESQUERDA if em_pe and tem else CENTRO)

    def _pintar_capa(self, chave: tuple, pintar) -> None:
        """A luz e a logo são o que mais custa desenhar e só mudam com a logo ou o texto: ficam prontas numa imagem."""
        tamanho = QSize(round(self.L * self.px), round(self.A * self.px))
        chave = (*chave, tamanho.width(), tamanho.height())
        if self._capa_pronta[0] != chave:
            imagem = QPixmap(tamanho)
            fora, self.p = self.p, QPainter(imagem)
            self.p.setRenderHints(fora.renderHints())
            self.p.scale(self.px, self.px)
            try:
                pintar()
            finally:
                self.p.end()
                self.p = fora
            self._capa_pronta = (chave, imagem)
        pronta = self._capa_pronta[1]
        self.p.drawPixmap(QRectF(0, 0, self.L, self.A), pronta, QRectF(pronta.rect()))

    def _capa(self, v: Vitrine, tela: QRectF, capa: QRectF, com_conteudo: bool) -> None:
        """A logo no seu fundo, com o clarão, a mensagem e o QR da loja."""
        fundo = "#09090b"
        if self.visual is not None and self.visual.fundo_escuro():
            fundo = self.visual.fundo
        self.p.fillRect(tela, QColor(fundo))
        endereco, legenda = v.link
        baixo = 0
        if v.mensagem:
            baixo += 110
        if endereco and com_conteudo:
            baixo += 230
        logo = capa.adjusted(60, 60, -60, -70 - baixo) if com_conteudo else QRectF(
            self.L * 0.18, self.A * 0.1, self.L * 0.64, self.A * 0.62 - (60 if v.mensagem else 0))
        self._luz(tela, logo.center(), max(capa.width() * 0.8, capa.height() * 0.7))
        self._marca(logo, fundo)
        y = logo.bottom() + 14
        if v.mensagem:
            self._paragrafo(QRectF(capa.left() + 50, y, capa.width() - 100, 96), v.mensagem, 38 if com_conteudo else 52,
                            self.cores["texto"], lado=CENTRO)
            y += 110
        if endereco:
            lado = 190 if com_conteudo else 170
            largura = 520
            x = capa.center().x() - largura / 2
            y = y + 10 if com_conteudo else self.A - lado - 70
            self._qr(QRectF(x, y, lado, lado), endereco)
            self._paragrafo(QRectF(x + lado + 26, y, largura - lado - 26, lado), legenda or "Aponte a câmera do celular", 31,
                            self.cores["suave"])

    def _promocao(self, v: Vitrine, ofertas, area: QRectF) -> None:
        c, oferta = self.cores, ofertas[0]
        self._caixa(area, c["quadro"], c["quadro_borda"], 34)
        dentro = area.adjusted(54, 48, -54, -44)
        foto = v.fotos.get(oferta.produto_id)
        self._selo(dentro.left(), dentro.top(), "Promoção", 62)
        if oferta.ate:
            self._letra(QRectF(dentro.left(), dentro.top(), dentro.width(), 62), oferta.ate, 32, c["suave"], lado=DIREITA)
        y, preco = dentro.top() + 84, 250
        if foto is not None and not foto.isNull():
            altura = dentro.height() - 84 - preco - 150
            quadro = QRectF(dentro.left(), y, dentro.width(), max(120, altura))
            tamanho = foto.size()
            tamanho.scale(quadro.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            destino = QRectF(0, 0, tamanho.width(), tamanho.height())
            destino.moveCenter(quadro.center())
            self.p.save()
            cantos = QPainterPath()
            cantos.addRoundedRect(destino, 22, 22)
            self.p.setClipPath(cantos, Qt.ClipOperation.IntersectClip)
            self.p.drawPixmap(destino, foto, QRectF(foto.rect()))
            self.p.restore()
            y = quadro.bottom() + 14
        self._paragrafo(QRectF(dentro.left(), y, dentro.width(), dentro.bottom() - preco - y - 10), oferta.nome, 78, c["texto"], MEDIO)
        base = dentro.bottom() - preco
        self._letra(QRectF(dentro.left(), base, 60, 60), "de", 34, c["mudo"])
        self._valor(QRectF(dentro.left() + 56, base, 360, 60), oferta.de_cent, 50, c["mudo"], riscado=True)
        self._valor(QRectF(dentro.left(), base + 60, dentro.width(), preco - 60), oferta.preco_cent, 190, c["resumo_troco"],
                    suave=c["suave"])
        if oferta.detalhe:
            self._letra(QRectF(dentro.left() + 400, base, dentro.width() - 400, 60), oferta.detalhe, 30, c["suave"], lado=DIREITA)

    def _pedidos(self, v: Vitrine, ofertas, area: QRectF) -> None:
        c = self.cores
        self._caixa(area, c["quadro"], c["quadro_borda"], 34)
        dentro = area.adjusted(48, 38, -48, -30)
        self._letra(QRectF(dentro.left(), dentro.top(), dentro.width(), 66), "Os mais pedidos", 50, c["texto"], MEDIO)
        y = dentro.top() + 84
        altura = min(112, (dentro.bottom() - y) / POR_PAGINA)
        for i, oferta in enumerate(ofertas):
            linha = QRectF(dentro.left(), y + i * altura, dentro.width(), altura)
            if i:
                self.p.setPen(QPen(QColor(c["quadro_borda"]), 1.5))
                self.p.drawLine(linha.topLeft(), linha.topRight())
            x, foto = linha.left(), v.fotos.get(oferta.produto_id)
            if foto is not None and not foto.isNull():
                lado = altura - 22
                quadro = QRectF(x, linha.top() + 11, lado, lado)
                corte = min(foto.width(), foto.height())
                self.p.save()
                cantos = QPainterPath()
                cantos.addRoundedRect(quadro, 14, 14)
                self.p.setClipPath(cantos, Qt.ClipOperation.IntersectClip)
                self.p.drawPixmap(quadro, foto, QRectF((foto.width() - corte) / 2, (foto.height() - corte) / 2, corte, corte))
                self.p.restore()
                x += lado + 24
            preco = self._valor(QRectF(linha.right() - 260, linha.top(), 260, altura), oferta.preco_cent, 50, c["resumo_troco"], DIREITA,
                                c["suave"])
            nome = QRectF(x, linha.top(), linha.right() - x - preco - 26, altura)
            if oferta.detalhe:
                self._letra(QRectF(x, linha.top() + altura * 0.56, nome.width(), 34), oferta.detalhe, 25, c["suave"])
                nome.setHeight(altura * 0.66)
            self._letra(nome, oferta.nome, 36, c["texto"])

    def _bolinhas(self, area: QRectF, quantas: int, atual: int) -> None:
        quantas_cabem = min(quantas, 14)
        x = area.center().x() - quantas_cabem * 13
        self.p.setPen(Qt.PenStyle.NoPen)
        for i in range(quantas_cabem):
            self.p.setBrush(QColor(self.cores["acao"] if i == min(atual, quantas_cabem - 1) else self.cores["borda"]))
            self.p.drawEllipse(QRectF(x + i * 26 + 6, area.top(), 13, 13))
