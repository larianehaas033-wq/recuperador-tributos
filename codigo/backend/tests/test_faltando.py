"""Aviso do que falta importar (meses no meio do período, itens das NFC-e, EFD-Contribuições). Dados fictícios."""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.config import DB_PATH  # noqa: E402
from app.engine.faltando import faltando  # noqa: E402


def test_avisa_buraco_itens_de_nfce_e_efd_faltando():
    db.init()
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    con.execute("INSERT INTO empresas (cnpj, raiz_cnpj, nome, uf) VALUES ('55444333000122','55444333','TESTE FALTA','SC')")
    e = con.execute("SELECT id FROM empresas WHERE cnpj='55444333000122'").fetchone()["id"]
    arq = {}
    for tipo, mes in [("EFD_CONTRIB", "2024-01"), ("EFD_CONTRIB", "2024-02"), ("EFD_CONTRIB", "2024-04"),
                      ("XML_NFE", "2024-05")]:
        cur = con.execute("INSERT INTO arquivos_sped (empresa_id, tipo, nome, periodo_ini, hash) VALUES (?,?,?,?,?)",
                          (e, tipo, f"{tipo}{mes}", f"{mes}-01" if tipo != "XML_NFE" else None, f"h{tipo}{mes}"))
        arq[(tipo, mes)] = cur.lastrowid
    # NFC-e só no resumo em 01 e 02; em 02 vieram os itens (planilha); em 05 notas sem EFD-Contribuições
    for mes in ("2024-01", "2024-02"):
        con.execute("INSERT INTO notas_fiscais (empresa_id, arquivo_id, origem, modelo, periodo) VALUES (?,?,?,?,?)",
                    (e, arq[("EFD_CONTRIB", mes)], "SPED_CONTRIB", "65", mes))
    for mes in ("2024-02", "2024-05"):
        con.execute("INSERT INTO notas_fiscais (empresa_id, arquivo_id, origem, modelo, periodo) VALUES (?,?,?,?,?)",
                    (e, arq[("XML_NFE", "2024-05")], "XML", "65", mes))
    con.commit()
    f = {x["tipo"]: x for x in faltando(con, e)}
    assert f["EFD_CONTRIB"]["meses"] == ["2024-03"]
    assert f["NFCE_ITENS"]["meses"] == ["2024-01"]
    assert f["SEM_EFD_CONTRIB"]["meses"] == ["2024-05"]
    assert f["NFCE"]["meses"] == ["2024-03", "2024-04"]
    assert "03/2024" in f["EFD_CONTRIB"]["mensagem"]
    con.execute("DELETE FROM empresas WHERE id=?", (e,))
    con.commit()
    con.close()
