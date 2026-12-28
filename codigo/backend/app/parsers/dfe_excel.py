"""Planilha de itens de NF-e baixada do DF-e / SAT (SEF/SC) — "Excel Itens das notas NF-es".

Cada linha é um item de nota com os campos do XML (chave, emitente, destinatário, produto, ICMS, ICMS-ST, PIS/COFINS,
IBS/CBS). Serve no lugar dos XMLs quando o cliente não tem os arquivos: vira a mesma estrutura de nota que o leitor de
XML produz, e o resto do programa (cruzamento com a EFD, malha, crédito de ICMS) funciona igual.
"""
from __future__ import annotations

from pathlib import Path

from .sped_common import only_chave, only_cnpj, only_digits

COLUNAS_MINIMAS = {"ChaveAcesso", "IdItem", "ValorICMS", "NcmProduto", "CfopProduto"}


# Nomes alternativos das colunas (planilhas de itens de NFC-e e exportações com nome diferente). O nome do
# leiaute de NF-e do DF-e tem prioridade; o alternativo só vale quando ele não existe na planilha.
ALIASES = {
    "ChaveAcesso": ("chaveacessonfce", "chaveacessonfe", "chavedeacesso", "chaveacessodocumento", "chave"),
    "IdItem": ("numeroitem", "nitem", "numitem", "item"),
    "NcmProduto": ("ncm", "codigoncm"),
    "CfopProduto": ("cfop",),
    "ValorICMS": ("valoricms", "vlicms", "vicms"),
    "DataSaidaEntrada": ("datasaidaentradanfe", "datasaida", "datasaidanfe", "dhsaient", "datahorasaidaentrada", "datasaidaoentrada"),
    "DataEmissaoNfe": ("dataemissaonfce", "dataemissao", "dataemissaodocumento", "dhemi"),
    "NumeroDocumento": ("numeronfce", "numeronfe", "numero", "nnf"),
    "SerieDocumento": ("serienfce", "serie"),
    "ValorTotalProduto": ("valorproduto", "vprod", "valortotalitem"),
    "DescricaoProduto": ("descricao", "xprod"),
    "Produto": ("codigoproduto", "cprod"),
    "QuantidadeUnidadeComercial": ("quantidade", "qcom"),
    "UnidadeComercial": ("unidade", "ucom"),
    "ValorDesconto": ("desconto", "vdesc"),
    "ValorBaseCalculoICMS": ("basecalculoicms", "vbc", "valorbcicms"),
    "PercentualIcmsAliq": ("aliquotaicms", "picms"),
    "CnpjEmitente": ("cnpjdoemitente",),
    "SituacaoDocumento": ("situacao", "situacaonfce"),
}


def _n(x) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return "".join(ch for ch in t if ch.isalnum())


def _cabecalho(cab: list) -> list[str]:
    """Troca os nomes alternativos pelo nome do leiaute de NF-e do DF-e."""
    nomes = [str(c) if c is not None else "" for c in cab]
    presentes = set(nomes)
    norm = [_n(c) for c in nomes]
    for canon, alts in ALIASES.items():
        if canon in presentes:
            continue
        for alt in alts:
            if alt in norm:
                i = norm.index(alt)
                if nomes[i] not in ALIASES or nomes[i] == canon:
                    nomes[i] = canon
                    presentes.add(canon)
                    break
    return nomes


def motivo_nao_reconhecida(path: Path) -> str:
    """Por que a planilha não foi aceita: colunas que faltam no cabeçalho ou o erro ao abrir o arquivo."""
    try:
        wb = _abrir(path)
        try:
            for ws in wb.worksheets:
                for i, linha in enumerate(ws.iter_rows(values_only=True, max_row=5)):
                    if COLUNAS_MINIMAS <= set(_cabecalho(list(linha))):
                        return "" if (ws is wb.worksheets[0] and i == 0) else f"cabeçalho na aba {ws.title}, linha {i + 1}"
            cab = next(wb.worksheets[0].iter_rows(values_only=True), ())
            falta = sorted(COLUNAS_MINIMAS - set(_cabecalho(list(cab))))
            return "faltam as colunas " + ", ".join(falta)
        finally:
            wb.close()
    except Exception as e:  # noqa: BLE001
        return f"não foi possível abrir o arquivo ({type(e).__name__}: {e})"


