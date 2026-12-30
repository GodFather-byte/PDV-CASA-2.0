"""Regras do CI que protegem o código e o PC do dono: o runner próprio só roda com o repositório privado e os
instaladores podem ir para um repositório público separado sem quebrar o link das lojas."""
import unittest
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent / ".github" / "workflows"


def runs_on(nome):
    """Cada `runs-on:` do workflow (sem PyYAML, que não está nas dependências fixadas do CI)."""
    return [linha.split("runs-on:", 1)[1].strip() for linha in (RAIZ / nome).read_text(encoding="utf-8").splitlines()
            if linha.strip().startswith("runs-on:")]


class TestCiProtecao(unittest.TestCase):
    def test_runner_proprio_so_com_repositorio_privado(self):
        proprios = [alvo for alvo in runs_on("testes.yml") if "RUNNER_PC" in alvo]
        self.assertEqual(len(proprios), 3)                    # tutorial, publicação e a suíte no Windows
        for alvo in proprios:
            self.assertIn("github.event.repository.private &&", alvo)
            self.assertIn("'windows-latest'", alvo)           # sem a variável, continua no GitHub

    def test_instalador_que_cria_usuario_no_windows_nunca_roda_no_pc_do_dono(self):
        for alvo in runs_on("build-windows.yml"):
            self.assertNotIn("self-hosted", alvo)
            self.assertNotIn("RUNNER_PC", alvo)
        for antigo in ("will-restaurante.yml", "will-variedades.yml", "will-hotel.yml", "publicar-pacote.yml"):
            self.assertFalse((RAIZ / antigo).exists(), f"{antigo} foi unificado em build-windows.yml")

    def test_downloads_vao_para_o_repositorio_publico_quando_configurado(self):
        texto = (RAIZ / "build-windows.yml").read_text(encoding="utf-8")
        self.assertIn("vars.DOWNLOADS_REPO || github.repository", texto)
        self.assertIn("secrets.DOWNLOADS_TOKEN || github.token", texto)
        self.assertNotIn('--repo "$GITHUB_REPOSITORY" --target', texto)

    def test_versao_para_as_lojas_so_sai_quando_o_dono_manda(self):
        texto = (RAIZ / "build-windows.yml").read_text(encoding="utf-8")
        gatilhos = texto.split("\non:", 1)[1].split("\npermissions:", 1)[0]
        self.assertIn("workflow_dispatch", gatilhos)
        self.assertNotIn("push:", gatilhos)
        for edicao in ("willpdv", "willadega", "willrestaurante", "willvariedades", "willhotel"):
            self.assertIn(f'"edicao":"{edicao}"', texto)

    def test_privado_sem_runner_economiza_windows(self):
        texto = (RAIZ / "testes.yml").read_text(encoding="utf-8")
        matriz = texto.split("include:", 1)[1].split("steps:", 1)[0]
        pc, pr, merge, manual, normal = [trecho.split("'", 1)[0] for trecho in matriz.split("'[")[1:]]
        self.assertIn("vars.RUNNER_PC)\n            && '[", matriz)              # com o PC: só o Windows 3.12, lá
        self.assertEqual((pc.count("windows-latest"), pc.count("ubuntu")), (1, 0))
        self.assertIn("!vars.RUNNER_PC && github.event_name == 'pull_request'", matriz)
        self.assertIn("!vars.RUNNER_PC && github.event_name == 'push'", matriz)
        self.assertNotIn("windows", pr)                       # PR no privado sem runner: só Linux
        self.assertEqual(merge.count("windows-latest"), 1)    # depois do merge: uma vez no Windows...
        self.assertNotIn("ubuntu", merge)                     # ...e o Linux não repete o que o PR já rodou
        self.assertEqual(manual.count("windows-latest"), 1)
        self.assertEqual(normal.count("windows-latest"), 2)   # público: as duas versões
        self.assertIn("!(github.event.repository.private && vars.RUNNER_PC && github.event_name == 'push')", texto)

    def test_testes_nao_gastam_minutos_a_toa(self):
        texto = (RAIZ / "testes.yml").read_text(encoding="utf-8")
        self.assertIn("cancel-in-progress: ${{ github.event_name == 'pull_request' }}", texto)
        self.assertEqual(texto.count('paths-ignore: ["docs/**", ".ai/**", "**/*.md"]'), 2)
        for job in ("tutorial-windows:", "publicacao-windows:", "cobrancas-postgres:"):
            trecho = texto.split("  " + job, 1)[1][:400]
            self.assertIn("github.event_name != 'push'", trecho, job)
            self.assertIn("!(github.event.repository.private && vars.RUNNER_PC)", trecho, job)   # com o PC, a suíte cobre

    def test_publicacao_nao_morre_de_sigpipe_ao_achar_o_rascunho(self):
        """Com `pipefail`, cortar a saída com `head` mata a consulta que ainda está escrevendo e a publicação para com
        código 141 (aconteceu em 29 e 30/12/2026, antes de publicar qualquer edição). A primeira linha sai com `sed`."""
        texto = (RAIZ / "build-windows.yml").read_text(encoding="utf-8")
        publicar = texto.split("Buscar rascunhos, atualizar Releases fixas e publicar pacotes assinados", 1)[1]
        publicar = publicar.split("Guardar cópia dos manifestos assinados", 1)[0]
        self.assertIn("set -euo pipefail", publicar)
        codigo = "\n".join(linha for linha in publicar.splitlines() if not linha.strip().startswith("#"))
        self.assertNotIn("| head", codigo)
        self.assertEqual(codigo.count("} | sed -n 1p)"), 2)              # a publicação da tag e a da main

    def test_link_padrao_do_instalador_nao_depende_do_repositorio_do_codigo(self):
        from backend.central_fornecedor import INSTALADORES
        for link in INSTALADORES.values():
            self.assertIn("/willpdv-downloads/releases/download/", link)

    def test_publicacao_nao_depende_da_cota_de_artifacts(self):
        """Repositório privado tem cota pequena de artifacts: o build entrega o instalador num rascunho do repositório de
        downloads, a publicação busca de lá e apaga no fim (sempre). Artifact virou cópia opcional."""
        texto = (RAIZ / "build-windows.yml").read_text(encoding="utf-8")
        self.assertNotIn("download-artifact", texto)
        self.assertIn("select(.tag_name == env.TAG)", texto)
        self.assertIn("TAG: rascunho-${{ matrix.edicao }}-${{ github.sha }}", texto)
        self.assertIn("--draft", texto)
        for bloco in texto.split("uses: actions/upload-artifact@v4")[1:]:
            self.assertTrue(bloco.lstrip().startswith("continue-on-error: true"))
        limpeza = texto.split("Apagar os rascunhos de passagem", 1)[1]
        self.assertIn("if: always()", limpeza)
        for edicao in ("willpdv", "willadega", "willrestaurante", "willvariedades", "willhotel"):
            self.assertIn(f'"rascunho-{edicao}-$GITHUB_SHA"', limpeza)


if __name__ == "__main__":
    unittest.main()
