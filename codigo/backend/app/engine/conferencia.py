"""Conferência dos totais do mês: EFD ICMS/IPI x notas autorizadas no SEFAZ (XML ou planilha de itens do DF-e).

Saídas: os totais do SPED e do SEFAZ têm de bater (valor, base, ICMS e ICMS-ST, por modelo).
Entradas: raramente batem 100%, porque a nota entra no mês em que a mercadoria chega. A diferença é decomposta:
  SEFAZ (emitidas no mês) - emitidas no mês e lançadas em outro mês - emitidas no mês e não lançadas
  + lançadas no mês e emitidas antes + lançadas no mês sem nota no SEFAZ + diferença de valor nas notas lançadas
  = SPED (lançadas no mês). A conta fecha por construção: o que sobra é explicado nota a nota.
ICMS esperado pelo SEFAZ: débitos = ICMS destacado nas saídas; créditos = crédito lançado limitado ao destacado
(fornecedor do Simples: vCredICMSSN). A diferença para o E110 é o que o fisco pode cobrar.
"""
from __future__ import annotations

import calendar
from . import cruzamento as cz

CANCELADA = cz.CANCELADA_SPED
CAMPOS = ("vl", "bc", "icms", "st")
MODELO = {"55": "NF-e", "65": "NFC-e"}
TOL = 0.05


def _zero():
    return dict(n=0, vl=0.0, bc=0.0, icms=0.0, st=0.0)


def _soma(t, v, sinal=1):
    t["n"] += sinal
    for k in CAMPOS:
        t[k] += sinal * (v.get(k) or 0.0)


def _r(t):
    return {k: (round(v, 2) if isinstance(v, float) else v) for k, v in t.items()}


def _valores_sped(con, ids):
    out = {}
    for i in range(0, len(ids), 900):
        lote = ids[i:i + 900]
        for r in con.execute(f"SELECT nota_id, sum(vl_bc_icms) bc, sum(vl_icms) icms, sum(vl_icms_st) st FROM "
                             f"analitico_icms WHERE nota_id IN ({','.join('?' * len(lote))}) GROUP BY nota_id", lote):
            out[r["nota_id"]] = dict(bc=r["bc"] or 0.0, icms=r["icms"] or 0.0, st=r["st"] or 0.0)
    return out


def _valores_xml(con, empresa_id):
    out = {}
    for r in con.execute("SELECT nota_id, cst_icms, vl_bc_icms, vl_icms, vl_icms_st FROM itens_nota WHERE empresa_id=? "
                         "AND origem='XML'", (empresa_id,)):
        t = out.setdefault(r["nota_id"], dict(bc=0.0, icms=0.0, st=0.0))
        t["bc"] += r["vl_bc_icms"] or 0.0
        t["icms"] += r["vl_icms"] or 0.0
        if cz._st_da_operacao(r["cst_icms"]):
            t["st"] += r["vl_icms_st"] or 0.0
    return out


