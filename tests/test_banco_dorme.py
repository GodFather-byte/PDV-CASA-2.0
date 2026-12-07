"""O Neon dorme: varredura de alertas e porteiro só usam o banco de carona (quando ele já está acordado)."""
from __future__ import annotations

import time
import unittest
from unittest import mock

from src.core import seguranca

try:
    from tests.test_nuvem import ADMIN, TestClient, cabecalho, nuvem, preparar_lojas
    from backend import alertas_fornecedor as alertas
    from backend import database
    from backend import porteiro
    from backend.memoria_nuvem import memoria
    from backend.porteiro import PorteiroRetrato, retratos, sessoes
except (ImportError, RuntimeError):
    TestClient = None

PIN = "2468"
_horario_parado = None


def setUpModule():
    """O relatório de horário confere as lojas em outra linha de execução, de carona no banco acordado: aqui ele usaria
    o banco num momento qualquer e os testes abaixo veriam o banco acordado sem ter sido eles."""
    global _horario_parado
    if TestClient is not None:
        _horario_parado = mock.patch("backend.main._relatorio_horario.disparar_em_segundo_plano", return_value=False)
        _horario_parado.start()


def tearDownModule():
    if _horario_parado is not None:
        _horario_parado.stop()


def _corpo(numeros, terminal="caixa1", momento="2026-12-01 22:00:00", pin_hash=None, url="http://10.0.0.8:8765/porteiro"):
    posicoes = [{
        "situacao": "devendo", "titulo": "DEVENDO", "motivo": "aberta", "detalhe": "", "cabecalho": f"Comanda {n}",
        "nome": f"Comanda {n}", "apelido": "", "comanda": True, "numero": n, "rotulo": str(n), "devido_cent": 500,
        "total_cent": 500, "pago_cent": 0, "valor_txt": "R$ 5,00", "itens": [], "cupom": None} for n in numeros]
    return {"momento": momento, "pin_hash": pin_hash or seguranca.gerar_hash(PIN), "terminal_id": terminal,
            "url_lan": url, "posicao_padrao": "comanda", "posicoes": posicoes}


def _sem_tarefas_do_dia():
    """Relatório diário e contador rodam em thread e usariam o banco: fora deste teste."""
    return (mock.patch("backend.main._relatorio_diario.disparar_em_segundo_plano"),
            mock.patch("backend.main._contador.disparar_em_segundo_plano"))


@unittest.skipIf(TestClient is None, "fastapi/httpx não instalados")
class TesteCaronaDoBanco(unittest.TestCase):
    def setUp(self):
        database.esquecer_uso()

    def test_uso_do_banco_fica_marcado_em_memoria(self):
        self.assertFalse(database.banco_acordado())
        with database.engine.connect() as con:
            con.exec_driver_sql("SELECT 1")
        self.assertTrue(database.banco_acordado(60))
        with mock.patch("backend.database.time.monotonic", return_value=time.monotonic() + 120):
            self.assertFalse(database.banco_acordado(60))


@unittest.skipIf(TestClient is None, "fastapi/httpx não instalados")
class TesteVarreduraDeCarona(unittest.TestCase):
    def setUp(self):
        database.esquecer_uso()
        memoria.zerar()
        alertas._proxima = 0.0
        alertas._ultima_varredura = 0.0

    def test_sem_banco_acordado_e_sem_loja_calada_nao_varre(self):
        self.assertFalse(alertas.deve_varrer())
        with mock.patch.dict("os.environ", {"PDV_CENTRAL_EMAIL": "fornecedor@exemplo.com"}), \
                mock.patch("threading.Thread") as thread:
            self.assertFalse(alertas.disparar_em_segundo_plano())
        thread.assert_not_called()

    def test_de_carona_varre_e_respeita_os_10_minutos(self):
        with database.engine.connect() as con:
            con.exec_driver_sql("SELECT 1")
        self.assertTrue(alertas.deve_varrer())
        with mock.patch.dict("os.environ", {"PDV_CENTRAL_EMAIL": "fornecedor@exemplo.com"}), \
                mock.patch("threading.Thread") as thread:
            self.assertTrue(alertas.disparar_em_segundo_plano())
            alertas._trava.release()                    # a thread falsa não roda o finally que solta a trava
            self.assertFalse(alertas.disparar_em_segundo_plano())
        self.assertEqual(thread.call_count, 1)

    def test_vigia_varre_uma_vez_quando_a_loja_cala(self):
        agora = time.monotonic()
        memoria.lembrar_token("token-x", "LOJA-1")
        memoria.consultar_loja("token-x")              # o caixa sondou agora
        self.assertFalse(alertas.deve_varrer(agora + 30 * 60))
        self.assertTrue(alertas.deve_varrer(agora + 61 * 60))
        alertas._ultima_varredura = agora + 61 * 60    # varreu depois que a loja calou
        alertas._proxima = 0.0
        self.assertFalse(alertas.deve_varrer(agora + 90 * 60))

    def test_sondagem_fica_na_memoria_sem_banco(self):
        preparar_lojas()
        http = TestClient(nuvem.app)
        http.get("/v1/sync/pedido", headers=cabecalho())          # primeira vez olha o token no banco
        database.esquecer_uso()
        a, b = _sem_tarefas_do_dia()
        with a, b:
            self.assertTrue(http.get("/v1/sync/pedido", headers=cabecalho()).json()["conhecido"])
        self.assertFalse(database.banco_acordado(3600))
        self.assertIsNotNone(memoria.ultima_sondagem("LOJA-1"))


