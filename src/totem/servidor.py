"""HTTP local do autoatendimento: cardápio público, Pix e modo funcionário com a senha do operador."""
from __future__ import annotations

import json
import logging
import re
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from src.controllers.acesso_controller import AcessoController
from src.core import edicao
from src.core.erros import ErroNegocio, ErroPermissao
from src.database.conexao import BancoDados
from src.fiscal import nfce
from src.porteiro.servidor import Sessoes, _cookie
from src.totem.pedidos import PedidosTotem

log = logging.getLogger("pdv.totem")
MAX_CORPO = 80_000
_PEDIDO = re.compile(r"^/totem/api/pedido/(\d+)$")
_CANCELAR = re.compile(r"^/totem/api/pedido/(\d+)/cancelar$")
_FOTO = re.compile(r"^/totem/foto/(\d+)$")
ARQUIVOS = {
    "index.html": "text/html; charset=utf-8",
    "app.js": "text/javascript; charset=utf-8",
    "estilo.css": "text/css; charset=utf-8",
    "manifest.json": "application/manifest+json",
    "sw.js": "text/javascript; charset=utf-8",
    "icone-192.png": "image/png",
    "icone-512.png": "image/png",
}


def pasta_web():
    import sys
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "totem_web"
    return Path(__file__).resolve().parent / "web"


def resposta(status, dados, extras=None):
    return (status, [("Content-Type", "application/json; charset=utf-8"),
                     ("Cache-Control", "no-store")] + (extras or []),
            json.dumps(dados, ensure_ascii=False).encode())


def cookie(token="", apagar=False):
    return ("Set-Cookie",
            f"totem={token}; HttpOnly; SameSite=Strict; Path=/totem; Max-Age={0 if apagar else 43200}")


