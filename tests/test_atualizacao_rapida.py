"""Troca rápida: pacote .zip assinado, preparo com o caixa vendendo, troca em segundos, volta e a liberação na nuvem."""
from __future__ import annotations

import hashlib
import io
import json
import os
import tempfile
import unittest
import zipfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

from src.atualizacao import cliente, rapida, tarefa
from src.atualizacao.manifesto import assinar, assinar_zip, conferir_zip
from src.core import ed25519
from src.core import formatacao as fmt
from src.database.conexao import BancoDados
from src.database.esquema import VERSAO_ESQUEMA
from src.versao import VERSAO
from tests.test_caixa import BaseCaixa
from tests.test_nuvem import TestClient, nuvem

SEMENTE = bytes.fromhex("44" * 32)
PUBLICA = ed25519.chave_publica(SEMENTE).hex()


def zip_programa(arquivos: dict[str, bytes]) -> bytes:
    memoria = io.BytesIO()
    with zipfile.ZipFile(memoria, "w") as z:
        for nome, conteudo in arquivos.items():
            z.writestr(nome, conteudo)
    return memoria.getvalue()


def pacote(versao="9.9.9", zip_bytes: bytes | None = None, instalador=b"inst", **extras):
    base = {"edicao": "willpdv", "canal": "estavel", "versao": versao,
            "sha256": hashlib.sha256(instalador).hexdigest(), "tamanho": len(instalador),
            "url": "https://arquivos.exemplo/setup.exe", "notas": "", "obrigatoria": 0, "minima": ""}
    base.update(extras)
    base["assinatura"] = assinar(SEMENTE, base)
    if zip_bytes is not None:
        base.update({"zip_url": "https://arquivos.exemplo/pdv.zip", "zip_sha256": hashlib.sha256(zip_bytes).hexdigest(),
                     "zip_tamanho": len(zip_bytes)})
        base["assinatura_zip"] = assinar_zip(SEMENTE, base)
    return base


class TesteAssinaturaZip(unittest.TestCase):
    def test_zip_assinado_e_trocado(self):
        p = pacote(zip_bytes=b"zip")
        self.assertTrue(conferir_zip(p, PUBLICA))
        trocado = dict(p, zip_sha256="00" * 32)
        self.assertFalse(conferir_zip(trocado, PUBLICA))
        self.assertFalse(conferir_zip(pacote(), PUBLICA))                 # sem zip: usa o instalador
        self.assertFalse(conferir_zip(dict(p, zip_url="ftp://x"), PUBLICA))


