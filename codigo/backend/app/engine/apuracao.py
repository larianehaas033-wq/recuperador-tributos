"""Apuração do PIS/COFINS refeita mês a mês, do jeito que a EFD-Contribuições deveria ter sido entregue (Lucro Real).

Parte dos arquivos do próprio cliente, guardados na importação: EFD-Contribuições, SPED Fiscal e ECD, com os produtos
das NFC-e/NF-e importadas da SEFAZ. Refaz débito e crédito pela lei e, na dúvida, pelo entendimento da Receita (o menor
risco para o cliente). O valor do mês é o que foi pago menos o que era devido. A mesma conta gera a EFD retificada.

Regras além da classificação do produto (monofásico, alíquota zero, tributado):
- ICMS fora do débito (STF, Tema 69) e do crédito (Lei 14.592/2023); IPI fora do crédito (IN RFB 2.121/2022, art. 170;
  STJ, Tema 1.373); compra com ICMS-ST dá crédito sobre o valor da mercadoria: só a parcela da ST fica fora (STJ, Tema 1.231),
  e ela já não está no valor do item;
- compra de pessoa física não dá crédito (Lei 10.833/2003, art. 3º, § 3º);
- devolução, perda e brinde de produto tributado devolvem o crédito da compra (Lei 10.833/2003, art. 3º, § 13);
- bonificação recebida em nota separada é receita tributada (Solução de Consulta Cosit 202/2021);
- receita financeira a 4,65% (Decreto 8.426/2015) e outras receitas a 9,25%, pela ECD, só no que a EFD não trouxe;
- aluguel só dá crédito quando é de imóvel ou máquina e quem recebe é empresa (Lei 10.833/2003, art. 3º, IV).
"""
from __future__ import annotations

import calendar
import copy
import os
import re
from collections import Counter, OrderedDict, defaultdict
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from .. import db
from .comum import norm

D = Decimal
Z = D(0)
Q = D("0.01")
AP, AC = D("0.0165"), D("0.076")
TOTAL = AP + AC
FIN_P, FIN_C = D("0.0065"), D("0.04")
FIM = "2026-03"   # de 04/2026 em diante vale a redução linear da LC 224/2025, que esta conta ainda não faz
BAIXA = {"5202", "5411", "6202", "6411", "5927", "5910", "6910"}
DEVOL_VENDA = {"1201", "1202", "1410", "1411", "2201", "2202", "2410", "2411"}
CST_T = {"MONOFASICO": "04", "ALIQ_ZERO": "06", "ST": "05", "": "01"}
# cigarro (2402.20.00): o fabricante recolhe o PIS/COFINS no lugar do varejista (Lei 9.532/1997, art. 53; Lei 11.196/2005,
# art. 62). Na revenda não há débito (CST 05) e a compra não dá crédito (Lei 10.833/2003, art. 3º, I, "a", e art. 1º, § 3º, III)
NCM_ST = ("24022000",)
# o que a conta não sabe refazer: o mês fica na análise antiga, com o motivo na tela
NAO_FAZ = {"A100": "serviços (A100)", "C180": "vendas consolidadas (C180)", "C190": "compras consolidadas (C190)",
           "C380": "nota modelo 2 (C380)", "C395": "nota modelo 2 (C395)", "C490": "cupom consolidado (C490)",
           "C600": "energia ou água vendida (C600)", "C860": "CF-e SAT (C860)", "C800": "CF-e SAT (C800)",
           "D200": "frete prestado (D200)", "D300": "passagens (D300)", "D600": "telecomunicação prestada (D600)",
           "F130": "crédito de imobilizado pela compra (F130)", "F150": "crédito de estoque de abertura (F150)",
           "F200": "atividade imobiliária (F200)", "F500": "regime de caixa (F500)", "F550": "regime de competência (F550)",
           "F600": "retenção na fonte (F600)", "F700": "deduções (F700)", "F800": "crédito de incorporação (F800)",
           "I100": "instituição financeira (I100)", "M300": "valor diferido (M300)", "M700": "valor diferido (M700)",
           "M350": "PIS sobre a folha (M350)", "1300": "retenção de meses anteriores (1300)"}


class NaoRefeito(Exception):
    """O mês tem algo que esta conta não sabe refazer; vale a análise antiga."""


def r2(v) -> Decimal:
    return v.quantize(Q, ROUND_HALF_UP)


def f(s) -> Decimal:
    try:
        return D((s or "0").strip().replace(",", ".") or "0")
    except ArithmeticError:
        return Z


def n(v) -> str:
    return (f"{r2(v):.2f}".rstrip("0").rstrip(".") or "0").replace(".", ",")


def _d(v) -> Decimal:
    return D(str(v or 0))


def ler(caminho) -> list[list[str]]:
    out = []
    with open(caminho, encoding="latin-1", newline="") as g:
        for linha in g:
            linha = linha.rstrip("\r\n")
            if not linha.startswith("|"):
                break
            out.append(linha.split("|"))
            if linha.startswith("|9999|"):
                break
    return out


def digito_recibo(h: str) -> str:
    """Número do recibo da EFD = 40 caracteres do nome do arquivo baixado da Receita + dígito (módulo 11)."""
    dv = (-sum(int(c, 16) * (i + 2) for i, c in enumerate(h[::-1]))) % 11
    return h + (str(dv) if dv < 10 else "0")


# código da tabela 4.3.10 (monofásico) e 4.3.13 (alíquota zero) que vai no M410/M810
NAT_FIXA = {"MONO_COMBUSTIVEIS": "001", "MONO_ALCOOL": "001", "MONO_ALCOOL_EX": "001", "MONO_FARMA": "002",
            "MONO_PERFUMARIA": "002", "MONO_BARRA_NAO_SABAO": "002",
            "ZERO_SABONETE_BARRA": "128", "ZERO_HIGIENE_BUCAL": "129", "ZERO_BEBIDAS_FRIAS_2202_99": "918",
            "ZERO_BEBIDAS_CONCENTRADO": "918", "ZERO_MILHO_FLOCOS": "108", "ZERO_PAO_PREMISTURA": "115",
            "ZERO_LEITE": "110", "ZERO_LACTEOS": "110", "ZERO_COMPOSTO_LACTEO": "110", "ZERO_FORMULAS_INFANTIS": "110",
            "ZERO_FORMULAS_INFANTIS_OUTRAS": "110", "ZERO_ADUBOS": "101", "ZERO_LIVROS": "903"}
NAT_NCM = (("1101", "113"), ("1001", "114"), ("1902", "119"), ("110220", "108"), ("110313", "108"), ("110419", "108"),
           ("0713", "105"), ("1006", "105"), ("1106", "105"), ("0901", "123"), ("2101", "123"), ("1701", "124"),
           ("0405", "126"), ("1517", "127"), ("4818", "130"), ("150", "125"), ("151", "125"))


def suspeito(ncm, desc) -> bool:
    """Nome que não combina com o NCM isento (açaí com xarope e sorbet como fruta, sabão como perfumaria): fica tributado."""
    d, m = re.sub(r"^\d+-", "", norm(desc or "")), ncm or ""
    return bool((m[:2] == "08" and re.search(r"SORBET|SORVET|PICOLE|ACAI", d) and "POLPA" not in d)
                or (m[:2] == "33" and d.startswith("SABAO ")))


class _Mes:
    """Acumulado do mês: débito por CST, venda sem imposto por código, crédito por natureza e o porquê das diferenças."""

    def __init__(self):
        self.deb = defaultdict(lambda: [Z, Z])
        self.nt = Counter()
        self.cred = Counter()
        self.trib = self.ntot = self.st = Z
        self.motivos = Counter()
        self.avisos: list[str] = []
        self.sem_item = Z

    def venda(self, cst, bruto, base, conta, nat=None, receita=True):
        """bruto: o VL_ITEM / VL_OPR que vai no arquivo (o PVA soma esses campos no M210 e no M400/M800)."""
        if cst in ("01", "02"):
            self.deb[cst][0] += bruto
            self.deb[cst][1] += base
            if receita:
                self.trib += bruto
        else:
            if cst == "05":   # substituição tributária: vai no M210/M610 código 31 (sem valor), não no M400/M800
                self.st += bruto
            else:
                self.nt[(cst, nat or "999", conta)] += bruto
            if receita:
                self.ntot += bruto


