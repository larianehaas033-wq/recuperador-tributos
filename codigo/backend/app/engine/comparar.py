"""Comparar duas listas de notas fiscais (planilhas do SEFAZ, do sistema do cliente, do sistema contábil, SPED ou XMLs):
quais notas estão numa e faltam na outra, e quais estão nas duas com valor ou data diferente.

Cada lado pode ser: planilha (.xlsx, .xls, .csv) de notas ou de itens (os itens da mesma nota são somados), a planilha
de itens do DF-e da SEF, EFD ICMS/IPI ou EFD-Contribuições (.txt, registro C100) ou XMLs (.xml, .zip).
As colunas da planilha são reconhecidas pelo nome (chave, número, série, CNPJ, fornecedor/cliente, data, valor).

Casamento das notas, nesta ordem: chave de acesso; CNPJ + número + série; CNPJ + número; número + valor; número
(quando só existe uma nota com esse número em cada lado).
"""
from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

from ..parsers.sped_common import only_alnum, only_chave, only_cnpj, only_digits

TOL = 0.05


def _n(x) -> str:
    t = unicodedata.normalize("NFKD", str(x or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


# palavras do cabeçalho -> campo (a primeira coluna que casar fica com o campo)
CAMPOS = [
    ("chave", ("chave de acesso", "chave acesso", "chaveacesso", "chave nfe", "chave nf e", "chave nfce", "chave")),
    ("serie", ("serie", "ser")),
    ("numero", ("numero documento", "numerodocumento", "numero da nota", "numero nota", "numero nf", "num doc",
                "numero", "num", "no nota", "no nf", "no da nota", "n nota", "n nf", "nro nota", "nro", "nr nota", "nr",
                "num nota", "no", "nota fiscal", "nota", "documento", "doc", "nf")),
    ("cnpj", ("cnpj emitente", "cnpjemitente", "cnpj do emitente", "cnpj fornecedor", "cnpj cpf", "cpf cnpj",
              "cnpj participante", "cnpj")),
    ("nome", ("razao social", "fornecedor", "emitente", "nome emitente", "participante", "cliente", "destinatario",
              "nome")),
    ("data", ("data emissao", "dataemissaonfe", "data de emissao", "dt emissao", "emissao", "data entrada",
              "data de entrada", "dt entrada", "data")),
    ("situacao", ("situacao da nota", "situacao do documento", "situacao", "status")),
    ("valor", ("valor total da nota", "valor total nota", "valor da nota", "valor nota", "valor total", "vl total",
               "valor contabil", "vl contabil", "valor documento", "vl doc", "total", "valor")),
]


def _mapear(cab: list) -> dict:
    nomes = [_n(c) for c in cab]
    m = {}
    for campo, palavras in CAMPOS:
        for p in palavras:  # palavra mais específica primeiro
            for i, nm in enumerate(nomes):
                if i in m.values() or not nm:
                    continue
                if nm == p or (" " in p and p in nm) or nm.split()[:len(p.split())] == p.split():
                    m[campo] = i
                    break
            if campo in m:
                break
    return m


def _valor(v) -> float | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = re.sub(r"[^\d,.\-]", "", str(v))
    if not s:
        return None
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return float(s)
    except ValueError:
        return None


def _data(v) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, datetime):
        return v.date().isoformat()
    if isinstance(v, date):
        return v.isoformat()
    if isinstance(v, (int, float)) and 20000 < float(v) < 80000:  # número de série do Excel
        return (date(1899, 12, 30) + timedelta(days=int(v))).isoformat()
    s = str(v).strip()
    m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
    if m:
        return f"{m[1]}-{m[2]}-{m[3]}"
    m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{2,4})", s)
    if m:
        ano = int(m[3]) + (2000 if len(m[3]) == 2 else 0)
        return f"{ano:04d}-{int(m[2]):02d}-{int(m[1]):02d}"
    m = re.match(r"^(\d{2})(\d{2})(\d{4})$", s)  # DDMMAAAA (SPED)
    if m:
        return f"{m[3]}-{m[2]}-{m[1]}"
    return None


