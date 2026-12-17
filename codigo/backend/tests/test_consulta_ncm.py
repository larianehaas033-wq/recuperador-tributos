"""Consulta de tributação de IBS/CBS por NCM (tabela oficial da Calculadora da Receita) e consulta em lote."""
import os
import sys
import tempfile
from decimal import Decimal
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.engine.consulta_lote import ler_planilha, processar  # noqa: E402
from app.engine.consulta_ncm import arred2, arred4, calcular, consultar, tabela  # noqa: E402
from app.rules.loader import carregar  # noqa: E402

D = "2026-12-17"


def c(ncm, desc=""):
    return consultar(ncm, desc, D, carregar())


def test_arredondamento_meio_par_como_a_calculadora():
    assert arred2("0.125") == Decimal("0.12") and arred2("0.135") == Decimal("0.14")
    assert arred4("0.36005") == Decimal("0.3600")


def test_calculo_igual_ao_da_receita_medicamento_60():
    t = tabela()
    cl = dict(t.classificacao("200032", D), codigo="200032")
    r = calcular(t, cl, "123.45", D)
    assert r["aliquotas"]["CBS"] == Decimal("0.3600") and r["aliquotas"]["IBSUF"] == Decimal("0.0400")
    assert r["valores"]["CBS"] == Decimal("0.44") and r["valores"]["IBSUF"] == Decimal("0.05")   # 0,4444 e 0,04938


def test_ncm_sem_tratamento_e_integral():
    r = c("84713012", "NOTEBOOK")
    assert r["situacao"] == "CERTO" and r["sugestao"]["cclasstrib"] == "000001" and r["sugestao"]["cst"] == "000"


def test_anexo_especifico_prevalece_sobre_o_generico():
    r = c("10063021", "ARROZ TIPO 1")          # Anexo I prevalece sobre o Anexo VII ("ressalvados ... Anexo I")
    assert r["sugestao"]["cclasstrib"] == "200003" and r["sugestao"]["reducao_cbs"] == 100
    assert "200034" not in {a["cclasstrib"] for a in r["alternativas"]}
    assert c("07020000")["sugestao"]["cclasstrib"] == "200014"   # tomate: Anexo XV


def test_insumo_agropecuario_e_venda_a_orgao_publico_ficam_a_parte():
    r = c("10063021")
    op = {a["cclasstrib"] for a in r["operacao"]}
    assert {"200038", "515001"} <= op
    assert "200005" in {a["cclasstrib"] for a in c("90211010")["operacao"]}


def test_medicamento_provavel_60_com_alternativa_zero():
    r = c("30049099", "DIPIRONA 500MG")
    assert r["situacao"] == "CONFERIR" and r["sugestao"]["cclasstrib"] == "200032"
    assert "200009" in {a["cclasstrib"] for a in r["alternativas"]}


def test_descricao_confirma_absorvente():
    assert c("96190000", "ABSORVENTE INTIMUS")["sugestao"]["cclasstrib"] == "200013"
    assert c("96190000", "FRALDA PAMPERS")["sugestao"]["cclasstrib"] == "200035"   # fralda: Anexo VIII (60%)


def test_imposto_seletivo_e_ncm_invalido():
    assert c("22030000", "CERVEJA")["imposto_seletivo"]["sujeito"]
    assert c("12345678")["situacao"] == "NCM_INVALIDO"


def _xml(pasta: Path, n, itens):
    det = ""
    for i, (cprod, desc, ncm, v, cclass, vbc, vcbs, vibs) in enumerate(itens, 1):
        grupo = (f"<IBSCBS><CST>{cclass[:3]}</CST><cClassTrib>{cclass}</cClassTrib><gIBSCBS><vBC>{vbc}</vBC>"
                 f"<gIBSUF><pIBSUF>0.1000</pIBSUF><vIBSUF>{vibs}</vIBSUF></gIBSUF><gIBSMun><pIBSMun>0</pIBSMun>"
                 f"<vIBSMun>0.00</vIBSMun></gIBSMun><vIBS>{vibs}</vIBS><gCBS><pCBS>0.9000</pCBS><vCBS>{vcbs}</vCBS>"
                 f"</gCBS></gIBSCBS></IBSCBS>")
        det += (f'<det nItem="{i}"><prod><cProd>{cprod}</cProd><xProd>{desc}</xProd><NCM>{ncm}</NCM>'
                f"<CFOP>5102</CFOP><vProd>{v}</vProd></prod><imposto>{grupo}</imposto></det>")
    x = (f'<nfeProc xmlns="http://www.portalfiscal.inf.br/nfe"><NFe><infNFe Id="NFe{n}"><ide><mod>65</mod>'
         f"<nNF>{n}</nNF><dhEmi>2026-12-10T10:00:00-03:00</dhEmi><tpNF>1</tpNF></ide><emit><CNPJ>11222333000181"
         f"</CNPJ><xNome>LOJA TESTE</xNome></emit>{det}</infNFe></NFe></nfeProc>")
    (pasta / f"{n}.xml").write_text(x, encoding="utf-8")


