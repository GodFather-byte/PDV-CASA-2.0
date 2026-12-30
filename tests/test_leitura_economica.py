"""O painel e as tarefas de fundo da nuvem baixam do banco só o que mudou, e a resposta é a mesma da leitura completa."""
from __future__ import annotations

import copy
import json
import re
import unittest
from datetime import datetime, timedelta

from src.sync import painel_envio
from tests.test_painel_dono import BaseNuvem, TestClient, cabecalho, nuvem, painel

if TestClient is not None:
    from sqlalchemy import event
    from backend import leitura_economica as leitura
    from backend import relatorio_horario
    from backend.database import engine

# A coluna do texto pedida inteira. Como argumento de função (md5, JSON_EXTRACT do SQLite) o texto não sai do banco.
TEXTO_INTEIRO = re.compile(r"(?<!\()painel_(caixas|vendas)\.dados(?: AS \w+)?\s*(?:,|FROM)")


@unittest.skipIf(TestClient is None, "fastapi/httpx não instalados")
class TesteLeituraEconomica(BaseNuvem):
    def setUp(self):
        super().setUp()
        leitura.esquecer()
        self.addCleanup(leitura.esquecer)
        self.lidas: list[str] = []

        def anotar(_con, _cursor, comando, *_resto):
            self.lidas += TEXTO_INTEIRO.findall(comando)

        event.listen(engine, "before_cursor_execute", anotar)
        self.addCleanup(event.remove, engine, "before_cursor_execute", anotar)

    def enviar(self, **corpo):
        r = self.http.post("/v1/painel/envio", json={"enviado_em": "2026-10-03 21:00:00", **corpo}, headers=cabecalho())
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def telas(self, dono):
        saida = {}
        for rota in ("resumo", "produtos?periodo=30d", "historico?dias=30", "vendas",
                     "periodo?de=2026-09-01&ate=2026-10-03", "lucro?de=2026-10-01&ate=2026-10-03"):
            r = self.http.get("/v1/painel/" + rota, headers=dono)
            self.assertEqual(r.status_code, 200, rota + ": " + r.text)
            saida[rota] = r.json()
        return saida

    def vendas_de_teste(self):
        self.venda_fechada((self.skol, 2))
        self.venda_fechada((self.skol, 3))
        self.subir()

    def test_segunda_leitura_igual_e_sem_baixar_nada(self):
        self.vendas_de_teste()
        dono = self.entrar()
        primeira = self.telas(dono)
        self.lidas.clear()
        segunda = self.telas(dono)
        self.assertEqual(self.lidas, [])
        self.assertEqual(primeira, segunda)
        leitura.esquecer()                                   # processo novo: lê tudo de novo e responde igual
        self.assertEqual(self.telas(dono), primeira)
        self.assertEqual(primeira["resumo"]["vendas"]["quantidade"], 2)
        self.assertEqual(primeira["resumo"]["mes"]["quantidade"], 2)
        self.assertEqual(primeira["historico?dias=30"]["dias"][-1]["quantidade"], 2)

    def test_venda_nova_e_cancelamento_aparecem_e_so_eles_sao_baixados(self):
        self.venda_fechada((self.skol, 2))
        vendas = painel_envio.coletar_vendas(self.banco)
        self.enviar(vendas=vendas, retrato=painel_envio.retrato(self.banco))
        dono = self.entrar()
        antes = self.telas(dono)["resumo"]
        nova = copy.deepcopy(vendas[0])
        nova.update(uuid="venda-nova", total_cent=1234, servico_cent=34)
        self.enviar(vendas=[nova])
        com_nova = self.telas(dono)["resumo"]
        self.assertEqual(com_nova["vendas"]["quantidade"], antes["vendas"]["quantidade"] + 1)
        self.assertEqual(com_nova["vendas"]["faturamento_cent"], antes["vendas"]["faturamento_cent"] + 1234)
        self.assertEqual(com_nova["mes"]["faturamento_cent"], antes["mes"]["faturamento_cent"] + 1234)
        self.assertEqual(com_nova["bar"]["servico_mes_cent"], antes["bar"]["servico_mes_cent"] + 34)
        cancelada = {**nova, "status": "cancelada", "motivo_cancelamento": "teste"}
        self.enviar(vendas=[cancelada])
        depois = self.telas(dono)
        self.assertEqual(depois["resumo"]["vendas"]["faturamento_cent"], antes["vendas"]["faturamento_cent"])
        self.assertEqual(depois["resumo"]["vendas"]["canceladas"], antes["vendas"]["canceladas"] + 1)
        self.assertEqual(depois["historico?dias=30"]["dias"][-1]["canceladas"], 1)

    def test_mudanca_direto_no_banco_e_venda_apagada_aparecem(self):
        self.vendas_de_teste()
        dono = self.entrar()
        self.telas(dono)
        with nuvem.SessionLocal() as db:
            linhas = db.query(painel.PainelVenda).filter_by(chave_loja="ADEGA-1").order_by(painel.PainelVenda.id).all()
            linhas[0].total_cent = 5
            db.delete(linhas[1])
            db.commit()
        r = self.telas(dono)["resumo"]
        self.assertEqual((r["vendas"]["quantidade"], r["vendas"]["faturamento_cent"]), (1, 5))

    def test_uma_loja_nao_ve_a_memoria_da_outra(self):
        self.vendas_de_teste()
        self.telas(self.entrar())
        outra = self.telas(self.entrar("ADEGA-2", "senha-forte-2"))["resumo"]
        self.assertEqual((outra["vendas"]["quantidade"], outra["caixas"]), (0, []))

    def test_envio_e_batimento_nao_baixam_o_retrato_guardado(self):
        self.venda_fechada((self.skol, 1))
        retrato = painel_envio.retrato(self.banco)
        self.enviar(vendas=[], retrato=retrato)
        self.lidas.clear()
        self.enviar(vendas=[], retrato={**retrato, "dia_operacional": "2026-10-02"})
        resposta = self.enviar(vendas=[], heartbeat={"terminal_id": retrato["terminal_id"], "vendas_pendentes_envio": 7})
        self.assertTrue(resposta["heartbeat_confirmado"])
        self.assertEqual(self.lidas, [])
        with nuvem.SessionLocal() as db:
            guardado = json.loads(db.query(painel.PainelCaixa).one().dados)
        self.assertEqual((guardado["vendas_pendentes_envio"], guardado["dia_operacional"]), (7, "2026-10-02"))
        self.assertEqual(guardado["estoque"], retrato["estoque"])
        # Depois de um reinício a memória está vazia: o batimento busca o retrato e não perde nada.
        leitura.esquecer()
        self.enviar(vendas=[], heartbeat={"terminal_id": retrato["terminal_id"], "vendas_pendentes_envio": 0})
        with nuvem.SessionLocal() as db:
            guardado = json.loads(db.query(painel.PainelCaixa).one().dados)
        self.assertEqual((guardado["vendas_pendentes_envio"], guardado["estoque"]), (0, retrato["estoque"]))

    def test_retrato_e_batimento_no_mesmo_envio_guardam_o_retrato_novo(self):
        retrato = painel_envio.retrato(self.banco)
        self.enviar(vendas=[], retrato=retrato)
        self.enviar(vendas=[], retrato={**retrato, "dia_operacional": "2026-10-01"},
                    heartbeat={"terminal_id": retrato["terminal_id"], "vendas_pendentes_envio": 3})
        with nuvem.SessionLocal() as db:
            guardado = json.loads(db.query(painel.PainelCaixa).one().dados)
        self.assertEqual((guardado["dia_operacional"], guardado["vendas_pendentes_envio"]), ("2026-10-01", 3))

    def test_relatorio_do_horario_nao_baixa_o_retrato_de_caixa_parado(self):
        fim = datetime(2026, 10, 3, 20)
        with nuvem.SessionLocal() as db:
            for n in range(5):
                db.add(painel.PainelCaixa(chave_loja="ADEGA-1", terminal_id=f"parado-{n}", terminal=n,
                                          dados=json.dumps({"vendas_pendentes_envio": 9}),
                                          momento="2026-09-20 10:00:00", recebido_em="2026-09-20 10:00:00"))
            db.commit()
            self.lidas.clear()
            r = relatorio_horario.situacao_dos_caixas(db, "ADEGA-1", fim - timedelta(hours=12), fim)
        self.assertEqual(self.lidas, [])
        self.assertEqual((r["vivo"], r["completo"], r["falou_no_horario"], r["pendentes"], r["ultimo_contato"]),
                         (False, False, False, 0, "2026-09-20 10:00:00"))

    def test_memoria_respeita_o_limite(self):
        m = leitura._Memoria(10)
        m.guardar("a", "A", 6)
        m.guardar("b", "B", 4)
        self.assertEqual(m.obter("a"), "A")                  # "b" passa a ser o parado há mais tempo
        m.guardar("c", "C", 3)
        self.assertEqual((m.obter("a"), m.obter("b"), m.obter("c")), ("A", None, "C"))
        m.guardar("enorme", "X", 11)
        self.assertIsNone(m.obter("enorme"))


if __name__ == "__main__":
    unittest.main()
