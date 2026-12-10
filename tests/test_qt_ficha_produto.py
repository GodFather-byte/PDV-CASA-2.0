"""Telas reais da ficha do produto: aba Composição no cadastro, pergunta do caixa na venda, criar dose e copiar."""
from uuid import uuid4

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QDialog, QPushButton

from src.controllers.opcoes_produto_controller import OpcoesProdutoController
from src.ui_qt.cadastros import FormularioCadastro, JanelaCadastro
from src.ui_qt.ficha_produto import (DialogoAcharProduto, DialogoCopiarFicha, EditorFicha, FormularioDose, qtd_texto)
from src.ui_qt.opcoes_produto import DialogoCadastroOpcoes, DialogoEscolherOpcoes
from tests.test_qt_app import BaseQt


class BaseFichaQt(BaseQt):
    def setUp(self):
        super().setUp()
        self.admin()
        self.sub = self.banco.valor("SELECT id FROM subgrupos LIMIT 1")
        self.un = self.banco.valor("SELECT id FROM unidades WHERE abreviatura = 'UN'")
        self.garrafa = self.produto("BLACK LABEL 1L", "180,00", estoque=10, custo=10000)
        self.rb = self.produto("RED BULL TRADICIONAL", "12,00", estoque=5, custo=600)
        self.tropical = self.produto("RED BULL TROPICAL", "12,00", estoque=0, custo=600)
        self.opcoes = OpcoesProdutoController(self.banco)

    def produto(self, nome, preco, estoque=None, custo=0):
        pid = self.ctx.cadastros.salvar("produtos", {
            "codigo": self.ctx.cadastros.proximo_codigo_produto(), "nome": nome, "preco_cent": preco,
            "subgrupo_id": self.sub, "unidade_id": self.un, "controla_estoque": "S" if estoque is not None else "N"})
        self.banco.executar("UPDATE produtos SET qt_atual = ?, ult_preco_cent = ? WHERE id = ?", (estoque or 0, custo, pid))
        return pid

    def linha(self, pid):
        return next(p for p in self.ctx.produtos.achar_no_cadastro("") if p["id"] == pid)

    def energetico(self, produto_id, minimo=1):
        ids = [str(uuid4()) for _ in range(3)]
        self.opcoes.salvar(produto_id, [{"id": str(uuid4()), "nome": "Energético", "minimo": minimo, "maximo": 1, "opcoes": [
            {"id": ids[0], "nome": "Red Bull", "preco_cent": 0, "produto_id": self.rb, "quantidade": 1},
            {"id": ids[1], "nome": "Red Bull Tropical", "preco_cent": 200, "produto_id": self.tropical},
            {"id": ids[2], "nome": "Sem energético", "preco_cent": 0}]}])
        return ids


