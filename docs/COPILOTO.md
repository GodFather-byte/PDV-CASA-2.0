# Copiloto: a IA que conversa, consulta e prepara alterações

O copiloto é a conversa com IA da central do fornecedor, da retaguarda, do painel do dono e do caixa. Ele consulta
os dados da loja que estão na nuvem (vendas, caixa, estoque, cadastros) e **prepara** alterações. Nada é gravado
sozinho: cada alteração vira um cartão na conversa e só vai para o caixa depois do **Confirmar**.

## As duas IAs

A tela tem um seletor embaixo do campo de mensagem, e a escolha vale para a próxima pergunta. Dá para trocar no meio
da conversa.

| | Claude | Gemini |
|---|---|---|
| Texto, consultas e alterações | sim | sim |
| Foto | sim | sim |
| PDF (nota de compra, lista de preços, cardápio) | sim | sim |
| Áudio (pedido falado) | o Gemini transcreve e o Claude responde | sim, direto |

O seletor só aparece quando as duas chaves estão configuradas na nuvem. Com uma só, a conversa usa a que existe.

**Reserva.** Se o Gemini recusar a pergunta (a cota gratuita acabou, a chave caiu, o Google está fora do ar), o
Claude assume a mesma pergunta de onde ela parou e a resposta avisa que foi ele. Áudio é a exceção, porque só o
Gemini ouve. O contrário não acontece: o que foi mandado para o Claude não vai sozinho para o Google.

## No caixa (a partir da versão 1.14.65)

O botão **✦ Copiloto** da Visão geral abre a mesma conversa numa janela do caixa: seletor Claude | Gemini embaixo do
campo, resposta com negrito, lista e tabela, pedidos prontos para tocar, **☰ Conversas** para reabrir uma conversa
guardada e **Tentar de novo** quando a nuvem falha. Para anexar: o botão 📎, arrastar o arquivo para a janela ou
colar um print com Ctrl+V. No computador o áudio entra como arquivo (WAV, MP3, OGG, FLAC, AAC, M4A); gravar na hora
é pelo painel do dono, no celular.

**A IA alcança o que o operador logado alcança.** Abre o copiloto quem pode mexer no cadastro de produtos. Daí em
diante vale o nível de cada um: quem não abre a tela de clientes não consulta nem altera cliente pela IA, e o mesmo
vale para configurações e contas a pagar. A janela confere de novo na hora do Confirmar. As conversas guardadas são
de cada operador: o que o gerente perguntou não aparece para quem entra depois.

## O que dá para mandar

- Texto, até 3 fotos (reduzidas no aparelho), 1 PDF de até 4 MB e um áudio de até 2 minutos por mensagem.
- O botão do microfone grava o pedido; o navegador pede a permissão na primeira vez. Sem microfone, o clipe aceita
  um arquivo de áudio.
- Foto, PDF e áudio não ficam guardados: no histórico fica só a marca de que havia anexo.

## Conversas guardadas

Cada conversa fica guardada na nuvem e abre de novo em outro aparelho (botão ☰). São separadas por loja e por quem
conversa: o caixa não vê a conversa do dono, nem o contrário, e no caixa cada operador vê só as suas. Ficam as 40
mais recentes de cada um, com até 80 mensagens. Apagar pede confirmação.

## O que ele faz

- **Consulta**: vendas por hora, produtos vendidos, cupons, cancelamentos e descontos, caixa aberto, fechamentos e
  sangrias, comandas abertas, estoque, contas a pagar, qualquer cadastro e as configurações da loja.
- **Produtos**: preço, custo, nome, descrição, NCM, estoque (entrada, saída, contagem, quebra), cadastro novo.
- **Doses, combos e perguntas do caixa**: dose que baixa a fração da garrafa, combo, o que o produto leva junto e a
  pergunta com baixa no item escolhido (qual energético vai na dose). Detalhes em `COMPOSICAO_E_ESCOLHAS.md`.
- **Outros cadastros**: grupos, subgrupos, clientes, fornecedores, formas de pagamento, bairros de entrega,
  unidades, observações e plano de contas (criar, alterar e excluir).
- **Configurações da loja**: as mesmas da retaguarda (módulos, caixa, mesas e serviço, estoque, impressão,
  aparência).
- **Contas a pagar**: lançar (inclusive todo mês) e dar baixa.

## O que fica fora

Vender, cancelar venda, dar desconto, sangria, abrir e fechar turno e emitir nota fiscal continuam só no caixa:
é dinheiro e fisco, e um engano da IA ali não tem volta. Operadores, senhas, permissões, nuvem, e-mail e
integrações também não passam pela IA.

## Para o fornecedor: chaves, modelos e custo

As chaves ficam só na nuvem (Render, variáveis de ambiente do serviço); o caixa nunca as vê.

