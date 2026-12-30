"""Janela nova do copiloto no caixa: escolha da IA, texto formatado, anexos, conversas guardadas e a permissão do
operador (o que ele alcança vai para a nuvem e é conferido de novo antes do Confirmar). A nuvem é simulada."""
import base64
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from src.core.erros import ErroNegocio, ErroPermissao
from src.ui_qt.copiloto_texto import formatar
from tests.test_painel_dono import BaseNuvem

DUAS_IAS = {"nome": "Copiloto Adega", "ativo": True, "restantes": 10, "ia_padrao": "claude",
            "ias": [{"id": "claude", "nome": "Claude", "audio": True, "pdf": True, "descricao": "Mais preciso."},
                    {"id": "gemini", "nome": "Gemini", "audio": True, "pdf": True, "descricao": "Entende áudio."}]}


def proposta(tipo="cadastro.salvar", dados=None, **extra):
    dados = {"entidade": "produtos", "id": 1, "valores": {"preco_cent": 550}} if dados is None else dados
    return {"id": "P1", "loja": "ADEGA-1", "titulo": "Alterar SKOL", "linhas": ["SKOL: preço: R$ 5,00 → R$ 5,50"],
            "comandos": [{"tipo": tipo, "dados": dados, "resumo": "x"}], "assinatura": "assinada", **extra}


class TesteTextoFormatado(unittest.TestCase):
    def test_negrito_lista_e_tabela_viram_html_e_o_que_a_ia_escreve_e_escapado(self):
        html = formatar("**Total**: R$ 10,00 e *atenção* no `codigo`\n\n- um\n- dois\n\n1. primeiro\n\n"
                        "| Hora | Total |\n|---|---|\n| 18h | R$ 5,00 |\n\n# Título\n```\na < b\n```")
        self.assertIn("<b>Total</b>", html)
        self.assertIn("<i>atenção</i>", html)
        self.assertIn(">codigo</span>", html)
        self.assertIn("<ul", html)
        self.assertIn("<li>dois</li>", html)
        self.assertIn("<ol", html)
        self.assertIn("<th", html)
        self.assertIn("<td>R$ 5,00</td>", html)
        self.assertNotIn("---", html)                                   # a linha divisória da tabela some
        self.assertIn("<b>Título</b>", html)
        self.assertIn("a &lt; b", html)

    def test_marca_escrita_pela_ia_aparece_como_texto(self):
        html = formatar('<img src="file:///c:/x.png"> <a href="http://x">clique</a> <script>x</script> | <b>a</b> |')
        for marca in ("<img", "<a ", "<script", "<b>a</b>"):
            self.assertNotIn(marca, html, marca)
        self.assertIn("&lt;img", html)
        self.assertNotIn("<img", formatar("| <img src=x> |\n|---|\n| <img src=y> |"))
        self.assertNotIn("<img", formatar("- <img src=x>\n**<img src=y>** `<img src=z>`"))

    def test_conta_com_asterisco_nao_vira_italico_e_texto_enorme_e_cortado(self):
        self.assertNotIn("<i>", formatar("2 * 3 * 4 = 24"))
        self.assertEqual(formatar(""), "")
        self.assertLess(len(formatar("a" * 200_000)), 45_000)


