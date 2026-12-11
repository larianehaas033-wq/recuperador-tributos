"""Redução linear de benefícios (LC 224/2025): desde 01/04/2026 a venda de produto de alíquota zero paga 10% da
alíquota do sistema padrão (0,065%/0,30% no cumulativo; 0,165%/0,76% no não cumulativo), com CST 06 mantido
(NT EFD-Contribuições 012/2026). A restituição de "alíquota zero vendida como tributada" desconta essa parte.
Fora da redução: monofásico, Simples Nacional, Cesta Básica Nacional (Anexo I) e Anexo XV da LC 214/2025."""
import os
import sys
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine.comum import to_frame  # noqa: E402
from app.engine.pis_cofins import MotorPisCofins  # noqa: E402
from app.engine.runner import ITEM_SELECT  # noqa: E402
from app.rules.loader import carregar  # noqa: E402

BASE = carregar()
COLS = ITEM_SELECT + ["modelo"]


def item(data, regime_nc=True, **kw):
    pis, cof = (1.65, 7.6) if regime_nc else (0.65, 3.0)
    d = {c: None for c in COLS}
    d.update(dict(origem="C170", periodo=data[:7], data=data, qtd=1.0, vl_item=1000.0, vl_desc=0.0,
                  vl_bc_icms=0.0, aliq_icms=0.0, vl_icms=0.0, vl_bc_icms_st=0.0, vl_icms_st=0.0, vl_ipi=0.0,
                  cst_pis="01", vl_bc_pis=1000.0, aliq_pis=pis, vl_pis=pis * 10, cst_cofins="01",
                  vl_bc_cofins=1000.0, aliq_cofins=cof, vl_cofins=cof * 10, cfop="5102", ind_oper="1",
                  cnpj_part="12345678000199"))
    d.update(kw)
    return [d[c] for c in COLS]


def rodar(itens, regime="LUCRO_REAL"):
    df = to_frame(itens, COLS).with_row_index("rid")
    motor = MotorPisCofins(BASE, {"regime": regime, "ind_ativ": "2", "uf": "SC"}, df, to_frame([], COLS), {},
                           date(2026, 12, 11), {}, None)
    return [c for c in motor.executar()[0] if c.tese in ("PISCOF_ALIQ_ZERO_SAIDA", "PISCOF_MONO_SAIDA")]


ADUBO = dict(cod_item="A1", ncm="31021010", descricao="UREIA FERTILIZANTE 50KG")       # Lei 10.925, art. 1º, I
ARROZ = dict(cod_item="R1", ncm="10063021", descricao="ARROZ TIPO 1 5KG")              # Anexo I da LC 214
OLEO_GIRASSOL = dict(cod_item="O1", ncm="15121911", descricao="OLEO DE GIRASSOL 900ML")  # 10.925, XXIII; fora do Anexo I
REFRI = dict(cod_item="F1", ncm="22021000", descricao="REFRIGERANTE COLA 2L")            # Lei 13.097 (CONFERIR)
SHAMPOO = dict(cod_item="S1", ncm="33051000", descricao="SHAMPOO 325ML")                 # monofásico


def _por(c, trib):
    return next(x for x in c if x.tributo == trib)


def test_lei_dez_925_antes_de_abril_2026_restitui_tudo():
    c = rodar([item("2026-03-31", **ADUBO)])
    assert _por(c, "PIS").valor_recuperar == Decimal("16.50")
    assert _por(c, "COFINS").valor_recuperar == Decimal("76.00")


def test_lei_dez_925_desde_abril_2026_desconta_dez_por_cento_nao_cumulativo():
    c = rodar([item("2026-04-01", **ADUBO)])
    pis, cof = _por(c, "PIS"), _por(c, "COFINS")
    assert pis.valor_recuperar == Decimal("16.50") - Decimal("1.65")      # 0,165% de 1.000
    assert cof.valor_recuperar == Decimal("76.00") - Decimal("7.60")      # 0,76% de 1.000
    assert pis.cst_correto == "06" and "LC 224/2025" in pis.observacao and "M220" in pis.observacao
    assert "LC 224/2025" in pis.fundamento


def test_cumulativo_desconta_0065_e_030():
    c = rodar([item("2026-10-10", regime_nc=False, **OLEO_GIRASSOL)], regime="LUCRO_PRESUMIDO")
    assert _por(c, "PIS").valor_recuperar == Decimal("6.50") - Decimal("0.65")
    assert _por(c, "COFINS").valor_recuperar == Decimal("30.00") - Decimal("3.00")


def test_cesta_basica_do_anexo_i_fica_fora_da_reducao():
    c = rodar([item("2026-10-10", **ARROZ)])
    assert _por(c, "PIS").valor_recuperar == Decimal("16.50")
    assert "LC 224" not in _por(c, "PIS").observacao


def test_regra_a_conferir_desconta_por_cautela_e_avisa():
    c = rodar([item("2026-10-10", **REFRI)])
    pis = _por(c, "PIS")
    assert pis.valor_recuperar == Decimal("14.85")
    assert "Demonstrativo de Gastos Tributários" in pis.observacao


def test_monofasico_nao_e_alcancado():
    c = rodar([item("2026-10-10", **SHAMPOO)])
    assert _por(c, "PIS").tese == "PISCOF_MONO_SAIDA" and _por(c, "PIS").valor_recuperar == Decimal("16.50")


def test_quem_ja_pagou_so_o_residual_nao_tem_restituicao():
    c = rodar([item("2026-10-10", vl_pis=1.65, aliq_pis=0.165, vl_cofins=7.6, aliq_cofins=0.76, **ADUBO)])
    assert c == []


def test_aliquota_residual_e_vinte_por_cento_a_partir_de_marco_2027():
    regra = BASE.classificar("31021010", "2026-10-10", "ALIQ_ZERO")  # o PIS/COFINS acaba em 2026; a faixa fica na base
    assert BASE.aliquota_residual(regra, "31021010", "2027-03-01", "PIS", True) == Decimal("0.33")
    assert BASE.aliquota_residual(regra, "31021010", "2027-02-28", "COFINS", False) == Decimal("0.3")
    assert BASE.aliquota_residual(regra, "31021010", "2026-03-31", "PIS", True) is None


def test_peixe_fora_do_anexo_i_entra_na_reducao_e_tilapia_nao():
    salmao = BASE.classificar("03044100", "2026-10-10", "ALIQ_ZERO")       # salmonídeo: fora da Cesta Básica
    assert BASE.aliquota_residual(salmao, "03044100", "2026-10-10", "PIS", True) == Decimal("0.165")
    tilapia = BASE.classificar("03046100", "2026-10-10", "ALIQ_ZERO")
    assert BASE.aliquota_residual(tilapia, "03046100", "2026-10-10", "PIS", True) is None


def test_validar_base():
    import json

    from app import config
    from app.rules.loader import validar
    assert validar(json.loads(Path(config.RULES_BUNDLED).read_text(encoding="utf-8"))) == []
