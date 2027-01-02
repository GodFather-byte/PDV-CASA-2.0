"""Importação e exportação de produtos em massa por planilha (CSV ou Excel .xlsx).

Fluxo: `ler_tabela` lê o arquivo, `analisar` monta a PRÉVIA (o que será criado, atualizado ou recusado, e por quê) sem gravar nada,
e `importar` grava tudo de uma vez numa única transação: se algo der errado no meio, nada fica pela metade.

Colunas da planilha (a ordem não importa; os cabeçalhos aceitam variações como "Produto", "Bebida", "Valor", "Venda", "Código"):
  codigo, nome, preco, comissao (R$ por unidade), grupo, unidade, quantidade (estoque inicial), estoque_minimo,
  codigo_barras, atalho, controla_estoque
Só `nome` e `preco` são obrigatórios. Sem código, os produtos são numerados em sequência (1, 2, 3...), pulando os códigos
reservados do caixa (comissão das garotas, saída da comanda) e os que já existem.
"""
from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
import zipfile
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from xml.etree import ElementTree as ET

from src.controllers.cadastro_controller import CadastroController
from src.controllers.config_controller import CODIGOS_ESPECIAIS, codigo_especial
from src.controllers.estoque_controller import EstoqueController
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio, ErroValidacao

COLUNAS = ["codigo", "nome", "preco", "custo", "comissao", "grupo", "unidade", "quantidade", "estoque_minimo", "codigo_barras", "atalho",
           "controla_estoque", "preco_gelada", "atacado_qtd", "preco_atacado"]
TITULOS = {"codigo": "Código", "nome": "Produto", "preco": "Preço de venda", "custo": "Preço de custo",
           "comissao": "Comissão (R$)", "grupo": "Grupo", "unidade": "Unidade",
           "quantidade": "Quantidade", "estoque_minimo": "Estoque mínimo", "codigo_barras": "Código de barras", "atalho": "Atalho",
           "controla_estoque": "Controla estoque", "preco_gelada": "Preço gelada", "atacado_qtd": "Atacado a partir de",
           "preco_atacado": "Preço atacado"}
# Variações de cabeçalho que a planilha pode ter (comparadas sem acento, maiúsculas/minúsculas e símbolos).
ALIAS = {
    "codigo": {"codigo", "cod", "cod produto", "codigo produto", "numero", "n"},
    "nome": {"nome", "produto", "bebida", "descricao", "item", "nome produto", "nome do produto"},
    "preco": {"preco", "venda", "valor", "preco venda", "valor venda", "preco de venda", "valor de venda", "preco r",
              "preco natural", "natural"},
    "custo": {"custo", "preco custo", "preco de custo", "valor custo", "custo unitario", "custo medio"},
    "comissao": {"comissao", "comissao r", "comissao reais", "comissao valor", "comissao garota"},
    "comissao_pct": {"comissao pct", "comissao percentual", "comissao porcentagem"},
    "grupo": {"grupo", "categoria", "subgrupo", "sub grupo", "sub grupo grupo", "subgrupo grupo", "tipo"},
    "unidade": {"unidade", "un", "und", "medida"},
    "quantidade": {"quantidade", "qtd", "qt", "qt atual", "qtd atual", "quantidade atual", "estoque",
                   "estoque inicial", "estoque atual", "qtde", "saldo"},
    "estoque_minimo": {"estoque minimo", "minimo", "est minimo", "estoque min"},
    "codigo_barras": {"codigo barras", "codigo de barras", "barras", "cbarra", "ean", "gtin"},
    "ativo": {"ativo", "situacao", "status"},
    "atalho": {"atalho", "apelido", "abreviacao"},
    "controla_estoque": {"controla estoque", "controle estoque", "controla"},
    # Adega: preço gelada e uma faixa de atacado (natural). Colunas opcionais; vazias não mexem no que já está cadastrado.
    "preco_gelada": {"preco gelada", "gelada", "valor gelada", "preco gelado", "gelado", "preco trincando"},
    "atacado_qtd": {"atacado a partir de", "atacado qtd", "qtd atacado", "atacado minimo", "minimo atacado", "a partir de",
                    "atacado quantidade", "quantidade atacado"},
    "preco_atacado": {"preco atacado", "atacado", "valor atacado", "preco de atacado", "preco no atacado", "atacado r",
                      "preco unitario atacado", "preco unitario atacado natural"},
}
GRUPO_PADRAO, UNIDADE_PADRAO = "DIVERSOS", "UN"
LIMITE_LINHAS = 5000


def aviso_ean(codigo: str) -> str | None:
    """Dígito verificador errado em código de 8, 12, 13 ou 14 dígitos. A prévia da nuvem recusa a linha.
    Código de outro tamanho (o interno do caixa, por exemplo) não é tratado como EAN."""
    digitos = re.sub(r"\D", "", str(codigo or ""))
    if len(digitos) not in (8, 12, 13, 14) or not digitos.isdigit():
        return None
    if digitos[-1] != _digito_ean(digitos[:-1]):
        return f"O código de barras {digitos} não confere o dígito do EAN-{len(digitos)}."
    return None


def _digito_ean(corpo: str) -> str:
    total = 0
    for i, ch in enumerate(reversed(corpo)):
        total += int(ch) * (3 if i % 2 == 0 else 1)
    return str((10 - (total % 10)) % 10)


def escrever_xlsx(linhas: list[list]) -> bytes:
    """Planilha .xlsx mínima (textos compartilhados), no formato que `ler_tabela_dados` lê."""
    def xml(texto: str) -> str:
        return str(texto).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

    textos: list[str] = []
    indice: dict[str, int] = {}

    def idx(valor) -> int:
        texto = "" if valor is None else str(valor)
        if texto not in indice:
            indice[texto] = len(textos)
            textos.append(texto)
        return indice[texto]

    def ref(col: int, row: int) -> str:
        letras, n = "", col
        while n:
            n, resto = divmod(n - 1, 26)
            letras = chr(65 + resto) + letras
        return f"{letras}{row}"

    linhas_xml = []
    for i, linha in enumerate(linhas, start=1):
        celulas = []
        for j, valor in enumerate(linha, start=1):
            if valor is None or valor == "":
                continue
            celulas.append(f'<c r="{ref(j, i)}" t="s"><v>{idx(valor)}</v></c>')
        linhas_xml.append(f'<row r="{i}">{"".join(celulas)}</row>')
    compartilhadas = "".join(f"<si><t>{xml(t)}</t></si>" for t in textos)
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    pacote = {
        "[Content_Types].xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/xl/workbook.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            '<Override PartName="/xl/sharedStrings.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            "</Types>"
        ),
        "_rels/.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" '
            'Target="xl/workbook.xml"/></Relationships>'
        ),
        "xl/workbook.xml": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            f'<workbook xmlns="{ns}" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
            '<sheets><sheet name="Produtos" sheetId="1" r:id="rId1"/></sheets></workbook>'
        ),
        "xl/_rels/workbook.xml.rels": (
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
            '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" '
            'Target="worksheets/sheet1.xml"/>'
            '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" '
            'Target="sharedStrings.xml"/></Relationships>'
        ),
        "xl/sharedStrings.xml": (
            f'<?xml version="1.0" encoding="UTF-8"?><sst xmlns="{ns}" count="{len(textos)}" '
            f'uniqueCount="{len(textos)}">{compartilhadas}</sst>'
        ),
        "xl/worksheets/sheet1.xml": (
            f'<?xml version="1.0" encoding="UTF-8"?><worksheet xmlns="{ns}"><sheetData>{"".join(linhas_xml)}</sheetData></worksheet>'
        ),
    }
    bruto = io.BytesIO()
    with zipfile.ZipFile(bruto, "w", compression=zipfile.ZIP_DEFLATED) as z:
        for nome, conteudo in pacote.items():
            z.writestr(nome, conteudo)
    return bruto.getvalue()


# ------------------------------------------------------------------------------------------- leitura de arquivo
def _chave(texto) -> str:
    s = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", s)).strip()


def _coluna_de(cabecalho: str) -> str | None:
    if "%" in str(cabecalho) and "comiss" in _chave(cabecalho):
        return "comissao_pct"                      # "Comissão %" é percentual; "Comissão" e "Comissão (R$)" são valor por unidade
    k = _chave(cabecalho)
    for coluna, nomes in ALIAS.items():
        if k in nomes:
            return coluna
    # Título da exportação com nota: "Preço gelada (0 desliga...)". Só alias de duas ou mais
    # palavras, senão "Preço (período)" e "Últ. preço (custo)" entrariam no preço ou no custo.
    for coluna, nomes in ALIAS.items():
        for nome in nomes:
            if " " in nome and k.startswith(nome + " "):
                return coluna
    return None


def _texto_csv(dados: bytes) -> str:
    for codificacao in ("utf-8-sig", "cp1252"):
        try:
            return dados.decode(codificacao)
        except UnicodeDecodeError:
            continue
    return dados.decode("latin-1")


def _ler_csv(dados: bytes) -> list[list[str]]:
    texto = _texto_csv(dados)
    primeira = texto.splitlines()[0] if texto.strip() else ""
    delimitador = max(";\t,", key=primeira.count) if any(d in primeira for d in ";\t,") else ";"
    return [[c.strip() for c in linha] for linha in csv.reader(io.StringIO(texto), delimiter=delimitador)]


