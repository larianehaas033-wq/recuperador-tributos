"""Valor líquido a recuperar: o que foi encontrado menos o crédito de PIS/COFINS tomado errado nas compras.

Quem pede a restituição retifica a EFD-Contribuições do mês, e a retificação corrige os dois lados: sai o débito
indevido da venda e sai também o crédito indevido da compra. Por isso o desconto é feito dentro de cada competência e
tributo, com a mesma Selic. O que passar do valor a recuperar daquele mês vira valor a pagar e reduz o total.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from decimal import Decimal

from .comum import ZERO, Credito, data_pagamento, fator_selic, prescrito_restituicao, r2

# créditos que a empresa tomou nas compras sem ter direito
TESES_DESCONTO = ("RISCO_CRED_MONOFASICO", "RISCO_CRED_ALIQ_ZERO", "RISCO_CRED_ICMS_BASE")


def _ratear(total: Decimal, pesos: dict[str, Decimal]) -> dict[str, Decimal]:
    """Divide o total pelos pesos; o resto dos centavos fica no último, para a soma fechar."""
    soma, falta, out = sum(pesos.values(), ZERO), total, {}
    chaves = list(pesos)
    for k in chaves[:-1]:
        out[k] = r2(total * pesos[k] / soma)
        falta -= out[k]
    out[chaves[-1]] = r2(falta)
    return out


def apurar_liquido(creditos: list[Credito], apuracoes: dict, selic: dict, hoje: date, base) -> dict:
    """Chamar depois de _aplicar_limites. Só entra o que está comprovado (confiança ALTA), dos dois lados."""
    grupos = defaultdict(lambda: {"restituivel": ZERO, "corrigido": ZERO, "saldo": ZERO,
                                  "descontos": defaultdict(lambda: ZERO)})
    a_conferir = outros = ZERO
    for c in creditos:
        if c.prescrito or c.excluido:
            continue
        if c.natureza != "RISCO":
            if c.confianca == "ALTA":
                g = grupos[(c.tributo, c.periodo)]
                g["restituivel"] += c.valor_restituivel
                g["corrigido"] += c.valor_corrigido
                g["saldo"] += c.valor_saldo_credor
        elif c.tese in TESES_DESCONTO:
            if prescrito_restituicao(c.periodo, hoje):
                continue  # mês fora dos 5 anos: não dá para recuperar nem para o fisco cobrar
            if c.confianca == "ALTA":
                grupos[(c.tributo, c.periodo)]["descontos"][c.tese] += c.valor_recuperar
            else:
                a_conferir += c.valor_recuperar
        elif c.confianca == "ALTA":
            outros += c.valor_recuperar

    trib = {t: {"bruto": ZERO, "desconto": ZERO, "liquido": ZERO} for t in ("PIS", "COFINS", "ICMS")}
    por_tese = defaultdict(lambda: {"original": ZERO, "corrigido": ZERO})
    restituivel = saldo = a_pagar = ZERO
    meses_a_pagar = set()
    competencias = []
    for (t, per), g in grupos.items():
        rest, corr, sal = g["restituivel"], g["corrigido"], g["saldo"]
        bruto = corr + sal
        bruto_original = rest + sal
        desc = sum(g["descontos"].values(), ZERO)
        pagar = do_saldo = do_rest = ZERO
        if desc > 0:
            f = fator_selic(data_pagamento(per), hoje, selic)
            fator = 1 + (f or ZERO) / 100
            if (per, t) in apuracoes:
                # até o valor recolhido no mês o crédito é dinheiro: o desconto consome primeiro o que passava disso
                do_saldo = min(desc, sal)
                do_rest = min(desc - do_saldo, rest)
            else:  # sem o valor recolhido, desconta primeiro do que leva Selic (menor resultado)
                do_rest = min(desc, rest)
                do_saldo = min(desc - do_rest, sal)
            sal -= do_saldo
            if do_rest > 0:
                corr = min(corr, r2((rest - do_rest) * fator))
            pagar = r2((desc - do_saldo - do_rest) * fator)
            if pagar > 0:
                meses_a_pagar.add(per)
        liquido = corr + sal - pagar
        if t in ("PIS", "COFINS"):
            recolhido = apuracoes.get((per, t))
            competencias.append({
                "periodo": per, "tributo": t, "recolhido": None if recolhido is None else r2(recolhido),
                "bruto": r2(bruto_original), "desconto": r2(desc), "liquido": r2(bruto_original - desc),
                "restituivel": r2(rest - do_rest), "saldo_credor": r2(sal),
                "a_pagar": r2(desc - do_saldo - do_rest), "restituivel_corrigido": r2(corr)})
        x = trib.setdefault(t, {"bruto": ZERO, "desconto": ZERO, "liquido": ZERO})
        x["bruto"] += bruto
        x["desconto"] += bruto - liquido
        x["liquido"] += liquido
        restituivel += corr
        saldo += sal
        a_pagar += pagar
        if desc > 0:
            for k, v in _ratear(bruto - liquido, g["descontos"]).items():
                por_tese[k]["original"] += g["descontos"][k]
                por_tese[k]["corrigido"] += v

    return {
        "bruto": r2(sum((x["bruto"] for x in trib.values()), ZERO)),
        "desconto": r2(sum((x["desconto"] for x in trib.values()), ZERO)),
        "liquido": r2(sum((x["liquido"] for x in trib.values()), ZERO)),
        "por_tributo": {t: {k: r2(v) for k, v in x.items()} for t, x in trib.items()},
        "descontos": [{"tese": k, "nome": base.teses.get(k, {}).get("nome", k),
                       **{kk: r2(vv) for kk, vv in por_tese[k].items()}} for k in TESES_DESCONTO if k in por_tese],
        "restituivel": r2(restituivel),
        "saldo_credor": r2(saldo),
        "a_pagar": r2(a_pagar),
        "meses_a_pagar": sorted(meses_a_pagar),
        # valores ORIGINAIS (sem Selic) por competência e tributo; "restituivel" é o que cabe no pedido de cada DARF
        "por_competencia": sorted(competencias, key=lambda x: (x["periodo"] or "", x["tributo"])),
        "a_conferir": r2(a_conferir),
        "outros_riscos": r2(outros),
    }
