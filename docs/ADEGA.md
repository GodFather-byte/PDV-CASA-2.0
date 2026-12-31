# Adega / depósito de bebidas: guia de implantação

Checklist para instalar o WillPDV numa adega, do zero até a primeira venda, e o que dizer ao dono. As regras de cada
recurso (gelada, atacado, cascos, fardos, agrupamento) estão detalhadas em [ESTOQUE.md](ESTOQUE.md), seção
"Operação de adega"; o painel do celular em [PAINEL_DONO.md](PAINEL_DONO.md).

Diagnóstico, melhorias entregues, plano em fases e próxima evolução:
[Adega: plano de melhorias e validação](ADEGA_MELHORIAS.md).

## Antes de ir à loja

- [ ] Instalador gerado e testado (`docs/INSTALAR_E_TESTAR.md`); licença emitida para a chave da loja.
- [ ] Leitor de código de barras USB (modo teclado, com Enter no fim), impressora térmica e gaveta: levar os cabos.
- [ ] Planilha de produtos do dono, se ele tiver. Colunas aceitas (qualquer ordem, nomes parecidos valem):
  `Produto`, `Preço` (natural), `Preço gelada`, `Atacado a partir de`, `Preço atacado`, `Código de barras`, `Grupo`,
  `Quantidade` (estoque), `Estoque mínimo`. O modelo sai em Cadastros > Importar produtos > Baixar modelo.
- [ ] Aviso ao dono, por escrito: o sistema emite **cupom NÃO FISCAL**. Não emite NFC-e; a obrigação fiscal da loja é
  responsabilidade dela (contador/SEFAZ).

## Na instalação (ordem sugerida)

1. **Primeiro acesso:** nome da loja e perfil **Adega / depósito de bebidas** (na edição **Will Adega** o perfil
   já vem aplicado e as opções de boate nem aparecem; ver `src/core/edicao.py`). O perfil liga o caixa só de balcão, o
   delivery, a caderneta (fiado), o desconto e o agrupamento de leituras repetidas; cria as categorias BEBIDAS
   (Cervejas, Destilados, Vinhos e espumantes, Refrigerantes, Águas e sucos, Energéticos) e CONVENIÊNCIA (Gelo e carvão,
   Tabacaria, Petiscos, Descartáveis). Tudo ajustável depois em Configurações.
2. **Máquina:** Configurações > Máquinas: marcar leitor óptico, impressora (porta/colunas) e gaveta. Imprimir um teste.
3. **Produtos:** importar a planilha ou cadastrar os principais. Na seção **Adega** do cadastro:
   - *Preço gelada* (0 = não pergunta temperatura). Natural e gelada são o mesmo estoque.
   - *Atacado natural* e *atacado gelada*: quantidade mínima + preço unitário (os dois, ou os dois zero).
   - *Casco*: cadastre antes o produto "CASCO 600ML" (com preço) e vincule-o à bebida retornável.
   - *Fardo / caixa*: botão no cadastro do produto unitário; o fardo nasce com preço e código de barras próprios e baixa
     as unidades. Compra de fardo entra como unidades no estoque.
   - *Combo* (balde, kit churrasco): botão **Criar combo** em Cadastros > Produtos: nome, preço, código de barras e os
     produtos com as quantidades. A tela mostra quanto sairiam separados e a economia. O combo tem preço fixo: os itens
     dentro dele não ganham atacado nem promoção e não contam para o atacado dos avulsos. Vender 1 baixa cada item.
   - O que não tiver cadastro aparece no caixa como "Cadastrar o produto agora?" no primeiro bipe (nome, preço, categoria,
     estoque e preço gelada opcionais). Operador sem permissão pede senha de supervisor.
4. **Operadores:** além do ADM, um usuário por atendente (Cadastros > Operadores), com o nível certo (quem pode cancelar,
   dar desconto, cadastrar produto). Trocar a senha do ADM.
5. **Formas de pagamento:** conferir Dinheiro, Pix, débito, crédito (taxa do crédito, se cobrar) e deixar ativas só as
   usadas.
6. **Estoque inicial:** Estoque > Lançamento > Estoque inicial (ou a coluna Quantidade da planilha). Contar as latas no
   unitário; fardos fechados contam em unidades.