def _ler_xlsx(dados: bytes) -> list[list[str]]:
    """Primeira planilha de um .xlsx, só com a biblioteca padrão (sem precisar instalar o openpyxl)."""
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    try:
        with zipfile.ZipFile(io.BytesIO(dados)) as z:
            compartilhadas: list[str] = []
            if "xl/sharedStrings.xml" in z.namelist():
                raiz = ET.fromstring(z.read("xl/sharedStrings.xml"))
                compartilhadas = ["".join(t.text or "" for t in si.iter(f"{{{ns['m']}}}t")) for si in raiz.findall("m:si", ns)]
            planilhas = sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n))
            if not planilhas:
                raise ErroNegocio("O arquivo Excel não tem nenhuma planilha.")
            raiz = ET.fromstring(z.read(planilhas[0]))
    except (zipfile.BadZipFile, ET.ParseError, KeyError) as e:
        raise ErroNegocio("Não consegui abrir esse arquivo Excel. Salve-o de novo como .xlsx ou como CSV.") from e
    linhas: list[list[str]] = []
    for r in raiz.iter(f"{{{ns['m']}}}row"):
        celulas: dict[int, str] = {}
        for c in r.findall("m:c", ns):
            letras = re.match(r"[A-Z]+", c.get("r", "A"))
            idx = 0
            for ch in (letras.group(0) if letras else "A"):
                idx = idx * 26 + ord(ch) - 64
            tipo, v = c.get("t"), c.find("m:v", ns)
            if tipo == "s" and v is not None:
                valor = compartilhadas[int(v.text)]
            elif tipo == "inlineStr":
                valor = "".join(t.text or "" for t in c.iter(f"{{{ns['m']}}}t"))
            else:
                valor = v.text if v is not None and v.text is not None else ""
            celulas[idx] = valor.strip()
        linhas.append([celulas.get(i, "") for i in range(1, (max(celulas) if celulas else 0) + 1)])
    return linhas


def ler_tabela(caminho: str | Path) -> list[dict]:
    """Lê CSV ou XLSX e devolve uma lista de {coluna_padrão: texto, '_linha': nº na planilha}. Levanta ErroNegocio se o arquivo não servir."""
    caminho = Path(caminho)
    try:
        dados = caminho.read_bytes()
    except OSError as e:
        raise ErroNegocio(f"Não consegui ler o arquivo: {e}") from e
    return ler_tabela_dados(dados, caminho.name)


def ler_tabela_dados(dados: bytes, nome: str) -> list[dict]:
    """O mesmo de `ler_tabela`, a partir do conteúdo (a central recebe a planilha pelo navegador)."""
    linhas = _ler_xlsx(dados) if Path(nome).suffix.lower() in (".xlsx", ".xlsm") else _ler_csv(dados)
    linhas = [l for l in linhas if any(c.strip() for c in l)]
    if not linhas:
        raise ErroNegocio("A planilha está vazia.")
    mapa = {i: _coluna_de(c) for i, c in enumerate(linhas[0])}
    if "nome" not in mapa.values():
        raise ErroNegocio("Não achei a coluna do nome do produto. A primeira linha da planilha precisa ter os títulos "
                          "(ex.: Código, Produto, Preço). Baixe a planilha modelo para ver.")
    if len(linhas) - 1 > LIMITE_LINHAS:
        raise ErroNegocio(f"A planilha tem mais de {LIMITE_LINHAS} produtos. Divida em arquivos menores.")
    saida = []
    for n, l in enumerate(linhas[1:], start=2):
        linha = {"_linha": n}
        for i, valor in enumerate(l):
            coluna = mapa.get(i)
            if coluna and coluna not in linha:
                linha[coluna] = valor.strip()
        saida.append(linha)
    return saida


def promover_codigo_de_barras(tabela: list[dict]) -> list[dict]:
    """Coluna Código com 8 a 14 dígitos, sem coluna de barras, é o EAN da planilha do fornecedor.

    Código curto (1, 2, 3...) continua o código interno do caixa. Linha que já tem código de barras não muda.
    """
    for linha in tabela:
        if str(linha.get("codigo_barras") or "").strip():
            continue
        bruto = str(linha.get("codigo") or "").strip()
        if re.fullmatch(r"\d{8,14}", bruto):
            linha["codigo_barras"] = bruto
            linha["codigo"] = ""
    return tabela


# ------------------------------------------------------------------------------------------------ prévia
@dataclass
class LinhaPrevia:
    linha: int
    acao: str                       # 'criar' | 'atualizar' | 'ignorar' | 'recusar'
    codigo: str = ""
    nome: str = ""
    preco_cent: int = 0
    custo_cent: int | None = None
    comissao_pct: float | None = None
    grupo: str = ""
    unidade: str = ""
    quantidade: float | None = None
    estoque_minimo: float | None = None
    codigo_barras: str = ""
    atalho: str = ""
    preco_gelada_cent: int | None = None    # None: a planilha não trouxe (não mexe); 0 desliga a gelada
    atacado_qtd: float | None = None
    preco_atacado_cent: int | None = None
    descricao: str | None = None            # texto do cardápio (ingredientes); None não mexe no cadastro
    cozinha: bool = False                   # o grupo passa a imprimir na cozinha (cardápio lido pela IA)
    ativo: int | None = None        # None: a coluna não veio (não mexe); 0 desativa; 1 ativa
    produto_id: int | None = None   # produto existente (atualizar)
    liberar_id: int | None = None   # produto guardado (inativo) que ocupa o código da linha e passa para um código de arquivo
    motivo: str = ""                # por que foi recusado, ou aviso
    avisos: list[str] = field(default_factory=list)


@dataclass
class Previa:
    linhas: list[LinhaPrevia]
    ids: dict[int, int] = field(default_factory=dict)      # linha -> produto gravado, preenchido por `importar`

    def contar(self, acao: str) -> int:
        return sum(1 for l in self.linhas if l.acao == acao)

    @property
    def importaveis(self) -> list[LinhaPrevia]:
        return [l for l in self.linhas if l.acao != "recusar"]

    def resumo(self) -> str:
        return f"{self.contar('criar')} para criar, {self.contar('atualizar')} para atualizar, {self.contar('recusar')} recusados"


def _cod13(texto: str) -> str:
    return texto.zfill(13)


def _numero(texto: str, campo: str) -> float | None:
    if texto is None or str(texto).strip() == "":
        return None
    try:
        v = fmt.para_qtd(texto)
    except ValueError:
        raise ValueError(f"{campo} inválido: '{texto}'.") from None
    if v < 0:
        raise ValueError(f"{campo} não pode ser negativo.")
    return v


