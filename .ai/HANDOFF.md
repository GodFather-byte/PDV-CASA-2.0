# Handoff: versão 1.14.64 publicada e liberada para todas as lojas

Os instaladores e pacotes rápidos (`.zip`) assinados da versão `1.14.64` (commit `d8e1e33`, com
`src.cardapio.ordem` no autoteste) foram gerados e publicados para as cinco edições: **WillPDV**,
**Will Adega**, **Will Restaurante**, **Will Variedades** e **Will Hotel**.

Como a nuvem tem loja piloto cadastrada (`CASA-VERDE`), a publicação deixava cada pacote novo só no
piloto (e os restaurantes comuns ainda viam a `1.14.61`). `backend/atualizacao_remota.py` agora traz
`liberar_entrega_11464`, com marca por edição, liberando a `1.14.64` das cinco edições para todas as
lojas na subida da nuvem (e ao publicar a `1.14.64` pela rota de administração), sem religar caso o
fornecedor recolha alguma edição depois. Também entraram `apps/windows-central/bin/` e `obj/` no
`.gitignore`.

Testes: `tests.test_atualizacao_rapida` e `python -m tools.verificar`.

## Continua pendente com o dono

- Homologar no tablet/iPhone, na rede da loja e na impressora USB de verdade.
- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha — o totem local cobre o salão; o QR da nuvem segue pendente.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva da planilha, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
