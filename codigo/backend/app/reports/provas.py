"""Pacote de provas do PER/DCOMP (ZIP): memorial, memória de cálculo, EFD transmitidas, XMLs e o passo a passo.

A prova do pagamento indevido é do contribuinte, com a escrituração e os documentos que a sustentam. O pacote junta o
que o programa tem e diz com todas as letras o que falta juntar (DARF, recibos, DCTF, Razão).
"""
from __future__ import annotations

import json
import re
import zipfile
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .. import config, db
from ..engine import perdcomp as pc
from ..engine.comum import ZERO, D, r2
from ..importador import sha256_file
from ..rules.loader import carregar
from .efd_retificada import FUNDAMENTOS, linhas_refeita
from .relatorios import NAVY, _brl, _cnpj, _data_br, _livre, _nota, _texto_pdf

LINHAS_POR_ABA = 1_000_000      # o Excel aceita 1.048.576
MAX_XMLS = 50_000
PLANILHAS = {".xlsx", ".xlsm", ".xls", ".csv"}
_CHAVE = re.compile(rb"Id\s*=\s*[\"']NFe(\d{6}[0-9A-Z]{12}\d{26})[\"']")
_CHAVE_NOME = re.compile(r"(?<!\d)(\d{6}[0-9A-Z]{12}\d{26})(?!\d)")

P_EFD = "3 - EFD-Contribuicoes transmitidas"
P_DOCS = "4 - Notas (XML e planilhas da SEF)"
P_FALTA = "5 - Colocar aqui DARF, DCTF, recibos e Razao"

DOCUMENTOS = [
    ("Comprovante de arrecadação de cada DARF", "Portal e-CAC, Pagamentos e Parcelamentos, Consulta Comprovante de Pagamento.",
     "Prova que o valor foi pago e a data, de onde contam os 5 anos."),
    ("EFD-Contribuições original e retificadora, com os recibos", "ReceitaNet BX (original) e PVA da EFD-Contribuições (retificadora).",
     "Mostra o antes e o depois: o CST errado e o corrigido."),
    ("DCTF (até 12/2024) ou DCTFWeb/MIT (desde 01/2025), original e retificadora, com os recibos", "Portal e-CAC.",
     "Libera o valor do DARF. Sem ela, o pagamento aparece todo usado e o pedido tende a ser negado."),
    ("Livro Razão das contas de PIS/COFINS a recolher, a recuperar e da despesa, e o Diário", "Domínio (Contabilidade).",
     "O CARF decide o erro pela escrituração contábil e fiscal, não só pela declaração."),
    ("XMLs das notas de venda e de compra", "Pasta 4 deste pacote; o que faltar, com o cliente ou na SEF/SC.",
     "Mostra o produto e o NCM de cada venda e o crédito de cada compra."),
    ("Ficha dos produtos de maior valor (foto do rótulo ou ficha técnica)", "Cliente ou fornecedor.",
     "Prova que o NCM está certo quando a lei depende do produto."),
    ("Procuração eletrônica do cliente e certificado digital", "Portal e-CAC.", "Para transmitir e responder pelo cliente."),
]

PASSOS = [
    ("Baixe este pacote ANTES de importar a EFD retificadora no programa.",
     "A retificadora substitui a original na análise, e a prova do erro deixa de aparecer."),
    ("Confira o DARF de cada mês.", "No e-CAC, o comprovante tem de ter a mesma data e o mesmo valor da lista dos pedidos."),
    ("Retifique a EFD-Contribuições.", "Corrija os itens das abas \"Itens pagos a mais\" e \"Crédito a retirar\" da memória "
     "de cálculo. As duas correções vão juntas, no mesmo mês."),
    ("Retifique a declaração do débito.", "DCTF para os meses até 12/2024; DCTFWeb, pelo MIT, de 01/2025 em diante. "
     "O débito novo é o da coluna \"Valor certo do mês\"."),
    ("Confira se o DARF ficou com saldo.", "No e-CAC, a consulta do comprovante de pagamento mostra o saldo disponível. "
     "Espere o saldo aparecer antes de pedir."),
    ("Faça um PER/DCOMP Web para cada DARF.", "e-CAC, Restituição e Compensação, Acessar PER/DCOMP Web, crédito "
     "\"Pagamento Indevido ou a Maior\". Informe o valor original, sem Selic. PIS e COFINS vão separados."),
    ("Escolha: dinheiro ou compensação.", "Pedido de Restituição paga na conta da empresa. Declaração de Compensação "
     "abate outro imposto federal na hora, mas fica sujeita à conferência da Receita por 5 anos."),
    ("Acompanhe no e-CAC.", "Caixa Postal, Consulta Processamento, Análise Preliminar (Autorregularização) e Intimação. "
     "Depois de uma intimação o pedido não pode mais ser retificado."),
    ("Se vier despacho negando, há 30 dias para a manifestação de inconformidade.", "Junte o memorial, a memória de cálculo e os "
     "documentos deste pacote."),
    ("Guarde tudo.", "Pelo menos até a Receita decidir e, na compensação, 5 anos depois do envio."),
]


