"""Executa uma análise completa para uma empresa e grava os créditos identificados."""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import replace
from datetime import date, datetime
from decimal import Decimal

import polars as pl

from .. import db
from ..rules.loader import carregar
from .comum import (INICIO_CBS, NUM_COLS, ZERO, Credito, D, operacao, data_corte, data_pagamento, fator_selic, prescrito_credito,
                    prescrito_restituicao, r2, to_frame)
from .icms import MotorIcms
from .lc224 import MotorLC224
from .liquido import apurar_liquido
from .periodo import aviso as aviso_periodo
from .periodo import conferir_periodo, periodo_importado
from .pis_cofins import MotorPisCofins

ITEM_SELECT_EXTRA = ["cst_ibscbs", "cclasstrib"]
ITEM_SELECT = ["origem", "periodo", "data", "chave", "num_doc", "ind_oper", "cnpj_part", "num_item", "cod_item",
               "descricao", "ncm", "cfop", "unidade", "qtd", "vl_item", "vl_desc", "cst_icms", "vl_bc_icms",
               "aliq_icms", "vl_icms", "vl_bc_icms_st", "vl_icms_st", "vl_ipi", "cst_pis", "vl_bc_pis", "aliq_pis",
               "vl_pis", "cst_cofins", "vl_bc_cofins", "aliq_cofins", "vl_cofins"]

CRED_COLS = ["analise_id", "modulo", "tese", "tributo", "periodo", "data", "chave", "num_doc", "num_item", "cod_item",
             "descricao", "ncm", "cfop", "cst_escriturado", "cst_correto", "base_original", "base_correta",
             "valor_pago", "valor_recuperar", "valor_restituivel", "valor_saldo_credor", "valor_corrigido",
             "natureza", "via", "fundamento", "confianca", "regra_codigo", "prescrito", "excluido", "observacao"]


def _itens(con, empresa_id: int, tipo_arquivo: str, extra: str = "", params=()) -> pl.DataFrame:
    # nota do mês anterior escriturada neste: o PIS/COFINS entrou na apuração (e no DARF) do mês do arquivo
    origem = {"periodo": "COALESCE(substr(a.periodo_ini, 1, 7), i.periodo)"} if tipo_arquivo == "EFD_CONTRIB" else {}
    cols = ", ".join(f"{origem.get(c, 'i.' + c)} AS {c}" for c in ITEM_SELECT + ITEM_SELECT_EXTRA)
    sql = (f"SELECT {cols}, n.modelo AS modelo FROM itens_nota i JOIN arquivos_sped a ON a.id = i.arquivo_id "
           f"LEFT JOIN notas_fiscais n ON n.id = i.nota_id "
           f"WHERE i.empresa_id = ? AND a.tipo = ? AND COALESCE(n.cancelada, 0) = 0 {extra}")
    rows = con.execute(sql, (empresa_id, tipo_arquivo, *params)).fetchall()
    df = to_frame(rows, ITEM_SELECT + ITEM_SELECT_EXTRA + ["modelo"])
    return df.with_row_index("rid")


def _notas(con, empresa_id: int, origem: str) -> pl.DataFrame:
    rows = con.execute(
        "SELECT chave, numero, data, periodo, ind_oper, ind_emit, cnpj_emit, cancelada, vl_doc, vl_icms, crt_emit, "
        "vl_cred_sn "
        "FROM notas_fiscais WHERE empresa_id=? AND origem=?", (empresa_id, origem)).fetchall()
    schema = {"chave": pl.Utf8, "numero": pl.Utf8, "data": pl.Utf8, "periodo": pl.Utf8, "ind_oper": pl.Utf8,
              "ind_emit": pl.Utf8, "cnpj_emit": pl.Utf8, "cancelada": pl.Int64, "vl_doc": pl.Float64,
              "vl_icms": pl.Float64, "crt_emit": pl.Utf8, "vl_cred_sn": pl.Float64}
    if not rows:
        return pl.DataFrame(schema=schema)
    return pl.DataFrame([tuple(r) for r in rows], schema=schema, orient="row").with_columns(
        pl.col("vl_doc").fill_null(0.0), pl.col("vl_icms").fill_null(0.0), pl.col("cancelada").fill_null(0),
        pl.col("vl_cred_sn").fill_null(0.0))


def _produtos(con, empresa_id: int) -> dict:
    """Cadastro 0200. Se a empresa foi importada por uma versão anterior (sem a tabela), relê os arquivos."""
    rows = con.execute("SELECT cod_item, descricao, ncm, tipo_item FROM produtos WHERE empresa_id=?",
                       (empresa_id,)).fetchall()
    if not rows:
        from pathlib import Path

        from ..importador import gravar_produtos
        from ..parsers.sped_common import campo, iter_registros, only_digits
        for a in con.execute("SELECT caminho FROM arquivos_sped WHERE empresa_id=? AND tipo LIKE 'EFD%'", (empresa_id,)):
            p = Path(a["caminho"] or "")
            if not p.is_file():
                continue
            prods = {}
            for f in iter_registros(p):
                reg = campo(f, 1)
                if reg == "0200":
                    prods[campo(f, 2)] = dict(descricao=campo(f, 3), unidade=campo(f, 6), tipo=campo(f, 7),
                                              ncm=only_digits(campo(f, 8)))
                elif reg and reg[0] in "ACDEFHKM19" and reg not in ("0000",):
                    break
            gravar_produtos(con, empresa_id, prods)
        rows = con.execute("SELECT cod_item, descricao, ncm, tipo_item FROM produtos WHERE empresa_id=?",
                           (empresa_id,)).fetchall()
    return {r["cod_item"]: dict(r) for r in rows}


def _aplicar_limites(creditos: list[Credito], apuracoes: dict, selic: dict, hoje: date, avisos: list) -> None:
    """Divide cada valor entre restituível (vira dinheiro/compensação, corrigido pela Selic) e saldo credor.

    PIS/COFINS: por competência, o que reduz a contribuição devida só vira restituição até o valor
    efetivamente recolhido (M200/M600 campo 13). Débito indevido é alocado antes dos créditos extemporâneos.
    ICMS: a restituição é tratada pelo valor apurado (cada UF tem rito próprio); créditos de entrada ficam
    como crédito a lançar.
    """
    grupos: dict[tuple, list[Credito]] = defaultdict(list)
    sem_apuracao = set()
    for c in creditos:
        if c.natureza == "RISCO":
            continue
        if c.prescrito or c.excluido:
            c.valor_restituivel = c.valor_saldo_credor = c.valor_corrigido = ZERO
            continue
        if c.tributo in ("PIS", "COFINS"):
            grupos[(c.tributo, c.periodo)].append(c)
        elif c.natureza == "RESTITUICAO":
            c.valor_restituivel = c.valor_recuperar
        else:
            c.valor_saldo_credor = c.valor_recuperar

    for (trib, per), lista in grupos.items():
        recolhido = apuracoes.get((per, trib))
        lista.sort(key=lambda c: 0 if c.natureza == "RESTITUICAO" else 1)
        if recolhido is None:
            sem_apuracao.add(per)
            for c in lista:
                if c.natureza == "RESTITUICAO":
                    c.valor_restituivel = c.valor_recuperar
                else:
                    c.valor_saldo_credor = c.valor_recuperar
                c.observacao = (c.observacao + " Limite do valor recolhido não verificado (sem M200/M600).").strip()
            continue
        disponivel = D(recolhido)
        for c in lista:
            parte = min(c.valor_recuperar, max(disponivel, ZERO))
            c.valor_restituivel = r2(parte)
            c.valor_saldo_credor = r2(c.valor_recuperar - parte)
            disponivel -= parte

    for c in creditos:
        if c.valor_restituivel > 0:
            pag = data_pagamento(c.periodo) if c.tributo in ("PIS", "COFINS") else data_pagamento(c.periodo)
            f = fator_selic(pag, hoje, selic)
            c.valor_corrigido = r2(c.valor_restituivel * (1 + f / 100)) if f is not None else c.valor_restituivel
        elif c.natureza != "RISCO":
            c.valor_corrigido = ZERO
    if sem_apuracao:
        avisos.append("Competências sem apuração (M200/M600) importada: " + ", ".join(sorted(sem_apuracao))
                      + ". O limite do valor recolhido não foi aplicado nelas.")


