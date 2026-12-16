# Adega com cozinha: lanches e porções no mesmo caixa

Para a adega que também vende lanche e porção. O cliente paga no caixa, o pedido do lanche sai na impressora da
cozinha (em outro andar, se for o caso) e o fechamento mostra separado o que foi **cozinha** e o que foi **adega**.

Vale a partir da versão **1.14.56** do caixa. Loja que não tem nada marcado para a cozinha não muda em nada.

## Como ligar (uma vez)

1. **Impressora da cozinha.** Configurações > Máquinas > *Impressora remota (cozinha/bar): conexão*:
   - **Rede (TCP/IP)**: impressora térmica com cabo de rede ou Wi-Fi no mesmo roteador do caixa. No endereço vai o IP
     e a porta, por exemplo `192.168.0.50:9100`. É o jeito indicado para impressora em outro andar.
   - **Impressora do Windows**: impressora instalada neste computador (USB ou compartilhada por outro computador). No
     endereço vai o nome dela no Windows.
   - Pela rede ou pelo Windows o pedido entra na fila de impressão: se a impressora estiver desligada, ele sai quando
     ela voltar (menu > Fila de impressão mostra o que está parado).
2. **O que é da cozinha.** Cadastros > Subgrupos: nos subgrupos de lanche e de porção, marque **Imprimir em outra
   impressora (cozinha/bar)**. É essa marca que manda o pedido para cima **e** separa o valor no fechamento. Bebida
   fica sem a marca.
3. **Pagar antes de preparar.** Configurações > Parâmetros e módulos > Módulos > **Cozinha/bar: no balcão, mandar o
   pedido para a impressora da cozinha só depois de pago** = Sim.

Opcional, em Configurações > Parâmetros e módulos > Módulos:

- **Cozinha/Bar** (o módulo): só é preciso para ter mais de uma impressora (chapa, fritadeira, bar), cada uma com o
  seu *setor de impressão*, ou para usar o painel da cozinha na tela. Com ele ligado, o botão **Cozinha / Bar**
  aparece no menu do Will Adega.
- **Nome do setor principal**: o nome do que não vai para a cozinha. Em branco, o Will Adega usa "Adega".

## O que acontece no caixa

| Venda | Quando o pedido vai para a cozinha |
|---|---|
| Balcão, com "só depois de pago" ligado | Ao fechar a venda. Um papel por impressora, com tudo o que é dela (lanche e porção de subgrupos diferentes saem juntos), lanches iguais somados e o cabeçalho `Balcão - cupom 123 (pago)`: a cozinha chama pelo número do cupom do cliente. |
| Balcão, com a opção desligada | Ao lançar cada item, como sempre foi. |
| Mesa e comanda | Ao lançar (paga no fim). |
| Fiado (caderneta) | Ao lançar. |
| Entrega lançada no caixa (F6) | Ao lançar. |
| Pedido online aceito (cardápio digital, Insta-BDelivery) | Ao aceitar, também um papel por impressora, com o recado do pedido no fim (retira na loja, pagamento e a observação do cliente). |

Venda do balcão cancelada antes de pagar não chega na cozinha. O que é da adega nunca sai no papel da cozinha.
A observação do item (`sem cebola`) vai no papel.

## Fechamento e relatórios

- **Folha do fechamento** (e a leitura parcial): em VENDAS, embaixo de *Produtos*, uma linha por setor com a
  quantidade de itens e o valor. Em PRODUTOS VENDIDOS, os produtos vêm agrupados por setor, com o total de cada um.
  A mesma folha sobe para o painel do dono e para o e-mail do fechamento.
- **Tela do fechamento**: as mesmas linhas embaixo de *Venda (+)*.
- **Relatórios > Vendas > Venda por setor (cozinha e adega)**: produto a produto dentro de cada setor, total e
  percentual, no período que escolher. Usa a permissão do relatório por grupo.
