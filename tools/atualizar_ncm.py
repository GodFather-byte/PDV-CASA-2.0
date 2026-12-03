"""Gera `src/fiscal/ncm_oficial_dados.py` a partir da tabela oficial de NCM (Siscomex, formato JSON).

    python -m tools.atualizar_ncm caminho/do/arquivo.json

Baixe o JSON em https://portalunico.siscomex.gov.br/classif/api/publico/nomenclatura/download/json?perfil=PUBLICO
(a tabela muda poucas vezes por ano, por Resolução Gecex). Entram só os códigos de 8 dígitos vigentes; a descrição de
cada um leva a dos níveis de cima ("Sorvetes... > Em embalagens..."), porque sozinha costuma ser só "Outros".
"""
from __future__ import annotations

import base64
import json
import re
import sys
import zlib
from datetime import date, datetime
from pathlib import Path

DESTINO = Path(__file__).resolve().parents[1] / "src" / "fiscal" / "ncm_oficial_dados.py"


def _limpo(texto: str) -> str:
    texto = re.sub(r"<[^>]+>", "", str(texto or ""))               # a tabela traz <i>nomes científicos</i>
    return " ".join(texto.replace("\t", " ").split()).lstrip("- ").rstrip(".:")


def linhas(tabela: dict, hoje: date | None = None) -> list[str]:
    hoje = hoje or date.today()
    nomes = {}
    for n in tabela["Nomenclaturas"]:
        try:
            fim = datetime.strptime(n.get("Data_Fim") or "31/12/9999", "%d/%m/%Y").date()
        except ValueError:
            fim = date.max
        if fim >= hoje:
            nomes[re.sub(r"\D", "", n["Codigo"])] = _limpo(n["Descricao"])
    saida = []
    for codigo in sorted(c for c in nomes if len(c) == 8):
        partes = []
        for tamanho in (4, 5, 6, 7, 8):                              # posição, subposições, item, subitem
            trecho = nomes.get(codigo[:tamanho])
            if trecho and (not partes or trecho != partes[-1]):
                partes.append(trecho)
        saida.append(codigo + "\t" + " > ".join(partes))
    return saida


def gerar(origem: Path) -> int:
    tabela = json.loads(origem.read_text(encoding="utf-8"))
    dados = linhas(tabela)
    pacote = base64.b64encode(zlib.compress("\n".join(dados).encode("utf-8"), 9)).decode("ascii")
    corpo = "\n".join(pacote[i:i + 116] for i in range(0, len(pacote), 116))
    DESTINO.write_text(
        '"""Tabela oficial de NCM (8 dígitos, vigentes), comprimida. Gerado por `python -m tools.atualizar_ncm`: não '
        'edite à mão."""\n\n'
        f'VIGENCIA = {tabela.get("Data_Ultima_Atualizacao_NCM", "")!r}\n'
        f'ATO = {tabela.get("Ato", "")!r}\n'
        f'TOTAL = {len(dados)}\n'
        f'PACOTE = """\\\n{corpo}\n"""\n', encoding="utf-8")
    return len(dados)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    print(f"{gerar(Path(sys.argv[1]))} códigos gravados em {DESTINO}")
