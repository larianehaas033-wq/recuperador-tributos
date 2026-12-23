"""Triagem de compras que podem ser de uso e consumo (CFOP 1.556/2.556 e 1.407/2.407) na tela do Validar SPED.

O que já veio em uso e consumo com crédito de ICMS o programa acerta sozinho, com desfazer (ver automaticas). O resto, que
veio como revenda, ele não troca: o mesmo produto pode ir para a prateleira ou para o uso da loja, e só o cliente sabe. Mostra uma lista curta de suspeitos, com o motivo, e a pessoa confirma item a item. Para a lista ser curta,
o sinal principal é o FORNECEDOR:
  1. fornecedor marcado na tela como "de uso e consumo", ou que na prática é (pelo menos 3 itens em uso e consumo e
     metade ou mais do que o cliente comprou dele e não vendeu);
  2. o mesmo produto já foi lançado (ou confirmado na tela) como uso e consumo;
  3. fornecedor com algum item em uso e consumo E produto típico (embalagem, limpeza, escritório, EPI) pelo NCM.
Produto que aparece em alguma venda fica fora (só volta se a própria pessoa já o confirmou antes). Tipo do produto e
falta de venda, sozinhos, nunca põem um item na lista.

O que muda no SPED ao confirmar (Corretor._uso_consumo): CFOP x556 (x407 se a compra é com ST), CST x90 (x60 com ST já
retido) e base, alíquota e ICMS zerados. Fontes: LC 87/96, art. 33, I e RICMS/SC-01, art. 82, I (sem crédito);
Perguntas Frequentes da EFD ICMS/IPI 7.9, item 1.11.1 (CST 90, enfoque do declarante).

A memória fica em DATA_DIR/uso_consumo/<cnpj>.json (nunca no repositório): por mês, o que foi uso, o que foi revenda e o
que foi vendido; e as decisões da tela.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path

from .validador_sped import CANC, documentos, g, num

USO = ("556", "407")
REVENDA = ("101", "102", "401", "403")
COM_ST = ("401", "403", "407")
MESES_HISTORICO = 6                # vendas e lançamentos dos últimos meses que contam
MINIMO_ITENS, MINIMO_PARTE = 3, 0.5
LIMITE_LISTA = 30
# produto típico de uso e consumo pelo NCM: só reforça o sinal do fornecedor
TIPICOS = (
    ("embalagem", ("391590", "3920", "3921", "3923", "4811", "4819", "4821", "4823", "8309")),
    ("limpeza", ("3402", "340540", "6307", "9603")),
    ("escritório", ("3215", "4802", "4810", "4820", "8305", "8443", "8472", "9608", "9609")),
    ("EPI", ("3926", "4015", "6116", "6210", "6506")),
)


ALIMENTO = tuple(f"{n:02d}" for n in range(2, 25))      # capítulos 02 a 24 da NCM: alimentos, bebidas e fumo


# ------------------------------------------------------------------ memória
def _arquivo(cnpj: str) -> Path:
    from .. import config
    return config.DATA_DIR / "uso_consumo" / f"{re.sub(r'[^0-9A-Za-z]', '', cnpj or 'x')}.json"


def carregar(cnpj: str) -> dict:
    try:
        p = _arquivo(cnpj)
        m = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        m = {}
    m = m if isinstance(m, dict) else {}
    for k in ("meses", "decisoes", "fornecedores"):
        m.setdefault(k, {})
    return m


def gravar(cnpj: str, m: dict):
    p = _arquivo(cnpj)
    p.parent.mkdir(parents=True, exist_ok=True)
    m["meses"] = {k: m["meses"][k] for k in sorted(m["meses"])[-24:]}
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


# ------------------------------------------------------------------ leitura do arquivo
def mes_do_arquivo(L) -> str:
    d = g(L[0], 4)
    return f"{d[4:8]}-{d[2:4]}" if len(d) == 8 else ""


def _menos_meses(mes: str, n: int) -> str:
    a, m = int(mes[:4]), int(mes[5:7])
    t = a * 12 + m - 1 - n
    return f"{t // 12:04d}-{t % 12 + 1:02d}"


def _participantes(L) -> dict:
    return {g(r, 2): (g(r, 5) or g(r, 6), g(r, 3)) for r in L if r[0] == "0150"}


def _itens(L, oper: str):
    """(C100, C170) das notas válidas de entrada de terceiros (oper 0) ou de saída (oper 1)."""
    for i100, filhos in documentos(L):
        c = L[i100]
        if g(c, 2) != oper or g(c, 6) in CANC or (oper == "0" and g(c, 3) != "1"):
            continue
        for j in filhos:
            if L[j][0] == "C170":
                yield c, L[j]


def _retrato(L_in, L_out) -> dict:
    """O que o mês ensina: [fornecedor, produto, nota] lançados em uso e em revenda (arquivo corrigido) e os produtos
    vendidos (arquivo recebido: no corrigido a NFC-e e a NF-e própria já não têm itens)."""
    part = _participantes(L_out)
    uso, rev = [], []
    for c, r in _itens(L_out, "0"):
        suf, doc = g(r, 11)[1:], part.get(g(c, 4), ("", ""))[0]
        if doc and suf in USO:
            uso.append([doc, g(r, 3), g(c, 8)])
        elif doc and suf in REVENDA:
            rev.append([doc, g(r, 3), g(c, 8)])
    # saída para uso próprio, perda ou reclassificação não é venda
    vend = {g(r, 3) for _, r in _itens(L_in, "1") if g(r, 11)[1:2] in ("1", "4") and g(r, 11)[1:] not in ("151", "152")}
    return dict(uso=uso, revenda=rev, vendidos=sorted(vend))


def _do_banco(con, emp, de: str, ate: str, ja: set) -> dict:
    """Meses de EFD ICMS/IPI já importados no programa que a memória ainda não tem."""
    out: dict = {}
    if con is None or emp is None:
        return out
    try:
        rs = con.execute(
            "SELECT substr(a.periodo_ini,1,7) p, i.ind_oper o, i.cnpj_part d, i.cod_item c, i.num_doc n, i.cfop f FROM itens_nota i "
            "JOIN arquivos_sped a ON a.id=i.arquivo_id WHERE i.empresa_id=? AND a.tipo='EFD_ICMS_IPI' "
            "AND i.origem='C170' AND substr(a.periodo_ini,1,7)>=? AND substr(a.periodo_ini,1,7)<=? GROUP BY 1,2,3,4,5,6", (emp, de, ate)).fetchall()
    except Exception:
        return out
    for x in rs:
        if x["p"] in ja or not x["c"]:
            continue
        m = out.setdefault(x["p"], dict(uso=[], revenda=[], vendidos=set()))
        suf = str(x["f"] or "")[1:]
        if x["o"] == "1":
            if suf[:1] in ("1", "4") and suf not in ("151", "152"):
                m["vendidos"].add(x["c"])
        elif x["d"] and suf in USO:
            m["uso"].append([x["d"], x["c"], x["n"]])
        elif x["d"] and suf in REVENDA:
            m["revenda"].append([x["d"], x["c"], x["n"]])
    return out


def _vendidos_sefaz(con, emp, de: str, ate: str) -> set:
    """Produtos das notas de venda da própria empresa importadas da SEFAZ (o código é o do cadastro dela): valem mesmo
    quando o SPED enviado é a cópia corrigida, que já não traz os itens das vendas."""
    if con is None or emp is None:
        return set()
    try:
        return {x[0] for x in con.execute(
            "SELECT DISTINCT i.cod_item FROM itens_nota i JOIN notas_fiscais n ON n.id=i.nota_id WHERE i.empresa_id=? AND "
            "i.origem='XML' AND n.ind_emit='0' AND n.ind_oper='1' AND coalesce(n.cancelada,0)=0 AND i.periodo>=? AND "
            "i.periodo<=? AND substr(i.cfop,2,1) IN ('1','4') AND substr(i.cfop,2) NOT IN ('151','152')", (emp, de, ate)) if x[0]}
    except Exception:
        return set()


def vendas_com_debito(L_in, con=None, emp: int | None = None) -> dict:
    """Produto -> vendas do mês com débito de ICMS menos as vendas sem débito (o arquivo recebido ou, na cópia corrigida,
    que já não traz os itens das vendas, as notas da SEFAZ)."""
    saldo: dict = defaultdict(int)
    if not L_in or L_in[0][0] != "0000":
        return saldo
    for _, r in _itens(L_in, "1"):
        if g(r, 11)[1:2] in ("1", "4") and g(r, 11)[1:] not in ("151", "152"):
            saldo[g(r, 3)] += 1 if num(g(r, 15)) > 0 else -1
    if con is not None and emp is not None:
        try:
            for x in con.execute(
                    "SELECT i.cod_item c, sum(CASE WHEN i.vl_icms>0 THEN 1 ELSE -1 END) n FROM itens_nota i JOIN "
                    "notas_fiscais n ON n.id=i.nota_id WHERE i.empresa_id=? AND i.origem='XML' AND n.ind_emit='0' AND "
                    "n.ind_oper='1' AND coalesce(n.cancelada,0)=0 AND i.periodo=? AND substr(i.cfop,2,1) IN ('1','4') AND "
                    "substr(i.cfop,2) NOT IN ('151','152') GROUP BY 1", (emp, mes_do_arquivo(L_in))):
                if x["c"] not in saldo:
                    saldo[x["c"]] = x["n"]
        except Exception:
            pass
    for novo, velho in _equivalentes(L_in).items():
        if novo not in saldo and velho in saldo:
            saldo[novo] = saldo[velho]
    return saldo


def parte_reduzida(L, con=None, emp: int | None = None, teto: float = 7.2) -> dict:
    """Produto -> parte das vendas do mês (0 a 1, pelo valor) que saiu com carga de ICMS de até 7%, pelas notas da SEFAZ. Venda
    sem ICMS conta como não reduzida. O produto desmembrado (só sai em 5.926, ex.: meia carcaça) segue as vendas dos produtos
    que entraram em 1.926 com a mesma posição do NCM."""
    if not L or L[0][0] != "0000" or con is None or emp is None:
        return {}
    vendas, pecas, desm = defaultdict(lambda: [0.0, 0.0]), defaultdict(set), {}
    try:
        rs = con.execute(
            "SELECT i.cod_item c, substr(i.ncm,1,4) ncm, i.cfop, i.cst_icms, i.aliq_icms, sum(i.vl_item-coalesce(i.vl_desc,0)) v, "
            "sum(coalesce(i.vl_icms,0)) icms FROM itens_nota i JOIN notas_fiscais n ON n.id=i.nota_id WHERE i.empresa_id=? AND "
            "i.origem='XML' AND n.ind_emit='0' AND coalesce(n.cancelada,0)=0 AND i.periodo=? GROUP BY 1, 2, 3, 4, 5",
            (emp, mes_do_arquivo(L))).fetchall()
    except Exception:
        return {}
    for x in rs:
        cfop, v = x["cfop"] or "", x["v"] or 0.0
        if cfop[1:] == "926":
            if cfop[:1] == "5":
                desm[x["c"]] = x["ncm"]
            else:
                pecas[x["ncm"]].add(x["c"])
        elif cfop[:1] in ("5", "6") and cfop[1:2] in ("1", "4") and cfop[1:] not in ("151", "152") and v > 0:
            vendas[x["c"]][0] += v
            vendas[x["c"]][1] += v if 0 < 100 * x["icms"] / v <= teto else 0.0
    for c, ncm in desm.items():
        if c not in vendas:
            q = [vendas[p] for p in pecas[ncm] - {c} if p in vendas]
            if q:
                vendas[c] = [sum(z[n] for z in q) for n in (0, 1)]
    out = {c: r / t for c, (t, r) in vendas.items() if t}
    for novo, velho in _equivalentes(L).items():
        if novo not in out and velho in out:
            out[novo] = out[velho]
    return out


def _equivalentes(L) -> dict:
    from .itens_sefaz import equivalentes
    return equivalentes(g(L[0], 7), mes_do_arquivo(L))


def _com_equivalentes(L, vendidos: set) -> set:
    """O item que passou para o cadastro certo (ver itens_sefaz.py) e é a mesma mercadoria conta com as vendas do antigo."""
    return vendidos | {novo for novo, velho in _equivalentes(L).items() if velho in vendidos}


# ------------------------------------------------------------------ análise
def _tipico(ncm: str) -> str:
    return next((nome for nome, pre in TIPICOS if ncm and ncm.startswith(pre)), "")


def _diferenca(uf: str, cfop: str, cst: str, aliq: float, valor: float, ncm: str, desc: str) -> tuple[float, str]:
    """Imposto que o uso e consumo pode gerar além do crédito perdido. Só estimativa, para a pessoa conferir."""
    if uf != "SC" or valor <= 0 or aliq <= 0:
        return 0.0, ""
    from .sugestao_icms import _aliq_interna, _base
    intra = _aliq_interna(_base(), uf, ncm, desc)[0]
    if aliq >= intra:
        return 0.0, ""
    if cfop[:1] == "2":                       # RICMS/SC-01, art. 9º, § 7º: BC = valor / (1 - alíquota interna)
        return round(valor / (1 - intra / 100) * (intra - aliq) / 100, 2), "DIFAL"
    if cfop[:1] == "1" and abs(aliq - 12) < 0.005 and cst[-2:] == "00":      # art. 26, III, n e §§ 5º, II e 6º
        return round(valor * (intra - aliq) / 100, 2), "12%"
    return 0.0, ""


def chave_escolha(ref_nota: str, cod: str) -> str:
    return f"{ref_nota}#UC|{cod}"


def _vendidos(L_in, mem: dict, con, emp, mes: str) -> set:
    """Produtos vendidos no mês e nos anteriores: arquivo recebido, memória, SPED importados e notas da SEFAZ."""
    de = _menos_meses(mes, MESES_HISTORICO)
    hist = {m: v for m, v in mem["meses"].items() if de <= m <= mes}
    hist.update(_do_banco(con, emp, de, mes, set(hist)))
    return set(_retrato(L_in, L_in)["vendidos"]).union(*(v["vendidos"] for v in hist.values())) | _vendidos_sefaz(
        con, emp, de, mes)


def _historico(mem: dict, con, emp, mes: str) -> tuple[dict, dict]:
    """Como cada produto entrou nos meses anteriores: produto -> notas em uso e consumo e notas em revenda. É o que o
    programa aprende com os SPED já importados ou validados."""
    de, ate = _menos_meses(mes, MESES_HISTORICO), _menos_meses(mes, 1)
    # o SPED importado é o que foi entregue: vale mais que a memória de uma validação do mesmo mês
    hist = _do_banco(con, emp, de, ate, set())
    hist.update({m: v for m, v in mem["meses"].items() if de <= m <= ate and m not in hist})
    uso, rev = defaultdict(set), defaultdict(set)
    for m, v in hist.items():
        for lado, itens in ((uso, v["uso"]), (rev, v["revenda"])):
            for doc, cod, nota in itens:
                lado[cod].add((m, doc, nota))
    return uso, rev


def automaticas(L_in, escolhas: dict, con=None, empresa_id: int | None = None) -> None:
    """Compra que já veio em uso e consumo (x556/x407): o programa decide sozinho e põe a decisão em escolhas (auto=True),
    para a tela mostrar e desfazer ("manter").
    - produto vendido no mês, ou que nos SPED anteriores entrou 2 vezes ou mais e sempre como revenda: é revenda lançada em
      uso e consumo por engano, volta para o CFOP de compra com o crédito da nota (com ST, sem crédito);
    - os demais: ficam em uso e consumo, sem o crédito.
    A decisão da pessoa, neste mês ou em outro, vale mais. Sem saber o que foi vendido, não tira o crédito: a lista da
    tela continua pedindo a confirmação."""
    from .correcao_validacao import ref_nota
    if not L_in or L_in[0][0] != "0000" or not mes_do_arquivo(L_in):
        return
    itens = [(c, r) for c, r in _itens(L_in, "0") if g(r, 11)[1:] in USO]
    if not itens:
        return
    mes, mem = mes_do_arquivo(L_in), carregar(g(L_in[0], 7))
    vendidos = _com_equivalentes(L_in, _vendidos(L_in, mem, con, empresa_id, mes))
    uso, rev = _historico(mem, con, empresa_id, mes)
    for novo, velho in _equivalentes(L_in).items():
        uso[novo] = uso[novo] | uso[velho]
        rev[novo] = rev[novo] | rev[velho]
    part = _participantes(L_in)
    for c, r in itens:
        cod, doc = g(r, 3), part.get(g(c, 4), ("", ""))[0]
        k = chave_escolha(ref_nota(c), cod)
        if not doc or k in escolhas and not escolhas[k].get("auto"):
            continue
        if num(g(r, 15)) <= 0 and g(r, 10)[-2:] != "60" and k not in escolhas:
            continue                       # já veio tratado (CST 90, sem crédito): alguém decidiu que é uso e consumo
        dec = mem["decisoes"].get(f"{doc}|{cod}", {}).get("acao")
        habito = len(rev[cod]) >= 2 and not uso[cod] and mem["fornecedores"].get(doc, {}).get("acao") != "uso"
        if dec != "uso_consumo" and (cod in vendidos or habito):
            escolhas[k] = dict(acao="revenda", doc=doc, auto=True, porque="venda" if cod in vendidos else "historico")
        elif num(g(r, 15)) > 0 and vendidos:
            escolhas[k] = dict(acao="uso_consumo", doc=doc, auto=True)


def analisar(L_in, L_out, escolhas: dict, con=None, empresa_id: int | None = None) -> dict | None:
    """Atualiza a memória com o mês e as decisões e devolve o quadro da tela."""
    from .correcao_validacao import ref_nota
    if not L_out or L_out[0][0] != "0000" or not mes_do_arquivo(L_out):
        return None
    cnpj, uf, mes = g(L_out[0], 7), g(L_out[0], 9), mes_do_arquivo(L_out)
    mem = carregar(cnpj)
    part = _participantes(L_out)
    nomes = {d: n for d, n in part.values() if d}

    # decisões da tela
    for k, e in escolhas.items():
        if k.startswith("UCF#"):
            doc = k[4:]
            if e.get("acao") == "fornecedor_limpar":
                mem["fornecedores"].pop(doc, None)
            else:
                mem["fornecedores"][doc] = dict(acao="uso" if e.get("acao") == "fornecedor_uso" else "nao",
                                                nome=nomes.get(doc, ""))
    atuais = {f"{e.get('doc')}|{k.split('#UC|', 1)[1]}": e["acao"] for k, e in escolhas.items()
              if "#UC|" in k and not e.get("auto") and e.get("acao") != "manter"}
    mem["decisoes"] = {k: v for k, v in mem["decisoes"].items() if v.get("mes") != mes or k in atuais}
    for k, acao in atuais.items():
        if mem["decisoes"].get(k, {}).get("mes", "") <= mes:       # refazer um mês antigo não apaga decisão mais nova
            mem["decisoes"][k] = dict(acao=acao, mes=mes)

    # retrato do mês; a cópia corrigida já não tem os itens das vendas: soma com o que o original mostrou
    ret = _retrato(L_in, L_out)
    ret["vendidos"] = sorted(set(ret["vendidos"]) | set(mem["meses"].get(mes, {}).get("vendidos", [])))
    mem["meses"][mes] = ret
    gravar(cnpj, mem)

    de = _menos_meses(mes, MESES_HISTORICO)
    hist = {m: v for m, v in mem["meses"].items() if de <= m <= mes}
    hist.update(_do_banco(con, empresa_id, de, mes, set(hist)))
    vendidos = _com_equivalentes(L_out, set().union(*(v["vendidos"] for v in hist.values())) | _vendidos_sefaz(
        con, empresa_id, de, mes))
    uso_f, rev_f, uso_p, rev_p = (defaultdict(set) for _ in range(4))
    for m, v in hist.items():
        for tipo, por_f, por_p in (("uso", uso_f, uso_p), ("revenda", rev_f, rev_p)):
            for doc, cod, nota in v[tipo]:
                por_p[cod].add((m, doc, nota))
                if cod not in vendidos:              # o que foi vendido não diz nada sobre o hábito do fornecedor
                    por_f[doc].add((m, cod, nota))

    def sinal(doc, cod, nota, ncm):
        """(força, motivo) para o item ser suspeito; força 0 = fora da lista."""
        dec = mem["decisoes"].get(f"{doc}|{cod}", {})
        forn = mem["fornecedores"].get(doc, {}).get("acao")
        vendeu = cod in vendidos
        if dec.get("acao") == "revenda":
            return 0, ""
        if dec.get("acao") == "uso_consumo":
            return 5, (f"Você já confirmou este produto como uso e consumo em {dec['mes'][5:]}/{dec['mes'][:4]}."
                       + (" Atenção: ele também aparece em vendas." if vendeu else ""))
        if forn == "nao" or vendeu:
            return 0, ""
        tipico = _tipico(ncm)
        extra = (f" Produto típico: {tipico}." if tipico else "") + (
            " Sem venda nos meses que o programa tem." if vendidos else "")
        if forn == "uso":
            return 4, "Fornecedor marcado por você como de uso e consumo." + extra
        if ncm.startswith(ALIMENTO):               # comida, bebida e fumo são mercadoria: só com o fornecedor marcado
            return 0, ""
        u, r = uso_p[cod] - {(mes, doc, nota)}, rev_p[cod] - {(mes, doc, nota)}
        if u and len(u) >= len(r):
            return 3, f"O mesmo produto já foi lançado como uso e consumo em {len(u)} nota(s)." + extra
        nu, nr = len(uso_f[doc]), len(rev_f[doc])
        # sem os itens das vendas não dá para saber o que foi revendido: só entra o produto típico
        if nu >= MINIMO_ITENS and nu / (nu + nr) >= MINIMO_PARTE and (vendidos or tipico):
            return 2, (f"Fornecedor que costuma ser de uso e consumo: {nu} de {nu + nr} itens comprados dele"
                       + (" e não vendidos" if vendidos else "") + " já estão assim." + extra)
        if nu and tipico:
            return 1, "O fornecedor já tem compra em uso e consumo." + extra
        return 0, ""

    prod = {g(r, 2): (g(r, 3), g(r, 8)) for r in L_out if r[0] == "0200"}
    grupos: dict = {}
    fora_vendidos = set()
    for c, r in _itens(L_out, "0"):
        cfop, cod = g(r, 11), g(r, 3)
        suf, (doc, nome) = cfop[1:], part.get(g(c, 4), ("", ""))
        if not doc or suf not in USO + REVENDA:
            continue
        desc, ncm = prod.get(cod, (g(r, 4), ""))
        ref = chave_escolha(ref_nota(c), cod)
        e = escolhas.get(ref) or {}
        antes = (e.get("antes") or {}).get(g(r, 2))
        cst, aliq, icms = g(r, 10), num(g(r, 14)), num(g(r, 15))
        if e.get("acao") in ("uso_consumo", "revenda", "manter") and e.get("doc") == doc:
            tipo, forca, motivo = "decidido", 0, ""
            if e.get("auto"):
                motivo = ("Estava em uso e consumo, mas " + (
                    "nos SPED dos meses anteriores sempre entrou como revenda" if e.get("porque") == "historico" else
                    "aparece em vendas") + ": passou para revenda, com o crédito da nota (com ST, sem crédito)."
                          if e["acao"] == "revenda" else "Uso e consumo não dá crédito de ICMS (RICMS/SC, art. 82, I): o "
                          "programa tirou." + (" É alimento ou bebida sem venda: se for para revenda ou ingrediente, mude aqui."
                                               if ncm.startswith(ALIMENTO) else ""))
            if e["acao"] == "uso_consumo" and antes:
                cst, aliq, icms = antes[1], num(antes[3]), num(antes[4])
        elif suf in USO:
            if icms <= 0:
                continue
            tipo, forca = "credito", 0
            motivo = "Já está como uso e consumo, mas com crédito de ICMS, que a lei não permite." + (
                " O produto aparece em vendas: confira se não é revenda." if cod in vendidos else "")
        else:
            forca, motivo = sinal(doc, cod, g(c, 8), ncm)
            if not forca:
                if cod in vendidos and mem["fornecedores"].get(doc, {}).get("acao") == "uso":
                    fora_vendidos.add((doc, cod))
                continue
            tipo = "suspeito"
        valor = round(num(g(r, 7)) - num(g(r, 8)) + num(g(r, 24)), 2)
        dif, dif_tipo = _diferenca(uf, cfop, cst, aliq, valor, ncm, desc)
        k = (tipo, doc, cod, e.get("acao", "") if tipo == "decidido" else "")
        x = grupos.setdefault(k, dict(tipo=tipo, doc=doc, fornecedor=nome, cod=cod, descricao=desc, ncm=ncm, forca=forca,
                                      motivo=motivo, acao=k[3], refs=[], notas=[], cfop=[], valor=0.0, icms=0.0, auto=bool(e.get("auto")),
                                      diferenca=0.0, diferenca_tipo=dif_tipo, vendido=cod in vendidos))
        for lista, v in (("refs", ref), ("notas", g(c, 8)), ("cfop", cfop)):
            if v not in x[lista]:
                x[lista].append(v)
        x["valor"], x["icms"] = round(x["valor"] + valor, 2), round(x["icms"] + icms, 2)
        x["diferenca"] = round(x["diferenca"] + dif, 2)
    todos = sorted(grupos.values(), key=lambda x: (-x["forca"], x["fornecedor"], -x["valor"]))
    susp = [x for x in todos if x["tipo"] == "suspeito"]
    compram = {part[g(c, 4)][0] for c, r in _itens(L_out, "0") if g(c, 4) in part and g(r, 11)[1:] in REVENDA}
    marcados = {d: v["acao"] for d, v in mem["fornecedores"].items()}
    nome_f = {d: v.get("nome", "") for d, v in mem["fornecedores"].items()}
    conf = [x for x in todos if x["tipo"] == "decidido" and x["acao"] == "uso_consumo"]
    return dict(
        suspeitos=susp[:LIMITE_LISTA], escondidos=max(0, len(susp) - LIMITE_LISTA),
        credito=[x for x in todos if x["tipo"] == "credito"], decididos=[x for x in todos if x["tipo"] == "decidido"],
        automaticos=dict(uso=sum(len(x["refs"]) for x in conf if x["auto"]),
                         credito=round(sum(x["icms"] for x in conf if x["auto"]), 2),
                         revenda=sum(len(x["refs"]) for x in todos if x["auto"] and x["acao"] == "revenda"),
                         credito_revenda=round(sum(x["icms"] for x in todos if x["auto"] and x["acao"] == "revenda"), 2)),
        fora_vendidos=len(fora_vendidos), tem_vendas=bool(vendidos), meses=len(hist),
        fornecedores=sorted((dict(doc=d, nome=nomes.get(d) or nome_f.get(d) or d, acao=marcados.get(d, ""))
                             for d in (compram | set(marcados)) - {""}), key=lambda x: x["nome"]),
        totais=dict(credito_tirado=round(sum(x["icms"] for x in conf), 2),
                    difal=round(sum(x["diferenca"] for x in conf if x["diferenca_tipo"] == "DIFAL"), 2),
                    interna=round(sum(x["diferenca"] for x in conf if x["diferenca_tipo"] == "12%"), 2)))


def conferir(ref: str, e: dict) -> str | None:
    """Confere uma escolha deste quadro antes de rodar (None = tudo certo)."""
    acao = (e or {}).get("acao")
    if ref.startswith("UCF#"):
        ok = acao in ("fornecedor_uso", "fornecedor_nao", "fornecedor_limpar") and re.fullmatch(r"[0-9A-Z]{11,14}", ref[4:])
    else:
        ok = acao in ("uso_consumo", "revenda", "manter") and e.get("doc") and len(ref.split("#")[0].split("|")) == 6
    return None if ok else "Uso e consumo: escolha desconhecida."