def conferir(con, empresa_id: int, periodo: str) -> dict:
    q = lambda sql, *a: [dict(r) for r in con.execute(sql, a)]  # noqa: E731
    arq = q("SELECT id, substr(periodo_ini,1,7) p, assinado FROM arquivos_sped WHERE empresa_id=? AND "
            "tipo='EFD_ICMS_IPI'", empresa_id)
    meses_sped = {a["p"] for a in arq}
    if periodo not in meses_sped:
        return dict(periodo=periodo, avisos=[f"Importe a EFD ICMS/IPI de {periodo[5:]}/{periodo[:4]}."], saidas=None,
                    entradas=None, apuracao=None)
    id_arq = next(a["id"] for a in arq if a["p"] == periodo)
    mes_de_arq = {a["id"]: a["p"] for a in arq}

    sped_todas = q("SELECT id, arquivo_id, chave, modelo, numero, data, ind_oper, ind_emit, cnpj_part, cod_sit, vl_doc "
                   "FROM notas_fiscais WHERE empresa_id=? AND origem='SPED_ICMS'", empresa_id)
    lancada_em = {}  # chave -> mês do SPED em que foi lançada (válida)
    for n in sped_todas:
        if n["chave"] and (n["cod_sit"] or "00") not in CANCELADA:
            lancada_em.setdefault(n["chave"], mes_de_arq.get(n["arquivo_id"]))
    sped = [n for n in sped_todas if n["arquivo_id"] == id_arq and (n["cod_sit"] or "00") not in CANCELADA]
    vs = _valores_sped(con, [n["id"] for n in sped])
    for n in sped:
        n.update(vs.get(n["id"], dict(bc=0.0, icms=0.0, st=0.0)), vl=n["vl_doc"] or 0.0)

    xml_todas = q("SELECT id, chave, modelo, numero, data, periodo, ind_oper, ind_emit, cnpj_part, crt_emit, cancelada, "
                  "vl_doc, vl_cred_sn, cnpj_estab FROM notas_fiscais WHERE empresa_id=? AND origem='XML'", empresa_id)
    estab = {r[0] for r in con.execute("SELECT DISTINCT cnpj_estab FROM notas_fiscais WHERE arquivo_id=? AND "
                                       "cnpj_estab IS NOT NULL", (id_arq,))}
    if estab:  # só notas do SEFAZ do mesmo CNPJ do SPED
        xml_todas = [x for x in xml_todas if not x["cnpj_estab"] or x["cnpj_estab"] in estab]
    vx = _valores_xml(con, empresa_id)
    entrada_emitente = {r["nota_id"] for r in con.execute(
        "SELECT nota_id FROM itens_nota WHERE empresa_id=? AND origem='XML' GROUP BY nota_id HAVING "
        "min(substr(cfop,1,1)) IN ('1','2','3') AND max(substr(cfop,1,1)) IN ('1','2','3')", (empresa_id,))}
    xml_por_chave = {}
    for x in xml_todas:
        x.update(vx.get(x["id"], dict(bc=0.0, icms=0.0, st=0.0)), vl=x["vl_doc"] or 0.0)
        simples = (x["crt_emit"] or "") in ("1", "2", "4") and x["ind_emit"] == "1"
        if simples:  # crédito permitido do fornecedor do Simples
            x["icms"] = x["vl_cred_sn"] or 0.0
        if x["id"] in entrada_emitente and x["ind_emit"] == "1":
            x["ind_oper"] = "1"  # nota do emitente com CFOP de entrada: para a empresa é saída
        xml_por_chave[x["chave"]] = x

    avisos = []
    ultimo = f"{periodo}-{calendar.monthrange(int(periodo[:4]), int(periodo[5:]))[1]:02d}"
    prox = f"{int(periodo[:4]) + (periodo[5:] == '12')}-{int(periodo[5:]) % 12 + 1:02d}"
    if not any(a["assinado"] for a in arq if a["id"] == id_arq):
        avisos.append("EFD ICMS/IPI sem assinatura digital (arquivo do sistema, ainda não transmitido).")

    entradas_sped = {n["chave"] for n in sped if n["ind_oper"] == "0"}
    resultado = {}
    for oper, nome in (("1", "saidas"), ("0", "entradas")):
        modelos = sorted({n["modelo"] for n in sped if n["ind_oper"] == oper} |
                         {x["modelo"] for x in xml_todas if x["ind_oper"] == oper and x["periodo"] == periodo})
        linhas, grupos = [], []
        for mod in modelos:
            a = [x for x in xml_todas if x["ind_oper"] == oper and x["modelo"] == mod and x["periodo"] == periodo
                 and not x["cancelada"]]
            b = [n for n in sped if n["ind_oper"] == oper and n["modelo"] == mod]
            tot_b = _zero()
            for n in b:
                _soma(tot_b, n)
            tem_sefaz = any(x["modelo"] == mod and x["periodo"] == periodo for x in xml_todas)
            if not tem_sefaz:
                linhas.append(dict(modelo=MODELO.get(mod, mod), sefaz=None, sped=_r(tot_b), dif=None, bate=None))
                avisos.append(f"{'Saídas' if oper == '1' else 'Entradas'} em {MODELO.get(mod, 'modelo ' + mod)}: não há "
                              f"XML/planilha do SEFAZ de {periodo[5:]}/{periodo[:4]} importada; só o total do SPED aparece.")
                continue
            tot_a = _zero()
            for x in a:
                _soma(tot_a, x)
            chaves_b = {n["chave"]: n for n in b if n["chave"]}
            buckets = {k: dict(titulo=t, total=_zero(), notas=[]) for k, t in (
                ("divergente", "Lançadas no mês com valor diferente do documento (SPED - SEFAZ)"),
                ("outro_mes", "Emitidas no mês e lançadas no SPED de outro mês"),
                ("nao_lancada", "Emitidas no mês e não lançadas em nenhum SPED importado"),
                ("do_fornecedor", "Notas de entrada emitidas pelo fornecedor (devolução, recusa ou venda desfeita), não são "
                                  "vendas da empresa"),
                ("emitida_antes", "Lançadas no mês e emitidas em outro mês"),
                ("sem_sefaz", "Lançadas no mês sem nota no SEFAZ (XML/planilha)"),
            )}

            def nota(bk, n, v, sinal, extra=""):
                _soma(buckets[bk]["total"], v, sinal)
                buckets[bk]["notas"].append(dict(numero=cz._num(n["numero"]), data=n["data"], chave=n["chave"],
                                                 participante=n["cnpj_part"], vl=round(sinal * v["vl"], 2),
                                                 icms=round(sinal * v["icms"], 2), st=round(sinal * v["st"], 2),
                                                 detalhe=extra))
            for x in a:
                n = chaves_b.get(x["chave"])
                if n is None:
                    mes = lancada_em.get(x["chave"])
                    if mes and mes != periodo:
                        nota("outro_mes", x, x, -1, f"Lançada em {mes[5:]}/{mes[:4]} (entrada)")
                    elif oper == "1" and x["ind_emit"] == "1":
                        nota("do_fornecedor", x, x, -1, "Já está no SPED como entrada: confira, porque o crédito pode estar em "
                             "dobro. Resolva no Validar SPED." if x["chave"] in entradas_sped else
                             "Só vai como saída se a compra original foi lançada com crédito. Resolva no Validar SPED.")
                    else:
                        det = ""
                        if oper == "0" and x["data"] and x["data"] > f"{ultimo[:8]}{int(ultimo[8:]) - 5:02d}":
                            det = (f"Emitida no fim do mês e fora do SPED de {prox[5:]}/{prox[:4]}: a correção daquele mês "
                                   "lança a nota" if prox in meses_sped else
                                   f"Emitida no fim do mês: confira no SPED de {prox[5:]}/{prox[:4]} (não importado)")
                        nota("nao_lancada", x, x, -1, det)
                else:
                    d = {k: (n[k] or 0.0) - (x[k] or 0.0) for k in CAMPOS}
                    if any(abs(v) > 0.005 for v in d.values()):
                        _soma(buckets["divergente"]["total"], d)
                        buckets["divergente"]["notas"].append(dict(
                            numero=cz._num(n["numero"]), data=n["data"], chave=n["chave"], participante=n["cnpj_part"],
                            vl=round(d["vl"], 2), icms=round(d["icms"], 2), st=round(d["st"], 2),
                            detalhe=f"SPED {n['vl']:.2f} x SEFAZ {x['vl']:.2f}; ICMS {n['icms']:.2f} x {x['icms']:.2f}"))
            chaves_a = {x["chave"] for x in a}
            for n in b:
                if n["chave"] in chaves_a:
                    continue
                if (n["data"] or "")[:7] != periodo:
                    nota("emitida_antes", n, n, 1, f"Emitida em {n['data'][8:10]}/{n['data'][5:7]}/{n['data'][:4]}"
                         if n["data"] else "")
                else:
                    x = xml_por_chave.get(n["chave"])
                    nota("sem_sefaz", n, n, 1, "Nota cancelada no SEFAZ" if x and x["cancelada"] else "")
            dif = {k: round(tot_b[k] - tot_a[k], 2) for k in ("n",) + CAMPOS}
            bate = all(abs(dif[k]) <= TOL for k in CAMPOS)
            linhas.append(dict(modelo=MODELO.get(mod, mod), sefaz=_r(tot_a), sped=_r(tot_b), dif=dif, bate=bate))
            for bk in buckets.values():
                bk["total"] = _r(bk["total"])
                bk["total"]["n"] = len(bk["notas"])
                bk["notas"].sort(key=lambda z: -abs(z["vl"]))
            grupos.append(dict(modelo=MODELO.get(mod, mod), itens=[dict(codigo=k, **v) for k, v in buckets.items()
                                                                     if v["notas"]]))
        resultado[nome] = dict(linhas=linhas, composicao=grupos)

    resultado["apuracao"] = _apuracao(con, empresa_id, periodo, sped, xml_por_chave)
    return dict(periodo=periodo, avisos=avisos, **resultado)