def _txt(v):
    return ILLEGAL_CHARACTERS_RE.sub("", v) if isinstance(v, str) else v


def _mes(p: str) -> str:
    return f"{p[5:7]}/{p[:4]}"


# ------------------------------------------------------------------------------------------ Excel
class _Planilha:
    """Pasta de trabalho gravada em fluxo: um supermercado passa fácil de um milhão de itens."""

    def __init__(self):
        self.wb = Workbook(write_only=True)
        self.fonte = Font(bold=True, color="FFFFFF")
        self.fundo = PatternFill("solid", fgColor=NAVY)

    def _nova(self, nome, colunas):
        ws = self.wb.create_sheet(nome)
        for i, (_, largura, _tipo) in enumerate(colunas, 1):
            ws.column_dimensions[get_column_letter(i)].width = largura
        ws.freeze_panes = "A2"
        cab = []
        for titulo, _, _tipo in colunas:
            c = WriteOnlyCell(ws, value=titulo)
            c.font, c.fill, c.alignment = self.fonte, self.fundo, Alignment(wrap_text=True, vertical="center")
            cab.append(c)
        ws.append(cab)
        return ws

    def aba(self, nome, colunas, linhas, vazio="Nada a mostrar.") -> int:
        """colunas: (título, largura, tipo), tipo "R$" ou "". Passou do limite do Excel, continua em outra aba."""
        ws, n, parte = self._nova(nome, colunas), 0, 1
        for linha in linhas:
            if n and n % LINHAS_POR_ABA == 0:
                parte += 1
                ws = self._nova(f"{nome[:27]} {parte}", colunas)
            saida = []
            for v, (_, _, tipo) in zip(linha, colunas):
                if tipo == "R$" and v is not None:
                    v = WriteOnlyCell(ws, value=float(v))
                    v.number_format = "#,##0.00"
                saida.append(_txt(v))
            ws.append(saida)
            n += 1
        if not n:
            ws.append([vazio])
        return n


def _dos_pedidos(filtro: str, f: dict) -> str:
    """Só os itens dos meses e tributos que viram pedido: os outros não fazem parte do valor nem da prova."""
    pares = ", ".join(f"('{x['periodo']}','{x['tributo']}')" for x in f["fichas"])
    return f"{filtro} AND (periodo, tributo) IN (VALUES {pares})"


def _itens(aid: int, filtro: str):
    """Itens do banco em lotes, sem segurar a trava enquanto o Excel é gravado."""
    ultimo = 0
    while True:
        with db.tx() as con:
            lote = db.rows(con, f"SELECT * FROM creditos_identificados WHERE analise_id=? AND id>? AND {filtro} "
                                "ORDER BY id LIMIT 20000", (aid, ultimo))
        if not lote:
            return
        yield from lote
        ultimo = lote[-1]["id"]


def _motivos(aid: int, filtro: str) -> list[dict]:
    with db.tx() as con:
        return db.rows(con, f"""
            SELECT tese, regra_codigo, ncm, cst_escriturado de, cst_correto para, min(descricao) exemplo,
                   count(DISTINCT coalesce(cod_item, descricao)) produtos, count(*) itens,
                   sum(CASE WHEN tributo='PIS' THEN valor_recuperar ELSE 0 END) pis,
                   sum(CASE WHEN tributo='COFINS' THEN valor_recuperar ELSE 0 END) cofins,
                   min(fundamento) fundamento, min(observacao) observacao
            FROM creditos_identificados WHERE analise_id=? AND {filtro}
            GROUP BY tese, regra_codigo, ncm, cst_escriturado, cst_correto ORDER BY sum(valor_recuperar) DESC""", (aid,))


SITUACAO = {"PRONTO": "Pronto para pedir", "ENVIADO": "Pedido enviado", "FALTA": "Falta"}


