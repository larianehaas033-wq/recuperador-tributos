"""Consulta da tributação de IBS, CBS e Imposto Seletivo por NCM, para qualquer empresa e qualquer produto.

Base: tabelas oficiais da Calculadora de Tributos da Receita Federal (rules/tabela_rfb.json, gerado por
build/tabela_rfb.py a partir do repositório ReceitaFederal/calculadora-rtc-regime-regular).

Cálculo: o mesmo da Calculadora (CalculoCbsIbsService e ArredondamentoUtils, ADR003), que é o que a apuração
assistida usa para refazer os documentos fiscais:
  alíquota efetiva = arred4(alíquota × (1 − redução))      [pontos percentuais, 4 casas]
  base             = arred2(base informada)
  tributo          = arred2(base × alíquota efetiva ÷ 100)
com arredondamento meio-par (HALF_EVEN, ABNT NBR 5891) em cada número publicado.
"""
from __future__ import annotations

import json
from datetime import date
from decimal import ROUND_HALF_EVEN, Decimal
from functools import lru_cache
from pathlib import Path

from .. import config
from .comum import INICIO_CBS, contem, norm, termo

TABELA_BUNDLED = config.APP_DIR / "rules" / "tabela_rfb.json"
TABELA_LOCAL = config.DATA_DIR / "regras" / "tabela_rfb.json"
TRIBUTOS = ("CBS", "IBSUF", "IBSMun")

# Códigos que dependem de quem compra ou de uma condição da operação, não só do produto
CONDICAO_OPERACAO = {
    "200005": "Só na venda a órgão da administração pública ou a entidade de saúde imune (Anexo IV).",
    "200008": "Só na venda a órgão da administração pública (Anexo V).",
    "200011": "Só na venda a órgão da administração pública (Anexo VI).",
    "200043": "Só no fornecimento à administração pública (Anexo XI).",
    "200044": "Só quando o fornecedor for sociedade que atenda às condições do art. 138, § 4º.",
    "515001": "Diferimento: só na venda de insumo agropecuário a produtor rural contribuinte.",
}

# Códigos da LC 214 que a tabela oficial não liga a um NCM (dependem do registro na Anvisa, de o produto ser
# in natura etc.). A base de regras pode trazer outros em ibs_cbs.condicionais.
CONDICIONAIS_PADRAO = [
    {"cclasstrib": "200032", "ncm_prefixos": ["3003", "3004"],
     "condicao": "Medicamento registrado na Anvisa (ou manipulado) que não esteja na alíquota zero."},
    {"cclasstrib": "200009", "ncm_prefixos": ["3003", "3004"],
     "condicao": "Medicamento registrado na Anvisa destinado às doenças e programas do art. 146 (lista do Anexo XIV)."},
    {"cclasstrib": "200053", "ncm_prefixos": ["3002"],
     "condicao": "Soro ou vacina registrado na Anvisa."},
    {"cclasstrib": "200013", "ncm_prefixos": ["9619"],
     "condicao": "Absorvente, tampão higiênico ou coletor menstrual (fraldas não entram)."},
    {"cclasstrib": "620001", "ncm_prefixos": ["271012", "271019", "271020", "2711", "220710", "220720", "3826"],
     "condicao": "Combustível listado no art. 172 (gasolina, diesel, GLP, gás natural, etanol anidro, biodiesel, "
                 "querosene de aviação, óleo combustível). A cobrança monofásica (ad rem) ainda não foi liberada "
                 "na calculadora."},
    {"cclasstrib": "200036", "ncm_prefixos": ["01", "02", "03", "04", "05", "06", "07", "08", "09", "10", "12", "14"],
     "condicao": "Produto agropecuário, aquícola, pesqueiro, florestal ou extrativista vegetal in natura "
                 "(sem industrialização)."},
]


PALAVRAS_VAZIAS = {"DE", "DA", "DO", "DAS", "DOS", "E", "COM", "SEM", "PARA", "EM", "A", "O", "AS", "OS", "KG", "G",
                   "UN", "ML", "L", "PCT", "CX", "LT", "GR", "UND", "TIPO", "C/", "S/"}


def _limpa(t: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "", t or "").lstrip("- ").strip()


def _raiz(t: str) -> str:
    """Tira o plural simples para "coxas" achar "coxa" e vice-versa."""
    if len(t) > 4 and t.endswith("ES") and not t.endswith("TES"):
        return t[:-2]
    if len(t) > 3 and t.endswith("S"):
        return t[:-1]
    return t


def _d(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v))


def arred2(v) -> Decimal:
    return _d(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_EVEN)


def arred4(v) -> Decimal:
    return _d(v).quantize(Decimal("0.0001"), rounding=ROUND_HALF_EVEN)