7. **Backup:** Utilitários > Backup: pasta no pendrive/Drive e senha. Fazer um backup e uma restauração de teste.
8. **Nuvem, licença e painel do dono (sem terminal):** na central do fornecedor (`/central/`), cadastre a loja com o
   programa **Will Adega** e registre a validade ou o plano. Copie o **código de instalação** (começa com `WILL1-`).
   No caixa, na tela de entrada, clique em **Ativar licença ou instalar loja** e cole o código: a nuvem, o envio do
   painel do dono e a licença ficam configurados. Para o celular do dono, use **Gerar senha do painel do dono** no
   detalhe da loja na central e passe o endereço `/painel/`, a loja e a senha. Sem nuvem, use o código de licença do
   Will Licenças no mesmo botão; nada no caixa depende da nuvem.

## Treinamento do operador (10 minutos)

### Logotipo da adega

Em **Configurações > Identificação e contatos**:

1. Clique em **Selecionar** e escolha PNG, JPG/JPEG ou BMP (compatibilidade com logos antigos).
2. Confira o preview e clique em **Salvar esta aba**.
3. Para voltar à identidade textual, use **Remover / padrão** e salve. Antes de salvar,
   **Descartar alterações desta aba** recupera a configuração salva.
4. Reabra o caixa para atualizar o cabeçalho. O nome da loja continua visível.
5. Para o cupom, ative **Configurações > Máquinas > Imprimir o logotipo da loja no cupom**,
   com o modo de impressão **Impressora térmica (ESC/POS)**.

Limites: **5 MiB por arquivo (5.242.880 bytes)** e **16 milhões de pixels**. Imagens inválidas
ou corrompidas são recusadas sem substituir o logo anterior. É necessário instalar as dependências
de `requirements.txt` (Pillow); o instalador gerado com elas inclui esse suporte.

O PDV aplica a orientação da foto, reduz para até **384 × 192 pixels**, sem ampliar nem
distorcer, e compõe transparências sobre branco. Uma cópia BMP normalizada fica na pasta
`identidade/` ao lado do banco (no executável, normalmente `%LOCALAPPDATA%\WILL-ADEGA` no Will Adega e `%LOCALAPPDATA%\WILL-PDV` no WillPDV).
Pode mover ou excluir o original depois de salvar. A referência usa o campo existente da loja,
sem migração. Versões anteriores das cópias ficam preservadas; remover o logo desativa a referência,
não apaga originais ou cópias de segurança.

O logo aparece no **preview**, no **cabeçalho do caixa** e nos documentos do cliente
**cupom, pré-conta e entrega** via ESC/POS. Não é aplicado aos relatórios nem aos documentos
internos. Modos **tela**, **arquivo de texto** e **impressora padrão do Windows** continuam
textuais. Na térmica, a imagem sai em preto e branco; o equipamento precisa aceitar raster
ESC/POS (`GS v 0`). Se não aceitar, desligue a opção de logo dessa máquina. Não há detecção
automática desse suporte. Arquivo perdido/corrompido mantém o nome da loja e não impede a venda
ou a impressão textual; falhas no carregamento térmico são registradas no log.

**Transferência/backup:** o backup atual guarda o banco, não os arquivos de imagem externos.
Ao trocar de computador, selecione novamente o logo (ou preserve a pasta e seu caminho).
Logos BMP legados continuam funcionando; para obter a cópia controlada, remova e salve a
referência antiga, depois selecione e salve novamente o arquivo original.

**Validação manual rápida**

- [ ] Selecionar PNG transparente e JPEG, conferir preview e proporção e salvar.
- [ ] Mover o original, reabrir Configurações/caixa e conferir que o logo permanece.
- [ ] Recusar arquivo corrompido ou maior que 5 MiB sem perder o logo anterior.
- [ ] Remover, descartar a remoção e depois remover/salvar; conferir o fallback no caixa.
- [ ] Imprimir cupom em térmica compatível, ligar/desligar a opção de imagem e conferir o texto.

Reposição pelo giro: ver "Depois da instalação" abaixo.

### Foto dos produtos

