"""Apuração refeita mês a mês: pago menos devido pelos arquivos do cliente, e a EFD retificada. Dados fictícios."""
import os
import sys
import tempfile
import zipfile
from datetime import date
from decimal import Decimal as D
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.engine import perdcomp  # noqa: E402
from app.engine.apuracao import Apurador, NaoRefeito  # noqa: E402
from app.engine.runner import executar_analise  # noqa: E402
from app.importador import importar  # noqa: E402
from app.parsers.ecd_fatos import ler_fatos, quem_recebe  # noqa: E402
from app.rules.loader import carregar  # noqa: E402
from tests.fixtures import _l  # noqa: E402

CNPJ, FORN, PES = "74333222000117", "11222333000181", "JOAO"
R = D("0.0925")


def chave(n, mod="55", cnpj=FORN):
    return f"422401{cnpj}{mod}001{n:09d}1{n:08d}0"


def prods():
    return [_l("0200", "B1", "BISCOITO TESTE", "", "", "UN", "00", "19053100", "", "19", "", "0", ""),
            _l("0200", "R1", "REFRIGERANTE TESTE 2L", "", "", "UN", "00", "22021000", "", "22", "", "0", ""),
            _l("0200", "G1", "CIGARRO TESTE", "", "", "UN", "00", "24022000", "", "24", "", "0", "")]


def c100(op, n, vl, sit="00", part="F1", emit="1"):
    ch = chave(n)
    return _l("C100", op, emit, part, "55", sit, "1", str(n), ch, "10012024", "10012024", vl, "0", "0", "0", vl, "9", "0", "0",
              "0", "0", "0", "0", "0", "0", "0", "0", "0", "0")


def c170(cod, vl, cfop, icms="0", bc="0", cst_icms="000", cst="50", ipi="0", conta="55"):
    v = lambda s: D(s.replace(",", "."))  # noqa: E731
    b = v(vl) - v(icms)
    pis, cof = (f"{b * D('0.0165'):.2f}".replace(".", ","), f"{b * D('0.076'):.2f}".replace(".", ",")) if cst in ("01", "50") else ("0", "0")
    a = ("1,65", "7,6") if cst in ("01", "50") else ("0", "0")
    bb = f"{b:.2f}".replace(".", ",")
    return _l("C170", "1", cod, "", "1", "UN", vl, "0", "0", cst_icms, cfop, "", bc, "17", icms, "0", "0", "0", "0", "", "", "0",
              "0", ipi, cst, bb, a[0], "", "", pis, cst, bb, a[1], "", "", cof, conta)


def efd(path, docs=(), m=(), extra=(), mes="01"):
    L = [_l("0000", "006", "0", "", "", f"01{mes}2024", f"31{mes}2024", "MERCADO FICTICIO LTDA", CNPJ, "SC", "4202008", "", "00", "2"),
         _l("0001", "0"), _l("0110", "1", "2", "2", ""), _l("0140", "", "MERCADO FICTICIO LTDA", CNPJ, "SC", "", "4202008", "", ""),
         _l("0150", "F1", "FORNECEDOR TESTE", "1058", FORN, "", "", "4202008", "", "", "", "", ""),
         _l("0150", PES, "JOAO PRODUTOR", "1058", "", "11122233396", "", "4202008", "", "", "", "", ""), _l("0190", "UN", "UNIDADE"), *prods(),
         _l("0500", "01012020", "04", "A", "5", "408", "VENDA", "", ""), _l("C001", "0"), _l("C010", CNPJ, "2"), *docs, _l("C990", "1"),
         _l("F001", "0"), *extra, _l("F990", "1"), _l("M001", "0"), *m, _l("M990", "3"), _l("9999", "30")]
    path.write_text("\n".join(L) + "\n", encoding="latin-1")
    return path


def m200(pis, cof):
    linha = lambda r, v: _l(r, v, "0", "0", v, "0", "0", v, "0", "0", "0", "0", v)  # noqa: E731
    return [linha("M200", pis), linha("M600", cof)]


