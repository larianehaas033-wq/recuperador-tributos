import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config, db  # noqa: E402
from app.engine import consulta_lote as cl  # noqa: E402

db.init() if hasattr(db, "init") else db.inicializar()


def _planilha():
    pasta = config.DATA_DIR / "uploads" / "ncm-teste01"
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / "produtos.csv"
    arq.write_text("codigo;descricao;ncm\n1;SALGADINHO ROY 200G;19059090\n2;PAO FRANCES KG;19059090\n", encoding="utf-8")
    return arq


def test_reanalisar_e_excluir_lista():
    arq = _planilha()
    r = cl.processar([arq])
    lote = r["lote"]
    lista = {x["lote"]: x for x in cl.listar_lotes()}
    assert lista[lote]["nome"] == "produtos.csv" and lista[lote]["produtos"] == 2 and lista[lote]["arquivos_ok"]
    r2 = cl.reanalisar(lote)
    assert r2["lote"] == lote and r2["produtos"] == 2       # mesma lista, sem importar de novo
    cods = {l["descricao"]: l["cclasstrib"] for l in r2["linhas"]}
    assert cods["PAO FRANCES KG"] == "200003" and cods["SALGADINHO ROY 200G"] == "000001"
    # sem os arquivos originais, usa os produtos gravados
    arq.unlink()
    r3 = cl.reanalisar(lote)
    assert r3["produtos"] == 2 and not next(x for x in cl.listar_lotes() if x["lote"] == lote)["arquivos_ok"]
    cl.excluir_lote(lote)
    assert lote not in {x["lote"] for x in cl.listar_lotes()}
    assert not arq.parent.exists()


def test_consulta_ncm_pelo_sped():
    pasta = config.DATA_DIR / "uploads" / "ncm-sped01"
    pasta.mkdir(parents=True, exist_ok=True)
    sp = pasta / "efd.txt"
    sp.write_text("\n".join([
        "|0000|017|0|01012027|31012027|MERCADO SPED LTDA|11222333000144||SC|123||4219200|||A|0|",
        "|0200|A1|PAO FRANCES KG||||00|19059090||||",
        "|0200|B2|SALGADINHO ROY 200G||||00|19059090||||",
        "|0200|C3|PAPEL A4 ESCRITORIO||||07|48025610||||",
        "|C001|0|", "|9999|5|"]), encoding="latin-1")
    r = cl.processar([sp])
    cods = {l["descricao"]: l["cclasstrib"] for l in r["linhas"]}
    assert cods["PAO FRANCES KG"] == "200003" and cods["SALGADINHO ROY 200G"] == "000001"
    assert "PAPEL A4 ESCRITORIO" in cods                                             # todos os itens do 0200
    papel = next(l for l in r["linhas"] if l["descricao"] == "PAPEL A4 ESCRITORIO")
    assert papel["tipo_sped"] == "07" and papel["tipo_sped_nome"] == "Uso e consumo"
    ruim = pasta / "lixo.txt"
    ruim.write_text("abc def\nghi", encoding="utf-8")
    import pytest
    with pytest.raises(ValueError, match="não consegui ler"):
        cl.ler_planilha(ruim)


def test_sped_notas_e_previa_de_ncm():
    pasta = config.DATA_DIR / "uploads" / "ncm-sped02"
    pasta.mkdir(parents=True, exist_ok=True)
    sp = pasta / "efd.txt"
    sp.write_text("\n".join([
        "|0000|017|0|01012027|31012027|MERCADO SPED LTDA|11222333000144||SC|123||4219200|||A|0|",
        "|0150|F1|DISTRIBUIDORA NORTE|1058|99888777000166||||||||",
        "|0200|A1|ARROZ TIPO 1 5KG||||07|10063021||||",
        "|0200|B2|COXA DE FRANGO KG||||00|02071400||||",
        "|C001|0|",
        "|C100|0|1|F1|55|00|1|100|" + "1" * 44 + "|05012027|05012027|300,00|0|0|0|300,00|0|0|0|0|300,00|0|0|0|0|0|0|0|0|",
        "|C170|1|A1|ARROZ|10|UN|100,00|0|0|000|1102||100,00|7,00|7,00|0|0|0|0|||0|0|0|0|||||||||||||",
        "|C170|2|A1|ARROZ|5|UN|50,00|0|0|000|1102||50,00|7,00|3,50|0|0|0|0|||0|0|0|0|||||||||||||",
        "|C100|0|1|F1|55|00|1|101|" + "2" * 44 + "|09012027|09012027|80,00|0|0|0|80,00|0|0|0|0|80,00|0|0|0|0|0|0|0|0|",
        "|C170|1|A1|ARROZ|8|UN|80,00|0|0|000|1102||80,00|7,00|5,60|0|0|0|0|||0|0|0|0|||||||||||||",
        "|C990|8|", "|9999|10|"]), encoding="latin-1")
    r = cl.processar([sp])
    arroz = next(l for l in r["linhas"] if l["codigo"] == "A1")
    assert arroz["notas_total"] == 2 and [n["numero"] for n in arroz["notas"]] == ["100", "101"]
    assert arroz["notas"][0]["participante"] == "DISTRIBUIDORA NORTE" and arroz["notas"][0]["tipo"] == "Entrada"
    # troca para um NCM de outro produto: avisa
    pv = cl.previa_ncm(r["lote"], arroz["idx"], "22030000")
    assert pv["ok"] and pv["nivel"] == "atencao" and any("capítulo" in a for a in pv["avisos"])
    assert any("já estava certo" in a for a in pv["avisos"])
    assert not cl.previa_ncm(r["lote"], arroz["idx"], "99999999")["ok"]
    # grava a troca mesmo com o sistema dizendo que estava certo, e a planilha do cliente lista as notas
    cl.salvar_escolhas(r["lote"], [{"idx": arroz["idx"], "ncm": "10063011"}], "teste")
    pc = cl.planilha_cliente(r["lote"])
    from openpyxl import load_workbook
    wb = load_workbook(config.DATA_DIR / "relatorios" / pc["arquivo"])
    assert "Notas com os produtos" in wb.sheetnames
    assert "NF 100" in str(wb["Correções"]["N6"].value)


