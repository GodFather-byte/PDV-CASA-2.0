"""O servidor da loja. Só guarda o que cada caixa contou e repassa aos outros: não sabe vender, não abre o banco do PDV e, parado, não
para ninguém. O arquivo dele (`servidor_da_loja.db`) pode ser apagado: os caixas contam tudo de novo."""
from __future__ import annotations

import logging
import secrets
import socket
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from src.loja import cofre

log = logging.getLogger("pdv.loja")
PORTA_PADRAO = 8770                   # TCP da conversa; o mesmo número em UDP responde "o servidor sou eu"
PERGUNTA, RESPOSTA = b"WILLLOJA?1", b"WILLLOJA!1"
TABELAS = (
    "CREATE TABLE IF NOT EXISTS geral (chave TEXT PRIMARY KEY, valor TEXT NOT NULL)",
    "CREATE TABLE IF NOT EXISTS caixas (id TEXT PRIMARY KEY, nome TEXT NOT NULL, visto_em REAL NOT NULL)",
    """CREATE TABLE IF NOT EXISTS produtos (caixa TEXT NOT NULL, produto_id INTEGER NOT NULL, dados TEXT NOT NULL,
        vivo INTEGER NOT NULL DEFAULT 1, v INTEGER NOT NULL, PRIMARY KEY (caixa, produto_id))""",
    "CREATE INDEX IF NOT EXISTS ix_produtos_v ON produtos(v)",
    """CREATE TABLE IF NOT EXISTS ajustes (id TEXT PRIMARY KEY, de TEXT NOT NULL, para TEXT NOT NULL, produto_id INTEGER NOT NULL,
        delta REAL NOT NULL, feito INTEGER NOT NULL DEFAULT 0, v INTEGER NOT NULL)""",
    "CREATE TABLE IF NOT EXISTS cozinha (caixa TEXT PRIMARY KEY, dados TEXT NOT NULL, v INTEGER NOT NULL)",
    """CREATE TABLE IF NOT EXISTS recados (id TEXT PRIMARY KEY, de TEXT NOT NULL, para TEXT NOT NULL, venda_id INTEGER NOT NULL,
        que TEXT NOT NULL, feito INTEGER NOT NULL DEFAULT 0, v INTEGER NOT NULL)""",
    "CREATE INDEX IF NOT EXISTS ix_recados_para ON recados(para, feito)",
    "CREATE INDEX IF NOT EXISTS ix_ajustes_para ON ajustes(para, feito)",
)


