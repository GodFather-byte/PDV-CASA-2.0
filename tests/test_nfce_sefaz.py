"""Emissão própria da NFC-e (SEFAZ-SP): chave, XML 4.00 no schema oficial, assinatura e conversa SOAP (sem rede)."""
import base64
import datetime as dt
import hashlib
import re
import unittest
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import NameOID
from lxml import etree

from src.fiscal.nfce import ErroFiscal
from src.fiscal.sefaz import assinatura, chave, cliente, qrcode, xml_nfce

XSD = Path(__file__).parent / "dados" / "xsd_nfe"
NS = xml_nfce.NS


def certificado_teste(dias=365, senha="1234") -> bytes:
    """Certificado autoassinado no formato A1 (.pfx), só para teste."""
    chave_rsa = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "LOJA TESTE LTDA:12345678000195")])
    agora = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave_rsa.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(agora - dt.timedelta(days=1))
            .not_valid_after(agora + dt.timedelta(days=dias)).sign(chave_rsa, hashes.SHA256()))
    return pkcs12.serialize_key_and_certificates(b"loja", chave_rsa, cert, None,
                                                 serialization.BestAvailableEncryption(senha.encode()))


EMIT = xml_nfce.Emitente(cnpj="12.345.678/0001-95", razao_social="LOJA TESTE LTDA", ie="123.456.789.110", crt="1",
                         logradouro="RUA DAS FLORES", numero="100", bairro="CENTRO", cod_municipio="3534401",
                         municipio="OSASCO", uf="SP", cep="06010-000", nome_fantasia="ADEGA TESTE", fone="(11) 99999-0000")
RESP = xml_nfce.ResponsavelTecnico("12345678000195", "WILLYAN", "suporte@exemplo.com", "11999990000")


def dados(**extra):
    base = {
        "cnpj_emitente": "12345678000195", "data_emissao": "2026-11-14T01:30:00-03:00",
        "natureza_operacao": "VENDA AO CONSUMIDOR", "items": [
            {"numero_item": 1, "codigo_produto": "1", "descricao": "CERVEJA SKOL LATA 350ML", "cfop": "5102",
             "codigo_ncm": "22030000", "unidade_comercial": "UN", "quantidade_comercial": "2",
             "valor_unitario_comercial": "4.5", "unidade_tributavel": "UN", "quantidade_tributavel": "2",
             "valor_unitario_tributavel": "4.5", "valor_bruto": "9.00", "icms_origem": "0",
             "icms_situacao_tributaria": "102", "pis_situacao_tributaria": "49",
             "cofins_situacao_tributaria": "49", "valor_desconto": "0.50", "cest": "0302100"},
            {"numero_item": 2, "codigo_produto": "77", "descricao": "GELO EM CUBO 5KG", "cfop": "5102",
             "codigo_ncm": "22019000", "unidade_comercial": "UN", "quantidade_comercial": "1",
             "valor_unitario_comercial": "15", "unidade_tributavel": "UN", "quantidade_tributavel": "1",
             "valor_unitario_tributavel": "15", "valor_bruto": "15.00", "icms_origem": "0",
             "icms_situacao_tributaria": "500", "pis_situacao_tributaria": "07",
             "cofins_situacao_tributaria": "07", "valor_outras_despesas": "1.50"}],
        "formas_pagamento": [{"forma_pagamento": "01", "valor_pagamento": "10.00"},
                             {"forma_pagamento": "04", "valor_pagamento": "15.00"}],
    }
    base.update(extra)
    return base


def esquema(nome="nfe_v4.00.xsd"):
    return etree.XMLSchema(etree.parse(str(XSD / nome)))


class TestChave(unittest.TestCase):
    def test_digito_e_formato(self):
        emissao = dt.datetime(2026, 11, 14)
        c = chave.montar("35", emissao, "12345678000195", 1, 42, 1, "12345678")
        self.assertEqual(len(c), 44)
        self.assertTrue(c.startswith("35" + "2611" + "12345678000195" + "65" + "001" + "000000042" + "1" + "12345678"))
        self.assertTrue(chave.valida(c))
        self.assertFalse(chave.valida(c[:-1] + str((int(c[-1]) + 1) % 10)))

    def test_resto_zero_ou_um_da_zero(self):
        for base in ("0" * 43, "1" * 43, "3526111234567800019565001000000001100000001"):
            dv = chave.digito(base)
            soma, peso = 0, 2
            for n in reversed(base):
                soma += int(n) * peso
                peso = 2 if peso == 9 else peso + 1
            self.assertEqual(dv, "0" if soma % 11 < 2 else str(11 - soma % 11))

    def test_cnf_nunca_igual_ao_numero(self):
        for _ in range(50):
            self.assertNotEqual(int(chave.codigo_numerico(7)), 7)
            self.assertEqual(len(chave.codigo_numerico(7)), 8)


