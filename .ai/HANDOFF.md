# Handoff de 17/12/2026: fechamento automático nas adegas E&A

Pedido: os caixas de EA-SUPERACOES e EA-SUPERACOES2 fecham sozinhos às 08:00 e às 20:00
(fuso America/Sao_Paulo). O operador só informa o dinheiro contado, sem ver o esperado.
As outras lojas não mudam.

O que entrou:

- Configuração `fechamento_automatico` (Configurações > Caixa e retaguarda). Horários em branco
  valem 08:00 e 20:00. Na primeira abertura do programa com a chave da loja, as duas adegas
  ligam sozinhas; desligar depois permanece desligado. Vale do momento em que ligou para a frente
  (`fechamento_desde`), para não partir o turno que já estava aberto.
- Na hora, venda nova trava. Venda de balcão em andamento termina antes. A tela pede só a gaveta.
  Se houver diferença, pede o motivo, como no fechamento normal. Grava informado, esperado e
  resultado. O horário gravado é o corte (08:00 ou 20:00), não a hora em que contaram — assim o
  caixa desligado não mistura o turno seguinte. Venda que terminou alguns minutos depois do corte
  fica neste turno, e o horário gravado é o dessa venda.
- O próximo turno não abre sozinho: quem entra informa o fundo de troco.
- A nuvem recebe o mesmo fechamento de sempre (painel, folha, e-mail).

Testes: `tests/test_fechamento_automatico.py`, `tests/test_qt_fechamento_automatico.py`.
Guia: `docs/ADEGA.md`.

Versão do programa: 1.14.63. O instalador já foi publicado. A nuvem tinha guardado a versão
só para a loja piloto (Casa Verde); na subida ela passa a valer para todas as lojas. Sem migração
de tabela.

## Continua pendente com o dono

- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha.
- Combos: falta preço, batata e refrigerantes.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva da planilha, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
