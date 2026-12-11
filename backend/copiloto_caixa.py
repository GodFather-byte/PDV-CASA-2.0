"""O que o copiloto consulta das vendas e do caixa: hora a hora com os produtos, cupom por cupom, tudo o que vendeu,
turno aberto, fechamentos, sangrias e comandas abertas.

- Só leitura. As vendas são as que o caixa manda ao painel do dono (`painel_vendas`); o turno, os fechamentos, as
  sangrias e as comandas vêm do último retrato de cada caixa.
- "Hoje" é o dia de trabalho da loja: antes da hora de virada (padrão 6h) ainda vale o dia anterior, como no caixa.
- A hora de uma venda é a do fechamento (pagamento). O item não tem hora própria na nuvem.
- As respostas já vão prontas para ler (R$ com vírgula, "6 x SKOL: R$ 24,00") e cabem na conversa: lista grande é
  encurtada aqui, com o aviso do que ficou de fora, em vez de ser cortada no meio pelo limite da conversa.
"""
from __future__ import annotations

import json
import re
import unicodedata
from datetime import date, datetime, timedelta

from backend import setores

LIMITE_TEXTO = 24_000        # o resultado vai inteiro para o modelo; a conversa corta em 30 mil caracteres
VIRADA_PADRAO = 6
MAX_DIAS = 62
POR_PAGINA = 20              # vendas por página em listar_vendas
ITENS_POR_VENDA = 12         # numa lista de vendas; uma venda sozinha mostra todos
LINHAS_NA_RESPOSTA = 240     # linhas de produto que o modelo consegue repetir numa resposta sem estourar o tamanho dela
DIAS_SEMANA = ("segunda-feira", "terça-feira", "quarta-feira", "quinta-feira", "sexta-feira", "sábado", "domingo")
SEM_VENDAS = ("Nenhuma venda chegou à nuvem nesse período (o painel do dono precisa estar ligado no caixa para as "
              "vendas subirem).")


# ------------------------------------------------------------------ texto
def norm(texto) -> str:
    t = unicodedata.normalize("NFKD", str(texto or "")).encode("ascii", "ignore").decode().lower()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", t).split())


def reais(cent) -> str:
    try:
        cent = int(cent or 0)
    except (TypeError, ValueError):
        cent = 0
    sinal = "-" if cent < 0 else ""
    inteiro, resto = divmod(abs(cent), 100)
    return f"{sinal}R$ {inteiro:,}".replace(",", ".") + f",{resto:02d}"


def qtd(valor) -> str:
    try:
        n = float(valor or 0)
    except (TypeError, ValueError):
        n = 0.0
    return (f"{n:.4f}".rstrip("0").rstrip(".") or "0").replace(".", ",")


def _i(valor) -> int:
    try:
        return int(valor or 0)
    except (TypeError, ValueError):
        return 0


def _medida(quantidade, unidade) -> str:
    un = str(unidade or "").strip().upper()
    return qtd(quantidade) + (f" {un}" if un and un not in ("UN", "UND", "UNID") else "")


def _linha_item(nome, quantidade, unidade, valor_cent) -> str:
    return f"{_medida(quantidade, unidade)} x {str(nome or 'Sem nome')[:60]}: {reais(valor_cent)}"


def _cabe(dados) -> bool:
    return len(json.dumps(dados, ensure_ascii=False, default=str)) <= LIMITE_TEXTO


# ------------------------------------------------------------------ o dia da loja e o período
def _agora() -> datetime:
    return datetime.now()


def _retratos(loja) -> list[tuple]:
    """O último retrato de cada caixa. Lido uma vez por consulta: a `loja` é criada de novo a cada ferramenta chamada."""
    guardado = getattr(loja, "_retratos_dos_caixas", None)
    if guardado is None:
        from backend.painel import _ler_caixas
        guardado = _ler_caixas(loja.db, loja.chave)
        loja._retratos_dos_caixas = guardado
    return guardado


def virada(loja) -> int:
    """Hora em que o dia da loja vira (0 a 23), do retrato mais recente; 6h enquanto a loja não mandou nenhum."""
    from backend.painel import _mais_recente
    dados, _, _ = _mais_recente(_retratos(loja))
    try:
        hora = int(dados.get("virada_dia_hora"))
    except (TypeError, ValueError):
        hora = VIRADA_PADRAO
    return min(max(hora, 0), 23)