class BaseJanela(BaseNuvem):
    def setUp(self):
        super().setUp()
        from PySide6.QtWidgets import QApplication
        from src.controllers.contexto import Contexto
        QApplication.instance() or QApplication([])
        self.ctx = Contexto(self.banco)
        self.ctx.operador = self.ctx.acesso.operador(self.operador_adm())
        self.banco.cfg_set("api_url", "https://nuvem.exemplo/v1/sincronizar")
        self.banco.cfg_set("api_token", "token-da-loja")
        self.rodadas = []

    def nivel(self, nivel: int):
        """Troca o nível do operador logado (cadastro de produtos pede 2; configurações pedem 4)."""
        self.banco.executar("UPDATE operadores SET nivel = ? WHERE id = ?", (nivel, self.operador_adm()))
        self.ctx.operador = self.ctx.acesso.operador(self.operador_adm())

    def abrir(self, info=None, **nuvem):
        """A janela com a nuvem simulada: `nuvem` troca funções de `src.sync.copiloto` (mensagem, confirmar...)."""
        from src.ui_qt import copiloto as tela
        self.tela = tela
        simuladas = {"info": mock.Mock(return_value=info or DUAS_IAS),
                     **{nome: valor if isinstance(valor, mock.Mock) else mock.Mock(return_value=valor)
                        for nome, valor in nuvem.items()}}
        for nome, simulada in simuladas.items():
            remendo = mock.patch.object(tela.nuvem, nome, simulada)
            remendo.start()
            self.addCleanup(remendo.stop)
        self.nuvem = simuladas

        def executar(tarefa):
            self.rodadas.append(tarefa.nome)
            tarefa.run()

        janela = tela.JanelaCopiloto(self.ctx, None, executar)
        self.addCleanup(janela.deleteLater)
        return janela

    def botoes(self, janela, texto):
        from PySide6.QtWidgets import QPushButton
        return [b for b in janela.area.findChildren(QPushButton) if b.text() == texto and not b.isHidden()]

    def textos(self, janela, nome):
        from PySide6.QtWidgets import QLabel
        return [r.text() for r in janela.area.findChildren(QLabel, nome)]


class TesteDuasIas(BaseJanela):
    def test_seletor_manda_a_ia_escolhida_e_lembra_na_proxima_abertura(self):
        resposta = {"texto": "**Pronto**", "propostas": [], "ia": "gemini", "conversa": {"id": 7, "titulo": "x"}}
        janela = self.abrir(mensagem=resposta)
        self.assertFalse(janela.quadro_ias.isHidden())
        self.assertEqual([(b.text(), b.isChecked()) for b in janela.grupo_ias.buttons()],
                         [("Claude", True), ("Gemini", False)])
        self.assertIn("Mais preciso", janela.situacao.text())
        janela.escolher_ia("gemini")
        self.assertIn("Entende áudio", janela.situacao.text())
        janela.campo.setPlainText("como está o caixa?")
        self.assertTrue(janela.mandar())
        pedido = self.nuvem["mensagem"].call_args.kwargs
        self.assertEqual((pedido["ia"], pedido["conversa"], pedido["formatado"]), ("gemini", None, True))
        # O número do operador vai no cabeçalho: a nuvem guarda as conversas de cada um separadas.
        self.assertEqual(self.nuvem["mensagem"].call_args.args[1]["X-PDV-Operador"], str(self.operador_adm()))
        self.assertEqual(self.nuvem["info"].call_args.args[1]["X-PDV-Operador"], str(self.operador_adm()))
        self.assertEqual(janela.conversa, 7)                              # a nuvem guardou: a próxima continua nela
        self.assertEqual(janela.resto.text(), "9 restantes no mês")
        self.assertIn("<b>Pronto</b>", self.textos(janela, "copiloto_dele")[-1])     # a resposta sai formatada
        self.assertIn("Gemini", self.textos(janela, "legenda"))            # quem respondeu
        janela.campo.setPlainText("e as vendas?")
        janela.mandar()
        self.assertEqual(self.nuvem["mensagem"].call_args.kwargs["conversa"], 7)
        self.assertEqual(self.banco.cfg("copiloto_ia"), "gemini")
        outra = self.abrir()
        self.assertEqual(outra.ia, "gemini")

    def test_uma_ia_so_nao_mostra_seletor_e_ia_que_saiu_da_nuvem_nao_fica_lembrada(self):
        self.banco.cfg_set("copiloto_ia", "gemini")
        janela = self.abrir(info={**DUAS_IAS, "ias": DUAS_IAS["ias"][:1]})
        self.assertTrue(janela.quadro_ias.isHidden())
        self.assertEqual(janela.ia, "claude")
        self.assertTrue(janela.situacao.text().startswith("Claude. "))

    def test_nuvem_antiga_sem_lista_de_ias_continua_conversando(self):
        janela = self.abrir(info={"nome": "Copiloto", "ativo": True, "restantes": 3},
                            mensagem={"texto": "oi", "propostas": []})
        janela.campo.setPlainText("oi")
        self.assertTrue(janela.mandar())
        self.assertEqual(self.nuvem["mensagem"].call_args.kwargs["ia"], "")
        self.assertEqual(janela.conversa, None)

    def test_sugestao_preenche_o_campo_e_some_quando_a_conversa_comeca(self):
        janela = self.abrir(mensagem={"texto": "ok", "propostas": []})
        self.assertEqual(len(self.botoes(janela, "Vendas por hora de hoje")), 1)
        janela.sugerir("Na dose de , pergunte qual energético vai e dê baixa no escolhido")
        self.assertEqual(janela.campo.textCursor().position(), len("Na dose de "))
        janela.sugerir("Vendas por hora de hoje")
        janela.mandar()
        self.assertEqual(self.botoes(janela, "Vendas por hora de hoje"), [])
        janela.nova_conversa()
        self.assertEqual(len(self.botoes(janela, "Vendas por hora de hoje")), 1)
        self.assertEqual((janela.mensagens, janela.conversa), ([], None))


