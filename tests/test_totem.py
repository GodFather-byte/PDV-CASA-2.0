"""Autoatendimento e atendente: comanda, Pix, cozinha e a página da rede local."""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from src.core import formatacao as fmt
from src.core import seguranca
from src.core.erros import ErroEstoqueInsuficiente, ErroNegocio
from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.database.conexao import BancoDados
from src.database.esquema import VERSAO_ESQUEMA
from src.pagamentos.mercadopago_pix import Cobranca
from src.totem.impressao import imprimir_teste
from src.totem.pedidos import PedidosTotem
from src.totem.servico import configurar
from src.totem.servidor import ServidorTotem
from tests.test_caixa import BaseCaixa


class ProvedorFalso:
    def __init__(self):
        self.situacao = "pendente"
        self.criados = []

    def criar(self, valor_cent, descricao, referencia, email, expira_min):
        self.criados.append(valor_cent)
        return Cobranca(situacao="pendente", provedor_id="mp-teste", copia_cola="000201PIXTESTE",
                        imagem_base64="aGVsbG8=")

    def consultar(self, provedor_id):
        return Cobranca(situacao=self.situacao, provedor_id=provedor_id, copia_cola="000201PIXTESTE")

    def cancelar(self, provedor_id):
        if self.situacao == "aprovado":
            return Cobranca(situacao="aprovado", provedor_id=provedor_id, copia_cola="000201PIXTESTE")
        self.situacao = "cancelado"
        return Cobranca(situacao="cancelado", provedor_id=provedor_id)


