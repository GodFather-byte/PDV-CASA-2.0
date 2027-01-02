"""As regras da venda feita no celular ou tablet (Will Adega).

O aparelho só monta o carrinho. Quem grava, calcula preço, baixa estoque e fecha é o caixa central, pelo mesmo `CaixaController`
da tela de venda e no turno que está aberto nele. Duas saídas, e nenhuma deixa dinheiro na mão de quem está com o aparelho:

- **Pix**: o QR Code aparece no aparelho e a venda fecha sozinha quando o banco confirma;
- **caixa**: a venda entra na fila do caixa central, que recebe em dinheiro, cartão ou no que quiser.

Não existe rota para lançar outro pagamento. O Pix só é dado como cancelado quando o banco confirma que não foi pago: sem
internet a venda fica guardada, nunca some com o dinheiro do cliente.
"""
from __future__ import annotations

import logging
import re
import threading
from datetime import timedelta

from src.controllers.caixa_controller import ABERTAS, CaixaController
from src.controllers.impressao_controller import ImpressaoController
from src.controllers.mais_vendidos_controller import MaisVendidosController
from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.controllers.pix_controller import PixController
from src.controllers import ficha_sangria
from src.core import formatacao as fmt
from src.core import setor_venda
from src.core.erros import ErroEstoqueInsuficiente, ErroNegocio
from src.loja.estoque import EstoqueDaLoja
from src.porteiro.servico import png_qr
from src.totem.pedidos import forma_pix

log = logging.getLogger("pdv.movel")
MAX_ITENS = 60
CHAVE = re.compile(r"[A-Za-z0-9-]{16,64}")
DESTINOS = ("pix", "caixa")


class _SoConta(Exception):
    """Desfaz a transação da prévia depois de o caixa fazer a conta."""


