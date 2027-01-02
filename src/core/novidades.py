"""O que mudou em cada versão, na linguagem de quem usa. Fonte única: a tela "O que mudou" do caixa, o painel do dono, a central
do fornecedor e as notas do pacote de atualização (tools/publicar_atualizacao.py) leem daqui.

Versão nova que muda algo para quem usa entra no alto de VERSOES, com a data em que saiu. Cada item diz o que a pessoa ganha e
onde fica, sem termo técnico. `onde`:
  caixa    só existe no computador da loja, depois de atualizar;
  painel   o dono vê pelo celular, vale assim que a nuvem é publicada, em qualquer versão do caixa;
  central  só o fornecedor.
`edicoes` vazio vale para todas. `nivel` esconde de quem não alcança a tela (3 = supervisor, 4 = gerente).
"""
from __future__ import annotations

from dataclasses import dataclass

from src.versao import chave, valida

ONDE = ("caixa", "painel", "central")
LIMITE_NOTAS = 1500            # as notas viajam assinadas no pacote e aparecem numa caixa de texto pequena
BOATE, ADEGA, RESTAURANTE, HOTEL, VARIEDADES = "willpdv", "willadega", "willrestaurante", "willhotel", "willvariedades"


@dataclass(frozen=True)
class Item:
    titulo: str
    texto: str
    onde: str = "caixa"
    edicoes: tuple[str, ...] = ()
    nivel: int = 0


@dataclass(frozen=True)
class Versao:
    versao: str
    data: str                  # AAAA-MM-DD
    itens: tuple[Item, ...]