class TestXmlNfce(unittest.TestCase):
    def montar(self, ambiente="homologacao", **extra):
        return xml_nfce.montar(dados(**extra), EMIT, xml_nfce.Numeracao(1, 42, "12345678"), ambiente,
                               resp_tec=RESP, ver_proc="WillPDV 1.14.7")

    def test_xml_valido_no_schema_oficial_depois_de_assinado(self):
        nfe, ch = self.montar()
        cert = assinatura.Certificado.do_pfx(certificado_teste(), "1234")
        assinatura.assinar(nfe, nfe.find(f"{{{NS}}}infNFe"), cert)
        validador = esquema()
        self.assertTrue(validador.validate(nfe), validador.error_log)
        self.assertTrue(assinatura.verificar(nfe, nfe.find(f"{{{NS}}}infNFe")))
        self.assertEqual(nfe.find(f"{{{NS}}}infNFe").get("Id"), "NFe" + ch)

    def test_totais_qr_code_e_destinatario(self):
        nfe, ch = self.montar(cpf_destinatario="52998224725")
        t = lambda caminho: nfe.findtext(caminho, namespaces={"n": NS})
        self.assertEqual(t(".//n:ICMSTot/n:vProd"), "24.00")
        self.assertEqual(t(".//n:ICMSTot/n:vDesc"), "0.50")
        self.assertEqual(t(".//n:ICMSTot/n:vOutro"), "1.50")
        self.assertEqual(t(".//n:ICMSTot/n:vNF"), "25.00")
        self.assertEqual(t(".//n:qrCode"), f"https://www.homologacao.nfce.fazenda.sp.gov.br/qrcode?p={ch}|3|2")
        self.assertEqual(t(".//n:dest/n:CPF"), "52998224725")
        self.assertEqual(t(".//n:ide/n:tpAmb"), "2")
        self.assertIsNotNone(nfe.find(".//n:detPag/n:card", namespaces={"n": NS}))      # débito leva o grupo card
        self.assertTrue(esquema().validate(self._assinado(nfe)))

    def test_ibs_cbs_no_regime_normal_valido_no_schema_e_somado(self):
        itens = dados()["items"]
        itens[0].update(ibs_cbs_situacao_tributaria="000", ibs_cbs_classificacao_tributaria="000001")
        itens[1].update(ibs_cbs_situacao_tributaria="410", ibs_cbs_classificacao_tributaria="410001")
        normal = xml_nfce.Emitente(**{**EMIT.__dict__, "crt": "3"})
        itens[0]["icms_situacao_tributaria"] = "40"
        itens[1]["icms_situacao_tributaria"] = "41"
        aliq = {"ibs_uf": "0.10", "ibs_mun": "0.00", "cbs": "0.90"}
        nfe, _ = xml_nfce.montar(dados(items=itens), normal, xml_nfce.Numeracao(1, 7, "12345678"), "homologacao",
                                 ibscbs=aliq)
        g = nfe.find(f".//{{{NS}}}det/{{{NS}}}imposto/{{{NS}}}IBSCBS")
        self.assertEqual((g.findtext(f"{{{NS}}}CST"), g.findtext(f"{{{NS}}}cClassTrib")), ("000", "000001"))
        # item 1: 9,00 - 0,50 de desconto = 8,50 de base; IBS 0,1% = 0,01 (0,0085 arredonda); CBS 0,9% = 0,08
        self.assertEqual(g.findtext(f".//{{{NS}}}vBC"), "8.50")
        self.assertEqual(g.findtext(f".//{{{NS}}}pIBSUF"), "0.10")
        self.assertEqual(g.findtext(f".//{{{NS}}}vIBSUF"), "0.01")
        self.assertEqual(g.findtext(f".//{{{NS}}}vCBS"), "0.08")
        tot = nfe.find(f".//{{{NS}}}IBSCBSTot")
        self.assertEqual(tot.findtext(f"{{{NS}}}vBCIBSCBS"), "8.50")              # item imune (410) não soma base
        self.assertEqual(tot.findtext(f"{{{NS}}}gCBS/{{{NS}}}vCBS"), "0.08")
        assinatura.assinar(nfe, nfe.find(f"{{{NS}}}infNFe"), assinatura.Certificado.do_pfx(certificado_teste(), "1234"))
        self.assertTrue(esquema().validate(nfe), esquema().error_log)

    def test_ibs_cbs_cst_sem_suporte_e_classe_invalida_avisam(self):
        itens = dados()["items"]
        itens[0].update(ibs_cbs_situacao_tributaria="200", ibs_cbs_classificacao_tributaria="200001")
        with self.assertRaisesRegex(ErroFiscal, "CST 200"):
            xml_nfce.montar(dados(items=itens), EMIT, xml_nfce.Numeracao(1, 7, "12345678"), "homologacao",
                            ibscbs={"ibs_uf": "0.10", "ibs_mun": "0", "cbs": "0.90"})
        itens[0].update(ibs_cbs_situacao_tributaria="000", ibs_cbs_classificacao_tributaria="1")
        with self.assertRaisesRegex(ErroFiscal, "cClassTrib"):
            xml_nfce.montar(dados(items=itens), EMIT, xml_nfce.Numeracao(1, 7, "12345678"), "homologacao",
                            ibscbs={"ibs_uf": "0.10", "ibs_mun": "0", "cbs": "0.90"})

    def _assinado(self, nfe):
        assinatura.assinar(nfe, nfe.find(f"{{{NS}}}infNFe"), assinatura.Certificado.do_pfx(certificado_teste(), "1234"))
        return nfe

    def test_regime_normal_e_cst_sem_suporte(self):
        normal = xml_nfce.Emitente(**{**EMIT.__dict__, "crt": "3"})
        itens = dados()["items"]
        itens[0]["icms_situacao_tributaria"], itens[1]["icms_situacao_tributaria"] = "60", "40"
        nfe, _ = xml_nfce.montar(dados(items=itens), normal, xml_nfce.Numeracao(1, 1, "00000002"), "producao")
        self.assertTrue(esquema().validate(self._assinado(nfe)), esquema().error_log)
        itens[0]["icms_situacao_tributaria"] = "00"
        with self.assertRaisesRegex(ErroFiscal, "ainda não é emitida"):
            xml_nfce.montar(dados(items=itens), normal, xml_nfce.Numeracao(1, 1, "00000002"), "producao")
        itens[0]["icms_situacao_tributaria"], itens[0]["pis_situacao_tributaria"] = "60", "01"
        with self.assertRaisesRegex(ErroFiscal, "precisa de alíquota"):
            xml_nfce.montar(dados(items=itens), normal, xml_nfce.Numeracao(1, 1, "00000002"), "producao")

    def test_dados_da_loja_incompletos_e_fora_de_sp(self):
        with self.assertRaisesRegex(ErroFiscal, "código do município"):
            xml_nfce.montar(dados(), xml_nfce.Emitente(**{**EMIT.__dict__, "cod_municipio": ""}),
                            xml_nfce.Numeracao(1, 1, "00000002"), "producao")
        with self.assertRaisesRegex(ErroFiscal, "só SP"):
            xml_nfce.montar(dados(), xml_nfce.Emitente(**{**EMIT.__dict__, "uf": "RJ"}),
                            xml_nfce.Numeracao(1, 1, "00000002"), "producao")

    def test_consumidor_com_cnpj_valido_no_schema(self):
        nfe, _ = self.montar(cnpj_destinatario="11222333000181")
        dest = nfe.find(f".//{{{NS}}}dest")
        self.assertEqual((dest.findtext(f"{{{NS}}}CNPJ"), dest.find(f"{{{NS}}}CPF"), dest.findtext(f"{{{NS}}}indIEDest")),
                         ("11222333000181", None, "9"))
        assinatura.assinar(nfe, nfe.find(f"{{{NS}}}infNFe"), assinatura.Certificado.do_pfx(certificado_teste(), "1234"))
        self.assertTrue(esquema().validate(nfe), esquema().error_log)

    def test_pix_e_cartao_levam_o_grupo_card(self):
        """Rejeição 391 na SEFAZ-SP: Pix (17), como crédito e débito, exige o grupo `card`; dinheiro não leva."""
        nfe, _ = self.montar(formas_pagamento=[{"forma_pagamento": "17", "valor_pagamento": "10.00"},
                                               {"forma_pagamento": "03", "valor_pagamento": "5.00"},
                                               {"forma_pagamento": "01", "valor_pagamento": "10.00"}])
        tem = {d.findtext(f"{{{NS}}}tPag"): d.findtext(f"{{{NS}}}card/{{{NS}}}tpIntegra")
               for d in nfe.iter(f"{{{NS}}}detPag")}
        self.assertEqual(tem, {"17": "2", "03": "2", "01": None})
        assinatura.assinar(nfe, nfe.find(f"{{{NS}}}infNFe"), assinatura.Certificado.do_pfx(certificado_teste(), "1234"))
        self.assertTrue(esquema().validate(nfe), esquema().error_log)

    def test_pagamento_que_nao_fecha(self):
        with self.assertRaisesRegex(ErroFiscal, "não fecham"):
            self.montar(formas_pagamento=[{"forma_pagamento": "01", "valor_pagamento": "20.00"}])


