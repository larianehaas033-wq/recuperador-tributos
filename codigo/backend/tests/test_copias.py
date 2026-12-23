"""Pasta de cópias por cliente e mês, e o botão do assistente. CNPJs e chaves fictícios."""
import os
import sys
import tempfile
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi import HTTPException  # noqa: E402

from app import config, copias, db, main, updater  # noqa: E402

db.init()
CNPJ, FORN = "74111222000118", "11222333000181"


def chave(n, emit=CNPJ, aamm="2611"):
    return f"42{aamm}{emit}55001{n:09d}1{n:08d}0"


@pytest.fixture
def base(tmp_path, monkeypatch):
    monkeypatch.setenv("RECUPERADOR_COPIAS", str(tmp_path / "copias"))
    monkeypatch.setattr(copias, "REGISTRO", tmp_path / "copias.json")
    monkeypatch.setattr(copias, "LIVRE_MINIMO", 0)
    monkeypatch.setattr(config, "SETTINGS_PATH", tmp_path / "cfg.json")
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "teste.db")      # banco só deste teste
    db.init()
    updater.salvar_configuracoes({"copias_ligadas": True})
    with db.tx() as con:
        con.execute("INSERT INTO empresas (cnpj, raiz_cnpj, nome) VALUES (?,?,'MERCADO TESTE: LTDA')", (CNPJ, CNPJ[:8]))
    yield tmp_path / "copias"


def arq(tmp_path, nome, texto, sub="ent"):
    p = tmp_path / sub / nome
    p.parent.mkdir(exist_ok=True)
    p.write_text(texto, encoding="latin-1")
    return p


def sped(tmp_path, nome="sped.txt", corpo="", sub="ent"):
    return arq(tmp_path, nome, f"|0000|020|0|01112026|30112026|MERCADO TESTE: LTDA|{CNPJ}||SC|1||||A|1|\n{corpo}|9999|2|\n", sub)


def xml(tmp_path, n, emit=CNPJ, ref="", aamm="2611"):
    return arq(tmp_path, f"nota{n}.xml", f'<NFe><infNFe versao="4.00" Id="NFe{chave(n, emit, aamm)}"><refNFe>{ref}</refNFe></infNFe></NFe>')


def lista(base):
    return sorted(p.relative_to(base).as_posix() for p in base.rglob("*") if p.is_file())


DIR = f"MERCADO TESTE LTDA - {CNPJ}/2026-11"


def test_separa_por_cliente_e_mes_e_nao_repete(base, tmp_path):
    p, saida = sped(tmp_path), sped(tmp_path, "sped_validado.txt")
    x = arq(tmp_path, "sped_validacao.xlsx", "excel")
    copias.guardar([p], [saida, x])
    copias.guardar([p], [saida, x])
    assert lista(base) == [f"{DIR}/Gerados/sped_validacao.xlsx", f"{DIR}/Gerados/sped_validado.txt", f"{DIR}/Recebidos/sped.txt"]
    assert copias.estado()["arquivos"] == 3 and not copias.estado()["erro"]


def test_recebido_diferente_fica_ao_lado_e_gerado_troca(base, tmp_path):
    copias.guardar([sped(tmp_path)], [sped(tmp_path, "s_validado.txt")])
    copias.guardar([sped(tmp_path, corpo="|0001|0|\n")], [sped(tmp_path, "s_validado.txt", "|0001|0|\n")])
    r = lista(base)
    assert len([a for a in r if "/Recebidos/" in a]) == 2 and len([a for a in r if "/Gerados/" in a]) == 1
    assert "|0001|0|" in (base / DIR / "Gerados/s_validado.txt").read_text()


def test_arquivo_da_pessoa_nao_e_trocado_nem_apagado(base, tmp_path, monkeypatch):
    minha = base / DIR / "Gerados" / "s_validado.txt"
    minha.parent.mkdir(parents=True)
    minha.write_text("relatório do PVA")
    copias.guardar([], [sped(tmp_path, "s_validado.txt")])
    assert minha.read_text() == "relatório do PVA" and len(lista(base)) == 2
    monkeypatch.setattr(copias, "LIMITE_BYTES", 0)
    copias.guardar([], [sped(tmp_path, "outro_validado.txt", "|0001|0|\n")])
    assert lista(base) == [f"{DIR}/Gerados/s_validado.txt"]