- **Nuvem**: o PDF de vendas de um horário e o e-mail diário ganham o bloco *Por setor*; o painel do dono mostra
  Cozinha e Adega em *Por setor* (antes aparecia "Sem setor"); e o resumo de vendas que a IA consulta traz os
  setores, para perguntas como "quanto vendeu de lanche hoje".

O valor por setor é o **valor dos produtos** (itens não cancelados de vendas fechadas), antes de desconto na venda,
serviço e taxa de entrega. Por isso a soma dos setores bate com a linha *Produtos* do fechamento, não com o total
recebido quando houve desconto ou taxa.

## Cardápio digital

Quando o cardápio da adega tem lanche **e** bebida, a página ganha as abas **Tudo**, **Lanches e porções** e
**Adega**. A busca e as categorias respeitam a aba; o carrinho é um só. Cardápio só com bebida (ou só com lanche)
fica como era. As abas dependem do caixa 1.14.56 ou mais novo publicar o cardápio de novo (acontece sozinho na
rodada seguinte da sincronização).

A partir da 1.14.59, quando há as duas abas, a página mostra **primeiro a comida e depois as bebidas**; dentro da
comida, os lanches, depois os combos, depois batatas e porções, e a sobremesa por último (pelo nome do grupo). A
descrição sai com a quantidade por extenso ("2 carnes" aparece como "duas carnes"). Vale assim que a nuvem atualiza;
não depende da versão do caixa. Para cadastrar o cardápio do restaurante de uma vez,
a partir de um PDF, veja "Cardápio em PDF lido pela IA" em `docs/IMPORTAR_PRODUTOS.md`.

## Pedido pelo QR da mesa (1.14.57+)

Para o cliente pedir da mesa e o pedido cair no caixa da adega:

1. Configurações > Parâmetros e módulos: ligue **Mesas e comandas no caixa** e informe o **Número de mesas**.
2. Configurações > Nuvem: **Cardápio digital** ligado. Módulos: **Pedido online pelo cardápio** ligado, com o
   WhatsApp da loja.
3. Configurações > Nuvem > **QR do cardápio das mesas…**: imprima a folha e ponha um QR em cada mesa.

O cliente aponta a câmera, escolhe (abas *Lanches e porções* e *Adega*), informa nome e telefone e envia: sem endereço
nem taxa. No caixa o botão **🛵 Pedidos online** acende; ao **Aceitar**, os itens entram na conta daquela mesa e o que é
da cozinha sai na impressora dela na hora (mesa paga no fim, então não espera o pagamento). O acerto é no caixa.
Confira a mesa com o cliente antes de aceitar: o número no QR não prova que ele está sentado lá.

### Pagar no Pix pelo cardápio (1.14.58+)

Para o cliente pagar da mesa e o pedido já chegar pago. Cartão e dinheiro continuam no caixa.

1. Configurações > Integrações: **Pix integrado** ligado, com o Access Token do Mercado Pago da loja (veja
   [PIX.md](PIX.md)). O token fica só neste computador: é o caixa que gera a cobrança e confere o pagamento.
2. Configurações > Parâmetros e módulos > Módulos: **Pedido online da mesa: o cliente pode pagar no Pix pelo
   cardápio** = Sim.

No celular aparece **Pagar agora no Pix**. O cliente envia o pedido, o código copia e cola aparece em alguns segundos,
ele paga no banco e volta. O pedido **só aparece no botão Pedidos online depois de pago** (com "PAGO NO PIX"). Ao
aceitar, os itens e o pagamento entram na conta da mesa; no fechamento só falta o que ele consumir depois.

- O programa do caixa precisa estar aberto e com internet: sem ele o código não é gerado e, em 2 minutos, o pedido é
  desfeito com o aviso para pagar no caixa.
- Pix não pago vence sozinho e o pedido não chega ao caixa.
- **Recusar um pedido já pago devolve o Pix** pelo Mercado Pago (o caixa pede confirmação). Se a devolução falhar, o
  pedido continua na lista: nada é recusado com o dinheiro do cliente na conta.
