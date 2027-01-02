# Handoff: 1.17.0, maquininhas da Casa Verde (branch `maquininha-duas-contas`)

Dono, 02/01 11:05 a 11:09: a Casa Verde é a **piloto das maquininhas**. São duas Point Smart 2, uma só para o Pix e outra só para débito e
crédito, em contas diferentes do Mercado Pago. Guia em `docs/MAQUININHA.md`. Substitui o PR 304.

- Gerar **só a edição willpdv**: as E&A são willadega e seguem na 1.16.0. Nasce desligada.
- O dono cola os dois Access Tokens no caixa. Falta a prova com cartão e Pix de verdade, e a devolução.
- A busca de cobrança por referência só é garantida pela documentação para vendas de internet; se não achar, quem responde é o operador.
- A 1.16.0 saiu como piloto em 01/01 23:17. O celular (PR 313) passa a ser a 1.18, e depois dele o servidor da loja (PR 314).

# Estoque inteligente (branch `estoque-inteligente`) e versão 1.15.1

## Estoque inteligente (versão 1.16.0, PR 309): pronto na branch, fora das lojas

Dono, 31/12 22:21: "quero mais atualizações na questão de controle de estoque, o que há de mais moderno no mundo que você possa
programar", sem a tela do cliente e sem a maquininha. Guia: `docs/ESTOQUE_INTELIGENTE.md`.

- **Não juntar na main antes de a 1.15.1 sair como piloto** (01/01, 09:20): a publicação usa o que estiver na main. A versão e as
  novidades já estão escritas (acertar a data em `core/novidades.py`). Juntar publica a nuvem; só depois dela no ar gerar os caixas.
  O PR 304 (maquininha) também se chama 1.16.0: quando ele andar, troca de número.
- **Falta a prova com um cupom de verdade**: a leitura foi conferida numa página real do Assaí (exemplo de um projeto público, bateu no
  centavo), mas ninguém confirmou ainda que a Fazenda de São Paulo responde para o servidor do Render. Se recusar a nuvem, o log mostra
  `Cupom: ... recusado` e o caixa busca pela internet da loja (`cupom.ler`). A foto pela IA não depende disso.
- **Dois caixas na mesma prateleira** (E&A Loja 2: `EA-SUPERACOES2` e `EA-SUPERACOESCX2`): a soma, a contagem e a compra são na nuvem; o
  caixa recebe `prateleira_dividida` na resposta do espelho e esconde a contagem do dia.
- Números reais de dezembro que guiaram as regras: 81 produtos negativos no caixa 2, 51 doses e combos com estoque próprio, 20 produtos
  fazem de 57% a 72% da venda.
- Ideias que ficaram para depois: garrafa aberta (rendimento em doses), validade, reposição da geladeira, contagem por voz.

# Versão 1.15.1

Dono, 31/12 18:21, depois de ver o caixa da E&A: "ficou top demais, depois pegar a ideia desse pra por nos outros mas só que sem
exclusividade". É a **cara da loja** em todas as edições, junto com as correções que estavam na fila.


## Códigos e catálogo na retaguarda (01/01, só nuvem)

Dono: "quero que você adicione esse sistema de criar código de barras na retaguarda das lojas... criar tipo um catálogo". Pronto e
independente da versão do caixa (usa `cadastro.salvar`). Regras em `docs/RETAGUARDA.md`. Depois ele pediu o livro com todos os
produtos: quem tem embalagem ganha EAN-8 no atalho, para não ocupar o lugar do código de fábrica. No caixa 2 da E&A, 121 produtos têm número
interno no lugar do código (0000000000211): a tela os trata como sem código. Os códigos da E&A foram para a fila em
01/01 (confira em Alterações enviadas se os caixas aplicaram). Falta a prova com o bipador e o papel.
Ideias combinadas e não feitas: ler o código pela câmera direto na ficha do produto; IA procurando código pelo nome na internet
(só como sugestão com link; a busca do Google não entra na cota grátis do Gemini).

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
