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
SQL_DEVIDO = "SELECT periodo, tributo, valor_recolher v FROM apuracoes WHERE empresa_id=? AND tributo IN ('PIS','COFINS')"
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
    certo do mês: quem pagou menos do que declarou não recebe a diferença que nunca pagou. E quem pagou mais do que a
    EFD mostra recebe também o que tinha ficado como saldo credor só por causa do limite da EFD."""
    rest = D(c["restituivel"])
    principal = D(darf.get("principal"))
    if principal <= 0:
        return r2(rest), ZERO
    recolhido = D(c["recolhido"])
    certo = recolhido - rest if c["recolhido"] is not None else ZERO
    if c["recolhido"] is not None:
        rest += min(D(c["saldo_credor"]), max(ZERO, principal - recolhido))
    indevido = max(ZERO, min(rest, principal - max(certo, ZERO)))
    acrescimos = (D(darf.get("multa")) + D(darf.get("juros"))) * indevido / principal
    return r2(indevido), r2(acrescimos)


def vendas_fora_da_efd(con, empresa_id: int) -> list[dict]:
    """Vendas autorizadas (XML ou planilha da SEFAZ) que não estão na EFD-Contribuições de um mês já importado.
    Quem retifica o mês tem de incluí-las, e o PIS/COFINS delas reduz ou passa do que há a recuperar. NF-e sem
    PIS/COFINS destacado fica de fora: em geral é nota sobre cupom (5.929), transferência ou remessa."""
    return db.rows(con, """
        WITH efd AS (SELECT n.chave FROM notas_fiscais n JOIN arquivos_sped a ON a.id = n.arquivo_id
                     WHERE n.empresa_id = :e AND a.tipo = 'EFD_CONTRIB' AND n.chave IS NOT NULL),
             fora AS (SELECT n.periodo, n.modelo, n.vl_doc,
                             (SELECT COALESCE(SUM(COALESCE(i.vl_pis, 0) + COALESCE(i.vl_cofins, 0)), 0)
                              FROM itens_nota i WHERE i.nota_id = n.id) AS imposto
                      FROM notas_fiscais n JOIN arquivos_sped a ON a.id = n.arquivo_id
                      WHERE n.empresa_id = :e AND a.tipo = 'XML_NFE' AND n.ind_oper = '1' AND n.ind_emit = '0'
                        AND COALESCE(n.cancelada, 0) = 0 AND n.chave NOT IN (SELECT chave FROM efd)
                        AND n.periodo IN (SELECT substr(periodo_ini, 1, 7) FROM arquivos_sped
                                          WHERE empresa_id = :e AND tipo = 'EFD_CONTRIB'))
        SELECT periodo, COUNT(*) AS notas, ROUND(SUM(vl_doc), 2) AS valor, ROUND(SUM(imposto), 2) AS imposto
        FROM fora WHERE modelo = '65' OR imposto > 0 GROUP BY periodo ORDER BY periodo""", {"e": empresa_id})


def pago_x_efd(con, empresa_id: int, darfs: dict) -> tuple[list[dict], list[dict]]:
    """(meses com DARF maior que o devido na EFD-Contribuições, meses com valor que pode estar em aberto).
    Mês sem nenhum DARF só conta depois de lida a lista do e-CAC daquele tributo: antes disso, só falta preencher."""
    devido = {(r["periodo"], r["tributo"]): D(r["v"]) for r in db.rows(con, SQL_DEVIDO, (empresa_id,))}
    com_lista = {t for (_, t), d in darfs.items() if d["codigo"]}
    a_mais, em_aberto = [], []
    for (p, t), v in sorted(devido.items()):
        pago = D(darfs.get((p, t), {}).get("principal"))
        linha = {"periodo": p, "tributo": t, "pago": r2(pago), "efd": r2(v), "diferenca": r2(pago - v)}
        if pago > v:
            a_mais.append(linha)
        elif pago < v and (pago > 0 or t in com_lista):
            em_aberto.append(linha)
    return a_mais, em_aberto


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

    fora = vendas_fora_da_efd(con, eid)
    pago_a_mais, em_aberto = pago_x_efd(con, eid, darfs)
    fora_no_mes = {x["periodo"]: x for x in fora}
    out, a_pagar = [], []
    for c in competencias:
        per, trib = c["periodo"], c["tributo"]
        if not per:
            continue
        if D(c["a_pagar"]) > 0:
            a_pagar.append({"periodo": per, "tributo": trib, "valor": c["a_pagar"]})
        darf, efd = darfs.get((per, trib), {}), efds.get(per)
        regime = (efd or {}).get("regime") or regime_atual or ""
        principal, acrescimos = _valor_pedido(c, darf)
        if D(c["restituivel"]) <= 0 and principal <= 0:
            continue
        do_saldo = max(ZERO, principal - D(c["restituivel"]))   # só com DARF maior que o devido na EFD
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
            if per in fora_no_mes:
                n = fora_no_mes[per]["notas"]
                falta.append(f"Incluir na EFD retificadora {'a venda que ficou' if n == 1 else f'as {n} vendas que ficaram'}"
                             " de fora e refazer a conta")
            if not informado or not D(darf.get("principal")):
                falta.append("Informar a data e o valor do DARF")
            elif principal <= 0:
                falta.append("O DARF informado não passa do valor devido no mês: não há o que pedir")
            if (darf.get("qtd_darfs") or 1) > 1:
                falta.append(f"O mês foi pago em {darf['qtd_darfs']} DARFs: divida o valor, com um pedido para cada")
            if not darf.get("efd_retificada"):
                falta.append("Retificar a EFD-Contribuições")
            if not darf.get("dctf_retificada"):
                falta.append(f"Retificar a {declaracao(per)}")
        out.append({
            "periodo": per, "tributo": trib,
            "codigo_receita": darf.get("codigo") or ("" if regime in ("MISTO", "SIMPLES_NACIONAL", "") else
                               CODIGO_RECEITA[(trib, regime == "LUCRO_REAL")]),
            "recolhido": c["recolhido"], "bruto": c["bruto"], "desconto": c["desconto"],
            "saldo_credor": r2(D(c["saldo_credor"]) - do_saldo), "restituivel": c["restituivel"],
            "principal_indevido": principal, "acrescimos": acrescimos, "valor_pedido": r2(principal + acrescimos),
            "valor_certo": (None if c["recolhido"] is None else r2(D(darf["principal"]) - principal) if do_saldo > 0 else
                            r2(D(c["recolhido"]) - D(c["restituivel"]))),
            "qtd_darfs": darf.get("qtd_darfs") or 1,
            "pago_em": pago_em.isoformat(), "pago_em_estimado": not informado,
            "prazo_final": limite.isoformat(), "dias_prazo": dias, "prazo_perto": 0 <= dias <= AVISO_PRAZO_DIAS,
            "declaracao": declaracao(per), "efd": (efd or {}).get("nome"), "efd_assinada": bool((efd or {}).get("assinado")),
            "darf": {k: darf.get(k) for k in CAMPOS}, "falta": falta,
            "situacao": "ENVIADO" if enviado else ("PRONTO" if not falta else "FALTA"),
        })
    return {"empresa_id": eid, "fichas": out, "a_pagar": a_pagar, "vendas_fora": fora,
            "pago_diferente": pago_a_mais, "em_aberto": em_aberto,
            "total_pedido": r2(sum((f["valor_pedido"] for f in out), ZERO)),
            "prontos": sum(f["situacao"] == "PRONTO" for f in out),
            "enviados": sum(f["situacao"] == "ENVIADO" for f in out)}


def gravar_lista(con, empresa_id: int, periodo: str, tributo: str, d: dict) -> None:
    """DARF vindo da lista do e-CAC: troca os dados do pagamento e mantém o andamento do pedido."""
    cols = ("data_pagto", "principal", "multa", "juros", "num_darf", "codigo", "qtd_darfs")
    con.execute(f"INSERT INTO perdcomp_darf (empresa_id, periodo, tributo, {', '.join(cols)}) VALUES (?,?,?,{','.join('?' * len(cols))}) "
                f"ON CONFLICT (empresa_id, periodo, tributo) DO UPDATE SET {', '.join(f'{c}=excluded.{c}' for c in cols)}",
                (empresa_id, periodo, tributo, *(d[c] for c in cols)))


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
    con.execute(f"INSERT INTO perdcomp_darf (empresa_id, periodo, tributo, {', '.join(CAMPOS)}) "
                f"VALUES (?,?,?,{','.join('?' * len(CAMPOS))}) ON CONFLICT (empresa_id, periodo, tributo) "
                f"DO UPDATE SET {', '.join(f'{c}=excluded.{c}' for c in CAMPOS)}", (empresa_id, periodo, tributo, *vals))


def arquivo_efd(arq: dict) -> Path | None:
    p = Path(arq["caminho"] or "")
    return p if arq["caminho"] and p.is_file() else None