class Apurador:
    """Uma empresa, todos os meses. `arquivos`: {"contrib"|"fiscal": {AAAA-MM: (caminho, nome)}, "ecd": [caminho]}."""

    PREPARADO = ("fatos", "aluguel", "plano", "conta_receita", "anos_ecd", "meses_ecd", "_tipo", "contas500", "part_consumidor",
                 "ajuste_aluguel", "ct_venda", "ct_venda_st", "ct_compra", "ct_devol", "ct_outras", "meses", "fin_falta", "cupom_falta")

    def __init__(self, base, arquivos, itens, canceladas, pagos, pago_ecd=None, aluguel=None, revisoes=None, pronto=None):
        """pronto: o que já foi lido de todas as EFD e da ECD numa chamada anterior (os mesmos arquivos): não lê de novo."""
        from ..parsers.ecd_fatos import ler_fatos
        self.base, self.arq, self.X, self.canc, self.pagos = base, arquivos, itens, canceladas, pagos
        self.pago_ecd, self.aluguel_resposta, self.revisoes = pago_ecd or {}, aluguel, revisoes or {}
        self.ecd_bruto: dict = {}   # (mês, tributo): (débito, crédito) da contabilidade
        self.vendas = (base.cfops("saida_revenda") | base.cfops("saida_producao")) - {"5929", "6929"}
        cc = base.cfops("entrada_revenda") | base.cfops("entrada_credito")
        self.compras = cc | {"2" + k[1:] for k in cc}
        self._lidos: dict = {}
        if pronto:
            for k, v in copy.deepcopy(pronto).items():
                setattr(self, k, v)
            return
        self.fatos = {k: {} for k in ("financeira", "outras", "receita", "energia")}
        self.aluguel, self.plano, self.conta_receita, self.anos_ecd = defaultdict(list), {}, "", set()
        for caminho in arquivos.get("ecd", []):
            x = ler_fatos(Path(caminho))
            for k in self.fatos:
                self.fatos[k].update(x[k])
            for a in x["aluguel"]:
                self.aluguel[a["periodo"]].append(a)
            self.plano.update(x["contas"])
            self.conta_receita = self.conta_receita or x["conta_receita"]
        self.meses_ecd = set(self.fatos["receita"])
        self._tipo: dict = {}
        self._preparar()

    def preparado(self) -> dict:
        return copy.deepcopy({k: getattr(self, k) for k in self.PREPARADO})

    # ------------------------------------------------------------------ leitura
    def _contrib(self, per):
        return ler(self.arq["contrib"][per][0]) if per in self.arq["contrib"] else None

    def _preparar(self):
        """Uma passada em todas as EFD: contas contábeis e participante que o cliente usa e o valor do ajuste de aluguel."""
        usos = {k: Counter() for k in ("venda", "venda_st", "compra", "devol", "consumidor")}
        self.contas500, self.part_consumidor, self.ajuste_aluguel = {}, None, set()
        declarada: dict = defaultdict(lambda: Z)   # receita financeira que a EFD de cada mês já traz (F100 ou ajuste)
        for per in sorted(self.arq["contrib"]):
            ind = mod = ""
            for p in self._contrib(per):
                r = p[1]
                if r == "C100":
                    ind, mod = p[2], p[5]
                    if mod == "65" and p[4]:
                        usos["consumidor"][p[4]] += 1
                elif r == "C170" and len(p) > 37 and p[37]:
                    if ind == "0" and p[11] in self.compras:
                        usos["compra"][p[37]] += 1
                    elif ind == "0" and p[11] in DEVOL_VENDA:
                        usos["devol"][p[37]] += 1
                    elif ind == "1" and p[11] in self.vendas:
                        usos["venda_st" if p[11][1:] in ("405", "403") else "venda"][p[37]] += 1
                elif r == "C175" and p[17]:
                    usos["venda_st" if p[2][1:] in ("405", "403") else "venda"][p[17]] += 1
                elif r == "C481" and p[10]:
                    usos["venda"][p[10]] += 1
                elif r == "0500":
                    self.contas500.setdefault(p[6], p)
                elif r == "F100" and p[2] != "0" and p[7] == "02":
                    declarada[per] += f(p[8])
                elif r == "M620" and "FINANC" in norm(p[6]):
                    declarada[per] += f(p[3]) / FIN_C * (1 if p[2] == "1" else -1)
                elif r in ("M110", "M510") and "ALUGUE" in norm(p[6]):
                    self.ajuste_aluguel.add((r, f(p[3])))
        moda = lambda c, pad="": c.most_common(1)[0][0] if c else pad  # noqa: E731
        self.ct_venda = moda(usos["venda"], self.conta_receita)
        self.ct_venda_st = moda(usos["venda_st"], self.ct_venda)
        self.ct_compra = moda(usos["compra"], self.ct_venda)
        self.ct_devol = moda(usos["devol"], self.ct_compra)
        self.ct_outras = next((c for x in self.fatos["outras"].values() for _, c, _ in x), self.ct_venda)
        cod = moda(usos["consumidor"])
        if cod:
            for per in sorted(self.arq["contrib"]):
                p = next((p for p in self._contrib(per) if p[1] == "0150" and p[2] == cod), None)
                if p:
                    self.part_consumidor = p
                    break
        self.meses = sorted(set(self.arq["contrib"]) | set(self.arq["fiscal"]))
        self._financeira_faltando(declarada)
        self._cupons_faltando()

    def _financeira_faltando(self, declarada):
        """Receita financeira da ECD menos a que a EFD trouxe. Se o que sobra num mês é a receita exata de um dos três
        anteriores, ela foi declarada com atraso e não é cobrada de novo."""
        falta = {m: [[r2(D(str(v))), c, nome] for v, c, nome in sorted(x, reverse=True)]
                 for m, x in self.fatos["financeira"].items()}

        def cobre(m, valor):
            for x in falta.get(m, []):
                usa = min(valor, x[0])
                x[0], valor = x[0] - usa, valor - usa
            return valor

        for m in sorted(declarada):
            sobra, q = cobre(m, declarada[m]), m
            for _ in range(3):
                q = f"{int(q[:4]) - (q[5:] == '01')}-{12 if q[5:] == '01' else int(q[5:]) - 1:02d}"
                total = sum((x[0] for x in falta.get(q, [])), Z)
                if total > 0 and abs(sobra - total) <= 1:
                    cobre(q, sobra)
                    break
        self.fin_falta = {m: [(r2(v), c, nome) for v, c, nome in x if v > (1 if m in declarada else 0)] for m, x in falta.items()}

    def _cupons_faltando(self):
        """Redução Z que falta: o contador (CRZ) pula ou o totalizador geral (GT) anda sem venda entre duas reduções."""
        ecf = defaultdict(list)
        fontes = [self.arq["fiscal"][m][0] for m in sorted(self.arq["fiscal"])]
        fontes += [c[0] for k in ("cupons", "cupons_fiscal") for _, c in sorted(self.arq.get(k, {}).items())]   # reduções Z do arquivo do sistema da empresa
        for caminho in fontes:
            fab = None
            for p in ler(caminho):
                if p[1] == "C400":
                    fab = p[4]
                elif p[1] == "C405" and fab and len(p[2]) == 8:
                    ecf[fab].append((f"{p[2][4:]}-{p[2][2:4]}-{p[2][:2]}", int(p[4] or 0), f(p[6]), f(p[7]), p[3]))
        self.cupom_falta = {}
        for zs in ecf.values():
            zs.sort()
            for a, b in zip(zs, zs[1:]):
                falta = b[2] - b[3] - a[2]
                if a[4] != b[4] or falta <= 1 or b[1] <= a[1] + 1:   # reinício do contador ou nada faltando
                    continue
                meses, m = [], a[0][:7]
                while m <= b[0][:7]:
                    if a[0][:7] == b[0][:7] or m not in (a[0][:7], b[0][:7]):
                        meses.append(m)
                    m = f"{int(m[:4]) + (m[5:] == '12')}-{1 if m[5:] == '12' else int(m[5:]) + 1:02d}"
                for m in meses or [a[0][:7], b[0][:7]]:
                    self.cupom_falta[m] = self.cupom_falta.get(m, Z) + falta

    # ------------------------------------------------------------------ produto
    def tipo(self, per, ncm, desc, cst="") -> str:
        from .runner import _isento
        if suspeito(ncm, desc):
            return ""
        if (ncm or "").startswith(NCM_ST):
            return "ST"
        k = (per, ncm, desc)
        if k not in self._tipo:
            t = _isento(self.base, dict(periodo=per, data=per + "-15", ncm=ncm, descricao=desc, cod_item="", cst_pis=cst)) or ""
            tese = {"MONOFASICO": "PISCOF_MONO_SAIDA", "ALIQ_ZERO": "PISCOF_ALIQ_ZERO_SAIDA"}.get(t)
            if tese and self.revisoes.get((ncm or "", tese)) == "DESCARTADO":
                t = ""   # a contadora descartou esse NCM na revisão: fica tributado
            self._tipo[k] = t
        return self._tipo[k]

    def nat(self, per, ncm, desc, t) -> str:
        r = self.base.classificar(ncm, per + "-15", t, desc)
        c, m = r.codigo if r else "", ncm or ""
        if c in NAT_FIXA:
            return NAT_FIXA[c]
        if t == "MONOFASICO":
            return "003"
        if c == "ZERO_BEBIDAS_FRIAS":
            return "914" if m == "22011000" else "918"
        if c == "ZERO_HORTIFRUTI_OVOS":
            return "117" if m[:4] == "0407" else "116"
        if c == "ZERO_QUEIJOS":
            return "120" if "REINO" in norm(desc or "") else "111"
        if c == "ZERO_CARNES_PEIXES":
            return "122" if m[:4] in ("0302", "0303", "0304") else "121"
        if c == "ZERO_DEFENSIVOS_SEMENTES":
            return "102" if m[:4] == "3808" else "103"
        if c == "ZERO_ORTOPEDICOS":
            return "301" if m[:4] == "8713" else "302" if m[:6] == "902110" else "303"
        return next((v for p, v in NAT_NCM if m.startswith(p)), "999")

    # ------------------------------------------------------------------ linhas
    def _c175(self, per, itens, ap):
        """NFC-e pelos produtos: uma linha por CFOP, CST e conta."""
        g = OrderedDict()
        for i in itens:
            cf = i["cfop"] or "5102"
            t = self.tipo(per, i["ncm"], i["descricao"], i["cst_pis"])
            v, d, ic = _d(i["vl_item"]), _d(i["vl_desc"]), _d(i["vl_icms"])
            ct = self.ct_venda_st if cf in ("5405", "5403") else self.ct_venda
            a = g.setdefault((cf, CST_T[t], ct), [Z, Z, Z])
            a[0] += v
            a[1] += d + ic
            a[2] += v
            if t:
                ap.venda(CST_T[t], v, Z, ct, self.nat(per, i["ncm"], i["descricao"], t))
                if i["cst_pis"] == "01":
                    ap.motivos["Venda isenta que foi tributada"] -= (v - d - ic) * TOTAL
            elif i["cst_pis"] in ("04", "06"):
                ap.motivos["Venda sem imposto de produto que a lei tributa"] += (v - d - ic) * TOTAL
        linhas, tp, tc = [], Z, Z
        for (cf, cst, ct), (v, d, bruto) in g.items():
            b, v = r2(v - d), r2(v)
            taxa = cst == "01"
            p, c = (r2(b * AP), r2(b * AC)) if taxa else (Z, Z)
            if taxa:
                tp, tc = tp + p, tc + c
                ap.venda("01", v, b, ct)
            linhas.append(["", "C175", cf, n(v), n(v - b), cst, n(b), "1,65" if taxa else "0", "", "", n(p), cst, n(b),
                           "7,6" if taxa else "0", "", "", n(c), ct, "", ""])
        return linhas, tp, tc

    def _nfce(self, per, h, declaradas, ap, faltantes=None):
        """Linhas da NFC-e. Sem os produtos: fica o que a EFD declarou ou, se nem isso há, vai tributada (menor risco)."""
        itens = self.X.get(h[9])
        if not itens and declaradas:
            ap.sem_item += f(h[12])
            for z in declaradas:
                if z[1] == "C175":
                    ap.venda(z[5], f(z[3]), f(z[6]), z[17] or self.ct_venda)
            return declaradas, f(h[26]), f(h[27])
        itens = itens or []
        mot0 = Counter(ap.motivos)
        ls, tp, tc = self._c175(per, itens, ap)
        tot = sum((_d(i["vl_item"]) - _d(i["vl_desc"]) + _d(i["vl_outro"]) for i in itens), Z)
        dif = f(h[12]) - tot
        if declaradas:
            # o porquê da NFC-e é a diferença para o que a EFD declarou nela, não para o XML (a EFD pode ter
            # tributado tudo): troca os motivos item a item pela diferença da nota
            decl = sum((f(z[10]) + f(z[16]) for z in declaradas if z[1] == "C175"), Z)
            ap.motivos = mot0
            somou = faltantes and dif > D("0.02") and any(abs(dif - x) <= D("0.05") for x in faltantes)
            if somou and f(h[12]):
                # o total desta nota trazia outras NFC-e somadas: o imposto delas foi declarado aqui e elas entram
                # uma a uma como "venda que a EFD deixou de fora". A parte delas sai daqui e desconta lá.
                parte = r2(decl * dif / f(h[12]))
                decl -= parte
                ap.motivos["Venda que a EFD deixou de fora (está no SPED Fiscal)"] -= parte
        else:
            decl = None

        def porque(ls, extra=Z):   # o que vai no arquivo, já arredondado, menos o que a EFD declarou na nota
            if decl is not None:
                novo = sum((f(z[10]) + f(z[16]) for z in ls if z[1] == "C175"), Z)
                ap.motivos["NFC-e: imposto da EFD acima do certo (produto sem imposto tributado ou ICMS na base)"] += novo - extra - decl
                if extra:
                    ap.motivos["NFC-e: parte do valor sem produto no XML, tributada (menor risco)"] += extra
            return ls
        if dif <= D("0.02"):
            return porque(ls), tp, tc
        icms = sum((_d(i["vl_icms"]) for i in itens), Z)
        if faltantes and itens and any(abs(dif - x) <= D("0.05") for x in faltantes):
            # o total desta nota somou outras NFC-e que ficaram fora da EFD e agora entram uma a uma
            h[12] = h[16] = n(tot)
            h[21], h[22] = n(sum((_d(i["vl_bc_icms"]) for i in itens), Z)), n(icms)
            ap.avisos.append(f"NFC-e {h[8]}: o total trazia outras notas somadas ({n(dif)}); corrigido.")
            return porque(ls), tp, tc
        ic = min(max(f(h[22]) - icms, Z), dif)
        b = r2(dif - ic)
        p, c = r2(b * AP), r2(b * AC)
        ls.append(["", "C175", "5102", n(dif), n(dif - b), "01", n(b), "1,65", "", "", n(p), "01", n(b), "7,6", "", "",
                   n(c), self.ct_venda, "", ""])
        ap.venda("01", dif, b, self.ct_venda)
        ap.sem_item += dif
        return porque(ls, p + c), tp + p, tc + c

    def _c170(self, per, p, desc, ncm, entrada, ap, pf=False):
        """Reclassifica a linha do produto (C170) e soma no mês. pf: fornecedor pessoa física ou nota própria de entrada."""
        cf, cst, icst = p[11], p[25], p[10][-2:]
        v, d, ic = f(p[7]), f(p[8]), f(p[15])
        t = self.tipo(per, ncm, desc, cst)
        base = max(v - d - ic, Z)
        conta = p[37] or (self.ct_devol if cf in DEVOL_VENDA else self.ct_compra if entrada else self.ct_venda_st if cf in ("5405", "5403") else self.ct_venda)
        antes = f(p[30]) + f(p[36])

        def poe(cst, b=Z, taxa=False):
            pi, co = (r2(b * AP), r2(b * AC)) if taxa else (Z, Z)
            p[25] = p[31] = cst
            p[26] = p[32] = n(b)
            p[27], p[33] = ("1,65", "7,6") if taxa else ("0", "0")
            p[28] = p[29] = p[34] = p[35] = ""
            p[30], p[36], p[37] = n(pi), n(co), conta

        porque = None
        ja0 = sum(ap.motivos.values(), Z)   # para saber, no fim, quanto da mudança desta linha ficou sem motivo
        if entrada:
            if cf in self.compras or cf in DEVOL_VENDA:
                if t:
                    poe("75" if t == "ST" else "70" if t == "MONOFASICO" else "73", base)
                    porque = "Crédito de compra que a lei não permite (monofásico, alíquota zero ou cigarro)"
                elif cf in self.compras and pf:
                    poe("98")
                    porque = "Crédito de compra de pessoa física"
                else:
                    bc, ja = f(p[13]), Z
                    if cf in self.compras and icst == "00" and Z < bc < v - d:   # IPI dentro do valor do item
                        ja += (v - d - bc) * TOTAL
                        ap.motivos["IPI tirado do crédito"] += (v - d - bc) * TOTAL
                        base = max(bc - ic, Z)
                    if cf in self.compras and ic == 0 and icst in ("00", "20", "10", "30", "70"):  # ICMS não escriturado: pela alíquota (ou 12%)
                        al = f(p[14]) or D(12)
                        ja += base * al / 100 * TOTAL
                        ap.motivos["ICMS que faltava tirar do crédito"] += base * al / 100 * TOTAL
                        base = base * (100 - al) / 100
                    poe("50", base, True)
                    # o que sobra da diferença para o crédito que a EFD tomou neste item
                    resto = antes - (f(p[30]) + f(p[36])) - ja
                    if not antes and resto:
                        ap.motivos["Crédito de compra que o cliente tinha e não tomou"] += resto
                    elif resto > 0:
                        ap.motivos["ICMS tirado da base do crédito (Lei 14.592/2023)"] += resto
                    elif resto < 0:
                        ap.motivos["Crédito de compra tomado a menos na EFD"] += resto
                    ap.cred["12" if cf in DEVOL_VENDA else "02" if cf[1:] in ("101", "401") else "01"] += r2(base)
            elif cst in ("50", "51", "52", "53", "54", "55", "56"):
                raise NaoRefeito(f"crédito em CFOP {cf}, que esta conta não refaz")
            elif cst != "98":
                poe("98")
                porque = "Crédito em entrada que não dá direito (uso e consumo, bonificação, outras entradas)"
        elif cf in self.vendas:
            if t:
                poe(CST_T[t], base)
                if antes:
                    ap.motivos["Venda isenta que foi tributada"] -= antes
            else:
                poe("01", base, True)
                if not antes and base:
                    ap.motivos["Venda sem imposto de produto que a lei tributa"] += base * TOTAL
                elif antes:   # já era tributada: a diferença é o ICMS que sai da base (Tema 69) ou centavos
                    ap.motivos["Venda com ICMS na base do PIS/COFINS (Tema 69 do STF)"] += (f(p[30]) + f(p[36])) - antes
        elif t:
            poe("49")
        elif cf in BAIXA:
            if cst != "01":
                ap.motivos["Devolução, perda ou brinde: crédito a devolver"] += base * TOTAL
            poe("01", base, True)
        elif cst != "01":
            poe("49")
        c = p[25]
        if not entrada:
            resto = (f(p[30]) + f(p[36])) - antes - (sum(ap.motivos.values(), Z) - ja0)
            if abs(resto) >= D("0.005"):
                ap.motivos["Venda com ICMS na base do PIS/COFINS (Tema 69 do STF)" if cf in self.vendas else
                           "Devolução, perda ou brinde: imposto refeito (produto sem imposto ou ICMS fora da base)" if cf in BAIXA else
                           "Saída que não é venda: imposto refeito"] += resto
            if c == "01":
                ap.venda("01", v, f(p[26]), conta, receita=cf in self.vendas)
            elif c in ("04", "05", "06", "08"):
                ap.venda(c, v, Z, conta, self.nat(per, ncm, desc, t) if t else "999", receita=cf in self.vendas)
        elif porque and antes:
            ap.motivos[porque] += antes
        return p

    # ------------------------------------------------------------------ o mês
    def mes(self, per: str, linhas: bool = False) -> dict:
        if per > FIM:
            raise NaoRefeito("mês com a redução linear da LC 224/2025")
        if per not in self.arq["fiscal"]:
            raise NaoRefeito("falta o SPED Fiscal do mês")
        ap = _Mes()
        S = ler(self.arq["fiscal"][per][0])
        E, proprio = self._contrib(per), True
        if E is None:
            perto = sorted(self.arq["contrib"], key=lambda m: abs((int(m[:4]) - int(per[:4])) * 12 + int(m[5:]) - int(per[5:])))
            if not perto:
                raise NaoRefeito("falta a EFD-Contribuições")
            E = [p for p in self._contrib(perto[0]) if p[1] in ("0000", "0001", "0100", "0110", "0140", "0500")]
            proprio = False
        nome = self.arq["contrib"][per][1] if proprio else ""
        self._conferir_registros(E)
        prod_s = {p[2]: p for p in S if p[1] == "0200"}
        prod_e = {p[2]: p for p in E if p[1] == "0200"}
        pf = {p[2] for p in S + E if p[1] == "0150" and not p[5]}
        tem_venda = any((p[1] == "C100" and p[2] == "1" and p[6] == "00") or p[1] == "C405" for p in E)
        ctx = dict(per=per, ap=ap, S=S, prod=prod_s, pf=pf, visto=set(), docs=[], novos={}, faltantes=[],
                   usados=dict(part=set(), un=set(), item=set(), nat=set()))
        ecf, outros_c, bloco_d = [], [], []
        if not any(p[1] in ("C100", "C405") for p in E):
            self._do_fiscal(ctx, lambda p: True)
            ecf = self._cupons_do_fiscal(ctx)
            ap.avisos.append("A EFD-Contribuições veio sem movimento ou não foi entregue: o mês foi montado pelo SPED "
                             "Fiscal e pelas notas da SEFAZ." if proprio else
                             "Não há EFD-Contribuições deste mês: ele foi montado pelo SPED Fiscal e pelas notas da SEFAZ.")
        else:
            ecf, outros_c, bloco_d = self._da_contrib(ctx, E, prod_e, tem_venda)
        icms_reg = Z
        if not any(p[1] == "C405" for p in ecf) and not any(p[1] == "C405" for p in S):
            if per in self.arq.get("cupons_fiscal", {}):   # SPED Fiscal do sistema da empresa: itens com o totalizador
                C = ler(self.arq["cupons_fiscal"][per][0])
                mot0, deb0 = Counter(ap.motivos), ap.deb["01"][1]
                ctx2 = dict(ctx, S=C, prod={**{p[2]: p for p in C if p[1] == "0200"}, **ctx["prod"]})
                ecf = list(ecf) + self._cupons_do_fiscal(ctx2)
                for p in C:
                    if p[1] == "0200" and p[2] in ctx["usados"]["item"] and p[2] not in prod_s:
                        ctx["novos"].setdefault(p[2], p[:13] + [""])
                ap.motivos = mot0
                ap.motivos["Cupons do ECF que faltavam (vieram do arquivo do sistema da empresa)"] += (ap.deb["01"][1] - deb0) * TOTAL
                icms_reg = sum((f(p[7]) for p in C if p[1] == "C490"), Z)
                z = sum((f(p[7]) for p in C if p[1] == "C405"), Z)
                ap.avisos.append(f"{sum(1 for p in C if p[1] == 'C405')} reduções Z ({n(z)}) faltavam no SPED Fiscal transmitido e na EFD: "
                                 f"vieram do SPED Fiscal gerado pelo sistema da empresa. ICMS desses cupons a regularizar na SEFAZ: {n(icms_reg)}.")
            elif per in self.arq.get("cupons", {}):
                ecf = list(ecf) + self._cupons_do_complemento(ctx)
        F, extras = self._bloco_f(ctx, E)
        ajustes = self._ajustes(per, E, ap)
        M, res, blocos1 = self._bloco_m(ap, ajustes, per)
        # soma do imposto nota a nota (da EFD original e da refeita), para separar o arredondamento do bloco M
        notas_d, notas_c = somar_notas(E) if proprio else (Z, Z)
        novo_regs = [x for d in ctx["docs"] for x in [d[0]] + d[1]] + list(ecf) + list(outros_c) + list(bloco_d) + list(F) + list(M)
        novas = somar_notas(novo_regs)
        pago, fonte, decl = {}, {}, {}
        for trib, reg in (("PIS", "M200"), ("COFINS", "M600")):
            # débito e crédito que formaram o valor declarado: da EFD ou, se ela veio zerada, da contabilidade
            m = next((p for p in E if p[1] == reg), None) if proprio else None
            deb, cred = (f(m[2]), f(m[3]) + f(m[4])) if m else (Z, Z)
            decl[trib] = (deb, cred) if deb else self.ecd_bruto.get((per, trib), (Z, Z))
            # crédito que a EFD tinha no mês (M100/M500, disponível) e o valor que ela mandou recolher (campo 13)
            disp = sum((f(p[12]) for p in E if p[1] == ("M100" if trib == "PIS" else "M500")), Z) if proprio and deb else decl[trib][1]
            rec = f(m[13]) if m and deb else max(decl[trib][0] - decl[trib][1], Z)
            decl[trib] = decl[trib] + (max(disp, decl[trib][1]), rec)
            if (per, trib) in self.pagos:
                pago[trib], fonte[trib] = D(str(self.pagos[(per, trib)])), "DARF"
            else:
                valor = next((f(p[13]) for p in E if p[1] == reg), Z) if proprio else Z
                pela_ecd = self.pago_ecd.get((per, trib))
                if valor or not pela_ecd:
                    pago[trib], fonte[trib] = valor, "EFD"
                else:
                    pago[trib], fonte[trib] = r2(D(str(pela_ecd))), "ECD"
        out = dict(periodo=per, pago={t: pago[t] for t in pago}, fonte_pago=fonte, devido={t: res[t]["devido"] for t in res},
                   debito={t: res[t]["debito"] for t in res}, credito={t: res[t]["credito"] for t in res},
                   sobra={t: res[t]["sobra"] for t in res}, recuperar={t: pago[t] - res[t]["devido"] for t in res},
                   vendas=ap.trib + ap.ntot - extras, refeita=not proprio or not tem_venda,
                   declarado=decl, notas_efd=(notas_d, notas_c) if proprio and any(v[0] for v in decl.values()) else None,
                   notas_novas=novas,
                   motivos={k: r2(v) for k, v in ap.motivos.items() if abs(v) >= D("0.01")}, avisos=ap.avisos,
                   icms_regularizar=icms_reg)
        self._situacao(out, ap, S, E)
        if linhas:
            out["linhas"] = self._arquivo(ctx, E, proprio, nome, ecf, outros_c, bloco_d, F, M, blocos1)
            sem_base_st(out["linhas"])
        return out

    def _conferir_registros(self, E):
        ruim = {p[1] for p in E} & set(NAO_FAZ)
        if ruim:
            raise NaoRefeito("a EFD tem " + ", ".join(NAO_FAZ[r] for r in sorted(ruim)))
        for p in E:
            if p[1] in ("M200", "M600") and f(p[4]) > 0:
                raise NaoRefeito("a EFD usa crédito guardado de meses anteriores")
            if p[1] in ("M200", "M600") and (f(p[9]) > 0 or f(p[6]) > 0 or f(p[7]) > 0 or f(p[10]) > 0 or f(p[11]) > 0):
                raise NaoRefeito("a EFD tem retenção na fonte, dedução ou parte cumulativa")
        if len({p[2] for p in E if p[1] in ("A010", "C010", "D010", "F010")}) > 1:
            raise NaoRefeito("a EFD tem mais de um estabelecimento")

    def _do_fiscal(self, ctx, quer):
        """Documentos do SPED Fiscal (C100 + C170/C190) que faltam na EFD-Contribuições."""
        per, ap, S, prod, usados = ctx["per"], ctx["ap"], ctx["S"], ctx["prod"], ctx["usados"]
        i = 0
        while i < len(S):
            p = S[i]
            if p[1] != "C100":
                i += 1
                continue
            j, c7, c19 = i + 1, [], []
            while j < len(S) and S[j][1][:2] == "C1" and S[j][1] != "C100":
                if S[j][1] == "C170":
                    c7.append(S[j])
                elif S[j][1] == "C190":
                    c19.append(S[j])
                j += 1
            i = j
            if not quer(p):
                continue
            ch, ent = p[9], p[2] == "0"
            if ch and ent:
                if ch in ctx["visto"]:
                    ap.avisos.append(f"Nota {p[8]} estava lançada duas vezes: entrou uma só.")
                    continue
                ctx["visto"].add(ch)
            if p[6] in ("02", "03", "04", "05") or ch in self.canc:
                sit = p[6] if p[6] in ("02", "03", "04", "05") else "02"
                ctx["docs"].append([["", "C100", p[2], p[3], "", p[5], sit, p[7], p[8], ch] + [""] * 21, []])
                continue
            h, ls = (p + [""] * 31)[:30] + [""], []
            for k in range(22, 30):
                h[k] = h[k] or "0"
            if p[5] == "65":
                ls, tp, tc = self._nfce(per, h, [], ap)
                h[4] = self.part_consumidor[2] if self.part_consumidor else ""
                h[26], h[27] = n(tp), n(tc)
                if h[4]:
                    usados["part"].add(h[4])
                ctx["docs"].append([h, ls])
                continue
            if c7:
                for q in c7:
                    it = prod.get(q[3], [""] * 13)
                    q = self._c170(per, (q + [""] * 39)[:38] + [""], it[3] or q[4], it[8], ent, ap, p[4] in ctx["pf"] or (ent and p[3] == "0"))
                    ls.append(q)
                    usados["item"].add(q[3])
                    usados["un"].add(q[6])
                    usados["nat"].add(q[12])
            elif self.X.get(ch):
                ls = self._linhas_da_sefaz(ctx, ch, ent)
            elif p[6] != "08" or c19:
                ls = self._linhas_do_resumo(ctx, p, c19, ent)
            if not ls:
                continue
            h[26] = n(sum((f(q[30]) for q in ls), Z))
            h[27] = n(sum((f(q[36]) for q in ls), Z))
            usados["part"].add(h[4])
            ctx["docs"].append([h, ls])

    def _linhas_da_sefaz(self, ctx, ch, ent):
        ls = []
        for k, x in enumerate(self.X[ch], 1):
            un = x["unidade"] or "UN"
            z = lambda c: n(_d(x[c]))  # noqa: E731,B023
            cf = x["cfop"] or ""
            if ent and cf[:1] in ("5", "6"):
                cf = {"5": "1", "6": "2"}[cf[0]] + cf[1:]
            q = ["", "C170", str(k), x["cod_item"], "", n(_d(x["qtd"] or 1)), un, z("vl_item"), z("vl_desc"), "0",
                 x["cst_icms"] or "", cf, "", z("vl_bc_icms"), z("aliq_icms"), z("vl_icms"), "0", "0", "0", "", "", "", "0",
                 "0", z("vl_ipi"), x["cst_pis"] or "", "0", "0", "", "", "0", x["cst_cofins"] or "", "0", "0", "", "", "0", "", ""]
            q = self._c170(ctx["per"], q, x["descricao"], x["ncm"], ent, ctx["ap"])
            ls.append(q)
            if q[3] not in ctx["prod"]:
                ctx["novos"][q[3]] = ["", "0200", q[3], x["descricao"], "", "", un, "00", x["ncm"] or "", "", (x["ncm"] or "")[:2], "", "0", ""]
            ctx["usados"]["item"].add(q[3])
            ctx["usados"]["un"].add(un)
        return ls

    def _linhas_do_resumo(self, ctx, p, c19, ent):
        """Nota própria sem os produtos: uma linha por CFOP e alíquota do C190, tributada quando é venda."""
        ls, ap = [], ctx["ap"]
        for k, z in enumerate(c19, 1):
            if f(z[5]) == 0:
                continue
            cf = z[3]
            taxa = not ent and (cf in self.vendas or (cf in BAIXA and f(z[7]) > 0))
            cst = "01" if taxa else "98" if ent else "49"
            b = max(f(z[5]) - f(z[7]) - f(z[9]), Z)
            ct = self.ct_devol if cf in DEVOL_VENDA else self.ct_compra if ent or cf in BAIXA else self.ct_venda
            ls.append(["", "C170", str(k), "NFESEMITEM", "", "1", "UN", z[5], "0", "1", z[2], cf, "", z[6], z[4], z[7], z[8],
                       "0", z[9], "", "", "", "0", "0", z[11] or "0", cst, n(b) if taxa else "0", "1,65" if taxa else "0", "", "",
                       n(b * AP) if taxa else "0", cst, n(b) if taxa else "0", "7,6" if taxa else "0", "", "",
                       n(b * AC) if taxa else "0", ct, ""])
            if taxa:
                ap.venda("01", f(z[5]), r2(b), ct, receita=cf in self.vendas)
                if cf in self.vendas:
                    ap.sem_item += f(z[5])
            ctx["novos"]["NFESEMITEM"] = ["", "0200", "NFESEMITEM", "MERCADORIAS DE NF-E SEM DETALHE DE ITEM", "", "", "UN", "00", "", "", "", "", "0", ""]
            ctx["usados"]["item"].add("NFESEMITEM")
            ctx["usados"]["un"].add("UN")
        return ls

    def _cupons_do_complemento(self, ctx):
        """Reduções Z que faltam no SPED Fiscal e na EFD do mês, tiradas do arquivo gerado pelo sistema da empresa
        (sem assinatura): só os C400/C405 e os itens (C481). O resto do mês continua o da EFD transmitida.
        O ICMS de cada produto sai do totalizador do mesmo produto nos meses vizinhos; sem ele, fica na base (menor risco)."""
        per, ap = ctx["per"], ctx["ap"]
        C = ler(self.arq["cupons"][per][0])
        prod = {**{p[2]: p for p in C if p[1] == "0200"}, **ctx["prod"]}
        aliq, vizinho = {}, []
        for m in self.meses:
            if m != per and m in self.arq["fiscal"] and abs((int(m[:4]) - int(per[:4])) * 12 + int(m[5:]) - int(per[5:])) <= 2:
                vizinho.append(m)
        for m in vizinho:
            tot = ""
            for p in ler(self.arq["fiscal"][m][0]):
                if p[1] == "C420":
                    tot = p[2]
                elif p[1] == "C425":
                    aliq.setdefault(p[2], D(tot[-4:]) / 10000 if "T" in tot and tot[-4:].isdigit() else Z)
        mot0, deb0, out, agg = Counter(ap.motivos), ap.deb["01"][1], [], None
        blocos = []
        for p in C:
            if p[1] == "C400":
                blocos.append([p[:], None])
            elif p[1] == "C405":
                agg = OrderedDict()
                blocos.append([p[:], agg])
            elif p[1] == "C481" and agg is not None:
                it = prod.get(p[9], [""] * 13)
                t, v = self.tipo(per, it[8], it[3]), f(p[3])
                a = agg.setdefault((CST_T[t], p[9]), [Z, Z, self.nat(per, it[8], it[3], t) if t else None])
                a[0] += v
                a[1] += v - r2(v * aliq.get(p[9], Z))
                ctx["usados"]["item"].add(p[9])
                ctx["usados"]["un"].add(it[6])
                if p[9] not in ctx["prod"] and it[2]:
                    ctx["novos"][p[9]] = it
        for h, agg in blocos:
            out.append(h)
            for reg, al, at in (("C481", AP, "1,65"), ("C485", AC, "7,6")):
                for (cst, cod), (v, b, na) in (agg or {}).items():
                    b, taxa = r2(b), cst == "01"
                    out.append(["", reg, cst, n(v), n(b), at if taxa else "0", "", "", n(b * al) if taxa else "0", cod, self.ct_venda, ""])
                    if reg == "C481":
                        ap.venda(cst, v, b, self.ct_venda, na)
        ap.motivos = mot0
        ap.motivos["Cupons do ECF que faltavam (vieram do arquivo do sistema da empresa)"] += (ap.deb["01"][1] - deb0) * TOTAL
        z = sum((f(h[7]) for h, a in blocos if a is not None), Z)
        ap.avisos.append(f"{sum(1 for _, a in blocos if a is not None)} reduções Z ({n(z)}) faltavam no SPED Fiscal e na EFD: "
                         "vieram do arquivo gerado pelo sistema da empresa. O ICMS delas também precisa ser regularizado.")
        return out

    def _cupons_do_fiscal(self, ctx):
        """Cupons do ECF (C425 do SPED Fiscal) viram C481/C485 da EFD-Contribuições."""
        per, ap = ctx["per"], ctx["ap"]
        blocos, agg, tot = [], None, ""
        for p in ctx["S"]:
            if p[1] == "C400":
                blocos.append([p[:], None])
            elif p[1] == "C405":
                agg = OrderedDict()
                blocos.append([p[:], agg])
            elif p[1] == "C420":
                tot = p[2]
            elif p[1] == "C425" and agg is not None:
                if tot[:3].upper() == "CAN" or tot[:2] in ("DT", "AT"):
                    continue
                it = ctx["prod"].get(p[2], [""] * 13)
                t, v = self.tipo(per, it[8], it[3]), f(p[5])
                al = D(tot[-4:]) / 10000 if "T" in tot and tot[-4:].isdigit() else Z
                a = agg.setdefault((CST_T[t], p[2]), [Z, Z, self.nat(per, it[8], it[3], t) if t else None])
                a[0] += v
                a[1] += v - r2(v * al)
                ctx["usados"]["item"].add(p[2])
                ctx["usados"]["un"].add(it[6])
        out = []
        for h, agg in blocos:
            out.append(h)
            for reg, al, at in (("C481", AP, "1,65"), ("C485", AC, "7,6")):
                for (cst, cod), (v, b, na) in (agg or {}).items():
                    b, taxa = r2(b), cst == "01"
                    out.append(["", reg, cst, n(v), n(b), at if taxa else "0", "", "", n(b * al) if taxa else "0", cod, self.ct_venda, ""])
                    if reg == "C481":
                        ap.venda(cst, v, b, self.ct_venda, na)
        return out

    def _da_contrib(self, ctx, E, prod, tem_venda):
        """Documentos que a própria EFD-Contribuições traz, reclassificados, mais as vendas e as compras do SPED Fiscal que faltam nela."""
        per, ap, docs = ctx["per"], ctx["ap"], ctx["docs"]
        tem = {p[9] for p in E if p[1] == "C100"}
        canc = sum((f(p[12]) for p in E if p[1] == "C100" and p[5] == "65" and p[9] in self.canc), Z)
        fora = [f(p[12]) for p in ctx["S"] if p[1] == "C100" and p[5] == "65" and p[6] == "00" and p[9] not in tem]
        ctx["faltantes"] = [sum(fora, Z), sum(fora, Z) - canc] if fora else []
        aliq, tot = {}, ""
        for p in ctx["S"]:
            if p[1] == "C420":
                tot = p[2]
            elif p[1] == "C425" and "T" in tot and tot[-4:].isdigit():
                aliq[p[2]] = D(tot[-4:]) / 10000
        ecf, outros, bloco_d, i = [], [], [], 0
        filhos = ("C110", "C111", "C120", "C130", "C131", "C170", "C175")
        while i < len(E):
            p = E[i]
            if p[1] == "C100":
                j, fil = i + 1, []
                while j < len(E) and E[j][1] in filhos:
                    fil.append(E[j])
                    j += 1
                i, ch, h = j, p[9], p[:]
                if ch and p[2] == "0":
                    if ch in ctx["visto"]:
                        ap.avisos.append(f"Nota {p[8]} estava lançada duas vezes: entrou uma só.")
                        dobro = sum((f((q + [""] * 39)[30]) + f((q + [""] * 39)[36]) for q in fil
                                     if q[1] == "C170" and (q + [""] * 39)[25] in ("50", "51", "52", "53", "54", "55", "56")), Z)
                        if dobro:
                            ap.motivos["Nota de compra lançada duas vezes: crédito em dobro"] += dobro
                        continue
                    ctx["visto"].add(ch)
                if ch in self.canc and p[2] == "1" and p[6] not in ("02", "03", "04", "05"):
                    docs.append([["", "C100", "1", "0", "", p[5], "02", p[7], p[8], ch] + [""] * 21, []])
                    ap.avisos.append(f"Nota {p[8]} está cancelada na SEFAZ e foi tirada da venda.")
                    continue
                if p[5] == "65" and p[6] not in ("02", "03", "04", "05"):
                    ls, tp, tc = self._nfce(per, h, fil, ap, ctx["faltantes"])
                    h[26], h[27] = n(tp), n(tc)
                    docs.append([h, ls])
                    continue
                ls = []
                for q in fil:
                    if q[1] == "C170":
                        it = prod.get(q[3], [""] * 13)
                        q = self._c170(per, (q + [""] * 39)[:38] + [""], it[3] or q[4], it[8], p[2] == "0", ap, p[4] in ctx["pf"] or (p[2] == "0" and p[3] == "0"))
                    elif q[1] == "C175":
                        ap.venda(q[5], f(q[3]), f(q[6]), q[17] or self.ct_venda)
                    ls.append(q)
                if any(q[1] == "C170" for q in ls):
                    h[26] = n(sum((f(q[30]) for q in ls if q[1] == "C170"), Z))
                    h[27] = n(sum((f(q[36]) for q in ls if q[1] == "C170"), Z))
                docs.append([h, ls])
                continue
            if p[1] in ("C400", "C405"):
                ecf.append(p)
            elif p[1] in ("C481", "C485"):
                it = prod.get(p[9], [""] * 13)
                t, v, b = self.tipo(per, it[8], it[3], p[2]), f(p[3]), f(p[4])
                cst, al = CST_T[t], AP if p[1] == "C481" else AC
                taxa = cst == "01"
                if taxa and p[2] != "01":
                    b = r2(v * (1 - aliq.get(p[9], Z)))
                    ap.motivos["Venda sem imposto de produto que a lei tributa"] += b * al
                elif not taxa and p[2] == "01":
                    ap.motivos["Venda isenta que foi tributada"] -= f(p[8])
                ecf.append(["", p[1], cst, p[3], n(b), ("1,65" if p[1] == "C481" else "7,6") if taxa else "0", "", "",
                            n(b * al) if taxa else "0", p[9], p[10] or self.ct_venda, ""])
                if p[1] == "C481":
                    ap.venda(cst, v, b, p[10] or self.ct_venda, self.nat(per, it[8], it[3], t) if t else None)
            elif p[1][:2] == "C5":   # energia elétrica: crédito já declarado fica como está
                outros.append(p)
                if p[1] == "C501" and p[2][:1] == "5":
                    ap.cred[p[4] or "04"] += f(p[5])
            elif p[1][0] == "D" and p[1] not in ("D001", "D010", "D990"):   # frete e telecomunicação tomados: idem
                bloco_d.append(p)
                if p[1] == "D101" and p[4][:1] == "5":
                    ap.cred[p[5] or "07"] += f(p[6])
                elif p[1] == "D501" and p[2][:1] == "5":
                    ap.cred[p[4] or "13"] += f(p[5])
            i += 1
        k = len(docs)
        saida55 = any(p[1] == "C100" and p[2] == "1" and p[5] == "55" for p in E)
        # notas que a EFD deixou de fora: o imposto delas vira uma linha própria da explicação (não eram declaradas,
        # então não cabem em "venda isenta que foi tributada" nem no contrário)
        mot0, deb0 = Counter(ap.motivos), ap.deb["01"][1]
        self._do_fiscal(ctx, lambda p: p[2] == "1" and p[9] not in tem and p[6] == "00" and (p[5] == "65" or not saida55 and not tem_venda))
        if len(docs) > k:
            ap.motivos = mot0
            ap.motivos["Venda que a EFD deixou de fora (está no SPED Fiscal)"] += (ap.deb["01"][1] - deb0) * TOTAL
            v = sum((f(x[0][12]) for x in docs[k:]), Z)
            ap.avisos.append(f"{len(docs) - k} notas de venda ({n(v)}) estavam no SPED Fiscal e fora da EFD-Contribuições: incluídas.")
        # compras que a EFD deixou de fora: entram com os produtos do SPED Fiscal e as mesmas regras de crédito;
        # o crédito delas vira uma linha própria da explicação (a EFD não tinha nada dessas notas)
        k, mot0 = len(docs), Counter(ap.motivos)
        self._do_fiscal(ctx, lambda p: p[2] == "0" and p[9] and p[9] not in tem and p[6] in ("00", "01", "06", "07", "08"))
        if len(docs) > k:
            ap.motivos = mot0
            cred = sum((f(q[30]) + f(q[36]) for h, ls in docs[k:] for q in ls if q[25] in ("50", "51", "52", "53", "54", "55", "56")), Z)
            if cred:
                ap.motivos["Compra que a EFD deixou de fora (está no SPED Fiscal)"] -= cred
            v = sum((f(x[0][12]) for x in docs[k:]), Z)
            ap.avisos.append(f"{len(docs) - k} notas de compra ({n(v)}) estavam no SPED Fiscal e fora da EFD-Contribuições: incluídas.")
        if not any(p[1] == "C405" for p in ecf) and any(p[1] == "C405" for p in ctx["S"]):
            ecf = self._cupons_do_fiscal(ctx)
            ap.avisos.append("Os cupons do ECF estavam no SPED Fiscal e fora da EFD-Contribuições: incluídos.")
        return ecf, outros, bloco_d

    def _aluguel_da_empresa(self, per):
        """Aluguel do mês que dá crédito: imóvel ou máquina, de quem é empresa (pela ECD ou pela resposta da contadora)."""
        return sum((_d(a["valor"]) for a in self.aluguel.get(per, []) if a["tipo"] != "VEICULO"
                    and (a["recebe"] == "EMPRESA" or not a["recebe"] and self.aluguel_resposta == "EMPRESA")), Z)

    def _bloco_f(self, ctx, E):
        per, ap = ctx["per"], ctx["ap"]
        F, extras = [], Z
        fim = f"{calendar.monthrange(int(per[:4]), int(per[5:]))[1]:02d}{per[5:]}{per[:4]}"
        ctx["aluguel_f"] = Z
        for p in E:
            if p[1] == "F120":
                F.append(p)
                ap.cred[p[2] or "09"] += f(p[9])   # VL_BC_PIS (o 10 é a alíquota)
            elif p[1] == "F100":
                if p[2] == "0":
                    if p[15] in ("05", "06"):
                        ctx["aluguel_f"] += f(p[8])
                        ap.motivos["Crédito de aluguel"] += f(p[10]) + f(p[14])
                        continue
                    ap.cred[p[15] or "13"] += f(p[8])
                elif p[7] in ("01", "02"):
                    ap.venda(p[7], f(p[6]), f(p[8]), p[17] or self.ct_venda)
                    extras += f(p[6])
                else:
                    ap.venda(p[7], f(p[6]), Z, p[17] or self.ct_venda, "999")
                    extras += f(p[6])
                F.append(p)
            elif p[1] in ("F111", "F129"):
                F.append(p)

        def receita(v, cst, conta, nome):
            nonlocal extras
            a, b, tp, tc = (AP, AC, "1,65", "7,6") if cst == "01" else (FIN_P, FIN_C, "0,65", "4")
            F.append(["", "F100", "1", "", "", fim, n(v), cst, n(v), tp, n(v * a), cst, n(v), tc, n(v * b), "", "", conta, "", nome, ""])
            ap.venda(cst, v, v, conta)
            extras += v
            return v * (a + b)

        # receita financeira da ECD, só a parte que a EFD não trouxe
        for v, conta, nome in self.fin_falta.get(per, []):
            ap.motivos["Receita financeira que faltava (ECD)"] += receita(v, "02", conta, nome[:60])
        outras_decl = sum((f(p[8]) for p in F if p[1] == "F100" and p[2] == "1" and p[7] == "01"
                           and re.search("RECEITA", norm(p[19]))), Z)
        for v, conta, nome in self.fatos["outras"].get(per, []):
            v = r2(D(str(v)) - outras_decl)
            if v > 0:
                ap.motivos["Outras receitas que faltavam (ECD)"] += receita(v, "01", conta, nome[:60])
        # bonificação em nota separada
        bon, doc = Z, None
        grupos = []
        for p in ctx["S"]:
            if p[1] == "C100":
                doc = [p, {}]
                grupos.append(doc)
            elif p[1] == "C190" and doc:
                doc[1][p[3]] = doc[1].get(p[3], Z) + f(p[5])
        for p, c in grupos:
            if p[2] == "0" and p[6] in ("00", "01", "08") and c and all(k[1:] == "910" for k in c):
                bon += sum(c.values(), Z)
        if bon > 0:
            ap.motivos["Bonificação recebida em nota separada"] += receita(bon, "01", self.ct_outras, "BONIFICACOES EM MERCADORIA RECEBIDAS")
        # o PVA recusa o arquivo se um F100 vier depois do F120; os filhos (F111, F129) acompanham o pai
        grupos_f: list[list] = []
        for p in F:
            if p[1] in ("F111", "F129") and grupos_f:
                grupos_f[-1].append(p)
            else:
                grupos_f.append([p])
        F = [p for g in sorted(grupos_f, key=lambda g: g[0][1]) for p in g]
        return F, extras

    def _ajustes(self, per, E, ap):
        """Ajustes que a contadora lançou no bloco M: ficam, menos o crédito de aluguel sem direito."""
        aj, cst, tirado = defaultdict(list), "", Z
        for p in E:
            if p[1] in ("M210", "M610"):
                cst = p[2]
            if p[1] in ("M110", "M510"):
                mesmo = ((p[1], f(p[3])) in self.ajuste_aluguel and per in self.aluguel)
                if "ALUGUE" in norm(p[6]) or mesmo and p[2] == "1":
                    tirado += f(p[3])
                    continue
                aj[p[1]].append(p)
            elif p[1] in ("M220", "M620"):
                if cst not in ("01", "02", "51", "52"):
                    cst = "01"
                aj[p[1]].append(p[:9] + [cst])
        # o crédito volta só pelo que a ECD (ou a resposta) mostra que é de imóvel ou máquina pago a empresa
        direito = self._aluguel_da_empresa(per)
        ap.motivos["Crédito de aluguel"] += tirado
        if direito and ap.motivos["Crédito de aluguel"]:
            ap.cred["05"] += direito
            ap.motivos["Crédito de aluguel"] -= direito * TOTAL
        ap.aluguel_declarado = tirado
        return aj

    def _bloco_m(self, ap, aj, per):
        M, res, um = [["", "M001", "0", ""]], {}, []
        for T, al, at, cr, nat_, crj, tt, rec, apu, apj, m4, m41, cod, r1 in (
                ("PIS", AP, "1,65", "M100", "M105", "M110", "M200", "M205", "M210", "M220", "M400", "M410", "691201", "1100"),
                ("COFINS", AC, "7,6", "M500", "M505", "M510", "M600", "M605", "M610", "M620", "M800", "M810", "585601", "1500")):
            soma = lambda js, i: sum((f(q[3]) for q in js if q[2] == i), Z)  # noqa: E731
            bc = sum(ap.cred.values(), Z)
            vc = r2(bc * al)
            mais, menos = soma(aj.get(crj, []), "1"), soma(aj.get(crj, []), "0")
            disp = max(vc + mais - menos, Z)
            blocos, deb = [], Z
            for c in ("01", "02"):
                js = [q for q in aj.get(apj, []) if q[9][-1] == c[-1]]
                if not ap.deb[c][1] and not js:
                    continue
                g, b = ap.deb[c]
                v = r2(b * (al if c == "01" else FIN_P if T == "PIS" else FIN_C))
                mj, nj = soma(js, "1"), soma(js, "0")
                w = v + mj - nj
                deb += w
                blocos.append(["", apu, c, n(g), n(b), "0", "0", n(b), at if c == "01" else "0,65" if T == "PIS" else "4",
                               "", "", n(v), n(mj), n(nj), "0", "0", n(w), ""])
                blocos += [q[:9] for q in js]
            if ap.st:
                # revenda com ST (cigarro): o PVA exige um M210/M610 código 31 com a alíquota da tabela 4.3.12, sem base
                blocos.append(["", apu, "31", n(ap.st), "0", "0", "0", "0", "0,65" if T == "PIS" else "3", "", "",
                               "0", "0", "0", "0", "0", "0", ""])
            deb = max(deb, Z)
            usa = min(disp, deb)
            sobra, dev = disp - usa, deb - usa
            res[T] = dict(debito=deb, credito=disp, devido=dev, sobra=sobra)
            if disp or bc:
                M.append(["", cr, "101", "0", n(bc), at, "", "", n(vc), n(mais), n(menos), "0", n(disp), "1" if sobra else "0", n(usa), n(sobra), ""])
                M += [["", nat_, k, "50", n(v), "0", n(v), n(v), "", "", "", ""] for k, v in sorted(ap.cred.items()) if v]
                M += aj.get(crj, [])
            M.append(["", tt, n(deb), n(usa), "0", n(dev), "0", "0", n(dev), "0", "0", "0", "0", n(dev), ""])
            if dev:
                M.append(["", rec, "08", cod, n(dev), ""])
            M += blocos
            gr = defaultdict(list)
            for (c, na, ct), v in sorted(ap.nt.items()):
                gr[(c, ct)].append((na, v))
            for (c, ct), x in sorted(gr.items()):
                M.append(["", m4, c, n(sum((v for _, v in x), Z)), ct, "", ""])
                M += [["", m41, na, n(v), ct, "", ""] for na, v in x]
            if sobra:
                um.append(["", r1, per[5:] + per[:4], "01", "", "101", n(disp), "0", n(disp), "0", "0", "0", n(disp),
                           n(usa), "0", "0", "0", "0", n(sobra), ""])
        return M, res, um

    def _situacao(self, out, ap, S, E):
        """PEDIR, SEM_VALOR ou CONFERIR, com o motivo em uma frase."""
        per, vendas = out["periodo"], out["vendas"]
        ecd = self.fatos["receita"].get(per)
        out["receita_ecd"] = ecd
        conferir = []
        falta = self.cupom_falta.get(per, Z)
        if falta > max(vendas * D("0.01"), D(1000)):
            conferir.append(f"faltam reduções Z do ECF: o contador do equipamento andou {n(falta)} sem cupom no "
                            "SPED Fiscal. Peça ao técnico a leitura da memória fiscal")
        if ecd and D(str(ecd)) - vendas > max(D(str(ecd)) * D("0.01"), D(1000)):
            conferir.append(f"a contabilidade mostra {n(D(str(ecd)) - vendas)} de venda a mais que as notas")
        if vendas and ap.sem_item > vendas * D("0.05"):
            conferir.append(f"{n(ap.sem_item)} de venda estão sem os produtos: importe a planilha de itens ou os XMLs")
        total = sum(out["recuperar"].values(), Z)
        out["conferir"] = conferir
        out["situacao"] = "CONFERIR" if conferir else "PEDIR" if total > 0 else "SEM_VALOR"
        if per not in self.meses_ecd:
            out["avisos"].append("Sem a ECD do ano, a receita financeira, o aluguel e a luz não foram conferidos.")
        for t, fonte in out["fonte_pago"].items():
            if fonte != "DARF" and t == "PIS":
                out["avisos"].append("Pagamento lido " + ("da EFD" if fonte == "EFD" else "da contabilidade (ECD)")
                                     + ": informe o DARF em Provas PER/DCOMP.")
        en = self.fatos["energia"].get(per, 0)
        tem_luz = ap.cred["04"] > 0
        # sem o ICMS da conta (17%): Lei 14.592/2023
        out["energia"] = r2(D(str(en)) * D("0.83") * TOTAL) if en and en > 0 and not tem_luz else Z
        out["aluguel_sem_nome"] = r2(sum((_d(a["valor"]) for a in self.aluguel.get(per, []) if a["tipo"] != "VEICULO" and not a["recebe"]), Z)
                                     * TOTAL) if ap.aluguel_declarado or ap.motivos["Crédito de aluguel"] else Z

    # ------------------------------------------------------------------ o arquivo
    def _arquivo(self, ctx, E, proprio, nome, ecf, outros_c, bloco_d, F, M, um):
        per, ap, S, docs, usados, novos = ctx["per"], ctx["ap"], ctx["S"], ctx["docs"], ctx["usados"], ctx["novos"]
        z = [p for p in E if p[1][0] == "0" and p[1] not in ("0990", "0120")]
        h = z[0][:]
        rec = re.search(r"([0-9A-Fa-f]{40})", nome or "")
        h[3], h[5] = ("1", digito_recibo(rec[1].upper()) if rec else "") if proprio else ("0", "")
        h[4], h[6] = "", "01" + per[5:] + per[:4]
        h[7] = f"{calendar.monthrange(int(per[:4]), int(per[5:]))[1]:02d}{per[5:]}{per[:4]}"
        z[0] = h
        z = [p for p in z if p[1] != "0111"]
        k = next(i for i, p in enumerate(z) if p[1] == "0110")
        z[k] = ["", "0110", "1", z[k][3] or "2", "2", "", ""]
        if z[k][3] == "2":   # rateio proporcional pela receita bruta
            z.insert(k + 1, ["", "0111", n(ap.trib), n(ap.ntot), "0", "0", n(ap.trib + ap.ntot), ""])
        tem = {r: {p[2] for p in z if p[1] == r} for r in ("0150", "0190", "0200", "0400")}
        for reg, uso in (("0150", "part"), ("0190", "un"), ("0200", "item"), ("0400", "nat")):
            for p in S:
                if p[1] == reg and p[2] in usados[uso] and p[2] not in tem[reg] and p[2] not in novos:
                    tem[reg].add(p[2])
                    z.append(p[:13] + [""] if reg == "0200" else p)
        for cod, p in novos.items():
            if cod not in tem["0200"]:
                z.append(p)
                usados["un"].add(p[6])
        # NCM do cadastro que não combina com o produto (sabão com NCM de manicure, sorvete de açaí com NCM de fruta): o
        # programa já trata pelo produto real; o 0200 vai com o NCM certo, senão o PVA avisa CST de crédito em produto
        # de alíquota zero ou monofásico
        for p in z:
            if p[1] == "0200" and suspeito(p[8], p[3]):
                p[8] = "34011900" if p[8][:2] == "33" else "21050010"
                p[10] = p[8][:2]
        # toda unidade usada num 0200 ou num C170 precisa do seu 0190 (o PVA recusa: "Informar unidade no 0190")
        un_item = {p[2]: p[6] for p in z if p[1] == "0200"}
        for _, ls in docs:
            for q in ls:
                if q[1] == "C170" and not q[6]:
                    q[6] = un_item.get(q[3]) or "UN"
        precisa = usados["un"] | set(un_item.values()) | {q[6] for _, ls in docs for q in ls if q[1] == "C170"}
        desc_un = {p[2]: p[3] for p in list(S) + list(E) if p[1] == "0190"}
        z += [["", "0190", u, desc_un.get(u) or "UNIDADE " + u, ""] for u in sorted(precisa - tem["0190"] - {""})]
        pc = self.part_consumidor
        if pc and pc[2] in usados["part"] and pc[2] not in tem["0150"]:
            z.append(pc)
        contas = {q[37] for _, ls in docs for q in ls if q[1] == "C170"} | {q[17] for _, ls in docs for q in ls if q[1] == "C175"}
        contas |= {p[10] for p in ecf if p[1] == "C481"} | {p[17] for p in F if p[1] == "F100"} | {k[2] for k in ap.nt}
        for a in sorted(contas - {p[6] for p in z if p[1] == "0500"} - {""}):
            if a in self.contas500:
                z.append(self.contas500[a])
            elif a in self.plano:
                p = self.plano[a]
                z.append(["", "0500", p[2], p[3], p[4], p[5], a, p[8], "", "", ""])
        # conta contábil que não está no 0500 (nem na ECD): o PVA recusa; vai a conta padrão de compra ou de venda do cliente
        com_0500 = {p[6] for p in z if p[1] == "0500"}
        for d, ls in docs:
            for q in ls:
                if q[1] == "C170" and q[37] and q[37] not in com_0500:
                    q[37] = self.ct_compra if d[2] == "0" and self.ct_compra in com_0500 else self.ct_venda if self.ct_venda in com_0500 else ""
        ordem = ["0000", "0001", "0035", "0100", "0110", "0111", "0140", "0145", "0150", "0190", "0200", "0205", "0206",
                 "0208", "0400", "0450", "0500", "0600"]
        grupos = []
        for p in z:   # filhos do produto (0205...) acompanham o pai
            if p[1] in ("0205", "0206", "0208") and grupos:
                grupos[-1].append(p)
            else:
                grupos.append([p])
        grupos.sort(key=lambda g: ordem.index(g[0][1]) if g[0][1] in ordem else 99)
        out = [p for g in grupos for p in g]
        out.append(["", "0990", str(len(out) + 1), ""])
        cnpj = h[9]
        c = [x for d in docs for x in [d[0]] + d[1]] + ecf + outros_c
        for letra, regs in (("A", []), ("C", c), ("D", bloco_d), ("F", F), ("I", [])):
            b = [["", letra + "001", "0", ""], ["", letra + "010", cnpj] + (["2", ""] if letra == "C" else [""])] + regs if regs \
                else [["", letra + "001", "1", ""]]
            out += b + [["", letra + "990", str(len(b) + 1), ""]]
        out += M + [["", "M990", str(len(M) + 1), ""], ["", "P001", "1", ""], ["", "P990", "2", ""]]
        b = [["", "1001", "0" if um else "1", ""]] + um
        out += b + [["", "1990", str(len(b) + 1), ""]]
        cnt = Counter(p[1] for p in out)
        cnt["9001"] = cnt["9990"] = cnt["9999"] = 1
        cnt["9900"] = len(cnt) + 1
        q = [["", "9001", "0", ""]] + [["", "9900", k, str(v), ""] for k, v in sorted(cnt.items())]
        out += q + [["", "9990", str(len(q) + 2), ""]]
        out.append(["", "9999", str(len(out) + 1), ""])
        return out


