"""Pré-validador no padrão do PVA e correção automática (Guia Prático da EFD ICMS/IPI, leiaute 020).
Arquivo montado aqui com dados fictícios (CNPJs inventados com dígito verificador válido)."""
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine.correcao_validacao import validar_e_corrigir  # noqa: E402
from app.engine.validador_sped import campos, chave_ok, cnpj_ok, cpf_ok, ler, validar  # noqa: E402

EMP, FORN = "74111222000118", "99888777000100"


def chave(cnpj, mod, serie, num, cod):
    b = f"42{'2611'}{cnpj}{mod}{serie:03d}{num:09d}1{cod:08d}"
    pesos = [2, 3, 4, 5, 6, 7, 8, 9]
    s = sum(int(d) * pesos[i % 8] for i, d in enumerate(reversed(b)))
    dv = 11 - s % 11
    return b + str(0 if dv >= 10 else dv)


K_ENT, K_SAI = chave(FORN, "55", 1, 500, 1), chave(EMP, "55", 1, 100, 2)


def montar(extra=(), ini="01112026", fim="30112026"):
    L = [
        f"|0000|020|0|{ini}|{fim}|EMPRESA TESTE LTDA|74111222000118||SC|255000001|4219200|||A|1|",
        "|0001|0|",
        "|0150|F1|FORNECEDOR TESTE|1058|99888777000100||251000002|4202008||RUA A|1||CENTRO|",
        "|0190|UN|UNIDADE|",
        "|0190|CX|CAIXA|",
        "|0200|P1|ARROZ 5KG|||UN|00|10063021||||||",
        "|0220|CX|10||",
        "|0200|P2|FEIJAO 1KG|||UN|00|07133319||||||",
        "|0990|8|",
        "|B001|1|", "|B990|2|",
        "|C001|0|",
        f"|C100|0|1|F1|55|00|1|500|{K_ENT}|05112026|06112026|300,00|1|0|0|300,00|9|0|0|0|300,00|36,00|0|0|0|0|0|0|0|",
        "|C170|1|P1||2|CX|200,00|0|0|000|1102||200,00|12,00|24,00|0|0|0|0|||0|0|0||0|0|0|0|0||0|0|0|0|0||0|",
        "|C170|2|P2||10|UN|100,00|0|0|000|1102||100,00|12,00|12,00|0|0|0|0|||0|0|0||0|0|0|0|0||0|0|0|0|0||0|",
        "|C190|000|1102|12,00|300,00|300,00|36,00|0|0|0|0||",
        f"|C100|1|0|F1|55|00|1|100|{K_SAI}|10112026|10112026|500,00|0|0|0|500,00|9|0|0|0|500,00|85,00|0|0|0|0|0|0|0|",
        "|C190|000|5102|17,00|500,00|500,00|85,00|0|0|0|0||",
        *extra,
        "|C990|7|",
        "|D001|1|", "|D990|2|",
        "|E001|0|", "|E100|01112026|30112026|",
        "|E110|85,00|0|0|0|36,00|0|0|0|0|49,00|0|49,00|0|0|",
        "|E116|000|49,00|10122026|144910111|||||112026|",
        "|E990|5|",
        "|G001|1|", "|G990|2|", "|H001|1|", "|H990|2|", "|K001|1|", "|K990|2|", "|1001|1|", "|1990|2|",
        "|9001|0|",
    ]
    from collections import Counter as _C
    blocos = _C(x.split("|")[1][0] for x in L)
    L = [f"|{x.split('|')[1]}|{blocos[x.split('|')[1][0]]}|" if x.split("|")[1].endswith("990") else x for x in L]
    regs = [x.split("|")[1] for x in L] + ["9001", "9900", "9990", "9999"]
    ordem = sorted(dict.fromkeys(regs))
    from collections import Counter
    c = Counter(x.split("|")[1] for x in L)
    c.update({"9990": 1, "9999": 1})
    c["9900"] = len(ordem)
    L += [f"|9900|{r}|{c[r]}|" for r in ordem]
    L.append(f"|9990|{len(ordem) + 3}|")
    L.append(f"|9999|{len(L) + 1}|")
    return L


def gravar(tmp, linhas, nome="efd.txt"):
    p = tmp / nome
    p.write_text("\r\n".join(linhas) + "\r\n", encoding="latin-1")
    return p


def test_digitos_verificadores():
    assert cnpj_ok(EMP) and cnpj_ok(FORN) and not cnpj_ok("74111222000133")
    assert cpf_ok("52998224725") and not cpf_ok("52998224724")
    assert chave_ok(K_ENT) and not chave_ok(K_ENT[:-1] + str((int(K_ENT[-1]) + 1) % 10))


