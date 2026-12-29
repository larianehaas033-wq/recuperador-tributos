"""EFD-Contribuições retificadas (ZIP): um arquivo por mês, para validar no PVA, com o LEIA-ME do que mudou."""
from __future__ import annotations

import json
import zipfile
from datetime import date

from .. import config, db
from ..engine.apuracao import NaoRefeito, montar, n
from ..engine.comum import D
from ..rules.loader import carregar
from .relatorios import _brl, _livre

PASTAS = {"PEDIR": "1 - Validar no PVA", "SEM_VALOR": "2 - Sem valor a recuperar", "CONFERIR": "3 - Conferir antes de usar"}
FUNDAMENTOS = [
    ("ICMS fora do débito e do crédito", "STF, Tema 69; Lei 14.592/2023"),
    ("Produto monofásico e alíquota zero sem débito e sem crédito", "Lei 10.485/2002, 10.147/2000, 13.097/2015, 10.925/2004, "
     "12.839/2013; Lei 10.833/2003, art. 3º, § 2º"),
    ("Compra com ICMS-ST: crédito sobre a mercadoria, sem a parcela da ST", "STJ, Tema 1.231"),
    ("Cigarro: PIS/COFINS recolhido pelo fabricante; revenda sem débito e compra sem crédito", "Lei 9.532/1997, art. 53; "
     "Lei 11.196/2005, art. 62; Lei 10.833/2003, art. 3º, I, a"),
    ("IPI fora do crédito", "IN RFB 2.121/2022, art. 170; STJ, Tema 1.373"),
    ("Compra de pessoa física sem crédito", "Lei 10.833/2003, art. 3º, § 3º"),
    ("Devolução, perda e brinde devolvem o crédito", "Lei 10.833/2003, art. 3º, § 13"),
    ("Bonificação recebida em nota separada é receita", "Solução de Consulta Cosit 202/2021"),
    ("Receita financeira a 4,65%", "Decreto 8.426/2015"),
    ("Aluguel só com crédito quando pago a empresa, e nunca de veículo", "Lei 10.833/2003, art. 3º, IV"),
]


def _mes(p):
    return f"{p[5:]}/{p[:4]}"


def linhas_refeita(refeita: dict) -> list[list]:
    """Mês, situação, tributo, pago, débito certo, crédito certo, devido, diferença: para o Excel e o memorial."""
    nome = {"PEDIR": "A pedir", "SEM_VALOR": "Sem valor a pedir", "CONFERIR": "Conferir antes"}
    return [[_mes(m["periodo"]), nome[m["situacao"]], t, m["pago"][t], m["debito"][t], m["credito"][t], m["devido"][t],
             m["recuperar"][t], "; ".join(m["conferir"])] for m in refeita["meses"] for t in ("PIS", "COFINS")]


def _leia_me(e, meses, fora) -> str:
    out = ["EFD-CONTRIBUIÇÕES RETIFICADAS", f"{e['nome']} - gerado em {date.today():%d/%m/%Y}", "",
           "Estes arquivos ainda NÃO foram validados no PVA nem transmitidos.", "",
           "COMO USAR",
           "1. No PVA da EFD-Contribuições: Escrituração > Importar, e escolha o arquivo do mês.",
           "2. Verifique as pendências. Se aparecer erro, mande o relatório do PVA para corrigir o arquivo.",
           "3. Confira o número do recibo da EFD anterior (campo do registro 0000).",
           "4. Assine e transmita. Depois retifique a DCTF (até 12/2024) ou a DCTFWeb e só então faça o PER/DCOMP.", ""]
    for sit, pasta in PASTAS.items():
        ms = [m for m in meses if m["situacao"] == sit]
        if not ms:
            continue
        out += [pasta.upper()]
        for m in ms:
            total = sum(m["recuperar"].values())
            out.append(f"  {_mes(m['periodo'])}: pago {_brl(sum(m['pago'].values()))}, devido {_brl(sum(m['devido'].values()))}, "
                       + (f"a recuperar {_brl(total)}" if total > 0 else f"pago a menos {_brl(-total)}"))
            out += [f"      - {x}" for x in [*m["conferir"], *m["avisos"]]]
            if m["sem_recibo"]:
                out.append("      - Preencha no PVA o número do recibo da EFD anterior: o nome do arquivo importado não traz esse número.")
        out += ["", f"  Total: {_brl(sum(sum(m['recuperar'].values()) for m in ms))} (sem Selic)", ""]
    if fora:
        out += ["MESES QUE O PROGRAMA NÃO REFAZ"] + [f"  {_mes(p)}: {m}" for p, m in fora] + [""]
    out += ["REGRAS USADAS (na dúvida, a de menor risco para o cliente)"] + [f"  - {a}: {b}" for a, b in FUNDAMENTOS]
    return "\r\n".join(out)


