"""Dossiê da recuperação de PIS/COFINS e contrato com o cliente: cadastro da empresa e da contabilidade, texto do contrato
editável na tela e os dois em PDF.

O cadastro da empresa sai dos próprios arquivos (SPED Fiscal 0000/0005, EFD-Contribuições 0000, ECD J930 com quem
assina pela empresa); o que a pessoa corrigir na tela fica gravado e vale sobre o que veio dos arquivos.
"""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

from .. import config, db
from ..engine.comum import D
from .efd_retificada import FUNDAMENTOS
from .relatorios import _brl, _cnpj, _livre

CAMPOS_EMPRESA = ("nome", "fantasia", "cnpj", "ie", "endereco", "numero", "complemento", "bairro", "municipio", "uf", "cep",
                  "telefone", "email", "representante", "cpf_representante", "cargo_representante")
CAMPOS_CONTABILIDADE = ("nome", "cnpj", "endereco", "municipio", "uf", "cep", "telefone", "email", "responsavel",
                        "cpf_responsavel", "crc")

PENDENCIAS = [
    "Contrato assinado pelo cliente antes do primeiro PER/DCOMP.",
    "Validar no PVA as EFD-Contribuições retificadas e transmitir.",
    "Retificar a DCTF (até 12/2024) ou o MIT/DCTFWeb (desde 01/2025) dos mesmos meses, com o débito da EFD retificada.",
    "Juntar os comprovantes de pagamento (DARF) de cada mês pedido.",
]


def _municipios() -> dict:
    p = Path(__file__).resolve().parents[1] / "rules" / "municipios_ibge.json"
    try:
        return json.loads(p.read_text(encoding="utf-8"))["municipios"]
    except (OSError, ValueError, KeyError):
        return {}


def _linhas(caminho: str, regs: tuple, ate: str = "") -> list[list[str]]:
    out = []
    try:
        with open(caminho, encoding="latin-1", errors="replace") as fh:
            for linha in fh:
                p = linha.rstrip("\r\n").split("|")
                if len(p) > 2 and p[1] in regs:
                    out.append(p)
                elif ate and len(p) > 2 and p[1] == ate:
                    break
    except OSError:
        pass
    return out


_LIDOS: dict = {}   # (empresa, arquivos e datas) -> dados lidos: a ECD é grande e o J930 fica no fim dela


def _dos_arquivos(con, eid: int) -> tuple[dict, dict]:
    """Empresa e contabilidade como os arquivos do cliente trazem (o mais recente primeiro)."""
    arqs = db.rows(con, "SELECT tipo, caminho FROM arquivos_sped WHERE empresa_id=? AND tipo IN ('EFD_ICMS_IPI','EFD_CONTRIB','ECD') "
                        "ORDER BY periodo_ini DESC", (eid,))
    chave = (eid, tuple((a["tipo"], a["caminho"], _mtime(a["caminho"])) for a in arqs))
    if chave not in _LIDOS:
        _LIDOS.clear()
        _LIDOS[chave] = _ler_arquivos(arqs)
    emp, cont = _LIDOS[chave]
    return dict(emp), dict(cont)


def _mtime(caminho: str) -> float:
    try:
        return Path(caminho).stat().st_mtime
    except OSError:
        return 0.0