VERSOES: tuple[Versao, ...] = (
    Versao("1.17.0", "2027-01-02", (
        Item("Maquininha ligada ao caixa", "Quem usa a Point do Mercado Pago manda o valor direto para ela, e o pagamento só entra quando "
             "aprova. Só lançar no sistema continua à mão, na mesma tela. Fica em Configurações, Maquininha de cartão."),
        Item("Uma máquina para o Pix e outra para o cartão", "Cada uma na sua conta do Mercado Pago. O caixa manda para a certa conforme a "
             "forma de pagamento, e a devolução volta pela mesma conta.", nivel=3),
        Item("Leve a maquininha até o cliente", "Mande a cobrança, leve a maquininha até a mesa ou o quarto e siga atendendo: o pagamento "
             "entra sozinho na conta certa quando aprovar."),
        Item("Fechamento do cartão mais rápido", "A conferência separa o que a maquininha já confirmou do que foi lançado à mão, para "
             "conferir só o que precisa."),
        Item("Devolver no cartão", "Em Operações, Maquininha, o supervisor devolve o valor ao cliente sem procurar no aplicativo.",
             nivel=3),
        Item("Conta já paga no mapa", "A comanda que já recebeu tudo mostra no cartão dela: Paga, só falta fechar."),
    )),
    Versao("1.16.0", "2027-01-02", (
        Item("Contagem do dia", "O sistema escolhe 5 produtos que parecem errados e pede para contar, sem mostrar o saldo. Dá para contar "
             "com a loja vendendo. Fica em Operações, no caixa, e na tela inicial."),
        Item("O que vai faltar e o que comprar", "A previsão usa a venda de cada dia da semana e diz quando cada produto acaba. A lista de "
             "compra sai para os dias que você escolher, ou para o dinheiro que tem. Fica em Produtos e estoque, Estoque inteligente.",
             nivel=3),
        Item("Dose que baixa a garrafa", "O Raio-x mostra as doses que vendem sem descer a garrafa e liga todas de uma vez, com os ml lidos "
             "do nome. Ele também acerta saldo negativo e mostra combo e produto sem custo.", nivel=4),
        Item("O que o estoque custou", "Em Estoque inteligente, Dinheiro: quanto deixou de vender por falta, o que sumiu entre uma contagem "
             "e outra e o que está parado.", nivel=4),
        Item("Compra pelo QR do cupom", "Pelo celular, aponte a câmera para o cupom da compra: os itens entram no estoque com o custo, e o "
             "que subiu de preço aparece na hora. Também lê a foto da nota. Precisa do caixa na versão 1.16.0.", "painel"),
        Item("Estoque no celular", "O que contar hoje, o que vai faltar e o pedido pronto para o WhatsApp do fornecedor. Loja com dois "
             "caixas vê a soma dos dois. Precisa do caixa na versão 1.16.0.", "painel"),
        Item("Aviso do que vai acabar", "De manhã o celular avisa o que mais vende e acaba até amanhã. Liga e desliga em Avisos no "
             "celular.", "painel"),
    )),
    Versao("1.15.1", "2026-12-31", (
        Item("O caixa com a cara da loja", "A logo cadastrada ocupa a tela de entrada, o alto do caixa e o fundo da venda, e os botões e "
             "o total ficam na cor dela. Quem ainda não tem logo fica no verde."),
        Item("Escolher a cor", "Em Configurações, Aparência, dá para trocar a cor do caixa e ver como fica antes de salvar. Quem preferir "
             "volta às cores de antes.", nivel=4),
        Item("Logo pelo celular", "Na retaguarda, em Configurações, Aparência, escolha a imagem da logo e a cor. O caixa troca em "
             "instantes, sem fechar nada.", nivel=4),
        Item("Comandas com Pix", "A comanda que teve tentativa de Pix ou pedido do autoatendimento volta a poder ser juntada a outra.",
             edicoes=(BOATE, RESTAURANTE)),
    )),
    Versao("1.15.0", "2026-12-31", (
        Item("Consultar preço no F1", "Passe o leitor ou digite o nome e veja o preço, o gelado, o de atacado e o saldo, sem lançar nada "
             "na venda."),
        Item("Venda mais limpa", "A linha do item mostra só o nome e, no atacado, a economia. A conta do preço aparece ao parar o mouse "
             "nela.", edicoes=(ADEGA,)),
        Item("Cadastro pelo leitor", "Passe o produto no leitor: nome, grupo e NCM já vêm preenchidos quando o código é conhecido, e o "
             "preço sai do custo e da margem. Enter salva e chama o próximo. Fica em Produtos, Cadastrar pelo leitor.", nivel=3),
        Item("Completar o cadastro", "Uma lista mostra o que está sem preço, sem custo, sem código de barras, sem NCM ou vendendo abaixo "
             "do custo. Digite direto nela e salve tudo de uma vez. Fica em Produtos, Completar o cadastro.", nivel=3),
        Item("O que é custo e o que é lucro", "O relatório Separação do dinheiro divide as vendas: quanto repõe a mercadoria, quanto foi "
             "de taxa, comissão e despesa e quanto sobrou de lucro.", nivel=4),
        Item("Configurações arrumadas", "Cada opção ficou no seu assunto, com nome curto, busca (Ctrl+F) e um botão só para salvar.",
             nivel=4),
        Item("Atualização na hora certa", "Com o caixa parado e sem venda aberta, o programa avisa, troca de versão em segundos e volta. "
             "Quem estiver usando toca em Agora não."),
        Item("O que mudou", "Depois de cada atualização esta tela conta as novidades. Ela também fica em Atualizações do programa."),
        Item("Loja com mais de um caixa", "Cada caixa vende por conta própria: se um para, o outro continua. As vendas, o estoque e o "
             "lucro de todos se juntam no painel do dono.", nivel=4),
        Item("Separação do dinheiro", "O painel mostra o que das vendas é custo da mercadoria, o que foi taxa, comissão e despesa e o que "
             "é lucro. Venda de produto sem custo fica em A conferir, com a lista do que falta informar.", "painel"),
        Item("Caixas da rede juntos", "Quem tem mais de um caixa vê o estoque somado, o produto com preço diferente e o que falta em "
             "algum deles, com o botão para igualar.", "painel"),
        Item("Aplicativo para Android", "O painel agora tem aplicativo. Abra o painel no navegador do celular Android e toque em Baixar.",
             "painel"),
        Item("Cadastro pelo código de barras", "No produto novo da retaguarda, digite o código de barras: o nome, o grupo e o NCM vêm "
             "sozinhos quando já são conhecidos.", "painel"),
        Item("Marca exclusiva", "A loja que contratou tem o nome, a logo e as cores dela no caixa, no ícone e no painel. Fica na ficha da "
             "loja, em Recursos.", "central"),
        Item("Aplicativo da central", "A central também abre como aplicativo no Android.", "central"),
        Item("Quem já recebeu cada versão", "A tela de atualizações conta quantos caixas estão em cada versão e o que ela trouxe.",
             "central"),
    )),
    Versao("1.14.72", "2026-12-31", (
        Item("Caixa ligado ao outro não trava", "Se o computador principal sai do ar, o segundo caixa solta a tela na hora e volta "
             "sozinho quando ele retorna."),
    )),
    Versao("1.14.71", "2026-12-31", (
        Item("Botões dos mais vendidos", "Os produtos que mais saem ficam em botões ao lado da venda, para lançar com o mouse.",
             edicoes=(ADEGA,)),
        Item("Aviso no celular", "Toque no sino do painel para receber no celular o fechamento do caixa e os alertas da loja.", "painel"),
    )),
    Versao("1.14.70", "2026-12-31", (
        Item("Leitura X e Redução Z com senha", "Só quem tem senha de supervisor ou de ADM tira a parcial e o fechamento."),
        Item("Caixa ao vivo", "Na retaguarda, veja o turno aberto agora e tire a parcial sem ir até a loja.", "painel"),
    )),
    Versao("1.14.69", "2026-12-31", (
        Item("Senha para pagar a garota", "Tem opção própria nas configurações, separada da senha da sangria.", edicoes=(BOATE,),
             nivel=4),
    )),
    Versao("1.14.68", "2026-12-31", (
        Item("Entrar como ADM sem fechar o sistema", "Ctrl+Shift+A abre o menu do ADM e, ao sair, o caixa volta como estava, com o turno "
             "e a venda no lugar."),
    )),
    Versao("1.14.67", "2026-12-30", (
        Item("Quantidade antes de lançar", "O produto escolhido na busca passa pela quantidade. O Enter seguinte lança.",
             edicoes=(ADEGA,)),
    )),
    Versao("1.14.66", "2026-12-30", (
        Item("Trocar de computador ficou simples", "O backup da nuvem abre no computador novo e o caixa continua sendo o mesmo.",
             nivel=4),
    )),
    Versao("1.14.65", "2026-12-30", (
        Item("Copiloto novo", "A conversa com a inteligência artificial ganhou janela nova, aceita foto e PDF e deixa escolher entre "
             "Claude e Gemini."),
    )),
)


