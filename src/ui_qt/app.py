"""Piloto Qt opt-in; usa os controladores e a proteção de dados existentes."""
from __future__ import annotations

import logging
import sqlite3
import sys
import time
from pathlib import Path

from PySide6.QtCore import QDate, QEvent, QLocale, QObject, Qt, QTimer
from PySide6.QtGui import QIcon, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout, QInputDialog,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QVBoxLayout, QWidget,
    QScrollArea, QToolBox, QTabWidget,
)

from src.controllers.tutoriais import ROTEIROS, Tutoriais
from src.controllers.config_controller import modulos_desligados
from src.controllers.fila_impressao_controller import ServicoFilaImpressao
from src.controllers.mesas_modelo import montar_tiles
from src.core import edicao, formatacao as fmt, licenca, marca, registro, visual_da_casa
from src.core.erros import ErroNegocio
from src.core.identidade_visual import cuidar_da_logo
from src.database import rede
from src.database.conexao import BancoDados, caminho_padrao
from src.porteiro.servico import ServicoPorteiro, descrever as descrever_porteiro
from src.cozinha.servico import ServicoCozinha
from src.loja.servico import ServicoDaLoja
from src.movel.servico import ServicoMovel
from src.totem.servico import ServicoTotem
from src.atualizacao.servico import ServicoAtualizacao
from src.fiscal.servico import ServicoFiscal
from src.hardware.hotspot_windows import ServicoHotspot
from src.sync.ponte import ServicoPonte
from src.sync.sincronizador import ServicoSincronizacao
from src.controllers.contexto import Contexto
from src.ui_qt import sinais, tema
from src.ui_qt.login import JanelaLogin
from src.versao import VERSAO


SO_NA_EDICAO = {"totem": "willrestaurante", "movel": "willadega", "servidor_loja": "willadega"}      # o botão do menu só existe nesta edição
MINUTOS_MODO_ADM = 5                                  # ADM no caixa sem mexer: volta sozinho ao operador

