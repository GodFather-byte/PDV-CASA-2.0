# Handoff: versão 1.14.64 liberada para todas as lojas e CI de instaladores enxugado

A versão `1.14.64` foi gerada, publicada com pacote rápido (`.zip`) e liberada na nuvem para todas as
lojas nas cinco edições (`WillPDV`, `Will Adega`, `Will Restaurante`, `Will Variedades` e `Will Hotel`).

Os cinco arquivos de geração e publicação de instaladores (`build-windows.yml`, `will-restaurante.yml`,
`will-variedades.yml`, `will-hotel.yml` e `publicar-pacote.yml`, 1.354 linhas) foram unificados num
único `.github/workflows/build-windows.yml` (~335 linhas):

- Um só botão em Actions com seletor `edicao` (`todas` ou uma edição individual), `liberar_todas`
  (`--liberar` em `tools/publicar_atualizacao.py` e `"liberar": 1` em `POST /v1/admin/atualizacao`) e
  `gerar_licenciador` (`false` por padrão, evitando subir máquina Windows à toa).
- Todas as cinco edições passam pela mesma homologação no Windows (`--autoteste`, `--autoteste-qt`,
  tarefa agendada do SISTEMA acionada por usuário comum, consulta automática e atualização com `--sync`
  aberto), um único job Linux publica as Releases e apaga os rascunhos com `if: always()`.

Testes: `python -m tools.verificar`, `tests.test_ci_protecao`, `tests.test_empacotamento`,
`tests.test_apps_desktop`, `tests.test_nuitka_build`, `tests.test_modernizacao_integracao`.

## Saída de dados do banco da nuvem (30/12)

O Supabase grátis limita a 5 GB por mês os dados que saem do banco. `backend/leitura_economica.py` passou a ler
retratos e vendas pela marca (md5) e a baixar só o que mudou; totais do mês e do histórico são somados no banco.
Leitura nova de retrato ou venda na nuvem deve passar por esse módulo. A cópia diária do banco
continua baixando tudo todo dia.

## Continua pendente com o dono

- Homologar no tablet/iPhone, na rede da loja e na impressora USB de verdade.
- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha — o totem local cobre o salão; o QR da nuvem segue pendente.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva da planilha, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
