"""Conferência do período escolhido para a análise: mês a mês, o que o programa tem, o que falta e o que fica de fora.

Situação de cada mês, do ponto de vista do PIS/COFINS:
- OK: tem a EFD-Contribuições e os produtos de todas as vendas que ela traz;
- INCOMPLETO: tem a EFD-Contribuições, mas há notas de venda sem os produtos (essas vendas não entram na conta);
- FORA_EFD: há venda autorizada na SEFAZ (XML ou planilha) que não está na EFD-Contribuições. Ou existe uma
  retificadora que não foi importada, ou a EFD foi entregue sem essas vendas. O imposto pode ter sido declarado na DCTF e
  pago mesmo assim: só a DCTF/DCTFWeb e o DARF do mês dizem;
- SEM_DADOS: falta a EFD-Contribuições (nada de PIS/COFINS é calculado);
- REFEITO: a EFD deixou vendas de fora (ou não foi entregue), mas a análise refaz o mês com o SPED Fiscal e as notas:
  nada a conferir. Antes da análise vale a previsão (Lucro Real com SPED Fiscal); depois, os meses de fato refeitos;
- ECD: a EFD veio sem as vendas (ou não foi entregue), mas a ECD tem o PIS/COFINS do mês: a análise refaz a apuração
  (apuração recomposta). Para pedir, falta só retificar ou entregar a EFD;
Toda diferença tem de ser explicada nota por nota, até o centavo: não há valor pequeno que se ignore.
Mês do Simples Nacional não tem EFD-Contribuições: vale ter as notas de venda (XML ou planilha).

"conferir" não impede a análise (arquivo sem assinatura, sem apuração, compra sem produtos, mês sem venda) e "icms" é o
que falta só para o ICMS e o cruzamento. Nada é apagado: o que está fora do período só não entra nos valores.
"""
from __future__ import annotations

import re

from ..rules.loader import carregar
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


def vendas_fora_da_efd(con, empresa_id: int, ini: str = "0000-00", fim: str = "9999-99") -> list[dict]:
    """Vendas autorizadas na SEFAZ (XML ou planilha) que não estão em nenhuma EFD-Contribuições, nos meses que já têm a EFD
    importada: notas, valor e o PIS/COFINS destacado nelas. Usada pela conferência do período e pelas provas do PER/DCOMP.

    Só CFOP de venda: remessa, perda e transferência não vão na EFD-Contribuições. 5.929/6.929 é a nota de uma venda que já
    saiu em cupom fiscal ou NFC-e: contaria a mesma venda duas vezes. Mês com venda consolidada (C180) não traz a chave da
    nota: não dá para comparar. Mês com cupom fiscal (ECF) compara: a NFC-e não entra no resumo do ECF."""
    base = carregar()
    cfops = sorted((base.cfops("saida_revenda") | base.cfops("saida_producao")) - {"5929", "6929"})
    na_efd = {r["chave"] for r in con.execute(
        "SELECT chave FROM notas_fiscais WHERE empresa_id=? AND origem='SPED_CONTRIB'", (empresa_id,)) if r["chave"]}
    por_total = {r["p"] for r in con.execute(
        "SELECT DISTINCT periodo p FROM itens_nota WHERE empresa_id=? AND origem IN ('C181','C185')", (empresa_id,))}
    com_efd = {r["p"] for r in con.execute(
        "SELECT substr(periodo_ini,1,7) p FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_CONTRIB'", (empresa_id,))}
    no_fiscal = {r["chave"] for r in con.execute(
        "SELECT n.chave FROM notas_fiscais n JOIN arquivos_sped a ON a.id=n.arquivo_id WHERE n.empresa_id=? "
        "AND a.tipo='EFD_ICMS_IPI' AND n.chave IS NOT NULL", (empresa_id,))}
    meses: dict[str, dict] = {}
    for r in con.execute(
            "SELECT n.periodo, n.chave, n.vl_doc, (SELECT SUM(COALESCE(i.vl_pis,0)+COALESCE(i.vl_cofins,0)) FROM itens_nota i "
            "WHERE i.nota_id=n.id) imposto FROM notas_fiscais n WHERE n.empresa_id=? AND n.origem='XML' "
            "AND n.ind_oper='1' AND n.ind_emit='0' AND COALESCE(n.cancelada,0)=0 AND n.periodo BETWEEN ? AND ? AND EXISTS "
            f"(SELECT 1 FROM itens_nota i WHERE i.nota_id=n.id AND i.cfop IN ({','.join('?' * len(cfops))}))",
            (empresa_id, ini, fim, *cfops)):
        if r["periodo"] in com_efd - por_total and r["chave"] and r["chave"] not in na_efd:
            x = meses.setdefault(r["periodo"], dict(periodo=r["periodo"], notas=0, valor=0.0, imposto=0.0,
                                                    no_fiscal=0, valor_no_fiscal=0.0, imposto_no_fiscal=0.0))
            x["notas"] += 1
            if r["chave"] in no_fiscal:  # está no SPED Fiscal do mês: a EFD-Contribuições deixou a venda de fora
                x["no_fiscal"] += 1
                x["valor_no_fiscal"] += r["vl_doc"] or 0
                x["imposto_no_fiscal"] += r["imposto"] or 0
            x["valor"] += r["vl_doc"] or 0
            x["imposto"] += r["imposto"] or 0
    return [dict(x, valor=round(x["valor"], 2), imposto=round(x["imposto"], 2), valor_no_fiscal=round(x["valor_no_fiscal"], 2),
                 imposto_no_fiscal=round(x["imposto_no_fiscal"], 2))
            for _, x in sorted(meses.items())]


