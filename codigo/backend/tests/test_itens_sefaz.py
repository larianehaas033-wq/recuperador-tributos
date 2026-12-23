"""Itens das compras iguais aos da nota da SEFAZ e compra do mês anterior que entra sozinha. Dados fictícios."""
import pytest

from app import db
from app.engine import itens_sefaz as its
from app.engine import sefaz_sped as sf
from app.engine.correcao_validacao import conferir_escolhas, gerar_excel, itens_da_nota, ref_nota
from tests.test_sefaz_sped import base, e110, it, linhas_de, nota  # noqa: F401
from tests.test_validador_sped import EMP, FORN, K_ENT, chave, montar

USAR = {"PRODUTOS#" + K_ENT: dict(acao="usar_sefaz")}


def cad(B):
    return {x[1]: x for x in B if x[0] == "0200"}


def _outra(xml, itens, **k):
    """Refaz a nota de entrada na SEFAZ com outros itens (o banco começa vazio: importa na primeira rodada)."""
    xml("ent", K_ENT, FORN, EMP, "2026-11-05", itens, **k)


def _farinha(**k):
    return dict(it(100, cod="77", desc="FARINHA DE TRIGO 1KG", ncm="11010010"), qtd=10, **k)


def test_produto_do_cliente_fica_e_a_diferenca_aparece(base, tmp_path):
    """Regra da Lariane (23/12/2026): o SPED fica com o produto do cliente; o programa só mostra o que não é o mesmo."""
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), _farinha()])
    q, B, r = rodar()
    n = nota(B, K_ENT)
    assert n[2][2:4] == ["P2", ""] and n[1][2:4] == ["P1", ""] and cad(B)["P2"][2] == "FEIJAO 1KG" and r["depois"]["erros"] == 0
    p = q["produtos"]
    assert p["produto"]["itens"] == 1 and p["trocadas"] == 0 and not p["notas"][0]["trocada"]
    assert [(x["xcod"], x["cod_sped"], x["outro"]) for x in p["cliente"]] == [("77", "P2", True)]
    from openpyxl import load_workbook
    wb = load_workbook(gerar_excel(r, "x.txt", tmp_path))
    assert "Produtos para o cliente" in wb.sheetnames and "produto do cliente mantido" in [c.value for c in wb["Itens x SEFAZ"]["N"]]
    q2, B2, _ = rodar(linhas=linhas_de(B))                                          # a cópia sai igual, com a mesma lista
    assert B2 == B and q2["produtos"]["notas"] == p["notas"]


def test_usar_o_item_da_nota_por_escolha_e_voltar(base):
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), _farinha()])
    q0, B0, _ = rodar()
    q, B, r = rodar(USAR)
    n, c = nota(B, K_ENT), cad(B)
    novo = f"{FORN[:8]}-77"
    assert n[2][2] == novo and n[2][3] == "FARINHA DE TRIGO 1KG" and n[1][2] == "P1" and n[1][3] == "ARROZ 5KG"
    assert c[novo][2] == "FARINHA DE TRIGO 1KG" and c[novo][7] == "11010010" and "P2" not in c
    assert e110(B) == ("85,00", "36,00", "49,00") and r["depois"]["erros"] == 0 and q["produtos"]["trocadas"] == 1
    assert its.lembradas(EMP, "2026-11") == USAR
    q2, B2, _ = rodar(USAR, linhas=linhas_de(B))
    assert B2 == B and q2["produtos"]["notas"] == q["produtos"]["notas"]
    assert conferir_escolhas(USAR) is None and conferir_escolhas({"PRODUTOS#1": dict(acao="usar_sefaz")})
    for L in (None, linhas_de(B), linhas_de(B)):                                    # sem a escolha, volta ao do cliente
        q3, B3, r = rodar(linhas=L)
        assert B3 == B0 and q3["produtos"]["notas"] == q0["produtos"]["notas"] and r["depois"]["erros"] == 0
    assert its.lembradas(EMP, "2026-11") == {}


@pytest.mark.parametrize("desfeita", [False, True])
def test_copia_que_a_2_1_29_trocou_volta_ao_produto_do_cliente(base, desfeita):
    """A memória daquela versão guarda o que veio; "manter como veio" escolhido lá não atrapalha."""
    import json
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), _farinha()])
    _, B0, _ = rodar()
    _, B, _ = rodar(USAR)
    m = its.memoria(EMP, "2026-11")
    del m["trocar"]
    m["manter"] = [K_ENT] if desfeita else []
    if desfeita:
        m["notas"], m["desfeitas"] = {}, m["notas"]
    its._arq(EMP, "2026-11").write_text(json.dumps(m), encoding="utf-8")
    antigas = {"PRODUTOS#" + K_ENT: dict(acao="manter")} if desfeita else {}
    assert rodar(antigas, linhas=linhas_de(B))[1] == B0