def fiscal(path, docs=(), mes="01"):
    L = [_l("0000", "018", "0", f"01{mes}2024", f"31{mes}2024", "MERCADO FICTICIO LTDA", CNPJ, "", "SC", "255000000", "4202008", "", "", "A", "1"),
         _l("0001", "0"), _l("0150", "F1", "FORNECEDOR TESTE", "1058", FORN, "", "", "4202008", "", "", "", "", ""), _l("0190", "UN", "UNIDADE"),
         *prods(), _l("C001", "0"), *docs, _l("C990", "1"), _l("9999", "30")]
    path.write_text("\n".join(L) + "\n", encoding="latin-1")
    return path


def c190(cst, cfop, vl, icms="0"):
    return _l("C190", cst, cfop, "17", vl, vl, icms, "0", "0", "0", "0", "")


ECD = """|0000|LECD|01012024|31122024|MERCADO FICTICIO LTDA|74333222000117|SC|1|4200000|||0|1|0||0|0||N|N|0|0|1|
|I050|01012020|04|A|5|408||VENDA DE MERCADORIAS|
|I051||3.01.01.01.01.05|
|I050|01012020|04|A|5|432||RENDIMENTO DE APLICACOES|
|I051||3.01.01.05.01.05|
|I050|01012020|04|A|5|447||DIVIDENDOS RECEBIDOS|
|I051||3.01.01.05.01.99|
|I050|01012020|04|A|5|640||OUTRAS RECEITAS|
|I051||3.01.01.05.01.99|
|I050|01012020|04|A|5|667||DESPESA COM ALUGUEIS|
|I051||3.01.01.09.01.99|
|I050|01012020|04|A|5|354||ENERGIA ELETRICA|
|I051||3.01.01.07.01.36|
|I200|1|31012024|1000|N||
|I250|408||{receita}|C|||VENDAS||
|I250|354||1000,00|D|||CONTA DE LUZ||
|I250|667||2000,00|D|||{historico}||
|I250|667||500,00|D|||ALUGUEL VEICULO DE ENTREGA||
|I250|447||900,00|C|||DIVIDENDOS||
|I250|640||10,00|C|||COMISSAO||
|I200|2|28022024|1000|N||
|I250|432||100,00|C|||RENDIMENTO REF 01/2024||
"""


def ecd(path, receita="1000,00", historico="ALUGUEL DE SALA COMERCIAL"):
    path.write_text(ECD.format(receita=receita, historico=historico), encoding="latin-1")
    return path


def apurador(tmp, docs, m, sf, extra=(), com_ecd=None, **k):
    arq = {"contrib": {"2024-01": (str(efd(tmp / "e.txt", docs, m, extra)), "e.txt")},
           "fiscal": {"2024-01": (str(fiscal(tmp / "f.txt", sf)), "f.txt")}, "ecd": [str(com_ecd)] if com_ecd else []}
    return Apurador(carregar(), arq, k.pop("itens", {}), set(), k.pop("pagos", {}), **k)


def total(r, c):
    return sum(r[c].values())


# pai: filhos, na ordem do Guia Prático da EFD-Contribuições. O PVA recusa o arquivo fora desta ordem
ORDEM = """0000: 0001 0990 A001 A990 C001 C990 D001 D990 F001 F990 I001 I990 M001 M990 P001 P990 1001 1990 9001 9990 9999
0001: 0035 0100 0110 0120 0140 0500 0600
0110: 0111
0140: 0145 0150 0190 0200 0400 0450
0200: 0205 0206 0208
A001: A010
A010: A100
A100: A110 A111 A120 A170
C001: C010
C010: C100 C180 C190 C380 C395 C400 C490 C500 C600 C800 C860
C100: C110 C111 C120 C170 C175
C400: C405 C489
C405: C481 C485
C500: C501 C505 C509
D001: D010
D010: D100 D200 D300 D350 D500 D600
D100: D101 D105 D111
D500: D501 D505 D509
F001: F010
F010: F100 F120 F130 F150 F200 F500 F510 F525 F550 F560 F600 F700 F800
F100: F111
F120: F129
M001: M100 M200 M300 M350 M400 M500 M600 M700 M800
M100: M105 M110
M110: M115
M200: M205 M210
M210: M211 M215 M220 M230
M220: M225
M400: M410
M500: M505 M510
M510: M515
M600: M605 M610
M610: M611 M615 M620 M630
M620: M625
M800: M810
1001: 1010 1020 1050 1100 1200 1300 1500 1600 1700 1800 1900
9001: 9900"""


