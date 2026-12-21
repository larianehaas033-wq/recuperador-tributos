"""CNPJ alfanumérico (IN RFB 2.229/2024; NT Conjunta 2025.001, em produção desde 06/07/2026).

O CNPJ passa a ter 12 posições [A-Z0-9] + 2 DV numéricos; a chave de acesso leva esse CNPJ nas posições 7 a 20.
O DV do CNPJ e o da chave usam o mesmo módulo 11, com cada caractere valendo ASCII - 48 (A = 17).
Os CNPJs e chaves daqui são fictícios: 12ABC34501DE35 é o exemplo do "Perguntas e Respostas" da Receita Federal."""
import os
import sys
import tempfile
from pathlib import Path

TMP = Path(tempfile.mkdtemp())
os.environ.setdefault("RECUPERADOR_DATA", str(TMP / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine.comparar import comparar  # noqa: E402
from app.engine.comum import Credito  # noqa: E402
from app.engine.validador_sped import chave_ok, cnpj_ok  # noqa: E402
from app.parsers.dfe_excel import ler_planilha_dfe  # noqa: E402
from app.parsers.efd import _chave_em, parse_efd  # noqa: E402
from app.parsers.nfe_xml import parse_nfe_bytes  # noqa: E402
from app.parsers.sped_common import chave_valida, cnpj_valido, only_chave, only_cnpj  # noqa: E402
from tests import fixtures as fx  # noqa: E402

CNPJ_RFB = "12ABC34501DE35"          # exemplo oficial da Receita (DV 3 e 5)
CNPJ_NUM = "74111222000118"          # numérico fictício com DV válido


def _dv_chave(base43: str) -> str:
    s = sum((ord(c) - 48) * (2 + i % 8) for i, c in enumerate(reversed(base43)))
    dv = 11 - s % 11
    return str(0 if dv >= 10 else dv)


def _chave(cnpj: str, mod="55", serie=1, num=123, cod=12345678) -> str:
    base = f"422607{cnpj}{mod}{serie:03d}{num:09d}1{cod:08d}"
    return base + _dv_chave(base)


CHAVE_ALFA = _chave(CNPJ_RFB)


# ------------------------------------------------------------------ dígito verificador
def test_dv_do_exemplo_da_receita():
    assert cnpj_valido(CNPJ_RFB)
    assert not cnpj_valido("12ABC34501DE36")
    assert not cnpj_valido("12ABC34501DE45")
    assert cnpj_ok(CNPJ_RFB)


def test_dv_do_cnpj_numerico_continua_igual():
    assert cnpj_valido(CNPJ_NUM)
    assert not cnpj_valido("74111222000119")
    assert not cnpj_valido("11111111111111")
    assert not cnpj_valido("7411122200011")      # 13 posições


def test_dv_e_sempre_numerico_e_letra_so_em_maiuscula():
    assert not cnpj_valido("12ABC34501DE3A")
    assert not cnpj_valido("12abc34501de35")     # o leiaute só aceita maiúscula; a limpeza é que converte


def test_chave_com_cnpj_alfanumerico():
    assert len(CHAVE_ALFA) == 44 and CHAVE_ALFA[6:20] == CNPJ_RFB
    assert chave_valida(CHAVE_ALFA) and chave_ok(CHAVE_ALFA)
    errada = CHAVE_ALFA[:43] + str((int(CHAVE_ALFA[43]) + 1) % 10)
    assert not chave_valida(errada)
    # letra fora da posição do CNPJ não é chave
    assert not chave_valida("A" + CHAVE_ALFA[1:])


def test_chave_numerica_continua_valida():
    k = "4224039988877700015555001000000900100000009"
    assert chave_valida(k) == chave_ok(k)
    assert chave_valida(_chave(CNPJ_NUM))


# ------------------------------------------------------------------ limpeza
def test_limpeza_mantem_as_letras():
    assert only_cnpj("12.ABC.345/01DE-35") == CNPJ_RFB
    assert only_cnpj("12.abc.345/01de-35") == CNPJ_RFB
    assert only_cnpj("74.111.222/0001-18") == CNPJ_NUM
    assert only_cnpj("123.456.789-09") == "12345678909"
    assert only_cnpj("ISENTO") == ""
    assert only_cnpj(None) == ""


def test_limpeza_da_chave():
    assert only_chave("NFe" + CHAVE_ALFA) == CHAVE_ALFA
    assert only_chave(" ".join(CHAVE_ALFA[i:i + 4] for i in range(0, 44, 4))) == CHAVE_ALFA
    k = "4224039988877700015555001000000900100000009"
    assert only_chave("NFe" + k) == k
    assert only_chave("chave: " + k) == k
    assert _chave_em("Ref. NF-e " + CHAVE_ALFA + " devolvida") == CHAVE_ALFA


# ------------------------------------------------------------------ XML da NF-e
def test_xml_com_emitente_alfanumerico():
    xml = fx._nfe(CHAVE_ALFA, "55", "1", CNPJ_RFB, CNPJ_NUM, "2026-07-10", [
        dict(cod="P1", desc="PRODUTO TESTE", ncm="18063210", cfop="5102", qtd=1, vl=100, cst="000", bc=100, aliq=17,
             icms=17)], 17)
    n = parse_nfe_bytes(xml.encode("utf-8"), "teste.xml")
    assert n["chave"] == CHAVE_ALFA
    assert n["cnpj_emit"] == CNPJ_RFB
    assert n["cnpj_dest"] == CNPJ_NUM
    assert n["numero"] == "123"
    assert CNPJ_RFB in {p["cnpj"] for p in n["participantes"]}


def test_xml_cancelamento_com_chave_alfanumerica():
    ev = f"""<procEventoNFe xmlns="http://www.portalfiscal.inf.br/nfe"><evento><infEvento>
<tpEvento>110111</tpEvento><chNFe>{CHAVE_ALFA}</chNFe></infEvento></evento>
<retEvento><infEvento><cStat>135</cStat></infEvento></retEvento></procEventoNFe>"""
    assert parse_nfe_bytes(ev.encode("utf-8")) == {"tipo": "CANCELAMENTO", "chave": CHAVE_ALFA}


def test_numero_da_nota_sai_da_chave_alfanumerica():
    c = Credito(modulo="X", tese="X", tributo="ICMS", periodo="2026-07", data="2026-07-10", chave=CHAVE_ALFA)
    assert c.num_doc == "123"


# ------------------------------------------------------------------ planilha DF-e e EFD
def test_planilha_dfe_com_cnpj_alfanumerico():
    import datetime
    import openpyxl
    from tests.test_dfe_excel import CAB
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(CAB)
    ws.append([CHAVE_ALFA, 1, 123, "S", "Autorizado", 1, datetime.datetime(2026, 7, 10), "SC", "0", "12.ABC.345/01DE-35",
               CNPJ_NUM, "A1", "30049099", "PRODUTO", "5102", 100, 0, "ICMS00", "00", "0", 100, 17, 17, 0, None, "01",
               "01"])
    p = TMP / "dfe_alfa.xlsx"
    wb.save(p)
    (n,) = ler_planilha_dfe(p)
    assert n["chave"] == CHAVE_ALFA and n["cnpj_emit"] == CNPJ_RFB


def test_efd_com_participante_e_estabelecimento_alfanumericos(tmp_path):
    p = tmp_path / "efd.txt"
    linhas = [
        f"|0000|020|0|01072026|31072026|EMPRESA TESTE|{CNPJ_RFB}||SC|255555555|4205407|||A|0|",
        "|0001|0|",
        f"|0150|F1|FORNECEDOR TESTE|01058|{CNPJ_NUM}||255555556|4205407||RUA|1|||",
        "|0990|4|",
        "|C001|0|",
        f"|C100|0|1|F1|55|00|001|123|{_chave(CNPJ_NUM)}|10072026|10072026|100,00|0|0,00|0,00|100,00|9|0,00|0,00|0,00|"
        "100,00|17,00|0,00|0,00|0,00|0,00|0,00|0,00|0,00|",
        "|C990|3|",
        "|9999|8|",
    ]
    p.write_text("\n".join(linhas) + "\n", encoding="latin-1")
    r = parse_efd(p, "EFD_ICMS_IPI")
    assert r.cnpj == CNPJ_RFB
    assert r.participantes["F1"] == CNPJ_NUM


def test_filtro_do_comparar_aceita_raiz_alfanumerica():
    a = [dict(chave=CHAVE_ALFA, cnpj=CNPJ_RFB, numero="123", serie="1", modelo="55", data="2026-07-10", valor=100.0)]
    outra = dict(a[0], chave=_chave(CNPJ_NUM), cnpj=CNPJ_NUM)
    r = comparar(a + [outra], [dict(a[0])], filtro_cnpj="12.ABC.345")
    assert r["resumo"]["notas_a"] == 1 and r["resumo"]["nas_duas"] == 1
