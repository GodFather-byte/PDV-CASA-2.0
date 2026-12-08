"""Fechamento por horário (Configurações > Caixa > Horários de fechamento do caixa): o turno tem de ser trocado nos
horários combinados (as adegas E&A: 08:00 e 20:00). Passou do horário, o caixa avisa; passou da tolerância, não lança
venda nova até a troca do turno. Regra no TurnoController e no CaixaController; a tela está em test_qt_fechamento_horario."""
import unittest
from datetime import datetime

from src.controllers import turno_controller as tc
from src.controllers.config_controller import ConfigController
from src.core.erros import ErroNegocio, ErroValidacao
from tests.test_caixa import BaseCaixa


class TesteHorarios(unittest.TestCase):
    def test_le_os_horarios_do_jeito_que_o_dono_digita(self):
        for texto, esperado in {
                "08:00, 20:00": [(8, 0), (20, 0)], "20:00,08:00": [(8, 0), (20, 0)], "8 e 20": [(8, 0), (20, 0)],
                "8h e 20h": [(8, 0), (20, 0)], "8 h; 20 h": [(8, 0), (20, 0)], "08:00 20:00": [(8, 0), (20, 0)],
                "6h30": [(6, 30)], "8 : 30": [(8, 30)], "8, 8:00, 08h": [(8, 0)], "": [], None: [], " , ": []}.items():
            with self.subTest(texto=texto):
                self.assertEqual(tc.horarios_de_fechamento(texto), esperado)

    def test_horario_digitado_errado_e_recusado_em_vez_de_virar_sem_horario(self):
        for texto in ("25:00", "8:75", "oito", "8-20", "08:00, vinte", "às 8"):
            with self.subTest(texto=texto), self.assertRaises(ErroNegocio):
                tc.horarios_de_fechamento(texto)

    def test_primeiro_horario_em_que_o_turno_tem_de_ser_trocado(self):
        horarios = [(8, 0), (20, 0)]
        for abertura, esperado in {
                "2026-12-07 08:05:00": "2026-12-07 20:00:00",          # o turno do dia
                "2026-12-07 20:10:00": "2026-12-08 08:00:00",          # o da noite, aberto depois da troca
                "2026-12-07 19:40:00": "2026-12-08 08:00:00",          # o da noite, aberto 20 min antes: já é o da noite
                "2026-12-07 18:00:00": "2026-12-08 08:00:00",          # duas horas antes ainda é antecedência
                "2026-12-07 17:59:00": "2026-12-07 20:00:00",          # mais que isso é turno do dia: fecha às 20h
                "2026-12-07 03:00:00": "2026-12-07 08:00:00",          # aberto de madrugada: fecha às 8h
                "2026-12-06 08:24:33": "2026-12-06 20:00:00",          # aberto há dias: venceu no primeiro horário
                "2026-12-31 20:30:00": "2027-01-01 08:00:00"}.items():
            with self.subTest(abertura=abertura):
                self.assertEqual(tc.primeiro_fechamento(datetime.fromisoformat(abertura), horarios),
                                 datetime.fromisoformat(esperado))
        self.assertEqual(tc.primeiro_fechamento(datetime(2026, 12, 7, 7, 0), [(8, 0)]), datetime(2026, 12, 8, 8, 0))
        self.assertEqual(tc.primeiro_fechamento(datetime(2026, 12, 7, 5, 59), [(8, 0)]), datetime(2026, 12, 7, 8, 0))