def _num(v) -> str:
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    d = only_digits(str(v or ""))
    return str(int(d)) if d else ""


def _completar(n: dict) -> dict:
    """A chave de acesso traz CNPJ do emitente, modelo, série e número: completa o que a planilha não tem."""
    ch = n.get("chave") or ""
    if len(ch) == 44:
        n["cnpj"] = n.get("cnpj") or ch[6:20]
        n["serie"] = n.get("serie") or str(int(ch[22:25]))
        n["numero"] = n.get("numero") or str(int(ch[25:34]))
        n["modelo"] = n.get("modelo") or ch[20:22]
    return n


def _de_planilha(path: Path) -> list[dict]:
    from .consulta_lote import _linhas_planilha
    linhas = _linhas_planilha(path)
    mapa, ini = {}, 0
    for i, r in enumerate(linhas[:20]):
        m = _mapear(r)
        if ("numero" in m or "chave" in m) and len(m) >= 2:
            mapa, ini = m, i + 1
            break
    if not mapa:
        raise ValueError(f"{path.name}: não achei o cabeçalho com o número ou a chave da nota. A planilha precisa ter "
                         "colunas como Número, Fornecedor, Data e Valor (ou a Chave de acesso).")
    g = lambda r, k: r[mapa[k]] if k in mapa and mapa[k] < len(r) else None  # noqa: E731
    notas: dict[tuple, dict] = {}
    for ordem, r in enumerate(linhas[ini:]):
        chave = only_chave(str(g(r, "chave") or ""))
        chave = chave if len(chave) == 44 else ""
        n = _completar(dict(chave=chave, numero=_num(g(r, "numero")), serie=_num(g(r, "serie")),
                            cnpj=only_cnpj(str(g(r, "cnpj") or "")), nome=str(g(r, "nome") or "").strip(),
                            data=_data(g(r, "data")), valor=_valor(g(r, "valor")),
                            cancelada=any(x in _n(g(r, "situacao")) for x in ("cancel", "deneg", "inutil"))))
        if not n["numero"] and not n["chave"]:
            continue
        # planilha de itens: a mesma nota em várias linhas (soma o valor)
        k = (n["chave"],) if n["chave"] else (n["cnpj"], n["numero"], n["serie"], n["data"] or "")
        if k in notas:
            t = notas[k]
            if n["valor"] is not None:
                t["valor"] = (t["valor"] or 0.0) + n["valor"]
            t["linhas"] += 1
        else:
            notas[k] = dict(n, linhas=1, ordem=ordem)
    return list(notas.values())


def _de_dfe(path: Path) -> list[dict]:
    from ..parsers.dfe_excel import ler_planilha_dfe
    out = []
    for x in ler_planilha_dfe(path):
        entrada_da_empresa = x.get("tp_nf") == "1"
        out.append(_completar(dict(chave=x["chave"], numero=_num(x["numero"]), serie=_num(x["serie"]),
                                   cnpj=x["cnpj_emit"], nome=x.get("nome_emit") or "", data=x["data"],
                                   valor=x["vl_doc"], cancelada=not x["autorizada"], linhas=len(x["itens"]),
                                   destinatario=x.get("cnpj_dest", ""), saida_emitente=entrada_da_empresa)))
    return out


