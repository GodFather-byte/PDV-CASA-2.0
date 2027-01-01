"""Configurações (manual ADM seção 8): dados da loja, parâmetros operacionais e máquinas.

As listas `CAMPOS_*` descrevem os formulários; a interface os desenha sem código extra."""
from __future__ import annotations

import re

from src.core import formatacao as fmt
from src.core.erros import ErroNegocio, ErroValidacao
from src.core.visual_da_casa import OPCOES as CORES_DA_CASA
from src.database.sementes import CONFIG_PADRAO

# (chave, rótulo, tipo[texto|int|decimal|sn|escolha], seção, opções)
CAMPOS_LOJA = [
    ("razao_social", "Razão social", "texto"), ("nome_fantasia", "Nome fantasia", "texto"),
    ("slogan", "Slogan (impresso no cupom)", "texto"), ("cnpj", "CNPJ", "texto"), ("ie", "Inscrição estadual", "texto"),
    ("endereco", "Endereço", "texto"), ("complemento", "Complemento", "texto"), ("bairro", "Bairro", "texto"),
    ("cidade", "Cidade", "texto"), ("uf", "UF", "texto"), ("cep", "CEP", "texto"),
    ("telefone", "Telefone", "texto"), ("email", "E-mail", "texto"),
    ("logotipo", "Logotipo (PNG/JPG/JPEG/BMP, até 5 MiB)", "texto"),
]

CAMPOS_MAQUINA = [
    ("terminal", "Nº do terminal", "int"), ("nome_computador", "Nome do computador", "texto"),
    ("descricao", "Descrição", "texto"),
    ("modo_impressao", "Impressão de cupons e relatórios", "escolha",
     [("tela", "Mostrar na tela"), ("termica", "Impressora térmica (ESC/POS)"),
      ("windows", "Impressora padrão do Windows"), ("arquivo", "Salvar em arquivo")]),
    ("impressora_papel_mm", "Largura do papel da térmica", "escolha",
     [("0", "Não escolhida (usa as colunas abaixo)"), ("58", "58 mm (bobina pequena)"), ("80", "80 mm (bobina grande)")]),
    ("impressora_letra", "Tamanho da letra no cupom", "escolha",
     [("normal", "Normal"), ("pequena", "Pequena (cabe mais por linha, cupom mais curto)")]),
    ("colunas_fita", "Colunas da fita (58mm = 32, 80mm = 48; com papel escolhido é ajustado sozinho)", "int"),
    ("impressora_termica_conexao", "Impressora térmica: conexão", "escolha",
     [("rede", "Rede (TCP/IP, porta 9100)"), ("serial", "Serial (COM)"),
      ("spooler", "Impressora do Windows (USB ou instalada)"), ("arquivo", "Arquivo/dispositivo"), ("nenhuma", "Nenhuma")]),
    ("impressora_termica_endereco", "Impressora térmica: endereço (IP:porta, COM1 ou COM1:19200, nome no Windows ou caminho)", "texto"),
    ("impressora_termica_codepage", "Impressora térmica: página de código", "escolha",
     [("cp850", "CP850 (padrão, português)"), ("cp860", "CP860 (português)"),
      ("cp1252", "Windows-1252"), ("cp437", "CP437"), ("ascii", "ASCII (sem acentos)")]),
    ("impressora_termica_cortar", "Impressora térmica: cortar o papel", "sn"),
    ("impressora_termica_gaveta", "Gaveta ligada à impressora térmica", "sn"),
    ("impressora_termica_pino", "Pino da gaveta (0 ou 1)", "int"),
    ("impressora_termica_logotipo", "Imprimir o logotipo da loja no cupom (Configurações > Loja)", "sn"),
    ("impressora_remota_conexao", "Impressora remota (cozinha/bar): conexão", "escolha",
     [("pasta", "Pasta de arquivos"), ("rede", "Rede (TCP/IP)"),
      ("spooler", "Impressora do Windows (USB ou instalada)"), ("nenhuma", "Nenhuma")]),
    ("impressora_remota_pasta", "Impressora remota: pasta dos pedidos", "texto"),
    ("impressora_remota_endereco", "Impressora remota: endereço de rede (IP:porta) ou nome da impressora do Windows", "texto"),
    ("balanca", "Balança", "escolha", [("Nenhuma", "Nenhuma"), ("Toledo", "Toledo (Prix 3 Fit, Prix 3 Plus)"), ("Filizola", "Filizola")]),
    ("balanca_porta", "Porta da balança (ex.: COM1)", "texto"),
    ("gaveta", "Gaveta de dinheiro instalada", "sn"), ("leitor_optico", "Leitor óptico de código de barras", "sn"),
]

