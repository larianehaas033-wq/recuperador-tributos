"""Conferência dos totais do mês (EFD ICMS/IPI x SEFAZ): a composição da diferença fecha exatamente; depois de
corrigir o SPED pelo SEFAZ, as saídas batem e o ICMS a recolher é o esperado. Dados fictícios."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.engine import conferencia  # noqa: E402
from app.importador import importar  # noqa: E402
from tests import test_ajuste_sped as T  # noqa: E402

CAMPOS = ("vl", "bc", "icms", "st")


def _conf():
    with db.tx() as con:
        return conferencia.conferir(con, T.EID, "2024-11")


def _fecha(c):
    for op in ("saidas", "entradas"):
        for l, g in zip([x for x in c[op]["linhas"] if x["sefaz"]], c[op]["composicao"]):
            for k in CAMPOS:
                total = l["sefaz"][k] + sum(it["total"][k] for it in g["itens"])
                assert abs(total - l["sped"][k]) < 0.011, (op, k, total, l["sped"][k])


def test_composicao_fecha_e_saidas_batem_depois_da_correcao():
    _fecha(_conf())
    importar([T.RES["sped"]])          # SPED corrigido pelo SEFAZ (ou já importado pelo teste do ajuste)
    c = _conf()
    _fecha(c)
    sai = c["saidas"]["linhas"][0]
    assert sai["bate"] and sai["sped"]["icms"] == 17
    ent = c["entradas"]["composicao"][0]["itens"]
    nao = next(i for i in ent if i["codigo"] == "nao_lancada")
    assert [n["numero"] for n in nao["notas"]] == ["804"] and "fim do mês" in nao["notas"][0]["detalhe"]
    a = c["apuracao"]
    assert a["credito_acima_destacado"] == 0 and a["diferenca_recolher"] == 0


def test_sem_sped_do_mes():
    with db.tx() as con:
        c = conferencia.conferir(con, T.EID, "2023-01")
    assert c["saidas"] is None and "Importe" in c["avisos"][0]


def test_api_conferencia():
    from fastapi.testclient import TestClient
    from app.main import app
    r = TestClient(app, client=("127.0.0.1", 50000)).get(f"/api/empresas/{T.EID}/conferencia?periodo=2024-11")
    assert r.status_code == 200 and r.json()["apuracao"]["sped"]["recolher"] is not None


def test_fontes_mostram_cliente_mes_e_cnpj():
    with db.tx() as con:
        f = conferencia.fontes(con, T.EID, "2024-11")
    assert f["sped"] and f["sped"][0]["cnpj"] == T.EMP and f["sefaz"]
    assert all(g["mesmo_cnpj"] for g in f["sefaz"]) and any("mesmo CNPJ" in c["texto"] for c in f["checks"])


def test_nota_de_outro_estabelecimento_fica_fora():
    from app.engine import cruzamento as cz
    sped = [dict(cnpj_estab="74000000000101")]
    xml = [dict(cnpj_estab="74000000000101"), dict(cnpj_estab="74000000000282"), dict(cnpj_estab=None)]
    dentro, fora = cz.mesmo_estabelecimento(sped, xml)
    assert len(dentro) == 2 and [x["cnpj_estab"] for x in fora] == ["74000000000282"]