def _de_sped(path: Path) -> list[dict]:
    from ..parsers.efd import parse_efd
    from ..parsers.sped_common import identificar_tipo
    tipo = identificar_tipo(path)
    if not tipo:
        raise ValueError(f"{path.name}: não é um SPED reconhecido.")
    r = parse_efd(path, tipo)
    nomes = {}
    from ..parsers.sped_common import iter_registros
    for f in iter_registros(path):
        if len(f) > 5 and f[1] == "0150":
            nomes[only_cnpj(f[5]) or only_digits(f[6] if len(f) > 6 else "")] = f[3]
        elif len(f) > 1 and f[1] in ("C001", "C100"):
            break
    out = []
    for n in r.notas:
        cnpj = r.cnpj if n.get("ind_emit") == "0" else (n.get("cnpj_part") or "")
        out.append(_completar(dict(chave=n.get("chave") or "", numero=_num(n["numero"]), serie=_num(n["serie"]),
                                   cnpj=cnpj, nome=r.nome if n.get("ind_emit") == "0" else nomes.get(cnpj, ""),
                                   data=n.get("data"), valor=n.get("vl_doc"), cancelada=bool(n.get("cancelada")),
                                   linhas=1)))
    return out


def _de_xml(path: Path) -> list[dict]:
    from ..parsers.nfe_xml import iter_xml_sources, parse_nfe_bytes
    notas, canc = [], set()
    for nome, data in iter_xml_sources([path]):
        x = parse_nfe_bytes(data, nome)
        if not x:
            continue
        if x["tipo"] == "CANCELAMENTO":
            canc.add(x["chave"])
            continue
        notas.append(_completar(dict(chave=x["chave"], numero=_num(x["numero"]), serie=_num(x["serie"]),
                                     cnpj=x["cnpj_emit"], nome=x.get("nome_emit") or "", data=x["data"],
                                     valor=x["vl_doc"], cancelada=not x["autorizada"], linhas=1)))
    for n in notas:
        n["cancelada"] = n["cancelada"] or n["chave"] in canc
    return notas


def ler(path: Path) -> tuple[list[dict], str]:
    """Lê um lado da comparação. Devolve (notas, tipo de arquivo)."""
    suf = path.suffix.lower()
    if path.is_dir() or suf in (".xml", ".zip"):
        return _de_xml(path), "XML"
    if suf == ".txt":
        from ..parsers.sped_common import identificar_tipo
        if identificar_tipo(path):
            return _de_sped(path), "SPED"
    if suf in (".xlsx", ".xlsm"):
        from ..parsers.dfe_excel import eh_planilha_dfe
        if eh_planilha_dfe(path):
            return _de_dfe(path), "Planilha de itens do SEFAZ (DF-e)"
    return _de_planilha(path), "Planilha"


def _chaves(n: dict) -> list[tuple]:
    ks = []
    if n.get("chave"):
        ks.append(("chave", n["chave"]))
    if n.get("cnpj") and n.get("numero"):
        if n.get("serie"):
            ks.append(("cns", n["cnpj"], n["numero"], n["serie"]))
        ks.append(("cn", n["cnpj"], n["numero"]))
    if n.get("numero") and n.get("valor") is not None:
        ks.append(("nv", n["numero"], round(n["valor"], 2)))
    if n.get("numero"):
        ks.append(("n", n["numero"]))
    return ks


def _faixa(ns):
    ds = sorted(n["data"] for n in ns if n.get("data"))
    return (ds[0], ds[-1]) if ds else (None, None)


