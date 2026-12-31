"""Exceções de SC por produto (Anexos 1, 1-A e 2 do RICMS/SC-01): o mesmo NCM muda de tratamento pela descrição."""
import pytest

from app.engine.sugestao_icms import classificar, hortifruti, sugerir

# NCM, descrição -> CST e carga de ICMS na venda interna a consumidor final
CASOS = [
    ("07122000", "CEBOLA KG", "40", 0), ("07122000", "CEBOLA TOSTADA 30 GR", "00", 17), ("07122000", "CEBOLA 50G TEMPERO", "00", 17),
    ("07039090", "TEMPERO VERDE ORGANICO UN", "40", 0), ("07039090", "CEBOLETE PCT", "40", 0),
    ("10059090", "MILHO VERDE BANDEJA", "40", 0), ("10059090", "PIPOCA 400G", "00", 12),
    ("07141000", "AIPIM TOLETE CONG IQF PCT 1KG", "00", 17), ("07141000", "AIPIM DESCASCADO RESFRIADO 1KG", "40", 0),
    ("02071413", "COXINHA DA ASA TEMPERADA 1KG", "00", 12), ("02071413", "COXINHA DA ASA TEMP 800G", "00", 12),
    ("02071413", "COXINHA DA ASA IQF 1KG", "20", 7), ("02032900", "COSTELA SUINA TEMPERADA", "00", 12),
    ("02101900", "LOMBO SUINO TEMPERADO", "00", 12), ("02101900", "LOMBO SUINO DEFUMADO", "00", 17),
    ("19021900", "MASSA PASTEL ROLO 1KG", "00", 17), ("19021900", "MASSA PARA LASANHA 500G", "00", 17), ("19021900", "MP DISCO GRANDE 500G", "00", 17),
    ("19021900", "ESPAGUETE SEMOLA 500G", "20", 7), ("19021900", "ESPAGUETE GRANO DURO 500G", "00", 12),
    ("19023000", "LAMEN GALINHA 80G", "00", 12), ("19023000", "MACARRAO INSTANTANEO CARNE", "00", 12), ("19023000", "PIZZA 550G", "00", 17),
    ("19012010", "PAO FRANCES", "20", 7), ("19012090", "PAO FRANCES FOLHADO", "00", 12), ("19012010", "PAO DOCE", "00", 12),
    ("19012090", "MISTURA P/ BOLO 400G", "00", 17), ("19012010", "MASSA PAO CONG. P/ FRANCES 75G", "20", 7),
    ("15012000", "BANHA 1 KG", "00", 12), ("08062000", "UVA PASSA 200G", "00", 17), ("08061000", "UVA SEM SEMENTE BDJ", "40", 0),
    ("22021000", "CC ZERO LT 350ML", "60", 0), ("22021000", "BIPACK CCO+FTALAR PET2L", "60", 0), ("22021000", "FTA LAR PET 600ML", "60", 0),
    ("22021000", "SCHW CITRUS PET 1,5L", "60", 0), ("22021000", "FYS LIMAO LT 350ML", "60", 0), ("22021000", "H2O LIMAO 1,5L", "60", 0),
    ("22021000", "MAX TUBAINA 2L", "60", 0), ("22021000", "COCA-COLA PET 2L", "60", 0), ("22021000", "REFRI. COLA 2L", "60", 0),
    ("22029900", "ACHOCOLATADO 200ML", "00", 17), ("22029900", "BEBIDA LACTEA CHOCOLATE 1L", "00", 17),
    ("39174090", "SIFAO SANFONADO 72CM", "00", 17), ("39174090", "LUVA ROSCAVEL 1/2", "00", 17), ("39174090", "JOELHO SOLDAVEL 25MM", "00", 12),
    ("39174090", "LUVA LR 25X1/2", "00", 12), ("10082990", "MIX CANARIO ALIMENTO COMPLETO 500G", "00", 17), ("10083090", "ALPISTE 500G", "00", 12),
    ("09109900", "CURRY 20G", "00", 17), ("09109900", "COLORAU 100G", "00", 17), ("09109900", "LOURO 5G", "00", 12),
]


@pytest.mark.parametrize("ncm,desc,cst,carga", CASOS)
def test_venda_a_consumidor(ncm, desc, cst, carga):
    s = sugerir(dict(ncm=ncm, descricao=desc, cst="000", cfop="5102", vl_item=100, aliq=17, bc=100), "SC", "SC", "2026-11-15",
                contribuinte=False)
    assert (s["cst"], round(s["icms"], 1)) == ("0" + cst, carga), s["motivo"]
    assert (classificar(ncm, desc, "5102", "2026-11-15", consumidor=True) == "st") == (cst == "60")


def test_ncm_de_outro_produto_avisa():
    assert hortifruti("07122000", "CEBOLA KG")["ncm_certo"] == "0703.10.19"
    s = sugerir(dict(ncm="07122000", descricao="CEBOLA KG", cst="040", cfop="5102", vl_item=100, aliq=0, bc=0), "SC", "SC", "2026-11-15")
    assert s["ok"] and "0703.10.19" in s["conferir"]


def test_compra_de_refrigerante_abreviado_tem_st():
    s = sugerir(dict(ncm="22021000", descricao="CC ZERO LT 350ML 6U", cst="010", cfop="1102", vl_item=100, aliq=12, bc=100), "SC", "SC", "2026-11-15")
    assert s["cfop"] == "1403" and s["cst"] == "010"


@pytest.mark.parametrize("ncm,desc,cbenef", [
    ("03073200", "MEXILHAO CONGELADO 400G", "SC810002"),      # Anexo 2, art. 1º, II: isento
    ("69041000", "TIJOLO 6 FUROS", "SC820003"),               # art. 7º, III: carga de 7%
    ("69051000", "TELHA DE BARRO", "SC820003"),
    ("25051000", "AREIA MEDIA M3", "SC820005"),               # art. 7º, VI: carga de 7%
    ("25171000", "PEDRA BRITA 1", "SC820005"),
])
def test_beneficio_do_anexo_2_aparece_e_nao_vira_normal(ncm, desc, cbenef):
    assert classificar(ncm, desc, "5102", "2026-11-15") == "beneficio"
    s = sugerir(dict(ncm=ncm, descricao=desc, cst="000", cfop="5102", aliq=12, vl_item=100, vl_desc=0, bc=100),
                "SC", "SC", "2026-11-15", contribuinte=False)
    assert cbenef in s["conferir"]