def test_arquivo_certo_nao_tem_erro(tmp_path):
    r = validar(gravar(tmp_path, montar()))
    assert r["erros"] == 0, [(o["codigo"], o["linha"], o["valor"]) for o in r["ocorrencias"]]


def test_erros_plantados_sao_achados_e_corrigidos(tmp_path):
    L = montar()
    troca = {
        "|0150|F1|FORNECEDOR TESTE|1058|99888777000100||251000002|4202008|":
            "|0150|F1|FORNECEDOR TESTE|1058|99888777000100||251000002|9999999|",          # município fora do IBGE
        "|C170|1|P1||2|CX|200,00|0|0|000|1102||200,00|12,00|24,00|": "|C170|1|P1||2|CX|200,00|0|0|000|5102||200,00|12,00|34,00|",
        f"|C100|1|0|F1|55|00|1|100|{K_SAI}|10112026|": f"|C100|1|0|F1|55|00|1|100|{K_SAI}|10/11/2026|",
        "|E110|85,00|0|0|0|36,00|0|0|0|0|49,00|": "|E110|85,00|0|0|0|36,00|0|0|0|0|1.049,00|",
    }
    L = [next((ln.replace(a, b) for a, b in troca.items() if ln.startswith(a)), ln) for ln in L]
    L.insert(4, "|0190|KG|QUILO|")                                                    # unidade sem uso
    L = [ln.replace("|9999|", "|9999|1") if ln.startswith("|9999|") else ln for ln in L]  # contagem errada
    arq = gravar(tmp_path, L)
    antes = validar(arq)
    cods = {o["codigo"] for o in antes["ocorrencias"] if o["gravidade"] == "ERRO"}
    assert {"0150_COD_MUN", "CFOP_DIRECAO", "C190_SOMA_C170", "FORMATO_DATA", "FORMATO_NUMERO", "0190_NAO_USADO",
            "CONTAGEM"} <= cods, cods
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE participantes_xml (cnpj TEXT PRIMARY KEY, nome, ie, cod_mun, uf, endereco, numero, "
                "complemento, bairro)")
    con.execute("INSERT INTO participantes_xml VALUES (?,?,?,?,?,?,?,?,?)", (FORN, "F", "", "4202008", "SC", "", "", "", ""))
    r = validar_e_corrigir(arq, tmp_path / "corrigido.txt", con, None)
    assert r["depois"]["erros"] == 0, [(o["codigo"], o["valor"]) for o in r["depois"]["ocorrencias"] if o["gravidade"] == "ERRO"]
    assert r["comparacao"]["erros_novos"] == 0
    B = campos(ler(tmp_path / "corrigido.txt")[0])
    item1 = next(x for x in B if x[0] == "C170" and x[1] == "1")
    assert item1[10] == "1102"                                  # CFOP de entrada pelo espelho
    c190 = next(x for x in B if x[0] == "C190" and x[2] == "1102")
    assert c190[6] == "46,00"                                   # C190 acompanha o crédito do item (24 -> 34)
    e110 = next(x for x in B if x[0] == "E110")
    assert e110[5] == "46,00" and e110[10] == "39,00" and e110[12] == "39,00"   # créditos, saldo e a recolher
    assert next(x for x in B if x[0] == "E116")[2] == "39,00"
    assert next(x for x in B if x[0] == "0150")[7] == "4202008"
    assert not any(x[0] == "0190" and x[1] == "KG" for x in B)


def test_sem_dado_para_corrigir_fica_pendente(tmp_path):
    L = [ln.replace(K_SAI, "") if ln.startswith("|C100|1|0|") else ln for ln in montar()]   # nota própria sem chave
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    assert any(p["codigo"] == "C100_CHAVE_DV" for p in r["pendentes"])
    assert r["comparacao"]["erros_novos"] == 0


def test_cadastro_repetido_mantem_as_conversoes(tmp_path):
    L = montar()
    i = next(n for n, ln in enumerate(L) if ln.startswith("|0200|P1|"))
    L.insert(i + 1, L[i])                       # 0200 repetido igual, antes do 0220 do primeiro
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    assert sum(x[0] == "0200" and x[1] == "P1" for x in B) == 1
    assert any(x[0] == "0220" and x[1] == "CX" for x in B)
    assert r["depois"]["erros"] == 0


