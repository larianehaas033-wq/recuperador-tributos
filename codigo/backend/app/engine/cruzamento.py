"""Cruzamento SPED x SEFAZ: a escrituração do cliente (EFD ICMS/IPI e EFD-Contribuições) contra as notas autorizadas
(XML de NF-e/NFC-e ou planilha de itens do DF-e), nota a nota e produto a produto.

É o mesmo cruzamento que o fisco faz com os documentos eletrônicos, feito antes, para o contador corrigir o SPED.

Nota a nota (C100 x XML, pela chave de acesso):
  nota só no SEFAZ, nota só no SPED, cancelada/autorizada, data, número, participante, valor, ICMS e ICMS-ST.
Produto a produto (C170 x item do XML, pelo número do item, NUM_ITEM = nItem):
  NCM, CFOP (o de entrada deve corresponder ao da saída do fornecedor), CST, quantidade (mesma unidade), valor,
  desconto, ICMS (crédito maior que o destacado = ALTA) e ICMS-ST.
Notas próprias: C190 x soma dos itens do XML por CST/CFOP/alíquota.
EFD-Contribuições: CST e valor de PIS/COFINS nas saídas; crédito sobre item que o fornecedor emitiu com CST 04 a 09.

Gravidade: ALTA = imposto a menor ou crédito a maior (o fisco cobra); MEDIA = dado diferente do documento (intimação,
retificação); BAIXA = conferir (pode ser só forma de escriturar ou crédito não aproveitado).
"""
from __future__ import annotations

import calendar
from collections import defaultdict

TOL = 0.01
TOL_DOC = 0.05  # valor total da nota: a planilha do DF-e soma os itens (arredondamento de centavos)

CANCELADA_SPED = {"02", "03", "04", "05"}
OPERACAO = {"0": "Entrada", "1": "Saída"}
ESCRIT = {"SPED_ICMS": "EFD ICMS/IPI", "SPED_CONTRIB": "EFD-Contribuições"}

# ---------------------------------------------------------------------------------------------- CFOP (Ajuste SINIEF s/n.º 1970)
# Venda do fornecedor com ICMS retido ou já recolhido por substituição tributária
CFOP_SAIDA_ST = {"5401", "5402", "5403", "5405", "6401", "6402", "6403", "6404", "5408", "5409", "6408", "6409"}
# Entrada de mercadoria sujeita a ST (compra para comercialização/industrialização, uso e consumo e ativo com ST)
CFOP_ENTRADA_ST = {"1401", "1403", "1406", "1407", "1408", "1409", "2401", "2403", "2406", "2407", "2408", "2409"}
# Venda comum do fornecedor (sem ST)
CFOP_SAIDA_VENDA = {f"{u}{s}" for u in "56" for s in ("101", "102", "103", "104", "105", "106", "109", "110", "111",
                                                       "112", "113", "114", "115", "116", "117", "118", "119", "120",
                                                       "122", "123", "124", "125")}
# Compra comum (sem ST): comercialização, industrialização, uso e consumo, ativo
CFOP_ENTRADA_COMPRA = {f"{u}{s}" for u in "12" for s in ("101", "102", "111", "113", "116", "117", "118", "120", "121",
                                                          "122", "124", "125", "126", "128", "551", "556")}
# Devolução de compra feita pelo fornecedor (para nós é devolução de venda) e devolução de venda nossa
CFOP_SAIDA_DEV_COMPRA = {"5201", "5202", "5208", "5209", "5210", "5410", "5411", "5412", "5413", "5503", "5553", "5556",
                         "5660", "5661", "5662", "6201", "6202", "6208", "6209", "6210", "6410", "6411", "6412", "6413",
                         "6503", "6553", "6556", "6660", "6661", "6662"}
CFOP_ENTRADA_DEV_VENDA = {"1201", "1202", "1203", "1204", "1208", "1209", "1410", "1411", "1503", "1504", "1553", "1660",
                          "1661", "1662", "2201", "2202", "2203", "2204", "2208", "2209", "2410", "2411", "2503", "2504",
                          "2553", "2660", "2661", "2662"}

# ICMS com ST na nota do fornecedor: CST x10, x30, x60, x70 (Tabela B) ou CSOSN 201, 202, 203, 500
_CST_ST = {"10", "30", "60", "70"}
_CSOSN_ST = {"201", "202", "203", "500"}
_ST_RET = {"60"}            # ST retida anteriormente: não é ST desta operação (vICMSSTRet)
_CSOSN_ST_RET = {"500"}

CST_PISCOF_CREDITO = {str(c) for c in range(50, 67)}
CST_PISCOF_SEM_TRIBUTO = {"04", "05", "06", "07", "08", "09"}

