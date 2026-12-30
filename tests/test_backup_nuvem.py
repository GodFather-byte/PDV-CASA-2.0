"""Backup do caixa na nuvem: envio do backup local, lista, recuperação da loja inteira e limites da nuvem."""
import gzip
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.controllers.utilitario_controller import UtilitarioController
from src.database import protecao
from src.database.conexao import BancoDados
from src.sync import backup_nuvem
from tests.test_nuvem import TestClient, nuvem, preparar_lojas, TOKENS

try:
    from backend import backup_nuvem as nuvem_backup
except (ImportError, RuntimeError):
    nuvem_backup = None


class _Http:
    """O TestClient não aceita `timeout`."""

    def __init__(self, http):
        self.http, self.chamadas = http, []

    def post(self, url, data=None, headers=None, timeout=None):
        self.chamadas.append(("POST", url))
        return self.http.post(url, content=data, headers=headers)

    def get(self, url, headers=None, timeout=None):
        self.chamadas.append(("GET", url))
        return self.http.get(url, headers=headers)


@unittest.skipIf(nuvem_backup is None, "Dependências da nuvem ausentes")
class TesteCabecalhoDoBackup(unittest.TestCase):
    def test_o_prefixo_conferido_na_nuvem_e_o_do_caixa(self):
        from src.core.backup_seguro import CABECALHO
        self.assertEqual(nuvem_backup.CABECALHO_CIFRADO, CABECALHO)


@unittest.skipIf(TestClient is None or nuvem_backup is None, "Dependências da nuvem ausentes")
class BaseBackup(unittest.TestCase):
    def setUp(self):
        preparar_lojas()
        with nuvem.SessionLocal() as db:
            db.query(nuvem_backup.BackupNuvem).delete()
            db.commit()
        self.pasta = tempfile.TemporaryDirectory()
        self.addCleanup(self.pasta.cleanup)
        self.raiz = Path(self.pasta.name)
        self.banco = BancoDados(str(self.raiz / "loja.db"))
        self.addCleanup(self.banco.fechar)
        self.banco.cfg_set("pasta_backup", str(self.raiz / "backups"))
        self.loja = sorted(TOKENS)[0]
        self.banco.cfg_set("api_url", "http://testserver/v1/sincronizar")
        self.banco.cfg_set("api_token", TOKENS[self.loja])
        self.client = TestClient(nuvem.app)
        self.addCleanup(self.client.close)
        self.http = _Http(self.client)
        self.util = UtilitarioController(self.banco)


