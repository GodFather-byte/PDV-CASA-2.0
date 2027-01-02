"""Dados iniciais: operador ADM, plano de contas modelo, formas de pagamento,
níveis de acesso e configuração padrão. Tudo pode ser editado depois pelo sistema."""
from __future__ import annotations

import socket
import uuid

from src.core import formatacao as fmt
from src.core import seguranca

# (módulo, descrição, grupo, nível mínimo). O nível 0 (caixa) não aparece: é o padrão de todos.
ACESSOS = [
    ("cad_unidades", "Cadastro de Unidades", "Cadastros", 2),
    ("cad_grupos", "Cadastro de Grupos", "Cadastros", 2),
    ("cad_subgrupos", "Cadastro de Subgrupos", "Cadastros", 2),
    ("cad_produtos", "Cadastro de Produtos", "Cadastros", 2),
    ("cad_observacoes", "Observações de Produtos", "Cadastros", 2),
    ("cad_composicao", "Composição (ficha técnica)", "Cadastros", 3),
    ("cad_cargos", "Cadastro de Cargos", "Cadastros", 3),
    ("cad_operadores", "Cadastro de Operadores", "Cadastros", 4),
    ("cad_fornecedores", "Cadastro de Fornecedores", "Cadastros", 2),
    ("cad_clientes", "Cadastro de Clientes", "Cadastros", 1),
    ("cad_garotas", "Cadastro de Garotas", "Cadastros", 2),
    ("cad_bairros", "Bairros e taxas de entrega", "Cadastros", 2),
    ("cad_setores_impressao", "Setores de Impressão (Cozinha/Bar)", "Cadastros", 2),
    ("cad_tipos_pagamento", "Tipos de Pagamento", "Cadastros", 3),
    ("cad_plano_contas", "Plano de Contas", "Cadastros", 3),
    ("cad_subplanos", "Sub Planos", "Cadastros", 3),
    ("cad_aliquotas", "Alíquotas", "Cadastros", 3),
    ("caixa_cancelamento", "Cancelar itens/vendas no caixa", "Caixa", 2),
    ("caixa_sangria", "Sangria / entradas e saídas do caixa", "Caixa", 2),
    ("caixa_gaveta", "Abrir gaveta", "Caixa", 1),
    ("caixa_desconto", "Conceder desconto", "Caixa", 1),
    ("caixa_comissao", "Lançar comissão das garotas", "Caixa", 1),
    ("caixa_pagar_comissao", "Pagar e cancelar comissão das garotas", "Caixa", 2),
    ("lanc_contas", "Lançamento de Contas", "Lançamentos", 2),
    ("lanc_estoque", "Lançamento de Estoque", "Lançamentos", 2),
    ("lanc_contagem", "Contagem / inventário de estoque", "Lançamentos", 3),
    ("rel_vendas", "Relatório Venda no Período", "Relatórios", 2),
    ("rel_vendas_grupo", "Relatório Venda por Grupo", "Relatórios", 2),
    ("rel_caixa", "Entradas/Saídas financeiras e Fechamentos", "Relatórios", 2),
    ("rel_comandas", "Relatório de Comandas", "Relatórios", 2),
    ("rel_garcons", "Relatório de Garçons", "Relatórios", 2),
    ("rel_auditoria", "Auditoria por operador (cancelamentos, descontos e sangrias)", "Relatórios", 3),
    ("rel_comissao_garotas", "Relatório de comissão das garotas", "Relatórios", 2),
    ("rel_cmv", "Relatório C.M.V.", "Relatórios", 3),
    ("rel_custo", "Custo, lucro e notas de compra", "Relatórios", 4),
    ("rel_clientes", "Clientes inativos e Clientes", "Relatórios", 2),
    ("rel_comissoes", "Relatórios de Comissões", "Relatórios", 3),
    ("rel_financeiro", "Resultado financeiro e Extrato de contas", "Relatórios", 3),
    ("rel_estoque", "Estoque atual e Movimento de estoque", "Relatórios", 2),
    ("rel_informativos", "Informativo, Horas, Cancelados, Custo médio", "Relatórios", 2),
    ("util_limpeza", "Limpeza do movimento", "Utilitários", 4),
    ("util_excluir_produtos", "Excluir todos os produtos", "Utilitários", 4),
    ("util_vendas_teste", "Apagar vendas de teste (senha de segurança do dono)", "Utilitários", 4),
    ("util_comunicacao", "Programa de comunicação", "Utilitários", 2),
    ("util_backup", "Backup de dados", "Utilitários", 2),
    ("util_fila_impressao", "Fila de impressão", "Utilitários", 2),
    ("fiscal_nfce", "Notas fiscais (NFC-e)", "Utilitários", 3),
    ("util_cozinha", "Painel da Cozinha/Bar", "Utilitários", 2),
    ("util_quartos", "Controle de quartos (tempo)", "Utilitários", 1),
    ("util_hotel", "Hotel: recepção, reservas, check-in e check-out", "Utilitários", 1),
    ("cfg_hotel", "Hotel: quartos, tarifas e períodos", "Configurações", 3),
    ("cfg_acessos", "Configurar níveis de acesso", "Configurações", 4),
    ("cfg_loja", "Dados da Loja", "Configurações", 3),
    ("cfg_configuracoes", "Configurações operacionais", "Configurações", 4),
    ("cfg_maquinas", "Máquinas", "Configurações", 4),
]

