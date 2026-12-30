"""Copiloto além dos produtos: qualquer cadastro, configurações da loja e contas a pagar. Tudo como proposta que só
grava depois do Confirmar, aplicada pelo caixa como comando da retaguarda. A API da IA é simulada."""
import json
import unittest
from unittest import mock

from src.controllers.cadastro_controller import CadastroController
from src.controllers.config_controller import CAMPOS_CONFIG
from tests.test_copiloto import BaseCopiloto, TestClient, copiloto, falar, nuvem, usar

try:
    from backend import copiloto_cadastros as cadastros
except (ImportError, RuntimeError):
    cadastros = None


def campos(**valores):
    return [{"campo": nome, "valor": valor} for nome, valor in valores.items()]


@unittest.skipIf(TestClient is None or cadastros is None, "Dependências da nuvem ausentes")
class TesteOutrosCadastros(BaseCopiloto):
    def setUp(self):
        super().setUp()
        self.ligar_ia()

    def subir(self):
        from src.sync import retaguarda
        retaguarda.sincronizar(self.banco, self.ponte, forcar=True)

    def confirmar(self, resposta):
        for proposta in resposta.json()["propostas"]:
            ok = self.http.post("/v1/painel/copiloto/confirmar", json={"proposta": proposta}, headers=self.dono)
            self.assertEqual(ok.status_code, 200, ok.text)
        self.subir()

    def resultado(self, chamar, rodada):
        """O que a ferramenta da rodada devolveu ao modelo (vai na mensagem seguinte)."""
        # A lista de mensagens é a mesma em todas as rodadas: pergunta, resposta, resultado, resposta, resultado...
        return json.loads(chamar.call_args.args[0]["messages"][2 + 2 * rodada]["content"][0]["content"])

    def loja(self):
        loja = copiloto.Loja(nuvem.SessionLocal(), "ADEGA-1", "Adega")
        self.addCleanup(loja.db.close)
        return loja, copiloto.Propostas(loja)

    def test_grupo_e_cliente_novos_chegam_ao_caixa_e_a_alteracao_mostra_antes_e_depois(self):
        r, chamar = self.conversar([
            usar("listar_cadastros", {}),
            usar("ver_cadastro", {"entidade": "clientes"}, "t2"),
            usar("propor_salvar_cadastro", {"entidade": "grupos", "registros": [{"campos": campos(nome="Narguilé")}]}, "t3"),
            usar("propor_salvar_cadastro", {"entidade": "clientes", "registros": [{"campos": campos(
                nome="João da Silva", numero_consulta="11999990000", limite_cent="15000", ativo="sim")}]}, "t4"),
            falar("Duas propostas prontas."),
        ], "crie o grupo narguilé e o cliente João")
        self.assertEqual(r.status_code, 200, r.text)
        lista = self.resultado(chamar, 0)
        entidades = [c["entidade"] for c in lista["cadastros"]]
        self.assertIn("grupos", entidades)
        self.assertIn("clientes", entidades)
        self.assertNotIn("operadores", entidades)                       # senha e nível de acesso ficam no caixa
        campos_cliente = self.resultado(chamar, 1)["campos"]
        self.assertIn("centavos inteiros", campos_cliente["limite_cent"])
        self.assertIn("obrigatório", campos_cliente["nome"])
        cartoes = r.json()["propostas"]
        self.assertEqual([c["titulo"] for c in cartoes],
                         ["Cadastrar em Grupos: Narguilé", "Cadastrar em Clientes: João da Silva"])
        self.assertIn("Limite", cartoes[1]["linhas"][0])
        self.assertIn("R$ 150,00", cartoes[1]["linhas"][0])
        self.assertIsNone(self.banco.um("SELECT 1 FROM clientes WHERE nome LIKE 'JO%O DA SILVA'"))     # nada antes
        self.confirmar(r)
        self.assertIsNotNone(self.banco.um("SELECT 1 FROM grupos WHERE UPPER(nome) LIKE 'NARGUIL%'"))
        cliente = self.banco.um("SELECT id, limite_cent, ativo FROM clientes WHERE UPPER(nome) LIKE 'JO%O DA SILVA'")
        self.assertEqual((cliente["limite_cent"], cliente["ativo"]), (15000, 1))
        # Alterar: o cartão mostra o valor de antes e o de depois, e só o campo pedido muda.
        r, _ = self.conversar([
            usar("propor_salvar_cadastro", {"entidade": "clientes", "registros": [
                {"id": cliente["id"], "campos": campos(limite_cent="20000")}]}),
            falar("Confirme."),
        ], "aumente o limite do João para 200")
        linha = r.json()["propostas"][0]["linhas"][0]
        self.assertIn("R$ 150,00 → R$ 200,00", linha)
        self.confirmar(r)
        depois = self.banco.um("SELECT limite_cent, numero_consulta FROM clientes WHERE id = ?", (cliente["id"],))
        self.assertEqual((depois["limite_cent"], depois["numero_consulta"]), (20000, "11999990000"))

    def test_cpf_e_rg_do_cliente_nao_vao_para_a_ia_mas_o_que_o_usuario_dita_e_gravado(self):
        cad = CadastroController(self.banco)
        cliente = cad.salvar("clientes", {"nome": "MARIA SOUZA", "numero_consulta": "11988887777",
                                          "cpf": "123.456.789-09", "rg": "12.345.678-9", "telefone": "11988887777"})
        self.subir()
        loja, propostas = self.loja()
        visto = cadastros.ver_cadastro(loja, "clientes", registro_id=cliente)["registro"]
        self.assertEqual((visto["cpf"], visto["rg"]), (cadastros.OCULTO, cadastros.OCULTO))
        self.assertEqual(visto["telefone"], "11988887777")
        tudo = json.dumps(cadastros.ver_cadastro(loja, "clientes"), ensure_ascii=False) + json.dumps(visto)
        self.assertNotIn("123.456", tudo)
        self.assertNotIn("12.345", tudo)
        # Devolver o texto "oculto" como se fosse o CPF não vira proposta; o número que o usuário informou, sim.
        r = cadastros.salvar_cadastro(propostas, "clientes", [{"id": cliente, "campos": campos(cpf=cadastros.OCULTO)}])
        self.assertIn("erro", r)
        r = cadastros.salvar_cadastro(propostas, "clientes", [{"id": cliente, "campos": campos(cpf="987.654.321-00")}])
        self.assertNotIn("erro", r)
        linha = propostas.itens[0]["linhas"][0]
        self.assertIn("987.654.321-00", linha)
        self.assertNotIn("123.456", linha)                              # o cartão também não mostra o documento antigo
        self.assertEqual(propostas.itens[0]["comandos"][0]["dados"]["valores"], {"cpf": "987.654.321-00"})

    def test_campo_de_produto_fora_da_lista_curta_muda_pelo_cadastro_generico(self):
        cad = CadastroController(self.banco)
        grupo = cad.salvar("grupos", {"nome": "PETISCOS"})
        sub = cad.salvar("subgrupos", {"nome": "FRITOS", "grupo_id": grupo})
        self.subir()
        loja, propostas = self.loja()
        produto = cadastros.ver_cadastro(loja, "produtos", registro_id=self.skol)["registro"]
        self.assertEqual(produto["id"], self.skol)
        self.assertIn("subgrupo_nome", produto)
        achados = cadastros.ver_cadastro(loja, "subgrupos", "fritos")
        self.assertEqual([(l["id"], l["grupo_nome"]) for l in achados["registros"]], [(sub, "PETISCOS")])
        r = cadastros.salvar_cadastro(propostas, "produtos", [{"id": self.skol, "campos": campos(subgrupo_id=str(sub))}])
        self.assertNotIn("erro", r)
        self.assertIn("→ FRITOS", propostas.itens[0]["linhas"][0])
        comando = propostas.itens[0]["comandos"][0]
        self.assertEqual(comando, {"tipo": "cadastro.salvar", "resumo": comando["resumo"],
                                   "dados": {"entidade": "produtos", "id": self.skol, "valores": {"subgrupo_id": sub}}})

    def test_pedido_errado_volta_com_o_motivo_e_nao_vira_proposta(self):
        loja, grupo = self.loja()
        for entidade, registros, trecho in (
                ("naoexiste", [{"campos": campos(nome="x")}], "desconhecido"),
                ("operadores", [{"campos": campos(nome="x", senha="1234")}], "fechado para o copiloto"),
                ("clientes", [{"campos": campos(apelido="x")}], "'apelido' não existe"),
                ("clientes", [{"campos": campos(nome="Maria", numero_consulta="1", limite_cent="15,50")}], "centavos inteiros"),
                ("clientes", [{"campos": campos(nome="Maria")}], "registro novo sem"),
                ("clientes", [{"id": 999999, "campos": campos(nome="Maria")}], "não existe"),
                ("subgrupos", [{"campos": campos(nome="X", grupo_id="999999")}], "não existe o id 999999"),
                ("clientes", [{"campos": campos(nome="Maria", numero_consulta="1", ativo="talvez")}], "sim ou não")):
            erro = cadastros.salvar_cadastro(grupo, entidade, registros).get("erro", "")
            self.assertIn(trecho, erro, entidade)
        self.assertIn("erro", cadastros.excluir_cadastro(grupo, "grupos", [999999]))
        self.assertIn("erro", cadastros.excluir_cadastro(grupo, "operadores", [1]))
        self.assertIn("erro", cadastros.ver_cadastro(loja, "operadores"))
        self.assertEqual(grupo.itens, [])

    def test_excluir_pede_confirmacao_e_some_do_caixa(self):
        novo = CadastroController(self.banco).salvar("grupos", {"nome": "TEMPORARIO"})
        self.subir()
        r, _ = self.conversar([usar("propor_excluir_cadastro", {"entidade": "grupos", "ids": [novo]}), falar("Confirme.")])
        cartao = r.json()["propostas"][0]
        self.assertEqual(cartao["titulo"], "Excluir de Grupos: TEMPORARIO")
        self.assertIn("Não tem volta", cartao["linhas"][-1])
        self.assertIsNotNone(self.banco.um("SELECT 1 FROM grupos WHERE id = ?", (novo,)))
        self.confirmar(r)
        self.assertIsNone(self.banco.um("SELECT 1 FROM grupos WHERE id = ?", (novo,)))

    def test_configuracao_muda_no_caixa_e_a_de_nuvem_fica_de_fora(self):
        chave, rotulo = next((c[0], c[1]) for c in CAMPOS_CONFIG if c[2] == "sn" and c[3] == "Módulos")
        antes = self.banco.cfg_bool(chave, False)
        self.subir()
        loja, grupo = self.loja()
        vistas = cadastros.ver_configuracoes(loja, secao="Módulos")
        self.assertIn(chave, [c["chave"] for c in vistas["configuracoes"]])
        self.assertEqual(cadastros.ver_configuracoes(loja, busca="api_token")["encontradas"], 0)      # segredo não sobe
        self.assertIn("só pode ser mudada no próprio caixa",
                      cadastros.configuracoes(grupo, [{"chave": "api_url", "valor": "https://exemplo.com"}])["erro"])
        self.assertIn("sim ou não", cadastros.configuracoes(grupo, [{"chave": chave, "valor": "talvez"}])["erro"])
        r, _ = self.conversar([
            usar("propor_configuracoes", {"alteracoes": [{"chave": chave, "valor": "não" if antes else "sim"}]}),
            falar("Confirme."),
        ])
        cartao = r.json()["propostas"][0]
        self.assertIn(rotulo, cartao["linhas"][0])
        self.assertIn("→ " + ("não" if antes else "sim"), cartao["linhas"][0])
        self.assertEqual(cartao["comandos"][0]["tipo"], "config.salvar")
        self.assertEqual(self.banco.cfg_bool(chave, False), antes)
        self.confirmar(r)
        self.assertEqual(self.banco.cfg_bool(chave, False), not antes)

    def test_conta_a_pagar_e_lancada_e_depois_quitada(self):
        self.banco.cfg_set("usar_contas", "S")
        cad = CadastroController(self.banco)
        plano = cad.salvar("planos_contas", {"nome": "DESPESAS", "codigo": "9"})
        sub = cad.salvar("subplanos", {"nome": "ALUGUEL", "plano_id": plano})
        forma = self.banco.valor("SELECT id FROM tipos_pagamento ORDER BY ordem, id LIMIT 1")
        self.subir()
        r, chamar = self.conversar([
            usar("contas_a_pagar", {}),
            usar("propor_contas_a_pagar", {"contas": [{"descricao": "Aluguel de janeiro", "valor_cent": 250000,
                                                       "vencimento": "2027-01-10", "subplano_id": sub,
                                                       "forma_id": forma, "meses": 2}]}, "t2"),
            falar("Confirme."),
        ], "lance o aluguel")
        listas = self.resultado(chamar, 0)["para_conta_nova"]
        self.assertIn({"subplano_id": sub, "nome": "ALUGUEL - DESPESAS"}, listas["planos"])
        linha = r.json()["propostas"][0]["linhas"][0]
        self.assertIn("R$ 2.500,00 por mês, durante 2 meses", linha)
        self.assertIn("primeiro vencimento 10/01/2027", linha)
        self.confirmar(r)
        contas = self.banco.todos("SELECT id, valor_cent, dt_vencimento, dt_quitacao FROM contas ORDER BY dt_vencimento")
        self.assertEqual([(c["valor_cent"], c["dt_vencimento"], c["dt_quitacao"]) for c in contas],
                         [(250000, "2027-01-10", None), (250000, "2027-02-10", None)])
        self.subir()                                                    # o espelho da nuvem passa a ter as contas
        r, chamar = self.conversar([
            usar("contas_a_pagar", {}),
            usar("propor_quitar_contas", {"ids": [contas[0]["id"]], "data": "2027-01-09"}, "t2"),
            falar("Confirme."),
        ], "paguei o aluguel de janeiro")
        abertas = self.resultado(chamar, 0)
        self.assertEqual(abertas["em_aberto"], 2)
        self.assertEqual(abertas["contas"][0]["id"], contas[0]["id"])
        self.assertIn("Quitar: Aluguel de janeiro (R$ 2.500,00", r.json()["propostas"][0]["linhas"][0])
        self.confirmar(r)
        self.assertEqual(self.banco.valor("SELECT dt_quitacao FROM contas WHERE id = ?", (contas[0]["id"],)), "2027-01-09")
        self.assertIsNone(self.banco.valor("SELECT dt_quitacao FROM contas WHERE id = ?", (contas[1]["id"],)))
        loja, grupo = self.loja()
        self.assertIn("erro", cadastros.quitar_contas(grupo, [999999]))
        self.assertIn("plano de contas", cadastros.incluir_contas(grupo, [{
            "descricao": "Luz", "valor_cent": 100, "vencimento": "2027-01-10", "subplano_id": 999, "forma_id": forma}])["erro"])
        self.assertIn("AAAA-MM-DD", cadastros.incluir_contas(grupo, [{
            "descricao": "Luz", "valor_cent": 100, "vencimento": "10/01/2027", "subplano_id": sub, "forma_id": forma}])["erro"])

    def test_caixa_antigo_continua_so_com_o_que_ja_tinha(self):
        caixa = {"Authorization": "Bearer " + self.banco.cfg("api_token")}
        pergunta = {"mensagens": [{"papel": "usuario", "texto": "desligue as mesas"}]}
        chamada = usar("propor_configuracoes", {"alteracoes": [{"chave": "usar_mesas", "valor": "não"}]})
        with mock.patch.object(copiloto, "_chamar", side_effect=[chamada, falar("Não consigo por aqui.")]) as chamar:
            r = self.http.post("/v1/copiloto/mensagem", json=pergunta, headers=caixa)
        self.assertEqual(r.status_code, 200, r.text)
        nomes = {f["name"] for f in chamar.call_args_list[0].args[0]["tools"]}
        self.assertFalse(nomes & set(cadastros.NOMES))
        self.assertIn("propor_criar_doses", nomes)
        self.assertNotIn("listar_cadastros", chamar.call_args_list[0].args[0]["system"])
        self.assertEqual(self.resultado(chamar, 0), {"erro": "Ferramenta desconhecida."})
        self.assertEqual(r.json()["propostas"], [])
        # O caixa novo confere a permissão do operador na hora de confirmar e avisa a nuvem com `recursos`.
        with mock.patch.object(copiloto, "_chamar", side_effect=[falar("Posso.")]) as chamar:
            self.http.post("/v1/copiloto/mensagem", json={**pergunta, "recursos": ["cadastros"]}, headers=caixa)
        nomes = {f["name"] for f in chamar.call_args.args[0]["tools"]}
        self.assertTrue(set(cadastros.NOMES) <= nomes)
        self.assertIn("listar_cadastros", chamar.call_args.args[0]["system"])
        self.assertTrue(set(cadastros.NOMES) <= {f["name"] for f in copiloto._ferramentas(True)})
        self.assertFalse(set(cadastros.NOMES) & {f["name"] for f in copiloto._ferramentas(False, completo=False)})

    def test_no_caixa_a_ia_so_alcanca_o_que_o_operador_logado_alcanca(self):
        caixa = {"Authorization": "Bearer " + self.banco.cfg("api_token")}
        self.banco.cfg_set("usar_contas", "S")
        self.subir()
        recursos = ["cadastros", "cadastro:produtos", "cadastro:grupos"]      # estoquista: sem clientes, config e contas
        respostas = [usar("listar_cadastros", {}),
                     usar("ver_cadastro", {"entidade": "clientes"}, "t2"),
                     usar("propor_salvar_cadastro", {"entidade": "clientes", "registros": [
                         {"campos": campos(nome="Fulano", numero_consulta="1")}]}, "t3"),
                     usar("ver_configuracoes", {}, "t4"),
                     usar("propor_configuracoes", {"alteracoes": [{"chave": "usar_mesas", "valor": "não"}]}, "t5"),
                     usar("contas_a_pagar", {}, "t6"),
                     usar("propor_salvar_cadastro", {"entidade": "grupos", "registros": [
                         {"campos": campos(nome="Narguilé")}]}, "t7"),
                     falar("Só o grupo.")]
        with mock.patch.object(copiloto, "_chamar", side_effect=respostas) as chamar:
            r = self.http.post("/v1/copiloto/mensagem", headers=caixa, json={
                "mensagens": [{"papel": "usuario", "texto": "cadastre tudo"}], "recursos": recursos})
        self.assertEqual(r.status_code, 200, r.text)
        self.assertIn("só o que o operador logado alcança", chamar.call_args_list[0].args[0]["system"])
        lista = self.resultado(chamar, 0)
        self.assertEqual({c["entidade"] for c in lista["cadastros"]}, {"produtos", "grupos"})
        self.assertEqual(lista["secoes_de_configuracao"], [])
        self.assertFalse(lista["contas_a_pagar"])
        for fechado in ("Clientes", "Configurações", "Contas a pagar"):
            self.assertIn(fechado, lista["sem_acesso_para_este_operador"])
        for rodada in (1, 2, 3, 4, 5):
            self.assertIn("não tem acesso", self.resultado(chamar, rodada)["erro"], rodada)
        self.assertNotIn("erro", self.resultado(chamar, 6))
        self.assertEqual([p["titulo"] for p in r.json()["propostas"]], ["Cadastrar em Grupos: Narguilé"])
        # Gerente no mesmo caixa: tudo o que ele alcança entra.
        tudo = recursos + ["cadastro:clientes", "config", "contas"]
        with mock.patch.object(copiloto, "_chamar", side_effect=[usar("ver_configuracoes", {"busca": "mesas"}),
                                                                 usar("contas_a_pagar", {}, "t2"),
                                                                 usar("ver_cadastro", {"entidade": "clientes"}, "t3"),
                                                                 falar("Pronto.")]) as chamar:
            self.http.post("/v1/copiloto/mensagem", headers=caixa, json={
                "mensagens": [{"papel": "usuario", "texto": "veja tudo"}], "recursos": tudo})
        for rodada in (0, 1, 2):
            self.assertNotIn("erro", self.resultado(chamar, rodada), rodada)
        # O dono, pelo painel, continua sem limite.
        r, chamar = self.conversar([usar("listar_cadastros", {}), falar("ok")], "o que você alcança?")
        self.assertNotIn("sem_acesso_para_este_operador", self.resultado(chamar, 0))
        self.assertEqual(cadastros.limites_do_caixa(["x", 5, "cadastro:grupos", "contas"]),
                         {"entidades": {"grupos"}, "config": False, "contas": True})

    def test_proposta_com_tipo_fora_da_lista_nao_e_aceita(self):
        comandos = [{"tipo": "vendas.caderno", "dados": {"vendas": [{}]}, "resumo": "x"}]
        proposta = {"id": "P1", "loja": "ADEGA-1", "titulo": "x", "linhas": [], "comandos": comandos,
                    "assinatura": copiloto.assinar("ADEGA-1", comandos)}
        r = self.http.post("/v1/painel/copiloto/confirmar", json={"proposta": proposta}, headers=self.dono)
        self.assertEqual(r.status_code, 422, r.text)


if __name__ == "__main__":
    unittest.main()