def _vigente(x: dict, data: str) -> bool:
    return (x.get("inicio") or "0000") <= data and (not x.get("fim") or x["fim"] >= data)


def so_digitos(s) -> str:
    return "".join(c for c in str(s or "") if c.isdigit())


class Tabela:
    def __init__(self, dados: dict, origem: str):
        self.d = dados
        self.origem = origem
        self.versao = dados["versao"]
        self.data_versao = dados["data_versao"]
        self.ncm = dados["ncm"]
        self.classif_id = {c["id"]: dict(c, codigo=cd) for cd, lst in dados["classificacoes"].items() for c in lst}
        self.classif = dados["classificacoes"]
        self.vinculos = dados["vinculos"]
        self.is_ncm = dados.get("is_ncm", [])
        self._por_prefixo: dict[str, list] = {}
        for v in self.vinculos:
            self._por_prefixo.setdefault(v["ncm"], []).append(v)

    def vinculos_do(self, ncm: str) -> list:
        """Vínculos cujo código (capítulo, posição, subposição ou item) é prefixo do NCM."""
        out = []
        for n in range(2, len(ncm) + 1):
            out += self._por_prefixo.get(ncm[:n], [])
        return out

    # ----------------------------------------------------------------------------------------- NCM
    def ncm_vigente(self, ncm: str, data: str) -> bool:
        x = self.ncm.get(ncm)
        return bool(x and len(ncm) == 8 and x[1] <= data and (not x[2] or x[2] >= data))

    def caminho(self, ncm: str) -> list[dict]:
        """Capítulo, posição, subposição e item: o texto oficial da NCM em cada nível."""
        out = []
        for n in (2, 4, 5, 6, 7, 8):
            x = self.ncm.get(ncm[:n])
            if x and len(ncm) >= n:
                out.append({"codigo": ncm[:n], "descricao": _limpa(x[0])})
        return out

    def _textos(self) -> dict:
        if not hasattr(self, "_txt"):
            hoje = date.today().isoformat()
            self._txt = {c: " " + norm(" ".join(x["descricao"] for x in self.caminho(c)))
                         for c in self.ncm if len(c) == 8 and self.ncm_vigente(c, hoje)}
        return self._txt

    def buscar(self, texto: str, limite: int = 40, sinonimos: dict | None = None) -> list[dict]:
        """Busca por código ou por palavra. Nomes do comércio (coxa, picanha, sabonete) vêm do dicionário de
        sinônimos da base de regras, porque a NCM usa termos técnicos ("pedaços de galos e galinhas")."""
        txt = self._textos()
        dig = so_digitos(texto)
        if dig and len(dig) >= 2 and dig == texto.replace(".", "").replace(" ", ""):
            achados = {c: 1 for c in txt if c.startswith(dig)}
        else:
            termos = [_raiz(t) for t in norm(texto).split() if t not in PALAVRAS_VAZIAS and len(t) > 1]
            if not termos:
                return []
            achados: dict[str, float] = {}
            for c, alvo in txt.items():
                n = sum(1 for t in termos if " " + t in alvo)   # começo de palavra: "galo" não acha "regalo"
                if n:
                    achados[c] = n
            for chave, prefixos in (sinonimos or {}).items():
                ch = [_raiz(x) for x in norm(chave).split()]
                if ch and all(any(x == t or t.startswith(x) for t in termos) for x in ch):
                    for c in txt:
                        if any(c.startswith(p) for p in prefixos):
                            achados[c] = achados.get(c, 0) + 3 + len(ch)
            if not achados:
                return []
        ordem = sorted(achados, key=lambda c: (-achados[c], c))[:limite]
        return [{"ncm": c, "descricao": _limpa(self.ncm[c][0]),
                 "caminho": " > ".join(_limpa(x["descricao"])[:60] for x in self.caminho(c)[:-1])} for c in ordem]

    # ------------------------------------------------------------------------------- classificações
    def classificacao(self, codigo: str, data: str, tributo: str = "IBSCBS") -> dict | None:
        lst = [c for c in self.classif.get(codigo, []) if c["tributo"] == tributo]
        vig = [c for c in lst if _vigente(c, data)]
        return (vig or lst or [None])[0]

    def reducao(self, c: dict, tributo: str, data: str) -> Decimal:
        for r in c.get("reducao", {}).get(tributo, []):
            if _vigente(r, data):
                return _d(r["valor"])
        return Decimal("0")

    def aliquota_referencia(self, tributo: str, data: str) -> Decimal | None:
        for a in self.d["aliquotas_referencia"]:
            if a["tributo"] == tributo and _vigente(a, data):
                return _d(a["valor"])
        return None

    def anos_com_aliquota(self) -> list[str]:
        anos = set()
        for a in self.d["aliquotas_referencia"]:
            for ano in range(int(a["inicio"][:4]), int((a.get("fim") or a["inicio"])[:4]) + 1):
                if all(self.aliquota_referencia(t, f"{ano}-06-30") is not None for t in TRIBUTOS):
                    anos.add(str(ano))
        return sorted(anos)

    def aliquotas_do_ano(self, data: str) -> list[dict]:
        out = []
        for t in TRIBUTOS:
            for a in self.d["aliquotas_referencia"]:
                if a["tributo"] == t and _vigente(a, data):
                    out.append({"tributo": t, "valor": a["valor"], "fonte": a.get("fonte", "")})
        return out


