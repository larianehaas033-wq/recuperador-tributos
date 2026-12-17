"""Precificação 2027 por regime: custo da nota de entrada ou digitado, margens por grupo e impostos a pagar."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app import db  # noqa: E402
from app.engine import precificacao as p  # noqa: E402

db.init()


def _cli(regime, **kw):
    base = {"nome": f"Mercado {regime}", "regime": regime, "aliq_das": 8, "icms_interno": 17, "irpj_csll": 2.28,
            "cartao": 3, "margem_padrao": 30,
            "grupos": [{"nome": "Bebidas", "ncm_prefixos": "22", "margem": 25},
                       {"nome": "Cerveja", "ncm_prefixos": "2203", "margem": 20}]}
    base.update(kw)
    return p.salvar_cliente(base)


def test_grupo_pelo_prefixo_mais_longo():
    c = _cli("SIMPLES")
    assert p.grupo_do(c, "22030000")["nome"] == "Cerveja"
    assert p.grupo_do(c, "22021000")["nome"] == "Bebidas"
    assert p.grupo_do(c, "84713012")["nome"] == "Padrão"


def test_simples_imposto_no_das_sem_ibs_cbs_por_fora():
    c = _cli("SIMPLES")
    r = p.calcular(c, {"descricao": "NOTEBOOK", "ncm": "84713012", "custo_unit": 10})
    assert r["preco_sugerido"] == round(10 / (1 - 0.41), 2)          # DAS 8 + cartão 3 + margem 30
    assert r["cbs"] == 0 and r["preco_final"] == r["preco_sugerido"]
    assert r["impostos"] == {"DAS": round(r["preco_sugerido"] * 0.08, 2)}


def test_simples_com_st_tira_icms_do_das_e_cbs_da_compra_vira_custo():
    c = _cli("SIMPLES", parte_icms_das=33.5)
    r = p.calcular(c, {"descricao": "CERVEJA", "ncm": "22030000", "custo_unit": 3, "icms_st": 0.6, "st": True,
                       "cbs_compra": 0.31, "ibs_compra": 0.01})
    assert r["custo_liquido"] == 3.92 and r["percentuais"]["DAS"] == 5.32


def test_presumido_icms_por_dentro_cbs_por_fora_com_credito():
    c = _cli("PRESUMIDO")
    r = p.calcular(c, {"descricao": "NOTEBOOK", "ncm": "84713012", "custo_unit": 10, "credito_icms": 1.7,
                       "cbs_compra": 1.04, "ibs_compra": 0.01})
    preco = 8.30 / (1 - (17 + 2.28 + 3 + 30) / 100)
    assert abs(r["preco_sugerido"] - preco) < 0.01
    cbs = (preco - preco * 0.17) * 0.104
    assert abs(r["cbs"] - cbs) < 0.01 and abs(r["preco_final"] - (preco + cbs + (preco * 0.83) * 0.001)) < 0.02
    assert abs(r["impostos"]["CBS"] - (cbs - 1.04)) < 0.01


def test_reducao_do_cclasstrib_no_ibs_cbs():
    c = _cli("REAL")
    r = p.calcular(c, {"descricao": "ARROZ TIPO 1", "ncm": "10063021", "custo_unit": 20})
    assert r["cclasstrib"] == "200003" and r["cbs"] == 0 and r["ibs"] == 0
    assert "IRPJ/CSLL" in r["impostos"]                                 # Real: estimativa sobre o lucro


def test_soma_acima_de_100_avisa():
    c = _cli("PRESUMIDO")
    with pytest.raises(ValueError):
        p.calcular(c, {"descricao": "X", "ncm": "84713012", "custo_unit": 10}, margem_override=90)


def test_xml_de_entrada_e_cliente_pelo_cnpj():
    pasta = Path(tempfile.mkdtemp())
    (pasta / "c.xml").write_text(
        '<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe1"><ide><nNF>55</nNF>'
        "<dhEmi>2027-01-10T10:00:00-03:00</dhEmi></ide><emit><CNPJ>1</CNPJ><xNome>DISTRIBUIDORA</xNome></emit>"
        "<dest><CNPJ>55666777000188</CNPJ><xNome>MERCADO DO ZE</xNome></dest>"
        '<det nItem="1"><prod><cProd>9</cProd><xProd>NOTEBOOK X</xProd><NCM>84713012</NCM><uCom>UN</uCom>'
        "<qCom>2</qCom><vProd>20.00</vProd><vFrete>2.00</vFrete></prod><imposto><ICMS><ICMS00><CST>00</CST>"
        "<vICMS>3.40</vICMS></ICMS00></ICMS><IBSCBS><gIBSCBS><gCBS><vCBS>2.08</vCBS></gCBS></gIBSCBS></IBSCBS>"
        "</imposto></det></infNFe></NFe></nfeProc>", encoding="utf-8")
    r = p.precificar_entradas([pasta])
    assert r["precisa_cliente"] and r["cnpj"] == "55666777000188"
    c = _cli("PRESUMIDO", cnpj="55.666.777/0001-88", nome="Mercado do Zé")
    r = p.precificar_entradas([pasta])
    l = r["linhas"][0]
    assert r["cliente"]["id"] == c["id"] and l["custo"] == 10 and l["acrescimos"] == 1
    assert l["creditos"] == round(1.70 + 1.04, 2)
    assert r["resumo"]["produtos"] == 1 and r["arquivo"].startswith("Precificacao_")


def test_cesta_basica_destacada_e_icms_7_em_sc():
    c = _cli("PRESUMIDO", uf="SC")
    arroz = p.calcular(c, {"descricao": "ARROZ TIPO 1 5KG", "ncm": "10063021", "custo_unit": 20})
    assert arroz["cesta_nacional"] and arroz["cesta_sc"] and arroz["percentuais"]["ICMS"] == 7.0
    assert arroz["cbs"] == 0
    note = p.calcular(c, {"descricao": "NOTEBOOK", "ncm": "84713012", "custo_unit": 20})
    assert not note["cesta_nacional"] and not note["cesta_sc"] and note["percentuais"]["ICMS"] == 17.0
    pr = p.calcular(c, {"descricao": "BATATA PRINGLES", "ncm": "19059090", "custo_unit": 10})
    assert not pr["cesta_nacional"] and not pr["cesta_sc"] and pr["aviso"]
    sem = _cli("PRESUMIDO", uf="SC", cesta_sc=0, nome="Sem cesta")
    assert p.calcular(sem, {"descricao": "ARROZ TIPO 1", "ncm": "10063021", "custo_unit": 20})["percentuais"]["ICMS"] == 17.0
