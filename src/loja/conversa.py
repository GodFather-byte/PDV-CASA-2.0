"""Uma volta da conversa deste caixa com o servidor da loja: conta o que mudou aqui, guarda o que mudou nos outros.

A rede fica fora de transação: cabo solto ou servidor parado atrasam este fio, nunca a venda.
"""
from __future__ import annotations

import json
import logging
import time
import urllib.error
import urllib.request
from uuid import uuid4

from src.controllers.cadastro_controller import CadastroController
from src.controllers.caixa_controller import ABERTAS
from src.controllers.estoque_controller import EstoqueController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.loja import cofre
from src.loja.estoque import barras, norma
from src.movel.cozinha import Cozinha

log = logging.getLogger("pdv.loja")
CAMPOS = ("preco_cent", "preco_gelada_cent", "cbarra")          # o que viaja de um caixa para o outro quando muda


class ErroConversa(Exception):
    """Não deu para falar com o servidor agora. O texto é o que a tela mostra."""


def quem_sou(banco) -> str:
    """A chave da licença é única por caixa, mesmo quando um computador novo começa do backup de outro."""
    chave = banco.cfg("chave_loja").strip()
    if chave:
        return chave
    if not banco.cfg("loja_eu"):
        banco.cfg_set("loja_eu", uuid4().hex)
    return banco.cfg("loja_eu")


def enviar(endereco: str, porta: int, senha: str, pedido: dict, espera: float = 6.0) -> dict:
    pacote = cofre.fechar(senha, pedido, b"pedido")
    alvo = urllib.request.Request(f"http://{endereco}:{porta}/loja", pacote, {"Content-Type": "application/octet-stream"})
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(alvo, timeout=espera) as r:
            return cofre.abrir(senha, r.read(cofre.LIMITE), b"resposta" + pacote[:12])
    except urllib.error.HTTPError as erro:
        raise ErroConversa({403: "A senha da ligação é diferente da do servidor.",
                            409: "O servidor recusou: há outro computador usando a licença deste caixa."}.get(
                                erro.code, "O servidor da loja está ocupado.")) from erro
    except cofre.ErroCofre as erro:
        raise ErroConversa(str(erro)) from erro
    except (OSError, ValueError) as erro:
        raise ErroConversa("O servidor da loja não respondeu.") from erro