class ImportacaoProdutos:
    def __init__(self, banco, operador_id: int | None = None):
        self.banco = banco
        self.cad = CadastroController(banco)
        self.estoque = EstoqueController(banco, operador_id)
        self.operador_id = operador_id

    # --------------------------------------------------------------- apoio
    def reservados(self) -> set[str]:
        """Códigos que o caixa usa para outra coisa (comissão das garotas, saída da comanda): nenhum produto pode ficar com eles."""
        usados = set()
        for chave in CODIGOS_ESPECIAIS:
            v = codigo_especial(self.banco, chave)
            if v.isdigit():
                usados.add(_cod13(v))
        return usados

    def _proximo_livre(self, atual: int, ocupados: set[str]) -> tuple[str, int]:
        n = atual
        while _cod13(str(n)) in ocupados:
            n += 1
        return _cod13(str(n)), n + 1

    def numero_inicial_sugerido(self) -> int:
        maior = 0
        for (c,) in self.banco.todos("SELECT codigo FROM produtos"):
            if c.isdigit() and int(c) < 1_000_000:
                maior = max(maior, int(c))
        return maior + 1

    # -------------------------------------------------------------- análise
    def analisar(self, tabela: list[dict], *, atualizar_existentes: bool = True, sequencia_a_partir_de: int | None = None,
                 usar_codigo_da_planilha: bool = True, maiusculas: bool = True) -> Previa:
        """Confere cada linha e diz o que aconteceria. NÃO grava nada.

        `usar_codigo_da_planilha`: respeita a coluna Código; sem ela (ou com False), numera tudo em sequência a partir de
        `sequencia_a_partir_de` (padrão: depois do maior código que já existe)."""
        reservados = self.reservados()
        existentes_cod = {r["codigo"]: dict(r) for r in self.banco.todos("SELECT id, codigo, nome, ativo FROM produtos")}
        inativos = {r["id"] for r in existentes_cod.values() if not r["ativo"]}
        existentes_nome = {r["nome"].casefold(): dict(r) for r in existentes_cod.values()}
        grupos = {self._k(r["nome"]) for r in self.banco.todos("SELECT nome FROM subgrupos")} | \
                 {self._k(r["nome"]) for r in self.banco.todos("SELECT nome FROM grupos")}
        unidades = {r["abreviatura"].upper() for r in self.banco.todos("SELECT abreviatura FROM unidades")}
        self._na_cozinha = {self._k(r["nome"]) for r in
                            self.banco.todos("SELECT nome FROM subgrupos WHERE impressora_remota = 1")}

        # 1º passo: códigos explícitos da planilha entram como ocupados, para a sequência não colidir com eles
        ocupados = set(existentes_cod) | reservados
        explicitos = set()
        if usar_codigo_da_planilha:
            for l in tabela:
                c = str(l.get("codigo") or "").strip()
                if c.isdigit() and len(c) <= 13:
                    explicitos.add(_cod13(c))
        proximo = sequencia_a_partir_de if sequencia_a_partir_de else self.numero_inicial_sugerido()

        vistos_cod: dict[str, int] = {}
        vistos_nome: dict[str, int] = {}
        saida: list[LinhaPrevia] = []
        for l in tabela:
            p = LinhaPrevia(linha=l.get("_linha", 0), acao="criar")
            saida.append(p)
            try:
                self._preencher(p, l, maiusculas, grupos, unidades)
            except ValueError as e:
                p.acao, p.motivo = "recusar", str(e)
                continue
            bruto = str(l.get("codigo") or "").strip() if usar_codigo_da_planilha else ""
            if bruto and not (bruto.isdigit() and len(bruto) <= 13):
                p.acao, p.motivo = "recusar", f"Código '{bruto}' inválido: use só números, até 13 dígitos."
                continue
            nome_existente = existentes_nome.get(p.nome.casefold())
            if bruto:
                p.codigo = _cod13(bruto)
                if p.codigo in reservados:
                    p.acao, p.motivo = "recusar", f"O código {int(p.codigo)} é reservado do caixa (comissão ou saída da comanda)."
                    continue
                dono = existentes_cod.get(p.codigo)
                if dono is not None and dono["id"] in inativos and (nome_existente is None or nome_existente["id"] != dono["id"]):
                    # O código está com um produto guardado (inativo, já vendido): o código vai para a planilha e o guardado
                    # passa para um código de arquivo, sem mudar o nome dele (o histórico das vendas continua certo).
                    p.liberar_id = dono["id"]
                    p.avisos.append(f"O código {int(p.codigo)} estava com '{dono['nome']}' (inativo); "
                                    "o cadastro antigo será excluído, preservando o histórico.")
                    dono = None
                if nome_existente is not None and nome_existente["codigo"] != p.codigo and nome_existente["id"] in inativos \
                        and dono is None:
                    # o produto da planilha estava guardado com outro código: volta com o código da planilha
                    p.acao, p.produto_id = "atualizar", nome_existente["id"]
                    p.avisos.append(f"O código muda de {int(nome_existente['codigo'])} para {int(p.codigo)}.")
                elif dono is not None:
                    if dono["nome"].casefold() == p.nome.casefold() or not nome_existente:
                        p.acao, p.produto_id = "atualizar", dono["id"]
                        if dono["nome"].casefold() != p.nome.casefold():
                            p.avisos.append(f"O nome vai mudar de '{dono['nome']}' para '{p.nome}'.")
                    else:
                        p.acao, p.motivo = "recusar", f"O código {int(p.codigo)} já é de '{dono['nome']}' e o nome '{p.nome}' é de outro produto."
                        continue
                elif nome_existente is not None:
                    p.acao, p.motivo = "recusar", f"Já existe '{p.nome}' com o código {int(nome_existente['codigo'])}. Use esse código para atualizar."
                    continue
            else:
                if nome_existente is not None:
                    p.acao, p.produto_id, p.codigo = "atualizar", nome_existente["id"], nome_existente["codigo"]
                else:
                    ocupados_agora = ocupados | explicitos | set(vistos_cod)
                    p.codigo, proximo = self._proximo_livre(proximo, ocupados_agora)
            if p.codigo_barras:
                outro = self.banco.um("SELECT nome FROM produtos WHERE cbarra = ? AND codigo <> ?", (p.codigo_barras, p.codigo))
                if outro:
                    p.acao, p.motivo = "recusar", f"O código de barras {p.codigo_barras} já é de '{outro['nome']}'."
                    continue
            if p.acao == "atualizar" and not atualizar_existentes:
                p.acao, p.motivo = "recusar", "Já existe e a opção 'atualizar produtos existentes' está desligada."
                continue
            if p.acao == "atualizar" and p.produto_id in inativos:
                p.avisos.append("Estava inativo (guardado por já ter sido vendido) e volta a ficar ativo.")
            if p.codigo in vistos_cod:
                p.acao, p.motivo = "recusar", f"O código {int(p.codigo)} aparece de novo na linha {vistos_cod[p.codigo]} da planilha."
                continue
            if p.nome.casefold() in vistos_nome:
                p.acao, p.motivo = "recusar", f"O produto '{p.nome}' aparece de novo na linha {vistos_nome[p.nome.casefold()]} da planilha."
                continue
            vistos_cod[p.codigo], vistos_nome[p.nome.casefold()] = p.linha, p.linha
        return Previa(saida)

    @staticmethod
    def _k(texto: str) -> str:
        return (texto or "").strip().casefold()

    def _preencher(self, p: LinhaPrevia, l: dict, maiusculas: bool, grupos: set, unidades: set) -> None:
        nome = re.sub(r"\s+", " ", str(l.get("nome") or "")).strip()
        if not nome:
            raise ValueError("Falta o nome do produto.")
        p.nome = nome.upper() if maiusculas else nome
        if len(p.nome) > 50:
            raise ValueError(f"O nome passa de 50 letras ({len(p.nome)}).")
        bruto_preco = str(l.get("preco") or "").strip()
        if not bruto_preco:
            raise ValueError("Falta o preço.")
        try:
            p.preco_cent = fmt.para_centavos(bruto_preco)
        except ValueError:
            raise ValueError(f"Preço inválido: '{bruto_preco}'.") from None
        if p.preco_cent < 0:
            raise ValueError("O preço não pode ser negativo.")
        if p.preco_cent == 0:
            p.avisos.append("Preço zero.")
        bruto_custo = str(l.get("custo") or "").strip()
        if bruto_custo:
            try:
                p.custo_cent = fmt.para_centavos(bruto_custo)
            except ValueError:
                raise ValueError(f"Custo inválido: '{bruto_custo}'.") from None
            if p.custo_cent < 0:
                raise ValueError("O custo não pode ser negativo.")
        pct = str(l.get("comissao_pct") or "").strip()
        reais = str(l.get("comissao") or "").strip()
        if pct:
            p.comissao_pct = _numero(pct, "Comissão %")
        elif reais:
            valor = fmt.para_centavos(reais) if reais else 0
            if valor < 0:
                raise ValueError("A comissão não pode ser negativa.")
            if valor and not p.preco_cent:
                raise ValueError("Comissão informada, mas o preço é zero.")
            if valor > p.preco_cent:
                raise ValueError("A comissão é maior que o preço.")
            # O PDV guarda a comissão em % do valor vendido; a planilha traz o valor por unidade (como a lista do salão).
            p.comissao_pct = round(valor * 100 / p.preco_cent, 4) if p.preco_cent else 0.0
        p.grupo = re.sub(r"\s+", " ", str(l.get("grupo") or "")).strip().upper() or GRUPO_PADRAO
        if self._k(p.grupo) not in grupos:
            p.avisos.append(f"O grupo '{p.grupo}' será criado.")
        un = str(l.get("unidade") or "").strip().upper() or UNIDADE_PADRAO
        if un not in unidades:
            raise ValueError(f"A unidade '{un}' não existe (cadastre em Unidades ou use {', '.join(sorted(unidades)) or UNIDADE_PADRAO}).")
        p.unidade = un
        p.quantidade = _numero(l.get("quantidade"), "Quantidade")
        p.estoque_minimo = _numero(l.get("estoque_minimo"), "Estoque mínimo")
        if p.quantidade is None and str(l.get("controla_estoque") or "").strip().upper() in ("S", "SIM", "1", "X"):
            p.quantidade = 0.0                       # "controla estoque" sem quantidade: passa a controlar, começando em zero
        p.codigo_barras = _barras_texto(l.get("codigo_barras"))
        if p.codigo_barras and len(p.codigo_barras) > 14:
            raise ValueError("Código de barras com mais de 14 números.")
        p.ativo = _ler_ativo(l.get("ativo"))
        p.atalho = str(l.get("atalho") or "").strip()[:10]
        p.descricao = " ".join(str(l.get("descricao_cardapio") or "").split())[:120] or None
        p.cozinha = str(l.get("cozinha") or "").strip().upper() in ("S", "SIM", "1", "X")
        if p.cozinha and self._k(p.grupo) not in getattr(self, "_na_cozinha", set()):
            p.avisos.append(f"O grupo '{p.grupo}' passa a imprimir na cozinha.")
        self._preencher_adega(p, l)

    @staticmethod
    def _preencher_adega(p: LinhaPrevia, l: dict) -> None:
        """Preço gelada e a faixa de atacado natural (opcionais). Célula vazia não mexe no cadastro; '0' desliga."""
        gelada = str(l.get("preco_gelada") or "").strip()
        if gelada:
            try:
                p.preco_gelada_cent = fmt.para_centavos(gelada)
            except ValueError:
                raise ValueError(f"Preço gelada inválido: '{gelada}'.") from None
            if p.preco_gelada_cent < 0:
                raise ValueError("O preço gelada não pode ser negativo.")
        qtd, preco = str(l.get("atacado_qtd") or "").strip(), str(l.get("preco_atacado") or "").strip()
        if not qtd and not preco:
            return
        if not qtd or not preco:
            raise ValueError("Atacado: informe a quantidade mínima e o preço unitário (ou os dois em branco).")
        p.atacado_qtd = _numero(qtd, "Atacado a partir de")
        try:
            p.preco_atacado_cent = fmt.para_centavos(preco)
        except ValueError:
            raise ValueError(f"Preço atacado inválido: '{preco}'.") from None
        if p.preco_atacado_cent < 0:
            raise ValueError("O preço atacado não pode ser negativo.")
        if (p.atacado_qtd > 0) != (p.preco_atacado_cent > 0):
            raise ValueError("Atacado: quantidade e preço devem ser os dois positivos, ou os dois zero para desligar.")
        if p.preco_atacado_cent > p.preco_cent:
            raise ValueError("O preço de atacado é maior que o preço normal.")

    # ------------------------------------------------------------ gravação
    def _subgrupo(self, grupo: str) -> int:
        """Subgrupo com este nome (de qualquer grupo); se não existe, cria o grupo e o subgrupo com o mesmo nome."""
        r = self.banco.um("SELECT id FROM subgrupos WHERE nome = ? COLLATE NOCASE ORDER BY id LIMIT 1", (grupo,))
        if r:
            return r["id"]
        g = self.banco.um("SELECT id FROM grupos WHERE nome = ? COLLATE NOCASE", (grupo,))
        grupo_id = g["id"] if g else self.banco.inserir("grupos", {"nome": grupo})
        return self.banco.inserir("subgrupos", {"nome": grupo, "grupo_id": grupo_id})

    def importar(self, previa: Previa, *, modo_quantidade: str = "substituir") -> dict:
        """Grava os produtos criados/atualizados da prévia, numa transação só. Devolve {'criados', 'atualizados', 'estoque'}.

        `modo_quantidade`: `substituir` (padrão, o mesmo do caixa) faz a quantidade da planilha virar o estoque;
        `somar` acrescenta a quantidade ao saldo do produto que já existe. Produto novo sempre começa com a quantidade."""
        if modo_quantidade not in ("substituir", "somar"):
            raise ErroNegocio("Modo de quantidade inválido: use substituir ou somar.")
        itens = previa.importaveis
        if not itens:
            raise ErroNegocio("Nada para importar: todas as linhas foram recusadas.")
        criados = atualizados = 0
        com_estoque: list[tuple[int, LinhaPrevia]] = []
        ids: dict[int, int] = {}
        with self.banco.transacao():
            for p in itens:                                  # primeiro os códigos que os guardados cedem à planilha
                if p.liberar_id:
                    self._arquivar_codigo(p.liberar_id)
            for p in itens:
                valores = {"nome": p.nome, "preco_cent": f"{p.preco_cent / 100:.2f}".replace(".", ","),
                           "unidade_id": self.banco.valor("SELECT id FROM unidades WHERE abreviatura = ?", (p.unidade,)),
                           "subgrupo_id": self._subgrupo(p.grupo)}
                if p.comissao_pct is not None:
                    valores["comissao_pct"] = str(p.comissao_pct).replace(".", ",")
                if p.codigo_barras:
                    valores["cbarra"] = p.codigo_barras
                if p.atalho:
                    valores["atalho"] = p.atalho
                if p.custo_cent is not None:
                    valores["custo_medio_cent"] = fmt.fmt_num(p.custo_cent)
                if p.preco_gelada_cent is not None:
                    valores["preco_gelada_cent"] = fmt.fmt_num(p.preco_gelada_cent)
                if p.descricao:
                    valores["texto_sugestao"] = p.descricao
                if p.cozinha:                                # lanche e porção: o papel sobe e o setor separa no fechamento
                    self.banco.executar("UPDATE subgrupos SET impressora_remota = 1 WHERE id = ? AND impressora_remota = 0",
                                        (valores["subgrupo_id"],))
                if p.atacado_qtd is not None:
                    valores["atacado_qtd"] = fmt.fmt_qtd(p.atacado_qtd, 4).rstrip("0").rstrip(",")
                    valores["preco_atacado_cent"] = fmt.fmt_num(p.preco_atacado_cent or 0)
                try:
                    if p.acao == "atualizar":
                        # Sem a coluna Ativo, o produto da planilha volta a valer. Com Não, fica inativo.
                        valores["ativo"] = "N" if p.ativo == 0 else "S"
                        valores["codigo"] = p.codigo            # e fica com o código da planilha (igual ao que já tinha, em geral)
                        self.cad.salvar("produtos", valores, p.produto_id)
                        pid = p.produto_id
                        atualizados += 1
                    else:
                        valores["codigo"] = p.codigo
                        valores["controla_estoque"] = "N"
                        if p.ativo == 0:
                            valores["ativo"] = "N"
                        elif p.ativo == 1:
                            valores["ativo"] = "S"
                        pid = self.cad.salvar("produtos", valores)
                        criados += 1
                except ErroValidacao as e:
                    raise ErroNegocio(f"Linha {p.linha} ({p.nome}): {e}") from e
                ids[p.linha] = pid
                if p.quantidade is not None or p.estoque_minimo is not None:
                    com_estoque.append((pid, p))
            if com_estoque:
                substituir, somar, minimos = [], [], []
                for pid, p in com_estoque:
                    # Somar não zera o saldo de quem já existe: quantidade vazia ou zero não mexe no estoque.
                    if modo_quantidade == "somar" and p.acao == "atualizar":
                        if p.quantidade:
                            somar.append((pid, p))
                        elif p.estoque_minimo is not None:
                            minimos.append((pid, p))
                    else:
                        substituir.append((pid, p))
                if substituir:
                    lanc = self.estoque.criar_lancamento("inicial", descricao="Importação de produtos")
                    for pid, p in substituir:
                        if p.quantidade is not None:
                            self.estoque.adicionar_item(lanc, pid, p.quantidade, estoque_minimo=p.estoque_minimo)
                        else:
                            self.estoque.definir_minimo(pid, p.estoque_minimo or 0)
                for pid, p in minimos:
                    self.estoque.definir_minimo(pid, p.estoque_minimo or 0)
                if somar:
                    lanc = self.estoque.criar_lancamento("entrada", descricao="Importação de produtos (soma)")
                    for pid, p in somar:
                        self.estoque.adicionar_item(lanc, pid, p.quantidade, estoque_minimo=p.estoque_minimo,
                                                    ligar_controle=True)
            self.banco.log("importacao_produtos", f"{criados} criados, {atualizados} atualizados, {len(com_estoque)} com estoque")
        previa.ids = ids
        return {"criados": criados, "atualizados": atualizados, "estoque": len(com_estoque)}

    def _arquivar_codigo(self, produto_id: int) -> None:
        """Remove somente um cadastro ainda inativo; uma prévia antiga não pode apagar um produto reativado."""
        produto = self.cad.obter("produtos", produto_id)
        if produto is None or produto["ativo"]:
            raise ErroNegocio("O cadastro mudou depois da prévia. Analise a planilha novamente.")
        self.cad.excluir("produtos", produto_id)

    # ----------------------------------------------------- modelo e exportação
    @staticmethod
    def _csv(linhas: list[list]) -> str:
        saida = io.StringIO()
        csv.writer(saida, delimiter=";", lineterminator="\r\n").writerows(linhas)
        return saida.getvalue()

    def modelo(self) -> str:
        """Planilha-modelo (CSV com ';', que o Excel brasileiro abre direto) com dois exemplos."""
        cab = [TITULOS[c] for c in COLUNAS]
        return self._csv([cab,
                          ["1", "CERVEJA LATA", "4,50", "", "", "CERVEJA", "UN", "48", "12", "7891234567895", "", "", "5,50", "12", "3,99"],
                          ["2", "DOSE DE VODKA", "25,00", "", "10,00", "DESTILADOS", "UN", "", "", "", "", "", "", "", ""]])

    def exportar(self) -> str:
        """Todos os produtos ativos no mesmo formato da importação: dá para editar preços na planilha e importar de volta."""
        linhas = [[TITULOS[c] for c in COLUNAS]]
        for r in self.banco.todos(
                """SELECT p.codigo, p.nome, p.preco_cent, p.custo_medio_cent, p.comissao_pct, g.nome AS grupo, u.abreviatura AS un, p.controla_estoque,
                          p.qt_atual, p.estoque_minimo, p.cbarra, p.atalho, p.preco_gelada_cent, p.atacado_qtd, p.preco_atacado_cent
                   FROM produtos p JOIN subgrupos s ON s.id = p.subgrupo_id JOIN grupos g ON g.id = s.grupo_id
                   JOIN unidades u ON u.id = p.unidade_id WHERE p.ativo = 1 ORDER BY CAST(p.codigo AS INTEGER), p.nome"""):
            comissao = fmt.fmt_num(round(r["preco_cent"] * r["comissao_pct"] / 100)) if r["comissao_pct"] else ""
            atacado = r["atacado_qtd"] > 0 and r["preco_atacado_cent"] > 0
            linhas.append([str(int(r["codigo"])) if r["codigo"].isdigit() else r["codigo"], r["nome"], fmt.fmt_num(r["preco_cent"]),
                           fmt.fmt_num(r["custo_medio_cent"]) if r["custo_medio_cent"] else "",
                           comissao, r["grupo"], r["un"], fmt.fmt_qtd(r["qt_atual"]).rstrip("0").rstrip(",") if r["controla_estoque"] else "",
                           fmt.fmt_qtd(r["estoque_minimo"]).rstrip("0").rstrip(",") if r["estoque_minimo"] else "", r["cbarra"] or "",
                           r["atalho"] or "", "S" if r["controla_estoque"] else "",
                           fmt.fmt_num(r["preco_gelada_cent"]) if r["preco_gelada_cent"] else "",
                           fmt.fmt_qtd(r["atacado_qtd"], 4).rstrip("0").rstrip(",") if atacado else "",
                           fmt.fmt_num(r["preco_atacado_cent"]) if atacado else ""])
        return self._csv(linhas)