def _abrir(path: Path):
    """Abre o livro só para leitura. No Windows o antivírus pode prender por instantes o arquivo recém-enviado:
    tenta de novo antes de desistir."""
    import time

    import openpyxl
    for tentativa in range(5):
        try:
            return openpyxl.load_workbook(path, read_only=True, data_only=True)
        except PermissionError:
            if tentativa == 4:
                raise
            time.sleep(1 + tentativa)


def eh_planilha_dfe(path: Path) -> bool:
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        return False
    try:
        wb = _abrir(path)
        try:
            cab = next(wb.worksheets[0].iter_rows(values_only=True), ())
            return COLUNAS_MINIMAS <= set(_cabecalho(list(cab)))
        finally:
            wb.close()                      # no Windows, o arquivo fica preso enquanto o livro estiver aberto
    except Exception:  # noqa: BLE001
        return False


def eh_planilha_dfe_notas(path: Path) -> bool:
    """A planilha só de notas (sem itens) não serve: o crédito depende do CST de cada item."""
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        return False
    try:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        cab = {str(c) for c in next(wb.worksheets[0].iter_rows(values_only=True), ()) if c}
        return "ChaveAcesso" in cab and "ValorTotalICMS" in cab and "IdItem" not in cab
    except Exception:  # noqa: BLE001
        return False


