"""Cruzamento com as notas da SEFAZ dentro do Validar SPED: compara o arquivo que está sendo validado (não o importado no
banco) com os XMLs e as planilhas do DF-e já importados do mesmo CNPJ e mês.

O que o programa faz sozinho, porque a nota autorizada pela própria empresa prevalece (com "desfazer" na tela):
- lança a nota de saída da empresa que falta no SPED;
- deixa base, ICMS e valor da nota própria iguais aos destacados; nota própria cancelada vira COD_SIT 02.
O que só muda com a decisão da pessoa, nota a nota: entradas que faltam (a mercadoria pode ter chegado em outro mês),
nota de entrada emitida pelo fornecedor (devolução, recusa ou venda desfeita), crédito maior que o destacado, nota de fornecedor cancelada.

Mês da nota (Perguntas Frequentes da EFD ICMS/IPI 7.9, itens 3.1.1 e 3.2.1): a entrada vai no mês em que a mercadoria
chegou; a saída, no mês da emissão ou no da saída, conforme a legislação do Estado. Lançada pela emissão, com saída depois do
fim do período, o DT_E_S fica vazio. Quando se sabe que a saída foi no mês seguinte, quem decide é a pessoa.

A memória fica em DATA_DIR/sefaz_sped/<cnpj>_<AAAA-MM>.json: decisões, notas lançadas pelo programa e chaves das NF-e do
mês (para saber que uma nota já está no SPED de outro mês).
"""
from __future__ import annotations

import calendar
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

from . import ajuste_sped as aj
from . import credito_simples
from . import cruzamento as cz
from .validador_sped import (CAMPOS, CANC, COD_UF, cnpj_ok, cpf_ok, data, documentos, g, municipios, num)

PREFIXO = "SEFAZ#"
PROPORCIONAL = "crédito proporcional: a venda tem base reduzida para 7% (RICMS/SC, art. 30)"
ACOES = {"lancar", "mes_seguinte", "nao_lancar", "manter", "tirar", "credito_nota", "virar_saida"}
DIAS_FIM = 5                    # nota emitida nos últimos dias do mês: a entrada costuma ser no mês seguinte
TOL, TOL_DOC = 0.011, 0.05
LIMITE = 300


def fv(v: float) -> str:
    return f"{v:.2f}".replace(".", ",")


def _br(iso: str) -> str:
    return f"{iso[8:10]}/{iso[5:7]}/{iso[:4]}" if iso else ""


def _mes(p: str) -> str:
    return f"{p[5:7]}/{p[:4]}"


def _soma_mes(p: str, n: int) -> str:
    t = int(p[:4]) * 12 + int(p[5:7]) - 1 + n
    return f"{t // 12}-{t % 12 + 1:02d}"


def periodo(L) -> str:
    d = data(g(L[0], 4)) if L else None
    return d.strftime("%Y-%m") if d else ""


# ------------------------------------------------------------------ memória
def _arq(cnpj: str, per: str) -> Path:
    from .. import config
    return config.DATA_DIR / "sefaz_sped" / f"{re.sub(r'[^0-9A-Za-z]', '', cnpj or 'x')}_{per}.json"


def memoria(cnpj: str, per: str) -> dict:
    vazia = dict(escolhas={}, lancadas=[], chaves=[])
    try:
        p = _arq(cnpj, per)
        return {**vazia, **json.loads(p.read_text(encoding="utf-8"))} if p.exists() else vazia
    except (OSError, ValueError):
        return vazia


def lembradas(L) -> dict:
    """Decisões de uma validação anterior do mesmo CNPJ e mês. A chave identifica a nota, então valem sempre; a marca
    "lembrada" impede que uma decisão antiga apague do arquivo uma nota que o cliente passou a lançar."""
    m = memoria(g(L[0], 7), periodo(L))
    return {PREFIXO + k: dict(e, lembrada=True) for k, e in m["escolhas"].items()}


def guardar(L, escolhas: dict, s: "Sefaz | None") -> None:
    cnpj, per = g(L[0], 7), periodo(L)
    if not per:
        return
    m = memoria(cnpj, per)
    chaves = {g(L[i], 9) for i, _ in documentos(L) if g(L[i], 5) == "55" and g(L[i], 6) not in CANC and g(L[i], 9)}
    m["escolhas"] = {k[len(PREFIXO):]: {x: v for x, v in e.items() if x != "lembrada"}
                     for k, e in escolhas.items() if k.startswith(PREFIXO)}
    m["lancadas"] = sorted((set(m["lancadas"]) | set(s.lancadas if s else ())) & {
        g(L[i], 9) for i, _ in documentos(L)})
    m["chaves"] = sorted(chaves)
    p = _arq(cnpj, per)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, ensure_ascii=False), encoding="utf-8")


def conferir(ref: str, e: dict) -> str | None:
    """Confere uma decisão deste quadro antes de rodar (None = tudo certo)."""
    if (e or {}).get("acao") not in ACOES or not re.fullmatch(r"[0-9A-Z]{44}", ref[len(PREFIXO):]):
        return "Cruzamento com a SEFAZ: decisão desconhecida."
    n = ref[len(PREFIXO):][25:34].lstrip("0")
    if e.get("data"):
        try:
            date.fromisoformat(str(e["data"]))
        except ValueError:
            return f"Nota {n}: data de entrada inválida."
    if e.get("cfop") not in (None, "", "949"):
        return f"Nota {n}: CFOP do comodato inválido."
    p = e.get("part")
    if p:
        if not str(p.get("nome") or "").strip() or not str(p.get("endereco") or "").strip():
            return f"Nota {n}: informe o nome e o endereço do participante."
        if str(p.get("cod_mun") or "") not in municipios():
            return f"Nota {n}: o código do município (IBGE, 7 dígitos) não existe na tabela."
    return None


# ------------------------------------------------------------------ participantes
def _guardar_participantes(con, linhas) -> None:
    """Os cadastros 0150 dos SPED servem para lançar notas da planilha do DF-e, que não traz nome nem endereço. O que
    veio de XML não muda."""
    mun, ufs = municipios(), {n: uf for uf, n in COD_UF.items()}
    reg = []
    for r in linhas:
        doc = g(r, 5) or g(r, 6)
        if g(r, 3) and g(r, 8) in mun and (cnpj_ok(doc) if g(r, 5) else cpf_ok(doc)):
            reg.append((doc, g(r, 3), g(r, 7), g(r, 8), ufs.get(g(r, 8)[:2], ""), g(r, 10), g(r, 11), g(r, 12), g(r, 13)))
    con.executemany("INSERT INTO participantes_xml (cnpj, nome, ie, cod_mun, uf, endereco, numero, complemento, bairro) "
                    "VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(cnpj) DO NOTHING", reg)


def _participantes_dos_importados(con, emp: int) -> None:
    for a in con.execute("SELECT caminho FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_ICMS_IPI'", (emp,)).fetchall():
        linhas = []
        try:
            with open(a["caminho"] or "", encoding="latin-1") as f:
                for ln in f:
                    if ln.startswith("|0150|"):
                        linhas.append(ln.strip()[1:-1].split("|"))
                    elif ln.startswith("|0990|"):
                        break
        except OSError:
            continue
        _guardar_participantes(con, linhas)


# ------------------------------------------------------------------ lançamento de nota
class _Lancador(aj.Corretor):
    """Monta C100, C170 e C190 de uma nota da SEFAZ com as regras do "Corrigir SPED pelo SEFAZ", sobre o arquivo que está
    na validação."""

    def __init__(self, con, emp: int, per: str, L):
        super().__init__(con, emp, per, [])
        self.part_por_cnpj, self.cod_0200, self.unidades, self.naturezas = {}, {}, set(), set()
        c170 = iguais = 0
        for r in L:
            if r[0] == "0150":
                for doc in (g(r, 5), g(r, 6)):
                    if doc:
                        self.part_por_cnpj.setdefault(doc, g(r, 2))
            elif r[0] == "0200":
                self.cod_0200[g(r, 2)] = r
            elif r[0] == "0190":
                self.unidades.add(g(r, 2).upper())
            elif r[0] == "0400":
                self.naturezas.add(g(r, 2))
            elif r[0] == "C170" and c170 < 2000:
                c170 += 1
                iguais += g(r, 12) == g(r, 11)
        self.nat_e_cfop = c170 > 0 and iguais > c170 / 2
        self.tam = {k: n + 2 for k, n in CAMPOS.items()}
        self.c170_propria = set()              # NF-e e NFC-e próprias vão só com o C190 (Guia Prático, Exceções 2 e 9)
        self.novas_0400, self.novas_0190, self.novos_0200 = [], [], {}
        self.xitens, self.de_para = {}, {}

    def cadastros(self) -> list[tuple[str, list[list[str]]]]:
        lista = lambda regs: [r.f[1:-1] for r in regs]  # noqa: E731
        return [("0150", lista(self.novos_0150)), ("0190", lista(self.novas_0190)),
                ("0200", lista(self.novos_0200.values())), ("0400", lista(self.novas_0400))]