CONFIG_PADRAO = {
    "permitir_venda_sem_estoque": "S", "pagamento_direto": "N", "mais_vendidos_caixa": "S",
    "forma_inicial_venda": "dinheiro",   # a forma que começa marcada a cada venda: dinheiro, primeira (da lista) ou escolher
    "num_mesas": "50", "cobra_servico_mesa": "S", "servico_pct": "10",
    "num_comandas": "10000", "cobra_servico_comanda": "S", "painel_mesas_fixo": "S", "posicao_padrao": "comanda", "tema_visual": "escuro", "caixa_tela_cheia": "S",
    "controle_garcom": "N", "comissao_garcom_pct": "0",
    "tempo_inatividade_min": "30", "num_turnos": "3", "pergunta_pessoas": "N",
    "exigir_senha_gaveta": "S", "exigir_senha_sangria": "S",
    "exigir_senha_cancelamento": "S", "exigir_motivo_cancelamento": "N", "consumacao_minima": "0", "limite_comanda": "200", "sangria_horarios": "", "fechamento_horarios": "", "fechamento_tolerancia_min": "30", "fechamento_travar": "S", "fechamento_automatico": "N", "consumacao_minima_de": "0", "consumacao_minima_ate": "0", "exigir_senha_desconto": "N",
    "imprimir_cupom": "S", "terminal": "1", "codigo_comissao": "50", "codigo_consumo_garota": "", "exigir_senha_comissao": "N", "exigir_senha_pagar_comissao": "S",
    "codigo_ficha_sangria": "",  # vazio = desativado; configure 31 apenas nas lojas que usam ficha em dinheiro
    "codigo_saida": "1002",          # digitado na comanda sem consumo: libera a saída e imprime o comprovante
    "imprimir_saida_ao_pagar": "S",  # comanda/mesa paga: junto com o cupom sai o ticket de saída para a portaria
    "comissao_em_pontos": "S", "comissao_valor_ponto": "5",   # comissão das garotas: 0,1 = R$ 5,00
    "comissao_paga_do_caixa": "N",   # nem sempre sobra dinheiro: por padrão a comissão só é registrada (sem sangria)
    # Comissão na tela do caixa e documentos da boate (chaves novas: bancos existentes ganham o padrão na próxima abertura).
    "show_valores": "50;60", "comissao_pede_shows": "S",   # acerto da garota: valores do show (R$) e se pergunta os shows
    "comissao_na_linha": "S", "imprimir_via_comissao": "S", "painel_mostra_garotas": "S",
    "imprimir_fechamento_ao_trocar": "S", "vias_fechamento": "1", "limite_gaveta": "0",
    "chave_loja": "", "licenca_ativa": "1",
    "virada_dia_hora": "6",     # o "dia" do painel vai das 6h às 6h do dia seguinte (a noite da boate não se divide)
    "usar_desconto": "N",       # boate não dá desconto: o campo some do fechamento da conta (Configurações > Caixa liga)
    # Módulos que a boate não usa ficam escondidos (Configurações > Módulos liga cada um).
    "usar_delivery": "N", "usar_caderneta": "N", "usar_contas": "N",
    "integracao_ifood_estado": "desativado", "integracao_nfce_estado": "desativado",
    "nfce_regime_tributario": "nao_definido",
    "nfce_emissao": "desligada", "nfce_ativada_em": "", "nfce_token_homologacao": "", "nfce_token_producao": "",
    "nfce_provedor": "focus", "nfce_certificado_arquivo": "", "nfce_certificado_senha": "", "nfce_cod_municipio": "",
    "nfce_endereco_numero": "", "nfce_serie": "1", "nfce_proximo_numero_homologacao": "1",
    "nfce_proximo_numero_producao": "1", "nfce_resp_cnpj": "", "nfce_resp_contato": "", "nfce_resp_email": "",
    "nfce_resp_fone": "",
    "nfce_cfop_padrao": "5102", "nfce_icms_padrao": "102", "nfce_pis_cofins_padrao": "49", "nfce_imprimir": "S",
    "pix_integrado": "N", "pix_no_caixa": "S", "pix_mp_token": "", "pix_email_pagador": "", "pix_expira_min": "15",
    # Maquininha Mercado Pago Point ligada ao caixa: a cobrança vai com o valor certo. O Access Token é o mesmo do Pix integrado.
    "point_ativa": "N", "point_terminal_id": "", "point_mp_token": "", "point_pix_terminal_id": "", "point_imprimir": "S", "point_pix": "N",
    "nfce_ibscbs_enviar": "N", "nfce_ibscbs_cst_padrao": "000", "nfce_ibscbs_class_padrao": "000001",
    # Módulo de operação Cozinha/Bar: impressoras nomeadas por setor e status de preparo por item.
    "usar_cozinha_bar": "N",
    # Balcão que cobra antes de preparar: o pedido só vai para a impressora da cozinha depois de pago.
    "cozinha_ao_pagar": "N", "setor_principal_nome": "",
    # Módulo de operação Rodízio: cobrança fixa por pessoa, por mesa/comanda (opt-in por mesa).
    "usar_rodizio": "N", "valor_rodizio_pessoa": "0",
    # Módulo de operação Pré-pago: crédito carregado na comanda, consumo até o saldo e a sobra devolvida na saída.
    "usar_prepago": "N",
    # Controle de quartos: tempo em blocos (valor só informativo; o pagamento é venda normal) e campainha por quarto.
    "usar_quartos": "N", "quartos_qtd": "7", "quartos_minutos_bloco": "30", "quartos_valor_bloco": "90",
    "quartos_alerta_min": "5", "quartos_campainhas": "", "quartos_garota_minimo": "100",
    "quartos_codigo_show": "33", "quartos_pela_comanda": "N", "quartos_tolerancia_min": "5",
    # Hotel (edição Will Hotel): diárias e períodos curtos, conta da estadia numa comanda a partir de `hotel_conta_inicio`.
    # Bandeira 2: preço da noite que o dono liga pelo painel (acréscimo padrão em %, ou o preço próprio do produto).
    "bandeira2_ativa": "N", "bandeira2_pct": "0", "bandeira2_modo": "pct", "bandeira2_reais_cent": "0",
    "bandeira2_versao": "0", "voltar_login_apos_fechar": "S", "hotspot_caixas": "N",
    "usar_hotel": "N", "hotel_checkin_hora": "14:00", "hotel_checkout_hora": "12:00", "hotel_conta_inicio": "500",
    "hotel_tolerancia_min": "15", "hotel_alerta_min": "15", "hotel_produto_cafe": "", "hotel_produto_hora_extra": "",
    # Recursos da casa noturna: nascem ligados porque o sistema nasceu boate; o perfil do estabelecimento os desliga nos
    # outros tipos de negócio (perfil_controller.py).
    "usar_garotas": "S", "usar_portaria": "S", "perfil_operacao": "boate",
    "papel_economico": "S", "papel_linhas_juntas": "S", "caixa_papel_de_parede": "S", "cor_da_casa": "auto",
    # Página do porteiro no Wi-Fi do clube (src/porteiro): desligada até o admin definir o PIN e ligar.
    "porteiro_ativo": "N", "porteiro_porta": "8765",
    # Mesas e comandas no caixa: desligado, o caixa vende só no balcão (adega, comércio). Nasce ligado, como sempre foi.
    "usar_mesas": "S",
    "agrupar_itens_balcao": "N",
    "margem_minima_pct": "0", "contagem_dia_qtd": "5",
    "api_url": "", "api_token": "", "sync_intervalo_seg": "60",
    "instab_url": "", "instab_token": "",     # Insta-BDelivery: vitrine de delivery ligada ao caixa (src/sync/insta_bdelivery.py)
    "sync_quase_tempo_real": "N",
    "atualizacao_parado_min": "10", "sync_lote_seg": "900", "sync_expediente_de": "", "sync_expediente_ate": "",
    "whatsapp_dono": "",
    "whatsapp_alerta_cancelamento_cent": "5000",
    "whatsapp_alerta_desconto_cent": "5000",
    "whatsapp_alerta_sangria_cent": "20000",
    "whatsapp_alerta_caixa_cent": "500",
    "whatsapp_mesa_horas": "4",
    "whatsapp_alerta_cancelamento": "S", "whatsapp_alerta_desconto": "S",
    "whatsapp_alerta_sangria": "S", "whatsapp_alerta_mesa": "S",
    "whatsapp_alerta_expediente": "S", "whatsapp_alerta_conferencia": "S",
    "whatsapp_alerta_estoque": "S",
    # Painel do dono no celular: desligado até o dono pedir (as vendas só saem da loja com isto ligado).
    "painel_dono": "N",
    "retaguarda_nuvem": "N",
    # Cardápio digital no celular (QR da mesa): desligado até o dono publicar o catálogo na nuvem.
    "cozinha_web_ativo": "N", "cozinha_web_porta": "8766",
    "cozinha_web_pin_hash": "", "cozinha_web_operador_id": "",
    # Autoatendimento na rede do caixa (só Will Restaurante liga). A impressora vazia usa a do cupom.
    "totem_ativo": "N", "totem_porta": "8767", "totem_operador_id": "", "totem_impressora": "",
    "cardapio_digital": "N", "pedido_online": "N", "pedido_online_whatsapp": "", "pedido_online_minimo": "0",
    "pedido_online_retirada": "S", "pedido_online_pix": "N",
    # Central do fornecedor (src/sync/ponte.py): desligada até o fornecedor provisionar este caixa. O ID do caixa nasce
    # sozinho (UUID) e o token é do caixa, emitido pelo fornecedor (não é o api_token da loja).
    "central_ponte_ativa": "N", "central_caixa_id": "", "central_caixa_token": "",
    "programa_comunicacao": "", "pasta_backup": "", "pasta_backup_extra": "", "backup_erro": "", "backup_extra_erro": "",
    "email_loja": "", "email_destino": "", "smtp_servidor": "",
    # Telegram do dono: desligado até o dono criar o bot e parear (Configurações > Telegram).
    "telegram_ativo": "N", "telegram_token": "", "telegram_avisa_turno": "S", "telegram_avisa_cancelamento": "S",
    "telegram_avisa_item": "S", "telegram_avisa_sangria": "S", "telegram_avisa_backup": "S",
    "telegram_avisa_estoque": "S", "telegram_avisa_venda": "N",
    "telegram_resumo_hora": "23:00", "telegram_resumo_ativo": "S",
    "telegram_ultimo_resumo": "", "telegram_offset": "0",
    "telegram_codigo": "", "telegram_codigo_ate": "", "telegram_codigo_erros": "0",
}

