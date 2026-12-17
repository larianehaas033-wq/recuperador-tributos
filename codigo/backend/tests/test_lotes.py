import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import config, db  # noqa: E402
from app.engine import consulta_lote as cl  # noqa: E402

db.init() if hasattr(db, "init") else db.inicializar()


def _planilha():
    pasta = config.DATA_DIR / "uploads" / "ncm-teste01"
    pasta.mkdir(parents=True, exist_ok=True)
    arq = pasta / "produtos.csv"
    arq.write_text("codigo;descricao;ncm\n1;SALGADINHO ROY 200G;19059090\n2;PAO FRANCES KG;19059090\n", encoding="utf-8")
    return arq


def test_reanalisar_e_excluir_lista():
    arq = _planilha()
    r = cl.processar([arq])
    lote = r["lote"]
    lista = {x["lote"]: x for x in cl.listar_lotes()}
    assert lista[lote]["nome"] == "produtos.csv" and lista[lote]["produtos"] == 2 and lista[lote]["arquivos_ok"]
    r2 = cl.reanalisar(lote)
    assert r2["lote"] == lote and r2["produtos"] == 2       # mesma lista, sem importar de novo
    cods = {l["descricao"]: l["cclasstrib"] for l in r2["linhas"]}
    assert cods["PAO FRANCES KG"] == "200003" and cods["SALGADINHO ROY 200G"] == "000001"
    # sem os arquivos originais, usa os produtos gravados
    arq.unlink()
    r3 = cl.reanalisar(lote)
    assert r3["produtos"] == 2 and not next(x for x in cl.listar_lotes() if x["lote"] == lote)["arquivos_ok"]
    cl.excluir_lote(lote)
    assert lote not in {x["lote"] for x in cl.listar_lotes()}
    assert not arq.parent.exists()


def test_consulta_ncm_pelo_sped():
    pasta = config.DATA_DIR / "uploads" / "ncm-sped01"
    pasta.mkdir(parents=True, exist_ok=True)
    sp = pasta / "efd.txt"
    sp.write_text("\n".join([
        "|0000|017|0|01012027|31012027|MERCADO SPED LTDA|11222333000144||SC|123||4219200|||A|0|",
        "|0200|A1|PAO FRANCES KG||||00|19059090||||",
        "|0200|B2|SALGADINHO ROY 200G||||00|19059090||||",
        "|0200|C3|PAPEL A4 ESCRITORIO||||07|48025610||||",
        "|C001|0|", "|9999|5|"]), encoding="latin-1")
    r = cl.processar([sp])
    cods = {l["descricao"]: l["cclasstrib"] for l in r["linhas"]}
    assert cods["PAO FRANCES KG"] == "200003" and cods["SALGADINHO ROY 200G"] == "000001"
    assert "PAPEL A4 ESCRITORIO" in cods                                             # todos os itens do 0200
    papel = next(l for l in r["linhas"] if l["descricao"] == "PAPEL A4 ESCRITORIO")
    assert papel["tipo_sped"] == "07" and papel["tipo_sped_nome"] == "Uso e consumo"
    ruim = pasta / "lixo.txt"
    ruim.write_text("abc def\nghi", encoding="utf-8")
    import pytest
    with pytest.raises(ValueError, match="não consegui ler"):
        cl.ler_planilha(ruim)