def fora_de_ordem(regs):
    pai, pos = {}, {}
    for linha in ORDEM.split("\n"):
        p, filhos = linha.split(": ")
        for i, x in enumerate(filhos.split()):
            pai[x], pos[x] = p, i
    abertos, erros = [["0000", -1]], []
    for i, r in enumerate(regs[1:], 2):
        j = next((k for k in range(len(abertos) - 1, -1, -1) if abertos[k][0] == pai.get(r)), None)
        if j is None or pos[r] < abertos[j][1]:
            erros.append((i, r))
            continue
        abertos[j][1] = pos[r]
        abertos = abertos[:j + 1] + [[r, -1]]
    return erros


VENDA = [c100("1", 1, "1000", emit="0"), c170("B1", "1000", "5102", "170", "1000", cst="01", conta="408")]
VENDA_SF = [c100("1", 1, "1000", emit="0"), c190("000", "5102", "1000", "170")]


def test_credito_so_com_direito(tmp_path):
    docs = [*VENDA,
            c100("0", 2, "100"), c170("B1", "100", "1102", "17", "100"),                 # com direito: 83
            c100("0", 3, "100"), c170("R1", "100", "1102", "17", "100"),                 # monofásico: sem crédito
            c100("0", 4, "100"), c170("B1", "100", "1403", "10", "100", cst_icms="010"), # ICMS-ST: crédito sobre a mercadoria (90)
            c100("0", 5, "100", part=PES), c170("B1", "100", "1102"),                    # pessoa física: sem crédito
            c100("0", 6, "110"), c170("B1", "110", "1102", "17", "100"),                 # IPI de 10 dentro do item: base 83
            c100("0", 7, "100"), c170("B1", "100", "1102")]                              # ICMS não escriturado: 17% fora, base 83
    r = apurador(tmp_path, docs, m200("10", "50"), VENDA_SF).mes("2024-01")
    assert total(r, "credito") == D("5.59") + D("25.76")   # 339 x 1,65% e 7,6% (ST: crédito sobre 100 - 10 de ICMS)
    assert total(r, "debito") == D("13.70") + D("63.08")   # 830
    assert total(r, "recuperar") == 60 - total(r, "devido") and r["fonte_pago"]["PIS"] == "EFD"
    assert {"Crédito de compra de pessoa física", "IPI tirado do crédito",
            "ICMS que faltava tirar do crédito"} <= set(r["motivos"])


def test_venda_sem_imposto_perda_e_bonificacao(tmp_path):
    docs = [c100("1", 1, "1000", emit="0"), c170("B1", "1000", "5102", "170", "1000", cst="06", conta="408"),
            c100("1", 8, "100", emit="0"), c170("B1", "100", "5927", "17", "100", cst="49", conta="408")]
    sf = [*VENDA_SF, c100("0", 9, "200"), c190("000", "1910", "200")]
    r = apurador(tmp_path, docs, m200("10", "50"), sf).mes("2024-01")
    base = D(830) + 83 + 200
    assert abs(total(r, "debito") - base * R) < D("0.02")
    assert r["motivos"]["Bonificação recebida em nota separada"] == D("18.50")


