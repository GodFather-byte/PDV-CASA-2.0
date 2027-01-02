"""Esquema SQLite do PDV (a versão atual está em VERSAO_ESQUEMA; as migrações, em MIGRACOES).

Convencoes: dinheiro em INTEIRO de centavos (colunas *_cent); quantidades REAL;
datas em texto ISO local. Booleanos sao INTEGER 0/1.
"""


# Subir este número impede o caixa de voltar para a versão anterior do programa, que recusa banco mais novo. Coluna nova precisa subir;
# tabela só nova não: TABELAS cria o que falta a cada abertura, e a versão anterior nem repara nela.
VERSAO_ESQUEMA = 65

PAGAMENTOS_ITENS_DDL = [
    """CREATE TABLE IF NOT EXISTS pagamentos_itens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        pagamento_id INTEGER NOT NULL REFERENCES pagamentos_venda(id) ON DELETE CASCADE,
        item_id INTEGER NOT NULL REFERENCES itens_venda(id) ON DELETE CASCADE,
        quantidade REAL NOT NULL CHECK (quantidade > 0),
        valor_cent INTEGER NOT NULL CHECK (valor_cent >= 0),
        criado_em TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_pagamentos_itens_item ON pagamentos_itens(item_id)",
    "CREATE INDEX IF NOT EXISTS ix_pagamentos_itens_pagamento ON pagamentos_itens(pagamento_id)",
]

# Hotel (edição Will Hotel, src/controllers/hotel_controller.py). Tipo de quarto com a diária (um produto, que é o que o
# caixa cobra), quartos (unidades habitacionais, UH) com a situação da arrumação, períodos curtos (2 h, 4 h, pernoite),
# hóspedes (os dados da Ficha Nacional de Registro de Hóspedes ficam aqui, só no computador da loja) e as estadias: da
# reserva ao check-out. A conta da estadia é uma comanda do caixa (`venda_id`, `conta`): sem chave estrangeira para
# `vendas`, porque apagar uma venda de teste não pode travar no hotel.
HOTEL_DDL = [
    """CREATE TABLE IF NOT EXISTS hotel_tipos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE,
        capacidade INTEGER NOT NULL DEFAULT 2 CHECK (capacidade BETWEEN 1 AND 20),
        produto_diaria_id INTEGER,
        cafe_incluso INTEGER NOT NULL DEFAULT 1 CHECK (cafe_incluso IN (0, 1)),
        descricao TEXT,
        ativo INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1))
    )""",
    """CREATE TABLE IF NOT EXISTS hotel_uhs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        numero TEXT NOT NULL UNIQUE,
        tipo_id INTEGER NOT NULL REFERENCES hotel_tipos(id),
        andar TEXT,
        limpeza TEXT NOT NULL DEFAULT 'limpo' CHECK (limpeza IN ('limpo','sujo','arrumando','manutencao')),
        motivo_manutencao TEXT,
        observacao TEXT,
        ordem INTEGER NOT NULL DEFAULT 0,
        ativo INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1))
    )""",
    """CREATE TABLE IF NOT EXISTS hotel_periodos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE,
        minutos INTEGER NOT NULL CHECK (minutos BETWEEN 30 AND 1440),
        produto_id INTEGER,
        ativo INTEGER NOT NULL DEFAULT 1 CHECK (ativo IN (0, 1))
    )""",
    """CREATE TABLE IF NOT EXISTS hotel_hospedes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL,
        cpf TEXT,
        documento_tipo TEXT NOT NULL DEFAULT 'RG',
        documento TEXT,
        documento_emissor TEXT,
        nascimento TEXT,
        genero TEXT,
        nacionalidade TEXT NOT NULL DEFAULT 'Brasileira',
        telefone TEXT,
        email TEXT,
        profissao TEXT,
        cidade TEXT,
        uf TEXT,
        pais TEXT NOT NULL DEFAULT 'Brasil',
        observacao TEXT,
        criado_em TEXT NOT NULL,
        atualizado_em TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_hotel_hospedes_cpf ON hotel_hospedes(cpf)",
    "CREATE INDEX IF NOT EXISTS ix_hotel_hospedes_nome ON hotel_hospedes(nome)",
    """CREATE TABLE IF NOT EXISTS hotel_estadias (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uuid TEXT NOT NULL UNIQUE,
        uh_id INTEGER NOT NULL REFERENCES hotel_uhs(id),
        modalidade TEXT NOT NULL DEFAULT 'diaria' CHECK (modalidade IN ('diaria','periodo')),
        situacao TEXT NOT NULL DEFAULT 'reservada'
            CHECK (situacao IN ('reservada','hospedada','encerrada','cancelada','nao_compareceu')),
        titular_nome TEXT NOT NULL,
        hospede_id INTEGER REFERENCES hotel_hospedes(id),
        telefone TEXT,
        adultos INTEGER NOT NULL DEFAULT 1 CHECK (adultos BETWEEN 1 AND 20),
        criancas INTEGER NOT NULL DEFAULT 0 CHECK (criancas BETWEEN 0 AND 20),
        entrada_prevista TEXT NOT NULL,
        saida_prevista TEXT NOT NULL,
        entrada_em TEXT,
        saida_em TEXT,
        produto_id INTEGER,
        periodo_id INTEGER REFERENCES hotel_periodos(id),
        minutos INTEGER NOT NULL DEFAULT 0,
        cafe_incluso INTEGER NOT NULL DEFAULT 0 CHECK (cafe_incluso IN (0, 1)),
        diarias_lancadas INTEGER NOT NULL DEFAULT 0,
        horas_extras_lancadas INTEGER NOT NULL DEFAULT 0,
        venda_id INTEGER,
        conta INTEGER,
        origem TEXT NOT NULL DEFAULT 'balcao',
        motivo_viagem TEXT,
        meio_transporte TEXT,
        procedencia TEXT,
        proximo_destino TEXT,
        observacao TEXT,
        motivo_cancelamento TEXT,
        operador_id INTEGER REFERENCES operadores(id),
        criado_em TEXT NOT NULL,
        atualizado_em TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_hotel_estadias_situacao ON hotel_estadias(situacao, uh_id)",
    "CREATE INDEX IF NOT EXISTS ix_hotel_estadias_datas ON hotel_estadias(entrada_prevista, saida_prevista)",
    """CREATE TABLE IF NOT EXISTS hotel_estadia_hospedes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        estadia_id INTEGER NOT NULL REFERENCES hotel_estadias(id) ON DELETE CASCADE,
        hospede_id INTEGER NOT NULL REFERENCES hotel_hospedes(id),
        responsavel TEXT,
        UNIQUE (estadia_id, hospede_id)
    )""",
]

RETORNAVEIS_DDL = [
    """CREATE TABLE IF NOT EXISTS retornaveis_movimentos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cliente_id INTEGER NOT NULL REFERENCES clientes(id),
        produto_id INTEGER NOT NULL REFERENCES produtos_historico(id),
        tipo TEXT NOT NULL CHECK (tipo IN ('emprestimo', 'devolucao')),
        quantidade REAL NOT NULL CHECK (quantidade > 0 AND quantidade <= 1.7976931348623157e308
                                       AND quantidade = ROUND(quantidade, 4)),
        saldo_apos REAL NOT NULL CHECK (saldo_apos >= 0 AND saldo_apos <= 1.7976931348623157e308
                                       AND saldo_apos = ROUND(saldo_apos, 4)),
        motivo TEXT NOT NULL CHECK (length(trim(motivo)) > 0),
        operador_id INTEGER NOT NULL REFERENCES operadores(id),
        criado_em TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS ix_retornaveis_cliente_produto
        ON retornaveis_movimentos(cliente_id, produto_id, id)""",
    """CREATE TRIGGER IF NOT EXISTS retornaveis_sem_alteracao
        BEFORE UPDATE ON retornaveis_movimentos BEGIN
        SELECT RAISE(ABORT, 'Histórico de retornáveis não pode ser alterado.'); END""",
    """CREATE TRIGGER IF NOT EXISTS retornaveis_sem_exclusao
        BEFORE DELETE ON retornaveis_movimentos BEGIN
        SELECT RAISE(ABORT, 'Histórico de retornáveis não pode ser excluído.'); END""",
]

_IMUTAVEL = "Histórico de devoluções não pode ser {}."
_QTD_4 = ("quantidade > 0 AND quantidade <= 1.7976931348623157e308 "
          "AND quantidade = ROUND(quantidade, 4)")

# Devoluções de venda FECHADA (v28). Registro imutável: a venda original, os pagamentos e o bruto histórico
# nunca são alterados; o reembolso fica na data/turno em que foi feito. `uuid` é a chave de idempotência.
DEVOLUCOES_DDL = [
    """CREATE TABLE IF NOT EXISTS devolucoes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uuid TEXT NOT NULL UNIQUE CHECK (length(uuid) = 36),
        venda_id INTEGER NOT NULL REFERENCES vendas(id),
        venda_uuid TEXT NOT NULL,
        cupom_original INTEGER,
        turno_id INTEGER NOT NULL REFERENCES turnos(id),
        criado_em TEXT NOT NULL,
        operador_id INTEGER NOT NULL REFERENCES operadores(id),
        autorizado_por INTEGER NOT NULL REFERENCES operadores(id),
        motivo TEXT NOT NULL CHECK (length(trim(motivo)) > 0),
        completa INTEGER NOT NULL DEFAULT 0 CHECK (completa IN (0, 1)),
        troca INTEGER NOT NULL DEFAULT 0 CHECK (troca IN (0, 1)),
        itens_bruto_cent INTEGER NOT NULL CHECK (itens_bruto_cent >= 0),
        desconto_rateado_cent INTEGER NOT NULL CHECK (desconto_rateado_cent >= 0),
        servico_rateado_cent INTEGER NOT NULL CHECK (servico_rateado_cent >= 0),
        extras_cent INTEGER NOT NULL DEFAULT 0 CHECK (extras_cent >= 0),
        valor_cent INTEGER NOT NULL CHECK (valor_cent >= 0 AND valor_cent =
            itens_bruto_cent - desconto_rateado_cent + servico_rateado_cent + extras_cent),
        reembolso_modo TEXT NOT NULL CHECK (reembolso_modo IN ('dinheiro_gaveta', 'externo', 'caderneta')),
        tipo_pagamento_id INTEGER REFERENCES tipos_pagamento(id),
        referencia_externa TEXT,
        movimento_caixa_id INTEGER UNIQUE REFERENCES movimentos_caixa(id),
        caderneta_id INTEGER UNIQUE REFERENCES caderneta(id),
        cliente_id INTEGER REFERENCES clientes(id),
        CHECK ((reembolso_modo = 'dinheiro_gaveta' AND tipo_pagamento_id IS NOT NULL AND caderneta_id IS NULL
                AND (valor_cent = 0 OR movimento_caixa_id IS NOT NULL))
            OR (reembolso_modo = 'externo' AND tipo_pagamento_id IS NOT NULL AND movimento_caixa_id IS NULL
                AND caderneta_id IS NULL AND length(trim(COALESCE(referencia_externa, ''))) > 0)
            OR (reembolso_modo = 'caderneta' AND cliente_id IS NOT NULL AND movimento_caixa_id IS NULL
                AND (valor_cent = 0 OR caderneta_id IS NOT NULL)))
    )""",
    "CREATE INDEX IF NOT EXISTS ix_devolucoes_venda ON devolucoes(venda_id, id)",
    "CREATE INDEX IF NOT EXISTS ix_devolucoes_turno ON devolucoes(turno_id, id)",
    "CREATE INDEX IF NOT EXISTS ix_devolucoes_criado ON devolucoes(criado_em, id)",
    f"""CREATE TABLE IF NOT EXISTS devolucoes_itens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        devolucao_id INTEGER NOT NULL REFERENCES devolucoes(id),
        item_id INTEGER NOT NULL REFERENCES itens_venda(id),
        produto_id INTEGER NOT NULL REFERENCES produtos_historico(id),
        quantidade REAL NOT NULL CHECK ({_QTD_4}),
        bruto_cent INTEGER NOT NULL CHECK (bruto_cent >= 0),
        desconto_cent INTEGER NOT NULL CHECK (desconto_cent >= 0),
        servico_cent INTEGER NOT NULL CHECK (servico_cent >= 0),
        valor_cent INTEGER NOT NULL CHECK (valor_cent = bruto_cent - desconto_cent + servico_cent AND valor_cent >= 0),
        retorna_estoque INTEGER NOT NULL DEFAULT 0 CHECK (retorna_estoque IN (0, 1)),
        UNIQUE (devolucao_id, item_id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_devolucoes_itens_item ON devolucoes_itens(item_id)",
    """CREATE TABLE IF NOT EXISTS devolucoes_trocas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        devolucao_id INTEGER NOT NULL UNIQUE REFERENCES devolucoes(id),
        venda_id INTEGER NOT NULL UNIQUE REFERENCES vendas(id),
        operador_id INTEGER REFERENCES operadores(id),
        criado_em TEXT NOT NULL
    )""",
    *[f"""CREATE TRIGGER IF NOT EXISTS {tabela}_sem_{nome}
        BEFORE {operacao} ON {tabela} BEGIN
        SELECT RAISE(ABORT, '{_IMUTAVEL.format(verbo)}'); END"""
      for tabela in ("devolucoes", "devolucoes_itens", "devolucoes_trocas")
      for operacao, nome, verbo in (("UPDATE", "alteracao", "alterado"), ("DELETE", "exclusao", "excluído"))],
]

