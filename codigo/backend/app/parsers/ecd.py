"""ECD (SPED Contábil): PIS e COFINS lançados mês a mês na contabilidade.

Serve de prova do que foi apurado nos meses em que a EFD-Contribuições veio vazia ou não foi entregue. Lê o plano de
contas (I050), o plano referencial (I051) e os lançamentos (I200/I250), sem os de encerramento (tipo E).
- Débito do mês: contas de dedução da receita (referencial 3.01.01.01.02.04 COFINS e .05 PIS, ou nome "(-) PIS/COFINS"
  no grupo de deduções): débitos menos estornos.
- Crédito do mês: contas de PIS/COFINS a recuperar ou a compensar do ativo: só os débitos (a apropriação do crédito).
"""
from __future__ import annotations

import re
from pathlib import Path

REF_DEBITO = {"3.01.01.01.02.04": "COFINS", "3.01.01.01.02.05": "PIS"}


def eh_ecd(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(12).startswith(b"|0000|LECD|")
    except OSError:
        return False


def _br(x: str) -> float:
    try:
        return float((x or "0").replace(".", "").replace(",", ".")) if "," in (x or "") else float(x or 0)
    except ValueError:
        return 0.0


def _tributo(nome: str) -> str | None:
    n = nome.upper()
    if "COFINS" in n:
        return "COFINS"
    if re.search(r"\bPIS\b", n):
        return "PIS"
    return None


def ler_ecd(path: Path) -> dict:
    contas: dict[str, dict] = {}
    atual = None
    cab = {}
    meses: dict[str, dict] = {}
    tipo_lcto = per = None
    usadas: dict[str, str] = {}
    receita: dict[str, float] = {}
    with open(path, encoding="latin-1") as f:
        for linha in f:
            p = linha.rstrip("\r\n").split("|")
            if len(p) < 3:
                continue
            reg = p[1]
            if reg == "0000":
                cab = dict(ini=f"{p[3][4:8]}-{p[3][2:4]}", fim=f"{p[4][4:8]}-{p[4][2:4]}", nome=p[5], cnpj=p[6], uf=p[7])
            elif reg == "I050":
                atual = p[6]
                contas[atual] = dict(natureza=p[3], analitica=p[4] == "A", nome=p[8] if len(p) > 8 else "", ref=None)
            elif reg == "I051" and atual in contas:
                contas[atual]["ref"] = p[3]
            elif reg == "I200":
                tipo_lcto, per = p[5], f"{p[3][4:8]}-{p[3][2:4]}"
            elif reg == "I250" and tipo_lcto != "E":
                c = contas.get(p[2])
                if not c:
                    continue
                if c["analitica"] and (c["ref"] or "").startswith("3.01.01.01.01"):  # receita bruta de vendas
                    v = _br(p[4])
                    receita[per] = receita.get(per, 0.0) + (v if p[5] == "C" else -v)
                    continue
                papel = _papel(c)
                if not papel:
                    continue
                trib = papel[1]
                v, dc = _br(p[4]), p[5]
                m = meses.setdefault(per, {}).setdefault(trib, {"debito": 0.0, "credito": 0.0})
                if papel[0] == "debito":
                    m["debito"] += v if dc == "D" else -v
                elif dc == "D":
                    m["credito"] += v
                usadas[p[2]] = f"{c['nome']} ({'débito' if papel[0] == 'debito' else 'crédito'} de {trib})"
    for m in meses.values():
        for t in m.values():
            t["debito"], t["credito"] = round(t["debito"], 2), round(t["credito"], 2)
    return dict(cab, meses=meses, contas=usadas, receita={k: round(v, 2) for k, v in receita.items()})


def _papel(c: dict) -> tuple[str, str] | None:
    """('debito'|'credito', tributo) da conta, ou None."""
    nome = (c["nome"] or "").upper()
    trib = _tributo(nome)
    if c["ref"] in REF_DEBITO:
        return ("debito", trib or REF_DEBITO[c["ref"]])
    if not trib or not c["analitica"]:
        return None
    if c["natureza"] == "04" and nome.lstrip().startswith("(-)"):
        return ("debito", trib)
    if c["natureza"] == "01" and re.search(r"RECUPERAR|COMPENSAR", nome):
        return ("credito", trib)
    return None