def dia_da_loja(loja) -> date:
    """O dia de trabalho de agora: de madrugada, antes da virada, ainda é o dia anterior (igual ao caixa)."""
    return (_agora() - timedelta(hours=virada(loja))).date()


def contexto_do_dia(loja) -> str:
    """Uma frase para as instruções do modelo: qual é o "hoje" da loja."""
    dia, hora = dia_da_loja(loja), virada(loja)
    return (f"O dia de trabalho da loja agora é {dia.isoformat()} ({DIAS_SEMANA[dia.weekday()]}) e vira às {hora:02d}h: "
            "venda de madrugada, antes dessa hora, entra no dia anterior. Nas ferramentas, 'hoje' e 'ontem' seguem "
            "esse dia.")


def periodo(loja, de="", ate="", maximo: int = MAX_DIAS) -> tuple[date, date]:
    """Datas AAAA-MM-DD, 'hoje' ou 'ontem'. Sem nada, o dia de trabalho da loja; só `de`, um dia só."""
    hoje = dia_da_loja(loja)

    def ler(texto, padrao: date) -> date:
        palavra = norm(texto)
        if not palavra:
            return padrao
        if palavra == "hoje":
            return hoje
        if palavra == "ontem":
            return hoje - timedelta(days=1)
        try:
            return date.fromisoformat(str(texto).strip()[:10])
        except ValueError:
            raise ValueError("Datas no formato AAAA-MM-DD (ou 'hoje' e 'ontem').") from None

    inicio = ler(de, hoje)
    fim = ler(ate, inicio)
    if fim < inicio:
        inicio, fim = fim, inicio
    if (fim - inicio).days > maximo:
        raise ValueError(f"Consulte no máximo {maximo} dias por vez.")
    return inicio, fim


def _rotulo(inicio: date, fim: date) -> str:
    return inicio.isoformat() if inicio == fim else f"{inicio.isoformat()} a {fim.isoformat()}"


def _hora_pedida(valor, nome: str) -> int | None:
    """Aceita 22, "22", "22h" e "22:00"."""
    if valor is None or valor == "":
        return None
    achado = re.match(r"\s*(\d{1,2})", str(valor))
    if not achado or not 0 <= int(achado.group(1)) <= 23:
        raise ValueError(f"{nome}: informe a hora de 0 a 23.")
    return int(achado.group(1))


def _na_faixa(hora: int | None, de: int | None, ate: int | None) -> bool:
    if de is None and ate is None:
        return True
    if hora is None:
        return False
    de = 0 if de is None else de
    ate = 23 if ate is None else ate
    return de <= hora <= ate if de <= ate else (hora >= de or hora <= ate)      # 22 a 2 atravessa a meia-noite


# ------------------------------------------------------------------ vendas guardadas na nuvem
def _vendas(loja, inicio: date, fim: date) -> list[dict]:
    from backend.gestao_painel import _vendas as vendas_do_periodo
    return vendas_do_periodo(loja.db, loja.chave, inicio, fim)


def _hora(venda: dict) -> int | None:
    try:
        return int(str(venda.get("fechada_em") or "")[11:13])
    except ValueError:
        return None


def _itens(venda: dict, cancelados: bool = False):
    for item in venda.get("itens") or []:
        if isinstance(item, dict) and bool(_i(item.get("cancelado"))) == cancelados:
            yield item


def _casa(item: dict, palavras: list[str]) -> bool:
    if not palavras:
        return True
    alvo = norm(f"{item.get('nome') or ''} {item.get('codigo') or ''}")
    return all(p in alvo for p in palavras)


def _frescor(loja, fim: date) -> dict:
    """Até quando a nuvem está em dia, para o período que inclui o dia de hoje da loja. O caixa manda o retrato junto
    com as vendas que faltavam: o que foi fechado até a hora do retrato já chegou."""
    from backend.painel import _mais_recente
    pares = _retratos(loja)
    if not pares or fim < dia_da_loja(loja):
        return {}
    _, momento, _ = _mais_recente(pares)
    return {"dados_ate": str(momento or "")[:16]} if momento else {}


