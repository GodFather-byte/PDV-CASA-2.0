# Handoff de 16/12/2026 (madrugada): fechamento da cozinha por e-mail (só nuvem) e o plano da tela da cozinha

Decisão do dono (EA-SUPERACOES2, adega com hamburgueria de outro dono, caixa único): quer, nesta ordem,
1. **Feito agora (só nuvem)**: e-mail do fechamento só com a parte da cozinha para quem toca o restaurante.
   `backend/fechamentos.py`: tabela `fechamentos_cozinha` (`FechamentoCozinha`), `destinatarios_cozinha`,
   `montar_cozinha` (produtos, total, forma de pagamento das vendas só da cozinha; venda mista sem forma) e a fila
   `_enviar_fila` manda as duas cartas. Campo no painel (aba Relatórios). Sai mesmo com o aviso do dono desligado.
   Testes em `tests/test_fechamentos_nuvem.py`.
2. **A fazer**: tela da cozinha na nuvem (página instalável, PC e celular, com som), no lugar da impressora. O caixa
   precisa avisar a nuvem na hora (mesmo ponto do `enviar_remoto`); hoje a venda sobe em lote. O dono do restaurante
   usa a mesma tela. Manter a impressora como reserva. Som garantido só com a tela aberta.
3. **A fazer**: QR único (sem mesa; cliente informa nome e, se quiser, a mesa) e pedido pago indo direto para a cozinha,
   sem clique no caixa.
4. Combos: esperando preço, batata e refrigerantes. Insta-BDelivery: fica para entrega e retirada; cartão pelo Mercado
   Pago no cardápio da nuvem é a alternativa combinada (mesmo esquema do Pix, o caixa gera e confere).

# Handoff de 15/12/2026 (23h30): Pix integrado só no cardápio (1.14.61)

- Opção nova `pix_no_caixa` (de fábrica S). Com N, `PixController.usar_no_recebimento` devolve False: o balcão recebe
  Pix sem o QR do Mercado Pago, e o Pix pelo cardápio (`pix_pelo_cardapio`) continua igual. Teste em `tests/test_pix.py`.
- Pendente com o dono: combos (preço, batata, refrigerantes) e se o cardápio só do restaurante vai pelo Insta-BDelivery
  ou por um filtro no cardápio da nuvem.

# Handoff de 15/12/2026 (fim da noite): pedido pago só para conferir, ordem e descrição do cardápio (1.14.60)

Primeiro uso real na adega com hamburgueria (loja EA-SUPERACOES2): o PDF foi lido pela IA (5 lanches, 2 batatas,
adicionais) e um pedido da mesa 2 foi pago no Pix de verdade e aceito. O dono pediu ajustes:

- **Pedido da mesa pago no Pix** (`pedido_mesa_controller.importar`, `_fechar_pago`): em mesa sem conta a venda fecha
  na hora (serviço manual zero, `caixa.fechar`); o retorno ganha `pago`, `fechada`, `motivo_aberta`. Mesa que já tinha
  conta: itens e Pix entram nela e ela continua aberta. Tela (`ui_qt/pedidos_online.py`): rótulo
  "Conferir: já pago no Pix (mesa N), mandar para a cozinha"; depois de fechar, manda o papel e solta a venda da tela.
  Não emite NFC-e nem imprime cupom ao fechar assim.
- **Ordem do cardápio** (`backend/cardapio.py`, `cozinha_primeiro` + `_posto`): lanche, combo, batata/porção, sobremesa,
  bebida, pelo nome do grupo (antes vinha em ordem alfabética e a batata saía na frente).
- **Descrição por extenso** (`por_extenso`): ao servir o cardápio e ao limpar a leitura da IA; "2 carnes" vira "duas
  carnes"; medida, fração e código ficam como estão. O cadastro do caixa não muda.
- **Combos (lanche + batata + refri) com adicionais**: NÃO feito. Falta o dono dizer preço, batata e refrigerantes.
  Ideia: ferramenta no caixa que gera "COMBO <lanche>" (grupo COMBOS, cozinha) com o grupo de opções "Bebida"
  (1 obrigatória, ligada ao estoque) e os Adicionais do lanche copiados (`opcoes_produto.clonar`). Não usar
  `ProdutoController.criar_combo` para isso: ele liga o controle de estoque do lanche e da batata.

# Handoff de 15/12/2026 (noite): cardápio em PDF lido pela IA e lanches primeiro (versão 1.14.59)

Pedido do dono: mandar o PDF do cardápio do restaurante e a IA cadastrar lanches, adicionais e bebidas no Will Adega;
e o cardápio digital mostrar primeiro os lanches e depois as bebidas.

- **Nuvem** (`backend/ia.py`): `POST /v1/ia/produtos/cardapio` (`ler_cardapio`): PDF até 8 MB ou foto; bloco `document`
  na API; ferramenta `cardapio` (produtos com categoria, `cozinha`, descrição; adicionais com as categorias);
  `TOKENS_CARDAPIO` 16000 e espera de 240 s; resposta cortada (`stop_reason: max_tokens`) vira `{"_cortado": True}` em
  `chamar_claude` e a rota responde 422 "envie em partes", com o uso anotado. Ação de uso: `produtos_cardapio`.
- **Caixa**: `src/sync/ia.py` (`cardapio_do_arquivo`, `Acesso` = cópia de endereço e token para a thread);
  `src/controllers/cardapio_ia.py` (`tabela`, `adicionais_de`, `aplicar_adicionais`); `ImportacaoProdutos` aceita as
  chaves `descricao_cardapio` (vai para `texto_sugestao`) e `cozinha` ("S" marca `subgrupos.impressora_remota`) nas
  linhas, e guarda `previa.ids` (linha -> produto) ao importar; o retorno de `importar` não mudou. Tela: botão
  "Ler cardápio (PDF) com IA…" em `ui_qt/importar_produtos.py`, leitura em `QRunnable` (`_LeituraCardapio`).
- **Adicionais**: grupo de opções "Adicionais" (mínimo 0) por produto; quem já tem opções não é tocado.
- **Ordem do cardápio** (`backend/cardapio.py`, `cozinha_primeiro`): só quando há as duas abas (Will Adega com comida e
  bebida). Não precisa de caixa novo.
- Não testado: leitura de verdade na API (nenhuma chamada real foi feita; a resposta é simulada nos testes) e um PDF
  real de cardápio. O primeiro uso de verdade é a prova: conferir a prévia.
- Testes: `tests/test_ia_nuvem.py` (agora no portão do deploy), `tests/test_ia_caixa.py`, `tests/test_setores_nuvem.py`.
  Guia: `docs/IMPORTAR_PRODUTOS.md` (seção nova).
- Lição do dia: arquivo novo em `src/` entra na lista de `src/autoteste.py` (o "Testes" da 1.14.58 caiu por isso).

## Pendências com o dono
- Dizer se a lentidão é no caixa 2 (rede) ou também no principal; qual passo do pagamento pelo teclado está diferente.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- IA: a loja da adega precisa estar com a IA ligada na central para o botão funcionar.

# Handoff de 10/12/2026 (noite): adega com cozinha (versão 1.14.56; branch `adega-com-cozinha`)

Pedido do dono: a adega vai vender lanche e porção. Quem paga no caixa de baixo faz subir o papel do lanche na
impressora de cima; o fechamento e os relatórios separam o valor dos lanches do valor da adega; e o cardápio digital
da adega junta os dois.

- **Regra única** (`src/core/setor_venda.py`): item é da cozinha quando o subgrupo tem "Imprimir em outra impressora"
  (`subgrupos.impressora_remota`); o nome é o do setor de impressão ou "Cozinha". O resto é o setor principal
  ("Adega" no Will Adega, "Bar" na boate, ou `setor_principal_nome`). Loja sem subgrupo marcado não muda em nada.
- **Pedido depois de pago**: configuração `cozinha_ao_pagar` (de fábrica N). Ligada, o balcão não manda nada ao
  lançar; ao fechar a venda sai um papel por impressora (`ImpressaoController.pedidos_remotos_da_venda`: cabeçalho
  `Balcão - cupom N (pago)`, lanches iguais somados, subgrupos da mesma impressora juntos). Mesa, comanda, fiado e
  entrega continuam saindo ao lançar. O painel da cozinha (`PreparoController.fila`) segue a mesma regra.
