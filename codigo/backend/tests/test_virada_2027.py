"""Virada de 2027: PIS/COFINS valem até 28/02/2027 e a CBS começa em 01/03/2027 (acordo no STF, ADIs 8.053 e 8.071)."""
import os
import sys
import tempfile
from datetime import date
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402

from app import db  # noqa: E402
from app.engine.precificacao import DATA_REF  # noqa: E402
from app.engine.runner import executar_analise  # noqa: E402
from app.importador import importar  # noqa: E402
from app.rules.loader import carregar  # noqa: E402
from tests import fixtures  # noqa: E402


@pytest.mark.parametrize("mes,cnpj,vale", [("01", "74111222000118", True), ("02", "74111223000162", True),
                                           ("03", "74111224000107", False)])
def test_credito_de_pis_cofins_vale_ate_fevereiro_de_2027(tmp_path, mes, cnpj, vale):
    db.init()
    original = fixtures.efd_contribuicoes(tmp_path / "base.txt").read_text(encoding="latin-1")
    fim = "28" if mes == "02" else "31"
    texto = original.replace("31032024", f"{fim}{mes}2027").replace("032024", f"{mes}2027").replace(fixtures.CNPJ, cnpj)
    arq = tmp_path / f"contrib_{mes}.txt"
    arq.write_text(texto, encoding="latin-1")
    assert importar([arq])[0]["status"] == "IMPORTADO"
    with db.tx() as con:
        emp = con.execute("SELECT id FROM empresas WHERE cnpj LIKE ?", (cnpj[:8] + "%",)).fetchone()["id"]
    aid = executar_analise(emp, hoje=date(2027, 4, 10))
    with db.tx() as con:
        cs = db.rows(con, "SELECT * FROM creditos_identificados WHERE analise_id=? AND tributo IN ('PIS','COFINS')", (aid,))
    if vale:
        mono = [c for c in cs if c["tese"] == "PISCOF_MONO_SAIDA"]
        assert mono and not any("extintos" in (c["observacao"] or "") for c in cs)
        assert any(not c["excluido"] for c in mono)
    else:
        assert cs and all(c["excluido"] for c in cs)


def test_regras_de_pis_cofins_terminam_em_28_02_2027():
    assert {r.vigencia_fim for r in carregar().regras} == {"2027-02-28"}
    assert DATA_REF == "2027-03-01"