FILA_IMPRESSAO_STATUS = ("pendente", "enviando", "enviado", "erro", "incerto", "cancelado")

PRODUTOS_HISTORICO_DDL = """CREATE TABLE IF NOT EXISTS produtos_historico (
    id INTEGER PRIMARY KEY,
    codigo TEXT NOT NULL,
    nome TEXT NOT NULL,
    subgrupo_id INTEGER NOT NULL REFERENCES subgrupos(id),
    unidade_id INTEGER NOT NULL REFERENCES unidades(id),
    controla_estoque INTEGER NOT NULL DEFAULT 0,
    estoque_minimo REAL NOT NULL DEFAULT 0,
    qt_atual REAL NOT NULL DEFAULT 0,
    ult_preco_cent INTEGER NOT NULL DEFAULT 0,
    custo_cent INTEGER NOT NULL DEFAULT 0,
    ativo INTEGER NOT NULL DEFAULT 1,
    excluido_em TEXT
)"""
_CAMPOS_HISTORICO = ("id", "codigo", "nome", "subgrupo_id", "unidade_id", "controla_estoque",
                     "estoque_minimo", "qt_atual", "ult_preco_cent", "ativo")
_COLUNAS_HISTORICO = ", ".join(_CAMPOS_HISTORICO)
_SINCRONIZAR_HISTORICO = (
    f"INSERT INTO produtos_historico ({_COLUNAS_HISTORICO}) "
    f"VALUES ({', '.join('NEW.' + c for c in _CAMPOS_HISTORICO)}) "
    f"ON CONFLICT(id) DO UPDATE SET {', '.join(c + '=excluded.' + c for c in _CAMPOS_HISTORICO if c != 'id')};")

# Definição única da tabela de máquinas (reutilizada na migração v2). Sem CHECK em
# modo_impressao: a validação fica em config_controller, e isso permite novos modos
# (como 'termica') sem precisar recriar a tabela a cada modo novo.
MAQUINAS_DDL = """CREATE TABLE IF NOT EXISTS maquinas (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    terminal INTEGER NOT NULL UNIQUE DEFAULT 1,
    nome_computador TEXT, descricao TEXT,
    modo_impressao TEXT NOT NULL DEFAULT 'tela',
    colunas_fita INTEGER NOT NULL DEFAULT 40,
    impressora_remota_pasta TEXT,
    balanca TEXT NOT NULL DEFAULT 'Nenhuma',
    balanca_porta TEXT,
    gaveta INTEGER NOT NULL DEFAULT 0,
    leitor_optico INTEGER NOT NULL DEFAULT 0,
    impressora_termica_conexao TEXT NOT NULL DEFAULT 'rede',
    impressora_termica_endereco TEXT,
    impressora_termica_codepage TEXT NOT NULL DEFAULT 'cp850',
    impressora_termica_cortar INTEGER NOT NULL DEFAULT 1,
    impressora_termica_gaveta INTEGER NOT NULL DEFAULT 0,
    impressora_termica_pino INTEGER NOT NULL DEFAULT 0,
    impressora_remota_conexao TEXT NOT NULL DEFAULT 'pasta',
    impressora_remota_endereco TEXT,
    impressora_termica_logotipo INTEGER NOT NULL DEFAULT 0,
    impressora_papel_mm INTEGER NOT NULL DEFAULT 0,
    impressora_letra TEXT NOT NULL DEFAULT 'normal'
)"""

