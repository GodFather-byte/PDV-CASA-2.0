# Composição e escolhas do produto

O que um produto leva junto quando é vendido. São duas partes, as duas na aba **Composição** do cadastro do produto:

| Parte | O que é | Exemplo |
|---|---|---|
| **Sai do estoque em toda venda** | Itens fixos (a composição). Vender 1 baixa cada item, na quantidade cadastrada. | Dose de Black Label: 0,05 da garrafa de 1 litro. Balde: 6 long necks. |
| **O caixa pergunta na venda** | Escolhas do cliente, em perguntas com mínimo e máximo. Cada opção pode cobrar a mais e pode dar baixa num produto do estoque. | Pergunta "Energético": Red Bull, Red Bull Tropical, Sem energético. |

A opção **ligada ao estoque** baixa o produto escolhido (a lata de Red Bull Tropical); a opção **sem baixa** é só
comercial (ponto da carne, "sem energético"). O campo **Descrição (o que acompanha)** do cadastro (antes "Texto para sugestão") é a descrição do produto:
aparece no cardápio digital, na tela do caixa ao achar o produto e na pergunta da venda ("Acompanha gelo e copo").

## Na venda

- Ao lançar um produto com pergunta, o caixa abre **"Qual energético?"** com as opções numeradas e o saldo de cada
  uma. Com uma pergunta só, de escolha única, a tecla do número já lança; nos outros casos, número marca e Enter lança.
- A opção ligada ao estoque também pode ser escolhida **bipando o produto** (a lata do energético). Uma leitura do
  leitor nunca é confundida com a tecla de uma opção: código que não é de nenhuma opção só mostra o aviso.
- A escolha aparece junto do nome do item na venda e na via de preparo (sem preço quando não cobra a mais).
- A baixa acontece no fechamento da venda, pelo que ficou gravado no item: mudar o cadastro depois não muda uma venda
  já lançada. Cancelar a venda ou devolver o item devolve a garrafa e a escolha para o estoque.
- O custo da venda (margem dos relatórios) soma os itens fixos e a opção escolhida.
- Loja que **não vende sem estoque** (`permitir_venda_sem_estoque` desligado): a opção sem saldo fica travada na
  pergunta, e o fechamento recusa a venda se faltar.

## Montar mais rápido

- **Criar dose** (lista de produtos, com a garrafa selecionada): informa os ml da garrafa (lidos do nome, quando ele
  diz) e os ml da dose; o programa cria o produto "DOSE ..." com a fração certa e mostra doses por garrafa, custo e
  margem. Pode nascer com as perguntas de outra dose.
- **Copiar composição** (lista de produtos): leva as perguntas (e, se marcado, os itens fixos) do produto selecionado
  para vários outros de uma vez. É como se mantém todas as doses com as mesmas opções de energético: mudou em uma,
  copia para as outras.
- **Duplicar** (lista de produtos): abre um produto novo igual ao selecionado, com a composição e as perguntas;
  muda o nome (e o preço, se for o caso) e salva. Código de barras, código e atalho não são copiados.
- **Copiar de outro produto** (dentro da aba): traz para a tela o que outro produto tem; nada grava até Salvar.
- Produto usado numa composição ou numa opção com baixa passa a **controlar estoque** sozinho.

## Pelo celular (retaguarda na nuvem)

Em **Produtos e estoque > Composição e escolhas**: lista o que cada produto leva, **Montar um produto**, **Criar
dose** e **Copiar para outros**. A página só monta o pedido; o caixa aplica na sincronização seguinte e a resposta
aparece em "Alterações enviadas". A tela só libera quando o caixa da loja está numa versão que manda a seção
`fichas` (1.14.55 ou mais nova).

## Pela IA (copiloto)

Dá para pedir por conversa: "crie a dose de Black Label de 50 ml a R$ 35", "na dose pergunte qual energético vai e dê
baixa no escolhido", "monte um combo com 6 long necks por R$ 50", "deixe todas as doses com as mesmas perguntas". A IA
busca os produtos, faz a conta e mostra um cartão com o que vai mudar; só grava quando você toca em **Confirmar**. O
que depende de um produto que ainda não existe (a pergunta de uma dose recém-criada) ela propõe depois que o caixa
aplicar a criação. Ferramentas em `backend/copiloto.py` (`propor_composicao`, `propor_criar_doses`,
`propor_criar_combo`, `propor_copiar_composicao`, `ver_composicao`).

## Regras que protegem o estoque

- A opção não pode dar baixa no próprio produto nem num produto que já é feito dele.
- Produto com casco vinculado não entra em composição nem em opção com baixa.
- Produto que é insumo de uma composição ou opção de uma escolha não pode ser excluído do cadastro.
- O cardápio digital recebe as perguntas **sem** o vínculo com o estoque da loja.

## Onde está no código

| Parte | Arquivo |
|---|---|
| Contrato das escolhas (vínculo, retrato, consumo) | `src/core/opcoes_produto.py` |
| Cadastro das escolhas, saldo para a venda | `src/controllers/opcoes_produto_controller.py` |
| Composição, dose, cópia (`ficha`, `definir_composicao`, `criar_dose`, `copiar_ficha`) | `src/controllers/produto_controller.py` |
| Baixa, devolução e custo com a escolha | `estoque_controller.py` (`alvos_das_escolhas`), `devolucoes_controller.py`, `custos_venda.py` |
| Aba Composição, criar dose, copiar | `src/ui_qt/ficha_produto.py` |
| Pergunta na venda | `src/ui_qt/opcoes_produto.py` (`DialogoEscolherOpcoes`) |
| Comandos `produto.ficha`, `produto.dose`, `produto.copiar_ficha` e seção `fichas` | `src/controllers/retaguarda_controller.py` |
| Rota `.../retaguarda/fichas` e tela | `backend/retaguarda.py` (`fichas_da_loja`), `backend/retaguarda_web/app.js` (`telaFichas`) |
| Testes | `tests/test_ficha_produto.py`, `tests/test_qt_ficha_produto.py`, `tests/test_retaguarda_ficha.py` |
