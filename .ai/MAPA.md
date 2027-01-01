# Mapa do repositório

O repositório gera dois programas Windows: **WillPDV** (o PDV do cliente) e **WillPDV Licenças**
(gerador de licenças, só do fornecedor). Python + SQLite local; interface do PDV só em Qt (PySide6); o gerador de licenças segue em Tkinter.
PostgreSQL fica na nuvem, sem dependência de internet para vender no caixa.

## Pontos de entrada

| Comando | O que abre |
|---|---|
| `python -m src.app` | PDV (`--sync`: segundo plano com a nuvem; `--autoteste`: autoteste). Configurações > Nuvem > `sync_quase_tempo_real` olha a fila na própria aplicação; o lote sobe a cada `sync_lote_seg` (padrão 900 s) (`ServicoSincronizacao`, `src/sync/sincronizador.py`, `src/sync/ociosidade.py`). Fechamento de turno, o botão do celular e uma alteração da retaguarda enviam na hora. O aviso da retaguarda fica só na memória do Render: no boot a nuvem rearma o das alterações ainda pendentes, e a primeira pergunta de cada token depois do deploy olha a loja uma vez. Com o porteiro ligado, a página do celular sobe na rede do caixa e o retrato das comandas abertas vai no mesmo lote |
| `/cozinha/` no caixa principal (porta padrão 8766) | Cozinha web local com PIN; configure em Cozinha/Bar > Tablet / TV; `src/cozinha/` |
| Servidor da loja (TCP e UDP 8770, Will Adega) | Caixas com banco próprio que somam o estoque pela rede local; menu Servidor da loja; `src/loja/`, `docs/SERVIDOR_DA_LOJA.md` |
| `/vender/` no Will Adega (porta padrão 8768) | Venda no celular e tablet pelo Wi-Fi: Pix no aparelho, o resto na fila do caixa (`movel_vendas`); câmera, estoque com senha de supervisor e cozinha com comanda; https na porta seguinte; menu Celular e tablet; `src/movel/`, `docs/CELULAR.md` |
| `/totem/` no Will Restaurante (porta padrão 8767) | Autoatendimento e funcionário (PWA no Wi-Fi); combos do caixa; categorias na ordem lanches, bebidas e diversos; comanda no caixa e cozinha na USB; menu Autoatendimento; `src/totem/` |
| `python -m src.app --edicao willrestaurante` | Will Restaurante: hamburgueria, pizzaria, à la carte e rodízio; guia `docs/WILL_RESTAURANTE.md` |
| `python -m src.app --edicao willhotel` | Will Hotel: hotel e pousada (diárias e uso por horas); guia `docs/WILL_HOTEL.md` |
| `python -m src.app --edicao willadega` | Edição Will Adega (adega); `iniciar_will_adega.bat` no Windows |
| `python -m src.app --edicao willvariedades` | Will Variedades: loja de eletrônicos, utilidades e presentes (balcão, catálogo próprio, etiqueta com código de barras); `iniciar_will_variedades.bat`; guia `docs/WILL_VARIEDADES.md` |
| `python -m src.app --autoteste-qt [arquivo]` | Mesmo autoteste Qt (alias de `--autoteste`) |
| `python -m src.app --homologacao [arquivo.json]` | Cinco cenários de recuperação em banco fictício descartável; sem rede ou hardware |
| `python -m licenciador.app` | Gerador de licenças |
| `python -m licenciador.app --central` | Central Telegram do fornecedor: configuração local e bot; somente no PC exclusivo |
| `python -m licenciador.central_cli` | Administração local da central (subcomando obrigatório; `--help` lista opções) |
| `python -m tools.gerar_licenca` | Licenças pela linha de comando (`novo-par`, `emitir`, `ver`) |
| `python -m uvicorn backend.main:app` | API da nuvem |
| `/central/` na API da nuvem | Central web exclusiva do fornecedor: lojas, cobranças, emissão, suporte e atualizações; `backend/central_fornecedor.py`, `backend/licencas_fornecedor.py` e `backend/central_web/`. Guia `docs/CENTRAL_FORNECEDOR.md` |
| `apps/mac-painel/` e `apps/windows-central/` | Apps de computador: Will Painel para Mac (abre `/painel/`, Swift + WKWebView, `.dmg`) e Central WB para Windows (abre `/central/`, C# + WebView2, Inno Setup). Montados e publicados por `.github/workflows/apps-desktop.yml` (Releases `app-mac-painel` e `app-windows-central` do willpdv-downloads); não seguem a versão do caixa |
| `python scripts/ver_erros_caixa.py` | Erros do caixa já na nuvem (`PDV_API_URL`+`PDV_API_TOKEN` ou `PDV_NUVEM_DB_URL`; não imprime segredo) |
| `python -m backend.lojas` / `backend.atualizacoes` | Lojas, assinatura e versões na nuvem |
| `python -m backend.lojas cobranca` | Assinatura mensal, boleto/Pix, reenvio e conciliação no Mercado Pago |
| `python -m backend.lojas painel LOJA [senha]` | Senha do painel do dono no celular (app em `/painel/` da nuvem); o dono também a troca no PDV (Configurações > Nuvem) |
| `python -m backend.lojas limpar-painel` | Apaga já o que passou da retenção do painel (vendas > 120 dias, sessões vencidas, caixas parados); a nuvem também faz sozinha |
| `python -m tools.gerar_icones_painel` | Ícones PNG da PWA do painel (só biblioteca padrão) |
| `python build_pdv.py` / `build_licenciador.py` | Executável (Nuitka compila `src/` via `tools/compilar_nuitka.py`, depois PyInstaller) e instalador (Inno Setup); `build_pdv.py --edicao willadega` gera o Will Adega; `--sem-nuitka` só em emergência |

## Pastas

| Pasta | O que tem |
|---|---|
| `src/core/` | Dinheiro e datas (`formatacao.py`), licença Ed25519 (`licenca.py`, `ed25519.py`), senhas (`seguranca.py`), erros de negócio (`erros.py`), comanda e mesa (`posicao.py`), log (`registro.py`), base dos relatórios (`relatorio.py`), instância única (`instancia.py`) |
| `src/database/` | `esquema.py` (tabelas, migrações e histórico de produtos separado do catálogo), `conexao.py`, `protecao.py` (integridade e backup), `sementes.py` (dados iniciais), `rede.py` (vários caixas na mesma loja: principal atende os adicionais pela rede; tela em `ui_qt/rede_caixas.py`; guia `docs/VARIOS_CAIXAS.md`) |
| `src/controllers/` | Regras de negócio, um arquivo por assunto (lista abaixo) |
| `src/ui_qt/` | Interface do PDV em PySide6/Qt: login, caixa, cadastros, estoque operacional, relatórios, configurações, máquinas, acessos, Telegram e utilitários; escopo em `docs/INTERFACE_QT.md` |
| `src/hardware/` | Impressora térmica ESC/POS e gaveta, balança, logotipo no cupom, impressoras do Windows |
| `src/sync/` | `sincronizador.py`, `licenca_nuvem.py`, `atualizacoes.py` (aviso de versão), `ponte.py` (credencial individual, licença, contato técnico e pedido de renovação), `painel_envio.py` (vendas e retrato de cada caixa para o painel do dono; troca da senha do painel), `cardapio_envio.py` (catálogo do cardápio digital e configuração do pedido online), `pedidos_online.py` (caixa busca/aceita/recusa pedidos) |
| `src/atualizacao/` | Manifesto assinado e o cliente que baixa e instala em silêncio (`manifesto.py`, `cliente.py`). Guia `docs/ATUALIZACAO.md` |
| Atualização sem administrador (tarefa do SISTEMA, pedido em ProgramData) | `src/atualizacao/tarefa.py`, `instalador/tarefa_atualizacao.ps1`, `--aplicar-atualizacao` em `src/app.py`; guia `docs/ATUALIZACAO.md` |
| NFC-e (Will Fiscal, Focus NFe) | `src/fiscal/` (nfce, focus, danfe, servico, ncm = sugestão de NCM no cadastro), `src/controllers/fiscal_controller.py`, tela `src/ui_qt/notas_fiscais.py`; guia `docs/NFCE.md`; testes `tests/test_nfce.py`. Emissão própria (SEFAZ-SP direto): `src/fiscal/sefaz/`, guia `docs/NFCE_PROPRIA.md`, testes `tests/test_nfce_sefaz.py` (schemas em `tests/dados/xsd_nfe/`) |
| Pix integrado (QR Code com valor, baixa automática; Mercado Pago) | `src/pagamentos/mercadopago_pix.py`, `src/controllers/pix_controller.py`, `src/ui_qt/pix.py`, `receber` em `src/ui_qt/caixa.py`; guia `docs/PIX.md`; testes `tests/test_pix.py` |
| Proteger o código (repositório privado, downloads em repositório público, runner Windows no PC do dono) | `docs/PROTEGER_CODIGO.md`; variáveis `RUNNER_PC` e `DOWNLOADS_REPO` e segredo `DOWNLOADS_TOKEN` nos workflows; teste `tests/test_ci_protecao.py` |
| `src/porteiro/` | Página do porteiro no celular: lista das comandas abertas (sem a da garota) e consulta por número no caixa (`/porteiro`, Wi-Fi); o retrato vai para a nuvem (`nuvem_envio.py`, 4G). A mesma página em `backend/porteiro.py` |
| `src/cardapio/` | Preço público do cardápio e a folha A4 dos QR (`preco.py`, `folha.py`). A tela Qt é `ui_qt/cardapio_qr.py` |
| `licenciador/` | `nucleo.py` (regras), `tela.py` (janela), `app.py`, `autoteste.py`; central própria em `central.py` (SQLite/emissão/ponte), `central_bot.py`, `central_cli.py`, `central_tela.py` |
| `backend/` | FastAPI: `main.py` (rotas), `ponte.py` (central técnica, caixas aprovados e entrega de licenças assinadas), `lojas.py`, `atualizacoes.py`, `database.py`, `cobranca_mercadopago.py` (Pix, Checkout Pro, webhook e varredura no próprio processo), `painel.py` e `painel_web/` (painel do dono em `/painel/`; aba Relatórios em `GET /v1/painel/lucro`; rede em `grupos.py`, link `/painel/?grupo=CHAVE`), `cardapio.py` e `cardapio_web/` (cardápio em `/cardapio/`; pedido online do Will Adega em `pedido_online.py`), `site.py` e `site_web/` (site de vendas em `/` e `/site`, domínio `https://willpdv.com.br`; preços em `site_precos.py`; termos em `/site/termos`; privacidade em `/site/privacidade`; `robots.txt` e `sitemap.xml`; página pública no host `*.onrender.com` responde 301 para o domínio; checkout em `site_checkout.py`: `POST /v1/pagamentos/checkout`, webhook `/v1/pagamentos/webhook`, retornos `/site/obrigado`, `/site/pagamento-pendente` e `/site/pagamento-falhou`; `PUBLIC_BASE_URL` troca a origem, senão vale o domínio); WhatsApp Business em `whatsapp.py` (`/v1/whatsapp/webhook` grava e, com `WHATSAPP_NOTIFY_URL` e `WHATSAPP_NOTIFY_TOKEN`, avisa um webhook sem o texto; Conversas na central `/central/`, guia `docs/WHATSAPP_WEBHOOK.md`) |
| `tools/` | `gerar_licenca.py`, `gerar_logos.py`, `videos_tutoriais.py` (vídeos de tutorial com as telas reais), `capturar_telas.py` (foto de todas as telas para revisão visual; `--largura/--altura` simulam o monitor e `--conferir` lista o que ficou cortado), `conferir_telas.py` (o medidor: texto cortado, campo fora da janela, rolagem de lado), `verificar.py` (verificação antes do commit; skill `.claude/skills/verify`, lista `REVIEW.md`), `esp32_campainha/main.py` (MicroPython da campainha dos quartos; nada disso vai no instalador do PDV) |
| `instalador/` | Scripts Inno Setup (`WillPDV.iss`, `WillLicencas.iss`, `WillAdega.iss`, `WillRestaurante.iss`, `WillHotel.iss`) e imagens (`willadega-*`: marca da edição adega) |
| `tests/` | Um `test_*.py` por assunto; `base.py` (banco em memória, relógio controlável); `ui_robo.py` (robô das janelas modais) |
| `docs/` | Guias por assunto (lista abaixo) |
| `.github/workflows/` | `testes.yml` (suíte), `build-windows.yml` (instaladores e pacotes assinados das cinco edições, mais `WillPDV Licenças` opcional), `apps-desktop.yml` (apps Mac/Windows) e `nuvem-deploy.yml` (testa a nuvem e aciona o deploy no Render) |

## Onde fica cada regra (`src/controllers/`)

| Assunto | Arquivo |
|---|---|
| Cozinha web local e configuração Qt | `src/cozinha/{servidor,servico}.py`, `src/cozinha/web/`, `ui_qt/cozinha_web.py` |
| Pedido online de mesa (v49), deduplicação e ACK | `controllers/pedido_mesa_controller.py`; tabela `pedidos_mesa_importados` |
| Insta-BDelivery (vitrine de delivery com IA): catálogo sobe e pedido de entrega/retirada desce, ao lado do canal da nuvem | `sync/insta_bdelivery.py` (endereço, chave, `id` negativo), `sync/pedidos_online.py` (`fontes`, `consultar_fontes`, `_destino`), `sync/cardapio_envio.py` (`enviar_insta`); `docs/INSTA_BDELIVERY.md` |
| Adicionais por produto e retrato por item (v48) | `core/opcoes_produto.py`, `controllers/opcoes_produto_controller.py`, `ui_qt/opcoes_produto.py` |
| Venda, itens, pagamento, mesas e comandas | `caixa_controller.py` |
| Produtos prontos (adega e variedades) | `catalogo.py` (`CATALOGOS`), dados em `catalogo_variedades.py`; tela `ui_qt/catalogo.py` |
| Etiqueta com código de barras próprio (EAN-13 `200...`), folha A4 ou rolo em HTML | `etiqueta_controller.py`, `ui_qt/etiquetas.py` |
| Divisão por itens e cálculo de totais (auxiliares do CaixaController) | `caixa_divisao.py`, `caixa_totais.py` |
| Custo congelado e rateio analítico de devoluções | `custos_venda.py`; fila imutável em `src/sync/devolucoes_envio.py` |
| Envio por mudança, batimento leve e estado da fila | `src/sync/painel_ritmo.py`, `painel_status.py`; indicador em `ui_qt/estado_nuvem.py` |
| Ledger e resumo de devoluções na nuvem | `backend/painel_devolucoes.py` |
| Ler retratos e vendas na nuvem sem baixar de novo o que não mudou (o banco limita os dados que saem) | `backend/leitura_economica.py`; usar no lugar de `db.query(PainelCaixa)` e de ler `PainelVenda.dados`; testes `tests/test_leitura_economica.py` |
| Verificador automático independente da sincronização | `src/atualizacao/servico.py`, iniciado por `ui_qt/app.py`; consulta HTTP padrão e trava por banco em `atualizacao/cliente.py`; testes `test_servico_atualizacao.py` |
| Retomada e recuperação da atualização | `src/atualizacao/cliente.py`, `src/app.py`, `instalador/*.iss`; regressão em `tests/test_retomada_atualizacao.py` e execução real de cmd/descendentes no Windows em `tests/test_atualizacao_cmd_windows.py` |
| Troca rápida da versão (preparar com o caixa vendendo, trocar em segundos, voltar) e central de atualizações | `src/atualizacao/rapida.py`, `cliente.py` (`_avancar_preparo`, `voltar_se_pedido`, regra da tela de entrada), `backend/atualizacao_remota.py` (liberação, piloto, recolher); guia `docs/ATUALIZACAO.md` |
| O que mudou em cada versão (fonte única para caixa, painel, central e notas do pacote) e troca com o caixa parado, mesmo com alguém logado | textos `src/core/novidades.py`; tela `ui_qt/novidades.py`; `ui_qt/hora_de_atualizar.py` (aviso com contagem) com as regras em `atualizacao/cliente.py` (`hora_de_trocar`, `registrar_versao`); tempo parado do Windows `hardware/ociosidade.py` |
| Publicação de atualização assinada das cinco edições | `.github/workflows/build-windows.yml` (`edicao`, `liberar_todas`, `gerar_licenciador`), `tools/publicar_atualizacao.py` (`--liberar`), `src/atualizacao/manifesto.py`, `backend/atualizacao_remota.py`; guia `docs/ATUALIZACAO.md` |
| Verificação do commit publicado | `tools/verificar_nuvem.py`, rota pública `/v1/versao`; guia `docs/ENTREGA_1_10.md` |
| Cartões de mesas, comandas, garotas e balcão no caixa (visual da boate) | modelo `mesas_modelo.py` (`montar_tiles`); desenho e teclado em `ui_qt/painel_mesas.py`; ligação em `ui_qt/caixa.py` (`carregar_mesas`) |
| Turno, numeração de cupom, fechamento | `turno_controller.py`, `conferencia_turno.py` |
| Edição do programa (WillPDV ou Will Adega/adega): marca, pasta de dados, perfil fixo, opções escondidas | `src/core/edicao.py` (`ocultas_na_loja`: o que a loja não tem não aparece no caixa, na retaguarda da nuvem nem no copiloto); usada em `ui_qt/app.py`, `ui_qt/configuracoes.py`, `config_controller.salvar_config`, `retaguarda_controller._config_publica`, `backend/retaguarda.py` (`config_da_edicao`), `database/conexao.py` |
| Sinal do Qt ligado a método de classe comum (falha do PySide com o Nuitka que solta a função) | `ui_qt/sinais.py` (`ligar_metodo`, conferência usada pelo `--autoteste-qt`); regra e varredura em `tests/test_qt_sinais.py` |
| Suporte remoto (RustDesk): abrir, ler o ID e mandar para a central | `src/core/suporte_remoto.py`, `utilitario_controller.py`, `ui_qt/utilitarios.py`; o ID sobe em `sync/painel_envio.py` e aparece no suporte da central; testes `tests/test_suporte_remoto.py` |
| Telas que cabem em monitor pequeno (ajuste de janela, colunas, títulos em linhas, linha de botões que quebra) | `ui_qt/tema.py` (`ajustar_janela`, `tirar_rolagem_de_lado`, `LinhaFluida`); caixa em `ui_qt/caixa.py` (`_acomodar_itens`, `RotuloAdaptavel`); testes `tests/test_qt_telas_cabem.py` |
| Tabela das telas: toda grade nasce de `Grade`, que não deixa o Qt medir as colunas a cada célula ao recarregar aberta | `ui_qt/grade.py`; `tema.ajustar_tabelas` solta as colunas antes de decidir; testes `tests/test_grade.py` (recusam `QTableWidget(` solto em `src/`) |
| Tela cheia do caixa (Ctrl+F, config `caixa_tela_cheia`) | `ui_qt/caixa.py` (`aplicar_tela_cheia`), `ui_qt/app.py` (`abrir_caixa`) |
| Relógio no topo do caixa (hora, segundos, dia e data) | `ui_qt/relogio.py` (`RelogioCaixa`); estilos `relogio_*` em `ui_qt/caixa.py` |
| Troca de turno no modelo clássico (maquininha, gaveta, confirmação, resumo sobra/falta) | `ui_qt/caixa.py` (`ir_para_fechamento`), `ui_qt/fechamento_turno.py` (`DialogoMaquininha`, `PainelFechamento`) |
| Conferência por forma e justificativa | `ui_qt/fechamento.py`; contrato em `docs/FECHAMENTO_EXPLICATIVO.md` |
| Devolução por cupom e troca auditadas | API única em `caixa_controller.py`, ledger em `devolucoes_controller.py`; `ui_qt/devolucoes.py`; `docs/DEVOLUCOES.md` |
| Comissão das garotas | `comissao_controller.py`, `relatorio_comissoes.py` |
| Estoque (baixa, estorno, composição) | `estoque_controller.py` |
| Reposição por giro de 30 dias, cobertura de 7 dias e etiquetas | `estoque_controller.py`, `etiqueta_controller.py`; telas de estoque e etiquetas Qt |
| Retornáveis por cliente (sem caução automática) | `retornaveis_controller.py`; `ui_qt/retornaveis.py` |
| Promoções e simulação de faixas sem acumular | `promocoes_controller.py`, regras em `produto_controller.py`; `ui_qt/promocoes.py` |
| Alertas operacionais e painel do dono | `alertas_controller.py`; `ui_qt/alertas.py`; WhatsApp em `src/whatsapp/` |
| Produtos e importação por planilha | `produto_controller.py`, `importacao_produtos.py`; produtos prontos de adega em `catalogo.py` (tela `ui_qt/catalogo.py`) |
| Cadastros e entidades | `cadastro_controller.py`, `entidades.py` |
| Operadores e níveis de acesso | `acesso_controller.py` |
| Vendas de um horário por e-mail, em PDF, quando o horário fecha (a noite, das 20h às 8h, ou os dois períodos do dia, um PDF a cada troca de caixa) | nuvem `backend/relatorio_horario.py` (tabela `relatorios_horario`; disparo no middleware de `backend/main.py`; rotas `/v1/painel/relatorio-horario` em `backend/painel.py`; pede o envio ao caixa por `backend/memoria_nuvem.py`) e `backend/pdf_relatorio.py` (PDF sem biblioteca); tela na aba Relatórios de `backend/painel_web`; testes `tests/test_relatorio_horario.py` |
| Fechamento por horário (turno tem de ser trocado às 08:00 e às 20:00: aviso, tolerância e trava da venda nova) | regra em `turno_controller.py` (`horarios_de_fechamento`, `primeiro_fechamento`, `TurnoController.fechamento_do_horario`) e a trava em `caixa_controller.py` (`_conferir_fechamento_do_horario`, em `adicionar_item`); configurações `fechamento_horarios`, `fechamento_tolerancia_min`, `fechamento_travar` (e `fechamento_desde`, gravada ao ligar); tela em `src/ui_qt/caixa.py` (`atualizar_aviso_fechamento`, `_fechamento_trava_a_venda`); o relatório diário da nuvem espera o dia que vira às 8h fechar (`backend/relatorio_diario.py`, `espera_do_dia`); testes `tests/test_fechamento_horario.py`, `tests/test_qt_fechamento_horario.py` |
| Fechamento automático (EA-SUPERACOES e EA-SUPERACOES2: às 08:00 e às 20:00, fuso America/Sao_Paulo, contagem cega; o próximo turno abre na mão) | `turno_controller.py` (`fechamento_automatico`, `fechar_no_horario`, `aplicar_fechamento_automatico`, `agora_da_loja`); config `fechamento_automatico` (horários vazios = 08:00, 20:00); tela `ui_qt/caixa.py` (`_oferecer_fechamento_automatico`); a nuvem recebe o mesmo fechamento de sempre (`painel_envio`); guia em `docs/ADEGA.md`; testes `tests/test_fechamento_automatico.py`, `tests/test_qt_fechamento_automatico.py` |
| Configurações da loja | `config_controller.py` (padrões em `CONFIG_PADRAO`, `src/database/sementes.py`) |
| Caderneta (venda a prazo) e contas | `caderneta_controller.py`, `contas_controller.py` |
| Entrega | `entrega_controller.py` |
| Preparação de iFood e NFC-e SP (sem operação) | `integracoes_controller.py`; campos em `config_controller.py`, padrões em `sementes.py`; pendências em Configurações Qt |
| Módulos de operação configuráveis (Configurações > Módulos: liga/desliga por tipo de negócio) | convenção em `config_controller.py` (`MODULOS_OPCIONAIS`); ver `docs/ESPECIFICACAO.md` |
| Retaguarda na nuvem (dono e fornecedor alteram cadastros, estoque, contas e configurações; o caixa aplica) | caixa `retaguarda_controller.py`, `src/sync/retaguarda.py`; nuvem `backend/retaguarda.py`; página `backend/retaguarda_web/` em `/retaguarda/`; guia `docs/RETAGUARDA.md` |
| Importar planilha no painel (CSV/Excel, prévia, token do assistente) | nuvem `backend/importacao_painel.py` (`POST /v1/painel/importacao`); botão na aba Produtos de `backend/painel_web/`; mesma leitura em `src/controllers/importacao_produtos.py`; o caixa aplica `produtos.importar` / `produtos.desfazer` |
| Copiloto (IA que conversa, responde vendas e caixa e propõe alterações confirmadas na tela; Claude e Gemini, escolhidos na tela) | guia `docs/COPILOTO.md`; nuvem `backend/copiloto.py` (conversa, propostas, rotas), `backend/copiloto_gemini.py` (adaptador do Gemini e transcrição de áudio), `backend/copiloto_cadastros.py` (cadastros, configurações, contas a pagar), `backend/copiloto_caixa.py` (vendas hora a hora, cupons, turno, fechamentos, sangrias, comandas) e `backend/copiloto_conversas.py` (conversas guardadas); widget `backend/copiloto_web/` em `/copiloto/` (central, retaguarda, painel do dono); caixa `src/ui_qt/copiloto.py` (janela, permissão do operador), `src/ui_qt/copiloto_texto.py` (texto formatado) e `src/sync/copiloto.py` (botão no cabeçalho da Visão geral) |
| Fechamento de caixa guardado na nuvem e avisado por e-mail na hora (folha, detalhes do turno, PDF); relatório diário por e-mail | nuvem `backend/fechamentos.py` (tabelas `painel_fechamentos`, `fechamentos_avisos`; chamado pelo envio em `backend/painel.py`) e `backend/relatorio_diario.py`; e-mail com anexo em `backend/cobranca_mercadopago.py`; tela na aba Relatórios de `backend/painel_web`; caixa manda a folha da impressora por `src/sync/folhas_fechamento.py` (chamado em `painel_envio.enviar`); testes `tests/test_fechamentos_nuvem.py`, `tests/test_folhas_fechamento.py`, `tests/test_relatorio_diario.py` |
| Reimprimir a folha de um turno fechado e forma de pagamento que começa marcada (`forma_inicial_venda`: dinheiro, primeira da lista ou nenhuma) | `ui_qt/caixa.py` (`reimprimir_fechamento`, `_forma_padrao`, `_dica_formas`), `impressao_controller.reimpressao_fechamento`, `turno_controller.fechados_recentes`, `config_controller.py`; testes `tests/test_qt_forma_inicial.py` |
| Contagem de estoque pelo celular (câmera lê o código de barras; não cadastrado vai para o copiloto) | nuvem `backend/retaguarda.py` (`.../retaguarda/contagem`), página `backend/retaguarda_web/app.js` (`telaContagem`); teste `tests/test_retaguarda_contagem.py` |
| Código de barras próprio gerado pela retaguarda (igual em todos os caixas da rede) e catálogo para bipar | nuvem `backend/codigos_proprios.py`, página `backend/retaguarda_web/codigos.js` e `@media print` no `estilo.css`; teste `tests/test_codigos_proprios.py` |
| Vendas do caderno (planilha de vendas antigas, sem turno/estoque/NFC-e) | nuvem `backend/vendas_caderno.py` (`POST .../retaguarda/caderno/planilha`); tela "Vendas do caderno" em `backend/retaguarda_web/app.js`; caixa `retaguarda_controller._vendas_caderno` → `CaixaController.registrar_venda_caderno` (`vendas.origem = 'caderno'`) |
| Relatórios e cadastros em lote do painel (ABC, operadores, estoque, reajuste, token `wpdv_`) | nuvem `backend/gestao_painel.py` (`/v1/painel/gestao`); aba Relatórios e retaguarda Produtos; guia `docs/api-assistente.md` |
| Dono com várias lojas no mesmo painel (grupo de lojas) | nuvem `backend/painel_lojas.py` (tabela `painel_grupos`); página `backend/painel_web` (bloco "Minhas lojas" na aba Hoje); `tests/test_painel_varias_lojas.py` |
| Notas de compra enviadas pelo dono (painel -> nuvem -> caixa) | nuvem `backend/notas_dono.py`; caixa `src/sync/notas_dono.py`, `notas_dono_controller.py`, `ui_qt/notas_dono.py`; página `backend/painel_web` (aba Produtos) |
| Senha de gerente esquecida (pedido do caixa, liberação assinada pelo fornecedor) | `src/core/recuperacao_senha.py`; nuvem `backend/recuperacao_senha.py` e rota em `central_fornecedor.py`; tela `ui_qt/esqueci_senha.py`; `tools/gerar_licenca.py recuperar-senha` |
| Papel econômico (cupom e fechamento compactos, linhas mais juntas na térmica) | `src/core/fita.py`, `impressao_controller.enviar`, `hardware/impressora_termica.py` (`espacamento`) |
| Cara da loja no caixa: cor tirada da logo ou escolhida, logo na entrada, no menu, no topo e no fundo da venda | `src/core/visual_da_casa.py` (o que as telas perguntam), `src/core/cores_da_casa.py` (a paleta inteira de uma cor), `src/core/identidade_visual.py` (tabela `loja_imagens`); `ui_qt/tema.py` (`CapaBalcao`, `por_logo`), `ui_qt/marca_dagua.py`, `ui_qt/amostra_visual.py`; quem repinta é `App.conferir_marca`; retaguarda: comando `loja.logotipo` e `blocoLogo` em `retaguarda_web/app.js` |
| Tutoriais guiados (menu Tutoriais, um botão por tutorial, ✓ no que o operador concluiu; Primeiros passos > Me mostre como) | roteiros em linguagem simples e conclusão por operador em `controllers/tutoriais.py` (`ROTEIROS`: produto, grupo, subgrupo, operador, cliente, forma de pagamento, fornecedor, venda de treino); caixa de treino em `controllers/treino.py` (banco na memória) e `ui_qt/treino.py`; motor e balão em `ui_qt/tutorial.py` (`iniciar(principal, chave)`); alvos em `ui_qt/cadastros.py`; teste de contrato `tests/test_tutorial_guiado.py` |
| Primeiros passos da instalação (lista do que falta, escolha do tipo de negócio) | `primeiros_passos.py`; UI `ui_qt/primeiros_passos.py`; abre no primeiro uso (`ui_qt/app.py`, `abrir_primeiros_passos`) |
| Janela inteira dentro da tela (limite, rolagem e centro em qualquer resolução) | `ui_qt/tema.py` (`ajustar_janela`, `instalar_ajuste_de_janelas`) |
| Saúde das lojas na central (último contato, versão, erros, chamados) | `backend/central_fornecedor.py` (`saude_das_lojas`) |
| Perfil do estabelecimento (boate, bar, restaurante, churrascaria, comércio: liga os módulos de uma vez) | `perfil_controller.py` (`PERFIS`) · UI Qt (`ui_qt/configuracoes.py`, primeiro acesso em `ui_qt/app.py`) |
| Códigos especiais do caixa (comissão 50, saída 1002) e o módulo de cada um | `config_controller.py` (`CODIGOS_ESPECIAIS`, `codigo_especial`) |
| Foto do produto (arquivo ou Open Food Facts pelo código de barras; caixa ao lançar; cardápio) | `controllers/foto_produto_controller.py` (tabela `produto_fotos`, v37), UI `ui_qt/foto_produto.py` (aba Foto do cadastro, `QuadroFoto` no caixa), `sync/cardapio_envio.py`, `backend/cardapio.py` (`_url` aceita miniatura JPEG) |
| Cadastro rápido de produto: em série pelo leitor, lista do que falta (sem custo, sem código, sem NCM…) e nome/grupo/NCM pelo código de barras | regras `controllers/cadastro_agil.py`, telas `ui_qt/cadastro_agil.py` e `ui_qt/completar_cadastro.py`; busca `controllers/ficha_barras.py` → nuvem `backend/base_produtos.py` (feita dos espelhos das lojas, sem preço, custo nem loja), depois Open Food Facts |
| Marca exclusiva do cliente (nome, logo, cores e ícone no caixa e no painel) | nuvem `backend/marcas.py` (`MARCAS`, `lojas.marca`), painel `painel_web/marca.js`; caixa `src/core/marca.py` (pasta `marca/` ao lado do banco), `ui_qt/tema.py`, `hardware/atalho_windows.py`; ícones `tools/gerar_icones_app.py` |
| Aplicativos Android (painel, central e marca exclusiva) | `apps/android/` (guia `LEIA.md`), `.github/workflows/apps-android.yml`, `tools/chave_android.py`, `backend/aplicativos.py`, `painel_web/aplicativo.js` |
| Configurações por assunto (nome curto, explicação, busca; caixa e retaguarda) | `src/core/assuntos_config.py`; `ui_qt/configuracoes.py`; nuvem `backend/retaguarda.py` (`com_assuntos`), `retaguarda_web/app.js` (`telaConfig`) |
| Consultar preço sem lançar (F1 do caixa) | `ui_qt/consulta_preco.py` |
| Código de instalação da loja (central gera; caixa cola na tela de entrada e configura nuvem + licença) | `src/core/codigo_instalacao.py`, `src/core/endereco_nuvem.py` (token só em HTTPS, localhost ou rede local), `src/sync/instalacao_nuvem.py`, `ui_qt/login.py` (`instalar_loja`), `backend/central_fornecedor.py` (`novo-token`, `senha-painel`) |
| Aviso diário de licenças vencendo (e-mail ao fornecedor) | `backend/avisos_fornecedor.py`; alerta e botão em `backend/central_web/` |
| Código por e-mail na entrada da central (PDV_CENTRAL_EMAIL; aparelho lembrado 30 dias) | `backend/central_dois_fatores.py`, rota `/v1/fornecedor/login/codigo` em `central_fornecedor.py` |
| Alertas ao fornecedor (caixa caído com turno aberto, erro novo, pedido de ajuda) | `backend/alertas_fornecedor.py` (varredura a cada 10 min pelo middleware de `main.py`) |
| Cópia diária do banco da nuvem (pg_dump criptografado, 30 dias) | `.github/workflows/backup-banco.yml` (segredos BACKUP_DB_URL e BACKUP_SENHA) |
| Financeiro da central (recebido, atrasado, previsão, saídas) | `backend/financeiro_fornecedor.py`; vista "Financeiro" em `backend/central_web/` |
| Recado às lojas e pedido de ajuda do dono | `backend/recados.py`; caixa `src/sync/recado_nuvem.py` + faixa em `ui_qt/app.py` (`mostrar_recado`); painel `recado-fornecedor` e `form-ajuda` |
| Caixa ao vivo e parcial X de longe | `backend/caixa_ao_vivo.py`; caixa `RetaguardaController.parcial` e `src/sync/retaguarda.py`; página `backend/retaguarda_web/app.js` (`telaCaixa`) |
| Aviso no celular (Web Push) do dono e do fornecedor | `backend/avisos_celular.py`; navegador `backend/painel_web/avisos.js` e os `sw.js` do painel e da central |
| Custo separado do lucro (mercadoria, taxas, comissão, despesas, a conferir) | `backend/separacao.py`; página `backend/painel_web/separacao.js` |
| Caixas da mesma rede: preços diferentes, igualar, estoque somado | `backend/rede_produtos.py`; página `backend/painel_web/rede.js`; `lojas.unidade` junta os do mesmo endereço |
| Travadas por loja e "atualizar todas" | `backend/saude_caixas.py`; página `backend/central_web/` (`carregarSaude`) |
| Mais vendidos, quantidade e dinheiro rápidos, venda em espera (adega) | `src/controllers/mais_vendidos_controller.py`, `src/ui_qt/mais_vendidos.py`, `src/ui_qt/caixa.py` |
| Caixa 2 sem travar e trabalho fora da linha da tela | `src/database/rede.py` (`SondaPrincipal`), `src/ui_qt/trabalho.py` |
| Alterar quantidade da linha no caixa | `CaixaController.alterar_quantidade`; UI `ui_qt/caixa.py` (`alterar_quantidade`, Ctrl+Q) |
| Promoção da gelada | `ProdutoController.regra_preco_gelada`; campos em `entidades.py` (aba Promoções) |
| Cascos emprestados ao cliente | `itens_venda.cascos_emprestados`, `CaixaController._cascos_emprestados`, `RetornaveisController.devedores` |
| Composição no cadastro, escolha que dá baixa (dose pergunta o energético), criar dose, copiar para outros | `produto_controller.py` (`ficha`, `definir_composicao`, `criar_dose`, `copiar_ficha`), `opcoes_produto_controller.py`, `core/opcoes_produto.py`; UI `ui_qt/ficha_produto.py` e `ui_qt/opcoes_produto.py`; nuvem `backend/retaguarda.py` (`fichas_da_loja`) e `retaguarda_web/app.js` (`telaFichas`); guia `docs/COMPOSICAO_E_ESCOLHAS.md` |
| Combos com preço fixo | `ProdutoController.criar_combo`; UI `ui_qt/cadastros.py` (`FormularioCombo`) |
| Quarto pela comanda do cliente (113Q3, início/soma/fila ao pagar) | `QuartosController.registrar_venda/fila/iniciar_da_fila/desfazer_venda`, `CaixaController._validar_quarto_lancado`, UI `ui_qt/caixa.py` (`lancar_quarto`, `_avisar_quartos`), `ui_qt/quartos.py` (`oferecer_fila`) |
| Estoque inteligente: contagem do dia às cegas, previsão por dia da semana, compra com folga e orçamento, dinheiro perdido, raio-x | guia `docs/ESTOQUE_INTELIGENTE.md`; contas em `src/core/estoque_inteligente.py` (caixa e nuvem usam as mesmas); caixa `estoque_inteligente_controller.py` (`para_a_nuvem` = seção `estoque` do espelho), `ui_qt/estoque_inteligente.py`; testes `test_estoque_inteligente.py`, `test_qt_estoque_inteligente.py` |
| Estoque e compra no celular do dono (QR do cupom da Fazenda de SP, foto pela IA, dois caixas somados, contagem dividida) | `backend/estoque_loja.py`; `src/core/cupom_fiscal.py`, `src/core/nomes_parecidos.py`; `backend/ia.py` (`ler_nota`); página `backend/retaguarda_web/estoque.js`, `jsqr.js`; comando `compra.lancar`; testes `test_cupom_fiscal.py`, `test_estoque_celular.py` |
| Reposição pelo giro (período 7/14/30, prazo, cobertura, pedidos a caminho, fardos, conta explicada) | `estoque_controller.py` (`reposicao_giro`, `parametros_giro`, `pedido_por_giro`); UI `ui_qt/estoque.py` (`DialogoGiro`); testes `test_estoque_giro_etiquetas.py` |
| Adega: balcão Qt, cadastro pelo leitor, "6*", fardo/caixa, natural/gelada, atacado por temperatura, cascos e agrupamento | `caixa_controller.py` (`adicionar_item`, `_reprecificar_balcao`), `entidades.py` (seção Adega e `_validar_adega`), `produto_controller.py` (`cadastrar_rapido`, `criar_embalagem`, `embalagem`), `estoque_controller.py` (fardo vira unidades); UI `ui_qt/caixa.py`, `ui_qt/cadastros.py`; guia em `docs/ESTOQUE.md` |
| Pré-pago (recarga, crédito, devolução da sobra) | `caixa_controller.py` (`recarregar`, `saldo_prepago`, `_conferir_credito`, `liquidar`/`fechar`) · UI `ui_qt/caixa.py` |
| Cozinha/Bar (setores de impressão, status de preparo por item) | `preparo_controller.py`, `impressao_controller.py` (`setor_do_subgrupo`) · UI |
| Adega com cozinha: pedido do lanche só depois de pago, cozinha x adega no fechamento, nos relatórios, na nuvem e no cardápio | `core/setor_venda.py` (regra do setor), `turno_controller.py` (`resumo["setores"]`), `conferencia_turno.py`, `impressao_controller.py` (`pedido_remoto`), `relatorio_vendas.py` (`vendas_por_setor`), `ui_qt/caixa.py` (`_cozinha_espera_pagar`), `ui_qt/pedidos_online.py` · nuvem `backend/setores.py`, `backend/cardapio.py` (`areas`) · guia `docs/ADEGA_COM_COZINHA.md` |
| Hotel (Will Hotel): tipos de quarto e diárias como produtos, quartos (UH), períodos, hóspedes com a ficha da FNRH, reservas sem conflito, check-in que abre a conta (comanda a partir da 500), diárias, café, check-out com atraso e hora adicional, governança, mapa, ocupação/diária média/RevPAR e exportação das fichas | `hotel_controller.py` (tabelas `hotel_*`, migração 58); tela `ui_qt/hotel.py` (menu "Hotel • recepção"); edição `willhotel` em `core/edicao.py`; perfil `hotel`; instalador `instalador/WillHotel.iss` (`build-windows.yml`); testes `tests/test_hotel.py`, `tests/test_qt_hotel.py` |
| Controle de quartos (tempo em blocos, aviso no caixa, campainha ESP32 por quarto) | `quartos_controller.py`; envio em `src/hardware/campainha.py`; tela `ui_qt/quartos.py` (painel e linha de cartões embaixo dos produtos e do pagamento, ligados em `ui_qt/caixa.py` `_pagina_venda` e no atalho Q3 de `chamar_posicao`); programa do ESP32 em `tools/esp32_campainha/main.py`; guia `docs/QUARTOS.md` |
| Cozinha/Bar em PySide6 | `ui_qt/cozinha.py`; setores em Mais cadastros; navegação por busca em `ui_qt/app.py` |
| Impressão e fila | `impressao_controller.py`, `fila_impressao_controller.py`, `impressao_assistente.py` |
| Recuperação após interrupção e roteiro isolado | `fila_impressao_controller.py` (`enviando`/`incerto`, conferência humana), `src/homologacao.py`; guia `docs/MELHORIAS_1_9.md` |
| Relatórios | `relatorio_controller.py`, `relatorio_vendas.py`, `relatorio_gestao.py`, `relatorio_custo.py` (lucro, ABC, giro; módulo `rel_custo`, nível 4) |
| Devoluções por data/turno do reembolso | `relatorio_vendas.py` (`devolucoes`), menus Relatórios > Caixa Qt; bruto histórico preservado |
| Resumo do dono no WhatsApp | `src/whatsapp/resumo.py`, `caixa.py`, `alertas.py`; contagem em `ui_qt/contagem.py` |
| Backup, limpeza e utilitários | `utilitario_controller.py` |
| Teste de restauração isolada | `protecao.py` (`testar_restauracao_isolada`), `utilitario_controller.py` (`testar_recuperacao`), `ui_qt/restaurar_backup.py` |
| Diagnóstico de impressora/gaveta/balança/leitor | `diagnostico_controller.py`, `ui_qt/diagnostico.py`; sem teste físico na abertura |
| Backup externo criptografado e cofre DPAPI | `utilitario_controller.py`, `src/core/backup_seguro.py` |
| Auditoria estruturada e consulta protegida | `auditoria_controller.py`, triggers/migração em `src/database/esquema.py` |

## Documentação (`docs/`)

`ESPECIFICACAO.md` (o que o sistema deve fazer), `INSTALAR_E_TESTAR.md`, `LICENCIADOR.md`,
`NUVEM.md`, `IMPRESSORA.md`, `ESTOQUE.md` (inclui as regras da adega), `ADEGA.md` (checklist de
implantação da adega), `WILL_HOTEL.md` (edição hotel), `IMPORTAR_PRODUTOS.md`, `PILOTO.md`,
`COBRANCA_LICENCAS_MERCADOPAGO.md` (cobrança e renovação mensal), `PAINEL_DONO.md` (painel do dono no celular), `CARDAPIO.md` (QR do cardápio, só consulta), `PORTEIRO.md` (porteiro no celular, Wi-Fi e 4G),
`COORDENACAO.md` (histórico de pedidos entre agentes).
`BACKUP_EXTERNO.md` (pasta sincronizada, senha e recuperação), `AUDITORIA.md`,
`CENTRAL_TELEGRAM.md` (configuração dos dois painéis Telegram e central local com API como ponte; sem cobrança),
`RETAGUARDA.md` (retaguarda na nuvem), `INTERFACE_QT.md` (prévia e homologação), `QUARTOS.md` (controle de quartos e campainha), `TERCEIROS_QT.md` (licenças das dependências),
`WHATSAPP_WEBHOOK.md` (webhook do WhatsApp Business na nuvem e aviso opcional sem o texto).

## Dados

Banco padrão `loja_offline.db` na raiz (no executável: `%LOCALAPPDATA%\WILL-PDV`); outro
arquivo pela variável `PDV_DB`. Bancos, `.env`, `config.ini` e `*.key` nunca vão para o git.
A logo tem duas cópias, feitas em `src/core/identidade_visual.py`: a do cupom (BMP em `identidade/`, junto ao banco) e a das
telas (tabela `loja_imagens`, que entra no backup e refaz a do cupom em computador novo). Uso em `docs/ADEGA.md`.

| XMLs da NFC-e na nuvem (ZIP do mês para o contador) | caixa `src/sync/nfce_xmls.py` (chamado pelo sincronizador); nuvem `backend/nfce_xmls.py`; painel aba Produtos; central loja > XMLs |
| Apagar vendas de teste (senha de segurança do dono) | regra `src/controllers/vendas_teste_controller.py`; telas `src/ui_qt/vendas_teste.py` (Utilitários); envio em `src/sync/painel_envio.py`; nuvem `backend/vendas_teste.py`; painel aba Produtos |
| IA nos caixas (pago, por loja) | nuvem `backend/ia.py` (chave `ANTHROPIC_API_KEY`); cliente `src/sync/ia.py`; botões em `src/ui_qt/importar_produtos.py`; cardápio em PDF (`POST /v1/ia/produtos/cardapio`, `src/controllers/cardapio_ia.py`: prévia, cozinha, descrição e adicionais); central: detalhe da loja > IA no caixa |
| Insta-BDelivery pela central (implantação, IA da vitrine) | nuvem `backend/insta.py`; caixa `src/sync/insta_bdelivery.py` (`anotar_resposta`); esgotado em `src/sync/cardapio_envio.py` |
| Backup do caixa na nuvem (recuperar a loja; o arquivo sobe cifrado com a chave da loja, que a nuvem guarda e não muda com o código de instalação: `GET /v1/backup/chave`; backup antigo, cifrado com o token, abre com o código de instalação da época) | nuvem `backend/backup_nuvem.py` (`chave_da_loja`, `podar`); caixa `src/sync/backup_nuvem.py` (`_abrir`, `para_caixa_novo`, `recomendado`); telas `src/ui_qt/backup_nuvem.py` (Utilitários) e `src/ui_qt/login.py` (`oferecer_backup_da_loja`, logo depois do código de instalação). `POST /v1/fornecedor/lojas/{chave}/backups/apagar-abertos` tira os antigos em claro depois que existe um cifrado |
| Identidade do caixa na nuvem (um caixa por computador; reinstalado, recuperado ou trocado ocupa o lugar do antigo) | caixa `src/sync/painel_envio.py` (`id_do_caixa`, `estreia`, `confirmar_estreia`); nuvem `backend/painel.py` (`_assumir_lugar`); testes `tests/test_painel_caixas.py`, `tests/test_rede_caixas.py` |
| Visual do site de vendas | `backend/site_web/`: `index.html`, `estilo.css` (identidade no comentário do topo; cor de cada edição em `data-edicao`), `movimento.js` (escolha do negócio, chave de internet, barra de baixo e demonstrações), telas `tela-painel.webp`/`tela-cardapio.webp` (capturas do painel e do cardápio com loja de exemplo), fontes em `fontes/` (`fonte/fontes.py`); preço de cartaz em `site.preco_cartaz`; `?v=` dos arquivos em `backend/site.py` (`versao_arquivos`) |
| Atendente com IA do site | `backend/site_atendente.py` (`/v1/site/atendente`), `backend/site_web/atendente.js` |
| Teste grátis pelo site | `backend/site_teste.py` (POST `/v1/site/teste`), `backend/site_web/teste.js`; contato na central (`contato` em `/v1/fornecedor/lojas`) |
| Checkout do site (Mercado Pago) | `backend/site_checkout.py` (`POST /v1/pagamentos/checkout`, webhook `/v1/pagamentos/webhook` no domínio público); páginas `/site/obrigado`, `/site/pagamento-pendente`, `/site/pagamento-falhou`; preços em `site_precos.py`; origem em `PUBLIC_BASE_URL` ou `https://willpdv.com.br` |
| Tabela oficial de NCM | `src/fiscal/ncm_oficial.py` (dados em `ncm_oficial_dados.py`, gerados por `tools/atualizar_ncm.py`); usada pelo copiloto (`consultar_ncm`) |
| IBS/CBS na NFC-e própria | `src/fiscal/sefaz/xml_nfce.py` (`_ibscbs`, `_ibscbs_total`), alíquotas em `provedor.aliquotas_ibscbs` |
