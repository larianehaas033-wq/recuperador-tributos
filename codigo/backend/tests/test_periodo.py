"""Análise por período escolhido: o que tem, o que falta e o que fica de fora, mês a mês. Dados fictícios."""
import json
import os
import sqlite3
import sys
import tempfile
import time
from datetime import date
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import db  # noqa: E402
from app.config import DB_PATH  # noqa: E402
from app.engine import compras  # noqa: E402
from app.engine.periodo import aviso, conferir_periodo, validar  # noqa: E402
from app.engine.runner import executar_analise, recalcular  # noqa: E402
from app.importador import importar  # noqa: E402
from app.main import app  # noqa: E402
from tests import fixtures as fx  # noqa: E402

CNPJ = "33444555000181"
HOJE = date(2026, 12, 28)
MESES = {"2023-12": 1, "2024-01": 2, "2024-02": 3, "2025-01": 4}  # mês -> quantas NFC-e na EFD


def _chave(mes, n):
    return f"42{mes[2:4]}{mes[5:]}{CNPJ}65001{n:09d}1{n:08d}0"


def _efd(mes, notas, apuracao=True):
    d = f"20{mes[5:]}{mes[:4]}"
    L = [fx._l("0000", "006", "0", "", "", f"01{mes[5:]}{mes[:4]}", f"28{mes[5:]}{mes[:4]}", "MERCADO PERIODO LTDA", CNPJ, "SC",
               "4202008", "", "00", "2"),
         fx._l("0001", "0"), fx._l("0110", "1", "1", "1", ""),
         fx._l("0140", "", "MERCADO PERIODO LTDA", CNPJ, "SC", "", "4202008", "", ""), fx._l("C001", "0"), fx._l("C010", CNPJ, "2")]
    for n in range(1, notas + 1):
        L += [fx._l("C100", "1", "0", "", "65", "00", "1", str(n), _chave(mes, n), d, d, "100,00", "0", "0,00", "0,00", "100,00",
                    "9", "0,00", "0,00", "0,00", "100,00", "17,00", "0,00", "0,00", "0,00", "1,65", "7,60", "0,00", "0,00"),
              fx._l("C175", "5102", "100,00", "0,00", "01", "100,00", "1,6500", "", "", "1,65", "01", "100,00", "7,6000", "", "",
                    "7,60", "", "")]
    L += [fx._l("C990", "8"), fx._l("M001", "0")]
    if apuracao:
        L += [fx._l("M200", "50,00", "0,00", "0,00", "50,00", "0,00", "0,00", "50,00", "0,00", "0,00", "0,00", "0,00", "50,00"),
              fx._l("M600", "200,00", "0,00", "0,00", "200,00", "0,00", "0,00", "200,00", "0,00", "0,00", "0,00", "0,00", "200,00")]
    L += [fx._l("M990", "3"), fx._l("9999", "15")]
    p = TMP / f"contrib_{mes}.txt"
    p.write_text("\n".join(L) + "\n", encoding="latin-1")
    return p


def _xmls(mes, numeros):
    pasta = TMP / f"xml_{mes}"
    pasta.mkdir(parents=True, exist_ok=True)
    for n in numeros:
        (pasta / f"{n}.xml").write_text(fx._nfe(_chave(mes, n), "65", "1", CNPJ, "12345678909", f"{mes}-20", [
            dict(cod="S1", desc="SHAMPOO SEDA 325ML", ncm="33051000", cfop="5102", qtd=1, vl=100, cst="000", bc=100, aliq=17,
                 icms=17)], 17, cpf_dest=True), encoding="utf-8")
    return pasta


