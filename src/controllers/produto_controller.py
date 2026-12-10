"""Regras de produtos usadas no caixa e nos relatórios: busca por código/código de
barras/atalho/nome, preço vigente (promoções por período, dia da semana e horário),
situação de estoque e composição (ficha técnica)."""
from __future__ import annotations

from datetime import datetime
import functools
import json
import math

from src.controllers.config_controller import CODIGOS_ESPECIAIS, codigo_especial
from src.core import formatacao as fmt
from src.core.erros import ErroNegocio
from src.database.conexao import BancoDados


def _entre_horas(hora: str, ini: str, fim: str) -> bool:
    if ini <= fim:
        return ini <= hora <= fim
    return hora >= ini or hora <= fim   # vira a meia-noite (ex.: 22:00 às 04:00)


def _entre_dias(dia: int, ini: int, fim: int) -> bool:
    if ini <= fim:
        return ini <= dia <= fim
    return dia >= ini or dia <= fim     # ex.: sexta a segunda



@functools.lru_cache(maxsize=4096)
def _instante_valido(valor) -> bool:
    """Data e hora no formato do sistema. Guardada em memória: os itens de uma venda repetem as mesmas datas, e conferir
    de novo a cada lançamento deixava o caixa mais lento quanto maior a venda."""
    if not isinstance(valor, str):
        return False
    try:
        return datetime.strptime(valor, "%Y-%m-%d %H:%M:%S").strftime("%Y-%m-%d %H:%M:%S") == valor
    except ValueError:
        return False