INFO = {
    # ------------------------------------------------------------------ nota
    "SO_NO_SEFAZ": dict(
        titulo="Nota autorizada no SEFAZ e não escriturada no SPED",
        fundamento="Convênio ICMS 143/2006 e RICMS/SC-01, Anexo 11: todo documento emitido ou recebido é escriturado. "
                   "A SEF e a Receita cruzam as NF-e autorizadas com a EFD.",
        corrigir="Lançar a nota (C100/C170/C190) na EFD do mês da entrada ou saída. Se a nota não é da empresa, "
                 "registrar a manifestação do destinatário (desconhecimento ou operação não realizada)."),
    "NOTA_ENTRADA_DO_EMITENTE": dict(
        titulo="Nota emitida pelo fornecedor ou cliente com a empresa como remetente, não escriturada",
        fundamento="A NF-e autorizada tem a empresa como destinatária e o fisco cruza com a EFD. Com CFOP de entrada "
                   "(1.xxx/2.xxx/3.xxx) do emitente, para a empresa é saída (ex.: devolução feita pela nota do "
                   "fornecedor); o ICMS destacado é débito (estorna o crédito da compra).",
        corrigir="Escriturar como saída emitida por terceiro (C100 IND_OPER 1, IND_EMIT 1) com o CFOP de saída "
                 "correspondente (ex.: 2.201 = 6.201) e o ICMS da nota."),
    "SO_NO_SPED": dict(
        titulo="Nota escriturada no SPED e não encontrada no SEFAZ",
        fundamento="Guia Prático da EFD ICMS/IPI, C100: a chave de acesso deve ser a do documento autorizado.",
        corrigir="Conferir a chave de acesso lançada e se o XML ou a planilha do SEFAZ do período está completa. "
                 "Chave errada: corrigir o C100."),
    "CANCELADA_NO_SEFAZ": dict(
        titulo="Nota cancelada no SEFAZ e escriturada como regular",
        fundamento="Guia Prático da EFD ICMS/IPI, C100: documento cancelado vai com COD_SIT 02 e sem valores. "
                   "Crédito ou débito de nota cancelada é indevido.",
        corrigir="Escriturar a nota como cancelada (COD_SIT 02), sem itens e sem valores."),
    "CANCELADA_NO_SPED": dict(
        titulo="Nota autorizada no SEFAZ e escriturada como cancelada",
        fundamento="Sem evento de cancelamento homologado a nota é válida (Ajuste SINIEF 07/2005, cl. 14ª).",
        corrigir="Confirmar se houve cancelamento; se não houve, lançar a nota com itens e valores."),
    "DATA_DIVERGENTE": dict(
        titulo="Data de emissão diferente do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C100, campo DT_DOC: data de emissão do documento.",
        corrigir="Corrigir o DT_DOC com a data de emissão do XML."),
    "NUMERO_DIVERGENTE": dict(
        titulo="Número ou série diferente do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C100, campos SER e NUM_DOC.",
        corrigir="Corrigir série e número com os do XML."),
    "PARTICIPANTE_DIVERGENTE": dict(
        titulo="Participante (CNPJ) diferente do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C100 e 0150: o participante é o emitente (entrada de terceiros) "
                   "ou o destinatário (emissão própria) do documento.",
        corrigir="Corrigir o COD_PART do C100 (e o 0150, se preciso)."),
    "VALOR_NOTA_DIVERGENTE": dict(
        titulo="Valor total da nota diferente do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C100, campo VL_DOC: valor total do documento.",
        corrigir="Corrigir o VL_DOC e os itens com os valores do XML."),
    "CREDITO_MAIOR": dict(
        titulo="Crédito de ICMS maior que o destacado no documento",
        fundamento="LC 87/96, art. 23, e RICMS/SC-01, art. 29: o crédito é o imposto destacado no documento idôneo "
                   "(fornecedor do Simples: só o vCredICMSSN, LC 123/2006, art. 23).",
        corrigir="Lançar o crédito igual ao destacado (base, alíquota e valor do XML) e estornar a diferença."),
    "CREDITO_MENOR": dict(
        titulo="Crédito de ICMS menor que o destacado no documento",
        fundamento="LC 87/96, arts. 20 e 23: o crédito destacado pode ser aproveitado, salvo vedação "
                   "(uso e consumo, ST, saída isenta).",
        corrigir="Conferir se o crédito é vedado. Se não for, lançar o valor destacado (crédito extemporâneo "
                 "no prazo de 5 anos, LC 87/96, art. 23, parágrafo único)."),
    "DEBITO_MENOR": dict(
        titulo="Débito de ICMS menor que o destacado no documento",
        fundamento="Lei 10.297/96, art. 2º: o ICMS destacado na NF-e é o devido na operação; a SEF compara o "
                   "destaque com a EFD.",
        corrigir="Lançar o ICMS destacado e recolher a diferença (denúncia espontânea)."),
    "DEBITO_MAIOR": dict(
        titulo="Débito de ICMS maior que o destacado no documento",
        fundamento="Guia Prático da EFD ICMS/IPI: os valores do C170/C190 reproduzem o documento.",
        corrigir="Conferir: o débito escriturado acima do destacado pode ser imposto pago a mais (restituição)."),
    "ICMS_ST_DIVERGENTE": dict(
        titulo="ICMS-ST diferente do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C100/C170/C190, campo VL_ICMS_ST: ICMS retido por ST na "
                   "operação, como no documento.",
        corrigir="Lançar base e valor do ICMS-ST do XML."),
    # ------------------------------------------------------------------ item
    "ITEM_SO_NO_SEFAZ": dict(
        titulo="Item do documento não escriturado",
        fundamento="Guia Prático da EFD ICMS/IPI, C170: um registro por item do documento, com o NUM_ITEM do documento.",
        corrigir="Lançar o item no C170 com o número do item do XML."),
    "ITEM_SO_NO_SPED": dict(
        titulo="Item escriturado que não existe no documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C170, campo NUM_ITEM: número sequencial do item no documento.",
        corrigir="Conferir o NUM_ITEM e excluir o item que não existe na nota."),
    "NCM_DIVERGENTE": dict(
        titulo="NCM do produto diferente do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, 0200, campo COD_NCM; a NCM define alíquota, ST, benefício e "
                   "PIS/COFINS.",
        corrigir="Corrigir o NCM no cadastro (0200) com o do XML, ou confirmar que o do fornecedor está errado."),
    "CFOP_ST": dict(
        titulo="Compra com ST escriturada com CFOP de compra sem ST",
        fundamento="Tabela de CFOP (Convênio s/n.º 1970): mercadoria recebida com ICMS retido ou recolhido por ST "
                   "entra em 1.403/2.403 (comercialização), 1.401 (industrialização) ou 1.407 (uso e consumo).",
        corrigir="Trocar o CFOP de entrada para o de ST (ex.: 5.405 do fornecedor = 1.403) e tirar o crédito de "
                 "ICMS, se houver."),
    "CFOP_SEM_ST": dict(
        titulo="Compra sem ST escriturada com CFOP de ST",
        fundamento="Tabela de CFOP: 1.403/2.403 só para mercadoria com ICMS retido ou recolhido por ST. "
                   "Sem ST, a compra é 1.102/2.102 (com crédito, se destacado).",
        corrigir="Trocar o CFOP de entrada para o de compra comum (ex.: 5.102 = 1.102) e lançar o crédito "
                 "destacado, se houver."),
    "CFOP_DEVOLUCAO": dict(
        titulo="CFOP de entrada não corresponde à operação (devolução x compra)",
        fundamento="Tabela de CFOP: devolução feita pelo cliente (5.202/5.411 do emitente) entra como devolução de "
                   "venda (1.202/1.411); venda do fornecedor entra como compra, nunca como devolução.",
        corrigir="Usar o CFOP de entrada que corresponde à saída do emitente."),
    "CFOP_ORIGEM": dict(
        titulo="CFOP de entrada com origem errada (estadual x interestadual)",
        fundamento="Tabela de CFOP: saída 5.xxx do fornecedor entra como 1.xxx; 6.xxx como 2.xxx; 7.xxx como 3.xxx.",
        corrigir="Corrigir o primeiro dígito do CFOP de entrada."),
    "CFOP_DIVERGENTE": dict(
        titulo="CFOP diferente do documento",
        fundamento="Tabela de CFOP: na emissão própria o CFOP da EFD é o do documento; na entrada, deve "
                   "corresponder ao CFOP de saída do emitente.",
        corrigir="Conferir a natureza da operação e corrigir o CFOP."),
    "CST_ICMS_DIVERGENTE": dict(
        titulo="CST do ICMS diferente do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C170/C190, CST_ICMS (Tabela B do Convênio s/n.º 1970): na emissão "
                   "própria é o CST do documento; na entrada, a tributação (com ou sem ST) deve ser a do documento.",
        corrigir="Corrigir o CST do item (e o C190 da nota)."),
    "QTD_DIVERGENTE": dict(
        titulo="Quantidade diferente do documento (mesma unidade)",
        fundamento="Guia Prático da EFD ICMS/IPI, C170, campo QTD.",
        corrigir="Corrigir a quantidade do item com a do XML."),
    "VALOR_ITEM_MENOR": dict(
        titulo="Valor do item menor que o do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C170, campo VL_ITEM: valor total do item (vProd).",
        corrigir="Corrigir o valor do item com o do XML."),
    "VALOR_ITEM_COM_DESPESAS": dict(
        titulo="Valor dos itens inclui IPI, frete ou despesas (EFD pede só o valor do produto)",
        fundamento="Guia Prático da EFD ICMS/IPI, C170, VL_ITEM = valor do produto (vProd); frete, seguro e outras "
                   "despesas vão no C100 (VL_FRT, VL_SEG, VL_OUT_DA) e o IPI no VL_IPI.",
        corrigir="Lançar o VL_ITEM igual ao vProd do XML e as despesas e o IPI nos campos próprios. Não muda imposto "
                 "se a base de cálculo estiver certa."),
    "DESCONTO_DIVERGENTE": dict(
        titulo="Desconto do item diferente do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C170, campo VL_DESC.",
        corrigir="Corrigir o desconto com o do XML."),
    "C190_DIVERGENTE": dict(
        titulo="Registro analítico (C190) diferente da soma dos itens do documento",
        fundamento="Guia Prático da EFD ICMS/IPI, C190: totaliza os itens do documento por CST, CFOP e alíquota.",
        corrigir="Refazer o C190 pela soma dos itens do XML."),
    # ------------------------------------------------------------------ EFD-Contribuições
    "CST_PISCOFINS_DIVERGENTE": dict(
        titulo="CST de PIS/COFINS da venda diferente do documento",
        fundamento="Guia Prático da EFD-Contribuições, C170, CST_PIS e CST_COFINS: na emissão própria, o CST do "
                   "documento.",
        corrigir="Corrigir o CST (e o cadastro do produto). Conferir se o produto é monofásico ou alíquota zero."),
    "PISCOFINS_DEBITO_MENOR": dict(
        titulo="PIS/COFINS da venda escriturado menor que o do documento",
        fundamento="Leis 10.637/2002, 10.833/2003 e 9.718/98: o PIS/COFINS da venda escriturada deve reproduzir o "
                   "documento.",
        corrigir="Conferir o CST e a base; se a nota está certa, lançar o valor e recolher a diferença."),
    "PISCOFINS_DEBITO_MAIOR": dict(
        titulo="PIS/COFINS da venda escriturado maior que o do documento",
        fundamento="Leis 10.637/2002, 10.833/2003 e 9.718/98.",
        corrigir="Conferir: valor escriturado acima do devido pode ser contribuição paga a mais (restituição)."),
    "CREDITO_PISCOFINS_VEDADO": dict(
        titulo="Crédito de PIS/COFINS sobre item que o fornecedor vendeu sem tributação (CST 04 a 09)",
        fundamento="Lei 10.637/2002 e Lei 10.833/2003, art. 3º, I, 'b' (revenda de monofásico) e § 2º, II "
                   "(bem não sujeito ao pagamento das contribuições).",
        corrigir="Escriturar a entrada sem crédito (CST 70 a 75, conforme o caso) e estornar o crédito."),
}