def _ler_arquivos(arqs) -> tuple[dict, dict]:
    emp, cont = {}, {}
    mun = _municipios()
    for a in arqs:
        if a["tipo"] == "EFD_ICMS_IPI" and not emp.get("endereco"):
            for p in _linhas(a["caminho"], ("0000", "0005", "0100"), ate="0150"):
                if p[1] == "0000" and len(p) > 11:
                    emp.setdefault("nome", p[6]); emp.setdefault("cnpj", p[7]); emp.setdefault("uf", p[9])
                    emp.setdefault("ie", p[10]); emp.setdefault("municipio", (mun.get(p[11]) or [""])[0])
                elif p[1] == "0005" and len(p) > 10:
                    for k, i in (("fantasia", 2), ("cep", 3), ("endereco", 4), ("numero", 5), ("complemento", 6),
                                 ("bairro", 7), ("telefone", 8), ("email", 10)):
                        if p[i]:
                            emp[k] = p[i]
                elif p[1] == "0100" and len(p) > 14 and not cont:
                    cont = {"responsavel": p[2], "cpf_responsavel": p[3], "crc": p[4], "cnpj": p[5], "cep": p[6],
                            "endereco": " ".join(x for x in (p[7], p[8], p[9], p[10]) if x), "telefone": p[11],
                            "email": p[13], "municipio": (mun.get(p[14]) or [""])[0], "uf": (mun.get(p[14]) or ["", ""])[1]}
        elif a["tipo"] == "ECD" and not emp.get("representante"):
            for p in _linhas(a["caminho"], ("J930",)):
                # 900 = contador; quem assina com e-CNPJ (14 dígitos) é a própria empresa, não o representante
                if len(p) > 5 and p[5] != "900" and len(p[3]) == 11 and not emp.get("representante"):
                    emp["representante"], emp["cpf_representante"], emp["cargo_representante"] = p[2], p[3], p[4]
                elif len(p) > 6 and p[5] == "900" and not cont.get("responsavel"):
                    cont.update(responsavel=p[2], cpf_responsavel=p[3], crc=p[6])
        elif a["tipo"] == "EFD_CONTRIB" and not emp.get("nome"):
            for p in _linhas(a["caminho"], ("0000",), ate="0001"):
                if len(p) > 11:
                    emp.update(nome=p[8], cnpj=p[9], uf=p[10], municipio=(mun.get(p[11]) or [""])[0])
    return emp, cont


def _guardado(con, chave: str) -> dict:
    r = con.execute("SELECT valor FROM cadastros WHERE chave=?", (chave,)).fetchone()
    return json.loads(r["valor"]) if r else {}


def cadastro(eid: int) -> dict:
    """Dados da empresa e da contabilidade: o que foi gravado na tela vale sobre o que veio dos arquivos."""
    with db.tx() as con:
        emp, cont = _dos_arquivos(con, eid)
        ge, gc = _guardado(con, f"empresa:{eid}"), _guardado(con, "contabilidade")
    empresa = {k: (ge.get(k) if ge.get(k) not in (None, "") else emp.get(k, "")) for k in CAMPOS_EMPRESA}
    contab = {k: (gc.get(k) if gc.get(k) not in (None, "") else cont.get(k, "")) for k in CAMPOS_CONTABILIDADE}
    return {"empresa": empresa, "contabilidade": contab, "contabilidade_gravada": bool(gc)}


def salvar_cadastro(eid: int, empresa: dict | None, contabilidade: dict | None) -> dict:
    with db.tx() as con:
        for chave, dados, campos in ((f"empresa:{eid}", empresa, CAMPOS_EMPRESA), ("contabilidade", contabilidade, CAMPOS_CONTABILIDADE)):
            if dados is not None:
                limpo = {k: str(dados.get(k) or "").strip()[:200] for k in campos}
                con.execute("INSERT INTO cadastros (chave, valor) VALUES (?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, "
                            "atualizado_em=CURRENT_TIMESTAMP", (chave, json.dumps(limpo, ensure_ascii=False)))
    return cadastro(eid)


# ------------------------------------------------------------------------------------------ dados da análise
def _analise(aid: int) -> tuple[dict, dict]:
    with db.tx() as con:
        a = dict(con.execute("SELECT * FROM analises WHERE id=?", (aid,)).fetchone())
        e = dict(con.execute("SELECT * FROM empresas WHERE id=?", (a["empresa_id"],)).fetchone())
    r = json.loads(a["resumo_json"] or "{}").get("apuracao")
    if not r:
        raise ValueError("Esta análise não tem a apuração refeita mês a mês: clique em \"Analisar de novo\".")
    return e, r


def _mes(p: str) -> str:
    return f"{p[5:]}/{p[:4]}"


def _end(d: dict) -> str:
    rua = ", ".join(x for x in (d.get("endereco"), d.get("numero"), d.get("complemento")) if x)
    return " - ".join(x for x in (rua, d.get("bairro"), "/".join(x for x in (d.get("municipio"), d.get("uf")) if x),
                                  f"CEP {d['cep']}" if d.get("cep") else "") if x) or "[endereço]"


