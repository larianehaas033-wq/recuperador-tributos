"""IBS/CBS (LC 214/2025): fruta seca, barra de apoio e termômetro que não é dispositivo médico."""
import pytest

from app.engine.cadastro import classificar_ibs
from app.engine.consulta_ncm import consultar
from app.rules.loader import carregar

BASE = carregar()


@pytest.mark.parametrize("ncm,descricao,esperado", [
    ("08041010", "TAMARA FRESCA", "200014"),
    ("08045020", "MANGA TOMMY KG", "200014"),
    ("83024100", "TRINCO PORTA ZINCADO", "000001"),
    ("83024100", "BARRA DE APOIO BANHEIRO 80CM", "200007"),
    ("90251990", "TERMOMETRO CULINARIO ESPETO", "000001"),
    ("90251990", "TERMOMETRO DIGITAL CLINICO", "200004"),
])
def test_cadastro_e_consulta_concordam(ncm, descricao, esperado):
    assert classificar_ibs(BASE, ncm, descricao)["cclasstrib"] == esperado
    assert consultar(ncm, descricao, "2027-03-01", BASE)["sugestao"]["cclasstrib"] == esperado


@pytest.mark.parametrize("ncm,descricao", [("08041020", "TAMARA SECA 200G"), ("08042020", "FIGO SECO TURCO"),
                                           ("08062000", "UVA PASSA PRETA")])
def test_fruta_seca_nao_e_aliquota_zero(ncm, descricao):
    # Anexo VII, item 14 (60%); a consulta por NCM só vê o Anexo XV na tabela oficial e por isso pede conferência
    assert classificar_ibs(BASE, ncm, descricao)["cclasstrib"] == "200034"
    assert consultar(ncm, descricao, "2027-03-01", BASE)["situacao"] != "CERTO"