# ---------------------------------------------------------------------- do banco para a conta
def resposta(con, empresa_id: int, pergunta: str) -> str | None:
    r = con.execute("SELECT valor FROM apuracao_respostas WHERE empresa_id=? AND pergunta=?", (empresa_id, pergunta)).fetchone()
    return r["valor"] if r else None


# revenda de produto com PIS/COFINS por substituição (CST 05): o PVA exige a alíquota da Tabela 4.3.12 (cigarro: 0,65% e
# 3%) com a base e o valor zerados, porque quem recolhe é o fabricante
BASES_ST = {"C170": ((25, 26, 27, "0,65"), (31, 32, 33, "3")), "C175": ((5, 6, 7, "0,65"), (11, 12, 13, "3")),
            "C481": ((2, 4, 5, "0,65"),), "C485": ((2, 4, 5, "3"),)}


def sem_base_st(linhas):
    for p in linhas:
        for cst, base, aliq, al in BASES_ST.get(p[1], ()):
            if len(p) > aliq and p[cst] == "05":
                p[base], p[aliq] = "0", al


_PRONTO: dict = {}   # leitura de todas as EFD e da ECD, guardada entre um mês e outro (mesmos arquivos)


def _cache_arq():
    from .. import config
    return config.DATA_DIR / "apuracao_lida.pkl"


