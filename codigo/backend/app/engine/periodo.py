"""Conferência do período escolhido para a análise: mês a mês, o que o programa tem, o que falta e o que fica de fora.

Situação de cada mês, do ponto de vista do PIS/COFINS:
- OK: tem a EFD-Contribuições e os produtos de todas as vendas que ela traz;
- INCOMPLETO: tem a EFD-Contribuições, mas há notas de venda sem os produtos (essas vendas não entram na conta);
- SEM_DADOS: falta a EFD-Contribuições (nada de PIS/COFINS é calculado).
Mês do Simples Nacional não tem EFD-Contribuições: vale ter as notas de venda (XML ou planilha).

"conferir" não impede a análise (arquivo sem assinatura, sem apuração, compra sem produtos, mês sem venda) e "icms" é o
que falta só para o ICMS e o cruzamento. Nada é apagado: o que está fora do período só não entra nos valores.
"""
from __future__ import annotations

import re

from .faltando import _fmt, _lista, _meses_entre

MAX_MESES = 120


def validar(ini: str | None, fim: str | None) -> tuple[str, str] | None:
    """Aceita AAAA-MM ou AAAA-MM-DD (a apuração é mensal: vale o mês). Sem período: None (tudo o que foi importado)."""
    if not ini and not fim:
        return None
    if not ini or not fim:
        raise ValueError("Informe o mês inicial e o mês final.")
    out = []
    for v in (ini, fim):
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])(-\d{2})?", v):
            raise ValueError("Mês inválido. Use o mês e o ano, por exemplo 01/2024.")
        out.append(v[:7])
    if out[0] > out[1]:
        raise ValueError("O mês inicial é depois do mês final.")
    if len(_meses_entre(*out)) > MAX_MESES:
        raise ValueError(f"Escolha um período de até {MAX_MESES // 12} anos.")
    return out[0], out[1]


def periodo_importado(con, empresa_id: int) -> tuple[str, str] | None:
    """Do primeiro ao último mês com algum arquivo da empresa."""
    r = con.execute("SELECT min(p) a, max(p) b FROM (SELECT substr(periodo_ini,1,7) p FROM arquivos_sped WHERE empresa_id=? "
                    "UNION SELECT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='XML') WHERE p IS NOT NULL",
                    (empresa_id, empresa_id)).fetchone()
    return (r["a"], r["b"]) if r and r["a"] else None


def _pl(n: int, um: str, varios: str) -> str:
    return f"{n:,}".replace(",", ".") + f" {um if n == 1 else varios}"