class VendasMovel:
    def __init__(self, banco, operador_id: int, provedor=None, trava=None):
        self.banco, self.operador_id, self.provedor = banco, operador_id, provedor
        self.trava = trava or threading.RLock()
        self.caixa = CaixaController(banco, operador_id)

    # ---------------------------------------------------------------- o que o aparelho mostra
    def situacao(self) -> dict:
        return {"turno": self.caixa.turnos.atual() is not None, "pix": self.pix_disponivel(),
                "no_caixa": len(self.caixa.do_celular())}

    def catalogo(self) -> dict:
        opcoes = OpcoesProdutoController(self.banco)
        campeoes = {p["id"]: n for n, p in enumerate(MaisVendidosController(self.banco).lista())}
        nomes_casco, loja = {}, EstoqueDaLoja(self.banco)
        produtos = []
        for r in self.banco.todos(
                """SELECT p.*, s.nome AS grupo, s.impressora_remota AS da_cozinha, f.sha256 AS foto FROM produtos p JOIN subgrupos s ON s.id = p.subgrupo_id
                   LEFT JOIN produto_fotos f ON f.produto_id = p.id
                   WHERE p.ativo = 1 AND p.venda = 1 ORDER BY p.nome"""):
            p = dict(r)
            if ficha_sangria.eh_ficha(self.banco, p):
                continue                                 # entrega dinheiro da gaveta: só no caixa
            preco = int(self.caixa.produtos.preco_vigente(p))
            if preco <= 0:
                continue
            try:
                grupos = opcoes.grupos(p["id"])
            except ErroNegocio:
                grupos = []
            item = {"id": p["id"], "nome": p["nome"], "preco_cent": preco, "grupo": p["grupo"],
                    "codigos": [c for c in (str(p["codigo"] or "").lstrip("0"), p["cbarra"], p["atalho"]) if c]}
            if p["preco_gelada_cent"]:
                item["gelada_cent"] = int(self.caixa.produtos.preco_gelada_vigente(p))
            if p["da_cozinha"]:
                item["cozinha"] = True
            if p["foto"]:
                item["foto"] = p["foto"][:12]
            if p["aceita_decimal"]:
                item["decimal"] = True
            if p["controla_estoque"]:
                item["estoque"] = loja.total(p)
            if p["id"] in campeoes:
                item["campeao"] = campeoes[p["id"]]
            if p["casco_produto_id"]:
                casco = nomes_casco.setdefault(p["casco_produto_id"], self.caixa.produtos.por_id(p["casco_produto_id"]))
                if casco and casco["ativo"] and casco["venda"]:
                    item["casco_cent"] = int(self.caixa.produtos.preco_vigente(casco))
            if grupos:
                item["opcoes"] = [{"id": g["id"], "nome": g["nome"], "minimo": g["minimo"], "maximo": g["maximo"],
                                   "escolhas": [{"id": o["id"], "nome": o["nome"], "preco_cent": int(o["preco_cent"])}
                                                for o in g["opcoes"]]} for g in grupos]
            produtos.append(item)
        return {"produtos": produtos, "setor": setor_venda.nome_principal(self.banco)}

    def foto(self, produto_id: int) -> bytes | None:
        r = self.banco.um("SELECT miniatura FROM produto_fotos WHERE produto_id = ?", (produto_id,))
        return bytes(r["miniatura"]) if r and r["miniatura"] else None

    def previa(self, dados: dict) -> dict:
        """O total de verdade, com atacado, promoção e preço da noite, sem deixar nada gravado."""
        itens = self._itens(dados)
        conta: dict = {}
        try:
            with self.banco.transacao():
                venda_id = self._lancar(itens)
                conta = {"total_cent": int(self.caixa.recalcular(venda_id)["total"]),
                         "itens": [int(i["total_cent"]) for i in self.caixa.itens(venda_id)]}
                raise _SoConta
        except _SoConta:
            return conta

    def minhas(self) -> dict:
        """As vendas de hoje deste operador pelo celular, da mais nova para a mais antiga."""
        hoje = fmt.agora()[:10]
        vendas = [self._publica(dict(r)) for r in self.banco.todos(
            _LER + " WHERE m.operador_id = ? AND m.criado_em >= ? ORDER BY m.id DESC LIMIT 100", (self.operador_id, hoje))]
        fechadas = [v for v in vendas if v["fechada"]]
        return {"vendas": vendas, "total_cent": sum(v["total_cent"] for v in fechadas), "quantas": len(fechadas),
                "pix_cent": sum(v["total_cent"] for v in fechadas if v["situacao"] == "pago")}

    # ---------------------------------------------------------------- vender
    def vender(self, dados: dict) -> dict:
        chave = dados.get("chave")
        if not isinstance(chave, str) or not CHAVE.fullmatch(chave):
            raise ErroNegocio("Venda sem identificação. Recarregue a página.")
        destino = dados.get("destino")
        if destino not in DESTINOS:
            raise ErroNegocio("No celular a venda é no Pix ou vai para o caixa.")
        itens = self._itens(dados)
        cliente = " ".join(str(dados.get("cliente") or "").split())[:40]
        with self.trava:
            repetida = self._por_chave(chave)            # a resposta se perdeu no Wi-Fi e o aparelho mandou de novo
            if repetida is not None:
                if repetida["operador_id"] != self.operador_id:
                    raise ErroNegocio("Venda de outro operador.")
                return self.consultar(repetida["id"])
            if destino == "pix" and not self.pix_disponivel():
                raise ErroNegocio("O Pix com QR Code não está ligado nesta loja. Mande a venda para o caixa.")
            with self.banco.transacao():                 # tudo ou nada: item recusado não deixa venda pela metade
                venda_id = self._lancar(itens)
                self._conferir_estoque(venda_id)
                nome = self.banco.valor("SELECT nome FROM operadores WHERE id = ?", (self.operador_id,)) or ""
                self.banco.executar("UPDATE vendas SET mensagem = ? WHERE id = ?",
                                    (f"Vendido no celular por {nome}" + (f" · {cliente}" if cliente else ""), venda_id))
                movel_id = self.banco.inserir("movel_vendas", {
                    "chave": chave, "venda_id": venda_id, "operador_id": self.operador_id, "cliente": cliente,
                    "situacao": "aguardando_pix" if destino == "pix" else "no_caixa", "criado_em": fmt.agora()})
        if destino == "caixa":
            self._para_a_cozinha_ja(venda_id)
            return self._publica(self._ler(movel_id))
        try:                                             # fora da trava: a rede do banco não segura os outros aparelhos
            self._cobrar(movel_id)
        except Exception:
            self._apagar(movel_id)                       # o cliente nem viu o QR Code: o carrinho continua no aparelho
            raise
        return self._publica(self._ler(movel_id))

    def consultar(self, movel_id: int) -> dict:
        m = self._minha(movel_id)
        if m["situacao"] == "aguardando_pix" and m["cobranca_id"]:
            if self._pix().verificar(m["cobranca_id"]) == "aprovado":
                self._quitar(m["id"])
            m = self._ler(m["id"])
        return self._publica(m)

    def qr(self, movel_id: int) -> bytes | None:
        m = self._minha(movel_id)
        return png_qr(m["copia_cola"]) if m["situacao"] == "aguardando_pix" and m["copia_cola"] else None

    def mandar_para_o_caixa(self, movel_id: int) -> dict:
        """O cliente desistiu do Pix e vai pagar de outro jeito: a mesma venda passa para a fila do caixa."""
        m = self._minha(movel_id)
        if m["situacao"] == "aguardando_pix" and not self._desistir_do_pix(m):
            with self.trava, self.banco.transacao():
                self._mudar(m["id"], "no_caixa", de="aguardando_pix")
            self._para_a_cozinha_ja(m["venda_id"])
        return self._publica(self._ler(m["id"]))

    def cancelar(self, movel_id: int) -> dict:
        """Desistência enquanto o QR Code está na tela. O que já foi para o caixa só o caixa cancela."""
        m = self._minha(movel_id)
        if m["situacao"] in ("no_caixa", "assumida"):
            raise ErroNegocio("Esta venda já está no caixa. Peça para cancelar lá.")
        if m["situacao"] == "aguardando_pix" and not self._desistir_do_pix(m):
            self._cancelar(m["id"], "Cliente desistiu do Pix no celular")
        return self._publica(self._ler(m["id"]))

    def varrer(self) -> None:
        """O aparelho descarregou ou saiu do Wi-Fi com o QR Code na tela: o caixa confirma ou encerra a venda sozinho."""
        minutos = max(1, self.banco.cfg_int("pix_expira_min", 15))
        corte = (fmt.agora_dt() - timedelta(minutes=minutos)).strftime("%Y-%m-%d %H:%M:%S")
        for r in self.banco.todos("SELECT id, operador_id, criado_em FROM movel_vendas WHERE situacao = 'aguardando_pix' "
                                  "AND cobranca_id IS NOT NULL"):
            dono = VendasMovel(self.banco, r["operador_id"], self.provedor, self.trava)
            try:
                m = dono._ler(r["id"])
                if r["criado_em"] >= corte:
                    dono.consultar(r["id"])
                elif not dono._desistir_do_pix(m):
                    dono._cancelar(r["id"], "Pix do celular expirou sem pagamento")
            except ErroNegocio as erro:
                log.info("Pix do celular %s continua em aberto: %s", r["id"], erro)
        # O caixa assumiu com o Pix sem resposta: se o banco confirmar depois, a cobrança aparece nele como Pix sem venda.
        for r in self.banco.todos("SELECT c.id FROM movel_vendas m JOIN pix_cobrancas c ON c.id = m.cobranca_id "
                                  "WHERE m.situacao = 'assumida' AND c.situacao = 'pendente'"):
            self._pix().verificar(r["id"])

    # ---------------------------------------------------------------- Pix
    def pix_disponivel(self) -> bool:
        return (self._pix().ligado() and bool((self.banco.cfg("pix_mp_token") or "").strip())
                and forma_pix(self.banco) is not None)

    def _pix(self) -> PixController:
        return PixController(self.banco, self.operador_id, self.provedor)

    def _cobrar(self, movel_id: int) -> None:
        m = self._ler(movel_id)
        cobranca = self._pix().iniciar(m["venda_id"], int(m["total_cent"]))
        self.banco.executar("UPDATE movel_vendas SET cobranca_id = ? WHERE id = ?", (cobranca["id"], movel_id))

    def _desistir_do_pix(self, m: dict) -> bool:
        """True se o cliente já tinha pago (a venda foi fechada). Sem a palavra do banco, não desiste: levanta erro."""
        pix = self._pix()
        cobranca = pix.obter(m["cobranca_id"])
        situacao = cobranca["situacao"]
        if situacao == "pendente":
            resposta = pix.provedor().cancelar(cobranca["provedor_id"])
            if resposta.situacao not in ("cancelado", "expirado", "aprovado"):
                resposta = pix.consultar_provedor(cobranca["provedor_id"])
            situacao = pix.aplicar(cobranca["id"], resposta) if resposta.situacao is not None else None
        if situacao == "aprovado":
            self._quitar(m["id"])
            return True
        if situacao not in ("cancelado", "expirado", "erro"):
            raise ErroNegocio("Não consegui confirmar com o banco se o cliente pagou. Confira a internet e tente de novo.")
        return False

    def _quitar(self, movel_id: int) -> None:
        with self.trava:
            with self.banco.transacao():                 # o dinheiro primeiro: se o fechamento falhar, o pagamento já está na venda
                m = self._ler(movel_id)
                if m["situacao"] != "aguardando_pix":    # o caixa assumiu, ou outra conferência chegou antes
                    return
                cobranca = self._pix().obter(m["cobranca_id"])
                if cobranca["situacao"] != "aprovado":
                    return
                if not cobranca["pagamento_id"]:
                    pagamento = self.caixa.adicionar_pagamento(m["venda_id"], forma_pix(self.banco), cobranca["valor_cent"])
                    self._pix().vincular(cobranca["id"], pagamento)
            try:
                with self.banco.transacao():
                    self.caixa.fechar(m["venda_id"])
                    self._mudar(movel_id, "pago", de="aguardando_pix")
            except ErroNegocio as erro:
                self._mudar(movel_id, "no_caixa", de="aguardando_pix")
                self.banco.log("movel_pix_sem_fechar", f"venda {m['venda_id']}: {erro}", self.operador_id)
                return
        self._imprimir_cozinha(m["venda_id"])

    # ---------------------------------------------------------------- por dentro
    def _lancar(self, itens: list[dict]) -> int:
        venda_id = self.caixa._nova("balcao")
        for i in itens:
            self.caixa.adicionar_item(venda_id, i["produto_id"], i["quantidade"], observacao=i["observacao"] or None,
                                      temperatura=i["temperatura"], opcoes_ids=i["opcoes"] or None,
                                      quantidade_cascos=i["cascos"])
        if int(self.caixa.recalcular(venda_id)["total"]) <= 0:
            raise ErroNegocio("A venda ficou sem valor. Confira os preços no cadastro.")
        return venda_id

    def _itens(self, dados: dict) -> list[dict]:
        itens = dados.get("itens")
        if not isinstance(itens, list) or not 0 < len(itens) <= MAX_ITENS:
            raise ErroNegocio(f"Ponha de 1 a {MAX_ITENS} itens na venda.")
        return [self._item(i) for i in itens]

    @staticmethod
    def _item(i) -> dict:
        if not isinstance(i, dict) or type(i.get("produto_id")) is not int:
            raise ErroNegocio("Produto inválido.")
        quantidade, cascos = i.get("quantidade", 1), i.get("cascos", 0)
        if type(quantidade) not in (int, float):
            raise ErroNegocio("Quantidade inválida.")
        opcoes = i.get("opcoes") or []
        if not isinstance(opcoes, list) or len(opcoes) > 30 or any(not isinstance(o, str) or len(o) > 40 for o in opcoes):
            raise ErroNegocio("Adicional inválido.")
        return {"produto_id": i["produto_id"], "quantidade": quantidade, "opcoes": opcoes, "cascos": cascos,
                "temperatura": "gelada" if i.get("gelada") is True else "natural",
                "observacao": " ".join(str(i.get("observacao") or "").split())[:80]}

    def _conferir_estoque(self, venda_id: int) -> None:
        """A trava do fechamento, antes de mostrar o QR Code: depois de pago não dá para dizer que faltou."""
        if self.banco.cfg_bool("permitir_venda_sem_estoque", True):
            return
        faltas = self.caixa.estoque._faltas_estoque(self.caixa.estoque._consumos_venda(venda_id))
        if faltas:
            raise ErroEstoqueInsuficiente(faltas)

    def _para_a_cozinha_ja(self, venda_id: int) -> None:
        """Loja que prepara antes de receber: o papel sai já. Com `cozinha_ao_pagar`, quem manda é o caixa, ao fechar."""
        if not self.banco.cfg_bool("cozinha_ao_pagar", False):
            self._imprimir_cozinha(venda_id)

    def _imprimir_cozinha(self, venda_id: int) -> None:
        try:
            impressao = ImpressaoController(self.banco)
            for setor, nome, texto in impressao.pedidos_remotos_da_venda(venda_id):
                impressao.enviar_remoto(texto, nome, setor=setor)
        except Exception as erro:  # noqa: BLE001 - a venda já está gravada: falha de papel não a desfaz
            log.exception("O pedido do celular não foi para a cozinha.")
            self.banco.log("movel_cozinha_falhou", f"venda {venda_id}: {erro}", self.operador_id)

    def _cancelar(self, movel_id: int, motivo: str) -> None:
        with self.trava:
            m = self._ler(movel_id)
            if m["situacao"] != "aguardando_pix":
                return
            with self.banco.transacao():
                if m["status"] in ABERTAS:
                    self.caixa.cancelar_venda(m["venda_id"], motivo)
                self._mudar(movel_id, "cancelado", de="aguardando_pix")

    def _apagar(self, movel_id: int) -> None:
        m = self._ler(movel_id)
        with self.banco.transacao():
            self.banco.executar("DELETE FROM pix_cobrancas WHERE venda_id = ?", (m["venda_id"],))
            self.banco.executar("DELETE FROM itens_venda WHERE venda_id = ?", (m["venda_id"],))
            self.banco.executar("DELETE FROM vendas WHERE id = ?", (m["venda_id"],))

    def _mudar(self, movel_id: int, para: str, de: str) -> None:
        self.banco.executar("UPDATE movel_vendas SET situacao = ? WHERE id = ? AND situacao = ?", (para, movel_id, de))

    def _minha(self, movel_id) -> dict:
        m = self._ler(movel_id) if type(movel_id) is int else None
        if m is None or m["operador_id"] != self.operador_id:
            raise ErroNegocio("Venda não encontrada.")
        return m

    def _por_chave(self, chave: str) -> dict | None:
        r = self.banco.um(_LER + " WHERE m.chave = ?", (chave,))
        return dict(r) if r else None

    def _ler(self, movel_id: int) -> dict | None:
        r = self.banco.um(_LER + " WHERE m.id = ?", (movel_id,))
        return dict(r) if r else None

    def _publica(self, m: dict) -> dict:
        saida = {"id": m["id"], "situacao": m["situacao"], "total_cent": int(m["total_cent"]), "cliente": m["cliente"],
                 "em": m["criado_em"], "fechada": m["status"] == "fechada", "cupom": m["cupom"],
                 "cancelada": m["status"] == "cancelada"}
        if m["situacao"] == "aguardando_pix":
            saida["copia_cola"] = m["copia_cola"] or ""
        elif m["preparo"]:                               # "entregue" na cozinha é o lanche pronto para quem vendeu
            situacoes = set(m["preparo"].split(","))
            saida["cozinha"] = ("pronto" if situacoes == {"entregue"} else "preparando" if situacoes != {"pendente"} else "na fila")
        return saida


_LER = """SELECT m.*, v.status, v.total_cent, v.cupom, c.copia_cola,
                 (SELECT GROUP_CONCAT(DISTINCT i.status_preparo) FROM itens_venda i JOIN produtos_historico pr ON pr.id = i.produto_id
                  JOIN subgrupos s ON s.id = pr.subgrupo_id
                  WHERE i.venda_id = v.id AND i.cancelado = 0 AND s.impressora_remota = 1) AS preparo
          FROM movel_vendas m JOIN vendas v ON v.id = m.venda_id
          LEFT JOIN pix_cobrancas c ON c.id = m.cobranca_id"""