- **Pedido online aceito como entrega** agora manda o papel para a cozinha (antes só a mesa mandava), uma vez só, com
  o recado do pedido no fim. Vale para todas as edições que aceitam pedido online.
- **Fechamento**: `resumo["setores"]`; a folha mostra os setores embaixo de "Produtos" e agrupa PRODUTOS VENDIDOS por
  setor (`conferencia_turno.py`); a tela do fechamento mostra embaixo de "Venda (+)". Restaurante que já imprime na
  cozinha passa a ver essas linhas também.
- **Relatório novo**: Vendas > "Venda por setor (cozinha e adega)" (`RelatoriosVendas.vendas_por_setor`).
- **Nuvem**: o caixa manda `area` e `cozinha` em cada item vendido e `cozinha` no produto do cardápio.
  `backend/setores.py` soma por setor; o PDF do período, o e-mail diário, o resumo da IA e o bloco "Por setor" do
  painel do dono usam. Cardápio: `areas` em `GET /v1/cardapio` e as abas Tudo / Lanches e porções / Adega na página
  (só Will Adega e só quando há os dois tipos; `sw.js` foi para `cardapio-v5`).
- Will Adega: o botão **Cozinha / Bar** do menu aparece só com o módulo ligado (`Edicao.menu_se_ligado`).
- **Ordem de publicação**: a nuvem sobe antes do caixa (senão o primeiro envio do cardápio perde a marca da cozinha
  e só reenvia quando o catálogo mudar).
- Não testado: impressora de verdade em outro andar (rede/Wi-Fi). O envio usa a impressora remota e a fila que já
  existiam; o que é novo é o momento do envio.
- Guia: `docs/ADEGA_COM_COZINHA.md`. Testes: `tests/test_cozinha_adega.py`, `tests/test_qt_cozinha_adega.py`,
  `tests/test_setores_nuvem.py` (no portão do deploy) e dois casos novos em `tests/test_qt_pedido_online.py`.

## 2026-12-15: Pix pelo cardápio no pedido da mesa (1.14.58)
- Opção `pedido_online_pix` (desligada de fábrica; exige `pix_integrado` + token). O cardápio publica `pix_online`.
- Nuvem (`backend/pedido_online.py`): `pagamento = "pix_online"` só com mesa; `pix.estado` gerando > aguardando > pago;
  rota `POST /v1/pedidos-online/{id}/pix`; pedido sem código em 2 min é desfeito. Sem token na nuvem.
- Caixa: `src/sync/pix_pedido.py` (só rede, roda na thread do vigia: gera, confere no Mercado Pago, avisa a nuvem;
  idempotente por `referencia_pix`), `ui_qt/pedidos_online.py` (esconde o que não está pago e conferido; busca a cada
  10 s com a opção ligada e 5 s com cliente esperando; recusar pago devolve o Pix), `_lancar_pix` lança o pagamento
  na conta da mesa e grava em `pix_cobrancas`.
- Página: `backend/cardapio_web` (opção "Pagar agora no Pix", código e copiar; cache `cardapio-v6`).
- Não testado com Mercado Pago real nem celular real. Falta: Pix pelo cardápio em entrega/retirada.

## 2026-12-15: pedido pelo QR da mesa no Will Adega (1.14.57)
- O pedido de mesa (já pronto no Will Restaurante) passou a valer no Will Adega com `usar_mesas` ligado:
  `backend/pedido_online.py` (`EDICOES_MESA`), `src/controllers/pedido_mesa_controller.py`, `src/sync/cardapio_envio.py`.
  Adega só de balcão não publica mesas. Testes em `tests/test_pedido_mesa.py`. Guia: `docs/ADEGA_COM_COZINHA.md`.

## Pendências (ideias conversadas, nada combinado)

- Observação por item no pedido online (hoje o cliente escreve uma observação geral, que vai no papel da cozinha).
- Ligar isso numa loja da E&A depende de o dono dizer qual loja e como a impressora de cima está ligada.

# Handoff de 10/12/2026 (manhã): copiloto monta composição, perguntas, doses e combos (só nuvem; branch `copiloto-faz-tudo`)

Pedido do dono: a IA do caixa fazer por conversa tudo o que a tela de composição faz.

- `backend/copiloto.py`: ferramentas novas `ver_composicao`, `propor_composicao` (`produto.ficha`),
  `propor_criar_doses` (`produto.dose`), `propor_criar_combo` (`produto.combo`) e `propor_copiar_composicao`
  (`produto.copiar_ficha`); `propor_alterar_produtos` aceita `texto_sugestao` (descrição). Continuam só propondo: o
  dono confirma no cartão (`TIPOS_PERMITIDOS` ganhou os quatro tipos). Pergunta e opção de mesmo nome guardam o id.
- Loja com caixa antigo (sem a seção `fichas`): as ferramentas devolvem o aviso de atualizar em vez da proposta;
  combo continua valendo.
- Limite conhecido: o que depende de produto que ainda não existe (a pergunta de uma dose recém-proposta) só dá para
  propor depois de confirmar e o caixa aplicar; o texto do sistema manda a IA avisar isso.
- Web do copiloto: pedidos prontos na conversa vazia (tocar só escreve no campo, não envia).
- Não foi feita chamada real à IA (gasta a conta do dono): os testes usam o modelo simulado
  (`tests/test_copiloto_composicao.py`, no portão do deploy). O comportamento do modelo de verdade com as
  ferramentas novas só se vê em uso.
- De fora, de propósito: vender, cancelar venda, turno, sangria, nota fiscal, senhas/permissões e configuração da loja.

# Handoff de 10/12/2026: composição e escolhas no cadastro do produto (versão 1.14.55; branch `composicao-e-escolhas`)

Pedido do dono: no cadastro do produto dar para montar composição/combo; a dose de Black Label (R$ 35) mostrar que
leva Red Bull e gelo; o caixa perguntar qual Red Bull vai e dar baixa; e um jeito de automatizar isso.

- **Escolha que dá baixa**: a opção de um grupo (`produto_opcoes`) ganhou `produto_id` + `quantidade` opcionais
  (`src/core/opcoes_produto.py`). O retrato gravado no item (`itens_venda.opcoes_json`) leva o vínculo; a baixa
  (`EstoqueController.alvos_das_escolhas`), a devolução e o custo congelado (`custos_venda`) somam a escolha. Sem
  migração de esquema. O cardápio digital recebe as perguntas sem o vínculo (`opcoes_produto.publico`).
- **Cadastro (Qt)**: aba **Composição** no formulário do produto (`src/ui_qt/ficha_produto.py`: `EditorFicha`), com
  itens fixos + perguntas; grava depois do Salvar, como a foto. O cabeçalho de lucro e o "Sugerir preço" usam o custo
  da composição. Na lista de produtos: **Duplicar**, **Criar dose** (`ProdutoController.criar_dose`) e **Copiar
  composição** (`copiar_ficha`). O diálogo antigo "Adicionais e opções" usa o mesmo editor (não perde o vínculo).
- **Venda**: `DialogoEscolherOpcoes` virou "Qual energético?" com teclas 1-9, saldo de cada opção e trava da opção
  sem saldo quando a loja não vende sem estoque. A descrição (`texto_sugestao`) e as perguntas aparecem ao achar o
  produto (`JanelaCaixa._acompanha`). Via de preparo não imprime "R$ 0,00" na escolha grátis.
- **Retaguarda**: o caixa sobe a seção `fichas` e aplica `produto.ficha`, `produto.dose` e `produto.copiar_ficha`
  (`retaguarda_controller.py`). Nuvem: `SECAO_VALIDA` e `TIPOS_COMANDO` ganharam os nomes novos, rota
  `GET .../retaguarda/fichas` (`fichas_da_loja`) e a tela **Composição e escolhas** (`telaFichas` em
  `backend/retaguarda_web/app.js`). A tela só libera para caixa que já manda `fichas` (1.14.55+).
- **Ordem de publicação importa**: a nuvem precisa subir antes do caixa novo, senão ela recusa a seção `fichas`
  (HTTP 422) e a rodada da retaguarda falha. No merge a nuvem publica primeiro; o caixa só sai depois do build.
- Testes: `tests/test_ficha_produto.py`, `tests/test_qt_ficha_produto.py`, `tests/test_retaguarda_ficha.py` (os dois
  de regra e nuvem entraram no portão do deploy). Fluxo da tela da nuvem conferido em Chrome com tela de celular.
