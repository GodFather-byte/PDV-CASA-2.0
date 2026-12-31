"""Edição do programa: o mesmo código gera o WillPDV (completo, nasceu boate), o Will Adega (só adega), o Will Restaurante,
o Will Variedades (loja de eletrônicos, utilidades e presentes: balcão, etiqueta com código de barras, sem bebida gelada)
e o Will Hotel.

A edição define a marca (nome, ícone, logotipo), a pasta dos dados no Windows e, na adega, o perfil de operação aplicado na
primeira entrada, as configurações que ficam sempre com o mesmo valor (sem mesas, garotas, portaria, rodízio nem pré-pago) e
o que some das Configurações e do menu por não fazer sentido numa adega.

Qual edição roda: a variável PDV_EDICAO; no executável, o arquivo `edicao.txt` ao lado dele (gravado pelo build); senão o
WillPDV. No código-fonte: `python -m src.app --edicao willadega` (ou `iniciar_will_adega.bat`).
Executável e instalador de cada edição: `python build_pdv.py --edicao willadega` (WillPDV sem a opção).
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path

PADRAO = "willpdv"
VARIAVEL = "PDV_EDICAO"
ARQUIVO = "edicao.txt"

# Configurações da casa noturna e das mesas/comandas: numa edição sem elas, não aparecem em Configurações.
CHAVES_CASA_NOTURNA = frozenset({
    "posicao_padrao", "num_mesas", "num_comandas", "cobra_servico_mesa", "cobra_servico_comanda", "servico_pct",
    "controle_garcom", "comissao_garcom_pct", "tempo_inatividade_min", "pergunta_pessoas", "painel_mesas_fixo",
    "painel_mostra_garotas", "consumacao_minima", "limite_comanda", "consumacao_minima_de", "consumacao_minima_ate",
    "exigir_senha_comissao", "exigir_senha_pagar_comissao", "codigo_comissao", "comissao_em_pontos", "comissao_valor_ponto", "comissao_paga_do_caixa",
    "imprimir_saida_ao_pagar", "codigo_saida", "comissao_na_linha", "imprimir_via_comissao", "comissao_pede_shows",
    "show_valores", "valor_rodizio_pessoa", "porteiro_ativo", "porteiro_porta",
    "quartos_qtd", "quartos_minutos_bloco", "quartos_valor_bloco", "quartos_alerta_min", "quartos_campainhas",
    "quartos_garota_minimo", "quartos_codigo_show", "quartos_pela_comanda", "quartos_tolerancia_min",
    "codigo_consumo_garota",       # a bebida que a garota consumiu, lançada na comanda dela
    "codigo_ficha_sangria",        # dinheiro entregue como ficha na comanda (docs/FICHA_DINHEIRO.md)
})


# As configurações das mesas em si. A adega nasce só no balcão, mas pode ligar as mesas (cliente que consome no local e
# paga na saída): estas aparecem para ela; garçom, serviço em comanda, comissão e o resto da casa noturna continuam fora.
CHAVES_MESAS = frozenset({"posicao_padrao", "num_mesas", "num_comandas", "cobra_servico_mesa", "servico_pct",
                          "tempo_inatividade_min", "painel_mesas_fixo", "limite_comanda"})

# Hotel: só no Will Hotel. Nas outras edições o módulo e as configurações dele não aparecem.
CHAVES_HOTEL = frozenset({"usar_hotel", "hotel_checkin_hora", "hotel_checkout_hora", "hotel_tolerancia_min",
                          "hotel_alerta_min", "hotel_conta_inicio"})

# Pedido online pelo cardápio: só no Will Adega. Na boate o cardápio é só consulta e estas opções não aparecem.
CHAVES_PEDIDO_ONLINE = frozenset({"pedido_online", "pedido_online_whatsapp", "pedido_online_minimo",
                                  "pedido_online_retirada", "pedido_online_pix"})


# Botões dos mais vendidos: só no caixa da adega, onde se usa muito o mouse.
CHAVES_ADEGA = frozenset({"mais_vendidos_caixa"})


@dataclass(frozen=True)
class Edicao:
    chave: str
    nome: str                          # nos títulos e nas mensagens
    marca: str                         # o texto grande no alto do menu
    icone: str                         # arquivo em instalador/ (no executável, junto do programa)
    logotipo: str | None               # imagem no alto do menu (None: só o texto da marca)
    pasta_dados: str                   # %LOCALAPPDATA%\<pasta>: cada edição com os seus dados
    perfil: str | None = None          # perfil de operação aplicado na primeira entrada (PerfilController)
    fixas: dict = field(default_factory=dict)          # configuração -> valor que nunca muda nesta edição
    ocultas: frozenset = frozenset()                   # configurações que não aparecem em Configurações
    menu_oculto: frozenset = frozenset()               # botões do menu principal que não aparecem
    menu_se_ligado: dict = field(default_factory=dict)  # botão -> módulo: o botão só aparece com o módulo ligado
    sufixo_titulo: str = ""            # complemento do título da janela principal
    titulo_entrada: str = "Entrada"    # título da tela de entrada (depois do nome)
    aviso_entrada: str = ""            # faixa de aviso na tela de entrada (vazio: sem aviso)
    executavel: str = "WillPDV"        # nome do .exe e da pasta em dist/ (sem acento nem &: o instalador usa no cmd)
    script_instalador: str = "WillPDV.iss"     # em instalador/ (Inno Setup)

    # Perfis disponíveis dentro da edição; vazio mantém o comportamento de perfil fixo da Adega.
    perfis: frozenset = frozenset()
    padroes: dict = field(default_factory=dict)  # aplicados somente na primeira entrada da edição
    sem_gelada: bool = False           # loja que não vende bebida: preço gelada e casco somem do cadastro, do caixa e da etiqueta
    recebimento_direto: bool = False   # balcão: na primeira entrada sai a taxa do crédito da boate e o recebimento é o direto
    inicio: str = ""                   # tela que abre sozinha depois da entrada ("hotel": a recepção, no lugar do caixa)
    rotulos: dict = field(default_factory=dict)        # botão do menu -> texto próprio desta edição

    def perfil_fixo(self) -> bool:
        return bool(self.perfil and not self.perfis)

    def fora_das_configuracoes(self) -> frozenset:
        return self.ocultas | frozenset(self.fixas) | (frozenset() if self.chave == "willadega" else CHAVES_ADEGA)


EDICOES = {
    "willpdv": Edicao("willpdv", "WillPDV", "WILLPDV", "willpdv.ico", None, "WILL-PDV",
                      ocultas=CHAVES_PEDIDO_ONLINE | CHAVES_HOTEL, menu_oculto=frozenset({"hotel"}),
                      sufixo_titulo=" • Qt piloto", titulo_entrada="Entrada Qt",
                      aviso_entrada="Piloto Qt • Interface em validação"),
    "willadega": Edicao(
        "willadega", "Will Adega", "WILL ADEGA", "willadega.ico", "willadega-logo.png",
        "WILL-ADEGA", perfil="adega",
        fixas={"usar_garotas": "N", "usar_portaria": "N", "usar_rodizio": "N", "usar_prepago": "N", "usar_quartos": "N",
               "porteiro_ativo": "N"},
        ocultas=(CHAVES_CASA_NOTURNA - CHAVES_MESAS) | CHAVES_HOTEL,
        # A tela da cozinha só aparece na adega que serve lanche e porção: com o módulo Cozinha/Bar ligado. O porteiro
        # (conferir na saída se a comanda foi paga) é da casa noturna: a adega com mesas não tem portaria.
        menu_oculto=frozenset({"quartos", "hotel", "porteiro"}), menu_se_ligado={"cozinha": "util_cozinha"},
        recebimento_direto=True,
        executavel="WillAdega", script_instalador="WillAdega.iss"),
    "willvariedades": Edicao(
        "willvariedades", "Will Variedades", "WILL VARIEDADES", "willvariedades.ico", "willvariedades-logo.png",
        "WILL-VARIEDADES", perfil="variedades",
        fixas={"usar_mesas": "N", "usar_garotas": "N", "usar_portaria": "N", "usar_rodizio": "N", "usar_prepago": "N",
               "usar_quartos": "N", "usar_cozinha_bar": "N", "porteiro_ativo": "N"},
        ocultas=CHAVES_CASA_NOTURNA | CHAVES_PEDIDO_ONLINE | CHAVES_HOTEL,
        menu_oculto=frozenset({"cozinha", "quartos", "porteiro", "retornaveis", "hotel"}),
        sem_gelada=True, recebimento_direto=True,
        executavel="WillVariedades", script_instalador="WillVariedades.iss"),
    "willrestaurante": Edicao(
        "willrestaurante", "Will Restaurante", "WILL RESTAURANTE", "willpdv.ico", None,
        "WILL-RESTAURANTE", perfil="hamburgueria",
        perfis=frozenset({"hamburgueria", "pizzaria", "a_la_carte", "rodizio"}),
        padroes={"cardapio_digital": "S", "pedido_online": "S"},
        fixas={"usar_garotas": "N", "usar_portaria": "N", "usar_quartos": "N", "porteiro_ativo": "N",
               "painel_mostra_garotas": "N"},
        ocultas=frozenset(c for c in CHAVES_CASA_NOTURNA if c.startswith(("quartos_", "comissao_", "porteiro_"))
                         or c in {"exigir_senha_comissao", "exigir_senha_pagar_comissao", "codigo_comissao", "imprimir_via_comissao",
                                  "show_valores", "codigo_saida", "imprimir_saida_ao_pagar", "codigo_consumo_garota",
                                  "consumacao_minima", "consumacao_minima_de", "consumacao_minima_ate"})
        | CHAVES_HOTEL,
        menu_oculto=frozenset({"quartos", "porteiro", "hotel"}),
        executavel="WillRestaurante", script_instalador="WillRestaurante.iss"),
    # Hotel e pousada: diárias e uso por horas. A conta de cada estadia é uma comanda (a partir da 500): sem limite de
    # valor, sem serviço nem a inatividade da boate. Mesas continuam para quem tem restaurante.
    "willhotel": Edicao(
        "willhotel", "Will Hotel", "WILL HOTEL", "willpdv.ico", None,
        "WILL-HOTEL", perfil="hotel",
        padroes={"num_comandas": "999", "limite_comanda": "0", "tempo_inatividade_min": "0", "posicao_padrao": "comanda",
                 "consumacao_minima": "0"},
        fixas={"usar_hotel": "S", "usar_garotas": "N", "usar_portaria": "N", "usar_quartos": "N", "usar_rodizio": "N",
               "usar_prepago": "N", "porteiro_ativo": "N", "painel_mostra_garotas": "N"},
        ocultas=frozenset(c for c in CHAVES_CASA_NOTURNA if c.startswith(("quartos_", "comissao_", "porteiro_",
                                                                             "consumacao_minima"))
                          or c in {"exigir_senha_comissao", "exigir_senha_pagar_comissao", "codigo_comissao", "imprimir_via_comissao", "show_valores",
                                   "codigo_saida", "imprimir_saida_ao_pagar", "limite_comanda", "tempo_inatividade_min",
                                   "posicao_padrao", "codigo_consumo_garota"}),
        # O hotel vê só o que é de hotel: a recepção abre sozinha e o caixa fica para receber a conta (cupom, NFC-e, turno).
        menu_oculto=frozenset({"quartos", "porteiro", "cozinha", "retornaveis", "promocoes", "composicao",
                               "importar_produtos", "devolucoes", "contagem", "alertas", "tutorial_venda"}),
        inicio="hotel",
        rotulos={"hotel": "Recepção do hotel", "caixa": "Caixa • receber contas e turno",
                 "produtos": "Produtos, consumo e frigobar", "relatorio_vendas": "Recebimentos • relatório",
                 "inicio": "Visão geral do hotel"},
        executavel="WillHotel", script_instalador="WillHotel.iss"),
}


def _do_arquivo() -> str:
    """No executável, a edição gravada pelo build ao lado do .exe (ou dentro do pacote)."""
    if not getattr(sys, "frozen", False):
        return ""
    for pasta in (Path(sys.executable).resolve().parent, Path(getattr(sys, "_MEIPASS", "") or ".")):
        arquivo = pasta / ARQUIVO
        if arquivo.is_file():
            return arquivo.read_text(encoding="utf-8").strip()
    return ""


def atual() -> Edicao:
    """A edição em uso. Nome desconhecido é erro: rodar a edição errada abriria a pasta de dados de outra."""
    chave = (os.environ.get(VARIAVEL) or _do_arquivo() or PADRAO).strip().lower()
    if chave not in EDICOES:
        raise ValueError(f"Edição desconhecida: {chave!r}. Use uma de: {', '.join(EDICOES)}.")
    return EDICOES[chave]


def ocultas_na_loja(chave: str, usa_mesas: bool = True) -> frozenset:
    """As configurações que não existem para uma loja: as que a edição dela não tem e, com as mesas desligadas, as das
    mesas (número de mesas e comandas, serviço, limite da comanda). É a mesma lista no caixa, na retaguarda da nuvem e
    no copiloto: o que a loja não usa não aparece em lugar nenhum. Edição desconhecida vale como o WillPDV."""
    ed = EDICOES.get((chave or "").strip().lower(), EDICOES[PADRAO])
    fora = ed.fora_das_configuracoes()
    return fora if usa_mesas else fora | CHAVES_MESAS


def ocultas_agora(banco) -> frozenset:
    """`ocultas_na_loja` para a edição em uso e o banco deste caixa."""
    return ocultas_na_loja(atual().chave, banco.cfg_bool("usar_mesas", True))


def pasta_recursos() -> Path:
    """Onde ficam o ícone e o logotipo: no executável, dentro do pacote; no código-fonte, a pasta instalador/."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "") or Path(sys.executable).resolve().parent)
    return Path(__file__).resolve().parents[2] / "instalador"


