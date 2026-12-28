"""Provas do PER/DCOMP: uma ficha por DARF, valor certo, pendências e o pacote em ZIP (valores conferidos à mão)."""
import io
import os
import sys
import tempfile
import zipfile
from datetime import date
from decimal import Decimal as Dec
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from openpyxl import load_workbook  # noqa: E402

from app import db  # noqa: E402
from app.engine import perdcomp as pc  # noqa: E402
from app.engine.runner import executar_analise  # noqa: E402
from app.importador import importar  # noqa: E402
from app.main import app  # noqa: E402
from app.reports.provas import gerar_pacote  # noqa: E402
from tests import fixtures  # noqa: E402

CNPJ = "74111222000118"
HOJE = date(2026, 12, 28)
VENDA = "42250374111222000118550010000001001000000017"
COMPRA = "42250399888777000155550010000009001000000098"


@pytest.fixture(scope="module")
def aid():
    db.init()
    t = fixtures.efd_contribuicoes(TMP / "base.txt").read_text(encoding="latin-1")
    t = (t.replace("4224031122233300018155001000000100100000001", VENDA)
          .replace("4224039988877700015555001000000900100000009", COMPRA)
          .replace(fixtures.CNPJ, CNPJ).replace("032024", "032025").replace("FARMACIA TESTE", "MERCADO PROVA")
          # PIS devido 100,00 no mês: não limita o pedido
          .replace("|M200|3,30|0,00|0,00|3,30|0,00|0,00|3,30|0,00|0,00|0,00|0,00|2,00|",
                   "|M200|100,00|0,00|0,00|100,00|0,00|0,00|100,00|0,00|0,00|0,00|0,00|100,00|"))
    # a compra do monofásico P1 (crédito errado) fica menor que o pago a mais nas vendas
    t = t.replace("|50|500,00|1,65|||8,25|50|500,00|7,60|||38,00|", "|50|20,00|1,65|||0,33|50|20,00|7,60|||1,52|")
    efd = TMP / "EFD 03-2025.txt"
    efd.write_text(t, encoding="latin-1")
    pasta = TMP / "xml"
    pasta.mkdir()
    (pasta / "venda.xml").write_text(fixtures._nfe(VENDA, "55", "1", CNPJ, fixtures.FORN, "2025-03-10", [
        dict(cod="P1", desc="DIPIRONA 500MG", ncm="30049099", cfop="5102", qtd=1, vl=100, cst="060")], 0), encoding="utf-8")
    r = importar([efd, pasta])
    assert all(x["status"] == "IMPORTADO" for x in r), r
    with db.tx() as con:
        emp = con.execute("SELECT id FROM empresas WHERE cnpj=?", (CNPJ,)).fetchone()["id"]
    yield executar_analise(emp, hoje=HOJE)
    with db.tx() as con:
        con.execute("DELETE FROM empresas WHERE id=?", (emp,))


def _fichas(aid, hoje=HOJE):
    with db.tx() as con:
        return pc.fichas(con, aid, hoje)


def _darf(aid, **kw):
    with db.tx() as con:
        eid = con.execute("SELECT empresa_id FROM analises WHERE id=?", (aid,)).fetchone()["empresa_id"]
        pc.salvar_darf(con, eid, "2025-03", kw.pop("tributo", "PIS"), kw)


def test_uma_ficha_por_darf_com_o_liquido_da_analise(aid):
    f = _fichas(aid)
    assert [(x["periodo"], x["tributo"], x["codigo_receita"]) for x in f["fichas"]] == [
        ("2025-03", "COFINS", "5856"), ("2025-03", "PIS", "6912")]
    pis = f["fichas"][1]
    assert Dec(str(pis["desconto"])) == Dec("0.33")
    assert pis["valor_pedido"] == Dec(str(pis["restituivel"])) and pis["valor_pedido"] > 0
    assert pis["valor_certo"] == Dec("100") - pis["valor_pedido"]
    assert pis["declaracao"].startswith("DCTFWeb") and pc.declaracao("2024-12") == "DCTF"
    assert pis["pago_em_estimado"] and pis["prazo_final"] == "2030-04-25"
    assert pis["situacao"] == "FALTA" and any("assinatura" in x for x in pis["falta"])


