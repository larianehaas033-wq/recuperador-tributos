"""Chave de acesso de nota cancelada (COD_SIT 02/03) e numeração inutilizada/denegada (05/04), pelo Guia Prático da
EFD ICMS/IPI 3.2.5, registro C100, Exceção 1 e tabela 4.1.2. Dados fictícios."""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine.correcao_validacao import validar_e_corrigir  # noqa: E402
from app.engine.validador_sped import campos, ler, validar  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_validador_sped import EMP, FORN, chave, gravar, montar  # noqa: E402

K_CANC_PROPRIA = chave(EMP, "55", 1, 101, 3)
K_CANC_FORN = chave(FORN, "55", 1, 777, 4)


def ruim(k):
    return k[:-1] + str((int(k[-1]) + 1) % 10)


def banco(*notas):
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE notas_fiscais (empresa_id, origem, chave, modelo, serie, numero, ind_emit, cnpj_emit, "
                "cancelada)")
    con.executemany("INSERT INTO notas_fiscais VALUES (1,'XML',?,?,?,?,?,?,1)", notas)
    return con


def cods(res):
    return {o["codigo"] for o in res["ocorrencias"] if o["gravidade"] == "ERRO"}


def c100(B, num):
    return [x for x in B if x[0] == "C100" and x[7] == num]


def test_cancelada_propria_sem_documento_fica_pendente_e_mantem_a_chave(tmp_path):
    k = ruim(K_CANC_PROPRIA)
    arq = gravar(tmp_path, montar([f"|C100|1|0||55|02|1|101|{k}|||||||||||||||||||||"]))
    assert "C100_CHAVE_DV" in cods(validar(arq))
    r = validar_e_corrigir(arq, tmp_path / "c.txt", None, None)
    p = [x for x in r["pendentes"] if x["codigo"] == "C100_CHAVE_DV" and x["nota"] == "101"]
    assert p and "cancelada" in p[0]["motivo"] and "Não apague a chave" in p[0]["motivo"]
    assert c100(campos(ler(tmp_path / "c.txt")[0]), "101")[0][8] == k          # a chave não é apagada
    assert r["comparacao"]["erros_novos"] == 0


def test_cancelada_de_terceiro_pega_a_chave_da_planilha_dfe(tmp_path):
    arq = gravar(tmp_path, montar([f"|C100|0|1|F1|55|02|1|777|{ruim(K_CANC_FORN)}|||||||||||||||||||||"]))
    con = banco((K_CANC_FORN, "55", "1", "777", "1", FORN))
    r = validar_e_corrigir(arq, tmp_path / "c.txt", con, 1)
    n = c100(campos(ler(tmp_path / "c.txt")[0]), "777")[0]
    assert n[8] == K_CANC_FORN and n[3] == ""                                # chave certa, sem participante
    assert "C100_CHAVE_DV" not in cods(r["depois"]) and r["comparacao"]["erros_novos"] == 0


def test_cancelada_propria_pega_a_chave_do_xml(tmp_path):
    arq = gravar(tmp_path, montar([f"|C100|1|0||55|02|1|101||10112026||||||||||||||||||||"]))
    con = banco((K_CANC_PROPRIA, "55", "001", "000000101", "0", EMP))
    r = validar_e_corrigir(arq, tmp_path / "c.txt", con, 1)
    n = c100(campos(ler(tmp_path / "c.txt")[0]), "101")[0]
    assert n[8] == K_CANC_PROPRIA and n[9] == ""                               # chave trazida, data limpa
    assert r["depois"]["erros"] == 0, cods(r["depois"])


def test_chave_de_outro_emitente_nao_serve(tmp_path):
    arq = gravar(tmp_path, montar([f"|C100|0|1|F1|55|02|1|777|{ruim(K_CANC_FORN)}|||||||||||||||||||||"]))
    con = banco((chave("11222333000181", "55", 1, 777, 5), "55", "1", "777", "1", "11222333000181"))
    r = validar_e_corrigir(arq, tmp_path / "c.txt", con, 1)
    assert any(p["codigo"] == "C100_CHAVE_DV" for p in r["pendentes"])


