"""Código de barras (GTIN/EAN) na consulta de NCM em lote: leitura da planilha, do SPED (0200) e do XML,
coluna nas planilhas exportadas e gravação de um produto só. Dados fictícios."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import openpyxl  # noqa: E402
import pytest  # noqa: E402

from app import config, db  # noqa: E402
from app.engine import consulta_lote as cl  # noqa: E402

db.init()

CNPJ = "74111222000133"
GTIN_A = "7890000000017"     # inventados, com dígito verificador válido
GTIN_B = "7890000000024"
GTIN_C = "7890000000031"


def _dv_ok(g: str) -> bool:
    soma = sum(int(d) * (3 if i % 2 else 1) for i, d in enumerate(g[:-1]))
    return (10 - soma % 10) % 10 == int(g[-1])


def test_gtins_ficticios_tem_digito_valido():
    assert all(_dv_ok(g) for g in (GTIN_A, GTIN_B, GTIN_C))


def _pasta(nome):
    p = config.DATA_DIR / "uploads" / f"ncm-{nome}"
    p.mkdir(parents=True, exist_ok=True)
    return p


# ------------------------------------------------------------------------------------------ planilha
@pytest.mark.parametrize("cab", ["Código de barras", "CÓDIGO DE BARRAS", "Cód. Barras", "cod_barras", "EAN",
                                 " ean 13 ", "EAN13", "GTIN", "gtin/ean", "cEAN", "Codigo  de   Barra"])
def test_cabecalhos_de_codigo_de_barras(cab):
    m = cl._mapear(["Código", "Descrição", "NCM", cab])
    assert m["barras"] == 3 and m["codigo"] == 0 and m["ncm"] == 2


def test_cabecalho_que_nao_e_codigo_de_barras():
    m = cl._mapear(["Código", "Descrição", "NCM", "CEST", "Valor"])
    assert "barras" not in m


def test_planilha_csv_le_codigo_de_barras():
    arq = _pasta("barras-csv") / "produtos.csv"
    arq.write_text("Código;Descrição;NCM;Cód. de Barras\n"
                   f"1;PAO FRANCES KG;19059090;{GTIN_A}\n"
                   "2;SALGADINHO TESTE 200G;19059090;SEM GTIN\n"
                   "3;BISCOITO TESTE;19053100;\n", encoding="utf-8")
    itens = {x["codigo"]: x for x in cl.ler_planilha(arq)}
    assert itens["1"]["cod_barras"] == GTIN_A
    assert itens["2"]["cod_barras"] == "" and itens["3"]["cod_barras"] == ""


def test_planilha_xlsx_numero_e_sem_codigo_interno():
    arq = _pasta("barras-xlsx") / "produtos.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Descrição", "NCM", "GTIN"])
    ws.append(["PAO FRANCES KG", "19059090", int(GTIN_B)])          # Excel guarda como número
    ws.append(["SALGADINHO TESTE 200G", "19059090", float(GTIN_C)])
    wb.save(arq)
    itens = cl.ler_planilha(arq)
    assert [x["cod_barras"] for x in itens] == [GTIN_B, GTIN_C]
    assert [x["codigo"] for x in itens] == [GTIN_B, GTIN_C]          # sem código interno, o GTIN identifica


# --------------------------------------------------------------------------------------------- SPED
def _sped(pasta):
    sp = pasta / "efd.txt"
    # 0200: |REG|COD_ITEM|DESCR_ITEM|COD_BARRA|COD_ANT_ITEM|UNID_INV|TIPO_ITEM|COD_NCM|EX_IPI|COD_GEN|COD_LST|ALIQ_ICMS|CEST|
    sp.write_text("\n".join([
        f"|0000|017|0|01012027|31012027|MERCADO FICTICIO LTDA|{CNPJ}||SC|123||4219200|||A|0|",
        "|0150|F1|DISTRIBUIDORA FICTICIA|1058|99888777000166||||||||",
        f"|0200|A1|PAO FRANCES KG|{GTIN_A}||KG|00|19059090|||||",
        "|0200|B2|SALGADINHO TESTE 200G|SEM GTIN||UN|00|19059090|||||",
        "|0200|C3|PAPEL A4 ESCRITORIO|||UN|07|48025610|||||",
        "|C001|0|",
        "|C100|0|1|F1|55|00|1|100|" + "1" * 44 + "|05012027|05012027|30,00|0|0|0|30,00|0|0|0|0|30,00|0|0|0|0|0|0|0|0|",
        "|C170|1|A1|PAO|3|KG|30,00|0|0|000|1102||30,00|7,00|2,10|0|0|0|0|||0|0|0|0|||||||||||||",
        "|C990|4|", "|9999|10|"]), encoding="latin-1")
    return sp


def test_sped_0200_campo_4_cod_barra():
    itens = {x["codigo"]: x for x in cl.ler_sped(_sped(_pasta("barras-sped")))}
    assert itens["A1"]["cod_barras"] == GTIN_A
    assert itens["B2"]["cod_barras"] == ""              # SEM GTIN
    assert itens["C3"]["cod_barras"] == ""
    assert itens["A1"]["ncm"] == "19059090" and itens["A1"]["tipo_sped"] == "00"


# ---------------------------------------------------------------------------------------------- XML
def _xml(pasta):
    def det(i, cprod, desc, ncm, cean, ceantrib):
        return (f'<det nItem="{i}"><prod><cProd>{cprod}</cProd><cEAN>{cean}</cEAN><xProd>{desc}</xProd>'
                f"<NCM>{ncm}</NCM><CFOP>5102</CFOP><vProd>10.00</vProd><cEANTrib>{ceantrib}</cEANTrib></prod>"
                "<imposto></imposto></det>")
    (pasta / "1.xml").write_text(
        '<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe1"><ide><mod>65</mod><nNF>1</nNF>'
        f"<dhEmi>2026-12-10T10:00:00-03:00</dhEmi><tpNF>1</tpNF></ide><emit><CNPJ>{CNPJ}</CNPJ><xNome>MERCADO "
        "FICTICIO</xNome></emit>"
        + det(1, "10", "PAO FRANCES KG", "19059090", GTIN_A, GTIN_A)
        + det(2, "20", "SALGADINHO TESTE 200G", "19059090", "", GTIN_B)
        + det(3, "30", "BISCOITO TESTE", "19053100", "SEM GTIN", "sem gtin")
        + det(4, "40", "BOLACHA TESTE", "19053100", "SEM GTIN", GTIN_C)
        + "</infNFe></NFe></nfeProc>", encoding="utf-8")
    return pasta / "1.xml"


def test_xml_cean_ceantrib_e_sem_gtin():
    itens, notas = cl.ler_xmls([_xml(_pasta("barras-xml"))])
    cod = {x["codigo"]: x["cod_barras"] for x in itens}
    assert notas == 1
    assert cod == {"10": GTIN_A, "20": GTIN_B, "30": "", "40": GTIN_C}


# ------------------------------------------------------------------------------- tela e planilhas
def _cabecalho(ws, linha):
    return [c.value for c in ws[linha]]


def test_coluna_na_tela_e_nas_planilhas():
    with db.tx() as con:
        con.execute("DELETE FROM correcoes_produtos")
    pasta = _pasta("barras-excel")
    xml = _xml(pasta)
    r = cl.processar([xml])
    lin = {x["codigo"]: x for x in r["linhas"]}
    assert lin["10"]["cod_barras"] == GTIN_A and lin["30"]["cod_barras"] == ""   # vai para a tabela da tela

    wb = openpyxl.load_workbook(config.DATA_DIR / "relatorios" / r["arquivo"])
    ws = wb["Tributação por produto"]
    cab = _cabecalho(ws, 1)
    assert cab[:3] == ["Código", "Código de barras", "Descrição"]
    vals = {row[0]: row[1] for row in ws.iter_rows(min_row=2, values_only=True)}
    assert vals["10"] == GTIN_A and vals["20"] == GTIN_B

    # SPED: produto com notas, trocado de NCM, mais um pendente
    sp = _sped(_pasta("barras-excel-sped"))
    r2 = cl.processar([sp])
    l2 = {x["codigo"]: x for x in r2["linhas"]}
    cl.salvar_escolhas(r2["lote"], [{"idx": l2["A1"]["idx"], "ncm": "19052090"}], "Teste")
    pl = cl.planilha_cliente(r2["lote"])
    wb = openpyxl.load_workbook(config.DATA_DIR / "relatorios" / pl["arquivo"])
    ws = wb["Correções"]
    assert _cabecalho(ws, 5)[:3] == ["Código do produto", "Código de barras", "Descrição"]
    corr = {row[0]: row for row in ws.iter_rows(min_row=6, values_only=True)}
    assert corr["A1"][1] == GTIN_A and corr["A1"][4] == "1905.20.90"
    wn = wb["Notas com os produtos"]
    assert _cabecalho(wn, 1)[:2] == ["Código do produto", "Código de barras"]
    assert next(wn.iter_rows(min_row=2, values_only=True))[1] == GTIN_A
    if "A definir" in wb.sheetnames:
        assert _cabecalho(wb["A definir"], 2)[:2] == ["Código", "Código de barras"]


def test_a_definir_tem_codigo_de_barras():
    with db.tx() as con:
        con.execute("DELETE FROM correcoes_produtos")
    pasta = _pasta("barras-pend")
    arq = pasta / "produtos.csv"
    arq.write_text("codigo;descricao;ncm;ean\n"
                   f"1;PAO FRANCES KG;19059090;{GTIN_A}\n"
                   f"2;PRODUTO SEM NCM CERTO;99999999;{GTIN_B}\n", encoding="utf-8")
    r = cl.processar([arq])
    lin = {x["codigo"]: x for x in r["linhas"]}
    assert lin["2"]["situacao"] == "NCM inválido"          # fica para o escritório definir
    cl.salvar_escolhas(r["lote"], [{"idx": lin["1"]["idx"], "ncm": "19052090"}], "Teste")
    pl = cl.planilha_cliente(r["lote"])
    wb = openpyxl.load_workbook(config.DATA_DIR / "relatorios" / pl["arquivo"])
    wp = wb["A definir"]
    assert _cabecalho(wp, 2)[:2] == ["Código", "Código de barras"]
    assert {row[0]: row[1] for row in wp.iter_rows(min_row=3, values_only=True)}["2"] == GTIN_B


# ---------------------------------------------------------------------- salvar um produto só (mesma rota)
def test_salvar_uma_linha_pela_rota_de_escolhas():
    from fastapi.testclient import TestClient

    from app.main import app
    with db.tx() as con:
        con.execute("DELETE FROM correcoes_produtos")
    arq = _pasta("barras-linha") / "produtos.csv"
    arq.write_text("codigo;descricao;ncm;codigo de barras\n"
                   f"1;PAO FRANCES KG;19059090;{GTIN_A}\n"
                   f"2;SALGADINHO TESTE 200G;19059090;{GTIN_B}\n", encoding="utf-8")
    r = cl.processar([arq])
    lin = {x["codigo"]: x for x in r["linhas"]}
    c = TestClient(app, client=("127.0.0.1", 50000))
    resp = c.post("/api/ncm/escolhas", json={"lote": r["lote"],
                                             "escolhas": [{"idx": lin["2"]["idx"], "cclasstrib": "000001"}]})
    assert resp.status_code == 200, resp.text
    linhas = resp.json()["linhas"]
    assert len(linhas) == 1 and linhas[0]["idx"] == lin["2"]["idx"] and linhas[0]["confirmado"]
    # só aquele produto ficou gravado; o outro segue como estava
    dados, _ = cl._ler_lote(r["lote"])
    prods = dados["produtos"]
    assert prods[lin["2"]["idx"]]["confirmado"] and prods[lin["2"]["idx"]]["cod_barras"] == GTIN_B
    assert not prods[lin["1"]["idx"]].get("confirmado")
    with db.tx() as con:
        n = con.execute("SELECT count(*) FROM correcoes_produtos").fetchone()[0]
    assert n == 1
    # reanálise sem os arquivos mantém o código de barras gravado
    arq.unlink()
    r2 = cl.reanalisar(r["lote"])
    assert {x["codigo"]: x["cod_barras"] for x in r2["linhas"]} == {"1": GTIN_A, "2": GTIN_B}