def _excel(destino: Path, aid: int, f: dict, base, arquivos: list[dict], refeita: dict | None = None) -> None:
    pago_a_mais, credito_errado = _dos_pedidos(pc.FILTRO_PAGO_A_MAIS, f), _dos_pedidos(pc.FILTRO_CREDITO_ERRADO, f)
    p = _Planilha()
    nome = lambda t: base.teses.get(t, {}).get("nome", t)  # noqa: E731
    p.aba("Pedidos (1 por DARF)", [
        ("Competência", 12, ""), ("Tributo", 9, ""), ("Código da receita", 10, ""), ("Data do pagamento", 13, ""),
        ("Nº do DARF", 20, ""), ("Principal pago (DARF)", 14, "R$"), ("Devido na EFD original (M200/M600)", 16, "R$"),
        ("Pago a mais", 14, "R$"), ("(-) Crédito errado nas compras", 14, "R$"),
        ("Fica como saldo credor", 13, "R$"), ("Valor certo do mês (débito novo na declaração)", 17, "R$"),
        ("Principal a pedir (original)", 14, "R$"), ("Multa e juros proporcionais", 13, "R$"),
        ("VALOR DO PEDIDO (sem Selic)", 16, "R$"), ("Pedir até", 12, ""), ("Declaração a retificar", 20, ""),
        ("Situação", 18, ""), ("O que falta", 70, ""), ("Nº do PER/DCOMP", 28, "")],
        ([_mes(x["periodo"]), x["tributo"], x["codigo_receita"] or "ver DARF",
          _data_br(x["pago_em"]) + (" (estimada)" if x["pago_em_estimado"] else ""), x["darf"]["num_darf"],
          x["darf"]["principal"], x["devido_efd"], x["bruto"], x["desconto"], x["saldo_credor"], x["valor_certo"],
          x["principal_indevido"], x["acrescimos"], x["valor_pedido"], _data_br(x["prazo_final"]), x["declaracao"],
          SITUACAO[x["situacao"]], "; ".join(x["falta"]), x["darf"]["num_perdcomp"]] for x in f["fichas"]),
        "Nenhum mês com valor a pedir.")
    if refeita:
        p.aba("Apuração refeita", [("Competência", 12, ""), ("Situação", 18, ""), ("Tributo", 9, ""), ("Pago", 14, "R$"),
                                   ("Débito certo", 14, "R$"), ("Crédito certo", 14, "R$"), ("Devido", 14, "R$"),
                                   ("Diferença", 14, "R$"), ("O que conferir", 70, "")], linhas_refeita(refeita))
        p.aba("Diferenças por mês", [("Competência", 12, ""), ("O que estava diferente do certo", 70, ""), ("Efeito no imposto", 16, "R$")],
              ([_mes(m["periodo"]), x["motivo"], x["valor"]] for m in refeita["meses"] for x in m["motivos"]))
    col_motivo = [("Motivo", 40, ""), ("NCM", 11, ""), ("CST usado", 8, ""), ("CST certo", 8, ""), ("Exemplo de produto", 36, ""),
                  ("Produtos", 9, ""), ("Itens", 9, ""), ("PIS", 13, "R$"), ("COFINS", 13, "R$"), ("Base legal", 80, ""),
                  ("Como foi conferido", 70, "")]
    p.aba("Por que é indevido", col_motivo, (
        [nome(m["tese"]), m["ncm"], m["de"], m["para"], m["exemplo"], m["produtos"], m["itens"], m["pis"], m["cofins"],
         m["fundamento"], m["observacao"]] for m in _motivos(aid, pago_a_mais)))
    col_item = [("Competência", 12, ""), ("Data", 11, ""), ("Chave da nota", 47, ""), ("Nota (item)", 16, ""), ("Cód. item", 12, ""),
                ("Produto", 36, ""), ("NCM", 11, ""), ("CFOP", 7, ""), ("Tributo", 9, ""), ("CST na EFD", 8, ""),
                ("CST certo", 8, ""), ("Base na EFD", 13, "R$"), ("Base certa", 13, "R$")]

    def linha(c, *fim):
        return [_mes(c["periodo"] or "       "), _data_br(c["data"]), c["chave"], _nota(c), c["cod_item"], c["descricao"],
                c["ncm"], c["cfop"], c["tributo"], c["cst_escriturado"], c["cst_correto"], c["base_original"],
                c["base_correta"], *fim, nome(c["tese"]), c["regra_codigo"]]
    fim = [("Motivo", 40, ""), ("Regra", 24, "")]
    p.aba("Itens pagos a mais", col_item + [("Valor pago", 12, "R$"), ("Pago a mais", 12, "R$")] + fim,
          (linha(c, c["valor_pago"], c["valor_recuperar"]) for c in _itens(aid, pago_a_mais)))
    p.aba("Crédito a retirar", col_item + [("Crédito a retirar", 13, "R$")] + fim,
          (linha(c, c["valor_recuperar"]) for c in _itens(aid, credito_errado)),
          "Nenhum crédito tomado errado comprovado nas compras.")
    p.aba("Documentos a juntar", [("Documento", 60, ""), ("Onde pegar", 60, ""), ("Para que serve", 70, "")], DOCUMENTOS)
    p.aba("Arquivos do pacote", [("Arquivo", 80, ""), ("O que é", 40, ""), ("Assinatura digital", 20, ""),
                                 ("Código de integridade (SHA-256)", 68, "")],
          ([a["nome"], a["tipo"], a["assinado"], a["sha"]] for a in arquivos))
    p.wb.save(destino)


