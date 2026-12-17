"""Gera backend/app/rules/tabela_rfb.json a partir do banco oficial da Calculadora de Tributos da Receita Federal
(repositório ReceitaFederal/calculadora-rtc-regime-regular, licença MIT, publicado pela Portaria Cotec nº 342/2026).

Uso: python3 build/tabela_rfb.py /caminho/calculadora-rtc-regime-regular
O banco é montado em memória a partir dos scripts flyway/sql (SQLite), na ordem das versões.
"""
from __future__ import annotations

import glob
import json
import re
import sqlite3
import sys
from pathlib import Path

SAIDA = Path(__file__).resolve().parents[1] / "backend" / "app" / "rules" / "tabela_rfb.json"
SIGLA = {2: "CBS", 3: "IBSUF", 4: "IBSMun", 1: "IS"}

REVISAO = "2026-12-17.2"  # muda quando o complemento abaixo muda, para o programa baixar a tabela de novo

# Alíquotas já fixadas em norma e ainda ausentes da base da Calculadora. Só entram para o tributo e o período que
# a base oficial não cobre; quando a Receita publicar a base com elas, vale a da base.
COMPLEMENTO = [
    {"tributo": "CBS", "valor": 10.4, "inicio": "2027-01-01", "fim": "2027-12-31",
     "fonte": "Resolução do Senado Federal nº 61/2026 (alíquota de referência de 10,5% para 2027), menos 0,1 ponto "
              "percentual (LC 214/2025, art. 347)"},
    {"tributo": "IBSUF", "valor": 0.05, "inicio": "2027-01-01", "fim": "2028-12-31",
     "fonte": "LC 214/2025, art. 344, I (0,05% em 2027 e 2028)"},
    {"tributo": "IBSMun", "valor": 0.05, "inicio": "2027-01-01", "fim": "2028-12-31",
     "fonte": "LC 214/2025, art. 344, II (0,05% em 2027 e 2028)"},
]


def montar_banco(repo: Path) -> sqlite3.Connection:
    sql = repo / "flyway" / "sql"

    def ordem(p):
        m = re.search(r"/([BV])(\d+)__", p)
        return (m.group(1) != "B", int(m.group(2)))

    arquivos = sorted((f for f in glob.glob(str(sql / "*" / "*.sql")) if re.search(r"/[BV]\d+__", f)), key=ordem)
    fk = re.compile(r"PRAGMA\s+foreign_keys\s*=\s*ON\s*;", re.I)
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA foreign_keys=OFF")
    for f in arquivos:
        db.executescript(fk.sub("", Path(f).read_text(encoding="utf-8")))
    return db


