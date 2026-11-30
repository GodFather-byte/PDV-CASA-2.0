# O caixa da sua casa, mesmo quando a internet cai

Dois programas para quem vende bebida e comida no balcão: **WillPDV**, para bar, boate, casa noturna e evento, e **Will Adega**, para adega e distribuidora. A venda fica no computador da loja. O dono acompanha pelo celular.

![WillPDV](instalador/willpdv-logo.png)
![Will Adega](instalador/willadega-logo.png)

## As duas edições

### WillPDV — bar, boate, casa noturna e evento

Feito para o salão. Mesa, comanda, garçom, comissão, quartos e o porteiro no celular. O cardápio por QR é só para o cliente olhar o preço. **A boate não recebe pedido online.**

### Will Adega — adega e distribuidora de bebidas

Feito para quem compra e revende bebida. Cardápio por QR com pedido online, preço de custo e lucro, nota de compra importada do XML e relatórios de margem. Sem mesa, sem comissão de casa noturna e sem porteiro.

## O que você ganha

- ⚡ **Caixa rápido.** O operador lança o produto, recebe e fecha. O movimento do dia não depende de um site. Se a casa tiver logotipo, ele aparece no topo da tela.
- 📄 **Cupom mais curto.** O cupom e o fechamento podem sair com menos linhas, para gastar menos papel. Dá para desligar.
- 📦 **Estoque.** Cada venda baixa o saldo. Dá para ver o que acabou, o que está no mínimo e montar a lista de compra.
- 📱 **Painel do dono no celular.** Faturamento de onde você estiver. Dá para marcar uma meta do mês e esconder os valores na tela daquele aparelho. Na adega, a aba Relatórios mostra custo, lucro e margem do período, o que mais deu lucro, estoque a custo e a preço de venda, e as notas de compra.
- 🚪 **Porteiro no celular (WillPDV).** Quem está na porta consulta a comanda sem ir até o caixa.
- 🧾 **Cardápio por QR.** O cliente aponta a câmera e vê o cardápio. Na Will Adega, esse cardápio também vira pedido. Na boate, é só consulta.
- 🛵 **Pedidos online, só na Will Adega.** O pedido chega no caixa para a equipe aceitar. A edição de boate não tem esse botão.
- 📥 **Nota de compra com lucro previsto (Will Adega).** O gerente importa o XML da nota do fornecedor (ou um ZIP com várias). Antes de lançar, confere o produto, o fardo e o custo. A tela mostra quanto a mercadoria deve render e quanto já rendeu.
- 📊 **Relatórios em PDF e CSV.** No computador, o gerente filtra o período e exporta. Abre no Excel ou imprime.
- 🔄 **Atualização do programa.** Quando sai uma versão nova, o caixa pode baixar e instalar sozinho, com o movimento parado, sem formatar o computador.
- 🔌 **Funciona sem internet.** A venda grava no computador da loja. Quando a rede volta, o caixa conversa com a nuvem (licença, painel e pedidos da adega).
- 🏪 **Mais de um caixa na mesma loja.** Dois ou mais computadores vendem no mesmo estoque, com o fiado e os preços iguais. Cada caixa tem o seu turno, a sua gaveta e a sua impressora. Se você tem mais de uma loja, cada uma opera sozinha e o dono abre o painel daquela casa.
- 🔒 **Quem vê o custo.** O operador de caixa não vê preço de custo nem lucro. Isso fica com o gerente.
- 💬 **Resumo no WhatsApp.** No fechamento, o sistema monta o resumo do dia e abre o WhatsApp para você enviar. Não é um robô: quem manda a mensagem é o seu celular.

## WillPDV e Will Adega

| | WillPDV | Will Adega |
| --- | --- | --- |
| Bar, boate, evento | Sim | Não é o foco |
| Adega e distribuidora | Não é o foco | Sim |
| Mesa, comanda e garçom | Sim | Não |
| Porteiro no celular | Sim | Não |
| Comissão e quartos | Sim | Não |
| Cardápio por QR | Consulta | Consulta e pedido |
| Pedido online | Não | Sim |
| Custo, lucro e nota fiscal de compra (XML) | O gerente pode usar | Sim, é o centro da edição |
| Painel no celular | Sim | Sim, com a aba Relatórios |
| Venda sem internet | Sim | Sim |

## Como funciona

1. **Instalação.** O programa entra no computador da loja. Na primeira entrada, uma lista mostra o que falta: licença, dados da casa, impressora, produtos, nuvem e cópia de segurança. No WillPDV você escolhe o tipo de negócio. Na Will Adega esse tipo já vem certo.
2. **Cadastro.** Você coloca os produtos, os preços e quem pode operar. Na adega, dá para trazer a planilha ou a nota do fornecedor em XML.
3. **Vender.** A equipe atende. O estoque acompanha. Você olha o resultado no celular.

## Fale conosco

Quer ver o caixa na sua casa? Chame no WhatsApp.

**WhatsApp:** (XX) XXXXX-XXXX