# ------------------------------------------------------------------------------------------ PDF
class _Pdf:
    def __init__(self, titulo: str, sub: str):
        from fpdf import FPDF
        fontes = Path(__file__).parent / "fonts"
        self.pdf = pdf = FPDF(format="A4")
        pdf.set_margins(14, 14)
        pdf.set_auto_page_break(True, 16)
        pdf.add_font("Figtree", "", str(fontes / "Figtree-Regular.ttf"))
        pdf.add_font("Figtree", "B", str(fontes / "Figtree-Bold.ttf"))
        pdf.add_page()
        pdf.set_fill_color(11, 31, 58)
        pdf.rect(0, 0, 210, 32, "F")
        pdf.set_text_color(255, 255, 255)
        pdf.set_font("Figtree", "B", 16)
        pdf.set_xy(14, 9)
        pdf.cell(0, 8, titulo)
        pdf.set_font("Figtree", "", 9.5)
        pdf.set_xy(14, 19)
        pdf.cell(0, 6, _texto_pdf(sub))
        pdf.set_y(39)

    def titulo(self, t):
        if self.pdf.get_y() > 255:
            self.pdf.add_page()
        self.pdf.ln(2)
        self.pdf.set_font("Figtree", "B", 12)
        self.pdf.set_text_color(11, 31, 58)
        self.pdf.multi_cell(0, 7, _texto_pdf(t), new_x="LMARGIN", new_y="NEXT")

    def texto(self, t, negrito=False, tam=9.5):
        self.pdf.set_font("Figtree", "B" if negrito else "", tam)
        self.pdf.set_text_color(30, 30, 30)
        self.pdf.multi_cell(0, tam * 0.52, _texto_pdf(t), new_x="LMARGIN", new_y="NEXT")
        self.pdf.ln(1)

    def tabela(self, cab, linhas, larguras, direita=()):
        from fpdf.fonts import FontFace
        self.pdf.set_font("Figtree", "", 8)
        self.pdf.set_text_color(30, 30, 30)
        self.pdf.set_fill_color(255, 255, 255)     # sem isto as células herdam o azul do cabeçalho
        self.pdf.set_draw_color(208, 213, 221)
        with self.pdf.table(col_widths=larguras, line_height=4.6, padding=1,
                            text_align=["RIGHT" if i in direita else "LEFT" for i in range(len(cab))],
                            headings_style=FontFace(emphasis="BOLD", color=(255, 255, 255), fill_color=(11, 31, 58))) as t:
            for ln in [cab, *linhas]:
                r = t.row()
                for v in ln:
                    r.cell(_texto_pdf(v))
        self.pdf.ln(2)


def _leia_primeiro(destino: Path, e: dict, f: dict, faltando: list[str]) -> None:
    d = _Pdf("Leia primeiro: como pedir e como provar", f"{e['nome']}  |  CNPJ {_cnpj(e['cnpj'])}  |  uso do escritório")
    d.texto(f"{len(f['fichas'])} pedidos, um para cada DARF, somando {_brl(f['total_pedido'])} em valor original. A Selic é "
            "calculada pela Receita e não entra no valor digitado.", True, 10.5)
    if faltando or f["a_pagar"] or f["vendas_fora"] or f["pago_diferente"] or f["em_aberto"] or any(x["falta"] for x in f["fichas"]):
        d.titulo("Antes de pedir, falta")
        contagem = defaultdict(list)
        for x in f["fichas"]:
            for y in x["falta"]:
                contagem[y].append(f"{_mes(x['periodo'])} {x['tributo']}")
        for k, meses in contagem.items():
            d.texto(f"- {k}: {'todos os pedidos' if len(meses) == len(f['fichas']) else ', '.join(meses)}")
        for x in faltando:
            d.texto(f"- {x}")
        for x in f["a_pagar"]:
            d.texto(f"- {_mes(x['periodo'])} {x['tributo']}: o crédito errado nas compras passa do que há a recuperar. "
                    f"Ao retificar esse mês aparecem {_brl(x['valor'])} a pagar, mais multa e juros.")
    if f["em_aberto"]:
        d.titulo("Atenção: pode haver imposto em aberto")
        d.texto("Nestes meses o DARF informado é menor que o devido na EFD-Contribuições, ou não há DARF. Confira a DCTF ou a "
                "DCTFWeb e a Situação Fiscal no e-CAC: pode ter sido pago de outra forma, parcelado ou compensado. Se houver "
                "dívida, a Receita pode usar a restituição para abater antes de pagar.")
        d.tabela(["Mês", "Tributo", "Devido na EFD", "Pago no DARF", "A conferir"],
                 [[_mes(x["periodo"]), x["tributo"], _brl(x["efd"]), _brl(x["pago"]), _brl(-x["diferenca"])]
                  for x in f["em_aberto"]], (30, 30, 41, 41, 40), direita=(2, 3, 4))
    if f["pago_diferente"]:
        d.titulo("Atenção: o pago é maior que o devido na EFD")
        d.texto("O programa não conseguiu refazer estes meses. Confira se a EFD tem todas as vendas: se faltar, o que sobra do "
                "DARF não é todo pago a mais.")
        d.tabela(["Mês", "Tributo", "Pago no DARF", "Devido na EFD", "Diferença"],
                 [[_mes(x["periodo"]), x["tributo"], _brl(x["pago"]), _brl(x["efd"]), _brl(x["diferenca"])]
                  for x in f["pago_diferente"]], (30, 30, 41, 41, 40), direita=(2, 3, 4))
    if f["vendas_fora"]:
        d.titulo("Atenção: vendas que não estão na EFD")
        d.texto("O programa não conseguiu incluir estas vendas na conta. O imposto delas diminui o valor a pedir: inclua na EFD "
                "retificadora e analise de novo antes de enviar o pedido.")
        d.tabela(["Mês", "Notas", "Valor das vendas", "PIS/COFINS nas notas"],
                 [[_mes(x["periodo"]), str(x["notas"]), _brl(x["valor"]), _brl(x["imposto"])] for x in f["vendas_fora"]],
                 (40, 32, 55, 55), direita=(1, 2, 3))
        d.texto("O PIS/COFINS acima é o destacado nas notas, sem descontar o crédito das compras desses meses.")
    d.titulo("Passo a passo")
    for i, (a, b) in enumerate(PASSOS, 1):
        d.texto(f"{i}. {a}", True)
        d.texto(b)
    d.titulo("Documentos que provam o crédito")
    d.tabela(["Documento", "Onde pegar", "Para que serve"], DOCUMENTOS, (64, 56, 62))
    d.titulo("Cuidados")
    for t in ("A retificação da EFD, da DCTF e da DCTFWeb precisa vir antes de qualquer intimação sobre aquele mês. Depois "
              "dela, pode não valer.",
              "Valor negado não pode ser compensado de novo. Se a compensação for negada, o imposto compensado volta a ser "
              "cobrado, com multa e juros.",
              "Pagamento a mais não entra no pedido de uso de créditos para abater a CBS (PUC, IN RFB 2.355/2026). O caminho "
              "é este: restituição ou compensação.",
              "Se a empresa tiver ação judicial sobre o mesmo assunto, siga a decisão do processo, não este roteiro."):
        d.texto(f"- {t}")
    d.pdf.output(str(destino))