- Guia: `docs/COMPOSICAO_E_ESCOLHAS.md`.

## Pendências (ideias conversadas, nada combinado)

- Cardápio digital esconder a opção cujo produto ligado está zerado.
- Contagem obrigatória na troca de turno (E&A) e jukebox pelo celular nas adegas: só conversa, o dono não pediu.

# Handoff de 08/12/2026 (noite): contagem de estoque pelo celular (só nuvem, sem versão nova do caixa; branch `contagem-pelo-celular`)

Pedido do dono: bipar os produtos com o celular para contar o estoque e, quando o código não estiver cadastrado, mandar
para a IA do caixa cadastrar já com o código de barras lido. Ele escolheu: **mostrar contado x sistema e só aplicar
quando ele confirmar**; quem conta é ele mesmo (login do dono).

- Onde: retaguarda na nuvem (`/retaguarda/`), menu **Produtos e estoque > Contagem pelo celular** (`telaContagem` em
  `backend/retaguarda_web/app.js`). Câmera pelo `BarcodeDetector` do Chrome do celular; sem ele, digita o código (ou
  usa leitor ligado ao celular). Cada leitura soma 1; o mesmo código parado só conta de novo após 2 s. A contagem em
  andamento fica no `localStorage` do aparelho.
- Nuvem (`backend/retaguarda.py`): `GET .../retaguarda/contagem/produtos` (lista enxuta dos ativos, sem fardo/combo,
  sem preço) e `POST .../retaguarda/contagem` (confere tudo antes; cada produto vira `estoque.movimento` tipo
  `contagem`; `LIMITE_CONTAGEM` = 250 por envio; não entra pela metade nem estoura a fila do caixa).
- Não cadastrado: fica na lista "Não cadastrados"; o botão abre o copiloto com o pedido escrito
  (`CopilotoWill.escrever`, em `backend/copiloto_web/copiloto.js`) e o código de barras. Não envia sozinho e não gasta
  IA até o dono mandar; a IA só propõe e o dono confirma.
- `backend/seguranca_http.py`: `Permissions-Policy` libera `camera=(self)` só em `/retaguarda/`; o resto segue `camera=()`.
- Testes: `tests/test_retaguarda_contagem.py` (entrou no portão do deploy da nuvem).
- Limite conhecido: a leitura pela câmera não foi provada em aparelho de verdade daqui (sem câmera no ambiente);
  o dono testa no Poco. iPhone/Safari não tem `BarcodeDetector`: cai no digitar.

# Handoff de 08/12/2026: a adega pode ligar as mesas (versão 1.14.54)

Pedido do dono: nas adegas o cliente também consome e paga depois. No Will Adega, `usar_mesas` saiu das configurações
fixas da edição (`src/core/edicao.py`): continua desligado de fábrica pelo perfil, mas o dono liga em Configurações >
Parâmetros e módulos, e as configurações das mesas (`CHAVES_MESAS`: número de mesas e comandas, serviço na mesa, limite
da comanda, mesa parada, painel fixo) passaram a aparecer. Garçom, consumação, comissão e o resto da casa noturna
seguem escondidos. O Will Variedades continua só no balcão. Para quem paga outro dia existe a caderneta.

# Handoff de 07/12/2026 (noite): fechamento do caixa por horário, a cada 12 h, nas adegas E&A (branch `caixa-fechamento-horario`)

Pedido do dono: nas adegas o caixa passa a ser fechado a cada 12 horas (abre às 8h, fecha às 20h, e às 8h começa
outro), e os relatórios do caixa seguem esse horário. Ele escolheu: **avisar na hora e travar depois de 30 minutos**.

- **Relatórios (nuvem, PR #252, no ar):** o PDF de vendas sai nos dois períodos, 8h às 20h (às 20h) e 20h às 8h (às
  8h), e avisa quando o caixa não foi fechado na troca. Detalhes na entrada de baixo.
- **Caixa (versão 1.14.53):** Configurações > Caixa > *Horários de fechamento do caixa* (`fechamento_horarios`, ex.:
  `08:00, 20:00`; vazio = desligado, que é o padrão de fábrica), *tolerância* (`fechamento_tolerancia_min`, 30) e
  *travar* (`fechamento_travar`, S; N = só avisa).
- A regra (`TurnoController.fechamento_do_horario`): o turno aberto vence no primeiro horário combinado depois da
  abertura. Turno aberto até 2 h antes de um horário já é o do período seguinte (`ANTECEDENCIA_FECHAMENTO_MIN`: o
  operador da noite que abre às 19:40 não fecha às 20:00). Passou do horário, avisa; passou da tolerância, com a
  trava ligada, `CaixaController.adicionar_item` recusa item em venda nova. A venda de balcão ou caderneta que já tem
  item termina; mesa e comanda não recebem lançamento; receber e fechar conta continuam liberados.
- Os horários valem de quando foram ligados para a frente (`fechamento_desde`, gravada por `salvar_config` quando o
  texto muda): ligar com um turno aberto há dias não trava o caixa na hora, cobra no próximo horário.
- Horário digitado errado é recusado ao salvar (`horarios_de_fechamento` aceita "8", "8h", "8h30", "08:00", com
  vírgula, espaço ou "e"); texto estragado direto no banco não trava o caixa (a regra devolve None).
- Tela (`src/ui_qt/caixa.py`): aviso no cabeçalho, ao lado da bandeira 2, conferido por um relógio de 20 s (âmbar
  "TROCAR O TURNO · 20:00", vermelho "TRAVADO · TROCAR O TURNO", numa linha só); o lembrete sai também
  junto do troco de cada venda (`_alerta_gaveta`); ao bipar um produto com a venda travada, a tela explica e oferece
  "Trocar o turno agora?" (`_fechamento_trava_a_venda`), que leva direto à troca de turno.
- Ligar numa loja sem ir até ela: comando `config.salvar` da retaguarda com `{"valores": {"fechamento_horarios":
  "08:00, 20:00"}}`. Só funciona com o caixa já na 1.14.53: antes disso ele recusa a chave desconhecida.
- Testes: `tests/test_fechamento_horario.py` (regra) e `tests/test_qt_fechamento_horario.py` (tela, e o aviso cabendo
  em 1366 pontos com a bandeira 2 ligada).
- **O dia dos relatórios bate com os turnos quando vira às 8h:** em Configurações > Parâmetros e módulos, "O dia do
  painel e dos relatórios de vendas vira às" = 8 (de fábrica é 6). O dono perguntou e foi orientado a pôr 8 na loja 2.
  O relatório diário por e-mail sai às 08:00, em cima do fim desse dia: por isso `backend/relatorio_diario.py` passou a
  ler a virada da loja no retrato (`virada_da_loja`) e, quando o dia vira às 08:00 ou depois, espera o dia fechar e o
  caixa mandar as últimas vendas (`espera_do_dia`: pede o envio ao caixa e aguarda até 20 min, como o relatório de
  horário). Loja que vira antes das 8h sai na hora, como sempre. O cabeçalho do diário diz de que hora a que hora vai
  o dia. No dia da troca de 6 para 8 o diário cobre 26 horas (as vendas das 6h às 8h já tinham ido com o dia antigo).
  Os relatórios por horário batem entre si pela hora da venda; a folha do turno bate pelo turno, então difere deles
  pelas vendas feitas entre o horário e a troca de turno de fato (no máximo a tolerância).