| Variável | Para quê |
|---|---|
| `ANTHROPIC_API_KEY` | liga o Claude |
| `GEMINI_API_KEY` | liga o Gemini (chave do Google AI Studio) |
| `COPILOTO_MODELO` | modelo do Claude (padrão `claude-haiku-5-5`) |
| `GEMINI_MODELO` | modelo do Gemini (padrão `gemini-3.5-flash-lite`; para mais qualidade, `gemini-3.8-flash`) |
| `COPILOTO_IA_PADRAO` | `claude` ou `gemini`: qual vem escolhida na tela (padrão `claude`) |
| `GEMINI_PENSAMENTO` | quanto o Gemini pensa antes de responder (padrão `low`; vazio desliga) |

Preço de tabela por milhão de tokens (entrada / saída), conferido em 30/12/2026:

| Modelo | Preço em dólar |
|---|---|
| `claude-haiku-5-5` | 0,10 / 0,50 |
| `claude-sonnet-5-5`, `claude-sonnet-5-6` | 2 / 10 |
| `gemini-3.1-flash-lite` | 0,25 / 1,50 |
| `gemini-3.5-flash-lite` (padrão do Gemini) | 0,30 / 2,50 |
| `gemini-3.8-flash` | 0,75 / 3,75 até 31/12/2026; 1,50 / 7,50 depois |

Pela média de 52 perguntas reais de dezembro (18,6 mil tokens de entrada e 1,7 mil de saída), uma pergunta sai
perto de US$ 0,003 no `claude-haiku-5-5`, US$ 0,01 no `gemini-3.5-flash-lite` e US$ 0,04 no `gemini-3.8-flash`.

Cada pergunta gasta 1 uso da cota da loja, qualquer que seja a IA; a transcrição do áudio não gasta uso, mas o
custo dela entra no total. O custo de cada uso fica em `ia_usos` e aparece somado por loja na central.

**Cota gratuita do Google.** Vale quando a chave do AI Studio é de um projeto sem faturamento. O dono escolheu
começar por ela (30/12/2026). O que isso traz:

- O limite é do projeto, então é um só para todas as lojas. Em 30/12/2026 os projetos gratuitos mostravam perto de
  500 pedidos por dia e 15 por minuto no Flash-Lite (o Flash comum, 20 por dia), e o Google muda isso sem aviso. Cada
  pergunta do copiloto gasta de 2 a 8 pedidos, um a cada consulta que a IA faz.
- Quando o limite estoura, a reserva acima entra: o Claude responde.
- No plano gratuito o conteúdo enviado é usado pelo Google para melhorar os produtos deles; no pago, não. CPF e RG
  não vão em nenhum dos dois casos, mas venda, produto e nome de cliente vão.

## Para quem mexe no código

- Nuvem: `backend/copiloto.py` (conversa, propostas, rotas), `backend/copiloto_gemini.py` (adaptador: a conversa
  fica no formato da Anthropic e o Gemini entra traduzido, com as assinaturas de pensamento devolvidas intactas),
  `backend/copiloto_cadastros.py` (cadastros, configurações e contas), `backend/copiloto_caixa.py` (vendas e caixa)
  e `backend/copiloto_conversas.py` (histórico, tabela `copiloto_conversas`).
- Tela: `backend/copiloto_web/` (um widget só, montado com `CopilotoWill.montar({chave, api})`). A política de
  segurança da nuvem não aceita estilo nem script embutido: o texto formatado é montado nó a nó, sem `innerHTML`.
- Rotas por prefixo (`/v1/copiloto` no caixa, `/v1/painel/copiloto` no painel, `/v1/fornecedor/copiloto` e
  `/v1/fornecedor/lojas/{chave}/copiloto` na central): `GET ""`, `POST /mensagem`, `POST /confirmar`,
  `POST /descartar`, `GET /conversas`, `GET /conversas/{id}`, `POST /conversas/apagar`.
- `POST /mensagem` aceita `mensagens`, `ia` (`claude` ou `gemini`), `formato: "markdown"`, `conversa` (id ou `null`
  para guardar) e, na última mensagem, `imagens` e `arquivos` (`[{tipo, dados em base64}]`).
- Caixa antigo: não manda `formato` nem `recursos`, então recebe texto simples e só as ferramentas que já tinha.
- Caixa novo: manda em `recursos` o que o operador alcança (`"cadastros"`, `"cadastro:<entidade>"`, `"config"`,
  `"contas"`; ver `recursos_do_operador` em `src/ui_qt/copiloto.py`) e a nuvem limita a IA a isso
  (`copiloto_cadastros.limites_do_caixa`). Antes do Confirmar a janela confere a permissão de novo
  (`exigir_para_confirmar`), porque o comando da retaguarda é aplicado sem perguntar quem pediu. O cabeçalho
  `X-PDV-Operador` separa as conversas guardadas por operador.
- Janela do caixa: `src/ui_qt/copiloto.py` (tela), `src/ui_qt/copiloto_texto.py` (Markdown simples para o texto
  rico do Qt, sempre com `escape`) e `src/sync/copiloto.py` (cliente da nuvem).
- Testes: `tests/test_copiloto.py`, `test_copiloto_composicao.py`, `test_copiloto_caixa.py`,
  `test_copiloto_ias.py`, `test_copiloto_cadastros.py` e `test_copiloto_janela.py`. Nenhum chama a IA de verdade.