def test_darf_informado_muda_prazo_e_valor(aid):
    base = _fichas(aid)["fichas"][1]["valor_pedido"]
    # pago com 10% de multa e juros: a mesma proporção entra no pedido
    _darf(aid, data_pagto="2025-05-02", principal=100, multa=6, juros=4)
    p = _fichas(aid)["fichas"][1]
    assert p["prazo_final"] == "2030-05-02" and not p["pago_em_estimado"]
    assert p["principal_indevido"] == base and p["valor_pedido"] == base + (base / 10).quantize(Dec("0.01"), "ROUND_HALF_UP")
    # pagou 1,00 a menos do que declarou: esse 1,00 não volta
    _darf(aid, data_pagto="2025-04-25", principal=99)
    assert _fichas(aid)["fichas"][1]["valor_pedido"] == base - 1
    # pagou só o valor certo: não há o que pedir
    _darf(aid, data_pagto="2025-04-25", principal=50)
    p = _fichas(aid)["fichas"][1]
    assert p["valor_pedido"] == 0 and any("não há o que pedir" in x for x in p["falta"])
    assert any("vencido" in x for x in _fichas(aid, date(2030, 4, 26))["fichas"][1]["falta"])
    assert not any("vencido" in x for x in _fichas(aid, date(2030, 4, 25))["fichas"][1]["falta"])
    for ruim in ("2025-02-10", "2099-01-01", "x"):
        with pytest.raises(ValueError):
            _darf(aid, data_pagto=ruim, principal=1)


def test_situacao_pronto_e_enviado(aid):
    with db.tx() as con:
        con.execute("UPDATE arquivos_sped SET assinado=1 WHERE tipo='EFD_CONTRIB' AND cnpj=?", (CNPJ,))
    _darf(aid, data_pagto="2025-04-25", principal=100, efd_retificada=True)
    assert _fichas(aid)["fichas"][1]["falta"] == ["Retificar a DCTFWeb (pelo MIT)"]
    _darf(aid, data_pagto="2025-04-25", principal=100, efd_retificada=True, dctf_retificada=True)
    assert _fichas(aid)["fichas"][1]["situacao"] == "PRONTO"
    _darf(aid, data_pagto="2025-04-25", principal=100, efd_retificada=True, dctf_retificada=True, num_perdcomp="123")
    assert _fichas(aid)["fichas"][1]["situacao"] == "ENVIADO"


def test_pacote(aid):
    r = gerar_pacote(aid, hoje=HOJE)
    assert (r["xmls"], r["notas"]) == (1, 2)
    with zipfile.ZipFile(r["caminho"]) as z:
        nomes = z.namelist()
        assert any(n.startswith("3 - ") and n.endswith("2025-03 - EFD 03-2025.txt") for n in nomes)
        assert any(n.endswith(f"/XML/{VENDA}.xml") for n in nomes)
        for pdf in ("0 - LEIA PRIMEIRO (uso do escritorio).pdf", "1 - Memorial do credito.pdf"):
            assert z.read(pdf).startswith(b"%PDF")
        wb = load_workbook(io.BytesIO(z.read("2 - Memoria de calculo.xlsx")))
    f = _fichas(aid)
    ped = list(wb["Pedidos (1 por DARF)"].iter_rows(min_row=2, values_only=True))
    assert len(ped) == 2 and round(sum(x[13] for x in ped), 2) == float(f["total_pedido"])
    # os itens fecham com a ficha: pago a mais menos crédito a retirar
    for trib, ficha in (("PIS", f["fichas"][1]), ("COFINS", f["fichas"][0])):
        mais = sum(x[14] for x in wb["Itens pagos a mais"].iter_rows(min_row=2, values_only=True) if x[8] == trib)
        menos = sum(x[13] for x in wb["Crédito a retirar"].iter_rows(min_row=2, values_only=True) if x[8] == trib)
        assert round(mais, 2) == float(ficha["bruto"]) and round(menos, 2) == float(ficha["desconto"])
    assert any("sem o XML" in x for x in r["faltando"])


def test_pacote_so_traz_o_que_foi_pedido(aid):
    """Item de mês sem pedido não entra no memorial nem no Excel: a soma tem de fechar com os pedidos."""
    with db.tx() as con:
        c = dict(con.execute("SELECT * FROM creditos_identificados WHERE analise_id=? AND tributo='PIS' "
                             "AND natureza<>'RISCO' LIMIT 1", (aid,)).fetchone())
        c.pop("id")
        c.update(periodo="2025-04", chave="9" * 44)
        novo = con.execute(f"INSERT INTO creditos_identificados ({', '.join(c)}) VALUES ({','.join('?' * len(c))})",
                           tuple(c.values())).lastrowid
    try:
        r = gerar_pacote(aid, hoje=HOJE)
        assert r["notas"] == 2
        with zipfile.ZipFile(r["caminho"]) as z:
            wb = load_workbook(io.BytesIO(z.read("2 - Memoria de calculo.xlsx")))
        assert {x[0] for x in wb["Itens pagos a mais"].iter_rows(min_row=2, values_only=True)} == {"03/2025"}
    finally:
        with db.tx() as con:
            con.execute("DELETE FROM creditos_identificados WHERE id=?", (novo,))