def _memorial(destino: Path, a: dict, e: dict, f: dict, aid: int, base, n_xml: int, refeita: dict | None = None) -> None:
    fs = f["fichas"]
    d = _Pdf("Memorial do crédito: PIS/COFINS pagos a maior", f"{e['nome']}  |  CNPJ {_cnpj(e['cnpj'])}")
    meses = sorted({x["periodo"] for x in fs})
    d.titulo("1. O que se pede")
    d.texto(f"Restituição ou compensação de {_brl(f['total_pedido'])}, em valor original, de PIS e COFINS pagos a maior "
            f"{'na competência de ' + _mes(meses[0]) if len(meses) == 1 else f'nas competências de {_mes(meses[0])} a {_mes(meses[-1])}'}, com atualização pela Selic na forma da lei. "
            "Base: CTN, arts. 165 e 168; Lei 9.430/1996, art. 74; IN RFB 2.055/2021.")
    d.titulo("2. O erro")
    pagos = _motivos(aid, _dos_pedidos(pc.FILTRO_PAGO_A_MAIS, f))
    errados = _motivos(aid, _dos_pedidos(pc.FILTRO_CREDITO_ERRADO, f))

    def por_tese(ms):
        g = {}
        for m in ms:
            x = g.setdefault(m["tese"], dict(valor=ZERO, ncms=set(), itens=0))
            x["valor"] += D(m["pis"]) + D(m["cofins"])
            x["ncms"].add(m["ncm"])
            x["itens"] += m["itens"]
        return g
    for tese, x in por_tese(pagos).items():
        info = base.teses.get(tese, {})
        d.texto(f"{info.get('nome', tese)}: {_brl(r2(x['valor']))}", True)
        d.texto(f"Lançamentos: {x['itens']}. NCMs: {len(x['ncms'])}. Fundamento: {info.get('fundamento', '')}")
    if errados:
        d.titulo("3. O que foi descontado")
        d.texto("No mesmo cálculo foram retirados os créditos que a empresa tomou nas compras sem ter direito, para o pedido "
                "conter só o que é devido.")
        for tese, x in por_tese(errados).items():
            info = base.teses.get(tese, {})
            d.texto(f"{info.get('nome', tese)}: {_brl(r2(x['valor']))}", True)
            d.texto(f"Fundamento: {info.get('fundamento', '')}")
    d.titulo("4. Como o valor foi calculado" if errados else "3. Como o valor foi calculado")
    if refeita:
        usados = {(x["periodo"], x["tributo"]) for x in fs}
        d.texto("A apuração de cada mês foi refeita com todas as notas do SPED Fiscal, da EFD-Contribuições e da SEFAZ e com a "
                "receita financeira e as outras receitas da contabilidade (ECD). O valor pedido é o que foi pago menos o que era "
                "devido, por mês e tributo. Os itens da memória de cálculo mostram os erros; o valor é o desta tabela.")
        d.tabela(["Mês", "Tributo", "Pago", "Débito certo", "Crédito certo", "Devido", "A maior"],
                 [[ln[0], ln[2], *(_brl(D(v)) for v in ln[3:8])] for ln in linhas_refeita(refeita)
                  if (f"{ln[0][3:]}-{ln[0][:2]}", ln[2]) in usados], (18, 20, 28, 28, 28, 28, 28), direita=(2, 3, 4, 5, 6))
        for regra, lei in FUNDAMENTOS:
            d.texto(f"- {regra}: {lei}.")
    else:
        d.texto("Cada item foi lido da EFD-Contribuições do mês e, onde ela só traz o resumo, dos XMLs ou das planilhas da SEF. O NCM e "
            "a descrição do produto foram conferidos com a lei vigente na data da nota. Do valor pago a mais foi descontado "
            "o crédito tomado errado nas compras, dentro do mesmo mês e tributo, e o resultado ficou limitado ao valor "
            "devido apurado no mês (registros M200 e M600). O cálculo item a item está em \"2 - Memoria de calculo.xlsx\".")
    bruto = r2(sum((D(x["bruto"]) for x in fs), ZERO))
    desconto = r2(sum((D(x["desconto"]) for x in fs), ZERO))
    outros = r2(D(f["total_pedido"]) - (bruto - desconto))
    if not refeita:
        d.texto(f"A conta: {_brl(bruto)} pagos a mais, menos {_brl(desconto)} de crédito errado nas compras"
                + (f", {'mais' if outros > 0 else 'menos'} {_brl(abs(outros))} de ajuste (parte que fica como saldo credor, valor "
                   "do DARF informado e multa e juros proporcionais)" if outros else "")
                + f", igual a {_brl(f['total_pedido'])}.", True)
    d.titulo("Valor por DARF")
    d.tabela(["Mês", "Tributo", "Código", "Pago em", "Devido na EFD", "Valor certo", "A maior"],
             [[_mes(x["periodo"]), x["tributo"], x["codigo_receita"] or "ver DARF",
               _data_br(x["pago_em"]) if not x["pago_em_estimado"] else "a informar",
               _brl(x["devido_efd"]) if x["devido_efd"] is not None else "sem EFD",
               _brl(x["valor_certo"]) if x["valor_certo"] is not None else "a conferir", _brl(x["valor_pedido"])] for x in fs]
             + [["Total", "", "", "", "", "", _brl(f["total_pedido"])]], (16, 20, 20, 26, 34, 34, 32), (4, 5, 6))
    if any(D(x["acrescimos"]) > 0 for x in fs):
        d.texto("O valor a maior inclui a multa e os juros pagos no DARF, na mesma proporção do principal indevido.")
    if pagos:
        d.titulo("Principais produtos")
        d.tabela(["NCM", "Exemplo", "CST usado", "CST certo", "PIS + COFINS"],
                 [[m["ncm"] or "", m["exemplo"] or "", m["de"] or "", m["para"] or "",
                   _brl(r2(D(m["pis"]) + D(m["cofins"])))] for m in pagos[:20]], (24, 84, 20, 20, 34), (4,))
    d.titulo("Documentos")
    d.texto(f"Acompanham este memorial: memória de cálculo, EFD-Contribuições (com código de integridade), "
            f"{'os XMLs de notas (' + str(n_xml) + ')' if n_xml else 'as chaves das notas'}, e os comprovantes de arrecadação, recibos, declarações e livros contábeis indicados na aba "
            "\"Documentos a juntar\".")
    d.texto(f"Base de regras {a['versao_regras']}. Gerado em {datetime.now():%d/%m/%Y %H:%M}.", tam=7.5)
    d.pdf.output(str(destino))


