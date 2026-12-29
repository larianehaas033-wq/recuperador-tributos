"""ECD: os fatos da contabilidade que mudam o PIS/COFINS do mês e que não aparecem nas notas.

Lê do mesmo arquivo da ECD: receita financeira, outras receitas, aluguel (com quem recebe) e conta de energia elétrica.
Não grava nada: a apuração refeita (engine/apuracao.py) lê a cópia guardada quando precisa.
"""
from __future__ import annotations

import re
from pathlib import Path

from .ecd import _br

FINANCEIRA = re.compile(r"RENDIMENTO|APLICA|RENTAB|JUROS ATIVOS|JUROS RECEB|JUROS AUFER|DESCONTOS? OBTID|DESCONTOS? FINANCEIR|"
                        r"RECEITAS? FINANCEIR|VARIA\S+ (MONETARIA|CAMBIA)\S* ATIVA")
# não entram na base: já tributado de outra forma, isento ou receita que a lei exclui (Lei 10.833/2003, art. 1º, § 3º)
FORA = re.compile(r"DIVIDENDO|LUCROS? RECEB|EQUIVALENCIA|\bN\.? ?TRIB|NAO TRIB|REVERSAO|ALIENACAO|VENDA DE (ATIVO|IMOBILIZADO)")
# juros sobre capital próprio: alíquota cheia (9,25%), fora do Decreto 8.426/2015 (art. 1º). A Selic recebida é receita
# financeira tributada (STJ, Tema 1.237)
JCP = re.compile(r"JUROS S\S* (O )?CAPITAL|\bJCP\b")
VEICULO = re.compile(r"VEICULO|CARRO|CAMINH|MOTO\b|FURGAO|UTILITARIO")
MAQUINA = re.compile(r"MAQUINA|EQUIPAMENTO|EMPILHADEIRA|GERADOR|MOVEIS")
EMPRESA = re.compile(r"\bLTDA\b|\bS[/.]?A\b|\bEIRELI\b|\bME\b|\bEPP\b|ADMINISTRADORA|IMOBILIARIA|EMPREENDIMENTO|PARTICIPACOES|"
                     r"CONDOMINIO|\bSHOPPING\b|HOLDING|LOCADORA|LOCACOES|INCORPORADORA|\bCIA\b")
MES_HIST = re.compile(r"(?<!\d)(0[1-9]|1[0-2])/(20\d\d)(?!\d)")
SO_HISTORICO = {"DE", "DA", "DO", "REF", "VLR", "PGTO", "PAGTO", "ALUGUEL", "ALUGUEIS", "VALOR", "PREDIO", "SALA",
                "COMERCIAL", "ENTREGA", "VEICULO", "MES", "LOJA", "GALPAO", "IMOVEL", "TERRENO", "DESPESA", "LOCACAO"}


def _n(s: str) -> str:
    import unicodedata
    t = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"\s+", " ", t).strip()


def quem_recebe(historico: str) -> tuple[str, str]:
    """('EMPRESA'|'PESSOA'|'', nome) de quem recebe o aluguel, pelo histórico ("... REF. 01/2025 - FULANA DE TAL")."""
    h = _n(historico)
    if " - " in h:
        nome = h.rsplit(" - ", 1)[1].strip(" .-")
        palavras = [w for w in re.findall(r"[A-Z]{2,}", nome) if w not in SO_HISTORICO]
        if EMPRESA.search(nome):
            return "EMPRESA", nome
        if len(palavras) >= 2 and not re.search(r"\d", nome):
            return "PESSOA", nome
    elif EMPRESA.search(h):
        return "EMPRESA", ""
    return "", ""


def ler_fatos(path: Path) -> dict:
    contas: dict[str, dict] = {}
    linhas_conta: dict[str, list] = {}
    atual = tipo = per = None
    financeira: dict[str, dict] = {}
    outras: dict[str, dict] = {}
    receita: dict[str, float] = {}
    energia: dict[str, float] = {}
    aluguel: list[dict] = []
    with open(path, encoding="latin-1") as f:
        for linha in f:
            p = linha.rstrip("\r\n").split("|")
            if len(p) < 3:
                continue
            reg = p[1]
            if reg == "I050":
                atual = p[6]
                contas[atual] = dict(nome=_n(p[8] if len(p) > 8 else ""), natureza=p[3], ref="", analitica=p[4] == "A")
                linhas_conta[atual] = p
            elif reg == "I051" and atual in contas:
                contas[atual]["ref"] = p[3] or ""
            elif reg == "I200":
                tipo, per = p[5], f"{p[3][4:8]}-{p[3][2:4]}"
            elif reg == "I250" and tipo != "E":
                c = contas.get(p[2])
                if not c or not c["analitica"] or c["natureza"] != "04":
                    continue
                ref, nome, v = c["ref"], c["nome"], _br(p[4])
                hist = p[8] if len(p) > 8 else ""
                if ref.startswith("3.01.01.01.01"):
                    receita[per] = receita.get(per, 0.0) + (v if p[5] == "C" else -v)
                elif ref.startswith("3.01.01.05.01") or (not ref and re.search(r"RECEITA|RENDIMENTO|JUROS ATIVOS", nome)
                                                        and not nome.startswith("(-)")):
                    if FORA.search(nome) or FORA.search(_n(hist)):
                        continue
                    jcp = JCP.search(nome) or JCP.search(_n(hist))
                    alvo = financeira if FINANCEIRA.search(nome) and not jcp else outras if ref.startswith("3.01.01.05.01") else None
                    if alvo is None:
                        continue
                    m = MES_HIST.search(hist)   # lançado depois, mas do mês escrito no histórico
                    q = f"{m[2]}-{m[1]}" if m else per
                    q = q if q <= per and q[:4] == per[:4] else per
                    d = alvo.setdefault(q, {})
                    d[p[2]] = d.get(p[2], 0.0) + (v if p[5] == "C" else -v)
                elif ref == "3.01.01.07.01.36" or re.search(r"ENERGIA ELETRICA", nome):
                    energia[per] = energia.get(per, 0.0) + (v if p[5] == "D" else -v)
                elif re.search(r"\bALUGU?E", nome) and p[5] == "D" and not nome.startswith("(-)"):
                    h = _n(hist)
                    papel, quem = quem_recebe(hist)
                    aluguel.append(dict(periodo=per, valor=round(v, 2), historico=hist.strip(), recebe=papel, nome=quem,
                                        tipo="VEICULO" if VEICULO.search(h + " " + nome) else
                                             "MAQUINA" if MAQUINA.search(h + " " + nome) else "IMOVEL"))
    arr = lambda d: {k: round(v, 2) for k, v in d.items()}  # noqa: E731
    por_conta = lambda d: {q: [(round(v, 2), c, contas[c]["nome"]) for c, v in x.items() if round(v, 2) > 0]  # noqa: E731
                           for q, x in d.items()}
    return dict(financeira=por_conta(financeira), outras=por_conta(outras), receita=arr(receita), energia=arr(energia),
                aluguel=aluguel, contas=linhas_conta,
                conta_receita=next((k for k, c in contas.items() if c["analitica"] and c["ref"].startswith("3.01.01.01.01")), ""))