def _do_disco(marca):
    """A mesma leitura, guardada no disco: vale depois que o programa reinicia (atualização), se os arquivos não mudaram."""
    import pickle
    try:
        with open(_cache_arq(), "rb") as fh:
            m, dados = pickle.load(fh)   # noqa: S301 (arquivo do próprio programa, na pasta de dados dele)
        return dados if m == marca else None
    except Exception:  # noqa: BLE001
        return None


def _para_disco(marca, dados):
    import pickle
    try:
        tmp = _cache_arq().with_suffix(".tmp")
        with open(tmp, "wb") as fh:
            pickle.dump((marca, dados), fh)
        tmp.replace(_cache_arq())
    except Exception:  # noqa: BLE001
        pass


def montar(con, empresa_id: int, base, revisoes: dict | None = None, periodo: str | None = None) -> Apurador | None:
    """Junta as cópias guardadas dos arquivos e os itens das notas. None: a empresa não tem como ser refeita.
    periodo (AAAA-MM): lê só os itens das notas que estão nos SPED daquele mês (gerar a EFD de um mês fica rápido)."""
    arq = {"contrib": {}, "fiscal": {}, "ecd": [], "cupons": {}, "cupons_fiscal": {}}
    chave = {"EFD_CONTRIB": "contrib", "EFD_ICMS_IPI": "fiscal", "EFD_CUPONS": "cupons", "SPED_CUPONS": "cupons_fiscal"}
    cnpjs = {"contrib": set(), "fiscal": set()}
    for a in db.rows(con, "SELECT tipo, nome, caminho, cnpj, substr(periodo_ini,1,7) per FROM arquivos_sped "
                          "WHERE empresa_id=? AND tipo IN ('EFD_CONTRIB','EFD_ICMS_IPI','ECD','EFD_CUPONS','SPED_CUPONS') ORDER BY periodo_ini", (empresa_id,)):
        if not a["caminho"] or not Path(a["caminho"]).is_file():
            continue
        if a["tipo"] == "ECD":
            arq["ecd"].append(a["caminho"])
            continue
        t = chave[a["tipo"]]
        arq[t][a["per"]] = (a["caminho"], a["nome"])
        if t not in ("cupons", "cupons_fiscal"):
            cnpjs[t].add(a["cnpj"])
    if not arq["contrib"] or not arq["fiscal"] or len((cnpjs["contrib"] | cnpjs["fiscal"]) - {None}) > 1:
        return None   # com filial, o SPED Fiscal vem um por estabelecimento
    itens, canceladas, dono = defaultdict(list), set(), {}
    sql = ("SELECT n.id nid, n.chave ch, n.cancelada ca, i.* FROM notas_fiscais n LEFT JOIN itens_nota i "
           "ON i.nota_id=n.id WHERE n.empresa_id=? AND n.origem='XML' AND n.chave IS NOT NULL")
    if periodo:
        chs = set()
        for t in ("fiscal", "contrib"):
            if periodo in arq[t]:
                with open(arq[t][periodo][0], encoding="latin-1", errors="replace") as fh:
                    for linha in fh:
                        if linha.startswith("|C100|"):
                            c = linha.split("|")
                            if len(c) > 9 and c[9]:
                                chs.add(c[9])
        con.execute("CREATE TEMP TABLE IF NOT EXISTS _chaves_mes (chave TEXT PRIMARY KEY)")
        con.execute("DELETE FROM _chaves_mes")
        con.executemany("INSERT OR IGNORE INTO _chaves_mes VALUES (?)", [(c,) for c in chs])
        sql += " AND n.chave IN (SELECT chave FROM _chaves_mes)"
    for r in con.execute(sql + " ORDER BY n.id, i.id", (empresa_id,)):
        if r["ca"]:
            canceladas.add(r["ch"])
        elif r["descricao"] is not None and dono.setdefault(r["ch"], r["nid"]) == r["nid"]:
            itens[r["ch"]].append(dict(r))
    pagos: dict = defaultdict(float)
    for r in con.execute("SELECT periodo, tributo, principal FROM perdcomp_darf WHERE empresa_id=? AND principal>0", (empresa_id,)):
        pagos[(r["periodo"], r["tributo"])] += r["principal"]
    ecd = {(r["periodo"], r["tributo"]): max((r["debito"] or 0) - (r["credito"] or 0), 0) for r in con.execute(
        "SELECT periodo, tributo, debito, credito FROM ecd_pis_cofins WHERE empresa_id=?", (empresa_id,))}
    resp = resposta(con, empresa_id, "aluguel")
    from .. import config
    marca = (config.VERSION, empresa_id, base.versao, resp, tuple(sorted((revisoes or {}).items())),
             tuple((t, k, v[0], os.path.getmtime(v[0])) for t in ("contrib", "fiscal", "cupons", "cupons_fiscal") for k, v in sorted(arq[t].items())),
             tuple((c, os.path.getmtime(c)) for c in arq["ecd"]))
    pronto = _PRONTO.get(marca) or _do_disco(marca)
    ap = Apurador(base, arq, itens, canceladas, dict(pagos), ecd, resp, revisoes, pronto=pronto)
    if not pronto:
        _PRONTO.clear()   # um só por vez: o da última empresa analisada
        _PRONTO[marca] = ap.preparado()
        _para_disco(marca, _PRONTO[marca])
    elif marca not in _PRONTO:
        _PRONTO.clear()
        _PRONTO[marca] = pronto
    ap.ecd_bruto = {(r["periodo"], r["tributo"]): (D(str(r["debito"] or 0)), D(str(r["credito"] or 0))) for r in con.execute(
        "SELECT periodo, tributo, debito, credito FROM ecd_pis_cofins WHERE empresa_id=?", (empresa_id,))}
    return ap


