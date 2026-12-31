# Maquininha Mercado Pago (Point) ligada ao caixa

O caixa manda o valor para a maquininha e o pagamento só entra na venda quando ela aprova. Ninguém digita o valor duas vezes e o
cartão recusado não passa por pago. Vale em todas as edições e vem desligada.

**Os dois caminhos ficam sempre à mão.** Ao receber no cartão, o caixa pergunta: mandar para a maquininha ou só lançar no sistema
(maquininha de outra marca, sem internet, já passada).

## Ligar numa loja

1. No aplicativo do Mercado Pago, entre com a conta da loja e leia o código que aparece ao ligar a maquininha. Diga em qual loja e
   caixa ela fica (o Mercado Pago aceita uma maquininha ligada por caixa dele).
2. Em [Suas integrações](https://www.mercadopago.com.br/developers/panel/app), crie uma aplicação da loja e copie o **Access Token de
   produção**. É o mesmo do Pix integrado: se a loja já usa o Pix no caixa, não precisa de outro.
3. No caixa: Configurações > **Pix no caixa** > Access Token do Mercado Pago > Salvar. Quem cola é o dono; não mande por mensagem.
4. Configurações > **Maquininha de cartão** > **Escolher a maquininha…** > Ligar esta ao caixa > Salvar.
5. Desligue e ligue a maquininha. Sem isso ela não recebe as cobranças.
6. Teste com uma venda pequena no crédito e outra no débito, e devolva pelo menu.

Modelos que o Mercado Pago lista para isso: Point Smart 1, Point Smart 2, Point Pro 2 e Point Pro 3.

## No dia a dia

| Situação | O que fazer |
|---|---|
| Receber no cartão | **Enter** manda. **L** só lança no sistema. **Esc** volta. |
| O cliente está na mesa ou no quarto | Mande, toque em **Levar até o cliente (F)** e siga atendendo. O pagamento entra sozinho na conta certa. |
| Não apareceu na maquininha | Toque em **Atualizar** nela e veja se ela está com internet. |
| Cartão recusado | A tela diz o motivo. **Enter** tenta de novo com uma cobrança nova. |
| Desistiu | **Esc** cancela. Se a maquininha não deixar, cancele nela: a tela explica. |
| A internet caiu no meio | **Tentar de novo** repete a mesma cobrança. O Mercado Pago não cobra duas vezes. |
| Aprovou e não entrou na venda | O botão **Maquininha: resolver** aparece no caixa. |

**Operações > Maquininha** mostra as últimas cobranças, põe na conta a que ficou solta e devolve no cartão do cliente (sempre o valor
inteiro, até 90 dias, com senha de supervisor). Tirar o pagamento da venda ou cancelar a venda **não** devolve o dinheiro.

No fechamento do turno, a conferência do cartão separa o que o Mercado Pago confirmou do que foi lançado à mão.

## Por dentro

- `src/pagamentos/mercadopago_point.py`: a API (orders). Só rede, sem banco.
- `src/controllers/point_controller.py`: regras e a tabela `point_cobrancas`. Dinheiro aprovado que não está em venda nenhuma aparece
  em `sem_venda()` até alguém resolver.
- `src/ui_qt/cobranca_cartao.py`: a janela, a vigia (pergunta a cada 5 s, só quando há cobrança para trás) e a lista.
- O caixa pergunta pelo resultado em vez de receber aviso do Mercado Pago: o computador da loja não tem endereço na internet.
- Se a maquininha não disser o resultado (`action_required`), o operador olha nela e responde. Fica na auditoria.
- Na NFC-e o cartão segue como pagamento não integrado (`tpIntegra` 2): a API não devolve o código de autorização que o integrado exige.
- Testes: `tests/test_maquininha.py`, com um Mercado Pago de mentira. A prova com cartão e maquininha de verdade é na loja.