def test_lote_xml_refaz_como_a_apuracao_assistida():
    pasta = Path(tempfile.mkdtemp())
    _xml(pasta, 101, [
        ("1", "NOTEBOOK X", "84713012", "1000.00", "000001", "1000.00", "9.00", "1.00"),   # certo
        ("2", "ARROZ TIPO 1 5KG", "10063021", "30.00", "000001", "30.00", "0.27", "0.03"),  # devia ser 200003 (zero)
        ("3", "DIPIRONA 500MG", "30049099", "123.45", "200032", "123.45", "0.45", "0.05"),  # CBS 0,44, não 0,45
    ])
    r = processar([pasta])
    assert r["produtos"] == 3 and r["notas"] == 1
    linhas = {x["codigo"]: x for x in r["linhas"]}
    assert linhas["2"]["cclasstrib"] == "200003" and not linhas["2"]["confere"]
    assert linhas["1"]["confere"]
    assert r["divergentes"] == 2                                   # arroz (cadastro) e dipirona (cálculo)
    assert abs(r["diferenca_total"] - (-0.30 - 0.01)) < 1e-9      # −0,30 do arroz e −0,01 da dipirona
    from app import config
    assert (config.DATA_DIR / "relatorios" / r["arquivo"]).exists()


def test_planilha_com_cabecalho_e_ncm_sem_zero():
    p = Path(tempfile.mkdtemp()) / "produtos.csv"
    p.write_text("Código;Descrição do produto;NCM\n10;PICANHA;2013000\n11;SABONETE DOVE;3401.11.90\n",
                 encoding="utf-8")
    itens = ler_planilha(p)
    assert [i["ncm"] for i in itens] == ["02013000", "34011190"]
    r = processar([p])
    assert {x["ncm"]: x["cclasstrib"] for x in r["linhas"]}["02013000"] == "200003"


def test_casos_oficiais_da_receita():
    """Valores esperados dos testes da própria Calculadora (Teste_CasosFixosArredondamento e Teste_200032_1)."""
    t = tabela()
    integral = dict(t.classificacao("000001", "2026-06-01"), codigo="000001")
    med = dict(t.classificacao("200032", "2026-06-01"), codigo="200032")
    casos = [(integral, "25.00", "0.22", "0.02"), (integral, "14.00", "0.13", "0.01"),
             (integral, "2315.79", "20.84", None), (integral, "690.52", "6.21", None),
             (med, "200", "0.72", "0.08")]
    for cl, base, cbs, ibs in casos:
        v = calcular(t, cl, base, "2026-06-01")["valores"]
        assert v["CBS"] == Decimal(cbs), (cl["codigo"], base)
        if ibs:
            assert v["IBSUF"] == Decimal(ibs), (cl["codigo"], base)
    # T4: CBS 8,8123% com redução de 60% → efetiva publicada 3,5249% e valor 35.249,00 sobre 1.000.000,00
    ef = arred4(Decimal("8.8123") * (1 - Decimal(60) / 100))
    assert ef == Decimal("3.5249") and arred2(Decimal("1000000.00") * ef / 100) == Decimal("35249.00")


