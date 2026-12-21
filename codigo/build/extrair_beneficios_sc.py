"""Monta app/rules/beneficios_sc.json a partir da Tabela 5.2 da SEF/SC (cBenef por CST, PDF) e do texto do
RICMS/SC-01, Anexo 2 (HTML da SEF). Uso: python extrair_beneficios_sc.py tabela52.pdf anexo2.html saida.json"""
import html
import json
import re
import sys
from datetime import date

import pdfplumber

ROMANOS = re.compile(r"^\s*([IVXLC]+)\s*[-\u2013\u2014\x96\x97]?\s+\S")
ART = re.compile(r"^\s*Art\.\s*(\d+)\s*[º°o]?\s*(-\s*[A-Z])?[\s.]")
PAR = re.compile(r"^\s*§\s*(\d+)")
NCM = re.compile(r"(?<![\d./])(\d{4})\.(\d{2})(?:\.(\d{2}))?(?![\d/])")
POSICAO = re.compile(r"(?:posi[çc][ãa]o|posi[çc][õo]es|cap[íi]tulo|c[óo]digos?|NCM(?:/SH)?)\s+(\d{2})\.?(\d{2})(?![\d.])", re.I)


def texto_anexo(path):
    s = open(path, "rb").read().decode("latin-1")
    s = re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", s)
    s = re.sub(r"(?is)<(s|strike|del)>.*?</\1>", " ", s)            # redação revogada riscada
    x = html.unescape(re.sub(r"<[^>]+>", " ", s))
    x = re.sub(r"[ \t\r\f\v]+", " ", x)
    return re.sub(r"\n\s*\n+", "\n", x).split("\n")


def segmentos(linhas):
    art, inc, seg = None, None, {}
    for ln in linhas:
        m = ART.match(ln)
        if m and ", inc." not in ln and ", §" not in ln and "Prorrogado" not in ln:
            art, inc = m.group(1) + (m.group(2) or "").replace(" ", ""), "caput"
        elif art:
            m = ROMANOS.match(ln)
            if m and len(m.group(1)) <= 8:
                inc = (inc.split(".")[0] + "." + m.group(1)) if inc.startswith("§") else m.group(1)   # inciso de §
            else:
                m = PAR.match(ln)
                if m:
                    inc = "§" + m.group(1)
        if art:
            seg.setdefault(f"{art}|{inc}", []).append(ln.strip())
    return {k: " ".join(v) for k, v in seg.items()}


def ncms(txt):
    out = set()
    for a, b, c in NCM.findall(txt):
        out.add(a + b + (c or ""))
    for a, b in POSICAO.findall(txt):
        out.add(a + b)
    return sorted(out)


def dispositivo(leg):
    m = re.search(r"Anexo 2,?\s*Art\.?\s*(\d+(?:-[A-Z])?)[º°]?(?:,\s*([IVXLC]+|§\s*\d+))?", leg or "", re.I)
    if not m:
        return None
    inc = (m.group(2) or "caput").replace(" ", "")
    return f"{m.group(1).upper()}|{inc}"


def data_iso(s):
    m = re.match(r"(\d{2})/(\d{2})/(\d{4})", s or "")
    return f"{m.group(3)}-{m.group(2)}-{m.group(1)}" if m else None


def main(pdf, anexo, saida):
    seg = segmentos(texto_anexo(anexo))
    linhas = []
    with pdfplumber.open(pdf) as p:
        for pg in p.pages:
            for t in pg.extract_tables():
                linhas += [[(c or "").replace("\n", " ").strip() for c in r] for r in t]
    hdr = next(r for r in linhas if r and r[0].startswith("Benef"))
    csts = [h.replace("CST ", "") for h in hdr if h.startswith("CST ")]
    i_cst = [i for i, h in enumerate(hdr) if h.startswith("CST ")]
    itens = []
    for r in linhas:
        if len(r) != len(hdr) or not re.fullmatch(r"SC\d{6}", r[17] or ""):
            continue
        disp = dispositivo(r[16])
        texto = seg.get(disp, "") if disp else ""
        if not texto and disp and disp.endswith("|caput"):
            texto = " ".join(v for k, v in seg.items() if k.startswith(disp.split("|")[0] + "|"))
        cond = [n for n, rx in (("regime especial", r"regime especial"), ("fabricante/industrial", r"fabricante|estabelecimento industrial|industrializa"),
                                ("destinatário específico", r"destinad[ao]s? a|com destino a|órgão|entidade"),
                                ("lista do Anexo 1", r"Anexo 1,? Se[çc][ãa]o"), ("condição", r"desde que|condicionad"))
                if re.search(rx, r[2] + " " + texto, re.I)]
        itens.append(dict(cbenef=r[17], tipo=r[0].capitalize().replace("Não incidência", "Não-incidência"),
                          descricao=r[2], simples=r[3].upper().startswith("S"),
                          cst=[csts[k] for k, i in enumerate(i_cst) if r[i].lower().startswith("s")],
                          dispositivo=r[16], ncm_prefixos=sorted(set(ncms(r[2])) | set(ncms(texto))),
                          condicoes=cond, vigencia_ini=data_iso(r[18]), vigencia_fim=data_iso(r[19]),
                          secao_anexo1=sorted(set(re.findall(r"Anexo 1,? Se[çc][ãa]o ([IVXLC]+)", texto)))))
    json.dump(dict(fonte="SEF/SC Tabela 5.2 (cBenef por CST) e RICMS/SC-01 Anexo 2 (texto da SEF)",
                   gerado_em=date.today().isoformat(), itens=itens), open(saida, "w", encoding="utf-8"),
              ensure_ascii=False, indent=0)
    print(len(itens), "benefícios;", sum(1 for x in itens if x["ncm_prefixos"]), "com NCM")


if __name__ == "__main__":
    main(*sys.argv[1:4])