def test_advertencias_com_correcao_unica(tmp_path):
    outro = "11444777000161"                     # outro fornecedor, cadastrado no 0150
    L = montar()
    L.insert(3, f"|0150|F2|OUTRO FORNECEDOR|1058|{outro}||251000003|4202008||RUA B|2||CENTRO|")
    L = [ln.replace(f"|C100|0|1|F1|55|00|1|500|{K_ENT}|", f"|C100|0|1|F2|55|00|1|500|{K_ENT}|")          # participante errado
         .replace("|C190|000|5102|17,00|500,00|", "|C190|000|5102|17,00|498,00|") for ln in L]            # VL_OPR a menos
    # o F1 deixa de ser usado e o F2 passa a ser usado: ficam os dois no cadastro
    arq = gravar(tmp_path, L)
    antes = validar(arq)
    advs = {o["codigo"] for o in antes["ocorrencias"] if o["gravidade"] != "ERRO"}
    assert {"C100_CHAVE_PART", "C100_VL_DOC_C190"} <= advs, advs
    r = validar_e_corrigir(arq, tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    assert next(x for x in B if x[0] == "C100" and x[7] == "500")[3] == "F1"
    assert next(x for x in B if x[0] == "C190" and x[2] == "5102")[4] == "500,00"
    assert r["depois"]["erros"] == 0 and r["depois"]["advertencias"] == 0, r["depois"]["resumo"]


def test_csosn_do_simples_na_entrada_vira_cst_90(tmp_path):
    # fornecedor do Simples: item com CSOSN 101 (crédito do Simples vai por ajuste, sem ICMS no item)
    L = [ln.replace("|C170|2|P2||10|UN|100,00|0|0|000|1102||100,00|12,00|12,00|",
                    "|C170|2|P2||10|UN|100,00|0|0|101|1102||0|0|0|") for ln in montar()]
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    item = next(x for x in B if x[0] == "C170" and x[2] == "P2")
    assert item[9] == "090"
    assert not any(x[0] == "C190" and x[1] == "101" for x in B)
    assert not any(o["codigo"] == "CST_INVALIDO" for o in r["depois"]["ocorrencias"])
    assert r["comparacao"]["erros_novos"] == 0


def test_erro_sem_regra_aparece_para_corrigir_no_sistema(tmp_path):
    # CST com origem 9 não existe e não é CSOSN: o programa não adivinha, mas lista para corrigir
    L = [ln.replace("|C170|2|P2||10|UN|100,00|0|0|000|", "|C170|2|P2||10|UN|100,00|0|0|999|") for ln in montar()]
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    assert any(o["codigo"] == "CST_INVALIDO" for o in r["depois"]["ocorrencias"])
    assert any(p["codigo"] == "CST_INVALIDO" for p in r["pendentes"])


# ---------------------------------------------------------------- CFOP trocado de UF (dados fictícios)
OUTRA_UF = "11222333000181"                     # participante de outra UF (PR), CNPJ fictício


def _com_saida_itens(cfop, aliq, icms, part="F1", extra_0150=None):
    """Arquivo-base com a nota de saída própria detalhada por item (C170), CFOP e alíquota escolhidos."""
    vl_icms = f"{icms:.2f}".replace(".", ",")
    al = f"{aliq:.2f}".replace(".", ",")
    L = []
    for ln in montar():
        if ln.startswith("|C100|1|0|F1|"):
            ln = ln.replace("|C100|1|0|F1|", f"|C100|1|0|{part}|").replace("|500,00|85,00|", f"|500,00|{vl_icms}|")
            L.append(ln)
            L.append(f"|C170|1|P1||5|UN|500,00|0|0|000|{cfop}||500,00|{al}|{vl_icms}|0|0|0|0|||0|0|0||0|0|0|0|0||0|0|0|0|0||0|")
            continue
        if ln.startswith("|C190|000|5102|"):
            ln = f"|C190|000|{cfop}|{al}|500,00|500,00|{vl_icms}|0|0|0|0||"
        if ln.startswith("|E110|"):
            ln = ln.replace("|E110|85,00|", f"|E110|{vl_icms}|")
        L.append(ln)
    if extra_0150:
        L.insert(3, extra_0150)
    return L


def _cfop_uf(r):
    return [o for o in r["ocorrencias"] if o["codigo"] == "CFOP_UF"]


def test_cfop_interestadual_para_participante_da_mesma_uf_vira_interno(tmp_path):
    # nota própria com 6.949 para participante de SC (como a nota para o próprio CNPJ), a 12%
    proprio = f"|0150|EU|EMPRESA TESTE LTDA|1058|{EMP}||255000001|4219200||RUA C|3||CENTRO|"
    L = _com_saida_itens("6949", 12, 60, part="EU", extra_0150=proprio)
    arq = gravar(tmp_path, L)
    assert _cfop_uf(validar(arq))
    r = validar_e_corrigir(arq, tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    assert not any(x[0] == "C170" and x[10] in ("5949", "6949") for x in B)   # NF-e própria vai só com o C190
    assert any(x[0] == "C190" and x[2] == "5949" for x in B) and not any(x[0] == "C190" and x[2] == "6949" for x in B)
    m = next(x for x in r["mudancas"] if x["codigo"] == "CFOP_UF")
    assert (m["antes"], m["depois"]) == ("6949", "5949")         # relatório mostra o CFOP antigo e o novo
    cce = next(p for p in r["pendentes"] if p["codigo"] == "CFOP_UF_CCE")
    assert cce["valor"] == "6949 -> 5949" and "CC-e" in cce["motivo"]
    al = next(p for p in r["conferidos"] if p["codigo"] == "CFOP_UF_ALIQUOTA")    # nota própria: só informação
    assert "12,00%" in al["valor"] and "a menor" in al["motivo"]
    assert not any(p["codigo"] == "CFOP_UF_ALIQUOTA" for p in r["pendentes"])   # alíquota interestadual em operação interna
    assert not _cfop_uf(r["depois"])
    assert r["depois"]["erros"] == 0 and r["comparacao"]["erros_novos"] == 0
    assert next(x for x in B if x[0] == "E110")[1] == "60,00"     # o imposto não muda: só o CFOP


def test_cfop_de_entrada_de_terceiro_segue_a_uf_do_fornecedor(tmp_path):
    L = [ln.replace("|000|1102|", "|000|2102|") if ln.startswith(("|C170|", "|C190|000|1102|")) else ln
         for ln in montar()]
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    assert {x[10] for x in B if x[0] == "C170"} == {"1102"}
    assert any(x[0] == "C190" and x[2] == "1102" for x in B)
    assert not any(p["codigo"] == "CFOP_UF_CCE" for p in r["pendentes"])   # nota de terceiro: sem CC-e
    assert not _cfop_uf(r["depois"]) and r["comparacao"]["erros_novos"] == 0


def test_venda_interna_a_consumidor_de_outra_uf_nao_e_trocada(tmp_path):
    # sem IE: pode ser venda presencial, que é interna (5.xxx) e está certa
    cons = f"|0150|C1|CLIENTE DE FORA|1058|{OUTRA_UF}|||4106902||RUA D|4||CENTRO|"
    L = _com_saida_itens("5102", 17, 85, part="C1", extra_0150=cons)
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    assert next(x for x in B if x[0] == "C190" and x[2][0] in "56")[2] == "5102"
    assert any(p["codigo"] == "CFOP_UF" and "sem IE" in p["valor"] for p in r["pendentes"])
    assert not any(m["codigo"] == "CFOP_UF" for m in r["mudancas"])


def test_venda_interna_a_contribuinte_de_outra_uf_vira_interestadual(tmp_path):
    cli = f"|0150|C2|CLIENTE CONTRIBUINTE|1058|{OUTRA_UF}||9012345678|4106902||RUA E|5||CENTRO|"
    L = _com_saida_itens("5102", 17, 85, part="C2", extra_0150=cli)
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    B = campos(ler(tmp_path / "c.txt")[0])
    assert any(x[0] == "C190" and x[2] == "6102" for x in B)
    assert any(p["codigo"] == "CFOP_UF_CCE" and p["valor"] == "5102 -> 6102" for p in r["pendentes"])
    assert any(p["codigo"] == "CFOP_UF_ALIQUOTA" and "a maior" in p["motivo"] for p in r["conferidos"])
    assert not _cfop_uf(r["depois"]) and r["comparacao"]["erros_novos"] == 0


def test_cfop_sem_par_nao_e_trocado(tmp_path):
    cli = f"|0150|C2|CLIENTE CONTRIBUINTE|1058|{OUTRA_UF}||9012345678|4106902||RUA E|5||CENTRO|"
    L = _com_saida_itens("5927", 0, 0, part="C2", extra_0150=cli)
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", None, None)
    assert not any(m["codigo"] == "CFOP_UF" for m in r["mudancas"])
    assert any(p["codigo"] == "CFOP_UF" and "par" in p["valor"] for p in r["pendentes"])