def test_xmls_pela_chave_e_muitos_num_zip(base, tmp_path, monkeypatch):
    # nota de fornecedor que não está no programa vai com as do lote; a nota referenciada não conta
    ps = [xml(tmp_path, 1), xml(tmp_path, 2, ref=chave(9, aamm="2609")), xml(tmp_path, 3, FORN)]
    copias.guardar(ps)
    assert lista(base) == [f"{DIR}/Recebidos/nota{i}.xml" for i in (1, 2, 3)]
    monkeypatch.setattr(copias, "XMLS_SOLTOS", 3)
    ps.append(xml(tmp_path, 4))
    copias.guardar(ps)
    copias.guardar(ps)
    z = [a for a in lista(base) if a.endswith(".zip")]
    assert len(z) == 1 and len(zipfile.ZipFile(base / z[0]).namelist()) == 4


def test_planilha_pela_chave_e_arquivo_desconhecido(base, tmp_path):
    import openpyxl
    wb = openpyxl.Workbook()
    wb.active.append(["Chave"])
    wb.active.append([chave(5, aamm="2610")])
    p = tmp_path / "itens.xlsx"
    wb.save(p)
    copias.guardar([p])
    copias.guardar([arq(tmp_path, "qualquer.txt", "nada")])
    r = lista(base)
    assert r[0].endswith(f"{CNPJ}/2026-10/Recebidos/itens.xlsx")
    assert r[1].startswith(copias.SEM_CLIENTE) and r[1].endswith("Recebidos/qualquer.txt")


def test_limpa_por_idade_so_o_que_copiou(base, tmp_path):
    copias.guardar([sped(tmp_path)])
    reg = copias._ler_registro()
    copias._limpar(reg, datetime.now() + timedelta(days=30 * copias.MESES_GUARDADOS + 1))
    assert not reg["arquivos"] and lista(base) == [] and base.is_dir() and list(base.iterdir()) == []


def test_desligada_nao_copia_e_padrao_e_o_servidor(base, tmp_path):
    updater.salvar_configuracoes({"copias_ligadas": False})
    copias.guardar([sped(tmp_path)])
    assert not base.exists()
    config.SETTINGS_PATH.write_text("{}")
    assert not copias.ligada()
    config.SETTINGS_PATH.write_text('{"modo_rede": true}')
    assert copias.ligada()


def test_falha_na_copia_nao_derruba_a_importacao(base, tmp_path, monkeypatch):
    monkeypatch.setattr(copias.shutil, "copyfile", lambda *a: (_ for _ in ()).throw(OSError("disco cheio")))
    copias.guardar([sped(tmp_path)])
    assert "disco cheio" in copias.estado()["erro"]


def test_primeira_vez_traz_o_que_ja_estava(base, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "dados")
    (tmp_path / "dados" / "uploads").mkdir(parents=True)
    sped(tmp_path / "dados" / "uploads", "sped.txt", sub="val-0a1b2c3d")
    sped(tmp_path / "dados" / "uploads", "antigo.txt", sub="0a1b2c3e")
    velho = (datetime.now() - timedelta(days=90)).timestamp()
    os.utime(tmp_path / "dados/uploads/0a1b2c3e", (velho, velho))
    (tmp_path / "dados" / "relatorios").mkdir()
    sped(tmp_path / "dados", "sped_validado.txt", sub="relatorios")
    copias.iniciar()
    assert lista(base) == [f"{DIR}/Gerados/sped_validado.txt", f"{DIR}/Recebidos/sped.txt"]
    (base / DIR / "Recebidos/sped.txt").unlink()
    copias.iniciar()                                   # só na primeira vez
    assert lista(base) == [f"{DIR}/Gerados/sped_validado.txt"]


