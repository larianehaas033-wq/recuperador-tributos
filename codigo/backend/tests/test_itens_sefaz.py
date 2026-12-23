"""Itens das compras iguais aos da nota da SEFAZ e compra do mês anterior que entra sozinha. Dados fictícios."""
from app import db
from app.engine import itens_sefaz as its
from app.engine import sefaz_sped as sf
from app.engine.correcao_validacao import conferir_escolhas, gerar_excel, itens_da_nota, ref_nota
from tests.test_sefaz_sped import base, e110, it, linhas_de, nota  # noqa: F401
from tests.test_validador_sped import EMP, FORN, K_ENT, chave, montar

MANTER = {"PRODUTOS#" + K_ENT: dict(acao="manter")}


def cad(B):
    return {x[1]: x for x in B if x[0] == "0200"}


def _outra(xml, itens, **k):
    """Refaz a nota de entrada na SEFAZ com outros itens (o banco começa vazio: importa na primeira rodada)."""
    xml("ent", K_ENT, FORN, EMP, "2026-11-05", itens, **k)


def _farinha(**k):
    return dict(it(100, cod="77", desc="FARINHA DE TRIGO 1KG", ncm="11010010"), qtd=10, **k)


def test_produto_errado_passa_para_o_da_nota(base, tmp_path):
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), _farinha()])
    q, B, r = rodar()
    n, c = nota(B, K_ENT), cad(B)
    novo = f"{FORN[:8]}-77"
    assert n[2][2] == novo and n[2][3] == "FARINHA DE TRIGO 1KG" and n[1][2] == "P1" and n[1][3] == "ARROZ 5KG"
    assert c[novo][2] == "FARINHA DE TRIGO 1KG" and c[novo][7] == "11010010" and "P2" not in c
    assert e110(B) == ("85,00", "36,00", "49,00") and r["depois"]["erros"] == 0
    p = q["produtos"]
    assert p["produto"]["itens"] == 1 and p["notas"][0]["itens"][0]["descr"] == "FEIJAO 1KG"
    assert [(x["xcod"], x["cod_sped"], x["outro"]) for x in p["cliente"]] == [("77", "P2", True)]
    from openpyxl import load_workbook
    wb = load_workbook(gerar_excel(r, "x.txt", tmp_path))
    assert "Produtos para o cliente" in wb.sheetnames and "Itens iguais à SEFAZ" in wb.sheetnames
    # a cópia corrigida, validada de novo, sai igual e com a mesma lista
    q2, B2, _ = rodar(linhas=linhas_de(B))
    assert B2 == B and q2["produtos"]["notas"] == p["notas"]
    # desfazer funciona no original e na cópia, e fica lembrado
    assert conferir_escolhas(MANTER) is None and conferir_escolhas({"PRODUTOS#1": dict(acao="manter")})
    for L in (None, linhas_de(B), linhas_de(B)):
        _, B3, r = rodar(MANTER, linhas=L)
        assert nota(B3, K_ENT)[2][2] == "P2" and novo not in cad(B3) and cad(B3)["P2"][2] == "FEIJAO 1KG" and r["depois"]["erros"] == 0
    assert its.lembradas(EMP, "2026-11") == MANTER
    assert nota(rodar(linhas=linhas_de(B))[1], K_ENT)[2][2] == novo               # e refazer também


def test_ncm_segue_a_nota_e_o_inventario_nao_muda(base):
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), dict(it(100, cod="P2", desc="FEIJAO 1KG", ncm="07133399"), qtd=10)])
    q, B, _ = rodar()
    assert nota(B, K_ENT)[2][2] == "P2" and cad(B)["P2"][7] == "07133399" and q["produtos"]["ncm"]["itens"] == 1
    _, B2, _ = rodar(linhas=linhas_de(B))
    assert B2 == B
    assert cad(rodar(MANTER, linhas=linhas_de(B))[1])["P2"][7] == "07133319"


def test_produto_de_inventario_mantem_o_cadastro():
    L = [["0200", "P2"], ["H010", "P1", "UN"], ["K200", "30112026"], ["1105", "x"]]
    assert "P1" in its.ItensSefaz._fixos(L) and "P2" not in its.ItensSefaz._fixos(L)


