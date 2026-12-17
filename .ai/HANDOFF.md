# Handoff de 17/12/2026: importar planilha na lista de produtos da Retaguarda

Pedido: na Retaguarda, atualizar custo e preço de muitos produtos sem abrir um por um. A alteração tem de ir
na mesma fila que o caixa aplica ao sincronizar.

O que entrou (reaproveita `backend/importacao_painel.py` e `classificar_espelho`, sem copiar outra importação):

- Lista de produtos: **Importar planilha** (CSV do Exportar, com `;` e zeros à esquerda, e também .xlsx),
  **Baixar modelo**, prévia (criar, antigo → novo, sem mudança, erro) e confirmar. Coluna vazia não apaga.
  Dá para mudar só o custo. Estoque substitui ou soma. EAN com dígito errado, código repetido e notação
  científica ficam de fora. **Desfazer última importação** depois que o caixa aplicou.
- A mesma prévia do painel do dono passou a respeitar coluna vazia (antes, preço vazio era erro e categoria
  vazia virava DIVERSOS).
- Também na lista: edição de preço, custo e estoque na grade; **Margem %** (markup ou margem sobre o custo);
  ativar ou inativar nos marcados; filtros sem custo e margem abaixo de 15% com a contagem em cima;
  **Duplicados** (só lista); **Histórico de preços** (fila de 90 dias).

Inativar produto que já existe vai também em `cadastro.salvar`, para um caixa que ainda ignora a coluna Ativo
não reativar sem querer. Produto novo com Ativo = Não só nasce inativo no programa do caixa desta branch.

Testes: `tests/test_importacao_painel.py`, `tests/test_retaguarda_filtros.py`, `tests/test_gestao_painel.py`.
O CI no Windows 3.10 caiu em `test_venda_continua_com_a_espera_longa` (teste da 1.14.62, não da planilha):
o socket mudo ficava com timeout de 2 s da conexão e disputava com o `join(2)`. O socket agora espera o
prazo da venda, e o corte da ligação usa `shutdown`.

Publicar: não publicar daqui. Sem variável nova e sem migração. Depois do merge, a nuvem no Render precisa
desta revisão; o pacote do caixa sai no merge na `main`, como já é.

## Continua pendente com o dono

- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha.
- Combos: falta preço, batata e refrigerantes.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