class TesteLadoDoSistema(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        raiz = Path(self._tmp.name)
        self.programa = raiz / "Program Files" / "WillPDV"
        self.programa.mkdir(parents=True)
        (self.programa / "WillPDV.exe").write_bytes(b"velho")
        (self.programa / "unins000.exe").write_bytes(b"desinstalador")
        self.pasta = raiz / "ProgramData" / "WillPDV" / "atualizacao"
        self.zip = zip_programa({"WillPDV/WillPDV.exe": b"novo", "WillPDV/lib/a.pyd": b"lib"})
        self.pacote = pacote(zip_bytes=self.zip)
        arquivo = raiz / "baixado.zip"
        arquivo.write_bytes(self.zip)
        self.arquivo = arquivo

    def preparar(self, pacote_=None, versao_instalada="1.0.0"):
        tarefa_pasta, ident = rapida.montar_pedido("preparar", pacote_ or self.pacote, self.arquivo, self.pasta)
        codigo = rapida.aplicar_como_sistema("preparar", self.pasta, self.programa, "WillPDV.exe", versao_instalada,
                                             "willpdv", PUBLICA)
        return codigo, rapida.ler_resultado(ident, self.pasta)

    def test_prepara_com_o_caixa_rodando_e_guarda_a_anterior(self):
        codigo, resultado = self.preparar()
        self.assertEqual((codigo, resultado), (0, "preparada 9.9.9"))
        self.assertEqual(rapida.versao_preparada(self.programa), "9.9.9")
        self.assertEqual((rapida.pasta_proxima(self.programa) / "WillPDV.exe").read_bytes(), b"novo")
        self.assertEqual((rapida.pasta_anterior(self.programa) / "WillPDV.exe").read_bytes(), b"velho")
        self.assertEqual(rapida.versao_anterior(self.programa), "1.0.0")
        self.assertEqual((self.programa / "WillPDV.exe").read_bytes(), b"velho")      # nada mexe no programa rodando
        self.assertFalse((self.pasta / tarefa.PACOTE_ZIP).exists())

    def test_zip_trocado_depois_do_pedido_e_recusado(self):
        rapida.montar_pedido("preparar", self.pacote, self.arquivo, self.pasta)
        (self.pasta / tarefa.PACOTE_ZIP).write_bytes(zip_programa({"WillPDV/WillPDV.exe": b"malicioso"}))
        codigo = rapida.aplicar_como_sistema("preparar", self.pasta, self.programa, "WillPDV.exe", "1.0.0",
                                             "willpdv", PUBLICA)
        self.assertEqual(codigo, 1)
        self.assertFalse(rapida.pasta_proxima(self.programa).exists())

    def test_caminho_para_fora_e_versao_velha_sao_recusados(self):
        ruim = zip_programa({"../fora.exe": b"x", "WillPDV.exe": b"novo"})
        self.arquivo.write_bytes(ruim)
        codigo, resultado = self.preparar(pacote(zip_bytes=ruim))
        self.assertEqual(codigo, 1)
        self.assertIn("caminho inválido", resultado)
        self.arquivo.write_bytes(self.zip)
        codigo, resultado = self.preparar(versao_instalada="9.9.9")
        self.assertIn("não é mais nova", resultado)

    def test_troca_so_com_a_versao_preparada_e_script_volta_se_falhar(self):
        _, ident = rapida.montar_pedido("trocar", self.pacote, pasta=self.pasta)
        self.assertEqual(rapida.aplicar_como_sistema("trocar", self.pasta, self.programa, "WillPDV.exe", "1.0.0",
                                                     "willpdv", PUBLICA, executar=Mock()), 1)
        self.assertIn("não está preparada", rapida.ler_resultado(ident, self.pasta))
        self.preparar()
        executar = Mock()
        _, ident = rapida.montar_pedido("trocar", self.pacote, pasta=self.pasta)
        self.assertEqual(rapida.aplicar_como_sistema("trocar", self.pasta, self.programa, "WillPDV.exe", "1.0.0",
                                                     "willpdv", PUBLICA, executar=executar), 0)
        script = Path(executar.call_args[0][0][2]).read_text(encoding="utf-8")
        self.assertIn("robocopy", script)
        self.assertIn('taskkill /F /IM "WillPDV.exe"', script)
        self.assertIn("--confirmar-atualizacao \"9.9.9\"", script)
        self.assertIn(":restaurar", script)
        self.assertIn(str(rapida.pasta_anterior(self.programa)), script)
        self.assertNotIn("/MIR", script)
        self.assertLess(script.index("cmd /d /c exit 0"), script.index("--confirmar-atualizacao"))                       # não apaga o desinstalador nem arquivos do instalador

    def test_volta_usa_a_copia_anterior(self):
        _, ident = rapida.montar_pedido("voltar", None, pasta=self.pasta)
        self.assertEqual(rapida.aplicar_como_sistema("voltar", self.pasta, self.programa, "WillPDV.exe", "9.9.9",
                                                     "willpdv", PUBLICA, executar=Mock()), 1)
        self.assertIn("não há versão anterior", rapida.ler_resultado(ident, self.pasta))
        self.preparar()
        executar = Mock()
        rapida.montar_pedido("voltar", None, pasta=self.pasta)
        self.assertEqual(rapida.aplicar_como_sistema("voltar", self.pasta, self.programa, "WillPDV.exe", "9.9.9",
                                                     "willpdv", PUBLICA, executar=executar), 0)
        script = Path(executar.call_args[0][0][2]).read_text(encoding="utf-8")
        self.assertIn("revertida", script)

    def test_modo_do_pedido(self):
        self.assertEqual(tarefa.modo_do_pedido(self.pasta), "")
        rapida.montar_pedido("voltar", None, pasta=self.pasta)
        self.assertEqual(tarefa.modo_do_pedido(self.pasta), "voltar")


@unittest.skipUnless(os.name == "nt", "script de troca roda só no Windows (CI windows-latest)")
class TesteScriptDeTrocaNoWindows(unittest.TestCase):
    """Roda o .cmd de verdade: robocopy, confirmação da versão nova e restauração quando ela não confirma."""

    def montar(self, confirma: str) -> tuple[Path, Path, Path]:
        import subprocess
        raiz = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(raiz, ignore_errors=True))
        programa, proxima, anterior = raiz / "Prog", raiz / "Prog.proxima", raiz / "Prog.anterior"
        for pasta, versao in ((programa, "velha"), (anterior, "velha"), (proxima, "nova")):
            pasta.mkdir()
            (pasta / "dado.txt").write_text(versao, encoding="utf-8")
        # O "programa" é um .cmd que confirma a versão que recebeu (ou outra, para simular falha).
        # Redirecionamento antes do echo: "echo 9.9.9>arq" faria o cmd ler "9>" como o fluxo 9.
        (proxima / "Prog.cmd").write_text(f'@>"%~3" echo {confirma}\r\n@exit /b 0\r\n', encoding="utf-8")
        (anterior / "Prog.cmd").write_text("@exit /b 0\r\n", encoding="utf-8")
        resultado = raiz / "resultado.txt"
        script = raiz / "trocar.cmd"
        script.write_text(rapida.script_troca(proxima, programa, anterior, "Prog.cmd", "9.9.9", resultado,
                                              raiz / "confirmacao.txt"), encoding="utf-8", newline="")
        subprocess.run(["cmd", "/c", str(script)], timeout=120)
        return programa, resultado, proxima

    def test_troca_e_confirma(self):
        programa, resultado, proxima = self.montar("9.9.9")
        self.assertEqual(resultado.read_text(encoding="utf-8").strip(), "instalada")
        self.assertEqual((programa / "dado.txt").read_text(encoding="utf-8"), "nova")
        self.assertFalse(proxima.exists())

    def test_nao_confirmou_volta_a_anterior(self):
        programa, resultado, _ = self.montar("1.0.0")
        self.assertEqual(resultado.read_text(encoding="utf-8").strip(), "restaurada")
        self.assertEqual((programa / "dado.txt").read_text(encoding="utf-8"), "velha")


