"""NFC-e no cruzamento e na correção: XML (modelo 65) e planilha de itens com nomes de coluna alternativos;
NFC-e que falta é lançada sem participante, cancelada vira COD_SIT 02, débito igual ao da nota. Dados fictícios."""
import datetime
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.engine import ajuste_sped as aj  # noqa: E402
from app.engine import conferencia  # noqa: E402
from app.engine import cruzamento as cz  # noqa: E402
from app.importador import importar  # noqa: E402
from app.parsers.dfe_excel import eh_planilha_dfe, ler_planilha_dfe  # noqa: E402
from tests import fixtures as fx  # noqa: E402
from tests.test_cruzamento import c170  # noqa: E402
from tests.test_melhorias_correcao import _sped as _sped_base  # noqa: E402

EMP = "74828384000190"


def _k(n):
    return f"422411{EMP}65001{n:09d}1{n:08d}0"


K_OK, K_ICMS, K_FALTA, K_CANC = _k(11), _k(12), _k(13), _k(14)


def _c100(num, chave, vl, icms):
    v = lambda x: f"{x:.2f}".replace(".", ",")  # noqa: E731
    return fx._l("C100", "1", "0", "", "65", "00", "1", num, chave, "10112024", "10112024", v(vl), "0", "0", "0", v(vl),
                 "9", "0", "0", "0", v(vl), v(icms), "0", "0", "0", "0", "0", "0", "0")


def _nfce(chave, data, itens):
    dets = "".join(f"""<det nItem="{i}"><prod><cProd>{c}</cProd><xProd>PRODUTO {c}</xProd><NCM>10063021</NCM><CFOP>5102</CFOP>
<uCom>UN</uCom><qCom>1</qCom><vProd>{vl:.2f}</vProd></prod><imposto><ICMS><ICMS00><orig>0</orig><CST>00</CST>
<vBC>{vl:.2f}</vBC><pICMS>{al:.2f}</pICMS><vICMS>{vl * al / 100:.2f}</vICMS></ICMS00></ICMS></imposto></det>"""
                   for i, (c, vl, al) in enumerate(itens, 1))
    tot = sum(vl for _, vl, _ in itens)
    return f"""<?xml version="1.0" encoding="UTF-8"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe>
<infNFe Id="NFe{chave}"><ide><mod>65</mod><serie>1</serie><nNF>{int(chave[25:34])}</nNF><dhEmi>{data}T10:00:00-03:00</dhEmi>
<tpNF>1</tpNF></ide><emit><CNPJ>{EMP}</CNPJ><xNome>MERCADO NFCE</xNome><enderEmit><UF>SC</UF></enderEmit><CRT>3</CRT></emit>
{dets}<total><ICMSTot><vNF>{tot:.2f}</vNF></ICMSTot></total><pag><detPag><indPag>0</indPag><tPag>01</tPag></detPag></pag>
</infNFe></NFe><protNFe><infProt><chNFe>{chave}</chNFe><cStat>100</cStat></infProt></protNFe></nfeProc>"""


def _sped(p):
    txt = _sped_base(p, "01112024", "30112024", [
        _c100("11", K_OK, 100, 17), c170(1, "A1", 1, 100, "5102", "000", 100, 17, 17),
        fx._l("C190", "000", "5102", "17,00", "100,00", "100,00", "17,00", "0", "0", "0", "0", ""),
        _c100("12", K_ICMS, 100, 12), c170(1, "A1", 1, 100, "5102", "000", 100, 12, 12),
        fx._l("C190", "000", "5102", "12,00", "100,00", "100,00", "12,00", "0", "0", "0", "0", ""),
        _c100("14", K_CANC, 50, 8.5), c170(1, "A1", 1, 50, "5102", "000", 50, 17, 8.5),
        fx._l("C190", "000", "5102", "17,00", "50,00", "50,00", "8,50", "0", "0", "0", "0", ""),
    ]).read_text(encoding="latin-1")
    p.write_text(txt.replace("74717273000150", EMP).replace("MERCADO MELHORIA", "MERCADO NFCE"), encoding="latin-1")
    return p