CARGOS = ["Administrador", "Gerente", "Caixa", "Garçom", "Entregador", "Vendedor"]

UNIDADES = [("Unidade", "UN"), ("Quilo", "KG"), ("Litro", "LT"), ("Dose", "DS"),
            ("Pacote", "PCT"), ("Metro", "MT"), ("Fardo", "FD"), ("Caixa", "CX")]

ALIQUOTAS = [("ISENTO", 0, "II"), ("SUBSTITUIÇÃO TRIBUTÁRIA", 0, "FF"),
             ("7%", 7, "0700"), ("12%", 12, "1200"), ("18%", 18, "1800")]

# (tipo, ordem, permite_troco, emite_vale, na_gaveta, acréscimo em centavos). Dinheiro sempre na primeira posição.
# Cartão e Pix não ficam na gaveta: o operador confere na maquininha, não contando dinheiro.
# O crédito acrescenta R$ 5,00 de taxa à venda (uma vez por venda; o dono muda em Tipos de Pagamento). É costume da boate:
# o Will Adega zera essa taxa na primeira entrada (`edicao.preparar`).
TIPOS_PAGAMENTO = [("Dinheiro", 1, 1, 0, 1, 0), ("Cartão Débito", 2, 0, 0, 0, 0),
                   ("Cartão Crédito", 3, 0, 0, 0, 500), ("Pix", 4, 0, 0, 0, 0)]

