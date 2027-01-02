# Maquininha Mercado Pago (Point) ligada ao caixa

O caixa manda o valor para a maquininha e o pagamento só entra na venda quando ela aprova. Ninguém digita o valor duas vezes e o
cartão recusado não passa por pago. Vale em todas as edições e vem desligada.

**Os dois caminhos ficam sempre à mão.** Ao receber no cartão, o caixa pergunta: mandar para a maquininha ou só lançar no sistema
(maquininha de outra marca, sem internet, já passada). O débito vai como débito e o crédito como crédito; o número de parcelas quem
escolhe é o cliente, na maquininha. O comprovante sai nela, nos modelos com impressora.

## Ligar numa loja

1. No aplicativo do Mercado Pago, entre com a conta da loja e leia o código que aparece ao ligar a maquininha. Diga em qual loja e
   caixa ela fica (o Mercado Pago aceita uma maquininha ligada por caixa dele).
2. Em [Suas integrações](https://www.mercadopago.com.br/developers/panel/app), crie uma aplicação da loja e copie o **Access Token de
   produção**. É o mesmo do Pix integrado: se a loja já usa o Pix no caixa, não precisa de outro.
3. No caixa: Configurações > **Pix no caixa** > Access Token do Mercado Pago > Salvar. Quem cola é o dono; não mande por mensagem.
4. Configurações > **Maquininha de cartão** > **Escolher a maquininha…** > Ligar esta ao caixa > Salvar.
5. Desligue e ligue a maquininha. Sem isso ela não recebe as cobranças.
6. Teste com uma venda pequena no crédito e outra no débito, e devolva pelo menu.

O Pix também pode passar nela (opção no mesmo lugar, modelos Smart). Com o Pix no caixa ligado, vale o QR Code na tela do caixa.

Modelos que o Mercado Pago lista para isso: Point Smart 1, Point Smart 2, Point Pro 2 e Point Pro 3.

## Duas máquinas: uma para o Pix e outra para o cartão

Cada uma pode ser de uma conta do Mercado Pago. O caixa escolhe pela forma de pagamento, e o botão diz qual pegar: **Mandar para a máquina
do Pix** ou **do cartão**. As duas trabalham ao mesmo tempo. Cancelar e devolver falam sempre com a conta em que o dinheiro entrou.

| Campo | O que vai nele |
|---|---|
| Pix no caixa > Access Token do Mercado Pago | o da **conta do Pix** |
| Maquininha de cartão > Access Token da conta do cartão | o da **conta do cartão** (vazio se for a mesma) |

1. Cole os dois Access Tokens nos lugares da tabela e **salve**.
2. **Escolher a máquina do Pix…** e depois **Escolher a maquininha…**. Cada lista só mostra as máquinas da conta dela. Salve.
3. Desligue e ligue as duas máquinas.
4. Teste um Pix, um débito e um crédito pequenos, e devolva os três em **Operações > Maquininha**.

Com a máquina do Pix escolhida, todo Pix do balcão vai para ela, mesmo com o QR Code da tela ligado. A do Pix precisa ser Point Smart 1 ou
2: as Pro não mostram QR Code pelo caixa. Trocar as contas depois não perde cobrança antiga: cada uma guarda de onde é.

## No dia a dia

| Situação | O que fazer |
|---|---|
| Receber no cartão | **Enter** manda. **L** só lança no sistema. **Esc** volta. |
| O cliente está na mesa ou no quarto | Mande, toque em **Levar até o cliente (F)** e siga atendendo. O pagamento entra sozinho na conta certa, que fica no mapa como **Paga: só falta fechar**. |
| Não apareceu na maquininha | Toque em **Atualizar** nela e veja se ela está com internet. |
| Cartão recusado | A tela diz o motivo. **Enter** tenta de novo com uma cobrança nova. |
| Desistiu | **Esc** cancela. Se a maquininha não deixar, cancele nela: a tela explica. |
| Sem internet no caixa | A tela diz que a cobrança não saiu. **L** lança no sistema, ou tente de novo quando voltar. |
| A internet caiu no meio | **Tentar de novo** repete a mesma cobrança. O Mercado Pago não cobra duas vezes. |
| Aprovou e não entrou na venda | O botão **Maquininha: resolver** aparece no caixa. |

**Operações > Maquininha** mostra as últimas cobranças, põe na conta a que ficou solta e devolve no cartão do cliente (sempre o valor
inteiro, até 90 dias, com senha de supervisor). Ao tirar o pagamento da venda ou cancelar a venda, o caixa oferece devolver na hora.

No fechamento do turno, a conferência do cartão separa o que o Mercado Pago confirmou do que foi lançado à mão.

## Por que não cobra duas vezes

1. A cobrança é gravada antes de sair. Mandar de novo usa a mesma chave, e o Mercado Pago não cria outra.
2. A conta que já tem cartão na maquininha não recebe de outro jeito nem é cancelada sem resolver esse antes.
3. O pagamento só entra se o valor e a referência aprovados forem os da cobrança. Resultado final não muda com aviso atrasado.
4. Se a luz cair no meio, ao abrir o caixa ele pergunta ao Mercado Pago o que aconteceu. Se nem ele souber dizer, a cobrança aparece em
   **Maquininha: resolver** para o operador olhar na maquininha ou no aplicativo. Nenhuma some calada.

## Limites de hoje

- Recarga de comanda, recebimento de fiado e acerto da garota continuam lançados à mão.
- A devolução é sempre do valor inteiro. Parte do valor, só no aplicativo do Mercado Pago.
- Na NFC-e o cartão segue como pagamento não integrado (`tpIntegra` 2): a API não devolve o código de autorização que o integrado exige.
  Antes de ligar a nota em produção numa loja com a Point, confirme com o contador.

## Por dentro

- `src/pagamentos/mercadopago_point.py`: a API (orders). Só rede, sem banco.
- `src/controllers/point_controller.py`: regras e a tabela `point_cobrancas`. Dinheiro aprovado que não está em venda nenhuma aparece
  em `sem_venda()` até alguém resolver.
- `src/ui_qt/cobranca_cartao.py`: a janela, a vigia (pergunta a cada 5 s, só quando há cobrança para trás) e a lista.
- O caixa pergunta pelo resultado em vez de receber aviso do Mercado Pago: o computador da loja não tem endereço na internet.
- Se a maquininha não disser o resultado (`action_required`), o operador olha nela e responde. Fica na auditoria e conta como lançado à mão.
- Testes: `tests/test_maquininha.py`, com um servidor de mentira que segue a documentação (`tests/servidor_point.py`).
- Prova contra o Mercado Pago, sem maquininha e sem dinheiro: workflow **Maquininha virtual** (ou `python -m tools.testar_point`), com a
  credencial de TESTE no segredo `MP_POINT_TOKEN_TESTE` do GitHub, colada pelo dono. Só aceita credencial de teste.
- A prova final, com cartão e maquininha de verdade, é na loja.