def _credito_acima(con, n, x) -> float:
    """Crédito lançado acima do destacado, item a item (C170 x item do XML); sem itens ou fornecedor do Simples,
    pela nota."""
    simples = (x["crt_emit"] or "") in ("1", "2", "4")
    if not simples:
        s = {cz._nitem(r["num_item"]): r["vl_icms"] or 0.0 for r in con.execute(
            "SELECT num_item, vl_icms FROM itens_nota WHERE nota_id=? AND origem='C170'", (n["id"],))}
        d = {cz._nitem(r["num_item"]): r["vl_icms"] or 0.0 for r in con.execute(
            "SELECT num_item, vl_icms FROM itens_nota WHERE nota_id=?", (x["id"],))}
        if s and d:
            return sum(max(0.0, v - d.get(k, 0.0)) for k, v in s.items())
    return max(0.0, (n["icms"] or 0.0) - (x["icms"] or 0.0))


def _apuracao(con, empresa_id, periodo, sped, xml_por_chave):
    """ICMS a recolher no SPED x o que o SEFAZ espera pelos documentos."""
    e = con.execute("SELECT debitos, creditos, valor_recolher, saldo_credor FROM apuracoes WHERE empresa_id=? AND "
                    "periodo=? AND tributo='ICMS'", (empresa_id, periodo)).fetchone()
    deb_sped = sum(n["icms"] for n in sped if n["ind_oper"] == "1")
    cred_sped = sum(n["icms"] for n in sped if n["ind_oper"] == "0")
    deb_sefaz = cred_sefaz = 0.0
    sem_xml_deb = sem_xml_cred = 0.0
    glosa = 0.0
    for n in sped:
        x = xml_por_chave.get(n["chave"])
        if n["ind_oper"] == "1":
            if x is not None and not x["cancelada"]:
                deb_sefaz += x["icms"]
            else:  # sem XML (NFC-e não importada ou nota fora da planilha): vale o débito do SPED
                deb_sefaz += n["icms"]
                sem_xml_deb += n["icms"]
        else:
            if x is not None and not x["cancelada"]:
                acima = _credito_acima(con, n, x)
                glosa += acima
                cred_sefaz += n["icms"] - acima
            else:
                cred_sefaz += n["icms"]
                sem_xml_cred += n["icms"]
    # saídas autorizadas no mês que não estão no SPED: o SEFAZ espera o débito delas
    lancadas = {n["chave"] for n in sped}
    falta_deb = sum(x["icms"] for x in xml_por_chave.values() if x["ind_oper"] == "1"
                    and x["periodo"] == periodo and not x["cancelada"] and x["chave"] not in lancadas)
    deb_sefaz += falta_deb
    out = dict(
        sped=dict(debitos_documentos=round(deb_sped, 2), creditos_documentos=round(cred_sped, 2),
                  e110_debitos=round(e["debitos"], 2) if e else None, e110_creditos=round(e["creditos"], 2) if e else None,
                  recolher=round(e["valor_recolher"], 2) if e else None,
                  saldo_credor=round(e["saldo_credor"], 2) if e else None),
        sefaz=dict(debitos=round(deb_sefaz, 2), creditos=round(cred_sefaz, 2)),
        credito_acima_destacado=round(glosa, 2), debito_saidas_nao_lancadas=round(falta_deb, 2),
        sem_xml=dict(debitos=round(sem_xml_deb, 2), creditos=round(sem_xml_cred, 2)),
    )
    if e:
        # parte do SPED como está (ajustes, saldo credor anterior, deduções e outros registros ficam iguais) e troca
        # o ICMS dos documentos pelo que o SEFAZ espera
        saldo = ((e["valor_recolher"] or 0.0) - (e["saldo_credor"] or 0.0)) + (deb_sefaz - deb_sped) \
            - (cred_sefaz - cred_sped)
        out["sefaz"]["recolher"] = round(max(saldo, 0.0), 2)
        out["sefaz"]["saldo_credor"] = round(max(-saldo, 0.0), 2)
        out["diferenca_recolher"] = round((e["valor_recolher"] or 0.0) - out["sefaz"]["recolher"], 2)  # SPED − SEFAZ
    return out


