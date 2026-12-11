"""Conferência do ajuste da LC 224/2025 na EFD-Contribuições (M220/M225 e M620/M625, código 11 da Tabela 4.3.8).

Caso real de farmácia (11/2026, dados trocados por fictícios): ajuste pago sobre fórmulas infantis (1901.10.10, Cesta Básica Nacional,
Anexo I da LC 214/2025, fora da redução pelo art. 4º, § 8º, III, da LC 224/2025) e não pago sobre sabonete em barra e
creme dental (Lei 10.925, art. 1º, alcançados). Linhas no leiaute do Guia Prático:
  |M220|IND_AJ|VL_AJ|COD_AJ|NUM_DOC|DESCR_AJ|DT_REF|
  |M225|DET_VALOR_AJ|CST_PIS|DET_BC_CRED|DET_ALIQ|DT_OPER_AJ|DESC_AJ|COD_CTA|INFO_COMPL|"""
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine.comum import to_frame  # noqa: E402
from app.engine.lc224 import MotorLC224  # noqa: E402
from app.engine.runner import ITEM_SELECT  # noqa: E402
from app.parsers.efd import parse_efd  # noqa: E402
from app.rules.loader import carregar  # noqa: E402

BASE = carregar()
COLS = ITEM_SELECT + ["modelo"]
K1 = "42261174111222000133650010000000011000000010"   # só fórmula infantil
K2 = "42261174111222000133650010000000021000000020"   # fórmula infantil + sabonete
K3 = "42261174111222000133650010000000031000000030"   # creme dental sem ajuste


def test_parser_le_m220_m225_m620_m625_no_leiaute_oficial():
    p = TMP / "contrib.txt"
    p.write_text("\n".join([
        "|0000|006|0|||01112026|30112026|FARMACIA TESTE LTDA|74111222000133|SC|4208500||00|9|",
        "|M200|0,00|0,00|0,00|0,00|0,00|0,00|0,00|74,00|0,00|0,00|74,00|74,00|",
        "|M210|51|10000,00|10000,00|0,00|0,00|10000,00|0,6500|||65,00|9,00|0,00|0,00|0,00|74,00|",
        "|M220|1|9,00|11||Redução linear de benefícios fiscais - LC 224/2025|30112026|",
        f"|M225|0,05|06|79,68|0,065|01112026|Chave de acesso: {K1}|179||",
        "|M230|12345678000199|100,00|0,00|0,00|0,00|0,00|",
        "|M225|9,99|06|1,00|0,065|01112026|registro solto, sem M220 antes|179||",
        "|M620|1|43,09|11||Redução linear de benefícios fiscais - LC 224/2025|30112026|",
        f"|M625|0,24|06|79,68|0,300|01112026||179|{K1}|",
    ]) + "\n", encoding="latin-1")
    r = parse_efd(p, "EFD_CONTRIB")
    aj = r.ajustes
    assert [(a["tributo"], a["nivel"]) for a in aj] == [("PIS", "AJUSTE"), ("PIS", "DETALHE"),
                                                        ("COFINS", "AJUSTE"), ("COFINS", "DETALHE")]
    assert aj[0]["ind_aj"] == "1" and aj[0]["cod_aj"] == "11" and aj[0]["valor"] == 9.0
    assert aj[0]["data"] == "2026-11-30" and aj[0]["periodo"] == "2026-11"
    assert aj[1]["valor"] == 0.05 and aj[1]["cst"] == "06" and aj[1]["vl_bc"] == 79.68 and aj[1]["aliq"] == 0.065
    assert aj[1]["chave"] == K1 and aj[1]["data"] == "2026-11-01"
    assert aj[3]["chave"] == K1  # chave no INFO_COMPL


def _item(chave, ncm, desc, vl, icms=0.0, data="2026-11-01"):
    d = {c: None for c in COLS}
    d.update(dict(origem="XML", periodo=data[:7], data=data, chave=chave, ind_oper="1", cfop="5102", ncm=ncm,
                  descricao=desc, cod_item=desc[:6], qtd=1.0, vl_item=vl, vl_desc=0.0, vl_icms=icms,
                  cst_pis="06", cst_cofins="06", vl_pis=0.0, vl_cofins=0.0))
    return [d[c] for c in COLS]


def _det(trib, chave, bc, aliq, valor):
    return dict(periodo="2026-11", tributo=trib, nivel="DETALHE", ind_aj="1", cod_aj="11", valor=valor, cst="06",
                vl_bc=bc, aliq=aliq, data="2026-11-01", chave=chave)