class _Resposta:
    def __init__(self, dados=None, conteudo=b""):
        self.status_code, self._dados, self.content = 200, dados, conteudo

    def json(self):
        return self._dados


class TesteCaixaVendendo(BaseCaixa):
    def setUp(self):
        super().setUp()
        self.zip = zip_programa({"WillPDV/WillPDV.exe": b"novo"})
        self.instalador = b"instalador"
        self.pacote = pacote(versao="99.0.0", zip_bytes=self.zip, instalador=self.instalador)
        self.banco.cfg_set("api_url", "https://nuvem.exemplo/v1/sincronizar")
        self.pasta_pedidos = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.pasta_pedidos, ignore_errors=True))
        lugar = patch.object(tarefa, "pasta_pedidos", return_value=self.pasta_pedidos)
        lugar.start()
        self.addCleanup(lugar.stop)
        self._caminho_original = getattr(self.banco, "caminho", ":memory:")
        self.banco.caminho = str(self.pasta_pedidos / "pdv.db")     # o pacote baixado fica ao lado do banco
        self.addCleanup(setattr, self.banco, "caminho", self._caminho_original)

    def http(self, voltar=False):
        dados = {"disponivel": True, "pacote": self.pacote}
        if voltar:
            dados["voltar"] = True

        def get(url, params=None, timeout=None):
            if url.endswith("/v1/atualizacao/ultima"):
                return _Resposta(dados)
            return _Resposta(conteudo=self.zip if url.endswith(".zip") else self.instalador)
        return Mock(get=Mock(side_effect=get))

    def test_regra_da_tela_de_entrada_com_turno_aberto(self):
        self.assertIn("turno aberto", cliente.motivo_automatico(self.banco))
        self.banco.cfg_set(cliente.CHAVE_TELA_ENTRADA, fmt.agora())
        self.assertIn("tela de entrada", cliente.motivo_automatico(self.banco))       # acabou de abrir: espera
        antes = (datetime.strptime(fmt.agora(), "%Y-%m-%d %H:%M:%S") - timedelta(minutes=3)).strftime("%Y-%m-%d %H:%M:%S")
        self.banco.cfg_set(cliente.CHAVE_TELA_ENTRADA, antes)
        self.assertIsNone(cliente.motivo_automatico(self.banco))
        self.vender((self.skol, 1))
        self.assertIn("aberta", cliente.motivo_automatico(self.banco))                # venda aberta segura sempre

    def test_baixa_prepara_vendendo_e_troca_na_tela_de_entrada(self):
        preparar = Mock(return_value="abc123def4567890")
        trocar, instalar = Mock(return_value="fedcba9876543210"), Mock()
        with patch("src.atualizacao.manifesto.CHAVE_PUBLICA_HEX", PUBLICA), \
                patch("src.atualizacao.rapida.conferir_zip", side_effect=lambda p, h=PUBLICA: conferir_zip(p, PUBLICA)):
            r = cliente.rodada(self.banco, self.http(), instalar=instalar, publica_hex=PUBLICA,
                               preparar=preparar, trocar=trocar)
        self.assertEqual(r["acao"], "esperar")                    # turno aberto e operador logado
        preparar.assert_called_once()                             # mas já pediu o preparo, com o caixa vendendo
        self.assertTrue(Path(cliente.estado(self.banco)["zip"]).is_file())
        self.assertEqual(cliente.estado(self.banco)["preparo"], "pedido")
        self.assertEqual(cliente.situacao_para_central(self.banco)["preparo"], "pedido")
        # A tarefa respondeu que preparou.
        tarefa.arquivo_resultado(self.pasta_pedidos, "abc123def4567890").write_text("preparada 99.0.0\n", encoding="utf-8")
        antes = (datetime.strptime(fmt.agora(), "%Y-%m-%d %H:%M:%S") - timedelta(minutes=3)).strftime("%Y-%m-%d %H:%M:%S")
        self.banco.cfg_set(cliente.CHAVE_TELA_ENTRADA, antes)
        r = cliente.rodada(self.banco, instalar=instalar, somente_local=True, preparar=preparar, trocar=trocar)
        self.assertEqual(r["acao"], "trocar")
        trocar.assert_called_once()
        instalar.assert_not_called()
        preparar.assert_called_once()
        self.assertEqual(self.banco.cfg(cliente.CHAVE_TENTATIVA), "99.0.0")

    def test_preparo_que_falhou_usa_o_instalador(self):
        preparar = Mock(return_value="abc123def4567890")
        trocar, instalar = Mock(), Mock(return_value="1122334455667788")
        with patch("src.atualizacao.rapida.conferir_zip", side_effect=lambda p, h=PUBLICA: conferir_zip(p, PUBLICA)):
            cliente.rodada(self.banco, self.http(), instalar=instalar, publica_hex=PUBLICA, preparar=preparar,
                           trocar=trocar)
        tarefa.arquivo_resultado(self.pasta_pedidos, "abc123def4567890").write_text("recusada: disco cheio\n",
                                                                                     encoding="utf-8")
        self.banco.executar("UPDATE turnos SET status = 'fechado' WHERE status = 'aberto'")
        r = cliente.rodada(self.banco, instalar=instalar, somente_local=True, preparar=preparar, trocar=trocar)
        self.assertEqual(r["acao"], "instalar")
        instalar.assert_called_once()
        trocar.assert_not_called()

    def test_central_recolheu_a_versao_volta_para_a_anterior(self):
        with tempfile.TemporaryDirectory() as raiz:
            programa = Path(raiz) / "WillPDV"
            programa.mkdir()
            anterior = rapida.pasta_anterior(programa)
            anterior.mkdir()
            (anterior / "WillPDV.exe").write_bytes(b"velho")
            (anterior / rapida.MARCA).write_text("1.0.0", encoding="utf-8")
            self.banco.cfg_set(cliente.CHAVE_VOLTAR, "S")
            voltar = Mock()
            r = cliente.voltar_se_pedido(self.banco, voltar, programa, "WillPDV.exe")
            self.assertEqual(r["acao"], "esperar")                      # turno aberto, operador logado
            self.banco.executar("UPDATE turnos SET status = 'fechado' WHERE status = 'aberto'")
            r = cliente.voltar_se_pedido(self.banco, voltar, programa, "WillPDV.exe")
            self.assertEqual((r["acao"], r["versao"]), ("voltar", "1.0.0"))
            voltar.assert_called_once_with(None, modo="voltar")
            self.assertEqual(cliente.voltar_se_pedido(self.banco, voltar, programa, "WillPDV.exe")["acao"], "")

    def test_banco_que_subiu_com_a_versao_nao_deixa_voltar(self):
        """A anterior recusa banco mais novo: voltar deixaria a loja sem caixa."""
        with tempfile.TemporaryDirectory() as raiz:
            programa = Path(raiz) / "WillPDV"
            anterior = rapida.pasta_anterior(programa)
            for pasta in (programa, anterior):
                pasta.mkdir()
            (anterior / "WillPDV.exe").write_bytes(b"velho")
            (anterior / rapida.MARCA).write_text("1.0.0", encoding="utf-8")
            self.banco.executar("UPDATE turnos SET status = 'fechado' WHERE status = 'aberto'")
            self.banco.cfg_set(cliente.CHAVE_VOLTAR, "S")
            self.banco.cfg_set(cliente.CHAVE_SEM_VOLTA, VERSAO)
            voltar = Mock()
            with self.assertLogs("pdv.atualizacao", "WARNING"):
                r = cliente.voltar_se_pedido(self.banco, voltar, programa, "WillPDV.exe")
            self.assertEqual(r["acao"], "sem_volta")
            self.assertEqual(cliente.ultimo_resultado(self.banco)["situacao"], "sem_volta")
            self.assertEqual(cliente.voltar_se_pedido(self.banco, voltar, programa, "WillPDV.exe")["acao"], "")     # avisa uma vez
            voltar.assert_not_called()

    def test_so_a_abertura_que_sobe_o_banco_tira_a_volta(self):
        with tempfile.TemporaryDirectory() as raiz:
            caminho = str(Path(raiz) / "loja.db")

            def abrir(depois=None) -> str:
                """Abre o banco como o programa faz, lê a marca e fecha (o Windows não apaga arquivo aberto)."""
                banco = BancoDados(caminho)
                try:
                    marca = banco.cfg(cliente.CHAVE_SEM_VOLTA)
                    if depois is not None:
                        depois(banco)
                    return marca
                finally:
                    banco.fechar()
            banco_antigo = f"PRAGMA user_version = {VERSAO_ESQUEMA - 1}"
            self.assertEqual(abrir(lambda b: b.executar(banco_antigo)), "")                            # banco novo
            self.assertEqual(abrir(lambda b: b.cfg_set(cliente.CHAVE_SEM_VOLTA, "1.0.0")), VERSAO)     # subiu nesta versão
            self.assertEqual(abrir(), "1.0.0")                                                         # já estava certo: não mexe