def resumo_vendas(loja, de: str = "", ate: str = "") -> dict:
    from backend import painel_devolucoes
    from backend.gestao_painel import _agregar
    try:
        inicio, fim = periodo(loja, de, ate)
    except ValueError as e:
        return {"erro": str(e)}
    vendas = _vendas(loja, inicio, fim)
    a = _agregar(vendas)
    fechadas = [v for v in vendas if v.get("status") == "fechada"]
    saida = {
        "periodo": _rotulo(inicio, fim), "vendas_fechadas": a["fechadas"], "faturamento": reais(a["faturamento_cent"]),
        "ticket_medio": reais(a["ticket_medio_cent"]), "descontos": reais(a["desconto_cent"]),
        "canceladas": a["canceladas"],
        "canceladas_valor": reais(sum(_i(v.get("total_cent")) for v in vendas if v.get("status") == "cancelada")),
        "formas_pagamento": [{"forma": f["tipo"], "valor": reais(f["valor_cent"]), "vezes": f["vezes"]}
                             for f in a["formas"]],
        "operadores": [{"operador": o["operador"], "vendas": o["vendas"], "faturamento": reais(o["faturamento_cent"]),
                        "ticket_medio": reais(round(o["faturamento_cent"] / o["vendas"]) if o["vendas"] else 0),
                        "descontos": reais(o["desconto_cent"])} for o in a["operadores"]],
        "categorias": [{"categoria": c["categoria"], "quantidade": qtd(c["quantidade"]), "valor": reais(c["valor_cent"])}
                       for c in a["categorias"][:15]],
        "mais_vendidos": [{"produto": p["nome"], "quantidade": qtd(p["quantidade"]), "valor": reais(p["valor_cent"])}
                          for p in a["produtos"][:15]],
        # Cozinha (lanches, porções) x setor principal (a adega); vazio em loja sem cozinha ou com caixa antigo.
        "setores": [{"setor": s["nome"], "itens": qtd(s["quantidade"]), "valor": reais(s["valor_cent"])}
                    for s in setores.por_setor(fechadas)],
        "produtos_diferentes": len(a["produtos"]),
    }
    for campo, nome in (("servico_cent", "servico"), ("taxa_cent", "taxa_de_entrega"), ("acrescimo_cent", "acrescimos")):
        soma = sum(_i(v.get(campo)) for v in fechadas)
        if soma:
            saida[nome] = reais(soma)
    try:
        devolvido = painel_devolucoes.resumo(loja.db, loja.chave, inicio.isoformat(), fim.isoformat())
    except (KeyError, TypeError, ValueError):
        devolvido = {"quantidade": 0, "valor_cent": 0}
    if devolvido["quantidade"]:
        saida["devolucoes"] = {"quantidade": devolvido["quantidade"], "valor": reais(devolvido["valor_cent"])}
        saida["faturamento_liquido"] = reais(a["faturamento_cent"] - devolvido["valor_cent"])
    if inicio != fim:
        saida["por_dia"] = [{"dia": d["dia"], "vendas": d["vendas"], "faturamento": reais(d["faturamento_cent"])}
                            for d in a["por_dia"]]
    saida.update(_frescor(loja, fim))
    saida["aviso"] = "" if vendas else SEM_VENDAS
    return saida