class TestePedidosTotem(BaseCaixa):
    def setUp(self):
        super().setUp()
        self.ambiente = patch.dict(os.environ, {"PDV_EDICAO": "willrestaurante"})
        self.ambiente.start()
        self.addCleanup(self.ambiente.stop)
        self.banco.cfg_set("servico_pct", "0")
        self.banco.executar("UPDATE operadores SET senha = ? WHERE nome = 'ADM'", (seguranca.gerar_hash("caixa1"),))
        configurar(self.banco, True, 8767, self.adm, "", self.adm)
        self.provedor = ProvedorFalso()
        self.capturas = []
        self.pedidos = PedidosTotem(self.banco, self.adm, enviador=self._guardar, provedor=self.provedor)

    def _guardar(self, texto, dados, nome):
        self.capturas.append((texto, dados, nome))

    def _item(self, observacao="Sem cebola", opcoes=None):
        return {"produto_id": self.agua, "quantidade": 2, "observacao": observacao, "opcoes": opcoes or []}

    def _pedido(self, modo="depois", **extra):
        dados = {"nome": "João", "mesa": "5", "modo": modo, "itens": [self._item()]}
        dados.update(extra)
        return dados

    def test_pagar_depois_abre_comanda_e_imprime_pagar_depois(self):
        resposta = self.pedidos.criar(self._pedido(), "autoatendimento")
        self.assertEqual(resposta["situacao"], "aberto")
        self.assertEqual(resposta["senha"], 1)
        venda = self.banco.um("SELECT * FROM vendas WHERE id = (SELECT venda_id FROM totem_pedidos WHERE senha = 1)")
        self.assertEqual((venda["status"], venda["modalidade"], venda["comanda"], venda["posicao"]),
                         ("aberta", "mesa", 1, resposta["comanda"]))
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM pagamentos_venda WHERE venda_id = ?", (venda["id"],)), 0)
        texto = self.capturas[-1][0]
        self.assertIn("PAGAR DEPOIS", texto)
        self.assertIn("AUTOATENDIMENTO", texto)
        self.assertIn("Sem cebola", texto)
        self.assertIn("João", texto)
        self.assertIn("Mesa: 5", texto)
        self.assertIn("PEDIDO #1", texto)
        self.assertIn("AGUA", texto)
        total = self.caixa.recalcular(venda["id"])["total"]
        self.caixa.adicionar_pagamento(venda["id"], self.tipo("Dinheiro"), total)
        self.caixa.fechar(venda["id"])
        self.assertEqual(self.banco.valor("SELECT status FROM vendas WHERE id = ?", (venda["id"],)), "fechada")
        self.assertIsNotNone(self.turnos.atual())

    def test_pix_confirmado_fecha_a_venda_e_imprime_pago(self):
        self._ligar_pix()
        resposta = self.pedidos.criar(self._pedido("pix"), "autoatendimento")
        self.assertEqual(resposta["situacao"], "aguardando_pix")
        self.assertEqual(resposta["copia_cola"], "000201PIXTESTE")
        self.assertNotIn("pix_mp_token", json.dumps(resposta))
        self.assertEqual(self.capturas, [])
        self.provedor.situacao = "aprovado"
        pago = self.pedidos.consultar(resposta["pedido_id"], resposta["segredo"])
        de_novo = self.pedidos.consultar(resposta["pedido_id"], resposta["segredo"])
        self.assertEqual(pago["situacao"], "pago")
        self.assertEqual(de_novo["senha"], pago["senha"])
        venda = self.banco.um("SELECT * FROM vendas WHERE id = (SELECT venda_id FROM totem_pedidos WHERE id = ?)",
                              (resposta["pedido_id"],))
        self.assertEqual(venda["status"], "fechada")
        self.assertEqual(venda["pago_cent"], venda["total_cent"])
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM pagamentos_venda WHERE venda_id = ?", (venda["id"],)), 1)
        self.assertIn("PAGO", self.capturas[-1][0])
        self.assertNotIn("PAGAR DEPOIS", self.capturas[-1][0])

    def test_pix_inclui_o_servico_no_valor_cobrado(self):
        self._ligar_pix()
        self.banco.cfg_set("servico_pct", "10")
        resposta = self.pedidos.criar(
            {"nome": "Ana", "mesa": "", "modo": "pix", "itens": [
                {"produto_id": self.skol, "quantidade": 1, "observacao": "", "opcoes": []}]},
            "autoatendimento")
        self.assertEqual(resposta["valor_cent"], 880)
        self.assertEqual(self.provedor.criados, [880])
        self.provedor.situacao = "aprovado"
        self.pedidos.consultar(resposta["pedido_id"], resposta["segredo"])
        venda = self.banco.um("SELECT total_cent, pago_cent, status FROM vendas WHERE id = "
                              "(SELECT venda_id FROM totem_pedidos WHERE id = ?)", (resposta["pedido_id"],))
        self.assertEqual((venda["status"], venda["pago_cent"], venda["total_cent"]), ("fechada", 880, 880))

    def test_pix_abandonado_nao_deixa_comanda_aberta(self):
        self._ligar_pix()
        resposta = self.pedidos.criar(self._pedido("pix"), "autoatendimento")
        cancelado = self.pedidos.cancelar(resposta["pedido_id"], resposta["segredo"])
        self.assertEqual(cancelado["situacao"], "cancelado")
        self.assertEqual(self.banco.valor(
            "SELECT COUNT(*) FROM vendas WHERE status IN ('aberta','conta_enviada')"), 0)
        with self.assertRaises(ErroNegocio):
            self.pedidos.consultar(resposta["pedido_id"], "outro-segredo-errado")

    def test_pix_vencido_que_foi_pago_nao_cancela(self):
        self._ligar_pix()
        resposta = self.pedidos.criar(self._pedido("pix"), "autoatendimento")
        self.provedor.situacao = "aprovado"
        self.avancar(minutes=20)
        self.pedidos.catalogo()
        venda = self.banco.um("SELECT status, pago_cent, total_cent FROM vendas WHERE id = "
                              "(SELECT venda_id FROM totem_pedidos WHERE id = ?)", (resposta["pedido_id"],))
        self.assertEqual(venda["status"], "fechada")
        self.assertEqual(venda["pago_cent"], venda["total_cent"])

    def test_pix_vencido_sem_pagamento_cancela(self):
        self._ligar_pix()
        resposta = self.pedidos.criar(self._pedido("pix"), "autoatendimento")
        self.avancar(minutes=20)
        self.pedidos.catalogo()
        self.assertEqual(self.banco.valor("SELECT situacao FROM totem_pedidos WHERE id = ?", (resposta["pedido_id"],)),
                         "cancelado")
        self.assertEqual(self.banco.valor(
            "SELECT COUNT(*) FROM vendas WHERE status IN ('aberta','conta_enviada')"), 0)

    def test_adicional_e_observacao_saem_na_comanda(self):
        opcao = str(uuid4())
        OpcoesProdutoController(self.banco).salvar(self.agua, [{
            "id": str(uuid4()), "nome": "Ponto", "minimo": 1, "maximo": 1,
            "opcoes": [{"id": opcao, "nome": "Bacon", "preco_cent": 350}]}])
        pedido = self._pedido()
        pedido["itens"][0]["opcoes"] = [opcao]
        pedido["itens"][0]["observacao"] = "Sem cebola"
        resposta = self.pedidos.criar(pedido, "autoatendimento")
        texto = self.capturas[-1][0]
        self.assertIn("Bacon", texto)
        self.assertIn("Sem cebola", texto)
        self.assertIn("R$", texto)
        self.assertGreater(resposta["valor_cent"], 700)

    def test_opcao_obrigatoria_vazia_nao_deixa_venda_aberta(self):
        OpcoesProdutoController(self.banco).salvar(self.agua, [{
            "id": str(uuid4()), "nome": "Ponto", "minimo": 1, "maximo": 1,
            "opcoes": [{"id": str(uuid4()), "nome": "Ao ponto", "preco_cent": 0}]}])
        with self.assertRaises(ErroNegocio):
            self.pedidos.criar(self._pedido(), "autoatendimento")
        self.assertEqual(self.banco.valor(
            "SELECT COUNT(*) FROM vendas WHERE status IN ('aberta','conta_enviada')"), 0)

    def test_atendente_registra_pagamento_e_reimprime(self):
        self.banco.cfg_set("controle_garcom", "S")
        resposta = self.pedidos.criar(
            self._pedido("pago", tipo_pagamento_id=self.tipo("Dinheiro")), "atendente")
        self.assertEqual(resposta["situacao"], "pago")
        self.assertIn("ATENDENTE", self.capturas[-1][0])
        self.assertIn("PAGO", self.capturas[-1][0])
        self.pedidos.reimprimir(resposta["pedido_id"])
        self.assertIn("REIMPRESSAO", self.capturas[-1][0])
        venda = self.banco.um("SELECT status FROM vendas WHERE id = (SELECT venda_id FROM totem_pedidos WHERE id = ?)",
                              (resposta["pedido_id"],))
        self.assertEqual(venda["status"], "fechada")

    def test_cardapio_nao_expoe_custo_nem_estoque(self):
        bruto = json.dumps(self.pedidos.catalogo(), ensure_ascii=False)
        self.assertNotIn("custo", bruto)
        self.assertNotIn("qt_atual", bruto)
        self.assertIn("AGUA", bruto)

    def test_sem_nome_de_impressora_vai_para_a_fila_do_cupom(self):
        PedidosTotem(self.banco, self.adm).criar(self._pedido(), "autoatendimento")
        fila = self.banco.um("SELECT destino, tipo FROM fila_impressao ORDER BY id DESC LIMIT 1")
        self.assertEqual((fila["destino"], fila["tipo"]), ("caixa", "totem"))

    def test_impressora_configurada_e_usada_no_envio(self):
        self.banco.cfg_set("totem_impressora", "Cozinha USB")
        self.pedidos.criar(self._pedido(), "autoatendimento")
        self.assertEqual(self.capturas[-1][2], "Cozinha USB")

    def test_outra_edicao_nao_configura(self):
        with patch.dict(os.environ, {"PDV_EDICAO": "willadega"}):
            with self.assertRaises(ErroNegocio):
                configurar(self.banco, True, 8767, self.adm, "", self.adm)

    def test_teste_de_impressao_nao_grava_segredo(self):
        resultado = imprimir_teste(self.banco, "Cozinha USB", self.adm, enviador=self._guardar)
        self.assertTrue(resultado["impresso"])
        self.assertIn("PEDIDO TESTE", self.capturas[-1][0])
        self.assertIn("PAGO", self.capturas[-1][0])
        self.assertNotIn("senha", self.capturas[-1][0].lower())

    def _ligar_pix(self):
        self.banco.cfg_set("pix_integrado", "S")
        self.banco.cfg_set("pix_mp_token", "TESTE-LOCAL")
        self.banco.cfg_set("pix_email_pagador", "loja@example.com")


