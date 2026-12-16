"""Fechamento de caixa guardado na nuvem e mandado por e-mail na hora: o que chega no retrato vira arquivo, o e-mail
sai uma vez só, com a folha, os detalhes do turno e o PDF, e o painel do dono lista, mostra e manda de novo.

Aqui o caixa é o de antes da 1.14.52, que não manda a folha (a nuvem monta a dela), salvo nos testes que mandam a folha
à mão para exercitar o protocolo. O caixa novo de ponta a ponta está em `tests/test_folhas_fechamento.py`."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import base64
import json
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from src.sync import painel_envio
from tests.test_painel_dono import BaseNuvem, TestClient, nuvem

try:
    from backend import cobranca_mercadopago as cobranca, fechamentos, painel, relatorio_diario
except (ImportError, RuntimeError):
    cobranca = fechamentos = painel = relatorio_diario = None


@unittest.skipIf(TestClient is None or fechamentos is None, "Dependências da nuvem ausentes")
class BaseFechamentos(BaseNuvem):
    def setUp(self):
        super().setUp()
        self.emails = []
        relatorio_diario._envios_manuais.clear()
        with nuvem.SessionLocal() as db:                 # o banco da nuvem é um só para todos os testes do processo
            db.query(relatorio_diario.RelatorioDiario).delete()
            db.commit()
        self.relogio_da_nuvem(datetime(2026, 10, 3, 21, 5))
        envio = mock.patch.object(fechamentos, "_enviar", side_effect=lambda *a: self.emails.append(a))
        envio.start()
        self.addCleanup(envio.stop)
        self.despertadores = []                          # o despertador de verdade é uma thread: aqui só anota
        despertador = mock.patch.object(fechamentos, "_agendar", side_effect=self.despertadores.append)
        despertador.start()
        self.addCleanup(despertador.stop)
        self.addCleanup(self.esvaziar)
        # O caixa destes testes é o antigo: não diz que manda a folha, não manda, e o fechamento vai sem terminal.
        retrato_novo = painel_envio.retrato

        def retrato_antigo(banco):
            foto = retrato_novo(banco)
            foto.pop("manda_folha", None)
            for f in foto.get("fechamentos") or []:
                f.pop("terminal", None)
                f.pop("justificativa", None)
            return foto
        for alvo in (mock.patch.object(painel_envio, "retrato", side_effect=retrato_antigo),
                     mock.patch("src.sync.folhas_fechamento.para_envio", return_value=[])):
            alvo.start()
            self.addCleanup(alvo.stop)

    @staticmethod
    def esvaziar():
        """O banco da nuvem dos testes é um só: fechamento na fila não pode sobrar para o envio de outro arquivo de teste."""
        with nuvem.SessionLocal() as db:
            db.query(fechamentos.PainelFechamento).delete()
            db.query(fechamentos.FechamentoAviso).delete()
            db.query(fechamentos.FechamentoCozinha).delete()
            db.commit()

    def relogio_da_nuvem(self, quando: datetime):
        relogio = mock.patch.object(fechamentos, "_agora", return_value=quando)
        relogio.start()
        self.addCleanup(relogio.stop)

    def ligar_aviso(self, emails="dono@exemplo.com"):
        self.sessao = self.entrar()
        r = self.http.post("/v1/painel/fechamentos/aviso", json={"ativo": True, "emails": emails}, headers=self.sessao)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def turno_com_movimento(self):
        """Turno 1 com duas vendas, um cancelamento, um desconto e uma sangria, fechado com R$ 5,00 a menos."""
        vid = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(vid, self.skol, 2, temperatura="natural")
        self.pagar(vid, "Dinheiro", 2000)                                   # R$ 16,00, troco de R$ 4,00
        self.caixa.fechar(vid)
        self.venda_fechada((self.agua, 2), forma="Pix")                     # R$ 7,00
        cancelada = self.venda_fechada((self.agua, 1))
        self.caixa.cancelar_venda(cancelada["id"], "cliente desistiu")
        self.turnos.movimentar(self.turno, self.adm, "saida", 1000, "malote do cofre")
        esperado = self.turnos.resumo(self.turno)["esperado"]
        self.turnos.fechar(self.turno, self.adm, esperado - 500, justificativa="troco errado")
        return esperado

    def linhas(self):
        with nuvem.SessionLocal() as db:
            return [(l.turno_numero, l.email_situacao, l.email_tentativas, bool(l.fita), l.resultado_cent)
                    for l in db.query(fechamentos.PainelFechamento).order_by(fechamentos.PainelFechamento.id)]

    def mandar(self, **extra):
        """Um envio como o do caixa (retrato e as vendas que faltam subir), com campos a mais no retrato ou no corpo:
        o caixa novo manda a folha."""
        retrato = {**painel_envio.retrato(self.banco), **extra.pop("retrato", {})}
        corpo = {"retrato": retrato, "vendas": painel_envio.coletar_vendas(self.banco), **extra}
        r = self.http.post("/v1/painel/envio", json=corpo,
                           headers={"Authorization": "Bearer " + self.banco.cfg("api_token")})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()


class TesteAvisoPorEmail(BaseFechamentos):
    def test_fechamento_novo_sai_uma_vez_com_folha_detalhes_e_pdf(self):
        self.ligar_aviso()
        esperado = self.turno_com_movimento()
        self.subir()
        self.assertEqual(len(self.emails), 1)
        destino, assunto, texto, corpo_html, anexos = self.emails[0]
        self.assertEqual(destino, "dono@exemplo.com")
        self.assertIn("fechamento do turno 1 (ADM)", assunto)
        self.assertIn("FALTOU R$ 5,00", assunto)
        for trecho in ("FECHAMENTO DE TURNO", "ESPERADO NA GAVETA", "DECLARADO PELO CAIXA", "Folha montada pela nuvem",
                       "1) VENDAS", "2 venda(s) fechada(s), R$ 23,00", "- Dinheiro: R$ 16,00 em 1 pagamento(s)",
                       "- Pix: R$ 7,00", "2) HORA A HORA", "21h: 2 venda(s), R$ 23,00", "3) PRODUTOS VENDIDOS (2)",
                       " 1. SKOL — 2 un. — R$ 16,00", "4) CANCELAMENTOS", "cancelado por ADM. Motivo: cliente desistiu",
                       "6) SANGRIAS", "R$ 10,00 — malote do cofre (ADM)", "Faltou R$ 5,00 na gaveta.",
                       "1 venda(s) cancelada(s)"):
            self.assertIn(trecho, texto)
        self.assertIn(fechamentos._valor(esperado), texto)
        self.assertIn("<pre", corpo_html)
        self.assertIn("FALTOU R$ 5,00", corpo_html)
        (nome_pdf, pdf), = anexos
        self.assertEqual(nome_pdf, "fechamento-2026-10-03-turno-1.pdf")
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertIn("FALTOU R$ 5,00".encode("cp1252"), pdf)
        # O retrato continua trazendo o mesmo fechamento a cada minuto: não repete o e-mail nem a linha.
        self.subir()
        painel_envio.enviar(self.banco, self._cliente())
        self.assertEqual(len(self.emails), 1)
        self.assertEqual(self.linhas(), [(1, "enviado", 1, False, -500)])

    def _cliente(self):
        from tests.test_painel_dono import _ClienteSemTimeout
        return _ClienteSemTimeout(self.http)

    def turno_com_cozinha(self):
        from tests.test_setores_nuvem import criar_cozinha
        burger = criar_cozinha(self)
        self.venda_fechada((burger, 2), forma="Pix")                         # só cozinha: R$ 50,00 no Pix
        self.venda_fechada((burger, 1), (self.skol, 2))                      # mista: R$ 25,00 da cozinha + R$ 16,00
        self.venda_fechada((self.agua, 2))                                   # só adega: não entra
        cancelada = self.venda_fechada((burger, 1))
        self.caixa.cancelar_venda(cancelada["id"], "cliente desistiu")
        self.turnos.fechar(self.turno, self.adm, self.turnos.resumo(self.turno)["esperado"])

    def test_quem_toca_a_cozinha_recebe_so_a_parte_dela(self):
        self.sessao = self.entrar()
        r = self.http.post("/v1/painel/fechamentos/aviso", headers=self.sessao, json={
            "ativo": True, "emails": "dono@exemplo.com", "emails_cozinha": "restaurante@exemplo.com"})
        self.assertEqual(r.json()["emails_cozinha"], ["restaurante@exemplo.com"])
        self.turno_com_cozinha()
        self.subir()
        cartas = {e[0]: e for e in self.emails}
        self.assertEqual(set(cartas), {"dono@exemplo.com", "restaurante@exemplo.com"})
        _, assunto, texto, corpo_html, anexos = cartas["restaurante@exemplo.com"]
        self.assertIn("cozinha no turno 1", assunto)
        self.assertIn("R$ 75,00", assunto)
        for trecho in ("FECHAMENTO DA COZINHA", "TOTAL DA COZINHA: R$ 75,00 em 2 venda(s).", "3 x X-BURGER",
                       "1 venda(s) só da cozinha:", "- Pix: R$ 50,00",
                       "1 venda(s) com itens da cozinha e do outro setor juntos: R$ 25,00 da cozinha."):
            self.assertIn(trecho, texto)
        for fora in ("SKOL", "AGUA", "ESPERADO NA GAVETA", "Dinheiro", "SANGRIAS"):     # nada da adega nem da gaveta
            self.assertNotIn(fora, texto)
        self.assertEqual(anexos[0][0], "cozinha-2026-10-03-turno-1.pdf")
        self.assertTrue(anexos[0][1].startswith(b"%PDF"))
        self.assertIn("SKOL", cartas["dono@exemplo.com"][2])                  # o dono continua com o fechamento inteiro
        self.subir()
        self.assertEqual(len(self.emails), 2)                                 # não repete

    def test_cozinha_recebe_mesmo_com_o_aviso_do_dono_desligado_e_a_tela_antiga_nao_apaga_o_email(self):
        self.sessao = self.entrar()
        self.http.post("/v1/painel/fechamentos/aviso", headers=self.sessao,
                       json={"ativo": False, "emails": "", "emails_cozinha": "restaurante@exemplo.com"})
        r = self.http.post("/v1/painel/fechamentos/aviso", headers=self.sessao, json={"ativo": False, "emails": ""})
        self.assertEqual(r.json()["emails_cozinha"], ["restaurante@exemplo.com"])
        self.turno_com_cozinha()
        self.subir()
        self.assertEqual([e[0] for e in self.emails], ["restaurante@exemplo.com"])
        self.assertEqual(self.linhas()[0][1], "enviado")

    def test_loja_sem_cozinha_nao_manda_nada_para_o_email_da_cozinha(self):
        self.sessao = self.entrar()
        self.http.post("/v1/painel/fechamentos/aviso", headers=self.sessao,
                       json={"ativo": False, "emails": "", "emails_cozinha": "restaurante@exemplo.com"})
        self.turno_com_movimento()
        self.subir()
        self.assertEqual(self.emails, [])
        self.assertEqual(self.linhas()[0][1], "")

    def test_sem_aviso_ligado_guarda_e_nao_manda_nem_depois_de_ligar(self):
        self.turno_com_movimento()
        self.subir()
        self.assertEqual((self.emails, self.linhas()), ([], [(1, "", 0, False, -500)]))
        self.ligar_aviso()
        painel_envio.enviar(self.banco, self._cliente())
        self.assertEqual(self.emails, [])

    def test_fechamento_que_chega_velho_so_e_guardado(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        self.relogio_da_nuvem(datetime(2026, 10, 5, 10, 0))               # o caixa ficou um dia e meio sem internet
        self.subir()
        self.assertEqual((self.emails, self.linhas()), ([], [(1, "antigo", 0, False, -500)]))

    def test_sem_emails_proprios_usa_os_do_relatorio_diario(self):
        sessao = self.entrar()
        sem_email = self.http.post("/v1/painel/fechamentos/aviso", json={"ativo": True}, headers=sessao)
        self.assertEqual(sem_email.status_code, 422)
        self.assertEqual(self.http.post("/v1/painel/fechamentos/aviso", json={"ativo": True, "emails": "x"},
                                        headers=sessao).status_code, 422)
        self.http.post("/v1/painel/relatorio-diario", json={"emails": "relatorios@exemplo.com", "ativo": False},
                       headers=sessao)
        conf = self.http.post("/v1/painel/fechamentos/aviso", json={"ativo": True}, headers=sessao).json()
        self.assertEqual((conf["ativo"], conf["emails"], conf["emails_do_relatorio"]),
                         (True, [], ["relatorios@exemplo.com"]))
        self.turno_com_movimento()
        self.subir()
        self.assertEqual([e[0] for e in self.emails], ["relatorios@exemplo.com"])

    def test_falha_no_email_volta_para_a_fila_e_desiste_na_quarta(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        with mock.patch.object(fechamentos, "_enviar", side_effect=RuntimeError("Brevo fora do ar")), \
                self.assertLogs("pdv.fechamentos", level="ERROR"):
            self.subir()
            self.assertEqual(self.linhas(), [(1, "pendente", 1, False, -500)])
            self.assertEqual(set(self.despertadores), {fechamentos.OLHAR_FILA_SEG})   # olha de novo sem esperar outro caixa
            painel_envio.enviar(self.banco, self._cliente())
            self.assertEqual(self.linhas(), [(1, "pendente", 1, False, -500)])   # cedo demais para tentar de novo
            for minuto in (11, 17, 23):
                self.relogio_da_nuvem(datetime(2026, 10, 3, 21, minuto))
                painel_envio.enviar(self.banco, self._cliente())
            self.assertEqual(self.linhas(), [(1, "falhou", 4, False, -500)])
        painel_envio.enviar(self.banco, self._cliente())
        self.assertEqual(self.emails, [])
        lista = self.http.get("/v1/painel/fechamentos", headers=self.sessao).json()["fechamentos"]
        self.assertIn("Falhou em 03/10 21:23: Brevo fora do ar", lista[0]["email_status"])

    def test_endereco_recusado_nao_repete_o_email_de_quem_ja_recebeu(self):
        self.ligar_aviso("dono@exemplo.com, errado@exemplo.com")
        self.turno_com_movimento()

        def enviar(destino, *resto):
            if destino.startswith("errado"):
                raise RuntimeError("caixa postal não existe")
            self.emails.append((destino, *resto))
        with mock.patch.object(fechamentos, "_enviar", side_effect=enviar):
            self.subir()
            painel_envio.enviar(self.banco, self._cliente())
        self.assertEqual([e[0] for e in self.emails], ["dono@exemplo.com"])
        self.assertEqual(self.linhas(), [(1, "enviado", 1, False, -500)])
        lista = self.http.get("/v1/painel/fechamentos", headers=self.sessao).json()["fechamentos"]
        self.assertIn("para 1 e-mail(s). 1 endereço(s) não aceitou(aram).", lista[0]["email_status"])

    def test_dois_caixas_no_mesmo_banco_guardam_e_mandam_uma_vez(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        self.mandar(retrato={"terminal_id": "caixa-um-000000000001", "terminal": 1})
        self.mandar(retrato={"terminal_id": "caixa-dois-00000000002", "terminal": 2})
        self.assertEqual((len(self.emails), len(self.linhas())), (1, 1))

    def test_fechamento_que_chega_pelo_outro_caixa_do_mesmo_banco_ainda_acha_as_vendas(self):
        """O caixa antigo não diz de qual terminal é o turno. Quando quem manda primeiro é o caixa 2 e o turno era do
        caixa 1, as vendas (do terminal 1) têm de aparecer do mesmo jeito."""
        self.ligar_aviso()
        self.turno_com_movimento()
        self.mandar(retrato={"terminal_id": "caixa-dois-00000000002", "terminal": 2, "terminal_rotulo": "Caixa 2"})
        self.assertEqual(len(self.emails), 1)
        self.assertIn("2 venda(s) fechada(s), R$ 23,00", self.emails[0][2])

    def test_caixa_novo_diz_o_terminal_do_turno_e_a_nuvem_nao_mistura_as_vendas_de_outro(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        retrato = painel_envio.retrato(self.banco)
        retrato["fechamentos"][0]["terminal"] = 2                           # o turno era do caixa 2; as vendas são do 1
        retrato.update(terminal_id="caixa-um-000000000001", terminal=1, terminal_rotulo="Balcão da frente")
        self.mandar(retrato=retrato)
        self.assertEqual(len(self.emails), 1)
        self.assertIn("Nenhuma venda deste turno está na nuvem", self.emails[0][2])
        self.assertIn(", Caixa 2. Fechado em", self.emails[0][2])            # e não o rótulo de quem só repassou


class TesteArquivo(BaseFechamentos):
    def test_caixa_que_voltou_da_falta_de_internet_espera_o_resto_das_vendas(self):
        """Com mais vendas no caixa do que as que vieram no envio, o e-mail sairia com o turno pela metade."""
        self.ligar_aviso()
        self.turno_com_movimento()
        vendas = painel_envio.coletar_vendas(self.banco)
        self.mandar(vendas=vendas[:1])
        self.assertEqual((self.emails, self.linhas()), ([], [(1, "aguardando", 0, False, -500)]))
        self.mandar(vendas=vendas[1:], retrato={"vendas_pendentes_envio": 0})
        self.assertEqual(self.emails, [])                                   # ainda dentro da espera
        self.relogio_da_nuvem(datetime(2026, 10, 3, 21, 9))
        self.mandar(vendas=[], retrato={"vendas_pendentes_envio": 0})
        self.assertEqual(len(self.emails), 1)
        self.assertIn("2 venda(s) fechada(s), R$ 23,00", self.emails[0][2])

    def test_loja_sem_aviso_tambem_guarda_o_texto_completo_e_ele_sobrevive_as_vendas(self):
        """As vendas ficam 120 dias na nuvem; o fechamento, mais de um ano, com a folha e os detalhes."""
        self.turno_com_movimento()
        self.subir()
        with nuvem.SessionLocal() as db:
            self.assertEqual([l.texto for l in db.query(fechamentos.PainelFechamento)], [None])
        fechamentos._texto_guardado_em = None
        self.relogio_da_nuvem(datetime(2026, 10, 3, 21, 25))               # 20 minutos depois, outro envio qualquer
        self.mandar(vendas=[], retrato={"vendas_pendentes_envio": 0})
        with nuvem.SessionLocal() as db:
            linha = db.query(fechamentos.PainelFechamento).one()
            self.assertIn("2 venda(s) fechada(s), R$ 23,00", linha.texto)
            db.query(painel.PainelVenda).delete()                     # a retenção das vendas passou
            db.commit()
            self.assertIn("2 venda(s) fechada(s), R$ 23,00", fechamentos.detalhe(db, "ADEGA-1", linha.id)["texto"])
        self.assertEqual(self.emails, [])

    def test_erro_ao_guardar_o_fechamento_nao_derruba_o_envio_das_vendas(self):
        self.turno_com_movimento()
        with mock.patch.object(fechamentos, "registrar", side_effect=RuntimeError("banco estranho")), \
                self.assertLogs("pdv.fechamentos", level="ERROR"):
            resposta = self.mandar()
        self.assertEqual(resposta["recebidas"], 3)                          # as três vendas ficaram guardadas
        self.assertEqual(self.linhas(), [])
        self.mandar()
        self.assertEqual(len(self.linhas()), 1)                             # e o fechamento entra no envio seguinte


class TesteFolhaDoCaixa(BaseFechamentos):
    FOLHA = "\n".join(["=" * 40, "FECHAMENTO DE TURNO".center(40), "ESPERADO NA GAVETA" + " " * 14 + "106,00",
                       "Assinatura do caixa: ____________"])

    def fechamento(self):
        f = painel_envio.retrato(self.banco)["fechamentos"][0]
        return {"turno_numero": f["turno_numero"], "fechado_em": f["fechado_em"]}

    def test_caixa_novo_manda_a_folha_no_mesmo_envio_e_o_email_sai_com_ela(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        resposta = self.mandar(retrato={"manda_folha": True}, fechamentos=[{**self.fechamento(), "folha": self.FOLHA}])
        self.assertNotIn("fechamentos_folhas", resposta)
        self.assertEqual(len(self.emails), 1)
        texto, corpo_html = self.emails[0][2], self.emails[0][3]
        self.assertIn("como saiu na impressora do caixa", texto)
        self.assertIn("Assinatura do caixa: ____________", texto)
        self.assertNotIn("Folha montada pela nuvem", texto)
        self.assertIn("1) VENDAS", texto)                                  # os detalhes vêm junto com a folha exata
        self.assertIn("Assinatura do caixa", corpo_html)
        self.assertEqual(self.linhas(), [(1, "enviado", 1, True, -500)])

    def test_nuvem_pede_a_folha_que_falta_e_espera_por_ela(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        resposta = self.mandar(retrato={"manda_folha": True})
        self.assertEqual(resposta["fechamentos_folhas"], [self.fechamento()])
        self.assertEqual((self.emails, self.linhas()), ([], [(1, "esperando", 0, False, -500)]))
        self.mandar(retrato={"manda_folha": True}, fechamentos=[{**self.fechamento(), "folha": self.FOLHA}])
        self.assertEqual(len(self.emails), 1)
        self.assertIn("Assinatura do caixa", self.emails[0][2])

    def test_fechamento_esperando_sai_sozinho_pelo_despertador_sem_outro_envio_de_caixa(self):
        """A loja fecha o turno e desliga o computador: ninguém mais manda dados, e o e-mail tem de sair assim mesmo."""
        self.ligar_aviso()
        self.turno_com_movimento()
        self.mandar(retrato={"manda_folha": True})                         # a folha não veio: fica esperando
        self.assertEqual(set(self.despertadores), {fechamentos.OLHAR_FILA_SEG})
        self.relogio_da_nuvem(datetime(2026, 10, 3, 21, 9))
        fechamentos._despertar()
        self.assertEqual(len(self.emails), 1)
        self.assertEqual(self.linhas(), [(1, "enviado", 1, False, -500)])

    def test_folha_que_nao_chega_em_tres_minutos_nao_segura_o_email(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        self.mandar(retrato={"manda_folha": True})
        self.relogio_da_nuvem(datetime(2026, 10, 3, 21, 7))
        self.mandar(retrato={"manda_folha": True})
        self.assertEqual(self.emails, [])                                   # ainda dentro da espera
        self.relogio_da_nuvem(datetime(2026, 10, 3, 21, 9))
        terceira = self.mandar(retrato={"manda_folha": True})
        self.assertEqual(len(self.emails), 1)
        self.assertIn("Folha montada pela nuvem", self.emails[0][2])
        self.assertIn("fechamentos_folhas", terceira)
        self.assertNotIn("fechamentos_folhas", self.mandar(retrato={"manda_folha": True}))   # pediu três vezes: não insiste
        # A folha que chega depois ainda entra no arquivo, sem outro e-mail.
        self.mandar(retrato={"manda_folha": True}, fechamentos=[{**self.fechamento(), "folha": self.FOLHA}])
        self.assertEqual((len(self.emails), self.linhas()), (1, [(1, "enviado", 1, True, -500)]))

    def test_caixa_que_nao_consegue_refazer_a_folha_responde_vazio_e_nao_e_mais_cobrado(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        self.mandar(retrato={"manda_folha": True})
        resposta = self.mandar(retrato={"manda_folha": True}, fechamentos=[{**self.fechamento(), "folha": ""}])
        self.assertNotIn("fechamentos_folhas", resposta)
        self.assertEqual(len(self.emails), 1)
        self.assertIn("Folha montada pela nuvem", self.emails[0][2])


class TestePainelDoDono(BaseFechamentos):
    def test_lista_mostra_o_texto_e_manda_de_novo_com_limite(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        self.subir()
        r = self.http.get("/v1/painel/fechamentos", headers=self.sessao)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["aviso"]["ativo"], True)
        item, = r.json()["fechamentos"]
        self.assertEqual((item["turno_numero"], item["operador"], item["resultado_cent"], item["email_situacao"],
                          item["tem_folha"], item["dia"]), (1, "ADM", -500, "enviado", False, "2026-10-03"))
        self.assertTrue(item["email_status"].startswith("Enviado em 03/10 21:05 para 1 e-mail(s)."))
        ver = self.http.get(f"/v1/painel/fechamentos/{item['id']}", headers=self.sessao)
        self.assertEqual(ver.status_code, 200, ver.text)
        self.assertEqual(ver.json()["texto"], self.emails[0][2])
        arquivo = self.http.get(f"/v1/painel/fechamentos/{item['id']}/pdf", headers=self.sessao)
        self.assertEqual((arquivo.status_code, arquivo.headers["content-type"]), (200, "application/pdf"))
        self.assertIn('filename="fechamento-2026-10-03-turno-1.pdf"', arquivo.headers["content-disposition"])
        self.assertTrue(arquivo.content.startswith(b"%PDF-1."))
        for _ in range(3):
            de_novo = self.http.post(f"/v1/painel/fechamentos/{item['id']}/reenviar", headers=self.sessao)
            self.assertEqual(de_novo.status_code, 200, de_novo.text)
        self.assertIn("Reenviado em 03/10 21:05", de_novo.json()["mensagem"])
        self.assertEqual(self.http.post(f"/v1/painel/fechamentos/{item['id']}/reenviar", headers=self.sessao).status_code, 429)
        self.assertEqual(len(self.emails), 4)
        self.assertEqual(self.http.get("/v1/painel/fechamentos").status_code, 401)
        self.assertEqual(self.http.get("/v1/painel/fechamentos/999999", headers=self.sessao).status_code, 404)

    def test_fechamento_de_outra_loja_nao_aparece(self):
        self.ligar_aviso()
        self.turno_com_movimento()
        self.subir()
        with nuvem.SessionLocal() as db:
            de_fora = fechamentos.PainelFechamento(chave_loja="ADEGA-2", turno_numero=9, fechado_em="2026-10-03 20:00:00",
                                                   dados="{}", recebido_em="2026-10-03 20:00:01")
            db.add(de_fora)
            db.commit()
            alheio = de_fora.id
        self.assertEqual(self.http.get(f"/v1/painel/fechamentos/{alheio}", headers=self.sessao).status_code, 404)
        self.assertEqual(self.http.post(f"/v1/painel/fechamentos/{alheio}/reenviar", headers=self.sessao).status_code, 404)
        self.assertEqual(self.http.get(f"/v1/painel/fechamentos/{alheio}/pdf", headers=self.sessao).status_code, 404)
        self.assertEqual(len(self.http.get("/v1/painel/fechamentos", headers=self.sessao).json()["fechamentos"]), 1)

    def test_tela_do_painel_tem_o_aviso_e_a_lista(self):
        raiz = Path(__file__).resolve().parents[1]
        pagina = (raiz / "backend/painel_web/index.html").read_text(encoding="utf-8")
        js = (raiz / "backend/painel_web/app.js").read_text(encoding="utf-8")
        for ident in ("fechamentos-ativo", "fechamentos-emails", "fechamentos-lista", "fechamento-texto", "fechamento-pdf"):
            self.assertIn(f'id="{ident}"', pagina)
        for trecho in ("/fechamentos/aviso", "/reenviar", "carregarFechamentos"):
            self.assertIn(trecho, js)


@unittest.skipIf(fechamentos is None, "Dependências da nuvem ausentes")
class TesteVersaoSoTexto(unittest.TestCase):
    def test_servico_de_email_recusa_o_pdf_e_o_texto_vai_assim_mesmo(self):
        chamadas = []

        def enviar_email(destino, assunto, corpo, html=None, anexos=None):
            chamadas.append((destino, assunto, corpo, html, anexos))
            if anexos:
                raise cobranca.ErroCobranca("Brevo recusou o envio (HTTP 400).")
        with mock.patch.object(cobranca, "enviar_email", side_effect=enviar_email), \
                self.assertLogs("pdv.fechamentos", level="WARNING"):
            fechamentos._enviar("dono@exemplo.com", "Fechamento", "a folha", "<pre>a folha</pre>", [("f.pdf", b"%PDF")])
        self.assertEqual(chamadas, [("dono@exemplo.com", "Fechamento", "a folha", "<pre>a folha</pre>", [("f.pdf", b"%PDF")]),
                                    ("dono@exemplo.com", "Fechamento", "a folha", None, None)])

    def test_recusa_tambem_do_texto_sobe_o_erro_para_a_fila_tentar_de_novo(self):
        with mock.patch.object(cobranca, "enviar_email", side_effect=cobranca.ErroCobranca("fora do ar")), \
                self.assertLogs("pdv.fechamentos", level="WARNING"), self.assertRaises(cobranca.ErroCobranca):
            fechamentos._enviar("dono@exemplo.com", "Fechamento", "a folha", "<pre>a folha</pre>", [])


@unittest.skipIf(fechamentos is None, "Dependências da nuvem ausentes")
class TesteDespertador(unittest.TestCase):
    def test_arma_um_despertador_por_vez_e_ele_nao_segura_o_processo(self):
        self.addCleanup(setattr, fechamentos, "_despertador_em", None)
        fechamentos._despertador_em = None
        with mock.patch.object(fechamentos.threading, "Timer") as relogio:
            fechamentos._agendar(60)
            fechamentos._agendar(60)
        relogio.assert_called_once_with(60, fechamentos._despertar)
        self.assertTrue(relogio.return_value.daemon)
        relogio.return_value.start.assert_called_once_with()


class TesteEmailComAnexo(unittest.TestCase):
    @unittest.skipIf(cobranca is None, "Dependências da nuvem ausentes")
    def test_brevo_recebe_a_versao_formatada_e_o_pdf_e_recusa_anexo_estranho(self):
        capturado = {}

        class Resposta:
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False

            def read(self, _limite):
                return b"{}"

        def abrir(pedido):
            capturado["corpo"] = json.loads(pedido.data)
            return Resposta()

        ambiente = {"BREVO_API_KEY": "xkeysib-segredo", "EMAIL_FROM": "conta@gmail.com"}
        with mock.patch.dict(os.environ, ambiente), mock.patch.object(cobranca, "_abrir", side_effect=abrir):
            cobranca.enviar_email("destino@exemplo.com", "Fechamento", "texto", "<pre>folha</pre>",
                                  [("fechamento 03/10.pdf", b"%PDF-1.4 folha")])
            corpo = capturado["corpo"]
            self.assertEqual((corpo["textContent"], corpo["htmlContent"]), ("texto", "<pre>folha</pre>"))
            self.assertEqual(corpo["attachment"], [{"name": "fechamento-03-10.pdf",
                                                    "content": base64.b64encode(b"%PDF-1.4 folha").decode()}])
            cobranca.enviar_email("destino@exemplo.com", "Cobrança", "só texto")
            self.assertEqual(set(capturado["corpo"]), {"sender", "to", "subject", "textContent"})
            with self.assertRaises(cobranca.ErroCobranca):
                cobranca.enviar_email("destino@exemplo.com", "x", "y", None, [("virus.exe", b"MZ")])
            with self.assertRaises(cobranca.ErroCobranca):
                cobranca.enviar_email("destino@exemplo.com", "x", "y", None,
                                      [("grande.pdf", b"0" * (cobranca.LIMITE_ANEXOS_BYTES + 1))])


if __name__ == "__main__":
    unittest.main()