def vendas_por_hora(loja, de: str = "", ate: str = "", hora_de=None, hora_ate=None, produto: str = "",
                    limite_produtos=0) -> dict:
    """Cada hora com as vendas fechadas nela e os produtos vendidos. Mais de um dia: a hora soma os dias."""
    try:
        inicio, fim = periodo(loja, de, ate)
        h_de, h_ate = _hora_pedida(hora_de, "hora_de"), _hora_pedida(hora_ate, "hora_ate")
    except ValueError as e:
        return {"erro": str(e)}
    palavras = norm(produto).split()
    vira = virada(loja)
    horas: dict[int, dict] = {}
    dias, total, quantas = set(), 0, 0
    for v in _vendas(loja, inicio, fim):
        hora = _hora(v)
        if v.get("status") != "fechada" or hora is None or not _na_faixa(hora, h_de, h_ate):
            continue
        itens = [i for i in _itens(v) if _casa(i, palavras)]
        if palavras and not itens:
            continue
        valor = sum(_i(i.get("total_cent")) for i in itens) if palavras else _i(v.get("total_cent"))
        bloco = horas.setdefault(hora, {"vendas": 0, "valor": 0, "produtos": {}})
        bloco["vendas"] += 1
        bloco["valor"] += valor
        total += valor
        quantas += 1
        dias.add(v.get("dia"))
        for i in itens:
            p = bloco["produtos"].setdefault((str(i.get("nome") or "Sem nome")[:60], str(i.get("unidade") or "")), [0.0, 0])
            p[0] += float(i.get("quantidade") or 0)
            p[1] += _i(i.get("total_cent"))
    ordem = sorted(horas, key=lambda h: (h - vira) % 24)          # começa na virada: a madrugada fica no fim

    def montar(limite: int) -> list[dict]:
        saida = []
        for h in ordem:
            bloco = horas[h]
            produtos = sorted(bloco["produtos"].items(), key=lambda kv: (-kv[1][1], -kv[1][0], kv[0][0]))
            linha = {"hora": f"{h:02d}h", "vendas": bloco["vendas"], "faturamento": reais(bloco["valor"]),
                     "produtos": [_linha_item(nome, q, un, valor) for (nome, un), (q, valor) in produtos[:limite]]}
            if len(produtos) > limite:
                resto = produtos[limite:]
                linha["outros"] = f"mais {len(resto)} produtos somando {reais(sum(valor for _, (_, valor) in resto))}"
            saida.append(linha)
        return saida

    # Sem limite pedido, sai tudo enquanto couber na resposta do modelo. Passando disso (semana ou mês inteiro), todas
    # as horas perdem o fim da lista por igual, em vez de as últimas horas ficarem sem nada.
    pedido = min(max(_i(limite_produtos), 1), 200) if _i(limite_produtos) > 0 else next(
        (n for n in (200, 60, 40, 30, 25, 20, 15, 12, 10, 8, 6, 5, 4)
         if sum(min(len(horas[h]["produtos"]), n) for h in ordem) <= LINHAS_NA_RESPOSTA), 3)
    resposta = {"periodo": _rotulo(inicio, fim), "dia_vira_as": f"{vira:02d}h", "dias_com_venda": len(dias),
                "vendas_fechadas": quantas, "faturamento": reais(total)}
    if palavras:
        resposta["so_o_produto"] = (f"'{produto}': vendas e faturamento contam só as vendas com esse produto e só o "
                                    "valor dele.")
    if ordem:
        pico = max(ordem, key=lambda h: (horas[h]["valor"], -((h - vira) % 24)))
        resposta["hora_mais_forte"] = f"{pico:02d}h: {reais(horas[pico]['valor'])} em {horas[pico]['vendas']} venda(s)"
    for limite in dict.fromkeys((pedido, 25, 15, 10, 6, 3)):
        if limite > pedido:
            continue
        resposta["horas"] = montar(limite)
        if _cabe(resposta):
            break
    resposta["observacao"] = ("A hora é a do fechamento (pagamento) da venda: 22h vai de 22:00 a 22:59. O faturamento "
                              "da hora é o total das vendas (com desconto, serviço e taxa); cada produto mostra o valor "
                              "dos itens." + (" Com mais de um dia no período, cada hora soma todos os dias."
                                              if inicio != fim else "")
                              + (" Onde aparece 'outros', a lista da hora foi encurtada para caber na resposta: peça "
                                 "só aquela hora (hora_de e hora_ate) ou um dia só para ver tudo."
                                 if any("outros" in h for h in resposta["horas"]) else ""))
    resposta.update(_frescor(loja, fim))
    resposta["aviso"] = "" if ordem else ("Nenhuma venda desse produto no período." if palavras else SEM_VENDAS)
    return resposta


