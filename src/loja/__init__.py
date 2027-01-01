"""Servidor da loja: caixas independentes que sabem o que há no estoque uns dos outros, pela rede da loja e sem internet.

Cada caixa vende sempre no banco dele. De segundo em segundo, fora do caminho da venda, conta ao servidor quanto tem de cada produto e
ouve quanto os outros têm. O estoque da loja é a soma. Quem manda é o saldo de cada um, não "saiu 1": recado repetido, atrasado ou
perdido não muda a soma. Regras em docs/SERVIDOR_DA_LOJA.md.
"""