def test_planilhas_do_excel_xls_xml_html_e_aba_certa():
    import shutil
    pasta = config.DATA_DIR / "uploads" / "ncm-xls01"
    pasta.mkdir(parents=True, exist_ok=True)
    # .xls de verdade (Excel 97-2003), com a lista na 2ª aba e o cabeçalho na 3ª linha
    xls = pasta / "cadastro.xls"
    shutil.copy(Path(__file__).parent / "cadastro_exemplo.xls", xls)
    # .xls que na verdade é planilha XML 2003
    xml = pasta / "sistema_xml.xls"
    xml.write_text('<?xml version="1.0"?><Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
                   'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet"><Worksheet ss:Name="P"><Table>'
                   '<Row><Cell><Data ss:Type="String">Codigo</Data></Cell><Cell><Data ss:Type="String">Descricao</Data></Cell>'
                   '<Cell><Data ss:Type="String">NCM</Data></Cell></Row>'
                   '<Row><Cell><Data ss:Type="String">201</Data></Cell><Cell><Data ss:Type="String">PAO FRANCES KG</Data></Cell>'
                   '<Cell><Data ss:Type="String">1905.90.90</Data></Cell></Row></Table></Worksheet></Workbook>', encoding="utf-8")
    # .xls que na verdade é tabela HTML
    html = pasta / "sistema_html.xls"
    html.write_text("<html><body><table><tr><th>Código</th><th>Descrição</th><th>NCM</th></tr>"
                    "<tr><td>301</td><td>SALGADINHO ROY 200G</td><td>19059090</td></tr></table></body></html>",
                    encoding="latin-1")
    for arq, esperado in ((xls, {"PAO FRANCES KG": "200003", "SALGADINHO ROY 200G": "000001"}),
                          (xml, {"PAO FRANCES KG": "200003"}), (html, {"SALGADINHO ROY 200G": "000001"})):
        r = cl.processar([arq])
        assert {l["descricao"]: l["cclasstrib"] for l in r["linhas"]} == esperado, arq.name
    cods = {l["codigo"] for l in cl.processar([xls])["linhas"]}
    assert cods == {"101", "102"}                       # código sem ".0"


def test_sugerir_ncm_para_ncm_invalido():
    pasta = config.DATA_DIR / "uploads" / "ncm-sug01"
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / "p.csv"
    arq.write_text("codigo;descricao;ncm\n1;COXA E SOBRECOXA DE FRANGO CONGELADA KG;02071400\n2;ARROZ BRANCO TIPO 1 5KG;10063099\n",
                   encoding="utf-8")
    r = cl.processar([arq])
    coxa = next(l for l in r["linhas"] if l["codigo"] == "1")
    assert coxa["situacao"] == "NCM inválido"
    sug = cl.sugerir_ncm(r["lote"], coxa["idx"])
    ncms = [s["ncm"] for s in sug]
    assert ncms and all(n.startswith("0207") for n in ncms[:3]), sug
    assert sug[0]["tratamento"] and sug[0]["descricao"] and sug[0]["motivo"]


def test_planilha_traz_o_codigo_do_produto():
    import openpyxl
    pasta = config.DATA_DIR / "uploads" / "ncm-cod01"
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / "cad.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Cód. Interno", "Código de barras", "Descrição", "Classificação fiscal"])
    ws.append([1050.0, "7891000100103", "PAO FRANCES KG", "19059090"])
    ws.append(["00077", "7891000100110", "SALGADINHO ROY 200G", "19059090"])
    wb.save(arq)
    r = cl.processar([arq])
    assert {l["codigo"] for l in r["linhas"]} == {"1050", "00077"}
