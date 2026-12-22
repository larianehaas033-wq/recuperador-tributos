"""Crédito de ICMS da compra de fornecedor do Simples Nacional em Santa Catarina (LC 123/2006, art. 23; RICMS/SC, art. 29,
§ 5º). A nota vai no C170/C190 sem base, alíquota e ICMS, e o crédito permitido vai em C195 + C197, código SC10000099
(Tabela 5.3 de SC, desde 05/2022; Perguntas Frequentes da SEF/SC, item 1.7.1). A soma é a da DCIP, tipo 2, subtipo 92: por isso
o crédito não pode ficar também no item.

Valor do crédito: o que a nota traz (vCredICMSSN ou informações complementares); sem ele, o que está no SPED, conferido com a
alíquota que o fornecedor teve nos SPED assinados anteriores."""
from __future__ import annotations

from .validador_sped import CANC, data, documentos, g, num

COD, DESDE = "SC10000099", "2022-05"
TEXTO = ("Crédito decorrente da aquisição de empresas do Simples Nacional, aproveitado nas condições e limites previstos na "
         "LC 123/06, art. 23 e Resoluções CGSN.")
PERMITE = ("101", "201", "900")               # CSOSN que pode ter crédito para o comprador
TOL = 0.011


def fv(v: float) -> str:
    return f"{v:.2f}".replace(".", ",")


def _s(r: list, n: int, v) -> None:
    while len(r) < n:
        r.append("")
    r[n - 1] = v


def soma(d) -> float:
    """Crédito do Simples lançado por ajuste na nota."""
    return round(sum(num(g(r, 7)) for r in d if r[0] == "C197" and g(r, 2) == COD), 2)


def no_item(d) -> list[list[str]]:
    """Cópia da nota com o crédito do C197 de volta no item, a forma em que o programa compara a nota com a da SEFAZ. O
    item que já tem ICMS fica com o dele."""
    if not any(r[0] == "C197" and g(r, 2) == COD for r in d):
        return d
    d = [list(r) for r in d]
    for a in [r for r in d if r[0] == "C197" and g(r, 2) == COD]:
        itens = [r for r in d if r[0] == "C170" and g(r, 3) == g(a, 4)]
        if any(num(g(r, 15)) > 0 for r in itens):
            continue
        itens = [r for r in itens if num(g(r, 7)) - num(g(r, 8)) > 0]
        base = sum(num(g(r, 7)) - num(g(r, 8)) for r in itens)
        falta = {5: num(g(a, 5)), 7: num(g(a, 7))}
        for n, r in enumerate(itens):
            parte = (num(g(r, 7)) - num(g(r, 8))) / base
            for de, para in ((5, 13), (7, 15)):
                v = falta[de] if n == len(itens) - 1 else round(num(g(a, de)) * parte, 2)
                falta[de] = round(falta[de] - v, 2)
                _s(r, para, fv(v))
            _s(r, 14, g(a, 6))
    out, i = [], 0
    while i < len(d):
        if d[i][0] != "C195":
            out.append(d[i])
            i += 1
            continue
        j = i + 1
        while j < len(d) and d[j][0] == "C197":
            j += 1
        filhos = [r for r in d[i + 1:j] if g(r, 2) != COD]
        if filhos or j == i + 1:                  # observação com outros ajustes, ou sem ajuste, continua
            out += [d[i], *filhos]
        i = j
    return out


def por_ajuste(d, itens, cod_obs: str) -> list[list[str]]:
    """Tira o crédito dos itens e lança em C195 + C197, um por produto."""
    por_cod: dict[str, list[float]] = {}
    for r in itens:
        s = por_cod.setdefault(g(r, 3), [0.0, 0.0])
        s[0] += num(g(r, 13))
        s[1] += num(g(r, 15))
        cst = g(r, 10).zfill(3)
        _s(r, 10, (cst[0] if cst[0] in "012345678" else "0") + "90")
        for n in (13, 14, 15):
            _s(r, n, "0")
    linhas = [["C195", cod_obs, ""]]
    for cod, (bc, icms) in por_cod.items():
        linhas.append(["C197", COD, "", cod, fv(bc), fv(icms / bc * 100 if bc else 0.0), fv(icms), "0,00"])
    return d + linhas


