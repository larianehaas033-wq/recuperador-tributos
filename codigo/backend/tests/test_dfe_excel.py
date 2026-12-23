"""Planilha de itens do DF-e (SAT/SEF) no lugar dos XMLs de compra: crédito de ICMS e ST do substituto."""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.parsers.dfe_excel import eh_planilha_dfe, ler_planilha_dfe  # noqa: E402

CAB = ["ChaveAcesso", "SerieDocumento", "NumeroDocumento", "TipoOperacaoDocumento", "SituacaoDocumento", "IdItem",
       "DataEmissaoNfe", "UfEmitente", "SnSnaEmitente", "CnpjEmitente", "CnpjDoDestinatario", "Produto",
       "NcmProduto", "DescricaoProduto", "CfopProduto", "ValorTotalProduto", "ValorDesconto", "TipoIcmsTag",
       "IcmsTributacao", "OrigemMercadoria", "ValorBaseCalculoICMS", "PercentualIcmsAliq", "ValorICMS", "ValorIcmsst",
       "ValorIcmssnCredito", "PisCst", "CofinsCst"]


def _planilha(p):
    import datetime
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(CAB)
    ch = "42261074111222000207550020033969981630781621"
    d = datetime.datetime(2026, 10, 1)
    ws.append([ch, 2, 3396998, "S", "Autorizado", 1, d, "SC", "0", "74111222000207", "74555667000197", "A1",
               "30049099", "DIPIRONA", "5102", 100, 0, "ICMS00", "00", "0", 100, 12, 12, 0, None, "04", "04"])
    ws.append([ch, 2, 3396998, "S", "Autorizado", 2, d, "SC", "0", "74111222000207", "74555667000197", "A2",
               "22029900", "ENERGETICO", "5405", 50, 0, "ICMS10", "10", "0", 50, 17, 8.5, 6, None, "01", "01"])
    sn = "42261074333444000185550070006070431733544472"
    ws.append([sn, 7, 607043, "S", "Autorizado", 1, d, "SC", "1", "74333444000185", "74555667000197", "B1",
               "33059000", "CONDICIONADOR", "5102", 50, 0, "ICMSSN101", "101", "0", 0, 0, 0, 0, 1.5, "04", "04"])
    wb.save(p)
    return p


def test_planilha_vira_notas_como_xml():
    p = _planilha(TMP / "itens.xlsx")
    assert eh_planilha_dfe(p)
    notas = {n["numero"]: n for n in ler_planilha_dfe(p)}
    n = notas["3396998"]
    assert n["vl_icms"] == 20.5 and len(n["itens"]) == 2 and n["crt_emit"] == "3"
    assert n["itens"][1]["cst_icms"] == "010"
    sn = notas["607043"]
    assert sn["crt_emit"] == "1" and sn["itens"][0]["cst_icms"] == "0101" and sn["vl_cred_sn"] == 1.5


def test_total_da_nota_pela_regra_do_vnf():
    """vNF = vProd - vDesc + vST + vFCPST + vFrete + vSeg + vOutro + vII + vIPI + vIPIDevol (MOC, W16). A coluna
    ValorTotalItemNfe vem vazia ou incompleta em parte das notas; ICMS-ST retido antes (ValorIcmsstRet) não soma."""
    import datetime
    import openpyxl
    cab = CAB + ["ValorFrete", "ValorSeguro", "ValorOutrasDespesas", "ValorIpi", "ValorIcmsstRet", "ValorTotalItemNfe"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(cab)
    ch = "42261174555666000177550010000009991000009990"
    d = datetime.datetime(2026, 11, 3)
    base = [ch, 1, 999, "S", "Autorizado", None, d, "SC", "0", "74555666000177", "74111222000133", "A1", "22030000",
            "CERVEJA", "5405", 100, 2, "ICMS10", "10", "0", 0, 0, 0, None, None, "01", "01"]
    l1 = list(base)
    l1[5], l1[23] = 1, 15                       # ICMS-ST desta operação: soma
    ws.append(l1 + [3, 1, 2.35, 5, 0, 0])       # frete, seguro, outras, IPI; vItem vazio
    l2 = list(base)
    l2[5], l2[23], l2[18] = 2, 0, "60"
    ws.append(l2 + [0, 0, 0, 0, 9.9, 80])       # ST retido antes não soma; vItem errado é ignorado
    p = TMP / "vnf.xlsx"
    wb.save(p)
    n = ler_planilha_dfe(p)[0]
    assert n["vl_doc"] == round((100 - 2 + 15 + 3 + 1 + 2.35 + 5) + (100 - 2), 2)