def _chave(d: dict) -> tuple:
    return (d.get("data_versao", ""), d.get("versao", ""), d.get("revisao", ""))


@lru_cache(maxsize=1)
def tabela() -> Tabela:
    embutida = json.loads(TABELA_BUNDLED.read_text(encoding="utf-8"))
    if TABELA_LOCAL.exists():
        try:
            local = json.loads(TABELA_LOCAL.read_text(encoding="utf-8"))
            if _chave(local) > _chave(embutida):
                return Tabela(local, "atualizada")
        except (json.JSONDecodeError, KeyError):
            pass
    return Tabela(embutida, "embutida")


# --------------------------------------------------------------------------------------------- cálculo
def aliquotas_efetivas(t: Tabela, c: dict, data: str) -> dict:
    """Alíquota efetiva de cada tributo, como a Calculadora publica (4 casas). None = sem alíquota na base."""
    out = {}
    for trib in TRIBUTOS:
        aliq = t.aliquota_referencia(trib, data)
        if aliq is None or c.get("monofasia"):
            out[trib] = None
            continue
        if c.get("tratamento") == "Suspensão":
            aliq = Decimal("0")
        red = t.reducao(c, trib, data)
        out[trib] = arred4(aliq * (1 - red / 100))
    return out


def calcular(t: Tabela, c: dict, base, data: str) -> dict:
    """CBS, IBS estadual e IBS municipal de um item, pela regra da Calculadora."""
    bc = arred2(max(_d(base or 0), Decimal("0")))
    ef = aliquotas_efetivas(t, c, data)
    val = {k: (arred2(bc * v / 100) if v is not None else None) for k, v in ef.items()}
    return {"base": bc, "aliquotas": ef, "valores": val}


# --------------------------------------------------------------------------------------------- consulta
def _resumo_classif(t: Tabela, c: dict, data: str) -> dict:
    ef = aliquotas_efetivas(t, c, data)
    return {
        "cclasstrib": c["codigo"] if "codigo" in c else None, "cst": c["cst"], "cst_descricao": c["cst_descricao"],
        "descricao": c["descricao"], "anexo": c.get("anexo"),
        "reducao_cbs": float(t.reducao(c, "CBS", data)), "reducao_ibs": float(t.reducao(c, "IBSUF", data)),
        "aliquota_cbs": None if ef["CBS"] is None else float(ef["CBS"]),
        "aliquota_ibs_uf": None if ef["IBSUF"] is None else float(ef["IBSUF"]),
        "aliquota_ibs_mun": None if ef["IBSMun"] is None else float(ef["IBSMun"]),
        "fundamento": c.get("fundamento") or "", "fundamento_texto": c.get("fundamento_texto") or "",
        "tratamento": c.get("tratamento") or "",
    }


def _com_codigo(t: Tabela, codigo: str, data: str) -> dict | None:
    c = t.classificacao(codigo, data)
    return dict(c, codigo=codigo) if c else None


