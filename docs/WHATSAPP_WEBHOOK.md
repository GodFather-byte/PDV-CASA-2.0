# Webhook do WhatsApp Business

A nuvem recebe mensagens e atualizações de status da Cloud API da Meta (WhatsApp Business).
O webhook só grava: não baixa mídia e não responde sozinho. A resposta no WhatsApp sai
apenas quando o dono da conta WillPDV clica Enviar na aba Conversas do painel.

`WHATSAPP_API_URL` e `WHATSAPP_API_TOKEN` são outro fluxo: o bot que a cobrança usa para
enviar um aviso. Não servem este webhook.

## URL de callback

Os dois hosts servem a mesma API. `GET /v1/saude` responde `{"status":"ok"}` em
`https://willpdv.com.br` e em `https://willpdv-nuvem-6sp0.onrender.com`. Um POST em
`/v1/...` chega no FastAPI nos dois (o 301 do host `*.onrender.com` só vale para as
páginas públicas do site, não para `/v1`).

No painel da Meta, em WhatsApp > Configuração > Webhook, cole:

`https://willpdv.com.br/v1/whatsapp/webhook`

O mesmo caminho no host do Render também chega na API:

`https://willpdv-nuvem-6sp0.onrender.com/v1/whatsapp/webhook`

Use o domínio `willpdv.com.br`. É o endereço público deste serviço.

Assine o campo **messages**. É ele que traz a mensagem recebida e o status
(sent, delivered, read, failed).

## Variáveis no Render

Cole no serviço `willpdv-nuvem` (Environment). Não commite os valores e não os
coloque no comando que imprime a saída.

| Variável | Para quê |
|---|---|
| `WHATSAPP_WEBHOOK_VERIFY_TOKEN` | O texto que você inventa e cola no campo "Verificar token" da Meta. O GET só devolve o `hub.challenge` se `hub.mode=subscribe` e o token for este. |
| `WHATSAPP_APP_SECRET` | App Secret do aplicativo (Configurações do app > Básico). O POST confere o cabeçalho `X-Hub-Signature-256` (HMAC-SHA256 do corpo bruto). |
| `WHATSAPP_INBOX_TOKEN` | Senha nossa, longa e aleatória. Quem lista as mensagens manda `Authorization: Bearer` com este valor. |
| `WHATSAPP_PHONE_NUMBER_ID` | ID do número na Cloud API (só dígitos). Serve para enviar pelo painel. |
| `WHATSAPP_ACCESS_TOKEN` | Token de acesso da Meta para enviar. Não é o token da caixa de entrada nem o da cobrança. |
| `WHATSAPP_DONO_EMAIL` | E-mail do painel que abre Conversas. Vários e-mails separados por vírgula. `PDV_CENTRAL_EMAIL` também vale. |

Sem `WHATSAPP_WEBHOOK_VERIFY_TOKEN`, a Meta não consegue verificar o webhook (resposta 403).
Sem `WHATSAPP_APP_SECRET`, o POST é aceito e o log avisa: qualquer um poderia gravar uma
mensagem falsa. Defina o segredo antes de deixar o número no ar.
Sem `WHATSAPP_INBOX_TOKEN`, `GET /v1/whatsapp/mensagens` responde 401.

Um valor longo, no seu computador:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Gere um para o token de verificação e outro para a caixa de entrada. O App Secret é o
que a Meta mostra; não invente outro.

O `render.yaml` declara essas chaves vazias (`sync: false`). O valor é colado no painel
do Render. Este PR não publica a nuvem.

## O que a nuvem grava

Tabelas novas, criadas no `create_all` que já sobe com a API (`backend/whatsapp.py`):

- `whatsapp_mensagens`: uma linha por mensagem. `wamid` é único; a Meta pode repetir
  o POST e a segunda vez não cria outra linha. Guarda o `wa_id` (`from`), o nome do
  contato, o tipo, o texto ou a legenda, o id da mídia (se houver), o timestamp, o JSON
  daquela mensagem, o sentido (entrada ou saída) e o status mais novo. A saída é a
  resposta digitada no painel.
- `whatsapp_status`: uma linha por `wamid` e status (`sent`, `delivered`, `read`,
  `failed`), inclusive quando a mensagem de origem não está na primeira tabela
  (status de mensagem que a loja enviou).

O arquivo da mídia não é baixado. Fica só o id que a Meta mandou.

## Ler a caixa de entrada

```bash
curl -sS -H "Authorization: Bearer $WHATSAPP_INBOX_TOKEN" \
  "https://willpdv.com.br/v1/whatsapp/mensagens?desde=2026-11-30&limite=50"
```

`desde` é uma data ISO (`AAAA-MM-DD` ou `AAAA-MM-DD HH:MM:SS`). `limite` padrão é 50;
abaixo de 1 vale 1 e acima de 200 vale 200. A lista vem da mais recente para a mais antiga.
Token ausente, errado ou variável vazia: 401. A comparação do token não depende do tamanho
dele no meio da conta.

## Conversas no painel

A aba **Conversas** fica em `/painel/`, com a mesma sessão do dono. Ela só aparece para o
e-mail da conta WillPDV (`WHATSAPP_DONO_EMAIL`, ou o `PDV_CENTRAL_EMAIL` se for o mesmo
e-mail com que essa pessoa entra no painel). Login de loja cliente, ou outro e-mail, recebe
403 e a aba não aparece.

A lista agrupa por número (nome, última mensagem, horário, não lidas). Abrir a conversa
mostra o histórico — recebidas e enviadas, com o status enviada, entregue ou lida — e marca
as recebidas como lidas. A tela atualiza sozinha a cada 10 segundos. Nada é enviado sozinho:
só o botão Enviar.

O texto sai por `POST https://graph.facebook.com/v21.0/{WHATSAPP_PHONE_NUMBER_ID}/messages`
com `Authorization: Bearer` do `WHATSAPP_ACCESS_TOKEN`. Se a última mensagem da pessoa tem
mais de 24 horas, o painel não chama a API e avisa que, nessa janela, o WhatsApp só aceita
um modelo (template). Este painel não envia modelo.

| Variável | Para quê |
|---|---|
| `WHATSAPP_PHONE_NUMBER_ID` | Identificação do número na Cloud API (só dígitos). |
| `WHATSAPP_ACCESS_TOKEN` | Token de acesso do app, para enviar. Não é o `WHATSAPP_INBOX_TOKEN` nem o `WHATSAPP_API_TOKEN` da cobrança. |
| `WHATSAPP_DONO_EMAIL` | E-mail (ou vários, separados por vírgula) que pode abrir Conversas. Sem ele e sem `PDV_CENTRAL_EMAIL`, ninguém vê a aba. |