class TesteHttpTotem(BaseCaixa):
    def setUp(self):
        super().setUp()
        self.ambiente = patch.dict(os.environ, {"PDV_EDICAO": "willrestaurante"})
        self.ambiente.start()
        self.addCleanup(self.ambiente.stop)
        self.banco.cfg_set("servico_pct", "0")
        self.banco.executar("UPDATE operadores SET senha = ? WHERE nome = 'ADM'", (seguranca.gerar_hash("caixa1"),))
        configurar(self.banco, True, 8767, self.adm, "", self.adm)
        self.pasta = tempfile.TemporaryDirectory()
        self.addCleanup(self.pasta.cleanup)
        self.arquivo = str(Path(self.pasta.name) / "totem.db")
        self.banco.copiar_para(self.arquivo)
        self.provedor = ProvedorFalso()
        self.capturas = []
        self.servidor = ServidorTotem(self.arquivo, 0, "127.0.0.1", provedor=self.provedor,
                                       enviador=lambda texto, dados, nome: self.capturas.append(texto))
        self.cabecalho = {"Content-Type": "application/json", "X-Totem-Acao": "1",
                          "Host": "127.0.0.1", "Origin": "http://127.0.0.1"}

    def chamar(self, caminho, dados=None, cabecalho=None, metodo=None):
        status, headers, corpo = self.servidor.tratar(
            metodo or ("GET" if dados is None else "POST"), caminho,
            cabecalho if cabecalho is not None else self.cabecalho,
            b"" if dados is None else json.dumps(dados).encode(), "127.0.0.1")
        if corpo[:1] in (b"{", b"["):
            return status, dict(headers), json.loads(corpo)
        return status, dict(headers), corpo

    def test_pagina_e_manifesto_instalavel(self):
        status, _, corpo = self.chamar("/totem/", metodo="GET")
        self.assertEqual(status, 200)
        self.assertIn(b"manifest.json", corpo)
        self.assertIn(b"apple-mobile-web-app-capable", corpo)
        self.assertIn(b"Funcion", corpo)
        status, _, manifesto = self.chamar("/totem/manifest.json", metodo="GET")
        self.assertEqual(status, 200)
        self.assertEqual(manifesto["display"], "standalone")
        self.assertEqual(manifesto["start_url"], "/totem/")
        self.assertTrue(manifesto["icons"])

    def test_cliente_nao_entra_no_modo_funcionario_sem_senha(self):
        pedido = {"nome": "João", "mesa": "", "modo": "pago", "tipo_pagamento_id": self.tipo("Dinheiro"),
                  "itens": [{"produto_id": self.agua, "quantidade": 1, "observacao": "", "opcoes": []}]}
        self.assertEqual(self.chamar("/totem/api/pedido", pedido)[0], 401)
        self.assertEqual(self.chamar("/totem/api/pedidos", metodo="GET")[0], 401)
        self.assertEqual(self.chamar("/totem/api/entrar", {"nome": "ADM", "senha": "errada"})[0], 401)
        status, headers, _ = self.chamar("/totem/api/entrar", {"nome": "ADM", "senha": "caixa1"})
        self.assertEqual(status, 200)
        sessao = {**self.cabecalho, "Cookie": headers["Set-Cookie"].split(";", 1)[0]}
        self.assertEqual(self.chamar("/totem/api/sessao", metodo="GET", cabecalho=sessao)[2]["funcionario"], True)
        status, _, resposta = self.chamar("/totem/api/pedido", {
            "nome": "Mesa 2", "mesa": "2", "modo": "pago", "tipo_pagamento_id": self.tipo("Dinheiro"),
            "itens": [{"produto_id": self.agua, "quantidade": 1, "observacao": "Sem cebola", "opcoes": []}],
        }, sessao)
        self.assertEqual(status, 200)
        self.assertEqual(resposta["situacao"], "pago")
        self.assertIn("ATENDENTE", self.capturas[-1])
        self.assertIn("PAGO", self.capturas[-1])

    def test_origem_de_outro_site_nao_entra(self):
        externo = {**self.cabecalho, "Origin": "http://outro.example"}
        self.assertEqual(self.chamar("/totem/api/entrar", {"nome": "ADM", "senha": "caixa1"}, externo)[0], 403)

    def test_cardapio_publico_nao_traz_token(self):
        banco = BancoDados(self.arquivo, semear=False)
        try:
            banco.cfg_set("pix_integrado", "S")
            banco.cfg_set("pix_mp_token", "TESTE-LOCAL")
            banco.cfg_set("pix_email_pagador", "loja@example.com")
        finally:
            banco.fechar()
        status, _, dados = self.chamar("/totem/api/cardapio", metodo="GET")
        self.assertEqual(status, 200)
        bruto = json.dumps(dados)
        self.assertNotIn("TESTE-LOCAL", bruto)
        self.assertNotIn("custo", bruto)
        self.assertTrue(dados["pix"])

    def test_pagina_confirma_envio_para_a_cozinha(self):
        status, _, corpo = self.chamar("/totem/app.js", metodo="GET")
        self.assertEqual(status, 200)
        texto = corpo.decode("utf-8")
        self.assertIn("Enviado para a cozinha", texto)
        self.assertIn("A comanda não foi para a cozinha", texto)
        self.assertIn("Reimprimir agora", texto)


