"""Regras do Guia Prático 3.2.5 levadas para o programa (leiaute campo a campo, CEST, código de receita de SC,
C170 em NF-e própria), correção item a item na tela e o resumo da apuração. Dados fictícios."""
import os
import sqlite3
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app.engine.correcao_validacao import itens_da_nota, ref_nota, resumo_apuracao, validar_e_corrigir  # noqa: E402
from app.engine.validador_sped import campos, cest_existe, cod_rec_ok, data, ler, validar  # noqa: E402
from test_validador_sped import gravar, montar  # noqa: E402

C170_SAI = "|C170|1|P1||5|UN|500,00|0|0|000|5102||500,00|17,00|85,00|0|0|0|0|||0|0|0||0|0|0|0|0||0|0|0|0|0||0|"


def cods(r, grav="ERRO"):
    return {o["codigo"] for o in r["ocorrencias"] if o["gravidade"] == grav}


def com_item_na_saida():
    L = montar()
    i = next(n for n, x in enumerate(L) if x.startswith("|C190|000|5102|"))
    return L[:i] + [C170_SAI] + L[i:]


def rodar(tmp_path, L, escolhas=None, con=None, emp=None):
    r = validar_e_corrigir(gravar(tmp_path, L), tmp_path / "c.txt", con, emp, escolhas)
    return r, campos(ler(tmp_path / "c.txt")[0])


def test_leiaute_acha_tamanho_e_decimais_fora_do_guia(tmp_path):
    L = [ln.replace("|99888777000100|", "|9988877700010|") if ln.startswith("|0150|") else ln for ln in montar()]
    L = [ln.replace("|300,00|300,00|36,00|", "|300,000|300,00|36,00|") if ln.startswith("|C190|000|1102|") else ln
         for ln in L]
    c = cods(validar(gravar(tmp_path, L)))
    assert any(x.startswith("LEIAUTE_0150") for x in c) and any(x.startswith("LEIAUTE_C190") for x in c), c


def test_leiaute_nao_acusa_arquivo_certo(tmp_path):
    assert not any(x.startswith("LEIAUTE") for x in cods(validar(gravar(tmp_path, montar()))))


def test_cest_pela_tabela_do_pva_e_limpo_na_correcao(tmp_path):
    assert not cest_existe("0000000", data("01112026"))
    L = [ln.replace("|10063021||||||", "|10063021|||||0000000|") if ln.startswith("|0200|P1|") else ln for ln in montar()]
    assert "0200_CEST_TABELA" in cods(validar(gravar(tmp_path, L)))
    r, B = rodar(tmp_path, L)
    assert "0200_CEST_TABELA" not in cods(r["depois"])
    assert next(x for x in B if x[0] == "0200" and x[1] == "P1")[12] == ""


def test_codigo_de_receita_de_sc_com_9_digitos(tmp_path):
    assert cod_rec_ok("SC", "144910111") and not cod_rec_ok("SC", "1449")
    L = [ln.replace("|144910111|", "|1449|") if ln.startswith("|E116|") else ln for ln in montar()]
    r, _ = rodar(tmp_path, L)
    p = next(p for p in r["pendentes"] if p["codigo"] == "E116_COD_REC")
    assert p["acoes"] == ["cod_rec"]
    r, B = rodar(tmp_path, L, {p["ref"]: {"acao": "cod_rec", "codigo": "144910111"}})
    assert next(x for x in B if x[0] == "E116")[4] == "144910111"
    assert "E116_COD_REC" not in cods(r["depois"])


def test_nfe_propria_nao_leva_c170(tmp_path):
    L = com_item_na_saida()
    assert "C170_NFE_PROPRIA" in cods(validar(gravar(tmp_path, L)))
    r, B = rodar(tmp_path, L)
    assert sum(1 for x in B if x[0] == "C170") == 2                       # só os itens da nota de entrada
    assert r["depois"]["erros"] == 0, cods(r["depois"])


