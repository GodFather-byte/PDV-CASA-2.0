# Handoff de 17/12/2026: celular no painel e na retaguarda

Pedido: o botão verde do copiloto tapava opções e campos no celular (painel do dono e
retaguarda). As duas páginas precisavam caber no Android e no iPhone sem esconder nada
e sem quebrar o computador. Só o front da nuvem. Sem versão do PDV e sem instalador.

O que entrou:

- O copiloto do painel e da retaguarda virou um ícone de 44px (40px no painel estreito)
  no cabeçalho. Não flutua mais sobre card, preço, filtro nem a barra de baixo. A conversa,
  quando aberta, ocupa a tela do celular e respeita notch, barra do Safari e teclado.
  Na central (sem âncora) o botão continua no canto.
- Cabeçalho da retaguarda em uma linha no celular: Atualizar e Voltar ao painel viram
  ícone; a hora do caixa fica numa linha fina embaixo.
- Campos com fonte de 16px (o iPhone não dá zoom ao focar). Safe area, 100dvh, diálogo
  em tela cheia no celular, tabelas rolando dentro do quadro, barra do painel rolando
  de lado sem esticar a página.

Teste: `tests/test_copiloto.py` (`test_copiloto_fica_no_cabecalho_sem_cobrir_o_celular`).

## Continua pendente com o dono

- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha.
- Combos: falta preço, batata e refrigerantes.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva da planilha, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