class TesteAbaComposicao(BaseFichaQt):
    def test_produto_novo_ja_nasce_com_composicao_e_pergunta(self):
        formulario = self.janela(FormularioCadastro(self.ctx, "produtos"))
        formulario.campos["subgrupo_id"].setCurrentIndex(1)
        formulario.campos["unidade_id"].setCurrentIndex(1)
        formulario.campos["nome"].setText("DOSE BLACK")
        formulario.campos["preco_cent"].setText("35,00")
        aba = formulario.editor_ficha
        self.assertEqual(formulario.abas.tabText(formulario.abas.indexOf(aba)), "Composição")
        linha = aba.incluir_item(self.linha(self.garrafa), 0.05)
        self.assertIsNone(aba.incluir_item(self.linha(self.garrafa), 1))          # o mesmo produto não entra duas vezes
        grupo = aba.escolhas.adicionar_grupo()
        grupo[2].setText("Energético")
        tabela = grupo[-1]
        aba.escolhas.opcao_do_estoque(tabela, self.linha(self.rb))
        sem = aba.escolhas._linha(tabela)
        tabela.item(sem, 0).setText("Sem energético")
        self.assertEqual(aba.itens.item(linha, 3).text(), "R$ 5,00")
        self.assertIn("Custo dos itens fixos: R$ 5,00", aba.resumo.text())
        self.assertIn("escolha mais cara: R$ 6,00", aba.resumo.text())
        self.assertIn("lucro R$ 24,00", aba.resumo.text())
        self.assertIn("custo pela composição R$ 11,00", formulario.lbl_lucro.text())    # o cabeçalho usa o mesmo custo
        formulario.margem_desejada.setText("50")
        formulario._sugerir_preco()
        self.assertEqual(formulario.campos["preco_cent"].text(), "22,00")
        formulario.campos["preco_cent"].setText("35,00")
        formulario.salvar()
        self.assertEqual(formulario.result(), QDialog.DialogCode.Accepted, formulario.mensagem.text())
        ficha = self.ctx.produtos.ficha(formulario.id_)
        self.assertEqual([(i["insumo_id"], i["quantidade"]) for i in ficha["itens"]], [(self.garrafa, 0.05)])
        self.assertEqual([(o["nome"], o.get("produto_id")) for o in ficha["grupos"][0]["opcoes"]],
                         [("Red Bull Tradicional", self.rb), ("Sem energético", None)])
        self.assertEqual((ficha["grupos"][0]["minimo"], ficha["grupos"][0]["maximo"]), (1, 1))

    def test_abrir_e_salvar_sem_mexer_nao_muda_a_fracao_nem_as_escolhas(self):
        dose = self.ctx.produtos.criar_dose(self.garrafa, 750, 50, 3500)        # 50/750 = 0,0667: 4 casas
        ids = self.energetico(dose)
        formulario = self.janela(FormularioCadastro(self.ctx, "produtos", dose))
        self.assertEqual(formulario.editor_ficha.itens.item(0, 1).text(), "0,0667")
        logs = lambda: self.banco.valor("SELECT COUNT(*) FROM log_eventos WHERE evento = 'produto_composicao'", (), 0)
        antes = logs()
        formulario.salvar()
        self.assertEqual(formulario.result(), QDialog.DialogCode.Accepted, formulario.mensagem.text())
        self.assertEqual(logs(), antes)                                # aba que não mudou não regrava nada
        self.assertEqual(self.ctx.produtos.composicao(dose)[0]["quantidade"], 0.0667)
        self.assertEqual([o["id"] for o in self.opcoes.grupos(dose)[0]["opcoes"]], ids)

    def test_erro_na_aba_avisa_e_nao_grava_pela_metade(self):
        dose = self.ctx.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        formulario = self.janela(FormularioCadastro(self.ctx, "produtos", dose))
        aba = formulario.editor_ficha
        aba.itens.item(0, 1).setText("0,06")
        grupo = aba.escolhas.adicionar_grupo()                         # pergunta sem nome e sem opção: inválida
        formulario.salvar()
        self.assertNotEqual(formulario.result(), QDialog.DialogCode.Accepted)
        self.assertIn("Produto salvo, mas a composição não", formulario.mensagem.text())
        self.assertIs(formulario.abas.currentWidget(), aba)
        self.assertEqual(self.ctx.produtos.composicao(dose)[0]["quantidade"], 0.05)
        aba.escolhas._remover_grupo(grupo)
        aba.itens.item(0, 1).setText("abc")
        formulario.salvar()
        self.assertIn("Quantidade inválida em 'BLACK LABEL 1L'", formulario.mensagem.text())
        aba.itens.item(0, 1).setText("0,06")
        formulario.salvar()
        self.assertEqual(formulario.result(), QDialog.DialogCode.Accepted, formulario.mensagem.text())
        self.assertEqual(self.ctx.produtos.composicao(dose)[0]["quantidade"], 0.06)

    def test_duplicar_abre_um_produto_novo_igual_com_composicao_e_perguntas(self):
        dose = self.ctx.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        self.banco.executar("UPDATE produtos SET cbarra = '7891000000017', texto_sugestao = 'Acompanha gelo' WHERE id = ?", (dose,))
        ids = self.energetico(dose)
        formulario = self.janela(FormularioCadastro(self.ctx, "produtos", modelo=dose))
        self.assertIn("cópia de DOSE BLACK LABEL 1L", formulario.windowTitle())
        self.assertEqual((formulario.campos["preco_cent"].text(), formulario.campos["cbarra"].text(),
                          formulario.campos["texto_sugestao"].text()), ("35,00", "", "Acompanha gelo"))
        self.assertNotEqual(formulario.campos["codigo"].text(),
                            self.banco.valor("SELECT codigo FROM produtos WHERE id = ?", (dose,)))
        self.assertEqual(formulario.campos["subgrupo_id"].currentData(), self.sub)
        formulario.salvar()                                              # mesmo nome: o cadastro recusa
        self.assertNotEqual(formulario.result(), QDialog.DialogCode.Accepted)
        formulario.campos["nome"].setText("DOSE BLACK LABEL DUPLA")
        formulario.salvar()
        self.assertEqual(formulario.result(), QDialog.DialogCode.Accepted, formulario.mensagem.text())
        self.assertNotEqual(formulario.id_, dose)
        self.assertEqual([(c["insumo_id"], c["quantidade"]) for c in self.ctx.produtos.composicao(formulario.id_)],
                         [(self.garrafa, 0.05)])
        novas = self.opcoes.grupos(formulario.id_)[0]["opcoes"]
        self.assertEqual([o.get("produto_id") for o in novas], [self.rb, self.tropical, None])
        self.assertFalse({o["id"] for o in novas} & set(ids))
        self.assertEqual([o["id"] for o in self.opcoes.grupos(dose)[0]["opcoes"]], ids)      # o original não muda

    def test_copiar_de_outro_produto_enche_a_aba_com_identificadores_novos(self):
        dose = self.ctx.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        ids = self.energetico(dose)
        outra = self.produto("DOSE AVULSA", "20,00")
        aba = self.janela(EditorFicha(self.ctx, outra))
        self.assertTrue(aba.copiar_de(self.linha(dose)))
        aba.aplicar(outra)
        self.assertEqual([(c["insumo_id"], c["quantidade"]) for c in self.ctx.produtos.composicao(outra)],
                         [(self.garrafa, 0.05)])
        copiadas = self.opcoes.grupos(outra)[0]["opcoes"]
        self.assertEqual([o.get("produto_id") for o in copiadas], [self.rb, self.tropical, None])
        self.assertFalse({o["id"] for o in copiadas} & set(ids))

    def test_quem_nao_ve_custo_nao_ve_a_coluna_nem_a_conta(self):
        dose = self.ctx.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        self.ctx.pode = lambda modulo: modulo != "rel_custo"
        aba = self.janela(EditorFicha(self.ctx, dose))
        self.assertTrue(aba.itens.isColumnHidden(3))
        self.assertNotIn("R$", aba.resumo.text())

    def test_quantidade_aparece_com_as_quatro_casas_do_estoque(self):
        self.assertEqual([qtd_texto(q) for q in (1, 0.05, 0.0667, 12.5, 0)], ["1", "0,05", "0,0667", "12,5", "0"])

    def test_achador_filtra_por_nome_e_ignora_o_que_esta_fora(self):
        dialogo = self.janela(DialogoAcharProduto(self.ctx, fora=(self.rb,)))
        dialogo.busca.setText("red bull")
        self.assertEqual([dialogo.lista.item(i).data(Qt.ItemDataRole.UserRole)["id"] for i in range(dialogo.lista.count())],
                         [self.tropical])
        dialogo.confirmar()
        self.assertEqual(dialogo.produto["id"], self.tropical)
        dialogo.busca.setText("nada disso")
        self.assertIn("Nenhum produto", dialogo.mensagem.text())