def gerar(repo: Path) -> dict:
    db = montar_banco(repo)
    q = lambda s, *a: db.execute(s, a).fetchall()  # noqa: E731
    vid, vdata, vdesc, vcod = q("select VRBD_ID, VRBD_DATA, VRBD_DESCRICAO, VRBD_VERSAO_BASE_DADO from VERSAO_BASE_DADO "
                                "order by VRBD_ID desc limit 1")[0]

    ncm = {cd: [desc, ini, fim if fim and not fim.startswith("9999") else None]
           for cd, desc, ini, fim in q("select NCM_CD, NCM_DESCRICAO, NCM_INICIO_VIGENCIA, NCM_FIM_VIGENCIA from NCM")}

    aliquotas = [{"tributo": SIGLA[t], "valor": v, "inicio": i, "fim": f, "fonte": "Calculadora de Tributos"}
                 for v, i, f, t in q("select ALRE_VALOR, ALRE_INICIO_VIGENCIA, ALRE_FIM_VIGENCIA, ALRE_TBTO_ID "
                                     "from ALIQUOTA_REFERENCIA")]
    for c in COMPLEMENTO:
        if not any(a["tributo"] == c["tributo"] and a["inicio"] <= c["fim"] and (a["fim"] or "9999") >= c["inicio"]
                   for a in aliquotas):
            aliquotas.append(dict(c))

    # classificações do IBS/CBS (situações 1 a 18; 19 a 25 são do Imposto Seletivo)
    classif: dict[str, list] = {}
    for (cid, cd, desc, memo, ini, fim, tipo, nomen, anexo, sitr, scd, sdesc) in q(
            "select c.CLTR_ID, c.CLTR_CD, c.CLTR_DESCRICAO, c.CLTR_MEMORIA_CALCULO, c.CLTR_INICIO_VIGENCIA, "
            "c.CLTR_FIM_VIGENCIA, c.CLTR_TIPO_ALIQUOTA, c.CLTR_NOMENCLATURA, c.CLTR_ANEXO, s.SITR_ID, s.SITR_CD, "
            "s.SITR_DESCRICAO from CLASSIFICACAO_TRIBUTARIA c join SITUACAO_TRIBUTARIA s on s.SITR_ID = c.CLTR_SITR_ID"):
        red = {}
        for t, v, pi, pf in q("select PERE_TBTO_ID, PERE_VALOR, PERE_INICIO_VIGENCIA, PERE_FIM_VIGENCIA "
                              "from PERCENTUAL_REDUCAO where PERE_CLTR_ID=?", cid):
            red.setdefault(SIGLA[t], []).append({"valor": v, "inicio": pi, "fim": pf})
        fund = q("select f.FDLG_TEXTO_CURTO, f.FDLG_TEXTO from FUNDAMENTACAO_CLASSIFICACAO fc join FUNDAMENTACAO_LEGAL f "
                 "on f.FDLG_ID = fc.FDCL_FDLG_ID where fc.FDCL_CLTR_ID=?", cid)
        trat = q("select t.TRTR_DESCRICAO, t.TRTR_IN_POSSUI_MONOFASIA from TRATAMENTO_CLASSIFICACAO tc join "
                 "TRATAMENTO_TRIBUTARIO t on t.TRTR_ID = tc.TRCL_TRTR_ID where tc.TRCL_CLTR_ID=?", cid)
        classif.setdefault(cd, []).append({
            "id": cid, "tributo": "IS" if sitr > 18 else "IBSCBS", "inicio": ini, "fim": fim,
            "cst": scd, "cst_descricao": sdesc, "descricao": desc, "memoria": memo, "tipo_aliquota": tipo,
            "nomenclatura": nomen, "anexo": anexo or None, "reducao": red,
            "fundamento": fund[0][0] if fund else "", "fundamento_texto": (fund[0][1] or "").replace("\\n", "\n") if fund else "",
            "tratamento": trat[0][0] if trat else "", "monofasia": bool(trat and trat[0][1]),
        })

    excecoes: dict[int, list] = {}
    for nid, cd, ini, fim in q("select ENCM_NCMA_ID, ENCM_NCM_CD, ENCM_INICIO_VIGENCIA, ENCM_FIM_VIGENCIA "
                               "from EXCECAO_NCM_APLICAVEL"):
        excecoes.setdefault(nid, []).append({"ncm": cd, "inicio": ini, "fim": fim})
    vinculos = []
    for nid, cd, cid, ini, fim, anum, aitem, atexto in q(
            "select a.NCMA_ID, a.NCMA_NCM_CD, a.NCMA_CLTR_ID, a.NCMA_INICIO_VIGENCIA, a.NCMA_FIM_VIGENCIA, "
            "x.ANXO_NUMERO, x.ANXO_NUMERO_ITEM, x.ANXO_TEXTO_ITEM from NCM_APLICAVEL a left join ANEXO x "
            "on x.ANXO_ID = a.NCMA_ANXO_ID"):
        vinculos.append({"ncm": cd, "classif_id": cid, "inicio": ini, "fim": fim, "anexo": anum,
                         "item": aitem, "texto": atexto, "excecoes": excecoes.get(nid, [])})

    # Imposto Seletivo: alíquota ad valorem por NCM (valor nulo = ainda não fixada em lei)
    is_ncm = [{"ncm": cd, "valor": v, "inicio": i, "fim": f}
              for cd, v, i, f in q("select p.AAVP_NCM_CD, a.AADV_VALOR, p.AAVP_INICIO_VIGENCIA, p.AAVP_FIM_VIGENCIA "
                                   "from ALIQUOTA_AD_VALOREM_PRODUTO p join ALIQUOTA_AD_VALOREM a on a.AADV_ID = p.AAVP_AADV_ID")]

    return {
        "fonte": "Calculadora de Tributos da Receita Federal (calculadora-rtc-regime-regular, licença MIT; "
                 "Portaria Cotec nº 342/2026)",
        "versao": vcod, "data_versao": vdata[:10], "descricao_versao": vdesc, "revisao": REVISAO,
        "aliquotas_referencia": aliquotas, "ncm": ncm, "classificacoes": classif,
        "vinculos": vinculos, "is_ncm": is_ncm,
    }


if __name__ == "__main__":
    dados = gerar(Path(sys.argv[1]))
    SAIDA.write_text(json.dumps(dados, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"{SAIDA.name}: base {dados['versao']} de {dados['data_versao']}, {len(dados['ncm'])} NCMs, "
          f"{len(dados['classificacoes'])} cClassTrib, {len(dados['vinculos'])} vínculos, "
          f"{SAIDA.stat().st_size // 1024} KB")
