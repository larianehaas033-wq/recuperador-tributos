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
            if p["codigo"] in TRIBUTO:
                unicos[(p["codigo"], p["num_darf"], p["periodo"])] = p     # o mesmo DARF em duas listas conta uma vez
    meses = {(r["periodo_ini"] or "")[:7] for r in db.rows(
        con, "SELECT periodo_ini FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_CONTRIB'", (empresa_id,))}
    grupos = defaultdict(list)
    for p in unicos.values():
        if p["periodo"] in meses:
            grupos[(p["periodo"], TRIBUTO[p["codigo"]])].append(p)
    for (periodo, tributo), ps in grupos.items():
        ps.sort(key=lambda p: p["data_pagto"])
        gravar_lista(con, empresa_id, periodo, tributo, {
            "data_pagto": ps[0]["data_pagto"],      # com mais de um DARF, vale o prazo que vence primeiro
            "num_darf": " e ".join(p["num_darf"] for p in ps), "codigo": ps[0]["codigo"], "qtd_darfs": len(ps),
            **{k: float(sum((p[k] for p in ps), ZERO)) for k in ("principal", "multa", "juros")}})
    return {"preenchidos": len(grupos), "outros_meses": len(unicos) - sum(map(len, grupos.values()))}