# ------------------------------------------------------------------ alíquota dos meses anteriores
def historico(con, emp: int, per: str) -> dict[str, dict]:
    """CNPJ do fornecedor -> alíquota do último SPED assinado anterior em que ele teve este crédito (C197)."""
    hist: dict[str, dict] = {}
    for a in con.execute("SELECT caminho, substr(periodo_ini,1,7) p FROM arquivos_sped WHERE empresa_id=? AND "
                         "tipo='EFD_ICMS_IPI' AND assinado=1 AND substr(periodo_ini,1,7)<? ORDER BY periodo_ini DESC LIMIT 12",
                         (emp, per)).fetchall():
        doc, atual, soma_mes = {}, None, {}
        try:
            with open(a["caminho"] or "", encoding="latin-1") as f:
                for ln in f:
                    reg = ln[1:5]
                    if reg not in ("0150", "C100", "C197"):
                        if reg == "C990":
                            break
                        continue
                    r = ln.strip()[1:-1].split("|")
                    if reg == "0150":
                        doc[g(r, 2)] = g(r, 5) or g(r, 6)
                    elif reg == "C100":
                        atual = r
                    elif g(r, 2) == COD and atual:
                        s = soma_mes.setdefault(doc.get(g(atual, 4), ""), {}).setdefault(g(atual, 9) or g(atual, 8), [0.0, 0.0])
                        s[0] += num(g(r, 5))
                        s[1] += num(g(r, 7))
        except OSError:
            continue
        for cnpj, notas in soma_mes.items():
            bc, icms = max(notas.values())            # a nota maior dá a alíquota com menos arredondamento
            if cnpj and bc > 0 and cnpj not in hist:
                hist[cnpj] = dict(aliq=round(icms / bc * 100, 2), mes=f"{a['p'][5:]}/{a['p'][:4]}")
    return hist


