"""Consulta em lote: tributação de IBS/CBS de todos os produtos de uma planilha ou de XMLs de NF-e/NFC-e.

Nos XMLs, cada item é recalculado como a Calculadora da Receita calcula (mesma regra da apuração assistida) e
comparado com o que saiu na nota: o valor com o cClassTrib que a nota usou e o valor com o cClassTrib correto.
"""
from __future__ import annotations

import csv
import io
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

from .. import config
from ..parsers.sped_common import only_cnpj
from ..parsers.nfe_xml import _strip_ns, iter_xml_sources
from ..rules.loader import carregar
from . import catalogo
from .comum import norm
from . import correcoes
from .consulta_ncm import alerta_ncm, aplicar_escolha, arred2, calcular, consultar, opcoes, so_digitos, tabela

SITUACAO = {"CERTO": "Certo", "CONFERIR": "Conferir descrição", "AMBIGUO": "Escolher entre opções",
            "NCM_INVALIDO": "NCM inválido"}


# ------------------------------------------------------------------------------------------- leitura
def _num(v) -> Decimal | None:
    if v is None or v == "":
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v))
    s = str(v).strip().replace("R$", "").replace(" ", "")
    if "," in s:
        s = s.replace(".", "").replace(",", ".")
    try:
        return Decimal(s)
    except Exception:  # noqa: BLE001
        return None


COLUNAS = {
    "ncm": ("NCM", "CLASSIFICACAO FISCAL", "COD NCM", "CODIGO NCM"),
    "codigo": ("CODIGO", "COD", "CPROD", "SKU", "REFERENCIA", "REF", "COD PRODUTO", "CODIGO DO PRODUTO", "ID", "PLU",
               "CODPROD", "COD_PRODUTO", "IDPRODUTO", "ID PRODUTO", "NUMERO", "NUMERO DO PRODUTO", "N PRODUTO",
               "NR PRODUTO", "NO PRODUTO", "COD ITEM", "CODIGO ITEM", "COD_ITEM", "CODIGO INTERNO", "COD INTERNO",
               "CODIGO REDUZIDO", "COD REDUZIDO", "CODIGO PRODUTO"),
    "descricao": ("DESCRICAO", "PRODUTO", "XPROD", "NOME", "DESCRICAO DO PRODUTO", "ITEM", "MERCADORIA"),
    "cclasstrib": ("CCLASSTRIB", "CLASSTRIB", "CLASSIFICACAO TRIBUTARIA", "CCLASS"),
    "valor": ("VALOR", "PRECO", "VPROD", "BASE", "VALOR TOTAL", "PRECO DE VENDA", "VALOR UNITARIO"),
}