def test_aliquotas_2027_resolucao_senado_61_2026():
    """CBS 10,5% (Res. SF 61/2026) − 0,1 ponto (LC 214, art. 347) = 10,4%; IBS 0,05% + 0,05% (art. 344)."""
    t = tabela()
    assert t.aliquota_referencia("CBS", "2027-03-01") == Decimal("10.4")
    assert t.aliquota_referencia("IBSUF", "2027-03-01") == Decimal("0.05")
    assert t.aliquota_referencia("IBSMun", "2028-03-01") == Decimal("0.05")
    assert t.aliquota_referencia("CBS", "2028-03-01") is None        # 2028 ainda não fixada pelo Senado
    integral = dict(t.classificacao("000001", "2027-01-01"), codigo="000001")
    v = calcular(t, integral, "100", "2027-01-01")["valores"]
    assert (v["CBS"], v["IBSUF"], v["IBSMun"]) == (Decimal("10.40"), Decimal("0.05"), Decimal("0.05"))
    # redução de 60%: o corte de 0,1 ponto é proporcional (art. 347, § 1º): 10,5 × 0,4 − 0,04 = 4,16
    med = dict(t.classificacao("200032", "2027-01-01"), codigo="200032")
    assert calcular(t, med, "100", "2027-01-01")["aliquotas"]["CBS"] == Decimal("4.1600")


def test_planilha_com_valor_calcula_2027():
    p = Path(tempfile.mkdtemp()) / "produtos.csv"
    p.write_text("Código;Descrição;NCM;Valor\n1;NOTEBOOK;84713012;1.000,00\n2;DIPIRONA;30049099;100,00\n",
                 encoding="utf-8")
    r = processar([p])
    assert r["ano_referencia"] == "2027"
    assert abs(r["total_referencia"] - (104.00 + 0.50 + 0.50 + 4.16 + 0.02 + 0.02)) < 1e-9


def test_busca_por_nome_do_comercio():
    b = carregar()
    r = tabela().buscar("coxa de sobre coxa de galinha", sinonimos=b.sinonimos_ncm)
    assert {"02071412", "02071423"} <= {x["ncm"] for x in r[:3]}
    assert tabela().buscar("picanha", sinonimos=b.sinonimos_ncm)[0]["ncm"].startswith("0201")
    assert tabela().buscar("xyzabc", sinonimos=b.sinonimos_ncm) == []


def test_decide_pela_lei_sem_mandar_conferir():
    from app.rules.loader import carregar
    b = carregar()
    casos = [
        ("19059090", "SALGADINHO ROY CEBOLA 200G", "000001"), ("19059090", "PAO FRANCES KG", "200003"),
        ("19012010", "MASSA PAO CONG. P/ FRANCES - 75G", "200003"), ("19012090", "MISTURA P/ BOLO NEILAR", "000001"),
        ("34011190", "SABONETE 90G PHEBO", "200035"), ("04032000", "DANONE 510G POLPA MORANGO", "200034"),
        ("22029900", "MONSTER LATA 473ML", "000001"), ("22029900", "ACHOCOLATADO FRIMINHO", "200034"),
        ("20052000", "BATATA CHIPS 50GR", "000001"), ("08072000", "MAMAO FORMOSA KG", "200014"),
        ("08119000", "PICOLE ACAI COM LEITINHO", "000001"), ("23099010", "WHISKAS AD CARNE 900G", "000001"),
        ("38089119", "SBP AERO MULTI INSETICIDA", "000001"), ("09062000", "CANELA EM PO 30G", "000001"),
        ("04061090", "CREAM CHEESE DANUBIO 150GR", "200003"), ("04061090", "QUEIJO COLONIAL KG", "000001"),
        ("22071090", "ALCOOL ARARAS 92.8% 1L", "000001"), ("12099100", "FELTRIN SEMENTES ALFACE", "200034"),
        ("07132090", "GRAO DE BICO CALDAO 400G", "200034"), ("10083090", "ALPISTE 500GR", "000001"),
        ("15092000", "AZEITE ANDORINHA E.V 500ML", "000001"), ("28363000", "BICARBONATO DE SODIO 100G", "000001"),
    ]
    for ncm, desc, esperado in casos:
        r = consultar(ncm, desc, "2027-01-01", b)
        assert r["situacao"] == "CERTO", (desc, r["situacao"], r["conferir"])
        assert r["sugestao"]["cclasstrib"] == esperado, (desc, r["sugestao"]["cclasstrib"])
    duvida = consultar("20098921", "AGUA DE COCO SOCOCO 1L", "2027-01-01", b)
    assert duvida["situacao"] == "CONFERIR"           # depende do rótulo (açúcar/conservante)
