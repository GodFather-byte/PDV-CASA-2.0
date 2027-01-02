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

## Leitor de código de barras

**Ler código** usa a câmera do aparelho (`web/leitor/`, zxing-wasm, licença MIT, tudo local). No endereço comum (`http`, 8768) o navegador
só permite uma foto por código. Em **Mais opções > Ligar o leitor contínuo** abre o endereço `https` (porta seguinte, 8769), onde a câmera
fica aberta lendo um produto atrás do outro. O certificado é feito no próprio caixa (`movel_https.pem`, ao lado do banco): o
aparelho avisa uma vez que a conexão não é particular.

## Supervisor: estoque e produtos

**Mais opções > Estoque e produtos**: contar, dar entrada, lançar perda, mudar preço, pôr código de barras e cadastrar produto. Vale no
caixa na hora. Operador sem nível digita a senha de supervisor, que libera só aquele aparelho por 10 minutos sem uso. Os níveis são os
do computador (Configurações > Acessos); contagem, entrada e perda pedem nível 4. Na loja com dois caixas na mesma prateleira, a
contagem acerta só o saldo deste caixa: a tela avisa.

## Cozinha em outro andar

Lanche é subgrupo com **Imprimir em outra impressora** (`docs/ADEGA_COM_COZINHA.md`). Na venda aparecem as abas Tudo, Adega e Lanches.
No computador de cima: abra o mesmo endereço, entre e vá em **Mais opções > Cozinha**. Mostra o que preparar, toca ao chegar pedido, e
tem Começar, Pronto e Reimprimir. Marque **Imprimir as comandas neste aparelho**: cada comanda sai uma vez só
(`cozinha_comandas`), na impressora padrão. Para não perguntar a cada papel, use o atalho do Chrome mostrado na tela
(`--kiosk-printing`). O aparelho volta direto para a Cozinha ao ser aberto. Precisa estar na mesma rede do caixa.

Se a impressora remota do caixa já manda papel para cima, ligue só um dos dois, ou a comanda sai em dobro.

## O que ainda não faz

Vender com o computador do caixa desligado (depende do aplicativo Android) e cozinha em outra rede, pela internet.

Testes: `tests.test_movel`, `tests.test_movel_gerencia` e `tests.test_qt_movel`.
