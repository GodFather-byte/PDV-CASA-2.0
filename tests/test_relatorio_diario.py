"""Relatório diário de vendas por e-mail (backend/relatorio_diario.py): conteúdo, configuração no painel e envio
uma vez por dia a partir das 08:00."""
from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from tests.test_painel_dono import BaseNuvem, TestClient, nuvem

if TestClient is not None:
    from backend import painel, relatorio_diario as rel
    DISPARAR = rel.disparar_em_segundo_plano          # a função real (o setUp a troca para a nuvem não mandar nada)

DIA = "2026-10-03"                                   # o dia do relógio dos testes do caixa
BRASILIA = timezone(timedelta(hours=-3))


@unittest.skipIf(TestClient is None, "fastapi/httpx não instalados")
class TesteRelatorioDiario(BaseNuvem):
    def setUp(self):
        super().setUp()
        parar = mock.patch.object(rel, "disparar_em_segundo_plano", return_value=False)
        parar.start()
        self.addCleanup(parar.stop)
        with nuvem.SessionLocal() as db:
            db.query(rel.RelatorioDiario).delete()
            db.commit()
        rel._envios_manuais.clear()
        self.enviados = []

    def enviar(self, para, assunto, corpo):
        self.enviados.append((para, assunto, corpo))

    def ligar(self, emails="dono@exemplo.com", ativo=True, ultimo_dia=None):
        with nuvem.SessionLocal() as db:
            db.add(rel.RelatorioDiario(chave_loja="ADEGA-1", emails=emails, ativo=ativo, ultimo_dia=ultimo_dia,
                                       ultimo_status="", atualizado_em=""))
            db.commit()

    # ---- horário
    def test_so_depois_das_oito_e_sempre_o_dia_anterior(self):
        self.assertIsNone(rel.dia_do_relatorio(datetime(2026, 10, 4, 7, 59, tzinfo=BRASILIA)))
        self.assertEqual(rel.dia_do_relatorio(datetime(2026, 10, 4, 8, 0, tzinfo=BRASILIA)), DIA)
        self.assertEqual(rel.dia_do_relatorio(datetime(2026, 10, 4, 23, 30, tzinfo=BRASILIA)), DIA)

    # ---- conteúdo
    def test_relatorio_explica_vendas_pagamentos_produtos_e_caixa(self):
        self.venda_fechada((self.skol, 2))
        self.venda_fechada((self.skol, 1), forma="Pix")
        self.subir()
        with nuvem.SessionLocal() as db:
            assunto, corpo = rel.montar(db, "ADEGA-1", DIA)
        self.assertIn("Adega 1", assunto)
        self.assertIn("03/10", assunto)
        for trecho in ("1) RESUMO DO DIA", "em 2 venda(s)", "Ticket médio", "2) COMO FOI PAGO", "Dinheiro", "Pix",
                       "em 1 pagamento(s)", "3) HORA A HORA", "21h: 2 venda(s)", "4) PRODUTOS VENDIDOS (1)",
                       "5) QUEM VENDEU", "- ADM: 2 venda(s)", "6) CANCELAMENTOS E DESCONTOS",
                       "Nenhum cancelamento e nenhum desconto.", "7) CAIXA", "8) ESTOQUE", "PONTOS DE ATENÇÃO",
                       "sábado, 03/10/2026"):
            self.assertIn(trecho, corpo)
        nome = self.banco.um("SELECT nome FROM produtos WHERE id = ?", (self.skol,))["nome"]
        self.assertIn(nome, corpo)
        self.assertNotIn("GAROTAS", corpo)          # adega sem garotas: a seção não aparece

    def test_dia_sem_vendas_avisa_para_conferir_o_caixa(self):
        with nuvem.SessionLocal() as db:
            assunto, corpo = rel.montar(db, "ADEGA-1", DIA)
        self.assertIn("R$ 0,00", assunto)
        self.assertIn("nenhuma venda chegou", corpo)

    def test_fechamento_com_falta_entra_nos_pontos_de_atencao(self):
        self.venda_fechada((self.skol, 1))
        esperado = self.turnos.resumo(self.turno)["esperado"]
        self.turnos.fechar(self.turno, self.adm, esperado - 500, justificativa="conferir")
        self.subir()
        with nuvem.SessionLocal() as db:
            _, corpo = rel.montar(db, "ADEGA-1", DIA)
        self.assertIn("FALTOU R$ 5,00", corpo)
        self.assertIn("faltou dinheiro no fechamento de caixa", corpo)
        self.assertIn("aberto 21:00 e fechado 21:00: fundo R$ 100,00", corpo)

    def test_relatorio_detalha_cancelamento_sangria_e_gaveta_nao_contada(self):
        self.venda_fechada((self.skol, 1))
        cancelada = self.venda_fechada((self.agua, 1))
        self.caixa.cancelar_venda(cancelada["id"], "cliente desistiu")
        self.turnos.movimentar(self.turno, self.adm, "saida", 500, "malote")
        self.turnos.fechar(self.turno, self.adm, 0, justificativa="não contei")
        self.subir()
        with nuvem.SessionLocal() as db:
            _, corpo = rel.montar(db, "ADEGA-1", DIA)
        for trecho in ("- Cancelada: cupom", "por ADM. Motivo: cliente desistiu", "   - 21:00: R$ 5,00 — malote (ADM)",
                       "um operador declarou R$ 0,00 na gaveta"):
            self.assertIn(trecho, corpo)
        self.assertNotIn("está aberto há", corpo)

    def test_turno_aberto_ha_dias_entra_nos_pontos_de_atencao_so_com_caixa_que_esta_mandando(self):
        self.venda_fechada((self.skol, 1))
        self.banco.executar("UPDATE turnos SET aberto_em = '2026-10-01 09:00:00' WHERE id = ?", (self.turno,))
        self.subir()
        with nuvem.SessionLocal() as db:
            _, corpo = rel.montar(db, "ADEGA-1", DIA)
            self.assertIn("está aberto há 2 dia(s): sem fechar todo dia, a diferença de caixa acumula", corpo)
            for linha in db.query(painel.PainelCaixa).filter_by(chave_loja="ADEGA-1"):
                linha.recebido_em = "2026-01-01 00:00:00"                   # o caixa sumiu: não dá para afirmar nada
            db.commit()
            self.assertNotIn("está aberto há", rel.montar(db, "ADEGA-1", DIA)[1])

    # ---- envio automático
    def test_envia_uma_vez_por_dia_para_cada_email(self):
        self.ligar("dono@exemplo.com,gerente@exemplo.com")
        with nuvem.SessionLocal() as db:
            self.assertEqual(rel.enviar_pendentes(db, DIA, enviar=self.enviar), {"enviados": 1, "falhas": 0})
            self.assertEqual(rel.enviar_pendentes(db, DIA, enviar=self.enviar), {"enviados": 0, "falhas": 0})
            linha = db.get(rel.RelatorioDiario, "ADEGA-1")
            self.assertEqual(linha.ultimo_dia, DIA)
            self.assertIn("2 e-mail(s)", linha.ultimo_status)
        self.assertEqual([e[0] for e in self.enviados], ["dono@exemplo.com", "gerente@exemplo.com"])

    def test_desligado_nao_envia_e_falha_volta_a_ficar_pendente(self):
        self.ligar(ativo=False)
        with nuvem.SessionLocal() as db:
            self.assertEqual(rel.enviar_pendentes(db, DIA, enviar=self.enviar)["enviados"], 0)
            db.query(rel.RelatorioDiario).update({"ativo": True, "ultimo_dia": "2026-10-02"})
            db.commit()

            def quebrar(*_):
                raise RuntimeError("servidor de e-mail fora")
            self.assertEqual(rel.enviar_pendentes(db, DIA, enviar=quebrar), {"enviados": 0, "falhas": 1})
            linha = db.get(rel.RelatorioDiario, "ADEGA-1")
            db.refresh(linha)
            self.assertEqual(linha.ultimo_dia, "2026-10-02")
            self.assertIn("Falhou", linha.ultimo_status)
            self.assertEqual(rel.enviar_pendentes(db, DIA, enviar=self.enviar)["enviados"], 1)

    def test_disparo_em_segundo_plano_respeita_o_horario(self):
        import time
        self.addCleanup(lambda: setattr(rel, "_feito", None))
        with mock.patch.object(rel, "enviar_pendentes", return_value={"enviados": 0, "falhas": 0}) as envio:
            rel._feito, rel._proxima_tentativa = None, 0.0
            self.assertFalse(DISPARAR(datetime(2026, 10, 4, 7, 0, tzinfo=BRASILIA)))
            self.assertTrue(DISPARAR(datetime(2026, 10, 4, 8, 5, tzinfo=BRASILIA)))
            for _ in range(100):
                if rel._feito == DIA:
                    break
                time.sleep(0.05)
            self.assertEqual(rel._feito, DIA)
            self.assertFalse(DISPARAR(datetime(2026, 10, 4, 9, 0, tzinfo=BRASILIA)))
            envio.assert_called_once()

    # ---- o dia que vira às 8h (a loja que troca de caixa às 8h e fecha o dia junto)
    def as_(self, dia, hora, minuto=0):
        self._hora["t"] = datetime(2026, 10, dia, hora, minuto)

    def pendentes_as(self, dia, hora, minuto, enviar=None):
        """Uma passada do envio com o relógio da nuvem nesta hora de Brasília."""
        agora = datetime(2026, 10, dia, hora, minuto, tzinfo=BRASILIA)
        with mock.patch.object(rel, "agora_brasilia", return_value=agora), nuvem.SessionLocal() as db:
            return rel.enviar_pendentes(db, DIA, enviar=enviar or self.enviar)

    def test_cabecalho_diz_de_que_hora_a_que_hora_vai_o_dia_da_loja(self):
        self.venda_fechada((self.skol, 1))
        self.subir()
        with nuvem.SessionLocal() as db:
            self.assertEqual(rel.virada_da_loja(db, "ADEGA-1"), 6)          # de fábrica
            self.assertEqual(rel.virada_da_loja(db, "ADEGA-2"), 6)          # loja que nunca mandou retrato
            self.assertIn("sábado, 03/10/2026: das 06:00 de 03/10 às 06:00 de 04/10", rel.montar(db, "ADEGA-1", DIA)[1])
        self.banco.cfg_set("virada_dia_hora", "8")
        self.subir()
        with nuvem.SessionLocal() as db:
            self.assertEqual(rel.virada_da_loja(db, "ADEGA-1"), 8)
            self.assertIn("sábado, 03/10/2026: das 08:00 de 03/10 às 08:00 de 04/10", rel.montar(db, "ADEGA-1", DIA)[1])

    def test_dia_que_vira_as_oito_espera_o_caixa_mandar_as_ultimas_vendas(self):
        """O relatório sai às 08:00 e o dia desta loja fecha às 08:00: sem esperar, a venda das 07:50 ficaria de fora."""
        from backend import relatorio_horario
        from backend.memoria_nuvem import memoria
        relatorio_horario._pedidos.clear()
        memoria._pedidos.pop("ADEGA-1", None)
        self.addCleanup(relatorio_horario._pedidos.clear)
        self.addCleanup(memoria._pedidos.pop, "ADEGA-1", None)
        self.banco.cfg_set("virada_dia_hora", "8")
        self.ligar()
        self.as_(3, 22, 0)
        self.venda_fechada((self.skol, 1))
        self.as_(4, 7, 30)
        self.subir()                                                        # o último contato do caixa antes das 8h
        self.as_(4, 7, 50)
        self.venda_fechada((self.agua, 2))                                  # ainda é o dia 03/10, e ainda só no caixa
        self.assertEqual(self.pendentes_as(4, 8, 0), {"enviados": 0, "falhas": 0, "esperando": 1, "proxima_seg": 60})
        self.assertEqual(self.enviados, [])
        self.assertIn("ADEGA-1", memoria._pedidos)                          # pediu ao caixa que mande já
        self.as_(4, 8, 1)
        self.subir()                                                        # o caixa atendeu
        self.assertEqual(self.pendentes_as(4, 8, 2), {"enviados": 1, "falhas": 0})
        (_, assunto, corpo), = self.enviados
        self.assertIn("R$ 15,00", assunto)                                  # as duas vendas: 8,00 + 7,00
        self.assertIn("em 2 venda(s)", corpo)
        self.assertIn("07h: 1 venda(s)", corpo)
        self.assertEqual(self.pendentes_as(4, 8, 3), {"enviados": 0, "falhas": 0})

    def test_caixa_que_nao_responde_nao_segura_o_diario_alem_de_vinte_minutos(self):
        self.banco.cfg_set("virada_dia_hora", "8")
        self.ligar()
        self.as_(3, 22, 0)
        self.venda_fechada((self.skol, 1))
        self.subir()
        self.assertEqual(self.pendentes_as(4, 8, 19)["esperando"], 1)
        self.assertEqual(self.pendentes_as(4, 8, 20), {"enviados": 1, "falhas": 0})

    def test_dia_que_vira_depois_das_oito_so_sai_quando_fecha_e_o_que_vira_antes_nao_espera_nada(self):
        self.ligar()
        self.as_(3, 22, 0)
        self.venda_fechada((self.skol, 1))
        self.banco.cfg_set("virada_dia_hora", "10")
        self.subir()
        espera = self.pendentes_as(4, 8, 5)
        self.assertEqual((espera["enviados"], espera["esperando"], espera["proxima_seg"]), (0, 1, 115 * 60 + 1))
        self.as_(4, 10, 0)
        self.subir()
        self.assertEqual(self.pendentes_as(4, 10, 1), {"enviados": 1, "falhas": 0})
        # Loja de fábrica (o dia vira às 6h): às 08:00 sai sem esperar o caixa, que pode estar desligado desde ontem.
        with nuvem.SessionLocal() as db:
            db.query(rel.RelatorioDiario).update({"ultimo_dia": None})
            db.commit()
        self.banco.cfg_set("virada_dia_hora", "6")
        self.as_(3, 23, 0)
        self.subir()
        self.assertEqual(self.pendentes_as(4, 8, 0), {"enviados": 1, "falhas": 0})

    def test_erro_ao_conferir_o_fim_do_dia_nao_segura_o_relatorio_de_ninguem(self):
        self.ligar()
        with mock.patch.object(rel, "espera_do_dia", side_effect=RuntimeError("retrato estragado")), \
                self.assertLogs("pdv.relatorio_diario", level="ERROR"):
            self.assertEqual(self.pendentes_as(4, 8, 0), {"enviados": 1, "falhas": 0})
        self.assertEqual(len(self.enviados), 1)

    def test_disparo_volta_em_um_minuto_enquanto_alguma_loja_espera_o_dia_fechar(self):
        import time
        self.addCleanup(lambda: setattr(rel, "_feito", None))
        self.addCleanup(lambda: setattr(rel, "_proxima_tentativa", 0.0))
        espera = {"enviados": 0, "falhas": 0, "esperando": 1, "proxima_seg": 60}
        with mock.patch.object(rel, "enviar_pendentes", return_value=espera) as envio:
            rel._feito, rel._proxima_tentativa = None, 0.0
            antes = time.monotonic()
            self.assertTrue(DISPARAR(datetime(2026, 10, 4, 8, 0, tzinfo=BRASILIA)))
            for _ in range(100):
                if rel._proxima_tentativa:
                    break
                time.sleep(0.05)
            self.assertIsNone(rel._feito)                                   # o dia ainda não está entregue
            self.assertAlmostEqual(rel._proxima_tentativa - antes, 60, delta=5)
            self.assertFalse(DISPARAR(datetime(2026, 10, 4, 8, 0, 30, tzinfo=BRASILIA)))   # cedo: ainda não
            rel._proxima_tentativa = 0.0                                    # passou o minuto
            self.assertTrue(DISPARAR(datetime(2026, 10, 4, 8, 1, tzinfo=BRASILIA)))
            for _ in range(100):
                if envio.call_count == 2 and not rel._trava.locked():
                    break
                time.sleep(0.05)
            self.assertEqual(envio.call_count, 2)

    # ---- painel
    def test_painel_salva_valida_e_envia_agora_com_limite(self):
        sessao = self.entrar()
        r = self.http.get("/v1/painel/relatorio-diario", headers=sessao)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertFalse(r.json()["ativo"])
        for corpo in ({"emails": "nao-e-email", "ativo": True}, {"emails": "", "ativo": True},
                      {"emails": "a@x.com, b@x.com, c@x.com, d@x.com", "ativo": True}):
            self.assertEqual(self.http.post("/v1/painel/relatorio-diario", json=corpo, headers=sessao).status_code, 422)
        self.assertEqual(self.http.post("/v1/painel/relatorio-diario/enviar-agora", headers=sessao).status_code, 422)
        r = self.http.post("/v1/painel/relatorio-diario", json={"emails": "Dono@Exemplo.com; dono@exemplo.com",
                                                                "ativo": True}, headers=sessao)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["emails"], ["dono@exemplo.com"])
        self.assertTrue(r.json()["ativo"])
        with mock.patch("backend.cobranca_mercadopago.enviar_email", side_effect=self.enviar):
            for _ in range(3):
                r = self.http.post("/v1/painel/relatorio-diario/enviar-agora", headers=sessao)
                self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(self.http.post("/v1/painel/relatorio-diario/enviar-agora", headers=sessao).status_code, 429)
        self.assertEqual(len(self.enviados), 3)
        self.assertEqual(self.http.get("/v1/painel/relatorio-diario").status_code, 401)

    def test_tela_e_agendamento_existem(self):
        raiz = Path(__file__).resolve().parents[1]
        html = (raiz / "backend/painel_web/index.html").read_text(encoding="utf-8")
        js = (raiz / "backend/painel_web/app.js").read_text(encoding="utf-8")
        for ident in ("form-relatorio-diario", "relatorio-emails", "relatorio-ativo", "relatorio-agora"):
            self.assertIn(f'id="{ident}"', html)
        self.assertIn("/relatorio-diario/enviar-agora", js)
        fluxo = (raiz / ".github/workflows/relatorio-diario.yml").read_text(encoding="utf-8")
        self.assertIn('cron: "5 11 * * *"', fluxo)       # 08:05 em Brasília


if __name__ == "__main__":
    unittest.main()
