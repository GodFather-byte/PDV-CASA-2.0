# Servidor da loja (Will Adega)

Caixas independentes que sabem o estoque um do outro. Cada um vende no banco dele; um computador da loja guarda e repassa o que cada
caixa contou. Não usa a internet. Não confundir com **Caixas da loja** (`src/database/rede.py`), em que o segundo caixa usava o banco do
primeiro e parava junto com ele.

## Ligar

1. No computador que fica sempre ligado: menu **Operação > Servidor da loja**, papel *É o servidor da loja*, **Criar senha**, Salvar.
2. Em cada outro caixa: a mesma tela, papel *É outro caixa da loja*, a **mesma senha**, Salvar. O endereço fica vazio: ele procura sozinho.
3. Conte os produtos uma vez, em qualquer um dos caixas ou pelo celular: a contagem vale para a loja toda.

De longe, os mesmos campos estão na retaguarda, em Configurações > Nuvem e painel > Servidor da loja.

Cabo de rede no roteador ou switch. O Windows do servidor não pode suspender, e o firewall dele precisa aceitar o programa na rede
privada (TCP e UDP 8770).

## Regras

- O caixa conta **quanto tem**, não "saiu um". O estoque da loja é a soma. Recado repetido, perdido ou atrasado não muda a conta.
- Servidor parado ou cabo solto: todos vendem. Na volta, acerta em segundos.
- **Última unidade: avisa e deixa vender.** Também avisa se outro caixa está com a mesma na tela. Com "vender sem saldo" desligado, a trava
  olha o total da loja.
- **Contagem** é da prateleira inteira. O caixa fica com o contado menos o que os outros têm; quando os outros têm mais que o contado, ou
  estão negativos, vai um acerto para eles. O acerto é uma diferença: venda feita sem rede depois da contagem continua valendo. Venda feita
  sem rede **antes** da contagem e ainda não contada aos outros sai em dobro: conte com todos ligados.
- **Preço, preço gelada e código de barras** mudados depois de ligar passam para os outros; vale a mudança mais nova. O que já era
  diferente antes não muda. **Produto novo** nasce nos outros com saldo zero; dose e combo não, porque dependem da ficha.
- O mesmo produto é achado pelo código de barras ou pelo nome igual. O par fica guardado: mudar o código depois não o desfaz.
- Dois computadores com a mesma licença: o último que abriu vale, e o outro avisa na tela.
- Computador que saiu da loja: no servidor, **Tirar um caixa da conta**.
- Celulares vendem pelo caixa central, então entram na conta dele.
- **Cozinha**: a tela da cozinha (`docs/CELULAR.md`), aberta em qualquer caixa, mostra e imprime os lanches de todos, com o nome do caixa no
  papel. Cada caixa precisa ter os subgrupos de lanche marcados para a cozinha e *só depois de pago* ligado.

## Por dentro

| O quê | Onde |
|---|---|
| Cifra da conversa (ChaCha20-Poly1305, chave da senha por scrypt) | `src/loja/cofre.py` |
| Repasse, arquivo `servidor_da_loja.db` (pode ser apagado) e busca por UDP | `src/loja/servidor.py` |
| Uma volta da conversa, cadastro que viaja, acerto recebido | `src/loja/conversa.py` |
| Estoque somado, avisos e divisão da contagem; só lê o banco daqui | `src/loja/estoque.py` |
| Fio em segundo plano e configuração | `src/loja/servico.py` |
| Janela | `src/ui_qt/servidor_loja.py` |

Testes: `tests.test_servidor_loja` e `tests.test_qt_servidor_loja`.
