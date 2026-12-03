"""Conversa com os web services da SEFAZ-SP (NFC-e 4.00): SOAP 1.2 sobre HTTPS com o certificado da loja.

Status do serviço, autorização síncrona (um lote com uma nota, `indSinc=1`), consulta pela chave e cancelamento
(evento 110111). A resposta vem traduzida em
`Retorno`: `autorizada` (100), `rejeitada` (o resto com motivo), ou `None` quando não deu para saber (rede, SEFAZ fora,
lote não processado) e a nota precisa ser consultada de novo antes de qualquer reenvio.
"""
from __future__ import annotations

import copy
import random
from dataclasses import dataclass

from lxml import etree

from src.fiscal.sefaz.assinatura import Certificado
from src.fiscal.sefaz.chave import UF_SP
from src.fiscal.sefaz.xml_nfce import NS, TP_AMB, VERSAO

SOAP = "http://www.w3.org/2003/05/soap-envelope"
WSDL = "http://www.portalfiscal.inf.br/nfe/wsdl/"

# portal.fazenda.sp.gov.br/servicos/nfce/Paginas/WebServices.aspx
URLS = {
    "producao": "https://nfce.fazenda.sp.gov.br/ws/",
    "homologacao": "https://homologacao.nfce.fazenda.sp.gov.br/ws/",
}
SERVICOS = {
    "status": ("NFeStatusServico4.asmx", "NFeStatusServico4", "nfeStatusServicoNF"),
    "autorizacao": ("NFeAutorizacao4.asmx", "NFeAutorizacao4", "nfeAutorizacaoLote"),
    "consulta": ("NFeConsultaProtocolo4.asmx", "NFeConsultaProtocolo4", "nfeConsultaNF"),
    "evento": ("NFeRecepcaoEvento4.asmx", "NFeRecepcaoEvento4", "nfeRecepcaoEvento"),
    "inutilizacao": ("NFeInutilizacao4.asmx", "NFeInutilizacao4", "nfeInutilizacaoNF"),
}
INUTILIZADA = {"102"}                        # inutilização de número homologada
EVENTO_REGISTRADO = {"135", "155"}           # 155: cancelamento fora do prazo (homologado)
AUTORIZADA = {"100", "150"}                  # 150: autorizada fora do prazo
EM_PROCESSAMENTO = {"103", "105"}            # lote recebido / em processamento: consultar depois


@dataclass
class Retorno:
    situacao: str | None                     # 'autorizada' | 'rejeitada' | 'em_servico' | None (não deu para saber)
    cstat: str = ""
    motivo: str = ""
    protocolo: str = ""
    recebida_em: str = ""
    xml_protocolo: bytes = b""              # <protNFe> como veio, para montar o nfeProc
    http: int = 0


def _no(nome: str, texto=None, ns: str = NS, **atributos):
    no = etree.Element(f"{{{ns}}}{nome}", nsmap={None: ns}, **atributos)
    if texto is not None:
        no.text = str(texto)
    return no


def _sub(pai, nome: str, texto=None):
    no = etree.SubElement(pai, f"{{{NS}}}{nome}")
    if texto is not None:
        no.text = str(texto)
    return no


# Mensagem SOAP 1.2 no formato do Manual de Orientação (o mesmo que os emissores mais usados mandam).
ENVELOPE = ('<?xml version="1.0" encoding="utf-8"?>'
            '<soap12:Envelope xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
            'xmlns:xsd="http://www.w3.org/2001/XMLSchema" xmlns:soap12="' + SOAP + '">'
            '<soap12:Body><nfeDadosMsg xmlns="{servico}">{corpo}</nfeDadosMsg></soap12:Body></soap12:Envelope>')


def solto(no) -> str:
    """Texto de um documento como ele vale sozinho: com o `xmlns` dele na própria raiz, sem declaração XML e sem herdar
    prefixos de quem estiver em volta. É assim que nota, evento e inutilização são assinados e é assim que têm de
    chegar à SEFAZ."""
    if no.getparent() is not None:               # pendurado em outro documento: a cópia sai inteira e limpa
        no = copy.deepcopy(no)
    return etree.tostring(no, encoding="unicode")