NOME_REGIME = {"LUCRO_REAL": "Lucro Real (não cumulativo)", "LUCRO_PRESUMIDO": "Lucro Presumido (cumulativo)",
               "MISTO": "Lucro Real com receitas cumulativas e não cumulativas", "SIMPLES_NACIONAL": "Simples Nacional"}


def _preencher_c190(con, empresa_id: int) -> None:
    """SPED Fiscal importado antes da 1.4.9 não guardou o resumo das notas (C190): relê do arquivo original."""
    from pathlib import Path

    from ..importador import gravar_analitico
    from ..parsers.efd import parse_efd
    pend = con.execute("""SELECT a.id, a.caminho FROM arquivos_sped a WHERE a.empresa_id=? AND a.tipo='EFD_ICMS_IPI'
                          AND NOT EXISTS (SELECT 1 FROM analitico_icms x WHERE x.arquivo_id=a.id)""",
                       (empresa_id,)).fetchall()
    for arq in pend:
        if not arq["caminho"] or not Path(arq["caminho"]).exists():
            continue
        try:
            r = parse_efd(Path(arq["caminho"]), "EFD_ICMS_IPI")
        except Exception:
            continue
        ids = [x["id"] for x in con.execute("SELECT id FROM notas_fiscais WHERE arquivo_id=? ORDER BY id", (arq["id"],))]
        if len(ids) != len(r.notas):
            continue  # o arquivo mudou desde a importação: não arrisca associar errado
        for nid, n in zip(ids, r.notas):
            gravar_analitico(con, empresa_id, arq["id"], nid, n)


def _preencher_regime_antigo(con, empresa_id: int) -> None:
    """Arquivos importados antes da 1.4.1 não guardaram o regime do mês: relê o registro 0110 do arquivo original,
    se ele ainda estiver no mesmo lugar."""
    from pathlib import Path

    from ..importador import REGIME
    try:
        pend = con.execute("SELECT id, caminho FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_CONTRIB' "
                           "AND regime IS NULL", (empresa_id,)).fetchall()
    except Exception:
        return
    for r in pend:
        try:
            with open(Path(r["caminho"]), encoding="latin-1", errors="ignore") as f:
                for i, linha in enumerate(f):
                    if linha.startswith("|0110|"):
                        reg = REGIME.get(linha.split("|")[2])
                        if reg:
                            con.execute("UPDATE arquivos_sped SET regime=? WHERE id=?", (reg, r["id"]))
                        break
                    if i > 200:
                        break
        except (OSError, TypeError):
            continue


def _pis_pelo_resumo(do_xml: pl.DataFrame, resumos: dict, cst_efd: dict | None = None) -> pl.DataFrame:
    """Venda só resumida na EFD-Contribuições (C175) com os produtos vindos do XML ou da planilha da SEFAZ: o PIS/COFINS
    pago é o do C175, e não o destacado na nota. Os dois podem divergir (produto com CST 06 na nota e 01 na EFD, ICMS
    já excluído da base só na EFD), e usar o da nota inventaria ou esconderia crédito.

    Itens tributados na EFD: o conjunto cuja soma bate com o valor tributado do C175 (pelo CST da nota; todos, se o
    resumo só tem CST tributado; ou pelo CST do mesmo produto na EFD do mês). Se nada bate, ficam os tributados na nota:
    provados quando cabem no valor tributado do C175 (pis_c175 = PARCIAL); senão, a conferir (DUVIDA)."""
    import json as _json
    trib = {"01", "02", "03"}
    cst_efd = cst_efd or {}
    notas = defaultdict(list)
    linhas_out = []
    for row in do_xml.iter_rows(named=True):
        row = dict(row, pis_c175="")
        linhas_out.append(row)
        if resumos.get(row["chave"]):
            notas[row["chave"]].append(row)

    def net(r):
        return (r.get("vl_item") or 0) - (r.get("vl_desc") or 0)

    for chave, itens in notas.items():
        grupos = _json.loads(resumos[chave])
        if not grupos:
            continue
        pagos = [g for g in grupos if g.get("cst_pis") in trib and (g.get("vl_pis") or 0) > 0]
        livres = [g["cst_pis"] for g in grupos if g.get("cst_pis") not in trib]
        opr = sum(g["vl_opr"] for g in pagos)
        pela_nota = [r for r in itens if (r.get("cst_pis") or "") in trib]
        situacao, tributados = "OK", []
        if pagos:
            pelo_cadastro = [r for r in itens if cst_efd.get((r["periodo"], r["cod_item"])) == {True}]
            opcoes = [pela_nota] + ([itens] if len(pagos) == len(grupos) else []) + [pelo_cadastro]
            tributados = next((o for o in opcoes if o and abs(sum(map(net, o)) - opr) <= 0.05), None)
            if tributados is None:
                tributados = pela_nota
                situacao = "PARCIAL" if sum(map(net, pela_nota)) <= opr + 0.05 else "DUVIDA"
        # a EFD tirou o ICMS da base? (na nota inteira a diferença entre operação e base é o ICMS dos itens)
        icms = sum(r.get("vl_icms") or 0 for r in itens)
        fora = sum(g["vl_opr"] - g["vl_bc_pis"] for g in grupos)
        icms_trib = sum(r.get("vl_icms") or 0 for r in tributados)
        fora_trib = sum(g["vl_opr"] - g["vl_bc_pis"] for g in pagos)
        sem_icms = icms > 0 and (abs(fora - icms) <= 0.05 or abs(fora_trib - icms_trib) <= 0.05)
        ids = {id(r) for r in tributados}
        for r in itens:
            if id(r) not in ids:
                cst = r["cst_pis"] if (r.get("cst_pis") or "") not in trib else (livres[0] if livres else r["cst_pis"])
                r.update(cst_pis=cst, vl_bc_pis=0.0, vl_pis=0.0, cst_cofins=cst, vl_bc_cofins=0.0, vl_cofins=0.0)
                continue
            g = pagos[0]
            bc = net(r) - (r.get("vl_icms") or 0) if sem_icms else net(r) * sum(x["vl_bc_pis"] for x in pagos) / opr
            bc = round(max(bc, 0), 2)
            ap, ac = g["aliq_pis"] or 0, g["aliq_cofins"] or 0
            r.update(cst_pis=g["cst_pis"], vl_bc_pis=bc, aliq_pis=ap, vl_pis=round(bc * ap / 100, 2),
                     cst_cofins=g.get("cst_cofins") or g["cst_pis"], vl_bc_cofins=bc, aliq_cofins=ac,
                     vl_cofins=round(bc * ac / 100, 2), pis_c175=situacao)
    return pl.DataFrame(linhas_out, schema_overrides={k: v for k, v in do_xml.schema.items()}, infer_schema_length=None)