class TesteCombosNoTotem(BaseCaixa):
    def setUp(self):
        super().setUp()
        self.ambiente = patch.dict(os.environ, {"PDV_EDICAO": "willrestaurante"})
        self.ambiente.start()
        self.addCleanup(self.ambiente.stop)
        self.banco.executar("UPDATE operadores SET senha = ? WHERE nome = 'ADM'", (seguranca.gerar_hash("caixa1"),))
        configurar(self.banco, True, 8767, self.adm, "", self.adm)
        self.provedor = ProvedorFalso()
        self.capturas = []
        self.pedidos = PedidosTotem(self.banco, self.adm, enviador=self._guardar, provedor=self.provedor)
        self.lanche = self.novo_produto("X-BURGER", 2500, estoque=True, qt=20)
        self.batata = self.novo_produto("BATATA FRITA", 1200, estoque=True, qt=20)
        self.refri = self.novo_produto("COCA-COLA", 800, estoque=True, qt=20)
        self.combo = self.prod.criar_combo("COMBO X-BURGER", 3200, [(self.lanche, 1), (self.batata, 1), (self.refri, 1)])
        self.banco.executar("UPDATE produtos SET texto_sugestao = ? WHERE id = ?", ("Lanche, batata e refrigerante", self.combo))
        self.banco.inserir("produto_fotos", {
            "produto_id": self.combo, "imagem": b"jpeg", "miniatura": b"mini-combo",
            "origem": "teste", "sha256": "abc", "atualizado_em": fmt.agora()})

    def _guardar(self, texto, dados, nome):
        self.capturas.append(texto)

    def _pedir(self, modo="depois", **extra):
        dados = {"nome": "Ana", "mesa": "3", "modo": modo, "itens": [{
            "produto_id": self.combo, "quantidade": 1, "observacao": "Sem cebola", "opcoes": []}]}
        dados.update(extra)
        return dados

    def _cardapio_combo(self):
        return next(p for p in self.pedidos.catalogo()["produtos"] if p["id"] == self.combo)

    def test_cardapio_mostra_preco_foto_componentes_e_esconde_inativo(self):
        card = self._cardapio_combo()
        self.assertTrue(card["combo"])
        self.assertEqual(card["preco_cent"], 3200)
        self.assertEqual(card["descricao"], "Lanche, batata e refrigerante")
        self.assertTrue(card["foto"])
        self.assertFalse(card["servico"])
        self.assertTrue(card["disponivel"])
        self.assertEqual([c["nome"] for c in card["componentes"]], ["BATATA FRITA", "COCA-COLA", "X-BURGER"])
        self.assertEqual(self.pedidos.foto(self.combo), b"mini-combo")
        bruto = json.dumps(self.pedidos.catalogo())
        self.assertNotIn("custo", bruto)
        self.assertNotIn("qt_atual", bruto)
        for campo, valor in (("mostrar_no_cardapio", 0), ("ativo", 0), ("venda", 0)):
            self.banco.executar(f"UPDATE produtos SET {campo} = ? WHERE id = ?", (valor, self.combo))
            self.assertNotIn(self.combo, [p["id"] for p in self.pedidos.catalogo()["produtos"]])
            self.banco.executar(f"UPDATE produtos SET {campo} = 1 WHERE id = ?", (self.combo,))

    def test_pagar_depois_imprime_o_combo_e_so_baixa_estoque_no_fechamento(self):
        self.banco.cfg_set("servico_pct", "10")
        opcao = str(uuid4())
        OpcoesProdutoController(self.banco).salvar(self.combo, [{
            "id": str(uuid4()), "nome": "Ponto", "minimo": 0, "maximo": 1,
            "opcoes": [{"id": opcao, "nome": "Bacon", "preco_cent": 350}]}])
        pedido = self._pedir()
        pedido["itens"].append({"produto_id": self.agua, "quantidade": 1, "observacao": "", "opcoes": []})
        pedido["itens"][0]["opcoes"] = [opcao]
        resposta = self.pedidos.criar(pedido, "autoatendimento")
        self.assertEqual(resposta["situacao"], "aberto")
        self.assertTrue(resposta["impresso"])
        self.assertEqual(resposta["valor_cent"], 3200 + 350 + 350 + 35)
        texto = self.capturas[-1]
        self.assertIn("COMBO X-BURGER", texto)
        self.assertIn("BATATA FRITA", texto)
        self.assertIn("COCA-COLA", texto)
        self.assertIn("X-BURGER", texto)
        self.assertIn("Bacon", texto)
        self.assertIn("Sem cebola", texto)
        self.assertIn("PAGAR DEPOIS", texto)
        self.assertEqual(self.prod.por_id(self.batata)["qt_atual"], 20)
        self.assertEqual(self.prod.por_id(self.refri)["qt_atual"], 20)
        venda_id = self.banco.valor("SELECT venda_id FROM totem_pedidos WHERE id = ?", (resposta["pedido_id"],))
        linha = self.banco.um("SELECT preco_unit_cent, cobra_servico FROM itens_venda WHERE venda_id = ? AND produto_id = ?",
                              (venda_id, self.combo))
        self.assertEqual((linha["preco_unit_cent"], linha["cobra_servico"]), (3550, 0))
        total = self.caixa.recalcular(venda_id)["total"]
        self.caixa.adicionar_pagamento(venda_id, self.tipo("Dinheiro"), total)
        self.caixa.fechar(venda_id)
        self.assertEqual(self.banco.valor("SELECT status FROM vendas WHERE id = ?", (venda_id,)), "fechada")
        self.assertEqual(self.prod.por_id(self.batata)["qt_atual"], 19)
        self.assertEqual(self.prod.por_id(self.refri)["qt_atual"], 19)
        self.assertEqual(self.prod.por_id(self.lanche)["qt_atual"], 19)
        self.assertEqual(self.prod.por_id(self.combo)["qt_atual"], 0)
        self.assertIsNotNone(self.turnos.atual())
        self.assertTrue(self.pedidos.recentes()[0]["impresso"])

    def test_pix_e_funcionario_fecham_pelo_preco_do_combo(self):
        self.banco.cfg_set("servico_pct", "10")
        self._ligar_pix()
        resposta = self.pedidos.criar(self._pedir("pix"), "autoatendimento")
        self.assertEqual(resposta["valor_cent"], 3200)
        self.assertEqual(self.provedor.criados, [3200])
        self.assertEqual(self.capturas, [])
        self.provedor.situacao = "aprovado"
        pago = self.pedidos.consultar(resposta["pedido_id"], resposta["segredo"])
        self.assertEqual(pago["situacao"], "pago")
        self.assertTrue(pago["impresso"])
        self.assertIn("PAGO", self.capturas[-1])
        self.assertIn("BATATA FRITA", self.capturas[-1])
        self.assertNotIn("PAGAR DEPOIS", self.capturas[-1])
        self.assertEqual(self.prod.por_id(self.batata)["qt_atual"], 19)
        venda = self.banco.um("SELECT status, pago_cent, total_cent, cupom FROM vendas WHERE id = "
                              "(SELECT venda_id FROM totem_pedidos WHERE id = ?)", (resposta["pedido_id"],))
        self.assertEqual((venda["status"], venda["pago_cent"], venda["total_cent"]), ("fechada", 3200, 3200))
        self.assertIsNotNone(venda["cupom"])
        self.banco.cfg_set("controle_garcom", "S")
        funcionario = self.pedidos.criar(self._pedir("pago", tipo_pagamento_id=self.tipo("Dinheiro")), "atendente")
        self.assertEqual(funcionario["situacao"], "pago")
        self.assertTrue(funcionario["impresso"])
        self.assertIn("ATENDENTE", self.capturas[-1])
        self.assertEqual(self.prod.por_id(self.batata)["qt_atual"], 18)

    def test_sem_estoque_nao_abre_comanda_nem_imprime(self):
        self.banco.cfg_set("permitir_venda_sem_estoque", "N")
        self.banco.executar("UPDATE produtos SET qt_atual = 0 WHERE id = ?", (self.batata,))
        card = self._cardapio_combo()
        self.assertFalse(card["disponivel"])
        with self.assertRaises(ErroEstoqueInsuficiente) as ctx:
            self.pedidos.criar(self._pedir(), "autoatendimento")
        self.assertIn("BATATA FRITA", str(ctx.exception))
        self.assertEqual(self.capturas, [])
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM vendas WHERE status IN ('aberta','conta_enviada')"), 0)
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM totem_pedidos"), 0)
        self.assertEqual(self.prod.por_id(self.refri)["qt_atual"], 20)

    def test_ficha_e_dose_nao_entram_como_combo(self):
        pao = self.novo_produto("PAO", 100, estoque=True, qt=10, venda="N")
        carne = self.novo_produto("CARNE", 200, estoque=True, qt=10, venda="N")
        burger = self.novo_produto("X-SALADA", 2800)
        self.prod.definir_composicao(burger, [(pao, 1), (carne, 1)])
        garrafa = self.novo_produto("WHISKY", 10000, estoque=True, qt=5)
        dose = self.novo_produto("DOSE WHISKY", 1500)
        self.prod.definir_composicao(dose, [(garrafa, 0.05)])
        nomes = {p["nome"]: p for p in self.pedidos.catalogo()["produtos"]}
        self.assertFalse(nomes["X-SALADA"]["combo"])
        self.assertEqual(nomes["X-SALADA"]["componentes"], [])
        self.assertFalse(nomes["DOSE WHISKY"]["combo"])

    def test_impressao_recusada_avisa_e_deixa_reimprimir(self):
        with patch("src.totem.pedidos.enviar", return_value={"impresso": False, "impressora": "Cozinha USB", "aviso": "sem papel"}):
            resposta = self.pedidos.criar(self._pedir(), "autoatendimento")
        self.assertFalse(resposta["impresso"])
        self.assertEqual(resposta["aviso"], "sem papel")
        self.assertFalse(self.pedidos.recentes()[0]["impresso"])
        de_novo = self.pedidos.reimprimir(resposta["pedido_id"])
        self.assertTrue(de_novo["impresso"])
        self.assertTrue(self.pedidos.recentes()[0]["impresso"])

    def test_categorias_lanches_antes_de_bebidas_e_diversos(self):
        for nome in ("Diversos", "Bebidas", "Porções", "Combos", "Lanches", "Pizzas da nonna"):
            self.banco.executar("INSERT INTO grupos(nome) VALUES (?)", (nome,))
            gid = self.banco.valor("SELECT id FROM grupos WHERE nome = ?", (nome,))
            self.banco.executar("INSERT INTO subgrupos(nome, grupo_id) VALUES (?, ?)", (nome, gid))
            sub = self.banco.valor("SELECT id FROM subgrupos WHERE grupo_id = ?", (gid,))
            self.novo_produto(f"ITEM {nome}", 1000, subgrupo_id=sub)
        grupos = self.pedidos.catalogo()["grupos"]
        self.assertLess(grupos.index("Lanches"), grupos.index("Combos"))
        self.assertLess(grupos.index("Combos"), grupos.index("Porções"))
        self.assertLess(grupos.index("Porções"), grupos.index("Bebidas"))
        self.assertLess(grupos.index("Bebidas"), grupos.index("Diversos"))
        self.assertLess(grupos.index("Pizzas da nonna"), grupos.index("Bebidas"))
        self.assertIn("Lanches", grupos)
        self.assertIn("Pizzas da nonna", grupos)

    def test_banco_antigo_ganha_impresso_sem_apagar_pedido(self):
        import sqlite3
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        caminho = str(Path(pasta.name) / "loja.db")
        BancoDados(caminho).fechar()
        con = sqlite3.connect(caminho)
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("ALTER TABLE totem_pedidos RENAME TO totem_pedidos_novo")
        con.execute("""CREATE TABLE totem_pedidos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            senha INTEGER NOT NULL,
            venda_id INTEGER NOT NULL,
            origem TEXT NOT NULL,
            nome TEXT NOT NULL DEFAULT '',
            mesa TEXT NOT NULL DEFAULT '',
            situacao TEXT NOT NULL,
            cobranca_id INTEGER,
            segredo TEXT NOT NULL,
            ticket TEXT NOT NULL DEFAULT '',
            criado_em TEXT NOT NULL,
            operador_id INTEGER)""")
        con.execute("""INSERT INTO totem_pedidos
                       (senha, venda_id, origem, nome, mesa, situacao, segredo, criado_em)
                       VALUES (7, 1, 'autoatendimento', 'Ana', '', 'aberto', 'segredo-teste', '2026-12-18 12:00:00')""")
        con.execute("DROP TABLE totem_pedidos_novo")
        con.execute("PRAGMA user_version = 64")
        con.commit()
        con.close()
        migrado = BancoDados(caminho)
        self.addCleanup(migrado.fechar)
        colunas = [r[1] for r in migrado.conexao.execute("PRAGMA table_info(totem_pedidos)")]
        self.assertIn("impresso", colunas)
        self.assertIsNone(migrado.valor("SELECT impresso FROM totem_pedidos WHERE senha = 7"))
        self.assertEqual(migrado.valor("PRAGMA user_version"), VERSAO_ESQUEMA)

    def _ligar_pix(self):
        self.banco.cfg_set("pix_integrado", "S")
        self.banco.cfg_set("pix_mp_token", "TESTE-LOCAL")
        self.banco.cfg_set("pix_email_pagador", "loja@example.com")