TABELAS = [
    # NFC-e (Will Fiscal, src/fiscal/): uma linha por venda enviada à SEFAZ pelo provedor. `ref` é a referência no
    # provedor (o uuid da venda). Situações: pendente → autorizada | rejeitada | erro; autorizada → cancelada.
    """CREATE TABLE IF NOT EXISTS nfce_notas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        venda_id INTEGER NOT NULL UNIQUE REFERENCES vendas(id),
        ref TEXT NOT NULL UNIQUE,
        ambiente TEXT NOT NULL CHECK (ambiente IN ('homologacao','producao')),
        situacao TEXT NOT NULL DEFAULT 'pendente'
            CHECK (situacao IN ('pendente','processando','autorizada','rejeitada','erro','cancelada')),
        cpf TEXT,
        numero TEXT, serie TEXT, chave TEXT,
        qrcode_url TEXT, url_consulta TEXT, caminho_xml TEXT, caminho_danfe TEXT,
        status_sefaz TEXT, mensagem TEXT NOT NULL DEFAULT '',
        tentativas INTEGER NOT NULL DEFAULT 0,
        proxima_tentativa TEXT,
        criada_em TEXT NOT NULL,
        autorizada_em TEXT,
        cancelada_em TEXT,
        justificativa TEXT,
        impressa INTEGER NOT NULL DEFAULT 0,
        contingencia_em TEXT,
        inutilizada_em TEXT,
        protocolo TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_nfce_situacao ON nfce_notas(situacao)",
    # Senha de segurança do dono (só o hash), separada das senhas de entrada: autoriza apagar vendas de teste aqui e
    # no painel. Fica fora de `config` de propósito: a retaguarda espelha e altera a config pela nuvem.
    """CREATE TABLE IF NOT EXISTS seguranca_dono (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        senha_hash TEXT NOT NULL,
        atualizada_em TEXT NOT NULL,
        tentativas INTEGER NOT NULL DEFAULT 0,
        bloqueada_ate TEXT,
        enviada_em TEXT
    )""",
    # Vendas de teste apagadas (registro permanente: quem, quando, quanto). enviada_em: a nuvem confirmou e apagou lá.
    """CREATE TABLE IF NOT EXISTS vendas_apagadas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uuid TEXT NOT NULL UNIQUE,
        cupom INTEGER,
        status TEXT,
        total_cent INTEGER NOT NULL DEFAULT 0,
        fechada_em TEXT,
        turno_id INTEGER,
        origem TEXT NOT NULL CHECK (origem IN ('caixa', 'painel')),
        operador_id INTEGER,
        apagada_em TEXT NOT NULL,
        enviada_em TEXT
    )""",
    # Pedido do painel recusado pelo caixa (NFC-e, devolução, fiado, Pix): a nuvem mostra o motivo ao dono.
    """CREATE TABLE IF NOT EXISTS vendas_apagar_recusadas (
        uuid TEXT PRIMARY KEY,
        motivo TEXT NOT NULL,
        recusada_em TEXT NOT NULL,
        enviada_em TEXT
    )""",
    # XMLs da NFC-e (produção) já copiados para a nuvem, pelo nome do arquivo em nfce/producao/.
    """CREATE TABLE IF NOT EXISTS nfce_xmls_enviados (
        arquivo TEXT PRIMARY KEY,
        enviado_em TEXT NOT NULL
    )""",
    # Pix integrado (Mercado Pago): cada QR Code gerado no caixa. O pagamento só entra na venda depois que o banco
    # confirma; `pagamento_id` liga a cobrança ao pagamento lançado. `referencia` é a chave de idempotência enviada.
    """CREATE TABLE IF NOT EXISTS pix_cobrancas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        venda_id INTEGER NOT NULL REFERENCES vendas(id),
        valor_cent INTEGER NOT NULL CHECK (valor_cent > 0),
        referencia TEXT NOT NULL UNIQUE,
        provedor_id TEXT,
        situacao TEXT NOT NULL DEFAULT 'pendente'
            CHECK (situacao IN ('pendente','aprovado','cancelado','expirado','erro')),
        copia_cola TEXT,
        mensagem TEXT NOT NULL DEFAULT '',
        pagamento_id INTEGER REFERENCES pagamentos_venda(id) ON DELETE SET NULL,
        operador_id INTEGER,
        criada_em TEXT NOT NULL,
        aprovada_em TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_pix_venda ON pix_cobrancas(venda_id)",
    # Autoatendimento (v64): cada pedido do totem ou do atendente vira uma comanda normal. `segredo` só o
    # aparelho que criou o Pix conhece (não vai para o papel nem para a lista do funcionário). `ticket` é o
    # texto que saiu na cozinha, para reimprimir igual. `impresso` (v65) diz se a térmica aceitou: NULL ainda
    # não imprimiu, 1 saiu, 0 a impressora recusou.
    """CREATE TABLE IF NOT EXISTS totem_pedidos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        senha INTEGER NOT NULL,
        venda_id INTEGER NOT NULL REFERENCES vendas(id),
        origem TEXT NOT NULL CHECK (origem IN ('autoatendimento','atendente')),
        nome TEXT NOT NULL DEFAULT '',
        mesa TEXT NOT NULL DEFAULT '',
        situacao TEXT NOT NULL CHECK (situacao IN ('aguardando_pix','aberto','pago','cancelado')),
        cobranca_id INTEGER REFERENCES pix_cobrancas(id),
        segredo TEXT NOT NULL,
        ticket TEXT NOT NULL DEFAULT '',
        criado_em TEXT NOT NULL,
        operador_id INTEGER,
        impresso INTEGER
    )""",
    # Venda feita no celular ou tablet de um operador (src/movel/). `chave` nasce no aparelho: repetir o envio não vende duas vezes.
    """CREATE TABLE IF NOT EXISTS movel_vendas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chave TEXT NOT NULL UNIQUE,
        venda_id INTEGER NOT NULL REFERENCES vendas(id) ON DELETE CASCADE,
        operador_id INTEGER NOT NULL,
        situacao TEXT NOT NULL CHECK (situacao IN ('aguardando_pix','no_caixa','assumida','pago','cancelado')),
        cobranca_id INTEGER,
        cliente TEXT NOT NULL DEFAULT '',
        criado_em TEXT NOT NULL
    )""",
    # A comanda que já saiu na impressora da cozinha pela página do celular (src/movel/cozinha.py).
    """CREATE TABLE IF NOT EXISTS cozinha_comandas (
        venda_id INTEGER PRIMARY KEY REFERENCES vendas(id) ON DELETE CASCADE,
        impressa_em TEXT NOT NULL
    )""",
    # Servidor da loja (src/loja/): o que os outros caixas contaram. Cópia para ler sem rede; some e volta sozinha.
    """CREATE TABLE IF NOT EXISTS loja_caixas (
        id TEXT PRIMARY KEY,
        nome TEXT NOT NULL,
        visto_em TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS loja_outros (
        caixa TEXT NOT NULL,
        produto_id INTEGER NOT NULL,
        nome TEXT NOT NULL,
        barras TEXT NOT NULL DEFAULT '',
        saldo REAL,
        aberto REAL NOT NULL DEFAULT 0,
        meu_id INTEGER,
        PRIMARY KEY (caixa, produto_id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_loja_outros_meu ON loja_outros(meu_id)",
    # Acerto de contagem que este caixa mandou para outro, e os que ele já aplicou de outros (para não aplicar duas vezes).
    """CREATE TABLE IF NOT EXISTS loja_acertos (
        id TEXT PRIMARY KEY,
        caixa TEXT NOT NULL,
        produto_id INTEGER NOT NULL,
        delta REAL NOT NULL,
        feito INTEGER NOT NULL DEFAULT 0,
        criado_em TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_loja_acertos_caixa ON loja_acertos(caixa, produto_id, feito)",
    """CREATE TABLE IF NOT EXISTS loja_aplicados (
        id TEXT PRIMARY KEY,
        aplicado_em TEXT NOT NULL
    )""",
    # Cozinha: a fila de lanches dos outros caixas, o que já saiu no papel aqui e o recado de volta ("começou", "pronto", "impressa").
    """CREATE TABLE IF NOT EXISTS loja_cozinha (
        caixa TEXT PRIMARY KEY,
        dados TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS loja_comandas (
        caixa TEXT NOT NULL,
        venda_id INTEGER NOT NULL,
        impressa_em TEXT NOT NULL,
        PRIMARY KEY (caixa, venda_id)
    )""",
    """CREATE TABLE IF NOT EXISTS loja_recados (
        id TEXT PRIMARY KEY,
        caixa TEXT NOT NULL,
        venda_id INTEGER NOT NULL,
        que TEXT NOT NULL,
        feito INTEGER NOT NULL DEFAULT 0,
        criado_em TEXT NOT NULL
    )""",
    # Preço e código de barras como estavam na última conversa: a diferença diz o que mudou aqui, e quando.
    """CREATE TABLE IF NOT EXISTS loja_cadastro (
        produto_id INTEGER PRIMARY KEY,
        dados TEXT NOT NULL,
        mudou_em REAL NOT NULL DEFAULT 0,
        nasceu INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS ix_movel_vendas_venda ON movel_vendas(venda_id)",
    "CREATE INDEX IF NOT EXISTS ix_movel_vendas_situacao ON movel_vendas(situacao, criado_em)",
    "CREATE INDEX IF NOT EXISTS ix_totem_pedidos_venda ON totem_pedidos(venda_id)",
    "CREATE INDEX IF NOT EXISTS ix_totem_pedidos_criado ON totem_pedidos(criado_em, id)",
    # Comandos da retaguarda na nuvem já aplicados neste caixa (src/controllers/retaguarda_controller.py). `id` é o do
    # comando na nuvem: garante que cada um é aplicado uma vez. `aviso_ok = 0` é resultado que a nuvem ainda não confirmou.
    """CREATE TABLE IF NOT EXISTS retaguarda_comandos (
        id INTEGER PRIMARY KEY,
        tipo TEXT NOT NULL,
        resumo TEXT NOT NULL DEFAULT '',
        autor TEXT NOT NULL DEFAULT '',
        criado_em TEXT,
        aplicado_em TEXT NOT NULL,
        situacao TEXT NOT NULL CHECK (situacao IN ('aplicado','recusado')),
        detalhe TEXT NOT NULL DEFAULT '',
        novo_id INTEGER,
        aviso_ok INTEGER NOT NULL DEFAULT 0
    )""",
    # Notas de compra que o dono subiu pelo painel (src/sync/notas_dono.py). `id` é o da nota na nuvem. O XML fica
    # aqui até a conferência; `aviso_ok = 0` é desfecho (lançada ou recusada) que a nuvem ainda não confirmou.
    """CREATE TABLE IF NOT EXISTS notas_dono (
        id INTEGER PRIMARY KEY,
        chave TEXT NOT NULL,
        numero TEXT NOT NULL DEFAULT '',
        emitente TEXT NOT NULL DEFAULT '',
        arquivo TEXT NOT NULL DEFAULT 'nota.xml',
        xml BLOB,
        enviada_em TEXT,
        recebida_em TEXT NOT NULL,
        situacao TEXT NOT NULL DEFAULT 'pendente' CHECK (situacao IN ('pendente','lancada','recusada')),
        situacao_em TEXT,
        detalhe TEXT NOT NULL DEFAULT '',
        aviso_ok INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS pedidos_mesa_importados (
        pedido_id INTEGER PRIMARY KEY,
        venda_id INTEGER NOT NULL REFERENCES vendas(id) ON DELETE CASCADE,
        aviso TEXT NOT NULL DEFAULT 'aceito',
        aviso_ok INTEGER NOT NULL DEFAULT 0,
        criado_em TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS produto_opcoes (
        produto_id INTEGER PRIMARY KEY REFERENCES produtos(id) ON DELETE CASCADE,
        grupos_json TEXT NOT NULL DEFAULT '[]'
    )""",
    "CREATE TABLE IF NOT EXISTS painel_revisao (id INTEGER PRIMARY KEY CHECK (id = 1), revisao INTEGER NOT NULL)",
    "INSERT OR IGNORE INTO painel_revisao(id, revisao) VALUES (1, 0)",
    """CREATE TABLE IF NOT EXISTS painel_devolucoes_enviadas (
        uuid TEXT PRIMARY KEY REFERENCES devolucoes(uuid) ON DELETE CASCADE,
        enviado_em TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS custo_historico (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        produto_id INTEGER NOT NULL,
        custo_anterior_cent INTEGER NOT NULL,
        custo_novo_cent INTEGER NOT NULL,
        quantidade REAL NOT NULL DEFAULT 0,
        origem TEXT NOT NULL,
        ref_tipo TEXT,
        ref_id INTEGER,
        criado_em TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_custo_historico_prod ON custo_historico(produto_id, id)",
    """CREATE TABLE IF NOT EXISTS itens_venda_custos (
        item_id INTEGER PRIMARY KEY REFERENCES itens_venda(id) ON DELETE CASCADE,
        custo_cent INTEGER NOT NULL CHECK (custo_cent >= 0),
        recuperavel INTEGER NOT NULL CHECK (recuperavel IN (0, 1)),
        registrado_em TEXT NOT NULL
    )""",
    *PAGAMENTOS_ITENS_DDL,
    *RETORNAVEIS_DDL,
    *HOTEL_DDL,
    *DEVOLUCOES_DDL,
    PRODUTOS_HISTORICO_DDL,
    # ------------------------------------------------------------ infraestrutura
    """CREATE TABLE IF NOT EXISTS config (
        chave TEXT PRIMARY KEY,
        valor TEXT
    )""",
    """CREATE TABLE IF NOT EXISTS loja (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        razao_social TEXT, nome_fantasia TEXT, slogan TEXT, cnpj TEXT, ie TEXT,
        endereco TEXT, complemento TEXT, bairro TEXT, cidade TEXT, uf TEXT, cep TEXT,
        telefone TEXT, email TEXT, logotipo TEXT
    )""",
    MAQUINAS_DDL,
    """CREATE TABLE IF NOT EXISTS acessos (
        modulo TEXT PRIMARY KEY,
        descricao TEXT NOT NULL,
        grupo TEXT NOT NULL,
        nivel INTEGER NOT NULL CHECK (nivel BETWEEN 1 AND 4)
    )""",
    """CREATE TABLE IF NOT EXISTS log_eventos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        quando TEXT NOT NULL,
        operador_id INTEGER,
        evento TEXT NOT NULL,
        detalhe TEXT
    )""",
    # ------------------------------------------------------------------ cadastros
    """CREATE TABLE IF NOT EXISTS unidades (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE,
        abreviatura TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS grupos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE
    )""",
    """CREATE TABLE IF NOT EXISTS subgrupos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL,
        grupo_id INTEGER NOT NULL REFERENCES grupos(id),
        impressora_remota INTEGER NOT NULL DEFAULT 0,
        setor_impressao_id INTEGER REFERENCES setores_impressao(id),
        rodizio_incluso INTEGER NOT NULL DEFAULT 0,
        figura TEXT,
        UNIQUE (grupo_id, nome)
    )""",
    """CREATE TABLE IF NOT EXISTS aliquotas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        descricao TEXT NOT NULL UNIQUE,
        aliquota REAL NOT NULL DEFAULT 0,
        formato TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS produtos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        codigo TEXT NOT NULL UNIQUE,
        nome TEXT NOT NULL UNIQUE,
        subgrupo_id INTEGER NOT NULL REFERENCES subgrupos(id),
        unidade_id INTEGER NOT NULL REFERENCES unidades(id),
        aliquota_id INTEGER REFERENCES aliquotas(id),
        preco_cent INTEGER NOT NULL DEFAULT 0,
        preco_gelada_cent INTEGER NOT NULL DEFAULT 0,
        atacado_qtd REAL NOT NULL DEFAULT 0,
        preco_atacado_cent INTEGER NOT NULL DEFAULT 0,
        atacado_gelada_qtd REAL NOT NULL DEFAULT 0,
        preco_atacado_gelada_cent INTEGER NOT NULL DEFAULT 0,
        casco_produto_id INTEGER REFERENCES produtos(id),
        cobrar_servico INTEGER NOT NULL DEFAULT 1,
        venda INTEGER NOT NULL DEFAULT 1,
        aceita_decimal INTEGER NOT NULL DEFAULT 0,
        atalho TEXT,
        cbarra TEXT,
        controla_estoque INTEGER NOT NULL DEFAULT 0,
        estoque_minimo REAL NOT NULL DEFAULT 0,
        qt_atual REAL NOT NULL DEFAULT 0,
        qt_inicial REAL NOT NULL DEFAULT 0,
        ult_preco_cent INTEGER NOT NULL DEFAULT 0,
        ult_atualizacao TEXT,
        partes INTEGER NOT NULL DEFAULT 1 CHECK (partes BETWEEN 1 AND 55),
        maior INTEGER NOT NULL DEFAULT 1,
        montagem INTEGER NOT NULL DEFAULT 0,
        para_ser_montado INTEGER NOT NULL DEFAULT 0,
        manual INTEGER NOT NULL DEFAULT 0,
        compoe INTEGER NOT NULL DEFAULT 1,
        composto INTEGER NOT NULL DEFAULT 0,
        usa_observacao INTEGER NOT NULL DEFAULT 0,
        comissao_pct REAL NOT NULL DEFAULT 0,
        promo_de TEXT, promo_ate TEXT, promo_preco_cent INTEGER NOT NULL DEFAULT 0,
        sem_inicial INTEGER, sem_final INTEGER, sem_preco_cent INTEGER NOT NULL DEFAULT 0,
        hora_ini TEXT, hora_fim TEXT, hora_preco_cent INTEGER NOT NULL DEFAULT 0,
        promo_gelada_cent INTEGER NOT NULL DEFAULT 0, sem_gelada_cent INTEGER NOT NULL DEFAULT 0,
        hora_gelada_cent INTEGER NOT NULL DEFAULT 0,
        bandeira2 INTEGER NOT NULL DEFAULT 1 CHECK (bandeira2 IN (0, 1)),
        preco_bandeira2_cent INTEGER NOT NULL DEFAULT 0 CHECK (preco_bandeira2_cent >= 0),
        preco_gelada_bandeira2_cent INTEGER NOT NULL DEFAULT 0 CHECK (preco_gelada_bandeira2_cent >= 0),
        validade_dias INTEGER NOT NULL DEFAULT 0,
        balanca INTEGER NOT NULL DEFAULT 0,
        automatico INTEGER NOT NULL DEFAULT 0,
        texto_sugestao TEXT,
        ncm TEXT, desc_aliq_icms TEXT, situacao_tributaria TEXT,
        aliquota_ipi REAL NOT NULL DEFAULT 0, reducao_base REAL NOT NULL DEFAULT 0,
        cfop TEXT, cest TEXT, origem_mercadoria TEXT, ibscbs_cst TEXT, ibscbs_class TEXT,
        mostrar_no_cardapio INTEGER NOT NULL DEFAULT 1,
        custo_medio_cent INTEGER NOT NULL DEFAULT 0,
        ativo INTEGER NOT NULL DEFAULT 1
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_produtos_cbarra ON produtos(cbarra) WHERE cbarra IS NOT NULL AND cbarra <> ''",
    "CREATE INDEX IF NOT EXISTS ix_produtos_subgrupo ON produtos(subgrupo_id)",
    """CREATE TABLE IF NOT EXISTS observacoes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        codigo INTEGER NOT NULL UNIQUE,
        texto TEXT NOT NULL UNIQUE
    )""",
    """CREATE TABLE IF NOT EXISTS composicoes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        produto_id INTEGER NOT NULL REFERENCES produtos(id) ON DELETE CASCADE,
        insumo_id INTEGER NOT NULL REFERENCES produtos(id),
        quantidade REAL NOT NULL CHECK (quantidade > 0),
        UNIQUE (produto_id, insumo_id)
    )""",
    """CREATE TABLE IF NOT EXISTS cargos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE
    )""",
    """CREATE TABLE IF NOT EXISTS operadores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE COLLATE NOCASE,
        senha TEXT NOT NULL,
        nivel INTEGER NOT NULL DEFAULT 0 CHECK (nivel BETWEEN 0 AND 4),
        cargo_id INTEGER REFERENCES cargos(id),
        garcom INTEGER NOT NULL DEFAULT 0,
        entregador INTEGER NOT NULL DEFAULT 0,
        vendedor INTEGER NOT NULL DEFAULT 0,
        recebe_comissao INTEGER NOT NULL DEFAULT 0,
        comissao_pct REAL NOT NULL DEFAULT 0,
        ativo INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS fornecedores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE,
        contato TEXT, ddd TEXT, telefone TEXT, celular TEXT, cnpj TEXT, ie TEXT,
        endereco TEXT, complemento TEXT, bairro TEXT, cidade TEXT, uf TEXT, cep TEXT,
        email TEXT, obs TEXT,
        prazo_entrega_dias INTEGER NOT NULL DEFAULT 0,
        ativo INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS bairros (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE,
        taxa_cent INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS clientes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        numero_consulta TEXT NOT NULL UNIQUE,
        nome TEXT NOT NULL,
        endereco TEXT, complemento TEXT, cep TEXT, codigo TEXT,
        bairro_id INTEGER REFERENCES bairros(id),
        cidade TEXT, telefone TEXT, rg TEXT, cpf TEXT, email TEXT, obs TEXT,
        limite_cent INTEGER NOT NULL DEFAULT 0,
        saldo_cent INTEGER NOT NULL DEFAULT 0,
        ativo INTEGER NOT NULL DEFAULT 1
    )""",
    "CREATE INDEX IF NOT EXISTS ix_clientes_nome ON clientes(nome)",
    """CREATE TABLE IF NOT EXISTS tipos_pagamento (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tipo TEXT NOT NULL UNIQUE,
        ordem INTEGER NOT NULL DEFAULT 0,
        caixa INTEGER NOT NULL DEFAULT 1,
        emite_vale INTEGER NOT NULL DEFAULT 0,
        permite_troco INTEGER NOT NULL DEFAULT 0,
        na_gaveta INTEGER NOT NULL DEFAULT 1,
        saldo_inicial_cent INTEGER NOT NULL DEFAULT 0,
        taxa_pct REAL NOT NULL DEFAULT 0,
        desc_cartao_pct REAL NOT NULL DEFAULT 0,
        vias INTEGER NOT NULL DEFAULT 1,
        tipo_tef INTEGER NOT NULL DEFAULT 0,
        aciona_tef INTEGER NOT NULL DEFAULT 0,
        cheque_tef INTEGER NOT NULL DEFAULT 0,
        mais_info INTEGER NOT NULL DEFAULT 0,
        forma_fiscal TEXT,
        acrescimo_cent INTEGER NOT NULL DEFAULT 0,
        ativo INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS planos_contas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE,
        codigo TEXT NOT NULL UNIQUE,
        debito INTEGER NOT NULL DEFAULT 1,
        resultado INTEGER NOT NULL DEFAULT 1,
        ordem INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS subplanos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL,
        plano_id INTEGER NOT NULL REFERENCES planos_contas(id),
        UNIQUE (plano_id, nome)
    )""",
    # -------------------------------------------------------------------- contas
    """CREATE TABLE IF NOT EXISTS contas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        subplano_id INTEGER NOT NULL REFERENCES subplanos(id),
        descricao TEXT NOT NULL,
        tipo_pagamento_id INTEGER NOT NULL REFERENCES tipos_pagamento(id),
        valor_cent INTEGER NOT NULL,
        documento TEXT, mercadoria INTEGER NOT NULL DEFAULT 0, nota TEXT,
        previsao INTEGER NOT NULL DEFAULT 0,
        dt_entrada TEXT NOT NULL, dt_vencimento TEXT NOT NULL, dt_quitacao TEXT,
        fornecedor_id INTEGER REFERENCES fornecedores(id),
        transferir_para_id INTEGER REFERENCES tipos_pagamento(id),
        lancamento_estoque_id INTEGER,
        parcela TEXT,
        operador_id INTEGER REFERENCES operadores(id),
        criado_em TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_contas_venc ON contas(dt_vencimento)",
    # ------------------------------------------------------------------- estoque
    """CREATE TABLE IF NOT EXISTS lancamentos_estoque (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tipo TEXT NOT NULL CHECK (tipo IN
            ('inicial','pedido','compra','entrada','saida','descarte','contagem','desc_acabados')),
        data TEXT NOT NULL,
        descricao TEXT, documento TEXT, nota_fiscal TEXT,
        fornecedor_id INTEGER REFERENCES fornecedores(id),
        valor_cent INTEGER NOT NULL DEFAULT 0,
        desconto_cent INTEGER NOT NULL DEFAULT 0,
        operador_id INTEGER REFERENCES operadores(id),
        criado_em TEXT,
        tipo_perda TEXT CHECK (tipo_perda IS NULL OR tipo_perda IN ('quebra','oxidacao','devolucao'))
    )""",
    """CREATE TABLE IF NOT EXISTS itens_estoque (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        lancamento_id INTEGER NOT NULL REFERENCES lancamentos_estoque(id) ON DELETE CASCADE,
        produto_id INTEGER NOT NULL REFERENCES produtos(id),
        quantidade REAL NOT NULL,
        preco_unit_cent INTEGER NOT NULL DEFAULT 0,
        desconto_cent INTEGER NOT NULL DEFAULT 0,
        valor_cent INTEGER NOT NULL DEFAULT 0,
        qt_anterior REAL NOT NULL DEFAULT 0,
        diferenca REAL NOT NULL DEFAULT 0,
        aplicado INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS movimentos_estoque (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        produto_id INTEGER NOT NULL REFERENCES produtos(id),
        tipo TEXT NOT NULL,
        quantidade REAL NOT NULL,
        qt_apos REAL NOT NULL,
        ref_tipo TEXT, ref_id INTEGER,
        criado_em TEXT NOT NULL,
        operador_id INTEGER REFERENCES operadores(id),
        observacao TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_movest_prod ON movimentos_estoque(produto_id, criado_em)",
    """CREATE TABLE IF NOT EXISTS importacoes_nfe (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        chave TEXT NOT NULL UNIQUE,
        arquivo TEXT NOT NULL,
        numero TEXT NOT NULL,
        emitente TEXT NOT NULL,
        cnpj TEXT NOT NULL DEFAULT '',
        data_emissao TEXT,
        importado_em TEXT NOT NULL,
        operador_id INTEGER REFERENCES operadores(id),
        lancamento_id INTEGER NOT NULL REFERENCES lancamentos_estoque(id),
        quantidade_itens INTEGER NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS itens_importacao_nfe (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        importacao_id INTEGER NOT NULL REFERENCES importacoes_nfe(id) ON DELETE CASCADE,
        produto_id INTEGER NOT NULL REFERENCES produtos_historico(id),
        codigo_xml TEXT NOT NULL DEFAULT '',
        ean TEXT NOT NULL DEFAULT '',
        nome_xml TEXT NOT NULL,
        quantidade REAL NOT NULL,
        custo_unit_cent INTEGER NOT NULL,
        custo_total_cent INTEGER NOT NULL,
        resultado TEXT NOT NULL CHECK (resultado IN ('criado','atualizado'))
    )""",
    "CREATE INDEX IF NOT EXISTS ix_itens_importacao_nfe_produto ON itens_importacao_nfe(produto_id)",
    """CREATE TABLE IF NOT EXISTS nfe_vinculos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        fornecedor_id INTEGER NOT NULL REFERENCES fornecedores(id),
        codigo_fornecedor TEXT NOT NULL,
        produto_id INTEGER NOT NULL REFERENCES produtos(id),
        fator REAL NOT NULL DEFAULT 1,
        UNIQUE (fornecedor_id, codigo_fornecedor)
    )""",
    # ------------------------------------------------------------- caixa / vendas
    """CREATE TABLE IF NOT EXISTS turnos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        numero INTEGER NOT NULL,
        terminal INTEGER NOT NULL DEFAULT 1,
        operador_id INTEGER REFERENCES operadores(id),
        aberto_em TEXT NOT NULL,
        valor_inicial_cent INTEGER NOT NULL DEFAULT 0,
        cupom_inicial INTEGER NOT NULL DEFAULT 0,
        fechado_em TEXT,
        valor_final_cent INTEGER,
        cupom_final INTEGER,
        esperado_cent INTEGER,
        resultado_cent INTEGER,
        fechado_por INTEGER REFERENCES operadores(id),
        status TEXT NOT NULL DEFAULT 'aberto' CHECK (status IN ('aberto','fechado'))
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_turno_aberto ON turnos(terminal) WHERE status = 'aberto'",
    """CREATE TABLE IF NOT EXISTS vendas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uuid TEXT NOT NULL UNIQUE,
        cupom INTEGER,
        turno_id INTEGER REFERENCES turnos(id),
        terminal INTEGER NOT NULL DEFAULT 1,
        operador_id INTEGER REFERENCES operadores(id),
        modalidade TEXT NOT NULL DEFAULT 'balcao'
            CHECK (modalidade IN ('balcao','mesa','caderneta','entrega')),
        posicao INTEGER NOT NULL DEFAULT 0,
        comanda INTEGER NOT NULL DEFAULT 0,
        status TEXT NOT NULL DEFAULT 'aberta'
            CHECK (status IN ('aberta','conta_enviada','fechada','cancelada')),
        aberta_em TEXT NOT NULL,
        ultimo_lancamento_em TEXT,
        fechada_em TEXT,
        pessoas INTEGER NOT NULL DEFAULT 0,
        garcom_id INTEGER REFERENCES operadores(id),
        vendedor_id INTEGER REFERENCES operadores(id),
        entregador_id INTEGER REFERENCES operadores(id),
        cliente_id INTEGER REFERENCES clientes(id),
        subtotal_cent INTEGER NOT NULL DEFAULT 0,
        desconto_cent INTEGER NOT NULL DEFAULT 0,
        desconto_pct REAL NOT NULL DEFAULT 0,
        servico_cent INTEGER NOT NULL DEFAULT 0,
        servico_manual INTEGER NOT NULL DEFAULT 0,
        rodizio INTEGER NOT NULL DEFAULT 0,
        rodizio_total_cent INTEGER NOT NULL DEFAULT 0,
        prepago INTEGER NOT NULL DEFAULT 0,
        taxa_cent INTEGER NOT NULL DEFAULT 0,
        acrescimo_cent INTEGER NOT NULL DEFAULT 0,
        total_cent INTEGER NOT NULL DEFAULT 0,
        pago_cent INTEGER NOT NULL DEFAULT 0,
        troco_cent INTEGER NOT NULL DEFAULT 0,
        vale_cent INTEGER NOT NULL DEFAULT 0,
        troco_para_cent INTEGER NOT NULL DEFAULT 0,
        mensagem TEXT,
        apelido TEXT,
        forma_online TEXT,
        pedido_online_id INTEGER,
        pedido_online_aviso TEXT,
        pedido_online_aviso_ok INTEGER NOT NULL DEFAULT 1,
        saida_entrega_em TEXT,
        cancelada_por INTEGER REFERENCES operadores(id),
        motivo_cancelamento TEXT,
        sincronizado INTEGER NOT NULL DEFAULT 0,
        garota_quarto INTEGER,
        quarto_pedido INTEGER,
        origem TEXT,
        cpf_nota TEXT
    )""",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_vendas_cupom ON vendas(cupom) WHERE cupom IS NOT NULL",
    "CREATE INDEX IF NOT EXISTS ix_vendas_status ON vendas(status, modalidade)",
    "CREATE INDEX IF NOT EXISTS ix_vendas_fechada ON vendas(fechada_em)",
    "CREATE INDEX IF NOT EXISTS ix_vendas_sync ON vendas(sincronizado)",
    """CREATE TABLE IF NOT EXISTS itens_venda (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        venda_id INTEGER NOT NULL REFERENCES vendas(id) ON DELETE CASCADE,
        produto_id INTEGER NOT NULL REFERENCES produtos(id),
        quantidade REAL NOT NULL,
        preco_unit_cent INTEGER NOT NULL,
        preco_base_cent INTEGER,
        regra_preco_json TEXT,
        opcoes_json TEXT NOT NULL DEFAULT '[]',
        adicionais_cent INTEGER NOT NULL DEFAULT 0 CHECK (adicionais_cent >= 0),
        temperatura TEXT NOT NULL DEFAULT 'natural' CHECK (temperatura IN ('natural', 'gelada')),
        cascos_emprestados INTEGER NOT NULL DEFAULT 0 CHECK (cascos_emprestados >= 0),
        garota_quarto INTEGER,
        quarto_pedido INTEGER,
        total_cent INTEGER NOT NULL,
        cobra_servico INTEGER NOT NULL DEFAULT 1,
        observacao TEXT,
        comissao_cent INTEGER NOT NULL DEFAULT 0,
        partes INTEGER NOT NULL DEFAULT 1,
        cancelado INTEGER NOT NULL DEFAULT 0,
        cancelado_em TEXT,
        operador_id INTEGER REFERENCES operadores(id),
        criado_em TEXT NOT NULL,
        status_preparo TEXT NOT NULL DEFAULT 'pendente',
        preparo_atualizado_em TEXT,
        preparo_operador_id INTEGER REFERENCES operadores(id)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_itens_venda ON itens_venda(venda_id)",
    """CREATE TABLE IF NOT EXISTS itens_venda_partes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        item_id INTEGER NOT NULL REFERENCES itens_venda(id) ON DELETE CASCADE,
        produto_id INTEGER NOT NULL REFERENCES produtos(id),
        fracao REAL NOT NULL
    )""",
    # turno_id (v9): turno em que o dinheiro entrou. O adiantamento de uma mesa conta nesse turno, mesmo que a conta
    # feche no seguinte. Fica NULL só no pagamento antigo de uma mesa ainda aberta, que conta no turno da venda.
    """CREATE TABLE IF NOT EXISTS pagamentos_venda (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        venda_id INTEGER NOT NULL REFERENCES vendas(id) ON DELETE CASCADE,
        tipo_pagamento_id INTEGER NOT NULL REFERENCES tipos_pagamento(id),
        valor_cent INTEGER NOT NULL,
        troco_cent INTEGER NOT NULL DEFAULT 0,
        criado_em TEXT NOT NULL,
        turno_id INTEGER REFERENCES turnos(id),
        recarga INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS ix_pagto_venda ON pagamentos_venda(venda_id)",
    """CREATE TABLE IF NOT EXISTS movimentos_caixa (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        turno_id INTEGER NOT NULL REFERENCES turnos(id),
        tipo TEXT NOT NULL CHECK (tipo IN ('entrada','saida')),
        valor_cent INTEGER NOT NULL CHECK (valor_cent > 0),
        descricao TEXT,
        operador_id INTEGER REFERENCES operadores(id),
        criado_em TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS repiques (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        turno_id INTEGER NOT NULL REFERENCES turnos(id),
        venda_id INTEGER REFERENCES vendas(id),
        posicao INTEGER NOT NULL DEFAULT 0,
        valor_cent INTEGER NOT NULL CHECK (valor_cent > 0),
        operador_id INTEGER REFERENCES operadores(id),
        criado_em TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS caderneta (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cliente_id INTEGER NOT NULL REFERENCES clientes(id),
        venda_id INTEGER REFERENCES vendas(id),
        tipo TEXT NOT NULL CHECK (tipo IN ('debito','credito')),
        valor_cent INTEGER NOT NULL CHECK (valor_cent > 0),
        descricao TEXT,
        criado_em TEXT NOT NULL
    )""",
    "CREATE INDEX IF NOT EXISTS ix_caderneta_cli ON caderneta(cliente_id)",
    # Setores de impressão (v19): impressoras remotas nomeadas (cozinha, bar...), para o módulo de operação
    # Cozinha/Bar (usar_cozinha_bar). Sem CHECK em conexao: mesmo motivo do modo_impressao acima.
    """CREATE TABLE IF NOT EXISTS setores_impressao (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT NOT NULL UNIQUE,
        conexao TEXT NOT NULL DEFAULT 'pasta',
        pasta TEXT,
        endereco TEXT,
        ativo INTEGER NOT NULL DEFAULT 1,
        ordem INTEGER NOT NULL DEFAULT 0
    )""",
    # Fila de impressão (v5): o que vai para a impressora térmica/remota é gravado aqui e enviado por uma thread,
    # então a impressora fora do ar não trava o caixa e nenhum cupom se perde. `dados` são os bytes ESC/POS prontos.
    """CREATE TABLE IF NOT EXISTS fila_impressao (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        criado_em TEXT NOT NULL,
        destino TEXT NOT NULL DEFAULT 'caixa' CHECK (destino IN ('caixa','remota')),
        tipo TEXT,
        nome TEXT NOT NULL,
        dados BLOB NOT NULL,
        status TEXT NOT NULL DEFAULT 'pendente' CHECK (status IN ('pendente','enviando','enviado','erro','incerto','cancelado')),
        tentativas INTEGER NOT NULL DEFAULT 0,
        proxima_tentativa TEXT,
        ultimo_erro TEXT,
        enviado_em TEXT,
        venda_id INTEGER,
        setor_id INTEGER REFERENCES setores_impressao(id),
        terminal INTEGER NOT NULL DEFAULT 1
    )""",
    "CREATE INDEX IF NOT EXISTS ix_fila_status ON fila_impressao(status, destino, id)",
    # Telegram do dono (v11): `telegram_chats` são as conversas autorizadas (quem digitou o código de pareamento no bot);
    # `telegram_fila` são os avisos esperando envio (gravados na hora, enviados por uma thread: a internet fora do ar não
    # trava o caixa e o aviso sai quando voltar). `entregue_a` guarda os chats que já receberam (para não repetir).
    """CREATE TABLE IF NOT EXISTS telegram_chats (
        chat_id INTEGER PRIMARY KEY,
        nome TEXT,
        criado_em TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS telegram_fila (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        criado_em TEXT NOT NULL,
        tipo TEXT,
        texto TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pendente' CHECK (status IN ('pendente','enviado','erro')),
        tentativas INTEGER NOT NULL DEFAULT 0,
        entregue_a TEXT NOT NULL DEFAULT '',
        ultimo_erro TEXT,
        enviado_em TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_telegram_fila ON telegram_fila(status, id)",
    # Erros do caixa (v34): fila local, sobe no lote da nuvem. A assinatura junta os iguais.
    """CREATE TABLE IF NOT EXISTS erros_caixa (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        criado_em TEXT NOT NULL,
        atualizado_em TEXT NOT NULL,
        nivel TEXT NOT NULL,
        modulo TEXT NOT NULL,
        mensagem TEXT NOT NULL,
        traceback TEXT NOT NULL,
        contexto TEXT NOT NULL,
        assinatura TEXT NOT NULL UNIQUE,
        vezes INTEGER NOT NULL DEFAULT 1,
        enviado INTEGER NOT NULL DEFAULT 0
    )""",
    "CREATE INDEX IF NOT EXISTS ix_erros_caixa_enviado ON erros_caixa(enviado, id)",
    # Foto do produto (v37): fica no banco (entra no backup e muda de computador junto). `imagem` é a cópia
    # normalizada (JPEG, até 480 px) e `miniatura` a do cardápio (JPEG, até 160 px). `origem` guarda o endereço https
    # quando a foto veio da internet (o cardápio usa o endereço em vez da miniatura). Apagar o produto apaga a foto.
    """CREATE TABLE IF NOT EXISTS produto_fotos (
        produto_id INTEGER PRIMARY KEY REFERENCES produtos(id) ON DELETE CASCADE,
        imagem BLOB NOT NULL,
        miniatura BLOB NOT NULL,
        origem TEXT NOT NULL DEFAULT '',
        sha256 TEXT NOT NULL,
        atualizado_em TEXT NOT NULL
    )""",
    # A contagem do dia (controllers/estoque_inteligente_controller.py): os produtos que o sistema escolheu para conferir hoje.
    # Fica gravada para a lista não mudar no meio da noite nem ao reabrir o programa.
    """CREATE TABLE IF NOT EXISTS contagem_do_dia (
        dia TEXT NOT NULL,
        produto_id INTEGER NOT NULL REFERENCES produtos(id) ON DELETE CASCADE,
        ordem INTEGER NOT NULL,
        motivo TEXT NOT NULL,
        situacao TEXT NOT NULL DEFAULT 'pendente' CHECK (situacao IN ('pendente','contado','pulado')),
        quantidade REAL, diferenca REAL, valor_cent INTEGER,
        operador_id INTEGER REFERENCES operadores(id) ON DELETE SET NULL,
        feito_em TEXT,
        PRIMARY KEY (dia, produto_id)
    )""",
    # A logo da loja para as telas (src/core/identidade_visual.py): PNG de até 900 px, com a transparência que tiver. No banco
    # ela entra no backup; o do cupom continua sendo o BMP de `loja.logotipo`, e `arquivo` diz a qual deles esta corresponde.
    """CREATE TABLE IF NOT EXISTS loja_imagens (
        chave TEXT PRIMARY KEY,
        imagem BLOB NOT NULL,
        sha256 TEXT NOT NULL,
        arquivo TEXT NOT NULL DEFAULT '',
        atualizado_em TEXT NOT NULL
    )""",
    # Comissão das garotas (v7): o código 50 do caixa marca a comissão no número da garota (o mesmo da comanda dela).
    # Não é venda: não entra em faturamento nem estoque. Fica 'pendente' até ser paga (sai dinheiro do caixa) ou cancelada.
    """CREATE TABLE IF NOT EXISTS garotas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        numero INTEGER NOT NULL UNIQUE CHECK (numero BETWEEN 1 AND 99999),
        nome TEXT NOT NULL,
        observacao TEXT,
        ativo INTEGER NOT NULL DEFAULT 1
    )""",
    """CREATE TABLE IF NOT EXISTS comissoes_garotas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        garota INTEGER NOT NULL CHECK (garota BETWEEN 1 AND 99999),
        valor_cent INTEGER NOT NULL CHECK (valor_cent > 0),
        turno_id INTEGER REFERENCES turnos(id),
        operador_id INTEGER REFERENCES operadores(id),
        observacao TEXT,
        criado_em TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pendente' CHECK (status IN ('pendente','paga','cancelada')),
        paga_em TEXT,
        pago_por INTEGER REFERENCES operadores(id),
        pago_turno_id INTEGER REFERENCES turnos(id),
        movimento_id INTEGER REFERENCES movimentos_caixa(id),
        cancelada_em TEXT,
        cancelada_por INTEGER REFERENCES operadores(id),
        motivo_cancelamento TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_comissoes_garota ON comissoes_garotas(garota, status)",
    "CREATE INDEX IF NOT EXISTS ix_comissoes_criado ON comissoes_garotas(criado_em)",
    "CREATE INDEX IF NOT EXISTS ix_comissoes_turno ON comissoes_garotas(turno_id)",
    # Acerto da garota (v12): cada pagamento a ela guarda a comissão paga, os shows lançados pelo operador (quantidade e valor de
    # cada um) e o total entregue. Shows de quartos são vinculados ao acerto pela tabela shows_quartos.
    """CREATE TABLE IF NOT EXISTS acertos_garotas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        garota INTEGER NOT NULL CHECK (garota BETWEEN 1 AND 99999),
        turno_id INTEGER REFERENCES turnos(id),
        operador_id INTEGER REFERENCES operadores(id),
        criado_em TEXT NOT NULL,
        comissao_cent INTEGER NOT NULL DEFAULT 0,
        shows_qtd INTEGER NOT NULL DEFAULT 0,
        show_valor_cent INTEGER NOT NULL DEFAULT 0,
        shows_cent INTEGER NOT NULL DEFAULT 0,
        total_cent INTEGER NOT NULL,
        movimento_id INTEGER REFERENCES movimentos_caixa(id),
        tirou_do_caixa INTEGER NOT NULL DEFAULT 0,
        pix_cent INTEGER NOT NULL DEFAULT 0,
        vale_cent INTEGER NOT NULL DEFAULT 0,
        nome TEXT,
        consumo_cent INTEGER NOT NULL DEFAULT 0
    )""",
    # Drinks da garota (v54): o que ela bebeu durante a noite, lançado na comanda dela com o preço digitado (dose da casa,
    # sem estoque) e descontado no acerto. Não é venda: não entra no faturamento.
    """CREATE TABLE IF NOT EXISTS consumos_garotas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        garota INTEGER NOT NULL CHECK (garota BETWEEN 1 AND 99999),
        valor_cent INTEGER NOT NULL CHECK (valor_cent > 0),
        turno_id INTEGER REFERENCES turnos(id),
        operador_id INTEGER REFERENCES operadores(id),
        criado_em TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'pendente' CHECK (status IN ('pendente','descontado','cancelado')),
        acerto_id INTEGER REFERENCES acertos_garotas(id),
        descontado_em TEXT,
        descontado_turno_id INTEGER REFERENCES turnos(id),
        cancelado_em TEXT,
        cancelado_por INTEGER REFERENCES operadores(id),
        motivo_cancelamento TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_consumos_garota ON consumos_garotas(garota, status)",
    "CREATE INDEX IF NOT EXISTS ix_consumos_turno ON consumos_garotas(turno_id)",
    "CREATE INDEX IF NOT EXISTS ix_acertos_garota ON acertos_garotas(garota, criado_em)",
    "CREATE INDEX IF NOT EXISTS ix_acertos_turno ON acertos_garotas(turno_id)",
    # Índices dos relatórios e do fechamento (v3). São criados também em bancos antigos, na próxima abertura.
    "CREATE INDEX IF NOT EXISTS ix_vendas_status_fechada ON vendas(status, fechada_em)",
    "CREATE INDEX IF NOT EXISTS ix_vendas_cliente ON vendas(cliente_id, status, fechada_em)",
    "CREATE INDEX IF NOT EXISTS ix_vendas_turno ON vendas(turno_id)",
    "CREATE INDEX IF NOT EXISTS ix_itens_produto ON itens_venda(produto_id)",
    "CREATE INDEX IF NOT EXISTS ix_partes_item ON itens_venda_partes(item_id)",
    "CREATE INDEX IF NOT EXISTS ix_pagto_tipo ON pagamentos_venda(tipo_pagamento_id)",
    "CREATE INDEX IF NOT EXISTS ix_movcaixa_turno ON movimentos_caixa(turno_id)",
    "CREATE INDEX IF NOT EXISTS ix_repiques_turno ON repiques(turno_id)",
    "CREATE INDEX IF NOT EXISTS ix_caderneta_venda ON caderneta(venda_id)",
    "CREATE INDEX IF NOT EXISTS ix_movest_ref ON movimentos_estoque(ref_tipo, ref_id)",
    "CREATE INDEX IF NOT EXISTS ix_itens_estoque_lanc ON itens_estoque(lancamento_id)",
    "CREATE INDEX IF NOT EXISTS ix_itens_estoque_prod ON itens_estoque(produto_id)",
    "CREATE INDEX IF NOT EXISTS ix_lanc_estoque_data ON lancamentos_estoque(data)",
    "CREATE INDEX IF NOT EXISTS ix_contas_quit ON contas(dt_quitacao)",
    # Controle de quartos (v31, módulo usar_quartos): só o tempo; o pagamento é venda normal no caixa. O início fica
    # gravado e o restante é calculado pelo relógio. Um uso aberto (liberado_em NULL) por quarto.
    """CREATE TABLE IF NOT EXISTS quartos_uso (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        quarto INTEGER NOT NULL CHECK (quarto > 0),
        inicio TEXT NOT NULL,
        blocos INTEGER NOT NULL CHECK (blocos > 0),
        minutos_bloco INTEGER NOT NULL CHECK (minutos_bloco > 0),
        valor_bloco_cent INTEGER NOT NULL DEFAULT 0,
        operador_id INTEGER REFERENCES operadores(id),
        liberado_em TEXT,
        liberado_por INTEGER REFERENCES operadores(id),
        excedeu_seg INTEGER NOT NULL DEFAULT 0,
        comanda_cliente TEXT,
        codigo_profissional TEXT
    )""",
    # Shows novos do quarto: não reconstruir históricos que já podem ter sido pagos manualmente.
    # acerto_id é uma referência histórica sem FK: limpar um acerto não reabre shows pagos.
    """CREATE TABLE IF NOT EXISTS shows_quartos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        uso_id INTEGER NOT NULL REFERENCES quartos_uso(id),
        garota INTEGER NOT NULL,
        blocos_total INTEGER NOT NULL,
        quantidade INTEGER NOT NULL CHECK (quantidade > 0),
        criado_em TEXT NOT NULL,
        acerto_id INTEGER,
        UNIQUE(uso_id, blocos_total)
    )""",
    "CREATE INDEX IF NOT EXISTS ix_shows_quartos_pendentes ON shows_quartos(garota, acerto_id)",
    "CREATE UNIQUE INDEX IF NOT EXISTS ix_quarto_em_uso ON quartos_uso(quarto) WHERE liberado_em IS NULL",
    # v41: quarto lançado na comanda do cliente (G25). Ao pagar, cada garota da venda vira um início, uma soma de tempo
    # no quarto em que ela já está ou uma espera na fila; `show_ids` permite desfazer se o cupom for cancelado.
    """CREATE TABLE IF NOT EXISTS quartos_vendas (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        venda_id INTEGER NOT NULL REFERENCES vendas(id),
        garota INTEGER NOT NULL,
        blocos INTEGER NOT NULL CHECK (blocos > 0),
        quarto INTEGER,
        uso_id INTEGER REFERENCES quartos_uso(id),
        situacao TEXT NOT NULL CHECK (situacao IN ('aguardando', 'iniciado', 'somado', 'cancelado')),
        show_ids TEXT NOT NULL DEFAULT '',
        comanda TEXT,
        criado_em TEXT NOT NULL,
        resolvido_em TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_quartos_vendas_venda ON quartos_vendas(venda_id)",
    "CREATE INDEX IF NOT EXISTS ix_quartos_vendas_fila ON quartos_vendas(situacao, id)",
    "CREATE INDEX IF NOT EXISTS ix_quartos_uso_inicio ON quartos_uso(inicio)",
]

