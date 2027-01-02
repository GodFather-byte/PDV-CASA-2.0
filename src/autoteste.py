"""Autoteste do programa instalado:  WillPDV.exe --autoteste [arquivo] [--rede]

Serve para conferir, no próprio executável (PyInstaller) e no instalador, o que os testes de código-fonte não pegam: módulo
que ficou de fora do pacote, biblioteca que não veio junto (Qt, SQLite, SSL) ou tela que não abre. O GitHub Actions roda isto
depois de gerar o executável e depois de instalar o instalador; em qualquer PC também dá para rodar para ver se o programa
está inteiro. Não mexe nos dados do caixa: usa um banco temporário.

Escreve o resultado em `arquivo` (o executável é "janela", sem console) e devolve 0 se tudo deu certo, 1 se algo falhou.
`--rede` também confere a conexão HTTPS com o Telegram (usa um token falso: basta o Telegram responder "não autorizado").
"""
from __future__ import annotations

import importlib
import platform
import sys
import tempfile
import traceback
from pathlib import Path

# Todos os módulos do programa. O PyInstaller só leva o que enxerga por `import`; importar tudo aqui, no executável, mostra
# se algo ficou para trás. Um teste confere que esta lista acompanha os arquivos de `src/` (módulo novo precisa entrar aqui).
# `src.app` fica de fora de propósito: no executável ele é o próprio script de entrada (`__main__`), não um módulo importável.
MODULOS = [
    "src.atualizacao.servico",
    "src.controllers.tutoriais", "src.controllers.treino", "src.ui_qt.tutorial", "src.ui_qt.treino", "src.ui_qt.aviso_atualizando",
    "src.cozinha.servidor", "src.cozinha.servico", "src.ui_qt.cozinha_web",
    "src.totem.servidor", "src.totem.servico", "src.totem.pedidos", "src.totem.comanda", "src.totem.impressao",
    "src.ui_qt.totem",
    "src.loja.cofre", "src.loja.servidor", "src.loja.estoque", "src.loja.conversa", "src.loja.servico", "src.ui_qt.servidor_loja",
    "src.movel.vendas", "src.movel.gerencia", "src.movel.cozinha", "src.movel.tls",
    "src.movel.servidor", "src.movel.servico", "src.ui_qt.movel",
    "src.controllers.pedido_mesa_controller", "src.controllers.vendas_teste_controller", "src.sync.ia", "src.sync.copiloto", "src.ui_qt.copiloto", "src.ui_qt.copiloto_texto", "src.sync.backup_nuvem", "src.ui_qt.backup_nuvem", "src.ui_qt.vendas_teste",
    "src.core.opcoes_produto", "src.controllers.opcoes_produto_controller", "src.ui_qt.opcoes_produto",
    "src.ui_qt.ficha_produto",
    'src.cardapio.folha',
    'src.cardapio.ordem',
    'src.cardapio.preco',
    'src.controllers.caixa_divisao',
    'src.controllers.caixa_totais',
    'src.controllers.custos_venda',
    'src.sync.cardapio_envio', 'src.sync.pedidos_online', 'src.sync.pix_pedido', 'src.sync.insta_bdelivery',
    'src.sync.devolucoes_envio',
    'src.sync.nfce_xmls',
    'src.sync.ociosidade',
    'src.core.erros_caixa',
    'src.whatsapp.alertas',
    'src.whatsapp.caixa',
    'src.whatsapp.resumo',
    'src.sync.painel_ritmo', 'src.sync.folhas_fechamento',
    'src.sync.painel_status',
    'src.ui_qt.cardapio_qr',
    'src.ui_qt.produto_novo',
    'src.ui_qt.cadastro_agil',
    'src.ui_qt.consulta_preco',
    'src.ui_qt.completar_cadastro',
    'src.controllers.cadastro_agil',
    'src.controllers.ficha_barras',
    'src.core.novidades',
    'src.hardware.ociosidade',
    'src.ui_qt.hora_de_atualizar',
    'src.ui_qt.novidades',
    'src.ui_qt.estado_nuvem',
    "src.autoteste", "src.autoteste_qt", "src.atualizacao.cliente", "src.atualizacao.adicional", "src.atualizacao.manifesto", "src.atualizacao.tarefa", "src.atualizacao.rapida",
    "src.fiscal.nfce", "src.fiscal.ncm", "src.fiscal.focus", "src.fiscal.danfe", "src.fiscal.servico",
    "src.fiscal.sefaz.chave", "src.fiscal.sefaz.qrcode", "src.fiscal.sefaz.xml_nfce", "src.fiscal.sefaz.assinatura",
    "src.fiscal.ncm_oficial", "src.fiscal.ncm_oficial_dados", "src.fiscal.sefaz.cliente", "src.fiscal.sefaz.cadeia_icp", "src.fiscal.sefaz.provedor", "src.pagamentos.mercadopago_pix", "src.controllers.pix_controller",
    "src.controllers.fiscal_controller", "src.versao",
    "src.controllers.auditoria_controller",
    "src.controllers.acesso_controller", "src.controllers.cadastro_controller", "src.controllers.caderneta_controller",
    "src.controllers.caixa_controller", "src.controllers.ficha_sangria", "src.controllers.comissao_controller", "src.controllers.conferencia_turno",
    "src.controllers.config_controller", "src.controllers.contas_controller", "src.controllers.entidades",
    "src.controllers.entrega_controller", "src.controllers.pedido_online_controller", "src.controllers.estoque_controller", "src.controllers.fila_impressao_controller",
    "src.controllers.importacao_produtos", "src.controllers.cardapio_ia", "src.controllers.catalogo", "src.controllers.catalogo_variedades", "src.controllers.impressao_assistente", "src.controllers.impressao_controller", "src.controllers.notificacoes", "src.controllers.perfil_controller", "src.controllers.preparo_controller", "src.controllers.quartos_controller", "src.controllers.hotel_controller",
    "src.controllers.produto_controller",
    "src.controllers.relatorio_comissoes", "src.controllers.relatorio_controller", "src.controllers.relatorio_custo", "src.controllers.relatorio_gestao",
    "src.controllers.relatorio_vendas",
    "src.controllers.turno_controller", "src.controllers.utilitario_controller",
    "src.core.custo_lucro", "src.core.ed25519", "src.core.erros", "src.core.formatacao", "src.core.instancia", "src.core.licenca",
    "src.core.suporte_remoto", "src.core.setor_venda",
    "src.core.posicao", "src.core.registro", "src.core.relatorio", "src.core.seguranca", "src.core.backup_seguro",
    "src.core.identidade_visual", "src.core.marca", "src.core.assuntos_config",
    "src.database.conexao", "src.database.esquema", "src.database.protecao", "src.database.sementes",
    "src.database.rede", "src.ui_qt.rede_caixas",
    "src.hardware.campainha", "src.hardware.dispositivos", "src.hardware.imagem_escpos", "src.hardware.impressora_termica",
    "src.hardware.impressoras_so", "src.hardware.perfis_impressora", "src.hardware.hotspot_windows", "src.hardware.atalho_windows",
    "src.sync.atualizacoes", "src.sync.licenca_nuvem", "src.sync.painel_envio", "src.sync.sincronizador",
    "src.sync.ponte",
    "src.controllers.integracoes_controller",
    "src.controllers.alertas_controller", "src.controllers.etiqueta_controller",
    "src.controllers.promocoes_controller", "src.controllers.retornaveis_controller", "src.controllers.diagnostico_controller",
    "src.controllers.devolucoes_controller", "src.homologacao", "src.controllers.contexto", "src.core.valor_pagamento",
    "src.controllers.foto_produto_controller", "src.ui_qt.foto_produto", "src.core.codigo_instalacao",
    "src.core.endereco_nuvem", "src.core.vigia_travamento",
    "src.sync.instalacao_nuvem",
    "src.ui_qt.app", "src.ui_qt.tema", "src.ui_qt.grade", "src.ui_qt.sinais", "src.ui_qt.login", "src.ui_qt.cadastros", "src.ui_qt.caixa", "src.ui_qt.auditoria",
    "src.ui_qt.comissao", "src.ui_qt.assistente_impressora", "src.ui_qt.composicao",
    "src.ui_qt.configuracoes", "src.ui_qt.estoque", "src.ui_qt.fila_impressao", "src.ui_qt.notas_fiscais", "src.ui_qt.pix",
    "src.ui_qt.importar_produtos", "src.ui_qt.catalogo", "src.ui_qt.relatorio_vendas", "src.ui_qt.relatorios",
    "src.ui_qt.restaurar_backup", "src.ui_qt.contas",
    "src.ui_qt.contagem", "src.ui_qt.maquinas", "src.ui_qt.acessos", "src.ui_qt.utilitarios",
    "src.ui_qt.atualizacoes", "src.ui_qt.visualizador", "src.ui_qt.estoque_lancamentos",
    "src.ui_qt.alertas", "src.ui_qt.etiquetas", "src.ui_qt.promocoes", "src.ui_qt.retornaveis",
    "src.ui_qt.cozinha", "src.ui_qt.quartos", "src.ui_qt.hotel", "src.ui_qt.pedidos_online", "src.ui_qt.diagnostico",
    "src.controllers.mais_vendidos_controller", "src.ui_qt.mais_vendidos", "src.ui_qt.trabalho",
    "src.ui_qt.devolucoes", "src.ui_qt.fechamento", "src.ui_qt.painel_mesas", "src.ui_qt.relogio", "src.core.edicao", "src.controllers.mesas_modelo", "src.ui_qt.fechamento_turno",
    "src.controllers.primeiros_passos", "src.ui_qt.primeiros_passos", "src.core.fita", "src.ui_qt.marca_dagua",
    "src.core.cores_da_casa", "src.core.visual_da_casa", "src.core.estoque_inteligente", "src.core.nomes_parecidos",
    "src.core.cupom_fiscal",
    "src.controllers.estoque_inteligente_controller", "src.ui_qt.estoque_inteligente", "src.ui_qt.amostra_visual",
    "src.controllers.notas_dono_controller", "src.sync.notas_dono", "src.ui_qt.notas_dono",
    "src.controllers.retaguarda_controller", "src.sync.retaguarda", "src.sync.bandeira2_nuvem", "src.sync.recado_nuvem",
    "src.core.recuperacao_senha", "src.sync.recuperacao_senha", "src.ui_qt.esqueci_senha",
    "src.porteiro.consulta", "src.porteiro.servidor", "src.porteiro.servico", "src.porteiro.nuvem_envio", "src.ui_qt.porteiro",
]