class TestePermissao(BaseJanela):
    def test_recursos_do_operador_seguem_o_nivel_dele(self):
        from src.ui_qt import copiloto as tela
        tudo = tela.recursos_do_operador(self.ctx)
        for recurso in ("cadastros", "cadastro:produtos", "cadastro:clientes", "cadastro:tipos_pagamento", "config",
                        "contas"):
            self.assertIn(recurso, tudo)
        self.assertNotIn("cadastro:operadores", tudo)                    # senha e nível de acesso: nunca pela IA
        self.nivel(2)
        gerente = tela.recursos_do_operador(self.ctx)
        self.assertIn("cadastro:produtos", gerente)
        self.assertIn("contas", gerente)
        self.assertNotIn("config", gerente)                              # configurações pedem nível 4
        self.ctx.operador = None
        self.assertEqual(tela.recursos_do_operador(self.ctx), [])

    def test_a_janela_manda_os_recursos_e_nao_confirma_o_que_o_operador_nao_pode(self):
        self.nivel(2)
        mudar_config = proposta("config.salvar", {"valores": {"usar_mesas": "N"}}, titulo="Configuração: mesas")
        janela = self.abrir(mensagem={"texto": "Preparei.", "propostas": [mudar_config, proposta()]},
                            confirmar={"comandos": [{}]})
        janela.campo.setPlainText("desligue as mesas e suba a skol")
        janela.mandar()
        recursos = self.nuvem["mensagem"].call_args.kwargs["recursos"]
        self.assertIn("cadastro:produtos", recursos)
        self.assertNotIn("config", recursos)
        primeiro, segundo = self.botoes(janela, "Confirmar")
        primeiro.click()                                                  # configuração: o operador não alcança
        self.nuvem["confirmar"].assert_not_called()
        self.assertTrue(any("nível de acesso" in t for t in self.textos(janela, "legenda")))
        self.assertTrue(primeiro.isEnabled())                             # um gerente pode entrar e confirmar depois
        segundo.click()                                                   # preço de produto: pode
        self.nuvem["confirmar"].assert_called_once()
        self.assertEqual(self.nuvem["confirmar"].call_args.args[2], proposta())

    def test_cada_tipo_de_alteracao_pede_o_modulo_da_tela_que_faria_a_mesma_coisa(self):
        from src.ui_qt import copiloto as tela
        self.nivel(2)
        for permitida in (proposta(), proposta("estoque.movimento", {}), proposta("produto.dose", {}),
                          proposta("produtos.importar", {}), proposta("conta.incluir", {}), proposta("conta.quitar", {}),
                          proposta("cadastro.excluir", {"entidade": "clientes", "id": 3})):
            tela.exigir_para_confirmar(self.ctx, permitida)
        for negada in (proposta("config.salvar", {"valores": {}}),
                       proposta("cadastro.salvar", {"entidade": "operadores", "valores": {"nivel": 9}}),
                       proposta("cadastro.salvar", {"entidade": "nao_existe", "valores": {}}),
                       proposta("vendas.caderno", {}), proposta("tipo.novo", {})):
            with self.assertRaises(ErroPermissao, msg=negada["comandos"][0]["tipo"]):
                tela.exigir_para_confirmar(self.ctx, negada)
        self.nivel(1)                                                     # clientes pedem 1; produtos pedem 2
        tela.exigir_para_confirmar(self.ctx, proposta("cadastro.salvar", {"entidade": "clientes", "valores": {}}))
        with self.assertRaises(ErroPermissao):
            tela.exigir_para_confirmar(self.ctx, proposta())
        self.ctx.operador = None
        with self.assertRaises(ErroPermissao):
            tela.exigir_para_confirmar(self.ctx, proposta())


