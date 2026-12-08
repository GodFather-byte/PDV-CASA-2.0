"""Vendas de um horário do dia por e-mail, em PDF (`backend/relatorio_horario.py`): a noite das 20h às 8h, entregue
quando o horário fecha. O que entra e o que fica de fora do intervalo, quando sai (pede ao caixa que mande já e espera
as últimas vendas), uma vez só por horário, o que acontece quando o e-mail falha, e as rotas do painel do dono."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import re
import unittest
import zlib
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

from src.core import formatacao as fmt
from src.sync import painel_ritmo
from tests.test_painel_dono import TOKENS, BaseNuvem, TestClient, _ClienteSemTimeout, nuvem

try:
    from backend import cobranca_mercadopago as cobranca, painel, pdf_relatorio, relatorio_diario, relatorio_horario as rh
    from backend.memoria_nuvem import memoria
except (ImportError, RuntimeError):
    cobranca = painel = pdf_relatorio = relatorio_diario = rh = memoria = None

RAIZ = Path(__file__).resolve().parent.parent


def texto_do_pdf(pdf: bytes) -> str:
    """O que está escrito no PDF, na ordem das folhas (os conteúdos são comprimidos)."""
    return "\n".join(zlib.decompress(fluxo).decode("cp1252")
                     for fluxo in re.findall(rb"stream\n(.*?)\nendstream", pdf, re.S))


@unittest.skipIf(rh is None, "Dependências da nuvem ausentes")
class TesteHorario(unittest.TestCase):
    def test_o_horario_mais_recente_que_ja_fechou(self):
        casos = {
            (datetime(2026, 12, 7, 10, 55), 20, 8): ("2026-12-06 20", "2026-12-07 08"),   # o exemplo do dono
            (datetime(2026, 12, 7, 8, 0), 20, 8): ("2026-12-06 20", "2026-12-07 08"),     # fechou agora
            (datetime(2026, 12, 7, 7, 59), 20, 8): ("2026-12-05 20", "2026-12-06 08"),    # o de hoje ainda não fechou
            (datetime(2026, 12, 7, 23, 0), 8, 20): ("2026-12-07 08", "2026-12-07 20"),    # horário dentro do mesmo dia
            (datetime(2026, 12, 7, 23, 0), 6, 6): ("2026-12-06 06", "2026-12-07 06"),     # 24 horas
            (datetime(2027, 1, 1, 9, 0), 20, 8): ("2026-12-31 20", "2027-01-01 08"),      # virada do ano
        }
        for (agora, inicio, fim), esperado in casos.items():
            with self.subTest(agora=agora, inicio=inicio, fim=fim):
                self.assertEqual(tuple(m.strftime("%Y-%m-%d %H") for m in rh.horario(agora, inicio, fim)), esperado)

    def test_com_o_dia_em_dois_periodos_vale_o_que_fechou_por_ultimo(self):
        casos = {
            datetime(2026, 12, 7, 21, 0): ("2026-12-07 08", "2026-12-07 20"),     # o dia acabou de fechar
            datetime(2026, 12, 7, 20, 0): ("2026-12-07 08", "2026-12-07 20"),
            datetime(2026, 12, 7, 19, 59): ("2026-12-06 20", "2026-12-07 08"),    # ainda vale a noite
            datetime(2026, 12, 8, 8, 0): ("2026-12-07 20", "2026-12-08 08"),
            datetime(2026, 12, 8, 3, 0): ("2026-12-07 08", "2026-12-07 20"),      # de madrugada, o último fechado é o dia
        }
        for agora, esperado in casos.items():
            with self.subTest(agora=agora):
                for horas in ((20, 8), (8, 20)):                             # tanto faz qual dos dois a loja escolheu
                    self.assertEqual(tuple(m.strftime("%Y-%m-%d %H") for m in rh.horario(agora, *horas, True)), esperado)
        self.assertEqual(rh.horario(datetime(2026, 12, 7, 21, 0), 6, 6, True), rh.horario(datetime(2026, 12, 7, 21, 0), 6, 6))

    def test_quando_fecha_o_proximo_horario(self):
        agora = datetime(2026, 12, 7, 21, 0, 30)
        self.assertEqual(rh.proximo_fim(agora, 20, 8), datetime(2026, 12, 8, 8, 0))
        self.assertEqual(rh.proximo_fim(agora, 20, 8, True), datetime(2026, 12, 8, 8, 0))
        self.assertEqual(rh.proximo_fim(datetime(2026, 12, 7, 9, 0), 20, 8), datetime(2026, 12, 8, 8, 0))
        self.assertEqual(rh.proximo_fim(datetime(2026, 12, 7, 9, 0), 20, 8, True), datetime(2026, 12, 7, 20, 0))
        self.assertEqual(rh.proximo_fim(datetime(2026, 12, 7, 20, 0), 20, 8, True), datetime(2026, 12, 8, 8, 0))
        self.assertEqual(rh.nome_do_horario(20, 8), "das 20h às 8h")
        self.assertEqual(rh.nome_do_horario(20, 8, True), "das 20h às 8h e das 8h às 20h")


@unittest.skipIf(TestClient is None or rh is None, "Dependências da nuvem ausentes")
class BaseHorario(BaseNuvem):
    def setUp(self):
        super().setUp()
        self.emails = []
        self.adiantado = timedelta(0)                    # quanto o relógio da nuvem está na frente do relógio do caixa
        for alvo in (
                mock.patch.object(rh, "_enviar", side_effect=lambda destino, email: self.emails.append((destino, email))),
                mock.patch.object(rh, "disparar_em_segundo_plano", return_value=False),   # aqui o envio é chamado à mão
                # A nuvem dos testes marca a chegada pelo relógio de verdade; aqui ela segue o relógio do caixa de teste.
                mock.patch.object(painel, "_agora", side_effect=lambda: (fmt.agora_dt() + self.adiantado).strftime(rh.FORMATO)),
                mock.patch.object(rh, "_agora", side_effect=lambda: fmt.agora_dt() + self.adiantado)):
            alvo.start()
            self.addCleanup(alvo.stop)
        self.addCleanup(self.esvaziar)
        self.esvaziar()
        self.sessao = self.entrar()

    @staticmethod
    def esvaziar():
        with nuvem.SessionLocal() as db:
            db.query(rh.RelatorioHorario).delete()
            db.query(relatorio_diario.RelatorioDiario).delete()
            db.commit()
        rh._falhas.clear()
        rh._pedidos.clear()
        for loja in TOKENS:
            memoria._pedidos.pop(loja, None)                 # pedido de envio que um teste deixou na memória da nuvem
            relatorio_diario._envios_manuais.pop(loja, None)  # e o limite de "enviar agora" por hora

    def as_(self, dia, hora, minuto=0):
        self._hora["t"] = datetime(2026, 10, dia, hora, minuto)

    def ligar(self, emails="supervisor@exemplo.com", loja="ADEGA-1", inicio=20, fim=8, dois=False):
        """Liga direto no banco, sem horário já enviado: como a loja que está ligada há dias."""
        with nuvem.SessionLocal() as db:
            db.add(rh.RelatorioHorario(chave_loja=loja, ativo=True, emails=emails, hora_inicio=inicio, hora_fim=fim,
                                       dois_periodos=dois))
            db.commit()

    def noite(self):
        """A noite de 03 para 04/10: uma venda antes das 20h e outra às 8h em ponto ficam de fora."""
        self.as_(3, 19, 59)
        self.venda_fechada((self.agua, 1))                                  # antes do horário: fora
        self.as_(3, 20, 0)
        self.venda_fechada((self.skol, 2))                                  # 20:00 em ponto: dentro
        self.as_(3, 23, 30)
        self.venda_fechada((self.skol, 1), forma="Pix")
        self.as_(4, 2, 15)
        self.venda_fechada((self.agua, 3), forma="Cartão Débito")
        self.as_(4, 3, 0)
        desistiu = self.venda_fechada((self.skol, 1))
        self.caixa.cancelar_venda(desistiu["id"], "cliente desistiu")
        self.as_(4, 7, 59)
        self.venda_fechada((self.agua, 2))
        self.as_(4, 8, 0)
        self.venda_fechada((self.agua, 1))                                  # 08:00 em ponto: já é do horário seguinte

    def rodar(self):
        with nuvem.SessionLocal() as db:
            resultado = rh.enviar_pendentes(db)
        self.proximo_seg = resultado.pop("proximo_seg")
        return resultado

    def avisar_fila(self, quantas, loja="ADEGA-1"):
        """O retrato guardado na nuvem passa a dizer que o caixa tinha `quantas` vendas na fila quando falou."""
        with nuvem.SessionLocal() as db:
            linha = db.query(painel.PainelCaixa).filter_by(chave_loja=loja).one()
            linha.dados = json.dumps({**json.loads(linha.dados), "vendas_pendentes_envio": quantas})
            db.commit()

    def status(self, loja="ADEGA-1"):
        with nuvem.SessionLocal() as db:
            linha = db.get(rh.RelatorioHorario, loja)
            return linha.ultimo_fim, linha.ultimo_status


class TesteRelatorioDaNoite(BaseHorario):
    def test_as_oito_sai_o_pdf_com_as_vendas_das_vinte_as_oito_e_so_elas(self):
        self.ligar()
        self.noite()
        self.as_(4, 8, 1)
        self.subir()
        self.assertEqual(self.rodar(), {"enviados": 1, "falhas": 0, "esperando": 0, "ligadas": 1})
        (destino, email), = self.emails
        self.assertEqual(destino, "supervisor@exemplo.com")
        # Dentro: 2 SKOL (20:00), 1 SKOL no Pix (23:30), 3 AGUA no débito (02:15) e 2 AGUA (07:59). A cancelada não soma.
        self.assertEqual(self.banco.valor(
            "SELECT SUM(total_cent) FROM vendas WHERE status = 'fechada' AND fechada_em >= '2026-10-03 20:00:00' "
            "AND fechada_em < '2026-10-04 08:00:00'"), 4150)
        total = "41,50"                                              # 16,00 + 8,00 + 10,50 + 7,00
        self.assertEqual(email["assunto"], f"Adega 1: vendas das 20h às 8h (03/10 a 04/10) — R$ {total} em 4 venda(s)")
        self.assertEqual(email["nome_pdf"], "vendas-2026-10-03-20h-a-2026-10-04-08h.pdf")
        corpo = email["texto"]
        for trecho in ("Vendas das 20:00 de sábado, 03/10/2026, às 08:00 de domingo, 04/10/2026",
                       f"Vendeu R$ {total} em 4 venda(s).", "COMO FOI PAGO", "- Cartão Débito: R$ 10,50 em 1 pagamento(s)",
                       "- Pix:", "HORA A HORA", "03/10 20h: 1 venda(s)", "04/10 07h: 1 venda(s), R$ 7,00",
                       "1 venda(s) cancelada(s)", "Todas as vendas saíram no login ADM.",
                       "O relatório completo está no PDF anexo"):
            self.assertIn(trecho, corpo)
        self.assertNotIn("19h", corpo)
        self.assertNotIn("08h:", corpo)
        # O retrato chegou dizendo "5 vendas na fila" e as 5 vieram com ele: não é pendência, e o caixa não foi chamado.
        self.assertNotIn("para mandar à nuvem", corpo)
        self.assertNotIn("pela última vez", corpo)
        self.assertNotIn("ADEGA-1", memoria._pedidos)
        self.assertEqual(self.proximo_seg, 24 * 3600 - 60)           # a próxima olhada que importa: 08:00 de amanhã
        completo = email["texto_completo"]
        for trecho in ("1. RESUMO", "2. FORMAS DE PAGAMENTO", "3. HORA A HORA", "4. OPERADORES", "5. PRODUTOS VENDIDOS (2)",
                       "6. VENDA POR VENDA (5)", "7. CANCELAMENTOS E DESCONTOS", "8. CAIXA", "PONTOS DE ATENÇÃO",
                       "03/10 20:00", "04/10 07:59", "CANCELADA", "cancelada por ADM: cliente desistiu",
                       "3 x AGUA", "2 x SKOL", "Turno aberto (Caixa 1): nº 1, operador ADM",
                       "04/10 04h" + " " * 10 + "0"):                # hora sem venda também aparece
            self.assertIn(trecho, completo)
        self.assertNotIn("03/10 19:59", completo)
        self.assertNotIn("04/10 08:00 ", completo)
        self.assertNotIn("relógio do computador", completo)
        self.assertLessEqual(max(len(linha) for linha in completo.splitlines()), rh.W)
        pdf = email["pdf"]
        self.assertTrue(pdf.startswith(b"%PDF-1.4"))
        escrito = texto_do_pdf(pdf)
        for trecho in ("(Adega 1) Tj", "6. VENDA POR VENDA \\(5\\)", "3 x AGUA", "Página 1 de "):
            self.assertIn(trecho, escrito)
        self.assertEqual(self.status()[0], "2026-10-04 08")
        self.assertIn("para 1 e-mail(s): 04/10", self.status()[1])
        # Uma vez só por horário, mesmo com mais envios do caixa e mais passadas.
        self.as_(4, 9, 30)
        self.subir()
        self.assertEqual(self.rodar()["enviados"], 0)
        self.assertEqual(len(self.emails), 1)

    def test_sem_email_proprio_vai_para_o_do_relatorio_diario(self):
        with nuvem.SessionLocal() as db:
            relatorio_diario.salvar(db, "ADEGA-1", "dono@exemplo.com, gerente@exemplo.com", True)
        self.ligar(emails="")
        self.noite()
        self.as_(4, 8, 1)
        self.subir()
        self.rodar()
        self.assertEqual([destino for destino, _ in self.emails], ["dono@exemplo.com", "gerente@exemplo.com"])

    def test_frase_comprida_quebra_em_vez_de_ser_cortada(self):
        self.ligar()
        self.as_(3, 22, 0)
        venda = self.venda_fechada((self.skol, 1))
        motivo = ("cliente pediu para trocar a cerveja por outra marca e depois desistiu da compra porque o cartão "
                  "não passou na maquininha da loja")
        self.caixa.cancelar_venda(venda["id"], motivo)
        self.as_(4, 8, 1)
        self.subir()
        self.rodar()
        email = self.emails[0][1]
        linhas = email["texto_completo"].splitlines()
        self.assertLessEqual(max(len(linha) for linha in linhas), rh.W)
        self.assertEqual(" ".join(email["texto_completo"].split()).count(motivo), 2)    # inteiro, na venda e na seção 7
        escrito = [re.sub(r"\\(.)", r"\1", trecho) for trecho in re.findall(r"\((.*)\) Tj", texto_do_pdf(email["pdf"]))]
        self.assertLessEqual(max(len(trecho) for trecho in escrito), rh.W)
        self.assertEqual(" ".join(" ".join(escrito).split()).count(motivo), 2)          # e no PDF também

    def test_com_operador_proprio_nao_ha_aviso_do_login_adm(self):
        self.ligar()
        self.banco.executar("UPDATE operadores SET nome = 'BRUNA' WHERE id = ?", (self.adm,))
        self.noite()
        self.as_(4, 8, 1)
        self.subir()
        self.rodar()
        email = self.emails[0][1]
        self.assertNotIn("login ADM", email["texto"])
        self.assertIn("cancelada por BRUNA: cliente desistiu", email["texto_completo"])

    def test_noite_sem_venda_tambem_sai_para_a_loja_que_esta_no_ar(self):
        self.ligar()
        self.as_(4, 8, 2)
        self.subir()
        self.rodar()
        (_, email), = self.emails
        self.assertIn("R$ 0,00 em 0 venda(s)", email["assunto"])
        self.assertIn("Nenhuma venda fechada neste horário está na nuvem.", email["texto"])
        self.assertNotIn("login ADM", email["texto"])

    def test_compara_com_o_mesmo_horario_da_semana_anterior(self):
        self.ligar()
        self.as_(3, 22, 0)
        self.venda_fechada((self.skol, 1))                                  # R$ 8,00 na noite de 03/10
        self.as_(10, 22, 0)
        self.venda_fechada((self.skol, 2))                                  # R$ 16,00 na de 10/10
        self.as_(11, 8, 1)
        self.subir()
        self.rodar()
        self.assertIn("Mesmo horário uma semana antes: R$ 8,00 em 1 venda(s) (+100%).", self.emails[-1][1]["texto"])

    def test_sangria_e_fechamento_do_horario_entram_na_secao_do_caixa(self):
        from backend import fechamentos
        self.ligar()
        self.as_(3, 22, 0)
        self.venda_fechada((self.skol, 1))
        self.turnos.movimentar(self.turno, self.adm, "saida", 1500, "malote")
        self.as_(4, 1, 0)
        esperado = self.turnos.resumo(self.turno)["esperado"]
        self.turnos.fechar(self.turno, self.adm, esperado - 500, justificativa="troco errado")
        self.as_(4, 8, 1)
        with mock.patch.object(fechamentos, "_agendar"):
            self.subir()
        self.rodar()
        completo = self.emails[0][1]["texto_completo"]
        for trecho in ("Sangrias e saídas no horário: R$ 15,00 em 1 retirada(s).", "03/10 22:00", "malote (ADM)",
                       "Turno 1 (ADM), aberto em 03/10 21:00 e fechado em 04/10 01:00: esperado",
                       "FALTOU R$ 5,00. Justificativa: troco errado"):
            self.assertIn(trecho, " ".join(completo.split()))
        self.assertNotIn("Turno aberto", completo)


class TesteQuandoSai(BaseHorario):
    def test_espera_o_caixa_mandar_as_ultimas_vendas_do_horario(self):
        """O caixa manda de 15 em 15 minutos: às 08:00 em ponto a venda das 07:59 ainda não chegou."""
        self.ligar()
        self.as_(4, 7, 44)
        self.venda_fechada((self.skol, 1))
        self.as_(4, 7, 45)
        self.subir()
        self.as_(4, 7, 59)
        self.venda_fechada((self.agua, 2))                                  # fechada, mas ainda só no caixa
        self.as_(4, 8, 0)
        self.assertEqual(self.rodar(), {"enviados": 0, "falhas": 0, "esperando": 1, "ligadas": 1})
        self.assertEqual(self.emails, [])
        self.as_(4, 8, 1)
        self.subir()                                                        # a janela do caixa virou: chegou tudo
        self.as_(4, 8, 2)
        self.assertEqual(self.rodar()["enviados"], 1)
        self.assertIn("em 2 venda(s)", self.emails[0][1]["assunto"])
        self.assertNotIn("ainda não chegaram", self.emails[0][1]["texto"])

    def test_venda_que_o_caixa_avisou_e_nao_chegou_segura_o_relatorio_e_depois_vira_aviso(self):
        """O retrato conta a fila de antes do envio: 3 avisadas e 3 chegadas não é pendência; 5 avisadas e 3 chegadas, é."""
        self.ligar()
        self.as_(4, 7, 50)
        for _ in range(3):
            self.venda_fechada((self.agua, 1))
        self.as_(4, 8, 1)
        self.subir()
        with nuvem.SessionLocal() as db:
            self.assertEqual(rh.situacao_dos_caixas(db, "ADEGA-1", *rh.horario(rh._agora(), 20, 8))["pendentes"], 0)
        self.avisar_fila(5)                                                 # o envio parou no meio do caminho
        self.assertEqual(self.rodar(), {"enviados": 0, "falhas": 0, "esperando": 1, "ligadas": 1})
        self.as_(4, 8, 21)
        self.assertEqual(self.rodar()["enviados"], 1)
        self.assertIn("O caixa avisou que ainda tem 2 venda(s) para mandar à nuvem.", self.emails[0][1]["texto"])

    def test_caixa_calado_nao_segura_o_relatorio_alem_de_vinte_minutos(self):
        self.ligar()
        self.as_(4, 6, 0)
        self.venda_fechada((self.skol, 1))
        self.subir()
        self.as_(4, 8, 19)
        self.assertEqual(self.rodar()["esperando"], 1)
        self.as_(4, 8, 21)
        self.assertEqual(self.rodar(), {"enviados": 1, "falhas": 0, "esperando": 0, "ligadas": 1})
        self.assertIn("O caixa falou com a nuvem pela última vez às 06:00 de 04/10. Se a loja vendeu depois disso",
                      self.emails[0][1]["texto"])

    def test_loja_sem_internet_a_noite_recebe_quando_volta_e_loja_parada_nao_recebe_nada(self):
        self.ligar()
        self.as_(3, 15, 0)
        self.subir()                                                        # último contato antes do horário
        self.as_(3, 23, 0)
        self.venda_fechada((self.skol, 1))                                  # vendeu sem internet
        self.as_(4, 9, 0)
        self.assertEqual(self.rodar(), {"enviados": 0, "falhas": 0, "esperando": 0, "ligadas": 1})
        self.as_(4, 10, 15)
        self.subir()                                                        # a internet voltou
        self.assertEqual(self.rodar()["enviados"], 1)
        self.assertIn("em 1 venda(s)", self.emails[0][1]["assunto"])
        # Na noite seguinte a loja não liga mais o computador: passadas 12 horas, o horário é dado por perdido.
        self.as_(5, 19, 59)
        self.assertEqual(self.rodar()["enviados"], 0)
        self.assertEqual(self.status()[0], "2026-10-04 08")
        self.as_(5, 20, 1)
        self.rodar()
        self.assertEqual(self.status(), ("2026-10-05 08", "Horário de 05/10 não enviado: a loja não mandou dados a tempo."))
        self.assertEqual(len(self.emails), 1)

    def test_relogio_do_caixa_fora_de_hora_vira_ponto_de_atencao(self):
        """Aconteceu numa loja: o computador ficou 80 minutos atrasado e as vendas saíam com a hora errada."""
        self.ligar()
        self.adiantado = timedelta(minutes=80)                              # a nuvem (hora certa) 80 min na frente do caixa
        self.as_(4, 6, 50)
        self.venda_fechada((self.skol, 1))
        self.subir()
        self.as_(4, 7, 0)                                                   # 08:20 na hora certa: não espera mais
        self.rodar()
        (_, email), = self.emails
        self.assertIn("O relógio do computador (Caixa 1) está 80 min atrasado em relação à hora certa", email["texto"])
        self.assertIn("PONTOS DE ATENÇÃO", email["texto_completo"])

    def test_turno_aberto_ha_dias_vira_ponto_de_atencao(self):
        self.ligar()
        self.banco.executar("UPDATE turnos SET aberto_em = '2026-10-01 09:00:00' WHERE id = ?", (self.turno,))
        self.as_(4, 8, 1)
        self.subir()
        self.rodar()
        self.assertIn("O turno do caixa está aberto desde 01/10 09:00 (2 dia(s))", self.emails[0][1]["texto"])

    def test_desligado_ou_sem_destino_nao_manda(self):
        self.ligar(emails="")                                               # ligado, mas sem e-mail nenhum
        with nuvem.SessionLocal() as db:
            db.add(rh.RelatorioHorario(chave_loja="ADEGA-2", ativo=False, emails="x@exemplo.com"))
            db.commit()
        self.as_(4, 8, 1)
        self.subir()
        self.assertEqual(self.rodar(), {"enviados": 0, "falhas": 0, "esperando": 0, "ligadas": 1})
        self.assertEqual(self.emails, [])

    def test_horario_diferente_por_loja(self):
        self.ligar(inicio=8, fim=20)                                        # o dia, das 8h às 20h
        self.as_(4, 7, 0)
        self.venda_fechada((self.skol, 1))                                  # fora
        self.as_(4, 12, 0)
        self.venda_fechada((self.agua, 1))
        self.as_(4, 20, 1)
        self.subir()
        self.rodar()
        (_, email), = self.emails
        self.assertIn("vendas das 8h às 20h (04/10) — R$ 3,50 em 1 venda(s)", email["assunto"])
        self.assertIn("12h: 1 venda(s), R$ 3,50", email["texto"])           # no mesmo dia, a hora vai sem a data


class TesteDoisPeriodos(BaseHorario):
    """A loja que troca de caixa às 8h e às 20h: um PDF a cada troca, e cada venda em um PDF só."""

    def test_sai_um_pdf_as_vinte_com_o_dia_e_outro_as_oito_com_a_noite(self):
        self.ligar(dois=True)
        self.as_(4, 7, 59)
        self.venda_fechada((self.agua, 1))                                  # ainda é a noite anterior
        self.as_(4, 8, 0)
        self.venda_fechada((self.skol, 1))                                  # 08:00 em ponto: já é o dia
        self.as_(4, 19, 59)
        self.venda_fechada((self.agua, 2))
        self.as_(4, 20, 0)
        self.venda_fechada((self.skol, 2))                                  # 20:00 em ponto: já é a noite
        self.as_(4, 20, 1)
        self.subir()
        self.assertEqual(self.rodar(), {"enviados": 1, "falhas": 0, "esperando": 0, "ligadas": 1})
        dia = self.emails[-1][1]
        self.assertEqual(dia["assunto"], "Adega 1: vendas das 8h às 20h (04/10) — R$ 15,00 em 2 venda(s)")
        self.assertEqual(dia["nome_pdf"], "vendas-2026-10-04-08h-a-2026-10-04-20h.pdf")
        self.assertIn("Vendas das 08:00 às 20:00 de domingo, 04/10/2026", dia["texto"])
        self.assertIn("08h: 1 venda(s), R$ 8,00", dia["texto"])
        self.assertIn("19h: 1 venda(s), R$ 7,00", dia["texto"])
        self.assertEqual(self.proximo_seg, 12 * 3600 - 60)                  # a próxima troca: 08:00 de amanhã
        self.assertEqual(self.rodar()["enviados"], 0)                       # uma vez só
        self.as_(4, 23, 30)
        self.venda_fechada((self.agua, 1), forma="Pix")
        self.as_(5, 8, 1)
        self.subir()
        self.assertEqual(self.rodar()["enviados"], 1)
        noite = self.emails[-1][1]
        self.assertEqual(noite["assunto"], "Adega 1: vendas das 20h às 8h (04/10 a 05/10) — R$ 19,50 em 2 venda(s)")
        self.assertEqual(self.proximo_seg, 12 * 3600 - 60)                  # e a seguinte: 20:00 de hoje
        self.assertEqual(self.status()[0], "2026-10-05 08")
        self.assertEqual(len(self.emails), 2)

    def test_avisa_quando_o_caixa_nao_foi_fechado_na_troca(self):
        from backend import fechamentos
        self.ligar(dois=True)
        self.as_(4, 20, 1)
        self.subir()
        self.rodar()
        dia = self.emails[-1][1]["texto"]
        self.assertIn("O caixa não foi fechado na troca das 08:00 de 04/10: o turno aberto em 03/10 às 21:00 continua "
                      "aberto.", dia)
        self.assertNotIn("está aberto desde", dia)                          # um aviso só para o mesmo turno
        # O operador fecha, e outro abre, dez minutos antes da troca das 8h: o turno novo é o do período seguinte.
        self.as_(5, 7, 50)
        self.turnos.fechar(self.turno, self.adm, self.turnos.resumo(self.turno)["esperado"])
        self.turnos.abrir(self.adm, self.turnos.numero_sugerido(), 10000)
        self.as_(5, 8, 1)
        with mock.patch.object(fechamentos, "_agendar"):
            self.subir()
        self.rodar()
        noite = self.emails[-1][1]
        self.assertIn("(04/10 a 05/10)", noite["assunto"])
        self.assertNotIn("não foi fechado na troca", noite["texto"])
        self.assertIn("Turno 1 (ADM), aberto em 03/10 21:00 e fechado em 05/10 07:50: esperado",
                      " ".join(noite["texto_completo"].split()))
        self.as_(5, 20, 1)
        self.subir()
        self.rodar()
        self.assertIn("(05/10)", self.emails[-1][1]["assunto"])
        self.assertNotIn("não foi fechado na troca", self.emails[-1][1]["texto"])

    def test_loja_de_um_horario_so_nao_recebe_o_aviso_da_troca(self):
        self.ligar()
        self.as_(4, 8, 1)
        self.subir()
        self.rodar()
        self.assertNotIn("não foi fechado na troca", self.emails[-1][1]["texto"])

    def test_painel_liga_os_dois_periodos_e_a_tela_antiga_nao_desliga_sem_querer(self):
        corpo = {"ativo": True, "emails": "dono@exemplo.com", "hora_inicio": 20, "hora_fim": 8}
        salvo = self.http.post("/v1/painel/relatorio-horario", headers=self.sessao, json={**corpo, "dois_periodos": True})
        self.assertEqual(salvo.status_code, 200, salvo.text)
        self.assertEqual((salvo.json()["dois_periodos"], salvo.json()["horario"]), (True, "das 20h às 8h e das 8h às 20h"))
        # A tela que ficou guardada no celular do dono ainda não manda a opção: salvar por ela não mexe nos dois períodos.
        antigo = self.http.post("/v1/painel/relatorio-horario", headers=self.sessao, json={**corpo, "emails": "outro@exemplo.com"})
        self.assertEqual((antigo.json()["dois_periodos"], antigo.json()["emails"]), (True, ["outro@exemplo.com"]))
        visto = self.http.get("/v1/painel/relatorio-horario", headers=self.sessao).json()
        self.assertTrue(visto["dois_periodos"])
        desligado = self.http.post("/v1/painel/relatorio-horario", headers=self.sessao, json={**corpo, "dois_periodos": False})
        self.assertEqual((desligado.json()["dois_periodos"], desligado.json()["horario"]), (False, "das 20h às 8h"))

    def test_ligar_os_dois_periodos_pelo_painel_nao_manda_o_periodo_que_ja_fechou(self):
        self.as_(4, 9, 0)
        self.venda_fechada((self.skol, 1))
        self.as_(4, 21, 0)
        self.subir()
        self.http.post("/v1/painel/relatorio-horario", headers=self.sessao, json={
            "ativo": True, "emails": "dono@exemplo.com", "hora_inicio": 20, "hora_fim": 8})
        self.http.post("/v1/painel/relatorio-horario", headers=self.sessao, json={
            "ativo": True, "emails": "dono@exemplo.com", "hora_inicio": 20, "hora_fim": 8, "dois_periodos": True})
        self.assertEqual(self.rodar()["enviados"], 0)                       # o dia de hoje fica para o botão
        agora = self.http.post("/v1/painel/relatorio-horario/enviar-agora", headers=self.sessao)
        self.assertEqual(agora.status_code, 200, agora.text)
        self.assertIn("vendas das 8h às 20h (04/10)", self.emails[-1][1]["assunto"])
        arquivo = self.http.get("/v1/painel/relatorio-horario/pdf", headers=self.sessao)
        self.assertIn('filename="vendas-2026-10-04-08h-a-2026-10-04-20h.pdf"', arquivo.headers["content-disposition"])

    def test_tabela_que_ja_existia_na_nuvem_ganha_a_coluna_uma_vez_so(self):
        """`create_all` não altera tabela existente: a coluna dos dois períodos entra pelo ALTER da subida da nuvem."""
        from sqlalchemy import create_engine, inspect, text
        antigo = create_engine("sqlite://")
        with antigo.begin() as con:
            con.execute(text("CREATE TABLE relatorios_horario (chave_loja VARCHAR PRIMARY KEY, ativo BOOLEAN NOT NULL, "
                             "emails VARCHAR(300) NOT NULL, hora_inicio INTEGER NOT NULL, hora_fim INTEGER NOT NULL, "
                             "ultimo_fim VARCHAR(13), ultimo_status VARCHAR(200) NOT NULL, atualizado_em VARCHAR(19) NOT NULL)"))
            con.execute(text("INSERT INTO relatorios_horario VALUES ('LOJA-ANTIGA', 1, '', 20, 8, NULL, '', '')"))
        with mock.patch.object(nuvem, "engine", antigo):
            nuvem._acrescentar_colunas()
            nuvem._acrescentar_colunas()                                    # a segunda subida não tenta de novo
        with antigo.begin() as con:
            self.assertIn("dois_periodos", {c["name"] for c in inspect(con).get_columns("relatorios_horario")})
            self.assertIsNone(con.execute(text("SELECT dois_periodos FROM relatorios_horario")).scalar())
        # Linha de antes da coluna vem sem valor: conta como um período só.
        from sqlalchemy.orm import sessionmaker
        with sessionmaker(bind=antigo)() as db:
            linha = db.get(rh.RelatorioHorario, "LOJA-ANTIGA")
            self.assertEqual((linha.hora_inicio, linha.hora_fim, bool(linha.dois_periodos)), (20, 8, False))


class TestePedidoDeEnvio(BaseHorario):
    CAIXA = {"Authorization": f"Bearer {TOKENS['ADEGA-1']}"}

    def test_no_fim_do_horario_pede_ao_caixa_parado_que_mande_ja_e_o_relatorio_sai_quando_ele_responde(self):
        """Caixa parado não fala com a nuvem. Sem o pedido, o relatório das 8h só sairia às 8h20, e com aviso."""
        self.ligar()
        cliente = _ClienteSemTimeout(self.http)
        self.as_(4, 7, 30)
        self.venda_fechada((self.skol, 1))
        painel_ritmo.enviar_se_preciso(self.banco, cliente)                 # o último contato; depois a loja para
        self.assertFalse(self.http.get("/v1/sync/pedido", headers=self.CAIXA).json()["pedido"])
        self.as_(4, 8, 0)
        self.assertEqual(self.rodar(), {"enviados": 0, "falhas": 0, "esperando": 1, "ligadas": 1})
        # É o que o caixa lê a cada 25 segundos, mesmo parado: o mesmo pedido do botão "Atualizar agora" do painel.
        self.assertTrue(self.http.get("/v1/sync/pedido", headers=self.CAIXA).json()["pedido"])
        painel_ritmo.enviar_se_preciso(self.banco, cliente, forcar_batimento=True)      # o caixa atende: um batimento
        self.as_(4, 8, 1)
        self.assertEqual(self.rodar()["enviados"], 1)
        email = self.emails[0][1]
        self.assertIn("em 1 venda(s)", email["assunto"])
        self.assertNotIn("pela última vez", email["texto"])
        self.assertIn("Último contato do caixa com a nuvem: 04/10 08:00.", email["texto_completo"])

    def test_pede_poucas_vezes_por_horario_com_intervalo_e_so_para_loja_viva(self):
        self.ligar()
        self.ligar(loja="ADEGA-2")                                          # ligada, mas o caixa dela nunca falou
        self.as_(4, 7, 30)
        self.subir()
        self.as_(4, 8, 0)
        relogio = {"t": 1000.0}
        pedidos = []
        with mock.patch.object(rh, "_tique", side_effect=lambda: relogio["t"]):
            for passou in (0, 60, rh.PEDIR_DE_NOVO_SEG, 60, rh.PEDIR_DE_NOVO_SEG, rh.PEDIR_DE_NOVO_SEG):
                relogio["t"] += passou
                self.assertEqual(self.rodar()["esperando"], 1)              # a loja 2, calada há dias, não é esperada
                pedidos.append(memoria._pedidos["ADEGA-1"]["id"])
            self.assertEqual(pedidos[0], pedidos[1])                        # um minuto depois ainda vale o primeiro
            self.assertEqual(len(set(pedidos)), rh.MAX_PEDIDOS)
            self.assertEqual(pedidos[-2], pedidos[-1])                      # depois do terceiro, não insiste
            self.assertNotIn("ADEGA-2", memoria._pedidos)
            # Outro horário, outra conta: na manhã seguinte pede de novo.
            self.as_(4, 12, 0)
            self.subir()
            self.as_(5, 8, 0)
            relogio["t"] += 12 * 3600
            self.rodar()
            self.assertNotIn(memoria._pedidos["ADEGA-1"]["id"], pedidos)

    def test_dois_relatorios_esperando_a_mesma_loja_nao_dobram_os_pedidos(self):
        """Às 8h o relatório do horário e o diário podem esperar o mesmo caixa: o segundo aproveita o pedido do primeiro."""
        relogio = {"t": 1000.0}
        with mock.patch.object(rh, "_tique", side_effect=lambda: relogio["t"]):
            self.assertTrue(rh._pedir_envio("ADEGA-1", "2026-10-04 08"))
            primeiro = memoria._pedidos["ADEGA-1"]["id"]
            self.assertFalse(rh._pedir_envio("ADEGA-1", "dia 2026-10-03"))    # acabou de pedir: não pede outra vez
            self.assertEqual(memoria._pedidos["ADEGA-1"]["id"], primeiro)
            relogio["t"] += rh.PEDIR_DE_NOVO_SEG
            self.assertTrue(rh._pedir_envio("ADEGA-1", "dia 2026-10-03"))     # o caixa não respondeu: o outro insiste
            self.assertNotEqual(memoria._pedidos["ADEGA-1"]["id"], primeiro)


class TesteFalhaNoEmail(BaseHorario):
    def test_falha_devolve_o_horario_para_a_fila_com_intervalo_e_desiste_na_quarta(self):
        self.ligar()
        self.as_(4, 8, 1)
        self.subir()
        relogio = {"t": 1000.0}
        with mock.patch.object(rh, "_enviar", side_effect=RuntimeError("Brevo fora do ar")), \
                mock.patch.object(rh, "_tique", side_effect=lambda: relogio["t"]), \
                self.assertLogs("pdv.relatorio_horario", level="ERROR"):
            self.assertEqual(self.rodar()["falhas"], 1)
            self.assertEqual(self.status(), (None, "Falhou em 04/10 08:01: Brevo fora do ar"))
            cedo = self.rodar()                                             # cedo demais para tentar de novo:
            self.assertEqual((cedo["falhas"], cedo["esperando"]), (0, 1))   # espera, e a nuvem olha de novo em um minuto
            for _ in range(3):
                relogio["t"] += rh.TENTAR_DE_NOVO_SEG + 1
                self.assertEqual(self.rodar()["falhas"], 1)
            self.assertEqual(self.status()[0], "2026-10-04 08")             # desistiu deste horário
            relogio["t"] += rh.TENTAR_DE_NOVO_SEG + 1
            self.assertEqual(self.rodar()["falhas"], 0)
        self.assertEqual(self.emails, [])

    def test_falhou_uma_vez_e_depois_foi(self):
        self.ligar()
        self.as_(4, 8, 1)
        self.subir()
        relogio = {"t": 1000.0}
        with mock.patch.object(rh, "_tique", side_effect=lambda: relogio["t"]):
            with mock.patch.object(rh, "_enviar", side_effect=RuntimeError("fora do ar")), \
                    self.assertLogs("pdv.relatorio_horario", level="ERROR"):
                self.rodar()
            relogio["t"] += rh.TENTAR_DE_NOVO_SEG + 1
            self.assertEqual(self.rodar()["enviados"], 1)
        self.assertEqual(len(self.emails), 1)
        self.assertEqual(rh._falhas, {})

    def test_endereco_recusado_nao_impede_os_outros(self):
        self.ligar(emails="supervisor@exemplo.com,errado@exemplo.com")
        self.as_(4, 8, 1)
        self.subir()

        def enviar(destino, email):
            if destino.startswith("errado"):
                raise RuntimeError("caixa postal não existe")
            self.emails.append((destino, email))
        with mock.patch.object(rh, "_enviar", side_effect=enviar):
            self.assertEqual(self.rodar()["enviados"], 1)
        self.assertEqual([d for d, _ in self.emails], ["supervisor@exemplo.com"])
        self.assertIn("para 1 e-mail(s)", self.status()[1])
        self.assertIn("1 endereço(s) não aceitou(aram).", self.status()[1])


class TestePainelDoDono(BaseHorario):
    def test_liga_no_painel_escolhe_o_horario_e_o_que_ja_fechou_nao_sai_sozinho(self):
        inicial = self.http.get("/v1/painel/relatorio-horario", headers=self.sessao).json()
        self.assertEqual((inicial["ativo"], inicial["hora_inicio"], inicial["hora_fim"], inicial["horario"], inicial["emails"]),
                         (False, 20, 8, "das 20h às 8h", []))
        sem_email = self.http.post("/v1/painel/relatorio-horario", json={"ativo": True}, headers=self.sessao)
        self.assertEqual((sem_email.status_code, sem_email.json()["detail"]),
                         (422, "Informe pelo menos um e-mail para receber o relatório."))
        for corpo in ({"ativo": True, "emails": "dono@exemplo.com", "hora_fim": 24},
                      {"ativo": True, "emails": "isto não é e-mail"},
                      {"ativo": True, "emails": "a@x.com, b@x.com, c@x.com, d@x.com"}):
            self.assertEqual(self.http.post("/v1/painel/relatorio-horario", json=corpo, headers=self.sessao).status_code, 422)
        self.noite()
        self.as_(4, 9, 0)
        self.subir()
        salvo = self.http.post("/v1/painel/relatorio-horario", headers=self.sessao, json={
            "ativo": True, "emails": "Dono@Exemplo.com", "hora_inicio": 20, "hora_fim": 8})
        self.assertEqual(salvo.status_code, 200, salvo.text)
        self.assertEqual((salvo.json()["ativo"], salvo.json()["emails"]), (True, ["dono@exemplo.com"]))
        self.assertEqual(self.rodar()["enviados"], 0)                        # a noite que já fechou fica para o botão
        self.assertEqual(self.emails, [])
        agora = self.http.post("/v1/painel/relatorio-horario/enviar-agora", headers=self.sessao)
        self.assertEqual(agora.status_code, 200, agora.text)
        self.assertIn("para 1 e-mail(s): 04/10", agora.json()["mensagem"])
        self.assertEqual([d for d, _ in self.emails], ["dono@exemplo.com"])
        # Na manhã seguinte sai sozinho.
        self.as_(5, 8, 1)
        self.subir()
        self.assertEqual(self.rodar()["enviados"], 1)
        self.assertIn("(04/10 a 05/10)", self.emails[-1][1]["assunto"])

    def test_enviar_agora_sem_nada_salvo_vai_para_os_emails_do_relatorio_diario(self):
        with nuvem.SessionLocal() as db:
            relatorio_diario.salvar(db, "ADEGA-1", "dono@exemplo.com", True)
        self.noite()
        self.as_(4, 9, 0)
        self.subir()
        agora = self.http.post("/v1/painel/relatorio-horario/enviar-agora", headers=self.sessao)
        self.assertEqual(agora.status_code, 200, agora.text)
        self.assertEqual([destino for destino, _ in self.emails], ["dono@exemplo.com"])
        self.assertIn("(03/10 a 04/10)", self.emails[0][1]["assunto"])        # o horário padrão: das 20h às 8h

    def test_enviar_agora_tem_limite_por_hora_e_exige_email(self):
        sem = self.http.post("/v1/painel/relatorio-horario/enviar-agora", headers=self.sessao)
        self.assertEqual(sem.status_code, 422)
        self.ligar()
        self.as_(4, 9, 0)
        self.subir()
        codigos = [self.http.post("/v1/painel/relatorio-horario/enviar-agora", headers=self.sessao).status_code
                   for _ in range(4)]
        self.assertEqual(codigos, [200, 200, 200, 429])
        self.assertEqual(len(self.emails), 3)

    def test_baixa_o_pdf_do_ultimo_horario_e_so_o_da_propria_loja(self):
        self.noite()
        self.as_(4, 9, 0)
        self.subir()
        arquivo = self.http.get("/v1/painel/relatorio-horario/pdf", headers=self.sessao)
        self.assertEqual((arquivo.status_code, arquivo.headers["content-type"]), (200, "application/pdf"))
        self.assertIn('filename="vendas-2026-10-03-20h-a-2026-10-04-08h.pdf"', arquivo.headers["content-disposition"])
        self.assertIn("6. VENDA POR VENDA \\(5\\)", texto_do_pdf(arquivo.content))
        outra = self.entrar("ADEGA-2", "senha-forte-2")
        vazio = self.http.get("/v1/painel/relatorio-horario/pdf", headers=outra)
        self.assertIn("(Adega 2) Tj", texto_do_pdf(vazio.content))
        self.assertIn("6. VENDA POR VENDA \\(0\\)", texto_do_pdf(vazio.content))
        self.assertEqual(self.http.get("/v1/painel/relatorio-horario/pdf").status_code, 401)

    def test_tela_do_painel_tem_a_secao_e_o_script_liga_os_botoes(self):
        pagina = (RAIZ / "backend" / "painel_web" / "index.html").read_text(encoding="utf-8")
        script = (RAIZ / "backend" / "painel_web" / "app.js").read_text(encoding="utf-8")
        for ident in ("form-relatorio-horario", "horario-inicio", "horario-fim", "horario-dois", "horario-emails", "horario-ativo",
                      "horario-salvar", "horario-agora", "horario-pdf", "horario-status"):
            self.assertIn(f'id="{ident}"', pagina)
            self.assertIn(f'"{ident}"', script)
        for trecho in ('chamarApi("/relatorio-horario")', '"/relatorio-horario/enviar-agora"', '"/relatorio-horario/pdf"'):
            self.assertIn(trecho, script)


@unittest.skipIf(rh is None, "Dependências da nuvem ausentes")
class TesteVersaoSoTexto(unittest.TestCase):
    EMAIL = {"assunto": "Vendas", "texto": "resumo", "texto_completo": "tudo", "html": "<p>resumo</p>",
             "nome_pdf": "vendas.pdf", "pdf": b"%PDF"}

    def test_servico_de_email_recusa_o_pdf_e_vai_o_relatorio_inteiro_em_texto(self):
        chamadas = []

        def enviar_email(destino, assunto, corpo, html=None, anexos=None):
            chamadas.append((destino, corpo, bool(html), [nome for nome, _ in anexos or []]))
            if anexos:
                raise cobranca.ErroCobranca("Brevo recusou o envio (HTTP 400).")
        with mock.patch.object(cobranca, "enviar_email", side_effect=enviar_email), \
                self.assertLogs("pdv.relatorio_horario", level="WARNING"):
            rh._enviar("dono@exemplo.com", self.EMAIL)
        self.assertEqual(chamadas, [("dono@exemplo.com", "resumo", True, ["vendas.pdf"]),
                                    ("dono@exemplo.com", "tudo", False, [])])

    def test_email_aceito_vai_uma_vez_com_o_pdf(self):
        with mock.patch.object(cobranca, "enviar_email") as enviar_email:
            rh._enviar("dono@exemplo.com", self.EMAIL)
        enviar_email.assert_called_once_with("dono@exemplo.com", "Vendas", "resumo", "<p>resumo</p>", [("vendas.pdf", b"%PDF")])


@unittest.skipIf(rh is None, "Dependências da nuvem ausentes")
class TesteDisparo(unittest.TestCase):
    PARADA = {"enviados": 0, "falhas": 0, "esperando": 0, "ligadas": 1, "proximo_seg": 7200}

    def setUp(self):
        for nome, valor in (("_proxima_olhada", 0.0), ("_obrigatoria", None), ("_despertador_armado", False)):
            self.addCleanup(setattr, rh, nome, getattr(rh, nome))
            setattr(rh, nome, valor)                                        # como no processo recém-iniciado
        self.relogio = {"t": 5000.0}
        tique = mock.patch.object(rh, "_tique", side_effect=lambda: self.relogio["t"])
        tique.start()
        self.addCleanup(tique.stop)

    def passada(self, **resultado):
        """Uma passada com este resultado. Devolve em quanto tempo pode olhar de novo e em quanto tempo é a hora marcada."""
        with mock.patch.object(rh, "enviar_pendentes", return_value={**self.PARADA, **resultado}):
            rh._olhar()
        agora = self.relogio["t"]
        return rh._proxima_olhada - agora, None if rh._obrigatoria is None else rh._obrigatoria - agora

    def test_fora_da_hora_marcada_so_confere_de_carona_com_o_banco_ja_acordado(self):
        """A pergunta do caixa a cada 25 segundos passa por aqui: sozinha, ela não pode acordar o banco."""
        with mock.patch.object(rh.threading, "Thread") as linha:
            with mock.patch.object(rh, "_banco_acordado", return_value=False):
                self.assertFalse(rh.disparar_em_segundo_plano())
            linha.assert_not_called()
            with mock.patch.object(rh, "_banco_acordado", return_value=True):
                self.assertTrue(rh.disparar_em_segundo_plano())
                self.assertFalse(rh.disparar_em_segundo_plano())            # e não repete dentro do intervalo
            linha.assert_called_once()
            self.assertTrue(linha.call_args.kwargs["daemon"])

    def test_na_hora_marcada_confere_mesmo_com_o_banco_dormindo(self):
        self.passada()                                                      # o próximo horário fecha em duas horas
        with mock.patch.object(rh, "_banco_acordado", return_value=False), mock.patch.object(rh.threading, "Thread") as linha:
            self.relogio["t"] += 7199
            self.assertFalse(rh.disparar_em_segundo_plano())
            self.relogio["t"] += 1
            self.assertTrue(rh.disparar_em_segundo_plano())
            linha.assert_called_once()
            self.passada(ligadas=0)
            self.relogio["t"] += 10 * 3600
            self.assertFalse(rh.disparar_em_segundo_plano())                # sem loja ligada, não há hora marcada
            rh.acordar()                                                    # uma loja acabou de ligar no painel
            self.assertTrue(rh.disparar_em_segundo_plano())

    def test_com_loja_esperando_olha_de_minuto_em_minuto_e_sem_ninguem_esperando_so_no_fim_do_proximo_horario(self):
        with mock.patch.object(rh.threading, "Timer") as despertador:
            self.assertEqual(self.passada(esperando=1), (rh.OLHAR_CADA_SEG, rh.OLHAR_CADA_SEG))
            self.assertEqual(self.passada(esperando=1), (rh.OLHAR_CADA_SEG, rh.OLHAR_CADA_SEG))
            despertador.assert_called_once_with(rh.OLHAR_CADA_SEG, rh._despertar)      # um despertador por vez
            self.assertTrue(despertador.return_value.daemon)
            self.assertEqual(self.passada(falhas=1), (rh.OLHAR_CADA_SEG, rh.OLHAR_CADA_SEG))   # e-mail que falhou
            self.assertEqual(self.passada(), (rh.OLHAR_PARADO_SEG, 7200))    # carona a cada 5 min; marcada, o fim do horário
            self.assertEqual(self.passada(proximo_seg=45), (45, 45))
            self.assertEqual(self.passada(proximo_seg=0), (1, 1))
            self.assertEqual(self.passada(ligadas=0, proximo_seg=0), (rh.OLHAR_SEM_LOJA_SEG, None))
            despertador.assert_called_once()

    def test_erro_na_passada_nao_sobe_e_a_proxima_acontece(self):
        self.passada()
        with mock.patch.object(rh, "enviar_pendentes", side_effect=RuntimeError("banco fora")), \
                self.assertLogs("pdv.relatorio_horario", level="ERROR"):
            rh._olhar()
        self.assertFalse(rh._trava.locked())
        self.assertEqual((rh._proxima_olhada, rh._obrigatoria), (5000.0 + rh.OLHAR_CADA_SEG, 5000.0 + rh.OLHAR_CADA_SEG))


@unittest.skipIf(pdf_relatorio is None, "Dependências da nuvem ausentes")
class TestePdf(unittest.TestCase):
    def conferir_estrutura(self, pdf: bytes) -> int:
        """Cada posição da tabela aponta para o começo do objeto de mesmo número. Devolve quantas folhas há."""
        inicio = int(re.search(rb"startxref\n(\d+)\n%%EOF\n$", pdf).group(1))
        self.assertTrue(pdf[inicio:].startswith(b"xref\n"))
        posicoes = [int(p) for p in re.findall(rb"(\d{10}) 00000 n ", pdf[inicio:])]
        for numero, posicao in enumerate(posicoes, start=1):
            self.assertTrue(pdf[posicao:].startswith(f"{numero} 0 obj\n".encode()), numero)
        return len(re.findall(rb"/Type /Page ", pdf))

    def test_uma_folha_com_titulo_secao_acento_e_caracteres_especiais(self):
        pdf = pdf_relatorio.gerar([("titulo", "Adega São João (matriz)"), ("subtitulo", "Período: 20h às 8h"),
                                   ("secao", "1. RESUMO"), ("", "Preço \\ custo — 50% · R$ 1.234,56"), ("regua", ""),
                                   ("cinza", "detalhe"), ("negrito", "Total")], "rodapé da loja", "Vendas da noite")
        self.assertEqual(self.conferir_estrutura(pdf), 1)
        escrito = texto_do_pdf(pdf)
        for trecho in ("/F2 14 Tf", "(Adega São João \\(matriz\\)) Tj", "(Período: 20h às 8h) Tj", "/F2 10 Tf",
                       "(Preço \\\\ custo — 50% · R$ 1.234,56) Tj", "0.38 g BT /F1 9 Tf", "(Página 1 de 1) Tj",
                       "(rodapé da loja) Tj"):
            self.assertIn(trecho, escrito)
        self.assertIn(b"/BaseFont /Courier-Bold /Encoding /WinAnsiEncoding", pdf)
        self.assertIn(b"/Title <FEFF00560065006E006400610073", pdf)          # "Vendas", em UTF-16

    def test_quebra_de_folha_repete_a_secao_e_o_cabecalho_e_nao_parte_um_bloco(self):
        linhas = [("secao", "6. VENDA POR VENDA"), ("cabecalho", "Hora   Cupom   Total")]
        for n in range(40):
            linhas += [("junto", "3"), ("", f"venda {n}"), ("cinza", f"item A da venda {n}"), ("cinza", f"item B da venda {n}")]
        pdf = pdf_relatorio.gerar(linhas, "loja")
        self.assertEqual(self.conferir_estrutura(pdf), 2)
        folhas = [zlib.decompress(f).decode("cp1252") for f in re.findall(rb"stream\n(.*?)\nendstream", pdf, re.S)]
        ultima_da_primeira = max(int(n) for n in re.findall(r"\(venda (\d+)\)", folhas[0]))
        self.assertIn(f"(item B da venda {ultima_da_primeira}) Tj", folhas[0])          # a venda coube inteira
        self.assertIn("(6. VENDA POR VENDA \\(continuação\\)) Tj", folhas[1])
        self.assertIn("(Hora   Cupom   Total) Tj", folhas[1])
        self.assertIn(f"(venda {ultima_da_primeira + 1}) Tj", folhas[1])
        self.assertIn("(Página 2 de 2) Tj", folhas[1])

    def test_secao_nao_comeca_no_pe_da_folha_e_linha_comprida_e_cortada(self):
        linhas = [("", f"linha {n}") for n in range(pdf_relatorio.LINHAS_POR_PAGINA - 2)]
        linhas += [("secao", "SEÇÃO NOVA"), ("", "x" * 200)]
        pdf = pdf_relatorio.gerar(linhas)
        folhas = [zlib.decompress(f).decode("cp1252") for f in re.findall(rb"stream\n(.*?)\nendstream", pdf, re.S)]
        self.assertEqual(len(folhas), 2)
        self.assertNotIn("SEÇÃO NOVA", folhas[0])
        self.assertIn("(SEÇÃO NOVA) Tj", folhas[1])
        self.assertNotIn("continuação", folhas[1])
        self.assertIn("(" + "x" * pdf_relatorio.COLUNAS + ") Tj", folhas[1])

    def test_relatorio_vazio_ainda_e_um_pdf_valido(self):
        self.assertEqual(self.conferir_estrutura(pdf_relatorio.gerar([])), 1)


if __name__ == "__main__":
    unittest.main()