COMO_ESCRITURACAO = {"SPED_ICMS": "EFD_ICMS_IPI", "SPED_CONTRIB": "EFD_CONTRIB"}


def _r(v) -> float:
    return round(float(v or 0), 2)


def _cst2(cst: str | None) -> str:
    """Tributação do ICMS sem a origem: CST 2 dígitos ou CSOSN 3 dígitos."""
    c = (cst or "").strip()
    return c[1:] if len(c) in (3, 4) else c


def _tem_st(cst: str | None) -> bool:
    t = _cst2(cst)
    return t in _CST_ST or t in _CSOSN_ST


_CST_MONO = {"02", "15", "53", "61"}  # ICMS monofásico sobre combustíveis (LC 192/2022; Tabela B, CST 02/15/53/61)


def _classe(cst: str | None) -> str:
    t = _cst2(cst)
    if t in _CST_MONO:
        return "monofásico (combustível)"
    return "com ICMS-ST" if _tem_st(cst) else "sem ICMS-ST"


def _st_da_operacao(cst: str | None) -> bool:
    """ICMS-ST retido nesta nota (x10, x30, x70, CSOSN 201/202/203). CST 60 e CSOSN 500 = retido antes."""
    t = _cst2(cst)
    return _tem_st(cst) and t not in _ST_RET and t not in _CSOSN_ST_RET


def _num(n) -> str:
    s = str(n or "").strip()
    return str(int(s)) if s.isdigit() else s


def _nitem(n) -> int | None:
    s = str(n or "").strip()
    return int(s) if s.isdigit() else None


def _cfop_entrada(cfop_xml: str, cfop_sped: str, xml_st: bool) -> str | None:
    """Confere se o CFOP de entrada corresponde ao de saída do emitente. Devolve o código da inconsistência."""
    x, s = (cfop_xml or "").strip(), (cfop_sped or "").strip()
    if not x or not s or len(x) != 4 or len(s) != 4:
        return None
    if x[0] in "123":  # nota de entrada emitida pela própria empresa ou pelo emitente com CFOP de entrada
        return None if x == s else "CFOP_DIVERGENTE"
    esperado_dig = {"5": "1", "6": "2", "7": "3"}.get(x[0])
    if esperado_dig and s[0] != esperado_dig:
        return "CFOP_ORIGEM"
    if x in CFOP_SAIDA_DEV_COMPRA:
        return None if s in CFOP_ENTRADA_DEV_VENDA else "CFOP_DEVOLUCAO"
    if s in CFOP_ENTRADA_DEV_VENDA:
        return "CFOP_DEVOLUCAO"
    if x[1:3] == "65":  # combustíveis e lubrificantes: venda 5.651 a 5.667 entra como 1.651 a 1.663
        return None if s[1:3] == "65" or s[1:] in ("556", "551") else "CFOP_DIVERGENTE"
    if x in CFOP_SAIDA_ST:
        return None if s in CFOP_ENTRADA_ST else "CFOP_ST"
    if x in CFOP_SAIDA_VENDA:
        if s in CFOP_ENTRADA_ST:
            return None if xml_st else "CFOP_SEM_ST"
        if s in CFOP_ENTRADA_COMPRA:
            return "CFOP_ST" if (xml_st and s[1:] in ("101", "102")) else None
        if s[1:] in ("910", "949"):
            return "CFOP_DIVERGENTE"
        return None
    # demais operações (bonificação, remessa, retorno, transferência): mesmo final do CFOP
    return None if x[1:] == s[1:] else "CFOP_DIVERGENTE"