def test_receita_da_contabilidade_e_quem_recebe_o_aluguel(tmp_path):
    aluguel = [_l("M110", "1", "41,25", "05", "", "Alugueis", "31012024"), _l("M510", "1", "190", "05", "", "Alugueis", "31012024")]
    f = ecd(tmp_path / "ecd.txt")
    x = ler_fatos(f)
    assert x["financeira"] == {"2024-01": [(100.0, "432", "RENDIMENTO DE APLICACOES")]}   # mês escrito no histórico
    assert x["outras"] == {"2024-01": [(10.0, "640", "OUTRAS RECEITAS")]}                   # dividendo não entra
    ap = apurador(tmp_path, VENDA, [*m200("10", "50"), *aluguel], VENDA_SF, com_ecd=f)
    r = ap.mes("2024-01")
    assert abs(total(r, "debito") - (D(830) * R + D("4.65") + D("0.93"))) < D("0.02")
    assert total(r, "credito") == 0 and r["aluguel_sem_nome"] == D(2000) * R   # sem saber quem recebe: fora
    assert r["energia"] == D("76.78") and r["situacao"] == "SEM_VALOR"
    ap = apurador(tmp_path, VENDA, [*m200("10", "50"), *aluguel], VENDA_SF, com_ecd=f, aluguel="EMPRESA")
    assert total(ap.mes("2024-01"), "credito") == 185   # só a sala; veículo nunca
    pf = ecd(tmp_path / "pf.txt", historico="ALUGUEL SALA REF. 01/2024 - MARIA DE TAL")
    ap = apurador(tmp_path, VENDA, [*m200("10", "50"), *aluguel], VENDA_SF, com_ecd=pf, aluguel="EMPRESA")
    r = ap.mes("2024-01")
    assert total(r, "credito") == 0 and r["aluguel_sem_nome"] == 0   # a ECD diz que é pessoa física
    # receita financeira já declarada como ajuste não é cobrada de novo
    ja = [_l("M210", "02", "0", "0", "0", "0", "0", "0,65", "", "", "0", "0,65", "0", "0", "0", "0,65"),
          _l("M220", "1", "0,65", "05", "", "RECEITA FINANCEIRA", "31012024"),
          _l("M610", "02", "0", "0", "0", "0", "0", "4", "", "", "0", "4", "0", "0", "0", "4"),
          _l("M620", "1", "4", "05", "", "RECEITA FINANCEIRA", "31012024")]
    r = apurador(tmp_path, VENDA, [*m200("10", "50"), *ja], VENDA_SF, com_ecd=f).mes("2024-01")
    assert "Receita financeira que faltava (ECD)" not in r["motivos"]
    assert abs(total(r, "debito") - (D(830) * R + D("4.65") + D("0.93"))) < D("0.02")


def test_quem_recebe():
    assert quem_recebe("PGTO ALUGUEL REF. 01/2024 - FULANA DE TAL")[0] == "PESSOA"
    assert quem_recebe("PGTO ALUGUEL - TAL ADMINISTRADORA DE BENS LTDA")[0] == "EMPRESA"
    assert quem_recebe("ALUGUEL DE SALA COMERCIAL")[0] == "" and quem_recebe("ALUGUEL - REF 01/2024")[0] == ""


def test_mes_que_o_programa_nao_refaz(tmp_path):
    ap = apurador(tmp_path, VENDA, m200("10", "50"), VENDA_SF, extra=[_l("F600", "03", "10012024", "100", "3,65", "", "0", FORN, "0,65", "3", "0")])
    try:
        ap.mes("2024-01")
        assert False
    except NaoRefeito as e:
        assert "retenção" in str(e)


def ecf(crz, gt, bruto, dia):
    return [_l("C405", dia, "1", str(crz), str(crz * 10), gt, bruto), _l("C420", "T1700", bruto, "1", ""), _l("C425", "B1", "1", "UN", bruto, "", "")]