Em **Cadastros > Produtos**, abra o produto e vá à aba **Foto**:

- **Escolher arquivo…**: JPG, PNG, BMP ou WEBP de até 8 MB (foto do celular, do site do fornecedor etc.).
- **Buscar pelo código de barras**: procura a foto na base pública Open Food Facts usando o campo *Código de barras*.
  Precisa de internet no computador do caixa (sites `world.openfoodfacts.org` e `images.openfoodfacts.org`). Nem todo
  produto brasileiro tem foto lá; quando não acha, use um arquivo. A foto é de voluntários (licença CC BY-SA):
  **confira se é o produto certo** antes de salvar.
- **Remover foto**. Nada muda até clicar em **Salvar**.

**Muitos produtos de uma vez:** em Cadastros > Produtos, botão **Buscar fotos**. Ele procura pelo código de barras
todos os produtos à venda sem foto, mostra cada foto encontrada com uma marcação e só grava as que ficarem marcadas
ao clicar em **Salvar aprovadas**. Desmarque as que não forem do produto certo. Dá para parar no meio.

A foto é reduzida (até 480 px, JPEG) e guardada **dentro do banco**: entra no backup e acompanha a troca de computador.
No caixa, ela aparece na coluna do pagamento quando o produto é lançado (para o operador conferir o que bipou) e some
quando a venda termina; produto sem foto deixa o espaço livre. No **cardápio online**, a foto da internet vai pelo
endereço dela e a de arquivo vai como miniatura (até cerca de 1,5 MB de miniaturas por envio; o que passar usa a figura
da categoria). A nuvem precisa estar atualizada para aceitar as miniaturas.

### Operação no balcão