def _f(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return float(str(v).replace(".", "").replace(",", ".") or 0)


def _s(v) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _data(v) -> str | None:
    """Data ISO da célula (data do Excel, AAAA-MM-DD ou DD/MM/AAAA); outra coisa vira None."""
    import re
    if hasattr(v, "strftime"):
        return v.strftime("%Y-%m-%d")
    t = _s(v)[:10]
    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", t)
    return f"{m[3]}-{m[2]}-{m[1]}" if m else t if re.fullmatch(r"\d{4}-\d{2}-\d{2}", t) else None


def _situacao_ok(v) -> bool:
    """Autorizada, salvo situação de cancelada, denegada ou inutilizada (planilhas de NFC-e usam outros textos)."""
    t = _n(v)
    return not t or not any(x in t for x in ("cancel", "deneg", "inutil", "101", "110", "301", "302"))


def ler_planilha_dfe(path: Path) -> list[dict]:
    import openpyxl
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    linhas = wb.worksheets[0].iter_rows(values_only=True)
    cab = _cabecalho(list(next(linhas)))
    notas: dict[str, dict] = {}
    for vals in linhas:
        r = dict(zip(cab, vals))
        chave = only_chave(_s(r.get("ChaveAcesso")))
        if len(chave) != 44:
            continue
        data = r.get("DataEmissaoNfe")
        data = data.strftime("%Y-%m-%d") if hasattr(data, "strftime") else (_s(data)[:10] or None)
        # optante do Simples que destaca ICMS em grupo normal (ICMS00/20..., ex.: excesso de sublimite) dá crédito normal;
        # só o grupo ICMSSN (CSOSN) limita o crédito ao vCredICMSSN
        simples = _s(r.get("SnSnaEmitente")) == "1" and _s(r.get("TipoIcmsTag")).upper().startswith("ICMSSN")
        n = notas.get(chave)
        if n is None:
            n = notas[chave] = dict(
                tipo="NFE", arquivo=path.name, chave=chave, modelo=chave[20:22], serie=_s(r.get("SerieDocumento")),
                numero=_s(r.get("NumeroDocumento")), data=data, periodo=data[:7] if data else None, dt_sai=_data(r.get("DataSaidaEntrada")),
                tp_nf="0" if _s(r.get("TipoOperacaoDocumento")).upper().startswith("E") else "1",
                fin_nfe=None, chave_ref=only_chave(_s(r.get("ChaveAcessoDfeRef"))) or None,
                cnpj_emit=only_cnpj(_s(r.get("CnpjEmitente")) or _s(r.get("CpfDoEmitente"))),
                nome_emit="", uf_emit=_s(r.get("UfEmitente")), crt_emit="1" if simples else "3",
                cnpj_dest=only_cnpj(_s(r.get("CnpjDoDestinatario")) or _s(r.get("CpfDoDestinatario"))),
                dest_cpf=bool(_s(r.get("CpfDoDestinatario"))), nome_dest="", uf_dest=_s(r.get("UfDestinatario")),
                cstat="", autorizada=_situacao_ok(r.get("SituacaoDocumento")),
                vl_doc=0.0, vl_icms=0.0, vl_icms_st=0.0, vl_pis=0.0, vl_cofins=0.0, itens=[], fonte="DFE_EXCEL",
            )
        orig = _s(r.get("OrigemMercadoria"))[:1]
        trib = _s(r.get("IcmsTributacao"))
        if simples and len(trib) == 3:
            cst_icms, csosn = orig + trib, trib       # CSOSN com 4 dígitos (origem + CSOSN)
        else:
            cst_icms, csosn = (orig + trib[-2:]) if trib else "", ""
        if n["chave_ref"] is None and only_chave(_s(r.get("ChaveAcessoDfeRef"))):
            n["chave_ref"] = only_chave(_s(r.get("ChaveAcessoDfeRef")))
        it = dict(
            num_item=_s(r.get("IdItem")), cod_item=_s(r.get("Produto")), descricao=_s(r.get("DescricaoProduto")),
            ncm=only_digits(_s(r.get("NcmProduto"))), cest=only_digits(_s(r.get("Cest"))), cfop=_s(r.get("CfopProduto")),
            gtin=only_digits(_s(r.get("GtinProduto"))), gtin_trib=only_digits(_s(r.get("GtinTributavel"))),
            unidade=_s(r.get("UnidadeComercial")), qtd=_f(r.get("QuantidadeUnidadeComercial")),
            vl_item=_f(r.get("ValorTotalProduto")), vl_desc=_f(r.get("ValorDesconto")), vl_frete=_f(r.get("ValorFrete")),
            vl_outro=_f(r.get("ValorOutrasDespesas")), vl_seg=_f(r.get("ValorSeguro")),
            aliq_icms_st=_f(r.get("PercentualIcmsstAliq")), cst_icms=cst_icms, csosn=csosn,
            vl_bc_icms=_f(r.get("ValorBaseCalculoICMS")), aliq_icms=_f(r.get("PercentualIcmsAliq")),
            vl_icms=_f(r.get("ValorICMS")), vl_cred_sn=_f(r.get("ValorIcmssnCredito")),
            vl_bc_icms_st=_f(r.get("ValorBaseCalculoICMSST")) or _f(r.get("ValorIcmsstRetBc")),
            vl_icms_st=_f(r.get("ValorIcmsst")) or _f(r.get("ValorIcmsstRet")), vl_ipi=_f(r.get("ValorIpi")),
            cst_pis=_s(r.get("PisCst")), vl_bc_pis=_f(r.get("ValorPisBc")), aliq_pis=_f(r.get("PercentualPisAliq")),
            vl_pis=_f(r.get("ValorPis")), cst_cofins=_s(r.get("CofinsCst")), vl_bc_cofins=_f(r.get("ValorCofinsBc")),
            aliq_cofins=_f(r.get("PercentualCofinsAliq")), vl_cofins=_f(r.get("ValorCofins")),
            cst_ibscbs=_s(r.get("CstIbscbs")), cclasstrib=_s(r.get("CClassTribIbscbs")),
        )
        n["itens"].append(it)
        # vNF pela regra do MOC da NF-e (W16): vProd - vDesc - vICMSDeson (se deduz) + vST + vFCPST + vFrete + vSeg
        # + vOutro + vII + vIPI + vIPIDevol. A coluna ValorTotalItemNfe (vItem) vem vazia ou incompleta em parte das
        # notas, e o ICMS-ST retido anteriormente (ValorIcmsstRet) não soma no total.
        total_item = (it["vl_item"] - it["vl_desc"] + it["vl_frete"] + _f(r.get("ValorSeguro")) + it["vl_outro"]
                      + _f(r.get("ValorIcmsst")) + _f(r.get("ValorFcpRetSt")) + _f(r.get("ValorIiImposto"))
                      + it["vl_ipi"] + _f(r.get("ValorIpiDevolucao")))
        if _s(r.get("IndicaDeduzDeson")) == "1":
            total_item -= _f(r.get("ValorIcmsDesonerado"))
        n["vl_doc"] += total_item
        n["vl_icms"] += it["vl_icms"]
        n["vl_icms_st"] += it["vl_icms_st"]
        n["vl_pis"] += it["vl_pis"]
        n["vl_cofins"] += it["vl_cofins"]
    for n in notas.values():
        n["itens"].sort(key=lambda i: int(i["num_item"]) if i["num_item"].isdigit() else 0)
        n["vl_cred_sn"] = sum(i["vl_cred_sn"] for i in n["itens"])
        for k in ("vl_doc", "vl_icms", "vl_icms_st", "vl_pis", "vl_cofins"):
            n[k] = round(n[k], 2)
    return list(notas.values())
