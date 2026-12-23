"""Captura de NFC-e e NF-e pela SEF/SC (BT SC-2026/001, 003 e NF-e v2.02), com o serviço simulado. Dados fictícios."""
import base64
import gzip
import os
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

os.environ["RECUPERADOR_DATA"] = str(Path(tempfile.mkdtemp()) / "dados")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import captura  # noqa: E402

CPF, CNPJ = "52998224725", "74111222000118"
WSDL = """<?xml version="1.0" encoding="utf-8"?>
<wsdl:definitions xmlns:wsdl="http://schemas.xmlsoap.org/wsdl/" xmlns:s="http://www.w3.org/2001/XMLSchema"
 xmlns:soap12="http://schemas.xmlsoap.org/wsdl/soap12/" targetNamespace="http://exemplo.sef/ws/teste">
 <wsdl:types><s:schema targetNamespace="http://exemplo.sef/ws/teste">
  <s:element name="{m}"><s:complexType><s:sequence>
   <s:element minOccurs="0" maxOccurs="1" name="dadosMsg" type="s:string"/></s:sequence></s:complexType></s:element>
 </s:schema></wsdl:types>
 <wsdl:binding name="b" type="x"><soap12:binding transport="http://schemas.xmlsoap.org/soap/http"/>
  <wsdl:operation name="{m}"><soap12:operation soapAction="http://exemplo.sef/ws/teste/{m}" style="document"/></wsdl:operation>
 </wsdl:binding></wsdl:definitions>"""


def nota(nsu):
    return (f'<distNFCeSC NSU="{nsu}" chAcesso="4226{nsu:040d}"><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe">'
            f'<NFe/></nfeProc></distNFCeSC>')


def retorno(cstat, docs, ult, motivo="m"):
    lote = f'<loteDistNFCeSC versao="1.00">{"".join(nota(n) for n in docs)}</loteDistNFCeSC>'
    comp = base64.b64encode(gzip.compress(lote.encode())).decode() if docs else ""
    ret = (f'<retDistNFCeSC versao="1.00" xmlns="http://www.satnfce.sef.sc.gov.br/ws/distribuicao-v1"><cStat>{cstat}'
           f'</cStat><xMotivo>{motivo}</xMotivo><dhResp>x</dhResp><ultNuNSURet>{ult}</ultNuNSURet><qtDfeRet>{len(docs)}'
           f'</qtDfeRet>' + (f'<loteDistComp>{comp}</loteDistComp>' if comp else "") + '</retDistNFCeSC>')
    return (f'<soap:Envelope xmlns:soap="http://www.w3.org/2003/05/soap-envelope"><soap:Body><r xmlns="http://exemplo.sef/ws/teste">'
            f'<res>{ret.replace("<", "&lt;").replace(">", "&gt;")}</res></r></soap:Body></soap:Envelope>')


class Sef:
    """Serviço simulado: 120 notas; lotes de 50."""
    def __init__(self, total=120):
        self.total, self.pedidos = total, []

    def __call__(self, url, cpf, corpo, acao):
        assert cpf == CPF
        if corpo is None:
            m = "nfceDownloadContab" if "Nfce" in url else "nfeDownloadContab"
            return WSDL.replace("{m}", m)
        assert "&lt;distNFCeSC" in corpo or "&lt;distNFeSC" in corpo      # string: mensagem escapada
        assert "&lt;indAtor&gt;3&lt;/indAtor&gt;" in corpo
        ult = int(corpo.split("ultNuNSU&gt;")[1].split("&lt;")[0])
        self.pedidos.append((url, ult))
        docs = list(range(ult + 1, min(ult + 50, self.total) + 1))
        return retorno("118" if docs else "117", docs, docs[-1] if docs else ult)


def test_wsdl_e_envelope():
    w = captura.ler_wsdl(WSDL.replace("{m}", "nfceDownloadContab"), "nfceDownloadContab")
    assert w == dict(tns="http://exemplo.sef/ws/teste", acao="http://exemplo.sef/ws/teste/nfceDownloadContab",
                     filho="dadosMsg", texto=True)
    env = captura.envelope(w, "nfceDownloadContab", captura.montar_pedido("nfce", CNPJ, "0"))
    assert "<nfceDownloadContab xmlns=\"http://exemplo.sef/ws/teste\"><dadosMsg>&lt;distNFCeSC" in env