def resumo(aid: int) -> dict:
    e, r = _analise(aid)
    meses = r["meses"]
    pedir = [m for m in meses if m["situacao"] == "PEDIR"]
    menos = [m for m in meses if m["situacao"] == "SEM_VALOR" and m["total"] < 0]
    return dict(empresa=e, apuracao=r, meses=meses, pedir=pedir, menos=menos,
                total=sum((D(str(m["total"])) for m in pedir), D(0)), a_menos=-sum((D(str(m["total"])) for m in menos), D(0)),
                ini=meses[0]["periodo"] if meses else "", fim=meses[-1]["periodo"] if meses else "")


# ------------------------------------------------------------------------------------------ contrato
def modelo_contrato(aid: int) -> str:
    s = resumo(aid)
    c = cadastro(s["empresa"]["id"])
    em, ct = c["empresa"], c["contabilidade"]
    rep = f", representada por {em['representante']}" + (f", CPF {em['cpf_representante']}" if em.get("cpf_representante") else "") \
        if em.get("representante") else ", representada por [nome], CPF [CPF]"
    menos = "; ".join(f"{_mes(m['periodo'])} ({_brl(-m['total'])})" for m in s["menos"]) or "nenhum"
    return f"""CONTRATO DE PRESTAÇÃO DE SERVIÇOS DE REVISÃO E RECUPERAÇÃO DE PIS/COFINS

CONTRATANTE: {em.get('nome') or '[razão social]'}, CNPJ {_cnpj(em.get('cnpj') or '') or '[CNPJ]'}, com sede em {_end(em)}{rep}.

CONTRATADA: {ct.get('nome') or '[razão social da contabilidade]'}, CNPJ {_cnpj(ct.get('cnpj') or '') or '[CNPJ]'}, com sede em {_end(ct)}, tendo como responsável técnico {ct.get('responsavel') or '[nome]'}, CRC {ct.get('crc') or '[CRC]'}.

Cláusula 1ª — Objeto. Revisão da apuração do PIS/COFINS de {_mes(s['ini'])} a {_mes(s['fim'])}; retificação das EFD-Contribuições e da DCTF ou do MIT/DCTFWeb desses meses; preparação e transmissão dos PER/DCOMP do valor pago a maior, estimado em {_brl(s['total'])} (sem Selic), conforme o dossiê anexo, que faz parte deste contrato.

Cláusula 2ª — Base do trabalho. O trabalho usa os arquivos entregues pela CONTRATANTE e os obtidos na Receita Federal e na Secretaria da Fazenda. A CONTRATANTE declara que esses documentos são verdadeiros e completos e responde por eles.

Cláusula 3ª — Critério. A CONTRATADA segue a legislação vigente e, na dúvida, a posição da Receita Federal (menor risco). Teses que dependam de ação judicial não fazem parte deste contrato.

Cláusula 4ª — Obrigações da CONTRATANTE. (a) Fornecer os documentos pedidos e a procuração eletrônica no e-CAC só para os serviços necessários, com prazo; (b) regularizar o que o dossiê aponta como pendência dela, inclusive tributos estaduais; (c) corrigir no cadastro de produtos os NCM indicados; (d) guardar os documentos por 5 anos e apresentá-los se houver intimação.

Cláusula 5ª — Ciência dos achados. A CONTRATANTE declara ter recebido o dossiê e ter sido informada dos achados e pendências nele descritos, inclusive dos meses em que o imposto foi pago a menos ({menos}), que serão regularizados.

Cláusula 6ª — Honorários. [Opção A: R$ [valor] fixo, pago em [condições].] [Opção B: [percentual]% sobre o valor efetivamente compensado ou restituído, pago a cada compensação efetivada ou restituição recebida.] [Opção C: combinação de A e B.] Não incidem honorários sobre valores apenas pedidos e ainda não usados.

Cláusula 7ª — Não homologação. Se a Receita Federal não homologar, total ou parcialmente, uma compensação: (a) a CONTRATADA apresenta a manifestação de inconformidade [incluída no preço / cobrada à parte]; (b) os honorários pagos sobre a parte não homologada são [devolvidos / abatidos dos próximos pagamentos]; (c) o débito, a multa de mora e os juros cabem à CONTRATANTE, salvo erro técnico da CONTRATADA.

Cláusula 8ª — Responsabilidade técnica. A CONTRATADA responde pela correção técnica dos cálculos e das escriturações que elaborar, nos limites deste contrato e da documentação recebida.

Cláusula 9ª — Sigilo e proteção de dados. Os dados da CONTRATANTE são usados só para este trabalho, guardados em ambiente seguro e não compartilhados, salvo exigência legal (Lei 13.709/2018).

Cláusula 10 — Prazo e rescisão. Vigência até a homologação dos pedidos ou o fim do prazo de homologação. A rescisão antecipada não dispensa os honorários sobre valores já compensados ou restituídos.

Cláusula 11 — Foro. Comarca de {ct.get('municipio') or '[cidade]'}/{ct.get('uf') or 'SC'}.

{ct.get('municipio') or '[cidade]'}, {date.today():%d/%m/%Y}.


_______________________________________
CONTRATANTE: {em.get('nome') or ''}


_______________________________________
CONTRATADA: {ct.get('nome') or ''}


Testemunhas:

_______________________________________     _______________________________________
"""