def comparar(a: list[dict], b: list[dict], filtro_cnpj: str = "", de: str | None = None, ate: str | None = None) -> dict:
    """Casa as notas dos dois lados. Filtros opcionais: CNPJ (emitente/participante) e período de emissão."""
    avisos = []
    if filtro_cnpj:
        f = only_alnum(filtro_cnpj)  # prefixo (raiz ou CNPJ inteiro), com as letras do CNPJ alfanumérico
        a = [n for n in a if (n.get("cnpj") or "").startswith(f)]
        b = [n for n in b if (n.get("cnpj") or "").startswith(f)]
    if de or ate:
        dentro = lambda n: (not de or (n.get("data") or "") >= de) and (not ate or (n.get("data") or "9") <= ate)  # noqa: E731
        a, b = [n for n in a if dentro(n)], [n for n in b if dentro(n)]
    # modelo que só existe num lado (ex.: SPED com NFC-e x planilha só de NF-e) fica de fora, com aviso
    mod_a = {n.get("modelo") for n in a if n.get("modelo")}
    mod_b = {n.get("modelo") for n in b if n.get("modelo")}
    cobre = lambda ns: ns and sum(1 for n in ns if n.get("modelo")) >= 0.8 * len(ns)  # noqa: E731
    if cobre(a) and cobre(b):
        for lado, ns, outro in (("A", a, mod_b), ("B", b, mod_a)):
            fora = {m for m in {n.get("modelo") for n in ns} if m and m not in outro}
            for m in sorted(fora):
                q = sum(1 for n in ns if n.get("modelo") == m)
                avisos.append(f"{q} nota(s) modelo {m} ({'NFC-e' if m == '65' else 'NF-e' if m == '55' else m}) só "
                              f"existem em {lado}: o outro lado não tem esse modelo e elas ficaram fora da comparação.")
        a = [n for n in a if not n.get("modelo") or n["modelo"] in mod_b]
        b = [n for n in b if not n.get("modelo") or n["modelo"] in mod_a]
    fa, fb = _faixa(a), _faixa(b)
    if fa[0] and fb[0] and (fa != fb):
        avisos.append(f"Datas de emissão: A de {fa[0]} a {fa[1]}; B de {fb[0]} a {fb[1]}. Notas fora do período do "
                      "outro lado aparecem como faltando; use o filtro de período se precisar.")
    # nome do fornecedor/cliente que um lado não traz (a planilha do DF-e não tem razão social)
    nomes = {n["cnpj"]: n["nome"] for n in a + b if n.get("cnpj") and n.get("nome")}
    for n in a + b:
        if not n.get("nome") and n.get("cnpj") in nomes:
            n["nome"] = nomes[n["cnpj"]]
    idx = defaultdict(list)
    for j, n in enumerate(b):
        for k in _chaves(n):
            idx[k].append(j)
    usados_b: set[int] = set()
    pares, so_a = [], []
    for n in a:
        par = None
        for k in _chaves(n):
            cand = [j for j in idx.get(k, []) if j not in usados_b]
            if not cand or (k[0] == "n" and len(cand) != 1):  # só o número: só quando não há dúvida
                continue
            if k[0] != "chave" and n.get("chave") and b[cand[0]].get("chave"):
                continue  # as duas têm chave e ela não bateu: não é a mesma nota
            par = cand[0]
            break
        if par is None:
            so_a.append(n)
        else:
            usados_b.add(par)
            pares.append((n, b[par]))
    so_b = [n for j, n in enumerate(b) if j not in usados_b]
    diferentes = []
    for x, y in pares:
        dif = []
        if x.get("valor") is not None and y.get("valor") is not None and abs(x["valor"] - y["valor"]) > TOL:
            dif.append("valor")
        if x.get("data") and y.get("data") and x["data"] != y["data"]:
            dif.append("data")
        if bool(x.get("cancelada")) != bool(y.get("cancelada")):
            dif.append("situação")
        if dif:
            diferentes.append(dict(a=x, b=y, campos=dif,
                                   diferenca=round((x.get("valor") or 0) - (y.get("valor") or 0), 2)))
    soma = lambda ns: round(sum(n.get("valor") or 0 for n in ns if not n.get("cancelada")), 2)  # noqa: E731
    ordem = lambda n: (n.get("data") or "", n.get("cnpj") or "", int(n["numero"]) if n.get("numero") else 0)  # noqa: E731
    return dict(
        avisos=avisos,
        resumo=dict(notas_a=len(a), notas_b=len(b), nas_duas=len(pares), so_a=len(so_a), so_b=len(so_b),
                    diferentes=len(diferentes), valor_a=soma(a), valor_b=soma(b), valor_so_a=soma(so_a),
                    valor_so_b=soma(so_b)),
        so_a=sorted(so_a, key=ordem), so_b=sorted(so_b, key=ordem),
        diferentes=sorted(diferentes, key=lambda d: ordem(d["a"])),
    )