def regimes_por_periodo(con, empresa_id: int, periodo: tuple[str, str] | None = None) -> tuple[dict, list[str]]:
    """Regime de cada competência. Fonte principal: registro 0110 da EFD-Contribuições do mês. Sem ela, o CRT das
    notas emitidas pela empresa (1, 2 ou 4 = Simples Nacional). Avisa mudança de regime e informação conflitante.
    Com o período da análise, os avisos falam só dos meses dele; o regime volta de todos os meses."""
    regimes, avisos = {}, []
    dentro = lambda p: not periodo or periodo[0] <= p <= periodo[1]  # noqa: E731
    _preencher_regime_antigo(con, empresa_id)
    # arquivos importados antes da versão 1.4.1 não guardaram o regime: vale o da empresa (lido do 0110 na época)
    for r in con.execute("SELECT substr(a.periodo_ini,1,7) p, coalesce(a.regime, e.regime) regime FROM arquivos_sped a "
                         "JOIN empresas e ON e.id = a.empresa_id WHERE a.empresa_id=? AND a.tipo='EFD_CONTRIB'",
                         (empresa_id,)):
        if r["regime"]:
            regimes[r["p"]] = r["regime"]
    crt = defaultdict(set)
    for r in con.execute("SELECT periodo, crt_emit FROM notas_fiscais WHERE empresa_id=? AND origem='XML' "
                         "AND ind_emit='0' AND crt_emit IS NOT NULL", (empresa_id,)):
        crt[r["periodo"]].add("SIMPLES_NACIONAL" if r["crt_emit"] in ("1", "2", "4") else "NORMAL")
    manual = con.execute("SELECT regime_manual FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    manual = manual["regime_manual"] if manual else None
    if manual:  # vale nos meses sem EFD-Contribuições (a escrituração da empresa prevalece)
        meses = {r["p"] for r in con.execute(
            "SELECT DISTINCT substr(periodo_ini,1,7) p FROM arquivos_sped WHERE empresa_id=? AND periodo_ini IS NOT NULL "
            "UNION SELECT DISTINCT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND periodo IS NOT NULL",
            (empresa_id, empresa_id))}
        divergente = sorted(p for p in meses if dentro(p) and p in regimes and regimes[p] != manual)
        for p in meses:
            regimes.setdefault(p, manual)
        avisos.append(f"Regime informado manualmente: {NOME_REGIME.get(manual, manual)} (vale nos meses sem "
                      "EFD-Contribuições).")
        # as próprias vendas no SPED Fiscal mostram se a empresa usa CSOSN (Simples) ou CST (regime normal)
        csts = [r["cst_icms"] or "" for r in con.execute(
            "SELECT a.cst_icms FROM analitico_icms a JOIN notas_fiscais n ON n.id=a.nota_id "
            "WHERE a.empresa_id=? AND n.ind_oper='1' AND n.ind_emit='0' LIMIT 2000", (empresa_id,))]
        if csts:
            # CSOSN vem com 4 dígitos (origem + CSOSN) ou 3 dígitos fora da tabela de CST ("500" é ambíguo: fica de fora)
            csosn = sum(1 for c in csts if (len(c) == 4 and c[1:] in ("101", "102", "103", "201", "202", "203", "300",
                                                                      "400", "500", "900"))
                        or c in ("101", "102", "103", "201", "202", "203", "300", "400", "900"))
            if manual == "SIMPLES_NACIONAL" and csosn < len(csts) / 2:
                avisos.append("ATENÇÃO: o regime informado é Simples Nacional, mas as vendas no SPED Fiscal usam CST do "
                              "regime normal (não CSOSN). Confira o regime da empresa.")
            elif manual != "SIMPLES_NACIONAL" and csosn > len(csts) / 2:
                avisos.append("ATENÇÃO: as vendas no SPED Fiscal usam CSOSN, típico do Simples Nacional, mas o regime "
                              "informado é outro. Confira o regime da empresa.")
        if divergente:
            avisos.append("ATENÇÃO: nas competências " + ", ".join(divergente) + " a EFD-Contribuições informa outro "
                          "regime; prevaleceu o da escrituração.")
    conflito = []
    for per, tipos in crt.items():
        if per in regimes:
            if dentro(per) and "SIMPLES_NACIONAL" in tipos and regimes[per] != "SIMPLES_NACIONAL":
                conflito.append(per)
        elif tipos == {"SIMPLES_NACIONAL"}:
            regimes[per] = "SIMPLES_NACIONAL"
    if not regimes:
        tipos = {r["tipo"]: r["n"] for r in con.execute(
            "SELECT tipo, count(*) n FROM arquivos_sped WHERE empresa_id=? GROUP BY tipo", (empresa_id,))}
        nomes = {"EFD_CONTRIB": "EFD-Contribuições", "EFD_ICMS_IPI": "EFD ICMS/IPI (SPED Fiscal)", "XML_NFE": "XMLs"}
        tem = ", ".join(f"{nomes.get(t, t)} ({n})" for t, n in tipos.items()) or "nenhum arquivo"
        avisos.append(f"REGIME NÃO IDENTIFICADO. Arquivos desta empresa: {tem}. O regime e as teses de PIS/COFINS "
                      "vêm da EFD-Contribuições (registro 0110); a EFD ICMS/IPI (SPED Fiscal) não informa o regime. "
                      "Importe a EFD-Contribuições do mesmo período para a análise de PIS/COFINS de entradas e saídas.")
        return regimes, avisos
    faixas, atual = [], None
    for per in sorted(p for p in regimes if dentro(p)):
        if atual and atual[0] == regimes[per]:
            atual[2] = per
        else:
            atual = [regimes[per], per, per]
            faixas.append(atual)
    texto = "; ".join(f"{NOME_REGIME.get(r, r)} de {a[5:]}/{a[:4]} a {b[5:]}/{b[:4]}" for r, a, b in faixas)
    if not faixas:
        return regimes, avisos
    avisos.append(("Regime identificado por competência: " if len(faixas) > 1 else "Regime identificado: ") + texto
                  + (". Cada competência foi analisada pelas regras do seu regime." if len(faixas) > 1 else "."))
    if any(r == "LUCRO_PRESUMIDO" for r, _, _ in faixas):
        avisos.append("Nas competências do regime cumulativo não há crédito de entradas (Lei 10.637/2002, art. 8º, e "
                      "Lei 10.833/2003, art. 10).")
    if conflito:
        avisos.append("ATENÇÃO: nas competências " + ", ".join(sorted(conflito)) + " a EFD-Contribuições indica "
                      "regime normal, mas as notas emitidas trazem CRT do Simples Nacional. Confirme o regime antes "
                      "de entregar o relatório.")
    return regimes, avisos


def _por_operacao(creditos: list[Credito], itens, base, sem_itens: list, entradas_icms=None) -> dict:
    """Painel separado de saídas e entradas auditadas: o que foi examinado e o que se achou em cada lado.
    Entradas: as da EFD ICMS/IPI (onde ficam todas as compras e o crédito de ICMS) somadas às da EFD-Contribuições
    que não estão nela (a mesma nota conta uma vez só)."""
    vendas = base.cfops("saida_revenda") | base.cfops("saida_producao")
    out = {}
    for op, filtro in (("SAIDA", (pl.col("ind_oper") == "1") & pl.col("cfop").is_in(list(vendas))),
                       ("ENTRADA", pl.col("ind_oper") == "0")):
        df = itens.filter(filtro) if itens.height else itens
        if op == "ENTRADA" and entradas_icms is not None and entradas_icms.height:
            ent = entradas_icms.filter(pl.col("ind_oper") == "0")
            ja = set(ent["chave"].drop_nulls().to_list())
            extra = df.filter(~pl.col("chave").is_in(list(ja))) if df.height else df
            cols = ["chave", "vl_item", "vl_desc"]
            df = pl.concat([ent.select(cols), extra.select(cols)], how="vertical_relaxed") if extra.height else ent.select(cols)
        notas = df["chave"].drop_nulls().n_unique() if df.height else 0
        valor = r2(sum((D(a) - D(b) for a, b in zip(df["vl_item"].to_list(), df["vl_desc"].to_list())), ZERO)
                   ) if df.height else ZERO
        meus = [c for c in creditos if operacao(c.cfop, c.tese) == op and not c.prescrito and not c.excluido]
        ok = [c for c in meus if c.natureza != "RISCO" and c.confianca == "ALTA"]
        out[op] = {
            "notas": notas, "itens": df.height, "valor_operacoes": valor,
            "achados": len(meus),
            "recuperar_corrigido": r2(sum((c.valor_corrigido + c.valor_saldo_credor for c in ok), ZERO)),
            "nao_comprovado": r2(sum((c.valor_corrigido + c.valor_saldo_credor for c in meus
                                      if c.natureza != "RISCO" and c.confianca != "ALTA"), ZERO)),
            "riscos": r2(sum((c.valor_recuperar for c in meus if c.natureza == "RISCO" and c.confianca == "ALTA"), ZERO)),
        }
    out["SAIDA"]["notas_sem_produtos"] = len(sem_itens)
    out["SAIDA"]["valor_sem_produtos"] = r2(sum((D(r["vl_doc"]) for r in sem_itens), ZERO))
    return out


def _json_num(o):
    """Decimal no JSON do resumo: o texto do número é o mesmo (centavos exatos)."""
    if isinstance(o, Decimal):
        return float(o)
    raise TypeError(type(o))


def _resumo(creditos: list[Credito], base) -> dict:
    validos = [c for c in creditos if not c.prescrito and not c.excluido]

    def soma(f, campo="valor_corrigido"):
        return r2(sum(getattr(c, campo) for c in validos if f(c)))

    # Totais principais: só o que foi comprovado automaticamente (ou confirmado). O resto fica "a verificar".
    ok = lambda c: c.natureza != "RISCO" and c.confianca == "ALTA"  # noqa: E731
    ver = lambda c: c.natureza != "RISCO" and c.confianca != "ALTA"  # noqa: E731
    por_tese = defaultdict(lambda: {"qtd": 0, "restituivel": ZERO, "corrigido": ZERO, "saldo_credor": ZERO,
                                    "risco": ZERO, "baixa": ZERO})
    for c in validos:
        t = por_tese[c.tese]
        t["qtd"] += 1
        if c.natureza == "RISCO":
            if c.confianca == "ALTA":
                t["risco"] += c.valor_recuperar
            else:
                t["baixa"] += c.valor_recuperar
        elif c.confianca != "ALTA":
            t["baixa"] += c.valor_corrigido + c.valor_saldo_credor
        else:
            t["restituivel"] += c.valor_restituivel
            t["corrigido"] += c.valor_corrigido
            t["saldo_credor"] += c.valor_saldo_credor
    teses = []
    for k, v in por_tese.items():
        info = base.teses.get(k, {})
        teses.append({"tese": k, "nome": info.get("nome", k), "via": info.get("via"), "natureza": info.get("natureza"),
                      **{kk: (r2(vv) if isinstance(vv, Decimal) else vv) for kk, vv in v.items()}})
    teses.sort(key=lambda t: -(t["corrigido"] + t["saldo_credor"] + t["risco"] + t["baixa"]))

    por_periodo = defaultdict(lambda: {"PIS": ZERO, "COFINS": ZERO, "ICMS": ZERO})
    for c in validos:
        if ok(c) and c.periodo:
            por_periodo[c.periodo][c.tributo] += c.valor_corrigido + c.valor_saldo_credor
    serie = [{"periodo": p, **{k: r2(v) for k, v in d.items()}} for p, d in sorted(por_periodo.items())]

    return {
        "total_corrigido": soma(ok),
        "total_restituivel": soma(ok, "valor_restituivel"),
        "total_saldo_credor": soma(ok, "valor_saldo_credor"),
        "por_tributo": {t: r2(sum(c.valor_corrigido + c.valor_saldo_credor for c in validos
                                  if ok(c) and c.tributo == t)) for t in ("PIS", "COFINS", "ICMS")},
        "a_verificar": r2(sum(c.valor_corrigido + c.valor_saldo_credor for c in validos if ver(c))),
        "riscos": r2(sum(c.valor_recuperar for c in validos if c.natureza == "RISCO" and c.confianca == "ALTA")),
        "riscos_a_verificar": r2(sum(c.valor_recuperar for c in validos
                                     if c.natureza == "RISCO" and c.confianca != "ALTA")),
        "prescrito": r2(sum(c.valor_recuperar for c in creditos if c.prescrito and c.natureza != "RISCO")),
        "qtd_itens": len(validos),
        "teses": teses,
        "serie": serie,
    }


def _estimativa(base, empresa, regimes, itens_contrib, xml_saidas, entradas_icms, chaves_efd, meses_efd, dentro,
                avisos) -> dict:
    """Meses em que a EFD-Contribuições não traz as vendas (entregue sem movimento, sem as NFC-e ou não entregue):
    as vendas vêm das NFC-e/NF-e importadas da SEFAZ (com o CST e o PIS/COFINS de cada item) e, se a EFD também não
    traz as compras, o crédito vem do SPED Fiscal (C170). É estimativa: o débito apurado de verdade está no sistema de
    quem fez a apuração, e para pedir na Receita a EFD do mês precisa ser retificada."""
    vazio = {"itens": None, "meses": set(), "meses_compras": set(), "chaves": set(), "chaves_compras": set(), "fontes": {}}
    if not xml_saidas.height or not regimes:
        return vazio
    cfops = list((base.cfops("saida_revenda") | base.cfops("saida_producao")) - {"5929", "6929"})
    raiz = (empresa.get("cnpj") or "")[:8]
    fora = xml_saidas.filter(pl.col("chave").is_not_null() & ~pl.col("chave").is_in(list(chaves_efd))
                             & pl.col("cfop").is_in(cfops) & (pl.col("chave").str.slice(6, 8) == raiz))
    if not fora.height:
        return vazio
    # mês sem EFD-Contribuições: vale o regime dos dois meses vizinhos, se for o mesmo
    sem_efd = sorted(set(fora["periodo"].drop_nulls().unique().to_list()) - set(meses_efd) - set(regimes))
    presumidos = []
    for m in sem_efd:
        y, mm = int(m[:4]), int(m[5:])
        ant = f"{y - (mm == 1)}-{12 if mm == 1 else mm - 1:02d}"
        prox = f"{y + (mm == 12)}-{1 if mm == 12 else mm + 1:02d}"
        if regimes.get(ant) and regimes.get(ant) == regimes.get(prox) and regimes[ant] != "SIMPLES_NACIONAL":
            regimes[m] = regimes[ant]
            presumidos.append(m)
    fora = fora.filter(pl.col("periodo").is_in([p for p, r in regimes.items() if r != "SIMPLES_NACIONAL"]))
    if not fora.height:
        return vazio
    meses = set(fora["periodo"].unique().to_list())
    com_compras = set(itens_contrib.filter(pl.col("ind_oper") == "0")["periodo"].unique().to_list())
    meses_compras = {p for p in meses if p not in com_compras}
    compras = entradas_icms.filter(pl.col("periodo").is_in(list(meses_compras)) & pl.col("cst_pis").is_not_null())
    meses_compras = set(compras["periodo"].unique().to_list())
    partes = [fora.drop("rid")] + ([compras.drop("rid")] if compras.height else [])
    fontes = {p: ("NFC-e/NF-e + SPED Fiscal" if p in meses_compras else "NFC-e/NF-e") for p in sorted(meses)}
    vis = sorted(p for p in meses if dentro(p))
    if vis:
        avisos.append("ESTIMATIVA em " + ", ".join(f"{p[5:]}/{p[:4]}" for p in vis) + ": a EFD-Contribuições não traz "
                      "as vendas desses meses. O cálculo usou as NFC-e/NF-e importadas da SEFAZ"
                      + (" e o crédito das compras do SPED Fiscal" if meses_compras & set(vis) else "")
                      + ". O valor sai separado, fora dos totais comprovados. A fonte certa é o relatório da apuração "
                        "de quem fez a escrita; para pedir na Receita, a EFD do mês precisa ser retificada.")
    if [m for m in presumidos if dentro(m)]:
        avisos.append("Mês sem EFD-Contribuições, com o regime dos meses vizinhos: "
                      + ", ".join(f"{p[5:]}/{p[:4]}" for p in presumidos if dentro(p)) + ".")
    return {"itens": pl.concat(partes, how="diagonal_relaxed"), "meses": meses, "meses_compras": meses_compras,
            "chaves": set(fora["chave"].unique().to_list()),
            "chaves_compras": set(compras["chave"].drop_nulls().unique().to_list()) if compras.height else set(),
            "fontes": fontes}


def _isento(base, row) -> str | None:
    """Monofásico ou alíquota zero na data da nota (regra que confere com o produto). None: tributado."""
    from .comum import contem, norm
    from .coerencia import conferir
    if row.get("descricao") and conferir(row.get("ncm"), row.get("descricao"), base).grave:
        return None  # NCM não confere com o produto (ex.: frango temperado no 0207): fica tributado, como na análise item a item
    desc = norm(row.get("descricao") or "")
    for tipo in ("MONOFASICO", "ALIQ_ZERO"):
        r = base.classificar(row.get("ncm"), row.get("data") or row.get("periodo"), tipo, row.get("descricao"))
        if r and (not r.condicional or (desc and r.palavras and contem(desc, r.palavras))):
            return tipo
    return None


def _vendas_ecf(arquivos: dict) -> list[dict]:
    """Vendas por cupom fiscal (ECF) do SPED Fiscal do mês: C425 (produto por Redução Z), com o NCM do 0200 e o ICMS
    pela alíquota do totalizador (C420 'Txxxx'). A EFD-Contribuições vazia também não traz essas vendas."""
    from pathlib import Path as _P
    out = []
    for per, caminho in arquivos.items():
        if not caminho or not _P(caminho).is_file():
            continue
        prod, aliq, data = {}, Decimal(0), None
        with open(caminho, encoding="latin-1") as f:
            for linha in f:
                p = linha.split("|")
                if len(p) < 3:
                    continue
                reg = p[1]
                if reg == "0200":
                    prod[p[2]] = (p[3], p[8] if len(p) > 8 else "")
                elif reg == "C405":
                    data = f"{p[2][4:8]}-{p[2][2:4]}-{p[2][:2]}" if len(p[2]) == 8 else None
                elif reg == "C420":
                    cod = p[2][2:] if p[2][:2].isdigit() else p[2]
                    aliq = D(cod[1:5]) / 100 if cod[:1] == "T" and cod[1:5].isdigit() else Decimal(0)
                elif reg == "C425":
                    desc, ncm = prod.get(p[2], ("", ""))
                    vl = D((p[5] or "0").replace(",", "."))
                    out.append(dict(periodo=per, data=data, cod_item=p[2], descricao=desc, ncm=ncm, cfop="5102",
                                    ind_oper="1", vl_item=vl, vl_desc=0, vl_icms=r2(vl * aliq / 100), origem="ECF"))
    return out


def _recompor(base, empresa, meses, itens_est, compras_efd, ecd, darfs, selic, hoje, ecf=()) -> dict:
    """Refaz o PIS/COFINS do mês: vendas tributáveis (sem monofásico e alíquota zero, sem o ICMS na base - Tema 69 do
    STF) menos as compras de revenda com direito a crédito (sem monofásico e alíquota zero, sem o ICMS - Lei 14.592/2023).
    Pago = DARF da lista do e-CAC (ou, sem ele, o líquido da ECD). A recuperar = pago - devido."""
    from .comum import r2 as _r2
    aliq = {"PIS": (Decimal("1.65"), Decimal("0.65")), "COFINS": (Decimal("7.6"), Decimal("3"))}
    regimes = empresa.get("regimes") or {}
    vendas = {p: Decimal(0) for p in meses}
    compras = {p: Decimal(0) for p in meses}
    isentas = {p: Decimal(0) for p in meses}
    brutas = {p: Decimal(0) for p in meses}
    cfop_venda = (base.cfops("saida_revenda") | base.cfops("saida_producao")) - {"5929", "6929"}
    cfop_compra = base.cfops("entrada_revenda") | base.cfops("entrada_credito")
    cfop_compra = cfop_compra | {"2" + c[1:] for c in cfop_compra}
    fontes_c = {}
    linhas_it = (list(itens_est.iter_rows(named=True)) if itens_est is not None else []) + list(ecf)
    ecf_total = {p: Decimal(0) for p in meses}
    for r in ecf:
        if r["periodo"] in ecf_total:
            ecf_total[r["periodo"]] += D(r["vl_item"])
    # compras: da EFD quando ela as traz; senão, do SPED Fiscal (já em itens_est)
    linhas_c = list(compras_efd.filter(pl.col("periodo").is_in(meses)).iter_rows(named=True))
    meses_c_efd = {r["periodo"] for r in linhas_c}
    for r in linhas_it:
        p = r["periodo"]
        if p not in vendas:
            continue
        vl = D(r["vl_item"] or 0) - D(r["vl_desc"] or 0)
        if r["ind_oper"] == "1" and r["cfop"] in cfop_venda:
            brutas[p] += vl
            if _isento(base, r):
                isentas[p] += vl
            else:
                vendas[p] += vl - D(r["vl_icms"] or 0)
        elif r["ind_oper"] == "0" and p not in meses_c_efd and r["cfop"] in cfop_compra:
            fontes_c[p] = "SPED Fiscal"
            if not _isento(base, r):
                compras[p] += vl - D(r["vl_icms"] or 0) + D(r["vl_ipi"] or 0)
    for r in linhas_c:
        if r["cfop"] in cfop_compra and not _isento(base, r):
            fontes_c[r["periodo"]] = "EFD-Contribuições"
            compras[r["periodo"]] += D(r["vl_item"] or 0) - D(r["vl_desc"] or 0) - D(r["vl_icms"] or 0) + D(r["vl_ipi"] or 0)
    linhas, total, total_corr, a_pagar = [], Decimal(0), Decimal(0), Decimal(0)
    for p in meses:
        nc = regimes.get(p) in ("LUCRO_REAL", "MISTO")
        for trib in ("PIS", "COFINS"):
            a = aliq[trib][0 if nc else 1]
            deb = _r2(vendas[p] * a / 100)
            cred = _r2(compras[p] * a / 100) if nc else Decimal(0)
            devido = max(deb - cred, Decimal(0))
            e_deb, e_cred = ecd.get((p, trib), (None, None))
            pago = darfs.get((p, trib))
            fonte_pago = "DARF"
            if pago is None and e_deb is not None:
                pago, fonte_pago = max(e_deb - e_cred, Decimal(0)), "ECD"
            pago = pago or Decimal(0)
            dif = _r2(pago - devido)
            f = fator_selic(data_pagamento(p), hoje, selic)
            corr = _r2(dif * (1 + f / 100)) if dif > 0 and f is not None else (dif if dif > 0 else Decimal(0))
            if dif > 0:
                total += dif
                total_corr += corr
            else:
                a_pagar += -dif
            linhas.append(dict(periodo=p, tributo=trib, aliquota=float(a), vendas_tributaveis=float(_r2(vendas[p])),
                               vendas_sem_tributo=float(_r2(isentas[p])), compras_com_credito=float(_r2(compras[p])),
                               debito_correto=float(deb), credito_correto=float(cred), devido=float(devido),
                               ecd_debito=float(e_deb) if e_deb is not None else None,
                               ecd_credito=float(e_cred) if e_cred is not None else None,
                               pago=float(pago), fonte_pago=fonte_pago, recuperar=float(max(dif, Decimal(0))),
                               corrigido=float(corr), a_pagar=float(max(-dif, Decimal(0))),
                               fonte_compras=fontes_c.get(p, "—"), vendas_ecf=float(_r2(ecf_total[p])), vendas_brutas=float(_r2(brutas[p]))))
    return dict(linhas=linhas, recuperar=float(_r2(total)), corrigido=float(_r2(total_corr)), a_pagar=float(_r2(a_pagar)))


def executar_analise(empresa_id: int, hoje: date | None = None, progress=None, analise_id: int | None = None,
                     periodo: tuple[str, str] | None = None) -> int:
    """periodo (AAAA-MM, AAAA-MM): só os valores desses meses entram no resultado. As regras rodam com tudo o que foi
    importado, porque um mês depende do outro (compra de dezembro lançada em janeiro, devolução da venda do mês
    anterior, produto que entrou com ST meses antes): assim o ano analisado sozinho dá o mesmo que dentro do total."""
    hoje = hoje or date.today()
    dentro = lambda p: not periodo or bool(p) and periodo[0] <= p <= periodo[1]  # noqa: E731
    base = carregar()
    avisos: list[str] = []

    with db.tx() as con:
        empresa = dict(con.execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone())
        revisoes = {(r["ncm"], r["tese"]): r["decisao"]
                    for r in con.execute("SELECT ncm, tese, decisao FROM revisoes_ncm WHERE empresa_id=?", (empresa_id,))}
        if progress:
            progress("Carregando dados", 0.1)
        itens_contrib = _itens(con, empresa_id, "EFD_CONTRIB")
        entradas_icms = _itens(con, empresa_id, "EFD_ICMS_IPI", "AND i.ind_oper='0'")
        xml_itens = _itens(con, empresa_id, "XML_NFE")
        sped_notas = _notas(con, empresa_id, "SPED_ICMS")
        xml_notas = _notas(con, empresa_id, "XML")
        periodos_icms = {r["p"] for r in con.execute(
            "SELECT substr(periodo_ini,1,7) p FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_ICMS_IPI'",
            (empresa_id,))}
        apuracoes = {(r["periodo"], r["tributo"]): r["valor_recolher"] for r in con.execute(
            "SELECT periodo, tributo, valor_recolher FROM apuracoes WHERE empresa_id=?", (empresa_id,))}
        selic = {r["competencia"]: r["taxa"] for r in con.execute("SELECT competencia, taxa FROM selic")}
        produtos = _produtos(con, empresa_id)
        _preencher_c190(con, empresa_id)
        analitico = db.rows(con, """
            SELECT a.*, n.chave, n.numero, n.data, n.periodo, n.ind_oper, n.ind_emit, n.cancelada, n.modelo
            FROM analitico_icms a JOIN notas_fiscais n ON n.id = a.nota_id WHERE a.empresa_id=?""", (empresa_id,))
        # notas de venda que a EFD-Contribuições traz só resumidas (NFC-e: C100 + C175, sem os produtos)
        sem_itens = db.rows(con, """
            SELECT n.chave, COALESCE(substr(a.periodo_ini,1,7), n.periodo) periodo, n.modelo, n.vl_doc, n.resumo_pis
            FROM notas_fiscais n
            JOIN arquivos_sped a ON a.id = n.arquivo_id
            WHERE n.empresa_id=? AND a.tipo='EFD_CONTRIB' AND n.ind_oper='1' AND COALESCE(n.cancelada,0)=0
              AND NOT EXISTS (SELECT 1 FROM itens_nota i WHERE i.nota_id = n.id)""", (empresa_id,))
        ajustes_contrib = db.rows(con, "SELECT * FROM ajustes_contrib WHERE empresa_id=?", (empresa_id,))
        contrib_arqs = db.rows(con, "SELECT substr(periodo_ini,1,7) p, le_ajustes, nome FROM arquivos_sped "
                                    "WHERE empresa_id=? AND tipo='EFD_CONTRIB'", (empresa_id,))
        chaves_efd = {r["chave"] for r in con.execute(
            "SELECT chave FROM notas_fiscais WHERE empresa_id=? AND origem='SPED_CONTRIB' AND chave IS NOT NULL",
            (empresa_id,))}
        darfs: dict = defaultdict(lambda: ZERO)  # DARF pago (lista do e-CAC), limite nos meses de EFD vazia
        for r in con.execute("SELECT periodo, tributo, principal FROM perdcomp_darf WHERE empresa_id=? AND principal>0",
                             (empresa_id,)):
            darfs[(r["periodo"], r["tributo"])] += D(r["principal"])
        sped_icms = {r["p"]: r["caminho"] for r in con.execute(
            "SELECT substr(periodo_ini,1,7) p, caminho FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_ICMS_IPI'",
            (empresa_id,))}
        ecd, receita_ecd = {}, {}
        for r in con.execute("SELECT periodo, tributo, debito, credito, receita FROM ecd_pis_cofins WHERE empresa_id=?",
                             (empresa_id,)):
            ecd[(r["periodo"], r["tributo"])] = (D(r["debito"] or 0), D(r["credito"] or 0))
            if r["receita"] is not None:
                receita_ecd[r["periodo"]] = float(r["receita"])
        regimes, avisos_regime = regimes_por_periodo(con, empresa_id, periodo)
        empresa["regimes"] = regimes
        faixa = periodo or periodo_importado(con, empresa_id)
        conferencia = conferir_periodo(con, empresa_id, *faixa, regimes) if faixa else None
        ultima_atual = con.execute(
            "SELECT max(executado_em) m FROM atualizacoes WHERE status IN ('OK','SEM_MUDANCA','ALTERADA')").fetchone()["m"]
        pendentes = [r["nome"] for r in con.execute("SELECT nome FROM fontes_monitoradas WHERE pendente_revisao=1")]
        nao_assinados = [f"{'EFD ICMS/IPI' if r['tipo'] == 'EFD_ICMS_IPI' else 'EFD-Contribuições'} "
                         f"{r['periodo_ini'][5:7]}/{r['periodo_ini'][:4]} ({r['nome']})" for r in con.execute(
            "SELECT tipo, periodo_ini, nome FROM arquivos_sped WHERE empresa_id=? AND assinado=0 "
            "AND tipo IN ('EFD_ICMS_IPI','EFD_CONTRIB') ORDER BY periodo_ini", (empresa_id,)) if dentro(r["periodo_ini"][:7])]
        if analise_id is None:
            cur = con.execute("INSERT INTO analises (empresa_id, status, filtro_ini, filtro_fim) VALUES (?, 'PROCESSANDO', ?, ?)",
                              (empresa_id, *(periodo or (None, None))))
            analise_id = cur.lastrowid
        else:
            con.execute("DELETE FROM creditos_identificados WHERE analise_id=?", (analise_id,))

    if not itens_contrib.height and not xml_itens.height and not entradas_icms.height:
        avisos.append("Nenhum dado importado para esta empresa.")
    if conferencia and (texto := aviso_periodo(conferencia)):
        avisos.append(texto)
    avisos += avisos_regime
    if nao_assinados:
        avisos.append("ATENÇÃO: arquivo(s) SPED sem assinatura digital, ou seja, não são o arquivo transmitido ao fisco: "
                      + "; ".join(nao_assinados[:6]) + ("…" if len(nao_assinados) > 6 else "")
                      + ". Os cruzamentos valem para o arquivo importado; importe o transmitido (baixado do "
                        "PVA/ReceitaNet) para conferir o que o fisco recebeu.")
    if not selic:
        avisos.append("Tabela Selic não carregada: valores sem correção. Use 'Atualizar base' com internet.")
    if pendentes:
        avisos.append("Fontes oficiais alteradas e ainda não revisadas: " + "; ".join(pendentes)
                      + ". Confira se a mudança afeta as regras antes de entregar o relatório.")

    xml_saidas = xml_itens.filter(pl.col("ind_oper") == "1")
    sem_itens_faltando: list = []
    if sem_itens:
        chaves = {r["chave"] for r in sem_itens if r["chave"]}
        do_xml = xml_saidas.filter(pl.col("chave").is_in(list(chaves)))
        cobertas = set(do_xml["chave"].unique().to_list()) if do_xml.height else set()
        if do_xml.height:  # os produtos dessas vendas vêm do XML da própria nota, no mês da EFD em que ela foi declarada
            mes_efd = {r["chave"]: r["periodo"] for r in sem_itens if r["chave"]}
            do_xml = do_xml.with_columns(pl.col("chave").replace_strict(mes_efd, return_dtype=pl.Utf8).alias("periodo"))
            cst_efd = defaultdict(set)  # o produto sai tributado na EFD do mês? (C170 e cupom ECF)
            for per, cod, cst in itens_contrib.filter(pl.col("ind_oper") == "1").select(
                    "periodo", "cod_item", "cst_pis").drop_nulls().iter_rows():
                cst_efd[(per, cod)].add(cst in ("01", "02", "03"))
            do_xml = _pis_pelo_resumo(do_xml, {r["chave"]: r["resumo_pis"] for r in sem_itens if r["chave"]}, cst_efd)
            itens_contrib = pl.concat([itens_contrib.drop("rid"), do_xml.drop("rid")], how="diagonal_relaxed")
            itens_contrib = itens_contrib.with_row_index("rid")
        faltam = [r for r in sem_itens if r["chave"] not in cobertas and dentro(r["periodo"])]
        if periodo:
            cobertas &= {r["chave"] for r in sem_itens if dentro(r["periodo"])}
        sem_itens_faltando = faltam
        if cobertas:
            avisos.append(f"{len(cobertas)} notas de venda estão só resumidas na EFD-Contribuições (C175, sem os "
                          "produtos): os itens foram lidos dos XMLs dessas notas.")
        if faltam:
            total = r2(sum(D(r["vl_doc"]) for r in faltam))
            meses = sorted({r["periodo"] for r in faltam if r["periodo"]})
            brl = f"{total:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
            periodo_txt = f" de {meses[0]} a {meses[-1]}" if meses else ""
            avisos.append(f"ATENÇÃO: {len(faltam)} notas de venda (R$ {brl}) estão só resumidas na "
                          "EFD-Contribuições, sem os produtos (NFC-e com registro C175). Sem os produtos, essas vendas "
                          "não entram nas teses de monofásico, alíquota zero e ICMS na base. Importe os XMLs das "
                          f"NFC-e{periodo_txt} e analise de novo.")
    meses_venda_efd = set(itens_contrib.filter(pl.col("ind_oper") == "1")["periodo"].drop_nulls().unique().to_list())
    compras_efd = itens_contrib.filter(pl.col("ind_oper") == "0")
    est = _estimativa(base, empresa, regimes, itens_contrib, xml_saidas, entradas_icms, chaves_efd,
                      {r["p"] for r in contrib_arqs}, dentro, avisos)
    if est["itens"] is not None:
        itens_contrib = pl.concat([itens_contrib.drop("rid"), est["itens"]], how="diagonal_relaxed").with_row_index("rid")
    xml_entradas = xml_itens.filter(pl.col("ind_oper") == "0")
    evidencias = {
        "MONOFASICO": set(xml_entradas.filter(pl.col("cst_pis").is_in(["02", "04"]))["ncm"].drop_nulls().to_list()),
        "ALIQ_ZERO": set(xml_entradas.filter(pl.col("cst_pis") == "06")["ncm"].drop_nulls().to_list()),
    }
    if not produtos:
        avisos.append("Cadastro de produtos (registro 0200) não disponível: a destinação das compras não pôde ser "
                      "comprovada. Reimporte os arquivos SPED.")
    if progress:
        progress("Analisando PIS/COFINS", 0.35)
    if regimes:
        creditos, consolidados = MotorPisCofins(base, empresa, itens_contrib, xml_saidas, revisoes, hoje, produtos,
                                                evidencias).executar()
    else:  # sem regime não há como saber quais regras de PIS/COFINS valem: nada é calculado
        creditos, consolidados = [], set()
    consolidados = {p for p in consolidados if dentro(p)}
    if consolidados and not xml_saidas.height:
        avisos.append("EFD-Contribuições consolidada (C180/C181) em " + ", ".join(sorted(consolidados))
                      + " sem XMLs de venda: a exclusão do ICMS da base não pôde ser verificada nesses meses.")
    inicio_lc224 = min((f["inicio"][:7] for f in (base.reducao_linear or {}).get("faixas", [])), default="9999")
    antigos = [f"{p[5:]}/{p[:4]}" for p in sorted(r["p"] for r in contrib_arqs
                                                 if not r["le_ajustes"] and dentro(r["p"]) and r["p"] >= inicio_lc224)]
    if antigos:
        avisos.append("EFD-Contribuições de " + ", ".join(antigos) + " importada(s) por versão anterior à 1.4.25: os "
                      "ajustes da LC 224/2025 (M220/M620) não foram lidos. Exclua e importe de novo esses arquivos "
                      "para conferir a redução linear.")
    if regimes:
        cred_lc224, av_lc224 = MotorLC224(base, empresa, [a for a in ajustes_contrib if dentro(a["periodo"])],
                                          xml_saidas.filter(pl.col("periodo").is_between(pl.lit(periodo[0]), pl.lit(periodo[1]))) if periodo else xml_saidas,
                                          {r["p"] for r in contrib_arqs if r["le_ajustes"]}).executar()
        creditos += cred_lc224
        avisos += av_lc224
    if progress:
        progress("Analisando ICMS e cruzamentos", 0.6)
    with db.tx() as con:
        apuracoes_icms = db.rows(con, "SELECT periodo, creditos FROM apuracoes WHERE empresa_id=? AND tributo='ICMS'",
                                 (empresa["id"],))
    cred_icms, av_icms = MotorIcms(base, empresa, entradas_icms, xml_itens, sped_notas, xml_notas, periodos_icms,
                                   revisoes, hoje, produtos, analitico, apuracoes_icms).executar()
    creditos += cred_icms
    avisos += av_icms
    if periodo:
        creditos = [c for c in creditos if dentro(c.periodo)]
        itens_contrib = itens_contrib.filter(pl.col("periodo").is_between(pl.lit(periodo[0]), pl.lit(periodo[1])))
        entradas_icms = entradas_icms.filter(pl.col("periodo").is_between(pl.lit(periodo[0]), pl.lit(periodo[1])))

    for c in creditos:
        if c.natureza == "RESTITUICAO":
            c.prescrito = int(prescrito_restituicao(c.periodo, hoje))
        elif c.natureza == "CREDITO_EXTEMPORANEO":
            c.prescrito = int(prescrito_credito(c.data, hoje))
        if c.periodo and c.periodo >= INICIO_CBS[:7] and c.tributo in ("PIS", "COFINS"):
            c.excluido = 1
            c.observacao += " PIS/COFINS extintos a partir de 01/03/2027 (LC 214/2025; acordo no STF, ADIs 8.053 e 8.071)."

    # estimativa: fica separada e não consome o limite do valor recolhido dos créditos comprovados pela EFD. Nos meses
    # de EFD vazia, o limite dela é o DARF pago (lista do e-CAC) menos o que os comprovados já usaram
    est_ids = {id(c) for c in creditos if c.tributo in ("PIS", "COFINS") and (c.chave in est["chaves"] or (
        c.periodo in est["meses_compras"] and c.chave in est["chaves_compras"]))}
    estimados = [c for c in creditos if id(c) in est_ids]
    comprovados = [c for c in creditos if id(c) not in est_ids]
    _aplicar_limites(comprovados, apuracoes, selic, hoje, avisos)
    lim = {}
    if estimados:
        usado = defaultdict(lambda: ZERO)
        for c in comprovados:
            if c.tributo in ("PIS", "COFINS"):
                usado[(c.periodo, c.tributo)] += c.valor_restituivel
        for (per, trib) in {(c.periodo, c.tributo) for c in estimados}:
            pago = max(D(apuracoes.get((per, trib)) or 0), darfs.get((per, trib), ZERO))
            if (per, trib) in apuracoes or (per, trib) in darfs:
                lim[(per, trib)] = max(pago - usado[(per, trib)], ZERO)
        _aplicar_limites(estimados, lim, selic, hoje, [])
    # apuração refeita mês a mês pelos arquivos guardados: onde ela vale, substitui a soma por tese e a estimativa
    refeita = None
    if regimes and any(r in ("LUCRO_REAL", "MISTO") for r in regimes.values()):
        from .apuracao import juntar, montar, refazer
        with db.tx() as con:
            apurador = montar(con, empresa_id, base, revisoes)
        if apurador:
            refeita = refazer(apurador, lambda p: dentro(p) and regimes.get(p) in ("LUCRO_REAL", "MISTO"),
                              selic, hoje, progress)
    refeitos = {m["periodo"] for m in refeita["meses"]} if refeita else set()
    resumo_est = None
    alta_ids = {id(c) for c in estimados if c.confianca == "ALTA"}
    if estimados:
        copia = [replace(c) for c in estimados if c.confianca == "ALTA"]
        resumo_est = apurar_liquido(copia, lim, selic, hoje, base)  # noqa: E501
        resumo_est["meses"] = sorted(est["meses"] | est["meses_compras"])
        resumo_est["fontes"] = est["fontes"]
        resumo_est["darf"] = {p: float(darfs.get((p, "PIS"), ZERO) + darfs.get((p, "COFINS"), ZERO))
                              for p in resumo_est["meses"] if (p, "PIS") in darfs or (p, "COFINS") in darfs}
        resumo_est["sem_darf"] = sorted({p for p in est["meses"] if (p, "PIS") not in darfs and dentro(p)})
        for c in estimados:  # fora dos totais comprovados: aparecem no quadro da estimativa
            c.confianca = "MEDIA" if c.confianca == "ALTA" else c.confianca
            c.observacao = (c.observacao + " ESTIMATIVA: " + ("venda fora da EFD-Contribuições, calculada pela NFC-e/NF-e"
                            if c.chave in est["chaves"] else "crédito da compra lido do SPED Fiscal (C170)")
                            + "; para pedir, retificar a EFD-Contribuições do mês.").strip()
    # meses sem as vendas na EFD e com a ECD: a apuração é refeita do jeito certo e comparada com o que foi pago
    recompor_meses = sorted(p for p in est["meses"] if p not in meses_venda_efd and dentro(p) and p not in refeitos
                            and ((p, "PIS") in ecd or (p, "COFINS") in ecd))
    recomposicao = None
    if recompor_meses or refeitos & (est["meses"] | est["meses_compras"]):
        recomposicao = _recompor(base, empresa, recompor_meses, est["itens"], compras_efd, ecd, darfs, selic, hoje,
                                 _vendas_ecf({p: sped_icms.get(p) for p in recompor_meses})) if recompor_meses else None
        for l in recomposicao["linhas"] if recomposicao else []:  # conferência: a receita da contabilidade x as vendas usadas no cálculo
            l["receita_ecd"] = receita_ecd.get(l["periodo"])
            l["vendas_usadas"] = l["vendas_brutas"]
        # esses meses saem da lista da estimativa: foram refeitos com a ECD
        feitos = set(recompor_meses) | refeitos
        resto = sorted(p for p in est["meses"] if p not in feitos and dentro(p))
        for i, t in enumerate(avisos):
            if t.startswith("ESTIMATIVA em "):
                avisos[i] = ("ESTIMATIVA em " + ", ".join(f"{p[5:]}/{p[:4]}" for p in resto) + t[t.index(":"):]) if resto else None
        avisos[:] = [t for t in avisos if t]
        if recompor_meses:
            avisos.append("APURAÇÃO RECOMPOSTA em " + ", ".join(f"{p[5:]}/{p[:4]}" for p in recompor_meses) + ": a EFD-"
                      "Contribuições não traz as vendas; o PIS/COFINS devido foi refeito pelas NFC-e/NF-e (vendas) e "
                      "pelo SPED Fiscal (compras), com as regras de cada data, e comparado com o DARF pago e com a ECD "
                      "(contabilidade). Para pedir na Receita, a EFD e a DCTF do mês precisam ser retificadas.")
        if resumo_est:  # esses meses saem da estimativa simples: valem os números da recomposição
            copia = [replace(c) for c in estimados if id(c) in alta_ids and c.periodo not in feitos]
            meses_est = [p for p in resumo_est["meses"] if p not in feitos]
            fontes, darf_est = resumo_est["fontes"], resumo_est["darf"]
            for c in copia:
                c.confianca = "ALTA"
            resumo_est = apurar_liquido(copia, lim, selic, hoje, base) if meses_est else None
            if resumo_est:
                resumo_est.update(meses=meses_est, fontes={p: f for p, f in fontes.items() if p in meses_est},
                                  darf={p: v for p, v in darf_est.items() if p in meses_est},
                                  sem_darf=[p for p in meses_est if p not in darf_est])
    resumo = _resumo(creditos, base)
    resumo["liquido"] = apurar_liquido(creditos, apuracoes, selic, hoje, base)
    if refeita:
        resto = apurar_liquido([c for c in creditos if not (c.tributo in ("PIS", "COFINS") and c.periodo in refeitos)],
                               apuracoes, selic, hoje, base)
        resumo["liquido"] = juntar(resumo["liquido"], resto, refeita)
    resumo["apuracao"] = refeita
    resumo["estimativa"] = resumo_est
    resumo["recomposicao"] = recomposicao
    resumo["operacoes"] = _por_operacao(creditos, itens_contrib, base, sem_itens_faltando, entradas_icms)
    resumo["conferencia"] = conferencia
    periodos = list(periodo) if periodo else sorted({c.periodo for c in creditos if c.periodo})

    if progress:
        progress("Gravando resultado", 0.85)
    with db.tx() as con:
        con.executemany(
            f"INSERT INTO creditos_identificados ({','.join(CRED_COLS)}) VALUES ({','.join('?' * len(CRED_COLS))})",
            [[analise_id if k == "analise_id" else d[k] for k in CRED_COLS] for d in (c.dict() for c in creditos)],
        )
        con.execute(
            "UPDATE analises SET status='CONCLUIDA', periodo_ini=?, periodo_fim=?, versao_regras=?, "
            "base_atualizada_em=?, selic_ate=?, data_corte_prescricao=?, resumo_json=?, avisos_json=?, criado_em=? "
            "WHERE id=?",
            (periodos[0] if periodos else None, periodos[-1] if periodos else None,
             f"{base.versao} ({base.origem})", ultima_atual, max(selic) if selic else None,
             data_corte(hoje).isoformat(), json.dumps(resumo, ensure_ascii=False, default=_json_num),
             json.dumps(avisos, ensure_ascii=False), datetime.now().isoformat(timespec="seconds"), analise_id),
        )
    return analise_id


def recalcular(analise_id: int, hoje: date | None = None) -> int:
    with db.tx() as con:
        a = con.execute("SELECT empresa_id, filtro_ini, filtro_fim FROM analises WHERE id=?", (analise_id,)).fetchone()
    return executar_analise(a["empresa_id"], hoje=hoje, analise_id=analise_id,
                            periodo=(a["filtro_ini"], a["filtro_fim"]) if a["filtro_ini"] else None)


def gerar_cadastro(empresa_id: int, hoje: date | None = None) -> list[dict]:
    from .cadastro import gerar
    hoje = hoje or date.today()
    base = carregar()
    with db.tx() as con:
        empresa = dict(con.execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone())
        revisoes = {(r["ncm"], r["tese"]): r["decisao"]
                    for r in con.execute("SELECT ncm, tese, decisao FROM revisoes_ncm WHERE empresa_id=?", (empresa_id,))}
        itens_contrib = _itens(con, empresa_id, "EFD_CONTRIB")
        entradas_icms = _itens(con, empresa_id, "EFD_ICMS_IPI", "AND i.ind_oper='0'")
        xml_itens = _itens(con, empresa_id, "XML_NFE")
        produtos = _produtos(con, empresa_id)
        _preencher_c190(con, empresa_id)
        analitico = db.rows(con, """
            SELECT a.*, n.chave, n.numero, n.data, n.periodo, n.ind_oper, n.ind_emit, n.cancelada, n.modelo
            FROM analitico_icms a JOIN notas_fiscais n ON n.id = a.nota_id WHERE a.empresa_id=?""", (empresa_id,))
        # notas de venda que a EFD-Contribuições traz só resumidas (NFC-e: C100 + C175, sem os produtos)
        sem_itens = db.rows(con, """
            SELECT n.chave, n.periodo, n.modelo, n.vl_doc FROM notas_fiscais n
            JOIN arquivos_sped a ON a.id = n.arquivo_id
            WHERE n.empresa_id=? AND a.tipo='EFD_CONTRIB' AND n.ind_oper='1' AND COALESCE(n.cancelada,0)=0
              AND NOT EXISTS (SELECT 1 FROM itens_nota i WHERE i.nota_id = n.id)""", (empresa_id,))
        regimes, avisos_regime = regimes_por_periodo(con, empresa_id)
        empresa["regimes"] = regimes
    xml_entradas = xml_itens.filter(pl.col("ind_oper") == "0")
    evidencias = {
        "MONOFASICO": set(xml_entradas.filter(pl.col("cst_pis").is_in(["02", "04"]))["ncm"].drop_nulls().to_list()),
        "ALIQ_ZERO": set(xml_entradas.filter(pl.col("cst_pis") == "06")["ncm"].drop_nulls().to_list()),
    }
    return gerar(base, empresa, produtos, itens_contrib, entradas_icms, xml_itens, revisoes, evidencias, hoje)


__all__ = ["gerar_cadastro", "executar_analise", "recalcular", "NUM_COLS"]
