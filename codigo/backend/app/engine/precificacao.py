"""Precificação com os impostos de 2027.

Preço sugerido pelo markup sobre o preço de venda (sem IBS e CBS):
    preço = custo líquido ÷ (1 − (impostos por dentro + comissão + cartão + margem))
- custo líquido = custo da compra + frete + seguro + outras despesas + IPI + ICMS-ST − créditos recuperáveis
- impostos por dentro: ICMS (fora do Simples e sem ST), DAS (Simples), IRPJ e CSLL presumidos (Presumido)
- IBS e CBS (fora do Simples com tudo no DAS) são por fora: calculados sobre (preço − ICMS) com a redução do
  cClassTrib do produto (LC 214/2025, art. 12, § 2º) e somados para chegar ao preço final ao consumidor. O imposto a
  pagar é o débito menos o crédito da compra.
- 2027: CBS 10,4% (Resolução do Senado nº 61/2026 menos 0,1 ponto, art. 347) e IBS 0,05% + 0,05% (art. 344);
  cobrados a partir de 01/03/2027, quando PIS e Cofins são extintos (acordo no STF, ADIs 8.053 e 8.071).
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from pathlib import Path

from .. import config, db
from ..parsers.nfe_xml import _strip_ns, iter_xml_sources
from ..rules.loader import carregar
from . import correcoes
from .comum import INICIO_CBS, contem, norm
from .consulta_ncm import aliquotas_efetivas, cesta_nacional, cesta_sc, consultar, so_digitos, tabela
from ..parsers.sped_common import only_cnpj
from .sugestao_icms import alcool_carburante

DATA_REF = INICIO_CBS
REGIMES = {"SIMPLES": "Simples Nacional (IBS e CBS no DAS)",
           "SIMPLES_HIBRIDO": "Simples Nacional híbrido (IBS e CBS por fora)",
           "PRESUMIDO": "Lucro Presumido", "REAL": "Lucro Real"}
CST_ST = {"10", "30", "60", "70", "201", "202", "203", "500"}
CAMPOS = ("nome", "cnpj", "uf", "regime", "aliq_das", "parte_icms_das", "icms_interno", "irpj_csll", "ir_real",
          "comissao", "cartao", "margem_padrao", "cesta_sc")


def D(v) -> Decimal:
    return Decimal(str(v or 0))


def r2(v) -> Decimal:
    return D(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


# ------------------------------------------------------------------------------------------ clientes
def clientes() -> list[dict]:
    with db.tx() as con:
        cs = db.rows(con, "SELECT * FROM prec_clientes ORDER BY nome")
        for c in cs:
            c["grupos"] = db.rows(con, "SELECT * FROM prec_grupos WHERE cliente_id=? ORDER BY nome", (c["id"],))
    return cs


def cliente(cid: int) -> dict | None:
    return next((c for c in clientes() if c["id"] == cid), None)


def cliente_por_cnpj(cnpj: str) -> dict | None:
    return next((c for c in clientes() if c["cnpj"] and c["cnpj"] == only_cnpj(cnpj)), None)


def salvar_cliente(dados: dict) -> dict:
    d = {k: dados[k] for k in CAMPOS if k in dados}
    if "cnpj" in d:
        d["cnpj"] = only_cnpj(d["cnpj"]) or None
    if d.get("regime") and d["regime"] not in REGIMES:
        raise ValueError("Regime inválido.")
    if not (d.get("nome") or dados.get("id")):
        raise ValueError("Informe o nome do cliente.")
    with db.tx() as con:
        if dados.get("id"):
            if d:
                con.execute(f"UPDATE prec_clientes SET {', '.join(f'{k}=?' for k in d)} WHERE id=?",
                            (*d.values(), dados["id"]))
            cid = dados["id"]
        else:
            cur = con.execute(f"INSERT INTO prec_clientes ({', '.join(d)}) VALUES ({', '.join('?' for _ in d)})",
                              tuple(d.values()))
            cid = cur.lastrowid
        if "grupos" in dados:
            con.execute("DELETE FROM prec_grupos WHERE cliente_id=?", (cid,))
            for g in dados["grupos"]:
                if not (g.get("nome") or "").strip():
                    continue
                pre = ",".join(p for p in (so_digitos(x) for x in str(g.get("ncm_prefixos") or "").replace(";", ",")
                                           .split(",")) if p)
                con.execute("INSERT INTO prec_grupos (cliente_id, nome, ncm_prefixos, margem, icms) VALUES (?,?,?,?,?)",
                            (cid, g["nome"].strip(), pre, float(g.get("margem") or 0),
                             None if g.get("icms") in (None, "") else float(g["icms"])))
    return cliente(cid)


def excluir_cliente(cid: int) -> None:
    with db.tx() as con:
        con.execute("DELETE FROM prec_grupos WHERE cliente_id=?", (cid,))
        con.execute("DELETE FROM prec_clientes WHERE id=?", (cid,))


def grupo_do(c: dict, ncm: str) -> dict:
    """Grupo do produto pelo NCM (o prefixo mais longo que bate); sem grupo, a margem padrão do cliente."""
    melhor, tam = None, -1
    for g in c.get("grupos", []):
        for p in (g["ncm_prefixos"] or "").split(","):
            if p and ncm.startswith(p) and len(p) > tam:
                melhor, tam = g, len(p)
    return melhor or {"nome": "Padrão", "margem": c["margem_padrao"], "icms": None}


def _icms_ncm(base, uf: str, ncm: str, descricao: str):
    desc = norm(descricao)
    for r in base.icms_ncm:
        if r.get("uf") == uf and any(ncm.startswith(p) for p in r.get("ncm_prefixos", [])):
            pal = [norm(x) for x in r.get("palavras", [])]
            if pal and not contem(desc, pal):
                continue
            achou = r
            # regra mais específica com palavras (ex.: protetor solar 17%) vence a genérica
            for r2_ in base.icms_ncm:
                if r2_ is not r and r2_.get("uf") == uf and r2_.get("palavras") and \
                        any(ncm.startswith(p) for p in r2_.get("ncm_prefixos", [])) and \
                        contem(desc, [norm(x) for x in r2_["palavras"]]):
                    achou = r2_
            return achou["aliquota"]
    return None


# ------------------------------------------------------------------------------------------ cálculo
# Combustíveis do regime monofásico (LC 214/2025, art. 172; ICMS ad rem da LC 192/2022): o imposto é cobrado uma vez
# só, no produtor/importador. Na revenda (distribuidora e posto) não há ICMS, CBS nem IBS a destacar ou pagar.
# Lubrificantes (2710.19.3x) ficam fora: não estão na lista do art. 172.
COMBUSTIVEIS = ("271012", "2710191", "2710192", "271020", "2711", "220710", "220720", "3826")
PIS_COFINS_DAS = Decimal("15.5")   # parte aproximada de PIS/COFINS (hoje CBS) no DAS do comércio, segregada na monofásica


def monofasico(ncm: str, cst_icms: str = "", descricao: str = "") -> bool:
    n = so_digitos(ncm)
    if n.startswith("2207") and descricao and (cst_icms or "")[-2:] != "61" \
            and not alcool_carburante(carregar(), n, descricao):
        return False                                   # álcool de limpeza (líquido ou gel): tributado normalmente
    if n.startswith("27101932") or n.startswith("2710193"):
        return False
    return any(n.startswith(x) for x in COMBUSTIVEIS) or (cst_icms or "")[-2:] == "61"


def calcular(c: dict, item: dict, margem_override=None) -> dict:
    """item: descricao, ncm, quantidade, custo_unit (valor do produto), frete, seguro, outras, ipi, icms_st,
    credito_icms, cbs_compra, ibs_compra (valores unitários), st (bool)."""
    t = tabela()
    regime = c["regime"]
    simples = regime == "SIMPLES"
    regular_ibs = regime != "SIMPLES"           # IBS e CBS por fora (híbrido, Presumido, Real)
    ncm = so_digitos(item.get("ncm"))
    mono = monofasico(ncm, item.get("cst_icms", ""), item.get("descricao", ""))
    st = bool(item.get("st")) or mono
    g = grupo_do(c, ncm)
    margem = D(margem_override if margem_override not in (None, "") else g["margem"])

    # custo líquido
    custo = D(item.get("custo_unit"))
    acrescimos = D(item.get("frete")) + D(item.get("seguro")) + D(item.get("outras")) + D(item.get("ipi")) + \
        D(item.get("icms_st"))
    cred_icms = D(item.get("credito_icms")) if (not regime.startswith("SIMPLES") and not st) else Decimal(0)
    cbs_ibs_compra = D(item.get("cbs_compra")) + D(item.get("ibs_compra"))
    cred_cbs_ibs = cbs_ibs_compra if (regular_ibs and not mono) else Decimal(0)
    # no Simples com tudo no DAS, a CBS e o IBS pagos na compra não viram crédito: entram no custo
    custo_liq = custo + acrescimos - cred_icms + (cbs_ibs_compra if simples else Decimal(0))

    # impostos por dentro
    base = carregar()
    cesta = cesta_sc(base, ncm, item.get("descricao", ""), c.get("uf") or "SC")
    icms_aliq = Decimal(0)
    if not st and not regime.startswith("SIMPLES"):
        if g.get("icms") is not None:
            icms_aliq = D(g["icms"])
        elif cesta and c.get("cesta_sc", 1):
            icms_aliq = D(cesta["carga"])          # cesta básica de SC: carga efetiva de 7%
        else:
            icms_aliq = D(_icms_ncm(base, c.get("uf") or "SC", ncm, item.get("descricao", "")) or c["icms_interno"])
    das = Decimal(0)
    if regime.startswith("SIMPLES"):
        das = D(c["aliq_das"])
        if st:   # com ST, a parte do ICMS sai do DAS (LC 123/2006, art. 18, § 4º-A)
            das = das * (1 - (D(c["parte_icms_das"]) + (PIS_COFINS_DAS if mono else 0)) / 100)
    irpj = D(c["irpj_csll"]) if regime == "PRESUMIDO" else Decimal(0)
    despesas = D(c["comissao"]) + D(c["cartao"])
    soma = icms_aliq + das + irpj + despesas + margem
    if soma >= 100:
        raise ValueError(f"{item.get('descricao')}: impostos, despesas e margem somam {soma}% (precisa ser menos de 100%).")
    preco = custo_liq / (1 - soma / 100)

    # IBS e CBS por fora, com a redução do cClassTrib do produto
    r = consultar(ncm, item.get("descricao", ""), DATA_REF, base) if len(ncm) == 8 else None
    corr = correcoes.buscar(c.get("cnpj") or "", item.get("descricao", ""), ncm) if ncm else None
    cod = (corr or {}).get("cclasstrib") or ((r or {}).get("sugestao") or {}).get("cclasstrib") or "000001"
    aviso = ""
    if r and not r.get("sugestao") and not corr:
        aviso = "cClassTrib não definido para o NCM (várias opções): calculado como tributação integral."
    elif r and not r["ncm_valido"]:
        aviso = "NCM inválido: calculado como tributação integral."
    elif r and not corr and r["situacao"] != "CERTO":
        aviso = f"Confira o cClassTrib {cod} na Consulta de NCM: {r['conferir'][:160]}"
    if cod == "620001" and not mono and not corr:
        # o 620001 é só para os combustíveis do art. 172; lubrificante e outros derivados têm tributação normal
        cod, aviso = "000001", "Não é combustível do art. 172 (ex.: lubrificante): calculado com tributação integral."
    cl = t.classificacao(cod, DATA_REF) or t.classificacao("000001", DATA_REF)
    ef = aliquotas_efetivas(t, dict(cl, codigo=cod), DATA_REF)
    icms_valor = preco * icms_aliq / 100
    base_ibs = preco - icms_valor
    cobra_ibs = regular_ibs and not mono
    cbs = base_ibs * (ef["CBS"] or 0) / 100 if cobra_ibs else Decimal(0)
    ibs = base_ibs * ((ef["IBSUF"] or 0) + (ef["IBSMun"] or 0)) / 100 if cobra_ibs else Decimal(0)
    if mono:
        cod, aviso = "620001", ("Combustível monofásico: o ICMS, a CBS e o IBS já foram cobrados no produtor/importador; "
                                "na revenda não há imposto sobre o consumo a pagar.")
        cl = t.classificacao(cod, DATA_REF) or cl
        if margem >= 20:
            aviso += f" Margem de {margem}% está alta para combustível: crie um grupo 'Combustíveis' com a margem real do posto."
    preco_final = preco + cbs + ibs

    das_valor = preco * das / 100
    irpj_valor = preco * irpj / 100
    lucro = preco * margem / 100
    ir_real = lucro * D(c["ir_real"]) / 100 if regime == "REAL" else Decimal(0)
    pagar = {
        "ICMS": icms_valor - cred_icms if icms_aliq else Decimal(0),
        "CBS": cbs - (D(item.get("cbs_compra")) if cobra_ibs else 0),
        "IBS": ibs - (D(item.get("ibs_compra")) if cobra_ibs else 0),
        "DAS": das_valor, "IRPJ/CSLL": irpj_valor + ir_real,
    }
    total_imp = sum(pagar.values(), Decimal(0))
    return {
        "descricao": item.get("descricao", ""), "codigo": item.get("codigo", ""), "ncm": ncm,
        "quantidade": float(D(item.get("quantidade") or 1)), "grupo": g["nome"], "margem": float(margem),
        "st": st, "monofasico": mono, "cclasstrib": cod, "reducao": float(t.reducao(cl, "CBS", DATA_REF)), "aviso": aviso,
        "cesta_nacional": cod == "200003" and (bool(corr) or (r or {}).get("situacao") == "CERTO"), "cesta_conferir": cod == "200003" and not corr and bool((r or {}).get("cesta_conferir")), "cesta_sc": cesta,
        "custo": float(r2(custo)), "acrescimos": float(r2(acrescimos)), "creditos": float(r2(cred_icms + cred_cbs_ibs)),
        "custo_liquido": float(r2(custo_liq)), "preco_sugerido": float(r2(preco)), "cbs": float(r2(cbs)),
        "ibs": float(r2(ibs)), "preco_final": float(r2(preco_final)),
        "percentuais": {"ICMS": float(icms_aliq), "DAS": float(r2(das)), "IRPJ/CSLL": float(irpj),
                        "Comissão e cartão": float(despesas), "Margem": float(margem),
                        "CBS": float(ef["CBS"] or 0) if cobra_ibs else 0,
                        "IBS": float((ef["IBSUF"] or 0) + (ef["IBSMun"] or 0)) if cobra_ibs else 0},
        "impostos": {k: float(r2(v)) for k, v in pagar.items() if v},
        "total_impostos": float(r2(total_imp)), "lucro": float(r2(lucro - ir_real)),
        "comissao_cartao": float(r2(preco * despesas / 100)),
        "carga": float(r2(total_imp / preco_final * 100)) if preco_final else 0,
    }


# ------------------------------------------------------------------------------------------ XML de entrada
def _t(el, path):
    x = el.find(path) if el is not None else None
    return (x.text or "").strip() if x is not None and x.text else ""


def ler_entradas(paths: list[Path]) -> list[dict]:
    """Itens das notas de compra (NF-e), com o custo unitário e os créditos de cada um."""
    out = []
    for nome, dados in iter_xml_sources(paths):
        try:
            root = _strip_ns(ET.fromstring(dados))
        except ET.ParseError:
            continue
        inf = root.find(".//infNFe")
        if inf is None:
            continue
        ide, emit, dest = inf.find("ide"), inf.find("emit"), inf.find("dest")
        for det in inf.findall("det"):
            prod, imp = det.find("prod"), det.find("imposto")
            q = D(_t(prod, "qCom") or 1) or Decimal(1)
            icms = next(iter(imp.find("ICMS"))) if imp is not None and imp.find("ICMS") is not None and \
                len(imp.find("ICMS")) else None
            cst = _t(icms, "CST") or _t(icms, "CSOSN")
            st_val = D(_t(icms, "vICMSST")) + D(_t(icms, "vFCPST"))
            ipi = imp.find("IPI/IPITrib") if imp is not None else None
            g = imp.find("IBSCBS/gIBSCBS") if imp is not None else None
            u = lambda v: D(v) / q  # noqa: E731
            out.append({
                "arquivo": nome, "nota": _t(ide, "nNF"), "emissao": (_t(ide, "dhEmi") or _t(ide, "dEmi"))[:10],
                "fornecedor": _t(emit, "xNome"), "cnpj_dest": only_cnpj(_t(dest, "CNPJ") or _t(dest, "CPF")),
                "nome_dest": _t(dest, "xNome"), "codigo": _t(prod, "cProd"), "descricao": _t(prod, "xProd"),
                "ncm": so_digitos(_t(prod, "NCM")), "unidade": _t(prod, "uCom"), "quantidade": float(q),
                "custo_unit": float(u(D(_t(prod, "vProd")) - D(_t(prod, "vDesc")))),
                "frete": float(u(_t(prod, "vFrete"))), "seguro": float(u(_t(prod, "vSeg"))),
                "outras": float(u(_t(prod, "vOutro"))), "ipi": float(u(_t(ipi, "vIPI"))),
                "icms_st": float(u(st_val)), "st": cst in CST_ST or st_val > 0, "cst_icms": cst,
                "credito_icms": float(u(D(_t(icms, "vICMS")) or D(_t(icms, "vCredICMSSN")))),
                "cbs_compra": float(u(_t(g, "gCBS/vCBS"))),
                "ibs_compra": float(u(D(_t(g, "gIBSUF/vIBSUF")) + D(_t(g, "gIBSMun/vIBSMun")))),
            })
    return out


def ler_sped(path: Path) -> list[dict]:
    """Itens das notas de entrada do SPED Fiscal (EFD ICMS/IPI): C100 + C170, com a descrição e o NCM do cadastro
    do próprio cliente (0200). Frete, seguro e outras despesas do C100 são rateados pelo valor de cada item."""
    from ..parsers.sped_common import campo, iter_registros, num, only_digits
    cnpj = nome = ""
    produtos: dict = {}
    participantes: dict = {}
    nota = None
    itens_nota: list = []
    out: list = []

    def fechar():
        if not nota or not itens_nota:
            return
        total = sum(max(i["_vl"], 0) for i in itens_nota) or 1
        for i in itens_nota:
            peso = max(i["_vl"], 0) / total
            q = i["quantidade"] or 1
            i["frete"] = nota["frete"] * peso / q
            i["seguro"] = nota["seguro"] * peso / q
            i["outras"] = nota["outras"] * peso / q
            i.pop("_vl")
            out.append(i)

    for f in iter_registros(path):
        reg = campo(f, 1)
        if reg == "0000":
            nome, cnpj = campo(f, 6), only_cnpj(campo(f, 7))
        elif reg == "0150":
            participantes[campo(f, 2)] = campo(f, 3)
        elif reg == "0200":
            produtos[campo(f, 2)] = {"descricao": campo(f, 3), "unidade": campo(f, 6), "ncm": only_digits(campo(f, 8))}
        elif reg == "C100":
            fechar()
            itens_nota = []
            entrada = campo(f, 2) == "0" and campo(f, 6) in ("00", "01", "06", "07", "08")
            nota = {"numero": campo(f, 8), "data": campo(f, 11) or campo(f, 10), "fornecedor": participantes.get(
                campo(f, 4), campo(f, 4)), "frete": num(campo(f, 18)), "seguro": num(campo(f, 19)),
                "outras": num(campo(f, 20))} if entrada else None
        elif reg == "C170" and nota:
            pr = produtos.get(campo(f, 3), {})
            q = num(campo(f, 5)) or 1.0
            vl, desc = num(campo(f, 7)), num(campo(f, 8))
            cst = campo(f, 10)
            d = nota["data"]
            itens_nota.append({
                "arquivo": path.name, "nota": nota["numero"], "emissao": f"{d[4:8]}-{d[2:4]}-{d[0:2]}" if len(d) == 8 else "",
                "fornecedor": nota["fornecedor"], "cnpj_dest": cnpj, "nome_dest": nome, "codigo": campo(f, 3),
                "descricao": pr.get("descricao") or campo(f, 4), "ncm": pr.get("ncm", ""),
                "unidade": campo(f, 6) or pr.get("unidade", ""), "quantidade": q,
                "custo_unit": (vl - desc) / q, "ipi": num(campo(f, 24)) / q, "icms_st": num(campo(f, 18)) / q,
                "st": cst[-2:] in ("10", "30", "60", "70") or num(campo(f, 18)) > 0, "cst_icms": cst,
                "credito_icms": num(campo(f, 15)) / q, "cbs_compra": 0.0, "ibs_compra": 0.0, "_vl": vl - desc,
                "origem": "SPED"})
        elif reg in ("C990", "9999"):
            fechar()
            nota, itens_nota = None, []
    fechar()
    return out


def _ultima_compra(itens: list[dict]) -> list[dict]:
    """Um preço por produto: fica a compra mais recente de cada código (ou descrição) do produto."""
    por: dict = {}
    for i in itens:
        k = (i.get("cnpj_dest"), i.get("codigo") or norm(i.get("descricao")), i.get("ncm"))
        if k not in por or (i.get("emissao") or "") >= (por[k].get("emissao") or ""):
            por[k] = i
    return list(por.values())


def precificar_entradas(paths: list[Path], cliente_id: int | None = None, por_produto: bool | None = None) -> dict:
    from ..parsers.sped_common import identificar_tipo
    speds = [p for p in paths if p.suffix.lower() == ".txt" and identificar_tipo(p) == "EFD_ICMS_IPI"]
    contrib = [p for p in paths if p.suffix.lower() == ".txt" and p not in speds]
    itens = ler_entradas([p for p in paths if p.suffix.lower() != ".txt"])
    for sp in speds:
        itens += ler_sped(sp)
    if not itens:
        if contrib:
            raise ValueError("O arquivo é o SPED Contribuições. Para a precificação, use o SPED Fiscal (EFD ICMS/IPI) "
                             "ou os XMLs das notas de compra.")
        raise ValueError("Nenhuma nota de compra encontrada (XML de NF-e ou SPED Fiscal com C100/C170 de entrada).")
    total_itens = len(itens)
    if por_produto if por_produto is not None else bool(speds):
        itens = _ultima_compra(itens)
    destinos = {i["cnpj_dest"]: i["nome_dest"] for i in itens}
    c = cliente(cliente_id) if cliente_id else None
    if c is None and len(destinos) == 1:
        c = cliente_por_cnpj(next(iter(destinos)))
    if c is None:
        cnpj, nome = next(iter(destinos.items()))
        return {"precisa_cliente": True, "cnpj": cnpj, "nome": nome, "itens": len(itens)}
    linhas = []
    for i in itens:
        if c.get("cnpj") and i["cnpj_dest"] not in ("", c["cnpj"]):
            continue
        try:
            linhas.append(dict(calcular(c, i), nota=i["nota"], fornecedor=i["fornecedor"], unidade=i["unidade"],
                               emissao=i["emissao"], entrada=i))
        except ValueError as e:
            linhas.append({"descricao": i["descricao"], "codigo": i["codigo"], "ncm": i["ncm"], "erro": str(e),
                           "entrada": i, "quantidade": i["quantidade"], "impostos": {}, "custo_liquido": 0,
                           "preco_final": 0, "lucro": 0})
    outros = len(itens) - len(linhas)
    return {"cliente": c, "linhas": linhas, "outros_destinos": outros, "itens_lidos": total_itens,
            "do_sped": bool(speds), "por_produto": len(itens) != total_itens or bool(speds),
            "arquivo": gerar_excel(c, linhas).name, "resumo": resumo(linhas)}


def resumo(linhas: list[dict]) -> dict:
    tot = lambda k: round(sum(l[k] * l["quantidade"] for l in linhas), 2)  # noqa: E731
    imp: dict = {}
    for l in linhas:
        for k, v in l["impostos"].items():
            imp[k] = round(imp.get(k, 0) + v * l["quantidade"], 2)
    return {"produtos": len(linhas), "custo": tot("custo_liquido"), "venda": tot("preco_final"),
            "cesta": sum(1 for l in linhas if l.get("cesta_nacional") or l.get("cesta_conferir") or l.get("cesta_sc")),
            "impostos": round(sum(imp.values()), 2), "por_imposto": imp, "lucro": tot("lucro")}


def _cesta_txt(l: dict) -> str:
    partes = []
    if l.get("cesta_nacional"):
        partes.append("Cesta Básica Nacional: IBS/CBS zero (LC 214, Anexo I)")
    if l.get("cesta_conferir"):
        partes.append("Cesta Básica Nacional (conferir a condição do Anexo I): IBS/CBS zero")
    if l.get("cesta_sc"):
        partes.append(f"Cesta básica SC: ICMS 7% ({l['cesta_sc']['fundamento']})")
    return "; ".join(partes)


# ------------------------------------------------------------------------------------------ Excel
def gerar_excel(c: dict, linhas: list[dict]) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    from ..reports.relatorios import NAVY, _livre
    wb = Workbook()
    ws = wb.active
    ws.title = "Precificação"
    ws["A1"] = f"Precificação 2027 · {c['nome']} · {REGIMES[c['regime']]}"
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = ("Preço sugerido sem IBS/CBS (markup sobre o preço de venda) e preço final com IBS/CBS por fora. "
                "CBS 10,4% e IBS 0,1% a partir de 01/03/2027 (Resolução do Senado nº 61/2026; LC 214/2025, arts. 344 e 347), com a "
                "redução do cClassTrib de cada produto. Valores por unidade.")
    ws.merge_cells("A2:T2")
    ws["A2"].alignment = Alignment(wrap_text=True)
    ws.row_dimensions[2].height = 32
    cols = ["Nota", "Fornecedor", "Código", "Descrição", "NCM", "Qtd", "Grupo", "Margem %", "ST", "cClassTrib",
            "Custo", "Frete/IPI/ST/outros", "Créditos", "Custo líquido", "Preço sugerido", "CBS", "IBS",
            "Preço final", "Impostos a pagar", "Carga %", "Lucro", "Cesta básica", "Aviso"]
    ws.append([])
    ws.append(cols)
    head, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=NAVY)
    for i, w in enumerate([9, 26, 12, 40, 11, 7, 14, 9, 5, 10, 11, 12, 11, 12, 12, 9, 9, 12, 12, 8, 11, 34, 40], 1):
        cel = ws.cell(row=4, column=i)
        cel.font, cel.fill = head, fill
        cel.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[cel.column_letter].width = w
    ws.freeze_panes = "E5"
    for l in linhas:
        ws.append([l.get("nota", ""), l.get("fornecedor", ""), l["codigo"], l["descricao"], l["ncm"], l["quantidade"],
                   l["grupo"], l["margem"], "Sim" if l["st"] else "", l["cclasstrib"], l["custo"], l["acrescimos"],
                   l["creditos"], l["custo_liquido"], l["preco_sugerido"], l["cbs"], l["ibs"], l["preco_final"],
                   l["total_impostos"], l["carga"], l["lucro"], _cesta_txt(l), l["aviso"]])
        if l.get("cesta_nacional") or l.get("cesta_conferir") or l.get("cesta_sc"):
            for cel in ws[ws._current_row]:   # max_row percorre a planilha toda (lento)
                cel.fill = PatternFill("solid", fgColor="E8F5E9")
    for row in ws.iter_rows(min_row=5, min_col=11, max_col=21):
        for cel in row:
            cel.number_format = '#,##0.00'
    nome = "".join(ch for ch in c["nome"] if ch.isalnum() or ch in " -_")[:40].strip().replace(" ", "_")
    out = _livre(config.DATA_DIR / "relatorios" / f"Precificacao_{nome}_{date.today().strftime('%Y-%m-%d')}.xlsx")
    wb.save(out)
    return out