def test_baixa_em_lotes_ate_o_fim_e_espera_12_horas():
    captura.configurar(ligada=True, cpf=CPF, empresas=[CNPJ])
    sef, importados = Sef(), []
    agora = datetime(2027, 1, 5, 8, 0)
    r = captura.capturar(CNPJ, "nfce", CPF, sef, lambda arqs, rot: importados.extend(arqs), agora)
    assert [u for _, u in sef.pedidos] == [0, 50, 100]                 # 50, 50 e 20: parou no lote incompleto
    assert r["ult_nsu"] == "120" and r["docs"] == 120 and len(importados) == 120
    assert datetime.fromisoformat(r["proxima"]) == agora + timedelta(hours=12)
    r2 = captura.capturar(CNPJ, "nfce", CPF, sef, None, agora + timedelta(hours=11))
    assert r2.get("pulado") and len(sef.pedidos) == 3                   # não consulta antes das 12 horas
    sef.total = 130
    captura.capturar(CNPJ, "nfce", CPF, sef, None, agora + timedelta(hours=12, minutes=1))
    assert sef.pedidos[-1][1] == 120                                    # continua do último NSU


def test_rejeicao_nao_insiste():
    def sef(url, cpf, corpo, acao):
        if corpo is None:
            return WSDL.replace("{m}", "nfeDownloadContab")
        return retorno("8002", [], "0", "Requisitante não é Contabilista do CNPJ/CPF informado")
    agora = datetime(2027, 1, 5, 8, 0)
    r = captura.capturar("11222333000181", "nfe", CPF, sef, None, agora)
    assert r["cstat"] == "8002" and "Contabilista" in r["motivo"]
    assert datetime.fromisoformat(r["proxima"]) == agora + timedelta(hours=12)


def test_certificado_ausente_vira_aviso():
    def sef(url, cpf, corpo, acao):
        raise captura.ErroTransporte("Certificado do CPF não encontrado")
    r = captura.capturar("99888777000100", "nfce", CPF, sef, None, datetime(2027, 1, 5, 8))
    assert "Certificado" in r["motivo"] and r["cstat"] == ""


def test_limpa_xml_com_mais_de_3_meses():
    base = Path(os.environ["RECUPERADOR_DATA"]) / "captura" / CNPJ / "nfce"
    for m in ("202609", "202610", "202611", "202612", "202701"):
        (base / m).mkdir(parents=True, exist_ok=True)
        (base / m / "x.xml").write_text("<a/>")
    captura.limpar(datetime(2027, 1, 10))
    assert sorted(p.name for p in base.iterdir() if p.is_dir()) == ["202611", "202612", "202701"]


def test_lote_de_nfe_guarda_o_xml_como_veio():
    xml = '<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><NFe><infNFe Id="NFe1"/></NFe></nfeProc>'
    lote = (f'<loteDistNFeSC versao="2.00"><distNFeSC NSU="7" chAcesso="4226">{xml}</distNFeSC>'
            '<distNFeSC NSU="8" chAcesso="4227"/></loteDistNFeSC>')
    comp = base64.b64encode(gzip.compress(lote.encode())).decode()
    ret = (f'<retDistNFeSC xmlns="http://www.satnfe.sef.sc.gov.br/ws/distribuicao-v2"><cStat>118</cStat><xMotivo>ok'
           f'</xMotivo><ultNuNSURet>8</ultNuNSURet><qtDfeRet>2</qtDfeRet><loteDistComp>{comp}</loteDistComp></retDistNFeSC>')
    r = captura.ler_retorno(f'<s:Envelope xmlns:s="http://www.w3.org/2003/05/soap-envelope"><s:Body><x>{ret}</x></s:Body></s:Envelope>')
    assert [d["nsu"] for d in r["docs"]] == ["7", "8"]
    assert r["docs"][0]["xml"] == xml.encode() and r["docs"][1]["xml"] == b""