@unittest.skipIf(TestClient is None, "fastapi/httpx não instalados")
class TestePorteiroNaMemoria(unittest.TestCase):
    def setUp(self):
        sessoes.zerar()
        retratos.zerar()
        memoria.zerar()
        preparar_lojas()
        db = nuvem.SessionLocal()
        try:
            db.query(PorteiroRetrato).delete()
            db.commit()
        finally:
            db.close()
        porteiro._proxima_gravacao = 0.0
        self.http = TestClient(nuvem.app)
        self.pin_hash = seguranca.gerar_hash(PIN)

    def _no_banco(self):
        db = nuvem.SessionLocal()
        try:
            return {(l.terminal_id, l.dados.count('"numero"')) for l in db.query(PorteiroRetrato).all()}
        finally:
            db.close()

    def test_primeiro_retrato_vai_ao_banco_e_os_seguintes_ficam_na_memoria(self):
        self.assertEqual(self.http.post("/v1/porteiro/retrato", json=_corpo([7], pin_hash=self.pin_hash),
                                        headers=cabecalho()).status_code, 200)
        self.assertEqual(self._no_banco(), {("caixa1", 1)})
        entrar = self.http.post("/v1/porteiro/entrar", json={"chave": "LOJA-1", "pin": PIN})
        dono = {"Authorization": "Bearer " + entrar.json()["token"]}
        database.esquecer_uso()
        a, b = _sem_tarefas_do_dia()
        with a, b, mock.patch("threading.Thread") as thread:
            for n in range(2, 6):                       # o caixa manda a cada mudança
                r = self.http.post("/v1/porteiro/retrato", json=_corpo(list(range(1, n + 1)), pin_hash=self.pin_hash),
                                   headers=cabecalho())
                self.assertEqual(r.status_code, 200)
            lista = self.http.get("/v1/porteiro/abertas", headers=dono)   # o celular lê a cada minuto
            consulta = self.http.get("/v1/porteiro/consulta", params={"q": "5"}, headers=dono)
        self.assertEqual(len(lista.json()["comandas"]), 5)
        self.assertEqual(consulta.json()["situacao"], "devendo")
        self.assertFalse(database.banco_acordado(3600), "o porteiro acordou o banco")
        thread.assert_not_called()                      # nenhuma gravação de carona sem o banco acordado
        self.assertEqual(self._no_banco(), {("caixa1", 1)})

        db = nuvem.SessionLocal()                       # um envio de vendas acordou o banco: a carona leva o retrato
        try:
            self.assertEqual(porteiro.gravar_pendentes(db), 1)
        finally:
            db.close()
        self.assertEqual(self._no_banco(), {("caixa1", 5)})
        self.assertEqual(retratos.pendentes(), [])

    def test_pin_novo_vai_ao_banco_na_hora(self):
        self.http.post("/v1/porteiro/retrato", json=_corpo([7], pin_hash=self.pin_hash), headers=cabecalho())
        novo = seguranca.gerar_hash("1357")
        self.http.post("/v1/porteiro/retrato", json=_corpo([7, 8], pin_hash=novo), headers=cabecalho())
        db = nuvem.SessionLocal()
        try:
            self.assertEqual(db.query(PorteiroRetrato).one().pin_hash, novo)
        finally:
            db.close()
        self.assertEqual(retratos.pendentes(), [])

    def test_depois_de_reiniciar_le_o_que_o_banco_tem(self):
        self.http.post("/v1/porteiro/retrato", json=_corpo([7], pin_hash=self.pin_hash), headers=cabecalho())
        self.http.post("/v1/porteiro/retrato", json=_corpo([7, 9], terminal="caixa2", pin_hash=self.pin_hash),
                       headers=cabecalho())
        retratos.zerar()                                # deploy: a memória some
        sessoes.zerar()
        entrar = self.http.post("/v1/porteiro/entrar", json={"chave": "LOJA-1", "pin": PIN})
        self.assertEqual(entrar.status_code, 200)
        lista = self.http.get("/v1/porteiro/abertas", headers={"Authorization": "Bearer " + entrar.json()["token"]})
        self.assertEqual(sorted(c["numero"] for c in lista.json()["comandas"]), [7, 9])

    def test_gravacao_de_carona_so_com_banco_acordado(self):
        self.http.post("/v1/porteiro/retrato", json=_corpo([7], pin_hash=self.pin_hash), headers=cabecalho())
        database.esquecer_uso()
        a, b = _sem_tarefas_do_dia()
        with a, b:
            self.http.post("/v1/porteiro/retrato", json=_corpo([7, 8], pin_hash=self.pin_hash), headers=cabecalho())
        self.assertEqual(len(retratos.pendentes()), 1)
        porteiro._proxima_gravacao = 0.0
        self.assertFalse(porteiro.disparar_gravacao_de_carona())
        with database.engine.connect() as con:
            con.exec_driver_sql("SELECT 1")
        with mock.patch("threading.Thread") as thread:
            self.assertTrue(porteiro.disparar_gravacao_de_carona())
            porteiro._trava_gravacao.release()
            self.assertFalse(porteiro.disparar_gravacao_de_carona())   # no máximo a cada 2 minutos
        self.assertEqual(thread.call_count, 1)

    def test_retrato_exige_token_de_loja(self):
        self.assertEqual(self.http.post("/v1/porteiro/retrato", json=_corpo([7]), headers=ADMIN).status_code, 403)
        self.assertEqual(self.http.post("/v1/porteiro/retrato", json=_corpo([7]),
                                        headers={"Authorization": "Bearer outro"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