# ------------------------------------------------------------------------------------------ arquivos
def _chaves(aid: int, f: dict) -> set[str]:
    with db.tx() as con:
        return {r["chave"] for r in con.execute(
            f"SELECT DISTINCT chave FROM creditos_identificados WHERE analise_id=? AND chave IS NOT NULL AND chave<>'' "
            f"AND (({_dos_pedidos(pc.FILTRO_PAGO_A_MAIS, f)}) OR ({_dos_pedidos(pc.FILTRO_CREDITO_ERRADO, f)}))", (aid,))}


def _origens(eid: int, chaves: set[str] | None = None) -> tuple[list[Path], list[tuple[Path, bool]]]:
    """Onde estão os XMLs importados e as planilhas da SEF (com a marca de planilha que também tem outra empresa).
    Com as chaves do pedido, só as planilhas que têm alguma dessas notas."""
    xmls, planilhas = [], []
    with db.tx() as con:
        arqs = db.rows(con, "SELECT id, caminho, hash FROM arquivos_sped WHERE empresa_id=? AND tipo='XML_NFE'", (eid,))
        do_pedido = None if chaves is None else {r["arquivo_id"] for r in con.execute(
            "SELECT arquivo_id, chave FROM notas_fiscais WHERE empresa_id=? AND origem='XML'", (eid,)) if r["chave"] in chaves}
        for a in arqs:
            # o hash do lote leva a empresa no fim: outro sufixo com o mesmo começo é outra empresa no mesmo arquivo
            comeco = (a["hash"] or "").rsplit("-", 1)[0]
            outras = con.execute("SELECT count(*) n FROM arquivos_sped WHERE substr(hash, 1, ?) = ? AND empresa_id<>?",
                                 (len(comeco) + 1, comeco + "-", eid)).fetchone()["n"]
            for c in (a["caminho"] or "").split(";"):
                p = Path(c)
                if not c or not p.exists():
                    continue
                if p.suffix.lower() in PLANILHAS:
                    if do_pedido is not None and a["id"] not in do_pedido:
                        continue
                    planilhas.append((p, bool(outras)))
                elif p.suffix.lower() == ".xml" and config.DATA_DIR in p.parents:
                    xmls.append(p.parent)     # lote enviado pela tela: a lista gravada é cortada, a pasta tem todos
                else:
                    xmls.append(p)
    return list(dict.fromkeys(xmls)), list(dict.fromkeys(planilhas))




