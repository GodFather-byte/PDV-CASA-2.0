"""Ordem das categorias do cardápio do Will Restaurante: lanches e combos, comida, bebidas, diversos."""
import unittest

from src.cardapio.ordem import faixa, ordenar_grupos, ordenar_nomes


class TesteOrdemCardapio(unittest.TestCase):
    def test_faixas_e_nomes_personalizados(self):
        nomes = ["Diversos", "Bebidas geladas", "Promoções do dia", "Porções", "Combos da casa",
                 "Lanches Artesanais", "Hambúrgueres", "Pizzas da nonna", "Sucos", "Chá"]
        self.assertEqual(ordenar_nomes(nomes), [
            "Lanches Artesanais", "Combos da casa", "Hambúrgueres", "Pizzas da nonna", "Porções",
            "Bebidas geladas", "Chá", "Sucos", "Diversos", "Promoções do dia"])
        self.assertEqual(faixa("X-Tudo da casa"), 5)
        self.assertEqual(ordenar_nomes(["X-Tudo da casa", "Adicionais"])[0], "Adicionais")

    def test_subgrupos_seguem_a_mesma_ordem_sem_renomear(self):
        grupos = ordenar_grupos([{
            "nome": "Comida da casa",
            "subgrupos": [
                {"nome": "Diversos", "produtos": [{"nome": "Guardanapo"}]},
                {"nome": "Bebidas", "produtos": [{"nome": "Água"}]},
                {"nome": "Lanches", "produtos": [{"nome": "X-Burger"}]},
            ],
        }, {"nome": "Bebidas", "subgrupos": [{"nome": "Cervejas"}]}])
        self.assertEqual([g["nome"] for g in grupos], ["Comida da casa", "Bebidas"])
        self.assertEqual([s["nome"] for s in grupos[0]["subgrupos"]], ["Lanches", "Bebidas", "Diversos"])
        self.assertEqual(grupos[0]["subgrupos"][0]["produtos"][0]["nome"], "X-Burger")
