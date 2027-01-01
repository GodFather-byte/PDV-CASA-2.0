# Vender pelo celular ou tablet (Will Adega)

O operador abre uma página no aparelho, entra com o login do caixa e vende. A venda nasce no caixa central, no turno aberto nele.
Código em `src/movel/`; janela em `src/ui_qt/movel.py`.

## Ligar

No caixa principal: menu **Operação > Celular e tablet**, marque Ligado e salve. Aponte a câmera do aparelho para o QR Code, no
Wi-Fi da loja (`http://IP-DO-CAIXA:8768/vender/`). Não libere esta porta na internet. Operador com senha igual ao nome não entra.

## Regras

- **O aparelho não recebe dinheiro nem cartão.** Não há rota para isso: o destino da venda é `pix` ou `caixa`.
- **Pix**: precisa do Pix integrado e do Access Token do Mercado Pago (`docs/PIX.md`) e de internet no caixa. A venda fecha sozinha
  quando o banco confirma, com uma baixa de estoque e um pagamento, mesmo que o aparelho desligue (o serviço confere a cada 15 s).
- **Enviar ao caixa**: a venda entra no botão **Do celular** da tela do caixa, com aviso sonoro. Não entra sozinha no meio de um
  atendimento. A que estava na tela vai para a espera.
- Preço, atacado, promoção e estoque são calculados no caixa; o que o aparelho manda de preço é ignorado.
- Reenvio pelo Wi-Fi ruim não vende duas vezes (`movel_vendas.chave`, gerada no aparelho).
- **Sem resposta do banco, o Pix nunca é dado como cancelado.** Passado o prazo (`pix_expira_min`), a venda aparece no caixa com
  PIX SEM RESPOSTA. Se o caixa receber de outro jeito e o banco confirmar depois, a cobrança fica em Pix aprovado sem pagamento.
- O turno não troca com venda do celular aberta.
- O computador precisa estar com o PDV aberto. Sem internet, vende e manda para o caixa; só o Pix para.

## O que ainda não faz

Ler código com a câmera e vender com o computador desligado: o navegador só libera isso em página com https, então dependem do
aplicativo Android. Leitor Bluetooth funciona no campo de busca.

Testes: `tests.test_movel` e `tests.test_qt_movel`.
