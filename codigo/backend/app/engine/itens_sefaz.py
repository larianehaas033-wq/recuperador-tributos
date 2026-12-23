"""Itens das compras comparados com os da nota autorizada na SEFAZ (Validar SPED).

Regra da Lariane (23/12/2026, corrige a da 2.1.29): o produto do cliente (código, descrição, cadastro, unidade) fica como veio no
SPED. O programa só confere se é o mesmo produto da nota (código de barras, NCM, nome, quantidade e valor) e mostra a diferença,
que vira lista para o cliente corrigir no sistema dele. Sozinho, corrige só o valor do item, que tem de fechar com a nota.

Para as notas que a pessoa escolher na tela (uma, várias ou todas), o item passa a ser o da nota:
- C170, campo 04 (DESCR_COMPL): a descrição do item como está na nota (é para isso que o campo existe no Guia Prático);
- produto: quando o código do SPED é de outro produto, o item passa para o cadastro certo: o que tem o mesmo código de barras,
  o que o mesmo produto do fornecedor já usa neste arquivo ou, sem nenhum, um cadastro novo com os dados da nota
  ("<8 dígitos do CNPJ>-<código do fornecedor>", sempre o mesmo, para não repetir o produto todo mês);
- NCM: o 0200 acompanha a nota. Se outra nota do mês usa o cadastro com outro NCM, ou o cadastro serve ao inventário, só o item
  que discorda vai para um cadastro próprio;
- unidade e quantidade: as da nota. A unidade que não é a do cadastro ganha a conversão (0220), com o fator que o próprio SPED
  já usava.

O que veio no arquivo fica em DATA_DIR/itens_sefaz/<cnpj>_<AAAA-MM>.json. A cópia corrigida, quando volta para validar, é
posta como veio e refeita: assim o que as versões 2.1.29 e 2.1.30 trocaram sozinhas volta ao produto do cliente.
"""
from __future__ import annotations

import json
import re
import unicodedata
from collections import Counter, defaultdict
from difflib import SequenceMatcher
from pathlib import Path

from .validador_sped import CANC, cest_existe, data, documentos, g, num

PREFIXO = "PRODUTOS#"
CAMPOS_ITEM = {"cod": 3, "compl": 4, "qtd": 5, "un": 6, "vl": 7}
CAMPOS_NCM = (8, 10, 13)                  # COD_NCM, COD_GEN e CEST do 0200
FILHOS = ("0205", "0206", "0210", "0220", "0221")
UNIDADES = {"UN": "UNIDADE", "UNID": "UNIDADE", "UND": "UNIDADE", "KG": "QUILO", "CX": "CAIXA", "PCT": "PACOTE", "PC": "PECA",
            "PT": "PACOTE", "FD": "FARDO", "DZ": "DUZIA", "L": "LITRO", "LITRO": "LITRO", "GF": "GARRAFA",
            "SC": "SACO", "BD": "BANDEJA", "DP": "DISPLAY", "RL": "ROLO", "MT": "METRO", "M": "METRO", "M3": "METRO CUBICO"}
LIMITE = 400
TROCAR = "usar_sefaz"


# ------------------------------------------------------------------ memória
def _arq(cnpj: str, per: str) -> Path:
    from .. import config
    return config.DATA_DIR / "itens_sefaz" / f"{re.sub(r'[^0-9A-Za-z]', '', cnpj or 'x')}_{per}.json"


def memoria(cnpj: str, per: str) -> dict:
    vazia = dict(notas={}, desfeitas={}, cad={}, ncm={}, conv=[], novos=[], equiv={}, trocar=[])
    try:
        return {**vazia, **json.loads(_arq(cnpj, per).read_text(encoding="utf-8"))}
    except (OSError, ValueError, TypeError):
        return vazia


def _gravar(cnpj: str, per: str, m: dict) -> None:
    p = _arq(cnpj, per)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")


def lembradas(cnpj: str, per: str) -> dict:
    """Notas em que a pessoa escolheu usar os itens da SEFAZ, numa validação anterior do mesmo mês."""
    return {PREFIXO + ch: dict(acao=TROCAR) for ch in memoria(cnpj, per)["trocar"]}


def equivalentes(cnpj: str, per: str) -> dict:
    """Código que o item recebeu -> código que tinha, quando os dois são a mesma mercadoria para o imposto (mesmo NCM ou
    mesmo produto): o que se sabe das vendas e dos meses anteriores de um vale para o outro."""
    return memoria(cnpj, per)["equiv"]


