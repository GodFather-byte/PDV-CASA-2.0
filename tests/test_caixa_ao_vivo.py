"""Caixa ao vivo: a parcial (Leitura X) tirada pela retaguarda, o recado para uma loja só e a pergunta de pedidos online
que não vai ao banco à toa."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import unittest
from unittest import mock

from src.controllers.retaguarda_controller import RetaguardaController
from src.sync import painel_envio, retaguarda
from tests.test_painel_dono import BasePainel, BaseNuvem, TestClient, cabecalho, nuvem, preparar_lojas
from tests.test_notas_dono import _Ponte

try:
    from backend import caixa_ao_vivo, pedido_online, recados
    from backend import retaguarda as nuvem_retaguarda
    from backend.memoria_nuvem import memoria
except (ImportError, RuntimeError):
    caixa_ao_vivo = None


class TesteParcialNoCaixa(BasePainel):
    def setUp(self):
        super().setUp()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.controle = RetaguardaController(self.banco)

    def test_folha_igual_a_leitura_x_e_nada_muda_no_caixa(self):
        self.venda_fechada((self.skol, 2))
        turno = self.banco.um("SELECT * FROM turnos WHERE status = 'aberto'")
        antes = tuple(turno), self.banco.valor("SELECT COUNT(*) FROM movimentos_caixa"), self.banco.cfg("ultimo_cupom_emitido")
        texto = self.controle.parcial()
        for trecho in ("PARCIAL DO TURNO (LEITURA X)", "ESPERADO NA GAVETA", "FORMAS DE PAGAMENTO"):
            self.assertIn(trecho, texto)
        self.assertNotIn("DECLARADO PELO CAIXA", texto)
        depois = (tuple(self.banco.um("SELECT * FROM turnos WHERE status = 'aberto'")),
                  self.banco.valor("SELECT COUNT(*) FROM movimentos_caixa"), self.banco.cfg("ultimo_cupom_emitido"))
        self.assertEqual(antes, depois)

    def test_sem_turno_aberto_recusa_dizendo_por_que(self):
        self.banco.executar("UPDATE turnos SET status = 'fechado', fechado_em = '2026-10-03 23:00:00'")
        r = self.controle.aplicar({"id": 5, "tipo": "caixa.parcial", "dados": {}, "resumo": "x", "autor": "dono"})
        self.assertEqual((r["situacao"], r["detalhe"]), ("recusado", "Não há turno aberto no caixa agora."))


@unittest.skipIf(TestClient is None or caixa_ao_vivo is None, "fastapi/httpx não instalados")
class TesteParcialPelaNuvem(BaseNuvem):
    def setUp(self):
        super().setUp()
        self.limpar()
        self.addCleanup(self.limpar)
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.dono = self.entrar()
        self.ponte = _Ponte(self.http)
        self.venda_fechada((self.skol, 1))

    @staticmethod
    def limpar():
        with nuvem.SessionLocal() as db:
            for modelo in (nuvem_retaguarda.RetaguardaEspelho, nuvem_retaguarda.RetaguardaComando, recados.Recado):
                db.query(modelo).delete()
            db.commit()

    def ler(self, caminho, sessao=None):
        return self.http.get("/v1/painel/retaguarda" + caminho, headers=sessao or self.dono)

    def pedir(self):
        return self.http.post("/v1/painel/retaguarda/comandos", headers=self.dono,
                              json={"tipo": "caixa.parcial", "dados": {"lixo": 1}, "resumo": "Parcial"})

    def preparar(self):
        self.subir()
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)

    def test_do_pedido_a_folha_e_ao_pdf(self):
        self.preparar()
        r = self.pedir()
        self.assertEqual(r.status_code, 200, r.text)
        ident = r.json()["comando"]["id"]
        self.assertEqual(self.pedir().json()["comando"]["id"], ident)              # toque repetido: o mesmo pedido
        self.assertEqual(self.ler(f"/caixa/parcial/{ident}").json()["situacao"], "pendente")
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)
        folha = self.ler(f"/caixa/parcial/{ident}").json()
        self.assertEqual(folha["situacao"], "aplicado", folha)
        self.assertIn("ESPERADO NA GAVETA", folha["texto"])
        pdf = self.ler(f"/caixa/parcial/{ident}/pdf")
        self.assertEqual((pdf.status_code, pdf.content[:4]), (200, b"%PDF"))
        self.assertIn("parcial-", pdf.headers["content-disposition"])
        self.assertNotIn("ESPERADO", self.ler("/comandos").text)                   # o histórico não carrega a folha
        caixa = self.ler("/caixa").json()
        self.assertEqual([p["id"] for p in caixa["parciais"]], [ident])
        self.assertTrue(caixa["caixas"][0]["aceita_parcial"])
        self.assertGreater(caixa["caixas"][0]["turno"]["recebido_cent"], 0)

    def test_outra_loja_nao_ve_a_parcial(self):
        self.preparar()
        ident = self.pedir().json()["comando"]["id"]
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)
        outra = self.entrar("ADEGA-2", "senha-forte-2")
        self.assertEqual(self.ler(f"/caixa/parcial/{ident}", outra).status_code, 404)
        self.assertEqual(self.ler(f"/caixa/parcial/{ident}/pdf", outra).status_code, 404)
        self.assertEqual(self.http.get(f"/v1/painel/retaguarda/caixa/parcial/{ident}").status_code, 401)

    def test_programa_antigo_e_pedido_vencido(self):
        with mock.patch.object(caixa_ao_vivo, "caixas", return_value=[{"aceita_parcial": False}]):
            retaguarda.sincronizar(self.banco, self.ponte, forcar=True)
            r = self.pedir()
        self.assertEqual(r.status_code, 409)
        self.assertIn(caixa_ao_vivo.VERSAO_MINIMA, r.json()["detail"])
        self.preparar()
        ident = self.pedir().json()["comando"]["id"]
        with nuvem.SessionLocal() as db:
            db.query(nuvem_retaguarda.RetaguardaComando).filter_by(id=ident).update({"criado_em": "2026-10-03 10:00:00"})
            db.commit()
        self.assertEqual(retaguarda.baixar_e_aplicar(self.banco, self.ponte), 0)    # o caixa ligou no dia seguinte
        self.assertEqual(self.ler(f"/caixa/parcial/{ident}").status_code, 404)

    def test_turno_fechado_no_meio_vira_recusa_com_motivo(self):
        self.preparar()
        ident = self.pedir().json()["comando"]["id"]
        with mock.patch.object(retaguarda, "empurrar_resultados", return_value=0):
            retaguarda.baixar_e_aplicar(self.banco, self.ponte)
        self.banco.executar("UPDATE turnos SET status = 'fechado', fechado_em = '2026-10-03 23:00:00'")
        retaguarda.empurrar_resultados(self.banco, self.ponte)
        folha = self.ler(f"/caixa/parcial/{ident}").json()
        self.assertEqual((folha["situacao"], folha["texto"]), ("recusado", ""))
        self.assertIn("turno aberto", folha["detalhe"])

    def test_recado_de_uma_loja_nao_aparece_na_outra(self):
        with nuvem.SessionLocal() as db:
            geral = recados.publicar(db, "Aviso geral", "info", 5)
            db.commit()
            proprio = recados.publicar(db, "Só para vocês", "info", 5, "ADEGA-1")
            db.commit()
            self.assertEqual(recados.vigente(db, "ADEGA-1").id, proprio.id)
            self.assertEqual(recados.vigente(db, "ADEGA-2").id, geral.id)           # o geral continua valendo
            self.assertEqual(recados.vigente(db).id, geral.id)
            self.assertEqual(recados.para_resposta(db, {"recado_id": 0}, "ADEGA-1")["recado"]["texto"], "Só para vocês")
        self.assertEqual(self.http.get("/v1/painel/recado", headers=self.dono).json()["recado"]["texto"], "Só para vocês")


@unittest.skipIf(TestClient is None or caixa_ao_vivo is None, "fastapi/httpx não instalados")
class TestePedidosSemBanco(unittest.TestCase):
    def setUp(self):
        preparar_lojas()
        self.http = TestClient(nuvem.app)
        self.limpar()
        self.addCleanup(self.limpar)
        edicao = mock.patch.object(pedido_online, "_edicao_cadastrada", return_value="willadega")
        edicao.start()
        self.addCleanup(edicao.stop)

    @staticmethod
    def limpar():
        pedido_online.sem_pedidos.zerar()
        memoria.zerar()
        with nuvem.SessionLocal() as db:
            db.query(pedido_online.PedidoOnline).delete()
            db.commit()

    def consultas(self):
        from sqlalchemy import event
        from backend.database import engine
        vistas = []
        ouvir = lambda *a: vistas.append(a[2])
        event.listen(engine, "before_cursor_execute", ouvir)
        try:
            r = self.http.get("/v1/pedidos-online", headers=cabecalho())
        finally:
            event.remove(engine, "before_cursor_execute", ouvir)
        self.assertEqual(r.status_code, 200, r.text)
        return len(vistas), r.json()["pedidos"]

    def test_vazio_fica_na_memoria_e_pedido_novo_aparece_na_hora(self):
        self.assertGreater(self.consultas()[0], 0)
        self.assertEqual(self.consultas(), (0, []))
        with nuvem.SessionLocal() as db:
            db.add(pedido_online.PedidoOnline(chave_loja="ADEGA-1", numero=1, telefone="1", situacao="novo", dados="{}",
                                              criado_em="2026-10-03 10:00:00", atualizado_em="2026-10-03 10:00:00"))
            db.commit()
        pedido_online.sem_pedidos.chegou("ADEGA-1")
        self.assertEqual(len(self.consultas()[1]), 1)

    def test_pedido_que_chega_durante_a_leitura_nao_e_escondido(self):
        sem = pedido_online._SemPedidos()
        marca = sem.antes_de_ler()
        sem.chegou("ADEGA-1")
        sem.anotar("ADEGA-1", marca)
        self.assertFalse(sem.vale("ADEGA-1"))

    def test_token_errado_continua_recusado(self):
        self.consultas()
        self.assertEqual(self.http.get("/v1/pedidos-online", headers={"Authorization": "Bearer errado"}).status_code, 401)


if __name__ == "__main__":
    unittest.main()