class Repasse:
    """O que o servidor guarda. Um pedido por vez: são milissegundos, e assim todos veem a mesma ordem."""

    def __init__(self, caminho: str):
        self.con = sqlite3.connect(caminho, check_same_thread=False, isolation_level=None)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")
        for sql in TABELAS:
            self.con.execute(sql)
        self.con.execute("INSERT OR IGNORE INTO geral VALUES ('epoca', ?)", (secrets.token_hex(8),))
        self.con.execute("INSERT OR IGNORE INTO geral VALUES ('v', '0')")
        self.epoca = self.con.execute("SELECT valor FROM geral WHERE chave = 'epoca'").fetchone()[0]
        self.trava = threading.Lock()
        self._ligacoes: dict[str, tuple[str, int]] = {}         # caixa: (ligação atual, última mensagem dela)
        self._antigas: set[tuple[str, str]] = set()             # ligações já substituídas: não voltam a falar
        self._visto: dict[str, float] = {}

    def fechar(self) -> None:
        with self.trava:
            self.con.close()

    def _v(self) -> int:
        """A última vez em que algo mudou. Só cresce, mesmo que um caixa seja esquecido: voltar atrás esconderia mudança de quem já
        leu adiante."""
        return self.con.execute("SELECT CAST(valor AS INTEGER) FROM geral WHERE chave = 'v'").fetchone()[0]

    def _conferir_ligacao(self, eu: str, ligacao: str, contador: int) -> None:
        """Cada abertura do programa é uma ligação nova, e a mais nova vale. Dois computadores com a mesma licença: o primeiro para de
        ser ouvido e avisa na tela, em vez de os dois brigarem pelo saldo."""
        atual = self._ligacoes.get(eu)
        if (eu, ligacao) in self._antigas or (atual and atual[0] == ligacao and contador <= atual[1]):
            raise ValueError("ligação repetida")
        if atual and atual[0] != ligacao:
            self._antigas.add((eu, atual[0]))
        self._ligacoes[eu] = (ligacao, contador)

    def conversar(self, pedido: dict) -> dict:
        import json
        eu, nome = str(pedido["caixa"])[:80], str(pedido.get("nome") or "Caixa")[:60]
        desde = int(pedido.get("desde") or 0)
        with self.trava:
            con = self.con
            self._conferir_ligacao(eu, str(pedido["ligacao"])[:64], int(pedido["contador"]))
            con.execute("BEGIN IMMEDIATE")
            try:
                agora = time.time()
                if agora - self._visto.get(eu, 0) > 30:               # no disco, de meio em meio minuto
                    con.execute("INSERT INTO caixas VALUES (?, ?, ?) ON CONFLICT(id) DO UPDATE SET nome = excluded.nome, "
                                "visto_em = excluded.visto_em", (eu, nome, agora))
                self._visto[eu] = agora
                antes, v = con.total_changes, self._v() + 1
                if pedido.get("completo"):                           # o que não veio na lista inteira saiu do cadastro dele
                    con.execute("CREATE TEMP TABLE IF NOT EXISTS vieram (id INTEGER PRIMARY KEY)")
                    con.execute("DELETE FROM vieram")
                    con.executemany("INSERT OR IGNORE INTO vieram VALUES (?)", [(int(p["id"]),) for p in pedido["produtos"]])
                    con.execute("UPDATE produtos SET vivo = 0, v = ? WHERE caixa = ? AND vivo = 1 AND produto_id NOT IN "
                                "(SELECT id FROM vieram)", (v, eu))
                for p in pedido.get("produtos") or []:
                    texto = json.dumps(p, ensure_ascii=False, sort_keys=True)
                    con.execute("INSERT INTO produtos VALUES (?, ?, ?, 1, ?) ON CONFLICT(caixa, produto_id) DO UPDATE SET "
                                "dados = excluded.dados, vivo = 1, v = excluded.v WHERE dados <> excluded.dados OR vivo = 0",
                                (eu, int(p["id"]), texto, v))
                for a in pedido.get("ajustes") or []:
                    con.execute("INSERT OR IGNORE INTO ajustes VALUES (?, ?, ?, ?, ?, 0, ?)",
                                (str(a["id"]), eu, str(a["para"]), int(a["produto_id"]), float(a["delta"]), v))
                if pedido.get("cozinha") is not None:
                    con.execute("INSERT INTO cozinha VALUES (?, ?, ?) ON CONFLICT(caixa) DO UPDATE SET dados = excluded.dados, "
                                "v = excluded.v WHERE dados <> excluded.dados",
                                (eu, json.dumps(pedido["cozinha"], ensure_ascii=False, sort_keys=True), v))
                for r in pedido.get("recados") or []:
                    con.execute("INSERT OR IGNORE INTO recados VALUES (?, ?, ?, ?, ?, 0, ?)",
                                (str(r["id"]), eu, str(r["para"]), int(r["venda_id"]), str(r["que"])[:20], v))
                for ident in pedido.get("feitos") or []:             # chega junto com o saldo já acertado: quem contou vê os dois de uma vez
                    for tabela in ("ajustes", "recados"):
                        con.execute(f"UPDATE {tabela} SET feito = 1, v = ? WHERE id = ? AND para = ? AND feito = 0", (v, str(ident), eu))
                if pedido.get("epoca") != self.epoca:
                    desde = 0
                if con.total_changes != antes:
                    con.execute("UPDATE geral SET valor = ? WHERE chave = 'v'", (str(v),))
                else:
                    v -= 1
                resposta = {
                    "epoca": self.epoca, "v": v, "desde": desde, "agora": agora,
                    "caixas": [{"id": i, "nome": n, "ha": max(0, round(agora - self._visto.get(i, visto)))} for i, n, visto in con.execute(
                        "SELECT id, nome, visto_em FROM caixas WHERE id <> ? ORDER BY nome", (eu,))],
                    "produtos": [{"caixa": c, "vivo": vivo, **json.loads(d)} for c, d, vivo in con.execute(
                        "SELECT caixa, dados, vivo FROM produtos WHERE caixa <> ? AND v > ? ORDER BY v", (eu, desde))],
                    "ajustes": [{"id": i, "de": de, "produto_id": p, "delta": d} for i, de, p, d in con.execute(
                        "SELECT id, de, produto_id, delta FROM ajustes WHERE para = ? AND feito = 0 ORDER BY v", (eu,))],
                    "cozinha": {c: json.loads(d) for c, d in con.execute(
                        "SELECT caixa, dados FROM cozinha WHERE caixa <> ? AND v > ?", (eu, desde))},
                    "recados": [{"id": i, "venda_id": n, "que": q} for i, n, q in con.execute(
                        "SELECT id, venda_id, que FROM recados WHERE para = ? AND feito = 0 ORDER BY v, rowid", (eu,))],
                    "feitos": [i for (i,) in con.execute(
                        "SELECT id FROM ajustes WHERE de = ? AND feito = 1 AND v > ? UNION ALL "
                        "SELECT id FROM recados WHERE de = ? AND feito = 1 AND v > ?", (eu, desde, eu, desde))],
                }
                con.execute("COMMIT")
                return resposta
            except BaseException:
                con.execute("ROLLBACK")
                raise

    def esquecer(self, caixa: str) -> None:
        """Computador que saiu da loja: o saldo dele deixa de contar. Se ele voltar a falar, volta a contar."""
        with self.trava:
            for sql in ("DELETE FROM produtos WHERE caixa = ?", "DELETE FROM ajustes WHERE para = ?", "DELETE FROM cozinha WHERE caixa = ?",
                        "DELETE FROM recados WHERE para = ?", "DELETE FROM caixas WHERE id = ?"):
                self.con.execute(sql, (caixa,))
            self._visto.pop(caixa, None)


