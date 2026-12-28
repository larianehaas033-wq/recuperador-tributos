"""O que falta importar para a empresa: meses sem arquivo no meio do período e documentos que um mês tem e o
outro tipo de arquivo do mesmo mês não tem.

Regras (simples, para avisar e não para bloquear):
- Buraco: cada tipo (EFD-Contribuições, EFD ICMS/IPI, NF-e, NFC-e) é olhado do primeiro ao último mês importado;
  mês do meio sem o arquivo é "faltando".
- EFD-Contribuições do mês com NFC-e só no resumo (C175) e sem os itens das NFC-e (planilha de itens ou XML):
  sem os itens, as vendas por NFC-e não entram na análise de PIS/COFINS. Mês com vendas por ECF (C481/C491) não
  precisa: os produtos já estão na EFD-Contribuições.
- Mês com notas (planilha ou XML) ou com EFD ICMS/IPI e sem a EFD-Contribuições: PIS/COFINS desse mês não é analisado.
- Mês com EFD-Contribuições e sem a EFD ICMS/IPI, quando a empresa tem EFD ICMS/IPI em algum mês.
"""
from __future__ import annotations

TIPOS = {
    "EFD_CONTRIB": "EFD-Contribuições",
    "EFD_ICMS_IPI": "EFD ICMS/IPI",
    "NFE": "NF-e (planilha de itens ou XML)",
    "NFCE": "itens das NFC-e (planilha de itens ou XML)",
}


def _meses_entre(ini: str, fim: str) -> list[str]:
    a, m = int(ini[:4]), int(ini[5:7])
    out = []
    while f"{a:04d}-{m:02d}" <= fim:
        out.append(f"{a:04d}-{m:02d}")
        a, m = (a + 1, 1) if m == 12 else (a, m + 1)
    return out


def _fmt(p: str) -> str:
    return f"{p[5:7]}/{p[:4]}"


def _lista(meses) -> str:
    meses = sorted(meses)
    if len(meses) > 12:
        return ", ".join(_fmt(m) for m in meses[:12]) + f" e mais {len(meses) - 12}"
    return ", ".join(_fmt(m) for m in meses)


def presenca(con, empresa_id: int) -> dict[str, set[str]]:
    q = lambda sql: {r[0] for r in con.execute(sql, (empresa_id,)) if r[0]}  # noqa: E731
    return {
        "EFD_CONTRIB": q("SELECT DISTINCT substr(periodo_ini,1,7) FROM arquivos_sped WHERE empresa_id=? "
                         "AND tipo='EFD_CONTRIB'"),
        "EFD_ICMS_IPI": q("SELECT DISTINCT substr(periodo_ini,1,7) FROM arquivos_sped WHERE empresa_id=? "
                          "AND tipo='EFD_ICMS_IPI'"),
        "NFE": q("SELECT DISTINCT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND modelo='55'"),
        "NFCE": q("SELECT DISTINCT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND modelo='65'"),
        "ECF": q("SELECT DISTINCT periodo FROM itens_nota WHERE empresa_id=? "
                 "AND origem IN ('C481','C485','C491','C495')"),
        "NFCE_RESUMO": q("SELECT DISTINCT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='SPED_CONTRIB' "
                         "AND modelo='65'"),
    }


def faltando(con, empresa_id: int) -> list[dict]:
    p = presenca(con, empresa_id)
    avisos = []
    for tipo, nome in TIPOS.items():
        tem = p[tipo]
        if len(tem) < 2:
            continue
        buracos = [m for m in _meses_entre(min(tem), max(tem)) if m not in tem]
        if buracos:
            avisos.append(dict(tipo=tipo, meses=buracos,
                               mensagem=f"Faltam meses de {nome} no meio do período: {_lista(buracos)}."))
    sem_itens = sorted(p["NFCE_RESUMO"] - p["NFCE"] - p["ECF"])
    if sem_itens:
        avisos.append(dict(tipo="NFCE_ITENS", meses=sem_itens,
                           mensagem="A EFD-Contribuições traz as NFC-e só no resumo e faltam os itens das NFC-e "
                                    f"(planilha de itens do DF-e ou XML): {_lista(sem_itens)}. Sem eles, as vendas por "
                                    "NFC-e desses meses não entram na análise de PIS/COFINS."))
    outros = (p["NFE"] | p["NFCE"] | p["EFD_ICMS_IPI"])
    sem_contrib = sorted(outros - p["EFD_CONTRIB"])
    if sem_contrib and p["EFD_CONTRIB"]:
        avisos.append(dict(tipo="SEM_EFD_CONTRIB", meses=sem_contrib,
                           mensagem=f"Meses com notas ou EFD ICMS/IPI e sem a EFD-Contribuições: {_lista(sem_contrib)}. "
                                    "O PIS/COFINS desses meses não é analisado."))
    if p["EFD_ICMS_IPI"]:
        sem_icms = sorted(p["EFD_CONTRIB"] - p["EFD_ICMS_IPI"])
        if sem_icms:
            avisos.append(dict(tipo="SEM_EFD_ICMS", meses=sem_icms,
                               mensagem=f"Meses com EFD-Contribuições e sem a EFD ICMS/IPI: {_lista(sem_icms)}."))
    return avisos