def test_reducao_z_que_falta_deixa_o_mes_para_conferir(tmp_path):
    eq = _l("C400", "2D", "TESTE", "BE000000000000000001", "1")
    contrib, fis = {}, {}
    for mes, crz, gt in (("01", 100, "10000"), ("02", 101, "11000"), ("04", 160, "90000")):
        contrib[f"2024-{mes}"] = (str(efd(tmp_path / f"e{mes}.txt", (), m200("0", "0"), mes=mes)), "")
        fis[f"2024-{mes}"] = (str(fiscal(tmp_path / f"f{mes}.txt", [eq, *ecf(crz, gt, "1000", f"10{mes}2024")], mes)), "")
    contrib["2024-03"] = (str(efd(tmp_path / "e03.txt", (), m200("0", "0"), mes="03")), "")
    fis["2024-03"] = (str(fiscal(tmp_path / "f03.txt", VENDA_SF, "03")), "")
    ap = Apurador(carregar(), {"contrib": contrib, "fiscal": fis, "ecd": []}, {}, set(), {})
    assert ap.cupom_falta == {"2024-03": D(78000)}
    r = ap.mes("2024-03")
    assert r["situacao"] == "CONFERIR" and "reduções Z" in r["conferir"][0]
    r = ap.mes("2024-01")   # a EFD veio vazia: os cupons entram pelo SPED Fiscal, sem o ICMS
    assert abs(total(r, "debito") - D(830) * R) < D("0.02") and r["refeita"]


def test_da_importacao_ao_pedido_e_a_efd_retificada(tmp_path):
    docs = [c100("1", 1, "1000", emit="0"), c170("R1", "1000", "5102", "170", "1000", cst="01", conta="408"),   # monofásico tributado
            c100("0", 3, "100"), c170("R1", "100", "1102", "17", "100")]                                        # e com crédito
    nome = "PISCOFINS_20240101_20240131_74333222000117_Original_" + "0" * 39 + "5" + ".txt"
    # pagou 68,99 (830 menos 83 de crédito); certo: nada
    arqs = [efd(tmp_path / nome, docs, m200("12,33", "56,77")), fiscal(tmp_path / "fiscal.txt", [*VENDA_SF, c100("0", 3, "100"), c190("000", "1102", "100", "17")]),
            ecd(tmp_path / "ecd.txt")]
    db.init()
    eid = [x for x in importar(arqs) if x["status"] == "IMPORTADO"][0]["empresa_id"]
    aid = executar_analise(eid, hoje=date(2026, 12, 29))
    import json
    with db.tx() as con:
        r = json.loads(con.execute("SELECT resumo_json FROM analises WHERE id=?", (aid,)).fetchone()[0])
        f = perdcomp.fichas(con, aid, date(2026, 12, 29))
    ref = r["apuracao"]
    devido = round(0.65 + 4 + 0.17 + 0.76, 2)   # só a receita financeira e a comissão da ECD
    assert ref["pedir"] == round(12.33 + 56.77 - devido, 2) and ref["qtd_pedir"] == 1
    liq = r["liquido"]
    assert liq["liquido"] == ref["pedir_corrigido"] and round(liq["bruto"] - liq["desconto"], 2) == liq["liquido"]
    assert float(f["total_pedido"]) == ref["pedir"]
    assert any("PVA" in x for x in f["fichas"][0]["falta"])
    # o mês refeito não deixa alerta: a venda fora da EFD já entrou na conta e o pago já foi comparado
    mes = r["conferencia"]["meses"][0]
    assert mes["fora_efd"] == 0 and mes["refeito"] and r["conferencia"]["completo"] and [x["tipo"] for x in mes["conferir"]] == ["SEM_ASSINATURA"]
    assert f["vendas_fora"] == f["pago_diferente"] == [] and f["refeitos"] == ["2024-01"]
    assert round(sum(ref["origem"].values()), 2) == ref["pedir"] and ref["origem"] == ref["meses"][0]["origem"]

    from app.reports.efd_retificada import gerar
    from app.reports.relatorios import gerar_excel, gerar_pdf
    z = zipfile.ZipFile(gerar(aid)["caminho"])
    arq = "1 - Validar no PVA/EFD-Contribuicoes 01-2024 Retificadora.txt"
    assert sorted(z.namelist()) == [arq, "LEIA-ME.txt"]
    L = [x.split("|") for x in z.read(arq).decode("latin-1").split("\r\n") if x]
    assert L[0][3] == "1" and L[0][5][:40] == "0" * 39 + "5" and len(L[0][5]) == 41
    assert int(L[-1][2]) == len(L)
    from collections import Counter
    cnt = Counter(p[1] for p in L)
    assert all(cnt[p[2]] == int(p[3]) for p in L if p[1] == "9900")
    assert [p[25] for p in L if p[1] == "C170"] == ["06", "73"]   # bebida fria no varejo: alíquota zero
    from openpyxl import load_workbook
    from app.reports.provas import lista_pedidos
    ws = load_workbook(lista_pedidos(aid)["caminho"]).active
    assert [c.value for c in ws[1]][:3] == ["Nº", "Período", "Tributo"] and ws.max_row == 4   # PIS, COFINS e o total
    assert round(ws.cell(4, 8).value, 2) == ref["pedir"]
    assert gerar_excel(aid).is_file() and gerar_pdf(aid).is_file()
    from app.reports.provas import gerar_pacote
    assert Path(gerar_pacote(aid)["caminho"]).is_file()
    # os dados mudaram depois da análise: não gera arquivo com número diferente do da tela
    with db.tx() as con:
        con.execute("INSERT INTO perdcomp_darf (empresa_id, periodo, tributo, principal) VALUES (?,'2024-01','PIS',99)", (eid,))
    try:
        gerar(aid)
        assert False
    except ValueError as e:
        assert "Analisar de novo" in str(e)
    with db.tx() as con:   # não deixa a empresa de teste para os outros testes
        con.execute("DELETE FROM empresas WHERE id=?", (eid,))


