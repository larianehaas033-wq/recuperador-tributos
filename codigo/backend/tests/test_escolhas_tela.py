"""Correções escolhidas na tela do Validar SPED para o que o programa não corrige sozinho: CST 20/70 sem redução da
base (C190_RED_BC) e CFOP trocado de UF que pede CC-e ou nota complementar. Dados fictícios."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.engine.correcao_validacao import conferir_escolhas, validar_e_corrigir  # noqa: E402
from app.engine.validador_sped import campos, ler  # noqa: E402
from test_validador_sped import EMP, _com_saida_itens, gravar, montar  # noqa: E402


def rodar(tmp_path, L, escolhas=None):
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None, escolhas)
    return r, campos(ler(tmp_path / "c.txt")[0])


def entrada_020():
    return [ln.replace("|000|1102|", "|020|1102|") if ln.startswith(("|C170|", "|C190|000|1102|")) else ln
            for ln in montar()]


def campos_txt(B):
    return ["|" + "|".join(x) + "|" for x in B]


def pend(r, codigo):
    return next(p for p in r["pendentes"] if p["codigo"] == codigo)


def test_cst_020_sem_reducao_na_entrada_oferece_as_duas_correcoes(tmp_path):
    r, _ = rodar(tmp_path, entrada_020())
    p = pend(r, "C190_RED_BC")
    assert p["acoes"] == ["cst_sem_reducao", "base_reduzida"] and p["ref"].endswith("#RED|020|1102|12.00")


def test_entrada_com_base_reduzida_informada(tmp_path):
    r, _ = rodar(tmp_path, entrada_020())
    ref = pend(r, "C190_RED_BC")["ref"]
    r, B = rodar(tmp_path, entrada_020(), {ref: {"acao": "base_reduzida", "base": "200,00"}})
    itens = [x for x in B if x[0] == "C170" and x[9] == "020"]
    assert [x[12] for x in itens] == ["133,33", "66,67"] and [x[14] for x in itens] == ["16,00", "8,00"]
    c190 = next(x for x in B if x[0] == "C190" and x[1] == "020")
    assert (c190[5], c190[6], c190[9]) == ("200,00", "24,00", "100,00")      # base, ICMS e redução
    assert next(x for x in B if x[0] == "E110")[5] == "24,00"                 # crédito do mês acompanha
    assert r["depois"]["erros"] == 0 and r["comparacao"]["erros_novos"] == 0
    assert not any(p["codigo"] == "C190_RED_BC" for p in r["pendentes"])


def test_entrada_troca_o_cst_para_00(tmp_path):
    r, _ = rodar(tmp_path, entrada_020())
    ref = pend(r, "C190_RED_BC")["ref"]
    r, B = rodar(tmp_path, entrada_020(), {ref: {"acao": "cst_sem_reducao"}})
    assert {x[9] for x in B if x[0] == "C170"} == {"000"}
    assert r["depois"]["erros"] == 0
    assert not any(p["codigo"] == "CST_CCE" for p in r["pendentes"])        # nota de terceiro: sem CC-e


def test_saida_propria_so_troca_o_cst_e_pede_cce(tmp_path):
    # nota própria com base cheia: o ICMS destacado vale; o CST vira sem redução sozinho, com desfazer e CC-e
    L = [ln.replace("|C190|000|5102|", "|C190|020|5102|") for ln in montar()]
    r, B = rodar(tmp_path, L)
    assert not any(x["codigo"] == "C190_RED_BC" for x in r["pendentes"])
    assert any(x[0] == "C190" and x[1] == "000" and x[2] == "5102" for x in B)
    auto = next(a for a in r["automaticos"] if a["codigo"] == "C190_RED_AUTO")
    assert "ICMS destacado" in auto["motivo"]
    assert next(x for x in B if x[0] == "E110")[1] == next(x for x in campos(L) if x[0] == "E110")[1]
    assert not any(x["codigo"] == "CST_CCE" for x in r["pendentes"])         # CC-e é orientação, não pendência
    cce = next(x for x in r["conferidos"] if x["codigo"] == "CST_CCE")
    assert cce["motivo"].startswith("Só informação") and "CC-e" in cce["motivo"]
    r2, B2 = rodar(tmp_path, [ln for ln in campos_txt(B)])                     # revalidar a cópia: nada volta
    assert not r2["pendentes"] or not any(x["codigo"] in ("CST_CCE", "C190_RED_BC") for x in r2["pendentes"])
    r, B = rodar(tmp_path, L, {auto["ref"]: {"acao": "desfazer"}})              # desfeito: volta para a tela
    assert pend(r, "C190_RED_BC")["acoes"] == ["cst_sem_reducao"]
    assert any(x[0] == "C190" and x[1] == "020" for x in B)


def _cfop_6949():
    proprio = f"|0150|EU|EMPRESA TESTE LTDA|1058|{EMP}||255000001|4219200||RUA C|3||CENTRO|"
    return _com_saida_itens("6949", 12, 60, part="EU", extra_0150=proprio)


def test_cfop_cce_resolvido_e_aliquota_so_informacao(tmp_path):
    r, _ = rodar(tmp_path, _cfop_6949())
    cce = pend(r, "CFOP_UF_CCE")
    assert cce["fora_do_sped"] == "CC-e"
    assert not any(p["codigo"] == "CFOP_UF_ALIQUOTA" for p in r["pendentes"])  # nota própria: vale o ICMS da nota
    assert any(p["codigo"] == "CFOP_UF_ALIQUOTA" for p in r["conferidos"])
    r, B = rodar(tmp_path, _cfop_6949(), {cce["ref"]: {"acao": "resolvido"}})
    assert not any(p["codigo"].startswith("CFOP_UF") for p in r["pendentes"])
    assert {p["codigo"] for p in r["conferidos"]} == {"CFOP_UF_CCE", "CFOP_UF_ALIQUOTA"}
    assert any(x[0] == "C190" and x[2] == "5949" for x in B)                  # a troca no SPED continua


def _cfop_6949_outro_de_sc():
    outro = "|0150|SC2|OUTRA EMPRESA DE SC LTDA|1058|11222333000181||255000002|4219200||RUA D|4||CENTRO|"
    return _com_saida_itens("6949", 12, 60, part="SC2", extra_0150=outro)


def test_manter_o_cfop_desfaz_a_troca(tmp_path):
    r, _ = rodar(tmp_path, _cfop_6949_outro_de_sc())
    ref = pend(r, "CFOP_UF_CCE")["ref"]
    r, B = rodar(tmp_path, _cfop_6949_outro_de_sc(), {ref: {"acao": "manter_cfop"}})
    assert any(x[0] == "C190" and x[2] == "6949" for x in B)
    assert not any(p["codigo"].startswith("CFOP_UF") for p in r["pendentes"])
    assert r["depois"]["erros"] == 0                                         # fica só a advertência do CFOP


def test_nota_para_o_proprio_cnpj_sempre_vira_5949(tmp_path):
    # perda/uso pelo próprio CNPJ em 6.949: "manter o CFOP" não vale (o Domínio deixa a nota fora da apuração)
    r, _ = rodar(tmp_path, _cfop_6949())
    ref = pend(r, "CFOP_UF_CCE")["ref"]
    r, B = rodar(tmp_path, _cfop_6949(), {ref: {"acao": "manter_cfop"}})
    assert any(x[0] == "C190" and x[2] == "5949" for x in B)
    assert not any(x[0] == "C190" and x[2] == "6949" for x in B)
    assert next(x for x in B if x[0] == "E110")[1] == "60,00"                 # o ICMS da nota não muda


def test_nota_propria_so_com_c190_tambem_troca_o_cfop(tmp_path):
    # cópia já corrigida (NF-e própria sem C170) que voltou com 6.949: a troca é feita no próprio C190
    _, B = rodar(tmp_path, _cfop_6949())
    copia = [ln.replace("|5949|", "|6949|") for ln in campos_txt(B)]
    assert not any(ln.startswith("|C170|") for ln in copia if "|6949|" in ln)
    r, B2 = rodar(tmp_path, copia)
    assert any(x[0] == "C190" and x[2] == "5949" for x in B2)
    assert not any(x[0] == "C190" and x[2] == "6949" for x in B2)
    assert any(m["codigo"] == "CFOP_UF" for m in r["mudancas"])
    assert next(x for x in B2 if x[0] == "E110")[1] == "60,00"
    assert r["antes"]["advertencias"] >= 1 and not any(
        o["codigo"] == "CFOP_UF" for o in r["depois"]["ocorrencias"])


def test_conferir_escolhas():
    ref = "0|1|F1|55|1|500#RED|020|1102|12.00"
    assert conferir_escolhas({ref: {"acao": "base_reduzida", "base": "200,00"}}) is None
    assert "base" in conferir_escolhas({ref: {"acao": "base_reduzida", "base": ""}})
    assert conferir_escolhas({ref: {"acao": "apagar"}}) == "Correção desconhecida."