# Formas que existiam nos modelos antigos e saíram das opções (a boate só recebe dinheiro, débito, crédito e Pix). Em bancos
# que já têm vendas elas não podem ser apagadas (histórico): ficam INATIVAS, uma única vez, e o dono pode reativar.
FORMAS_APOSENTADAS = ("Cheque", "Ticket", "Contra Vale")

# (nome, código, débito(1=saída), afeta_resultado, [subplanos])
PLANOS = [
    ("Vendas (+)", "1.01", 0, 1, ["Vendas"]),
    ("Outros Créditos (+)", "1.02", 0, 1, ["Outros Créditos"]),
    ("Mercadorias (-)", "2.01", 1, 1, ["Compra de Mercadorias"]),
    ("Material de Apoio (-)", "2.02", 1, 1, ["Material de Limpeza", "Material de Escritório", "Embalagens"]),
    ("Imóvel (-)", "2.03", 1, 1, ["Aluguel", "Condomínio", "IPTU", "Energia Elétrica", "Água"]),
    ("Serviços de Terceiros (-)", "2.04", 1, 1, ["Contabilidade", "Segurança", "Serviços Gerais"]),
    ("Telecomunicações (-)", "2.05", 1, 1, ["Telefonia Celular", "Internet 3G", "Telefone Fixo"]),
    ("Impostos/Taxas (-)", "2.06", 1, 1, ["Simples Nacional", "Taxas Municipais"]),
    ("Royalts e Propaganda (-)", "2.07", 1, 1, ["Propaganda", "Royalts"]),
    ("Folhas e Benefícios (-)", "2.08", 1, 1, ["Salários", "Encargos", "Vale Transporte", "Alimentação"]),
    ("Manutenção (-)", "2.09", 1, 1, ["Manutenção de Equipamentos", "Manutenção Predial"]),
    ("Outras despesas (-)", "2.10", 1, 1, ["Outras despesas"]),
    ("Pró Labore (-)", "2.11", 1, 1, ["Pró Labore"]),
    ("Provisão de Folha (-)", "3.01", 1, 1, ["Provisão de Folha"]),
    ("Depreciação de Patrimônio (-)", "3.02", 1, 1, ["Depreciação de Patrimônio"]),
    ("Aquisições (-)", "4.01", 1, 0, ["Aquisições"]),
    ("Créditos Financeiros (+)", "4.02", 0, 0, ["Créditos Financeiros"]),
    ("Débitos Financeiros (-)", "4.03", 1, 0, ["Débitos Financeiros"]),
    ("Transferência a Crédito (+)", "4.04", 0, 0, ["Transferência a Crédito"]),
    ("Transferência a Débito (-)", "4.05", 1, 0, ["Transferência a Débito"]),
]