def somar_notas(regs) -> tuple:
    """Imposto (PIS+COFINS) das linhas dos documentos: débito das saídas e receitas, crédito das entradas."""
    d = c = Z
    ind = None
    for p in regs:
        r = p[1]
        if r == "C100":
            ind = p[2]
        elif r == "C170":
            q = (p + [""] * 39)
            if ind == "1":
                d += f(q[30]) + f(q[36])
            elif q[25] in ("50", "51", "52", "53", "54", "55", "56"):
                c += f(q[30]) + f(q[36])
        elif r == "C175":
            d += f(p[10]) + f(p[16])
        elif r in ("C481", "C485"):
            d += f(p[8])
        elif r == "F100":
            if p[2] == "1":
                d += f(p[10]) + f(p[14])
            elif p[2] == "0":
                c += f(p[10]) + f(p[14])
        elif r in ("C501", "C505"):
            c += f(p[7])
        elif r == "F120":
            c += f(p[11]) + f(p[15])
        elif r == "F130":
            c += f(p[13]) + f(p[17])
        elif r in ("D101", "D105"):
            c += f(p[8])
        elif r in ("M220", "M620"):
            d += f(p[3]) if p[2] == "1" else -f(p[3])
        elif r in ("M110", "M510"):
            c += f(p[3]) if p[2] == "1" else -f(p[3])
    return d, c