class _Coletor:
    def __init__(self):
        self.lista: list[dict] = []

    def add(self, codigo, gravidade, nota, *, escrit, campo="", sped=None, sefaz=None, diferenca=None, item=None,
            detalhe="", produto=None, xml=None):
        i = INFO[codigo]
        base = nota or xml or {}
        self.lista.append(dict(
            codigo=codigo, gravidade=gravidade, titulo=i["titulo"], escrituracao=ESCRIT.get(escrit, escrit),
            operacao=OPERACAO.get(base.get("ind_oper"), ""), periodo=base.get("periodo"),
            data=(xml or base).get("data"), numero=_num((xml or base).get("numero")), chave=base.get("chave"),
            participante=base.get("cnpj_part") or (xml or {}).get("cnpj_part") or "",
            num_item=item, produto=produto or "", campo=campo,
            sped=sped, sefaz=sefaz, diferenca=round(diferenca, 2) if isinstance(diferenca, (int, float)) else None,
            detalhe=detalhe, fundamento=i["fundamento"], corrigir=i["corrigir"],
        ))


def _carregar(con, empresa_id: int, periodo: str | None):
    q = lambda sql, *a: [dict(r) for r in con.execute(sql, a).fetchall()]  # noqa: E731
    arquivos = q("SELECT id, tipo, substr(periodo_ini,1,7) p, assinado FROM arquivos_sped WHERE empresa_id=? "
                 "AND tipo IN ('EFD_ICMS_IPI','EFD_CONTRIB') AND periodo_ini IS NOT NULL", empresa_id)
    if periodo:
        arquivos = [a for a in arquivos if a["p"] == periodo]
    notas_sped = q("SELECT n.*, a.tipo tipo_arquivo, substr(a.periodo_ini,1,7) periodo_arquivo FROM notas_fiscais n "
                   "JOIN arquivos_sped a ON a.id=n.arquivo_id WHERE n.empresa_id=? AND n.origem IN "
                   "('SPED_ICMS','SPED_CONTRIB')", empresa_id)
    ids_arq = {a["id"] for a in arquivos}
    notas_sped = [n for n in notas_sped if n["arquivo_id"] in ids_arq]
    notas_xml = q("SELECT * FROM notas_fiscais WHERE empresa_id=? AND origem='XML'", empresa_id)
    return arquivos, notas_sped, notas_xml


def mesmo_estabelecimento(notas_sped: list, notas_xml: list) -> tuple[list, list]:
    """Só entram no cruzamento as notas do SEFAZ do mesmo CNPJ do SPED (a empresa agrupa matriz e filiais pela raiz).
    Nota sem o estabelecimento gravado (importada antes da 2.1.4) entra. Devolve (notas que entram, de fora)."""
    estab = {n["cnpj_estab"] for n in notas_sped if n.get("cnpj_estab")}
    if not estab:
        return notas_xml, []
    dentro, fora = [], []
    for x in notas_xml:
        (fora if x.get("cnpj_estab") and x["cnpj_estab"] not in estab else dentro).append(x)
    return dentro, fora