# ------------------------------------------------------------------ decisão por nota
class CreditoSimples:
    """Usado pelo Corretor da validação, com as notas da SEFAZ (sefaz_sped.Sefaz)."""

    def __init__(self, sefaz):
        self.s = sefaz
        self._hist = None
        self._crt: dict[str, str] = {}
        self.obs: dict[str, dict] = {}            # chave -> origem do valor e aviso
        self.possiveis: dict[str, dict] = {}      # chave -> nota que pode ter crédito e está sem ele

    def ativo(self, L) -> bool:
        return g(L[0], 9) == "SC" and self.s.per >= DESDE

    @property
    def hist(self) -> dict:
        if self._hist is None:
            self._hist = historico(self.s.con, self.s.emp, self.s.per)
        return self._hist

    def _regime(self, cnpj: str) -> str:
        """'sim', 'sem_direito' (só notas sem permissão de crédito), 'nao' ou '' pelas outras notas lidas do fornecedor."""
        if cnpj not in self._crt:
            q = self.s.con.execute(
                "SELECT n.crt_emit crt, i.cst_icms cst FROM notas_fiscais n JOIN itens_nota i ON i.nota_id=n.id WHERE n.empresa_id=? "
                "AND n.origem='XML' AND n.ind_emit='1' AND n.cnpj_part=? GROUP BY 1,2", (self.s.emp, cnpj)).fetchall()
            sn = {r["cst"][1:] for r in q if len(r["cst"] or "") == 4}
            self._crt[cnpj] = ("sim" if sn & set(PERMITE) else "sem_direito") if sn else "nao" if q else ""
        return self._crt[cnpj]

    def aplicar(self, c, d, cnpj: str, nd: str):
        """Nota de compra já corrigida, com o crédito no item. Devolve (nota, itens com o crédito do Simples)."""
        x, ch = self.s.notas.get(g(d[0], 9)), g(d[0], 9)
        acao = (self.s.esc.get(ch) or {}).get("acao")
        itens = [r for r in d if r[0] == "C170" and num(g(r, 15)) > 0]
        if x and x["n_itens"]:
            return self._com_nota(d, x, itens, cnpj, acao)
        if not itens:
            return []
        h, regime = self.hist.get(cnpj), self._regime(cnpj)
        bc, icms = (sum(num(g(r, n)) for r in itens) for n in (13, 15))
        aliqs = {round(num(g(r, 14)), 2) for r in itens}
        al = icms / bc * 100 if bc else 0.0
        if h and al < 6:
            alq = h["aliq"]
            if acao != "manter" and len(aliqs) == 1 and abs(bc * alq / 100 - (a := aliqs.pop())) <= 0.02 < abs(a - alq):
                antes = icms
                for r in itens:
                    v = round(num(g(r, 13)) * alq / 100, 2)
                    c.mudou("SIMPLES_ALIQ", r, f"item {g(r, 2)} ({g(r, 3)})", f"{g(r, 14)}% ICMS {g(r, 15)}",
                            f"{fv(alq)}% ICMS {fv(v)} (alíquota do fornecedor no SPED de {h['mes']})", nd)
                    _s(r, 14, fv(alq))
                    _s(r, 15, fv(v))
                self.s._efeito("Crédito do Simples com a alíquota errada, corrigido", 0.0, round(
                    sum(num(g(r, 15)) for r in itens) - antes, 2))
                self._nota(ch, "historico", f"Estava com {fv(antes)}: {fv(a)} é o valor do crédito e tinha entrado como alíquota. "
                           f"Refeito com {fv(alq)}%, a alíquota do fornecedor em {h['mes']}.")
            elif abs(al - alq) <= 0.05:
                self._nota(ch, "historico", f"Mesma alíquota do SPED de {h['mes']}. A nota não está nas planilhas nem nos XMLs.")
            else:
                self._nota(ch, "conferir", f"No SPED de {h['mes']} a alíquota era {fv(alq)}%, e aqui é {fv(al)}%. Ela muda com o "
                           "faturamento do fornecedor: confirme pelo XML ou pelas informações complementares da nota.", True)
            return itens
        if regime == "sem_direito" and al < 6:
            if acao == "manter":
                self._nota(ch, "mantido", "Mantido por você. As outras notas do fornecedor não permitem crédito.", True)
                return itens
            for r in itens:
                c.mudou("SIMPLES_SEM_DIREITO", r, f"item {g(r, 2)} ({g(r, 3)})", f"BC {g(r, 13)} {g(r, 14)}% ICMS {g(r, 15)}",
                        "sem crédito (as outras notas do fornecedor são do Simples sem permissão de crédito)", nd)
                for n in (13, 14, 15):
                    _s(r, n, "0")
                _s(r, 10, (g(r, 10)[:1] or "0") + "90")
            self.s._efeito("Fornecedor do Simples sem permissão de crédito", 0.0, -icms)
            self.possiveis[ch] = dict(valor=round(icms, 2), tirado=True, motivo=f"Estava com crédito de {fv(icms)}, e saiu: as "
                                      "outras notas do fornecedor são do Simples sem permissão de crédito (CSOSN 102). Importe o XML para "
                                      "confirmar.")
            return []
        if regime == "sim" and al < 6 or not regime and 1 <= al <= 5 and all(a not in (4.0,) for a in aliqs):
            self._nota(ch, "conferir", "O crédito é o que estava no SPED. A nota não está nas planilhas nem nos XMLs, e o fornecedor não "
                       "teve este crédito nos SPED anteriores: confirme pelo XML ou pelas informações complementares.", True)
            return itens
        return []

    def _com_nota(self, d, x, itens, cnpj, acao):
        da_nota = self.s.itens(x["chave"])
        sn = [i for i in da_nota if len(i["cst_icms"] or "") == 4]
        if not sn:
            return []
        par = self.s._par_itens(d, x)
        if par is not None:
            itens = [r for r in itens if len(par[id(r)]["cst_icms"] or "") == 4]
        elif len(sn) != len(da_nota):
            return []
        permitido, ch = round(sum(i["vl_cred_sn"] or 0.0 for i in sn), 2), x["chave"]
        pode = any(i["cst_icms"][1:] in PERMITE for i in sn)
        h = self.hist.get(cnpj)
        if not itens:
            if pode and not permitido and x.get("cred_sn_txt") == "nao":
                self.possiveis[ch] = dict(valor=None, tirado=False, definitivo=True, motivo="O CSOSN permitiria crédito, mas o texto da "
                                          "própria nota diz que ela não gera direito a crédito de ICMS: fica sem.")
            elif pode and not permitido and x.get("cred_sn_txt"):
                self.possiveis[ch] = dict(valor=None, tirado=False, motivo="O XML foi lido e não traz o valor do crédito, nem nos itens nem nas "
                                          "informações complementares: fica sem crédito, salvo se o fornecedor informar o valor.")
            elif pode and not permitido:
                v = round(sum((i["vl_item"] or 0.0) - (i["vl_desc"] or 0.0) for i in sn if i["cst_icms"][1:] in PERMITE)
                          * h["aliq"] / 100, 2) if h else None
                self.possiveis[ch] = dict(valor=v, tirado=False, motivo="A nota permite crédito (CSOSN 101), mas a planilha não traz o "
                                          "valor" + (f": seriam cerca de {fv(v)} pela alíquota de {h['mes']} ({fv(h['aliq'])}%)" if v else "")
                                          + ". Importe o XML: o programa lê o crédito nas informações complementares.")
            return []
        icms = round(sum(num(g(r, 15)) for r in itens), 2)
        if permitido and abs(icms - permitido) <= 0.05:
            self._nota(ch, "nota", "Crédito permitido informado na nota.")
        elif permitido:
            self._nota(ch, "conferir", f"A nota permite {fv(permitido)}, e o SPED ficou com {fv(icms)}"
                       + (": mantido por você." if acao == "manter" else "."), True)
        else:
            bc = sum(num(g(r, 13)) for r in itens)
            al = icms / bc * 100 if bc else 0.0
            if pode and h and abs(al - h["aliq"]) <= 0.05:
                self._nota(ch, "historico", f"A planilha não traz o valor do crédito, mas a alíquota é a mesma do SPED de {h['mes']}.")
            else:
                self._nota(ch, "conferir", "O crédito é o que estava no SPED: a planilha não traz o valor. Confirme pelo XML ou pelas "
                           "informações complementares.", True)
        return itens

    def _nota(self, ch, origem, motivo, conferir=False):
        # a validação passa mais de uma vez pela nota: vale o que a primeira volta disse
        self.obs.setdefault(ch, dict(origem=origem, motivo=motivo, conferir=conferir))

    # -------------------------------------------------------------- lista para a tela, o Excel e a DCIP
    def lista(self, L, doc: dict) -> dict:
        from .correcao_validacao import ref_nota
        notas, possiveis = [], []
        for i, filhos in documentos(L):
            c = L[i]
            if g(c, 2) != "0" or g(c, 6) in CANC:
                continue
            aj = [L[j] for j in filhos if L[j][0] == "C197" and g(L[j], 2) == COD]
            ch = g(c, 9)
            if not aj and ch not in self.possiveis:
                continue
            nome, cnpj = doc.get(g(c, 4), ("", ""))
            iso = lambda v: v.isoformat() if v else ""  # noqa: E731
            linha = dict(numero=g(c, 8), serie=g(c, 7), chave=ch, nome=nome, doc=cnpj, data=iso(data(g(c, 10))), entrada=iso(data(g(c, 11))),
                         vl=round(num(g(c, 12)), 2), ref="SEFAZ#" + ch, ref_nota=ref_nota(c), acao=(self.s.esc.get(ch) or {}).get("acao", ""))
            if aj:
                bc, icms = (round(sum(num(g(r, n)) for r in aj), 2) for n in (5, 7))
                notas.append(dict(linha, base=bc, aliq=round(icms / bc * 100, 2) if bc else 0.0, icms=icms, **self.obs.get(
                    ch, dict(origem="sped", motivo="Já estava no SPED como crédito do Simples.", conferir=False))))
            else:
                possiveis.append(dict(linha, **self.possiveis[ch]))
        ordem = lambda z: (z["data"], z["numero"].zfill(9))  # noqa: E731
        return dict(codigo=COD, n=len(notas), base=round(sum(z["base"] for z in notas), 2), icms=round(sum(z["icms"] for z in notas), 2),
                    notas=sorted(notas, key=ordem), possiveis=sorted(possiveis, key=ordem))