def envelope(servico: str, corpo) -> bytes:
    """O corpo entra como texto e não passa de novo pelo lxml: o que foi assinado chega à SEFAZ byte a byte."""
    _, wsdl, _ = SERVICOS[servico]
    texto = corpo if isinstance(corpo, str) else solto(corpo)
    return ENVELOPE.format(servico=WSDL + wsdl, corpo=texto).encode("utf-8")


def corpo_status(ambiente: str):
    cons = _no("consStatServ", versao=VERSAO)
    _sub(cons, "tpAmb", TP_AMB[ambiente])
    _sub(cons, "cUF", UF_SP)
    _sub(cons, "xServ", "STATUS")
    return cons


def corpo_autorizacao(nfe_assinada, id_lote: int | None = None) -> str:
    """<enviNFe> com a nota exatamente como foi assinada, cada <NFe> com o seu próprio `xmlns`.

    O Manual (MOC, "Declaração namespace") exige o namespace individual em cada NF-e do lote: a SEFAZ separa a nota do
    lote antes de conferir a assinatura. Montar o lote com `append` do lxml apagava esse `xmlns` (redundante para o
    XML, não para a SEFAZ) e a primeira nota de verdade voltou com 297, assinatura difere do calculado."""
    lote = int(id_lote or random.randint(1, 10 ** 15 - 1))
    return (f'<enviNFe xmlns="{NS}" versao="{VERSAO}"><idLote>{lote}</idLote><indSinc>1</indSinc>'
            f'{solto(nfe_assinada)}</enviNFe>')


def corpo_consulta(chave: str, ambiente: str):
    cons = _no("consSitNFe", versao=VERSAO)
    _sub(cons, "tpAmb", TP_AMB[ambiente])
    _sub(cons, "xServ", "CONSULTAR")
    _sub(cons, "chNFe", chave)
    return cons


def evento_cancelamento(chave: str, cnpj: str, protocolo: str, justificativa: str, ambiente: str, quando,
                        certificado: Certificado, id_lote: int | None = None) -> str:
    """<envEvento> com o cancelamento assinado (o Id é ID + tipo do evento + chave + sequência 01)."""
    from src.fiscal.sefaz.assinatura import assinar
    evento = _no("evento", versao="1.00")                 # sozinho, com o xmlns dele: mesma regra da <NFe> no lote
    inf = _sub(evento, "infEvento")
    inf.set("Id", f"ID110111{chave}01")
    for nome, valor in (("cOrgao", UF_SP), ("tpAmb", TP_AMB[ambiente]), ("CNPJ", cnpj), ("chNFe", chave),
                        ("dhEvento", quando.isoformat(timespec="seconds")), ("tpEvento", "110111"),
                        ("nSeqEvento", "1"), ("verEvento", "1.00")):
        _sub(inf, nome, valor)
    det = _sub(inf, "detEvento")
    det.set("versao", "1.00")
    _sub(det, "descEvento", "Cancelamento")
    _sub(det, "nProt", protocolo)
    _sub(det, "xJust", " ".join(justificativa.split())[:255])
    assinar(evento, inf, certificado)
    lote = int(id_lote or random.randint(1, 10 ** 15 - 1))
    return f'<envEvento xmlns="{NS}" versao="1.00"><idLote>{lote}</idLote>{solto(evento)}</envEvento>'