def test_itens_corrigidos_na_tela_na_nota_de_entrada(tmp_path):
    L = montar()
    c100 = next(campos([ln])[0] for ln in L if ln.startswith("|C100|0|1|"))
    ref = ref_nota(c100)
    it = itens_da_nota(campos(L), ref)
    assert it["fonte"] == "SPED" and [x["num"] for x in it["itens"]] == ["1", "2"]
    novos = [dict(it["itens"][0], aliq="7,00", icms="14,00"), dict(it["itens"][1], cst="020", bc="50,00", icms="6,00")]
    r, B = rodar(tmp_path, L, {ref + "#ITENS": {"acao": "itens", "itens": novos}})
    c190 = {(x[1], x[3]): x for x in B if x[0] == "C190" and x[2] == "1102"}
    assert c190[("000", "7,00")][6] == "14,00" and c190[("020", "12,00")][5] == "50,00"
    assert next(x for x in B if x[0] == "E110")[5] == "20,00"           # crédito 14 + 6
    assert any(m["codigo"] == "ITEM_MANUAL" for m in r["mudancas"])
    assert r["apuracao"]["depois"]["icms"]["creditos"] == 20.0


def test_itens_do_xml_refazem_o_c190_da_nfe_propria(tmp_path):
    L = montar()
    c100 = next(campos([ln])[0] for ln in L if ln.startswith("|C100|1|0|"))
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE itens_nota (empresa_id, origem, chave, num_item, cod_item, descricao, ncm, cfop, cst_icms, "
                "vl_item, vl_desc, vl_bc_icms, aliq_icms, vl_icms, vl_bc_icms_st, vl_icms_st, vl_ipi, vl_frete, vl_seg, "
                "vl_outro)")
    for n, (al, ic) in enumerate([(17, 51.0), (12, 24.0)], 1):
        con.execute("INSERT INTO itens_nota VALUES (1,'XML',?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (c100[8], str(n), f"P{n}", "X", "84713012", "5102", "00", 300.0 if n == 1 else 200.0, 0, 300.0 if n == 1 else 200.0,
                     al, ic, 0, 0, 0, 0, 0, 0))
    it = itens_da_nota(campos(L), ref_nota(c100), con, 1)
    assert it["fonte"] == "XML" and len(it["itens"]) == 2
    r, B = rodar(tmp_path, L, {ref_nota(c100) + "#ITENS": {"acao": "itens", "itens": it["itens"]}}, con, 1)
    c190 = sorted((x[3], x[6]) for x in B if x[0] == "C190" and x[2] == "5102")
    assert c190 == [("12,00", "24,00"), ("17,00", "51,00")]
    assert not any(x[0] == "C170" and x[10] == "5102" for x in B)
    assert next(x for x in B if x[0] == "C100" and x[1] == "1")[21] == "75,00"


def test_resumo_da_apuracao_e_guias():
    a = resumo_apuracao(campos(montar()))
    assert a["icms"]["debitos"] == 85.0 and a["icms"]["creditos"] == 36.0 and a["icms"]["a_recolher"] == 49.0
    assert a["guias"][0]["cod_rec"] == "144910111" and a["total_guias"] == 49.0


def entrada_020(ncms=None):
    L = [ln.replace("|000|1102|", "|020|1102|") if ln.startswith(("|C170|", "|C190|000|1102|")) else ln
         for ln in montar()]
    if ncms:
        L = [ln.replace("|10063021|", f"|{ncms[0]}|").replace("|07133319|", f"|{ncms[1]}|") if ln.startswith("|0200|")
             else ln for ln in L]
    return L


def test_cst_20_sem_reducao_vira_00_sozinho_quando_nenhum_produto_tem_reducao(tmp_path):
    L = entrada_020(("39241000", "73239900"))
    r, B = rodar(tmp_path, L)
    assert {x[9] for x in B if x[0] == "C170"} == {"000"}
    assert not any(p["codigo"] == "C190_RED_BC" for p in r["pendentes"])
    assert r["automaticos"] and r["automaticos"][0]["valor"] == "020 -> 000"
    assert r["depois"]["erros"] == 0
    ref = r["automaticos"][0]["ref"]
    r, B = rodar(tmp_path, L, {ref: {"acao": "desfazer"}})            # desfeito na tela: volta para a escolha
    assert any(p["codigo"] == "C190_RED_BC" for p in r["pendentes"]) and not r["automaticos"]


