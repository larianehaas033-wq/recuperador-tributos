"""Melhorias do Corrigir SPED pelo SEFAZ: nota do fim do mês anterior lançada no mês seguinte, participante
cadastrado pelo XML, forma de pagamento e frete do XML, e sugestão para o crédito menor que o destacado.
Dados fictícios."""
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.engine import ajuste_sped as aj  # noqa: E402
from app.engine import cruzamento as cz  # noqa: E402
from app.importador import importar  # noqa: E402
from tests import fixtures as fx  # noqa: E402
from tests.test_cruzamento import c100, c170  # noqa: E402

EMP = "74717273000150"
FORN = "74757677000160"      # está no 0150
NOVO = "74787980000170"      # só no XML


def _k(emit, n, ym="2411"):
    return f"42{ym}{emit}55001{n:09d}1{n:08d}"


K_FIM_OUT = _k(FORN, 301, "2410")   # emitida 30/10, não lançada em out nem em nov
K_NOVO = _k(NOVO, 302)               # fornecedor fora do 0150
K_CRED = _k(FORN, 303)               # crédito menor: revenda (pode lançar) e uso e consumo (vedado)
K_ANT = _k(FORN, 305, "2410")        # emitida em outubro, escriturada em novembro
K_DEV = _k(FORN, 306)                # nota do fornecedor com CFOP 2.202 (devolução recebida por ele): saída da loja


