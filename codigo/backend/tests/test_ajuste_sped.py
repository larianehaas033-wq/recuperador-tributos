"""Corrigir a EFD ICMS/IPI pelo SEFAZ: o arquivo corrigido reflete os XMLs, fecha os totais e, reimportado, não tem
mais inconsistência corrigível. Dados fictícios."""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.engine import ajuste_sped as aj  # noqa: E402
from app.engine import cruzamento as cz  # noqa: E402
from app.importador import importar  # noqa: E402
from app.parsers.sped_common import num  # noqa: E402
from tests import fixtures as fx  # noqa: E402
from tests.test_cruzamento import c100, c170, nfe  # noqa: E402

EMP = "74616263000180"
FORN = "74656667000190"
CLI = "74697071000110"


def _k(emit, n):
    return f"422411{emit}55001{n:09d}1{n:08d}"


K_ENT, K_LIMPA, K_FALTA, K_FIM, K_CANC, K_IPI, K_SAI = (_k(FORN, 801), _k(FORN, 802), _k(FORN, 803), _k(FORN, 804),
                                                         _k(FORN, 806), _k(FORN, 807), _k(EMP, 901))


def efd(p: Path) -> Path:
    L0 = [
        fx._l("0000", "019", "0", "01112024", "30112024", "MERCADO AJUSTE LTDA", EMP, "", "SC", "255000003", "4202008",
              "", "", "A", "1"),
        fx._l("0001", "0"),
        fx._l("0150", "F1", "FORNECEDOR", "1058", FORN, "", "", "4202008", "", "", "", "", ""),
        fx._l("0150", "C1", "CLIENTE", "1058", CLI, "", "", "4202008", "", "", "", "", ""),
        fx._l("0190", "UN", "UNIDADE"),
        fx._l("0200", "A1", "ARROZ 5KG", "", "", "UN", "00", "10063021", "", "10", "", "", ""),
        fx._l("0200", "A2", "CERVEJA LATA", "", "", "UN", "00", "22030000", "", "22", "", "", ""),
        fx._l("0200", "A3", "BISCOITO", "", "", "UN", "00", "19059090", "", "19", "", "", ""),
        fx._l("0200", "A4", "SABONETE", "", "", "UN", "00", "34011190", "", "34", "", "", ""),
        fx._l("0400", "1102", "Compra para comercializacao"),
    ]
    C = [
        fx._l("C001", "0"),
        c100("0", "1", "F1", "801", K_ENT, "05112024", 400, 51),
        c170(1, "A1", 10, 100, "1102", "000", 100, 17, 17), c170(2, "A2", 10, 100, "1102", "000", 100, 17, 17),
        c170(3, "A3", 10, 100, "1102", "000", 100, 12, 12), c170(4, "A4", 10, 100, "1403", "060", 0, 0, 0),
        fx._l("C190", "000", "1102", "17,00", "200,00", "200,00", "34,00", "0", "0", "0", "0", ""),
        fx._l("C190", "000", "1102", "12,00", "100,00", "100,00", "12,00", "0", "0", "0", "0", ""),
        fx._l("C190", "060", "1403", "0", "100,00", "0", "0", "0", "0", "0", "0", ""),
        c100("0", "1", "F1", "802", K_LIMPA, "06112024", 100, 12),
        c170(1, "A1", 5, 100, "1102", "000", 100, 12, 12),
        fx._l("C190", "000", "1102", "12,00", "100,00", "100,00", "12,00", "0", "0", "0", "0", ""),
        c100("0", "1", "F1", "806", K_CANC, "09112024", 80, 0),
        c170(1, "A4", 1, 80, "1102", "000", 0, 0, 0),
        fx._l("C190", "000", "1102", "0", "80,00", "0", "0", "0", "0", "0", "0", ""),
        c100("0", "1", "F1", "807", K_IPI, "10112024", 110, 12),
        c170(1, "A1", 1, 110, "1102", "000", 100, 12, 12),
        fx._l("C190", "000", "1102", "12,00", "110,00", "100,00", "12,00", "0", "0", "0", "0", ""),
        c100("1", "0", "C1", "901", K_SAI, "15112024", 100, 10),
        c170(1, "A1", 1, 100, "5102", "000", 100, 10, 10),
        fx._l("C190", "000", "5102", "10,00", "100,00", "100,00", "10,00", "0", "0", "0", "0", ""),
    ]
    C.append(fx._l("C990", str(len(C) + 1)))
    E = [fx._l("E001", "0"), fx._l("E100", "01112024", "30112024"),
         fx._l("E110", "10,00", "0", "0", "0", "75,00", "0", "0", "0", "0", "0", "0", "0", "65,00", "0"),
         fx._l("E990", "4")]
    L0.append(fx._l("0990", str(len(L0) + 1)))
    corpo = L0 + C + E
    from collections import Counter
    cont = Counter(x.split("|")[1] for x in corpo)
    tipos = sorted(cont) + ["9001", "9900", "9990", "9999"]
    nove = [fx._l("9001", "0")] + [fx._l("9900", t, str(cont.get(t, 1) if t != "9900" else len(tipos)))
                                    for t in tipos] + [fx._l("9990", str(len(tipos) + 3))]
    linhas = corpo + nove
    linhas.append(fx._l("9999", str(len(linhas) + 1)))
    p.write_text("\n".join(linhas) + "\n", encoding="latin-1")
    return p


