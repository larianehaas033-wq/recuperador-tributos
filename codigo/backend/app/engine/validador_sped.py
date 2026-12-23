"""Pré-validação da EFD ICMS/IPI no padrão do PVA da Receita (Guia Prático da EFD ICMS/IPI 3.2.x, leiautes 020 e 021).

Não substitui o PVA: ele continua sendo o programa que valida, assina e transmite. Aqui ficam as regras de
estrutura, cadastro, documento, soma e apuração do Guia Prático que fazem o PVA recusar o arquivo, para o erro
aparecer antes — e, com correcao_validacao.py, ser corrigido pelo próprio programa.

Cada ocorrência tem um código (ex.: C190_SOMA_C170). ERRO = o PVA não aceita; ADVERTÊNCIA = o PVA avisa, ou é
conferência que pode estar certa por motivo que o programa não vê.
"""
from __future__ import annotations

import calendar
import json
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

from ..parsers.sped_common import chave_valida, cnpj_valido, detect_encoding

ERRO, ADV = "ERRO", "ADVERTÊNCIA"
BLOCOS = "0BCDEGHK19"
TOL = 0.011

# quantidade de campos (contando o REG) no leiaute 020 — só os que o programa lê ou gera (021: CAMPOS_021, abaixo)
CAMPOS = {
    "0000": 15, "0001": 2, "0002": 2, "0005": 10, "0015": 4, "0100": 14, "0150": 13, "0175": 4, "0190": 3,
    "0200": 13, "0205": 5, "0206": 2, "0210": 4, "0220": 4, "0221": 3, "0300": 7, "0305": 4, "0400": 3, "0450": 3,
    "0460": 3, "0500": 7, "0600": 4, "0990": 2,
    "C001": 2, "C100": 29, "C101": 4, "C105": 3, "C110": 3, "C111": 3, "C113": 10, "C114": 7, "C116": 6,
    "C140": 7, "C141": 4, "C170": 38, "C190": 12, "C191": 4, "C195": 3, "C197": 8, "C990": 2,
    "E001": 2, "E100": 3, "E110": 15, "E111": 4, "E112": 6, "E113": 9, "E115": 4, "E116": 10, "E990": 2,
    "H005": 4, "H010": 11, "H020": 4, "9001": 2, "9900": 3, "9990": 2, "9999": 2,
}
# leiaute 021 (períodos a partir de 01/2027, NT EFD ICMS/IPI 2026.001): campo novo IND_BENEFICIO no fim do C197 (09) e
# do E111 (05), também no E220, C597, D197, D737 e 1921
CAMPOS_021 = dict(CAMPOS, C197=9, E111=5)
IND_BENEFICIO = {"0", "1", "2", "3", "9"}
# saídas que ficam fora do VL_TOT_DEBITOS e vão para o DEB_ESP (Guia Prático, E110 campo 02): extemporânea (01),
# complementar extemporânea (07) e, no 021, extemporânea de nota de redução (10)
SIT_FORA_DEBITOS = {"01", "07", "10"}


def campos_leiaute(ver: str) -> dict:
    """Quantidade de campos por registro conforme o COD_VER do 0000."""
    return CAMPOS_021 if (ver or "") >= "021" else CAMPOS


# pai de cada registro filho (Guia Prático, hierarquia)
PAI = {
    "0002": "0001", "0005": "0001", "0015": "0001", "0100": "0001", "0150": "0001", "0175": "0150", "0190": "0001",
    "0200": "0001", "0205": "0200", "0206": "0200", "0210": "0200", "0220": "0200", "0221": "0200", "0300": "0001",
    "0305": "0300", "0400": "0001", "0450": "0001", "0460": "0001", "0500": "0001", "0600": "0001",
    "C100": "C001", "C101": "C100", "C105": "C100", "C110": "C100", "C111": "C110", "C112": "C110", "C113": "C110",
    "C114": "C110", "C115": "C110", "C116": "C110", "C120": "C100", "C130": "C100", "C140": "C100", "C141": "C140",
    "C160": "C100", "C165": "C100", "C170": "C100", "C171": "C170", "C172": "C170", "C173": "C170", "C174": "C170",
    "C175": "C170", "C176": "C170", "C177": "C170", "C178": "C170", "C179": "C170", "C180": "C100", "C181": "C100",
    "C185": "C100", "C186": "C100", "C190": "C100", "C191": "C190", "C195": "C100", "C197": "C195",
    "E100": "E001", "E110": "E100", "E111": "E110", "E112": "E111", "E113": "E111", "E115": "E110", "E116": "E110",
    "E200": "E001", "E210": "E200", "E220": "E210", "E250": "E210", "E300": "E001", "E310": "E300", "E316": "E310",
    "E500": "E001", "E510": "E500", "E520": "E500", "E530": "E520",
    "H005": "H001", "H010": "H005", "H020": "H010", "H030": "H010",
}
UFS = set("AC AL AM AP BA CE DF ES GO MA MG MS MT PA PB PE PI PR RJ RN RO RR RS SC SE SP TO EX".split())
COD_UF = {"RO": "11", "AC": "12", "AM": "13", "RR": "14", "PA": "15", "AP": "16", "TO": "17", "MA": "21", "PI": "22",
          "CE": "23", "RN": "24", "PB": "25", "PE": "26", "AL": "27", "SE": "28", "BA": "29", "MG": "31", "ES": "32",
          "RJ": "33", "SP": "35", "PR": "41", "SC": "42", "RS": "43", "MS": "50", "MT": "51", "GO": "52", "DF": "53"}
