"""O estoque inteligente: previsão por dia da semana, contagem do dia, compra com folga, sumiço e o raio-x do cadastro."""
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from unittest import mock
from uuid import uuid4

from src.controllers.estoque_controller import EstoqueController
from src.controllers.estoque_inteligente_controller import ACERTO_NEGATIVOS, EstoqueInteligente
from src.core import estoque_inteligente as ei
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio, ErroPermissao
from src.core.nomes_parecidos import palavras, semelhanca
from src.database.conexao import BancoDados
from tests.base import BaseTeste

HOJE = "2026-12-31"                         # quinta-feira
FORTE = {4: 2.0, 5: 3.0, 6: 2.0}            # sexta, sábado e domingo vendem mais


def historico(por_dia, dias=56, hoje=HOJE, pesos=None):
    """{dia: quantidade} dos últimos `dias`, com a semana da loja por cima."""
    pesos = FORTE if pesos is None else pesos
    return {d: por_dia * pesos.get(ei.semana(d), 1.0) for d in (ei.somar(hoje, -n) for n in range(1, dias + 1))}


class TestePrevisao(unittest.TestCase):
    def test_o_peso_do_dia_vem_do_movimento_da_loja(self):
        pesos = ei.pesos_da_semana(historico(1000), HOJE)
        self.assertAlmostEqual(sum(pesos) / 7, 1)
        self.assertGreater(pesos[5], 2.2 * pesos[0])
        self.assertAlmostEqual(pesos[4], pesos[6], delta=0.1)

    def test_loja_que_fecha_na_segunda_nao_espera_venda_na_segunda(self):
        movimento = {d: v for d, v in historico(1000, pesos={}).items() if ei.semana(d) != 0}
        pesos = ei.pesos_da_semana(movimento, HOJE)
        self.assertLess(pesos[0], 0.3)
        self.assertGreater(min(pesos[1:]), 1)

    def test_sem_historia_todo_dia_pesa_igual(self):
        self.assertEqual(ei.pesos_da_semana({}, HOJE), (1.0,) * 7)
        self.assertEqual(ei.pesos_da_semana({HOJE: 5000}, HOJE), (1.0,) * 7)          # hoje ainda não acabou

    def test_preve_o_sabado_pelo_ritmo_do_produto_e_o_peso_do_dia(self):
        pesos = ei.pesos_da_semana(historico(1000), HOJE)
        r = ei.ritmo(historico(10), pesos, HOJE)
        dias = ei.prever(r, pesos, HOJE, 3)                                            # quinta, sexta, sábado
        self.assertAlmostEqual(dias[0].esperado, 10, delta=1.5)
        self.assertAlmostEqual(dias[2].esperado, 30, delta=3)
        self.assertEqual([d.dia for d in dias], ["2026-12-31", "2027-01-01", "2027-01-02"])

    def test_semana_recente_vale_mais(self):
        vendas = {ei.somar(HOJE, -n): (20 if n <= 14 else 5) for n in range(1, 57)}
        media_simples = sum(vendas.values()) / 56
        self.assertGreater(ei.ritmo(vendas, (1.0,) * 7, HOJE).media, media_simples * 1.5)

    def test_produto_novo_nao_carrega_os_dias_em_que_nao_existia(self):
        vendas = {ei.somar(HOJE, -n): 12 for n in range(1, 6)}
        self.assertAlmostEqual(ei.ritmo(vendas, (1.0,) * 7, HOJE).media, 12)
        raro = ei.ritmo({ei.somar(HOJE, -3): 1}, (1.0,) * 7, HOJE, desde=ei.somar(HOJE, -50))
        self.assertLess(raro.media, 0.15)

    def test_dia_sem_mercadoria_nao_derruba_a_media(self):
        vendas = {ei.somar(HOJE, -n): (0 if n <= 5 else 10) for n in range(1, 31)}
        faltou = [ei.somar(HOJE, -n) for n in range(1, 6)]
        self.assertAlmostEqual(ei.ritmo(vendas, (1.0,) * 7, HOJE, em_falta=faltou).media, 10)
        self.assertLess(ei.ritmo(vendas, (1.0,) * 7, HOJE).media, 7)

    def test_o_que_ja_vendeu_hoje_sai_da_conta_e_o_movimento_esperado_multiplica(self):
        r = ei.Ritmo(10, 10, 30)
        um = (1.0,) * 7
        self.assertEqual(ei.prever(r, um, HOJE, 1, vendido_hoje=4)[0].esperado, 6)
        self.assertEqual(ei.prever(r, um, HOJE, 1, vendido_hoje=40)[0].esperado, 0)
        self.assertEqual(ei.prever(r, um, HOJE, 2, movimento=1.5)[1].esperado, 15)

    def test_acaba_e_pode_acabar(self):
        dias = ei.prever(ei.Ritmo(10, 30, 30), (1.0,) * 7, HOJE, 8)
        self.assertEqual(ei.acaba_em(0, dias), 0)
        self.assertEqual(ei.acaba_em(35, dias), 3)
        self.assertLess(ei.acaba_em(35, dias, folga=True), 3)
        self.assertIsNone(ei.acaba_em(500, dias))
        self.assertIsNone(ei.acaba_em(5, ei.prever(ei.SEM_RITMO, (1.0,) * 7, HOJE, 8)))

    def test_compra_cobre_a_media_mais_a_folga_e_respeita_o_minimo(self):
        dias = ei.prever(ei.Ritmo(10, 10, 30), (1.0,) * 7, HOJE, 7)
        quanto = ei.comprar(20, 12, dias)
        self.assertGreater(quanto, 70 - 32)
        self.assertEqual(quanto, int(quanto))
        self.assertEqual(ei.comprar(500, 0, dias), 0)
        self.assertEqual(ei.comprar(-40, 0, dias), ei.comprar(0, 0, dias))             # buraco do sistema não se compra
        self.assertEqual(ei.comprar(1, 0, ei.prever(ei.SEM_RITMO, (1.0,) * 7, HOJE, 7), minimo=6), 5)
        self.assertEqual(ei.em_fardos(30, 12), (3, 36.0))

    def test_nome_do_dia(self):
        self.assertEqual([ei.nome_do_dia(HOJE, n) for n in (0, 1, 2, 3, 6, 7)],
                         ["hoje", "amanhã", "sábado", "domingo", "quarta", "07/01"])


