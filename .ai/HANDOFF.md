# Handoff: versão 1.14.65, copiloto com duas IAs (Claude e Gemini) na nuvem e no caixa

Pedido do dono em 30/12: IA mais completa no caixa e na central, com Claude e Gemini no mesmo chat e seletor na tela.
Guia: `docs/COPILOTO.md`. A parte da nuvem saiu no PR #280; este trabalho fecha o caixa.

## Nuvem (no ar desde o #280)

- **Duas IAs**: `backend/copiloto_gemini.py` traduz a conversa (que continua no formato da Anthropic) para o Gemini
  e devolve as assinaturas de pensamento intactas. A tela manda `ia: "claude" | "gemini"` a cada pergunta. Áudio com
  o Claude: o Gemini transcreve e o Claude responde (`copiloto_audio`, custo anotado sem gastar a cota).
- **Modelo do Gemini**: `gemini-3.5-flash-lite`, escolha do dono em 30/12 (troca por `GEMINI_MODELO`).
- **Cota gratuita e reserva**: o dono vai usar a chave gratuita do AI Studio (limite por projeto, conteúdo usado
  pelo Google). Se o Gemini recusar, o Claude assume a mesma pergunta (`conversar`, `gemini.sem_marcas`) e a
  resposta leva `aviso`; nunca o contrário. Falta ele decidir se o Gemini vira o padrão (`COPILOTO_IA_PADRAO`).
- **Mais poderes** (`backend/copiloto_cadastros.py`): qualquer cadastro menos `operadores`, configurações públicas
  da loja e contas a pagar, sempre como proposta assinada. CPF e RG de pessoa não vão para a IA.
- **Conversas guardadas** (`backend/copiloto_conversas.py`, tabela `copiloto_conversas`): por loja e por origem; no
  caixa, por operador (`caixa:<id>`, cabeçalho `X-PDV-Operador`). A tabela nasce pelo `create_all`, sem RLS;
  conferido em 30/12 que `anon` e `authenticated` não têm privilégio nas tabelas do `willpdv_app`.
- **Chat novo** (`backend/copiloto_web/`) na central, na retaguarda e no painel do dono.

Variáveis no Render: `GEMINI_API_KEY` (o dono cola; até lá o seletor não aparece), `GEMINI_MODELO`,
`COPILOTO_IA_PADRAO`, `GEMINI_PENSAMENTO`.

## Caixa (versão 1.14.65)

- Janela nova (`src/ui_qt/copiloto.py`): seletor de IA, resposta formatada (`src/ui_qt/copiloto_texto.py`, sempre
  com `escape`), sugestões, anexos (foto, PDF, áudio em arquivo, arrastar e Ctrl+V), conversas guardadas, copiar e
  tentar de novo.
- **Permissão**: a janela manda em `recursos` o que o operador logado alcança e a nuvem limita a IA a isso
  (`limites_do_caixa`); antes do Confirmar a janela confere de novo (`exigir_para_confirmar`). Caixa antigo continua
  só com as ferramentas antigas.
- Não tem gravação de microfone no caixa (traria o QtMultimedia para o instalador): áudio entra como arquivo.

Custo medido em 52 perguntas reais de dezembro (média de 18,6 mil tokens de entrada e 1,7 mil de saída): perto de
US$ 0,003 por pergunta no `claude-haiku-5-5`, US$ 0,01 no `gemini-3.5-flash-lite` e US$ 0,04 no `gemini-3.8-flash`.

Nenhuma chamada real às IAs foi feita: tudo testado com a API simulada (e as páginas, em navegador com a nuvem
local). A primeira conversa de verdade é a prova, principalmente o Gemini com ferramentas e o microfone no celular.

Testes: `tests.test_copiloto_janela`, `tests.test_copiloto_ias`, `tests.test_copiloto_cadastros`,
`tests.test_copiloto`, `tests.test_copiloto_composicao`, `tests.test_copiloto_caixa`, `tests.test_seguranca_http`.

Fora da IA por decisão: vender, cancelar venda, desconto, sangria, turno e nota fiscal.

## Saída de dados do banco da nuvem (30/12)

O Supabase grátis limita a 5 GB por mês os dados que saem do banco. `backend/leitura_economica.py` passou a ler
retratos e vendas pela marca (md5) e a baixar só o que mudou; totais do mês e do histórico são somados no banco.
Leitura nova de retrato ou venda na nuvem deve passar por esse módulo. A cópia diária do banco
continua baixando tudo todo dia.

## Publicação dos instaladores

O `build-windows.yml` unificado (29/12) nunca tinha publicado: a busca do rascunho terminava em `| head -1` e, com
`pipefail`, a publicação parava com código 141 (SIGPIPE) antes da primeira edição. As duas tentativas (1.14.64 em
29/12 e 1.14.65 em 30/12) falharam igual. Trocado por `sed -n 1p`; `tests/test_ci_protecao.py` guarda a regra.

## Continua pendente com o dono

- Homologar no tablet/iPhone, na rede da loja e na impressora USB de verdade.
- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha — o totem local cobre o salão; o QR da nuvem segue pendente.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Desta leva da planilha, ficou para depois: juntar duplicados sozinho, planilha de foto e de campos fiscais, e um
  histórico de preço além dos 90 dias da fila.