MODELOS_C100 = {"01", "1B", "04", "55", "65"}
SIT = {f"{i:02d}" for i in range(11)}
CANC = {"02", "03", "04", "05"}
CST_TRIB = {"00", "02", "10", "15", "20", "30", "40", "41", "50", "51", "53", "60", "61", "70", "90"}
VERSAO_ANO = {2024: "018", 2025: "019", 2026: "020", 2027: "021"}
# campos numéricos (sem ponto, sem sinal, vírgula decimal) e datas (ddmmaaaa) dos registros conferidos
NUMERICOS = {
    "C100": list(range(12, 13)) + list(range(14, 17)) + list(range(18, 30)),
    "C170": [5, 7, 8, 13, 14, 15, 16, 17, 18, 22, 23, 24, 26, 27, 28, 29, 30, 32, 33, 34, 35, 36, 38],
    "C190": list(range(4, 12)), "E110": list(range(2, 16)), "E111": [4], "E116": [3], "0200": [12], "0220": [3],
    "H010": [4, 5, 6],
}
DATAS = {"0000": [4, 5], "C100": [10, 11], "E100": [2, 3], "E116": [4], "H005": [2]}
# Registros filhos do C100 e os modelos (COD_MOD do C100) em que podem ser informados: título de cada registro no
# Guia Prático da EFD ICMS/IPI 3.2.5 (ex.: "REGISTRO C170: ITENS DO DOCUMENTO (CÓDIGO 01, 1B, 04 e 55)") e Exceção 9 do
# C100 (NFC-e: só C100, C190, C191, C195, C197 e C185). Fora disso o PVA recusa a importação: "O registro não deve ser
# informado para o modelo de documento do Registro Pai".
MODELOS_FILHO = {
    "C101": {"55"}, "C105": {"55"}, "C110": {"01", "1B", "04", "55"}, "C111": {"01", "1B", "04", "55"},
    "C112": {"01", "1B", "04", "55"}, "C113": {"01", "1B", "04", "55"}, "C114": {"01", "1B", "04", "55"},
    "C115": {"01", "1B", "04"}, "C116": {"01", "1B", "04", "55"}, "C120": {"01", "55"}, "C140": {"01"}, "C141": {"01"},
    "C160": {"01", "04"}, "C165": {"01"}, "C170": {"01", "1B", "04", "55"}, "C171": {"01", "55"}, "C172": {"01"},
    "C173": {"01", "55"}, "C174": {"01"}, "C175": {"01", "55"}, "C176": {"01", "55"}, "C177": {"01", "55"},
    "C179": {"01"}, "C180": {"01", "1B", "04", "55"}, "C181": {"01", "1B", "04", "55"},
    "C185": {"01", "1B", "04", "55", "65"}, "C186": {"01", "1B", "04", "55"}, "C191": {"55", "65"},
}

DOCS_ICMS = {"C320", "C390", "C490", "C590", "C690", "C790", "C850", "C890", "D190", "D300", "D390", "D410", "D590",
             "D690", "D696", "D737", "D760"}

_MUN = None


def municipios() -> dict:
    global _MUN
    if _MUN is None:
        p = Path(__file__).resolve().parents[1] / "rules" / "municipios_ibge.json"
        _MUN = json.loads(p.read_text(encoding="utf-8"))["municipios"]
    return _MUN


_CEST = None
_LEIAUTE = None


def leiaute() -> dict:
    """Tabela de campos por registro extraída do Guia Prático 3.2.5 (nome, tipo, tamanho, fixo, decimais) e os
    "Valores válidos" de cada campo."""
    global _LEIAUTE
    if _LEIAUTE is None:
        p = Path(__file__).resolve().parents[1] / "rules" / "leiaute_efd.json"
        _LEIAUTE = json.loads(p.read_text(encoding="utf-8"))["registros"]
    return _LEIAUTE


def cest_existe(cod: str, ref) -> bool:
    """CEST na Tabela de Código Especificador da Substituição Tributária que o PVA usa (tabela externa
    SPEDFISCAL_GLOBAL COD_CEST, versão 18; Convênio ICMS 142/18), vigente na data ref."""
    global _CEST
    if _CEST is None:
        _CEST = defaultdict(list)
        p = Path(__file__).resolve().parents[1] / "rules" / "cest_sped.txt"
        for ln in p.read_text(encoding="utf-8").splitlines()[1:]:
            c = ln.split("|")
            if len(c) >= 4:
                _CEST[c[0]].append((data(c[2]), data(c[3]) if c[3] else None))
    return any((a is None or ref is None or a <= ref) and (b is None or ref is None or b >= ref) for a, b in _CEST.get(cod, ()))


def cod_rec_ok(uf: str, cod: str) -> bool:
    """Código de receita do E116 pela tabela da UF. SC (Portaria SEF 287/2011): 9 dígitos, os 4 do código da receita
    (ex.: 1449 ICMS normal, 1473 ICMS-ST) + os 5 da classe de vencimento (ex.: 144910014)."""
    if uf == "SC":
        return bool(re.fullmatch(r"\d{9}", cod or ""))
    return bool(cod)


# ---------------------------------------------------------------------------------------------- utilidades
def num(v) -> float:
    s = str(v or "").strip()
    if not s:
        return 0.0
    try:
        return float(s.replace(",", "."))
    except ValueError:
        return 0.0


def data(s: str) -> date | None:
    if not re.fullmatch(r"\d{8}", s or ""):
        return None
    try:
        return date(int(s[4:]), int(s[2:4]), int(s[:2]))
    except ValueError:
        return None


def cnpj_ok(c: str) -> bool:
    return cnpj_valido(c)


def cpf_ok(c: str) -> bool:
    if not re.fullmatch(r"\d{11}", c or "") or len(set(c)) == 1:
        return False
    for n in (9, 10):
        dv = sum(int(a) * b for a, b in zip(c[:n], range(n + 1, 1, -1))) * 10 % 11
        if int(c[n]) != (0 if dv == 10 else dv):
            return False
    return True


def chave_ok(ch: str) -> bool:
    return chave_valida(ch)


def cst_ok(cst: str) -> bool:
    return bool(re.fullmatch(r"\d{3}", cst or "")) and cst[0] in "012345678" and cst[1:] in CST_TRIB


def g(r: list, n: int) -> str:
    """Campo n do registro, como no Guia Prático (01 = REG)."""
    return r[n - 1] if len(r) >= n else ""


def nfe_propria_com_itens(filhos: list[list[str]]) -> bool:
    """Exceção 2 do C100: na NF-e de emissão própria o C170 só é admitido quando a nota também tem C176, C177, C180
    ou C181 (filhos do C170). Sem C170 a nota está certa."""
    regs = {r[0] for r in filhos}
    return "C170" not in regs or bool(regs & {"C176", "C177", "C180", "C181"})


def documentos(L: list[list[str]]):
    """(índice do C100, [índices dos filhos]) de cada nota do bloco C."""
    atual = None
    for i, r in enumerate(L):
        if r[0] == "C100":
            if atual:
                yield atual
            atual = (i, [])
        elif atual and r[0][:2] == "C1" and PAI.get(r[0]):
            atual[1].append(i)
        elif atual:
            yield atual
            atual = None
    if atual:
        yield atual


# ------------------------------------------------------------------------------------------------ validação
TEXTO = {}   # código -> descrição curta (para o resumo)


