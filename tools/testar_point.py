"""Prova a integração da maquininha contra o Mercado Pago de verdade, com o dispositivo virtual de testes.

    MP_POINT_TOKEN_TESTE=... python -m tools.testar_point

Usa o mesmo código do caixa (`src/pagamentos/mercadopago_point.py`). Só aceita credencial de TESTE: a primeira order tem
de vir com número de teste (ORDTST...); senão ela é cancelada e nada mais roda. Não imprime a credencial.
No GitHub roda pelo workflow "Maquininha virtual" (segredo MP_POINT_TOKEN_TESTE), porque a credencial não deve passar por
chat nem por arquivo. Documentação: https://www.mercadopago.com.br/developers/pt/docs/mp-point/integration-test
"""
from __future__ import annotations

import os
import sys
import time
import uuid

from src.pagamentos.maquininha import CREDITO, DEBITO, PIX, Resposta
from src.pagamentos.mercadopago_point import MercadoPagoPoint

VIRTUAL = "NEWLAND_N950__SBX0000001"
ESPERA_S = 60


class Parar(Exception):
    pass


def simular(point: MercadoPagoPoint, order: str, status: str, **extra) -> None:
    codigo, dados, falha = point._chamar("post", f"/v1/orders/{order}/events", json={"status": status, **extra})
    if falha is not None or codigo >= 400:
        raise Parar(f"a simulação de '{status}' foi recusada (HTTP {codigo}): {falha.mensagem if falha else dados}")


def esperar(point: MercadoPagoPoint, order: str, situacao: str) -> Resposta:
    limite = time.monotonic() + ESPERA_S
    while True:
        r = point.consultar(order)
        if r.situacao == situacao:
            return r
        if time.monotonic() > limite:
            raise Parar(f"esperava '{situacao}' e ficou em '{r.situacao}' ({r.mensagem})")
        time.sleep(2)


def nova(point: MercadoPagoPoint, valor: int, forma: str) -> tuple[Resposta, str]:
    referencia = str(uuid.uuid4())
    r = point.criar(valor, referencia, VIRTUAL, forma, "WillPDV teste", 5, True)
    if r.situacao != "pendente" or not r.provedor_id:
        raise Parar(f"não criou a cobrança: {r.situacao} {r.mensagem}")
    if not r.provedor_id.startswith("ORDTST"):
        point.cancelar(r.provedor_id)
        raise Parar("a credencial não é de teste: cancelei a cobrança e parei aqui.")
    return r, referencia


def conferir(certo: bool, texto: str) -> None:
    if not certo:
        raise Parar(texto)


def aprovada(point):
    for forma, tipo, extra in ((DEBITO, "debit_card", {"payment_method_id": "debvisa"}),
                               (CREDITO, "credit_card", {"payment_method_id": "visa", "installments": 1}), (PIX, "qr", {})):
        r, referencia = nova(point, 1234, forma)
        simular(point, r.provedor_id, "processed", payment_method_type=tipo, **extra)
        r = esperar(point, r.provedor_id, "aprovado")
        conferir((r.valor_cent, r.referencia) == (1234, referencia), f"valor ou referência não bateu: {r.valor_cent}")
        print(f"   {forma}: aprovada, R$ 12,34, forma devolvida '{r.forma}'")


def recusada(point):
    r, _ = nova(point, 800, DEBITO)
    simular(point, r.provedor_id, "failed", status_detail="insufficient_amount", payment_method_type="debit_card",
            payment_method_id="debvisa")
    print(f"   motivo mostrado ao caixa: {esperar(point, r.provedor_id, 'recusado').mensagem}")


def cancelada_e_expirada(point):
    r, _ = nova(point, 800, DEBITO)
    r = point.cancelar(r.provedor_id)
    print(f"   cancelar pelo caixa: {r.situacao}{' (pedido aceito)' if r.pediu_cancelar else ''}")
    if r.situacao != "cancelado":
        simular(point, r.provedor_id, "canceled")
        esperar(point, r.provedor_id, "cancelado")
    r, _ = nova(point, 800, DEBITO)
    simular(point, r.provedor_id, "expired")
    esperar(point, r.provedor_id, "expirado")


def precisa_conferir(point):
    r, _ = nova(point, 800, DEBITO)
    simular(point, r.provedor_id, "action_required")
    esperar(point, r.provedor_id, "conferir")


def estornada(point):
    r, _ = nova(point, 800, DEBITO)
    simular(point, r.provedor_id, "processed", payment_method_type="debit_card", payment_method_id="debvisa")
    esperar(point, r.provedor_id, "aprovado")
    feito = point.estornar(r.provedor_id)
    conferir(feito.situacao == "estornado", f"não estornou: {feito.situacao} {feito.mensagem}")
    conferir(point.estornar(r.provedor_id).situacao == "estornado", "pedir de novo não terminou em estornado")


def repetida_e_ocupada(point):
    r, referencia = nova(point, 800, DEBITO)
    outra = point.criar(800, referencia, VIRTUAL, DEBITO, "WillPDV teste", 5, True)
    conferir(outra.provedor_id in ("", r.provedor_id), "a mesma chave criou OUTRA cobrança")
    print(f"   mandar de novo com a mesma chave: {outra.situacao or 'sem resposta clara'}"
          f"{', a mesma cobrança' if outra.provedor_id else ''}")
    print(f"   procurar pela referência: {'achou' if point.procurar(referencia).provedor_id else 'não achou (vai para o operador)'}")
    ocupada = point.criar(900, str(uuid.uuid4()), VIRTUAL, DEBITO, "WillPDV teste", 5, True)
    print(f"   segunda cobrança com a maquininha ocupada: {ocupada.situacao}")
    if ocupada.situacao == "ocupada":
        conferir(ocupada.ocupada_por == r.provedor_id, "não disse qual cobrança ocupa a maquininha")
    for aberta in {r.provedor_id, ocupada.provedor_id} - {""}:
        if point.cancelar(aberta).situacao != "cancelado":
            simular(point, aberta, "canceled")


CENARIOS = (("Aprovada no débito, no crédito e no Pix", aprovada), ("Recusada", recusada),
            ("Cancelada e expirada", cancelada_e_expirada), ("Pede para conferir na maquininha", precisa_conferir),
            ("Estorno", estornada), ("Envio repetido e maquininha ocupada", repetida_e_ocupada))


def main() -> int:
    token = (os.environ.get("MP_POINT_TOKEN_TESTE") or "").strip()
    if not token:
        print("Falta a credencial de teste em MP_POINT_TOKEN_TESTE: nada foi testado.")
        return 0 if "--opcional" in sys.argv else 2
    point, falhas = MercadoPagoPoint(token), 0
    for nome, cenario in CENARIOS:
        print(nome)
        try:
            cenario(point)
            print("   ok")
        except Parar as erro:
            falhas += 1
            print(f"   FALHOU: {erro}")
            if "não é de teste" in str(erro):
                break
    print(f"{len(CENARIOS) - falhas} de {len(CENARIOS)} cenários passaram.")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
