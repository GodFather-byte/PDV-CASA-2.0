"""Cadastro de opções comerciais por produto e retrato das escolhas no lançamento."""
import json
from src.core import opcoes_produto
from src.core.erros import ErroNegocio


class OpcoesProdutoController:
    def __init__(self, banco):
        self.banco = banco

    def grupos(self, produto_id):
        bruto = self.banco.valor("SELECT grupos_json FROM produto_opcoes WHERE produto_id = ?", (produto_id,), "[]")
        try:
            return opcoes_produto.catalogo(json.loads(bruto))
        except (ValueError, KeyError, TypeError) as exc:
            raise ErroNegocio("Cadastro de adicionais inválido; confira o produto.") from exc

    def salvar(self, produto_id, grupos, operador_id=None):
        if not self.banco.um("SELECT id FROM produtos WHERE id = ?", (produto_id,)):
            raise ErroNegocio("Produto não encontrado.")
        try:
            limpos = opcoes_produto.catalogo(grupos)
        except (ValueError, KeyError, TypeError) as exc:
            raise ErroNegocio(str(exc)) from None
        ligar = self._conferir_vinculos(produto_id, limpos)
        with self.banco.transacao():
            for alvo in ligar:              # opção que dá baixa só faz sentido em produto que controla estoque
                self.banco.executar("UPDATE produtos SET controla_estoque = 1 WHERE id = ?", (alvo["id"],))
                self.banco.log("estoque_controle_ligado", alvo["nome"], operador_id)
            self.banco.executar(
                "INSERT INTO produto_opcoes(produto_id, grupos_json) VALUES (?, ?) "
                "ON CONFLICT(produto_id) DO UPDATE SET grupos_json = excluded.grupos_json",
                (produto_id, json.dumps(limpos, ensure_ascii=False)))

    def _conferir_vinculos(self, produto_id, grupos):
        """Confere cada opção que dá baixa no estoque e devolve os produtos que precisam passar a controlar estoque."""
        from src.controllers.produto_controller import ProdutoController
        produtos, ligar, vistos = ProdutoController(self.banco), [], set()
        for g in grupos:
            for o in g["opcoes"]:
                if "produto_id" not in o:
                    continue
                onde = f"{g['nome']} › {o['nome']}"
                alvo = produtos.por_id(o["produto_id"])
                if alvo is None or not alvo["ativo"]:
                    raise ErroNegocio(f"{onde}: o produto do estoque não existe mais ou está inativo.")
                if alvo["id"] == produto_id:
                    raise ErroNegocio(f"{onde}: a opção não pode dar baixa no próprio produto.")
                if alvo["casco_produto_id"]:
                    raise ErroNegocio(f"{onde}: '{alvo['nome']}' tem casco vinculado e não pode ser opção com baixa.")
                if produtos._alcanca(alvo["id"], produto_id):
                    raise ErroNegocio(f"{onde}: '{alvo['nome']}' já é feito com este produto e não pode ser opção dele.")
                if not alvo["controla_estoque"] and not produtos.composicao(alvo["id"]) and alvo["id"] not in vistos:
                    vistos.add(alvo["id"])
                    ligar.append(alvo)
        return ligar

    def grupos_venda(self, produto_id):
        """Os grupos como o caixa vê na hora da venda: cada opção com baixa traz o saldo do produto ligado
        (`estoque`; None quando o produto não controla estoque) para o operador ver o que tem antes de escolher, e o
        código de barras dele (`barras`), para a opção ser escolhida bipando a lata."""
        grupos = self.grupos(produto_id)
        for g in grupos:
            for o in g["opcoes"]:
                if "produto_id" not in o:
                    continue
                p = self.banco.um("SELECT qt_atual, controla_estoque, cbarra FROM produtos WHERE id = ?", (o["produto_id"],))
                o["estoque"] = p["qt_atual"] if p and p["controla_estoque"] else None
                o["barras"] = (p["cbarra"] or "").strip() if p else ""
        return grupos

    def onde_e_opcao(self, produto_id):
        """Nomes dos produtos que têm uma opção dando baixa neste produto (ele não pode sair do cadastro enquanto isso)."""
        nomes = []
        for r in self.banco.todos(
                """SELECT o.produto_id, o.grupos_json, p.nome FROM produto_opcoes o JOIN produtos p ON p.id = o.produto_id
                   WHERE o.grupos_json LIKE '%"produto_id"%' ORDER BY p.nome"""):
            try:
                grupos = json.loads(r["grupos_json"])
            except ValueError:
                continue
            if any(o.get("produto_id") == produto_id for g in grupos if isinstance(g, dict)
                   for o in g.get("opcoes") or [] if isinstance(o, dict)):
                nomes.append(r["nome"])
        return nomes

    @staticmethod
    def texto_escolhas(grupos) -> str:
        """Resumo do que o caixa vai perguntar, para mostrar ao lançar: "Energético à escolha"."""
        partes = []
        for g in grupos:
            partes.append(f"{g['nome']} à escolha" if g["minimo"] >= 1 else f"{g['nome']} (opcional)")
        return ", ".join(partes)

    def selecionar(self, produto_id, ids=None):
        try:
            return opcoes_produto.selecionar(self.grupos(produto_id), ids)
        except (ValueError, KeyError, TypeError) as exc:
            raise ErroNegocio(str(exc)) from None

    def conferir_pedido(self, produto_id, item):
        ids = item.get("opcoes_ids") or []
        atuais = self.selecionar(produto_id, ids)
        esperadas = item.get("opcoes")
        if esperadas is not None:
            if not isinstance(esperadas, list) or any(not isinstance(o, dict) for o in esperadas):
                raise ErroNegocio("Escolhas do pedido inválidas.")
            resumo = lambda opcoes: sorted(((o.get("id"), o.get("grupo"), o.get("nome")) for o in opcoes),
                                          key=lambda o: str(o[0]))
            if resumo(atuais) != resumo(esperadas):
                raise ErroNegocio("As opções do produto mudaram desde o pedido. Confira com o cliente antes de aceitar.")
        return ids
