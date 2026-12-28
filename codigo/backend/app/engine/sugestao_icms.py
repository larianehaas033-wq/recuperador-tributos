"""Sugestão de CST e alíquota de ICMS por item, para a tela "Abrir a nota e corrigir os itens".

A sugestão não muda nada sozinha: aparece ao lado do item, com o motivo, e só vale se o usuário aceitar.
Ordem de análise de cada item (empresa de SC):
  1. Produto da lista de ST de SC (RICMS/SC-01, Anexo 1-A), em operação interna -> CST x60, sem ICMS próprio.
  2. Hortifrutícola em estado natural, frutas frescas, maçã/pera e ovos -> CST x40, isento
     (RICMS/SC-01, Anexo 2, art. 2º, I, II e LXXVI). Não vale para produto destinado à industrialização,
     nem para amêndoa, avelã, castanha e noz (§ 1º).
  3. Farinhas, feijão preto e carioquinha e arroz, na venda interna a consumidor final -> CST x40, isento até 31/12/2026
     (Anexo 2, art. 1º, XXXVI e XXXVII). Para quem não é consumidor final continua a carga de 7% do item seguinte.
  4. Cesta básica de SC em operação interna -> CST x20, base reduzida para carga de 7% (Anexo 2, art. 11-A).
  5. Demais: CST x00, alíquota interna do produto (17% ou a do NCM) ou a interestadual
     (4% importado; 12% para Sul/Sudeste menos ES; 7% para os demais).
Na entrada, o CST e o destaque seguem a nota do fornecedor: a sugestão só aponta isento/ST, sem trocar a alíquota.
"""
from __future__ import annotations

import re
from types import SimpleNamespace

from .comum import contem, norm, termo
from .consulta_ncm import cesta_sc

# Anexo 2, art. 2º, I (hortifrutícolas em estado natural, frutas frescas), II (ovos) e LXXVI (maçã e pera)
HORTIFRUTI = ("0701", "0702", "07031", "0704", "0705", "0706", "0707", "0708", "0709", "0714", "09101100",
              "0803", "0804", "0805", "08061", "0807", "0808", "0809", "0810", "0603", "04072")
FORA_HORTIFRUTI = ("070320",)            # alho não está na lista do inciso I
# Art. 2º, § 9º: alcança cortado, descascado, embalado ou resfriado; não alcança cozido, congelado, seco nem com adição
NAO_NATURAL = tuple(termo(t) for t in (
    "CONGEL", " CONG ", " IQF ", " SECA ", " SECO ", " SECAS ", " SECOS ", " PASSA ", " PASSAS ", "DESIDRAT", "CRISTALIZ",
    "COZID", "TOSTAD", "TEMPERAD", " EM PO "))
# Produto da lista do inciso I que costuma vir com NCM de outro produto, ou cujo NCM também tem o que não é isento:
# prefixo do NCM -> palavras que mostram o produto fresco, palavras que o descartam e o NCM certo do cadastro
HORTI_DESCRICAO = {
    "071220": (("CEBOLA",), ("FRIT", " PO ", "FLOC", "CRISP", "GRANUL", "MOID", "TRITURAD", "CREME", "SOPA", "TEMPER"), "0703.10.19"),
    "100590": (("MILHO VERDE",), ("LATA", "CONSERVA", "SEMENTE", "PIPOCA", "SACHE"), "0709.99.19"),
    "070390": (("TEMPERO VERDE", "CHEIRO VERDE", "CEBOLINHA", "CEBOLETE", " SALSA ", "SALSINHA"), (), ""),
}
UF_12 = {"PR", "RS", "SP", "RJ", "MG"}     # de SC para Sul e Sudeste (menos ES): 12%; demais destinos: 7%
ORIGEM_4 = {"1", "2", "3", "8"}            # importado (Resolução do Senado 13/2012): 4%
CEST_SEM_ICMS = {"40", "41", "50", "60"}

# RICMS/SC-01, art. 26, § 5º, V: energia elétrica, gasolina automotiva e álcool carburante ficam fora dos 12% do III, n
# (o álcool de limpeza não é carburante: entra nos 12%)
FORA_12_CONTRIB = ("2716", "27101259")

# ICMS monofásico (RICMS/SC-01, Anexo 12, art. 1º): gasolina, diesel, GLP/GLGN e biodiesel. O etanol hidratado não entra.
ICMS_MONO = ("27101259", "27101921", "27111910", "3826")
FUND_MONO_SC = "RICMS/SC-01, Anexo 12, art. 1º; LC 192/2022; Convênios ICMS 199/2022 e 15/2023"