class TesteAnexos(BaseJanela):
    def setUp(self):
        super().setUp()
        self.pasta = Path(tempfile.mkdtemp())
        (self.pasta / "nota.pdf").write_bytes(b"%PDF-1.4\n" + b"0" * 50)
        (self.pasta / "falso.pdf").write_bytes(b"isto nao e um pdf")
        (self.pasta / "pedido.mp3").write_bytes(b"ID3" + b"0" * 50)
        (self.pasta / "planilha.xlsx").write_bytes(b"PK")
        (self.pasta / "grande.pdf").write_bytes(b"%PDF" + b"0" * 4_000_100)

    def test_pdf_e_audio_vao_na_mensagem_e_o_que_a_nuvem_recusaria_nem_sai_do_caixa(self):
        janela = self.abrir(mensagem={"texto": "Li.", "propostas": [], "ouvido": "sobe a skol"})
        self.assertEqual(janela.anexar([str(self.pasta / "falso.pdf")]), 0)
        self.assertIn("não é um PDF", janela.situacao.text())
        self.assertEqual(janela.anexar([str(self.pasta / "planilha.xlsx")]), 0)
        self.assertIn("Aceito foto, PDF ou áudio", janela.situacao.text())
        self.assertEqual(janela.anexar([str(self.pasta / "grande.pdf")]), 0)
        self.assertIn("até 4 MB", janela.situacao.text())
        self.assertEqual(janela.anexar([str(self.pasta / "nota.pdf"), str(self.pasta / "pedido.mp3")]), 2)
        self.assertEqual(janela.anexar([str(self.pasta / "nota.pdf")]), 2)
        self.assertIn("Um PDF por mensagem", janela.situacao.text())
        self.assertFalse(janela.quadro_anexos.isHidden())
        self.assertTrue(janela.mandar())                                   # sem texto: o anexo basta
        mandada = self.nuvem["mensagem"].call_args.args[2][-1]
        self.assertEqual(mandada["texto"], "Ouça o áudio e atenda ao pedido.")
        self.assertEqual([a["tipo"] for a in mandada["arquivos"]], ["application/pdf", "audio/mp3"])
        self.assertEqual(set(mandada["arquivos"][0]), {"tipo", "dados"})    # o nome do arquivo não sobe
        self.assertTrue(base64.b64decode(mandada["arquivos"][0]["dados"]).startswith(b"%PDF"))
        self.assertEqual((janela.arquivos, janela.fotos), ([], []))
        self.assertTrue(janela.quadro_anexos.isHidden())
        self.assertEqual(janela.mensagens[0]["arquivos"], [{}])            # respondida: o anexo sai da memória
        self.assertIn("📄 PDF · 🎤 áudio", self.textos(janela, "copiloto_meu")[-1])
        self.assertTrue(any("Entendi: sobe a skol" in t for t in self.textos(janela, "legenda")))

    def test_audio_so_entra_quando_a_ia_escolhida_ouve(self):
        sem_audio = {**DUAS_IAS, "ias": [{**DUAS_IAS["ias"][0], "audio": False}]}
        janela = self.abrir(info=sem_audio)
        self.assertEqual(janela.anexar([str(self.pasta / "pedido.mp3")]), 0)
        self.assertIn("Gemini", janela.situacao.text())
        outra = self.abrir()
        self.assertEqual(outra.anexar([str(self.pasta / "pedido.mp3")]), 1)
        outra._tirar_anexo(outra.arquivos, 0)
        self.assertEqual(outra.arquivos, [])

    def test_imagem_colada_vira_foto_e_o_limite_de_fotos_vale(self):
        from PySide6.QtGui import QGuiApplication, QImage
        janela = self.abrir()
        imagem = QImage(2000, 1000, QImage.Format.Format_RGB32)
        imagem.fill(0x336699)
        QGuiApplication.clipboard().setImage(imagem)
        self.assertTrue(janela.colar_imagem())
        reduzida = QImage.fromData(base64.b64decode(janela.fotos[0]["dados"]))
        self.assertEqual((reduzida.width(), reduzida.height()), (1280, 640))
        for _ in range(4):
            janela.colar_imagem()
        self.assertEqual(len(janela.fotos), self.tela.MAX_FOTOS)
        QGuiApplication.clipboard().setText("só texto")
        self.assertFalse(janela.colar_imagem())                           # texto segue o colar normal do campo