def conferir(ref: str, e: dict) -> str | None:
    ok = (e or {}).get("acao") in (TROCAR, "manter", "corrigir") and re.fullmatch(r"[0-9A-Z]{44}", ref[len(PREFIXO):])
    return None if ok else "Itens da SEFAZ: decisão desconhecida."


# ------------------------------------------------------------------ é o mesmo produto?
def _palavras(s: str) -> list[str]:
    t = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return re.findall(r"[A-Z]+|\d+", t)


def semelhanca(a: str, b: str) -> float:
    """0 a 1: quanto do nome mais curto aparece no outro, aceitando abreviação (REFRIG x REFRIGERANTE)."""
    pa, pb = _palavras(a), _palavras(b)
    wa, wb = ([w for w in p if len(w) > 2 and w.isalpha()] for p in (pa, pb))
    if not wa or not wb:
        return SequenceMatcher(None, "".join(pa), "".join(pb)).ratio()

    def melhor(x, outras):
        n = 0.0
        for y in outras:
            if x.startswith(y) or y.startswith(x):
                return 1.0
            if len(x) > 3 and x[:4] == y[:4]:
                n = max(n, 0.9)
            elif n < 0.9 and x[0] == y[0]:
                r = SequenceMatcher(None, x, y).ratio()
                n = max(n, r if r > 0.72 else 0.0)
        return n
    return max(sum(melhor(x, wb) for x in wa) / len(wa), sum(melhor(x, wa) for x in wb) / len(wb))


def _gtins(i: dict) -> set[str]:
    return {x.lstrip("0") for x in (i.get("gtin") or "", i.get("gtin_trib") or "") if x.isdigit() and len(x) >= 8} - {""}


def mesmo_produto(descr: str, ncm: str, eans: set[str], i: dict) -> bool:
    """O cadastro do SPED é o produto da nota? O código de barras decide; sem ele, o NCM e o nome. Na dúvida é outro: o
    cadastro com os dados da nota nunca contraria a SEFAZ."""
    if eans & _gtins(i):
        return True
    s, n = semelhanca(descr, i["descricao"]), i["ncm"] or ""
    return s >= (0.35 if ncm == n else 0.5 if ncm[:4] == n[:4] else 0.6)


def _un(u: str) -> str:
    return re.sub(r"[|\s]+", "", (u or "").upper())[:6]


def _fq(v: float, dec: int) -> str:
    t = f"{v:.{dec}f}".rstrip("0").rstrip(".")
    return t.replace(".", ",") or "0"


