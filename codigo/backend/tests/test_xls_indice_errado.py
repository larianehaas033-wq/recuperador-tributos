""".xls com o índice das abas (BOUNDSHEET) apontando para o lugar errado, como gravam alguns relatórios de
sistemas contábeis: o Excel abre, a leitura falhava com "Expected BOF record". Arquivo de teste com dados fictícios."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app._vendor import xlrd  # noqa: E402
from app.engine import comparar  # noqa: E402
from app.engine.consulta_lote import _linhas_planilha, abrir_xls  # noqa: E402

ARQ = Path(__file__).parent / "dados" / "xls_indice_errado.xls"


def test_sem_conserto_falha():
    with pytest.raises(xlrd.XLRDError):
        xlrd.open_workbook(str(ARQ), logfile=open("/dev/null", "w"))


def test_abre_achando_a_aba_pelo_conteudo():
    sh = abrir_xls(ARQ).sheet_by_index(0)
    assert sh.name == "Saídas" and sh.cell_value(1, 2) == "101"
    assert _linhas_planilha(ARQ)[0][:3] == ["Código", "Data", "Nota"]


def test_comparar_le_as_notas():
    ns, _ = comparar.ler(ARQ)
    assert sorted((n["numero"], n["valor"]) for n in ns) == [("101", 10.5), ("102", 20.25), ("103", 30.0)]


def test_arquivo_que_nao_e_excel_explica_em_portugues(tmp_path):
    ruim = tmp_path / "ruim.xls"
    ruim.write_bytes(ARQ.read_bytes()[:4096])
    with pytest.raises(ValueError, match="Salvar como"):
        abrir_xls(ruim)
