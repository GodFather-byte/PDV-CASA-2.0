"""Chave que assina os aplicativos Android (Will Painel, Central WB e o da marca exclusiva).

    PDV_ATUALIZACAO_CHAVE=... ANDROID_CHAVE_SENHA=... python -m tools.chave_android saida.p12
    python -m tools.chave_android --conferir        # só diz se a impressão digital é a que o site publica

O Android só aceita atualizar um aplicativo se a versão nova tiver a mesma assinatura da antiga, para sempre. Em vez de mais um
segredo para guardar, a chave é calculada da semente que já assina as atualizações do caixa (`PDV_ATUALIZACAO_CHAVE`): a
mesma semente dá sempre a mesma chave e o mesmo certificado, em qualquer máquina. Quem perder a semente perde as duas coisas;
quem descobrir a chave do Android não chega à semente (HMAC só anda para a frente).

**Nada aqui pode mudar** (rótulo, tamanho, nome ou datas do certificado): outro certificado é outro aplicativo para o Android,
e o cliente teria de desinstalar. `tests/test_apps_android.py` trava o resultado.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROTULO = b"willpdv/android/assinatura/v1"
BITS = 4096
EXPOENTE = 65537
APELIDO = b"willpdv"                      # keyAlias em apps/android/app/build.gradle
INICIO, FIM = datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2076, 1, 1, tzinfo=timezone.utc)


def _primos_pequenos(limite: int = 2000) -> list[int]:
    crivo = bytearray([1]) * (limite + 1)
    crivo[0] = crivo[1] = 0
    for n in range(2, int(limite ** 0.5) + 1):
        if crivo[n]:
            crivo[n * n::n] = bytearray(len(crivo[n * n::n]))
    return [n for n, primo in enumerate(crivo) if primo]


PEQUENOS = _primos_pequenos()


class _Fluxo:
    """Bytes que parecem sorteados mas dependem só da semente: HMAC-SHA256 em modo contador."""

    def __init__(self, semente: bytes):
        self._chave = hmac.new(semente, ROTULO, hashlib.sha256).digest()
        self._contador = 0
        self._sobra = b""

    def bytes(self, n: int) -> bytes:
        while len(self._sobra) < n:
            self._sobra += hmac.new(self._chave, self._contador.to_bytes(8, "big"), hashlib.sha256).digest()
            self._contador += 1
        saida, self._sobra = self._sobra[:n], self._sobra[n:]
        return saida


def _provavel_primo(n: int, fluxo: _Fluxo, rodadas: int = 40) -> bool:
    """Miller-Rabin; 40 rodadas deixam a chance de erro abaixo de 2^-80."""
    d, s = n - 1, 0
    while d % 2 == 0:
        d, s = d // 2, s + 1
    for _ in range(rodadas):
        a = int.from_bytes(fluxo.bytes(32), "big") % (n - 3) + 2
        x = pow(a, d, n)
        if x in (1, n - 1):
            continue
        for _ in range(s - 1):
            x = x * x % n
            if x == n - 1:
                break
        else:
            return False
    return True


def _primo(fluxo: _Fluxo, bits: int) -> int:
    while True:
        n = int.from_bytes(fluxo.bytes(bits // 8), "big") | (0b11 << (bits - 2)) | 1     # dois bits altos: o produto fecha BITS
        if any(n % p == 0 for p in PEQUENOS) or (n - 1) % EXPOENTE == 0:
            continue
        if _provavel_primo(n, fluxo):
            return n


def chave(semente: str, bits: int = BITS):
    from cryptography.hazmat.primitives.asymmetric import rsa
    limpa = semente.strip().lower()
    if len(limpa) != 64 or any(c not in "0123456789abcdef" for c in limpa):
        raise SystemExit("PDV_ATUALIZACAO_CHAVE ausente ou fora do formato (64 hexadecimais).")
    fluxo = _Fluxo(bytes.fromhex(limpa))
    p, q = _primo(fluxo, bits // 2), _primo(fluxo, bits // 2)
    if p < q:
        p, q = q, p
    if p - q < 1 << (bits // 2 - 100):
        raise SystemExit("Primos próximos demais: rótulo inválido.")          # não acontece; só não deixa passar calado
    d = pow(EXPOENTE, -1, (p - 1) * (q - 1))
    numeros = rsa.RSAPrivateNumbers(p, q, d, rsa.rsa_crt_dmp1(d, p), rsa.rsa_crt_dmq1(d, q), rsa.rsa_crt_iqmp(p, q),
                                    rsa.RSAPublicNumbers(EXPOENTE, p * q))
    return numeros.private_key()


def certificado(privada):
    """Autoassinado com nome, datas e número fixos. PKCS#1 v1.5 não usa sorteio: sai byte a byte igual."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes
    from cryptography.x509.oid import NameOID
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "WillPDV"),
                      x509.NameAttribute(NameOID.ORGANIZATION_NAME, "WB Sistemas"),
                      x509.NameAttribute(NameOID.COUNTRY_NAME, "BR")])
    return (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(privada.public_key())
            .serial_number(1).not_valid_before(INICIO).not_valid_after(FIM).sign(privada, hashes.SHA256()))


def impressao(cert) -> str:
    """A impressão digital SHA-256 no formato do assetlinks.json (AA:BB:...). É pública."""
    from cryptography.hazmat.primitives import hashes
    return cert.fingerprint(hashes.SHA256()).hex(":").upper()


def main(argumentos: list[str]) -> int:
    from backend.aplicativos import IMPRESSAO_DIGITAL
    privada = chave(os.environ.get("PDV_ATUALIZACAO_CHAVE") or "")
    cert = certificado(privada)
    digital = impressao(cert)
    print(f"Impressão digital (pública): {digital}")
    if digital != IMPRESSAO_DIGITAL:
        print("AVISO: não é a que o site publica (backend/aplicativos.py). O aplicativo abriria com a barra de endereço.")
        if "--conferir" in argumentos:
            return 1
    destinos = [a for a in argumentos if not a.startswith("--")]
    if destinos:
        from cryptography.hazmat.primitives.serialization import pkcs12, BestAvailableEncryption
        senha = os.environ.get("ANDROID_CHAVE_SENHA") or ""
        if len(senha) < 16:
            raise SystemExit("Defina ANDROID_CHAVE_SENHA (16 letras ou mais): vale só para este arquivo temporário.")
        Path(destinos[0]).write_bytes(pkcs12.serialize_key_and_certificates(
            APELIDO, privada, cert, None, BestAvailableEncryption(senha.encode("utf-8"))))
        print(f"Chave pronta em {destinos[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
