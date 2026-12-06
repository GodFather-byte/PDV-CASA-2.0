"""Copiloto respondendo sobre vendas e caixa: hora a hora com os produtos, cupom por cupom, tudo o que vendeu, turno
aberto, fechamentos, sangrias e comandas. As consultas rodam em cima das vendas que o caixa de teste manda à nuvem."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import unittest
from datetime import datetime
from unittest import mock

from tests.test_copiloto import BaseCopiloto, falar, usar
from tests.test_painel_dono import TestClient, nuvem

try:
    from backend import copiloto, copiloto_caixa
except (ImportError, RuntimeError):
    copiloto = copiloto_caixa = None


@unittest.skipIf(TestClient is None or copiloto is None, "Dependências da nuvem ausentes")
class BaseVendas(BaseCopiloto):
    """Uma noite de adega que atravessa a meia-noite: 21h, 22h e 00h30 do dia seguinte, tudo no dia 03/10 da loja."""

    def relogio_da_nuvem(self, quando: datetime):
        relogio = mock.patch.object(copiloto_caixa, "_agora", return_value=quando)
        relogio.start()
        self.addCleanup(relogio.stop)

    def consultar(self, consulta: str, *args, loja: str = "ADEGA-1", **kwargs):
        """Chama uma consulta do copiloto como a conversa chama: uma `Loja` nova, com a sessão fechada no fim."""
        with nuvem.SessionLocal() as db:
            return getattr(copiloto_caixa, consulta)(copiloto.Loja(db, loja, "Adega"), *args, **kwargs)

    def noite(self):
        vid = self.caixa.abrir_balcao()                                         # 21h: 2 SKOL, paga com R$ 20,00
        self.caixa.adicionar_item(vid, self.skol, 2, temperatura="natural")
        self.pagar(vid, "Dinheiro", 2000)
        self.caixa.fechar(vid)
        self.venda_fechada((self.agua, 1), forma="Pix")                         # 21h: 1 AGUA
        self.avancar(hours=1)
        self.com_skol = self.venda_fechada((self.skol, 1), (self.agua, 2), forma="Pix", temperatura="natural")   # 22h
        self.avancar(hours=2, minutes=30)
        self.venda_fechada((self.agua, 3))                                      # 00h30: 3 AGUA
        cancelada = self.venda_fechada((self.agua, 1))
        self.caixa.cancelar_venda(cancelada["id"], "cliente desistiu")
        self.subir()
        self.relogio_da_nuvem(datetime(2026, 10, 4, 0, 40))


class TesteVendasPorHora(BaseVendas):
    def test_cada_hora_traz_as_vendas_e_os_produtos_e_a_madrugada_fica_no_fim(self):
        self.noite()
        r = self.consultar("vendas_por_hora")
        self.assertEqual((r["periodo"], r["dia_vira_as"], r["vendas_fechadas"], r["faturamento"]),
                         ("2026-10-03", "06h", 4, "R$ 45,00"))
        self.assertEqual(r["horas"], [
            {"hora": "21h", "vendas": 2, "faturamento": "R$ 19,50",
             "produtos": ["2 x SKOL: R$ 16,00", "1 x AGUA: R$ 3,50"]},
            {"hora": "22h", "vendas": 1, "faturamento": "R$ 15,00",
             "produtos": ["1 x SKOL: R$ 8,00", "2 x AGUA: R$ 7,00"]},
            {"hora": "00h", "vendas": 1, "faturamento": "R$ 10,50", "produtos": ["3 x AGUA: R$ 10,50"]},
        ])
        self.assertEqual(r["hora_mais_forte"], "21h: R$ 19,50 em 2 venda(s)")
        self.assertEqual(r["aviso"], "")
        self.assertTrue(r["dados_ate"].startswith("2026-10-04 00:30"))

    def test_filtra_por_produto_e_por_faixa_de_hora_que_atravessa_a_meia_noite(self):
        self.noite()
        agua = self.consultar("vendas_por_hora", produto="água")
        self.assertEqual([(h["hora"], h["vendas"], h["faturamento"]) for h in agua["horas"]],
                         [("21h", 1, "R$ 3,50"), ("22h", 1, "R$ 7,00"), ("00h", 1, "R$ 10,50")])
        self.assertEqual(agua["faturamento"], "R$ 21,00")
        self.assertIn("só", agua["so_o_produto"])
        madrugada = self.consultar("vendas_por_hora", hora_de="22h", hora_ate=1)
        self.assertEqual([h["hora"] for h in madrugada["horas"]], ["22h", "00h"])
        self.assertIn("0 a 23", self.consultar("vendas_por_hora", hora_de=30)["erro"])
        nada = self.consultar("vendas_por_hora", produto="vinho")
        self.assertEqual((nada["horas"], nada["aviso"]), ([], "Nenhuma venda desse produto no período."))

    def test_mais_de_um_dia_soma_a_mesma_hora_e_ontem_e_hoje_seguem_o_dia_da_loja(self):
        self.venda_fechada((self.agua, 1))                # 03/10, 21h
        self.avancar(days=1)
        self.venda_fechada((self.agua, 2))                # 04/10, 21h
        self.subir()
        self.relogio_da_nuvem(datetime(2026, 10, 4, 21, 30))
        r = self.consultar("vendas_por_hora", "ontem", "hoje")
        self.assertEqual((r["periodo"], r["dias_com_venda"]), ("2026-10-03 a 2026-10-04", 2))
        self.assertEqual(r["horas"], [{"hora": "21h", "vendas": 2, "faturamento": "R$ 10,50",
                                       "produtos": ["3 x AGUA: R$ 10,50"]}])
        self.assertIn("soma todos os dias", r["observacao"])
        self.assertEqual(self.consultar("vendas_por_hora", "ontem")["faturamento"], "R$ 3,50")

    def test_hora_cheia_de_produtos_e_encurtada_com_aviso_e_nao_cortada_no_meio(self):
        produtos = [self.novo_produto(f"PRODUTO {n:02d}", 100 + n) for n in range(12)]
        self.venda_fechada(*[(pid, 1) for pid in produtos])
        self.subir()
        self.relogio_da_nuvem(datetime(2026, 10, 3, 21, 30))
        cinco = self.consultar("vendas_por_hora", limite_produtos=5)["horas"][0]
        self.assertEqual(len(cinco["produtos"]), 5)
        self.assertEqual(cinco["produtos"][0], "1 x PRODUTO 11: R$ 1,11")          # o de maior valor vem primeiro
        self.assertEqual(cinco["outros"], "mais 7 produtos somando R$ 7,21")
        with mock.patch.object(copiloto_caixa, "LIMITE_TEXTO", 450):
            r = self.consultar("vendas_por_hora")
        self.assertLessEqual(len(json.dumps(r["horas"], ensure_ascii=False)), 450)
        self.assertIn("outros", r["horas"][0])
        self.assertLess(len(r["horas"][0]["produtos"]), 12)
        self.assertIn("encurtada", r["observacao"])
        self.assertEqual(len(self.consultar("vendas_por_hora")["horas"][0]["produtos"]), 12)
        # Mais linhas do que o modelo consegue repetir: sem limite pedido, a hora já vem encurtada, com o resto somado.
        with mock.patch.object(copiloto_caixa, "LINHAS_NA_RESPOSTA", 8):
            resumida = self.consultar("vendas_por_hora")["horas"][0]
        self.assertEqual((len(resumida["produtos"]), resumida["outros"]), (8, "mais 4 produtos somando R$ 4,06"))


class TesteVendasUmaAUma(BaseVendas):
    def test_lista_traz_itens_pagamentos_troco_e_o_cancelamento(self):
        self.noite()
        r = self.consultar("listar_vendas", ordem="antigas")
        self.assertEqual((r["encontradas"], r["fechadas"], r["canceladas"], r["soma_das_fechadas"], r["paginas"]),
                         (5, 4, 1, "R$ 45,00", 1))
        primeira = r["vendas"][0]
        self.assertEqual((primeira["hora"], primeira["situacao"], primeira["operador"], primeira["onde"], primeira["total"]),
                         ("21:00", "fechada", "ADM", "Balcão", "R$ 16,00"))
        self.assertEqual(primeira["itens"], ["2 x SKOL: R$ 16,00"])
        self.assertEqual(primeira["pagamentos"], ["Dinheiro R$ 16,00 (recebeu R$ 20,00, troco R$ 4,00)"])
        self.assertEqual(r["vendas"][2]["itens"], ["1 x SKOL: R$ 8,00", "2 x AGUA: R$ 7,00"])
        self.assertEqual(r["vendas"][2]["pagamentos"], ["Pix R$ 15,00"])
        cancelada = self.consultar("listar_vendas", situacao="cancelada")
        self.assertEqual(cancelada["encontradas"], 1)
        venda = cancelada["vendas"][0]
        self.assertEqual((venda["situacao"], venda["motivo_do_cancelamento"], venda["cancelada_por"], venda["hora"]),
                         ("cancelada", "cliente desistiu", "ADM", "00:30"))

    def test_filtros_por_forma_produto_cupom_e_hora(self):
        self.noite()
        self.assertEqual(self.consultar("listar_vendas", forma="PIX")["encontradas"], 2)
        self.assertEqual(self.consultar("listar_vendas", forma="dinheiro", situacao="fechada")["encontradas"], 2)
        self.assertEqual(self.consultar("listar_vendas", produto="skol")["soma_das_fechadas"], "R$ 31,00")
        self.assertEqual(self.consultar("listar_vendas", hora_de=22, hora_ate=23)["encontradas"], 1)
        self.assertEqual(self.consultar("listar_vendas", operador="fulano")["aviso"],
                         "Nenhuma venda com esses filtros no período.")
        um = self.consultar("listar_vendas", cupom=self.com_skol["cupom"])
        self.assertEqual([v["total"] for v in um["vendas"]], ["R$ 15,00"])
        self.assertIn("fechada ou cancelada", self.consultar("listar_vendas", situacao="aberta")["erro"])
        maiores = self.consultar("listar_vendas", ordem="maiores", situacao="fechada")
        self.assertEqual([v["total"] for v in maiores["vendas"]], ["R$ 16,00", "R$ 15,00", "R$ 10,50", "R$ 3,50"])
        self.assertEqual(self.consultar("listar_vendas", valor_minimo_cent=1500)["encontradas"], 2)
        self.assertIn("62 dias", self.consultar("listar_vendas", "2026-01-01", "2026-06-01")["erro"])

    def test_paginas_das_mais_recentes_para_as_mais_antigas(self):
        self.noite()
        with mock.patch.object(copiloto_caixa, "POR_PAGINA", 2):
            primeira = self.consultar("listar_vendas")
            ultima = self.consultar("listar_vendas", pagina=99)
        self.assertEqual((primeira["pagina"], primeira["paginas"], len(primeira["vendas"])), (1, 3, 2))
        self.assertEqual(primeira["vendas"][0]["hora"], "00:30")
        self.assertEqual((ultima["pagina"], [v["hora"] for v in ultima["vendas"]]), (3, ["21:00"]))

    def test_tudo_o_que_vendeu_produto_por_produto(self):
        self.noite()
        r = self.consultar("produtos_vendidos")
        self.assertEqual((r["vendas_fechadas"], r["produtos_diferentes"], r["valor_dos_itens"], r["mostrando"]),
                         (4, 2, "R$ 45,00", 2))
        self.assertEqual([(p["produto"], p["quantidade"], p["valor"]) for p in r["produtos"]],
                         [("SKOL", "3", "R$ 24,00"), ("AGUA", "6", "R$ 21,00")])
        self.assertEqual([c["valor"] for c in r["categorias"]], ["R$ 45,00"])
        por_quantidade = self.consultar("produtos_vendidos", ordem="quantidade")
        self.assertEqual(por_quantidade["produtos"][0]["produto"], "AGUA")
        so_agua = self.consultar("produtos_vendidos", termo="agua", limite=1)
        self.assertEqual((so_agua["produtos_diferentes"], so_agua["valor_dos_itens"]), (1, "R$ 21,00"))
        um = self.consultar("produtos_vendidos", limite=1)
        self.assertEqual(um["mostrando"], 1)
        self.assertTrue(um["fora_da_lista"].startswith("mais 1 produtos somando R$ 21,00."))
        self.assertIn("Nenhum produto", self.consultar("produtos_vendidos", categoria="não existe")["aviso"])


class TesteResumoECaixa(BaseVendas):
    def test_hoje_e_o_dia_de_trabalho_da_loja_e_nao_o_do_calendario(self):
        self.noite()                                       # o relógio da nuvem marca 00h40 do dia 04
        r = self.consultar("resumo_vendas")
        self.assertEqual((r["periodo"], r["vendas_fechadas"], r["faturamento"], r["ticket_medio"]),
                         ("2026-10-03", 4, "R$ 45,00", "R$ 11,25"))
        self.assertEqual((r["canceladas"], r["canceladas_valor"]), (1, "R$ 3,50"))
        self.assertEqual(r["formas_pagamento"], [{"forma": "Dinheiro", "valor": "R$ 26,50", "vezes": 2},
                                                 {"forma": "Pix", "valor": "R$ 18,50", "vezes": 2}])
        self.assertEqual(r["operadores"], [{"operador": "ADM", "vendas": 4, "faturamento": "R$ 45,00",
                                            "ticket_medio": "R$ 11,25", "descontos": "R$ 0,00"}])
        self.assertEqual(r["mais_vendidos"][0], {"produto": "SKOL", "quantidade": "3", "valor": "R$ 24,00"})
        self.assertNotIn("por_dia", r)
        self.assertIn("vira às 06h", self.consultar("contexto_do_dia"))
        self.assertIn("2026-10-03 (sábado)", self.consultar("contexto_do_dia"))
        varios = self.consultar("resumo_vendas", "2026-10-01", "2026-10-04")
        self.assertEqual(varios["por_dia"], [{"dia": "2026-10-03", "vendas": 4, "faturamento": "R$ 45,00"}])
        # De manhã, depois da virada, já é outro dia: a loja ainda não vendeu nada.
        self.relogio_da_nuvem(datetime(2026, 10, 4, 10, 0))
        manha = self.consultar("resumo_vendas")
        self.assertEqual((manha["periodo"], manha["vendas_fechadas"], manha["aviso"]),
                         ("2026-10-04", 0, copiloto_caixa.SEM_VENDAS))
        self.assertEqual(self.consultar("resumo_vendas", "ontem")["faturamento"], "R$ 45,00")
        self.assertIn("AAAA-MM-DD", self.consultar("resumo_vendas", "semana passada")["erro"])

    def test_turno_aberto_mostra_o_dinheiro_e_no_caixa_esconde_o_esperado_na_gaveta(self):
        self.turnos.movimentar(self.turno, self.adm, "saida", 1500, "malote")
        self.noite()
        esperado = copiloto_caixa.reais(self.turnos.resumo(self.turno)["esperado"])
        dono = self.consultar("situacao_caixas", "dono")
        self.assertEqual((dono["dia_da_loja"], dono["dia_vira_as"], len(dono["caixas"])), ("2026-10-03", "06h", 1))
        caixa = dono["caixas"][0]
        self.assertTrue(caixa["turno_aberto"])
        self.assertEqual((caixa["operador"], caixa["terminal"], bool(caixa["versao"])), ("ADM", 1, True))
        turno = caixa["turno"]
        self.assertEqual((turno["numero"], turno["valor_inicial"], turno["sangrias"], turno["vendas_no_turno"],
                          turno["recebido"], turno["cancelamentos"], turno["esperado_na_gaveta"]),
                         (1, "R$ 100,00", "R$ 15,00", 4, "R$ 45,00", 1, esperado))
        self.assertIn({"forma": "Dinheiro", "valor": "R$ 26,50"}, turno["recebimentos"])
        no_caixa = self.consultar("situacao_caixas", "caixa")["caixas"][0]["turno"]
        self.assertTrue(no_caixa["esperado_na_gaveta"].startswith("Não aparece no caixa"))
        self.assertNotIn(esperado, json.dumps(no_caixa, ensure_ascii=False))
        self.assertIn("erro", self.consultar("situacao_caixas", loja="ADEGA-2"))

    def test_fechamentos_sangrias_e_comandas_abertas(self):
        self.preparar_noite()
        self.subir()
        self.relogio_da_nuvem(datetime(2026, 10, 3, 21, 30))
        r = self.consultar("fechamentos_e_sangrias")
        self.assertEqual(r["periodo"], "2026-09-27 a 2026-10-03")           # sem datas: os últimos 7 dias
        self.assertEqual(len(r["fechamentos"]), 1)
        fechado = r["fechamentos"][0]
        self.assertEqual((fechado["dia"], fechado["turno"], fechado["operador"], fechado["valor_inicial"],
                          fechado["resultado"], fechado["sangrias"], fechado["suprimentos"]),
                         ("2026-10-03", 1, "ADM", "R$ 100,00", "R$ 0,00 (caixa conferido)", "R$ 15,00", "R$ 4,00"))
        self.assertEqual(fechado["contado_na_gaveta"], fechado["esperado_na_gaveta"])
        self.assertEqual(r["sangrias"], [{"dia": "2026-10-03", "hora": "21:00", "valor": "R$ 15,00", "motivo": "malote",
                                          "operador": "ADM", "turno": 1}])
        self.assertEqual(r["total_das_sangrias"], "R$ 15,00")
        self.assertIn("Nenhum turno fechado", self.consultar("fechamentos_e_sangrias", "2026-09-01")["aviso"])
        self.assertEqual(copiloto_caixa._resultado(-500), "falta de R$ 5,00")
        self.assertEqual(copiloto_caixa._resultado(200), "sobra de R$ 2,00")
        comandas = self.consultar("comandas_abertas")
        self.assertEqual(comandas["abertas"], 3)
        com_item = next(c for c in comandas["comandas"] if c["itens"])
        self.assertEqual((com_item["tipo"], com_item["total"], com_item["falta_pagar"]), ("comanda", "R$ 8,00", "R$ 8,00"))
        self.assertTrue(com_item["itens"][0].startswith("1 x SKOL: R$ 8,00"))
        self.assertEqual(comandas["falta_pagar_no_total"], "R$ 8,00")

    def test_loja_sem_comanda_aberta_avisa(self):
        self.noite()
        r = self.consultar("comandas_abertas")
        self.assertEqual((r["abertas"], r["comandas"], r["aviso"]), (0, [], "Nenhuma comanda ou mesa aberta agora."))


class TesteNaConversa(BaseVendas):
    def test_a_ia_recebe_as_vendas_por_hora_e_as_instrucoes_de_resposta_detalhada(self):
        self.ligar_ia()
        self.noite()
        r, chamar = self.conversar([
            usar("vendas_por_hora", {"de": "hoje"}),
            usar("listar_vendas", {"situacao": "cancelada"}, "t2"),
            falar("21h: 2 vendas, R$ 19,50\n2 x SKOL: R$ 16,00\n1 x AGUA: R$ 3,50"),
        ], "me manda as vendas por hora e o que vendeu")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("2 x SKOL: R$ 16,00", r.json()["texto"])
        primeira = chamar.call_args_list[0].args[0]
        self.assertEqual(primeira["max_tokens"], copiloto.MAX_RESPOSTA)
        self.assertGreaterEqual(copiloto.MAX_RESPOSTA, 4096)
        nomes = {f["name"] for f in primeira["tools"]}
        self.assertLessEqual({"resumo_vendas", "vendas_por_hora", "produtos_vendidos", "listar_vendas", "situacao_caixas",
                              "fechamentos_e_sangrias", "comandas_abertas"}, nomes)
        for trecho in ("O dia de trabalho da loja agora é 2026-10-03", "completo e específico", "um bloco por hora",
                       "texto simples", "Não use asterisco"):
            self.assertIn(trecho, primeira["system"])
        por_hora = json.loads(chamar.call_args_list[1].args[0]["messages"][2]["content"][0]["content"])
        self.assertEqual([h["hora"] for h in por_hora["horas"]], ["21h", "22h", "00h"])
        self.assertEqual(por_hora["horas"][0]["produtos"], ["2 x SKOL: R$ 16,00", "1 x AGUA: R$ 3,50"])
        canceladas = json.loads(chamar.call_args_list[2].args[0]["messages"][4]["content"][0]["content"])
        self.assertEqual(canceladas["vendas"][0]["motivo_do_cancelamento"], "cliente desistiu")

    def test_resposta_que_estoura_o_tamanho_avisa_que_parou(self):
        self.ligar_ia()
        cortada = {"stop_reason": "max_tokens", "usage": {"input_tokens": 900, "output_tokens": 4096},
                   "content": [{"type": "text", "text": "21h: 2 vendas, R$ 19,50\n2 x SK"}]}
        r, _ = self.conversar([cortada], "vendas por hora do mês")
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(r.json()["texto"].startswith("21h: 2 vendas"))
        self.assertIn("parou aqui", r.json()["texto"])

    def test_copiloto_aberto_no_caixa_nao_entrega_o_esperado_na_gaveta(self):
        self.ligar_ia()
        self.noite()
        esperado = copiloto_caixa.reais(self.turnos.resumo(self.turno)["esperado"])
        r, chamar = self.conversar([usar("situacao_caixas", {}), falar("O turno 1 está aberto com ADM.")],
                                   "quanto tem que ter na gaveta?", rota="/v1/copiloto/mensagem",
                                   cabecalhos={"Authorization": "Bearer " + self.banco.cfg("api_token")})
        self.assertEqual(r.status_code, 200, r.text)
        resultado = chamar.call_args_list[1].args[0]["messages"][2]["content"][0]["content"]
        self.assertIn("Não aparece no caixa", resultado)
        self.assertNotIn(esperado, resultado)
        dono, chamar = self.conversar([usar("situacao_caixas", {}), falar("Tem que ter o esperado.")], "e na gaveta?")
        self.assertIn(esperado, chamar.call_args_list[1].args[0]["messages"][2]["content"][0]["content"])


class TesteNaCentral(BaseVendas):
    def setUp(self):
        super().setUp()
        self.http = TestClient(nuvem.app, base_url="https://testserver")
        self.addCleanup(self.http.close)

    def test_copiloto_geral_consulta_as_vendas_por_hora_da_loja_escolhida(self):
        self.venda_fechada((self.agua, 2))
        from tests.test_painel_dono import _ClienteSemTimeout
        from src.sync import painel_envio
        painel_envio.enviar(self.banco, _ClienteSemTimeout(TestClient(nuvem.app)))
        self.relogio_da_nuvem(datetime(2026, 10, 3, 21, 30))
        entrada = self.http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                                 headers={"X-Central-Login": "1"})
        self.assertEqual(entrada.status_code, 200, entrada.text)
        r, chamar = self.conversar([usar("vendas_por_hora", {"loja": "ADEGA-1"}), falar("21h: 1 venda.")],
                                   rota="/v1/fornecedor/copiloto/mensagem",
                                   cabecalhos={"X-Central-CSRF": entrada.json()["csrf"]})
        self.assertEqual(r.status_code, 200, r.text)
        primeira = chamar.call_args_list[0].args[0]
        self.assertIn("Cada loja tem o seu dia de trabalho", primeira["system"])
        self.assertIn("loja", next(f for f in primeira["tools"] if f["name"] == "vendas_por_hora")["input_schema"]["required"])
        resultado = json.loads(chamar.call_args_list[1].args[0]["messages"][2]["content"][0]["content"])
        self.assertEqual(resultado["horas"][0]["produtos"], ["2 x AGUA: R$ 7,00"])


if __name__ == "__main__":
    unittest.main()