@unittest.skipIf(TestClient is None, "Dependências da nuvem ausentes")
class TesteLiberacaoNaNuvem(unittest.TestCase):
    def setUp(self):
        from backend import atualizacao_remota as ar
        self.ar = ar
        self.limpar()
        self.addCleanup(self.limpar)
        chave = patch.dict(os.environ, {"PDV_ATUALIZACAO_PUBLICA": PUBLICA, "PDV_ATUALIZACAO_PAUSADA": ""})
        chave.start()
        self.addCleanup(chave.stop)
        self.http = TestClient(nuvem.app)
        self.addCleanup(self.http.close)

    def limpar(self):
        with nuvem.SessionLocal() as db:
            for modelo in (self.ar.PacoteAtualizacao, self.ar.LiberacaoAtualizacao, self.ar.ConfigAtualizacao):
                db.query(modelo).delete()
            db.commit()
        self.ar.limpar_cache()

    def consultar(self, loja="", versao="1.0.0"):
        return self.http.get("/v1/atualizacao/ultima", params={"edicao": "willpdv", "versao": versao, "loja": loja}).json()

    def test_piloto_primeiro_depois_todas_e_recolher(self):
        with nuvem.SessionLocal() as db:
            self.ar.publicar(db, pacote(versao="2.0.0"))                       # sem piloto: liberada
            self.ar.definir_piloto(db, "casa-verde, ")
            self.ar.publicar(db, pacote(versao="2.1.0", zip_bytes=b"zip"))     # com piloto: só para a Casa Verde
        self.assertEqual(self.consultar("CASA-VERDE")["pacote"]["versao"], "2.1.0")
        self.assertIn("zip_url", self.consultar("CASA-VERDE")["pacote"])
        self.assertEqual(self.consultar("OUTRA")["pacote"]["versao"], "2.0.0")

    def test_a_11463_sai_do_piloto_e_passa_a_valer_para_todas(self):
        with nuvem.SessionLocal() as db:
            self.ar.definir_piloto(db, "CASA-VERDE")
            self.ar.publicar(db, pacote(versao="1.14.61"))
            self.ar.definir_situacao(db, "willpdv", "1.14.61", "liberada")
            self.ar.publicar(db, pacote(versao="1.14.63"))
            self.ar.publicar(db, pacote(edicao="willadega", versao="1.14.63",
                                        url="https://arquivos.exemplo/adega.exe"))
        self.assertEqual(self.consultar("CASA-VERDE", "1.14.62")["pacote"]["versao"], "1.14.63")
        self.assertEqual(self.consultar("", "1.14.62")["pacote"]["versao"], "1.14.61")
        with nuvem.SessionLocal() as db:
            self.assertTrue(self.ar.liberar_entrega_11463(db))
            self.assertFalse(self.ar.liberar_entrega_11463(db))
        self.assertTrue(self.consultar("", "1.14.62")["disponivel"])
        self.assertEqual(self.consultar("", "1.14.62")["pacote"]["versao"], "1.14.63")
        adega = self.http.get("/v1/atualizacao/ultima",
                              params={"edicao": "willadega", "versao": "1.14.62"}).json()
        self.assertTrue(adega["disponivel"])
        self.assertEqual(adega["pacote"]["versao"], "1.14.63")

    def test_a_11464_libera_as_cinco_edicoes_para_todas_as_lojas(self):
        edicoes = ("willpdv", "willadega", "willrestaurante", "willvariedades", "willhotel")
        with nuvem.SessionLocal() as db:
            self.ar.definir_piloto(db, "CASA-VERDE")
            for ed in edicoes:
                self.ar.publicar(db, pacote(edicao=ed, versao="1.14.61", url=f"https://arquivos.exemplo/{ed}-61.exe"))
                self.ar.definir_situacao(db, ed, "1.14.61", "liberada")
            for ed in edicoes[:4]:
                self.ar.publicar(db, pacote(edicao=ed, versao="1.14.64", url=f"https://arquivos.exemplo/{ed}-64.exe"))
        for ed in edicoes[:4]:
            r = self.http.get("/v1/atualizacao/ultima", params={"edicao": ed, "versao": "1.14.63"}).json()
            self.assertEqual(r["pacote"]["versao"], "1.14.61")
        with nuvem.SessionLocal() as db:
            self.assertTrue(self.ar.liberar_entrega_11464(db))
            self.assertFalse(self.ar.liberar_entrega_11464(db))
            self.ar.definir_situacao(db, "willpdv", "1.14.64", "recolhida")
        # Edição publicada depois pela rota admin também sai liberada uma vez, sem religar a que foi recolhida.
        r_pub = self.http.post(
            "/v1/admin/atualizacao",
            json=pacote(edicao="willhotel", versao="1.14.64", url="https://arquivos.exemplo/willhotel-64.exe"),
            headers={"Authorization": "Bearer token-de-teste"},
        )
        self.assertEqual(r_pub.status_code, 200, r_pub.text)
        for ed in edicoes[1:]:
            r = self.http.get("/v1/atualizacao/ultima", params={"edicao": ed, "versao": "1.14.63"}).json()
            self.assertTrue(r["disponivel"], ed)
            self.assertEqual(r["pacote"]["versao"], "1.14.64", ed)
        recolhida = self.http.get("/v1/atualizacao/ultima", params={"edicao": "willpdv", "versao": "1.14.64"}).json()
        self.assertTrue(recolhida["voltar"])

    def test_publicar_com_liberar_sai_para_todas_mesmo_com_piloto(self):
        with nuvem.SessionLocal() as db:
            self.ar.definir_piloto(db, "CASA-VERDE")
        r = self.http.post(
            "/v1/admin/atualizacao",
            json={**pacote(edicao="willrestaurante", versao="2.2.0"), "liberar": 1},
            headers={"Authorization": "Bearer token-de-teste"},
        )
        self.assertEqual(r.status_code, 200, r.text)
        self.assertEqual(r.json()["situacao"], "liberada")
        consulta = self.http.get("/v1/atualizacao/ultima",
                                 params={"edicao": "willrestaurante", "versao": "2.1.0"}).json()
        self.assertTrue(consulta["disponivel"])
        self.assertEqual(consulta["pacote"]["versao"], "2.2.0")

    def test_liberar_e_recolher_a_versao_piloto(self):
        with nuvem.SessionLocal() as db:
            self.ar.publicar(db, pacote(versao="2.0.0"))
            self.ar.definir_piloto(db, "casa-verde")
            self.ar.publicar(db, pacote(versao="2.1.0"))
            self.ar.definir_situacao(db, "willpdv", "2.1.0", "liberada")
        self.assertEqual(self.consultar("OUTRA")["pacote"]["versao"], "2.1.0")
        with nuvem.SessionLocal() as db:
            self.ar.definir_situacao(db, "willpdv", "2.1.0", "recolhida")
            with self.assertRaises(ValueError):
                self.ar.definir_situacao(db, "willpdv", "2.1.0", "outra")
        resposta = self.consultar("OUTRA", versao="2.1.0")
        self.assertTrue(resposta["voltar"])
        self.assertFalse(resposta["disponivel"])                               # 2.0.0 não é mais nova que 2.1.0
        self.assertNotIn("voltar", self.consultar("OUTRA", versao="2.0.0"))

    def test_zip_com_assinatura_errada_nao_publica(self):
        ruim = dict(pacote(versao="3.0.0", zip_bytes=b"zip"), zip_sha256="11" * 32)
        with nuvem.SessionLocal() as db, self.assertRaises(ValueError):
            self.ar.publicar(db, ruim)

    def test_central_mostra_e_muda(self):
        from backend import central_fornecedor as central
        with nuvem.SessionLocal() as db:
            self.ar.publicar(db, pacote(versao="2.0.0"))
        http = TestClient(nuvem.app, base_url="https://testserver")
        self.addCleanup(http.close)
        with patch.dict(os.environ, {"PDV_CENTRAL_EMAIL": ""}):
            csrf = http.post("/v1/fornecedor/login", json={"credencial": "token-de-teste"},
                             headers={"X-Central-Login": "1"}).json()["csrf"]
        cab = {"X-Central-CSRF": csrf}
        r = http.post("/v1/fornecedor/atualizacoes/piloto", json={"lojas": "CASA-VERDE"}, headers=cab)
        self.assertEqual(r.json()["piloto"], ["CASA-VERDE"])
        r = http.post("/v1/fornecedor/atualizacoes/liberacao",
                      json={"edicao": "willpdv", "versao": "2.0.0", "situacao": "piloto"}, headers=cab)
        self.assertEqual(r.status_code, 200, r.text)
        ver = http.get("/v1/fornecedor/atualizacoes/liberacao").json()
        self.assertEqual(ver["piloto"], ["CASA-VERDE"])
        self.assertEqual(ver["edicoes"][0]["versoes"][0]["situacao"], "piloto")
        self.assertIsInstance(ver["lojas"], list)
        self.assertEqual(TestClient(nuvem.app).get("/v1/fornecedor/atualizacoes/liberacao").status_code, 401)
        with nuvem.SessionLocal() as db:
            db.query(central.SessaoFornecedor).delete()
            db.commit()