def cruzar(con, empresa_id: int, periodo: str | None = None) -> dict:
    """Cruza a escrituração da empresa com as notas do SEFAZ. periodo = 'AAAA-MM' (vazio = todos os meses)."""
    arquivos, notas_sped, notas_xml = _carregar(con, empresa_id, periodo)
    out = _Coletor()
    avisos: list[str] = []
    notas_xml, fora = mesmo_estabelecimento(notas_sped, notas_xml)
    if fora:
        outros = sorted({x["cnpj_estab"] for x in fora})
        avisos.append(f"{len(fora)} nota(s) do SEFAZ de outro estabelecimento (CNPJ {', '.join(outros)}) ficaram fora "
                      "do cruzamento: o SPED é de outro CNPJ. Importe o SPED desse estabelecimento para cruzá-las.")
    periodos_esc = defaultdict(set)  # origem -> meses escriturados
    for a in arquivos:
        periodos_esc["SPED_ICMS" if a["tipo"] == "EFD_ICMS_IPI" else "SPED_CONTRIB"].add(a["p"])
        if not a["assinado"]:
            nome = "EFD ICMS/IPI" if a["tipo"] == "EFD_ICMS_IPI" else "EFD-Contribuições"
            avisos.append(f"{nome} {a['p'][5:]}/{a['p'][:4]} sem assinatura digital: é o arquivo do sistema, ainda "
                          "não transmitido. O cruzamento serve para corrigir antes de transmitir.")
    if not arquivos:
        return dict(empresa_id=empresa_id, periodo=periodo, inconsistencias=[], avisos=[
            "Importe a EFD ICMS/IPI ou a EFD-Contribuições do mês para cruzar com as notas."], resumo=_resumo([], {}))
    if not notas_xml:
        return dict(empresa_id=empresa_id, periodo=periodo, inconsistencias=[], avisos=avisos + [
            "Importe os XMLs ou a planilha de itens do DF-e (SEFAZ) do mesmo mês para cruzar."],
            resumo=_resumo([], {}))

    # cobertura das notas do SEFAZ: modelos e intervalo de datas (a planilha do DF-e vem por período de emissão)
    xml_por_chave = {n["chave"]: n for n in notas_xml if n["chave"]}
    modelos_xml = {n["modelo"] for n in notas_xml}
    datas_xml = sorted(n["data"] for n in notas_xml if n["data"])
    cob_ini, cob_fim = (datas_xml[0], datas_xml[-1]) if datas_xml else (None, None)
    # cobertura por modelo e operação: XMLs de NFC-e de parte do mês não fazem as outras parecerem "só no SPED"
    cob = {}
    for n in notas_xml:
        if n["data"]:
            k = (n["modelo"], n["ind_oper"])
            a, b = cob.get(k, (n["data"], n["data"]))
            cob[k] = (min(a, n["data"]), max(b, n["data"]))
    if "65" not in modelos_xml and any(n["modelo"] == "65" for n in notas_sped):
        avisos.append("NFC-e (modelo 65) não conferidas: o arquivo do SEFAZ importado só tem NF-e. Importe os XMLs "
                      "das NFC-e para cruzá-las também.")

    ids_sped = [n["id"] for n in notas_sped]
    itens_sped = defaultdict(list)
    c190 = defaultdict(list)
    for lote in range(0, len(ids_sped), 900):
        ids = ids_sped[lote:lote + 900]
        marc = ",".join("?" * len(ids))
        for it in con.execute(f"SELECT * FROM itens_nota WHERE nota_id IN ({marc})", ids):
            itens_sped[it["nota_id"]].append(dict(it))
        for r in con.execute(f"SELECT * FROM analitico_icms WHERE nota_id IN ({marc})", ids):
            c190[r["nota_id"]].append(dict(r))
    ids_xml = [xml_por_chave[n["chave"]]["id"] for n in notas_sped if n["chave"] in xml_por_chave]
    itens_xml = defaultdict(list)
    for lote in range(0, len(ids_xml), 900):
        ids = ids_xml[lote:lote + 900]
        for it in con.execute(f"SELECT * FROM itens_nota WHERE nota_id IN ({','.join('?' * len(ids))})", ids):
            itens_xml[it["nota_id"]].append(dict(it))

    # notas de terceiros com CFOP de entrada: é a entrada do emitente (a empresa foi a remetente)
    entrada_do_emitente = {}
    for r in con.execute("SELECT nota_id, group_concat(DISTINCT cfop) c FROM itens_nota WHERE empresa_id=? AND "
                         "origem='XML' GROUP BY nota_id HAVING min(substr(cfop,1,1)) IN ('1','2','3') AND "
                         "max(substr(cfop,1,1)) IN ('1','2','3')", (empresa_id,)):
        entrada_do_emitente[r["nota_id"]] = r["c"]
    stats = dict(notas_sped=0, notas_sefaz=len(notas_xml), notas_conferidas=0, itens_conferidos=0,
                 cobertura_ini=cob_ini, cobertura_fim=cob_fim)
    sped_por_origem = defaultdict(dict)
    for n in notas_sped:
        stats["notas_sped"] += 1
        if n["chave"]:
            sped_por_origem[n["origem"]].setdefault(n["chave"], n)

    for origem in ("SPED_ICMS", "SPED_CONTRIB"):
        meses = periodos_esc.get(origem)
        if not meses:
            continue
        sped = sped_por_origem[origem]
        # ---------------------------------------------------------------- nota só no SEFAZ
        todas_chaves_origem = {n["chave"] for n in con.execute(
            "SELECT chave FROM notas_fiscais WHERE empresa_id=? AND origem=? AND chave IS NOT NULL",
            (empresa_id, origem))}
        meses_todos = {r[0] for r in con.execute(
            "SELECT DISTINCT substr(periodo_ini,1,7) FROM arquivos_sped WHERE empresa_id=? AND tipo=?",
            (empresa_id, COMO_ESCRITURACAO[origem]))}
        for x in notas_xml:
            if x["chave"] in todas_chaves_origem or x["cancelada"]:
                continue
            if x["periodo"] not in meses:
                # entrada emitida no fim do mês anterior, que não está no SPED daquele mês nem neste: é deste mês
                ant = _fim_do_mes_anterior(x, meses, meses_todos) if origem == "SPED_ICMS" else None
                if ant and not entrada_do_emitente.get(x["id"]):
                    out.add("SO_NO_SEFAZ", "ALTA", None, xml=x, escrit=origem, campo="C100",
                            sefaz=_r(x["vl_doc"]), diferenca=_r(x["vl_doc"]),
                            detalhe=f"Emitida em {x['data'][8:10]}/{x['data'][5:7]}/{x['data'][:4]}, no fim do mês "
                                    f"anterior, e não está no SPED de {ant[5:]}/{ant[:4]} nem neste: lançar neste mês "
                                    "(a data de entrada fica o 1º dia do mês; confira).")
                continue
            if origem == "SPED_CONTRIB" and x["ind_oper"] == "0":
                continue  # compra sem crédito não precisa estar na EFD-Contribuições
            grav, det, cod = "ALTA", "", "SO_NO_SEFAZ"
            if x["ind_emit"] == "1" and entrada_do_emitente.get(x["id"]):
                if origem == "SPED_ICMS":
                    out.add("NOTA_ENTRADA_DO_EMITENTE", "ALTA", None, xml=x, escrit=origem, campo="C100",
                            sefaz=_r(x["vl_doc"]), diferenca=_r(x["vl_doc"]),
                            detalhe=f"CFOP do documento: {entrada_do_emitente[x['id']]}; para a empresa, saída "
                                    f"(CFOP {', '.join(cfop_espelho(c) for c in entrada_do_emitente[x['id']].split(','))}).")
                    out.lista[-1]["operacao"] = "Saída"
                continue
            if x["ind_oper"] == "0" and x["data"]:
                ano, mes, dia = (int(v) for v in x["data"].split("-"))
                prox = f"{ano + (mes == 12)}-{(mes % 12) + 1:02d}"
                if dia > calendar.monthrange(ano, mes)[1] - 5:
                    grav = "MEDIA"
                    if prox in meses_todos:
                        det = (f"Emitida no fim do mês e também não está no SPED de {prox[5:]}/{prox[:4]}: a correção "
                               f"do SPED de {prox[5:]}/{prox[:4]} lança a nota como entrada daquele mês.")
                    else:
                        det = (f"Emitida no fim do mês; se a mercadoria chegou em {prox[5:]}/{prox[:4]}, a nota vai na "
                               "EFD desse mês (importe-a para conferir).")
            out.add("SO_NO_SEFAZ", grav, None, xml=x, escrit=origem, campo="C100",
                    sefaz=_r(x["vl_doc"]), diferenca=_r(x["vl_doc"]), detalhe=det)

        # ---------------------------------------------------------------- nota só no SPED
        for chave, n in sped.items():
            if chave in xml_por_chave or n["modelo"] not in modelos_xml:
                continue
            if (n["cod_sit"] or "00") in CANCELADA_SPED:
                continue
            ci, cf = cob.get((n["modelo"], n["ind_oper"]), (None, None))
            if not n["data"] or not ci or not (ci <= n["data"] <= cf):
                continue
            out.add("SO_NO_SPED", "MEDIA", n, escrit=origem, campo="C100", sped=_r(n["vl_doc"]),
                    detalhe=f"O arquivo do SEFAZ importado ({'NFC-e' if n['modelo'] == '65' else 'NF-e'}, "
                            f"{'saídas' if n['ind_oper'] == '1' else 'entradas'}) cobre de {ci} a {cf}.")

        # ---------------------------------------------------------------- nota nos dois
        for chave, n in sped.items():
            x = xml_por_chave.get(chave)
            if not x:
                continue
            stats["notas_conferidas"] += 1
            cancel_sped = (n["cod_sit"] or "00") in CANCELADA_SPED
            if x["cancelada"] and not cancel_sped:
                out.add("CANCELADA_NO_SEFAZ", "ALTA", n, xml=x, escrit=origem, campo="COD_SIT",
                        sped=n["cod_sit"], sefaz="cancelada", diferenca=_r(n["vl_doc"]))
                continue
            if cancel_sped and not x["cancelada"]:
                out.add("CANCELADA_NO_SPED", "ALTA", n, xml=x, escrit=origem, campo="COD_SIT",
                        sped=n["cod_sit"], sefaz="autorizada", diferenca=_r(x["vl_doc"]))
                continue
            if cancel_sped:
                continue
            _cruzar_nota(out, origem, n, x, itens_sped.get(n["id"], []), itens_xml.get(x["id"], []),
                         c190.get(n["id"], []), stats)

    inc = sorted(out.lista, key=lambda a: ({"ALTA": 0, "MEDIA": 1, "BAIXA": 2}[a["gravidade"]], a["escrituracao"],
                                           a["operacao"], a["periodo"] or "", _ordem(a["numero"]),
                                           _nitem(a["num_item"]) or 0))
    return dict(empresa_id=empresa_id, periodo=periodo, avisos=avisos, inconsistencias=inc,
                resumo=_resumo(inc, stats))


