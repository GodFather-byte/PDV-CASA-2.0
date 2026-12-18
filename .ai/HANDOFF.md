# Handoff: autoatendimento e funcionário no Will Restaurante

Pedido: totem (PWA) e modo funcionário no Wi-Fi do caixa, Pix na tela ou pagar depois, comanda
da cozinha na térmica USB, sem mexer no fechamento nem nas outras edições.

O que entrou:

- Página instalável em `http://IP-DO-CAIXA:8767/totem/` (menu Autoatendimento: liga, operador,
  impressora USB da cozinha ou a do cupom, teste de impressão, endereço e QR). Só no Will
  Restaurante. O cliente não abre o modo funcionário sem a senha do operador.
- Pedido vira comanda normal. Pix confirmado fecha a venda (serviço incluso) e imprime **PAGO**.
  Pagar depois deixa a comanda aberta para o caixa e imprime **PAGAR DEPOIS**.
- Esquema 64: tabela `totem_pedidos`. Pix continua o de Configurações > Integrações.

Testes: `tests.test_totem`, `tests.test_qt_restaurante`.

## Continua pendente com o dono

- Homologar no tablet/iPhone, na rede da loja e na impressora USB de verdade.
- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha — o totem local cobre o salão; o QR da nuvem segue pendente.
- Combos: falta preço, batata e refrigerantes.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva da planilha, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
