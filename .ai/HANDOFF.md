# Handoff: combos e ordem do cardápio no totem

Pedido: os combos cadastrados no caixa entram no `/totem/` do Will Restaurante (autoatendimento e
funcionário), a comanda da cozinha lista o que vai dentro, a tela diz se a impressora aceitou, e as
categorias saem na ordem lanches → comida → bebidas → diversos. Versão do PDV: `1.14.64`.

O que entrou:

- Combo do caixa (preço fixo e composição) aparece no cardápio com nome, preço vigente, descrição,
  foto, componentes, escolhas e observação. A venda continua no `CaixaController`: preço do combo,
  serviço só no que cobra, baixa dos componentes no fechamento.
- Comanda da cozinha (térmica USB) lista cada componente. Confirmação e pedidos do funcionário
  mostram "Enviado para a cozinha" ou o alerta com reimpressão. Esquema 65: coluna `totem_pedidos.impresso`
  (banco antigo ganha a coluna vazia).
- Categorias do `/totem/` e do cardápio público quando a loja é Will Restaurante: lanches, combos,
  o resto da comida, bebidas, Diversos e o que não casar por último. O nome cadastrado não muda.
  Adega, WillPDV, hotel e variedades seguem como estavam.

Testes: `tests.test_totem`, `tests.test_ordem_cardapio`, `tests.test_cardapio`, `tests.test_qt_restaurante`.

## Continua pendente com o dono

- Homologar no tablet/iPhone, na rede da loja e na impressora USB de verdade.
- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha — o totem local cobre o salão; o QR da nuvem segue pendente.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva da planilha, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
