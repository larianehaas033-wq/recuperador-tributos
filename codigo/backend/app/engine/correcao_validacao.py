"""Correção automática dos erros apontados pelo pré-validador (validador_sped.py), pelo Guia Prático da EFD ICMS/IPI.

Corrige só o que tem resposta única pela regra ou pelos documentos (XML/planilha do SEFAZ importados):
- formato de número e de data; quantidade de campos (campos vazios a mais ou a menos no fim); versão do leiaute;
- cadastros: repetidos iguais saem; o que falta é criado (0150 pelo XML do participante, 0190, 0200 pelos dados
  do item, 0400, 0450 pelo texto do C110); o que não é usado sai; NCM/CEST/código de barras com ponto ou inválidos;
  município do participante pelo XML;
- nota: cancelada só com os campos permitidos e sem filhos; NFC-e sem participante; participante pelo CNPJ da
  chave; modelo/série/número pela chave; chave que falta pelo XML da própria empresa; data de entrada que falta ou
  é anterior à emissão; indicadores fora da tabela; itens com número repetido; CFOP de saída numa entrada (espelho);
  CFOP trocado de UF (5.xxx/6.xxx e 1.xxx/2.xxx pela UF do participante), com aviso de CC-e e de alíquota;
  CST em 2 ou 4 dígitos; saída com CST 30/40/41/50/60 com ICMS;
- somas: C190 refeito pelos C170 (grupos que não mudaram ficam iguais), VL_RED_BC, totais do C100, VL_MERC;
- apuração: E110 pela diferença dos documentos e pelos E111, saldo e ICMS a recolher; E116 acompanha;
- contagens: 990, 9900, 9990 e 9999 (sempre por último).

O que não tem resposta única (fator de conversão de unidade, data em outro mês, CNPJ sem nota que mostre o certo,
nota repetida com conteúdo diferente) fica no relatório como "corrigir no sistema".
"""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from . import credito_simples
from .validador_sped import (SIT_FORA_DEBITOS, campos_leiaute, CANC, CAMPOS, COD_UF, DATAS, DOCS_ICMS, MODELOS_C100, MODELOS_FILHO, NUMERICOS, PAI,
                             cest_existe, cod_rec_ok, nfe_propria_com_itens,
                             VERSAO_ANO, campos, chave_ok,
                             cnpj_ok, cpf_ok, cst_ok, data, documentos, g, gravar_sped, ler, municipios, num, validar_linhas)

TOL = 0.011
CST_ENTRADA_ZERO = ("30", "40", "41", "50", "60")
CSOSN = {"101", "102", "103", "201", "202", "203", "300", "400", "500", "900"}
# CFOP sem par do outro lado (Tabela de CFOP, Convênio s/n.º 1970): só existe interno ou só interestadual, ou o par
# não é a simples troca do 1º dígito. Esses não são trocados sozinhos.
CFOP_SEM_PAR = {"6107", "6108", "6404", "5405", "5601", "5602", "5603", "5605", "5606", "5926", "5927", "5928",
                "1601", "1602", "1603", "1604", "1605", "1926"}
ALIQ_INTERESTADUAL = (4.0, 7.0, 12.0)
CST_TRIBUTADO = ("00", "10", "20", "51", "70", "90")


def fv(v: float, dec: int = 2) -> str:
    return f"{v:.{dec}f}".replace(".", ",")


def _s(r: list, n: int, v) -> None:
    while len(r) < n:
        r.append("")
    r[n - 1] = "" if v is None else str(v)


ROTULOS_APURACAO = [("Total de débitos (saídas + ajustes)", "debitos"), ("Total de créditos (entradas + ajustes)", "creditos"),
                    ("Saldo credor do mês anterior", "saldo_credor_anterior"), ("Deduções", "deducoes"),
                    ("ICMS a recolher", "a_recolher"), ("Saldo credor para o mês seguinte", "saldo_credor_transportar"),
                    ("Débitos especiais", "debitos_especiais")]


def resumo_apuracao(L: list[list[str]]) -> dict:
    """Apuração do ICMS do arquivo, para a tela: E110 (débitos, créditos, saldo credor anterior, deduções, ICMS a
    recolher, saldo credor a transportar), as guias do E116, e o ST (E210/E250) e o DIFAL/FCP (E316) por UF."""
    e110 = next((r for r in L if r[0] == "E110"), None)
    v = {k: num(g(e110, k)) for k in range(2, 16)} if e110 else {}
    icms = dict(debitos=round(sum(v.get(k, 0) for k in (2, 3, 4, 5)), 2),
                creditos=round(sum(v.get(k, 0) for k in (6, 7, 8, 9)), 2),
                saldo_credor_anterior=v.get(10, 0.0), deducoes=v.get(12, 0.0), a_recolher=v.get(13, 0.0),
                saldo_credor_transportar=v.get(14, 0.0), debitos_especiais=v.get(15, 0.0)) if e110 else None
    guias = [dict(tipo="ICMS", uf="", cod_rec=g(r, 5), vencimento=g(r, 4), valor=num(g(r, 3))) for r in L if r[0] == "E116"]
    uf = ""
    for r in L:
        if r[0] in ("E200", "E300"):
            uf = g(r, 2)
        elif r[0] == "E250":
            guias.append(dict(tipo="ICMS-ST", uf=uf, cod_rec=g(r, 5), vencimento=g(r, 4), valor=num(g(r, 3))))
        elif r[0] == "E316":
            guias.append(dict(tipo="DIFAL/FCP", uf=uf, cod_rec=g(r, 5), vencimento=g(r, 4), valor=num(g(r, 3))))
    return dict(icms=icms, guias=guias, total_guias=round(sum(x["valor"] for x in guias), 2))


def itens_da_nota(L: list[list[str]], ref: str, con=None, empresa_id: int | None = None) -> dict:
    """Itens de uma nota para a correção na tela: os C170 do arquivo; sem C170 (NF-e própria), os itens do XML
    importado (pela chave)."""
    i100 = next((i for i, _ in documentos(L) if ref_nota(L[i]) == ref), None)
    if i100 is None:
        i100 = next((i for i, _ in documentos(L) if _sem_part(ref_nota(L[i])) == _sem_part(ref)), None)
    if i100 is None:
        return dict(fonte=None, itens=[], motivo="Nota não encontrada no arquivo.")
    filhos = next(f for i, f in documentos(L) if i == i100)
    c = L[i100]
    desc = {g(r, 2): g(r, 3) for r in L if r[0] == "0200"}
    ncm = {g(r, 2): g(r, 8) for r in L if r[0] == "0200"}
    c170 = [L[j] for j in filhos if L[j][0] == "C170"]
    if c170:
        da_nota = _itens_da_compra(con, empresa_id, c, len(c170))

        def produto(r):                        # o produto do cliente, com o da nota da SEFAZ ao lado quando é diferente
            x, d0, n0 = da_nota.get(g(r, 2).lstrip("0")), desc.get(g(r, 3), ""), ncm.get(g(r, 3), "")
            if not x:
                return dict(ncm=n0, descricao=d0)
            from .itens_sefaz import semelhanca
            outro = semelhanca(d0, x["descricao"]) < 0.5 or n0 != (x["ncm"] or "")
            return dict(ncm=n0, descricao=d0, na_nota=f"{x['descricao']} (NCM {x['ncm'] or ''})" if outro else "")
        return _com_sugestao(L, c, dict(fonte="SPED", sefaz=bool(da_nota), nota=g(c, 8), itens=[dict(produto(r),
            num=g(r, 2), cod=g(r, 3), cfop=g(r, 11), cst=g(r, 10),
            vl_item=num(g(r, 7)), vl_desc=num(g(r, 8)), bc=num(g(r, 13)), aliq=num(g(r, 14)), icms=num(g(r, 15)),
            bcst=num(g(r, 16)), st=num(g(r, 18)), ipi=num(g(r, 24)), outros=0.0) for r in c170]))
    rs = []
    if con and empresa_id is not None and g(c, 9):
        try:
            rs = con.execute("SELECT * FROM itens_nota WHERE empresa_id=? AND origem='XML' AND chave=? ORDER BY "
                             "CAST(num_item AS INTEGER)", (empresa_id, g(c, 9))).fetchall()
        except Exception:
            rs = []
    if not rs:
        guardados = itens_guardados(g(L[0], 7)).get(g(c, 9))
        if guardados:
            return _com_sugestao(L, c, dict(fonte="SPED_ORIGINAL", nota=g(c, 8), itens=[dict(x) for x in guardados]))
        return dict(fonte=None, itens=[], motivo="Sem itens no arquivo e sem o XML da nota importado.")
    return _com_sugestao(L, c, dict(fonte="XML", nota=g(c, 8), itens=[item_do_xml(x) for x in rs]))


def itens_como_ficou(L0, L1, ref: str, con=None, empresa_id: int | None = None) -> dict:
    """Itens da nota como ficaram no arquivo corrigido (L1), com o que veio no arquivo recebido (L0) em 'antes' quando é
    diferente. Nota que saiu do arquivo corrigido, ou com os itens em outra ordem: vale o recebido."""
    de = itens_da_nota(L0, ref, con, empresa_id)
    para = itens_da_nota(L1, ref, con, empresa_id) if L1 else dict(itens=[])
    k = lambda x: str(x["num"]).lstrip("0")  # noqa: E731
    velhos = {k(x): x for x in de["itens"]}
    if not velhos or len(velhos) != len(de["itens"]) or sorted(velhos) != sorted(map(k, para["itens"])):
        return dict(de, corrigido=False)
    c190 = set()
    if para["fonte"] != "SPED":                    # NF-e própria não leva C170: o que ficou no arquivo é o C190
        i100 = next((i for i, _ in documentos(L1) if _sem_part(ref_nota(L1[i])) == _sem_part(ref)), None)
        c190 = {(g(L1[j], 2), g(L1[j], 3), round(num(g(L1[j], 4)), 2)) for i, f in documentos(L1) if i == i100 for j in f
                if L1[j][0] == "C190"}
    for x in para["itens"]:
        s, al = x.get("sugestao") or {}, round(x["aliq"], 2)
        if s.get("cst") and c190 and (x["cst"], x["cfop"], al) not in c190:
            uf = {"5": "6", "6": "5"}.get(s["cfop"][:1], "") + s["cfop"][1:]      # CFOP que o programa trocou de UF
            cf = next((n for n in (s["cfop"], uf) if (s["cst"], n, al) in c190), None)
            if cf:
                x.update(cst=s["cst"], cfop=cf, sugestao=dict(s, cfop=cf, ok=True))
        v = velhos[k(x)]
        if any(x[n] != v[n] for n in ("cst", "cfop", "bc", "aliq", "icms")):
            x["antes"] = {n: v[n] for n in ("cst", "cfop", "bc", "aliq", "icms")}
    return dict(para, corrigido=True)


def _itens_da_compra(con, empresa_id, c, n: int) -> dict:
    """Itens da nota do fornecedor na SEFAZ, por número, quando são os mesmos do SPED."""
    if con is None or empresa_id is None or g(c, 2) != "0" or g(c, 3) != "1" or not g(c, 9):
        return {}
    rs = con.execute("SELECT num_item, descricao, ncm FROM itens_nota WHERE empresa_id=? AND origem='XML' AND chave=?",
                     (empresa_id, g(c, 9))).fetchall()
    return {str(x["num_item"]).lstrip("0"): x for x in rs} if len(rs) == n else {}


def item_do_xml(x) -> dict:
    """Item da nota da SEFAZ (XML ou planilha do DF-e) no formato da tela. O ICMS-ST só conta quando foi retido nesta nota:
    no CST 60 o valor informado é o retido antes, que não soma no total nem vai para o C190."""
    from .cruzamento import _st_da_operacao
    st = _st_da_operacao(x["cst_icms"])
    return dict(
        ncm=x["ncm"] or "", num=x["num_item"], cod=x["cod_item"], descricao=x["descricao"] or "", cfop=x["cfop"] or "",
        cst=(x["cst_icms"] or "").zfill(3), vl_item=x["vl_item"] or 0.0, vl_desc=x["vl_desc"] or 0.0,
        bc=x["vl_bc_icms"] or 0.0, aliq=x["aliq_icms"] or 0.0, icms=x["vl_icms"] or 0.0,
        bcst=(x["vl_bc_icms_st"] or 0.0) if st else 0.0, st=(x["vl_icms_st"] or 0.0) if st else 0.0, ipi=x["vl_ipi"] or 0.0,
        outros=(x["vl_frete"] or 0.0) + (x["vl_seg"] or 0.0) + (x["vl_outro"] or 0.0))


def _arq_guardados(cnpj: str) -> Path:
    from .. import config
    return config.DATA_DIR / "itens_nfe_propria" / f"{re.sub(r'[^0-9A-Za-z]', '', cnpj or 'sem_cnpj')}.json"


def itens_guardados(cnpj: str) -> dict:
    """Itens (C170) das NF-e próprias que o programa tirou do SPED (Guia Prático, C100, Exceção 2), guardados por
    chave na primeira validação: a cópia corrigida já não tem o C170, mas a tela e as regras ainda precisam do NCM."""
    import json
    try:
        p = _arq_guardados(cnpj)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        return {}


