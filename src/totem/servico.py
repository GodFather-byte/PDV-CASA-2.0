"""Sobe e desce a página do autoatendimento no caixa principal do Will Restaurante."""
from __future__ import annotations

import logging
import sqlite3
import threading

from src.core import edicao
from src.core.erros import ErroNegocio
from src.controllers.acesso_controller import AcessoController
from src.porteiro.servico import ips_da_rede, porta_configurada
from src.totem.servidor import ServidorTotem

PORTA_PADRAO = 8767
log = logging.getLogger("pdv.totem")


def _nome_impressora(valor) -> str:
    nome = " ".join(str(valor or "").split())
    if len(nome) > 128:
        raise ErroNegocio("O nome da impressora é longo demais.")
    return nome


def configurar(banco, ativo, porta, operador_id, impressora, autor_id):
    if edicao.atual().chave != "willrestaurante":
        raise ErroNegocio("O autoatendimento existe só no Will Restaurante.")
    if banco.remoto:
        raise ErroNegocio("Configure o autoatendimento no caixa principal.")
    acesso = AcessoController(banco)
    if not banco.um("SELECT id FROM operadores WHERE id = ? AND ativo = 1", (autor_id,)):
        raise ErroNegocio("Operador inativo.")
    acesso.exigir(acesso.operador(autor_id), "cfg_configuracoes")
    porta = porta_configurada(porta, PORTA_PADRAO)
    if porta is None:
        raise ErroNegocio("Porta de 1024 a 65535.")
    if ativo and not banco.cfg_bool("usar_mesas", True):
        raise ErroNegocio("Ligue Mesas e comandas antes do autoatendimento.")
    if ativo and (type(operador_id) is not int or not banco.um(
            "SELECT id FROM operadores WHERE id = ? AND ativo = 1", (operador_id,))):
        raise ErroNegocio("Escolha um operador ativo para identificar os pedidos do totem.")
    impressora = _nome_impressora(impressora)
    with banco.transacao():
        banco.cfg_set("totem_porta", str(porta))
        banco.cfg_set("totem_operador_id", str(operador_id or ""))
        banco.cfg_set("totem_impressora", impressora)
        banco.cfg_set("totem_ativo", "S" if ativo else "N")
        banco.log("totem_config", "Configuração do autoatendimento atualizada", autor_id)


def ligado(cfg: dict) -> bool:
    try:
        operador = int(str(cfg.get("totem_operador_id") or "0").strip() or "0")
    except ValueError:
        operador = 0
    return (edicao.atual().chave == "willrestaurante" and cfg.get("totem_ativo") == "S"
            and cfg.get("usar_mesas") == "S" and operador > 0)


def urls(porta):
    return [f"http://{ip}:{porta}/totem/" for ip in (ips_da_rede() or ["127.0.0.1"])]


class ServicoTotem:
    def __init__(self, caminho_banco, intervalo=2, host="0.0.0.0"):
        if str(caminho_banco) == ":memory:":
            raise ErroNegocio("O autoatendimento precisa de banco em arquivo.")
        self.caminho, self.intervalo, self.host = caminho_banco, intervalo, host
        self.erro_totem = None
        self._parar = threading.Event()
        self._thread = None
        self._servidor = None
        self._lock = threading.Lock()

    @property
    def ativo(self):
        return bool(self._thread and self._thread.is_alive())

    def iniciar(self):
        if self.ativo:
            return
        self._parar.clear()
        self._thread = threading.Thread(target=self._laco, name="totem", daemon=True)
        self._thread.start()

    def parar(self, timeout=3):
        self._parar.set()
        if self._thread:
            self._thread.join(timeout)
        with self._lock:
            self._desligar()

    def _laco(self):
        try:
            while not self._parar.is_set():
                try:
                    self._sincronizar()
                except (sqlite3.Error, OSError):
                    self.erro_totem = "Não foi possível acessar o banco do autoatendimento."
                    log.warning("Autoatendimento: banco temporariamente indisponível.")
                self._parar.wait(self.intervalo)
        finally:
            with self._lock:
                self._desligar()

    def _desligar(self):
        servidor, self._servidor = self._servidor, None
        if servidor:
            servidor.parar()

    def _sincronizar(self):
        con = sqlite3.connect(self.caminho, timeout=5)
        try:
            cfg = dict(con.execute(
                "SELECT chave, valor FROM config WHERE chave IN "
                "('totem_ativo','totem_porta','totem_operador_id','usar_mesas')"))
        except sqlite3.Error:
            self.erro_totem = "Não foi possível ler a configuração do autoatendimento."
            return
        finally:
            con.close()
        porta = porta_configurada(cfg.get("totem_porta"), PORTA_PADRAO)
        with self._lock:
            if self._parar.is_set():
                self._desligar()
                return
            if not ligado(cfg) or porta is None:
                self._desligar()
                return
            if self._servidor and self._servidor.ativo and self._servidor.porta == porta:
                return
            self._desligar()
            try:
                servidor = ServidorTotem(self.caminho, porta, self.host)
                servidor.iniciar()
                self._servidor = servidor
                self.erro_totem = None
            except OSError:
                self.erro_totem = f"A porta {porta} não abriu; confira se já está em uso."
                log.warning("Autoatendimento: não foi possível abrir a porta %s.", porta)