def test_quantidade_valor_e_unidade_da_nota(base):
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), dict(it(100, cod="P2", desc="FEIJAO 1KG", ncm="07133319"), qtd=10)])
    L = [x.replace("|C170|2|P2||10|UN|100,00|", "|C170|2|P2||9|UN|97,00|") for x in montar()]
    q, B, r = rodar(linhas=L)
    n = nota(B, K_ENT)[2]
    assert (n[4], n[5], n[6]) == ("10", "UN", "100,00") and q["produtos"]["valor"]["itens"] == 1 and r["depois"]["erros"] == 0
    # unidade que não é a do cadastro: ganha a conversão; a que contraria a do cadastro (UN para uma caixa) fica
    pasta = [x.replace("|0200|P2|FEIJAO 1KG|||UN|", "|0200|P2|FEIJAO 1KG|||PC|").replace("|P2||10|UN|", "|P2||10|PC|") for x in montar()]
    pasta.insert(next(i for i, x in enumerate(pasta) if x.startswith("|0190|")), "|0190|PC|PECA|")
    q, B, r = rodar(linhas=pasta)
    i = next(i for i, x in enumerate(B) if x[:2] == ["0200", "P2"])
    assert nota(B, K_ENT)[2][5] == "UN" and B[i + 1][:3] == ["0220", "UN", "1"] and r["depois"]["erros"] == 0
    assert nota(B, K_ENT)[1][5] == "CX" and q["produtos"]["unidade_mantida"] == 1


def test_uso_e_consumo_olha_o_produto_certo(base):
    """A escolha feita na linha com o produto errado acompanha o item para o código certo."""
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), _farinha()])
    c = next(x for x in montar() if K_ENT in x)
    ref = ref_nota(c.strip("|").split("|"))
    esc = {f"{ref}#UC|P2": dict(acao="uso_consumo", doc=FORN)}
    _, B, r = rodar(esc)
    n = nota(B, K_ENT)[2]
    assert n[2] == f"{FORN[:8]}-77" and n[10] == "1556" and n[14] == "0" and cad(B)[n[2]][6] == "07" and r["depois"]["erros"] == 0


def test_mesmo_produto():
    i = lambda d, n, gt="": dict(descricao=d, ncm=n, gtin=gt, gtin_trib="")  # noqa: E731
    m = its.mesmo_produto
    assert m("REFRIG COLA 2L", "22021000", set(), i("REFRIGERANTE COLA PET 2L", "22021000"))
    assert not m("BOLO ARTESANAL", "19059090", set(), i("COCO CONGELADO LONGO", "08119000"))
    assert not m("SALAME ITALIANO", "16010000", set(), i("LINGUICA DEFUMADA", "16010000"))
    assert m("APELIDO DA LOJA", "16010000", {"7891000100103"}, i("LINGUICA DEFUMADA", "16010000", "7891000100103"))


def test_tela_mostra_o_produto_da_nota(base):
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), _farinha()])
    rodar()
    L = [x.strip("\n")[1:-1].split("|") for x in montar()]
    c = next(x for x in L if K_ENT in x)
    with db.tx() as con:
        d = itens_da_nota(L, ref_nota(c), con, con.execute("SELECT id FROM empresas").fetchone()["id"])
    assert d["sefaz"] and d["itens"][1]["descricao"] == "FARINHA DE TRIGO 1KG" and "FEIJAO 1KG" in d["itens"][1]["no_sped"]
    assert not d["itens"][0]["no_sped"]


K_OUT = chave(FORN, "55", 1, 480, 7)
K_OUT = K_OUT[:2] + "2610" + K_OUT[6:42]


def _dv(k43):
    s = sum(int(d) * p for d, p in zip(reversed(k43), [2, 3, 4, 5, 6, 7, 8, 9] * 6))
    return k43 + str(0 if s % 11 < 2 else 11 - s % 11)


K_OUT = _dv((K_OUT + "0" * 43)[:43])


def _outubro(assinado=1, numeros=()):
    """SPED de outubro importado, com as notas indicadas (chave vazia: só o número identifica)."""
    with db.tx() as con:
        emp = con.execute("SELECT id FROM empresas").fetchone()["id"]
        a = con.execute("INSERT INTO arquivos_sped (empresa_id, tipo, nome, caminho, hash, finalidade, periodo_ini, periodo_fim, assinado) "
                        "VALUES (?,?,?,?,?,?,?,?,?)", (emp, "EFD_ICMS_IPI", "out.txt", "", f"out{assinado}{numeros}", "original",
                                                       "2026-10-01", "2026-10-31", assinado)).lastrowid
        for n in ("1", *numeros):
            con.execute("INSERT INTO notas_fiscais (empresa_id, arquivo_id, origem, chave, modelo, serie, numero, data, periodo, ind_oper, "
                        "ind_emit, cnpj_part, cod_sit, vl_doc, vl_icms) VALUES (?,?,'SPED_ICMS','','55','1',?,'2026-10-06','2026-10','0','1',"
                        "?,'00',50,6)", (emp, a, n, FORN))