class JanelaBackupExterno(QDialog):
    """A interface só coleta dados; criptografia e restauração pertencem ao controlador."""

    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.exigir_acesso()
        self.setWindowTitle("Backup externo cifrado")
        self.resize(660, 460)
        layout = QVBoxLayout(self)
        layout.addWidget(tema.texto("Proteja uma cópia fora deste PC", "titulo"))
        layout.addWidget(tema.texto(
            "Guarde a senha de recuperação fora deste computador. Sem ela a cópia não pode ser recuperada. "
            "Pasta sincronizada não prova que houve upload; confira no serviço e teste a recuperação.", "aviso"))
        self.situacao = tema.texto("")
        layout.addWidget(self.situacao)
        for titulo, acao in (
            ("Configurar pasta e senha para backup automático", self.configurar),
            ("Exportar cópia cifrada agora", self.exportar),
            ("Verificar uma cópia com a senha de recuperação", self.verificar),
            ("Preparar restauração de cópia cifrada", self.restaurar),
            ("Desativar backup externo automático", self.desativar),
        ):
            botao = QPushButton(titulo)
            botao.clicked.connect(acao)
            layout.addWidget(botao)
        self.mensagem = tema.texto("", "aviso")
        layout.addWidget(self.mensagem)
        self.atualizar()

    def exigir_acesso(self):
        from src.core.erros import ErroPermissao
        if self.ctx.operador is not None:
            cadastro = self.ctx.cadastros.obter("operadores", self.ctx.operador_id)
            if not cadastro or not cadastro["ativo"]:
                raise ErroPermissao("Operador inativo. Encerre a sessão.")
            self.ctx.operador = self.ctx.acesso.operador(self.ctx.operador_id)
        if not self.ctx.pode("util_backup"):
            raise ErroPermissao("Seu acesso não permite backup/restauração.")

    def atualizar(self):
        banco = self.ctx.banco
        pasta = banco.cfg("backup_externo_pasta") or "Não configurada"
        ultimo = banco.cfg("backup_externo_ultimo") or "Nenhuma cópia registrada"
        verificado = banco.cfg("backup_externo_verificado_em") or "Sem verificação registrada"
        erro = banco.cfg("backup_externo_erro")
        _, teste = self.ctx.utilitarios.situacao_teste_restauracao()
        self.situacao.setText(f"Pasta: {pasta}\nÚltima cópia: {ultimo}\nVerificação: {verificado}"
                             + f"\n{teste}"
                             + (f"\nAtenção: {erro}" if erro else ""))

    def _senha(self, confirmar=False):
        senha, aceito = QInputDialog.getText(
            self, "Senha de recuperação", "Digite a senha de recuperação (mínimo 12 caracteres):",
            QLineEdit.EchoMode.Password)
        if not aceito:
            return None
        if len(senha) < 12:
            raise ErroNegocio("A senha de recuperação deve ter no mínimo 12 caracteres.")
        if confirmar:
            repetida, aceito = QInputDialog.getText(
                self, "Confirme a recuperação", "Digite novamente a senha; guarde-a fora deste PC:",
                QLineEdit.EchoMode.Password)
            if not aceito:
                return None
            if senha != repetida:
                raise ErroNegocio("As senhas de recuperação não conferem.")
        return senha

    def _executar(self, acao):
        try:
            self.exigir_acesso()
            acao()
            self.atualizar()
        except (ErroNegocio, OSError, ValueError, sqlite3.Error) as erro:
            self.mensagem.setText(str(erro))

    def configurar(self):
        def acao():
            pasta = QFileDialog.getExistingDirectory(self, "Pasta externa ou sincronizada")
            if not pasta:
                return
            senha = self._senha(confirmar=True)
            if senha is None:
                return
            self.ctx.utilitarios.configurar_backup_externo(pasta, senha)
            self.mensagem.setText("Configuração salva pelo mecanismo protegido do sistema. "
                                  "Guarde a senha fora deste PC; configuração não prova upload.")
        self._executar(acao)

    def exportar(self):
        def acao():
            senha = self._senha(confirmar=True)
            if senha is None:
                return
            destino = self.ctx.utilitarios.backup_externo(senha=senha)
            self.mensagem.setText(f"Cópia cifrada criada: {destino}\nIsto não comprova upload para a nuvem.")
        self._executar(acao)

    def verificar(self):
        def acao():
            caminho, _ = QFileDialog.getOpenFileName(self, "Selecione a cópia cifrada", "", "Todos os arquivos (*)")
            if not caminho:
                return
            senha = self._senha()
            if senha is None:
                return
            self.exigir_acesso()
            resultado = self.ctx.utilitarios.testar_recuperacao(caminho, senha=senha)
            self.mensagem.setText(self.ctx.utilitarios.texto_teste_restauracao(resultado)
                                  + "\nUpload não foi verificado.")
        self._executar(acao)

    def restaurar(self):
        def acao():
            caminho, _ = QFileDialog.getOpenFileName(self, "Cópia cifrada para restauração", "",
                                                    "Todos os arquivos (*)")
            if not caminho:
                return
            senha = self._senha()
            if senha is None:
                return
            confirmacao, aceito = QInputDialog.getText(
                self, "Confirmar restauração", "A cópia substituirá os dados no próximo início. "
                "Digite RESTAURAR para preparar:")
            if not aceito or confirmacao != "RESTAURAR":
                self.mensagem.setText("Restauração não solicitada.")
                return
            self.ctx.utilitarios.pedir_restauracao_externa(caminho, senha)
            self.mensagem.setText("Restauração preparada. Encerre o programa e abra novamente; "
                                  "a proteção inicial fará a troca. O banco aberto ainda não foi substituído.")
        self._executar(acao)

    def desativar(self):
        def acao():
            if QMessageBox.question(
                    self, "Desativar backup externo", "Desativar novas cópias automáticas externas?",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            self.ctx.utilitarios.desativar_backup_externo()
            self.mensagem.setText("Backup externo automático desativado. Cópias existentes não foram apagadas.")
        self._executar(acao)


class JanelaPrincipal(QMainWindow):
    CADASTROS_QT = (
        ("unidades", "Unidades"), ("grupos", "Grupos"), ("subgrupos", "Subgrupos"),
        ("observacoes", "Observações"), ("cargos", "Cargos"), ("fornecedores", "Fornecedores"),
        ("clientes", "Clientes"), ("garotas", "Garotas"), ("bairros", "Bairros e taxas de entrega"),
        ("tipos_pagamento", "Tipos de pagamento"), ("planos_contas", "Plano de contas"),
        ("subplanos", "Subplanos"), ("aliquotas", "Alíquotas"),
        ("setores_impressao", "Setores de impressão"),
    )

    def __init__(self, app):
        super().__init__()
        self.app, self.ctx = app, app.ctx
        self.janelas = {}
        self.operador_do_caixa = None                     # modo ADM: o operador dono do caixa, para voltar
        self._caixa_em_espera = None
        self._timer_adm = QTimer(self)
        self._timer_adm.setSingleShot(True)
        self._timer_adm.setInterval(MINUTOS_MODO_ADM * 60_000)
        self._timer_adm.timeout.connect(lambda: self.sair_modo_adm(motivo="5 minutos sem uso"))
        self._vigia_adm = None
        self._atualizacoes = None
        self._fechamento_autorizado = False
        self.edicao = edicao.atual()
        self.setWindowTitle(self._titulo())
        self.resize(1180, 760)
        self.setMinimumSize(850, 600)
        central = QWidget()
        self.setCentralWidget(central)
        layout = QHBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        lateral = QVBoxLayout()
        lateral.setContentsMargins(12, 12, 12, 10)
        lateral.setSpacing(3)  # Mantém as sete categorias visíveis também com as métricas do Windows.
        # No alto, a casa do cliente: o logotipo e o nome cadastrados em Dados da Loja. A nossa marca fica pequena no
        # rodapé do menu. Loja sem nome cadastrado continua com a marca da edição.
        cabecalho_menu = QHBoxLayout()
        self.logo_loja = QLabel()
        self.logo_loja.setVisible(False)
        cabecalho_menu.addWidget(self.logo_loja)
        self.lbl_marca = tema.texto(self.edicao.marca, "marca")
        self.lbl_marca.setTextFormat(Qt.TextFormat.PlainText)
        cabecalho_menu.addWidget(self.lbl_marca, 1)
        cabecalho_menu.addWidget(tema.texto(VERSAO, "legenda", quebra=False))
        lateral.addLayout(cabecalho_menu)
        self._marca_mostrada = None
        self.btn_tema = QPushButton()
        self.btn_tema.setObjectName("discreto")
        self.btn_tema.setAccessibleName("Alternar entre modo claro e modo escuro")
        self.btn_tema.clicked.connect(self.alternar_tema)
        self._rotular_tema()
        self.busca_modulos = QLineEdit()
        self.busca_modulos.setPlaceholderText("Buscar módulo…  (Ctrl+K)")
        self.busca_modulos.setClearButtonEnabled(True)
        self.busca_modulos.setAccessibleName("Buscar módulo do PDV")
        lateral.addWidget(self.busca_modulos)
        self.menu_grupos = QToolBox()
        lateral.addWidget(self.menu_grupos)
        lateral.addStretch()
        grupos = {}
        for nome in ("Tutoriais", "Operação", "Produtos e estoque", "Gestão", "Cadastros", "Configuração", "Manutenção"):
            pagina = QWidget()
            pagina.setObjectName("grupo_menu")
            grade = QVBoxLayout(pagina)
            grade.setContentsMargins(2, 2, 2, 2)
            grade.setSpacing(3)
            grupos[nome] = grade
            self.menu_grupos.addItem(pagina, nome)
        categorias = {
            "Tutoriais": {"tutoriais"} | {f"tutorial_{c}" for c in ROTEIROS},
            "Operação": {"inicio", "caixa", "hotel", "porteiro", "quartos", "cozinha", "totem", "movel", "alertas"},
            "Produtos e estoque": {"produtos", "estoque", "estoque_inteligente", "contagem", "retornaveis", "promocoes", "importar_produtos", "composicao"},
            "Gestão": {"relatorio_vendas", "relatorios", "contas", "devolucoes", "notas_fiscais", "whatsapp", "auditoria"},
            "Cadastros": {"operadores", "mais_cadastros"},
            # "caixas_loja" fica em Manutenção: um oitavo botão aqui faz o menu rolar na tela mínima (Windows).
            "Configuração": {"primeiros_passos", "configuracoes", "maquinas", "acessos", "atualizacoes", "diagnostico",
                             "impressora"},
        }
        self.botoes = {}
        # Um botão por tutorial. O de produto mantém a chave antiga ("tutoriais"); os outros são "tutorial_<chave>".
        tutoriais = tuple((f"tutorial_{r.chave}", r.titulo, lambda _=False, c=r.chave: self.abrir_tutoriais(c))
                          for r in ROTEIROS.values() if r.chave != "produto")
        for chave, titulo, acao in (
            ("tutoriais", ROTEIROS["produto"].titulo, lambda _=False: self.abrir_tutoriais()),
            *tutoriais,
            ("inicio", "Visão geral", self.atualizar),
            ("caixa", "Abrir caixa", self.abrir_caixa),
            ("hotel", "Hotel • recepção", self.abrir_hotel),
            ("porteiro", "Porteiro no celular", self.abrir_porteiro),
            ("produtos", "Produtos", lambda: self.abrir_cadastro("produtos")),
            ("estoque", "Estoque", self.abrir_estoque),
            ("estoque_inteligente", "Estoque inteligente", self.abrir_estoque_inteligente),
            ("contagem", "Contagem de estoque", self.abrir_contagem),
            ("retornaveis", "Retornáveis por cliente", self.abrir_retornaveis),
            ("promocoes", "Promoções e faixas", self.abrir_promocoes),
            ("alertas", "Alertas da operação", self.abrir_alertas),
            ("cozinha", "Cozinha / Bar", self.abrir_cozinha),
            ("totem", "Autoatendimento", self.abrir_totem),
            ("movel", "Celular e tablet", self.abrir_movel),
            ("servidor_loja", "Servidor da loja", self.abrir_servidor_loja),
            ("quartos", "Quartos (tempo)", self.abrir_quartos),
            ("relatorio_vendas", "Vendas • relatório", self.abrir_relatorio_vendas),
            ("relatorios", "Mais relatórios", self.abrir_relatorios),
            ("contas", "Contas a pagar / receber", self.abrir_contas),
            ("devolucoes", "Devoluções e trocas por cupom", self.abrir_devolucoes),
            ("notas_fiscais", "Notas fiscais (NFC-e)", self.abrir_notas_fiscais),
            ("operadores", "Operadores", lambda: self.abrir_cadastro("operadores")),
            ("mais_cadastros", "Mais cadastros", self.escolher_cadastro_adicional),
            ("primeiros_passos", "Primeiros passos da loja", self.abrir_primeiros_passos),
            ("configuracoes", "Configurações gerais", self.abrir_configuracoes),
            ("maquinas", "Máquinas e periféricos", self.abrir_maquinas),
            ("caixas_loja", "Caixas da loja (rede)", self.abrir_caixas_loja),
            ("acessos", "Níveis de acesso", self.abrir_acessos),
            ("whatsapp", "WhatsApp do dono", self.abrir_whatsapp),
            ("utilitarios", "Utilitários e manutenção", self.abrir_utilitarios),
            ("atualizacoes", "Atualizações do programa", self.abrir_atualizacoes),
            ("importar_produtos", "Importar e produtos prontos", self.abrir_importacao_produtos),
            ("auditoria", "Auditoria • somente leitura", self.abrir_auditoria),
            ("backup", "Backup externo cifrado", self.abrir_backup),
            ("restaurar", "Restaurar backup local", self.abrir_restaurar_backup),
            ("verificar_backup", "Verificar recuperação do backup", self.abrir_verificar_backup),
            ("diagnostico", "Diagnóstico de equipamentos", self.abrir_diagnostico),
            ("impressora", "Assistente de impressora", self.abrir_assistente_impressora),
            ("fila_impressao", "Fila de impressão", self.abrir_fila_impressao),
            ("composicao", "Composição / ficha técnica", self.abrir_composicao),
            ("outros", "Escopo e homologação", self.mostrar_limites),
        ):
            botao = QPushButton(self.edicao.rotulos.get(chave, titulo))
            botao.clicked.connect(acao)
            self.botoes[chave] = botao
            if chave in self.edicao.menu_oculto:          # não existe nesta edição: nem aparece
                continue
            if SO_NA_EDICAO.get(chave, self.edicao.chave) != self.edicao.chave:
                continue
            categoria = next((nome for nome, chaves in categorias.items() if chave in chaves), "Manutenção")
            grupos[categoria].addWidget(botao)
        self.btn_pedidos_online = QPushButton("🛵 Pedidos online")
        self.btn_pedidos_online.setVisible(False)
        self.btn_pedidos_online.clicked.connect(self.abrir_pedidos_online)
        grupos["Operação"].addWidget(self.btn_pedidos_online)
        self.btn_notas_dono = QPushButton("Notas do dono")      # só aparece com nota esperando conferência
        self.btn_notas_dono.setObjectName("primario")
        self.btn_notas_dono.setVisible(False)
        self.btn_notas_dono.clicked.connect(self.abrir_notas_dono)
        grupos["Produtos e estoque"].addWidget(self.btn_notas_dono)
        self._contagem_vista = (None, 0.0)
        for grade in grupos.values():
            grade.addStretch(1)
        self.menu_grupos.setCurrentIndex(1)  # Operação aberta por padrão; Tutoriais continua no topo.
        self.marcar_tutoriais()
        self.busca_modulos.textChanged.connect(self.filtrar_modulos)
        lateral.addWidget(self.btn_tema)
        self.btn_voltar_operador = QPushButton("Voltar ao caixa")
        self.btn_voltar_operador.setObjectName("primario")
        self.btn_voltar_operador.setVisible(False)
        self.btn_voltar_operador.clicked.connect(lambda: self.sair_modo_adm())
        lateral.addWidget(self.btn_voltar_operador)
        self.btn_entrar_adm = QPushButton("Entrar como ADM")
        self.btn_entrar_adm.setToolTip("Senha do ADM: libera cadastros, operadores e configurações sem sair do sistema "
                                       "(Ctrl+Shift+A)")
        self.btn_entrar_adm.clicked.connect(lambda: self.pedir_adm())
        lateral.addWidget(self.btn_entrar_adm)
        QShortcut(QKeySequence("Ctrl+Shift+A"), self).activated.connect(self.pedir_adm)
        self.sessao = tema.texto("", "legenda")
        lateral.addWidget(self.sessao)
        sair = QPushButton("Encerrar sessão")
        sair.clicked.connect(lambda: self.app.encerrar_sessao(confirmar=True))
        lateral.addWidget(sair)
        credito = QHBoxLayout()
        credito.setSpacing(5)
        self.logo_edicao = QLabel()
        if self.edicao.logotipo:
            imagem = QPixmap(str(edicao.pasta_recursos() / self.edicao.logotipo))
            if not imagem.isNull():
                self.logo_edicao.setPixmap(imagem.scaledToHeight(16, Qt.TransformationMode.SmoothTransformation))
                credito.addWidget(self.logo_edicao)
        self.lbl_credito = tema.texto(f"{marca.nome()} · WB Sistemas", "credito_marca", quebra=False)
        if marca.atual() is not None:
            self.logo_edicao.hide()
        credito.addWidget(self.lbl_credito)
        credito.addStretch(1)
        lateral.addLayout(credito)
        self.atualizar_marca()
        lateral_widget = QWidget()
        lateral_widget.setObjectName("navegacao")
        lateral_widget.setLayout(lateral)
        self.lateral_scroll = QScrollArea()
        self.lateral_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.lateral_scroll.setWidgetResizable(True)
        self.lateral_scroll.setWidget(lateral_widget)
        self.lateral_scroll.setMinimumWidth(275)
        self.lateral_scroll.setMaximumWidth(305)
        layout.addWidget(self.lateral_scroll, 1)
        conteudo = QVBoxLayout()
        conteudo.setContentsMargins(20, 14, 20, 12)
        conteudo.setSpacing(8)
        cabecalho = QHBoxLayout()
        cabecalho.addWidget(tema.texto("Visão geral", "titulo_painel"), 1)
        self.data_painel = tema.texto("", "suave", quebra=False)
        cabecalho.addWidget(self.data_painel)
        self.btn_copiloto = QPushButton("✦ Copiloto")         # IA da loja: consulta e propõe; nada grava sem Confirmar
        self.btn_copiloto.setObjectName("primario")
        self.btn_copiloto.setToolTip("Converse com o copiloto da loja: vendas, estoque, preços, doses e combos, cadastros, "
                                     "configurações e contas a pagar. Nada muda antes do Confirmar.")
        self.btn_copiloto.setAccessibleName("Abrir o copiloto da loja")
        self.btn_copiloto.clicked.connect(self.abrir_copiloto)
        cabecalho.addWidget(self.btn_copiloto)
        conteudo.addLayout(cabecalho)
        self.recado_nuvem = tema.texto("", "aviso")      # recado do fornecedor (manutenção, aviso): some ao vencer
        self.recado_nuvem.setObjectName("recado_nuvem")
        self.recado_nuvem.setVisible(False)
        conteudo.addWidget(self.recado_nuvem)
        self.aviso_rede = tema.texto("", "aviso")        # caixa adicional sem resposta do principal: a tela segue aberta
        self.aviso_rede.setObjectName("aviso_rede")
        self.aviso_rede.setVisible(False)
        conteudo.addWidget(self.aviso_rede)
        capa = self.capa = tema.CapaBalcao()
        capa.setMinimumHeight(138)
        faixa = QHBoxLayout(capa)
        faixa.setContentsMargins(22, 12, 22, 12)
        operacao = QVBoxLayout()
        faixa.addLayout(operacao, 3)
        faixa.addStretch(2)
        operacao.setSpacing(4)
        self.terminal = tema.texto("", "foto_detalhe", quebra=False)
        operacao.addWidget(self.terminal)
        self.loja = tema.texto("", "foto_titulo")
        self.loja.setTextFormat(Qt.TextFormat.PlainText)
        operacao.addWidget(self.loja)
        abrir = QPushButton("Abrir caixa")
        abrir.setObjectName("primario")
        abrir.clicked.connect(self.abrir_caixa)
        operacao.addWidget(abrir, 0, Qt.AlignmentFlag.AlignLeft)
        conteudo.addWidget(capa)
        self.indicadores = {}
        self.kpis = {}
        self.faixa_noite = QWidget()          # a noite ao vivo (casas com mesas e comandas): números grandes no alto
        movimento = QVBoxLayout(self.faixa_noite)
        movimento.setContentsMargins(0, 0, 0, 0)
        movimento.setSpacing(5)
        movimento.addWidget(tema.texto("Movimento da casa", "subtitulo"))
        noite = QHBoxLayout()
        movimento.addLayout(noite)
        for chave, titulo in (("abertas", "Posições abertas"), ("acertos", "Aguardando acerto"),
                              ("aberto", "Em aberto na casa"), ("comissoes", "Comissões a pagar")):
            cartao = QFrame()
            cartao.setObjectName("kpi")
            cartao.setProperty("financeiro", chave == "aberto")
            caixa = QVBoxLayout(cartao)
            caixa.setContentsMargins(12, 8, 12, 8)
            caixa.setSpacing(3)
            caixa.addWidget(tema.texto(titulo, "legenda"))
            valor = tema.texto("0", "kpi_valor", quebra=False)
            caixa.addWidget(valor)
            self.kpis[chave] = (cartao, valor)
            noite.addWidget(cartao, 1)
        conteudo.addWidget(self.faixa_noite)
        self.linha_porteiro = tema.texto("")
        self.linha_porteiro.setObjectName("linha_porteiro")
        self.linha_porteiro.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        conteudo.addWidget(self.linha_porteiro)
        atalhos = QHBoxLayout()
        atalhos.addWidget(tema.texto("Acesso rápido", "subtitulo", quebra=False))
        self.atalhos = {}
        rapidos = ((("hotel", "Recepção"), ("caixa", "Receber conta"), ("produtos", "Produtos"))
                   if self.edicao.inicio == "hotel" else
                   (("produtos", "Produtos"), ("estoque", "Estoque"), ("relatorio_vendas", "Vendas")))
        for chave, rotulo in rapidos:
            atalho = QPushButton(rotulo)
            atalho.clicked.connect(self.botoes[chave].click)
            self.atalhos[chave] = atalho
            atalhos.addWidget(atalho)
        self.btn_contagem = QPushButton("Contagem do dia")      # só aparece enquanto houver produto da lista de hoje para contar
        self.btn_contagem.setObjectName("primario")
        self.btn_contagem.setVisible(False)
        self.btn_contagem.clicked.connect(lambda: self.abrir_estoque_inteligente("contar"))
        atalhos.addWidget(self.btn_contagem)
        atalhos.addStretch()
        conteudo.addLayout(atalhos)
        conteudo.addWidget(tema.texto("Situação do sistema", "subtitulo"))
        self.abas_status = QTabWidget()
        conteudo.addWidget(self.abas_status, 1)
        for chave, titulo in (("turno", "Turno do caixa"), ("licenca", "Licença da loja"),
                              ("backup", "Proteção dos dados"), ("impressao", "Recuperação da impressão"),
                              ("sync", "Conexão e sincronização")):
            cartao = QFrame()
            cartao.setObjectName("cartao")
            caixa = QVBoxLayout(cartao)
            caixa.setContentsMargins(18, 14, 18, 14)
            caixa.addWidget(tema.texto(titulo, "secao"))
            rotulo = tema.texto("")
            caixa.addWidget(rotulo)
            caixa.addStretch(1)
            self.indicadores[chave] = rotulo
            self.abas_status.addTab(cartao, {"turno": "Caixa", "licenca": "Licença", "backup": "Backup",
                                            "impressao": "Impressão", "sync": "Nuvem"}[chave])
        self.mensagem = tema.texto("", "aviso")
        conteudo.addWidget(self.mensagem)
        self.aviso_atualizacao = tema.texto("", "aviso")
        conteudo.addWidget(self.aviso_atualizacao)
        self.btn_trocar_versao = QPushButton("Trocar de versão agora")
        self.btn_trocar_versao.setToolTip("O programa fecha e volta em menos de um minuto, na tela de entrada")
        self.btn_trocar_versao.clicked.connect(self.trocar_versao)
        self.btn_trocar_versao.hide()
        conteudo.addWidget(self.btn_trocar_versao, 0, Qt.AlignmentFlag.AlignLeft)
        painel = QWidget()
        painel.setLayout(conteudo)
        self.conteudo_scroll = QScrollArea()
        self.conteudo_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.conteudo_scroll.setWidgetResizable(True)
        self.conteudo_scroll.setWidget(painel)
        layout.addWidget(self.conteudo_scroll, 3)
        QShortcut(QKeySequence("Ctrl+K"), self, activated=self.focar_busca)
        self._timer = QTimer(self)
        self._timer.setInterval(15000)
        self._timer.timeout.connect(rede.tolerar_queda(self.atualizar, "menu"))
        self._timer.start()
        self._primeiro_uso_timer = QTimer(self)
        self._primeiro_uso_timer.setSingleShot(True)
        self._primeiro_uso_timer.timeout.connect(self.abrir_primeiros_passos)
        self._novidades_timer = QTimer(self)
        self._novidades_timer.setSingleShot(True)
        self._novidades_timer.timeout.connect(self.contar_novidades)
        self._atualizacoes_timer = QTimer(self)
        self._atualizacoes_timer.setInterval(60000)
        self._atualizacoes_timer.timeout.connect(self.consultar_atualizacoes)
        from src.ui_qt.pedidos_online import VigiaPedidosOnline
        self.vigia_pedidos = VigiaPedidosOnline(self.ctx, self.btn_pedidos_online, self)
        self.atualizar()

    def avisar(self, texto: str, cor: str | None = None) -> None:
        """O pedido online avisa aqui quando a janela do caixa está fechada."""
        self.mensagem.setText(texto)

    def abrir_notas_dono(self):
        """Notas de compra que o dono enviou pelo painel: confere e lança (ou recusa)."""
        if self.ctx.operador is None or not self.ctx.pode("lanc_estoque"):
            self.mensagem.setText("Seu acesso não permite conferir notas de compra.")
            return None
        from src.ui_qt.notas_dono import JanelaNotasDono
        return self._unica("notas_dono", lambda: JanelaNotasDono(self.ctx, self))

    def _avisar_contagem(self) -> None:
        """Quantos produtos faltam na contagem do dia. A tela inicial se atualiza a cada 15 s; esta conta, só a cada 5 minutos ou
        quando a janela do estoque fecha."""
        if getattr(self.ctx.banco, "remoto", False) or not self.ctx.pode("lanc_estoque"):
            self.btn_contagem.setVisible(False)
            return
        dia, quando = self._contagem_vista
        if dia == fmt.hoje() and time.monotonic() - quando < 300:
            return
        from src.controllers.estoque_inteligente_controller import EstoqueInteligente
        faltam = EstoqueInteligente(self.ctx.banco, self.ctx.operador_id).falta_contar()
        self._contagem_vista = (fmt.hoje(), time.monotonic())
        self.btn_contagem.setText(f"Contar {faltam} {'produto' if faltam == 1 else 'produtos'} de hoje")
        self.btn_contagem.setVisible(faltam > 0)

    def _avisar_notas_dono(self) -> None:
        quantidade = self.ctx.notas_dono.quantidade() if self.ctx.pode("lanc_estoque") else 0
        self.btn_notas_dono.setText(f"Notas do dono ({quantidade})")
        self.btn_notas_dono.setVisible(quantidade > 0)

    def abrir_pedidos_online(self) -> None:
        caixa = self.abrir_caixa()
        if caixa is None:
            return
        from src.ui_qt.pedidos_online import atender
        atender(caixa, self.vigia_pedidos)

    def _titulo(self) -> str:
        caixa = f" • Caixa {self.ctx.banco.cfg_int('terminal', 1)}" if self.ctx.banco.remoto else ""
        loja = self.ctx.config.loja()
        nome = " ".join((loja.get("nome_fantasia") or loja.get("razao_social") or "").split())
        programa = marca.nome()
        inicio = f"{nome} • {programa}" if nome else programa       # a casa do cliente primeiro
        return f"{inicio}{caixa}"

    def atualizar_marca(self) -> None:
        """O nome e o logotipo da loja no alto do menu e no título. Só redesenha quando o cadastro mudou."""
        try:
            loja = self.ctx.config.loja()
        except Exception:  # noqa: BLE001 - a marca não pode impedir o menu de abrir
            return
        nome = " ".join((loja.get("nome_fantasia") or loja.get("razao_social") or "").split())
        propria = marca.atual()                                # marca exclusiva do cliente
        cara = (nome, visual_da_casa.assinatura(), self._modo_tema())
        if cara == self._marca_mostrada:
            return
        self._marca_mostrada = cara
        self.lbl_marca.setText(nome or (propria.nome if propria is not None else self.edicao.marca))
        self.lbl_marca.setObjectName("marca_loja" if nome else "marca")
        self.lbl_marca.setToolTip(f"{nome} · {marca.nome()}" if nome else "")
        self.lbl_marca.style().unpolish(self.lbl_marca)
        self.lbl_marca.style().polish(self.lbl_marca)
        tema.por_logo(self.logo_loja, visual_da_casa.logo(), 84, 60, tema.cor("painel"))
        self.setWindowTitle(self._titulo())

    def _modo_tema(self) -> str:
        return "claro" if self.ctx.banco.cfg("tema_visual") == "claro" else "escuro"

    def _rotular_tema(self) -> None:
        """O botão oferece o modo que ainda não está em uso."""
        self.btn_tema.setText("Mudar para o modo escuro" if self._modo_tema() == "claro" else "Mudar para o modo claro")

    def alternar_tema(self) -> None:
        """O cliente escolhe claro ou escuro; vale para o programa todo e fica gravado para as próximas aberturas."""
        novo = "escuro" if self._modo_tema() == "claro" else "claro"
        try:
            self.ctx.config.salvar_config({"tema_visual": novo})
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return
        tema.aplicar(QApplication.instance(), novo)
        self.atualizar_marca()
        self._repintar_janelas()
        self._rotular_tema()

    def vestir(self) -> None:
        """A logo, a cor da casa ou a marca exclusiva mudou com o menu aberto (App.conferir_marca já trocou as cores)."""
        self.lbl_credito.setText(f"{marca.nome()} · WB Sistemas")
        self.logo_edicao.setVisible(bool(self.edicao.logotipo) and marca.atual() is None)
        self.capa.recarregar()
        self.atualizar_marca()
        self._repintar_janelas()
        self._rotular_tema()

    def _repintar_janelas(self) -> None:
        for janela in list(self.janelas.values()):          # telas já abertas refazem o visual na hora
            if not callable(getattr(janela, "_aplicar_estilo", None)):
                continue                                    # as outras seguem o tema, e `recarregar` nelas joga fora o que foi digitado
            for nome in ("_aplicar_estilo", "_estilo_painel_cartoes", "recarregar"):
                refazer = getattr(janela, nome, None)
                if callable(refazer):
                    try:
                        refazer()
                    except Exception:  # noqa: BLE001 - trocar a cor nunca pode derrubar uma tela aberta
                        logging.getLogger("pdv.qt").exception("Falha ao refazer o visual de %s.", nome)

    def _atualizar_noite(self) -> None:
        """Os números da noite no alto do menu: só para casas que usam mesas e comandas."""
        usa = self.ctx.banco.cfg_bool("usar_mesas", True)
        self.faixa_noite.setVisible(usa)
        if not usa:
            return
        try:
            mesas = self.ctx.caixa.mesas()
            balcao = self.ctx.caixa.balcao_aberto()
            recebidos = {r["venda_id"]: r["recebido"] for r in self.ctx.banco.todos(
                """SELECT p.venda_id, SUM(p.valor_cent) AS recebido FROM pagamentos_venda p
                   JOIN vendas v ON v.id = p.venda_id
                   WHERE v.modalidade = 'mesa' AND v.status IN ('aberta', 'conta_enviada') GROUP BY p.venda_id""")}
            for m in mesas:
                m["recebido_cent"] = recebidos.get(m["id"], 0)
            tiles = montar_tiles(mesas, balcao)
            acertos = sum(t["estado"] in {"conta", "acerto"} for t in tiles)
            aberto = sum(m["total_cent"] for m in mesas) + (balcao["total_cent"] if balcao else 0)
            garotas = self.ctx.comissoes.pendentes_por_garota() if self.ctx.comissoes.ligada() else []
        except Exception:  # noqa: BLE001 - o menu nunca pode cair por causa de um indicador
            return
        self.kpis["abertas"][1].setText(str(len(mesas)))
        self.kpis["acertos"][1].setText(str(acertos))
        self.kpis["acertos"][1].setObjectName("kpi_alerta" if acertos else "kpi_valor")
        self.kpis["aberto"][1].setText(fmt.fmt_brl(aberto))
        self.kpis["comissoes"][0].setVisible(self.ctx.comissoes.ligada())
        self.kpis["comissoes"][1].setText(fmt.fmt_brl(sum(g["total_cent"] for g in garotas)))
        for _, valor in self.kpis.values():          # reaplica o estilo: o nome do objeto mudou
            valor.style().unpolish(valor)
            valor.style().polish(valor)

    def mostrar_recado(self):
        from src.sync import recado_nuvem
        recado = recado_nuvem.vigente(self.ctx.banco)
        self.recado_nuvem.setVisible(recado is not None)
        if recado is not None:
            self.recado_nuvem.setText(("IMPORTANTE · " if recado["nivel"] == "alerta" else "") + "Recado do suporte: "
                                      + recado["texto"])

    def _avisar_ligacao(self, ligada: bool) -> None:
        if not getattr(self.ctx.banco, "remoto", False):
            return
        self.aviso_rede.setVisible(not ligada)
        self.aviso_rede.setText("" if ligada else rede.MSG_TELA)

    def atualizar(self):
        if self.ctx.operador is None:
            return
        try:
            with rede.consulta_de_tela():
                self._atualizar_agora()
        except rede.ErroLigacao as erro:
            self._avisar_ligacao(False)
            rede.registrar_queda("menu", erro)
            return
        self._avisar_ligacao(True)

    def _atualizar_agora(self):
        recarregar = getattr(self.ctx.banco, "recarregar_espelho", None)
        if callable(recarregar):
            recarregar()
        self.atualizar_marca()
        cadastro = self.ctx.cadastros.obter("operadores", self.ctx.operador_id)
        if cadastro is None or not cadastro["ativo"]:
            self.app.encerrar_sessao()
            return
        self.ctx.operador = self.ctx.acesso.operador(self.ctx.operador_id)
        operador = self.ctx.operador
        self.btn_entrar_adm.setVisible(self.operador_do_caixa is None and operador is not None and operador.nivel < 4)
        self.sessao.setText(f"{operador.nome}   ·   Nível {operador.nivel}")
        self.loja.setText(self.ctx.config.nome_loja())
        self.terminal.setText(f"Terminal  {self.ctx.banco.cfg_int('terminal', 1):02d}")
        self.mostrar_recado()
        self.data_painel.setText(QLocale("pt_BR").toString(QDate.currentDate(), "d 'de' MMMM 'de' yyyy"))
        desligados = modulos_desligados(self.ctx.banco)
        for chave in ("produtos", "operadores"):
            modulo = f"cad_{chave}"
            self.botoes[chave].setEnabled(modulo not in desligados and self.ctx.pode(modulo))
        self.botoes["mais_cadastros"].setEnabled(bool(self._cadastros_disponiveis()))
        for roteiro in ROTEIROS.values():
            if roteiro.chave != "produto":      # o de produto fica sempre clicável e explica quando falta acesso
                self.botoes[f"tutorial_{roteiro.chave}"].setEnabled(
                    not roteiro.modulo or (roteiro.modulo not in desligados and self.ctx.pode(roteiro.modulo)))
        self.marcar_tutoriais()
        self.botoes["estoque"].setEnabled(self.ctx.pode("lanc_estoque"))
        self.botoes["retornaveis"].setEnabled(self.ctx.pode("lanc_estoque"))
        self._avisar_notas_dono()
        self.botoes["estoque_inteligente"].setEnabled(self.ctx.pode("lanc_estoque"))
        self._avisar_contagem()
        self.botoes["promocoes"].setEnabled(
            "cad_produtos" not in desligados and self.ctx.pode("cad_produtos"))
        self.botoes["alertas"].setEnabled(
            self.ctx.pode("rel_estoque") or self.ctx.pode("rel_informativos"))
        self.botoes["cozinha"].setEnabled(
            "util_cozinha" not in desligados and self.ctx.pode("util_cozinha"))
        self.botoes["quartos"].setEnabled(
            "util_quartos" not in desligados and self.ctx.pode("util_quartos"))
        self.botoes["hotel"].setEnabled("util_hotel" not in desligados and self.ctx.pode("util_hotel"))
        self.botoes["relatorio_vendas"].setEnabled(self.ctx.pode("rel_vendas"))
        self.botoes["contas"].setEnabled(self.ctx.pode("lanc_contas"))
        self.botoes["relatorios"].setEnabled(any(
            spec.modulo not in desligados and self.ctx.pode(spec.modulo)
            for spec in self._catalogo_relatorios().values()))
        self.botoes["configuracoes"].setEnabled(
            self.ctx.pode("cfg_loja") or self.ctx.pode("cfg_configuracoes"))
        for chave, modulo in (("maquinas", "cfg_maquinas"), ("caixas_loja", "cfg_maquinas"), ("acessos", "cfg_acessos"),
                              ("whatsapp", "cfg_configuracoes"), ("contagem", "lanc_contagem")):
            self.botoes[chave].setEnabled(self.ctx.pode(modulo))
        from src.ui_qt.utilitarios import MODULOS_UTILITARIOS
        self.botoes["utilitarios"].setEnabled(
            any(self.ctx.pode(modulo) for modulo in MODULOS_UTILITARIOS))
        self.botoes["importar_produtos"].setEnabled(
            "cad_produtos" not in desligados and self.ctx.pode("cad_produtos"))
        self.botoes["backup"].setEnabled(self.ctx.pode("util_backup"))
        self.botoes["restaurar"].setEnabled(self.ctx.pode("util_backup"))
        self.botoes["verificar_backup"].setEnabled(self.ctx.pode("util_backup"))
        self.botoes["diagnostico"].setEnabled(self.ctx.pode("cfg_maquinas"))
        self.botoes["impressora"].setEnabled(self.ctx.pode("cfg_maquinas"))
        self.botoes["fila_impressao"].setEnabled(self.ctx.pode("util_fila_impressao"))
        self.botoes["notas_fiscais"].setEnabled(self.ctx.pode("fiscal_nfce"))
        self.botoes["composicao"].setEnabled(
            "cad_composicao" not in desligados and self.ctx.pode("cad_composicao"))
        self.botoes["auditoria"].setEnabled(
            operador.nivel == 4 and self.ctx.pode("rel_auditoria") and "rel_auditoria" not in desligados)
        if self.ctx.banco.remoto:
            # Caixa adicional: o arquivo do banco, o backup, a nuvem e a atualização são do caixa principal.
            for chave in SO_NO_PRINCIPAL:
                self.botoes[chave].setEnabled(False)
                self.botoes[chave].setToolTip("Disponível no caixa principal, onde o banco da loja está guardado.")
        for chave, atalho in self.atalhos.items():
            atalho.setEnabled(self.botoes[chave].isEnabled())
            atalho.setVisible(chave not in self.edicao.menu_oculto)
        self._atualizar_noite()
        self._atualizar_porteiro()
        self.filtrar_modulos(self.busca_modulos.text())
        turno = self.ctx.turnos.atual()
        self.indicadores["turno"].setText(
            f"Turno {turno['id']} aberto. Operações disponíveis em Abrir caixa."
            if turno else "Nenhum turno aberto. A abertura é feita no caixa.")
        estado = licenca.estado(self.ctx.banco)
        mensagem = estado.mensagem or f"Situação local: {estado.situacao}"
        if estado.bloqueia and licenca.turno_vale_como_isencao(self.ctx.banco, turno):
            mensagem += "\nTurno recente protegido; próxima entrada depende de renovação."
        self.indicadores["licenca"].setText(mensagem)
        if self.ctx.banco.caminho == ":memory:":
            backup = "Banco em memória: backup e serviços de arquivo não iniciados."
        else:
            _, backup = self.ctx.utilitarios.situacao_backup()
        _, teste = self.ctx.utilitarios.situacao_teste_restauracao()
        self.indicadores["backup"].setText(backup + "\n" + teste)
        self.indicadores["impressao"].setText(self.ctx.impressao.fila.texto_indicador()[0])
        banco = self.ctx.banco
        from src.sync import ponte
        estado_ponte = ponte.estado(banco)
        configurada = bool(banco.cfg("api_url").strip() and banco.cfg("api_token").strip())
        ultima = (estado_ponte["ultimo_sucesso"] if estado_ponte["ativa"] else
                  banco.cfg("licenca_nuvem_sucesso_em") or banco.cfg("licenca_nuvem_consultada_em"))
        erro = estado_ponte["erro"] if estado_ponte["ativa"] else banco.cfg("licenca_nuvem_erro")
        nuvem = ("Ponte da central ativa (sem envio de vendas)." if estado_ponte["ativa"] else
                 "Nuvem configurada." if configurada else "Nuvem não configurada.")
        nuvem += f"\nÚltima consulta de licença concluída: {ultima}." if ultima else "\nSem consulta de licença concluída."
        if erro:
            nuvem += ("\nFalha na ponte; consulte Configurações ou o fornecedor."
                      if estado_ponte["ativa"] else f"\nÚltima falha de licença: {erro}")
        if banco.cfg_bool("sync_quase_tempo_real"):
            from src.sync.ociosidade import lote_minutos
            nuvem += (f"\nEnvio automático: confere a fila a cada 5 segundos e manda o lote "
                      f"a cada {lote_minutos(banco)} minutos (na hora no fechamento do turno).")
        else:
            nuvem += "\nEnvio automático desligado; disponível em Configurações > Nuvem."
        nuvem += f"\nÚltimo envio do painel: {banco.cfg('painel_ultimo_envio') or 'ainda não confirmado'}."
        if not banco.cfg_bool("painel_dono"):
            nuvem += "\nPainel do dono desligado: vendas não são enviadas."
        if banco.cfg("painel_ultimo_erro"):
            nuvem += "\nÚltimo erro do painel: " + banco.cfg("painel_ultimo_erro")
        from src.sync.painel_status import situacao as situacao_nuvem
        fila = situacao_nuvem(banco)
        nuvem += f"\n{fila['texto']}: {fila['vendas_pendentes']} venda(s), {fila['devolucoes_pendentes']} devolução(ões) na fila."
        if self.app.estado_servicos:
            nuvem += "\n" + " | ".join(self.app.estado_servicos)
        self.indicadores["sync"].setText(nuvem)

    def _atualizar_porteiro(self) -> None:
        erro = None
        for servico in self.app.servicos:
            achado = getattr(servico, "erro_porteiro", None)
            if achado:
                erro = achado
        texto = "" if "porteiro" in self.edicao.menu_oculto else descrever_porteiro(self.ctx.banco, erro)
        self.linha_porteiro.setVisible(bool(texto))
        self.linha_porteiro.setText(texto)

    def filtrar_modulos(self, texto):
        from src.database.conexao import normalizar
        busca = normalizar(texto.strip())
        usa_mesas = self.ctx.banco.cfg_bool("usar_mesas", True)
        desligados = modulos_desligados(self.ctx.banco)
        for chave, botao in self.botoes.items():
            rotulo = ("Tutoriais " if chave.startswith("tutoria") else "") + botao.text()
            visivel = chave not in self.edicao.menu_oculto and (not busca or busca in normalizar(rotulo))
            if chave == "porteiro" and not usa_mesas:
                visivel = False
            if SO_NA_EDICAO.get(chave, self.edicao.chave) != self.edicao.chave:
                visivel = False
            if chave == "caixas_loja" and not rede.em_uso(self.ctx.banco):
                visivel = False                     # caixas separados, juntos no painel do dono: não se liga mais um no outro
            if self.edicao.menu_se_ligado.get(chave) in desligados:
                visivel = False                     # nesta edição o botão só existe com o módulo ligado
            if chave.startswith("tutorial_") and ROTEIROS[chave[len("tutorial_"):]].modulo in desligados:
                visivel = False                     # a casa não usa este cadastro: o tutorial dele some
            botao.setVisible(visivel)
        if busca:
            for i in range(self.menu_grupos.count()):
                if any(not b.isHidden() for b in self.menu_grupos.widget(i).findChildren(QPushButton)):
                    self.menu_grupos.setCurrentIndex(i)
                    break

    def abrir_porteiro(self):
        from src.ui_qt.porteiro import JanelaPorteiro
        janela = JanelaPorteiro(self.ctx, self)
        janela.exec()
        self.atualizar()

    def focar_busca(self):
        self.busca_modulos.setFocus()
        self.busca_modulos.selectAll()
        self.lateral_scroll.ensureWidgetVisible(self.busca_modulos)

    def mostrar_limites(self):
        self.mensagem.setText(
            "Disponível conforme acesso: caixa, cadastros, estoque, relatórios, configurações, máquinas, acessos, "
            "WhatsApp do dono, alertas, retornáveis, promoções, cozinha/bar, utilitários, importação, ficha técnica, "
            "impressão, backup e restauração. Use a busca lateral para localizar os módulos. "
            "Valide em cópia dos dados. Serviços externos e periféricos indisponíveis não são simulados. "
            "Não abra duas instâncias sobre o mesmo banco: cada computador vendendo é um caixa separado, e o painel do dono "
            "junta as vendas e o estoque.")

    def _unica(self, chave, criar):
        janela = self.janelas.get(chave)
        if janela is None:
            janela = criar()
            tema.ajustar_janela(janela)
            # Fechar libera formulários e seus segredos; não manter objetos Qt já destruídos.
            from PySide6.QtCore import Qt
            janela.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
            janela.destroyed.connect(lambda *_: self.janelas.pop(chave, None))
            self.janelas[chave] = janela
        janela.show()
        janela.raise_()
        janela.activateWindow()
        return janela

    def abrir_caixa(self):
        if self.ctx.operador is None:
            return
        if self._caixa_em_espera is not None:             # modo ADM: o caixa que espera é do operador, volta com ele
            caixa = self._caixa_em_espera
            self.sair_modo_adm()
            return caixa
        try:
            from src.ui_qt.caixa import JanelaCaixa
            nova = "caixa" not in self.janelas
            janela = self._unica("caixa", lambda: JanelaCaixa(self.ctx, self))
            if nova and self.ctx.banco.cfg("caixa_tela_cheia") != "N":
                janela.aplicar_tela_cheia(True)
            return janela
        except Exception as erro:
            logging.getLogger("pdv.qt").exception("Falha ao abrir o caixa Qt.")
            self.mensagem.setText(f"Não foi possível abrir o caixa Qt: {erro}. Consulte o log e reinicie o programa.")

    def abrir_estoque(self):
        try:
            from src.ui_qt.estoque import JanelaEstoque
            janela = self.janelas.get("estoque")
            if janela is not None and not janela.atualizar():
                return None
            return self._unica("estoque", lambda: JanelaEstoque(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_estoque_inteligente(self, pagina="hoje"):
        from src.ui_qt.estoque_inteligente import JanelaEstoqueInteligente
        pagina = pagina if isinstance(pagina, str) else "hoje"
        try:
            JanelaEstoqueInteligente(self.ctx, self, pagina).exec()
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))
            return
        self._contagem_vista = (None, 0.0)
        self.atualizar()

    def _abrir_painel_operacional(self, chave, criar):
        try:
            janela = self.janelas.get(chave)
            if janela is not None:
                janela.exigir_acesso()
            return self._unica(chave, criar)
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_retornaveis(self):
        from src.ui_qt.retornaveis import JanelaRetornaveis
        return self._abrir_painel_operacional(
            "retornaveis", lambda: JanelaRetornaveis(self.ctx, self))

    def abrir_promocoes(self):
        from src.ui_qt.promocoes import JanelaPromocoes
        return self._abrir_painel_operacional(
            "promocoes", lambda: JanelaPromocoes(self.ctx, self))

    def abrir_alertas(self):
        from src.ui_qt.alertas import JanelaAlertas
        return self._abrir_painel_operacional(
            "alertas", lambda: JanelaAlertas(self.ctx, self))

    def abrir_cozinha(self):
        from src.ui_qt.cozinha import JanelaCozinha
        return self._abrir_painel_operacional(
            "cozinha", lambda: JanelaCozinha(self.ctx, self))

    def abrir_servidor_loja(self):
        from src.ui_qt.servidor_loja import DialogoServidorLoja
        DialogoServidorLoja(self.ctx, self).exec()

    def abrir_movel(self):
        from src.ui_qt.movel import DialogoMovel
        DialogoMovel(self.ctx, self).exec()

    def abrir_totem(self):
        from src.ui_qt.totem import DialogoTotem
        DialogoTotem(self.ctx, self).exec()

    def abrir_quartos(self):
        from src.ui_qt.quartos import JanelaQuartos
        return self._abrir_painel_operacional(
            "quartos", lambda: JanelaQuartos(self.ctx, self))

    def abrir_hotel(self):
        from src.ui_qt.hotel import JanelaHotel
        return self._abrir_painel_operacional("hotel", lambda: JanelaHotel(self.ctx, self))

    def abrir_inicio_hotel(self):
        """Will Hotel: depois da entrada abre a recepção em tela cheia. Sem acesso à recepção, fica no menu."""
        if not (self.botoes["hotel"].isEnabled()):
            self.mensagem.setText("Seu acesso não abre a recepção do hotel.")
            return None
        janela = self.abrir_hotel()
        if janela is not None:
            janela.showMaximized()
        return janela

    def abrir_diagnostico(self):
        from src.ui_qt.diagnostico import JanelaDiagnostico
        return self._abrir_painel_operacional(
            "diagnostico", lambda: JanelaDiagnostico(self.ctx, self))

    def abrir_devolucoes(self):
        from src.ui_qt.devolucoes import JanelaDevolucoes
        return self._abrir_painel_operacional(
            "devolucoes", lambda: JanelaDevolucoes(self.ctx, self))

    def abrir_verificar_backup(self):
        from src.ui_qt.restaurar_backup import JanelaVerificarBackup
        return self._abrir_painel_operacional(
            "verificar_backup", lambda: JanelaVerificarBackup(self.ctx, self))

    def abrir_contas(self):
        try:
            from src.ui_qt.contas import JanelaContas
            janela = self.janelas.get("contas")
            if janela is not None:
                janela._exigir_acesso()
            return self._unica("contas", lambda: JanelaContas(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_relatorio_vendas(self):
        try:
            from src.ui_qt.relatorio_vendas import JanelaRelatorioVendas
            janela = self.janelas.get("relatorio_vendas")
            if janela is not None and not janela.atualizar():
                return None
            return self._unica(
                "relatorio_vendas", lambda: JanelaRelatorioVendas(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    @staticmethod
    def _catalogo_relatorios():
        from src.ui_qt.relatorios import SPECS
        return SPECS

    def abrir_relatorios(self):
        from PySide6.QtWidgets import QInputDialog
        desligados = modulos_desligados(self.ctx.banco)
        disponiveis = [
            (chave, spec) for chave, spec in self._catalogo_relatorios().items()
            if spec.modulo not in desligados and self.ctx.pode(spec.modulo)
        ]
        if not disponiveis:
            self.mensagem.setText("Seu acesso não permite os relatórios disponíveis.")
            return None
        rotulos = [spec.titulo for _, spec in disponiveis]
        escolhido, aceito = QInputDialog.getItem(
            self, "Relatórios", "Escolha um relatório:", rotulos, 0, False)
        if not aceito:
            return None
        chave = next(chave for chave, spec in disponiveis if spec.titulo == escolhido)
        try:
            from src.ui_qt.relatorios import JanelaRelatorios
            janela = self.janelas.get("relatorios")
            if janela is not None:
                janela.selecao.setCurrentIndex(janela.selecao.findData(chave))
                if not janela.atualizar():
                    return None
                return self._unica("relatorios", lambda: janela)
            return self._unica(
                "relatorios", lambda: JanelaRelatorios(self.ctx, self, chave=chave))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_configuracoes(self):
        try:
            from src.ui_qt.configuracoes import JanelaConfiguracoes
            nova = "configuracoes" not in self.janelas
            janela = self._unica("configuracoes", lambda: JanelaConfiguracoes(self.ctx, self))
            if nova and janela is not None:
                janela.finished.connect(lambda _=0: self.atualizar_marca())       # o nome ou o logotipo podem ter mudado
            return janela
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_tutoriais(self, chave="produto"):
        from src.ui_qt.tutorial import iniciar
        roteiro = ROTEIROS[chave]
        if roteiro.modulo and not self.ctx.pode(roteiro.modulo):
            self.mensagem.setText("Seu acesso não permite este tutorial. Peça ao gerente.")
            return
        iniciar(self, chave)

    def marcar_tutoriais(self):
        """Põe um ✓ no botão dos tutoriais que este operador já concluiu."""
        if self.ctx.operador_id is None:
            return
        for roteiro, feito in Tutoriais(self.ctx.banco, self.ctx.operador_id).situacao():
            botao = self.botoes.get("tutoriais" if roteiro.chave == "produto" else f"tutorial_{roteiro.chave}")
            if botao is not None:
                botao.setText(("✓ " if feito else "") + roteiro.titulo)

    def abrir_primeiros_passos(self):
        """Lista de conferência da instalação: abre sozinha na primeira entrada e fica no menu Configuração."""
        if self.ctx.operador is None:
            return None
        from src.ui_qt.primeiros_passos import JanelaPrimeirosPassos
        return self._unica("primeiros_passos", lambda: JanelaPrimeirosPassos(self.ctx, self))

    def oferecer_cadastro_loja(self):
        if self.ctx.config.loja_cadastrada() or self.ctx.operador is None:
            return None
        try:
            from src.ui_qt.configuracoes import JanelaCadastroLoja
            janela = self._unica(
                "cadastro_loja", lambda: JanelaCadastroLoja(self.ctx, self))
            janela.accepted.connect(self.atualizar_marca)
            return janela
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_maquinas(self):
        try:
            from src.ui_qt.maquinas import JanelaMaquinas
            janela = self.janelas.get("maquinas")
            if janela is not None:
                janela.exigir_acesso()
            return self._unica("maquinas", lambda: JanelaMaquinas(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_caixas_loja(self):
        try:
            from src.ui_qt.rede_caixas import JanelaCaixasDaLoja
            janela = self.janelas.get("caixas_loja")
            if janela is not None:
                janela.exigir_acesso()
            return self._unica("caixas_loja", lambda: JanelaCaixasDaLoja(self.ctx, self.app.rede_caixas, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_acessos(self):
        try:
            from src.ui_qt.acessos import JanelaAcessos
            janela = self.janelas.get("acessos")
            if janela is not None:
                janela.exigir_acesso()
            return self._unica("acessos", lambda: JanelaAcessos(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_contagem(self):
        from src.ui_qt.contagem import JanelaContagem
        if not self.ctx.pode("lanc_contagem"):
            self.mensagem.setText("Sem permissão para a contagem de estoque.")
            return None
        janela = JanelaContagem(self.ctx, self)
        janela.exec()
        return janela

    def abrir_copiloto(self):
        from src.ui_qt.copiloto import JanelaCopiloto
        return self._unica("copiloto", lambda: JanelaCopiloto(self.ctx, self))

    def abrir_whatsapp(self):
        return self.abrir_configuracoes()

    def abrir_utilitarios(self):
        try:
            from src.ui_qt.utilitarios import JanelaUtilitarios
            janela = self.janelas.get("utilitarios")
            if janela is not None:
                janela.exigir_acesso()
            return self._unica("utilitarios", lambda: JanelaUtilitarios(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def _janela_atualizacoes(self):
        from src.ui_qt.atualizacoes import JanelaAtualizacoes
        if self._atualizacoes is None:
            self._atualizacoes = JanelaAtualizacoes(self.ctx, self)
            self._atualizacoes.aviso_alterado.connect(self._mostrar_aviso_atualizacao)
            self._mostrar_aviso_atualizacao(self._atualizacoes.aviso)
        self._atualizacoes.exigir_acesso()
        return self._atualizacoes

    def _mostrar_aviso_atualizacao(self, aviso):
        from src.atualizacao.cliente import aviso as aviso_pacote
        pacote = None
        try:
            pacote = aviso_pacote(self.ctx.banco)
        except Exception:
            pacote = None
        # Pronta ao lado e sem venda aberta: dá para trocar em segundos, sem esperar o turno fechar.
        self.btn_trocar_versao.setVisible(bool(pacote and pacote.get("rapida") and self.app.hora_de_atualizar is not None))
        if pacote and pacote.get("falha"):
            self.aviso_atualizacao.setText(f"Atualização {pacote['ultima']} não foi concluída. "
                                           "Abra Atualizações do programa para tentar de novo.")
            return
        if pacote:
            espera = (f" Ela {pacote['motivo']}." if (pacote.get("motivo") or "").startswith("troca sozinho") else
                      f" Ainda não instala: {pacote['motivo']}." if pacote.get("motivo") else " O caixa está livre para instalar.")
            if pacote["obrigatoria"]:
                espera = " Atualização obrigatória." + espera
            self.aviso_atualizacao.setText(f"Versão {pacote['ultima']} {'pronta' if pacote.get('rapida') else 'baixada'}.{espera}")
            return
        self.aviso_atualizacao.setText(
            f"Atualização {aviso['ultima']} disponível. Consulte Atualizações do programa."
            if aviso else "")

    def trocar_versao(self) -> bool:
        """O botão do aviso: troca agora a versão que já está preparada."""
        from src.atualizacao.cliente import caixa_ocupado
        hora = self.app.hora_de_atualizar
        motivo = caixa_ocupado(self.ctx.banco)
        if hora is None or motivo:
            self.mensagem.setText(f"Ainda não dá para trocar: {motivo or 'a atualização está desligada neste caixa'}.")
            return False
        if QMessageBox.question(self, "Trocar de versão", "O programa fecha e volta em menos de um minuto, na tela de entrada. O "
                                "turno continua aberto. Trocar agora?") != QMessageBox.StandardButton.Yes:
            return False
        if hora.trocar():
            return True
        self.mensagem.setText("A troca não começou. O caixa segue na versão atual e tenta de novo mais tarde.")
        return False

    def contar_novidades(self) -> bool:
        """Depois de atualizar, a primeira entrada de cada operador mostra o que mudou para ele."""
        if self.app._finalizada or self.ctx.banco.caminho == ":memory:" or QApplication.activeModalWidget() is not None:
            return False
        try:
            from src.ui_qt import novidades
            lista = novidades.a_mostrar(self.ctx.banco, self.ctx.operador)
            if not lista:
                return False
            novidades.marcar_vista(self.ctx.banco, self.ctx.operador_id)
            caixa = self.janelas.get("caixa")
            pai = caixa if caixa is not None and caixa.isVisible() else self
            novidades.JanelaNovidades(lista, pai).exec()
            return True
        except Exception:  # noqa: BLE001 - é só um recado: nunca atrapalha a entrada
            logging.getLogger("pdv.qt").exception("As novidades da versão não abriram.")
            return False

    def abrir_atualizacoes(self):
        try:
            janela = self._janela_atualizacoes()
            janela.show()
            janela.raise_()
            janela.activateWindow()
            return janela
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def consultar_atualizacoes(self):
        if self.ctx.banco.caminho == ":memory:" or self.ctx.banco.remoto:     # adicional: quem atualiza é o principal
            return
        try:
            self._janela_atualizacoes().consultar_automaticamente()
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_importacao_produtos(self):
        try:
            from src.ui_qt.importar_produtos import JanelaImportarProdutos
            janela = self.janelas.get("importar_produtos")
            if janela is not None:
                janela._exigir_acesso()
            return self._unica(
                "importar_produtos",
                lambda: JanelaImportarProdutos(self.ctx, self, ao_importar=self._atualizar_produtos))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def _atualizar_produtos(self):
        janela = self.janelas.get("produtos")
        if janela is not None:
            janela.atualizar()

    def abrir_cadastro(self, chave):
        try:
            from src.ui_qt.cadastros import JanelaCadastro, exigir_acesso
            exigir_acesso(self.ctx, chave)
            return self._unica(chave, lambda: JanelaCadastro(self.ctx, chave, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def _cadastros_disponiveis(self):
        desligados = modulos_desligados(self.ctx.banco)
        disponiveis = []
        for chave, rotulo in self.CADASTROS_QT:
            entidade = self.ctx.cadastros.entidade(chave)
            if entidade.modulo not in desligados and self.ctx.pode(entidade.modulo):
                disponiveis.append((chave, rotulo))
        return disponiveis

    def escolher_cadastro_adicional(self):
        from PySide6.QtWidgets import QInputDialog
        disponiveis = self._cadastros_disponiveis()
        if not disponiveis:
            self.mensagem.setText("Seu acesso não permite outros cadastros.")
            return None
        rotulos = [rotulo for _, rotulo in disponiveis]
        escolhido, aceito = QInputDialog.getItem(
            self, "Mais cadastros", "Escolha um cadastro:", rotulos, 0, False)
        if not aceito:
            return None
        chave = next(chave for chave, rotulo in disponiveis if rotulo == escolhido)
        return self.abrir_cadastro(chave)

    def abrir_backup(self):
        try:
            return self._unica("backup", lambda: JanelaBackupExterno(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_assistente_impressora(self):
        try:
            from src.ui_qt.assistente_impressora import JanelaAssistenteImpressora
            return self._unica(
                "assistente_impressora",
                lambda: JanelaAssistenteImpressora(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_restaurar_backup(self):
        try:
            from src.ui_qt.restaurar_backup import JanelaRestaurarBackup
            janela = self.janelas.get("restaurar")
            if janela is not None and not janela.carregar():
                return None
            return self._unica(
                "restaurar", lambda: JanelaRestaurarBackup(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_fila_impressao(self):
        try:
            from src.ui_qt.fila_impressao import JanelaFilaImpressao
            return self._unica(
                "fila_impressao", lambda: JanelaFilaImpressao(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_notas_fiscais(self):
        try:
            from src.ui_qt.notas_fiscais import JanelaNotasFiscais
            return self._unica("notas_fiscais", lambda: JanelaNotasFiscais(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_composicao(self):
        try:
            from src.ui_qt.composicao import JanelaComposicao
            return self._unica(
                "composicao", lambda: JanelaComposicao(self.ctx, parent=self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    def abrir_auditoria(self):
        try:
            from src.ui_qt.auditoria import JanelaAuditoria
            # Reabrir uma janela existente também precisa revalidar a sessão no controlador.
            janela = self.janelas.get("auditoria")
            if janela is not None and not janela.atualizar():
                return None
            return self._unica("auditoria", lambda: JanelaAuditoria(self.ctx, self))
        except ErroNegocio as erro:
            self.mensagem.setText(str(erro))

    # ---------------------------------------------------------------- modo ADM por cima do caixa
    def pedir_adm(self, dialogos=None) -> bool:
        """Pede a senha do ADM e entra no modo ADM, com o caixa aberto ou só no menu. `dialogos`: os da janela do caixa."""
        if self.operador_do_caixa is not None:
            self.mostrar_modo_adm()
            return True
        if self.ctx.operador is None or self.ctx.operador.nivel >= 4:
            return False
        if dialogos is None:
            from src.ui_qt.caixa import Dialogos
            dialogos = Dialogos(self)
        senha = dialogos.pedir_texto("Entrar como ADM", "Senha do administrador (ADM):", senha=True)
        if senha is None:
            return False
        try:
            adm = self.ctx.acesso.validar_adm(senha)
        except ErroNegocio as erro:
            dialogos.erro("Entrar como ADM", str(erro))
            return False
        if adm is None:
            dialogos.erro("Entrar como ADM", "Senha inválida ou o operador não é ADM.")
            return False
        self.entrar_modo_adm(adm, self.janelas.get("caixa"))
        return True

    def entrar_modo_adm(self, adm, janela_caixa=None) -> None:
        """O ADM entra sem fechar nada: o caixa, se aberto, fica guardado (turno, venda e gaveta continuam do operador) e
        o menu passa a ser o do ADM. Volta ao operador pelo botão, pelo X do menu ou depois de 5 minutos sem mexer.

        O caixa é escondido, não só desativado: ele é janela filha do menu e abre em tela cheia, e o Windows mantém a
        filha sempre por cima da mãe. Só desativado, ele cobria o menu do ADM e o programa parecia travado."""
        self.operador_do_caixa = self.ctx.operador
        self._caixa_em_espera = janela_caixa
        self.ctx.operador = adm
        self.ctx.banco.log("adm_entrou_no_caixa", f"{adm.nome} no caixa de {self.operador_do_caixa.nome}", adm.id)
        if janela_caixa is not None:
            janela_caixa.setEnabled(False)
            janela_caixa.hide()
        self.btn_voltar_operador.setText(("Voltar ao caixa de " if janela_caixa is not None else "Voltar para ")
                                         + self.operador_do_caixa.nome)
        self.btn_voltar_operador.setVisible(True)
        self.atualizar()
        if self._vigia_adm is None:
            self._vigia_adm = _VigiaDeUso(self._timer_adm.start)
        QApplication.instance().installEventFilter(self._vigia_adm)
        self._timer_adm.start()
        self.mostrar_modo_adm()

    def mostrar_modo_adm(self) -> None:
        self.showNormal() if self.isMinimized() else self.show()
        self.raise_()
        self.activateWindow()

    def sair_modo_adm(self, motivo: str = "") -> None:
        """Fecha as telas abertas pelo ADM, devolve o operador do caixa e traz o caixa de volta."""
        if self.operador_do_caixa is None:
            return
        self._timer_adm.stop()
        if self._vigia_adm is not None:
            QApplication.instance().removeEventFilter(self._vigia_adm)
        caixa = self._caixa_em_espera
        for chave, janela in list(self.janelas.items()):
            if janela is not caixa and janela.close():
                self.janelas.pop(chave, None)
        adm = self.ctx.operador
        self.ctx.operador = self.operador_do_caixa
        self.ctx.banco.log("adm_saiu_do_caixa", f"{adm.nome if adm else 'ADM'} devolveu o caixa a "
                           f"{self.operador_do_caixa.nome}" + (f" ({motivo})" if motivo else ""),
                           adm.id if adm else None)
        self.operador_do_caixa = None
        self._caixa_em_espera = None
        self.btn_voltar_operador.setVisible(False)
        self.atualizar()
        if caixa is not None:
            caixa.setEnabled(True)
            if hasattr(caixa, "recarregar_tudo"):
                caixa.recarregar_tudo()
            caixa.show()
            caixa.raise_()
            caixa.activateWindow()

    def fechar_filhos(self):
        if self.operador_do_caixa is not None:
            self.sair_modo_adm(motivo="sessão encerrada")
        for janela in list(self.janelas.values()):
            if not janela.close():
                return False
        self.janelas.clear()
        if self._atualizacoes is not None:
            self._atualizacoes.cancelar_consulta()
            self._atualizacoes.close()
        return True

    def closeEvent(self, evento):
        if self._fechamento_autorizado:
            self._timer.stop()
            self._primeiro_uso_timer.stop()
            self._novidades_timer.stop()
            self._atualizacoes_timer.stop()
            evento.accept()
        elif self.operador_do_caixa is not None:          # X no modo ADM: volta ao operador, não fecha o sistema
            evento.ignore()
            self.sair_modo_adm()
        elif self.app.encerrar(confirmar=True):
            evento.accept()
        else:
            evento.ignore()


class _VigiaDeUso(QObject):
    """Qualquer tecla ou clique no modo ADM reinicia a contagem dos 5 minutos."""

    def __init__(self, ao_usar):
        super().__init__()
        self._ao_usar = ao_usar

    def eventFilter(self, objeto, evento):  # noqa: N802 - nome do Qt
        if evento.type() in (QEvent.KeyPress, QEvent.MouseButtonPress, QEvent.Wheel):
            self._ao_usar()
        return False


# Telas que mexem no arquivo do banco, no backup, na nuvem ou na atualização: num caixa adicional ficam desligadas.
SO_NO_PRINCIPAL = ("estoque_inteligente", "movel", "servidor_loja", "utilitarios", "atualizacoes", "backup", "restaurar", "verificar_backup",
                    "porteiro")


class App:
    """Coordenação de sessão. Banco injetado pertence ao chamador e não é fechado."""

    def __init__(self, banco=None, aplicacao=None):
        self.aplicacao = aplicacao or QApplication.instance()
        if self.aplicacao is None:
            raise RuntimeError("Crie QApplication antes de construir App.")
        self.banco = banco if banco is not None else BancoDados()
        self._banco_proprio = banco is None
        self.ctx = Contexto(self.banco)
        self.login = None
        self.principal = None
        self.servicos = []
        self.rede_caixas = None                     # no caixa principal: atendimento aos caixas adicionais
        self.estado_servicos = []
        self._iniciada = False
        self._finalizada = False
        self._servicos_habilitados = False
        self._gancho_anterior = None
        self._gancho = None
        self.hora_de_atualizar = None               # troca de versão com o caixa parado (src/ui_qt/hora_de_atualizar.py)
        self._cara = ""                             # o visual que está na tela (src/core/visual_da_casa.py)
        self._timer_marca = None
        # A App não é QObject: sinal para método dela só por `ligar_metodo` (o porquê está em sinais.py).
        self._ao_sair = sinais.ligar_metodo(self.aplicacao.aboutToQuit, self, "finalizar")

    def iniciar(self, servicos=True):
        if self._iniciada:
            return
        self._iniciada = True
        self._gancho_anterior = sys.excepthook
        self._gancho = self._erro_na_tela
        sys.excepthook = self._gancho
        self._servicos_habilitados = servicos and self.banco.caminho != ":memory:"
        edicao.preparar(self.banco)                 # adega: perfil na primeira entrada e módulos de boate sempre desligados
        from src.core.erros_caixa import ligar as ligar_erros
        ligar_erros(self.banco)
        try:
            cuidar_da_logo(self.banco)
        except Exception:  # noqa: BLE001 - a logo é enfeite: o caixa abre sem ela
            logging.getLogger("pdv.qt").exception("A logo da loja não pôde ser guardada no banco.")
        if not self.conferir_marca():               # o visual da loja falhou: as cores de sempre
            tema.aplicar(self.aplicacao, self.banco.cfg("tema_visual") or "escuro")
        if self._servicos_habilitados:
            self._timer_marca = QTimer()
            self._timer_marca.setInterval(20_000)            # a data de um arquivo e três valores do banco
            sinais.ligar_metodo(self._timer_marca.timeout, self, "conferir_marca")
            self._timer_marca.start()
            if self.banco.remoto:
                # Caixa adicional: só a impressora é dele. Backup, nuvem, porteiro e licença rodam no caixa principal.
                classes = ((ServicoFilaImpressao, "Impressão"),)
            else:
                idade = self.ctx.utilitarios.idade_backup_horas()
                if idade is None or idade >= 12:
                    self.ctx.utilitarios.backup_automatico("início")
                classes = ((ServicoFilaImpressao, "Impressão"),
                           (ServicoPonte, "Ponte de licenças"), (ServicoPorteiro, "Porteiro"),
                           (ServicoCozinha, "Cozinha web"),
                           (ServicoTotem, "Autoatendimento"),
                           (ServicoMovel, "Venda no celular"),
                           (ServicoDaLoja, "Servidor da loja"),
                           (ServicoAtualizacao, "Atualização do programa"),
                           (ServicoFiscal, "NFC-e (cupom fiscal)"),
                           (ServicoSincronizacao, "Sincronização da nuvem"),
                           (rede.ServicoRedeCaixas, "Caixas da loja"),
                           (ServicoHotspot, "Wi-Fi próprio dos caixas"))
            for classe, nome in classes:
                servico = None
                try:
                    servico = classe(self.banco.caminho)
                    if classe is rede.ServicoRedeCaixas:
                        self.rede_caixas = servico       # a tela Caixas da loja liga e desliga por ele, mesmo se falhar agora
                    servico.iniciar()
                    self.servicos.append(servico)
                    self.estado_servicos.append(f"{nome}: serviço iniciado (não confirma entrega)")
                except Exception as erro:
                    if servico is not None:
                        servico.parar()
                    if servico is not None and servico is self.rede_caixas:
                        servico.ultimo_erro = str(erro)
                        self.servicos.append(servico)    # pode ser religado pela tela: precisa parar na saída
                    logging.getLogger("pdv.qt").exception("Serviço %s indisponível.", nome)
                    self.estado_servicos.append(f"{nome}: indisponível; veja o log")
        else:
            self.estado_servicos = ["Serviços de arquivo não iniciados"]
        if self.banco.remoto and self.banco.caminho != ":memory:":
            # Caixa adicional parado na entrada também percebe quando o principal se atualiza (e se atualiza junto).
            self._sonda_principal = rede.SondaPrincipal(self.banco.caminho)
            self._sonda_principal.iniciar()
            self._vigia_principal = QTimer()
            self._vigia_principal.setInterval(VIGIA_PRINCIPAL_MS)
            sinais.ligar_metodo(self._vigia_principal.timeout, self, "_vigiar_principal")
            self._vigia_principal.start()
        if self._servicos_habilitados:
            self._ligar_vigia_travamento()
            if not self.banco.remoto:
                self._ligar_atualizacao()
        self.entrar()

    def _ligar_atualizacao(self) -> None:
        try:
            from src.atualizacao.cliente import registrar_versao
            from src.ui_qt.hora_de_atualizar import HoraDeAtualizar
            registrar_versao(self.banco)
            self.hora_de_atualizar = HoraDeAtualizar(self)
            self.hora_de_atualizar.iniciar()
        except Exception:  # noqa: BLE001 - sem isto o caixa vende igual, só atualiza na tela de entrada
            logging.getLogger("pdv.qt").exception("A troca de versão com o caixa parado ficou desligada.")

    def fechar_para_atualizar(self) -> None:
        """A troca já foi pedida ao Windows: fecha sem perguntar nada. O programa reabre sozinho na versão nova."""
        self.finalizar()
        self.aplicacao.quit()

    def _ligar_vigia_travamento(self) -> None:
        """Tela congelada vira registro com o lugar onde parou (src/core/vigia_travamento.py). Primeiro registra o
        travamento de uma sessão anterior que o operador fechou travada."""
        from src.core import vigia_travamento
        try:
            arquivo = registro.pasta_logs() / vigia_travamento.NOME_ARQUIVO
            vigia_travamento.registrar_pendente(arquivo, self.banco)
            self._vigia_travamento = vigia_travamento.VigiaTravamento(arquivo)
            self._batida_tela = QTimer()
            self._batida_tela.setInterval(int(vigia_travamento.INTERVALO_S * 1000))
            sinais.ligar_metodo(self._batida_tela.timeout, self, "_tela_viva")
            self._batida_tela.start()
            self._vigia_travamento.iniciar()
        except Exception:  # noqa: BLE001 - o vigia é diagnóstico: sem ele o caixa segue igual
            logging.getLogger("pdv.qt").exception("Vigia de travamento indisponível.")

    def _tela_viva(self) -> None:
        vigia = getattr(self, "_vigia_travamento", None)
        episodio = vigia.bater() if vigia is not None else None
        if episodio is not None and not self._finalizada:
            from src.core import vigia_travamento
            with rede.consulta_de_tela():             # registrar não pode, ele mesmo, segurar a tela
                vigia_travamento.registrar_pendente(vigia.arquivo, self.banco, episodio)

    def _vigiar_principal(self) -> None:
        if self._finalizada or getattr(self, "_atualizando_adicional", False):
            return
        sonda = getattr(self, "_sonda_principal", None)          # quem pergunta é a sonda, noutra linha: aqui só se lê
        erro = sonda.versao_diferente if sonda is not None else None
        if erro is not None:
            self._atualizar_adicional_em_uso(erro)

    def _erro_na_tela(self, tipo, valor, traceback):
        registro.registrar_excecao(tipo, valor, traceback, "tela Qt")
        if not self._finalizada and self._atualizar_adicional_em_uso(valor):
            return
        if not self._finalizada and isinstance(valor, rede.ErroLigacao):
            QMessageBox.warning(self.principal or self.login, "Caixa principal fora do ar", str(valor))
        elif not self._finalizada:
            QMessageBox.critical(
                self.principal or self.login, "Erro nesta tela",
                "Ocorreu um erro inesperado. O que já estava gravado foi preservado. "
                "Consulte o log; se repetir, reinicie o programa.")

    def _atualizar_adicional_em_uso(self, erro) -> bool:
        """O principal se atualizou com este caixa adicional aberto: oferece instalar a mesma versão já. A venda aberta
        fica no banco do principal e continua lá quando este caixa reabrir."""
        from src.atualizacao import adicional
        if getattr(self, "_atualizando_adicional", False) or not adicional.pode_atualizar(erro):
            return False
        self._atualizando_adicional = True
        try:
            pai = self.principal or self.login
            ninguem_usando = getattr(self.ctx, "operador", None) is None      # na tela de entrada: atualiza sem perguntar
            if not ninguem_usando and QMessageBox.question(
                    pai, "Caixa principal atualizado",
                    f"O caixa principal foi atualizado para a versão {erro.versao_principal}. Este caixa precisa da "
                    "mesma versão para continuar.\n\nAtualizar agora? O programa fecha e reabre sozinho; o que está "
                    "aberto fica guardado no caixa principal.",
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.Yes) != QMessageBox.StandardButton.Yes:
                return False
            from src.ui_qt.rede_caixas import atualizar_adicional
            resultado = atualizar_adicional(pai, erro)
            if resultado.get("acao") == "instalar":
                self.finalizar()
                self.aplicacao.quit()
                return True
            QMessageBox.warning(pai, "Caixa adicional", resultado.get("mensagem") or str(erro))
            return True
        finally:
            self._atualizando_adicional = False

    def vestir(self) -> None:
        """Repinta o programa inteiro com o visual em uso, também o que já está aberto."""
        self._cara = visual_da_casa.assinatura()
        aplicar_icone(self.aplicacao)
        tema.aplicar(self.aplicacao, self.banco.cfg("tema_visual") or "escuro")
        if self.login is not None:
            self.login.vestir()
        if self.principal is not None:
            self.principal.vestir()

    def conferir_marca(self) -> bool:
        """A logo, a cor da casa e a marca exclusiva podem mudar com o programa aberto (pela tela, pela retaguarda ou pela
        central): as telas se repintam na hora, sem fechar nada. Enfeite nunca derruba o caixa."""
        try:
            if marca.mudou():
                marca.recarregar()
            if not self.banco.remoto or not self._cara:     # caixa adicional: só ao abrir, para não ir à rede à toa
                visual_da_casa.vestir(self.banco)
            if visual_da_casa.assinatura() == self._cara:
                return False
            nova = marca.atual()
            if nova is not None and self.banco.cfg("marca_exclusiva") != nova.chave:
                # A cara do cliente nasce no fundo dela; quem preferir o claro troca no menu e a escolha fica.
                self.banco.cfg_set("marca_exclusiva", nova.chave)
                self.banco.cfg_set("tema_visual", "escuro")
            self.vestir()
            if nova is not None:
                from src.hardware import atalho_windows
                atalho_windows.criar_em_segundo_plano(nova)
            return True
        except Exception:  # noqa: BLE001
            logging.getLogger("pdv.qt").exception("O visual da loja não pôde ser aplicado.")
            return False

    def entrar(self):
        if self._finalizada:
            return
        self._marcar_tela_entrada(True)          # parado aqui, sem venda aberta: a atualização pode trocar o programa
        self.login = JanelaLogin(self.ctx)
        sinais.ligar_metodo(self.login.accepted, self, "_autenticado")
        sinais.ligar_metodo(self.login.rejected, self, "encerrar")
        self.login.show()

    def _autenticado(self):
        operador = self.login.operador
        if operador is None:
            return
        self.ctx.operador = operador
        self._marcar_tela_entrada(False)
        self.banco.log("login", operador.nome, operador.id)
        self.login.deleteLater()
        self.login = None
        self.principal = JanelaPrincipal(self)
        tema.ajustar_janela(self.principal)
        self.principal.show()
        if not self.ctx.config.loja_cadastrada() and self.ctx.pode("cfg_loja"):
            self.principal._primeiro_uso_timer.start(150)
        self.principal._atualizacoes_timer.start()
        self.principal.consultar_atualizacoes()
        if self.principal.edicao.inicio == "hotel":
            self.principal.abrir_inicio_hotel()          # o hotel começa na recepção, nunca no caixa de PDV
        elif operador.so_caixa:
            self.principal.abrir_caixa()
        self.principal._novidades_timer.start(600)          # depois de a tela aparecer

    def _marcar_tela_entrada(self, aberta: bool) -> None:
        from src.atualizacao.cliente import CHAVE_TELA_ENTRADA
        from src.core import formatacao as fmt_
        try:
            self.banco.cfg_set(CHAVE_TELA_ENTRADA, fmt_.agora() if aberta else "")
        except Exception:                                  # noqa: BLE001 - só um aviso para a atualização
            pass

    def encerrar_sessao(self, confirmar=False):
        if self._finalizada or self.ctx.operador is None:
            return False
        if confirmar and QMessageBox.question(
                self.principal, "Encerrar sessão", "Voltar à tela de entrada? O turno não será fechado.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return False
        if self.principal and not self.principal.fechar_filhos():
            return False
        self.banco.log("logout", self.ctx.operador.nome, self.ctx.operador_id)
        self.ctx.operador = None
        if self.principal:
            self.principal._fechamento_autorizado = True
            self.principal.close()
            self.principal.deleteLater()
            self.principal = None
        self.entrar()
        return True

    def encerrar(self, confirmar=False):
        if self._finalizada:
            return True
        if confirmar and QMessageBox.question(
                self.principal, f"Fechar {marca.nome()}", "Fechar o programa? O turno aberto será preservado.",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return False
        if self.principal and not self.principal.fechar_filhos():
            return False
        self.finalizar()
        self.aplicacao.quit()
        return True

    def finalizar(self):
        if self._finalizada:
            return
        self._finalizada = True
        vigia = getattr(self, "_vigia_principal", None)
        if vigia is not None:
            vigia.stop()
        if self._timer_marca is not None:
            self._timer_marca.stop()
        if self.hora_de_atualizar is not None:
            self.hora_de_atualizar.parar()
        sonda = getattr(self, "_sonda_principal", None)
        if sonda is not None:
            sonda.parar()
        from src.ui_qt.trabalho import terminar
        terminar()                                   # backup do fechamento ainda gravando: espera acabar
        batida = getattr(self, "_batida_tela", None)
        if batida is not None:
            batida.stop()
        travamento = getattr(self, "_vigia_travamento", None)
        if travamento is not None:
            travamento.parar()
        if self._gancho is not None and sys.excepthook is self._gancho:
            sys.excepthook = self._gancho_anterior
        try:
            if self.login:
                self.login.cancelar_consulta()
                self.login.close()
                self.login.deleteLater()
                self.login = None
            if self.principal:
                self.principal._timer.stop()
                self.principal.fechar_filhos()
                self.principal._fechamento_autorizado = True
                self.principal.close()
                self.principal.deleteLater()
                self.principal = None
            if self.ctx.operador:
                self.banco.log("logout", self.ctx.operador.nome, self.ctx.operador_id)
                self.ctx.operador = None
            if self._servicos_habilitados and not self.banco.remoto:
                self.ctx.utilitarios.backup_automatico("saída", minimo_min=60)
        finally:
            for servico in self.servicos:
                try:
                    servico.parar()
                except Exception:
                    logging.getLogger("pdv.qt").exception("Falha ao parar serviço.")
            self.servicos.clear()
            if self._banco_proprio:
                self.banco.fechar()


def preparar_inicio(parent=None):
    """Mesmas APIs de proteção do bootstrap, com perguntas exclusivamente Qt."""
    from src.core.instancia import InstanciaUnica
    from src.database import protecao

    registro.configurar_logs()
    caminho = caminho_padrao()
    remoto = rede.eh_remoto(caminho)
    # Caixa adicional: o banco está no caixa principal; aqui só existe o arquivo da ligação, e é ele que leva a trava.
    trava = InstanciaUnica(rede.arquivo_ligacao() if remoto else caminho)
    if not trava.adquirir():
        nome = marca.nome()
        QMessageBox.warning(parent, nome, f"O {nome} já está aberto neste computador. Use a janela existente.")
        return None
    if remoto:
        return trava                    # integridade, backup e restauração são conferidos no caixa principal
    try:
        resultado = protecao.preparar_banco(
            caminho, lambda titulo, mensagem: QMessageBox.question(
                parent, titulo, mensagem, QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes)
        if resultado == "cancelado":
            trava.liberar()
            return None
        if resultado == "restaurado":
            QMessageBox.information(parent, marca.nome(), "Backup restaurado. O programa abrirá com os dados dele.")
        return trava
    except BaseException:
        trava.liberar()
        raise


def aplicar_icone(aplicacao) -> bool:
    """Ícone da edição (WillPDV ou Will Adega), ou o da marca exclusiva do cliente, em todas as janelas (barra de título e
    de tarefas). Ícone é enfeite: nunca impede o caixa de abrir."""
    try:
        propria = marca.atual()
        arquivo = Path(propria.icone) if propria is not None else edicao.pasta_recursos() / edicao.atual().icone
        if not arquivo.is_file():
            return False
        aplicacao.setWindowIcon(QIcon(str(arquivo)))
        return True
    except Exception:  # noqa: BLE001
        return False


VIGIA_PRINCIPAL_MS = 60_000


def main():
    """Entrada de produção; nunca continua se a proteção inicial falhar."""
    existente = QApplication.instance()
    aplicacao = existente or QApplication(sys.argv[:1])
    aplicar_icone(aplicacao)
    aplicacao.setQuitOnLastWindowClosed(False)
    tema.aplicar(aplicacao)
    trava = None
    app = None
    ciclo_transferido = False
    try:
        trava = preparar_inicio()
        if trava is None:
            return 1
        while app is None:
            try:
                app = App(aplicacao=aplicacao)
            except rede.ErroLigacao as erro:
                from src.atualizacao import adicional
                from src.ui_qt.rede_caixas import atualizar_adicional, perguntar_sem_ligacao
                if adicional.pode_atualizar(erro):
                    # Principal atualizado: este caixa instala a mesma versão sozinho (parado, sem venda aqui).
                    resultado = atualizar_adicional(None, erro)
                    if resultado.get("acao") == "instalar":
                        return 0                    # o instalador fecha e reabre o programa
                    erro = rede.ErroLigacao(f"{erro}\n\n{resultado.get('mensagem') or ''}".strip())
                escolha = perguntar_sem_ligacao(None, erro)
                if escolha == "tentar":
                    adicional.esquecer_tentativa()      # o operador pediu: pode tentar instalar de novo
                if escolha == "fechar":
                    return 1
                if escolha == "desligar":       # volta ao banco deste computador: recomeça a proteção pelo arquivo
                    rede.remover_ligacao()
                    trava.liberar()
                    trava = preparar_inicio()
                    if trava is None:
                        return 1
        app.iniciar()
        if existente is not None:
            # O hospedeiro já controla exec(); conserva o ciclo e a trava até aboutToQuit.
            aplicacao._willpdv_qt = app
            aplicacao.aboutToQuit.connect(lambda: trava.liberar())     # lambda: a trava não é QObject (sinais.py)
            ciclo_transferido = True
            return 0
        return aplicacao.exec()
    except Exception:
        registro.registrar_excecao(*sys.exc_info(), "início Qt")
        nome = marca.nome()
        QMessageBox.critical(None, f"{nome} • Falha no início",
                             f"Não foi possível iniciar o {nome}. Consulte o log e reinicie o programa.")
        return 1
    finally:
        if not ciclo_transferido:
            try:
                if app is not None:
                    app.finalizar()
            finally:
                if trava is not None:
                    trava.liberar()


def autoteste(pasta: Path) -> list[str]:
    """Contrato do autoteste empacotado; banco efêmero em memória, sem rede/serviços."""
    import os
    from PySide6.QtCore import QCoreApplication, QEvent

    existente = QApplication.instance()
    if existente is None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    aplicacao = existente or QApplication([])
    foto = _fotografar_funcoes_do_executavel()
    banco = BancoDados(":memory:")
    app = None
    try:
        app = App(banco, aplicacao)
        tema.aplicar(aplicacao)
        # A tela de entrada nasce e morre como em toda troca de operador: é quando as ligações com a App se desfazem.
        for _ in range(2):
            app.entrar()
            aplicacao.processEvents()
            entrada, app.login = app.login, None
            if entrada is None or not entrada.isVisible():
                raise RuntimeError("A tela de entrada Qt não abriu.")
            entrada.cancelar_consulta()
            entrada.deleteLater()
            QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        app.ctx.operador = app.ctx.acesso.autenticar("ADM", "ADM")
        app.principal = JanelaPrincipal(app)
        app.principal.show()
        produtos = app.principal.abrir_cadastro("produtos")
        operadores = app.principal.abrir_cadastro("operadores")
        aplicacao.processEvents()
        if not all(janela is not None and janela.isVisible()
                   for janela in (app.principal, produtos, operadores)):
            raise RuntimeError("Uma das janelas Qt não abriu.")
        telas_administrativas = (
            app.principal.abrir_configuracoes, app.principal.abrir_maquinas,
            app.principal.abrir_acessos,
            app.principal.abrir_utilitarios, app.principal.abrir_atualizacoes,
            app.principal.abrir_estoque,
            app.principal.abrir_alertas, app.principal.abrir_promocoes,
            app.principal.abrir_retornaveis,
            app.principal.abrir_devolucoes, app.principal.abrir_diagnostico,
            app.principal.abrir_verificar_backup,
        )
        for abrir in telas_administrativas:
            janela = abrir()
            if janela is None or not janela.isVisible():
                raise RuntimeError(f"A tela Qt {abrir.__name__} não abriu.")
        from src.ui_qt.comissao import DialogoAcerto, DialogoComissao
        for chave, valor in (("imprimir_via_comissao", "N"), ("comissao_na_linha", "S"),
                             ("comissao_em_pontos", "N"), ("comissao_pede_shows", "N"),
                             ("posicao_padrao", "comanda"), ("num_comandas", "300")):
            banco.cfg_set(chave, valor)
        # Cenário efêmero: não ativa licença nem altera a exigência do executável comercial.
        from src.core.formatacao import agora
        banco.inserir("turnos", {"numero": 1, "terminal": app.ctx.turnos.terminal,
                                "operador_id": app.ctx.operador_id, "aberto_em": agora(),
                                "valor_inicial_cent": 10000, "status": "aberto"})
        from src.ui_qt.fechamento import DialogoFechamento
        conferencia = DialogoFechamento(
            app.ctx, app.ctx.turnos.atual()["id"], 10000, app.principal)
        conferencia.show()
        aplicacao.processEvents()
        if not conferencia.isVisible():
            raise RuntimeError("A conferência de fechamento Qt não abriu.")
        conferencia.close()
        conferencia.deleteLater()
        caixa = app.principal.abrir_caixa()
        if caixa is None or not caixa.isVisible():
            raise RuntimeError("O caixa Qt não abriu.")
        caixa.ent_pos.setText("180")
        caixa.btn_chamar.click()
        if caixa.venda_id is None:
            raise RuntimeError("O caixa Qt não abriu a comanda de teste.")
        caixa.ent_codigo.setText(app.ctx.comissoes.codigo())
        caixa.btn_lancar.click()
        if not caixa.modo_comissao or caixa.ent_codigo.text() != "180":
            raise RuntimeError("O código de comissão não ativou o modo na linha.")
        caixa.ent_qtd.setText("15,00")
        caixa.btn_lancar.click()
        if caixa.modo_comissao or app.ctx.comissoes.pendente(180) != 1500:
            raise RuntimeError("A comissão Qt não foi gravada corretamente.")
        painel = caixa.abrir_comissoes()
        if not painel.isVisible() or not painel.selecionar_garota(180):
            raise RuntimeError("A comissão não apareceu no painel Qt.")
        dialogo = DialogoComissao(caixa, app.ctx, "180")
        dialogo.ent_valor.setText("15,00")
        dialogo.gravar()
        if dialogo.resultado != (180, 1500):
            raise RuntimeError("O diálogo Qt de comissão não converteu o valor.")
        acerto = DialogoAcerto(caixa, app.ctx, 180, "", 1500, 1)
        acerto.ent_pix.setText("15,00")
        acerto.confirmar()
        if acerto.resultado != {"do_caixa": False, "shows": 0, "valor_show_cent": 0, "pix_cent": 1500, "vale_cent": 0,
                                 "zerado": False, "nome": "", "consumos_ids": []}:
            raise RuntimeError("O diálogo Qt de acerto não validou o pagamento.")
        caixa.liberar_saida()
        if caixa.venda_id is not None or banco.cfg_int("ultimo_ticket_saida", 0) != 1:
            raise RuntimeError("A saída Qt não liberou a comanda.")
        if app.ctx.comissoes.pendente(180) != 1500:
            raise RuntimeError("A saída alterou indevidamente a comissão pendente.")
        resultado = ["Qt Widgets: entrada, menu principal e cadastros de produtos/operadores abrem; "
                     "banco em memória, sem rede nem serviços",
                     "caixa Qt: comissão na linha, painel, diálogos de comissão/acerto e saída sem consumo conferidos",
                     "configurações, máquinas, acessos, utilitários, atualizações e estoque abrem sem rede nem hardware"]
    finally:
        if app is not None:
            app.finalizar()
            aplicacao.aboutToQuit.disconnect(app._ao_sair)
        aplicacao.processEvents()
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        banco.fechar()
    # Só depois de tudo fechado: é ao morrer a janela que emite o sinal que a referência a mais é solta.
    soltas = sinais.funcoes_soltas(foto)
    if soltas:
        raise RuntimeError("Sinal do Qt ligado direto a método de objeto que não é QObject (use "
                           "src.ui_qt.sinais.ligar_metodo): " + "; ".join(soltas[:10]))
    if foto:
        resultado.append(f"sinais do Qt: {len(foto)} funções de classe com a contagem de referências intacta")
    return resultado


def _fotografar_funcoes_do_executavel():
    """No executável (código compilado), carrega todos os módulos e fotografa as funções antes de abrir telas; no
    código-fonte devolve lista vazia, porque lá o defeito das ligações não existe (ver sinais.py)."""
    if not sinais.compilado(App.encerrar):
        return []
    import importlib
    from src.autoteste import MODULOS
    for nome in MODULOS:
        importlib.import_module(nome)
    return sinais.fotografar_funcoes()


if __name__ == "__main__":
    sys.exit(main())
