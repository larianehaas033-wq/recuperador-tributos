"""Valor líquido: bruto menos o crédito de PIS/COFINS tomado errado nas compras (valores conferidos à mão)."""
import json
import os
import sys
import tempfile
from datetime import date
from decimal import Decimal as Dec
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app import db  # noqa: E402
from app.engine.comum import Credito, to_frame  # noqa: E402
from app.engine.liquido import apurar_liquido  # noqa: E402
from app.engine.pis_cofins import MotorPisCofins  # noqa: E402
from app.engine.runner import _aplicar_limites, _resumo  # noqa: E402
from tests.test_verificacao import BASE, COLS, EMP, item, rodar  # noqa: E402

HOJE = date(2026, 12, 28)
# 1% ao mês: a competência 03/2024 é paga em 25/04/2024 -> 05/2024 a 11/2026 (31 meses) + 1% = 32%
SELIC = {f"{a}-{m:02d}": 1.0 for a in range(2021, 2027) for m in range(1, 13)}


def cred(valor, tese="PISCOF_MONO_SAIDA", natureza="RESTITUICAO", periodo="2024-03", trib="PIS", conf="ALTA"):
    return Credito(modulo="PIS_COFINS", tese=tese, tributo=trib, periodo=periodo, data=f"{periodo}-10",
                   valor_recuperar=valor, natureza=natureza, confianca=conf)


def risco(valor, tese="RISCO_CRED_MONOFASICO", **kw):
    return cred(valor, tese=tese, natureza="RISCO", **kw)


def apurar(creditos, apuracoes, selic=SELIC):
    _aplicar_limites(creditos, apuracoes, selic, HOJE, [])
    liq, res = apurar_liquido(creditos, apuracoes, selic, HOJE, BASE), _resumo(creditos, BASE)
    assert liq["bruto"] == res["total_corrigido"] + res["total_saldo_credor"]
    assert liq["liquido"] == liq["bruto"] - liq["desconto"]
    assert liq["liquido"] == liq["restituivel"] + liq["saldo_credor"] - liq["a_pagar"]
    assert liq["desconto"] == sum(d["corrigido"] for d in liq["descontos"])
    for c in liq["por_competencia"]:
        assert c["liquido"] == c["bruto"] - c["desconto"] == c["restituivel"] + c["saldo_credor"] - c["a_pagar"]
        assert c["recolhido"] is None or c["restituivel"] <= c["recolhido"]
    for k in ("bruto", "desconto", "liquido"):
        assert liq[k] == sum(v[k] for v in liq["por_tributo"].values())
    return liq


def test_desconta_no_mes_com_a_mesma_selic():
    r = apurar([cred(100), risco(20), risco(5, "RISCO_CRED_ALIQ_ZERO"), risco(5, "RISCO_CRED_ICMS_BASE")],
               {("2024-03", "PIS"): 1000})
    assert (r["bruto"], r["desconto"], r["liquido"]) == (Dec("132.00"), Dec("39.60"), Dec("92.40"))
    assert {d["tese"]: (d["original"], d["corrigido"]) for d in r["descontos"]} == {
        "RISCO_CRED_MONOFASICO": (20, Dec("26.40")), "RISCO_CRED_ALIQ_ZERO": (5, Dec("6.60")),
        "RISCO_CRED_ICMS_BASE": (5, Dec("6.60"))}


def test_limite_do_recolhido_consome_primeiro_o_saldo():
    # recolheu 60: 60 restituíveis + 40 de saldo. Crédito errado de 50: some o saldo e 10 do restituível
    r = apurar([cred(100), risco(50)], {("2024-03", "PIS"): 60})
    assert (r["restituivel"], r["saldo_credor"], r["a_pagar"]) == (Dec("66.00"), 0, 0)
    assert r["liquido"] == Dec("66.00")
    assert r["por_competencia"] == [dict(
        periodo="2024-03", tributo="PIS", recolhido=60, bruto=100, desconto=50, liquido=50, restituivel=50,
        saldo_credor=0, a_pagar=0, restituivel_corrigido=Dec("66.00"))]


def test_credito_errado_maior_que_o_recuperavel_vira_valor_a_pagar():
    r = apurar([cred(10), risco(30), cred(100, trib="COFINS")],
               {("2024-03", "PIS"): 500, ("2024-03", "COFINS"): 500})
    assert r["a_pagar"] == Dec("26.40") and r["meses_a_pagar"] == ["2024-03"]
    assert r["por_tributo"]["PIS"]["liquido"] == Dec("-26.40")
    assert r["liquido"] == Dec("105.60")


