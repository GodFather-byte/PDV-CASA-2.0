"""A conversa entre os caixas é cifrada com a senha da ligação: quem está no Wi-Fi e não a tem não lê nem muda preço."""
from __future__ import annotations

import functools
import hashlib
import hmac
import json
import secrets
import zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import ChaCha20Poly1305

MINIMO_SENHA = 10
LIMITE = 40 * 1024 * 1024


class ErroCofre(Exception):
    """Senha diferente, ou mensagem estragada."""


@functools.lru_cache(maxsize=4)
def _chave(senha: str) -> bytes:
    return hashlib.scrypt(" ".join(senha.split()).upper().encode(), salt=b"will-servidor-da-loja-1", n=2 ** 14, r=8, p=1, dklen=32)


def nova_senha() -> str:
    """Fácil de ditar por telefone: sem 0/O, 1/I."""
    letras = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"
    return "-".join("".join(secrets.choice(letras) for _ in range(4)) for _ in range(4))


def fechar(senha: str, dados: dict, para: bytes) -> bytes:
    selo = secrets.token_bytes(12)
    return selo + ChaCha20Poly1305(_chave(senha)).encrypt(selo, zlib.compress(json.dumps(dados, ensure_ascii=False).encode(), 3), para)


def abrir(senha: str, pacote: bytes, para: bytes) -> dict:
    try:
        bruto = ChaCha20Poly1305(_chave(senha)).decrypt(pacote[:12], pacote[12:], para)
        desfaz = zlib.decompressobj()
        texto = desfaz.decompress(bruto, LIMITE)
        dados = json.loads(texto) if desfaz.eof else None
    except (InvalidTag, ValueError, zlib.error) as erro:
        raise ErroCofre("A senha da ligação é diferente da do servidor.") from erro
    if not isinstance(dados, dict):
        raise ErroCofre("Mensagem estragada.")
    return dados


def assinar(senha: str, texto: bytes) -> bytes:
    return hmac.new(_chave(senha), texto, hashlib.sha256).digest()[:16]