class TestCertificado(unittest.TestCase):
    def test_senha_errada_e_validade(self):
        pfx = certificado_teste(dias=30)
        with self.assertRaises(assinatura.ErroCertificado):
            assinatura.Certificado.do_pfx(pfx, "errada")
        cert = assinatura.Certificado.do_pfx(pfx, "1234")
        self.assertFalse(cert.vencido())
        self.assertTrue(cert.vencido(dt.datetime.now(dt.timezone.utc) + dt.timedelta(days=60)))
        self.assertIn("LOJA TESTE", cert.titular)

    def test_arquivos_pem_sao_apagados(self):
        cert = assinatura.Certificado.do_pfx(certificado_teste(), "1234")
        with cert.arquivos_pem() as (c, k):
            self.assertTrue(Path(c).exists() and Path(k).exists())
        self.assertFalse(Path(c).exists() or Path(k).exists())

    def test_assinatura_adulterada_nao_confere(self):
        nfe, _ = xml_nfce.montar(dados(), EMIT, xml_nfce.Numeracao(1, 9, "00000010"), "homologacao")
        inf = nfe.find(f"{{{NS}}}infNFe")
        assinatura.assinar(nfe, inf, assinatura.Certificado.do_pfx(certificado_teste(), "1234"))
        inf.find(f".//{{{NS}}}vNF").text = "1.00"
        self.assertFalse(assinatura.verificar(nfe, inf))


def signed_info_a_mao(ident: str, digest: str) -> bytes:
    """O <SignedInfo> canônico escrito à mão, como manda o C14N: xmlns nele mesmo e tags vazias abertas e fechadas."""
    a = assinatura
    return (f'<SignedInfo xmlns="{a.DS}"><CanonicalizationMethod Algorithm="{a.C14N}"></CanonicalizationMethod>'
            f'<SignatureMethod Algorithm="{a.RSA_SHA1}"></SignatureMethod><Reference URI="#{ident}"><Transforms>'
            f'<Transform Algorithm="{a.ENVELOPED}"></Transform><Transform Algorithm="{a.C14N}"></Transform>'
            f'</Transforms><DigestMethod Algorithm="{a.SHA1}"></DigestMethod><DigestValue>{digest}</DigestValue>'
            '</Reference></SignedInfo>').encode()


def confere_sem_o_programa(caso, texto: bytes, alvo: str, certificado) -> None:
    """Confere resumo e assinatura de um documento assinado SEM usar o `_c14n` do programa: o canônico do elemento
    assinado sai do próprio texto (com o xmlns que ele herda da raiz) e o do SignedInfo é escrito à mão.

    A rejeição 297 só apareceu na SEFAZ porque o teste antigo conferia a assinatura com a mesma conta que a fez."""
    ini = texto.index(f"<{alvo} ".encode())
    fim = texto.index(f"</{alvo}>".encode()) + len(alvo) + 3
    canonico = f'<{alvo} xmlns="{NS}" '.encode() + texto[ini + len(alvo) + 2:fim]
    digest = base64.b64encode(hashlib.sha1(canonico).digest()).decode()
    caso.assertIn(f"<DigestValue>{digest}</DigestValue>".encode(), texto)
    ident = re.search(rb' Id="([^"]+)"', texto[ini:fim]).group(1).decode()
    valor = base64.b64decode(re.search(rb"<SignatureValue>([^<]+)</SignatureValue>", texto).group(1))
    certificado.cert.public_key().verify(valor, signed_info_a_mao(ident, digest), padding.PKCS1v15(), hashes.SHA1())


