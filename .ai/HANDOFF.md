# Handoff: visual novo do site willpdv.com.br (30/12/2026)

Pedido do dono em 30/12: "o site está muito feio, mude totalmente o visual". Mexe só em `backend/site_web/`,
`backend/site.py` e `tests/test_site.py`; preços, checkout, teste grátis, atendente, textos legais, links e metadados
continuam os mesmos.

- **Identidade**: a cor vem do ícone de cada programa. `data-edicao` no body (e em cada cartão de plano) comanda
  `--cor`, `--cor-funda` e `--destaque`; `data-so` mostra a frase, o preço e a venda de exemplo da edição escolhida em
  "Qual é o seu negócio?". Sem script fica no Will Adega.
- **Saiu** a cena 3D (500 KB de script). Entraram capturas do painel e do cardápio com loja de exemplo (`tela-*.webp`):
  se essas telas mudarem muito, refazer as capturas com dados fictícios, nunca com loja real.
- **Preço de cartaz**: `site.preco_cartaz` separa R$, reais e centavos; `checkout.js` lê o texto do cartão, então o
  texto sem as marcas precisa continuar igual ao `fmt_brl` (tem teste).
- **Voltar atrás**: reverter o commit do visual na main (o Render publica sozinho) ou, no Render, voltar ao deploy
  anterior.

O handoff da 1.14.66 (caixa reinstalado, backup da nuvem, adega sem configuração de boate) está no git, commit e559366.
**Não trocar o arquivo `PDV_LICENCA_CHAVE` do servidor**: além das licenças, os backups dependem dele.

## Continua pendente com o dono

- Homologar no tablet/iPhone, na rede da loja e na impressora USB de verdade.
- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha — o totem local cobre o salão; o QR da nuvem segue pendente.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva da planilha, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
- IA: colar `GEMINI_API_KEY` no Render e decidir a IA padrão das lojas (Gemini grátis ou Claude).
- EA-SUPERACOES2: o caixa principal não fala com a nuvem desde 27/12 01:00 e o backup dele (26/12) é do formato
  antigo. Se o computador morreu, só o código de instalação de 10/11 abre esse backup: não gerar kit novo antes.
- Backups antigos da Casa Verde (30/11, 4 MB) e da Resenha 011 (até 17/12): abrem só com os códigos de instalação
  anteriores aos kits de 20/12 e 23/12, se ele ainda os tiver.
