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

# Handoff de 29/11/2026: correções de cobrança, sessão e estoque (branch `correcoes-cobranca`)

- Data da licença: `cobranca_mercadopago.recalcular` usa `data_sem_reduzir`. O recálculo (loja ou rede) nunca baixa a
  `licenca_ate` já concedida, salvo estorno (cobrança estornada ou pagamento refunded/charged_back). Central mostra
  "Plano da rede" / "Sem assinatura" (`tipo_assinatura` em `central_fornecedor.py`).
- Erro 500 do painel: `ObjectDeletedError` da `PainelSessao` (sessão apagada por outra requisição, ex. /grupo/voltar)
  agora vira 401 pelo `exception_handler` em `backend/main.py`. Visto nos logs do Render em 27/11.
- Estoque no "Novo" da retaguarda: o formulário manda `estoque_inicial` junto do `cadastro.salvar`; o caixa
  (`RetaguardaController._salvar_cadastro`) cria o produto e lança a entrada na mesma transação. Caixa antigo ignora
  o campo (cria sem estoque, como antes): vale de verdade a partir da próxima versão do caixa.
- Renovação automática da licença já existia (`sincronizador._rodada` → `licenca_nuvem.renovar`, a cada 6 h, mesmo
  com sessão aberta, e na tela de entrada). Nada mudou.
- Cópia diária do banco: `.github/workflows/backup-banco.yml` (pg_dump do Neon, gpg AES256, artefato por 30 dias).
  Precisa dos segredos `BACKUP_DB_URL` e `BACKUP_SENHA` no repositório (o dono cola).
- Pendente do dono: verificação em duas etapas na conta do Neon; alertas de dependências do GitHub (o token da sessão
  não tem permissão: ligar em Settings > Code security).
- Testes: `tests/test_correcoes_cobranca.py`.

# Handoff de 29/11/2026: melhorias da central do fornecedor (branch `central-melhorias`)

- Entrada com código: `backend/central_dois_fatores.py`. Só liga com `PDV_CENTRAL_EMAIL` no Render. Credencial certa
  num aparelho novo → código de 6 dígitos por e-mail (10 min, 5 tentativas) → `/v1/fornecedor/login/codigo` abre a
  sessão e grava `will_central_aparelho` (30 dias). E-mail fora do ar devolve 503 dizendo para apagar a variável.
- Alertas: `backend/alertas_fornecedor.py`, disparado no middleware de `main.py` (no máximo a cada 10 min). Caixa
  calado há 60 min com turno aberto (`dados.caixa` do retrato) e erro novo nível "error". Cada acontecimento sai uma vez
  (`fornecedor_alertas`). Destino: PDV_CENTRAL_EMAIL ou o do resumo de vencimentos.
- Pedido de ajuda do dono: `POST /v1/painel/ajuda` (`backend/recados.py`) vira `ChamadoFornecedor` com título
  "[Dono] ..." e manda e-mail na hora. Máximo 3 por hora por loja. O dono vê as respostas no painel (aba Hoje).
- Financeiro: `GET /v1/fornecedor/financeiro?mes=AAAA-MM` (`backend/financeiro_fornecedor.py`), vista nova na central.
- Recado às lojas: `backend/recados.py` (central publica/encerra). O caixa manda `recado_id` no envio; a nuvem só
  devolve `recado` quando muda. Caixa: `src/sync/recado_nuvem.py` + faixa na visão geral. **A parte do caixa precisa
  de versão nova**; o painel já mostra sem atualizar.
- Janela da loja na central em 4 abas (Licença, Acesso do dono, Recursos, Suporte) e botão "Conectar pelo RustDesk"
  (`rustdesk://connection/new/ID`, ainda não testado num PC real) + "Copiar ID".
- Testes: `tests/test_central_dois_fatores.py`, `tests/test_central_melhorias.py`, `tests/test_qt_recado_fornecedor.py`.

# Handoff de 28/11/2026: importar planilha na retaguarda (branch `cursor/importar-planilha-retaguarda-d0b9`)

- Defeito: em "Importar planilha de produtos" (`backend/retaguarda_web/app.js`), escolher qualquer arquivo
  estourava `Cannot read properties of undefined (reading 'firstChild')`. `Element.append()` devolve
  `undefined`; a prévia encadeava `.firstChild` / `.lastChild` em cima disso e a tabela (e o botão Enviar)
  não apareciam. A mesma cadeia existia na prévia do "Cadastro com IA".
- Leitura: CSV com `;` ou `,`, decimal com vírgula ou ponto, e `.xlsx`. Título "Venda" vale como preço.
  Coluna Código com 8 a 14 dígitos, sem coluna de barras, vira o EAN (`promover_codigo_de_barras`).
  Código curto continua o código interno do caixa.
- Envio: o comando `produtos.importar` casa pelo código de barras (`casar_barras`) e a quantidade substitui
  o estoque. Nome ou código de barras que já existe na loja atualiza o produto; não cria outro.
- Só nuvem + a leitura compartilhada da planilha. O caixa que já está na loja aplica o comando. Testes:
  `tests/test_importacao_produtos.py`, `tests/test_retaguarda.py`.