def icms_monofasico(ncm: str, data_iso: str | None = None) -> bool:
    return str(ncm or "").startswith(ICMS_MONO) and (data_iso or "9999") >= "2023-06-01"


def _palavras_alcool(base, desc: str) -> tuple[bool, bool]:
    """(é combustível, é de limpeza) pelas palavras do item da ST do etanol combustível (CEST 06.001.01)."""
    r = next((x for x in base.icms_st_dentro if x.get("cest") == "06.001.01"), {})
    d = norm(desc)
    limpeza = contem(d, tuple(map(termo, r.get("palavras_excluir", []))))
    combustivel = not limpeza and contem(d, tuple(map(termo, r.get("palavras", []))))
    return combustivel, limpeza or (not combustivel and contem(d, ("ALCOOL",)))


def alcool_carburante(base, ncm: str, desc: str) -> bool:
    """Álcool 2207 que é combustível pela descrição (o mesmo NCM traz o álcool de limpeza)."""
    return str(ncm or "").startswith("2207") and _palavras_alcool(base, desc)[0]


def alcool_de_limpeza(base, ncm: str, desc: str) -> bool:
    return str(ncm or "").startswith("2207") and _palavras_alcool(base, desc)[1]


_BASE = None
_BENEF = None


def beneficios(ncm: str, data_iso: str | None, tipos=("Isenção", "Redução da base de cálculo")) -> list[dict]:
    """Benefícios do RICMS/SC-01 Anexo 2 (Tabela 5.2 de cBenef da SEF) que citam o NCM do produto, vigentes na data.
    Quase todos têm condição (fabricante, destinatário, regime especial): servem de aviso para conferir."""
    global _BENEF
    if _BENEF is None:
        import json
        from pathlib import Path
        p = Path(__file__).resolve().parents[1] / "rules" / "beneficios_sc.json"
        _BENEF = json.loads(p.read_text(encoding="utf-8"))["itens"] if p.exists() else []
    ncm = "".join(ch for ch in str(ncm or "") if ch.isdigit())
    d = data_iso or "9999-12-31"
    return [b for b in _BENEF if b["tipo"] in tipos and ncm and any(ncm.startswith(x) for x in b["ncm_prefixos"])
            and (not b.get("vigencia_ini") or b["vigencia_ini"] <= d) and (not b.get("vigencia_fim") or b["vigencia_fim"] >= d)]


def _base():
    global _BASE
    if _BASE is None:
        from ..rules.loader import carregar
        _BASE = carregar()
    return _BASE


def hortifruti(ncm: str, descricao: str) -> dict | None:
    """Hortifrutícola, fruta fresca ou ovo isento (Anexo 2, art. 2º, I, II e LXXVI, e § 9º), pelo NCM e pela descrição.
    ncm_certo vem preenchido quando o NCM do cadastro é de outro produto (ex.: cebola fresca com NCM de cebola seca)."""
    desc = norm(descricao)
    if contem(desc, NAO_NATURAL):
        return None
    if ncm.startswith(HORTIFRUTI) and not ncm.startswith(FORA_HORTIFRUTI):
        return dict(ncm_certo="")
    for pre, (palavras, fora, certo) in HORTI_DESCRICAO.items():
        if ncm.startswith(pre) and contem(desc, tuple(map(termo, palavras))) and not contem(desc, tuple(map(termo, fora))):
            if pre == "071220" and re.search(r"\d ?(G|GR|GRS|GRAMAS)\b", desc):
                return None                               # embalagem em gramas: é a cebola seca, de tempero
            return dict(ncm_certo=certo)
    return None


def reducao(base, ncm: str, data_iso: str | None, uf: str = "SC") -> dict | None:
    """Redução de base por carga efetiva (RICMS/SC-01, Anexo 2, art. 7º, com as listas do Anexo 1)."""
    d = data_iso or "9999-12-31"
    melhor = None
    for r in getattr(base, "reducao_carga", None) or []:
        if r.get("uf") != uf or (r.get("fim") and r["fim"] < d) or (r.get("inicio") and r["inicio"] > d):
            continue
        n = max((len(x) for x in r["ncm_prefixos"] if ncm.startswith(x)), default=0)
        if n and (not melhor or n > melhor[0]):
            melhor = (n, r)
    return melhor[1] if melhor else None


