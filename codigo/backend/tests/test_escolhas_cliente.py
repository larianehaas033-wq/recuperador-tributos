"""Escolha do código certo na tela, gravação por cliente e planilha de correção para o cliente."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app import config, db  # noqa: E402
from app.engine.consulta_lote import planilha_cliente, processar, salvar_escolhas  # noqa: E402

db.init()


def _xml(pasta, n, itens, cnpj="11222333000181"):
    det = ""
    for i, (cprod, desc, ncm, v, cclass) in enumerate(itens, 1):
        det += (f'<det nItem="{i}"><prod><cProd>{cprod}</cProd><xProd>{desc}</xProd><NCM>{ncm}</NCM>'
                f"<CFOP>5102</CFOP><vProd>{v}</vProd></prod><imposto><IBSCBS><CST>{cclass[:3]}</CST><cClassTrib>"
                f"{cclass}</cClassTrib><gIBSCBS><vBC>{v}</vBC><gIBSUF><vIBSUF>0.00</vIBSUF></gIBSUF><gIBSMun>"
                f"<vIBSMun>0.00</vIBSMun></gIBSMun><gCBS><vCBS>0.00</vCBS></gCBS></gIBSCBS></IBSCBS></imposto></det>")
    (pasta / f"{n}.xml").write_text(
        f'<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe{n}"><ide><mod>65</mod><nNF>{n}</nNF>'
        f"<dhEmi>2026-12-10T10:00:00-03:00</dhEmi><tpNF>1</tpNF></ide><emit><CNPJ>{cnpj}</CNPJ><xNome>MERCADO TESTE"
        f"</xNome></emit>{det}</infNFe></NFe></nfeProc>", encoding="utf-8")


@pytest.fixture()
def pasta():
    with db.tx() as con:
        con.execute("DELETE FROM correcoes_produtos")
    p = Path(tempfile.mkdtemp())
    _xml(p, 1, [("2501", "PICOLE ACAI COM LEITINHO 60G", "08119000", "5.00", "200014"),
                ("2824", "BATATA PRINGLES ORIGINAL 109G", "19059090", "15.00", "200003"),
                ("10", "NOTEBOOK X", "84713012", "1000.00", "000001")])
    return p


def test_avisa_ncm_que_nao_combina(pasta):
    r = processar([pasta])
    lin = {x["codigo"]: x for x in r["linhas"]}
    assert "picole" in lin["2501"]["alerta_ncm"].lower()
    assert lin["2501"]["cclasstrib"] == "000001"     # fruta congelada com leite/açúcar: fora do Anexo XV
    assert "2005.20" in lin["2824"]["alerta_ncm"]
    assert lin["10"]["alerta_ncm"] == "" and lin["10"]["situacao"] == "Certo"
    assert any(o["cclasstrib"] == "000001" for o in lin["2824"]["opcoes"])


def test_escolhe_grava_gera_planilha_e_reaproveita(pasta):
    r = processar([pasta])
    lin = {x["codigo"]: x for x in r["linhas"]}
    # NCM corrigido: picolé vai para 2105.00.10 (sorvetes); Pringles fica no 1905 mas sem o código do pão francês
    novo = salvar_escolhas(r["lote"], [{"idx": lin["2501"]["idx"], "ncm": "21050010"},
                                       {"idx": lin["2824"]["idx"], "cclasstrib": "000001"}], "Lariane")
    assert {x["cclasstrib"] for x in novo} == {"000001"} and all(x["confirmado"] for x in novo)
    with pytest.raises(ValueError):   # código que não vale para o NCM
        salvar_escolhas(r["lote"], [{"idx": lin["10"]["idx"], "cclasstrib": "200003"}], "Lariane")
    pl = planilha_cliente(r["lote"])
    assert pl["produtos"] == 2 and (config.DATA_DIR / "relatorios" / pl["arquivo"]).exists()
    assert "2 produtos para corrigir" in pl["mensagem"] and "NCM errado" in pl["mensagem"]
    import openpyxl
    ws = openpyxl.load_workbook(config.DATA_DIR / "relatorios" / pl["arquivo"])["Correções"]
    linhas = {row[0]: row for row in ws.iter_rows(min_row=6, values_only=True)}
    assert linhas["2501"][3] == "0811.90.00" and linhas["2501"][4] == "2105.00.10" and linhas["2501"][6] == "000001"
    assert linhas["2824"][5] == "200003" and linhas["2824"][6] == "000001"
    # próxima importação do mesmo cliente: já vem confirmado e com o NCM certo
    r2 = processar([pasta])
    lin2 = {x["codigo"]: x for x in r2["linhas"]}
    assert lin2["2501"]["situacao"] == "Certo" and lin2["2501"]["confirmado"] and lin2["2501"]["ncm"] == "21050010"
    assert lin2["2824"]["cclasstrib"] == "000001" and "Lariane" in lin2["2824"]["conferir"]


def test_correcao_vale_so_para_o_cliente(pasta):
    r = processar([pasta])
    lin = {x["codigo"]: x for x in r["linhas"]}
    salvar_escolhas(r["lote"], [{"idx": lin["2824"]["idx"], "cclasstrib": "000001"}], "Lariane")
    outro = Path(tempfile.mkdtemp())
    _xml(outro, 2, [("9", "BATATA PRINGLES ORIGINAL 109G", "19059090", "15.00", "200003")], cnpj="99888777000166")
    r2 = processar([outro])
    assert not r2["linhas"][0]["confirmado"]


def test_enviado_nao_volta_a_menos_que_nota_nova_saia_errada(pasta):
    r = processar([pasta])
    lin = {x["codigo"]: x for x in r["linhas"]}
    salvar_escolhas(r["lote"], [{"idx": lin["2824"]["idx"], "cclasstrib": "000001"}], "Lariane")
    pl = planilha_cliente(r["lote"])
    assert pl["produtos"] >= 1
    with pytest.raises(ValueError, match="já foram enviados"):     # mesma consulta: nada novo
        planilha_cliente(r["lote"])
    # importação de novo com as mesmas notas (emitidas antes do envio): não volta
    r2 = processar([pasta])
    lin2 = {x["codigo"]: x for x in r2["linhas"]}
    assert lin2["2824"]["enviado_em"]
    with pytest.raises(ValueError, match="já foram enviados"):
        planilha_cliente(r2["lote"])
    # nota nova, emitida depois do envio, ainda com o código antigo: volta, com observação
    nova = Path(tempfile.mkdtemp())
    _xml(nova, 3, [("2824", "BATATA PRINGLES ORIGINAL 109G", "19059090", "15.00", "200003")])
    x = (nova / "3.xml").read_text(encoding="utf-8").replace("2026-12-10T", "2099-01-05T")
    (nova / "3.xml").write_text(x, encoding="utf-8")
    r3 = processar([nova])
    pl3 = planilha_cliente(r3["lote"])
    assert pl3["produtos"] == 1 and pl3["reenviados"] == 1 and "já tinham sido enviados" in pl3["mensagem"]
    # cliente corrigiu: nota nova com o código certo não entra
    ok = Path(tempfile.mkdtemp())
    _xml(ok, 4, [("2824", "BATATA PRINGLES ORIGINAL 109G", "19059090", "15.00", "000001")])
    r4 = processar([ok])
    with pytest.raises(ValueError):
        planilha_cliente(r4["lote"])