@pytest.fixture(scope="module")
def emp():
    from app.engine import periodo as _per
    _per.PEQUENO = 0  # as notas destes testes são de R$ 100: aqui toda venda fora da EFD conta (o limite tem teste próprio)
    db.init()
    arqs = [_efd(m, n, apuracao=m != "2024-01") for m, n in MESES.items()]
    # itens: tudo em 12/2023, 01/2024 e 01/2025; em 02/2024 falta a nota 3
    arqs += [_xmls("2023-12", [1]), _xmls("2024-01", [1, 2]), _xmls("2024-02", [1, 2]), _xmls("2025-01", [1, 2, 3, 4])]
    assert all(r["status"] == "IMPORTADO" for r in importar(arqs))
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    e = con.execute("SELECT id FROM empresas WHERE cnpj=?", (CNPJ,)).fetchone()["id"]
    yield con, e
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("DELETE FROM empresas WHERE id=?", (e,))
    con.commit()
    con.close()


def _analise(con, aid):
    a = dict(con.execute("SELECT * FROM analises WHERE id=?", (aid,)).fetchone())
    a["resumo"], a["avisos"] = json.loads(a["resumo_json"]), json.loads(a["avisos_json"])
    a["creditos"] = sorted((r["periodo"], r["tese"], r["tributo"], r["chave"], r["valor_recuperar"], r["valor_restituivel"])
                           for r in con.execute("SELECT * FROM creditos_identificados WHERE analise_id=?", (aid,)))
    return a


def test_validar():
    assert validar(None, None) is None and validar("2024-01-01", "2024-12-31") == ("2024-01", "2024-12")
    for ini, fim in (("2024-01", None), ("2024-13", "2024-12"), ("2024-05", "2024-01"), ("2000-01", "2024-01"), ("01/2024", "02/2024")):
        with pytest.raises(ValueError):
            validar(ini, fim)


def test_confere_mes_a_mes_o_que_falta_e_o_que_fica_de_fora(emp):
    con, e = emp
    c = conferir_periodo(con, e, "2024-01", "2024-12")
    m = {x["periodo"]: x for x in c["meses"]}
    assert (c["total_meses"], c["meses_ok"], c["completo"]) == (12, 1, False)
    assert m["2024-01"]["situacao"] == "OK" and (m["2024-01"]["vendas"], m["2024-01"]["vendas_com_itens"]) == (2, 2)
    assert "SEM_APURACAO" in [x["tipo"] for x in m["2024-01"]["conferir"]]
    assert "SEM_APURACAO" not in [x["tipo"] for x in m["2024-02"]["conferir"]]
    # o mês tem planilha, mas não de todas as notas: antes aparecia como importado
    assert m["2024-02"]["situacao"] == "INCOMPLETO"
    assert (m["2024-02"]["vendas"], m["2024-02"]["vendas_com_itens"], m["2024-02"]["valor_sem_itens"]) == (3, 2, 100.0)
    assert "1 nota de venda" in m["2024-02"]["faltas"][0]["texto"]
    assert all(m[f"2024-{n:02d}"]["situacao"] == "SEM_DADOS" for n in range(3, 13))
    imp = {x["tipo"]: x for x in c["importar"]}
    assert imp["EFD_CONTRIB"]["meses"] == [f"2024-{n:02d}" for n in range(3, 13)] and imp["EFD_CONTRIB"]["essencial"]
    assert imp["ITENS_VENDA"]["meses"] == ["2024-02"] and not imp["EFD_ICMS_IPI"]["essencial"]
    assert [x["periodo"] for x in c["fora"]["arquivos"]] == ["2023-12", "2025-01"] and c["fora"]["notas"] == 5


def test_periodo_completo(emp):
    con, e = emp
    c = conferir_periodo(con, e, "2024-01", "2024-01")
    assert c["completo"] and not [x for x in c["importar"] if x["essencial"]]