def codigo_curto(codigo) -> str:
    c = str(codigo or "").strip()
    return str(int(c)) if c.isdigit() else c


def _qtd_txt(valor) -> str:
    if valor is None:
        return ""
    return fmt.fmt_qtd(valor, 4).rstrip("0").rstrip(",") or "0"


def comando_de(p: LinhaPrevia) -> dict:
    """A linha no formato que o caixa importa (`CAMPOS_LOTE`), com os valores já conferidos."""
    return {
        "codigo": codigo_curto(p.codigo),
        "nome": p.nome,
        "preco": fmt.fmt_num(p.preco_cent),
        "custo": fmt.fmt_num(p.custo_cent) if p.custo_cent is not None else "",
        "comissao": "",
        "comissao_pct": str(p.comissao_pct).replace(".", ",") if p.comissao_pct is not None else "",
        "grupo": p.grupo,
        "unidade": p.unidade,
        "quantidade": _qtd_txt(p.quantidade),
        "estoque_minimo": _qtd_txt(p.estoque_minimo),
        "codigo_barras": p.codigo_barras,
        "atalho": p.atalho,
        "controla_estoque": "",
        "preco_gelada": fmt.fmt_num(p.preco_gelada_cent) if p.preco_gelada_cent is not None else "",
        "atacado_qtd": _qtd_txt(p.atacado_qtd),
        "preco_atacado": fmt.fmt_num(p.preco_atacado_cent) if p.preco_atacado_cent is not None else "",
        "ncm": "",
        "ativo": "" if p.ativo is None else ("S" if p.ativo else "N"),
    }