class TesteOQueContar(unittest.TestCase):
    def situacao(self, **k):
        return ei.Situacao(**{"saldo": 10, "media": 2, "valor_dia": 1000, "classe": "A", "dias_sem_contar": 4, **k})

    def test_produto_que_saia_todo_dia_e_parou(self):
        abertos = [ei.somar(HOJE, -n) for n in range(1, 31)]
        vendas = {d: 5 for d in abertos[3:]}                                           # parado há 3 dias
        parado, acaso = ei.chance_de_parar(vendas, abertos, (1.0,) * 7, HOJE)
        self.assertEqual(parado, 3)
        self.assertLess(acaso, 0.01)
        self.assertEqual(ei.por_que_contar(self.situacao(dias_parado=parado, acaso=acaso))[0], "parou")
        self.assertIsNone(ei.por_que_contar(self.situacao(dias_parado=parado, acaso=0.2)))

    def test_quem_vende_de_vez_em_quando_nao_e_suspeito(self):
        abertos = [ei.somar(HOJE, -n) for n in range(1, 31)]
        vendas = {d: 1 for d in abertos[4::3]}
        self.assertGreater(ei.chance_de_parar(vendas, abertos, (1.0,) * 7, HOJE)[1], 0.05)
        self.assertEqual(ei.chance_de_parar({abertos[5]: 3}, abertos[:6], (1.0,) * 7, HOJE)[1], 1.0)   # sem história, sem palpite
        self.assertEqual(ei.chance_de_parar({}, abertos, (1.0,) * 7, HOJE), (0, 1.0))

    def test_ordem_de_gravidade(self):
        def motivo(**k):
            achado = ei.por_que_contar(self.situacao(**k))
            return achado and achado[0]
        self.assertEqual(motivo(saldo=-1), "negativo")
        self.assertEqual(motivo(saldo=0, ja_entrou=False, dias_sem_contar=None), "nunca_entrou")
        self.assertEqual(motivo(dias_sem_contar=None), "nunca_contado")
        self.assertEqual(motivo(diferenca=-6), "diferenca")
        self.assertEqual(motivo(saldo=0), "zerado")
        self.assertEqual(motivo(saldo=900), "demais")
        self.assertEqual(motivo(dias_sem_contar=8), "vencido")
        self.assertIsNone(motivo(dias_sem_contar=8, classe="B"))
        self.assertIsNone(motivo())
        self.assertIsNone(motivo(dias_sem_contar=1, diferenca=-6))                     # acabou de ser contado: um descanso
        self.assertIsNone(motivo(dias_sem_contar=None, media=0, saldo=0))              # cadastro parado e vazio não toma tempo

    def test_classes_e_nota(self):
        classes = ei.classes_abc({1: 800, 2: 150, 3: 40, 4: 10, 5: 0})
        self.assertEqual(classes, {1: "A", 2: "B", 3: "C", 4: "C", 5: "C"})
        bom, velho = self.situacao(valor_dia=300), self.situacao(valor_dia=100, dias_sem_contar=40)
        negativo = self.situacao(valor_dia=100, saldo=-2)
        self.assertEqual(ei.conferido([bom, velho, negativo]), 60)
        self.assertEqual(ei.conferido([]), 0)