def test_nao_comprovado_prescrito_e_outros_riscos_nao_descontam():
    r = apurar([cred(100), risco(20, conf="BAIXA"), risco(30, periodo="2020-01"),
                risco(40, "RISCO_LC224_NAO_RECOLHIDO")], {("2024-03", "PIS"): 1000})
    assert r["desconto"] == 0 and r["liquido"] == r["bruto"] == Dec("132.00")
    assert r["a_conferir"] == 20 and r["outros_riscos"] == 40


def test_sem_recolhido_e_sem_selic():
    r = apurar([cred(100), risco(30)], {}, selic={})
    assert r["liquido"] == 70
    r = apurar([cred(100), cred(50, "PISCOF_CREDITO_ENTRADA", "CREDITO_EXTEMPORANEO"), risco(30)], {})
    assert (r["restituivel"], r["saldo_credor"]) == (Dec("92.40"), 50)  # desconta do que leva Selic


COMPRA = dict(ind_oper="0", cfop="1102", cnpj_part="12345678000199", cst_pis="50", cst_cofins="50")


def test_devolucao_de_venda_nao_desconta_duas_vezes():
    leite = dict(cod_item="L1", ncm="04012010", descricao="LEITE UHT INTEGRAL 1L")
    dev = item(**leite, **dict(COMPRA, cfop="1202"), vl_bc_pis=40.0, vl_pis=0.66, vl_bc_cofins=40.0, vl_cofins=3.04)
    c = rodar([item(**leite), dev])
    assert {(x.tese, x.tributo): x.valor_recuperar for x in c} == {
        ("PISCOF_ALIQ_ZERO_SAIDA", "PIS"): Dec("0.99"), ("PISCOF_ALIQ_ZERO_SAIDA", "COFINS"): Dec("4.56")}
    # sem venda tributada para abater, o crédito da devolução continua sendo indevido
    assert {x.tributo: x.valor_recuperar for x in rodar([dev])} == {"PIS": Dec("0.66"), "COFINS": Dec("3.04")}


@pytest.mark.parametrize("decisao,confianca", [("CONFIRMADO", {"ALTA"}), ("DESCARTADO", set()), (None, {"BAIXA"})])
def test_revisao_da_venda_vale_para_o_credito_da_compra(decisao, confianca):
    compra = item(cod_item="V1", ncm="84811000", descricao="VALVULA REDUTORA 1/2", **COMPRA)
    rev = {("84811000", "PISCOF_MONO_SAIDA"): decisao} if decisao else {}
    df = to_frame([compra], COLS).with_row_index("rid")
    c = MotorPisCofins(BASE, EMP, df, to_frame([], COLS), rev, HOJE).executar()[0]
    assert {x.confianca for x in c if x.tese == "RISCO_CRED_MONOFASICO"} == confianca


def test_relatorio_de_analise_antiga_pede_nova_analise():
    from fastapi import HTTPException

    from app.main import _exigir_liquido
    db.init()
    with db.tx() as con:
        emp = con.execute("INSERT INTO empresas (cnpj, raiz_cnpj, nome) VALUES ('74111222000118', '74111222', 'LIQUIDO')").lastrowid
        ids = [con.execute("INSERT INTO analises (empresa_id, status, resumo_json) VALUES (?, 'CONCLUIDA', ?)",
                           (emp, json.dumps(r))).lastrowid for r in ({"total_corrigido": 1}, {"liquido": {}})]
    try:
        with pytest.raises(HTTPException) as erro:
            _exigir_liquido(ids[0])
        assert erro.value.status_code == 409
        _exigir_liquido(ids[1])
    finally:
        with db.tx() as con:
            con.execute("DELETE FROM analises WHERE empresa_id=?", (emp,))
            con.execute("DELETE FROM empresas WHERE id=?", (emp,))