def guardar_itens(cnpj: str, novos: dict):
    import json
    if not novos:
        return
    try:
        p = _arq_guardados(cnpj)
        p.parent.mkdir(parents=True, exist_ok=True)
        tudo = itens_guardados(cnpj)
        tudo.update(novos)
        p.write_text(json.dumps(tudo, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def _assinatura_notas(L) -> dict:
    """Nota (sem o participante) -> (data, valor) do C100, para reconhecer a mesma nota numa nova validação."""
    out = {}
    for i, _ in documentos(L):
        c = L[i]
        out[_sem_part(ref_nota(c))] = (g(c, 10), num(g(c, 12)))
    return out


def _arq_escolhas(cnpj: str, periodo: str) -> Path:
    from .. import config
    return config.DATA_DIR / "escolhas_sped" / f"{re.sub(r'[^0-9A-Za-z]', '', cnpj or 'x')}_{re.sub(r'[^0-9]', '', periodo or 'x')}.json"


def escolhas_lembradas(L, escolhas: dict) -> tuple[dict, int]:
    """Ajustes feitos na tela numa validação anterior do mesmo CNPJ e mês voltam sozinhos, mas só para a nota que
    continua igual (mesma data e mesmo valor, com 1% de folga): numa retificadora com a nota mudada, não reaplica.
    Devolve as escolhas completas e quantas vieram da memória."""
    import json
    if not L or L[0][0] != "0000":
        return escolhas, 0
    try:
        p = _arq_escolhas(g(L[0], 7), g(L[0], 4))
        salvas = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        salvas = {}
    notas = _assinatura_notas(L)
    out, n = dict(escolhas), 0
    for k, e in salvas.items():
        if k in out or k.startswith("E116#") or "#" not in k and "|" not in k:
            continue
        ass = notas.get(_sem_part(k.split("#")[0]))
        if not ass or not isinstance(e, dict):
            continue
        dt, vl = e.get("_nota") or ("", None)
        if dt != ass[0] or vl is None or abs(vl - ass[1]) > max(0.05, 0.01 * abs(ass[1])):
            continue
        out[k] = {x: v for x, v in e.items() if x != "_nota"}
        n += not e.get("auto")                 # o que o programa decidiu sozinho não é ajuste da pessoa
    return out, n


def guardar_escolhas(L, escolhas: dict):
    """Guarda os ajustes da tela por CNPJ e mês, com a data e o valor da nota (ver escolhas_lembradas). Ajuste de nota
    deste arquivo que saiu da tela também sai da memória."""
    import json
    if not L or L[0][0] != "0000":
        return
    try:
        p = _arq_escolhas(g(L[0], 7), g(L[0], 4))
        salvas = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        notas = _assinatura_notas(L)

        def mesma(k, v):                       # ajuste guardado para esta mesma versão da nota
            ass = notas.get(_sem_part(k.split("#")[0]))
            dt, vl = (v.get("_nota") or ("", None)) if isinstance(v, dict) else ("", None)
            return bool(ass) and dt == ass[0] and vl is not None and abs(vl - ass[1]) <= max(0.05, 0.01 * abs(ass[1]))
        salvas = {k: v for k, v in salvas.items() if not mesma(k, v)}
        for k, e in escolhas.items():
            if k.startswith("E116#"):
                continue
            ass = notas.get(_sem_part(k.split("#")[0]))
            if ass and isinstance(e, dict):
                salvas[k] = dict(e, _nota=list(ass))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(salvas, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


def uf_participante(L: list[list[str]], cod_part: str) -> str:
    """UF do participante pelo município do 0150 (os 2 primeiros dígitos do código IBGE)."""
    r = next((r for r in L if r[0] == "0150" and g(r, 2) == cod_part), None)
    cod = g(r, 8)[:2] if r else ""
    return next((uf for uf, n in COD_UF.items() if n == cod), "")


def _com_sugestao(L, c, res: dict) -> dict:
    """Sugestão de CST e alíquota por item (ST, isentos, cesta básica, alíquota interna/interestadual)."""
    from .sugestao_icms import sugerir
    dt = data(g(c, 10))
    uf_emp, uf_part = g(L[0], 9), uf_participante(L, g(c, 4))
    p150 = next((r for r in L if r[0] == "0150" and g(r, 2) == g(c, 4)), None) if g(c, 4) else None
    contrib = False if g(c, 5) == "65" or (p150 is not None and not g(p150, 7)) else (True if p150 is not None else None)
    for x in res["itens"]:
        try:
            x["sugestao"] = sugerir(x, uf_emp, uf_part, dt.isoformat() if dt else None, contribuinte=contrib)
            if (g(c, 3) == "0" or g(c, 2) == "0") and x["sugestao"] and "cst" in x["sugestao"]:
                x["sugestao"] = icms_da_nota_vale(x, x["sugestao"], de_terceiro=g(c, 3) == "1")
        except Exception:                                    # sugestão nunca impede abrir a nota
            x["sugestao"] = None
    return res


CST_SEM_ICMS_PROPRIO = {"30", "40", "41", "50", "60", "61"}


def icms_da_nota_vale(x: dict, sug: dict, de_terceiro: bool = False) -> dict:
    """Nota própria: o ICMS destacado na nota autorizada é o que vale (o Estado cobra o que foi destacado, mesmo que
    a nota tenha saído errada). A sugestão mantém base, alíquota e ICMS do item; só CST e CFOP podem mudar, sem mudar
    o imposto. O que a regra pediria fica no motivo, como informação. Na compra (de_terceiro) vale o mesmo: o crédito é o
    ICMS destacado pelo fornecedor, e a regra só avisa."""
    f = lambda k: round(float(x.get(k) or 0), 2)  # noqa: E731
    bc, al, icms = f("bc"), f("aliq"), f("icms")
    cst = str(x.get("cst") or "").zfill(3)
    novo = str(sug.get("cst") or cst).zfill(3)
    valor = round(f("vl_item") - f("vl_desc"), 2)
    if icms > 0 and novo[1:] in CST_SEM_ICMS_PROPRIO:
        novo = cst                                     # a nota destacou ICMS: não sugere CST sem imposto
    elif icms <= 0 and novo[1:] not in CST_SEM_ICMS_PROPRIO | {"90", "51"}:
        novo = cst                                     # a nota não destacou: CST tributado sem ICMS fica como está
    if novo[1:] in ("20", "70") and bc >= valor - 0.01:
        novo = novo[0] + {"20": "00", "70": "10"}[novo[1:]]   # base cheia: sem redução
    elif novo[1:] in ("00", "10") and 0 < bc < valor - 0.01 and cst[1:] in ("20", "70"):
        novo = cst                                     # a nota reduziu a base: o CST com redução fica
    if de_terceiro and (cst[1:] in ("51", "61") or cst[1:] == "90" and 0 < bc < valor - 0.01 and novo[1:] in ("00", "20")):
        novo = cst                                     # diferimento, combustível monofásico e crédito proporcional: já é o certo
    if novo[1:] != str(sug.get("cst") or cst).zfill(3)[1:] and str(sug.get("cfop") or "")[1:] in ("102", "403", "405"):
        sug = dict(sug, cfop=x.get("cfop"))            # CST travado pelo ICMS da nota: o CFOP de ST ou sem ST acompanha
    if novo[0] != cst[0] and cst[0] in "012345678":
        novo = cst[0] + novo[1:]
    pela_regra = ""
    if abs(float(sug.get("aliq") or 0) - al) > 0.005 or abs(float(sug.get("icms") or 0) - icms) > 0.01:
        pela_regra = (f" Pela regra seria {fv(float(sug.get('aliq') or 0))}% (ICMS {fv(float(sug.get('icms') or 0))}), "
                      + (f"mas o crédito segue o ICMS destacado pelo fornecedor: o programa não muda ({fv(icms)})."
                         if de_terceiro else f"mas na nota própria vale o ICMS destacado ({fv(icms)})."))
    if de_terceiro and icms > 0 and str(sug.get("cfop") or "")[1:] == "403":
        sug = dict(sug, cfop=x.get("cfop"))            # com crédito destacado, não sugere CFOP de compra com ST
    ok = novo == cst and str(sug.get("cfop") or "") == str(x.get("cfop") or "")
    return dict(sug, cst=novo, aliq=al, bc=bc, icms=icms, ok=ok, motivo=str(sug.get("motivo") or "") + pela_regra)


def ref_nota(c: list[str]) -> str:
    """Identifica a nota para a correção escolhida na tela: entrada/saída, emitente, participante, modelo, série
    e número (a situação e a chave ficam de fora, porque são justamente o que a correção muda)."""
    return "|".join((g(c, 2), g(c, 3), g(c, 4), g(c, 5), g(c, 7).lstrip("0"), g(c, 8).lstrip("0")))


def _sem_part(ref: str) -> str:
    p = ref.split("|")
    return "|".join(p[:2] + p[3:]) if len(p) == 6 else ref


def _valor(v) -> float | None:
    t = str(v or "").strip().replace("R$", "").replace(" ", "")
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    try:
        return round(float(t), 2)
    except ValueError:
        return None


ACOES_TELA = {"desfazer", "cod_rec", "chave", "cancelada", "inutilizada", "cst_sem_reducao", "base_reduzida", "manter_cfop", "resolvido"}


ST_CREDITO = "STC#"                       # decisão da tela sobre o crédito das compras com ST; vale para os próximos meses

PROPORCIONAL_CREDITO = "PRC#"             # o mesmo, para as compras sem redução de produto vendido com base reduzida (7%)
ISENTO_CREDITO = "ISC#"                   # o mesmo, para as compras de farinha, feijão e arroz isentos na venda a consumidor
SUF_REVENDA = {"102", "117", "118", "403", "910"}   # compra para revenda e bonificação


def conferir_escolhas(escolhas: dict) -> str | None:
    """Confere as escolhas da tela antes de rodar: devolve a mensagem do primeiro problema (None = tudo certo)."""
    for ref, e in escolhas.items():
        acao = (e or {}).get("acao")
        if ref.startswith("SEFAZ#"):
            from .sefaz_sped import conferir
            prob = conferir(ref, e)
            if prob:
                return prob
            continue
        if ref.startswith("PRODUTOS#"):
            from .itens_sefaz import conferir
            prob = conferir(ref, e)
            if prob:
                return prob
            continue
        if ref in (ST_CREDITO, ISENTO_CREDITO, PROPORCIONAL_CREDITO):
            if acao not in ("tirar", "manter"):
                return "Crédito de ICMS das compras: escolha desconhecida."
            continue
        if ref.startswith("UCF#") or "#UC|" in ref:
            from .uso_consumo import conferir
            prob = conferir(ref, e)
            if prob:
                return prob
            continue
        if ref.startswith("E116#"):
            if acao != "cod_rec" or not re.fullmatch(r"\d{9}", re.sub(r"\D", "", str(e.get("codigo") or ""))):
                return "Código de receita: informe os 9 dígitos (receita + classe de vencimento), ex.: 144910014."
            continue
        nota = ref.split("#")[0].split("|")
        if ref.endswith("#ITENS") and acao == "itens" and len(nota) == 6:
            for x in e.get("itens") or []:
                if not re.fullmatch(r"\d{3}", str(x.get("cst") or "").zfill(3)) or not re.fullmatch(r"\d{4}", str(x.get("cfop") or "")):
                    return f"Nota {nota[5]}, item {x.get('num')}: CST (3 dígitos) e CFOP (4 dígitos) são obrigatórios."
                for k in ("bc", "aliq"):
                    if _valor(x.get(k)) is None or _valor(x.get(k)) < 0:
                        return f"Nota {nota[5]}, item {x.get('num')}: base e alíquota têm de ser números."
            continue
        if acao not in ACOES_TELA or len(nota) != 6:
            return "Correção desconhecida."
        if acao in ("chave", "cancelada"):
            prob = problema_chave(limpar_chave(e.get("chave")), nota[3], nota[4], nota[5])
            if prob:
                return f"Nota {nota[5]}: {prob}"
        if acao == "base_reduzida" and (_valor(e.get("base")) or 0) <= 0:
            return f"Nota {nota[5]}: informe a base de cálculo reduzida (valor maior que zero)."
    return None


def limpar_chave(k) -> str:
    return re.sub(r"[\s.\-/]", "", str(k or "")).upper()


def problema_chave(k: str, mod: str, ser: str, nd: str) -> str | None:
    """Por que a chave informada não serve para a nota (None = serve)."""
    if not chave_ok(k):
        return "a chave tem de ter 44 posições e o dígito verificador certo."
    if k[20:22] != mod or k[22:25].lstrip("0") != ser.lstrip("0") or k[25:34].lstrip("0") != nd.lstrip("0"):
        return (f"a chave é da nota modelo {k[20:22]}, série {k[22:25].lstrip('0') or '0'}, número "
                f"{k[25:34].lstrip('0')}, e não desta (modelo {mod}, série {ser or '0'}, número {nd}).")
    return None


# Classes do ICMS normal (1449) com vigência encerrada, pela tabela Código/Classe do quadro 12 da DIME e da DDE
# (versão 2013.01, SEF/SC). A 10014 (até o 10º dia após o período de apuração) segue em vigor.
CLASSES_VENCIDAS_SC = {
    "10111": "pela tabela da DIME, é a classe de vencimento até o 20º dia para quem pagou em dia por 18 meses, com "
             "vigência encerrada em 10/2008.",
    "10120": "pela tabela da DIME, é a classe do transporte ferroviário (até o 20º dia), com vigência encerrada em "
             "11/2012.",
    "10294": "pela tabela da DIME, é a classe de regime especial (COMPEX, PRÓ-EMPREGO), com vigência encerrada em "
             "11/2012.",
}


def sugerir_cod_rec_sc(atual: str, dt_vcto: str, dt_fin: str) -> tuple[str, str] | None:
    """Sugestão do código completo de SC (receita + classe) pelo vencimento do E116. Só para o ICMS normal (1449)
    com vencimento até o 10º dia do mês seguinte ao período (classe 10014). A tela pede confirmação."""
    rec = re.sub(r"\D", "", atual or "")[:4]
    v, f = data(dt_vcto), data(dt_fin)
    if rec != "1449" or not v or not f:
        return None
    mes_seg = (f.year + (f.month == 12), f.month % 12 + 1)
    if (v.year, v.month) == mes_seg and v.day <= 10:
        return ("144910014", "1449 (ICMS) + classe 10014: vencimento até o 10º dia após o período de apuração "
                             "(tabela Código/Classe do quadro 12 da DIME). Confira com o código do DARE.")
    return None


class Corretor:
    def __init__(self, L: list[list[str]], con=None, empresa_id: int | None = None, escolhas: dict | None = None,
                 sefaz=None):
        self.L = L
        self.sefaz = sefaz                       # notas da SEFAZ do mesmo mês (ver sefaz_sped.py)
        self.con, self.emp = con, empresa_id
        self.escolhas = {} if escolhas is None else escolhas    # correções escolhidas na tela, por nota (ver ref_nota)
        self.uso = defaultdict(list)             # uso e consumo decidido na tela: nota -> [(produto, escolha)]
        for k, e in self.escolhas.items():
            if "#UC|" in k:
                self.uso[_sem_part(k.split("#", 1)[0])].append((k.split("#UC|", 1)[1], e))
        self.st_acao = ""                        # "manter" = a tela pediu para deixar o crédito das compras com ST
        self.st_itens, self.st_troca = {}, {}    # item -> (nota, ICMS): sem crédito, e 1.403 -> 1.102
        self.isento_acao = ""                    # "manter" = deixar o crédito das compras de produto isento na venda
        self.proporcional_acao = ""
        self.ja_reduzido = self.voltou_revenda = False
        self.proporcional_itens: dict = {}       # (nota, item) -> (número da nota, ICMS que deixou de ser crédito)
        self.proporcional_vistos: set = set()    # itens já comparados com a nota da SEFAZ
        self.proporcional_mem: dict = {}         # "nota|item" -> CST, base, alíquota e ICMS da nota, e o ICMS que ficou
        self.vendas_reduzidas: dict = {}         # produto -> parte das vendas do mês com carga de 7%
        self.isento_itens: dict = {}             # item -> (nota, ICMS) que ficou sem crédito
        self.isento_mem: dict = {}               # "nota|item" -> CST, base, alíquota e ICMS que saíram, para desfazer na cópia
        self.vendas_icms: dict = {}              # produto -> vendas com débito menos vendas sem débito
        self.aplicadas: set[str] = set()
        self.conferidos: list[dict] = []
        self.automaticos: list[dict] = []        # correções que o programa aplicou pela regra (a tela permite desfazer)
        self.guardados = itens_guardados(g(L[0], 7)) if L else {}
        self.itens_tirados: dict = {}             # chave -> itens do C170 tirado da NF-e própria (guardados no fim)
        self.tela_ok: set[tuple] = set()       # (código, nota) que o usuário decidiu manter: não volta como pendência        # pendências que o usuário marcou na tela como já resolvidas fora do SPED
        self._ref = self._nd = ""
        self.log: list[dict] = []
        self.pendente: list[dict] = []
        self.deb0, self.cred0 = self._icms()
        self.aj0 = self._ajustes_doc()
        self.simples = credito_simples.CreditoSimples(sefaz) if sefaz else None
        if self.simples and not self.simples.ativo(L):
            self.simples = None
        if sefaz:
            sefaz.simples = self.simples

    # ------------------------------------------------------------------ registro das mudanças
    def mudou(self, codigo, r, campo, antes, depois, nota=""):
        self.log.append(dict(codigo=codigo, registro=r[0] if r else "", campo=campo, antes=str(antes),
                             depois=str(depois), nota=nota))

    def _icms(self):
        deb = cred = 0.0
        for i100, filhos in documentos(self.L):
            c = self.L[i100]
            if g(c, 6) in CANC or (g(c, 2) == "1" and g(c, 6) in SIT_FORA_DEBITOS):
                continue                              # saída extemporânea: fora do VL_TOT_DEBITOS (vai no DEB_ESP)
            for j in filhos:
                r = self.L[j]
                if r is not None and r[0] == "C190":
                    if g(c, 2) == "1":
                        deb += num(g(r, 7))
                    else:
                        cred += num(g(r, 7))
        return round(deb, 2), round(cred, 2)

    def _ajustes_doc(self) -> float:
        """Créditos do Simples lançados por ajuste no documento (C197): vão no campo 07 do E110."""
        return round(sum(credito_simples.soma([self.L[j] for j in filhos if self.L[j] is not None])
                         for i, filhos in documentos(self.L) if g(self.L[i], 6) not in CANC), 2)

    def _compactar(self):
        self.L[:] = [r for r in self.L if r is not None]

    # ------------------------------------------------------------------ execução
    def executar(self) -> list[list[str]]:
        self._formatos()
        self._versao()
        self._cadastros_formato()
        self._participantes()
        if self.sefaz:
            self.sefaz.lancar(self)
        self._notas()
        self._compactar()
        if g(self.L[0], 2) >= "021":                   # C197 do Simples criado agora também leva o IND_BENEFICIO
            self._ind_beneficio()
        if self.sefaz and self.sefaz.produtos_sped:
            self.sefaz.produtos_sped.fim(self)
        self._reclass_pares()
        self._cadastros_faltando()
        self._cadastros_repetidos()
        self._cadastros_sem_uso()
        self._compactar()
        self._apuracao()
        self._cod_receita()
        self._contagens()
        return self.L

    # ------------------------------------------------------------------ formatos
    def _formatos(self):
        for r in self.L:
            reg = r[0]
            for n, v in enumerate(r):
                if v != v.strip():
                    r[n] = v.strip()
                    self.mudou("CAMPO_ESPACO", r, f"campo {n + 1:02d}", v[-60:], "sem espaço no início e no fim")
            esp = campos_leiaute(g(self.L[0], 2)).get(reg)
            if esp and len(r) > esp and not any(r[esp:]):
                self.mudou("CAMPOS_QTD", r, "campos", len(r), esp)
                del r[esp:]
            elif esp and len(r) < esp:
                self.mudou("CAMPOS_QTD", r, "campos", len(r), esp)
                r.extend([""] * (esp - len(r)))
            for n in NUMERICOS.get(reg, ()):
                v = g(r, n)
                if v and not re.fullmatch(r"\d+(,\d+)?", v):
                    novo = v.strip().replace(" ", "")
                    if re.fullmatch(r"\d{1,3}(\.\d{3})+(,\d+)?", novo):
                        novo = novo.replace(".", "")
                    elif re.fullmatch(r"\d+\.\d+", novo):
                        novo = novo.replace(".", ",")
                    if re.fullmatch(r"\d+(,\d+)?", novo):
                        self.mudou("FORMATO_NUMERO", r, f"campo {n:02d}", v, novo)
                        _s(r, n, novo)
            for n in DATAS.get(reg, ()):
                v = g(r, n)
                if v and data(v) is None:
                    m = re.fullmatch(r"(\d{2})/(\d{2})/(\d{4})", v) or re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", v)
                    if m:
                        a, b, c = m.groups()
                        novo = f"{a}{b}{c}" if len(a) == 2 else f"{c}{b}{a}"
                        if data(novo):
                            self.mudou("FORMATO_DATA", r, f"campo {n:02d}", v, novo)
                            _s(r, n, novo)

    def _versao(self):
        z = self.L[0]
        ini = data(g(z, 4))
        esp = VERSAO_ANO.get(ini.year) if ini else None
        if esp and g(z, 2) != esp:
            self.mudou("0000_VERSAO", z, "COD_VER", g(z, 2), esp)
            _s(z, 2, esp)
        if g(z, 2) >= "021":
            self._ind_beneficio()

    def _ind_beneficio(self):
        """Leiaute 021: o C197 e o E111 ganham o IND_BENEFICIO no fim. O campo vazio é criado; o crédito do fornecedor
        do Simples (LC 123/2006, art. 23) não é benefício fiscal: vai 0. Os demais dependem do benefício e ficam para
        decidir (o programa não escolhe)."""
        for r in self.L:
            n = {"C197": 9, "E111": 5}.get(r[0])
            if not n:
                continue
            while len(r) < n:
                r.append("")
            if g(r, n):
                continue
            if r[0] == "C197" and g(r, 2) == credito_simples.COD:
                _s(r, n, "0")
                self.mudou("IND_BENEFICIO", r, f"IND_BENEFICIO ({g(r, 2)})", "(vazio)", "0 (crédito do Simples, não é benefício)")
            elif r[0] == "E111" or g(r, 2)[2:3] != "9":
                if not any(p["codigo"] == "IND_BENEFICIO" and p["valor"] == g(r, 2) for p in self.pendente):
                    self.pendente.append(dict(
                        codigo="IND_BENEFICIO", registro=r[0], campo="IND_BENEFICIO", valor=g(r, 2),
                        motivo="Leiaute 021: informe se o ajuste é benefício fiscal (0 não é; 1 crédito presumido ou "
                               "outorgado; 2 desconto por antecipação; 3 ampliação do prazo; 9 outra repercussão; LC "
                               "214/2025, art. 385, V). Corrija no sistema ou no PVA."))

    def _cadastros_formato(self):
        for r in self.L:
            if r[0] != "0200":
                continue
            ncm, cest, barra = g(r, 8), g(r, 13), g(r, 4)
            if ncm and not re.fullmatch(r"\d{8}|\d{2}", ncm):
                d = re.sub(r"\D", "", ncm)
                if len(d) == 8:
                    self.mudou("0200_NCM", r, "COD_NCM", ncm, d)
                    _s(r, 8, d)
            if cest and not re.fullmatch(r"\d{7}", cest):
                d = re.sub(r"\D", "", cest)
                novo = d if len(d) == 7 else ""
                self.mudou("0200_CEST", r, "CEST", cest, novo or "(vazio)")
                _s(r, 13, novo)
            elif cest and not cest_existe(cest, data(g(self.L[0], 4))):
                # o CEST é opcional no 0200; fora da tabela o PVA recusa. O certo vai no cadastro do produto no sistema.
                self.mudou("0200_CEST_TABELA", r, f"CEST ({g(r, 2)})", cest,
                           "(vazio): não existe na tabela de CEST do período; corrija o cadastro do produto")
                _s(r, 13, "")
            if barra and (not barra.isdigit() or len(barra) not in (8, 12, 13, 14)):
                self.mudou("0200_COD_BARRA", r, "COD_BARRA", barra, "(vazio)")
                _s(r, 4, "")

    # ------------------------------------------------------------------ participantes
    def _xml_part(self, doc: str) -> dict | None:
        if not self.con or not doc:
            return None
        try:
            p = self.con.execute("SELECT * FROM participantes_xml WHERE cnpj=?", (doc,)).fetchone()
        except Exception:
            return None
        return dict(p) if p else None

    def _participantes(self):
        mun = municipios()
        por_cod = {g(r, 2): r for r in self.L if r[0] == "0150"}
        # CNPJ mostrado pelas chaves das notas de terceiros do participante
        pelas_chaves = defaultdict(Counter)
        for i100, _ in documentos(self.L):
            c = self.L[i100]
            if g(c, 3) == "1" and chave_ok(g(c, 9)):
                pelas_chaves[g(c, 4)][g(c, 9)[6:20]] += 1
        for cod, r in por_cod.items():
            cnpj, cpf = g(r, 5), g(r, 6)
            if cnpj and cpf:
                if cnpj_ok(cnpj) and not cpf_ok(cpf):
                    self.mudou("0150_CNPJ_E_CPF", r, "CPF", cpf, "(vazio)")
                    _s(r, 6, "")
                elif cpf_ok(cpf) and not cnpj_ok(cnpj):
                    self.mudou("0150_CNPJ_E_CPF", r, "CNPJ", cnpj, "(vazio)")
                    _s(r, 5, "")
            cnpj = g(r, 5)
            if cnpj and not cnpj_ok(cnpj):
                cand = pelas_chaves.get(cod)
                if cand and len(cand) == 1 and cnpj_ok(next(iter(cand))):
                    novo = next(iter(cand))
                    self.mudou("0150_CNPJ_DV", r, "CNPJ", cnpj, novo)
                    _s(r, 5, novo)
                else:
                    self.pendente.append(dict(codigo="0150_CNPJ_DV", registro="0150", campo="CNPJ", valor=cnpj,
                                              motivo="Nenhuma nota com chave mostra o CNPJ certo: corrija no cadastro."))
            if g(r, 4) in ("1058", "01058") and g(r, 8) not in mun:
                p = self._xml_part(g(r, 5) or g(r, 6))
                if p and p.get("cod_mun") in mun:
                    self.mudou("0150_COD_MUN", r, "COD_MUN", g(r, 8) or "(vazio)", p["cod_mun"])
                    _s(r, 8, p["cod_mun"])
                else:
                    self.pendente.append(dict(codigo="0150_COD_MUN", registro="0150", campo="COD_MUN", valor=g(r, 8),
                                              motivo=f"Participante {cod}: sem XML com o município. Corrija no cadastro."))

    def _cod_part_do_cnpj(self, cnpj: str) -> str | None:
        if cnpj in self.part_doc:
            return self.part_doc[cnpj]
        p = self._xml_part(cnpj)
        if not p:
            return None
        cod = cnpj
        if any(g(x, 2) == cod for x in self.novos_0150):
            return cod
        novo = ["0150", cod, (p.get("nome") or cnpj)[:100].strip(), "1058", cnpj if len(cnpj) == 14 else "",
                cnpj if len(cnpj) == 11 else "", p.get("ie") or "", p.get("cod_mun") or "", "", p.get("endereco") or "",
                p.get("numero") or "", p.get("complemento") or "", p.get("bairro") or ""]
        self.novos_0150.append(novo)
        self.mudou("0150_FALTA", novo, "participante", "não cadastrado", f"{cod} criado pelo XML")
        return cod

    def _escolha(self, d, esc: dict):
        """Correção escolhida na tela para uma nota que o programa não conseguiu corrigir sozinho:
        chave = informar a chave certa; cancelada = a nota foi cancelada na SEFAZ (COD_SIT 02 com a chave);
        inutilizada = o número foi inutilizado na SEFAZ (desde 01/2023 sai do arquivo; antes, COD_SIT 05 sem chave)."""
        c = d[0]
        oper, emit, mod, ser, nd = g(c, 2), g(c, 3), g(c, 5), g(c, 7), g(c, 8)
        acao = esc.get("acao")
        existe = self._chave_do_xml(c) if acao == "inutilizada" and mod in ("55", "65") else None
        if existe:                             # número inutilizado não tem nota na SEFAZ: esta existe e não pode sair
            cancelada = self.con.execute("SELECT max(cancelada) FROM notas_fiscais WHERE chave=? AND origem='XML'",
                                         (existe,)).fetchone()[0]
            self.mudou("C100_CHAVE_DV", c, "CHV_NFE", g(c, 9) or "(vazio)",
                       f"{existe}: a nota existe na SEFAZ, então não foi tirada como inutilizada", nd)
            if cancelada:
                return [["C100", oper, emit, "", mod, "02", ser, nd, existe] + [""] * 20]
            _s(c, 9, existe)
            return d
        if acao == "inutilizada":
            if self.ini and self.ini >= date(2023, 1, 1):
                self.mudou("C100_MANUAL", c, "nota", f"COD_SIT {g(c, 6)}",
                           "excluída: número inutilizado na SEFAZ (informado na tela); desde 01/2023 não se escritura", nd)
                return None
            novo = ["C100", oper, emit, "", mod, "05", ser, nd, ""] + [""] * 20
            self.mudou("C100_MANUAL", novo, "COD_SIT/CHV_NFE", f"{g(c, 6)} / {g(c, 9) or '(vazio)'}",
                       "05 sem chave: número inutilizado na SEFAZ (informado na tela)", nd)
            return [novo]
        if acao in ("chave", "cancelada"):
            k = limpar_chave(esc.get("chave"))
            prob = problema_chave(k, mod, ser, nd)
            if prob:
                self.pendente.append(dict(codigo="C100_MANUAL", registro="C100", campo="CHV_NFE", valor=k, nota=nd,
                                          motivo=f"A chave informada na tela não foi usada: {prob}"))
                return d
            if acao == "cancelada":
                novo = ["C100", oper, emit, "", mod, "02", ser, nd, k] + [""] * 20
                self.mudou("C100_MANUAL", novo, "COD_SIT/CHV_NFE", f"{g(c, 6)} / {g(c, 9) or '(vazio)'}",
                           f"02 cancelada, chave {k} (informado na tela)", nd)
                return [novo]
            self.mudou("C100_MANUAL", c, "CHV_NFE", g(c, 9) or "(vazio)", f"{k} (informada na tela)", nd)
            _s(c, 9, k)
            return d
        return d

    def _escolha_itens(self, d, itens: list[dict], nd):
        """Itens corrigidos na tela (CST, CFOP, alíquota, base e ICMS de cada produto).
        - Nota com C170 (terceiros, ou própria com C176/C177/C180/C181): o C170 de cada item muda e o C190 é refeito
          pelos itens logo depois.
        - NF-e própria sem C170 (Exceção 2): os itens vêm do XML e servem só para montar o C190 por CST/CFOP/alíquota;
          o C170 não vai para o arquivo."""
        c = d[0]
        novos = {str(int(str(x.get("num")))) if str(x.get("num", "")).isdigit() else str(x.get("num")): x for x in itens}

        def val(x, k):
            v = _valor(x.get(k))
            return 0.0 if v is None else v
        c170 = [r for r in d if r[0] == "C170"]
        if c170:
            for r in c170:
                x = novos.get(g(r, 2).lstrip("0") or "0")
                if not x:
                    continue
                antes = f"CST {g(r, 10)} CFOP {g(r, 11)} BC {g(r, 13)} {g(r, 14)}% ICMS {g(r, 15)}"
                bc, al = val(x, "bc"), val(x, "aliq")
                icms = _valor(x.get("icms"))
                icms = round(bc * al / 100, 2) if icms is None else icms
                _s(r, 10, str(x.get("cst") or g(r, 10)).zfill(3))
                _s(r, 11, str(x.get("cfop") or g(r, 11)))
                _s(r, 13, fv(bc))
                _s(r, 14, fv(al))
                _s(r, 15, fv(icms))
                depois = f"CST {g(r, 10)} CFOP {g(r, 11)} BC {g(r, 13)} {g(r, 14)}% ICMS {g(r, 15)}"
                if antes != depois:
                    self.mudou("ITEM_MANUAL", r, f"item {g(r, 2)} ({g(r, 3)})", antes, depois + " (corrigido na tela)", nd)
            return d
        linhas = self._c190_dos_itens(itens)
        if not linhas:
            return d
        antes = "; ".join(f"{g(r, 2)}/{g(r, 3)}/{g(r, 4)}%: ICMS {g(r, 7)}" for r in d if r[0] == "C190")
        pos = next((n for n, r in enumerate(d) if r[0] >= "C190"), len(d))
        d = [r for r in d[:pos] if r[0] not in ("C190", "C191")] + linhas + \
            [r for r in d[pos:] if r[0] not in ("C190", "C191")]
        self.mudou("ITEM_MANUAL", c, "C190 pelos itens do XML",
                   antes, "; ".join(f"{x[1]}/{x[2]}/{x[3]}%: ICMS {x[6]}" for x in linhas) + " (corrigido na tela)", nd)
        return d

    def _c190_dos_itens(self, itens: list[dict]) -> list[list[str]]:
        def val(x, k):
            v = _valor(x.get(k))
            return 0.0 if v is None else v
        grupos = {}
        for x in itens:
            k = (str(x.get("cst") or "").zfill(3), str(x.get("cfop") or ""), round(val(x, "aliq"), 2))
            s_ = grupos.setdefault(k, dict(opr=0.0, bc=0.0, icms=0.0, bcst=0.0, st=0.0, ipi=0.0, merc=0.0))
            bc = val(x, "bc")
            icms = _valor(x.get("icms"))
            s_["opr"] += val(x, "vl_item") - val(x, "vl_desc") + val(x, "st") + val(x, "ipi") + val(x, "outros")
            s_["merc"] += val(x, "vl_item") - val(x, "vl_desc")
            s_["bc"] += bc
            s_["icms"] += round(bc * k[2] / 100, 2) if icms is None else icms
            s_["bcst"] += val(x, "bcst")
            s_["st"] += val(x, "st")
            s_["ipi"] += val(x, "ipi")
        linhas = []
        for k in sorted(grupos):
            s_ = grupos[k]
            red = max(0.0, round(s_["merc"] - s_["bc"], 2)) if k[0][-2:] in ("20", "70") else 0.0
            linhas.append(["C190", k[0], k[1], fv(k[2]), fv(s_["opr"]), fv(s_["bc"]), fv(s_["icms"]), fv(s_["bcst"]),
                           fv(s_["st"]), fv(red), fv(s_["ipi"]), ""])
        return linhas

    def _escolhas_da_nota(self):
        """Escolhas da tela para a nota atual, como (tipo e dados depois do #, escolha). O participante fica fora da
        comparação: o programa pode tê-lo corrigido entre uma volta e outra."""
        nota = _sem_part(self._ref)
        return [(k.split("#", 1)[1], e) for k, e in self.escolhas.items()
                if "#" in k and _sem_part(k.split("#", 1)[0]) == nota]

    def nota_sem_part(self) -> str:
        return _sem_part(self._ref)

    def _escolhido(self, prefixo: str, acao: str) -> bool:
        return any(t.startswith(prefixo) and e.get("acao") == acao for t, e in self._escolhas_da_nota())

    def _info_cce(self, nd, cst, novo, cfop):
        """CST trocado no SPED de nota própria: não é erro do SPED, é orientação (a nota autorizada pede CC-e).
        Vai para o quadro "Para conferir e orientar o cliente" e não volta como pendência a cada validação."""
        ref = self._ref + f"#CST_CCE|{cst}|{cfop}"
        if any(x.get("ref") == ref for x in self.conferidos):
            return
        self.conferidos.append(dict(
            codigo="CST_CCE", registro="C190", campo="CST_ICMS", nota=nd, valor=f"{cst} -> {novo}", ref=ref,
            motivo="Só informação: nota própria com o CST trocado no SPED (o imposto não muda). A nota autorizada "
                   "continua com o CST antigo: se ainda não foi feita, oriente o cliente a emitir CC-e trocando o CST."))

    def _pendente(self, p: dict):
        """Pendência que só se resolve fora do SPED (CC-e, nota complementar): se o usuário marcou na tela que já
        resolveu, sai da lista e vai para "Conferido na tela"."""
        tipo = p["ref"].split("#", 1)[1]
        if any(t == tipo and e.get("acao") == "resolvido" for t, e in self._escolhas_da_nota()):
            if not any(x["ref"] == p["ref"] for x in self.conferidos):
                self.conferidos.append(dict(p, motivo="Marcado na tela como resolvido fora do SPED ("
                                            + p.get("fora_do_sped", "") + ")."))
            return
        self.pendente.append(p)

    def _escolhas_red(self, d, oper, emit, nd):
        """CST 20/70 sem redução da base, com a correção escolhida na tela:
        - cst_sem_reducao: CST x20 vira x00 e x70 vira x10 (o imposto não muda); nota própria pede CC-e do CST;
        - base_reduzida (só entrada): a base informada vale para o crédito; ICMS = base x alíquota, repartida
          pelos itens na proporção do valor."""
        for k, e in self.escolhas.items():
            if not k.startswith(self._ref + "#RED|") or k in self.aplicadas:
                continue
            self.aplicadas.add(k)
            cst, cfop, aliq = k.split("#RED|", 1)[1].split("|")
            al = float(aliq)

            def do_grupo(r, n_cst, n_cfop, n_al):
                return g(r, n_cst).zfill(3) == cst and g(r, n_cfop) == cfop and abs(num(g(r, n_al)) - al) < 0.005
            c170 = [r for r in d if r[0] == "C170" and do_grupo(r, 10, 11, 14)]
            c190 = [r for r in d if r[0] == "C190" and do_grupo(r, 2, 3, 4)]
            if not c190:
                continue
            if e.get("acao") == "cst_sem_reducao":
                novo = cst[0] + {"20": "00", "70": "10"}.get(cst[1:], cst[1:])
                for r in c170:
                    _s(r, 10, novo)
                for r in c190:
                    _s(r, 2, novo)
                self.mudou("C100_MANUAL", c190[0], f"CST_ICMS (CFOP {cfop})", cst,
                           f"{novo}: sem redução da base (escolhido na tela)", nd)
                if emit == "0":
                    self._info_cce(nd, cst, novo, cfop)
            elif e.get("acao") == "base_reduzida" and oper == "0":
                b = _valor(e.get("base"))
                opr = sum(num(g(r, 5)) for r in c190)
                outros = sum(num(g(r, 9)) + num(g(r, 11)) for r in c190)
                if b is None or not 0 < b < opr - outros:
                    self.pendente.append(dict(codigo="C100_MANUAL", registro="C190", campo="VL_BC_ICMS", nota=nd,
                                              valor=str(e.get("base")), motivo="A base reduzida informada na tela "
                                              "não foi usada: tem de ser maior que zero e menor que o valor da operação."))
                    continue
                antes = ", ".join(g(r, 6) for r in c190)
                if c170:
                    tot = sum(num(g(r, 7)) - num(g(r, 8)) for r in c170) or 1.0
                    acc = 0.0
                    for i, r in enumerate(c170):
                        parte = round(b - acc, 2) if i == len(c170) - 1 else round(b * (num(g(r, 7)) - num(g(r, 8))) / tot, 2)
                        acc += parte
                        _s(r, 13, fv(parte))
                        _s(r, 15, fv(round(parte * al / 100, 2)))
                    icms = round(sum(num(g(r, 15)) for r in c170), 2)
                else:
                    icms = round(b * al / 100, 2)
                r = c190[0]
                for x in c190[1:]:
                    d.remove(x)
                _s(r, 5, fv(opr))
                _s(r, 6, fv(b))
                _s(r, 7, fv(icms))
                _s(r, 10, fv(round(opr - b - outros, 2)))
                self.mudou("C100_MANUAL", r, f"VL_BC_ICMS (CST {cst}, CFOP {cfop})", antes,
                           f"{fv(b)} (base reduzida informada na tela), ICMS {fv(icms)}", nd)

    def _nota_cancelada(self, d, sit, mod, emit, oper, nd):
        """COD_SIT 02/03 (cancelada), 04 (denegada) e 05 (inutilizada), pelo Guia Prático, C100, Exceção 1:
        só REG, IND_OPER, IND_EMIT, COD_MOD, COD_SIT, SER, NUM_DOC e CHV_NFE, sem filhos; a 05 vai sem chave.
        Desde 01/2023 as situações 04 e 05 foram descontinuadas (tabela 4.1.2): essas notas não se escrituram."""
        c = d[0]
        if sit in ("04", "05") and self.ini and self.ini >= date(2023, 1, 1):
            achada = self._chave_do_xml(c) if mod in ("55", "65") else None
            if achada:
                self.pendente.append(dict(
                    codigo="C100_SIT_DESCONTINUADA", registro="C100", campo="COD_SIT", valor=sit, nota=nd,
                    motivo=f"A nota está como {'denegada' if sit == '04' else 'numeração inutilizada'}, mas os documentos "
                           f"do SEFAZ importados têm a chave {achada} para este número: a nota existiu. Confira na "
                           "consulta da SEFAZ e escriture com a situação certa (00 regular ou 02 cancelada) e com a chave."))
                return d
            self.mudou("C100_SIT_DESCONTINUADA", c, "nota",
                       f"COD_SIT {sit} ({'denegada' if sit == '04' else 'numeração inutilizada'})",
                       "excluída: desde 01/2023 não se escritura (Guia Prático, tabela 4.1.2)", nd)
            return None
        ch = "" if sit == "05" else g(c, 9)
        original, ref = list(c), ref_nota(c)   # o participante do original acha a chave da nota de terceiro
        if len(d) > 1 or any(g(c, n) for n in [4, 10, 11] + list(range(12, 30))) or (sit == "05" and g(c, 9)):
            novo = ["C100", oper, emit, "", mod, sit, g(c, 7), nd, ch] + [""] * 20
            if len(d) > 1 or any(g(c, n) for n in [4, 10, 11] + list(range(12, 30))):
                self.mudou("C100_CANCELADA", novo, "campos", "preenchidos", "só os permitidos, sem itens", nd)
            if sit == "05" and g(c, 9):
                self.mudou("C100_INUTILIZADA_CHAVE", novo, "CHV_NFE", g(c, 9),
                           "(vazio): numeração inutilizada não leva chave", nd)
            c, d = novo, [novo]
        if sit != "05" and mod in ("55", "65") and not chave_ok(ch):
            nova = self._chave_do_xml(original)
            if nova:
                self.mudou("C100_CHAVE_DV", c, "CHV_NFE", ch or "(vazio)", nova + " (pelos documentos do SEFAZ)", nd)
                _s(c, 9, nova)
            else:
                self.pendente.append(dict(
                    codigo="C100_CHAVE_DV", registro="C100", campo="CHV_NFE", valor=ch, nota=nd, ref=ref,
                    acoes=["chave", "inutilizada"],
                    motivo="Nota cancelada: a chave continua obrigatória e tem de ser a da nota cancelada na SEFAZ "
                           "(Guia Prático, C100, Exceção 1). Não apague a chave. O programa não achou a chave nos XMLs "
                           "nem na planilha DF-e importados: consulte a nota na SEFAZ (ela aparece como cancelada) e "
                           "corrija a chave no sistema, ou importe a planilha DF-e do mês com as canceladas e valide de "
                           "novo. Se a nota não aparece na SEFAZ nem como cancelada, o número pode ter sido "
                           "inutilizado: confira a inutilização na SEFAZ; número inutilizado não vai para o SPED desde "
                           "01/2023."))
        return d

    def _chave_do_xml(self, c) -> str | None:
        """Chave da nota pelos documentos do SEFAZ já importados (XML e planilha DF-e, canceladas inclusive):
        mesmo modelo, série e número, e emitente = a empresa (emissão própria) ou o CNPJ do participante (terceiros).
        Só devolve a chave quando há uma única resposta e ela tem o dígito verificador certo."""
        if not self.con or self.emp is None:
            return None
        sql = ("SELECT chave FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND modelo=? AND ltrim(numero,'0')=? "
               "AND ltrim(coalesce(serie,''),'0')=? ")
        par = [self.emp, g(c, 5), g(c, 8).lstrip("0"), g(c, 7).lstrip("0")]
        if g(c, 3) == "0":
            sql += "AND ind_emit='0'"
        else:
            doc = next((d for d, cod in getattr(self, "part_doc", {}).items() if cod == g(c, 4)), "") if g(c, 4) else ""
            if len(doc) != 14:
                return None
            sql += "AND cnpj_emit=?"
            par.append(doc)
        try:
            r = self.con.execute(sql, par).fetchall()
        except Exception:
            return None
        ch = {x["chave"] for x in r if x["chave"] and chave_ok(x["chave"])}
        return next(iter(ch)) if len(ch) == 1 else None

    # ------------------------------------------------------------------ notas
    def _notas(self):
        z = self.L[0]
        fim = data(g(z, 5))
        self.ini = data(g(z, 4))
        self.novos_0150 = []
        self.part_doc = {}
        self.part_cnpj = {}                    # COD_PART -> CNPJ/CPF
        self.part_cod = set()
        self.part_uf = {}                      # COD_PART -> (código IBGE da UF, tem IE)
        for r in self.L:
            if r[0] == "0150":
                self.part_cod.add(g(r, 2))
                self.part_cnpj[g(r, 2)] = g(r, 5) or g(r, 6)
                if len(g(r, 8)) == 7 and g(r, 4) in ("1058", "01058", ""):
                    self.part_uf[g(r, 2)] = (g(r, 8)[:2], bool(g(r, 7)))
                for d in (g(r, 5), g(r, 6)):
                    if d:
                        self.part_doc.setdefault(d, g(r, 2))
        # o arquivo vira uma lista de linhas soltas e de notas (C100 com os filhos)
        partes, i = [], 0
        self.obs_simples = next((g(r, 2) for r in self.L if r[0] == "0460" and "SIMPLES NACIONAL" in g(r, 3).upper()), "")
        self.nova_0460 = None
        self.aj_nota = {}                      # chave -> créditos do Simples já em C197, para só registrar o que mudar
        if self.simples:
            for i100, filhos in documentos(self.L):
                self.aj_nota[g(self.L[i100], 9)] = ["|".join(self.L[k]) for k in filhos if self.L[k][0] == "C197"
                                                    and g(self.L[k], 2) == credito_simples.COD]
        idx = {i100: filhos for i100, filhos in documentos(self.L)}
        while i < len(self.L):
            if i in idx:
                partes.append([self.L[k] for k in [i] + idx[i]])
                i = (idx[i][-1] if idx[i] else i) + 1
            else:
                partes.append(self.L[i])
                i += 1
        vistos = set()
        for n, d in enumerate(partes):
            if not (isinstance(d, list) and d and isinstance(d[0], list)):
                continue
            chave_bloco = tuple("|".join(r) for r in d)
            if chave_bloco in vistos:
                self.mudou("C100_REPETIDA", d[0], "nota", "repetida", "excluída (igual à anterior)", g(d[0], 8))
                partes[n] = None
                continue
            vistos.add(chave_bloco)
            partes[n] = self._nota(d, fim)
        out = []
        for d in partes:
            if d is None:
                continue
            if isinstance(d, list) and d and isinstance(d[0], list):
                out.extend(d)
            else:
                out.append(d)
        self.L[:] = out
        if self.novos_0150:
            pos = self._pos_cad("0150")
            self.L[pos:pos] = self.novos_0150
        if self.nova_0460:
            self.L.insert(self._pos_cad("0460"), self.nova_0460)

    def _nota(self, d: list[list[str]], fim) -> list[list[str]]:
        c = d[0]
        nd = g(c, 8)
        ref = ref_nota(c)
        self._ref, self._nd = ref, nd
        if ref in self.escolhas and ref not in self.aplicadas:
            self.aplicadas.add(ref)
            d = self._escolha(d, self.escolhas[ref])
            if d is None:
                return None
            c = d[0]
        k_it = next((k for k in self.escolhas if k.endswith("#ITENS") and _sem_part(k[:-6]) == _sem_part(ref)), None)
        if k_it and k_it not in self.aplicadas:
            self.aplicadas.add(k_it)
            d = self._escolha_itens(d, self.escolhas[k_it].get("itens") or [], nd)
            c = d[0]
        if self.simples:
            d = credito_simples.no_item(d)
            c = d[0]
        if self.sefaz:
            d = self.sefaz.acertar(self, d, nd)
            if d is None:
                return None
            c = d[0]
        sit, mod, emit, oper = g(c, 6), g(c, 5), g(c, 3), g(c, 2)
        if sit in CANC:
            return self._nota_cancelada(d, sit, mod, emit, oper, nd)
        if oper == "1" and emit == "1" and mod == "55" and sit == "00":
            # Guia Prático, C100, campo 03 e Exceção 7: documento de terceiro em saída leva a situação 08. O PVA segue
            # mostrando a advertência, que não impede a transmissão.
            self.mudou("C100_TERCEIRO_SAIDA", c, "COD_SIT", sit, "08 (nota emitida por terceiro lançada como saída)", nd)
            _s(c, 6, "08")
            sit = "08"
        ch = g(c, 9)
        if mod in ("55", "65") and not chave_ok(ch):
            nova = self._chave_do_xml(c)
            if nova:
                self.mudou("C100_CHAVE_DV", c, "CHV_NFE", ch or "(vazio)", nova, nd)
                _s(c, 9, nova)
                ch = nova
            else:
                self.pendente.append(dict(
                    codigo="C100_CHAVE_DV", registro="C100", campo="CHV_NFE", valor=ch, nota=nd, ref=ref,
                    acoes=["chave", "cancelada", "inutilizada"],
                    motivo="A chave de acesso está errada e o programa não achou a certa nos XMLs nem na planilha DF-e "
                           "importados (procura pelo modelo, série, número e CNPJ do emitente). Importe o XML ou a "
                           "planilha DF-e do mês e valide de novo, ou corrija a chave no sistema. Se a nota não aparece "
                           "na consulta da SEFAZ, confira se ela foi cancelada ou se o número foi inutilizado."))
        if chave_ok(ch) and (ch[20:22] != mod or ch[22:25].lstrip("0") != g(c, 7).lstrip("0")
                             or ch[25:34].lstrip("0") != nd.lstrip("0")):
            antes = f"{mod}/{g(c, 7)}/{nd}"
            _s(c, 5, ch[20:22])
            _s(c, 7, ch[22:25].lstrip("0") or "0")
            _s(c, 8, ch[25:34].lstrip("0"))
            self.mudou("C100_CHAVE_DADOS", c, "modelo/série/número", antes, f"{g(c, 5)}/{g(c, 7)}/{g(c, 8)}", nd)
            mod, nd = g(c, 5), g(c, 8)
        if mod == "65" and g(c, 4):
            self.mudou("C100_NFCE_PART", c, "COD_PART", g(c, 4), "(vazio)", nd)
            _s(c, 4, "")
        elif mod == "55":
            part = g(c, 4)
            doc_part = next((d for d, cod in self.part_doc.items() if cod == part), "") if part else ""
            errado = bool(part and part in self.part_cod and len(doc_part) == 14 and emit == "1" and chave_ok(ch)
                          and doc_part != ch[6:20])
            if (not part or part not in self.part_cod or errado) and emit == "1" and chave_ok(ch):
                cod = self._cod_part_do_cnpj(ch[6:20])
                if cod:
                    self.mudou("C100_CHAVE_PART" if errado else "C100_SEM_PART", c, "COD_PART", part or "(vazio)", cod, nd)
                    _s(c, 4, cod)
                    self.part_cod.add(cod)
        dd, de = data(g(c, 10)), data(g(c, 11))
        if oper == "0" and not g(c, 11) and dd and fim and dd <= fim:
            self.mudou("C100_DT_E_S_FALTA", c, "DT_E_S", "(vazio)", g(c, 10), nd)
            _s(c, 11, g(c, 10))
        elif dd and de and de < dd:
            self.mudou("C100_DT_E_S_ANTES", c, "DT_E_S", g(c, 11), g(c, 10), nd)
            _s(c, 11, g(c, 10))
        if g(c, 13) and g(c, 13) not in ("0", "1", "2", "9"):
            self.mudou("C100_IND_PGTO", c, "IND_PGTO", g(c, 13), "2", nd)
            _s(c, 13, "2")
        if g(c, 17) and g(c, 17) not in ("0", "1", "2", "3", "4", "9"):
            self.mudou("C100_IND_FRT", c, "IND_FRT", g(c, 17), "9", nd)
            _s(c, 17, "9")
        self._escolhas_red(d, oper, emit, nd)
        self._itens(d, oper, nd)
        self._uso_consumo(d, oper, emit, nd)
        if self.voltou_revenda and self.sefaz:             # voltou para revenda: o crédito é o destacado na nota
            self.sefaz.credito_da_revenda(self, d, nd)
        self._credito_st(d, oper, emit, nd)
        self._credito_isento(d, oper, emit, nd)
        self._credito_proporcional(d, oper, emit, nd)
        self._cst_compra_st(d, oper, emit, nd)
        self._cfop_uf(d, oper, nd)
        if self.simples and oper == "0" and emit == "1" and mod == "55":
            d = self._credito_simples(d, nd)
        return self._filhos_do_modelo(self._resumo(d, nd), nd)

    def _credito_simples(self, d, nd):
        """Crédito do fornecedor do Simples: sai do item e vai para C195/C197 (ver credito_simples.py)."""
        c, cs = d[0], credito_simples
        antes = self.aj_nota.get(g(c, 9)) or []
        itens = self.simples.aplicar(self, d, self.part_cnpj.get(g(c, 4), ""), nd)
        if itens:
            if not self.obs_simples:
                usados = {g(r, 2) for r in self.L if r[0] == "0460"}
                self.obs_simples = next(str(n) for n in range(1, 10 ** 6) if str(n) not in usados)
                self.nova_0460 = ["0460", self.obs_simples, cs.TEXTO]
            d = cs.por_ajuste(d, itens, self.obs_simples)
        novas = [r for r in d if r[0] == "C197" and g(r, 2) == cs.COD]
        if ["|".join(r) for r in novas] != antes:
            self.mudou("CREDITO_SIMPLES", c, "C195/C197", f"{len(antes)} ajuste(s)", f"crédito de {fv(cs.soma(d))} em {cs.COD}, com o "
                       "ICMS da nota zerado (vai na DCIP, tipo 2, subtipo 92)" if novas else "sem crédito do Simples", nd)
        return d

    def _filhos_do_modelo(self, d, nd):
        """Tira os registros filhos que o Guia Prático não admite para o modelo do C100 (ex.: C170 e C110 na NFC-e,
        C140 na NF-e), com os filhos deles. Roda depois do C190 refeito pelos itens, então o resumo fica certo."""
        mod = g(d[0], 5)
        if mod not in MODELOS_C100:
            return d
        # NF-e própria: o C170 só vai junto com C176/C177/C180/C181 (Exceção 2); sem eles, sai com os filhos
        sem_itens = g(d[0], 3) == "0" and mod == "55" and g(d[0], 6) not in CANC and not nfe_propria_com_itens(d[1:])
        if sem_itens and g(d[0], 9):
            ncm = self._ncm_0200()
            itens = [dict(num=g(r, 2), cod=g(r, 3), descricao=ncm.get(g(r, 3), ("", ""))[1], ncm=ncm.get(g(r, 3), ("", ""))[0],
                          cfop=g(r, 11), cst=g(r, 10), vl_item=num(g(r, 7)), vl_desc=num(g(r, 8)), bc=num(g(r, 13)),
                          aliq=num(g(r, 14)), icms=num(g(r, 15)), bcst=num(g(r, 16)), st=num(g(r, 18)),
                          ipi=num(g(r, 24)), outros=0.0) for r in d[1:] if r[0] == "C170"]
            if itens:
                self.itens_tirados[g(d[0], 9)] = itens
                self.guardados[g(d[0], 9)] = itens
        fora, caidos, novo = Counter(), set(), [d[0]]
        for r in d[1:]:
            reg = r[0]
            if (reg in MODELOS_FILHO and mod not in MODELOS_FILHO[reg]) or PAI.get(reg) in caidos or (
                    sem_itens and reg == "C170"):
                caidos.add(reg)
                fora[reg] += 1
                continue
            caidos.discard(reg)
            novo.append(r)
        if fora:
            self.mudou("C170_NFE_PROPRIA" if sem_itens and set(fora) <= {"C170", "C171", "C172", "C173", "C174",
                                                                        "C175", "C177", "C178", "C179"}
                       else "FILHO_MODELO", d[0], "registros filhos",
                       ", ".join(f"{k} ({v})" for k, v in sorted(fora.items())),
                       "excluídos: NF-e própria vai só com o C190 (Guia Prático, C100, Exceção 2)" if sem_itens
                       else f"excluídos: não se informam para o modelo {mod} (Guia Prático)", nd)
        return novo

    def _itens(self, d, oper, nd):
        c170 = [r for r in d if r[0] == "C170"]
        nums = Counter(g(r, 2) for r in c170)
        if any(q > 1 for q in nums.values()):
            for n, r in enumerate(c170, 1):
                if g(r, 2) != str(n):
                    self.mudou("C170_NUM_ITEM", r, "NUM_ITEM", g(r, 2), n, nd)
                    _s(r, 2, n)
        for r in c170:
            cst = g(r, 10)
            novo = self._cst_corrigido(cst, g(r, 3))
            if novo:
                self.mudou("CST_INVALIDO", r, "CST_ICMS", cst, novo, nd)
                _s(r, 10, novo)
            cf = g(r, 11)
            if re.fullmatch(r"\d{4}", cf or ""):
                if oper == "0" and cf[0] in "567":
                    from .ajuste_sped import cfop_entrada
                    novo = cfop_entrada(cf, None, g(r, 10)[-2:] in ("10", "30", "60", "70"))
                    if novo and novo[0] in "123":
                        self.mudou("CFOP_DIRECAO", r, "CFOP", cf, novo, nd)
                        _s(r, 11, novo)
                elif oper == "1" and cf[0] in "123":
                    novo = str(int(cf[0]) + 4) + cf[1:]
                    self.mudou("CFOP_DIRECAO", r, "CFOP", cf, novo, nd)
                    _s(r, 11, novo)
            if oper == "1" and g(r, 10)[-2:] in CST_ENTRADA_ZERO and any(num(g(r, n)) for n in (13, 14, 15)):
                self.mudou("C170_CST_VALORES", r, "BC/alíquota/ICMS", f"{g(r, 13)}/{g(r, 14)}/{g(r, 15)}", "0/0/0", nd)
                for n in (13, 14, 15):
                    _s(r, n, "0")
        if not c170:                                  # nota só com C190 (sem itens): corrige o próprio resumo
            for r in d:
                if r[0] == "C190":
                    novo = self._cst_corrigido(g(r, 2), None)
                    if novo:
                        self.mudou("CST_INVALIDO", r, "CST_ICMS", g(r, 2), novo, nd)
                        _s(r, 2, novo)

    def _uso_consumo(self, d, oper, emit, nd):
        """Compra confirmada na tela como uso e consumo, ou devolvida para revenda (ver uso_consumo.py). O C190, o C100
        e o E110 são refeitos pelos itens em seguida.
        - uso_consumo: CFOP x556 (x407 na compra com ST), CST x90 (x60 com ST já retido; isento fica como está), sem
          base, alíquota e ICMS. Os valores da nota ficam guardados na escolha ("antes"), para poder desfazer também
          na cópia já corrigida;
        - revenda: o item que está em uso e consumo volta para o CFOP de compra, com os valores guardados."""
        self.voltou_revenda = False
        if oper != "0" or emit != "1" or not self.uso:
            return
        from .uso_consumo import COM_ST, REVENDA, USO
        for cod, e in self.uso.get(_sem_part(self._ref), ()):
            if e.get("doc") != self.part_cnpj.get(g(d[0], 4), g(d[0], 4)):
                continue                                   # outra nota com o mesmo número e série
            for r in d:
                if r[0] != "C170" or g(r, 3) != cod:
                    continue
                cfop, cst = g(r, 11), g(r, 10).zfill(3)
                suf, n = cfop[1:], g(r, 2)
                if e.get("auto") and suf not in USO:
                    continue                               # o programa só decide o que já veio em uso e consumo
                valores = [cfop, g(r, 10), g(r, 13), g(r, 14), g(r, 15)]
                if e.get("acao") == "uso_consumo" and (suf in REVENDA or suf in USO and num(g(r, 15)) > 0):
                    st_retido = cst[1:] in ("10", "30", "60", "70")
                    if cst[1:] not in ("40", "41", "50"):
                        cst = cst[0] + ("60" if st_retido and num(g(r, 18)) <= 0 else "90")
                    novos = [cfop[0] + ("407" if suf in COM_ST else "556"), cst, "0", "0", "0"]
                    e.setdefault("antes", {})[n] = valores
                elif e.get("acao") == "manter" and suf in USO and (e.get("antes") or {}).get(n):
                    novos = list(e["antes"][n])            # desfeito na tela: volta ao que estava no arquivo
                    if novos == valores:
                        continue
                elif e.get("acao") == "revenda" and suf in USO:
                    antes = (e.get("antes") or {}).get(n)
                    novos = list(antes or valores)
                    if novos[0][1:] in USO:
                        st = novos[0][1:] == "407" or novos[1][-2:] in ("10", "30", "60", "70")
                        novos[0] = novos[0][0] + ("403" if st else "102")
                    self.voltou_revenda = True
                else:
                    continue
                for campo, v in zip((11, 10, 13, 14, 15), novos):
                    _s(r, campo, v)
                self.mudou("USO_CONSUMO", r, f"item {n} ({cod})",
                           "CFOP {} CST {} BC {} {}% ICMS {}".format(*valores),
                           "CFOP {} CST {} BC {} {}% ICMS {}".format(*novos) + (
                               " (uso e consumo não dá crédito)" if e.get("auto") and e["acao"] == "uso_consumo"
                               else " (nos meses anteriores sempre foi revenda)" if e.get("porque") == "historico"
                               else " (aparece em vendas: revenda)" if e.get("auto")
                               else " (uso e consumo, confirmado na tela)" if e["acao"] == "uso_consumo"
                               else " (desfeito na tela)" if e["acao"] == "manter" else " (revenda, escolhido na tela)"), nd)

    def _credito_st(self, d, oper, emit, nd):
        """Compra com ST que está com crédito do ICMS próprio do fornecedor (RICMS/SC-01, art. 34, II: não dá crédito,
        porque a revenda sai sem débito).
        O programa tira sozinho no CFOP 1.403 e em qualquer CFOP com CST de ST (x10, x30, x60, x70), como bonificação
        1.910 e compra 2.403 (regra da Lariane, 22/12/2026). Exceção: item em 1.403 que veio sem ST (CST 00/20) e é
        vendido com débito entrou no CFOP errado; vai para 1.102 e mantém o crédito, senão o imposto é cobrado duas vezes.
        "manter" na tela desfaz os dois: cabe nas exceções do Anexo 3, art. 23-A (indústria, agropecuária, exportação,
        ativo, transporte, refeição tributada, mercadoria excluída da ST)."""
        if oper != "0" or emit != "1":
            return
        for r in d:
            cst, cfop = g(r, 10).zfill(3), g(r, 11)
            if r[0] != "C170" or num(g(r, 15)) <= 0:
                continue
            k, icms = (self.nota_sem_part(), g(d[0], 4), g(r, 2)), num(g(r, 15))
            antes = f"CFOP {cfop} CST {g(r, 10)} BC {g(r, 13)} {g(r, 14)}% ICMS {g(r, 15)}"
            st = cst[-2:] in ("10", "30", "60", "70")
            if cfop == "1403" and not st and cst[-2:] in ("00", "20") and self.vendas_icms.get(g(r, 3), 0) > 0:
                self.st_troca[k] = (nd, icms)
                if self.st_acao != "manter":
                    _s(r, 11, "1102")
                    self.mudou("CFOP_SEM_ST", r, f"item {g(r, 2)} ({g(r, 3)})", antes, "CFOP 1102, com o mesmo crédito (veio sem "
                               "ST e é vendido com débito de ICMS)", nd)
                continue
            if cfop != "1403" and not st:
                continue
            self.st_itens[k] = (nd, icms)
            if self.st_acao == "manter":
                continue
            _s(r, 10, cst[0] + ("90" if num(g(r, 18)) > 0 or cst[-2:] not in ("00", "10", "20", "30", "60", "70") else "60"))
            for n in (13, 14, 15):
                _s(r, n, "0")
            self.mudou("ST_CREDITO", r, f"item {g(r, 2)} ({g(r, 3)})", antes, f"CST {g(r, 10)} sem crédito (compra com ST)", nd)

    def compra_isenta(self, r) -> bool:
        """Item de compra para revenda cujo produto é isento na venda a consumidor final em SC (farinha, feijão preto e
        carioquinha, arroz) e que saiu sem débito no mês. Mais vendido com débito do que sem: o crédito compensa esse débito
        e fica. Sem venda no mês: vale o que a empresa faz, e só conta como isento se ela tem vendas sem débito."""
        from .sugestao_icms import _base, isento_consumidor
        if self.isento_acao == "manter" or g(r, 11)[1:] not in SUF_REVENDA:
            return False
        saldo = self.vendas_icms.get(g(r, 3), 0)
        if saldo > 0 or not saldo and not any(v < 0 for v in self.vendas_icms.values()):
            return False
        ncm, desc = self._ncm_0200().get(g(r, 3), ("", ""))
        fim = data(g(self.L[0], 5))
        return bool((isento_consumidor(_base(), ncm, desc, fim.isoformat() if fim else None, g(self.L[0], 9)) or {}).get("certo"))

    def compra_reduzida(self, r, i, anotar: bool = False) -> float:
        """Parte do ICMS destacado que vira crédito: 1 (inteiro) ou, na compra para revenda de produto da cesta básica de SC
        que a empresa vendeu no mês com a carga de 7% (ao menos 90% do valor vendido), 58,333% (Lei 10.297/96, art. 23; RICMS/SC-01, art. 30, e Anexo 2,
        art. 11-A). Vale também para a compra que já veio com a base reduzida (CST x20): decisão da usuária em 23/12/2026,
        com consulta à SEF. Produto sem venda no mês, ou vendido sem redução, fica inteiro."""
        from .consulta_ncm import cesta_sc
        from .sugestao_icms import _base
        uf, k = g(self.L[0], 9), (self.nota_sem_part(), g(r, 2))
        if anotar:                                         # na correção da nota; o quadro da tela só pergunta
            self.proporcional_vistos.add(k)
        if g(r, 11)[1:] not in SUF_REVENDA or not re.fullmatch(r"\d[02]0", i["cst_icms"] or "") or not i["vl_icms"]:
            return 1.0
        if self.vendas_reduzidas.get(g(r, 3), 0) < 0.9:
            return 1.0
        ncm, desc = self._ncm_0200().get(g(r, 3), ("", ""))
        if not cesta_sc(_base(), ncm, desc, uf) or i["descricao"] and not cesta_sc(_base(), i["ncm"] or ncm, i["descricao"], uf):
            return 1.0
        fator = 1 - float((_base().cesta_icms or {}).get("reducao_base", 41.667)) / 100
        if anotar:
            self.proporcional_itens[k] = (self._nd, round(i["vl_icms"] - round(i["vl_icms"] * fator, 2), 2))
        return 1.0 if self.proporcional_acao == "manter" else fator

    def _ja_reduzido(self) -> bool:
        """O arquivo já passou pela redução do crédito, nesta ou em outra instalação? Compra com CST x20 e carga de 4,08% (7% x
        58,333%) só existe depois dela: nenhum fornecedor destaca assim. Vale o próprio arquivo, não a memória da máquina."""
        compra = False
        for r in self.L:
            if r and r[0] == "C100":
                compra = g(r, 2) == "0" and g(r, 3) == "1"
            elif compra and r and r[0] == "C170" and g(r, 10)[1:] == "20" and g(r, 11)[1:] in SUF_REVENDA:
                merc = num(g(r, 7)) - num(g(r, 8))
                if merc >= 20 and abs(num(g(r, 15)) - merc * 0.07 * 7 / 12) <= 0.011:
                    return True
        return False

    def _credito_proporcional(self, d, oper, emit, nd):
        """O mesmo crédito proporcional nas compras que não estão nas planilhas da SEFAZ do mês (ex.: emitida no mês anterior),
        pelo próprio item do SPED. O valor de antes fica guardado e a carga do item mostra se já foi reduzido: a cópia
        corrigida não é reduzida outra vez."""
        chave = g(d[0], 9)
        if oper != "0" or emit != "1" or any(t == "ITENS" for t, _ in self._escolhas_da_nota()) or self.sefaz and (
                self.sefaz.esc.get(chave) or {}).get("acao") in ("manter", "credito_nota"):
            return
        for r in d:
            if r[0] != "C170":
                continue
            k = f"{self.nota_sem_part()}|{g(r, 2)}|{g(r, 3)}"
            velho = self.proporcional_mem.get(k)
            antes = f"CST {g(r, 10)} BC {g(r, 13)} {g(r, 14)}% ICMS {g(r, 15)}"
            if velho and g(r, 10) == velho[5] and abs(num(g(r, 15)) - num(velho[4])) < 0.005:      # cópia já corrigida
                self.proporcional_itens[self.nota_sem_part(), g(r, 2)] = (nd, round(num(velho[3]) - num(velho[4]), 2))
                if self.proporcional_acao == "manter":
                    for n, v in zip((10, 13, 14, 15), velho):
                        _s(r, n, v)
                    self.mudou("PROPORCIONAL_CREDITO", r, f"item {g(r, 2)} ({g(r, 3)})", antes, f"ICMS {g(r, 15)} (desfeito na tela)", nd)
                continue
            if (self.nota_sem_part(), g(r, 2)) in self.proporcional_vistos:
                continue                                   # já veio certo da nota da SEFAZ
            merc = num(g(r, 7)) - num(g(r, 8))
            if g(r, 10)[1:] == "20" and not 6.5 < num(g(r, 15)) / (merc or 1) * 100 < 7.6:
                continue                                   # já reduzido, ou carga que não é a da cesta
            if not velho and (g(r, 10)[1:] == "90" and num(g(r, 13)) < merc - 0.01
                              or g(r, 10)[1:] == "20" and self.ja_reduzido):
                continue                                   # cópia corrigida em outro computador: não reduz outra vez
            fator = self.compra_reduzida(r, dict(cst_icms=g(r, 10), vl_icms=num(g(r, 15)), descricao=""), True)
            if fator >= 1:
                continue
            novo = [g(r, 10)[0] + ("20" if g(r, 10)[1:] == "20" else "90"), fv(num(g(r, 13)) * fator), g(r, 14), fv(num(g(r, 15)) * fator)]
            self.proporcional_mem[k] = [g(r, n) for n in (10, 13, 14, 15)] + [novo[3], novo[0]]
            for n, v in zip((10, 13, 14, 15), novo):
                _s(r, n, v)
            self.mudou("PROPORCIONAL_CREDITO", r, f"item {g(r, 2)} ({g(r, 3)})", antes,
                       f"CST {novo[0]} BC {novo[1]} {novo[2]}% ICMS {novo[3]} (a venda tem base reduzida para 7%: RICMS/SC, art. 30)", nd)

    def _cst_compra_st(self, d, oper, emit, nd):
        """Compra de mercadoria da lista de ST de SC em x403, sem ICMS: o CST é x60 (imposto já retido), não x90."""
        dt = data(g(d[0], 10))
        if oper != "0" or emit != "1" or g(self.L[0], 9) != "SC" or not dt or any(
                t == "ITENS" for t, _ in self._escolhas_da_nota()):
            return
        from .sugestao_icms import _base
        for r in d:
            if (r[0] != "C170" or g(r, 11) != "1403" or g(r, 10).zfill(3)[1:] != "90"
                    or any(num(g(r, n)) for n in (13, 14, 15, 16, 18))):
                continue
            ncm, desc = self._ncm_0200().get(g(r, 3), ("", ""))
            if ncm and _base().na_st("SC", ncm, dt.isoformat(), desc):
                antes, novo = g(r, 10), g(r, 10).zfill(3)[0] + "60"
                _s(r, 10, novo)
                self.mudou("CST_COMPRA_ST", r, f"CST_ICMS (item {g(r, 2)}, {g(r, 3)})", antes, f"{novo} (mercadoria com ST em SC)", nd)

    def _credito_isento(self, d, oper, emit, nd):
        """Compra para revenda com venda isenta não dá crédito (RICMS/SC-01, art. 35, II). Decisão da Lariane (23/12/2026):
        o programa tira sozinho, com desfazer na tela."""
        if oper != "0" or emit != "1":
            return
        for r in d:
            if r[0] != "C170":
                continue
            k = f"{self.nota_sem_part()}|{g(r, 2)}|{g(r, 3)}"
            velho = self.isento_mem.get(k)
            antes = f"CST {g(r, 10)} BC {g(r, 13)} {g(r, 14)}% ICMS {g(r, 15)}"
            if num(g(r, 15)) <= 0:                             # cópia já corrigida
                if velho and self.isento_acao == "manter" and g(r, 10)[1:] == "90" and g(r, 11)[1:] in SUF_REVENDA:
                    for n, v in zip((10, 13, 14, 15), velho):
                        _s(r, n, v)
                    self.mudou("ISENTO_CREDITO", r, f"item {g(r, 2)} ({g(r, 3)})", antes, f"ICMS {g(r, 15)} (desfeito na tela)", nd)
                elif velho and self.compra_isenta(r):
                    self.isento_itens.setdefault(k, (nd, num(velho[3])))
                continue
            if not self.compra_isenta(r):
                continue
            self.isento_itens[k] = (nd, num(g(r, 15)))
            self.isento_mem[k] = [g(r, n) for n in (10, 13, 14, 15)]
            _s(r, 10, g(r, 10).zfill(3)[0] + "90")
            for n in (13, 14, 15):
                _s(r, n, "0")
            self.mudou("ISENTO_CREDITO", r, f"item {g(r, 2)} ({g(r, 3)})", antes,
                       f"CST {g(r, 10)} sem crédito (a venda a consumidor final é isenta)", nd)

    @staticmethod
    def _juntar_c190(d):
        """Depois de trocar o CFOP no próprio C190, junta as linhas que ficaram com a mesma combinação
        CST/CFOP/alíquota (o PVA recusa C190 repetido), somando os valores."""
        vistos = {}
        for r in list(d):
            if r[0] != "C190":
                continue
            k = (g(r, 2), g(r, 3), f"{num(g(r, 4)):.2f}")
            if k not in vistos:
                vistos[k] = r
                continue
            alvo = vistos[k]
            for n in range(5, 12):
                if g(r, n) or g(alvo, n):
                    _s(alvo, n, fv(num(g(alvo, n)) + num(g(r, n))))
            d.remove(r)

    def _cfop_uf(self, d, oper, nd):
        """CFOP trocado de UF: 5.xxx/1.xxx com participante de outra UF, ou 6.xxx/2.xxx com participante da mesma UF.
        O 1º dígito segue o local do participante (Tabela de CFOP): troca 5<->6 na saída e 1<->2 na entrada.
        - Venda a participante de outra UF sem IE (consumidor) pode ser presencial, que é interna (5.xxx): não troca,
          só lista para conferir.
        - Nota própria: a nota autorizada continua com o CFOP antigo; avisa para emitir CC-e (ela corrige o CFOP).
        - A CC-e não corrige imposto nem alíquota: interna com alíquota interestadual (ou o contrário) é alertada."""
        c = d[0]
        uf_emp = COD_UF.get(g(self.L[0], 9))
        info = self.part_uf.get(g(c, 4))
        if not uf_emp or not info:
            return
        mesma, tem_ie = info[0] == uf_emp, info[1]
        propria = g(c, 3) == "0"
        # nota para o próprio CNPJ (perda, transferência entre setores): o CFOP segue a UF sempre; manter o 6.xxx
        # deixa a nota fora da apuração no Domínio (decisão da usuária, 23/12/2026)
        mesmo_cnpj = bool(g(self.L[0], 7)) and self.part_cnpj.get(g(c, 4)) == g(self.L[0], 7)
        if not mesmo_cnpj and self._escolhido("CFOP_UF", "manter_cfop"):
            self.tela_ok.add(("CFOP_UF", nd))
            if not any(x["codigo"] == "CFOP_UF" and x["nota"] == nd for x in self.conferidos):
                self.conferidos.append(dict(codigo="CFOP_UF", registro="C170", campo="CFOP", nota=nd, ref=self._ref,
                                            valor=", ".join(sorted({g(r, 11) for r in d if r[0] == "C170"})),
                                            motivo="Mantido o CFOP da nota (escolhido na tela): o PVA só dá "
                                                   "advertência, não impede a entrega."))
            return
        trocas, conferir, aliq = {}, set(), set()
        # nota sem itens (NF-e própria só com C190, ou a cópia já corrigida): o CFOP é o do resumo
        tem_itens = any(r[0] == "C170" for r in d)
        reg, n_cf, n_al, n_icms, n_cst = (("C170", 11, 14, 15, 10) if tem_itens else ("C190", 3, 4, 7, 2))
        for r in d:
            if r[0] != reg:
                continue
            cf = g(r, n_cf)
            if not re.fullmatch(r"[1256]\d{3}", cf or "") or (cf[0] in "15") == mesma:
                continue
            if (oper == "0") != (cf[0] in "12"):
                continue                                   # direção errada: é outra correção
            novo = {"1": "2", "2": "1", "5": "6", "6": "5"}[cf[0]] + cf[1:]
            if cf in CFOP_SEM_PAR or novo in CFOP_SEM_PAR:
                conferir.add(f"{cf} (não há par simples do outro lado)")
                continue
            if cf[0] == "5" and not tem_ie:
                conferir.add(f"{cf} (participante de outra UF sem IE)")
                continue
            self.mudou("CFOP_UF", r, f"CFOP (item {g(r, 2)})" if tem_itens else f"CFOP (resumo CST {g(r, 2)})",
                       cf, novo, nd)
            _s(r, n_cf, novo)
            trocas[cf] = novo
            al, icms, cst2 = round(num(g(r, n_al)), 2), num(g(r, n_icms)), g(r, n_cst)[-2:]
            if oper == "1" and icms > 0 and cst2 in CST_TRIBUTADO:
                if novo[0] == "5" and al in ALIQ_INTERESTADUAL:
                    aliq.add((cf, novo, al, "menor"))
                elif novo[0] == "6" and al not in ALIQ_INTERESTADUAL:
                    aliq.add((cf, novo, al, "maior"))
        if trocas and not tem_itens:
            self._juntar_c190(d)
        if trocas and propria:
            self._pendente(dict(
                codigo="CFOP_UF_CCE", registro="C170", campo="CFOP", nota=nd,
                valor=", ".join(f"{a} -> {b}" for a, b in sorted(trocas.items())), ref=self._ref + "#CFOP_UF_CCE",
                acoes=["resolvido", "manter_cfop"], fora_do_sped="CC-e",
                motivo="O programa trocou o CFOP no SPED porque a nota foi emitida com o CFOP da UF errada. A nota "
                       "autorizada continua com o CFOP antigo: emita CC-e trocando o CFOP, para o SPED e o XML "
                       "ficarem iguais. A CC-e corrige o CFOP, mas não corrige imposto nem alíquota."))
        for cf, novo, al, lado in sorted(aliq):
            if lado == "menor":
                motivo = (f"Operação interna ({novo}) com alíquota interestadual de {fv(al)}%: o ICMS pode ter saído a "
                          "menor. Confira a alíquota interna do produto; se faltou ICMS, emita nota complementar "
                          "(a CC-e não corrige alíquota) e recolha a diferença.")
            else:
                motivo = (f"Operação interestadual ({novo}) com alíquota de {fv(al)}%, que não é interestadual (4%, 7% "
                          "ou 12%): o ICMS pode ter saído a maior, e o DIFAL pode ser devido. Confira a nota.")
            # nota própria: o ICMS destacado na nota autorizada é o que vale e o que se recolhe; não vira pendência
            ref = self._ref + f"#CFOP_UF_ALIQUOTA|{cf}|{novo}|{al:.2f}"
            if not any(x.get("ref") == ref for x in self.conferidos):
                self.conferidos.append(dict(
                    codigo="CFOP_UF_ALIQUOTA", registro="C170", campo="ALIQ_ICMS", nota=nd, ref=ref,
                    valor=f"{cf} -> {novo}, {fv(al)}%",
                    motivo="Só informação: " + motivo.split(":")[0] + f", o ICMS pode ter saído a {lado}. O SPED "
                           "segue o ICMS destacado na nota autorizada, que é o que o Estado cobra." + (
                               " O ICMS a maior pode interessar à recuperação." if lado == "maior" else "")))
        if conferir:
            self.pendente.append(dict(
                codigo="CFOP_UF", registro="C170", campo="CFOP", nota=nd, valor=", ".join(sorted(conferir)),
                motivo="CFOP estadual com participante de outra UF (ou o contrário), mas a troca não é certa: venda "
                       "presencial a consumidor de outro estado é interna (5.xxx) e está certa; se a mercadoria foi "
                       "entregue em outro estado, emita CC-e com o CFOP 6.xxx. CFOP sem par do outro lado: confira "
                       "na Tabela de CFOP."))

    def _origem_item(self, cod_item) -> str:
        """Origem da mercadoria (1º dígito do CST) usada nas outras linhas do mesmo produto; sem dado, 0 (nacional)."""
        if not hasattr(self, "_orig"):
            cont = {}
            for r in self.L:
                if r and r[0] == "C170" and re.fullmatch(r"\d{3}", g(r, 10)) and cst_ok(g(r, 10)):
                    cont.setdefault(g(r, 3), Counter())[g(r, 10)[0]] += 1
            self._orig = {k: v.most_common(1)[0][0] for k, v in cont.items()}
        return self._orig.get(cod_item, "0")

    def _cst_corrigido(self, cst: str, cod_item) -> str | None:
        """CST inválido com correção pela regra:
        - 2 dígitos (sem a origem): 0 + CST;
        - CSOSN do fornecedor do Simples (101, 103, 201, 203, 900, ou origem + CSOSN em 4 dígitos): na entrada o
          destinatário escritura com a Tabela B; o crédito do Simples vai por ajuste (C197), então CST origem + 90.
        CSOSN que também é CST válido (102, 300, 400, 500) não é mexido: não dá para saber qual dos dois é."""
        if not cst or cst_ok(cst.zfill(3)):
            return None
        if re.fullmatch(r"\d{2}", cst) and cst_ok("0" + cst):
            return "0" + cst
        if re.fullmatch(r"\d{4}", cst) and cst[0] in "012345678" and cst[1:] in CSOSN:
            return cst[0] + "90"
        if cst in CSOSN:
            return self._origem_item(cod_item) + "90"
        return None

    # ------------------------------------------------------------------ C190 e totais da nota
    def _ncm_0200(self) -> dict:
        if getattr(self, "_ncm", None) is None:
            self._ncm = {g(r, 2): (g(r, 8), g(r, 3)) for r in self.L if r and r[0] == "0200"}
        return self._ncm

    def _red_pela_regra(self, c, c170, r190) -> tuple:
        """CST 20/70 com base igual à operação: o programa olha o NCM de cada produto do grupo (C170 ou XML) na regra
        de SC. Todos sem redução -> ('normal', motivo): a nota foi calculada sem redução e o CST vira x00/x10 sozinho.
        Cesta básica -> ('cesta', motivo, base sugerida). Sem NCM ou misturado -> fica para a tela."""
        from .sugestao_icms import classificar
        cst, cfop = g(r190, 2).zfill(3), g(r190, 3)
        dt = data(g(c, 10))
        dt = dt.isoformat() if dt else None
        uf = g(self.L[0], 9)
        itens = [self._ncm_0200().get(g(x, 3), ("", "")) for x in c170
                 if g(x, 10).zfill(3) == cst and g(x, 11) == cfop]
        if not c170 and self.con is not None and chave_ok(g(c, 9)):
            try:
                rs = self.con.execute("SELECT ncm, descricao, cst_icms FROM itens_nota WHERE origem='XML' AND chave=? "
                                      "AND cfop=?", (g(c, 9), cfop)).fetchall()
                itens = [(x[0] or "", x[1] or "") for x in rs if str(x[2] or "")[-2:] == cst[-2:]]
            except Exception:
                itens = []
        if not c170 and not itens and self.guardados.get(g(c, 9)):
            itens = [(x.get("ncm") or "", x.get("descricao") or "") for x in self.guardados[g(c, 9)]
                     if x.get("cfop") == cfop and str(x.get("cst") or "")[-2:] == cst[-2:]]
        self._ultima_classe = None
        if not itens or any(not n for n, _ in itens):
            return ("", "O programa não achou o NCM dos produtos desta nota (importe o XML para ele conferir sozinho).")
        cls = [classificar(n, dsc, cfop, dt, uf, consumidor=g(c, 5) == "65") for n, dsc in itens]
        self._ultima_classe = set(cls) if all(cls) else None
        if not all(cls):
            return ("", "")
        if all(x == "normal" for x in cls):
            return ("normal", "A nota foi calculada sem redução (base igual ao valor da operação) e nenhum produto do "
                              "grupo tem redução de base na regra de SC que o programa confere (cesta básica, RICMS/SC, "
                              "Anexo 2, art. 11-A): o CST passa para sem redução e o imposto não muda.")
        if all(x == "cesta" for x in cls):
            from .sugestao_icms import _base
            red = float((_base().cesta_icms or {}).get("reducao_base", 41.667))
            opr = num(g(r190, 5)) - num(g(r190, 9)) - num(g(r190, 11))
            base_red = fv(round(opr * (1 - red / 100), 2))
            if g(c, 3) == "0":
                return ("cesta", "Produtos da cesta básica de SC (RICMS/SC, Anexo 2, art. 11-A): a nota podia ter base "
                                 "reduzida (carga de 7%), mas saiu com a base cheia. O SPED segue a nota: troque o CST "
                                 "para sem redução e confira com a contadora se o ICMS pago a maior pode ser recuperado.")
            return ("cesta", "Produtos da cesta básica de SC (RICMS/SC, Anexo 2, art. 11-A): a base devia ser reduzida "
                             f"para a carga de 7%. Base pela regra: {base_red}.", base_red)
        nomes = {"st": "com ST", "isento": "isento", "cesta": "da cesta básica", "normal": "tributado sem redução",
                 "beneficio": "com possível benefício do Anexo 2", "reducao": "com redução do Anexo 2, art. 7º"}
        return ("", "Produtos com tratamento diferente no mesmo grupo: " + ", ".join(
            sorted({nomes[x] for x in cls})) + ". Abra a nota e corrija item a item.")

    def _red_sem_reducao(self, c, c170, r190, k_red, motivo, nd):
        cst = g(r190, 2).zfill(3)
        self._trocar_cst(c, c170, r190, cst[0] + {"20": "00", "70": "10"}.get(cst[1:], cst[1:]), k_red, motivo, nd,
                         "C190_RED_AUTO")

    def _trocar_cst(self, c, c170, r190, novo, k, motivo, nd, codigo):
        """Troca o CST de um grupo do C190 (e dos itens do grupo) pela regra; a tela mostra e permite desfazer."""
        cst, cfop = g(r190, 2).zfill(3), g(r190, 3)
        for x in c170:
            if g(x, 10).zfill(3) == cst and g(x, 11) == cfop and abs(num(g(x, 14)) - num(g(r190, 4))) < 0.005:
                _s(x, 10, novo)
        _s(r190, 2, novo)
        self.mudou(codigo, r190, f"CST_ICMS (CFOP {cfop})", cst, f"{novo}: {motivo}", nd)
        self.automaticos.append(dict(codigo=codigo, ref=k, nota=nd, valor=f"{cst} -> {novo}", cfop=cfop, motivo=motivo))
        if g(c, 3) == "0":
            self._info_cce(nd, cst, novo, cfop)

    def _reclass_com_icms(self, c, c170, r190, nd):
        """Reclassificação (CFOP 1.926/5.926) com ICMS destacado: o SPED segue a nota autorizada (o Estado cobra o
        que foi destacado), então nada muda no arquivo. Fica só a orientação para as próximas emissões."""
        cfop = g(r190, 3)
        ref = f"{self._ref}#RECLASS_ICMS|{cfop}"
        if not any(x.get("ref") == ref for x in self.conferidos):
            self.conferidos.append(dict(
                codigo="RECLASS_ICMS", registro="C190", campo="VL_ICMS", nota=nd, ref=ref,
                valor=f"CST {g(r190, 2)}, base {g(r190, 6)}, {g(r190, 4)}%, ICMS {g(r190, 7)}",
                motivo="Só informação: nota de reclassificação (CFOP 1.926/5.926) emitida com ICMS destacado. O SPED "
                       "segue a nota autorizada, porque o Estado cobra o que foi destacado. Oriente o cliente a "
                       "emitir as próximas reclassificações sem destaque, para não pagar duas vezes."))

    def _reclass_pares(self):
        """Reclassificação (ex.: peça inteira em cortes) sai em duas notas próprias: a saída 5.926 e a entrada 1.926,
        com o mesmo valor. Confere se cada ponta tem a outra no arquivo e se o ICMS das duas é igual. Nada muda no
        SPED (vale a nota autorizada): fica só a informação, para o escritório conferir e orientar o cliente."""
        lados = {"1": [], "0": []}                 # IND_OPER 1 = saída 5.926; 0 = entrada 1.926
        for i100, filhos in documentos(self.L):
            c = self.L[i100]
            if g(c, 3) != "0" or g(c, 6) in CANC:
                continue
            cf = "5926" if g(c, 2) == "1" else "1926"
            r926 = [self.L[j] for j in filhos if self.L[j][0] == "C190" and g(self.L[j], 3) == cf]
            if r926:
                lados[g(c, 2)].append(dict(nd=g(c, 8), dt=data(g(c, 10)), ref=ref_nota(c),
                                           valor=round(sum(num(g(r, 5)) for r in r926), 2),
                                           icms=round(sum(num(g(r, 7)) for r in r926), 2)))
        if not lados["1"] and not lados["0"]:
            return
        livres = list(lados["0"])
        for s in lados["1"]:
            iguais = [e for e in livres if abs(e["valor"] - s["valor"]) <= TOL]
            if not iguais:
                continue
            e = min(iguais, key=lambda e: abs((e["dt"] - s["dt"]).days) if e["dt"] and s["dt"] else 999)
            livres.remove(e)
            s["par"] = e["par"] = True
            if abs(e["icms"] - s["icms"]) > TOL:
                self.conferidos.append(dict(
                    codigo="RECLASS_PAR_ICMS", registro="C190", campo="VL_ICMS", nota=f"{s['nd']} / {e['nd']}",
                    ref=f"{s['ref']}#RECLASS_PAR_ICMS", valor=f"ICMS 5.926 {fv(s['icms'])} x 1.926 {fv(e['icms'])}",
                    motivo="Só informação: as duas notas da reclassificação têm o mesmo valor, mas ICMS diferente. O "
                           "SPED segue as notas autorizadas, então o débito da saída e o crédito da entrada não se "
                           "anulam. Oriente o cliente a emitir as duas iguais (o certo é sem destaque)."))
        tot = {k: fv(sum(x["valor"] for x in v)) for k, v in lados.items()}
        for k, outro in (("1", "1.926 (entrada)"), ("0", "5.926 (saída)")):
            for x in lados[k]:
                if x.get("par"):
                    continue
                cf = "5.926" if k == "1" else "1.926"
                self.conferidos.append(dict(
                    codigo="RECLASS_SEM_PAR", registro="C100", campo="CFOP", nota=x["nd"],
                    ref=f"{x['ref']}#RECLASS_SEM_PAR", valor=f"{cf} {fv(x['valor'])}",
                    motivo=f"Só informação: nota de reclassificação {cf} sem a nota {outro} de mesmo valor neste "
                           f"arquivo (total do mês: 5.926 {tot['1']}, 1.926 {tot['0']}). Confira se a outra nota foi "
                           "emitida, se ficou para o mês seguinte ou se saiu com valor diferente. Se só uma das "
                           "pontas tiver ICMS destacado, o imposto não se anula."))

    def _aliq_zero(self, c, c170, r190, nd):
        """CST 00/10/20/70 com alíquota e ICMS zerados (advertência do PVA). O imposto não muda; muda o CST:
        - CFOP 1.926/5.926 (reclassificação, sem circulação) -> x90;
        - entrada de terceiro sem crédito: CFOP de compra com ST (x403) ou produtos com ST pelo NCM -> x60; demais -> x90;
        - nota própria: produtos todos isentos -> x40, todos com ST -> x60; tributado fica na tela (ICMS que faltou)."""
        cst, cfop = g(r190, 2).zfill(3), g(r190, 3)
        k = f"{self._ref}#ZERO|{cst}|{cfop}"
        oper, emit = g(c, 2), g(c, 3)
        regra = self._red_pela_regra(c, c170, r190) if cfop[1:] not in ("926",) else ("", "")
        cls = getattr(self, "_ultima_classe", None)
        novo, motivo = None, ""
        if cfop[1:] == "926":
            novo, motivo = "90", ("Reclassificação de mercadoria (CFOP 1.926/5.926) não é operação com ICMS: a nota não "
                                  "destaca imposto, então o CST certo é 90 (outras) com alíquota zero.")
        elif oper == "0" and emit == "1":
            if cfop[1:] in ("403", "405") or cls == {"st"}:
                novo, motivo = "60", ("Entrada de mercadoria com ST e sem crédito de ICMS: CST 60 (ICMS cobrado "
                                      "anteriormente por substituição tributária).")
            else:
                novo, motivo = "90", ("Entrada sem destaque de ICMS (sem crédito): CST 90 (outras) com alíquota zero; o "
                                      "crédito não muda.")
        elif cls == {"isento"}:
            novo, motivo = "40", "Todos os produtos do grupo são isentos pela regra de SC (Anexo 2, arts. 1º e 2º): CST 40."
        elif cls == {"st"}:
            novo, motivo = "60", "Todos os produtos do grupo têm ST em SC (Anexo 1-A): CST 60, sem ICMS próprio."
        esc = self.escolhas.get(k, {})
        if novo and esc.get("acao") != "desfazer":
            self._trocar_cst(c, c170, r190, cst[0] + novo, k, motivo, nd, "ALIQ_ZERO_AUTO")
            return
        nota_txt = ("Nota própria sem ICMS em operação que parece tributada: abra a nota e confira os itens (a coluna "
                    "'Sugerido pela regra' mostra o CST e a alíquota). Se faltou ICMS, a correção é nota complementar; "
                    "se o produto é isento ou tem ST, troque o CST e emita CC-e.") if emit == "0" else (
                    "Abra a nota e confira os itens: a coluna 'Sugerido pela regra' mostra o CST e a alíquota.")
        self.pendente.append(dict(codigo="ALIQ_ICMS_ZERO", registro="C190", campo="CST_ICMS", valor=cst, nota=nd,
                                  ref_nota=self._ref, regra=regra[1] if regra else "",
                                  motivo=f"CST {cst} (CFOP {cfop}) com alíquota e ICMS zerados. " + nota_txt))

    def _resumo(self, d, nd) -> list[list[str]]:
        c = d[0]
        sit = g(c, 6)
        c170 = [r for r in d if r[0] == "C170"]
        c190 = [r for r in d if r[0] == "C190"]
        if c170:
            grupos = {}
            for r in c170:
                k = (g(r, 10).zfill(3), g(r, 11), round(num(g(r, 14)), 2))
                s = grupos.setdefault(k, dict(merc=0.0, desc=0.0, bc=0.0, icms=0.0, bcst=0.0, st=0.0, ipi=0.0))
                for nome, n in (("merc", 7), ("desc", 8), ("bc", 13), ("icms", 15), ("bcst", 16), ("st", 18), ("ipi", 24)):
                    s[nome] += num(g(r, n))
            velhos = {}
            for r in c190:
                k = (g(r, 2).zfill(3), g(r, 3), round(num(g(r, 4)), 2))
                velhos[k] = None if k in velhos else r       # combinação repetida: refaz
            iguais = lambda k: velhos.get(k) is not None and all(  # noqa: E731
                abs(num(g(velhos[k], n)) - grupos[k][nome]) <= TOL
                for n, nome in ((6, "bc"), (7, "icms"), (8, "bcst"), (9, "st")))
            if set(velhos) != set(grupos) or not all(iguais(k) for k in grupos):
                manter = {k: velhos[k] for k in grupos if iguais(k)}
                fixo = sum(num(g(r, 5)) for r in manter.values())
                novos_k = [k for k in sorted(grupos) if k not in manter]
                base = {k: grupos[k]["merc"] - grupos[k]["desc"] + grupos[k]["st"] + grupos[k]["ipi"] for k in novos_k}
                resto = round(num(g(c, 12)) - fixo - sum(base.values()), 2)
                soma = sum(base.values())
                novas, acum = {}, 0.0
                for n, k in enumerate(novos_k):
                    parte = resto - acum if n == len(novos_k) - 1 else round(
                        resto * (base[k] / soma if soma else 1 / len(novos_k)), 2)
                    acum += parte
                    s = grupos[k]
                    red = max(0.0, s["merc"] - s["desc"] - s["bc"]) if k[0][-2:] in ("20", "70") else 0.0
                    obs = g(velhos[k], 12) if velhos.get(k) else ""
                    novas[k] = ["C190", k[0], k[1], fv(k[2]), fv(base[k] + parte), fv(s["bc"]), fv(s["icms"]),
                                fv(s["bcst"]), fv(s["st"]), fv(red), fv(s["ipi"]), obs]
                linhas = [manter.get(k) or novas[k] for k in sorted(grupos)]
                # C190 novos entram no lugar dos antigos (os C191 dos antigos saem: o PVA refaz o FCP se houver)
                pos = next((n for n, r in enumerate(d) if r[0] >= "C190"), len(d))
                d = [r for r in d[:pos] if r[0] not in ("C190", "C191")] + linhas + \
                    [r for r in d[pos:] if r[0] not in ("C190", "C191")]
                self.mudou("C190_SOMA_C170", c, "C190", f"{len(c190)} linhas",
                           f"refeito pelos itens ({len(linhas)} linhas)", nd)
                c190 = linhas
            merc = sum(num(g(r, 7)) for r in c170)
            if abs(merc - num(g(c, 16))) > TOL:
                self.mudou("C100_VL_MERC", c, "VL_MERC", g(c, 16), fv(merc), nd)
                _s(c, 16, fv(merc))
        for r in c190:
            if g(r, 3)[1:] == "926" and sit not in CANC and num(g(r, 7)) > 0:
                self._reclass_com_icms(c, c170, r, nd)
            if g(r, 2)[-2:] in ("00", "10", "20", "70") and sit not in CANC and num(g(r, 4)) <= 0 \
                    and num(g(r, 7)) <= 0:
                self._aliq_zero(c, c170, r, nd)
            if g(r, 2)[-2:] in ("20", "70") and sit in ("00", "01") and num(g(r, 10)) <= 0:
                red = round(num(g(r, 5)) - num(g(r, 6)) - num(g(r, 9)) - num(g(r, 11)), 2)
                if red > 0:
                    self.mudou("C190_RED_BC", r, "VL_RED_BC", g(r, 10), fv(red), nd)
                    _s(r, 10, fv(red))
                else:
                    k_red = f"{self._ref}#RED|{g(r, 2).zfill(3)}|{g(r, 3)}|{num(g(r, 4)):.2f}"
                    regra = self._red_pela_regra(c, c170, r)
                    if regra[0] == "normal" and k_red not in self.escolhas:
                        self._red_sem_reducao(c, c170, r, k_red, regra[1], nd)
                        continue
                    compra = g(c, 3) == "1" and g(c, 2) == "0" and self.sefaz and g(c, 9) in self.sefaz.notas
                    if (g(c, 3) == "0" or compra) and k_red not in self.escolhas:
                        # nota própria (ou compra conferida com a SEFAZ): o ICMS destacado na nota autorizada é o que vale (o Estado cobra o que foi
                        # destacado); base cheia = sem redução, então só o CST muda, com desfazer na tela
                        if compra:
                            self._red_sem_reducao(c, c170, r, k_red, "O fornecedor destacou o ICMS sobre a base cheia: o "
                                                  "crédito segue o destacado, então o CST passa para sem redução e o valor não "
                                                  "muda." + (" É produto da cesta básica de SC, que podia ter base reduzida: só "
                                                             "aviso." if regra[0] == "cesta" else ""), nd)
                            continue
                        info = (" Pela regra de SC a base podia ser reduzida (" + regra[1].split(":")[0] + "); o ICMS a "
                                "maior pode interessar à recuperação.") if regra[0] == "cesta" else ""
                        self._red_sem_reducao(c, c170, r, k_red, "Nota própria com base cheia: o ICMS destacado na nota "
                                              "é o que vale, então o CST passa para sem redução e o imposto não muda."
                                              + info, nd)
                        continue
                    self.pendente.append(dict(
                        codigo="C190_RED_BC", registro="C190", campo="CST_ICMS", valor=g(r, 2), nota=nd,
                        regra=regra[1], base_sugerida=regra[2] if len(regra) > 2 else None,
                        ref=k_red,
                        acoes=["cst_sem_reducao"] + (["base_reduzida"] if g(c, 2) == "0" else []),
                        cfop=g(r, 3), aliq=fv(num(g(r, 4))), vl_opr=g(r, 5), vl_bc=g(r, 6),
                        motivo="CST 20/70 sem redução da base (base igual à operação): o CST "
                               "certo é outro ou falta reduzir a base. Confira a nota no sistema."))
        c190 = [r for r in d if r[0] == "C190"]
        juntos = {}
        for r in c190:                    # troca de CST pode repetir CST/CFOP/alíquota de outra linha: junta as duas
            k = (g(r, 2).zfill(3), g(r, 3), round(num(g(r, 4)), 2))
            if k in juntos:
                a = juntos[k]
                for n in range(5, 12):
                    _s(a, n, fv(num(g(a, n)) + num(g(r, n))))
                d = [x for x in d if x is not r]
                self.mudou("C190_JUNTOU", a, f"C190 {k[0]}/{k[1]}/{fv(k[2])}%", "2 linhas", "1 linha (somadas)", nd)
            else:
                juntos[k] = r
        c190 = list(juntos.values())
        ano = data(g(self.L[0], 4)).year if data(g(self.L[0], 4)) else 2026
        if c190 and ano <= 2026:
            dif = round(num(g(c, 12)) - sum(num(g(r, 5)) for r in c190), 2)
            if abs(dif) > TOL:
                maior = max(c190, key=lambda r: num(g(r, 5)))
                novo = round(num(g(maior, 5)) + dif, 2)
                if novo >= 0:
                    self.mudou("C100_VL_DOC_C190", maior, "VL_OPR", g(maior, 5), fv(novo), nd)
                    _s(maior, 5, fv(novo))
        if c190:
            for campo, n, m in (("VL_BC_ICMS", 21, 6), ("VL_ICMS", 22, 7), ("VL_BC_ICMS_ST", 23, 8), ("VL_ICMS_ST", 24, 9),
                                ("VL_IPI", 25, 11)):
                tot = sum(num(g(r, m)) for r in c190)
                if g(c, n) != "" and abs(num(g(c, n)) - tot) > TOL:
                    self.mudou("C100_SOMA_C190", c, campo, g(c, n), fv(tot), nd)
                    _s(c, n, fv(tot))
        return d

    # ------------------------------------------------------------------ cadastros
    def _usos(self):
        uso = defaultdict(set)
        for r in self.L:
            reg = r[0]
            if reg == "C100" and g(r, 4):
                uso["0150"].add(g(r, 4))
            elif reg == "C113":
                uso["0150"].add(g(r, 4))
            elif reg == "C170":
                uso["0200"].add(g(r, 3))
                uso["0190"].add(g(r, 6))
                if g(r, 12):
                    uso["0400"].add(g(r, 12))
            elif reg == "0200":
                uso["0190"].add(g(r, 6))
            elif reg == "0220":
                uso["0190"].add(g(r, 2))
            elif reg == "C110":
                uso["0450"].add(g(r, 2))
            elif reg in ("C190",) and g(r, 12):
                uso["0460"].add(g(r, 12))
            elif reg == "C195":
                uso["0460"].add(g(r, 2))
            elif reg in ("H010", "K200", "K230", "1105"):
                uso["0200"].add(g(r, 2))
        return uso

    def _pos_cad(self, reg: str) -> int:
        """Posição para inserir um cadastro novo do registro reg, na ordem do bloco 0."""
        ordem = ["0000", "0001", "0002", "0005", "0015", "0100", "0150", "0175", "0190", "0200", "0205", "0206", "0210",
                 "0220", "0221", "0300", "0305", "0400", "0450", "0460", "0500", "0600", "0990"]
        antes = set(ordem[:ordem.index(reg) + 1])
        if reg == "0200":
            antes |= {"0205", "0206", "0210", "0220", "0221"}
        elif ordem.index(reg) > ordem.index("0221"):
            antes |= {"0205", "0206", "0210", "0220", "0221"}
        if ordem.index(reg) > ordem.index("0175"):
            antes.add("0175")
        pos = 1
        for i, r in enumerate(self.L):
            if r[0][0] != "0":
                break
            if r[0] in antes:
                pos = i + 1
        return pos

    def _cadastros_faltando(self):
        uso = self._usos()
        tem = {reg: {g(r, 2) for r in self.L if r[0] == reg} for reg in ("0150", "0190", "0200", "0400", "0450", "0460")}
        # unidade
        for u in sorted(uso["0190"] - tem["0190"] - {""}):
            novo = ["0190", u, u]
            self.L.insert(self._pos_cad("0190"), novo)
            self.mudou("0190_FALTA", novo, "UNID", "não cadastrada", u)
        # produto: pela descrição do item no C170 ou no XML
        falta = uso["0200"] - tem["0200"] - {""}
        if falta:
            info = {}
            atual = None
            for r in self.L:
                if r[0] == "C100":
                    atual = r
                elif r[0] == "C170" and g(r, 3) in falta and g(r, 3) not in info:
                    x = self._item_xml(atual, r)
                    info[g(r, 3)] = (g(r, 4) or x.get("descricao") or g(r, 3), g(r, 6) or "UN", x.get("ncm") or "")
            for cod in sorted(falta):
                desc, unid, ncm = info.get(cod, (cod, "UN", ""))
                novo = ["0200", cod, desc[:255].strip(), "", "", unid, "00", ncm, "", "", "", "", ""]
                self.L.insert(self._pos_cad("0200"), novo)
                self.mudou("0200_FALTA", novo, "COD_ITEM", "não cadastrado", f"{cod} criado ({desc[:40]})")
        for nat in sorted(uso["0400"] - tem["0400"] - {""}):
            novo = ["0400", nat, f"CFOP {nat}" if nat.isdigit() else nat]
            self.L.insert(self._pos_cad("0400"), novo)
            self.mudou("0400_FALTA", novo, "COD_NAT", "não cadastrada", nat)
        for cod in sorted(uso["0450"] - tem["0450"] - {""}):
            txt = next((g(r, 3) for r in self.L if r[0] == "C110" and g(r, 2) == cod and g(r, 3)), "") or f"Informação {cod}"
            novo = ["0450", cod, txt[:255].strip()]
            self.L.insert(self._pos_cad("0450"), novo)
            self.mudou("0450_FALTA", novo, "COD_INF", "não cadastrada", cod)
        for cod in sorted(uso["0460"] - tem["0460"] - {""}):
            novo = ["0460", cod, f"Observação {cod}"]
            self.L.insert(self._pos_cad("0460"), novo)
            self.mudou("0460_FALTA", novo, "COD_OBS", "não cadastrada", cod)
            self.pendente.append(dict(codigo="0460_FALTA", registro="0460", campo="TXT", valor=cod,
                                      motivo="Observação criada sem o texto: preencha no sistema."))

    def _item_xml(self, c100, c170) -> dict:
        if not self.con or c100 is None:
            return {}
        try:
            r = self.con.execute("SELECT ncm, descricao FROM itens_nota WHERE origem='XML' AND chave=? AND num_item=?",
                                 (g(c100, 9), g(c170, 2))).fetchone()
        except Exception:
            return {}
        return dict(r) if r else {}

    def _cadastros_repetidos(self):
        filhos_de = {"0150": ("0175",), "0200": ("0205", "0206", "0210", "0220", "0221")}
        for reg in ("0150", "0190", "0200", "0400", "0450", "0460"):
            filhos = filhos_de.get(reg, ())
            vistos = {}                     # código -> (linha, posição do primeiro)
            i = 0
            while i < len(self.L):
                r = self.L[i]
                if r[0] != reg:
                    i += 1
                    continue
                cod = g(r, 2)
                fim = i + 1
                while fim < len(self.L) and self.L[fim][0] in filhos:
                    fim += 1
                if cod not in vistos:
                    vistos[cod] = "|".join(r)
                    i = fim
                    continue
                if "|".join(r) != vistos[cod]:
                    self.pendente.append(dict(codigo=f"{reg}_REPETIDO", registro=reg, campo="código", valor=cod,
                                              motivo="Cadastrado duas vezes com dados diferentes: escolha um no sistema."))
                    i = fim
                    continue
                # repetido igual: sai; os filhos que o primeiro não tem passam para ele
                meus = self.L[i + 1:fim]
                del self.L[i:fim]
                self.mudou(f"{reg}_REPETIDO", r, "código", cod, "repetido igual: excluído")
                k = next(n for n, x in enumerate(self.L) if x[0] == reg and g(x, 2) == cod)
                fk = k + 1
                while fk < len(self.L) and self.L[fk][0] in filhos:
                    fk += 1
                tem = {"|".join(x) for x in self.L[k + 1:fk]}
                novos = sorted((x for x in meus if "|".join(x) not in tem), key=lambda x: x[0])
                if novos:
                    juntos = sorted(self.L[k + 1:fk] + novos, key=lambda x: x[0])
                    self.L[k + 1:fk] = juntos
                    i += len(novos)

    def _cadastros_sem_uso(self):
        uso = self._usos()
        for i, r in enumerate(self.L):
            if r is None:
                continue
            reg = r[0]
            if reg in ("0150", "0190", "0200", "0400", "0450", "0460") and g(r, 2) not in uso[reg]:
                self.L[i] = None
                k = i + 1
                filhos = {"0150": ("0175",), "0200": ("0205", "0206", "0210", "0220", "0221")}.get(reg, ())
                while k < len(self.L) and self.L[k] is not None and self.L[k][0] in filhos:
                    self.L[k] = None
                    k += 1
                self.mudou(f"{reg}_NAO_USADO", r, "código", g(r, 2), "não usado: excluído")
        self._compactar()
        # unidade que só era usada por produto excluído
        uso = self._usos()
        for i, r in enumerate(self.L):
            if r[0] == "0190" and g(r, 2) not in uso["0190"]:
                self.L[i] = None
                self.mudou("0190_NAO_USADO", r, "código", g(r, 2), "não usado: excluído")
        self._compactar()

    # ------------------------------------------------------------------ apuração
    def _cod_receita(self):
        """E116 com código de receita fora da tabela da UF. Em SC são 9 dígitos: receita (4) + classe de vencimento (5),
        que depende da empresa (está no DARE). Vem da tela (escolha "E116#<receita>") ou do mês anterior (lembrado)."""
        uf = g(self.L[0], 9)
        for r in self.L:
            if r[0] != "E116" or cod_rec_ok(uf, g(r, 5)):
                continue
            atual = g(r, 5)
            ref = f"E116#{atual}"
            e = self.escolhas.get(ref) or {}
            novo = re.sub(r"\D", "", str(e.get("codigo") or ""))
            if e.get("acao") == "cod_rec" and cod_rec_ok(uf, novo):
                self.mudou("E116_COD_REC", r, "COD_REC", atual, novo + (" (o mesmo do mês anterior desta empresa)"
                                                                      if e.get("lembrado") else " (informado na tela)"))
                _s(r, 5, novo)
                if uf == "SC" and novo[4:] in CLASSES_VENCIDAS_SC:
                    self.conferidos.append(dict(
                        codigo="E116_COD_REC", registro="E116", campo="COD_REC", valor=novo, nota="", ref=ref + "#CLASSE",
                        motivo=f"Confira a classe {novo[4:]}: {CLASSES_VENCIDAS_SC[novo[4:]]} Compare com o código "
                               "do DARE e, se for outro, informe de novo na tela."))
                continue
            sug = sugerir_cod_rec_sc(atual, g(r, 4), g(self.L[0], 5)) if uf == "SC" else None
            self.pendente.append(dict(
                codigo="E116_COD_REC", registro="E116", campo="COD_REC", valor=atual, nota="", ref=ref,
                acoes=["cod_rec"], receita=atual[:4], sugerido=sug[0] if sug else None,
                sugerido_motivo=sug[1] if sug else None,
                motivo="Em SC o código de receita do E116 tem 9 dígitos: os 4 da receita (1449 ICMS normal, 1473 ICMS-ST) "
                       "+ os 5 da classe de vencimento (Portaria SEF 287/2011), ex.: 144910111. O código completo está no "
                       "DARE do ICMS da empresa. Informe na tela: o programa lembra para os próximos meses desta empresa."))

    def _apuracao(self):
        idx = [i for i, r in enumerate(self.L) if r[0] == "E110"]
        if not idx:
            return
        e = self.L[idx[0]]
        deb1, cred1 = self._icms()
        v = {k: num(g(e, k)) for k in range(2, 16)}
        antes = dict(v)
        outros = bool({r[0] for r in self.L} & DOCS_ICMS)
        if outros:
            v[2] += deb1 - self.deb0
            v[6] += cred1 - self.cred0
        else:
            v[2], v[6] = deb1, cred1
        aj1 = self._ajustes_doc()
        v[7] += aj1 - self.aj0
        self.deb0, self.cred0, self.aj0 = deb1, cred1, aj1     # a próxima volta soma só o que mudar nela
        aj = defaultdict(float)
        for r in self.L:
            if r[0] == "E111" and len(g(r, 2)) == 8:
                aj[g(r, 2)[3]] += num(g(r, 4))
        for n, t in ((4, "0"), (5, "1"), (8, "2"), (9, "3"), (12, "4")):
            v[n] = aj[t]
        saldo = (v[2] + v[3] + v[4] + v[5]) - (v[6] + v[7] + v[8] + v[9] + v[10])
        v[11] = max(saldo, 0.0)
        v[13] = max(v[11] - v[12], 0.0)
        v[14] = max(-saldo, 0.0)
        nomes = {2: "VL_TOT_DEBITOS", 4: "VL_TOT_AJ_DEBITOS", 5: "VL_ESTORNOS_CRED", 6: "VL_TOT_CREDITOS", 7: "VL_AJ_CREDITOS",
                 8: "VL_TOT_AJ_CREDITOS", 9: "VL_ESTORNOS_DEB", 11: "VL_SLD_APURADO", 12: "VL_TOT_DED",
                 13: "VL_ICMS_RECOLHER", 14: "VL_SLD_CREDOR_TRANSPORTAR"}
        for n, nome in nomes.items():
            if abs(v[n] - antes[n]) > TOL:
                self.mudou("E110", e, nome, g(e, n), fv(v[n]))
                _s(e, n, fv(v[n]))
        alvo = v[13] + v[15]
        e116 = [r for r in self.L if r[0] == "E116"]
        tot = sum(num(g(r, 3)) for r in e116)
        if abs(tot - alvo) > TOL:
            if e116:
                r = e116[0]
                novo = max(0.0, num(g(r, 3)) + alvo - tot)
                self.mudou("E116_SOMA", r, "VL_OR", g(r, 3), fv(novo))
                _s(r, 3, fv(novo))
            else:
                self.pendente.append(dict(codigo="E116_SOMA", registro="E116", campo="VL_OR", valor=fv(alvo),
                                          motivo="Há ICMS a recolher e não há E116: inclua a obrigação (código de receita "
                                                 "e vencimento) no sistema ou no PVA."))
        if abs(v[13] - antes[13]) > TOL:
            self.pendente.append(dict(codigo="E110", registro="E110", campo="VL_ICMS_RECOLHER",
                                      valor=f"{fv(antes[13])} -> {fv(v[13])}",
                                      motivo="O ICMS a recolher mudou: confira o recolhimento (DARE) do mês."))
        if abs(v[14] - antes[14]) > TOL:
            self.pendente.append(dict(codigo="E110", registro="E110", campo="VL_SLD_CREDOR_TRANSPORTAR",
                                      valor=f"{fv(antes[14])} -> {fv(v[14])}",
                                      motivo="O saldo credor mudou: o saldo credor anterior do mês seguinte também muda."))

    # ------------------------------------------------------------------ contagens
    def _contagens(self):
        corpo = [r for r in self.L if r[0][0] != "9"]
        antiga = [g(r, 2) for r in self.L if r[0] == "9900"]
        bloco = Counter(r[0][0] for r in corpo)
        for r in corpo:
            if len(r[0]) == 4 and r[0].endswith("990") and g(r, 2) != str(bloco[r[0][0]]):
                self.mudou("CONTAGEM", r, "QTD_LIN", g(r, 2), bloco[r[0][0]])
                _s(r, 2, bloco[r[0][0]])
        presentes = list(dict.fromkeys([r[0] for r in corpo] + ["9001", "9900", "9990", "9999"]))
        if antiga and antiga == sorted(antiga):
            ordem = sorted(presentes)
        else:
            ordem = [x for x in antiga if x in presentes] + [x for x in presentes if x not in antiga]
        cont = Counter(r[0] for r in corpo)
        cont.update({"9001": 1, "9990": 1, "9999": 1})
        cont["9900"] = len(ordem)
        nove1 = next((r for r in self.L if r[0] == "9001"), ["9001", "0"])
        l9900 = [["9900", reg, str(cont[reg])] for reg in ordem]
        bloco9 = [nove1] + l9900 + [["9990", str(len(l9900) + 3)]]
        novo = corpo + bloco9 + [["9999", str(len(corpo) + len(bloco9) + 1)]]
        velho = ["|".join(r) for r in self.L if r[0][0] == "9"]
        if velho != ["|".join(r) for r in novo if r[0][0] == "9"]:
            self.mudou("CONTAGEM", ["9900"], "bloco 9", "recontado", "ok")
        self.L[:] = novo


def _credito_lembrado(cnpj: str, escolhas: dict, ref: str, nome: str) -> str:
    """A decisão da empresa sobre o crédito de um tipo de compra (com ST ou de produto isento na venda): a da tela, ou a guardada de uma validação anterior."""
    from .uso_consumo import carregar, gravar
    mem = carregar(cnpj)
    acao = (escolhas.get(ref) or {}).get("acao")
    if acao and acao != mem.get(nome):
        mem[nome] = acao
        gravar(cnpj, mem)
    return acao or mem.get(nome) or ""


def validar_e_corrigir(path: Path, saida: Path, con=None, empresa_id: int | None = None,
                       escolhas: dict | None = None, com_sefaz: bool = False) -> dict:
    """Valida, corrige o que tem correção pela regra, grava o arquivo corrigido e valida de novo. com_sefaz: cruza também
    com as notas da SEFAZ importadas do mesmo mês (ver sefaz_sped.py)."""
    brutas, enc, nl = ler(path)
    L = campos(brutas)
    from .validador_sped import Validador, comparar
    antes = Validador([list(r) for r in L], brutas).executar()
    apur0 = resumo_apuracao(L)
    escolhas = {} if escolhas is None else escolhas
    from .uso_consumo import automaticas, vendas_com_debito
    sefaz = None
    if com_sefaz:
        from . import sefaz_sped
        from .itens_sefaz import ItensSefaz
        sefaz = sefaz_sped.abrir(L, con, empresa_id, escolhas)
        if sefaz:                              # primeiro compara o produto de cada compra com o da nota
            sefaz.produtos_sped = ItensSefaz(sefaz, escolhas)
            sefaz.produtos_sped.aplicar(L)
    L0 = [list(r) for r in L]                  # o Corretor muda L no lugar
    automaticas(L0, escolhas, con, empresa_id)
    c = Corretor(L, con, empresa_id, escolhas, sefaz)
    c.st_acao = _credito_lembrado(g(L[0], 7) if L else "", escolhas, ST_CREDITO, "st_credito")
    c.isento_acao = _credito_lembrado(g(L[0], 7) if L else "", escolhas, ISENTO_CREDITO, "isento_credito")
    c.ja_reduzido = c._ja_reduzido()
    c.proporcional_acao = _credito_lembrado(g(L[0], 7) if L else "", escolhas, PROPORCIONAL_CREDITO, "proporcional_credito")
    from .uso_consumo import carregar, gravar, parte_reduzida
    c.isento_mem = dict(carregar(g(L[0], 7) if L else "").get("isento_itens") or {})
    isento_mem0 = dict(c.isento_mem)
    c.proporcional_mem = dict(carregar(g(L[0], 7) if L else "").get("proporcional_itens") or {})
    proporcional_mem0 = dict(c.proporcional_mem)
    c.vendas_reduzidas = parte_reduzida(L0, con, empresa_id)
    c.vendas_icms = vendas_com_debito(L0, con, empresa_id)
    if sefaz:
        sefaz.compra_isenta = c.compra_isenta
        sefaz.compra_reduzida = c.compra_reduzida
    for _ in range(3):                         # uma correção pode revelar outra (ex.: C190 refeito -> C100)
        n = len(c.log)
        c.executar()
        if len(c.log) == n:
            break
    if c.isento_mem != isento_mem0:
        gravar(g(L[0], 7), dict(carregar(g(L[0], 7)), isento_itens=c.isento_mem))
    if c.proporcional_mem != proporcional_mem0:
        gravar(g(L[0], 7), dict(carregar(g(L[0], 7)), proporcional_itens=c.proporcional_mem))
    if sefaz:
        sefaz.produtos_sped.registrar(c)
    depois = validar_linhas(c.L)
    guardar_itens(g(L[0], 7) if L else "", c.itens_tirados)
    saida.parent.mkdir(parents=True, exist_ok=True)
    gravar_sped(saida, ["|" + "|".join(r) + "|" for r in c.L], nl)
    log = [m for m in c.log if not (m["codigo"] == "CONTAGEM" and m["antes"] == "recontado" and m["depois"] == "ok")
           ] + [m for m in c.log if m["codigo"] == "CONTAGEM" and m["antes"] == "recontado"][:1]
    cobertos = {(p["codigo"], p.get("nota")) for p in c.pendente} | {p["codigo"] for p in c.pendente} | c.tela_ok
    refs_por_nota = defaultdict(set)
    for i100, _ in documentos(c.L):
        refs_por_nota[g(c.L[i100], 8)].add(ref_nota(c.L[i100]))
    for e in depois.get("ocorrencias", []):     # erro que ficou sem regra de correção também vai para a lista
        if e.get("codigo") in cobertos or (e.get("codigo"), e.get("nota")) in cobertos:
            continue
        c.pendente.append(dict(codigo=e.get("codigo"), registro=e.get("registro"), campo=e.get("campo"),
                               valor=e.get("valor"), nota=e.get("nota"), linha=e.get("linha"),
                               motivo="O programa ainda não tem correção automática para este caso: "
                                      + (e.get("msg") or e.get("mensagem") or "") + " Corrija no sistema de origem."))
    for p in c.pendente:                         # toda pendência de nota pode abrir a nota na tela
        if p.get("nota") and not p.get("ref_nota") and len(refs_por_nota.get(p["nota"], ())) == 1:
            p["ref_nota"] = next(iter(refs_por_nota[p["nota"]]))
            if p["motivo"].startswith("O programa ainda não tem correção automática"):
                p["motivo"] = p["motivo"].replace(" Corrija no sistema de origem.", " Abra a nota e corrija pela tela "
                                                  "(a coluna 'Sugerido pela regra' ajuda), ou corrija no sistema de origem.")
    vistos, pend = set(), []
    for p in c.pendente:
        k = (p["codigo"], p["campo"], p.get("valor"), p.get("nota"))
        if k not in vistos:
            vistos.add(k)
            pend.append(p)
    quadro, apur1 = sefaz.quadro(c.L) if sefaz else None, resumo_apuracao(c.L)
    if quadro:
        quadro["simples"] = c.simples.lista(c.L, {g(r, 2): (g(r, 3), g(r, 5) or g(r, 6)) for r in c.L if r[0] == "0150"}
                                            ) if c.simples else None
        quadro["icms_mes"] = sefaz.icms_do_mes(c.L, quadro, apur1["icms"])
        quadro["produtos"] = sefaz.produtos_sped.quadro()
        if not quadro.get("sem_notas"):
            quadro["avaliacao"] = sefaz.avaliacao.resumo(c.L)
    return dict(arquivo=saida, antes=antes, depois=depois, mudancas=log, pendentes=pend, conferidos=c.conferidos,
                apuracao=dict(antes=apur0, depois=apur1),
                st_credito=dict(ref=ST_CREDITO, acao=c.st_acao, **{pre + campo: v for pre, q in (
                    ("", c.st_itens), ("troca_", c.st_troca)) for campo, v in (
                    ("itens", len(q)), ("notas", len({k[:2] for k in q})), ("icms", round(sum(v for _, v in q.values()), 2)))}),
                isento_credito=dict(ref=ISENTO_CREDITO, acao=c.isento_acao, itens=len(c.isento_itens),
                                    notas=sorted({n for n, _ in c.isento_itens.values()}),
                                    icms=round(sum(v for _, v in c.isento_itens.values()), 2)),
                proporcional_credito=dict(ref=PROPORCIONAL_CREDITO, acao=c.proporcional_acao, itens=len(c.proporcional_itens),
                                          notas=sorted({n for n, _ in c.proporcional_itens.values()}),
                                          icms=round(sum(v for _, v in c.proporcional_itens.values()), 2)),
                automaticos=c.automaticos, sefaz=quadro, sefaz_notas=sefaz,
                comparacao=comparar(antes, depois), linhas=(L0, c.L))


def _br(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else ""


def gerar_excel(r: dict, original: str, pasta: Path) -> Path:
    from datetime import date

    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from ..reports.relatorios import NAVY, _livre
    wb = Workbook()
    head, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=NAVY)
    vermelho, amarelo = PatternFill("solid", fgColor="FDECEA"), PatternFill("solid", fgColor="FFF8E1")

    def aba(ws, cols, larg):
        ws.append(cols)
        for i, w in enumerate(larg, 1):
            c = ws.cell(row=1, column=i)
            c.font, c.fill = head, fill
            c.alignment = Alignment(wrap_text=True, vertical="center")
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = "A2"

    ws = wb.active
    ws.title = "Resumo"
    ws["A1"] = "Validação da EFD ICMS/IPI no padrão do PVA"
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = f"{original} · {date.today().strftime('%d/%m/%Y')} · regras do Guia Prático da EFD ICMS/IPI (leiautes 020 e 021)"
    a, d = r["antes"], r["depois"]
    linhas = [("Erros no arquivo recebido", a["erros"]), ("Advertências no arquivo recebido", a["advertencias"]),
              ("Alterações feitas pelo programa", len(r["mudancas"])), ("Erros depois da correção", d["erros"]),
              ("Advertências depois da correção", d["advertencias"]),
              ("Erros novos causados pela correção (tem de ser 0)", r["comparacao"]["erros_novos"]),
              ("Itens para corrigir no sistema", len(r["pendentes"]))]
    for n, (t, v) in enumerate(linhas, 4):
        ws.cell(row=n, column=1, value=t)
        ws.cell(row=n, column=2, value=v).font = Font(bold=True)
    ws["A12"] = ("O PVA continua sendo o programa oficial: abra o arquivo corrigido nele, valide, assine e transmita. "
                 "O arquivo corrigido sai sem assinatura digital.")
    ws["A12"].alignment = Alignment(wrap_text=True)
    ws.merge_cells("A12:F12")
    ws.row_dimensions[12].height = 32
    ws.column_dimensions["A"].width = 52
    ws.column_dimensions["B"].width = 14
    ap = r.get("apuracao")
    if ap:
        w = wb.create_sheet("Apuração do ICMS")
        aba(w, ["Apuração (E110)", "Arquivo recebido", "Arquivo corrigido", "Diferença"], [40, 18, 18, 14])
        for rot, k in ROTULOS_APURACAO:
            x, y = (ap["antes"]["icms"] or {}).get(k, 0.0), (ap["depois"]["icms"] or {}).get(k, 0.0)
            w.append([rot, x, y, round(y - x, 2)])
        w.append([])
        w.append(["Guias (E116, E250, E316)", "Código da receita", "Vencimento", "Valor"])
        for gx in ap["depois"]["guias"]:
            w.append([f"{gx['tipo']} {gx['uf']}".strip(), gx["cod_rec"], gx["vencimento"], gx["valor"]])
        w.append(["Total das guias", "", "", ap["depois"]["total_guias"]])
        for row in w.iter_rows(min_row=2, min_col=2, max_col=4):
            for cel in row:
                if isinstance(cel.value, float):
                    cel.number_format = "#,##0.00"
    for titulo, res in (("Erros do arquivo recebido", a), ("Erros depois da correção", d)):
        w = wb.create_sheet(titulo[:31])
        aba(w, ["Gravidade", "Código", "Linha", "Registro", "Nota", "Campo", "Valor", "O que está errado"],
            [12, 22, 8, 9, 12, 20, 28, 70])
        for n, o in enumerate(res["ocorrencias"], 2):   # max_row percorre a planilha toda: 48 mil linhas = 3 minutos
            w.append([o["gravidade"], o["codigo"], o["linha"] or "", o["registro"], o["nota"], o["campo"], o["valor"],
                      o["mensagem"]])
            w.cell(row=n, column=1).fill = vermelho if o["gravidade"] == "ERRO" else amarelo
        w.auto_filter.ref = w.dimensions
    w = wb.create_sheet("O que mudou")
    aba(w, ["Correção", "Registro", "Nota", "Campo", "Antes", "Depois"], [22, 9, 12, 26, 30, 40])
    for m in r["mudancas"]:
        w.append([m["codigo"], m["registro"], m["nota"], m["campo"], m["antes"], m["depois"]])
    w.auto_filter.ref = w.dimensions
    w = wb.create_sheet("Corrigir no sistema")
    aba(w, ["Código", "Registro", "Nota", "Campo", "Valor", "Por que o programa não corrigiu"], [22, 9, 12, 20, 30, 80])
    for p in r["pendentes"]:
        w.append([p["codigo"], p["registro"], p.get("nota", ""), p["campo"], p.get("valor", ""), p["motivo"]])
    if r.get("conferidos"):
        w = wb.create_sheet("Conferido na tela")
        aba(w, ["Código", "Registro", "Nota", "Campo", "Valor", "Situação"], [22, 9, 12, 20, 30, 80])
        for p in r["conferidos"]:
            w.append([p["codigo"], p["registro"], p.get("nota", ""), p["campo"], p.get("valor", ""), p["motivo"]])
    sf = r.get("sefaz") or {}
    if sf.get("totais"):
        w = wb.create_sheet("SPED x SEFAZ")
        aba(w, ["Situação", "Operação", "Modelo", "Nota", "Emissão", "Participante", "Valor", "ICMS", "Observação"],
            [38, 11, 9, 12, 12, 34, 14, 13, 80])
        op = {"0": "Entrada", "1": "Saída"}
        for t in sf["totais"]:
            for rot, k in (("Total na SEFAZ", "sefaz"), ("Total no SPED corrigido", "sped"), ("Diferença (SPED - SEFAZ)", "dif")):
                w.append([rot, op[t["oper"]], t["modelo"], t[k]["n"], "", "", t[k]["vl"], t[k]["icms"],
                          ("Bate" if t["bate"] else "") if k == "dif" else ""])
        for rot, k in (("Falta lançar", "faltando"), (f"Provável nota de {sf['proximo']}", "mes_seguinte"),
                       ("Do mês anterior, provável entrada neste mês", "mes_anterior"), ("Já lançada em outro mês", "outro_mes"),
                       ("Fica fora", "fora"),
                       ("Lançada pelo programa", "lancadas"), ("Nota de entrada do fornecedor lançada como entrada", "invertidas"),
                       ("Crédito maior que o da nota", "credito"), ("Crédito menor que o da nota", "menor"),
                       ("Nota própria diferente da SEFAZ", "proprias"), ("Situação de cancelamento diferente", "canceladas"),
                       ("No SPED e não na SEFAZ", "sem_sefaz")):
            for x in sf[k]:
                w.append([rot, op[x["oper"]], "NF-e" if x["modelo"] == "55" else "NFC-e", x["numero"], x.get("data", ""),
                          x.get("nome", ""), x["vl"], x["icms"], x.get("motivo") or (
                              f"ICMS na SEFAZ: {x['icms_sefaz']:.2f}".replace(".", ",") if "icms_sefaz" in x else "")])
        w.auto_filter.ref = w.dimensions
    pr = sf.get("produtos") or {}
    if pr.get("cliente"):
        w = wb.create_sheet("Produtos para o cliente")
        aba(w, ["O que corrigir no sistema", "Fornecedor", "CNPJ", "Código do fornecedor", "Produto na nota", "NCM na nota",
                "Código usado no sistema", "Produto usado no sistema", "NCM no sistema", "Notas"],
            [44, 36, 18, 18, 48, 12, 18, 44, 12, 30])
        for x in pr["cliente"]:
            w.append(["Ligar o produto do fornecedor ao cadastro certo" if x["outro"] else "Corrigir o NCM do cadastro (ou conferir com o "
                      "fornecedor)", x["fornecedor"], x["doc"], x["xcod"], x["xdescr"], x["xncm"], x["cod_sped"], x["descr"], x["ncm"],
                      ", ".join(x["notas"])])
        w.auto_filter.ref = w.dimensions
    if pr.get("linhas"):
        w = wb.create_sheet("Itens x SEFAZ")
        aba(w, ["Nota", "Emissão", "Fornecedor", "Item", "O que está diferente", "Produto no SPED", "Código no SPED", "NCM no SPED",
                "Produto na nota", "NCM na nota", "Quantidade (SPED → nota)", "Unidade (SPED → nota)", "Valor do item", "Situação"],
            [12, 12, 36, 7, 26, 40, 16, 12, 48, 12, 22, 20, 14, 34])
        nomes = dict(produto="produto", ncm="NCM", qtd="quantidade", vl="valor", un="unidade")
        muda = lambda v: f"{v[0]} → {v[1]}" if v else ""  # noqa: E731
        for x in pr["linhas"]:
            w.append([x["nota"], _br(x["data"]), x["fornecedor"], x["item"], ", ".join(nomes[t] for t in x["tipos"]), x["descr"], x["cod_sped"],
                      x["ncm"], x["xdescr"], x["xncm"], muda(x["qtd"]), muda(x["un"]), x["vl"],
                      "item da nota (escolhido na tela)" if x["trocada"] else "produto do cliente mantido"])
        for x in pr["sem_itens"] + pr["sem_par"]:
            w.append([x["numero"], _br(x["data"]), x["nome"], "", "não conferida: sem os itens na SEFAZ" if x in
                      pr["sem_itens"] else "não conferida: quantidade de itens diferente", "", "", "", "", "", "", "", x["vl"], ""])
        w.auto_filter.ref = w.dimensions
    im = (r.get("sefaz") or {}).get("icms_mes") or {}
    if im.get("creditos"):
        w = wb.create_sheet("ICMS do mês")
        aba(w, ["Etapa", "Nota", "Data", "Nome", "ICMS"], [58, 14, 12, 44, 16])
        cr, ap = im["creditos"], im["guia"]
        for t in im["tipos"]:
            w.append([f"Esperado pela SEFAZ: {t['modelo']} de saída ({t['n']} notas)", "", "", "", t["icms"]])
        w.append(["Esperado pela SEFAZ: total das saídas", "", "", "", im["esperado"]])
        w.append(["Débitos das saídas no SPED", "", "", "", im["debitos"]])
        for x in im["devolucoes"]["notas"]:
            w.append(["Débito de devolução ao fornecedor", x["numero"], x["data"], x["nome"], x["icms"]])
        cf = cr["conferencia"]
        for t in cf["planilhas"]:
            quando = f"{_br(t['de'])} a {_br(t['ate'])}"
            w.append([f"Entradas, planilha de {quando}: SEFAZ ({t['n']} notas)", "", "", "", t["icms"]])
            w.append([f"Entradas, planilha de {quando}: no SPED ({t['sped_n']} notas)", "", "", "", t["sped_icms"]])
        w.append([f"Entradas no SPED de outro mês ou fora das planilhas ({cf['outras']['n']} notas)", "", "", "", cf["outras"]["icms"]])
        w.append([f"Créditos destacados nas entradas (SEFAZ, {cf['n']} notas)", "", "", "", cr["destacado"]])
        for q in cr["grupos"]:
            for x in q["notas"]:
                w.append([f"Crédito: {q['texto']}", x["numero"], x["data"], x["nome"], x["icms"]])
        w.append([f"Créditos aceitos no SPED ({cf['sped_n']} notas de entrada)", "", "", "", cr["aceito"]])
        if (sn := cr.get("simples") or {}).get("n"):
            w.append(["   destes, crédito das notas (C190)", "", "", "", round(cr["aceito"] - sn["icms"], 2)])
            w.append([f"   destes, crédito do Simples (DCIP), em C197 {sn['codigo']}", "", "", "", sn["icms"]])
        w.append(["ICMS a recolher (guia)", "", "", "", ap["a_recolher"]])
        w.auto_filter.ref = w.dimensions
    sn = (r.get("sefaz") or {}).get("simples") or {}
    if sn.get("notas") or sn.get("possiveis"):
        w = wb.create_sheet("Crédito do Simples para a DCIP")
        aba(w, ["Situação", "Nota", "Emissão", "Entrada", "Fornecedor", "CNPJ", "Valor da nota", "Base", "Alíquota %", "Crédito", "Observação",
                "Chave"], [30, 12, 12, 12, 40, 18, 14, 14, 11, 12, 80, 48])
        for x in sn["notas"]:
            w.append(["Conferir na nota" if x["conferir"] else "Confirmado", x["numero"], _br(x["data"]), _br(x["entrada"]), x["nome"],
                      x["doc"], x["vl"], x["base"], x["aliq"], x["icms"], x["motivo"], x["chave"]])
        w.append(["Total para a DCIP (tipo 2, subtipo 92)", "", "", "", "", "", "", sn["base"], "", sn["icms"],
                  f"O mesmo valor no SPED ({sn['codigo']}), na DCIP e na DIME.", ""])
        for cel in w[w.max_row]:
            cel.font = Font(bold=True)
        for x in sn["possiveis"]:
            w.append(["Sem direito a crédito" if x.get("definitivo") else "Sem crédito: confirmar", x["numero"], _br(x["data"]), _br(x["entrada"]), x["nome"], x["doc"], x["vl"], "", "", "",
                      x["motivo"], x["chave"]])
        for row in w.iter_rows(min_row=2, min_col=7, max_col=10):
            for cel in row:
                if isinstance(cel.value, (int, float)):
                    cel.number_format = "#,##0.00"
    av = (r.get("sefaz") or {}).get("avaliacao") or {}
    if av.get("orientar"):
        w = wb.create_sheet("Orientar o cliente")
        aba(w, ["Situação", "Modelo", "Código", "Produto", "NCM", "Notas", "Como saiu", "Como emitir", "Valor", "ICMS destacado",
                "Diferença de ICMS"], [34, 9, 14, 40, 11, 40, 28, 60, 13, 14, 16])
        for x in av["orientar"]:
            w.append(["ICMS pago a mais" if x["certo"] else "Talvez pago a mais: confirmar" if x["tipo"] == "maior" else
                      "Talvez pago a menos: conferir", x["modelo"], x["cod"], x["produto"], x["ncm"],
                      ", ".join(x["notas"]) + (f" e mais {x['n_notas'] - len(x['notas'])}" if x["n_notas"] > len(x["notas"]) else ""),
                      x["saiu"], x["como"], x["valor"], x["icms"], x["dif"]])
        w.auto_filter.ref = w.dimensions
    uc = r.get("uso_consumo") or {}
    if any(uc.get(k) for k in ("suspeitos", "credito", "decididos")):
        w = wb.create_sheet("Uso e consumo")
        aba(w, ["Situação", "Fornecedor", "Produto", "Notas", "CFOP", "Valor", "ICMS da nota", "Diferença estimada",
                "Motivo"], [30, 34, 42, 18, 10, 13, 13, 16, 80])
        rot = {"suspeito": "Suspeito: confirmar", "credito": "Uso e consumo com crédito",
               "uso_consumo": "Confirmado: uso e consumo", "revenda": "Decidido: revenda", "manter": "Mantido como estava"}
        for x in uc["credito"] + uc["suspeitos"] + uc["decididos"]:
            w.append([rot[x["acao"] or x["tipo"]], x["fornecedor"], f"{x['cod']} · {x['descricao']}", ", ".join(x["notas"]),
                      ", ".join(x["cfop"]), x["valor"], x["icms"], x["diferenca"], x["motivo"]])
        w.auto_filter.ref = w.dimensions
    out = _livre(pasta / f"{Path(original).stem}_validacao.xlsx")
    wb.save(out)
    return out


def resumo_api(r: dict, excel: Path | None = None, arquivo: Path | None = None) -> dict:
    """O que a tela mostra: totais, grupos de erro antes/depois, mudanças por tipo e o que fica para o sistema."""
    def grupos(res):
        return res["resumo"]
    sefaz = r.get("sefaz")
    if sefaz and sefaz.get("produtos"):                       # a lista de todos os itens vai só no Excel
        sefaz = dict(sefaz, produtos={k: v for k, v in sefaz["produtos"].items() if k not in ("linhas", "cliente")})
    return dict(antes=dict(erros=r["antes"]["erros"], advertencias=r["antes"]["advertencias"], grupos=grupos(r["antes"])),
                depois=dict(erros=r["depois"]["erros"], advertencias=r["depois"]["advertencias"], grupos=grupos(r["depois"])),
                erros_novos=r["comparacao"]["erros_novos"], alteracoes=len(r["mudancas"]),
                mudancas_por_tipo=Counter(m["codigo"] for m in r["mudancas"]).most_common(),
                pendentes=r["pendentes"][:300], total_pendentes=len(r["pendentes"]),
                conferidos=r.get("conferidos", [])[:300], apuracao=r.get("apuracao"),
                automaticos=r.get("automaticos", [])[:300], uso_consumo=r.get("uso_consumo"),
                sefaz=sefaz, st_credito=r.get("st_credito"), isento_credito=r.get("isento_credito"),
                proporcional_credito=r.get("proporcional_credito"),
                erros_depois=[o for o in r["depois"]["ocorrencias"] if o["gravidade"] == "ERRO"][:300],
                excel=dict(nome=excel.name, caminho=str(excel)) if excel else None,
                sped=dict(nome=arquivo.name, caminho=str(arquivo)) if arquivo else None)
