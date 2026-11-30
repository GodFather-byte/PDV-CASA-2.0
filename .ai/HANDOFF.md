# Handoff de 30/11/2026: telefone do site (branch `cursor/whatsapp-contato-site-0bfa`)

- O contato comercial do site (`/`, `/site/`, termos, privacidade, retorno do checkout, botão flutuante e JSON-LD) passou de `5511915168336` / `(11) 91516-8336` para `5511927382887` / `(11) 92738-2887`.
- O padrão fica em `backend/site_precos.py` (`WHATSAPP_PADRAO`). `PDV_SITE_WHATSAPP`, se estiver preenchida no Render, continua por cima. Essa variável não está no `render.yaml`.
- Mensagem padrão do `wa.me`: `Olá! Quero saber mais sobre o WillPDV`.
- O site é este repositório, servido pelo `willpdv-nuvem`. O auto-deploy desse serviço está desligado. Este PR não faz merge nem deploy.
- Pendência do dono: depois do merge, deploy manual do `willpdv-nuvem`. Se `PDV_SITE_WHATSAPP` no painel for o número antigo, apagar ou trocar para `5511927382887`. Sem isso o site no ar não muda.