**Publicado:** versão 1.14.53 liberada em 07/12/2026 às 22:09 para as cinco edições (PRs #253 e #254).

**Nas lojas E&A:** os relatórios nos dois períodos estão ligados nas quatro (o do dia 07/12, das 8h às 20h, foi como
exemplo às 21:27). **A trava do caixa está ligada na loja 2 (EA-SUPERACOES2) desde 07/12 às 22:32:** ela atualizou
para a 1.14.53 nessa noite e recebeu pela retaguarda o comando `config.salvar` nº 1072 (`fechamento_horarios = 08:00,
20:00`, tolerância 30, trava ligada), já aplicado. O dono pôs na mesma hora a virada do dia em 8. Às 21:34 a loja tinha
fechado o turno aberto desde 06/12 08:24 (o e-mail do fechamento saiu na hora, com falta de R$ 1.039,90) e aberto
outro: a primeira troca obrigatória é a das 08:00 de 08/12 (aviso às 8h, trava às 8h30). A loja 1 está fora do ar
desde 26/11 (versão 1.14.29) e as lojas 3 e 4 nunca ligaram um caixa: o comando delas fica para quando voltarem e
atualizarem (antes da 1.14.53 o caixa recusa a chave).

**Se pedirem:** o painel do dono mostrar "caixa não fechado no horário" ao vivo; liberar mais tempo com senha de
supervisor; horário diferente por dia da semana.

# Handoff de 07/12/2026: vendas de um horário por e-mail, em PDF, nos dois períodos do dia (8h às 20h e 20h às 8h)

Pedido do dono: o supervisor das E&A Superações precisa das vendas das 20h de um dia às 8h do outro, mandadas às 8h
para o mesmo e-mail dos relatórios, em PDF.

- É só nuvem: não precisa de versão nova do caixa. `backend/relatorio_horario.py` (novo; tabela `relatorios_horario`,
  uma linha por loja: ligado, e-mails, hora de início e de fim, último horário enviado e o status).
- **Dois períodos** (pedido de 07/12 à noite: as adegas E&A passam a fechar o caixa a cada 12 h, às 8h e às 20h, e os
  relatórios seguem esse horário). `dois_periodos` na linha da loja: além do horário dela, sai o que sobra do dia
  quando ele fecha, ou seja, um PDF a cada troca de caixa. `horario()` devolve o período que fechou por último e
  `proximo_fim()` dá a hora marcada da próxima passada. A coluna entrou depois da tabela (`_acrescentar_colunas` em
  `backend/main.py`). A tela antiga do painel, que salva sem o campo, não desliga a opção. Com os dois períodos, o
  relatório avisa quando o caixa não foi fechado na troca: turno aberto mais de 2 h antes do início do período
  (`ANTECEDENCIA_TROCA_MIN`) e ainda aberto.
- O horário é por loja (padrão 20h às 8h; o fim pode cair no dia seguinte). Liga no painel do dono, aba Relatórios,
  "Vendas de um horário em PDF": as duas horas, os e-mails (em branco vale os do relatório diário), "Enviar o último
  agora" (3 por hora, o mesmo limite do relatório diário) e "Baixar o PDF do último". Ligar ou trocar a hora pelo
  painel não manda o horário que já fechou: o próximo sai sozinho.
- O e-mail: resumo no corpo (total, formas, hora a hora, pontos de atenção) e o PDF anexo com oito seções: resumo,
  formas de pagamento, hora a hora (toda hora do intervalo, mesmo sem venda), operadores, produtos, venda por venda
  com os itens, cancelamentos e descontos, caixa (sangrias do intervalo, turnos fechados nele e o turno aberto).
  Compara com o mesmo horário de uma semana antes. Se o serviço de e-mail recusar o anexo, vai o relatório inteiro em
  texto. A Brevo aceita PDF anexo: conferido em 07/12 com um fechamento de verdade da loja 2.
- PDF: `backend/pdf_relatorio.py` (novo, sem biblioteca). Courier e Courier-Bold, 95 colunas, 67 linhas por folha,
  título, seção com régua, cabeçalho de tabela repetido na folha seguinte, bloco que não se parte (`junto`), rodapé com
  a página. Linha comprida é cortada: quem monta quebra antes (`frase`, dentro de `montar`).
- Quando sai. O corte é pela hora que o caixa carimbou na venda. Quando o horário fecha, a nuvem pede ao caixa que
  mande já o que tem (`memoria.pedir`, o pedido do botão "Atualizar agora"; o caixa lê a cada 25 s, mesmo parado) e o
  relatório sai quando todo caixa visto nas últimas 24 h falou depois do fim do horário (`momento` do retrato, que é
  o relógio do caixa): um a dois minutos. Caixa que não responde segura o relatório por 20 min e ele sai com o aviso
  do último contato. Loja sem contato desde antes do horário recebe quando voltar, até 12 h; depois o status diz que
  não saiu. Sem o pedido, caixa parado (sem venda há 15 min) não fala com a nuvem e o relatório das 8h sairia às 8h20.
- `vendas_pendentes_envio` do retrato é a fila de ANTES do envio que o trouxe. Para saber o que falta de verdade, o
  relatório desconta as vendas recebidas desde aquele envio (`situacao_dos_caixas`). O número cru daria alarme falso
  em todo relatório.
- Disparo (`disparar_em_segundo_plano`, no middleware, ao lado do relatório diário): só memória. Confere na hora
  marcada (o fim do próximo horário; um minuto depois enquanto espera o caixa ou o e-mail falhou) e, fora dela, só de
  carona, a cada 5 min e com o banco já acordado por outra requisição. A linha é reservada antes do envio; e-mail que
  falha volta para a fila (4 tentativas, 5 min entre elas).
- Pontos de atenção do relatório: dados incompletos, fila do caixa, relógio do computador fora de hora (5 min ou mais:
  a hora das vendas e o corte saem errados; a loja 2 teve isso em 03 e 04/12), cancelamentos, itens cancelados,
  descontos, tudo vendido no login ADM, turno aberto há mais de 30 h.
- **Ligado nas quatro lojas E&A** em 07/12, direto no banco, nos dois períodos (8h às 20h e 20h às 8h): a loja 2 usa
  o e-mail do relatório diário dela e as outras receberam o mesmo endereço. Só a loja 2 manda dados hoje. Foram como
  exemplo o da noite de 06 para 07/12 e o do dia 07/12.
- Testes: `tests/test_relatorio_horario.py` (entrou na lista que libera o deploy da nuvem). `tests/test_banco_dorme.py`
  desliga o disparo no módulo inteiro, porque a passada usa o banco em outra linha de execução.

**Se pedirem:** mais de dois períodos por loja (hoje são um ou dois); o mesmo PDF para o dia inteiro (horário das 8h
às 8h já serve); o PDF também no copiloto.

# Handoff de 07/12/2026: fechamento de caixa por e-mail, folha guardada na nuvem e forma que começa marcada

Pedido do dono: receber cada fechamento de caixa das adegas E&A Superações por e-mail (ele acompanha os fechamentos
delas), a folha da impressora guardada em formato digital (não dava para reimprimir), mais detalhe nos relatórios,
débito em primeiro e dinheiro por último na escolha da forma de pagamento, e um jeito de evitar erro de dinheiro.

**Nuvem (no ar desde 07/12, PR #247; não depende da versão do caixa):**

- `backend/fechamentos.py`. Cada turno fechado que chega no retrato vira uma linha em `painel_fechamentos` (uma vez só,
  mesmo com vários caixas no mesmo banco; fica 400 dias). Com o aviso ligado, sai um e-mail em seguida: a folha do
  fechamento, os detalhes do turno (vendas, hora a hora, produtos, cancelamentos, descontos, sangrias, pontos de
  atenção) e o mesmo texto em PDF anexo. Fechamento que chega com mais de 12 h só é guardado.
- O aviso é por loja (`fechamentos_avisos`): liga no painel do dono, aba Relatórios. Sem e-mail próprio, vai para os
  e-mails do relatório diário. Na mesma tela: lista dos fechamentos guardados, a folha, "Baixar PDF para imprimir" e
  "Mandar de novo por e-mail" (3 por hora). **Já está ligado nas quatro lojas E&A** (direto no banco, a pedido do
  dono): a loja 2 usa o e-mail do relatório diário dela; as outras receberam o mesmo endereço.
- Estados do e-mail (`email_situacao`): vazio (loja sem aviso), `esperando` (a folha de um caixa que sabe mandar, até
  3 min), `aguardando` (o caixa ainda tem mais vendas para subir do que as que vieram no envio), `pendente`,
  `enviando`, `enviado`, `falhou` (4 tentativas, com 5 min entre elas), `antigo`.
- O arquivo roda DEPOIS do commit das vendas, em transação própria (`guardar_do_envio`): erro ali não derruba o envio
  do caixa. O e-mail sai em tarefa de fundo, com reserva da linha no banco. Enquanto há fechamento na fila, um
  despertador do processo (`_agendar`, 60 s) olha de novo: o caixa só manda dados quando algo muda, e a loja que fechou
  o turno costuma desligar o computador.
- Se o serviço de e-mail recusar a versão com HTML e PDF, vai só o texto (`_enviar`).
- As vendas ficam 120 dias na nuvem e o fechamento, mais de um ano: o texto completo fica guardado na linha (quando o
  e-mail sai ou, sem aviso, uns 15 min depois de chegar).
- Relatório diário (`backend/relatorio_diario.py`): ganhou hora a hora, lista de produtos (60), quem vendeu,
  cancelamentos com motivo, descontos, hora de cada sangria, abertura/fechamento/fundo de cada turno e dois alertas
  (gaveta declarada R$ 0,00; turno aberto há mais de um dia, só para caixa que mandou dados nas últimas 24 h).
- Retaguarda web: `apiCopiloto` e `apiCentral` não trocam mais `estado.base` enquanto esperam a resposta.
- Copiloto: resposta até 6000 tokens e `LINHAS_NA_RESPOSTA` 240 (mais que isso não cabe nos 90 s da chamada).

**Caixa (esta entrega; precisa de versão nova):**

- **Folha exata** (`src/sync/folhas_fechamento.py`, novo): o retrato leva `manda_folha: true` e cada fechamento ganhou
  `terminal` e `justificativa`. No envio que leva o retrato vai a folha (o mesmo texto da impressora, refeito do resumo
  guardado na auditoria do fechamento) de cada turno fechado ainda não entregue, mais as que a nuvem pediu em
  `fechamentos_folhas`. O que foi entregue e o que foi pedido ficam em chaves `painel_folhas_*` da configuração
  (prefixo que não invalida o retrato). A folha não vai em envio sem retrato: a nuvem só casa a folha com o
  fechamento que veio no retrato. Sem conseguir refazer, vai vazia e a nuvem para de pedir.
- **Reimprimir fechamento de turno** (Operações do caixa): os 15 últimos turnos fechados, 2ª via com os mesmos números
  (`ImpressaoController.reimpressao_fechamento`). Quem não tem nível para `rel_caixa` precisa da senha do supervisor.
- **Forma que começa marcada a cada venda** (`forma_inicial_venda`, Configurações > Caixa): `dinheiro` (padrão, como
  sempre foi), `primeira` (a do topo da lista, pelo campo Ordem de Tipos de Pagamento) ou `escolher` (nenhuma: o Enter
  não recebe sem forma). Não virou "sempre a primeira da lista" porque forma cadastrada pelo dono nasce com ordem 0 e
  passaria na frente do Dinheiro sem ninguém pedir. Os avisos do recebimento direto montam as letras pelas formas da
  lista (`_dica_formas`). A configuração sobe para a retaguarda da nuvem como as outras.

**O que achei nas E&A (produção, 07/12):** a loja 1 não manda dados desde 26/11 (versão 1.14.29); as lojas 3 e 4 nunca
ligaram um caixa. Na loja 2, fechamentos com gaveta declarada R$ 0,00 ou muito abaixo do esperado e turno aberto por
dias. Em 05/12 alguém lá desativou o "Dinheiro" e criou "DINHEIRO" com ordem 14 para ele ficar por último, mas a venda
continuava começando em dinheiro (o caixa procurava a forma pelo nome). Com a versão nova: `forma_inicial_venda` em
`primeira` resolve; o ideal é reativar o "Dinheiro" original com ordem maior e desativar o duplicado, para o histórico
não ficar em duas formas.

**Publicado:** versão 1.14.52 liberada para as cinco edições em 07/12 (05:30). A loja 2 das E&A já tinha o dinheiro
por último na lista: ao atualizar, a venda dela passa a começar no Cartão Débito (`forma_inicial_venda = primeira`,
posto pelo `sementes.aplicar`). Para voltar ou trocar por "Nenhuma": Configurações > Caixa, ou a retaguarda da nuvem.

**Se pedirem:** folha do fechamento também no copiloto; reimpressão pelo menu de relatórios (hoje só com turno
aberto); reativar o "Dinheiro" original da loja 2 no fim da lista e desativar o "DINHEIRO" duplicado.

# Handoff de 05/12/2026: copiloto responde vendas hora a hora e tudo do caixa (branch `copiloto-vendas-por-hora`)

Pedido do dono: a IA dos caixas tem de buscar os produtos vendidos hora a hora e responder tudo do caixa, com detalhe.

- É só nuvem: não precisa de versão nova do caixa. `backend/copiloto_caixa.py` (novo) tem as consultas de vendas e do
  caixa; o `backend/copiloto.py` registra as ferramentas e conversa. Ferramentas novas: `vendas_por_hora` (cada hora
  com as vendas e os produtos; filtra por produto e faixa de hora), `produtos_vendidos` (lista completa e categorias),
  `listar_vendas` (cupom por cupom: itens, pagamentos, troco, desconto, cancelamento; ordem `maiores`),
  `fechamentos_e_sangrias` e `comandas_abertas`. `resumo_vendas` ganhou operadores, categorias, total por dia e
  devoluções; `situacao_caixas` ganhou o turno aberto inteiro.
- "Hoje" passou a ser o dia de trabalho da loja (`virada_dia_hora` do retrato). Antes era o dia do calendário: depois
  da meia-noite, "quanto vendi hoje" vinha quase vazio. As ferramentas aceitam `hoje` e `ontem`.
- A hora é a do fechamento da venda (o item não tem hora na nuvem). Com mais de um dia, cada hora soma os dias.
- Tamanho: a consulta encurta a lista sozinha (`LIMITE_TEXTO`, 24 mil caracteres; `LINHAS_NA_RESPOSTA`, 170 linhas de
  produto) e diz o que ficou de fora. A resposta do modelo subiu para 4096 tokens e avisa quando para no meio.
- Instruções do modelo: resposta completa e específica para vendas e caixa, em texto simples (as telas não mostram
  Markdown).
- No caixa (`origem == "caixa"`) o copiloto não diz o valor esperado na gaveta do turno aberto, por causa da contagem
  cega do fechamento. No painel do dono e na central, diz. Decisão minha: o dono pode pedir para liberar.
- Não foi testado com a IA de verdade (cada pergunta gasta a conta da Anthropic do dono): os testes simulam a API
  (`tests/test_copiloto_caixa.py`) e as consultas foram conferidas com a loja de demonstração do tutorial.
- Fica para depois, se pedirem: lucro por período no copiloto, vendas por hora separadas por dia e envio automático
  (WhatsApp ou e-mail) das vendas por hora.

# Handoff de 05/12/2026: PDF de relatório sem acento e texto em colunas desalinhado (branch `pdf-acentos`)

Dois defeitos achados gravando o tutorial em vídeo da adega (fechamento do caixa e relatórios) com a tela real:

- **PDF sem letra acentuada** (`src/core/relatorio.py`, `para_pdf`): a fonte Courier ia sem `/Encoding` e a tabela
  própria dela não tem acento: "Período" saía "Perodo" em qualquer leitor. Agora a fonte declara `/WinAnsiEncoding` e
  o texto vai em cp1252 (o que não couber vira `?`). Teste: `test_pdf_mostra_letra_acentuada` em
  `tests/test_custo_lucro.py`.
- **Prévia de texto e cupom na tela com letra proporcional** (`src/ui_qt/visualizador.py`, `Documento` em
  `src/ui_qt/caixa.py`): os dois pediam letra de largura fixa com `setFont`, mas a folha do tema define a família no
  `QWidget` e isso vence o `setFont`: saía em Segoe UI, com as colunas tortas. Agora o campo se chama `colunas` e a
  regra `QPlainTextEdit#colunas` de `tema.py` dá Consolas. O `Documento` também deixou de quebrar linha e alarga a
  janela até a linha mais larga (cupom de 64 colunas não cabia nos 460 px). Testes em `tests/test_qt_visualizador.py`
  (com a folha do tema ligada; sem a regra, falham).
- Mesma causa, não mexi: `comissao.py` pede Georgia 24 e outros tamanhos por `setFont` e sai tudo em Segoe UI 13 px
  (só o negrito pega). Quem quiser letra ou tamanho próprio tem de pedir pela folha de estilo.
- Para o manual: o "Mais relatórios" do gerente (nível 3) não lista os relatórios de lucro, só o do ADM.

Não precisa de versão só por isso: entra na próxima. O vídeo foi feito fora do repositório (projeto OpenFilm em
`/tmp`, loja de demonstração "ADEGA MODELO"); nada dele está versionado.

# Handoff de 04/12/2026: tela travava ao recarregar a grade (branch `grade-rapida`)

As lojas mandaram pela vigia (`erros_caixa`): DeliciOz 11 s parado ao salvar um produto (02/12) e E&A 2 93 s no mesmo
lugar, com o programa fechado travado (03/12), sempre em `cadastros.atualizar` → `setItem`. A 1.14.50 não pegava: ela
corta a lista em 500 linhas e o defeito é outro.

Causa: com coluna em `ResizeToContents`, o Qt mede de novo todas as colunas automáticas a cada `setItem` numa tabela
**visível** (custo com o quadrado das linhas). Abrir a tela não sofre, porque enche escondida: por isso a medição de
03/12 não viu. Recarregar com a janela já aberta (offscreen, máquina rápida):

| Tela | Antes | Depois |
|---|---|---|
| Lista de produtos, 150 produtos | 11,7 s | 0,02 s |
| Lista de produtos, 400 produtos | 99 s | 0,06 s |
| Lista de produtos, 500 linhas (loja de 20 mil) | 155 s | 0,15 s |
| Estoque, 500 linhas | 21,7 s | 0,2 s |

- `src/ui_qt/grade.py`: `Grade(QTableWidget)` para as colunas automáticas no primeiro `setItem` de uma tabela visível
  e as solta numa chamada enfileirada, que chega antes do desenho (a tela já pinta com a largura nova).
  `setColumnCount` solta antes de trocar as colunas; `soltar_colunas()` mede na hora.
- As 36 tabelas de `src/ui_qt` nascem de `Grade` (só o construtor e o import mudaram). `tema.ajustar_tabelas` chama
  `soltar_colunas()` antes de olhar o modo das colunas.
- `tests/test_grade.py` conta medições pelo `sizeHint` do desenhista da célula, sem cronômetro: uma medição por
  recarga, controle com `QTableWidget` puro (57.600 medições para 240 células) e recusa `QTableWidget(` solto em `src/`.
- Lançar item no caixa não mudou (a grade de itens já escapava, `insertRow` deixa o layout pendente): 14 a 30 ms
  com venda de 30 a 200 itens, igual à main.

O que as lojas também mandaram e não mexi: o backup do fechamento de turno roda na frente da tela (Casa Verde, 9 s,
`caixa.ir_para_fechamento` → `backup_automatico`) e o "instalar se livre" baixa o pacote na frente da tela (DeliciOz,
12 s, `atualizacoes.instalar_se_livre` → `cliente.baixar`). E&A 2 e Resenha 011 estão na 1.14.38 com o turno aberto há
dias: só atualizam na tela de entrada ou pelo "Atualizar o caixa agora" da central. Sem retrato na nuvem: Belo Grill
desde 30/11, E&A da 1.14.29 desde 26/11, Império desde 20/11 (não existe aviso de loja sumida).

# Handoff de 04/12/2026: alarme falso de "caixa caído" (branch `alarme-caixa-caido-ocioso`)

O e-mail "caixa(s) caído(s)" tocava com o caixa ligado e só parado: 16 alertas de 29/11 a 04/12, 11 da Resenha 011.
Causa: o cliente fica ocioso de propósito (turno aberto, sem venda há 15 min, `src/sync/ociosidade.py`) e não manda
retrato; só a virada do dia (~06:15) manda um. A nuvem (`backend/alertas_fornecedor.py`) chamava de queda qualquer
turno aberto sem retrato há 60 min, e cada retrato novo (06:15) gerava outro alerta (~07:20 todo dia).

- `caixas_caidos` agora pula a loja que sondou `GET /v1/sync/pedido` há menos de `MINUTOS_SONDAGEM_VIVA` (10 min).
  A sondagem é só memória (`memoria.sondagens()`), não acorda o banco. Queda de verdade cala a sondagem e avisa.
- Carência de `CARENCIA_SEG` (5 min) depois de subir o processo: a memória começa vazia, não avisa queda nenhuma.
- Limite: a sondagem é por loja. Loja com dois caixas e só um caído não é avisada enquanto o outro sondar.
- Testes em `tests/test_central_melhorias.py` (ocioso que sonda não avisa, sem sondar avisa, carência).
- Só nuvem: não precisa de instalador novo, entra no próximo deploy do Render.

# Handoff de 03/12/2026: caixa rápido em loja grande (branch `caixa-rapido-loja-grande`)

O dono quer o caixa "sem engasgo até em computador antigo", pensando em loja de variedades com milhares de produtos.
Medido com 20 mil produtos num banco em disco (offscreen, máquina rápida; computador velho de loja é 5 a 10x pior):

| Operação | Antes | Depois |
|---|---|---|
| Abrir cadastro de produtos | 3.480 ms | ~200 ms |
| Abrir estoque | 1.660 ms | ~400 ms |
| Lançar item (venda com 30 itens) | 32 ms | 18 ms |

- `cadastros.py` e `estoque.py`: a grade mostra só as primeiras `LINHAS_NA_TELA` (500) e avisa; o resto se acha na
  busca. No estoque `self.linhas` continua com a lista inteira (pedido e lista de compras usam).
- `CadastroController.listar(..., limite=)` corta no banco e `contar()` dá o total.
- `_reprecificar_balcao` lia o retrato de preço de cada item duas vezes a cada lançamento, validando datas com
  `strptime`: agora uma leitura por item e a validação fica em memória (`_instante_valido`).
- `caixa._estilo_painel_cartoes` não reaplica estilo igual; cabeçalho da grade do estoque mede 60 linhas.
- Testes em `tests/test_loja_grande.py`. Saiu na 1.14.50. A tabela mede **abrir** a tela; recarregar com ela aberta
  é o handoff de 04/12 (`grade-rapida`).

O que ainda pesa (não mexi): `tema._rolar_conteudo` ao abrir janelas grandes (~250 ms), `estoque._painel` roda duas
vezes por abertura (resumo e lista), `caixa.recarregar` refaz a grade inteira a cada item (~10 ms com 30 itens),
cadastrar produto um a um custa 2,3 ms (importação de 20 mil leva 46 s). Não foi medido em Windows nem em PC fraco.

# Handoff de 03/12/2026: site com visual novo (branch `site-visual-novo`)

O dono mandou um print do celular com o texto por cima do 3D e os dois botões flutuantes cobrindo o "Testar por 7
dias", e pediu "visual novo moderno" no site inteiro. Reescrita completa de `backend/site_web/` (`index.html`,
`estilo.css`, `movimento.js`, `cena.js`, `fonte/cena.mjs`, `termos.html`, `privacidade.html`, `retorno.html`).

- **Identidade** (resumo no topo do `estilo.css`): página clara; tudo que é escuro e arredondado é "o programa"
  (palco 3D, conversa do copiloto, balança, celular) ou a hora de agir (teste grátis, fecho). Verde `#11694f` e menta
  `#55dfb0` são as cores do tema do caixa (`src/ui_qt/tema.py`); amarelo é só marca-texto de coisa grátis. Títulos em
  Bricolage Grotesque, texto em Instrument Sans, Inconsolata só em cupom e visor de balança.
- **Nada por cima de nada**: o hero é texto e botões no meio e o palco 3D num bloco próprio logo abaixo. WhatsApp,
  "Testar grátis" e o atendente ficam numa barra de baixo (`.doca`), que só aparece depois que os botões do topo saem
  da tela e some em cima do formulário de teste (`movimento.js`). No computador vira dois botões no canto.
- **Página mais curta** (16.100 px → 13.600 px no celular): "programas" e "planos" viraram uma tabela só (`#edicoes`,
  com a âncora `#planos` dentro), uma linha por programa; serviços em lista; "sinais", "recursos" e "celular" juntos
  em "Vem em todo plano".
- **Demonstrações em HTML** com a cara do caixa: conversa do copiloto, balança marcando 0,434 kg e a linha da venda,
  passo a passo de quando a internet cai, cupom "Total hoje R$ 0,00" ao lado do formulário de teste. Tocam uma vez
  quando chegam na tela; com movimento reduzido ficam paradas.
- **Cena 3D**: tela do terminal redesenhada como o caixa de verdade (cores do tema, "Frente de caixa", total em
  menta), cupom saindo de dentro da impressora, sem chão com horizonte, sem cartões girando; antialias também no
  celular e até 2x de densidade (antes saía serrilhada). Enquadra pelo tamanho do palco. Arrastar o dedo gira.
  A página abre com a foto da cena (`cena-alta.webp`, `cena-larga.webp`) e a cena viva entra por cima depois do `load`.
- **Cache**: CSS, scripts e fotos saem com `?v=` (`site.versao_arquivos`, hash dos arquivos). Antes o navegador ficava
  até 1 hora com HTML novo e CSS/cena velhos: foi por isso que o dono abriu o site e viu o 3D antigo.
- GSAP, ScrollTrigger e Lenis saíram (não eram mais usados); `backend/site_web/vendor/` não existe mais.
- Política do site: `style-src 'self'` bloqueia `style=""` e `<style>`; tudo vai em classe. Há teste para isso.

Para mexer:
- Cena: editar `fonte/cena.mjs`, reempacotar (`three@0.170.0` e `esbuild` ao lado do fonte:
  `esbuild cena.mjs --bundle --format=esm --minify --outfile=../cena-webgl.js`, mantendo a 1ª linha de licença) e
  tirar as fotos de novo com `fonte/cartaz.py`.
- Fontes: `fonte/fontes.py`. Fonte nova = nome de arquivo novo (o endereço da fonte não leva `?v=`).
- Regras que continuam travadas em `tests/test_site.py`: nada de NFC-e/SEFAZ/"nota fiscal" no site, sem depoimento
  inventado, sem nome de concorrente, clientes citados só os três autorizados.

Pendências / ideias:
- Fotos reais das telas do caixa no site (o `tools/capturar_telas.py` fotografa, mas os produtos de exemplo saem com
  preço irreal: R$ 750,00 a cerveja). Vale uma seção "por dentro do programa" com dados decentes.
- `og:image` ainda é a foto antiga do balcão (`balcao.webp`); trocar pela cena nova exige conferir o WhatsApp com WebP.
- Ramo da EA Superações no site segue "Cliente WillPDV" (o dono não disse o ramo).

# Handoff de 03/12/2026: atendente com IA no site (branch `site-atendente`)

- `backend/site_atendente.py`: `GET/POST /v1/site/atendente`. Sem ferramentas; responde só com `fatos()` (preços de
  `site_precos`, o que o caixa faz) e manda o resto para o WhatsApp. Limites: 20 mensagens por IP por hora e teto
  diário `PDV_SITE_ATENDENTE_DIA` (400); desliga com `PDV_SITE_ATENDENTE=0`; modelo `SITE_ATENDENTE_MODELO` (Haiku).
  Usa a `ANTHROPIC_API_KEY` da nuvem e não grava a conversa. Tela: `backend/site_web/atendente.js` (balão à esquerda,
  só aparece se a rota disser `ativo`). Testes: `tests/test_site_atendente.py`.
- Publicação: os builds levam ~5 min (não 20). Conferir em 6 min e liberar. Juntar mudanças numa versão só.

# Handoff de 03/12/2026: protocolo no cupom fiscal e contingência revisada (branch `nfce-protocolo-e-contingencia`)

- Esquema v63: `nfce_notas.protocolo`. O provedor próprio devolve o protocolo, `_aplicar` grava e o cupom imprime
  "Protocolo de autorização" e "Data de autorização". Notas autorizadas antes disto ficam sem a linha.
- Cupom: a data ao lado do número é a da EMISSÃO (antes era a da autorização, em branco na contingência).
- Contingência: o cupom sai em duas vias (consumidor e estabelecimento); `contingencias()` conta as "atrasadas"
  (mais de 3 dias sem transmitir) e a tela de notas avisa.
- Não feito (ideias): tributos aproximados no cupom (Lei 12.741), cancelar e gerar nova venda, cupom por e-mail.

# Handoff de 03/12/2026: balança lança sozinha e tela de notas organizada (branch `restaurante-balanca-e-notas`)

- Caixa: produto marcado "Balança" pesa e LANÇA no Enter do código quando o peso veio da balança
  (`balanca_lanca_direto`, padrão S, Configurações > Caixa). Peso digitado à mão ainda espera o segundo Enter.
- Notas fiscais (`src/ui_qt/notas_fiscais.py`): período (30 dias por padrão), busca (cupom, nº da nota, CPF/CNPJ,
  chave), chave de acesso com "Copiar chave", botão "Opções da NFC-e" (testar SEFAZ, ligar/desligar, inutilizar) e
  nota autorizada não mostra mais erro de tentativa antiga (`_mensagem`). `FiscalController.notas` ganhou `de`, `ate`
  e `busca`.
- Fila de ideias para restaurante (o dono ainda vai escolher): cancelar e gerar nova venda, cupom por e-mail,
  protocolo de autorização no cupom, taxa de serviço/couvert, divisão de conta, impressão por setor.

# Handoff de 03/12/2026: balança do DeliciOz responde "00.434" + CR (versão 1.14.47)

- A Prix 3 Fit da loja (COM3, 4800, 8N1, sem controle de fluxo) responde ao ENQ com STX + "00.434" + CR, sem ETX.
  `interpretar_peso` aceita esse formato, peso com vírgula e resposta com preço/total; o aviso de erro mostra os
  bytes recebidos por velocidade. Teste com a resposta real em `tests/test_balanca.py`. Não mexer no C14 da balança.
- Sistema antigo da loja tem 2 NFC-e de produção em contingência não transmitidas (728 e 729, série 1): é assunto do
  sistema antigo/contador. O nosso, em produção, começa do 730 (ou outra série).
- Pedido para depois: tela de notas organizada (período, busca, chave, menu de opções, cancelar e gerar nova, e-mail).

# Handoff de 02/12/2026: balança Toledo Prix 3 Fit (branch `balanca-prix3`)

- `src/hardware/dispositivos.py`: a balança agora PEDE o peso (ENQ) e entende o protocolo P05/Prt3 da Toledo
  (`interpretar_peso`: STX ppppp ETX em gramas; IIIII = oscilando, repete até 4 vezes; NNNNN negativo; SSSSS
  sobrecarga). Testa 2400 (padrão da Prix 3 Fit), 9600 e 4800 e guarda a que respondeu. Antes só lia sem pedir, e
  só em 9600: não funcionaria com a Prix. Testado com balança simulada (`tests/test_balanca.py`); falta o primeiro
  teste com a balança de verdade no DeliciOz. Na balança: C14 = P05A (ou Prt3 nas de visor LCD).
- Uso: produto com unidade KG, preço por kg e "Balança" marcada no cadastro; F2 no caixa lê o peso.

# Handoff de 02/12/2026: CNPJ do consumidor na NFC-e (branch `cnpj-na-venda`)

- A pergunta do fechamento e o botão da tela de notas aceitam CPF (11) ou CNPJ (14): `nfce.documento_valido`,
  `nfce.montar` devolve `cnpj_destinatario`, `xml_nfce` grava `<dest><CNPJ>`, o cupom mostra "CONSUMIDOR CNPJ". A
  coluna continua `nfce_notas.cpf` / `vendas.cpf_nota` (guarda só dígitos). Testes em `test_nfce` e `test_nfce_sefaz`.

# Handoff de 02/12/2026: copiloto com foto e NCM pela tabela oficial (branch `copiloto-foto-ncm`)

- Tabela oficial de NCM embutida: `src/fiscal/ncm_oficial.py` (`existe`, `descricao`, `buscar`) lê
  `ncm_oficial_dados.py` (10.516 códigos de 8 dígitos, vigente em 02/12/2026), gerado por
  `python -m tools.atualizar_ncm arquivo.json` (JSON do Siscomex). Os dois módulos estão em `autoteste.MODULOS`.
- Copiloto (`backend/copiloto.py`): ferramenta `consultar_ncm` (tabela + sugestão de `src/fiscal/ncm.py`), campo `ncm`
  em `propor_alterar_produtos` (só passa código que existe na tabela) e fotos: a última mensagem pode levar até 3
  imagens (`imagens: [{tipo, dados base64}]`, JPEG/PNG/WebP, 1,5 MB cada, conferidas pela assinatura do arquivo).
  Não há busca na internet: a consulta é na tabela.
- Caixa: botão "📷 Foto" em `src/ui_qt/copiloto.py` (`reduzir_foto`: JPEG até 1280 px). Web: botão 📷 no widget
  `backend/copiloto_web/` (reduz no navegador; a imagem não fica no localStorage). sw do painel: `painel-v29`.
- Catálogo e sugestão do fumo para enrolar tinham NCM inexistente (24031990): agora 24031900. Teste garante que
  sugestões e catálogos só trazem código da tabela.
- 1.14.43 (Pix, grupo card) liberada. Ainda pendente: mensagem velha em nota autorizada; protocolo no cupom; passo
  Linux do CI com `tools.rodar_testes`.

# Handoff de 02/12/2026: CPF na nota pedido ao fechar a venda (branch `cpf-na-venda`)

- Esquema v62: `vendas.cpf_nota`. Com a NFC-e ligada e `nfce_pedir_cpf` (padrão S, Configurações > Integrações), o
  caixa Qt pergunta o CPF antes de fechar (`caixa._pedir_cpf_da_nota`; Enter em branco = sem CPF, Esc volta).
  `FiscalController.cpf_da_venda` valida e grava; `registrar_novas` copia para `nfce_notas.cpf`. Testes em `test_nfce`.
- Em andamento na branch `copiloto-foto-ncm` (WIP): tabela oficial de NCM embutida (`src/fiscal/ncm_oficial.py`,
  gerada por `tools/atualizar_ncm.py`), copiloto propondo NCM e recebendo foto.

# Handoff de 02/12/2026: NFC-e própria autorizando no DeliciOz; Pix com grupo `card` (branch `nfce-pix-grupo-card`)

- Com a 1.14.42 a 297 sumiu. Veio 245 (CNPJ não credenciado): o dono credenciou no portal da NFC-e de SP e as notas
  1 e 2 da série 1 foram AUTORIZADAS em homologação (débito).
- Pix voltou 391 (dados do cartão não informados): `xml_nfce.CARTAO` agora inclui o 17. Teste em `test_nfce_sefaz`.
- Pendências vistas na tela: mensagem velha ("Sem conexão... SSLError") fica em nota já autorizada; conferir se o
  protocolo de autorização sai no cupom; relógio do PC da loja 2 min adiantado.
- CI: o passo Linux roda `unittest discover` em série e um teste Qt travou uma vez no commit 3d7b431 sem dizer qual
  (re-rodado). Proposta: usar `tools.rodar_testes` também no Linux.

# Handoff de 02/12/2026: NFC-e 297, a causa de verdade (branch `nfce-297-e-teste-da-data`)

- DeliciOz, homologação: a nota voltou 297 (assinatura difere do calculado). A troca do envelope (1.14.41) NÃO era a
  causa. Eram duas coisas:
  1. `assinatura._c14n` pedia ao lxml o C14N de um pedaço da árvore; com o namespace vindo do pai, os netos saem com
     `xmlns=""`. Resumo e assinatura eram feitos sobre esse texto errado e `verificar` errava igual, por isso todo
     teste passava. Agora o elemento é relido sozinho antes de canonicalizar. Conferido com o vetor oficial do
     XML Signature (merlin, RSA-SHA1): o novo confere, o antigo não.
  2. A `<NFe>` no lote e o `<evento>` no `envEvento` têm de levar o `xmlns` deles (Manual, "Declaração namespace");
     o `append` do lxml apagava. Lote, evento e envelope agora são montados como texto (`cliente.solto`,
     `corpo_autorizacao`, `evento_cancelamento` devolvem `str`); o nfeProc guarda a nota como foi assinada.
- Testes novos conferem SEM o programa (`confere_sem_o_programa` em `tests/test_nfce_sefaz.py`): resumo pelo texto
  bruto e `SignedInfo` canônico escrito à mão. Não trocar pela conferência do programa.
- CI vermelho na main desde 03/12 00:00 UTC: `tests.test_ponte_pdv.TesteServicoPonte` usava o relógio de verdade e a
  licença de teste (03/10/2026 + 60 dias) venceu. O `setUp` agora fixa o relógio como o `BaseTeste`.
- A 1.14.41 foi construída mas ficou em piloto (não resolve a 297). Publicar a 1.14.42 com esta correção.
- Falta: ver a primeira nota AUTORIZADA em homologação. No DeliciOz: instalar por cima e "Reenviar selecionada". Podem
  aparecer outras rejeições de regra de negócio depois que a assinatura passar (responsável técnico em branco, ST).

# Handoff de 02/12/2026: NFC-e própria confia na cadeia ICP-Brasil (branch `nfce-cadeia-icp`)

- Primeiro teste real (DeliciOz, homologação): certificado abriu, "Testar SEFAZ" deu SSLError (servidor da SEFAZ-SP
  é ICP-Brasil, fora do certifi). `src/fiscal/sefaz/cadeia_icp.py` traz 184 certificados (raízes v5–v12 e ACs, só os
  que sobem por assinatura até uma raiz; fonte ITI ACcompactado.zip). `cliente.cadeia_confiavel()` junta certifi +
  ICP num .pem na pasta temporária e vai em `verify=`.
- Caminho do .pfx aceita aspas ("Copiar como caminho"); senha do certificado e tokens (`tipo == "segredo"`) ficam
  ocultos na tela de configurações.

# Handoff de 02/12/2026: busca de rascunho com --paginate (branch `corrige-busca-rascunho`)

- Os workflows de instalador procuravam o rascunho em `releases?per_page=100` do willpdv-downloads; com mais de 100
  publicações o rascunho novo ficava fora da 1ª página e a 1.14.39 falhou com "rascunho não encontrado". Agora toda
  busca usa `gh api --paginate`. Nem assim: a lista REST não traz mais os rascunhos (o rascunho existe, visto na página).
  Agora a busca do id também pergunta pelo GraphQL (`releases` com `tagName`). Teste em `tests/test_apps_desktop.py` (TesteBuscaDeRascunhos).

# Handoff de 02/12/2026: Copiloto (IA) na central, retaguarda, painel do dono e caixa (branch `copiloto`)

- Nuvem: `backend/copiloto.py`. Conversa com ferramentas (Claude via API; modelo `COPILOTO_MODELO`, padrão Haiku).
  Consulta: produtos (espelho `cadastro:produtos`), vendas (`painel_vendas`), caixas, contas, alterações recentes; na
  central também `listar_lojas`. Altera só por proposta assinada (HMAC com `PDV_API_TOKEN`): preço/custo/nome/estoque
  mínimo (`cadastro.salvar`), estoque (`estoque.movimento`) e produto novo (`produtos.importar`). Nada grava sem a rota
  `/confirmar`. Fora de propósito: vender, cancelar, turno, sangria, NFC-e, senhas.
- Rotas: caixa `/v1/copiloto*` (token da loja), dono `/v1/painel/copiloto*`, central da loja
  `/v1/fornecedor/lojas/{chave}/copiloto*`, central geral `/v1/fornecedor/copiloto*` (audita "copiloto").
- Cobrança: loja usa a cota de IA da central (`ia_lojas`, precisa estar ativa); fornecedor conta em `CENTRAL`.
- Telas: widget único `backend/copiloto_web/` (servido em `/copiloto/`), montado por `central_web`, `retaguarda_web` e
  `painel_web` (sw `painel-v28`). Caixa: botão "✦ Copiloto" no cabeçalho da Visão geral → `src/ui_qt/copiloto.py`
  (exige o acesso do cadastro de produtos), rede em `src/sync/copiloto.py`.
- Precisa de `ANTHROPIC_API_KEY` no Render. Testes: `tests/test_copiloto.py`.

# Handoff de 02/12/2026: vendas do caderno (branch `vendas-do-caderno`)

- Retaguarda > Loja > "Vendas do caderno": planilha (uma linha por produto: Data, Hora, Venda, Produto/Código,
  Quantidade, Preço/Total, Pagamento) → prévia `POST .../caderno/planilha` (`backend/vendas_caderno.py`, confere com o
  espelho `cadastro:produtos`) → comandos `vendas.caderno` (até 300 vendas / 55 KB cada).
- Caixa: `RetaguardaController._vendas_caderno` (tudo ou nada; produto por código ou nome, preço do cadastro se vazio,
  pagamento por nome; uuid5 do comando: não duplica) → `CaixaController.registrar_venda_caderno`.
- Venda do caderno: `vendas.origem = 'caderno'` (esquema v61), fechada no dia dela, sem turno, sem cupom, sem baixa de
  estoque, sem NFC-e (`fiscal_controller.registrar_novas` pula). Relatórios mostram "Caderno" no lugar do cupom.
- Sem "desfazer" ainda: apagar um lote errado é manual. Testes: `tests/test_vendas_caderno.py`.
