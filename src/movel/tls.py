"""O endereço https da loja. O navegador só abre a câmera em página https, e na rede de casa não há quem assine o certificado:
ele é feito aqui, vale só para este caixa, e o aparelho pergunta uma vez se confia."""
from __future__ import annotations

import datetime
import ipaddress
import logging
import os
import ssl
from http.server import ThreadingHTTPServer
from pathlib import Path

from src.porteiro.servico import ips_da_rede

log = logging.getLogger("pdv.movel")
DIAS = 800                  # acima de 825 o iPhone recusa


def _vale(caminho: Path) -> bool:
    from cryptography import x509
    try:
        certificado = x509.load_pem_x509_certificate(caminho.read_bytes())
    except (OSError, ValueError):
        return False
    return certificado.not_valid_after_utc > datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=15)


def arquivo(pasta: Path) -> Path:
    """Certificado e chave num arquivo ao lado do banco. Continua o mesmo entre aberturas: trocar faz o aparelho perguntar de novo."""
    caminho = pasta / "movel_https.pem"
    if _vale(caminho):
        return caminho
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    chave = ec.generate_private_key(ec.SECP256R1())
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Caixa da loja")])
    agora = datetime.datetime.now(datetime.timezone.utc)
    nomes = [x509.DNSName("localhost")] + [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips_da_rede()]
    certificado = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave.public_key())
                   .serial_number(x509.random_serial_number()).not_valid_before(agora - datetime.timedelta(days=1))
                   .not_valid_after(agora + datetime.timedelta(days=DIAS))
                   .add_extension(x509.SubjectAlternativeName(nomes), False)
                   .add_extension(x509.BasicConstraints(ca=False, path_length=None), True)
                   .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), False)
                   .sign(chave, hashes.SHA256()))
    dados = certificado.public_bytes(serialization.Encoding.PEM) + chave.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    novo = caminho.with_suffix(".novo")
    with os.fdopen(os.open(novo, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as saida:
        saida.write(dados)
    os.replace(novo, caminho)
    return caminho


class ServidorHTTPS(ThreadingHTTPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self, endereco, tratador, certificado: Path):
        self.contexto = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        self.contexto.minimum_version = ssl.TLSVersion.TLSv1_2
        self.contexto.load_cert_chain(certificado)
        super().__init__(endereco, tratador)

    def finish_request(self, request, client_address):
        """O aperto de mão é no fio de cada aparelho: um celular lento não segura os outros."""
        request.settimeout(20)
        try:
            with self.contexto.wrap_socket(request, server_side=True) as seguro:
                super().finish_request(seguro, client_address)
        except OSError as erro:                          # o aparelho ainda não confiou no certificado, ou saiu do Wi-Fi
            log.debug("https do celular: %s", erro)
