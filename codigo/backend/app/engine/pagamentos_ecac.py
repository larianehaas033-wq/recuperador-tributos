"""Lê a lista "Pagamentos Selecionados" do e-CAC (PDF) e preenche os DARFs de PIS/COFINS das fichas do PER/DCOMP."""
from __future__ import annotations

import io
import re
from collections import defaultdict
from decimal import Decimal

from .. import db
from .comum import ZERO, D
from .perdcomp import CODIGO_RECEITA, gravar_lista

TRIBUTO = {cod: trib for (trib, _), cod in CODIGO_RECEITA.items()}
DCTFWEB = "1410"            # DARF da DCTFWeb: um código para INSS, IRRF, IRPJ, CSLL, PIS e COFINS
RAZAO = Decimal("4.606")    # COFINS / PIS: 7,6 / 1,65 (não cumulativo) e 3 / 0,65 (cumulativo) dão ~4,61
TOL = Decimal("0.01")
_V = r"([\d.]+,\d{2})"
_LINHA = re.compile(rf"(\d{{2}})/(\d{{2}})/(\d{{4}})\s+(\d{{4}})\s+(\d+)\s+\d{{2}}/(\d{{2}})/(\d{{4}})\s+{_V}\s+{_V}\s+{_V}\s+{_V}")
_CNPJ = re.compile(r"\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2}")


def _valor(t: str) -> Decimal:
    return D(t.replace(".", "").replace(",", "."))


def ler_texto(texto: str) -> list[dict]:
    out = []
    for m in _LINHA.finditer(texto):
        d, mes, a, cod, num, pm, pa, *vals = m.groups()
        principal, multa, juros, total = map(_valor, vals)
        if principal + multa + juros != total:
            raise ValueError(f"O DARF {num} não fecha: principal, multa e juros não somam o total.")
        out.append(dict(data_pagto=f"{a}-{mes}-{d}", codigo=cod, num_darf=num, periodo=f"{pa}-{pm}",
                        principal=principal, multa=multa, juros=juros))
    return out


def ler_pdf(conteudo: bytes) -> tuple[set[str], list[dict]]:
    """(CNPJs do cabeçalho, pagamentos)."""
    from .._vendor.pypdf import PdfReader
    try:
        texto = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(conteudo)).pages)
    except Exception as e:  # noqa: BLE001 - PDF estragado, com senha ou que não é PDF
        raise ValueError("Não consegui ler o arquivo. Use o PDF baixado do e-CAC, sem alterar.") from e
    pagos = ler_texto(texto)
    if not pagos:
        raise ValueError("Não achei pagamentos neste PDF. Use a lista de pagamentos do e-CAC (Consulta Comprovante de Pagamento).")
    return {re.sub(r"\D", "", c) for c in _CNPJ.findall(texto)}, pagos