def _gatilhos_painel() -> list[str]:
    """Invalida o retrato em qualquer conexão; confirmações e relógios do sync não exigem recalcular relatórios."""
    tabelas = ("vendas", "itens_venda", "pagamentos_venda", "produtos", "tipos_pagamento", "turnos",
               "movimentos_caixa", "comissoes_garotas", "garotas", "clientes", "operadores", "loja", "maquinas",
               "unidades", "subgrupos", "itens_venda_partes", "devolucoes")
    comandos = []
    for tabela in (*tabelas, "config"):
        for evento in ("INSERT", "UPDATE", "DELETE"):
            condicao = ""
            if tabela == "config":
                prefixo = "OLD" if evento == "DELETE" else "NEW"
                ignorados = ("sync_", "painel_", "central_", "telegram_", "backup_", "licenca_", "licenca_nuvem_",
                             "atualizacao_", "porteiro_", "cardapio_", "tentativas:")
                condicao = " WHEN " + " AND ".join(
                    f"substr({prefixo}.chave,1,{len(p)}) <> '{p}'" for p in ignorados)
            comandos.append(f"CREATE TRIGGER IF NOT EXISTS painel_revisao_{tabela}_{evento.lower()} "
                            f"AFTER {evento} ON {tabela}{condicao} BEGIN "
                            "UPDATE painel_revisao SET revisao = revisao + 1 WHERE id = 1; END")
    return comandos