class _HTTP(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True


class ServidorDaLoja:
    def __init__(self, caminho: str, senha: str, porta: int = PORTA_PADRAO, host: str = "0.0.0.0"):
        self.senha, self.porta, self.host, self.caminho = senha, porta, host, caminho
        self.repasse = self._httpd = self._udp = None

    @property
    def ativo(self) -> bool:
        return self._httpd is not None

    def iniciar(self) -> None:
        httpd = _HTTP((self.host, self.porta), _tratador(self))
        self.repasse, self._httpd, self.porta = Repasse(self.caminho), httpd, httpd.server_address[1]
        threading.Thread(target=httpd.serve_forever, name="servidor-loja", daemon=True).start()
        try:
            self._udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self._udp.bind((self.host, self.porta))
            threading.Thread(target=self._responder_busca, args=(self._udp,), name="servidor-loja-busca", daemon=True).start()
        except OSError:                                       # sem a busca, o outro caixa usa o endereço escrito à mão
            log.warning("A busca automática do servidor da loja não abriu.")

    def parar(self) -> None:
        httpd, udp, self._httpd, self._udp = self._httpd, self._udp, None, None
        if udp:
            udp.close()
        if httpd:
            httpd.shutdown()
            httpd.server_close()
            self.repasse.fechar()

    def atender(self, pacote: bytes) -> bytes:
        resposta = self.repasse.conversar(cofre.abrir(self.senha, pacote, b"pedido"))
        return cofre.fechar(self.senha, resposta, b"resposta" + pacote[:12])

    def _responder_busca(self, udp: socket.socket) -> None:
        while True:
            try:
                dados, de = udp.recvfrom(64)
                selo = dados[len(PERGUNTA):len(PERGUNTA) + 16]
                if dados == PERGUNTA + selo + cofre.assinar(self.senha, PERGUNTA + selo):
                    udp.sendto(RESPOSTA + cofre.assinar(self.senha, RESPOSTA + selo), de)
            except ConnectionResetError:                      # Windows: a resposta anterior não tinha quem ouvisse
                continue
            except OSError:
                return


def _tratador(servidor: ServidorDaLoja):
    class Tratador(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = 30

        def log_message(self, *_args):
            pass

        def do_POST(self):
            codigo, corpo = 404, b""
            tamanho = int(self.headers.get("Content-Length") or 0)
            if self.path == "/loja" and 0 < tamanho <= cofre.LIMITE:
                try:
                    codigo, corpo = 200, servidor.atender(self.rfile.read(tamanho))
                except cofre.ErroCofre:
                    codigo = 403
                except (KeyError, TypeError, ValueError) as erro:
                    log.warning("Servidor da loja recusou uma conversa: %s", erro)
                    codigo = 409
                except sqlite3.Error:
                    log.exception("Servidor da loja.")
                    codigo = 503
            else:
                self.close_connection = True
            self.send_response(codigo)
            self.send_header("Content-Length", str(len(corpo)))
            self.end_headers()
            self.wfile.write(corpo)

    return Tratador


def procurar(senha: str, porta: int = PORTA_PADRAO, enderecos: list[str] | None = None, espera: float = 1.5) -> str | None:
    """Pergunta na rede quem é o servidor. O endereço do computador muda sozinho (DHCP); a senha não."""
    from src.porteiro.servico import ips_da_rede
    selo = secrets.token_bytes(16)
    pergunta = PERGUNTA + selo + cofre.assinar(senha, PERGUNTA + selo)
    alvos = enderecos or ["255.255.255.255"] + [ip.rsplit(".", 1)[0] + ".255" for ip in ips_da_rede()]
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        for alvo in dict.fromkeys(alvos):
            try:
                s.sendto(pergunta, (alvo, porta))
            except OSError:
                continue
        fim = time.monotonic() + espera
        while (falta := fim - time.monotonic()) > 0:
            s.settimeout(falta)
            try:
                dados, (ip, _porta) = s.recvfrom(64)
            except OSError:
                return None
            if dados == RESPOSTA + cofre.assinar(senha, RESPOSTA + selo):
                return ip
    return None