def _anterior_de(prod: dict, p: LinhaPrevia) -> dict:
    ant = {
        "codigo": codigo_curto(prod.get("codigo")),
        "nome": str(prod.get("nome") or ""),
        "preco_cent": int(prod.get("preco_cent") or 0),
        "codigo_barras": re.sub(r"\D", "", str(prod.get("cbarra") or prod.get("codigo_barras") or "")),
        "grupo": str(prod.get("grupo") or ""),
        "unidade": str(prod.get("unidade") or UNIDADE_PADRAO),
        "ativo": 1 if prod.get("ativo", True) else 0,
    }
    if p.custo_cent is not None:
        ant["custo_cent"] = int(prod.get("custo_medio_cent") or prod.get("custo_cent") or 0)
    if p.quantidade is not None:
        ant["qt_atual"] = 0 if prod.get("qt_atual") is None else prod.get("qt_atual")
    return ant


def _mesmo_produto(a: dict | None, b: dict | None) -> bool:
    if a is None or b is None:
        return False
    if a is b:
        return True
    ia, ib = a.get("id"), b.get("id")
    return ia is not None and ia == ib


def _barras_texto(valor) -> str:
    """Dígitos do código de barras, sem perder zero à esquerda. '789.0' do Excel vira '789', não '7890'."""
    texto = str(valor or "").strip()
    if re.fullmatch(r"\d+\.0+", texto):
        texto = texto.split(".", 1)[0]
    return re.sub(r"\D", "", texto)


def _notacao_cientifica(valor) -> bool:
    return bool(re.search(r"\d[eE][+-]?\d", str(valor or "")))


def _ler_ativo(valor) -> int | None:
    if valor is None:
        return None
    t = _chave(valor)
    if not t:
        return None
    if t in {"sim", "s", "1", "ativo", "true"}:
        return 1
    if t in {"nao", "n", "0", "inativo", "false"}:
        return 0
    raise ValueError(f"Ativo inválido: '{valor}'. Use Sim ou Não.")


def _qtd_igual(a, b) -> bool:
    if a is None or b is None:
        return False
    try:
        return abs(Decimal(str(a)) - Decimal(str(b))) <= Decimal("0.00005")
    except (InvalidOperation, ValueError):
        return False


def _candidato_previo(bruto: dict, por_barras: dict, por_codigo: dict):
    """Produto já casado por código de barras ou código interno, para herdar célula vazia. Conflito não herda."""
    barras = _barras_texto(bruto.get("codigo_barras"))
    codigo = str(bruto.get("codigo") or "").strip()
    dono_b = por_barras.get(barras) if barras else None
    dono_c = por_codigo.get(_cod13(codigo)) if codigo.isdigit() and len(codigo) <= 13 else None
    if dono_b is not None and dono_c is not None and not _mesmo_produto(dono_b, dono_c):
        return None
    return dono_b or dono_c


def _herdar_vazios(bruto: dict, dono: dict) -> dict:
    """Coluna vazia de produto que já existe fica com o valor atual. Não apaga preço, nome, categoria nem unidade."""
    bruto = dict(bruto)

    def vazio(chave: str) -> bool:
        return not str(bruto.get(chave) or "").strip()

    if vazio("nome") and dono.get("nome"):
        bruto["nome"] = dono.get("nome")
        bruto["_nome_vazio"] = "1"
    if vazio("preco"):
        bruto["preco"] = fmt.fmt_num(int(dono.get("preco_cent") or 0))
        bruto["_preco_vazio"] = "1"
    if vazio("grupo") and dono.get("grupo"):
        bruto["grupo"] = dono.get("grupo")
        bruto["_grupo_vazio"] = "1"
    if vazio("unidade") and dono.get("unidade"):
        bruto["unidade"] = dono.get("unidade")
        bruto["_unidade_vazio"] = "1"
    return bruto


def mapa_categorias(subgrupos: list[dict], grupos: list[dict]) -> dict[str, str]:
    """Rótulo da exportação ('Cerveja - Bebidas' ou só 'Cerveja') → nome do subgrupo, como o caixa grava."""
    grupo_nome = {g.get("id"): str(g.get("nome") or "").strip() for g in grupos}
    por_nome: dict[str, list[str]] = {}
    mapa: dict[str, str] = {}
    for sub in subgrupos:
        nome = str(sub.get("nome") or "").strip()
        if not nome:
            continue
        por_nome.setdefault(_chave(nome), []).append(nome)
        grupo = grupo_nome.get(sub.get("grupo_id"), "")
        if grupo:
            mapa[_chave(f"{nome} - {grupo}")] = nome
            mapa[_chave(f"{nome}-{grupo}")] = nome
    for chave, nomes in por_nome.items():
        if len(set(nomes)) == 1:
            mapa.setdefault(chave, nomes[0])
    return mapa


def mapa_unidades(unidades: list[dict]) -> dict[str, str]:
    """Nome ou abreviatura ('Unidade', 'UN') → abreviatura que a importação exige."""
    mapa: dict[str, str] = {}
    for unidade in unidades:
        ab = str(unidade.get("abreviatura") or "").strip().upper()
        nome = str(unidade.get("nome") or "").strip()
        if ab:
            mapa[_chave(ab)] = ab
        if nome and ab:
            mapa[_chave(nome)] = ab
    return mapa


def adequar_planilha(tabela: list[dict], *, categorias: dict[str, str], unidades: dict[str, str]) -> list[dict]:
    """Ajusta a planilha exportada pela retaguarda antes da prévia. Célula que já está no formato do caixa não muda."""
    saida = []
    for linha in tabela:
        nova = dict(linha)
        grupo = str(nova.get("grupo") or "").strip()
        if grupo:
            achado = categorias.get(_chave(grupo))
            if achado:
                nova["grupo"] = achado
        un = str(nova.get("unidade") or "").strip()
        if un:
            achado = unidades.get(_chave(un))
            if achado:
                nova["unidade"] = achado
        saida.append(nova)
    return saida


def _mudancas(p: LinhaPrevia, prod: dict, bruto: dict, modo: str) -> list[dict]:
    """O que realmente muda. Coluna vazia (herdada) não entra."""
    saida = []

    def add(campo, antes, depois):
        if str(antes) != str(depois):
            saida.append({"campo": campo, "antes": str(antes), "depois": str(depois)})

    if not bruto.get("_nome_vazio") and p.nome.casefold() != str(prod.get("nome") or "").casefold():
        add("Nome", prod.get("nome") or "", p.nome)
    if not bruto.get("_preco_vazio") and int(p.preco_cent) != int(prod.get("preco_cent") or 0):
        add("Preço", fmt.fmt_brl(int(prod.get("preco_cent") or 0)), fmt.fmt_brl(p.preco_cent))
    if str(bruto.get("custo") or "").strip() and p.custo_cent is not None:
        antes = int(prod.get("custo_medio_cent") or prod.get("custo_cent") or 0)
        if p.custo_cent != antes:
            add("Custo", fmt.fmt_brl(antes), fmt.fmt_brl(p.custo_cent))
    if not bruto.get("_grupo_vazio") and _chave(p.grupo) != _chave(prod.get("grupo")):
        add("Categoria", prod.get("grupo") or "", p.grupo)
    if not bruto.get("_unidade_vazio") and p.unidade.upper() != str(prod.get("unidade") or "").upper():
        add("Unidade", prod.get("unidade") or "", p.unidade)
    if str(bruto.get("codigo_barras") or "").strip():
        antes = re.sub(r"\D", "", str(prod.get("cbarra") or prod.get("codigo_barras") or ""))
        if antes != p.codigo_barras:
            add("Código de barras", antes or "—", p.codigo_barras or "—")
    if p.quantidade is not None:
        atual = prod.get("qt_atual")
        if modo == "somar":
            depois = Decimal(str(atual or 0)) + Decimal(str(p.quantidade))
            add("Estoque", _qtd_txt(atual), f"{_qtd_txt(depois)} (soma {_qtd_txt(p.quantidade)})")
        else:
            add("Estoque", _qtd_txt(atual), _qtd_txt(p.quantidade))
    if p.estoque_minimo is not None and not _qtd_igual(p.estoque_minimo, prod.get("estoque_minimo")):
        add("Estoque mínimo", _qtd_txt(prod.get("estoque_minimo")), _qtd_txt(p.estoque_minimo))
    if p.ativo is not None:
        antes_ativo = 1 if prod.get("ativo", True) else 0
        if p.ativo != antes_ativo:
            add("Ativo", "Sim" if antes_ativo else "Não", "Sim" if p.ativo else "Não")
    return saida


