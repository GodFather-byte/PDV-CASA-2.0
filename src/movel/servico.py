"""Liga e desliga a venda no celular junto com o programa, e confere de tempos em tempos o Pix que ficou aberto num aparelho."""
from __future__ import annotations

import logging
import sqlite3
import time

from src.controllers.acesso_controller import AcessoController
from src.core import edicao
from src.core.erros import ErroNegocio
from src.database.conexao import BancoDados
from src.movel.servidor import EDICOES, ServidorMovel
from src.movel.vendas import VendasMovel
from src.porteiro.servico import ips_da_rede, porta_configurada
from src.totem.servico import ServicoTotem

PORTA_PADRAO = 8768
VARRER_A_CADA = 15
log = logging.getLogger("pdv.movel")


def existe() -> bool:
    return edicao.atual().chave in EDICOES


def configurar(banco, ativo: bool, porta, autor_id: int) -> None:
    if not existe():
        raise ErroNegocio("A venda no celular existe no Will Adega.")
    if banco.remoto:
        raise ErroNegocio("Configure a venda no celular no caixa principal.")
    acesso = AcessoController(banco)
    acesso.exigir(acesso.operador(autor_id), "cfg_configuracoes")
    numero = porta_configurada(porta, PORTA_PADRAO)
    if numero is None:
        raise ErroNegocio("Porta de 1024 a 65535.")
    with banco.transacao():
        banco.cfg_set("movel_porta", str(numero))
        banco.cfg_set("movel_ativo", "S" if ativo else "N")
        banco.log("movel_config", "Venda no celular " + ("ligada" if ativo else "desligada"), autor_id)


def urls(porta: int) -> list[str]:
    return [f"http://{ip}:{porta}/vender/" for ip in (ips_da_rede() or ["127.0.0.1"])]


class ServicoMovel(ServicoTotem):
    def __init__(self, caminho_banco, intervalo=2, host="0.0.0.0"):
        super().__init__(caminho_banco, intervalo, host)
        self.erro = None
        self._varrido = 0.0

    def _sincronizar(self):
        con = sqlite3.connect(self.caminho, timeout=5)
        try:
            cfg = dict(con.execute("SELECT chave, valor FROM config WHERE chave IN ('movel_ativo','movel_porta')"))
        finally:
            con.close()
        porta = porta_configurada(cfg.get("movel_porta"), PORTA_PADRAO)
        ligado = existe() and cfg.get("movel_ativo") == "S" and porta is not None
        with self._lock:
            if self._parar.is_set() or not ligado:
                self._desligar()
            elif not (self._servidor and self._servidor.ativo and self._servidor.porta == porta):
                self._desligar()
                try:
                    servidor = ServidorMovel(self.caminho, porta, self.host)
                    servidor.iniciar()
                    self._servidor, self.erro = servidor, None
                except OSError:
                    self.erro = f"A porta {porta} não abriu; confira se já está em uso."
                    log.warning("Venda no celular: %s", self.erro)
            servidor = self._servidor
        if servidor and time.monotonic() - self._varrido >= VARRER_A_CADA:
            self._varrido = time.monotonic()
            self._varrer(servidor)

    def _varrer(self, servidor) -> None:
        banco = BancoDados(self.caminho, semear=False)
        try:
            VendasMovel(banco, 0, servidor.provedor, servidor.trava).varrer()
        except Exception:  # noqa: BLE001 - o serviço continua no ar; a próxima volta tenta de novo
            log.exception("A conferência do Pix dos celulares falhou.")
        finally:
            banco.fechar()