def conferir_periodo(con, empresa_id: int, ini: str, fim: str, regimes: dict | None = None,
                     refeitos: set | None = None) -> dict:
    """refeitos: meses que a análise refez; None (antes da análise) usa a previsão."""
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
        "AND COALESCE(n.cancelada,0)=0 AND EXISTS (SELECT 1 FROM itens_nota i WHERE i.nota_id=n.id)",
        (empresa_id,)) if r["chave"]}
    canc_xml = {r["chave"] for r in con.execute(
        "SELECT chave FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND ind_oper='1' AND cancelada=1",
        (empresa_id,)) if r["chave"]}
    zero = lambda: dict(vendas=0, vendas_sem=0, valor_sem=0.0, compras_sem=0, canc=0, valor_canc=0.0)  # noqa: E731
    doc: dict[str, dict] = {}
    for r in con.execute(
            "SELECT substr(a.periodo_ini,1,7) periodo, n.chave, n.modelo, n.ind_oper, n.vl_doc, "
            "EXISTS (SELECT 1 FROM itens_nota i WHERE i.nota_id=n.id) itens FROM notas_fiscais n "
            "JOIN arquivos_sped a ON a.id=n.arquivo_id "  # mês da EFD, não o da nota: é o da apuração
            "WHERE n.empresa_id=? AND n.origem='SPED_CONTRIB' AND COALESCE(n.cancelada,0)=0 AND substr(a.periodo_ini,1,7) "
            "BETWEEN ? AND ?",
            (empresa_id, ini, fim)):
        d = doc.setdefault(r["periodo"], zero())
        if r["ind_oper"] == "1":
            d["vendas"] += 1
            if not r["itens"] and r["chave"] in canc_xml:
                d["canc"] += 1  # cancelada na SEFAZ e declarada na EFD como válida: não falta planilha
                d["valor_canc"] += r["vl_doc"] or 0
            elif not r["itens"] and r["chave"] not in com_xml:
                d["vendas_sem"] += 1
                d["valor_sem"] += r["vl_doc"] or 0
        elif not r["itens"] and r["modelo"] in ("01", "55"):
            d["compras_sem"] += 1

    meses_com = lambda sql: {r[0] for r in q(sql) if r[0]}  # noqa: E731
    # vendas sem nota individual na EFD: consolidadas por produto (C181) ou cupom fiscal (C481/C491)
    consolidada = meses_com("SELECT DISTINCT i.periodo FROM itens_nota i JOIN arquivos_sped a ON a.id=i.arquivo_id WHERE "
                            "i.empresa_id=? AND a.tipo='EFD_CONTRIB' AND i.ind_oper='1' AND i.origem<>'C170'")
    xml_venda = meses_com("SELECT DISTINCT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND ind_oper='1'")
    xml_compra = meses_com("SELECT DISTINCT periodo FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND ind_oper='0' "
                           "AND ind_emit='1'")
    fora_lista = {x["periodo"]: x for x in vendas_fora_da_efd(con, empresa_id, ini, fim)}
    nao_declaradas = {p: (x["notas"], x["valor"]) for p, x in fora_lista.items()}
    apurados = meses_com("SELECT DISTINCT periodo FROM apuracoes WHERE empresa_id=? AND tributo IN ('PIS','COFINS')")
    com_ecd = meses_com("SELECT DISTINCT periodo FROM ecd_pis_cofins WHERE empresa_id=?")
    conferidos = {r["periodo"]: r for r in con.execute(
        "SELECT periodo, obs, usuario, em FROM periodo_conferido WHERE empresa_id=?", (empresa_id,))}

    meses = []
    for m in _meses_entre(ini, fim):
        d = doc.get(m) or zero()
        contrib, icms = efd["EFD_CONTRIB"].get(m), efd["EFD_ICMS_IPI"].get(m)
        faltas, conferir, falta_icms = [], [], []
        sit, fora_efd, valor_fora = "OK", 0, 0.0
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
            if m in nao_declaradas:
                fora_efd, valor_fora = nao_declaradas[m]
                if sit == "OK":
                    sit = "CONFERIDO" if m in conferidos else "FORA_EFD"
            if not d["vendas"] and not fora_efd and m not in consolidada:
                conferir.append(dict(tipo="SEM_VENDAS", texto="A EFD-Contribuições não traz nenhuma venda"))
            if m not in apurados:
                conferir.append(dict(tipo="SEM_APURACAO", texto="EFD-Contribuições sem a apuração (M200/M600)"))
            if d["compras_sem"]:
                conferir.append(dict(tipo="COMPRAS_SEM_ITENS",
                                     texto=_pl(d["compras_sem"], "compra", "compras") + " sem os produtos na EFD-Contribuições"))
            if d["canc"]:
                v = f"{d['valor_canc']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
                conferir.append(dict(tipo="CANCELADA_NA_EFD", texto="Nota cancelada na SEFAZ e declarada na EFD como "
                                     "válida: retificar a EFD (" + _pl(d["canc"], "nota", "notas") + f", R$ {v})"))
            if contrib["assinado"] == 0:
                conferir.append(dict(tipo="SEM_ASSINATURA", texto="EFD-Contribuições sem assinatura: não é a transmitida"))
        # mês resolvido pela ECD: a EFD veio sem as vendas (ou não foi entregue) e a contabilidade (ECD) tem o PIS/COFINS
        # do mês; a análise refaz a apuração (apuração recomposta). Falta só retificar/entregar a EFD para pedir.
        sem_vendas_efd = contrib is not None and not d["vendas"] and m not in consolidada and fora_efd
        if m in com_ecd and regimes.get(m) != "SIMPLES_NACIONAL" and (sem_vendas_efd or contrib is None) \
                and sit in ("FORA_EFD", "SEM_DADOS", "CONFERIDO"):
            sit = "ECD"
            faltas = [f for f in faltas if f["tipo"] != "EFD_CONTRIB"]
            conferir.append(dict(tipo="ENTREGAR_EFD" if contrib is None else "RETIFICAR_EFD",
                                 texto="EFD-Contribuições não entregue: entregar (o cálculo usou a ECD)" if contrib is None
                                 else "EFD-Contribuições sem as vendas: retificar (o cálculo usou a ECD)"))
        refeito = m in refeitos if refeitos is not None else (
            sit in ("FORA_EFD", "CONFERIDO") and icms is not None and regimes.get(m) in ("LUCRO_REAL", "MISTO"))
        if refeito:
            if sit != "INCOMPLETO":   # sem os produtos de uma venda, o valor ainda pode mudar: continua faltando
                sit = "REFEITO"
                faltas = []
            conferir = [x for x in conferir if x["tipo"] == "SEM_ASSINATURA"]
        if icms is None:
            falta_icms.append(dict(tipo="EFD_ICMS_IPI", texto="EFD ICMS/IPI"))
        if m not in xml_compra:
            falta_icms.append(dict(tipo="XML_COMPRA", texto="Notas de compra (XML ou planilha de itens)"))
        meses.append(dict(periodo=m, situacao=sit, efd_contrib=contrib is not None, efd_icms=icms is not None,
                          xml_compra=m in xml_compra, simples=contrib is None and regimes.get(m) == "SIMPLES_NACIONAL",
                          vendas=d["vendas"], vendas_com_itens=d["vendas"] - d["vendas_sem"],
                          valor_sem_itens=round(d["valor_sem"], 2), consolidada=m in consolidada,
                          refeito=refeito, fora_efd=fora_efd, valor_fora_efd=round(valor_fora, 2),
                          conferido=dict(conferidos[m]) if m in conferidos else None, ecd=m in com_ecd,
                          fora_no_fiscal=fora_lista.get(m, {}).get("no_fiscal", 0),
                          valor_fora_no_fiscal=fora_lista.get(m, {}).get("valor_no_fiscal", 0.0),
                          canceladas_na_efd=d["canc"], valor_canceladas_na_efd=round(d["valor_canc"], 2),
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
    ok = sum(1 for x in meses if x["situacao"] in ("OK", "ECD", "REFEITO"))
    conf = [x for x in meses if x["situacao"] == "CONFERIDO"]
    nd = sorted((x for x in meses if x["fora_efd"] and not x["refeito"] and x["situacao"] not in ("CONFERIDO", "ECD")),
                key=lambda x: -x["valor_fora_efd"])
    nao_decl = dict(meses=sorted(x["periodo"] for x in nd), notas=sum(x["fora_efd"] for x in nd),
                    valor=round(sum(x["valor_fora_efd"] for x in nd), 2),
                    por_mes=[dict(periodo=x["periodo"], notas=x["fora_efd"], valor=x["valor_fora_efd"],
                                  no_fiscal=fora_lista.get(x["periodo"], {}).get("no_fiscal", 0),
                                  valor_no_fiscal=fora_lista.get(x["periodo"], {}).get("valor_no_fiscal", 0.0)) for x in nd])
    return dict(ini=ini, fim=fim, completo=ok == len(meses), total_meses=len(meses), meses_ok=ok, meses=meses,
                conferidos=[dict(periodo=x["periodo"], notas=x["fora_efd"], valor=x["valor_fora_efd"],
                                 obs=x["conferido"]["obs"]) for x in conf],
                importar=importar, nao_declaradas=nao_decl,
                pela_ecd=[x["periodo"] for x in meses if x["situacao"] == "ECD"], fora=dict(arquivos=fora_arquivos, notas=n_fora, canceladas=n_canc))


def aviso(conf: dict) -> str | None:
    """Frase única para a análise e os relatórios quando falta dado de PIS/COFINS no período."""
    if conf["completo"]:
        return None
    falta = "; ".join(f"{x['nome']}: {x['texto']}" for x in conf["importar"] if x["essencial"])
    out = (f"DADOS INCOMPLETOS no período de {_fmt(conf['ini'])} a {_fmt(conf['fim'])}: {conf['meses_ok']} de "
           f"{conf['total_meses']} meses completos.")
    if falta:
        out += f" Falta importar: {falta}. O valor de PIS/COFINS pode mudar quando esses arquivos forem importados."
    nd = conf["nao_declaradas"]
    for c in conf.get("conferidos") or []:
        out += f" {_fmt(c['periodo'])}: vendas fora da EFD conferidas ({c['obs']})."
    if nd["notas"]:
        valor = f"{nd['valor']:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
        out += (f" Em {_lista(nd['meses'])} há {_pl(nd['notas'], 'nota', 'notas')} de venda (R$ {valor}) autorizadas na SEFAZ "
                "fora da EFD-Contribuições, que o programa não conseguiu incluir: importe a retificadora ou o SPED Fiscal do "
                "mês.")
    return out