def test_ordem_dos_registros_que_o_pva_exige(tmp_path):
    """A EFD do cliente tem F120 (depreciação) e a conta inclui F100 (bonificação, receita da ECD): F100 vem antes."""
    f120 = _l("F120", "09", "99", "0", "9", "100", "0", "50", "100", "1,65", "1,65", "50", "100", "7,6", "7,60", "363", "", "")
    f100 = _l("F100", "1", "", "", "31012024", "5", "01", "5", "1,65", "0,08", "01", "5", "7,6", "0,38", "", "", "408", "", "FRETE")
    sf = [*VENDA_SF, c100("0", 9, "200"), c190("000", "1910", "200")]
    ap = apurador(tmp_path, VENDA, m200("10", "50"), sf, extra=[f100, _l("F111", "1", "1"), f120, _l("F129", "1", "1")],
                  com_ecd=ecd(tmp_path / "ecd.txt"))
    regs = [p[1] for p in ap.mes("2024-01", linhas=True)["linhas"]]
    assert [r for r in regs if r in ("F100", "F111", "F120", "F129")] == ["F100", "F111", "F100", "F100", "F100", "F120", "F129"]
    assert fora_de_ordem(regs) == []
    assert fora_de_ordem(["0000", "F001", "F010", "F120", "F100"]) == [(5, "F100")]


def test_explicacao_do_mes_fecha_no_centavo():
    from decimal import Decimal as D
    from app.engine.apuracao import explicar
    r = dict(pago={"PIS": D("100"), "COFINS": D("460")}, debito={"PIS": D("80"), "COFINS": D("370")},
             credito={"PIS": D("30"), "COFINS": D("140")}, sobra={"PIS": D("0"), "COFINS": D("0")},
             motivos={"Venda isenta que foi tributada": D("-50"), "Crédito de compra que a lei não permite (monofásico, alíquota zero ou cigarro)": D("20")})
    r["total"] = sum(r["pago"].values()) - (sum(r["debito"].values()) - sum(r["credito"].values()))
    decl = {"PIS": (D("90"), D("35"), D("40"), D("55")), "COFINS": (D("420"), D("160"), D("170"), D("260"))}
    linhas = explicar(r, decl)
    assert sum(l["valor"] for l in linhas) == r["total"]
    assert {"texto": "Venda isenta que foi tributada", "valor": D("50.00")} in linhas
    assert {"texto": "Crédito que sobrou na EFD e não foi usado", "valor": D("15.00")} in linhas