def candidatos(t: Tabela, ncm: str, data: str, condicionais: list | None = None) -> dict:
    """Códigos de IBS/CBS ligados ao NCM na tabela oficial (por produto e por condição da operação)."""
    por_codigo: dict[str, dict] = {}
    for v in t.vinculos_do(ncm):
        if not _vigente(v, data):
            continue
        if any(ncm.startswith(e["ncm"]) and _vigente(e, data) for e in v["excecoes"]):
            continue
        c = t.classif_id.get(v["classif_id"])
        if not c or c["tributo"] != "IBSCBS" or not _vigente(c, data):
            continue
        x = por_codigo.setdefault(c["codigo"], {"c": c, "itens": [], "condicao": CONDICAO_OPERACAO.get(c["codigo"])})
        if v.get("texto") and v["texto"] not in x["itens"]:
            x["itens"].append(v["texto"])
    tem_produto = any(not v["condicao"] for v in por_codigo.values())
    for k in (condicionais or CONDICIONAIS_PADRAO):
        if k["cclasstrib"] == "200036" and tem_produto:
            continue  # in natura: só quando a tabela oficial não traz tratamento mais específico para o NCM
        if any(ncm.startswith(p) for p in k["ncm_prefixos"]) and k["cclasstrib"] not in por_codigo:
            c = _com_codigo(t, k["cclasstrib"], data)
            if c:
                por_codigo[k["cclasstrib"]] = {"c": c, "itens": [k["condicao"]], "condicao": None, "condicional": True}

    # "ressalvados os produtos relacionados no Anexo I": o anexo específico prevalece sobre o genérico
    anexos = {_romano(v["c"].get("anexo")) or _anexo_do_codigo(t, k, data): k for k, v in por_codigo.items()}
    for k, v in list(por_codigo.items()):
        for txt in v["itens"]:
            for ax in _anexos_ressalvados(txt):
                if ax in anexos and anexos[ax] != k:
                    por_codigo.pop(k, None)
                    break
            if k not in por_codigo:
                break

    produto = {k: v for k, v in por_codigo.items() if not v["condicao"]}
    # insumo agropecuário (Anexo IX) depende do uso; com outro tratamento de produto, vira condição da operação
    if "200038" in produto and len(produto) > 1:
        por_codigo["200038"]["condicao"] = ("Só quando vendido como insumo agropecuário ou aquícola (Anexo IX), "
                                            "por exemplo semente para semeadura ou produto para ração.")
        produto.pop("200038")
    operacao = {k: v for k, v in por_codigo.items() if v["condicao"]}
    return {"produto": produto, "operacao": operacao}


CONDICOES_PRODUTO = ("CONFORMIDADE", "REQUISITO", "DESTINAD", "QUANDO", "PROPRIO", "USO ", "EX ", "EX-", "EXCETO",
                     "RESSALVAD", "SEM ADICAO", "IN NATURA", "PRE-COZID", "COZIDO", "REGISTRAD", "INFANTI")


def _anexo_cita_o_ncm(ncm: str, itens: list[str]) -> bool:
    """O texto do anexo cita o código do NCM (posição, subposição ou item) e não põe condição sobre o produto
    (ex.: carnes de 02.07, arroz de 1006.20 e 1006.30). Exclusões só de outros códigos não contam como condição."""
    import re
    if not itens:
        return False
    for txt in itens:
        t = norm(txt.replace("excetofoiesgras", "").replace("exceto foies gras", ""))
        # "exceto os produtos dos códigos 0207.43.00 e 0207.53.00": exclusão por código, não por produto
        t = re.sub(r"EXCETO (OS PRODUTOS )?(DOS |DO |NOS |NO |DA |NA |AS |OS )?(CODIGOS?|SUBPOSICO\w*|POSICO\w*)"
                   r"[ 0-9.,E]*", " ", t)
        codigos = {re.sub(r"\D", "", c) for c in re.findall(r"\b\d{2}\.\d{2}(?:\.\d{1,2}(?:\.\d{2})?)?\b|"
                                                         r"\b\d{4}\.\d{1,2}(?:\.\d{2})?\b", txt)}
        # código residual ("Outros": 3401.11.90, 3004.90.99) junta vários produtos: o nome no anexo restringe
        validos = [c for c in codigos if len(c) >= 4 and not (len(c) == 8 and (c.endswith("90") or c.endswith("99")
                                                                               or c[4:6] in ("90", "99")))]
        if any(ncm.startswith(c) for c in validos) and not any(w in f" {t} " for w in CONDICOES_PRODUTO):
            return True
    return False