def produtos_vendidos(loja, de: str = "", ate: str = "", termo: str = "", categoria: str = "", ordem: str = "",
                      limite=0) -> dict:
    """Tudo o que saiu no período, produto por produto, e o total de cada categoria."""
    try:
        inicio, fim = periodo(loja, de, ate)
    except ValueError as e:
        return {"erro": str(e)}
    palavras, grupo_pedido = norm(termo).split(), norm(categoria)
    produtos: dict[tuple, dict] = {}
    categorias: dict[str, list] = {}
    fechadas = 0
    for v in _vendas(loja, inicio, fim):
        if v.get("status") != "fechada":
            continue
        fechadas += 1
        for i in _itens(v):
            grupo = str(i.get("grupo") or "Sem categoria")[:40]
            if not _casa(i, palavras) or (grupo_pedido and grupo_pedido not in norm(grupo)):
                continue
            nome = str(i.get("nome") or "Sem nome")[:60]
            p = produtos.setdefault((str(i.get("codigo") or ""), nome), {
                "nome": nome, "grupo": grupo, "unidade": i.get("unidade"), "quantidade": 0.0, "valor_cent": 0})
            p["quantidade"] += float(i.get("quantidade") or 0)
            p["valor_cent"] += _i(i.get("total_cent"))
            c = categorias.setdefault(grupo, [0.0, 0])
            c[0] += float(i.get("quantidade") or 0)
            c[1] += _i(i.get("total_cent"))
    chaves = {"quantidade": lambda p: (-p["quantidade"], -p["valor_cent"], p["nome"]),
              "nome": lambda p: (p["nome"],)}
    lista = sorted(produtos.values(), key=chaves.get(norm(ordem), lambda p: (-p["valor_cent"], -p["quantidade"], p["nome"])))
    pedido = min(max(_i(limite) or 80, 1), 300)
    resposta = {
        "periodo": _rotulo(inicio, fim), "vendas_fechadas": fechadas, "produtos_diferentes": len(lista),
        "valor_dos_itens": reais(sum(p["valor_cent"] for p in lista)),
        "categorias": [{"categoria": nome, "quantidade": qtd(q), "valor": reais(valor)}
                       for nome, (q, valor) in sorted(categorias.items(), key=lambda kv: (-kv[1][1], kv[0]))[:40]],
    }
    for corte in dict.fromkeys((pedido, 200, 120, 80, 50, 30)):
        if corte > pedido:
            continue
        resposta["produtos"] = [{"produto": p["nome"], "quantidade": _medida(p["quantidade"], p["unidade"]),
                                 "valor": reais(p["valor_cent"]), "categoria": p["grupo"]} for p in lista[:corte]]
        if _cabe(resposta):
            break
    resposta["mostrando"] = len(resposta["produtos"])
    if resposta["mostrando"] < len(lista):
        resto = lista[resposta["mostrando"]:]
        resposta["fora_da_lista"] = (f"mais {len(resto)} produtos somando {reais(sum(p['valor_cent'] for p in resto))}. "
                                     "Filtre por termo ou categoria para ver os outros.")
    resposta.update(_frescor(loja, fim))
    resposta["aviso"] = "" if lista else ("Nenhum produto com esse filtro foi vendido no período."
                                          if (palavras or grupo_pedido) and fechadas else SEM_VENDAS)
    return resposta


def _pagamento(p: dict) -> str:
    valor, troco = _i(p.get("valor_cent")), _i(p.get("troco_cent"))
    texto = f"{str(p.get('tipo') or 'Sem forma')[:40]} {reais(valor - troco)}"
    return texto + (f" (recebeu {reais(valor)}, troco {reais(troco)})" if troco else "")


def _venda_publica(v: dict, itens_max: int) -> dict:
    itens = [_linha_item(i.get("nome"), i.get("quantidade"), i.get("unidade"), i.get("total_cent")) for i in _itens(v)]
    saida = {
        "cupom": v.get("cupom"), "dia": v.get("dia"), "hora": str(v.get("fechada_em") or "")[11:16],
        "situacao": v.get("status"), "operador": str(v.get("operador") or "")[:60],
        "onde": str(v.get("posicao_rotulo") or v.get("modalidade") or "")[:80], "total": reais(v.get("total_cent")),
        "pagamentos": [_pagamento(p) for p in v.get("pagamentos") or []], "itens": itens[:itens_max],
    }
    if len(itens) > itens_max:
        saida["itens_a_mais"] = len(itens) - itens_max
    for campo, nome in (("desconto_cent", "desconto"), ("servico_cent", "servico"), ("taxa_cent", "taxa_de_entrega"),
                        ("acrescimo_cent", "acrescimo")):
        if _i(v.get(campo)):
            saida[nome] = reais(v.get(campo))
    for campo, nome in (("garcom", "garcom"), ("motivo_cancelamento", "motivo_do_cancelamento"),
                        ("cancelada_por", "cancelada_por")):
        if v.get(campo):
            saida[nome] = str(v[campo])[:200]
    if _i(v.get("pessoas")) > 1:
        saida["pessoas"] = _i(v.get("pessoas"))
    cancelados = [_linha_item(i.get("nome"), i.get("quantidade"), i.get("unidade"), i.get("total_cent"))
                  for i in _itens(v, cancelados=True)]
    if cancelados:
        saida["itens_cancelados"] = cancelados[:itens_max]
    return saida


