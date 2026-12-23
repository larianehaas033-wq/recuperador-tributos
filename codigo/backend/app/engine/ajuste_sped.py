"""Corrigir a EFD ICMS/IPI pelo SEFAZ: gera uma cópia do arquivo do cliente com as notas e os itens iguais aos
documentos autorizados (XML ou planilha de itens do DF-e), antes de importar no sistema contábil e transmitir.

Parte do arquivo importado (cópia guardada na pasta de dados) e muda só o que o cruzamento apontou e a usuária deixou
marcado. Tudo o mais fica igual, byte a byte.

O que corrige (leiaute do Guia Prático da EFD ICMS/IPI):
- C170: CFOP de entrada correspondente ao do fornecedor, CST, quantidade, valor, desconto, base/alíquota/ICMS,
  ICMS-ST; item que falta é lançado e item que não existe na nota sai.
- 0200: NCM do produto igual ao do XML.
- C100: data, série/número, participante, valor; totais refeitos pelos itens; frete, seguro, outras despesas e IPI
  nos campos próprios quando estavam somados no valor do item.
- C190: refeito pela soma dos itens (grupos que não mudaram ficam com a linha original); VL_OPR fecha com o VL_DOC.
- Nota que falta no SPED: lançada com C100, C170 e C190 (precisa do participante no 0150).
- Nota cancelada no SEFAZ: emissão própria vira COD_SIT 02 sem valores; de terceiro sai do arquivo.
- E110 (e E116) pela diferença do ICMS dos C190 alterados; contadores 0990, C990, E990, 9900, 9990 e 9999.
Não corrige: nota que está só no SPED (pode ser falta do XML) e o que depende de informação que o XML não tem.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from ..parsers.sped_common import detect_encoding, num, only_chave, only_cnpj, only_digits
from . import cruzamento as cz

C100_FILHOS = {"C101", "C105", "C110", "C111", "C112", "C113", "C114", "C115", "C116", "C120", "C130", "C140", "C141",
               "C160", "C165", "C170", "C171", "C172", "C173", "C174", "C175", "C176", "C177", "C178", "C179", "C180",
               "C181", "C185", "C186", "C190", "C191", "C195", "C197"}
O200_FILHOS = {"0205", "0206", "0210", "0220", "0221"}

# opções que a usuária marca ou desmarca na tela (chave = código do cruzamento)
OPCOES = [
    ("SO_NO_SEFAZ", "Lançar nota que está no SEFAZ e falta no SPED", True),
    ("SO_NO_SEFAZ_FIM_MES", "Lançar nota emitida nos últimos dias do mês (pode ser entrada do mês seguinte)", False),
    ("NOTA_ENTRADA_DO_EMITENTE", "Lançar como saída a nota que o fornecedor ou cliente emitiu com a empresa como "
                                 "remetente (CFOP espelho, ICMS como débito)", True),
    ("CANCELADA_NO_SEFAZ", "Nota cancelada no SEFAZ (própria: COD_SIT 02; de terceiro: sai do SPED)", True),
    ("CANCELADA_NO_SPED", "Nota autorizada lançada como cancelada: lançar com itens e valores", True),
    ("CREDITO_MAIOR", "Crédito de ICMS igual ao destacado (base, alíquota e valor do XML)", True),
    ("CREDITO_MENOR", "Crédito de ICMS igual ao destacado na nota (fora uso e consumo, ativo e ST)", True),
    ("DEBITO_MENOR", "Débito de ICMS igual ao destacado na venda", True),
    ("DEBITO_MAIOR", "Débito de ICMS maior que o destacado: lançar o destacado", True),
    ("ICMS_ST_DIVERGENTE", "ICMS-ST da venda igual ao do XML", True),
    ("ICMS_ST_ENTRADA", "ICMS-ST retido pelo fornecedor nos itens da compra (C170), igual ao XML", True),
    ("CFOP_ST", "CFOP de entrada com ST (ex.: 5.405 = 1.403)", True),
    ("CFOP_SEM_ST", "CFOP de entrada sem ST (ex.: 5.102 = 1.102)", True),
    ("CFOP_DEVOLUCAO", "CFOP de devolução x compra", True),
    ("CFOP_ORIGEM", "CFOP estadual x interestadual", True),
    ("CFOP_DIVERGENTE", "Demais CFOP (correspondente ao do documento)", True),
    ("CST_ICMS_DIVERGENTE", "CST do ICMS conforme o documento", True),
    ("NCM_DIVERGENTE", "NCM do produto (0200) igual ao do XML", True),
    ("QTD_DIVERGENTE", "Quantidade igual à do XML", True),
    ("VALOR_ITEM_MENOR", "Valor do item igual ao do XML", True),
    ("VALOR_ITEM_COM_DESPESAS", "Valor do item = valor do produto; IPI, frete e despesas nos campos do C100", True),
    ("DESCONTO_DIVERGENTE", "Desconto igual ao do XML", True),
    ("ITEM_SO_NO_SEFAZ", "Lançar item que falta na nota", True),
    ("ITEM_SO_NO_SPED", "Tirar item que não existe na nota", True),
    ("DATA_DIVERGENTE", "Data de emissão igual à do XML", True),
    ("NUMERO_DIVERGENTE", "Série e número iguais aos do XML", True),
    ("PARTICIPANTE_DIVERGENTE", "Participante igual ao do XML (se estiver no 0150)", True),
    ("VALOR_NOTA_DIVERGENTE", "Valor total da nota igual ao do XML", True),
    ("C190_DIVERGENTE", "Refazer o C190 pela soma dos itens", True),
]
NAO_CORRIGE = {"SO_NO_SPED": "Nota só no SPED: confira se falta o XML ou se a chave está errada (não é apagada)."}
CODIGOS_ICMS = {"CREDITO_MAIOR", "CREDITO_MENOR", "DEBITO_MENOR", "DEBITO_MAIOR"}
CODIGOS_CABECALHO = {"DATA_DIVERGENTE", "NUMERO_DIVERGENTE", "PARTICIPANTE_DIVERGENTE", "VALOR_NOTA_DIVERGENTE"}
CFOP_CODIGOS = {"CFOP_ST", "CFOP_SEM_ST", "CFOP_DEVOLUCAO", "CFOP_ORIGEM", "CFOP_DIVERGENTE"}
# uso e consumo e ativo: sem crédito no C170. Bonificação e outras entradas (x910, x949) levam o ICMS destacado na nota
COMODATO_SUF = {"908", "909"}  # bem emprestado: não é compra, a propriedade não passa e não há crédito
SEM_CREDITO_SUF = {"556", "407", "551", "406"} | COMODATO_SUF


DESCR_CFOP = {  # Tabela de CFOP (Convênio s/n.º 1970), entradas mais comuns
    "101": "Compra para industrializacao", "102": "Compra para comercializacao",
    "401": "Compra para industrializacao em operacao com mercadoria sujeita a ST",
    "403": "Compra para comercializacao em operacao com mercadoria sujeita a ST",
    "406": "Compra de bem para o ativo imobilizado cuja mercadoria esta sujeita a ST",
    "407": "Compra de mercadoria para uso ou consumo cuja mercadoria esta sujeita a ST",
    "551": "Compra de bem para o ativo imobilizado", "556": "Compra de material para uso ou consumo",
    "201": "Devolucao de venda de producao do estabelecimento", "202": "Devolucao de venda de mercadoria adquirida",
    "410": "Devolucao de venda de producao do estabelecimento em operacao com ST",
    "411": "Devolucao de venda de mercadoria adquirida em operacao com ST",
    "908": "Entrada de bem por conta de contrato de comodato",
    "909": "Retorno de bem remetido por conta de contrato de comodato",
    "910": "Entrada de bonificacao, doacao ou brinde", "949": "Outra entrada de mercadoria nao especificada",
    "652": "Compra de combustivel ou lubrificante para comercializacao",
    "653": "Compra de combustivel ou lubrificante por consumidor ou usuario final",
}


def cst_comodato(cst: str) -> str:
    """CST do comodato na entrada: o da nota, se já é sem imposto; o tributado vira 90, porque não há crédito."""
    return cst if cst[-2:] in ("40", "41", "50", "60", "61", "90") else (cst[:1] or "0") + "90"


def opcoes_padrao() -> list[str]:
    return [c for c, _, p in OPCOES if p]


# ------------------------------------------------------------------------------------------ formatos do SPED
def fv(v: float, dec: int = 2) -> str:
    v = round(float(v or 0), dec)
    return "0" if v == 0 else f"{v:.{dec}f}".replace(".", ",")


def fq(v: float) -> str:
    s = f"{float(v or 0):.5f}".rstrip("0")
    if s.endswith("."):
        s += "00"
    elif len(s.split(".")[1]) < 2:
        s += "0"
    return s.replace(".", ",")


def fd(iso: str | None) -> str:
    return f"{iso[8:10]}{iso[5:7]}{iso[:4]}" if iso and len(iso) >= 10 else ""


class Reg:
    __slots__ = ("f", "raw", "mod")

    def __init__(self, raw: str | None = None, f: list[str] | None = None):
        self.raw = raw
        self.f = f if f is not None else raw.split("|")
        self.mod = raw is None

    @property
    def reg(self) -> str:
        return self.f[1] if len(self.f) > 1 else ""

    def get(self, i: int) -> str:
        return self.f[i] if i < len(self.f) else ""

    def set(self, i: int, v: str) -> str:
        while len(self.f) <= i + 1:
            self.f.append("")
        antes = self.f[i]
        if antes != v:
            self.f[i] = v
            self.mod = True
        return antes

    def texto(self) -> str:
        return "|".join(self.f) if self.mod else self.raw


def novo(reg: str, valores: list[str], tamanho: int | None = None) -> Reg:
    f = ["", reg] + [str(v) for v in valores]
    if tamanho:
        f += [""] * max(0, tamanho - len(f) - 1)
    return Reg(f=f + [""])


# ------------------------------------------------------------------------------------------ CFOP e CST corretos
def cfop_entrada(cfop_xml: str, cfop_sped: str | None, st: bool) -> str:
    """CFOP de entrada que corresponde ao de saída do emitente (Tabela de CFOP, Convênio s/n.º 1970)."""
    x = (cfop_xml or "").strip()
    if len(x) != 4:
        return cfop_sped or x
    if x[0] in "123":
        return x
    dig = {"5": "1", "6": "2", "7": "3"}[x[0]]
    s = (cfop_sped or "").strip()
    suf_s = s[1:] if len(s) == 4 else ""
    if x[1:3] == "65":  # combustíveis
        return dig + (suf_s if suf_s[:2] == "65" or suf_s in ("556", "551") else "652")
    if x in cz.CFOP_SAIDA_DEV_COMPRA:
        return dig + x[1:]
    if x in cz.CFOP_SAIDA_ST or (st and x in cz.CFOP_SAIDA_VENDA):
        para_st = {"101": "401", "102": "403", "556": "407", "551": "406", "401": "401", "403": "403",
                   "407": "407", "406": "406", "408": "408", "409": "409"}
        return dig + para_st.get(suf_s, "403")
    if x in cz.CFOP_SAIDA_VENDA:
        sem_st = {"401": "101", "403": "102", "407": "556", "406": "551", "101": "101", "102": "102", "556": "556",
                  "551": "551", "111": "111", "113": "113", "116": "116", "117": "117", "118": "118", "120": "120",
                  "121": "121", "122": "122", "124": "124", "125": "125", "126": "126", "128": "128"}
        return dig + sem_st.get(suf_s, "102")
    return dig + x[1:]


def cst_entrada(cst_xml: str, cst_sped: str | None) -> str:
    """CST de entrada coerente com o documento: com ST = x60; monofásico combustível = x61; sem ST mantém a
    tributação do documento; CSOSN do Simples vira x90 (outras), como a escrituração do comprador."""
    c = (cst_xml or "").strip()
    orig = c[:1] or "0"
    t = cz._cst2(c)
    if t in cz._CST_MONO:
        return orig + "61"
    if cz._tem_st(c):
        return orig + "60"
    if len(c) == 4:  # CSOSN
        return orig + "90"
    return c or (cst_sped or "")


# ------------------------------------------------------------------------------------------ arquivo
class Arquivo:
    def __init__(self, path: Path):
        from .validador_sped import decodificar
        texto, self.enc = decodificar(path.read_bytes())
        self.nl = "\r\n" if "\r\n" in texto else "\n"
        self.regs: list[Reg] = []
        for ln in texto.splitlines():
            ln = ln.strip("\ufeff")
            if not ln.startswith("|"):
                continue
            self.regs.append(Reg(ln))
            if ln.startswith("|9999|"):
                break  # depois do 9999 vem a assinatura digital do PVA: o arquivo corrigido sai sem ela

    def gravar(self, out: Path) -> None:
        from .validador_sped import gravar_sped
        gravar_sped(out, [r.texto() for r in self.regs], self.nl)   # sempre ISO-8859-1: o PVA não lê UTF-8


def _xml_da_empresa(con, empresa_id: int, chaves: set[str]):
    notas, itens = {}, defaultdict(dict)
    ch = list(chaves)
    for i in range(0, len(ch), 900):
        lote = ch[i:i + 900]
        marc = ",".join("?" * len(lote))
        for n in con.execute(f"SELECT * FROM notas_fiscais WHERE empresa_id=? AND origem='XML' AND chave IN ({marc})",
                             [empresa_id, *lote]):
            notas[n["chave"]] = dict(n)
        for it in con.execute(f"SELECT * FROM itens_nota WHERE empresa_id=? AND origem='XML' AND chave IN ({marc})",
                              [empresa_id, *lote]):
            k = cz._nitem(it["num_item"])
            if k is not None:
                itens[it["chave"]][k] = dict(it)
    return notas, itens


def _de_para_produtos(con, empresa_id: int):
    """Código do produto do fornecedor (XML) -> código da empresa (0200), aprendido das notas já escrituradas:
    (CNPJ do fornecedor, cProd) -> (COD_ITEM, unidade, fator de quantidade, CFOP de entrada usado)."""
    mapa = {}
    for r in con.execute(
            "SELECT x.cnpj_part, x.cod_item xcod, s.cod_item scod, s.unidade sun, s.qtd sq, x.qtd xq, s.cfop scfop "
            "FROM itens_nota s JOIN arquivos_sped a ON a.id=s.arquivo_id AND a.tipo='EFD_ICMS_IPI' "
            "JOIN itens_nota x ON x.chave=s.chave AND x.origem='XML' AND CAST(x.num_item AS INT)=CAST(s.num_item AS INT) "
            "WHERE s.empresa_id=? AND s.origem='C170' AND s.ind_oper='0' ORDER BY s.data", (empresa_id,)):
        fator = (r["sq"] / r["xq"]) if r["xq"] else 1.0
        mapa[(r["cnpj_part"], r["xcod"])] = (r["scod"], r["sun"], fator, r["scfop"])
    return mapa


class Corretor:
    def __init__(self, con, empresa_id: int, periodo: str, opcoes: list[str] | None):
        self.con, self.eid, self.periodo = con, empresa_id, periodo
        self.opcoes = set(opcoes if opcoes is not None else opcoes_padrao())
        self.mudancas: list[dict] = []
        self.nao: list[dict] = []
        self.avisos: list[str] = []
        self.delta_deb = 0.0
        self.delta_cred = 0.0
        self._chave_atual = None
        self.avisos_nota_nova = False
        self.avisos_pgto = False
        self.avisos_data = False
        self.novos_0150: list = []

    # ---------------------------------------------------------------------------------------- registro de mudança
    def log(self, nota, registro, campo, antes, depois, motivo, item=None):
        if str(antes) == str(depois):
            return
        self.mudancas.append(dict(nota=nota, chave=self._chave_atual, registro=registro, item=item, campo=campo,
                                  antes=antes, depois=depois, motivo=motivo))

    def nao_corrigido(self, inc: dict, motivo: str):
        self.nao.append(dict(nota=inc.get("numero"), chave=inc.get("chave"), item=inc.get("num_item"),
                             inconsistencia=inc.get("titulo"), motivo=motivo))

    # ---------------------------------------------------------------------------------------- execução
    def executar(self) -> dict:
        con, eid = self.con, self.eid
        arq = con.execute("SELECT * FROM arquivos_sped WHERE empresa_id=? AND tipo='EFD_ICMS_IPI' "
                          "AND substr(periodo_ini,1,7)=?", (eid, self.periodo)).fetchone()
        if not arq:
            raise ValueError(f"Não há EFD ICMS/IPI importada de {self.periodo[5:]}/{self.periodo[:4]}.")
        path = Path(arq["caminho"] or "")
        if not path.is_file():
            raise ValueError(f"O arquivo {arq['nome']} não está mais na pasta de onde foi importado. Importe a EFD "
                             "ICMS/IPI de novo (a partir desta versão o programa guarda uma cópia).")
        cr = cz.cruzar(con, eid, self.periodo)
        incs = [a for a in cr["inconsistencias"] if a["escrituracao"] == "EFD ICMS/IPI"]
        self.arquivo = A = Arquivo(path)
        self.assinado = bool(arq["assinado"])

        # índices do arquivo
        self.part_por_cnpj = {}
        for r in A.regs:
            if r.reg == "0150":
                for doc in (only_cnpj(r.get(5)), only_digits(r.get(6))):
                    if doc:
                        self.part_por_cnpj.setdefault(doc, r.get(2))
        self.cod_0200 = {r.get(2): r for r in A.regs if r.reg == "0200"}
        self.unidades = {r.get(2).upper() for r in A.regs if r.reg == "0190"}
        self.naturezas = {r.get(2) for r in A.regs if r.reg == "0400"}
        self.novas_0400: list[Reg] = []
        c170_amostra = [r for r in A.regs if r.reg == "C170"][:2000]
        self.nat_e_cfop = bool(c170_amostra) and sum(r.get(12) == r.get(11) for r in c170_amostra) > len(c170_amostra) / 2
        self.tam = {}
        for r in A.regs:
            self.tam.setdefault(r.reg, len(r.f))
        self.c170_propria: set[str] = set()
        blocos = self._blocos()
        for chave, (ini, fim) in blocos.items():
            c100 = A.regs[ini]
            if c100.get(3) == "0" and c100.get(5) not in self.c170_propria \
                    and any(A.regs[j].reg == "C170" for j in range(ini + 1, fim)):
                self.c170_propria.add(c100.get(5))  # modelos de emissão própria escriturados com C170

        chaves = {a["chave"] for a in incs if a["chave"]}
        self.xml, self.xitens = _xml_da_empresa(con, eid, chaves)
        self.de_para = _de_para_produtos(con, eid)
        self.novos_0200: dict[str, Reg] = {}
        self.novas_0190: list[Reg] = []
        self.ncm_novo: dict[str, Counter] = defaultdict(Counter)
        self.ncm_todos: dict[str, Counter] = defaultdict(Counter)  # todos os NCM dos XMLs de cada produto
        for r in con.execute(
                "SELECT s.cod_item, x.ncm FROM itens_nota s JOIN arquivos_sped a ON a.id=s.arquivo_id AND "
                "a.tipo='EFD_ICMS_IPI' AND substr(a.periodo_ini,1,7)=? JOIN itens_nota x ON x.chave=s.chave AND "
                "x.origem='XML' AND CAST(x.num_item AS INT)=CAST(s.num_item AS INT) WHERE s.empresa_id=? AND "
                "s.origem='C170' AND x.ncm<>''", (self.periodo, eid)):
            self.ncm_todos[r["cod_item"]][r["ncm"]] += 1

        por_chave = defaultdict(list)
        for a in incs:
            por_chave[a["chave"]].append(a)

        trocas: dict[int, tuple[int, list[Reg]]] = {}   # início do bloco -> (fim, registros novos)
        inserir: list[Reg] = []
        for chave, lista in por_chave.items():
            self._chave_atual = chave
            sel = []
            for a in lista:
                op = a["codigo"]
                if op == "SO_NO_SEFAZ" and a["gravidade"] != "ALTA":
                    op = "SO_NO_SEFAZ_FIM_MES"
                elif op == "ICMS_ST_DIVERGENTE" and a["operacao"] == "Entrada":
                    op = "ICMS_ST_ENTRADA"
                if a["codigo"] in NAO_CORRIGE:
                    self.nao_corrigido(a, NAO_CORRIGE[a["codigo"]])
                elif a["codigo"] == "CREDITO_MENOR" and a.get("sugestao") != "PODE_LANCAR":
                    if op in self.opcoes:
                        self.nao_corrigido(a, a.get("detalhe") or "Crédito vedado pela destinação da mercadoria.")
                elif op in self.opcoes:
                    sel.append(a)
            if not sel:
                continue
            x = self.xml.get(chave)
            cods = {a["codigo"] for a in sel}
            if "NOTA_ENTRADA_DO_EMITENTE" in cods and x:
                x = dict(x, ind_oper="1", espelho=True)  # para a empresa é saída, emitida por terceiro
                regs = self._nota_nova(x, sel[0])
                if regs:
                    inserir += regs
                continue
            if "SO_NO_SEFAZ" in cods:
                regs = self._nota_nova(x, sel[0])
                if regs:
                    inserir += regs
                continue
            if chave not in blocos:
                continue
            ini, fim = blocos[chave]
            bloco = A.regs[ini:fim]
            if "CANCELADA_NO_SEFAZ" in cods:
                trocas[ini] = (fim, self._cancelar(bloco, x))
            elif "CANCELADA_NO_SPED" in cods:
                regs = self._nota_nova(x, sel[0], antigo=bloco)
                if regs:
                    trocas[ini] = (fim, regs)
            else:
                trocas[ini] = (fim, self._corrigir_nota(bloco, x, sel))

        # NCM no 0200: o mais frequente nos XMLs de cada produto
        for cod, cont in self.ncm_novo.items():
            r = self.cod_0200.get(cod)
            if r is not None:
                todos = self.ncm_todos.get(cod, Counter())
                ncm = (todos or cont).most_common(1)[0][0]  # o NCM mais usado nos XMLs do produto
                if todos and todos.get(r.get(8), 0) == todos[ncm]:
                    ncm = r.get(8)  # empate: fica o do cadastro
                if ncm == r.get(8):
                    if len(todos) > 1:
                        self.nao.append(dict(nota=None, chave=None, item=cod, inconsistencia="NCM do produto diferente "
                                             "do documento", motivo="Os fornecedores informam NCM diferentes para o "
                                             f"produto {cod} ({', '.join(f'{k}: {v} item(ns)' for k, v in todos.most_common())})"
                                             f": ficou {ncm}, o mais usado. Confira o NCM correto."))
                    continue
                if len(todos) > 1:
                    self.nao.append(dict(nota=None, chave=None, item=cod, inconsistencia="NCM do produto diferente "
                                         "do documento", motivo="Os fornecedores informam NCM diferentes para o produto "
                                         f"{cod} ({', '.join(f'{k}: {v} item(ns)' for k, v in todos.most_common())}): "
                                         f"ficou {ncm}, o mais usado. Confira o NCM correto."))
                self._chave_atual = None
                antes = r.set(8, ncm)
                self.log(None, "0200", "COD_NCM", antes, ncm, "NCM do produto diferente do documento", item=cod)
                if r.get(10) and r.get(10) != ncm[:2]:
                    antes = r.set(10, ncm[:2])
                    self.log(None, "0200", "COD_GEN", antes, ncm[:2], "Gênero acompanha o NCM", item=cod)

        # monta o arquivo novo
        novos = []
        i = 0
        ult_c100 = max((f for (_, f) in blocos.values()), default=None)
        while i < len(A.regs):
            if i in trocas:
                fim, regs = trocas[i]
                novos += regs
                i = fim
                if ult_c100 is not None and fim == ult_c100 and inserir:
                    novos += inserir
                    inserir = []
                continue
            if ult_c100 is not None and i == ult_c100 and inserir:
                novos += inserir
                inserir = []
            novos.append(A.regs[i])
            i += 1
        A.regs = novos
        self._inserir_cadastros()
        self._apuracao()
        if self.assinado:
            self._chave_atual = None
            antes = A.regs[0].set(3, "1")
            self.log(None, "0000", "COD_FIN", antes, "1", "Arquivo já transmitido: o corrigido é retificadora")
            self.avisos.append("O arquivo importado era o transmitido (com assinatura): o corrigido sai como "
                               "retificadora (COD_FIN = 1). Confira prazo e condições de retificação (Ajuste SINIEF "
                               "2/2009, cláusula 13ª) antes de transmitir.")
        self._contadores()
        return dict(arquivo=arq, cruzamento=cr)

    # ---------------------------------------------------------------------------------------- blocos C100
    def _blocos(self) -> dict[str, tuple[int, int]]:
        regs = self.arquivo.regs
        out = {}
        i = 0
        while i < len(regs):
            if regs[i].reg == "C100":
                j = i + 1
                while j < len(regs) and regs[j].reg in C100_FILHOS:
                    j += 1
                ch = only_chave(regs[i].get(9))
                if ch and ch not in out:
                    out[ch] = (i, j)
                i = j
            else:
                i += 1
        return out

    # ---------------------------------------------------------------------------------------- ICMS do C190
    def _icms_c190(self, regs: list[Reg]) -> tuple[float, float]:
        deb = cred = 0.0
        for r in regs:
            if r.reg == "C190":
                v = num(r.get(7))
                if r.get(3)[:1] in "123":
                    cred += v
                elif r.get(3)[:1] in "567":
                    deb += v
        return deb, cred

    def _acumular(self, antes: list[Reg], depois: list[Reg]):
        d0, c0 = self._icms_c190(antes)
        d1, c1 = self._icms_c190(depois)
        self.delta_deb += d1 - d0
        self.delta_cred += c1 - c0

    # ---------------------------------------------------------------------------------------- cancelada
    def _cancelar(self, bloco: list[Reg], x: dict) -> list[Reg]:
        c100 = bloco[0]
        num_doc = cz._num(c100.get(8))
        if c100.get(3) != "0":  # documento de terceiro cancelado não é escriturado
            self._acumular(bloco, [])
            self.log(num_doc, "C100", "nota", "escriturada", "excluída", "Nota de terceiro cancelada no SEFAZ")
            return []
        f = [""] * (self.tam.get("C100", 31))
        f[1] = "C100"
        for i in (2, 3, 5, 7, 8, 9):
            f[i] = c100.get(i)
        f[6] = "02"
        r = Reg(f=f)
        self._acumular(bloco, [r])
        self.log(num_doc, "C100", "COD_SIT", c100.get(6), "02", "Nota cancelada no SEFAZ")
        return [r]

    # ---------------------------------------------------------------------------------------- nota existente
    def _corrigir_nota(self, bloco: list[Reg], x: dict, sel: list[dict]) -> list[Reg]:
        c100 = bloco[0]
        num_doc = cz._num(c100.get(8))
        cods = {a["codigo"] for a in sel}
        xi = self.xitens.get(x["chave"], {}) if x else {}
        entrada = c100.get(2) == "0"
        propria = c100.get(3) == "0"
        simples = (x.get("crt_emit") or "") in ("1", "2", "4") and not propria if x else False
        mudou_itens = False

        # itens: o que corrigir em cada um
        por_item = defaultdict(set)
        nota_icms = False
        for a in sel:
            itens = [cz._nitem(t) for t in str(a["num_item"] or "").split(",") if cz._nitem(t) is not None]
            if a["codigo"] in CODIGOS_ICMS and not itens:
                nota_icms = True
            for k in itens:
                por_item[k].add(a["codigo"])
            if a["codigo"] == "NCM_DIVERGENTE" and itens:
                d = xi.get(itens[0])
                cod = next((r.get(3) for r in bloco if r.reg == "C170" and cz._nitem(r.get(2)) == itens[0]), None)
                if d and cod and d["ncm"]:
                    self.ncm_novo[cod][d["ncm"]] += 1

        novos = [c100]
        c170s = []
        for r in bloco[1:]:
            if r.reg != "C170":
                continue
            k = cz._nitem(r.get(2))
            ops = por_item.get(k, set())
            d = xi.get(k)
            if "ITEM_SO_NO_SPED" in ops:
                self.log(num_doc, "C170", "item", r.get(3), "excluído", "Item não existe no documento", item=k)
                mudou_itens = True
                continue
            if d is not None and ops:
                mudou_itens |= self._corrigir_item(r, d, ops, num_doc, entrada, propria, simples)
            c170s.append(r)
        if "ITEM_SO_NO_SEFAZ" in {c for s in por_item.values() for c in s}:
            for k, ops in sorted(por_item.items()):
                if "ITEM_SO_NO_SEFAZ" in ops and k in xi:
                    novo_item = self._c170_do_xml(xi[k], x, entrada, propria)
                    if novo_item is not None:
                        c170s.append(novo_item)
                        mudou_itens = True
                        self.log(num_doc, "C170", "item", "faltando", novo_item.get(3), "Item do documento não "
                                 "escriturado", item=k)
            c170s.sort(key=lambda r: cz._nitem(r.get(2)) or 0)
        # crédito de fornecedor do Simples: vCredICMSSN de cada item
        if simples and entrada and nota_icms and c170s:
            mudou_itens |= self._credito_simples(c170s, x, xi, num_doc)
        # nota própria sem C170: ICMS pelo C190 refeito com os itens do XML
        refazer_190 = (mudou_itens or "C190_DIVERGENTE" in cods or (nota_icms and not c170s)
                       or "VALOR_NOTA_DIVERGENTE" in cods)

        # cabeçalho
        if "DATA_DIVERGENTE" in cods and x and x["data"]:
            antes = c100.set(10, fd(x["data"]))
            self.log(num_doc, "C100", "DT_DOC", antes, fd(x["data"]), "Data diferente do documento")
            if c100.get(11) and c100.get(11)[4:] + c100.get(11)[2:4] + c100.get(11)[:2] < x["data"].replace("-", ""):
                antes = c100.set(11, fd(x["data"]))
                self.log(num_doc, "C100", "DT_E_S", antes, fd(x["data"]), "Entrada/saída antes da emissão")
        if "NUMERO_DIVERGENTE" in cods and x:
            for i, v, nome in ((7, x["serie"], "SER"), (8, x["numero"], "NUM_DOC")):
                antes = c100.set(i, cz._num(v))
                self.log(num_doc, "C100", nome, antes, cz._num(v), "Série/número diferente do documento")
        if "PARTICIPANTE_DIVERGENTE" in cods and x:
            cod = self._participante(x["cnpj_part"], num_doc)
            if cod:
                antes = c100.set(4, cod)
                self.log(num_doc, "C100", "COD_PART", antes, cod, "Participante diferente do documento")
            else:
                self.nao_corrigido(next(a for a in sel if a["codigo"] == "PARTICIPANTE_DIVERGENTE"),
                                   f"CNPJ {x['cnpj_part']} não está no 0150: cadastre o participante no sistema.")
        if "VALOR_NOTA_DIVERGENTE" in cods and x:
            antes = c100.set(12, fv(x["vl_doc"]))
            self.log(num_doc, "C100", "VL_DOC", antes, fv(x["vl_doc"]), "Valor da nota diferente do documento")
        if "VALOR_ITEM_COM_DESPESAS" in cods and xi:
            if any(d.get("vl_frete") is None for d in xi.values()):
                self.nao_corrigido(next(a for a in sel if a["codigo"] == "VALOR_ITEM_COM_DESPESAS"),
                                   "Os XMLs/planilha foram importados numa versão anterior: importe de novo para "
                                   "trazer frete, seguro e outras despesas.")
            else:
                for i, campo, v in ((18, "VL_FRT", sum(d["vl_frete"] or 0 for d in xi.values())),
                                    (19, "VL_SEG", sum(d["vl_seg"] or 0 for d in xi.values())),
                                    (20, "VL_OUT_DA", sum(d["vl_outro"] or 0 for d in xi.values())),
                                    (25, "VL_IPI", sum(d["vl_ipi"] or 0 for d in xi.values()))):
                    antes = c100.set(i, fv(v))
                    self.log(num_doc, "C100", campo, antes, fv(v), "IPI/frete/despesas nos campos próprios")

        outros = [r for r in bloco[1:] if r.reg not in ("C170", "C190")]
        c190_antigos = [r for r in bloco[1:] if r.reg == "C190"]
        if refazer_190:
            itens_base = c170s if c170s else [self._c170_do_xml(d, x, entrada, propria, so_valores=True)
                                              for _, d in sorted(xi.items())]
            c190 = self._refazer_c190(c100, [r for r in itens_base if r is not None], xi, c190_antigos, num_doc)
            self._totais_c100(c100, c170s, c190, num_doc)
        else:
            c190 = c190_antigos
        # ordem do Guia: C101..C165 antes do C170; C190 depois; C191..C197 no fim
        antes_170 = [r for r in outros if r.reg < "C170"]
        depois_190 = [r for r in outros if r.reg > "C190"]
        meio = [r for r in outros if "C170" < r.reg < "C190"]
        novos += antes_170 + c170s + meio + c190 + depois_190
        self._acumular(bloco, novos)
        return novos

    def _corrigir_item(self, r: Reg, d: dict, ops: set, num_doc, entrada, propria, simples) -> bool:
        k = cz._nitem(r.get(2))
        mud = False

        def put(i, v, campo, motivo):
            nonlocal mud
            antes = r.get(i)
            if _numerico(v) and _numerico(antes or "0"):
                if abs(num(antes) - num(v)) < 0.00001:
                    return
            elif antes == v:
                return
            r.set(i, v)
            mud = True
            self.log(num_doc, "C170", campo, antes, v, motivo, item=k)

        st_op = cz._st_da_operacao(d["cst_icms"])
        if ops & CODIGOS_ICMS and not (simples and entrada) and not (
                "CREDITO_MENOR" in ops and r.get(11)[1:] in SEM_CREDITO_SUF):  # crédito vedado: não aumenta
            if entrada and not propria and not cz._tem_st(d["cst_icms"]) and len(d["cst_icms"] or "") == 3 \
                    and cz._cst2(r.get(10)) != cz._cst2(d["cst_icms"]) and cz._cst2(d["cst_icms"]) not in cz._CST_MONO:
                put(10, d["cst_icms"], "CST_ICMS", "CST acompanha o ICMS do documento")
            put(13, fv(d["vl_bc_icms"]), "VL_BC_ICMS", "ICMS diferente do destacado")
            put(14, fv(d["aliq_icms"]), "ALIQ_ICMS", "ICMS diferente do destacado")
            put(15, fv(d["vl_icms"]), "VL_ICMS", "ICMS diferente do destacado")
        if "ICMS_ST_DIVERGENTE" in ops:
            bcst = d["vl_bc_icms_st"] if st_op else 0
            st = d["vl_icms_st"] if st_op else 0
            aliq = d.get("aliq_icms_st") or (round(st / bcst * 100, 2) if bcst else 0)
            put(16, fv(bcst), "VL_BC_ICMS_ST", "ICMS-ST diferente do documento")
            put(17, fv(aliq if st else 0), "ALIQ_ST", "ICMS-ST diferente do documento")
            put(18, fv(st), "VL_ICMS_ST", "ICMS-ST diferente do documento")
        if ops & CFOP_CODIGOS:
            novo_cfop = cfop_entrada(d["cfop"], r.get(11), cz._tem_st(d["cst_icms"])) if (entrada and not propria) \
                else d["cfop"]
            antigo = r.get(11)
            put(11, novo_cfop, "CFOP", "CFOP não corresponde ao do documento")
            if r.get(12) == antigo and novo_cfop != antigo:  # o sistema usa o CFOP como natureza (0400)
                put(12, self._natureza(novo_cfop), "COD_NAT", "Natureza acompanha o CFOP")
        if "CST_ICMS_DIVERGENTE" in ops:
            novo_cst = cst_entrada(d["cst_icms"], r.get(10)) if (entrada and not propria) else d["cst_icms"]
            put(10, novo_cst, "CST_ICMS", "CST diferente do documento")
            if entrada and not propria and cz._tem_st(d["cst_icms"]) and num(r.get(15)):
                # mercadoria com ST: sem crédito do ICMS próprio
                put(13, "0", "VL_BC_ICMS", "Mercadoria com ST: sem crédito")
                put(14, "0", "ALIQ_ICMS", "Mercadoria com ST: sem crédito")
                put(15, "0", "VL_ICMS", "Mercadoria com ST: sem crédito")
        if "QTD_DIVERGENTE" in ops:
            put(5, fq(d["qtd"]), "QTD", "Quantidade diferente do documento")
        if ops & {"VALOR_ITEM_MENOR", "VALOR_ITEM_COM_DESPESAS"}:
            put(7, fv(d["vl_item"]), "VL_ITEM", "Valor do item diferente do vProd do documento")
        if "DESCONTO_DIVERGENTE" in ops:
            put(8, fv(d["vl_desc"]), "VL_DESC", "Desconto diferente do documento")
        return mud

    def _credito_simples(self, c170s: list[Reg], x: dict, xi: dict, num_doc) -> bool:
        total = x.get("vl_cred_sn") or 0.0
        cred = {}
        if all(xi.get(cz._nitem(r.get(2)), {}).get("vl_cred_sn") is not None for r in c170s):
            cred = {cz._nitem(r.get(2)): xi[cz._nitem(r.get(2))]["vl_cred_sn"] or 0.0 for r in c170s}
        else:  # importado antes da 2.1.1: rateia o crédito da nota pelo valor dos itens
            base = sum(num(r.get(7)) - num(r.get(8)) for r in c170s) or 1.0
            cred = {cz._nitem(r.get(2)): round(total * (num(r.get(7)) - num(r.get(8))) / base, 2) for r in c170s}
            if cred:
                ult = max(cred, key=lambda k: cred[k])
                cred[ult] = round(cred[ult] + total - sum(cred.values()), 2)
        mud = False
        for r in c170s:
            k = cz._nitem(r.get(2))
            c = cred.get(k, 0.0)
            bc = num(r.get(7)) - num(r.get(8)) if c else 0.0
            aliq = round(c / bc * 100, 2) if bc else 0.0
            for i, v, campo in ((13, fv(bc), "VL_BC_ICMS"), (14, fv(aliq), "ALIQ_ICMS"), (15, fv(c), "VL_ICMS")):
                antes = r.set(i, v)
                if num(antes) != num(v):
                    mud = True
                    self.log(num_doc, "C170", campo, antes, v, "Fornecedor do Simples: crédito = vCredICMSSN", item=k)
        return mud

    # ---------------------------------------------------------------------------------------- C190 e C100
    def _refazer_c190(self, c100: Reg, itens: list[Reg], xi: dict, antigos: list[Reg], num_doc) -> list[Reg]:
        grupos = {}
        for r in itens:
            chave = (r.get(10), r.get(11), fv(num(r.get(14))))
            g = grupos.setdefault(chave, dict(opr=0.0, bc=0.0, icms=0.0, bcst=0.0, st=0.0, red=0.0, ipi=0.0))
            d = xi.get(cz._nitem(r.get(2)))
            liq = num(r.get(7)) - num(r.get(8))
            if d is not None and d.get("vl_frete") is not None:
                extra = (d["vl_frete"] or 0) + (d["vl_seg"] or 0) + (d["vl_outro"] or 0) + (d["vl_ipi"] or 0)
                extra += (d["vl_icms_st"] or 0) if cz._st_da_operacao(d["cst_icms"]) else 0
                if abs(num(r.get(7)) - (d["vl_item"] or 0)) > 0.01:
                    extra = 0.0  # valor do item já inclui as despesas (forma da empresa escriturar)
            else:
                extra = num(r.get(24)) + num(r.get(18))
            g["opr"] += liq + extra
            g["bc"] += num(r.get(13))
            g["icms"] += num(r.get(15))
            g["bcst"] += num(r.get(16))
            g["st"] += num(r.get(18))
            g["ipi"] += num(r.get(24))
            if cz._cst2(r.get(10)) in ("20", "70") and liq > num(r.get(13)):
                g["red"] += liq - num(r.get(13))
        ant = {(r.get(2), r.get(3), fv(num(r.get(4)))): r for r in antigos}
        iguais = lambda r, g: all(abs(num(r.get(i)) - g[k]) <= 0.005 for i, k in  # noqa: E731
                                  ((6, "bc"), (7, "icms"), (8, "bcst"), (9, "st")))
        mantidos = {k: ant[k] for k, g in grupos.items() if k in ant and iguais(ant[k], g)}
        vl_doc = num(c100.get(12))
        novos_k = [k for k in grupos if k not in mantidos]
        resto = vl_doc - sum(num(r.get(5)) for r in mantidos.values()) - sum(grupos[k]["opr"] for k in novos_k)
        if novos_k:
            maior = max(novos_k, key=lambda k: grupos[k]["opr"])
            if abs(resto) < max(vl_doc, 1):
                grupos[maior]["opr"] += resto
        elif mantidos and abs(resto) > 0.005:  # só o VL_DOC mudou: o resto vai para o maior grupo
            k = max(mantidos, key=lambda k: num(mantidos[k].get(5)))
            r = mantidos[k]
            antes = r.set(5, fv(num(r.get(5)) + resto))
            self.log(num_doc, "C190", f"{k[0]}/{k[1]}/{k[2]} VL_OPR", antes, r.get(5), "VL_OPR fecha com o VL_DOC")
        out = []
        for r in antigos:  # ordem original
            k = (r.get(2), r.get(3), fv(num(r.get(4))))
            if k in mantidos:
                out.append(r)
            else:
                self.log(num_doc, "C190", f"{k[0]}/{k[1]}/{k[2]}", f"ICMS {r.get(7)}",
                         fv(grupos[k]["icms"]) if k in grupos else "excluído", "C190 refeito pela soma dos itens")
        tam = self.tam.get("C190", 14)
        for k in sorted(novos_k):
            g = grupos[k]
            r = novo("C190", [k[0], k[1], k[2], fv(g["opr"]), fv(g["bc"]), fv(g["icms"]), fv(g["bcst"]), fv(g["st"]),
                              fv(g["red"]), fv(g["ipi"]), ""], tam)
            out.append(r)
            if k not in ant:
                self.log(num_doc, "C190", f"{k[0]}/{k[1]}/{k[2]}", "não lançado", f"ICMS {fv(g['icms'])}",
                         "C190 refeito pela soma dos itens")
        return out

    def _totais_c100(self, c100: Reg, c170s: list[Reg], c190: list[Reg], num_doc):
        campos = [(21, "VL_BC_ICMS", sum(num(r.get(6)) for r in c190)), (22, "VL_ICMS", sum(num(r.get(7)) for r in c190)),
                  (23, "VL_BC_ICMS_ST", sum(num(r.get(8)) for r in c190)),
                  (24, "VL_ICMS_ST", sum(num(r.get(9)) for r in c190))]
        if c170s:
            campos += [(16, "VL_MERC", sum(num(r.get(7)) for r in c170s)),
                       (14, "VL_DESC", sum(num(r.get(8)) for r in c170s))]
        for i, nome, v in campos:
            if abs(num(c100.get(i)) - v) > 0.005:
                antes = c100.set(i, fv(v))
                self.log(num_doc, "C100", nome, antes, fv(v), "Total refeito pelos itens/C190")

    # ---------------------------------------------------------------------------------------- nota nova
    def _cod_produto(self, d: dict, x: dict, entrada: bool, propria: bool):
        """(COD_ITEM, unidade, fator, CFOP habitual) do produto na empresa; cria 0200 se não houver."""
        if propria and d["cod_item"] in self.cod_0200:
            return d["cod_item"], (d["unidade"] or "UN").upper()[:6], 1.0, None
        m = self.de_para.get((x["cnpj_part"], d["cod_item"]))
        if m and m[0] in self.cod_0200:
            return m
        cod = (d["cod_item"] if propria else f"{x['cnpj_part'][:8]}-{d['cod_item']}")[:60]
        un = (d["unidade"] or "UN").upper()[:6]
        if cod not in self.cod_0200 and cod not in self.novos_0200:
            cf = cfop_entrada(d["cfop"], None, cz._tem_st(d["cst_icms"])) if entrada and not propria else d["cfop"]
            tipo = {"556": "07", "407": "07", "551": "08", "406": "08", "908": "99", "909": "99"}.get(cf[1:], "00")
            tam = self.tam.get("0200", 15)
            self.novos_0200[cod] = novo("0200", [cod, (d["descricao"] or "")[:200], "", "", un, tipo, d["ncm"] or "",
                                                 "", (d["ncm"] or "")[:2], "", "", ""], tam)
            self._chave_atual = x["chave"]
            self.log(cz._num(x["numero"]), "0200", "produto novo", "", f"{cod} - {d['descricao']}",
                     "Produto da nota que falta não tem código na empresa (confira no cadastro)")
        return cod, un, 1.0, None

    def _c170_do_xml(self, d: dict, x: dict, entrada: bool, propria: bool, so_valores=False) -> Reg | None:
        if so_valores:  # base para o C190 de nota própria sem C170: CST e CFOP do documento
            return novo("C170", [d["num_item"], d["cod_item"], "", fq(d["qtd"]), d["unidade"], fv(d["vl_item"]),
                                 fv(d["vl_desc"]), "0", d["cst_icms"], d["cfop"], "", fv(d["vl_bc_icms"]),
                                 fv(d["aliq_icms"]), fv(d["vl_icms"]),
                                 fv(d["vl_bc_icms_st"] if cz._st_da_operacao(d["cst_icms"]) else 0), "0",
                                 fv(d["vl_icms_st"] if cz._st_da_operacao(d["cst_icms"]) else 0), "", "", "", "0", "0",
                                 fv(d["vl_ipi"])], self.tam.get("C170", 40))
        cod, un, fator, cfop_hab = self._cod_produto(d, x, entrada, propria)
        if un not in self.unidades:
            self.unidades.add(un)
            self.novas_0190.append(novo("0190", [un, un], self.tam.get("0190", 5)))
        st = cz._tem_st(d["cst_icms"])
        if entrada and not propria:
            cfop = cfop_entrada(d["cfop"], cfop_hab, st)
            cst = cst_entrada(d["cst_icms"], None)
            sem_cred = st or cfop[1:] in SEM_CREDITO_SUF
            if cfop[1:] in COMODATO_SUF:
                cst = cst_comodato(cst)
                if cfop[1:] == "908" and x.get("cfop_comodato") == "949":     # escolhido na tela: outras entradas
                    cfop = cfop[0] + "949"
            simples = (x.get("crt_emit") or "") in ("1", "2", "4")
            icms = 0.0 if sem_cred else ((d.get("vl_cred_sn") or 0) if simples else (d["vl_icms"] or 0))
            bc = 0.0 if not icms else ((d["vl_item"] - (d["vl_desc"] or 0)) if simples else d["vl_bc_icms"])
            aliq = 0.0 if not icms else (round(icms / bc * 100, 2) if simples and bc else d["aliq_icms"])
        else:
            cfop, cst = (cz.cfop_espelho(d["cfop"]) if x.get("espelho") else d["cfop"]), d["cst_icms"]
            bc, aliq, icms = d["vl_bc_icms"], d["aliq_icms"], d["vl_icms"]
        st_op = cz._st_da_operacao(d["cst_icms"])
        bcst = d["vl_bc_icms_st"] if st_op else 0
        vst = d["vl_icms_st"] if st_op else 0
        return novo("C170", [cz._nitem(d["num_item"]), cod, "", fq((d["qtd"] or 0) * fator), un, fv(d["vl_item"]),
                             fv(d["vl_desc"]), "0", cst, cfop, self._natureza(cfop) if self.nat_e_cfop else "",
                             fv(bc), fv(aliq), fv(icms), fv(bcst),
                             fv(d.get("aliq_icms_st") or 0), fv(vst), "0", "", "", "0", "0", "0"],
                    self.tam.get("C170", 40))

    def _nota_nova(self, x: dict, inc: dict, antigo: list[Reg] | None = None) -> list[Reg]:
        if not x:
            return []
        xi = self.xitens.get(x["chave"], {})
        propria = x["ind_emit"] == "0"
        entrada = x["ind_oper"] == "0"
        num_doc = cz._num(x["numero"])
        self._chave_atual = x["chave"]
        if x["modelo"] not in ("55", "65") or (x["modelo"] == "65" and not propria):
            self.nao_corrigido(inc, "Só NF-e e NFC-e de emissão própria são lançadas automaticamente.")
            return []
        nfce = x["modelo"] == "65"
        # NFC-e: sem participante no C100 (Guia Prático, C100 de NFC-e: COD_PART vazio)
        cod_part = "" if nfce else self._participante(x["cnpj_part"], num_doc)
        if not nfce and not cod_part:
            self.nao_corrigido(inc, f"O participante (CNPJ/CPF {x['cnpj_part']}) não está no 0150 deste SPED e não há "
                                    "XML dele importado (a planilha do DF-e não traz nome e endereço): importe o XML da "
                                    "nota ou cadastre-o no sistema.")
            return []
        if not xi:
            self.nao_corrigido(inc, "A nota não tem itens no XML/planilha importada.")
            return []
        c170s = [] if (propria and x["modelo"] not in self.c170_propria) else \
            [r for r in (self._c170_do_xml(d, x, entrada, propria) for _, d in sorted(xi.items())) if r is not None]
        tam = self.tam.get("C100", 31)
        frete = sum(d.get("vl_frete") or 0 for d in xi.values())
        # escrituração pela data de entrada: a nota do fim do mês anterior, lançada neste mês, entra no dia 1º
        dt_es = fd(x["data"]) if (x["data"] or "")[:7] == self.periodo else fd(f"{self.periodo}-01")
        if dt_es != fd(x["data"]):
            self.avisos_data = True
        ind_pgto = x.get("ind_pag") if x.get("ind_pag") in ("0", "1") else "2"
        ind_frt = x.get("mod_frete") if x.get("mod_frete") in ("0", "1", "2", "3", "4", "9") else ("0" if frete else "9")
        if ind_pgto == "2" or not x.get("mod_frete"):
            self.avisos_pgto = True
        c100 = novo("C100", [x["ind_oper"], x["ind_emit"], cod_part, x["modelo"], "00", cz._num(x["serie"]), num_doc,
                             x["chave"], fd(x["data"]), dt_es, fv(x["vl_doc"]), ind_pgto,
                             fv(sum(d["vl_desc"] or 0 for d in xi.values())), "0",
                             fv(sum(d["vl_item"] or 0 for d in xi.values())), ind_frt, fv(frete),
                             fv(sum(d.get("vl_seg") or 0 for d in xi.values())),
                             fv(sum(d.get("vl_outro") or 0 for d in xi.values())), "0", "0", "0", "0",
                             fv(sum(d["vl_ipi"] or 0 for d in xi.values())), fv(x["vl_pis"]), fv(x["vl_cofins"]), "0",
                             "0"], tam)
        base = c170s or [self._c170_do_xml(d, x, entrada, propria, so_valores=True) for _, d in sorted(xi.items())]
        c190 = self._refazer_c190(c100, base, xi, [], num_doc)
        self.mudancas = [m for m in self.mudancas if not (m["chave"] == x["chave"] and m["registro"] == "C190")]
        self._totais_c100(c100, c170s, c190, num_doc)
        self.mudancas = [m for m in self.mudancas if not (m["chave"] == x["chave"] and m["registro"] == "C100"
                                                          and m["motivo"].startswith("Total"))]
        regs = [c100] + c170s + c190
        self._acumular(antigo or [], regs)
        self.log(num_doc, "C100", "nota", "não escriturada" if not antigo else "cancelada",
                 f"lançada ({len(c170s)} itens, ICMS {fv(sum(num(r.get(7)) for r in c190))})",
                 inc["titulo"])
        if entrada and not propria:
            self.avisos_nota_nova = True
        return regs

    # ---------------------------------------------------------------------------------------- 0150
    def _participante(self, doc: str, num_doc) -> str | None:
        """COD_PART do CNPJ/CPF no 0150; se não houver, cadastra com os dados do XML (emitente/destinatário)."""
        if not doc:
            return None
        if doc in self.part_por_cnpj:
            return self.part_por_cnpj[doc]
        p = self.con.execute("SELECT * FROM participantes_xml WHERE cnpj=?", (doc,)).fetchone()
        if not p or not p["nome"]:
            return None
        cod = doc
        cnpj, cpf = (doc, "") if len(doc) == 14 else ("", doc)
        ie = "" if (p["ie"] or "").upper() in ("ISENTO", "") else only_digits(p["ie"])
        self.novos_0150.append(novo("0150", [cod, p["nome"][:100], "1058", cnpj, cpf, ie, p["cod_mun"] or "", "",
                                             (p["endereco"] or "")[:60], (p["numero"] or "")[:10],
                                             (p["complemento"] or "")[:60], (p["bairro"] or "")[:60]],
                                    self.tam.get("0150", 15)))
        self.part_por_cnpj[doc] = cod
        self.log(num_doc, "0150", "participante novo", "", f"{cod} - {p['nome']}", "Participante cadastrado pelo XML")
        return cod

    # ---------------------------------------------------------------------------------------- 0400
    def _natureza(self, cfop: str) -> str:
        if cfop not in self.naturezas:
            self.naturezas.add(cfop)
            desc = DESCR_CFOP.get(cfop[1:], f"CFOP {cfop[0]}.{cfop[1:]}")
            self.novas_0400.append(novo("0400", [cfop, desc], self.tam.get("0400", 5)))
        return cfop

    # ---------------------------------------------------------------------------------------- cadastros novos
    def _inserir_cadastros(self):
        regs = self.arquivo.regs
        if self.novos_0150:
            i = max((j for j, r in enumerate(regs) if r.reg in ("0150", "0175")), default=None)
            if i is None:
                i = max(j for j, r in enumerate(regs) if r.reg in ("0000", "0001", "0005", "0015", "0100"))
            regs[i + 1:i + 1] = self.novos_0150
        if self.novas_0400:
            i = max((j for j, r in enumerate(regs) if r.reg in ("0400",)), default=None)
            if i is None:
                i = max(j for j, r in enumerate(regs) if r.reg in {"0190", "0200"} | O200_FILHOS | {"0300", "0305"})
            regs[i + 1:i + 1] = self.novas_0400
        if self.novas_0190:
            i = max((j for j, r in enumerate(regs) if r.reg == "0190"), default=None)
            if i is None:
                i = max(j for j, r in enumerate(regs) if r.reg in ("0001", "0005", "0015", "0100", "0150", "0175"))
            regs[i + 1:i + 1] = self.novas_0190
        if self.novos_0200:
            ult = max((j for j, r in enumerate(regs) if r.reg in {"0200"} | O200_FILHOS), default=None)
            if ult is None:
                ult = max(j for j, r in enumerate(regs) if r.reg == "0190")
            regs[ult + 1:ult + 1] = list(self.novos_0200.values())

    # ---------------------------------------------------------------------------------------- E110 / E116
    def _apuracao(self):
        if abs(self.delta_deb) < 0.005 and abs(self.delta_cred) < 0.005:
            return
        regs = self.arquivo.regs
        e110 = next((r for r in regs if r.reg == "E110"), None)
        self._chave_atual = None
        if e110 is None:
            self.avisos.append("O arquivo não tem E110: refaça a apuração no sistema.")
            return
        g = lambda i: num(e110.get(i))  # noqa: E731
        antes_rec = g(13)
        for i, nome, d in ((2, "VL_TOT_DEBITOS", self.delta_deb), (6, "VL_TOT_CREDITOS", self.delta_cred)):
            novo_v = fv(g(i) + d)
            antes = e110.set(i, novo_v)
            self.log(None, "E110", nome, antes, novo_v, "Diferença do ICMS dos C190 corrigidos")
        saldo = (g(2) + g(3) + g(4) + g(5)) - (g(6) + g(7) + g(8) + g(9) + g(10))
        sld_apurado = max(saldo, 0.0)
        recolher = max(sld_apurado - g(12), 0.0)
        credor = max(-saldo, 0.0)
        for i, nome, v in ((11, "VL_SLD_APURADO", sld_apurado), (13, "VL_ICMS_RECOLHER", recolher),
                           (14, "VL_SLD_CREDOR_TRANSPORTAR", credor)):
            antes = e110.set(i, fv(v))
            self.log(None, "E110", nome, antes, fv(v), "Apuração refeita")
        e116 = [r for r in regs if r.reg == "E116" and r.get(2) == "000"]
        delta = recolher - antes_rec
        if abs(delta) < 0.005:
            return
        if e116:
            r = e116[0]
            novo_v = num(r.get(3)) + delta
            if novo_v <= 0.005 and len(e116) == 1 and recolher <= 0.005:
                self.arquivo.regs = [x for x in regs if x is not r]
                self.log(None, "E116", "VL_OR", r.get(3), "excluído", "Nada a recolher após a correção")
            else:
                antes = r.set(3, fv(max(novo_v, 0)))
                self.log(None, "E116", "VL_OR", antes, fv(max(novo_v, 0)), "ICMS a recolher refeito")
        elif recolher > 0.005:
            self.avisos.append(f"Passou a haver ICMS a recolher ({fv(recolher)}) e o arquivo não tinha E116: lance "
                               "a obrigação (código de receita e vencimento) no sistema.")

    # ---------------------------------------------------------------------------------------- contadores
    def _contadores(self):
        regs = [r for r in self.arquivo.regs if r.reg not in ("9900", "9990", "9999")]
        bloco9 = [r for r in self.arquivo.regs if r.reg == "9900"]
        ordem9900 = [r.get(2) for r in bloco9]
        # contagem por bloco (X990 = linhas do X001 ao X990)
        por_bloco = Counter(r.reg[0] for r in regs if r.reg not in ("9001",))
        for r in regs:
            if len(r.reg) == 4 and r.reg.endswith("990") and r.reg[0] != "9":
                antes = r.get(2)
                v = str(por_bloco[r.reg[0]])
                if antes != v:
                    r.set(2, v)
        cont = Counter(r.reg for r in regs)
        tipos = [t for t in ordem9900 if t in cont or t in ("9900", "9990", "9999")]
        for t in sorted(cont):
            if t not in tipos:
                tipos.append(t)
        # reordena: mantém a ordem do arquivo original e encaixa os novos na posição alfabética
        tipos_orig = [t for t in ordem9900 if t in tipos]
        novos_t = [t for t in tipos if t not in ordem9900]
        final = list(tipos_orig)
        for t in novos_t:
            pos = next((i for i, o in enumerate(final) if o > t and o not in ("9900", "9990", "9999")), None)
            final.insert(pos if pos is not None else len(final), t)
        n9900 = len(final)
        cont.update({"9900": n9900, "9990": 1, "9999": 1})
        linhas9900 = []
        orig = {r.get(2): r for r in bloco9}
        for t in final:
            r = orig.get(t) or novo("9900", [t, ""], 5)
            r.set(3, str(cont[t]))
            linhas9900.append(r)
        i9001 = next((i for i, r in enumerate(regs) if r.reg == "9001"), None)
        if i9001 is None:  # arquivo sem bloco 9 (incompleto): não há contadores a refazer
            self.arquivo.regs = regs
            return
        bloco9_total = 1 + len(linhas9900) + 2  # 9001 + 9900... + 9990 + 9999
        r9990 = next((r for r in self.arquivo.regs if r.reg == "9990"), None) or novo("9990", [""], 4)
        r9990.set(2, str(bloco9_total))
        r9999 = next((r for r in self.arquivo.regs if r.reg == "9999"), None) or novo("9999", [""], 4)
        total = len(regs) + len(linhas9900) + 2
        r9999.set(2, str(total))
        self.arquivo.regs = regs[:i9001 + 1] + linhas9900 + regs[i9001 + 1:] + [r9990, r9999]


def _numerico(v: str) -> bool:
    try:
        float(v.replace(",", "."))
        return True
    except ValueError:
        return False


def corrigir(con, empresa_id: int, periodo: str, opcoes: list[str] | None, pasta: Path) -> dict:
    """Gera o SPED corrigido e o relatório do que mudou. Devolve caminhos e resumo."""
    c = Corretor(con, empresa_id, periodo, opcoes)
    c.avisos_nota_nova = False
    r = c.executar()
    arq = r["arquivo"]
    pasta.mkdir(parents=True, exist_ok=True)
    base = Path(arq["nome"]).stem
    out = pasta / f"{base}_corrigido_SEFAZ.txt"
    c.arquivo.gravar(out)
    if c.avisos_nota_nova:
        c.avisos.append("Notas de entrada lançadas pelo programa: a data de entrada foi preenchida com a data de "
                        "emissão (o XML não tem a data de chegada). Confira antes de transmitir.")
    if c.avisos_data:
        c.avisos.append("Notas emitidas no fim do mês anterior foram lançadas neste mês com data de entrada no dia 1º. "
                        "Ajuste a data se a mercadoria chegou em outro dia.")
    if c.avisos_pgto:
        c.avisos.append("Em parte das notas lançadas a forma de pagamento ou o frete não vieram no arquivo do SEFAZ "
                        "(a planilha do DF-e não traz): ficaram como 2 (outros) e pelo valor do frete. Com o XML, o "
                        "programa usa o que está na nota.")
    if any(m["registro"] == "0200" and m["campo"] == "produto novo" for m in c.mudancas):
        c.avisos.append("Foram criados produtos no 0200 para itens sem código na empresa (código = raiz do CNPJ do "
                        "fornecedor + código dele). Confira no cadastro do sistema.")
    return dict(sped=out, mudancas=c.mudancas, nao_corrigido=c.nao, avisos=c.avisos,
                assinado=c.assinado, delta_debitos=round(c.delta_deb, 2), delta_creditos=round(c.delta_cred, 2),
                notas_alteradas=len({m["chave"] for m in c.mudancas if m["chave"]}))