def test_venda_da_sefaz_fora_da_efd_nao_passa_por_completo(emp):
    con, e = emp
    mes = "2024-04"
    assert all(r["status"] == "IMPORTADO" for r in importar([_efd(mes, 0), _xmls(mes, [1, 2, 3])]))
    con.execute("UPDATE notas_fiscais SET cancelada=1 WHERE chave=?", (_chave(mes, 3),))
    con.commit()
    c = conferir_periodo(con, e, mes, mes)
    m = c["meses"][0]
    assert (m["situacao"], m["fora_efd"], m["valor_fora_efd"], c["completo"]) == ("FORA_EFD", 2, 200.0, False)
    assert not [x for x in c["importar"] if x["essencial"]]
    assert "2 notas de venda (R$ 200,00)" in aviso(c) and "Falta importar" not in aviso(c)
    # mês com cupom fiscal (ECF) na EFD: a NFC-e que ficou fora continua aparecendo; consolidado por C180, não dá para saber
    arq = con.execute("SELECT id FROM arquivos_sped WHERE empresa_id=? AND periodo_ini LIKE ?", (e, f"{mes}%")).fetchone()["id"]
    for origem, esperado in (("C481", 2), ("C181", 0)):
        con.execute("INSERT INTO itens_nota (empresa_id, arquivo_id, origem, periodo, ind_oper, cfop) VALUES (?,?,?,?,'1','5102')",
                    (e, arq, origem, mes))
        assert conferir_periodo(con, e, mes, mes)["meses"][0]["fora_efd"] == esperado
    con.execute("DELETE FROM itens_nota WHERE empresa_id=? AND periodo=? AND origem IN ('C481','C181')", (e, mes))
    con.execute("UPDATE itens_nota SET cfop='5929' WHERE chave=? AND origem='XML'", (_chave(mes, 2),))
    assert conferir_periodo(con, e, mes, mes)["meses"][0]["fora_efd"] == 1  # nota de cupom já emitido não é outra venda
    con.execute("DELETE FROM notas_fiscais WHERE empresa_id=? AND periodo=?", (e, mes))  # não muda os outros testes
    con.execute("DELETE FROM itens_nota WHERE empresa_id=? AND periodo=?", (e, mes))
    con.execute("DELETE FROM apuracoes WHERE empresa_id=? AND periodo=?", (e, mes))
    con.execute("DELETE FROM arquivos_sped WHERE empresa_id=? AND (periodo_ini LIKE ? OR id NOT IN (SELECT arquivo_id FROM "
                "notas_fiscais))", (e, f"{mes}%"))
    con.commit()


def test_simples_nao_cobra_efd_contribuicoes(emp):
    con, e = emp
    c = conferir_periodo(con, e, "2024-02", "2024-03", {"2024-02": "MISTO", "2024-03": "SIMPLES_NACIONAL"})
    assert [f["tipo"] for f in c["meses"][1]["faltas"]] == ["NOTAS_VENDA"]


def test_periodos_somados_dao_o_total_e_so_falam_dos_seus_meses(emp):
    con, e = emp
    tudo = _analise(con, executar_analise(e, hoje=HOJE))
    partes = [_analise(con, executar_analise(e, hoje=HOJE, periodo=p))
              for p in (("2023-01", "2023-12"), ("2024-01", "2024-12"), ("2025-01", "2025-12"))]
    assert tudo["creditos"] and sorted(sum((p["creditos"] for p in partes), [])) == tudo["creditos"]
    assert round(sum(p["resumo"]["liquido"]["liquido"] for p in partes), 2) == tudo["resumo"]["liquido"]["liquido"]
    assert sum(p["resumo"]["operacoes"]["SAIDA"]["itens"] for p in partes) == tudo["resumo"]["operacoes"]["SAIDA"]["itens"] == 9
    a = partes[1]
    assert (a["periodo_ini"], a["periodo_fim"], a["filtro_ini"], a["filtro_fim"]) == ("2024-01", "2024-12", "2024-01", "2024-12")
    assert {x[0] for x in a["creditos"]} == {"2024-01", "2024-02"}
    assert any("DADOS INCOMPLETOS" in x and "1 de 12" in x for x in a["avisos"])
    assert any(x.startswith("4 notas de venda") for x in a["avisos"]) and any("ATENÇÃO: 1 notas de venda" in x for x in a["avisos"])
    assert not any("2023" in x or "2025" in x for x in a["avisos"] if "Regime" in x or "sem assinatura" in x or "M200" in x)
    assert tudo["filtro_ini"] is None and tudo["resumo"]["conferencia"]["ini"] == "2023-12"
    # revisar um NCM refaz a mesma análise: o período não pode se perder
    recalcular(a["id"], hoje=HOJE)
    assert _analise(con, a["id"])["creditos"] == a["creditos"]