def test_compra_de_outubro_fora_do_sped_entregue_entra_sozinha(base):
    xml, rodar = base
    xml("out", K_OUT, FORN, EMP, "2026-10-06", [dict(it(50), qtd=1)])
    q, B, _ = rodar()                                                     # sem o SPED de outubro: só avisa
    assert nota(B, K_OUT) is None and q["anterior"]["compras"] == 1 and not q["anterior"]["assinado"]
    _outubro()
    q, B, r = rodar()
    n = nota(B, K_OUT)
    assert n[0][10] == "01112026" and e110(B)[1] == "42,00" and r["depois"]["erros"] == 0
    assert (q["anterior"]["n"], q["anterior"]["icms"], q["pendentes"]) == (1, 6.0, 0)
    x = next(x for x in q["lancadas"] if x["chave"] == K_OUT)
    assert x["entrada"] == "2026-11-01" and x["anterior"]
    k = sf.PREFIXO + K_OUT
    # na cópia corrigida: não repete, muda a data e desfaz
    assert rodar(linhas=linhas_de(B))[1] == B
    B2 = rodar({k: dict(acao="lancar", data="2026-11-09")}, linhas=linhas_de(B))[1]
    assert nota(B2, K_OUT)[0][10] == "09112026"
    q, B3, _ = rodar({k: dict(acao="nao_lancar")}, linhas=linhas_de(B2))
    assert nota(B3, K_OUT) is None and e110(B3)[1] == "36,00" and K_OUT in {f["chave"] for f in q["fora"]}


def test_compra_de_outubro_ja_entregue_ou_desfeita_nao_entra(base):
    xml, rodar = base
    xml("out", K_OUT, FORN, EMP, "2026-10-06", [dict(it(50), qtd=1)])
    _outubro(numeros=("480",))                                            # está no SPED de outubro, sem a chave
    q, B, _ = rodar()
    assert nota(B, K_OUT) is None and q["anterior"]["n"] == 0


def test_compra_de_outubro_com_venda_desfeita_fica_fora(base):
    xml, rodar = base
    xml("out", K_OUT, FORN, EMP, "2026-10-06", [dict(it(50), qtd=1)])
    xml("ret", chave(FORN, "55", 1, 530, 6), FORN, EMP, "2026-11-08", [it(50, cfop="1202")], tp="0", ref=K_OUT)
    _outubro()
    q, B, _ = rodar()
    assert nota(B, K_OUT) is None and K_OUT in {f["chave"] for f in q["fora"]} and e110(B)[1] == "36,00"


def test_sped_de_outubro_sem_assinatura_nao_lanca(base):
    xml, rodar = base
    xml("out", K_OUT, FORN, EMP, "2026-10-06", [dict(it(50), qtd=1)])
    _outubro(assinado=0)
    q, B, _ = rodar()
    assert nota(B, K_OUT) is None and not q["anterior"]["assinado"]


def test_texto_cortado_no_limite_nao_termina_em_espaco(base, tmp_path):
    """O PVA recusa campo com espaço no início ou no fim, também quando ele vem de um texto cortado."""
    from app.engine.validador_sped import gravar_sped, validar_linhas
    xml, rodar = base
    nome = "ARROZ 5KG " + "X" * 244 + " FIM"
    _outra(xml, [dict(it(200, desc=nome), qtd=2), dict(it(100, cod="77", desc="FARINHA " + "Y" * 191 + " TIPO 1", ncm="11010010"), qtd=10)])
    _, B, r = rodar()
    assert all(v == v.strip() for x in B for v in x) and r["depois"]["erros"] == 0
    assert len(nota(B, K_ENT)[1][3]) == 254
    # cópia que já saiu com o espaço: o programa aponta e corrige
    ruim = [x.replace("X|", "X |") if x.startswith("|C170|1|") else x for x in linhas_de(B)]
    assert ruim != linhas_de(B)
    L = [x.strip("\r\n")[1:-1].split("|") for x in ruim]
    assert any(o["codigo"] == "CAMPO_ESPACO" for o in validar_linhas(L)["ocorrencias"])
    assert rodar(linhas=ruim)[1] == B
    gravar_sped(tmp_path / "g.txt", ["|0000| a b |c |", "|9999|2|"])
    assert (tmp_path / "g.txt").read_bytes() == b"|0000|a b|c|\r\n|9999|2|\r\n"