def test_cesta_basica_fica_na_tela_com_a_base_sugerida(tmp_path):
    r, _ = rodar(tmp_path, entrada_020())                              # arroz e feijão: cesta básica de SC
    p = next(p for p in r["pendentes"] if p["codigo"] == "C190_RED_BC")
    assert p["base_sugerida"] == "175,00" and "cesta básica" in p["regra"]
    assert not r["automaticos"]


def test_sugestao_por_item():
    from app.engine.sugestao_icms import sugerir
    item = dict(ncm="07020000", descricao="TOMATE KG", cst="000", cfop="5102", vl_item=10, aliq=17)
    assert sugerir(item, "SC", "SC", "2026-11-10")["cst"] == "040"
    assert sugerir(dict(item, cst="040", aliq=0), "SC", "SC", "2026-11-10")["ok"]
    refri = dict(ncm="22021000", descricao="REFRIGERANTE 2L", cst="000", cfop="5102", vl_item=10, aliq=17)
    assert sugerir(refri, "SC", "SC", "2026-11-10")["cst"] == "060"
    outro = dict(ncm="84713012", descricao="NOTEBOOK", cst="000", cfop="6102", vl_item=100, aliq=17)
    assert sugerir(outro, "SC", "BA", "2026-11-10")["aliq"] == 7.0
    assert sugerir(outro, "SC", "PR", "2026-11-10")["aliq"] == 12.0
    assert sugerir(dict(outro, cst="100"), "SC", "PR", "2026-11-10")["aliq"] == 4.0
    farinha = dict(ncm="11010010", descricao="FARINHA DE TRIGO", cst="000", cfop="5102", vl_item=100, aliq=17)
    s = sugerir(farinha, "SC", "SC", "2026-11-10")
    assert s["cst"] == "020" and s["icms"] == 7.0                    # carga de 7%
    s = sugerir(farinha, "SC", "SC", "2026-11-10", contribuinte=True)
    assert (s["aliq"], s["icms"]) == (12.0, 7.0)


def test_aliquota_de_12_para_contribuinte_de_sc():
    from app.engine.sugestao_icms import sugerir
    item = dict(ncm="16024900", descricao="PRESUNTO", cst="000", cfop="5102", vl_item=100, aliq=17)
    assert sugerir(item, "SC", "SC", "2026-11-10", contribuinte=True)["aliq"] == 12.0
    assert sugerir(item, "SC", "SC", "2026-11-10", contribuinte=False)["ok"]         # consumidor: 17% está certo
    cosm = dict(ncm="33051000", descricao="SHAMPOO", cst="000", cfop="5102", vl_item=100, aliq=12)
    assert sugerir(cosm, "SC", "SC", "2026-11-10", contribuinte=True)["aliq"] == 25.0   # 25% não cai para 12%


def test_aliquotas_do_art_26_e_avisos_de_beneficio():
    from app.engine.sugestao_icms import beneficios, classificar, sugerir
    piso = dict(ncm="69072100", descricao="PISO CERAMICO", cst="000", cfop="5102", vl_item=100, aliq=17)
    assert sugerir(piso, "SC", "SC", "2026-11-10", contribuinte=False)["aliq"] == 12.0   # art. 26, III, j
    absorv = dict(ncm="96190000", descricao="ABSORVENTE", cst="000", cfop="5102", vl_item=10, aliq=17)
    s = sugerir(absorv, "SC", "SC", "2026-11-10", contribuinte=False)
    assert s and "Possível benefício" in s["conferir"]
    assert beneficios("96190000", "2026-11-10") and classificar("96190000", "ABSORVENTE", "5102", "2026-11-10") == "beneficio"
    assert classificar("07020000", "TOMATE", "5102", "2026-11-10") == "isento"


def test_listas_do_anexo_1():
    from app.engine.sugestao_icms import sugerir
    def s(ncm, desc, contrib=False, aliq=17):
        return sugerir(dict(ncm=ncm, descricao=desc, cst="000", cfop="5102", vl_item=100, aliq=aliq), "SC", "SC",
                       "2026-11-10", contribuinte=contrib)
    assert s("22042100", "VINHO TINTO")["aliq"] == 25.0               # Seção I
    assert s("04061010", "QUEIJO MUSSARELA")["aliq"] == 12.0          # Seção II, consumo popular
    x = s("84713012", "NOTEBOOK")                                     # Seção XIX: carga de 12%
    assert x["cst"] == "020" and x["icms"] == 12.0