def test_botao_do_assistente(base):
    assert updater.assistente() == {"nome": "Tek.IA", "endereco": ""}
    main.set_config({"assistente_nome": "Bia", "assistente_endereco": " https://claude.ai/code/project/x "})
    assert updater.assistente() == {"nome": "Bia", "endereco": "https://claude.ai/code/project/x"}
    for ruim in ("javascript:alert(1)", "https://claude.ai.outro.com/", "http://claude.ai/"):
        with pytest.raises(HTTPException):
            main.set_config({"assistente_endereco": ruim})


def test_nome_gerado_repetido_fica_curto_e_guarda_o_final(base, tmp_path):
    copias.guardar([], [sped(tmp_path, "S - ETA_validado_validado (1)_validado_validado.txt"),
                        arq(tmp_path, "S - ETA_validado_validado (1)_validado_validacao.xlsx", "x"),
                        arq(tmp_path, "N" * 120 + "_fim.xlsx", "y")])
    nomes = [Path(a).name for a in lista(base)]
    assert "S - ETA_validado.txt" in nomes and "S - ETA_validacao.xlsx" in nomes
    assert any(n.endswith("_fim.xlsx") and len(n) <= 95 for n in nomes)


def test_traz_o_que_foi_escolhido_no_computador(base, tmp_path, monkeypatch):
    """No próprio computador o programa importa pelo endereço, sem passar por uploads: XML e planilha também vêm."""
    import openpyxl
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "dados")
    monkeypatch.setattr(copias.Path, "home", lambda: tmp_path / "casa")
    baixados = tmp_path / "casa" / "Downloads"
    baixados.mkdir(parents=True)
    wb = openpyxl.Workbook()
    wb.active.append([chave(5)])
    wb.save(baixados / "itens.xlsx")
    (baixados / "particular.txt").write_text("não é do programa")
    xmls = [xml(tmp_path, 1), xml(tmp_path, 2)]
    with db.tx() as con:
        e = con.execute("SELECT id FROM empresas WHERE cnpj=?", (CNPJ,)).fetchone()["id"]
        for nome, cam, h, quando in (("Lote de XMLs", ";".join(map(str, xmls)), "t1", "now"), ("itens.xlsx", "", "t2", "now"),
                                     ("Lote de XMLs", str(xml(tmp_path, 3)), "t3", "-90 days")):
            con.execute("INSERT INTO arquivos_sped (empresa_id, tipo, nome, caminho, hash, importado_em) "
                        "VALUES (?, 'XML_NFE', ?, ?, ?, datetime('now', ?))", (e, nome, cam, h, "+0 days" if quando == "now" else quando))
    copias.iniciar()
    assert lista(base) == [f"{DIR}/Recebidos/itens.xlsx", f"{DIR}/Recebidos/nota1.xml", f"{DIR}/Recebidos/nota2.xml"]
    assert not copias.estado()["erro"]


def test_pasta_escolhida_so_leva_o_reconhecido(base, tmp_path):
    p = xml(tmp_path, 1)
    arq(tmp_path, "particular.txt", "nada")
    copias.guardar([p.parent])
    assert lista(base) == [f"{DIR}/Recebidos/nota1.xml"]


def test_planilha_importada_guarda_o_endereco(base, tmp_path):
    from app.importador import importar
    from tests.test_dfe_excel import _planilha
    p = _planilha(tmp_path / "itens do dfe.xlsx")
    importar([p])
    with db.tx() as con:
        assert con.execute("SELECT caminho FROM arquivos_sped WHERE nome=?", (p.name,)).fetchone()["caminho"] == str(p)


def test_copia_da_efd_sai_com_o_nome_original(base, tmp_path, monkeypatch):
    from app.importador import importar
    monkeypatch.setattr(config, "DATA_DIR", tmp_path / "dados")
    importar([sped(tmp_path, "nov.txt")])
    copias.iniciar()
    assert lista(base) == [f"{DIR}/Recebidos/nov.txt"]
