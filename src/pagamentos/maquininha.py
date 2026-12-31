"""O que o caixa espera de uma maquininha integrada, sem saber de qual empresa ela é.

O caixa (`src/controllers/maquininha_controller.py` e `src/ui_qt/maquininha.py`) só conhece este contrato. Cada empresa é
um arquivo que o cumpre: hoje `mercadopago_point.py`; outra (Stone, por exemplo) entra em `provedor()` sem mexer no caixa.

Todo método que fala com a internet devolve uma `Resposta` e nunca levanta erro de rede. `situacao`:

- None: não deu para saber (sem internet, serviço fora). Nada muda no caixa: nem pago, nem cancelado.
- pendente: criada, ainda não chegou à maquininha;  na_maquininha: a maquininha está com o valor na tela.
- aprovado, recusado, cancelado, expirado, estornado: resultado final dito pela empresa.
- conferir: a empresa não sabe o resultado; quem decide é a tela (ou o papel) da maquininha.
- ocupada: a maquininha ainda está com outra cobrança (`ocupada_por`), esta não foi criada.
- erro: a empresa recusou o pedido (senha de acesso errada, maquininha de outra conta...), esta não foi criada.
"""
from __future__ import annotations

from dataclasses import dataclass, field

DEBITO, CREDITO, VALE, PIX = "debito", "credito", "vale", "pix"


@dataclass
class Resposta:
    situacao: str | None
    mensagem: str = ""
    provedor_id: str = ""
    referencia: str = ""                 # a que o caixa mandou, como a empresa a devolveu
    valor_cent: int | None = None        # o valor da cobrança dito pela empresa
    forma: str = ""                      # a forma usada de verdade (DEBITO, CREDITO, VALE, PIX)
    bandeira: str = ""
    saiu: bool = True                    # False = o pedido nem chegou a sair do computador (sem internet)
    conectou: bool = True                # False = ninguém respondeu do outro lado
    pediu_cancelar: bool = False         # a maquininha recebeu o pedido de cancelar, mas ainda não confirmou
    ocupada_por: str = ""
    dados: dict = field(default_factory=dict)


@dataclass
class Terminal:
    id: str
    nome: str
    integrado: bool                      # já obedece ao caixa (no Mercado Pago: modo PDV)


def provedor(nome: str, token: str):
    """A empresa pelo nome. Levanta ValueError se o nome não existe ou se falta a credencial."""
    from src.pagamentos.mercadopago_point import MercadoPagoPoint
    provedores = {"mercadopago": MercadoPagoPoint}
    if nome not in provedores:
        raise ValueError(f"Maquininha integrada desconhecida: {nome}.")
    return provedores[nome](token)