def test_aliquota_zero_reclassificacao_e_entrada_viram_90_sozinhas(tmp_path):
    L = [ln.replace("|C190|000|1102|12,00|300,00|300,00|36,00|", "|C190|000|1102|0|300,00|0|0|")
         .replace("|200,00|12,00|24,00|", "|0|0|0|").replace("|100,00|12,00|12,00|", "|0|0|0|") for ln in montar()]
    L = [ln.replace("|1|0|0|0|300,00|36,00|", "|1|0|0|0|0|0|") if ln.startswith("|C100|0|1|") else ln for ln in L]
    L = [ln.replace("|E110|85,00|0|0|0|36,00|0|0|0|0|49,00|0|49,00|", "|E110|85,00|0|0|0|0|0|0|0|0|85,00|0|85,00|")
         .replace("|E116|000|49,00|", "|E116|000|85,00|") for ln in L]
    r, B = rodar(tmp_path, L)
    assert {x[9] for x in B if x[0] == "C170"} == {"090"}
    assert any(a["codigo"] == "ALIQ_ZERO_AUTO" and a["valor"] == "000 -> 090" for a in r["automaticos"])
    assert not any(o["codigo"] == "ALIQ_ICMS_ZERO" for o in r["depois"]["ocorrencias"])
    ref = next(a["ref"] for a in r["automaticos"] if a["codigo"] == "ALIQ_ZERO_AUTO")
    r, _ = rodar(tmp_path, L, {ref: {"acao": "desfazer"}})
    assert any(p["codigo"] == "ALIQ_ICMS_ZERO" for p in r["pendentes"])


def test_reclassificacao_com_icms_destacado_segue_a_nota(tmp_path):
    L = [ln.replace("|C190|000|5102|", "|C190|000|5926|") for ln in montar()]
    r, B = rodar(tmp_path, L)
    c190 = next(x for x in B if x[0] == "C190" and x[2] == "5926")
    antes = next(x for x in campos(L) if x[0] == "C190" and x[2] == "5926")
    assert (c190[1], c190[5], c190[6]) == ("000", antes[5], antes[6])       # o destaque da nota fica
    assert not any(p["codigo"] == "RECLASS_ICMS" for p in r["pendentes"])
    assert "próximas" in next(p for p in r["conferidos"] if p["codigo"] == "RECLASS_ICMS")["motivo"]
    assert next(x for x in B if x[0] == "E110")[1] == next(x for x in campos(L) if x[0] == "E110")[1]


def test_nota_propria_sugere_so_cst_e_cfop_sem_mudar_o_icms():
    from app.engine.correcao_validacao import icms_da_nota_vale
    from app.engine.sugestao_icms import sugerir
    carne = dict(ncm="02013000", descricao="CARNE MOIDA KG", cst="000", cfop="5102", vl_item=16.2, bc=16.2, aliq=17,
                 icms=2.75)
    s = icms_da_nota_vale(carne, dict(cst="000", cfop="5102", aliq=12.0, bc=16.2, icms=1.94, motivo="12%."))
    assert (s["aliq"], s["bc"], s["icms"], s["ok"]) == (17.0, 16.2, 2.75, True) and "vale o ICMS" in s["motivo"]
    pao = dict(ncm="19059010", descricao="PAO FRANCES", cst="020", cfop="5102", vl_item=6.64, bc=6.64, aliq=17,
               icms=1.13)
    sg = sugerir(pao, "SC", None, "2026-11-10", contribuinte=False)
    s = icms_da_nota_vale(pao, sg)
    assert s["cst"] == "000" and (s["bc"], s["aliq"], s["icms"]) == (6.64, 17.0, 1.13) and not s["ok"]
    tom = dict(ncm="07020000", descricao="TOMATE", cst="000", cfop="5102", vl_item=10, bc=10, aliq=17, icms=1.7)
    assert icms_da_nota_vale(tom, dict(cst="040", cfop="5102", aliq=0, bc=0, icms=0))["cst"] == "000"


