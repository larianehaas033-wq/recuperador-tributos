from decimal import Decimal as D

from app.reports import dossie


def test_contrato_preenchido_com_cadastro_e_valores(monkeypatch):
    emp = {"id": 1, "nome": "MERCADO FICTICIO LTDA", "cnpj": "11222333000181"}
    meses = [{"periodo": "2024-01", "situacao": "PEDIR", "total": 100.0}, {"periodo": "2024-02", "situacao": "SEM_VALOR", "total": -5.0}]
    monkeypatch.setattr(dossie, "_analise", lambda aid: (emp, {"meses": meses}))
    monkeypatch.setattr(dossie, "cadastro", lambda eid: {
        "empresa": {"nome": "MERCADO FICTICIO LTDA", "cnpj": "11222333000181", "endereco": "RUA A", "numero": "1",
                    "municipio": "Cidade", "uf": "SC", "representante": "FULANO", "cpf_representante": "00000000191"},
        "contabilidade": {"nome": "CONTABIL FICTICIA", "cnpj": "", "responsavel": "CICLANO", "crc": "SC-1", "municipio": "Cidade", "uf": "SC"}})
    t = dossie.modelo_contrato(1)
    assert "MERCADO FICTICIO LTDA, CNPJ 11.222.333/0001-81" in t and "RUA A, 1" in t and "representada por FULANO" in t
    assert "R$ 100,00" in t and "02/2024 (R$ 5,00)" in t and "CRC SC-1" in t
    assert "de 01/2024 a 02/2024" in t
    assert dossie.resumo(1)["a_menos"] == D("5")