def test_compra_fora_da_efd_entra_do_sped_fiscal(tmp_path):
    """Compra que está só no SPED Fiscal: entra com os produtos dele; a cancelada e a própria não dão crédito."""
    sf = [*VENDA_SF,
          c100("0", 2, "100"), c170("B1", "100", "1102", "17", "100"),              # só no SPED Fiscal: crédito sobre 83
          c100("0", 3, "100", sit="02"), c170("B1", "100", "1102", "17", "100"),    # cancelada: nada
          c100("0", 4, "100", emit="0"), c170("B1", "100", "1102", "17", "100")]    # emitida pela própria empresa: nada
    r = apurador(tmp_path, VENDA, m200("16.5", "76"), sf).mes("2024-01")
    assert total(r, "credito") == D("1.37") + D("6.31")   # 83 x 1,65% e 7,6%
    assert r["motivos"]["Compra que a EFD deixou de fora (está no SPED Fiscal)"] == -(D("1.37") + D("6.31"))
    assert any("notas de compra" in a for a in r["avisos"])


def test_efd_de_um_mes_so(tmp_path, monkeypatch):
    """O botão do mês gera só o .txt daquele mês, sem ZIP."""
    from app.reports import efd_retificada as er
    monkeypatch.setattr(er.config, "DATA_DIR", tmp_path)

    class Ap:
        def mes(self, per, linhas=False):
            return {"recuperar": {"PIS": D("1"), "COFINS": D("2")},
                    "linhas": [["", "0000", "006", "1", "", "ABC1", "01012024"], ["", "9999", "2"]]}
    r = er._um_mes(Ap(), {"nome": "Teste"}, 1, "2024-01", {"total": "3"}, lambda *_: None)
    assert r["nome"].startswith("EFD-Contribuicoes 01-2024 Retificadora") and r["nome"].endswith(".txt")
    assert (tmp_path / "relatorios" / r["nome"]).read_bytes().startswith(b"|0000|006|1|")


def test_somas_que_o_pva_confere(tmp_path):
    """M210 (receita bruta) = soma do VL_ITEM das vendas CST 01; M400 = soma das vendas sem imposto; M105 do F120 = base dele."""
    desc = c170("B1", "1000", "5102", "170", "1000", cst="01", conta="408").split("|")
    desc[8] = "30"                                                     # venda com desconto: o PVA soma o VL_ITEM cheio
    desc = "|".join(desc)
    docs = [c100("1", 1, "970", emit="0"), desc,
            c100("1", 8, "200", emit="0"), c170("R1", "200", "5405", cst="04", conta="408")]
    f120 = _l("F120", "09", "99", "0", "9", "14,92", "0", "50", "14,92", "1,65", "0,25", "50", "14,92", "7,6", "1,13", "363", "", "")
    r = apurador(tmp_path, docs, m200("10", "50"), VENDA_SF, extra=[f120]).mes("2024-01", linhas=True)
    L = r["linhas"]
    assert D(next(p for p in L if p[1] == "M210")[3].replace(",", ".")) == D("1000")
    assert sum(D(p[3].replace(",", ".")) for p in L if p[1] == "M400") == D("200")
    assert next(p for p in L if p[1] == "M105" and p[2] == "09")[4] == "14,92"