class TesteConversasGuardadas(BaseJanela):
    GUARDADA = {"id": 7, "titulo": "skol mais cara", "mensagens": [
        {"papel": "usuario", "texto": "sobe a skol", "anexos": {"fotos": 2}},
        {"papel": "copiloto", "texto": "**Preparei.**", "ia": "claude",
         "propostas": [proposta(situacao="Confirmado: o caixa aplica em instantes."), proposta(assinatura="aberta")]}]}
    LISTA = [{"id": 7, "titulo": "skol mais cara", "atualizado_em": "2026-12-30 11:42:10"},
             {"id": 5, "titulo": "dose do red label", "atualizado_em": "2026-12-29 22:05:00"}]

    def test_lista_abre_continua_e_apaga(self):
        janela = self.abrir(conversas=self.LISTA, abrir_conversa=self.GUARDADA, apagar_conversa={"ok": True},
                            mensagem={"texto": "ok", "propostas": [], "conversa": {"id": 7, "titulo": "x"}})
        janela.mostrar_conversas()
        self.assertEqual(janela.paginas.currentIndex(), 1)
        self.assertEqual([janela.lista_conversas.item(i).text() for i in range(2)],
                         ["skol mais cara\n30/12 11:42", "dose do red label\n29/12 22:05"])
        self.assertTrue(janela.abrir_conversa())                           # a primeira já vem escolhida
        self.assertEqual(self.nuvem["abrir_conversa"].call_args.args[2], 7)
        self.assertEqual(janela.paginas.currentIndex(), 0)
        self.assertEqual(janela.conversa, 7)
        self.assertEqual(janela.mensagens, [{"papel": "usuario", "texto": "sobe a skol"},
                                            {"papel": "copiloto", "texto": "**Preparei.**"}])
        self.assertIn("📷 2 foto(s)", self.textos(janela, "copiloto_meu")[0])
        self.assertEqual(len(self.botoes(janela, "Confirmar")), 1)         # o cartão já confirmado volta sem botões
        self.assertTrue(any("Confirmado" in t for t in self.textos(janela, "legenda")))
        janela.campo.setPlainText("e a brahma?")
        janela.mandar()
        pedido = self.nuvem["mensagem"].call_args
        self.assertEqual(pedido.kwargs["conversa"], 7)
        self.assertEqual([m["papel"] for m in pedido.args[2]], ["usuario", "copiloto", "usuario"])
        self.assertTrue(janela.apagar_conversa(7, confirmar=True))
        self.assertEqual(self.nuvem["apagar_conversa"].call_args.args[2], 7)
        self.assertEqual((janela.conversa, janela.mensagens), (None, []))  # era a conversa aberta: a tela zera
        self.assertFalse(janela.apagar_conversa(5, confirmar=False))
        self.assertEqual(self.nuvem["apagar_conversa"].call_count, 1)

    def test_descartar_avisa_a_nuvem_e_confirmar_leva_a_conversa(self):
        resposta = {"texto": "Preparei.", "propostas": [proposta(), proposta(assinatura="outra")],
                    "conversa": {"id": 9, "titulo": "x"}}
        janela = self.abrir(mensagem=resposta, descartar={"ok": True}, confirmar={"comandos": [{}]})
        janela.campo.setPlainText("sobe a skol")
        janela.mandar()
        self.botoes(janela, "Descartar")[0].click()
        self.assertEqual(self.nuvem["descartar"].call_args.args[2:], (9, "assinada"))
        self.botoes(janela, "Confirmar")[0].click()
        self.assertEqual(self.nuvem["confirmar"].call_args.kwargs, {"conversa": 9})
        self.assertEqual(self.botoes(janela, "Confirmar"), [])
        self.assertEqual(self.rodadas, ["info", "mensagem", "descartar", "confirmar:2"])

    def test_lista_vazia_e_erro_da_nuvem_aparecem_na_tela(self):
        janela = self.abrir(conversas=[])
        janela.mostrar_conversas()
        self.assertIn("Nenhuma conversa", janela.aviso_conversas.text())
        self.assertFalse(janela.btn_abrir.isEnabled())
        self.assertFalse(janela.abrir_conversa())
        self.nuvem["conversas"].side_effect = ErroNegocio("Sem conexão com a nuvem agora.")
        janela.mostrar_conversas()
        self.assertIn("Sem conexão", janela.aviso_conversas.text())


