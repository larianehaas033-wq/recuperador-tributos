"""Conferência da redução linear da LC 224/2025 lançada na EFD-Contribuições.

Desde 01/04/2026 a venda de produto de alíquota zero alcançado pela LC 224/2025 continua com CST 06, mas paga uma
fração da alíquota do sistema padrão, informada como ajuste de acréscimo em M220 (PIS) e M620 (COFINS) com o código 11
da Tabela 4.3.8 e detalhada por documento em M225/M625 (NT EFD-Contribuições 012/2026).

Teses:
  PISCOF_LC224_PAGO_A_MAIS     ajuste pago sobre produto que a lei deixa fora da redução (Cesta Básica Nacional do
                               Anexo I e produtos do Anexo XV da LC 214/2025, art. 4º, § 8º, III, da LC 224/2025)
  RISCO_LC224_NAO_RECOLHIDO    produto alcançado vendido com CST 06 sem o ajuste correspondente

A conferência é por nota: a base detalhada no M225/M625 de cada chave de acesso é comparada com os itens de CST 06
da mesma nota (XML ou planilha do DF-e). Só conta o que a lei e o documento comprovam juntos:
  - restituição: até o valor dos itens da nota que estão fora da redução pela lei; a sobra sem explicação não entra;
  - risco: itens alcançados sem ajuste; os de regra "CONFERIR" (dependem do Demonstrativo de Gastos Tributários)
    ficam com confiança BAIXA, fora dos totais.
"""
from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

import polars as pl

from ..rules.loader import BaseRegras
from .coerencia import conferir
from .comum import ZERO, Credito, D, linhas, r2

COD_AJ_LC224 = "11"
TOL = Decimal("1.00")  # diferença de base (R$) que se explica por arredondamento ou desconto rateado


def _brl(v) -> str:
    return f"{D(v):,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