CHAVE_RESUMO_23H_APLICADO = "telegram_resumo_23h_aplicado"


def aplicar_padrao_telegram_23h(banco) -> None:
    """Decisão do dono: aplicar 23h ativo uma vez, antes de qualquer edição desta versão."""
    with banco.transacao():
        if banco.cfg(CHAVE_RESUMO_23H_APLICADO) == "S":
            return
        banco.cfg_set("telegram_resumo_hora", "23:00")
        banco.cfg_set("telegram_resumo_ativo", "S")
        banco.cfg_set(CHAVE_RESUMO_23H_APLICADO, "S")


def _forma_inicial_de_quem_ja_arrumou_a_lista(banco) -> str:
    """O valor de `forma_inicial_venda` para o banco que ainda não tem a chave (loja atualizando o programa).

    Loja que já tinha posto o dinheiro por último na lista de formas (ordem maior que a de todas as outras) queria que a
    venda não começasse em dinheiro; o caixa antigo ignorava a ordem e marcava Dinheiro pelo nome. Ela passa a começar na
    primeira da lista. Com o dinheiro em qualquer outra posição, e em banco novo, fica `dinheiro`: nada muda."""
    formas = [str(r["tipo"]).strip().casefold() for r in banco.todos(
        "SELECT tipo FROM tipos_pagamento WHERE ativo = 1 AND caixa = 1 ORDER BY ordem, tipo")]
    if len(formas) >= 2 and "dinheiro" in formas[-1] and not any("dinheiro" in f for f in formas[:-1]):
        return "primeira"
    return "dinheiro"