def test_cigarro_substituicao_tributaria(tmp_path):
    """Cigarro: o fabricante recolhe pelo varejista. Venda sem débito (CST 05, fora do M400) e compra sem crédito."""
    docs = [*VENDA, c100("1", 3, "500", emit="0"), c170("G1", "500", "5405", cst="01", conta="408"),
            c100("0", 4, "400"), c170("G1", "400", "1403", cst_icms="060")]
    r = apurador(tmp_path, docs, m200("10", "50"), VENDA_SF).mes("2024-01", linhas=True)
    L = r["linhas"]
    venda = [p for p in L if p[1] == "C170" and p[3] == "G1" and p[11] == "5405"][0]
    compra = [p for p in L if p[1] == "C170" and p[3] == "G1" and p[11] == "1403"][0]
    assert venda[25] == "05" and compra[25] == "75"
    assert (venda[26], venda[27], venda[32], venda[33]) == ("0", "0,65", "0", "3")   # PVA: alíquota da 4.3.12, base zero
    assert not any(p[1] == "M400" and p[2] == "05" for p in L)
    m210 = [p for p in L if p[1] == "M210" and p[2] == "31"]   # o PVA exige M210/M610 código 31 com a alíquota da ST
    assert m210 and m210[0][8] == "0,65" and [p for p in L if p[1] == "M610" and p[2] == "31"][0][8] == "3"
    assert total(r, "credito") == 0
    assert r["motivos"]["Venda isenta que foi tributada"] < 0


def test_cupons_do_arquivo_da_empresa(tmp_path):
    """Reduções Z que faltam no SPED Fiscal e na EFD: vêm do arquivo gerado pelo sistema da empresa (só os cupons)."""
    cup = tmp_path / "cupons.txt"
    cup.write_text("\n".join([
        "|0000|006|0||||01012024|31012024|MERCADO FICTICIO LTDA|" + CNPJ + "|SC|4202008||00|2|",
        "|0200|B1|BISCOITO TESTE|||UN|00|19053100||19||0||",
        "|C400|2D|ECF|FAB123|1|", "|C405|15012024|1|10|100|5000,00|200,00|",
        "|C481|01|200,00|200,00|1,65|||3,30|B1|408|", "|C485|01|200,00|200,00|7,6|||15,20|B1|408|"]) + "\n", encoding="latin-1")
    ap = apurador(tmp_path, VENDA, m200("10", "50"), VENDA_SF)
    ap.arq["cupons"] = {"2024-01": (str(cup), "cupons.txt")}
    r = ap.mes("2024-01", linhas=True)
    assert r["motivos"]["Cupons do ECF que faltavam (vieram do arquivo do sistema da empresa)"] == D("18.50")   # 200 x 9,25%
    assert sum(1 for p in r["linhas"] if p[1] == "C405") == 1


def test_cupons_do_sped_fiscal_da_empresa_e_icms_a_regularizar(tmp_path):
    """SPED Fiscal gerado pelo sistema (sem assinatura) com os cupons que faltam: PIS/COFINS refeito e ICMS a regularizar."""
    cup = tmp_path / "sped_cupons.txt"
    cup.write_text("\n".join([
        "|0000|019|0|01012024|31012024|MERCADO FICTICIO LTDA|" + CNPJ + "||SC|255000000|4202008|||A|1|",
        "|0200|B1|BISCOITO TESTE|||UN|00|19053100||19||17|",
        "|C400|2D|ECF|FAB123|1|", "|C405|15012024|1|10|100|5000,00|200,00|", "|C420|T1700|200,00|||",
        "|C425|B1|1|UN|200,00|||", "|C490|000|5102|17|200,00|200,00|34,00||"]) + "\n", encoding="latin-1")
    ap = apurador(tmp_path, VENDA, m200("10", "50"), VENDA_SF)
    ap.arq["cupons_fiscal"] = {"2024-01": (str(cup), "sped_cupons.txt")}
    r = ap.mes("2024-01", linhas=True)
    assert r["icms_regularizar"] == D("34")
    assert r["motivos"]["Cupons do ECF que faltavam (vieram do arquivo do sistema da empresa)"] == D("15.36")   # (200 - 34) x 1,65% = 2,74 e x 7,6% = 12,62
    assert any("ICMS desses cupons a regularizar" in a for a in r["avisos"])