def _ordem(n):
    return (0, int(n)) if str(n).isdigit() else (1, str(n))


def _cruzar_nota(out: _Coletor, origem: str, n: dict, x: dict, its: list, itx: list, c190: list, stats: dict):
    entrada = n["ind_oper"] == "0"
    propria = n["ind_emit"] == "0"
    simples = (x.get("crt_emit") or "") in ("1", "2", "4") and not propria

    if origem == "SPED_ICMS":
        if n["data"] and x["data"] and n["data"] != x["data"]:
            out.add("DATA_DIVERGENTE", "BAIXA", n, xml=x, escrit=origem, campo="DT_DOC", sped=n["data"],
                    sefaz=x["data"])
        if _num(n["numero"]) != _num(x["numero"]) or _num(n["serie"]) != _num(x["serie"]):
            out.add("NUMERO_DIVERGENTE", "MEDIA", n, xml=x, escrit=origem, campo="SER/NUM_DOC",
                    sped=f"{_num(n['serie'])}/{_num(n['numero'])}", sefaz=f"{_num(x['serie'])}/{_num(x['numero'])}")
        if n["cnpj_part"] and x["cnpj_part"] and n["cnpj_part"] != x["cnpj_part"]:
            out.add("PARTICIPANTE_DIVERGENTE", "MEDIA", n, xml=x, escrit=origem, campo="COD_PART",
                    sped=n["cnpj_part"], sefaz=x["cnpj_part"])
        if abs((n["vl_doc"] or 0) - (x["vl_doc"] or 0)) > TOL_DOC:
            out.add("VALOR_NOTA_DIVERGENTE", "MEDIA", n, xml=x, escrit=origem, campo="VL_DOC", sped=_r(n["vl_doc"]),
                    sefaz=_r(x["vl_doc"]), diferenca=_r(n["vl_doc"]) - _r(x["vl_doc"]))

    por_num_s = {}
    for it in its:
        if it["origem"] == "C170" and _nitem(it["num_item"]) is not None:
            por_num_s.setdefault(_nitem(it["num_item"]), it)
    por_num_x = {_nitem(it["num_item"]): it for it in itx if _nitem(it["num_item"]) is not None}
    tem_itens = bool(por_num_s) and bool(por_num_x)

    if origem == "SPED_ICMS":
        if not tem_itens:
            # sem C170 (nota própria só com C190): ICMS e ST pelo total da nota
            _icms(out, origem, n, x, n["vl_icms"], x["vl_cred_sn"] if (simples and entrada) else x["vl_icms"],
                  entrada, None, "", "VL_ICMS")
            st_x = sum(i["vl_icms_st"] or 0 for i in itx if _st_da_operacao(i["cst_icms"])) if itx else x["vl_icms_st"]
            if abs((n["vl_icms_st"] or 0) - (st_x or 0)) > TOL:
                out.add("ICMS_ST_DIVERGENTE", "BAIXA" if entrada else "MEDIA", n, xml=x, escrit=origem,
                        campo="VL_ICMS_ST", sped=_r(n["vl_icms_st"]), sefaz=_r(st_x),
                        diferenca=_r(n["vl_icms_st"]) - _r(st_x))
        else:
            _cruzar_itens_icms(out, origem, n, x, por_num_s, por_num_x, entrada, propria, simples, stats)
        if propria and c190 and itx:
            _c190(out, origem, n, x, c190, itx)
    else:
        if tem_itens:
            _cruzar_itens_contrib(out, origem, n, x, por_num_s, por_num_x, entrada, propria, stats)


def _fim_do_mes_anterior(x: dict, meses: set, meses_todos: set) -> str | None:
    """Entrada emitida nos últimos 5 dias do mês anterior a um mês em análise, com o SPED daquele mês importado.
    Devolve o mês de emissão (AAAA-MM) ou None."""
    if x["ind_oper"] != "0" or not x["data"] or not x["periodo"]:
        return None
    ano, mes, dia = (int(v) for v in x["data"].split("-"))
    prox = f"{ano + (mes == 12)}-{(mes % 12) + 1:02d}"
    if prox in meses and x["periodo"] in meses_todos and dia > calendar.monthrange(ano, mes)[1] - 5:
        return x["periodo"]
    return None


def cfop_espelho(cfop: str) -> str:
    """CFOP de saída da empresa para a nota que o outro contribuinte emitiu com CFOP de entrada (1.xxx -> 5.xxx,
    2.xxx -> 6.xxx, 3.xxx -> 7.xxx, mesmo final: devolução de venda dele = devolução de compra da empresa)."""
    c = (cfop or "").strip()
    return {"1": "5", "2": "6", "3": "7"}.get(c[:1], c[:1]) + c[1:] if len(c) == 4 else c


_REGRAS = None


def _regras():
    global _REGRAS
    if _REGRAS is None:
        from ..rules.loader import carregar
        _REGRAS = carregar()
    return _REGRAS


def sugestao_credito(cfop_sped: str, cst_doc: str, ncm: str, data: str, descricao: str, uf: str = "SC"):
    """O crédito destacado e não lançado vai para o SPED? Regra da usuária: o SPED segue a nota autorizada.
    Fica de fora só o que a lei veda pela destinação que a própria empresa deu à mercadoria (uso e consumo, ativo)
    ou quando a nota não tem ICMS próprio para creditar (ST). Devolve (decisão, texto): VEDADO ou PODE_LANCAR."""
    suf = (cfop_sped or "")[1:]
    if suf in ("556", "407"):
        return "VEDADO", "Uso e consumo: sem crédito de ICMS (LC 87/96, art. 33, I)."
    if suf in ("551", "406"):
        return "VEDADO", "Ativo imobilizado: o crédito é pelo CIAP (1/48 por mês, LC 87/96, art. 20, § 5º), não no item."
    if _tem_st(cst_doc):
        return "VEDADO", "Mercadoria com ICMS-ST na nota: o comprador não credita o ICMS próprio."
    texto = "Lançar o crédito destacado na nota (LC 87/96, arts. 20 e 23)."
    from .sugestao_icms import isento_consumidor
    isen = isento_consumidor(_regras(), ncm or "", descricao or "", data)
    if isen and isen["certo"]:
        return "PODE_LANCAR", (texto + f" Atenção: a venda deste produto a consumidor final é isenta ({isen['fundamento']}), e o "
                               "RICMS/SC, art. 35, II, veda o crédito da compra para essa revenda. Confira com a contadora.")
    try:
        cesta = _regras().cesta_icms or {}
        for it in cesta.get("itens", []):
            if ncm and any(ncm.startswith(p) for p in it.get("ncm_prefixos", [])):
                texto += (f" Produto da cesta básica de SC ({it['item']}), vendido com base reduzida (RICMS/SC-01, "
                          "Anexo 2, art. 11-A): na apuração vale o estorno proporcional do crédito, se a lei de SC não "
                          "permitir mantê-lo (STF, RE 635.688, Tema 299).")
                break
    except Exception:  # noqa: BLE001
        pass
    return "PODE_LANCAR", texto


