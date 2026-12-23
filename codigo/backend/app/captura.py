"""Captura das NFC-e e NF-e dos clientes de SC pelos web services de download da SEF/SC para contabilistas.

Boletins Técnicos SC-2026/001 e 003 (NFC-e, NfceDownload.nfceDownloadContab) e SC-2026-003 v2.02 (NF-e,
NfeDownload.nfeDownloadContab):
- o requisitante é o contador, pelo e-CPF A1 (ou e-CNPJ do escritório com o CPF dele), vinculado no SAT ao cliente;
- por cliente, lotes de até 50 documentos em ordem de NSU; com 50, pede o próximo na hora; com menos de 50 (ou 117,
  nenhum documento), espera 12 horas; 110 (reprocessamento), espera 1 hora;
- consumo indevido (mesma consulta mais de 3 vezes, ou antes das 12 horas) dá 657 e bloqueio de 1 a 12 horas;
- ficam disponíveis o mês atual e os dois anteriores; a nota chega com até 1 dia de atraso (NF-e: 24 horas).

O certificado fica no Windows do servidor (repositório de certificados do usuário que abre o programa): o programa
não guarda arquivo nem senha. A chamada vai pelo PowerShell do Windows, que faz a autenticação mútua com o
certificado. O envelope SOAP é montado pelo WSDL do próprio serviço, lido do servidor da SEF/SC.

Cada documento baixado é gravado como XML em DATA_DIR/captura/<cnpj>/<serviço>/<aaaamm>/ e importado como se fosse
um XML escolhido na tela. Os arquivos saem depois de 3 meses; o que foi importado fica no banco.
"""
from __future__ import annotations

import base64
import gzip
import json
import re
import subprocess
import sys
import tempfile
import threading
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

from . import config

SERVICOS = {
    "nfce": dict(nome="NFC-e", url="https://dfe.sat.sef.sc.gov.br/nfce/ws/distribuicao/DistribuicaoNfceDownload.asmx",
                 ns="http://www.satnfce.sef.sc.gov.br/ws/distribuicao-v1", raiz="distNFCeSC", versao="1.00",
                 metodo="nfceDownloadContab"),
    "nfe": dict(nome="NF-e", url="https://satnfe.sef.sc.gov.br/ws/distribuicao/nfedownloadV2.asmx",
                ns="http://www.satnfe.sef.sc.gov.br/ws/distribuicao-v2", raiz="distNFeSC", versao="2.00",
                metodo="nfeDownloadContab"),
}
ESPERA_FIM = timedelta(hours=12)       # 117, ou 118 com menos de 50: sincronismo completo
ESPERA_REPROC = timedelta(hours=1)     # 110
ESPERA_BLOQUEIO = timedelta(hours=12)  # 657 (mínimo 1 hora; 12 no caso de sincronismo completo: vale o maior)
ESPERA_ERRO = timedelta(hours=12)      # outras rejeições: não insiste no mesmo dia
LOTE = 50
MAX_LOTES = 400                        # por cliente e serviço numa rodada (20 mil documentos)
MESES_GUARDA = 3
SOAP12 = "http://www.w3.org/2003/05/soap-envelope"
_trava = threading.RLock()


class ErroTransporte(Exception):
    pass


# --------------------------------------------------------------------------------------------- estado
def _arq() -> Path:
    return config.data_dir() / "captura.json"