def test_venda_autorizada_fora_da_efd_vira_aviso(aid, tmp_path):
    with db.tx() as con:
        eid = con.execute("SELECT empresa_id FROM analises WHERE id=?", (aid,)).fetchone()["empresa_id"]
        arq = con.execute("INSERT INTO arquivos_sped (empresa_id, tipo, hash) VALUES (?,'XML_NFE','fora')", (eid,)).lastrowid

        def nota(n, modelo, imposto, periodo="2025-03", cancelada=0, chave=None):
            nid = con.execute("INSERT INTO notas_fiscais (empresa_id, arquivo_id, origem, chave, modelo, periodo, ind_oper, "
                              "ind_emit, cancelada, vl_doc) VALUES (?,?,'XML',?,?,?,'1','0',?,100)",
                              (eid, arq, chave or str(n) * 44, modelo, periodo, cancelada)).lastrowid
            con.execute("INSERT INTO itens_nota (nota_id, empresa_id, arquivo_id, origem, vl_pis, vl_cofins) "
                        "VALUES (?,?,?,'XML',?,0)", (nid, eid, arq, imposto))
        nota(1, "65", 1.65)
        nota(2, "65", 0)
        nota(3, "55", 0)                        # sem imposto: nota sobre cupom, remessa
        nota(4, "65", 9, cancelada=1)
        nota(5, "65", 9, periodo="2025-07")     # mês sem EFD importada
        nota(6, "55", 9, chave=VENDA)           # está na EFD
    try:
        f = _fichas(aid)
        assert f["vendas_fora"] == [dict(periodo="2025-03", notas=2, valor=200.0, imposto=1.65)]
        assert any("as 2 vendas que ficaram de fora" in x for x in f["fichas"][0]["falta"])
        assert gerar_pacote(aid, hoje=HOJE)["caminho"]
    finally:
        with db.tx() as con:
            con.execute("DELETE FROM arquivos_sped WHERE id=?", (arq,))
    assert _fichas(aid)["vendas_fora"] == []


def test_planilha_de_varias_empresas_fica_fora(aid, tmp_path):
    from app.reports.provas import _origens
    p = tmp_path / "itens.xlsx"
    p.write_bytes(b"x")
    with db.tx() as con:
        eid = con.execute("SELECT empresa_id FROM analises WHERE id=?", (aid,)).fetchone()["empresa_id"]
        outra = con.execute("INSERT INTO empresas (cnpj, raiz_cnpj, nome) VALUES ('74111333000101','74111333','OUTRA')").lastrowid
        con.execute("INSERT INTO arquivos_sped (empresa_id, tipo, caminho, hash) VALUES (?,'XML_NFE',?,?)", (eid, str(p), f"abc-{eid}"))
        ida = con.execute("SELECT last_insert_rowid() i").fetchone()["i"]
    assert (p, False) in _origens(eid)[1]
    with db.tx() as con:
        con.execute("INSERT INTO arquivos_sped (empresa_id, tipo, caminho, hash) VALUES (?,'XML_NFE',?,?)", (outra, str(p), f"abc-{outra}"))
    try:
        assert (p, True) in _origens(eid)[1]
    finally:
        with db.tx() as con:
            con.execute("DELETE FROM empresas WHERE id=?", (outra,))
            con.execute("DELETE FROM arquivos_sped WHERE id=?", (ida,))


def test_api(aid):
    c = TestClient(app, client=("127.0.0.1", 50000))
    r = c.get(f"/api/analises/{aid}/perdcomp")
    assert r.status_code == 200 and len(r.json()["fichas"]) == 2
    r = c.post(f"/api/analises/{aid}/perdcomp/darf", json=dict(periodo="2025-03", tributo="COFINS", data_pagto="2099-01-01"))
    assert r.status_code == 400
    r = c.post(f"/api/analises/{aid}/perdcomp/darf",
               json=dict(periodo="2025-03", tributo="COFINS", data_pagto="2025-04-25", principal=100, num_darf="07"))
    assert r.json()["fichas"][0]["darf"]["num_darf"] == "07"