TABELAS += _gatilhos_painel()

# As relações históricas não dependem da permanência do cadastro comercial.
_TABELAS_HISTORICAS = ("itens_venda", "itens_venda_partes", "itens_estoque", "movimentos_estoque")
TABELAS = [
    sql.replace("REFERENCES produtos(id)", "REFERENCES produtos_historico(id)")
    if any(sql.startswith(f"CREATE TABLE IF NOT EXISTS {t} (") for t in _TABELAS_HISTORICAS) else sql
    for sql in TABELAS
]
TABELAS += [
    f"CREATE TRIGGER IF NOT EXISTS produtos_historico_inserir AFTER INSERT ON produtos BEGIN {_SINCRONIZAR_HISTORICO} END",
    f"CREATE TRIGGER IF NOT EXISTS produtos_historico_atualizar AFTER UPDATE ON produtos BEGIN {_SINCRONIZAR_HISTORICO} END",
]


def _migracao_historico_produtos() -> list[str | tuple[str, str, str]]:
    comandos = [
        f"INSERT OR IGNORE INTO produtos_historico ({_COLUNAS_HISTORICO}) SELECT {_COLUNAS_HISTORICO} FROM produtos",
        "UPDATE produtos_historico SET custo_cent = ult_preco_cent",
        "CREATE TEMP TABLE _excluidos_v17 AS SELECT id FROM produtos "
        "WHERE instr(codigo, '~') > 0 AND substr(codigo, instr(codigo, '~') + 1) = CAST(id AS TEXT)",
        "CREATE TEMP TABLE _sequencias_v17 AS SELECT name, seq FROM sqlite_sequence",
        "CREATE TEMP TABLE _partes_v17 AS SELECT * FROM itens_venda_partes",
        "DROP TABLE itens_venda_partes",
    ]
    for tabela in ("itens_venda", "itens_estoque", "movimentos_estoque"):
        ddl = next(sql for sql in TABELAS if sql.startswith(f"CREATE TABLE IF NOT EXISTS {tabela} ("))
        nova = f"_{tabela}_v17"
        comandos += [
            ddl.replace(f"IF NOT EXISTS {tabela} (", f"{nova} (", 1),
            ("copiar_colunas", tabela, nova),
            f"DROP TABLE {tabela}",
            f"ALTER TABLE {nova} RENAME TO {tabela}",
        ]
    comandos += [
        next(sql for sql in TABELAS if sql.startswith("CREATE TABLE IF NOT EXISTS itens_venda_partes (")),
        ("copiar_colunas", "_partes_v17", "itens_venda_partes"),
        "DROP TABLE _partes_v17",
        "UPDATE sqlite_sequence SET seq = MAX(seq, COALESCE((SELECT seq FROM _sequencias_v17 s "
        "WHERE s.name = sqlite_sequence.name), seq))",
        "INSERT INTO sqlite_sequence(name, seq) SELECT s.name, s.seq FROM _sequencias_v17 s "
        "WHERE s.name IN ('itens_venda', 'itens_venda_partes', 'itens_estoque', 'movimentos_estoque') "
        "AND NOT EXISTS (SELECT 1 FROM sqlite_sequence atual WHERE atual.name = s.name)",
        "DROP TABLE _sequencias_v17",
        "UPDATE produtos_historico SET codigo = substr(codigo, 1, instr(codigo, '~') - 1), "
        "nome = CASE WHEN substr(nome, -length(' (excluído ' || id || ')')) = ' (excluído ' || id || ')' "
        "THEN substr(nome, 1, length(nome) - length(' (excluído ' || id || ')')) ELSE nome END, "
        "ativo = 0, excluido_em = datetime('now', 'localtime') WHERE id IN (SELECT id FROM _excluidos_v17)",
        "DELETE FROM composicoes WHERE produto_id IN (SELECT id FROM _excluidos_v17) "
        "OR insumo_id IN (SELECT id FROM _excluidos_v17)",
        "DELETE FROM produtos WHERE id IN (SELECT id FROM _excluidos_v17)",
        "DROP TABLE _excluidos_v17",
    ]
    comandos += [sql for sql in TABELAS if sql.startswith("CREATE INDEX") or sql.startswith("CREATE UNIQUE INDEX")]
    return comandos