def corpo_inutilizacao(cnpj: str, serie: int, inicio: int, fim: int, justificativa: str, ambiente: str, ano: int,
                       certificado: Certificado, modelo: str = "65"):
    """<inutNFe> assinado: avisa a SEFAZ que os números de `inicio` a `fim` da série não serão usados.
    Id = ID + cUF + AA + CNPJ + modelo + série(3) + início(9) + fim(9)."""
    import re
    from src.fiscal.sefaz.assinatura import assinar
    cnpj = re.sub(r"\D", "", cnpj or "")
    just = " ".join((justificativa or "").split())
    if len(cnpj) != 14:
        raise ValueError("CNPJ do emitente inválido.")
    if not (0 <= int(serie) <= 999 and 1 <= int(inicio) <= int(fim) <= 999_999_999):
        raise ValueError("Faixa de números inválida.")
    if not 15 <= len(just) <= 255:
        raise ValueError("A justificativa da inutilização precisa ter de 15 a 255 letras.")
    aa = f"{int(ano) % 100:02d}"
    inut = _no("inutNFe", versao=VERSAO)
    inf = _sub(inut, "infInut")
    inf.set("Id", f"ID{UF_SP}{aa}{cnpj}{modelo}{int(serie):03d}{int(inicio):09d}{int(fim):09d}")
    for nome, valor in (("tpAmb", TP_AMB[ambiente]), ("xServ", "INUTILIZAR"), ("cUF", UF_SP), ("ano", aa),
                        ("CNPJ", cnpj), ("mod", modelo), ("serie", str(int(serie))), ("nNFIni", str(int(inicio))),
                        ("nNFFin", str(int(fim))), ("xJust", just)):
        _sub(inf, nome, valor)
    assinar(inut, inf, certificado)
    return inut


def _achar(raiz, nome: str):
    return raiz.find(f".//{{{NS}}}{nome}")


def _texto(raiz, nome: str) -> str:
    no = _achar(raiz, nome)
    return (no.text or "").strip() if no is not None else ""


def ler_retorno(conteudo: bytes, http: int = 200) -> Retorno:
    """Traduz o XML de resposta (status, autorização ou consulta)."""
    try:
        raiz = etree.fromstring(conteudo)
    except etree.XMLSyntaxError:
        return Retorno(None, motivo=f"Resposta ilegível da SEFAZ (HTTP {http}).", http=http)
    ret_evento = _achar(raiz, "retEvento")
    if ret_evento is not None:
        inf = ret_evento.find(f"{{{NS}}}infEvento")
        cstat = (inf.findtext(f"{{{NS}}}cStat") or "").strip()
        situacao = "cancelada" if cstat in EVENTO_REGISTRADO else "rejeitada"
        return Retorno(situacao, cstat, (inf.findtext(f"{{{NS}}}xMotivo") or "").strip(),
                       (inf.findtext(f"{{{NS}}}nProt") or "").strip(), (inf.findtext(f"{{{NS}}}dhRegEvento") or "").strip(),
                       solto(ret_evento).encode("utf-8"), http)
    ret_inut = _achar(raiz, "retInutNFe")
    if ret_inut is not None:
        inf = ret_inut.find(f"{{{NS}}}infInut")
        cstat = (inf.findtext(f"{{{NS}}}cStat") or "").strip()
        return Retorno("inutilizada" if cstat in INUTILIZADA else "rejeitada", cstat,
                       (inf.findtext(f"{{{NS}}}xMotivo") or "").strip(), (inf.findtext(f"{{{NS}}}nProt") or "").strip(),
                       (inf.findtext(f"{{{NS}}}dhRecbto") or "").strip(), solto(ret_inut).encode("utf-8"),
                       http)
    prot = _achar(raiz, "protNFe")
    if prot is not None:
        inf = prot.find(f"{{{NS}}}infProt")
        cstat = (inf.findtext(f"{{{NS}}}cStat") or "").strip()
        motivo = (inf.findtext(f"{{{NS}}}xMotivo") or "").strip()
        situacao = "autorizada" if cstat in AUTORIZADA else "rejeitada"
        return Retorno(situacao, cstat, motivo, (inf.findtext(f"{{{NS}}}nProt") or "").strip(),
                       (inf.findtext(f"{{{NS}}}dhRecbto") or "").strip(), solto(prot).encode("utf-8"), http)
    cstat, motivo = _texto(raiz, "cStat"), _texto(raiz, "xMotivo")
    if cstat == "107":                       # serviço em operação (status)
        return Retorno("em_servico", cstat, motivo, http=http)
    if not cstat or cstat in EM_PROCESSAMENTO or cstat.startswith("1"):
        return Retorno(None, cstat, motivo or f"SEFAZ sem resposta conclusiva (HTTP {http}).", http=http)
    return Retorno("rejeitada", cstat, motivo, http=http)