def contrato(aid: int) -> dict:
    e, _ = _analise(aid)
    with db.tx() as con:
        g = _guardado(con, f"contrato:{e['id']}")
    if g.get("texto"):
        return {"texto": g["texto"], "editado": True}
    return {"texto": modelo_contrato(aid), "editado": False}


def salvar_contrato(aid: int, texto: str | None) -> dict:
    e, _ = _analise(aid)
    with db.tx() as con:
        if texto and texto.strip():
            con.execute("INSERT INTO cadastros (chave, valor) VALUES (?,?) ON CONFLICT(chave) DO UPDATE SET valor=excluded.valor, "
                        "atualizado_em=CURRENT_TIMESTAMP", (f"contrato:{e['id']}", json.dumps({"texto": texto[:100000]}, ensure_ascii=False)))
        else:   # texto vazio: volta ao modelo
            con.execute("DELETE FROM cadastros WHERE chave=?", (f"contrato:{e['id']}",))
    return contrato(aid)


def _nome_arquivo(e: dict) -> str:
    return "".join(ch for ch in (e.get("nome") or "empresa") if ch.isalnum() or ch in " -_")[:40].strip().replace(" ", "_")


def contrato_pdf(aid: int, progress=None) -> dict:
    from .provas import _Pdf
    e, _ = _analise(aid)
    texto = contrato(aid)["texto"]
    pdf = _Pdf("Contrato de prestação de serviços", e.get("nome") or "")
    for bloco in texto.split("\n\n"):
        b = bloco.strip("\n")
        if not b.strip():
            continue
        if b.isupper() and len(b) < 160:
            pdf.titulo(b)
        elif b.startswith("Cláusula") and " — " in b:
            cab, resto = b.split(" — ", 1)
            pdf.texto(cab, negrito=True)
            pdf.texto(resto)
        else:
            pdf.texto(b)
    saida = _livre(config.DATA_DIR / "relatorios" / f"Contrato_{_nome_arquivo(e)}.pdf")
    pdf.pdf.output(str(saida))
    return {"nome": saida.name, "caminho": str(saida)}


def contrato_doc(aid: int) -> dict:
    """O mesmo texto num .doc que o Word abre e edita."""
    import html
    e, _ = _analise(aid)
    texto = contrato(aid)["texto"]
    corpo = "".join(f"<p>{html.escape(b).replace(chr(10), '<br>')}</p>" for b in texto.split("\n\n") if b.strip())
    saida = _livre(config.DATA_DIR / "relatorios" / f"Contrato_{_nome_arquivo(e)}.doc")
    saida.write_text("<html><head><meta charset='utf-8'></head><body style='font-family:Arial;font-size:11pt'>"
                     f"{corpo}</body></html>", encoding="utf-8")
    return {"nome": saida.name, "caminho": str(saida)}