def test_inutilizada_depois_de_2023_sai_do_arquivo(tmp_path):
    arq = gravar(tmp_path, montar(["|C100|1|0||55|05|1|102||||||||||||||||||||||"]))
    assert "C100_SIT_DESCONTINUADA" in cods(validar(arq))
    r = validar_e_corrigir(arq, tmp_path / "c.txt", None, None)
    assert not c100(campos(ler(tmp_path / "c.txt")[0]), "102")
    assert any(m["codigo"] == "C100_SIT_DESCONTINUADA" for m in r["mudancas"])
    assert r["depois"]["erros"] == 0, cods(r["depois"])


def test_inutilizada_que_existe_na_sefaz_nao_sai(tmp_path):
    k = chave(EMP, "55", 1, 102, 6)
    arq = gravar(tmp_path, montar(["|C100|1|0||55|05|1|102||||||||||||||||||||||"]))
    r = validar_e_corrigir(arq, tmp_path / "c.txt", banco((k, "55", "1", "102", "0", EMP)), 1)
    assert c100(campos(ler(tmp_path / "c.txt")[0]), "102")
    p = [x for x in r["pendentes"] if x["codigo"] == "C100_SIT_DESCONTINUADA"]
    assert p and k in p[0]["motivo"]


def test_inutilizada_antes_de_2023_fica_sem_chave(tmp_path):
    k = chave(EMP, "55", 1, 103, 7)
    L = montar([f"|C100|1|0||55|05|1|103|{k}|10112022|||||||||||||||||||"], "01112022", "30112022")
    arq = gravar(tmp_path, L)
    antes = cods(validar(arq))
    assert {"C100_INUTILIZADA_CHAVE", "C100_CANCELADA"} <= antes and "C100_SIT_DESCONTINUADA" not in antes
    r = validar_e_corrigir(arq, tmp_path / "c.txt", None, None)
    n = c100(campos(ler(tmp_path / "c.txt")[0]), "103")[0]
    assert n[8] == "" and n[9] == "" and n[5] == "05" and n[6] == "1"          # só modelo, situação, série e número
    depois = cods(r["depois"])
    assert not {"C100_INUTILIZADA_CHAVE", "C100_CANCELADA"} & depois


# ---------------------------------------------------------------- correção escolhida na tela
from app.engine.correcao_validacao import ref_nota  # noqa: E402


def _pend(arq, tmp_path, escolhas=None):
    return validar_e_corrigir(arq, tmp_path / "c.txt", None, None, escolhas)


def test_tela_informa_a_chave_certa_de_nota_regular(tmp_path):
    k = chave(EMP, "55", 1, 104, 8)
    arq = gravar(tmp_path, montar([f"|C100|1|0|F1|55|00|1|104|{ruim(k)}|10112026|10112026|0|0|0|0|0|9|0|0|0|0|0|0|0|0|0|0|0|0|"]))
    p = next(x for x in _pend(arq, tmp_path)["pendentes"] if x["codigo"] == "C100_CHAVE_DV")
    assert p["acoes"] == ["chave", "cancelada", "inutilizada"]
    r = _pend(arq, tmp_path, {p["ref"]: {"acao": "chave", "chave": " " + k[:22] + "." + k[22:] + " "}})
    assert c100(campos(ler(tmp_path / "c.txt")[0]), "104")[0][8] == k
    assert any(m["codigo"] == "C100_MANUAL" for m in r["mudancas"])
    assert not any(x["codigo"] == "C100_CHAVE_DV" for x in r["pendentes"])


