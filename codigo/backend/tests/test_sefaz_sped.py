"""Cruzamento com a SEFAZ dentro do Validar SPED: saída própria que falta é lançada, nota própria fica com o ICMS destacado,
entrada só com confirmação, nota do mês seguinte é separada, nota de entrada do fornecedor não vira venda. Dados fictícios."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import pytest  # noqa: E402

from app import config, db  # noqa: E402
from app.engine import sefaz_sped as sf  # noqa: E402
from app.engine.correcao_validacao import conferir_escolhas, validar_e_corrigir  # noqa: E402
from app.engine.validador_sped import campos, ler  # noqa: E402
from app.importador import importar  # noqa: E402
from tests.test_cruzamento import nfe  # noqa: E402
from tests.test_validador_sped import EMP, FORN, K_ENT, K_SAI, chave, gravar, montar  # noqa: E402

CLI = "11444777000161"
K_FALTA, K_COMPRA, K_FIM, K_DEV = (chave(EMP, "55", 1, 101, 3), chave(FORN, "55", 1, 510, 4), chave(FORN, "55", 1, 520, 5),
                                   chave(FORN, "55", 1, 530, 6))


def it(vl, aliq=12.0, cfop="5102", cod="P1", desc="ARROZ 5KG", ncm="10063021"):
    return dict(cod=cod, desc=desc, ncm=ncm, cfop=cfop, qtd=1, vl=vl, cst="000", bc=vl, aliq=aliq, icms=round(vl * aliq / 100, 2))


PARTE = ("<xNome>{}</xNome><IE>251000009</IE>", "<xLgr>RUA A</xLgr><nro>1</nro><xBairro>CENTRO</xBairro><cMun>4202008</cMun>")


@pytest.fixture
def base(tmp_path, monkeypatch):
    dados = tmp_path / "dados"
    dados.mkdir()
    monkeypatch.setattr(config, "DATA_DIR", dados)
    monkeypatch.setattr(config, "DB_PATH", dados / "t.db")
    db.init()
    importar([gravar(tmp_path, montar(), "importado.txt")])        # cria a empresa
    pasta = tmp_path / "xml"
    pasta.mkdir()

    def xml(nome, k, emit, dest, dt, itens, tp="1", sai="", com_nome=True, ref=""):
        t = nfe(k, emit, dest, dt, itens, tp)
        if sai:
            t = t.replace("</dhEmi>", f"</dhEmi><dhSaiEnt>{sai}T08:00:00-03:00</dhSaiEnt>")
        if ref:
            t = t.replace("</ide>", f"<NFref><refNFe>{ref}</refNFe></NFref></ide>")
        if com_nome:
            for tag in ("enderEmit", "enderDest"):
                t = t.replace(f"<{tag}>", PARTE[0].format("NOME " + tag) + f"<{tag}>{PARTE[1]}")
        (pasta / f"{nome}.xml").write_text(t, encoding="utf-8")
    xml("ent", K_ENT, FORN, EMP, "2026-11-05", [dict(it(200), qtd=2), dict(it(100, cod="P2", desc="FEIJAO", ncm="07133319"), qtd=10)])
    xml("sai", K_SAI, EMP, FORN, "2026-11-10", [it(500, 17.0)])

    def rodar(escolhas=None, linhas=None, tela=True):
        importar([pasta])
        with db.tx() as con:
            emp = con.execute("SELECT id FROM empresas").fetchone()["id"]
            esc = dict(escolhas or {})
            arq = gravar(tmp_path, linhas or montar())
            L0 = campos(ler(arq)[0])
            if not tela:
                esc = {**sf.lembradas(L0), **esc}
            r = validar_e_corrigir(arq, tmp_path / "c.txt", con, emp, esc, com_sefaz=True)
        sf.guardar(r["linhas"][1], esc, r["sefaz_notas"])
        B = campos(ler(tmp_path / "c.txt")[0])
        assert r["comparacao"]["erros_novos"] == 0, r["depois"]["resumo"]
        return r["sefaz"], B, r
    return xml, rodar


def nota(B, k):
    i = next((i for i, x in enumerate(B) if x[0] == "C100" and x[8] == k), None)
    if i is None:
        return None
    j = i + 1
    while B[j][0] in ("C170", "C190"):
        j += 1
    return B[i:j]


def e110(B):
    x = next(x for x in B if x[0] == "E110")
    return x[1], x[5], x[12]


def linhas_de(B):
    return ["|" + "|".join(x) + "|" for x in B]


def test_tudo_lancado_bate_e_nao_muda_nada(base):
    q, B, r = base[1]()
    assert all(t["bate"] for t in q["totais"]) and len(q["totais"]) == 2
    assert e110(B) == ("85,00", "36,00", "49,00") and r["mudancas"] == []


def test_saida_propria_que_falta_e_lancada_sozinha_e_da_para_desfazer(base):
    xml, rodar = base
    xml("falta", K_FALTA, EMP, CLI, "2026-11-20", [it(100, 17.0)])
    q, B, r = rodar()
    n = nota(B, K_FALTA)
    assert [x[0] for x in n] == ["C100", "C190"] and n[0][1:3] == ["1", "0"] and n[1][1:7] == ["000", "5102", "17,00", "100,00", "100,00", "17,00"]
    assert any(x[0] == "0150" and x[4] == CLI for x in B)
    assert e110(B) == ("102,00", "36,00", "66,00") and r["depois"]["erros"] == 0
    assert all(t["bate"] for t in q["totais"]) and [x["numero"] for x in q["lancadas"]] == ["101"]
    # a cópia corrigida não lança de novo; desfazer nela tira a nota
    q, B2, _ = rodar(linhas=linhas_de(B), tela=False)
    assert B2 == B and [x["numero"] for x in q["lancadas"]] == ["101"]
    fora = {sf.PREFIXO + K_FALTA: dict(acao="nao_lancar")}
    q, B3, _ = rodar(fora, linhas=linhas_de(B))
    assert nota(B3, K_FALTA) is None and e110(B3) == ("85,00", "36,00", "49,00")
    assert [x["numero"] for x in q["fora"]] == ["101"] and next(t for t in q["totais"] if t["oper"] == "1")["explicada"]
    # decisão lembrada: o original não lança; e não apaga a nota se o cliente passar a mandá-la
    assert nota(rodar(tela=False)[1], K_FALTA) is None
    assert nota(rodar(linhas=linhas_de(B), tela=False)[1], K_FALTA) is not None


def test_nota_propria_fica_com_o_icms_destacado(base):
    xml, rodar = base
    L = [x.replace("|C190|000|5102|17,00|500,00|500,00|85,00|", "|C190|000|5102|12,00|500,00|500,00|60,00|")
         .replace("|500,00|85,00|0|0|0|0|0|0|0|", "|500,00|60,00|0|0|0|0|0|0|0|").replace("|E110|85,00|", "|E110|60,00|")
         .replace("|49,00|", "|24,00|") for x in montar()]
    q, B, _ = rodar(linhas=L)
    assert nota(B, K_SAI)[1][3:7] == ["17,00", "500,00", "500,00", "85,00"] and e110(B)[0] == "85,00"
    assert q["acertadas"][0]["numero"] == "100" and all(t["bate"] for t in q["totais"])
    q, B, _ = rodar({sf.PREFIXO + K_SAI: dict(acao="manter")}, linhas=L)
    assert e110(B)[0] == "60,00" and [x["dif_icms"] for x in q["proprias"]] == [-25.0]


def test_entrada_que_falta_so_com_confirmacao(base):
    xml, rodar = base
    xml("compra", K_COMPRA, FORN, EMP, "2026-11-12", [it(50)])
    q, B, _ = rodar()
    assert nota(B, K_COMPRA) is None and [(x["numero"], x["auto"]) for x in q["faltando"]] == [("510", False)]
    ref = sf.PREFIXO + K_COMPRA
    q, B, r = rodar({ref: dict(acao="lancar", data="2026-11-14")})
    n = nota(B, K_COMPRA)
    assert n[0][9:11] == ["12112026", "14112026"] and n[1][0] == "C170" and n[1][10] == "1102"
    assert e110(B)[1] == "42,00" and r["depois"]["erros"] == 0
    q, B, _ = rodar({ref: dict(acao="lancar", data="2026-12-02")})          # chegou em dezembro: não entra em novembro
    assert nota(B, K_COMPRA) is None and "data de entrada" in q["faltando"][0]["erro"]["motivo"]


def test_nota_do_mes_seguinte_e_separada(base, tmp_path):
    xml, rodar = base
    xml("fim", K_FIM, FORN, EMP, "2026-11-29", [it(70)])
    xml("sai_dez", K_COMPRA, FORN, EMP, "2026-11-12", [it(50)], sai="2026-12-01")
    xml("propria", K_FALTA, EMP, CLI, "2026-11-30", [it(100, 17.0)], sai="2026-12-01")
    q, B, _ = rodar()
    assert q["faltando"] == [] and {x["numero"] for x in q["mes_seguinte"]} == {"510", "520", "101"}
    assert "não pode ter chegado" in next(x for x in q["mes_seguinte"] if x["numero"] == "510")["motivo"]
    _, B, r = rodar({sf.PREFIXO + K_FALTA: dict(acao="lancar")})            # lançada pela emissão: DT_E_S vazio
    assert nota(B, K_FALTA)[0][9:11] == ["30112026", ""] and r["depois"]["erros"] == 0
    # o SPED de dezembro traz a 520: sai das pendências sozinha; a 510 passa a "falta" em dezembro
    dez = [x.replace("|01112026|30112026|", "|01122026|31122026|").replace(K_ENT, K_FIM).replace("|1|500|", "|1|520|")
           for x in montar() if not x.startswith(("|C100|1|", "|C190|000|5102|"))]
    q, _, _ = rodar(linhas=dez)
    assert q.get("sem_notas")
    q, _, _ = rodar()
    assert [x["numero"] for x in q["outro_mes"]] == ["520"] and "12/2026" in q["outro_mes"][0]["motivo"]


def test_nota_marcada_para_o_mes_seguinte_volta_nele(base):
    xml, rodar = base
    xml("compra", K_COMPRA, FORN, EMP, "2026-11-12", [it(50)])
    k_dez = chave(FORN, "55", 1, 600, 8).replace("422611", "422612", 1)
    xml("dez", k_dez, FORN, EMP, "2026-12-05", [it(10)])
    q, _, _ = rodar({sf.PREFIXO + K_COMPRA: dict(acao="mes_seguinte")})
    assert [x["numero"] for x in q["mes_seguinte"]] == ["510"]
    q, _, _ = rodar(linhas=[x.replace("|01112026|30112026|", "|01122026|31122026|") for x in montar()])
    assert [x["numero"] for x in q["mes_anterior"]] == ["510"]


@pytest.mark.parametrize("com_ref", [True, False])
def test_nota_de_entrada_do_fornecedor_nao_e_venda(base, com_ref):
    xml, rodar = base
    xml("dev", K_DEV, FORN, EMP, "2026-11-08", [dict(it(200, cfop="1202"), qtd=2), it(100, cfop="1202", cod="P2")], tp="0",
        ref=K_ENT if com_ref else "")
    ref = sf.PREFIXO + K_DEV
    q, B, r = rodar()                                                       # a compra está no SPED: saída com débito, sozinho
    assert q["pendentes"] == 0 and q["resolvidas"] == 1 and "nota 500" in q["invertidas" if q["invertidas"] else "lancadas"][0]["motivo"]
    assert nota(B, K_DEV)[0][1:3] == ["1", "1"] and nota(B, K_DEV)[1][10] == "5202" and e110(B)[0] == "121,00"
    assert nota(B, K_DEV)[0][5] == "08" and nota(B, K_SAI)[0][5] == "00"      # terceiro em saída: situação 08
    q2, C, r2 = rodar(linhas=linhas_de(B))                                             # a cópia corrigida não muda de novo
    assert nota(C, K_DEV) == nota(B, K_DEV) and e110(C) == e110(B) and r2["depois"]["erros"] == 0
    velha = [["C100", *x[1:5], "00", *x[6:]] if x[0] == "C100" and K_DEV in x else x for x in B]
    assert nota(rodar(linhas=linhas_de(velha))[1], K_DEV)[0][5] == "08"                # cópia de versão anterior
    assert r["depois"]["erros"] == 0 and all(t["bate"] for t in q["totais"])
    _, B, _ = rodar({ref: dict(acao="tirar"), sf.PREFIXO + K_ENT: dict(acao="tirar")})   # recusada: nenhuma das duas
    assert nota(B, K_ENT) is None and nota(B, K_DEV) is None and e110(B)[:2] == ("85,00", "0,00")


def test_nota_de_entrada_do_fornecedor_lancada_como_entrada(base):
    xml, rodar = base
    xml("dev", K_DEV, FORN, EMP, "2026-11-08", [it(100, cfop="1202")], tp="0")
    extra = [f"|C100|0|1|F1|55|00|1|530|{K_DEV}|08112026|09112026|100,00|1|0|0|100,00|9|0|0|0|100,00|12,00|0|0|0|0|0|0|0|",
             "|C170|1|P1||1|UN|100,00|0|0|000|1949||100,00|12,00|12,00|0|0|0|0|||0|0|0||0|0|0|0|0||0|0|0|0|0||0|",
             "|C190|000|1949|12,00|100,00|100,00|12,00|0|0|0|0||"]
    q, B, _ = rodar(linhas=montar(extra=extra))                              # sem saber da compra: uma pergunta só
    assert [x["numero"] for x in q["invertidas"]] == ["530"] and e110(B)[:2] == ("85,00", "48,00")
    assert q["pendentes"] == 1 and "foi lançada com crédito?" in q["invertidas"][0]["motivo"]
    q, B, r = rodar({sf.PREFIXO + K_DEV: dict(acao="virar_saida")}, linhas=montar(extra=extra))
    assert e110(B)[:2] == ("97,00", "36,00") and nota(B, K_DEV)[1][10] == "5949" and r["depois"]["erros"] == 0
    assert nota(B, K_DEV)[0][5] == "08"
    assert all(t["bate"] for t in q["totais"])


def test_inutilizada_com_nota_na_sefaz_nao_sai(base):
    _, rodar = base
    L = [x.replace(K_SAI, "") for x in montar()]
    ref = "1|0|F1|55|1|100"
    _, B, r = rodar({ref: dict(acao="inutilizada")}, linhas=L)
    assert nota(B, K_SAI) is not None and e110(B)[0] == "85,00"


def test_credito_maior_que_o_da_nota(base):
    _, rodar = base
    L = [x.replace("|200,00|12,00|24,00|", "|200,00|17,00|34,00|") for x in montar()]
    q, B, _ = rodar(linhas=L)                                                # vale o destacado: acerta sozinho
    assert q["credito"] == [] and e110(B)[1] == "36,00" and [x["tipo"] for x in q["acertadas"]] == ["credito"]
    q, B, _ = rodar({sf.PREFIXO + K_ENT: dict(acao="manter")}, linhas=L)     # desfazer
    assert [x["dif_icms"] for x in q["credito"]] == [10.0] and e110(B)[1] == "46,00"
    outro = [x.replace("|C170|1|", "|C170|7|") for x in L]                   # itens renumerados: acha pelo valor
    assert e110(rodar(linhas=outro)[1])[1] == "36,00"
    outro = [x.replace("|200,00|0|0|000|1102|", "|190,00|0|0|000|1102|") for x in L]    # o valor do item fica o da nota
    assert outro != L
    q, B, _ = rodar(linhas=outro)
    assert not q["credito"] and e110(B)[1] == "36,00" and nota(B, K_ENT)[1][6] == "200,00"


def _sem_credito(cst="090", cfop="1102"):
    """O SPED do cliente deu entrada no item 1 (200,00 a 12%) sem o crédito."""
    L = []
    for x in montar():
        if x.startswith("|C170|1|P1|") and "|1102|" in x:
            x = x.replace("|000|1102|", f"|{cst}|{cfop}|").replace("|200,00|12,00|24,00|", "|0|0|0|")
        L.append(x)
    assert L != montar()
    return L


def test_credito_menor_sobe_para_o_destacado(base):
    _, rodar = base
    q, B, r = rodar(linhas=_sem_credito())
    assert e110(B)[1] == "36,00" and nota(B, K_ENT)[1][9] == "000" and r["depois"]["erros"] == 0
    assert q["acertadas"][0]["depois"] == "crédito de 36,00" and all(t["bate"] for t in q["totais"])
    q, B, _ = rodar({sf.PREFIXO + K_ENT: dict(acao="manter")}, linhas=_sem_credito())
    assert e110(B)[1] == "12,00" and "manter" in q["menor"][0]["motivo"]


@pytest.mark.parametrize("cst,cfop,motivo", [("090", "1556", "uso e consumo"), ("060", "1403", "ST")])
def test_uso_e_consumo_e_st_ficam_sem_credito(base, cst, cfop, motivo):
    q, B, _ = base[1](linhas=_sem_credito(cst, cfop))
    assert e110(B)[1] == "12,00" and motivo in q["menor"][0]["motivo"] and q["credito_menor"] == dict(n=1, icms=24.0)


def test_bonificacao_lancada_leva_o_icms_destacado(base):
    xml, rodar = base
    xml("mista", K_COMPRA, FORN, EMP, "2026-11-12", [
        it(100, 17.0, cod="I1", desc="ISQUEIRO", ncm="96131000"), it(50, 17.0, "5910", cod="I2", desc="ISQUEIRO BRINDE", ncm="96131000"),
        dict(it(300, 0.0, "5405", cod="C1", desc="CIGARRO", ncm="24022000"), cst="060", bc=0, icms=0)])
    q, _, _ = rodar()
    assert [p["desc"] for p in q["faltando"][0]["itens"]] == ["ISQUEIRO", "ISQUEIRO BRINDE", "CIGARRO"]
    q, B, r = rodar({sf.PREFIXO + K_COMPRA: dict(acao="lancar", data="2026-11-14")})
    itens = [(x[10], x[9], x[14]) for x in nota(B, K_COMPRA) if x[0] == "C170"]
    assert itens == [("1102", "000", "17,00"), ("1910", "000", "8,50"), ("1403", "060", "0")]
    assert e110(B)[1] == "61,50" and r["depois"]["erros"] == 0 and all(t["bate"] for t in q["totais"])


def test_compra_desfeita_que_nao_foi_lancada_fica_fora(base):
    """A nota cita a compra, deste mês e fora do SPED: as duas ficam fora, sem perguntar; dá para mudar."""
    xml, rodar = base
    xml("dev", K_DEV, FORN, EMP, "2026-11-08", [it(70, cfop="1202")], tp="0", ref=K_COMPRA)
    q, B, _ = rodar()
    assert nota(B, K_DEV) is None and [x["numero"] for x in q["fora"]] == ["530"] and q["pendentes"] == 0 and q["resolvidas"] == 1
    t = next(t for t in q["totais"] if t["oper"] == "1")
    assert t["explicada"] and [(c["motivo"], c["notas"], c["icms"]) for c in t["conta"]] == [("fora", 1, -8.4)]
    _, B, _ = rodar({sf.PREFIXO + K_DEV: dict(acao="lancar")})
    assert nota(B, K_DEV)[0][1] == "1"


def test_compra_desfeita_do_mes_anterior(base):
    """Sem o SPED de outubro: pergunta uma vez se a compra teve crédito. Com ele, decide sozinho."""
    xml, rodar = base
    k_out = chave(FORN, "55", 1, 480, 2).replace("422611", "422610", 1)
    xml("dev", K_DEV, FORN, EMP, "2026-11-08", [it(100, cfop="1202")], tp="0")
    q, B, _ = rodar()
    assert q["pendentes"] == 1 and "10/2026" in q["faltando"][0]["motivo"] and nota(B, K_DEV) is None
    with db.tx() as con:
        emp = con.execute("SELECT id FROM empresas").fetchone()["id"]
        con.execute("INSERT INTO arquivos_sped (empresa_id,tipo,nome,caminho,hash,finalidade,periodo_ini) VALUES "
                    "(?,'EFD_ICMS_IPI','out','','out','original','2026-10-01')", (emp,))
        a = con.execute("SELECT max(id) FROM arquivos_sped").fetchone()[0]
        con.execute("INSERT INTO notas_fiscais (empresa_id,arquivo_id,origem,chave,modelo,numero,data,periodo,ind_oper,ind_emit,"
                    "cnpj_part,vl_doc,vl_icms,cnpj_estab) VALUES (?,?,'SPED_ICMS',?,'55','480','2026-10-30','2026-10','0','1',?,100,12,?)",
                    (emp, a, k_out, FORN, EMP))
    q, B, _ = rodar()
    assert nota(B, K_DEV)[0][1] == "1" and e110(B)[0] == "97,00" and q["pendentes"] == 0
    assert q["efeitos"] == [dict(motivo="Devolução ao fornecedor lançada como saída", n=1, debito=12.0, credito=0.0)]


def test_fornecedor_do_simples_pela_planilha(base):
    """CSOSN sem permissão de crédito zera; com permissão e sem o valor na planilha, só avisa."""
    _, rodar = base

    class C:
        uso = {}
        nota_sem_part = staticmethod(lambda: "")
        _escolhas_da_nota = staticmethod(lambda: [])
        mudou = staticmethod(lambda *a: None)
    for csosn, cred, avisos in (("0102", "12,00", 0), ("0101", "36,00", 1)):
        rodar()
        with db.tx() as con:
            con.execute("UPDATE itens_nota SET cst_icms=?, vl_icms=0, vl_bc_icms=0 WHERE origem='XML' AND chave=? AND num_item='1'",
                        (csosn, K_ENT))
            emp = con.execute("SELECT id FROM empresas").fetchone()["id"]
            S = sf.Sefaz(montar_campos(), con, emp, {})
            L = montar_campos()
            i = next(n for n, r in enumerate(L) if r[0] == "C100" and r[8] == K_ENT)
            d = L[i:i + 3]
            S.acertar(C, d, "500")
            assert sf.fv(S._soma_c170(d)) == cred
            assert len([x for x in S.itens(K_ENT) if S._incompleto(x)]) == avisos


def montar_campos():
    return [x.split("|")[1:-1] for x in montar()]


def test_nome_do_fornecedor_pela_raiz_do_cnpj(base):
    xml, rodar = base
    filial = FORN[:8] + "000999"
    xml("filial", chave(filial, "55", 1, 540, 9), filial, EMP, "2026-11-12", [it(50)], com_nome=False)
    q, _, _ = rodar()
    assert q["faltando"][0]["nome"] and q["faltando"][0]["doc"] == filial


def test_sugestao_na_compra_so_avisa():
    from app.engine.correcao_validacao import icms_da_nota_vale
    x = dict(cst="000", cfop="1102", vl_item=100.0, bc=100.0, aliq=12.0, icms=12.0)
    s = icms_da_nota_vale(x, dict(cst="020", cfop="1403", aliq=12.0, bc=58.33, icms=7.0, motivo="Cesta."), de_terceiro=True)
    assert (s["cst"], s["cfop"], s["bc"], s["icms"], s["ok"]) == ("000", "1102", 100.0, 12.0, True) and "não muda" in s["motivo"]


def test_sem_cadastro_do_participante_pede_os_dados(base):
    xml, rodar = base
    xml("falta", K_FALTA, EMP, CLI, "2026-11-20", [it(100, 17.0)], com_nome=False)
    q, B, _ = rodar()
    assert nota(B, K_FALTA) is None and q["faltando"][0]["erro"]["falta_part"]
    ref = sf.PREFIXO + K_FALTA
    ruim = dict(acao="lancar", part=dict(nome="CLIENTE", endereco="RUA B", cod_mun="9999999"))
    assert "município" in conferir_escolhas({ref: ruim})
    bom = dict(acao="lancar", part=dict(nome="CLIENTE", endereco="RUA B", cod_mun="4202008"))
    assert conferir_escolhas({ref: bom}) is None
    _, B, r = rodar({ref: bom})
    assert nota(B, K_FALTA) is not None and r["depois"]["erros"] == 0


def test_icms_do_mes_esperado_creditos_e_guia(base):
    """Esperado pela SEFAZ = ICMS das saídas da empresa, sem descontar crédito; os créditos fecham com a guia, por motivo."""
    xml, rodar = base
    m = rodar()[0]["icms_mes"]
    assert (m["esperado"], m["debitos"], m["situacao"], m["guia"]["a_recolher"]) == (85.0, 85.0, "bate", 49.0)
    assert m["creditos"]["destacado"] == m["creditos"]["aceito"] == 36.0 and m["creditos"]["grupos"] == []
    # nota do fornecedor que vira débito não entra no esperado; compra que falta aparece no motivo dela
    xml("dev", K_DEV, FORN, EMP, "2026-11-08", [it(100, cfop="1202")], tp="0")
    xml("compra", K_COMPRA, FORN, EMP, "2026-11-12", [it(50)])
    xml("fim", K_FIM, FORN, EMP, "2026-11-29", [it(70)])
    q, B, _ = rodar({sf.PREFIXO + K_DEV: dict(acao="lancar")})
    m = q["icms_mes"]
    assert (m["esperado"], m["debitos"], m["devolucoes"]["icms"], m["outros_debitos"]) == (85.0, 85.0, 12.0, 0.0)
    c = m["creditos"]
    assert [(x["motivo"], x["n"], x["icms"]) for x in c["grupos"]] == [("mes_seguinte", 1, -8.4), ("faltando", 1, -6.0)]
    assert round(c["destacado"] + sum(x["icms"] for x in c["grupos"]), 2) == c["aceito"] == 36.0
    assert round(m["debitos"] + m["devolucoes"]["icms"] - c["aceito"], 2) == m["guia"]["a_recolher"] == 61.0
    f = c["conferencia"]                                                    # entradas por planilha: SEFAZ e SPED
    assert (f["n"] - f["sped_n"] + f["outras"]["n"], f["outras"]["icms"]) == (2, 0.0)
    assert sum(p["n"] for p in f["planilhas"]) == f["n"] and sum(p["sped_n"] for p in f["planilhas"]) + f["outras"]["n"] == f["sped_n"]
    assert round(sum(p["icms"] for p in f["planilhas"]), 2) == c["destacado"]
    assert round(sum(p["sped_icms"] for p in f["planilhas"]) + f["outras"]["icms"], 2) == c["aceito"]
    # saída que ficou fora do SPED: débito abaixo do esperado
    xml("falta", K_FALTA, EMP, CLI, "2026-11-20", [it(100, 17.0)])
    m = rodar({sf.PREFIXO + K_FALTA: dict(acao="nao_lancar")})[0]["icms_mes"]
    assert (m["esperado"], m["dif"], m["situacao"]) == (102.0, -17.0, "abaixo")


def test_item_a_item_corrige_a_nota_propria_sem_mudar_o_icms(base):
    """CST 20 com base cheia, no meio de um grupo certo do mesmo CST: só o item errado muda, e o ICMS continua o da nota."""
    xml, rodar = base
    xml("sai", K_SAI, EMP, FORN, "2026-11-10", [
        dict(it(400, 17.0), cst="020"), dict(it(100, 17.0), cst="020", bc=41.18, icms=7.0)])
    L = [x.replace("|C190|000|5102|17,00|500,00|500,00|85,00|0|0|0|0||", "|C190|020|5102|17,00|500,00|441,18|75,00|0|0|58,82|0||")
         .replace("|500,00|85,00|0|0|0|0|0|0|0|", "|441,18|75,00|0|0|0|0|0|0|0|") for x in montar()]
    q, B, r = rodar(linhas=L)
    n = nota(B, K_SAI)
    assert [(x[1], x[5], x[6]) for x in n if x[0] == "C190"] == [("000", "400,00", "68,00"), ("020", "41,18", "7,00")]
    assert q["icms_mes"]["dif"] == 0 and q["icms_mes"]["debitos"] == 75.0
    a = next(x for x in r["automaticos"] if x["codigo"] == "CST_ITEM_AUTO")
    assert any(x["codigo"] == "CST_CCE" for x in r["conferidos"])
    assert q["avaliacao"]["corrigidos"] == [dict(codigo="CST_ITEM_AUTO", antes="020", depois="000", n=1)]
    # desfazer deixa o grupo como estava
    _, B, r = rodar({a["ref"]: dict(acao="desfazer")}, linhas=L)
    assert [x[1] for x in nota(B, K_SAI) if x[0] == "C190"] == ["020"]


def test_compra_com_cfop_errado_segue_a_nota_do_fornecedor(base):
    """5.102 lançada como devolução de venda (1.202) vira compra; 5.405 com CST 60 lançada em 1.102 vira 1.403."""
    xml, rodar = base
    xml("ent", K_ENT, FORN, EMP, "2026-11-05", [dict(it(200), qtd=2), dict(
        it(100, cod="P2", desc="CERVEJA PILSEN LATA", ncm="22030000", cfop="5405"), cst="060", bc=0, aliq=0, icms=0)])
    L = [x.replace("|000|1102||200,00|", "|000|1202||200,00|").replace("|000|1102||100,00|12,00|12,00|", "|060|1102||0|0|0|")
         .replace("|C190|000|1102|12,00|300,00|300,00|36,00|0|0|0|0||", "|C190|000|1202|12,00|200,00|200,00|24,00|0|0|0|0||")
         for x in montar()]
    q, B, r = rodar(linhas=L)
    c170 = [(x[9], x[10], x[14]) for x in nota(B, K_ENT) if x[0] == "C170"]
    assert c170 == [("000", "1102", "24,00"), ("060", "1403", "0")]
    refs = {a["ref"]: dict(acao="desfazer") for a in r["automaticos"] if a["codigo"] == "CFOP_ITEM_AUTO"}
    assert len(refs) == 2
    _, B, _ = rodar(refs, linhas=L)
    assert [x[10] for x in nota(B, K_ENT) if x[0] == "C170"] == ["1202", "1102"]


def test_orientacao_do_imposto_pago_a_mais(base):
    """ICMS destacado em produto isento: o débito não muda; vai para a lista de orientação com a nota e o valor."""
    xml, rodar = base
    xml("sai", K_SAI, EMP, FORN, "2026-11-10", [dict(it(500, 17.0), desc="OVOS BRANCOS DZ", ncm="04072100")])
    q, B, r = rodar()
    o = q["avaliacao"]["orientar"]
    assert [(x["tipo"], x["certo"], x["dif"], x["notas"]) for x in o] == [("maior", True, 85.0, ["100"])] and "CST 040" in o[0]["como"]
    assert q["icms_mes"]["debitos"] == 85.0 and [x[1] for x in nota(B, K_SAI) if x[0] == "C190"] == ["000"]
    from openpyxl import load_workbook

    from app.engine.correcao_validacao import gerar_excel
    w = load_workbook(gerar_excel(r, "t.txt", config.DATA_DIR))
    assert {"ICMS do mês", "Orientar o cliente"} <= set(w.sheetnames) and w["Orientar o cliente"]["K2"].value == 85


def test_reclassificacao_com_icms_e_orientada(base):
    xml, rodar = base
    xml("sai", K_SAI, EMP, EMP, "2026-11-10", [it(500, 17.0, cfop="5926")])
    q, _, _ = rodar(linhas=[x.replace("|C190|000|5102|", "|C190|000|5926|") for x in montar()])
    assert [(x["dif"], x["certo"]) for x in q["avaliacao"]["orientar"]] == [(85.0, True)]


def _sped_anterior(tmp_path, chave_ent, assinado):
    """SPED de outubro importado, com a nota de compra dentro."""
    L = [x.replace(K_ENT, chave_ent).replace(K_SAI, chave(EMP, "55", 1, 90, 8))
         for x in montar(ini="01102026", fim="31102026")]
    p = gravar(tmp_path, L, "outubro.txt")
    if assinado:
        p.write_bytes(p.read_bytes() + b"SBRCAAEPDR0" + b"x" * 50)
    importar([p])


@pytest.mark.parametrize("assinado", [True, False])
def test_entrada_em_dobro_sai_quando_o_mes_anterior_esta_assinado(base, tmp_path, assinado):
    _, rodar = base
    _sped_anterior(tmp_path, K_ENT, assinado)
    q, B, r = rodar()
    assert (nota(B, K_ENT) is None) == assinado
    if assinado:
        assert e110(B)[1] == "0,00" or e110(B)[1] == "0"
        assert [(x["numero"], x["tipo"], x["depois"]) for x in q["acertadas"]] == [("500", "dobro", "10/2026")]
        _, B, _ = rodar({sf.PREFIXO + K_ENT: dict(acao="manter")})
        assert nota(B, K_ENT) is not None and e110(B)[1] == "36,00"


def test_uso_e_consumo_aprende_com_os_meses_anteriores():
    """Produto em 1.556 que nos meses anteriores só entrou como revenda volta para revenda; sem histórico, perde o crédito."""
    from app.engine import uso_consumo as uc
    L = [x.split("|")[1:-1] for x in montar()]
    for r in L:
        if r[0] == "C170":
            r[10] = "1556"
    m = uc.carregar(EMP)
    m["meses"] = {"2026-09": dict(uso=[], revenda=[[FORN, "P1", "1"]], vendidos=["X"]),
                  "2026-10": dict(uso=[[FORN, "P2", "3"]], revenda=[[FORN, "P1", "2"], [FORN, "P2", "2"]], vendidos=[])}
    uc.gravar(EMP, m)
    try:
        e = {}
        uc.automaticas(L, e)
        assert {k[-2:]: (v["acao"], v.get("porque")) for k, v in e.items()} == {"P1": ("revenda", "historico"), "P2": ("uso_consumo", None)}
    finally:
        uc._arquivo(EMP).unlink()


def test_icms_do_mes_em_ordem_com_nome_de_outro_mes_e_itens(base, tmp_path):
    """Notas por data e número, com o nome do SPED de outro mês e a referência para abrir os itens."""
    xml, rodar = base
    outro = "11444777000161"
    xml("fim", K_FIM, FORN, EMP, "2026-11-29", [it(70)])
    k = chave(outro, "55", 1, 9, 7)
    xml("cedo", k, outro, EMP, "2026-11-28", [it(500)], com_nome=False)
    xml("cedo2", chave(outro, "55", 1, 8, 7), outro, EMP, "2026-11-29", [it(20)], com_nome=False)
    notas = lambda q: next(g["notas"] for g in q["icms_mes"]["creditos"]["grupos"] if g["motivo"] == "mes_seguinte")  # noqa: E731
    v = notas(rodar()[0])
    assert [x["numero"] for x in v] == ["9", "8", "520"] and v[0]["nome"] == "" and v[0]["doc"] == outro
    importar([gravar(tmp_path, [x.replace("99888777000100", outro).replace("FORNECEDOR TESTE", "ATACADO TESTE").replace(
        K_ENT, chave(outro, "55", 1, 5, 7)).replace(K_SAI, chave(EMP, "55", 1, 90, 8)) for x in montar(ini="01102026", fim="31102026")],
        "outubro.txt")])
    v = notas(rodar()[0])
    assert v[0]["nome"] == "ATACADO TESTE" and v[0]["ref"] == sf.PREFIXO + k and v[0]["ref_nota"] == ""
    with db.tx() as con:
        d = sf.itens_da_sefaz(con, con.execute("SELECT id FROM empresas").fetchone()["id"], k)
    assert [(x["ncm"], x["cfop"], x["cst"], x["bc"], x["aliq"], x["icms"]) for x in d["itens"]] == [("10063021", "5102", "000", 500, 12, 60)]


def test_compra_nao_lancada_que_o_fornecedor_desfez_sai_da_lista(base):
    """A venda de outubro desfeita em novembro: a compra e a nota que a desfaz ficam fora juntas, sem perguntar."""
    xml, rodar = base
    k_out = chave(FORN, "55", 1, 480, 2).replace("422611", "422610", 1)[:43]
    dv = -sum(int(d) * (2 + n % 8) for n, d in enumerate(reversed(k_out))) % 11
    k_out += str(dv if dv < 10 else 0)
    xml("out", k_out, FORN, EMP, "2026-10-29", [it(70)])
    with db.tx() as con:
        emp = con.execute("SELECT id FROM empresas").fetchone()["id"]
        con.execute("INSERT INTO arquivos_sped (empresa_id,tipo,nome,caminho,hash,finalidade,periodo_ini) VALUES "
                    "(?,'EFD_ICMS_IPI','out','','out','original','2026-10-01')", (emp,))
        a = con.execute("SELECT max(id) FROM arquivos_sped").fetchone()[0]
        con.execute("INSERT INTO notas_fiscais (empresa_id,arquivo_id,origem,chave,modelo,numero,data,periodo,ind_oper,ind_emit,"
                    "cnpj_part,vl_doc,vl_icms,cnpj_estab) VALUES (?,?,'SPED_ICMS',?,'55','1','2026-10-02','2026-10','0','1',?,9,1,?)",
                    (emp, a, chave(FORN, "55", 1, 1, 2), FORN, EMP))
    q, _, _ = rodar()
    assert [x["numero"] for x in q["mes_anterior"]] == ["480"] and q["pendentes"] == 1       # sem a nota que desfaz: pergunta
    xml("dev", K_DEV, FORN, EMP, "2026-11-03", [it(70, cfop="1202")], tp="0", ref=k_out)
    q, B, _ = rodar()
    assert sorted(x["numero"] for x in q["fora"]) == ["480", "530"] and q["pendentes"] == 0 and not q["mes_anterior"]
    assert "nota 530" in next(x for x in q["fora"] if x["numero"] == "480")["motivo"]
    assert nota(B, k_out) is None and nota(B, K_DEV) is None
    q, B, _ = rodar({sf.PREFIXO + k_out: dict(acao="lancar", data="2026-11-02")})     # chegou: entra a compra e sai a devolução
    assert nota(B, k_out)[0][1] == "0" and nota(B, K_DEV)[0][1] == "1" and e110(B)[:2] == ("93,40", "44,40")


@pytest.mark.parametrize("n_retirada,cfop,cfop_ret,lista", [
    (505, "5102", "1202", "faltando"),          # número menor no mesmo dia: não pode desfazer a venda
    (530, "5102", "1202", "fora"),              # número maior: desfaz
    (505, "5908", "1909", "faltando"),          # troca de freezer: levou o velho e deixou o novo
    (530, "5908", "1909", "faltando"),          # a mesma troca, com a retirada emitida depois
])
def test_retirada_do_mesmo_valor_nao_desfaz_a_nota(base, n_retirada, cfop, cfop_ret, lista):
    xml, rodar = base
    k_ret, ref = chave(FORN, "55", 1, n_retirada, 6), sf.PREFIXO + K_COMPRA
    with db.tx() as con:                                       # SPED de outubro lido: a decisão não depende de pergunta
        emp = con.execute("SELECT id FROM empresas").fetchone()["id"]
        con.execute("INSERT INTO arquivos_sped (empresa_id,tipo,nome,caminho,hash,finalidade,periodo_ini) VALUES "
                    "(?,'EFD_ICMS_IPI','out','','out','original','2026-10-01')", (emp,))
        a = con.execute("SELECT max(id) FROM arquivos_sped").fetchone()[0]
        con.execute("INSERT INTO notas_fiscais (empresa_id,arquivo_id,origem,chave,modelo,numero,data,periodo,ind_oper,ind_emit,"
                    "cnpj_part,vl_doc,vl_icms,cnpj_estab) VALUES (?,?,'SPED_ICMS',?,'55','1','2026-10-02','2026-10','0','1',?,9,1,?)",
                    (emp, a, chave(FORN, "55", 1, 1, 2), FORN, EMP))
    xml("nova", K_COMPRA, FORN, EMP, "2026-11-12", [it(900, cfop=cfop, cod="F1", desc="FREEZER 410LT", ncm="84183000")])
    xml("ret", k_ret, FORN, EMP, "2026-11-12", [it(900, cfop=cfop_ret, cod="F1", desc="FREEZER 410LT", ncm="84183000")], tp="0")
    q, B, _ = rodar()
    assert "510" in [x["numero"] for x in q[lista]] and nota(B, k_ret) is None
    if lista == "fora":
        return
    q, B, r = rodar({ref: dict(acao="lancar", data="2026-11-13")})
    assert nota(B, K_COMPRA)[0][1] == "0" and nota(B, k_ret) is None and r["depois"]["erros"] == 0
    B2 = rodar({ref: dict(acao="lancar", data="2026-11-13")}, linhas=linhas_de(B))[1]    # a cópia não traz a retirada como saída
    assert nota(B2, K_COMPRA) == nota(B, K_COMPRA) and nota(B2, k_ret) is None


@pytest.mark.parametrize("cst", ["000", "041"])
def test_comodato_entra_sem_credito(base, cst):
    xml, rodar = base
    i = dict(it(900, 17.0, "5908", cod="F1", desc="FREEZER 410LT", ncm="84183000"), cst=cst)
    if cst == "041":
        i.update(bc=0, aliq=0, icms=0)
    xml("como", K_COMPRA, FORN, EMP, "2026-11-12", [i])
    q, B, r = rodar({sf.PREFIXO + K_COMPRA: dict(acao="lancar", data="2026-11-14")})
    n = nota(B, K_COMPRA)
    assert [n[1][k] for k in (9, 10, 12, 14)] == ["090" if cst == "000" else "041", "1908", "0", "0"]
    assert e110(B)[1] == "36,00" and r["depois"]["erros"] == 0 and n[0][10] == "14112026"
    assert next(x for x in B if x[0] == "0200" and "FREEZER" in x[2])[6] == "99"
    B2 = rodar(linhas=linhas_de(B))[1]                                                   # validar a cópia não devolve o crédito
    assert nota(B2, K_COMPRA) == n and e110(B2)[1] == "36,00"


def test_comodato_em_outras_entradas_por_escolha(base):
    """Bem em comodato lançado em 1.949: sem crédito, e o programa não volta para 1.908 nem devolve o crédito."""
    xml, rodar = base
    xml("como", K_COMPRA, FORN, EMP, "2026-11-12", [it(900, 17.0, "5908", cod="F1", desc="FREEZER 410LT", ncm="84183000")])
    ref = sf.PREFIXO + K_COMPRA
    q, B, r = rodar({ref: dict(acao="lancar", data="2026-11-14", cfop="949")})
    n = nota(B, K_COMPRA)
    assert [n[1][k] for k in (9, 10, 12, 14)] == ["090", "1949", "0", "0"] and n[-1][2] == "1949"
    assert e110(B)[1] == "36,00" and r["depois"]["erros"] == 0
    assert rodar(linhas=linhas_de(B), tela=False)[1] == B                                 # a cópia, com a decisão lembrada
    sf._arq(EMP, "2026-11").unlink()
    assert rodar(linhas=linhas_de(B))[1] == B                                            # e em outra instalação
    B2 = rodar({ref: dict(acao="lancar", data="2026-11-14")}, linhas=linhas_de(B))[1]      # desfeito na tela
    assert nota(B2, K_COMPRA)[1][10] == "1908" and e110(B2)[1] == "36,00"
    assert "CFOP" in sf.conferir(ref, dict(acao="lancar", cfop="102"))


def test_adiada_para_o_mes_seguinte_volta_nele(base):
    xml, rodar = base
    xml("jti", K_COMPRA, FORN, EMP, "2026-11-12", [it(50)])
    q, B, _ = rodar({sf.PREFIXO + K_COMPRA: dict(acao="mes_seguinte")})
    assert nota(B, K_COMPRA) is None and [x["numero"] for x in q["mes_seguinte"]] == [K_COMPRA[25:34].lstrip("0")] and q["pendentes"] == 0
    xml("dez", chave(FORN, "55", 1, 999, 3).replace("422611", "422612", 1), FORN, EMP, "2026-12-03", [it(10)])
    dez = [x.replace("01112026|30112026", "01122026|31122026") for x in montar()]
    q, B, _ = rodar(linhas=dez)
    x = next(x for x in q["mes_anterior"] if x["chave"] == K_COMPRA)
    assert "Você marcou em 11/2026" in x["motivo"] and nota(B, K_COMPRA) is None


def test_comodato_lancado_como_compra_perde_o_credito(base):
    xml, rodar = base
    xml("ent", K_ENT, FORN, EMP, "2026-11-05", [dict(it(200, cfop="5908", desc="FREEZER", ncm="84183000"), qtd=2),
                                                dict(it(100, cod="P2", desc="FEIJAO", ncm="07133319"), qtd=10)])
    _, B, r = rodar()
    assert [(x[9], x[10], x[14]) for x in nota(B, K_ENT) if x[0] == "C170"] == [("090", "1908", "0"), ("000", "1102", "12,00")]
    assert e110(B)[1] == "12,00" and r["depois"]["erros"] == 0


# ------------------------------------------------------------------ crédito do fornecedor do Simples (C197 e DCIP)
TXT_SN = ("DOCUMENTO EMITIDO POR ME OU EPP OPTANTE PELO SIMPLES NACIONAL. PERMITE O APROVEITAMENTO DO CRÉDITO DE ICMS NO VALOR DE "
          "R$ {}; CORRESPONDENTE À ALÍQUOTA DE {}%, NOS TERMOS DO ART. 23 DA LC 123/2006")


@pytest.mark.parametrize("txt,esperado", [
    (TXT_SN.format("4,34", "1,36"), (4.34, 1.36)), (TXT_SN.format("1.204,50", "3,9"), (1204.5, 3.9)),
    ("Permite o aproveitamento de credito de ICMS correspondente a aliquota de 2.56%", (0.0, 2.56)),
    ("Empresa do Simples Nacional. Não gera direito a crédito de ICMS e IPI. Desconto 5%", (0.0, 0.0)), ("", (0.0, 0.0))])
def test_credito_nas_informacoes_complementares(txt, esperado):
    from app.parsers.nfe_xml import credito_no_texto
    assert credito_no_texto(txt) == esperado


def _xml_simples(base, tmp_path, csosn="101", cred="", inf=""):
    """A compra K_ENT (300,00, com 36,00 de crédito no SPED) vira nota de fornecedor do Simples."""
    import re as _re
    p = tmp_path / "xml" / "ent.xml"
    t = p.read_text(encoding="utf-8")
    um = (f"<ICMSSN><orig>0</orig><CSOSN>{csosn}</CSOSN>" + (f"<vCredICMSSN>{cred}</vCredICMSSN>" if cred else "") + "</ICMSSN>")
    t = _re.sub(r"<ICMS>.*?</ICMS>", f"<ICMS>{um}</ICMS>", t, flags=_re.S)
    if inf:
        t = t.replace("</infNFe>", f"<infAdic><infCpl>{inf}</infCpl></infAdic></infNFe>")
    p.write_text(t, encoding="utf-8")


def _simples(B):
    i = next(i for i, x in enumerate(B) if x[0] == "C100" and x[8] == K_ENT)
    j = i + 1
    while B[j][0] not in ("C100", "C990"):
        j += 1
    n = B[i:j]
    return n, [x for x in n if x[0] == "C197"]




def test_credito_do_simples_vai_no_c197_uma_vez_so(base, tmp_path):
    _xml_simples(base, tmp_path, inf=TXT_SN.format("4,08", "1,36"))
    q, B, r = base[1]()
    n, aj = _simples(B)
    assert [x[0] for x in n][-3:] == ["C195", "C197", "C197"] and {x[1] for x in aj} == {"SC10000099"}
    assert round(sum(float(x[6].replace(",", ".")) for x in aj), 2) == 4.08
    assert all(x[9] == "090" and x[12:15] == ["0", "0", "0"] for x in n if x[0] == "C170")
    assert [x[5:7] for x in n if x[0] == "C190"] == [["0,00", "0,00"]] and n[0][20:22] == ["0,00", "0,00"]
    a = next(x for x in B if x[0] == "E110")
    assert (a[1], a[5], a[6], a[12]) == ("85,00", "0,00", "4,08", "80,92") and r["depois"]["erros"] == 0
    assert [(x["numero"], x["base"], x["aliq"], x["icms"], x["conferir"]) for x in q["simples"]["notas"]] == [("500", 300.0, 1.36, 4.08, False)]
    im = q["icms_mes"]
    assert im["creditos"]["aceito"] == 4.08 and im["creditos"]["simples"]["icms"] == 4.08 and im["outros_creditos"] == 0
    assert not q["credito"] and not q["menor"]
    assert any(x[0] == "0460" and x[1] == n[-3][1] and "Simples Nacional" in x[2] for x in B)
    # validar a cópia corrigida não lança de novo
    q, B2, r = base[1](linhas=linhas_de(B))
    assert B2 == B and r["mudancas"] == [] and q["simples"]["icms"] == 4.08
    # e o Excel leva a lista da DCIP
    from openpyxl import load_workbook
    from app.engine.correcao_validacao import gerar_excel
    ws = load_workbook(gerar_excel(r, "x.txt", tmp_path))["Crédito do Simples para a DCIP"]
    assert [ws.cell(3, 1).value, ws.cell(3, 10).value] == ["Total para a DCIP (tipo 2, subtipo 92)", 4.08]


def test_simples_sem_o_valor_na_nota_mantem_e_avisa(base, tmp_path):
    _xml_simples(base, tmp_path)
    q, B, _ = base[1]()
    assert sum(float(x[6].replace(",", ".")) for x in _simples(B)[1]) == 36
    assert q["simples"]["notas"][0]["conferir"] and [x["simples"] for x in q["credito"]] == [True]
    # a pessoa pode ficar só com o que a planilha mostra
    q, B, _ = base[1]({sf.PREFIXO + K_ENT: dict(acao="credito_nota")})
    assert not _simples(B)[1] and [x["numero"] for x in q["simples"]["possiveis"]] == ["500"] and e110(B)[1] == "0,00"


def test_xml_completa_a_planilha_com_o_credito_do_simples(base, tmp_path):
    _xml_simples(base, tmp_path)
    base[1]()
    _xml_simples(base, tmp_path, cred="1.50")
    q, B, _ = base[1]()
    assert q["simples"]["icms"] == 3.0 and not q["simples"]["notas"][0]["conferir"]


def _c197_anterior(tmp_path, aliq, icms):
    """SPED de outubro assinado, com o crédito do Simples do fornecedor em C197."""
    L, out = montar(ini="01102026", fim="31102026"), []
    k = chave(FORN, "55", 1, 400, 8)
    dentro = False
    for x in L:
        x = x.replace(K_ENT, k).replace(K_SAI, chave(EMP, "55", 1, 90, 8))
        if dentro and x.startswith(("|C100|", "|C990|")):
            out += ["|C195|1||", f"|C197|SC10000099||P1|300,00|{aliq}|{icms}|0,00|"]
            dentro = False
        dentro = dentro or k in x
        out.append(x)
    p = gravar(tmp_path, out, "outubro.txt")
    p.write_bytes(p.read_bytes() + b"SBRCAAEPDR0" + b"x" * 50)
    importar([p])


def _sem_nota_na_sefaz(aliq, itens):
    """SPED com a compra fora das planilhas (outra chave) e a alíquota dada; itens = ICMS de cada item."""
    outra = chave(FORN, "55", 1, 501, 7)
    L = []
    c170 = iter(itens)
    for x in montar():
        f = x.split("|")
        if f[1] == "C100" and f[9] == K_ENT:
            f[8], f[9], f[22] = "501", outra, f"{sum(itens):.2f}".replace(".", ",")
            atual = True
        elif f[1] == "C100":
            atual = False
        elif f[1] == "C170" and atual:
            f[14], f[15] = aliq, f"{next(c170):.2f}".replace(".", ",")
        elif f[1] == "C190" and atual:
            f[4], f[7] = aliq, f"{sum(itens):.2f}".replace(".", ",")
        elif f[1] == "E110":
            s, d = sum(itens), 85 - sum(itens)
            f[6], f[11], f[13] = (f"{v:.2f}".replace(".", ",") for v in (s, d, d))
        elif f[1] == "E116":
            f[3] = f"{85 - sum(itens):.2f}".replace(".", ",")
        L.append("|".join(f))
    return L, outra


def test_simples_fora_das_planilhas_segue_o_sped_anterior(base, tmp_path):
    (tmp_path / "xml" / "ent.xml").unlink()
    _c197_anterior(tmp_path, "1,36", "4,08")
    # a alíquota de antes: mantém o valor
    L, k = _sem_nota_na_sefaz("1,36", [2.72, 1.36])
    q, B, _ = base[1](linhas=L)
    assert [(x["numero"], x["icms"], x["conferir"]) for x in q["simples"]["notas"]] == [("501", 4.08, False)]
    # o valor do crédito (4,08) digitado como alíquota: refaz, e dá para manter
    L, k = _sem_nota_na_sefaz("4,08", [8.16, 4.08])
    q, B, _ = base[1](linhas=L)
    assert (q["simples"]["icms"], q["simples"]["notas"][0]["aliq"]) == (4.08, 1.36)
    q, B, _ = base[1]({sf.PREFIXO + k: dict(acao="manter")}, linhas=L)
    assert q["simples"]["icms"] == 12.24
    # outra alíquota: mantém e pede para conferir
    q, B, _ = base[1](linhas=_sem_nota_na_sefaz("2,00", [4.0, 2.0])[0])
    assert q["simples"]["icms"] == 6.0 and q["simples"]["notas"][0]["conferir"]
    # alíquota normal de ICMS não é crédito do Simples
    q, B, _ = base[1](linhas=_sem_nota_na_sefaz("12,00", [24.0, 12.0])[0])
    assert q["simples"]["n"] == 0


def test_fornecedor_so_com_notas_sem_direito_perde_o_credito(base, tmp_path):
    _xml_simples(base, tmp_path, csosn="102")
    L, k = _sem_nota_na_sefaz("1,36", [2.72, 1.36])
    q, B, _ = base[1](linhas=L)
    assert q["simples"]["n"] == 0 and [(x["numero"], x["tirado"]) for x in q["simples"]["possiveis"]] == [("501", True)]
    q, B, _ = base[1]({sf.PREFIXO + k: dict(acao="manter")}, linhas=L)
    assert q["simples"]["icms"] == 4.08 and q["simples"]["notas"][0]["conferir"]


def test_texto_da_nota_que_nega_o_credito_vence_o_csosn(base, tmp_path):
    """CSOSN 101 e pCredSN preenchido, sem valor, com "não gera direito a crédito" no infAdFisco: sem crédito."""
    _xml_simples(base, tmp_path)
    base[1]()                                              # primeiro sem o texto, como a planilha: mantém o do SPED
    p = tmp_path / "xml" / "ent.xml"
    t = p.read_text(encoding="utf-8").replace("<CSOSN>101</CSOSN>", "<CSOSN>101</CSOSN><pCredSN>4.0000</pCredSN><vCredICMSSN>0.00</vCredICMSSN>")
    p.write_text(t.replace("</infNFe>", "<infAdic><infAdFisco>OPTANTE PELO SIMPLES NACIONAL.|NAO GERA DIREITO A CREDITO FISCAL DE ISS, ICMS "
                           "E DE IPI.|</infAdFisco></infAdic></infNFe>"), encoding="utf-8")
    q, B, _ = base[1]()
    assert not _simples(B)[1] and q["simples"]["n"] == 0 and e110(B)[1] == "0,00"
    assert [x["definitivo"] for x in q["simples"]["possiveis"]] == [True] and not q["credito"]


def test_compra_de_produto_isento_na_venda_fica_sem_credito(base):
    """RICMS/SC, art. 35, II: farinha, feijão e arroz isentos na venda a consumidor; sai sozinho, com desfazer."""
    xml, rodar = base
    feijao = [x.replace("FEIJAO 1KG", "FEIJAO PRETO 1KG") for x in montar()]
    xml("ent", K_ENT, FORN, EMP, "2026-11-05", [dict(it(200), qtd=2), dict(it(100, cod="P2", desc="FEIJAO PRETO 1KG", ncm="07133319"), qtd=10)])
    xml("falta", K_FALTA, EMP, CLI, "2026-11-12", [dict(it(30, 0.0, cod="P2", desc="FEIJAO PRETO 1KG", ncm="07133319"), cst="040", bc=0)])

    def itens(B):
        return [(r[9][1:], r[14]) for r in nota(B, K_ENT) if r[0] == "C170"]
    q, B, r = rodar(linhas=feijao)
    # o arroz foi vendido com débito no mês e mantém o crédito; o feijão não
    assert itens(B) == [("00", "24,00"), ("90", "0")] and r["isento_credito"]["icms"] == 12.0
    assert [(z["motivo"], z["icms"]) for z in q["icms_mes"]["creditos"]["grupos"]] == [("isento", -12.0)]
    copia = ["|" + "|".join(x) + "|" for x in B]
    assert rodar(linhas=copia)[1] == B                                              # a cópia não muda de novo
    assert conferir_escolhas({"ISC#": {"acao": "x"}}) and conferir_escolhas({"ISC#": {"acao": "manter"}}) is None
    for linhas in (feijao, copia):                                                   # desfazer, no original e na cópia
        _, B2, r = rodar({"ISC#": {"acao": "manter"}}, linhas=linhas)
        assert itens(B2) == [("00", "24,00"), ("00", "12,00")] and r["isento_credito"]["acao"] == "manter"
    assert itens(rodar({"ISC#": {"acao": "tirar"}}, linhas=feijao)[1])[1] == ("90", "0")


def test_credito_proporcional_da_compra_cheia_vendida_a_7(base):
    """RICMS/SC, art. 30: compra de produto da cesta vendido só a 7% fica com 58,333% do destacado."""
    xml, rodar = base
    P2 = dict(cod="P2", desc="MACARRAO PARAFUSO 1KG", ncm="19021900")
    linhas = [x.replace("FEIJAO 1KG", "MACARRAO PARAFUSO 1KG").replace("|07133319|", "|19021900|") for x in montar()]
    xml("ent", K_ENT, FORN, EMP, "2026-11-05", [dict(it(200), qtd=2), dict(it(100, **P2), qtd=10)])

    def itens(B):
        return [(r[9][1:], r[12], r[14]) for r in nota(B, K_ENT) if r[0] == "C170"]
    v7 = dict(it(120, **P2), cst="020", bc=70, icms=8.4)
    inteiro, prop = ("00", "100,00", "12,00"), ("20", "58,33", "7,00")
    xml("falta", K_FALTA, EMP, CLI, "2026-11-12", [v7])
    q, B, r = rodar(linhas=linhas)
    assert itens(B) == [("00", "200,00", "24,00"), prop] and r["depois"]["erros"] == 0
    assert r["proporcional_credito"]["icms"] == 5.0 and r["proporcional_credito"]["notas"] == ["500"]
    assert [(z["motivo"], z["icms"]) for z in q["icms_mes"]["creditos"]["grupos"]] == [("proporcional", -5.0)]
    copia = linhas_de(B)
    _, B2, r = rodar(linhas=copia)
    assert B2 == B and r["proporcional_credito"]["icms"] == 5.0                      # a cópia não é reduzida de novo
    assert conferir_escolhas({"PRC#": {"acao": "x"}}) and conferir_escolhas({"PRC#": {"acao": "manter"}}) is None
    for L in (linhas, copia):
        assert itens(rodar({"PRC#": {"acao": "manter"}}, linhas=L)[1])[1] == inteiro
    rodar({"PRC#": {"acao": "tirar"}}, linhas=linhas)
    xml("outra", chave(EMP, "55", 1, 102, 7), EMP, CLI, "2026-11-13", [it(120, **P2)])
    assert itens(rodar(linhas=linhas)[1])[1] == inteiro                              # vendido também sem redução: inteiro


def test_credito_proporcional_da_compra_que_ja_veio_a_7(base):
    """Decisão da usuária (23/12/2026): reduz também o crédito que já veio com a base reduzida; a cópia não muda."""
    xml, rodar = base
    P2 = dict(cod="P2", desc="MACARRAO PARAFUSO 1KG", ncm="19021900")
    linhas = [x.replace("FEIJAO 1KG", "MACARRAO PARAFUSO 1KG").replace("|07133319|", "|19021900|") for x in montar()]
    xml("ent", K_ENT, FORN, EMP, "2026-11-05", [dict(it(200), qtd=2), dict(it(100, **P2), qtd=10, cst="020", bc=58.33, icms=7.0)])
    xml("falta", K_FALTA, EMP, CLI, "2026-11-12", [dict(it(120, **P2), cst="020", bc=70, icms=8.4)])
    _, B, r = rodar(linhas=linhas)
    assert [(x[9], x[12], x[14]) for x in nota(B, K_ENT) if x[0] == "C170"][1] == ("020", "34,03", "4,08")
    assert r["depois"]["erros"] == 0 and rodar(linhas=linhas_de(B))[1] == B


def test_itens_mostram_como_ficou_com_o_original_ao_lado():
    from app.engine.correcao_validacao import icms_da_nota_vale, itens_como_ficou
    c = "C100|0|1|F1|55|00|1|77|{}|10112026|10112026|100,00".format("4" * 44).split("|")
    i1 = "C170|1|A||1|UN|60,00|0|0|{}|1102|1102|{}|{}|{}|0|0|0".split("|")
    i2 = "C170|2|B||1|UN|40,00|0|0|000|1102|1102|40,00|12,00|4,80|0|0|0".split("|")
    cab = [["0000"] + [""] * 7 + ["SC"], ["0200", "A", "FARINHA"], ["0200", "B", "BISCOITO"]]
    item = lambda *v: [x if x != "{}" else v2.pop(0) for v2 in [list(v)] for x in i1]  # noqa: E731
    L0 = cab + [c, item("000", "60,00", "12,00", "7,20"), i2]
    L1 = cab + [c, item("090", "0", "0", "0"), i2]
    d = itens_como_ficou(L0, L1, "0|1|F1|55|1|77")
    a, b = d["itens"]
    assert d["corrigido"] and a["cst"] == "090" and a["icms"] == 0 and a["antes"]["cst"] == "000" and a["antes"]["icms"] == 7.2
    assert "antes" not in b
    assert itens_como_ficou(L0, [], "0|1|F1|55|1|77")["itens"][0]["cst"] == "000"          # sem arquivo corrigido
    # monofásico, diferimento e crédito proporcional não recebem sugestão de outro CST
    for cst, novo, bc in (("061", "060", 0), ("151", "100", 100), ("590", "500", 58.33)):
        x = dict(cst=cst, cfop="1102", aliq=12.0 if bc else 0, bc=bc, icms=bc * .12, vl_item=100, vl_desc=0)
        assert icms_da_nota_vale(x, dict(cst=novo, cfop="1102", aliq=x["aliq"], bc=bc, icms=x["icms"]), de_terceiro=True)["ok"]


def test_copia_corrigida_em_outro_computador_nao_reduz_de_novo(base, tmp_path):
    """Sem a memória da máquina e sem a planilha: o próprio arquivo mostra que o crédito já foi reduzido."""
    import re

    from app.engine.uso_consumo import carregar, gravar as guardar_memoria
    xml, rodar = base
    (tmp_path / "xml" / "ent.xml").unlink()
    P2 = dict(cod="P2", desc="MACARRAO PARAFUSO 1KG", ncm="19021900")
    linhas = [x.replace("FEIJAO 1KG", "MACARRAO PARAFUSO 1KG").replace("|07133319|", "|19021900|") for x in montar()]
    xml("falta", K_FALTA, EMP, CLI, "2026-11-12", [dict(it(120, **P2), cst="020", bc=70, icms=8.4)])

    def item(L, bc, icms, cst):                                # P2 na compra, com o crédito dado; a nota não está na planilha
        out = []
        for x in L:
            c = x.split("|")
            if len(c) > 15 and c[1] == "C170" and c[3] == "P2" and c[11][0] == "1":
                c[10], c[13], c[14], c[15] = cst, bc, "12,00", icms
            out.append("|".join(c))
        return out

    def credito(L):
        guardar_memoria(EMP, dict(carregar(EMP), proporcional_itens={}))
        return [(r[9], r[14]) for r in nota(rodar(linhas=L)[1], K_ENT) if r[0] == "C170"][1]
    merc = next(float(x.split("|")[7].replace(",", ".")) for x in linhas if re.match(r"\|C170\|\d+\|P2\|", x))
    v = lambda n: f"{n:.2f}".replace(".", ",")  # noqa: E731
    f = 7 / 12
    assert credito(item(linhas, v(merc * f), v(merc * .07), "020")) == ("020", v(round(merc * f, 2) * .58333 * .12))
    assert credito(item(linhas, v(merc * f), v(merc * .07), "090")) == ("090", v(merc * .07))      # reduzido da base cheia
    assert credito(item(linhas, v(merc * f * f), v(merc * .07 * f), "020")) == ("020", v(merc * .07 * f))


def test_decisao_da_tela_gravada_no_arquivo_vale_em_outro_computador(base):
    """Item que era uso e consumo e voltou para revenda sem crédito: outra instalação, sem a decisão guardada, não muda."""
    _, rodar = base
    L = []
    for x in montar():
        c = x.split("|")
        if len(c) > 15 and c[1] == "C170" and c[3] == "P2" and c[11][0] == "1":
            c[10], c[11], c[12], c[13], c[14], c[15] = "090", "1102", "1556", "0", "0", "0"
        L.append("|".join(c))
    B = rodar(linhas=L)[1]
    assert [(r[9], r[14]) for r in nota(B, K_ENT) if r[0] == "C170"][1] == ("090", "0")