class BaseLoja(BaseTeste):
    """Uma loja com oito semanas de venda, mais forte no fim de semana."""
    def setUp(self):
        super().setUp()
        self._hora["t"] = datetime(2026, 12, 31, 20, 0)
        self.adm = self.operador_adm()
        self.est = EstoqueController(self.banco, self.adm)

    def produto(self, nome, qt=0.0, preco=800, custo=400, **extra):
        pid = self.novo_produto(nome, preco=preco, estoque=True, qt=qt, **extra)
        self.banco.executar("UPDATE produtos SET ult_preco_cent = ?, custo_medio_cent = ? WHERE id = ?", (custo, custo, pid))
        return pid

    def vender(self, pid, quantidade, momento, total=None):
        """Uma venda que já aconteceu, com o movimento de estoque dela (sem mexer no saldo de agora)."""
        vid = self.banco.inserir("vendas", {
            "uuid": str(uuid4()), "aberta_em": momento, "fechada_em": momento, "status": "fechada",
            "total_cent": total if total is not None else round(quantidade * 800)})
        self.banco.inserir("movimentos_estoque", {
            "produto_id": pid, "tipo": "venda", "quantidade": -quantidade, "qt_apos": 50, "ref_tipo": "venda", "ref_id": vid,
            "criado_em": momento})

    def historia(self, pid, por_dia, de=1, ate=42, pesos=None):
        for n in range(ate, de - 1, -1):
            dia = ei.somar(HOJE, -n)
            self.vender(pid, por_dia * (FORTE if pesos is None else pesos).get(ei.semana(dia), 1.0), f"{dia} 22:00:00")

    def esperto(self):
        return EstoqueInteligente(self.banco, self.adm)

    def saldo(self, pid):
        return self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (pid,))