def xmls(pasta: Path) -> Path:
    pasta.mkdir(parents=True, exist_ok=True)
    w = lambda nome, txt: (pasta / nome).write_text(txt, encoding="utf-8")  # noqa: E731
    w("ent.xml", nfe(K_ENT, FORN, EMP, "2024-11-05", [
        dict(cod="F1", desc="ARROZ", ncm="10063021", cfop="5102", qtd=10, vl=100, cst="000", bc=100, aliq=12, icms=12),
        dict(cod="F2", desc="CERVEJA", ncm="22030000", cfop="5405", qtd=10, vl=100, cst="060"),
        dict(cod="F3", desc="BISCOITO", ncm="19053100", cfop="5102", qtd=10, vl=100, cst="000", bc=100, aliq=12, icms=12),
        dict(cod="F4", desc="SABONETE", ncm="34011190", cfop="5102", qtd=10, vl=100, cst="000"),
    ]))
    w("limpa.xml", nfe(K_LIMPA, FORN, EMP, "2024-11-06", [
        dict(cod="F1", desc="ARROZ", ncm="10063021", cfop="5102", qtd=5, vl=100, cst="000", bc=100, aliq=12, icms=12)]))
    w("falta.xml", nfe(K_FALTA, FORN, EMP, "2024-11-12", [
        dict(cod="F1", desc="ARROZ", ncm="10063021", cfop="5102", qtd=1, vl=70, cst="000", bc=70, aliq=12, icms=8.4),
        dict(cod="F9", desc="PRODUTO NOVO", ncm="21069090", cfop="5102", qtd=2, vl=30, cst="000", bc=30, aliq=12,
             icms=3.6)]))
    w("fim.xml", nfe(K_FIM, FORN, EMP, "2024-11-29", [
        dict(cod="F1", desc="ARROZ", ncm="10063021", cfop="5102", qtd=1, vl=30, cst="000")]))
    w("canc.xml", nfe(K_CANC, FORN, EMP, "2024-11-09", [
        dict(cod="F4", desc="SABONETE", ncm="34011190", cfop="5102", qtd=1, vl=80, cst="000")]))
    w("canc_ev.xml", f"""<?xml version="1.0"?><procEventoNFe xmlns="http://www.portalfiscal.inf.br/nfe"><evento><infEvento>
<tpEvento>110111</tpEvento><chNFe>{K_CANC}</chNFe></infEvento></evento><retEvento><infEvento><cStat>135</cStat></infEvento>
</retEvento></procEventoNFe>""")
    w("ipi.xml", nfe(K_IPI, FORN, EMP, "2024-11-10", [
        dict(cod="F1", desc="ARROZ", ncm="10063021", cfop="5102", qtd=1, vl=100, cst="000", bc=100, aliq=12, icms=12,
             ipi=10)]))
    w("sai.xml", nfe(K_SAI, EMP, CLI, "2024-11-15", [
        dict(cod="A1", desc="ARROZ", ncm="10063021", cfop="5102", qtd=1, vl=100, cst="000", bc=100, aliq=17, icms=17)]))
    return pasta


