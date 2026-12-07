"""A folha do fechamento de caixa que o caixa manda para a nuvem (`src/sync/folhas_fechamento.py`): a mesma da impressora,
uma vez só, mesmo que a internet tenha caído na hora de fechar, mais as que a nuvem pede. E, de ponta a ponta com a nuvem
de verdade, o e-mail do fechamento com essa folha e o motivo que o operador escreveu."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import json
import unittest
from datetime import datetime
from unittest import mock

from src.controllers.impressao_controller import ImpressaoController
from src.sync import folhas_fechamento as folhas, painel_envio
from tests.test_painel_dono import BaseNuvem, BasePainel, TestClient, nuvem

try:
    from backend import fechamentos
except (ImportError, RuntimeError):
    fechamentos = None


def sem_hora_da_impressao(folha: str) -> list[str]:
    """A folha sem as três linhas finais ("Impresso em ..." entre duas réguas): a cópia refeita depois traz a hora em que
    foi refeita, e o resto tem de ser igual."""
    linhas = folha.split("\n")
    assert linhas[-2].strip().startswith("Impresso em"), linhas[-3:]
    return linhas[:-3]


class TesteFolhasNoCaixa(BasePainel):
    def fechar(self, a_menos=0, motivo=""):
        """Uma venda e o fechamento do turno aberto; devolve o id do turno que fechou."""
        self.venda_fechada((self.skol, 1))
        esperado = self.turnos.resumo(self.turno)["esperado"]
        self.turnos.fechar(self.turno, self.adm, esperado - a_menos, justificativa=motivo)
        return self.turno

    def test_retrato_diz_que_manda_a_folha_e_de_qual_caixa_e_cada_fechamento(self):
        self.fechar(a_menos=500, motivo="troco errado")
        foto = painel_envio.retrato(self.banco)
        self.assertIs(foto["manda_folha"], True)
        fechamento, = foto["fechamentos"]
        self.assertEqual((fechamento["terminal"], fechamento["justificativa"], fechamento["resultado_cent"]),
                         (1, "troco errado", -500))
        self.assertEqual([f["tipo"] for f in fechamento["formas"]][0], "Dinheiro")

    def test_folha_do_turno_fechado_e_a_da_impressora_e_vai_uma_vez_so(self):
        folhas.para_envio(self.banco)                        # o recurso começa a valer agora (sem turno fechado ainda)
        self.avancar(minutes=5)
        turno = self.fechar(a_menos=500, motivo="troco errado")
        enviar, = folhas.para_envio(self.banco)
        impressa = ImpressaoController(self.banco).fechamento(self.turnos.resumo(turno))
        self.assertEqual(enviar["folha"], impressa)
        self.assertEqual((enviar["turno_numero"], enviar["fechado_em"]),
                         (1, self.banco.valor("SELECT fechado_em FROM turnos WHERE id = ?", (turno,))[:19]))
        for trecho in ("FECHAMENTO DE TURNO", "ESPERADO NA GAVETA", "DECLARADO PELO CAIXA", "FALTOU R$ 5,00",
                       "Caixa responsável"):
            self.assertIn(trecho, enviar["folha"])
        self.assertEqual(len(folhas.para_envio(self.banco)), 1)   # sem a confirmação do envio, continua na fila
        folhas.confirmar(self.banco, [enviar], {"recebidas": 0})
        self.assertEqual(folhas.para_envio(self.banco), [])

    def test_turno_fechado_antes_do_recurso_existir_so_vai_quando_a_nuvem_pede(self):
        turno = self.fechar()
        fechado_em = self.banco.valor("SELECT fechado_em FROM turnos WHERE id = ?", (turno,))[:19]
        self.avancar(hours=2)
        self.assertEqual(folhas.para_envio(self.banco), [])   # primeira vez: só vale a última meia hora
        pedido = {"fechamentos_folhas": [{"turno_numero": 1, "fechado_em": fechado_em},
                                         {"turno_numero": 7, "fechado_em": "2026-09-01 03:00:00"}]}
        folhas.confirmar(self.banco, [], pedido)
        atendidas = folhas.para_envio(self.banco)
        self.assertEqual([(f["turno_numero"], bool(f["folha"])) for f in atendidas], [(1, True), (7, False)])
        self.assertIn("FECHAMENTO DE TURNO", atendidas[0]["folha"])
        folhas.confirmar(self.banco, atendidas, {})           # a nuvem não pediu mais nada
        self.assertEqual(folhas.para_envio(self.banco), [])
        self.assertEqual(self.banco.cfg(folhas.CHAVE_PEDIDAS), "")

    def test_lista_estranha_na_configuracao_ou_na_resposta_nao_quebra(self):
        self.banco.cfg_set(folhas.CHAVE_PEDIDAS, "{isto não é json")
        self.banco.cfg_set(folhas.CHAVE_ENTREGUES, json.dumps({"a": 1}))
        self.assertEqual(folhas.para_envio(self.banco), [])
        folhas.confirmar(self.banco, [], {"fechamentos_folhas": ["x", {"turno_numero": "abc", "fechado_em": "1"}, None]})
        folhas.confirmar(self.banco, [], None)
        self.assertEqual(folhas.para_envio(self.banco), [])

    def test_turno_aberto_nao_tem_folha_e_erro_ao_montar_devolve_vazio(self):
        self.assertEqual(folhas.texto(self.banco, self.turno), "")
        turno = self.fechar()
        with mock.patch.object(ImpressaoController, "fechamento", side_effect=RuntimeError("impressora estranha")), \
                self.assertLogs("pdv.painel", level="ERROR"):
            self.assertEqual(folhas.texto(self.banco, turno), "")

    def test_chaves_do_recurso_nao_invalidam_o_retrato(self):
        """Guardar o que foi entregue não pode fazer o caixa mandar o retrato de novo (seria um envio sem fim)."""
        revisao = self.banco.valor("SELECT revisao FROM painel_revisao WHERE id = 1")
        folhas.para_envio(self.banco)
        folhas.confirmar(self.banco, [{"turno_numero": 1, "fechado_em": "2026-10-03 21:00:00"}],
                         {"fechamentos_folhas": [{"turno_numero": 2, "fechado_em": "2026-10-02 21:00:00"}]})
        self.assertEqual(self.banco.valor("SELECT revisao FROM painel_revisao WHERE id = 1"), revisao)


@unittest.skipIf(TestClient is None or fechamentos is None, "Dependências da nuvem ausentes")
class TesteDoCaixaAteOEmail(BaseNuvem):
    def setUp(self):
        super().setUp()
        self.emails, self.corpos = [], []
        for alvo in (mock.patch.object(fechamentos, "_agora", return_value=datetime(2026, 10, 3, 21, 5)),
                     mock.patch.object(fechamentos, "_enviar", side_effect=lambda *a: self.emails.append(a)),
                     mock.patch.object(fechamentos, "_agendar")):
            alvo.start()
            self.addCleanup(alvo.stop)
        self.addCleanup(self.esvaziar)
        sessao = self.entrar()
        r = self.http.post("/v1/painel/fechamentos/aviso", json={"ativo": True, "emails": "dono@exemplo.com"},
                           headers=sessao)
        self.assertEqual(r.status_code, 200, r.text)
        self.sessao = sessao

    @staticmethod
    def esvaziar():
        with nuvem.SessionLocal() as db:
            db.query(fechamentos.PainelFechamento).delete()
            db.query(fechamentos.FechamentoAviso).delete()
            db.commit()

    def subir_anotando(self):
        """O envio de verdade do caixa, guardando o corpo de cada pedido para conferir o que foi na rede."""
        http = self.http
        corpos = self.corpos

        class Cliente:
            def post(self, url, json=None, headers=None, timeout=None):
                corpos.append(json)
                return http.post(url, json=json, headers=headers)
        return painel_envio.enviar(self.banco, Cliente())

    def fechar_com_falta(self):
        self.venda_fechada((self.skol, 2))
        self.venda_fechada((self.agua, 1), forma="Pix")
        esperado = self.turnos.resumo(self.turno)["esperado"]
        self.turnos.fechar(self.turno, self.adm, esperado - 500, justificativa="troco errado")
        return ImpressaoController(self.banco).fechamento(self.turnos.resumo(self.turno))

    def linha(self):
        with nuvem.SessionLocal() as db:
            l = db.query(fechamentos.PainelFechamento).one()
            return l.email_situacao, l.fita, json.loads(l.dados), l.caixa

    def test_fechou_o_turno_e_o_email_sai_com_a_folha_da_impressora_e_o_motivo(self):
        folhas.para_envio(self.banco)                        # o caixa já estava atualizado antes de fechar
        self.avancar(minutes=3)
        impressa = self.fechar_com_falta()
        self.subir_anotando()
        (destino, assunto, texto, corpo_html, anexos), = self.emails
        self.assertEqual(destino, "dono@exemplo.com")
        self.assertIn("FALTOU R$ 5,00", assunto)
        self.assertIn("Folha do fechamento, como saiu na impressora do caixa:", texto)
        self.assertNotIn("Folha montada pela nuvem", texto)
        self.assertIn(impressa, texto)                       # a folha inteira, linha por linha
        for trecho in ("1) VENDAS", "2 venda(s) fechada(s)", "3) PRODUTOS VENDIDOS (2)",
                       "Motivo que o operador escreveu para a diferença: troco errado"):
            self.assertIn(trecho, texto)
        self.assertTrue(anexos[0][1].startswith(b"%PDF"))
        situacao, fita, dados, caixa = self.linha()
        self.assertEqual((situacao, fita, dados["terminal"], dados["terminal_certo"], dados["justificativa"]),
                         ("enviado", impressa, 1, True, "troco errado"))
        self.assertEqual(self.corpos[0]["fechamentos"][0]["folha"], impressa)
        # Os envios seguintes não levam a folha de novo nem repetem o e-mail.
        self.venda_na_proxima_noite()
        self.subir_anotando()
        self.assertNotIn("fechamentos", self.corpos[-1])
        self.assertEqual(len(self.emails), 1)

    def venda_na_proxima_noite(self):
        self.turno = self.turnos.abrir(self.adm, 2, 5000)
        self.venda_fechada((self.skol, 1))

    def test_internet_caiu_no_fechamento_e_a_folha_vai_no_primeiro_envio_que_der_certo(self):
        folhas.para_envio(self.banco)
        self.avancar(minutes=3)
        impressa = self.fechar_com_falta()

        class SemInternet:
            def post(self, *a, **kw):
                raise OSError("sem rede")
        with self.assertRaises(OSError):
            painel_envio.enviar(self.banco, SemInternet())
        self.avancar(hours=3)                                 # a internet volta de madrugada
        self.subir_anotando()
        self.assertEqual(sem_hora_da_impressao(self.linha()[1]), sem_hora_da_impressao(impressa))
        self.assertIn("Impresso em 04/10/2026 00:03", self.linha()[1])
        self.assertEqual(len(self.emails), 1)
        self.assertIn("como saiu na impressora do caixa", self.emails[0][2])

    def test_nuvem_pede_a_folha_de_fechamento_antigo_e_o_caixa_manda_no_envio_seguinte(self):
        """Loja que acabou de atualizar: os fechamentos de antes não têm folha na nuvem, e ela pede."""
        impressa = self.fechar_com_falta()
        self.avancar(hours=2)
        self.subir_anotando()                                 # primeira vez depois da atualização: nada vai sem pedir
        self.assertNotIn("fechamentos", self.corpos[0])
        self.assertEqual(self.linha()[:2], ("esperando", None))
        self.assertEqual(self.emails, [])
        self.venda_na_proxima_noite()                         # o retrato muda e o próximo envio leva a folha pedida
        self.subir_anotando()
        self.assertEqual([f["turno_numero"] for f in self.corpos[-1]["fechamentos"]], [1])
        situacao, fita = self.linha()[:2]
        self.assertEqual((situacao, sem_hora_da_impressao(fita)), ("enviado", sem_hora_da_impressao(impressa)))
        self.assertIn(fita, self.emails[0][2])
        self.subir_anotando()
        self.assertEqual(len(self.emails), 1)

    def test_painel_do_dono_mostra_a_folha_do_caixa(self):
        folhas.para_envio(self.banco)
        self.avancar(minutes=3)
        impressa = self.fechar_com_falta()
        self.subir_anotando()
        item, = self.http.get("/v1/painel/fechamentos", headers=self.sessao).json()["fechamentos"]
        self.assertIs(item["tem_folha"], True)
        visto = self.http.get(f"/v1/painel/fechamentos/{item['id']}", headers=self.sessao).json()
        self.assertIn(impressa, visto["texto"])


if __name__ == "__main__":
    unittest.main()
