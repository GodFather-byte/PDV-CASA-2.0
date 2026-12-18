# Handoff: autoteste inclui a ordem do cardápio

O PR #277 criou `src/cardapio/ordem.py` e o teste `test_lista_acompanha_os_arquivos_de_src` falhou: o módulo
não estava em `autoteste.MODULOS`, então o autoteste do executável não o conferia. Só esse faltava. A lista
agora acompanha os arquivos de `src/` (221 módulos). Versão continua `1.14.64`. O caixa não mudou.

Testes: `tests.test_autoteste` e `python -m src.app --autoteste`.

## Continua pendente com o dono

- Homologar no tablet/iPhone, na rede da loja e na impressora USB de verdade.
- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha — o totem local cobre o salão; o QR da nuvem segue pendente.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva da planilha, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