# ------------------------------------------------------------------ cruzamento
class Sefaz:
    def __init__(self, L, con, emp: int, escolhas: dict):
        self.compra_isenta = lambda r: False      # trocado pela regra do Corretor (ver correcao_validacao.compra_isenta)
        self.compra_reduzida = lambda r, i, anotar=False: 1.0   # idem (ver correcao_validacao.compra_reduzida)
        self.con, self.emp = con, emp
        self.cnpj, self.per = g(L[0], 7), periodo(L)
        self.fim = f"{self.per}-{calendar.monthrange(int(self.per[:4]), int(self.per[5:]))[1]:02d}"
        self.esc = {k[len(PREFIXO):]: e for k, e in escolhas.items() if k.startswith(PREFIXO)}
        self.mem = memoria(self.cnpj, self.per)
        self.lancadas: set[str] = set()        # lançadas nesta validação
        self.acertadas: list[dict] = []
        self.erros: dict[str, dict] = {}       # chave -> por que não foi lançada
        self.efeitos: dict[str, dict] = {}     # motivo -> quanto o ICMS mudou nesta validação
        self.nomes: dict[str, str] = {}        # CNPJ -> nome, para as notas que não estão no arquivo
        self.feito = False
        self.produtos_sped = None              # ItensSefaz, posto pela validação (produtos das compras iguais aos da nota)
        self.simples = None                    # CreditoSimples, posto pelo Corretor (só SC)
        ant, prox = _soma_mes(self.per, -1), _soma_mes(self.per, 1)
        self.notas = self._carregar([ant, self.per])
        self.tem_mes = any(x["periodo"] == self.per for x in self.notas.values())
        self.assinadas: set[str] = set()       # chaves que já estão num SPED assinado de mês anterior
        self.num_assinadas: set[tuple] = set()    # as mesmas notas, por fornecedor e número (chave que falta ou errada no SPED)
        self.meses_assinados: set[str] = set()
        self.em_outro, meses = self._outros_meses()
        self.ant_assinado = ant in self.meses_assinados
        self.tem_ant, self.tem_prox, self.meses = ant in meses, prox in meses, meses
        self.L0 = [list(r) for r in L]         # arquivo recebido: a compra desfeita é procurada nele
        self.decididas: dict[str, tuple] = {}  # nota de entrada do fornecedor -> (decisão do programa, motivo)
        self.adiadas = {k for k, e in memoria(self.cnpj, ant)["escolhas"].items() if e.get("acao") == "mes_seguinte"}
        _guardar_participantes(con, [r for r in L if r[0] == "0150"])
        if any(not self._nome(x["cnpj_part"] or "") for x in self.notas.values() if x["modelo"] == "55" and x["ind_emit"] == "1"):
            _participantes_dos_importados(con, emp)      # a planilha não traz o nome: procura nos SPED de outros meses
            self.nomes.clear()
        from .avaliacao_itens import Avaliacao
        self.avaliacao = Avaliacao(self)

    def _carregar(self, meses: list[str]) -> dict:
        marc = ",".join("?" * len(meses))
        notas = {x["id"]: dict(x) for x in self.con.execute(
            f"SELECT * FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND periodo IN ({marc}) AND modelo IN "
            "('55','65') AND (cnpj_estab IS NULL OR cnpj_estab=?)", (self.emp, *meses, self.cnpj)) if x["chave"]}
        for x in notas.values():
            x.update(vl=x["vl_doc"] or 0.0, bc=0.0, icms=0.0, st=0.0, n_itens=0, espelho=x["ind_emit"] == "1")
        for r in self.con.execute(
                "SELECT nota_id, cst_icms, substr(cfop,1,1) dig, count(*) n, sum(vl_bc_icms) bc, sum(vl_icms) icms, "
                "sum(vl_cred_sn) sn, "
                f"sum(vl_icms_st) st FROM itens_nota WHERE empresa_id=? AND origem='XML' AND periodo IN ({marc}) "
                "GROUP BY 1,2,3", (self.emp, *meses)):
            x = notas.get(r["nota_id"])
            if x is None:
                continue
            x["n_itens"] += r["n"]
            x["bc"] += r["bc"] or 0.0
            x["icms"] += (r["sn"] if x["ind_emit"] == "1" and len(r["cst_icms"] or "") == 4 else r["icms"]) or 0.0
            if cz._st_da_operacao(r["cst_icms"]):
                x["st"] += r["st"] or 0.0
            x["espelho"] = x["espelho"] and r["dig"] in ("1", "2", "3")
        for x in notas.values():
            x["espelho"] = x["espelho"] and x["n_itens"] > 0
            x["simples"] = x["ind_emit"] == "1" and (x["crt_emit"] or "") in ("1", "2", "4")
            x["oper"] = "1" if x["espelho"] else x["ind_oper"]
        return {x["chave"]: x for x in notas.values()}

    def _outros_meses(self) -> tuple[dict, set]:
        """Chave -> mês em que a nota já está escriturada, pelos SPED importados e pelos já validados aqui."""
        onde, meses = {}, set()
        for r in self.con.execute(
                "SELECT n.chave, n.cod_sit, n.cnpj_part, n.modelo, n.serie, n.numero, n.ind_emit, a.assinado, substr(a.periodo_ini,1,7) p FROM notas_fiscais n JOIN arquivos_sped a ON "
                "a.id=n.arquivo_id WHERE n.empresa_id=? AND n.origem='SPED_ICMS' AND (n.cnpj_estab IS NULL OR "
                "n.cnpj_estab=?) AND substr(a.periodo_ini,1,7)<>? AND n.modelo='55'", (self.emp, self.cnpj, self.per)):
            meses.add(r["p"])
            if r["assinado"] and r["p"] < self.per:
                self.meses_assinados.add(r["p"])
                if r["ind_emit"] == "1" and (r["cod_sit"] or "00") not in CANC:
                    self.num_assinadas.add(self._numero(r))
            if r["chave"] and (r["cod_sit"] or "00") not in CANC:
                onde.setdefault(r["chave"], r["p"])
                if r["assinado"] and r["p"] < self.per:
                    self.assinadas.add(r["chave"])
                    onde[r["chave"]] = r["p"]
        for p in sorted(_arq(self.cnpj, self.per).parent.glob(f"{_arq(self.cnpj, self.per).stem[:-8]}_*.json")):
            mes = p.stem[-7:]
            if mes != self.per:
                m = memoria(self.cnpj, mes)
                meses.add(mes)
                for k in m["chaves"]:
                    onde.setdefault(k, mes)
        return onde, meses

    @staticmethod
    def _numero(x) -> tuple:
        return (x["cnpj_part"] or "", x["modelo"], (x["serie"] or "").lstrip("0"), (x["numero"] or "").lstrip("0"))

    def itens(self, chave: str) -> list[dict]:
        nao = self.notas[chave].get("cred_sn_txt") == "nao"       # a própria nota diz que não gera crédito
        return [dict(r, sn_nao=nao) for r in self.con.execute(
            "SELECT * FROM itens_nota WHERE nota_id=? ORDER BY CAST(num_item AS INTEGER)", (self.notas[chave]["id"],))]

    def _nome(self, doc: str) -> str:
        """Nome do participante nos cadastros já lidos (0150 dos SPED e XMLs). A planilha do DF-e não traz o nome; sem o
        CNPJ da nota, vale o de outro estabelecimento da mesma empresa."""
        if doc not in self.nomes:
            p = self.con.execute("SELECT nome FROM participantes_xml WHERE nome<>'' AND (cnpj=? OR length(cnpj)=14 AND "
                                 "substr(cnpj,1,8)=? AND ?=14) ORDER BY cnpj<>? LIMIT 1", (doc, doc[:8], len(doc), doc)).fetchone()
            self.nomes[doc] = p["nome"] if p else ""
        return self.nomes[doc]

    @staticmethod
    def _destacado(i) -> float:
        """Crédito que a nota dá no item: o ICMS destacado ou, no fornecedor do Simples (CSOSN), o crédito permitido."""
        return (i["vl_cred_sn"] if len(i["cst_icms"] or "") == 4 else i["vl_icms"]) or 0.0

    def produtos(self, chave: str) -> list[dict]:
        """Produtos da nota para a tela reconhecer a mercadoria."""
        return [dict(desc=i["descricao"] or i["cod_item"] or "", cfop=i["cfop"] or "", ncm=i["ncm"] or "",
                     vl=round(i["vl_item"] or 0.0, 2),
                     icms=round(self._destacado(i), 2))
                for i in self.itens(chave)]

    # -------------------------------------------------------------- notas que faltam
    @staticmethod
    def _no_arquivo(L) -> tuple[set, set]:
        """Chaves e números que o arquivo já tem (o número acha a nota lançada com a chave errada)."""
        doc = {g(r, 2): g(r, 5) or g(r, 6) for r in L if r[0] == "0150"}
        chaves, numeros = set(), set()
        for i, _ in documentos(L):
            c = L[i]
            chaves.add(g(c, 9))
            numeros.add(("" if g(c, 3) == "0" else doc.get(g(c, 4), "?"), g(c, 5), g(c, 7).lstrip("0"), g(c, 8).lstrip("0")))
        return chaves, numeros

    def faltantes(self, L) -> list[dict]:
        chaves, numeros = self._no_arquivo(L)
        out = []
        for ch, x in self.notas.items():
            if x["cancelada"] or ch in chaves or ("" if x["ind_emit"] == "0" else x["cnpj_part"], x["modelo"],
                                                   (x["serie"] or "").lstrip("0"), (x["numero"] or "").lstrip("0")) in numeros:
                continue
            f = self._situar(x, chaves, L)
            if f and f["grupo"] in ("faltando", "mes_anterior", "mes_seguinte") and ch not in self.esc and (y := self._desfeita_por(x)):
                f = dict(grupo="fora", auto=False, sozinha=True, motivo=f"A nota {cz._num(y['numero'])}, de {_br(y['data'])}, do "
                         "próprio fornecedor, desfaz esta venda, e ela não foi lançada: as duas ficam fora e o ICMS não muda. Não "
                         "precisa perguntar ao cliente.")
            if f and f["grupo"] != "outro_mes" and (self.esc.get(ch) or {}).get("acao") in ("nao_lancar", "tirar"):
                f = dict(f, grupo="fora", auto=False)
            if f:
                doc = x["cnpj_part"] or ""
                e = self.esc.get(ch) or {}
                out.append(dict(ref=PREFIXO + ch, chave=ch, numero=cz._num(x["numero"]), serie=x["serie"], modelo=x["modelo"],
                                data=x["data"], dt_sai=x.get("dt_sai") or "", oper=x["oper"], emit=x["ind_emit"], doc=doc,
                                nome=self._nome(doc), vl=round(x["vl"], 2), icms=round(x["icms"], 2), acao=e.get("acao", ""), **f))
        return sorted(out, key=lambda z: (z["oper"] != "1", z["data"] or "", z["numero"].zfill(9)))

    @staticmethod
    def _antes(a: dict, b: dict) -> bool:
        """A nota 'a' foi emitida antes da 'b' (mesmo emitente). No mesmo dia e na mesma série, vale o número."""
        if a["data"] != b["data"]:
            return a["data"] < b["data"]
        n = [int(z["numero"]) if (z["numero"] or "").isdigit() else 0 for z in (a, b)]
        return (a["serie"] or "").lstrip("0") != (b["serie"] or "").lstrip("0") or n[0] < n[1]

    def _bem_emprestado(self, x: dict) -> bool:
        """Só itens de comodato (x908/x909). O retorno de um bem emprestado não desfaz a remessa de outro."""
        itens = self.itens(x["chave"]) if x["chave"] in self.notas else []
        return bool(itens) and all((i["cfop"] or "")[1:] in ("908", "909") for i in itens)

    def _desfeita_por(self, x: dict) -> dict | None:
        """A nota de entrada do próprio fornecedor que desfaz esta compra não lançada, quando ela também fica fora."""
        if x["oper"] != "0" or x["ind_emit"] != "1":
            return None
        emprestado = self._bem_emprestado(x)
        for y in self.notas.values():
            if not y["espelho"] or y["cancelada"] or y["cnpj_part"] != x["cnpj_part"] or not self._antes(x, y):
                continue
            ref = y.get("chave_ref") or ""
            if not ref and emprestado:          # sem a referência, o mesmo valor pode ser a troca de um bem por outro
                continue
            if ref != x["chave"] if ref else abs(y["vl"] - x["vl"]) > TOL_DOC or abs(y["icms"] - x["icms"]) > TOL_DOC:
                continue
            acao = (self.esc.get(y["chave"]) or {}).get("acao")
            if acao in ("nao_lancar", "tirar") or not acao and self.decidir_espelho(y)[0] == "fora":
                return y
        return None

    def compra_original(self, x: dict, L) -> dict | None:
        """A compra que a nota de entrada do fornecedor desfaz: pela chave referenciada ou, sem ela, a nota do mesmo
        fornecedor com o mesmo valor e o mesmo ICMS que está neste SPED."""
        ref = x.get("chave_ref") or ""
        doc = {g(r, 2): g(r, 5) or g(r, 6) for r in L if r[0] == "0150"}
        achadas = []
        for i, filhos in documentos(L):
            c = L[i]
            if g(c, 5) != "55" or g(c, 2) != "0" or g(c, 3) != "1" or g(c, 6) in CANC or g(c, 9) == x["chave"]:
                continue
            if g(c, 9) != ref if ref else (doc.get(g(c, 4)) != x["cnpj_part"]
                                           or (self.notas.get(g(c, 9)) or {}).get("espelho")
                                           or self._bem_emprestado(dict(chave=g(c, 9)))
                                           or {g(L[j], 3)[1:] for j in filhos if L[j][0] == "C190"} == {"908"}):
                continue
            t = self._totais([c, *(L[j] for j in filhos)])
            if not ref and (abs(t["vl"] - x["vl"]) > TOL_DOC or abs(t["icms"] - x["icms"]) > TOL_DOC):
                continue
            dt = data(g(c, 10))
            achadas.append(dict(chave=g(c, 9), numero=g(c, 8), serie=g(c, 7), data=dt.isoformat() if dt else "", icms=round(t["icms"], 2),
                                vl=round(t["vl"], 2), referenciada=bool(ref)))
        antes = [a for a in achadas if a["referenciada"] or self._antes(a, x)]
        if achadas:                                    # a última antes desta nota; sem ela, a primeira depois
            return max(antes, key=lambda a: a["data"]) if antes else min(achadas, key=lambda a: a["data"])
        if ref:
            onde = self.em_outro.get(ref)
            return dict(chave=ref, numero=cz._num(ref[25:34]), data="", icms=None, vl=None, referenciada=True,
                        mes=_mes(onde) if onde else "")
        return None

    def _no_banco(self, x: dict) -> str:
        """Mês do SPED anterior que tem a compra desfeita (mesmo fornecedor, valor e ICMS), quando a nota não a cita."""
        r = self.con.execute(
            "SELECT substr(a.periodo_ini,1,7) p FROM notas_fiscais n JOIN arquivos_sped a ON a.id=n.arquivo_id WHERE "
            "n.empresa_id=? AND n.origem='SPED_ICMS' AND n.ind_oper='0' AND n.ind_emit='1' AND n.cnpj_part=? AND (n.data<? OR "
            "n.data=? AND (ltrim(coalesce(n.serie,''),'0')<>ltrim(?,'0') OR CAST(n.numero AS INTEGER)<?)) AND "
            "substr(a.periodo_ini,1,7)<? AND abs(n.vl_doc-?)<=? AND abs(coalesce(n.vl_icms,0)-?)<=? AND n.chave<>? "
            "ORDER BY n.data DESC LIMIT 1",
            (self.emp, x["cnpj_part"], x["data"], x["data"], x["serie"] or "", int(cz._num(x["numero"]) or 0), self.per, x["vl"], TOL_DOC, x["icms"], TOL_DOC, x["chave"])).fetchone()
        return r["p"] if r else ""

    def decidir_espelho(self, x: dict) -> tuple[str, str]:
        """O que fazer com a nota de entrada do fornecedor que desfaz uma compra: ('saida', motivo) quando a compra foi
        lançada; ('fora', motivo) quando não foi; ('', motivo) quando falta o SPED do mês da compra para saber."""
        if x["chave"] in self.decididas:
            return self.decididas[x["chave"]]
        c, ref = self.compra_original(x, self.L0), x.get("chave_ref") or ""
        aqui = c and c["vl"] is not None and (c["referenciada"] or self._antes(c, x))
        mes = (f"20{ref[2:4]}-{ref[4:6]}" if ref else "")
        if self._bem_emprestado(x):
            r = ("fora", "É o retorno de um bem que estava em comodato, registrado pelo próprio fornecedor: não desfaz compra nem mexe "
                         "no ICMS, então fica fora. Oriente o cliente: na próxima retirada, é ele quem emite a nota (CFOP 5.909 ou "
                         "6.909).")
        elif aqui and (c["icms"] > TOL or x["icms"] <= TOL):
            r = ("saida", f"A compra desfeita é a nota {c['numero']} de {_br(c['data'])}, lançada neste SPED com crédito de "
                          f"{fv(c['icms'])}: esta entra como saída e devolve o crédito.")
        elif aqui:
            r = ("", f"A compra desfeita é a nota {c['numero']}, lançada neste SPED sem crédito, e esta nota destaca ICMS. "
                     "Decida se ela entra como saída.")
        elif c and c["vl"] is None and c["mes"]:
            r = ("saida", f"A compra desfeita é a nota {c['numero']}, do SPED de {c['mes']}: esta entra como saída e devolve o "
                          "crédito.")
        elif ref and (self.esc.get(ref) or {}).get("acao") == "lancar":
            r = ("saida", f"Você lançou a compra desfeita, a nota {cz._num(ref[25:34])}: esta entra como saída e devolve o crédito.")
        elif ref and (mes == self.per or mes in self.meses):
            r = ("fora", f"A compra desfeita é a nota {cz._num(ref[25:34])}, de {_mes(mes)}, que não foi lançada: as duas ficam "
                         "fora e o ICMS não muda.")
        elif not ref and (onde := self._no_banco(x)):
            r = ("saida", f"A compra desfeita está no SPED de {_mes(onde)} (mesmo fornecedor, valor e ICMS): esta entra como saída "
                          "e devolve o crédito.")
        elif not ref and self.tem_ant:
            r = ("fora", f"Não há compra deste fornecedor com o mesmo valor neste SPED nem no de {_mes(_soma_mes(self.per, -1))}: "
                         "a venda desfeita não foi lançada, então esta fica fora.")
        else:
            falta = _mes(mes if ref else _soma_mes(self.per, -1))
            r = ("", f"Nota do fornecedor que desfaz uma venda{f' (a nota {cz._num(ref[25:34])})' if ref else ''}, e o programa não "
                     f"tem o SPED de {falta}. Só falta dizer uma coisa: a compra desfeita foi lançada com crédito? Veja no seu "
                     "sistema.")
        self.decididas[x["chave"]] = r
        return r

    def _acao_espelho(self, x: dict) -> str:
        """Decisão da pessoa ou, sem ela, a do programa, para a nota que está no SPED como entrada."""
        return (self.esc.get(x["chave"]) or {}).get("acao") or {"saida": "virar_saida", "fora": "tirar"}.get(
            self.decidir_espelho(x)[0], "")

    def _motivo_espelho(self, x: dict, compra: dict | None) -> str:
        t = "Nota de entrada emitida pelo fornecedor ou cliente (devolução, recusa ou venda desfeita), não é venda da empresa. "
        if not compra:
            return t + ("Não achei a compra original nos SPED lidos. Se a compra foi lançada com crédito em outro mês, lance esta "
                        "como saída; se a mercadoria não entrou e a compra não foi lançada, deixe fora.")
        n = compra["numero"]
        if compra["vl"] is None:
            return t + (f"A compra original é a nota {n}, " + (f"do SPED de {compra['mes']}: lance esta como saída para devolver o "
                        "crédito." if compra["mes"] else "que não está nos SPED lidos: se a mercadoria não entrou, deixe as duas "
                        "fora."))
        if not compra["referenciada"] and not self._antes(compra, x):
            return t + (f"A nota {n}, emitida depois ({_br(compra['data'])}) com o mesmo valor, está lançada: parece venda desfeita e "
                        "faturada de novo. Nesse caso esta fica fora, salvo se a primeira venda foi lançada em outro mês.")
        return t + (f"{'A compra original' if compra['referenciada'] else 'A compra parece'}{' é' if compra['referenciada'] else ' ser'} "
                    f"a nota {n} de {_br(compra['data'])}, lançada neste SPED com crédito de {fv(compra['icms'])}. Se a mercadoria "
                    "chegou e voltou, esta vai como saída; se foi recusada, saem as duas.")

    def _situar(self, x: dict, chaves: set, L) -> dict | None:
        """Em que mês a nota deve estar: grupo (outro_mes, mes_seguinte, mes_anterior, faltando), motivo e se o programa
        lança sozinho. None = não diz respeito a este mês."""
        ch, sai, per = x["chave"], x.get("dt_sai") or "", self.per
        prox = _soma_mes(per, 1)
        onde = self.em_outro.get(ch)
        f = lambda grupo, motivo, auto=False: dict(grupo=grupo, motivo=motivo, auto=auto)  # noqa: E731
        if x["periodo"] != per:                                     # emitida no mês anterior
            if onde or x["oper"] != "0":
                return None
            ini = f"{x['periodo']}-{calendar.monthrange(int(x['periodo'][:4]), int(x['periodo'][5:]))[1] - DIAS_FIM + 1:02d}"
            if self.ant_assinado and x["ind_emit"] == "1":     # regra da Lariane (23/12/2026)
                if self._numero(x) in self.num_assinadas:
                    return None
                return f("mes_anterior", f"Emitida em {_br(x['data'])} e fora do SPED assinado de {_mes(x['periodo'])}: entra neste "
                                         "mês. Se não chegou ou já entrou em outro mês, desfaça aqui.",
                         (self.esc.get(ch) or {}).get("acao") in (None, "", "lancar"))
            if ch in self.adiadas:
                return f("mes_anterior", f"Você marcou em {_mes(x['periodo'])} que ela entraria neste mês, e ela não está no SPED.")
            if sai[:7] == per:
                return f("mes_anterior", f"Emitida em {_br(x['data'])}, com saída do fornecedor em {_br(sai)}: a entrada é "
                                         "deste mês ou de depois.")
            if self.tem_ant and x["data"] >= ini:
                return f("mes_anterior", f"Emitida em {_br(x['data'])} e fora do SPED de {_mes(x['periodo'])}: provável "
                                         "entrada deste mês.")
            return None
        if onde:
            return f("outro_mes", f"Já está no SPED de {_mes(onde)}: não precisa procurar.")
        if (self.esc.get(ch) or {}).get("acao") == "mes_seguinte":
            return f("mes_seguinte", f"Marcada por você como nota de {_mes(prox)}." + (
                f" O SPED de {_mes(prox)} já foi lido e ela não está lá." if self.tem_prox else
                f" Ela volta a aparecer quando o SPED de {_mes(prox)} for validado, se não estiver nele."))
        if x["espelho"]:
            compra = self.compra_original(x, L)
            dec, motivo = self.decidir_espelho(x)
            acao = (self.esc.get(ch) or {}).get("acao")
            if acao:
                return dict(f("faltando", self._motivo_espelho(x, compra)), espelho=True, compra=compra)
            return dict(f("fora" if dec == "fora" else "faltando", motivo, dec == "saida"), espelho=True, compra=compra,
                        sozinha=bool(dec))
        if x["oper"] == "1":
            if sai > self.fim:
                return f("mes_seguinte", f"Emitida em {_br(x['data'])}, com saída em {_br(sai)}. Se lançar neste mês, a data de "
                                         "saída vai vazia, como pede a EFD.")
            return f("faltando", "Nota de saída emitida pela empresa e autorizada na SEFAZ: o débito é deste mês.", True)
        if x["ind_emit"] == "0":
            return f("faltando", "Nota de entrada emitida pela própria empresa.")
        if sai > self.fim:
            return f("mes_seguinte", f"Saiu do fornecedor em {_br(sai)}: não pode ter chegado neste mês.")
        if x["data"] > f"{self.fim[:8]}{int(self.fim[8:]) - DIAS_FIM:02d}":
            if self.tem_prox:
                return f("faltando", f"Emitida em {_br(x['data'])}, no fim do mês, e também não está no SPED de {_mes(prox)}.")
            return f("mes_seguinte", f"Emitida em {_br(x['data'])}, no fim do mês: provável entrada em {_mes(prox)}. O programa "
                                     f"confere sozinho quando o SPED de {_mes(prox)} for importado ou validado.")
        return f("faltando", "Emitida no mês e não encontrada em nenhum SPED lido.")

    def lancar(self, c) -> None:
        """Lança no arquivo (c = Corretor da validação) as saídas próprias que faltam e as notas confirmadas na tela."""
        if self.feito:
            return
        self.feito = True
        L = c.L
        tirar = {ch for ch, e in self.esc.items() if e.get("acao") in ("nao_lancar", "mes_seguinte") and not e.get("lembrada")
                 and ch in self.mem["lancadas"]}
        if tirar:
            fora = set()
            for i, filhos in documentos(L):
                if g(L[i], 9) in tirar:
                    fora.update([i, *filhos])
                    c.mudou("SEFAZ_LANCADA", L[i], "nota", "lançada pelo programa", "tirada (desfeito na tela)", g(L[i], 8))
            L[:] = [r for i, r in enumerate(L) if i not in fora]
        lista = [f for f in self.faltantes(L) if (f["acao"] == "lancar" or f["auto"]) and f["grupo"] not in ("outro_mes", "fora")]
        if not lista:
            return
        lan = _Lancador(self.con, self.emp, self.per, L)
        lan.xml, lan.xitens = aj._xml_da_empresa(self.con, self.emp, {f["chave"] for f in lista})
        if any(f["emit"] == "1" for f in lista):
            lan.de_para = aj._de_para_produtos(self.con, self.emp)
            if self.produtos_sped:             # o vínculo aprendido no SPED pode ser o errado: só serve o do mesmo produto
                self.produtos_sped.conferir_vinculos(lan)
        novas, procurou = [], False
        for f in lista:
            ch, x, e = f["chave"], self.notas[f["chave"]], self.esc.get(f["chave"]) or {}
            dt_es = x["data"]
            if f["oper"] == "0":
                dt_es = e.get("data") or max(x["data"], f"{self.per}-01")
                if not max(x["data"], f"{self.per}-01") <= dt_es <= self.fim:
                    self.erros[ch] = dict(motivo=f"A data de entrada {_br(dt_es)} tem de ficar entre a emissão e o fim do mês.")
                    continue
            elif x.get("dt_sai"):
                dt_es = "" if x["dt_sai"] > self.fim else max(x["dt_sai"], x["data"])
            doc = f["doc"]
            if f["modelo"] == "55" and doc not in lan.part_por_cnpj:
                if e.get("part"):
                    p = e["part"]
                    _guardar_participantes(self.con, [["0150", "", str(p.get("nome")).strip(), "1058", doc if len(doc) == 14 else "",
                                                       doc if len(doc) == 11 else "", re.sub(r"\D", "", str(p.get("ie") or "")),
                                                       str(p.get("cod_mun")), "", str(p.get("endereco")).strip(),
                                                       str(p.get("numero") or ""), "", str(p.get("bairro") or "")]])
                elif not procurou and not self.con.execute("SELECT 1 FROM participantes_xml WHERE cnpj=?", (doc,)).fetchone():
                    procurou = True
                    _participantes_dos_importados(self.con, self.emp)
            antes = len(lan.nao)
            nota = lan._nota_nova(dict(lan.xml[ch], ind_oper=f["oper"], espelho=x["espelho"], cfop_comodato=e.get("cfop")), dict(
                titulo="Nota da SEFAZ que faltava", numero=x["numero"], chave=ch))
            if not nota:
                falta = f["modelo"] == "55" and doc not in lan.part_por_cnpj
                self.erros[ch] = dict(falta_part=falta, motivo=(
                    f"Falta o cadastro do participante (CNPJ/CPF {doc}): a planilha do DF-e não traz nome e endereço. Importe o "
                    "XML da nota ou preencha aqui.") if falta else (lan.nao[antes]["motivo"] if len(lan.nao) > antes else
                                                                    "A nota não tem itens na planilha ou no XML importado."))
                continue
            linhas = [r.f[1:-1] for r in nota]
            linhas[0][10] = dt_es[8:10] + dt_es[5:7] + dt_es[:4] if dt_es else ""
            novas += linhas
            self.lancadas.add(ch)
            v = sum(num(g(r, 7)) for r in linhas if r[0] == "C190")
            if f["oper"] == "1":
                self._efeito("Devolução ao fornecedor lançada como saída" if x["espelho"] else "Saídas que faltavam, lançadas", v)
            else:
                self._efeito("Compras que faltavam, lançadas", 0.0, v)
            c.mudou("SEFAZ_LANCADA", linhas[0], "nota", "não escriturada",
                    f"{'saída' if f['oper'] == '1' else 'entrada'} lançada pelos documentos da SEFAZ: valor {fv(x['vl'])}, ICMS "
                    f"{fv(sum(num(g(r, 7)) for r in linhas if r[0] == 'C190'))}", f["numero"])
        if not novas:
            return
        fim = max((max([i, *filhos]) for i, filhos in documentos(L)), default=None)
        if fim is None:
            fim = next(i for i, r in enumerate(L) if r[0] == "C001")
            L[fim][1] = "0"
        L[fim + 1:fim + 1] = novas
        for reg, linhas in lan.cadastros():
            if linhas:
                pos = c._pos_cad(reg)
                L[pos:pos] = linhas
        if self.produtos_sped:
            self.produtos_sped.aplicar(L, {r[8] for r in novas if r[0] == "C100"})

    # -------------------------------------------------------------- notas que estão no arquivo
    def _totais(self, d) -> dict:
        t = dict(vl=num(g(d[0], 12)), bc=0.0, icms=0.0, st=0.0)
        for r in d:
            if r[0] == "C190":
                for k, n in (("bc", 6), ("icms", 7), ("st", 9)):
                    t[k] += num(g(r, n))
        t["icms"] += credito_simples.soma(d)
        return t

    def _efeito(self, motivo: str, debito: float = 0.0, credito: float = 0.0):
        e = self.efeitos.setdefault(motivo, dict(n=0, debito=0.0, credito=0.0))
        e["n"] += 1
        e["debito"] += debito
        e["credito"] += credito

    def _em_dobro(self, c, d, nd) -> None:
        """Entrada com a mesma chave de uma nota do SPED assinado de mês anterior: foi lançada em dobro e sai deste mês. Só o
        SPED assinado (o que foi entregue) decide; a tela permite desfazer."""
        c100, mes = d[0], _mes(self.em_outro[g(d[0], 9)])
        self._efeito("Entradas em dobro, já lançadas em mês anterior", 0.0, -self._totais(d)["icms"])
        self._registrar(dict(chave=g(c100, 9), numero=nd, modelo=g(c100, 5), oper="0"), "dobro", g(c100, 12), mes)
        c.mudou("NOTA_EM_DOBRO", c100, "nota", f"valor {g(c100, 12)}, ICMS {g(c100, 22)}",
                f"tirada: a mesma chave já está no SPED assinado de {mes}", nd)

    def _registrar(self, x, tipo, antes, depois):
        if not any(a["chave"] == x["chave"] for a in self.acertadas):
            self.acertadas.append(dict(ref=PREFIXO + x["chave"], chave=x["chave"], numero=cz._num(x["numero"]), tipo=tipo,
                                       modelo=x["modelo"], oper=x["oper"], antes=antes, depois=depois))

    def acertar(self, c, d, nd):
        """Iguala a nota à da SEFAZ e corrige CFOP e CST dos itens pela regra. Devolve a nota (None = sai do arquivo)."""
        d = self._igualar(c, d, nd)
        x = self.notas.get(g(d[0], 9)) if d else None
        if x and not x["cancelada"] and g(d[0], 6) not in CANC and (self.esc.get(x["chave"]) or {}).get("acao") != "manter":
            self.avaliacao.corrigir(c, d, x, nd)
        return d

    def _igualar(self, c, d, nd):
        """Nota do arquivo que a SEFAZ também tem. Devolve a nota (None = sai do arquivo)."""
        c100 = d[0]
        x = self.notas.get(g(c100, 9))
        if g(c100, 2) == "0" and g(c100, 3) == "1" and g(c100, 9) in self.assinadas and g(c100, 6) not in CANC \
                and (self.esc.get(g(c100, 9)) or {}).get("acao") != "manter":
            return self._em_dobro(c, d, nd)
        if x is None or g(c100, 6) in CANC:
            return d
        acao = (self.esc.get(x["chave"]) or {}).get("acao")
        if acao == "lancar" and g(c100, 2) == "0" and x["chave"] in self.mem["lancadas"]:
            self._acertar_entrada(c, c100, x, nd)
        if x["cancelada"]:
            if g(c100, 3) == "0" and acao != "manter":
                self._registrar(x, "cancelada", g(c100, 12), "cancelada")
                v = self._totais(d)["icms"]
                self._efeito("Notas canceladas na SEFAZ", *((-v, 0.0) if g(c100, 2) == "1" else (0.0, -v)))
                c.mudou("SEFAZ_CANCELADA", c100, "COD_SIT", g(c100, 6), "02 (cancelada na SEFAZ)", nd)
                return [["C100", *c100[1:3], "", g(c100, 5), "02", g(c100, 7), nd, g(c100, 9)] + [""] * 20]
            if g(c100, 3) == "1" and acao != "manter":          # o fornecedor cancelou: a nota não dá crédito
                self._registrar(x, "tirada", g(c100, 12), "")
                self._efeito("Notas canceladas na SEFAZ", 0.0, -self._totais(d)["icms"])
                c.mudou("SEFAZ_CANCELADA", c100, "nota", "escriturada", "tirada: o fornecedor cancelou a nota na SEFAZ", nd)
                return None
            return d
        if x["espelho"] and g(c100, 2) == "0":
            acao = self._acao_espelho(x)
        if g(c100, 3) == "1" and acao == "tirar":
            self._efeito("Compras recusadas, tiradas do SPED", 0.0, -self._totais(d)["icms"])
            c.mudou("SEFAZ_DEVOLUCAO", c100, "nota", "escriturada", "tirada: a mercadoria não entrou", nd)
            return None
        if x["espelho"] and g(c100, 2) == "0" and acao == "virar_saida":
            from .correcao_validacao import _s
            _s(c100, 2, "1")
            v = self._totais(d)["icms"]
            self._efeito("Nota do fornecedor que passou de entrada para saída", v, -v)
            for r in d[1:]:
                n = {"C170": 11, "C190": 3}.get(r[0])
                if n and g(r, n)[:1] in ("1", "2", "3"):
                    _s(r, n, cz.cfop_espelho(g(r, n)))
            c.mudou("SEFAZ_DEVOLUCAO", c100, "IND_OPER", "0 (entrada)", "1 (saída): nota de entrada do fornecedor, o ICMS "
                    "passa a débito", nd)
            return d
        if g(c100, 3) == "0":
            return self._acertar_propria(c, d, x, nd) if acao != "manter" else d
        if g(c100, 2) == "0" and not x["espelho"]:
            if acao == "credito_nota":
                self._acertar_credito(c, d, x, nd)
            elif acao != "manter" and self._par_itens(d, x) is not None and not any(
                    k == "ITENS" or k.startswith("RED|") for k, _ in c._escolhas_da_nota()):
                self._acertar_credito(c, d, x, nd, sozinho=True)
                d = self._acertar_total(c, d, x, nd)
        return d

    def _acertar_entrada(self, c, c100, x, nd) -> None:
        """Data de entrada mudada na tela, numa nota que o programa já tinha lançado nesta cópia."""
        from .correcao_validacao import _s
        dt = self.esc[x["chave"]].get("data") or ""
        novo = dt[8:10] + dt[5:7] + dt[:4]
        if dt and novo != g(c100, 11) and max(x["data"], f"{self.per}-01") <= dt <= self.fim:
            c.mudou("SEFAZ_LANCADA", c100, "DT_E_S", g(c100, 11), f"{novo} (data informada na tela)", nd)
            _s(c100, 11, novo)

    def _acertar_total(self, c, d, x, nd):
        """Valor total da compra igual ao da nota (há sistema que lança o da duplicata ou arredonda). O C190 é refeito pelos
        itens em seguida."""
        from .correcao_validacao import _s
        antes = g(d[0], 12)
        if not self.produtos_sped or x["vl"] <= 0 or abs(num(antes) - x["vl"]) <= TOL_DOC:
            return d
        _s(d[0], 12, fv(x["vl"]))
        c.mudou("SEFAZ_VALOR", d[0], "VL_DOC", antes, fv(x["vl"]) + " (como na nota da SEFAZ)", nd)
        self._registrar(x, "valor", f"valor de {antes}", f"valor de {fv(x['vl'])}")
        return [r for r in d if r[0] not in ("C190", "C191")]

    def _acertar_propria(self, c, d, x, nd):
        t = self._totais(d)
        if not x["n_itens"] or abs(t["vl"] - x["vl"]) <= TOL_DOC and all(abs(t[k] - x[k]) <= TOL for k in ("bc", "icms", "st")):
            return d
        if any(k == "ITENS" for k, _ in c._escolhas_da_nota()) or any(
                r[0] in ("C176", "C177", "C180", "C181") for r in d):
            return d                                       # itens corrigidos à mão ou C170 obrigatório: só mostra a diferença
        itens = self.itens(x["chave"])
        if any(not re.fullmatch(r"\d{3}", i["cst_icms"] or "") for i in itens):
            return d
        from .correcao_validacao import _s, item_do_xml
        c190 = c._c190_dos_itens([item_do_xml(i) for i in itens])
        fora = {"C170", "C171", "C172", "C173", "C174", "C175", "C176", "C177", "C178", "C179", "C180", "C181", "C190", "C191"}
        resto = [r for r in d if r[0] not in fora]
        pos = next((n for n, r in enumerate(resto) if r[0] > "C190"), len(resto))
        d = resto[:pos] + c190 + resto[pos:]
        merc, desc = (sum(i[k] or 0.0 for i in itens) for k in ("vl_item", "vl_desc"))
        for n, v in ((12, x["vl"]), (14, desc), (16, merc)):
            _s(d[0], n, fv(v))
        antes = f"valor {fv(t['vl'])}, base {fv(t['bc'])}, ICMS {fv(t['icms'])}"
        depois = f"valor {fv(x['vl'])}, base {fv(x['bc'])}, ICMS {fv(x['icms'])}"
        self._registrar(x, "icms", antes, depois)
        v = round(x["icms"] - t["icms"], 2)
        self._efeito("Notas próprias igualadas à nota autorizada", *((v, 0.0) if g(d[0], 2) == "1" else (0.0, v)))
        c.mudou("SEFAZ_NOTA_PROPRIA", d[0], "valor/base/ICMS", antes, depois + " (como na nota autorizada)", nd)
        return d

    def _par_itens(self, d, x) -> dict | None:
        """Item da nota de cada C170 (pela posição do registro na lista): pelo número com o mesmo valor (só da mercadoria
        ou já com IPI, ST e outras despesas, como muitos sistemas escrituram) ou, se a numeração mudou, pelo valor, desde
        que itens de mesmo valor tenham o mesmo ICMS. None = os itens não são os da nota."""
        itens = self.itens(x["chave"])
        c170 = [r for r in d if r[0] == "C170"]
        if not itens or len(c170) != len(itens):
            return None
        por_num = {cz._nitem(i["num_item"]): i for i in itens}
        if len(por_num) == len(itens) and all(cz._nitem(g(r, 2)) in por_num and self._mesmo_valor(
                num(g(r, 7)), por_num[cz._nitem(g(r, 2))]) for r in c170):
            return {id(r): por_num[cz._nitem(g(r, 2))] for r in c170}
        por_valor = defaultdict(list)
        for i in itens:
            por_valor[round(i["vl_item"] or 0.0, 2)].append(i)
        if any(len({(i["cst_icms"], round(self._destacado(i), 2)) for i in q}) > 1 for q in por_valor.values()):
            return None
        par = {}
        for r in c170:
            q = por_valor.get(round(num(g(r, 7)), 2))
            if not q:
                return None
            par[id(r)] = q.pop()
        return par

    @staticmethod
    def _mesmo_valor(v: float, i) -> bool:
        merc, ipi, st = (i[k] or 0.0 for k in ("vl_item", "vl_ipi", "vl_icms_st"))
        outras = (i["vl_outro"] or 0.0) + (i["vl_frete"] or 0.0)
        return any(abs(v - merc - x - y) <= TOL_DOC for x in (0.0, ipi, st, ipi + st) for y in (0.0, outras))

    def _acertar_ipi(self, c, d, x, xi, nd):
        """Compra com o IPI fora do valor: entra no item e no total, se é exatamente isso que falta para fechar com a nota
        (quem não se credita do IPI escritura o valor com ele)."""
        from .correcao_validacao import _s
        falta = round(x["vl"] - num(g(d[0], 12)), 2)
        sem = [(r, xi[id(r)]["vl_ipi"]) for r in d if id(r) in xi and (xi[id(r)]["vl_ipi"] or 0.0) > 0
               and num(g(r, 24)) <= 0 and abs(num(g(r, 7)) - (xi[id(r)]["vl_item"] or 0.0)) <= TOL]
        if falta <= TOL_DOC or not sem or abs(sum(v for _, v in sem) - falta) > TOL_DOC:
            return
        for r, v in sem:
            antes = g(r, 7)
            _s(r, 7, fv(num(antes) + v))
            c.mudou("SEFAZ_IPI", r, f"item {g(r, 2)} ({g(r, 3)})", f"valor {antes}", f"valor {g(r, 7)} (com o IPI de {fv(v)} da nota)", nd)
        antes = g(d[0], 12)
        _s(d[0], 12, fv(x["vl"]))
        c.mudou("SEFAZ_IPI", d[0], "VL_DOC", antes, fv(x["vl"]) + " (como na nota da SEFAZ)", nd)
        self._registrar(x, "valor", f"valor de {antes}, sem o IPI", f"valor de {fv(x['vl'])}")

    @staticmethod
    def _incompleto(i) -> bool:
        """A planilha pode não estar mostrando o ICMS do item: CST tributado com ICMS zero, CSOSN que permite crédito (101,
        201, 900) sem o valor dele, ou sem CST. Aí o crédito do SPED fica como está, com um aviso."""
        cst = i["cst_icms"] or ""
        if len(cst) == 4:
            return cst[1:] in ("101", "201", "900") and not i["vl_cred_sn"] and not i.get("sn_nao")
        return len(cst) != 3 or (cst[1:] in ("00", "10", "20", "70") and not i["vl_icms"])

    @staticmethod
    def _comodato(r, i) -> bool:
        """Bem emprestado: entrou em x908/x909, ou em x949 por escolha da pessoa e o fornecedor mandou em x908."""
        return g(r, 11)[1:] in aj.COMODATO_SUF or g(r, 11)[1:] == "949" and (i["cfop"] or "")[1:] == "908"

    def _porque_sem_credito(self, r, i) -> str:
        """Por que o item fica sem o crédito destacado ('' = leva o crédito)."""
        if self._comodato(r, i):
            return "comodato"
        if g(r, 11)[1:] in aj.SEM_CREDITO_SUF:
            return "uso e consumo ou ativo"
        if cz._tem_st(i["cst_icms"]) or g(r, 11)[1:] in ("401", "403") or g(r, 10)[-2:] == "60":
            return "mercadoria com ST"
        if self.compra_isenta(r):
            return "venda isenta"
        return ""

    def _porque_menor(self, r, i) -> str:
        """Por que o crédito do item é menor que o destacado: sem crédito nenhum ou proporcional ('' = não devia ser)."""
        return self._porque_sem_credito(r, i) or ("venda com base reduzida" if self.compra_reduzida(r, i) < 1 else "")

    def credito_da_revenda(self, c, d, nd):
        """Item que voltou de uso e consumo para revenda: leva o crédito destacado na nota."""
        chave = g(d[0], 9)
        x = self.notas.get(chave)
        if x and (self.esc.get(chave) or {}).get("acao") != "manter":
            self._acertar_credito(c, d, x, nd, sozinho=True, revenda=True)

    def _acertar_credito(self, c, d, x, nd, sozinho=False, revenda=False):
        """Deixa o crédito dos itens como na nota do fornecedor. Confirmado na tela, só baixa o que está a mais; sozinho,
        também sobe o que está a menos (vale o ICMS destacado), menos em uso e consumo, ativo e mercadoria com ST."""
        from .correcao_validacao import _s
        xi = self._par_itens(d, x)
        por_num = xi is None
        if por_num:
            xi = {cz._nitem(i["num_item"]): i for i in self.itens(x["chave"])}
        uso = {cod for cod, e in getattr(c, "uso", {}).get(c.nota_sem_part(), ()) if e.get("acao") == "uso_consumo"}
        t0 = self._soma_c170(d)
        for r in d:
            i = xi.get(cz._nitem(g(r, 2)) if por_num else id(r)) if r[0] == "C170" else None
            if i is None:
                continue
            bc, al, icms = i["vl_bc_icms"] or 0.0, i["aliq_icms"] or 0.0, i["vl_icms"] or 0.0
            comodato = self._comodato(r, i)
            sn = len(i["cst_icms"] or "") == 4
            if sn:
                icms = i["vl_cred_sn"] or 0.0
                bc = num(g(r, 7)) - num(g(r, 8)) if icms else 0.0
                al = round(icms / bc * 100, 2) if bc else 0.0
            if comodato and num(g(r, 15)) > TOL:
                bc = al = icms = 0.0                                        # bem emprestado não dá crédito
            fator = 1.0 if sn or comodato else self.compra_reduzida(r, i, True)   # venda com base reduzida: crédito proporcional
            bc, icms = (round(v * fator, 2) if fator < 1 else v for v in (bc, icms))
            sobe = icms - num(g(r, 15)) > TOL
            if sobe and sozinho and not revenda and g(r, 11)[1:] in ("102", "403") and g(r, 12)[1:] in ("556", "407") and (
                    g(r, 10)[1:] == "90" and num(g(r, 15)) == 0):
                continue      # natureza x556 com CFOP de revenda: decisão tomada na tela, gravada no arquivo; vale em qualquer computador
            if abs(num(g(r, 15)) - icms) <= TOL or sobe and (
                    not sozinho or g(r, 3) in uso or self._porque_sem_credito(r, i) not in (
                        ("", "mercadoria com ST") if getattr(c, "st_acao", "") == "manter" else ("",))):
                continue
            if sozinho and not sobe and not comodato and self._incompleto(i):
                continue
            cst = i["cst_icms"] or ""
            if fator < 1 and re.fullmatch(r"\d{3}", cst):
                cst = cst[0] + "20"
            if comodato:
                _s(r, 10, aj.cst_comodato(g(r, 10)))
            elif sobe and re.fullmatch(r"\d{3}", cst) and g(r, 10)[-2:] != cst[-2:]:
                _s(r, 10, (g(r, 10)[:1] or "0") + cst[-2:])                 # crédito pede o CST tributado da nota
            elif (sozinho or fator < 1) and re.fullmatch(r"\d(00|20|51)", cst) and g(r, 10)[-2:] in ("00", "20", "51"):
                _s(r, 10, cst)                                              # base e alíquota da nota pedem o CST dela
            antes = f"BC {g(r, 13)} {g(r, 14)}% ICMS {g(r, 15)}"
            for n, v in ((13, bc), (14, al), (15, icms)):
                _s(r, n, fv(v))
            c.mudou("SEFAZ_CREDITO", r, f"item {g(r, 2)} ({g(r, 3)})", antes,
                    f"BC {fv(bc)} {fv(al)}% ICMS {fv(icms)} ("
                    f"{'comodato: sem crédito' if comodato else PROPORCIONAL if fator < 1 else 'crédito igual ao destacado na nota'}"
                    f"{'' if sozinho else ', confirmado na tela'})", nd)
        if sozinho and not por_num:
            self._acertar_ipi(c, d, x, xi, nd)
        t1 = self._soma_c170(d)
        if t0 != t1:
            self._efeito(f"Crédito {'maior' if t1 < t0 else 'menor'} que o destacado, igualado à nota", 0.0, round(t1 - t0, 2))
        if sozinho and t0 != t1:
            self._registrar(x, "credito", f"crédito de {fv(t0)}", f"crédito de {fv(t1)}")

    @staticmethod
    def _soma_c170(d) -> float:
        return round(sum(num(g(r, 15)) for r in d if r[0] == "C170"), 2)

    def _motivo_maior(self, d, x) -> str:
        """Por que o crédito maior que o da nota não foi baixado sozinho."""
        if (self.esc.get(x["chave"]) or {}).get("acao") == "manter":
            return "Você escolheu manter o crédito que estava no SPED."
        if any(self._incompleto(i) for i in self.itens(x["chave"])):
            return "A planilha não traz o ICMS de todos os itens (comum no fornecedor do Simples). Importe o XML para confirmar."
        return "Os itens do SPED não são iguais aos da nota (quantidade de itens ou valor)."

    def _motivo_menor(self, d, x) -> str:
        """Por que o crédito da nota ficou menor que o destacado."""
        d = credito_simples.no_item(d)
        xi = self._par_itens(d, x) or {}
        pq = {self._porque_menor(r, xi[id(r)]) for r in d if id(r) in xi
              and self._destacado(xi[id(r)]) - num(g(r, 15)) > TOL} - {""}
        if pq == {"venda com base reduzida"}:
            return f"C{PROPORCIONAL[1:]}."
        if pq:
            return f"Sem crédito em itens de {' e '.join(sorted(pq))}."
        if any(r[0] == "C170" and g(r, 11)[1:] in aj.SEM_CREDITO_SUF for r in d):
            return "Sem crédito em itens de uso e consumo ou ativo."
        if (self.esc.get(x["chave"]) or {}).get("acao") == "manter":
            return "Você escolheu manter o crédito que estava no SPED."
        return ("Os itens do SPED não são iguais aos da nota (número ou valor)" if not xi else
                "Os itens foram corrigidos na tela") + ": o programa não mexeu. Confira e corrija na nota, se for o caso."

    # -------------------------------------------------------------- quadro da tela
    # por que o total do SPED difere do da SEFAZ: (chave, texto, já está explicado)
    PARTES = (("fora", "ficam fora: venda desfeita ou decisão sua", True), ("mes_seguinte", "prováveis notas do mês seguinte", True),
              ("outro_mes", "já estão no SPED de outro mês", True), ("de_outro_mes", "emitidas em outro mês e lançadas neste", True),
              ("sem_credito", "sem crédito, com o motivo na lista (uso e consumo, ativo, comodato, ST)", True),
              ("valor_so", "valor um pouco diferente do da nota, sem mudar o ICMS", True),
              ("faltando", "na SEFAZ e fora do SPED, para decidir", False), ("sentido", "entrada em um lado e saída no outro", False),
              ("valor", "lançadas com valor ou ICMS diferente da nota", False), ("cancelada", "canceladas em só um dos lados", False),
              ("sem_sefaz", "no SPED e fora das planilhas", False), ("outras", "outras", False))

    def _conta(self, k, partes: dict, dif: dict) -> tuple[list[dict], bool]:
        """A diferença de uma linha do quadro aberta por motivo, e se todos os motivos já estão explicados."""
        p = {n: v for (kk, n), v in partes.items() if kk == k}
        resto = {n: round(dif[n] - sum(v[n] for v in p.values()), 2) for n in ("n", "vl", "icms")}
        if resto["n"] or any(abs(resto[n]) > TOL_DOC for n in ("vl", "icms")):
            p["outras"] = resto
        conta = [dict(motivo=n, texto=t, ok=ok, notas=p[n].get("q", abs(p[n]["n"])), vl=round(p[n]["vl"], 2), icms=round(p[n]["icms"], 2))
                 for n, t, ok in self.PARTES if n in p and (p[n]["n"] or abs(p[n]["vl"]) > TOL_DOC or abs(p[n]["icms"]) > TOL_DOC)]
        return conta, bool(conta) and all(x["ok"] for x in conta)

    def quadro(self, L) -> dict:
        """Totais do arquivo corrigido x SEFAZ e as notas que ainda pedem atenção."""
        if not self.tem_mes:
            return dict(sem_notas=True, periodo=_mes(self.per))
        zero = lambda: dict(n=0, vl=0.0, bc=0.0, icms=0.0, st=0.0)  # noqa: E731
        sped, sefaz = defaultdict(zero), defaultdict(zero)

        partes = defaultdict(lambda: dict(zero(), q=0))
        no_sped = set()

        def parte(k, motivo, v, sinal=1, conta=1):
            p = partes[k, motivo]
            p["q"] += 1
            p["n"] += sinal * conta
            for n in ("vl", "icms"):
                p[n] += sinal * v[n]

        def soma(t, v):
            t["n"] += 1
            for k in ("vl", "bc", "icms", "st"):
                t[k] += v[k]
        for x in self.notas.values():
            if x["periodo"] == self.per and not x["cancelada"]:
                soma(sefaz[x["oper"], x["modelo"]], x)
        doc = {g(r, 2): (g(r, 5) or g(r, 6), g(r, 3)) for r in L if r[0] == "0150"}
        cobertos = {(x["modelo"], x["ind_emit"]) for x in self.notas.values() if x["periodo"] == self.per}
        credito, menor, proprias, canceladas, sem, outros, lancadas, invertidas = [], [], [], [], [], zero(), [], []
        do_programa = self.lancadas | set(self.mem["lancadas"])
        for i, filhos in documentos(L):
            c, ch, mod = L[i], g(L[i], 9), g(L[i], 5)
            x = self.notas.get(ch)
            linha = dict(ref=PREFIXO + ch, chave=ch, numero=g(c, 8), modelo=mod, oper=g(c, 2), emit=g(c, 3),
                         nome=doc.get(g(c, 4), ("", ""))[1], acao=(self.esc.get(ch) or {}).get("acao", ""))
            if g(c, 6) in CANC:
                if x and not x["cancelada"] and g(c, 6) in ("02", "03"):
                    canceladas.append(dict(linha, vl=round(x["vl"], 2), icms=round(x["icms"], 2), motivo="Está como cancelada no "
                                           "SPED, mas autorizada na SEFAZ. Confira e lance no sistema com os valores."))
                continue
            if mod not in ("55", "65"):
                continue
            t = self._totais([c, *(L[j] for j in filhos)])
            k = (g(c, 2), mod)
            soma(sped[k], t)
            no_sped.add(ch)
            dt = data(g(c, 10))
            if x and x["periodo"] == self.per and not x["cancelada"]:
                if x["oper"] == k[0]:
                    d_ = dict(vl=t["vl"] - x["vl"], icms=t["icms"] - x["icms"])
                    if abs(d_["vl"]) > TOL_DOC or abs(d_["icms"]) > TOL:
                        menos = k[0] == "0" and g(c, 3) == "1" and abs(d_["vl"]) <= TOL_DOC and d_["icms"] < 0
                        parte(k, "sem_credito" if menos else "valor" if abs(d_["icms"]) > TOL else "valor_so", d_, conta=0)
                else:
                    parte(k, "sentido", t)
                    parte((x["oper"], mod), "sentido", x, -1)
            else:
                parte(k, "cancelada" if x and x["cancelada"] else "de_outro_mes" if x or dt and dt.strftime("%Y-%m") != self.per
                      else "sem_sefaz", t)
            linha.update(vl=round(t["vl"], 2), icms=round(t["icms"], 2))
            if ch in do_programa:
                es = data(g(c, 11))
                linha["entrada"] = es.isoformat() if es and g(c, 2) == "0" else ""
                if x and x["periodo"] < self.per and g(c, 2) == "0" and g(c, 3) == "1":
                    linha.update(anterior=True, motivo=f"Emitida em {_mes(x['periodo'])} e fora do SPED de lá. Entrou neste mês com a "
                                 f"data de {_br(linha['entrada'])}: a SEFAZ não informa o dia em que a mercadoria chegou, mude se souber.")
                lancadas.append(dict(linha, espelho=True, motivo=self.decidir_espelho(x)[1]) if x and x["espelho"] else linha)
            if x is None:
                if dt and dt.strftime("%Y-%m") != self.per:
                    soma(outros, t)
                elif (mod, g(c, 3)) in cobertos:
                    sem.append(dict(linha, motivo="Não está nas planilhas ou XMLs importados. Confira a chave e se a planilha do mês "
                                    "está completa." if ch else "Está sem chave no SPED e não foi achada nas planilhas."))
                continue
            if x["periodo"] != self.per:
                soma(outros, t)
            if x["cancelada"]:
                canceladas.append(dict(linha, tirar=g(c, 3) == "1", motivo="Cancelada na SEFAZ e lançada como regular no SPED."))
                continue
            if x["espelho"] and (g(c, 2) == "0" or linha["acao"] == "virar_saida"
                                 or ch not in do_programa and self.decidir_espelho(x)[0] == "saida"):
                compra = self.compra_original(x, L)
                invertidas.append(dict(linha, data=x["data"], compra=compra, motivo=self.decidir_espelho(x)[1],
                                       sozinha=g(c, 2) == "1" and not linha["acao"],
                                       itens=self.produtos(ch)))
                continue
            dif = dict(vl=round(t["vl"] - x["vl"], 2), icms=round(t["icms"] - x["icms"], 2))
            linha.update(dif_vl=dif["vl"], dif_icms=dif["icms"], icms_sefaz=round(x["icms"], 2))
            if g(c, 2) == "1" or g(c, 3) == "0":
                if abs(dif["vl"]) > TOL_DOC or abs(dif["icms"]) > TOL:
                    proprias.append(linha)
            elif dif["icms"] > TOL and (sn := self.simples.obs.get(ch) if self.simples else None):
                if sn["conferir"]:                      # o confirmado aparece só na lista da DCIP
                    credito.append(dict(linha, simples=True, motivo=sn["motivo"]))
            elif dif["icms"] > TOL:
                credito.append(dict(linha, motivo=self._motivo_maior([c, *(L[j] for j in filhos)], x)))
            elif dif["icms"] < -TOL:
                menor.append(dict(linha, motivo=self._motivo_menor([c, *(L[j] for j in filhos)], x)))
        falt = [dict(f, itens=self.produtos(f["chave"]), **(self.erros.get(f["chave"]) and dict(erro=self.erros[f["chave"]]) or {})) for f in self.faltantes(L)]
        grupo = {f["chave"]: f["grupo"] for f in falt}
        for ch, x in self.notas.items():
            if x["periodo"] == self.per and not x["cancelada"] and ch not in no_sped:
                gr = grupo.get(ch, "outras")
                parte((x["oper"], x["modelo"]), gr if gr in ("fora", "mes_seguinte", "outro_mes", "faltando") else "outras", x, -1)
        totais = []
        for k in sorted(set(sped) | set(sefaz), key=lambda z: (z[0] != "1", z[1])):
            a, b = sefaz[k], sped[k]
            dif = {n: round(b[n] - a[n], 2) for n in a}
            conta, explicada = self._conta(k, partes, dif)
            totais.append(dict(oper=k[0], modelo="NF-e" if k[1] == "55" else "NFC-e", sefaz={n: round(v, 2) for n, v in a.items()},
                               sped={n: round(v, 2) for n, v in b.items()}, dif=dif, tem_sefaz=a["n"] > 0,
                               conta=conta, explicada=explicada,
                               bate=not dif["n"] and all(abs(dif[n]) <= TOL_DOC for n in ("vl", "bc", "icms", "st"))))
        grupos = {k: [f for f in falt if f["grupo"] == k] for k in ("faltando", "mes_seguinte", "mes_anterior", "outro_mes", "fora")}
        soma_g = lambda q: dict(n=len(q), vl=round(sum(z["vl"] for z in q), 2), icms=round(sum(z["icms"] for z in q), 2))  # noqa: E731
        pend = sum(not (x["acao"] and (x["grupo"] != "faltando" or not self.erros.get(x["chave"]))) for x in falt
                   if x["grupo"] in ("faltando", "mes_anterior")) + sum(
            not x["acao"] and not x.get("sozinha") for q in (invertidas, canceladas, proprias) for x in q)
        sozinhas = len({x["chave"] for q in (self.acertadas, [f for f in falt if f.get("sozinha") and f["grupo"] == "fora"],
                                             [f for f in invertidas if f["sozinha"]], [f for f in lancadas if not f["acao"]])
                        for x in q})
        listas = dict(credito=sorted(credito, key=lambda z: -z["dif_icms"]), proprias=proprias, canceladas=canceladas,
                      sem_sefaz=sem, invertidas=invertidas, menor=menor, lancadas=lancadas, acertadas=self.acertadas, **grupos)
        ant = _soma_mes(self.per, -1)
        velhas = [f for f in lancadas if f.get("anterior")]
        anterior = dict(mes=_mes(ant), assinado=self.ant_assinado, **soma_g(velhas), compras=sum(
            x["periodo"] == ant and x["oper"] == "0" and x["ind_emit"] == "1" and not x["cancelada"] for x in self.notas.values()))
        return dict(pendentes=pend, resolvidas=sozinhas, anterior=anterior, efeitos=[dict(motivo=m, n=e["n"], debito=round(e["debito"], 2), credito=round(e["credito"], 2))
                                            for m, e in self.efeitos.items()], periodo=_mes(self.per), mes_ini=f"{self.per}-01", mes_fim=self.fim, proximo=_mes(_soma_mes(self.per, 1)),
                    totais=totais, credito_menor=dict(n=len(menor), icms=round(-sum(z["dif_icms"] for z in menor), 2)),
                    emitidas_antes=dict(n=outros["n"], vl=round(outros["vl"], 2), icms=round(outros["icms"], 2)),
                    somas={k: soma_g(q) for k, q in grupos.items()}, contagem={k: len(q) for k, q in listas.items()},
                    credito_dif=round(sum(z["dif_icms"] for z in credito), 2),
                    **{k: q[:LIMITE] for k, q in listas.items()})


    # -------------------------------------------------------------- ICMS do mês: esperado, débitos, créditos e guia
    MOTIVOS_CREDITO = (("st", "compras com ST, sem crédito"),
                       ("isento", "farinha, feijão e arroz isentos na venda, sem crédito"),
                       ("proporcional", "crédito proporcional da compra vendida com base reduzida (cesta básica, 7%)"),
                       ("uso", "uso e consumo, ativo ou comodato, sem crédito"),
                       ("mes_seguinte", "prováveis notas do mês seguinte"), ("outro_mes", "já estão no SPED de outro mês"),
                       ("de_outro_mes", "emitidas em outro mês e lançadas neste"),
                       ("faltando", "na SEFAZ e fora do SPED, para decidir"), ("fora", "ficam fora: venda desfeita ou decisão sua"),
                       ("simples", "crédito do Simples que a planilha não mostra (ver a lista da DCIP)"),
                       ("diferenca", "crédito do SPED diferente do destacado"), ("outras", "outras diferenças"))

    def _planilhas(self, notas: list[dict], sped: dict | None = None) -> list[dict]:
        """ICMS das notas por arquivo importado (com XML avulso seriam linhas demais: aí vai só o total). Com `sped`
        (chave -> ICMS no arquivo), também quantas dessas notas estão no SPED e com quanto."""
        q = defaultdict(list)
        for x in notas:
            q[x["arquivo_id"]].append(x)
        if len(q) > 12:
            return []
        nome = {r["id"]: r["nome"] for r in self.con.execute(
            f"SELECT id, nome FROM arquivos_sped WHERE id IN ({','.join('?' * len(q))})", tuple(q))}
        return sorted((dict(nome=nome.get(k) or "", de=min(x["data"] for x in v), ate=max(x["data"] for x in v), n=len(v),
                            icms=round(sum(x["icms"] for x in v), 2), **(self._no_sped(v, sped) if sped is not None else {}))
                       for k, v in q.items()), key=lambda z: (z["de"], z["ate"]))

    @staticmethod
    def _no_sped(notas: list[dict], sped: dict) -> dict:
        v = [sped[x["chave"]] for x in notas if x["chave"] in sped]
        return dict(sped_n=len(v), sped_icms=round(sum(v), 2))

    def _falta_por_motivo(self, d, x) -> dict:
        """Crédito destacado que não foi para o SPED numa compra lançada, por motivo."""
        falta = round(x["icms"] - self._totais(d)["icms"], 2)
        if abs(falta) <= TOL:
            return {}
        d = credito_simples.no_item(d)
        cod = {"uso e consumo ou ativo": "uso", "comodato": "uso", "mercadoria com ST": "st", "venda isenta": "isento",
               "venda com base reduzida": "proporcional", "": "diferenca"}
        c170 = [r for r in d if r[0] == "C170"]
        xi, out = self._par_itens(d, x), defaultdict(float)
        for r in c170 if xi else ():
            v = self._destacado(xi[id(r)]) - num(g(r, 15))
            if abs(v) > TOL:
                out[cod[self._porque_menor(r, xi[id(r)])]] += v
        resto = round(falta - sum(out.values()), 2)
        if abs(resto) > TOL:
            motivos = {cod[self._porque_sem_credito(r, dict(cst_icms=""))] for r in c170}
            out[motivos.pop() if len(motivos) == 1 and falta > 0 else "diferenca"] += resto
        return {k: round(v, 2) for k, v in out.items() if abs(v) > TOL}

    def icms_do_mes(self, L, q: dict, icms: dict | None) -> dict | None:
        """Regra da Lariane (22/12/2026): o esperado pela SEFAZ é o ICMS total das saídas da empresa (NF-e e NFC-e), sem
        descontar crédito, e as saídas têm de bater sem tolerância. Nas entradas, a diferença entre emissão e entrada é normal. Depois ela avalia os créditos das entradas e chega
        à guia."""
        if not icms or q.get("sem_notas"):
            return None
        proprias = [x for x in self.notas.values() if x["periodo"] == self.per and not x["cancelada"]
                    and x["ind_emit"] == "0" and x["oper"] == "1"]
        falta = [t["modelo"] for t in q["totais"] if t["oper"] == "1" and t["sped"]["n"] and not t["tem_sefaz"]]
        if falta or not proprias:
            return dict(incompleto=falta or ["NF-e e NFC-e de saída"])
        tipos = []
        for mod, rot in (("65", "NFC-e"), ("55", "NF-e")):
            v = [x for x in proprias if x["modelo"] == mod]
            if v:
                tipos.append(dict(modelo=rot, n=len(v), icms=round(sum(x["icms"] for x in v), 2), planilhas=self._planilhas(v)))
        esp = round(sum(t["icms"] for t in tipos), 2)

        deb = devol = aceito = 0.0
        devolucoes, lancadas, grupos, n_sped = [], {}, defaultdict(list), 0
        from .correcao_validacao import ref_nota
        doc = {g(r, 2): (g(r, 3), g(r, 5) or g(r, 6)) for r in L if r[0] == "0150"}
        for i, filhos in documentos(L):
            c = L[i]
            if g(c, 6) in CANC or g(c, 5) not in ("55", "65"):
                continue
            d = [c, *(L[j] for j in filhos)]
            v, ch, x = self._totais(d)["icms"], g(c, 9), self.notas.get(g(c, 9))
            nome, cnpj = doc.get(g(c, 4), ("", ""))
            nota = dict(numero=cz._num(g(c, 8)), nome=nome, doc=cnpj, data=(x or {}).get("data") or "", icms=round(v, 2),
                        ref=PREFIXO + ch, ref_nota=ref_nota(c))
            if g(c, 2) == "1":
                if g(c, 3) == "0":
                    deb += v
                else:
                    devol += v
                    devolucoes.append(nota)
                continue
            aceito += v
            lancadas[ch] = v
            n_sped += 1
            if x and x["periodo"] == self.per and not x["cancelada"] and x["oper"] == "0":
                for m, f in self._falta_por_motivo(d, x).items():
                    if m == "diferenca" and f < 0 and self.simples and ch in self.simples.obs:
                        m = "simples"
                    grupos[m].append(dict(nota, icms=-f))
            elif abs(v) > TOL:
                dt = data(g(c, 10))
                grupos["de_outro_mes" if x and x["periodo"] != self.per or dt and dt.strftime("%Y-%m") != self.per else "outras"
                       ].append(dict(nota, data=nota["data"] or (dt.isoformat() if dt else "")))
        deb, devol, aceito = (round(v, 2) for v in (deb, devol, aceito))
        entradas = {ch: x for ch, x in self.notas.items() if x["periodo"] == self.per and not x["cancelada"] and x["oper"] == "0"}
        situ = {f["chave"]: (k, f["nome"]) for k in ("faltando", "mes_seguinte", "outro_mes", "fora") for f in q[k]}
        for ch, x in entradas.items():
            if ch not in lancadas and abs(x["icms"]) > TOL:
                k, nome = situ.get(ch, ("outras", self._nome(x["cnpj_part"] or "")))
                grupos[k].append(dict(numero=cz._num(x["numero"]), nome=nome, doc=x["cnpj_part"] or "", data=x["data"],
                                      icms=round(-x["icms"], 2), ref=PREFIXO + ch, ref_nota=""))
        ordem = lambda z: (z["data"] or "", z["numero"].zfill(9))  # noqa: E731 (data e, no mesmo dia, número)
        devolucoes.sort(key=ordem)
        destacado = round(sum(x["icms"] for x in entradas.values()), 2)
        da_sefaz = list(entradas.values())
        nas = self._no_sped(da_sefaz, lancadas)
        conf = dict(n=len(da_sefaz), proprias=sum(x["ind_emit"] == "0" for x in da_sefaz), sped_n=n_sped,
                    planilhas=self._planilhas(da_sefaz, lancadas),
                    outras=dict(n=n_sped - nas["sped_n"], icms=round(aceito - nas["sped_icms"], 2) + 0.0))
        creditos = dict(destacado=destacado, aceito=aceito, conferencia=conf, grupos=[
            dict(motivo=m, texto=t, n=len(grupos[m]), icms=round(sum(z["icms"] for z in grupos[m]), 2),
                 notas=sorted(grupos[m], key=ordem)) for m, t in self.MOTIVOS_CREDITO if grupos.get(m)], simples=q.get("simples"))
        dif = round(deb - esp, 2) + 0.0
        return dict(tipos=tipos, esperado=esp, debitos=deb, dif=dif, situacao="bate" if not dif else
                    "abaixo" if dif < 0 else "acima", devolucoes=dict(icms=devol, n=len(devolucoes), notas=devolucoes),
                    outros_debitos=round(icms["debitos"] - deb - devol, 2) + 0.0, creditos=creditos if entradas else None,
                    outros_creditos=round(icms["creditos"] - aceito, 2) + 0.0, guia=icms)


def itens_da_sefaz(con, emp: int, chave: str) -> dict:
    """Itens de uma nota da SEFAZ, para a tela mostrar a nota que não está no SPED."""
    from .correcao_validacao import item_do_xml
    itens = [dict(item_do_xml(r), icms=round(Sefaz._destacado(r), 2)) for r in con.execute(
        "SELECT * FROM itens_nota WHERE empresa_id=? AND origem='XML' AND chave=? ORDER BY CAST(num_item AS INTEGER)",
        (emp, chave))]
    return dict(itens=itens, motivo="" if itens else "A nota não tem itens na planilha nem no XML importado.")


def abrir(L, con, emp: int | None, escolhas: dict | None) -> Sefaz | None:
    if con is None or emp is None or not L or L[0][0] != "0000" or not periodo(L):
        return None
    return Sefaz(L, con, emp, escolhas or {})