CAMPOS_CONFIG = [
    ("permitir_venda_sem_estoque", "Permitir vender sem saldo (registra estoque negativo para conferência)", "sn", "Estoque"),
    ("tema_visual", "Aparência do programa", "escolha", "Aparência",
     [("escuro", "Modo escuro (fundo escuro, o padrão)"), ("claro", "Modo claro (fundo claro)")]),
    ("cor_da_casa", "Cor dos botões e do total (a loja com marca exclusiva usa as cores da marca)", "escolha", "Aparência",
     CORES_DA_CASA),
    ("caixa_tela_cheia", "Abrir o caixa em tela cheia (Ctrl+F alterna)", "sn", "Aparência"),
    ("pagamento_direto", "Recebimento direto: Enter vai ao valor já preenchido (na forma que começa marcada) e, com a "
     "conta paga, a venda fecha sozinha; a letra troca a forma (D débito, C crédito, P Pix)", "sn", "Caixa"),
    ("mais_vendidos_caixa", "Botões dos produtos mais vendidos ao lado da venda (para quem usa o mouse)", "sn", "Caixa"),
    ("forma_inicial_venda", "Forma de pagamento que começa marcada a cada venda (quem recebe no Enter sem escolher lança "
     "nela)", "escolha", "Caixa",
     [("dinheiro", "Dinheiro"),
      ("primeira", "A primeira da lista (campo Ordem em Tipos de Pagamento)"),
      ("escolher", "Nenhuma: o operador escolhe a forma em toda venda")]),
    ("mensagem_rodape", "Mensagem de rodape do cupom", "texto", "Impressao"),
    ("papel_economico", "Cupom e fechamento compactos: sem molduras nem linhas em branco (mesmo conteúdo, menos papel)", "sn",
     "Impressao"),
    ("papel_linhas_juntas", "Linhas mais juntas na impressora térmica (economiza cerca de 13% de papel)", "sn", "Impressao"),
    ("caixa_papel_de_parede", "Logotipo da casa como papel de parede do caixa (marca d'água discreta)", "sn", "Aparência"),
    ("tela_cliente", "Tela do cliente: usar o segundo monitor ou a TV ligada neste computador para mostrar a venda a quem "
     "compra", "sn", "Tela do cliente"),
    ("tela_cliente_itens", "Tela do cliente: o que aparece durante a venda", "escolha", "Tela do cliente",
     [("balcao", "Os itens no balcão; na mesa e na comanda, só o total"),
      ("sempre", "Os itens sempre, também na mesa e na comanda"), ("nunca", "Só o total")]),
    ("tela_cliente_vitrine", "Tela do cliente: o que passa com o caixa parado", "escolha", "Tela do cliente",
     [("auto", "Automático: promoções e mais vendidos (na boate e no hotel, só promoções)"),
      ("produtos", "Promoções e mais vendidos"), ("promocoes", "Só promoções"), ("logo", "Só a logo e a frase")]),
    ("tela_cliente_mensagem", "Tela do cliente: frase embaixo da logo", "texto", "Tela do cliente"),
    ("tela_cliente_link", "Tela do cliente: endereço que vira QR (Instagram, avaliação no Google, WhatsApp)", "texto",
     "Tela do cliente"),
    ("tela_cliente_link_texto", "Tela do cliente: o que escrever ao lado do QR", "texto", "Tela do cliente"),
    ("posicao_padrao", "Número digitado sem letra no caixa é", "escolha", "Mesas e serviço",
     [("comanda", "Comanda (a mesa é M + número, ex.: M5)"), ("mesa", "Mesa (a comanda é C + número, ex.: C2)")]),
    ("num_mesas", "Número de mesas / posições de consumo", "int", "Mesas e serviço"),
    ("num_comandas", "Número de comandas (0 = não usar comandas)", "int", "Mesas e serviço"),
    ("cobra_servico_mesa", "Cobrar serviço nas mesas", "sn", "Mesas e serviço"),
    ("cobra_servico_comanda", "Cobrar serviço nas comandas", "sn", "Mesas e serviço"),
    ("servico_pct", "Percentual de serviço (%)", "decimal", "Mesas e serviço"),
    ("bandeira2_ativa", "Bandeira 2 ligada: vale o preço da noite nos produtos que entram nela (e as promoções deles "
     "ficam suspensas). Liga e desliga também pelo painel do dono", "sn", "Caixa"),
    ("bandeira2_pct", "Bandeira 2: acréscimo padrão em % (produto sem preço próprio na bandeira 2)", "decimal", "Caixa"),
    ("controle_garcom", "Exigir o garçom ao fechar a mesa", "sn", "Mesas e serviço"),
    ("comissao_garcom_pct", "Comissão dos garçons sobre produtos (%)", "decimal", "Mesas e serviço"),
    ("tempo_inatividade_min", "Alertar mesa parada após (minutos, 0 = desligado)", "int", "Mesas e serviço"),
    ("pergunta_pessoas", "Perguntar o nº de pessoas ao abrir a mesa", "sn", "Mesas e serviço"),
    ("painel_mesas_fixo", "Mostrar sempre os ícones das mesas e comandas abertas no rodapé do caixa", "sn", "Mesas e serviço"),
    ("painel_mostra_garotas", "Mostrar no rodapé do caixa as garotas com comissão a pagar", "sn", "Mesas e serviço"),
    ("num_turnos", "Número de turnos por dia", "int", "Caixa"),
    ("usar_desconto", "Permitir desconto no fechamento da conta", "sn", "Caixa"),
    ("voltar_login_apos_fechar", "Depois de fechar o caixa (troca de turno), voltar para a tela de selecionar operador",
     "sn", "Caixa"),
    ("agrupar_itens_balcao", "Agrupar produtos iguais e da mesma temperatura no balcão", "sn", "Caixa"),
    ("virada_dia_hora", "O dia do painel e dos relatórios de vendas vira às (hora, 0 a 23; 6 = a madrugada conta na noite anterior)", "int", "Caixa"),
    ("margem_minima_pct", "Margem mínima para alertar após atualizar custo (0 = desligado)", "decimal", "Estoque"),
    ("exigir_senha_gaveta", "Exigir senha de supervisor para abrir a gaveta", "sn", "Caixa"),
    ("exigir_senha_sangria", "Exigir senha de supervisor para sangria", "sn", "Caixa"),
    ("exigir_senha_cancelamento", "Exigir senha de supervisor para cancelamentos", "sn", "Caixa"),
    ("exigir_motivo_cancelamento", "Exigir o motivo para cancelar item ou venda", "sn", "Caixa"),
    ("exigir_senha_desconto", "Exigir senha de supervisor para desconto", "sn", "Caixa"),
    ("exigir_senha_comissao", "Exigir senha de supervisor para lançar comissão das garotas", "sn", "Caixa"),
    ("exigir_senha_pagar_comissao", "Exigir senha de supervisor para pagar a garota (acerto da comissão)", "sn", "Caixa"),
    ("codigo_comissao", "Código que lança a comissão das garotas no caixa (vazio = desligado)", "texto", "Caixa"),
    ("codigo_consumo_garota", "Código (só números) que lança na comanda da garota a bebida que ela consumiu, descontada no acerto "
     "(vazio = desligado)", "texto", "Caixa"),
    ("comissao_em_pontos", "Comissão das garotas em pontos (0,1, 0,2...) em vez de reais", "sn", "Caixa"),
    ("comissao_valor_ponto", "Quanto vale cada 0,1 ponto de comissão (R$)", "decimal", "Caixa"),
    ("comissao_paga_do_caixa", "Pagamento da comissão já vem marcado para sair da gaveta (sangria)", "sn", "Caixa"),
    ("imprimir_saida_ao_pagar", "Ao pagar a comanda ou mesa, imprimir junto o ticket de saída para a portaria", "sn", "Caixa"),
    ("codigo_ficha_sangria", "Código do produto que entrega dinheiro como ficha na comanda e faz sangria automática (vazio = desligado; exemplo: 31)", "texto", "Caixa"),
    ("codigo_saida", "Código que libera a saída da comanda sem consumo e imprime o comprovante (vazio = desligado)", "texto",
     "Caixa"),
    ("porteiro_ativo", "Porteiro no celular: página no Wi-Fi do clube para ver se a comanda ainda deve "
     "(o PIN é definido no menu Porteiro no celular)", "sn", "Caixa"),
    ("porteiro_porta", "Porta da página do porteiro (1024 a 65535)", "int", "Caixa"),
    ("comissao_na_linha", "Marcar, pagar e cancelar a comissão das garotas na própria tela do caixa (desligado: abre janelas)", "sn", "Caixa"),
    ("imprimir_via_comissao", "Imprimir a via da garota a cada comissão lançada", "sn", "Caixa"),
    ("comissao_pede_shows", "Ao acertar a conta da garota, perguntar quantos shows ela fez (lançados pelo operador)", "sn", "Caixa"),
    ("show_valores", "Valores do show (R$), separados por ponto e vírgula. Ex.: 50;60", "texto", "Caixa"),
    ("imprimir_fechamento_ao_trocar", "Imprimir o fechamento ao trocar o turno (com a assinatura do caixa)", "sn", "Caixa"),
    ("vias_fechamento", "Vias do fechamento do turno (1 a 3)", "int", "Caixa"),
    ("consumacao_minima", "Consumação mínima por comanda (R$, 0 = desligada): na saída cobra a diferença até o mínimo", "int", "Mesas e serviço"),
    ("limite_comanda", "Limite de consumo da comanda do cliente (R$, 0 = sem limite): ao chegar nele não lança mais, tem que acertar a comanda", "int", "Mesas e serviço"),
    ("consumacao_minima_de", "Consumação mínima vale a partir da comanda nº (0 = todas)", "int", "Mesas e serviço"),
    ("consumacao_minima_ate", "Consumação mínima vale até a comanda nº (0 = sem limite; deixe de fora as comandas das garotas)", "int", "Mesas e serviço"),
    ("limite_gaveta", "Avisar para fazer sangria quando o dinheiro da gaveta passar de (R$, 0 = não avisar)", "int", "Caixa"),
    ("sangria_horarios", "Horários de sangria: lembra o caixa de fazer a sangria nestes horários (ex.: 02:00, 04:30; vazio = sem lembrete)", "texto", "Caixa"),
    ("fechamento_horarios", "Horários de fechamento do caixa: nestes horários o turno tem de ser trocado, com a gaveta contada (ex.: 08:00, 20:00; vazio = sem horário)", "texto", "Caixa"),
    ("fechamento_tolerancia_min", "Tolerância do fechamento por horário, em minutos: depois dela, sem a troca de turno, o caixa não lança venda nova (0 = trava na hora)", "int", "Caixa"),
    ("fechamento_travar", "Travar a venda nova quando a tolerância do fechamento por horário passar (desligado: o caixa só avisa)", "sn", "Caixa"),
    ("fechamento_automatico", "Fechar o caixa sozinho nos horários acima (fuso de Brasília): na hora trava a venda nova e só pede o dinheiro contado na gaveta, sem mostrar o valor esperado. Horários em branco valem 08:00 e 20:00. O próximo turno não abre sozinho", "sn", "Caixa"),
    ("imprimir_cupom", "Imprimir cupom ao fechar a venda", "sn", "Caixa"),
    ("usar_mesas", "Mesas e comandas no caixa (desligado: o caixa vende só no balcão, como numa adega ou loja)", "sn",
     "Módulos"),
    ("usar_garotas", "Garotas (casa noturna): comissão pelo código no caixa, shows, cadastro e relatório das garotas",
     "sn", "Módulos"),
    ("usar_portaria", "Portaria (casa noturna): ticket de saída junto com o cupom e código de saída da comanda sem consumo",
     "sn", "Módulos"),
    ("usar_delivery", "Delivery: pedidos de entrega (F6), bairros e taxas de entrega", "sn", "Módulos"),
    ("taxa_entrega_padrao", "Taxa de entrega padrão do delivery (R$)", "texto", "Módulos"),
    ("pedido_online", "Pedido online pelo cardápio: o cliente pede no celular e o pedido cai no caixa (precisa do "
     "Delivery e do Cardápio digital ligados)", "sn", "Módulos"),
    ("pedido_online_whatsapp", "Pedido online: WhatsApp da loja, com DDD (a mensagem do pedido vai para ele)", "texto",
     "Módulos"),
    ("pedido_online_minimo", "Pedido online: valor mínimo do pedido (R$; 0 = sem mínimo)", "texto", "Módulos"),
    ("pedido_online_retirada", "Pedido online: o cliente pode escolher retirar na loja", "sn", "Módulos"),
    ("pedido_online_pix", "Pedido online da mesa: o cliente pode pagar no Pix pelo cardápio e o pedido chega pago "
                          "(precisa do Pix integrado ligado em Integrações)", "sn", "Módulos"),
    ("integracao_ifood_estado", "iFood (preparação apenas; não recebe pedidos)", "escolha", "Integrações",
     [("desativado", "Desativado"), ("preparacao", "Em preparação (sem operação)")]),
    ("integracao_nfce_estado", "NFC-e SP (preparação apenas; não emite notas)", "escolha", "Integrações",
     [("desativado", "Desativado"), ("preparacao", "Em preparação (sem operação)")]),
    ("nfce_regime_tributario", "Regime tributário para NFC-e (confirmar com o contador)", "escolha", "Integrações",
     [("nao_definido", "Ainda não definido"), ("simples_nacional", "Simples Nacional"),
      ("mei", "MEI (validar enquadramento com o contador)"), ("lucro_presumido", "Lucro Presumido"),
      ("lucro_real", "Lucro Real")]),
    ("nfce_emissao", "NFC-e: emissão do cupom fiscal (Will Fiscal, pelo Focus NFe)", "escolha", "Integrações",
     [("desligada", "Desligada (cupom não fiscal)"), ("homologacao", "Homologação (teste, sem valor fiscal)"),
      ("producao", "Produção (cupom fiscal de verdade)")]),
    ("pix_integrado", "Pix integrado: QR Code com o valor no caixa e baixa automática (Mercado Pago)", "sn", "Integrações"),
    ("pix_no_caixa", "Pix integrado: mostrar o QR Code ao receber em Pix no caixa (Não = só no pedido pelo cardápio)",
     "sn", "Integrações"),
    ("pix_mp_token", "Pix integrado: Access Token de produção do Mercado Pago da loja", "segredo", "Integrações"),
    ("pix_email_pagador", "Pix integrado: e-mail enviado como pagador (o Mercado Pago exige; vazio = e-mail da loja)",
     "texto", "Integrações"),
    ("pix_expira_min", "Pix integrado: minutos até o QR Code vencer", "int", "Integrações"),
    ("nfce_token_homologacao", "NFC-e: token do Focus NFe para homologação", "segredo", "Integrações"),
    ("nfce_token_producao", "NFC-e: token do Focus NFe para produção", "segredo", "Integrações"),
    ("nfce_provedor", "NFC-e: quem envia à SEFAZ", "escolha", "Integrações",
     [("focus", "Focus NFe (provedor pago)"), ("propria", "Emissão própria (direto na SEFAZ-SP, com o certificado A1)")]),
    ("nfce_certificado_arquivo", "NFC-e própria: caminho do certificado A1 (.pfx) neste computador", "texto",
     "Integrações"),
    ("nfce_certificado_senha", "NFC-e própria: senha do certificado A1", "segredo", "Integrações"),
    ("nfce_cod_municipio", "NFC-e própria: código IBGE do município da loja (7 números; Osasco = 3534401)", "texto",
     "Integrações"),
    ("nfce_endereco_numero", "NFC-e própria: número do endereço da loja", "texto", "Integrações"),
    ("nfce_serie", "NFC-e própria: série das notas (combine com o contador; padrão 1)", "int", "Integrações"),
    ("nfce_proximo_numero_homologacao", "NFC-e própria: próximo número em homologação", "int", "Integrações"),
    ("nfce_proximo_numero_producao", "NFC-e própria: próximo número em produção (continue a numeração do sistema "
     "anterior)", "int", "Integrações"),
    ("nfce_resp_cnpj", "NFC-e própria: CNPJ do responsável técnico (a software house)", "texto", "Integrações"),
    ("nfce_resp_contato", "NFC-e própria: contato do responsável técnico", "texto", "Integrações"),
    ("nfce_resp_email", "NFC-e própria: e-mail do responsável técnico", "texto", "Integrações"),
    ("nfce_resp_fone", "NFC-e própria: telefone do responsável técnico", "texto", "Integrações"),
    ("nfce_imprimir", "NFC-e: imprimir o cupom fiscal assim que for autorizado", "sn", "Integrações"),
    ("balanca_lanca_direto", "Balança: lançar o item assim que o peso for lido (sem segundo Enter)", "sn", "Caixa"),
    ("nfce_pedir_cpf", "NFC-e: perguntar o CPF ou CNPJ do cliente ao fechar a venda", "sn", "Integrações"),
    ("nfce_cfop_padrao", "NFC-e: CFOP padrão dos produtos (confirmar com o contador)", "texto", "Integrações"),
    ("nfce_icms_padrao", "NFC-e: CSOSN ou CST do ICMS padrão (Simples: 102)", "texto", "Integrações"),
    ("nfce_pis_cofins_padrao", "NFC-e: CST de PIS e COFINS padrão (Simples: 49)", "texto", "Integrações"),
    ("nfce_ibscbs_enviar", "NFC-e: enviar IBS/CBS também no Simples (no regime normal vai sempre)", "sn", "Integrações"),
    ("nfce_ibscbs_cst_padrao", "NFC-e: CST do IBS/CBS padrão", "texto", "Integrações"),
    ("nfce_ibscbs_class_padrao", "NFC-e: classificação tributária (cClassTrib) padrão", "texto", "Integrações"),
    ("nfce_ibs_uf_aliquota", "NFC-e própria: alíquota do IBS estadual em % (2026: 0.10)", "texto", "Integrações"),
    ("nfce_ibs_mun_aliquota", "NFC-e própria: alíquota do IBS municipal em % (2026: 0.00)", "texto", "Integrações"),
    ("nfce_cbs_aliquota", "NFC-e própria: alíquota da CBS em % (2026: 0.90)", "texto", "Integrações"),
    ("usar_caderneta", "Caderneta: venda a prazo para clientes (F5) e cadastro de clientes", "sn", "Módulos"),
    ("usar_contas", "Contas a pagar/receber, plano de contas e relatórios financeiros", "sn", "Módulos"),
    ("usar_cozinha_bar", "Cozinha/Bar: imprimir por setor (impressoras nomeadas) e acompanhar o preparo dos itens "
     "(pendente/em preparo/entregue)", "sn", "Módulos"),
    ("cozinha_ao_pagar", "Cozinha/bar: no balcão, mandar o pedido para a impressora da cozinha só depois de pago "
     "(mesa e comanda continuam saindo ao lançar)", "sn", "Módulos"),
    ("setor_principal_nome", "Nome do setor principal no fechamento e nos relatórios: o que não vai para a cozinha "
     "(em branco: Adega, Bar ou Loja, conforme o programa)", "texto", "Módulos"),
    ("usar_rodizio", "Rodízio: cobrança fixa por pessoa nas mesas/comandas marcadas (produtos do rodízio não "
     "entram na conta por item; cada mesa decide se é rodízio)", "sn", "Módulos"),
    ("valor_rodizio_pessoa", "Valor do rodízio por pessoa (R$)", "texto", "Módulos"),
    ("usar_prepago", "Pré-pago: o cliente carrega crédito na comanda (botão Recarga no caixa), só consome até o saldo e "
     "recebe a sobra de volta na saída", "sn", "Módulos"),
    ("usar_quartos", "Quartos: contagem do tempo de cada quarto (o cliente paga antes no caixa), aviso no caixa e "
     "campainha no quarto", "sn", "Módulos"),
    ("quartos_qtd", "Quartos: quantidade de quartos", "int", "Módulos"),
    ("usar_hotel", "Hotel: recepção com reservas, diárias e períodos, check-in e check-out, governança e fichas dos "
     "hóspedes", "sn", "Módulos"),
    ("hotel_checkin_hora", "Hotel: horário do check-in, entrada das diárias (hh:mm)", "texto", "Hotel"),
    ("hotel_checkout_hora", "Hotel: horário do check-out, saída das diárias (hh:mm)", "texto", "Hotel"),
    ("hotel_tolerancia_min", "Hotel: tolerância depois da saída antes de avisar o atraso ou cobrar a hora adicional (min)",
     "int", "Hotel"),
    ("hotel_alerta_min", "Hotel: avisar quantos minutos antes de acabar o período", "int", "Hotel"),
    ("hotel_conta_inicio", "Hotel: número da primeira conta (comanda) das estadias", "int", "Hotel"),
    ("quartos_minutos_bloco", "Quartos: minutos de cada bloco de tempo", "int", "Módulos"),
    ("quartos_valor_bloco", "Quartos: valor de cada bloco (R$, só informativo na tela)", "texto", "Módulos"),
    ("quartos_alerta_min", "Quartos: avisar quantos minutos antes de acabar", "int", "Módulos"),
    ("quartos_tolerancia_min", "Quartos: tolerância antes de cobrar o tempo excedido (minutos)", "int", "Módulos"),
    ("quartos_pela_comanda", "Quartos: lançar o quarto na comanda do cliente e iniciar ao pagar (desligado = marcar "
     "o tempo à mão no painel dos quartos)", "sn", "Módulos"),
    ("quartos_codigo_show", "Quartos pela comanda: código do produto do show (ex.: 33; o preço dele é o valor de cada "
     "bloco de tempo)", "texto", "Módulos"),
    ("quartos_garota_minimo", "Quartos pela comanda: número a partir do qual, digitado na conta do cliente, é a "
     "garota (abaixo disso é produto)", "int", "Módulos"),
    ("quartos_campainhas", "Quartos: campainhas (quarto=endereço do aparelho; ex.: 1=192.168.0.51; 2=192.168.0.52)",
     "texto", "Módulos"),
    ("programa_comunicacao", "Programa de comunicação (caminho do executável)", "texto", "Utilitários"),
    ("pasta_backup", "Pasta do backup (vazio = pasta Backup do sistema)", "texto", "Utilitários"),
    ("pasta_backup_extra", "Cópia extra do backup: pendrive, outro disco ou pasta de rede (vazio = sem cópia extra)", "texto", "Utilitários"),
    ("email_loja", "E-mail da loja", "texto", "E-mail"), ("email_destino", "E-mail de destino dos relatórios", "texto", "E-mail"),
    ("smtp_servidor", "Servidor de e-mail (provedor)", "texto", "E-mail"),
    ("chave_loja", "Chave da loja (licença)", "texto", "Nuvem"), ("api_url", "Endereço da nuvem (licença e atualizações)", "texto", "Nuvem"),
    ("api_token", "Token da API", "texto", "Nuvem"),
    ("instab_url", "Insta-BDelivery: endereço da integração (vazio = sem a vitrine de delivery)", "texto", "Nuvem"),
    ("instab_token", "Insta-BDelivery: chave da loja (gerada no painel do Insta-BDelivery)", "segredo", "Nuvem"),
    ("atualizacao_parado_min", "Trocar de versão sozinho depois de quantos minutos com o caixa parado, sem venda aberta (0 = só na "
     "tela de entrada ou com o turno fechado)", "int", "Nuvem"),
    ("sync_quase_tempo_real", "Sincronização automática com o PDV aberto (o lote sobe no intervalo abaixo; nasce desligada)", "sn", "Nuvem"),
    ("sync_intervalo_seg", "Espera depois de uma falha de rede, no modo normal (segundos, de 5 a 3600)", "int", "Nuvem"),
    ("sync_lote_seg", "Intervalo do lote enviado à nuvem (segundos, de 60 a 3600; 900 = 15 minutos). Abaixo de 300 o banco não dorme", "int", "Nuvem"),
    ("sync_expediente_de", "Batimento só a partir desta hora (vazio = o dia inteiro; ex.: 18:00)", "texto", "Nuvem"),
    ("sync_expediente_ate", "Batimento só até esta hora (vazio = o dia inteiro; ex.: 06:00)", "texto", "Nuvem"),
    ("whatsapp_dono", "WhatsApp do dono: números com DDD, separados por vírgula (ex.: 11999998888, 21988887777)", "texto", "Nuvem"),
    ("whatsapp_alerta_cancelamento_cent", "Alertar cancelamentos a partir deste valor (centavos; 0 desliga)", "int", "Nuvem"),
    ("whatsapp_alerta_desconto_cent", "Alertar descontos a partir deste valor (centavos; 0 desliga)", "int", "Nuvem"),
    ("whatsapp_alerta_sangria_cent", "Alertar sangria a partir deste valor (centavos; 0 desliga)", "int", "Nuvem"),
    ("whatsapp_mesa_horas", "Alertar mesa ou comanda aberta há mais de quantas horas (0 desliga)", "int", "Nuvem"),
    ("whatsapp_alerta_caixa_cent", "Ignorar diferença de caixa até este valor (centavos; 500 = R$ 5,00)", "int", "Nuvem"),
    ("whatsapp_alerta_cancelamento", "Alertar cancelamento acima do valor", "sn", "Nuvem"),
    ("whatsapp_alerta_desconto", "Alertar desconto acima do valor", "sn", "Nuvem"),
    ("whatsapp_alerta_sangria", "Alertar sangria acima do valor", "sn", "Nuvem"),
    ("whatsapp_alerta_mesa", "Alertar mesa ou comanda aberta demais", "sn", "Nuvem"),
    ("whatsapp_alerta_expediente", "Alertar caixa aberto fora do horário", "sn", "Nuvem"),
    ("whatsapp_alerta_conferencia", "Alertar diferença no fechamento do caixa", "sn", "Nuvem"),
    ("whatsapp_alerta_estoque", "Alertar estoque baixo", "sn", "Nuvem"),
    ("painel_dono", "Painel do dono no celular: enviar vendas fechadas, caixa e estoque para a nuvem", "sn", "Nuvem"),
    ("retaguarda_nuvem", "Retaguarda na nuvem: o dono (painel) e o fornecedor (central) podem alterar cadastros, estoque, "
     "contas e configurações desta loja de longe. Envia os cadastros para a nuvem; precisa do painel do dono ligado", "sn", "Nuvem"),
    ("cardapio_digital", "Cardápio digital: publicar o catálogo na nuvem para o QR da mesa (no Will Adega, também o "
     "pedido online, se ligado)", "sn", "Nuvem"),
    # Central do fornecedor (src/sync/ponte.py): usa o endereço da nuvem acima e um token só deste caixa.
    ("central_ponte_ativa", "Central do fornecedor: buscar a licença publicada e enviar o contato deste caixa", "sn", "Nuvem"),
    ("central_caixa_id", "ID deste caixa na central (passe ao fornecedor)", "texto", "Nuvem"),
    ("central_caixa_token", "Token do caixa emitido pelo fornecedor (não é o token da API)", "segredo", "Nuvem"),
]
_TIPO_CONFIG = {c[0]: c[2] for c in CAMPOS_CONFIG}
_OPCOES_CONFIG = {c[0]: [o[0] for o in c[4]] for c in CAMPOS_CONFIG if len(c) > 4}