def ler_estado() -> dict:
    try:
        d = json.loads(_arq().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        d = {}
    d.setdefault("ligada", False)
    d.setdefault("cpf", "")
    d.setdefault("empresas", [])      # CNPJs (14) dos clientes a capturar
    d.setdefault("servicos", ["nfce", "nfe"])
    d.setdefault("controle", {})      # "<cnpj>|<serviço>" -> ult_nsu, proxima, cstat, motivo, quando, docs
    d.setdefault("historico", [])
    return d


def gravar_estado(d: dict) -> None:
    p = _arq()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


def configurar(ligada: bool | None = None, cpf: str | None = None, empresas: list | None = None) -> dict:
    with _trava:
        d = ler_estado()
        if cpf is not None:
            c = re.sub(r"\D", "", cpf)
            if c and len(c) != 11:
                raise ValueError("Informe o CPF do contador com 11 dígitos.")
            d["cpf"] = c
        if empresas is not None:
            d["empresas"] = sorted({re.sub(r"[^0-9A-Za-z]", "", e).upper() for e in empresas if e})
        if ligada is not None:
            if ligada and not d["cpf"]:
                raise ValueError("Informe o CPF do contador antes de ligar a captura.")
            d["ligada"] = bool(ligada)
        gravar_estado(d)
        return d


# --------------------------------------------------------------------------------------------- mensagens
def montar_pedido(servico: str, cnpj: str, ult_nsu: str) -> str:
    s = SERVICOS[servico]
    return (f'<{s["raiz"]} versao="{s["versao"]}" xmlns="{s["ns"]}"><tpAmb>1</tpAmb>'
            f'<verAplic>FiscalTekHaas {config.VERSION}</verAplic><cUF>42</cUF><CNPJ>{cnpj}</CNPJ>'
            f'<solRel><indXML>1</indXML><indAtor>3</indAtor><ultNuNSU>{int(ult_nsu or 0)}</ultNuNSU></solRel>'
            f'</{s["raiz"]}>')


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def ler_wsdl(texto: str, metodo: str) -> dict:
    """Do WSDL: namespace do serviço, SOAPAction e o elemento que leva a mensagem (nome e se é texto ou XML)."""
    raiz = ET.fromstring(texto.encode("utf-8") if isinstance(texto, str) else texto)
    tns = raiz.get("targetNamespace", "")
    acao = ""
    for op in raiz.iter():
        if _local(op.tag) == "operation" and op.get("name") == metodo:
            for f in op:
                if _local(f.tag) == "operation" and f.get("soapAction") is not None:
                    acao = f.get("soapAction")
    filho, texto_simples = "", False
    for el in raiz.iter():
        if _local(el.tag) == "element" and el.get("name") == metodo:
            for sub in el.iter():
                if sub is not el and _local(sub.tag) == "element" and sub.get("name"):
                    filho = sub.get("name")
                    texto_simples = (sub.get("type") or "").split(":")[-1] == "string"
                    break
            break
    if not tns or not filho:
        raise ErroTransporte("O WSDL da SEF/SC não tem a operação esperada (" + metodo + ").")
    return dict(tns=tns, acao=acao or f"{tns.rstrip('/')}/{metodo}", filho=filho, texto=texto_simples)


def envelope(w: dict, metodo: str, msg: str) -> str:
    corpo = (msg.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;") if w["texto"] else msg)
    return (f'<?xml version="1.0" encoding="utf-8"?><soap12:Envelope xmlns:soap12="{SOAP12}"><soap12:Body>'
            f'<{metodo} xmlns="{w["tns"]}"><{w["filho"]}>{corpo}</{w["filho"]}></{metodo}>'
            f'</soap12:Body></soap12:Envelope>')


def ler_retorno(texto: str) -> dict:
    """Retorno do serviço (dentro do SOAP, como XML ou como texto): cStat, xMotivo, ultNuNSURet e os documentos."""
    raiz = ET.fromstring(texto.encode("utf-8") if isinstance(texto, str) else texto)
    ret = next((e for e in raiz.iter() if _local(e.tag) in ("retDistNFCeSC", "retDistNFeSC")), None)
    if ret is None:                                   # veio como texto dentro do elemento de resposta
        txt = next((e.text for e in raiz.iter() if e.text and "retDist" in e.text), None)
        falha = next((e.text for e in raiz.iter() if _local(e.tag) in ("Text", "faultstring") and e.text), None)
        if not txt:
            raise ErroTransporte("Resposta sem retorno da distribuição" + (f": {falha}" if falha else "."))
        ret = ET.fromstring(txt.encode("utf-8"))

    def v(nome):
        e = next((x for x in ret.iter() if _local(x.tag) == nome), None)
        return (e.text or "").strip() if e is not None else ""

    docs = []
    comp = v("loteDistComp")
    if comp:
        bruto = gzip.decompress(base64.b64decode(comp)).decode("utf-8")
        # o XML de cada documento é guardado como veio (assinado), sem passar pelo ElementTree, que trocaria os prefixos
        for m in re.finditer(r"<(distNF(?:Ce|e)SC)\b([^>]*?)(/>|>(.*?)</\1>)", bruto, re.S):
            atr = dict(re.findall(r'(\w+)="([^"]*)"', m.group(2)))
            docs.append(dict(nsu=atr.get("NSU", ""), chave=atr.get("chAcesso", ""),
                             xml=(m.group(4) or "").strip().encode("utf-8")))
    return dict(cstat=v("cStat"), motivo=v("xMotivo"), ult_nsu=v("ultNuNSURet"), qtd=int(v("qtDfeRet") or len(docs)),
                docs=docs)


# --------------------------------------------------------------------------------------------- transporte
_PS = r"""
param([string]$url, [string]$cpf, [string]$entrada, [string]$saida, [string]$acao)
$ErrorActionPreference = 'Stop'
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
$c = @(Get-ChildItem Cert:\CurrentUser\My, Cert:\LocalMachine\My -ErrorAction SilentlyContinue |
  Where-Object { $_.HasPrivateKey -and $_.NotAfter -gt (Get-Date) -and $_.Subject -match (':' + $cpf + '(,|$|\s)') } |
  Sort-Object NotAfter -Descending) | Select-Object -First 1
if (-not $c) { exit 3 }
try {
  if ($entrada) {
    $corpo = [IO.File]::ReadAllBytes($entrada)
    $r = Invoke-WebRequest -Uri $url -Method Post -Certificate $c -UseBasicParsing -TimeoutSec 180 -Body $corpo `
      -ContentType ('application/soap+xml; charset=utf-8; action="' + $acao + '"')
  } else {
    $r = Invoke-WebRequest -Uri ($url + '?WSDL') -Certificate $c -UseBasicParsing -TimeoutSec 60
  }
  [IO.File]::WriteAllText($saida, $r.Content, [Text.Encoding]::UTF8)
} catch {
  $resp = $_.Exception.Response
  if ($resp) {
    $leitor = New-Object IO.StreamReader($resp.GetResponseStream())
    [IO.File]::WriteAllText($saida, $leitor.ReadToEnd(), [Text.Encoding]::UTF8)
    exit 2
  }
  [IO.File]::WriteAllText($saida, $_.Exception.Message, [Text.Encoding]::UTF8)
  exit 4
}
"""


def transporte_windows(url: str, cpf: str, corpo: str | None = None, acao: str = "") -> str:
    """POST (ou leitura do WSDL, sem corpo) com o certificado do Windows. Só no Windows do servidor."""
    if not sys.platform.startswith("win"):
        raise ErroTransporte("A captura só roda no Windows do servidor, onde o certificado está instalado.")
    with tempfile.TemporaryDirectory() as td:
        ps, ent, sai = Path(td) / "c.ps1", Path(td) / "e.xml", Path(td) / "s.xml"
        ps.write_text(_PS, encoding="utf-8-sig")
        if corpo is not None:
            ent.write_bytes(corpo.encode("utf-8"))
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File",
                            str(ps), "-url", url, "-cpf", cpf, "-entrada", str(ent) if corpo is not None else "",
                            "-saida", str(sai), "-acao", acao],
                           capture_output=True, timeout=240, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        texto = sai.read_text(encoding="utf-8-sig") if sai.exists() else ""
        if r.returncode == 3:
            raise ErroTransporte(f"Certificado do CPF {cpf} não encontrado (ou vencido) no Windows deste computador. "
                                 "Instale o arquivo .pfx do e-CPF A1 no usuário que abre o programa.")
        if r.returncode == 4 or (r.returncode not in (0, 2)):
            raise ErroTransporte("Falha na conexão com a SEF/SC: " + (texto or r.stderr.decode("utf-8", "ignore"))[:300])
        return texto


# --------------------------------------------------------------------------------------------- captura
def _wsdl(servico: str, cpf: str, transporte) -> dict:
    s = SERVICOS[servico]
    cache = config.data_dir() / f"captura_wsdl_{servico}.xml"
    texto = ""
    if cache.exists() and time.time() - cache.stat().st_mtime < 7 * 86400:
        texto = cache.read_text(encoding="utf-8")
    if not texto:
        texto = transporte(s["url"], cpf, None, "")
        cache.write_text(texto, encoding="utf-8")
    try:
        return ler_wsdl(texto, s["metodo"])
    except ET.ParseError as e:
        cache.unlink(missing_ok=True)
        raise ErroTransporte("O WSDL da SEF/SC não veio como XML: " + texto[:200]) from e


def _pasta(cnpj: str, servico: str, quando: datetime) -> Path:
    p = config.data_dir() / "captura" / cnpj / servico / quando.strftime("%Y%m")
    p.mkdir(parents=True, exist_ok=True)
    return p


def capturar(cnpj: str, servico: str, cpf: str, transporte=None, importar=None, agora: datetime | None = None) -> dict:
    """Uma rodada para um cliente e um serviço, respeitando as esperas do Boletim Técnico."""
    transporte = transporte or transporte_windows
    agora = agora or datetime.now()
    with _trava:
        d = ler_estado()
        k = f"{cnpj}|{servico}"
        ctl = d["controle"].setdefault(k, dict(ult_nsu="0", proxima="", docs=0))
        if ctl.get("proxima") and datetime.fromisoformat(ctl["proxima"]) > agora:
            return dict(ctl, pulado=True)
    s = SERVICOS[servico]
    novos, ult, lotes, mesmo = 0, str(ctl.get("ult_nsu") or "0"), 0, 0
    res = dict(cstat="", motivo="")
    baixados: list[Path] = []
    try:
        w = _wsdl(servico, cpf, transporte)
        while lotes < MAX_LOTES:
            pedido = montar_pedido(servico, cnpj, ult)
            res = ler_retorno(transporte(s["url"], cpf, envelope(w, s["metodo"], pedido), w["acao"]))
            lotes += 1
            arquivos = []
            if res["docs"]:
                pasta = _pasta(cnpj, servico, agora)
                for doc in res["docs"]:
                    if not doc["xml"]:
                        continue
                    nome = f"{doc['nsu'].zfill(15)}_{doc['chave'] or 'evento'}.xml"
                    (pasta / nome).write_bytes(doc["xml"])
                    arquivos.append(pasta / nome)
                novos += len(arquivos)
                baixados += arquivos
            proximo = res["ult_nsu"] or ult
            mesmo = mesmo + 1 if proximo == ult else 0
            ult = proximo
            if res["cstat"] == "118" and res["qtd"] >= LOTE and mesmo == 0:
                continue                              # lote cheio: pede o próximo na hora
            break
        espera = {"117": ESPERA_FIM, "118": ESPERA_FIM, "110": ESPERA_REPROC, "657": ESPERA_BLOQUEIO}.get(res["cstat"],
                                                                                                           ESPERA_ERRO)
    except ErroTransporte as e:
        res, espera = dict(cstat="", motivo=str(e)), ESPERA_ERRO
    except Exception as e:  # noqa: BLE001 — a captura não pode derrubar o programa
        res, espera = dict(cstat="", motivo=f"Erro: {e}"), ESPERA_ERRO
    if importar and baixados:                         # uma importação por rodada (não uma por lote de 50)
        try:
            importar(baixados, f"Captura SEF/SC {s['nome']} {agora:%d/%m/%Y %H:%M}")
        except Exception as e:  # noqa: BLE001
            res = dict(res, motivo=f"Baixados {len(baixados)}, mas a importação falhou: {e}")
    with _trava:
        d = ler_estado()
        ctl = d["controle"].setdefault(k, dict(ult_nsu="0", proxima="", docs=0))
        ctl.update(ult_nsu=ult, proxima=(agora + espera).isoformat(timespec="minutes"), cstat=res.get("cstat", ""),
                   motivo=res.get("motivo", ""), quando=agora.isoformat(timespec="minutes"),
                   docs=int(ctl.get("docs") or 0) + novos, ultimos=novos)
        d["historico"] = ([dict(cnpj=cnpj, servico=servico, quando=ctl["quando"], cstat=ctl["cstat"],
                                motivo=ctl["motivo"], docs=novos)] + d["historico"])[:200]
        gravar_estado(d)
        return dict(ctl)


def limpar(agora: datetime | None = None) -> int:
    """Apaga os XMLs capturados com mais de 3 meses (o que foi importado continua no banco)."""
    agora = agora or datetime.now()
    n_mes = agora.year * 12 + agora.month - 1 - (MESES_GUARDA - 1)     # mês atual e os dois anteriores
    limite = f"{n_mes // 12:04d}{n_mes % 12 + 1:02d}"
    base = config.data_dir() / "captura"
    n = 0
    for mes in base.glob("*/*/*") if base.exists() else []:
        if mes.is_dir() and mes.name.isdigit() and mes.name < limite:
            for f in mes.glob("*.xml"):
                f.unlink()
                n += 1
            try:
                mes.rmdir()
            except OSError:
                pass
    return n


def rodar(transporte=None, importar=None, agora: datetime | None = None) -> list[dict]:
    """Todos os clientes e serviços que já passaram da espera."""
    d = ler_estado()
    if not d["ligada"] or not d["cpf"]:
        return []
    out = []
    for cnpj in d["empresas"]:
        for servico in d["servicos"]:
            r = capturar(cnpj, servico, d["cpf"], transporte, importar, agora)
            out.append(dict(r, cnpj=cnpj, servico=servico))
    limpar(agora)
    return out


def _importar_padrao(arquivos: list[Path], rotulo: str) -> None:
    from .importador import importar_xmls
    importar_xmls(arquivos, rotulo=rotulo)


def laco() -> None:
    """No servidor: confere a cada 30 minutos quem já pode ser consultado de novo."""
    while True:
        try:
            rodar(importar=_importar_padrao)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1800)


def resumo() -> dict:
    d = ler_estado()
    linhas = []
    for cnpj in d["empresas"]:
        for servico in d["servicos"]:
            c = d["controle"].get(f"{cnpj}|{servico}", {})
            linhas.append(dict(cnpj=cnpj, servico=SERVICOS[servico]["nome"], ult_nsu=c.get("ult_nsu", "0"),
                               quando=c.get("quando", ""), proxima=c.get("proxima", ""), cstat=c.get("cstat", ""),
                               motivo=c.get("motivo", ""), docs=c.get("docs", 0), ultimos=c.get("ultimos", 0)))
    return dict(ligada=d["ligada"], cpf=d["cpf"], empresas=d["empresas"], linhas=linhas,
                windows=sys.platform.startswith("win"))
