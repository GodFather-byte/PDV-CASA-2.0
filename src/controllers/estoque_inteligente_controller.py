"""O estoque inteligente da loja: o que contar hoje, o que vai faltar, o que comprar, o que sumiu e o que está errado no cadastro.

As contas ficam em `core/estoque_inteligente.py`; aqui é a leitura deste banco e o que se faz com o resultado. Consultar não
grava nada, fora a lista do dia da contagem (`contagem_do_dia`), que precisa ser a mesma a noite inteira. Nenhum saldo muda
sozinho: só com uma contagem confirmada, pelas mesmas regras de `EstoqueController`.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field
from functools import cached_property, lru_cache

from src.controllers.estoque_controller import EstoqueController, parados
from src.controllers.produto_controller import ProdutoController
from src.controllers.relatorio_vendas import virada_dia
from src.core import estoque_inteligente as ei
from src.core import formatacao as fmt
from src.core.custo_lucro import custo_vigente
from src.core.erros import ErroNegocio
from src.database.conexao import normalizar

ACERTO_NEGATIVOS = "Acerto dos negativos"
# Produto cujo saldo já foi dito por alguém (compra, entrada ou contagem). O acerto dos negativos não conta: ninguém olhou a prateleira.
JA_ENTROU = f"""SELECT j.produto_id FROM itens_estoque j JOIN lancamentos_estoque k ON k.id = j.lancamento_id
                WHERE j.aplicado = 1 AND k.tipo IN ('compra','entrada','inicial','contagem')
                  AND COALESCE(k.descricao, '') <> '{ACERTO_NEGATIVOS}'"""
MINIMO_PARA_AVISAR = 5                  # loja que controla menos produtos que isto não precisa de contagem do dia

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


# Produto que só existe com outro dentro: sem composição, ele ganha um estoque próprio que ninguém consegue contar nem comprar.
DOSE, COMBO = r"DOSES?\b", r"(COMBO|COPAO|BALDE|DRINK|CAIPI\w*)\b"


def q(valor: float) -> str:
    return fmt.fmt_qtd_curta(valor)


def _comeca(nome: str, padrao: str) -> bool:
    return re.match(padrao, normalizar(nome).upper()) is not None


def _dias(n: int) -> str:
    return "1 dia" if n == 1 else f"{n} dias"


@dataclass
class Produto:
    id: int
    codigo: str
    barras: str
    nome: str
    unidade: str
    grupo: str
    saldo: float
    minimo: float
    custo_cent: int
    preco_cent: int
    fracao: bool
    solto: bool = False             # dose ou combo sem composição: vai para o raio-x, não para a contagem nem para a compra
    ritmo: ei.Ritmo = ei.SEM_RITMO
    vendido_hoje: float = 0.0
    situacao: ei.Situacao | None = None
    motivo: tuple[str, int] | None = None
    em_falta: list[str] = field(default_factory=list)

    @property
    def duvidoso(self) -> bool:
        """O saldo não merece confiança agora: negativo, zerado sem nunca ter tido entrada, ou parou de sair com saldo no sistema."""
        return self.motivo is not None and self.motivo[0] in ("negativo", "nunca_entrou", "parou")

    def explicar(self) -> str:
        if self.motivo is None or self.situacao is None:
            return ""
        s = self.situacao
        return MOTIVOS[self.motivo[0]].format(
            saldo=q(self.saldo), parado=_dias(s.dias_parado), dias=_dias(s.dias_sem_contar or 0),
            diferenca=("+" if s.diferenca > 0 else "") + q(s.diferenca))


class EstoqueInteligente:
    def __init__(self, banco, operador_id: int | None = None):
        self.banco = banco
        self.operador_id = operador_id
        self.estoque = EstoqueController(banco, operador_id)
        self.virada = virada_dia(banco)
        self.hoje = fmt.dia_operacional(None, self.virada)

    # ---------------------------------------------------------------- leitura
    def _dia(self, coluna: str) -> str:
        return f"date({coluna}, '-{self.virada} hours')"

    @cached_property
    def _movimento_da_loja(self) -> dict[str, float]:
        """Faturamento de cada dia aberto, hoje inclusive."""
        desde = fmt.faixa_dia_operacional(ei.somar(self.hoje, -ei.HISTORICO_DIAS), self.virada)[0]
        return {r["dia"]: float(r["total"] or 0) for r in self.banco.todos(
            f"""SELECT {self._dia('fechada_em')} AS dia, SUM(total_cent) AS total FROM vendas
                WHERE status = 'fechada' AND fechada_em >= ? GROUP BY 1""", (desde,)) if r["total"]}

    @cached_property
    def pesos(self) -> tuple[float, ...]:
        return ei.pesos_da_semana(self._movimento_da_loja, self.hoje)

    @cached_property
    def produtos(self) -> list[Produto]:
        """Os produtos que controlam estoque, já com ritmo de venda, situação e o motivo de contar (ou nenhum)."""
        lista = [Produto(r["id"], r["codigo"] or "", r["cbarra"] or "", r["nome"], r["unidade"] or "", r["grupo"] or "",
                         float(r["qt_atual"] or 0), float(r["estoque_minimo"] or 0),
                         custo_vigente(r["custo_medio_cent"], r["ult_preco_cent"]), int(r["preco_cent"] or 0),
                         bool(r["aceita_decimal"]) or bool(r["tem_dose"]),
                         not r["composto"] and _comeca(r["nome"], f"({DOSE}|{COMBO})"))
                 for r in self.banco.todos(
                     """SELECT p.id, p.codigo, p.cbarra, p.nome, p.qt_atual, p.estoque_minimo, p.custo_medio_cent,
                               p.ult_preco_cent, p.preco_cent, p.aceita_decimal, u.abreviatura AS unidade, s.nome AS grupo,
                               EXISTS (SELECT 1 FROM composicoes c WHERE c.insumo_id = p.id AND c.quantidade < 1) AS tem_dose,
                               EXISTS (SELECT 1 FROM composicoes c WHERE c.produto_id = p.id) AS composto
                        FROM produtos p JOIN unidades u ON u.id = p.unidade_id JOIN subgrupos s ON s.id = p.subgrupo_id
                        WHERE p.controla_estoque = 1 AND p.ativo = 1 ORDER BY p.nome""")]
        por_dia, fim_do_dia = self._vendas_e_saldos()
        primeiro = {r["produto_id"]: fmt.dia_operacional(r["quando"], self.virada) for r in self.banco.todos(
            "SELECT produto_id, MIN(criado_em) AS quando FROM movimentos_estoque GROUP BY produto_id")}
        entrou = {r["produto_id"] for r in self.banco.todos(JA_ENTROU)}
        contagens = self._ultimas_contagens()
        abertos = sorted(d for d in self._movimento_da_loja if d < self.hoje)
        for p in lista:
            vendas = por_dia.get(p.id, {})
            p.vendido_hoje = max(vendas.get(self.hoje, 0.0), 0.0)
            p.em_falta = self._dias_em_falta(p, vendas, fim_do_dia.get(p.id, {}), abertos) if p.id in entrou else []
            p.ritmo = ei.ritmo(vendas, self.pesos, self.hoje, primeiro.get(p.id), p.em_falta)
        valores = {p.id: p.ritmo.media * max(p.preco_cent, p.custo_cent) for p in lista}
        classes = ei.classes_abc(valores)
        for p in lista:
            contada, diferenca = contagens.get(p.id, (None, 0.0))
            parado, acaso = ei.chance_de_parar(por_dia.get(p.id, {}), abertos, self.pesos, self.hoje)
            p.situacao = ei.Situacao(
                p.saldo, p.ritmo.media, valores[p.id], classes[p.id],
                ei.entre(contada, self.hoje) if contada else None, diferenca,
                0 if p.vendido_hoje else parado, 1.0 if p.vendido_hoje else acaso, p.id in entrou)
            p.motivo = ei.por_que_contar(p.situacao)
        return lista

    @cached_property
    def mercadorias(self) -> list[Produto]:
        """O que dá para contar na prateleira e comprar do fornecedor."""
        return [p for p in self.produtos if not p.solto]

    def _vendas_e_saldos(self) -> tuple[dict[int, dict[str, float]], dict[int, dict[str, float]]]:
        """Por produto e dia: a venda líquida e o saldo em que o dia terminou."""
        desde = fmt.faixa_dia_operacional(ei.somar(self.hoje, -ei.HISTORICO_DIAS), self.virada)[0]
        vendas: dict[int, dict[str, float]] = {}
        saldos: dict[int, dict[str, float]] = {}
        # MAX(id) faz o SQLite trazer o `qt_apos` da última linha do grupo (comportamento documentado das colunas soltas).
        for r in self.banco.todos(
                f"""SELECT produto_id, {self._dia('criado_em')} AS dia, MAX(id) AS ultimo, qt_apos,
                           SUM(CASE WHEN tipo IN ('venda','estorno_venda') AND ref_tipo = 'venda' THEN -quantidade ELSE 0 END)
                             AS vendido
                    FROM movimentos_estoque WHERE criado_em >= ? GROUP BY 1, 2""", (desde,)):
            if r["vendido"]:
                vendas.setdefault(r["produto_id"], {})[r["dia"]] = fmt.arred_qtd(r["vendido"])
            saldos.setdefault(r["produto_id"], {})[r["dia"]] = float(r["qt_apos"])
        return vendas, saldos

    @staticmethod
    def _dias_em_falta(p: Produto, vendas: dict[str, float], saldos: dict[str, float], abertos: list[str]) -> list[str]:
        """Dias abertos que começaram com o produto em zero e terminaram sem venda nem chegada. Só com saldo confiável: quem
        passou por saldo negativo não tem como provar que faltou."""
        if not saldos or p.saldo < 0 or min(saldos.values()) < 0:
            return []
        faltou, saldo = [], None
        for dia in sorted(set(abertos) | set(saldos)):
            if saldo == 0 and dia not in saldos and dia in abertos:
                faltou.append(dia)
            saldo = saldos.get(dia, saldo)
        return faltou

    def _ultimas_contagens(self) -> dict[int, tuple[str, float]]:
        """{produto: (dia, diferença)} da última contagem. O acerto dos negativos não é contagem: ninguém olhou a prateleira. A
        primeira contagem acerta um saldo que nunca existiu, então a diferença dela também não diz nada."""
        achadas: dict[int, tuple[str, float]] = {}
        for r in self.banco.todos(
                """SELECT i.produto_id, i.diferenca, l.criado_em, l.data, l.descricao FROM itens_estoque i
                   JOIN lancamentos_estoque l ON l.id = i.lancamento_id
                   WHERE l.tipo = 'contagem' AND i.aplicado = 1 ORDER BY i.id"""):
            if (r["descricao"] or "") == ACERTO_NEGATIVOS:
                continue
            quando = fmt.dia_operacional(r["criado_em"], self.virada) if r["criado_em"] else r["data"]
            achadas[r["produto_id"]] = (quando, float(r["diferenca"] or 0) if r["produto_id"] in achadas else 0.0)
        return achadas

    # ---------------------------------------------------------------- nota do estoque
    def conferido(self) -> int:
        """Quanto da venda da loja, em %, sai de produtos com o saldo conferido."""
        return ei.conferido(p.situacao for p in self.mercadorias)

    # ---------------------------------------------------------------- contagem do dia
    def contagem_ligada(self) -> int:
        """Quantos produtos contar por dia (0 desliga)."""
        return min(max(self.banco.cfg_int("contagem_dia_qtd", 5), 0), 30)

    def contagem_do_dia(self, quantos: int | None = None) -> list[dict]:
        """A lista de hoje, na ordem de quem mais precisa. Fica gravada: fechar o programa não troca os produtos no meio da noite."""
        quantos = self.contagem_ligada() if quantos is None else quantos
        gravados = {r["produto_id"]: dict(r) for r in self.banco.todos(
            "SELECT * FROM contagem_do_dia WHERE dia = ? ORDER BY ordem", (self.hoje,))}
        por_id = {p.id: p for p in self.produtos}
        if len(gravados) < quantos:
            maior = max((p.situacao.valor_dia for p in self.mercadorias), default=0)
            fila = sorted((p for p in self.mercadorias if p.motivo and p.id not in gravados),
                          key=lambda p: (-p.motivo[1] * ei.importancia(p.situacao.valor_dia, maior), p.nome))
            novos = fila[:quantos - len(gravados)]
            if novos:
                with self.banco.transacao():
                    for ordem, p in enumerate(novos, start=len(gravados) + 1):
                        self.banco.executar(
                            "INSERT OR IGNORE INTO contagem_do_dia (dia, produto_id, ordem, motivo) VALUES (?, ?, ?, ?)",
                            (self.hoje, p.id, ordem, p.explicar()))
                gravados = {r["produto_id"]: dict(r) for r in self.banco.todos(
                    "SELECT * FROM contagem_do_dia WHERE dia = ? ORDER BY ordem", (self.hoje,))}
        return [{"produto_id": pid, "nome": por_id[pid].nome, "unidade": por_id[pid].unidade, "codigo": por_id[pid].codigo,
                 "barras": por_id[pid].barras, "fracao": por_id[pid].fracao, "motivo": g["motivo"], "situacao": g["situacao"],
                 "quantidade": g["quantidade"], "diferenca": g["diferenca"], "valor_cent": g["valor_cent"]}
                for pid, g in gravados.items() if pid in por_id]

    def falta_contar(self) -> int:
        """Quantos da lista de hoje ainda esperam, para o aviso do caixa. Loja que quase não controla estoque fica quieta. Com a
        lista do dia já montada é uma consulta só; a conta inteira roda uma vez por dia."""
        if not self.contagem_ligada() or self.banco.valor(
                "SELECT COUNT(*) FROM produtos WHERE controla_estoque = 1 AND ativo = 1", (), 0) < MINIMO_PARA_AVISAR:
            return 0
        r = self.banco.um("SELECT COUNT(*) AS n, SUM(situacao = 'pendente') AS faltam FROM contagem_do_dia WHERE dia = ?", (self.hoje,))
        return int(r["faltam"] or 0) if r["n"] else sum(c["situacao"] == "pendente" for c in self.contagem_do_dia())

    def contar(self, produto_id: int, quantidade: float, contado_em: str | None = None,
               descricao: str = "Contagem do dia") -> dict:
        """Grava a contagem de um produto. `contado_em`: hora em que a prateleira foi olhada, quando não é agora (celular). O que
        foi vendido ou entrou de lá para cá é descontado, para dar para contar com a loja vendendo."""
        depois = 0.0
        if contado_em:
            depois = float(self.banco.valor(
                "SELECT COALESCE(SUM(quantidade), 0) FROM movimentos_estoque WHERE produto_id = ? AND criado_em > ?",
                (produto_id, contado_em), 0) or 0)
        p = self.estoque.produtos.por_id(produto_id)
        if p is None:
            raise ErroNegocio("Produto não encontrado.")
        antes = float(p["qt_atual"] or 0)
        primeira = self.banco.um(f"{JA_ENTROU} AND j.produto_id = ? LIMIT 1", (produto_id,)) is None
        quantidade = self.estoque._validar_quantidade(quantidade)
        ficou = max(fmt.arred_qtd(quantidade + depois), 0.0)
        diferenca = fmt.arred_qtd(ficou - antes)
        valor = fmt.mult_cent(custo_vigente(p["custo_medio_cent"], p["ult_preco_cent"]), abs(diferenca))
        valor = -valor if diferenca < 0 else valor
        with self.banco.transacao():
            lancamento = self.estoque.registrar_rapido(produto_id, "contagem", ficou, descricao)
            self.banco.executar(
                """UPDATE contagem_do_dia SET situacao = 'contado', quantidade = ?, diferenca = ?, valor_cent = ?,
                          operador_id = ?, feito_em = ? WHERE dia = ? AND produto_id = ?""",
                (quantidade, diferenca, valor, self.estoque.operador_id, fmt.agora(), self.hoje, produto_id))
        return {"lancamento_id": lancamento, "produto_id": produto_id, "nome": p["nome"], "antes": antes, "ficou": ficou,
                "diferenca": diferenca, "valor_cent": valor, "primeira": primeira}

    def pular(self, produto_id: int) -> None:
        """Não deu para contar hoje: sai da lista do dia e volta amanhã, se ainda precisar."""
        self.banco.executar("UPDATE contagem_do_dia SET situacao = 'pulado' WHERE dia = ? AND produto_id = ?",
                            (self.hoje, produto_id))

    # ---------------------------------------------------------------- vai faltar
    def vai_faltar(self, ate: int = 7, movimento: float = 1.0) -> list[dict]:
        """Produtos que acabam nos próximos `ate` dias no ritmo atual, o mais urgente primeiro. Os de saldo duvidoso vão para o fim."""
        saida = []
        for p in self.mercadorias:
            if p.ritmo.media <= 0:
                continue
            dias = ei.prever(p.ritmo, self.pesos, self.hoje, ate + 1, vendido_hoje=p.vendido_hoje, movimento=movimento)
            acaba, pode = ei.acaba_em(p.saldo, dias), ei.acaba_em(p.saldo, dias, folga=True)
            if acaba is None and pode is None:
                continue
            saida.append({"produto_id": p.id, "nome": p.nome, "unidade": p.unidade, "saldo": p.saldo, "media": p.ritmo.media,
                          "acaba": acaba, "pode": pode, "duvidoso": p.duvidoso,
                          "dia": ei.somar(self.hoje, acaba) if acaba is not None else None,
                          "quando": self.quando_acaba(p.saldo, acaba, pode), "valor_dia_cent": round(p.situacao.valor_dia)})
        return sorted(saida, key=lambda x: (x["duvidoso"], x["acaba"] if x["acaba"] is not None else 99, x["pode"],
                                            -x["valor_dia_cent"]))

    def quando_acaba(self, saldo: float, acaba: int | None, pode: int | None) -> str:
        if saldo <= 0:
            return "já acabou"
        if acaba is None:
            return f"pode acabar {self._no_dia(pode)} se a venda for forte"
        cedo = f", e pode ser já {self._no_dia(pode)}" if pode is not None and pode < acaba else ""
        return f"acaba {self._no_dia(acaba)}{cedo}"

    def _no_dia(self, dias: int) -> str:
        nome = ei.nome_do_dia(self.hoje, dias)
        return nome if nome in ("hoje", "amanhã") else f"{'no' if nome in ('sábado', 'domingo') else 'em' if '/' in nome else 'na'} {nome}"

    # ---------------------------------------------------------------- comprar
    def comprar(self, dias: int = 7, prazo: int = 0, movimento: float = 1.0, fornecedor_id: int | None = None,
                orcamento_cent: int | None = None, folga: float = ei.FOLGA) -> dict:
        """O que comprar para a loja atravessar `dias` depois que a mercadoria chegar (`prazo` dias). Com orçamento, encurta os dias
        de todos por igual até caber: é melhor ter de tudo até quinta do que só cerveja até domingo."""
        if type(dias) is not int or not 1 <= dias <= 60:
            raise ErroNegocio("Escolha de 1 a 60 dias de estoque.")
        if type(prazo) is not int or not 0 <= prazo <= 60:
            raise ErroNegocio("O prazo de entrega vai de 0 a 60 dias.")
        if not 0.2 <= movimento <= 5:
            raise ErroNegocio("O movimento esperado vai de 20% a 500% do normal.")
        if not 0 <= folga <= 3:
            raise ErroNegocio("Folga inválida.")
        if orcamento_cent is not None and orcamento_cent <= 0:
            raise ErroNegocio("Informe quanto há para gastar.")
        def lista(quantos: int) -> list[dict]:
            return self._lista_de_compra(quantos, prazo, movimento, fornecedor_id, folga)

        def custa(itens: list[dict]) -> int:
            return sum(i["total_cent"] for i in itens)

        itens, cobre = lista(dias), dias
        if orcamento_cent is not None and custa(itens) > orcamento_cent:
            menor, maior = 1, dias                       # o maior número de dias que cabe no dinheiro (a conta só cresce com os dias)
            while menor < maior:
                meio = (menor + maior + 1) // 2
                menor, maior = (meio, maior) if custa(lista(meio)) <= orcamento_cent else (menor, meio - 1)
            itens, cobre = lista(menor), menor
            if custa(itens) > orcamento_cent:            # nem um dia de tudo cabe: entra o que vende mais
                cabem, gasto = [], 0
                for i in sorted(itens, key=lambda i: -i["valor_dia_cent"]):
                    if gasto + i["total_cent"] <= orcamento_cent:
                        cabem.append(i)
                        gasto += i["total_cent"]
                itens = cabem
        return {"itens": itens, "dias": cobre, "pedidos": dias, "total_cent": custa(itens),
                "certo_cent": sum(i["total_cent"] for i in itens if not i["duvidoso"]),      # sem quem precisa de contagem antes
                "sem_custo": sum(not i["custo_cent"] for i in itens), "duvidosos": sum(i["duvidoso"] for i in itens)}

    @cached_property
    def _compra_base(self) -> tuple[dict, dict, dict, dict]:
        nomes = {f["id"]: f["nome"] for f in self.banco.todos("SELECT id, nome FROM fornecedores")}
        return (self.estoque._pedidos_a_caminho(), self.estoque._fornecedor_habitual(), self.estoque._fardos_por_unitario(), nomes)

    def _lista_de_compra(self, dias: int, prazo: int, movimento: float, fornecedor_id: int | None, folga: float) -> list[dict]:
        a_caminho, habitual, fardos, nomes = self._compra_base
        itens = []
        for p in self.mercadorias:
            if fornecedor_id is not None and habitual.get(p.id) != fornecedor_id:
                continue
            previstos = ei.prever(p.ritmo, self.pesos, self.hoje, prazo + dias, vendido_hoje=p.vendido_hoje, movimento=movimento)
            falta = ei.comprar(p.saldo, a_caminho.get(p.id, 0), previstos, minimo=p.minimo, folga=folga)
            if falta <= 0:
                continue
            fardo = fardos.get(p.id)
            n_fardos, unidades = ei.em_fardos(falta, fardo["quantidade"]) if fardo else (0, falta)
            itens.append({
                "produto_id": p.id, "codigo": p.codigo, "nome": p.nome, "unidade": p.unidade, "saldo": p.saldo,
                "media": p.ritmo.media, "previsto": round(sum(d.esperado for d in previstos), 1),
                "com_folga": round(max(ei.com_folga(previstos, folga), p.minimo), 1), "a_caminho": a_caminho.get(p.id, 0),
                "comprar": unidades, "fardos": n_fardos, "fardo": fardo["nome"] if fardo else "",
                "por_fardo": fardo["quantidade"] if fardo else 0, "custo_cent": p.custo_cent,
                "total_cent": fmt.mult_cent(p.custo_cent, unidades), "valor_dia_cent": round(p.situacao.valor_dia),
                "fornecedor_id": habitual.get(p.id), "fornecedor": nomes.get(habitual.get(p.id), ""), "duvidoso": p.duvidoso})
        return sorted(itens, key=lambda i: (i["duvidoso"], i["fornecedor"] == "", i["fornecedor"], -i["valor_dia_cent"], i["nome"]))

    def mensagem_ao_fornecedor(self, itens: list[dict], loja: str = "") -> str:
        """O pedido em texto, para colar no WhatsApp do fornecedor: sem custo nem saldo, que não são da conta dele."""
        if not itens:
            raise ErroNegocio("Nenhum produto escolhido.")
        linhas = [f"Pedido{f' de {loja}' if loja else ''}, {fmt.fmt_data(fmt.hoje())}:"]
        for i in itens:
            quantia = (f"{i['fardos']} x {i['fardo']} ({q(i['comprar'])} {i['unidade'].lower() or 'un'})" if i.get("fardos")
                       else f"{q(i['comprar'])} {i['unidade'].lower() or 'un'} de {i['nome']}")
            linhas.append(f"- {quantia}")
        linhas.append("Pode confirmar o preço e a entrega?")
        return "\n".join(linhas)

    def criar_pedido(self, fornecedor_id: int, itens: list[tuple[int, float]]) -> int:
        """Um PEDIDO com as quantidades escolhidas. O saldo só muda quando a entrega for confirmada."""
        itens = [(pid, self.estoque._validar_quantidade(qtd)) for pid, qtd in itens if qtd > 0]
        if not itens:
            raise ErroNegocio("Nenhum produto escolhido.")
        with self.banco.transacao():
            lanc = self.estoque.criar_lancamento("pedido", fornecedor_id=fornecedor_id, descricao="Pedido pela previsão de venda")
            for pid, qtd in itens:
                self.estoque.adicionar_item(lanc, pid, qtd)
        return lanc

    # ---------------------------------------------------------------- dinheiro
    def dinheiro(self, dias: int = 30) -> dict:
        """O que o estoque custou à loja nos últimos `dias`: o que deixou de vender por falta, o que sumiu entre uma contagem e
        outra, o que foi lançado como perda e o que está parado."""
        desde = ei.somar(self.hoje, -dias)
        faltas = []
        for p in self.produtos:
            dias_sem = [d for d in p.em_falta if d >= desde]
            unidades = sum(p.ritmo.media * self.pesos[ei.semana(d)] for d in dias_sem)
            if unidades >= 0.5:
                faltas.append({"produto_id": p.id, "nome": p.nome, "dias": len(dias_sem), "unidades": round(unidades, 1),
                               "valor_cent": round(unidades * p.preco_cent)})
        sumiu, apareceu = self._diferencas(desde)
        perdas = [dict(r) for r in self.banco.todos(
            """SELECT p.nome, SUM(-m.quantidade) AS unidades,
                      SUM(-m.quantidade * COALESCE(NULLIF(p.custo_medio_cent, 0), p.ult_preco_cent, 0)) AS valor
               FROM movimentos_estoque m JOIN produtos p ON p.id = m.produto_id
               WHERE m.tipo IN ('descarte','quebra','oxidacao') AND m.criado_em >= ? GROUP BY p.id ORDER BY 3 DESC""",
            (fmt.faixa_dia_operacional(desde, self.virada)[0],))]
        quietos = parados(self.banco, dias, 50)
        faltas.sort(key=lambda f: -f["valor_cent"])
        return {"dias": dias, "faltas": faltas, "faltas_cent": sum(f["valor_cent"] for f in faltas),
                "sumiu": sumiu, "sumiu_cent": sum(s["valor_cent"] for s in sumiu),
                "apareceu": apareceu, "apareceu_cent": sum(s["valor_cent"] for s in apareceu),
                "perdas": [{"nome": r["nome"], "unidades": fmt.arred_qtd(r["unidades"]), "valor_cent": round(r["valor"] or 0)}
                           for r in perdas], "perdas_cent": sum(round(r["valor"] or 0) for r in perdas),
                "parados": quietos, "parados_cent": sum(r["valor_cent"] for r in quietos)}

    def _diferencas(self, desde: str) -> tuple[list[dict], list[dict]]:
        """(sumiu, apareceu) somando as contagens do período por produto. A primeira contagem de cada produto fica de fora: ela
        acerta um saldo que nunca foi verdade, não mede sumiço. O acerto dos negativos também."""
        inicio = fmt.faixa_dia_operacional(desde, self.virada)[0]
        juntos: dict[int, dict] = {}
        for r in self.banco.todos(
                f"""SELECT i.produto_id, i.diferenca, p.nome, COALESCE(NULLIF(p.custo_medio_cent, 0), p.ult_preco_cent, 0) AS custo
                    FROM itens_estoque i JOIN lancamentos_estoque l ON l.id = i.lancamento_id
                    JOIN produtos p ON p.id = i.produto_id
                    WHERE l.tipo = 'contagem' AND i.aplicado = 1 AND l.criado_em >= ? AND COALESCE(l.descricao, '') <> ?
                      AND EXISTS ({JA_ENTROU} AND j.produto_id = i.produto_id AND j.id < i.id) ORDER BY i.id""",
                (inicio, ACERTO_NEGATIVOS)):
            bloco = juntos.setdefault(r["produto_id"], {"produto_id": r["produto_id"], "nome": r["nome"], "unidades": 0.0,
                                                        "custo": int(r["custo"] or 0)})
            bloco["unidades"] += float(r["diferenca"] or 0)
        linhas = [{"produto_id": b["produto_id"], "nome": b["nome"], "unidades": fmt.arred_qtd(abs(b["unidades"])),
                   "valor_cent": fmt.mult_cent(b["custo"], abs(b["unidades"])), "sumiu": b["unidades"] < 0}
                  for b in juntos.values() if abs(b["unidades"]) > 1e-6]
        linhas.sort(key=lambda l: (-l["valor_cent"], l["nome"]))
        return [l for l in linhas if l["sumiu"]], [l for l in linhas if not l["sumiu"]]

    # ---------------------------------------------------------------- raio-x
    def raio_x(self) -> list[dict]:
        """O que está errado no cadastro e faz o saldo nunca fechar, com o conserto de cada coisa."""
        achados = []
        soltas = self.doses_soltas()
        if soltas:
            vendidas = sum(d["vendidas"] for d in soltas)
            achados.append({
                "chave": "doses", "titulo": f"{_plural(len(soltas), 'dose não baixa', 'doses não baixam')} a garrafa",
                "texto": "A dose tem um estoque só dela. Você vende a dose e a garrafa continua cheia no sistema"
                         + (f": foram {q(vendidas)} doses em 30 dias." if vendidas else "."),
                "produtos": soltas, "conserto": "Ligar à garrafa"})
        negativos = [p for p in self.mercadorias if p.saldo < 0]
        if negativos:
            achados.append({
                "chave": "negativos", "titulo": f"{_plural(len(negativos), 'produto', 'produtos')} com saldo negativo",
                "texto": "Saiu mais do que entrou, porque a compra não foi lançada. Enquanto fica negativo, a próxima compra some "
                         "dentro do buraco. Zerar faz a conta recomeçar daqui.",
                "produtos": [{"produto_id": p.id, "nome": p.nome, "detalhe": q(p.saldo)}
                             for p in sorted(negativos, key=lambda p: p.saldo)], "conserto": "Zerar os negativos"})
        combos = self.combos_soltos()
        if combos:
            achados.append({
                "chave": "combos", "titulo": f"{_plural(len(combos), 'combo não baixa', 'combos não baixam')} o que leva",
                "texto": "O combo tem um estoque só dele. Monte a composição para a venda tirar a garrafa e o energético.",
                "produtos": combos, "conserto": "Montar a composição"})
        nunca = [p for p in self.mercadorias if not p.situacao.ja_entrou and p.ritmo.media > 0 and p.saldo >= 0]
        if nunca:
            achados.append({
                "chave": "nunca_entrou", "titulo": _plural(len(nunca), "produto vende e nunca teve entrada",
                                                                  "produtos vendem e nunca tiveram entrada"),
                "texto": "Conte uma vez e o saldo passa a valer. Se é serviço (narguilé, gelo do copo), ele nem precisa de estoque.",
                "produtos": [{"produto_id": p.id, "nome": p.nome, "detalhe": q(p.saldo)} for p in nunca],
                "conserto": "Parar de controlar"})
        sem_custo = [p for p in self.mercadorias if not p.custo_cent and (p.saldo > 0 or p.ritmo.media > 0)]
        if sem_custo:
            achados.append({
                "chave": "sem_custo", "titulo": f"{_plural(len(sem_custo), 'produto', 'produtos')} sem custo",
                "texto": "Sem o custo o sistema não sabe o valor da compra, da perda nem do lucro.",
                "produtos": [{"produto_id": p.id, "nome": p.nome, "detalhe": fmt.fmt_brl(p.preco_cent)} for p in sem_custo],
                "conserto": "Informar o custo"})
        return achados

    def zerar_negativos(self, ids: list[int] | None = None) -> int:
        """Leva os saldos negativos para zero, tudo ou nada. Não é contagem: o produto continua pedindo uma."""
        alvos = [r["id"] for r in self.banco.todos(
            "SELECT id FROM produtos WHERE controla_estoque = 1 AND ativo = 1 AND qt_atual < 0 ORDER BY nome")]
        if ids is not None:
            alvos = [i for i in alvos if i in set(ids)]
        if not alvos:
            raise ErroNegocio("Nenhum produto com saldo negativo.")
        with self.banco.transacao():
            lanc = self.estoque.criar_lancamento("contagem", descricao=ACERTO_NEGATIVOS)
            for pid in alvos:
                self.estoque.adicionar_item(lanc, pid, 0)
        return len(alvos)

    def parar_de_controlar(self, produto_id: int) -> None:
        """Serviço e cortesia não têm prateleira: o produto continua vendendo, sem saldo."""
        self.estoque._exigir_gerente()
        p = self.estoque.produtos.por_id(produto_id)
        if p is None:
            raise ErroNegocio("Produto não encontrado.")
        with self.banco.transacao():
            self.banco.executar("UPDATE produtos SET controla_estoque = 0 WHERE id = ?", (produto_id,))
            self.banco.log("estoque_controle_desligado", p["nome"], self.operador_id)

    # ---- doses e combos sem composição
    def _sem_composicao(self, padrao: str) -> list[dict]:
        return [dict(r) for r in self.banco.todos(
            """SELECT p.id, p.nome, p.qt_atual, p.preco_cent,
                      (SELECT COALESCE(-SUM(m.quantidade), 0) FROM movimentos_estoque m
                        WHERE m.produto_id = p.id AND m.ref_tipo = 'venda' AND m.criado_em >= ?) AS vendidas
               FROM produtos p WHERE p.ativo = 1 AND p.controla_estoque = 1
                 AND NOT EXISTS (SELECT 1 FROM composicoes c WHERE c.produto_id = p.id) ORDER BY p.nome""",
            (fmt.faixa_dia_operacional(ei.somar(self.hoje, -30), self.virada)[0],)) if _comeca(r["nome"], padrao)]

    def doses_soltas(self) -> list[dict]:
        """Doses que têm estoque próprio em vez de baixar a garrafa, cada uma com a garrafa mais parecida do cadastro."""
        doses = self._sem_composicao(DOSE)
        if not doses:
            return []
        garrafas = [dict(r) for r in self.banco.todos(
            """SELECT id, nome, qt_atual FROM produtos WHERE ativo = 1 AND casco_produto_id IS NULL
               AND NOT EXISTS (SELECT 1 FROM composicoes c WHERE c.produto_id = produtos.id)""")]
        garrafas = [g for g in garrafas if not _comeca(g["nome"], rf"({DOSE}|{COMBO}|COPOS?\b)")]
        saida = []
        for d in doses:
            # Garrafa repetida no cadastro: ganha a que tem saldo, depois a que diz o volume no nome.
            notas = sorted(((semelhanca(d["nome"], g["nome"]), g) for g in garrafas), key=lambda x: (
                -x[0], x[1]["qt_atual"] <= 0, not ProdutoController.volume_ml_pelo_nome(x[1]["nome"]), x[1]["nome"]))
            candidatas = [g for nota, g in notas[:6] if nota >= 0.55]
            volume = ProdutoController.volume_ml_pelo_nome(candidatas[0]["nome"]) if candidatas else None
            saida.append({"produto_id": d["id"], "nome": d["nome"], "vendidas": max(float(d["vendidas"] or 0), 0.0),
                          "detalhe": q(d["qt_atual"]), "garrafas": [{"id": g["id"], "nome": g["nome"]} for g in candidatas],
                          "volume_ml": volume or 1000, "dose_ml": 50})
        return sorted(saida, key=lambda d: (-d["vendidas"], d["nome"]))

    def combos_soltos(self) -> list[dict]:
        return [{"produto_id": c["id"], "nome": c["nome"], "detalhe": q(c["qt_atual"])}
                for c in self._sem_composicao(COMBO)]

    def ligar_dose(self, dose_id: int, garrafa_id: int, volume_ml: int, dose_ml: int) -> None:
        """A dose deixa de ter estoque próprio e passa a tirar a fração dela da garrafa."""
        self.estoque._exigir_gerente()
        if dose_id == garrafa_id:
            raise ErroNegocio("Escolha a garrafa de onde a dose sai.")
        dose, garrafa = self.estoque.produtos.por_id(dose_id), self.estoque.produtos.por_id(garrafa_id)
        if dose is None or garrafa is None or not garrafa["ativo"]:
            raise ErroNegocio("Produto não encontrado.")
        if type(volume_ml) is not int or not 50 <= volume_ml <= 50_000:
            raise ErroNegocio("Informe quantos ml tem a garrafa (de 50 a 50.000).")
        if type(dose_ml) is not int or not 5 <= dose_ml <= volume_ml // 2:
            raise ErroNegocio("Informe quantos ml tem a dose (no mínimo 5 e no máximo metade da garrafa).")
        with self.banco.transacao():
            if fmt.arred_qtd(dose["qt_atual"]):             # o saldo solto some com o controle: fica zerado, com registro
                self.estoque.registrar_rapido(dose_id, "contagem", 0, ACERTO_NEGATIVOS)
            self.banco.executar("UPDATE produtos SET controla_estoque = 0 WHERE id = ?", (dose_id,))
            self.estoque.produtos.definir_composicao(dose_id, [(garrafa_id, fmt.arred_qtd(dose_ml / volume_ml))], self.operador_id)
            self.banco.log("produto_dose", f"{dose['nome']}: {dose_ml} ml de {garrafa['nome']} ({volume_ml} ml)", self.operador_id)

    # ---------------------------------------------------------------- para a nuvem
    def resumo(self) -> dict:
        """O que o caixa mostra na primeira tela e manda para o celular do dono."""
        compra, dinheiro = self.comprar(), self.dinheiro()
        faltando = self.vai_faltar()
        return {"conferido": self.conferido(), "contar": self.contagem_do_dia(), "faltar": faltando,
                "comprar_cent": compra["total_cent"], "comprar": compra["itens"], "dinheiro": dinheiro, "raio_x": self.raio_x()}


def _plural(n: int, um: str, varios: str) -> str:
    return f"{n} {um if n == 1 else varios}"


# ---------------------------------------------------------------- nomes parecidos
_SEM_PESO = {"DOSE", "DOSES", "COMBO", "DE", "DO", "DA", "COM", "A", "O", "E", "OU", "SABOR", "SABORES", "GARRAFA", "GIN", "WHISKY",
             "WHISKEY", "WHISK", "VODKA", "LITRO", "UN", "ML", "PURO", "PURA", "TRADICIONAL"}
_DETALHES = {"PURO", "PURA", "TRADICIONAL"}


@lru_cache(maxsize=4096)
def palavras(nome: str) -> tuple[str, ...]:
    """As palavras que identificam a bebida: sem o que está entre parênteses, sem o volume e sem "dose", "garrafa", "de"."""
    texto = re.sub(r"\(.*?(\)|$)", " ", normalizar(nome).upper().replace("'", "").replace("’", ""))
    texto = re.sub(r"\d+(?:[.,]\d+)?\s*(ML|LITROS?|LTS?|L)\b", " ", texto)
    return tuple(p for p in re.findall(r"[A-Z0-9]+", texto) if p not in _SEM_PESO and len(p) > 1)


@lru_cache(maxsize=16384)
def _mesma(a: str, b: str) -> bool:
    """ETERNETY e ETERNITY são a mesma; palavra curta ou de tamanho bem diferente tem de ser igual."""
    return a == b or (min(len(a), len(b)) >= 4 and abs(len(a) - len(b)) <= 2
                      and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)


def semelhanca(dose: str, garrafa: str) -> float:
    """1 quando todas as palavras da dose estão na garrafa; cada palavra a mais da garrafa tira um pouco."""
    d, g = palavras(dose), palavras(garrafa)
    if not d or not g:
        return 0.0
    achadas = sum(any(_mesma(x, y) for y in g) for x in d)
    detalhe = set(normalizar(dose).upper().split()) & set(normalizar(garrafa).upper().split()) & _DETALHES      # puro com puro
    return achadas / len(d) - 0.15 * sum(not any(_mesma(x, y) for x in d) for y in g) + (0.05 if detalhe else 0)
