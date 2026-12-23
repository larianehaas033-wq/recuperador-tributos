"""Pasta de cópias: o que chega pelo programa e o que ele gera, em pastas por cliente e mês.

    Fiscal TekHaas - Arquivos/
        NOME DO CLIENTE - CNPJ/
            2026-11/
                Recebidos/     SPED, XMLs e planilhas importados
                Gerados/       TXT corrigido e relatórios em Excel
        Sem cliente identificado/

- Fica na pasta do usuário do Windows, fora de Documentos: o OneDrive costuma levar Documentos para a nuvem.
- Ligada sozinha no servidor (modo rede); nos outros computadores só se o administrador ligar.
- Tem limite de tempo e de tamanho, e só apaga o que o próprio programa copiou: o que a pessoa puser ali fica.
- O banco, as senhas e as configurações nunca entram aqui.
- Uma falha na cópia nunca atrapalha a importação nem a validação.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import threading
import zipfile
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, db

NOME_PASTA = "Fiscal TekHaas - Arquivos"
RECEBIDOS, GERADOS = "Recebidos", "Gerados"
SEM_CLIENTE = "Sem cliente identificado"
MESES_GUARDADOS = 6
LIMITE_BYTES = 5 * 1024 ** 3
LIVRE_MINIMO = 2 * 1024 ** 3        # não copia se for deixar o disco do servidor quase cheio
DIAS_RETROATIVOS = 60
XMLS_SOLTOS = 20                    # acima disso, os XMLs avulsos vão num .zip só
CHAVES_LIDAS = 3000                 # chaves de nota olhadas por arquivo para achar o cliente e o mês
EXTENSOES = {".txt", ".xml", ".zip", ".xlsx", ".xlsm", ".xls", ".csv"}

REGISTRO = config.DATA_DIR / "copias.json"
_trava = threading.RLock()
_CHAVE = re.compile(rb"(?<![0-9A-Za-z])(\d{6}[0-9A-Z]{12}\d{26})(?![0-9A-Za-z])")
_CHAVE_XML = re.compile(rb"Id\s*=\s*[\"']NFe(\d{6}[0-9A-Z]{12}\d{26})[\"']|<chNFe>(\d{6}[0-9A-Z]{12}\d{26})<")


# ------------------------------------------------------------------------- configuração e registro do que foi copiado
def pasta() -> Path:
    return Path(os.environ.get("RECUPERADOR_COPIAS") or Path.home() / NOME_PASTA)


def ligada() -> bool:
    from .updater import configuracoes
    cfg = configuracoes()
    escolha = cfg.get("copias_ligadas")
    return bool(cfg.get("modo_rede")) if escolha is None else bool(escolha)


def _ler_registro() -> dict:
    try:
        d = json.loads(REGISTRO.read_text(encoding="utf-8"))
        return d if isinstance(d.get("arquivos"), dict) else {"arquivos": {}}
    except (OSError, ValueError, AttributeError):
        return {"arquivos": {}}


def _gravar_registro(reg: dict) -> None:
    tmp = REGISTRO.with_suffix(".tmp")
    tmp.write_text(json.dumps(reg, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, REGISTRO)


def estado() -> dict:
    with _trava:
        reg = _ler_registro()
    base = pasta()
    qtd = tam = 0
    ultimo = None
    for rel, a in reg["arquivos"].items():
        try:
            tam += (base / rel).stat().st_size
        except OSError:
            continue
        qtd += 1
        ultimo = max(ultimo or "", a["em"])
    return dict(ligada=ligada(), pasta=str(base), existe=base.is_dir(), arquivos=qtd, bytes=tam, ultimo=ultimo,
                erro=reg.get("erro"), meses=MESES_GUARDADOS, limite_gb=LIMITE_BYTES // 1024 ** 3)


# ------------------------------------------------------------------------- de quem é e de que mês é o arquivo
# o banco só é consultado depois de ler o arquivo: ele atende uma pessoa por vez, e a leitura pode demorar
def _empresas() -> dict[str, tuple[str, str]]:
    with db.tx() as con:
        return {r["raiz_cnpj"]: (r["cnpj"], r["nome"] or "") for r in con.execute("SELECT raiz_cnpj, cnpj, nome FROM empresas")}


def _do_sped(path: Path) -> tuple[str, str, str] | None:
    """(cnpj, nome, AAAA-MM) pelo registro 0000."""
    with path.open("rb") as fh:
        f = fh.readline(2000).decode("latin-1").strip().split("|")
    if len(f) < 10 or f[1] != "0000":
        return None
    data = re.compile(r"\d{8}$")
    if data.match(f[4]) and data.match(f[5]):
        ini, nome, cnpj = f[4], f[6], f[7]                 # EFD ICMS/IPI
    elif data.match(f[6]) and data.match(f[7]):
        ini, nome, cnpj = f[6], f[8], f[9]                 # EFD-Contribuições
    else:
        return None
    cnpj = re.sub(r"[^0-9A-Z]", "", cnpj.upper())
    if len(cnpj) != 14:
        return None
    return (*(_empresas().get(cnpj[:8]) or (cnpj, nome)), f"{ini[4:]}-{ini[2:4]}")


def _chave_do_xml(dados: bytes) -> str | None:
    m = _CHAVE_XML.search(dados)
    return (m[1] or m[2]).decode() if m else None


def _chaves(path: Path) -> list[str]:
    """Chaves de acesso que aparecem no arquivo (XML, .zip de XMLs, planilha ou texto)."""
    ext = path.suffix.lower()
    achadas: dict[str, None] = {}
    if ext == ".xml":
        ch = _chave_do_xml(path.read_bytes())
        return [ch] if ch else []
    if ext in (".zip", ".xlsx", ".xlsm"):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                nome = info.filename.lower()
                if ext == ".zip":
                    if nome.endswith(".xml") and (ch := _chave_do_xml(z.read(info))):
                        achadas[ch] = None
                elif nome.startswith(("xl/sharedstrings", "xl/worksheets/")) and nome.endswith(".xml"):
                    achadas.update((c.decode(), None) for c in _CHAVE.findall(z.read(info)))
                if len(achadas) >= CHAVES_LIDAS:
                    break
    else:
        achadas.update((c.decode(), None) for c in _CHAVE.findall(path.read_bytes()))
    return list(achadas)[:CHAVES_LIDAS]


def _das_chaves(chaves: list[str]) -> tuple[str, str, str] | None:
    """Cliente e mês mais frequentes: pela nota já importada ou, se ela não está no programa, pelo emitente da chave."""
    conta: Counter = Counter()
    if not chaves:
        return None
    empresas = _empresas()
    for i in range(0, len(chaves), 500):
        bloco = chaves[i:i + 500]
        with db.tx() as con:
            no_banco = {r["chave"]: (r["cnpj"], r["nome"] or "", r["periodo"]) for r in con.execute(
                "SELECT n.chave, n.periodo, e.cnpj, e.nome FROM notas_fiscais n JOIN empresas e ON e.id=n.empresa_id "
                f"WHERE n.origem='XML' AND n.chave IN ({','.join('?' * len(bloco))})", bloco)}
        for ch in bloco:
            if ch in no_banco and no_banco[ch][2]:
                conta[no_banco[ch]] += 1
            elif emp := empresas.get(ch[6:14]):
                conta[(*emp, f"20{ch[2:4]}-{ch[4:6]}")] += 1
    return conta.most_common(1)[0][0] if conta else None


def _destino(path: Path) -> tuple[str, str, str] | None:
    try:
        if path.suffix.lower() == ".txt" and (d := _do_sped(path)):
            return d
        return _das_chaves(_chaves(path))
    except (OSError, zipfile.BadZipFile, RuntimeError, NotImplementedError):    # zip com defeito ou com senha
        return None


# ------------------------------------------------------------------------- gravação
def _limpo(nome: str, tamanho: int) -> str:
    """Nome aceito pelo Windows."""
    nome = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", nome)
    return re.sub(r"\s+", " ", nome)[:tamanho].strip(" .") or "arquivo"


def _pasta_do(destino: tuple[str, str, str] | None, quando: datetime) -> Path:
    base = pasta()
    if not destino:
        return base / SEM_CLIENTE / f"{quando:%Y-%m}"
    cnpj, nome, periodo = destino
    # o nome do cliente pode mudar (planilha primeiro, SPED depois): vale a pasta que já existe para o CNPJ
    ja = sorted(p for p in base.glob(f"* - {cnpj}") if p.is_dir()) if base.is_dir() else []
    return (ja[0] if ja else base / f"{_limpo(nome or 'Cliente', 40)} - {cnpj}") / periodo


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while b := fh.read(1024 * 1024):
            h.update(b)
    return h.hexdigest()


def _copiar(origem: Path, destino: tuple[str, str, str] | None, grupo: str, reg: dict, quando: datetime,
            nome: str | None = None) -> None:
    dir_ = _pasta_do(destino, quando) / grupo
    nome = nome or origem.name
    # "X_validado_validado (1)_validado.txt" vira "X_validado.txt"; nome comprido perde o meio, nunca o final
    stem = re.sub(r"(?:_validado(?:\s*\(\d+\))?)+(?=_valida(?:do|cao)$)", "", Path(nome).stem) if grupo == GERADOS else Path(nome).stem
    stem = _limpo(stem, 250)
    nome = (stem if len(stem) <= 90 else f"{stem[:60].rstrip(' .')}...{stem[-27:]}") + Path(nome).suffix
    alvo, h, base = dir_ / nome, _sha(origem), pasta()
    em = f"{quando:%Y-%m-%dT%H:%M:%S}"

    # o mesmo arquivo de novo: nada a copiar, só renova a data
    rel_dir = dir_.relative_to(base).as_posix() + "/"
    for rel, a in reg["arquivos"].items():
        if a["h"] == h and rel.startswith(rel_dir) and Path(rel).suffix == alvo.suffix and (base / rel).is_file():
            if grupo == RECEBIDOS or rel == rel_dir + nome:
                a["em"] = max(a["em"], em)
                return
    if shutil.disk_usage(_existente(base)).free - origem.stat().st_size < LIVRE_MINIMO:
        raise OSError("Pouco espaço livre no disco do servidor: a cópia foi pulada.")
    dir_.mkdir(parents=True, exist_ok=True)
    datado = alvo.with_name(f"{alvo.stem} ({quando:%Y-%m-%d %Hh%Mm%S}){alvo.suffix}")
    # recebido com o mesmo nome e outro conteúdo fica ao lado; gerado de novo troca o anterior. O que não é do
    # programa (a pessoa pôs ali) nunca é trocado.
    if alvo.exists() and (grupo == RECEBIDOS or alvo.relative_to(base).as_posix() not in reg["arquivos"]):
        alvo = datado
    tmp = dir_ / f"~{h[:12]}.tmp"
    try:
        shutil.copyfile(origem, tmp)
        os.utime(tmp, (quando.timestamp(), quando.timestamp()))
        try:
            os.replace(tmp, alvo)
        except PermissionError:                        # aberto no Excel
            alvo = datado
            os.replace(tmp, alvo)
    finally:
        tmp.unlink(missing_ok=True)
    reg["arquivos"][alvo.relative_to(base).as_posix()] = {"h": h, "em": em}


def _existente(p: Path) -> Path:
    while not p.exists() and p != p.parent:
        p = p.parent
    return p


def _arquivos(paths: list[Path]) -> list[Path]:
    r = []
    for p in paths:
        r += sorted(x for x in p.rglob("*") if x.is_file()) if p.is_dir() else [p] if p.is_file() else []
    return [p for p in r if p.suffix.lower() in EXTENSOES]


def _lote(recebidos: list[Path], gerados: list[Path], reg: dict, quando: datetime | None = None,
          destino: tuple[str, str, str] | None = None, so_identificados: bool = False) -> None:
    agora = quando or datetime.now()
    destinos = {p: _destino(p) for p in _arquivos(recebidos)}
    # pasta escolhida no computador (ex.: Downloads) pode ter arquivo que não é do programa: só entra o reconhecido
    uploads = config.DATA_DIR / "uploads"
    pastas = [p for p in recebidos if p.is_dir() and not p.is_relative_to(uploads)]
    destinos = {p: d for p, d in destinos.items()
                if d or not (so_identificados or any(p.is_relative_to(x) for x in pastas))}
    conhecidos = Counter(d for d in destinos.values() if d)
    # arquivo sem CNPJ nem chave (ex.: planilha de outro modelo): vai com os que subiram junto
    do_lote = destino or (conhecidos.most_common(1)[0][0] if conhecidos else None)
    dest_gerados = {p: (_destino(p) if p.suffix.lower() == ".txt" else None) for p in gerados}
    do_gerado = next((d for d in dest_gerados.values() if d), do_lote)
    xmls: dict = {}
    for p, d in destinos.items():
        if p.suffix.lower() == ".xml":
            xmls.setdefault(d or do_lote, []).append(p)
        else:
            _copiar(p, d or do_lote, RECEBIDOS, reg, agora)
    for d, lista in xmls.items():
        if len(lista) <= XMLS_SOLTOS:
            for p in lista:
                _copiar(p, d, RECEBIDOS, reg, agora)
            continue
        tmp = config.DATA_DIR / f"copias_{os.getpid()}.zip"
        try:
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
                usados: set[str] = set()
                for p in sorted(lista, key=lambda x: x.name):
                    n, i = p.name, 1
                    while n.lower() in usados:
                        i += 1
                        n = f"{p.stem} ({i}){p.suffix}"
                    usados.add(n.lower())
                    # data fixa: o mesmo conjunto de XMLs dá o mesmo .zip e não é copiado duas vezes
                    z.writestr(zipfile.ZipInfo(n), p.read_bytes(), zipfile.ZIP_DEFLATED)
            _copiar(tmp, d, RECEBIDOS, reg, agora, nome=f"XMLs recebidos {agora:%Y-%m-%d %Hh%Mm%S}.zip")
        finally:
            tmp.unlink(missing_ok=True)
    for p in gerados:
        if p.is_file():
            _copiar(p, dest_gerados[p] or do_gerado, GERADOS, reg, agora)


def _limpar(reg: dict, agora: datetime | None = None) -> None:
    """Tira as cópias antigas e, se passar do tamanho, as mais velhas. Só mexe no que está no registro."""
    base, agora = pasta(), agora or datetime.now()
    corte = f"{agora - timedelta(days=30 * MESES_GUARDADOS):%Y-%m-%dT%H:%M:%S}"
    tam = {}
    for rel in list(reg["arquivos"]):
        try:
            tam[rel] = (base / rel).stat().st_size
        except OSError:
            del reg["arquivos"][rel]                   # apagado ou movido pela pessoa
    total = sum(tam.values())
    for rel, a in sorted(reg["arquivos"].items(), key=lambda x: x[1]["em"]):
        if a["em"] >= corte and total <= LIMITE_BYTES:
            break
        p = base / rel
        try:
            p.unlink()
        except OSError:
            continue                                   # aberto por alguém: fica para a próxima
        total -= tam[rel]
        del reg["arquivos"][rel]
        for d in list(p.parents)[:3]:                  # Recebidos, mês e cliente, se ficaram vazios
            if d == base or not d.is_relative_to(base):
                break
            try:
                d.rmdir()
            except OSError:
                break


def guardar(recebidos: list[Path] = (), gerados: list[Path] = (), destino: tuple[str, str, str] | None = None) -> None:
    """Copia o que chegou e o que foi gerado. Nunca levanta erro: a falha fica registrada e aparece em Configurações."""
    if not ligada():
        return
    with _trava:
        reg = _ler_registro()
        reg.pop("erro", None)
        try:
            _lote([Path(p) for p in recebidos], [Path(p) for p in gerados], reg, destino=destino)
            _limpar(reg)
        except Exception as e:  # noqa: BLE001
            reg["erro"] = f"{datetime.now():%d/%m/%Y %H:%M}: {e}"
        try:
            _gravar_registro(reg)
        except OSError as e:
            print("Cópia dos arquivos: registro não gravado:", e)


def guardar_da_empresa(empresa_id: int, periodo: str | None, gerados: list[Path]) -> None:
    """Relatório pedido na tela da empresa: o cliente e o mês já são conhecidos."""
    with db.tx() as con:
        e = con.execute("SELECT cnpj, nome FROM empresas WHERE id=?", (empresa_id,)).fetchone()
    if e:
        guardar(gerados=gerados, destino=(e["cnpj"], e["nome"] or "", periodo or "Vários meses"))


# ------------------------------------------------------------------------- primeira vez
_LOTE_UPLOAD = re.compile(r"(val-|cmp-)?[0-9a-f]{8}$")


def iniciar() -> None:
    """Ao abrir o programa (ou ao ligar a cópia): cria a pasta e, na primeira vez, traz o que já foi importado e gerado
    nos últimos dias, para ninguém precisar importar de novo."""
    if not ligada():
        return
    try:
        pasta().mkdir(parents=True, exist_ok=True)
        with _trava:
            feito = _ler_registro().get("inicial")
            do_banco = _ler_registro().get("inicial_banco")
        if not feito:
            _trazer_anteriores()
        if not do_banco:
            _trazer_escolhidos()
    except Exception as e:  # noqa: BLE001
        print("Cópia dos arquivos: não foi possível iniciar:", e)


def _trazer_anteriores() -> None:
    desde = (datetime.now() - timedelta(days=DIAS_RETROATIVOS)).timestamp()
    lotes = []
    uploads = config.DATA_DIR / "uploads"
    for d in uploads.iterdir() if uploads.is_dir() else []:
        if d.is_dir() and _LOTE_UPLOAD.fullmatch(d.name) and d.stat().st_mtime >= desde:
            lotes.append((d.stat().st_mtime, [d], []))
    rel = config.DATA_DIR / "relatorios"
    for t in rel.glob("*_validado.txt") if rel.is_dir() else []:
        x = t.with_name(t.name.replace("_validado.txt", "_validacao.xlsx"))
        if t.stat().st_mtime >= desde:
            lotes.append((t.stat().st_mtime, [], [t] + ([x] if x.is_file() else [])))
    for quando, recebidos, gerados in sorted(lotes, key=lambda x: x[0]):
        with _trava:                                   # solta entre um lote e outro: quem está usando não espera tudo
            reg = _ler_registro()
            try:
                _lote(recebidos, gerados, reg, datetime.fromtimestamp(quando))
            except Exception as e:  # noqa: BLE001 — um arquivo ruim não impede os outros
                reg["erro"] = f"{datetime.now():%d/%m/%Y %H:%M}: {e}"
            _gravar_registro(reg)
    with _trava:
        reg = _ler_registro()
        _limpar(reg)
        reg["inicial"] = f"{datetime.now():%Y-%m-%dT%H:%M:%S}"
        _gravar_registro(reg)


def _pastas_usuais() -> list[Path]:
    casa = Path.home()
    return [p for b in (casa, casa / "OneDrive") for n in ("Downloads", "Desktop", "Área de Trabalho", "Documents", "Documentos")
            if (p := b / n).is_dir()]


def _trazer_escolhidos() -> None:
    """O que foi importado escolhendo o arquivo no próprio computador: o programa lê no lugar, sem passar por "uploads",
    e guarda só o endereço. Traz o que ainda estiver lá. A planilha, até a 2.1.28, ficava só com o nome: é procurada, com
    o nome exato, nas pastas das outras importações e nas pastas usuais. Nada é procurado dentro de subpastas."""
    desde = datetime.now() - timedelta(days=DIAS_RETROATIVOS)
    with db.tx() as con:
        lotes = db.rows(con, "SELECT nome, caminho, importado_em FROM arquivos_sped ORDER BY importado_em, id")
    origens: dict[Path, None] = {}
    for a in lotes:
        for c in (a["caminho"] or "").split(";"):
            if c and (p := Path(c)).is_absolute():
                origens[p if p.is_dir() else p.parent] = None
    pastas = [*origens, *_pastas_usuais()]
    for a in lotes:
        quando = datetime.fromisoformat(a["importado_em"]).replace(tzinfo=timezone.utc).astimezone().replace(tzinfo=None)
        if quando < desde:
            continue
        caminho = a["caminho"] or ""
        achados = [p for c in caminho.split(";") if c and (p := Path(c)).is_absolute() and p.exists()]
        if len(caminho) >= 500 and achados:            # lista de XMLs cortada no banco: os vizinhos já importados
            for d in dict.fromkeys(p.parent for p in achados if p.is_file()):
                achados += [p for p in d.glob("*.xml") if p not in achados and _ja_importado(p)]
        if not achados and Path(a["nome"] or "").suffix.lower() in (".xlsx", ".xlsm"):
            achados = [p for d in pastas if (p := d / a["nome"]).is_file()][:1]
        if not achados:
            continue
        with _trava:
            reg = _ler_registro()
            try:
                # a cópia que o programa guarda da EFD leva o início do hash no nome
                nomes = {p: a["nome"] for p in achados if p.parent == config.DATA_DIR / "sped" and a["nome"]}
                for p, nome in nomes.items():
                    _copiar(p, _destino(p), RECEBIDOS, reg, quando, nome=nome)
                _lote([p for p in achados if p not in nomes], [], reg, quando, so_identificados=True)
            except Exception as e:  # noqa: BLE001 — um arquivo ruim não impede os outros
                reg["erro"] = f"{datetime.now():%d/%m/%Y %H:%M}: {e}"
            _gravar_registro(reg)
    with _trava:
        reg = _ler_registro()
        _limpar(reg)
        reg["inicial_banco"] = f"{datetime.now():%Y-%m-%dT%H:%M:%S}"
        _gravar_registro(reg)


def _ja_importado(p: Path) -> bool:
    try:
        ch = _chave_do_xml(p.read_bytes())
    except OSError:
        return False
    with db.tx() as con:
        return bool(ch and con.execute("SELECT 1 FROM notas_fiscais WHERE chave=? AND origem='XML'", (ch,)).fetchone())