# Módulos opcionais: o que cada chave "usar_*" desligada esconde dos menus (códigos de módulo de acesso).
#
# Convenção para módulos de operação por tipo de negócio: toda flag nasce em CONFIG_PADRAO como "usar_<modulo>" = "N";
# entra em CAMPOS_CONFIG na seção "Módulos" (acima), para aparecer em Configurações sem UI extra; se esconder item de
# menu, entra aqui. Se o módulo decide algo fora do menu (botão no caixa, aba no painel), o código daquele ponto chama
# banco.cfg_bool("usar_<modulo>", False) direto. Exceção: os recursos da casa noturna (usar_garotas, usar_portaria) e as
# mesas/comandas (usar_mesas) nascem "S", porque o sistema nasceu boate; quem os desliga é o perfil do estabelecimento.
MODULOS_OPCIONAIS = {
    "usar_mesas": {"rel_comandas", "rel_garcons"},
    "usar_contas": {"lanc_contas", "rel_financeiro", "cad_plano_contas", "cad_subplanos"},
    "usar_delivery": {"cad_bairros"},
    "usar_cozinha_bar": {"cad_setores_impressao", "util_cozinha"},
    "usar_garotas": {"cad_garotas", "caixa_comissao", "caixa_pagar_comissao", "rel_comissao_garotas"},
    "usar_quartos": {"util_quartos"},
    "usar_hotel": {"util_hotel", "cfg_hotel"},
}

