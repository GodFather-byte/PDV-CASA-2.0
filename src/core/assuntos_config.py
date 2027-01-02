"""As configurações da loja arrumadas por assunto, com nome curto e explicação de cada opção.

O controlador (`CAMPOS_CONFIG`) continua dono da chave, do tipo e da regra; aqui só se diz onde a opção aparece e como ela é
explicada. Serve à tela do caixa (`src/ui_qt/configuracoes.py`) e à retaguarda da nuvem, para as duas terem a mesma ordem.

Opção nova no controlador precisa entrar em `ASSUNTOS` e em `TEXTOS`: `tests/test_assuntos_config.py` cobra. Dentro de um
assunto, o que está num cartão com `avancado=True` fica fechado até a pessoa pedir.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Cartao:
    titulo: str
    chaves: tuple
    avancado: bool = False


@dataclass(frozen=True)
class Assunto:
    chave: str
    titulo: str
    resumo: str
    cartoes: tuple
    liga: str = ""                 # a opção que liga o assunto inteiro: desligada, o menu mostra "desligado"
    palavras: str = ""             # outros nomes que a pessoa pode procurar


# Dados da loja (CAMPOS_LOJA): a chave é a mesma do cadastro.
LOJA = Assunto("loja", "Dados da loja", "Nome, documento, endereço e logotipo que saem no cupom.", (
    Cartao("Identificação", ("nome_fantasia", "razao_social", "cnpj", "ie", "slogan")),
    Cartao("Endereço", ("endereco", "complemento", "bairro", "cidade", "uf", "cep")),
    Cartao("Contato", ("telefone", "email")),
    Cartao("Logotipo", ("logotipo",))), palavras="cadastro empresa logo")

ASSUNTOS = (
    LOJA,
    Assunto("venda", "Venda no caixa", "Como o produto é lançado e como a conta é recebida.", (
        Cartao("Receber a conta", ("pagamento_direto", "forma_inicial_venda", "usar_desconto")),
        Cartao("Lançar produtos", ("mais_vendidos_caixa", "agrupar_itens_balcao", "balanca_lanca_direto",
                                   "permitir_venda_sem_estoque")),
        Cartao("Bandeira 2 (preço da noite)", ("bandeira2_ativa", "bandeira2_pct"))),
            palavras="pagamento enter troco balança mouse botões"),
    Assunto("turno", "Turno e fechamento", "Troca de turno, sangria e o fechamento do caixa.", (
        Cartao("Turno", ("num_turnos", "virada_dia_hora", "voltar_login_apos_fechar")),
        Cartao("Sangria", ("limite_gaveta", "sangria_horarios")),
        Cartao("Folha do fechamento", ("imprimir_fechamento_ao_trocar", "vias_fechamento")),
        Cartao("Fechamento com hora marcada", ("fechamento_horarios", "fechamento_tolerancia_min", "fechamento_travar",
                                                 "fechamento_automatico"))),
            palavras="gaveta dinheiro retirada redução z"),
    Assunto("senhas", "Senhas e autorizações", "O que o operador só faz com a senha do supervisor.", (
        Cartao("Pedir a senha do supervisor para", ("exigir_senha_cancelamento", "exigir_senha_desconto", "exigir_senha_sangria",
                                                    "exigir_senha_gaveta", "exigir_senha_comissao",
                                                    "exigir_senha_pagar_comissao")),
        Cartao("Cancelamento", ("exigir_motivo_cancelamento",))), palavras="supervisor gerente permissão bloqueio"),
    Assunto("impressao", "Cupom e impressão", "Quando o cupom sai e como ele fica no papel.", (
        Cartao("Cupom da venda", ("imprimir_cupom", "mensagem_rodape")),
        Cartao("Economia de papel", ("papel_economico", "papel_linhas_juntas"))), palavras="impressora papel recibo rodapé"),
    Assunto("aparencia", "Aparência", "A cor da loja, o fundo e o tamanho das telas.", (
        Cartao("A cara da loja", ("cor_da_casa", "tema_visual", "caixa_papel_de_parede")),
        Cartao("Tela de venda", ("caixa_tela_cheia",))),
            palavras="modo escuro claro tema cor logo fundo visual verde azul roxo rosa vermelho laranja dourado"),
    Assunto("estoque", "Estoque e custo", "A contagem do dia e os avisos sobre o custo dos produtos.", (
        Cartao("Contagem do dia", ("contagem_dia_qtd",)),
        Cartao("Margem", ("margem_minima_pct",)),), palavras="lucro preço contar inventário saldo"),
    Assunto("mesas", "Mesas e comandas", "Para quem consome no local e paga na saída.", (
        Cartao("Usar mesas", ("usar_mesas", "num_mesas", "num_comandas", "posicao_padrao")),
        Cartao("No caixa", ("painel_mesas_fixo", "painel_mostra_garotas", "pergunta_pessoas", "tempo_inatividade_min",
                            "limite_comanda")),
        Cartao("Serviço e garçom", ("cobra_servico_mesa", "cobra_servico_comanda", "servico_pct", "controle_garcom",
                                    "comissao_garcom_pct")),
        Cartao("Consumação mínima", ("consumacao_minima", "consumacao_minima_de", "consumacao_minima_ate")),
        Cartao("Comanda com crédito e rodízio", ("usar_prepago", "usar_rodizio", "valor_rodizio_pessoa"))),
            liga="usar_mesas", palavras="10% dez por cento salão"),
    Assunto("cozinha", "Cozinha e bar", "O pedido que sai na impressora de quem prepara.", (
        Cartao("Pedido para a cozinha", ("usar_cozinha_bar", "cozinha_ao_pagar")),
        Cartao("Nos relatórios", ("setor_principal_nome",))), liga="usar_cozinha_bar", palavras="lanche preparo setor"),
    Assunto("entrega", "Entrega e cardápio", "Delivery, cardápio pelo QR e pedido pelo celular.", (
        Cartao("Entrega", ("usar_delivery", "taxa_entrega_padrao")),
        Cartao("Cardápio pelo QR", ("cardapio_digital",)),
        Cartao("Pedido pelo cardápio", ("pedido_online", "pedido_online_whatsapp", "pedido_online_minimo",
                                        "pedido_online_retirada", "pedido_online_pix")),
        Cartao("Insta-BDelivery e iFood", ("instab_url", "instab_token", "integracao_ifood_estado"), avancado=True)),
            liga="usar_delivery", palavras="motoboy bairro taxa whatsapp vitrine pedido online delivery"),
    Assunto("pix", "Pix no caixa", "QR Code com o valor certo e baixa sozinha quando o cliente paga.", (
        Cartao("Pix integrado", ("pix_integrado", "pix_no_caixa", "pix_mp_token")),
        Cartao("Ajustes do QR Code", ("pix_expira_min", "pix_email_pagador"), avancado=True)),
            liga="pix_integrado", palavras="mercado pago qr code"),
    Assunto("maquininha", "Maquininha de cartão", "O valor vai do caixa para a maquininha e volta aprovado.", (
        Cartao("Mercado Pago Point", ("point_ativa", "point_terminal_id", "point_imprimir", "point_pix")),
        Cartao("Duas máquinas: uma para o Pix e outra para o cartão", ("point_pix_terminal_id", "point_mp_token"))),
            liga="point_ativa", palavras="cartão crédito débito mercado pago point tef terminal"),
    Assunto("fiscal", "Nota fiscal (NFC-e)", "Cupom fiscal eletrônico. Confirme com o contador antes de mudar.", (
        Cartao("Emissão", ("nfce_emissao", "nfce_provedor", "nfce_regime_tributario", "nfce_imprimir", "nfce_pedir_cpf")),
        Cartao("Certificado e numeração", ("nfce_certificado_arquivo", "nfce_certificado_senha", "nfce_serie",
                                           "nfce_proximo_numero_producao", "nfce_proximo_numero_homologacao")),
        Cartao("Endereço fiscal", ("nfce_cod_municipio", "nfce_endereco_numero")),
        Cartao("Impostos padrão dos produtos", ("nfce_cfop_padrao", "nfce_icms_padrao", "nfce_pis_cofins_padrao",
                                                "nfce_ibscbs_enviar", "nfce_ibscbs_cst_padrao", "nfce_ibscbs_class_padrao",
                                                "nfce_ibs_uf_aliquota", "nfce_ibs_mun_aliquota", "nfce_cbs_aliquota"),
               avancado=True),
        Cartao("Focus NFe e responsável técnico", ("nfce_token_producao", "nfce_token_homologacao", "nfce_resp_cnpj",
                                                   "nfce_resp_contato", "nfce_resp_email", "nfce_resp_fone",
                                                   "integracao_nfce_estado"), avancado=True)),
            palavras="sefaz contador cpf csosn cfop"),
    Assunto("financeiro", "Fiado e contas", "Venda a prazo para cliente e contas da loja.", (
        Cartao("Usar", ("usar_caderneta", "usar_contas")),), palavras="caderneta fiado boleto pagar receber"),
    Assunto("noite", "Garotas e portaria", "Recursos de casa noturna.", (
        Cartao("Usar", ("usar_garotas", "usar_portaria")),
        Cartao("Comissão", ("codigo_comissao", "comissao_na_linha", "comissao_em_pontos", "comissao_valor_ponto",
                            "comissao_paga_do_caixa", "imprimir_via_comissao", "codigo_consumo_garota")),
        Cartao("Shows", ("comissao_pede_shows", "show_valores")),
        Cartao("Saída da comanda", ("imprimir_saida_ao_pagar", "codigo_saida", "porteiro_ativo", "porteiro_porta")),
        Cartao("Ficha de dinheiro", ("codigo_ficha_sangria",))), liga="usar_garotas", palavras="boate porteiro consumo acerto show"),
    Assunto("quartos", "Quartos", "Tempo de cada quarto, aviso e campainha.", (
        Cartao("Usar", ("usar_quartos", "quartos_qtd", "quartos_minutos_bloco", "quartos_valor_bloco")),
        Cartao("Avisos", ("quartos_alerta_min", "quartos_tolerancia_min", "quartos_campainhas")),
        Cartao("Pela comanda", ("quartos_pela_comanda", "quartos_codigo_show", "quartos_garota_minimo"))),
            liga="usar_quartos", palavras="tempo suíte"),
    Assunto("hotel", "Hotel", "Horários da diária e contas dos hóspedes.", (
        Cartao("Usar", ("usar_hotel",)),
        Cartao("Diária", ("hotel_checkin_hora", "hotel_checkout_hora", "hotel_tolerancia_min", "hotel_alerta_min")),
        Cartao("Contas", ("hotel_conta_inicio",))), liga="usar_hotel", palavras="hóspede reserva pousada"),
    Assunto("avisos", "Avisos para o dono", "O que chega no WhatsApp e no e-mail do dono.", (
        Cartao("Para quem", ("whatsapp_dono", "email_destino")),
        Cartao("Avisar quando houver", ("whatsapp_alerta_cancelamento", "whatsapp_alerta_desconto", "whatsapp_alerta_sangria",
                                        "whatsapp_alerta_conferencia", "whatsapp_alerta_mesa", "whatsapp_alerta_expediente",
                                        "whatsapp_alerta_estoque")),
        Cartao("A partir de quanto", ("whatsapp_alerta_cancelamento_cent", "whatsapp_alerta_desconto_cent",
                                      "whatsapp_alerta_sangria_cent", "whatsapp_alerta_caixa_cent", "whatsapp_mesa_horas")),
        Cartao("Envio de e-mail", ("email_loja", "smtp_servidor"), avancado=True)),
            palavras="alerta mensagem notificação relatório"),
    Assunto("nuvem", "Nuvem e painel", "O que o dono vê e mexe pelo celular.", (
        Cartao("Pelo celular", ("painel_dono", "retaguarda_nuvem")),
        Cartao("Envio das vendas", ("sync_quase_tempo_real", "sync_lote_seg", "sync_expediente_de", "sync_expediente_ate",
                                    "sync_intervalo_seg"), avancado=True),
        Cartao("Ligação com a nuvem", ("chave_loja", "api_url", "api_token", "central_ponte_ativa", "central_caixa_id",
                                      "central_caixa_token"), avancado=True)),
            liga="painel_dono", palavras="licença sincronização internet token central"),
    Assunto("programa", "Atualização do programa", "Quando o caixa troca de versão sozinho.", (
        Cartao("Troca de versão", ("atualizacao_parado_min",)),), palavras="versão nova atualizar novidades"),
    Assunto("backup", "Backup", "Onde fica a cópia dos dados deste computador.", (
        Cartao("Cópias", ("pasta_backup", "pasta_backup_extra")),
        Cartao("Outros", ("programa_comunicacao",), avancado=True)), palavras="cópia segurança pendrive"),
)
POR_CHAVE = {a.chave: a for a in ASSUNTOS}

# chave -> (nome curto, explicação). A explicação só existe quando o nome não basta.
TEXTOS = {
    "nome_fantasia": ("Nome fantasia", "É o nome que aparece no cupom, no caixa e no painel."),
    "razao_social": ("Razão social", ""), "cnpj": ("CNPJ", ""), "ie": ("Inscrição estadual", ""),
    "slogan": ("Frase do cupom", "Sai embaixo do nome da loja."),
    "endereco": ("Endereço", ""), "complemento": ("Complemento", ""), "bairro": ("Bairro", ""), "cidade": ("Cidade", ""),
    "uf": ("UF", ""), "cep": ("CEP", ""), "telefone": ("Telefone", ""), "email": ("E-mail", ""),
    "logotipo": ("Imagem da loja", "PNG, JPG ou BMP de até 5 MB. Aparece no caixa e no cupom."),
    # venda
    "pagamento_direto": ("Receber direto no Enter", "O Enter já traz o valor da conta e, com ela paga, a venda fecha sozinha. "
                         "D, C e P trocam para débito, crédito e Pix."),
    "forma_inicial_venda": ("Forma de pagamento que começa marcada", "Quem aperta Enter sem escolher lança nela."),
    "usar_desconto": ("Permitir desconto ao fechar a conta", ""),
    "mais_vendidos_caixa": ("Botões dos mais vendidos", "Ficam ao lado da venda, para quem usa o mouse."),
    "agrupar_itens_balcao": ("Juntar produtos iguais numa linha só", "Vale na venda de balcão, para itens da mesma temperatura."),
    "balanca_lanca_direto": ("Balança lança sozinha", "O item entra na venda assim que o peso é lido, sem outro Enter."),
    "permitir_venda_sem_estoque": ("Vender mesmo sem estoque", "O estoque fica negativo e aparece para conferência."),
    "bandeira2_ativa": ("Bandeira 2 ligada agora", "Vale o preço da noite nos produtos que entram nela, e a promoção deles "
                        "fica suspensa. O dono também liga pelo painel."),
    "bandeira2_pct": ("Aumento padrão (%)", "Para o produto que não tem preço próprio da bandeira 2."),
    # turno
    "num_turnos": ("Turnos por dia", ""),
    "virada_dia_hora": ("Hora em que o dia vira", "De 0 a 23. Com 6, a venda da madrugada conta na noite anterior."),
    "voltar_login_apos_fechar": ("Pedir o operador de novo depois de fechar", "Fechou o caixa, volta para a tela de entrada."),
    "limite_gaveta": ("Avisar quando a gaveta passar de (R$)", "Lembra de fazer a sangria. 0 não avisa."),
    "sangria_horarios": ("Horários para lembrar da sangria", "Exemplo: 02:00, 04:30. Vazio não lembra."),
    "imprimir_fechamento_ao_trocar": ("Imprimir a folha ao trocar o turno", "Com o lugar da assinatura do caixa."),
    "vias_fechamento": ("Vias do fechamento", "De 1 a 3."),
    "fechamento_horarios": ("Horários de trocar o turno", "Exemplo: 08:00, 20:00. Vazio deixa sem horário."),
    "fechamento_tolerancia_min": ("Tolerância (minutos)", "Tempo que o caixa espera depois do horário. 0 vale na hora."),
    "fechamento_travar": ("Travar a venda depois da tolerância", "Desligado, o caixa só avisa."),
    "fechamento_automatico": ("Fechar sozinho no horário", "Na hora trava a venda nova e pede só o dinheiro contado, sem mostrar o "
                              "valor esperado. Horário em branco vale 08:00 e 20:00. O próximo turno não abre sozinho."),
    # senhas
    "exigir_senha_cancelamento": ("Cancelar item ou venda", ""), "exigir_senha_desconto": ("Dar desconto", ""),
    "exigir_senha_sangria": ("Fazer sangria", ""), "exigir_senha_gaveta": ("Abrir a gaveta", ""),
    "exigir_senha_comissao": ("Lançar comissão das garotas", ""),
    "exigir_senha_pagar_comissao": ("Pagar a garota", "É o acerto da comissão."),
    "exigir_motivo_cancelamento": ("Perguntar o motivo do cancelamento", ""),
    # impressão
    "imprimir_cupom": ("Imprimir cupom ao fechar a venda", ""),
    "mensagem_rodape": ("Mensagem no fim do cupom", ""),
    "papel_economico": ("Cupom compacto", "Tira molduras e linhas em branco. O conteúdo é o mesmo."),
    "papel_linhas_juntas": ("Linhas mais juntas", "Economiza cerca de 13% do papel na impressora térmica."),
    # aparência
    "cor_da_casa": ("Cor do caixa", "Pinta os botões, o total e a entrada. A logo é a de Dados da loja."),
    "tema_visual": ("Fundo das telas", ""),
    "caixa_tela_cheia": ("Abrir o caixa em tela cheia", "Ctrl+F entra e sai."),
    "caixa_papel_de_parede": ("Logotipo no fundo do caixa", "Bem claro, atrás da venda."),
    # estoque
    "contagem_dia_qtd": ("Produtos para contar por dia", "O sistema escolhe os mais suspeitos. 5 levam uns 2 minutos. 0 desliga."),
    "margem_minima_pct": ("Avisar quando a margem ficar abaixo de (%)", "Aparece depois de atualizar o custo. 0 desliga."),
    # mesas
    "usar_mesas": ("Usar mesas e comandas", "Desligado, o caixa vende só no balcão."),
    "num_mesas": ("Quantas mesas", ""), "num_comandas": ("Quantas comandas", "0 para não usar comanda."),
    "posicao_padrao": ("Número digitado sem letra é", ""),
    "painel_mesas_fixo": ("Mostrar as mesas abertas no rodapé", ""),
    "painel_mostra_garotas": ("Mostrar no rodapé as garotas com comissão a pagar", ""),
    "pergunta_pessoas": ("Perguntar quantas pessoas ao abrir a mesa", ""),
    "tempo_inatividade_min": ("Avisar mesa parada depois de (minutos)", "0 desliga."),
    "limite_comanda": ("Limite de consumo da comanda (R$)", "Ao chegar nele, só lança depois de acertar. 0 deixa sem limite."),
    "cobra_servico_mesa": ("Cobrar serviço nas mesas", ""), "cobra_servico_comanda": ("Cobrar serviço nas comandas", ""),
    "servico_pct": ("Serviço (%)", ""), "controle_garcom": ("Exigir o garçom ao fechar a mesa", ""),
    "comissao_garcom_pct": ("Comissão dos garçons (%)", "Sobre os produtos."),
    "consumacao_minima": ("Consumação mínima (R$)", "Na saída cobra o que faltar. 0 desliga."),
    "consumacao_minima_de": ("Vale a partir da comanda", "0 vale para todas."),
    "consumacao_minima_ate": ("Vale até a comanda", "0 deixa sem limite. Deixe de fora as comandas das garotas."),
    "usar_prepago": ("Comanda com crédito", "O cliente carrega antes, consome até o saldo e recebe a sobra na saída."),
    "usar_rodizio": ("Rodízio", "Preço fixo por pessoa nas mesas marcadas como rodízio."),
    "valor_rodizio_pessoa": ("Rodízio por pessoa (R$)", ""),
    # cozinha
    "usar_cozinha_bar": ("Mandar o pedido para a cozinha ou o bar", "Imprime por setor e acompanha o preparo de cada item."),
    "cozinha_ao_pagar": ("No balcão, mandar só depois de pago", "Mesa e comanda continuam mandando ao lançar."),
    "setor_principal_nome": ("Nome do setor que não é cozinha", "Vazio usa Adega, Bar ou Loja, conforme o programa."),
    # entrega
    "usar_delivery": ("Fazer entregas", "Libera o F6 no caixa, os bairros e as taxas."),
    "taxa_entrega_padrao": ("Taxa de entrega padrão (R$)", ""),
    "cardapio_digital": ("Publicar o cardápio na nuvem", "É o que abre no QR da mesa."),
    "pedido_online": ("Receber pedido pelo cardápio", "O pedido do cliente cai no caixa. Precisa da entrega e do cardápio ligados."),
    "pedido_online_whatsapp": ("WhatsApp que recebe o pedido", "Com DDD."),
    "pedido_online_minimo": ("Pedido mínimo (R$)", "0 deixa sem mínimo."),
    "pedido_online_retirada": ("Cliente pode retirar na loja", ""),
    "pedido_online_pix": ("Pagar no Pix pelo cardápio", "O pedido chega pago. Precisa do Pix integrado ligado."),
    "instab_url": ("Endereço do Insta-BDelivery", "Vazio deixa a vitrine desligada."),
    "instab_token": ("Chave da loja no Insta-BDelivery", "Criada no painel do Insta-BDelivery."),
    "integracao_ifood_estado": ("iFood", "Só preparação: ainda não recebe pedidos."),
    # pix
    "pix_integrado": ("Gerar o QR Code do Pix", "O valor já sai certo e o caixa dá baixa quando o cliente paga."),
    "pix_no_caixa": ("Mostrar o QR Code ao receber no caixa", "Desligado, só vale no pedido pelo cardápio."),
    "pix_mp_token": ("Access Token do Mercado Pago", "O de produção, da conta da loja. Vale para o Pix e para a maquininha."),
    "pix_expira_min": ("Validade do QR Code (minutos)", ""),
    "pix_email_pagador": ("E-mail usado como pagador", "O Mercado Pago exige um. Vazio usa o e-mail da loja."),
    # maquininha
    "point_ativa": ("Ligar a maquininha ao caixa", "Ao receber no cartão, o caixa pergunta: mandar para a maquininha ou só lançar "
                                                   "no sistema."),
    "point_terminal_id": ("Maquininha deste caixa", "Use Escolher a maquininha. O Access Token é o mesmo do Pix no caixa."),
    "point_pix_terminal_id": ("Máquina só para o Pix", "Use Escolher a máquina do Pix. Ela recebe na conta do Access Token que está em Pix no "
                                                       "caixa. Com ela escolhida, todo Pix do balcão vai para ela, e não para a tela."),
    "point_mp_token": ("Access Token da conta do cartão", "Só se a máquina do cartão é de outra conta do Mercado Pago. Vazio: a mesma conta "
                                                          "do Pix."),
    "point_imprimir": ("Imprimir o comprovante na maquininha", "Só nos modelos com impressora."),
    "point_pix": ("Receber também o Pix nela", "O QR Code aparece na maquininha, só nos modelos Smart. Com o Pix no caixa ligado, vale a "
                                              "tela do caixa."),
    # fiscal
    "nfce_emissao": ("Emitir cupom fiscal", ""), "nfce_provedor": ("Quem envia para a SEFAZ", ""),
    "nfce_regime_tributario": ("Regime tributário", ""),
    "nfce_imprimir": ("Imprimir quando for autorizada", ""),
    "nfce_pedir_cpf": ("Perguntar o CPF ao fechar a venda", ""),
    "nfce_certificado_arquivo": ("Certificado A1 (.pfx)", "Caminho do arquivo neste computador."),
    "nfce_certificado_senha": ("Senha do certificado", ""),
    "nfce_serie": ("Série das notas", "O padrão é 1."),
    "nfce_proximo_numero_producao": ("Próximo número", "Continue a numeração do sistema anterior."),
    "nfce_proximo_numero_homologacao": ("Próximo número no teste", ""),
    "nfce_cod_municipio": ("Código IBGE do município", "7 números. Osasco é 3534401."),
    "nfce_endereco_numero": ("Número do endereço", ""),
    "nfce_cfop_padrao": ("CFOP", ""), "nfce_icms_padrao": ("ICMS (CSOSN ou CST)", "No Simples, 102."),
    "nfce_pis_cofins_padrao": ("PIS e COFINS (CST)", "No Simples, 49."),
    "nfce_ibscbs_enviar": ("Enviar IBS e CBS também no Simples", "No regime normal vai sempre."),
    "nfce_ibscbs_cst_padrao": ("IBS/CBS: CST", ""), "nfce_ibscbs_class_padrao": ("IBS/CBS: classificação (cClassTrib)", ""),
    "nfce_ibs_uf_aliquota": ("IBS estadual (%)", "Em 2026, 0.10."),
    "nfce_ibs_mun_aliquota": ("IBS municipal (%)", "Em 2026, 0.00."),
    "nfce_cbs_aliquota": ("CBS (%)", "Em 2026, 0.90."),
    "nfce_token_producao": ("Token do Focus NFe", "Só para quem usa o provedor Focus."),
    "nfce_token_homologacao": ("Token do Focus NFe no teste", ""),
    "nfce_resp_cnpj": ("Responsável técnico: CNPJ", "A empresa que fez o programa."),
    "nfce_resp_contato": ("Responsável técnico: nome", ""), "nfce_resp_email": ("Responsável técnico: e-mail", ""),
    "nfce_resp_fone": ("Responsável técnico: telefone", ""),
    "integracao_nfce_estado": ("Preparação da NFC-e", "Só anotação: quem emite é a opção Emitir cupom fiscal."),
    # financeiro
    "usar_caderneta": ("Vender fiado (caderneta)", "Libera o F5 no caixa e o cadastro de clientes."),
    "usar_contas": ("Contas a pagar e a receber", "Com plano de contas e relatórios financeiros."),
    # noite
    "usar_garotas": ("Usar comissão das garotas", "Cadastro, comissão pelo código, shows e relatório."),
    "usar_portaria": ("Usar portaria", "Ticket de saída com o cupom e código para liberar comanda sem consumo."),
    "codigo_comissao": ("Código que lança a comissão", "Digitado no caixa. Vazio desliga."),
    "comissao_na_linha": ("Acertar a comissão na própria tela do caixa", "Desligado, abre janelas."),
    "comissao_em_pontos": ("Mostrar a comissão em pontos", "0,1, 0,2 e assim por diante, em vez de reais."),
    "comissao_valor_ponto": ("Valor de cada 0,1 ponto (R$)", ""),
    "comissao_paga_do_caixa": ("Pagamento da comissão sai da gaveta", "Já vem marcado como sangria."),
    "imprimir_via_comissao": ("Imprimir a via da garota a cada comissão", ""),
    "codigo_consumo_garota": ("Código da bebida que a garota consumiu", "Só números. É descontada no acerto. Vazio desliga."),
    "comissao_pede_shows": ("Perguntar quantos shows ela fez no acerto", ""),
    "show_valores": ("Valores do show (R$)", "Separe por ponto e vírgula. Exemplo: 50;60."),
    "imprimir_saida_ao_pagar": ("Imprimir o ticket de saída ao pagar", ""),
    "codigo_saida": ("Código que libera a saída sem consumo", "Imprime o comprovante. Vazio desliga."),
    "porteiro_ativo": ("Porteiro no celular", "Página no Wi-Fi da casa para ver se a comanda ainda deve. O PIN fica no menu "
                       "Porteiro no celular."),
    "porteiro_porta": ("Porta da página do porteiro", "De 1024 a 65535."),
    "codigo_ficha_sangria": ("Código da ficha de dinheiro", "Entrega dinheiro como ficha na comanda e já faz a sangria. Vazio "
                             "desliga."),
    # quartos
    "usar_quartos": ("Contar o tempo dos quartos", "O cliente paga antes no caixa e o aviso aparece quando acaba."),
    "quartos_qtd": ("Quantos quartos", ""), "quartos_minutos_bloco": ("Minutos de cada tempo", ""),
    "quartos_valor_bloco": ("Valor de cada tempo (R$)", "Só aparece na tela."),
    "quartos_alerta_min": ("Avisar antes de acabar (minutos)", ""),
    "quartos_tolerancia_min": ("Tolerância antes de cobrar o excedente (minutos)", ""),
    "quartos_campainhas": ("Campainhas", "Quarto e endereço do aparelho. Exemplo: 1=192.168.0.51; 2=192.168.0.52."),
    "quartos_pela_comanda": ("Lançar o quarto na comanda do cliente", "O tempo começa quando ele paga. Desligado, o tempo é "
                             "marcado à mão."),
    "quartos_codigo_show": ("Código do produto do show", "O preço dele é o valor de cada tempo. Exemplo: 33."),
    "quartos_garota_minimo": ("Número a partir do qual é garota", "Abaixo disso, o número digitado na conta é produto."),
    # hotel
    "usar_hotel": ("Usar a recepção do hotel", "Reservas, diárias, entrada e saída, limpeza e ficha dos hóspedes."),
    "hotel_checkin_hora": ("Hora da entrada", "Exemplo: 14:00."), "hotel_checkout_hora": ("Hora da saída", "Exemplo: 12:00."),
    "hotel_tolerancia_min": ("Tolerância na saída (minutos)", "Depois dela avisa o atraso ou cobra a hora."),
    "hotel_alerta_min": ("Avisar antes de acabar o período (minutos)", ""),
    "hotel_conta_inicio": ("Número da primeira conta", "As estadias usam comandas a partir dela."),
    # avisos
    "whatsapp_dono": ("WhatsApp do dono", "Com DDD. Separe por vírgula se for mais de um."),
    "email_destino": ("E-mail que recebe os relatórios", ""),
    "whatsapp_alerta_cancelamento": ("Cancelamento", ""), "whatsapp_alerta_desconto": ("Desconto", ""),
    "whatsapp_alerta_sangria": ("Sangria", ""),
    "whatsapp_alerta_conferencia": ("Diferença no fechamento do caixa", ""),
    "whatsapp_alerta_mesa": ("Mesa ou comanda aberta demais", ""),
    "whatsapp_alerta_expediente": ("Caixa aberto fora do horário", ""), "whatsapp_alerta_estoque": ("Estoque baixo", ""),
    "whatsapp_alerta_cancelamento_cent": ("Cancelamento a partir de", "Em centavos: 5000 é R$ 50,00. 0 desliga."),
    "whatsapp_alerta_desconto_cent": ("Desconto a partir de", "Em centavos. 0 desliga."),
    "whatsapp_alerta_sangria_cent": ("Sangria a partir de", "Em centavos. 0 desliga."),
    "whatsapp_alerta_caixa_cent": ("Ignorar diferença de caixa até", "Em centavos: 500 é R$ 5,00."),
    "whatsapp_mesa_horas": ("Mesa aberta há mais de (horas)", "0 desliga."),
    "email_loja": ("E-mail da loja que envia", ""), "smtp_servidor": ("Servidor de e-mail", ""),
    # nuvem
    "painel_dono": ("Painel do dono no celular", "Envia vendas, caixa e estoque para o dono acompanhar."),
    "retaguarda_nuvem": ("Deixar mexer na loja de longe", "O dono e o fornecedor alteram cadastros, estoque, contas e "
                         "configurações pela internet. Precisa do painel do dono ligado."),
    "atualizacao_parado_min": ("Atualizar com o caixa parado há (minutos)", "Sem venda aberta e sem ninguém mexendo, o programa avisa, "
                               "troca de versão em segundos e volta. 0 só atualiza na tela de entrada ou com o turno fechado."),
    "sync_quase_tempo_real": ("Enviar sozinho com o programa aberto", ""),
    "sync_lote_seg": ("Enviar a cada (segundos)", "De 60 a 3600. 900 são 15 minutos."),
    "sync_expediente_de": ("Contato só a partir de", "Exemplo: 18:00. Vazio vale o dia inteiro."),
    "sync_expediente_ate": ("Contato só até", "Exemplo: 06:00. Vazio vale o dia inteiro."),
    "sync_intervalo_seg": ("Espera depois de uma falha (segundos)", "De 5 a 3600."),
    "chave_loja": ("Código da loja", "Vem no código de instalação."), "api_url": ("Endereço da nuvem", ""),
    "api_token": ("Token da nuvem", "Vazio mantém o que está salvo."),
    "central_ponte_ativa": ("Buscar a licença na central", "E avisar o fornecedor que este caixa está funcionando."),
    "central_caixa_id": ("Número deste caixa na central", "Passe ao fornecedor."),
    "central_caixa_token": ("Token do caixa", "Quem entrega é o fornecedor. Não é o token da nuvem."),
    # backup
    "pasta_backup": ("Pasta do backup", "Vazio usa a pasta Backup do sistema."),
    "pasta_backup_extra": ("Cópia extra", "Pendrive, outro disco ou pasta de rede. Vazio deixa sem cópia extra."),
    "programa_comunicacao": ("Programa de comunicação", "Caminho do executável."),
}

_ONDE = {chave: (assunto, cartao) for assunto in ASSUNTOS for cartao in assunto.cartoes for chave in cartao.chaves}


def onde(chave: str) -> tuple:
    """(assunto, cartão) de uma opção; (None, None) para chave que a tela não mostra."""
    return _ONDE.get(chave, (None, None))


def textos(chave: str, rotulo: str = "") -> tuple:
    """(nome curto, explicação); sem texto próprio, vale o rótulo do controlador."""
    return TEXTOS.get(chave, (rotulo or chave, ""))


def publico(campo: tuple) -> dict:
    """O que a retaguarda da nuvem precisa para mostrar a opção no lugar certo (campo = tupla de CAMPOS_CONFIG)."""
    assunto, cartao = onde(campo[0])
    curto, ajuda = textos(campo[0], campo[1])
    if assunto is None:
        return {"curto": curto, "ajuda": ajuda}
    return {"curto": curto, "ajuda": ajuda, "assunto": assunto.chave, "cartao": cartao.titulo, "avancado": cartao.avancado}
