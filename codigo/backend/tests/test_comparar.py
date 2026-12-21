"""Comparar duas listas de notas: o que está numa e falta na outra, e o que está nas duas com valor ou data
diferente. Planilhas com cabeçalhos diferentes, planilha de itens (soma por nota), SPED e XMLs. Dados fictícios."""
import datetime
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine import comparar as cp  # noqa: E402

F1, F2 = "74101102000103", "74104105000106"


def _ch(cnpj, num, mod="55"):
    return f"422411{cnpj}{mod}001{num:09d}1{num:08d}0"


def _planilha_sefaz(p):
    import openpyxl
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Relatório de notas destinadas"])          # título antes do cabeçalho
    ws.append(["Chave de Acesso", "Data Emissão", "Valor Total da Nota", "Situação"])
    ws.append([_ch(F1, 10), datetime.datetime(2024, 11, 5), 1000.0, "Autorizada"])
    ws.append([_ch(F1, 11), datetime.datetime(2024, 11, 6), 250.5, "Autorizada"])
    ws.append([_ch(F2, 7), datetime.datetime(2024, 11, 8), 99.9, "Autorizada"])   # falta no sistema
    ws.append([_ch(F2, 8), datetime.datetime(2024, 11, 9), 300.0, "Autorizada"])  # valor diferente
    wb.save(p)
    return p


def _planilha_sistema(p):
    # sistema do cliente: sem chave, uma linha por item, valor no formato brasileiro, data como texto
    p.write_text("Nº Nota;Série;CNPJ Fornecedor;Fornecedor;Dt. Emissão;Valor Contábil\n"
                 f"10;1;{F1};ATACADO UM LTDA;05/11/2024;600,00\n"
                 f"10;1;{F1};ATACADO UM LTDA;05/11/2024;400,00\n"
                 f"11;1;{F1};ATACADO UM LTDA;06/11/2024;250,50\n"
                 f"8;1;{F2};DISTRIBUIDORA DOIS;09/11/2024;310,00\n"
                 f"55;1;{F2};DISTRIBUIDORA DOIS;10/11/2024;1.234,56\n", encoding="utf-8")   # falta no SEFAZ
    return p


def test_compara_planilhas_com_cabecalhos_diferentes():
    a, ta = cp.ler(_planilha_sefaz(TMP / "sefaz.xlsx"))
    b, tb = cp.ler(_planilha_sistema(TMP / "sistema.csv"))
    assert ta == "Planilha" and tb == "Planilha"
    assert next(n for n in b if n["numero"] == "10")["valor"] == 1000.0          # itens somados por nota
    r = cp.comparar(a, b)
    assert r["resumo"]["nas_duas"] == 3
    assert [(n["numero"], n["cnpj"]) for n in r["so_a"]] == [("7", F2)]
    falta = r["so_a"][0]
    assert falta["data"] == "2024-11-08" and falta["valor"] == 99.9 and falta["nome"] == "DISTRIBUIDORA DOIS"
    assert [(n["numero"], n["valor"], n["nome"]) for n in r["so_b"]] == [("55", 1234.56, "DISTRIBUIDORA DOIS")]
    d = r["diferentes"]
    assert len(d) == 1 and d[0]["a"]["numero"] == "8" and d[0]["campos"] == ["valor"] and d[0]["diferenca"] == -10


def test_filtros_e_excel():
    a, _ = cp.ler(TMP / "sefaz.xlsx") if (TMP / "sefaz.xlsx").exists() else cp.ler(_planilha_sefaz(TMP / "sefaz.xlsx"))
    b, _ = cp.ler(_planilha_sistema(TMP / "sistema.csv"))
    r = cp.comparar(a, b, filtro_cnpj=F1)
    assert r["resumo"]["so_a"] == 0 and r["resumo"]["so_b"] == 0
    r = cp.comparar(a, b, de="2024-11-09", ate="2024-11-30")
    assert r["resumo"]["nas_duas"] == 1 and [n["numero"] for n in r["so_b"]] == ["55"]
    from openpyxl import load_workbook
    wb = load_workbook(cp.gerar_excel(cp.comparar(a, b), "SEFAZ", "Sistema", TMP / "rel"))
    assert wb.sheetnames == ["Resumo", "Só em A", "Só em B", "Diferentes"] and wb["Só em A"].max_row == 2


def test_modelo_so_de_um_lado_fica_de_fora():
    a = [dict(chave=_ch(F1, 1), numero="1", serie="1", cnpj=F1, modelo="55", data="2024-11-01", valor=10.0),
         dict(chave=_ch(F1, 2, "65"), numero="2", serie="1", cnpj=F1, modelo="65", data="2024-11-01", valor=5.0)]
    b = [dict(chave=_ch(F1, 1), numero="1", serie="1", cnpj=F1, modelo="55", data="2024-11-01", valor=10.0)]
    r = cp.comparar(a, b)
    assert r["resumo"]["so_a"] == 0 and any("NFC-e" in x for x in r["avisos"])


def test_chave_diferente_nao_casa_pelo_numero():
    a = [dict(chave=_ch(F1, 9), numero="9", serie="1", cnpj=F1, modelo="55", data="2024-11-01", valor=10.0)]
    b = [dict(chave=_ch(F2, 9), numero="9", serie="1", cnpj=F2, modelo="55", data="2024-11-01", valor=10.0)]
    r = cp.comparar(a, b)
    assert r["resumo"]["so_a"] == 1 and r["resumo"]["so_b"] == 1


def test_api_comparar():
    from fastapi.testclient import TestClient
    from app.main import app
    import time
    c = TestClient(app, client=("127.0.0.1", 50000))
    files = [("a", ("sefaz.xlsx", _planilha_sefaz(TMP / "s2.xlsx").read_bytes())),
             ("b", ("sistema.csv", _planilha_sistema(TMP / "s2.csv").read_bytes()))]
    j = c.post("/api/comparar", files=files).json()["job"]
    for _ in range(100):
        s = c.get(f"/api/jobs/{j}").json()
        if s["status"] in ("CONCLUIDO", "ERRO"):
            break
        time.sleep(0.05)
    assert s["status"] == "CONCLUIDO", s
    r = s["resultado"]
    assert r["resumo"]["so_a"] == 1 and r["excel"]["nome"].endswith(".xlsx")


def test_situacao_cancelada_na_planilha():
    p = TMP / "canc.csv"
    p.write_text(f"Número;CNPJ;Valor;Situação\n1;{F1};10,00;Autorizada\n2;{F1};20,00;Cancelada\n", encoding="utf-8")
    ns, _ = cp.ler(p)
    assert [n["cancelada"] for n in sorted(ns, key=lambda n: n["numero"])] == [False, True]