def _cod(v) -> str:
    """Código do produto como o cliente usa: 101.0 vira 101; texto fica como está (com zeros à esquerda)."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return str(v).strip()


def _barras(v) -> str:
    """Código de barras (GTIN/EAN) como texto: 7891234567895.0 vira 7891234567895 e "SEM GTIN" fica vazio."""
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    s = str(v).strip()
    if norm(s).replace(" ", "") == "SEMGTIN":
        return ""
    return s


def _eh_col_barras(n: str) -> bool:
    """Cabeçalho de código de barras: "Código de barras", "Cód. Barras", "EAN", "EAN13", "GTIN", "cEAN"..."""
    if "BARRA" in n:
        return True
    return any(w.startswith(("EAN", "GTIN", "CEAN")) for w in n.replace("/", " ").replace("-", " ").split())


def _mapear(cab: list) -> dict:
    nomes = [norm(str(c or "")) for c in cab]
    m = {}
    for campo, alvos in COLUNAS.items():
        for i, n in enumerate(nomes):
            if i in m.values() or not n:
                continue
            if campo == "ncm" and "NCM" in n.split():
                m[campo] = i
                break
            if n in alvos or (campo != "codigo" and any(n.startswith(a) for a in alvos)):
                m[campo] = i
                break
            # "Cód. interno do produto", "Nº do produto", "Código (ERP)"... mas não código de barras, NCM, CEST etc.
            if campo == "codigo" and n.split()[0] in ("COD", "CODIGO", "CODPROD", "N", "NO", "NR", "NUMERO", "REF",
                                                      "REFERENCIA", "ID") \
                    and not any(x in n for x in ("BARRA", "EAN", "GTIN", "NCM", "CEST", "FISCAL", "CFOP", "CST", "ANP",
                                                 "FORNEC", "CLASS", "BENEF", "TRIB", "NBS", "SERV", "GRUPO", "MARCA",
                                                 "NOTA", "DOC", "CLIENTE")):
                m[campo] = i
                break
    if "codigo" not in m:   # sem código interno: o código de barras identifica o produto para o cliente
        for i, n in enumerate(nomes):
            if i not in m.values() and n and any(x in n for x in ("BARRA", "EAN", "GTIN")):
                m["codigo"] = i
                break
    for i, n in enumerate(nomes):   # pode ser a mesma coluna do código, quando ela é o código de barras
        if n and _eh_col_barras(n) and i not in [v for k, v in m.items() if k != "codigo"]:
            m["barras"] = i
            break
    return m


def _escolher_aba(abas: list[list[list]]) -> list[list]:
    """Usa a aba que tem a coluna NCM (ou descrição) nas primeiras linhas; senão, a primeira."""
    for linhas in abas:
        for r in linhas[:30]:
            if any(isinstance(c, str) and ("NCM" in c.upper() or "DESCRI" in c.upper()) for c in r):
                return linhas
    return abas[0] if abas else []


def _xml_planilha(texto: str) -> list[list]:
    """Planilha XML 2003 do Excel (muitos sistemas exportam assim com extensão .xls)."""
    import xml.etree.ElementTree as ET
    raiz = ET.fromstring(texto)
    ns = "{urn:schemas-microsoft-com:office:spreadsheet}"
    abas = []
    for ws in raiz.iter(f"{ns}Worksheet"):
        linhas = []
        for row in ws.iter(f"{ns}Row"):
            linha, col = [], 0
            for cell in row.findall(f"{ns}Cell"):
                idx = cell.get(f"{ns}Index")
                if idx:
                    linha += [None] * (int(idx) - 1 - col)
                    col = int(idx) - 1
                dado = cell.find(f"{ns}Data")
                linha.append(dado.text if dado is not None else None)
                col += 1
            linhas.append(linha)
        abas.append(linhas)
    return _escolher_aba(abas)


def _html_planilha(texto: str) -> list[list]:
    """Tabela HTML salva como .xls (exportação comum de sistemas)."""
    from html.parser import HTMLParser

    class P(HTMLParser):
        def __init__(self):
            super().__init__()
            self.abas, self.linha, self.cel = [], None, None

        def handle_starttag(self, tag, attrs):
            if tag == "table":
                self.abas.append([])
            elif tag == "tr" and self.abas:
                self.linha = []
            elif tag in ("td", "th") and self.linha is not None:
                self.cel = ""

        def handle_endtag(self, tag):
            if tag in ("td", "th") and self.cel is not None:
                self.linha.append(self.cel.strip() or None)
                self.cel = None
            elif tag == "tr" and self.linha is not None:
                self.abas[-1].append(self.linha)
                self.linha = None

        def handle_data(self, data):
            if self.cel is not None:
                self.cel += data

    p = P()
    p.feed(texto)
    return _escolher_aba([a for a in p.abas if a])


def abrir_xls(path: Path):
    """Abre .xls do Excel 97-2003. Alguns sistemas (ex.: relatórios do Domínio) gravam o índice das abas
    (BOUNDSHEET) apontando para o lugar errado; o Excel ignora, a leitura falha com "Expected BOF record".
    Nesse caso as abas são achadas pelo próprio conteúdo (registro BOF de planilha) e o índice é corrigido só
    na memória; o arquivo não é alterado."""
    import io
    import struct

    from .._vendor import xlrd
    from .._vendor.xlrd import compdoc
    nulo = io.StringIO()
    ruim = ValueError(f"{path.name}: o arquivo .xls está danificado ou não é do Excel. Abra no Excel, use Salvar como > "
                      "Pasta de Trabalho do Excel (.xlsx) e importe de novo.")
    try:
        return xlrd.open_workbook(str(path), logfile=nulo)
    except xlrd.XLRDError as e:
        if "BOF" not in str(e):
            raise ruim from None
    except Exception:
        raise ruim from None
    try:
        return _abrir_xls_consertando(path, xlrd, compdoc, nulo, struct)
    except ValueError:
        raise
    except Exception:
        raise ruim from None


def _abrir_xls_consertando(path, xlrd, compdoc, nulo, struct):
    cd = compdoc.CompDoc(path.read_bytes(), logfile=nulo)
    d = bytearray(cd.get_named_stream("Workbook") or cd.get_named_stream("Book") or b"")
    pos, bofs, abas = 0, [], []
    while pos + 4 <= len(d):
        rid, ln = struct.unpack_from("<HH", d, pos)
        if rid == 0x0809 and pos and pos + 6 <= len(d) and struct.unpack_from("<H", d, pos + 6)[0] in (0x10, 0x20, 0x40):
            bofs.append(pos)
        elif rid == 0x0085:
            abas.append(pos)
        pos += 4 + ln
    if not abas or len(bofs) < len(abas):
        raise ValueError(f"{path.name}: não foi possível ler as abas do arquivo .xls. Abra no Excel, use Salvar como > "
                         "Pasta de Trabalho do Excel (.xlsx) e importe de novo.")
    for p, b in zip(abas, bofs):
        struct.pack_into("<I", d, p + 4, b)
    return xlrd.open_workbook(file_contents=bytes(d), logfile=nulo)


def _linhas_planilha(path: Path) -> list[list]:
    inicio = path.read_bytes()[:8]
    if inicio.startswith(b"PK"):                                   # .xlsx / .xlsm (mesmo com outra extensão)
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        abas = [[list(r) for r in ws.iter_rows(values_only=True)] for ws in wb.worksheets]
        wb.close()
        return _escolher_aba(abas)
    if inicio.startswith(b"\xd0\xcf\x11\xe0"):                  # .xls antigo do Excel (97-2003)
        from .._vendor import xlrd
        wb = abrir_xls(path)
        abas = []
        for sh in wb.sheets():
            linhas = []
            for i in range(sh.nrows):
                linha = []
                for c in sh.row(i):
                    v = c.value
                    if c.ctype == xlrd.XL_CELL_NUMBER and float(v).is_integer():
                        v = int(v)                                  # NCM e código sem ".0"
                    linha.append(v if v != "" else None)
                linhas.append(linha)
            abas.append(linhas)
        return _escolher_aba(abas)
    if path.suffix.lower() in (".xls", ".xml", ".htm", ".html"):
        bruto_t = path.read_bytes()
        for enc in ("utf-8-sig", "latin-1"):
            try:
                txt = bruto_t.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if "urn:schemas-microsoft-com:office:spreadsheet" in txt[:3000]:
            return _xml_planilha(txt)
        if "<table" in txt.lower():
            return _html_planilha(txt)
    bruto = path.read_bytes()
    for enc in ("utf-8-sig", "latin-1"):
        try:
            texto = bruto.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    try:
        dialeto = csv.Sniffer().sniff(texto[:5000], delimiters=";,\t|") if texto.strip() else csv.excel
    except csv.Error:
        raise ValueError(f"{path.name}: não consegui ler o arquivo. Use planilha do Excel (.xlsx ou .xls) ou .csv com as colunas NCM e "
                         "Descrição, XMLs de NF-e ou o SPED (Fiscal ou Contribuições).") from None
    return [r for r in csv.reader(io.StringIO(texto), dialeto)]


TIPOS_ITEM = {"00": "Mercadoria para revenda", "01": "Matéria-prima", "02": "Embalagem", "03": "Produto em processo",
              "04": "Produto acabado", "05": "Subproduto", "06": "Produto intermediário", "07": "Uso e consumo",
              "08": "Ativo imobilizado", "09": "Serviço", "10": "Outros insumos", "99": "Outras"}


def ler_sped(path: Path) -> list[dict]:
    """Cadastro de produtos (registro 0200) do SPED Fiscal ou do SPED Contribuições: código, descrição e NCM do
    próprio cliente. Lê todos os itens do cadastro, de qualquer tipo (revenda, uso e consumo, ativo, serviço...).
    Também junta, por produto, as notas do bloco C (C100 + C170) em que ele aparece."""
    from ..parsers.sped_common import campo, iter_registros
    cnpj = nome = ""
    out = []
    participantes: dict = {}
    notas: dict = {}
    nota = None
    for f in iter_registros(path):
        reg = campo(f, 1)
        if reg == "0000" and not cnpj:
            # EFD ICMS/IPI: NOME no 6 e CNPJ no 7; EFD Contribuições: NOME no 8 e CNPJ no 9
            for i_nome, i_cnpj in ((6, 7), (8, 9)):
                if len(only_cnpj(campo(f, i_cnpj))) == 14:
                    nome, cnpj = campo(f, i_nome), only_cnpj(campo(f, i_cnpj))
                    break
        elif reg == "0150":
            participantes[campo(f, 2)] = campo(f, 3)
        elif reg == "0200":
            ncm = so_digitos(campo(f, 8))
            desc = campo(f, 3).strip()
            if not ncm and not desc:
                continue
            out.append({"origem": path.name, "codigo": campo(f, 2).strip(), "descricao": desc, "ncm": ncm,
                        "emitente": cnpj, "nome_emitente": nome, "cclasstrib_atual": "", "valor": 0.0,
                        "tipo_sped": campo(f, 7), "cod_barras": _barras(campo(f, 4))})
        elif reg == "C100":
            d = campo(f, 10)
            nota = {"numero": campo(f, 8).lstrip("0") or campo(f, 8), "serie": campo(f, 7), "modelo": campo(f, 5),
                    "data": f"{d[4:8]}-{d[2:4]}-{d[0:2]}" if len(d) == 8 else "",
                    "tipo": "Entrada" if campo(f, 2) == "0" else "Saída",
                    "participante": participantes.get(campo(f, 4), campo(f, 4)), "chave": campo(f, 9)}
        elif reg == "C170" and nota:
            lst = notas.setdefault(campo(f, 3).strip(), [])
            if not lst or lst[-1] is not nota:      # a mesma nota uma vez só, mesmo com o produto em vários itens
                lst.append(nota)
        elif reg == "C990":                          # depois do bloco C não há mais nada que interesse aqui
            break
    if not out:
        raise ValueError(f"{path.name}: o SPED não tem produtos no cadastro (registro 0200).")
    for it in out:
        it["notas_sped"] = notas.get(it["codigo"], [])
    return out


def _eh_planilha_xml(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return b"urn:schemas-microsoft-com:office:spreadsheet" in f.read(3000)
    except OSError:
        return False


def _eh_sped(path: Path) -> bool:
    if path.suffix.lower() != ".txt":
        return False
    try:
        with open(path, "rb") as f:
            return f.read(6) in (b"|0000|", b"\xef\xbb\xbf|00")
    except OSError:
        return False


def ler_planilha(path: Path) -> list[dict]:
    if _eh_sped(path):
        return ler_sped(path)
    linhas = _linhas_planilha(path)
    mapa, ini = {}, 0
    for i, r in enumerate(linhas[:15]):
        m = _mapear(r)
        if "ncm" in m or ("descricao" in m and len(set(m) - {"barras"}) >= 2):   # sem NCM: o catálogo pode preencher
            mapa, ini = m, i + 1
            break
    if not mapa:  # sem cabeçalho: a coluna com mais códigos de 8 dígitos é o NCM
        cont = Counter()
        for r in linhas[:200]:
            for j, v in enumerate(r):
                if len(so_digitos(v)) == 8 and str(v).replace(".", "").strip().isdigit():
                    cont[j] += 1
        if not cont:
            raise ValueError(f"{path.name}: não achei a coluna de NCM nem a de descrição. Ponha os cabeçalhos "
                             "\"NCM\" e \"Descrição\" na planilha.")
        mapa = {"ncm": cont.most_common(1)[0][0]}
        textos = Counter(j for r in linhas[:200] for j, v in enumerate(r)
                         if isinstance(v, str) and len(v) > 8 and not so_digitos(v) == v.strip())
        if textos:
            mapa["descricao"] = textos.most_common(1)[0][0]
    out = []
    for r in linhas[ini:]:
        g = lambda k: (r[mapa[k]] if k in mapa and mapa[k] < len(r) else None)  # noqa: E731
        ncm = so_digitos(g("ncm"))
        if not ncm and not g("descricao"):
            continue
        if len(ncm) == 7:  # Excel tira o zero à esquerda (ex.: 2013000 = 0201.30.00)
            ncm = "0" + ncm
        out.append({"origem": path.name, "codigo": _cod(g("codigo")), "cod_barras": _barras(g("barras")),
                    "descricao": str(g("descricao") or "").strip(), "ncm": ncm,
                    "cclasstrib_atual": so_digitos(g("cclasstrib")), "valor": _num(g("valor"))})
    return out


def _t(el, path):
    x = el.find(path) if el is not None else None
    return (x.text or "").strip() if x is not None and x.text else ""


def ler_xmls(paths: list[Path]) -> tuple[list[dict], int]:
    itens, notas = [], 0
    for nome, dados in iter_xml_sources(paths):
        try:
            root = _strip_ns(ET.fromstring(dados))
        except ET.ParseError:
            continue
        inf = root.find(".//infNFe")
        if inf is None:
            continue
        ide, emit = inf.find("ide"), inf.find("emit")
        notas += 1
        dt = (_t(ide, "dhEmi") or _t(ide, "dEmi"))[:10] or date.today().isoformat()
        for det in inf.findall("det"):
            prod, ibs = det.find("prod"), det.find("imposto/IBSCBS")
            g = ibs.find("gIBSCBS") if ibs is not None else None
            v = lambda p: _num(_t(g, p))  # noqa: E731
            itens.append({
                "origem": nome, "codigo": _t(prod, "cProd"), "descricao": _t(prod, "xProd"),
                "cod_barras": _barras(_t(prod, "cEAN")) or _barras(_t(prod, "cEANTrib")),
                "ncm": so_digitos(_t(prod, "NCM")), "data": dt, "nota": _t(ide, "nNF"), "modelo": _t(ide, "mod"),
                "saida": _t(ide, "tpNF") != "0", "item": det.get("nItem"),
                "emitente": only_cnpj(_t(emit, "CNPJ") or _t(emit, "CPF")), "nome_emitente": _t(emit, "xNome"),
                "valor": (_num(_t(prod, "vProd")) or Decimal(0)) - (_num(_t(prod, "vDesc")) or Decimal(0)),
                "tem_ibscbs": ibs is not None, "cst_nota": _t(ibs, "CST"), "cclasstrib_atual": _t(ibs, "cClassTrib"),
                "vbc": v("vBC"), "vcbs": v("gCBS/vCBS"), "vibs_uf": v("gIBSUF/vIBSUF"), "vibs_mun": v("gIBSMun/vIBSMun"),
            })
    return itens, notas


# ------------------------------------------------------------------------------------------ consulta
def processar(paths: list[Path], data_ref: str | None = None, progress=None, lote_id: str | None = None,
              itens_prontos: list | None = None, nome: str | None = None, sugerir_catalogo: bool = True) -> dict:
    progress = progress or (lambda *_: None)
    base_regras = carregar()
    t = tabela()
    planilhas = [p for p in paths if p.suffix.lower() in (".xlsx", ".xlsm", ".xls", ".csv", ".txt")
                 or (p.suffix.lower() == ".xml" and _eh_planilha_xml(p))]
    xmls = [p for p in paths if p not in planilhas]
    progress("Lendo os arquivos", 0.05)
    itens, notas = (ler_xmls(xmls) if xmls else ([], 0))
    for p in planilhas:
        itens += ler_planilha(p)
    if itens_prontos:
        itens += [dict(x) for x in itens_prontos]
    if not itens:
        raise ValueError("Nenhum produto encontrado. Mande uma planilha com a coluna NCM ou os XMLs das notas.")

    # produto sem NCM na planilha: usa o NCM já catalogado para a mesma descrição (ou o mesmo código)
    for it in itens:
        if not it["ncm"] and it["descricao"]:
            achado = catalogo.ncm_de(it["descricao"], it.get("codigo", ""))
            if achado:
                it["ncm"], it["ncm_catalogo"] = achado, True

    # correções já escolhidas pelo escritório para o cliente e o produto: NCM e cClassTrib confirmados
    ja_corr: dict = {}
    for it in itens:
        it["ncm_informado"] = it["ncm"]
        k = (it.get("emitente", ""), catalogo.chave(it["descricao"]), it["ncm"])
        if k not in ja_corr:
            ja_corr[k] = correcoes.buscar(*k) if it["descricao"] else None
        if ja_corr[k]:
            it["escolha"] = ja_corr[k]
            it["ncm"] = ja_corr[k]["ncm_correto"]

    hoje = date.today().isoformat()
    # ano de referência: 2027 enquanto 2026 não acabou (a CBS passa a ser cobrada em 2027)
    ref = data_ref or (hoje if hoje >= "2027-01-01" else "2027-01-01")
    cache: dict = {}

    def consulta(ncm, desc, data, escolha=None):
        k = (ncm, norm(desc), data, (escolha or {}).get("cclasstrib"))
        if k not in cache:
            r = consultar(ncm, desc, data, base_regras)
            if escolha:
                r = aplicar_escolha(r, escolha["cclasstrib"], escolha.get("usuario", ""), escolha.get("criado_em", ""))
            elif r["ncm_valido"]:
                aviso = alerta_ncm(desc, ncm, base_regras.sinonimos_ncm)
                if aviso:   # só aviso: não muda a situação do cClassTrib, que segue o NCM informado
                    r = dict(r, alerta_ncm=aviso)
            cache[k] = r
        return cache[k]

    produtos: dict = {}
    divergentes = []
    total = len(itens)
    for i, it in enumerate(itens):
        if i % 500 == 0:
            progress("Consultando a tabela oficial", 0.1 + 0.8 * i / total)
        r = consulta(it["ncm"], it["descricao"], ref, it.get("escolha"))
        data = it.get("data") or ref          # nos XMLs, a comparação com a nota usa a data de emissão
        rn = consulta(it["ncm"], it["descricao"], data, it.get("escolha")) if data != ref else r
        chave = (it.get("emitente", ""), it["codigo"] or norm(it["descricao"]), it["ncm_informado"])
        p = produtos.get(chave)
        if p is None:
            p = produtos[chave] = {"r": r, "codigo": it["codigo"], "descricao": it["descricao"], "ncm": it["ncm"],
                                   "emitente": it.get("nome_emitente", ""), "usados": Counter(), "itens": 0,
                                   "base": Decimal(0), "nota": Decimal(0), "calc_nota": Decimal(0),
                                   "calc_certo": Decimal(0), "sem_grupo": 0, "valor": it.get("valor"),
                                   "ref_base": Decimal(0), "ref_cbs": Decimal(0), "ref_ibs": Decimal(0), "ref_ok": False,
                                   "ncm_catalogo": it.get("ncm_catalogo", False), "origem": it.get("origem", ""),
                                   "cnpj": it.get("emitente", ""), "ncm_informado": it["ncm_informado"],
                                   "enviado_em": (it.get("escolha") or {}).get("enviado_em"), "ultimo_errado": None,
                                   "tipo_sped": it.get("tipo_sped", ""), "notas_sped": it.get("notas_sped") or [],
                                   "cod_barras": it.get("cod_barras", "")}
        if not p["cod_barras"] and it.get("cod_barras"):
            p["cod_barras"] = it["cod_barras"]
        p["itens"] += 1
        # projeção no ano de referência com o cClassTrib correto (planilha com valor ou base da nota)
        base_ref = it.get("vbc") if it.get("vbc") is not None else it.get("valor")
        if base_ref is not None and r["sugestao"]:
            c_ref = t.classificacao(r["sugestao"]["cclasstrib"], ref)
            v = calcular(t, dict(c_ref, codigo=r["sugestao"]["cclasstrib"]), base_ref, ref)
            if v["valores"]["CBS"] is not None:
                p["ref_ok"] = True
                p["ref_base"] += v["base"]
                p["ref_cbs"] += v["valores"]["CBS"]
                p["ref_ibs"] += v["valores"]["IBSUF"] + v["valores"]["IBSMun"]
        if it.get("cclasstrib_atual"):
            p["usados"][it["cclasstrib_atual"]] += 1
        if "tem_ibscbs" not in it:
            continue
        if not it["tem_ibscbs"]:
            p["sem_grupo"] += 1
            continue
        # recálculo do item como a Calculadora (e a apuração assistida) faz
        bc = it["vbc"] if it["vbc"] is not None else it["valor"]
        declarado = sum((x or Decimal(0)) for x in (it["vcbs"], it["vibs_uf"], it["vibs_mun"]))
        c_nota = t.classificacao(it["cclasstrib_atual"], data) if it["cclasstrib_atual"] else None
        calc_nota = _soma(calcular(t, dict(c_nota, codigo=it["cclasstrib_atual"]), bc, data)) if c_nota else None
        cod_certo = (rn["sugestao"] or {}).get("cclasstrib")
        if not cod_certo and it["cclasstrib_atual"] in {a["cclasstrib"] for a in rn["alternativas"]}:
            cod_certo = it["cclasstrib_atual"]  # ambíguo, mas a nota usou uma das opções válidas
        c_certo = t.classificacao(cod_certo, data) if cod_certo else None
        calc_certo = _soma(calcular(t, dict(c_certo, codigo=cod_certo), bc, data)) if c_certo else None
        p["base"] += arred2(bc or 0)
        p["nota"] += declarado
        p["calc_nota"] += calc_nota or Decimal(0)
        p["calc_certo"] += calc_certo if calc_certo is not None else (calc_nota or Decimal(0))
        dif_calc = (calc_nota - declarado) if calc_nota is not None else None
        dif_cad = (calc_certo - calc_nota) if (calc_certo is not None and calc_nota is not None) else None
        if it.get("data") and ((cod_certo and it["cclasstrib_atual"] != cod_certo) or it["ncm_informado"] != it["ncm"]):
            p["ultimo_errado"] = max(p["ultimo_errado"] or "", it["data"])
        if (dif_calc and abs(dif_calc) >= Decimal("0.01")) or (dif_cad and abs(dif_cad) >= Decimal("0.01")) \
                or (cod_certo and it["cclasstrib_atual"] != cod_certo):
            divergentes.append({**it, "cclasstrib_certo": cod_certo or "", "declarado": declarado,
                                "calc_nota": calc_nota, "calc_certo": calc_certo, "dif_calc": dif_calc,
                                "dif_cad": dif_cad})
    # produtos novos (descrição + NCM válido que o catálogo ainda não tem)
    cand = {}
    for p in produtos.values():
        if p["descricao"] and p["r"]["ncm_valido"] and not p["ncm_catalogo"]:
            cand.setdefault((catalogo.chave(p["descricao"]), p["ncm"]), p)
    ja = catalogo.existentes(set(cand)) if sugerir_catalogo else set(cand)   # reanálise: não pergunta de novo
    novos = [{"codigo": p["codigo"], "descricao": p["descricao"], "ncm": p["ncm"],
              "cclasstrib": (p["r"]["sugestao"] or {}).get("cclasstrib", ""), "origem": p["origem"],
              "empresa": p["emitente"]} for k, p in cand.items() if k not in ja]
    from ..updater import configuracoes
    salvos_auto = catalogo.salvar(novos) if (novos and configuracoes().get("catalogo_automatico")) else 0
    lote_cat = catalogo.guardar_pendentes(novos) if (novos and not salvos_auto) else None
    progress("Montando a planilha", 0.92)
    linhas = sorted(produtos.values(), key=lambda p: (_ordem(p["r"]["situacao"]), p["ncm"], p["descricao"]))
    tem_xml = bool(xmls)
    arquivo = gerar_excel(linhas, divergentes, tem_xml, notas, ref)
    resumo = Counter(p["r"]["situacao"] for p in linhas)
    meta = {"nome": nome or _nome_lote(paths), "origem": [str(p) for p in paths], "data_ref": data_ref,
            "produtos_total": len(linhas), "por_situacao": {SITUACAO[k]: v for k, v in resumo.items()},
            "tem_xml": tem_xml}
    lote_id = _guardar_lote(linhas, ref, lote_id, meta)
    progress("Concluído", 1.0)
    return {
        "arquivo": arquivo.name, "produtos": len(linhas), "itens": total, "notas": notas,
        "por_situacao": {SITUACAO[k]: v for k, v in resumo.items()},
        "divergentes": len(divergentes), "tabela": f"{t.versao} de {_br(t.data_versao)}",
        "lote": lote_id,
        "linhas": [_linha_json(p, i) for i, p in enumerate(linhas[:5000])],
        "diferenca_total": float(sum(p["calc_certo"] - p["nota"] for p in linhas)) if tem_xml else None,
        "ano_referencia": ref[:4], "aliquotas": t.aliquotas_do_ano(ref),
        "catalogo": {"novos": len(novos), "salvos_auto": salvos_auto, "lote": lote_cat,
                     "amostra": novos[:500],
                     "ncm_do_catalogo": sum(1 for p in linhas if p["ncm_catalogo"])},
        "total_referencia": float(sum(p["ref_cbs"] + p["ref_ibs"] for p in linhas))
        if any(p["ref_ok"] for p in linhas) else None,
    }


def _soma(calc: dict) -> Decimal | None:
    vals = [v for v in calc["valores"].values() if v is not None]
    return sum(vals, Decimal(0)) if vals else None


def _ordem(s):
    return {"NCM_INVALIDO": 0, "AMBIGUO": 1, "CONFERIR": 2, "CERTO": 3}.get(s, 9)


def _br(d):
    return f"{d[8:10]}/{d[5:7]}/{d[:4]}" if d and len(d) >= 10 else d


def _linha_json(p, idx=None):
    r, s = p["r"], p["r"]["sugestao"] or {}
    usado = p["usados"].most_common(1)[0][0] if p["usados"] else ""
    extra = {"idx": idx, "opcoes": opcoes(r) if r["ncm_valido"] else [], "alerta_ncm": r.get("alerta_ncm", ""),
             "enviado_em": p.get("enviado_em"), "ultimo_errado": p.get("ultimo_errado"),
             "confirmado": bool(r.get("confirmado")), "ncm_informado": p.get("ncm_informado", r["ncm"]),
             "emitente": p.get("emitente", ""), "tipo_sped": p.get("tipo_sped", ""),
             "notas": (p.get("notas_sped") or [])[:30], "notas_total": len(p.get("notas_sped") or []),
             "tipo_sped_nome": TIPOS_ITEM.get(p.get("tipo_sped", ""), "")}
    return {"codigo": p["codigo"], "cod_barras": p.get("cod_barras", ""), "descricao": p["descricao"], "ncm": r["ncm"],
            "situacao": SITUACAO[r["situacao"]],
            "ncm_catalogo": p["ncm_catalogo"],
            "cesta_nacional": bool(r.get("cesta_nacional")), "cesta_conferir": bool(r.get("cesta_conferir")), "cesta_sc": (r.get("cesta_sc") or {}).get("item"),
            "cclasstrib": s.get("cclasstrib", ""), "cst": s.get("cst", ""), "reducao": s.get("reducao_cbs"),
            "usado": usado, "confere": (not usado) or usado == s.get("cclasstrib"), "conferir": r["conferir"], **extra}


# ------------------------------------------------------------------------------------------- Excel
def gerar_excel(linhas, divergentes, tem_xml: bool, notas: int, ref: str) -> Path:
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    from ..reports.relatorios import GOLD, NAVY, _livre  # noqa: F401
    t = tabela()
    wb = Workbook()
    head, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=NAVY)
    cores = {"Certo": "E8F5E9", "Conferir descrição": "FFF8E1", "Escolher entre opções": "FDECEA",
             "NCM inválido": "F8D7DA"}

    def cabecalho(ws, cols, widths):
        ws.append(cols)
        for i, w in enumerate(widths, 1):
            c = ws.cell(row=ws.max_row, column=i)
            c.font, c.fill = head, fill
            c.alignment = Alignment(vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(i)].width = w
        ws.row_dimensions[ws.max_row].height = 32
        ws.freeze_panes = f"D{ws.max_row + 1}"

    # Resumo
    ws = wb.active
    ws.title = "Resumo"
    ws.column_dimensions["A"].width = 46
    ws.column_dimensions["B"].width = 90
    ws["A1"] = "Tributação de IBS, CBS e Imposto Seletivo por produto"
    ws["A1"].font = Font(bold=True, size=15, color=NAVY)
    sit = Counter(SITUACAO[p["r"]["situacao"]] for p in linhas)
    info = [
        ("Produtos analisados", len(linhas)),
        ("Notas lidas", notas if tem_xml else "—"),
        ("Ano de referência", f"{ref[:4]}: CBS {_pp(t, 'CBS', ref)}, IBS estadual {_pp(t, 'IBSUF', ref)} e IBS "
                              f"municipal {_pp(t, 'IBSMun', ref)}" +
                              (". A comparação com as notas usa as alíquotas da data de emissão de cada uma."
                               if tem_xml else "")),
        ("Tabela oficial", f"Calculadora de Tributos da Receita Federal, base {t.versao} de {_br(t.data_versao)} "
                           "(Portaria Cotec nº 342/2026)"),
        ("", ""),
    ] + [(k, sit.get(k, 0)) for k in SITUACAO.values()]
    if tem_xml:
        nota = sum(p["nota"] for p in linhas)
        calc_n = sum(p["calc_nota"] for p in linhas)
        calc_c = sum(p["calc_certo"] for p in linhas)
        info += [("", ""), ("CBS + IBS destacados nas notas", float(nota)),
                 ("CBS + IBS refeitos com o cClassTrib da nota", float(calc_n)),
                 ("CBS + IBS refeitos com o cClassTrib correto", float(calc_c)),
                 ("Diferença (correto − destacado)", float(calc_c - nota)),
                 ("Itens com diferença", len(divergentes))]
    for i, (k, v) in enumerate(info, 3):
        ws.cell(row=i, column=1, value=k).font = Font(bold=bool(k))
        c = ws.cell(row=i, column=2, value=v)
        if isinstance(v, float):
            c.number_format = 'R$ #,##0.00;[Red]-R$ #,##0.00'
        c.alignment = Alignment(horizontal="left", wrap_text=True)
    r = ws.max_row + 2
    ws.cell(row=r, column=1, value="Como ler").font = Font(bold=True, color=NAVY, size=12)
    textos = [
        ("Certo", "O NCM não tem tratamento diferenciado na LC 214/2025 (tributação integral, 000001) ou a descrição "
                  "do produto confirmou o código."),
        ("Conferir descrição", "O NCM tem um tratamento diferenciado, mas ele vale só para o produto descrito na "
                               "coluna \"O que conferir\". Se o produto não for aquele, use 000001."),
        ("Escolher entre opções", "O mesmo NCM aparece em mais de um tratamento. A escolha depende do que o "
                                  "produto é (coluna \"Outras possibilidades\")."),
        ("NCM inválido", "O NCM não existe ou não está vigente. Sem NCM válido a nota é rejeitada."),
        ("Cálculo", "Mesma regra da Calculadora da Receita, usada pela apuração assistida: alíquota efetiva = "
                    "alíquota × (1 − redução), com 4 casas; base com 2 casas; tributo = base × alíquota efetiva, "
                    "com 2 casas; arredondamento meio-par (ABNT NBR 5891), item a item."),
        ("Alíquotas", "; ".join(f"{ano}: " + ", ".join(f"{a['tributo']} {_num_br(a['valor'])}% ({a['fonte']})"
                                                       for a in t.aliquotas_do_ano(f"{ano}-06-30"))
                                for ano in t.anos_com_aliquota()) +
                      ". Nos itens com redução, o corte de 0,1 ponto da CBS em 2027 e 2028 é proporcional, como "
                      "manda o art. 347, § 1º, da LC 214/2025."),
        ("Venda a órgão público", "Códigos que dependem de quem compra (administração pública, produtor rural "
                                  "contribuinte) aparecem à parte e não são sugeridos para a venda comum. Nas compras da "
                                  "administração pública direta, autarquias e fundações, a CBS de 2027 tem ainda o "
                                  "redutor de 39,7% (Resolução do Senado nº 61/2026), que não entra nesta conta."),
        ("Responsabilidade", "Recomendação técnica com o fundamento legal de cada código. A alteração do cadastro é "
                             "feita e conferida no sistema da empresa."),
    ]
    for k, v in textos:
        r += 1
        ws.cell(row=r, column=1, value=k).font = Font(bold=True)
        c = ws.cell(row=r, column=2, value=v)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        ws.row_dimensions[r].height = 30 if len(v) < 110 else 45

    # Tributação por produto
    ws = wb.create_sheet("Tributação por produto")
    cols = ["Código", "Código de barras", "Descrição", "NCM", "Descrição oficial do NCM", "Situação", "cClassTrib",
            "CST IBS/CBS",
            "Tratamento", "Redução CBS (%)", "Redução IBS (%)", "Alíq. efetiva CBS (%)", "Alíq. efetiva IBS UF (%)",
            "Alíq. efetiva IBS Mun. (%)", "O que conferir", "Outras possibilidades", "Venda a órgão público e outras "
            "operações", "Imposto Seletivo (2027)", "Fundamento legal"]
    larg = [14, 16, 40, 11, 34, 16, 11, 9, 34, 10, 10, 10, 10, 10, 60, 48, 40, 26, 22]
    ano = ref[:4]
    tem_ref = any(p["ref_ok"] for p in linhas)
    if tem_ref:
        cols += [f"Valor/base (R$)", f"CBS {ano} (R$)", f"IBS {ano} (R$)", f"CBS+IBS {ano} (R$)"]
        larg += [14, 12, 12, 14]
    n_ref = len(cols)
    if tem_xml:
        cols += ["cClassTrib usado nas notas", "Confere?", "Itens", "Base (R$)", "CBS+IBS na nota",
                 "CBS+IBS refeito (cClassTrib da nota)", "CBS+IBS refeito (correto)", "Diferença"]
        larg += [14, 10, 8, 14, 14, 16, 16, 14]
    tem_sped = any(p.get("tipo_sped") for p in linhas)
    if tem_sped:
        cols += ["Tipo do item no SPED (0200)"]
        larg += [26]
    cabecalho(ws, cols, larg)
    preench = {k: PatternFill("solid", fgColor=v) for k, v in cores.items()}
    quebra = Alignment(wrap_text=True, vertical="top")
    vermelho = Font(bold=True, color="B42318")
    row = 1
    for p in linhas:
        r, s = p["r"], p["r"]["sugestao"] or {}
        alt = " | ".join(f"{a['cclasstrib']} ({_red(a)}): {'; '.join(a.get('itens', [])[:2]) or a['descricao']}"
                         for a in r["alternativas"])
        op = " | ".join(f"{a['cclasstrib']} ({_red(a)}): {a['condicao']}" for a in r["operacao"])
        is_ = r["imposto_seletivo"]
        linha = [p["codigo"], p.get("cod_barras", ""), p["descricao"], _fmt_ncm(r["ncm"]), r["ncm_descricao"], SITUACAO[r["situacao"]],
                 s.get("cclasstrib", ""), s.get("cst", ""), s.get("descricao", ""), s.get("reducao_cbs"),
                 s.get("reducao_ibs"), s.get("aliquota_cbs"), s.get("aliquota_ibs_uf"), s.get("aliquota_ibs_mun"),
                 ("NCM preenchido pelo catálogo de produtos. " if p["ncm_catalogo"] else "") + r["conferir"], alt, op, (is_["observacao"] if is_ else ""),
                 (s["fundamento"] if s.get("fundamento", "").startswith("LC") else f"LC 214/2025, {s['fundamento']}")
                 if s.get("fundamento") else ""]
        if tem_ref:
            linha += ([float(p["ref_base"]), float(p["ref_cbs"]), float(p["ref_ibs"]),
                       float(p["ref_cbs"] + p["ref_ibs"])] if p["ref_ok"] else [None] * 4)
        if tem_xml:
            usado = ", ".join(f"{k} ({v})" if len(p["usados"]) > 1 else k for k, v in p["usados"].most_common())
            ok = "—" if not p["usados"] or not s else ("Sim" if set(p["usados"]) == {s.get("cclasstrib")} else "Não")
            if p["sem_grupo"] and not p["usados"]:
                usado = "sem grupo IBS/CBS"
            linha += [usado, ok, p["itens"], float(p["base"]), float(p["nota"]), float(p["calc_nota"]),
                      float(p["calc_certo"]), float(p["calc_certo"] - p["nota"])]
        if tem_sped:
            ts = p.get("tipo_sped", "")
            linha += [f"{ts} - {TIPOS_ITEM.get(ts, '')}" if ts else ""]
        ws.append(linha)
        if tem_sped and p.get("tipo_sped") in ("07", "08", "09"):
            ws.cell(row=row + 1, column=len(linha)).font = vermelho
        row += 1
        ws.cell(row=row, column=6).fill = preench[SITUACAO[r["situacao"]]]
        if tem_xml and linha[n_ref + 1] == "Não":
            ws.cell(row=row, column=n_ref + 2).font = vermelho
        if tem_ref:
            for c in range(n_ref - 3, n_ref + 1):
                ws.cell(row=row, column=c).number_format = '#,##0.00;[Red]-#,##0.00'
        for c in range(15, 18):
            ws.cell(row=row, column=c).alignment = quebra
        if tem_xml:
            for c in range(n_ref + 4, n_ref + 9):
                ws.cell(row=row, column=c).number_format = '#,##0.00;[Red]-#,##0.00'
    ws.auto_filter.ref = ws.dimensions

    if tem_xml:
        ws = wb.create_sheet("Itens com diferença")
        cabecalho(ws, ["Nota", "Modelo", "Emissão", "Item", "Código", "Código de barras", "Descrição", "NCM",
                       "cClassTrib na nota",
                       "cClassTrib correto", "Base (vBC)", "CBS+IBS na nota", "Refeito (cClassTrib da nota)",
                       "Diferença de cálculo", "Refeito (correto)", "Diferença do cadastro", "Arquivo"],
                  [10, 7, 11, 6, 14, 16, 40, 11, 12, 12, 12, 12, 14, 12, 12, 12, 30])
        row = 1
        for d in divergentes[:100000]:
            ws.append([d["nota"], d["modelo"], _br(d["data"]), d["item"], d["codigo"], d.get("cod_barras", ""),
                       d["descricao"],
                       _fmt_ncm(d["ncm"]), d["cclasstrib_atual"], d["cclasstrib_certo"], _f(d["vbc"] or d["valor"]),
                       _f(d["declarado"]), _f(d["calc_nota"]), _f(d["dif_calc"]), _f(d["calc_certo"]),
                       _f(d["dif_cad"]), d["origem"]])
            row += 1
            for c in range(11, 17):
                ws.cell(row=row, column=c).number_format = '#,##0.00;[Red]-#,##0.00'
        ws.auto_filter.ref = ws.dimensions

    out = _livre(config.DATA_DIR / "relatorios" / f"Tributacao_IBS_CBS_{date.today().strftime('%Y-%m-%d')}.xlsx")
    wb.save(out)
    return out


def _pp(t, trib, data):
    v = t.aliquota_referencia(trib, data)
    return "—" if v is None else f"{_num_br(v)}%"


def _num_br(v):
    return f"{float(v):g}".replace(".", ",")


def _f(v):
    return None if v is None else float(v)


def _red(a):
    r = a.get("reducao_cbs") or 0
    return "integral" if not r else ("alíquota zero" if r >= 100 else f"redução de {r:g}%")


def _fmt_ncm(n):
    return f"{n[:4]}.{n[4:6]}.{n[6:]}" if len(n or "") == 8 else (n or "")


# --------------------------------------------------------------------------- escolhas e planilha para o cliente
LOTES = config.DATA_DIR / "uploads" / "lotes"


def _nome_lote(paths) -> str:
    if not paths:
        return "Lista sem arquivo"
    if len(paths) == 1:
        return Path(paths[0]).name
    pasta = Path(paths[0]).parent.name
    return f"{len(paths)} arquivos" + (f" ({pasta})" if pasta and not pasta.startswith("ncm-") else "")


def _guardar_lote(linhas, ref: str, lote_id: str | None = None, meta: dict | None = None) -> str:
    import json
    import uuid
    from datetime import datetime
    LOTES.mkdir(parents=True, exist_ok=True)
    lote = "".join(c for c in (lote_id or "") if c.isalnum()) or uuid.uuid4().hex[:12]
    anterior = {}
    if (LOTES / f"{lote}.json").exists():
        try:
            anterior = json.loads((LOTES / f"{lote}.json").read_text(encoding="utf-8"))
        except ValueError:
            anterior = {}
    agora = datetime.now().isoformat(timespec="seconds")
    meta = dict(meta or {})
    if not meta.get("origem") and anterior.get("origem"):
        meta["origem"] = anterior["origem"]          # reanálise sem os arquivos: guarda onde estavam
    dados = {"ref": ref, **meta, "criado_em": anterior.get("criado_em") or agora, "analisado_em": agora,
             "nome": (meta or {}).get("nome") if not anterior.get("nome") else anterior["nome"],
             "produtos": [{
        "cnpj": p.get("cnpj", ""), "emitente": p.get("emitente", ""), "codigo": p["codigo"],
        "cod_barras": p.get("cod_barras", ""),
        "descricao": p["descricao"], "ncm_informado": p.get("ncm_informado", p["ncm"]), "ncm": p["r"]["ncm"],
        "usado": p["usados"].most_common(1)[0][0] if p["usados"] else "",
        "situacao": p["r"]["situacao"], "conferir": p["r"]["conferir"], "alerta_ncm": p["r"].get("alerta_ncm", ""),
        "confirmado": bool(p["r"].get("confirmado")), "sugestao": p["r"]["sugestao"],
        "enviado_em": p.get("enviado_em"), "ultimo_errado": p.get("ultimo_errado"), "tipo_sped": p.get("tipo_sped", ""),
        "notas_sped": (p.get("notas_sped") or [])[:200],
    } for p in linhas]}
    (LOTES / f"{lote}.json").write_text(json.dumps(dados, ensure_ascii=False, default=str), encoding="utf-8")
    return lote


def listar_lotes() -> list[dict]:
    """Listas já analisadas, da mais recente para a mais antiga (sem os produtos)."""
    import json
    out = []
    for arq in LOTES.glob("*.json") if LOTES.exists() else []:
        try:
            d = json.loads(arq.read_text(encoding="utf-8"))
        except ValueError:
            continue
        prods = d.get("produtos") or []
        por = d.get("por_situacao") or dict(Counter(SITUACAO.get(p.get("situacao"), p.get("situacao")) for p in prods))
        out.append({"lote": arq.stem, "nome": d.get("nome") or "Lista importada",
                    "criado_em": d.get("criado_em") or datetime.fromtimestamp(arq.stat().st_mtime).isoformat(timespec="seconds"),
                    "analisado_em": d.get("analisado_em") or datetime.fromtimestamp(arq.stat().st_mtime).isoformat(timespec="seconds"),
                    "produtos": len(prods), "por_situacao": por,
                    "arquivos_ok": bool(d.get("origem")) and all(Path(x).exists() for x in d["origem"])})
    return sorted(out, key=lambda x: x["analisado_em"], reverse=True)


def reanalisar(lote: str, progress=None) -> dict:
    """Analisa de novo a mesma lista com as regras e a tabela de hoje, sem importar de novo.
    Usa os arquivos originais se ainda existirem; senão, os produtos gravados da última análise."""
    d, _ = _ler_lote(lote)
    origem = [Path(x) for x in d.get("origem") or []]
    if origem and all(p.exists() for p in origem):
        return processar(origem, d.get("data_ref"), progress, lote_id=lote, nome=d.get("nome"), sugerir_catalogo=False)
    itens = [{"codigo": p.get("codigo", ""), "cod_barras": p.get("cod_barras", ""), "descricao": p.get("descricao", ""), "ncm": p.get("ncm_informado") or p.get("ncm", ""),
              "emitente": p.get("cnpj", ""), "nome_emitente": p.get("emitente", ""), "origem": "LISTA",
              "tipo_sped": p.get("tipo_sped", ""), "notas_sped": p.get("notas_sped") or [],
              "cclasstrib_atual": p.get("usado", "")} for p in d.get("produtos") or []]
    if not itens:
        raise ValueError("A lista está vazia.")
    return processar([], d.get("data_ref"), progress, lote_id=lote, itens_prontos=itens, nome=d.get("nome"),
                     sugerir_catalogo=False)


def excluir_lote(lote: str) -> None:
    """Apaga a lista analisada e os arquivos que foram enviados para ela (os do computador ficam onde estão)."""
    import shutil
    d, arq = _ler_lote(lote)
    uploads = (config.DATA_DIR / "uploads").resolve()
    pastas = {Path(x).parent.resolve() for x in d.get("origem") or []}
    for pasta in pastas:
        if pasta.parent == uploads and pasta.name.startswith("ncm-"):
            shutil.rmtree(pasta, ignore_errors=True)
    arq.unlink(missing_ok=True)


def _ler_lote(lote: str) -> tuple[dict, Path]:
    import json
    p = LOTES / f"{''.join(c for c in lote if c.isalnum())}.json"
    if not p.exists():
        raise ValueError("Consulta não encontrada. Consulte os arquivos de novo.")
    return json.loads(p.read_text(encoding="utf-8")), p


def _notas_txt(notas: list) -> str:
    if not notas:
        return ""
    txt = ", ".join(f"NF {n.get('numero')} ({n.get('tipo', '')} {_br(n.get('data'))})".replace(" )", ")")
                    for n in notas[:8])
    return txt + (f" e mais {len(notas) - 8}" if len(notas) > 8 else "")


def _fmt(n: str) -> str:
    n = so_digitos(n)
    return f"{n[:4]}.{n[4:6]}.{n[6:]}" if len(n) == 8 else n


def _trat(r: dict) -> str:
    s = r.get("sugestao") or {}
    if not s:
        return "a escolher"
    red = s.get("reducao_cbs") or 0
    return f"{s.get('cclasstrib')} ({'integral' if not red else 'alíquota zero' if red >= 100 else f'redução de {red:g}%'})"


def previa_ncm(lote: str, idx: int, ncm: str) -> dict:
    """Antes de gravar a troca de NCM: mostra o que muda e avisa quando o NCM novo parece não ser o do produto."""
    dados, _ = _ler_lote(lote)
    if not 0 <= idx < len(dados["produtos"]):
        raise ValueError("Produto não encontrado na lista.")
    p = dados["produtos"][idx]
    ncm = so_digitos(ncm)
    if len(ncm) != 8:
        return {"ok": False, "nivel": "erro", "avisos": ["O NCM tem 8 dígitos."]}
    t = tabela()
    if not t.ncm_vigente(ncm, dados["ref"]):
        return {"ok": False, "nivel": "erro", "avisos": [f"O NCM {_fmt(ncm)} não existe ou não está vigente: a nota "
                                                         "com ele é rejeitada."]}
    base_regras = carregar()
    desc = p["descricao"]
    novo = consultar(ncm, desc, dados["ref"], base_regras)
    informado = so_digitos(p.get("ncm_informado") or p["ncm"])
    antes = consultar(informado, desc, dados["ref"], base_regras) if t.ncm_vigente(informado, dados["ref"]) else None
    avisos, nivel = [], "ok"
    if ncm == informado:
        return {"ok": True, "nivel": "ok", "avisos": ["É o mesmo NCM que o cliente já usa."], "ncm": ncm,
                "ncm_descricao": novo["ncm_descricao"], "opcoes": opcoes(novo), "sugestao": novo["sugestao"],
                "situacao": SITUACAO[novo["situacao"]]}
    alerta = alerta_ncm(desc, ncm, base_regras.sinonimos_ncm)
    if alerta:
        avisos.append(alerta)
        nivel = "atencao"
    if antes and antes["situacao"] == "CERTO" and not antes.get("ncm_valido") is False:
        if not alerta_ncm(desc, informado, base_regras.sinonimos_ncm):
            avisos.append(f"Pela análise, o NCM atual {_fmt(informado)} ({antes['ncm_descricao'].rstrip('.')}) já estava certo "
                          "para esta descrição. Só troque se tiver certeza do que o produto é.")
            nivel = "atencao"
    if informado[:2] != ncm[:2]:
        avisos.append(f"Muda de capítulo da NCM ({informado[:2]} → {ncm[:2]}): é outro tipo de produto. "
                      f"Antes: {(antes['ncm_descricao'] if antes else _fmt(informado)).rstrip('.')}. "
                      f"Agora: {novo['ncm_descricao'].rstrip('.')}.")
        nivel = "atencao"
    elif informado[:4] != ncm[:4]:
        avisos.append(f"Muda de posição da NCM ({informado[:4]} → {ncm[:4]}): confira se o produto é mesmo "
                      f"\"{novo['ncm_descricao']}\".")
        nivel = "atencao"
    if antes and _trat(antes) != _trat(novo):
        avisos.append(f"Muda o IBS/CBS: de {_trat(antes)} para {_trat(novo)}.")
    if novo["situacao"] in ("CONFERIR", "AMBIGUO"):
        avisos.append(novo["conferir"])
    if not avisos:
        avisos.append(f"NCM {_fmt(ncm)}: {novo['ncm_descricao']}. Tratamento: {_trat(novo)}.")
    return {"ok": True, "nivel": nivel, "avisos": avisos, "ncm": ncm, "ncm_descricao": novo["ncm_descricao"],
            "opcoes": opcoes(novo), "sugestao": novo["sugestao"], "situacao": SITUACAO[novo["situacao"]]}


def sugerir_ncm(lote: str, idx: int) -> list[dict]:
    """NCMs prováveis para o produto: o que já foi usado para ele no catálogo, os NCMs vigentes com o mesmo começo
    do NCM informado (quando ele não existe mais) e os achados pela descrição. Cada um com o tratamento de IBS/CBS."""
    dados, _ = _ler_lote(lote)
    if not 0 <= idx < len(dados["produtos"]):
        raise ValueError("Produto não encontrado na lista.")
    p = dados["produtos"][idx]
    t = tabela()
    base_regras = carregar()
    ref = dados["ref"]
    desc = p["descricao"]
    informado = so_digitos(p.get("ncm_informado") or p["ncm"])
    termos = [x for x in norm(desc).split() if len(x) > 2 and not x.isdigit()]
    achados: dict[str, dict] = {}

    def add(ncm, motivo, peso):
        if len(ncm) != 8 or not t.ncm_vigente(ncm, ref):
            return
        if ncm in achados:
            achados[ncm]["peso"] += peso
            achados[ncm]["motivos"].append(motivo)
        else:
            achados[ncm] = {"ncm": ncm, "peso": peso, "motivos": [motivo]}

    cat = catalogo.ncm_de(desc, p.get("codigo", ""))
    if cat and cat != informado:
        add(cat, "já usado para este produto (catálogo)", 10)
    if not t.ncm_vigente(informado, ref):
        for n in (6, 4):
            irmaos = [c for c in t.ncm if len(c) == 8 and c.startswith(informado[:n]) and t.ncm_vigente(c, ref)]
            if irmaos:
                def casa(c):
                    alvo = norm(t.ncm[c][0])
                    return sum(1 for x in termos if x[:5] in alvo)
                for c in sorted(irmaos, key=lambda c: (-casa(c), c))[:4]:
                    add(c, f"mesmo começo do NCM informado ({_fmt(informado)[:n + n // 4]})", 4 + casa(c))
                break
    for i, b in enumerate(t.buscar(desc, limite=6, sinonimos=base_regras.sinonimos_ncm)):
        add(b["ncm"], "pela descrição do produto", 5 - i * 0.5)
    out = []
    for a in sorted(achados.values(), key=lambda a: -a["peso"])[:6]:
        r = consultar(a["ncm"], desc, ref, base_regras)
        d = r["ncm_descricao"]
        if len(d) < 30:   # "Outros", "Peitos": mostra de onde vem
            pais = [x["descricao"] for x in t.caminho(a["ncm"])[:-1]]
            if pais:
                d = f"{pais[-1].rstrip(':').rstrip('.')[:70]} > {d}"
        out.append({"ncm": a["ncm"], "ncm_fmt": _fmt(a["ncm"]), "descricao": d,
                    "motivo": "; ".join(dict.fromkeys(a["motivos"])), "tratamento": _trat(r)})
    return out


def salvar_escolhas(lote: str, escolhas: list[dict], usuario: str) -> list[dict]:
    """Grava o NCM e o cClassTrib escolhidos para cada produto e devolve as linhas atualizadas."""
    import json
    dados, arq = _ler_lote(lote)
    base_regras = carregar()
    t = tabela()
    saida = []
    for e in escolhas:
        i = int(e["idx"])
        if not 0 <= i < len(dados["produtos"]):
            continue
        p = dados["produtos"][i]
        ncm = so_digitos(e.get("ncm") or p["ncm"])
        if not t.ncm_vigente(ncm, dados["ref"]):
            raise ValueError(f"{p['descricao']}: o NCM {ncm} não existe ou não está vigente.")
        r = consultar(ncm, p["descricao"], dados["ref"], base_regras)
        validos = {o["cclasstrib"] for o in opcoes(r)}
        cod = e.get("cclasstrib") or (r["sugestao"] or {}).get("cclasstrib")
        if not cod:
            raise ValueError(f"{p['descricao']}: escolha o cClassTrib (o NCM {ncm} tem mais de uma opção).")
        if cod not in validos:
            raise ValueError(f"{p['descricao']}: o cClassTrib {cod} não vale para o NCM {ncm}.")
        correcoes.salvar(p["cnpj"], p["emitente"], p["codigo"], p["descricao"], p["ncm_informado"], ncm, cod, usuario)
        catalogo.salvar([{"codigo": p["codigo"], "descricao": p["descricao"], "ncm": ncm, "cclasstrib": cod,
                          "origem": "correção", "empresa": p["emitente"]}])
        r = aplicar_escolha(r, cod, usuario, date.today().isoformat())
        p.update(ncm=ncm, situacao="CERTO", conferir=r["conferir"], alerta_ncm="", confirmado=True,
                 sugestao=r["sugestao"])
        s = r["sugestao"]
        saida.append({"idx": i, "ncm": ncm, "situacao": SITUACAO["CERTO"], "cclasstrib": cod, "cst": s["cst"],
                      "reducao": s["reducao_cbs"], "conferir": r["conferir"], "confirmado": True, "alerta_ncm": "",
                      "confere": (not p["usado"]) or p["usado"] == cod, "opcoes": opcoes(r)})
    arq.write_text(json.dumps(dados, ensure_ascii=False, default=str), encoding="utf-8")
    return saida


def _precisa_mudar(p: dict) -> bool:
    s = p.get("sugestao") or {}
    certo = p["situacao"] == "CERTO" or p.get("confirmado")
    muda_ncm = p["ncm"] != p["ncm_informado"]
    muda_cc = bool(certo and s.get("cclasstrib") and p.get("usado") and p["usado"] != s["cclasstrib"])
    return muda_ncm or muda_cc


def _reenviar(p: dict) -> bool:
    """Já foi para o cliente, mas há nota emitida depois do envio ainda errada: o cliente não corrigiu."""
    return bool(p.get("enviado_em") and p.get("ultimo_errado") and p["ultimo_errado"] > p["enviado_em"][:10])


def _a_corrigir(p: dict) -> bool:
    """Vai para a planilha do cliente: precisa mudar e ainda não foi enviado (ou foi e voltou a sair errado)."""
    return _precisa_mudar(p) and (not p.get("enviado_em") or _reenviar(p))


def planilha_cliente(lote: str) -> dict:
    """Planilha com o que o cliente (ou o suporte do sistema dele) precisa mudar no cadastro de cada produto."""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill

    from ..reports.relatorios import NAVY, _livre
    dados, _ = _ler_lote(lote)
    prods = dados["produtos"]
    corrigir = [p for p in prods if _a_corrigir(p)]
    pendentes = [p for p in prods if not _a_corrigir(p) and p["situacao"] in ("AMBIGUO", "CONFERIR", "NCM_INVALIDO")
                 and not p.get("confirmado")]
    ja_enviados = [p for p in prods if _precisa_mudar(p) and not _a_corrigir(p)]
    if not corrigir:
        if ja_enviados:
            datas = sorted({p["enviado_em"][:10] for p in ja_enviados})
            raise ValueError(f"Nada novo para o cliente: os {len(ja_enviados)} produtos a corrigir já foram enviados "
                             f"({', '.join(_br(d) for d in datas)}) e nenhuma nota emitida depois disso saiu errada. "
                             "A planilha enviada está na pasta de relatórios.")
        raise ValueError("Nenhum produto a corrigir: escolha os códigos certos e salve antes de gerar a planilha.")
    empresas = sorted({p["emitente"] for p in corrigir if p["emitente"]})
    wb = Workbook()
    head, fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor=NAVY)
    destaque = PatternFill("solid", fgColor="FFF8E1")

    ws = wb.active
    ws.title = "Correções"
    ws["A1"] = "Correção do cadastro tributário dos produtos"
    ws["A1"].font = Font(bold=True, size=14, color=NAVY)
    ws["A2"] = (f"{', '.join(empresas) or 'Cliente'} · {len(corrigir)} produtos · gerado em "
                f"{date.today().strftime('%d/%m/%Y')}")
    ws["A3"] = ("Atualize no cadastro de cada produto os campos destacados. Assim as próximas notas fiscais saem com "
                "a tributação certa. As notas já emitidas não são alteradas.")
    ws["A3"].alignment = Alignment(wrap_text=True)
    ws.merge_cells("A3:N3")
    ws.row_dimensions[3].height = 30
    cols = ["Código do produto", "Código de barras", "Descrição", "NCM atual", "NCM correto", "cClassTrib atual",
            "cClassTrib correto",
            "CST IBS/CBS", "Tratamento", "Redução IBS/CBS (%)", "O que mudar", "Base legal", "Empresa", "Observação",
            "Notas com o produto (SPED)"]
    larg = [16, 16, 42, 12, 12, 13, 13, 10, 40, 12, 34, 22, 30, 44, 50]
    ws.append([])
    ws.append(cols)
    for i, w in enumerate(larg, 1):
        c = ws.cell(row=5, column=i)
        c.font, c.fill = head, fill
        c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.column_dimensions[c.column_letter].width = w
    ws.freeze_panes = "D6"
    row = 5
    for p in sorted(corrigir, key=lambda x: (x["emitente"], x["descricao"])):
        s = p.get("sugestao") or {}
        mudar = []
        if p["ncm"] != p["ncm_informado"]:
            mudar.append("NCM")
        if p.get("usado") and p["usado"] != s.get("cclasstrib"):
            mudar.append("cClassTrib e CST do IBS/CBS")
        fund = s.get("fundamento", "")
        ws.append([p["codigo"], p.get("cod_barras", ""), p["descricao"], _fmt_ncm(p["ncm_informado"]), _fmt_ncm(p["ncm"]), p.get("usado") or "",
                   s.get("cclasstrib", ""), s.get("cst", ""), s.get("descricao", ""), s.get("reducao_cbs"),
                   " e ".join(mudar), fund if fund.startswith("LC") else (f"LC 214/2025, {fund}" if fund else ""),
                   p["emitente"],
                   (f"Já enviado em {_br(p['enviado_em'][:10])}, mas a nota de {_br(p['ultimo_errado'])} ainda saiu "
                    "com o cadastro antigo." if _reenviar(p) else ""),
                   _notas_txt(p.get("notas_sped") or [])])
        row += 1
        if p["ncm"] != p["ncm_informado"]:
            ws.cell(row=row, column=5).fill = destaque
        if p.get("usado") and p["usado"] != s.get("cclasstrib"):
            ws.cell(row=row, column=7).fill = destaque
            ws.cell(row=row, column=8).fill = destaque
    ws.auto_filter.ref = f"A5:O{row}"
    com_notas = [p for p in corrigir if p.get("notas_sped")]
    if com_notas:
        wn = wb.create_sheet("Notas com os produtos")
        wn.append(["Código do produto", "Código de barras", "Descrição", "NCM correto", "Nota", "Série", "Modelo", "Data", "Entrada/Saída",
                   "Participante", "Chave de acesso"])
        for i, w in enumerate([16, 16, 42, 12, 10, 7, 8, 11, 12, 36, 48], 1):
            wn.cell(row=1, column=i).font, wn.cell(row=1, column=i).fill = head, fill
            wn.column_dimensions[wn.cell(row=1, column=i).column_letter].width = w
        for p in sorted(com_notas, key=lambda x: x["descricao"]):
            for n in p["notas_sped"]:
                wn.append([p["codigo"], p.get("cod_barras", ""), p["descricao"], _fmt_ncm(p["ncm"]), n.get("numero"), n.get("serie"),
                           n.get("modelo"), _br(n.get("data")), n.get("tipo"), n.get("participante"), n.get("chave")])
        wn.freeze_panes = "A2"
        wn.auto_filter.ref = wn.dimensions

    if pendentes:
        wp = wb.create_sheet("A definir")
        wp.append(["Produtos que o escritório ainda vai confirmar (não alterar por enquanto)"])
        wp["A1"].font = Font(bold=True, color=NAVY)
        wp.append(["Código", "Código de barras", "Descrição", "NCM", "Situação", "O que falta definir"])
        for i, w in enumerate([16, 16, 42, 12, 20, 80], 1):
            wp.cell(row=2, column=i).font, wp.cell(row=2, column=i).fill = head, fill
            wp.column_dimensions[wp.cell(row=2, column=i).column_letter].width = w
        for p in pendentes:
            wp.append([p["codigo"], p.get("cod_barras", ""), p["descricao"], _fmt_ncm(p["ncm"]), SITUACAO[p["situacao"]], p["conferir"][:500]])

    nome = "".join(ch for ch in (empresas[0] if len(empresas) == 1 else "clientes") if ch.isalnum() or ch in " -_")
    out = _livre(config.DATA_DIR / "relatorios" /
                 f"Correcao_cadastro_{nome[:40].strip().replace(' ', '_')}_{date.today().strftime('%Y-%m-%d')}.xlsx")
    wb.save(out)
    import json
    n_reenv = sum(1 for p in corrigir if _reenviar(p))
    agora = datetime.now().isoformat(sep=" ", timespec="seconds")
    for p in corrigir:   # grava como enviado (e como correção, se foi o programa que achou sozinho)
        s = p.get("sugestao") or {}
        correcoes.salvar(p["cnpj"], p["emitente"], p["codigo"], p["descricao"], p["ncm_informado"], p["ncm"],
                         s.get("cclasstrib", ""), "")
        correcoes.marcar_enviado(p["cnpj"], p["descricao"], p["ncm_informado"], agora)
        p["enviado_em"] = agora
        p["ultimo_errado"] = None
    _, arq = _ler_lote(lote)
    arq.write_text(json.dumps(dados, ensure_ascii=False, default=str), encoding="utf-8")
    n_ncm = sum(1 for p in corrigir if p["ncm"] != p["ncm_informado"])
    n_cc = sum(1 for p in corrigir if p.get("usado") and p["usado"] != (p.get("sugestao") or {}).get("cclasstrib"))
    partes = []
    if n_cc:
        partes.append(f"{n_cc} com a classificação do IBS/CBS (cClassTrib) errada")
    if n_ncm:
        partes.append(f"{n_ncm} com o NCM errado")
    mensagem = (
        "Olá! Revisamos o cadastro tributário dos produtos de vocês para a Reforma Tributária (o IBS e a CBS "
        "passam a ser cobrados em janeiro de 2027).\n\n"
        f"Encontramos {len(corrigir)} produtos para corrigir: {' e '.join(partes)}.\n\n"
        + (f"Atenção: {n_reenv} desses produtos já tinham sido enviados antes, mas as notas mais recentes ainda saíram "
           "com o cadastro antigo (veja a coluna Observação).\n\n" if n_reenv else "") +
        "Segue a planilha com o que precisa mudar em cada produto, com o código correto e a base legal. Por favor, "
        "atualizem o cadastro no sistema de vocês (se preferirem, encaminhem a planilha ao suporte do sistema). "
        "Assim as próximas notas já saem certas.\n\n"
        "Qualquer dúvida, estamos à disposição.")
    return {"arquivo": out.name, "produtos": len(corrigir), "pendentes": len(pendentes), "mensagem": mensagem,
            "empresas": empresas, "ja_enviados": len(ja_enviados), "reenviados": n_reenv}
