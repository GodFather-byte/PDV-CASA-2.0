# Retaguarda na nuvem

A retaguarda é a parte do sistema que administra a loja sem estar no caixa: cadastros, preços, estoque,
contas e configurações. Ela fica na nuvem, em `/retaguarda/`, e vale para o WillPDV (boate e bar), o
Will Adega e o Will Restaurante. Quem usa:

- **o dono**, pelo painel do dono (aba Produtos, botão **Abrir a retaguarda**), nas lojas dele;
- **o fornecedor**, pela central (ficha da loja, aba Suporte, **Abrir a retaguarda da loja**), em qualquer loja.

## Como funciona

1. O caixa sobe um **espelho** dos cadastros, das configurações e do financeiro. É o que a página mostra.
2. Cada alteração feita na página vira um **comando** na fila da loja, com a situação *Aguardando o caixa*.
3. Na sincronização seguinte o caixa busca os comandos e aplica **pelas mesmas regras das telas do PDV**.
   O que a tela recusaria é recusado, com a mesma mensagem.
4. O caixa responde *Aplicada* ou *Recusada pelo caixa* (com o motivo) e sobe o espelho atualizado.

A alteração não grava na loja na hora: o caixa, com a loja aberta e o envio para a nuvem ligado, busca em
seguida (em geral em menos de meio minuto; com o programa atualizado, em poucos segundos). Com o caixa
desligado, a alteração espera na fila; dá para cancelar enquanto ele não buscou. Importação recusada tem
**Enviar de novo** em Alterações enviadas. Vale a alteração que chega por último, na retaguarda ou no caixa.

## Ligar (uma vez, no caixa)

Em **Configurações > Nuvem**, com o **Painel do dono** já ligado, marque **Retaguarda na nuvem**. Ela nasce
desligada: enquanto estiver assim, nada sobe e nenhuma alteração de longe é aceita (o caixa recusa todas).
Desligar no caixa é também o jeito de cortar o acesso remoto.

## O que dá para fazer

| Área | O quê |
|---|---|
| Produtos e estoque | Cadastrar, alterar (preço, custo, promoções, campos da adega, fiscal), desativar e excluir produtos; grupos, subgrupos, unidades, alíquotas, observações e setores de impressão. Na lista de produtos, **Reajuste %** por categoria, **Margem %** (markup ou margem sobre o custo, nos marcados ou na categoria), **Editar marcados** (preço, categoria, estoque mínimo, ativar ou inativar) e edição direto na grade (preço, custo e estoque, com **Salvar da grade**), sempre com prévia. **Importar planilha** lê o CSV do **Exportar planilha** (e também Excel): casa por código de barras ou código interno, coluna vazia não apaga, dá para mudar só o custo, o estoque substitui ou soma, e a prévia mostra antigo → novo, o que será criado, o que não muda e as linhas com erro. **Baixar modelo** traz um CSV de exemplo. **Desfazer última importação** manda o caixa voltar atrás. **Duplicados** aponta código de barras repetido ou nome parecido, sem apagar. **Histórico de preços** lista as alterações pedidas por aqui. Na ficha do produto, **Movimentar estoque**: entrada, saída, contagem, quebra e descarte, com motivo. Filtros prontos (estoque no mínimo, sem estoque, sem preço, sem custo, abaixo do custo, margem abaixo de 15%, sem NCM, sem código de barras, sem foto) com a contagem em cima da lista, ordenação pela coluna, **Exportar planilha** (CSV) e **Duplicar**. **Foto e código de barras**: o botão busca o nome e a foto na base pública Open Food Facts (a nuvem consulta e mostra a miniatura; o caixa baixa a foto ao aplicar), ou o dono tira/escolhe a foto no celular (reduzida a até 480 px antes de enviar). Comando `produto.foto`. |
| Pessoas | Operadores (com nível e senha), cargos, clientes, fornecedores, garotas e bairros de entrega. |
| Financeiro | Formas de pagamento, plano de contas e sub planos; **Contas a pagar** (lançar, quitar, desfazer a quitação e excluir); **Caderneta** (quem deve, só consulta). |
| Loja | Configurações de aparência, caixa, estoque, impressão, mesas e módulos. |
| Alterações enviadas | A fila e o histórico de 90 dias: quem pediu, quando, e a resposta do caixa. |