def classificar_espelho(tabela: list[dict], produtos: list[dict], *, unidades: set[str], grupos: set[str],
                        modo_quantidade: str = "substituir") -> list[dict]:
    """Prévia contra o cadastro que o caixa já enviou. Não grava nada.

    O mesmo código de barras atualiza o produto (não cria outro). Sem código de barras, vale o código ou o nome,
    como na importação do caixa. Linha inválida volta como `recusar`, com o motivo. Coluna vazia de quem já existe
    não apaga o valor. Linha igual ao cadastro volta como `ignorar`.
    """
    val = object.__new__(ImportacaoProdutos)
    por_barras: dict[str, dict] = {}
    por_nome: dict[str, dict] = {}
    por_codigo: dict[str, dict] = {}

    def preferir(atual: dict | None, novo: dict) -> dict:
        if atual is None or (novo.get("ativo", True) and not atual.get("ativo", True)):
            return novo
        return atual

    for prod in produtos:
        barras = re.sub(r"\D", "", str(prod.get("cbarra") or prod.get("codigo_barras") or ""))
        if barras:
            por_barras[barras] = preferir(por_barras.get(barras), prod)
        nome = str(prod.get("nome") or "").strip().casefold()
        if nome:
            por_nome[nome] = preferir(por_nome.get(nome), prod)
        cod = str(prod.get("codigo") or "").strip()
        if cod.isdigit():
            por_codigo[_cod13(cod)] = preferir(por_codigo.get(_cod13(cod)), prod)

    por_id = {prod.get("id"): prod for prod in produtos}
    vistos_barras: dict[str, int] = {}
    vistos_nome: dict[str, int] = {}
    vistos_cod: dict[str, int] = {}
    vistos_id: dict[int, int] = {}
    saida: list[dict] = []
    for original in tabela:
        bruto = dict(original)
        p = LinhaPrevia(linha=int(bruto.get("_linha") or 0), acao="criar")
        if _notacao_cientifica(bruto.get("codigo_barras")) or _notacao_cientifica(bruto.get("codigo")):
            p.acao, p.motivo = "recusar", (
                "O código veio em notação científica. No Excel, formate a coluna como texto "
                "para não perder os zeros à esquerda.")
            saida.append(_linha_classificada(p, None))
            continue
        candidato = _candidato_previo(bruto, por_barras, por_codigo)
        if isinstance(candidato, dict):
            bruto = _herdar_vazios(bruto, candidato)
        try:
            val._preencher(p, bruto, True, grupos, unidades)
        except ValueError as erro:
            p.acao, p.motivo = "recusar", str(erro)
            saida.append(_linha_classificada(p, None))
            continue
        aviso = aviso_ean(p.codigo_barras)
        if aviso:
            p.acao, p.motivo = "recusar", aviso
            saida.append(_linha_classificada(p, None))
            continue
        codigo_planilha = str(bruto.get("codigo") or "").strip()
        dono_cod = None
        if codigo_planilha:
            if not (codigo_planilha.isdigit() and len(codigo_planilha) <= 13):
                p.acao, p.motivo = "recusar", f"Código '{codigo_planilha}' inválido: use só números, até 13 dígitos."
                saida.append(_linha_classificada(p, None))
                continue
            dono_cod = por_codigo.get(_cod13(codigo_planilha))
        dono_barras = por_barras.get(p.codigo_barras) if p.codigo_barras else None
        dono_nome = por_nome.get(p.nome.casefold())
        anterior = None
        if dono_barras is not None:
            if dono_cod is not None and not _mesmo_produto(dono_cod, dono_barras):
                p.acao, p.motivo = "recusar", (
                    f"O código de barras {p.codigo_barras} já é de '{dono_barras.get('nome')}' "
                    f"e o código {int(codigo_planilha)} é de '{dono_cod.get('nome')}'.")
            elif (dono_nome is not None and not _mesmo_produto(dono_nome, dono_barras)
                  and dono_nome.get("ativo", True)):
                p.acao, p.motivo = "recusar", (
                    f"O código de barras {p.codigo_barras} já é de '{dono_barras.get('nome')}' "
                    f"e o nome '{p.nome}' é de outro produto.")
            elif not dono_barras.get("ativo", True) and str(dono_barras.get("nome") or "").casefold() != p.nome.casefold():
                p.acao, p.motivo = "recusar", (
                    f"O código de barras {p.codigo_barras} é de '{dono_barras.get('nome')}' (inativo). "
                    "Use o mesmo nome para reativar ou exclua o cadastro no caixa.")
            else:
                p.acao = "atualizar"
                p.produto_id = dono_barras.get("id")
                p.codigo = codigo_curto(dono_barras.get("codigo"))
                if str(dono_barras.get("nome") or "").casefold() != p.nome.casefold():
                    p.avisos.append(f"O nome vai mudar de '{dono_barras.get('nome')}' para '{p.nome}'.")
                if not dono_barras.get("ativo", True) and p.ativo != 0:
                    p.avisos.append("Estava inativo e volta a ficar ativo.")
                anterior = _anterior_de(dono_barras, p)
        elif dono_cod is not None:
            if dono_nome is not None and not _mesmo_produto(dono_nome, dono_cod) and dono_nome.get("ativo", True):
                p.acao, p.motivo = "recusar", (
                    f"O código {int(codigo_planilha)} já é de '{dono_cod.get('nome')}' "
                    f"e o nome '{p.nome}' é de outro produto.")
            else:
                p.acao = "atualizar"
                p.produto_id = dono_cod.get("id")
                p.codigo = codigo_curto(dono_cod.get("codigo"))
                if str(dono_cod.get("nome") or "").casefold() != p.nome.casefold():
                    p.avisos.append(f"O nome vai mudar de '{dono_cod.get('nome')}' para '{p.nome}'.")
                anterior = _anterior_de(dono_cod, p)
        elif dono_nome is not None:
            barras_dele = re.sub(r"\D", "", str(dono_nome.get("cbarra") or dono_nome.get("codigo_barras") or ""))
            if p.codigo_barras and barras_dele and barras_dele != p.codigo_barras:
                p.acao, p.motivo = "recusar", (
                    f"Já existe '{dono_nome.get('nome')}' com outro código de barras ({barras_dele}).")
            else:
                p.acao = "atualizar"
                p.produto_id = dono_nome.get("id")
                p.codigo = codigo_curto(dono_nome.get("codigo"))
                if not dono_nome.get("ativo", True) and p.ativo != 0:
                    p.avisos.append("Estava inativo e volta a ficar ativo.")
                anterior = _anterior_de(dono_nome, p)
        else:
            p.acao = "criar"
            if codigo_planilha:
                p.codigo = codigo_curto(codigo_planilha)
        if p.acao != "recusar" and p.codigo_barras:
            if p.codigo_barras in vistos_barras:
                p.acao, p.motivo = "recusar", f"O código de barras aparece de novo na linha {vistos_barras[p.codigo_barras]}."
                anterior = None
            else:
                vistos_barras[p.codigo_barras] = p.linha
        if p.acao != "recusar":
            if p.nome.casefold() in vistos_nome:
                p.acao, p.motivo = "recusar", f"O produto '{p.nome}' aparece de novo na linha {vistos_nome[p.nome.casefold()]}."
                anterior = None
            else:
                vistos_nome[p.nome.casefold()] = p.linha
        if p.acao != "recusar" and p.codigo:
            chave = _cod13(p.codigo) if str(p.codigo).isdigit() else p.codigo
            if chave in vistos_cod:
                mostrado = int(p.codigo) if str(p.codigo).isdigit() else p.codigo
                p.acao, p.motivo = "recusar", f"O código {mostrado} aparece de novo na linha {vistos_cod[chave]}."
                anterior = None
            else:
                vistos_cod[chave] = p.linha
        if p.acao == "atualizar" and p.produto_id is not None:
            if p.produto_id in vistos_id:
                p.acao, p.motivo = "recusar", f"Este produto já foi usado na linha {vistos_id[p.produto_id]}."
                anterior = None
            else:
                vistos_id[p.produto_id] = p.linha
        prod = por_id.get(p.produto_id) if p.acao == "atualizar" else None
        if prod is not None and not str(bruto.get("quantidade") or "").strip():
            p.quantidade = None          # "Controla estoque = Sim" sem quantidade não zera o saldo de quem já existe
        if prod is not None and modo_quantidade == "substituir":
            if p.quantidade is not None and _qtd_igual(p.quantidade, prod.get("qt_atual")):
                p.quantidade = None
            if p.estoque_minimo is not None and _qtd_igual(p.estoque_minimo, prod.get("estoque_minimo")):
                p.estoque_minimo = None
        elif prod is not None and not p.quantidade:
            p.quantidade = None
        mudancas = _mudancas(p, prod, bruto, modo_quantidade) if prod is not None else []
        if p.acao == "atualizar" and not mudancas:
            p.acao = "ignorar"
            anterior = None
        if p.acao == "criar" and p.ativo == 0:
            p.avisos.append("Produto novo com Ativo = Não: o caixa só cria já inativo com o programa atualizado. "
                            "Se entrar ativo, desative na lista.")
        linha = _linha_classificada(p, anterior if p.acao == "atualizar" else None)
        linha["mudancas"] = mudancas
        linha["produto_id"] = p.produto_id if p.acao == "atualizar" else None
        linha["ativo"] = p.ativo
        saida.append(linha)
    return saida