VENDAS_M = ("Venda", "NFC-e", "Receita", "Outras receitas", "Bonificação", "Devolução, perda ou brinde", "Saída que não é venda")  # o resto é crédito das compras


def explicar(r: dict, decl: dict, notas_efd=None, novas=None) -> list[dict]:
    """De onde vem o valor do mês, em linhas que somam EXATAMENTE o "a recuperar" (pago - devido certo).

    valor > 0: direito do cliente (verde); valor < 0: o cliente usou e não devia, ou deixou de pagar (vermelho).
      pago - devido certo = (pago - recolher declarado) + (débito declarado - débito certo)
                            + (crédito disponível declarado - crédito usado declarado)
                            + (crédito certo - crédito disponível declarado) - (sobra certa)
    Os motivos item a item explicam parte das vendas e das compras; o que eles não explicam fica numa linha
    "demais diferenças" do mesmo grupo, para a conta fechar no centavo."""
    s = lambda i: sum((decl[t][i] for t in TRIBUTOS), Z)  # noqa: E731
    deb_d, usado_d, disp_d, rec_d = s(0), s(1), s(2), s(3)
    pago = sum(r["pago"].values(), Z)
    deb_c, cred_c = sum(r["debito"].values(), Z), sum(r["credito"].values(), Z)
    sobra_c = sum(r["sobra"].values(), Z)
    linhas = []

    def add(texto, v):
        if abs(r2(v)) >= D("0.01"):
            linhas.append({"texto": texto, "valor": r2(v)})

    add("Pago a mais que o valor declarado" if pago >= rec_d else "Pago a menos que o valor declarado", pago - rec_d)
    if r.get("refeita"):
        # mês sem as vendas na EFD: o declarado é o da contabilidade, sem produto a produto
        add("Imposto das vendas: o que a contabilidade declarou menos o certo pelas notas", deb_d - deb_c)
        add("Crédito das compras: o certo pelas notas menos o que a contabilidade usou", cred_c - usado_d)
        add("Crédito certo que sobra para o mês seguinte (não entra na conta)", -sobra_c)
        add("Outros ajustes da apuração (centavos)", r["total"] - sum((l["valor"] for l in linhas), Z))
        return linhas
    mv = {k: -v for k, v in r["motivos"].items()}          # motivo > 0 aumenta o imposto: para o cliente é o contrário
    vend = {k: v for k, v in mv.items() if k.startswith(VENDAS_M)}
    comp = {k: v for k, v in mv.items() if k not in vend}
    for k, v in sorted(vend.items(), key=lambda x: -abs(x[1])):
        add(k, v)
    arred = Z
    if notas_efd:
        # o imposto do mês sai do total (base do mês x alíquota), e não da soma nota a nota: a diferença,
        # na EFD original e na refeita, é arredondamento
        arred = (deb_d - notas_efd[0]) + ((novas[0] - deb_c) if novas else Z)
        vend["_arred"] = arred
    resto = (deb_d - deb_c) - sum(vend.values(), Z)
    if abs(resto) < 1:
        arred, resto = arred + resto, Z
    add("Arredondamento nas vendas: o imposto do mês é a base total x alíquota, não a soma nota a nota", arred)
    add("Vendas: diferença ainda sem motivo identificado (a conferir)", resto)
    add("Crédito que sobrou na EFD e não foi usado", disp_d - usado_d)
    for k, v in sorted(comp.items(), key=lambda x: -abs(x[1])):
        add(k, v)
    arred = Z
    if notas_efd:
        arred = (notas_efd[1] - disp_d) + ((cred_c - novas[1]) if novas else Z)
        comp["_arred"] = arred
    resto = (cred_c - disp_d) - sum(comp.values(), Z)
    if abs(resto) < 1:
        arred, resto = arred + resto, Z
    add("Arredondamento no crédito: o crédito do mês é a base total x alíquota, não a soma nota a nota", arred)
    add("Crédito das compras: diferença ainda sem motivo identificado (a conferir)", resto)
    add("Crédito certo que sobra para o mês seguinte (não entra na conta)", -sobra_c)
    resto = r["total"] - sum((l["valor"] for l in linhas), Z)
    add("Centavos de arredondamento" if abs(resto) < 1 else "Outros ajustes da apuração (a conferir)", resto)
    return linhas