def test_sugestao_na_entrada_de_frango():
    from app.engine.sugestao_icms import sugerir
    coxa = dict(ncm="02071400", descricao="COXA SOBRE COXA", cst="020", cfop="1102", vl_item=1411.86, aliq=12, bc=1416.32)
    s = sugerir(coxa, "SC", "SC", "2026-11-10")
    assert s["cst"] == "020" and s["aliq"] == 12.0 and abs(s["icms"] - 98.83) < 0.02 and not s["ok"]   # cesta: 7%
    hamb = dict(ncm="16023220", descricao="HAMB 90G", cst="000", cfop="1102", vl_item=71.28, aliq=12, bc=71.5)
    assert sugerir(hamb, "SC", "SC", "2026-11-10")["ok"]                    # 12% entre contribuintes: certo
    refri = dict(ncm="22021000", descricao="REFRIGERANTE COLA", cst="010", cfop="1102", vl_item=10, aliq=0)
    s = sugerir(refri, "SC", "SC", "2026-11-10")
    assert s["cfop"] == "1403" and s["cst"] == "010"
    assert sugerir(dict(hamb, ncm=""), "SC", "SC", "2026-11-10")["sem_regra"]


def test_itens_da_nfe_propria_ficam_guardados_para_a_copia_corrigida(tmp_path):
    rodar(tmp_path, com_item_na_saida())                                    # tira o C170 da NF-e própria
    B = campos(ler(tmp_path / "c.txt")[0])
    assert not any(x[0] == "C170" and x[10] == "5102" for x in B)
    c100 = next(x for x in B if x[0] == "C100" and x[1] == "1")
    it = itens_da_nota(B, ref_nota(c100))                                    # validação da cópia corrigida
    assert it["fonte"] == "SPED_ORIGINAL" and it["itens"][0]["ncm"] == "10063021"
    assert it["itens"][0]["sugestao"]


def test_ajustes_da_tela_voltam_na_nova_validacao_do_mesmo_mes(tmp_path):
    from app.engine.correcao_validacao import escolhas_lembradas, guardar_escolhas
    L = entrada_020()
    r, _ = rodar(tmp_path, L)
    ref = next(p for p in r["pendentes"] if p["codigo"] == "C190_RED_BC")["ref"]
    guardar_escolhas(campos(L), {ref: {"acao": "cst_sem_reducao"}})
    esc, n = escolhas_lembradas(campos(L), {})                         # sobe o original de novo
    assert n == 1 and esc[ref]["acao"] == "cst_sem_reducao"
    r, B = rodar(tmp_path, L, esc)
    assert not any(p["codigo"] == "C190_RED_BC" for p in r["pendentes"])
    mudada = [ln.replace("|300,00|1|0|0|300,00|", "|350,00|1|0|0|300,00|") if ln.startswith("|C100|0|1|") else ln
              for ln in L]                                             # retificadora com a nota mudada
    assert escolhas_lembradas(campos(mudada), {})[1] == 0
    guardar_escolhas(campos(L), {})                                    # ajuste tirado da tela sai da memória
    assert escolhas_lembradas(campos(L), {})[1] == 0


def _reclass(sai="1000,00", ent="1000,00", icms_sai="0", dt_ent="20112026"):
    extra = [f"|C100|1|0||55|00|1|201||20112026|20112026|{sai}|0|0|0|{sai}|9|0|0|0|0|{icms_sai}|0|0|0|0|0|0|0|",
             f"|C190|090|5926|0|{sai}|0|{icms_sai}|0|0|0|0||",
             f"|C100|0|0||55|00|1|202||{dt_ent}|{dt_ent}|{ent}|0|0|0|{ent}|9|0|0|0|0|0|0|0|0|0|0|0|0|",
             f"|C190|090|1926|0|{ent}|0|0|0|0|0|0||"]
    return montar(extra)


def test_reclassificacao_com_as_duas_pontas_iguais_nao_avisa(tmp_path):
    r, _ = rodar(tmp_path, _reclass())
    assert not any(p["codigo"].startswith("RECLASS_") for p in r["conferidos"])


