"""ECD: PIS/COFINS lançados mês a mês (sem os lançamentos de encerramento) e a receita bruta. Dados fictícios."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.parsers.ecd import eh_ecd, ler_ecd  # noqa: E402

ECD = """|0000|LECD|01012030|31122030|MERCADO FICTICIO LTDA|74111222000118|SC|1|4200000|||0|1|0||0|0||N|N|0|0|1|
|I050|01012002|01|A|5|41||PIS A RECUPERAR|
|I051||1.01.02.03.40|
|I050|01012002|01|A|5|40||COFINS A RECUPERAR|
|I051||1.01.02.03.40|
|I050|01012002|04|A|5|429||(-) PIS|
|I051||3.01.01.01.02.05|
|I050|01012002|04|A|5|428||(-) COFINS|
|I051||3.01.01.01.02.04|
|I050|01012002|04|A|5|408||VENDA DE MERCADORIAS|
|I051||3.01.01.01.01.05|
|I200|1|31012030|1000|N||
|I250|408||1000,00|C|||VENDAS||
|I250|429||16,50|D|||PIS||
|I250|428||76,00|D|||COFINS||
|I250|41||10,00|D|||CREDITO PIS||
|I250|40||46,00|D|||CREDITO COFINS||
|I200|2|31122030|1000|E||
|I250|429||16,50|C|||ENCERRAMENTO||
|I250|408||1000,00|D|||ENCERRAMENTO||
"""


def test_le_debito_credito_e_receita_sem_encerramento(tmp_path):
    f = tmp_path / "ecd.txt"
    f.write_text(ECD, encoding="latin-1")
    assert eh_ecd(f)
    r = ler_ecd(f)
    assert r["cnpj"] == "74111222000118" and r["ini"] == "2030-01"
    assert r["meses"]["2030-01"]["PIS"] == {"debito": 16.5, "credito": 10.0}
    assert r["meses"]["2030-01"]["COFINS"] == {"debito": 76.0, "credito": 46.0}
    assert r["receita"] == {"2030-01": 1000.0}  # o encerramento de dezembro não entra


def test_arquivo_que_nao_e_ecd(tmp_path):
    f = tmp_path / "x.txt"
    f.write_text("|0000|006|0|", encoding="latin-1")
    assert not eh_ecd(f)
