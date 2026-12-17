import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from launcher import hora_de_tentar  # noqa: E402


def t(data_hora):
    return time.strptime(data_hora, "%Y-%m-%d %H:%M")


def test_janela_seg_sex_8h_tres_tentativas():
    st = {}
    assert not hora_de_tentar(t("2026-12-21 07:55"), st)          # segunda, antes das 8h
    assert hora_de_tentar(t("2026-12-21 08:02"), st); st["feitas"] += 1   # 1ª tentativa (falhou)
    assert not hora_de_tentar(t("2026-12-21 08:10"), st)
    assert hora_de_tentar(t("2026-12-21 08:21"), st); st["feitas"] += 1   # 2ª
    assert not hora_de_tentar(t("2026-12-21 08:35"), st)
    assert hora_de_tentar(t("2026-12-21 08:41"), st); st["feitas"] += 1   # 3ª
    assert not hora_de_tentar(t("2026-12-21 08:55"), st)          # acabaram as tentativas
    assert not hora_de_tentar(t("2026-12-21 09:05"), st)
    assert hora_de_tentar(t("2026-12-22 08:00"), st)              # terça: começa de novo
    st["ok"] = True
    assert not hora_de_tentar(t("2026-12-22 08:25"), st)          # deu certo: não tenta mais no dia
    assert not hora_de_tentar(t("2026-12-26 08:00"), {})          # sábado
    assert not hora_de_tentar(t("2026-12-27 08:00"), {})          # domingo