| O que | Como |
|---|---|
| Vender | Bipar. `6*` antes do bipe (ou `6*código`) lança 6 de uma vez. Bipes repetidos somam na mesma linha. |
| Natural ou gelada | Aparece a pergunta só em produto com preço gelada: N / G ou clique. |
| Atacado | Automático ao atingir o mínimo do produto (por temperatura). A linha mostra `[Atacado]` e o total da economia. |
| Casco | Produto retornável pergunta quantos cascos cobrar: 0 quando trouxe tudo. O casco entra como linha separada. Em venda com cliente (fiado ou entrega), pergunta também quantas garrafas ele levou **sem trazer o casco**: ao fechar a venda, isso fica anotado no nome dele como empréstimo (Lançamentos > Retornáveis; botão **Quem deve cascos**). Cancelar o cupom desfaz a anotação. |
| Escolher o produto | Código, nome ou item da lista, com Enter ou com o mouse: o cursor vai para a **quantidade** (já em 1) e o Enter seguinte (ou **Lançar**) lança. `6*código` lança direto. Com o modo leitor (F3) ligado, só o código de barras lido entra direto, uma unidade por leitura. Passou o próximo produto no leitor com o cursor na quantidade? O caixa lança o que esperava e segue com o que foi lido. |
| Mudou a quantidade | Selecione a linha e **Ctrl+Q** (ou Operações > Alterar quantidade do item). Aumentar soma na mesma linha e recalcula o atacado; diminuir pede a mesma autorização e o motivo do cancelamento. Produto com casco só diminui por aqui; para aumentar, bipe de novo (ele pergunta os cascos). |
| Receber e fechar | Enter com o código vazio (ou F12): o cursor vai ao valor, já preenchido em Dinheiro. Enter recebe e fecha a venda. Recebeu mais? Digite o valor antes do Enter (o troco aparece). Outra forma: D débito, C crédito, P Pix ou as setas, e Enter. Pagou só uma parte: o valor que falta volta ao campo. Cupom imprime se estiver ligado. Desliga em Configurações > Caixa > Recebimento direto. |
| Forma que começa marcada | Quem recebe no Enter sem escolher lança tudo na forma que já está marcada. De fábrica é Dinheiro: cartão e Pix recebidos assim viram dinheiro no sistema e o fechamento acusa falta. Em Configurações > Caixa > **Forma de pagamento que começa marcada a cada venda** dá para trocar: *A primeira da lista* (a ordem é o campo Ordem em Cadastros > Tipos de Pagamento; ponha o débito com 1 e o dinheiro com o maior número) ou *Nenhuma* (o operador escolhe a forma em toda venda, pela letra ou pelas setas; sem escolher, o Enter não recebe). |
| Fiado | F5 escolhe o cliente (limite por cliente); recebimento na mesma tela sem itens. |
| Entrega | F6: cliente, taxa por bairro, troco para; F8 imprime o pedido. |
| Produto novo no bipe | "Sim" > nome, preço, categoria (estoque e preço gelada opcionais) > Gravar. Já lança. |
| Turno | Abrir com o fundo de troco; sangria (F7) quando a gaveta encher; fechar conferindo o esperado. |
| Mesas (cliente que consome e paga na saída) | A adega nasce só no balcão, e sem as mesas as opções delas nem aparecem. Para abrir conta em mesa, ligue em Configurações > Parâmetros e módulos > **Mesas e comandas no caixa**, salve, abra as Configurações de novo e diga quantas mesas há (**Número de mesas**); reabra o caixa. No caixa, digite `M5` para abrir ou voltar à mesa 5, lance os produtos e receba quando o cliente for embora. Para quem leva e paga outro dia, o certo continua sendo a **caderneta** (fiado), que guarda a dívida no nome do cliente. |
| Lanches e porções (adega com cozinha) | O pedido do lanche sai na impressora da cozinha depois de pago e o fechamento separa cozinha e adega. Passo a passo em [ADEGA_COM_COZINHA.md](ADEGA_COM_COZINHA.md). |
| Fechamento por horário | Para a loja que troca de caixa em hora marcada (por exemplo às 08:00 e às 20:00). Em Configurações > Caixa > **Horários de fechamento do caixa**, escreva os horários (`08:00, 20:00`). Quando o horário passa, o cabeçalho do caixa mostra **TROCAR O TURNO** e cada venda fechada lembra o operador. Passada a tolerância (30 minutos, ajustável), o caixa não começa venda nova até a troca de turno: a venda que já está no caixa termina e recebe normalmente, e ao bipar o próximo produto a tela oferece a troca na hora. Quem abre o turno até duas horas antes do horário já está no período seguinte. Para só avisar, sem travar, desligue **Travar a venda nova quando a tolerância do fechamento por horário passar**. Os horários valem de quando foram ligados para a frente. Para o dia dos relatórios bater com os turnos, ponha em **O dia do painel e dos relatórios de vendas vira às** a hora do fechamento da manhã (8, para 08:00 e 20:00): o dia passa a ir das 08:00 de um dia às 08:00 do outro, a soma dos dois turnos. |
| Fechamento automático | Nas adegas **EA-SUPERACOES** e **EA-SUPERACOES2** o caixa fecha sozinho às **08:00** e às **20:00** (relógio de Brasília, America/Sao_Paulo: deixe o Windows nesse fuso). O cabeçalho fica **CONTAR A GAVETA**. Venda nova não entra. Se já tem cliente no balcão, essa venda termina e recebe; aí a tela pede **só o dinheiro contado**, sem mostrar o valor do sistema. Se a gaveta não bater, o operador escreve o motivo (sobra ou falta), como num fechamento normal. O valor contado, o esperado e a diferença vão para a folha, para os relatórios e para o painel, no horário do corte — se o computador estava desligado na hora, ao ligar o turno fecha nesse horário (08:00 ou 20:00), não na hora em que contaram, e a venda seguinte fica no turno novo. O próximo turno **não abre sozinho**: quem entra abre o caixa e informa o fundo de troco (o dinheiro contado não vira fundo; o movimento pode ser recolhido). Outras lojas não mudam. Para ligar ou desligar: Configurações > Caixa > **Fechar o caixa sozinho nos horários acima** (a retaguarda na nuvem também altera). Horários em branco, com essa opção ligada, valem 08:00 e 20:00. A opção vale do momento em que foi ligada para a frente. |
| Folha do fechamento | Sai na impressora ao fechar o turno. Perdeu a folha ou a impressora falhou: Operações > **Reimprimir fechamento de turno**, escolha o turno (os 15 últimos) e sai a 2ª via com os mesmos números. Com o painel do dono ligado, a folha também vai para a nuvem: fica guardada no painel (aba Relatórios > Fechamentos guardados) e, com o aviso ligado, chega por e-mail na hora, com as vendas do turno e o PDF. |
| Vendas de um turno em PDF | Com o painel do dono ligado: aba Relatórios > **Vendas de um horário em PDF**. Escolha o horário (por exemplo das 20:00 às 08:00, a noite) e o e-mail: quando o horário fecha, chega um PDF com as vendas daquele intervalo (formas de pagamento, hora a hora, operadores, produtos, venda por venda, cancelamentos, descontos e o caixa). Loja que troca de caixa duas vezes por dia marca **Mandar também o outro período do dia** e recebe um PDF a cada troca (das 08:00 às 20:00 e das 20:00 às 08:00), com o aviso de quando o caixa não foi fechado na troca. A hora de cada venda é a do relógio do computador do caixa: mantenha o relógio do Windows certo. |