class TesteBackupNuvem(BaseBackup):
    def test_sem_backup_local_nao_envia(self):
        self.assertFalse(backup_nuvem.ha_pendente(self.banco))
        self.assertFalse(backup_nuvem.enviar(self.banco, self.http))
        self.assertEqual(self.http.chamadas, [])

    def test_envia_uma_vez_e_respeita_o_intervalo(self):
        self.util.backup()
        self.assertTrue(backup_nuvem.enviar(self.banco, self.http))
        self.assertFalse(backup_nuvem.ha_pendente(self.banco))           # mesmo arquivo
        with mock.patch("src.core.formatacao.agora", return_value="2026-11-18 23:59:59"):
            self.util.backup()                                           # outro nome de arquivo
        self.assertFalse(backup_nuvem.ha_pendente(self.banco))           # arquivo novo, mas dentro de 3 h
        self.banco.cfg_set(backup_nuvem.CHAVE_ULTIMO, "2000-01-01 00:00:00")
        self.assertTrue(backup_nuvem.ha_pendente(self.banco))
        lista = backup_nuvem.listar(self.banco, self.http)
        self.assertEqual(len(lista), 1)
        self.assertGreater(lista[0]["tamanho_banco"], 0)
        self.assertIn("Backup na nuvem: último enviado", backup_nuvem.situacao(self.banco)[1])

    def test_recupera_a_loja_mantendo_token_e_licenca_desta_instalacao(self):
        self.banco.cfg_set("marcador", "loja-antiga")
        self.banco.cfg_set("licenca_token", "licenca-antiga")
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)
        # PC novo: banco vazio, ligado à nuvem com o código de instalação novo (outra licença)
        novo = BancoDados(str(self.raiz / "novo.db"))
        self.addCleanup(novo.fechar)
        novo.cfg_set("pasta_backup", str(self.raiz / "backups-novo"))
        novo.cfg_set("api_url", "http://testserver/v1/sincronizar")
        novo.cfg_set("api_token", TOKENS[self.loja])
        novo.cfg_set("licenca_token", "licenca-nova")
        backup_id = backup_nuvem.listar(novo, self.http)[0]["id"]
        backup_nuvem.restaurar(novo, backup_id, None, self.http)
        marca = Path(str(novo.caminho) + "." + protecao.PENDENTE)
        self.assertTrue(marca.exists())
        recuperado = Path(marca.read_text(encoding="utf-8").strip())
        restaurado = BancoDados(str(recuperado))
        self.addCleanup(restaurado.fechar)
        self.assertEqual(restaurado.cfg("marcador"), "loja-antiga")             # dados da loja voltam
        self.assertEqual(restaurado.cfg("licenca_token"), "licenca-nova")       # instalação atual fica
        self.assertEqual(restaurado.cfg("api_token"), TOKENS[self.loja])

    def test_outra_loja_nao_ve_nem_baixa(self):
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)
        outra = sorted(TOKENS)[1]
        cab = {"Authorization": f"Bearer {TOKENS[outra]}"}
        self.assertEqual(self.client.get("/v1/backup/lista", headers=cab).json()["backups"], [])
        with nuvem.SessionLocal() as db:
            bid = db.query(nuvem_backup.BackupNuvem.id).first()[0]
        self.assertEqual(self.client.get(f"/v1/backup/{bid}", headers=cab).status_code, 404)

    def test_nuvem_recusa_arquivo_que_nao_e_banco_ou_corrompido(self):
        cab = {"Authorization": f"Bearer {TOKENS[self.loja]}", "X-Backup-Feito-Em": "2026-11-18 10:00:00"}
        lixo = gzip.compress(b"nao sou sqlite" * 10)
        r = self.client.post("/v1/backup", content=lixo,
                             headers={**cab, "X-Backup-Sha256": hashlib.sha256(lixo).hexdigest()})
        self.assertEqual(r.status_code, 422)
        bom = gzip.compress(b"SQLite format 3\x00" + b"x" * 100)
        r = self.client.post("/v1/backup", content=bom, headers={**cab, "X-Backup-Sha256": "0" * 64})
        self.assertEqual(r.status_code, 422)

    def test_retencao_por_dia_mes_e_limite(self):
        from src.core.backup_seguro import criptografar_bytes
        cab = {"Authorization": f"Bearer {TOKENS[self.loja]}"}
        def mandar(quando, extra=b""):
            claro = gzip.compress(b"SQLite format 3\x00" + quando.encode() + extra)
            dados = criptografar_bytes(claro, TOKENS[self.loja])
            r = self.client.post("/v1/backup", content=dados, headers={
                **cab, "X-Backup-Feito-Em": quando, "X-Backup-Cifrado": "1",
                "X-Backup-Bytes-Claros": str(len(claro)),
                "X-Backup-Sha256": hashlib.sha256(dados).hexdigest()})
            self.assertEqual(r.status_code, 200, r.text)
        for dia in range(1, 21):                                       # 20 dias de novembro, 2 por dia
            mandar(f"2026-11-{dia:02d} 10:00:00")
            mandar(f"2026-11-{dia:02d} 22:00:00")
        mandar("2026-10-15 22:00:00")
        mandar("2026-09-15 22:00:00")
        lista = self.client.get("/v1/backup/lista", headers=cab).json()["backups"]
        dias = [b["feito_em"] for b in lista]
        self.assertEqual(dias[:7], [f"2026-11-{d:02d} 22:00:00" for d in range(20, 13, -1)])
        self.assertIn("2026-10-15 22:00:00", dias)
        self.assertIn("2026-09-15 22:00:00", dias)
        self.assertLessEqual(len(dias), 7 + 4)
        with mock.patch.object(nuvem_backup, "LIMITE_LOJA_BYTES", 1):         # limite: o mais novo nunca sai
            mandar("2026-11-21 10:00:00")
        dias = [b["feito_em"] for b in self.client.get("/v1/backup/lista", headers=cab).json()["backups"]]
        self.assertEqual(dias, ["2026-11-21 10:00:00"])

    def test_http_publico_nao_envia_o_token(self):
        self.util.backup()
        self.banco.cfg_set("api_url", "http://nuvem.exemplo")
        self.assertFalse(backup_nuvem.enviar(self.banco, self.http))
        self.assertEqual(self.http.chamadas, [])
        self.assertIn("HTTPS", self.banco.cfg(backup_nuvem.CHAVE_ERRO))

    def test_backup_antigo_em_claro_ainda_restaura(self):
        self.banco.cfg_set("marcador", "arquivo-antigo")
        self.util.backup()
        arquivo = backup_nuvem._mais_novo(self.banco)
        claro = gzip.compress(arquivo.read_bytes())
        with nuvem.SessionLocal() as db:
            db.add(nuvem_backup.BackupNuvem(
                chave_loja=self.loja, feito_em="2026-11-01 10:00:00", recebido_em="2026-11-01 10:00:01",
                esquema=1, tamanho=len(claro), tamanho_banco=arquivo.stat().st_size, sha256="ab" * 32,
                conteudo=claro, cifrado=0))
            db.commit()
            bid = db.query(nuvem_backup.BackupNuvem.id).filter_by(cifrado=0).one().id
        # O SHA da linha não bate com o arquivo de propósito? A rota confere o SHA do download.
        # Ajusta o hash para o cliente aceitar o arquivo antigo.
        with nuvem.SessionLocal() as db:
            linha = db.get(nuvem_backup.BackupNuvem, bid)
            linha.sha256 = hashlib.sha256(claro).hexdigest()
            db.commit()
        novo = BancoDados(str(self.raiz / "antigo.db"))
        self.addCleanup(novo.fechar)
        novo.cfg_set("pasta_backup", str(self.raiz / "backups-antigo"))
        novo.cfg_set("api_url", "http://testserver/v1/sincronizar")
        novo.cfg_set("api_token", TOKENS[self.loja])
        backup_nuvem.restaurar(novo, bid, None, self.http)
        self.assertTrue(Path(str(novo.caminho) + "." + protecao.PENDENTE).exists())

    def test_caixa_adicional_nao_envia(self):
        self.util.backup()
        with mock.patch.object(type(self.banco), "remoto", True, create=True):
            self.assertFalse(backup_nuvem.ha_pendente(self.banco))


