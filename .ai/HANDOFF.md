# Handoff: copiloto com duas IAs (Claude e Gemini), chat novo na web e mais poderes

Pedido do dono em 30/12: IA mais completa no caixa e na central, com Claude e Gemini no mesmo chat e seletor na tela.
Guia: `docs/COPILOTO.md`.

## Feito na nuvem (não muda a versão do caixa)

- **Duas IAs**: `backend/copiloto_gemini.py` traduz a conversa (que continua no formato da Anthropic) para o Gemini
  e devolve as assinaturas de pensamento intactas. A tela manda `ia: "claude" | "gemini"` a cada pergunta. Áudio com
  o Claude: o Gemini transcreve e o Claude responde (`copiloto_audio`, custo anotado sem gastar a cota).
- **Anexos**: além das fotos, `arquivos` com PDF e áudio (até 4 MB cada).
- **Mais poderes** (`backend/copiloto_cadastros.py`): qualquer cadastro menos `operadores`, configurações públicas
  da loja e contas a pagar, sempre como proposta assinada. Para o caixa, só entram quando ele manda
  `recursos: ["cadastros"]`.
- **Conversas guardadas** (`backend/copiloto_conversas.py`, tabela `copiloto_conversas`): por loja e por origem,
  40 conversas, 80 mensagens, sem anexo. A tabela nasce pelo `create_all`, sem RLS; conferido em 30/12 que `anon` e
  `authenticated` não têm privilégio nas tabelas do `willpdv_app`.
- **Chat novo** (`backend/copiloto_web/`): seletor de IA embaixo do campo, negrito, lista e tabela sem `innerHTML`,
  anexar foto, PDF e áudio, gravar pelo microfone (liberado no cabeçalho só em `/painel/`, `/retaguarda/` e
  `/central`), copiar, tentar de novo, tela grande e gaveta de conversas. As três páginas montam com
  `CopilotoWill.montar({chave, api})`.

Variáveis no Render: `GEMINI_API_KEY` (o dono cola), `GEMINI_MODELO`, `COPILOTO_IA_PADRAO`, `GEMINI_PENSAMENTO`.
Sem a chave do Gemini nada muda: o seletor nem aparece.

Custo medido em 52 perguntas reais de dezembro (média de 18,6 mil tokens de entrada e 1,7 mil de saída): cerca de
US$ 0,003 por pergunta no `claude-haiku-5-5` e US$ 0,04 no `gemini-3.8-flash` com o preço de 2027.

Nenhuma chamada real às IAs foi feita: tudo testado com a API simulada. A primeira conversa de verdade é a prova,
principalmente o Gemini com ferramentas e a gravação do microfone em celular.

Testes: `tests.test_copiloto_ias`, `tests.test_copiloto_cadastros`, `tests.test_copiloto`,
`tests.test_copiloto_composicao`, `tests.test_copiloto_caixa`, `tests.test_seguranca_http`.

## Falta desta entrega

- Janela nova do copiloto no caixa (`src/ui_qt/copiloto.py`): seletor de IA, texto formatado, anexos, conversas
  guardadas e `recursos: ["cadastros"]` com a permissão do operador conferida antes do Confirmar. Sai numa versão
  nova do caixa.
- Fora da IA por decisão: vender, cancelar venda, desconto, sangria, turno e nota fiscal.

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
