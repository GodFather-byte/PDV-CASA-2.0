# Handoff: tela do cliente (entra na versão depois da 1.15.1)

Dono, 31/12 20:33: "essa que mostra uma tela pro cliente ver eu achei top". Escolheu uma das 10 melhorias sugeridas; as outras nove e
a leva seguinte esperam a palavra dele (lista no fim deste bloco).

- **Tela do cliente** (PR 308): segundo monitor ou TV com a venda, o QR do Pix, o troco e, parada, a vitrine da loja. Dados em
  `controllers/tela_cliente_controller.py`, desenho em `ui_qt/desenho_cliente.py`, janela e monitor em `ui_qt/tela_cliente.py`. Nasce
  desligada; liga em Configurações > Tela do cliente. Falta ver numa TV de verdade.
- **Não juntar na main antes de publicar a 1.15.1**, que sai da main. Ao juntar, subir `src/versao.py` e escrever `core/novidades.py`.
- Sugeridas e ainda sem o sim dele, na ordem: retirada do dono no fechamento; botões de troco; troca rápida de operador (4 números ou
  crachá); liberar pelo celular; leve junto; comanda pelo celular na boate; contagem do dia; reposição da geladeira; som e letra grande.
  Depois: comprovante por QR, total da maquininha no fechamento, preços na TV, avaliação no Google, validade, meta do dia, pontos,
  ingresso antecipado, reserva de mesa com sinal e painel de chamada.
- Casa Verde: nenhum produto tem custo, e por isso o painel não calcula o lucro. Com o custo dos 10 que mais vendem, cobre 99% das vendas.

# Versão 1.15.1

Dono, 31/12 18:21, depois de ver o caixa da E&A: "ficou top demais, depois pegar a ideia desse pra por nos outros mas só que sem
exclusividade". É a **cara da loja** em todas as edições, junto com as correções que estavam na fila.

## O que entrou na 1.15.1

- **Cara da loja** (`core/visual_da_casa.py`, `core/cores_da_casa.py`, `core/identidade_visual.py`): a logo de Dados da loja na entrada,
  no menu, no alto e no fundo do caixa; botões, total e foco na cor dela. Configurações > Aparência > Cor do caixa, com amostra
  antes de salvar. Sem logo, verde; "Como era antes" volta às cores antigas. Nome, ícone, atalho e aplicativo próprios continuam
  só para quem tem marca exclusiva (`core/marca.py`), que vale mais que tudo isto.
- **Logo pelo celular**: comando `loja.logotipo` da retaguarda (só para caixa 1.15.1; a nuvem recusa antes). A imagem sai do banco da
  nuvem assim que o caixa aplica. Tabela local nova `loja_imagens`, sem subir a versão do banco.
- Sumiu o "Piloto Qt • Interface em validação" da entrada do WillPDV.
- Servidor do caixa principal para na hora no Windows (#303).
- Comanda com tentativa de Pix ou pedido do totem volta a poder ser juntada, e a limpeza de movimento volta a rodar em loja com Pix,
  totem, quartos, drinks ou NFC-e (#305). Tabela nova presa à venda ou ao turno: `tests/test_venda_com_cobranca.py` cobra o tratamento.
- Recolher pela central uma versão que subiu o banco não faz mais o caixa voltar para uma que não o abre (#306). **A 1.15.0 não tem esta
  trava**: caixa na 1.14.63 ou antes (banco 64) deve ir direto para a 1.15.1.

## Publicação

- **1.15.0**: piloto na CASA-VERDE (preparada, entra quando abrirem o programa) e na E&A (o caixa 2 já está nela desde 31/12 17:45, sem
  erro). As outras lojas ainda estão na 1.14.x.
- **1.15.1**: publicar como piloto depois da virada, não durante a noite de 31/12. As outras lojas pulam direto para ela, com o OK do dono.
- Faltam as logos de Casa Verde, DeliciOz, Resenha 011 e Belo Grill: nenhuma está cadastrada. A do Império está, em tamanho pequeno.

## Regras que continuam valendo

- **Não trocar o arquivo `PDV_LICENCA_CHAVE` do servidor**: licenças, backups da nuvem e avisos do celular dependem dele.
- **Não trocar `PDV_ATUALIZACAO_CHAVE`**: assina as atualizações e também gera a chave dos aplicativos Android.
- Backup antigo (`cifrado = 1`) só abre com o código de instalação da época.
- `edicao.ocultas_na_loja` decide quais configurações cada loja vê: caixa, espelho e nuvem usam a mesma regra.
- Leitura X e Redução Z sempre pedem supervisor ou ADM; parcial de longe só pelo login do dono ou da central.
- Caixa 2 em rede não vende sem o principal: só deixa de congelar. O dono não quer mais ligar caixas novos em rede.
- Quem gravar `PedidoOnline` por outro caminho precisa chamar `sem_pedidos.chegou`.

**Maquininha Mercado Pago Point: pronta na branch `maquininha-dois-caminhos` (PR 304, rascunho) e parada.** Dono, 31/12 16:32: ainda não é
para levar aos caixas, porque falta criar as contas do Mercado Pago dos clientes. Não juntar nem publicar até ele pedir; as próximas versões
dos caixas saem sem ela. Regra dele: sempre dois caminhos, mandar para a Point ou só lançar no sistema.

## Continua pendente com o dono

- Homologar no tablet/iPhone, na rede da loja e na impressora USB de verdade.
- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha: o totem local cobre o salão; o QR
  da nuvem segue pendente.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Planilha de produtos: juntar duplicados sozinho, planilha de foto e de campos fiscais, e histórico de preço além dos 90
  dias da fila.
- IA: colar `GEMINI_API_KEY` no Render e decidir a IA padrão das lojas (Gemini grátis ou Claude).
- EA-SUPERACOES2: o caixa principal não fala com a nuvem desde 27/12 01:00 e o backup dele (26/12) é do formato antigo. Se
  o computador morreu, só o código de instalação de 10/11 abre esse backup: não gerar kit novo antes.
- Backups antigos da Casa Verde (30/11, 4 MB) e da Resenha 011 (até 17/12): abrem só com os códigos de instalação
  anteriores aos kits de 20/12 e 23/12, se ele ainda os tiver.
- Aviso no celular: ninguém ligou ainda; a primeira notificação de verdade é a prova.
- Play Store: só ele abre a conta (US$ 25, documento). Conta pessoal nova pede 12 testadores por 14 dias.