class TesteErros(BaseJanela):
    def test_erro_mostra_tentar_de_novo_e_reenvia_a_mesma_pergunta(self):
        envio = mock.Mock(side_effect=[ErroNegocio("A IA respondeu com erro (529). Tente de novo."),
                                       {"texto": "Agora foi.", "propostas": []}])
        janela = self.abrir(mensagem=envio)
        janela.campo.setPlainText("vendas de hoje")
        janela.mandar()
        self.assertIn("529", self.textos(janela, "copiloto_erro")[0])
        self.assertTrue(janela.enviar.isEnabled())
        self.botoes(janela, "Tentar de novo")[0].click()
        self.assertEqual(envio.call_count, 2)
        self.assertEqual(envio.call_args.args[2], [{"papel": "usuario", "texto": "vendas de hoje"}])   # sem repetir
        self.assertEqual(self.textos(janela, "copiloto_erro"), [])
        self.assertEqual([m["papel"] for m in janela.mensagens], ["usuario", "copiloto"])
        self.assertFalse(janela.tentar_de_novo())                          # a última já é do copiloto

    def test_resposta_que_chega_depois_de_uma_conversa_nova_e_ignorada(self):
        guardadas = []
        janela = self.abrir()
        janela._executar = guardadas.append                                # a rede "demora": nada roda agora
        janela.campo.setPlainText("pergunta antiga")
        janela.mandar()
        janela.nova_conversa()
        self.nuvem["mensagem"] = mock.Mock(return_value={"texto": "resposta atrasada", "propostas": [proposta()]})
        with mock.patch.object(self.tela.nuvem, "mensagem", self.nuvem["mensagem"]):
            guardadas[0].funcao = self.tela.nuvem.mensagem
            guardadas[0].run()
        self.assertEqual(janela.mensagens, [])
        self.assertEqual(self.botoes(janela, "Confirmar"), [])
        self.assertTrue(janela.enviar.isEnabled())

    def test_copiloto_desligado_na_loja_trava_a_janela_com_o_motivo(self):
        janela = self.abrir(info={"nome": "Copiloto", "ativo": False, "motivo": "O copiloto não está contratado nesta loja."})
        self.assertIn("não está contratado", janela.situacao.text())
        for controle in (janela.enviar, janela.campo, janela.foto, janela.btn_conversas):
            self.assertFalse(controle.isEnabled())
        self.assertFalse(janela.mandar())
        self.assertEqual(self.botoes(janela, "Vendas por hora de hoje"), [])  # sem sugestão para o que não funciona