class Validador:
    def __init__(self, L: list[list[str]], brutas: list[str] | None = None):
        self.L, self.brutas = L, brutas
        self.oc: list[dict] = []

    def add(self, grav, cod, linha, reg, msg, campo="", valor="", nota=""):
        TEXTO.setdefault(cod, msg)
        self.oc.append(dict(gravidade=grav, codigo=cod, linha=linha, registro=reg, campo=campo,
                            valor=str(valor)[:60], nota=nota, mensagem=msg))

    def executar(self) -> dict:
        if self.brutas is not None:
            for i, ln in enumerate(self.brutas, 1):
                if not (ln.startswith("|") and ln.endswith("|")):
                    self.add(ERRO, "LINHA_FORMATO", i, "", "A linha tem de começar e terminar com \"|\".")
        if not self.L or self.L[0][0] != "0000":
            self.add(ERRO, "SEM_0000", 1, "0000", "O arquivo tem de começar pelo registro 0000.")
            return self.resultado()
        z = self.L[0]
        self.ini, self.fim = data(g(z, 4)), data(g(z, 5))
        self.cnpj, self.uf = g(z, 7), g(z, 9)
        self.ver = g(z, 2)
        self.campos = campos_leiaute(self.ver)
        self._estrutura()
        self._leiaute()
        self._abertura()
        self._cadastros()
        self._documentos()
        self._referencias()
        self._apuracao()
        self._contagens()
        return self.resultado()

    def _leiaute(self):
        """Conferência campo a campo pela tabela do Guia Prático (rules/leiaute_efd.json): tipo numérico, tamanho fixo
        (campos com * no Guia), tamanho máximo dos campos texto, casas decimais e valores válidos. Uma ocorrência por
        registro e campo (com a 1ª linha), para o relatório não virar milhares de linhas iguais."""
        lay = leiaute()
        vistos = {}
        for i, r in enumerate(self.L, 1):
            d = lay.get(r[0])
            if not d:
                continue
            for n, (nome, tipo, tam, fixo, dec) in enumerate(d["campos"][1:], 2):
                v = g(r, n)
                if not v:
                    continue
                prob = None
                if tipo == "N" and not re.fullmatch(r"-?\d+(,\d+)?", v):
                    prob = "campo numérico com caractere que não é número"
                elif tipo == "N" and dec is not None and "," in v and len(v.split(",")[1]) > dec:
                    prob = f"mais de {dec} casas decimais"
                elif fixo and tam and len(v) != tam and not (tipo == "N" and "," in v):
                    prob = f"tem de ter exatamente {tam} posições"
                elif tipo == "C" and tam and len(v) > tam:
                    prob = f"mais de {tam} caracteres"
                elif str(n) in d["validos"] and v not in d["validos"][str(n)]:
                    prob = "valor fora da lista de valores válidos do Guia Prático (" + ", ".join(d["validos"][str(n)][:12]) + ")"
                if prob:
                    k = (r[0], nome)
                    if k in vistos:
                        vistos[k]["qtd"] += 1
                        continue
                    self.add(ERRO, f"LEIAUTE_{r[0]}_{nome}", i, r[0], f"{r[0]} campo {n:02d} ({nome}): {prob}.", nome, v)
                    vistos[k] = self.oc[-1]
                    vistos[k]["qtd"] = 1
        for o in vistos.values():
            if o["qtd"] > 1:
                o["mensagem"] += f" ({o['qtd']} linhas; a 1ª está indicada)"

    def resultado(self) -> dict:
        self.oc.sort(key=lambda o: (o["gravidade"] != ERRO, o["linha"]))
        por = Counter((o["gravidade"], o["codigo"]) for o in self.oc)
        return dict(erros=sum(o["gravidade"] == ERRO for o in self.oc),
                    advertencias=sum(o["gravidade"] == ADV for o in self.oc), linhas=len(self.L),
                    ocorrencias=self.oc,
                    resumo=[dict(gravidade=gv, codigo=c, mensagem=TEXTO.get(c, c), qtd=q) for (gv, c), q in por.most_common()])

    # ------------------------------------------------------------------ estrutura
    def _estrutura(self):
        bloco_atual, vistos = None, []
        nivel: dict[str, int] = {}
        ultimo: dict[int, str] = {}
        conta = defaultdict(set)
        for i, r in enumerate(self.L, 1):
            reg = r[0]
            if not re.fullmatch(r"[0-9A-Z]\d{3}", reg or "") or reg[0] not in BLOCOS:
                self.add(ERRO, "REG_DESCONHECIDO", i, reg, "Registro desconhecido.")
                continue
            b = reg[0]
            if reg != "0000" and b != bloco_atual:
                if reg[1:] != "001":
                    self.add(ERRO, "BLOCO_ABERTURA", i, reg, "O bloco tem de começar pelo registro de abertura (X001).")
                if b in vistos:
                    self.add(ERRO, "BLOCO_ORDEM", i, reg, "Bloco repetido ou fora de ordem (0, B, C, D, E, G, H, K, 1, 9).")
                elif vistos and BLOCOS.index(b) < BLOCOS.index(vistos[-1]):
                    self.add(ERRO, "BLOCO_ORDEM", i, reg, "Bloco repetido ou fora de ordem (0, B, C, D, E, G, H, K, 1, 9).")
                vistos.append(b)
                bloco_atual = b
                nivel, ultimo = {}, {}
            esperado = self.campos.get(reg)
            conta[reg].add(len(r))
            if esperado and len(r) != esperado:
                self.add(ERRO, "CAMPOS_QTD", i, reg, f"Quantidade de campos diferente do leiaute {self.ver or '020'}.", "", len(r))
            pai = PAI.get(reg)
            if pai:
                if pai not in nivel:
                    self.add(ERRO, "HIERARQUIA", i, reg, "Registro filho fora do registro pai.", "", pai)
                else:
                    lv = nivel[pai] + 1
                    ant = ultimo.get(lv)
                    if ant and ant > reg and PAI.get(ant) == pai:
                        self.add(ERRO, "ORDEM_FILHOS", i, reg, "Registros filhos fora da ordem crescente.", "", ant)
                    ultimo[lv] = reg
                    for k in [k for k, v in nivel.items() if v >= lv]:
                        del nivel[k]
                    for k in [k for k in ultimo if k > lv]:
                        del ultimo[k]
                    nivel[reg] = lv
            elif reg[1:] == "001" or reg == "0000":
                nivel, ultimo = {reg: 1}, {}
            for n, v in enumerate(r, 1):
                if v != v.strip():
                    self.add(ERRO, "CAMPO_ESPACO", i, reg, "Campo não pode conter espaços em branco no início nem no final.",
                             f"campo {n:02d}", v[-60:])
            for n in NUMERICOS.get(reg, ()):
                v = g(r, n)
                if v and not re.fullmatch(r"\d+(,\d+)?", v):
                    self.add(ERRO, "FORMATO_NUMERO", i, reg, "Número com formato inválido (vírgula decimal, sem ponto de "
                                                             "milhar e sem sinal).", f"campo {n:02d}", v)
            for n in DATAS.get(reg, ()):
                v = g(r, n)
                if v and data(v) is None:
                    self.add(ERRO, "FORMATO_DATA", i, reg, "Data inválida (formato ddmmaaaa).", f"campo {n:02d}", v)
        for reg, qs in conta.items():
            if len(qs) > 1 and reg not in self.campos:
                self.add(ADV, "CAMPOS_VARIAM", 0, reg, "O mesmo registro aparece com quantidades de campos diferentes.")
        for b in BLOCOS:
            if b not in vistos and b not in "0":
                self.add(ERRO, "BLOCO_FALTANDO", 0, f"{b}001", "Bloco obrigatório ausente (mesmo sem dados, vai X001 e "
                                                               "X990).", "", b)

    def _ind_beneficio(self):
        """Leiaute 021: IND_BENEFICIO (0, 1, 2, 3 ou 9). Obrigatório no E111; no C197, quando o 3º caractere do COD_AJ
        não é 9 (Guia Prático 3.2.5). O valor depende do benefício: o programa não escolhe, só aponta."""
        if (self.ver or "") < "021":
            return
        for i, r in enumerate(self.L, 1):
            n = {"C197": 9, "E111": 5}.get(r[0])
            if not n:
                continue
            v, cod = g(r, n), g(r, 2)
            if v and v not in IND_BENEFICIO:
                self.add(ERRO, "IND_BENEFICIO", i, r[0], "IND_BENEFICIO tem de ser 0, 1, 2, 3 ou 9.", "IND_BENEFICIO", v)
            elif not v and (r[0] == "E111" or cod[2:3] != "9"):
                self.add(ERRO, "IND_BENEFICIO_FALTA", i, r[0], "IND_BENEFICIO obrigatório (leiaute 021): 0 não compõe, "
                         "1 crédito presumido ou outorgado, 2 desconto por antecipação, 3 ampliação do prazo, 9 outra "
                         "repercussão (LC 214/2025, art. 385, V).", "COD_AJ", cod)

    def _abertura(self):
        z = self.L[0]
        if not self.ini or not self.fim:
            return
        if self.ini.day != 1 or self.fim != date(self.ini.year, self.ini.month,
                                                 calendar.monthrange(self.ini.year, self.ini.month)[1]):
            self.add(ERRO, "0000_PERIODO", 1, "0000", "O período tem de ser um mês inteiro.")
        esp = VERSAO_ANO.get(self.ini.year)
        if esp and g(z, 2) != esp:
            self.add(ERRO, "0000_VERSAO", 1, "0000", "Versão do leiaute não é a do ano do período.", "COD_VER", g(z, 2))
        self._ind_beneficio()
        if g(z, 3) not in ("0", "1"):
            self.add(ERRO, "0000_COD_FIN", 1, "0000", "COD_FIN tem de ser 0 ou 1.", "COD_FIN", g(z, 3))
        if self.cnpj and not cnpj_ok(self.cnpj):
            self.add(ERRO, "0000_CNPJ", 1, "0000", "CNPJ do contribuinte com dígito verificador errado.", "CNPJ", self.cnpj)
        if self.uf not in UFS:
            self.add(ERRO, "0000_UF", 1, "0000", "UF inválida.", "UF", self.uf)
        mun = g(z, 11)
        if mun not in municipios() or municipios()[mun][1] != self.uf:
            self.add(ERRO, "0000_COD_MUN", 1, "0000", "Código do município não existe no IBGE ou não é da UF.", "COD_MUN", mun)
        if g(z, 14) not in ("A", "B", "C"):
            self.add(ERRO, "0000_PERFIL", 1, "0000", "Perfil tem de ser A, B ou C.", "IND_PERFIL", g(z, 14))

    # ------------------------------------------------------------------ cadastros
    def _cadastros(self):
        self.part, self.unid, self.item, self.nat, self.inf, self.obs = {}, {}, {}, {}, {}, {}
        alvo = {"0150": self.part, "0190": self.unid, "0200": self.item, "0400": self.nat, "0450": self.inf,
                "0460": self.obs}
        nomes = {"0150": "Participante", "0190": "Unidade", "0200": "Produto", "0400": "Natureza da operação",
                 "0450": "Informação complementar", "0460": "Observação"}
        for i, r in enumerate(self.L, 1):
            reg = r[0]
            if reg in alvo:
                cod = g(r, 2)
                if cod in alvo[reg]:
                    self.add(ERRO, f"{reg}_REPETIDO", i, reg, f"{nomes[reg]} cadastrad{'a' if reg in ('0190', '0400', '0450', '0460') else 'o'} duas vezes.", "código", cod)
                alvo[reg][cod] = dict(linha=i, r=r)
            if reg == "0150":
                cnpj, cpf, pais, mun = g(r, 5), g(r, 6), g(r, 4), g(r, 8)
                if cnpj and cpf:
                    self.add(ERRO, "0150_CNPJ_E_CPF", i, reg, "Participante com CNPJ e CPF ao mesmo tempo.", "COD_PART", g(r, 2))
                if cnpj and not cnpj_ok(cnpj):
                    self.add(ERRO, "0150_CNPJ_DV", i, reg, "CNPJ do participante com dígito verificador errado.", "CNPJ", cnpj)
                if cpf and not cpf_ok(cpf):
                    self.add(ERRO, "0150_CPF_DV", i, reg, "CPF do participante com dígito verificador errado.", "CPF", cpf)
                if pais in ("1058", "01058"):
                    if not cnpj and not cpf:
                        self.add(ERRO, "0150_SEM_DOC", i, reg, "Participante do Brasil sem CNPJ nem CPF.", "COD_PART", g(r, 2))
                    if mun not in municipios():
                        self.add(ERRO, "0150_COD_MUN", i, reg, "Código do município do participante não existe no IBGE.",
                                 "COD_MUN", mun or "(vazio)")
            elif reg == "0200":
                ncm, tipo, cest, barra = g(r, 8), g(r, 7), g(r, 13), g(r, 4)
                if ncm and not re.fullmatch(r"\d{8}|\d{2}", ncm):
                    self.add(ERRO, "0200_NCM", i, reg, "NCM com formato inválido (8 dígitos).", "COD_NCM", ncm)
                if tipo not in {f"{x:02d}" for x in range(11)} | {"99"}:
                    self.add(ERRO, "0200_TIPO", i, reg, "Tipo do item inválido (00 a 10 ou 99).", "TIPO_ITEM", tipo)
                if cest and not re.fullmatch(r"\d{7}", cest):
                    self.add(ERRO, "0200_CEST", i, reg, "CEST com formato inválido (7 dígitos).", "CEST", cest)
                elif cest and not cest_existe(cest, self.ini):
                    self.add(ERRO, "0200_CEST_TABELA", i, reg, "O CEST não existe na tabela de CEST (Convênio ICMS 142/18) "
                             "vigente no período.", "CEST", cest)
                if barra and len(barra) not in (8, 12, 13, 14) or barra and not barra.isdigit():
                    self.add(ERRO, "0200_COD_BARRA", i, reg, "Código de barras tem de ser GTIN-8, 12, 13 ou 14.", "COD_BARRA", barra)

    # ------------------------------------------------------------------ documentos
    def _documentos(self):
        self.uso = defaultdict(set)
        docs, chaves = {}, {}
        self.icms_c190 = dict(deb=0.0, cred=0.0)
        for r in self.L:
            if r[0] == "0200":
                self.uso["0190"].add(g(r, 6))
            elif r[0] == "0220":
                self.uso["0190"].add(g(r, 2))
        for i100, filhos in documentos(self.L):
            c = self.L[i100]
            ln = i100 + 1
            nd = g(c, 8)
            self._c100(c, ln, docs, chaves, nd)
            sit, oper = g(c, 6), g(c, 2)
            g170, g190, nums, digitos, merc = {}, {}, set(), set(), 0.0
            for j in filhos:
                r = self.L[j]
                reg = r[0]
                if reg in MODELOS_FILHO and g(c, 5) in MODELOS_C100 and g(c, 5) not in MODELOS_FILHO[reg]:
                    self.add(ERRO, "FILHO_MODELO", j + 1, reg, "O registro não deve ser informado para o modelo de "
                             "documento do registro pai (C100) (Guia Prático).", "COD_MOD", g(c, 5), nd)
                    continue
                if reg == "C170":
                    self._c170(r, j + 1, c, nd, nums, digitos)
                    k = (g(r, 10).zfill(3), g(r, 11), round(num(g(r, 14)), 2))
                    s = g170.setdefault(k, [0.0] * 4)
                    for x, n in enumerate((13, 15, 16, 18)):
                        s[x] += num(g(r, n))
                    merc += num(g(r, 7))
                elif reg == "C190":
                    k = (g(r, 2).zfill(3), g(r, 3), round(num(g(r, 4)), 2))
                    if k in g190:
                        self.add(ERRO, "C190_REPETIDO", j + 1, reg, "Combinação CST/CFOP/alíquota repetida no C190.", "", "", nd)
                    g190[k] = [num(g(r, n)) for n in (5, 6, 7, 8, 9, 11)]
                    self._cst_cfop(r, j + 1, reg, g(r, 2), g(r, 3), oper, nd)
                    if g(r, 2)[-2:] in ("00", "10", "20", "70") and num(g(r, 4)) <= 0 and sit not in CANC:
                        self.add(ADV, "ALIQ_ICMS_ZERO", j + 1, reg, "CST 00, 10, 20 ou 70 com alíquota do ICMS zerada: "
                                 "a alíquota tem de ser maior que zero (ou o CST é outro).", "ALIQ_ICMS", g(r, 2), nd)
                    if g(r, 2)[-2:] in ("20", "70") and sit in ("00", "01") and num(g(r, 10)) <= 0:
                        self.add(ERRO, "C190_RED_BC", j + 1, reg, "CST 20 ou 70 exige VL_RED_BC maior que zero.", "VL_RED_BC", "", nd)
                    if g(r, 12):
                        self.uso["0460"].add(g(r, 12))
                    if sit not in CANC and not (oper == "1" and sit in SIT_FORA_DEBITOS):
                        self.icms_c190["deb" if oper == "1" else "cred"] += num(g(r, 7))
                elif reg == "C110":
                    self.uso["0450"].add(g(r, 2))
                elif reg == "C113":
                    self.uso["0150"].add(g(r, 4))
                elif reg == "C195":
                    self.uso["0460"].add(g(r, 2))
            if not g170 and sit not in CANC:                # nota sem itens: o CFOP x UF é conferido no resumo
                p = (self.part.get(g(c, 4)) or {}).get("r")
                if p and g(p, 8)[:2] and self.uf in COD_UF:
                    mesma = g(p, 8)[:2] == COD_UF[self.uf]
                    for j in filhos:
                        r = self.L[j]
                        cf = g(r, 3) if r[0] == "C190" else ""
                        if len(cf) == 4 and cf[0] in "1256" and (cf[0] in "15") != mesma:
                            self.add(ADV, "CFOP_UF", j + 1, "C190", "CFOP estadual com participante de outra UF (ou o "
                                     "contrário).", "CFOP", cf, nd)
            if g(c, 3) == "0" and g(c, 5) == "55" and sit not in CANC and not nfe_propria_com_itens(
                    [self.L[j] for j in filhos]):
                for j in filhos:
                    if self.L[j][0] == "C170":
                        self.add(ERRO, "C170_NFE_PROPRIA", j + 1, "C170", "NF-e de emissão própria: só C100 e C190 (e "
                                 "C101, C105, C110, C120, C185, C186, C195, C197); o C170 só vai com C176, C177, C180 ou "
                                 "C181 (Guia Prático, C100, Exceção 2).", "", "", nd)
            if sit in CANC:
                if filhos:
                    self.add(ERRO, "C100_CANCELADA", ln, "C100", "Nota cancelada, denegada ou inutilizada com registros "
                             "filhos (itens, C190 etc.).",
                             "COD_SIT", sit, nd)
                continue
            if not g190 and g(c, 5) in MODELOS_C100 and sit not in ("09", "10"):
                self.add(ERRO, "C100_SEM_C190", ln, "C100", "Nota sem registro C190.", "", "", nd)
            if g190:
                for campo, n, k in (("VL_BC_ICMS", 21, 1), ("VL_ICMS", 22, 2), ("VL_BC_ICMS_ST", 23, 3),
                                    ("VL_ICMS_ST", 24, 4), ("VL_IPI", 25, 5)):
                    tot = sum(v[k] for v in g190.values())
                    if g(c, n) != "" and abs(num(g(c, n)) - tot) > TOL:
                        self.add(ERRO, "C100_SOMA_C190", ln, "C100", "Total do C100 diferente da soma dos C190.", campo,
                                 f"{g(c, n)} x {tot:.2f}", nd)
                opr = sum(v[0] for v in g190.values())
                if abs(num(g(c, 12)) - opr) > TOL and (not self.ini or self.ini.year <= 2026):
                    self.add(ADV, "C100_VL_DOC_C190", ln, "C100", "VL_DOC diferente da soma do VL_OPR dos C190.", "VL_DOC",
                             f"{g(c, 12)} x {opr:.2f}", nd)
            if g170:
                for k, s in g170.items():
                    t = g190.get(k)
                    if t is None:
                        self.add(ERRO, "C190_FALTA", ln, "C190", "Itens (C170) sem o C190 da mesma combinação CST/CFOP/alíquota.",
                                 "", f"{k[0]}/{k[1]}/{k[2]:g}", nd)
                    elif any(abs(a - b) > TOL for a, b in zip((t[1], t[2], t[3], t[4]), s)):
                        self.add(ERRO, "C190_SOMA_C170", ln, "C190", "C190 diferente da soma dos C170 da mesma combinação.",
                                 "", f"{k[0]}/{k[1]}/{k[2]:g}", nd)
                for k in set(g190) - set(g170):
                    self.add(ERRO, "C190_SEM_ITENS", ln, "C190", "C190 sem itens (C170) da mesma combinação.", "",
                             f"{k[0]}/{k[1]}/{k[2]:g}", nd)
                if abs(merc - num(g(c, 16))) > TOL:
                    self.add(ADV, "C100_VL_MERC", ln, "C100", "VL_MERC diferente da soma dos VL_ITEM.", "VL_MERC",
                             f"{g(c, 16)} x {merc:.2f}", nd)
                if len(digitos) > 1:
                    self.add(ERRO, "C170_CFOP_MISTO", ln, "C170", "Itens da mesma nota com CFOP de primeiro dígito diferente.",
                             "CFOP", "/".join(sorted(digitos)), nd)

    def _c100(self, c, ln, docs, chaves, nd):
        oper, emit, part, mod, sit, ser, ch = g(c, 2), g(c, 3), g(c, 4), g(c, 5), g(c, 6), g(c, 7), g(c, 9)
        if oper not in ("0", "1") or emit not in ("0", "1"):
            self.add(ERRO, "C100_IND", ln, "C100", "IND_OPER e IND_EMIT têm de ser 0 ou 1.", "", "", nd)
        if mod not in MODELOS_C100:
            self.add(ERRO, "C100_MODELO", ln, "C100", "Modelo de documento inválido no C100.", "COD_MOD", mod, nd)
        if sit not in SIT:
            self.add(ERRO, "C100_SIT", ln, "C100", "Situação do documento inválida.", "COD_SIT", sit, nd)
        elif sit in ("09", "10") and (self.ver or "") < "021":
            self.add(ERRO, "C100_SIT_2027", ln, "C100", "Situação 09 e 10 (nota de redução de valores) só existe a partir "
                     "do leiaute 021 (2027). Em 2026 essa nota vai com a situação 08.", "COD_SIT", sit, nd)
        elif sit in ("09", "10") and oper != emit:
            self.add(ERRO, "C100_SIT_REDUCAO_IND", ln, "C100", "Nota de redução de valores (situação 09 e 10): emissão "
                     "própria é entrada (IND_OPER 0) e de terceiro é saída (IND_OPER 1) (Guia Prático, C100, Exceção 12).",
                     "IND_OPER", f"{oper}/{emit}", nd)
        elif sit in ("04", "05") and self.ini and self.ini >= date(2023, 1, 1):
            self.add(ERRO, "C100_SIT_DESCONTINUADA", ln, "C100",
                     "Nota denegada (04) ou numeração inutilizada (05) não se escritura desde 01/2023: a situação foi "
                     "descontinuada (Guia Prático, tabela 4.1.2).", "COD_SIT", sit, nd)
        k = (emit, part if emit == "1" else "", mod, ser.lstrip("0"), nd.lstrip("0"), sit in ("06", "07"))
        if k in docs:
            self.add(ERRO, "C100_REPETIDA", ln, "C100", "Nota escriturada duas vezes.", "", f"linha {docs[k]}", nd)
        docs[k] = ln
        if part:
            self.uso["0150"].add(part)
        if sit in CANC:
            if any(g(c, n) for n in (4, 10, 11) + tuple(range(12, 30))):
                self.add(ERRO, "C100_CANCELADA", ln, "C100", "Nota cancelada, denegada ou inutilizada com campos "
                         "preenchidos além de modelo, situação, série, número e chave.", "COD_SIT", sit, nd)
            if sit == "05" and ch:
                self.add(ERRO, "C100_INUTILIZADA_CHAVE", ln, "C100", "Numeração inutilizada não leva chave de acesso: a "
                         "nota nunca existiu (Guia Prático, C100, Exceção 1).", "CHV_NFE", ch, nd)
        elif mod == "65" and part:
            self.add(ERRO, "C100_NFCE_PART", ln, "C100", "NFC-e não leva participante (COD_PART vazio).", "COD_PART", part, nd)
        elif mod == "55" and not part:
            self.add(ERRO, "C100_SEM_PART", ln, "C100", "NF-e sem participante.", "COD_PART", "", nd)
        if mod in ("55", "65") and sit != "05":
            if not chave_ok(ch):
                self.add(ERRO, "C100_CHAVE_DV", ln, "C100", "Chave de acesso inválida (44 posições e dígito verificador)."
                         + (" Nota cancelada também leva a chave, a da nota cancelada na SEFAZ." if sit in ("02", "03")
                            else ""), "CHV_NFE", ch, nd)
            else:
                if ch in chaves:
                    self.add(ERRO, "C100_REPETIDA", ln, "C100", "Nota escriturada duas vezes.", "", f"linha {chaves[ch]}", nd)
                chaves[ch] = ln
                if ch[20:22] != mod or ch[22:25].lstrip("0") != ser.lstrip("0") or ch[25:34].lstrip("0") != nd.lstrip("0"):
                    self.add(ERRO, "C100_CHAVE_DADOS", ln, "C100", "Modelo, série ou número diferente da chave de acesso.",
                             "CHV_NFE", ch, nd)
                if emit == "0" and (ch[6:14] != self.cnpj[:8] or ch[:2] != COD_UF.get(self.uf, ch[:2])):
                    self.add(ERRO, "C100_CHAVE_PROPRIA", ln, "C100", "Nota própria com chave de outro CNPJ ou UF.", "CHV_NFE", ch, nd)
                p = (self.part.get(part) or {}).get("r")
                if emit == "1" and p and g(p, 5) and ch[6:20] != g(p, 5):
                    self.add(ADV, "C100_CHAVE_PART", ln, "C100", "O CNPJ da chave não é o do participante informado.",
                             "COD_PART", part, nd)
        if sit not in CANC:
            dd, de = data(g(c, 10)), data(g(c, 11))
            if dd and self.fim and dd > self.fim:
                self.add(ERRO, "C100_DT_DOC", ln, "C100", "Data do documento depois do fim do período.", "DT_DOC", g(c, 10), nd)
            if de and self.fim and de > self.fim:
                self.add(ERRO, "C100_DT_E_S_FIM", ln, "C100", "Data de entrada/saída depois do fim do período.", "DT_E_S",
                         g(c, 11), nd)
            if dd and de and de < dd:
                self.add(ERRO, "C100_DT_E_S_ANTES", ln, "C100", "Data de entrada/saída antes da data do documento.", "DT_E_S",
                         g(c, 11), nd)
            if oper == "0" and not g(c, 11):
                self.add(ERRO, "C100_DT_E_S_FALTA", ln, "C100", "Nota de entrada sem data de entrada.", "DT_E_S", "", nd)
            if g(c, 13) and g(c, 13) not in ("0", "1", "2", "9"):
                self.add(ERRO, "C100_IND_PGTO", ln, "C100", "IND_PGTO tem de ser 0, 1, 2 ou 9.", "IND_PGTO", g(c, 13), nd)
            if g(c, 17) and g(c, 17) not in ("0", "1", "2", "3", "4", "9"):
                self.add(ERRO, "C100_IND_FRT", ln, "C100", "IND_FRT inválido.", "IND_FRT", g(c, 17), nd)

    def _cst_cfop(self, r, ln, reg, cst, cfop, oper, nd):
        if not cst_ok((cst or "").zfill(3)):
            self.add(ERRO, "CST_INVALIDO", ln, reg, "CST do ICMS inválido (origem + tributação, Tabela B).", "CST_ICMS", cst, nd)
        if not re.fullmatch(r"[1-35-7]\d{3}", cfop or ""):
            self.add(ERRO, "CFOP_INVALIDO", ln, reg, "CFOP inválido.", "CFOP", cfop, nd)
        elif (oper == "0" and cfop[0] not in "123") or (oper == "1" and cfop[0] not in "567"):
            self.add(ERRO, "CFOP_DIRECAO", ln, reg, "CFOP de saída em nota de entrada (ou o contrário).", "CFOP", cfop, nd)

    def _c170(self, r, ln, c, nd, nums, digitos):
        cod, unid, nat, oper = g(r, 3), g(r, 6), g(r, 12), g(c, 2)
        if g(r, 10)[-2:] in ("00", "10", "20", "70") and num(g(r, 14)) <= 0 and g(c, 6) not in CANC:
            self.add(ADV, "ALIQ_ICMS_ZERO", ln, "C170", "CST 00, 10, 20 ou 70 com alíquota do ICMS zerada: a alíquota "
                     "tem de ser maior que zero (ou o CST é outro).", "ALIQ_ICMS", g(r, 10), nd)
        if g(r, 2) in nums:
            self.add(ERRO, "C170_NUM_ITEM", ln, "C170", "Número do item repetido na nota.", "NUM_ITEM", g(r, 2), nd)
        nums.add(g(r, 2))
        if g(r, 11):
            digitos.add(g(r, 11)[0])
        self.uso["0200"].add(cod)
        self.uso["0190"].add(unid)
        if nat:
            self.uso["0400"].add(nat)
        it = (self.item.get(cod) or {}).get("r")
        if it is not None and unid and unid != g(it, 6) and g(it, 7) != "07":
            convs = {g(x, 2) for x in self._filhos_0200(cod) if x[0] == "0220"}
            if unid not in convs:
                self.add(ERRO, "C170_UNID_CONV", ln, "C170", "Unidade do item diferente da do cadastro sem conversão no 0220.",
                         "UNID", f"{unid} x {g(it, 6)}", nd)
        if num(g(r, 5)) <= 0 and g(c, 6) not in ("06", "07", "09", "10"):
            self.add(ERRO, "C170_QTD", ln, "C170", "Quantidade do item tem de ser maior que zero.", "QTD", g(r, 5), nd)
        self._cst_cfop(r, ln, "C170", g(r, 10), g(r, 11), oper, nd)
        cst2 = g(r, 10)[-2:]
        if oper == "1" and cst2 in ("30", "40", "41", "50", "60") and any(num(g(r, n)) for n in (13, 14, 15)):
            self.add(ERRO, "C170_CST_VALORES", ln, "C170", "Na saída com CST 30, 40, 41, 50 ou 60, base, alíquota e ICMS são zero.",
                     "CST_ICMS", g(r, 10), nd)
        p = (self.part.get(g(c, 4)) or {}).get("r")
        cf = g(r, 11)
        if p and g(p, 8)[:2] and len(cf) == 4 and cf[0] in "1256" and self.uf in COD_UF:
            mesma = g(p, 8)[:2] == COD_UF[self.uf]
            if (cf[0] in "15") != mesma:
                self.add(ADV, "CFOP_UF", ln, "C170", "CFOP estadual com participante de outra UF (ou o contrário).", "CFOP", cf, nd)

    def _filhos_0200(self, cod):
        if not hasattr(self, "_f0200"):
            self._f0200 = defaultdict(list)
            atual = None
            for r in self.L:
                if r[0] == "0200":
                    atual = g(r, 2)
                elif r[0] in ("0205", "0206", "0210", "0220", "0221") and atual:
                    self._f0200[atual].append(r)
                else:
                    atual = None
        return self._f0200.get(cod, [])

    def _referencias(self):
        for reg, tab, nome, grav in (("0150", self.part, "Participante", ADV), ("0190", self.unid, "Unidade", ERRO),
                                     ("0200", self.item, "Produto", ERRO), ("0400", self.nat, "Natureza da operação", ERRO),
                                     ("0450", self.inf, "Informação complementar", ERRO), ("0460", self.obs, "Observação", ERRO)):
            a = "a" if reg in ("0190", "0400", "0450", "0460") else "o"
            usados = self.uso[reg]
            for cod in usados - set(tab):
                if cod:
                    self.add(ERRO, f"{reg}_FALTA", 0, reg, f"{nome} usad{a} e não cadastrad{a} no {reg}.", "código", cod)
            if reg == "0200":
                usados = usados | {g(r, 2) for r in self.L if r[0] in ("H010", "K200", "K230", "1105")}
            for cod, d in tab.items():
                if cod not in usados:
                    self.add(grav, f"{reg}_NAO_USADO", d["linha"], reg, f"{nome} cadastrad{a} e não usad{a} no arquivo.", "código", cod)

    # ------------------------------------------------------------------ apuração
    def _apuracao(self):
        idx = [i for i, r in enumerate(self.L) if r[0] == "E110"]
        if not idx:
            return
        i = idx[0]
        e = self.L[i]
        v = {k: num(g(e, k)) for k in range(2, 16)}
        outros = bool({r[0] for r in self.L} & DOCS_ICMS)
        grav = ADV if outros else ERRO
        if abs(v[2] - self.icms_c190["deb"]) > TOL:
            self.add(grav, "E110_DEBITOS", i + 1, "E110", "VL_TOT_DEBITOS diferente do ICMS das saídas nos documentos.",
                     "VL_TOT_DEBITOS", f"{g(e, 2)} x {self.icms_c190['deb']:.2f}")
        if abs(v[6] - self.icms_c190["cred"]) > TOL:
            self.add(grav, "E110_CREDITOS", i + 1, "E110", "VL_TOT_CREDITOS diferente do ICMS das entradas nos documentos.",
                     "VL_TOT_CREDITOS", f"{g(e, 6)} x {self.icms_c190['cred']:.2f}")
        aj = defaultdict(float)
        for r in self.L:
            if r[0] == "E111" and len(g(r, 2)) == 8:
                aj[g(r, 2)[3]] += num(g(r, 4))
        for campo, n, t in (("VL_TOT_AJ_DEBITOS", 4, "0"), ("VL_ESTORNOS_CRED", 5, "1"), ("VL_TOT_AJ_CREDITOS", 8, "2"),
                            ("VL_ESTORNOS_DEB", 9, "3"), ("VL_TOT_DED", 12, "4")):
            if abs(v[n] - aj[t]) > TOL:
                self.add(ERRO, "E110_AJUSTES", i + 1, "E110", "Campo do E110 diferente da soma dos ajustes E111.", campo,
                         f"{g(e, n)} x {aj[t]:.2f}")
        saldo = (v[2] + v[3] + v[4] + v[5]) - (v[6] + v[7] + v[8] + v[9] + v[10])
        for campo, n, certo in (("VL_SLD_APURADO", 11, max(saldo, 0.0)), ("VL_ICMS_RECOLHER", 13, max(max(saldo, 0.0) - v[12], 0.0)),
                                ("VL_SLD_CREDOR_TRANSPORTAR", 14, max(-saldo, 0.0))):
            if abs(v[n] - certo) > TOL:
                self.add(ERRO, "E110_SALDO", i + 1, "E110", "Saldo, ICMS a recolher ou saldo credor fora da fórmula do E110.",
                         campo, f"{g(e, n)} x {certo:.2f}")
        uf = g(self.L[0], 9)
        for n, r in enumerate(self.L, 1):
            if r[0] == "E116" and not cod_rec_ok(uf, g(r, 5)):
                self.add(ERRO, "E116_COD_REC", n, "E116", "Código de receita inválido pela tabela da UF"
                         + (" (em SC: 4 dígitos da receita + 5 da classe de vencimento)." if uf == "SC" else "."),
                         "COD_REC", g(r, 5))
        e116 = sum(num(g(r, 3)) for r in self.L if r[0] == "E116")
        if abs(e116 - (v[13] + v[15])) > TOL:
            self.add(ERRO, "E116_SOMA", i + 1, "E116", "Soma do E116 diferente do ICMS a recolher + débitos especiais.",
                     "VL_OR", f"{e116:.2f} x {v[13] + v[15]:.2f}")

    # ------------------------------------------------------------------ contagens
    def _contagens(self):
        cont = Counter(r[0] for r in self.L)
        bloco = Counter(r[0][0] for r in self.L if r[0])
        for i, r in enumerate(self.L, 1):
            reg = r[0]
            if len(reg) == 4 and reg.endswith("990") and reg != "9990" and g(r, 2) != str(bloco[reg[0]]):
                self.add(ERRO, "CONTAGEM", i, reg, "Contagem de linhas ou de registros errada.", "", g(r, 2))
            elif reg == "9900" and g(r, 3) != str(cont[g(r, 2)]):
                self.add(ERRO, "CONTAGEM", i, reg, "Contagem de linhas ou de registros errada.", g(r, 2), g(r, 3))
            elif reg == "9990" and g(r, 2) != str(bloco["9"]):
                self.add(ERRO, "CONTAGEM", i, reg, "Contagem de linhas ou de registros errada.", "", g(r, 2))
            elif reg == "9999" and g(r, 2) != str(len(self.L)):
                self.add(ERRO, "CONTAGEM", i, reg, "Contagem de linhas ou de registros errada.", "", g(r, 2))
        for reg in set(cont) - {g(r, 2) for r in self.L if r[0] == "9900"}:
            self.add(ERRO, "CONTAGEM", 0, "9900", "Contagem de linhas ou de registros errada.", reg, "sem 9900")


