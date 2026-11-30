# Handoff de 30/11/2026: Conversas do WhatsApp na central (branch `cursor/whatsapp-central-9a7a`)

- A aba saiu do `/painel/` (painel das lojas) e foi para a central do fornecedor: `https://willpdv.com.br/central/`, menu Conversas. Sessão e CSRF são os que a `/central` já usa (`/v1/fornecedor/whatsapp/conversas`).
- O webhook `GET/POST /v1/whatsapp/webhook` e `GET /v1/whatsapp/mensagens` (Bearer `WHATSAPP_INBOX_TOKEN`) continuam iguais.
- Envio só no clique em Enviar (`WHATSAPP_PHONE_NUMBER_ID` + `WHATSAPP_ACCESS_TOKEN`). Fora das 24 h avisa que só template passa e não envia template. Marca lida ao abrir. Atualiza a cada 10 s.
- `WHATSAPP_DONO_EMAIL` deixou de ser usada: quem entra na central já é o fornecedor. As outras envs do webhook não mudaram.
- Testes: `tests/test_whatsapp.py`.
- Pendência do dono: se `WHATSAPP_DONO_EMAIL` foi colada no Render, pode apagar. Phone number id e access token continuam necessários para enviar. Este PR não faz merge nem deploy.
