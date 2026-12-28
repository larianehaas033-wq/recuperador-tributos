"""Álcool de limpeza x etanol combustível: o NCM 2207.10.90 é o mesmo, a tributação não (28/12/2026).

ST em SC só para o etanol hidratado combustível (RICMS/SC-01, Anexo 1-A, CEST 06.001.01); material de limpeza saiu da ST em
01/04/2018 (Decreto SC 1.541/2018). Gasolina, diesel, GLP e biodiesel: ICMS monofásico (Anexo 12, art. 1º), CST 61."""
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app.engine.cadastro import gerar  # noqa: E402
from app.engine.comum import NUM_COLS, to_frame  # noqa: E402
from app.engine.precificacao import monofasico  # noqa: E402
from app.engine.runner import ITEM_SELECT  # noqa: E402
from app.engine.sugestao_icms import sugerir  # noqa: E402
from app.rules.loader import carregar  # noqa: E402

BASE = carregar()
LIMPEZA = ["ALCOOL GEL ACENDEDOR 500G", "ALCOOL GEL 70 INPM 430G", "ALCOOL 92,8 INPM 1L", "ALCOOL ETILICO HIDRATADO 1L",
           "ALCOOL LIQUIDO 1L", "ACENDEDOR GEL ETANOL 500G", "GEL COMBUSTIVEL P/ LAREIRA 1L"]
POSTO = ["ETANOL HIDRATADO COMUM", "ALCOOL COMBUSTIVEL", "ALCOOL HIDRATADO CARBURANTE", "ETANOL ADITIVADO"]


def _cadastro(ncm, desc, cst_icms, regime="LUCRO_REAL"):
    """Linha da tela de produtos para uma venda (item de XML)."""
    vazio = to_frame([], ITEM_SELECT + ["modelo"])
    item = {c: None if c not in NUM_COLS else 0.0 for c in ITEM_SELECT + ["modelo"]}
    item.update(cod_item="P1", ncm=ncm, descricao=desc, cfop="5102", cst_icms=cst_icms, cst_pis="01", cst_cofins="01",
                data="2026-11-10", vl_item=10.0, vl_desc=0.0, ind_oper="1", origem="XML")
    prod = {"P1": {"cod_item": "P1", "descricao": desc, "ncm": ncm, "tipo_item": "00"}}
    emp = {"regime": regime, "uf": "SC", "ind_ativ": "2"}
    return gerar(BASE, emp, prod, vazio, vazio, to_frame([tuple(item.values())], ITEM_SELECT + ["modelo"]).with_row_index("rid"), {}, {}, date(2026, 12, 28))[0]


@pytest.mark.parametrize("desc", LIMPEZA)
def test_alcool_de_limpeza_nao_tem_st(desc):
    assert BASE.na_st("SC", "22071090", "2026-12-28", desc) is None
    assert not BASE._candidatos_st("SC", "22071090", "2026-12-28", desc)
    assert BASE.fora_da_st("SC", "22071090", "2026-12-28", desc)
    assert not monofasico("22071090", "", desc)
    s = sugerir(dict(ncm="22071090", descricao=desc, cst="060", cfop="5405", vl_item=100, aliq=0, bc=0), "SC", "SC", "2026-12-28",
                contribuinte=False)
    assert (s["cst"], s["cfop"], s["aliq"]) == ("000", "5102", 17.0)
    s = sugerir(dict(ncm="22071090", descricao=desc, cst="000", cfop="5102", vl_item=100, aliq=12, bc=100), "SC", "SC", "2026-12-28",
                contribuinte=True)
    assert s["aliq"] == 12.0                              # só o álcool carburante fica fora dos 12% (art. 26, § 5º, V)


@pytest.mark.parametrize("desc", POSTO)
def test_etanol_combustivel_continua_na_st(desc):
    assert BASE.na_st("SC", "22071090", "2026-12-28", desc)["cest"] == "06.001.01"
    assert monofasico("22071090", "", desc)


def test_pis_cofins_do_alcool_e_monofasico_sem_rotulo_de_combustivel():
    for ncm in ("22071090", "22072019"):
        r = BASE.classificar(ncm, "2026-12-28", "MONOFASICO", "ALCOOL GEL 500G")
        assert r.codigo == "MONO_ALCOOL" and "Combust" not in r.grupo and "611/2017" in r.fundamento
    assert BASE.classificar("27101259", "2026-12-28", "MONOFASICO", "GASOLINA").codigo == "MONO_COMBUSTIVEIS"


def test_cachaca_e_bebida_em_2207_continuam_na_st():
    assert BASE.na_st("SC", "22072019", "2026-12-28", "CACHACA 1L")["cest"] == "02.004.00"
    assert BASE.na_st("SC", "22084000", "2026-12-28", "CACHACA 1L")["cest"] == "02.004.00"
    assert BASE.na_st("SC", "22089000", "2026-12-28", "BEBIDA MISTA 1L")["cest"] == "02.999.00"
    assert BASE.na_st("SC", "22072019", "2026-12-28", "ALCOOL 46 INPM 1L") is None


@pytest.mark.parametrize("ncm,desc", [("27111910", "GLP P13"), ("27101259", "GASOLINA COMUM"), ("27101921", "DIESEL S10"), ("38260000", "BIODIESEL B100")])
def test_combustivel_monofasico_e_cst_61(ncm, desc):
    s = sugerir(dict(ncm=ncm, descricao=desc, cst="060", cfop="5656", vl_item=100, aliq=0, bc=0), "SC", "SC", "2026-12-28")
    assert (s["cst"], s["cfop"], s["icms"]) == ("061", "5656", 0)
    s = sugerir(dict(ncm=ncm, descricao=desc, cst="061", cfop="5656", vl_item=100, aliq=0, bc=0), "SC", "SC", "2026-12-28")
    assert s["ok"]


@pytest.mark.parametrize("atual", ["000", "060"])
@pytest.mark.parametrize("desc", LIMPEZA)
def test_tela_de_produtos_alcool_de_limpeza(desc, atual):
    r = _cadastro("22071090", desc, atual)
    assert (r["cst_pis_cofins"], r["cst_icms"], r["csosn"]) == ("04", "000", "102"), r["observacao"]
    assert ("CST ICMS 060 → 000" in r["divergencias"]) == (atual == "060")


def test_tela_de_produtos_combustivel():
    r = _cadastro("22071090", "ETANOL HIDRATADO COMUM", "060")
    assert (r["cst_pis_cofins"], r["cst_icms"], r["csosn"]) == ("04", "060", "500")
    for ncm, desc in (("27111910", "GLP P13"), ("27101259", "GASOLINA COMUM")):
        r = _cadastro(ncm, desc, "061")
        assert (r["cst_icms"], r["csosn"]) == ("061", "61") and not any("ICMS" in d for d in r["divergencias"])
