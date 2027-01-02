"""A página da venda no celular, pelo Wi-Fi da loja: login do operador, catálogo, carrinho e Pix. As regras estão em `vendas.py`."""
from __future__ import annotations

import json
import re
import sys
import threading
import time
from pathlib import Path
from urllib.parse import unquote, urlsplit

from src.controllers.acesso_controller import AcessoController
from src.core import edicao, visual_da_casa
from src.core.cores_da_casa import PRONTAS, paleta
from src.core.erros import ErroNegocio, ErroPermissao
from src.database.conexao import BancoDados
from src.movel import tls
from src.movel.cozinha import Cozinha
from src.movel.gerencia import Gerencia
from src.movel.vendas import VendasMovel
from src.porteiro.servidor import Sessoes, _cookie
from src.totem.servidor import ServidorTotem, handler, log, resposta

EDICOES = ("willadega",)
ARQUIVOS = {"index.html": "text/html; charset=utf-8", "app.js": "text/javascript; charset=utf-8",
            "estilo.css": "text/css; charset=utf-8", "manifest.json": "application/manifest+json",
            "leitor.js": "text/javascript; charset=utf-8", "gerencia.js": "text/javascript; charset=utf-8",
            "cozinha.js": "text/javascript; charset=utf-8",
            "leitor/zxing.js": "text/javascript; charset=utf-8", "leitor/zxing_reader.wasm": "application/wasm"}
LIBERADO_SEGUNDOS = 600                 # a senha de supervisor vale 10 minutos sem uso
_FOTO = re.compile(r"/vender/foto/(\d{1,9})")
_QR = re.compile(r"/vender/qr/(\d{1,9})")
_VENDA = re.compile(r"/vender/api/venda/(\d{1,9})(?:/(caixa|cancelar))?")
CORES = ("fundo", "quadro", "quadro_borda", "campo", "cartao", "cartao2", "texto", "suave", "verde", "ambar", "vermelho", "acao",
         "sobre_marca", "selecao", "foco", "resumo", "resumo_total")


def pasta_web() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "movel_web"
    return Path(__file__).resolve().parent / "web"


def _cookie_de(token: str = "") -> tuple[str, str]:
    return "Set-Cookie", f"movel={token}; HttpOnly; SameSite=Strict; Path=/vender; Max-Age={43200 if token else 0}"


def cores_css() -> str:
    """As cores da casa (ou da marca exclusiva), as mesmas da tela de venda do computador."""
    padrao = paleta(PRONTAS["verde"][1])["caixa"]
    blocos = []
    for modo in ("claro", "escuro"):
        cor = {**padrao[modo], **visual_da_casa.cores("caixa", modo)}
        regras = "".join(f"--{n.replace('_', '-')}:{cor[n]};" for n in CORES if re.fullmatch(r"#[0-9a-fA-F]{3,8}", str(cor.get(n))))
        blocos.append(":root{" + regras + "}" if modo == "claro" else "@media (prefers-color-scheme:dark){:root{" + regras + "}}")
    return "".join(blocos)