## Depois da instalação

- **Reposição pelo giro** (Estoque > Reposição pelo giro): escolha o caixa, o período de vendas (7, 14 ou 30 dias),
  o prazo de entrega do fornecedor e quantos dias o estoque deve durar depois da entrega. A conta aparece em cada
  produto: `média/dia × (prazo + cobertura) − tem − a caminho → comprar`. Desconta pedidos não entregues dos últimos
  30 dias (pedido esquecido mais velho que isso não segura a compra), arredonda para unidade inteira quando o produto não
  aceita fração e mostra quantos fardos dá, quando o produto tem fardo cadastrado. Sem venda no período, o produto
  abaixo do mínimo usa o dobro do mínimo, com aviso. A escolha fica lembrada. O pedido só nasce se a pessoa confirmar e
  escolher o fornecedor; o saldo só muda na entrega. Use 7 dias para captar fim de semana forte e 30 para um giro
  mais estável; feriado, promoção e período em que faltou o produto não entram na conta.
  **Por fornecedor:** cadastre o prazo de entrega em Cadastros > Fornecedores. Na reposição, escolha o fornecedor: a
  lista fica só com os produtos cuja última compra foi dele, o prazo já vem preenchido e o pedido sai para ele.

- Em **Estoque > Visão: Adega**, confira a cobertura estimada em dias e use **Lista de compras** ou
  **Gerar pedido do que falta**, escolhendo Geral/Adega. O recorte Adega combina a classificação com os
  filtros do painel; revise os itens antes da compra. A cobertura usa vendas líquidas dos últimos 30 dias
  e não prevê sazonalidade ou prazo do fornecedor. Sem histórico útil, informa a indisponibilidade.
- Para garantir a inclusão de um produto sem sinais de bebida, associe-o a um subgrupo do grupo **Adega**.
  O reconhecimento automático por configuração, famílias e prefixos do nome é indicativo; confira também Geral.
- Novas vendas registram a regra de preço aplicada por item. Alterar o cadastro depois não muda a explicação
  histórica. Vendas antigas sem retrato são identificadas como legadas, sem inventar faixa ou promoção.
- Conferir no fim do primeiro dia: fechamento do turno bate com a gaveta; estoque dos 5 produtos que mais saem; cupom
  legível; gaveta abre.
- **Promoção da gelada:** na aba Promoções do produto, cada janela (período, dias da semana, horário) tem também o
  campo "Preço gelada". Vale nas mesmas datas/horários da promoção natural; 0 deixa a gelada no preço normal. O
  atacado da gelada continua valendo quando for menor que a promoção.
- Pendências conhecidas (não impedem a operação): sem NFC-e (cupom não fiscal).


## Bandeira 2 (preço da noite)

