"""Pix pelo cardápio no pedido da mesa: o caixa gera a cobrança, a nuvem mostra o código e o pedido só chega pago."""
from __future__ import annotations

from datetime import datetime, timedelta
from unittest import mock

from src.core.erros import ErroNegocio
from src.pagamentos.mercadopago_pix import Cobranca, MercadoPagoPix
from src.sync import cardapio_envio, pix_pedido
from src.controllers.pedido_mesa_controller import referencia_pix
from tests.test_pedido_online import BasePedido, _Http
from tests.test_painel_dono import TOKENS, TestClient, cabecalho, nuvem, preparar_lojas


class _MercadoPagoFalso:
    """Guarda as cobranças na memória. `pagar` simula o cliente pagando no banco."""

    def __init__(self):
        self.cobrancas: dict[str, dict] = {}
        self.criadas = 0
        self.fora_do_ar = False
        self.devolucoes: list[tuple[str, str]] = []

    def _resposta(self, c: dict) -> Cobranca:
        return Cobranca({"approved": "aprovado", "pending": "pendente", "cancelled": "expirado"}[c["status"]], c["status"],
                        c["id"], c["copia"], "", {"transaction_amount": c["valor"] / 100, "external_reference": c["ref"]})

    def criar(self, valor_cent, descricao, referencia, email, expira_min=15, agora=None):
        if self.fora_do_ar:
            return Cobranca(None, "Sem conexão com o Mercado Pago.")
        if referencia not in self.cobrancas:                      # idempotente pela referência, como o Mercado Pago
            self.criadas += 1
            self.cobrancas[referencia] = {"id": str(9000 + self.criadas), "ref": referencia, "valor": valor_cent,
                                          "status": "pending", "copia": "00020126" + referencia.ljust(40, "0")}
        return self._resposta(self.cobrancas[referencia])

    def consultar(self, provedor_id):
        if self.fora_do_ar:
            return Cobranca(None, "Sem conexão com o Mercado Pago.")
        return self._resposta(next(c for c in self.cobrancas.values() if c["id"] == provedor_id))

    def devolver(self, provedor_id, referencia):
        self.devolucoes.append((provedor_id, referencia))
        return Cobranca("devolvido", "approved", "1")

    def pagar(self, pedido_id, valor=None, status="approved"):
        c = self.cobrancas[referencia_pix(pedido_id)]
        c["status"] = status
        if valor is not None:
            c["valor"] = valor


