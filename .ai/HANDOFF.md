# Handoff de 01/12/2026: banco Neon dormindo quando não há venda (branch `banco-dorme-neon`)

- Motivo: o Neon (plano Launch, cobra por hora acordado) não dormia nunca. A varredura de alertas acordava o banco
  a cada 10 min e o porteiro gravava e lia o retrato do caixa a cada minuto.
- `backend/database.py`: `banco_acordado(60)` diz se alguém usou o banco no último minuto (evento `checkout` do pool).
- `backend/alertas_fornecedor.py`: a varredura só roda "de carona" (banco já acordado) ou quando a memória mostra
  loja que calou desde a última varredura (`memoria_nuvem.lojas_caladas`, sondagens guardadas só em memória, 24 h).
- `backend/porteiro.py`: retratos ficam em memória (`retratos`); PIN ou endereço novo grava na hora; o resto grava
  de carona no máximo a cada 120 s (`disparar_gravacao_de_carona`, chamado também no middleware de `main.py`).
  Depois de reiniciar, a primeira leitura de cada loja carrega do banco.
- `src/sync/ociosidade.py`: lote, batimento e manutenção saem na virada da janela do relógio (:00, :15, :30, :45),
  então todas as lojas acordam o banco juntas. Só vale nos caixas depois da próxima versão publicada.
- Testes: `tests/test_banco_dorme.py`, `tests/test_ociosidade_neon.py`; ajustados `test_painel_dono`,
  `test_ponte_pdv` (simulam a virada da janela) e `test_porteiro_nuvem` (zera a memória).
- Toca nos mesmos arquivos da correção do alerta falso de "caixa caído" (`alertas_fornecedor.py`,
  `memoria_nuvem.py`): quem entrar depois precisa de rebase.
- Próximo passo do dono: medir uma semana no Launch e, se ficar abaixo de 100 CU-h/mês, voltar ao plano Free.

# Handoff de 01/12/2026: atualização sem janela preta (branch `atualizacao-sem-janela-preta`)

- A janela preta "ping -n 6 127.0.0.1" vinha do `DETACHED_PROCESS`: o cmd ficava sem console e cada ping abria um.
  Agora todos os scripts do atualizador abrem com `tarefa.SEM_JANELA` (CREATE_NO_WINDOW).
- `tarefa.iniciar_espera` roda o .cmd que reabre o programa e um aviso "Atualizando o <programa>" (PowerShell +
  Windows Forms, `script_aviso`) que some 3 s depois do resultado. Sem PowerShell só fica sem o aviso.
- Testes: `TesteSemJanelaPreta` em `tests/test_atualizacao_rapida.py` (no Windows confere a sintaxe do .ps1).

# Handoff de 30/11/2026: busca de produto no caixa (branch `busca-produto-caixa`)

- Depois de buscar, dá para buscar de novo sem lançar e cancelar: `JanelaCaixa.voltar_a_busca` em `src/ui_qt/caixa.py`.
  Letra no campo da quantidade (com produto achado) começa outra busca; Backspace na quantidade vazia volta à busca
  selecionada; letras e Backspace na lista de vários produtos voltam a editar a busca. Números seguem sendo quantidade.
- Teste: `tests/test_qt_busca_produto.py`.

# Handoff de 30/11/2026: aviso de mensagem nova do WhatsApp (branch `cursor/whatsapp-aviso-externo-3db0`)

- `POST /v1/whatsapp/webhook` continua gravando e respondendo 200 na hora. Depois de gravar mensagem nova de cliente (campo `messages`, não status, não `wamid` repetido), se `WHATSAPP_NOTIFY_URL` e `WHATSAPP_NOTIFY_TOKEN` estiverem as duas preenchidas, o processo dispara em outra thread um POST com `{"evento":"whatsapp_mensagem","quantidade":N,"recebido_em":"<ISO local>"}`.
- Sem uma das duas, não faz nada e não dá erro. Timeout de 5 segundos. No máximo um aviso a cada 5 segundos por processo; o primeiro não se perde. Falha no POST só entra no log, sem token e sem URL. O corpo não leva texto, telefone nem nome.
- As duas chaves estão no `render.yaml` com `sync: false`, sem valor. Guia em `docs/WHATSAPP_WEBHOOK.md`. Este PR não faz merge nem deploy.
- Pendência do dono: colar as duas variáveis no serviço `willpdv-nuvem` e publicar quando quiser o aviso no ar. Sem elas, a nuvem segue só gravando.
