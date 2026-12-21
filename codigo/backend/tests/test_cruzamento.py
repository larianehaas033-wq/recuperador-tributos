"""Cruzamento SPED x SEFAZ: EFD ICMS/IPI e EFD-Contribuições contra os XMLs, nota a nota e produto a produto.

Dados fictícios (CNPJ e chaves inventados), no layout do Guia Prático da EFD e do MOC da NF-e.
"""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.engine import cruzamento as cz  # noqa: E402
from app.importador import importar  # noqa: E402
from tests import fixtures as fx  # noqa: E402

EMP = "74121232000140"
FORN = "74555666000177"
CLI = "74888999000122"


def _k(emit, num, mod="55"):
    return f"422411{emit}{mod}001{num:09d}1{num:08d}"


K_ENT = _k(FORN, 101)       # entrada com vários erros por item
K_LIMPA = _k(FORN, 102)     # entrada certa
K_FALTA = _k(FORN, 103)     # só no SEFAZ (meio do mês)
K_FIM = _k(FORN, 104)       # só no SEFAZ (emitida no dia 29)
K_SO_SPED = _k(FORN, 105)   # só no SPED
K_CANC = _k(FORN, 106)      # cancelada no SEFAZ, regular no SPED
K_IPI = _k(FORN, 107)       # valor do item com IPI
K_SAI = _k(EMP, 501)        # venda própria com débito menor


def v(x):
    return f"{x:.2f}".replace(".", ",")


def c100(io, ie, part, num, chave, data, vl, icms, sit="00", st=0.0):
    return fx._l("C100", io, ie, part, "55", sit, "1", num, chave, data, data, v(vl), "0", "0,00", "0,00", v(vl), "9",
                 "0,00", "0,00", "0,00", v(vl if icms else 0), v(icms), "0,00", v(st), "0,00", "0,00", "0,00", "0,00",
                 "0,00")


def c170(n, cod, qtd, vl, cfop, cst, bc, aliq, icms, unid="UN"):
    return fx._c170(n, cod, qtd, vl, cfop, cst, bc, aliq, icms, 0, 0, "", 0, 0, 0, "", 0, 0, 0, unid=unid)


def efd(p: Path) -> Path:
    L = [
        fx._l("0000", "019", "0", "01112024", "30112024", "MERCADO CRUZAMENTO LTDA", EMP, "", "SC", "255000002",
              "4202008", "", "", "A", "1"),
        fx._l("0150", "F1", "FORNECEDOR", "1058", FORN, "", "", "4202008", "", "", "", "", ""),
        fx._l("0150", "C1", "CLIENTE", "1058", CLI, "", "", "4202008", "", "", "", "", ""),
        fx._l("0200", "A1", "ARROZ 5KG", "", "", "UN", "00", "10063021", "", "", "", "", ""),
        fx._l("0200", "A2", "CERVEJA LATA", "", "", "UN", "00", "22030000", "", "", "", "", ""),
        fx._l("0200", "A3", "BISCOITO", "", "", "UN", "00", "19059090", "", "", "", "", ""),   # XML: 19053100
        fx._l("0200", "A4", "SABONETE", "", "", "UN", "00", "34011190", "", "", "", "", ""),
        # entrada com erros: crédito a 17% (XML 12%); ST como compra comum; NCM; compra comum como ST
        c100("0", "1", "F1", "101", K_ENT, "05112024", 400, 51),
        c170(1, "A1", 10, 100, "1102", "000", 100, 17, 17),
        c170(2, "A2", 10, 100, "1102", "000", 100, 17, 17),
        c170(3, "A3", 10, 100, "1102", "000", 100, 12, 12),
        c170(4, "A4", 10, 100, "1403", "060", 0, 0, 0),
        # entrada certa
        c100("0", "1", "F1", "102", K_LIMPA, "06112024", 100, 12),
        c170(1, "A1", 5, 100, "1102", "000", 100, 12, 12),
        # só no SPED
        c100("0", "1", "F1", "105", K_SO_SPED, "08112024", 50, 0),
        c170(1, "A4", 1, 50, "1102", "000", 0, 0, 0),
        # cancelada no SEFAZ
        c100("0", "1", "F1", "106", K_CANC, "09112024", 80, 0),
        c170(1, "A4", 1, 80, "1102", "000", 0, 0, 0),
        # valor do item com IPI
        c100("0", "1", "F1", "107", K_IPI, "10112024", 110, 12),
        c170(1, "A1", 1, 110, "1102", "000", 100, 12, 12),
        # venda própria: débito 10 no item, XML 17
        c100("1", "0", "C1", "501", K_SAI, "15112024", 100, 10),
        c170(1, "A1", 1, 100, "5102", "000", 100, 10, 10),
        fx._l("C190", "000", "5102", "10,00", "100,00", "100,00", "10,00", "0,00", "0,00", "0,00", "0,00", ""),
    ]
    p.write_text("\n".join(L) + "\n", encoding="latin-1")
    return p