def isento_consumidor(base, ncm: str, descricao: str, data_iso: str | None, uf: str = "SC") -> dict | None:
    """Isenção da cesta básica na venda interna a consumidor final (Anexo 2, art. 1º, XXXVI e XXXVII), vigente na data.
    certo=False: o NCM está na lei, mas a descrição não mostra o produto que ela cita (ex.: feijão sem dizer a cor)."""
    cfg = getattr(base, "isencao_consumidor", None) or {}
    if not cfg or uf != cfg["uf"] or not cfg["inicio"] <= (data_iso or "9999-12-31") <= cfg["fim"]:
        return None
    it = next((x for x in cfg["itens"] if ncm in x["ncm"]), None)
    if it is None:
        return None
    desc = norm(descricao)
    certo = (not it.get("palavras") or any(p in desc for p in it["palavras"])) and not any(
        p in desc for p in cfg["excluir"] + it.get("excluir", []))
    return dict(item=it["item"], certo=certo, fundamento=f"RICMS/SC-01, Anexo 2, art. 1º, {it['inciso']}", fim=cfg["fim"])


def _aliq_interna(base, uf: str, ncm: str, desc: str) -> tuple[float, str]:
    from .icms import MotorIcms
    modal = base.icms_modal.get(uf) or {"aliquota": 17.0, "fundamento": "alíquota interna"}
    al, fund, _, _ = MotorIcms._aliq_esperada(SimpleNamespace(base=base, uf=uf, modal=modal), ncm, desc)
    return float(al), fund


USO_CONSUMO_ATIVO = ("556", "407", "551", "406")       # entradas para uso, consumo ou ativo (CFOP x556/x407/x551/x406)