def _linhas(p: Path):
    return [x.split("|") for x in p.read_text(encoding="latin-1").splitlines() if x.startswith("|")]


def _bloco(L, chave):
    i = next(i for i, f in enumerate(L) if f[1] == "C100" and f[9] == chave)
    j = i + 1
    while j < len(L) and L[j][1] in aj.C100_FILHOS:
        j += 1
    return L[i:j]


db.init()
importar([efd(TMP / "efd_ajuste.txt"), xmls(TMP / "xml_ajuste")])
with db.tx() as con:
    EID = con.execute("SELECT id FROM empresas WHERE cnpj=?", (EMP,)).fetchone()["id"]
    RES = aj.corrigir(con, EID, "2024-11", None, TMP / "saida")
L = _linhas(RES["sped"])


def test_itens_da_compra_iguais_ao_xml():
    b = _bloco(L, K_ENT)
    it = {f[2]: f for f in b if f[1] == "C170"}
    assert (it["1"][14], it["1"][15]) == ("12,00", "12,00")           # crédito = destacado
    assert (it["2"][10], it["2"][11], it["2"][15]) == ("060", "1403", "0")  # ST: sem crédito
    assert (it["4"][10], it["4"][11]) == ("000", "1102")               # sem ST
    c190 = {(f[2], f[3], f[4]): f for f in b if f[1] == "C190"}
    assert num(c190[("000", "1102", "12,00")][7]) == 24 and ("000", "1102", "17,00") not in c190
    assert sum(num(f[5]) for f in c190.values()) == 400 and num(b[0][22]) == 24


def test_natureza_acompanha_o_cfop_quando_o_sistema_usa_o_cfop():
    from app.engine.ajuste_sped import Corretor, Reg
    c = Corretor(None, 0, "2024-11", None)
    c.naturezas, c.novas_0400, c.tam = {"1102"}, [], {}
    assert c._natureza("1403") == "1403" and c.novas_0400[0].texto().startswith("|0400|1403|Compra para comercializacao")
    assert c._natureza("1102") == "1102" and len(c.novas_0400) == 1
    assert aj.cfop_entrada("5405", "1102", True) == "1403" and aj.cfop_entrada("5102", "1403", False) == "1102"
    assert aj.cfop_entrada("5102", "1556", False) == "1556" and aj.cfop_entrada("6202", None, False) == "2202"
    assert aj.cst_entrada("0101", None) == "090" and aj.cst_entrada("010", "000") == "060"
    assert aj.cst_entrada("061", "010") == "061" and aj.cst_entrada("020", "000") == "020"
    assert Reg is not None


def test_ncm_do_cadastro_e_genero():
    a3 = next(f for f in L if f[1] == "0200" and f[2] == "A3")
    assert (a3[8], a3[10]) == ("19053100", "19")


def test_nota_que_falta_e_lancada_e_cancelada_sai():
    b = _bloco(L, K_FALTA)
    itens = [f for f in b if f[1] == "C170"]
    assert [f[3] for f in itens] == ["A1", f"{FORN[:8]}-F9"]     # código aprendido das notas já lançadas
    assert any(f[1] == "0200" and f[2] == f"{FORN[:8]}-F9" and f[8] == "21069090" for f in L)
    assert num(b[0][22]) == 12 and sum(num(f[5]) for f in b if f[1] == "C190") == 100
    assert not any(f[1] == "C100" and f[9] == K_CANC for f in L)
    fim = next(f for f in L if f[1] == "C100" and f[9] == K_FIM)   # pela emissão: lançada no mês, entrada = emissão
    assert (fim[10], fim[11]) == ("29112024", "29112024")