# Códigos especiais do caixa: (módulo que o usa, valor de fábrica, para que serve). Com o módulo desligado o código deixa de
# existir: não lança nada no caixa e fica livre para um produto.
CODIGOS_ESPECIAIS = {"codigo_comissao": ("usar_garotas", "50", "lançar a comissão das garotas"),
                     "codigo_consumo_garota": ("usar_garotas", "", "lançar o consumo da garota"),
                     "codigo_saida": ("usar_portaria", "1002", "liberar a saída da comanda sem consumo")}


def codigo_especial(banco, chave: str) -> str:
    """O código especial em uso (`codigo_comissao` ou `codigo_saida`); vazio se foi apagado ou se o módulo dele está desligado."""
    modulo, padrao, _ = CODIGOS_ESPECIAIS[chave]
    if not banco.cfg_bool(modulo, True):
        return ""
    return (banco.cfg(chave, padrao) or "").strip()


def modulos_desligados(banco) -> set[str]:
    """Códigos de módulo escondidos porque a casa não usa o recurso (Configurações > Módulos)."""
    fora: set[str] = set()
    for chave, mods in MODULOS_OPCIONAIS.items():
        if not banco.cfg_bool(chave, CONFIG_PADRAO.get(chave) == "S"):
            fora |= mods
    if not banco.cfg_bool("usar_delivery", False) and not banco.cfg_bool("usar_caderneta", False):
        fora |= {"cad_clientes", "rel_clientes"}      # clientes só existem para a caderneta e o delivery
    return fora