# ------------------------------------------------------------------ correção
class ItensSefaz:
    """Usado pela validação antes das outras regras (aplicar) e depois delas (fim), com as notas de sefaz_sped.Sefaz."""

    def __init__(self, sefaz, escolhas: dict, simular: bool = False):
        """simular: troca todas as notas numa cópia do arquivo, sem gravar nada, só para saber o que está diferente."""
        self.s, self.escolhas, self.simular = sefaz, escolhas, simular
        for k in [k for k, e in escolhas.items() if k.startswith(PREFIXO) and e.get("acao") != TROCAR]:
            del escolhas[k]                    # "manter como veio" das versões 2.1.29 e 2.1.30: agora é o normal
        self.trocar = {k[len(PREFIXO):] for k in escolhas if k.startswith(PREFIXO)}
        self.velha = v = memoria(sefaz.cnpj, sefaz.per)
        # o que veio em cada nota continua guardado: uma cópia trocada antes, por qualquer versão, ainda pode voltar para validar
        self.antigas = self._juntar(v["desfeitas"], v["notas"])
        self.m = dict(notas={}, desfeitas=self.antigas, cad=dict(v["cad"]),
                      ncm=dict(v["ncm"]), conv=list(v["conv"]), novos=list(v["novos"]), equiv={}, trocar=sorted(self.trocar))
        self.fica: dict[str, str] = {}         # código -> NCM que o cadastro terá no fim
        self.ncm: dict[str, dict] = {}         # código -> item da nota que dá o NCM novo do cadastro
        self.registros: dict[str, dict] = {}   # chave -> dados da nota para a lista
        self.sem_par: list[dict] = []          # nota cujos itens não correspondem um a um
        self.sem_itens: list[dict] = []        # nota sem planilha nem XML
        self._completar_gtin()

    @staticmethod
    def _juntar(a: dict, b: dict) -> dict:
        """Itens guardados de duas validações: campo -> [o que veio, todos os valores que o programa já pôs no lugar]."""
        out = {}
        for ch in {**a, **b}:
            ia, ib = ((x.get(ch) or {}).get("itens") or {} for x in (a, b))
            out[ch] = dict(itens={n: {c: list(dict.fromkeys([*ib.get(n, {}).get(c, ())[:1], *ia.get(n, {}).get(c, ()), *ib.get(n, {}).get(c, ())]))
                                      for c in CAMPOS_ITEM if c in ia.get(n, {}) or c in ib.get(n, {})} for n in {**ia, **ib}})
        return out

    def _guardar(self) -> None:
        if not self.simular:
            _gravar(self.s.cnpj, self.s.per, self.m)

    # -------------------------------------------------------------- código de barras das planilhas já importadas
    def _completar_gtin(self) -> None:
        """Planilha importada antes da 2.1.29: o código de barras não era guardado. Lê de novo do arquivo, se ainda existe."""
        con, emp = self.s.con, self.s.emp
        falta = con.execute(
            "SELECT DISTINCT a.id, a.caminho FROM itens_nota i JOIN notas_fiscais n ON n.id=i.nota_id JOIN arquivos_sped a ON "
            "a.id=i.arquivo_id WHERE i.empresa_id=? AND i.origem='XML' AND i.periodo=? AND i.gtin IS NULL AND n.ind_emit='1'",
            (emp, self.s.per)).fetchall()
        for a in falta:
            p = Path(a["caminho"] or "")
            if a["caminho"] and p.suffix.lower() in (".xlsx", ".xlsm") and p.is_file():
                from ..parsers.dfe_excel import ler_planilha_dfe
                try:
                    con.executemany(
                        "UPDATE itens_nota SET gtin=?, gtin_trib=?, cest=? WHERE arquivo_id=? AND chave=? AND num_item=?",
                        [(x["gtin"], x["gtin_trib"], x["cest"], a["id"], n["chave"], x["num_item"]) for n in ler_planilha_dfe(p)
                         for x in n["itens"]])
                except Exception:              # sem o código de barras a comparação segue pelo NCM e pelo nome
                    pass
            con.execute("UPDATE itens_nota SET gtin='' WHERE arquivo_id=? AND gtin IS NULL", (a["id"],))
        self.sem_gtin = not con.execute(
            "SELECT 1 FROM itens_nota i JOIN notas_fiscais n ON n.id=i.nota_id WHERE i.empresa_id=? AND i.origem='XML' AND "
            "i.periodo=? AND n.ind_emit='1' AND i.gtin<>'' LIMIT 1", (emp, self.s.per)).fetchone()

    # -------------------------------------------------------------- volta a cópia corrigida ao que veio do sistema
    def restaurar(self, L) -> None:
        m, c170 = dict(self.velha, notas=self.antigas), {}
        if not m["notas"]:
            return
        for i, filhos in documentos(L):
            ch = g(L[i], 9)
            if ch in m["notas"]:
                for j in filhos:
                    if L[j][0] == "C170" and g(L[j], 2) in m["notas"][ch]["itens"]:
                        c170[ch, g(L[j], 2)] = (L[j], [L[k] for k in filhos if L[k][0] == "C197"], L[i])

        def igual(k) -> bool:                   # o item está como o programa deixou; a descrição da nota é a marca mais segura
            q = m["notas"][k[0]]["itens"][k[1]]
            q = {"compl": q["compl"]} if "compl" in q else q
            return any(v and g(c170[k][0], CAMPOS_ITEM[c]).strip() == v.strip() for c, p in q.items() for v in p[1:])
        if not any(igual(k) for k in c170):
            return                              # é um arquivo novo do sistema do cliente, não a nossa cópia
        for (ch, n), (r, ajustes, c) in c170.items():
            for campo, par in m["notas"][ch]["itens"][n].items():
                antes, depois = par[0], g(r, CAMPOS_ITEM[campo])
                if depois.strip() in [v.strip() for v in par[1:]]:
                    self._por(r, CAMPOS_ITEM[campo], antes)
                    if campo == "cod":
                        for a in ajustes:
                            if g(a, 4) == depois:
                                self._por(a, 4, antes)
                        self._decisoes(c, depois, antes, ())
        tem, usados = self._cadastro(L), {g(r, 3) for r in L if r[0] == "C170"} | self._fixos(L)
        for cod, (antes, depois) in m["ncm"].items():
            p = tem.get(cod)
            if p and [g(p, n) for n in CAMPOS_NCM] == depois:
                for n, v in zip(CAMPOS_NCM, antes):
                    self._por(p, n, v)
        tirar, atual, conv = set(), "", {tuple(x) for x in m["conv"]}
        for i, r in enumerate(L):
            if r[0] == "0200":
                atual = g(r, 2)
            if r[0] in ("0200", *FILHOS) and atual in m["novos"] and atual not in usados \
                    or r[0] == "0220" and (atual, g(r, 2)) in conv:
                tirar.add(i)
        L[:] = [r for i, r in enumerate(L) if i not in tirar]
        novos = [linha for cod, linhas in m["cad"].items() if cod not in tem and cod in usados for linha in linhas]
        if novos:
            pos = self._pos_0200(L)
            L[pos:pos] = [list(x) for x in novos]

    @staticmethod
    def _por(r: list, n: int, v: str) -> None:
        while len(r) < n:
            r.append("")
        r[n - 1] = v

    @staticmethod
    def _cadastro(L) -> dict:
        return {g(r, 2): r for r in L if r[0] == "0200"}

    @staticmethod
    def _pos_0200(L) -> int:
        antes = {"0000", "0001", "0002", "0005", "0015", "0100", "0150", "0175", "0190", "0200", *FILHOS}
        return max((i + 1 for i, r in enumerate(L) if r[0] in antes), default=1)

    @staticmethod
    def _fixos(L) -> set:
        """Produtos do inventário, do estoque e de composição: o cadastro deles não muda."""
        return {g(r, 2) for r in L if r[0] in ("H010", "0210", "0221", "K200", "K220", "K230", "K250", "1105")} | {
            g(r, 3) for r in L if r[0] in ("K220", "K235", "K255")}

    # -------------------------------------------------------------- correção
    def _notas(self, L, so: set | None):
        """(linha do C100, filhos, nota da SEFAZ) das compras de fornecedor."""
        for i, filhos in documentos(L):
            c = L[i]
            if g(c, 2) != "0" or g(c, 3) != "1" or g(c, 5) != "55" or g(c, 6) in CANC or so is not None and g(c, 9) not in so:
                continue
            c170 = [L[j] for j in filhos if L[j][0] == "C170"]
            if not c170:
                continue
            x = self.s.notas.get(g(c, 9))
            if x is None or not x["n_itens"]:
                self.sem_itens.append(self._dados(L, c, x))
            elif not x["cancelada"] and not x["espelho"]:
                yield c, c170, [L[j] for j in filhos if L[j][0] == "C197"], x

    def _dados(self, L, c, x) -> dict:
        if not hasattr(self, "_part"):
            self._part = {g(r, 2): (g(r, 5) or g(r, 6), g(r, 3)) for r in L if r[0] == "0150"}
        doc, nome = self._part.get(g(c, 4)) or (x["cnpj_part"] if x else "", "")
        dt = data(g(c, 10))
        return dict(chave=g(c, 9), numero=g(c, 8), doc=doc, nome=nome or self.s._nome(doc), data=dt.isoformat() if dt else "",
                    vl=num(g(c, 12)))

    def aplicar(self, L, so: set | None = None) -> None:
        """so = chaves das notas que o programa acabou de lançar: já são da SEFAZ, então só entram na comparação."""
        if so is None:
            self.restaurar(L)
        if not self.simular:
            if so is None:
                self.sim = ItensSefaz(self.s, json.loads(json.dumps(self.escolhas)), simular=True)
            self.sim._tratar([list(r) for r in L], so)
            if so is not None:
                return
        self._tratar(L, so)

    def _tratar(self, L, so: set | None) -> None:
        self.L, self.fixos = L, self._fixos(L)
        self.cad, self.eans, self.conv = self._cadastro(L), defaultdict(set), defaultdict(dict)
        atual = ""
        for r in L:
            if r[0] == "0200":
                atual = g(r, 2)
                self.eans[atual] |= {g(r, 4).lstrip("0")} - {""}
            elif r[0] == "0220":
                self.conv[atual][g(r, 2)] = num(g(r, 3))
                self.eans[atual] |= {g(r, 4).lstrip("0")} - {""}
        self.por_ean = defaultdict(set)
        for cod, q in self.eans.items():
            for e in q:
                self.por_ean[e].add(cod)
        self.novos, self.novas_conv = {}, defaultdict(list)

        pares = []                              # (C100, C170, C197 da nota, nota, item da nota, código certo é o do SPED?)
        intocadas = set()                       # códigos de notas que ficam como vieram: o NCM do cadastro continua valendo
        for c, c170, ajustes, x in list(self._notas(L, so)):
            itens = {self._n(i["num_item"]): i for i in self.s.itens(x["chave"])}
            if len(itens) != len(c170) or {self._n(g(r, 2)) for r in c170} != set(itens):
                self.sem_par.append(self._dados(L, c, x))
                intocadas |= {g(r, 3) for r in c170}
                continue
            self.registros[x["chave"]] = self._dados(L, c, x)
            if not self.simular and x["chave"] not in self.trocar:
                intocadas |= {g(r, 3) for r in c170}
                for r in c170:
                    i, antes = itens[self._n(g(r, 2))], g(r, 7)
                    self._valor(r, i)
                    if g(r, 7) != antes:
                        self.m["notas"].setdefault(x["chave"], dict(itens={}))["itens"][g(r, 2)] = dict(vl=[antes, g(r, 7)])
                continue
            for r in c170:
                i, p = itens[self._n(g(r, 2))], self.cad.get(g(r, 3))
                ok = bool(p) and mesmo_produto(g(p, 3), g(p, 8), self.eans[g(r, 3)], i)
                pares.append([c, r, ajustes, x, i, ok])
        self._ncm_do_mes(pares, intocadas)
        self.do_fornecedor, da_nota = defaultdict(set), defaultdict(list)
        for c, r, _, x, i, ok in pares:
            da_nota[id(c)].append(r)
            if ok and i["cod_item"]:
                self.do_fornecedor[x["cnpj_part"], i["cod_item"]].add(g(r, 3))
        for c, r, ajustes, x, i, ok in pares:
            self._item(c, r, ajustes, x, i, ok, da_nota[id(c)])
        self._inserir(L)
        self._guardar()

    @staticmethod
    def _n(v) -> int | str:
        t = str(v or "").strip()
        return int(t) if t.isdigit() else t

    def _ncm_do_mes(self, pares, intocadas) -> None:
        """NCM de cada cadastro que continua: o das notas do mês. Discordando entre elas, vale o que já estava ou o mais
        comum, e o item das outras vai para um cadastro próprio (ok passa a False)."""
        votos = defaultdict(Counter)
        for _, r, _, _, i, ok in pares:
            if ok and re.fullmatch(r"\d{8}", i["ncm"] or "") and int(i["ncm"]):
                votos[g(r, 3)][i["ncm"]] += 1
        fica = self.fica
        for cod, q in votos.items():
            if cod in fica:                     # nota lançada pelo programa: segue o que as outras já decidiram
                continue
            atual = g(self.cad[cod], 8)
            fica[cod] = atual if atual in q or cod in self.fixos or cod in intocadas else min(q, key=lambda n: (-q[n], n))
        for p in pares:
            r, i = p[1], p[4]
            cod = g(r, 3)
            if not p[5] or cod not in fica or not re.fullmatch(r"\d{8}", i["ncm"] or "") or not int(i["ncm"]):
                continue
            if i["ncm"] != fica[cod]:
                p[5] = None                     # o mesmo produto, com NCM diferente do cadastro que fica
            elif g(self.cad[cod], 8) != i["ncm"]:
                self.ncm.setdefault(cod, i)

    def _codigo_certo(self, x, i, velho: str, un: str, mesmo) -> str:
        """Código do produto da nota: outro cadastro com o mesmo código de barras e o mesmo NCM, ou um novo."""
        if mesmo is not None:
            serve = lambda c: (c != velho and c in self.cad and self.fica.get(c, g(self.cad[c], 8)) == i["ncm"]  # noqa: E731
                               and un in (g(self.cad[c], 6), *self.conv[c]))
            for q in ({c for e in _gtins(i) for c in self.por_ean.get(e, ())},
                      self.do_fornecedor.get((x["cnpj_part"], i["cod_item"]), ())):
                achados = {c for c in q if serve(c)}
                if len(achados) == 1:
                    return achados.pop()
        base = re.sub(r"[|\s]+", " ", f"{(x['cnpj_part'] or '')[:8]}-{i['cod_item'] or i['num_item']}").strip()[:60].strip()
        for cod in (base, f"{base[:51]}-{i['ncm']}", f"{base[:44]}-{i['ncm']}-{un}"):
            p = self.novos.get(cod) or self.cad.get(cod)
            if p is None:
                self._criar(cod, x, i, un)
                return cod
            if g(p, 8) == (i["ncm"] or "") and g(p, 6) == un:
                return cod
        return cod

    def _criar(self, cod, x, i, un) -> None:
        cest = i.get("cest") or ""
        ref = data(g(self.L[0], 4))
        gtin = next((e for e in (i.get("gtin") or "", i.get("gtin_trib") or "") if e.isdigit() and len(e) in (8, 12, 13, 14)
                     and int(e) and not self.por_ean.get(e.lstrip("0"))), "")
        if gtin:
            self.por_ean[gtin.lstrip("0")].add(cod)
        ncm = i["ncm"] if re.fullmatch(r"\d{8}", i["ncm"] or "") else ""
        self.novos[cod] = ["0200", cod, self._texto(i["descricao"])[:200].strip() or cod, gtin, "", un, "00", ncm, "", ncm[:2], "", "",
                           cest if cest and cest_existe(cest, ref) else ""]

    @staticmethod
    def _texto(t: str) -> str:
        return re.sub(r"[|\s]+", " ", t or "").strip()

    def _item(self, c, r, ajustes, x, i, ok, da_nota) -> None:
        antes = {k: g(r, n) for k, n in CAMPOS_ITEM.items()}
        velho, un, p = antes["cod"], _un(i["unidade"]) or antes["un"], self.cad.get(antes["cod"])
        texto = self._texto(i["descricao"])
        if texto and not antes["compl"].startswith(texto[:255].strip()):      # o complemento que já veio (infAdProd) fica depois
            self._por(r, 4, (f"{texto} - {antes['compl']}" if antes["compl"].strip() else texto)[:255].strip())
        q, v = i["qtd"] or 0.0, i["vl_item"] or 0.0
        q0 = num(antes["qtd"])
        if not ok:
            cod = self._codigo_certo(x, i, velho, un, ok)
            if cod != velho:
                self._por(r, 3, cod)
                if p is not None:
                    self._guardar_cadastro(velho)
                if ok is None or p is not None and g(p, 8) == i["ncm"]:
                    self.m["equiv"][cod] = velho
                for a in ajustes:
                    if g(a, 4) == velho:
                        self._por(a, 4, cod)
                self._decisoes(c, velho, cod, da_nota)
            p = self.novos.get(cod) or self.cad.get(cod)
        if q > 0 and un and p is not None and (un == antes["un"] or self._converter(g(r, 3), p, antes, un, self._razao(q0, q), velho)):
            self._por(r, 6, un)
            if abs(q0 - q) > 0.0005:
                self._por(r, 5, _fq(q, 5))
        self._valor(r, i)
        dif = {k: [antes[k], g(r, n)] for k, n in CAMPOS_ITEM.items() if antes[k] != g(r, n)}
        if not dif:
            return
        nota = self.m["notas"].setdefault(x["chave"], dict(itens={}))
        dif["info"] = dict(cod_sped=velho, xcod=i["cod_item"] or "", xdescr=texto, xncm=i["ncm"] or "", ncm=g(self.cad.get(velho), 8)
                           if velho in self.cad else "", descr=g(self.cad.get(velho), 3) if velho in self.cad else "",
                           vl=v, outro=ok is False and g(r, 3) != velho)
        nota["itens"][g(r, 2)] = dif

    def _valor(self, r, i) -> None:
        """Valor do item igual ao da nota (aceita o valor já com o desconto)."""
        from .sefaz_sped import Sefaz
        vl, v = num(g(r, 7)), i["vl_item"] or 0.0
        if not Sefaz._mesmo_valor(vl, i) and not Sefaz._mesmo_valor(vl - num(g(r, 8)), i) and abs(vl - v + (i["vl_desc"] or 0.0)) > 0.05:
            self._por(r, 7, f"{v:.2f}".replace(".", ","))

    def _guardar_cadastro(self, cod: str) -> None:
        if cod in self.m["cad"]:
            return
        i = next(k for k, r in enumerate(self.L) if r is self.cad[cod])
        j = i + 1
        while j < len(self.L) and self.L[j][0] in FILHOS:
            j += 1
        self.m["cad"][cod] = [list(r) for r in self.L[i:j]]

    @staticmethod
    def _razao(sped: float, nota: float) -> float:
        """Quantidade do SPED / da nota; 1 quando a diferença é só o arredondamento (litros de combustível)."""
        if sped <= 0 or abs(sped / nota - 1) < 0.005 or sped == int(sped) and nota != int(nota) and abs(sped - nota) < 1:
            return 1.0
        return sped / nota

    def _converter(self, cod, p, antes, un, razao, velho) -> bool:
        """A unidade da nota no cadastro: True quando ela é a do cadastro ou tem conversão. O fator é o que o SPED já usava
        para a unidade dele; razao = quantidade do SPED / quantidade da nota."""
        inv = g(p, 6)
        if cod != velho:                        # produto trocado: não há conversão a aproveitar
            f = 1.0
        elif antes["un"] == inv:
            f = razao
        elif antes["un"] in self.conv[cod]:
            f = self.conv[cod][antes["un"]] * razao
        else:
            return False
        if un == inv:
            return abs(f - 1) < 1e-6
        f = round(f, 6)
        if un in self.conv[cod]:
            return abs(self.conv[cod][un] - f) < 1e-6
        if f <= 0:
            return False
        self.conv[cod][un] = f
        self.novas_conv[cod].append(["0220", un, _fq(f, 6), ""])
        if [cod, un] not in self.m["conv"]:
            self.m["conv"].append([cod, un])
        return True

    def _decisoes(self, c, velho, novo, da_nota) -> None:
        """A decisão de uso e consumo tomada na linha acompanha o item para o código certo."""
        from .correcao_validacao import _sem_part, ref_nota
        nota, ainda = _sem_part(ref_nota(c)), any(g(r, 3) == velho for r in da_nota)
        for k in [k for k in self.escolhas if k.endswith(f"#UC|{velho}") and _sem_part(k.split("#", 1)[0]) == nota]:
            nk = f"{k.split('#', 1)[0]}#UC|{novo}"
            if nk not in self.escolhas:
                self.escolhas[nk] = json.loads(json.dumps(self.escolhas[k]))
            if not ainda:
                del self.escolhas[k]

    def _inserir(self, L) -> None:
        for cod, linhas in self.novas_conv.items():
            if cod in self.novos:
                continue
            i = next(k for k, r in enumerate(L) if r is self.cad[cod]) + 1
            while i < len(L) and L[i][0] in ("0205", "0206", "0210", "0220"):
                i += 1
            L[i:i] = linhas
        if self.novos:
            pos = self._pos_0200(L)
            L[pos:pos] = [x for cod, r in self.novos.items() for x in (r, *self.novas_conv.get(cod, ()))]
            self.m["novos"] += [cod for cod in self.novos if cod not in self.m["novos"]]
        tem = {g(r, 2) for r in L if r[0] == "0190"}
        faltam = sorted({g(r, 6) for r in L if r[0] in ("0200", "C170")} | {g(r, 2) for r in L if r[0] == "0220"})
        pos = max((k + 1 for k, r in enumerate(L) if r[0] in ("0000", "0001", "0002", "0005", "0015", "0100", "0150", "0175",
                                                              "0190")), default=1)
        L[pos:pos] = [["0190", u, UNIDADES.get(u, u)] for u in faltam if u and u not in tem and u in self._usadas()]

    def _usadas(self) -> set:
        """Unidades que este módulo pôs no arquivo (as outras seguem a regra geral de cadastro que falta)."""
        return {v["un"][1] for n in self.m["notas"].values() for v in n["itens"].values() if "un" in v} | {
            g(r, 6) for r in self.novos.values()} | {u for _, u in self.m["conv"]}

    @staticmethod
    def conferir_vinculos(lan) -> None:
        for (doc, cod), m in list(lan.de_para.items()):
            i = next((d for x in lan.xml.values() if x["cnpj_part"] == doc for d in lan.xitens.get(x["chave"], {}).values()
                      if d["cod_item"] == cod), None)
            p = lan.cod_0200.get(m[0])
            if i and p and not mesmo_produto(g(p, 3), g(p, 8), {g(p, 4).lstrip("0")} - {""}, i):
                del lan.de_para[doc, cod]

    # -------------------------------------------------------------- depois das outras regras
    def fim(self, c) -> None:
        """NCM do cadastro e tipo do produto novo: por último, para não mexer nas regras das vendas, que usam o cadastro."""
        usos = defaultdict(set)
        for r in c.L:
            if r[0] == "C170":
                usos[g(r, 3)].add(g(r, 11)[1:])
        for r in c.L:
            if r[0] != "0200":
                continue
            cod = g(r, 2)
            if cod in self.m["novos"] and usos.get(cod):
                u = usos[cod]
                tipo = ("07" if u <= {"556", "407"} else "08" if u <= {"551", "406"} else "99" if u <= {"908", "909", "949"}
                        else "00")
                if g(r, 7) != tipo:
                    self._por(r, 7, tipo)
            i = self.ncm.get(cod)
            if i is None or g(r, 8) == i["ncm"]:
                continue
            antes = [g(r, n) for n in CAMPOS_NCM]
            cest = i.get("cest") or ""
            if not cest or not cest_existe(cest, data(g(c.L[0], 4))):
                cest = antes[2] if antes[0][:4] == i["ncm"][:4] else ""
            for n, v in zip(CAMPOS_NCM, (i["ncm"], i["ncm"][:2] if antes[1] else "", cest)):
                self._por(r, n, v)
            self.m["ncm"][cod] = [antes, [g(r, n) for n in CAMPOS_NCM]]
            c.mudou("SEFAZ_NCM", r, f"COD_NCM ({cod})", antes[0], f"{i['ncm']} (como na nota da SEFAZ)")
        self._guardar()

    def registrar(self, c) -> None:
        """O que mudou, no relatório da validação (uma linha por item; descrição e unidade, uma linha por nota)."""
        for ch, n in self.m["notas"].items():
            nd = self.registros[ch]["numero"]
            for k, v in n["itens"].items():
                if "cod" in v:
                    c.mudou("SEFAZ_PRODUTO", ["C170"], f"item {k}", f"{v['cod'][0]} {v['info']['descr']} (NCM {v['info']['ncm']})",
                            f"{v['cod'][1]} {v['info']['xdescr']} (NCM {v['info']['xncm']}), como na nota da SEFAZ", nd)
                for campo, nome in (("qtd", "quantidade"), ("vl", "valor")):
                    if campo in v:
                        c.mudou("SEFAZ_ITEM", ["C170"], f"item {k}: {nome}", v[campo][0], v[campo][1] + " (como na nota)", nd)
            un = [v["un"] for v in n["itens"].values() if "un" in v]
            if un:
                c.mudou("SEFAZ_ITEM", ["C170"], f"unidade de {len(un)} item(ns)", ", ".join(sorted({a for a, _ in un})),
                        ", ".join(sorted({b for _, b in un})) + " (como na nota)", nd)

    # -------------------------------------------------------------- tela e Excel
    def linhas(self) -> list[dict]:
        """Um registro por item com produto, NCM, quantidade, valor ou unidade diferente da nota (na simulação)."""
        out = []
        for ch, n in self.m["notas"].items():
            d = self.registros[ch]
            for k, v in n["itens"].items():
                o = v["info"]
                tipos = (["produto"] if o["outro"] else []) + (["ncm"] if o["ncm"] != o["xncm"] and not o["outro"] else []) + [
                    t for t in ("qtd", "vl") if t in v] + (["un"] if "un" in v else [])
                if tipos:
                    out.append(dict(chave=ch, nota=d["numero"], data=d["data"], doc=d["doc"], fornecedor=d["nome"], item=k,
                                    tipos=tipos, novo=v["cod"][1] if "cod" in v else "", **o,
                                    qtd=v.get("qtd"), un=v.get("un"), valor=v.get("vl")))
        return out

    def quadro(self) -> dict:
        s, notas = self.sim, {}
        ls = s.linhas()
        for x in ls:
            x["trocada"] = x["chave"] in self.trocar
            if x["tipos"] == ["un"] and not x["trocada"]:
                continue
            n = notas.setdefault(x["chave"], dict(ref=PREFIXO + x["chave"], trocada=x["trocada"], itens=[], **{
                k: s.registros[x["chave"]][k] for k in ("chave", "numero", "nome", "data", "vl")}))
            n["itens"].append(x)
        for ch in self.trocar - set(notas):     # escolhida, mas só a descrição era diferente
            if ch in s.registros:
                notas[ch] = dict(ref=PREFIXO + ch, trocada=True, itens=[], **s.registros[ch])
        conta = lambda *t: dict(itens=sum(any(k in x["tipos"] for k in t) for x in ls),  # noqa: E731
                                notas=len({x["chave"] for x in ls if any(k in x["tipos"] for k in t)}))
        ordem = lambda n: (-sum("produto" in x["tipos"] for x in n["itens"]), n["data"], n["numero"])  # noqa: E731
        return dict(sem_gtin=self.sem_gtin, notas=sorted(notas.values(), key=ordem)[:LIMITE], conferidas=len(s.registros),
                    trocadas=len(self.trocar & set(s.registros)), produto=conta("produto"), ncm=conta("ncm"), qtd=conta("qtd"),
                    valor=conta("vl"), un=conta("un"), sem_par=s.sem_par, sem_itens=s._sem_repetir(), cliente=s.cliente(ls), linhas=ls)

    def _sem_repetir(self) -> list[dict]:
        return list({x["chave"] or x["numero"]: x for x in self.sem_itens}.values())

    @staticmethod
    def cliente(ls) -> list[dict]:
        """Vínculos que o cliente precisa corrigir no sistema dele: um por produto do fornecedor."""
        out = {}
        for x in ls:
            if "produto" in x["tipos"] or "ncm" in x["tipos"]:
                k = (x["doc"], x["xcod"], x["cod_sped"], x["xncm"])
                o = out.setdefault(k, dict({n: x[n] for n in ("doc", "fornecedor", "xcod", "xdescr", "xncm", "cod_sped", "descr",
                                                              "ncm", "outro")}, notas=[]))
                if x["nota"] not in o["notas"]:
                    o["notas"].append(x["nota"])
        return sorted(out.values(), key=lambda o: (not o["outro"], o["fornecedor"], o["xdescr"]))
