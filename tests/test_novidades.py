"""O que mudou em cada versão: os textos, quem vê o quê, a tela depois de atualizar e a troca de versão com o caixa parado."""
from __future__ import annotations

import json
import os
import unittest
from datetime import timedelta
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from src.atualizacao import cliente
from src.core import novidades
from src.core.assuntos_config import ASSUNTOS
from src.versao import VERSAO, chave, mais_nova
from tests.base import BaseTeste
from tests.test_painel_dono import BaseNuvem, TestClient, nuvem
from tests.test_qt_caixa import BaseCaixaQt, QApplication

try:
    from backend import novidades_web
except (ImportError, RuntimeError):
    novidades_web = None

EDICOES = ("willpdv", "willadega", "willrestaurante", "willhotel", "willvariedades")
NOVA = "99.1.0"


class TesteTextos(unittest.TestCase):
    def test_versoes_em_ordem_com_data_e_itens_completos(self):
        ordem = [chave(v.versao) for v in novidades.VERSOES]
        self.assertEqual(ordem, sorted(ordem, reverse=True))
        self.assertEqual(len(ordem), len(set(ordem)))
        for v in novidades.VERSOES:
            self.assertRegex(v.data, r"^20\d\d-\d\d-\d\d$")
            for item in v.itens:
                self.assertIn(item.onde, novidades.ONDE)
                self.assertTrue(set(item.edicoes) <= set(EDICOES), item.titulo)
                self.assertLessEqual(len(item.titulo), 45, item.titulo)
                self.assertTrue(item.texto.endswith("."), item.titulo)
                self.assertLessEqual(len(item.texto), 260, item.titulo)

    def test_versao_grande_nunca_sai_sem_contar_o_que_mudou(self):
        if VERSAO.endswith(".0"):
            for edicao in EDICOES:
                self.assertTrue(novidades.itens(VERSAO, edicao), edicao)

    def test_cada_um_ve_so_o_que_e_seu(self):
        titulos = lambda *a, **k: [i.titulo for i in novidades.itens("1.15.0", *a, **k)]     # noqa: E731
        self.assertIn("Configurações arrumadas", titulos("willadega", nivel=4))
        self.assertNotIn("Configurações arrumadas", titulos("willadega", nivel=0))
        self.assertIn("Atualização na hora certa", titulos("willpdv", nivel=0))
        self.assertIn("Aplicativo para Android", titulos("willpdv", "painel"))
        self.assertIn("Marca exclusiva", titulos("willpdv", "central"))
        self.assertEqual([i.titulo for i in novidades.itens("1.14.71", "willadega")], ["Botões dos mais vendidos"])
        self.assertEqual(novidades.itens("1.14.71", "willpdv"), [])

    def test_entre_versoes_soma_as_puladas_e_nao_despeja_a_historia(self):
        lista = novidades.entre("1.14.66", "1.14.71", "willadega")
        self.assertEqual([v.versao for v, _ in lista], ["1.14.71", "1.14.70", "1.14.68", "1.14.67"])     # a 69 é só da boate
        self.assertEqual([v.versao for v, _ in novidades.entre("", "1.14.70", "willadega")], ["1.14.70"])
        self.assertEqual(novidades.entre("1.14.71", "1.14.71", "willadega"), [])
        self.assertEqual(novidades.entre("1.14.71", "estranha", "willadega"), [])

    def test_notas_do_pacote_cabem_e_falam_do_caixa(self):
        for edicao in EDICOES:
            texto = novidades.notas("1.15.0", edicao)
            self.assertLessEqual(len(texto), novidades.LIMITE_NOTAS)
            self.assertIn("Cadastro pelo leitor: ", texto)
            self.assertNotIn("Marca exclusiva", texto)
        self.assertEqual(novidades.notas("9.9.9", "willpdv"), "Correções e ajustes internos.")