if __name__ == "__main__":
    unittest.main()


class TesteSemJanelaPreta(unittest.TestCase):
    """Durante a atualização não aparece console (o "ping" da espera); aparece o aviso "Atualizando…"."""

    def test_espera_e_aviso_sem_console(self):
        import subprocess
        with tempfile.TemporaryDirectory() as raiz:
            pasta = Path(raiz)
            abrir = Mock()
            tarefa.iniciar_espera(pasta, "abc123def4567890", pasta / "Prog", "WillPDV.exe", "Will Adega", "1.14.35",
                                  abrir=abrir)
            self.assertEqual(abrir.call_count, 2)
            for chamada in abrir.call_args_list:
                flags = chamada.kwargs["creationflags"]
                self.assertEqual(flags & 0x00000008, 0)                    # DETACHED_PROCESS abria janela no ping
                self.assertEqual(flags, tarefa.SEM_JANELA)
            self.assertEqual(abrir.call_args_list[1].args[0][0], "powershell")
            self.assertIn("-WindowStyle", abrir.call_args_list[1].args[0])
            aviso = (pasta / "aviso-abc123def4567890.ps1").read_text(encoding="utf-8-sig")
            self.assertIn("Atualizando o Will Adega", aviso)
            self.assertIn("Versão 1.14.35", aviso)
            self.assertIn(str(tarefa.arquivo_resultado(pasta, "abc123def4567890")), aviso)
            self.assertIn("Marquee", aviso)
            self.assertTrue((pasta / "esperar-abc123def4567890.cmd").is_file())
            if os.name == "nt":
                getattr(subprocess, "CREATE_NO_WINDOW")                   # existe no Windows

    def test_aspas_no_titulo_nao_quebram_o_script(self):
        aviso = tarefa.script_aviso(Path("C:/x"), "abc123def4567890", "Bar d'Ouro", "1.0.0")
        self.assertIn("Bar d''Ouro", aviso)

    @unittest.skipUnless(os.name == "nt", "PowerShell só no Windows")
    def test_powershell_entende_o_script(self):
        import subprocess
        with tempfile.TemporaryDirectory() as raiz:
            arquivo = Path(raiz) / "aviso.ps1"
            arquivo.write_text(tarefa.script_aviso(Path(raiz), "abc123def4567890", "WillPDV", "1.0.0"),
                               encoding="utf-8-sig")
            r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                                f"$null = [ScriptBlock]::Create((Get-Content -Raw -LiteralPath '{arquivo}')); 'ok'"],
                               capture_output=True, text=True, timeout=120)
            self.assertIn("ok", r.stdout, r.stderr)