TESE = "APURACAO_REFEITA"
TRIBUTOS = ("PIS", "COFINS")


def refazer(ap: Apurador, dentro, selic: dict, hoje, progress=None) -> dict | None:
    """Todos os meses da análise. Só entra no total o mês com situação PEDIR; o resto aparece com o motivo."""
    from .comum import data_pagamento, fator_selic, prescrito_restituicao
    meses, fora = [], []
    lista = [m for m in ap.meses if dentro(m)]
    for i, m in enumerate(lista):
        if progress:
            progress(f"Refazendo a apuração de {m[5:]}/{m[:4]}", 0.62 + 0.2 * i / len(lista))
        try:
            r = ap.mes(m)
        except NaoRefeito as e:
            fora.append({"periodo": m, "motivo": str(e)})
            continue
        if prescrito_restituicao(m, hoje):
            r["situacao"], r["conferir"] = "SEM_VALOR", ["passou o prazo de 5 anos"]
        fator = 1 + (fator_selic(data_pagamento(m), hoje, selic) or Z) / 100
        r["corrigido"] = {t: r2(v * fator) if v > 0 else r2(v) for t, v in r["recuperar"].items()}
        r["total"], r["total_corrigido"] = sum(r["recuperar"].values(), Z), sum(r["corrigido"].values(), Z)
        if any(r["sobra"].values()):
            r["avisos"].append(f"Sobra crédito de {n(sum(r['sobra'].values()))} para os meses seguintes: não foi usado na conta.")
        # de onde vem a diferença, fechando com o total: vendas, crédito das compras e o que foi pago além do declarado
        decl = r.pop("declarado")
        vendas = sum((decl[t][0] - r["debito"][t] for t in TRIBUTOS), Z)
        compras = sum((r["credito"][t] - decl[t][1] for t in TRIBUTOS), Z)
        r["origem"] = {"vendas": r2(vendas), "compras": r2(compras), "outros": r2(r["total"] - r2(vendas) - r2(compras))}
        r["explicacao"] = explicar(r, decl, r.pop("notas_efd", None), r.pop("notas_novas", None))
        r["motivos"] = sorted(({"motivo": k, "valor": v} for k, v in r["motivos"].items()), key=lambda x: -abs(x["valor"]))
        meses.append(r)
    if not meses:
        return None
    soma = lambda s, c="total": r2(sum((m[c] for m in meses if m["situacao"] == s), Z))  # noqa: E731
    sem_nome = [m["periodo"] for m in meses if m["aluguel_sem_nome"] > 0]
    a_pedir = [m["origem"] for m in meses if m["situacao"] == "PEDIR"]
    return {
        "origem": {k: r2(sum((o[k] for o in a_pedir), Z)) for k in ("vendas", "compras", "outros")},
        "meses": meses, "nao_refeitos": fora, "pedir": soma("PEDIR"), "pedir_corrigido": soma("PEDIR", "total_corrigido"),
        "qtd_pedir": sum(m["situacao"] == "PEDIR" for m in meses), "conferir": soma("CONFERIR"),
        "pago_a_menos": -soma("SEM_VALOR") if soma("SEM_VALOR") < 0 else Z,
        "energia": r2(sum((m["energia"] for m in meses), Z)),
        "icms_regularizar": [{"periodo": m["periodo"], "valor": r2(m["icms_regularizar"])} for m in meses if m.get("icms_regularizar")],
        "aluguel": {"meses": sem_nome, "valor": r2(sum((m["aluguel_sem_nome"] for m in meses), Z)),
                    "resposta": ap.aluguel_resposta} if sem_nome else None,
    }