def _migracao_fila_impressao_v29() -> list[str]:
    ddl = next(sql for sql in TABELAS if sql.startswith("CREATE TABLE IF NOT EXISTS fila_impressao ("))
    colunas = ("id, criado_em, destino, tipo, nome, dados, status, tentativas, proxima_tentativa, ultimo_erro, "
               "enviado_em, venda_id, setor_id")
    return [
        "CREATE TEMP TABLE _seq_fila_v29 AS SELECT seq FROM sqlite_sequence WHERE name = 'fila_impressao'",
        ddl.replace("IF NOT EXISTS fila_impressao (", "_fila_impressao_v29 (", 1),
        f"INSERT INTO _fila_impressao_v29 ({colunas}) SELECT {colunas} FROM fila_impressao",
        "DROP TABLE fila_impressao",
        "ALTER TABLE _fila_impressao_v29 RENAME TO fila_impressao",
        "INSERT INTO sqlite_sequence(name, seq) SELECT 'fila_impressao', 0 "
        "WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name = 'fila_impressao')",
        "UPDATE sqlite_sequence SET seq = MAX(seq, COALESCE((SELECT MAX(seq) FROM _seq_fila_v29), 0), "
        "COALESCE((SELECT MAX(id) FROM fila_impressao), 0)) WHERE name = 'fila_impressao'",
        "DROP TABLE _seq_fila_v29",
        next(sql for sql in TABELAS if "ix_fila_status" in sql),
    ]


# Índices que dependem de colunas criadas por migrações: rodam DEPOIS delas (ver BancoDados._criar_esquema),
# senão um banco antigo falharia ao criar o índice de uma coluna que ainda não existe.
INDICES_POS_MIGRACAO = [
    # Uma mesa OU uma comanda aberta por número: a comanda 2 e a mesa 2 podem existir ao mesmo tempo (v4).
    """CREATE UNIQUE INDEX IF NOT EXISTS ix_posicao_aberta ON vendas(comanda, posicao)
        WHERE modalidade = 'mesa' AND status IN ('aberta','conta_enviada')""",
    "CREATE INDEX IF NOT EXISTS ix_pagto_turno ON pagamentos_venda(turno_id)",     # v9
    """CREATE INDEX IF NOT EXISTS ix_movest_consumo
        ON movimentos_estoque(ref_tipo, criado_em, produto_id)
        WHERE ref_tipo = 'venda' AND tipo IN ('venda','estorno_venda')""",
]

# Lista positiva: campos livres, contatos, documentos e credenciais nunca viram
# retratos. As colunas omitidas podem disparar o evento, mas não são serializadas.
_AUDITORIA_CAMPOS = {
    "produtos": ("id codigo nome subgrupo_id unidade_id preco_cent ativo controla_estoque "
                 "estoque_minimo qt_atual qt_inicial ult_preco_cent promo_de promo_ate promo_preco_cent "
                 "sem_inicial sem_final sem_preco_cent hora_ini hora_fim hora_preco_cent "
                 "cobrar_servico venda aceita_decimal partes maior montagem composto comissao_pct "
                 "preco_gelada_cent atacado_qtd preco_atacado_cent atacado_gelada_qtd "
                 "preco_atacado_gelada_cent casco_produto_id promo_gelada_cent sem_gelada_cent "
                 "hora_gelada_cent bandeira2 preco_bandeira2_cent preco_gelada_bandeira2_cent").split(),
    "produtos_historico": "id qt_atual custo_cent ativo excluido_em".split(),
    "unidades": "id nome abreviatura".split(),
    "grupos": "id nome".split(),
    "subgrupos": "id nome grupo_id impressora_remota".split(),
    "aliquotas": "id aliquota formato".split(),
    "observacoes": "id codigo".split(),
    "composicoes": "id produto_id insumo_id quantidade".split(),
    "cargos": "id".split(),
    "operadores": ("id nivel cargo_id garcom entregador vendedor recebe_comissao comissao_pct ativo").split(),
    "fornecedores": "id ativo".split(),
    "bairros": "id taxa_cent".split(),
    "clientes": "id bairro_id limite_cent saldo_cent ativo".split(),
    "garotas": "id numero ativo".split(),
    "tipos_pagamento": ("id tipo ordem caixa emite_vale permite_troco na_gaveta saldo_inicial_cent "
                        "taxa_pct desc_cartao_pct acrescimo_cent ativo").split(),
    "planos_contas": "id codigo debito resultado ordem".split(),
    "subplanos": "id plano_id".split(),
    "acessos": "modulo nivel".split(),
    "vendas": ("id uuid cupom turno_id status subtotal_cent desconto_cent desconto_pct servico_cent "
               "taxa_cent acrescimo_cent total_cent pago_cent cancelada_por").split(),
    "itens_venda": ("id venda_id produto_id quantidade preco_unit_cent total_cent cancelado cancelado_em "
                   "temperatura preco_base_cent").split(),
    "lancamentos_estoque": ("id tipo tipo_perda data fornecedor_id valor_cent desconto_cent").split(),
    "itens_estoque": ("id lancamento_id produto_id quantidade preco_unit_cent desconto_cent valor_cent "
                      "qt_anterior diferenca aplicado").split(),
    "movimentos_estoque": "id produto_id tipo quantidade qt_apos ref_tipo ref_id criado_em operador_id".split(),
    "retornaveis_movimentos": (
        "id cliente_id produto_id tipo quantidade saldo_apos operador_id criado_em").split(),
    "devolucoes": ("id uuid venda_id venda_uuid cupom_original turno_id criado_em operador_id autorizado_por "
                   "completa troca itens_bruto_cent desconto_rateado_cent servico_rateado_cent extras_cent valor_cent "
                   "reembolso_modo tipo_pagamento_id movimento_caixa_id caderneta_id cliente_id").split(),
    "devolucoes_itens": ("id devolucao_id item_id produto_id quantidade bruto_cent desconto_cent servico_cent "
                         "valor_cent retorna_estoque").split(),
}
_AUDITORIA_OMITIDOS = {
    "produtos": ("atalho cbarra usa_observacao texto_sugestao para_ser_montado manual compoe "
                 "validade_dias balanca automatico ncm desc_aliq_icms situacao_tributaria aliquota_ipi reducao_base").split(),
    "subgrupos": ["figura"],
    "aliquotas": ["descricao"],
    "observacoes": ["texto"],
    "cargos": ["nome"],
    "operadores": ["nome", "senha"],
    "fornecedores": ("nome contato ddd telefone celular cnpj ie endereco complemento bairro cidade uf cep email obs").split(),
    "bairros": ["nome"],
    "clientes": ("numero_consulta nome endereco complemento cep codigo cidade telefone rg cpf email obs").split(),
    "garotas": ["nome", "observacao"],
    "tipos_pagamento": "vias tipo_tef aciona_tef cheque_tef mais_info".split(),
    "planos_contas": ["nome"],
    "subplanos": ["nome"],
    "retornaveis_movimentos": ["motivo"],
    "devolucoes": ["motivo", "referencia_externa"],
}