class TesteContagemDoDia(BaseLoja):
    def test_escolhe_os_mais_suspeitos_e_a_lista_nao_muda_na_mesma_noite(self):
        cerveja, vodka = self.produto("CERVEJA", qt=-30), self.produto("VODKA", qt=5, preco=9000)
        agua, parado = self.produto("AGUA", qt=10), self.produto("LICOR ANTIGO", qt=0)
        self.historia(cerveja, 20)
        self.historia(vodka, 1)
        self.historia(agua, 4)
        lista = self.esperto().contagem_do_dia(2)
        self.assertEqual([c["nome"] for c in lista], ["CERVEJA", "VODKA"])
        self.assertIn("-30", lista[0]["motivo"])
        self.assertEqual(self.esperto().contagem_do_dia(2), lista)                     # reabrir o programa não troca
        self.assertEqual([c["nome"] for c in self.esperto().contagem_do_dia(4)], ["CERVEJA", "VODKA", "AGUA"])
        self.assertNotIn(parado, [c["produto_id"] for c in self.esperto().contagem_do_dia(10)])
        self._hora["t"] += timedelta(hours=7)                                          # 3h da manhã: a noite ainda é a mesma
        self.assertEqual(len(self.esperto().contagem_do_dia(3)), 3)
        self.assertEqual(self.banco.valor("SELECT COUNT(DISTINCT dia) FROM contagem_do_dia"), 1)

    def test_contar_ajusta_o_saldo_diz_a_diferenca_e_da_baixa_na_lista(self):
        pid = self.produto("CERVEJA", qt=-30)
        self.historia(pid, 20)
        loja = self.esperto()
        loja.contagem_do_dia(1)
        r = loja.contar(pid, 48)
        self.assertEqual((r["antes"], r["ficou"], r["diferenca"], r["valor_cent"], r["primeira"]), (-30, 48, 78, 31200, True))
        self.assertEqual(self.saldo(pid), 48)
        lista = self.esperto().contagem_do_dia(1)
        self.assertEqual((lista[0]["situacao"], lista[0]["quantidade"]), ("contado", 48))
        self._hora["t"] += timedelta(days=1)
        self.assertEqual(self.esperto().contagem_do_dia(5), [])                        # contado ontem: descansa
        self._hora["t"] += timedelta(days=7)
        self.assertEqual([c["produto_id"] for c in self.esperto().contagem_do_dia(5)], [pid])

    def test_contagem_feita_ha_pouco_no_celular_desconta_o_que_vendeu_depois(self):
        pid = self.produto("CERVEJA", qt=100)
        self._hora["t"] += timedelta(minutes=1)
        contado_em = fmt.agora()
        self._hora["t"] += timedelta(minutes=5)
        self.est._mover(pid, -6, "venda", "venda", 1)
        self._hora["t"] += timedelta(minutes=5)
        r = self.esperto().contar(pid, 90, contado_em=contado_em)
        self.assertEqual((self.saldo(pid), r["ficou"], r["diferenca"]), (84, 84, -10))

    def test_pular_tira_da_lista_de_hoje(self):
        pid = self.produto("CERVEJA", qt=-3)
        self.historia(pid, 2)
        loja = self.esperto()
        loja.contagem_do_dia(1)
        loja.pular(pid)
        self.assertEqual(self.esperto().contagem_do_dia(1)[0]["situacao"], "pulado")

    def test_aviso_so_para_quem_controla_estoque_e_com_a_contagem_ligada(self):
        ids = [self.produto(f"PRODUTO {n}", qt=-1) for n in range(4)]
        for pid in ids:
            self.historia(pid, 3, ate=10)
        self.assertEqual(self.esperto().falta_contar(), 0)                             # quatro produtos: loja que não controla
        ids.append(self.produto("PRODUTO 5", qt=-1))
        self.historia(ids[-1], 3, ate=10)
        self.assertEqual(self.esperto().falta_contar(), 5)
        self.esperto().contar(ids[0], 2)
        self.assertEqual(self.esperto().falta_contar(), 4)
        self.banco.cfg_set("contagem_dia_qtd", "0")
        self.assertEqual(self.esperto().falta_contar(), 0)

    def test_operador_sem_nivel_nao_mexe_no_saldo(self):
        pid = self.produto("CERVEJA", qt=10)
        caixa = self.banco.inserir("operadores", {"nome": "ANA", "senha": "x", "nivel": 1})
        with self.assertRaises(ErroPermissao):
            EstoqueInteligente(self.banco, caixa).contar(pid, 3)
        self.assertEqual(self.saldo(pid), 10)

    def test_consultar_nao_grava_movimento_nem_lancamento(self):
        pid = self.produto("CERVEJA", qt=10)
        self.historia(pid, 5)
        antes = [self.banco.valor(f"SELECT COUNT(*) FROM {t}") for t in ("movimentos_estoque", "lancamentos_estoque", "produtos")]
        loja = self.esperto()
        loja.resumo()
        loja.comprar(orcamento_cent=1000)
        self.assertEqual(antes, [self.banco.valor(f"SELECT COUNT(*) FROM {t}")
                                 for t in ("movimentos_estoque", "lancamentos_estoque", "produtos")])