class ConfigController:
    def __init__(self, banco):
        self.banco = banco

    # --------------------------------------------------------------- loja
    def loja(self) -> dict:
        return dict(self.banco.um("SELECT * FROM loja WHERE id = 1"))

    def salvar_loja(self, dados: dict) -> None:
        validos = {c[0] for c in CAMPOS_LOJA}
        limpos = {k: (str(v).strip() if v is not None else None) for k, v in dados.items() if k in validos}
        if limpos.get("uf") and len(limpos["uf"]) != 2:
            raise ErroValidacao("UF deve ter 2 letras.", {"uf": "inválido"})
        if "logotipo" in limpos and (limpos["logotipo"] or "") != (self.loja().get("logotipo") or ""):
            from src.core import identidade_visual as identidade
            if limpos["logotipo"]:
                escolhida = limpos["logotipo"]
                limpos["logotipo"] = identidade.importar_logotipo(escolhida, self.banco)       # a do cupom
                identidade.guardar_logo(self.banco, escolhida, limpos["logotipo"])             # a das telas
            else:
                identidade.tirar_logo(self.banco)
        self.banco.atualizar("loja", 1, limpos)

    def trocar_logotipo(self, imagem: bytes | None) -> None:
        """A logo que veio da retaguarda (os bytes da imagem), ou None para tirar."""
        from src.core import identidade_visual as identidade
        caminho = None
        if imagem is not None:
            caminho = identidade.importar_logotipo(imagem, self.banco)
            identidade.guardar_logo(self.banco, imagem, caminho)
        else:
            identidade.tirar_logo(self.banco)
        self.banco.atualizar("loja", 1, {"logotipo": caminho})

    def loja_cadastrada(self) -> bool:
        """A casa já informou o nome (o que sai no cabeçalho de todos os comprovantes)."""
        l = self.loja()
        return bool((l["nome_fantasia"] or "").strip() or (l["razao_social"] or "").strip())

    def cadastrar_loja(self, dados: dict) -> None:
        """Cadastro inicial da casa: o nome é obrigatório, o resto pode ser completado depois em Configurações > Loja."""
        if not (str(dados.get("nome_fantasia") or "").strip()):
            raise ErroValidacao("Informe o nome da casa: ele sai em todos os comprovantes.", {"nome_fantasia": "obrigatório"})
        self.salvar_loja(dados)
        self.banco.log("loja_cadastrada", str(dados.get("nome_fantasia")).strip())

    def nome_loja(self) -> str:
        l = self.loja()
        return l["nome_fantasia"] or l["razao_social"] or "PDV"

    # ------------------------------------------------------------- máquina
    def maquina(self, terminal: int | None = None) -> dict:
        terminal = terminal or self.banco.cfg_int("terminal", 1)
        r = self.banco.um("SELECT * FROM maquinas WHERE terminal = ?", (terminal,))
        if r is None:
            self.banco.inserir("maquinas", {"terminal": terminal})
            r = self.banco.um("SELECT * FROM maquinas WHERE terminal = ?", (terminal,))
        return dict(r)

    def salvar_maquina(self, dados: dict, terminal: int | None = None) -> None:
        atual = self.maquina(terminal)
        tipos = {c[0]: c[2] for c in CAMPOS_MAQUINA if c[0] != "terminal"}
        limpos = {}
        for k, v in dados.items():
            tipo = tipos.get(k)
            if tipo is None:
                continue
            if tipo == "sn":
                v = 1 if str(v).strip().upper() in ("S", "1", "SIM", "TRUE") or v is True else 0
            elif tipo == "int":
                try:
                    v = int(str(v).strip() or 0)
                except ValueError:
                    raise ErroValidacao(f"Valor inválido em '{k}'.", {k: "inválido"}) from None
                if k == "colunas_fita" and not 24 <= v <= 80:
                    raise ErroValidacao("A fita deve ter entre 24 e 80 colunas.", {k: "inválido"})
                if k == "impressora_termica_pino" and v not in (0, 1):
                    raise ErroValidacao("O pino da gaveta deve ser 0 ou 1.", {k: "inválido"})
            else:
                v = (str(v).strip() or None) if v is not None else None
            if k == "impressora_papel_mm":
                try:
                    v = int(v or 0)
                except ValueError:
                    v = -1
                if v not in (0, 58, 80):
                    raise ErroValidacao("O papel deve ser de 58 ou 80 mm.", {k: "inválido"})
            if k == "impressora_letra":
                v = v or "normal"
                if v not in ("normal", "pequena"):
                    raise ErroValidacao("A letra deve ser normal ou pequena.", {k: "inválido"})
            limpos[k] = v
        # Com o papel escolhido, as colunas seguem papel e letra (a pessoa não precisa saber o número).
        papel = limpos.get("impressora_papel_mm", atual.get("impressora_papel_mm") or 0)
        if papel and ("impressora_papel_mm" in limpos or "impressora_letra" in limpos):
            from src.hardware import perfis_impressora
            limpos["colunas_fita"] = perfis_impressora.colunas(
                papel, limpos.get("impressora_letra", atual.get("impressora_letra") or "normal"))
        self.banco.atualizar("maquinas", atual["id"], limpos)

    # --------------------------------------------------------------- config
    _USO_CODIGO = {"codigo_comissao": "a comissão", "codigo_saida": "a saída", "codigo_consumo_garota": "o consumo da garota"}

    def _formatar_codigo_especial(self, v: str, chave: str) -> str:
        """Até 13 letras ou números, sem espaços; 050 e 50 são o mesmo código."""
        v = v.strip()
        if not v:
            return ""
        if chave == "codigo_consumo_garota" and not v.isdigit():
            raise ErroValidacao("O código do consumo da garota deve ter só números (até 13).", {chave: "inválido"})
        if not re.fullmatch(r"[A-Za-z0-9]{1,13}", v):
            uso = self._USO_CODIGO[chave]
            raise ErroValidacao(f"O código d{uso[0]} {uso[2:]} deve ter até 13 letras ou números, sem espaços.",
                                {chave: "inválido"})
        return str(int(v)) if v.isdigit() else v

    def _conferir_codigos_especiais(self, valores: dict) -> None:
        """Os códigos especiais em uso são reservados: não podem ser de um produto (que nunca seria vendido) nem iguais entre
        si. Conferido depois de gravar, com os módulos já no estado novo: ligar a comissão ou a portaria também confere o código
        dela. O código de um módulo desligado não disputa nada."""
        ativos = {}
        for chave in CODIGOS_ESPECIAIS:
            v = codigo_especial(self.banco, chave)
            if not v:
                continue
            achado = self.banco.um("SELECT nome FROM produtos WHERE codigo = ? OR cbarra = ? OR atalho = ? COLLATE NOCASE",
                                   (v.zfill(13) if v.isdigit() else v, v, v))
            if achado:
                raise ErroValidacao(f"O produto '{achado['nome']}' já usa o código {v}. Troque o código dele ou escolha "
                                    f"outro para {self._USO_CODIGO[chave]}.", {chave: "em uso"})
            ativos[chave] = str(int(v)) if v.isdigit() else v.lower()
        chaves = list(ativos)
        for i, a in enumerate(chaves):
            for b in chaves[i + 1:]:
                if ativos[a] == ativos[b]:
                    campo = b if b in valores else a
                    raise ErroValidacao(f"{self._USO_CODIGO[a][0].upper()}{self._USO_CODIGO[a][1:]} e {self._USO_CODIGO[b]} não podem usar o "
                                        "mesmo código.", {campo: "em uso"})

    @staticmethod
    def _validar_show_valores(v: str) -> str:
        """"50;60" -> "50;60". Valores em reais, separados por ponto e vírgula (a vírgula é dos centavos); no máximo 4."""
        partes = [p for p in re.split(r"[;/\s]+", v) if p]
        try:
            cents = [fmt.para_centavos(p) for p in partes]
        except ValueError:
            raise ErroValidacao("Valores do show inválidos. Use números separados por ponto e vírgula, ex.: 50;60.",
                                {"show_valores": "inválido"}) from None
        if not cents or any(c <= 0 for c in cents) or len(cents) > 4:
            raise ErroValidacao("Informe de 1 a 4 valores de show maiores que zero, ex.: 50;60.", {"show_valores": "inválido"})
        return ";".join(str(c // 100) if c % 100 == 0 else f"{c // 100},{c % 100:02d}" for c in cents)

    def todas(self) -> dict:
        return {c[0]: self.banco.cfg(c[0]) for c in CAMPOS_CONFIG}

    def _conferir_pedido_online(self) -> None:
        """Ligar o pedido online sem o que ele usa desfaz o salvamento (com a mensagem do que falta)."""
        digitos = "".join(c for c in (self.banco.cfg("pedido_online_whatsapp", "") or "") if c.isdigit())
        if not 10 <= len(digitos) <= 13:
            raise ErroValidacao("Pedido online: informe o WhatsApp da loja com DDD (ex.: 11 98765-4321).",
                                {"pedido_online_whatsapp": "inválido"})
        if not self.banco.cfg_bool("usar_delivery", False):
            raise ErroValidacao("Pedido online: ligue também o Delivery (os pedidos viram entregas no caixa).",
                                {"usar_delivery": "inválido"})
        if not self.banco.cfg_bool("cardapio_digital", False):
            raise ErroValidacao("Pedido online: ligue também o Cardápio digital (é nele que o cliente pede).",
                                {"cardapio_digital": "inválido"})

    def salvar_config(self, valores: dict) -> None:
        from src.sync import ponte
        chaves_ponte = (ponte.CHAVE_ATIVA, ponte.CHAVE_CAIXA_ID, ponte.CHAVE_TOKEN, "api_url")
        ponte_antes = {c: self.banco.cfg(c) for c in chaves_ponte}
        from src.core import edicao
        ed = edicao.atual()
        ligou_automatico = False
        with self.banco.transacao():
            for chave, valor in valores.items():
                if chave not in _TIPO_CONFIG:
                    raise ErroNegocio(f"Configuração desconhecida: {chave}")
                ligado = str(valor).strip().upper() in ("S", "1", "SIM", "TRUE")
                if chave in ed.fixas and ("S" if ligado else "N") != ed.fixas[chave]:
                    raise ErroNegocio(f"O {ed.nome} não tem esta opção ({chave}): ela fica sempre desligada.")
                tipo = _TIPO_CONFIG[chave]
                v = str(valor).strip()
                if tipo == "sn":
                    v = "S" if v.upper() in ("S", "1", "SIM", "TRUE") else "N"
                elif tipo == "int":
                    try:
                        v = str(int(float(v.replace(",", ".") or 0)))
                    except ValueError:
                        raise ErroValidacao(f"Valor inteiro inválido em '{chave}'.", {chave: "inválido"}) from None
                    if int(v) < 0:
                        raise ErroValidacao(f"'{chave}' não pode ser negativo.", {chave: "inválido"})
                elif tipo == "escolha":
                    if v not in _OPCOES_CONFIG[chave]:
                        raise ErroValidacao(f"Escolha uma das opções de '{chave}'.", {chave: "inválido"})
                elif tipo == "decimal":
                    try:
                        v = str(float(v.replace(",", ".") or 0))
                    except ValueError:
                        raise ErroValidacao(f"Número inválido em '{chave}'.", {chave: "inválido"}) from None
                    if float(v) < 0 or float(v) > 100:
                        raise ErroValidacao(f"'{chave}' deve estar entre 0 e 100.", {chave: "inválido"})
                if chave in CODIGOS_ESPECIAIS:
                    v = self._formatar_codigo_especial(v, chave)
                if chave == "show_valores":
                    v = self._validar_show_valores(v)
                if chave == ponte.CHAVE_CAIXA_ID:
                    v = ponte.uuid_valido(v) or ""
                    if not v:
                        raise ErroValidacao("O ID do caixa na central precisa ser um UUID válido "
                                            "(ex.: 3f2b8c1e-0d4a-4e8f-9b6c-1a2b3c4d5e6f).", {chave: "inválido"})
                if chave == "num_mesas" and not 1 <= int(v) <= 999:
                    raise ErroValidacao("O número de mesas deve ficar entre 1 e 999.", {chave: "inválido"})
                if chave == "num_comandas" and not 0 <= int(v) <= 10000:
                    raise ErroValidacao("O número de comandas deve ficar entre 0 e 10000.", {chave: "inválido"})
                if chave == "porteiro_porta" and not 1024 <= int(v) <= 65535:
                    raise ErroValidacao("A porta do porteiro deve ficar entre 1024 e 65535.", {chave: "inválido"})
                if chave == "sync_intervalo_seg" and not 5 <= int(v) <= 3600:
                    raise ErroValidacao("O intervalo da nuvem deve ficar entre 5 e 3600 segundos.", {chave: "inválido"})
                if chave == "api_url" and v:
                    from src.core.endereco_nuvem import aceita_credencial
                    if not aceita_credencial(v):
                        raise ErroValidacao(
                            "O endereço da nuvem precisa ser HTTPS. HTTP só vale em localhost ou num IP da rede local.",
                            {chave: "inválido"})
                if chave == "atualizacao_parado_min" and not 0 <= int(v) <= 240:
                    raise ErroValidacao("O tempo parado para trocar de versão deve ficar entre 0 e 240 minutos.",
                                        {chave: "inválido"})
                if chave == "sync_lote_seg" and not 60 <= int(v) <= 3600:
                    raise ErroValidacao("O lote da nuvem deve ficar entre 60 e 3600 segundos (900 = 15 minutos).",
                                        {chave: "inválido"})
                if chave in ("sync_expediente_de", "sync_expediente_ate"):
                    texto = str(v).strip()
                    if texto:
                        try:
                            texto = fmt.para_hora(texto) or ""
                        except ValueError:
                            raise ErroValidacao("Horário inválido (use hh:mm, por exemplo 18:00).", {chave: "inválido"}) from None
                    v = texto
                if chave in ("hotel_checkin_hora", "hotel_checkout_hora"):
                    try:
                        v = fmt.para_hora(str(v)) or ""
                    except ValueError:
                        v = ""
                    if not v:
                        raise ErroValidacao("Horário do hotel inválido (use hh:mm, por exemplo 14:00).", {chave: "inválido"})
                if chave == "fechamento_horarios":
                    from src.controllers.turno_controller import horarios_de_fechamento
                    try:
                        v = ", ".join(f"{h:02d}:{m:02d}" for h, m in horarios_de_fechamento(v))
                    except ErroNegocio as e:
                        raise ErroValidacao(str(e), {chave: "inválido"}) from None
                    if v != self.banco.cfg("fechamento_horarios"):
                        # Horários ligados (ou trocados) agora: valem daqui para a frente. O turno que já estava aberto
                        # é cobrado no próximo horário, não nos que passaram antes de a regra existir (senão o caixa
                        # travaria no meio de uma venda, na hora em que a configuração chegasse).
                        self.banco.cfg_set("fechamento_desde", fmt.agora())
                if chave == "fechamento_automatico" and v == "S" and self.banco.cfg("fechamento_automatico") != "S":
                    ligou_automatico = True
                if chave == "fechamento_tolerancia_min" and not 0 <= int(v) <= 720:
                    raise ErroValidacao("A tolerância do fechamento vai de 0 a 720 minutos.", {chave: "inválido"})
                if chave == "hotel_tolerancia_min" and not 0 <= int(v) <= 180:
                    raise ErroValidacao("A tolerância do hotel vai de 0 a 180 minutos.", {chave: "inválido"})
                if chave == "hotel_alerta_min" and not 0 <= int(v) <= 120:
                    raise ErroValidacao("O aviso do período vai de 0 a 120 minutos antes.", {chave: "inválido"})
                if chave == "hotel_conta_inicio" and not 1 <= int(v) <= 9000:
                    raise ErroValidacao("A primeira conta do hotel vai de 1 a 9000.", {chave: "inválido"})
                if chave == "virada_dia_hora" and not 0 <= int(v) <= 23:
                    raise ErroValidacao("A hora da virada do dia vai de 0 a 23.", {chave: "inválido"})
                if chave == "num_turnos" and not 1 <= int(v) <= 9:
                    raise ErroValidacao("O número de turnos deve ficar entre 1 e 9.", {chave: "inválido"})
                if chave == "vias_fechamento" and not 1 <= int(v) <= 3:
                    raise ErroValidacao("As vias do fechamento vão de 1 a 3.", {chave: "inválido"})
                if chave == "quartos_qtd" and not 1 <= int(v) <= 50:
                    raise ErroValidacao("A quantidade de quartos deve ficar entre 1 e 50.", {chave: "inválido"})
                if chave == "quartos_minutos_bloco" and not 5 <= int(v) <= 240:
                    raise ErroValidacao("O bloco de tempo dos quartos vai de 5 a 240 minutos.", {chave: "inválido"})
                if chave == "quartos_garota_minimo" and not 1 <= int(v) <= 99999:
                    raise ErroValidacao("O número mínimo das garotas vai de 1 a 99999.", {chave: "inválido"})
                if chave == "quartos_alerta_min" and not 0 <= int(v) <= 60:
                    raise ErroValidacao("O aviso dos quartos vai de 0 a 60 minutos antes.", {chave: "inválido"})
                if chave == "quartos_tolerancia_min" and not 0 <= int(v) <= 60:
                    raise ErroValidacao("A tolerância dos quartos vai de 0 a 60 minutos.", {chave: "inválido"})
                if chave == "quartos_valor_bloco":
                    try:
                        if fmt.para_centavos(v) < 0:
                            raise ValueError
                    except ValueError:
                        raise ErroValidacao("Valor do bloco dos quartos inválido (ex.: 90,00).", {chave: "inválido"}) from None
                if chave == "quartos_campainhas":
                    from src.controllers.quartos_controller import ler_campainhas
                    ler_campainhas(v)
                if chave == "pedido_online_minimo":
                    try:
                        if fmt.para_centavos(v or "0") < 0:
                            raise ValueError
                    except ValueError:
                        raise ErroValidacao("Valor mínimo do pedido inválido (ex.: 30,00).", {chave: "inválido"}) from None
                if chave == "limite_gaveta" and int(v) > 1_000_000:
                    raise ErroValidacao("O limite da gaveta deve ficar abaixo de R$ 1.000.000.", {chave: "inválido"})
                self.banco.cfg_set(chave, v)
            if self.banco.cfg_bool("fechamento_automatico", False) and not self.banco.cfg("fechamento_horarios").strip():
                from src.controllers.turno_controller import HORARIOS_FECHAMENTO_PADRAO
                self.banco.cfg_set("fechamento_horarios", HORARIOS_FECHAMENTO_PADRAO)
                self.banco.cfg_set("fechamento_desde", fmt.agora())
            elif ligou_automatico:
                # Vale daqui para a frente: o turno aberto não fecha nos horários que já passaram.
                self.banco.cfg_set("fechamento_desde", fmt.agora())
            if self.banco.cfg_bool("pedido_online", False) and valores.keys() & {
                    "pedido_online", "pedido_online_whatsapp", "usar_delivery", "cardapio_digital"}:
                self._conferir_pedido_online()
            if valores.keys() & (set(CODIGOS_ESPECIAIS) | {m for m, _, _ in CODIGOS_ESPECIAIS.values()}):
                self._conferir_codigos_especiais(valores)
            if ponte.ativa(self.banco) and any(self.banco.cfg(c) != ponte_antes[c] for c in chaves_ponte):
                ponte.validar_configuracao(self.banco)   # ligar ou mexer na central com dado faltando desfaz o salvamento
