"""Relatórios da análise: Excel (memória de cálculo completa) e PDF (resumo para o cliente)."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.worksheet.worksheet import Worksheet

_append_original = Worksheet.append


def _append_limpo(self, linha):
    """Remove caracteres de controle que alguns sistemas gravam no SPED e que o Excel não aceita."""
    return _append_original(self, [ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v for v in linha])


Worksheet.append = _append_limpo
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from ..engine.comum import operacao
from ..engine.liquido import TESES_DESCONTO
from .. import config, db
from ..rules.loader import carregar

NAVY = "0B1F3A"
GOLD = "C9A24B"
VIA = {"ADMINISTRATIVO_FEDERAL": "Administrativo (Receita Federal)",
       "ADMINISTRATIVO_ESTADUAL": "Administrativo (Sefaz da UF)", "JUDICIAL": "Judicial"}
NAT = {"RESTITUICAO": "Restituição/compensação", "CREDITO_EXTEMPORANEO": "Crédito a aproveitar", "RISCO": "Risco"}


def _carregar(analise_id: int) -> tuple[dict, dict, list[dict]]:
    with db.tx() as con:
        a = dict(con.execute("SELECT * FROM analises WHERE id=?", (analise_id,)).fetchone())
        e = dict(con.execute("SELECT * FROM empresas WHERE id=?", (a["empresa_id"],)).fetchone())
        c = db.rows(con, "SELECT * FROM creditos_identificados WHERE analise_id=? ORDER BY tributo, periodo, tese",
                    (analise_id,))
    a["resumo"] = json.loads(a["resumo_json"] or "{}")
    a["avisos"] = json.loads(a["avisos_json"] or "[]")
    return a, e, c


def _cnpj(c: str) -> str:
    return f"{c[:2]}.{c[2:5]}.{c[5:8]}/{c[8:12]}-{c[12:]}" if c and len(c) == 14 else (c or "")


def _brl(v: float) -> str:
    s = f"{v:,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def _livre(out: Path) -> Path:
    """Se o arquivo anterior ainda está aberto no Excel (bloqueado), grava com outro nome."""
    try:
        if out.exists():
            out.rename(out)  # falha no Windows se outro programa estiver com o arquivo aberto
        return out
    except OSError:
        return out.with_name(f"{out.stem}_{datetime.now():%H%M%S}{out.suffix}")


def _nome_arquivo(e: dict, analise_id: int, ext: str) -> Path:
    nome = "".join(ch for ch in (e["nome"] or "empresa") if ch.isalnum() or ch in " -_")[:40].strip().replace(" ", "_")
    return _livre(config.DATA_DIR / "relatorios" / f"Recuperacao_{nome}_analise{analise_id}.{ext}")


# ------------------------------------------------------------------------------------------ Excel
def _nota(c: dict) -> str:
    num = c.get("num_doc") or ""
    if not num and len(c.get("chave") or "") == 44 and c["chave"][25:34].isdigit():
        num = str(int(c["chave"][25:34]))
    item = c.get("num_item")
    return f"{num} (item {int(item) if str(item).isdigit() else item})" if num and item else num


def gerar_excel(analise_id: int) -> Path:
    a, e, creds = _carregar(analise_id)
    base = carregar()
    wb = Workbook()
    head = Font(bold=True, color="FFFFFF")
    fill = PatternFill("solid", fgColor=NAVY)
    thin = Side(style="thin", color="D0D5DD")
    money = '#,##0.00'

    def cabecalho(ws, cols, widths):
        ws.append(cols)
        for i, w in enumerate(widths, 1):
            c = ws.cell(row=ws.max_row, column=i)
            c.font, c.fill = head, fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = ws.cell(row=ws.max_row + 1, column=1)

    # Resumo
    ws = wb.active
    ws.title = "Resumo"
    r = a["resumo"]
    liq = r["liquido"]
    ws["A1"] = "Recuperação de créditos tributários"
    ws["A1"].font = Font(bold=True, size=15, color=NAVY)
    linhas = [
        ("Empresa", e["nome"]), ("CNPJ", _cnpj(e["cnpj"])), ("UF", e["uf"]),
        ("Regime PIS/COFINS", (e["regime"] or "não identificado").replace("_", " ").title()),
        ("Períodos analisados", f"{a['periodo_ini'] or '-'} a {a['periodo_fim'] or '-'}"),
        ("Data da análise", a["criado_em"]), ("Base de regras", a["versao_regras"]),
        ("Selic carregada até", a["selic_ate"] or "não carregada"),
        ("Prazo de 5 anos: considerados pagamentos/documentos a partir de", a["data_corte_prescricao"]),
        ("", ""),
        ("Total encontrado, corrigido pela Selic (bruto)", liq["bruto"]),
        *[(f"   (-) {d['nome']}", 0 - d["corrigido"]) for d in liq["descontos"]],
        ("VALOR LÍQUIDO A RECUPERAR", liq["liquido"]),
        ("   Restituível (dinheiro ou compensação)", liq["restituivel"]),
        ("   Crédito a aproveitar (saldo credor)", liq["saldo_credor"]),
        *([("   (-) A pagar nos meses em que o crédito errado é maior (sem multa)", -liq["a_pagar"])]
          if liq["a_pagar"] else []),
        ("Crédito das compras a conferir (pode reduzir o líquido)", liq["a_conferir"]),
        ("Não comprovado automaticamente (fora dos totais)", r.get("a_verificar", 0)),
        ("Outros riscos comprovados (não descontados do líquido)", liq["outros_riscos"]),
        ("Riscos não comprovados (conferir)", r.get("riscos_a_verificar", 0)),
        ("Valores perdidos pelo prazo de 5 anos", r.get("prescrito", 0)),
    ]
    ops = r.get("operacoes") or {}
    for op, nome in (("SAIDA", "Saídas (vendas) auditadas"), ("ENTRADA", "Entradas (compras) auditadas")):
        o = ops.get(op)
        if not o:
            continue
        linhas += [("", ""), (nome, f"{o['notas']} notas · {o['itens']} itens"),
                   ("   Valor das operações examinadas", o["valor_operacoes"]),
                   ("   A recuperar comprovado (corrigido)", o["recuperar_corrigido"]),
                   ("   Não comprovado (fora dos totais)", o["nao_comprovado"]),
                   ("   Riscos comprovados", o["riscos"])]
        if op == "SAIDA" and o.get("notas_sem_produtos"):
            linhas += [("   Vendas sem os produtos (NFC-e só no resumo C175, sem XML)",
                        f"{o['notas_sem_produtos']} notas · R$ {o['valor_sem_produtos']:,.2f}"
                        .replace(",", "X").replace(".", ",").replace("X", "."))]
    for i, (k, v) in enumerate(linhas, start=3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=bool(k))
        c = ws.cell(row=i, column=2, value=v)
        if isinstance(v, (int, float)):
            c.number_format = money
    ws.column_dimensions["A"].width = 62
    ws.column_dimensions["B"].width = 42
    row = len(linhas) + 5
    ws.cell(row=row, column=1, value="Por tese").font = Font(bold=True, color=NAVY, size=12)
    row += 1
    cols = ["Tese", "Via", "Itens", "Restituível", "Corrigido (Selic)", "Saldo credor", "Não comprovado", "Risco"]
    for i, h in enumerate(cols, 1):
        c = ws.cell(row=row, column=i, value=h)
        c.font, c.fill = head, fill
    for t in r.get("teses", []):
        row += 1
        vals = [t["nome"], VIA.get(t["via"], t["via"]), t["qtd"], t["restituivel"], t["corrigido"],
                t["saldo_credor"], t["baixa"], t["risco"]]
        for i, v in enumerate(vals, 1):
            c = ws.cell(row=row, column=i, value=v)
            if i >= 4:
                c.number_format = money
    for col, w in zip("CDEFGH", (8, 16, 18, 16, 14, 14)):
        ws.column_dimensions[col].width = w
    if a["avisos"]:
        row += 2
        ws.cell(row=row, column=1, value="Avisos da análise").font = Font(bold=True, color="B42318")
        for av in a["avisos"]:
            row += 1
            ws.cell(row=row, column=1, value=av).alignment = Alignment(wrap_text=True)

    if r.get("apuracao"):
        _aba_refeita(wb, r["apuracao"], head, fill, money)

    # Analítico
    ws = wb.create_sheet("Créditos")
    cols = ["Tributo", "Tese", "Natureza", "Via", "Competência", "Data", "Chave da NF-e", "Nota nº (item)", "Cód. item",
            "Descrição", "NCM", "CFOP", "CST escriturado", "CST correto", "Base original", "Base correta",
            "Valor pago", "Valor a recuperar", "Restituível", "Saldo credor", "Corrigido (Selic)", "Confiança",
            "Prazo de 5 anos", "Fundamento", "Observação", "Operação"]
    cabecalho(ws, cols, [9, 34, 18, 22, 11, 11, 46, 10, 12, 30, 11, 7, 9, 9, 13, 13, 13, 13, 13, 13, 14, 10, 12,
                         60, 50])
    for c in creds:
        if c["natureza"] == "RISCO":
            continue
        ws.append([c["tributo"], base.teses.get(c["tese"], {}).get("nome", c["tese"]), NAT.get(c["natureza"]),
                   VIA.get(c["via"]), c["periodo"], c["data"], c["chave"], _nota(c), c["cod_item"],
                   c["descricao"], c["ncm"], c["cfop"], c["cst_escriturado"], c["cst_correto"], c["base_original"],
                   c["base_correta"], c["valor_pago"], c["valor_recuperar"], c["valor_restituivel"],
                   c["valor_saldo_credor"], c["valor_corrigido"], c["confianca"],
                   "Prescrito" if c["prescrito"] else ("Excluído" if c["excluido"] else "No prazo"), c["fundamento"],
                   c["observacao"], "Saída" if operacao(c["cfop"], c["tese"]) == "SAIDA" else "Entrada"])
    for row in ws.iter_rows(min_row=2, min_col=15, max_col=21):
        for cell in row:
            cell.number_format = money
    ws.auto_filter.ref = ws.dimensions

    # Riscos
    ws = wb.create_sheet("Riscos")
    cabecalho(ws, ["Tributo", "Risco", "Competência", "Data", "Chave", "Nota nº (item)", "Cód. item", "Descrição",
                   "NCM", "CFOP", "CST", "Valor em risco", "Confiança", "Fundamento", "Observação", "Operação"],
              [9, 40, 11, 11, 46, 14, 12, 30, 11, 7, 7, 14, 10, 60, 50, 10])
    for c in creds:
        if c["natureza"] != "RISCO":
            continue
        ws.append([c["tributo"], base.teses.get(c["tese"], {}).get("nome", c["tese"]), c["periodo"], c["data"],
                   c["chave"], _nota(c), c["cod_item"], c["descricao"], c["ncm"], c["cfop"], c["cst_escriturado"],
                   c["valor_recuperar"], c["confianca"], c["fundamento"], c["observacao"],
                   "Saída" if operacao(c["cfop"], c["tese"]) == "SAIDA" else "Entrada"])
        ws.cell(row=ws._current_row, column=12).number_format = money   # max_row é lento
    ws.auto_filter.ref = ws.dimensions

    # Malha fiscal (cruzamentos que o fisco faz com a escrituração do cliente)
    _aba_malha(wb, a["empresa_id"], cabecalho, base)
    _aba_compras(wb, a, cabecalho)

    # Por competência
    ws = wb.create_sheet("Por competência")
    cabecalho(ws, ["Competência", "PIS", "COFINS", "ICMS", "Total"], [13, 16, 16, 16, 16])
    for s in r.get("serie", []):
        ws.append([s["periodo"], s["PIS"], s["COFINS"], s["ICMS"], s["PIS"] + s["COFINS"] + s["ICMS"]])
        for i in range(2, 6):
            ws.cell(row=ws.max_row, column=i).number_format = money

    # Roteiro
    ws = wb.create_sheet("Como recuperar")
    ws.column_dimensions["A"].width = 120
    ws.append(["Passo a passo por tese encontrada"])
    ws["A1"].font = Font(bold=True, size=13, color=NAVY)
    for t in r.get("teses", []):
        info = base.teses.get(t["tese"], {})
        ws.append([""])
        ws.append([info.get("nome", t["tese"])])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True, color=NAVY)
        ws.append([f"Fundamento: {info.get('fundamento', '')}"])
        ws.cell(row=ws.max_row, column=1).alignment = Alignment(wrap_text=True)
        for i, p in enumerate(info.get("roteiro", []), 1):
            ws.append([f"{i}. {p}"])
            ws.cell(row=ws.max_row, column=1).alignment = Alignment(wrap_text=True)

    # Cadastro tributário sugerido
    _aba_cadastro(wb, e["id"], cabecalho)

    # Metodologia
    ws = wb.create_sheet("Metodologia")
    ws.column_dimensions["A"].width = 120
    textos = [
        "Como os valores foram calculados",
        "Fontes: EFD-Contribuições, EFD ICMS/IPI e XMLs de NF-e/NFC-e importados. Notas canceladas são ignoradas.",
        "PIS/COFINS: o que reduz a contribuição devida só vira restituição até o valor recolhido na competência "
        "(registros M200 e M600, campo 13). O excedente aparece como saldo credor.",
        "Correção: Selic acumulada do mês seguinte ao pagamento até o mês anterior ao da análise, mais 1% "
        "(Lei 9.250/1995, art. 39, § 4º). Vencimento estimado no dia 25 do mês seguinte à competência. "
        "Para ICMS a correção é uma estimativa: cada UF tem índice e rito próprios.",
        "Créditos a aproveitar (extemporâneos) não são corrigidos.",
        "Prazo: 5 anos contados do pagamento (restituição) ou da emissão do documento (crédito). CTN, art. 168.",
        "Comprovação automática: um valor só entra nos totais quando o NCM consta da lista legal (leis e Tabelas 4.3.10, "
        "4.3.11 e 4.3.13 da EFD-Contribuições); nos códigos com 'Ex' ou que dependem da destinação, quando a descrição "
        "do produto confere com o texto legal ou o fornecedor tratou o mesmo NCM da mesma forma no XML de compra; "
        "nos créditos de compra, quando o cadastro 0200 mostra revenda/insumo e o item foi revendido. "
        "O que não se comprova fica listado com o motivo, fora dos totais.",
        "PIS e COFINS são extintos em 01/03/2027 (LC 214/2025; acordo no STF, ADIs 8.053 e 8.071); valores de competências até 02/2027 continuam "
        "recuperáveis dentro do prazo de 5 anos.",
        f"Base de regras usada: {a['versao_regras']}.",
    ]
    for i, t in enumerate(textos):
        ws.append([t])
        ws.cell(row=ws.max_row, column=1).alignment = Alignment(wrap_text=True)
        if i == 0:
            ws.cell(row=ws.max_row, column=1).font = Font(bold=True, size=13, color=NAVY)

    borda = Border(bottom=thin)
    for sh in (wb["Créditos"], wb["Riscos"]):
        for row in sh.iter_rows(min_row=2):
            for cell in row:
                cell.border = borda
    out = _nome_arquivo(e, analise_id, "xlsx")
    wb.save(out)
    return out


CAD_COLS = [("Cód. item", "cod_item", 12), ("Descrição", "descricao", 34), ("NCM", "ncm", 11), ("Tipo", "tipo_item", 13),
            ("Vendido no período", "valor_vendido", 15), ("Divergências com o uso atual", "divergencias", 40),
            ("CST PIS/COFINS atual", "atual_cst_pis_cofins", 10), ("CST PIS/COFINS sugerido", "cst_pis_cofins", 10),
            ("Enquadramento PIS/COFINS", "grupo_pis_cofins", 28), ("CST ICMS atual", "atual_cst_icms", 9),
            ("CST ICMS sugerido", "cst_icms", 9), ("CSOSN sugerido (Simples)", "csosn", 10),
            ("cClassTrib atual", "atual_cclasstrib", 11), ("CST IBS/CBS", "cst_ibscbs", 8), ("cClassTrib", "cclasstrib", 11),
            ("Redução IBS/CBS (%)", "reducao_ibscbs", 9), ("Enquadramento IBS/CBS", "grupo_ibscbs", 30),
            ("Fundamento IBS/CBS", "fundamento_ibscbs", 45), ("NBS", "nbs", 22), ("Comprovação", "comprovacao", 12),
            ("Observação", "observacao", 60)]


def _aba_malha(wb, empresa_id: int, cabecalho, base) -> None:
    from .. import db
    from ..engine import malha
    with db.tx() as con:
        alertas = malha.verificar(con, empresa_id, base)
    ws = wb.create_sheet("Malha fiscal")
    cabecalho(ws, ["Gravidade", "Alerta", "Tributo", "Competência", "Entrada/Saída", "Nº da nota", "Documento",
                   "Chave", "Valor", "Detalhe", "Fundamento", "Como corrigir", "Visto do contador"],
              [10, 44, 12, 11, 14, 16, 26, 46, 14, 50, 70, 60, 18])
    for al in alertas:
        num = al.get("numero") or ""
        ws.append(["Alta" if al["gravidade"] == "ALTA" else "Média", al["titulo"], al["tributo"], al["periodo"],
                   al.get("operacao") or "", int(num) if num.isdigit() else num, al["documento"], al.get("chave"),
                   al["valor"], al["detalhe"], al["fundamento"], al["corrigir"], ""])
        ws.cell(row=ws._current_row, column=9).number_format = "#,##0.00"
        if al["gravidade"] == "ALTA":
            ws.cell(row=ws._current_row, column=1).font = Font(bold=True, color="B42318")
    if not alertas:
        ws.append(["", "Nenhum indício de malha encontrado nos arquivos importados."])
    ws.auto_filter.ref = ws.dimensions


def _aba_compras(wb, a, cabecalho) -> None:
    """Todos os produtos de compra: ICMS destacado pelo fornecedor x creditado na EFD, item a item."""
    from .. import db
    from ..engine import compras as cp
    with db.tx() as con:
        linhas = cp.listar(con, a["empresa_id"], a["periodo_ini"], a["periodo_fim"])
    ws = wb.create_sheet("Compras auditadas")
    cabecalho(ws, ["Nº da nota", "Data", "Item", "Cód. item", "Produto", "NCM", "CFOP", "CST fornecedor", "CST na EFD",
                   "Valor", "ICMS destacado", "ICMS creditado", "Diferença", "Situação", "Chave", "CNPJ emitente",
                   "Visto do contador"],
              [12, 11, 6, 10, 40, 11, 7, 12, 11, 12, 13, 13, 12, 44, 46, 16, 18])
    for r in linhas:
        num = r["nota"] or ""
        ws.append([int(num) if str(num).isdigit() else num, r["data"], r["item"], r["cod_item"], r["descricao"],
                   r["ncm"], r["cfop"], r["cst_fornecedor"], r["cst_efd"], r["valor"], r["destacado"], r["creditado"],
                   r["diferenca"], cp.SITUACOES[r["situacao"]], r["chave"], r["cnpj_emit"], ""])
        for c in (10, 11, 12, 13):
            ws.cell(row=ws._current_row, column=c).number_format = "#,##0.00"
        if r["situacao"] in ("MENOR", "FORA_EFD"):
            ws.cell(row=ws._current_row, column=14).font = Font(bold=True, color="B42318")
    if not linhas:
        ws.append(["", "", "", "", "Nenhuma compra com itens no período (importe a EFD ICMS/IPI e os XMLs ou a planilha do DF-e)."])
    ws.auto_filter.ref = ws.dimensions


def _aba_cadastro(wb, empresa_id: int, cabecalho) -> None:
    from ..engine.runner import gerar_cadastro
    linhas = gerar_cadastro(empresa_id)
    ws = wb.create_sheet("Cadastro tributário")
    cabecalho(ws, [c[0] for c in CAD_COLS], [c[2] for c in CAD_COLS])
    for ln in linhas:
        vals = []
        for _, k, _w in CAD_COLS:
            v = ln.get(k)
            if k == "divergencias":
                v = "; ".join(v) if v else ""
            elif k == "comprovacao":
                v = {"ALTA": "Comprovado", "Revisar NCM": "Revisar NCM"}.get(v, "Não comprovado")
            vals.append(v)
        ws.append(vals)
        ws.cell(row=ws._current_row, column=5).number_format = "#,##0.00"
        if ln["divergencias"]:
            ws.cell(row=ws._current_row, column=6).font = Font(bold=True, color="B42318")
    ws.auto_filter.ref = ws.dimensions


def gerar_excel_cadastro(empresa_id: int) -> Path:
    with db.tx() as con:
        e = dict(con.execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone())
    wb = Workbook()
    head = Font(bold=True, color="FFFFFF")
    fill = PatternFill("solid", fgColor=NAVY)

    def cabecalho(ws, cols, widths):
        ws.append(cols)
        for i, w in enumerate(widths, 1):
            c = ws.cell(row=ws.max_row, column=i)
            c.font, c.fill = head, fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = ws.cell(row=ws.max_row + 1, column=1)

    _aba_cadastro(wb, empresa_id, cabecalho)
    del wb["Sheet"]
    nome = "".join(ch for ch in (e["nome"] or "empresa") if ch.isalnum() or ch in " -_")[:40].strip().replace(" ", "_")
    out = _livre(config.DATA_DIR / "relatorios" / f"Cadastro_tributario_{nome}.xlsx")
    wb.save(out)
    return out


def _data_br(d: str | None) -> str:
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d and len(d) >= 10 else (d or "")


def gerar_excel_cruzamento(empresa_id: int, periodo: str | None = None) -> Path:
    """Cruzamento SPED x SEFAZ: aba Resumo (por tipo de inconsistência) e aba Inconsistências (nota a nota)."""
    from ..engine import cruzamento as cz
    with db.tx() as con:
        e = dict(con.execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone())
        r = cz.cruzar(con, empresa_id, periodo)
    wb = Workbook()
    head = Font(bold=True, color="FFFFFF")
    fill = PatternFill("solid", fgColor=NAVY)
    cor = {"ALTA": "B42318", "MEDIA": "B54708", "BAIXA": "475467"}
    nome_g = {"ALTA": "Alta", "MEDIA": "Média", "BAIXA": "Baixa"}

    def cabecalho(ws, cols, widths):
        ws.append(cols)
        for i, w in enumerate(widths, 1):
            c = ws.cell(row=ws.max_row, column=i)
            c.font, c.fill = head, fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = f"A{ws.max_row + 1}"  # string: não cria a linha 2 vazia

    res = r["resumo"]
    ws = wb.active
    ws.title = "Resumo"
    ws.append([f"Cruzamento SPED x SEFAZ: {e['nome']} ({_cnpj(e['cnpj'])})"])
    ws.cell(row=1, column=1).font = Font(bold=True, size=13, color=NAVY)
    ws.append([f"Gerado em {datetime.now():%d/%m/%Y %H:%M}. Notas do SPED: {res.get('notas_sped', 0)} · notas do SEFAZ "
               f"(XML/DF-e): {res.get('notas_sefaz', 0)} · conferidas nas duas: {res.get('notas_conferidas', 0)} · "
               f"itens conferidos: {res.get('itens_conferidos', 0)}"])
    if res.get("cobertura_ini"):
        ws.append([f"Notas do SEFAZ emitidas de {_data_br(res['cobertura_ini'])} a {_data_br(res['cobertura_fim'])}."])
    for a in r["avisos"]:
        ws.append([a])
    ws.append([])
    cabecalho(ws, ["Gravidade", "Inconsistência", "Escrituração", "Ocorrências", "Notas", "Diferença (SPED - SEFAZ)"],
              [11, 70, 18, 12, 10, 22])
    for l in res["por_tipo"]:
        ws.append([nome_g[l["gravidade"]], l["titulo"], l["escrituracao"], l["qtd"], l["notas"], l["diferenca"]])
        ws.cell(row=ws._current_row, column=1).font = Font(bold=True, color=cor[l["gravidade"]])
        ws.cell(row=ws._current_row, column=6).number_format = '#,##0.00'
    if not res["por_tipo"]:
        ws.append(["", "Nenhuma inconsistência entre o SPED e as notas do SEFAZ importadas."])
    ws.append([])
    ws.append(["Alta = imposto a menor ou crédito a maior (o fisco cobra). Média = dado diferente do documento "
               "(intimação, retificação). Baixa = conferir (forma de escriturar ou crédito não aproveitado)."])

    ws = wb.create_sheet("Inconsistências")
    cabecalho(ws, ["Gravidade", "Inconsistência", "Escrituração", "Entrada/Saída", "Competência", "Data", "Nº da nota",
                   "Participante", "Item", "Produto", "Campo", "No SPED", "No SEFAZ", "Diferença (SPED - SEFAZ)", "Detalhe",
                   "Como corrigir", "Fundamento", "Chave de acesso"],
              [10, 46, 15, 11, 11, 11, 11, 17, 7, 40, 16, 16, 16, 12, 45, 55, 55, 47])
    for a in r["inconsistencias"]:
        ws.append([nome_g[a["gravidade"]], a["titulo"], a["escrituracao"], a["operacao"],
                   f"{a['periodo'][5:]}/{a['periodo'][:4]}" if a["periodo"] else "", _data_br(a["data"]), a.get("numero_completo") or a["numero"],
                   _cnpj(a["participante"]), a["num_item"], a["produto"], a["campo"], a["sped"], a["sefaz"],
                   a["diferenca"], a["detalhe"], a["corrigir"], a["fundamento"], a["chave"]])
        ws.cell(row=ws._current_row, column=1).font = Font(bold=True, color=cor[a["gravidade"]])
        ws.cell(row=ws._current_row, column=14).number_format = '#,##0.00'
    ws.auto_filter.ref = ws.dimensions
    _abas_totais(wb, empresa_id, periodo, cabecalho)
    nome = "".join(ch for ch in (e["nome"] or "empresa") if ch.isalnum() or ch in " -_")[:40].strip().replace(" ", "_")
    suf = f"_{periodo}" if periodo else ""
    out = _livre(config.DATA_DIR / "relatorios" / f"Cruzamento_SPED_SEFAZ_{nome}{suf}.xlsx")
    out.parent.mkdir(parents=True, exist_ok=True)
    wb.save(out)
    return out


def _abas_totais(wb, empresa_id: int, periodo: str | None, cabecalho) -> None:
    """Abas Totais do mês e Notas da diferença (conferência dos totais da EFD ICMS/IPI com o SEFAZ)."""
    from ..engine import conferencia
    with db.tx() as con:
        meses = [periodo] if periodo else [r[0] for r in con.execute(
            "SELECT DISTINCT substr(periodo_ini,1,7) FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_ICMS_IPI' "
            "ORDER BY 1", (empresa_id,))]
        confs = [conferencia.conferir(con, empresa_id, m) for m in meses]
    ws = wb.create_sheet("Totais do mês")
    wn = wb.create_sheet("Notas da diferença")
    cabecalho(wn, ["Competência", "Operação", "Modelo", "Motivo", "Nº da nota", "Data", "Participante", "Valor",
                   "ICMS", "ICMS-ST", "Detalhe", "Chave de acesso"], [11, 10, 8, 50, 11, 11, 17, 13, 11, 11, 45, 47])
    ws.column_dimensions["A"].width = 52
    for col in "BCDEFGH":
        ws.column_dimensions[col].width = 15
    for c in confs:
        if c["saidas"] is None:
            continue
        comp = f"{c['periodo'][5:]}/{c['periodo'][:4]}"
        ws.append([f"Conferência dos totais: EFD ICMS/IPI x SEFAZ, {comp}"])
        ws.cell(row=ws.max_row, column=1).font = Font(bold=True, size=12, color=NAVY)
        for a in c["avisos"]:
            ws.append([a])
        for chave, nome_op in (("saidas", "Saídas"), ("entradas", "Entradas")):
            ws.append([])
            ws.append([nome_op, "Notas", "Valor", "Base ICMS", "ICMS", "ICMS-ST", "Situação"])
            for i in range(1, 8):
                ws.cell(row=ws.max_row, column=i).font = Font(bold=True)
            for l in c[chave]["linhas"]:
                for fonte, t in (("SEFAZ", l["sefaz"]), ("SPED", l["sped"]), ("Diferença (SPED - SEFAZ)", l["dif"])):
                    if t is None:
                        if fonte == "SEFAZ":
                            ws.append([f"{l['modelo']} · SEFAZ", "não importado"])
                        continue
                    sit = "" if fonte != "SPED" else ("Bate" if l["bate"] else ("Não bate" if l["bate"] is False else ""))
                    ws.append([f"{l['modelo']} · {fonte}", t["n"], t["vl"], t["bc"], t["icms"], t["st"], sit])
                    for i in range(3, 7):
                        ws.cell(row=ws.max_row, column=i).number_format = '#,##0.00'
            for g in c[chave]["composicao"]:
                for it in g["itens"]:
                    t = it["total"]
                    ws.append([f"   {g['modelo']}: {it['titulo']}", t["n"], t["vl"], t["bc"], t["icms"], t["st"]])
                    for i in range(3, 7):
                        ws.cell(row=ws.max_row, column=i).number_format = '#,##0.00'
                    for n in it["notas"]:
                        wn.append([comp, nome_op, g["modelo"], it["titulo"], n["numero"], _data_br(n["data"]),
                                   _cnpj(n["participante"] or ""), n["vl"], n["icms"], n["st"], n["detalhe"], n["chave"]])
        a = c["apuracao"]
        ws.append([])
        ws.append(["ICMS do mês", "No SPED", "Esperado pelo SEFAZ", "Diferença (SPED - SEFAZ)"])
        for i in range(1, 5):
            ws.cell(row=ws.max_row, column=i).font = Font(bold=True)
        sp, sf = a["sped"], a["sefaz"]
        for rot, v1, v2 in (("Débitos (documentos)", sp["debitos_documentos"], sf["debitos"]),
                            ("Créditos (documentos)", sp["creditos_documentos"], sf["creditos"]),
                            ("ICMS a recolher (E110)", sp["recolher"], sf.get("recolher")),
                            ("Saldo credor a transportar (E110)", sp["saldo_credor"], sf.get("saldo_credor"))):
            ws.append([rot, v1, v2, round((v1 or 0) - (v2 or 0), 2) if v1 is not None and v2 is not None else None])
            for i in range(2, 5):
                ws.cell(row=ws.max_row, column=i).number_format = '#,##0.00'
        ws.append([f"Crédito lançado acima do destacado: {_brl(a['credito_acima_destacado'])}. Débito de saídas "
                   f"autorizadas e não lançadas: {_brl(a['debito_saidas_nao_lancadas'])}. Sem XML do SEFAZ (vale o "
                   f"SPED): débitos {_brl(a['sem_xml']['debitos'])}, créditos {_brl(a['sem_xml']['creditos'])}."])
        ws.append([])
    wn.auto_filter.ref = wn.dimensions


def gerar_excel_correcao(empresa_id: int, periodo: str, res: dict) -> Path:
    """Relatório do SPED corrigido pelo SEFAZ: o que mudou (antes e depois) e o que não foi corrigido."""
    with db.tx() as con:
        e = dict(con.execute("SELECT * FROM empresas WHERE id=?", (empresa_id,)).fetchone())
    wb = Workbook()
    head = Font(bold=True, color="FFFFFF")
    fill = PatternFill("solid", fgColor=NAVY)

    def cabecalho(ws, cols, widths):
        ws.append(cols)
        for i, w in enumerate(widths, 1):
            c = ws.cell(row=ws.max_row, column=i)
            c.font, c.fill = head, fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.freeze_panes = f"A{ws.max_row + 1}"

    ws = wb.active
    ws.title = "Resumo"
    ws.append([f"SPED corrigido pelo SEFAZ: {e['nome']} ({_cnpj(e['cnpj'])}), competência {periodo[5:]}/{periodo[:4]}"])
    ws.cell(row=1, column=1).font = Font(bold=True, size=13, color=NAVY)
    ws.append([f"Gerado em {datetime.now():%d/%m/%Y %H:%M}. Arquivo: {Path(res['sped']).name}"])
    ws.append([f"Notas alteradas: {res['notas_alteradas']} · alterações: {len(res['mudancas'])} · não corrigidas: "
               f"{len(res['nao_corrigido'])}"])
    ws.append([f"ICMS dos C190: débitos {_brl(res['delta_debitos'])} · créditos {_brl(res['delta_creditos'])} "
               "(diferença levada ao E110)"])
    for a in res["avisos"]:
        ws.append([a])
    ws.append([])
    ws.append(["O arquivo sai sem assinatura, pronto para importar no sistema contábil, conferir e transmitir pelo PVA."])
    ws.column_dimensions["A"].width = 120

    ws = wb.create_sheet("O que mudou")
    cabecalho(ws, ["Nota", "Registro", "Item/produto", "Campo", "Antes", "Depois", "Motivo", "Chave de acesso"],
              [12, 9, 14, 18, 22, 22, 55, 47])
    for m in res["mudancas"]:
        ws.append([m["nota"], m["registro"], m["item"], m["campo"], m["antes"], m["depois"], m["motivo"], m["chave"]])
    ws.auto_filter.ref = ws.dimensions

    ws = wb.create_sheet("Não corrigido")
    cabecalho(ws, ["Nota", "Item/produto", "Inconsistência", "Motivo", "Chave de acesso"], [12, 14, 50, 80, 47])
    for n in res["nao_corrigido"]:
        ws.append([n["nota"], n["item"], n["inconsistencia"], n["motivo"], n["chave"]])
    ws.auto_filter.ref = ws.dimensions
    out = _livre(Path(res["sped"]).with_name(Path(res["sped"]).stem + "_o_que_mudou.xlsx"))
    wb.save(out)
    return out


# ------------------------------------------------------------------------------------------ PDF
def _texto_pdf(v) -> str:
    """Tira caracteres de controle e símbolos fora da fonte (emoji etc.) para o PDF não falhar."""
    import unicodedata
    t = ILLEGAL_CHARACTERS_RE.sub("", str(v or ""))
    return "".join(ch for ch in t if ord(ch) < 0x2100 or unicodedata.category(ch).startswith("P"))


def _aba_refeita(wb, ref: dict, head, fill, money) -> None:
    """Pago x devido de cada mês refeito e o porquê, por mês."""
    from .efd_retificada import linhas_refeita
    ws = wb.create_sheet("Apuração refeita")
    for i, (h, w) in enumerate((("Competência", 13), ("Situação", 18), ("Tributo", 10), ("Pago", 14), ("Débito certo", 14),
                                ("Crédito certo", 14), ("Devido", 14), ("Diferença (sem Selic)", 16), ("O que conferir", 80)), 1):
        c = ws.cell(row=1, column=i, value=h)
        c.font, c.fill = head, fill
        ws.column_dimensions[get_column_letter(i)].width = w
    for ln in linhas_refeita(ref):
        ws.append(ln)
    for linha in ws.iter_rows(min_row=2, min_col=4, max_col=8):
        for c in linha:
            c.number_format = money
    ws.append([])
    ws.append(["Total a pedir", None, None, None, None, None, None, ref["pedir"]])
    ws.cell(row=ws.max_row, column=1).font = Font(bold=True)
    ws.cell(row=ws.max_row, column=8).number_format = money
    ws.append([])
    ws.append(["Competência", "O que estava diferente do certo na declaração", None, None, None, None, None, "Efeito no imposto"])
    for c in ws[ws.max_row]:
        c.font = Font(bold=True)
    for m in ref["meses"]:
        for x in m["motivos"]:
            ws.append([f"{m['periodo'][5:]}/{m['periodo'][:4]}", x["motivo"], None, None, None, None, None, x["valor"]])
            ws.cell(row=ws.max_row, column=8).number_format = money
    ws.freeze_panes = "A2"


def _explicacao_liquido(liq: dict) -> list[str]:
    """Texto do quadro do valor líquido para o cliente."""
    out = []
    if liq.get("refeitos"):
        out.append("O PIS/COFINS de cada mês foi refeito com todas as notas e comparado com o que foi pago. O desconto é a "
                   "diferença entre o que foi encontrado item a item e o resultado dessa conta: crédito tomado sem direito, "
                   "venda sem imposto que a lei tributa e receita que não estava na declaração.")
    elif liq["descontos"]:
        out.append("O desconto é o crédito de PIS/COFINS que a empresa tomou nas compras sem ter direito. Ao retificar "
                   "a EFD-Contribuições para pedir a restituição, esse crédito também sai da conta do mês:")
    if liq["descontos"] and not liq.get("refeitos"):
        out += [f"- {d['nome']}: {_brl(d['corrigido'])} (sem Selic: {_brl(d['original'])})" for d in liq["descontos"]]
    out.append(f"Do líquido, {_brl(liq['restituivel'])} é restituível (dinheiro ou compensação) e "
               f"{_brl(liq['saldo_credor'])} é crédito a aproveitar.")
    if liq["a_pagar"]:
        meses = ", ".join(f"{p[5:]}/{p[:4]}" for p in liq["meses_a_pagar"])
        out.append(f"Em {meses}, o crédito errado passa do que há a recuperar: {_brl(liq['a_pagar'])} a pagar, já "
                   "abatido do líquido. A multa não está calculada.")
    if liq["a_conferir"]:
        out.append(f"Há mais {_brl(liq['a_conferir'])} de crédito das compras a conferir. Se confirmado, reduz o líquido.")
    return out


def gerar_pdf(analise_id: int) -> Path:
    from fpdf import FPDF

    a, e, creds = _carregar(analise_id)
    e = {k: (_texto_pdf(v) if isinstance(v, str) else v) for k, v in e.items()}
    a["avisos"] = [_texto_pdf(x) for x in a["avisos"]]
    base = carregar()
    r = a["resumo"]
    fonts = Path(__file__).parent / "fonts"

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(True, 18)
    pdf.add_font("Figtree", "", str(fonts / "Figtree-Regular.ttf"))
    pdf.add_font("Figtree", "B", str(fonts / "Figtree-Bold.ttf"))
    pdf.add_page()
    navy, gold = (11, 31, 58), (201, 162, 75)

    pdf.set_fill_color(*navy)
    pdf.rect(0, 0, 210, 34, "F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Figtree", "B", 17)
    pdf.set_xy(14, 10)
    pdf.cell(0, 8, "Relatório de recuperação de créditos tributários")
    pdf.set_font("Figtree", "", 10)
    pdf.set_xy(14, 20)
    pdf.cell(0, 6, f"{e['nome']}  |  CNPJ {_cnpj(e['cnpj'])}  |  {e['uf'] or ''}")
    pdf.set_text_color(30, 30, 30)
    pdf.set_y(42)

    pdf.set_font("Figtree", "", 9)
    pdf.multi_cell(0, 5, f"Períodos analisados: {a['periodo_ini'] or '-'} a {a['periodo_fim'] or '-'}. "
                         f"Análise em {a['criado_em'][:10]}. Base de regras {a['versao_regras']}. "
                         f"Selic até {a['selic_ate'] or 'não carregada'}.", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    liq = r["liquido"]
    cards = [("Líquido a recuperar", liq["liquido"]), ("Encontrado (bruto)", liq["bruto"]),
             ("Desconto", 0 - liq["desconto"]), ("Não comprovado", r.get("a_verificar", 0))]
    x0, y0, w = 14, pdf.get_y(), 44.5
    for i, (k, v) in enumerate(cards):
        x = x0 + i * (w + 2)
        pdf.set_fill_color(244, 246, 250)
        pdf.rect(x, y0, w, 20, "F")
        pdf.set_fill_color(*gold) if i == 0 else pdf.set_fill_color(*navy)
        pdf.rect(x, y0, 1.2, 20, "F")
        pdf.set_xy(x + 4, y0 + 3)
        pdf.set_font("Figtree", "", 8)
        pdf.cell(w - 6, 4, k)
        pdf.set_xy(x + 4, y0 + 9)
        pdf.set_font("Figtree", "B", 11.5)
        pdf.cell(w - 6, 7, _brl(v))
    pdf.set_y(y0 + 26)

    pdf.set_font("Figtree", "B", 12)
    pdf.set_text_color(*navy)
    pdf.cell(0, 8, "Valores por tributo", new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(30, 30, 30)
    pdf.set_font("Figtree", "B", 9)
    for h in ("Tributo", "Encontrado (bruto)", "Desconto", "Líquido"):
        pdf.cell(45, 6, h)
    pdf.ln()
    pdf.set_font("Figtree", "", 10)
    for t, v in [*liq["por_tributo"].items(), ("Total", liq)]:
        if t == "Total":
            pdf.set_font("Figtree", "B", 10)
        for texto in (t, _brl(v["bruto"]), _brl(0 - v["desconto"]), _brl(v["liquido"])):
            pdf.cell(45, 6, texto)
        pdf.ln()
    pdf.set_font("Figtree", "", 8.5)
    pdf.ln(1)
    for texto in _explicacao_liquido(liq):
        pdf.multi_cell(0, 4.6, texto, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    pdf.set_font("Figtree", "B", 12)
    pdf.set_text_color(*navy)
    pdf.cell(0, 8, "Oportunidades e riscos por tese", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Figtree", "B", 8.5)
    pdf.set_fill_color(*navy)
    pdf.set_text_color(255, 255, 255)
    cols = [("Tese", 96), ("Via", 28), ("Itens", 12), ("Valor", 30), ("Situação", 24)]
    via_curta = {"ADMINISTRATIVO_FEDERAL": "Receita Federal", "ADMINISTRATIVO_ESTADUAL": "Sefaz da UF",
                 "JUDICIAL": "Judicial"}
    for h, wd in cols:
        pdf.cell(wd, 7, h, fill=True)
    pdf.ln()
    pdf.set_text_color(30, 30, 30)
    pdf.set_font("Figtree", "", 8.5)
    for t in r.get("teses", []):
        if t["risco"]:
            valor, sit = t["risco"], "Descontado" if t["tese"] in TESES_DESCONTO else "Risco"
        elif t["baixa"] and not (t["corrigido"] or t["saldo_credor"]):
            valor, sit = t["baixa"], "Não comprovado"
        else:
            valor, sit = t["corrigido"] + t["saldo_credor"], "Identificado"
        nome = t["nome"] if pdf.get_string_width(t["nome"]) < 94 else t["nome"][:62] + "..."
        pdf.cell(96, 6, nome)
        pdf.cell(28, 6, via_curta.get(t["via"], ""))
        pdf.cell(12, 6, str(t["qtd"]))
        pdf.cell(30, 6, _brl(valor))
        pdf.cell(24, 6, sit, new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    if a["avisos"]:
        pdf.set_font("Figtree", "B", 11)
        pdf.set_text_color(180, 35, 24)
        pdf.cell(0, 7, "Avisos", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Figtree", "", 8.5)
        pdf.set_text_color(30, 30, 30)
        for av in a["avisos"]:
            pdf.multi_cell(0, 4.6, f"- {av}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

    pdf.add_page()
    pdf.set_font("Figtree", "B", 13)
    pdf.set_text_color(*navy)
    pdf.cell(0, 8, "Como recuperar", new_x="LMARGIN", new_y="NEXT")
    for t in r.get("teses", []):
        info = base.teses.get(t["tese"], {})
        pdf.set_font("Figtree", "B", 10)
        pdf.set_text_color(*navy)
        pdf.multi_cell(0, 6, info.get("nome", t["tese"]), new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(30, 30, 30)
        pdf.set_font("Figtree", "", 8.5)
        pdf.multi_cell(0, 4.5, "Fundamento: " + info.get("fundamento", ""), new_x="LMARGIN", new_y="NEXT")
        for i, p in enumerate(info.get("roteiro", []), 1):
            pdf.multi_cell(0, 4.5, f"{i}. {p}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(2)

    pdf.set_font("Figtree", "", 7.5)
    pdf.set_text_color(110, 110, 110)
    pdf.multi_cell(0, 4, "Valores apurados a partir dos arquivos fiscais importados e das listas legais vigentes. "
                         "Os totais incluem só valores comprovados automaticamente. "
                         f"Gerado em {datetime.now():%d/%m/%Y %H:%M}.", new_x="LMARGIN", new_y="NEXT")
    out = _nome_arquivo(e, analise_id, "pdf")
    pdf.output(str(out))
    return out