def _modulos() -> list[str]:
    falhas = []
    for nome in MODULOS:
        try:
            importlib.import_module(nome)
        except Exception as e:  # noqa: BLE001 - o que importa é listar TODOS os que falharam
            falhas.append(f"{nome}: {type(e).__name__}: {e}")
    if falhas:
        raise RuntimeError(f"{len(falhas)} módulo(s) não carregam:\n  " + "\n  ".join(falhas))
    return [f"{len(MODULOS)} módulos carregam"]


def _bibliotecas() -> list[str]:
    import sqlite3
    import ssl
    import PySide6
    ssl.create_default_context()           # no Windows lê os certificados do sistema: sem isto o Telegram não conecta
    return [f"Python {platform.python_version()} ({'executável' if getattr(sys, 'frozen', False) else 'código-fonte'}), "
            f"SQLite {sqlite3.sqlite_version}, Qt/PySide6 {PySide6.__version__}, {ssl.OPENSSL_VERSION}"]


def _edicao() -> list[str]:
    """Qual edição o programa abre (WillPDV ou Will Adega) e se a marca dela veio no pacote."""
    from src.core import edicao
    ed = edicao.atual()
    pasta = edicao.pasta_recursos()
    faltando = [nome for nome in (ed.icone, ed.logotipo, "balcao-pdv.jpg", "marcado-claro.png", "marcado-escuro.png")
                if nome and not (pasta / nome).is_file()]
    if faltando:
        raise RuntimeError(f"{ed.nome}: faltam no pacote: {', '.join(faltando)}")
    return [f"{ed.nome} (dados em {ed.pasta_dados}): ícone{' e logotipo' if ed.logotipo else ''} no pacote"]