def nfe(chave, emit, dest, data, itens, tp="1"):
    dets, tot, ticms = [], 0.0, 0.0
    for i, it in enumerate(itens, 1):
        cst = it["cst"]
        icms_tag = (f"<CSOSN>{cst[1:]}</CSOSN>" if len(cst) == 4 else f"<CST>{cst[1:]}</CST>")
        st = f"<vBCST>{it.get('bcst', 0):.2f}</vBCST><vICMSST>{it.get('st', 0):.2f}</vICMSST>" if it.get("st") else ""
        ipi = f"<IPI><IPITrib><vIPI>{it['ipi']:.2f}</vIPI></IPITrib></IPI>" if it.get("ipi") else ""
        dets.append(f"""<det nItem="{i}"><prod><cProd>{it.get('cod', 'X')}</cProd><xProd>{it['desc']}</xProd>
<NCM>{it['ncm']}</NCM><CFOP>{it['cfop']}</CFOP><uCom>UN</uCom><qCom>{it['qtd']}</qCom><vProd>{it['vl']:.2f}</vProd></prod>
<imposto><ICMS><ICMSX><orig>{cst[0]}</orig>{icms_tag}<vBC>{it.get('bc', 0):.2f}</vBC><pICMS>{it.get('aliq', 0):.2f}</pICMS>
<vICMS>{it.get('icms', 0):.2f}</vICMS>{st}</ICMSX></ICMS>{ipi}
<PIS><PISAliq><CST>{it.get('cst_pis', '01')}</CST><vBC>0</vBC><pPIS>0</pPIS><vPIS>{it.get('pis', 0):.2f}</vPIS></PISAliq></PIS>
<COFINS><COFINSAliq><CST>{it.get('cst_pis', '01')}</CST><vBC>0</vBC><pCOFINS>0</pCOFINS><vCOFINS>{it.get('cofins', 0):.2f}</vCOFINS></COFINSAliq></COFINS>
</imposto></det>""")
        tot += it["vl"] + it.get("ipi", 0) + it.get("st", 0)
        ticms += it.get("icms", 0)
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe" versao="4.00"><NFe><infNFe Id="NFe{chave}" versao="4.00">
<ide><mod>55</mod><serie>1</serie><nNF>{int(chave[25:34])}</nNF><dhEmi>{data}T10:00:00-03:00</dhEmi><tpNF>{tp}</tpNF></ide>
<emit><CNPJ>{emit}</CNPJ><enderEmit><UF>SC</UF></enderEmit><CRT>3</CRT></emit>
<dest><CNPJ>{dest}</CNPJ><enderDest><UF>SC</UF></enderDest></dest>{''.join(dets)}
<total><ICMSTot><vICMS>{ticms:.2f}</vICMS><vST>0.00</vST><vPIS>0</vPIS><vCOFINS>0</vCOFINS><vNF>{tot:.2f}</vNF></ICMSTot></total>
</infNFe></NFe><protNFe><infProt><chNFe>{chave}</chNFe><cStat>100</cStat></infProt></protNFe></nfeProc>"""


def xmls(pasta: Path) -> Path:
    pasta.mkdir(parents=True, exist_ok=True)
    w = lambda nome, txt: (pasta / nome).write_text(txt, encoding="utf-8")  # noqa: E731
    w("ent.xml", nfe(K_ENT, FORN, EMP, "2024-11-05", [
        dict(desc="ARROZ", ncm="10063021", cfop="5102", qtd=10, vl=100, cst="000", bc=100, aliq=12, icms=12),
        dict(desc="CERVEJA", ncm="22030000", cfop="5405", qtd=10, vl=100, cst="060"),
        dict(desc="BISCOITO", ncm="19053100", cfop="5102", qtd=10, vl=100, cst="000", bc=100, aliq=12, icms=12),
        dict(desc="SABONETE", ncm="34011190", cfop="5102", qtd=10, vl=100, cst="000"),
    ]))
    w("limpa.xml", nfe(K_LIMPA, FORN, EMP, "2024-11-06", [
        dict(desc="ARROZ", ncm="10063021", cfop="5102", qtd=5, vl=100, cst="000", bc=100, aliq=12, icms=12)]))
    w("falta.xml", nfe(K_FALTA, FORN, EMP, "2024-11-12", [
        dict(desc="ARROZ", ncm="10063021", cfop="5102", qtd=1, vl=70, cst="000")]))
    w("fim.xml", nfe(K_FIM, FORN, EMP, "2024-11-29", [
        dict(desc="ARROZ", ncm="10063021", cfop="5102", qtd=1, vl=30, cst="000")]))
    w("canc.xml", nfe(K_CANC, FORN, EMP, "2024-11-09", [
        dict(desc="SABONETE", ncm="34011190", cfop="5102", qtd=1, vl=80, cst="000")]))
    w("canc_evento.xml", f"""<?xml version="1.0"?><procEventoNFe xmlns="http://www.portalfiscal.inf.br/nfe"><evento><infEvento>