def _gatilhos_auditoria() -> list[str]:
    comandos = []
    for tabela, campos in _AUDITORIA_CAMPOS.items():
        chave = "modulo" if tabela == "acessos" else "uuid" if tabela in ("vendas", "devolucoes") else "id"
        def retrato(prefixo):
            pares = ", ".join(f"'{c}', {prefixo}.{c}" for c in campos)
            return f"auditoria_json({pares})"

        def mudou(colunas):
            return " OR ".join(f"OLD.{c} IS NOT NEW.{c}" for c in colunas)

        alterados = mudou(campos + _AUDITORIA_OMITIDOS.get(tabela, []))
        acao = "'alteracao'"
        if tabela == "produtos":
            precos = [c for c in campos if "preco" in c]
            acao = (f"CASE WHEN {mudou(precos)} THEN 'preco_alterado' "
                    "WHEN OLD.qt_atual IS NOT NEW.qt_atual THEN 'estoque_alterado' ELSE 'alteracao' END")
        elif tabela == "produtos_historico":
            acao = "'estoque_alterado'"
        elif tabela in ("operadores", "acessos"):
            permissoes = ["nivel", "ativo"] if tabela == "operadores" else ["nivel"]
            acao = f"CASE WHEN {mudou(permissoes)} THEN 'permissao_alterada' ELSE 'alteracao' END"
            if tabela == "operadores":
                acao = (f"CASE WHEN {mudou(permissoes)} THEN 'permissao_alterada' "
                        "WHEN OLD.senha IS NOT NEW.senha THEN 'credencial_alterada' ELSE 'alteracao' END")
        elif tabela == "vendas":
            acao = ("CASE WHEN OLD.status IS NOT NEW.status AND NEW.status = 'cancelada' "
                    "THEN 'venda_cancelada' WHEN OLD.desconto_cent IS NOT NEW.desconto_cent "
                    "OR OLD.desconto_pct IS NOT NEW.desconto_pct THEN 'desconto_alterado' ELSE 'alteracao' END")
        elif tabela == "itens_venda":
            acao = ("CASE WHEN OLD.cancelado IS NOT NEW.cancelado AND NEW.cancelado = 1 "
                    "THEN 'item_cancelado' WHEN OLD.preco_unit_cent IS NOT NEW.preco_unit_cent "
                    "THEN 'preco_alterado' ELSE 'alteracao' END")
        for operacao, prefixo, antes, depois, evento in (
            ("INSERT", "NEW", "NULL", retrato("NEW"), "'cadastro'"),
            ("UPDATE", "NEW", retrato("OLD"), retrato("NEW"), acao),
            ("DELETE", "OLD", retrato("OLD"), "NULL", "'exclusao'"),
        ):
            if tabela == "movimentos_estoque":
                evento = (f"CASE WHEN {prefixo}.tipo IN ('quebra','oxidacao','devolucao') "
                          "THEN 'perda_registrada' ELSE 'estoque_movimentado' END")
            elif tabela in ("devolucoes", "devolucoes_itens") and operacao == "INSERT":
                evento = "'devolucao_registrada'" if tabela == "devolucoes" else "'devolucao_item'"
            elif tabela == "retornaveis_movimentos":
                evento = (f"CASE WHEN {prefixo}.tipo = 'emprestimo' "
                          "THEN 'retornavel_emprestado' ELSE 'retornavel_devolvido' END")
            condicao = "auditoria_ativa() = 1"
            if operacao == "UPDATE":
                condicao += f" AND ({alterados})"
            if tabela == "produtos_historico":
                # O espelho de um produto vivo não pode duplicar seu evento.
                if operacao != "UPDATE":
                    continue
                condicao += (f" AND NOT EXISTS (SELECT 1 FROM produtos WHERE id = {prefixo}.id)"
                             " AND OLD.qt_atual IS NOT NEW.qt_atual")
            ator = (f"COALESCE(auditoria_operador(), {prefixo}.operador_id)"
                    if tabela == "movimentos_estoque" else "auditoria_operador()")
            if tabela == "retornaveis_movimentos":
                ator = f"{prefixo}.operador_id"
            comandos.append(
                f"CREATE TRIGGER IF NOT EXISTS auditoria_{tabela}_{operacao.lower()} "
                f"AFTER {operacao} ON {tabela} WHEN {condicao} BEGIN "
                "INSERT INTO auditoria_eventos(quando, operador_id, origem, entidade, entidade_id, acao, antes, depois) "
                f"VALUES (auditoria_agora(), {ator}, "
                f"CASE WHEN {ator} IS NULL THEN 'sistema' ELSE 'operador' END, "
                f"'{tabela}', CAST({prefixo}.{chave} AS TEXT), {evento}, {antes}, {depois}); END")
    return comandos


AUDITORIA = [
    """CREATE TABLE IF NOT EXISTS auditoria_eventos (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        quando TEXT NOT NULL,
        operador_id INTEGER,
        origem TEXT NOT NULL CHECK (origem IN ('sistema', 'operador')),
        entidade TEXT NOT NULL,
        entidade_id TEXT NOT NULL,
        acao TEXT NOT NULL,
        antes TEXT,
        depois TEXT
    )""",
    "CREATE INDEX IF NOT EXISTS ix_auditoria_quando ON auditoria_eventos(quando, id)",
    "CREATE INDEX IF NOT EXISTS ix_auditoria_acao_quando ON auditoria_eventos(acao, quando, id)",
] + _gatilhos_auditoria()