def _icms(out, origem, n, x, v_sped, v_doc, entrada, item, produto, campo, ctx=None):
    v_sped, v_doc = v_sped or 0, v_doc or 0
    if abs(v_sped - v_doc) <= TOL:
        return
    dif = _r(v_sped) - _r(v_doc)
    if entrada:
        cod, grav = ("CREDITO_MAIOR", "ALTA") if dif > 0 else ("CREDITO_MENOR", "BAIXA")
    else:
        cod, grav = ("DEBITO_MENOR", "ALTA") if dif < 0 else ("DEBITO_MAIOR", "BAIXA")
    det, decisao = "", None
    if cod == "CREDITO_MENOR" and ctx:
        decisao, det = sugestao_credito(ctx.get("cfop"), ctx.get("cst"), ctx.get("ncm"), x.get("data") or "",
                                        produto or "")
        det = {"VEDADO": "Não lançar: ", "PODE_LANCAR": "Lançar: "}[decisao] + det
    out.add(cod, grav, n, xml=x, escrit=origem, campo=campo, sped=_r(v_sped), sefaz=_r(v_doc), diferenca=dif,
            item=item, produto=produto, detalhe=det)
    if decisao:
        out.lista[-1]["sugestao"] = decisao


def _cruzar_itens_icms(out, origem, n, x, por_s, por_x, entrada, propria, simples, stats):
    despesas = []  # itens com IPI/frete/despesas no VL_ITEM: um aviso por nota
    st_s = st_d = 0.0  # ICMS-ST das compras: um aviso por nota (é informativo; não muda o crédito)
    st_itens: list[str] = []
    for k in sorted(set(por_s) | set(por_x)):
        s, d = por_s.get(k), por_x.get(k)
        if d is None:
            out.add("ITEM_SO_NO_SPED", "MEDIA", n, xml=x, escrit=origem, campo="NUM_ITEM", item=str(k),
                    produto=s["descricao"], sped=_r(s["vl_item"]), diferenca=_r(s["vl_item"]))
            continue
        if s is None:
            out.add("ITEM_SO_NO_SEFAZ", "MEDIA", n, xml=x, escrit=origem, campo="NUM_ITEM", item=str(k),
                    produto=d["descricao"], sefaz=_r(d["vl_item"]), diferenca=-_r(d["vl_item"]))
            continue
        stats["itens_conferidos"] += 1
        prod = d["descricao"] or s["descricao"]
        it = str(k)
        if s["ncm"] and d["ncm"] and s["ncm"] != d["ncm"]:
            out.add("NCM_DIVERGENTE", "MEDIA", n, xml=x, escrit=origem, campo="COD_NCM (0200)", item=it,
                    produto=prod, sped=s["ncm"], sefaz=d["ncm"],
                    detalhe=f"Código do produto na empresa: {s['cod_item']}.")
        # CFOP
        if entrada and not propria:
            cod = _cfop_entrada(d["cfop"], s["cfop"], _tem_st(d["cst_icms"]))
        elif not propria and (d["cfop"] or "")[:1] in "123":  # nota do emitente com CFOP de entrada: espelho
            cod = None if (s["cfop"] or "") == cfop_espelho(d["cfop"]) else "CFOP_DIVERGENTE"
        else:
            cod = None if (s["cfop"] or "") == (d["cfop"] or "") else "CFOP_DIVERGENTE"
        if cod:
            out.add(cod, "BAIXA" if cod == "CFOP_DIVERGENTE" and entrada and not propria else "MEDIA", n, xml=x,
                    escrit=origem, campo="CFOP", item=it, produto=prod, sped=s["cfop"], sefaz=d["cfop"],
                    detalhe=f"CST do documento: {d['cst_icms'] or '-'}.")
        # CST
        if entrada and not propria:
            if _classe(d["cst_icms"]) != _classe(s["cst_icms"]):
                out.add("CST_ICMS_DIVERGENTE", "MEDIA", n, xml=x, escrit=origem, campo="CST_ICMS", item=it,
                        produto=prod, sped=s["cst_icms"], sefaz=d["cst_icms"],
                        detalhe=f"No documento: {_classe(d['cst_icms'])}; na EFD: {_classe(s['cst_icms'])}.")
        elif (s["cst_icms"] or "") != (d["cst_icms"] or ""):
            out.add("CST_ICMS_DIVERGENTE", "MEDIA", n, xml=x, escrit=origem, campo="CST_ICMS", item=it, produto=prod,
                    sped=s["cst_icms"], sefaz=d["cst_icms"])
        # quantidade (só na mesma unidade)
        if (s["unidade"] or "").strip().upper() == (d["unidade"] or "").strip().upper() \
                and abs((s["qtd"] or 0) - (d["qtd"] or 0)) > 0.0001:
            out.add("QTD_DIVERGENTE", "MEDIA", n, xml=x, escrit=origem, campo="QTD", item=it, produto=prod,
                    sped=s["qtd"], sefaz=d["qtd"], diferenca=None,
                    detalhe=f"Unidade {s['unidade']}.")
        # valor e desconto
        dv = (s["vl_item"] or 0) - (d["vl_item"] or 0)
        if dv < -TOL:
            out.add("VALOR_ITEM_MENOR", "MEDIA", n, xml=x, escrit=origem, campo="VL_ITEM", item=it, produto=prod,
                    sped=_r(s["vl_item"]), sefaz=_r(d["vl_item"]), diferenca=_r(dv))
        elif dv > TOL:
            despesas.append((k, dv, abs(dv - (d["vl_ipi"] or 0)) <= TOL))
        if abs((s["vl_desc"] or 0) - (d["vl_desc"] or 0)) > TOL:
            out.add("DESCONTO_DIVERGENTE", "BAIXA", n, xml=x, escrit=origem, campo="VL_DESC", item=it, produto=prod,
                    sped=_r(s["vl_desc"]), sefaz=_r(d["vl_desc"]), diferenca=_r(s["vl_desc"]) - _r(d["vl_desc"]))
        # ICMS do item (fornecedor do Simples: o crédito é o vCredICMSSN da nota, conferido abaixo pelo total)
        if not (simples and entrada):
            _icms(out, origem, n, x, s["vl_icms"], d["vl_icms"], entrada, it, prod, "VL_ICMS",
                  ctx=dict(cfop=s["cfop"], cst=d["cst_icms"], ncm=d["ncm"] or s["ncm"]))
        # ICMS-ST retido nesta operação
        st_doc = d["vl_icms_st"] if _st_da_operacao(d["cst_icms"]) else 0.0
        if entrada and not propria:
            st_s += s["vl_icms_st"] or 0
            st_d += st_doc or 0
            if abs((s["vl_icms_st"] or 0) - (st_doc or 0)) > TOL:
                st_itens.append(str(k))
        elif abs((s["vl_icms_st"] or 0) - (st_doc or 0)) > TOL:
            out.add("ICMS_ST_DIVERGENTE", "BAIXA" if entrada else "MEDIA", n, xml=x, escrit=origem,
                    campo="VL_ICMS_ST", item=it, produto=prod, sped=_r(s["vl_icms_st"]), sefaz=_r(st_doc),
                    diferenca=_r(s["vl_icms_st"]) - _r(st_doc))
    if st_itens:
        out.add("ICMS_ST_DIVERGENTE", "BAIXA", n, xml=x, escrit=origem, campo="VL_ICMS_ST", item=", ".join(st_itens),
                sped=_r(st_s), sefaz=_r(st_d), diferenca=_r(st_s) - _r(st_d),
                detalhe=f"{len(st_itens)} item(ns) com ICMS-ST retido pelo fornecedor diferente do lançado.")
    if simples and entrada:
        cred = sum(i["vl_icms"] or 0 for i in por_s.values())
        _icms(out, origem, n, x, cred, x["vl_cred_sn"], entrada, None, "Fornecedor do Simples Nacional (vCredICMSSN)",
              "VL_ICMS")
    if despesas:
        so_ipi = all(e[2] for e in despesas)
        out.add("VALOR_ITEM_COM_DESPESAS", "BAIXA", n, xml=x, escrit=origem, campo="VL_ITEM",
                item=", ".join(str(e[0]) for e in despesas), diferenca=round(sum(e[1] for e in despesas), 2),
                detalhe=(f"{len(despesas)} item(ns) com valor acima do vProd" +
                         (" (diferença = IPI do item)." if so_ipi else " (IPI, frete ou outras despesas rateados).")))


