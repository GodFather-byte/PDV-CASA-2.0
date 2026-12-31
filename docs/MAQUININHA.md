# Maquininha integrada (Point, do Mercado Pago)

Vem **desligada** em todas as edições. Liga por loja; em cada computador se escolhe a maquininha dele. Loja sem Point (a
Stone, por exemplo) continua recebendo cartão à mão, como sempre.

## O que faz

No caixa, ao receber em Débito, Crédito, vale ou Pix, o valor aparece sozinho na maquininha, já na forma escolhida. O
pagamento **só entra na venda quando o Mercado Pago aprova**. No recebimento direto a venda fecha e imprime em seguida. O
comprovante do cartão sai na própria maquininha (Configurações > Integrações desliga).

- Esc ou Cancelar pede o cancelamento e espera. Na Point Smart 1 e 2 cancela pelo caixa; na Pro 2 e Pro 3, segure o botão
  vermelho dela. Se o cliente pagou no mesmo instante, vale o pagamento.
- A cobrança some sozinha da maquininha depois de 5 minutos.
- Remover um pagamento que passou nela, ou cancelar a venda, oferece o estorno (sempre o valor inteiro). Quem não tem
  permissão de cancelar precisa da senha de um supervisor.
- Com o QR Code do Pix integrado na tela do caixa ligado, o Pix continua na tela.

## Quando a internet cai

- Antes de o valor sair: o caixa avisa e dá para cancelar e receber de outra forma.
- Com o valor já na maquininha: o caixa continua tentando. Se ela já mostrou o resultado, o operador diz qual foi
  ("A maquininha aprovou" ou "Não foi cobrado"). Fica marcado como lançado à mão, e na troca de turno o caixa pergunta ao
  Mercado Pago e avisa o que não bater.
- Internet fora por muito tempo: na maquininha, Mais opções > Configurações > Modo de vinculação, desligue "Vinculado ao
  ponto de venda" e reinicie. Ela volta a aceitar valor digitado. Desligue também a integração no caixa.

## Por que não cobra duas vezes

1. A cobrança é gravada no caixa antes de ser enviada. Reenviar usa a mesma chave, e o Mercado Pago não cria outra.
2. Uma venda com cobrança sem resultado não recebe em forma nenhuma até resolver. Se o caixa cair no meio, ao receber de
   novo ele pergunta primeiro; se o cliente já tinha pago, lança aquele pagamento.
3. Valor e referência são conferidos na resposta. Resultado final não muda com aviso atrasado.

## Ligar numa loja

1. **Conta**: a Point tem de estar na conta Mercado Pago da loja (o dinheiro cai lá). No aplicativo do Mercado Pago, crie a
   loja e um caixa para cada maquininha: cada caixa aceita uma só.
2. **Credencial**: em Suas integrações, na conta da loja, criar uma aplicação do tipo Point e ativar as credenciais de
   produção. Quem aceita os termos é o dono da conta.
3. **No PDV, Configurações > Integrações**: colar o Access Token de produção em "Maquininha integrada: Access Token" e ligar
   "Maquininha integrada".
4. **Em cada computador, Máquinas e periféricos > Procurar maquininha**: escolher a dele pelo número de série, aceitar a
   integração e Salvar. Depois reiniciar a maquininha.
5. Vender algo de valor baixo no débito, conferir que a venda fechou sozinha e estornar.

Modelos aceitos pela documentação: Point Smart 1, Smart 2, Pro 2 e Pro 3.

## Aprovação do Mercado Pago

A documentação (lida em 31/12/2026) não pede homologação para cobrar em produção: basta ativar as credenciais. Há uma
"medição de qualidade", recomendada, feita com uma venda real, e o Mercado Pago a repete todo mês sozinho.

## Testar

- Regras e tela, com o Mercado Pago simulado: `python -m unittest tests.test_maquininha`.
- Contra o Mercado Pago, com o dispositivo virtual: `python -m tools.testar_point` com `MP_POINT_TOKEN_TESTE`, ou o workflow
  "Maquininha virtual". Só aceita credencial de teste.

## Limites de hoje

- A recarga do pré-pago e o acerto da garota continuam à mão.
- Devolução parcial, ou de venda já fechada: o estorno do cartão é feito na maquininha ou no aplicativo.
- Parcelamento: quem escolhe é o cliente, na maquininha.
- NFC-e: o cartão continua indo como "não integrado" (`tpIntegra` 2). Antes de ligar a nota em produção numa loja com a
  Point, ver com o contador se precisa do grupo de pagamento integrado (CNPJ da credenciadora e autorização).
- O Mercado Pago recomenda webhook em vez de consulta. O caixa não tem endereço público, então consulta direto, a cada 3 a 6
  segundos, só com a janela aberta. Nada disso passa pela nuvem nem pelo Supabase.
- Cada loja usa a credencial da própria conta. Conectar por autorização (OAuth), sem colar token, fica para quando houver
  muitas lojas.

## Código

`src/pagamentos/maquininha.py` (contrato, sem nada do Mercado Pago), `src/pagamentos/mercadopago_point.py` (API),
`src/controllers/maquininha_controller.py` (regras e banco), `src/ui_qt/maquininha.py` (janela) e `receber`, `pagar_itens`,
`cancelar_venda` e `ir_para_fechamento` em `src/ui_qt/caixa.py`. Tabela `maquininha_cobrancas` (esquema 66). Outra empresa
(Stone) entra como um arquivo novo que cumpre o contrato e uma linha em `provedor()`.