class TestCanonico(unittest.TestCase):
    def test_canonico_de_um_pedaco_da_arvore(self):
        """C14N 1.0 de um elemento que herda o namespace do pai: declarações em escopo no próprio elemento, atributos
        em ordem, tag vazia aberta e fechada, e nenhum `xmlns=""` nos netos (o que o lxml põe se receber o pedaço)."""
        doc = etree.fromstring('<a xmlns="urn:x" xmlns:p="urn:p"><b z="1" a="2"><c><d>t &amp; u</d><e/></c></b></a>')
        self.assertEqual(assinatura._c14n(doc[0]),
                         b'<b xmlns="urn:x" xmlns:p="urn:p" a="2" z="1"><c><d>t &amp; u</d><e></e></c></b>')

    def test_nota_assinada_confere_sem_usar_o_canonico_do_programa(self):
        cert = assinatura.Certificado.do_pfx(certificado_teste(), "1234")
        itens = dados()["items"]
        itens[1]["descricao"] = "AÇAÍ & GRANOLA 500ML"                 # acento e & passam pelo resumo
        nfe, ch = xml_nfce.montar(dados(items=itens), EMIT, xml_nfce.Numeracao(1, 9, "00000010"), "homologacao")
        inf = nfe.find(f"{{{NS}}}infNFe")
        self.assertNotIn(b'xmlns=""', assinatura._c14n(inf))
        assinatura.assinar(nfe, inf, cert)
        texto = xml_nfce.texto(nfe)
        self.assertIn("AÇAÍ &amp; GRANOLA 500ML".encode(), texto)
        self.assertTrue(texto.startswith(f'<NFe xmlns="{NS}"><infNFe Id="NFe{ch}" versao="4.00">'.encode()))
        confere_sem_o_programa(self, texto, "infNFe", cert)
        self.assertTrue(assinatura.verificar(nfe, inf))


class RespostaFalsa:
    def __init__(self, conteudo: bytes, status=200):
        self.content, self.status_code = conteudo, status


class HttpFalso:
    def __init__(self, resposta):
        self.resposta, self.chamadas = resposta, []

    def post(self, url, **kw):
        self.chamadas.append((url, kw))
        if isinstance(self.resposta, Exception):
            raise self.resposta
        return self.resposta


def soap(corpo: str) -> bytes:
    return (f'<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope"><soap:Body>'
            f'<nfeResultMsg xmlns="http://www.portalfiscal.inf.br/nfe/wsdl/NFeAutorizacao4">{corpo}</nfeResultMsg>'
            f'</soap:Body></soap:Envelope>').encode()


AUTORIZADO = soap(
    '<retEnviNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><tpAmb>2</tpAmb><verAplic>SP</verAplic>'
    '<cStat>104</cStat><xMotivo>Lote processado</xMotivo><cUF>35</cUF><dhRecbto>2026-11-14T01:30:05-03:00</dhRecbto>'
    '<protNFe versao="4.00"><infProt><tpAmb>2</tpAmb><verAplic>SP</verAplic><chNFe>{ch}</chNFe>'
    '<dhRecbto>2026-11-14T01:30:05-03:00</dhRecbto><nProt>135260000000001</nProt><digVal>x</digVal>'
    '<cStat>100</cStat><xMotivo>Autorizado o uso da NF-e</xMotivo></infProt></protNFe></retEnviNFe>')


class TestCliente(unittest.TestCase):
    def setUp(self):
        self.cert = assinatura.Certificado.do_pfx(certificado_teste(), "1234")
        self.nfe, self.ch = xml_nfce.montar(dados(), EMIT, xml_nfce.Numeracao(1, 42, "12345678"), "homologacao")
        assinatura.assinar(self.nfe, self.nfe.find(f"{{{NS}}}infNFe"), self.cert)

    def test_autorizacao_sincrona_monta_lote_valido_e_le_o_protocolo(self):
        http = HttpFalso(RespostaFalsa(AUTORIZADO.replace(b"{ch}", self.ch.encode())))
        ret = cliente.ClienteSefaz(self.cert, "homologacao", http=http).autorizar(self.nfe, id_lote=7)
        self.assertEqual((ret.situacao, ret.cstat, ret.protocolo), ("autorizada", "100", "135260000000001"))
        url, kw = http.chamadas[0]
        self.assertEqual(url, "https://homologacao.nfce.fazenda.sp.gov.br/ws/NFeAutorizacao4.asmx")
        self.assertIn('action="http://www.portalfiscal.inf.br/nfe/wsdl/NFeAutorizacao4/nfeAutorizacaoLote"',
                      kw["headers"]["Content-Type"])
        self.assertEqual(len(kw["cert"]), 2)
        # O servidor da SEFAZ é conferido com a cadeia ICP-Brasil (além das autoridades do certifi).
        cadeia = Path(kw["verify"]).read_text(encoding="utf-8")
        self.assertIn("Autoridade Certificadora Raiz Brasileira v10", cadeia)
        self.assertGreater(cadeia.count("BEGIN CERTIFICATE"), 150)
        # A SEFAZ separa a nota do lote antes de conferir a assinatura (MOC, "Declaração namespace"): a <NFe> vai com
        # o xmlns dela e byte a byte igual ao que foi assinado e guardado, dentro do envelope no formato do Manual.
        corpo = kw["data"]
        self.assertTrue(corpo.startswith(b'<?xml version="1.0" encoding="utf-8"?><soap12:Envelope '), corpo[:90])
        pedaco = corpo[corpo.index(b"<NFe"):corpo.index(b"</NFe>") + len(b"</NFe>")]
        self.assertEqual(pedaco, xml_nfce.texto(self.nfe))
        self.assertTrue(pedaco.startswith(f'<NFe xmlns="{NS}"><infNFe Id="NFe{self.ch}" versao="4.00">'.encode()))
        confere_sem_o_programa(self, pedaco, "infNFe", self.cert)
        solta = etree.fromstring(pedaco)
        self.assertTrue(assinatura.verificar(solta, solta.find(f"{{{NS}}}infNFe")))
        envi = etree.fromstring(kw["data"]).find(f".//{{{NS}}}enviNFe")
        self.assertTrue(esquema("enviNFe_v4.00.xsd").validate(envi), esquema("enviNFe_v4.00.xsd").error_log)
        # O XML guardado (nfeProc): a nota como foi assinada e o protocolo sem os prefixos do envelope da SEFAZ.
        guardado = cliente.nfe_proc(self.nfe, ret.xml_protocolo)
        self.assertIn(pedaco, guardado)
        self.assertNotIn(b"xmlns:soap", guardado)
        proc = etree.fromstring(guardado)
        self.assertEqual([etree.QName(filho).localname for filho in proc], ["NFe", "protNFe"])
        self.assertEqual(proc.findtext(f".//{{{NS}}}nProt"), "135260000000001")

    def test_rejeicao_falta_de_rede_e_status(self):
        rejeitada = soap('<retEnviNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><cStat>104</cStat>'
                         '<protNFe versao="4.00"><infProt><cStat>539</cStat><xMotivo>Duplicidade de NF-e</xMotivo>'
                         '</infProt></protNFe></retEnviNFe>')
        ret = cliente.ClienteSefaz(self.cert, "homologacao", http=HttpFalso(RespostaFalsa(rejeitada))).autorizar(self.nfe)
        self.assertEqual((ret.situacao, ret.cstat), ("rejeitada", "539"))
        ret = cliente.ClienteSefaz(self.cert, "homologacao", http=HttpFalso(OSError("sem rede"))).autorizar(self.nfe)
        self.assertIsNone(ret.situacao)
        status = soap('<retConsStatServ xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><cStat>107</cStat>'
                      '<xMotivo>Servico em Operacao</xMotivo></retConsStatServ>')
        http = HttpFalso(RespostaFalsa(status))
        self.assertEqual(cliente.ClienteSefaz(self.cert, "producao", http=http).status().situacao, "em_servico")
        self.assertTrue(http.chamadas[0][0].endswith("nfce.fazenda.sp.gov.br/ws/NFeStatusServico4.asmx"))
        cons = etree.fromstring(http.chamadas[0][1]["data"]).find(f".//{{{NS}}}consStatServ")
        self.assertTrue(esquema("consStatServ_v4.00.xsd").validate(cons))

    def test_lote_em_processamento_nao_e_rejeicao(self):
        lote = soap('<retEnviNFe xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><cStat>103</cStat>'
                    '<xMotivo>Lote recebido com sucesso</xMotivo></retEnviNFe>')
        ret = cliente.ler_retorno(lote)
        self.assertIsNone(ret.situacao)
        self.assertEqual(cliente.ler_retorno(b"<html>erro").situacao, None)