def _c190(out, origem, n, x, c190, itx):
    def chave(cst, cfop, aliq):
        return ((cst or "").strip(), (cfop or "").strip(), round(float(aliq or 0), 2))

    doc = defaultdict(lambda: [0.0, 0.0, 0.0])
    for i in itx:
        g = doc[chave(i["cst_icms"], i["cfop"], i["aliq_icms"])]
        g[0] += i["vl_bc_icms"] or 0
        g[1] += i["vl_icms"] or 0
        g[2] += (i["vl_icms_st"] or 0) if _st_da_operacao(i["cst_icms"]) else 0
    esc = defaultdict(lambda: [0.0, 0.0, 0.0])
    for r in c190:
        g = esc[chave(r["cst_icms"], r["cfop"], r["aliq_icms"])]
        g[0] += r["vl_bc_icms"] or 0
        g[1] += r["vl_icms"] or 0
        g[2] += r["vl_icms_st"] or 0
    for k in sorted(set(doc) | set(esc)):
        a, b = esc.get(k, [0.0, 0.0, 0.0]), doc.get(k, [0.0, 0.0, 0.0])
        if any(abs(a[j] - b[j]) > TOL for j in range(3)):
            out.add("C190_DIVERGENTE", "MEDIA", n, xml=x, escrit=origem, campo="C190",
                    sped=f"BC {_r(a[0])} / ICMS {_r(a[1])} / ST {_r(a[2])}" if k in esc else "não lançado",
                    sefaz=f"BC {_r(b[0])} / ICMS {_r(b[1])} / ST {_r(b[2])}" if k in doc else "não existe",
                    diferenca=_r(a[1]) - _r(b[1]),
                    detalhe=f"CST {k[0]} · CFOP {k[1]} · alíquota {k[2]:g}%")


def _cruzar_itens_contrib(out, origem, n, x, por_s, por_x, entrada, propria, stats):
    for k in sorted(set(por_s) & set(por_x)):
        s, d = por_s[k], por_x[k]
        stats["itens_conferidos"] += 1
        prod, it = d["descricao"] or s["descricao"], str(k)
        if not entrada and propria:
            if (s["cst_pis"] or "") != (d["cst_pis"] or "") or (s["cst_cofins"] or "") != (d["cst_cofins"] or ""):
                out.add("CST_PISCOFINS_DIVERGENTE", "MEDIA", n, xml=x, escrit=origem, campo="CST_PIS/CST_COFINS",
                        item=it, produto=prod, sped=f"{s['cst_pis']}/{s['cst_cofins']}",
                        sefaz=f"{d['cst_pis']}/{d['cst_cofins']}")
            vs = (s["vl_pis"] or 0) + (s["vl_cofins"] or 0)
            vd = (d["vl_pis"] or 0) + (d["vl_cofins"] or 0)
            if abs(vs - vd) > TOL:
                cod, grav = ("PISCOFINS_DEBITO_MENOR", "ALTA") if vs < vd else ("PISCOFINS_DEBITO_MAIOR", "BAIXA")
                out.add(cod, grav, n, xml=x, escrit=origem, campo="VL_PIS + VL_COFINS", item=it, produto=prod,
                        sped=_r(vs), sefaz=_r(vd), diferenca=_r(vs) - _r(vd))
        elif entrada and not propria:
            cred = (s["vl_pis"] or 0) + (s["vl_cofins"] or 0)
            if (s["cst_pis"] in CST_PISCOF_CREDITO and cred > TOL
                    and (d["cst_pis"] or "") in CST_PISCOF_SEM_TRIBUTO):
                out.add("CREDITO_PISCOFINS_VEDADO", "ALTA", n, xml=x, escrit=origem, campo="CST_PIS/VL_PIS",
                        item=it, produto=prod, sped=f"CST {s['cst_pis']} · crédito {_r(cred)}",
                        sefaz=f"CST {d['cst_pis']}", diferenca=_r(cred),
                        detalhe=f"NCM {d['ncm'] or s['ncm'] or '-'}.")


def _resumo(inc: list[dict], stats: dict) -> dict:
    por = {}
    for a in inc:
        k = (a["codigo"], a["gravidade"])
        r = por.setdefault(k, dict(codigo=a["codigo"], titulo=a["titulo"], gravidade=a["gravidade"],
                                   escrituracao=a["escrituracao"], qtd=0, notas=set(), diferenca=0.0))
        r["qtd"] += 1
        r["notas"].add(a["chave"] or a["numero"])
        r["diferenca"] += a["diferenca"] or 0
    linhas = []
    for r in sorted(por.values(), key=lambda r: ({"ALTA": 0, "MEDIA": 1, "BAIXA": 2}[r["gravidade"]], -r["qtd"])):
        r["notas"] = len(r["notas"])
        r["diferenca"] = round(r["diferenca"], 2)
        linhas.append(r)
    return dict(total=len(inc), alta=sum(a["gravidade"] == "ALTA" for a in inc),
                media=sum(a["gravidade"] == "MEDIA" for a in inc), baixa=sum(a["gravidade"] == "BAIXA" for a in inc),
                por_tipo=linhas, **stats)
