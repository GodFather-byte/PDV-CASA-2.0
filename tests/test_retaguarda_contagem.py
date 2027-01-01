"""Contagem de estoque pelo celular (retaguarda na nuvem): a câmera lê o código de barras, o dono confere e só então
a contagem vira movimento de estoque que o caixa aplica."""
from pathlib import Path

from src.controllers.retaguarda_controller import RetaguardaController
from src.sync import retaguarda
from tests.test_notas_dono import _Ponte
from tests.test_painel_dono import BaseNuvem, nuvem

try:
    from backend import retaguarda as nuvem_retaguarda
except (ImportError, RuntimeError):
    nuvem_retaguarda = None

RAIZ = Path(__file__).resolve().parents[1]
ROTA = "/v1/painel/retaguarda/contagem"


class TesteContagemPeloCelular(BaseNuvem):
    def setUp(self):
        super().setUp()
        with nuvem.SessionLocal() as db:
            db.query(nuvem_retaguarda.RetaguardaEspelho).delete()
            db.query(nuvem_retaguarda.RetaguardaComando).delete()
            db.commit()
        self.banco.cfg_set("retaguarda_nuvem", "S")
        self.dono = self.entrar()
        self.ponte = _Ponte(self.http)
        self.skol = self.novo_produto("ITAIPAVA", preco=800)
        self.banco.executar("UPDATE produtos SET cbarra = '7891149103102' WHERE id = ?", (self.skol,))
        r = RetaguardaController(self.banco).aplicar({
            "id": 9001, "tipo": "estoque.movimento", "resumo": "teste", "autor": "dono",
            "dados": {"produto_id": self.skol, "tipo": "entrada", "quantidade": 10}})
        self.assertEqual(r["situacao"], "aplicado", r)
        self.rodada()

    def rodada(self, forcar=False):
        return retaguarda.sincronizar(self.banco, self.ponte, forcar=forcar)

    def enviar(self, itens, **extra):
        return self.http.post(ROTA, json=dict({"itens": itens}, **extra), headers=self.dono)

    def estoque(self):
        return self.banco.valor("SELECT qt_atual FROM produtos WHERE id = ?", (self.skol,))

    def test_lista_enxuta_traz_o_codigo_de_barras_e_o_estoque_do_sistema(self):
        r = self.http.get(ROTA + "/produtos", headers=self.dono)
        self.assertEqual(r.status_code, 200, r.text)
        produto = next(p for p in r.json()["produtos"] if p["id"] == self.skol)
        self.assertEqual((produto["barras"], produto["estoque"], produto["controla"], produto["nome"]),
                         ("7891149103102", 10, True, "ITAIPAVA"))
        self.assertEqual(set(produto), {"id", "codigo", "nome", "barras", "estoque", "controla"})    # sem preço nem custo
        self.assertEqual(self.http.get(ROTA + "/produtos").status_code, 401)

    def test_inativo_fica_fora_da_contagem(self):
        self.banco.executar("UPDATE produtos SET ativo = 0 WHERE id = ?", (self.skol,))
        self.rodada(forcar=True)
        ids = [p["id"] for p in self.http.get(ROTA + "/produtos", headers=self.dono).json()["produtos"]]
        self.assertNotIn(self.skol, ids)

    def test_contagem_confirmada_vira_o_estoque_no_caixa(self):
        r = self.enviar([{"produto_id": self.skol, "quantidade": 7, "nome": "ITAIPAVA"}], descricao="Contagem de teste")
        self.assertEqual((r.status_code, r.json()), (200, {"enviados": 1, "caixas": 1}), r.text)
        self.assertEqual(self.estoque(), 10)                                   # nada muda até o caixa aplicar
        fila = self.http.get("/v1/painel/retaguarda/comandos", headers=self.dono).json()["comandos"]
        self.assertEqual([(c["tipo"], c["situacao"], c["resumo"]) for c in fila],
                         [("estoque.movimento", "pendente", "Contagem: ITAIPAVA = 7")])
        self.assertEqual(self.rodada(forcar=True)["aplicados"], 1)
        self.assertEqual(self.estoque(), 7)

    def test_contagem_com_erro_nao_entra_pela_metade(self):
        outro = self.novo_produto("AGUA COCO", preco=500)
        casos = [
            [],
            [{"produto_id": self.skol, "quantidade": 3}, {"produto_id": self.skol, "quantidade": 4}],   # repetido
            [{"produto_id": self.skol, "quantidade": 3}, {"produto_id": outro, "quantidade": -1}],
            [{"produto_id": self.skol, "quantidade": 3}, {"produto_id": outro, "quantidade": "5"}],
            [{"produto_id": self.skol, "quantidade": 3}, {"produto_id": True, "quantidade": 5}],
            [{"produto_id": self.skol, "quantidade": 3}, "x"],
            [{"produto_id": i, "quantidade": 1} for i in range(1, 252)],                                 # passa do limite
        ]
        for itens in casos:
            self.assertEqual(self.enviar(itens).status_code, 422, itens[:2])
        self.assertEqual(self.http.post(ROTA, json={"itens": "tudo"}, headers=self.dono).status_code, 422)
        self.assertEqual(self.http.post(ROTA, json={"itens": [{"produto_id": self.skol, "quantidade": 1}]}).status_code, 401)
        self.assertEqual(self.http.get("/v1/painel/retaguarda/comandos", headers=self.dono).json()["comandos"], [])

    def test_contagem_que_nao_cabe_na_fila_do_caixa_e_recusada_inteira(self):
        antes = nuvem_retaguarda.LIMITE_PENDENTES
        nuvem_retaguarda.LIMITE_PENDENTES = 1
        self.addCleanup(setattr, nuvem_retaguarda, "LIMITE_PENDENTES", antes)
        outro = self.novo_produto("AGUA COCO", preco=500)
        r = self.enviar([{"produto_id": self.skol, "quantidade": 3}, {"produto_id": outro, "quantidade": 2}])
        self.assertEqual(r.status_code, 409, r.text)
        self.assertEqual(self.http.get("/v1/painel/retaguarda/comandos", headers=self.dono).json()["comandos"], [])

    def test_camera_so_e_liberada_na_pagina_da_retaguarda(self):
        self.assertIn("camera=(self)", self.http.get("/retaguarda/").headers["permissions-policy"])
        for caminho in ("/", "/painel/", "/v1/painel/retaguarda"):
            self.assertIn("camera=()", self.http.get(caminho).headers["permissions-policy"], caminho)

    def test_pagina_confere_antes_de_aplicar_e_manda_o_nao_cadastrado_para_a_ia(self):
        tela = (RAIZ / "backend" / "retaguarda_web" / "app.js").read_text(encoding="utf-8")
        copiloto = (RAIZ / "backend" / "copiloto_web" / "copiloto.js").read_text(encoding="utf-8")
        for trecho in ('botao("contagem", "Contagem pelo celular")', "BarcodeDetector", '"/contagem/produtos"',
                       "Conferir a contagem", "Aplicar no estoque", "window.CopilotoWill.escrever(pedido)",
                       "com o código de barras ", "estado.aoSair = desligarCamera"):
            self.assertIn(trecho, tela, trecho)
        # O envio para o estoque só existe dentro da conferência, depois do "Aplicar".
        self.assertEqual(tela.count('api("/contagem", "POST"'), 1)
        self.assertLess(tela.index("function mostrarConferencia"), tela.index('api("/contagem", "POST"'))
        # O copiloto abre com o pedido escrito, mas não envia sozinho (quem pede completa o preço e confirma).
        trecho = copiloto[copiloto.index("escrever(texto) {"):copiloto.index("escrever(texto) {") + 400]
        self.assertIn("campo.value = texto", trecho)
        self.assertNotIn("mandar(", trecho)
        self.assertNotIn("requestSubmit", trecho)