- O caixa só aceita o que conferiu no Mercado Pago (aprovado, com a referência do pedido e o valor inteiro).
- Por enquanto vale para o pedido da mesa. Entrega e retirada seguem pagando na entrega.

## Regras

- Setor da cozinha = subgrupo com **Imprimir em outra impressora**. O nome é o do setor de impressão do subgrupo
  ou, sem setor, "Cozinha". Todo o resto é o setor principal.
- Loja com restaurante que já usava a impressora da cozinha passa a ver as linhas por setor no fechamento (Cozinha
  e Bar). Os totais não mudam.
- Mudar a marca de um subgrupo muda também os relatórios de períodos passados no caixa (o setor é lido do cadastro
  na hora). Na nuvem cada venda guarda o setor que valia quando subiu.
- A nuvem precisa estar publicada antes do caixa novo para o cardápio guardar a marca da cozinha; caixa antigo
  continua funcionando com a nuvem nova.

## Onde está no código

- Regra: `src/core/setor_venda.py`. Fechamento: `turno_controller.py` (`resumo["setores"]`),
  `conferencia_turno.py` (lista de produtos), `impressao_controller.py` (folha e `pedido_remoto`),
  `ui_qt/fechamento_turno.py`. Relatório: `relatorio_vendas.py` (`vendas_por_setor`).
- Pedido depois de pago: `ui_qt/caixa.py` (`_cozinha_espera_pagar`, `_pos_fechamento`), `preparo_controller.py`
  (fila do painel), `ui_qt/pedidos_online.py` (entrega aceita).
- Nuvem: o caixa manda `area` e `cozinha` em cada item (`src/sync/painel_envio.py`) e `cozinha` no produto do
  cardápio (`src/sync/cardapio_envio.py`); `backend/setores.py`, `relatorio_horario.py`, `relatorio_diario.py`,
  `copiloto_caixa.py`, `painel.py` (`indicadores_bar`), `cardapio.py` (`areas`) e `backend/cardapio_web/`.
- Testes: `tests/test_cozinha_adega.py`, `tests/test_qt_cozinha_adega.py`, `tests/test_setores_nuvem.py`,
  `tests/test_qt_pedido_online.py`.

## Pedido da mesa já pago no Pix (1.14.60+)

O pedido pago pelo cardápio chega ao caixa **só para conferir**. Em **🛵 Pedidos online** a opção passa a ser
*Conferir: já pago no Pix (mesa N), mandar para a cozinha*. Ao confirmar:

- a venda **fecha na hora**, com o Pix como pagamento e sem taxa de serviço (o cliente pagou o total do cardápio);
- o papel sobe para a cozinha com a mesa;
- a mesa **não fica aberta** no caixa e não há nada a receber.

Se a mesa já tinha conta aberta com outros itens, o pedido entra nessa conta e o Pix fica abatido: a conta continua
aberta só com o que falta. O mesmo acontece se o caixa não puder fechar (sem turno aberto, garçom obrigatório): a
tela diz o motivo. Recusar um pedido pago continua devolvendo o Pix.

## Fechamento só da cozinha no e-mail de quem toca o restaurante

No painel do dono, aba **Relatórios** > *Fechamento de caixa por e-mail*, preencha **E-mails de quem toca a cozinha**
(até 3). A cada fechamento de turno esse e-mail recebe só a parte da cozinha: os lanches e as porções vendidos, com a
quantidade e o valor, o total, e como foi pago. Não vão os números da adega nem a conferência da gaveta.

- Venda só com itens da cozinha: a forma de pagamento aparece certa (Pix, cartão, dinheiro).
- Venda com lanche e bebida juntos: o valor da cozinha aparece, mas a forma não dá para separar (o pagamento é um só).
- Funciona mesmo com o aviso do dono desligado. Vale pela nuvem: não precisa atualizar o caixa.
- O valor é o dos produtos, antes de desconto na venda, serviço e taxa de entrega.