def _procurar_xmls(origens: list[Path], chaves: set[str]):
    """(chave, conteúdo) dos XMLs das notas do pedido, em pastas, arquivos soltos e ZIP. Cada nota uma vez."""
    falta = set(chaves)
    for o in origens:
        for p in ([o] if o.is_file() else sorted(x for x in o.rglob("*") if x.is_file())):
            if not falta:
                return
            try:
                if p.suffix.lower() == ".xml":
                    dados = p.read_bytes()
                    k = _CHAVE.search(dados)
                    k = k.group(1).decode() if k else None
                    if k in falta:
                        falta.discard(k)
                        yield k, dados
                elif p.suffix.lower() == ".zip":
                    with zipfile.ZipFile(p) as z:
                        for n in z.namelist():
                            if not n.lower().endswith(".xml"):
                                continue
                            m = _CHAVE_NOME.search(Path(n).name)
                            if m and m.group(1) not in falta:
                                continue
                            dados = z.read(n)
                            k = _CHAVE.search(dados)
                            k = k.group(1).decode() if k else None
                            if k in falta:
                                falta.discard(k)
                                yield k, dados
            except (OSError, zipfile.BadZipFile, RuntimeError):
                continue


def _lista(destino: Path, f: dict) -> None:
    """Uma linha por DARF, com o que o PER/DCOMP Web pede."""
    p = _Planilha()
    linhas = [[i, _mes(x["periodo"]), x["tributo"], x["codigo_receita"] or "ver DARF",
               _data_br(x["pago_em"]) if not x["pago_em_estimado"] else "falta o DARF", x["darf"]["num_darf"] or "falta o DARF",
               x["darf"]["principal"], x["valor_pedido"], _data_br(x["prazo_final"]), x["valor_certo"], x["declaracao"]]
              for i, x in enumerate(f["fichas"], 1)]
    linhas.append(["Total", None, None, None, None, None, None, f["total_pedido"], None, None, None])
    p.aba("Pedidos", [("Nº", 7, ""), ("Período", 10, ""), ("Tributo", 10, ""), ("Código da receita", 11, ""), ("Data do pagamento", 14, ""),
                      ("Nº do DARF", 24, ""), ("Valor pago", 14, "R$"), ("Valor a pedir (sem Selic)", 16, "R$"), ("Pedir até", 12, ""),
                      ("Valor certo do mês, para a declaração", 18, "R$"), ("Declaração a retificar antes", 20, "")], linhas)
    p.wb.save(destino)


def lista_pedidos(aid: int) -> dict:
    with db.tx() as con:
        f = pc.fichas(con, aid)
        nome = con.execute("SELECT nome FROM empresas WHERE id=?", (f["empresa_id"],)).fetchone()["nome"]
    if not f["fichas"]:
        raise ValueError("Esta análise não tem PIS/COFINS a pedir de volta.")
    nome = "".join(ch for ch in (nome or "empresa") if ch.isalnum() or ch in " -_")[:40].strip().replace(" ", "_")
    saida = _livre(config.DATA_DIR / "relatorios" / f"Lista_dos_pedidos_{nome}_analise{aid}.xlsx")
    _lista(saida, f)
    return {"nome": saida.name, "caminho": str(saida)}