class TestEventoEConsulta(unittest.TestCase):
    def test_cancelamento_e_consulta_validos_no_schema(self):
        cert = assinatura.Certificado.do_pfx(certificado_teste(), "1234")
        ch = chave.montar("35", dt.datetime(2026, 11, 14), "12345678000195", 1, 5, 1, "00000099")
        envio = cliente.evento_cancelamento(ch, "12345678000195", "135260000000777", "Cliente desistiu da compra",
                                            "homologacao", dt.datetime(2026, 11, 14, 2, 0, tzinfo=dt.timezone(
                                                dt.timedelta(hours=-3))), cert, id_lote=1)
        # O <evento> vai com o xmlns dele, como a <NFe> no lote (sem isso a SEFAZ-SP devolve 297 no cancelamento).
        self.assertTrue(envio.startswith(f'<envEvento xmlns="{NS}" versao="1.00"><idLote>1</idLote>'
                                         f'<evento xmlns="{NS}" versao="1.00"><infEvento Id="ID110111{ch}01">'), envio[:200])
        validador = esquema("envEventoCancNFe_v1.00.xsd")
        self.assertTrue(validador.validate(etree.fromstring(envio)), validador.error_log)
        pedaco = envio[envio.index("<evento"):envio.index("</evento>") + len("</evento>")].encode()
        confere_sem_o_programa(self, pedaco, "infEvento", cert)
        evento = etree.fromstring(pedaco)
        self.assertTrue(assinatura.verificar(evento, evento.find(f"{{{NS}}}infEvento")))
        # Inutilização: o <inutNFe> assinado, como vai dentro do envelope.
        inut = cliente.envelope("inutilizacao", cliente.corpo_inutilizacao(
            "12345678000195", 1, 5, 6, "Numeros pulados por falha no sistema", "homologacao", 2026, cert))
        pedaco = inut[inut.index(b"<inutNFe"):inut.index(b"</inutNFe>") + len(b"</inutNFe>")]
        self.assertTrue(pedaco.startswith(f'<inutNFe xmlns="{NS}" versao="4.00"><infInut Id="ID35'.encode()), pedaco[:90])
        self.assertTrue(esquema("inutNFe_v4.00.xsd").validate(etree.fromstring(pedaco)))
        confere_sem_o_programa(self, pedaco, "infInut", cert)
        consulta = cliente.corpo_consulta(ch, "producao")
        self.assertTrue(esquema("consSitNFe_v4.00.xsd").validate(consulta), esquema("consSitNFe_v4.00.xsd").error_log)

    def test_retorno_do_evento(self):
        ret = cliente.ler_retorno(soap(
            f'<retEnvEvento xmlns="{NS}" versao="1.00"><cStat>128</cStat><retEvento versao="1.00"><infEvento>'
            '<cStat>135</cStat><xMotivo>Evento registrado e vinculado a NF-e</xMotivo><nProt>135260000000999</nProt>'
            '</infEvento></retEvento></retEnvEvento>'))
        self.assertEqual((ret.situacao, ret.cstat, ret.protocolo), ("cancelada", "135", "135260000000999"))


class TestQrCode(unittest.TestCase):
    def test_urls_de_sp(self):
        self.assertEqual(qrcode.url_online("1" * 44, "producao"),
                         "https://www.nfce.fazenda.sp.gov.br/qrcode?p=" + "1" * 44 + "|3|1")
        self.assertEqual(qrcode.url_chave("homologacao"), "https://www.homologacao.nfce.fazenda.sp.gov.br/NFCeConsultaPublica")


# ---------------------------------------------------------------- provedor próprio dentro da fila real do caixa
import tempfile                                                       # noqa: E402

from src.controllers.fiscal_controller import FiscalController       # noqa: E402
from src.core import formatacao as fmt                                # noqa: E402
from src.core.erros import ErroNegocio                                # noqa: E402
from src.fiscal.sefaz.provedor import EmissaoPropria                  # noqa: E402
from tests.test_nfce import BaseNfce                                  # noqa: E402