class Conversa:
    """Guarda na memória só o que já contou nesta ligação; reiniciar conta tudo de novo, e dá no mesmo."""

    def __init__(self, banco, falar):
        self.banco, self.falar = banco, falar
        self.ligacao, self.contador = uuid4().hex, 0
        self.contado: dict[int, dict] = {}
        self.desde, self.epoca, self.completo = 0, "", True
        self._visto = None                                       # marca do banco: sem venda nem cadastro novo, nem olha os produtos
        self._retrato: dict[int, dict] = {}
        self._cozinha: list[dict] = []
        self._cozinha_contada: list[dict] | None = None
        self._papeis: dict[tuple, str] = {}

    # ---------------------------------------------------------------- o que tenho
    def _relogio(self) -> float:
        """A hora do servidor: os relógios dos computadores da loja não batem, e é a mudança mais nova que vale."""
        return time.time() + float(self.banco.cfg("loja_relogio") or 0)

    def retrato(self) -> dict[int, dict]:
        marca = (self.banco.conexao.execute("PRAGMA data_version").fetchone()[0], self.banco.conexao.total_changes)
        if marca == self._visto:
            return self._retrato
        estoque = EstoqueController(self.banco)
        with self.banco.transacao():
            aberto: dict[int, float] = {}
            for (venda_id,) in self.banco.todos(
                    f"SELECT id FROM vendas WHERE status IN ({','.join('?' * len(ABERTAS))}) AND EXISTS "
                    "(SELECT 1 FROM itens_venda i WHERE i.venda_id = vendas.id AND i.cancelado = 0)", ABERTAS):
                if estoque._tem_movimento(venda_id, "reserva"):
                    continue
                for pid, qtd in estoque._consumos_venda(venda_id).items():
                    aberto[pid] = fmt.arred_qtd(aberto.get(pid, 0) + qtd)
            produtos = self.banco.todos(
                """SELECT p.id, p.nome, p.cbarra, p.preco_cent, p.preco_gelada_cent, p.controla_estoque, p.qt_atual, p.venda,
                          s.nome AS categoria, g.nome AS grupo, u.abreviatura AS unidade,
                          EXISTS (SELECT 1 FROM composicoes c WHERE c.produto_id = p.id) AS montado
                   FROM produtos p JOIN subgrupos s ON s.id = p.subgrupo_id JOIN grupos g ON g.id = s.grupo_id
                   JOIN unidades u ON u.id = p.unidade_id WHERE p.ativo = 1""")
            antes = {r["produto_id"]: r for r in self.banco.todos("SELECT * FROM loja_cadastro")}
            primeira = not antes and not self.banco.cfg("loja_comecou")
            retrato = {}
            for p in produtos:
                cadastro = {c: p[c] or ("" if c == "cbarra" else 0) for c in CAMPOS}
                texto, velho = json.dumps(cadastro, sort_keys=True), antes.get(p["id"])
                mudou, nasceu = (velho["mudou_em"], velho["nasceu"]) if velho else (0.0, 0 if primeira else 1)
                if velho is None or velho["dados"] != texto:     # o que já era diferente antes de ligar os caixas não viaja
                    mudou = 0.0 if primeira else self._relogio()
                    self.banco.executar("INSERT INTO loja_cadastro VALUES (?, ?, ?, ?) ON CONFLICT(produto_id) DO UPDATE SET "
                                        "dados = excluded.dados, mudou_em = excluded.mudou_em", (p["id"], texto, mudou, nasceu))
                linha = {"id": p["id"], "nome": p["nome"], "barras": p["cbarra"] or "", "mudou_em": mudou, "novo": nasceu,
                         "saldo": p["qt_atual"] if p["controla_estoque"] else None, "aberto": aberto.get(p["id"], 0)}
                if mudou:
                    linha |= {"cadastro": cadastro, "categoria": p["categoria"], "grupo": p["grupo"], "unidade": p["unidade"],
                              "venda": p["venda"], "montado": p["montado"]}
                retrato[p["id"]] = linha
            if primeira:
                self.banco.cfg_set("loja_comecou", fmt.agora())
            self._cozinha = self._fila_da_cozinha()
        self._retrato = retrato
        self._visto = (self.banco.conexao.execute("PRAGMA data_version").fetchone()[0], self.banco.conexao.total_changes)
        return retrato

    def _fila_da_cozinha(self) -> list[dict]:
        """Os lanches deste caixa que a cozinha ainda não entregou, com a comanda pronta para imprimir em outro computador."""
        fila, papeis, relogio = [], {}, float(self.banco.cfg("loja_relogio") or 0)
        cozinha = Cozinha(self.banco, None)
        for p in cozinha.daqui():
            marca = (p["venda_id"], p["cupom"], json.dumps(p["itens"], sort_keys=True))
            try:
                papeis[marca] = self._papeis.get(marca) or cozinha.texto(p["venda_id"])      # a hora do papel é a do pedido
            except ErroNegocio:
                continue
            quando = time.mktime(time.strptime(p.pop("criado_em")[:19], "%Y-%m-%d %H:%M:%S")) + relogio
            fila.append({**{c: v for c, v in p.items() if c != "minutos"}, "quando": round(quando), "texto": papeis[marca]})
        self._papeis = papeis
        return fila

    # ---------------------------------------------------------------- a volta
    def volta(self) -> bool:
        """Devolve True se alguma coisa mudou, aqui ou lá."""
        retrato = self.retrato()
        aplicados = [r["id"] for r in self.banco.todos("SELECT id FROM loja_aplicados WHERE aplicado_em > datetime('now', '-60 days')")]
        novos = [p for pid, p in retrato.items() if self.completo or self.contado.get(pid) != p]
        sumiu = bool(self.contado.keys() - retrato.keys())
        completo = self.completo or sumiu
        self.contador += 1
        fila = self._cozinha
        resposta = self.falar({
            "caixa": quem_sou(self.banco), "nome": nome_do_caixa(self.banco), "ligacao": self.ligacao, "contador": self.contador, "epoca": self.epoca,
            "desde": self.desde, "completo": completo, "produtos": list(retrato.values()) if completo else novos,
            "feitos": aplicados, "cozinha": fila if completo or fila != self._cozinha_contada else None,
            "recados": [{"id": r["id"], "para": r["caixa"], "venda_id": r["venda_id"], "que": r["que"]} for r in
                        self.banco.todos("SELECT * FROM loja_recados WHERE feito = 0 ORDER BY rowid")],
            "ajustes": [{"id": a["id"], "para": a["caixa"], "produto_id": a["produto_id"], "delta": a["delta"]} for a in
                        self.banco.todos("SELECT * FROM loja_acertos WHERE feito = 0")]})
        outra_epoca = resposta["epoca"] != self.epoca and not completo
        mudou = self._guardar(resposta)
        self.contado, self._cozinha_contada = ({}, None) if outra_epoca else (dict(retrato), fila)
        # O servidor foi trocado ou o arquivo dele apagado: ele ainda não sabe de nada daqui, conta tudo na próxima.
        self.completo, self.epoca, self.desde = outra_epoca, resposta["epoca"], resposta["v"]
        return mudou or bool(novos)

    def _guardar(self, r: dict) -> bool:
        mudou = bool(r["produtos"] or r["ajustes"] or r["feitos"] or r["cozinha"] or r["recados"])
        aqui = {c["id"]: c for c in self.banco.todos("SELECT * FROM loja_caixas")}
        desvio = round(r["agora"] - time.time(), 1)
        if abs(desvio - float(self.banco.cfg("loja_relogio") or 0)) > 2:
            self.banco.cfg_set("loja_relogio", str(desvio))
        with self.banco.transacao():
            la = {c["id"] for c in r["caixas"]}
            for ident in aqui.keys() - la:                       # esquecido no servidor: o saldo dele deixa de contar
                mudou = True
                for sql in ("DELETE FROM loja_cozinha WHERE caixa = ?", "DELETE FROM loja_recados WHERE caixa = ?",
                            "DELETE FROM loja_outros WHERE caixa = ?", "DELETE FROM loja_acertos WHERE caixa = ?",
                            "DELETE FROM loja_caixas WHERE id = ?"):
                    self.banco.executar(sql, (ident,))
            for c in r["caixas"]:
                visto = fmt.agora_dt().timestamp() - c["ha"]
                texto = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(visto))
                antes = aqui.get(c["id"])
                if antes is None or antes["nome"] != c["nome"] or antes["visto_em"][:16] != texto[:16]:       # uma gravação por minuto
                    self.banco.executar("INSERT INTO loja_caixas VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET nome = excluded.nome, "
                                        "visto_em = excluded.visto_em", (c["id"], c["nome"], texto))
            if r["desde"] == 0:                                  # veio a lista inteira
                self.banco.executar("UPDATE loja_outros SET saldo = NULL, aberto = 0")
            for a in r["feitos"]:
                self.banco.executar("UPDATE loja_acertos SET feito = 1 WHERE id = ?", (a,))
                self.banco.executar("UPDATE loja_recados SET feito = 1 WHERE id = ?", (a,))
            for caixa, fila in r["cozinha"].items():
                self.banco.executar("INSERT INTO loja_cozinha VALUES (?, ?) ON CONFLICT(caixa) DO UPDATE SET dados = excluded.dados",
                                    (caixa, json.dumps(fila, ensure_ascii=False)))
            if r["produtos"]:
                self._dos_outros(r["produtos"])
            for a in r["ajustes"]:
                self._acertar(a)
            for recado in r["recados"]:
                if self.banco.executar("INSERT OR IGNORE INTO loja_aplicados VALUES (?, ?)", (recado["id"], fmt.agora())).rowcount:
                    Cozinha(self.banco, None).de_longe(recado["venda_id"], recado["que"])
        return mudou

    def _dos_outros(self, linhas: list[dict]) -> None:
        por_barras, por_nome, meus = {}, {}, {}
        for p in self.banco.todos("SELECT id, nome, cbarra FROM produtos WHERE ativo = 1 ORDER BY id"):
            meus[p["id"]] = p
            por_barras.setdefault(barras(p["cbarra"]), p["id"])
            por_nome.setdefault(norma(p["nome"]), p["id"])
        por_barras.pop("", None)
        for p in linhas:
            ligado = self.banco.um("SELECT meu_id FROM loja_outros WHERE caixa = ? AND produto_id = ?", (p["caixa"], p["id"]))
            meu = ligado["meu_id"] if ligado and ligado["meu_id"] in meus else None
            if meu is None:
                codigo = barras(p["barras"])
                meu = por_barras.get(codigo) if codigo else None
                if meu is None:                                  # mesmo nome com outro código de fábrica é outro produto
                    meu = por_nome.get(norma(p["nome"]))
                    if meu is not None and codigo and barras(meus[meu]["cbarra"]) not in ("", codigo):
                        meu = None
            if p["vivo"] and p.get("cadastro"):
                try:
                    with self.banco.transacao():
                        meu = self._cadastro(p, meu, ja_teve=bool(ligado and ligado["meu_id"]))
                except ErroNegocio as erro:                      # um produto recusado não para os outros
                    self.banco.log("loja_cadastro_recusado", f"{p['nome']}: {erro}"[:200], None)
            self.banco.executar(
                "INSERT INTO loja_outros (caixa, produto_id, nome, barras, saldo, aberto, meu_id) VALUES (?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(caixa, produto_id) DO UPDATE SET nome = excluded.nome, barras = excluded.barras, saldo = excluded.saldo, "
                "aberto = excluded.aberto, meu_id = excluded.meu_id",
                (p["caixa"], p["id"], p["nome"], p["barras"], p["saldo"] if p["vivo"] else None, p["aberto"] if p["vivo"] else 0,
                 meu if meu is not None else ligado["meu_id"] if ligado else None))

    def _cadastro(self, p: dict, meu: int | None, ja_teve: bool = False) -> int | None:
        """Preço e código de barras mudados lá passam para cá, se a mudança de lá é mais nova. Produto que nasceu lá nasce aqui."""
        cad, cadastros = p["cadastro"], CadastroController(self.banco)
        if meu is None:
            # Dose e combo dependem da ficha: quem monta é a pessoa. E o que já foi apagado aqui não ressuscita.
            if ja_teve or not p.get("novo") or p.get("montado"):
                return None
            from src.controllers.produto_controller import ProdutoController
            produtos = ProdutoController(self.banco)
            codigo = cad["cbarra"] if cad["cbarra"] and produtos.buscar_codigo(cad["cbarra"], apenas_venda=False) is None else None
            unidade = (self.banco.valor("SELECT id FROM unidades WHERE abreviatura = ?", (p["unidade"],))
                       or self.banco.valor("SELECT MIN(id) FROM unidades"))
            meu = cadastros.salvar("produtos", {
                "codigo": produtos.proximo_codigo(), "nome": p["nome"], "subgrupo_id": self._categoria(p), "unidade_id": unidade,
                "preco_cent": fmt.fmt_num(cad["preco_cent"]), "preco_gelada_cent": fmt.fmt_num(cad["preco_gelada_cent"]),
                "cbarra": codigo, "cobrar_servico": "N", "venda": "S" if p["venda"] else "N",
                "controla_estoque": "S" if p["saldo"] is not None else "N"})
            self.banco.log("loja_produto_novo", f"{p['nome']} veio de outro caixa", None)
        else:
            daqui = self.banco.um("SELECT mudou_em FROM loja_cadastro WHERE produto_id = ?", (meu,))
            if daqui and daqui["mudou_em"] >= p["mudou_em"]:
                return meu
            atual = dict(self.banco.um("SELECT nome, preco_cent, preco_gelada_cent, cbarra FROM produtos WHERE id = ?", (meu,)))
            valores = {c: fmt.fmt_num(cad[c]) for c in ("preco_cent", "preco_gelada_cent") if (atual[c] or 0) != cad[c]}
            if cad["cbarra"] and cad["cbarra"] != (atual["cbarra"] or ""):
                if self.banco.um("SELECT 1 FROM produtos WHERE cbarra = ? AND id <> ?", (cad["cbarra"], meu)) is None:
                    valores["cbarra"] = cad["cbarra"]
            if valores:
                cadastros.salvar("produtos", valores, meu)
                self.banco.log("loja_cadastro", f"{atual['nome']}: {', '.join(valores)} de outro caixa", None)
        ficou = self.banco.um("SELECT preco_cent, preco_gelada_cent, cbarra FROM produtos WHERE id = ?", (meu,))
        texto = json.dumps({c: ficou[c] or ("" if c == "cbarra" else 0) for c in CAMPOS}, sort_keys=True)
        self.banco.executar("INSERT INTO loja_cadastro VALUES (?, ?, ?, 0) ON CONFLICT(produto_id) DO UPDATE SET dados = excluded.dados, "
                            "mudou_em = excluded.mudou_em", (meu, texto, p["mudou_em"]))     # a mesma hora: não volta como novidade daqui
        return meu

    def _categoria(self, p: dict) -> int:
        for r in self.banco.todos("SELECT id, nome FROM subgrupos ORDER BY id"):
            if norma(r["nome"]) == norma(p["categoria"]):
                return r["id"]
        grupo = next((r["id"] for r in self.banco.todos("SELECT id, nome FROM grupos ORDER BY id") if norma(r["nome"]) == norma(p["grupo"])), None)
        return self.banco.inserir("subgrupos", {"nome": p["categoria"],
                                                "grupo_id": grupo or self.banco.inserir("grupos", {"nome": p["grupo"]})})

    def _acertar(self, a: dict) -> None:
        """Contaram a prateleira em outro caixa. É uma diferença, e vale uma vez só."""
        if self.banco.executar("INSERT OR IGNORE INTO loja_aplicados VALUES (?, ?)", (a["id"], fmt.agora())).rowcount == 0:
            return
        if self.banco.um("SELECT 1 FROM produtos WHERE id = ?", (a["produto_id"],)):
            de = self.banco.valor("SELECT nome FROM loja_caixas WHERE id = ?", (a["de"],)) or "outro caixa"
            EstoqueController(self.banco)._mover(a["produto_id"], float(a["delta"]), "contagem", "loja_acerto", None,
                                                 f"Contagem da loja feita no {de}"[:120], permitir_negativo=True)


def nome_do_caixa(banco) -> str:
    return " ".join((banco.cfg("loja_nome") or "").split())[:30] or f"Caixa {quem_sou(banco)[-6:]}"