def gerar_pacote(aid: int, progress=None, hoje: date | None = None) -> dict:
    import hashlib
    import shutil
    import tempfile

    avisar = progress or (lambda *_: None)
    base = carregar()
    with db.tx() as con:
        a = dict(con.execute("SELECT * FROM analises WHERE id=?", (aid,)).fetchone())
        e = dict(con.execute("SELECT * FROM empresas WHERE id=?", (a["empresa_id"],)).fetchone())
        f = pc.fichas(con, aid, hoje)
        efds = db.rows(con, "SELECT * FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_CONTRIB' ORDER BY periodo_ini",
                       (f["empresa_id"],))
    if not f["fichas"]:
        raise ValueError("Esta análise não tem PIS/COFINS a pedir de volta: não há pacote para montar.")
    meses = {x["periodo"] for x in f["fichas"]}
    nome = "".join(ch for ch in (e["nome"] or "empresa") if ch.isalnum() or ch in " -_")[:40].strip().replace(" ", "_")
    saida = _livre(config.DATA_DIR / "relatorios" / f"Provas_PERDCOMP_{nome}_analise{aid}.zip")
    arquivos, faltando = [], []
    tmp = Path(tempfile.mkdtemp(prefix="provas_"))
    try:
        parcial = tmp / "pacote.zip"
        with zipfile.ZipFile(parcial, "w", zipfile.ZIP_DEFLATED, compresslevel=5) as z:
            avisar("Juntando as EFD-Contribuições", 0.05)
            for q in efds:
                per = (q["periodo_ini"] or "")[:7]
                if per not in meses:
                    continue
                p = pc.arquivo_efd(q)
                if not p or sha256_file(p) != q["hash"]:
                    faltando.append(f"Juntar a EFD-Contribuições transmitida de {_mes(per)}: o arquivo importado não está mais "
                                    "no lugar (baixe pelo ReceitaNet BX)")
                    continue
                n = f"{P_EFD}/{per} - {Path(q['nome'] or p.name).name}"
                z.write(p, n)
                arquivos.append(dict(nome=n, tipo=f"EFD-Contribuições {q['finalidade'] or ''} {_mes(per)}",
                                     assinado="Sim" if q["assinado"] else "Não", sha=q["hash"]))
            avisar("Procurando os XMLs das notas", 0.15)
            chaves = _chaves(aid, f)
            xmls, planilhas = _origens(f["empresa_id"], chaves)
            achados = 0
            for k, dados in _procurar_xmls(xmls, chaves):
                n = f"{P_DOCS}/XML/{k}.xml"
                z.writestr(n, dados)
                arquivos.append(dict(nome=n, tipo="XML da nota", assinado="", sha=hashlib.sha256(dados).hexdigest()))
                achados += 1
                if achados >= MAX_XMLS:
                    break
            for i, (p, misturada) in enumerate(planilhas, 1):
                if misturada:
                    faltando.append(f"A planilha {p.name} tem notas de mais de uma empresa e ficou fora: junte uma só deste cliente")
                    continue
                n = f"{P_DOCS}/Planilhas/{i:02d} - {p.name}"
                z.write(p, n)
                arquivos.append(dict(nome=n, tipo="Planilha de notas da SEF", assinado="", sha=sha256_file(p)))
            if len(chaves) > achados:
                faltando.append(f"Notas do pedido sem o XML no pacote: {len(chaves) - achados} de {len(chaves)} "
                                "(as chaves estão na memória de cálculo). Tenha os XMLs à mão para o caso de intimação")
            avisar("Montando a memória de cálculo", 0.4)
            refeita = json.loads(a["resumo_json"] or "{}").get("apuracao")
            _excel(tmp / "m.xlsx", aid, f, base, arquivos, refeita)
            z.write(tmp / "m.xlsx", "2 - Memoria de calculo.xlsx")
            _lista(tmp / "p.xlsx", f)
            z.write(tmp / "p.xlsx", "0 - Lista dos pedidos.xlsx")
            avisar("Escrevendo o memorial", 0.9)
            _memorial(tmp / "m.pdf", a, e, f, aid, base, achados, refeita)
            z.write(tmp / "m.pdf", "1 - Memorial do credito.pdf")
            _leia_primeiro(tmp / "l.pdf", e, f, faltando)
            z.write(tmp / "l.pdf", "0 - LEIA PRIMEIRO (uso do escritorio).pdf")
            z.writestr(f"{P_FALTA}/O que colocar nesta pasta.txt", "\r\n".join(
                ["Junte aqui, um arquivo por mês:", ""] + [f"- {x}\r\n  Onde: {y}" for x, y, _ in DOCUMENTOS]).encode("utf-8-sig"))
        shutil.move(str(parcial), saida)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    return {"nome": saida.name, "caminho": str(saida), "xmls": achados, "notas": len(chaves), "faltando": faltando}