Só aparece o que a casa usa: cadastro de módulo desligado (garotas num restaurante, por exemplo) não sobe.

### Importar planilha de produtos

Na lista de produtos, **Exportar planilha** baixa o CSV (separador `;`, com o marca de UTF-8 e o código de barras
como texto). Edite no Excel e volte em **Importar planilha**. Dá para baixar um **modelo** com as mesmas colunas.

A prévia, antes de confirmar, separa o que será criado, o que muda (preço, custo, estoque, categoria, ativo:
valor antigo → novo), o que está igual e as linhas com erro (preço inválido, EAN com dígito errado, código
repetido na planilha, código em notação científica). Coluna vazia não apaga o que já está no caixa: uma
planilha só com custo, por exemplo, não mexe no preço. Estoque **substitui** o saldo (é o caso do CSV
exportado, em que a coluna é o saldo) ou **soma** o número ao saldo.

Confirmar manda a mesma fila que o restante da retaguarda (`produtos.importar`; inativar um produto que já
existe também vai em `cadastro.salvar`, para um caixa ainda não atualizado não reativar sem querer).
**Desfazer última importação** só fica disponível depois que o caixa aplicou. Produto novo que já foi vendido
não é apagado: no máximo fica inativo.

A mesma prévia vale para o **Importar planilha** do painel do dono. Lá, coluna vazia também não apaga mais.

### Estoque e lançar uma compra

**Agora > Estoque** mostra o que contar hoje, o que vai faltar, o que comprar e quanto o estoque custou no mês. **Lançar uma
compra** lê o QR do cupom (São Paulo), a foto da nota ou a lista na mão e manda o caixa dar a entrada com o custo. O guia é o
[ESTOQUE_INTELIGENTE.md](ESTOQUE_INTELIGENTE.md).

### Contagem pelo celular

Em **Produtos e estoque > Contagem pelo celular**, abra a retaguarda no Chrome do celular, toque em **Ligar a câmera**
e aponte para o código de barras: cada leitura soma 1 no produto (dá para corrigir a quantidade na lista ou digitar o
código). Código que não está cadastrado vai para a lista **Não cadastrados**, com o botão **Cadastrar com a IA**: o
copiloto abre com o código de barras já escrito, você completa nome e preço e confirma a proposta. No fim, **Conferir a
contagem** mostra sistema, contado e diferença; o estoque só muda em **Aplicar no estoque** (o caixa aplica na próxima
sincronização). O que não foi contado fica como está. Fardo e combo não entram: conte a unidade.

### Códigos e catálogo

Para vender tudo no leitor, até o que não tem embalagem (cigarro solto, dose, combo). Feito de longe, pelo dono ou pelo fornecedor:

1. **Dar código**: os produtos sem código aparecem em três grupos, com os sem embalagem já marcados. O código vai ao caixa pela fila
   da retaguarda, em qualquer versão do programa. Nome, preço e estoque não mudam, e quem já tem código fica como está.
2. **Imprimir**: a folha só com os marcados, ou o **livro com todos** (índice, uma seção por folha, aba na lateral, margem para furar).
   Dá para imprimir ou salvar em PDF antes de o caixa receber. Os quadros têm folga em volta, para plastificar.

Dois tipos de código, os dois da faixa de uso interno:

- **sem embalagem**: 13 números começando com 21, no campo Código de barras;
- **com embalagem, caixa ou fardo**: 8 números começando com 2, no campo **Atalho**. O Código de barras fica livre para o número da
  embalagem: quando alguém gravar, o caixa aceita os dois. Não apague o atalho: o livro impresso depende dele.

O código sai do nome do produto e é o mesmo em todos os caixas da rede. Se outro caixa já tem o código daquele nome, usa esse. Número
interno com zeros na frente (0000000000211) não conta como código. O gerador do caixa (Etiquetas) usa o número do produto naquele
computador e serve só para loja de um caixa.