def test_rotas(emp):
    con, e = emp
    cli = TestClient(app, client=("127.0.0.1", 50000))
    r = cli.get(f"/api/empresas/{e}/periodo").json()
    assert r["importado"] == ["2023-12", "2025-01"] and r["conferencia"]["total_meses"] == 14
    assert cli.get(f"/api/empresas/{e}/periodo?ini=2024-01-01&fim=2024-12-31").json()["conferencia"]["total_meses"] == 12
    assert cli.get(f"/api/empresas/{e}/periodo?ini=2024-05&fim=2024-01").status_code == 400
    assert cli.get("/api/empresas/999999/periodo").status_code == 404
    assert cli.post(f"/api/empresas/{e}/analisar", json={"ini": "2024-01"}).status_code == 400
    for corpo, esperado in (({"ini": "2024-01", "fim": "2024-12"}, "2024-01"), (None, None)):
        job = cli.post(f"/api/empresas/{e}/analisar", json=corpo).json()["job"]
        for _ in range(200):
            j = cli.get(f"/api/jobs/{job}").json()
            if j["status"] in ("CONCLUIDO", "ERRO"):
                break
            time.sleep(0.05)
        assert _analise(con, j["resultado"])["filtro_ini"] == esperado


def test_compra_lancada_no_mes_seguinte_nao_aparece_como_fora_da_efd(emp):
    con, e = emp
    ids = {}
    for tipo in ("EFD_ICMS_IPI", "XML_NFE"):
        ids[tipo] = con.execute("INSERT INTO arquivos_sped (empresa_id, tipo, nome, hash) VALUES (?,?,?,?)",
                                (e, tipo, "virada", f"virada{tipo}")).lastrowid
    for tipo, origem, mes in (("XML_NFE", "XML", "2022-12"), ("EFD_ICMS_IPI", "SPED_ICMS", "2023-01")):
        n = con.execute("INSERT INTO notas_fiscais (empresa_id, arquivo_id, origem, chave, periodo, ind_oper, ind_emit, cancelada) "
                        "VALUES (?,?,?,?,?,'0','1',0)", (e, ids[tipo], origem, "K1", mes)).lastrowid
        con.execute("INSERT INTO itens_nota (nota_id, empresa_id, arquivo_id, origem, periodo, data, chave, num_item, ind_oper, "
                    "cst_icms, vl_item, vl_icms) VALUES (?,?,?,?,?,?,?,'1','0','000',100,17)",
                    (n, e, ids[tipo], "C170" if tipo != "XML_NFE" else "XML", mes, f"{mes}-28", "K1"))
    assert compras.listar(con, e, "2022-01", "2022-12") == []
    assert [x["situacao"] for x in compras.listar(con, e, "2023-01", "2023-11")] == ["CREDITADO"]
    con.rollback()


def test_venda_fora_da_efd_de_valor_pequeno_nao_trava_o_periodo(emp):
    from app.engine import periodo as _per
    con, e = emp
    mes = "2024-06"
    assert all(r["status"] == "IMPORTADO" for r in importar([_efd(mes, 0), _xmls(mes, [1, 2])]))
    _per.PEQUENO = 1000
    try:
        c = conferir_periodo(con, e, mes, mes)
        m = c["meses"][0]
        assert (m["situacao"], c["completo"]) == ("PEQUENO", True) and aviso(c) is None
        assert c["pequenos"] == dict(meses=[mes], notas=2, valor=200.0)
    finally:
        _per.PEQUENO = 0