class ServidorMovel(ServidorTotem):
    """Mesmo HTTP do autoatendimento (subir, parar, limites e cabeçalhos); muda o que cada endereço faz."""

    SCRIPTS = "'self' 'wasm-unsafe-eval'"                 # o leitor de código de barras é um arquivo .wasm daqui mesmo

    def __init__(self, caminho_banco, porta=8768, host="0.0.0.0", provedor=None):
        super().__init__(caminho_banco, porta, host, provedor)
        self.sessoes = Sessoes()
        self.trava = threading.RLock()
        self.porta_https = 0                             # 0: a câmera contínua não abriu; a foto continua valendo
        self._https = None
        self._liberados: dict[str, tuple[int, float]] = {}       # token do aparelho: (supervisor, até quando)
        self._feitos: dict[str, dict] = {}               # ação de estoque já feita, para o reenvio não somar duas vezes

    def iniciar(self):
        super().iniciar()
        if self._https is not None:
            return
        try:
            certificado = tls.arquivo(Path(self.caminho).resolve().parent)
            self._https = tls.ServidorHTTPS((self.host, self.porta + 1), handler(self), certificado)
            self.porta_https = self.porta + 1
            threading.Thread(target=self._https.serve_forever, name="movel-https", daemon=True).start()
        except Exception:  # noqa: BLE001 - sem https a venda funciona igual; só o leitor contínuo fica de fora
            log.exception("O https do celular não abriu.")
            self._https, self.porta_https = None, 0

    def parar(self, timeout=3):
        https, self._https, self.porta_https = self._https, None, 0
        if https:
            https.shutdown()
            https.server_close()
        super().parar(timeout)

    def tratar(self, metodo, alvo, cabecalhos, corpo, ip):
        caminho = unquote(urlsplit(alvo).path)
        if caminho in ("/", "/vender") and metodo in ("GET", "HEAD"):
            return 302, [("Location", "/vender/")], b""
        if metodo not in ("GET", "HEAD", "POST"):
            return resposta(405, {"erro": "Método não permitido."})
        if metodo in ("GET", "HEAD") and not caminho.startswith(("/vender/api/", "/vender/foto/", "/vender/qr/")):
            return self._pagina(caminho)
        dados = {}
        if metodo == "POST":
            erro = self._corpo(cabecalhos, corpo)
            if erro:
                return erro
            try:
                dados = json.loads(corpo or b"{}")
            except (ValueError, UnicodeDecodeError):
                dados = None
            if not isinstance(dados, dict):
                return resposta(400, {"erro": "Pedido inválido."})
        banco = BancoDados(self.caminho, semear=False)
        try:
            if edicao.atual().chave not in EDICOES or not banco.cfg_bool("movel_ativo"):
                return resposta(403, {"erro": "A venda no celular está desligada no caixa."})
            if caminho == "/vender/api/entrar" and metodo == "POST":
                return self._entrar(banco, dados, ip)
            operador = self._funcionario(banco, cabecalhos)
            if operador is None:
                return resposta(401, {"erro": "Entre com o seu operador e senha."})
            return self._do_operador(metodo, caminho, dados, banco, operador)
        except ErroPermissao as exc:
            return resposta(403, {"erro": str(exc)})
        except ErroNegocio as exc:
            return resposta(404 if str(exc) == "Venda não encontrada." else 400, {"erro": str(exc)})
        finally:
            banco.fechar()

    def _pagina(self, caminho):
        if caminho == "/vender/cores.css":
            return 200, [("Content-Type", "text/css; charset=utf-8"), ("Cache-Control", "no-cache")], cores_css().encode()
        if caminho == "/vender/logo.png":
            logo = visual_da_casa.logo()
            if logo is None:
                return resposta(404, {"erro": "Sem logo."})
            return 200, [("Content-Type", "image/png"), ("Cache-Control", "no-cache")], logo.png
        nome = "index.html" if caminho == "/vender/" else caminho.removeprefix("/vender/")
        arquivo = pasta_web() / nome if nome in ARQUIVOS else None
        if arquivo is None or not arquivo.is_file():
            return resposta(404, {"erro": "Não encontrado."})
        return 200, [("Content-Type", ARQUIVOS[nome]), ("Cache-Control", "no-cache")], arquivo.read_bytes()

    def _do_operador(self, metodo, caminho, dados, banco, operador):
        vendas = VendasMovel(banco, operador["id"], self.provedor, self.trava)
        foto = _FOTO.fullmatch(caminho)
        if foto and metodo == "GET":
            imagem = vendas.foto(int(foto.group(1)))
            if not imagem:
                return resposta(404, {"erro": "Foto não encontrada."})
            return 200, [("Content-Type", "image/jpeg"), ("Cache-Control", "private, max-age=86400")], imagem
        qr = _QR.fullmatch(caminho)
        if qr and metodo == "GET":
            imagem = vendas.qr(int(qr.group(1)))
            if not imagem:
                return resposta(404, {"erro": "Este Pix já terminou."})
            return 200, [("Content-Type", "image/png"), ("Cache-Control", "no-store")], imagem
        venda = _VENDA.fullmatch(caminho)
        if venda:
            numero, acao = int(venda.group(1)), venda.group(2)
            if metodo == "GET" and acao is None:
                return resposta(200, vendas.consultar(numero))
            if metodo == "POST" and acao:
                return resposta(200, vendas.mandar_para_o_caixa(numero) if acao == "caixa" else vendas.cancelar(numero))
        if metodo == "GET":
            if caminho == "/vender/api/inicio":
                return resposta(200, {"operador": operador["nome"], "loja": self._loja(banco),
                                      "porta_https": self.porta_https, **vendas.situacao()})
            if caminho == "/vender/api/catalogo":
                return resposta(200, vendas.catalogo())
            if caminho == "/vender/api/minhas":
                return resposta(200, vendas.minhas())
            if caminho == "/vender/api/cozinha":
                return resposta(200, Cozinha(banco, operador["id"]).pedidos())
        else:
            if caminho.startswith("/vender/api/cozinha/"):
                return self._da_cozinha(caminho.rsplit("/", 1)[1], dados, Cozinha(banco, operador["id"]))
            if caminho.startswith("/vender/api/gerencia/"):
                return self._do_supervisor(caminho.rsplit("/", 1)[1], dados, banco, operador)
            if caminho == "/vender/api/previa":
                return resposta(200, vendas.previa(dados))
            if caminho == "/vender/api/vender":
                return resposta(200, vendas.vender(dados))
            if caminho == "/vender/api/sair":
                self.sessoes.fechar(operador["token"])
                self.operadores.pop(operador["token"], None)
                self._liberados.pop(operador["token"], None)
                return resposta(200, {"ok": True}, [_cookie_de()])
        return resposta(404, {"erro": "Não encontrado."})

    @staticmethod
    def _da_cozinha(acao, dados, cozinha):
        if acao == "ligar":
            return resposta(200, cozinha.ligar_impressao())
        venda_id = dados.get("venda_id")
        if type(venda_id) is not int:
            raise ErroNegocio("Pedido não encontrado.")
        caixa = str(dados.get("caixa") or "")[:80]           # vazio: vendido neste caixa
        if acao == "marcar":
            return resposta(200, cozinha.marcar(venda_id, str(dados.get("situacao")), caixa))
        if acao == "comanda":
            return resposta(200, cozinha.comanda(venda_id, dados.get("de_novo") is True, caixa))
        return resposta(404, {"erro": "Não encontrado."})

    def _do_supervisor(self, acao, dados, banco, operador):
        """Age com o nível do operador ou, por 10 minutos, com o do supervisor que digitou a senha no aparelho dele."""
        token = operador["token"]
        if acao == "entrar":
            supervisor = AcessoController(banco).validar_supervisor(str(dados.get("senha") or "")[:40], "lanc_contagem")
            if supervisor is None:
                return resposta(400, {"erro": "Senha de supervisor não confere."})
            self._liberados[token] = (supervisor.id, time.monotonic() + LIBERADO_SEGUNDOS)
            return resposta(200, {"nome": supervisor.nome})
        if acao == "sair":
            self._liberados.pop(token, None)
            return resposta(200, {"ok": True})
        quem, ate = self._liberados.get(token, (operador["id"], float("inf")))
        if ate < time.monotonic() or not banco.um("SELECT 1 FROM operadores WHERE id = ? AND ativo = 1", (quem,)):
            self._liberados.pop(token, None)
            quem = operador["id"]
        elif ate != float("inf"):
            self._liberados[token] = (quem, time.monotonic() + LIBERADO_SEGUNDOS)
        gerencia = Gerencia(banco, quem)
        if acao == "inicio":
            return resposta(200, gerencia.inicio())
        if acao in ("achar", "pesquisar"):
            return resposta(200, getattr(gerencia, acao)(dados))
        if acao not in ("contar", "mover", "preco", "barras", "cadastrar"):
            return resposta(404, {"erro": "Não encontrado."})
        chave = f"{token}:{str(dados.get('chave') or '')[:64]}"
        if not dados.get("chave"):
            raise ErroNegocio("Ação sem identificação. Recarregue a página.")
        with self.trava:
            if chave not in self._feitos:
                feito = getattr(gerencia, acao)(dados)
                if len(self._feitos) > 2000:
                    self._feitos.clear()
                self._feitos[chave] = feito
            return resposta(200, self._feitos[chave])

    @staticmethod
    def _loja(banco) -> str:
        return (banco.valor("SELECT COALESCE(NULLIF(nome_fantasia, ''), razao_social, '') FROM loja WHERE id = 1") or "").strip()

    def _entrar(self, banco, dados, ip):
        if self.sessoes.bloqueado(ip):
            return resposta(429, {"erro": "Muitas tentativas. Aguarde um minuto."})
        nome, senha = (dados.get(c) if isinstance(dados.get(c), str) else "" for c in ("nome", "senha"))
        acesso = AcessoController(banco)
        try:
            if not 0 < len(nome) <= 40 or not 0 < len(senha) <= 40:
                raise ErroNegocio("Informe o operador e a senha.")
            operador = acesso.autenticar(nome, senha)
        except ErroNegocio as exc:
            self.sessoes.falhou(ip)
            # A mesma resposta para operador que não existe e senha errada: a página não conta quem trabalha na loja.
            texto = str(exc) if str(exc).startswith(("Muitas", "Informe")) else "Operador ou senha não confere."
            return resposta(401, {"erro": texto})
        if acesso.precisa_trocar_senha(operador, senha):
            return resposta(401, {"erro": "Sua senha é igual ao seu nome. Troque no caixa antes de vender pelo celular."})
        token = self.sessoes.abrir(ip)
        with self.trava:
            self.operadores[token] = operador.id
        banco.log("movel_entrou", f"{operador.nome} entrou pelo celular", operador.id)
        return resposta(200, {"ok": True, "operador": operador.nome}, [_cookie_de(token)])

    def _funcionario(self, banco, cabecalhos):
        token = _cookie(cabecalhos, "movel")
        operador_id = self.operadores.get(token) if self.sessoes.valida(token) else None
        linha = banco.um("SELECT id, nome FROM operadores WHERE id = ? AND ativo = 1", (operador_id,)) if operador_id else None
        return {"id": linha["id"], "nome": linha["nome"], "token": token} if linha else None
