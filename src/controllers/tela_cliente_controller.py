"""O que a tela do cliente mostra. Só dados: quem desenha é `src/ui_qt/tela_cliente.py`.

A tela fica virada para a fila, então o que não pode aparecer nem chega aqui: `Linha` e `Quadro` não têm campo para observação,
garota, quarto, comissão, custo ou nome de operador. Na mesa e na comanda sai só o total, a não ser que a casa peça os itens.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from src.controllers.mais_vendidos_controller import MaisVendidosController
from src.controllers.produto_controller import ProdutoController
from src.core import edicao
from src.core import formatacao as fmt
from src.core.posicao import nome as nome_posicao
from src.database.conexao import normalizar

LIGADA = "tela_cliente"
ITENS = "tela_cliente_itens"
VITRINE = "tela_cliente_vitrine"
MENSAGEM = "tela_cliente_mensagem"
LINK = "tela_cliente_link"
LINK_TEXTO = "tela_cliente_link_texto"
CHAVES = frozenset((LIGADA, ITENS, VITRINE, MENSAGEM, LINK, LINK_TEXTO))
DESPEDIDA = "Obrigado! Volte sempre."
LIMITE_PROMOCOES, LIMITE_VENDIDOS = 8, 12

# Propaganda de cigarro e de outros produtos de fumo é proibida: ficam fora da vitrine, mesmo entre os mais vendidos.
_NCM_FUMO = ("2401", "2402", "2403", "2404", "854340")
_FUMO = re.compile(r"\b(cigarr\w*|tabac\w*|fumo|charuto\w*|palheiro\w*|narguil\w*|rosh|essencia\w*|vape\w*|pod|seda|dunhill|marlboro"
                   r"|rothmans|carlton|camel|winston|chesterfield|gudang|derby|hollywood|lucky strike|kent|minister)\b", re.I)
# Lançamento de acerto não é produto para anunciar.
_INTERNO = re.compile(r"\b(adicional|acrescimo|taxa|ficha|show|quarto|comissao|a confirmar|teste)\b", re.I)


@dataclass(frozen=True)
class Linha:
    nome: str
    quantidade: str
    unitario_cent: int
    total_cent: int


@dataclass(frozen=True)
class Oferta:
    produto_id: int
    nome: str
    preco_cent: int
    de_cent: int = 0                # o preço cheio, quando é promoção
    ate: str = ""
    detalhe: str = ""               # o preço da gelada e o do atacado, quando existem


@dataclass(frozen=True)
class Quadro:
    """Uma imagem da tela do cliente. Igual ao anterior, a janela nem se repinta."""
    fase: str = "vitrine"           # vitrine, venda, pix ou obrigado
    titulo: str = ""
    linhas: tuple[Linha, ...] = ()
    nova: int = -1                  # a linha que acabou de mudar
    com_itens: bool = True
    total_cent: int = 0
    ajustes: tuple[tuple[str, int], ...] = ()       # serviço, desconto, taxa
    economia_cent: int = 0
    pagos: tuple[tuple[str, int], ...] = ()
    falta_cent: int = 0
    troco_cent: int = 0
    pix: str = ""                   # o copia e cola, que vira o QR


def ligada(banco) -> bool:
    return banco.cfg_bool(LIGADA, False)


def mensagem(banco) -> str:
    return (banco.cfg(MENSAGEM) or "").strip()


_CONVITES = ((("instagram.",), "Siga a gente no Instagram"),
             (("wa.me", "whatsapp."), "Fale com a gente no WhatsApp"),
             (("g.page", "google.", "goo.gl"), "Avalie a gente no Google"))


def montar_link(endereco: str, texto: str = "") -> tuple[str, str]:
    """O que a pessoa digitou -> (endereço que o celular abre, o que está escrito ao lado do QR), ou ("", "")."""
    endereco, texto = (endereco or "").strip(), (texto or "").strip()
    if not endereco:
        return "", ""
    numeros = re.sub(r"\D", "", endereco)
    if endereco.startswith("@"):
        endereco = "https://www.instagram.com/" + endereco[1:].strip()
    elif len(numeros) in (10, 11) and not re.search(r"[A-Za-z/.]", endereco):       # um celular com DDD
        endereco = "https://wa.me/55" + numeros
    elif not re.match(r"[A-Za-z][A-Za-z0-9+.-]*:", endereco):
        endereco = "https://" + endereco
    minusculo = endereco.lower()
    convite = next((frase for partes, frase in _CONVITES if any(p in minusculo for p in partes)), "Aponte a câmera do celular")
    return endereco, texto or convite


def link(banco) -> tuple[str, str]:
    return montar_link(banco.cfg(LINK), banco.cfg(LINK_TEXTO))


def vitrine_escolhida(banco, escolha: str | None = None) -> str:
    """produtos, promocoes ou logo. No automático, boate e hotel não anunciam os mais vendidos: entre eles há show, ficha e
    diária."""
    escolha = ((banco.cfg(VITRINE) if escolha is None else escolha) or "").strip()
    if escolha in ("produtos", "promocoes", "logo"):
        return escolha
    return "produtos" if edicao.atual().perfil in ("adega", "variedades", "hamburgueria") else "promocoes"


def _nome(item: dict) -> str:
    """O nome com os sabores (pizza de duas metades); os adicionais já vêm no nome."""
    sabores = item.get("partes_nomes") or []
    return str(item["nome"]) + (f" ({' / '.join(sabores)})" if sabores else "")


def _quantidade(item: dict) -> str:
    texto = fmt.fmt_qtd_curta(item["quantidade"])
    unidade = str(item.get("unidade") or "").strip().lower()
    return texto if unidade in ("", "un", "und") else f"{texto} {unidade}"


def economia_da_linha(item: dict) -> int:
    """Quanto a promoção ou o atacado tirou do preço cheio nesta linha, pelo retrato que o caixa gravou na venda."""
    retrato = ProdutoController.ler_regra_preco(item)
    if retrato is None or retrato["tipo"] == "bandeira2":
        return 0
    cheio = max(retrato["preco_base_cent"], int(retrato["base"].get("preco_cadastro_cent") or 0))
    inteiro = fmt.mult_cent(cheio + int(item.get("adicionais_cent") or 0), item["quantidade"])
    return max(0, inteiro - item["total_cent"])


def quadro_da_venda(banco, venda: dict | None, itens: list[dict], pagamentos: list[dict], recebendo: bool = False,
                    ultimo_item: int | None = None) -> Quadro:
    """A venda que está no caixa. Mesa e comanda só aparecem na hora de pagar: chamar a comanda para lançar um item não
    mostra a conta de ninguém para a fila. Fiado, entrega, crédito pré-pago e a conta da garota nunca aparecem."""
    if (venda is None or not itens or venda["modalidade"] not in ("balcao", "mesa") or venda.get("garota_quarto")
            or venda.get("prepago")):
        return Quadro()
    balcao = venda["modalidade"] == "balcao"
    if not balcao and not pagamentos and not recebendo:
        return Quadro()
    escolha = banco.cfg(ITENS) or "balcao"
    com_itens = escolha == "sempre" or (escolha == "balcao" and balcao)
    recebido = sum(p["valor_cent"] for p in pagamentos)
    total = int(venda["total_cent"])
    desconto, servico = int(venda["desconto_cent"] or 0), int(venda["servico_cent"] or 0)
    taxa = int(venda["taxa_cent"] or 0) + int(venda["acrescimo_cent"] or 0)
    rodizio = total - sum(int(i["total_cent"]) for i in itens) + desconto - servico - taxa if venda.get("rodizio") else 0
    ajustes = [("Desconto", -desconto), ("Rodízio", max(rodizio, 0)), ("Serviço", servico), ("Taxa", taxa)]
    return Quadro(
        fase="venda", com_itens=com_itens, total_cent=total,
        titulo="" if balcao or venda["modalidade"] != "mesa" else nome_posicao(venda["comanda"], venda["posicao"]),
        linhas=tuple(Linha(_nome(i), _quantidade(i), int(i["preco_unit_cent"]), int(i["total_cent"]))
                     for i in itens) if com_itens else (),
        nova=next((n for n, i in enumerate(itens) if i["id"] == ultimo_item), -1) if com_itens else -1,
        ajustes=tuple((nome, valor) for nome, valor in ajustes if valor),
        economia_cent=sum(economia_da_linha(i) for i in itens) + desconto,
        pagos=tuple((str(p["tipo"]), int(p["valor_cent"])) for p in pagamentos),
        falta_cent=max(total - recebido, 0) if pagamentos else 0,
        troco_cent=max(recebido - total, 0))


def quadro_do_pix(copia_cola: str, valor_cent: int) -> Quadro:
    return Quadro(fase="pix", total_cent=int(valor_cent), pix=copia_cola or "", com_itens=False)


def quadro_de_obrigado(venda: dict) -> Quadro:
    return Quadro(fase="obrigado", total_cent=int(venda.get("total_cent") or 0), com_itens=False,
                  troco_cent=int(venda.get("troco_cent") or 0))


# ------------------------------------------------------------------ vitrine
def _anunciavel(produto: dict) -> bool:
    ncm = re.sub(r"\D", "", str(produto.get("ncm") or ""))
    texto = normalizar(" ".join(str(produto.get(c) or "") for c in ("nome", "subgrupo", "grupo")))
    return not (ncm.startswith(_NCM_FUMO) or _FUMO.search(texto) or _INTERNO.search(normalizar(produto["nome"])))


def _outros_precos(produto: dict, regra: dict, bandeira: dict | None, quando) -> str:
    """O preço anunciado é o do produto natural e avulso; o da gelada e o do atacado vão escritos junto, para ninguém se enganar."""
    partes = []
    gelada = ProdutoController.regra_preco_gelada(produto, quando, bandeira)["preco_cent"]
    if gelada > 0 and gelada != regra["preco_cent"]:
        partes.append(f"gelada {fmt.fmt_num(gelada)}")
    quantos, atacado = float(produto.get("atacado_qtd") or 0), int(produto.get("preco_atacado_cent") or 0)
    if regra["tipo"] != "bandeira2" and quantos > 1 and 0 < atacado < regra["preco_cent"]:
        partes.append(f"levando {fmt.fmt_qtd_curta(quantos)}, sai a {fmt.fmt_num(atacado)} cada")
    return " · ".join(partes)


def _ate_quando(regra: dict) -> str:
    if regra.get("criterio") == "período":
        ano, mes, dia = str(regra["fim"]).split("-")
        return f"até {dia}/{mes}"
    if regra.get("criterio") == "horário":
        hora, minuto = str(regra["fim"]).split(":")[:2]
        return f"até {int(hora)}h" + (minuto if minuto != "00" else "")
    return ""


def promocoes_da_hora(banco, quando=None) -> list[Oferta]:
    """O que está em promoção agora, do maior desconto para o menor. Com a bandeira 2 ligada a promoção do produto que entra
    nela está suspensa e ele não aparece."""
    bandeira, achadas = ProdutoController(banco).bandeira2(), []
    for linha in banco.todos(
            """SELECT p.*, s.nome AS subgrupo, g.nome AS grupo FROM produtos p
               JOIN subgrupos s ON s.id = p.subgrupo_id JOIN grupos g ON g.id = s.grupo_id
               WHERE p.ativo = 1 AND p.preco_cent > 0
                 AND (p.promo_preco_cent > 0 OR p.sem_preco_cent > 0 OR p.hora_preco_cent > 0)"""):
        produto = dict(linha)
        regra = ProdutoController.regra_preco_vigente(produto, quando, bandeira)
        if regra["tipo"] == "promocao" and 0 < regra["preco_cent"] < produto["preco_cent"] and _anunciavel(produto):
            achadas.append(Oferta(int(produto["id"]), str(produto["nome"]), int(regra["preco_cent"]), int(produto["preco_cent"]),
                                  _ate_quando(regra), _outros_precos(produto, regra, bandeira, quando)))
    achadas.sort(key=lambda o: (o.preco_cent / o.de_cent, o.nome))
    return achadas[:LIMITE_PROMOCOES]


def mais_vendidos(banco) -> list[int]:
    """Os produtos mais vendidos, sem os que o caixa escondeu dos botões. Conta 30 dias de venda: quem chama guarda a lista."""
    return [int(p["id"]) for p in MaisVendidosController(banco).lista(LIMITE_VENDIDOS * 2)]


def mais_pedidos(banco, produtos: list[int], quando=None) -> list[Oferta]:
    """A lista com o nome e o preço de agora: preço anunciado é preço cobrado, então ele nunca sai de memória."""
    if not produtos:
        return []
    bandeira, marcas = ProdutoController(banco).bandeira2(), ",".join("?" * len(produtos))
    achados = {int(l["id"]): dict(l) for l in banco.todos(
        f"""SELECT p.*, s.nome AS subgrupo, g.nome AS grupo FROM produtos p
            JOIN subgrupos s ON s.id = p.subgrupo_id JOIN grupos g ON g.id = s.grupo_id
            WHERE p.ativo = 1 AND p.preco_cent > 0 AND p.id IN ({marcas})""", tuple(produtos))}
    saida = []
    for produto in (achados[i] for i in produtos if i in achados):
        if _anunciavel(produto):
            regra = ProdutoController.regra_preco_vigente(produto, quando, bandeira)
            saida.append(Oferta(int(produto["id"]), str(produto["nome"]), int(regra["preco_cent"]),
                                detalhe=_outros_precos(produto, regra, bandeira, quando)))
    return saida[:LIMITE_VENDIDOS]