def preparar(banco, operador_id: int | None = None) -> list[dict]:
    """Deixa o banco do jeito da edição. Na primeira entrada desta edição aplica o perfil dela (o que o dono ajustar depois
    continua); as configurações fixas voltam ao valor da edição a cada entrada. Devolve o que o perfil mudou."""
    ed = atual()
    mudancas: list[dict] = []
    if ed.perfil and banco.cfg("edicao") != ed.chave:
        from src.controllers.perfil_controller import PerfilController
        mudancas = PerfilController(banco, operador_id).aplicar(ed.perfil)
        for chave, valor in ed.padroes.items():
            banco.cfg_set(chave, valor)
        banco.cfg_set("edicao", ed.chave)
    for chave, valor in ed.fixas.items():
        if banco.cfg(chave) != valor:
            banco.cfg_set(chave, valor)
    if ed.recebimento_direto and banco.cfg(AJUSTE_ADEGA) != "S":
        _ajustar_recebimento_da_adega(banco)
    return mudancas


AJUSTE_ADEGA = "adega_recebimento_simples"
TAXA_CREDITO_DA_BOATE = 500


def _ajustar_recebimento_da_adega(banco) -> None:
    """Uma única vez em cada loja de balcão (adega ou variedades, nova ou já instalada): a taxa de R$ 5,00 do crédito é costume da boate e sai das formas
    de pagamento (um acréscimo de outro valor foi o dono quem pôs e fica); e o recebimento passa a ser o direto. Depois
    disso o dono manda: pode pôr a taxa de volta em Tipos de Pagamento e desligar o recebimento direto em Configurações."""
    banco.executar("UPDATE tipos_pagamento SET acrescimo_cent = 0 WHERE acrescimo_cent = ?", (TAXA_CREDITO_DA_BOATE,))
    banco.cfg_set("pagamento_direto", "S")
    banco.cfg_set(AJUSTE_ADEGA, "S")
