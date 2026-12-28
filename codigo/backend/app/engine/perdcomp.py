"""Provas para o PER/DCOMP (pagamento indevido ou a maior de PIS/COFINS): uma ficha por DARF.

O que a Receita pede (roteiro "PER/DCOMP Web: Pagamento Indevido ou a Maior - Pessoa Jurídica", v. 31/05/2025):
  - um pedido por DARF, com PIS e COFINS separados;
  - o valor ORIGINAL do crédito, sem Selic (a Receita corrige);
  - prazo de 5 anos contado da data de arrecadação do DARF (CTN, art. 168, I; SC Cosit 125/2021);
  - a declaração que confessou o débito retificada antes; sem isso o DARF aparece todo usado.
O valor vem do líquido da análise (engine/liquido.py): já sem o crédito tomado errado nas compras.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from pathlib import Path

from .. import config, db
from .comum import ZERO, D, data_pagamento, r2
from .liquido import TESES_DESCONTO

CODIGO_RECEITA = {("PIS", True): "6912", ("COFINS", True): "5856", ("PIS", False): "8109", ("COFINS", False): "2172"}
INICIO_MIT = "2025-01"      # DCTF extinta: PIS/COFINS declarados na DCTFWeb, pelo MIT (IN RFB 2.237/2024)
AVISO_PRAZO_DIAS = 180
CAMPOS = ("data_pagto", "principal", "multa", "juros", "num_darf", "efd_retificada", "dctf_retificada", "num_perdcomp")
# itens que formam o valor do pedido e itens que o reduzem
FILTRO_PAGO_A_MAIS = ("tributo IN ('PIS','COFINS') AND natureza <> 'RISCO' AND confianca='ALTA' AND prescrito=0 "
                      "AND excluido=0")
FILTRO_CREDITO_ERRADO = ("tributo IN ('PIS','COFINS') AND natureza='RISCO' AND confianca='ALTA' AND prescrito=0 "
                         f"AND excluido=0 AND tese IN ({','.join(repr(t) for t in TESES_DESCONTO)})")


def mais_5_anos(d: date) -> date:
    try:
        return d.replace(year=d.year + config.PRAZO_ANOS)
    except ValueError:  # 29/02
        return d.replace(year=d.year + config.PRAZO_ANOS, day=28)


def declaracao(periodo: str) -> str:
    return "DCTFWeb (pelo MIT)" if periodo >= INICIO_MIT else "DCTF"


def _valor_pedido(c: dict, darf: dict) -> tuple[Decimal, Decimal]:
    """(principal indevido, multa e juros proporcionais). Com o DARF informado, só é indevido o que passou do valor
    certo do mês: quem pagou menos do que declarou não recebe a diferença que nunca pagou."""
    rest = D(c["restituivel"])
    principal = D(darf.get("principal"))
    if principal <= 0:
        return r2(rest), ZERO
    certo = D(c["recolhido"]) - rest if c["recolhido"] is not None else ZERO
    indevido = max(ZERO, min(rest, principal - max(certo, ZERO)))
    acrescimos = (D(darf.get("multa")) + D(darf.get("juros"))) * indevido / principal
    return r2(indevido), r2(acrescimos)


def fichas(con, analise_id: int, hoje: date | None = None) -> dict:
    hoje = hoje or date.today()
    a = con.execute("SELECT empresa_id, resumo_json FROM analises WHERE id=?", (analise_id,)).fetchone()
    eid = a["empresa_id"]
    competencias = json.loads(a["resumo_json"] or "{}")["liquido"]["por_competencia"]
    darfs = {(r["periodo"], r["tributo"]): r for r in db.rows(
        con, "SELECT * FROM perdcomp_darf WHERE empresa_id=?", (eid,))}
    efds = {(r["periodo_ini"] or "")[:7]: r for r in db.rows(
        con, "SELECT * FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_CONTRIB'", (eid,))}
    regime_atual = con.execute("SELECT regime FROM empresas WHERE id=?", (eid,)).fetchone()["regime"]

    out, a_pagar = [], []
    for c in competencias:
        per, trib = c["periodo"], c["tributo"]
        if not per:
            continue
        if D(c["a_pagar"]) > 0:
            a_pagar.append({"periodo": per, "tributo": trib, "valor": c["a_pagar"]})
        if D(c["restituivel"]) <= 0:
            continue
        darf, efd = darfs.get((per, trib), {}), efds.get(per)
        regime = (efd or {}).get("regime") or regime_atual or ""
        principal, acrescimos = _valor_pedido(c, darf)
        informado = bool(darf.get("data_pagto"))
        pago_em = date.fromisoformat(darf["data_pagto"]) if informado else data_pagamento(per)
        limite = mais_5_anos(pago_em)
        dias = (limite - hoje).days
        enviado = bool(darf.get("num_perdcomp"))

        falta = []
        if not enviado:
            if dias < 0:
                falta.append("Prazo de 5 anos vencido" + ("" if informado else " (pela data estimada: confira o DARF)"))
            if not efd:
                falta.append("Importar a EFD-Contribuições transmitida")
            elif not efd["assinado"]:
                falta.append("Trocar pela EFD-Contribuições transmitida (a importada não tem assinatura)")
            if c["recolhido"] is None:
                falta.append("Conferir o valor devido no mês (M200/M600 não importado)")
            if not informado or not D(darf.get("principal")):
                falta.append("Informar a data e o valor do DARF")
            elif principal <= 0:
                falta.append("O DARF informado não passa do valor devido no mês: não há o que pedir")
            if not darf.get("efd_retificada"):
                falta.append("Retificar a EFD-Contribuições")
            if not darf.get("dctf_retificada"):
                falta.append(f"Retificar a {declaracao(per)}")
        out.append({
            "periodo": per, "tributo": trib,
            "codigo_receita": ("" if regime in ("MISTO", "SIMPLES_NACIONAL", "") else
                               CODIGO_RECEITA[(trib, regime == "LUCRO_REAL")]),
            "recolhido": c["recolhido"], "bruto": c["bruto"], "desconto": c["desconto"],
            "saldo_credor": c["saldo_credor"], "restituivel": c["restituivel"],
            "principal_indevido": principal, "acrescimos": acrescimos, "valor_pedido": r2(principal + acrescimos),
            "valor_certo": None if c["recolhido"] is None else r2(D(c["recolhido"]) - D(c["restituivel"])),
            "pago_em": pago_em.isoformat(), "pago_em_estimado": not informado,
            "prazo_final": limite.isoformat(), "dias_prazo": dias, "prazo_perto": 0 <= dias <= AVISO_PRAZO_DIAS,
            "declaracao": declaracao(per), "efd": (efd or {}).get("nome"), "efd_assinada": bool((efd or {}).get("assinado")),
            "darf": {k: darf.get(k) for k in CAMPOS}, "falta": falta,
            "situacao": "ENVIADO" if enviado else ("PRONTO" if not falta else "FALTA"),
        })
    return {"empresa_id": eid, "fichas": out, "a_pagar": a_pagar,
            "total_pedido": r2(sum((f["valor_pedido"] for f in out), ZERO)),
            "prontos": sum(f["situacao"] == "PRONTO" for f in out),
            "enviados": sum(f["situacao"] == "ENVIADO" for f in out)}


def salvar_darf(con, empresa_id: int, periodo: str, tributo: str, dados: dict) -> None:
    if tributo not in ("PIS", "COFINS") or len(periodo) != 7:
        raise ValueError("Competência ou tributo inválido.")
    if dados.get("data_pagto"):
        try:
            pago = date.fromisoformat(dados["data_pagto"])
        except ValueError as e:
            raise ValueError("Data do pagamento inválida.") from e
        if pago.isoformat()[:7] < periodo or pago > date.today():
            raise ValueError("A data do pagamento tem de ser depois do início do mês da apuração e não pode ser futura.")
    for k in ("principal", "multa", "juros"):
        if D(dados.get(k)) < 0:
            raise ValueError("O valor do DARF não pode ser negativo.")
    vals = [dados.get(k) if k in ("principal", "multa", "juros") else
            (int(bool(dados.get(k))) if k.endswith("retificada") else (str(dados.get(k) or "").strip() or None))
            for k in CAMPOS]
    con.execute(f"INSERT OR REPLACE INTO perdcomp_darf (empresa_id, periodo, tributo, {', '.join(CAMPOS)}) "
                f"VALUES (?,?,?,{','.join('?' * len(CAMPOS))})", (empresa_id, periodo, tributo, *vals))


def arquivo_efd(arq: dict) -> Path | None:
    p = Path(arq["caminho"] or "")
    return p if arq["caminho"] and p.is_file() else None