def importar(con, empresa_id: int, arquivos: list[tuple[str, bytes]]) -> dict:
    """Preenche os meses que têm EFD-Contribuições importada. Tudo ou nada: um arquivo errado não grava nenhum."""
    cnpj = con.execute("SELECT cnpj FROM empresas WHERE id=?", (empresa_id,)).fetchone()["cnpj"]
    unicos = {}
    for nome, conteudo in arquivos:
        try:
            cnpjs, pagos = ler_pdf(conteudo)
        except ValueError as e:
            raise ValueError(f"{nome}: {e}") from e
        if not any(c[:8] == cnpj[:8] for c in cnpjs):
            raise ValueError(f"{nome}: a lista é de outro CNPJ. Nada foi gravado.")
        for p in pagos:
            if p["codigo"] in TRIBUTO or p["codigo"] == DCTFWEB:
                unicos[(p["codigo"], p["num_darf"], p["periodo"])] = p     # o mesmo DARF em duas listas conta uma vez
    meses = {(r["periodo_ini"] or "")[:7] for r in db.rows(
        con, "SELECT periodo_ini FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_CONTRIB'", (empresa_id,))}
    # mês sem EFD-Contribuições mas com vendas da SEFAZ: o DARF serve de limite para a estimativa da análise
    meses |= {r["periodo"] for r in db.rows(
        con, "SELECT DISTINCT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND ind_oper='1' "
             "AND ind_emit='0' AND periodo IS NOT NULL", (empresa_id,))}
    efd = {(r["periodo"], r["tributo"]): D(r["valor_recolher"] or 0) for r in db.rows(
        con, "SELECT periodo, tributo, valor_recolher FROM apuracoes WHERE empresa_id=? AND tributo IN ('PIS','COFINS')",
        (empresa_id,))}
    grupos = defaultdict(list)
    dctfweb = defaultdict(list)
    for p in unicos.values():
        if p["periodo"] in meses:
            if p["codigo"] == DCTFWEB:
                dctfweb[p["periodo"]].append(p)
            else:
                grupos[(p["periodo"], TRIBUTO[p["codigo"]])].append(p)
    usados, divididos = 0, 0
    for periodo, ps in dctfweb.items():
        if grupos.get((periodo, "PIS")) or grupos.get((periodo, "COFINS")):
            continue                     # o mês já tem DARF próprio de PIS/COFINS
        achou = separar_dctfweb(ps, efd.get((periodo, "PIS"), ZERO), efd.get((periodo, "COFINS"), ZERO))
        for tributo, p in achou:
            grupos[(periodo, tributo)].append(p)
        usados += len({id(p["_orig"]) for _, p in achou})
        divididos += any(p.get("dividido") for _, p in achou)
    for (periodo, tributo), ps in grupos.items():
        ps.sort(key=lambda p: p["data_pagto"])
        gravar_lista(con, empresa_id, periodo, tributo, {
            "data_pagto": ps[0]["data_pagto"],      # com mais de um DARF, vale o prazo que vence primeiro
            "num_darf": " e ".join(p["num_darf"] for p in ps), "codigo": ps[0]["codigo"], "qtd_darfs": len(ps),
            **{k: float(sum((p[k] for p in ps), ZERO)) for k in ("principal", "multa", "juros")}})
    fora = sum(1 for p in unicos.values() if p["codigo"] != DCTFWEB and p["periodo"] not in meses)
    return {"preenchidos": len(grupos), "outros_meses": fora, "dctfweb": usados, "divididos": divididos}


def _perto(a: Decimal, b: Decimal) -> bool:
    return b > 0 and abs(a - b) <= max(Decimal("1.00"), b * TOL)


def separar_dctfweb(ps: list[dict], pis_efd: Decimal, cofins_efd: Decimal) -> list[tuple[str, dict]]:
    """Acha o PIS e a COFINS entre os DARFs 1410 (DCTFWeb) de um mês. O código é o mesmo do INSS, do IRPJ e da CSLL,
    então a lista não diz o tributo. Regra, nesta ordem:
    1. dois DARFs pagos no mesmo dia em que o maior é ~4,61 vezes o menor: o menor é o PIS e o maior a COFINS (a
       proporção das alíquotas). Vale mesmo quando a EFD está zerada ou diferente da DCTFWeb;
    2. um DARF igual ao PIS + COFINS da EFD (1% ou R$ 1 de folga): pago junto; divide pela proporção das alíquotas;
    3. um DARF igual ao PIS ou à COFINS da EFD.
    O que não encaixa (INSS, IRRF, IRPJ, CSLL) fica de fora."""
    def copia(p, principal=None, multa=None, juros=None, **extra):
        q = dict(p, _orig=p, **extra)
        if principal is not None:
            q.update(principal=principal, multa=multa, juros=juros)
        return q
    for a in ps:
        for b in ps:
            if a is b or a["data_pagto"] != b["data_pagto"] or a["principal"] <= 0 or b["principal"] <= a["principal"]:
                continue
            if abs(b["principal"] / a["principal"] - RAZAO) <= RAZAO * TOL:
                return [("PIS", copia(a)), ("COFINS", copia(b))]
    total = pis_efd + cofins_efd
    for p in ps:
        if _perto(p["principal"], total) and pis_efd > 0 and cofins_efd > 0:
            # a DCTFWeb calcula PIS e COFINS sobre a mesma base: a parte do PIS segue a alíquota (1,65/9,25 ou 0,65/3,65)
            f = min((Decimal("1.65") / Decimal("9.25"), Decimal("0.65") / Decimal("3.65")),
                    key=lambda x: abs(x - pis_efd / total))
            pp = {k: (p[k] * f).quantize(Decimal("0.01")) for k in ("principal", "multa", "juros")}
            pc = {k: p[k] - pp[k] for k in pp}
            return [("PIS", copia(p, dividido=True, **pp)), ("COFINS", copia(p, dividido=True, **pc))]
    out = []
    for tributo, alvo in (("PIS", pis_efd), ("COFINS", cofins_efd)):
        for p in ps:
            if _perto(p["principal"], alvo) and all(p is not q["_orig"] for _, q in out):
                out.append((tributo, copia(p)))
                break
    return out