class TesteHoraDeTrocar(BaseTeste):
    """A loja que nunca volta para a tela de entrada também atualiza, sem atrapalhar quem está vendendo."""

    def setUp(self):
        super().setUp()
        self.banco.cfg_set(cliente.CHAVE_ESTADO, json.dumps({"versao": NOVA, "arquivo": "x.exe", "preparo": "pronta"}))
        self.banco.cfg_set("api_url", "https://nuvem.invalid/v1/sincronizar")

    def abrir_turno(self):
        from src.controllers.turno_controller import TurnoController
        return TurnoController(self.banco).abrir(self.operador_adm(), 1, 10000)

    def hora(self, segundos=601):
        return cliente.hora_de_trocar(self.banco, segundos)

    def test_parado_com_turno_aberto_troca(self):
        self.abrir_turno()
        self.assertEqual(self.hora(), NOVA)
        self.assertEqual(self.hora(599), "")
        self.assertEqual(self.hora(None), "")                        # o sistema não informa: não faz nada sozinho
        self.assertIn("10 minutos parado", cliente.o_que_espera(self.banco))
        self.banco.cfg_set(cliente.CHAVE_PARADO, "0")                # desligado: volta a regra antiga
        self.assertEqual(self.hora(99999), "")
        self.assertIn("tela de entrada", cliente.o_que_espera(self.banco))

    def test_venda_aberta_impressao_adiada_ou_falha_seguram(self):
        self.abrir_turno()
        self.banco.executar("INSERT INTO vendas(uuid, status, aberta_em, operador_id, turno_id, terminal) "
                            "SELECT 'u-1', 'aberta', '2026-12-31 10:00:00', (SELECT MIN(id) FROM operadores), MIN(id), 1 FROM turnos")
        self.assertEqual(self.hora(), "")
        self.banco.executar("DELETE FROM vendas")
        self.assertEqual(self.hora(), NOVA)
        cliente.adiar(self.banco, NOVA)
        self.assertEqual(self.hora(), "")
        self.banco.cfg_set(cliente.CHAVE_ADIADA, "")
        self.banco.cfg_set(cliente.CHAVE_TENTATIVA, NOVA)            # a última tentativa não subiu: espera alguém conferir
        self.assertEqual(self.hora(), "")

    def test_sem_o_preparo_rapido_nao_troca_com_alguem_logado(self):
        self.abrir_turno()
        self.banco.cfg_set(cliente.CHAVE_ESTADO, json.dumps({"versao": NOVA, "arquivo": "x.exe", "preparo": "pedido"}))
        self.assertEqual(self.hora(), "")

    def test_na_abertura_a_versao_pronta_entra_mesmo_com_turno_aberto(self):
        self.abrir_turno()
        pasta = Path(self._pasta()) / "pacote.exe"
        pasta.with_suffix(".json").write_text(json.dumps({"versao": NOVA}), encoding="utf-8")
        self.banco.cfg_set(cliente.CHAVE_ESTADO, json.dumps({"versao": NOVA, "arquivo": str(pasta), "preparo": "pronta"}))
        trocas = []
        espera = cliente.rodada(self.banco, somente_local=True, instalar=lambda _: None, trocar=lambda p: trocas.append(p) or "id")
        self.assertEqual(espera["acao"], "esperar")
        r = cliente.rodada(self.banco, somente_local=True, instalar=lambda _: None, abrindo=True,
                           trocar=lambda p: trocas.append(p["versao"]) or "0123456789abcdef")
        self.assertEqual((r["acao"], trocas), ("trocar", [NOVA]))
        r = cliente.rodada(self.banco, somente_local=True, instalar=lambda _: None, abrindo=True, trocar=lambda p: trocas.append("de novo"))
        self.assertEqual((r["acao"], trocas), ("requer_conferencia", [NOVA]))       # uma tentativa só: não fica reabrindo

    def _pasta(self):
        import tempfile
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        return pasta.name

    def test_programa_ja_aberto_nao_troca_por_baixo(self):
        with mock.patch.object(cliente, "_ja_aberto", return_value=True), mock.patch.object(cliente, "rodada") as rodada:
            self.assertEqual(cliente.ao_iniciar(), "")
        rodada.assert_not_called()

    def test_clicar_no_icone_durante_a_troca_so_mostra_o_aviso(self):
        from src.atualizacao import tarefa
        from src.core import formatacao as fmt
        pasta = Path(self._pasta())
        agora = fmt.agora_dt()                                              # o relógio dos testes

        def tentar(quando, **extra):
            self.banco.cfg_set(cliente.CHAVE_TENTATIVA, NOVA)
            self.banco.cfg_set(cliente.CHAVE_RESULTADO, json.dumps({
                "versao": NOVA, "situacao": "em_andamento", "em": quando.strftime("%Y-%m-%d %H:%M:%S"), "pedido": "ab" * 8, **extra}))
            return cliente.troca_em_curso(self.banco)
        with mock.patch.object(tarefa, "pasta_pedidos", return_value=pasta):
            self.assertTrue(tentar(agora))
            self.assertFalse(tentar(agora - timedelta(minutes=5)))          # passou do tempo: abre e confere o que houve
            self.assertFalse(tentar(agora, situacao="recusada"))
            self.assertFalse(tentar(agora, pedido=""))
            self.assertFalse(tentar(agora, em="?"))
            tarefa.arquivo_resultado(pasta, "ab" * 8).write_text("instalada", encoding="utf-8")
            self.assertFalse(tentar(agora))                                 # o Windows já respondeu: segue abrindo
        with mock.patch.object(cliente, "VERSAO", NOVA):
            self.assertFalse(cliente.troca_em_curso(self.banco))            # esta já é a versão nova

    def test_guarda_a_versao_de_antes_e_desde_quando_roda(self):
        cliente.registrar_versao(self.banco)
        self.assertEqual((self.banco.cfg(cliente.CHAVE_USADA), self.banco.cfg(cliente.CHAVE_DE_ANTES)), (VERSAO, ""))
        desde = self.banco.cfg(cliente.CHAVE_DESDE)
        self.assertTrue(desde)
        with mock.patch.object(cliente, "VERSAO", NOVA):
            cliente.registrar_versao(self.banco)
        self.assertEqual((self.banco.cfg(cliente.CHAVE_USADA), self.banco.cfg(cliente.CHAVE_DE_ANTES)), (NOVA, VERSAO))

    def test_opcao_nas_configuracoes_e_no_assunto(self):
        self.ctx_config = __import__("src.controllers.config_controller", fromlist=["ConfigController"])
        chaves = [c for a in ASSUNTOS for cartao in a.cartoes for c in cartao.chaves]
        self.assertIn(cliente.CHAVE_PARADO, chaves)
        self.assertIn(cliente.CHAVE_PARADO, [c[0] for c in self.ctx_config.CAMPOS_CONFIG])


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteTelas(BaseCaixaQt):
    def setUp(self):
        super().setUp()
        from src.ui_qt import novidades as tela
        self.tela = tela
        self.dono = self.ctx.operador

    def com_venda(self):
        self.abrir_turno()
        self.banco.executar("INSERT INTO vendas(uuid, status, aberta_em, operador_id, turno_id, terminal) "
                            "SELECT 'u-1', 'fechada', '2026-12-31 10:00:00', ?, MIN(id), 1 FROM turnos", (self.dono.id,))

    def test_loja_nova_nao_ve_e_quem_atualizou_ve_uma_vez(self):
        self.assertEqual(self.tela.a_mostrar(self.banco, self.dono, "1.15.0"), [])
        self.banco.cfg_set(self.tela.CHAVE_VISTAS, "")
        self.com_venda()
        lista = self.tela.a_mostrar(self.banco, self.dono, "1.15.0")
        self.assertEqual([v.versao for v, _ in lista], ["1.15.0"])
        self.tela.marcar_vista(self.banco, self.dono.id, "1.15.0")
        self.assertEqual(self.tela.a_mostrar(self.banco, self.dono, "1.15.0"), [])
        self.assertEqual(self.tela.a_mostrar(self.banco, None, "1.15.0"), [])

    def test_conta_desde_a_versao_que_a_loja_usava(self):
        self.com_venda()
        self.banco.cfg_set(cliente.CHAVE_DE_ANTES, "1.14.69")
        self.assertEqual([v.versao for v, _ in self.tela.a_mostrar(self.banco, self.dono, "1.14.72")], ["1.14.72", "1.14.70"])

    def test_tela_lista_os_itens_e_fecha_no_entendi(self):
        from PySide6.QtWidgets import QLabel
        lista = novidades.entre("1.14.71", "1.15.0", "willadega")
        j = self.tela.JanelaNovidades(lista)
        self.addCleanup(j.deleteLater)
        textos = " ".join(r.text() for r in j.findChildren(QLabel))
        self.assertIn("Versão 1.15.0, de 31/12/2026", textos)
        self.assertIn("Cadastro pelo leitor", textos)
        j.btn_fechar.click()
        self.assertEqual(j.result(), 1)
        vazia = self.tela.JanelaNovidades([])
        self.addCleanup(vazia.deleteLater)
        self.assertIn("correções internas", " ".join(r.text() for r in vazia.findChildren(QLabel)))

    def test_contagem_troca_no_fim_e_o_enter_desiste(self):
        from src.ui_qt.hora_de_atualizar import AvisoTroca
        aviso = AvisoTroca(NOVA, segundos=2)
        self.addCleanup(aviso.deleteLater)
        self.assertTrue(aviso.btn_depois.isDefault())                      # o leitor de código manda Enter: não pode trocar
        self.assertIn("2 segundos", aviso.contagem.text())
        aviso.passar()
        self.assertIn("1 segundo.", aviso.contagem.text())
        aviso.passar()
        self.assertEqual(aviso.result(), 1)

    def vigia(self, resposta=True, segundos=601, acao="trocar"):
        from src.ui_qt.hora_de_atualizar import HoraDeAtualizar
        self.eventos = []

        class Programa:
            principal, banco = object(), self.banco

            @staticmethod
            def fechar_para_atualizar():
                self.eventos.append("fechou")
        self.banco.cfg_set(cliente.CHAVE_ESTADO, json.dumps({"versao": NOVA, "arquivo": "x.exe", "preparo": "pronta"}))
        return HoraDeAtualizar(Programa, parado=lambda: segundos,
                               trocar=lambda caminho: self.eventos.append("pediu") or {"acao": acao},
                               perguntar=lambda versao: self.eventos.append(versao) or resposta)

    def test_vigia_pergunta_troca_e_fecha_o_programa(self):
        self.abrir_turno()
        self.assertTrue(self.vigia().conferir())
        self.assertEqual(self.eventos, [NOVA, "pediu", "fechou"])
        self.assertFalse(self.vigia(segundos=30).conferir())
        self.assertEqual(self.eventos, [])

    def test_agora_nao_so_pergunta_de_novo_depois(self):
        vigia = self.vigia(resposta=False)
        self.assertFalse(vigia.conferir())
        self.assertFalse(vigia.conferir())
        self.assertEqual(self.eventos, [NOVA])

    def test_troca_que_nao_comeca_deixa_o_caixa_aberto(self):
        self.assertFalse(self.vigia(acao="em_andamento").conferir())
        self.assertEqual(self.eventos, [NOVA, "pediu"])

    def test_pergunta_aberta_na_tela_segura_a_troca(self):
        vigia = self.vigia()
        with mock.patch("src.ui_qt.hora_de_atualizar.QApplication.activeModalWidget", return_value=object()):
            self.assertFalse(vigia.conferir())
        self.assertEqual(self.eventos, [])

    def test_botao_o_que_mudou_em_atualizacoes(self):
        from src.ui_qt.atualizacoes import JanelaAtualizacoes
        j = JanelaAtualizacoes(self.ctx)
        self.addCleanup(j.deleteLater)
        with mock.patch("src.ui_qt.novidades.JanelaNovidades.exec") as abriu:
            j.btn_novidades.click()
        abriu.assert_called_once()


