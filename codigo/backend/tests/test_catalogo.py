"""Catálogo de produtos aprendido das planilhas e XMLs da Consulta de NCM."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import db  # noqa: E402
from app.engine import catalogo  # noqa: E402
from app.engine.consulta_lote import processar  # noqa: E402
from app.updater import salvar_configuracoes  # noqa: E402

db.init()


def _csv(texto):
    p = Path(tempfile.mkdtemp()) / "produtos.csv"
    p.write_text(texto, encoding="utf-8")
    return p


def test_pergunta_salva_e_depois_acha_pelo_nome():
    salvar_configuracoes({"catalogo_automatico": False})
    r = processar([_csv("Código;Descrição;NCM\n77;COXA SOBRECOXA SADIA CONG 1KG;02071412\n78;XAMPU SEDA 325ML;33051000\n")])
    cat = r["catalogo"]
    assert cat["novos"] == 2 and cat["lote"] and not cat["salvos_auto"]
    assert catalogo.buscar("sadia") == []                     # ainda não salvou
    assert catalogo.salvar_lote(cat["lote"], [0]) == 1        # escolheu só o primeiro
    achado = catalogo.buscar("coxa sadia")
    assert achado and achado[0]["ncm"] == "02071412"
    assert catalogo.buscar("seda") == []


def test_mesmo_produto_nao_e_novo_de_novo():
    r = processar([_csv("Código;Descrição;NCM\n77;COXA SOBRECOXA SADIA CONG 1KG;02071412\n")])
    assert r["catalogo"]["novos"] == 0


def test_planilha_sem_ncm_usa_o_catalogo():
    r = processar([_csv("Código;Descrição\n77;COXA SOBRECOXA SADIA CONG 1KG\n99;PRODUTO DESCONHECIDO\n")])
    linhas = {x["codigo"]: x for x in r["linhas"]}
    assert linhas["77"]["ncm"] == "02071412" and linhas["77"]["ncm_catalogo"]
    assert linhas["77"]["cclasstrib"] == "200003"
    assert linhas["99"]["situacao"] == "NCM inválido"
    assert r["catalogo"]["ncm_do_catalogo"] == 1


def test_salvar_sempre_sem_perguntar():
    salvar_configuracoes({"catalogo_automatico": True})
    r = processar([_csv("Código;Descrição;NCM\n5;PICANHA BOVINA RESFRIADA;02013000\n")])
    assert r["catalogo"]["salvos_auto"] == 1 and r["catalogo"]["lote"] is None
    assert catalogo.buscar("picanha")[0]["ncm"] == "02013000"
    salvar_configuracoes({"catalogo_automatico": False})
