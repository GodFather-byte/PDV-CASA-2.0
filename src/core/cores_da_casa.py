"""A cor da casa: as cores do caixa inteiro a partir de uma só, a escolhida nas Configurações ou a que mais aparece na logo.

A receita é a do visual da E&A Superações: fundo quase preto, uma cor forte nos botões, uma de apoio no total e no campo em uso,
e o verde só para "certo". Claridade e saturação são as medidas lá; muda o matiz. As contas são em OKLCH porque nele duas cores
com a mesma claridade parecem igualmente claras: com HSL o amarelo sairia berrante e o azul apagado.

Qualquer cor serve: `_legivel` escurece ou clareia até a letra dar para ler (`tests/test_visual_da_casa.py` confere o círculo todo).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from functools import lru_cache


@dataclass(frozen=True)
class Cor:
    matiz: float                        # 0 a 360, no círculo do OKLCH (25 vermelho, 85 dourado, 155 verde, 257 azul)
    forca: float = 1.0                  # 0 é cinza; 1 é a cor cheia


# chave guardada em `cor_da_casa` -> (nome na tela, cor). "auto" e "classica" são tratadas em src/core/visual_da_casa.py.
PRONTAS = {
    "verde": ("Verde", Cor(160)),
    "azul": ("Azul", Cor(257)),
    "roxo": ("Roxo", Cor(298)),
    "rosa": ("Rosa", Cor(355)),
    "vermelho": ("Vermelho", Cor(26)),
    "laranja": ("Laranja", Cor(56)),
    "dourado": ("Dourado", Cor(85)),
    "prata": ("Prata", Cor(265, 0.05)),
}
CLARO_NO_BOTAO = (40, 205)              # do laranja ao ciano o botão é claro com letra escura; nas outras, forte com letra branca
VERDES = (115, 205)                     # no fundo branco, o verde claro ficaria berrante: ali ele também é forte com letra branca
FRACA = 0.15                            # abaixo disto a cor é um cinza


# ------------------------------------------------------------------ OKLCH <-> #rrggbb
def _linear(valor: float) -> float:
    return valor / 12.92 if valor <= 0.04045 else ((valor + 0.055) / 1.055) ** 2.4


def _gama(valor: float) -> float:
    return 12.92 * valor if valor <= 0.0031308 else 1.055 * valor ** (1 / 2.4) - 0.055


def medir(r: int, g: int, b: int) -> tuple[float, float, float]:
    """(claridade 0 a 1, saturação, matiz em graus) de uma cor da tela."""
    r, g, b = (_linear(v / 255) for v in (r, g, b))
    l = (0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b) ** (1 / 3)
    m = (0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b) ** (1 / 3)
    s = (0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b) ** (1 / 3)
    x = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s
    y = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s
    return (0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s, math.hypot(x, y), math.degrees(math.atan2(y, x)) % 360)


def _rgb(claridade: float, saturacao: float, matiz: float) -> tuple[float, float, float]:
    x, y = (saturacao * f(math.radians(matiz)) for f in (math.cos, math.sin))
    l = (claridade + 0.3963377774 * x + 0.2158037573 * y) ** 3
    m = (claridade - 0.1055613458 * x - 0.0638541728 * y) ** 3
    s = (claridade - 0.0894841775 * x - 1.2914855480 * y) ** 3
    return (4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s,
            -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
            -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s)


def hexa(claridade: float, saturacao: float, matiz: float) -> str:
    """A cor em #rrggbb. O que a tela não consegue mostrar perde saturação, nunca claridade: é dela que depende a leitura."""
    while True:
        partes = _rgb(claridade, saturacao, matiz)
        if saturacao <= 0 or all(-0.0005 <= p <= 1.0005 for p in partes):
            break
        saturacao = max(0.0, saturacao - 0.004)
    return "#" + "".join(f"{round(255 * _gama(min(1.0, max(0.0, p)))):02x}" for p in partes)