def _vale(item: Item, edicao: str, onde: str, nivel: int) -> bool:
    return item.onde == onde and (not item.edicoes or edicao in item.edicoes) and nivel >= item.nivel


def itens(versao: str, edicao: str, onde: str = "caixa", nivel: int = 9) -> list[Item]:
    achada = next((v for v in VERSOES if v.versao == versao), None)
    return [i for i in achada.itens if _vale(i, edicao, onde, nivel)] if achada else []


def entre(antes: str, ate: str, edicao: str, onde: str = "caixa", nivel: int = 9) -> list[tuple[Versao, list[Item]]]:
    """As versões mais novas que `antes` e até `ate`, da mais nova para a mais velha, só com o que interessa a quem lê.
    `antes` vazio ou ilegível: só a `ate` (não despeja a história inteira em quem não se sabe de onde veio)."""
    if not valida(ate):
        return []
    piso = chave(antes) if valida(antes or "") else None
    saida = []
    for v in VERSOES:
        if chave(v.versao) > chave(ate) or (piso is not None and chave(v.versao) <= piso):
            continue
        if piso is None and v.versao != ate:
            continue
        lista = [i for i in v.itens if _vale(i, edicao, onde, nivel)]
        if lista:
            saida.append((v, lista))
    return saida


def historico(ate: str, edicao: str, onde: str = "caixa", nivel: int = 9, limite: int = 12) -> list[tuple[Versao, list[Item]]]:
    """Tudo o que este programa já tem, da versão instalada para trás."""
    if not valida(ate):
        return []
    todas = [(v, [i for i in v.itens if _vale(i, edicao, onde, nivel)]) for v in VERSOES if chave(v.versao) <= chave(ate)]
    return [(v, lista) for v, lista in todas if lista][:limite]


def notas(versao: str, edicao: str) -> str:
    """O texto que vai no pacote assinado: uma linha por novidade do caixa, para quem ainda está na versão anterior."""
    linhas = [f"{i.titulo}: {i.texto}" for i in itens(versao, edicao)]
    texto = ""
    for linha in linhas:
        if len(texto) + len(linha) + 1 > LIMITE_NOTAS:
            break
        texto += ("\n" if texto else "") + linha
    return texto or "Correções e ajustes internos."


def como_dados(lista: list[tuple[Versao, list[Item]]]) -> list[dict]:
    """Para as páginas da nuvem."""
    return [{"versao": v.versao, "data": v.data, "itens": [{"titulo": i.titulo, "texto": i.texto} for i in itens_]}
            for v, itens_ in lista]