class TesteFechamentoPorHorario(BaseCaixa):
    """A base abre o turno em 03/10/2026 às 21:00 (relógio do teste)."""

    def setUp(self):
        super().setUp()
        self.banco.cfg_set("fechamento_horarios", "08:00, 20:00")

    def as_(self, dia, hora, minuto=0):
        self._hora["t"] = datetime(2026, 10, dia, hora, minuto)

    def venda_fechada(self, *itens):
        venda = self.caixa.abrir_balcao()
        for produto, quantidade in itens:
            self.caixa.adicionar_item(venda, produto, quantidade)
        self.pagar(venda, "Dinheiro", self.caixa.obter(venda)["total_cent"])
        return self.caixa.fechar(venda)

    def test_sem_horario_configurado_nada_muda(self):
        self.banco.cfg_set("fechamento_horarios", "")
        self.as_(9, 12)                                                 # turno aberto há seis dias
        self.assertIsNone(self.turnos.fechamento_do_horario())
        self.venda_fechada((self.skol, 1))

    def test_dentro_do_periodo_nao_ha_aviso(self):
        self.as_(4, 7, 59)
        self.assertIsNone(self.turnos.fechamento_do_horario())
        self.venda_fechada((self.skol, 1))

    def test_passou_do_horario_avisa_e_na_tolerancia_ainda_vende(self):
        self.as_(4, 8, 0)
        situacao = self.turnos.fechamento_do_horario()
        self.assertEqual((situacao["horario"], situacao["travado"], situacao["turno_id"]), ("08:00", False, self.turno))
        self.assertEqual((situacao["devido"], situacao["limite"]),
                         (datetime(2026, 10, 4, 8, 0), datetime(2026, 10, 4, 8, 30)))
        self.assertEqual(situacao["mensagem"], "Passou das 08:00: hora de trocar o turno. Às 08:30 o caixa para de lançar "
                                               "venda nova até a troca.")
        self.as_(4, 8, 29)
        self.venda_fechada((self.skol, 1))                              # dentro da tolerância: vende

    def test_passou_da_tolerancia_nao_comeca_venda_nova_ate_trocar_o_turno(self):
        self.as_(4, 8, 30)
        situacao = self.turnos.fechamento_do_horario()
        self.assertTrue(situacao["travado"])
        self.assertEqual(situacao["mensagem"], "Passou das 08:00 e o turno aberto em 03/10 às 21:00 não foi trocado. O caixa "
                         "só volta a vender depois da troca de turno: conte a gaveta, feche e abra o turno seguinte.")
        venda = self.caixa.abrir_balcao()
        with self.assertRaises(ErroNegocio) as recusa:
            self.caixa.adicionar_item(venda, self.skol, 1)
        self.assertEqual(str(recusa.exception), situacao["mensagem"])
        self.assertEqual(self.caixa.itens(venda), [])
        # Trocou o turno: volta a vender, e o turno novo só vence às 20h.
        self.turnos.fechar(self.turno, self.adm, self.turnos.resumo(self.turno)["esperado"])
        self.assertIsNone(self.turnos.fechamento_do_horario())           # sem turno aberto não há o que avisar
        self.turnos.abrir(self.adm, self.turnos.numero_sugerido(), 10000)
        self.assertIsNone(self.turnos.fechamento_do_horario())
        self.venda_fechada((self.skol, 1))
        self.as_(4, 19, 59)
        self.assertIsNone(self.turnos.fechamento_do_horario())
        self.as_(4, 20, 0)
        self.assertEqual(self.turnos.fechamento_do_horario()["horario"], "20:00")

    def test_a_venda_que_ja_esta_no_caixa_termina_e_recebe(self):
        self.as_(4, 8, 25)
        venda = self.caixa.abrir_balcao()
        self.caixa.adicionar_item(venda, self.skol, 1)
        self.as_(4, 8, 31)                                              # a tolerância acabou com o cliente no caixa
        self.caixa.adicionar_item(venda, self.agua, 2)                   # mais um item da mesma venda: entra
        self.pagar(venda, "Dinheiro", self.caixa.obter(venda)["total_cent"])
        self.assertEqual(self.caixa.fechar(venda)["status"], "fechada")
        with self.assertRaises(ErroNegocio):                             # a próxima já não começa
            self.caixa.adicionar_item(self.caixa.abrir_balcao(), self.skol, 1)

    def test_mesa_e_comanda_nao_recebem_lancamento_ate_a_troca_mas_a_conta_fecha(self):
        self.banco.cfg_set("usar_mesas", "S")
        mesa = self.vender((self.skol, 1), mesa=5)                       # aberta e com consumo antes do horário
        self.as_(4, 8, 31)
        with self.assertRaises(ErroNegocio):
            self.caixa.adicionar_item(mesa, self.agua, 1)                # consumo novo só depois da troca do turno
        self.assertEqual(len(self.caixa.itens(mesa)), 1)
        self.pagar(mesa, "Dinheiro", self.caixa.obter(mesa)["total_cent"])
        self.assertEqual(self.caixa.fechar(mesa)["status"], "fechada")   # o cliente paga e vai embora

    def test_turno_aberto_ha_dias_diz_de_quando_e_o_horario(self):
        self.as_(6, 12)
        situacao = self.turnos.fechamento_do_horario()
        self.assertTrue(situacao["travado"])
        self.assertEqual(situacao["devido"], datetime(2026, 10, 4, 8, 0))
        self.assertIn("Passou das 08:00 de 04/10 e o turno aberto em 03/10 às 21:00 não foi trocado.", situacao["mensagem"])

    def test_tolerancia_configuravel_e_trava_desligada_so_avisa(self):
        self.banco.cfg_set("fechamento_tolerancia_min", "0")
        self.as_(4, 8, 0)
        self.assertTrue(self.turnos.fechamento_do_horario()["travado"])   # sem tolerância: trava na hora
        self.banco.cfg_set("fechamento_tolerancia_min", "90")
        self.as_(4, 9, 29)
        self.assertFalse(self.turnos.fechamento_do_horario()["travado"])
        self.as_(4, 9, 30)
        self.assertTrue(self.turnos.fechamento_do_horario()["travado"])
        self.banco.cfg_set("fechamento_travar", "N")
        situacao = self.turnos.fechamento_do_horario()
        self.assertEqual((situacao["travado"], situacao["mensagem"]), (False, "Passou das 08:00: hora de trocar o turno."))
        self.venda_fechada((self.skol, 1))                              # só avisa: a venda segue

    def test_texto_estragado_na_configuracao_nao_trava_o_caixa(self):
        self.banco.cfg_set("fechamento_horarios", "oito e vinte")        # gravado por fora da tela de configurações
        self.as_(6, 12)
        self.assertIsNone(self.turnos.fechamento_do_horario())
        self.venda_fechada((self.skol, 1))

    def test_configuracoes_validam_e_arrumam_os_horarios(self):
        config = ConfigController(self.banco)
        config.salvar_config({"fechamento_horarios": "20h e 8", "fechamento_tolerancia_min": "45", "fechamento_travar": "S"})
        self.assertEqual(self.banco.cfg("fechamento_horarios"), "08:00, 20:00")
        self.assertEqual(self.banco.cfg("fechamento_tolerancia_min"), "45")
        config.salvar_config({"fechamento_horarios": ""})
        self.assertEqual(self.banco.cfg("fechamento_horarios"), "")
        for valores in ({"fechamento_horarios": "8 da manhã"}, {"fechamento_horarios": "25:00"},
                        {"fechamento_tolerancia_min": "721"}):
            with self.subTest(valores=valores), self.assertRaises(ErroValidacao):
                config.salvar_config(valores)
        self.assertEqual(self.banco.cfg("fechamento_horarios"), "")

    def test_horarios_ligados_agora_valem_daqui_para_a_frente(self):
        """A loja liga os horários com um turno aberto há dias: o caixa não trava na hora, no meio do movimento. Esse
        turno é cobrado no próximo horário combinado."""
        self.banco.cfg_set("fechamento_horarios", "")
        self.as_(6, 14)                                                 # turno aberto desde 03/10
        ConfigController(self.banco).salvar_config({"fechamento_horarios": "08:00, 20:00"})
        self.assertEqual(self.banco.cfg("fechamento_desde"), "2026-10-06 14:00:00")
        self.assertIsNone(self.turnos.fechamento_do_horario())
        self.venda_fechada((self.skol, 1))
        self.as_(6, 20, 0)
        situacao = self.turnos.fechamento_do_horario()
        self.assertEqual((situacao["horario"], situacao["travado"]), ("20:00", False))
        self.as_(6, 20, 30)
        self.assertTrue(self.turnos.fechamento_do_horario()["travado"])
        # Salvar de novo os mesmos horários (a tela de configurações grava tudo) não dá outro prazo.
        ConfigController(self.banco).salvar_config({"fechamento_horarios": "8h e 20h"})
        self.assertEqual(self.banco.cfg("fechamento_desde"), "2026-10-06 14:00:00")
        self.assertTrue(self.turnos.fechamento_do_horario()["travado"])

    def test_horarios_ligados_a_menos_de_duas_horas_de_um_horario_comecam_no_seguinte(self):
        self.banco.cfg_set("fechamento_horarios", "")
        self.as_(6, 19, 0)
        ConfigController(self.banco).salvar_config({"fechamento_horarios": "08:00, 20:00"})
        self.as_(6, 23, 0)
        self.assertIsNone(self.turnos.fechamento_do_horario())           # as 20h de hoje não contam
        self.as_(7, 8, 0)
        self.assertEqual(self.turnos.fechamento_do_horario()["horario"], "08:00")

    def test_de_fabrica_vem_desligado_com_trinta_minutos_e_trava(self):
        from src.database.sementes import CONFIG_PADRAO
        self.assertEqual((CONFIG_PADRAO["fechamento_horarios"], CONFIG_PADRAO["fechamento_tolerancia_min"],
                          CONFIG_PADRAO["fechamento_travar"]), ("", "30", "S"))

    def test_a_retaguarda_da_nuvem_pode_ligar_os_horarios_na_loja(self):
        """É por aqui que o fornecedor liga o fechamento por horário numa loja, sem ir até ela."""
        from src.controllers.retaguarda_controller import RetaguardaController
        retaguarda = RetaguardaController(self.banco)
        permitidas = {c[0] for c in retaguarda._config_publica()}
        self.assertLessEqual({"fechamento_horarios", "fechamento_tolerancia_min", "fechamento_travar"}, permitidas)
        retaguarda._salvar_config({"valores": {"fechamento_horarios": "08:00, 20:00", "fechamento_tolerancia_min": 30}})
        self.assertEqual((self.banco.cfg("fechamento_horarios"), self.banco.cfg("fechamento_tolerancia_min")),
                         ("08:00, 20:00", "30"))


if __name__ == "__main__":
    unittest.main()
