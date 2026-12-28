"""DARF 1410 (DCTFWeb): achar o PIS e a COFINS no meio do INSS, IRRF, IRPJ e CSLL (valores fictícios)."""
import sys
from decimal import Decimal as Dec
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine.pagamentos_ecac import ler_texto, separar_dctfweb  # noqa: E402

LISTA = """
25/03/2030 1410 07163008000000004 28/02/2030 4.606,00 0,00 0,00 4.606,00
25/03/2030 1410 07163008000000005 28/02/2030 1.000,00 0,00 0,00 1.000,00
17/03/2030 1410 07163007000000001 28/02/2030 2.111,11 0,00 0,00 2.111,11
30/05/2030 1410 07163014000000002 30/04/2030 8.222,22 0,00 0,00 8.222,22
"""


def test_par_pela_proporcao_mesmo_com_efd_zerada():
    ps = ler_texto(LISTA)
    r = separar_dctfweb([p for p in ps if p["periodo"] == "2030-02"], Dec(0), Dec(0))
    assert [(t, p["principal"]) for t, p in r] == [("PIS", Dec("1000.00")), ("COFINS", Dec("4606.00"))]


def test_inss_irpj_e_csll_ficam_de_fora():
    ps = ler_texto(LISTA)
    assert separar_dctfweb([p for p in ps if p["periodo"] == "2030-04"], Dec("100"), Dec("460.60")) == []


def test_um_darf_so_para_pis_e_cofins_divide_pela_aliquota():
    ps = ler_texto("23/06/2030 1410 07163017000000006 31/05/2030 925,00 0,00 0,00 925,00\n"
                   "24/06/2030 1410 07163017000000003 31/05/2030 5.333,33 0,00 0,00 5.333,33")
    r = dict(separar_dctfweb(ps, Dec("164.00"), Dec("756.00")))
    assert r["PIS"]["principal"] == Dec("165.00") and r["COFINS"]["principal"] == Dec("760.00")
    assert r["PIS"]["num_darf"] == r["COFINS"]["num_darf"] and r["PIS"]["dividido"]


def test_darf_igual_a_um_tributo_da_efd():
    ps = ler_texto("23/06/2030 1410 07163017000000007 31/05/2030 760,00 0,00 0,00 760,00")
    assert [t for t, _ in separar_dctfweb(ps, Dec("165"), Dec("760"))] == ["COFINS"]