class MotorLC224:
    def __init__(self, base: BaseRegras, empresa: dict, ajustes: list[dict], xml_saidas: pl.DataFrame,
                 periodos_contrib: set[str]):
        self.base = base
        self.regimes = empresa.get("regimes") or {}
        self.regime_atual = empresa.get("regime") or ""
        self.ajustes = [a for a in ajustes if a.get("cod_aj") == COD_AJ_LC224 and a.get("ind_aj") == "1"]
        self.xml = xml_saidas
        self.periodos_contrib = periodos_contrib
        cfg = base.reducao_linear or {}
        self.inicio = min((f["inicio"] for f in cfg.get("faixas", [])), default=None)
        self.fundamento = cfg.get("fundamento", "")
        self._conf: dict = {}

    def _regime(self, periodo: str) -> str:
        return self.regimes.get(periodo) or self.regime_atual

    def _classificar(self, ncm: str | None, data: str, desc: str | None):
        """FORA (lei tira da redução), ALCANCADO_SIM, ALCANCADO_CONFERIR ou INDEFINIDO, com a regra que decidiu."""
        k = (ncm, desc)
        if k not in self._conf:
            self._conf[k] = conferir(ncm, desc, self.base)
        cn = self._conf[k]
        if cn.grave or not cn.ncm:
            return "INDEFINIDO", None, cn.alerta or "NCM ausente ou incompatível com a descrição."
        fora = self.base.fora_da_reducao_linear(cn.ncm, desc)
        if fora:
            return "FORA", fora, ""
        regra = self.base.classificar(cn.ncm, data, "ALIQ_ZERO", desc)
        if regra and regra.reducao_linear:
            return f"ALCANCADO_{regra.reducao_linear}", regra, ""
        return "INDEFINIDO", regra, "Produto sem regra de alíquota zero alcançada pela LC 224/2025 na base."

    def executar(self) -> tuple[list[Credito], list[str]]:
        out: list[Credito] = []
        avisos: list[str] = []
        if not self.inicio or not self.xml.height:
            return out, avisos
        vendas = list(self.base.cfops("saida_revenda") | self.base.cfops("saida_producao"))
        itens = self.xml.filter((pl.col("periodo") >= self.inicio[:7]) & pl.col("cfop").is_in(vendas))
        # declarado por (período, tributo, chave)
        decl: dict = defaultdict(lambda: [ZERO, ZERO, ZERO])  # base, valor, alíquota
        sem_chave: dict = defaultdict(lambda: [ZERO, ZERO])
        so_ajuste: dict = defaultdict(lambda: ZERO)
        tem_detalhe: set = set()
        for a in self.ajustes:
            k = (a["periodo"], a["tributo"])
            if a["nivel"] == "AJUSTE":
                so_ajuste[k] += D(a["valor"])
                continue
            tem_detalhe.add(k)
            if a.get("chave"):
                d = decl[(a["periodo"], a["tributo"], a["chave"])]
                d[0] += D(a["vl_bc"])
                d[1] += D(a["valor"])
                d[2] = D(a["aliq"]) or d[2]
            else:
                sem_chave[k][0] += D(a["vl_bc"])
                sem_chave[k][1] += D(a["valor"])

        # itens de CST 06 por (período, tributo, chave)
        grupos: dict = defaultdict(list)
        for row in linhas(itens):
            if self._regime(row["periodo"]) == "SIMPLES_NACIONAL" or row["periodo"] not in self.periodos_contrib:
                continue
            for trib, cst in (("PIS", row.get("cst_pis")), ("COFINS", row.get("cst_cofins"))):
                if cst == "06":
                    grupos[(row["periodo"], trib, row["chave"])].append(row)

        sem_xml = {k for k in decl if k not in grupos}
        if sem_xml:
            avisos.append(f"LC 224/2025: {len({k[2] for k in sem_xml})} notas com ajuste detalhado em M225/M625 não "
                          "têm os produtos importados (XML ou planilha do DF-e); essas notas não foram conferidas.")
        periodos_sem_chave = sorted({k[0] for k in sem_chave} | {k[0] for k in so_ajuste if k not in tem_detalhe})
        if periodos_sem_chave:
            avisos.append("LC 224/2025: em " + ", ".join(periodos_sem_chave) + " o ajuste de M220/M620 (código 11) não "
                          "está detalhado por nota (M225/M625 sem chave de acesso); a conferência por produto não foi "
                          "feita nesses meses.")

        for (per, trib, chave), rows in grupos.items():
            nao_cumul = self._regime(per) not in ("LUCRO_REAL", "MISTO")
            base_decl, valor_decl, aliq_decl = decl.get((per, trib, chave), (ZERO, ZERO, ZERO))
            if per in periodos_sem_chave:
                continue  # ajuste só no total do mês: não dá para conferir nota a nota
            mes_sem_ajuste = (per, trib) not in so_ajuste
            # base de cada item: bruta (valor - desconto) e líquida do ICMS destacado (Tema 69 do STF). A empresa
            # pode declarar qualquer uma das duas; cada conta usa a que não exagera o resultado:
            # restituição com o alcançado pela base bruta, risco com o alcançado pela base líquida.
            soma = defaultdict(lambda: ZERO)
            liq = defaultdict(lambda: ZERO)
            exemplo: dict = {}
            for row in rows:
                desc = row.get("descricao")
                sit, regra, _ = self._classificar(row.get("ncm"), row["data"], desc)
                vl = D(row.get("vl_item")) - D(row.get("vl_desc"))
                soma[sit] += vl
                liq[sit] += max(ZERO, vl - D(row.get("vl_icms")))
                if sit not in exemplo or vl > exemplo[sit][0]:
                    exemplo[sit] = (vl, row, regra)
            alc = soma["ALCANCADO_SIM"] + soma["ALCANCADO_CONFERIR"]
            alc_liq = liq["ALCANCADO_SIM"] + liq["ALCANCADO_CONFERIR"]
            first = rows[0]
            comum = dict(modulo="PIS_COFINS", tributo=trib, periodo=per, data=first["data"], chave=chave,
                         num_doc=first.get("num_doc"), cst_escriturado="06", cst_correto="06",
                         via="ADMINISTRATIVO_FEDERAL")

            # 1) ajuste pago sobre produto fora da redução
            excesso = base_decl - alc
            if base_decl > 0 and excesso > TOL and soma["FORA"] > 0:
                base_rest = min(excesso, soma["FORA"])
                valor = r2(valor_decl * base_rest / base_decl) if base_decl else r2(base_rest * aliq_decl / 100)
                if valor >= Decimal("0.01"):
                    _, row, regra = exemplo["FORA"]
                    resto = excesso - base_rest
                    out.append(Credito(
                        **comum, cod_item=row.get("cod_item"), descricao=row.get("descricao"), ncm=row.get("ncm"),
                        cfop=row.get("cfop"), base_original=r2(base_decl), base_correta=r2(alc),
                        valor_pago=r2(valor_decl), valor_recuperar=valor, natureza="RESTITUICAO",
                        fundamento=f"{self.fundamento} Produto fora da redução: {regra.get('fundamento', '')}",
                        confianca="ALTA", regra_codigo="LC224_FORA",
                        tese="PISCOF_LC224_PAGO_A_MAIS",
                        observacao=(f"Ajuste da LC 224/2025 ({'M225' if trib == 'PIS' else 'M625'}, código 11) sobre "
                                    f"base de R$ {_brl(base_decl)} nesta nota, mas só R$ {_brl(alc)} são de produto "
                                    f"alcançado. R$ {_brl(soma['FORA'])} são de produto que a lei deixa fora da "
                                    f"redução ({regra.get('grupo', '')}; LC 224/2025, art. 4º, § 8º, III). Restituível "
                                    f"o ajuste proporcional a R$ {_brl(base_rest)}."
                                    + (f" Sobram R$ {_brl(resto)} de base declarada sem produto que a explique: "
                                       "não entram no valor." if resto > TOL else "")),
                    ))

            # 2) produto alcançado sem o ajuste
            falta = alc_liq - base_decl
            if falta > TOL:
                falta_sim = min(falta, liq["ALCANCADO_SIM"])
                falta_conf = falta - falta_sim
                for parte, sit, conf in ((falta_sim, "ALCANCADO_SIM", "ALTA"),
                                         (falta_conf, "ALCANCADO_CONFERIR", "BAIXA")):
                    if parte <= TOL or sit not in exemplo:
                        continue
                    _, row, regra = exemplo[sit]
                    aliq = self.base.aliquota_residual(regra, row.get("ncm"), row["data"], trib, not nao_cumul,
                                                       row.get("descricao"))
                    if aliq is None:
                        continue
                    valor = r2(parte * aliq / 100)
                    if valor < Decimal("0.01"):
                        continue
                    aliq_txt = f"{aliq.normalize():f}".replace(".", ",")
                    out.append(Credito(
                        **comum, cod_item=row.get("cod_item"), descricao=row.get("descricao"), ncm=row.get("ncm"),
                        cfop=row.get("cfop"), base_original=r2(base_decl), base_correta=r2(alc_liq),
                        valor_pago=r2(valor_decl), valor_recuperar=valor, natureza="RISCO",
                        fundamento=f"{self.fundamento} {regra.fundamento}", confianca=conf,
                        regra_codigo=regra.codigo, tese="RISCO_LC224_NAO_RECOLHIDO",
                        observacao=(f"Venda com CST 06 de produto alcançado pela LC 224/2025 ({regra.grupo}) sem o "
                                    f"ajuste correspondente: base de R$ {_brl(parte)} sem os {aliq_txt}% de {trib} "
                                    f"({'M220/M225' if trib == 'PIS' else 'M620/M625'}, código 11)."
                                    + (" Conferir: esta alíquota zero não é citada expressamente pela LC 224/2025 e "
                                       "só é alcançada se constar do Demonstrativo de Gastos Tributários de 2026."
                                       if conf == "BAIXA" else "")
                                    + (" Não há ajuste da LC 224/2025 neste mês." if mes_sem_ajuste
                                       else "")),
                    ))
        return out, avisos
