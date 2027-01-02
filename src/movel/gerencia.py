"""O que o supervisor faz pelo celular: contar, dar entrada, lançar perda, mudar preço, pôr código de barras e cadastrar produto.

Nada aqui tem regra própria: cada ação chama o mesmo controlador da tela do computador, com o nível de acesso de quem autorizou.
O saldo muda no caixa principal na hora, e o histórico guarda quem fez.
"""
from __future__ import annotations

from src.controllers.acesso_controller import AcessoController
from src.controllers.cadastro_controller import CadastroController
from src.controllers.estoque_controller import EstoqueController
from src.controllers.estoque_inteligente_controller import EstoqueInteligente
from src.controllers.produto_controller import ProdutoController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.loja.estoque import EstoqueDaLoja, ligada

MAIOR_PRECO_CENT = 10_000_000


class Gerencia:
    def __init__(self, banco, operador_id: int):
        self.banco, self.operador_id = banco, operador_id
        self.acesso, self.produtos = AcessoController(banco), ProdutoController(banco)

    def _exigir(self, modulo: str) -> None:
        self.acesso.exigir(self.acesso.operador(self.operador_id), modulo)
        self.banco.definir_operador_auditoria(self.operador_id)

    def inicio(self) -> dict:
        self._exigir("lanc_contagem")
        inteligente = EstoqueInteligente(self.banco, self.operador_id)
        dividida = "" if ligada(self.banco) else inteligente.prateleira_com()     # com o servidor da loja, conta a loja toda
        lista = [] if dividida else inteligente.contagem_do_dia()
        return {"prateleira_com": dividida,
                "contar_hoje": [{"id": c["produto_id"], "nome": c["nome"], "motivo": c["motivo"]}
                                for c in lista if c["situacao"] == "pendente"],
                "categorias": [dict(r) for r in self.banco.todos("SELECT id, nome FROM subgrupos ORDER BY nome")]}

    def achar(self, dados: dict) -> dict:
        self._exigir("lanc_contagem")
        if type(dados.get("produto_id")) is int:
            p = self.produtos.por_id(dados["produto_id"])
        else:
            p = self.produtos.buscar_codigo(str(dados.get("codigo") or "")[:40], apenas_venda=False)
        if p is None:
            raise ErroNegocio("Produto não encontrado.")
        fardo, loja = self.produtos.embalagem(p["id"]), EstoqueDaLoja(self.banco)
        return {"id": p["id"], "nome": p["nome"], "preco_cent": int(p["preco_cent"]), "gelada_cent": int(p["preco_gelada_cent"] or 0),
                "barras": p["cbarra"] or "", "controla": bool(p["controla_estoque"]), "saldo": loja.total(p), "saldo_texto": loja.frase(p),
                "decimal": bool(p["aceita_decimal"]),
                "fardo": {"id": fardo["unitario_id"], "nome": fardo["unitario"], "quantidade": fardo["quantidade"]} if fardo else None}

    def pesquisar(self, dados: dict) -> dict:
        self._exigir("lanc_contagem")
        texto = str(dados.get("texto") or "").strip()[:60]
        return {"produtos": [{"id": p["id"], "nome": p["nome"]}
                             for p in self.produtos.pesquisar(texto, 30, apenas_venda=False) if p["ativo"]] if texto else []}

    def contar(self, dados: dict) -> dict:
        self._exigir("lanc_contagem")
        r = EstoqueInteligente(self.banco, self.operador_id).contar(
            self._id(dados), self._quantidade(dados), descricao="Contagem pelo celular")
        return {k: r[k] for k in ("nome", "antes", "ficou", "diferenca")}

    def mover(self, dados: dict) -> dict:
        self._exigir("lanc_estoque")
        tipo = dados.get("tipo")
        if tipo not in ("entrada", "quebra"):
            raise ErroNegocio("Escolha entrada ou perda.")
        produto_id, quantidade = self._id(dados), self._quantidade(dados)
        if quantidade <= 0:
            raise ErroNegocio("Informe uma quantidade maior que zero.")
        EstoqueController(self.banco, self.operador_id).registrar_rapido(produto_id, tipo, quantidade, "Pelo celular")
        fardo = self.produtos.embalagem(produto_id)
        p = self.produtos.por_id(fardo["unitario_id"] if fardo else produto_id)
        return {"nome": p["nome"], "ficou": EstoqueDaLoja(self.banco).total(p)}

    def preco(self, dados: dict) -> dict:
        self._exigir("cad_produtos")
        valores = {"preco_cent": self._preco(dados, "preco_cent")}
        if dados.get("gelada_cent") is not None:
            valores["preco_gelada_cent"] = self._preco(dados, "gelada_cent", zero=True)
        produto_id = self._id(dados)
        CadastroController(self.banco).salvar("produtos", {k: fmt.fmt_num(v) for k, v in valores.items()}, produto_id)
        return self.achar({"produto_id": produto_id})

    def barras(self, dados: dict) -> dict:
        self._exigir("cad_produtos")
        produto_id, codigo = self._id(dados), self._codigo(dados)
        dono = self.produtos.buscar_codigo(codigo, apenas_venda=False)
        if dono and dono["id"] != produto_id:
            raise ErroNegocio(f"O código {codigo} já é do produto '{dono['nome']}'.")
        CadastroController(self.banco).salvar("produtos", {"cbarra": codigo}, produto_id)
        return self.achar({"produto_id": produto_id})

    def cadastrar(self, dados: dict) -> dict:
        self._exigir("cad_produtos")
        nome = " ".join(str(dados.get("nome") or "").split())[:60]
        if not nome or type(dados.get("categoria_id")) is not int:
            raise ErroNegocio("Informe o nome e a categoria.")
        estoque = self._quantidade(dados) if dados.get("quantidade") is not None else None
        p = self.produtos.cadastrar_rapido(self._codigo(dados) if dados.get("codigo") else "", nome, self._preco(dados, "preco_cent"),
                                           dados["categoria_id"], estoque, self.operador_id)
        return self.achar({"produto_id": p["id"]})

    # ---------------------------------------------------------------- por dentro
    def _id(self, dados: dict) -> int:
        produto_id = dados.get("produto_id")
        if type(produto_id) is not int or self.produtos.por_id(produto_id) is None:
            raise ErroNegocio("Produto não encontrado.")
        return produto_id

    @staticmethod
    def _quantidade(dados: dict) -> float:
        valor = dados.get("quantidade")
        if type(valor) not in (int, float) or not 0 <= valor <= 1_000_000:
            raise ErroNegocio("Confira a quantidade.")
        return valor

    @staticmethod
    def _preco(dados: dict, campo: str, zero: bool = False) -> int:
        valor = dados.get(campo)
        if type(valor) is not int or not (0 if zero else 1) <= valor <= MAIOR_PRECO_CENT:
            raise ErroNegocio("Confira o preço.")
        return valor

    @staticmethod
    def _codigo(dados: dict) -> str:
        codigo = str(dados.get("codigo") or "").strip()
        if not codigo.isdigit() or not 6 <= len(codigo) <= 14:
            raise ErroNegocio("O código de barras tem de 6 a 14 números.")
        return codigo