> Troque este número pelo contato comercial antes de publicar a página. Ele está de propósito em branco.

**Mensalidade:** a combinar. O valor não está nesta página.

A licença é mensal. Sem ela, o caixa avisa e, depois da carência, pede a renovação.

## Checkout do site (Mercado Pago)

O site público (`/site/`) pode cobrar os planos pelo Checkout Pro (Pix e cartão). O preço é o do servidor, a partir do id do plano. A instalação continua grátis. Sem `MP_ACCESS_TOKEN`, os botões Assinar agora e Comprar abrem o WhatsApp (`wa.me/5511927382887`, ou o número de `PDV_SITE_WHATSAPP`) e `POST /v1/pagamentos/checkout` responde 503. Dá para publicar antes de colar o token.

O pedido fica nas tabelas `site_pedidos` e `site_pagamentos` do mesmo banco da nuvem (`PDV_NUVEM_DB_URL`). Isso não emite licença sozinho: o pagamento é registrado para o acompanhamento.

| Variável | Onde | Para quê |
| --- | --- | --- |
| `MP_ACCESS_TOKEN` | Servidor (Render) | Access Token da aplicação. O de teste começa com `TEST-`. Nunca commitar e nunca logar. |
| `MP_WEBHOOK_SECRET` | Servidor | `POST /v1/pagamentos/webhook` e o webhook das mensalidades exigem `x-signature`. Vazio: os dois respondem 503 e não gravam pagamento. |
| `PDV_ABRIR_DOCS` | Servidor | `1` liga `/docs`, `/redoc` e `/openapi.json`. Sem ela, essas rotas ficam fechadas. |
| `PUBLIC_BASE_URL` | Servidor | Origem `https` (sem caminho) do site público, dos retornos do checkout e do `notification_url`. Sem ela, vale `https://willpdv.com.br` (`backend/site_precos.py`). Não coloque o host `*.onrender.com`: esse continua sendo o da API dos caixas. |

Como testar com um token de teste:

1. Em [Suas integrações](https://www.mercadopago.com.br/developers/panel/app), abra a aplicação de teste e copie o Access Token (`TEST-...`).
2. Defina `MP_ACCESS_TOKEN` no ambiente (e, se quiser validar a assinatura, `MP_WEBHOOK_SECRET` com o mesmo segredo do painel). Não coloque o token no git.
3. Suba a API (`python -m uvicorn backend.main:app --host 0.0.0.0 --port 8000`) e abra `/site/`.
4. No cartão do plano, alterne Mensal/Anual e clique em Assinar agora (mensal) ou Comprar (anual). Preencha nome, e-mail, WhatsApp e nome da loja.
5. Com token `TEST-`, o navegador vai para o checkout de teste (`sandbox_init_point`). Pague com um [comprador e cartão de teste](https://www.mercadopago.com.br/developers/pt/docs/checkout-pro/additional-content/your-integrations/test/accounts) do Mercado Pago. No anual, o cartão pode parcelar em até 10 vezes; o Pix segue à vista.
6. O retorno cai em `/site/obrigado`, `/site/pagamento-pendente` ou `/site/pagamento-falhou`.
7. O Mercado Pago chama `/v1/pagamentos/webhook`. A nuvem busca `GET /v1/payments/{id}` e grava o pedido. Reenviar a mesma notificação não duplica a linha.

## Aviso de mensagem nova no WhatsApp

A nuvem recebe o WhatsApp da Meta em `POST /v1/whatsapp/webhook` e grava a conversa. A resposta no WhatsApp continua saindo só quando alguém clica Enviar na central.

Para um assistente externo saber na hora que chegou mensagem de cliente, defina as duas variáveis no serviço `willpdv-nuvem`. As duas juntas: se faltar uma, a nuvem não avisa e não dá erro.

| Variável | Onde | Para quê |
| --- | --- | --- |
| `WHATSAPP_NOTIFY_URL` | Servidor (Render) | URL http(s) que recebe um POST quando entra mensagem nova. |
| `WHATSAPP_NOTIFY_TOKEN` | Servidor (Render) | Valor do cabeçalho `Authorization: Bearer`. Não commitar e não logar. |

O POST não segura a resposta para a Meta: sai em outra thread, com timeout de 5 segundos, no máximo um a cada 5 segundos por processo. O primeiro aviso sai na hora. O corpo é só `evento`, `quantidade` e `recebido_em` (hora local em ISO 8601). Não leva texto, telefone nem nome. Status de entrega ou leitura, e mensagem que a Meta repetir, não avisam. Falha nesse POST não muda o `200` para a Meta. O guia está em [docs/WHATSAPP_WEBHOOK.md](docs/WHATSAPP_WEBHOOK.md).

## Para quem mexe no programa

O guia de instalação, testes, licença e nuvem ficou em [docs/DESENVOLVIMENTO.md](docs/DESENVOLVIMENTO.md).

Licença do código: proprietária, código visível. Veja [`LICENSE`](LICENSE).
