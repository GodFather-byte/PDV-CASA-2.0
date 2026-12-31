# Handoff: versão 1.14.70, parcial X tirada de longe e caixa ao vivo

Pedido do dono em 31/12: tirar a parcial pela retaguarda, mais poder na central, economizar banco e caixa sem travar.

- **Parcial** (`backend/caixa_ao_vivo.py`): comando `caixa.parcial` da retaguarda. Não altera nada na loja; a folha é a
  Leitura X (`RetaguardaController.parcial`), montada na hora de contar o resultado (`sync/retaguarda._resultado`), sem
  tabela nova no caixa. Vale 15 min na fila. Texto em `retaguarda_comandos.resultado`, `deferred`. Caixa antigo não manda
  `aceita_parcial` no retrato e a nuvem recusa com aviso. Vale para dono e fornecedor; fica em Alterações enviadas e, do
  fornecedor, também na auditoria da central.
- **Central**: a lista de lojas mostra quem abriu o caixa e as comandas, sem valores (regra antiga de `saude_das_lojas`);
  os valores ficam na retaguarda da loja. Recado pode ser de uma loja só (`fornecedor_recados.loja`).
- **Banco**: a cópia diária deixou de baixar `backups_nuvem` (só domingo e à mão). `GET /v1/pedidos-online` vazio fica 60 s
  na memória; pedido novo limpa na hora. Quem gravar `PedidoOnline` por outro caminho precisa chamar `sem_pedidos.chegou`.
- **Trava da parcial** (pedido das 04:45): no caixa, Leitura X e Redução Z sempre pedem supervisor ou ADM (`rel_caixa`), sem
  opção que desligue. De longe quem protege é o login: dono da loja ou central.
- **Caixa**: motivo de cancelamento com 1 tecla (`MotivoRapido`); "Instalar com o caixa livre" baixa fora da linha da tela.

Testes: `tests.test_caixa_ao_vivo`, `tests.test_qt_motivo_rapido`. Não visto numa loja de verdade: o tempo de resposta do
caixa ao pedido (a pergunta à nuvem é a cada 5 s com a retaguarda ligada).

Sugerido e ainda sem resposta: botões dos mais vendidos, venda em espera, edição própria da EA Superações.

---

# Handoff: versão 1.14.69, senha para pagar a garota separada da sangria

Pedido do dono em 31/12 (Casa Verde pedia senha com a opção desligada). Pagar a garota obedecia a `exigir_senha_sangria`;
agora tem a própria, `exigir_senha_pagar_comissao`, que nasce com o valor que a da sangria tinha (`sementes.aplicar`). O
pedido de senha diz qual opção o causou (`caixa._autorizar`). Continuam sempre pedindo, sem opção: cadastrar produto pelo
leitor, reimprimir fechamento e devolução. Testes: `tests.test_qt_comissao`.

---

# Handoff: versão 1.14.68, entrar como ADM sem fechar o sistema

Pedido do dono em 31/12. O modo ADM já existia no caixa, mas no Windows o caixa (janela filha, em tela cheia) ficava por
cima do menu e o programa parecia travado. Agora o caixa é escondido enquanto o ADM mexe (`app.entrar_modo_adm`) e volta
como estava. "Entrar como ADM" (Ctrl+Shift+A) existe também no menu, com ou sem caixa aberto (`app.pedir_adm`), e o X do
menu no modo ADM volta ao operador. Testes: `tests.test_qt_modo_adm`. A cobertura da janela no Windows foi deduzida do
código e do comportamento conhecido de janela filha, não vista numa máquina.

---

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

---

# Handoff: versão 1.14.67, na adega a quantidade vem antes de lançar

Pedido do dono em 30/12: escolher o produto (Enter ou mouse) leva à quantidade e só depois lança. Em `src/ui_qt/caixa.py`,
só na adega (`_caixa_de_adega`): item da lista da busca, botão Lançar e, com o modo leitor ligado, nome e código curto.
Direto continuam `6*código` e o código de barras lido no F3. O segundo Enter usa o produto escolhido (`_escolha_valendo`),
sem buscar o texto de novo. Código de barras lido no campo da quantidade não vira quantidade (`_enter_quantidade`, todas
as edições). Testes: `tests.test_qt_busca_produto`.

---

# Handoff: versão 1.14.66, caixa reinstalado não vira outro caixa e o backup da nuvem volta no computador novo

Pedido do dono em 30/12: caixa reinstalado aparecia na central como outro caixa (EA Superações 2 com 20, Casa Verde
com 3, Resenha 011 com 2), o backup da nuvem não abria depois de reinstalar, e as adegas mostravam configuração de
boate. As três causas estavam no código; os números abaixo são do banco da nuvem em 30/12.

## 1. Um caixa por computador (`src/sync/painel_envio.py`, `backend/painel.py`)