class ProdutoController:
    def __init__(self, banco: BancoDados | None = None):
        self.banco = banco or BancoDados()

    # --------------------------------------------------------------- busca
    def por_id(self, produto_id: int) -> dict | None:
        r = self.banco.um("SELECT * FROM produtos WHERE id = ?", (produto_id,))
        return dict(r) if r else None

    def buscar_codigo(self, texto: str, apenas_venda: bool = True) -> dict | None:
        """Resolve o que o operador digitou/bipou: código (com ou sem zeros), código de
        barras ou atalho. Retorna None se não achar (a tela então pesquisa por nome)."""
        t = (texto or "").strip()
        if not t:
            return None
        filtro = " AND ativo = 1 AND venda = 1" if apenas_venda else ""
        if t.isdigit():
            for coluna, valor in (("codigo", t.zfill(13)), ("cbarra", t)):
                r = self.banco.um(f"SELECT * FROM produtos WHERE {coluna} = ?{filtro}", (valor,))
                if r:
                    return dict(r)
        r = self.banco.um(f"SELECT * FROM produtos WHERE atalho = ? COLLATE NOCASE{filtro}", (t,))
        return dict(r) if r else None

    def pesquisar(self, texto: str, limite: int = 60, apenas_venda: bool = True) -> list[dict]:
        t = (texto or "").strip().replace("%", "").replace("_", "")
        filtro = "AND ativo = 1 AND venda = 1" if apenas_venda else ""
        linhas = self.banco.todos(
            f"""SELECT * FROM produtos WHERE norm(nome) LIKE norm(?) {filtro}
                ORDER BY (norm(nome) LIKE norm(?)) DESC, nome LIMIT ?""", (f"%{t}%", f"{t}%", limite))
        return [dict(r) for r in linhas]

    def listar_venda(self) -> list[dict]:
        return [dict(r) for r in self.banco.todos(
            "SELECT * FROM produtos WHERE ativo = 1 AND venda = 1 ORDER BY nome")]

    # --------------------------------------------------------------- preços
    @staticmethod
    def preco_por_quantidade_adega(produto: dict, base_cent: int, quantidade: float,
                                  temperatura: str = "natural") -> int:
        gelada = temperatura == "gelada"
        minimo = produto["atacado_gelada_qtd" if gelada else "atacado_qtd"]
        atacado = produto["preco_atacado_gelada_cent" if gelada else "preco_atacado_cent"]
        if minimo > 0 and atacado > 0 and quantidade >= minimo:
            return min(base_cent, atacado)
        return base_cent

    @staticmethod
    def ler_regra_preco(item: dict) -> dict | None:
        """Retrato v1 persistido; ausência ou formato desconhecido não é histórico exato."""
        try:
            regra = json.loads(item.get("regra_preco_json") or "null")
        except (TypeError, ValueError):
            return None
        if (not isinstance(regra, dict) or type(regra.get("versao")) is not int or regra["versao"] != 1
                or not isinstance(regra.get("base"), dict)
                or regra.get("tipo") not in ("normal", "gelada", "promocao", "atacado", "partes", "legado", "bandeira2")):
            return None
        obrigatorios = {"preco_base_cent", "preco_unit_cent", "temperatura", "tem_preco_gelada",
                        "minimo_qtd", "preco_faixa_cent", "faixa_atingida", "quantidade_grupo",
                        "aplicado_em", "leituras"}
        if not obrigatorios.issubset(regra):
            return None

        def centavos(valor):
            return type(valor) is int and valor >= 0

        def quantidade(valor):
            return (type(valor) is int and valor > 0
                    or type(valor) is float and math.isfinite(valor) and valor > 0)

        instante = _instante_valido

        minimo, faixa = regra["minimo_qtd"], regra["preco_faixa_cent"]
        if (not centavos(regra["preco_base_cent"]) or not centavos(regra["preco_unit_cent"])
                or regra["temperatura"] not in ("natural", "gelada")
                or type(regra["tem_preco_gelada"]) is not bool
                or type(regra["faixa_atingida"]) is not bool
                or not quantidade(regra["quantidade_grupo"])
                or not instante(regra["aplicado_em"])
                or (minimo is not None and not (
                    type(minimo) in (int, float) and (minimo == 0 or quantidade(minimo))))
                or (faixa is not None and not centavos(faixa))
                or (regra["faixa_atingida"] and not (
                    quantidade(minimo) and centavos(faixa) and faixa > 0))
                or (regra["tipo"] == "atacado" and not regra["faixa_atingida"])
                or not isinstance(regra["leituras"], list)):
            return None
        bases = [regra["base"]]
        for leitura in regra["leituras"]:
            if (not isinstance(leitura, dict) or not isinstance(leitura.get("base"), dict)
                    or not quantidade(leitura.get("quantidade"))):
                return None
            bases.append(leitura["base"])
        if any(b.get("tipo") not in ("normal", "gelada", "promocao", "partes", "legado", "bandeira2")
               or not centavos(b.get("preco_cent"))
               or (b["tipo"] != "legado" and not instante(b.get("avaliado_em")))
               or (b["tipo"] == "promocao" and (
                   b.get("criterio") not in ("período", "dia da semana", "horário")
                   or "inicio" not in b or "fim" not in b)) for b in bases):
            return None
        return regra

    @staticmethod
    def explicacao_preco_adega(item: dict, modalidade: str) -> dict:
        """Explica o preço já aplicado pelo caixa, sem recalcular a venda."""
        retrato = ProdutoController.ler_regra_preco(item)
        gelada = (retrato or item).get("temperatura") == "gelada"
        temperatura = "Gelada" if gelada else "Natural"
        if retrato is None:
            return {"rotulo": f"{temperatura} · Legado",
                    "detalhe": "Regra histórica indisponível; preço registrado preservado. "
                               "O cadastro atual não comprova a promoção ou faixa aplicada.",
                    "economia_cent": 0}
        base = retrato["preco_base_cent"]
        adicionais = item.get("adicionais_cent", 0)
        atacado = retrato["tipo"] == "atacado"
        etiquetas = [temperatura] if gelada or retrato["tem_preco_gelada"] else []
        economia = 0
        detalhe = (f"Preço-base registrado: {fmt.fmt_brl(base)}; "
                   f"preço aplicado: {fmt.fmt_brl(retrato['preco_unit_cent'])}; "
                   f"aplicado em {retrato['aplicado_em']}")
        if atacado:
            etiquetas.append("Atacado")
            minimo = retrato["minimo_qtd"]
            quantidade = fmt.fmt_qtd(minimo, fmt.CASAS_QTD).rstrip("0").rstrip(",") if minimo else ""
            regra = (f"a partir de {quantidade} un da mesma bebida/temperatura"
                     if minimo else "faixa de quantidade indisponível")
            economia = max(0, fmt.mult_cent(base + adicionais, item["quantidade"]) - item["total_cent"])
            detalhe = (f"Atacado {temperatura.lower()}: {regra}; "
                       f"economia nesta linha: {fmt.fmt_brl(economia)}; {detalhe}")
        if adicionais:
            detalhe += f"; adicionais por unidade: {fmt.fmt_brl(adicionais)}"
        bases = [l["base"] for l in retrato["leituras"]] or [retrato["base"]]
        if any(b["tipo"] == "bandeira2" for b in bases):
            detalhe += "; preço da bandeira 2 (promoções e atacado suspensos)"
            etiquetas.append("Bandeira 2")
        promocoes = sorted({b["criterio"] for b in bases if b["tipo"] == "promocao"})
        if promocoes:
            detalhe += "; base de promoção por " + ", ".join(promocoes)
            if not atacado:
                etiquetas.append("Promoção")
        if retrato["faixa_atingida"] and not atacado:
            detalhe += f"; atacado de {fmt.fmt_brl(retrato['preco_faixa_cent'])} não reduziu o preço-base"
        if retrato["base"]["tipo"] == "legado":
            detalhe += "; origem histórica do preço-base indisponível (legado)"
        if len(retrato.get("leituras", [])) > 1:
            nomes = {"normal": "normal", "gelada": "gelada", "promocao": "promoção",
                     "partes": "partes", "legado": "legado", "bandeira2": "bandeira 2"}
            detalhe += "; bases das leituras agrupadas: " + ", ".join(sorted({nomes[b["tipo"]] for b in bases}))
        return {"rotulo": " · ".join(etiquetas), "detalhe": detalhe, "economia_cent": economia}

    def bandeira2(self) -> dict | None:
        """A bandeira 2 (preço da noite) quando ligada: o acréscimo padrão, em % (`modo` 'pct') ou em reais por item
        (`modo` 'reais', `reais_cent`). Desligada: None. O dono liga pelo painel; as Configurações do caixa também."""
        if not self.banco.cfg_bool("bandeira2_ativa", False):
            return None
        try:
            pct = fmt._dec(self.banco.cfg("bandeira2_pct", "0") or "0")
        except Exception:  # noqa: BLE001 - configuração estragada não pode travar a venda
            pct = fmt._dec(0)
        modo = "reais" if (self.banco.cfg("bandeira2_modo", "pct") or "pct") == "reais" else "pct"
        reais = max(0, self.banco.cfg_int("bandeira2_reais_cent", 0)) if modo == "reais" else 0
        return {"pct": pct, "modo": modo, "reais_cent": reais}

    @staticmethod
    def preco_bandeira2(produto: dict, bandeira: dict | None, gelada: bool = False) -> int | None:
        """Preço do produto na bandeira 2, ou None quando ela não muda nada nele (desligada, produto fora dela, sem
        preço próprio e sem acréscimo). O preço próprio vale mais que o acréscimo padrão (% ou reais por item)."""
        if not bandeira or not produto.get("bandeira2", 1):
            return None
        base = (produto.get("preco_gelada_cent") if gelada else produto.get("preco_cent")) or 0
        if base <= 0:
            return None
        proprio = produto.get("preco_gelada_bandeira2_cent" if gelada else "preco_bandeira2_cent") or 0
        if proprio > 0:
            valor = proprio
        elif bandeira.get("modo") == "reais":
            valor = base + int(bandeira.get("reais_cent") or 0)
        else:
            valor = fmt.arredondar(fmt._dec(base) * (1 + bandeira["pct"] / 100))
        return valor if valor != base else None

    @staticmethod
    def descrever_bandeira2(bandeira: dict | None) -> str:
        """'+15%' ou '+R$ 2,00' para o aviso do caixa."""
        if not bandeira:
            return ""
        if bandeira.get("modo") == "reais":
            return "+" + fmt.fmt_brl(int(bandeira.get("reais_cent") or 0))
        pct = bandeira["pct"]
        return f"+{int(pct) if pct == int(pct) else pct}%"

    def preco_vigente(self, produto: dict, quando: datetime | None = None) -> int:
        """Preço de venda em centavos considerando promoções ativas e a bandeira 2.

        Se mais de uma promoção estiver ativa vale a de menor preço. Com a bandeira 2 ligada, o preço dela substitui
        promoções no produto que entra nela."""
        return self.regra_preco_vigente(produto, quando, bandeira=self.bandeira2())["preco_cent"]

    @staticmethod
    def regra_preco_vigente(produto: dict, quando: datetime | None = None, bandeira: dict | None = None) -> dict:
        """Mesma seleção do preço vigente, incluindo a origem da promoção vencedora (ou da bandeira 2)."""
        q = quando or fmt.agora_dt()
        noite = ProdutoController.preco_bandeira2(produto, bandeira)
        if noite is not None:
            return {"tipo": "bandeira2", "criterio": "bandeira 2", "preco_cent": noite,
                    "preco_cadastro_cent": produto["preco_cent"], "avaliado_em": q.strftime("%Y-%m-%d %H:%M:%S")}
        dia_iso, hora = q.strftime("%Y-%m-%d"), q.strftime("%H:%M")
        promos = []
        if (produto.get("promo_preco_cent") or 0) > 0 and produto.get("promo_de") and produto.get("promo_ate"):
            if produto["promo_de"] <= dia_iso <= produto["promo_ate"]:
                promos.append({"tipo": "promocao", "criterio": "período",
                               "inicio": produto["promo_de"], "fim": produto["promo_ate"],
                               "preco_cent": produto["promo_preco_cent"]})
        if (produto.get("sem_preco_cent") or 0) > 0 and produto.get("sem_inicial") and produto.get("sem_final"):
            if _entre_dias(fmt.dia_semana(dia_iso), produto["sem_inicial"], produto["sem_final"]):
                promos.append({"tipo": "promocao", "criterio": "dia da semana",
                               "inicio": produto["sem_inicial"], "fim": produto["sem_final"],
                               "preco_cent": produto["sem_preco_cent"]})
        if (produto.get("hora_preco_cent") or 0) > 0 and produto.get("hora_ini") and produto.get("hora_fim"):
            if _entre_horas(hora, produto["hora_ini"], produto["hora_fim"]):
                promos.append({"tipo": "promocao", "criterio": "horário",
                               "inicio": produto["hora_ini"], "fim": produto["hora_fim"],
                               "preco_cent": produto["hora_preco_cent"]})
        regra = min(promos, key=lambda r: r["preco_cent"]) if promos else {
            "tipo": "normal", "preco_cent": produto["preco_cent"]}
        if regra["preco_cent"] > produto["preco_cent"]:
            regra = {"tipo": "normal", "preco_cent": produto["preco_cent"]}
        return {**regra, "preco_cadastro_cent": produto["preco_cent"],
                "avaliado_em": q.strftime("%Y-%m-%d %H:%M:%S")}

    @staticmethod
    def regra_preco_gelada(produto: dict, quando: datetime | None = None, bandeira: dict | None = None) -> dict:
        """Preço da gelada com promoção: as mesmas janelas da natural (período, dias da semana, horário), cada uma com o
        seu preço de gelada. Vale a menor das ativas, e só se for menor que o preço gelado normal."""
        gelada = produto.get("preco_gelada_cent") or 0
        q = quando or fmt.agora_dt()
        base = {"tipo": "gelada", "preco_cent": gelada, "avaliado_em": q.strftime("%Y-%m-%d %H:%M:%S")}
        if gelada <= 0:
            return base
        noite = ProdutoController.preco_bandeira2(produto, bandeira, gelada=True)
        if noite is not None:
            return {**base, "tipo": "bandeira2", "criterio": "bandeira 2", "preco_cent": noite, "temperatura": "gelada",
                    "preco_gelada_cent": gelada}
        espelho = {**produto,
                   "preco_cent": gelada,
                   "promo_preco_cent": produto.get("promo_gelada_cent") or 0,
                   "sem_preco_cent": produto.get("sem_gelada_cent") or 0,
                   "hora_preco_cent": produto.get("hora_gelada_cent") or 0}
        regra = ProdutoController.regra_preco_vigente(espelho, q)
        if regra["tipo"] != "promocao":
            return base
        return {**regra, "temperatura": "gelada", "preco_gelada_cent": gelada}

    def preco_gelada_vigente(self, produto: dict, quando: datetime | None = None) -> int:
        return self.regra_preco_gelada(produto, quando, bandeira=self.bandeira2())["preco_cent"]

    def preco_partes(self, base: dict, partes: list[dict], quando: datetime | None = None) -> int:
        """Preço de um item dividido/combo. Composto: preço único do produto-base.
        Senão: o maior preço entre as partes (opção 'Maior') ou a média proporcional."""
        if base.get("composto"):
            return self.preco_vigente(base, quando)
        precos = [self.preco_vigente(p, quando) for p in partes]
        if base.get("maior"):
            return max(precos)
        return fmt.arredondar(sum(fmt._dec(p) for p in precos) / len(precos))

    # -------------------------------------------------------------- estoque
    @staticmethod
    def situacao_estoque(produto: dict) -> str:
        """'sem' (zerado/negativo, vermelho), 'ponto' (entre zero e o mínimo, amarelo)
        ou 'normal' (acima do mínimo, verde)."""
        qt, minimo = produto["qt_atual"], produto["estoque_minimo"]
        if qt <= 0:
            return "sem"
        if qt <= minimo:
            return "ponto"
        return "normal"

    # ----------------------------------------------------------- composição
    def composicao(self, produto_id: int) -> list[dict]:
        return [dict(r) for r in self.banco.todos(
            """SELECT c.id, c.insumo_id, c.quantidade, p.codigo, p.nome, p.ult_preco_cent, u.abreviatura AS unidade
               FROM composicoes c JOIN produtos p ON p.id = c.insumo_id
               JOIN unidades u ON u.id = p.unidade_id
               WHERE c.produto_id = ? ORDER BY p.nome""", (produto_id,))]

    def incluir_composicao(self, produto_id: int, insumo_id: int, quantidade: float) -> int:
        if quantidade <= 0:
            raise ErroNegocio("A quantidade da composição deve ser maior que zero.")
        if produto_id == insumo_id:
            raise ErroNegocio("Um produto não pode compor a si mesmo.")
        insumo = self.por_id(insumo_id)
        if insumo is None:
            raise ErroNegocio("Produto de composição não encontrado.")
        produto = self.por_id(produto_id)
        if produto is None:
            raise ErroNegocio("Produto não encontrado.")
        if produto["casco_produto_id"] or insumo["casco_produto_id"]:
            raise ErroNegocio("Produto com casco vinculado não pode participar de composição ou fardo. "
                              "Desvincule o casco no cadastro antes de continuar.")
        if not insumo["controla_estoque"] and not self.composicao(insumo_id):
            raise ErroNegocio(f"'{insumo['nome']}' não está habilitado no estoque. "
                              "Marque 'Controla estoque' no cadastro do produto antes de usá-lo na composição.")
        if self._alcanca(insumo_id, produto_id):
            raise ErroNegocio("Composição circular: o insumo já depende deste produto.")
        if self.banco.um("SELECT 1 FROM composicoes WHERE produto_id = ? AND insumo_id = ?", (produto_id, insumo_id)):
            raise ErroNegocio("Este insumo já faz parte da composição. Exclua-o e inclua com a nova quantidade.")
        return self.banco.inserir("composicoes", {
            "produto_id": produto_id, "insumo_id": insumo_id, "quantidade": fmt.arred_qtd(quantidade)})

    def excluir_composicao(self, composicao_id: int) -> None:
        self.banco.executar("DELETE FROM composicoes WHERE id = ?", (composicao_id,))

    def _alcanca(self, origem: int, alvo: int, visitados: set | None = None) -> bool:
        visitados = visitados if visitados is not None else set()
        if origem == alvo:
            return True
        if origem in visitados:
            return False
        visitados.add(origem)
        return any(self._alcanca(r[0], alvo, visitados) for r in self.banco.todos(
            "SELECT insumo_id FROM composicoes WHERE produto_id = ?", (origem,)))

    def consumos(self, produto_id: int, quantidade: float, _pilha: tuple = ()) -> list[tuple[int, float]]:
        """O que sai do estoque ao vender `quantidade` do produto: ele mesmo (se controla
        estoque) mais, recursivamente, cada insumo da composição."""
        if produto_id in _pilha:
            raise ErroNegocio("Composição circular detectada no estoque.")
        p = self.por_id(produto_id)
        if p is None:
            return []
        saida = []
        if p["controla_estoque"]:
            saida.append((produto_id, fmt.arred_qtd(quantidade)))
        for c in self.banco.todos("SELECT insumo_id, quantidade FROM composicoes WHERE produto_id = ?", (produto_id,)):
            saida += self.consumos(c["insumo_id"], quantidade * c["quantidade"], _pilha + (produto_id,))
        return saida

    def custo(self, produto_id: int) -> int:
        """Custo em centavos: soma dos insumos (último preço de compra x quantidade);
        sem composição, o último preço de compra do próprio produto."""
        comps = self.banco.todos("SELECT insumo_id, quantidade FROM composicoes WHERE produto_id = ?", (produto_id,))
        if not comps:
            atual = self.por_id(produto_id)
            if not atual:
                return self.banco.valor("SELECT custo_cent FROM produtos_historico WHERE id = ?", (produto_id,), 0)
            from src.core.custo_lucro import custo_vigente
            return custo_vigente(atual["custo_medio_cent"] if "custo_medio_cent" in atual.keys() else 0,
                                 atual["ult_preco_cent"])
        return sum(fmt.mult_cent(self.custo(c["insumo_id"]), c["quantidade"]) for c in comps)

    # ------------------------------------------------- ficha do produto (composição fixa + escolhas)
    def achar_no_cadastro(self, termo: str, limite: int = 80) -> list[dict]:
        """Produtos ativos pelo nome, código ou código de barras, para escolher o que entra numa composição ou numa
        opção. Traz a unidade, o saldo e o custo, que a tela mostra ao lado do nome."""
        t = (termo or "").strip().replace("%", "").replace("_", "")
        direto = self.buscar_codigo(t, apenas_venda=False) if t else None
        linhas = self.banco.todos(
            """SELECT p.id, p.codigo, p.nome, p.qt_atual, p.controla_estoque, u.abreviatura AS unidade
               FROM produtos p JOIN unidades u ON u.id = p.unidade_id
               WHERE p.ativo = 1 AND (norm(p.nome) LIKE norm(?) OR p.id = ?)
               ORDER BY (p.id = ?) DESC, (norm(p.nome) LIKE norm(?)) DESC, p.nome LIMIT ?""",
            (f"%{t}%", direto["id"] if direto else 0, direto["id"] if direto else 0, f"{t}%", limite))
        return [dict(r) for r in linhas]

    @staticmethod
    def volume_ml_pelo_nome(nome: str) -> int | None:
        """Quantos ml a garrafa tem, lido do nome ("BLACK LABEL 1L", "ABSOLUT 750ML"); None quando o nome não diz."""
        import re
        achado = re.search(r"(\d+(?:[.,]\d+)?)\s*(ML|LITROS?|LTS?|L)\b", (nome or "").upper())
        if not achado:
            return None
        valor = float(achado.group(1).replace(",", "."))
        ml = round(valor if achado.group(2) == "ML" else valor * 1000)
        return ml if 50 <= ml <= 50_000 else None

    def ficha(self, produto_id: int) -> dict:
        """O que o produto leva: `itens` saem do estoque em toda venda (composição) e `grupos` são as escolhas que o
        caixa pergunta. `custo_cent` é o custo dos itens fixos; cada opção com baixa traz o custo dela."""
        from src.controllers.opcoes_produto_controller import OpcoesProdutoController
        itens = [{"insumo_id": c["insumo_id"], "nome": c["nome"], "quantidade": c["quantidade"], "unidade": c["unidade"],
                  "custo_cent": fmt.mult_cent(self.custo(c["insumo_id"]), c["quantidade"])}
                 for c in self.composicao(produto_id)]
        grupos = OpcoesProdutoController(self.banco).grupos(produto_id)
        for g in grupos:
            for o in g["opcoes"]:
                if "produto_id" in o:
                    alvo = self.por_id(o["produto_id"])
                    o["produto_nome"] = alvo["nome"] if alvo else "(produto excluído)"
                    o["custo_cent"] = fmt.mult_cent(self.custo(o["produto_id"]), o["quantidade"]) if alvo else 0
        return {"itens": itens, "grupos": grupos, "custo_cent": sum(i["custo_cent"] for i in itens)}

    def definir_composicao(self, produto_id: int, itens: list[tuple[int, float]], operador_id: int | None = None) -> None:
        """Troca a composição fixa do produto pela lista dada (tudo ou nada). Insumo que ainda não controla estoque
        passa a controlar, como no combo: sem isso a venda não daria baixa em nada."""
        produto = self.por_id(produto_id)
        if produto is None:
            raise ErroNegocio("Produto não encontrado.")
        novos: dict[int, float] = {}
        for insumo_id, quantidade in itens:
            try:
                insumo_id, quantidade = int(insumo_id), fmt.validar_qtd(quantidade)
            except (TypeError, ValueError):
                raise ErroNegocio("Item da composição inválido.") from None
            if insumo_id in novos:
                raise ErroNegocio("O mesmo produto aparece duas vezes na composição: some as quantidades numa linha só.")
            novos[insumo_id] = quantidade
        atuais = {c["insumo_id"]: c for c in self.composicao(produto_id)}
        if {i: fmt.arred_qtd(q) for i, q in novos.items()} == {i: c["quantidade"] for i, c in atuais.items()}:
            return
        with self.banco.transacao():
            for insumo_id, c in atuais.items():
                if insumo_id not in novos or fmt.arred_qtd(novos[insumo_id]) != c["quantidade"]:
                    self.excluir_composicao(c["id"])
            for insumo_id, quantidade in novos.items():
                if insumo_id in atuais and fmt.arred_qtd(quantidade) == atuais[insumo_id]["quantidade"]:
                    continue
                insumo = self.por_id(insumo_id)
                if insumo is not None and not insumo["controla_estoque"] and not self.composicao(insumo_id):
                    self.banco.executar("UPDATE produtos SET controla_estoque = 1 WHERE id = ?", (insumo_id,))
                    self.banco.log("estoque_controle_ligado", insumo["nome"], operador_id)
                self.incluir_composicao(produto_id, insumo_id, quantidade)
            self.banco.log("produto_composicao", f"{produto['nome']}: " + (", ".join(
                f"{fmt.fmt_qtd(q)} x {self.por_id(i)['nome']}" for i, q in novos.items()) or "sem itens"), operador_id)

    def criar_dose(self, garrafa_id: int, volume_ml: int, dose_ml: int, preco_cent: int, nome: str | None = None,
                   copiar_escolhas_de: int | None = None, operador_id: int | None = None) -> int:
        """Dose de uma garrafa (50 ml de um litro): um produto novo cuja venda baixa a fração da garrafa no estoque.
        A garrafa passa a controlar estoque. `copiar_escolhas_de` leva as escolhas de outro produto (o energético
        das outras doses) para a dose nova."""
        from src.controllers.cadastro_controller import CadastroController     # import tardio: evita ciclo de importação
        from src.controllers.opcoes_produto_controller import OpcoesProdutoController
        from src.core import opcoes_produto
        garrafa = self.por_id(garrafa_id)
        if garrafa is None or not garrafa["ativo"]:
            raise ErroNegocio("Garrafa não encontrada ou inativa.")
        if garrafa["casco_produto_id"]:
            raise ErroNegocio("Produto com casco vinculado não pode virar dose. Desvincule o casco antes.")
        if type(volume_ml) is not int or not 50 <= volume_ml <= 50_000:
            raise ErroNegocio("Informe quantos ml tem a garrafa (de 50 a 50.000).")
        if type(dose_ml) is not int or not 5 <= dose_ml <= volume_ml // 2:
            raise ErroNegocio("Informe quantos ml tem a dose (no mínimo 5 e no máximo metade da garrafa).")
        if type(preco_cent) is not int or preco_cent <= 0:
            raise ErroNegocio("Informe o preço da dose.")
        nome = (nome or "").strip() or f"DOSE {garrafa['nome']}"[:50]
        grupos = []
        if copiar_escolhas_de is not None:
            grupos = opcoes_produto.clonar(OpcoesProdutoController(self.banco).grupos(copiar_escolhas_de))
        unidade = self.banco.valor(
            "SELECT id FROM unidades WHERE abreviatura IN ('DS', 'DOSE', 'UN') "
            "ORDER BY CASE abreviatura WHEN 'DS' THEN 0 WHEN 'DOSE' THEN 1 ELSE 2 END LIMIT 1") or garrafa["unidade_id"]
        with self.banco.transacao():
            pid = CadastroController(self.banco).salvar("produtos", {
                "codigo": self.proximo_codigo(), "nome": nome, "subgrupo_id": garrafa["subgrupo_id"],
                "unidade_id": unidade, "preco_cent": fmt.fmt_num(preco_cent)})
            self.definir_composicao(pid, [(garrafa_id, fmt.arred_qtd(dose_ml / volume_ml))], operador_id)
            if grupos:
                OpcoesProdutoController(self.banco).salvar(pid, grupos, operador_id)
            self.banco.log("produto_dose", f"{nome}: {dose_ml} ml de {garrafa['nome']} ({volume_ml} ml, "
                                           f"{volume_ml // dose_ml} doses por garrafa)", operador_id)
        return pid

    def copiar_ficha(self, origem_id: int, destinos: list[int], composicao: bool = False, escolhas: bool = True,
                     operador_id: int | None = None) -> int:
        """Leva as escolhas (e, se pedido, a composição fixa) de um produto para outros, trocando o que eles tinham.
        É o que mantém todas as doses com as mesmas opções de energético sem cadastrar uma a uma. Tudo ou nada."""
        from src.controllers.opcoes_produto_controller import OpcoesProdutoController
        from src.core import opcoes_produto
        if self.por_id(origem_id) is None:
            raise ErroNegocio("Produto de origem não encontrado.")
        destinos = [int(d) for d in dict.fromkeys(destinos) if int(d) != origem_id]
        if not destinos:
            raise ErroNegocio("Escolha os produtos que vão receber a cópia.")
        if not composicao and not escolhas:
            raise ErroNegocio("Escolha o que copiar: as escolhas, a composição ou os dois.")
        opcoes = OpcoesProdutoController(self.banco)
        grupos = opcoes.grupos(origem_id)
        itens = [(c["insumo_id"], c["quantidade"]) for c in self.composicao(origem_id)]
        with self.banco.transacao():
            for destino in destinos:
                if self.por_id(destino) is None:
                    raise ErroNegocio("Um dos produtos de destino não existe mais.")
                if escolhas:
                    opcoes.salvar(destino, opcoes_produto.clonar(grupos), operador_id)
                if composicao:
                    self.definir_composicao(destino, itens, operador_id)
        return len(destinos)

    # ------------------------------------------------- cadastro rápido e embalagens (adega)
    def proximo_codigo(self) -> str:
        """O próximo código livre: o maior código numérico + 1 (até 999.999, para não contar um código de barras usado como
        código), pulando os códigos especiais do caixa em uso (comissão, saída)."""
        reservados = {codigo_especial(self.banco, c) for c in CODIGOS_ESPECIAIS}
        maior = max((int(c) for (c,) in self.banco.todos("SELECT codigo FROM produtos") if c.isdigit() and int(c) < 1_000_000),
                    default=0)
        n = maior + 1
        while str(n) in reservados:
            n += 1
        return str(n)

    def _codigo_de_barras_livre(self, cbarra: str) -> None:
        existente = self.buscar_codigo(cbarra, apenas_venda=False)
        if existente:
            raise ErroNegocio(f"O código {cbarra} já é do produto '{existente['nome']}'.")

    def cadastrar_rapido(self, cbarra: str, nome: str, preco_cent: int, subgrupo_id: int, estoque: float | None = None,
                         operador_id: int | None = None, preco_gelada_cent: int = 0, custo_cent: int = 0,
                         ncm: str = "") -> dict:
        """Produto novo direto do caixa, pelo código de barras que o leitor passou: só nome, preço e categoria e, se
        informada, a quantidade em estoque (aí ele já passa a controlar estoque). `preco_gelada_cent` > 0 cadastra também o
        preço gelada (o caixa passa a perguntar a temperatura). `custo_cent` > 0 grava o preço de custo (só vale para
        gerente; para os outros o cadastro descarta, como no cadastro completo). `ncm` é opcional.
        O código interno é o próximo livre."""
        from src.controllers.cadastro_controller import CadastroController     # import tardio: evita ciclo de importação
        from src.controllers.estoque_controller import EstoqueController
        cbarra = (cbarra or "").strip()
        if cbarra:
            self._codigo_de_barras_livre(cbarra)
        if preco_cent <= 0:
            raise ErroNegocio("Informe o preço de venda.")
        if preco_gelada_cent < 0:
            raise ErroNegocio("O preço gelada não pode ser negativo.")
        if custo_cent < 0:
            raise ErroNegocio("O preço de custo não pode ser negativo.")
        unidade = (self.banco.valor("SELECT id FROM unidades WHERE abreviatura = 'UN'")
                   or self.banco.valor("SELECT MIN(id) FROM unidades"))
        with self.banco.transacao():
            pid = CadastroController(self.banco).salvar("produtos", {
                "codigo": self.proximo_codigo(), "nome": nome, "subgrupo_id": subgrupo_id, "unidade_id": unidade,
                "preco_cent": fmt.fmt_num(preco_cent), "preco_gelada_cent": fmt.fmt_num(preco_gelada_cent),
                "cbarra": cbarra or None, "cobrar_servico": "N",
                **({"custo_medio_cent": fmt.fmt_num(custo_cent)} if custo_cent else {}),
                **({"ncm": ncm} if ncm else {})})
            if estoque is not None:
                EstoqueController(self.banco, operador_id).registrar_rapido(pid, "contagem", estoque)
            self.banco.log("produto_cadastro_rapido", f"{nome} {cbarra}".strip(), operador_id)
        return self.por_id(pid)

    def criar_embalagem(self, unitario_id: int, quantidade: float, nome: str, preco_cent: int, cbarra: str | None = None,
                        operador_id: int | None = None) -> int:
        """Fardo ou caixa fechada de um produto (12 latas, 24 long necks): um produto novo, com preço e código de barras
        próprios, cuja venda baixa `quantidade` unidades do produto no estoque (pela composição). O produto unitário passa a
        controlar estoque, se ainda não controlava."""
        from src.controllers.cadastro_controller import CadastroController     # import tardio: evita ciclo de importação
        u = self.por_id(unitario_id)
        if u is None:
            raise ErroNegocio("Produto não encontrado.")
        if u["casco_produto_id"]:
            raise ErroNegocio("Produto com casco vinculado não pode participar de fardo. "
                              "Desvincule o casco no cadastro antes de continuar.")
        if quantidade != int(quantidade) or not 2 <= quantidade <= 999:
            raise ErroNegocio("Informe quantas unidades vêm no fardo ou na caixa (de 2 a 999).")
        if preco_cent <= 0:
            raise ErroNegocio("Informe o preço do fardo ou da caixa.")
        cbarra = (cbarra or "").strip() or None
        if cbarra:
            self._codigo_de_barras_livre(cbarra)
        unidade = self.banco.valor(
            "SELECT id FROM unidades WHERE abreviatura IN ('FD', 'CX', 'PCT') "
            "ORDER BY CASE abreviatura WHEN 'FD' THEN 0 WHEN 'CX' THEN 1 ELSE 2 END LIMIT 1") or u["unidade_id"]
        with self.banco.transacao():
            if not u["controla_estoque"]:
                self.banco.executar("UPDATE produtos SET controla_estoque = 1 WHERE id = ?", (unitario_id,))
                self.banco.log("estoque_controle_ligado", u["nome"], operador_id)
            pid = CadastroController(self.banco).salvar("produtos", {
                "codigo": self.proximo_codigo(), "nome": nome, "subgrupo_id": u["subgrupo_id"], "unidade_id": unidade,
                "preco_cent": fmt.fmt_num(preco_cent), "cbarra": cbarra, "cobrar_servico": "N"})
            self.incluir_composicao(pid, unitario_id, int(quantidade))
            self.banco.log("produto_embalagem", f"{nome}: {int(quantidade)} x {u['nome']}", operador_id)
        return pid

    def preco_avulso(self, itens: list[tuple[int, float]]) -> int:
        """Quanto os itens do combo custariam comprados separados, no preço de agora (sem atacado)."""
        total = 0
        for produto_id, quantidade in itens:
            p = self.por_id(produto_id)
            if p is not None:
                total += fmt.mult_cent(self.preco_vigente(p), quantidade)
        return total

    def criar_combo(self, nome: str, preco_cent: int, itens: list[tuple[int, float]], cbarra: str | None = None,
                    operador_id: int | None = None) -> int:
        """Combo com preço fixo (balde com 6 cervejas, kit churrasco): um produto novo cuja venda baixa cada item pela
        composição. Os itens do combo não ganham atacado nem promoção e não contam para atingir o atacado dos avulsos,
        porque a linha vendida é a do combo. Itens que ainda não controlam estoque passam a controlar."""
        from src.controllers.cadastro_controller import CadastroController     # import tardio: evita ciclo de importação
        nome = (nome or "").strip()
        if not nome:
            raise ErroNegocio("Informe o nome do combo.")
        if type(preco_cent) is not int or preco_cent <= 0:
            raise ErroNegocio("Informe o preço do combo.")
        if not itens:
            raise ErroNegocio("Inclua os produtos do combo.")
        vistos, limpos = set(), []
        for produto_id, quantidade in itens:
            p = self.por_id(produto_id)
            if p is None or not p["ativo"]:
                raise ErroNegocio("Produto do combo não encontrado ou inativo.")
            if produto_id in vistos:
                raise ErroNegocio(f"'{p['nome']}' aparece duas vezes no combo: some as quantidades numa linha só.")
            vistos.add(produto_id)
            if p["casco_produto_id"]:
                raise ErroNegocio(f"'{p['nome']}' tem casco vinculado e não pode entrar em combo.")
            try:
                quantidade = fmt.validar_qtd(quantidade)
            except ValueError as exc:
                raise ErroNegocio(str(exc).capitalize() + ".") from None
            if quantidade <= 0 or (not p["aceita_decimal"] and quantidade != int(quantidade)):
                raise ErroNegocio(f"Quantidade inválida para '{p['nome']}'.")
            limpos.append((p, quantidade))
        if len(limpos) == 1 and limpos[0][1] < 2:
            raise ErroNegocio("Um combo precisa de pelo menos 2 unidades no total.")
        cbarra = (cbarra or "").strip() or None
        if cbarra:
            self._codigo_de_barras_livre(cbarra)
        primeiro = limpos[0][0]
        unidade = self.banco.valor(
            "SELECT id FROM unidades WHERE abreviatura IN ('CB', 'KIT', 'UN') "
            "ORDER BY CASE abreviatura WHEN 'CB' THEN 0 WHEN 'KIT' THEN 1 ELSE 2 END LIMIT 1") or primeiro["unidade_id"]
        with self.banco.transacao():
            for p, _ in limpos:
                if not p["controla_estoque"] and not self.composicao(p["id"]):
                    self.banco.executar("UPDATE produtos SET controla_estoque = 1 WHERE id = ?", (p["id"],))
                    self.banco.log("estoque_controle_ligado", p["nome"], operador_id)
            pid = CadastroController(self.banco).salvar("produtos", {
                "codigo": self.proximo_codigo(), "nome": nome, "subgrupo_id": primeiro["subgrupo_id"],
                "unidade_id": unidade, "preco_cent": fmt.fmt_num(preco_cent), "cbarra": cbarra, "cobrar_servico": "N"})
            for p, quantidade in limpos:
                self.incluir_composicao(pid, p["id"], quantidade)
            self.banco.log("produto_combo", f"{nome}: " + ", ".join(f"{fmt.fmt_qtd(q)} x {p['nome']}" for p, q in limpos),
                           operador_id)
        return pid

    def embalagem(self, produto_id: int) -> dict | None:
        """{"unitario_id", "unitario", "unidade", "quantidade"} quando o produto é um fardo/caixa fechada: não controla estoque e
        é feito de N (inteiro, 2 ou mais) unidades de um único produto que controla. O estoque de um fardo fica nas unidades."""
        p = self.por_id(produto_id)
        if p is None or p["controla_estoque"]:
            return None
        comps = self.banco.todos(
            """SELECT c.insumo_id, c.quantidade, p.nome, p.controla_estoque, u.abreviatura
               FROM composicoes c JOIN produtos p ON p.id = c.insumo_id JOIN unidades u ON u.id = p.unidade_id
               WHERE c.produto_id = ?""", (produto_id,))
        if len(comps) != 1:
            return None
        c = comps[0]
        if not c["controla_estoque"] or c["quantidade"] < 2 or c["quantidade"] != int(c["quantidade"]):
            return None
        return {"unitario_id": c["insumo_id"], "unitario": c["nome"], "unidade": c["abreviatura"],
                "quantidade": int(c["quantidade"])}