class ClienteFalso:
    """Faz o papel da SEFAZ: guarda o que foi enviado e responde na ordem combinada."""

    def __init__(self, *respostas):
        self.respostas, self.enviadas, self.consultas, self.cancelamentos = list(respostas), [], [], []
        self.status_respostas, self.inutilizacoes = [], []

    def status(self):
        if self.status_respostas:
            return self.status_respostas.pop(0)
        return cliente.Retorno("em_servico", "107", "Servico em Operacao")

    def inutilizar(self, cnpj, serie, inicio, fim, justificativa, ano):
        self.inutilizacoes.append((cnpj, serie, inicio, fim, justificativa, ano))
        return self._proxima(cliente.Retorno("inutilizada", "102", "Inutilizacao de numero homologado",
                                             "135260000000999"))

    def _proxima(self, padrao):
        return self.respostas.pop(0) if self.respostas else padrao

    def autorizar(self, nfe):
        self.enviadas.append(nfe)
        ch = nfe.find(f"{{{NS}}}infNFe").get("Id")[3:]
        return self._proxima(protocolo(ch))

    def consultar(self, ch):
        self.consultas.append(ch)
        return self._proxima(cliente.Retorno("rejeitada", "217", "NF-e nao consta na base de dados da SEFAZ"))

    def cancelar(self, ch, cnpj, prot, justificativa, quando):
        self.cancelamentos.append((ch, cnpj, prot, justificativa))
        return self._proxima(cliente.Retorno("cancelada", "135", "Evento registrado e vinculado a NF-e"))


def protocolo(ch, cstat="100"):
    xml = (f'<protNFe xmlns="{NS}" versao="4.00"><infProt><tpAmb>2</tpAmb><verAplic>SP</verAplic><chNFe>{ch}</chNFe>'
           f'<dhRecbto>2026-11-14T01:30:05-03:00</dhRecbto><nProt>135260000000777</nProt><digVal>x</digVal>'
           f'<cStat>{cstat}</cStat><xMotivo>Autorizado o uso da NF-e</xMotivo></infProt></protNFe>').encode()
    return cliente.ler_retorno(soap(f'<retEnviNFe xmlns="{NS}" versao="4.00"><cStat>104</cStat>'
                                    + xml.decode() + '</retEnviNFe>'))


class SefazDeMentira:
    """HTTP no lugar da SEFAZ para o caminho inteiro (fila, provedor e o cliente de verdade): guarda o corpo de cada
    chamada e responde conforme o serviço. Com `fora = True` é a internet caída."""

    def __init__(self):
        self.corpos, self.fora = {}, False

    def post(self, url, **kw):
        if self.fora:
            raise OSError("sem rede")
        servico, corpo = url.rsplit("/", 1)[1], kw["data"]
        self.corpos.setdefault(servico, []).append(corpo)
        if servico.startswith("NFeStatusServico"):
            return RespostaFalsa(soap(f'<retConsStatServ xmlns="{NS}" versao="4.00"><cStat>107</cStat>'
                                      '<xMotivo>Servico em Operacao</xMotivo></retConsStatServ>'))
        if servico.startswith("NFeAutorizacao"):
            ch = re.search(rb'<infNFe Id="NFe(\d{44})"', corpo).group(1).decode()
            return RespostaFalsa(soap(
                f'<retEnviNFe xmlns="{NS}" versao="4.00"><cStat>104</cStat><protNFe versao="4.00"><infProt>'
                f'<tpAmb>2</tpAmb><verAplic>SP</verAplic><chNFe>{ch}</chNFe><dhRecbto>2026-11-14T01:30:05-03:00</dhRecbto>'
                '<nProt>135260000000777</nProt><digVal>x</digVal><cStat>100</cStat>'
                '<xMotivo>Autorizado o uso da NF-e</xMotivo></infProt></protNFe></retEnviNFe>'))
        if servico.startswith("NFeRecepcaoEvento"):
            return RespostaFalsa(soap(
                f'<retEnvEvento xmlns="{NS}" versao="1.00"><cStat>128</cStat><retEvento versao="1.00"><infEvento>'
                '<cStat>135</cStat><xMotivo>Evento registrado e vinculado a NF-e</xMotivo><nProt>135260000000999</nProt>'
                '</infEvento></retEvento></retEnvEvento>'))
        return RespostaFalsa(soap(f'<retConsSitNFe xmlns="{NS}" versao="4.00"><cStat>217</cStat>'
                                  '<xMotivo>NF-e nao consta na base de dados da SEFAZ</xMotivo></retConsSitNFe>'))


def recorte(corpo: bytes, nome: str) -> bytes:
    """O documento `nome` como está escrito dentro do envelope enviado (é esse texto que a SEFAZ confere)."""
    return corpo[corpo.index(f"<{nome} ".encode()):corpo.index(f"</{nome}>".encode()) + len(nome) + 3]