- **Defeito**: com dois caixas em rede, o adicional gravava o id e o nome do computador dele no banco do principal.
  A cada envio um apagava o do outro e nascia uma identidade nova (reproduzido: 8 identidades em 4 rodadas). Na EA
  Superações 2 isso encheu o limite de 20 caixas. Agora o adicional usa a identidade da ligação dele e não grava nada
  no banco do principal (`_id_do_adicional`).
- **Reinstalação**: toda instalação ou banco recuperado em outro computador nascia com identidade nova e a antiga
  ficava 14 dias na lista. Agora o caixa que estreia manda `estreia` (uma vez, até a nuvem confirmar) com as
  identidades que o banco já teve, e a nuvem tira da lista quem ele substitui (`_assumir_lugar`): as nomeadas e os
  caixas de mesmo número de terminal calados há 30 minutos ou no mesmo computador.
- Tirar por engano não custa nada: o caixa que ainda funciona volta no envio seguinte (o batimento sem confirmação
  refaz o retrato) e, como não está estreando, não tira ninguém.
- No primeiro envio depois de atualizar, todo caixa estreia: é assim que os fantasmas das lojas somem sozinhos.

## 2. Backup da nuvem que abre depois de reinstalar (`backend/backup_nuvem.py`, `src/sync/backup_nuvem.py`)

- **Defeito**: a chave do backup era o token da loja, e o kit de implantação (usado para reinstalar) troca o token.
  A auditoria mostra kit novo na Casa Verde em 20/12 e na Resenha 011 em 23/12, nas trocas de computador: os
  backups anteriores deixaram de abrir. E baixar pela central entregava o arquivo cifrado com nome de `.db.gz`.
- **Agora**: a chave é da loja e fica na nuvem (`chave_da_loja`: HMAC da chave privada da licença com a
  identificação da loja; não está no banco e não muda com o token). O caixa pede em `GET /v1/backup/chave` antes de
  cifrar e antes de abrir; a nuvem marca `cifrado = 2`. Servidor sem a chave da licença responde 409 e o caixa
  segue no token, como antes. Tropeço do servidor (5xx) não vira backup no token: o envio fica para a rodada seguinte.
- **Backups antigos** (`cifrado = 1`): só abrem com o token da época. A tela de recuperação e a oferta da entrada
  pedem o código de instalação antigo (`CodigoAntigoNecessario`). A central marca "formato antigo" na lista e avisa
  antes de gerar kit ou código novo quando o backup mais recente ainda é assim.
- Caixa atualizado reenvia na hora um backup no formato novo (`CHAVE_MODO` vazio).
- **Oferta na instalação** (`login.oferecer_backup_da_loja`): colou o código num caixa sem vendas e a loja tem
  backup, o programa oferece recuperar ali mesmo. `recomendado` pula o backup quase vazio que o próprio caixa novo
  pode ter mandado.
- A nuvem não deixa um backup apagar o do mesmo dia que tinha o dobro do tamanho (`podar`): era o que acontecia
  quando o caixa novo, vazio, subia o backup dele no dia da troca.
- Recuperar mantém a identidade desta instalação e anota a que veio no backup para a nuvem tirar da lista.

**Não trocar o arquivo `PDV_LICENCA_CHAVE` do servidor**: além das licenças, os backups dependem dele.

## 3. Adega sem configuração de boate (`src/core/edicao.py`)

- **Defeito**: o espelho que o caixa manda para a retaguarda da nuvem levava todas as configurações, sem olhar a
  edição. Na retaguarda de uma adega apareciam 42 opções de casa noturna e hotel (garotas, portaria, quartos, shows,
  consumação mínima). No caixa sobravam o código do consumo da garota, a ficha de dinheiro, o porteiro no menu (com
  mesas) e, com as mesas desligadas, uma aba só com opções de mesa.
- **Agora** uma regra só, `edicao.ocultas_na_loja(edição, usa_mesas)`: vale na tela do caixa, no espelho
  (`_config_publica`, que também decide o que o caixa aceita) e na nuvem (`retaguarda.config_da_edicao`, que cobre o
  caixa ainda não atualizado; a página e o copiloto leem por ela). Opção de mesa só aparece com as mesas ligadas.
- Bandeira 2 fica na adega: é recurso dela (docs/ADEGA.md).
- No Will Adega o porteiro saiu do menu e `porteiro_ativo` é fixo em "N" (nenhuma adega usava; só a Casa Verde).

## Feito direto no banco da nuvem em 30/12

Apagados os retratos de caixas que não existem mais: 19 da EA-SUPERACOES2, 2 da CASA-VERDE e 1 da RESENHA011
(as vendas dessas lojas continuam todas lá; o retrato é só a última foto de cada caixa).

## Testes

`tests.test_painel_caixas`, `tests.test_rede_caixas` (identidade em rede), `tests.test_backup_nuvem`
(`TesteCaixaReinstalado`, com o caminho inteiro da troca de computador), `tests.test_edicao`, `tests.test_retaguarda`,
`tests.test_codigo_instalacao`.

Não testado em máquina de verdade: a oferta de recuperação num Windows recém-instalado e a troca real de computador
de uma loja. A primeira reinstalação é a prova.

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
