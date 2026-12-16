# Handoff de 16/12/2026: a tela do caixa adicional não congela mais na rede (1.14.62)

Pedido do dono: na EA-SUPERACOES2 a tela travava centenas de vezes ("parada por mais de 8 s"). O diagnóstico
apontava a thread da tela parada em `database/rede.py` (`_ler_exato`), em consultas de configuração e permissão
(abertura do menu, pedidos online e o relógio de 15 s).

Causa, conferida no código: no caixa adicional cada `cfg` e cada permissão é uma ida à rede, na thread da tela, com
espera de até 25 s. O principal lento ou mudo segurava a tela inteira. A venda em si não era o que travava.

O que mudou (sem mexer em venda, pagamento, fechamento nem no banco da loja):

- A tela (menu, pedidos, relógios) desiste em no máximo 3 s (`consulta_de_tela` em `src/database/rede.py`). Venda e
  recebimento continuam com a espera de 25 s.
- Configuração e permissões do caixa adicional ficam num espelho: dezenas de consultas viram duas. Gravação desfeita
  não fica no espelho.
- Depois de uma falha, as atualizações automáticas esperam 15 s antes de tentar de novo (já existia; agora a primeira
  tentativa também é curta).
- Aviso na Visão geral: "O caixa principal não respondeu a tempo. Este caixa continua aberto...". No caixa, o
  indicador da nuvem diz o mesmo. Os pedidos online tentam de novo sozinhos.

Testes: `tests/test_rede_tela.py` (servidor mudo, servidor lento, orçamento, espelho, venda que ainda espera, aviso
na tela).

Publicar: a versão no código é 1.14.62. O pacote assinado sai no merge na `main` (Actions + `publicar-pacote.yml`),
com os segredos que já existem. Não publicar daqui.

## Continua pendente com o dono

- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha.
- Combos: falta preço, batata e refrigerantes.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