def cadeia_confiavel() -> str:
    """Arquivo com as autoridades em que o caixa confia para falar com a SEFAZ: as do certifi (padrão do requests) mais
    a cadeia ICP-Brasil, que assina os servidores da SEFAZ e não vem no certifi. Gerado uma vez por versão, na pasta
    temporária; se não der para gravar, cai no padrão do requests."""
    import hashlib
    import tempfile
    from pathlib import Path

    from src.fiscal.sefaz.cadeia_icp import PEM
    try:
        import certifi
        base = Path(certifi.where()).read_text(encoding="utf-8")
    except (ImportError, OSError):
        base = ""
    conteudo = base.rstrip() + "\n" + PEM
    destino = Path(tempfile.gettempdir()) / f"willpdv-cadeia-{hashlib.sha256(conteudo.encode()).hexdigest()[:16]}.pem"
    try:
        if not destino.is_file() or destino.stat().st_size != len(conteudo.encode()):
            temporario = destino.with_suffix(".tmp")
            temporario.write_text(conteudo, encoding="utf-8")
            temporario.replace(destino)
    except OSError:
        return True
    return str(destino)


class ClienteSefaz:
    def __init__(self, certificado: Certificado, ambiente: str, http=None, timeout=(10, 30)):
        if ambiente not in URLS:
            raise ValueError("Ambiente da NFC-e inválido.")
        self.certificado, self.ambiente, self.timeout = certificado, ambiente, timeout
        if http is None:
            import requests as http
        self.http = http

    def _postar(self, servico: str, corpo) -> Retorno:
        arquivo, wsdl, metodo = SERVICOS[servico]
        cabecalho = {"Content-Type": f'application/soap+xml; charset=utf-8; action="{WSDL}{wsdl}/{metodo}"'}
        try:
            with self.certificado.arquivos_pem() as cert:
                r = self.http.post(URLS[self.ambiente] + arquivo, data=envelope(servico, corpo), headers=cabecalho,
                                   cert=cert, timeout=self.timeout, verify=cadeia_confiavel())
        except (OSError, ValueError) as erro:
            return Retorno(None, motivo=f"Sem conexão com a SEFAZ ({type(erro).__name__}).")
        codigo = int(getattr(r, "status_code", 0) or 0)
        if codigo >= 500 and not r.content:
            return Retorno(None, motivo=f"SEFAZ indisponível (HTTP {codigo}).", http=codigo)
        return ler_retorno(r.content, codigo)

    def status(self) -> Retorno:
        return self._postar("status", corpo_status(self.ambiente))

    def autorizar(self, nfe_assinada, id_lote: int | None = None) -> Retorno:
        return self._postar("autorizacao", corpo_autorizacao(nfe_assinada, id_lote))

    def consultar(self, chave: str) -> Retorno:
        return self._postar("consulta", corpo_consulta(chave, self.ambiente))

    def cancelar(self, chave: str, cnpj: str, protocolo: str, justificativa: str, quando) -> Retorno:
        return self._postar("evento", evento_cancelamento(chave, cnpj, protocolo, justificativa, self.ambiente, quando,
                                                          self.certificado))

    def inutilizar(self, cnpj: str, serie: int, inicio: int, fim: int, justificativa: str, ano: int) -> Retorno:
        return self._postar("inutilizacao", corpo_inutilizacao(cnpj, serie, inicio, fim, justificativa, self.ambiente,
                                                               ano, self.certificado))


def nfe_proc(nfe_assinada, xml_protocolo: bytes) -> bytes:
    """O XML que a loja guarda por 5 anos: a nota como foi assinada (com o `xmlns` na <NFe>) mais o protocolo."""
    proc = _no("nfeProc", versao=VERSAO)
    proc.append(etree.fromstring(xml_protocolo))
    casca = etree.tostring(proc, encoding="unicode")
    corte = casca.index(">") + 1                          # logo depois de abrir o <nfeProc ...>
    return ('<?xml version="1.0" encoding="UTF-8"?>' + casca[:corte] + solto(nfe_assinada) + casca[corte:]).encode("utf-8")
