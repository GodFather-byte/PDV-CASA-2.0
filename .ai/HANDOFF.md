# Handoff de 03/12/2026: NFC-e 297 (assinatura difere do calculado) no DeliciOz (branch `nfce-envelope-assinatura`)

- Homologação real: SEFAZ respondeu 107, a nota foi e voltou 297. Causa: o Envelope SOAP declarava `xmlns:soap12`, que
  fica em escopo na NFe e entra na C14N inclusiva; a NFe tirada do envelope não batia com a assinatura. Agora o
  envelope usa o SOAP como xmlns padrão (`cliente.envelope`). Teste em `test_nfce_sefaz` confere a assinatura da NFe
  extraída do corpo enviado. Notas rejeitadas com 297: "Reenviar selecionada" depois de atualizar.

# Handoff de 02/12/2026: NFC-e própria confia na cadeia ICP-Brasil (branch `nfce-cadeia-icp`)

- Primeiro teste real (DeliciOz, homologação): certificado abriu, "Testar SEFAZ" deu SSLError (servidor da SEFAZ-SP
  é ICP-Brasil, fora do certifi). `src/fiscal/sefaz/cadeia_icp.py` traz 184 certificados (raízes v5–v12 e ACs, só os
  que sobem por assinatura até uma raiz; fonte ITI ACcompactado.zip). `cliente.cadeia_confiavel()` junta certifi +
  ICP num .pem na pasta temporária e vai em `verify=`.
- Caminho do .pfx aceita aspas ("Copiar como caminho"); senha do certificado e tokens (`tipo == "segredo"`) ficam
  ocultos na tela de configurações.

# Handoff de 02/12/2026: busca de rascunho com --paginate (branch `corrige-busca-rascunho`)

- Os workflows de instalador procuravam o rascunho em `releases?per_page=100` do willpdv-downloads; com mais de 100
  publicações o rascunho novo ficava fora da 1ª página e a 1.14.39 falhou com "rascunho não encontrado". Agora toda
  busca usa `gh api --paginate`. Nem assim: a lista REST não traz mais os rascunhos (o rascunho existe, visto na página).
  Agora a busca do id também pergunta pelo GraphQL (`releases` com `tagName`). Teste em `tests/test_apps_desktop.py` (TesteBuscaDeRascunhos).

# Handoff de 02/12/2026: Copiloto (IA) na central, retaguarda, painel do dono e caixa (branch `copiloto`)

- Nuvem: `backend/copiloto.py`. Conversa com ferramentas (Claude via API; modelo `COPILOTO_MODELO`, padrão Haiku).
  Consulta: produtos (espelho `cadastro:produtos`), vendas (`painel_vendas`), caixas, contas, alterações recentes; na
  central também `listar_lojas`. Altera só por proposta assinada (HMAC com `PDV_API_TOKEN`): preço/custo/nome/estoque
  mínimo (`cadastro.salvar`), estoque (`estoque.movimento`) e produto novo (`produtos.importar`). Nada grava sem a rota
  `/confirmar`. Fora de propósito: vender, cancelar, turno, sangria, NFC-e, senhas.
- Rotas: caixa `/v1/copiloto*` (token da loja), dono `/v1/painel/copiloto*`, central da loja
  `/v1/fornecedor/lojas/{chave}/copiloto*`, central geral `/v1/fornecedor/copiloto*` (audita "copiloto").
- Cobrança: loja usa a cota de IA da central (`ia_lojas`, precisa estar ativa); fornecedor conta em `CENTRAL`.
- Telas: widget único `backend/copiloto_web/` (servido em `/copiloto/`), montado por `central_web`, `retaguarda_web` e
  `painel_web` (sw `painel-v28`). Caixa: botão "✦ Copiloto" no cabeçalho da Visão geral → `src/ui_qt/copiloto.py`
  (exige o acesso do cadastro de produtos), rede em `src/sync/copiloto.py`.
- Precisa de `ANTHROPIC_API_KEY` no Render. Testes: `tests/test_copiloto.py`.

# Handoff de 02/12/2026: vendas do caderno (branch `vendas-do-caderno`)

- Retaguarda > Loja > "Vendas do caderno": planilha (uma linha por produto: Data, Hora, Venda, Produto/Código,
  Quantidade, Preço/Total, Pagamento) → prévia `POST .../caderno/planilha` (`backend/vendas_caderno.py`, confere com o
  espelho `cadastro:produtos`) → comandos `vendas.caderno` (até 300 vendas / 55 KB cada).
- Caixa: `RetaguardaController._vendas_caderno` (tudo ou nada; produto por código ou nome, preço do cadastro se vazio,
  pagamento por nome; uuid5 do comando: não duplica) → `CaixaController.registrar_venda_caderno`.
- Venda do caderno: `vendas.origem = 'caderno'` (esquema v61), fechada no dia dela, sem turno, sem cupom, sem baixa de
  estoque, sem NFC-e (`fiscal_controller.registrar_novas` pula). Relatórios mostram "Caderno" no lugar do cupom.
- Sem "desfazer" ainda: apagar um lote errado é manual. Testes: `tests/test_vendas_caderno.py`.

# Handoff de 02/12/2026: hero 3D impossível de ignorar (branch `cursor/hero-3d-protagonista-849c`)

- No ar, a landing do #204 servia o Three.js, mas `cena.js` recusava a cena com `prefers-reduced-motion`, `saveData`, `deviceMemory <= 2` ou `hardwareConcurrency <= 2`. No Mac do dono (e no celular, se o sistema pede menos movimento) só aparecia a foto. Quando a cena rodava, era um terminal pequeno, com giro de poucos graus.
- Agora o canvas ocupa o hero inteiro. O terminal tem material físico, chão espelhado, anel e cartões dos planos girando. O mouse inclina a cena; o scroll afasta a tela da base. O celular usa a mesma cena, mais leve. A foto do balcão só entra se não houver WebGL ou a cena falhar. Com movimento reduzido o terminal aparece parado.
- Preços e WhatsApp `5511927382887` não mudaram. Sem merge e sem deploy.
- Reempacotar a cena, com `three@0.170.0` ao lado de `backend/site_web/fonte/cena.mjs`: `esbuild cena.mjs --bundle --format=esm --minify --outfile=../cena-webgl.js`.
