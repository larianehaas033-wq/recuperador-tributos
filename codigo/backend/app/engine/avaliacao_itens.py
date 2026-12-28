"""Avaliação item por item das notas da SEFAZ (planilhas do DF-e e XMLs) no Validar SPED: CFOP e CST contra a regra.

Regra da Lariane (22/12/2026): o programa corrige sozinho o que a regra mostra errado e bate com as planilhas; nenhuma correção
muda o ICMS das saídas. ICMS destacado sem precisar, por erro do cliente ou do fornecedor, continua no débito: é custo do cliente e
vira orientação para as próximas notas.

- NF-e própria: CST e CFOP errados são corrigidos no SPED, sem mexer em base, alíquota e ICMS. CC-e pode corrigir os dois, e a nota
  é escriturada já com a correção (Perguntas Frequentes da EFD ICMS/IPI 7.9, item 11.1.8.1).
- NFC-e: não tem CC-e. O SPED segue a nota autorizada, e o erro só aparece na orientação.
- Compra: o CST e o CFOP de entrada são da empresa (Perguntas Frequentes, item 1.11.1), então a correção é só no SPED.
"""
from __future__ import annotations

from collections import Counter, defaultdict

from . import ajuste_sped as aj
from . import cruzamento as cz
from .comum import norm
from .sugestao_icms import CEST_SEM_ICMS, _base, classificar, isento_consumidor, sugerir
from .validador_sped import CANC, documentos, g, num

VENDA = cz.CFOP_SAIDA_VENDA | cz.CFOP_SAIDA_ST
CST_ST = {"10", "30", "60", "70"}
# palavras que tiram a certeza da cesta básica: o benefício é da carne sem tempero e da massa seca
CESTA_DUVIDA = ("TEMPERAD", "PASTEL", "RECHEAD", "LASANHA", "MARINAD", "CACHORRO")
TOL = 0.011
LIMITE = 400


def _f(v) -> float:
    return float(v or 0.0)