db.init()
_x = TMP / "xml"
_x.mkdir()
(_x / "ok.xml").write_text(_nfce(K_OK, "2024-11-10", [("A1", 100, 17)]), encoding="utf-8")
(_x / "icms.xml").write_text(_nfce(K_ICMS, "2024-11-10", [("A1", 100, 17)]), encoding="utf-8")
(_x / "falta.xml").write_text(_nfce(K_FALTA, "2024-11-11", [("A1", 40, 17), ("ZZ", 10, 0)]), encoding="utf-8")
(_x / "canc.xml").write_text(_nfce(K_CANC, "2024-11-12", [("A1", 50, 17)]), encoding="utf-8")
(_x / "canc_ev.xml").write_text(f"""<?xml version="1.0"?><procEventoNFe xmlns="http://www.portalfiscal.inf.br/nfe"><evento>
<infEvento><tpEvento>110111</tpEvento><chNFe>{K_CANC}</chNFe></infEvento></evento><retEvento><infEvento><cStat>135</cStat>
</infEvento></retEvento></procEventoNFe>""", encoding="utf-8")
importar([_sped(TMP / "nfce.txt"), _x])
with db.tx() as con:
    EID = con.execute("SELECT id FROM empresas WHERE cnpj=?", (EMP,)).fetchone()["id"]
    INC = cz.cruzar(con, EID, "2024-11")["inconsistencias"]
    CONF = conferencia.conferir(con, EID, "2024-11")
    RES = aj.corrigir(con, EID, "2024-11", None, TMP / "saida")
L = [x.split("|") for x in RES["sped"].read_text(encoding="latin-1").splitlines()]


def test_cruzamento_da_nfce():
    cods = {(a["chave"], a["codigo"]) for a in INC}
    assert (K_ICMS, "DEBITO_MENOR") in cods and (K_FALTA, "SO_NO_SEFAZ") in cods
    assert (K_CANC, "CANCELADA_NO_SEFAZ") in cods and not any(a["chave"] == K_OK for a in INC)
    nfce = next(x for x in CONF["saidas"]["linhas"] if x["modelo"] == "NFC-e")
    assert nfce["sefaz"]["n"] == 3 and nfce["sped"]["n"] == 3 and nfce["bate"] is False


def test_correcao_da_nfce():
    c = {f[9]: f for f in L if f[1] == "C100"}
    assert c[K_FALTA][4] == "" and c[K_FALTA][5] == "65" and c[K_FALTA][13] == "0"   # sem participante; à vista
    assert c[K_CANC][6] == "02" and c[K_CANC][12] == ""
    assert c[K_ICMS][22] == "17,00"
    i = L.index(c[K_FALTA])
    assert [f[3] for f in L[i + 1:i + 3]] == ["A1", "ZZ"]          # o sistema escritura C170 na NFC-e: segue igual
    assert any(f[1] == "0200" and f[2] == "ZZ" for f in L)       # produto da NFC-e sem cadastro: criado


def test_depois_da_correcao_as_nfce_batem():
    importar([RES["sped"]])
    with db.tx() as con:
        c = conferencia.conferir(con, EID, "2024-11")
    nfce = next(x for x in c["saidas"]["linhas"] if x["modelo"] == "NFC-e")
    assert nfce["bate"] and c["apuracao"]["diferenca_recolher"] == 0


def test_planilha_de_itens_de_nfce_com_outros_nomes_de_coluna():
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Chave Acesso NFC-e", "Série", "Número NFC-e", "Situação NFC-e", "Número Item", "Data Emissão NFC-e",
               "CnpjEmitente", "Código Produto", "NCM", "Descrição", "CFOP", "Valor Produto", "OrigemMercadoria",
               "IcmsTributacao", "Base Cálculo ICMS", "Alíquota ICMS", "Valor ICMS"])
    d = datetime.datetime(2024, 11, 10)
    ws.append([K_OK, 1, 11, "Autorizada", 1, d, EMP, "A1", "10063021", "ARROZ", "5102", 100, "0", "00", 100, 17, 17])
    ws.append([K_CANC, 1, 14, "Cancelada", 1, d, EMP, "A1", "10063021", "ARROZ", "5102", 50, "0", "00", 50, 17, 8.5])
    p = TMP / "itens_nfce.xlsx"
    wb.save(p)
    assert eh_planilha_dfe(p)
    notas = {n["chave"]: n for n in ler_planilha_dfe(p)}
    ok = notas[K_OK]
    assert ok["modelo"] == "65" and ok["tp_nf"] == "1" and ok["autorizada"] and ok["vl_icms"] == 17
    assert ok["itens"][0]["cst_icms"] == "000" and ok["itens"][0]["ncm"] == "10063021"
    assert notas[K_CANC]["autorizada"] is False