# --------------------------------------------------------------------------------------------- leitura
def decodificar(raw: bytes) -> tuple[str, str]:
    """Texto do arquivo e a codificação lida. Confere o arquivo INTEIRO: um arquivo em ISO-8859-1 com o primeiro
    acento depois do começo não pode ser lido como UTF-8 (o acento virava "?")."""
    try:
        return raw.decode("utf-8"), "utf-8"
    except UnicodeDecodeError:
        return raw.decode("latin-1"), "latin-1"


def _para_latin1(t: str) -> str:
    """Caracteres que não existem no ISO-8859-1 (aspas curvas, travessão, reticências...) viram o equivalente simples."""
    import unicodedata
    out = []
    for ch in t:
        if ord(ch) < 256:
            out.append(ch)
            continue
        troca = {"\u2013": "-", "\u2014": "-", "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
                 "\u2026": "...", "\u20ac": "EUR", "\ufeff": ""}.get(ch)
        if troca is None:
            troca = "".join(c for c in unicodedata.normalize("NFKD", ch) if ord(c) < 256 and not unicodedata.combining(c))
        out.append(troca or "?")
    return "".join(out)


def gravar_sped(path: Path, linhas: list[str], nl: str = "\r\n") -> None:
    """Grava a EFD como o PVA exige: texto ISO-8859-1 (Latin-1), sem BOM, começando pelo |0000|. Um arquivo em
    UTF-8 faz o PVA dizer que "o registro obrigatório 0000 não foi encontrado no formato esperado"."""
    # o PVA recusa campo com espaço no início ou no fim (um texto cortado no limite pode terminar em espaço)
    texto = nl.join(re.sub(r"\s*\|\s*", "|", _para_latin1(ln)) for ln in linhas) + nl
    raw = texto.encode("latin-1", errors="replace")
    if not raw.startswith(b"|0000|"):
        raise ValueError("O arquivo corrigido não começa pelo registro 0000: não foi gravado.")
    path.write_bytes(raw)


