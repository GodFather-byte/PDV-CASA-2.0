# Webhook do WhatsApp Business

A nuvem recebe mensagens e atualizações de status da Cloud API da Meta (WhatsApp Business).
O webhook grava: não baixa mídia e não responde no WhatsApp sozinho. A resposta no WhatsApp
sai apenas quando o fornecedor clica Enviar em Conversas, na central (`/central/`).

Com `WHATSAPP_NOTIFY_URL` e `WHATSAPP_NOTIFY_TOKEN` (as duas), a nuvem avisa um endereço
externo assim que grava mensagem nova de cliente. O aviso não leva o texto. Sem uma das
duas, o webhook só grava, como antes.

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
| `WHATSAPP_NOTIFY_URL` | Opcional. URL http(s) que recebe um POST quando entra mensagem nova de cliente. Sem ela, não avisa. |
| `WHATSAPP_NOTIFY_TOKEN` | Opcional. Bearer desse POST. Não commitar. Sem ele (ou sem a URL), não avisa. |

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

## Aviso para um assistente

Depois de gravar uma ou mais mensagens novas (o campo `messages` da Meta, não o status
de enviada/entregue/lida), a nuvem faz um POST para `WHATSAPP_NOTIFY_URL` se as duas
variáveis estiverem preenchidas. Mensagem repetida (o mesmo `wamid`) não avisa de novo.

O POST sai em outra thread, com timeout de 5 segundos. A resposta `200` para a Meta não
espera esse POST. No máximo um aviso a cada 5 segundos por processo; o primeiro não se
perde. Várias mensagens no mesmo POST da Meta viram um aviso só, com `quantidade` igual
ao número de mensagens novas daquele POST. Falha no POST (rede, HTTP, timeout) fica no
log e não muda o `200`. O log não leva o token nem a URL.

Cabeçalhos: `Authorization: Bearer` com `WHATSAPP_NOTIFY_TOKEN` e
`Content-Type: application/json`. Corpo, sem texto, telefone ou nome:

```json
{"evento": "whatsapp_mensagem", "quantidade": 1, "recebido_em": "2026-11-30T10:00:00-03:00"}
```

`recebido_em` é a hora local do servidor em ISO 8601. Quem recebe o aviso lê a caixa
(`GET /v1/whatsapp/mensagens`) para ver o que o cliente escreveu.

## Ler a caixa de entrada

```bash
curl -sS -H "Authorization: Bearer $WHATSAPP_INBOX_TOKEN" \
  "https://willpdv.com.br/v1/whatsapp/mensagens?desde=2026-11-30&limite=50"
```

`desde` é uma data ISO (`AAAA-MM-DD` ou `AAAA-MM-DD HH:MM:SS`). `limite` padrão é 50;
abaixo de 1 vale 1 e acima de 200 vale 200. A lista vem da mais recente para a mais antiga.
Token ausente, errado ou variável vazia: 401. A comparação do token não depende do tamanho
dele no meio da conta.

## Conversas na central

A tela fica em `https://willpdv.com.br/central/`, no menu **Conversas**. Usa a mesma
sessão da central (cookie e, para enviar, o CSRF que a página já manda). O painel das
lojas (`/painel/`) não tem essa aba. Quem entra só com a senha de uma loja recebe 401.

A lista agrupa por número (nome, última mensagem, horário, não lidas). Abrir a conversa
mostra o histórico — recebidas e enviadas, com o status enviada, entregue ou lida — e marca
as recebidas como lidas. A tela atualiza sozinha a cada 10 segundos. Nada é enviado sozinho:
só o botão Enviar.

O texto sai por `POST https://graph.facebook.com/v21.0/{WHATSAPP_PHONE_NUMBER_ID}/messages`
com `Authorization: Bearer` do `WHATSAPP_ACCESS_TOKEN`. Se a última mensagem da pessoa tem
mais de 24 horas, a central não chama a API e avisa que, nessa janela, o WhatsApp só aceita
um modelo (template). Esta tela não envia modelo.

`WHATSAPP_DONO_EMAIL` não é mais usada. Quem abre a central já é o fornecedor.

## WhatsApp e Claude na central

Menu **WhatsApp e Claude** em `/central/` (`backend/whatsapp_conector.py`, `whatsapp_envios.py`, `conector_mcp.py`).
Tudo nasce desligado. Usa o mesmo `WHATSAPP_PHONE_NUMBER_ID` e `WHATSAPP_ACCESS_TOKEN`: não há variável nova.

**Contatos liberados.** Só eles recebem mensagem pelo conector ou pelo aviso de fechamento. A Meta exige que a pessoa
tenha aceitado receber. O Claude não acrescenta contato.

**Fechamento de caixa.** Com a chave ligada, cada fechamento que chega vai para os contatos marcados naquela loja, na
mesma tarefa do e-mail, uma vez por contato. Não sai o que chegou antes de ligar nem o que tem mais de 12 horas. Quem
escreveu nas últimas 24 horas recebe texto comum; os outros, o modelo `fechamento_de_caixa` (categoria Utilidade,
português do Brasil), que o fornecedor cadastra no WhatsApp Manager com o texto que a tela mostra. Recusa da Meta tenta
até 3 vezes; sem confirmação, não repete.

**Conector do Claude.** Endereço: `https://willpdv.com.br/v1/whatsapp/mcp`. Desligado, responde 404. Ligado, exige OAuth
2.1 com PKCE; o código só sai pelo botão Autorizar da central e só volta para `https://claude.ai/api/mcp/auth_callback`.
O acesso dura 1 hora e a renovação troca a cada uso. Desconectar, desligar ou trocar o `PDV_API_TOKEN` derruba tudo.
Ferramentas: `listar_contatos`, `ler_mensagens` (sem marcar como lida), `enviar_mensagem` e `enviar_fechamento`. Limites
por hora e por dia na tela. A tabela `whatsapp_envios` registra quando, para quem e o resultado, sem o texto.
Não ligue um robô que responda clientes por este conector: a Meta cobra e limita assistente de IA de uso geral.