<tpEvento>110111</tpEvento><chNFe>{K_CANC}</chNFe></infEvento></evento><retEvento><infEvento><cStat>135</cStat></infEvento>
</retEvento></procEventoNFe>""")
    w("ipi.xml", nfe(K_IPI, FORN, EMP, "2024-11-10", [
        dict(desc="ARROZ", ncm="10063021", cfop="5102", qtd=1, vl=100, cst="000", bc=100, aliq=12, icms=12, ipi=10)]))
    w("sai.xml", nfe(K_SAI, EMP, CLI, "2024-11-15", [
        dict(desc="ARROZ", ncm="10063021", cfop="5102", qtd=1, vl=100, cst="000", bc=100, aliq=17, icms=17)]))
    return pasta


def _rodar():
    db.init()
    importar([efd(TMP / "efd_cruz.txt"), xmls(TMP / "xml_cruz")])
    with db.tx() as con:
        eid = con.execute("SELECT id FROM empresas WHERE cnpj=?", (EMP,)).fetchone()["id"]
        return eid, cz.cruzar(con, eid)


EID, R = _rodar()
INC = R["inconsistencias"]


def _de(chave, codigo=None):
    return [a for a in INC if a["chave"] == chave and (codigo is None or a["codigo"] == codigo)]


def test_credito_maior_que_destacado_e_alta():
    a = [x for x in _de(K_ENT, "CREDITO_MAIOR") if x["num_item"] == "1"]
    assert a and a[0]["gravidade"] == "ALTA" and a[0]["sped"] == 17 and a[0]["sefaz"] == 12 and a[0]["diferenca"] == 5
    # crédito sobre mercadoria com ST (CST 060 no XML, sem ICMS destacado)
    st = [x for x in _de(K_ENT, "CREDITO_MAIOR") if x["num_item"] == "2"]
    assert st and st[0]["diferenca"] == 17


def test_cfop_de_entrada_corresponde_ao_da_saida():
    assert [x["num_item"] for x in _de(K_ENT, "CFOP_ST")] == ["2"]        # 5405 x 1102
    assert [x["num_item"] for x in _de(K_ENT, "CFOP_SEM_ST")] == ["4"]    # 5102 sem ST x 1403
    assert {x["num_item"] for x in _de(K_ENT, "CST_ICMS_DIVERGENTE")} == {"2", "4"}
    ok = cz._cfop_entrada
    assert ok("5102", "1102", False) is None and ok("5102", "1556", False) is None
    assert ok("5405", "1403", True) is None and ok("5910", "1910", False) is None
    assert ok("5655", "1652", False) is None and ok("5656", "1653", False) is None   # combustíveis
    assert ok("5202", "1202", False) is None and ok("5102", "1202", False) == "CFOP_DEVOLUCAO"
    assert ok("6102", "1102", False) == "CFOP_ORIGEM"
    assert ok("5910", "1102", False) == "CFOP_DIVERGENTE"


def test_ncm_divergente():
    a = _de(K_ENT, "NCM_DIVERGENTE")
    assert len(a) == 1 and a[0]["sped"] == "19059090" and a[0]["sefaz"] == "19053100"


def test_nota_certa_nao_gera_nada():
    assert _de(K_LIMPA) == []


def test_nota_so_no_sefaz_e_fim_de_mes():
    assert [a["gravidade"] for a in _de(K_FALTA, "SO_NO_SEFAZ")] == ["ALTA"]
    fim = _de(K_FIM, "SO_NO_SEFAZ")      # escrituração pela emissão: nota do fim do mês também é do mês
    assert fim and fim[0]["gravidade"] == "ALTA"


def test_nota_so_no_sped_e_cancelada():
    assert _de(K_SO_SPED, "SO_NO_SPED")
    c = _de(K_CANC)
    assert [a["codigo"] for a in c] == ["CANCELADA_NO_SEFAZ"] and c[0]["gravidade"] == "ALTA"


def test_valor_do_item_com_ipi_e_baixa_agrupado_por_nota():
    a = _de(K_IPI)
    assert [x["codigo"] for x in a] == ["VALOR_ITEM_COM_DESPESAS"]
    assert a[0]["gravidade"] == "BAIXA" and "IPI" in a[0]["detalhe"]


def test_venda_com_debito_menor_e_c190():
    a = _de(K_SAI, "DEBITO_MENOR")
    assert a and a[0]["gravidade"] == "ALTA" and a[0]["diferenca"] == -7
    c = _de(K_SAI, "C190_DIVERGENTE")
    assert len(c) == 2  # alíquota 10 lançada (não existe no XML) e 17 do XML não lançada
    assert R["resumo"]["alta"] >= 4 and R["resumo"]["notas_conferidas"] == 5


def test_excel_do_cruzamento():
    from openpyxl import load_workbook
    from app.reports.relatorios import gerar_excel_cruzamento
    p = gerar_excel_cruzamento(EID)
    wb = load_workbook(p)
    assert wb.sheetnames == ["Resumo", "Inconsistências", "Totais do mês", "Notas da diferença"]
    assert wb["Inconsistências"].max_row == len(INC) + 1


def test_api_cruzamento():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, client=("127.0.0.1", 50000))
    r = c.get(f"/api/empresas/{EID}/cruzamento").json()
    assert r["resumo"]["total"] == len(INC)
    assert c.post(f"/api/empresas/{EID}/cruzamento/abrir", json={}).status_code == 200


# ------------------------------------------------------------------------------------- EFD-Contribuições
EMP2 = "74343454000106"
K_C_SAI = _k(EMP2, 601)
K_C_ENT = _k(FORN, 701)


def test_contribuicoes_cst_da_venda_e_credito_vedado():
    L = [
        fx._l("0000", "006", "0", "", "", "01112024", "30112024", "COMERCIO CONTRIB LTDA", EMP2, "SC", "4202008", "",
              "00", "2"),
        fx._l("0110", "1", "1", "1", ""),
        fx._l("0150", "F1", "FORNECEDOR", "1058", FORN, "", "", "4202008", "", "", "", "", ""),
        fx._l("0150", "C1", "CLIENTE", "1058", CLI, "", "", "4202008", "", "", "", "", ""),
        fx._l("0200", "B1", "SHAMPOO", "", "", "UN", "00", "33051000", "", "", "", ""),
        fx._l("C010", EMP2, "2"),
        fx._l("C100", "1", "0", "C1", "55", "00", "1", "601", K_C_SAI, "10112024", "10112024", "100,00", "0", "0,00",
              "0,00", "100,00", "9", "0,00", "0,00", "0,00", "0,00", "0,00", "0,00", "0,00", "0,00", "1,65", "7,60",
              "0,00", "0,00"),
        fx._c170(1, "B1", 1, 100, "5102", "000", 0, 0, 0, 0, 0, "01", 100, 1.65, 1.65, "01", 100, 7.6, 7.60),
        fx._l("C100", "0", "1", "F1", "55", "00", "1", "701", K_C_ENT, "05112024", "05112024", "200,00", "0", "0,00",
              "0,00", "200,00", "9", "0,00", "0,00", "0,00", "0,00", "0,00", "0,00", "0,00", "0,00", "3,30", "15,20",
              "0,00", "0,00"),
        fx._c170(1, "B1", 10, 200, "1102", "000", 0, 0, 0, 0, 0, "50", 200, 1.65, 3.30, "50", 200, 7.6, 15.20),
    ]
    p = TMP / "contrib_cruz.txt"
    p.write_text("\n".join(L) + "\n", encoding="latin-1")
    pasta = TMP / "xml_contrib"
    pasta.mkdir()
    (pasta / "s.xml").write_text(nfe(K_C_SAI, EMP2, CLI, "2024-11-10", [
        dict(desc="SHAMPOO", ncm="33051000", cfop="5102", qtd=1, vl=100, cst="000", cst_pis="04")]), encoding="utf-8")
    (pasta / "e.xml").write_text(nfe(K_C_ENT, FORN, EMP2, "2024-11-05", [
        dict(desc="SHAMPOO", ncm="33051000", cfop="5102", qtd=10, vl=200, cst="000", cst_pis="04")]), encoding="utf-8")
    importar([p, pasta])
    with db.tx() as con:
        eid = con.execute("SELECT id FROM empresas WHERE cnpj=?", (EMP2,)).fetchone()["id"]
        r = cz.cruzar(con, eid)
    cods = {(a["chave"], a["codigo"]) for a in r["inconsistencias"]}
    assert (K_C_SAI, "CST_PISCOFINS_DIVERGENTE") in cods
    assert (K_C_SAI, "PISCOFINS_DEBITO_MAIOR") in cods     # escriturou 9,25 em venda de monofásico
    ved = [a for a in r["inconsistencias"] if a["codigo"] == "CREDITO_PISCOFINS_VEDADO"]
    assert len(ved) == 1 and ved[0]["gravidade"] == "ALTA" and ved[0]["diferenca"] == 18.5


def test_sem_sefaz_avisa_o_que_falta():
    with db.tx() as con:
        cur = con.execute("INSERT INTO empresas (cnpj, raiz_cnpj, nome) VALUES ('74989000000190','74989000','X')")
        r = cz.cruzar(con, cur.lastrowid)
    assert r["inconsistencias"] == [] and "Importe" in r["avisos"][0]


def test_empresa_criada_pela_planilha_ganha_nome_do_sped():
    from app.importador import _upsert_empresa
    with db.tx() as con:
        eid = _upsert_empresa(con, "74979000000155", "Empresa 74979000000155", "", None, None)
        assert _upsert_empresa(con, "74979000000155", "MERCADO EXEMPLO LTDA", "SC", None, None) == eid
        e = con.execute("SELECT nome, uf FROM empresas WHERE id=?", (eid,)).fetchone()
        assert (e["nome"], e["uf"]) == ("MERCADO EXEMPLO LTDA", "SC")
        _upsert_empresa(con, "74979000000155", "OUTRO NOME", "PR", None, None)   # nome real não é trocado
        assert con.execute("SELECT nome FROM empresas WHERE id=?", (eid,)).fetchone()["nome"] == "MERCADO EXEMPLO LTDA"