def _rodar(itens, ajustes, regime="LUCRO_PRESUMIDO"):
    df = to_frame(itens, COLS).with_row_index("rid")
    emp = {"regime": regime, "regimes": {"2026-11": regime}}
    return MotorLC224(BASE, emp, ajustes, df, {"2026-11"}).executar()


ITENS = [_item(K1, "19011010", "APTAMIL PROFUTURA1 DANONE 800G", 96.00, icms=16.32),
         _item(K2, "19011010", "LEITE APTAMIL 2 800G", 59.94),
         _item(K2, "34011190", "SABONETE SOAPEX 80G", 10.00),
         _item(K3, "33061000", "CREME DENTAL COLGATE 90G", 200.00)]
AJUSTES = [dict(periodo="2026-11", tributo="PIS", nivel="AJUSTE", ind_aj="1", cod_aj="11", valor=0.10),
           _det("PIS", K1, 79.68, 0.065, 0.05), _det("PIS", K2, 69.94, 0.065, 0.05),
           dict(periodo="2026-11", tributo="COFINS", nivel="AJUSTE", ind_aj="1", cod_aj="11", valor=0.45),
           _det("COFINS", K1, 79.68, 0.3, 0.24), _det("COFINS", K2, 69.94, 0.3, 0.21)]


def test_ajuste_sobre_formula_infantil_e_restituivel():
    cred, _ = _rodar(ITENS, AJUSTES)
    rest = {(c.chave, c.tributo): c for c in cred if c.tese == "PISCOF_LC224_PAGO_A_MAIS"}
    assert rest[(K1, "PIS")].valor_recuperar == Decimal("0.05")      # nota só com fórmula: o ajuste inteiro
    assert rest[(K1, "COFINS")].valor_recuperar == Decimal("0.24")
    assert rest[(K1, "PIS")].confianca == "ALTA" and "§ 8º, III" in rest[(K1, "PIS")].observacao
    # nota mista: base declarada 69,94; sabonete (alcançado) 10,00 → restituível o proporcional a 59,94
    assert rest[(K2, "COFINS")].valor_recuperar == Decimal("0.18")
    assert all(c.natureza == "RESTITUICAO" for c in rest.values())


def test_produto_alcancado_sem_ajuste_vira_risco():
    cred, _ = _rodar(ITENS, AJUSTES)
    risco = {(c.chave, c.tributo): c for c in cred if c.tese == "RISCO_LC224_NAO_RECOLHIDO"}
    assert set(risco) == {(K3, "PIS"), (K3, "COFINS")}                # sabonete da K2 já está no ajuste
    assert risco[(K3, "PIS")].valor_recuperar == Decimal("0.13")      # 200 x 0,065%
    assert risco[(K3, "COFINS")].valor_recuperar == Decimal("0.60")   # 200 x 0,30%
    assert risco[(K3, "PIS")].natureza == "RISCO" and risco[(K3, "PIS")].confianca == "ALTA"


def test_risco_usa_base_sem_icms_quando_a_empresa_exclui_o_icms():
    itens = [_item(K3, "33061000", "CREME DENTAL COLGATE 90G", 100.00, icms=17.00)]
    aj = [dict(periodo="2026-11", tributo="PIS", nivel="AJUSTE", ind_aj="1", cod_aj="11", valor=0.05),
          _det("PIS", K3, 83.00, 0.065, 0.05)]
    cred, _ = _rodar(itens, aj)
    assert not [c for c in cred if c.tributo == "PIS"]


def test_simples_nacional_e_antes_de_abril_2026_nao_sao_conferidos():
    assert _rodar(ITENS, AJUSTES, regime="SIMPLES_NACIONAL")[0] == []
    antigo = [_item(K3, "33061000", "CREME DENTAL COLGATE 90G", 200.00, data="2026-03-20")]
    df = to_frame(antigo, COLS).with_row_index("rid")
    emp = {"regime": "LUCRO_PRESUMIDO", "regimes": {"2026-03": "LUCRO_PRESUMIDO"}}
    assert MotorLC224(BASE, emp, [], df, {"2026-03"}).executar()[0] == []


def test_ajuste_sem_detalhe_por_nota_so_avisa():
    aj = [dict(periodo="2026-11", tributo="PIS", nivel="AJUSTE", ind_aj="1", cod_aj="11", valor=0.10)]
    cred, avisos = _rodar(ITENS, aj)
    assert not [c for c in cred if c.tributo == "PIS"]
    assert any("não está detalhado por nota" in a for a in avisos)