def conferir_periodo(con, empresa_id: int, ini: str, fim: str, regimes: dict | None = None) -> dict:
    if regimes is None:
        from .runner import regimes_por_periodo
        regimes, _ = regimes_por_periodo(con, empresa_id)
    dentro = lambda p: bool(p) and ini <= p <= fim  # noqa: E731
    q = lambda sql: con.execute(sql, (empresa_id,)).fetchall()  # noqa: E731

    efd: dict[str, dict] = {"EFD_CONTRIB": {}, "EFD_ICMS_IPI": {}}
    fora_arquivos = []
    for r in q("SELECT nome, tipo, substr(periodo_ini,1,7) p, assinado FROM arquivos_sped WHERE empresa_id=? "
               "AND tipo IN ('EFD_CONTRIB','EFD_ICMS_IPI') AND periodo_ini IS NOT NULL ORDER BY periodo_ini, tipo"):
        if dentro(r["p"]):
            efd[r["tipo"]][r["p"]] = r
        else:
            fora_arquivos.append(dict(nome=r["nome"], tipo=r["tipo"], periodo=r["p"]))

    # os produtos de uma venda vêm da própria EFD (C170) ou, pela chave, do XML/planilha da nota (igual à análise)
    com_xml = {r["chave"] for r in con.execute(
        "SELECT n.chave FROM notas_fiscais n WHERE n.empresa_id=? AND n.origem='XML' AND n.ind_oper='1' "
        "AND COALESCE(n.cancelada,0)=0 AND n.periodo BETWEEN ? AND ? "
        "AND EXISTS (SELECT 1 FROM itens_nota i WHERE i.nota_id=n.id)", (empresa_id, ini, fim)) if r["chave"]}
    zero = lambda: dict(vendas=0, vendas_sem=0, valor_sem=0.0, compras_sem=0)  # noqa: E731
    doc: dict[str, dict] = {}
    for r in con.execute(
            "SELECT n.periodo, n.chave, n.modelo, n.ind_oper, n.vl_doc, "
            "EXISTS (SELECT 1 FROM itens_nota i WHERE i.nota_id=n.id) itens FROM notas_fiscais n "
            "WHERE n.empresa_id=? AND n.origem='SPED_CONTRIB' AND COALESCE(n.cancelada,0)=0 AND n.periodo BETWEEN ? AND ?",
            (empresa_id, ini, fim)):
        d = doc.setdefault(r["periodo"], zero())
        if r["ind_oper"] == "1":
            d["vendas"] += 1
            if not r["itens"] and r["chave"] not in com_xml:
                d["vendas_sem"] += 1
                d["valor_sem"] += r["vl_doc"] or 0
        elif not r["itens"] and r["modelo"] in ("01", "55"):
            d["compras_sem"] += 1

    meses_com = lambda sql: {r[0] for r in q(sql) if r[0]}  # noqa: E731
    # vendas sem nota individual na EFD: consolidadas por produto (C181) ou cupom fiscal (C481/C491)
    consolidada = meses_com("SELECT DISTINCT i.periodo FROM itens_nota i JOIN arquivos_sped a ON a.id=i.arquivo_id WHERE "
                            "i.empresa_id=? AND a.tipo='EFD_CONTRIB' AND i.ind_oper='1' AND i.origem<>'C170'")
    xml_venda = meses_com("SELECT DISTINCT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND ind_oper='1'")
    xml_compra = meses_com("SELECT DISTINCT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND ind_oper='0'")
    apurados = meses_com("SELECT DISTINCT periodo FROM apuracoes WHERE empresa_id=? AND tributo IN ('PIS','COFINS')")

    meses = []
    for m in _meses_entre(ini, fim):
        d = doc.get(m) or zero()
        contrib, icms = efd["EFD_CONTRIB"].get(m), efd["EFD_ICMS_IPI"].get(m)
        faltas, conferir, falta_icms = [], [], []
        sit = "OK"
        if contrib is None and regimes.get(m) == "SIMPLES_NACIONAL":
            if m not in xml_venda:
                sit = "SEM_DADOS"
                faltas.append(dict(tipo="NOTAS_VENDA", texto="Notas de venda (XML ou planilha de itens)"))
        elif contrib is None:
            sit = "SEM_DADOS"
            faltas.append(dict(tipo="EFD_CONTRIB", texto="EFD-Contribuições"))
        else:
            if d["vendas_sem"]:
                sit = "INCOMPLETO"
                faltas.append(dict(tipo="ITENS_VENDA", texto="Produtos de " + _pl(d["vendas_sem"], "nota", "notas")
                                                             + " de venda (planilha de itens ou XML)"))
            if not d["vendas"] and m not in consolidada:
                conferir.append(dict(tipo="SEM_VENDAS", texto="A EFD-Contribuições não traz nenhuma venda"))
            if m not in apurados:
                conferir.append(dict(tipo="SEM_APURACAO", texto="EFD-Contribuições sem a apuração (M200/M600)"))
            if d["compras_sem"]:
                conferir.append(dict(tipo="COMPRAS_SEM_ITENS",
                                     texto=_pl(d["compras_sem"], "compra", "compras") + " sem os produtos na EFD-Contribuições"))
            if contrib["assinado"] == 0:
                conferir.append(dict(tipo="SEM_ASSINATURA", texto="EFD-Contribuições sem assinatura: não é a transmitida"))
        if icms is None:
            falta_icms.append(dict(tipo="EFD_ICMS_IPI", texto="EFD ICMS/IPI"))
        if m not in xml_compra:
            falta_icms.append(dict(tipo="XML_COMPRA", texto="Notas de compra (XML ou planilha de itens)"))
        meses.append(dict(periodo=m, situacao=sit, efd_contrib=contrib is not None, efd_icms=icms is not None,
                          xml_compra=m in xml_compra, simples=contrib is None and regimes.get(m) == "SIMPLES_NACIONAL",
                          vendas=d["vendas"], vendas_com_itens=d["vendas"] - d["vendas_sem"],
                          valor_sem_itens=round(d["valor_sem"], 2), consolidada=m in consolidada,
                          faltas=faltas, conferir=conferir, icms=falta_icms))

    importar = []  # o que ela precisa importar, juntado por tipo de arquivo
    for tipo, campo, nome in (("EFD_CONTRIB", "faltas", "EFD-Contribuições"),
                              ("ITENS_VENDA", "faltas", "Planilha de itens (ou XML) das notas de venda"),
                              ("NOTAS_VENDA", "faltas", "Notas de venda (XML ou planilha de itens)"),
                              ("EFD_ICMS_IPI", "icms", "EFD ICMS/IPI"),
                              ("XML_COMPRA", "icms", "Notas de compra (XML ou planilha de itens)")):
        ms = [x["periodo"] for x in meses if any(f["tipo"] == tipo for f in x[campo])]
        if ms:
            importar.append(dict(tipo=tipo, essencial=campo == "faltas", nome=nome, meses=ms, texto=_lista(ms)))

    n_fora = con.execute("SELECT count(*) n FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND periodo IS NOT NULL "
                         "AND NOT (periodo BETWEEN ? AND ?)", (empresa_id, ini, fim)).fetchone()["n"]
    n_canc = con.execute("SELECT count(*) n FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND cancelada=1 "
                         "AND periodo BETWEEN ? AND ?", (empresa_id, ini, fim)).fetchone()["n"]
    ok = sum(1 for x in meses if x["situacao"] == "OK")
    return dict(ini=ini, fim=fim, completo=ok == len(meses), total_meses=len(meses), meses_ok=ok, meses=meses,
                importar=importar, fora=dict(arquivos=fora_arquivos, notas=n_fora, canceladas=n_canc))


def aviso(conf: dict) -> str | None:
    """Frase única para a análise e os relatórios quando falta dado de PIS/COFINS no período."""
    if conf["completo"]:
        return None
    falta = "; ".join(f"{x['nome']}: {x['texto']}" for x in conf["importar"] if x["essencial"])
    return (f"DADOS INCOMPLETOS no período de {_fmt(conf['ini'])} a {_fmt(conf['fim'])}: {conf['meses_ok']} de "
            f"{conf['total_meses']} meses completos. Falta: {falta}. O valor de PIS/COFINS pode mudar quando esses "
            "arquivos forem importados.")