def test_ipi_fora_do_valor_do_item_e_venda():
    b = _bloco(L, K_IPI)
    assert num(next(f for f in b if f[1] == "C170")[7]) == 100 and num(b[0][25]) == 10 and num(b[0][16]) == 100
    assert sum(num(f[5]) for f in b if f[1] == "C190") == 110
    s = _bloco(L, K_SAI)
    assert num(next(f for f in s if f[1] == "C170")[15]) == 17 and [f[4] for f in s if f[1] == "C190"] == ["17,00"]


def test_apuracao_e_contadores():
    e110 = next(f for f in L if f[1] == "E110")
    # débitos +7 (venda); créditos: -22 (nota 801: 34+12 -> 24), -0 (cancelada sem ICMS), +12 (nota 803 lançada),
    # +0 (nota 804 do fim do mês, sem ICMS)
    assert num(e110[2]) == 17 and num(e110[6]) == 65 and num(e110[13]) == 0 and num(e110[14]) == 48
    from collections import Counter
    cont = Counter(f[1] for f in L)
    for f in L:
        if f[1] == "9900":
            assert int(f[3]) == cont[f[2]], f
    assert int(L[-1][2]) == len(L)
    assert int(next(f for f in L if f[1] == "C990")[2]) == sum(1 for f in L if f[1][0] == "C")
    assert int(next(f for f in L if f[1] == "0990")[2]) == sum(1 for f in L if f[1][0] == "0")
    assert int(next(f for f in L if f[1] == "9990")[2]) == sum(1 for f in L if f[1][0] == "9")


def test_relatorio_e_reimportacao_sem_pendencia_corrigivel():
    from app.reports.relatorios import gerar_excel_correcao
    from openpyxl import load_workbook
    wb = load_workbook(gerar_excel_correcao(EID, "2024-11", RES))
    assert wb.sheetnames == ["Resumo", "O que mudou", "Não corrigido"]
    assert wb["O que mudou"].max_row == len(RES["mudancas"]) + 1
    r = importar([RES["sped"]])
    assert r[0]["status"] == "IMPORTADO" and r[0]["substituiu"]
    with db.tx() as con:
        sobra = {(a["codigo"], a["gravidade"]) for a in cz.cruzar(con, EID, "2024-11")["inconsistencias"]}
    assert sobra == set()


def test_api_corrigir():
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, client=("127.0.0.1", 50000))
    assert any(o["codigo"] == "CREDITO_MAIOR" for o in c.get("/api/cruzamento/opcoes").json())
    r = c.post(f"/api/empresas/{EID}/cruzamento/corrigir", json={"periodo": "2024-11"})
    assert r.status_code == 200 and r.json()["sped"]["nome"].endswith("_corrigido_SEFAZ.txt")
    assert c.post(f"/api/empresas/{EID}/cruzamento/corrigir", json={"periodo": "2023-01"}).status_code == 400


def test_reimportar_guarda_copia_se_o_arquivo_sumiu():
    p = efd(TMP / "efd_copia.txt")
    p2 = TMP / "efd_copia2.txt"
    p2.write_bytes(p.read_bytes().replace(b"MERCADO AJUSTE LTDA", b"MERCADO AJUSTE LTDB"))
    importar([p2])
    with db.tx() as con:
        a = con.execute("SELECT id, caminho FROM arquivos_sped WHERE nome='efd_copia2.txt'").fetchone()
        Path(a["caminho"]).unlink()
    assert importar([p2])[0]["status"] == "JA_IMPORTADO"
    with db.tx() as con:
        assert Path(con.execute("SELECT caminho FROM arquivos_sped WHERE id=?", (a["id"],)).fetchone()[0]).is_file()