def test_tela_marca_cancelada_com_a_chave(tmp_path):
    k = chave(EMP, "55", 1, 105, 9)
    arq = gravar(tmp_path, montar([f"|C100|1|0|F1|55|00|1|105|{ruim(k)}|10112026|10112026|0|0|0|0|0|9|0|0|0|0|0|0|0|0|0|0|0|0|"]))
    ref = next(x for x in _pend(arq, tmp_path)["pendentes"] if x["codigo"] == "C100_CHAVE_DV")["ref"]
    r = _pend(arq, tmp_path, {ref: {"acao": "cancelada", "chave": k}})
    n = c100(campos(ler(tmp_path / "c.txt")[0]), "105")[0]
    assert n[5] == "02" and n[8] == k and n[3] == "" and n[9] == ""
    assert r["comparacao"]["erros_novos"] == 0


def test_tela_chave_de_outra_nota_nao_e_usada(tmp_path):
    arq = gravar(tmp_path, montar([f"|C100|1|0||55|02|1|101|{ruim(K_CANC_PROPRIA)}|||||||||||||||||||||"]))
    ref = next(x for x in _pend(arq, tmp_path)["pendentes"] if x["codigo"] == "C100_CHAVE_DV")["ref"]
    r = _pend(arq, tmp_path, {ref: {"acao": "chave", "chave": chave(EMP, "55", 1, 999, 1)}})
    assert any(x["codigo"] == "C100_MANUAL" and "número 999" in x["motivo"] for x in r["pendentes"])


def test_tela_marca_inutilizada(tmp_path):
    arq = gravar(tmp_path, montar([f"|C100|1|0||55|02|1|101|{ruim(K_CANC_PROPRIA)}|||||||||||||||||||||"]))
    ref = next(x for x in _pend(arq, tmp_path)["pendentes"] if x["codigo"] == "C100_CHAVE_DV")["ref"]
    r = _pend(arq, tmp_path, {ref: {"acao": "inutilizada"}})
    assert not c100(campos(ler(tmp_path / "c.txt")[0]), "101")                 # 2026: sai do arquivo
    assert r["depois"]["erros"] == 0
    L = montar([f"|C100|1|0||55|02|1|101|{ruim(K_CANC_PROPRIA)}|||||||||||||||||||||"], "01112022", "30112022")
    arq = gravar(tmp_path, L, "e2022.txt")
    _pend(arq, tmp_path, {ref: {"acao": "inutilizada"}})
    n = c100(campos(ler(tmp_path / "c.txt")[0]), "101")[0]                    # 2022: 05 sem chave
    assert n[5] == "05" and n[8] == ""


def test_ref_nao_depende_da_situacao_nem_da_chave():
    a = ["C100", "1", "0", "", "55", "02", "001", "000000101", "X"]
    b = ["C100", "1", "0", "", "55", "00", "1", "101", "Y"]
    assert ref_nota(a) == ref_nota(b)


def test_endpoint_escolhas():
    import time
    from fastapi.testclient import TestClient
    from app.main import app
    c = TestClient(app, client=("127.0.0.1", 50000))
    k = chave(EMP, "55", 1, 104, 8)
    txt = "\r\n".join(montar([f"|C100|1|0|F1|55|00|1|104|{ruim(k)}|10112026|10112026|0|0|0|0|0|9|0|0|0|0|0|0|0|0|0|0|0|0|"]))

    def esperar(j):
        for _ in range(200):
            s = c.get(f"/api/jobs/{j}").json()
            if s["status"] in ("CONCLUIDO", "ERRO"):
                return s
            time.sleep(0.05)
    s = esperar(c.post("/api/validar-sped", files={"arquivo": ("efd.txt", txt.encode("latin-1"))}).json()["job"])
    assert s["status"] == "CONCLUIDO", s
    res = s["resultado"]
    p = next(x for x in res["pendentes"] if x["codigo"] == "C100_CHAVE_DV")
    url = f"/api/validar-sped/{res['lote']}/escolhas"
    assert c.post(url, json={"escolhas": {p["ref"]: {"acao": "chave", "chave": "123"}}}).status_code == 400
    assert c.post("/api/validar-sped/val-zzzz/escolhas", json={"escolhas": {}}).status_code == 404
    s = esperar(c.post(url, json={"escolhas": {p["ref"]: {"acao": "chave", "chave": k}}}).json()["job"])
    assert s["status"] == "CONCLUIDO", s
    assert not any(x["codigo"] == "C100_CHAVE_DV" for x in s["resultado"]["pendentes"])


