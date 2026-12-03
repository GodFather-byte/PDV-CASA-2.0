"""Interfaces dos equipamentos do caixa: balança (F2, e automática em produto marcado 'Balança')
e gaveta de dinheiro (F11).

A gaveta é aberta pelo pulso ESC/POS da impressora térmica (conector RJ-11 da impressora),
que é o jeito padrão no varejo; veja `impressora_termica.py`. A balança lê o peso pela porta
serial (precisa do pyserial) no protocolo da Toledo Prix 3 Fit/Plus (P05: ENQ -> STX peso ETX),
testado com uma balança simulada; sem balança configurada, ou se ela não responder, cai no modo
manual (digitar o peso) com mensagem clara.
"""
from __future__ import annotations

from src.hardware.impressora_termica import ErroImpressao, ImpressoraTermica


class DispositivoIndisponivel(Exception):
    """O equipamento não está configurado ou o driver não está implementado."""


ENQ, STX, ETX = b"\x05", b"\x02", b"\x03"
# Toledo Prix 3 Fit/Plus sai de fábrica em 2400; o técnico pode ter deixado em 9600 ou 4800.
VELOCIDADES = (2400, 9600, 4800)
_velocidade_que_funcionou: dict[str, int] = {}      # por porta: evita testar as três a cada pesagem
AVISOS_DA_BALANCA = {
    "I": "O peso ainda está oscilando. Espere a balança parar e tente de novo.",
    "N": "A balança está com peso negativo. Tire tudo do prato e zere a balança.",
    "S": "Peso acima do limite da balança.",
}


class PesoInstavel(Exception):
    """A balança respondeu, mas o peso ainda não parou."""


def interpretar_peso(dado: bytes) -> float | None:
    """Peso em kg tirado da resposta da balança. Devolve None se não há resposta inteira. Levanta `PesoInstavel`
    para 'IIIII' e `DispositivoIndisponivel` para negativo ('NNNNN') e sobrecarga ('SSSSS').

    Formatos aceitos, todos começando em STX (as Toledo Prix mudam conforme o parâmetro C14):
    - P05/Prt3: STX + 5 ou 6 dígitos em gramas + ETX;
    - com vírgula ou ponto: STX + "00,485" ou "0.485" (já em kg);
    - Prt2/Prt5 e parecidos: o peso vem primeiro e depois seguem preço e total; vale o primeiro número."""
    import re
    achado = None
    for achado in re.finditer(rb"\x02\s*(\d{1,3}[.,]\d{3}|\d{5,6}|I{5,6}|N{5,6}|S{5,6})(?=[^0-9.,])", dado or b""):
        pass                                                   # fica com a última resposta inteira
    if achado is None:
        return None
    texto = achado.group(1).decode("ascii")
    if texto[0] == "I":
        raise PesoInstavel(AVISOS_DA_BALANCA["I"])
    if texto[0] in "NS":
        raise DispositivoIndisponivel(AVISOS_DA_BALANCA[texto[0]])
    if texto.isdigit():
        return int(texto) / 1000.0
    return float(texto.replace(",", "."))


