# Handoff de 29/11/2026: atualização com troca rápida e central de atualizações (branch `atualizacao-rapida`)

- Regra nova: instala com o turno aberto se o caixa está na tela de entrada há 2 min, sem venda aberta e sem fila de
  impressão (`cliente.motivo_automatico`, `CHAVE_TELA_ENTRADA` gravada por `App.entrar`/`_autenticado`).
- Troca rápida (`src/atualizacao/rapida.py`): pacote .zip assinado à parte (`manifesto.conferir_zip`). Preparo pela
  tarefa do SISTEMA (`--aplicar-atualizacao` lê `modo` no pedido): extrai em `<Programa>.proxima`, copia a atual em
  `.anterior`. Troca: script com taskkill + robocopy /E + confirmação; falha devolve `.anterior`. Volta: central
  recolhe a versão → resposta `voltar` → `cliente.voltar_se_pedido`.
- Nuvem: `atualizacao_liberacoes` (piloto/liberada/recolhida) e `atualizacao_config` (lojas piloto); colunas `zip_*`
  em `pacotes_atualizacao` (`_acrescentar_colunas`). Central: vista "Correções e atualizações" ganhou piloto,
  liberação e situação de cada caixa. Publicação (`publicar-pacote.yml`) assina e sobe o `*-Portatil.zip`.
- Não testado em Windows real: o script de troca (taskkill/robocopy) e o preparo pela tarefa. Piloto: CASA-VERDE.
  A primeira versão com isto chega pelo instalador; a troca rápida de verdade acontece na versão seguinte.
- Testes: `tests/test_atualizacao_rapida.py`.

# Handoff de 30/11/2026: webhook do WhatsApp Business (branch `cursor/whatsapp-webhook-9a7a`)

- A nuvem só recebe. `GET` e `POST /v1/whatsapp/webhook` em `backend/whatsapp.py`. Não chama a API da Meta e não manda resposta no WhatsApp.
- Tabelas novas `whatsapp_mensagens` (`wamid` único, idempotente) e `whatsapp_status` (sent/delivered/read/failed). Entram no `create_all` de `backend/main.py`; não há `ALTER` de tabela antiga.
- Envs no Render, sem valor no git: `WHATSAPP_WEBHOOK_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_INBOX_TOKEN`. Sem o App Secret o POST aceita e avisa no log. Sem o token da caixa de entrada, `GET /v1/whatsapp/mensagens` responde 401.
- Callback para colar na Meta: `https://willpdv.com.br/v1/whatsapp/webhook`. O mesmo caminho em `https://willpdv-nuvem-6sp0.onrender.com` também chega na API (`/v1/saude` responde ok nos dois; o 301 do onrender não pega `/v1`). Guia `docs/WHATSAPP_WEBHOOK.md`.
- `WHATSAPP_API_URL` e `WHATSAPP_API_TOKEN` continuam sendo o bot de envio da cobrança.
- Aba Conversas em `/painel/` (estilo WhatsApp, celular). Mesma sessão do painel. Só o e-mail da conta WillPDV (`WHATSAPP_DONO_EMAIL` ou `PDV_CENTRAL_EMAIL`); loja cliente recebe 403 e não vê a aba. Envia texto só no clique em Enviar (`WHATSAPP_PHONE_NUMBER_ID` + `WHATSAPP_ACCESS_TOKEN`). Fora das 24 h avisa que só template passa, e não envia template. Marca lida ao abrir. Atualiza a cada 10 s.
- Testes: `tests/test_whatsapp.py`, `tests/test_login_email.py`.
- Pendência do dono: colar as envs no serviço `willpdv-nuvem` (verificação, App Secret, inbox, phone number id, access token e o e-mail do dono) e cadastrar a URL no painel da Meta (campo messages). Este PR não faz merge nem deploy.