class _HTTP(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class ServidorTotem:
    SCRIPTS = "'self'"                                    # o que a página pode executar (Content-Security-Policy)

    def __init__(self, caminho_banco, porta=8767, host="0.0.0.0", provedor=None, enviador=None):
        self.caminho, self.porta, self.host = caminho_banco, porta, host
        self.provedor, self.enviador = provedor, enviador
        self.sessoes = Sessoes()
        self.operadores: dict[str, int] = {}
        self.trava = threading.RLock()
        self._httpd = self._thread = None

    @property
    def ativo(self):
        return bool(self._thread and self._thread.is_alive())

    def iniciar(self):
        if self.ativo:
            return
        self._httpd = _HTTP((self.host, self.porta), handler(self))
        self.porta = self._httpd.server_address[1]
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="totem-http", daemon=True)
        self._thread.start()

    def parar(self, timeout=3):
        httpd, thread = self._httpd, self._thread
        self._httpd = self._thread = None
        if httpd:
            httpd.shutdown()
            httpd.server_close()
        if thread:
            thread.join(timeout)

    def tratar(self, metodo, alvo, cabecalhos, corpo, ip):
        partes = urlsplit(alvo)
        caminho = unquote(partes.path)
        if "\\" in caminho or "\x00" in caminho or ".." in caminho.split("/"):
            return resposta(404, {"erro": "Não encontrado."})
        if caminho == "/totem" and metodo == "GET":
            return 302, [("Location", "/totem/")], b""
        if metodo in ("GET", "HEAD") and caminho.startswith("/totem/") and not caminho.startswith("/totem/api/") and not _FOTO.match(caminho):
            rel = "index.html" if caminho == "/totem/" else caminho[len("/totem/"):]
            if rel not in ARQUIVOS:
                return resposta(404, {"erro": "Não encontrado."})
            arquivo = pasta_web() / rel
            if not arquivo.is_file():
                return resposta(404, {"erro": "Página não encontrada."})
            tipo = ARQUIVOS[rel]
            extra = [("Service-Worker-Allowed", "/totem/")] if rel == "sw.js" else []
            return 200, [("Content-Type", tipo), ("Cache-Control", "no-cache")] + extra, arquivo.read_bytes()
        banco = BancoDados(self.caminho, semear=False)
        try:
            try:
                operador_kiosk = self._ligado(banco)
            except ErroNegocio as exc:
                return resposta(403, {"erro": str(exc)})
            foto = _FOTO.match(caminho)
            if foto and metodo == "GET":
                dados = PedidosTotem(banco, operador_kiosk).foto(int(foto.group(1)))
                if not dados:
                    return resposta(404, {"erro": "Foto não encontrada."})
                return 200, [("Content-Type", "image/jpeg"), ("Cache-Control", "private, max-age=3600")], dados
            if metodo not in ("GET", "POST"):
                return resposta(405, {"erro": "Método não permitido."})
            dados = {}
            if metodo == "POST":
                erro = self._corpo(cabecalhos, corpo)
                if erro:
                    return erro
                try:
                    dados = json.loads(corpo or b"{}")
                    if not isinstance(dados, dict):
                        raise ValueError
                except (ValueError, UnicodeDecodeError):
                    return resposta(400, {"erro": "Pedido inválido."})
            pedidos = self._pedidos(banco, operador_kiosk)
            funcionario = self._funcionario(banco, cabecalhos)
            try:
                return self._api(metodo, caminho, partes.query, dados, ip, banco, pedidos, funcionario)
            except ErroNegocio as exc:
                codigo = 404 if str(exc) == "Pedido não encontrado." else 400
                if caminho == "/totem/api/entrar":
                    codigo = 401
                return resposta(codigo, {"erro": str(exc)})
            except ErroPermissao as exc:
                return resposta(403, {"erro": str(exc)})
        finally:
            banco.fechar()

    def _api(self, metodo, caminho, consulta, dados, ip, banco, pedidos, funcionario):
        if caminho == "/totem/api/cardapio" and metodo == "GET":
            return resposta(200, pedidos.catalogo())
        if caminho == "/totem/api/entrar" and metodo == "POST":
            return self._entrar(banco, dados, ip)
        if caminho == "/totem/api/sair" and metodo == "POST":
            if funcionario:
                self.sessoes.fechar(funcionario["token"])
                self.operadores.pop(funcionario["token"], None)
            return resposta(200, {"ok": True}, [cookie(apagar=True)])
        if caminho == "/totem/api/sessao" and metodo == "GET":
            if not funcionario:
                return resposta(200, {"funcionario": False})
            return resposta(200, {"funcionario": True, "nome": funcionario["nome"], "formas": self._formas(banco)})
        if caminho == "/totem/api/pedidos" and metodo == "GET":
            if not funcionario:
                return resposta(401, {"erro": "Entre com o operador para ver os pedidos."})
            return resposta(200, {"pedidos": self._pedidos(banco, funcionario["id"]).recentes()})
        if caminho == "/totem/api/reimprimir" and metodo == "POST":
            if not funcionario:
                return resposta(401, {"erro": "Entre com o operador para reimprimir."})
            pedido_id = dados.get("pedido_id")
            return resposta(200, self._pedidos(banco, funcionario["id"]).reimprimir(pedido_id))
        if caminho == "/totem/api/pedido" and metodo == "POST":
            if funcionario:
                return resposta(200, self._pedidos(banco, funcionario["id"]).criar(dados, "atendente"))
            if dados.get("modo") == "pago":
                return resposta(401, {"erro": "Pagar agora no balcão é só do funcionário."})
            return resposta(200, pedidos.criar(dados, "autoatendimento"))
        pedido = _PEDIDO.match(caminho)
        if pedido and metodo == "GET":
            segredo = (parse_qs(consulta, max_num_fields=4).get("t") or [""])[0]
            if len(segredo) > 80:
                return resposta(404, {"erro": "Pedido não encontrado."})
            return resposta(200, pedidos.consultar(int(pedido.group(1)), segredo))
        cancelar = _CANCELAR.match(caminho)
        if cancelar and metodo == "POST":
            return resposta(200, pedidos.cancelar(int(cancelar.group(1)), dados.get("segredo") or ""))
        return resposta(404, {"erro": "Não encontrado."})

    def _entrar(self, banco, dados, ip):
        espera = self.sessoes.bloqueado(ip)
        if espera:
            return resposta(429, {"erro": "Aguarde um minuto antes de tentar novamente."})
        nome = dados.get("nome") if isinstance(dados.get("nome"), str) else ""
        senha = dados.get("senha") if isinstance(dados.get("senha"), str) else ""
        if len(nome) > 40 or len(senha) > 40:
            return resposta(400, {"erro": "Operador ou senha inválidos."})
        acesso = AcessoController(banco)
        try:
            operador = acesso.autenticar(nome, senha)
        except ErroNegocio:
            self.sessoes.falhou(ip)
            raise
        if acesso.precisa_trocar_senha(operador, senha):
            raise ErroNegocio("Troque a senha deste operador no caixa antes de entrar no modo funcionário.")
        token = self.sessoes.abrir(ip)
        with self.trava:
            self.operadores[token] = operador.id
        return resposta(200, {"ok": True, "nome": operador.nome}, [cookie(token)])

    def _funcionario(self, banco, cabecalhos):
        token = _cookie(cabecalhos, "totem")
        if not self.sessoes.valida(token):
            return None
        operador_id = self.operadores.get(token)
        linha = banco.um("SELECT id, nome FROM operadores WHERE id = ? AND ativo = 1", (operador_id,)) if operador_id else None
        if linha is None:
            self.sessoes.fechar(token)
            self.operadores.pop(token, None)
            return None
        return {"id": linha["id"], "nome": linha["nome"], "token": token}

    def _formas(self, banco):
        return [{"id": r["id"], "tipo": r["tipo"], "pix": nfce.forma_fiscal(r["tipo"], r["forma_fiscal"]) == "17"}
                for r in banco.todos(
                    "SELECT id, tipo, forma_fiscal FROM tipos_pagamento WHERE ativo = 1 AND caixa = 1 ORDER BY ordem, id")]

    def _pedidos(self, banco, operador_id):
        return PedidosTotem(banco, operador_id, enviador=self.enviador, provedor=self.provedor, trava=self.trava)

    def _ligado(self, banco) -> int:
        if edicao.atual().chave != "willrestaurante":
            raise ErroNegocio("O autoatendimento existe só no Will Restaurante.")
        if not banco.cfg_bool("totem_ativo") or not banco.cfg_bool("usar_mesas", True):
            raise ErroNegocio("O autoatendimento está desligado no caixa.")
        operador_id = banco.cfg_int("totem_operador_id", 0)
        if not banco.um("SELECT id FROM operadores WHERE id = ? AND ativo = 1", (operador_id,)):
            raise ErroNegocio("Defina o operador do autoatendimento no caixa.")
        return operador_id

    @staticmethod
    def _corpo(cabecalhos, corpo):
        origem = cabecalhos.get("Origin")
        host = cabecalhos.get("Host", "")
        if origem and urlsplit(origem).netloc != host:
            return resposta(403, {"erro": "Origem não permitida."})
        if cabecalhos.get("X-Totem-Acao") != "1":
            return resposta(403, {"erro": "Reabra a página do autoatendimento."})
        if "application/json" not in cabecalhos.get("Content-Type", ""):
            return resposta(415, {"erro": "Envie JSON."})
        if len(corpo) > MAX_CORPO:
            return resposta(413, {"erro": "Pedido grande demais."})
        return None