class TestEmissaoPropriaNaFila(BaseNfce):
    def setUp(self):
        super().setUp()
        self.pasta = tempfile.mkdtemp()
        self.banco.executar("UPDATE loja SET bairro = 'CENTRO', cep = '01001-000' WHERE id = 1")
        for chave_cfg, valor in (("nfce_provedor", "propria"), ("nfce_regime_tributario", "simples_nacional"),
                                 ("nfce_cod_municipio", "3550308"), ("nfce_endereco_numero", "10"),
                                 ("nfce_proximo_numero_homologacao", "41")):
            self.banco.cfg_set(chave_cfg, valor)
        self.sefaz = ClienteFalso()
        self.propria = EmissaoPropria(self.banco, "homologacao", cliente=self.sefaz,
                                      certificado=assinatura.Certificado.do_pfx(certificado_teste(), "1234"),
                                      pasta=self.pasta)
        self.fiscal = FiscalController(self.banco, self.propria)

    def test_autoriza_numera_guarda_o_xml_e_cancela(self):
        vid = self.fechar((self.skol, 2))
        self.fiscal.processar()
        nota = self.nota(vid)
        self.assertEqual((nota["situacao"], nota["numero"], nota["serie"]), ("autorizada", "41", "1"))
        self.assertTrue(chave.valida(nota["chave"]))
        self.assertTrue(nota["qrcode_url"].endswith(f"?p={nota['chave']}|3|2"))
        self.assertEqual(self.banco.cfg("nfce_proximo_numero_homologacao"), "42")
        proc = etree.parse(nota["caminho_xml"]).getroot()
        self.assertEqual(proc.tag, f"{{{NS}}}nfeProc")
        nfe = proc.find(f"{{{NS}}}NFe")
        self.assertTrue(esquema().validate(nfe), esquema().error_log)
        self.assertTrue(assinatura.verificar(nfe, nfe.find(f"{{{NS}}}infNFe")))
        # O protocolo de autorização fica na nota e sai impresso no cupom fiscal, com a data da autorização.
        self.assertEqual(nota["protocolo"], "135260000000777")
        from src.fiscal import danfe
        cupom = danfe.texto(self.banco, dict(nota), largura=48)[0]
        self.assertIn("Protocolo de autorização: 135260000000777", cupom)
        self.assertIn("Data de autorização:", cupom)
        self.assertNotIn("Via do", cupom)
        self.fiscal.cancelar(nota["id"], "Cliente desistiu da compra no caixa")
        self.assertEqual(self.nota(vid)["situacao"], "cancelada")
        self.assertEqual(self.sefaz.cancelamentos[0][2], "135260000000777")

    def test_caminho_inteiro_manda_a_nota_como_foi_assinada_e_guardada(self):
        """Venda, fila, provedor e o cliente de verdade até o HTTP: o que chega à SEFAZ é, byte a byte, a nota guardada,
        e a assinatura confere sem o programa. Vale para a nota normal, a de contingência e o cancelamento."""
        cert = assinatura.Certificado.do_pfx(certificado_teste(), "1234")
        http = SefazDeMentira()
        propria = EmissaoPropria(self.banco, "homologacao", certificado=cert, pasta=self.pasta,
                                 cliente=cliente.ClienteSefaz(cert, "homologacao", http=http))
        fiscal = FiscalController(self.banco, propria)
        vid = self.fechar((self.skol, 2))
        fiscal.processar()
        nota = self.nota(vid)
        self.assertEqual(nota["situacao"], "autorizada", dict(nota))
        enviada = recorte(http.corpos["NFeAutorizacao4.asmx"][0], "NFe")
        self.assertTrue(enviada.startswith(f'<NFe xmlns="{NS}"><infNFe Id="NFe{nota["chave"]}" versao="4.00">'.encode()))
        confere_sem_o_programa(self, enviada, "infNFe", cert)
        guardada = Path(self.pasta) / "homologacao" / f"{nota['chave']}-assinada.xml"
        self.assertEqual(guardada.read_bytes(), enviada)
        self.assertIn(enviada, Path(nota["caminho_xml"]).read_bytes())            # o nfeProc dos 5 anos
        fiscal.cancelar(nota["id"], "Cliente desistiu da compra no caixa")
        self.assertEqual(self.nota(vid)["situacao"], "cancelada")
        confere_sem_o_programa(self, recorte(http.corpos["NFeRecepcaoEvento4.asmx"][0], "evento"), "infEvento", cert)
        # Internet caída: nota de contingência assinada na hora; quando volta, vai o MESMO texto guardado.
        http.fora, propria._online_ate = True, 0.0
        vid = self.fechar((self.skol, 1))
        fiscal.processar()
        nota = self.nota(vid)
        self.assertEqual((nota["situacao"], nota["chave"][34]), ("pendente", "9"), dict(nota))
        guardada = (Path(self.pasta) / "homologacao" / f"{nota['chave']}-assinada.xml").read_bytes()
        confere_sem_o_programa(self, guardada, "infNFe", cert)
        http.fora = False
        self.banco.executar("UPDATE nfce_notas SET proxima_tentativa = NULL")
        fiscal.processar()
        self.assertEqual(self.nota(vid)["situacao"], "autorizada")
        self.assertEqual(recorte(http.corpos["NFeAutorizacao4.asmx"][1], "NFe"), guardada)

    def test_resposta_perdida_consulta_antes_de_reenviar_e_nao_gasta_numero(self):
        self.sefaz.respostas = [cliente.Retorno(None, motivo="Sem conexão com a SEFAZ (ConnectionError).")]
        vid = self.fechar((self.skol, 1))
        self.fiscal.processar()
        nota = self.nota(vid)
        self.assertEqual((nota["situacao"], nota["numero"]), ("pendente", "41"))
        primeira_chave = nota["chave"]
        self.sefaz.respostas = [protocolo(primeira_chave)]          # a SEFAZ tinha autorizado: a consulta acha
        self.banco.executar("UPDATE nfce_notas SET proxima_tentativa = NULL")
        self.fiscal.processar()
        nota = self.nota(vid)
        self.assertEqual((nota["situacao"], nota["chave"]), ("autorizada", primeira_chave))
        self.assertEqual(len(self.sefaz.enviadas), 1)                    # não reenviou
        self.assertEqual(self.banco.cfg("nfce_proximo_numero_homologacao"), "42")

    def test_rejeicao_e_cadastro_incompleto(self):
        self.sefaz.respostas = [cliente.Retorno("rejeitada", "778", "Informado NCM inexistente")]
        vid = self.fechar((self.skol, 1))
        self.fiscal.processar()
        nota = self.nota(vid)
        self.assertEqual(nota["situacao"], "rejeitada")
        self.assertIn("778", nota["mensagem"])
        self.banco.cfg_set("nfce_cod_municipio", "")
        vid2 = self.fechar((self.agua, 1))
        self.fiscal.processar()
        self.assertEqual(self.nota(vid2)["situacao"], "erro")
        self.assertIn("código do município", self.nota(vid2)["mensagem"])

    def test_sefaz_fora_emite_em_contingencia_imprime_e_transmite_o_mesmo_xml_depois(self):
        self.sefaz.status_respostas = [cliente.Retorno(None, motivo="Sem conexão com a SEFAZ (ConnectionError).")]
        self.banco.cfg_set("nfce_imprimir", "1")
        vid = self.fechar((self.skol, 2))
        self.fiscal.processar()
        nota = self.nota(vid)
        self.assertEqual((nota["situacao"], nota["numero"]), ("pendente", "41"))
        self.assertTrue(nota["contingencia_em"])
        self.assertEqual(nota["chave"][34], "9")
        self.assertEqual(self.sefaz.enviadas, [])                         # nada foi enviado on-line
        self.assertIn("|3|2|", nota["qrcode_url"])
        self.assertEqual(len(nota["qrcode_url"].split("?p=")[1].split("|")), 8)
        self.assertEqual(nota["impressa"], 1)                             # cupom saiu na hora
        from src.fiscal import danfe
        self.assertIn("EMITIDA EM CONTINGÊNCIA", danfe.texto(self.banco, dict(nota))[0])
        # Em contingência saem duas vias, com a data da emissão (ainda não há autorização nem protocolo).
        via = danfe.texto(self.banco, dict(nota), largura=48, via="Via do estabelecimento")[0]
        self.assertIn("Via do estabelecimento", via)
        self.assertNotIn("Protocolo de autorização", via)
        self.assertIn(fmt.fmt_datahora(nota["contingencia_em"]), via)
        normal = dict(nota, contingencia_em=None)
        self.assertGreater(len(danfe.escpos(self.banco, dict(nota))), 1.8 * len(danfe.escpos(self.banco, normal)))
        self.assertEqual(self.fiscal.contingencias()["atrasadas"], 0)
        self.banco.executar("UPDATE nfce_notas SET contingencia_em = ? WHERE id = ?",
                            (fmt.somar_dias(fmt.hoje()[:10], -4) + " 10:00:00", nota["id"]))
        self.assertEqual(self.fiscal.contingencias()["atrasadas"], 1)
        self.banco.executar("UPDATE nfce_notas SET contingencia_em = ? WHERE id = ?", (nota["contingencia_em"], nota["id"]))
        self.assertEqual(self.fiscal.contingencias()["pendentes"], 1)
        impressos = self.banco.valor("SELECT COUNT(*) FROM fila_impressao")
        # a internet voltou: consulta (não consta), envia o XML guardado e autoriza sem reimprimir
        self.banco.executar("UPDATE nfce_notas SET proxima_tentativa = NULL")
        self.fiscal.processar()
        depois = self.nota(vid)
        self.assertEqual((depois["situacao"], depois["chave"]), ("autorizada", nota["chave"]))
        enviada = self.sefaz.enviadas[0]
        self.assertEqual(enviada.find(f"{{{NS}}}infNFe").get("Id"), "NFe" + nota["chave"])
        self.assertEqual(enviada.findtext(f".//{{{NS}}}tpEmis"), "9")
        self.assertEqual(self.banco.valor("SELECT COUNT(*) FROM fila_impressao"), impressos)
        self.assertEqual(self.fiscal.contingencias()["pendentes"], 0)
        self.assertEqual(self.banco.cfg("nfce_proximo_numero_homologacao"), "42")

    def test_contingencia_desligada_continua_tentando_on_line(self):
        self.banco.cfg_set("nfce_contingencia", "0")
        self.sefaz.status_respostas = [cliente.Retorno(None, motivo="Sem conexão")]
        vid = self.fechar((self.skol, 1))
        self.fiscal.processar()
        nota = self.nota(vid)
        self.assertFalse(nota["contingencia_em"])
        self.assertEqual(nota["chave"][34], "1")

    def test_numero_de_nota_rejeitada_e_inutilizado_e_nao_volta_para_a_fila(self):
        self.sefaz.respostas = [cliente.Retorno("rejeitada", "778", "Informado NCM inexistente")]
        vid = self.fechar((self.skol, 1))
        self.fiscal.processar()
        nota = self.nota(vid)
        with self.assertRaisesRegex(ErroNegocio, "15 a 255"):
            self.fiscal.inutilizar(nota["id"], "curto")
        self.assertEqual(self.fiscal.inutilizar(nota["id"], "Nota rejeitada que nao sera corrigida"), "inutilizada")
        self.assertEqual(self.sefaz.inutilizacoes[0][1:4], (1, 41, 41))
        nota = self.nota(vid)
        self.assertTrue(nota["inutilizada_em"])
        self.assertIn("135260000000999", nota["mensagem"])
        with self.assertRaisesRegex(ErroNegocio, "inutilizado"):
            self.fiscal.reenviar(nota["id"])
        with self.assertRaisesRegex(ErroNegocio, "já foi inutilizado"):
            self.fiscal.inutilizar(nota["id"], "Nota rejeitada que nao sera corrigida")

    def test_testar_sefaz_mostra_operacao_e_o_certificado(self):
        self.assertIn("SEFAZ-SP em operação (107)", self.fiscal.testar_sefaz())
        self.sefaz.status_respostas = [cliente.Retorno(None, motivo="Sem conexão com a SEFAZ (SSLError).")]
        with self.assertRaisesRegex(ErroNegocio, "cadeia de certificados ICP-Brasil"):
            self.fiscal.testar_sefaz()

    def test_ligar_exige_certificado_e_dados_da_loja(self):
        fiscal = FiscalController(self.banco)
        fiscal.ligar("desligada")
        with self.assertRaisesRegex(ErroNegocio, "Certificado A1 não encontrado"):
            fiscal.ligar("homologacao")
        self.assertEqual(fiscal.provedor(), "propria")
        caminho = Path(self.pasta) / "loja.pfx"
        caminho.write_bytes(certificado_teste())
        self.banco.cfg_set("nfce_certificado_arquivo", f'"{caminho}"')     # "Copiar como caminho" do Windows
        self.banco.cfg_set("nfce_certificado_senha", "1234")
        self.banco.cfg_set("nfce_cod_municipio", "")
        with self.assertRaisesRegex(ErroNegocio, "código do município"):
            fiscal.ligar("homologacao")
        self.banco.cfg_set("nfce_cod_municipio", "3550308")
        fiscal.ligar("homologacao")
        self.assertIsInstance(FiscalController(self.banco).transmissor(), EmissaoPropria)