def _linha_classificada(p: LinhaPrevia, anterior: dict | None) -> dict:
    linha = {
        "linha": p.linha,
        "acao": p.acao,
        "codigo": codigo_curto(p.codigo),
        "nome": p.nome,
        "preco": "" if p.acao == "recusar" and p.motivo.startswith(("Preço", "Falta o preço")) else (
            fmt.fmt_num(p.preco_cent) if p.nome else ""),
        "preco_cent": p.preco_cent,
        "custo": fmt.fmt_num(p.custo_cent) if p.custo_cent is not None else "",
        "grupo": p.grupo,
        "unidade": p.unidade,
        "quantidade": _qtd_txt(p.quantidade),
        "codigo_barras": p.codigo_barras,
        "motivo": p.motivo,
        "avisos": list(p.avisos),
        "anterior": anterior,
        "comando": comando_de(p) if p.acao in ("criar", "atualizar") else None,
    }
    return linha


@dataclass
class ItemNFe:
    numero: int
    codigo: str
    nome: str
    unidade: str
    quantidade: float
    custo_unit_cent: int
    custo_total_cent: int
    codigo_barras: str = ""
    produto_id: int | None = None
    sugestoes: list[dict] = field(default_factory=list)
    ncm: str = ""
    fator: float = 1.0
    custo_atual_cent: int = 0
    preco_sugerido_cent: int = 0
    nome_xml: str = ""          # nome como veio na nota, quando a IA padronizou `nome`


@dataclass
class PreviaNFe:
    chave: str
    numero: str
    emitente: str
    cnpj: str
    data: str
    arquivo: str
    itens: list[ItemNFe]
    serie: str = ""
    origem: str = ""            # como a compra chegou, quando não foi pelo XML: vai para a descrição do lançamento