class TesteFaltaECompra(BaseLoja):
    def test_diz_o_dia_em_que_acaba(self):
        pid = self.produto("CERVEJA", qt=50)
        self.historia(pid, 10)                                                         # quinta 10, sexta 20, sábado 30
        item = self.esperto().vai_faltar()[0]
        self.assertEqual((item["nome"], item["acaba"]), ("CERVEJA", 2))
        self.assertEqual((item["quando"], item["talvez"]), ("acaba no sábado", ""))
        self.banco.executar("UPDATE produtos SET qt_atual = 0 WHERE id = ?", (pid,))
        self.assertEqual(self.esperto().vai_faltar()[0]["quando"], "já acabou")
        self.banco.executar("UPDATE produtos SET qt_atual = 5000 WHERE id = ?", (pid,))
        self.assertEqual(self.esperto().vai_faltar(), [])

    def test_venda_de_madrugada_e_da_noite_anterior(self):
        pid = self.produto("CERVEJA", qt=60)
        self.vender(pid, 9, "2026-12-27 02:30:00")                                     # domingo de madrugada: noite de sábado
        vendas, _ = self.esperto()._vendas_e_saldos()
        self.assertEqual(vendas[pid], {"2026-12-26": 9})

    def test_compra_em_fardo_desconta_pedido_a_caminho_e_soma_o_custo(self):
        lata = self.produto("LATA", qt=20, custo=300)
        fardo = self.novo_produto("FARDO LATA 12", preco=9000)
        self.banco.inserir("composicoes", {"produto_id": fardo, "insumo_id": lata, "quantidade": 12})
        self.historia(lata, 10)
        r = self.esperto().comprar(7)
        item = r["itens"][0]
        self.assertEqual(item["comprar"] % 12, 0)
        self.assertEqual((item["fardo"], item["fardos"]), ("FARDO LATA 12", item["comprar"] / 12))
        self.assertEqual(r["total_cent"], item["comprar"] * 300)
        self.assertGreater(item["comprar"] + 20, 100)                                  # a semana inteira vende uns 110
        fornecedor = self.banco.inserir("fornecedores", {"nome": "DISTRIBUIDORA"})
        self.esperto().criar_pedido(fornecedor, [(lata, item["comprar"])])
        self.assertEqual(self.saldo(lata), 20)                                         # pedido não é entrega
        self.assertEqual(self.esperto().comprar(7)["itens"], [])

    def test_orcamento_encurta_os_dias_de_todos_em_vez_de_cortar_produto(self):
        a, b = self.produto("A", custo=500), self.produto("B", custo=500)
        for pid in (a, b):
            self.historia(pid, 10, pesos={})
            self.esperto().contar(pid, 0)
        cheio = self.esperto().comprar(10)
        metade = self.esperto().comprar(10, orcamento_cent=cheio["total_cent"] // 2)
        self.assertLessEqual(metade["total_cent"], cheio["total_cent"] // 2)
        self.assertLess(metade["dias"], 10)
        self.assertEqual([i["nome"] for i in metade["itens"]], ["A", "B"])
        pouco = self.esperto().comprar(10, orcamento_cent=100)
        self.assertEqual(pouco["itens"], [])
        torto = self.produto("SALDO ERRADO", qt=-50, custo=9000)
        self.historia(torto, 10, pesos={})
        com_torto = self.esperto().comprar(10, orcamento_cent=cheio["total_cent"] // 2)
        self.assertEqual((com_torto["dias"], com_torto["certo_cent"]), (metade["dias"], metade["certo_cent"]))      # não come o dinheiro dos outros
        self.assertEqual([i["nome"] for i in com_torto["itens"] if i["duvidoso"]], ["SALDO ERRADO"])
        for ruim in ({"dias": 0}, {"dias": 7, "prazo": 99}, {"dias": 7, "movimento": 9}, {"dias": 7, "orcamento_cent": 0}):
            with self.assertRaises(ErroNegocio):
                self.esperto().comprar(**ruim)

    def test_semana_mais_forte_compra_mais(self):
        pid = self.produto("CERVEJA", qt=0)
        self.historia(pid, 10)
        normal, forte = (self.esperto().comprar(7, movimento=m)["itens"][0]["comprar"] for m in (1.0, 1.5))
        self.assertAlmostEqual(forte / normal, 1.5, delta=0.12)

    def test_mensagem_para_o_fornecedor_nao_mostra_custo_nem_saldo(self):
        pid = self.produto("CERVEJA", qt=3, custo=377)
        self.historia(pid, 10)
        loja = self.esperto()
        texto = loja.mensagem_ao_fornecedor(loja.comprar(7)["itens"], "Adega Teste")
        self.assertIn("CERVEJA", texto)
        self.assertIn("Adega Teste", texto)
        self.assertNotIn("3,77", texto)
        with self.assertRaises(ErroNegocio):
            loja.mensagem_ao_fornecedor([])


class TesteDinheiro(BaseLoja):
    def test_primeira_contagem_acerta_e_so_a_segunda_mede_o_sumico(self):
        pid = self.produto("VODKA", qt=-12, custo=5000)
        self.historia(pid, 1, ate=10)
        self.esperto().contar(pid, 10)
        self.assertEqual(self.esperto().dinheiro()["sumiu"], [])
        self.assertEqual(self.esperto().dinheiro()["apareceu"], [])
        self._hora["t"] += timedelta(days=4)
        self.esperto().contar(pid, 7)
        d = self.esperto().dinheiro()
        self.assertEqual([(s["nome"], s["unidades"], s["valor_cent"]) for s in d["sumiu"]], [("VODKA", 3, 15000)])
        self.assertEqual(d["sumiu_cent"], 15000)

    def test_zerar_os_negativos_nao_vira_contagem_nem_sumico(self):
        pid = self.produto("CERVEJA", qt=-840)
        bom = self.produto("AGUA", qt=5)
        self.historia(pid, 20)
        self.assertEqual(self.esperto().zerar_negativos(), 1)
        self.assertEqual((self.saldo(pid), self.saldo(bom)), (0, 5))
        loja = self.esperto()
        self.assertEqual((loja.dinheiro()["sumiu"], loja.dinheiro()["apareceu"]), ([], []))
        p = next(p for p in loja.produtos if p.id == pid)
        self.assertIsNone(p.situacao.dias_sem_contar)
        self.assertEqual(p.motivo[0], "nunca_entrou")
        loja.contar(pid, 60)
        self.assertEqual(self.esperto().dinheiro()["apareceu"], [])
        with self.assertRaises(ErroNegocio):
            self.esperto().zerar_negativos()

    def test_dia_zerado_vira_venda_perdida(self):
        pid = self.produto("GELO", qt=0, preco=500)
        outro = self.produto("CERVEJA", qt=500)
        self.historia(outro, 10, pesos={})
        for n in range(30, 5, -1):
            self.vender(pid, 10, f"{ei.somar(HOJE, -n)} 22:00:00")
        # entrou mercadoria, vendeu tudo e ficou cinco dias sem
        lanc = self.banco.inserir("lancamentos_estoque", {"tipo": "entrada", "data": "2026-12-01", "criado_em": "2026-12-01 10:00:00"})
        self.banco.inserir("itens_estoque", {"lancamento_id": lanc, "produto_id": pid, "quantidade": 250, "aplicado": 1})
        self.banco.executar("UPDATE movimentos_estoque SET qt_apos = 0 WHERE id = (SELECT MAX(id) FROM movimentos_estoque WHERE "
                            "produto_id = ?)", (pid,))
        faltas = self.esperto().dinheiro()["faltas"]
        self.assertEqual([(f["nome"], f["dias"]) for f in faltas], [("GELO", 5)])
        self.assertAlmostEqual(faltas[0]["unidades"], 50, delta=6)
        self.assertAlmostEqual(faltas[0]["valor_cent"], 25000, delta=3000)


class TesteRaioX(BaseLoja):
    def test_dose_solta_acha_a_garrafa_e_passa_a_baixar_dela(self):
        dose = self.produto("DOSE ETERNETY", qt=-36, preco=1500)
        garrafa = self.produto("GIN ETERNITY TRADICIONAL 900ML", qt=4, preco=12000, custo=6000)
        self.produto("GIN KYRIOS 950ML", qt=1)
        self.historia(dose, 2, ate=10)
        achado = next(a for a in self.esperto().raio_x() if a["chave"] == "doses")
        item = achado["produtos"][0]
        self.assertEqual((item["garrafas"][0]["id"], item["volume_ml"], item["dose_ml"]), (garrafa, 900, 50))
        self.esperto().ligar_dose(dose, garrafa, 900, 50)
        self.assertFalse([a for a in self.esperto().raio_x() if a["chave"] == "doses"])
        consumo = dict(self.est.produtos.consumos(dose, 18))
        self.assertEqual(list(consumo), [garrafa])
        self.assertAlmostEqual(consumo[garrafa], 1, places=2)
        self.assertEqual(self.saldo(dose), 0)
        for ruim in ((dose, dose, 900, 50), (dose, garrafa, 900, 800), (dose, garrafa, 10, 5)):
            with self.assertRaises(ErroNegocio):
                self.esperto().ligar_dose(*ruim)

    def test_cobranca_nao_se_conta_nem_se_compra(self):
        taxa, lata = self.produto("PREÇO ADICIONAL REDBULL CEREJA", qt=-14), self.produto("CERVEJA", qt=-3)
        for pid in (taxa, lata):
            self.historia(pid, 5)
        loja = self.esperto()
        self.assertEqual([c["nome"] for c in loja.contagem_do_dia(5)], ["CERVEJA"])
        self.assertEqual([i["nome"] for i in loja.comprar(7)["itens"]], ["CERVEJA"])
        achado = next(a for a in loja.raio_x() if a["chave"] == "servicos")
        self.assertEqual([p["produto_id"] for p in achado["produtos"]], [taxa])
        for nome, tem in (("TAXA DE ENTREGA", False), ("ADICIONAL BACON", False), ("ENTRADA FEMININA", False), ("DOSE VODKA", False),
                          ("COMBO ABSOLUT", False), ("ADES UVA 1L", True), ("CARVAO NARGUILE", True)):
            self.assertEqual(ei.tem_prateleira(nome), tem, nome)

    def test_garrafa_que_sai_em_dose_nao_esta_parada(self):
        garrafa, licor = self.produto("VODKA 1L", qt=4, custo=5000), self.produto("LICOR", qt=2, custo=3000)
        self.vender(garrafa, 0.05, "2026-12-28 22:00:00")
        self.assertEqual([p["nome"] for p in self.esperto().dinheiro()["parados"]], ["LICOR"])
        self.assertIsNotNone(licor)

    def test_aponta_negativo_combo_sem_custo_e_nunca_entrou(self):
        self.produto("AGUA", qt=-2)
        self.produto("COMBO VODKA", qt=3)
        self.produto("KIT KAT BRANCO", qt=3)
        servico = self.produto("ROSH NARGUILE", qt=0, custo=0)
        self.historia(servico, 3, ate=10)
        achados = {a["chave"]: a for a in self.esperto().raio_x()}
        self.assertEqual(set(achados), {"negativos", "combos", "nunca_entrou", "sem_custo"})
        self.assertEqual([p["nome"] for p in achados["combos"]["produtos"]], ["COMBO VODKA"])
        self.assertEqual([p["nome"] for p in achados["nunca_entrou"]["produtos"]], ["ROSH NARGUILE"])
        self.esperto().parar_de_controlar(servico)
        self.assertNotIn("nunca_entrou", {a["chave"] for a in self.esperto().raio_x()})

    def test_nomes_parecidos(self):
        self.assertEqual(palavras("DOSE BEEFEATER (SABOR A CONFIRMAR)"), ("BEEFEATER",))
        self.assertEqual(semelhanca("DOSE CÎROC RED", "CÎROC RED"), 1)
        self.assertGreater(semelhanca("DOSE BEEFEATER PURO", "BEEFEATER PURO"),
                           semelhanca("DOSE BEEFEATER PURO", "BEEFEATER (SABOR A CONFIRMAR)"))
        self.assertGreater(semelhanca("DOSE JACK DANIEL'S MAÇÃ VERDE", "GARRAFA JACK DANIEL'S MAÇÃ VERDE"),
                           semelhanca("DOSE JACK DANIEL'S MAÇÃ VERDE", "GARRAFA JACK DANIEL'S TRADICIONAL"))
        self.assertLess(semelhanca("DOSE KYRIOS", "RED BULL 250 ML"), 0.55)

    def test_loja_vazia_nao_quebra(self):
        r = self.esperto().resumo()
        self.assertEqual((r["conferido"], r["contar"], r["faltar"], r["comprar"], r["raio_x"]), (0, [], [], [], []))
        self.assertEqual(ACERTO_NEGATIVOS, "Acerto dos negativos")


class TesteEnvioParaNuvem(BaseTeste):
    def test_a_conta_so_e_refeita_quando_muda_algo_ou_passa_o_prazo(self):
        from src.controllers import retaguarda_controller as rc
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        banco = BancoDados(os.path.join(pasta.name, "loja.db"))
        self.addCleanup(banco.fechar)
        self.banco, antes = banco, self.banco
        try:
            pid = self.novo_produto("CERVEJA", preco=800, estoque=True, qt=5)
            adm = self.operador_adm()
            with mock.patch.object(EstoqueInteligente, "para_a_nuvem", side_effect=lambda: {"n": 1}) as conta:
                def secao():
                    return rc.RetaguardaController(banco).estoque_inteligente()
                secao()
                banco.executar("UPDATE produtos SET qt_atual = 4 WHERE id = ?", (pid,))            # vendeu uma: a previsão é a mesma
                secao()
                self.assertEqual(conta.call_count, 1)
                EstoqueInteligente(banco, adm).contar(pid, 9)
                secao()
                self.assertEqual(conta.call_count, 2)
                with mock.patch.object(rc, "ESTOQUE_VALE_SEG", 0):
                    secao()
                self.assertEqual(conta.call_count, 3)
        finally:
            self.banco = antes


if __name__ == "__main__":
    unittest.main()
