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
    xml("ent", K_ENT, FORN, EMP, "2026-11-05", [dict(it(200), qtd=2), dict(it(100, cod="P2", desc="FEIJAO", ncm="07133319"))])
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
    outro = [x.replace("|200,00|0|0|000|1102|", "|190,00|0|0|000|1102|") for x in L]    # itens diferentes: só avisa
    assert outro != L
    q, B, _ = rodar(linhas=outro)
    assert [x["dif_icms"] for x in q["credito"]] == [10.0] and e110(B)[1] == "46,00" and q["pendentes"] == 0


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


def test_icms_esperado_pela_sefaz_x_sped():
    """O alerta compara os dois lados e separa o crédito das compras com ST."""
    def q(icms_ent=40.0, tem=True):
        t = lambda o, a, b, conta: dict(oper=o, modelo="NF-e", sefaz=dict(icms=a), sped=dict(icms=b, n=1), tem_sefaz=tem or o == "1",  # noqa: E731
                                        bate=not conta, conta=conta)
        c = [dict(texto="prováveis notas do mês seguinte", notas=1, icms=icms_ent - 40.0)] if icms_ent != 40.0 else []
        return dict(cred_st=5.0, totais=[t("1", 100.0, 100.0, []), t("0", 40.0, icms_ent, c)])
    a = lambda v: dict(a_recolher=v, saldo_credor_transportar=0.0)  # noqa: E731
    e = sf.esperado(q(30.0), a(70.0))
    assert (e["esperado"], e["esperado_sem_st"], e["dif"], e["situacao"]) == (60.0, 65.0, 10.0, "ok")
    assert [p["valor"] for p in e["partes"]] == [10.0]
    assert sf.esperado(q(), a(60.0))["situacao"] == "abaixo_st"
    e = sf.esperado(q(42.0), a(55.0))
    assert e["situacao"] == "abaixo" and [p["valor"] for p in e["partes"]] == [-2.0, -3.0]
    assert sf.esperado(q(tem=False), a(60.0))["incompleto"] == ["NF-e de entrada"]
    assert sf.esperado(None, a(1.0)) is None