def _c(x: str) -> str:
    return f"{x[:2]}.{x[2:5]}.{x[5:8]}/{x[8:12]}-{x[12:]}" if x and len(x) == 14 else (x or "")


def fontes(con, empresa_id: int, periodo: str) -> dict:
    """Quais arquivos entram no cruzamento do mês, de qual CNPJ e de que datas, com os alertas de cliente ou mês
    trocado e de período incompleto."""
    e = con.execute("SELECT nome, cnpj FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    nome_mes = f"{periodo[5:]}/{periodo[:4]}"
    sped = []
    for a in con.execute("SELECT id, tipo, nome, cnpj, periodo_ini, periodo_fim, assinado, importado_em FROM arquivos_sped "
                         "WHERE empresa_id=? AND tipo IN ('EFD_ICMS_IPI','EFD_CONTRIB') AND substr(periodo_ini,1,7)=?",
                         (empresa_id, periodo)):
        n = con.execute("SELECT count(*) FROM notas_fiscais WHERE arquivo_id=?", (a["id"],)).fetchone()[0]
        estab = [r[0] for r in con.execute("SELECT DISTINCT cnpj_estab FROM notas_fiscais WHERE arquivo_id=? AND "
                                           "cnpj_estab IS NOT NULL", (a["id"],))]
        sped.append(dict(tipo="EFD ICMS/IPI" if a["tipo"] == "EFD_ICMS_IPI" else "EFD-Contribuições", nome=a["nome"],
                         cnpj=a["cnpj"] or (estab[0] if len(estab) == 1 else e["cnpj"]), estabelecimentos=estab,
                         inicio=a["periodo_ini"], fim=a["periodo_fim"], assinado=bool(a["assinado"]), notas=n,
                         importado_em=a["importado_em"]))
    cnpjs_sped = {s["cnpj"] for s in sped} | {c for s in sped for c in s["estabelecimentos"]}
    sefaz = []
    for r in con.execute(
            "SELECT a.nome arquivo, n.modelo, n.ind_oper, n.cnpj_estab, count(*) qtd, min(n.data) ini, max(n.data) fim, "
            "sum(n.cancelada) canceladas FROM notas_fiscais n JOIN arquivos_sped a ON a.id=n.arquivo_id WHERE "
            "n.empresa_id=? AND n.origem='XML' AND substr(n.data,1,7)=? GROUP BY 1,2,3,4 ORDER BY 3 DESC, 2",
            (empresa_id, periodo)):
        ok = not r["cnpj_estab"] or not cnpjs_sped or r["cnpj_estab"] in cnpjs_sped
        sefaz.append(dict(arquivo=r["arquivo"], modelo=MODELO.get(r["modelo"], r["modelo"]),
                          operacao="Saídas" if r["ind_oper"] == "1" else "Entradas", cnpj=r["cnpj_estab"] or "",
                          notas=r["qtd"], canceladas=r["canceladas"] or 0, inicio=r["ini"], fim=r["fim"], mesmo_cnpj=ok))
    checks = []
    icms = [s for s in sped if s["tipo"] == "EFD ICMS/IPI"]
    if not icms:
        checks.append(dict(ok=False, texto=f"Não há EFD ICMS/IPI de {nome_mes} importada."))
    else:
        s = icms[0]
        checks.append(dict(ok=True, texto=f"EFD ICMS/IPI de {nome_mes} ({s['nome']}), CNPJ {_c(s['cnpj'])}, de "
                                          f"{s['inicio'][8:10]}/{s['inicio'][5:7]} a {s['fim'][8:10]}/{s['fim'][5:7]}."))
        if s["cnpj"][:8] != (e["cnpj"] or "")[:8]:
            checks.append(dict(ok=False, texto=f"O SPED é do CNPJ {_c(s['cnpj'])}, que não é deste cliente ({_c(e['cnpj'])})."))
    if not sefaz:
        checks.append(dict(ok=False, texto=f"Não há notas do SEFAZ (XML ou planilha) emitidas em {nome_mes}."))
    fora = [g for g in sefaz if not g["mesmo_cnpj"]]
    if fora:
        checks.append(dict(ok=False, texto="Notas do SEFAZ de outro estabelecimento (CNPJ "
                                           f"{', '.join(sorted({_c(g['cnpj']) for g in fora}))}): ficam fora do cruzamento."))
    elif sefaz and cnpjs_sped:
        checks.append(dict(ok=True, texto="Todas as notas do SEFAZ são do mesmo CNPJ do SPED "
                                          f"({', '.join(sorted(_c(x) for x in cnpjs_sped))})."))
    # cobertura: o arquivo do SEFAZ pega o mês inteiro?
    ult = calendar.monthrange(int(periodo[:4]), int(periodo[5:]))[1]
    grupos = {}
    for g in sefaz:
        if g["mesmo_cnpj"]:
            k = (g["modelo"], g["operacao"])
            a, b = grupos.get(k, (g["inicio"], g["fim"]))
            grupos[k] = (min(a, g["inicio"]), max(b, g["fim"]))
    for (mod, op), (a, b) in sorted(grupos.items()):
        if int(a[8:10]) > 3 or int(b[8:10]) < ult - 3:
            checks.append(dict(ok=False, texto=f"{mod} {op.lower()} do SEFAZ vão só de {a[8:10]}/{a[5:7]} a "
                                               f"{b[8:10]}/{b[5:7]}: confira se o arquivo pega o mês inteiro."))
        else:
            checks.append(dict(ok=True, texto=f"{mod} {op.lower()} do SEFAZ de {a[8:10]}/{a[5:7]} a {b[8:10]}/{b[5:7]}."))
    if icms:
        for mod, op, cod_mod, ind in (("NF-e", "Saídas", "55", "1"), ("NF-e", "Entradas", "55", "0"),
                                      ("NFC-e", "Saídas", "65", "1")):
            tem_sped = con.execute("SELECT 1 FROM notas_fiscais n JOIN arquivos_sped a ON a.id=n.arquivo_id WHERE "
                                   "n.empresa_id=? AND a.tipo='EFD_ICMS_IPI' AND substr(a.periodo_ini,1,7)=? AND "
                                   "n.modelo=? AND n.ind_oper=? LIMIT 1", (empresa_id, periodo, cod_mod, ind)).fetchone()
            if tem_sped and (mod, op) not in grupos:
                checks.append(dict(ok=False, texto=f"O SPED tem {mod} de {op.lower()}, mas não há {mod} de "
                                                   f"{op.lower()} do SEFAZ importada deste mês: elas não são cruzadas."))
    return dict(cliente=e["nome"], cnpj=e["cnpj"], periodo=periodo, sped=sped, sefaz=sefaz, checks=checks,
                tudo_ok=all(c["ok"] for c in checks))