def juntar(todos: dict, resto: dict, refeita: dict) -> dict:
    """Líquido da análise com os meses refeitos no lugar da conta por tese.

    todos: líquido com todos os créditos encontrados; resto: só o que não é PIS/COFINS dos meses refeitos."""
    liq = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v) for k, v in resto.items()}
    trib = {t: dict(v) for t, v in resto["por_tributo"].items()}
    comp, original = list(resto["por_competencia"]), Z
    cobertos = {m["periodo"] for m in refeita["meses"]}
    for m in refeita["meses"]:
        pedir = m["situacao"] == "PEDIR"
        for t in TRIBUTOS:
            v, corr = m["recuperar"][t], m["corrigido"][t]
            rest, menos = (max(v, Z), max(-v, Z)) if pedir else (Z, max(-v, Z) if m["situacao"] == "SEM_VALOR" else Z)
            comp.append({"periodo": m["periodo"], "tributo": t, "recolhido": r2(m["pago"][t]), "bruto": r2(rest), "desconto": Z,
                         "liquido": r2(rest - (menos if pedir else Z)), "restituivel": r2(rest), "saldo_credor": Z,
                         "a_pagar": r2(menos), "restituivel_corrigido": r2(max(corr, Z)) if pedir else Z, "refeita": True})
            if not pedir:
                continue
            original += v
            liq["restituivel"] += max(corr, Z)
            liq["liquido"] += corr
            trib[t]["liquido"] += corr
            if menos:
                liq["a_pagar"] += menos
                liq["meses_a_pagar"] = sorted({*liq["meses_a_pagar"], m["periodo"]})
    antes = sum((x["bruto"] for x in todos["por_competencia"] if x["periodo"] in cobertos), Z)
    liq["bruto"] = todos["bruto"]
    for t, x in trib.items():
        x["bruto"] = todos["por_tributo"][t]["bruto"]
        x["desconto"] = x["bruto"] - x["liquido"]
    outros = sum((d["corrigido"] for d in liq["descontos"]), Z)
    liq["descontos"] = liq["descontos"] + [{"tese": TESE, "original": r2(antes - original),
                                            "nome": "Diferença ao refazer a apuração de cada mês (crédito indevido, receita que faltava)",
                                            "corrigido": r2(liq["bruto"] - outros - liq["liquido"])}]
    liq["desconto"] = liq["bruto"] - liq["liquido"]
    liq["por_tributo"] = trib
    liq["por_competencia"] = sorted(comp, key=lambda x: (x["periodo"] or "", x["tributo"]))
    liq["refeitos"] = sorted(cobertos)
    return liq