def _romano(n) -> str | None:
    """CLTR_ANEXO vem em algarismo arábico ("15"); o texto dos anexos usa romano ("XV")."""
    if not n or not str(n).isdigit():
        return None
    n, out = int(n), ""
    for v, s in ((40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= v:
            out, n = out + s, n - v
    return out


def _anexo_do_codigo(t: Tabela, codigo: str, data: str) -> str | None:
    for v in t.vinculos:
        c = t.classif_id.get(v["classif_id"])
        if c and c["codigo"] == codigo and v.get("anexo"):
            return v["anexo"]
    return None


def _anexos_ressalvados(texto: str) -> list[str]:
    """Anexos citados numa ressalva do texto do anexo ("ressalvados os produtos relacionados nos Anexos I e XV")."""
    import re
    m = re.search(r"ressalvad\w*[^.;]*", texto or "", re.I)
    if not m:
        return []
    trecho = m.group(0)
    out = []
    for g in re.finditer(r"Anexos?\s+((?:[IVXL]+)(?:\s*(?:,|e)\s*[IVXL]+)*)", trecho):
        out += re.findall(r"[IVXL]+", g.group(1))
    return out


def imposto_seletivo(t: Tabela, ncm: str, data: str) -> dict | None:
    ref = max(data, INICIO_CBS)  # o IS começa junto com a CBS
    achados = [x for x in t.is_ncm if ncm.startswith(x["ncm"]) and _vigente(x, ref)]
    vinc = []
    for v in t.vinculos_do(ncm):
        c = t.classif_id.get(v["classif_id"])
        if c and c["tributo"] == "IS" and _vigente(v, ref):
            vinc.append(c["descricao"])
    if not achados and not vinc:
        return None
    aliq = next((x["valor"] for x in achados if x["valor"] is not None), None)
    return {"sujeito": True, "aliquota": aliq, "a_partir_de": "03/2027",
            "observacao": ("Alíquota de " + f"{aliq:g}%" if aliq is not None else
                           "Produto sujeito ao Imposto Seletivo a partir de 01/03/2027; a alíquota ainda não foi fixada "
                           "na base oficial (depende de lei ordinária).")}


def _regra_descricao(base_regras, ncm: str, descricao: str) -> dict | None:
    """Regras da base do programa que confirmam o código pela descrição do produto (ex.: fórmula infantil)."""
    if not base_regras or not descricao:
        return None
    desc = norm(descricao)
    for r in base_regras.ibs.get("regras", []):
        if not any(ncm.startswith(p) for p in r["ncm_prefixos"]):
            continue
        if any(ncm.startswith(e) for e in r.get("excecoes", [])) or contem(desc, r.get("_excluir")):
            continue
        if r.get("_palavras") and contem(desc, r["_palavras"]):
            return r
    return None


def _decidir_codigo(base_regras, ncm: str, desc: str, codigo: str, itens_txt: str) -> tuple[str, str] | None:
    """Aplica a lei à descrição para um código candidato: ("sim"|"nao"|"duvida", motivo). None se não há regra."""
    for r in base_regras.ibs.get("decisoes", []):
        if codigo not in r["codigos"]:
            continue
        if r.get("ncm") and not any(ncm.startswith(p) for p in r["ncm"]):
            continue
        if r.get("texto") and norm(r["texto"]) not in norm(itens_txt):
            continue
        ordem = (("confirmar", "sim"), ("rejeitar", "nao")) if r.get("ordem") == "sim_primeiro" else \
            (("rejeitar", "nao"), ("confirmar", "sim"))
        for k, res in ordem + (("duvida", "duvida"),):
            if contem(desc, r.get("_" + k)):
                return res, r.get(res, "")
        padrao = next((v for p, v in (r.get("padrao_ncm") or {}).items() if ncm.startswith(p)), r.get("padrao", "duvida"))
        return padrao, r.get(padrao, "")
    return None


def _decidir(base_regras, ncm: str, descricao: str, prod: list) -> tuple[str, str] | None:
    """Decide entre os códigos condicionais aplicando a lei à descrição do produto. Retorna (cClassTrib, motivo)
    ou None quando sobra dúvida de verdade. Se nenhum código vale, 000001."""
    if not base_regras or not base_regras.ibs.get("decisoes") or not prod:
        return None
    desc = norm(descricao or "")
    if not desc:
        return None
    negados = []
    duvida = False
    for p in prod:
        d = _decidir_codigo(base_regras, ncm, desc, p["cclasstrib"], " ".join(p.get("itens") or []))
        if d is None or d[0] == "duvida":
            duvida = True
            continue
        if d[0] == "sim":
            return p["cclasstrib"], d[1]
        negados.append(f"{p['cclasstrib']}: {d[1]}" if d[1] else p["cclasstrib"])
    if duvida:
        return None
    return "000001", "; ".join(negados)


def _regra_provavel(base_regras, ncm: str, codigos: set) -> dict | None:
    """Regra da base do programa que liga o NCM a um dos códigos sem exigir palavra (ex.: medicamento 3004 → 200032)."""
    if not base_regras:
        return None
    for r in base_regras.ibs.get("regras", []):
        if (r["cclasstrib"] in codigos and not r.get("_palavras")
                and any(ncm.startswith(p) for p in r["ncm_prefixos"])
                and not any(ncm.startswith(e) for e in r.get("excecoes", []))):
            return r
    return None


def consultar(ncm: str, descricao: str = "", data: str | None = None, base_regras=None) -> dict:
    """Tributação de IBS/CBS (e IS) de um NCM na data, com o grau de certeza e o que conferir, e se o produto é
    da cesta básica (nacional: IBS/CBS zero; SC: ICMS de 7%)."""
    res = _consultar(ncm, descricao, data, base_regras)
    res["cesta_nacional"] = cesta_nacional(res)
    res["cesta_conferir"] = cesta_provavel(res)
    res["cesta_sc"] = cesta_sc(base_regras, res["ncm"], descricao) if base_regras is not None else None
    return res


def _consultar(ncm: str, descricao: str = "", data: str | None = None, base_regras=None) -> dict:
    t = tabela()
    data = data or date.today().isoformat()
    ncm = so_digitos(ncm)
    condicionais = None
    if base_regras is not None:
        condicionais = base_regras.ibs.get("condicionais") or None
    res = {"ncm": ncm, "descricao_produto": descricao or "", "data": data, "tabela": t.versao,
           "ncm_valido": t.ncm_vigente(ncm, data), "ncm_descricao": "", "caminho": t.caminho(ncm),
           "sugestao": None, "situacao": "", "conferir": "", "alternativas": [], "operacao": [],
           "imposto_seletivo": imposto_seletivo(t, ncm, data) if len(ncm) == 8 else None,
           "sem_aliquota": t.aliquota_referencia("CBS", data) is None,
           "aliquotas_referencia": t.aliquotas_do_ano(data)}
    if ncm in t.ncm:
        res["ncm_descricao"] = _limpa(t.ncm[ncm][0])
    if not res["ncm_valido"]:
        res["situacao"] = "NCM_INVALIDO"
        res["conferir"] = ("Produto sem NCM, e a descrição não está no catálogo de produtos." if not ncm else
                           "NCM com 8 dígitos obrigatório." if len(ncm) != 8 else
                           "NCM não existe ou não está vigente na data. Corrija o NCM antes de definir o cClassTrib.")
        return res

    cand = candidatos(t, ncm, data, condicionais)
    integral = _resumo_classif(t, _com_codigo(t, "000001", data), data)
    integral["cclasstrib"] = "000001"
    res["operacao"] = [dict(_resumo_classif(t, v["c"], data), cclasstrib=k, condicao=v["condicao"],
                            itens=v["itens"]) for k, v in sorted(cand["operacao"].items())]
    prod = [dict(_resumo_classif(t, v["c"], data), cclasstrib=k, itens=v["itens"],
                 condicional=bool(v.get("condicional"))) for k, v in sorted(cand["produto"].items())]

    regra = _regra_descricao(base_regras, ncm, descricao)
    if regra and regra["cclasstrib"] in {p["cclasstrib"] for p in prod} | {"000001"}:
        escolhido = next((p for p in prod if p["cclasstrib"] == regra["cclasstrib"]), integral)
        res.update(sugestao=escolhido, situacao="CERTO",
                   conferir=f"Confirmado pela descrição do produto ({regra.get('grupo', '')}).")
        res["alternativas"] = [p for p in prod + [integral] if p["cclasstrib"] != escolhido["cclasstrib"]]
        return res

    anexo_sem_condicao = len(prod) == 1 and _anexo_cita_o_ncm(ncm, prod[0]["itens"])
    decisao = None if anexo_sem_condicao else _decidir(base_regras, ncm, descricao, prod)
    if decisao:
        cod, motivo = decisao
        escolhido = next((p for p in prod if p["cclasstrib"] == cod), integral)
        res.update(sugestao=escolhido, situacao="CERTO", decidido_pela_lei=True,
                   conferir=f"Aplicada a lei pela descrição: {motivo}." if motivo else "Aplicada a lei pela descrição.")
        res["alternativas"] = [p for p in prod + [integral] if p["cclasstrib"] != escolhido["cclasstrib"]]
        return res

    if not prod:
        res.update(sugestao=integral, situacao="CERTO",
                   conferir="Nenhuma redução, isenção ou alíquota zero da LC 214/2025 está ligada a este NCM na "
                            "tabela oficial: tributação integral na venda comum.")
        return res
    if anexo_sem_condicao:
        p = prod[0]
        res.update(sugestao=p, situacao="CERTO",
                   conferir="O anexo da lei cita este NCM sem condição sobre o produto: " + "; ".join(p["itens"][:3]))
        res["alternativas"] = [integral]
        return res
    if len(prod) == 1:
        p = prod[0]
        res.update(sugestao=p, situacao="CONFERIR",
                   conferir="Vale se o produto for: " + "; ".join(p["itens"][:6]) +
                            ". Se não for, use 000001 (tributação integral).")
        res["alternativas"] = [integral]
        return res
    provavel = _regra_provavel(base_regras, ncm, {p["cclasstrib"] for p in prod})
    if provavel:
        escolhido = next(p for p in prod if p["cclasstrib"] == provavel["cclasstrib"])
        outros = [p for p in prod if p is not escolhido]
        res.update(sugestao=escolhido, situacao="CONFERIR",
                   conferir=f"Mais provável para este NCM ({provavel.get('grupo', '')}). Confira se não é: " +
                            " | ".join(f"{p['cclasstrib']}: {'; '.join(p['itens'][:2])}" for p in outros) + ".")
        res["alternativas"] = outros + [integral]
        return res
    res.update(sugestao=None, situacao="AMBIGUO",
               conferir="O NCM aparece em mais de um tratamento. Escolha pelo que o produto é: " +
                        " | ".join(f"{p['cclasstrib']}: {'; '.join(p['itens'][:3])}" for p in prod) +
                        ". Se não for nenhum deles, 000001.")
    res["alternativas"] = prod + [integral]
    return res


def info() -> dict:
    t = tabela()
    return {"versao": t.versao, "data_versao": t.data_versao, "origem": t.origem, "ncms": sum(1 for c in t.ncm if len(c) == 8),
            "cclasstrib": len(t.classif), "anos_com_aliquota": t.anos_com_aliquota(),
            "aliquotas": {ano: t.aliquotas_do_ano(f"{ano}-06-30") for ano in t.anos_com_aliquota()},
            "fonte": t.d.get("fonte", "")}


def _termos(lista):
    return tuple(termo(x) for x in lista)


# ------------------------------------------------------------------------------- escolha e conferência do NCM
def opcoes(res: dict) -> list[dict]:
    """Códigos que podem ser escolhidos para o produto: a sugestão, as alternativas e a tributação integral."""
    vistos, out = set(), []
    for a in ([res["sugestao"]] if res.get("sugestao") else []) + res.get("alternativas", []) + res.get("operacao", []):
        if a and a["cclasstrib"] not in vistos:
            vistos.add(a["cclasstrib"])
            red = a.get("reducao_cbs") or 0
            trat = "integral" if not red else ("alíquota zero" if red >= 100 else f"redução de {red:g}%")
            extra = " (só em operação específica)" if a.get("condicao") else ""
            out.append({"cclasstrib": a["cclasstrib"], "rotulo": f"{a['cclasstrib']} · {trat}{extra}",
                        "descricao": a.get("descricao", "")})
    if "000001" not in vistos:
        out.append({"cclasstrib": "000001", "rotulo": "000001 · integral", "descricao": "Tributação integral"})
    return out


def aplicar_escolha(res: dict, cclasstrib: str, quem: str = "", quando: str = "") -> dict:
    """Resultado com o código escolhido pelo escritório, marcado como confirmado."""
    t = tabela()
    c = t.classificacao(cclasstrib, res["data"])
    if not c:
        return res
    escolhido = _resumo_classif(t, dict(c, codigo=cclasstrib), res["data"])
    escolhido["cclasstrib"] = cclasstrib
    antes = [a for a in ([res["sugestao"]] if res.get("sugestao") else []) + res.get("alternativas", [])
             if a["cclasstrib"] != cclasstrib]
    quando_br = f" em {quando[8:10]}/{quando[5:7]}/{quando[:4]}" if quando and len(quando) >= 10 else ""
    novo = dict(res, sugestao=escolhido, situacao="CERTO", alternativas=antes, confirmado=True,
                conferir=f"Confirmado pelo escritório{(' (' + quem + ')') if quem else ''}{quando_br}.")
    novo["cesta_nacional"] = cesta_nacional(novo)
    novo["cesta_conferir"] = cesta_provavel(novo)
    return novo


# palavras que mostram que o produto é preparado/industrializado: aí o capítulo muda mesmo (milho verde em
# conserva 2005, batata chips 2005, sal temperado 2103, frango empanado 1602)
PREPARADOS = tuple(f" {w}" for w in ("CONSERVA", "CHIPS", "PALHA", "TEMPER", "MOLHO", "EMPANAD", "SACHE", "LATA",
                                     "VIDRO", "SABOR", "RECHEAD", "CONGELAD", "PRONTO", "INSTANT", "PO ", "EM PO",
                                     "DOCE", "GELEIA", "SUCO", "REFRESCO", "BEBIDA", "EXTRATO", "POLPA", "PATE",
                                     "DEFUMAD", "SALGAD", "FRITA", "ASSAD", "COZID", "DESIDRAT", "CRISTALIZ",
                                     "BISCOITO", "BOLO", "SORVETE", "PICOLE", "CREME", "MASSA", "TORRADA", "FATIAD", "COZ",
                                     "DESF", "MISTURA", "SEMOLA", "GRANO", "LACTEA", "TEMP", "PARRIL", "CHURRAS",
                                     "GALETO", "ERVAS", "TRIT", "CHIMICHURRI", "PROTEIN"))


def alerta_ncm(descricao: str, ncm: str, sinonimos: dict | None) -> str:
    """Avisa quando a descrição indica um produto que a NCM classifica em outro código (ex.: picolé em 0811)."""
    if not descricao or not sinonimos or len(ncm or "") != 8:
        return ""
    termos = [_raiz(x) for x in norm(descricao).split() if x not in PALAVRAS_VAZIAS and len(x) > 1
              and not x.isdigit()]
    achados = []
    for k, prefixos in sinonimos.items():
        ch = [_raiz(x) for x in norm(k).split()]
        if ch and all(any(x == t or t.startswith(x) for t in termos) for x in ch):
            achados.append((len(ch), k, prefixos, termos[:len(ch)] == ch))
    # o produto é o que vem no começo da descrição ("BATATA PRINGLES"), não o sabor ("REFRESCO SABOR LARANJA")
    inicio = [a for a in achados if a[3]]
    if not inicio:
        return ""
    achados = [a[:3] for a in achados]
    if any(ncm.startswith(p) for _, _, pre in achados for p in pre):
        return ""
    # mesmo capítulo (ex.: lombo bovino 0201 x lombo 0203; fubá 1103 x 1102): não é erro grosseiro
    if any(ncm[:2] == p[:2] for _, _, pre in achados for p in pre):
        return ""
    resto = " ".join(norm(descricao).split()[max(a[0] for a in inicio):])
    if contem(resto, PREPARADOS):
        return ""
    maior = max(n for n, _, _ in achados)
    sugeridos = [(k, pre) for n, k, pre in achados if n == maior]
    txt = "; ".join(f"{k}: {', '.join(_fmt(p) for p in pre[:3])}" for k, pre in sugeridos[:3])
    return f"A descrição não combina com o NCM {_fmt(ncm)}. NCM esperado ({txt}). Confira a classificação."


def _fmt(n: str) -> str:
    if len(n) == 8:
        return f"{n[:4]}.{n[4:6]}.{n[6:]}"
    if len(n) == 6:
        return f"{n[:4]}.{n[4:]}"
    return n


# ------------------------------------------------------------------------------------------ cesta básica
def cesta_sc(base_regras, ncm: str, descricao: str, uf: str = "SC") -> dict | None:
    """Produto da cesta básica com ICMS reduzido na UF (SC: RICMS/SC-01, Anexo 2, art. 11-A, carga de 7%)."""
    cfg = getattr(base_regras, "cesta_icms", None) or {}
    if not cfg or (uf or "SC").upper() != cfg.get("uf") or len(ncm or "") != 8:
        return None
    desc = f" {norm(descricao)} "
    for it in cfg.get("itens", []):
        if not any(ncm.startswith(p) for p in it["ncm_prefixos"]):
            continue
        if it.get("palavras") and not any(f" {norm(w)}" in desc or norm(w) in desc for w in it["palavras"]):
            continue
        if any(norm(w) in desc for w in it.get("excluir", [])):
            continue
        return {"item": it["item"], "inciso": it["inciso"], "carga": cfg.get("carga", 7.0),
                "fundamento": f"RICMS/SC-01, Anexo 2, art. 11-A, {it['inciso']}", "vigencia": cfg.get("vigencia", "")}
    return None


def cesta_provavel(res: dict | None) -> bool:
    """Sugestão 200003 que ainda pede conferência, mas o Anexo I cita o código exato do NCM (ex.: leite 0401.20.10,
    açúcar 1701.99.00, sal 2501.00.20). A condição é de produto próprio para consumo: num supermercado quase sempre
    vale, mas fica marcado para conferir."""
    if not res or cesta_nacional(res):
        return False
    s = res.get("sugestao") or {}
    n = "".join(ch for ch in str(res.get("ncm") or "") if ch.isdigit())
    if s.get("cclasstrib") != "200003" or len(n) != 8:
        return False
    fmt = f"{n[:4]}.{n[4:6]}.{n[6:]}"
    return fmt in (res.get("conferir") or "") or fmt in str(s.get("texto") or "")


def cesta_nacional(res: dict | None) -> bool:
    """Cesta Básica Nacional de Alimentos (LC 214/2025, Anexo I): IBS e CBS com alíquota zero."""
    s = (res or {}).get("sugestao") or {}
    certo = (res or {}).get("situacao") == "CERTO" or (res or {}).get("confirmado")
    return bool(certo and (s.get("cclasstrib") == "200003" or str(s.get("anexo") or "") == "1"))