def _luz(cor: str) -> float:
    r, g, b = (_linear(int(cor[i:i + 2], 16) / 255) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contraste(a: str, b: str) -> float:
    """O da WCAG, de 1 (iguais) a 21 (preto no branco). Letra comum precisa de 4,5."""
    claro, escuro = sorted((_luz(a), _luz(b)), reverse=True)
    return (claro + 0.05) / (escuro + 0.05)


def _legivel(claridade: float, saturacao: float, matiz: float, fundo: str, minimo: float, passo: float) -> str:
    """A cor pedida, clareada (passo positivo) ou escurecida até ter o contraste `minimo` com o fundo."""
    cor = hexa(claridade, saturacao, matiz)
    while contraste(cor, fundo) < minimo and 0 < claridade < 1:
        claridade = min(1.0, max(0.0, claridade + passo))
        cor = hexa(claridade, saturacao, matiz)
    return cor


# ------------------------------------------------------------------ a receita
def _entre(matiz: float, pontos) -> float:
    """O valor na reta entre dois pontos (matiz, valor)."""
    for (a, va), (b, vb) in zip(pontos, pontos[1:]):
        if a <= matiz <= b:
            return va + (vb - va) * (matiz - a) / (b - a)
    return pontos[-1][1]


def botao_claro(cor: Cor) -> bool:
    return cor.forca < FRACA or CLARO_NO_BOTAO[0] <= cor.matiz <= CLARO_NO_BOTAO[1]


def _botao(cor: Cor, escuro: bool) -> tuple[str, str, str]:
    """(botão principal, a letra dele, o botão com o mouse em cima)."""
    if cor.forca < FRACA:
        return hexa(0.93, 0.006, cor.matiz), "#15161a", hexa(1.0 if escuro else 0.86, 0.006, cor.matiz)
    if botao_claro(cor) and (escuro or not VERDES[0] <= cor.matiz <= VERDES[1]):
        claridade = _entre(cor.matiz, ((40, 0.72), (56, 0.755), (85, 0.814), (110, 0.83), (150, 0.80), (205, 0.79)))
        letra = hexa(0.20, 0.039 * cor.forca, cor.matiz)
        return (_legivel(claridade, 0.165 * cor.forca, cor.matiz, letra, 5, 0.01), letra,
                _legivel(claridade + (0.065 if escuro else -0.055), 0.148 * cor.forca, cor.matiz, letra, 5, 0.01))
    saturacao = (0.13 if VERDES[0] <= cor.matiz <= VERDES[1] else 0.22) * cor.forca
    return (_legivel(0.62, saturacao, cor.matiz, "#ffffff", 4.7, -0.01), "#ffffff",
            _legivel(0.54, saturacao, cor.matiz, "#ffffff", 5.8, -0.01))


@lru_cache(maxsize=32)
def paleta(cor: Cor, apoio: Cor | None = None) -> dict:
    """{"tema": {"escuro": {...}, "claro": {...}}, "caixa": {...}}, com os nomes de `tema._CORES` e `painel_mesas.CORES`.

    `apoio` é a segunda cor da logo (o azul da E&A): pinta o total, o campo em uso e a seleção. Sem ela, a própria cor."""
    uma_so, apoio = apoio is None, apoio or cor
    # O cinza leva só um fio da cor: com tom quente em excesso (do vermelho ao amarelo) ele viraria cor de barro.
    fio = (0.3 + 0.7 * apoio.forca) * (0.85 if 140 < apoio.matiz < 330 else 0.5)

    def cinza(claridade, saturacao):                       # fundos e bordas
        return hexa(claridade, saturacao * fio, apoio.matiz)

    def letra(claridade, saturacao):
        return hexa(claridade, saturacao * min(1.0, 0.3 + cor.forca), cor.matiz)

    def forte(claridade, saturacao):
        return hexa(claridade, saturacao * cor.forca, cor.matiz)

    def de_apoio(claridade, saturacao):
        return hexa(claridade, saturacao * apoio.forca, apoio.matiz)

    tema, caixa = {}, {}
    # O total é o mesmo quadro escuro nos dois modos: é o número que o cliente lê do outro lado do balcão. Ele vem na cor da casa
    # só quando ela é clara e não é verde: verde ao lado é o troco, e os dois não podem parecer a mesma coisa.
    na_cor = botao_claro(cor) and cor.forca >= FRACA and not VERDES[0] <= cor.matiz <= VERDES[1]
    quadro_do_total = {
        "resumo": de_apoio(0.256, 0.073), "resumo_borda": de_apoio(0.478, 0.13), "resumo_texto": de_apoio(0.886, 0.04),
        "resumo_total": forte(0.89, 0.145) if na_cor else forte(0.985, 0.010), "resumo_troco": "#8ff0b5"}

    acao, sobre, na_acao = (lambda b: (b[0], b[2], b[1]))(_botao(cor, True))
    painel = cinza(0.197, 0.009)
    destaque = _legivel(0.80 if uma_so else 0.775, 0.12 * apoio.forca, apoio.matiz, painel, 6, 0.01)
    selecao = de_apoio(0.352, 0.10)
    tema["escuro"] = {
        "fundo": cinza(0.146, 0.006), "painel": painel, "campo": cinza(0.170, 0.008), "controle": cinza(0.259, 0.014),
        "sobre": cinza(0.321, 0.019), "borda": cinza(0.329, 0.019), "borda_forte": cinza(0.522, 0.024),
        "texto": letra(0.962, 0.012), "suave": letra(0.796, 0.020), "acao": acao, "sobre_acao": sobre, "texto_acao": na_acao,
        "destaque": destaque, "selecao": selecao, "texto_selecao": de_apoio(0.965, 0.018), "linha_par": cinza(0.198, 0.010),
        "inativo": letra(0.661, 0.013), "fundo_inativo": cinza(0.224, 0.012), "alerta": "#ffb454", "perigo": "#ff9d98",
        "borda_perigo": "#98504d", "fundo_perigo": "#40211f"}
    caixa["escuro"] = {
        "fundo": cinza(0.146, 0.006), "quadro": cinza(0.193, 0.009), "quadro_borda": cinza(0.325, 0.019),
        "campo": cinza(0.170, 0.008), "cartao": cinza(0.242, 0.014), "cartao2": cinza(0.301, 0.018), "borda": cinza(0.461, 0.022),
        "texto": letra(0.962, 0.012), "suave": letra(0.796, 0.020), "mudo": letra(0.716, 0.018), "azul": "#7dbaff",
        "verde": "#6fdc97", "ambar": "#ffb454", "vermelho": "#ff9a98", "rosa": "#efacd1", "acao": acao, "sobre_marca": na_acao,
        "sobre_botao": sobre, "selecao": selecao, "foco": destaque,
        "detalhe": _legivel(0.814, 0.15 * cor.forca, cor.matiz, painel, 6, 0.01),
        "linha_nova": forte(0.296, 0.055), "linha_nova_texto": forte(0.881, 0.13), **quadro_do_total}

    acao, sobre, na_acao = (lambda b: (b[0], b[2], b[1]))(_botao(cor, False))
    if cor.forca < FRACA:                                  # no branco, o botão prata sumiria: fica grafite
        acao, sobre, na_acao = "#26282e", "#3a3d45", "#ffffff"
    branco, linha_nova = "#ffffff", forte(0.949, 0.05)
    selecao = de_apoio(0.915, 0.04)
    tema["claro"] = {
        "fundo": cinza(0.964, 0.006), "painel": branco, "campo": branco, "controle": cinza(0.943, 0.009),
        "sobre": cinza(0.897, 0.014), "borda": cinza(0.839, 0.019), "borda_forte": cinza(0.627, 0.024),
        "texto": cinza(0.200, 0.014), "suave": cinza(0.451, 0.022), "acao": acao, "sobre_acao": sobre, "texto_acao": na_acao,
        "destaque": _legivel(0.45, 0.14 * apoio.forca, apoio.matiz, branco, 6, -0.01), "selecao": selecao,
        "texto_selecao": _legivel(0.317, 0.10 * apoio.forca, apoio.matiz, selecao, 6, -0.01), "linha_par": cinza(0.973, 0.006),
        "inativo": cinza(0.494, 0.018), "fundo_inativo": cinza(0.928, 0.010), "alerta": "#85490b", "perigo": "#9c302e",
        "borda_perigo": "#c39189", "fundo_perigo": "#f9e5dd"}
    caixa["claro"] = {
        "fundo": cinza(0.964, 0.006), "quadro": branco, "quadro_borda": cinza(0.861, 0.018), "campo": branco,
        "cartao": cinza(0.973, 0.007), "cartao2": cinza(0.931, 0.012), "borda": cinza(0.697, 0.024),
        "texto": cinza(0.200, 0.014), "suave": cinza(0.451, 0.022), "mudo": cinza(0.507, 0.022), "azul": "#124a9e",
        "verde": "#11694f", "ambar": "#85490b", "vermelho": "#a33437", "rosa": "#913969", "acao": acao, "sobre_marca": na_acao,
        "sobre_botao": sobre, "selecao": selecao,
        "foco": _legivel(0.45, 0.14 * apoio.forca, apoio.matiz, branco, 5, -0.01),
        "detalhe": _legivel(0.47, 0.12 * cor.forca, cor.matiz, branco, 5, -0.01),
        "linha_nova": linha_nova, "linha_nova_texto": _legivel(0.419, 0.10 * cor.forca, cor.matiz, linha_nova, 6, -0.01),
        **quadro_do_total}
    return {"tema": tema, "caixa": caixa}


# ------------------------------------------------------------------ a cor da logo
def da_logo(cores_da_imagem) -> tuple[Cor, Cor | None]:
    """A cor principal e a de apoio de uma logo, a partir de [(quantas vezes aparece, (r, g, b)), ...].

    Preto, branco e cinza não contam; logo sem cor nenhuma dá a prata. Com duas cores bem diferentes, a luminosa (do laranja ao
    ciano) vai para os botões e a outra para o total: no fundo escuro é ela que salta aos olhos."""
    faixas = [0.0] * 36                                    # o círculo em fatias de 10 graus
    soma_forca = [0.0] * 36
    vistos = 0
    for vezes, (r, g, b) in cores_da_imagem:
        vistos += vezes
        claridade, saturacao, matiz = medir(r, g, b)
        if saturacao < 0.05 or not 0.2 < claridade < 0.98:
            continue
        peso = vezes * saturacao
        faixas[int(matiz // 10) % 36] += peso
        soma_forca[int(matiz // 10) % 36] += peso * saturacao
    if not vistos or sum(faixas) < 0.004 * vistos:
        return PRONTAS["prata"][1], None
    alisadas = [faixas[i - 1] * 0.6 + faixas[i] + faixas[(i + 1) % 36] * 0.6 for i in range(36)]

    def no_pico(i: int) -> Cor:
        perto = [(k, faixas[(i + k) % 36]) for k in (-1, 0, 1)]
        total = sum(p for _, p in perto) or 1.0
        centro = i * 10 + 5 + 10 * sum(k * p for k, p in perto) / total
        saturacao = sum(soma_forca[(i + k) % 36] for k in (-1, 0, 1)) / total
        # O dourado de logo é um degradê cheio de marrom e bege: pela média, o botão sairia bege.
        menor = 0.92 if 60 <= centro % 360 <= 105 else 0.7
        return Cor(round(centro % 360, 1), round(min(1.0, max(menor, saturacao / 0.12)), 2))

    primeira = max(range(36), key=alisadas.__getitem__)
    longe = [i for i in range(36) if min((i - primeira) % 36, (primeira - i) % 36) >= 6]
    segunda = max(longe, key=alisadas.__getitem__)
    principal = no_pico(primeira)
    if alisadas[segunda] < 0.22 * alisadas[primeira]:
        return principal, None
    outra = no_pico(segunda)
    if botao_claro(outra) and not botao_claro(principal):
        return outra, principal
    return principal, outra