def test_arquivo_corrigido_sai_em_iso_8859_1_mesmo_se_o_recebido_for_utf8(tmp_path):
    L = [ln.replace("EMPRESA TESTE LTDA", "EMPRESA AÇÃO “TESTE” LTDA") if ln.startswith("|0000|") else ln for ln in montar()]
    arq = tmp_path / "utf8.txt"
    arq.write_bytes(b"\xef\xbb\xbf" + ("\r\n".join(L) + "\r\n").encode("utf-8"))   # com BOM, como o Bloco de Notas grava
    validar_e_corrigir(arq, tmp_path / "c.txt", None, None)
    raw = (tmp_path / "c.txt").read_bytes()
    assert raw.startswith(b"|0000|")                                           # sem BOM
    assert "EMPRESA AÇÃO \"TESTE\" LTDA".encode("latin-1") in raw              # ISO-8859-1, aspas simples
    raw.decode("latin-1")


def test_acento_depois_do_comeco_nao_vira_interrogacao(tmp_path):
    L = montar()
    L.insert(5, "|0190|PCT|PACOTE " + "X" * 10 + "|")
    corpo = ("\r\n".join(L[:3]) + "\r\n").encode("latin-1") + b"|0190|M2|" + b"A" * 300000 + b"\r\n"
    corpo += ("\r\n".join(L[3:]) + "\r\n").replace("UNIDADE", "UNIDADE MÉTRICA").encode("latin-1")
    arq = tmp_path / "lat.txt"
    arq.write_bytes(corpo)
    validar_e_corrigir(arq, tmp_path / "c.txt", None, None)
    assert "UNIDADE MÉTRICA".encode("latin-1") in (tmp_path / "c.txt").read_bytes()


# ---------------------------------------------------------------- filhos que o modelo do C100 não admite
K_NFCE = chave(EMP, "65", 1, 300, 11)


def _nfce_com_itens():
    return montar([
        f"|C100|1|0||65|00|1|300|{K_NFCE}|10112026|10112026|100,00|0|0|0|100,00|9|0|0|0|100,00|17,00|0|0|0|0|0|0|0|",
        "|C110|0450X|VENDA CONSUMIDOR|",
        "|C170|1|P1||1|UN|100,00|0|0|000|5102||100,00|17,00|17,00|0|0|0|0|||0|0|0||0|0|0|0|0||0|0|0|0|0||0|",
        "|C190|000|5102|17,00|100,00|100,00|17,00|0|0|0|0||",
    ])


def test_nfce_nao_leva_itens_nem_informacao_complementar(tmp_path):
    arq = gravar(tmp_path, _nfce_com_itens())
    antes = validar(arq)
    assert [o["registro"] for o in antes["ocorrencias"] if o["codigo"] == "FILHO_MODELO"] == ["C110", "C170"]
    r = validar_e_corrigir(arq, tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    i = next(n for n, x in enumerate(B) if x[0] == "C100" and x[7] == "300")
    assert B[i + 1][0] == "C190" and B[i + 2][0] not in ("C110", "C170")
    assert B[i + 1][6] == "17,00"                                            # o resumo da NFC-e continua
    m = next(x for x in r["mudancas"] if x["codigo"] == "FILHO_MODELO")
    assert m["antes"] == "C110 (1), C170 (1)"
    assert r["depois"]["erros"] == 0, [(o["codigo"], o["registro"]) for o in r["depois"]["ocorrencias"]]


def test_arquivo_ja_corrigido_nao_muda_de_novo(tmp_path):
    arq = gravar(tmp_path, _nfce_com_itens())
    validar_e_corrigir(arq, tmp_path / "c1.txt", None, None)
    r = validar_e_corrigir(tmp_path / "c1.txt", tmp_path / "c2.txt", None, None)
    assert (tmp_path / "c1.txt").read_bytes() == (tmp_path / "c2.txt").read_bytes()
    assert not r["mudancas"]