class TesteClienteDaNuvem(unittest.TestCase):
    class Resposta:
        def __init__(self, dados, codigo=200):
            self.status_code, self._dados = codigo, dados

        def json(self):
            return self._dados

    def test_rotas_novas_e_o_corpo_da_mensagem(self):
        from src.sync import copiloto as cli
        http = mock.Mock()
        http.post.return_value = self.Resposta({"texto": "ok", "propostas": []})
        cabecalho = {"Authorization": "Bearer x"}
        antiga = {"papel": "usuario", "texto": "veja", "imagens": [{"tipo": "image/jpeg", "dados": "A"}],
                  "arquivos": [{"tipo": "application/pdf", "dados": "B"}]}
        nova = {"papel": "usuario", "texto": "e este", "arquivos": [{"tipo": "audio/mp3", "dados": "C"}]}
        cli.mensagem("https://n", cabecalho, [antiga, {"papel": "copiloto", "texto": "vi"}, nova], http, ia="gemini",
                     conversa=None, recursos=["cadastros", "contas"], formatado=True)
        corpo = http.post.call_args.kwargs["json"]
        self.assertEqual(corpo["mensagens"][0], {"papel": "usuario", "texto": "veja", "imagens": [{}], "arquivos": [{}]})
        self.assertEqual(corpo["mensagens"][2]["arquivos"], [{"tipo": "audio/mp3", "dados": "C"}])
        self.assertEqual({k: corpo[k] for k in ("ia", "formato", "conversa", "recursos")},
                         {"ia": "gemini", "formato": "markdown", "conversa": None, "recursos": ["cadastros", "contas"]})
        cli.confirmar("https://n", cabecalho, {"id": "P1"}, http, conversa=7)
        self.assertEqual(http.post.call_args.kwargs["json"], {"proposta": {"id": "P1"}, "conversa": 7})
        cli.confirmar("https://n", cabecalho, {"id": "P1"}, http)
        self.assertEqual(http.post.call_args.kwargs["json"], {"proposta": {"id": "P1"}})
        cli.descartar("https://n", cabecalho, 7, "assinada", http)
        self.assertEqual((http.post.call_args.args[0], http.post.call_args.kwargs["json"]),
                         ("https://n/v1/copiloto/descartar", {"conversa": 7, "assinatura": "assinada"}))
        cli.apagar_conversa("https://n", cabecalho, 7, http)
        self.assertEqual((http.post.call_args.args[0], http.post.call_args.kwargs["json"]),
                         ("https://n/v1/copiloto/conversas/apagar", {"id": 7}))
        http.get.return_value = self.Resposta({"conversas": [{"id": 7, "titulo": "x"}, "lixo"]})
        self.assertEqual(cli.conversas("https://n", cabecalho, http), [{"id": 7, "titulo": "x"}])
        self.assertEqual(http.get.call_args.args[0], "https://n/v1/copiloto/conversas")
        http.get.return_value = self.Resposta({"id": 7, "mensagens": []})
        self.assertEqual(cli.abrir_conversa("https://n", cabecalho, 7, http)["id"], 7)
        self.assertEqual(http.get.call_args.args[0], "https://n/v1/copiloto/conversas/7")
        http.get.return_value = self.Resposta({"detail": "Conversa não encontrada."}, 404)
        with self.assertRaises(ErroNegocio):
            cli.abrir_conversa("https://n", cabecalho, 99, http)


if __name__ == "__main__":
    unittest.main()
