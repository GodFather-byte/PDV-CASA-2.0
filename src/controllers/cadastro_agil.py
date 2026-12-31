"""Cadastro rápido de produtos: em série, pelo leitor, e a lista do que ficou faltando.

O cadastro completo tem nove abas e serve para o caso raro. Aqui estão as regras das duas telas do dia a dia:
  em série    passa o leitor, confere o nome, põe custo e preço, passa o próximo (src/ui_qt/cadastro_agil.py);
  completar   o que está sem preço, sem custo, sem código de barras, sem NCM, sem estoque mínimo ou com margem baixa, numa
              grade que se edita direto (src/ui_qt/completar_cadastro.py).
Gravar passa sempre pelas regras do cadastro completo (CadastroController). Custo e margem, só gerente e dono.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median

from src.controllers.cadastro_controller import CadastroController
from src.controllers.produto_controller import ProdutoController
from src.core import custo_lucro
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio, ErroPermissao

MARGEM_BAIXA_BP = 1500              # 15,00%, a mesma linha da retaguarda (backend/retaguarda.py)
MARGEM_PADRAO = 35                  # sugestão enquanto a loja não tem produto com custo e preço no grupo


@dataclass(frozen=True)
class Falta:
    chave: str
    rotulo: str
    ajuda: str
    de_custo: bool = False          # só aparece para quem pode ver custo


FALTAS = (
    Falta("sem_preco", "Sem preço", "Produto à venda com o preço zerado."),
    Falta("abaixo_custo", "Abaixo do custo", "O preço de venda está menor que o custo: cada venda dá prejuízo.", True),
    Falta("margem_baixa", "Margem abaixo de 15%", "Sobra pouco: a taxa do cartão pode comer o lucro.", True),
    Falta("sem_custo", "Sem custo", "Sem o custo, o lucro do painel não fecha.", True),
    Falta("sem_codigo_barras", "Sem código de barras", "Passe o produto no leitor com o cursor na coluna do código."),
    Falta("sem_ncm", "Sem NCM", "Só faz falta para quem emite nota. A sugestão sai do nome do produto."),
    Falta("sem_minimo", "Sem estoque mínimo", "Controla estoque, mas não avisa quando está acabando."),
)
EDITAVEIS = ("nome", "cbarra", "custo_medio_cent", "preco_cent", "ncm", "estoque_minimo")


class CadastroAgil:
    def __init__(self, banco, operador_id: int | None = None):
        self.banco, self.operador_id = banco, operador_id
        self.produtos = ProdutoController(banco)
        self.cadastros = CadastroController(banco)

    def ve_custo(self) -> bool:
        nivel = self.banco.valor("SELECT nivel FROM operadores WHERE id = ?", (self.operador_id,), 0) or 0
        return int(nivel) >= 4

    # ------------------------------------------------------------ o que falta
    def linhas(self) -> list[dict]:
        """Os produtos ativos com o que cada um tem de incompleto em `faltas`."""
        ve_custo = self.ve_custo()
        partes: dict[int, list] = {}
        for c in self.banco.todos("SELECT produto_id, insumo_id, quantidade FROM composicoes"):
            partes.setdefault(c["produto_id"], []).append((c["insumo_id"], c["quantidade"]))
        produtos = [dict(p) for p in self.banco.todos(
            """SELECT p.id, p.codigo, p.nome, p.cbarra, p.venda, p.preco_cent, p.custo_medio_cent, p.ult_preco_cent, p.ncm,
                      p.controla_estoque, p.estoque_minimo, p.qt_atual, p.subgrupo_id, s.nome AS subgrupo
               FROM produtos p JOIN subgrupos s ON s.id = p.subgrupo_id WHERE p.ativo = 1 ORDER BY p.nome""")]
        proprios = {p["id"]: custo_lucro.custo_vigente(p["custo_medio_cent"], p["ult_preco_cent"]) for p in produtos}

        def custo(ident: int, vistos: frozenset = frozenset()) -> int:
            if ident not in partes or ident in vistos:
                return proprios.get(ident, 0)
            return sum(fmt.mult_cent(custo(insumo, vistos | {ident}), qtd) for insumo, qtd in partes[ident])

        saida = []
        for p in produtos:
            composto = p["id"] in partes
            valor = custo(p["id"])
            linha = {**p, "composto": composto, "custo_cent": valor if ve_custo else None,
                     "margem": custo_lucro.margem_texto(p["preco_cent"], valor) if ve_custo and valor else "",
                     "faltas": set()}
            faltas = linha["faltas"]
            if p["venda"] and p["preco_cent"] <= 0:
                faltas.add("sem_preco")
            if ve_custo and p["venda"]:
                if valor <= 0:
                    faltas.add("sem_custo")
                elif 0 < p["preco_cent"] < valor:
                    faltas.add("abaixo_custo")
                elif p["preco_cent"] > valor and custo_lucro.margem_bp(p["preco_cent"], valor) < MARGEM_BAIXA_BP:
                    faltas.add("margem_baixa")
            if not (p["cbarra"] or "").strip() and p["venda"] and not composto:
                faltas.add("sem_codigo_barras")
            if not (p["ncm"] or "").strip() and p["venda"]:
                faltas.add("sem_ncm")
            if p["controla_estoque"] and (p["estoque_minimo"] or 0) <= 0:
                faltas.add("sem_minimo")
            saida.append(linha)
        return saida

    def resumo(self, linhas: list[dict] | None = None) -> list[tuple[Falta, int]]:
        linhas = self.linhas() if linhas is None else linhas
        ve_custo = self.ve_custo()
        return [(f, sum(1 for p in linhas if f.chave in p["faltas"])) for f in FALTAS if ve_custo or not f.de_custo]

    # ------------------------------------------------------------ gravar
    def _barras_livre(self, cbarra: str, produto_id: int | None) -> None:
        dono = self.produtos.buscar_codigo(cbarra, apenas_venda=False)
        if dono and dono["id"] != produto_id:
            raise ErroNegocio(f"O código {cbarra} já é do produto '{dono['nome']}'.")

    def corrigir(self, produto_id: int, valores: dict) -> dict:
        """Grava só o que mudou num produto que já existe. Os valores vêm como a pessoa digitou ('8,50')."""
        estranhos = set(valores) - set(EDITAVEIS) - {"subgrupo_id", "preco_gelada_cent"}
        if estranhos:
            raise ErroNegocio("Campo que não se edita aqui: " + ", ".join(sorted(estranhos)) + ".")
        antes = self.produtos.por_id(produto_id)
        if antes is None:
            raise ErroNegocio("O produto não existe mais. Atualize a lista.")
        if "custo_medio_cent" in valores and not self.ve_custo():
            raise ErroPermissao("Custo e lucro só aparecem para o gerente.")
        if (valores.get("cbarra") or "").strip():
            self._barras_livre(valores["cbarra"].strip(), produto_id)
        with self.banco.transacao():
            self.cadastros.salvar("produtos", valores, produto_id)
            self.banco.log("produto_corrigido", f"{antes['nome']}: {', '.join(sorted(valores))}", self.operador_id)
        return self.produtos.por_id(produto_id)

    def cadastrar(self, cbarra: str, nome: str, preco_cent: int, subgrupo_id: int, *, custo_cent: int = 0,
                  preco_gelada_cent: int = 0, ncm: str = "", estoque: float | None = None,
                  estoque_minimo: float | None = None, foto=None) -> dict:
        with self.banco.transacao():
            p = self.produtos.cadastrar_rapido(cbarra, nome, preco_cent, subgrupo_id, estoque, self.operador_id,
                                               preco_gelada_cent=preco_gelada_cent,
                                               custo_cent=custo_cent if self.ve_custo() else 0, ncm=ncm)
            if estoque_minimo:
                self.cadastros.salvar("produtos", {"estoque_minimo": fmt.fmt_qtd_curta(estoque_minimo)}, p["id"])
        if foto is not None:
            from src.controllers.foto_produto_controller import FotoProdutoController
            try:                                          # a foto é um extra: estragada, o produto fica sem ela
                FotoProdutoController(self.banco).gravar(p["id"], foto)
            except ErroNegocio:
                pass
        return self.produtos.por_id(p["id"])

    # ------------------------------------------------------------ sugestões
    def margem_do_grupo(self, subgrupo_id: int | None) -> int:
        """A margem que a loja costuma usar neste grupo (a do meio, entre os produtos com custo e preço). Com menos de três
        produtos assim, olha a loja toda; sem nada, 35%."""
        def achar(onde: str, args: tuple) -> int | None:
            margens = [custo_lucro.margem_bp(p["preco_cent"], p["custo"]) for p in self.banco.todos(
                "SELECT preco_cent, CASE WHEN custo_medio_cent > 0 THEN custo_medio_cent ELSE ult_preco_cent END AS custo "
                f"FROM produtos WHERE ativo = 1 AND venda = 1 AND preco_cent > 0 {onde}", args)
                if p["custo"] and 0 < p["custo"] < p["preco_cent"]]
            return round(median(margens) / 100) if len(margens) >= 3 else None
        do_grupo = achar("AND subgrupo_id = ?", (subgrupo_id,)) if subgrupo_id else None
        margem = do_grupo or achar("", ())
        return min(max(margem, 1), 95) if margem else MARGEM_PADRAO

    def subgrupo_pelo_nome(self, categoria: str) -> int | None:
        if not (categoria or "").strip():
            return None
        return self.banco.valor("SELECT id FROM subgrupos WHERE norm(nome) = norm(?) ORDER BY id LIMIT 1", (categoria,))


def preco_sugerido(custo_cent: int, margem_pct: int) -> int:
    """O preço da margem pedida, arredondado para cima nos 10 centavos: R$ 10,22 vira R$ 10,30."""
    exato = custo_lucro.preco_pela_margem(custo_cent, margem_pct)
    return -(-exato // 10) * 10