def _sped(p: Path, ini: str, fim: str, notas_c: list[str]) -> Path:
    L0 = [fx._l("0000", "019", "0", ini, fim, "MERCADO MELHORIA LTDA", EMP, "", "SC", "255000004", "4202008", "", "",
                "A", "1"),
          fx._l("0001", "0"),
          fx._l("0150", "F1", "FORNECEDOR", "1058", FORN, "", "", "4202008", "", "", "", "", ""),
          fx._l("0190", "UN", "UNIDADE"),
          fx._l("0200", "A1", "ARROZ 5KG", "", "", "UN", "00", "10063021", "", "10", "", "", ""),
          fx._l("0200", "A2", "CHOCOLATE 90G", "", "", "UN", "00", "18063210", "", "18", "", "", ""),
          fx._l("0200", "A9", "DETERGENTE", "", "", "UN", "07", "34022000", "", "34", "", "", "")]
    L0.append(fx._l("0990", str(len(L0) + 1)))
    C = [fx._l("C001", "0")] + notas_c
    C.append(fx._l("C990", str(len(C) + 1)))
    E = [fx._l("E001", "0"), fx._l("E100", ini, fim),
         fx._l("E110", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0", "0"), fx._l("E990", "4")]
    corpo = L0 + C + E
    cont = Counter(x.split("|")[1] for x in corpo)
    tipos = sorted(cont) + ["9001", "9900", "9990", "9999"]
    nove = [fx._l("9001", "0")] + [fx._l("9900", t, str(cont.get(t, 1) if t != "9900" else len(tipos)))
                                    for t in tipos] + [fx._l("9990", str(len(tipos) + 3))]
    linhas = corpo + nove
    linhas.append(fx._l("9999", str(len(linhas) + 1)))
    p.write_text("\n".join(linhas) + "\n", encoding="latin-1")
    return p


def _xml(chave, emit, nome, data, itens, ind_pag="1", mod_frete="1"):
    dets = "".join(f"""<det nItem="{i}"><prod><cProd>{it['cod']}</cProd><xProd>{it['desc']}</xProd><NCM>{it['ncm']}</NCM>
<CFOP>{it['cfop']}</CFOP><uCom>UN</uCom><qCom>1</qCom><vProd>{it['vl']:.2f}</vProd></prod><imposto><ICMS><ICMS00>
<orig>0</orig><CST>00</CST><vBC>{it['vl']:.2f}</vBC><pICMS>12.00</pICMS><vICMS>{it['vl'] * 0.12:.2f}</vICMS></ICMS00></ICMS>
</imposto></det>""" for i, it in enumerate(itens, 1))
    tot = sum(it["vl"] for it in itens)
    return f"""<?xml version="1.0" encoding="UTF-8"?><nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe>
<infNFe Id="NFe{chave}"><ide><mod>55</mod><serie>1</serie><nNF>{int(chave[25:34])}</nNF>
<dhEmi>{data}T10:00:00-03:00</dhEmi><tpNF>1</tpNF></ide>
<emit><CNPJ>{emit}</CNPJ><xNome>{nome}</xNome><enderEmit><xLgr>RUA DAS FLORES</xLgr><nro>100</nro><xBairro>CENTRO</xBairro>
<cMun>4205407</cMun><UF>SC</UF></enderEmit><IE>255111222</IE><CRT>3</CRT></emit>
<dest><CNPJ>{EMP}</CNPJ><xNome>MERCADO MELHORIA LTDA</xNome><enderDest><UF>SC</UF></enderDest></dest>{dets}
<total><ICMSTot><vICMS>{tot * 0.12:.2f}</vICMS><vST>0</vST><vNF>{tot:.2f}</vNF></ICMSTot></total>
<transp><modFrete>{mod_frete}</modFrete></transp><pag><detPag><indPag>{ind_pag}</indPag><tPag>15</tPag>
<vPag>{tot:.2f}</vPag></detPag></pag></infNFe></NFe><protNFe><infProt><chNFe>{chave}</chNFe><cStat>100</cStat>
</infProt></protNFe></nfeProc>"""


ARROZ = dict(cod="X1", desc="ARROZ", ncm="10063021", cfop="5102", vl=100)
CHOC = dict(cod="X2", desc="CHOCOLATE 90G", ncm="18063210", cfop="5102", vl=100)
DETERG = dict(cod="X9", desc="DETERGENTE", ncm="34022000", cfop="5102", vl=50)

db.init()
_pasta = TMP / "xml"
_pasta.mkdir()
(_pasta / "fim.xml").write_text(_xml(K_FIM_OUT, FORN, "FORNECEDOR", "2024-10-30", [ARROZ]), encoding="utf-8")
(_pasta / "novo.xml").write_text(_xml(K_NOVO, NOVO, "DISTRIBUIDORA NOVA LTDA", "2024-11-10", [ARROZ], ind_pag="0",
                                      mod_frete="9"), encoding="utf-8")
(_pasta / "dev.xml").write_text(_xml(K_DEV, FORN, "FORNECEDOR", "2024-11-14",
                                     [dict(cod="X1", desc="ARROZ", ncm="10063021", cfop="2202", vl=100)]).replace(
    "<tpNF>1</tpNF>", "<tpNF>0</tpNF>"), encoding="utf-8")
(_pasta / "cred.xml").write_text(_xml(K_CRED, FORN, "FORNECEDOR", "2024-11-12", [CHOC, DETERG]), encoding="utf-8")
_out = _sped(TMP / "out.txt", "01102024", "31102024", [])
_nov = _sped(TMP / "nov.txt", "01112024", "30112024", [
    c100("0", "1", "F1", "303", K_CRED, "12112024", 150, 0),
    c170(1, "A2", 1, 100, "1102", "000", 0, 0, 0), c170(2, "A9", 1, 50, "1556", "000", 0, 0, 0),
    fx._l("C190", "000", "1102", "0", "100,00", "0", "0", "0", "0", "0", "0", ""),
    fx._l("C190", "000", "1556", "0", "50,00", "0", "0", "0", "0", "0", "0", ""),
    c100("0", "1", "F1", "305", K_ANT, "28102024", 100, 0), c170(1, "A1", 1, 100, "1102", "000", 0, 0, 0),
    fx._l("C190", "000", "1102", "0", "100,00", "0", "0", "0", "0", "0", "0", "")])
importar([_out, _nov, _pasta])
with db.tx() as con:
    EID = con.execute("SELECT id FROM empresas WHERE cnpj=?", (EMP,)).fetchone()["id"]
    OUT = cz.cruzar(con, EID, "2024-10")["inconsistencias"]
    NOV = cz.cruzar(con, EID, "2024-11")["inconsistencias"]
    RES = aj.corrigir(con, EID, "2024-11", None, TMP / "saida")
L = [x.split("|") for x in RES["sped"].read_text(encoding="latin-1").splitlines()]


def _c100(chave):
    return next(f for f in L if f[1] == "C100" and f[9] == chave)


def test_escrituracao_pela_emissao():
    o = [a for a in OUT if a["chave"] == K_FIM_OUT]
    assert o and o[0]["codigo"] == "SO_NO_SEFAZ" and o[0]["gravidade"] == "ALTA"     # vai em outubro
    assert not any(a["chave"] == K_FIM_OUT for a in NOV)                            # não em novembro
    assert not any(f[1] == "C100" and f[9] == K_FIM_OUT for f in L)
    ant = [a for a in NOV if a["codigo"] == "EMITIDA_EM_OUTRO_MES"]
    assert [a["chave"] for a in ant] == [K_ANT] and "SPED de 10/2024" in ant[0]["detalhe"]
    assert any(f[1] == "C100" and f[9] == K_ANT for f in L)                      # tirar é opcional (desmarcado)
    with db.tx() as con:
        r = aj.corrigir(con, EID, "2024-11", aj.opcoes_padrao() + ["EMITIDA_EM_OUTRO_MES"], TMP / "saida2")
    assert not any(x.startswith(f"|C100|0|1|F1|55|00|1|305|{K_ANT}") for x in r["sped"].read_text("latin-1").splitlines())


def test_nota_emitida_pelo_fornecedor_entra_como_saida():
    n = [a for a in NOV if a["chave"] == K_DEV]
    assert n and n[0]["codigo"] == "NOTA_ENTRADA_DO_EMITENTE" and n[0]["gravidade"] == "ALTA"
    c = _c100(K_DEV)
    assert (c[2], c[3], c[4]) == ("1", "1", "F1") and c[22] == "12,00"
    i = L.index(c)
    assert L[i + 1][1] == "C170" and L[i + 1][11] == "6202"
    assert any(f[1] == "C190" and f[3] == "6202" and f[7] == "12,00" for f in L[i + 1:i + 4])


def test_participante_cadastrado_pelo_xml():
    p = next(f for f in L if f[1] == "0150" and f[5] == NOVO)
    assert p[3] == "DISTRIBUIDORA NOVA LTDA" and p[8] == "4205407" and p[7] == "255111222" and p[10] == "RUA DAS FLORES"
    c = _c100(K_NOVO)
    assert c[4] == p[2] and (c[13], c[17]) == ("0", "9")
    cont = Counter(f[1] for f in L)
    assert int(next(f for f in L if f[1] == "9900" and f[2] == "0150")[3]) == cont["0150"]


def test_credito_menor_so_lanca_o_que_pode():
    sug = {a["num_item"]: (a["sugestao"], a["detalhe"]) for a in NOV if a["codigo"] == "CREDITO_MENOR"}
    assert sug["1"][0] == "PODE_LANCAR" and sug["2"][0] == "VEDADO" and "uso e consumo" in sug["2"][1].lower()
    b = [f for f in L if f[1] == "C170"]
    i = L.index(_c100(K_CRED))
    itens = {f[2]: f for f in L[i + 1:i + 4] if f[1] == "C170"}
    assert itens["1"][15] == "12,00" and itens["2"][15] in ("0", "0,00")
    assert any("uso e consumo" in n["motivo"].lower() for n in RES["nao_corrigido"]) and b


def test_sugestao_credito_pelas_regras():
    assert cz.sugestao_credito("1102", "060", "22030000", "2024-11-01", "CERVEJA")[0] == "VEDADO"
    d, t = cz.sugestao_credito("1102", "000", "10063021", "2024-11-01", "ARROZ")       # cesta básica: lança e avisa
    assert d == "PODE_LANCAR" and "Tema 299" in t
    assert cz.sugestao_credito("1910", "000", "18063210", "2024-11-01", "CHOCOLATE")[0] == "PODE_LANCAR"
    assert cz.sugestao_credito("1551", "000", "84713012", "2024-11-01", "NOTEBOOK")[0] == "VEDADO"
    d, t = cz.sugestao_credito("1102", "000", "11062000", "2024-11-01", "FARINHA DE MANDIOCA")
    assert d == "PODE_LANCAR" and "cesta básica" in t
