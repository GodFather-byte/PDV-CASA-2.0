# Handoff: pacote 1.15 (em andamento)

Pedido do dono em 31/12 11:55, tudo num pacote só: caixas separados no balcão e juntos no painel, custo separado do lucro,
cadastro de produto melhor, configurações organizadas, atualização automática com as novidades de cada versão, visual
próprio da E&A Superações, aplicativo Android do painel e da central, nuvem reforçada e coisas novas nas duas páginas.

## Pronto e na nuvem

- **Nuvem reforçada** (#298): até 7 conexões, nenhuma presa enquanto a IA ou o e-mail respondem, índices nas vendas, 503 com
  recado em vez de travar e o vigia do GitHub (`vigia-nuvem.yml`) a cada 30 min.
- **Custo x lucro** (`backend/separacao.py`, `painel_web/separacao.js`): do que entrou separa mercadoria, taxa das
  maquininhas, comissão, despesa da casa (rateada por dia) e lucro. A conta sempre fecha em centavos. Venda sem custo
  cadastrado vai para "a conferir" e nunca vira lucro; com muita venda assim a tela diz "Falta custo" em vez de um número.
  O dono preenche o custo ali mesmo: o preço de custo vai para o caixa pela fila da retaguarda.
- **Caixas da mesma rede** (`backend/rede_produtos.py`, `painel_web/rede.js`): cada caixa é uma loja com o banco dele. O
  painel soma vendas e estoque, mostra preço diferente e produto que falta num deles, e iguala. Casa por código de barras e
  depois por nome igual; **nunca** pelo código curto, que cada caixa numera do seu jeito. Estoque não é mexido.
- `lojas.unidade` ("Loja 2") junta os caixas do mesmo endereço; a central preenche em "Loja física".
- Na retaguarda, "Valer também nos outros caixas" manda a mesma alteração para os irmãos.

## Regras que continuam valendo

- **Não trocar o arquivo `PDV_LICENCA_CHAVE` do servidor**: licenças, backups da nuvem e avisos do celular dependem dele.
- Backup antigo (`cifrado = 1`) só abre com o código de instalação da época.
- `edicao.ocultas_na_loja` decide quais configurações cada loja vê: caixa, espelho e nuvem usam a mesma regra.
- Leitura X e Redução Z sempre pedem supervisor ou ADM; parcial de longe só pelo login do dono ou da central.
- Caixa 2 em rede não vende sem o principal: só deixa de congelar. O dono não quer mais ligar caixas novos em rede.
- Quem gravar `PedidoOnline` por outro caminho precisa chamar `sem_pedidos.chegou`.

**Próxima versão, já combinada: maquininha Mercado Pago Point em todas as lojas.** Regra do dono: sempre dois caminhos,
mandar para a Point ou só lançar no sistema. Na boate a maquininha vai até o quarto e o pagamento é lançado depois.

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