# Migrações por versão de destino, aplicadas em ordem quando o banco está atrasado
# (ver BancoDados._migrar). Bancos novos já nascem na VERSAO_ESQUEMA e não as executam. Cada passo é um
# comando SQL ou ("coluna", tabela, nome, definição), que só adiciona a coluna se ela ainda não existir.
# ("copiar_colunas", origem, destino) copia pelos nomes reais, preservando os defaults de campos novos.
MIGRACOES = {
    # v65: o totem guarda se a comanda saiu na impressora da cozinha. NULL = pedido antigo ou Pix ainda aberto.
    65: [("coluna", "totem_pedidos", "impresso", "INTEGER")],
    # v64: pedidos do totem e do atendente. A tabela nasce em TABELAS (CREATE IF NOT EXISTS); banco antigo só avança a versão.
    64: [],
    # v61: venda lançada depois, de um caderno anterior ao sistema (origem = 'caderno'): sem turno, sem cupom, sem baixa
    # de estoque e sem NFC-e; entra nos relatórios pelo dia em que aconteceu.
    # v63: protocolo de autorização da NFC-e, que sai impresso no cupom fiscal.
    63: [("coluna", "nfce_notas", "protocolo", "TEXT")],
    # v62: CPF do consumidor pedido na hora de fechar a venda; a fila da NFC-e copia para a nota.
    62: [("coluna", "vendas", "cpf_nota", "TEXT")],
    61: [("coluna", "vendas", "origem", "TEXT")],
    # v60: tamanho do cupom na térmica: largura do papel (58/80 mm; 0 = ainda não escolhido) e letra normal ou pequena.
    60: [("coluna", "maquinas", "impressora_papel_mm", "INTEGER NOT NULL DEFAULT 0"),
         ("coluna", "maquinas", "impressora_letra", "TEXT NOT NULL DEFAULT 'normal'")],
    # v59: bandeira 2 (preço da noite que o dono liga pelo painel): o produto entra ou não e pode ter preço próprio.
    59: [("coluna", "produtos", "bandeira2", "INTEGER NOT NULL DEFAULT 1"),
         ("coluna", "produtos", "preco_bandeira2_cent", "INTEGER NOT NULL DEFAULT 0"),
         ("coluna", "produtos", "preco_gelada_bandeira2_cent", "INTEGER NOT NULL DEFAULT 0")],
    58: [],  # tabelas aditivas do hotel (hotel_tipos, hotel_uhs, hotel_periodos, hotel_hospedes, hotel_estadias e acompanhantes)
    57: [],  # tabelas aditivas seguranca_dono, vendas_apagadas e vendas_apagar_recusadas (apagar vendas de teste com a senha de segurança)
    56: [],  # tabela aditiva nfce_xmls_enviados (cópia dos XMLs da NFC-e na nuvem)
    # v55: NFC-e em contingência off-line (impressa antes de autorizar) e números inutilizados na SEFAZ.
    55: [("coluna", "nfce_notas", "contingencia_em", "TEXT"),
         ("coluna", "nfce_notas", "inutilizada_em", "TEXT")],
    # v54: drinks da garota descontados no acerto (a tabela consumos_garotas nasce em TABELAS).
    54: [("coluna", "acertos_garotas", "consumo_cent", "INTEGER NOT NULL DEFAULT 0")],
    # v52: NFC-e (Will Fiscal). Dados fiscais do produto e da forma de pagamento; a tabela nfce_notas nasce em TABELAS.
    53: [],  # tabela aditiva pix_cobrancas (Pix integrado)
    52: [
        ("coluna", "produtos", "cfop", "TEXT"),
        ("coluna", "produtos", "cest", "TEXT"),
        ("coluna", "produtos", "origem_mercadoria", "TEXT"),
        ("coluna", "produtos", "ibscbs_cst", "TEXT"),
        ("coluna", "produtos", "ibscbs_class", "TEXT"),
        ("coluna", "tipos_pagamento", "forma_fiscal", "TEXT"),
    ],
    51: [],  # tabela aditiva dos comandos da retaguarda na nuvem
    50: [],  # tabela aditiva das notas de compra enviadas pelo painel do dono
    49: [],  # tabela aditiva de deduplicação e confirmação dos pedidos de mesa
    48: [("coluna", "itens_venda", "opcoes_json", "TEXT NOT NULL DEFAULT '[]'"),
         ("coluna", "itens_venda", "adicionais_cent", "INTEGER NOT NULL DEFAULT 0 CHECK (adicionais_cent >= 0)")],
    # v47: vários caixas na mesma loja (src/database/rede.py). Cada caixa imprime só o que ele mesmo mandou para a
    # fila; o que já estava na fila fica com o caixa que existia até aqui.
    47: [
        ("coluna", "fila_impressao", "terminal", "INTEGER NOT NULL DEFAULT 1"),
        "UPDATE fila_impressao SET terminal = COALESCE((SELECT CAST(valor AS INTEGER) FROM config "
        "WHERE chave = 'terminal' AND CAST(valor AS INTEGER) >= 1), 1)",
    ],
    # v46: o vínculo NF-e (código do fornecedor + fator de unidade) nasce em TABELAS.
    46: [],
    # v45: custo médio do produto. O último preço de compra continua em ult_preco_cent.
    # Bancos antigos passam a usar esse último preço como média inicial.
    45: [
        ("coluna", "produtos", "custo_medio_cent", "INTEGER NOT NULL DEFAULT 0"),
        "UPDATE produtos SET custo_medio_cent = ult_preco_cent WHERE custo_medio_cent = 0 AND ult_preco_cent > 0",
    ],
    # v44: pedido online. A forma escolhida no celular, o id na nuvem e o aviso que ainda falta
    # confirmar (saiu, entregue, cancelado). Vendas antigas nascem com o aviso já confirmado.
    44: [
        ("coluna", "vendas", "forma_online", "TEXT"),
        ("coluna", "vendas", "pedido_online_id", "INTEGER"),
        ("coluna", "vendas", "pedido_online_aviso", "TEXT"),
        ("coluna", "vendas", "pedido_online_aviso_ok", "INTEGER NOT NULL DEFAULT 1"),
    ],
    # v43: o show da casa é o código 33. Com o campo vazio o caixa usava o QUARTO automático e o 33 lançado na conta
    # não ia para a garota nem contava o quarto. Sem produto 33 ativo, continua valendo o QUARTO automático.
    43: [
        "UPDATE config SET valor = '33' WHERE chave = 'quartos_codigo_show' AND TRIM(COALESCE(valor, '')) = ''",
    ],
    # v42: a garota marcada na conta do cliente (número dela digitado, sem valor) e o quarto pedido; os shows lançados
    # na conta (produto do show, ex.: código 33) vão para ela ao pagar.
    42: [
        ("coluna", "vendas", "garota_quarto", "INTEGER"),
        ("coluna", "vendas", "quarto_pedido", "INTEGER"),
    ],
    # v41: quarto pela comanda do cliente (tabela quartos_vendas nasce em TABELAS). Vendas antigas não viram quarto.
    41: [
        ("coluna", "itens_venda", "garota_quarto", "INTEGER"),
        ("coluna", "itens_venda", "quarto_pedido", "INTEGER"),
    ],
    # v40: cascos que o cliente identificado levou sem trazer (anotados como empréstimo no fechamento); vendas antigas
    # ficam com 0: troca ou casco não cobrado do passado não prova empréstimo.
    40: [
        ("coluna", "itens_venda", "cascos_emprestados", "INTEGER NOT NULL DEFAULT 0"),
    ],
    # v39: prazo de entrega do fornecedor (dias) para a reposição pelo giro; 0 = não informado.
    39: [
        ("coluna", "fornecedores", "prazo_entrega_dias", "INTEGER NOT NULL DEFAULT 0"),
    ],
    # v38: promoção também no preço da gelada (mesmas janelas da natural); 0 = sem promoção da gelada.
    38: [
        ("coluna", "produtos", "promo_gelada_cent", "INTEGER NOT NULL DEFAULT 0"),
        ("coluna", "produtos", "sem_gelada_cent", "INTEGER NOT NULL DEFAULT 0"),
        ("coluna", "produtos", "hora_gelada_cent", "INTEGER NOT NULL DEFAULT 0"),
    ],
    37: [],  # tabela aditiva produto_fotos (nasce em TABELAS); nenhum produto antigo ganha foto
    36: [],  # tabela aditiva shows_quartos; sem gerar pagamentos retroativos
    35: [
        ("coluna", "quartos_uso", "comanda_cliente", "TEXT"),
        ("coluna", "quartos_uso", "codigo_profissional", "TEXT"),
        "CREATE INDEX IF NOT EXISTS ix_quartos_cliente ON quartos_uso(comanda_cliente, inicio)",
        "CREATE INDEX IF NOT EXISTS ix_quartos_profissional ON quartos_uso(codigo_profissional, inicio)",
    ],
    # v33: confirmações de devoluções separadas do ledger imutável e custo congelado no fechamento.
    # Tabelas aditivas em TABELAS; não inventar custo histórico para vendas de versões anteriores.
    33: [],
    # v32: cardápio digital. O produto nasce visível (1); o dono desmarca no cadastro. A chave cardapio_digital
    # nasce em CONFIG_PADRAO na abertura seguinte.
    32: [
        ("coluna", "produtos", "mostrar_no_cardapio", "INTEGER NOT NULL DEFAULT 1"),
    ],
    # v31: controle de quartos (usar_quartos). A tabela quartos_uso nasce em TABELAS (IF NOT EXISTS); as chaves
    # quartos_* nascem em CONFIG_PADRAO e o módulo util_quartos em ACESSOS, na abertura seguinte. Nada a migrar.
    31: [],
    # O nome da garota digitado no acerto (o número da comanda pode ser de outra garota em outra noite: o cadastro não muda).
    30: [
        ("coluna", "acertos_garotas", "nome", "TEXT"),
    ],
    # Fila de impressão: 'enviando' gravado antes do envio e 'incerto' após interrupção (conferir o papel; sem
    # reenvio cego). O SQLite não altera CHECK: a tabela é refeita com os mesmos dados, ids e sequência.
    29: _migracao_fila_impressao_v29(),
    # Devoluções imutáveis de venda fechada; nenhuma venda antiga ganha devolução retroativa.
    28: DEVOLUCOES_DDL,
    # Quantidades explicitamente vinculadas aos pagamentos; sem inferência retroativa.
    27: PAGAMENTOS_ITENS_DDL,
    # Somente registros explícitos; cascos/trocas antigos não comprovam empréstimos.
    26: RETORNAVEIS_DDL,
    # v25: tabelas de histórico de importação NF-e criadas por TABELAS.
    25: [],
    # Sem preenchimento retroativo: o cadastro atual não prova a regra de uma venda antiga.
    24: [
        ("coluna", "itens_venda", "regra_preco_json", "TEXT"),
    ],
    23: [
        ("coluna", "movimentos_estoque", "operador_id", "INTEGER REFERENCES operadores(id)"),
        ("coluna", "movimentos_estoque", "observacao", "TEXT"),
        ("coluna", "lancamentos_estoque", "tipo_perda",
         "TEXT CHECK (tipo_perda IS NULL OR tipo_perda IN ('quebra','oxidacao','devolucao'))"),
    ],
    # v2: adiciona campos da impressora térmica e remove o CHECK de modo_impressao.
    # Recria a tabela maquinas preservando os dados existentes.
    2: [
        "ALTER TABLE maquinas RENAME TO _maquinas_old",
        MAQUINAS_DDL,
        "INSERT INTO maquinas (id, terminal, nome_computador, descricao, modo_impressao,"
        " colunas_fita, impressora_remota_pasta, balanca, balanca_porta, gaveta, leitor_optico)"
        " SELECT id, terminal, nome_computador, descricao, modo_impressao, colunas_fita,"
        " impressora_remota_pasta, balanca, balanca_porta, gaveta, leitor_optico FROM _maquinas_old",
        "DROP TABLE _maquinas_old",
    ],
    # v3: marca quais formas de pagamento ficam fisicamente na gaveta (o valor esperado do turno passa a
    # contar só elas). Mantém o comportamento antigo (tudo conta) para formas personalizadas e tira da
    # gaveta as eletrônicas: cartão, Pix, transferência e as que acionam TEF.
    3: [
        ("coluna", "tipos_pagamento", "na_gaveta", "INTEGER NOT NULL DEFAULT 1"),
        "UPDATE tipos_pagamento SET na_gaveta = 0 WHERE aciona_tef = 1 OR tipo_tef > 0"
        " OR lower(tipo) LIKE '%cart_o%' OR lower(tipo) LIKE '%pix%' OR lower(tipo) LIKE '%transfer%'",
    ],
    # v4: comandas. Uma comanda é uma venda de modalidade 'mesa' com comanda = 1 (aparece junto das mesas,
    # com serviço, pré-conta e transferência iguais). O índice antigo, único só por posicao, impedia a comanda
    # 2 de coexistir com a mesa 2; o novo (comanda, posicao) é criado em INDICES_POS_MIGRACAO.
    4: [
        ("coluna", "vendas", "comanda", "INTEGER NOT NULL DEFAULT 0"),
        "DROP INDEX IF EXISTS ix_mesa_aberta",
    ],
    # v5: logotipo da loja no cupom térmico. A tabela fila_impressao é criada por TABELAS (IF NOT EXISTS).
    5: [
        ("coluna", "maquinas", "impressora_termica_logotipo", "INTEGER NOT NULL DEFAULT 0"),
    ],
    # v6: comanda por número (até 10 mil). Quem nunca mexeu no limite (ainda 200, o antigo padrão) passa a 10000;
    # a chave posicao_padrao nasce em CONFIG_PADRAO, na abertura seguinte.
    6: [
        "UPDATE config SET valor = '10000' WHERE chave = 'num_comandas' AND valor = '200'",
    ],
    # v7: as tabelas garotas e comissoes_garotas nascem em TABELAS (IF NOT EXISTS); as chaves novas de configuração
    # (codigo_comissao, exigir_senha_comissao) nascem em CONFIG_PADRAO. Nada a migrar.
    7: [],
    # v8: a comissão paga guarda o turno em que foi paga (pago_turno_id). Os bancos que já estavam na v7 criaram a tabela sem essa
    # coluna, então ela é acrescentada; as pagas antigas recebem o turno da sangria do pagamento, quando houve.
    8: [
        ("coluna", "comissoes_garotas", "pago_turno_id", "INTEGER REFERENCES turnos(id)"),
        "UPDATE comissoes_garotas SET pago_turno_id = (SELECT m.turno_id FROM movimentos_caixa m "
        "WHERE m.id = comissoes_garotas.movimento_id) WHERE status = 'paga' AND pago_turno_id IS NULL AND movimento_id IS NOT NULL",
    ],
    # v9: cada pagamento guarda o turno em que foi recebido. Os antigos herdam o turno da venda (o de fechamento ou
    # cancelamento), que era onde já contavam; o de uma mesa ainda aberta fica NULL e continua contando onde ela fechar.
    9: [
        ("coluna", "pagamentos_venda", "turno_id", "INTEGER REFERENCES turnos(id)"),
        "UPDATE pagamentos_venda SET turno_id = (SELECT v.turno_id FROM vendas v WHERE v.id = pagamentos_venda.venda_id)"
        " WHERE turno_id IS NULL",
    ],
    # v10: some a tabela `mesas` do protótipo Flet (apagado). As mesas e comandas são vendas de modalidade 'mesa'.
    10: [
        "DROP TABLE IF EXISTS mesas",
    ],
    # v11: Telegram do dono. As tabelas telegram_chats e telegram_fila nascem em TABELAS (IF NOT EXISTS); as chaves novas de
    # configuração (telegram_*) nascem em CONFIG_PADRAO e o módulo cfg_telegram em ACESSOS, na abertura seguinte. Nada a migrar.
    11: [],
    # v12: acerto da garota com shows. A tabela acertos_garotas nasce em TABELAS (IF NOT EXISTS); as chaves novas de
    # configuração (show_valores, comissao_pede_shows) nascem em CONFIG_PADRAO. Nada a migrar.
    12: [],
    # v13: parte do acerto da garota paga por Pix (a tabela acertos_garotas pode ter nascido na v12 sem a coluna).
    13: [
        ("coluna", "acertos_garotas", "pix_cent", "INTEGER NOT NULL DEFAULT 0"),
    ],
    # v14: acréscimo por forma de pagamento (taxa do cartão de crédito, R$ 5,00 por venda). A forma guarda o valor do
    # acréscimo e a venda guarda o que foi cobrado. As formas de crédito que já existem passam a cobrar R$ 5,00.
    14: [
        ("coluna", "tipos_pagamento", "acrescimo_cent", "INTEGER NOT NULL DEFAULT 0"),
        ("coluna", "vendas", "acrescimo_cent", "INTEGER NOT NULL DEFAULT 0"),
        "UPDATE tipos_pagamento SET acrescimo_cent = 500 WHERE acrescimo_cent = 0"
        " AND (lower(tipo) LIKE '%cart_o%cr_dito%' OR lower(tipo) IN ('crédito', 'credito'))",
    ],
    # v15: nome da comanda ou mesa ("Carlos", "Aniversário"), mostrado no cartão do painel e no título da venda.
    15: [
        ("coluna", "vendas", "apelido", "TEXT"),
    ],
    # v16: vale da garota, descontado da parte do acerto paga por Pix (o dinheiro do vale já saiu antes).
    16: [
        ("coluna", "acertos_garotas", "vale_cent", "INTEGER NOT NULL DEFAULT 0"),
    ],
    17: _migracao_historico_produtos(),
    18: AUDITORIA,
    # v19: módulo de operação Cozinha/Bar (usar_cozinha_bar). A tabela setores_impressao nasce em TABELAS
    # (IF NOT EXISTS); aqui só as colunas aditivas em tabelas que já existiam.
    19: [
        ("coluna", "subgrupos", "setor_impressao_id", "INTEGER REFERENCES setores_impressao(id)"),
        ("coluna", "itens_venda", "status_preparo", "TEXT NOT NULL DEFAULT 'pendente'"),
        ("coluna", "itens_venda", "preparo_atualizado_em", "TEXT"),
        ("coluna", "itens_venda", "preparo_operador_id", "INTEGER REFERENCES operadores(id)"),
        ("coluna", "fila_impressao", "setor_id", "INTEGER REFERENCES setores_impressao(id)"),
    ],
    # v20: módulo de operação Rodízio (usar_rodizio). Cobrança fixa por pessoa, por mesa/comanda;
    # produtos de subgrupo "incluso no rodízio" não entram na conta por item nessas vendas.
    20: [
        ("coluna", "subgrupos", "rodizio_incluso", "INTEGER NOT NULL DEFAULT 0"),
        ("coluna", "vendas", "rodizio", "INTEGER NOT NULL DEFAULT 0"),
        ("coluna", "vendas", "rodizio_total_cent", "INTEGER NOT NULL DEFAULT 0"),
    ],
    # v21: módulo de operação Pré-pago (usar_prepago). A comanda que recebe recarga vira pré-paga (só consome até o crédito);
    # o pagamento da recarga é marcado para a sobra poder voltar ao cliente na saída.
    21: [
        ("coluna", "vendas", "prepago", "INTEGER NOT NULL DEFAULT 0"),
        ("coluna", "pagamentos_venda", "recarga", "INTEGER NOT NULL DEFAULT 0"),
    ],
    22: [
        ("coluna", "produtos", "preco_gelada_cent", "INTEGER NOT NULL DEFAULT 0"),
        ("coluna", "produtos", "atacado_qtd", "REAL NOT NULL DEFAULT 0"),
        ("coluna", "produtos", "preco_atacado_cent", "INTEGER NOT NULL DEFAULT 0"),
        ("coluna", "produtos", "atacado_gelada_qtd", "REAL NOT NULL DEFAULT 0"),
        ("coluna", "produtos", "preco_atacado_gelada_cent", "INTEGER NOT NULL DEFAULT 0"),
        ("coluna", "produtos", "casco_produto_id", "INTEGER REFERENCES produtos(id)"),
        ("coluna", "itens_venda", "preco_base_cent", "INTEGER"),
        ("coluna", "itens_venda", "temperatura", "TEXT NOT NULL DEFAULT 'natural'"),
        "INSERT OR IGNORE INTO config(chave, valor) SELECT 'agrupar_itens_balcao', 'S' "
        "WHERE EXISTS (SELECT 1 FROM config WHERE chave = 'perfil_operacao' AND valor = 'adega')",
        *[f"DROP TRIGGER IF EXISTS auditoria_{tabela}_{operacao}"
          for tabela in ("produtos", "itens_venda") for operacao in ("insert", "update", "delete")],
    ],
    # v34: fila local de erros do caixa. A tabela também nasce em TABELAS; aqui cobre o banco que já existia.
    34: [
        """CREATE TABLE IF NOT EXISTS erros_caixa (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            criado_em TEXT NOT NULL,
            atualizado_em TEXT NOT NULL,
            nivel TEXT NOT NULL,
            modulo TEXT NOT NULL,
            mensagem TEXT NOT NULL,
            traceback TEXT NOT NULL,
            contexto TEXT NOT NULL,
            assinatura TEXT NOT NULL UNIQUE,
            vezes INTEGER NOT NULL DEFAULT 1,
            enviado INTEGER NOT NULL DEFAULT 0
        )""",
        "CREATE INDEX IF NOT EXISTS ix_erros_caixa_enviado ON erros_caixa(enviado, id)",
    ],
}