def test_credito_tomado_pela_aliquota_do_fornecedor_presumido():
    """Lucro Real compra de Lucro Presumido: o crédito é de 1,65% e 7,6%, não de 0,65% e 3%."""
    compra = dict(COMPRA, vl_bc_pis=100.0, aliq_pis=0.65, vl_pis=0.65, vl_bc_cofins=100.0, aliq_cofins=3.0, vl_cofins=3.0)
    prod = {k: {"tipo_item": "00", "descricao": d} for k, d in (("B1", "BISCOITO RECHEADO 140G"), ("L1", "LEITE UHT INTEGRAL 1L"))}
    c = rodar([item(cod_item="B1", ncm="19053100", descricao="BISCOITO RECHEADO 140G", **compra),
               item(cod_item="L1", ncm="04012010", descricao="LEITE UHT INTEGRAL 1L", **compra)], produtos=prod)
    assert {(x.cod_item, x.tese, x.tributo): x.valor_recuperar for x in c} == {
        ("B1", "PISCOF_CREDITO_ENTRADA", "PIS"): Dec("1.00"), ("B1", "PISCOF_CREDITO_ENTRADA", "COFINS"): Dec("4.60"),
        ("L1", "RISCO_CRED_ALIQ_ZERO", "PIS"): Dec("0.65"), ("L1", "RISCO_CRED_ALIQ_ZERO", "COFINS"): Dec("3.00")}


def test_nota_do_mes_anterior_conta_na_competencia_do_arquivo(tmp_path):
    from app.engine.runner import _itens
    from app.importador import importar
    from tests import fixtures
    p = fixtures.efd_contribuicoes(tmp_path / "c.txt")
    p.write_text(p.read_text("latin-1").replace(fixtures.CNPJ, "74111222000118").replace("05032024", "28022024"), "latin-1")
    db.init()
    try:
        assert importar([p])[0]["status"] == "IMPORTADO"
        with db.tx() as con:
            emp = con.execute("SELECT id FROM empresas WHERE cnpj='74111222000118'").fetchone()["id"]
            df = _itens(con, emp, "EFD_CONTRIB", "AND i.ind_oper='0'")
        assert set(df["periodo"]) == {"2024-03"} and set(df["data"]) == {"2024-02-28"}
    finally:
        with db.tx() as con:
            r = con.execute("SELECT id FROM empresas WHERE cnpj='74111222000118'").fetchone()
        if r:
            from app.main import excluir_empresa
            excluir_empresa(r["id"])


def _resumo_c175(itens, grupos, cst_efd=None):
    from app.engine.runner import _pis_pelo_resumo
    df = to_frame([item(chave="K", origem="XML", **i) for i in itens], COLS)
    g = [dict(cfop="5102", vl_opr=o, vl_desc=0, cst_pis=c, vl_bc_pis=b, aliq_pis=1.65, vl_pis=round(b * .0165, 2) if c == "01" else 0,
              cst_cofins=c, vl_bc_cofins=b, aliq_cofins=7.6, vl_cofins=0) for c, o, b in grupos]
    d = _pis_pelo_resumo(df, {"K": json.dumps(g)}, cst_efd)
    return [(r["cst_pis"], r["vl_bc_pis"], r["vl_pis"], r["pis_c175"]) for r in d.iter_rows(named=True)]


def test_c175_manda_no_que_foi_pago():
    a = dict(cod_item="A", vl_item=100.0, vl_icms=17.0)                                     # CST 01 na nota
    b = dict(cod_item="B", vl_item=50.0, vl_icms=6.0, cst_pis="06", cst_cofins="06", vl_pis=0.0)
    # EFD já tirou o ICMS da base: não existe ICMS na base para recuperar, mesmo com a nota destacando sobre 100
    assert _resumo_c175([a, b], [("01", 100, 83), ("06", 50, 44)]) == [("01", 83, 1.37, "OK"), ("06", 0, 0, "")]
    # nota com CST 06, EFD tributou tudo: os dois foram pagos
    assert _resumo_c175([a, b], [("01", 150, 127)]) == [("01", 83, 1.37, "OK"), ("01", 44, .73, "OK")]
    # nota com CST 01, EFD não tributou: nada foi pago
    assert _resumo_c175([a], [("06", 100, 83)]) == [("06", 0, 0, "")]
    # o produto certo sai pelo CST do mesmo código na EFD do mês
    efd = {("2024-03", "A"): {False}, ("2024-03", "B"): {True}}
    assert _resumo_c175([a, b], [("01", 50, 44), ("06", 100, 83)], efd) == [("06", 0, 0, ""), ("01", 44, .73, "OK")]
    # não fecha: cabe no tributado = parcial; não cabe = a conferir
    assert _resumo_c175([a], [("01", 120, 103), ("06", 5, 5)])[0][3] == "PARCIAL"
    assert _resumo_c175([a], [("01", 60, 43), ("06", 40, 40)])[0][3] == "DUVIDA"