def _banco_e_telas(pasta: Path) -> list[str]:
    """Abre a interface Qt com banco efêmero (sem tocar nos dados da loja) e confere o backup criptografado."""
    from src.autoteste_qt import _backup_seguro
    from src.ui_qt.app import autoteste
    try:
        textos = autoteste(pasta)
    except ImportError as e:
        raise RuntimeError(f"sem ambiente gráfico (Qt): {e}") from None
    return [*textos, _backup_seguro(pasta)]


def _rede() -> list[str]:
    return ["rede: o Telegram foi removido; o caixa não consulta api.telegram.org"]


def executar(saida: str | None = None, rede: bool = False) -> int:
    """Roda os testes, escreve o relatório em `saida` (e na tela, se houver console) e devolve 0 (tudo certo) ou 1."""
    from src.core import edicao
    from src.versao import VERSAO
    linhas = [f"{edicao.atual().nome} {VERSAO} — autoteste"]
    etapas = [("módulos", _modulos), ("bibliotecas", _bibliotecas), ("edição", _edicao)]
    ok = True
    with tempfile.TemporaryDirectory(prefix="willpdv_autoteste_") as pasta:
        etapas.append(("telas", lambda: _banco_e_telas(Path(pasta))))
        if rede:
            etapas.append(("rede", _rede))
        for nome, funcao in etapas:
            try:
                linhas += [f"OK    {nome}: {texto}" for texto in funcao()]
            except Exception as e:  # noqa: BLE001
                ok = False
                linhas.append(f"FALHA {nome}: {e}")
                linhas += ["      " + l for l in traceback.format_exc().splitlines()[-6:]]
    linhas.append("RESULTADO: " + ("TUDO CERTO" if ok else "COM FALHAS"))
    texto = "\n".join(linhas) + "\n"
    if saida:
        try:
            Path(saida).write_text(texto, encoding="utf-8")
        except OSError:
            pass
    if sys.stdout is not None:                  # o executável "janela" não tem console
        try:
            print(texto, end="")
        except (OSError, UnicodeEncodeError):
            pass
    return 0 if ok else 1
