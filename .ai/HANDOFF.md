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
