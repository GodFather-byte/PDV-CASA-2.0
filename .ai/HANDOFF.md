# Handoff: 1.15.0 publicada (piloto) e 1.16.0 pronta e parada

**1.15.0** está na nuvem e, nos caixas, só na CASA-VERDE (piloto). O dono decide quando liberar para as outras.

**1.16.0, maquininha Mercado Pago Point** (PR 304, branch `maquininha-dois-caminhos`, guia `docs/MAQUININHA.md`): o caixa manda o valor, a
Point aprova e o pagamento entra; só lançar no sistema continua na mesma tela. Substitui o PR 291, de outra conversa, e traz as travas e a
prova virtual dele. **Parada por decisão do dono (31/12 16:32): falta criar as contas do Mercado Pago dos clientes. Não juntar nem publicar
até ele pedir.** Ao retomar: trazer a main e tirar das novidades da 1.16.0 o que já tiver saído na 1.15.x. Falta a prova
com cartão e maquininha de verdade na Casa Verde (Access Token colado pelo dono). A busca de cobrança por referência só é garantida pela
documentação para vendas de internet: o workflow **Maquininha virtual** diz se ela acha a da Point; se não achar, quem responde é o operador.
A tabela `point_cobrancas` entrou sem subir `VERSAO_ESQUEMA`: a 1.15.0 abre o banco usado pela 1.16.0 (provado), então dá para voltar.

## Versão 1.15.0

Pedido do dono em 31/12 11:55, tudo num pacote só: caixas separados no balcão e juntos no painel, custo separado do lucro,
cadastro de produto melhor, configurações organizadas, atualização automática com as novidades de cada versão, visual
próprio da E&A Superações, aplicativo Android do painel e da central, nuvem reforçada e coisas novas nas duas páginas.

## O que entrou

- **Nuvem reforçada** (#298): até 7 conexões, nenhuma presa enquanto a IA ou o e-mail respondem, índices nas vendas, 503 com
  recado em vez de travar e o vigia do GitHub (`vigia-nuvem.yml`) a cada 30 min.
- **Custo x lucro** (`backend/separacao.py`; no caixa, relatório Separação do dinheiro): mercadoria, taxa, comissão, despesa e lucro.
  Fecha em centavos. Venda sem custo vai para "a conferir" e nunca vira lucro.
- **Caixas da mesma rede** (`backend/rede_produtos.py`): cada caixa é uma loja; o painel soma e iguala. Casa por código de barras e
  depois por nome igual; **nunca** pelo código curto. `lojas.unidade` junta os caixas do mesmo endereço.
- **Marca exclusiva** (`backend/marcas.py`, `src/core/marca.py`): `lojas.marca` já ligada nas três da E&A (`ea` e `ea2`). O painel já
  está com a cara deles; o caixa recebe o pacote pela nuvem quando roda a 1.15.
- **Aplicativos Android** (`apps/android/LEIA.md`): publicados em `willpdv.com.br/baixar/android/painel|central|ea`. Abrem no
  emulador do GitHub; falta a prova num celular de verdade.
- **Cadastro de produtos** (`controllers/cadastro_agil.py`): em série pelo leitor, lista do que falta e a base de códigos das lojas
  (`backend/base_produtos.py`), que nunca devolve preço, custo nem de quem veio.
- **Consultar preço** no F1 do caixa (`ui_qt/consulta_preco.py`).
- **Configurações por assunto** (`core/assuntos_config.py`): opção nova precisa entrar num assunto, senão o teste falha.
- **Atualização**: com alguém logado, troca depois de 10 min parado, sem venda aberta (`ui_qt/hora_de_atualizar.py`, opção
  `atualizacao_parado_min`); versão pronta entra ao abrir o programa, mesmo com turno aberto. Os textos do que mudou ficam em
  `src/core/novidades.py` e aparecem no caixa, no painel, na central e nas notas do pacote. **Versão nova: escreva lá.**
- **Central**: caixas por versão, aviso no celular de atualização feita, atualização parada e licença vencendo.
- `cryptography` 51 (os 12 alertas do GitHub). O do Pillow não tem correção publicada e a função afetada não é usada aqui.

## Para liberar

1. Conferir a CASA-VERDE na 1.15.0 e liberar para todas. A marca da E&A entra nos caixas deles nessa hora.
2. A primeira ida da 1.14.72 para a 1.15.0 ainda usa a regra antiga (tela de entrada por 2 min, turno fechado ou o botão da central);
   a troca com o caixa parado só vale da 1.15 para a frente.

## Já na main, vai na próxima versão dos caixas

- O servidor do caixa principal para na hora no Windows (#303).
- Comanda com tentativa de Pix ou pedido do totem volta a poder ser juntada a outra, e a limpeza de movimento volta a rodar em loja com
  Pix, totem, quartos, drinks das garotas ou NFC-e (a venda com nota fica guardada). Tabela nova presa à venda ou ao turno:
  `tests/test_venda_com_cobranca.py` cobra o tratamento.
- Recolher pela central uma versão que subiu o banco não faz mais o caixa voltar para uma que não o abre. **A 1.15.0 ainda não tem esta
  trava**: caixa que for da 1.14.63 ou antes direto para ela (banco 64 para 65) não pode ser mandado voltar.

## Regras que continuam valendo

- **Não trocar o arquivo `PDV_LICENCA_CHAVE` do servidor**: licenças, backups da nuvem e avisos do celular dependem dele.
- **Não trocar `PDV_ATUALIZACAO_CHAVE`**: assina as atualizações e também gera a chave dos aplicativos Android.
- Backup antigo (`cifrado = 1`) só abre com o código de instalação da época.
- `edicao.ocultas_na_loja` decide quais configurações cada loja vê: caixa, espelho e nuvem usam a mesma regra.
- Leitura X e Redução Z sempre pedem supervisor ou ADM; parcial de longe só pelo login do dono ou da central.
- Caixa 2 em rede não vende sem o principal: só deixa de congelar. O dono não quer mais ligar caixas novos em rede.
- Quem gravar `PedidoOnline` por outro caminho precisa chamar `sem_pedidos.chegou`.

## Continua pendente com o dono

- Homologar no tablet/iPhone, na rede da loja e na impressora USB de verdade.
- Tela da cozinha na nuvem (página instalável, com som), no lugar da impressora; o caixa precisa avisar na hora.
- QR único (sem mesa; cliente informa o nome) e pedido pago indo direto para a cozinha: o totem local cobre o salão; o QR
  da nuvem segue pendente.
- Jukebox: PR 18 em rascunho, esperando o teste dele na adega.
- Planilha de produtos: juntar duplicados sozinho, planilha de foto e de campos fiscais, e histórico de preço além dos 90
  dias da fila.
- IA: colar `GEMINI_API_KEY` no Render e decidir a IA padrão das lojas (Gemini grátis ou Claude).
- EA-SUPERACOES2: o caixa principal não fala com a nuvem desde 27/12 01:00 e o backup dele (26/12) é do formato antigo. Se
  o computador morreu, só o código de instalação de 10/11 abre esse backup: não gerar kit novo antes.
- Backups antigos da Casa Verde (30/11, 4 MB) e da Resenha 011 (até 17/12): abrem só com os códigos de instalação
  anteriores aos kits de 20/12 e 23/12, se ele ainda os tiver.
- Aviso no celular: ninguém ligou ainda; a primeira notificação de verdade é a prova.
- Play Store: só ele abre a conta (US$ 25, documento). Conta pessoal nova pede 12 testadores por 14 dias.