@unittest.skipIf(QApplication is None, "PySide6 não instalado")
class TesteNoPrograma(unittest.TestCase):
    """O programa de verdade, com banco em arquivo: quem entra depois de atualizar vê o que mudou, uma vez."""

    def setUp(self):
        import tempfile
        from src.database.conexao import BancoDados
        from src.ui_qt.app import App
        pasta = tempfile.TemporaryDirectory()
        self.addCleanup(pasta.cleanup)
        self.banco = BancoDados(str(Path(pasta.name) / "loja.db"))
        self.addCleanup(self.banco.fechar)
        self.aplicacao = QApplication.instance() or QApplication([])
        self.aplicacao.setQuitOnLastWindowClosed(False)
        self.app = App(self.banco, self.aplicacao)
        self.addCleanup(self.app.finalizar)
        self.banco.executar("INSERT INTO vendas(uuid, status, aberta_em, operador_id, terminal) "
                            "SELECT 'u-1', 'fechada', '2026-12-31 10:00:00', MIN(id), 1 FROM operadores")

    def entrar(self):
        self.app.entrar()
        self.app.login.operador = self.app.ctx.acesso.autenticar("ADM", "ADM")
        self.app._autenticado()

    def test_mostra_uma_vez_depois_de_entrar(self):
        with mock.patch("src.ui_qt.novidades.JanelaNovidades.exec") as abriu, \
                mock.patch("src.ui_qt.novidades.novidades.entre", return_value=novidades.historico("1.15.0", "willpdv")[:1]):
            self.entrar()
            self.assertTrue(self.app.principal._novidades_timer.isActive())
            self.assertTrue(self.app.principal.contar_novidades())
            self.assertFalse(self.app.principal.contar_novidades())
        abriu.assert_called_once()

    def test_botao_do_aviso_troca_a_versao_pronta(self):
        from PySide6.QtWidgets import QMessageBox
        from src.ui_qt.hora_de_atualizar import HoraDeAtualizar
        pedidos = []
        self.app.hora_de_atualizar = HoraDeAtualizar(self.app, trocar=lambda caminho: pedidos.append(caminho) or {"acao": "trocar"})
        self.banco.cfg_set(cliente.CHAVE_ESTADO, json.dumps({"versao": NOVA, "arquivo": "x.exe", "preparo": "pronta"}))
        with mock.patch("src.ui_qt.app.JanelaPrincipal.consultar_atualizacoes"):
            self.entrar()
        principal = self.app.principal
        principal._mostrar_aviso_atualizacao(None)
        self.assertFalse(principal.btn_trocar_versao.isHidden())
        self.assertIn(f"Versão {NOVA} pronta", principal.aviso_atualizacao.text())
        with mock.patch("src.ui_qt.app.QMessageBox.question", return_value=QMessageBox.StandardButton.Yes), \
                mock.patch.object(self.aplicacao, "quit"):
            self.assertTrue(principal.trocar_versao())
        self.assertEqual(pedidos, [self.banco.caminho])
        self.assertTrue(self.app._finalizada)                              # fechou sozinho, sem esperar o Windows derrubar