def test_reclassificacao_sem_a_outra_ponta_vira_informacao(tmp_path):
    r, _ = rodar(tmp_path, _reclass(ent="980,00"))
    sem = [p for p in r["conferidos"] if p["codigo"] == "RECLASS_SEM_PAR"]
    assert {p["nota"] for p in sem} == {"201", "202"}
    assert "980,00" in sem[0]["motivo"] and not any(p["codigo"].startswith("RECLASS") for p in r["pendentes"])


def test_reclassificacao_com_icms_so_numa_ponta_avisa(tmp_path):
    r, _ = rodar(tmp_path, _reclass(icms_sai="120,00"))
    p = next(p for p in r["conferidos"] if p["codigo"] == "RECLASS_PAR_ICMS")
    assert p["nota"] == "201 / 202" and "não se anulam" in p["motivo"]


def test_codigo_de_receita_sc_sugerido_pelo_vencimento():
    from app.engine.correcao_validacao import sugerir_cod_rec_sc, CLASSES_VENCIDAS_SC
    assert sugerir_cod_rec_sc("1449", "10112026", "31102026")[0] == "144910014"
    assert sugerir_cod_rec_sc("1449", "20112026", "31102026") is None        # outro vencimento: ela informa
    assert sugerir_cod_rec_sc("1473", "10112026", "31102026") is None
    assert sugerir_cod_rec_sc("1449", "10012027", "31122026")[0] == "144910014"
    assert "10111" in CLASSES_VENCIDAS_SC


def test_cesta_isenta_so_na_venda_a_consumidor_final():
    """Anexo 2, art. 1º, XXXVI e XXXVII: isento só para consumidor final; para contribuinte segue a carga de 7%."""
    from app.engine.sugestao_icms import classificar, sugerir

    def cst(ncm, desc, dia="2026-11-10", cons=False, antes="040", cfop="5102"):
        s = sugerir(dict(ncm=ncm, descricao=desc, cst=antes, cfop=cfop, vl_item=100, aliq=0), "SC", "SC", dia, contribuinte=cons)
        return s["cst"][1:], s["ok"], s["conferir"]
    for ncm, desc in (("11010010", "FARINHA DE TRIGO TIPO1 5KG"), ("11022000", "FUBA 1K FINO"), ("11062000", "FARINHA MAND. FINA"),
                      ("07133319", "FEIJAO PRETO 1KG"), ("07133399", "FEIJAO CARIOCA 1KG"), ("10062010", "ARROZ PARBOILIZADO 1KG"),
                      ("10063021", "ARROZ BRANCO 5KG"), ("11029000", "FARINHA DE ARROZ 1KG")):
        assert cst(ncm, desc)[:2] == ("40", True), desc
        assert cst(ncm, desc, cons=True)[0] == "20"                                    # venda a contribuinte: 7%
        assert cst(ncm, desc, dia="2025-08-31")[0] == cst(ncm, desc, dia="2027-01-01")[0] == "20"      # fora da vigência
    # mesmo NCM, produto que a lei não cita: continua nos 7%, com aviso
    for ncm, desc in (("07133319", "FEIJAO VERMELHO KG"), ("07133399", "FEIJAO"), ("10063021", "ARROZ ARBOREO 1KG"),
                      ("10062010", "ARROZ 5KG CACHORRO"), ("11062000", "FARINHA DE MANDIOCA TEMPERADA")):
        novo, ok, aviso = cst(ncm, desc)
        assert novo == "20" and not ok and "só o que a lei cita" in aviso, desc
    # destinatário não identificado: o isento fica como está, o tributado continua com a sugestão de 7%
    assert cst("11010010", "FARINHA DE TRIGO", cons=None)[0] == "40"
    assert cst("11010010", "FARINHA DE TRIGO", cons=None, antes="000")[0] == "20"
    # compra: segue a nota do fornecedor, com o aviso do crédito
    novo, _, aviso = cst("11010010", "FARINHA DE TRIGO", cons=None, antes="000", cfop="1102")
    assert novo == "20" and "art. 35, II" in aviso
    assert classificar("11010010", "FARINHA DE TRIGO", "5102", "2026-11-10", consumidor=True) == "isento"
    assert classificar("11010010", "FARINHA DE TRIGO", "5102", "2026-11-10") == "cesta"
