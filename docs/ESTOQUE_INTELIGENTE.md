# Estoque inteligente

Serve para o saldo do sistema bater com a prateleira sem parar a loja para inventário, e para comprar pelo que vai vender, não
pelo que vendeu. Funciona em todas as edições, para quem marca **Controla estoque** nos produtos.

- **No caixa:** Produtos e estoque > **Estoque inteligente**. Na tela inicial aparece **Contar N produtos de hoje** enquanto faltar
  contagem; no caixa aberto, Operações > **Contagem do dia**.
- **No celular do dono:** Retaguarda > **Estoque** e **Lançar uma compra** (também há atalho no painel, em Produtos e estoque).

## Contagem do dia

O sistema escolhe 5 produtos por dia (Configurações > Estoque > **Produtos para contar por dia**; 0 desliga), nesta ordem: saldo
negativo, produto que saía todo dia e parou de repente, produto que vende e nunca teve entrada, diferença na última contagem,
zerado e vencido. Os que mais vendem voltam a cada 7 dias, os médios a cada 21, o resto a cada 60.

Conta-se **às cegas**: o saldo só aparece depois de gravar. Diferença grande pede para contar de novo. Dá para contar com a loja
vendendo: o que sair entre olhar a prateleira e gravar é descontado. Qualquer operador conta; quem grava é gerente ou ADM.

A **nota** no alto diz quanto da venda da loja sai de produtos com o saldo conferido.

## Vai faltar e comprar

Cada dia da semana tem um peso, aprendido com o movimento da loja, e cada produto tem um ritmo. O sábado é previsto como sábado.
Em cima da previsão vai uma folga, porque comprar só a média deixa faltar em metade das semanas.

- **Estoque para** quantos dias, **movimento** esperado (feriado, evento) e **quanto há para gastar**: com dinheiro contado, o
  sistema encurta os dias de todos por igual, em vez de cortar produtos.
- Produto com saldo errado aparece desmarcado e fora do total: conte antes de comprar.
- O pedido sai pronto para o WhatsApp do fornecedor, em fardos quando há fardo cadastrado. No caixa dá para gerar o PEDIDO.

Conferido com a venda real de dezembro de duas lojas, numa compra para 3 dias: a falta caiu de 66% para 29% dos casos numa loja
nova e de 17% para 3% numa com mais história, comparado com a média simples de 30 dias.

## Lançar uma compra pelo celular

1. **Pelo QR do cupom** (cupom fiscal de São Paulo): aponte a câmera. A nuvem busca a compra na consulta pública da Fazenda e traz
   os itens com o valor pago. O desconto do cupom inteiro já sai do custo de cada item. Também aceita o link ou os 44 números.
   Se a Fazenda não atender a nuvem (o servidor fica fora do Brasil), o caixa da loja busca o cupom pela internet dele.
2. **Pela foto da nota** (nota sem QR, de outro estado ou escrita à mão): a IA lê. Gasta uma leitura da cota da loja.
3. **Na mão**, sem nota.

Depois é conferir: cada item mostra o produto da loja que o sistema achou. O que ele não tem certeza pede para **Escolher**, com
sugestões. **Quantas vêm em cada FD?** abre a caixa ou o fardo (o sistema lê do nome, como em 12X350ML). O que não é mercadoria fica de
fora. Na próxima compra do mesmo fornecedor, tudo isso já vem respondido. Produto que não existe pode ser cadastrado ali mesmo.

Cada item mostra quanto custou da última vez, quanto subiu e quanto sobra no preço de venda de hoje: é a hora de decidir se o preço
muda. Produto negativo no sistema começa do zero antes de somar a compra de hoje (o negativo é compra antiga que ninguém lançou); se o
cupom for antigo, a opção vem desmarcada.

O caixa dá a entrada em segundos, com o custo, e a tela avisa quando entrou. O mesmo cupom não entra duas vezes na loja.

## Dinheiro e raio-x

**Dinheiro** mostra, em 30 dias: venda perdida por falta, o que sumiu entre uma contagem e outra (a primeira contagem não conta),
perdas lançadas e mercadoria parada.

**Raio-x** lista o que impede o saldo de fechar e conserta ali mesmo: dose que não baixa a garrafa (liga várias de uma vez, com os ml
lidos do nome), saldo negativo, combo sem composição, produto que vende e nunca teve entrada, cobrança com estoque (taxa, adicional) e
produto sem custo.

## Aviso da manhã e IA

Com os avisos ligados no celular, o dono recebe de manhã o que mais vende e **acaba até amanhã** (Relatórios > Avisos no celular;
dá para desligar). O assistente responde "o que vai faltar", "tenho R$ 2.000, compro o quê" e "o que eu conto hoje".

## Dois caixas na mesma loja

Caixas separados, no mesmo endereço (**unidade** da loja na central), vendem da mesma prateleira. Sozinho, cada um só conhece a parte
dele: a compra entra num e o outro fica negativo, sem nada estar errado. Por isso a soma é feita no celular do dono: saldo, previsão,
lista de contagem e compra já vêm dos dois juntos, e a contagem é dividida entre eles pelo quanto cada um vende. Nesses caixas a
contagem do dia não aparece, e a janela avisa que ali só se vê uma parte. Caixa sem notícia há mais de 3 dias fica fora da soma, com aviso.

## Por dentro

| O quê | Onde |
|---|---|
| As contas (previsão, folga, compra, o que contar, nota), iguais no caixa e na nuvem | `src/core/estoque_inteligente.py` |
| Leitura do banco do caixa, contagem, raio-x e a seção `estoque` do espelho | `src/controllers/estoque_inteligente_controller.py` |
| Telas do caixa | `src/ui_qt/estoque_inteligente.py` |
| Cupom da Fazenda de São Paulo | `src/core/cupom_fiscal.py` |
| Nome do cupom x produto do cadastro; dose x garrafa | `src/core/nomes_parecidos.py` |
| Soma dos caixas, compra, contagem dividida, rotas | `backend/estoque_loja.py` |
| Foto da nota | `backend/ia.py` (`ler_nota`) |
| Página do celular; leitor de QR do iPhone (jsQR 1.4.0, Apache 2.0) | `backend/retaguarda_web/estoque.js`, `jsqr.js` |

O caixa só recebe compra pelo celular (`compra.lancar`) na versão que avisa isso no espelho; a nuvem recusa antes, com a explicação.
A consulta da Fazenda registra no log do servidor quando é recusada, sem a chave do cupom. Recusada, a nuvem pede ao caixa (comando
`cupom.ler`, que não altera nada e volta com a compra lida) e fica 30 minutos pedindo direto a ele.