class Balanca:
    """Balança de balcão ligada na serial (ou no cabo USB que vira porta COM). Toledo Prix 3 Fit/Plus: na balança, o
    parâmetro C14 tem de estar em P05A (ou Prt3 nas de visor LCD); o caixa pede o peso com ENQ."""

    TENTATIVAS = 4                    # peso oscilando: pergunta de novo algumas vezes antes de desistir

    def __init__(self, modelo: str = "Nenhuma", porta: str | None = None, abrir=None, esperar=None):
        self.modelo = modelo or "Nenhuma"
        self.porta = porta
        self._abrir, self._esperar = abrir, esperar

    @property
    def configurada(self) -> bool:
        return self.modelo != "Nenhuma" and bool(self.porta)

    def _perguntar(self, serial, velocidade: int) -> float | None:
        """Pede o peso nesta velocidade. None = a balança não respondeu nada que se entenda; o que chegou (se chegou
        algo) fica em `self.recebido` para o aviso mostrar."""
        import time
        esperar = self._esperar or time.sleep
        abrir = self._abrir or serial.Serial
        with abrir(self.porta, velocidade, timeout=0.6) as porta:
            # Balança em modo contínuo manda o peso sozinha: escuta um instante antes de perguntar.
            # Só na descoberta: depois que a velocidade é conhecida, a pesagem não espera por isso.
            sozinha = porta.read(64) if _velocidade_que_funcionou.get(self.porta) != velocidade else b""
            if sozinha:
                self.recebido[velocidade] = sozinha
                try:
                    peso = interpretar_peso(sozinha)
                except PesoInstavel:
                    peso = None
                if peso is not None:
                    return peso
            instavel = None
            for _ in range(self.TENTATIVAS):
                porta.reset_input_buffer()
                porta.write(ENQ)
                esperar(0.15)
                dado = porta.read(32)
                if dado:
                    self.recebido[velocidade] = dado
                try:
                    peso = interpretar_peso(dado)
                except PesoInstavel as erro:
                    instavel = erro
                    esperar(0.4)
                    continue
                if peso is not None or instavel is None:
                    return peso
            raise DispositivoIndisponivel(str(instavel))

    def _o_que_chegou(self) -> str:
        """Os bytes que a balança mandou, em hexadecimal, para o suporte descobrir o protocolo dela."""
        if not self.recebido:
            return " Nada chegou pela porta: cabo, porta COM ou a saída serial da balança desligada (C14)."
        partes = [f"{velocidade}: {dado[:24].hex(' ')}" for velocidade, dado in self.recebido.items()]
        return (" A balança mandou dados que o caixa não entendeu; fotografe esta mensagem para o suporte. "
                + " | ".join(partes))

    def ler_peso(self) -> float:
        """Peso em kg."""
        if not self.configurada:
            raise DispositivoIndisponivel("Balança não configurada ou sem porta COM definida.")
        try:
            import serial
        except ImportError:
            raise DispositivoIndisponivel("A balança precisa do pyserial instalado (pip install pyserial).") from None
        self.recebido: dict[int, bytes] = {}
        preferida = _velocidade_que_funcionou.get(self.porta)
        ordem = ([preferida] if preferida else []) + [v for v in VELOCIDADES if v != preferida]
        try:
            for velocidade in ordem:
                peso = self._perguntar(serial, velocidade)
                if peso is not None:
                    _velocidade_que_funcionou[self.porta] = velocidade
                    if peso <= 0:
                        raise DispositivoIndisponivel("A balança está marcando zero. Coloque o produto no prato.")
                    return peso
        except (serial.SerialException, OSError) as e:
            raise DispositivoIndisponivel(f"Não consegui abrir a porta {self.porta} da balança: {e}") from None
        _velocidade_que_funcionou.pop(self.porta, None)
        raise DispositivoIndisponivel(
            "A balança não respondeu. Confira o cabo, a porta COM e, na Prix 3 Fit, o parâmetro C14 em P05A."
            + self._o_que_chegou())


class Gaveta:
    """Gaveta de dinheiro. Abre pelo pulso da impressora térmica quando a impressora está
    configurada com 'gaveta ligada à impressora'; senão informa que deve ser aberta com a chave."""

    def __init__(self, instalada: bool = False, impressora: ImpressoraTermica | None = None):
        self.instalada = instalada
        self.impressora = impressora

    @property
    def automatica(self) -> bool:
        return bool(self.impressora and self.impressora.configurada and self.impressora.tem_gaveta)

    def abrir(self) -> None:
        if not self.instalada and not self.automatica:
            raise DispositivoIndisponivel("Nenhuma gaveta configurada (Configurações > Máquinas).")
        if not self.automatica:
            raise DispositivoIndisponivel(
                "A gaveta não está ligada à impressora térmica. Marque 'Gaveta ligada à impressora' em "
                "Configurações > Máquinas, ou abra com a chave.")
        try:
            self.impressora.abrir_gaveta()
        except ErroImpressao as e:
            raise DispositivoIndisponivel(str(e)) from e
