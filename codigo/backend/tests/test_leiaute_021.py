"""Leiaute 021 da EFD ICMS/IPI (períodos a partir de 01/2027, NT 2026.001, Guia Prático 3.2.5): IND_BENEFICIO no C197
e no E111, nota de redução de valores (COD_SIT 09 e 10) e saídas extemporâneas fora do VL_TOT_DEBITOS.
Dados fictícios."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.engine.correcao_validacao import validar_e_corrigir  # noqa: E402
from app.engine.validador_sped import campos, ler, validar  # noqa: E402
from test_validador_sped import gravar, montar  # noqa: E402


def de_2027(L):
    """O arquivo-base passado para janeiro de 2027, leiaute 021."""
    out = []
    for ln in L:
        ln = ln.replace("|0000|020|", "|0000|021|")
        for a, b in (("01112026", "01012027"), ("30112026", "31012027"), ("05112026", "05012027"),
                     ("06112026", "06012027"), ("10112026", "10012027"), ("10122026", "10022027"),
                     ("|112026|", "|012027|")):
            ln = ln.replace(a, b)
        out.append(ln)
    return out


def com(extra_c, extra_e=()):
    """Arquivo de 2027 com registros a mais no C100 de saída e no E110."""
    L = montar(extra=extra_c)
    if extra_e:
        i = next(k for k, x in enumerate(L) if x.startswith("|E110|"))
        L[i + 1:i + 1] = list(extra_e)
        L = montar_contagens(L)
    return de_2027(L)


def montar_contagens(L):
    from collections import Counter
    corpo = [x for x in L if not x.split("|")[1].startswith("9")]
    blocos = Counter(x.split("|")[1][0] for x in corpo)
    corpo = [f"|{x.split('|')[1]}|{blocos[x.split('|')[1][0]]}|" if x.split("|")[1].endswith("990") else x for x in corpo]
    regs = [x.split("|")[1] for x in corpo] + ["9001", "9900", "9990", "9999"]
    ordem = sorted(dict.fromkeys(regs))
    c = Counter(x.split("|")[1] for x in corpo)
    c.update({"9001": 1, "9990": 1, "9999": 1})
    c["9900"] = len(ordem)
    out = corpo + ["|9001|0|"] + [f"|9900|{r}|{c[r]}|" for r in ordem]
    out.append(f"|9990|{len(ordem) + 3}|")
    out.append(f"|9999|{len(out) + 1}|")
    return out


def codigos(r, grav="ERRO"):
    return [o["codigo"] for o in r["ocorrencias"] if o["gravidade"] == grav]


def test_arquivo_de_2027_certo_nao_tem_erro(tmp_path):
    L = com(["|C195|OBS1||", "|C197|SC10000099||P1|0|0|0|0,00|0|"], ["|E111|SC020012|AJUSTE TESTE|0,00|0|"])
    L.insert(next(k for k, x in enumerate(L) if x.startswith("|0990|")), "|0460|OBS1|OBSERVACAO TESTE|")
    L = montar_contagens(L)
    r = validar(gravar(tmp_path, L))
    assert r["erros"] == 0, [(o["codigo"], o["registro"], o["valor"]) for o in r["ocorrencias"] if o["gravidade"] == "ERRO"]


def test_campos_do_020_em_arquivo_de_2027_dao_erro(tmp_path):
    L = com([], ["|E111|SC020012|AJUSTE TESTE|0,00|"])
    r = validar(gravar(tmp_path, L))
    assert "CAMPOS_QTD" in codigos(r)
    assert any("leiaute 021" in str(o.get("mensagem") or o.get("descricao") or o) for o in r["ocorrencias"] if o["codigo"] == "CAMPOS_QTD")


def test_ind_beneficio_invalido_ou_faltando(tmp_path):
    r = validar(gravar(tmp_path, com([], ["|E111|SC020012|AJUSTE TESTE|0,00|7|"])))
    assert "IND_BENEFICIO" in codigos(r)
    r = validar(gravar(tmp_path, com([], ["|E111|SC020012|AJUSTE TESTE|0,00||"])))
    assert "IND_BENEFICIO_FALTA" in codigos(r)


def test_arquivo_de_2026_continua_igual(tmp_path):
    L = montar(extra=[]); i = next(k for k, x in enumerate(L) if x.startswith("|E110|"))
    L.insert(i + 1, "|E111|SC020012|AJUSTE TESTE|0,00|")
    L = montar_contagens(L)
    r = validar(gravar(tmp_path, L))
    assert r["erros"] == 0, codigos(r)


def test_correcao_nao_corta_o_ind_beneficio_e_marca_o_simples(tmp_path):
    L = com(["|C195|OBS1||", "|C197|SC10000099||P1|0|0|0|0,00|"], ["|E111|SC020012|AJUSTE TESTE|0,00|"])
    L.insert(next(k for k, x in enumerate(L) if x.startswith("|0990|")), "|0460|OBS1|OBSERVACAO TESTE|")
    L = montar_contagens(L)
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    c197 = next(x for x in B if x[0] == "C197")
    e111 = next(x for x in B if x[0] == "E111")
    assert len(c197) == 9 and c197[8] == "0"                     # crédito do Simples: não é benefício
    assert len(e111) == 5 and e111[4] == ""                       # o programa não escolhe: fica para ela
    assert any(p["codigo"] == "IND_BENEFICIO" and p["valor"] == "SC020012" for p in r["pendentes"])


def test_arquivo_de_2027_com_versao_020_ganha_o_campo(tmp_path):
    L = [x.replace("|0000|021|", "|0000|020|") for x in com([], ["|E111|SC020012|AJUSTE TESTE|0,00|"])]
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    assert B[0][1] == "021"
    assert len(next(x for x in B if x[0] == "E111")) == 5


def test_nota_de_reducao_sem_c190_e_sentido(tmp_path):
    # COD_SIT 10 de terceiro (IND_EMIT 1) é saída; sem C190 não é erro (Exceção 12)
    ch = next(x for x in montar() if x.startswith("|C100|0|1|")).split("|")[9]
    nota = f"|C100|1|1|F1|55|10|1|900|{ch}|20012027||||||||||||||||||||"
    L = de_2027(montar(extra=[nota]))
    r = validar(gravar(tmp_path, L))
    assert not any(o["codigo"] == "C100_SEM_C190" and o.get("nota") == "900" for o in r["ocorrencias"])
    assert not any(o["codigo"] == "C100_SIT_REDUCAO_IND" for o in r["ocorrencias"])
    errado = nota.replace("|C100|1|1|", "|C100|0|1|")
    r = validar(gravar(tmp_path, de_2027(montar(extra=[errado]))))
    assert "C100_SIT_REDUCAO_IND" in codigos(r)
    r = validar(gravar(tmp_path, montar(extra=[nota.replace("20012027", "20112026")])))
    assert "C100_SIT_2027" in codigos(r)


def test_saida_extemporanea_fica_fora_dos_debitos(tmp_path):
    L = [x.replace("|C100|1|0|F1|55|00|", "|C100|1|0|F1|55|01|") for x in montar()]
    r = validar(gravar(tmp_path, L))
    assert "E110_DEBITOS" in codigos(r) + codigos(r, "ADVERTÊNCIA")             # E110 ainda soma os 85,00
    r2 = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    e110 = next(x for x in campos(ler(tmp_path / "c.txt")[0]) if x[0] == "E110")
    assert e110[1] == "0,00"