def test_ncm_do_cadastro_so_muda_por_escolha(base):
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), dict(it(100, cod="P2", desc="FEIJAO 1KG", ncm="07133399"), qtd=10)])
    q, B, _ = rodar()
    assert cad(B)["P2"][7] == "07133319" and q["produtos"]["ncm"]["itens"] == 1
    _, B, _ = rodar(USAR)
    assert nota(B, K_ENT)[2][2] == "P2" and cad(B)["P2"][7] == "07133399"
    assert rodar(USAR, linhas=linhas_de(B))[1] == B
    assert cad(rodar(linhas=linhas_de(B))[1])["P2"][7] == "07133319"


def test_produto_de_inventario_mantem_o_cadastro():
    L = [["0200", "P2"], ["H010", "P1", "UN"], ["K200", "30112026"], ["1105", "x"]]
    assert "P1" in its.ItensSefaz._fixos(L) and "P2" not in its.ItensSefaz._fixos(L)


def test_quantidade_valor_e_unidade_da_nota(base):
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), dict(it(100, cod="P2", desc="FEIJAO 1KG", ncm="07133319"), qtd=10)])
    L = [x.replace("|C170|2|P2||10|UN|100,00|", "|C170|2|P2||9|UN|97,00|") for x in montar()]
    q, B, r = rodar(linhas=L)                                                       # sozinho, só o valor
    n = nota(B, K_ENT)[2]
    assert (n[4], n[5], n[6]) == ("9", "UN", "100,00") and q["produtos"]["valor"]["itens"] == 1 and r["depois"]["erros"] == 0
    q2, B2, _ = rodar(linhas=linhas_de(B))
    assert B2 == B and q2["produtos"]["notas"] == q["produtos"]["notas"]
    n = nota(rodar(USAR, linhas=L)[1], K_ENT)[2]
    assert (n[4], n[5], n[6]) == ("10", "UN", "100,00")
    # unidade que não é a do cadastro: ganha a conversão; a que contraria a do cadastro (UN para uma caixa) fica
    pasta = [x.replace("|0200|P2|FEIJAO 1KG|||UN|", "|0200|P2|FEIJAO 1KG|||PC|").replace("|P2||10|UN|", "|P2||10|PC|") for x in montar()]
    pasta.insert(next(i for i, x in enumerate(pasta) if x.startswith("|0190|")), "|0190|PC|PECA|")
    q, B, r = rodar(USAR, linhas=pasta)
    i = next(i for i, x in enumerate(B) if x[:2] == ["0200", "P2"])
    assert nota(B, K_ENT)[2][5] == "UN" and B[i + 1][:3] == ["0220", "UN", "1"] and r["depois"]["erros"] == 0
    assert nota(B, K_ENT)[1][5] == "CX"


def test_uso_e_consumo_olha_o_produto_certo(base):
    """A escolha feita na linha com o produto errado acompanha o item para o código certo."""
    xml, rodar = base
    _outra(xml, [dict(it(200), qtd=2), _farinha()])
    c = next(x for x in montar() if K_ENT in x)
    ref = ref_nota(c.strip("|").split("|"))
    esc = {f"{ref}#UC|P2": dict(acao="uso_consumo", doc=FORN)}
    n = nota(rodar(dict(esc))[1], K_ENT)[2]
    assert n[2] == "P2" and n[10] == "1556"
    com = {**esc, **USAR}
    _, B, r = rodar(com)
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
    assert d["sefaz"] and d["itens"][1]["descricao"] == "FEIJAO 1KG" and "FARINHA DE TRIGO 1KG" in d["itens"][1]["na_nota"]
    assert not d["itens"][0]["na_nota"]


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
    _, B, r = rodar(USAR)
    assert all(v == v.strip() for x in B for v in x) and r["depois"]["erros"] == 0
    assert len(nota(B, K_ENT)[1][3]) == 254
    # cópia que já saiu com o espaço: o programa aponta e corrige
    ruim = [x.replace("X|", "X |") if x.startswith("|C170|1|") else x for x in linhas_de(B)]
    assert ruim != linhas_de(B)
    L = [x.strip("\r\n")[1:-1].split("|") for x in ruim]
    assert any(o["codigo"] == "CAMPO_ESPACO" for o in validar_linhas(L)["ocorrencias"])
    assert rodar(USAR, linhas=ruim)[1] == B
    gravar_sped(tmp_path / "g.txt", ["|0000| a b |c |", "|9999|2|"])
    assert (tmp_path / "g.txt").read_bytes() == b"|0000|a b|c|\r\n|9999|2|\r\n"