O dono liga e desliga a **bandeira 2** quando quiser, pelo painel (Retaguarda > Configurações > Caixa > "Bandeira 2
ligada") ou no caixa (Configurações > Caixa, com o nível de acesso de Configurações). O caixa recebe na rodada seguinte
da sincronização (até 1 minuto) e mostra o aviso **BANDEIRA 2** no alto.

- **Acréscimo padrão (%)**: vale para todo produto que entra na bandeira 2 e não tem preço próprio.
- No cadastro do produto, aba **Bandeira 2**: "Entra na bandeira 2" (marcado por padrão; desmarque cigarro, gelo...),
  "Preço na bandeira 2" e "Preço gelada na bandeira 2" (0 = usa o acréscimo padrão).
- Com ela ligada, o produto que muda de preço não tem promoção nem atacado. Itens já lançados não mudam.
- O cardápio digital e o pedido online passam a cobrar o mesmo preço da noite.
- A retaguarda precisa estar ligada no caixa da loja (Configurações > Nuvem).

## A cara da loja no caixa (logo e cor)

Vale em todas as edições. A logo cadastrada ocupa a tela de entrada, aparece no alto do menu e do caixa e fica bem clara no
fundo da venda, sem receber clique nem cobrir os números. Os botões, o total e o campo em uso ficam na cor dela.

- **Trocar a logo:** no caixa, em Configurações > Dados da loja > Logotipo; de longe, na retaguarda, em Configurações >
  Aparência > Logo da loja (o dono pelo celular ou o fornecedor pela central). O caixa troca em instantes, sem fechar nada.
  PNG com fundo transparente fica melhor; com fundo branco, a logo vai sobre uma placa branca.
- **Escolher outra cor:** Configurações > Aparência > Cor do caixa. A tela mostra o resultado antes de salvar. **A cor da logo
  da loja** é o padrão (verde enquanto não há logo) e **Como era antes** volta às cores antigas.
- **Fundo escuro ou claro** e **Logotipo no fundo do caixa** ficam no mesmo lugar.

A cor vem de uma receita só (`src/core/cores_da_casa.py`), testada em todo o círculo de cores para a letra continuar legível. O
verde continua sendo "certo", o vermelho "cancelar" e o rosa a comissão, em qualquer cor de loja. Isto não é a marca exclusiva:
nome do programa, ícone, atalho e aplicativo continuam os da edição.

## Tela do cliente (segundo monitor ou TV)

Um monitor ou uma TV ligada no computador do caixa, virada para quem compra. Vale em todas as edições e nasce desligada.

- **Vendendo:** itens, total e quanto o cliente economizou com promoção, atacado ou desconto. Recebendo: o que já foi pago, o que
  falta e o troco. No Pix integrado, o QR grande.
- **Caixa parado:** a logo da loja, as promoções que valem naquela hora e os mais vendidos, com o preço do momento. Cabem uma
  frase e um QR para o Instagram, a avaliação no Google ou o WhatsApp.
- **Mesa e comanda:** só o total, e só na hora de receber. Chamar a comanda para lançar um item não mostra a conta de ninguém
  para a fila. Fiado, entrega e conta de garota nunca aparecem.

**Para ligar:** encaixe o monitor ou a TV no computador (HDMI), aperte **Windows + P** e escolha **Estender**; depois, em
Configurações > Tela do cliente, marque **Mostrar a venda no segundo monitor**. A tela mostra uma amostra e avisa se achou o
monitor. Se a TV corta as bordas da imagem, troque o formato da imagem dela para "tela cheia sem corte" (Just Scan, 1:1).

- O caixa precisa ficar no monitor **principal** do Windows: a tela do cliente nunca abre nele. Sem o cabo ela some, e o caixa
  continua igual.
- Cigarro, narguilé e tabacaria não entram na vitrine: a propaganda deles é proibida (Lei 9.294/1996, art. 3º). Na venda, eles
  aparecem como qualquer item.
- Para tirar um produto da lista dos mais vendidos, esconda o botão dele no caixa: ele sai dos dois lugares.
- Na boate e no hotel, o automático passa só as promoções; quem quiser os mais vendidos escolhe em "O que passa na tela".

## Produto novo no leitor

Quando o leitor passa um código que a loja não tem, o caixa abre **uma tela só** de "Produto novo" com nome (já
preenchido quando achado na internet), categoria, preço de venda, preço gelada, **preço de custo** e quantidade em
estoque. O Enter passa de um campo a outro. O custo só aparece para gerente e dono, como no cadastro completo. Se o
custo ficar igual ou maior que o preço de venda, o caixa avisa uma vez antes de cadastrar.