def gerar(aid: int, progress=None, periodo: str | None = None) -> dict:
    """periodo (AAAA-MM): só a EFD daquele mês, em .txt, sem ZIP (mais rápido)."""
    avisar = progress or (lambda *_: None)
    with db.tx() as con:
        a = dict(con.execute("SELECT * FROM analises WHERE id=?", (aid,)).fetchone())
        e = dict(con.execute("SELECT * FROM empresas WHERE id=?", (a["empresa_id"],)).fetchone())
        revisoes = {(r["ncm"], r["tese"]): r["decisao"]
                    for r in con.execute("SELECT ncm, tese, decisao FROM revisoes_ncm WHERE empresa_id=?", (e["id"],))}
        refeita = json.loads(a["resumo_json"] or "{}").get("apuracao")
        if not refeita:
            raise ValueError("Esta análise não tem a apuração refeita: importe a EFD-Contribuições e o SPED Fiscal dos meses e "
                             "clique em \"Analisar de novo\".")
        avisar("Lendo os arquivos do cliente", 0.02)
        ap = montar(con, e["id"], carregar(), revisoes, periodo)
    if not ap:
        raise ValueError("As cópias dos arquivos SPED não estão mais no computador do programa: importe os arquivos de novo.")
    antes = {m["periodo"]: m for m in refeita["meses"]}
    if periodo:
        if periodo not in antes:
            raise ValueError(f"{_mes(periodo)} não foi refeito nesta análise.")
        return _um_mes(ap, e, aid, periodo, antes[periodo], avisar)
    nome = "".join(ch for ch in (e["nome"] or "empresa") if ch.isalnum() or ch in " -_")[:40].strip().replace(" ", "_")
    pasta = config.DATA_DIR / "relatorios"
    pasta.mkdir(parents=True, exist_ok=True)
    saida, meses, fora = _livre(pasta / f"EFD_retificadas_{nome}_analise{aid}.zip"), [], []
    with zipfile.ZipFile(saida, "w", zipfile.ZIP_DEFLATED) as z:
        for i, per in enumerate(sorted(antes)):
            avisar(f"Gerando a EFD de {_mes(per)}", 0.05 + 0.9 * i / len(antes))
            try:
                m = ap.mes(per, linhas=True)
            except NaoRefeito as x:
                fora.append((per, str(x)))
                continue
            if abs(sum(m["recuperar"].values()) - D(antes[per]["total"])) > D("0.05"):
                raise ValueError(f"Os dados de {_mes(per)} mudaram depois desta análise. Clique em \"Analisar de novo\" antes de "
                                 "gerar as EFD.")
            m["situacao"], m["conferir"] = antes[per]["situacao"], antes[per]["conferir"]
            linhas = m.pop("linhas")
            retif = linhas[0][3] == "1"
            m["sem_recibo"] = retif and not linhas[0][5]
            texto = "".join("|".join(p) + "\r\n" for p in linhas)
            z.writestr(f"{PASTAS[m['situacao']]}/EFD-Contribuicoes {per[5:]}-{per[:4]} {'Retificadora' if retif else 'Entrega'}.txt",
                       texto.encode("latin-1", "replace"))
            meses.append(m)
        fora += [(x["periodo"], x["motivo"]) for x in refeita["nao_refeitos"]]
        z.writestr("LEIA-ME.txt", _leia_me(e, meses, sorted(fora)).encode("utf-8-sig"))
    pedir = [m for m in meses if m["situacao"] == "PEDIR"]
    return {"nome": saida.name, "caminho": str(saida), "arquivos": len(meses), "pedir": len(pedir),
            "total": n(sum(sum(m["recuperar"].values()) for m in pedir)) if pedir else "0"}


def _um_mes(ap, e, aid, per, antes, avisar) -> dict:
    """A EFD-Contribuições de um mês só, pronta para o PVA."""
    avisar(f"Gerando a EFD de {_mes(per)}", 0.3)
    try:
        m = ap.mes(per, linhas=True)
    except NaoRefeito as x:
        raise ValueError(f"{_mes(per)} não pode ser refeito: {x}") from None
    if abs(sum(m["recuperar"].values()) - D(antes["total"])) > D("0.05"):
        raise ValueError(f"Os dados de {_mes(per)} mudaram depois desta análise. Clique em \"Analisar de novo\" antes de gerar a EFD.")
    linhas = m.pop("linhas")
    retif = linhas[0][3] == "1"
    nome = "".join(ch for ch in (e["nome"] or "empresa") if ch.isalnum() or ch in " -_")[:30].strip().replace(" ", "_")
    pasta = config.DATA_DIR / "relatorios"
    pasta.mkdir(parents=True, exist_ok=True)
    saida = _livre(pasta / f"EFD-Contribuicoes {per[5:]}-{per[:4]} {'Retificadora' if retif else 'Entrega'} {nome}.txt")
    saida.write_bytes("".join("|".join(p) + "\r\n" for p in linhas).encode("latin-1", "replace"))
    return {"nome": saida.name, "caminho": str(saida), "arquivos": 1, "periodo": per,
            "retificadora": retif, "sem_recibo": retif and not linhas[0][5]}