class TesteEscolhasNaListaENaVenda(BaseFichaQt):
    def setUp(self):
        super().setUp()
        self.dose = self.ctx.produtos.criar_dose(self.garrafa, 1000, 50, 3500)
        self.ids = self.energetico(self.dose)

    def tecla(self, dialogo, texto, esperar=True):
        """Uma tecla do operador: o número vale quando passa o tempo sem outro número atrás."""
        chave = Qt.Key.Key_Return if texto == "\r" else Qt.Key.Key_unknown
        dialogo.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, chave, Qt.KeyboardModifier.NoModifier, texto))
        if esperar:
            dialogo._fim_da_rajada()

    def bipar(self, dialogo, codigo):
        """O leitor de código de barras: os números em rajada e o Enter no fim."""
        for numero in codigo:
            self.tecla(dialogo, numero, esperar=False)
        self.tecla(dialogo, "\r", esperar=False)

    def test_editar_preco_no_dialogo_antigo_preserva_a_baixa_do_estoque(self):
        dialogo = self.janela(DialogoCadastroOpcoes(self.ctx, self.dose))
        tabela = dialogo.grupos[0][-1]
        self.assertEqual((tabela.item(0, 2).text(), tabela.item(0, 3).text(), tabela.item(2, 2).text()),
                         ("RED BULL TRADICIONAL", "1", "não baixa estoque"))
        tabela.item(0, 1).setText("3,50")
        tabela.item(0, 3).setText("2")
        dialogo.salvar()
        self.assertEqual(dialogo.result(), QDialog.DialogCode.Accepted, dialogo.erro.text())
        opcao = self.opcoes.grupos(self.dose)[0]["opcoes"][0]
        self.assertEqual((opcao["id"], opcao["preco_cent"], opcao["produto_id"], opcao["quantidade"]),
                         (self.ids[0], 350, self.rb, 2))

    def test_ligar_e_desligar_o_estoque_de_uma_opcao(self):
        dialogo = self.janela(DialogoCadastroOpcoes(self.ctx, self.dose))
        tabela = dialogo.grupos[0][-1]
        tabela.setCurrentCell(2, 0)
        dialogo.editor.ligar(tabela, self.linha(self.rb))
        tabela.setCurrentCell(0, 0)
        dialogo.editor.desligar(tabela)
        dialogo.salvar()
        self.assertEqual([o.get("produto_id") for o in self.opcoes.grupos(self.dose)[0]["opcoes"]],
                         [None, self.tropical, self.rb])

    def test_pergunta_da_venda_mostra_saldo_e_a_tecla_ja_lanca(self):
        dialogo = self.janela(DialogoEscolherOpcoes(self.banco, self.dose))
        self.assertEqual(dialogo.windowTitle(), "Qual energético?")
        rotulos = [c.text() for _uid, c in dialogo.caixas]
        self.assertEqual(rotulos, ["1. Red Bull · 5 em estoque", "2. Red Bull Tropical · + R$ 2,00 · sem estoque",
                                   "3. Sem energético"])
        self.assertTrue(all(c.isEnabled() for _uid, c in dialogo.caixas))        # a loja vende sem saldo: só avisa
        self.tecla(dialogo, "9")                                                 # tecla sem opção: nada acontece
        self.assertNotEqual(dialogo.result(), QDialog.DialogCode.Accepted)
        self.tecla(dialogo, "1")
        self.assertEqual(dialogo.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialogo.opcoes_ids, [self.ids[0]])

    def test_bipar_a_lata_escolhe_a_opcao_e_leitura_nunca_vira_tecla(self):
        self.banco.executar("UPDATE produtos SET cbarra = '9002490100070' WHERE id = ?", (self.rb,))
        dialogo = self.janela(DialogoEscolherOpcoes(self.banco, self.dose))
        self.bipar(dialogo, "7891000315507")                 # produto que não é opção: começa com 7, 8, 9 e 1...
        self.assertNotEqual(dialogo.result(), QDialog.DialogCode.Accepted)
        self.assertEqual([c.isChecked() for _uid, c in dialogo.caixas], [False, False, False])
        self.assertIn("não é de nenhuma opção", dialogo.erro.text())
        self.bipar(dialogo, "9002490100070")                 # a lata do Red Bull: escolhe e lança
        self.assertEqual(dialogo.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(dialogo.opcoes_ids, [self.ids[0]])

    def test_numero_e_enter_rapidos_do_operador_valem_como_tecla(self):
        self.energetico(self.dose, minimo=0)                  # pergunta opcional: número marca, Enter lança
        dialogo = self.janela(DialogoEscolherOpcoes(self.banco, self.dose))
        self.tecla(dialogo, "3", esperar=False)
        self.assertEqual(dialogo._rajada, "3")
        dialogo._fim_da_rajada()
        self.assertTrue(dialogo.caixas[2][1].isChecked())
        dialogo.confirmar()
        self.assertEqual(dialogo.result(), QDialog.DialogCode.Accepted)

    def test_escolha_unica_troca_a_marcada_e_loja_sem_saldo_trava_a_opcao(self):
        self.banco.cfg_set("permitir_venda_sem_estoque", "N")
        dialogo = self.janela(DialogoEscolherOpcoes(self.banco, self.dose))
        self.assertEqual([c.isEnabled() for _uid, c in dialogo.caixas], [True, False, True])
        dialogo.caixas[0][1].setChecked(True)
        dialogo.caixas[2][1].setChecked(True)
        self.assertEqual([c.isChecked() for _uid, c in dialogo.caixas], [False, False, True])
        self.tecla(dialogo, "2")                                                 # opção travada não lança
        self.assertNotEqual(dialogo.result(), QDialog.DialogCode.Accepted)
        dialogo.confirmar()
        self.assertEqual(dialogo.opcoes_ids, [self.ids[2]])

    def test_pergunta_opcional_espera_o_enter(self):
        self.energetico(self.dose, minimo=0)
        dialogo = self.janela(DialogoEscolherOpcoes(self.banco, self.dose))
        self.assertEqual(dialogo.windowTitle(), "Adicionais e opções")
        self.tecla(dialogo, "1")
        self.assertNotEqual(dialogo.result(), QDialog.DialogCode.Accepted)
        self.assertTrue(dialogo.caixas[0][1].isChecked())
        self.tecla(dialogo, "1")                                                 # a mesma tecla desmarca
        self.assertFalse(dialogo.caixas[0][1].isChecked())

    def test_criar_dose_pela_tela_sugere_volume_e_copia_as_perguntas(self):
        red = self.produto("RED LABEL 750ML", "90,00", estoque=4, custo=6000)
        formulario = self.janela(FormularioDose(self.ctx, red))
        self.assertEqual((formulario.volume.value(), formulario.dose.value(), formulario.nome.text()),
                         (750, 50, "DOSE RED LABEL 750ML"))
        self.assertIn("15 doses por garrafa", formulario.resumo.text())
        formulario.salvar()
        self.assertIn("preço", formulario.mensagem.text())
        formulario.preco.setText("20,00")
        formulario.copiar.setCurrentIndex(formulario.copiar.findData(self.dose))
        formulario.salvar()
        self.assertEqual(formulario.result(), QDialog.DialogCode.Accepted, formulario.mensagem.text())
        self.assertEqual(self.ctx.produtos.composicao(formulario.id_)[0]["quantidade"], 0.0667)
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(formulario.id_)], ["Energético"])

    def test_copiar_para_varios_pela_tela(self):
        a, b, c = (self.produto(nome, "20,00") for nome in ("DOSE GIN", "DOSE VODKA", "AGUA"))
        dialogo = self.janela(DialogoCopiarFicha(self.ctx, self.dose))
        dialogo.salvar()
        self.assertIn("Escolha os produtos", dialogo.mensagem.text())
        dialogo.busca.setText("dose")
        dialogo.marcar_visiveis()
        self.assertEqual(sorted(dialogo.destinos()), sorted([a, b]))
        dialogo.salvar()
        self.assertEqual((dialogo.result(), dialogo.copiados), (QDialog.DialogCode.Accepted, 2))
        self.assertEqual([g["nome"] for g in self.opcoes.grupos(a)], ["Energético"])
        self.assertEqual(self.opcoes.grupos(c), [])
        self.assertEqual(self.ctx.produtos.composicao(a), [])                    # itens fixos só quando marcado

    def test_caixa_mostra_o_que_acompanha_ao_achar_o_produto(self):
        from src.ui_qt.caixa import JanelaCaixa
        self.banco.executar("UPDATE produtos SET texto_sugestao = 'Acompanha gelo  e copo' WHERE id = ?", (self.dose,))
        falsa = type("Falsa", (), {"ctx": self.ctx})()
        produto = dict(self.ctx.produtos.por_id(self.dose))
        self.assertEqual(JanelaCaixa._acompanha(falsa, produto), "Acompanha gelo e copo  ·  Energético à escolha")
        self.assertEqual(JanelaCaixa._acompanha(falsa, dict(self.ctx.produtos.por_id(self.rb))), "")

    def test_lista_de_produtos_tem_os_botoes_de_dose_e_copia(self):
        janela = self.janela(JanelaCadastro(self.ctx, "produtos"))
        botoes = {b.text() for b in janela.findChildren(QPushButton)}
        self.assertTrue({"Duplicar", "Criar dose", "Copiar composição", "Criar combo", "Adicionais e opções"} <= botoes)
        janela.duplicar()
        self.assertIn("Selecione o produto para duplicar", janela.mensagem.text())
        janela.criar_dose()
        self.assertIn("Selecione a garrafa", janela.mensagem.text())
        janela.copiar_ficha()
        self.assertIn("Selecione o produto", janela.mensagem.text())
