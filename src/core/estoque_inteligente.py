"""As contas do estoque inteligente, sem banco e sem tela: o caixa faz com as vendas dele, a nuvem com a soma dos caixas.

**Previsão.** Cada dia da semana tem um peso (a média dos sete é 1), aprendido com o movimento da loja inteira; cada produto
tem um ritmo, que é a venda dele por dia já descontado o peso do dia. Semana recente vale mais. O que o produto deve vender no
sábado é o ritmo dele vezes o peso do sábado. Conferido com a venda real de duas lojas: em 3 dias, o erro caiu de 73% para 65%
numa loja nova e de 45% para 36% numa com 11 semanas, comparado com a média simples de 30 dias.

**Folga.** Previsão é a média: comprar só ela deixa faltar em metade das semanas. A folga cobre a variação do próprio produto e
a dúvida sobre o ritmo, e na loja com histórico segurou quase 9 em cada 10 semanas.

**Saldo que não fecha.** Saldo negativo não existe na prateleira, e produto que vende todo dia e para de repente com saldo no
sistema costuma ter acabado. Esses vão para a contagem do dia antes dos outros.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Iterable, Mapping, NamedTuple, Sequence

from src.core.erros import ErroNegocio
from src.core.nomes_parecidos import sem_acento

HISTORICO_DIAS = 56                 # oito semanas: quatro sábados não bastam para conhecer um sábado
MEIA_VIDA_SEMANA = 28               # em quantos dias uma semana antiga passa a valer metade no peso dos dias
MEIAS_VIDAS_RITMO = (7, 21)         # o ritmo é a média de um rápido (pega a virada) e um lento (não se assusta com um dia)
DUVIDA_DO_RITMO = 0.20
FOLGA = 1.0                         # desvios acima da média: quase 9 em cada 10 semanas sem faltar
DIAS = ("segunda", "terça", "quarta", "quinta", "sexta", "sábado", "domingo")

# De quantos em quantos dias vale contar de novo, pela importância do produto na venda.
PRAZO_CONTAGEM = {"A": 7, "B": 21, "C": 60}

# Produto que só existe com outro dentro: sem composição, ele ganha um estoque próprio que ninguém consegue contar nem comprar.
DOSE, COMBO = r"DOSES?\b", r"(COMBO|COPAO|BALDE|DRINK|CAIPI\w*)\b"
# Cobrança que virou produto: não tem prateleira.
SERVICO = r"((PRECO|VALOR)\s+)?ADICIONA(L|IS)\b|(TAXAS?|SERVICOS?|COUVERT|INGRESSOS?|ENTRADAS?|FRETE|ALUGUEL)\b"


def comeca(nome: str, padrao: str) -> bool:
    return re.match(padrao, sem_acento(nome).strip()) is not None


def servico(nome: str) -> bool:
    return comeca(nome, SERVICO)


def tem_prateleira(nome: str) -> bool:
    """Falso para dose, combo e cobrança: não se compram nem se contam."""
    return not comeca(nome, f"({DOSE}|{COMBO}|{SERVICO})")


def somar(dia: str, dias: int) -> str:
    return (date.fromisoformat(dia) + timedelta(days=dias)).isoformat()


def entre(de: str, ate: str) -> int:
    return (date.fromisoformat(ate) - date.fromisoformat(de)).days


def semana(dia: str) -> int:
    return date.fromisoformat(dia).weekday()


# ---------------------------------------------------------------- previsão
def pesos_da_semana(movimento: Mapping[str, float], hoje: str) -> tuple[float, ...]:
    """Peso de cada dia da semana (segunda = 0), com média 1. Dia em que a loja não abre conta como zero, então a folga da
    semana pesa pouco ou nada. Hoje fica de fora: ainda não acabou. Com pouca história os dias ficam perto de 1."""
    dias = [d for d in movimento if 0 < entre(d, hoje) <= HISTORICO_DIAS]
    if not dias:
        return (1.0,) * 7
    valor, peso = [0.0] * 7, [0.0] * 7
    for atras in range(1, entre(min(dias), hoje) + 1):
        dia = somar(hoje, -atras)
        w = 0.5 ** ((atras - 1) / MEIA_VIDA_SEMANA)
        valor[semana(dia)] += w * max(float(movimento.get(dia) or 0), 0.0)
        peso[semana(dia)] += w
    media = sum(valor) / sum(peso)
    if media <= 0:
        return (1.0,) * 7
    brutos = [(valor[k] + media) / (peso[k] + 1) / media for k in range(7)]       # uma observação "média" segura o exagero
    ajuste = sum(brutos) / 7
    return tuple(b / ajuste for b in brutos)


class Ritmo(NamedTuple):
    media: float            # unidades por dia, num dia de peso 1
    variancia: float        # de um dia de peso 1
    dias: int               # dias de história que entraram na conta


SEM_RITMO = Ritmo(0.0, 0.0, 0)


def ritmo(vendas: Mapping[str, float], pesos: Sequence[float], hoje: str, desde: str | None = None,
          em_falta: Iterable[str] = ()) -> Ritmo:
    """O ritmo de um produto. `desde`: quando ele começou a ser vendido (produto novo não carrega os dias em que não existia).
    `em_falta`: dias em que ele estava zerado de verdade; não vendeu porque não tinha, então o dia não entra na média."""
    fora = set(em_falta)
    com_venda = [d for d, q in vendas.items() if q and entre(d, hoje) > 0]
    inicio = max(desde or min(com_venda, default=hoje), somar(hoje, -HISTORICO_DIAS))
    dias = [(atras, somar(hoje, -atras)) for atras in range(1, entre(inicio, hoje) + 1)]
    dias = [(atras, d, max(float(vendas.get(d) or 0), 0.0), pesos[semana(d)]) for atras, d in dias if d not in fora]
    if not dias:
        return SEM_RITMO
    medias = []
    for meia in MEIAS_VIDAS_RITMO:
        vendido = sum(0.5 ** ((a - 1) / meia) * q for a, _, q, _ in dias)
        peso = sum(0.5 ** ((a - 1) / meia) * p for a, _, _, p in dias)
        medias.append(vendido / peso if peso > 0 else 0.0)
    media = sum(medias) / len(medias)
    lenta = MEIAS_VIDAS_RITMO[-1]
    erro = sum(0.5 ** ((a - 1) / lenta) * (q - media * p) ** 2 for a, _, q, p in dias)
    base = sum(0.5 ** ((a - 1) / lenta) * max(p, 0.2) for a, _, _, p in dias)
    # Com poucos dias a variação própria engana; o mínimo é o de uma venda ao acaso (variância igual à média).
    return Ritmo(media, max(erro / base if base else 0.0, media), len(dias))


class Dia(NamedTuple):
    dia: str
    esperado: float
    variancia: float


def prever(r: Ritmo, pesos: Sequence[float], hoje: str, dias: int, *, vendido_hoje: float = 0.0,
           movimento: float = 1.0) -> list[Dia]:
    """O que o produto deve vender em cada um dos próximos `dias`, começando pelo que falta vender hoje.
    `movimento`: 1,5 para uma semana 50% mais forte que o normal (feriado, festa, calor)."""
    saida = []
    for i in range(dias):
        dia = somar(hoje, i)
        peso = pesos[semana(dia)] * movimento
        esperado, variancia = r.media * peso, r.variancia * peso
        if i == 0 and esperado > 0:
            falta = max(esperado - vendido_hoje, 0.0)
            variancia *= falta / esperado
            esperado = falta
        saida.append(Dia(dia, esperado, variancia))
    return saida


def somar_dias(listas: Sequence[Sequence[Dia]]) -> list[Dia]:
    """Junta a previsão do mesmo produto em vários caixas da loja."""
    return [Dia(juntos[0].dia, sum(d.esperado for d in juntos), sum(d.variancia for d in juntos)) for juntos in zip(*listas)]


def com_folga(dias: Sequence[Dia], folga: float = FOLGA) -> float:
    """Quanto ter para atravessar esses dias sem faltar, nem numa semana mais forte que a média."""
    media = sum(d.esperado for d in dias)
    return media + folga * math.sqrt(sum(d.variancia for d in dias) + (DUVIDA_DO_RITMO * media) ** 2) if media > 0 else 0.0


def acaba_em(saldo: float, dias: Sequence[Dia], *, folga: bool = False) -> int | None:
    """Em quantos dias o saldo acaba (0 = hoje), ou None se atravessa a lista inteira.
    Com `folga`, o dia em que ele PODE acabar numa semana mais forte que a média."""
    if saldo <= 0:
        return 0
    for i in range(len(dias)):
        gasto = com_folga(dias[:i + 1]) if folga else sum(d.esperado for d in dias[:i + 1])
        if gasto >= saldo - 1e-9 and gasto > 0:
            return i
    return None


def nome_do_dia(hoje: str, dias: int) -> str:
    """0 -> 'hoje', 1 -> 'amanhã', até 6 o nome do dia, depois a data."""
    if dias <= 0:
        return "hoje"
    if dias == 1:
        return "amanhã"
    dia = somar(hoje, dias)
    return DIAS[semana(dia)] if dias <= 6 else f"{dia[8:10]}/{dia[5:7]}"


# ---------------------------------------------------------------- compra
def comprar(saldo: float, a_caminho: float, dias: Sequence[Dia], *, minimo: float = 0.0, fracao: bool = False,
            folga: float = FOLGA) -> float:
    """Quanto comprar para atravessar `dias` com folga, descontando o que há e o que já foi pedido. Nunca deixa passar abaixo do
    estoque mínimo que a loja definiu."""
    falta = max(com_folga(dias, folga), minimo) - max(saldo, 0.0) - max(a_caminho, 0.0)
    if falta <= 1e-9:
        return 0.0
    return round(falta, 3) if fracao else float(math.ceil(falta - 1e-9))


def em_fardos(quantidade: float, por_fardo: int) -> tuple[int, float]:
    """(fardos, unidades) arredondando para cima: 30 unidades de fardo de 12 são 3 fardos, 36 unidades."""
    if por_fardo < 2 or quantidade <= 0:
        return 0, quantidade
    fardos = math.ceil(quantidade / por_fardo - 1e-9)
    return fardos, float(fardos * por_fardo)


# ---------------------------------------------------------------- listas para a tela (caixa) e para a página (nuvem)
class Vendedor(NamedTuple):
    """Como um caixa vende o produto. A loja com dois caixas tem dois vendedores para a mesma prateleira."""
    ritmo: Ritmo
    pesos: Sequence[float]
    vendido_hoje: float = 0.0


@dataclass
class Item:
    """Um produto do jeito que a falta e a compra precisam dele."""
    produto_id: int
    nome: str
    saldo: float
    vendedores: list[Vendedor]
    unidade: str = "UN"
    codigo: str = ""
    minimo: float = 0.0
    custo_cent: int = 0
    valor_dia_cent: int = 0
    duvidoso: bool = False                  # o saldo não merece confiança: conta antes de comprar
    a_caminho: float = 0.0
    fardo: str = ""
    por_fardo: int = 0
    fornecedor_id: int | None = None
    fornecedor: str = ""

    @property
    def media(self) -> float:
        return sum(v.ritmo.media for v in self.vendedores)

    def previsto(self, hoje: str, dias: int, movimento: float = 1.0) -> list[Dia]:
        return somar_dias([prever(v.ritmo, v.pesos, hoje, dias, vendido_hoje=v.vendido_hoje, movimento=movimento)
                           for v in self.vendedores]) if self.vendedores else []


def qtd(valor: float) -> str:
    """24.0 -> '24' e 2.5 -> '2,5'."""
    texto = f"{float(valor or 0):.3f}".rstrip("0").rstrip(".")
    return "0" if texto in ("", "-0") else texto.replace(".", ",")


def _no_dia(hoje: str, dias: int) -> str:
    nome = nome_do_dia(hoje, dias)
    return nome if nome in ("hoje", "amanhã") else f"{'em' if '/' in nome else 'no' if nome in DIAS[5:] else 'na'} {nome}"


def quando_acaba(hoje: str, saldo: float, acaba: int | None, pode: int | None) -> tuple[str, str]:
    """('acaba no sábado', 'pode ser já na sexta'): a data mais provável e a de uma venda forte."""
    if saldo <= 0:
        return "já acabou", ""
    if acaba is None:
        return f"pode acabar {_no_dia(hoje, pode or 0)}", "se a venda for forte"
    return f"acaba {_no_dia(hoje, acaba)}", f"pode ser já {_no_dia(hoje, pode)}" if pode is not None and pode < acaba else ""


def vai_faltar(itens: Iterable[Item], hoje: str, ate: int = 7, movimento: float = 1.0) -> list[dict]:
    """Produtos que acabam nos próximos `ate` dias no ritmo atual, o mais urgente primeiro. Os de saldo duvidoso vão para o fim."""
    saida = []
    for i in itens:
        if i.media <= 0:
            continue
        dias = i.previsto(hoje, ate + 1, movimento)
        acaba, pode = acaba_em(i.saldo, dias), acaba_em(i.saldo, dias, folga=True)
        if acaba is None and pode is None:
            continue
        quando, talvez = quando_acaba(hoje, i.saldo, acaba, pode)
        saida.append({"produto_id": i.produto_id, "nome": i.nome, "unidade": i.unidade, "saldo": i.saldo,
                      "media": round(i.media, 2), "acaba": acaba, "pode": pode, "duvidoso": i.duvidoso,
                      "quando": quando, "talvez": talvez, "valor_dia_cent": i.valor_dia_cent})
    return sorted(saida, key=lambda x: (x["duvidoso"], x["acaba"] if x["acaba"] is not None else 99, x["pode"],
                                        -x["valor_dia_cent"]))


def montar_compra(itens: Sequence[Item], hoje: str, dias: int = 7, prazo: int = 0, movimento: float = 1.0,
                  orcamento_cent: int | None = None, folga: float = FOLGA) -> dict:
    """O que comprar para a loja atravessar `dias` depois que a mercadoria chegar (`prazo` dias). Com orçamento, encurta os dias
    de todos por igual até caber: é melhor ter de tudo até quinta do que só cerveja até domingo. O dinheiro é repartido entre os
    produtos de saldo confiável; quem precisa de contagem continua na lista, fora da conta."""
    for valor, menor, maior, erro in ((dias, 1, 60, "Escolha de 1 a 60 dias de estoque."),
                                      (prazo, 0, 60, "O prazo de entrega vai de 0 a 60 dias."),
                                      (movimento, 0.2, 5, "O movimento esperado vai de 20% a 500% do normal."),
                                      (folga, 0, 3, "Folga inválida.")):
        if isinstance(valor, bool) or not isinstance(valor, (int, float)) or not menor <= valor <= maior:
            raise ErroNegocio(erro)
    if orcamento_cent is not None and orcamento_cent <= 0:
        raise ErroNegocio("Informe quanto há para gastar.")

    def lista(quantos: int) -> list[dict]:
        saida = []
        for i in itens:
            previstos = i.previsto(hoje, prazo + quantos, movimento)
            falta = comprar(i.saldo, i.a_caminho, previstos, minimo=i.minimo, folga=folga)
            if falta <= 0:
                continue
            fardos, unidades = em_fardos(falta, i.por_fardo)
            saida.append({
                "produto_id": i.produto_id, "codigo": i.codigo, "nome": i.nome, "unidade": i.unidade, "saldo": i.saldo,
                "media": round(i.media, 2), "previsto": round(sum(d.esperado for d in previstos), 1),
                "com_folga": round(max(com_folga(previstos, folga), i.minimo), 1), "a_caminho": i.a_caminho,
                "comprar": unidades, "fardos": fardos, "fardo": i.fardo if fardos else "", "por_fardo": i.por_fardo,
                "custo_cent": i.custo_cent, "total_cent": round(i.custo_cent * unidades), "valor_dia_cent": i.valor_dia_cent,
                "fornecedor_id": i.fornecedor_id, "fornecedor": i.fornecedor, "duvidoso": i.duvidoso})
        return sorted(saida, key=lambda x: (x["duvidoso"], x["fornecedor"] == "", x["fornecedor"], -x["valor_dia_cent"], x["nome"]))

    def custa(compras: list[dict]) -> int:
        return sum(c["total_cent"] for c in compras)

    def certos(compras: list[dict]) -> list[dict]:
        return [c for c in compras if not c["duvidoso"]]

    compras, cobre = lista(dias), dias
    if orcamento_cent is not None and custa(certos(compras)) > orcamento_cent:
        menor, maior = 1, dias                       # o maior número de dias que cabe no dinheiro (a conta só cresce com os dias)
        while menor < maior:
            meio = (menor + maior + 1) // 2
            menor, maior = (meio, maior) if custa(certos(lista(meio))) <= orcamento_cent else (menor, meio - 1)
        compras, cobre = lista(menor), menor
        if custa(certos(compras)) > orcamento_cent:  # nem um dia de tudo cabe: entra o que vende mais
            cabem, gasto = [], 0
            for c in sorted(certos(compras), key=lambda c: -c["valor_dia_cent"]):
                if gasto + c["total_cent"] <= orcamento_cent:
                    cabem.append(c)
                    gasto += c["total_cent"]
            compras = cabem + [c for c in compras if c["duvidoso"]]
    return {"itens": compras, "dias": cobre, "pedidos": dias, "total_cent": custa(compras),
            "certo_cent": custa(certos(compras)),      # sem quem precisa de contagem antes
            "sem_custo": sum(not c["custo_cent"] for c in compras), "duvidosos": sum(c["duvidoso"] for c in compras)}


def mensagem_ao_fornecedor(compras: Sequence[dict], data: str, loja: str = "") -> str:
    """O pedido em texto, para colar no WhatsApp do fornecedor: sem custo nem saldo, que não são da conta dele."""
    if not compras:
        raise ErroNegocio("Nenhum produto escolhido.")
    linhas = [f"Pedido{f' de {loja}' if loja else ''}, {data}:"]
    for c in compras:
        unidade = (c.get("unidade") or "un").lower()
        linhas.append(f"- {c['fardos']} x {c['fardo']} ({qtd(c['comprar'])} {unidade})" if c.get("fardos")
                      else f"- {qtd(c['comprar'])} {unidade} de {c['nome']}")
    linhas.append("Pode confirmar o preço e a entrega?")
    return "\n".join(linhas)


# ---------------------------------------------------------------- o que contar
class Situacao(NamedTuple):
    """O que se sabe de um produto na hora de decidir se ele precisa de contagem."""
    saldo: float
    media: float                            # unidades por dia
    valor_dia: float                        # quanto ele vende por dia, em centavos
    classe: str                             # A, B ou C, pela venda
    dias_sem_contar: int | None             # None: nunca foi contado
    diferenca: float = 0.0                  # da última contagem (negativa: faltou)
    dias_parado: int = 0                    # dias de loja aberta, seguidos, sem vender
    acaso: float = 1.0                      # chance de essa parada ser só acaso (ver `chance_de_parar`)
    ja_entrou: bool = True                  # já teve compra, entrada ou contagem


def chance_de_parar(vendas: Mapping[str, float], abertos: Iterable[str], pesos: Sequence[float], hoje: str) -> tuple[int, float]:
    """(dias abertos seguidos sem vender, chance de ser acaso). Olha em quantos dias abertos o produto saía ANTES de parar: quem
    saía em 8 de cada 10 dias e sumiu há três quase nunca é acaso. Sem uma semana de história não arrisca palpite."""
    com_venda = [d for d, q in vendas.items() if q and q > 0 and entre(d, hoje) > 0]
    if not com_venda:
        return 0, 1.0
    ultima = max(com_venda)
    antes = [d for d in abertos if min(com_venda) <= d <= ultima and entre(d, ultima) < 28]
    parado = [d for d in abertos if ultima < d < hoje]
    if len(antes) < 7 or not parado:
        return len(parado), 1.0
    vendia = set(com_venda)
    frequencia = min(sum(d in vendia for d in antes) / len(antes), 0.95)
    return len(parado), (1 - frequencia) ** sum(pesos[semana(d)] for d in parado)      # um sábado parado vale por dois dias fracos


def parou_de_repente(s: Situacao) -> bool:
    """Tem saldo, saía quase todo dia e ficou dias sem sair: a chance de ser acaso é menor que 1%."""
    return s.saldo > 0 and s.dias_parado >= 2 and s.acaso < 0.01


def por_que_contar(s: Situacao) -> tuple[str, int] | None:
    """(motivo, gravidade de 0 a 100) ou None quando o produto está em dia."""
    if s.saldo < 0:
        return "negativo", 100
    if parou_de_repente(s):
        return "parou", 90
    if s.saldo == 0 and s.media > 0 and not s.ja_entrou:
        return "nunca_entrou", 80
    if s.dias_sem_contar is None:
        return ("nunca_contado", 60) if s.media > 0 or s.saldo > 0 else None
    if s.dias_sem_contar < 3:
        return None
    if s.diferenca and s.dias_sem_contar < 30 and abs(s.diferenca) >= max(2.0, s.media):
        return "diferenca", 70
    if s.saldo == 0 and s.media > 0:
        return "zerado", 55
    if s.media > 0 and s.saldo > 30 and s.saldo > 120 * s.media:
        return "demais", 45
    if s.dias_sem_contar >= PRAZO_CONTAGEM[s.classe]:
        return "vencido", 40
    return None


# Com um destes motivos o saldo não merece confiança agora: fica fora da previsão e da conta da compra.
SALDO_ERRADO = ("negativo", "nunca_entrou", "parou")
MOTIVOS = {
    "negativo": "O sistema marca {saldo}: saiu mais do que entrou.",
    "parou": "Saía quase todo dia e está parado há {parado}. Pode ter acabado na prateleira.",
    "nunca_entrou": "Vende e nunca teve entrada nem contagem.",
    "nunca_contado": "Nunca foi contado.",
    "diferenca": "Na última contagem deu {diferenca}. Confira de novo.",
    "zerado": "Está zerado no sistema. Confira se acabou mesmo.",
    "demais": "Pelo sistema dura mais de quatro meses. A quantidade pode ter entrado errada.",
    "vencido": "Última contagem há {dias}.",
}


def explicar(motivo: str, s: Situacao) -> str:
    def dias(n: int) -> str:
        return "1 dia" if n == 1 else f"{n} dias"
    return MOTIVOS[motivo].format(saldo=qtd(s.saldo), parado=dias(s.dias_parado), dias=dias(s.dias_sem_contar or 0),
                                  diferenca=("+" if s.diferenca > 0 else "") + qtd(s.diferenca))


def importancia(valor_dia: float, maior: float) -> float:
    """0,15 a 1: o produto que mais vende vem primeiro, mas quem vende pouco não some da fila."""
    return 0.15 + 0.85 * math.sqrt(min(max(valor_dia, 0.0) / maior, 1.0)) if maior > 0 else 0.15


def classes_abc(valores: Mapping[int, float]) -> dict[int, str]:
    """A: os que somam 80% da venda. B: os próximos 15%. C: o resto e quem não vendeu."""
    total = sum(v for v in valores.values() if v > 0)
    acumulado, saida = 0.0, {}
    for chave, valor in sorted(valores.items(), key=lambda kv: -kv[1]):
        saida[chave] = "C" if valor <= 0 or total <= 0 else "A" if acumulado < 0.80 * total else \
                       "B" if acumulado < 0.95 * total else "C"
        acumulado += max(valor, 0.0)
    return saida


def em_dia(s: Situacao) -> bool:
    """O saldo deste produto merece confiança: foi contado dentro do prazo (com meia folga) e não há sinal contrário."""
    return (s.dias_sem_contar is not None and s.saldo >= 0 and not parou_de_repente(s)
            and s.dias_sem_contar <= PRAZO_CONTAGEM[s.classe] * 1.5)


def conferido(situacoes: Iterable[Situacao]) -> int:
    """Quanto da venda da loja (em %) sai de produtos com o saldo em dia. É a nota do estoque: 0 quando ninguém conta nada."""
    lista = list(situacoes)
    total = sum(max(s.valor_dia, 0.0) for s in lista)
    return round(100 * sum(max(s.valor_dia, 0.0) for s in lista if em_dia(s)) / total) if total > 0 else 0