class TestePixPeloCardapio(BasePedido):
    def setUp(self):
        super().setUp()
        preparar_lojas()
        from backend.pedido_online import PedidoOnline, PedidoOnlineConfig
        with nuvem.SessionLocal() as db:
            db.query(PedidoOnline).delete()
            db.query(PedidoOnlineConfig).delete()
            db.query(nuvem.Loja).filter(nuvem.Loja.chave_loja.in_(["ADEGA-1", "ADEGA-2"])).update(
                {"edicao": "willadega"}, synchronize_session=False)
            db.commit()
        self.http = TestClient(nuvem.app)
        self.banco.cfg_set("api_url", "http://testserver/v1/sincronizar")
        self.banco.cfg_set("api_token", TOKENS["ADEGA-1"])
        for chave, valor in (("usar_mesas", "S"), ("num_mesas", "5"), ("pix_integrado", "S"), ("pix_mp_token", "APP_USR-teste"),
                             ("pix_email_pagador", "caixa@adega.test"), ("pedido_online_pix", "S")):
            self.banco.cfg_set(chave, valor)
        self.banco.cfg_set("loja_nome", "Adega do Pix")
        cardapio_envio.enviar(self.banco, _Http(self.http))
        self.mp = _MercadoPagoFalso()

    def pedir(self, **extra):
        corpo = {"loja": "ADEGA-1", "mesa": 2, "nome": "Ana", "telefone": "11999990000", "pagamento": "pix_online",
                 "itens": [{"codigo": self.cod_skol, "qtd": 2}], **extra}
        return self.http.post("/v1/cardapio/pedido", json=corpo)

    def situacao(self, numero=1):
        return self.http.get(f"/v1/cardapio/pedido?loja=ADEGA-1&numero={numero}&telefone=11999990000").json()

    def na_fila(self):
        return self.http.get("/v1/pedidos-online", headers=cabecalho()).json()["pedidos"]

    def volta(self, pedidos=None):
        """Uma volta da busca do caixa: lê os pedidos, anda com o Pix e devolve a lista como a tela a recebe."""
        pedidos = self.na_fila() if pedidos is None else pedidos
        pix_pedido.processar(pix_pedido.preparar(self.banco), pedidos, self.mp, _Http(self.http))
        return pedidos

    def test_so_publica_com_a_opcao_o_pix_integrado_e_o_token(self):
        self.assertTrue(self.http.get("/v1/cardapio?loja=ADEGA-1&mesa=2").json()["pedido"]["pix_online"])
        self.assertNotIn("pix_online", [p["chave"] for p in self.http.get("/v1/cardapio?loja=ADEGA-1").json()["pedido"]["pagamentos"]])
        for chave, valor in (("pedido_online_pix", "N"), ("pix_integrado", "N"), ("pix_mp_token", "")):
            antes = self.banco.cfg(chave)
            self.banco.cfg_set(chave, valor)
            self.assertFalse(cardapio_envio.config_pedido(self.banco)["pix_online"], chave)
            self.assertIsNone(pix_pedido.preparar(self.banco), chave)
            self.banco.cfg_set(chave, antes)
        self.assertEqual(self.pedir(mesa=None).status_code, 422, "Pix pelo cardápio é só no pedido da mesa")
        self.banco.cfg_set("pedido_online_pix", "N")
        self.banco.cfg_set("loja_nome", "Adega sem Pix")
        cardapio_envio.enviar(self.banco, _Http(self.http))
        self.assertEqual(self.pedir().status_code, 422)
        token = self.banco.cfg("pix_mp_token")
        self.assertNotIn(token, self.http.get("/v1/cardapio?loja=ADEGA-1&mesa=2").text, "o token nunca sobe para a nuvem")

    def test_do_pedido_ao_pagamento_na_conta_da_mesa(self):
        resposta = self.pedir()
        self.assertEqual(resposta.status_code, 200, resposta.text)
        total = resposta.json()["total_cent"]
        self.assertEqual(resposta.json()["pix"], {"estado": "gerando", "copia_cola": "", "valor_cent": total})
        self.assertFalse(pix_pedido.pronto_para_o_caixa(self.na_fila()[0]))

        pedidos = self.volta()                                     # o caixa gera o código
        self.assertEqual(self.mp.criadas, 1)
        visto = self.situacao()["pix"]
        self.assertEqual((visto["estado"], visto["valor_cent"]), ("aguardando", total))
        self.assertTrue(visto["copia_cola"].startswith("00020126"))
        self.assertNotIn("provedor_id", visto)
        self.assertTrue(pix_pedido.esperando(pedidos))
        self.assertFalse(pix_pedido.pronto_para_o_caixa(pedidos[0]))

        self.volta()                                               # ainda não pagou: nada muda e não gera outro
        self.assertEqual((self.mp.criadas, self.situacao()["pix"]["estado"]), (1, "aguardando"))
        with self.assertRaises(ErroNegocio):                       # sem o dinheiro conferido, a mesa não recebe nada
            self.ctrl.importar(self.na_fila()[0])
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM pedidos_mesa_importados"), 0)
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM pagamentos_venda"), 0)

        self.mp.pagar(pedidos[0]["id"])                            # o cliente pagou no banco
        pedidos = self.volta()
        self.assertEqual(self.situacao()["pix"]["estado"], "pago")
        self.assertTrue(pix_pedido.pronto_para_o_caixa(pedidos[0]))
        self.assertFalse(pix_pedido.esperando(pedidos))

        r = self.ctrl.importar(pedidos[0])                         # o caixa aceita: itens e Pix na conta da mesa
        venda = dict(self.banco.um("SELECT * FROM vendas WHERE id = ?", (r["venda_id"],)))
        self.assertEqual(venda["modalidade"], "mesa")
        self.assertTrue(r["pago"])
        self.assertEqual((r["fechada"], venda["status"]), (True, "fechada"))     # pago: fecha na hora
        pagos = self.banco.todos("SELECT valor_cent, tipo_pagamento_id FROM pagamentos_venda WHERE venda_id = ?", (r["venda_id"],))
        self.assertEqual([p["valor_cent"] for p in pagos], [total])
        cobranca = self.banco.um("SELECT * FROM pix_cobrancas WHERE venda_id = ?", (r["venda_id"],))
        self.assertEqual((cobranca["situacao"], cobranca["valor_cent"], cobranca["referencia"]),
                         ("aprovado", total, referencia_pix(pedidos[0]["id"])))
        self.assertIsNotNone(cobranca["pagamento_id"])
        self.assertTrue(self.ctrl.importar(pedidos[0])["ja_existia"])     # aceitar de novo não lança outro pagamento
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM pagamentos_venda"), 1)

    def test_pago_em_mesa_vazia_fecha_a_venda_e_em_mesa_com_conta_so_abate(self):
        self.banco.cfg_set("cobra_servico_mesa", "S")
        self.pedir()
        primeiro = self.volta()[0]["id"]
        self.mp.pagar(primeiro)
        r = self.ctrl.importar(next(p for p in self.volta() if p["id"] == primeiro))
        venda = dict(self.banco.um("SELECT * FROM vendas WHERE id = ?", (r["venda_id"],)))
        self.assertEqual((r["fechada"], r["motivo_aberta"]), (True, ""))
        self.assertEqual((venda["status"], venda["servico_cent"]), ("fechada", 0))      # o cliente pagou o do cardápio
        self.assertEqual(venda["total_cent"], venda["pago_cent"])
        self.assertTrue(venda["cupom"])
        self.assertEqual(self.caixa.mesas(), [])

        aberta, _ = self.caixa.abrir_mesa(2)                             # agora a mesa tem consumo a pagar
        self.caixa.adicionar_item(aberta, self.skol, 1)
        self.pedir()
        segundo = next(p["id"] for p in self.volta() if p["id"] != primeiro)
        self.mp.pagar(segundo)
        r = self.ctrl.importar(next(p for p in self.volta() if p["id"] == segundo))
        self.assertEqual((r["venda_id"], r["pago"], r["fechada"]), (aberta, True, False))
        self.assertIn("já tinha conta aberta", r["motivo_aberta"])
        self.assertEqual(self.banco.valor("SELECT status FROM vendas WHERE id = ?", (aberta,)), "aberta")
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM pagamentos_venda WHERE venda_id = ?", (aberta,)), 1)

    def test_o_caixa_so_confia_no_mercado_pago(self):
        self.pedir()
        pedidos = self.volta()
        pid = pedidos[0]["id"]
        # Alguém com o token da loja diz "pago" à nuvem sem o dinheiro ter entrado: o caixa confere e não oferece.
        r = self.http.post(f"/v1/pedidos-online/{pid}/pix", json={"estado": "pago", "valor_cent": 1}, headers=cabecalho())
        self.assertEqual(r.json()["estado"], "pago")
        pedidos = self.volta()
        self.assertFalse(pix_pedido.pronto_para_o_caixa(pedidos[0]))
        with self.assertRaises(ErroNegocio):
            self.ctrl.importar(pedidos[0])
        self.mp.pagar(pid, valor=100)                              # pagou menos que o pedido: também não vale
        self.assertFalse(pix_pedido.pronto_para_o_caixa(self.volta()[0]))
        self.mp.cobrancas[referencia_pix(pid)]["ref"] = "outra-venda"     # pagamento de outra coisa
        self.mp.pagar(pid, valor=pedidos[0]["total_cent"])
        self.assertFalse(pix_pedido.pronto_para_o_caixa(self.volta()[0]))

    def test_dois_caixas_e_rede_caindo_geram_um_pix_so(self):
        self.pedir()
        primeiro, segundo = self.na_fila(), self.na_fila()         # dois caixas leram o mesmo pedido "gerando"
        self.volta(primeiro)
        self.volta(segundo)
        self.assertEqual(self.mp.criadas, 1)
        self.assertEqual(primeiro[0]["pix"]["copia_cola"], segundo[0]["pix"]["copia_cola"])
        erro = mock.Mock(criar=lambda *a, **k: Cobranca("erro", "token recusado"))   # um caixa com o token errado
        self.assertEqual(self.pedir(telefone="11988887777").status_code, 200)
        novo = [p for p in self.na_fila() if p["pix"]["estado"] == "gerando"]
        pix_pedido.processar(pix_pedido.preparar(self.banco), novo, erro, _Http(self.http))
        self.assertEqual(novo[0]["pix"]["estado"], "gerando", "erro ao gerar não desfaz: o outro caixa pode gerar")
        self.mp.fora_do_ar = True                                  # Mercado Pago fora: fica como está
        self.volta()
        self.assertEqual(self.situacao()["pix"]["estado"], "aguardando")
        outro = self.http.post(f"/v1/pedidos-online/{primeiro[0]['id']}/pix", headers=cabecalho(),
                               json={"estado": "aguardando", "copia_cola": "00020126" + "9" * 40, "provedor_id": "777"})
        self.assertEqual(outro.status_code, 200)
        self.assertEqual(self.situacao()["pix"]["copia_cola"], primeiro[0]["pix"]["copia_cola"], "o primeiro código vale")
        errado = self.http.post(f"/v1/pedidos-online/{primeiro[0]['id']}/pix", headers=cabecalho(),
                                json={"estado": "pago", "provedor_id": "777", "valor_cent": 5})
        self.assertEqual(errado.status_code, 409)
        de_outra_loja = self.http.post(f"/v1/pedidos-online/{primeiro[0]['id']}/pix", json={"estado": "pago"},
                                       headers={"Authorization": f"Bearer {TOKENS['ADEGA-2']}"})
        self.assertEqual(de_outra_loja.status_code, 404)

    def test_pix_que_vence_ou_nunca_e_gerado_desfaz_o_pedido(self):
        self.pedir()
        pedidos = self.volta()
        self.mp.pagar(pedidos[0]["id"], status="cancelled")        # venceu no Mercado Pago
        self.volta()
        s = self.situacao()
        self.assertEqual((s["situacao"], s["pix"]["estado"]), ("recusado", "falhou"))
        self.assertIn("não foi pago", s["motivo"])
        self.assertEqual(self.na_fila(), [])

        self.assertEqual(self.pedir().status_code, 200)            # caixa fechado: ninguém gera o código
        self.assertEqual(self.situacao(2)["situacao"], "novo")
        from backend import pedido_online
        depois = datetime.now() + timedelta(minutes=pedido_online.PIX_SEM_CODIGO_MIN + 1)
        with mock.patch.object(pedido_online, "_agora", return_value=depois):
            s = self.situacao(2)
        self.assertEqual(s["situacao"], "recusado")
        self.assertIn("Não foi possível gerar o Pix", s["motivo"])

    def test_pedido_sem_pix_segue_como_antes_e_devolucao_usa_a_referencia(self):
        r = self.pedir(pagamento="na_mesa")
        self.assertNotIn("pix", r.json())
        pedidos = self.volta()
        self.assertEqual(self.mp.criadas, 0)
        self.assertTrue(pix_pedido.pronto_para_o_caixa(pedidos[0]))
        venda = self.ctrl.importar(pedidos[0])["venda_id"]
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM pagamentos_venda WHERE venda_id = ?", (venda,)), 0)

        pago = {"id": 55, "pix": {"estado": "pago", "provedor_id": "9001"}}
        self.assertEqual(pix_pedido.devolver({"token_mp": "x"}, pago, self.mp).situacao, "devolvido")
        self.assertEqual(self.mp.devolucoes, [("9001", referencia_pix(55))])

    def test_devolucao_no_mercado_pago_chama_refunds_com_chave_de_idempotencia(self):
        chamadas = []

        class Http:
            def post(self, url, headers=None, timeout=None, json=None):
                chamadas.append((url, headers.get("X-Idempotency-Key")))
                return mock.Mock(status_code=201, json=lambda: {"id": 1, "status": "approved"})

        r = MercadoPagoPix("APP_USR-teste", Http()).devolver("9001", "willpdv-pedido-online-55")
        self.assertEqual(r.situacao, "devolvido")
        self.assertEqual(chamadas, [("https://api.mercadopago.com/v1/payments/9001/refunds",
                                     "devolucao-willpdv-pedido-online-55")])
        recusado = mock.Mock(status_code=400, json=lambda: {"message": "already refunded"})
        self.assertEqual(MercadoPagoPix("t", mock.Mock(post=lambda *a, **k: recusado)).devolver("1", "x").situacao, "erro")