SEMENTE = bytes(range(32))            # a chave privada da licença no servidor de teste


class TesteCaixaReinstalado(BaseBackup):
    """Computador do caixa trocado: a loja ganha um código de instalação novo (token novo) e precisa abrir o backup que
    o computador antigo mandou. Em dezembro de 2026 isso falhou em duas lojas: a chave do backup era o token."""

    def setUp(self):
        super().setUp()
        self.banco.cfg_set("marcador", "loja-antiga")

    def com_chave_no_servidor(self):
        chave = mock.patch.object(nuvem, "semente_licenca", return_value=SEMENTE)
        chave.start()
        self.addCleanup(chave.stop)

    def token_novo(self):
        """O que o kit de implantação faz: o token anterior deixa de valer."""
        from backend.lojas import novo_token
        with nuvem.SessionLocal() as db:
            return novo_token(db, self.loja)

    def computador_novo(self, token, nome="novo.db"):
        novo = BancoDados(str(self.raiz / nome))
        self.addCleanup(novo.fechar)
        novo.cfg_set("pasta_backup", str(self.raiz / f"backups-{nome}"))
        novo.cfg_set("api_url", "http://testserver/v1/sincronizar")
        novo.cfg_set("api_token", token)
        return novo

    def recuperado(self, banco):
        marca = Path(str(banco.caminho) + "." + protecao.PENDENTE)
        self.assertTrue(marca.exists())
        aberto = BancoDados(marca.read_text(encoding="utf-8").strip())
        self.addCleanup(aberto.fechar)
        return aberto

    def na_nuvem(self):
        with nuvem.SessionLocal() as db:
            return [(b.feito_em, int(b.cifrado)) for b in db.query(nuvem_backup.BackupNuvem)
                    .filter_by(chave_loja=self.loja).order_by(nuvem_backup.BackupNuvem.id)]

    # ---- formato novo: a chave é da loja e fica na nuvem
    def test_computador_novo_com_codigo_novo_abre_o_backup_do_antigo(self):
        self.com_chave_no_servidor()
        self.util.backup()
        self.assertTrue(backup_nuvem.enviar(self.banco, self.http))
        self.assertEqual([c for _, c in self.na_nuvem()], [2])
        self.assertEqual(self.banco.cfg(backup_nuvem.CHAVE_MODO), "2")
        novo = self.computador_novo(self.token_novo())
        lista = backup_nuvem.listar(novo, self.http)
        self.assertEqual([b["cifrado"] for b in lista], [2])
        backup_nuvem.restaurar(novo, lista[0]["id"], None, self.http)
        restaurado = self.recuperado(novo)
        self.assertEqual(restaurado.cfg("marcador"), "loja-antiga")
        self.assertEqual(restaurado.cfg("api_token"), novo.cfg("api_token"))      # e continua com o código novo

    def test_chave_e_de_cada_loja_nao_muda_com_o_token_e_nao_esta_no_arquivo(self):
        self.com_chave_no_servidor()
        outra = sorted(TOKENS)[1]
        pedir = lambda token: self.client.get("/v1/backup/chave", headers={"Authorization": f"Bearer {token}"})
        antes = pedir(TOKENS[self.loja])
        self.assertEqual((antes.status_code, antes.headers["cache-control"]), (200, "no-store"))
        chave = antes.json()["chave"]
        self.assertGreaterEqual(len(chave), 43)
        self.assertNotEqual(pedir(TOKENS[outra]).json()["chave"], chave)
        trocado = self.token_novo()
        self.assertEqual(pedir(trocado).json()["chave"], chave)                   # código novo, mesma chave
        self.assertEqual(nuvem_backup.chave_da_loja(self.loja), chave)
        self.banco.cfg_set("api_token", trocado)
        self.assertEqual(pedir("token-de-teste").status_code, 403)                # administrador não é loja
        self.assertEqual(self.client.get("/v1/backup/chave").status_code, 401)
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)
        with nuvem.SessionLocal() as db:
            guardado = bytes(db.query(nuvem_backup.BackupNuvem).filter_by(chave_loja=self.loja).one().conteudo)
        self.assertNotIn(chave.encode(), guardado)
        self.assertNotIn(b"SQLite format 3", guardado)
        with mock.patch.object(nuvem, "semente_licenca", return_value=bytes(32)):
            self.assertNotEqual(nuvem_backup.chave_da_loja(self.loja), chave)     # depende só da chave do servidor

    def test_caixa_atualizado_reenvia_ja_no_formato_que_sobrevive_ao_codigo_novo(self):
        self.util.backup()
        self.assertTrue(backup_nuvem.enviar(self.banco, self.http))               # servidor sem a chave: vai com o token
        self.assertEqual([c for _, c in self.na_nuvem()], [1])
        self.assertFalse(backup_nuvem.ha_pendente(self.banco))
        self.banco.cfg_set(backup_nuvem.CHAVE_MODO, "")                           # como a versão anterior deixou
        self.com_chave_no_servidor()
        self.assertTrue(backup_nuvem.ha_pendente(self.banco))                     # mesmo arquivo, dentro das 3 h
        self.assertTrue(backup_nuvem.enviar(self.banco, self.http))
        self.assertEqual([c for _, c in self.na_nuvem()], [2])                    # o do mesmo dia ficou no formato novo
        self.assertFalse(backup_nuvem.ha_pendente(self.banco))
        novo = self.computador_novo(self.token_novo())
        backup_nuvem.restaurar(novo, backup_nuvem.listar(novo, self.http)[0]["id"], None, self.http)
        self.assertEqual(self.recuperado(novo).cfg("marcador"), "loja-antiga")

    def test_servidor_sem_a_chave_da_licenca_continua_cifrando_com_o_token(self):
        r = self.client.get("/v1/backup/chave", headers={"Authorization": f"Bearer {TOKENS[self.loja]}"})
        self.assertEqual(r.status_code, 409)
        self.util.backup()
        self.assertTrue(backup_nuvem.enviar(self.banco, self.http))
        self.assertEqual((self.banco.cfg(backup_nuvem.CHAVE_MODO), [c for _, c in self.na_nuvem()]), ("1", [1]))
        novo = self.computador_novo(TOKENS[self.loja])                            # mesmo token: abre como sempre
        backup_nuvem.restaurar(novo, backup_nuvem.listar(novo, self.http)[0]["id"], None, self.http)
        self.assertEqual(self.recuperado(novo).cfg("marcador"), "loja-antiga")

    def test_tropeco_do_servidor_ao_pedir_a_chave_nao_vira_backup_preso_ao_token(self):
        self.util.backup()

        class Tropeco(_Http):
            def get(self, url, headers=None, timeout=None):
                if url.endswith("/v1/backup/chave"):
                    self.chamadas.append(("GET", url))
                    return mock.Mock(status_code=502)
                return super().get(url, headers, timeout)

        rede = Tropeco(self.client)
        self.assertFalse(backup_nuvem.enviar(self.banco, rede))
        self.assertEqual([m for m, _ in rede.chamadas], ["GET"])                  # nem compactou nem enviou
        self.assertEqual(self.na_nuvem(), [])
        self.assertIn("chave do backup", self.banco.cfg(backup_nuvem.CHAVE_ERRO))
        self.assertTrue(backup_nuvem.ha_pendente(self.banco))                     # tenta de novo na próxima rodada
        self.com_chave_no_servidor()
        self.assertTrue(backup_nuvem.enviar(self.banco, self.http))
        novo = self.computador_novo(TOKENS[self.loja])
        with self.assertRaises(backup_nuvem.ErroNegocio) as erro:
            backup_nuvem.restaurar(novo, backup_nuvem.listar(novo, rede)[0]["id"], None, rede)
        self.assertIn("não entregou a chave", str(erro.exception))
        self.assertNotIsInstance(erro.exception, backup_nuvem.CodigoAntigoNecessario)

    def test_nuvem_que_recusa_nao_faz_o_caixa_reenviar_a_cada_rodada(self):
        """O reenvio no formato novo é uma tentativa só: recusado (banco grande demais), volta ao intervalo normal."""
        self.util.backup()
        self.assertTrue(backup_nuvem.enviar(self.banco, self.http))
        self.banco.cfg_set(backup_nuvem.CHAVE_MODO, "")                           # como a versão anterior deixou
        self.assertTrue(backup_nuvem.ha_pendente(self.banco))
        with mock.patch.object(nuvem_backup, "LIMITE_ARQUIVO", 10):
            self.assertFalse(backup_nuvem.enviar(self.banco, self.http))
        self.assertIn("HTTP", self.banco.cfg(backup_nuvem.CHAVE_ERRO))
        self.assertFalse(backup_nuvem.ha_pendente(self.banco))
        sem_rede = mock.Mock()
        sem_rede.get.side_effect = OSError("sem rede")
        self.banco.cfg_set(backup_nuvem.CHAVE_MODO, "")
        self.assertFalse(backup_nuvem.enviar(self.banco, sem_rede))               # sem rede não conta como tentativa
        self.assertTrue(backup_nuvem.ha_pendente(self.banco))
        sem_rede.post.assert_not_called()

    # ---- formato antigo: só o código de instalação da época abre
    def test_backup_de_antes_da_troca_abre_com_o_codigo_de_instalacao_antigo(self):
        from src.core import codigo_instalacao
        da_epoca = self.token_novo()
        self.banco.cfg_set("api_token", da_epoca)
        self.util.backup()
        self.assertTrue(backup_nuvem.enviar(self.banco, self.http))               # cifrado com o token da época
        novo = self.computador_novo(self.token_novo())
        bid = backup_nuvem.listar(novo, self.http)[0]["id"]
        with self.assertRaises(backup_nuvem.CodigoAntigoNecessario) as erro:
            backup_nuvem.restaurar(novo, bid, None, self.http)
        self.assertIn("código antigo", str(erro.exception))
        self.assertFalse(Path(str(novo.caminho) + "." + protecao.PENDENTE).exists())
        outro_codigo = codigo_instalacao.gerar("https://willpdv.com.br", self.loja, "x" * 40)
        with self.assertRaises(backup_nuvem.ErroNegocio) as erro:
            backup_nuvem.restaurar(novo, bid, None, self.http, codigo_antigo=outro_codigo)
        self.assertNotIsInstance(erro.exception, backup_nuvem.CodigoAntigoNecessario)
        self.assertIn("não abre este backup", str(erro.exception))
        with self.assertRaises(backup_nuvem.ErroNegocio):
            backup_nuvem.restaurar(novo, bid, None, self.http, codigo_antigo="WILL1-lixo")
        codigo = codigo_instalacao.gerar("https://willpdv.com.br", self.loja, da_epoca)
        backup_nuvem.restaurar(novo, bid, None, self.http, codigo_antigo=f"  {codigo[:30]}\n{codigo[30:]} ")
        restaurado = self.recuperado(novo)
        self.assertEqual(restaurado.cfg("marcador"), "loja-antiga")
        self.assertEqual(restaurado.cfg("api_token"), novo.cfg("api_token"))      # o token antigo não volta a valer aqui
        so_o_token = self.computador_novo(novo.cfg("api_token"), "terceiro.db")
        backup_nuvem.restaurar(so_o_token, bid, None, self.http, codigo_antigo=da_epoca)   # colou só o token: serve
        self.assertEqual(self.recuperado(so_o_token).cfg("marcador"), "loja-antiga")

    def test_tela_pede_o_codigo_antigo_e_recupera(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        from src.controllers.contexto import Contexto
        from src.core import codigo_instalacao
        from src.ui_qt.backup_nuvem import JanelaBackupNuvem
        app = QApplication.instance() or QApplication([])
        da_epoca = self.token_novo()
        self.banco.cfg_set("api_token", da_epoca)
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)
        novo = self.computador_novo(self.token_novo())
        pedidos = []

        def sem_codigo(motivo):
            pedidos.append(motivo)
            return ""

        janela = JanelaBackupNuvem(Contexto(novo), http=self.http, perguntar=lambda _t: True, pedir_codigo=sem_codigo)
        self.addCleanup(janela.deleteLater)
        self.assertIsNone(janela.recuperar())
        self.assertIn("código antigo", pedidos[0])
        self.assertIn("escolha um backup mais novo", janela.mensagem.text())
        self.assertFalse(Path(str(novo.caminho) + "." + protecao.PENDENTE).exists())
        janela._pedir_codigo = lambda _m: codigo_instalacao.gerar("https://willpdv.com.br", self.loja, da_epoca)
        self.assertTrue(janela.recuperar())
        self.assertIn("Feche e abra", janela.mensagem.text())
        self.assertEqual(self.recuperado(novo).cfg("marcador"), "loja-antiga")
        app.processEvents()

    # ---- o caixa continua o mesmo na central
    def test_recuperar_mantem_a_identidade_desta_instalacao_e_anota_a_que_veio_no_backup(self):
        from src.sync import painel_envio
        self.com_chave_no_servidor()
        antigo = painel_envio.id_do_caixa(self.banco)
        painel_envio.confirmar_estreia(self.banco, painel_envio.estreia(self.banco))
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)
        novo = self.computador_novo(self.token_novo())
        daqui = painel_envio.id_do_caixa(novo)                                    # a instalação nova já tinha falado
        backup_nuvem.restaurar(novo, backup_nuvem.listar(novo, self.http)[0]["id"], None, self.http)
        restaurado = self.recuperado(novo)
        self.assertEqual(restaurado.cfg(painel_envio.CHAVE_CAIXA_ID), daqui)
        self.assertEqual(painel_envio.estreia(restaurado), {"terminal_id": daqui, "substitui": [antigo]})
        self.assertEqual(restaurado.cfg(backup_nuvem.CHAVE_ULTIMO), "")           # o envio anotado era do caixa antigo
        calado = self.computador_novo(novo.cfg("api_token"), "calado.db")         # instalação que nunca falou com a nuvem
        backup_nuvem.restaurar(calado, backup_nuvem.listar(calado, self.http)[0]["id"], None, self.http)
        restaurado = self.recuperado(calado)
        self.assertEqual(restaurado.cfg(painel_envio.CHAVE_CAIXA_ID), antigo)     # segue a regra do nome do computador
        self.assertEqual(restaurado.cfg(painel_envio.CHAVE_CAIXA_APRESENTADO), "")

    # ---- recém-instalado: oferecer o backup na hora
    def test_caixa_recem_instalado_recebe_a_oferta_do_backup_mais_novo(self):
        self.com_chave_no_servidor()
        novo = self.computador_novo(TOKENS[self.loja])
        self.assertIsNone(backup_nuvem.para_caixa_novo(novo, self.http))          # loja nova: nada a oferecer
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)
        oferta = backup_nuvem.para_caixa_novo(novo, self.http)
        self.assertEqual(oferta["id"], backup_nuvem.listar(novo, self.http)[0]["id"])
        desligado = BancoDados(":memory:")
        self.addCleanup(desligado.fechar)
        self.assertIsNone(backup_nuvem.para_caixa_novo(desligado, self.http))     # sem nuvem: nem pergunta
        chamadas = len(self.http.chamadas)
        novo.executar("INSERT INTO vendas (uuid, status, aberta_em, operador_id, terminal) "
                      "SELECT 'u-1', 'fechada', '2026-11-18 10:00:00', id, 1 FROM operadores LIMIT 1")
        self.assertIsNone(backup_nuvem.para_caixa_novo(novo, self.http))          # já vendeu: não é caixa novo
        self.assertEqual(len(self.http.chamadas), chamadas)                       # e nem consulta a nuvem

    def test_oferta_pula_o_backup_vazio_que_o_proprio_caixa_novo_mandou(self):
        lista = lambda *megas: [{"id": n, "tamanho_banco": int(m * 1_000_000)} for n, m in enumerate(megas)]
        self.assertEqual(backup_nuvem.recomendado(lista(4.2, 4.1, 4.0))["id"], 0)          # dia normal: o mais novo
        self.assertEqual(backup_nuvem.recomendado(lista(0.3, 0.3, 4.2, 4.1))["id"], 2)     # caixa novo já mandou o vazio
        self.assertEqual(backup_nuvem.recomendado(lista(2.2, 4.2))["id"], 0)               # encolheu, mas não é vazio
        self.assertEqual(backup_nuvem.recomendado(lista(0, 0))["id"], 0)                   # tamanho desconhecido
        self.assertIsNone(backup_nuvem.recomendado([]))
        antigos = lista(0.3, 0.3, 0.3, 0.3, 0.3, 4.2)                                      # a loja recomeçou há dias
        self.assertEqual(backup_nuvem.recomendado(antigos)["id"], 0)

    def test_entrada_oferece_o_backup_depois_do_codigo_de_instalacao(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QMessageBox
        from src.controllers.contexto import Contexto
        from src.ui_qt.login import JanelaLogin
        app = QApplication.instance() or QApplication([])
        self.com_chave_no_servidor()
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)
        novo = self.computador_novo(self.token_novo())
        janela = JanelaLogin(Contexto(novo))
        self.addCleanup(janela.deleteLater)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as pergunta:
            self.assertFalse(janela.oferecer_backup_da_loja(self.http))
        self.assertIn("Esta loja já tem backup na nuvem", pergunta.call_args.args[2])
        self.assertIn("Utilitários", janela.mensagem.text())
        self.assertFalse(Path(str(novo.caminho) + "." + protecao.PENDENTE).exists())
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes), \
                mock.patch.object(QMessageBox, "information") as aviso:
            self.assertTrue(janela.oferecer_backup_da_loja(self.http))
        self.assertIn("Feche o programa e abra de", aviso.call_args.args[2])
        self.assertEqual(self.recuperado(novo).cfg("marcador"), "loja-antiga")
        app.processEvents()

    def test_do_computador_que_parou_ao_novo_a_loja_volta_e_a_central_fica_com_um_caixa(self):
        """O caminho inteiro de uma troca de computador: backup do antigo, kit novo, instalação, recuperação e a lista
        de caixas da central."""
        from datetime import datetime, timedelta
        from backend import painel
        from src.sync import painel_envio

        class Rede:
            def __init__(self, http):
                self.http = http

            def post(self, url, data=None, json=None, headers=None, timeout=None):
                return self.http.post(url, content=data, json=json, headers=headers)

            def get(self, url, headers=None, timeout=None):
                return self.http.get(url, headers=headers)

        def caixas():
            with nuvem.SessionLocal() as db:
                return [c.terminal_id for c in db.query(painel.PainelCaixa).filter_by(chave_loja=self.loja)]

        rede = Rede(self.client)
        self.com_chave_no_servidor()
        with nuvem.SessionLocal() as db:
            db.query(painel.PainelCaixa).delete()
            db.commit()
        for chave, valor in (("chave_loja", self.loja), ("painel_dono", "S")):
            self.banco.cfg_set(chave, valor)
        with mock.patch.object(painel_envio.socket, "gethostname", return_value="PC-ANTIGO"):
            painel_envio.enviar(self.banco, rede)
            antigo = painel_envio.id_do_caixa(self.banco)
        self.assertEqual(caixas(), [antigo])
        self.util.backup()
        self.assertTrue(backup_nuvem.enviar(self.banco, rede))
        with nuvem.SessionLocal() as db:                                         # o computador antigo parou há 2 horas
            db.query(painel.PainelCaixa).update(
                {"recebido_em": (datetime.now() - timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")})
            db.commit()
        novo = self.computador_novo(self.token_novo())                           # kit de implantação: token novo
        for chave, valor in (("chave_loja", self.loja), ("painel_dono", "S")):
            novo.cfg_set(chave, valor)
        with mock.patch.object(painel_envio.socket, "gethostname", return_value="PC-NOVO"):
            painel_envio.enviar(novo, rede)                                      # a instalação nova já fala com a nuvem
            daqui = painel_envio.id_do_caixa(novo)
            self.assertEqual(caixas(), [daqui])                                  # ocupou o lugar do que parou
            oferta = backup_nuvem.para_caixa_novo(novo, rede)
            backup_nuvem.restaurar(novo, oferta["id"], None, rede)
            caminho = novo.caminho
            novo.fechar()
            self.assertIsNotNone(protecao.aplicar_restauracao_pendente(caminho))  # o programa foi fechado e aberto
            de_volta = BancoDados(caminho)
            self.addCleanup(de_volta.fechar)
            self.assertEqual(de_volta.cfg("marcador"), "loja-antiga")            # a loja voltou
            painel_envio.enviar(de_volta, rede)
            self.assertEqual(painel_envio.id_do_caixa(de_volta), daqui)
            self.assertEqual(caixas(), [daqui])                                  # e continua um caixa só
            self.assertIsNone(painel_envio.estreia(de_volta))
            UtilitarioController(de_volta).backup()
            self.assertTrue(backup_nuvem.enviar(de_volta, rede))                 # o computador novo já manda o dele
        self.assertEqual(de_volta.cfg(backup_nuvem.CHAVE_MODO), "2")

    def test_entrada_pede_o_codigo_antigo_quando_o_backup_e_do_formato_antigo(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
        from src.controllers.contexto import Contexto
        from src.core import codigo_instalacao
        from src.ui_qt.login import JanelaLogin
        app = QApplication.instance() or QApplication([])
        da_epoca = self.token_novo()
        self.banco.cfg_set("api_token", da_epoca)
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)                               # formato antigo, token da época
        novo = self.computador_novo(self.token_novo())
        janela = JanelaLogin(Contexto(novo))
        self.addCleanup(janela.deleteLater)
        sim = mock.patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes)
        with sim, mock.patch.object(QInputDialog, "getMultiLineText", return_value=("", False)) as pedido:
            self.assertFalse(janela.oferecer_backup_da_loja(self.http))
        self.assertIn("código antigo", pedido.call_args.args[2])
        self.assertIn("Com ele em mãos", janela.mensagem.text())
        with sim, mock.patch.object(QInputDialog, "getMultiLineText", return_value=("WILL1-lixo", True)):
            self.assertFalse(janela.oferecer_backup_da_loja(self.http))
        self.assertIn("Não deu para recuperar o backup agora", janela.mensagem.text())
        self.assertFalse(Path(str(novo.caminho) + "." + protecao.PENDENTE).exists())
        codigo = codigo_instalacao.gerar("https://willpdv.com.br", self.loja, da_epoca)
        with sim, mock.patch.object(QInputDialog, "getMultiLineText", return_value=(codigo, True)), \
                mock.patch.object(QMessageBox, "information"):
            self.assertTrue(janela.oferecer_backup_da_loja(self.http))
        self.assertEqual(self.recuperado(novo).cfg("marcador"), "loja-antiga")
        app.processEvents()

    # ---- a nuvem não deixa o backup vazio do caixa novo apagar o bom do mesmo dia
    def test_backup_que_encolhe_nao_apaga_o_maior_do_mesmo_dia(self):
        from src.core.backup_seguro import criptografar_bytes
        cab = {"Authorization": f"Bearer {TOKENS[self.loja]}"}

        def mandar(quando, banco_bytes):
            claro = gzip.compress(b"SQLite format 3\x00" + quando.encode())
            dados = criptografar_bytes(claro, TOKENS[self.loja])
            r = self.client.post("/v1/backup", content=dados, headers={
                **cab, "X-Backup-Feito-Em": quando, "X-Backup-Cifrado": "1", "X-Backup-Bytes-Claros": str(banco_bytes),
                "X-Backup-Sha256": hashlib.sha256(dados).hexdigest()})
            self.assertEqual(r.status_code, 200, r.text)

        mandar("2026-11-19 22:00:00", 4_000_000)
        mandar("2026-11-20 10:00:00", 4_100_000)
        mandar("2026-11-20 17:30:00", 4_200_000)          # o último do computador que parou
        mandar("2026-11-20 19:48:00", 300_000)            # o caixa novo, vazio, no mesmo dia
        mandar("2026-11-20 21:00:00", 310_000)
        self.assertEqual([q for q, _ in self.na_nuvem()],
                         ["2026-11-19 22:00:00", "2026-11-20 17:30:00", "2026-11-20 21:00:00"])
        mandar("2026-11-21 10:00:00", 320_000)            # dia normal: um por dia, como sempre
        mandar("2026-11-21 22:00:00", 330_000)
        self.assertEqual([q for q, _ in self.na_nuvem()],
                         ["2026-11-19 22:00:00", "2026-11-20 17:30:00", "2026-11-20 21:00:00", "2026-11-21 22:00:00"])


class TesteCentralBackup(BaseBackup):
    def test_central_lista_e_baixa_com_auditoria(self):
        from backend import central_fornecedor as central
        with central._trava:
            central._tentativas.clear()
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)
        c = TestClient(nuvem.app, base_url="https://testserver")
        self.addCleanup(c.close)
        self.assertEqual(c.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                                headers={"X-Central-Login": "1"}).status_code, 200)
        lista = c.get(f"/v1/fornecedor/lojas/{self.loja}/backups").json()["backups"]
        self.assertEqual(len(lista), 1)
        r = c.get(f"/v1/fornecedor/lojas/{self.loja}/backups/{lista[0]['id']}")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.content.startswith(b"WILLPDV-BKP"))
        self.assertEqual(r.headers["x-backup-cifrado"], "1")
        self.assertIn(".db.gz.cifrado", r.headers["content-disposition"])     # o nome não promete um gzip que abre à mão
        self.assertNotIn(b"SQLite format 3", r.content)
        self.assertNotIn(b"pix_mp_token", r.content)
        with nuvem.SessionLocal() as db:
            self.assertTrue(db.query(central.AuditoriaFornecedor).filter_by(acao="baixar_backup_nuvem").count())
            db.add(nuvem_backup.BackupNuvem(
                chave_loja=self.loja, feito_em="2026-10-01 10:00:00", recebido_em="2026-10-01 10:00:01",
                esquema=1, tamanho=4, tamanho_banco=4, sha256="cd" * 32, conteudo=b"velho", cifrado=0))
            db.commit()
        cedo = c.post(f"/v1/fornecedor/lojas/LOJA-QUE-NAO-EXISTE/backups/apagar-abertos",
                      headers={"X-Central-CSRF": c.get("/v1/fornecedor/sessao").json()["csrf"]})
        self.assertEqual(cedo.status_code, 404)
        csrf = {"X-Central-CSRF": c.get("/v1/fornecedor/sessao").json()["csrf"]}
        ok = c.post(f"/v1/fornecedor/lojas/{self.loja}/backups/apagar-abertos", headers=csrf)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["apagados"], 1)
        lista = c.get(f"/v1/fornecedor/lojas/{self.loja}/backups").json()["backups"]
        self.assertTrue(all(item["cifrado"] == 1 for item in lista))


class TesteTelaBackupNuvem(BaseBackup):
    def test_tela_lista_e_recupera(self):
        import os
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance() or QApplication([])
        from src.controllers.contexto import Contexto
        from src.ui_qt.backup_nuvem import JanelaBackupNuvem
        self.util.backup()
        backup_nuvem.enviar(self.banco, self.http)
        ctx = Contexto(self.banco)
        janela = JanelaBackupNuvem(ctx, http=self.http, perguntar=lambda _t: True)
        self.addCleanup(janela.deleteLater)
        self.assertEqual(janela.tabela.rowCount(), 1)
        self.assertTrue(janela.recuperar())
        self.assertIn("Feche e abra", janela.mensagem.text())
        self.assertTrue(Path(str(self.banco.caminho) + "." + protecao.PENDENTE).exists())
        app.processEvents()