class Avaliacao:
    def __init__(self, sefaz):
        self.s, self.base = sefaz, _base()
        self.data = f"{sefaz.per}-15"
        self._sug: dict[tuple, tuple] = {}
        self._uf: dict[str, str | None] = {}
        self.feitas: dict[tuple, dict] = {}       # correções automáticas: (nota, item ou grupo) -> o que mudou

    # -------------------------------------------------------------- a regra de um item
    def _uf_part(self, doc: str) -> str | None:
        if doc == self.s.cnpj:
            return "SC"
        if doc not in self._uf:
            r = self.s.con.execute("SELECT uf FROM participantes_xml WHERE cnpj=? AND uf<>''", (doc,)).fetchone()
            self._uf[doc] = r["uf"] if r else None
        return self._uf[doc]

    def _regra(self, i, modelo: str, doc: str) -> tuple[dict | None, dict | None]:
        """(sugestão da regra para 1.000,00 do produto, sugestão com o ICMS da nota travado). Itens iguais são avaliados uma vez."""
        from .correcao_validacao import icms_da_nota_vale
        v = round(_f(i["vl_item"]) - _f(i["vl_desc"]), 2)
        cst, cfop = i["cst_icms"] or "", i["cfop"] or ""
        if v <= 0 or len(cst) != 3 or len(cfop) != 4:
            return None, None
        prop = round(_f(i["vl_bc_icms"]) / v, 2)
        uf = "SC" if modelo == "65" or cfop[0] == "5" else self._uf_part(doc)
        k = (modelo, i["ncm"], i["descricao"], cst, cfop, i["aliq_icms"], prop, uf)
        if k not in self._sug:
            al = _f(i["aliq_icms"])
            it = dict(ncm=i["ncm"], descricao=i["descricao"], cst=cst, cfop=cfop, vl_item=1000.0, vl_desc=0.0, bc=1000 * prop,
                      aliq=al, icms=round(10 * prop * al, 2))
            sug = sugerir(it, "SC", uf, self.data, self.base, contribuinte=False if modelo == "65" else None)
            ok = sug and "cst" in sug
            self._sug[k] = (sug, icms_da_nota_vale(it, sug)) if ok else (None, None)
        return self._sug[k]

    def _novo_proprio(self, i, modelo: str, doc: str) -> tuple[str, str, str] | None:
        """CST e CFOP certos da nota própria, com o mesmo ICMS. None = já está certo ou a mudança mexeria no imposto."""
        sug, travada = self._regra(i, modelo, doc)
        cst, cfop = i["cst_icms"] or "", i["cfop"] or ""
        if not travada or travada["ok"] or cst[1:] == "90":       # CST 90 (outras) aceita qualquer combinação
            return None
        novo = travada["cst"], str(travada["cfop"] or cfop)
        if cst[1:] in ("20", "70") and novo[0][1:] in ("00", "10"):
            motivo = f"base de cálculo cheia, sem redução: o CST certo é {novo[0]}."
        else:
            motivo = str(sug["motivo"])
        return (*novo, motivo) if novo != (cst, cfop) else None

    # -------------------------------------------------------------- correção no arquivo
    def corrigir(self, c, d, x, nd) -> None:
        """d = nota do arquivo que a SEFAZ também tem (c = Corretor da validação)."""
        if any(k == "ITENS" for k, _ in c._escolhas_da_nota()):
            return
        if g(d[0], 3) == "0":
            if g(d[0], 2) == "1" and x["modelo"] == "55":
                self._corrigir_propria(c, d, x, nd)
        elif g(d[0], 2) == "0" and not x["espelho"]:
            self._corrigir_compra(c, d, x, nd)

    def _aplicar(self, c, ref, codigo, nd, r, campo, antes, depois, cfop, motivo) -> None:
        c.mudou(codigo, r, campo, antes, f"{depois}: {motivo}", nd)
        c.automaticos.append(dict(codigo=codigo, ref=ref, nota=nd, valor=f"{antes} -> {depois}", cfop=cfop, motivo=motivo))
        self.feitas[ref] = dict(codigo=codigo, nota=nd, antes=antes, depois=depois, itens=1)

    def _corrigir_propria(self, c, d, x, nd) -> None:
        from .correcao_validacao import _s, item_do_xml
        itens = [(i, self._novo_proprio(i, "55", x["cnpj_part"] or "")) for i in self.s.itens(x["chave"])]
        if not any(n for _, n in itens):
            return
        ref_de = lambda cst, cfop, n: f"{c._ref}#CSTITEM|{cst}|{cfop}|{n[0]}|{n[1]}"  # noqa: E731
        vale = lambda cst, cfop, n: n and c.escolhas.get(ref_de(cst, cfop, n), {}).get("acao") != "desfazer"  # noqa: E731
        ligados = self.s._par_itens(d, x)
        c170 = [r for r in d if r[0] == "C170"]
        novo_de = {i["id"]: n for i, n in itens}
        if c170:
            for r in c170 if ligados else ():
                i, (cst, cfop) = ligados[id(r)], (g(r, 10).zfill(3), g(r, 11))
                n = novo_de.get(i["id"])
                if (cst, cfop) != (i["cst_icms"], i["cfop"]) or not vale(cst, cfop, n):
                    continue
                _s(r, 10, n[0])
                _s(r, 11, n[1])
                self._registrar_propria(c, ref_de(cst, cfop, n), nd, r, cst, cfop, n)
            return
        for r in [r for r in d if r[0] == "C190"]:
            cst, cfop, al = g(r, 2).zfill(3), g(r, 3), num(g(r, 4))
            grupo = [(i, n) for i, n in itens if i["cst_icms"] == cst and i["cfop"] == cfop and abs(_f(i["aliq_icms"]) - al) < 0.005]
            if not any(vale(cst, cfop, n) for _, n in grupo):
                continue
            velho = c._c190_dos_itens([item_do_xml(i) for i, _ in grupo])
            if len(velho) != 1 or any(abs(num(g(velho[0], n)) - num(g(r, n))) > 0.05 for n in (5, 6, 7, 9)):
                continue                                    # o grupo do SPED não é a soma destes itens: não mexe
            xs = []
            for i, n in grupo:
                xs.append(dict(item_do_xml(i), **(dict(cst=n[0], cfop=n[1]) if vale(cst, cfop, n) else {})))
            linhas = c._c190_dos_itens(xs)
            if abs(sum(num(g(z, 7)) for z in linhas) - num(g(r, 7))) > TOL:
                continue                                    # trava: o ICMS da saída não muda
            pos = next(k for k, z in enumerate(d) if z is r)
            d[pos:pos + 1] = linhas
            for n in [n for _, n in grupo if vale(cst, cfop, n)]:
                self._registrar_propria(c, ref_de(cst, cfop, n), nd, linhas[0], cst, cfop, n)

    def _registrar_propria(self, c, ref, nd, r, cst, cfop, n) -> None:
        if ref in self.feitas:                              # outro item do mesmo grupo da nota
            self.feitas[ref]["itens"] += 1
            return
        antes, depois = (cst, n[0]) if cfop == n[1] else (f"{cst}/{cfop}", f"{n[0]}/{n[1]}")
        self._aplicar(c, ref, "CST_ITEM_AUTO", nd, r, f"CST/CFOP (CFOP {cfop})", antes, depois, cfop,
                      n[2] + " O ICMS da nota não muda.")
        c._info_cce(nd, cst if cfop == n[1] else antes, depois, cfop)

    def _corrigir_compra(self, c, d, x, nd) -> None:
        """CFOP de entrada que não combina com o do fornecedor, só onde a regra é certa."""
        from .correcao_validacao import _s
        ligados = self.s._par_itens(d, x)
        if not ligados:
            return
        for r in d:
            i = ligados.get(id(r))
            if i is None or len(g(r, 11)) != 4:
                continue
            cst_f, cf, cst, cfop = i["cst_icms"] or "", i["cfop"] or "", g(r, 10).zfill(3), g(r, 11)
            st = cst_f[-2:] in CST_ST and len(cst_f) == 3 or cf in cz.CFOP_SAIDA_ST
            erro, novo, cst_n = cz._cfop_entrada(cf, cfop, st), "", cst
            if erro == "CFOP_ST" and cfop[1:] == "102" and classificar(i["ncm"], i["descricao"], "1102", self.data, "SC", self.base) == "st":
                novo, motivo = cfop[0] + "403", f"o fornecedor vendeu com ST ({cf}, CST {cst_f}) e o produto está na lista de ST de SC"
                if num(g(r, 18)) <= 0:
                    cst_n = cst[0] + "60"
            elif erro == "CFOP_DEVOLUCAO" and cf in cz.CFOP_SAIDA_VENDA and cfop[1:] == "202":
                novo, motivo = cfop[0] + "102", f"o fornecedor vendeu ({cf}): é compra, não devolução de venda"
            elif erro == "CFOP_ST" and cfop[1:] == "202" and cf in cz.CFOP_SAIDA_VENDA | cz.CFOP_SAIDA_ST:
                novo, motivo = cfop[0] + "403", f"o fornecedor vendeu com ST ({cf}): é compra, não devolução de venda"
            elif erro == "CFOP_DIVERGENTE" and cf[1:] == "910" and cfop[1:] in ("102", "403"):
                novo, motivo = cfop[0] + "910", f"o fornecedor mandou como bonificação ({cf})"
            elif cf in ("5908", "6908"):
                e = self.s.esc.get(x["chave"]) or {}
                alvo = "949" if e.get("cfop") == "949" else "908"
                # x949 sem crédito e sem decisão guardada: já foi escolhido assim, talvez em outra instalação
                if cfop[1:] == alvo or cfop[1:] == "949" and num(g(r, 15)) <= 0 and e.get("acao") != "lancar":
                    continue
                novo, motivo = cfop[0] + alvo, f"o fornecedor mandou em comodato ({cf}): é bem emprestado, não compra, e não dá crédito"
                cst_n = aj.cst_comodato(cst)
            if not novo:
                continue
            ref = f"{c._ref}#CFOPITEM|{g(r, 2)}"
            if c.escolhas.get(ref, {}).get("acao") == "desfazer":
                continue
            antes, depois = f"{cst}/{cfop}", f"{cst_n}/{novo}"
            _s(r, 11, novo)
            _s(r, 10, cst_n)
            if novo[1:] in aj.COMODATO_SUF or novo[1:] == "949":
                for n in (13, 14, 15):
                    _s(r, n, "0")
            self._aplicar(c, ref, "CFOP_ITEM_AUTO", nd, r, f"item {g(r, 2)} ({g(r, 3)})", antes, depois, cfop, motivo + ".")

    # -------------------------------------------------------------- resultado
    def _compras_st(self, L) -> dict[str, set]:
        """Produto -> {True} comprado com ST, {False} sem ST, neste arquivo: a compra mostra se a ST já foi paga."""
        out = defaultdict(set)
        for i, filhos in documentos(L):
            if g(L[i], 2) != "0" or g(L[i], 3) != "1" or g(L[i], 6) in CANC:
                continue
            for j in filhos:
                if L[j][0] == "C170":
                    out[g(L[j], 3)].add(g(L[j], 10)[-2:] in CST_ST or g(L[j], 11)[1:] in ("403", "401", "407"))
        return out

    def _orientacao(self, i, modelo, doc, compras) -> tuple[str, float, str, bool] | None:
        """(tipo, diferença de ICMS, como emitir, certeza) de um item de saída; None = imposto como a regra pede."""
        sug, _ = self._regra(i, modelo, doc)
        cfop, cst, icms = i["cfop"] or "", i["cst_icms"] or "", _f(i["vl_icms"])
        if cfop[1:] == "926":
            return ("maior", icms, "Reclassificação (5.926): emitir com CST 90, sem ICMS destacado.", True) if icms > TOL else None
        if not sug or cfop in cz.CFOP_SAIDA_DEV_COMPRA:
            return None                                     # devolução repete o imposto da compra
        novo, ncm = sug["cst"][1:], i["ncm"] or ""
        dif = round(icms - sug["icms"] * (_f(i["vl_item"]) - _f(i["vl_desc"])) / 1000, 2)
        if abs(dif) <= 0.02 + 0.01 * icms:
            return None
        if cfop not in VENDA and (dif < 0 or novo not in CEST_SEM_ICMS):
            return None                                     # perda e outras saídas: o destaque segue o da compra
        if cfop[0] == "6" and modelo == "55" and self._uf_part(doc) == "SC":
            cfop = "5" + cfop[1:]                           # nota para SC: a orientação já sai com o CFOP interno
        comprado = compras.get(i["cod_item"] or "", set())
        if dif > 0:
            if novo == "60":
                if comprado == {False}:
                    return None                             # comprado sem ST e com crédito: a venda com débito está certa
                cf = cfop[0] + "405" if cfop in VENDA else cfop
                return "maior", dif, f"CST {cst[0]}60, CFOP {cf}, sem ICMS destacado (ST já paga na compra).", comprado == {True}
            if novo == "40":
                return "maior", dif, f"CST {cst[0]}40, sem ICMS destacado (isento em SC).", True
            if novo == "20":
                carga = sug["icms"] / 10
                return ("maior", dif, f"CST {cst[0]}20, alíquota de {sug['aliq']:g}% com base reduzida (carga de {carga:.0f}%, cesta básica).",
                        "Cesta básica" in sug["motivo"] and not any(p in norm(i["descricao"]) for p in CESTA_DUVIDA))
            return "maior", dif, f"CST {cst[0]}00, alíquota de {sug['aliq']:g}%.", False
        if cst[1:] in CST_ST and (True in comprado or list(self.base._candidatos_st("SC", ncm, self.data, i["descricao"]))):
            return None                                     # comprado com ST, ou NCM que tem ST: CST 60 está coerente
        if cst[1:] in ("40", "41") and novo == "00":
            return "menor", dif, (f"Saiu isento, mas o NCM {ncm} não é de produto isento: corrigir o NCM do cadastro, se for "
                                  f"produto in natura, ou tributar a {sug['aliq']:g}%."), False
        isen = isento_consumidor(self.base, ncm, i["descricao"], self.data) if cst[1:] == "40" and cfop[0] == "5" else None
        if isen:                                            # NCM da isenção, mas a descrição não diz qual é o produto
            return "menor", dif, (f"Confirmar qual é o produto: neste NCM, SC só isenta {isen['item']}, sem adição de outros "
                                  "produtos. Se for ele, está certo; se não, CST x20, alíquota de 12% com base reduzida (carga de 7%)."), False
        como = f"CST {cst[0]}{novo}, alíquota de {sug['aliq']:g}%"
        return "menor", dif, como + (f" com base reduzida (carga de {sug['icms'] / 10:.0f}%)." if novo == "20" else "."), False

    def resumo(self, L) -> dict:
        """Quantos itens foram avaliados, o que foi corrigido, por tipo, e o que orientar ao cliente."""
        s, compras = self.s, self._compras_st(L)
        n, grupos, sem = Counter(), {}, Counter()
        notas = {x["id"]: x for x in s.notas.values() if x["periodo"] == s.per and not x["cancelada"]}
        for i in s.con.execute("SELECT * FROM itens_nota WHERE empresa_id=? AND origem='XML' AND periodo=?", (s.emp, s.per)):
            x = notas.get(i["nota_id"])
            if x is None:
                continue
            k = "entradas" if x["oper"] == "0" else x["modelo"] if x["ind_emit"] == "0" else ""
            if not k:
                continue
            n[k] += 1
            if k == "entradas":
                continue
            if self._regra(i, k, x["cnpj_part"] or "")[0] is None and (i["cfop"] or "")[1:] != "926":
                sem[k] += 1
            o = self._orientacao(i, k, x["cnpj_part"] or "", compras)
            if not o:
                continue
            tipo, dif, como, certo = o
            q = grupos.setdefault((tipo, k, i["cod_item"], i["cst_icms"], i["cfop"], i["aliq_icms"], como), dict(
                tipo=tipo, modelo="NF-e" if k == "55" else "NFC-e", cod=i["cod_item"] or "", produto=i["descricao"] or "", ncm=i["ncm"] or "",
                saiu=f"CST {i['cst_icms']}, CFOP {i['cfop']}, {_f(i['aliq_icms']):g}%", como=como, certo=certo, itens=0, valor=0.0,
                icms=0.0, dif=0.0, notas=set()))
            q["itens"] += 1
            q["valor"] += _f(i["vl_item"]) - _f(i["vl_desc"])
            q["icms"] += _f(i["vl_icms"])
            q["dif"] += dif
            q["notas"].add(cz._num(x["numero"]))
        lista = []
        for q in grupos.values():
            nn = sorted(q["notas"], key=lambda z: z.zfill(9))
            lista.append(dict(q, n_notas=len(nn), notas=nn[:200], **{k: round(q[k], 2) for k in ("valor", "icms", "dif")}))
        lista.sort(key=lambda q: (q["tipo"] != "maior", not q["certo"], -abs(q["dif"])))
        soma = lambda t, certo: round(sum(q["dif"] for q in lista if q["tipo"] == t and q["certo"] == certo), 2) + 0.0  # noqa: E731
        tipos = Counter()
        for f in self.feitas.values():
            tipos[f["codigo"], f["antes"], f["depois"]] += f["itens"]
        return dict(avaliados=dict(nfe=n["55"], nfce=n["65"], entradas=n["entradas"]), sem_regra=sum(sem.values()),
                    corrigidos=[dict(codigo=a, antes=b, depois=c, n=q) for (a, b, c), q in tipos.most_common()],
                    maior=soma("maior", True), maior_conferir=soma("maior", False), menor=soma("menor", False),
                    total=len(lista), orientar=lista[:LIMITE])
