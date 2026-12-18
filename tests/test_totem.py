"""Autoatendimento e atendente: comanda, Pix, cozinha e a página da rede local."""
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from src.core import seguranca
from src.core.erros import ErroNegocio
from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.database.conexao import BancoDados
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