def aplicar(banco) -> None:
    """Idempotente: só insere o que ainda não existe."""
    with banco.transacao():
        if banco.valor("SELECT valor FROM config WHERE chave = 'forma_inicial_venda'") is None:
            banco.executar("INSERT OR IGNORE INTO config(chave, valor) VALUES ('forma_inicial_venda', ?)",
                           (_forma_inicial_de_quem_ja_arrumou_a_lista(banco),))
        # Até a 1.14.68 pagar a garota seguia a senha da sangria: quem já usa o programa começa com o valor que tinha.
        banco.executar("INSERT OR IGNORE INTO config(chave, valor) SELECT 'exigir_senha_pagar_comissao', valor "
                       "FROM config WHERE chave = 'exigir_senha_sangria'")
        for chave, valor in CONFIG_PADRAO.items():
            banco.executar("INSERT OR IGNORE INTO config(chave, valor) VALUES (?, ?)", (chave, valor))
        from src.controllers.turno_controller import aplicar_fechamento_automatico
        aplicar_fechamento_automatico(banco)
        for modulo, descricao, grupo, nivel in ACESSOS:
            banco.executar(
                "INSERT OR IGNORE INTO acessos(modulo, descricao, grupo, nivel) VALUES (?,?,?,?)",
                (modulo, descricao, grupo, nivel))
        banco.executar("INSERT OR IGNORE INTO loja(id, razao_social, nome_fantasia) VALUES (1, '', '')")
        banco.executar(
            "INSERT OR IGNORE INTO maquinas(terminal, nome_computador, descricao) VALUES (1, ?, ?)",
            (socket.gethostname(), "Caixa 1"))
        banco.executar("UPDATE config SET valor = ? WHERE chave = 'central_caixa_id' AND valor = ''", (str(uuid.uuid4()),))

        if not banco.valor("SELECT valor FROM config WHERE chave = 'formas_pagamento_enxutas'"):
            marcas = ",".join("?" * len(FORMAS_APOSENTADAS))
            banco.executar(f"UPDATE tipos_pagamento SET ativo = 0 WHERE tipo IN ({marcas})", FORMAS_APOSENTADAS)
            banco.executar("INSERT OR REPLACE INTO config(chave, valor) VALUES ('formas_pagamento_enxutas', '1')")

        if banco.valor("SELECT valor FROM config WHERE chave = 'semeado'"):
            return  # cadastros-modelo só na primeira vez (o usuário pode apagá-los depois)

        for nome in CARGOS:
            banco.executar("INSERT OR IGNORE INTO cargos(nome) VALUES (?)", (nome,))
        for nome, abrev in UNIDADES:
            banco.executar("INSERT OR IGNORE INTO unidades(nome, abreviatura) VALUES (?, ?)", (nome, abrev))
        for desc, aliq, formato in ALIQUOTAS:
            banco.executar("INSERT OR IGNORE INTO aliquotas(descricao, aliquota, formato) VALUES (?,?,?)",
                           (desc, aliq, formato))
        for tipo, ordem, troco, vale, gaveta, acrescimo in TIPOS_PAGAMENTO:
            banco.executar(
                "INSERT OR IGNORE INTO tipos_pagamento(tipo, ordem, permite_troco, emite_vale, na_gaveta, acrescimo_cent) "
                "VALUES (?,?,?,?,?,?)", (tipo, ordem, troco, vale, gaveta, acrescimo))
        for ordem, (nome, codigo, debito, resultado, subs) in enumerate(PLANOS, start=1):
            banco.executar(
                "INSERT OR IGNORE INTO planos_contas(nome, codigo, debito, resultado, ordem) VALUES (?,?,?,?,?)",
                (nome, codigo, debito, resultado, ordem))
            plano_id = banco.valor("SELECT id FROM planos_contas WHERE nome = ?", (nome,))
            for sub in subs:
                banco.executar("INSERT OR IGNORE INTO subplanos(nome, plano_id) VALUES (?, ?)", (sub, plano_id))

        banco.executar("INSERT OR IGNORE INTO grupos(nome) VALUES ('DIVERSOS')")
        grupo_id = banco.valor("SELECT id FROM grupos WHERE nome = 'DIVERSOS'")
        banco.executar("INSERT OR IGNORE INTO subgrupos(nome, grupo_id) VALUES ('DIVERSOS', ?)", (grupo_id,))

        cargo_adm = banco.valor("SELECT id FROM cargos WHERE nome = 'Administrador'")
        if not banco.valor("SELECT COUNT(*) FROM operadores"):
            banco.executar(
                "INSERT INTO operadores(nome, senha, nivel, cargo_id) VALUES ('ADM', ?, 4, ?)",
                (seguranca.gerar_hash("ADM"), cargo_adm))
        banco.executar("INSERT OR REPLACE INTO config(chave, valor) VALUES ('semeado', ?)", (fmt.agora(),))
