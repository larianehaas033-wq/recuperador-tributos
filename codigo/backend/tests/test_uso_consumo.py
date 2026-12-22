"""Triagem de uso e consumo no Validar SPED: lista curta pelo fornecedor, confirmação item a item, desfazer também na
cópia corrigida. Dados fictícios."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402

from app import config  # noqa: E402
from app.engine import uso_consumo as uc  # noqa: E402
from app.engine.correcao_validacao import conferir_escolhas, validar_e_corrigir  # noqa: E402
from app.engine.validador_sped import campos, ler  # noqa: E402
from test_validador_sped import FORN, chave, gravar, montar  # noqa: E402

PROD = {"E1": ("SACOLA", "39232190"), "E2": ("BOBINA", "39232190"), "E3": ("ETIQUETA", "48211000"),
        "E4": ("CAIXA KRAFT", "48191000"), "E5": ("BALAO", "95059000")}


@pytest.fixture(autouse=True)
def _dados(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "dados")


def arquivo(itens, cfops=("1556", "1556", "1556", "1102", "1102"), extra=()):
    """Nota 501 do fornecedor com os itens E1..E5 (10,00 cada, 12%), além da nota 500 (arroz e feijão, 1.102)."""
    n = len(itens)
    k = chave(FORN, "55", 1, 501, 3)
    v, i = f"{n * 10},00", f"{n * 1.2:.2f}".replace(".", ",")
    nota = [f"|C100|0|1|F1|55|00|1|501|{k}|07112026|07112026|{v}|1|0|0|{v}|9|0|0|0|{v}|{i}|0|0|0|0|0|0|0|"]
    nota += [f"|C170|{j}|{c}||1|UN|10,00|0|0|000|{cfops[j - 1]}||10,00|12,00|1,20|0|0|0|0|||0|0|0||0|0|0|0|0||0|0|0|0|0||0|"
             for j, c in enumerate(itens, 1)]
    L = montar(extra=nota + list(extra))
    pos = next(j for j, x in enumerate(L) if x.startswith("|0990|"))
    return L[:pos] + [f"|0200|{c}|{PROD[c][0]}|||UN|00|{PROD[c][1]}||||||" for c in itens] + L[pos:]


def rodar(tmp_path, L, escolhas=None):
    escolhas = escolhas or {}
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None, escolhas)
    return r, campos(ler(tmp_path / "c.txt")[0]), uc.analisar(*r["linhas"], escolhas)


def credito(B):
    return next(x for x in B if x[0] == "E110")[5]


def escolher(linhas, acao="uso_consumo"):
    return {ref: dict(acao=acao, doc=x["doc"]) for x in linhas for ref in x["refs"]}


def test_sem_historico_do_fornecedor_nao_sugere_nada(tmp_path):
    _, _, q = rodar(tmp_path, arquivo(["E1", "E2"], ("1102", "1102")))      # embalagem, mas sem sinal do fornecedor
    assert q["suspeitos"] == [] and q["credito"] == []


def test_fornecedor_habitual_sugere_so_o_que_nao_foi_vendido(tmp_path):
    itens = ["E1", "E2", "E3", "E4", "E5"]
    _, _, q = rodar(tmp_path, arquivo(itens))
    assert {x["cod"] for x in q["credito"]} == {"E1", "E2", "E3"}            # já em 1.556, mas com crédito
    # 3 em uso contra 4 em revenda (E4, E5, arroz e feijão): só o produto típico entra
    assert [x["cod"] for x in q["suspeitos"]] == ["E4"] and q["suspeitos"][0]["forca"] == 1
    # arroz, feijão e a caixa vendidos no mês (a venda não conta contra o fornecedor, e tira a caixa da lista)
    k = chave("74111222000118", "65", 1, 9, 5)
    venda = [f"|C100|1|0||65|00|1|9|{k}|10112026|10112026|30,00|0|0|0|30,00|9|0|0|0|30,00|5,10|0|0|0|0|0|0|0|"]
    venda += [f"|C170|{j}|{c}||1|UN|10,00|0|0|000|5102||10,00|17,00|1,70|0|0|0|0|||0|0|0||0|0|0|0|0||0|0|0|0|0||0|"
              for j, c in enumerate(("P1", "P2", "E4"), 1)]
    venda += ["|C190|000|5102|17,00|30,00|30,00|5,10|0|0|0|0||"]
    _, _, q = rodar(tmp_path, arquivo(itens, extra=venda))
    assert [(x["cod"], x["forca"]) for x in q["suspeitos"]] == [("E5", 2)] and q["tem_vendas"]


def test_confirmar_troca_cfop_e_cst_e_tira_o_credito(tmp_path):
    L = arquivo(["E1", "E2", "E3", "E4"])
    r, B, q = rodar(tmp_path, L)
    assert credito(B) == "40,80" and not any(m["codigo"] == "USO_CONSUMO" for m in r["mudancas"])   # nada sozinho
    e = escolher(q["suspeitos"] + q["credito"])
    assert conferir_escolhas(e) is None
    r, B, q = rodar(tmp_path, L, e)
    novos = [x for x in B if x[0] == "C170" and x[2].startswith("E")]
    assert {(x[9], x[10], x[12], x[14]) for x in novos} == {("090", "1556", "0", "0")}
    c190 = next(x for x in B if x[0] == "C190" and x[2] == "1556")
    assert (c190[1], c190[4], c190[5], c190[6]) == ("090", "40,00", "0,00", "0,00")
    assert credito(B) == "36,00" and r["depois"]["erros"] == 0 and r["comparacao"]["erros_novos"] == 0
    assert q["suspeitos"] == q["credito"] == [] and q["totais"]["credito_tirado"] == 4.8
    # a cópia corrigida pode ser validada de novo e a decisão desfeita: volta CFOP, CST, base e crédito
    copia = ["|" + "|".join(x) + "|" for x in B]
    r, B, _ = rodar(tmp_path, copia, {k: dict(v, acao="revenda") for k, v in e.items()})
    novos = [x for x in B if x[0] == "C170" and x[2].startswith("E")]
    assert {(x[9], x[10], x[12], x[14]) for x in novos} == {("000", "1102", "10,00", "1,20")}
    assert credito(B) == "40,80" and r["depois"]["erros"] == 0


def test_compra_com_st_vira_1407_cst_60(tmp_path):
    L = [ln.replace("|0|0|000|1403||10,00|12,00|1,20|", "|0|0|060|1403||0|0|0|")
         for ln in arquivo(["E1"], ("1403",))]
    ref = uc.chave_escolha("0|1|F1|55|1|501", "E1")
    r, B, _ = rodar(tmp_path, L, {ref: dict(acao="uso_consumo", doc=FORN)})
    assert next(x for x in B if x[0] == "C170" and x[2] == "E1")[9:11] == ["060", "1407"]
    assert r["depois"]["erros"] == 0


def test_nota_de_outro_fornecedor_com_o_mesmo_numero_nao_muda(tmp_path):
    ref = uc.chave_escolha("0|1|F1|55|1|501", "E1")
    r, _, _ = rodar(tmp_path, arquivo(["E1"], ("1102",)), {ref: dict(acao="uso_consumo", doc="11222333000181")})
    assert not any(m["codigo"] == "USO_CONSUMO" for m in r["mudancas"])


def test_memoria_revenda_nao_volta_e_uso_volta_no_mes_seguinte(tmp_path):
    L = arquivo(["E1", "E5"], ("1102", "1102"))
    marca = {f"UCF#{FORN}": dict(acao="fornecedor_uso")}
    assert conferir_escolhas(marca) is None
    _, _, q = rodar(tmp_path, L, marca)
    assert {"E1", "E5"} <= {x["cod"] for x in q["suspeitos"]}                # fornecedor marcado na tela
    x1, x5 = (next(x for x in q["suspeitos"] if x["cod"] == c) for c in ("E1", "E5"))
    rodar(tmp_path, L, {**escolher([x1]), **escolher([x5], "revenda")})
    dez = [ln.replace("112026|", "122026|").replace("|30122026|", "|31122026|") for ln in L]
    r, _, q = rodar(tmp_path, dez)
    cods = {x["cod"]: x for x in q["suspeitos"]}
    assert cods["E1"]["forca"] == 5 and "11/2026" in cods["E1"]["motivo"] and "E5" not in cods
    assert not any(m["codigo"] == "USO_CONSUMO" for m in r["mudancas"])      # volta como sugestão, nunca sozinho
    _, _, q = rodar(tmp_path, dez, {f"UCF#{FORN}": dict(acao="fornecedor_nao")})
    assert {x["cod"] for x in q["suspeitos"]} == {"E1"}                      # só o que a pessoa já confirmou


def test_escolha_desconhecida():
    assert conferir_escolhas({"UCF#x": {"acao": "fornecedor_uso"}})
    assert conferir_escolhas({"0|1|F1|55|1|501#UC|E1": {"acao": "uso_consumo"}})       # falta o fornecedor


def test_ajuste_tirado_na_tela_nao_volta(tmp_path, monkeypatch):
    from app import main
    lote = config.DATA_DIR / "uploads" / "val-0000000a"
    lote.mkdir(parents=True)
    gravar(lote, arquivo(["E1", "E2", "E3", "E4"]))
    main.db.init()
    nada = lambda *a: None  # noqa: E731
    o = main._validar_sped(lote, "efd.txt", True, {}, nada)
    e = escolher(o["uso_consumo"]["credito"])
    main._validar_sped(lote, "efd.txt", True, e, nada, da_tela=True)
    o = main._validar_sped(lote, "efd.txt", True, {}, nada)                  # sobe de novo: volta
    assert o["escolhas_lembradas"] == 3 and len(o["uso_consumo"]["decididos"]) == 3
    o = main._validar_sped(lote, "efd.txt", True, {}, nada, da_tela=True)    # tirado na tela: não volta
    assert not o["escolhas"] and not o["uso_consumo"]["decididos"]
    assert main._validar_sped(lote, "efd.txt", True, {}, nada)["escolhas_lembradas"] == 0
