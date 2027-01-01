"""Mantém no ar, fora da tela, o servidor da loja (no caixa escolhido) e a conversa de cada caixa com ele."""
from __future__ import annotations

import logging
import random
import threading
from pathlib import Path

from src.controllers.acesso_controller import AcessoController
from src.core import edicao
from src.core.erros import ErroNegocio
from src.database.conexao import BancoDados
from src.loja import cofre
from src.loja.conversa import Conversa, ErroConversa, enviar
from src.loja.estoque import EDICOES, PAPEIS, papel
from src.loja.servidor import PORTA_PADRAO, ServidorDaLoja, procurar

log = logging.getLogger("pdv.loja")
RITMO, RITMO_FORA = 1.0, 8.0                 # segundos entre uma conversa e outra, e enquanto o servidor não responde
DESLIGADO = "desligado"


class _Estado:
    """O que a tela mostra. Lido da memória: nenhuma tela espera a rede para se desenhar."""

    def __init__(self):
        self.papel, self.ok, self.texto, self.endereco, self.servico = "", False, DESLIGADO, "", None


estado = _Estado()


def configurar(banco, novo_papel: str, senha: str, nome: str, endereco: str, autor_id: int) -> None:
    if edicao.atual().chave not in EDICOES:
        raise ErroNegocio("O servidor da loja existe no Will Adega.")
    if banco.remoto:
        raise ErroNegocio("Este caixa está ligado do jeito antigo, no banco do caixa principal. Desfaça essa ligação antes.")
    acesso = AcessoController(banco)
    acesso.exigir(acesso.operador(autor_id), "cfg_configuracoes")
    senha, novo_papel = " ".join((senha or "").split()), novo_papel if novo_papel in PAPEIS else ""
    if novo_papel and len(senha) < cofre.MINIMO_SENHA:
        raise ErroNegocio(f"A senha da ligação precisa de {cofre.MINIMO_SENHA} letras ou mais. Use Criar senha.")
    with banco.transacao():
        for chave, valor in (("loja_papel", novo_papel), ("loja_senha", senha), ("loja_nome", " ".join((nome or "").split())[:30]),
                             ("loja_endereco", (endereco or "").strip()[:60])):
            banco.cfg_set(chave, valor)
        banco.log("loja_config", {"servidor": "Este caixa é o servidor da loja", "caixa": "Este caixa fala com o servidor da loja"}.get(
            novo_papel, "Servidor da loja desligado"), autor_id)


class ServicoDaLoja:
    def __init__(self, caminho_banco, porta: int = PORTA_PADRAO, host: str = "0.0.0.0", ritmo: float = RITMO):
        if str(caminho_banco) == ":memory:":
            raise ErroNegocio("O servidor da loja precisa de banco em arquivo.")
        self.caminho, self.porta, self.host, self.ritmo = str(caminho_banco), porta, host, ritmo
        self.servidor: ServidorDaLoja | None = None
        self._parar, self._thread = threading.Event(), None
        self._endereco = ""

    @property
    def ativo(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def iniciar(self) -> None:
        if self.ativo:
            return
        self._parar.clear()
        estado.servico = self
        self._thread = threading.Thread(target=self._rodar, name="servidor-da-loja", daemon=True)
        self._thread.start()

    def parar(self, timeout: float = 8) -> None:
        self._parar.set()
        if self._thread:
            self._thread.join(timeout)
        if estado.servico is self:
            estado.servico, estado.papel, estado.ok, estado.texto = None, "", False, DESLIGADO

    def _rodar(self) -> None:
        banco, conversa, combinado = None, None, None
        try:
            while not self._parar.is_set():
                espera = self.ritmo
                try:
                    banco = banco or BancoDados(self.caminho, semear=False)
                    agora = (papel(banco), " ".join(banco.cfg("loja_senha").split()), banco.cfg("loja_endereco").strip())
                    if agora != combinado:
                        self._desligar_servidor()
                        conversa, combinado, self._endereco = None, agora, ""
                    estado.papel = agora[0]
                    if not agora[0]:
                        estado.ok, estado.texto = False, DESLIGADO
                        espera = 3.0
                    else:
                        if agora[0] == "servidor" and self.servidor is None:
                            self._ligar_servidor(agora[1])
                        conversa = conversa or Conversa(banco, self._falar)
                        self._senha, self._fixo = agora[1], agora[2]
                        conversa.volta()
                        estado.ok, estado.texto, estado.endereco = True, "ligado", self._endereco
                except (ErroConversa, ErroNegocio) as erro:
                    estado.ok, estado.texto = False, str(erro)
                    espera = RITMO_FORA if self.ritmo == RITMO else self.ritmo
                except Exception as erro:  # noqa: BLE001 - o caixa vende sem isto; a próxima volta tenta de novo, do começo
                    log.exception("A conversa com o servidor da loja falhou.")
                    estado.ok, estado.texto = False, f"Falhou: {type(erro).__name__}. Veja o log."
                    if banco is not None:
                        banco.fechar()
                    banco, conversa, espera = None, None, 15.0
                self._parar.wait(espera * random.uniform(0.9, 1.1))
        finally:
            self._desligar_servidor()
            if banco is not None:
                banco.fechar()

    def _falar(self, pedido: dict) -> dict:
        if self.servidor is not None:
            self._endereco = "127.0.0.1"
        elif not self._endereco:
            self._endereco = self._fixo or procurar(self._senha, self.porta) or ""
            if not self._endereco:
                raise ErroConversa("Não achei o servidor da loja na rede.")
        try:
            return enviar(self._endereco, self.servidor.porta if self.servidor else self.porta, self._senha, pedido)
        except ErroConversa:
            self._endereco = ""                  # o computador pode ter mudado de endereço: procura de novo
            raise

    def _ligar_servidor(self, senha: str) -> None:
        servidor = ServidorDaLoja(str(Path(self.caminho).resolve().parent / "servidor_da_loja.db"), senha, self.porta, self.host)
        try:
            servidor.iniciar()
        except OSError as erro:
            raise ErroConversa(f"A porta {self.porta} não abriu; veja se o programa está aberto duas vezes.") from erro
        self.servidor = servidor

    def _desligar_servidor(self) -> None:
        servidor, self.servidor = self.servidor, None
        if servidor is not None:
            servidor.parar()