def sugerir(item: dict, uf_emp: str, uf_part: str | None, data_iso: str | None, base=None,
            contribuinte: bool | None = None) -> dict | None:
    """Sugestão para um item: dict(cst, cfop, aliq, bc, icms, motivo, conferir, ok). ok=True quando o item já está
    como a regra pede (a tela mostra o motivo com um visto). None só sem NCM ou fora de SC (campo 'sem_regra' explica)."""
    base = base or _base()
    uf_emp = (uf_emp or "").upper()
    if uf_emp != "SC":
        return None
    ncm = "".join(ch for ch in str(item.get("ncm") or "") if ch.isdigit())
    desc = str(item.get("descricao") or "")
    cst = str(item.get("cst") or "").zfill(3)
    origem = cst[0] if cst[0] in "012345678" else "0"
    cfop = str(item.get("cfop") or "")
    if not cfop or cfop[0] not in "1235567":
        return None
    if not ncm:
        return dict(sem_regra="Produto sem NCM no cadastro (0200): o programa não tem como aplicar a regra.")
    entrada = cfop[0] in "123"
    interna = cfop[0] in "15"
    conferir = []
    if uf_part and cfop[0] in "1256" and interna != (uf_part == uf_emp):
        interna = uf_part == uf_emp                       # o CFOP está com a UF trocada: vale a UF do participante
        conferir.append(f"CFOP {cfop} não combina com o participante de {uf_part}: a sugestão usa a operação "
                        f"{'interna' if interna else 'interestadual'}.")
    uso = entrada and cfop[1:] in USO_CONSUMO_ATIVO
    if entrada:
        contribuinte = not uso                            # o destinatário é a própria empresa
    valor = round(float(item.get("vl_item") or 0) - float(item.get("vl_desc") or 0), 2)
    mono = icms_monofasico(ncm, data_iso)
    st = None if mono else base.na_st(uf_emp, ncm, data_iso, desc)

    # CFOP pela regra: mercadoria com ST compra em x403 e vende em 5.405; sem ST, x102 e 5.102
    cfop_novo = cfop
    if st and interna and cfop[1:] == "102":
        cfop_novo = cfop[0] + ("403" if entrada else "405")
    elif not st and not mono and interna and cfop[1:] in ("403", "405"):
        cfop_novo = cfop[0] + "102"

    def fim(cst2, aliq, bc, motivo):
        novo = origem + cst2
        if cst[-2:] == "40" and cst2 != "40":
            conferir.append(f"O item está como isento, mas o NCM {ncm} não é de hortifrutícola em estado natural: "
                            "confira o NCM do cadastro antes de tributar.")
        if cfop_novo != cfop:
            motivo += f" CFOP {cfop_novo} ({'mercadoria com ST' if st else 'mercadoria sem ST'})."
        bc = round(bc, 2)
        bc_item = item.get("bc")
        base_ok = bc_item is None or abs(float(bc_item or 0) - bc) <= max(0.05, 0.03 * max(bc, valor))
        ok = (cst[-2:] == cst2 and abs(float(item.get("aliq") or 0) - aliq) < 0.005 and cfop_novo == cfop and base_ok)
        return dict(cst=novo, cfop=cfop_novo, aliq=round(aliq, 2), bc=bc, icms=round(bc * aliq / 100, 2),
                    motivo=motivo, conferir=" ".join(conferir), ok=ok)

    if cfop[0] == "7":
        return fim("41", 0.0, 0.0, "Exportação: não incidência (CST 41).")
    if mono and interna:
        return fim("61", 0.0, 0.0, f"Combustível com ICMS monofásico, já cobrado no produtor ou importador (CST 61; {FUND_MONO_SC}).")
    if st and (interna or entrada):
        if entrada and cst[-2:] in ("10", "30", "70"):
            return fim(cst[-2:], float(item.get("aliq") or 0), float(item.get("bc") or 0),
                       f"Produto com ST em SC ({st.get('segmento', '')}): na entrada vale o CST da nota do fornecedor "
                       f"({cst[-2:]}, com o ICMS-ST retido por ele).")
        if interna:
            return fim("60", 0.0, 0.0, f"Produto com ST em SC ({st.get('segmento', '')}, CEST {st.get('cest', '')}): "
                                         "ICMS já retido, sem destaque próprio (CST 60). " + st.get("fundamento", ""))
    horti = hortifruti(ncm, desc)
    if horti:
        oq = "ovos" if ncm.startswith("0407") else "maçã/pera" if ncm.startswith("0808") else "hortifrutícola/fruta fresca"
        disp = "II" if oq == "ovos" else "LXXVI" if oq == "maçã/pera" else "I"
        conferir.append("Vale para o produto em estado natural (pode estar lavado, cortado, embalado ou resfriado); "
                        "não vale se for para industrialização.")
        if horti["ncm_certo"]:
            conferir.append(f"O NCM {ncm} do cadastro é de outro produto; o do produto fresco é {horti['ncm_certo']}.")
        cb = {"I": "SC810027", "II": "SC810028", "LXXVI": "SC810091"}[disp]
        return fim("40", 0.0, 0.0, f"Isento: {oq} (RICMS/SC-01, Anexo 2, art. 2º, {disp}; cBenef {cb}).")
    for b in beneficios(ncm, data_iso)[:2]:
        conferir.append(f"Possível benefício: {b['tipo'].lower()} ({b['dispositivo']}, cBenef {b['cbenef']})"
                        + (f", com condição: {', '.join(b['condicoes'])}" if b["condicoes"] else "") + ".")
    if st and not interna and not entrada:
        conferir.append(f"Produto com ST em SC ({st.get('segmento', '')}): na venda para outro estado, a ST depende "
                        "de acordo com a UF de destino (se houver, CST 10 com o ICMS-ST retido).")
    quem = "compra de fornecedor de SC" if entrada else "venda"
    if uso:
        conferir.append("Entrada para uso, consumo ou ativo: o fornecedor de SC cobra 17% (art. 26, § 5º, II); "
                        "uso e consumo não dá crédito; ativo, pelo CIAP.")
    if interna:
        isen = isento_consumidor(base, ncm, desc, data_iso, uf_emp)
        # sem saber se o destinatário é consumidor final, o item que já saiu isento fica como está
        if isen and isen["certo"] and not entrada and (contribuinte is False or contribuinte is None and cst[-2:] == "40"):
            if contribuinte is None:
                conferir.append("A isenção só vale na venda a consumidor final.")
            return fim("40", 0.0, 0.0, f"Isento na venda a consumidor final: {isen['item']} ({isen['fundamento']}, até 31/12/2026).")
        if isen and entrada and isen["certo"] and not uso:
            conferir.append(f"A venda deste produto a consumidor final é isenta ({isen['fundamento']}): o RICMS/SC, art. 35, II, "
                            "veda o crédito da compra para essa revenda.")
        elif isen and not entrada and contribuinte is not True:
            conferir.append(f"Na venda a consumidor final, é isento só o que a lei cita ({isen['item']}, sem adição de outros "
                            f"produtos; {isen['fundamento']}): confira qual é o produto.")
        cesta = cesta_sc(base, ncm, desc, uf_emp)
        if cesta:
            if (data_iso or "") > "2031-12-31":
                conferir.append("Redução da cesta básica prevista até 31/12/2031 (Lei SC 20.138/2026): confira a prorrogação.")
            al, _ = _aliq_interna(base, uf_emp, ncm, desc)
            if contribuinte and (data_iso or "9999") >= "2020-03-01":
                al = 12.0                                  # base reduzida sobre a alíquota de 12% (mesma carga de 7%)
            if entrada:
                conferir.append("Na entrada, a nota do fornecedor manda: se ele destacou sem a redução, o "
                                "crédito segue o destacado e este é só um aviso.")
            return fim("20", al, valor * float(cesta["carga"]) / al,
                       f"Cesta básica de SC ({cesta['item']}): base reduzida para carga de {cesta['carga']:g}% "
                       f"({cesta['fundamento']}; cBenef SC820030).")
        red = reducao(base, ncm, data_iso, uf_emp)
        if red:
            al = float((base.icms_modal.get(uf_emp) or {}).get("aliquota", 17.0))
            conferir.append("A redução também pode ser feita aplicando direto a carga sobre a base cheia, com a observação "
                            "do dispositivo na nota.")
            return fim("20", al, valor * float(red["carga"]) / al,
                       f"Base reduzida para carga de {float(red['carga']):g}% ({red['fundamento']}; cBenef {red['cbenef']}).")
        al, fund = _aliq_interna(base, uf_emp, ncm, desc)
        modal = float((base.icms_modal.get(uf_emp) or {}).get("aliquota", 17.0))
        if al == modal and contribuinte and (data_iso or "9999") >= "2020-03-01" and not ncm.startswith(FORA_12_CONTRIB) \
                and (not ncm.startswith("2207")
                     or alcool_de_limpeza(base, ncm, desc)):
            if not entrada:
                conferir.append("Fica 17% se o destinatário comprou para uso, consumo ou ativo, ou se o produto está no "
                                "§ 5º do art. 26 (têxteis, telhas, energia, combustíveis).")
            return fim("00", 12.0, valor, f"Tributado: 12% na {quem} para contribuinte de SC (Lei 10.297/1996, art. 19, "
                                         "III, n; RICMS/SC-01, art. 26, III, n, desde 01/03/2020).")
        if al == modal and contribuinte is None:
            conferir.append("Destinatário contribuinte de SC (com IE) que compra para revenda ou industrialização: 12%.")
        motivo = "venda a consumidor final ou não contribuinte" if contribuinte is False and al == modal else fund
        return fim("00", al, valor, f"Tributado: alíquota interna de {al:g}% ({motivo}).")
    if origem in ORIGEM_4:
        al, why = 4.0, "produto importado (Resolução do Senado 13/2012)"
    elif entrada:
        al, why = 12.0, f"de {uf_part or 'outra UF'} para SC (Sul e Sudeste recebem a 12% de qualquer estado)"
    elif (uf_part or "") in UF_12:
        al, why = 12.0, f"de SC para {uf_part}"
    elif uf_part:
        al, why = 7.0, f"de SC para {uf_part}"
    else:
        al, why = 12.0, "UF do destinatário não identificada"
        conferir.append("Confira a UF do destinatário: para Norte, Nordeste, Centro-Oeste e ES a alíquota é 7%.")
    return fim("00", al, valor, f"Tributado: alíquota interestadual de {al:g}%, {why}.")


def classificar(ncm: str, descricao: str, cfop: str, data_iso: str | None, uf_emp: str = "SC", base=None,
                consumidor: bool = False) -> str:
    """Tratamento do produto pela regra de SC: 'st', 'isento', 'cesta' ou 'normal' ('' sem NCM ou fora de SC).
    consumidor=True: venda a consumidor final (NFC-e ou destinatário sem IE)."""
    base = base or _base()
    ncm = "".join(ch for ch in str(ncm or "") if ch.isdigit())
    if (uf_emp or "").upper() != "SC" or not ncm:
        return ""
    interna = str(cfop or "")[:1] in ("1", "5")
    if interna and base.na_st(uf_emp, ncm, data_iso, descricao):
        return "st"
    if hortifruti(ncm, descricao):
        return "isento"
    if consumidor and str(cfop)[:1] == "5" and (isento_consumidor(base, ncm, descricao, data_iso, uf_emp) or {}).get("certo"):
        return "isento"
    if interna and cesta_sc(base, ncm, descricao, uf_emp):
        return "cesta"
    if interna and reducao(base, ncm, data_iso, uf_emp):
        return "reducao"
    if beneficios(ncm, data_iso):
        return "beneficio"
    return "normal"