def listar_vendas(loja, de: str = "", ate: str = "", hora_de=None, hora_ate=None, operador: str = "", forma: str = "",
                  situacao: str = "", produto: str = "", cupom=None, com_desconto=False, valor_minimo_cent=0,
                  ordem: str = "", pagina=1) -> dict:
    """Venda por venda, com itens e pagamentos. Fechadas e canceladas, da mais recente para a mais antiga; `ordem`
    aceita também "antigas" e "maiores" (pelo total)."""
    try:
        inicio, fim = periodo(loja, de, ate)
        h_de, h_ate = _hora_pedida(hora_de, "hora_de"), _hora_pedida(hora_ate, "hora_ate")
    except ValueError as e:
        return {"erro": str(e)}
    situacao = norm(situacao)
    if situacao and situacao not in ("fechada", "cancelada"):
        return {"erro": "situacao: use fechada ou cancelada (ou deixe vazio para as duas)."}
    quem, pago_com, palavras, numero = norm(operador), norm(forma), norm(produto).split(), _i(cupom)
    achadas = []
    for v in _vendas(loja, inicio, fim):
        if v.get("status") not in ("fechada", "cancelada") or (situacao and v["status"] != situacao):
            continue
        if not _na_faixa(_hora(v), h_de, h_ate) or (numero and _i(v.get("cupom")) != numero):
            continue
        if quem and quem not in norm(v.get("operador")):
            continue
        if pago_com and not any(pago_com in norm(p.get("tipo")) for p in v.get("pagamentos") or []):
            continue
        if palavras and not any(_casa(i, palavras) for i in _itens(v)):
            continue
        if com_desconto and _i(v.get("desconto_cent")) <= 0:
            continue
        if _i(valor_minimo_cent) > 0 and _i(v.get("total_cent")) < _i(valor_minimo_cent):
            continue
        achadas.append(v)
    achadas.sort(key=lambda v: (str(v.get("fechada_em") or ""), _i(v.get("cupom"))), reverse=norm(ordem) != "antigas")
    if norm(ordem) == "maiores":
        achadas.sort(key=lambda v: -_i(v.get("total_cent")))          # empate fica da mais recente para a mais antiga
    paginas = max((len(achadas) + POR_PAGINA - 1) // POR_PAGINA, 1)
    pagina = min(max(_i(pagina) or 1, 1), paginas)
    fatia = achadas[(pagina - 1) * POR_PAGINA:pagina * POR_PAGINA]
    fechadas = [v for v in achadas if v["status"] == "fechada"]
    resposta = {"periodo": _rotulo(inicio, fim), "encontradas": len(achadas), "fechadas": len(fechadas),
                "canceladas": len(achadas) - len(fechadas),
                "soma_das_fechadas": reais(sum(_i(v.get("total_cent")) for v in fechadas)),
                "pagina": pagina, "paginas": paginas}
    for itens_max in ((200,) if len(fatia) <= 3 else ()) + (ITENS_POR_VENDA, 6, 3):
        resposta["vendas"] = [_venda_publica(v, itens_max) for v in fatia]
        if _cabe(resposta):
            break
    if any("itens_a_mais" in v for v in resposta["vendas"]):
        resposta["observacao"] = "Venda com 'itens_a_mais' foi encurtada: peça pelo número do cupom para ver todos os itens."
    resposta.update(_frescor(loja, fim))
    resposta["aviso"] = "" if achadas else "Nenhuma venda com esses filtros no período."
    return resposta


# ------------------------------------------------------------------ o caixa: turno aberto, fechamentos, sangrias, comandas
def _turno_publico(turno: dict, origem: str) -> dict:
    saida = {
        "numero": turno.get("turno_numero"), "operador": str(turno.get("operador") or "")[:60],
        "aberto_em": str(turno.get("aberto_em") or "")[:16], "valor_inicial": reais(turno.get("valor_inicial_cent")),
        "vendas_no_turno": _i(turno.get("tc")), "ticket_medio": reais(turno.get("tm_cent")),
        "recebido": reais(turno.get("recebido_cent")),
        "recebimentos": [{"forma": str(r.get("tipo") or "")[:40], "valor": reais(r.get("valor_cent"))}
                         for r in turno.get("recebimentos") or [] if isinstance(r, dict)],
        "sangrias": reais(turno.get("sangrias_cent")), "suprimentos": reais(turno.get("suprimentos_cent")),
        "cancelamentos": _i(turno.get("cancelamentos")),
    }
    # No fechamento o operador conta a gaveta sem ver quanto deveria ter. O copiloto aberto no caixa não entrega esse número.
    saida["esperado_na_gaveta"] = (
        "Não aparece no caixa: a contagem do fechamento é feita sem ver esse valor. O dono vê no painel, pelo celular."
        if origem == "caixa" else reais(turno.get("esperado_gaveta_cent")))
    return saida


def situacao_caixas(loja, origem: str = "") -> dict:
    from backend.painel import _caixa_publico, _comandas_publicas
    saida = []
    for linha, dados in _retratos(loja):
        publico = _caixa_publico(linha, dados)
        turno = publico["caixa"]
        item = {"caixa": publico["rotulo"], "terminal": linha.terminal, "computador": publico["computador"],
                "versao": dados.get("versao_programa") or "", "ultimo_contato": linha.recebido_em,
                "minutos_sem_contato": publico["atraso_min"], "entregas_pendentes": publico["entregas_pendentes"],
                "turno_aberto": bool(turno), "operador": (turno or {}).get("operador") or ""}
        comandas = _comandas_publicas(dados)
        if comandas:
            item["comandas_abertas"] = len(comandas)
        if turno:
            item["turno"] = _turno_publico(turno, origem)
        saida.append(item)
    if not saida:
        return {"erro": "Nenhum caixa desta loja mandou dados para a nuvem ainda."}
    return {"dia_da_loja": dia_da_loja(loja).isoformat(), "dia_vira_as": f"{virada(loja):02d}h", "caixas": saida}


def _resultado(cent: int) -> str:
    if cent == 0:
        return "R$ 0,00 (caixa conferido)"
    return f"falta de {reais(-cent)}" if cent < 0 else f"sobra de {reais(cent)}"


def fechamentos_e_sangrias(loja, de: str = "", ate: str = "") -> dict:
    """Turnos fechados e sangrias do período. Sem datas, os últimos 7 dias."""
    from backend.painel import _fechamentos_publicos, _rotulo_do_caixa, _sangrias_publicas
    try:
        if not norm(de) and not norm(ate):
            fim = dia_da_loja(loja)
            inicio = fim - timedelta(days=6)
        else:
            inicio, fim = periodo(loja, de, ate)
    except ValueError as e:
        return {"erro": str(e)}
    pares = _retratos(loja)
    if not pares:
        return {"erro": "Nenhum caixa desta loja mandou dados para a nuvem ainda."}
    a, b = inicio.isoformat(), fim.isoformat()
    varios = len(pares) > 1
    fechamentos, sangrias, com_lista = [], [], 0
    for linha, dados in pares:
        caixa = {"caixa": _rotulo_do_caixa(linha, dados)} if varios else {}
        fechados = _fechamentos_publicos(dados)
        com_lista += fechados is not None
        formas = {(_i(f.get("turno_numero")), str(f.get("fechado_em") or "")[:19]): f.get("formas")
                  for f in dados.get("fechamentos") or [] if isinstance(f, dict)}
        for f in fechados or []:
            if not a <= f["dia"] <= b:
                continue
            item = {"dia": f["dia"], **caixa, "turno": f["turno_numero"], "operador": f["operador"],
                    "aberto_em": f["aberto_em"][:16], "fechado_em": f["fechado_em"][:16],
                    "valor_inicial": reais(f["valor_inicial_cent"]), "contado_na_gaveta": reais(f["valor_final_cent"]),
                    "esperado_na_gaveta": reais(f["esperado_cent"]), "resultado": _resultado(f["resultado_cent"]),
                    "sangrias": reais(f["sangrias_cent"]), "suprimentos": reais(f["suprimentos_cent"])}
            conferidas = [{"forma": str(x.get("tipo") or "")[:40], "esperado": reais(x.get("esperado_cent")),
                           **({"informado": reais(x["informado_cent"])} if x.get("informado_cent") is not None else {}),
                           **({"diferenca": reais(x["diferenca_cent"])} if _i(x.get("diferenca_cent")) else {})}
                          for x in formas.get((f["turno_numero"], f["fechado_em"])) or [] if isinstance(x, dict)]
            if conferidas:
                item["formas_conferidas"] = conferidas
            fechamentos.append(item)
        for s in _sangrias_publicas(dados) or []:
            if a <= s["dia"] <= b:
                sangrias.append({"dia": s["dia"], "hora": s["criado_em"][11:16], **caixa, "valor": reais(s["valor_cent"]),
                                 "motivo": s["descricao"], "operador": s["operador"], "turno": s["turno_numero"],
                                 "_cent": s["valor_cent"]})
    fechamentos.sort(key=lambda f: (f["dia"], f["fechado_em"]))
    sangrias.sort(key=lambda s: (s["dia"], s["hora"]))
    total = sum(s.pop("_cent") for s in sangrias)
    resposta = {"periodo": _rotulo(inicio, fim), "fechamentos": fechamentos[-60:], "sangrias": sangrias[-120:],
                "total_das_sangrias": reais(total),
                "observacao": "Vêm do último retrato de cada caixa: cerca de 31 dias para trás. Sangria é retirada de "
                              "dinheiro da gaveta; o suprimento (entrada) só aparece somado no fechamento."}
    inteira = _cabe(resposta)
    while not _cabe(resposta) and (len(resposta["sangrias"]) > 10 or len(resposta["fechamentos"]) > 10):
        resposta["sangrias"] = resposta["sangrias"][len(resposta["sangrias"]) // 2:]
        resposta["fechamentos"] = resposta["fechamentos"][len(resposta["fechamentos"]) // 2:]
    if not inteira:
        resposta["observacao"] += " Lista encurtada para as mais recentes: peça um período menor para ver as outras."
    if not com_lista:
        resposta["aviso"] = "O caixa desta loja ainda não manda os fechamentos para a nuvem (programa antigo)."
    elif not fechamentos and not sangrias:
        resposta["aviso"] = "Nenhum turno fechado e nenhuma sangria nesse período."
    return resposta


def comandas_abertas(loja) -> dict:
    """Comandas e mesas abertas agora (bares e restaurantes), como estão no último retrato de cada caixa."""
    from backend.painel import _comandas_publicas, _rotulo_do_caixa
    pares = _retratos(loja)
    if not pares:
        return {"erro": "Nenhum caixa desta loja mandou dados para a nuvem ainda."}
    varios = len(pares) > 1
    saida, devido, com_lista = [], 0, 0
    for linha, dados in pares:
        lista = _comandas_publicas(dados)
        if lista is None:
            continue
        com_lista += 1
        for c in lista:
            devido += c["devido_cent"]
            item = {"onde": c["rotulo"] or str(c["numero"]), "tipo": "comanda" if c["comanda"] else "mesa",
                    "total": reais(c["total_cent"]), "pago": reais(c["pago_cent"]), "falta_pagar": reais(c["devido_cent"]),
                    "aberta_em": c["aberta_em"][:16], "aberta_ha": c["aberta_txt"], "situacao": c["situacao"],
                    "itens": [f"{qtd(i['quantidade'])} x {i['nome']}: {reais(i['total_cent'])}" for i in c["itens"]]}
            if c["garcom"]:
                item["garcom"] = c["garcom"]
            if c["pessoas"]:
                item["pessoas"] = c["pessoas"]
            if varios:
                item["caixa"] = _rotulo_do_caixa(linha, dados)
            saida.append(item)
    resposta = {"abertas": len(saida), "falta_pagar_no_total": reais(devido), "comandas": saida[:80],
                "observacao": "Cada comanda mostra até 8 itens; o total dela é o valor completo."}
    while not _cabe(resposta) and len(resposta["comandas"]) > 5:
        resposta["comandas"] = resposta["comandas"][:len(resposta["comandas"]) // 2]
        resposta["observacao"] = (f"Lista encurtada: aparecem {len(resposta['comandas'])} de {len(saida)}. "
                                  "Cada comanda mostra até 8 itens; o total dela é o valor completo.")
    if not com_lista:
        resposta["aviso"] = "Esta loja não trabalha com comandas ou mesas, ou o caixa é antigo e não manda essa lista."
    elif not saida:
        resposta["aviso"] = "Nenhuma comanda ou mesa aberta agora."
    return resposta