def gerar_excel(res: dict, nome_a: str, nome_b: str, pasta: Path) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter
    from ..reports.relatorios import NAVY, _cnpj, _data_br, _livre
    wb = Workbook()
    head, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=NAVY)

    def cab(ws, cols, larg):
        ws.append(cols)
        for i, w in enumerate(larg, 1):
            c = ws.cell(row=ws.max_row, column=i)
            c.font, c.fill = head, fill
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = f"A{ws.max_row + 1}"

    r = res["resumo"]
    ws = wb.active
    ws.title = "Resumo"
    ws.column_dimensions["A"].width = 60
    ws.column_dimensions["B"].width = 16
    ws.column_dimensions["C"].width = 18
    ws.append(["Comparação de notas entre duas listas"])
    ws.cell(row=1, column=1).font = Font(bold=True, size=13, color=NAVY)
    ws.append([f"A: {nome_a}"])
    ws.append([f"B: {nome_b}"])
    ws.append([])
    for rot, q, v in (("Notas em A", r["notas_a"], r["valor_a"]), ("Notas em B", r["notas_b"], r["valor_b"]),
                      ("Nas duas", r["nas_duas"], None), ("Só em A (faltam em B)", r["so_a"], r["valor_so_a"]),
                      ("Só em B (faltam em A)", r["so_b"], r["valor_so_b"]),
                      ("Nas duas com valor, data ou situação diferente", r["diferentes"], None)):
        ws.append([rot, q, v])
        if v is not None:
            ws.cell(row=ws.max_row, column=3).number_format = '#,##0.00'
    ws.append([])
    for av in res.get("avisos", []):
        ws.append([av])
    ws.append(["Valores sem as notas canceladas. Notas casadas pela chave de acesso; sem chave, por CNPJ + número "
               "+ série, número + valor ou número."])

    cols = ["Número", "Série", "Data", "CNPJ/CPF", "Fornecedor/cliente", "Valor", "Situação", "Chave de acesso"]
    larg = [12, 7, 12, 20, 40, 14, 11, 47]

    def linha(n):
        return [int(n["numero"]) if n.get("numero") else "", n.get("serie") or "", _data_br(n.get("data")),
                _cnpj(n.get("cnpj") or ""), n.get("nome") or "", n.get("valor"),
                "Cancelada" if n.get("cancelada") else "", n.get("chave") or ""]

    for titulo, lista in (("Só em A", res["so_a"]), ("Só em B", res["so_b"])):
        ws = wb.create_sheet(titulo)
        cab(ws, cols, larg)
        for n in lista:
            ws.append(linha(n))
            ws.cell(row=ws.max_row, column=6).number_format = '#,##0.00'
        ws.auto_filter.ref = ws.dimensions
    ws = wb.create_sheet("Diferentes")
    cab(ws, ["Número", "Série", "CNPJ/CPF", "Fornecedor/cliente", "Data em A", "Data em B", "Valor em A", "Valor em B",
             "Diferença (A - B)", "O que difere", "Chave de acesso"], [12, 7, 20, 40, 12, 12, 14, 14, 14, 22, 47])
    for d in res["diferentes"]:
        x, y = d["a"], d["b"]
        ws.append([int(x["numero"]) if x.get("numero") else "", x.get("serie") or "", _cnpj(x.get("cnpj") or y.get("cnpj") or ""),
                   x.get("nome") or y.get("nome") or "", _data_br(x.get("data")), _data_br(y.get("data")),
                   x.get("valor"), y.get("valor"), d["diferenca"], ", ".join(d["campos"]), x.get("chave") or y.get("chave") or ""])
        for i in (7, 8, 9):
            ws.cell(row=ws.max_row, column=i).number_format = '#,##0.00'
    ws.auto_filter.ref = ws.dimensions
    pasta.mkdir(parents=True, exist_ok=True)
    out = _livre(pasta / f"Comparacao_notas_{datetime.now():%Y%m%d_%H%M%S}.xlsx")
    wb.save(out)
    return out