def ler(path: Path) -> tuple[list[str], str, str]:
    """Linhas do arquivo até o 9999 (a assinatura digital fica de fora), codificação e fim de linha."""
    texto, enc = decodificar(path.read_bytes())
    nl = "\r\n" if "\r\n" in texto[:20000] else "\n"
    out = []
    for ln in texto.splitlines():
        ln = ln.strip("\ufeff").rstrip()
        if not ln.strip():
            continue
        out.append(ln)
        if ln.startswith("|9999|"):
            break
    return out, enc, nl


def campos(brutas: list[str]) -> list[list[str]]:
    out = []
    for ln in brutas:
        s = ln.strip()
        if s.startswith("|"):
            s = s[1:]
        if s.endswith("|"):
            s = s[:-1]
        out.append(s.split("|"))
    return out


def validar(path: Path) -> dict:
    brutas, _, _ = ler(path)
    return Validador(campos(brutas), brutas).executar()


def validar_linhas(L: list[list[str]]) -> dict:
    return Validador(L).executar()


def comparar(original: dict, corrigido: dict) -> dict:
    """Separa as ocorrências do arquivo corrigido em novas (a correção causou) e as que já estavam no original."""
    def chave(o):
        return (o["gravidade"], o["codigo"], o["registro"], o["campo"], o["nota"])
    antes = Counter(chave(o) for o in original["ocorrencias"])
    novos, ja = [], []
    for o in corrigido["ocorrencias"]:
        k = chave(o)
        if antes[k] > 0:
            antes[k] -= 1
            ja.append(o)
        else:
            novos.append(o)
    return dict(novos=novos, ja_existiam=ja, erros_novos=sum(o["gravidade"] == ERRO for o in novos),
                erros_ja_existiam=sum(o["gravidade"] == ERRO for o in ja))