@unittest.skipIf(TestClient is None or novidades_web is None, "fastapi/httpx não instalados")
class TesteNaNuvem(BaseNuvem):
    def test_dono_ve_o_painel_e_so_o_que_o_caixa_ja_tem(self):
        dono = self.entrar()
        r = self.http.get("/v1/painel/novidades?edicao=willadega&ate=1.14.70", headers=dono).json()
        do_painel = next(v.versao for v in novidades.VERSOES if any(i.onde == "painel" for i in v.itens))
        self.assertEqual(r["painel"][0]["versao"], do_painel)
        self.assertIn("Aplicativo para Android", [i["titulo"] for v in r["painel"] for i in v["itens"]])
        self.assertEqual(r["caixa"][0]["versao"], "1.14.70")                # a 1.15 ainda não chegou à loja: não aparece
        self.assertNotIn("Marca exclusiva", json.dumps(r, ensure_ascii=False))
        self.assertEqual(self.http.get("/v1/painel/novidades?ate=../../etc", headers=dono).json()["caixa"], [])
        self.assertEqual(self.http.get("/v1/painel/novidades").status_code, 401)

    def test_resumo_diz_a_versao_de_cada_caixa_e_desde_quando(self):
        self.banco.cfg_set("painel_dono", "S")
        self.banco.cfg_set(cliente.CHAVE_DESDE, "2026-12-31 14:00:00")
        self.subir()
        caixa = self.http.get("/v1/painel/resumo", headers=self.entrar()).json()["caixas"][0]
        self.assertEqual((caixa["versao"], caixa["versao_desde"], caixa["proxima"]), (VERSAO, "2026-12-31 14:00:00", ""))

    def test_contagem_por_versao_na_central(self):
        lojas = [{"edicao": "willadega", "versao": v} for v in ("1.14.9", "1.14.72", "1.14.72", "", "estranha")]
        self.assertEqual(novidades_web.quantos_em(lojas), {"willadega": {"total": 3, "versoes": {"1.14.72": 2, "1.14.9": 1}}})

    def test_pagina_do_painel_leva_o_modulo_e_ele_entra_no_cache(self):
        web = Path(__file__).resolve().parents[1] / "backend" / "painel_web"
        pagina = (web / "index.html").read_text(encoding="utf-8")
        self.assertIn('<script src="novidades.js"></script>', pagina)
        self.assertIn('id="lista-novidades"', pagina)
        self.assertIn('"./novidades.js"', (web / "sw.js").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