# ------------------------------------------------------------------------------------------ dossiê
def _motivo_curto(t: str) -> str:
    return t.split(" (")[0].split(":")[0]


def dossie_pdf(aid: int, progress=None) -> dict:
    from .provas import _Pdf
    avisar = progress or (lambda *_: None)
    avisar("Montando o dossiê", 0.2)
    s = resumo(aid)
    e, r = s["empresa"], s["apuracao"]
    c = cadastro(e["id"])
    em, ct = c["empresa"], c["contabilidade"]
    pdf = _Pdf("Dossiê da recuperação de PIS/COFINS", f"{e.get('nome') or ''} - {_cnpj(e.get('cnpj') or '')} - "
               f"{_mes(s['ini'])} a {_mes(s['fim'])} - gerado em {date.today():%d/%m/%Y}")

    pdf.titulo("1. Identificação")
    pdf.tabela(["Empresa", ""], [["Razão social", em.get("nome") or ""], ["CNPJ", _cnpj(em.get("cnpj") or "")],
                                 ["Inscrição estadual", em.get("ie") or ""], ["Endereço", _end(em)],
                                 ["Representante", " - ".join(x for x in (em.get("representante"), em.get("cpf_representante")) if x)]],
               [45, 137])
    pdf.tabela(["Contabilidade", ""], [["Razão social", ct.get("nome") or ""], ["CNPJ", _cnpj(ct.get("cnpj") or "")],
                                       ["Responsável técnico", " - ".join(x for x in (ct.get("responsavel"), ct.get("crc") and f"CRC {ct['crc']}") if x)],
                                       ["Contato", " - ".join(x for x in (ct.get("telefone"), ct.get("email")) if x)]], [45, 137])

    pdf.titulo("2. Resumo")
    linhas = [["PIS/COFINS a pedir (restituição ou compensação)", f"{_brl(s['total'])} em {len(s['pedir'])} meses (sem Selic)"]]
    if s["menos"]:
        linhas.append(["Meses pagos a menos, a regularizar", f"{_brl(s['a_menos'])} ({', '.join(_mes(m['periodo']) for m in s['menos'])})"])
    if r.get("energia"):
        linhas.append(["Crédito de energia elétrica possível (precisa das faturas em nome da empresa)", f"até {_brl(r['energia'])}"])
    icms = r.get("icms_regularizar") or []
    if icms:
        linhas.append(["ICMS a regularizar na SEFAZ (cupons fora do SPED Fiscal transmitido; tributo estadual, não se "
                       "compensa com o crédito federal)", "; ".join(f"{_mes(x['periodo'])}: {_brl(x['valor'])}" for x in icms)
                       + " + juros e multa de mora"])
    conferir = [m for m in s["meses"] if m["situacao"] == "CONFERIR"]
    if conferir:
        linhas.append(["Meses a conferir antes de pedir", ", ".join(_mes(m["periodo"]) for m in conferir)])
    pdf.tabela(["Item", "Valor"], linhas, [110, 72])
    pdf.texto("Critério: a lei e, na dúvida, a posição da Receita Federal (menor risco). Cada mês foi refeito item a item "
              "a partir das notas, dos cupons e da EFD transmitida, e a diferença para o que foi pago está explicada linha a linha.")

    avisar("Valores mês a mês", 0.4)
    pdf.titulo("3. Valores mês a mês")
    nome = {"PEDIR": "A pedir", "SEM_VALOR": "Pago a menos", "CONFERIR": "Conferir"}
    tab = []
    for m in s["meses"]:
        pago, dev = sum(D(str(v)) for v in m["pago"].values()), sum(D(str(v)) for v in m["devido"].values())
        top = sorted(m.get("explicacao") or [], key=lambda x: -abs(x["valor"]))[:2]
        tab.append([_mes(m["periodo"]), _brl(pago), _brl(dev), _brl(m["total"]), nome.get(m["situacao"], m["situacao"]),
                    "; ".join(_motivo_curto(x["texto"]) for x in top)])
    for x in r.get("nao_refeitos") or []:
        tab.append([_mes(x["periodo"]), "", "", "", "Fora do pedido", x["motivo"]])
    pdf.tabela(["Mês", "Pago", "Devido certo", "Diferença", "Situação", "Principais motivos"], tab, [16, 22, 22, 22, 20, 80],
               direita=(1, 2, 3))

    avisar("Ponto a ponto", 0.6)
    pdf.titulo("4. Ponto a ponto: de onde vem o valor (todo o período)")
    soma: dict = {}
    for m in s["meses"]:
        for x in m.get("explicacao") or []:
            soma[x["texto"]] = soma.get(x["texto"], D(0)) + D(str(x["valor"]))
    a_favor = sorted(((t, v) for t, v in soma.items() if v > 0), key=lambda x: -x[1])
    contra = sorted(((t, v) for t, v in soma.items() if v < 0), key=lambda x: x[1])
    if a_favor:
        pdf.texto("A favor do cliente (aumenta o valor a pedir)", negrito=True)
        pdf.tabela(["Motivo", "Valor"], [[t, _brl(v)] for t, v in a_favor], [150, 32], direita=(1,))
    if contra:
        pdf.texto("A favor da Receita (já descontado do valor)", negrito=True)
        pdf.tabela(["Motivo", "Valor"], [[t, _brl(v)] for t, v in contra], [150, 32], direita=(1,))
    pdf.texto("Fundamentos usados", negrito=True)
    pdf.tabela(["Regra", "Fundamento"], [[a, b] for a, b in FUNDAMENTOS], [105, 77])

    pdf.titulo("5. Achados de cada mês")
    for m in s["meses"]:
        av = [a for a in (m.get("avisos") or [])] + [f"Conferir: {c}" for c in (m.get("conferir") or [])]
        if av:
            pdf.texto(_mes(m["periodo"]), negrito=True)
            for a in av:
                pdf.texto(f"- {a}")

    pdf.titulo("6. Pendências antes do PER/DCOMP")
    pend = list(PENDENCIAS)
    if s["menos"]:
        pend.append(f"Regularizar os meses pagos a menos ({_brl(s['a_menos'])}).")
    if r.get("energia"):
        pend.append("Pedir ao cliente as faturas de energia elétrica em nome da empresa.")
    for x in icms:
        pend.append(f"ICMS de {_mes(x['periodo'])}: retificar o SPED Fiscal transmitido acrescentando só o bloco dos cupons "
                    f"(C400 a C490) e somando {_brl(x['valor'])} aos débitos do E110; retificar a DIME; pagar a diferença com "
                    "juros e multa de mora antes de qualquer fiscalização (denúncia espontânea, CTN art. 138); guardar a "
                    "explicação por escrito do fornecedor do sistema e a leitura da memória fiscal do ECF.")
    if conferir:
        pend.append("Resolver os meses a conferir: " + ", ".join(_mes(m["periodo"]) for m in conferir) + ".")
    for p in pend:
        pdf.texto(f"[  ] {p}")

    pdf.titulo("7. Roteiro de transmissão")
    for i, p in enumerate([
        "Transmitir a EFD-Contribuições retificadora de cada mês (o programa já preenche o recibo da EFD anterior).",
        "Retificar a DCTF ou o MIT/DCTFWeb do mês com o débito da EFD retificada.",
        "Depois do processamento, transmitir o PER/DCOMP de cada pagamento indevido ou a maior (DARF), em compensação "
        "com débitos federais ou em pedido de restituição.",
        "Guardar o pacote de provas de cada mês (EFD original e retificadora com recibos, DCTF/MIT, DARF e memória de cálculo)."], 1):
        pdf.texto(f"{i}. {p}")
    pdf.texto("Se a Receita não homologar: a multa isolada de 50% foi declarada inconstitucional (STF, Tema 736); ficam a multa "
              "de mora de 20% e a Selic sobre o débito compensado. Em caso de falsidade da declaração, a penalidade é maior. "
              "A Receita tem 5 anos para homologar.")
    avisar("Gravando", 0.9)
    saida = _livre(config.DATA_DIR / "relatorios" / f"Dossie_{_nome_arquivo(e)}_analise{aid}.pdf")
    pdf.pdf.output(str(saida))
    return {"nome": saida.name, "caminho": str(saida)}