### Composição e escolhas

Em **Produtos e estoque > Composição e escolhas** dá para montar o que cada produto leva junto: os itens que saem do
estoque em toda venda (a dose é uma fração da garrafa), as perguntas que o caixa faz na venda (qual energético vai) com
a baixa de cada opção, criar dose a partir da garrafa e copiar para outros produtos. Detalhes em
`docs/COMPOSICAO_E_ESCOLHAS.md`.

## O que não dá (de propósito)

- **Venda, caixa e turno** continuam só no PDV.
- **Endereço e token da nuvem, e-mail, pastas de backup e integrações** só mudam no próprio caixa.
- **Receber caderneta** é no caixa (entra no turno).
- **Nota de compra** segue o caminho das Notas do dono (`docs/PAINEL_DONO.md`): o XML sobe pelo painel e o
  gerente confere no caixa.
- Ver ou clicar na tela do caixa ao vivo: use um programa de acesso remoto (RustDesk, AnyDesk).

## Segurança

- Senha de operador, token e segredo **não sobem** no espelho. A senha digitada para um operador novo fica
  na fila só até o caixa buscar; depois a nuvem a apaga do comando, e a página nunca a mostra.
- O dono só alcança as lojas da sessão dele; o fornecedor entra pela sessão da central, e cada alteração
  pedida por ele fica na auditoria da central (ação `retaguarda`).
- No caixa, cada comando fica em `retaguarda_comandos` (quem pediu, quando, resultado) e as mudanças nos
  cadastros passam pela auditoria normal do PDV. Lançamentos de estoque e contas saem em nome do primeiro
  gerente ativo.
- Limites: 300 alterações esperando por loja, 64 KiB por alteração, 6 MiB por seção do espelho.

## Onde está no código

| Parte | Arquivo |
|---|---|
| Espelho e aplicação dos comandos no caixa | `src/controllers/retaguarda_controller.py` |
| Rede do caixa (sobe o que mudou, busca e confirma) | `src/sync/retaguarda.py`; gancho em `sincronizador.py` e `painel_envio.py` |
| Nuvem (espelho, fila, rotas do dono, do fornecedor e do caixa) | `backend/retaguarda.py` |
| Página | `backend/retaguarda_web/` |
| Testes | `tests/test_retaguarda.py`, `tests/test_importacao_painel.py`, `tests/test_retaguarda_filtros.py` |

## Rotas da API

| Rota | Quem | O quê |
|---|---|---|
| `GET /v1/painel/retaguarda` | sessão do dono | esquema das telas, seções do espelho e quantas alterações esperam |
| `GET /v1/painel/retaguarda/cadastro/{entidade}?busca=&pagina=&inativos=` | sessão do dono | linhas do cadastro (100 por página) e as alterações pendentes dele |
| `GET /v1/painel/retaguarda/financeiro` | sessão do dono | contas e devedores |
| `GET /v1/painel/retaguarda/comandos` | sessão do dono | fila e histórico |
| `POST /v1/painel/retaguarda/comandos` | sessão do dono | pede uma alteração: `{tipo, dados, resumo}` |
| `DELETE /v1/painel/retaguarda/comandos/{id}` | sessão do dono | cancela, se o caixa ainda não buscou |
| as mesmas em `/v1/fornecedor/lojas/{chave}/retaguarda...` | sessão da central | o fornecedor, em qualquer loja (auditado) |
| `POST /v1/retaguarda/espelho` | token da loja | o caixa sobe uma seção do espelho |
| `GET /v1/retaguarda/comandos` | token da loja | o caixa busca as alterações pendentes (20 por vez) |
| `POST /v1/retaguarda/confirmar` | token da loja | o caixa conta o resultado de cada uma |

Tipos de comando: `cadastro.salvar`, `cadastro.excluir`, `estoque.movimento`, `config.salvar`,
`conta.incluir`, `conta.alterar`, `conta.quitar`, `conta.desfazer`, `conta.excluir`. Dinheiro em centavos
inteiros, quantidade em número, sim/não em 0 ou 1, data em `YYYY-MM-DD`.