class ImportacaoNFe:
    """Leitura e entrada de estoque de NF-e modelo 55, sem alterar preço de venda."""

    LIMITE_XML_BYTES = 10 * 1024 * 1024
    LIMITE_ITENS = 5000

    def __init__(self, banco, operador_id: int | None = None):
        self.banco = banco
        self.operador_id = operador_id
        self.cad = CadastroController(banco)
        self.estoque = EstoqueController(banco, operador_id)

    @staticmethod
    def _filho(elemento, nome: str):
        if elemento is None:
            return None
        return next((e for e in elemento if e.tag.rsplit("}", 1)[-1] == nome), None)

    @classmethod
    def _texto(cls, elemento, nome: str, padrao: str = "") -> str:
        filho = cls._filho(elemento, nome)
        return (filho.text or "").strip() if filho is not None else padrao

    def analisar_pacote(self, caminho: str | Path) -> list[PreviaNFe]:
        """Um XML ou um ZIP com vários XML. Não baixa nada: o arquivo já está no computador."""
        caminho = Path(caminho)
        if caminho.suffix.lower() == ".zip":
            return self._analisar_zip(caminho)
        return [self.analisar(caminho)]

    def _analisar_zip(self, caminho: Path) -> list[PreviaNFe]:
        if caminho.stat().st_size > 20 * 1024 * 1024:
            raise ErroNegocio("O ZIP da NF-e passa de 20 MiB.")
        try:
            pacote = zipfile.ZipFile(caminho)
        except (OSError, zipfile.BadZipFile) as erro:
            raise ErroNegocio("O arquivo ZIP não pôde ser aberto.") from erro
        nomes = [n for n in pacote.namelist() if n.lower().endswith(".xml") and not n.endswith("/")]
        if not nomes:
            raise ErroNegocio("O ZIP não tem arquivo XML de NF-e.")
        if len(nomes) > 30:
            raise ErroNegocio("O ZIP tem XML demais. O limite é 30 notas.")
        previas = []
        total = 0
        for nome in nomes:
            info = pacote.getinfo(nome)
            if info.flag_bits & 0x1:
                raise ErroNegocio("O ZIP não pode estar criptografado.")
            if info.file_size > self.LIMITE_XML_BYTES:
                raise ErroNegocio("Um XML do ZIP passa de 10 MiB.")
            total += info.file_size
            if total > 30 * 1024 * 1024:
                raise ErroNegocio("O ZIP descompactado passa do limite.")
            previas.append(self.analisar_bytes(pacote.read(nome), Path(nome).name))
        return previas

    def analisar(self, caminho: str | Path) -> PreviaNFe:
        caminho = Path(caminho)
        try:
            if caminho.stat().st_size > self.LIMITE_XML_BYTES:
                raise ErroNegocio("O XML da NF-e passa de 10 MiB.")
            dados = caminho.read_bytes()
        except OSError as erro:
            raise ErroNegocio(f"Não consegui ler o XML da NF-e: {erro}") from erro
        return self.analisar_bytes(dados, caminho.name)

    def analisar_bytes(self, dados: bytes, nome: str) -> PreviaNFe:
        try:
            if len(dados) > self.LIMITE_XML_BYTES:
                raise ErroNegocio("O XML da NF-e passa de 10 MiB.")
            maiusculo = dados.upper().replace(b"\x00", b"")
            # O ElementTree do Python não busca entidade externa. DTD e entidade são recusados mesmo assim.
            if b"<!DOCTYPE" in maiusculo or b"<!ENTITY" in maiusculo or b"<!ELEMENT" in maiusculo:
                raise ErroNegocio("O XML da NF-e não pode declarar entidades ou DTD.")
            raiz = ET.fromstring(dados)
        except ErroNegocio:
            raise
        except ET.ParseError as erro:
            raise ErroNegocio(f"Não consegui ler o XML da NF-e: {erro}") from erro
        info = next((e for e in raiz.iter() if e.tag.rsplit("}", 1)[-1] == "infNFe"), None)
        if info is None:
            raise ErroNegocio("O XML não contém uma NF-e válida.")
        ide = self._filho(info, "ide")
        if self._texto(ide, "mod") != "55":
            raise ErroNegocio("A importação aceita somente NF-e modelo 55.")
        emit = self._filho(info, "emit")
        cnpj = re.sub(r"\D", "", self._texto(emit, "CNPJ") or self._texto(emit, "CPF"))
        emitente = self._texto(emit, "xNome") or f"Fornecedor NF-e {cnpj}".strip()
        chave = info.get("Id", "").removeprefix("NFe") or hashlib.sha256(dados).hexdigest()
        data = self._texto(ide, "dhEmi", self._texto(ide, "dEmi"))[:10]
        previa = PreviaNFe(chave, self._texto(ide, "nNF"), emitente, cnpj, data,
                           nome, [], self._texto(ide, "serie"))
        for numero, det in enumerate(
                (e for e in info.iter() if e.tag.rsplit("}", 1)[-1] == "det"), start=1):
            prod = self._filho(det, "prod")
            nome = re.sub(r"\s+", " ", self._texto(prod, "xProd")).strip()[:50]
            unidade = self._texto(prod, "uCom").upper()[:6] or "UN"
            try:
                quantidade_xml = Decimal(self._texto(prod, "qCom"))
                quantidade = fmt.para_qtd(str(quantidade_xml))
                unitario = Decimal(self._texto(prod, "vUnCom"))
                total = (Decimal(self._texto(prod, "vProd")) - Decimal(self._texto(prod, "vDesc", "0"))
                         + Decimal(self._texto(prod, "vFrete", "0")) + Decimal(self._texto(prod, "vSeg", "0"))
                         + Decimal(self._texto(prod, "vOutro", "0")) + self._acrescimos_do_item(det))
                if (quantidade <= 0 or not unitario.is_finite() or not total.is_finite()
                        or unitario < 0 or total < 0):
                    raise ValueError
            except (ValueError, InvalidOperation):
                raise ErroNegocio(f"Item {numero} da NF-e tem quantidade ou custo inválido.") from None
            try:
                total_cent = int((total * 100).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
            except (InvalidOperation, OverflowError):
                raise ErroNegocio(f"Item {numero} da NF-e tem custo fora do limite permitido.") from None
            codigo = self._texto(prod, "cProd")[:60]
            gtin = ""
            for valor_gtin in (self._texto(prod, "cEAN"), self._texto(prod, "cEANTrib")):
                candidato = re.sub(r"\D", "", valor_gtin) if valor_gtin.upper() != "SEM GTIN" else ""
                if candidato and len(candidato) <= 14:
                    gtin = candidato
                    break
            achado = None
            fator = 1.0
            if gtin:
                achado = self.banco.um("SELECT id FROM produtos WHERE cbarra = ?", (gtin,))
            if achado is None and codigo and cnpj:
                vinculo = self.banco.um(
                    """SELECT v.produto_id, v.fator FROM nfe_vinculos v
                       JOIN fornecedores f ON f.id = v.fornecedor_id
                       WHERE f.cnpj = ? AND v.codigo_fornecedor = ?""", (cnpj, codigo))
                if vinculo is not None:
                    achado = {"id": vinculo["produto_id"]}
                    fator = float(vinculo["fator"] or 1) or 1.0
            sugestoes = []
            if achado is None and nome:
                sugestoes = [dict(r) for r in self.banco.todos(
                    """SELECT id, codigo, nome FROM produtos
                       WHERE ativo = 1 AND nome LIKE ? COLLATE NOCASE ORDER BY nome LIMIT 10""",
                    (f"%{nome[:30]}%",))]
            from src.core.custo_lucro import custo_vigente, preco_pela_margem
            qtd_estoque = fmt.para_qtd(str(Decimal(str(quantidade)) * Decimal(str(fator))))
            unit_cent = fmt.dividir_cent(total_cent, qtd_estoque)
            custo_atual = 0
            if achado is not None:
                atual = self.banco.um(
                    "SELECT custo_medio_cent, ult_preco_cent FROM produtos WHERE id = ?", (achado["id"],))
                if atual is not None:
                    custo_atual = custo_vigente(atual["custo_medio_cent"], atual["ult_preco_cent"])
            sugerido = preco_pela_margem(unit_cent, 30) if unit_cent > 0 else 0
            previa.itens.append(ItemNFe(
                numero, codigo, nome, unidade, quantidade, unit_cent, total_cent, gtin,
                achado["id"] if achado else None, sugestoes, self._texto(prod, "NCM")[:8],
                fator, custo_atual, sugerido))
            if numero > self.LIMITE_ITENS:
                raise ErroNegocio(f"A NF-e passa do limite de {self.LIMITE_ITENS} itens.")
        if not previa.itens:
            raise ErroNegocio("A NF-e não tem itens para importar.")
        return previa

    def importar(self, previa: PreviaNFe, grupo: str, associacoes: dict[int, int | None] | None = None,
                 precos_venda: dict[int, int] | None = None) -> dict:
        """Aplica a entrada em uma transação e registra a nota e o resultado de cada item."""
        grupo = " ".join((grupo or "").split()).upper()
        if grupo not in ("BAR", "ADEGA"):
            raise ErroNegocio("Escolha a categoria Bar ou Adega.")
        associacoes = associacoes or {}
        precos_venda = precos_venda or {}
        if self.banco.um("SELECT 1 FROM importacoes_nfe WHERE chave = ?", (previa.chave,)):
            raise ErroNegocio("Esta NF-e já foi importada.")
        resultados = []
        com_alerta_preco = []
        with self.banco.transacao():
            fornecedor = self.banco.um("SELECT id FROM fornecedores WHERE cnpj = ? AND cnpj <> ''",
                                       (previa.cnpj,)) if previa.cnpj else None
            if fornecedor is None:
                fornecedor = self.banco.um("SELECT id FROM fornecedores WHERE nome = ?", (previa.emitente,))
            fornecedor_id = fornecedor["id"] if fornecedor else self.banco.inserir(
                "fornecedores", {"nome": previa.emitente, "cnpj": previa.cnpj or None})
            lancamento = self.estoque.criar_lancamento(
                "compra", data=previa.data, descricao=previa.origem or f"Entrada NF-e {previa.numero}",
                documento=previa.chave, nota_fiscal=previa.numero, fornecedor_id=fornecedor_id)
            importacao_id = self.banco.inserir("importacoes_nfe", {
                "chave": previa.chave, "arquivo": previa.arquivo, "numero": previa.numero,
                "emitente": previa.emitente, "cnpj": previa.cnpj, "data_emissao": previa.data or None,
                "importado_em": fmt.agora(), "operador_id": self.operador_id,
                "lancamento_id": lancamento, "quantidade_itens": len(previa.itens)})
            for item in previa.itens:
                produto_id = associacoes.get(item.numero, item.produto_id)
                resultado = "atualizado"
                if produto_id is not None:
                    produto = self.banco.um("SELECT id, ativo FROM produtos WHERE id = ?", (produto_id,))
                    if produto is None:
                        raise ErroNegocio(f"Produto escolhido para o item {item.numero} não existe mais.")
                    if not produto["ativo"]:
                        self.banco.executar("UPDATE produtos SET ativo = 1 WHERE id = ?", (produto_id,))
                else:
                    resultado = "criado"
                    grupo_id = self._grupo(grupo)
                    unidade_id = self._unidade(item.unidade)
                    preco_venda = precos_venda.get(item.numero, 0)
                    if type(preco_venda) is not int or preco_venda < 0:
                        raise ErroNegocio(f"Preço de venda inválido para o item {item.numero}.")
                    produto_id = self.cad.salvar("produtos", {
                        "codigo": self.cad.proximo_codigo_produto(), "nome": item.nome or f"Produto NF-e {item.numero}",
                        "subgrupo_id": self._subgrupo(grupo, grupo_id), "unidade_id": unidade_id,
                        "preco_cent": fmt.fmt_num(preco_venda), "controla_estoque": "S", "venda": "S",
                        "cbarra": item.codigo_barras or "",
                    })
                fator = item.fator if item.fator and item.fator > 0 else 1
                qtd = fmt.para_qtd(str(Decimal(str(item.quantidade)) * Decimal(str(fator))))
                self.estoque.adicionar_item(lancamento, produto_id, qtd, item.custo_total_cent,
                                            ligar_controle=True,
                                            observacao=previa.origem or f"Importação NF-e {previa.numero}")
                if item.codigo:
                    self.banco.executar(
                        """INSERT INTO nfe_vinculos (fornecedor_id, codigo_fornecedor, produto_id, fator)
                           VALUES (?, ?, ?, ?)
                           ON CONFLICT(fornecedor_id, codigo_fornecedor)
                           DO UPDATE SET produto_id = excluded.produto_id, fator = excluded.fator""",
                        (fornecedor_id, item.codigo, produto_id, fator))
                self.banco.inserir("itens_importacao_nfe", {
                    "importacao_id": importacao_id, "produto_id": produto_id,
                    "codigo_xml": item.codigo, "ean": item.codigo_barras,
                    "nome_xml": item.nome_xml or item.nome, "quantidade": qtd,
                    "custo_unit_cent": fmt.dividir_cent(item.custo_total_cent, qtd),
                    "custo_total_cent": item.custo_total_cent,
                    "resultado": resultado})
                resultados.append({"numero": item.numero, "produto_id": produto_id, "resultado": resultado})
                produto_atual = self.banco.um("SELECT nome, preco_cent, ult_preco_cent FROM produtos WHERE id = ?",
                                              (produto_id,))
                minimo = self._margem_minima()
                if minimo and produto_atual["preco_cent"] > 0:
                    margem = ((produto_atual["preco_cent"] - produto_atual["ult_preco_cent"])
                              * 100 / produto_atual["preco_cent"])
                    if margem < minimo:
                        com_alerta_preco.append({"produto_id": produto_id, "nome": produto_atual["nome"],
                                                 "margem_pct": margem, "minima_pct": minimo})
            self.banco.log("importacao_nfe", f"NF-e {previa.numero}: {len(resultados)} itens", self.operador_id)
        return {"criados": sum(r["resultado"] == "criado" for r in resultados),
                "atualizados": sum(r["resultado"] == "atualizado" for r in resultados),
                "itens": resultados, "alertas_margem": com_alerta_preco}

    @staticmethod
    def _acrescimos_do_item(det) -> Decimal:
        """Frete já entra em vFrete. IPI, ICMS-ST e FCP-ST entram no custo da unidade."""
        imposto = ImportacaoNFe._filho(det, "imposto")
        if imposto is None:
            return Decimal(0)
        total = Decimal(0)
        for elemento in imposto.iter():
            tag = elemento.tag.rsplit("}", 1)[-1]
            if tag in ("vIPI", "vICMSST", "vFCPST") and (elemento.text or "").strip():
                total += Decimal(elemento.text.strip())
        return total

    def _margem_minima(self) -> float:
        try:
            return max(0.0, min(100.0, float(self.banco.cfg("margem_minima_pct", "0").replace(",", "."))))
        except (TypeError, ValueError):
            return 0.0

    def _grupo(self, nome: str) -> int:
        registro = self.banco.um("SELECT id FROM grupos WHERE nome = ? COLLATE NOCASE", (nome,))
        return registro["id"] if registro else self.banco.inserir("grupos", {"nome": nome})

    def _subgrupo(self, nome: str, grupo_id: int) -> int:
        registro = self.banco.um("SELECT id FROM subgrupos WHERE nome = ? COLLATE NOCASE AND grupo_id = ?",
                                 (nome, grupo_id))
        return registro["id"] if registro else self.banco.inserir(
            "subgrupos", {"nome": nome, "grupo_id": grupo_id})

    def _unidade(self, abreviatura: str) -> int:
        unidade = self.banco.um(
            "SELECT id FROM unidades WHERE abreviatura = ? COLLATE NOCASE OR nome = ? COLLATE NOCASE",
            (abreviatura, abreviatura))
        if unidade:
            return unidade["id"]
        return self.banco.inserir("unidades", {"nome": abreviatura, "abreviatura": abreviatura})