def handler(servidor: ServidorTotem):
    class Tratador(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, formato, *args):
            log.info("%s %s", self.command, self.path.split("?", 1)[0])

        def do_GET(self):
            self._atender()

        def do_POST(self):
            self._atender()

        def do_HEAD(self):
            self._atender()

        def _atender(self):
            try:
                tamanho = int(self.headers.get("Content-Length", "0") or 0)
                if tamanho < 0 or tamanho > MAX_CORPO:
                    status, cabecalhos, corpo = resposta(413, {"erro": "Pedido grande demais."})
                else:
                    if self.command == "POST":
                        self.connection.settimeout(20)
                    bruto = self.rfile.read(tamanho) if tamanho else b""
                    status, cabecalhos, corpo = servidor.tratar(
                        self.command, self.path, self.headers, bruto, self.client_address[0])
            except Exception:
                log.exception("Falha no HTTP do autoatendimento.")
                status, cabecalhos, corpo = resposta(503, {"erro": "O caixa está ocupado. Tente novamente."})
            self._enviar(status, cabecalhos, corpo)

        def _enviar(self, status, cabecalhos, corpo):
            self.send_response(status)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header(
                "Content-Security-Policy",
                f"default-src 'self'; style-src 'self'; script-src {servidor.SCRIPTS}; img-src 'self' data:; "
                "connect-src 'self'; manifest-src 'self'; frame-ancestors 'none'")
            for nome, valor in cabecalhos:
                self.send_header(nome, valor)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(corpo)

    return Tratador
