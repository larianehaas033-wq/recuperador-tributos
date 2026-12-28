"""Vendas por ECF (cupom fiscal com Redução Z) na EFD-Contribuições: C400/C405/C481/C485 e o consolidado
C490/C491/C495 entram na análise de PIS/COFINS como as notas. Dados fictícios."""
import os
import sqlite3
import sys
import tempfile
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.config import DB_PATH  # noqa: E402
from app.engine.runner import executar_analise  # noqa: E402
from app.importador import importar  # noqa: E402
from app.parsers.efd import parse_efd  # noqa: E402
from tests.fixtures import _l  # noqa: E402

CNPJ = "74111222000118"


def arquivo(path, consolidado=False):
    L = [
        _l("0000", "006", "0", "", "", "01012023", "31012023", "MERCADO TESTE LTDA", CNPJ, "SC", "4202008", "", "00", "9"),
        _l("0001", "0"), _l("0110", "1", "2", "1", ""),
        _l("0140", "", "MERCADO TESTE LTDA", CNPJ, "SC", "", "4202008", "", ""),
        _l("0200", "A1", "ARROZ TESTE 1KG", "", "", "UN", "00", "10063021", "", "", "", ""),
        _l("0200", "R1", "REFRIGERANTE TESTE 2L", "", "", "UN", "00", "22021000", "", "", "", ""),
        _l("0200", "B1", "BISCOITO TESTE", "", "", "UN", "00", "19053100", "", "", "", ""),
        _l("C001", "0"), _l("C010", CNPJ, "2"),
    ]
    if consolidado:
        L += [_l("C490", "01012023", "31012023", "2D"),
              _l("C491", "A1", "01", "5102", "100,00", "100,00", "1,65", "", "", "1,65", ""),
              _l("C491", "B1", "01", "5102", "50,00", "50,00", "1,65", "", "", "0,83", ""),
              _l("C495", "A1", "01", "5102", "100,00", "100,00", "7,6", "", "", "7,60", ""),
              _l("C495", "B1", "01", "5102", "50,00", "50,00", "7,6", "", "", "3,80", "")]
    else:
        L += [_l("C400", "2D", "2D", "BE0000000000000001", "1"),
              _l("C405", "02012023", "1", "100", "500", "1000,00", "150,00"),
              _l("C481", "01", "100,00", "100,00", "1,65", "", "", "1,65", "A1", ""),   # arroz: alíquota zero
              _l("C481", "04", "30,00", "0", "0", "", "", "0", "R1", ""),             # refrigerante: já certo
              _l("C481", "01", "20,00", "20,00", "1,65", "", "", "0,33", "B1", ""),   # biscoito: tributado certo
              _l("C485", "01", "100,00", "100,00", "7,6", "", "", "7,60", "A1", ""),
              _l("C485", "04", "30,00", "0", "0", "", "", "0", "R1", ""),
              _l("C485", "01", "20,00", "20,00", "7,6", "", "", "1,52", "B1", "")]
    L += [_l("C990", "1"), _l("M001", "0"),
          _l("M200", "1,98", "0,00", "0,00", "1,98", "0,00", "0,00", "1,98", "0,00", "0,00", "0,00", "0,00", "1,98"),
          _l("M600", "9,12", "0,00", "0,00", "9,12", "0,00", "0,00", "9,12", "0,00", "0,00", "0,00", "0,00", "9,12"),
          _l("M990", "3"), _l("9999", "30")]
    path.write_text("\n".join(L) + "\n", encoding="latin-1")
    return path


def test_parser_le_o_ecf_por_produto():
    r = parse_efd(arquivo(TMP / "a.txt"), "EFD_CONTRIB")
    it = [i for i in r.itens if i["origem"] == "C481"]
    assert len(it) == 3 and it[0]["data"] == "2023-01-02" and it[0]["ncm"] == "10063021"
    assert it[0]["cfop"] == "5102" and it[0]["cst_pis"] == "01" and it[0]["vl_pis"] == 1.65
    assert it[0]["num_doc"] == "ECF 1 CRZ 100"
    cof = [i for i in r.itens if i["origem"] == "C485"]
    assert cof[0]["vl_cofins"] == 7.60 and not cof[0]["cst_pis"]
    r = parse_efd(arquivo(TMP / "b.txt", consolidado=True), "EFD_CONTRIB")
    c = [i for i in r.itens if i["origem"] in ("C491", "C495")]
    assert len(c) == 4 and c[0]["num_doc"].startswith("ECF consolidado")


def test_analise_recupera_o_tributado_indevido_no_ecf():
    db.init()
    res = importar([arquivo(TMP / "c.txt")])
    assert all(x["status"] == "IMPORTADO" for x in res), res
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    emp = con.execute("SELECT id FROM empresas WHERE cnpj=?", (CNPJ,)).fetchone()["id"]
    aid = executar_analise(emp, hoje=date(2026, 12, 28))
    rows = [dict(r) for r in con.execute("SELECT * FROM creditos_identificados WHERE analise_id=? AND tese LIKE "
                                         "'PISCOF_%_SAIDA'", (aid,))]
    con.close()
    with db.tx() as c2:                                   # não deixa a empresa de teste para os outros testes
        c2.execute("DELETE FROM empresas WHERE id=?", (emp,))
    assert {(r["cod_item"], r["tributo"], r["valor_pago"]) for r in rows} == {("A1", "PIS", 1.65), ("A1", "COFINS", 7.6)}
    assert rows[0]["num_doc"] == "ECF 1 CRZ 100"
