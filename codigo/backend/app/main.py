"""API local do Recuperador de Tributos (FastAPI). Só escuta em 127.0.0.1."""
from __future__ import annotations

import os

import json
import re
import subprocess
import sys
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi import Request, FastAPI, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import auth, captura, config, copias, db, rede, updater
from .engine import catalogo, consulta_lote, consulta_ncm, precificacao
from .engine.runner import executar_analise, gerar_cadastro, recalcular
from .importador import importar
from .reports.relatorios import gerar_excel, gerar_excel_cadastro, gerar_pdf
from .rules.loader import carregar

db.init()
app = FastAPI(title=config.NOME_SISTEMA, version=config.VERSION)

# ------------------------------------------------------------------------- acesso (login e permissões)
LOCAIS = {"127.0.0.1", "::1", "localhost"}
PUBLICAS = {"/api/auth/estado", "/api/auth/login", "/api/auth/logout", "/api/rede/atalho"}
# só o administrador
ADMIN = [("POST", "/api/configuracoes"), ("POST", "/api/agendar-atualizacao"), ("POST", "/api/atualizar-programa"),
         ("POST", "/api/reiniciar"), ("POST", "/api/fontes/revisada"), ("DELETE", "/api/empresas/"),
         ("DELETE", "/api/arquivos/"), ("DELETE", "/api/ncm/catalogo/"), ("DELETE", "/api/ncm/correcoes/"), ("DELETE", "/api/precificacao/clientes/"), ("*", "/api/usuarios"), ("*", "/api/rede/"),
         ("*", "/api/copias"), ("POST", "/api/captura")]
# mexem em pastas ou programas do computador onde o Recuperador roda: só nele mesmo
SO_LOCAL = ["/api/selecionar", "/api/importar", "/api/ncm/lote/caminhos", "/api/abrir-pasta", "/api/rede/ativar",
            "/api/rede/desativar", "/api/copias/abrir"]


def _local(request: Request) -> bool:
    return (request.client.host if request.client else "") in LOCAIS


@app.middleware("http")
async def controle_de_acesso(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/") or path in PUBLICAS:
        return await call_next(request)
    local = _local(request)
    usuario = auth.sessao(request.cookies.get(auth.COOKIE))
    if usuario is None:
        if auth.existem_usuarios():
            return JSONResponse({"detail": "Entre com seu usuário e senha.", "login": True}, status_code=401)
        if not local:
            return JSONResponse({"detail": "O administrador ainda não criou os usuários."}, status_code=401)
        usuario = {"id": None, "nome": "Este computador", "login": "", "admin": True}   # uso individual
    if any(path.startswith(p) for p in SO_LOCAL) and not local:
        return JSONResponse({"detail": "Essa ação só funciona no computador onde o Fiscal - TekHaas está instalado. "
                                       "Use \"Enviar arquivos\"."}, status_code=403)
    if not usuario["admin"] and any((m == "*" or m == request.method) and path.startswith(p) for m, p in ADMIN):
        return JSONResponse({"detail": "Só o administrador pode fazer isso."}, status_code=403)
    request.state.usuario = usuario
    request.state.local = local
    return await call_next(request)


class Login(BaseModel):
    login: str
    senha: str


@app.get("/api/auth/estado")
def auth_estado(request: Request):
    u = auth.sessao(request.cookies.get(auth.COOKIE))
    existem = auth.existem_usuarios()
    cfg = updater.configuracoes()
    return {"precisa_login": existem or not _local(request), "logado": u is not None, "usuario": u,
            "local": _local(request), "existem_usuarios": existem, "modo_rede": bool(cfg.get("modo_rede")),
            "versao_programa": config.VERSION}


@app.post("/api/auth/login")
def auth_login(body: Login, request: Request):
    try:
        token, u = auth.entrar(body.login, body.senha, request.client.host if request.client else "")
    except PermissionError as e:
        raise HTTPException(401, str(e))
    r = JSONResponse({"ok": True, "usuario": u})
    r.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", max_age=int(auth.VALIDADE.total_seconds()))
    return r


@app.post("/api/auth/logout")
def auth_logout(request: Request):
    auth.sair(request.cookies.get(auth.COOKIE))
    r = JSONResponse({"ok": True})
    r.delete_cookie(auth.COOKIE)
    return r


class TrocaSenha(BaseModel):
    atual: str
    nova: str


@app.post("/api/auth/senha")
def auth_senha(body: TrocaSenha, request: Request):
    u = request.state.usuario
    if not u.get("id"):
        raise HTTPException(400, "Crie um usuário antes.")
    try:
        auth.trocar_propria_senha(u["id"], body.atual, body.nova)
    except (PermissionError, ValueError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


class NovoUsuario(BaseModel):
    nome: str
    login: str
    senha: str
    admin: bool = False


@app.get("/api/usuarios")
def usuarios_listar():
    return auth.listar()


@app.post("/api/usuarios")
def usuarios_criar(body: NovoUsuario, request: Request):
    primeiro = not auth.existem_usuarios()
    try:   # o primeiro usuário é sempre administrador e não precisa trocar a senha que ele mesmo criou
        u = auth.criar_usuario(body.nome, body.login, body.senha, body.admin or primeiro, trocar_senha=not primeiro)
    except ValueError as e:
        raise HTTPException(400, str(e))
    if primeiro:   # já entra com ele, para não ficar sem acesso
        token, _ = auth.entrar(body.login, body.senha, request.client.host if request.client else "")
        r = JSONResponse(u)
        r.set_cookie(auth.COOKIE, token, httponly=True, samesite="lax", max_age=int(auth.VALIDADE.total_seconds()))
        return r
    return u


@app.put("/api/usuarios/{uid}")
def usuarios_alterar(uid: int, body: dict, request: Request):
    try:
        return auth.alterar(uid, body, request.state.usuario)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/usuarios/{uid}")
def usuarios_excluir(uid: int, request: Request):
    try:
        auth.excluir(uid, request.state.usuario)
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


# ------------------------------------------------------------------------- acesso pela rede
@app.get("/api/rede/estado")
def rede_estado():
    return rede.estado()


@app.post("/api/rede/ativar")
def rede_ativar():
    if not auth.existem_usuarios():
        raise HTTPException(400, "Crie o seu usuário de administrador antes de liberar o acesso pela rede.")
    try:
        return rede.ativar()
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e))


@app.post("/api/rede/desativar")
def rede_desativar():
    return rede.desativar()


@app.get("/api/rede/atalho")
def rede_atalho():
    from fastapi.responses import Response
    return Response(rede.atalho_vbs().encode("cp1252", errors="replace"), media_type="application/octet-stream",
                    headers={"Content-Disposition": 'attachment; filename="Criar atalho Fiscal - TekHaas.vbs"'})


@app.get("/fiscal.ico")
def icone_programa():
    """Ícone do programa, usado pelo atalho dos outros computadores."""
    return FileResponse(Path(__file__).resolve().parent / "recuperador.ico", media_type="image/x-icon")
_pool = ThreadPoolExecutor(max_workers=1)  # fila de processamento (substitui Celery/Redis no uso local)
_jobs: dict[str, dict] = {}
_jobs_lock = threading.Lock()


_pool_rapido = ThreadPoolExecutor(max_workers=1)  # tarefas curtas (EFD de um mês): não esperam a análise que está na fila
_pool_docs = ThreadPoolExecutor(max_workers=2)  # contrato e dossiê: segundos, não esperam análise nem TXT


def _job(fn, *args, rapido: bool = False, doc: bool = False) -> str:
    jid = uuid.uuid4().hex[:12]
    with _jobs_lock:
        _jobs[jid] = {"status": "FILA", "etapa": "Aguardando", "progresso": 0.0, "resultado": None, "erro": None}

    def progress(etapa: str, p: float):
        with _jobs_lock:
            _jobs[jid].update(etapa=etapa, progresso=round(p, 2))

    def run():
        with _jobs_lock:
            _jobs[jid]["status"] = "RODANDO"
        try:
            res = fn(*args, progress=progress)
            with _jobs_lock:
                _jobs[jid].update(status="CONCLUIDO", progresso=1.0, etapa="Concluído", resultado=res)
        except Exception as e:  # noqa: BLE001
            traceback.print_exc()
            with _jobs_lock:
                _jobs[jid].update(status="ERRO", erro=str(e))

    (_pool_docs if doc else _pool_rapido if rapido else _pool).submit(run)
    return jid


@app.get("/api/jobs/{jid}")
def job(jid: str):
    with _jobs_lock:
        if jid not in _jobs:
            raise HTTPException(404, "Tarefa não encontrada")
        return _jobs[jid]


# ------------------------------------------------------------------------- status e base
@app.get("/api/status")
def status(request: Request):
    base = carregar()
    with db.tx() as con:
        ult = con.execute("SELECT executado_em, status, detalhe FROM atualizacoes WHERE fonte='Atualização geral' "
                          "ORDER BY id DESC LIMIT 1").fetchone()
        selic = con.execute("SELECT max(competencia) m, count(*) n FROM selic").fetchone()
        pend = db.rows(con, "SELECT nome, url, alterado_em FROM fontes_monitoradas WHERE pendente_revisao=1")
        n_emp = con.execute("SELECT count(*) n FROM empresas").fetchone()["n"]
    horas = updater.horas_desde_ultima()
    return {
        "versao_programa": config.VERSION,
        "regras": {"versao": base.versao, "origem": base.origem, "publicado_em": base.publicado_em,
                   "qtd": len(base.regras)},
        "ultima_atualizacao": dict(ult) if ult else None,
        "horas_desde_atualizacao": horas,
        "base_desatualizada": horas is None or horas > 26,
        "selic": {"ate": selic["m"], "meses": selic["n"]},
        "fontes_pendentes": pend,
        "empresas": n_emp,
        "pasta_dados": str(config.DATA_DIR),
        "assistente": updater.assistente(),
        "remoto": not getattr(request.state, "local", True),
        "usuario": getattr(request.state, "usuario", None),
    }


@app.post("/api/atualizar")
def atualizar():
    return {"job": _job(lambda progress: updater.atualizar_tudo())}


@app.get("/api/versao")
def versao():
    return updater.estado_versao()


@app.post("/api/versao/verificar")
def verificar_versao_agora():
    try:
        return updater.verificar_versao()
    except Exception as e:
        raise HTTPException(502, f"Não foi possível consultar o servidor de atualizações: {e}")


@app.post("/api/atualizar-programa")
def atualizar_programa():
    return {"job": _job(lambda progress: updater.baixar_versao(progress))}


@app.post("/api/reiniciar")
def reiniciar(request: Request):
    """Reabre o programa para usar a versão baixada, sem o usuário fechar a janela: um novo launcher espera este
    processo terminar, troca as pastas, sobe na mesma porta e a tela recarrega sozinha."""
    import subprocess
    import sys
    import threading

    porta = request.url.port or 0
    extra = ["--servidor"] if updater.configuracoes().get("modo_rede") else []
    subprocess.Popen([sys.executable, str(config.ROOT_DIR / "launcher.py"), "--reiniciar", str(porta), *extra],
                     cwd=str(config.ROOT_DIR.parent))
    threading.Timer(1.0, lambda: os._exit(0)).start()
    return {"ok": True}


@app.get("/api/atualizacoes")
def historico_atualizacoes():
    with db.tx() as con:
        return db.rows(con, "SELECT * FROM atualizacoes ORDER BY id DESC LIMIT 200")


@app.get("/api/fontes")
def fontes():
    with db.tx() as con:
        return db.rows(con, "SELECT * FROM fontes_monitoradas ORDER BY nome")


class Url(BaseModel):
    url: str


@app.post("/api/fontes/revisada")
def fonte_revisada(body: Url):
    updater.marcar_revisada(body.url)
    return {"ok": True}


@app.get("/api/regras")
def regras():
    base = carregar()
    return {
        "versao": base.versao, "origem": base.origem, "publicado_em": base.publicado_em,
        "regras": [{"codigo": r.codigo, "tipo": r.tipo, "grupo": r.grupo, "prefixos": r.prefixos,
                    "excecoes": r.excecoes, "fundamento": r.fundamento, "confianca": r.confianca,
                    "observacao": r.observacao, "vigencia": f"{r.vigencia_ini} a {r.vigencia_fim}"}
                   for r in base.regras],
        "teses": base.teses, "icms_modal": base.icms_modal,
    }


@app.get("/api/configuracoes")
def get_config():
    return updater.configuracoes()


@app.post("/api/configuracoes")
def set_config(body: dict):
    try:
        return updater.salvar_configuracoes(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/agendar-atualizacao")
def agendar():
    """Cria a tarefa diária no Agendador do Windows (07:30), que roda a atualização mesmo com o programa fechado."""
    if not sys.platform.startswith("win"):
        raise HTTPException(400, "Disponível só no Windows.")
    raiz = config.ROOT_DIR.parent
    pyw = raiz / "python" / "pythonw.exe"
    script = raiz / "atualizar_base.py"
    cmd = ["schtasks", "/Create", "/F", "/SC", "DAILY", "/ST", "07:30", "/TN", "RecuperadorTributos_Atualizacao",
           "/TR", f'"{pyw}" "{script}"']
    r = subprocess.run(cmd, capture_output=True, text=True, creationflags=0x08000000)
    if r.returncode != 0:
        raise HTTPException(500, r.stderr or r.stdout)
    return {"ok": True, "mensagem": "Atualização diária agendada para 07:30."}


# ------------------------------------------------------------------------- pasta de cópias
@app.get("/api/copias")
def copias_estado():
    return copias.estado()


class Copias(BaseModel):
    ligada: bool


@app.post("/api/copias")
def copias_ligar(body: Copias):
    updater.salvar_configuracoes({"copias_ligadas": body.ligada})
    if body.ligada:
        threading.Thread(target=copias.iniciar, daemon=True).start()
    return copias.estado()


# ------------------------------------------------------------------------- captura de NFC-e e NF-e (SEF/SC)
@app.get("/api/captura")
def captura_estado():
    return captura.resumo()


class Captura(BaseModel):
    ligada: bool | None = None
    cpf: str | None = None
    empresas: list[str] | None = None


@app.post("/api/captura")
def captura_configurar(body: Captura):
    try:
        captura.configurar(body.ligada, body.cpf, body.empresas)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    return captura.resumo()


@app.post("/api/captura/agora")
def captura_agora():
    """Roda já quem passou da espera (as esperas da SEF/SC continuam valendo: quem não pode, é pulado)."""
    if not captura.resumo()["windows"]:
        raise HTTPException(400, "A captura só roda no Windows do servidor, onde o certificado está instalado.")
    threading.Thread(target=lambda: captura.rodar(importar=captura._importar_padrao), daemon=True).start()
    return captura.resumo()


@app.post("/api/copias/abrir")
def copias_abrir():
    p = copias.pasta()
    p.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(str(p))  # noqa: S606
    return {"pasta": str(p)}


# ------------------------------------------------------------------------- importação
class Caminhos(BaseModel):
    caminhos: list[str]


@app.post("/api/selecionar")
def selecionar(tipo: str = "arquivos"):
    """Abre a janela do Windows para escolher arquivos ou uma pasta (roda no próprio computador)."""
    resultado: list[str] = []

    def dialogo():
        import tkinter as tk
        from tkinter import filedialog
        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        if tipo == "pasta":
            p = filedialog.askdirectory(title="Escolha a pasta com os arquivos (SPED e XML)")
            if p:
                resultado.append(p)
        else:
            ps = filedialog.askopenfilenames(
                title="Escolha os arquivos SPED (.txt), XMLs, .zip ou a planilha de itens do DF-e (.xlsx)",
                filetypes=[("Arquivos fiscais", "*.txt *.xml *.zip *.xlsx *.xlsm *.csv"), ("Todos", "*.*")])
            resultado.extend(ps)
        root.destroy()

    t = threading.Thread(target=dialogo)
    t.start()
    t.join()
    return {"caminhos": resultado}


def _importar_e_guardar(paths: list[Path], progress):
    r = importar(paths, progress)
    copias.guardar(paths)          # depois de importar: o cliente das notas já está no banco
    return r


@app.post("/api/importar")
def importar_caminhos(body: Caminhos):
    paths = [Path(p) for p in body.caminhos if p]
    faltando = [str(p) for p in paths if not p.exists()]
    if faltando:
        raise HTTPException(400, f"Não encontrado: {', '.join(faltando)}")
    return {"job": _job(lambda progress: _importar_e_guardar(paths, progress))}


@app.post("/api/upload")
async def upload(files: list[UploadFile]):
    destino = config.DATA_DIR / "uploads" / uuid.uuid4().hex[:8]
    destino.mkdir(parents=True)
    for f in files:
        nome = Path(f.filename or "arquivo").name
        with (destino / nome).open("wb") as out:
            while chunk := await f.read(1024 * 1024):
                out.write(chunk)
    return {"job": _job(lambda progress: _importar_e_guardar([destino], progress))}


# ------------------------------------------------------------------------- malha fiscal
@app.get("/api/empresas/{empresa_id}/malha")
def malha_fiscal(empresa_id: int):
    from .engine import malha
    from .rules.loader import carregar
    with db.tx() as con:
        al = malha.verificar(con, empresa_id, carregar())
    return {**malha.resumo(al), "alertas": al}


# ------------------------------------------------------------------------- cruzamento SPED x SEFAZ
@app.get("/api/empresas/{empresa_id}/cruzamento")
def cruzamento_sped_sefaz(empresa_id: int, periodo: str | None = None):
    from .engine import cruzamento
    with db.tx() as con:
        if not con.execute("SELECT 1 FROM empresas WHERE id=?", (empresa_id,)).fetchone():
            raise HTTPException(404, "Empresa não encontrada")
        meses = [r[0] for r in con.execute(
            "SELECT DISTINCT substr(periodo_ini,1,7) FROM arquivos_sped WHERE empresa_id=? AND periodo_ini IS NOT NULL "
            "AND tipo IN ('EFD_ICMS_IPI','EFD_CONTRIB') ORDER BY 1 DESC", (empresa_id,))]
        if periodo == "ultimo":  # a tela abre no mês mais recente
            periodo = meses[0] if meses else None
        r = cruzamento.cruzar(con, empresa_id, periodo or None)
        from .engine import conferencia
        fontes = conferencia.fontes(con, empresa_id, periodo or meses[0]) if (periodo or meses) else None
    return {**r, "meses": meses, "fontes": fontes}


@app.get("/api/empresas/{empresa_id}/conferencia")
def conferencia_totais(empresa_id: int, periodo: str):
    """Totais do mês: EFD ICMS/IPI x SEFAZ (saídas têm de bater; entradas com a diferença explicada) e ICMS esperado."""
    from .engine import conferencia
    with db.tx() as con:
        return conferencia.conferir(con, empresa_id, periodo)


class PeriodoCruz(BaseModel):
    periodo: str | None = None


@app.post("/api/empresas/{empresa_id}/cruzamento/abrir")
def abrir_cruzamento(empresa_id: int, body: PeriodoCruz, request: Request):
    from .reports.relatorios import gerar_excel_cruzamento
    x = gerar_excel_cruzamento(empresa_id, body.periodo or None)
    copias.guardar_da_empresa(empresa_id, body.periodo, [x])
    return _abrir(x, request)


@app.get("/api/cruzamento/opcoes")
def opcoes_correcao():
    from .engine import ajuste_sped
    return [{"codigo": c, "titulo": t, "padrao": p} for c, t, p in ajuste_sped.OPCOES]


class Correcao(BaseModel):
    periodo: str
    opcoes: list[str] | None = None


@app.post("/api/empresas/{empresa_id}/cruzamento/corrigir")
def corrigir_sped(empresa_id: int, body: Correcao):
    """Gera a EFD ICMS/IPI corrigida pelo SEFAZ (arquivo novo; o importado não muda) e o relatório do que mudou."""
    from .engine import ajuste_sped
    from .reports.relatorios import gerar_excel_correcao
    pasta = config.DATA_DIR / "relatorios"
    try:
        with db.tx() as con:
            r = ajuste_sped.corrigir(con, empresa_id, body.periodo, body.opcoes, pasta)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e
    from .engine import correcao_validacao as cv
    with db.tx() as con:                          # o arquivo corrigido passa no pré-validador e na correção automática
        val = cv.validar_e_corrigir(r["sped"], r["sped"], con, empresa_id)
    r["mudancas"] += [dict(chave="", registro=m["registro"], campo=m["campo"], antes=m["antes"], depois=m["depois"],
                           motivo=f"Validação no padrão do PVA ({m['codigo']})", nota=m.get("nota", ""), item=None)
                      for m in val["mudancas"] if m["codigo"] != "CONTAGEM"]
    vx = cv.gerar_excel(val, r["sped"].name, pasta)
    rel = gerar_excel_correcao(empresa_id, body.periodo, r)
    validacao = cv.resumo_api(val, vx)
    copias.guardar(gerados=[r["sped"], vx, rel])
    return {"validacao": validacao,
            "sped": {"nome": r["sped"].name, "caminho": str(r["sped"])}, "relatorio": {"nome": rel.name, "caminho": str(rel)},
            "notas_alteradas": r["notas_alteradas"], "alteracoes": len(r["mudancas"]),
            "nao_corrigido": len(r["nao_corrigido"]), "avisos": r["avisos"], "delta_debitos": r["delta_debitos"],
            "delta_creditos": r["delta_creditos"], "assinado": r["assinado"]}


# ------------------------------------------------------------------------- empresas e análises
@app.get("/api/empresas")
def empresas():
    with db.tx() as con:
        return db.rows(con, """
            SELECT e.*, (SELECT count(*) FROM arquivos_sped a WHERE a.empresa_id=e.id) arquivos,
                   (SELECT min(periodo_ini) FROM arquivos_sped a WHERE a.empresa_id=e.id AND periodo_ini IS NOT NULL) ini,
                   (SELECT max(periodo_ini) FROM arquivos_sped a WHERE a.empresa_id=e.id AND periodo_ini IS NOT NULL) fim,
                   (SELECT max(id) FROM analises x WHERE x.empresa_id=e.id AND status='CONCLUIDA') ultima_analise,
                   (SELECT desatualizada FROM analises x WHERE x.empresa_id=e.id AND status='CONCLUIDA'
                    ORDER BY id DESC LIMIT 1) analise_desatualizada
            FROM empresas e ORDER BY e.nome""")


@app.get("/api/empresas/{eid}")
def empresa(eid: int):
    with db.tx() as con:
        e = con.execute("SELECT * FROM empresas WHERE id=?", (eid,)).fetchone()
        if not e:
            raise HTTPException(404, "Empresa não encontrada")
        arquivos = db.rows(con, "SELECT id, tipo, nome, periodo_ini, finalidade, qtd_registros, importado_em "
                                "FROM arquivos_sped WHERE empresa_id=? ORDER BY tipo, periodo_ini", (eid,))
        analises = db.rows(con, "SELECT id, criado_em, periodo_ini, periodo_fim, filtro_ini, filtro_fim, versao_regras, status, resumo_json, "
                                "desatualizada "
                                "FROM analises WHERE empresa_id=? ORDER BY id DESC", (eid,))
        cobertura = db.rows(con, "SELECT substr(periodo_ini,1,7) periodo, tipo FROM arquivos_sped "
                                 "WHERE empresa_id=? AND periodo_ini IS NOT NULL", (eid,))
        xml = db.rows(con, "SELECT periodo, count(*) n FROM notas_fiscais WHERE empresa_id=? AND origem='XML' "
                           "GROUP BY periodo", (eid,))
        from .engine.faltando import faltando
        falta = faltando(con, eid)
        # documentos por mês, separados (com itens = XML ou planilha de itens; sem itens = só o resumo da EFD)
        docs = db.rows(con, "SELECT DISTINCT periodo, CASE WHEN modelo='65' THEN 'NFCE' "
                            "WHEN ind_oper='1' THEN 'NFE_SAIDA' ELSE 'NFE_ENTRADA' END tipo FROM notas_fiscais "
                            "WHERE empresa_id=? AND origem='XML' AND periodo IS NOT NULL", (eid,))
        docs += db.rows(con, "SELECT DISTINCT periodo, CASE WHEN ind_oper='1' THEN 'NFE_SAIDA' ELSE 'NFE_ENTRADA' END "
                             "tipo FROM itens_nota WHERE empresa_id=? AND origem='C170' AND periodo IS NOT NULL", (eid,))
        docs += db.rows(con, "SELECT DISTINCT periodo, 'ECF' tipo FROM itens_nota WHERE empresa_id=? "
                             "AND origem IN ('C481','C485','C491','C495') AND periodo IS NOT NULL", (eid,))
        docs += db.rows(con, "SELECT DISTINCT periodo, 'NFCE_RESUMO' tipo FROM notas_fiscais WHERE empresa_id=? "
                             "AND origem='SPED_CONTRIB' AND modelo='65' AND periodo IS NOT NULL", (eid,))
    for a in analises:
        a["resumo"] = json.loads(a.pop("resumo_json") or "{}")
        a["resumo"].pop("serie", None)
        a["completo"] = (a["resumo"].pop("conferencia", None) or {}).get("completo")
    return {"empresa": dict(e), "arquivos": arquivos, "analises": analises, "cobertura": cobertura + docs, "xml": xml,
            "faltando": falta}


@app.get("/api/empresas/{eid}/faltando")
def empresa_faltando(eid: int):
    from .engine.faltando import faltando
    with db.tx() as con:
        e = con.execute("SELECT id, nome FROM empresas WHERE id=?", (eid,)).fetchone()
        if not e:
            raise HTTPException(404, "Empresa não encontrada")
        return {"empresa_id": eid, "nome": e["nome"], "faltando": faltando(con, eid)}


class RegimeManual(BaseModel):
    regime: str | None = None  # LUCRO_REAL, LUCRO_PRESUMIDO, SIMPLES_NACIONAL ou vazio (automático)


@app.post("/api/empresas/{eid}/regime")
def definir_regime(eid: int, body: RegimeManual):
    """Regime informado pelo usuário: vale nas competências sem EFD-Contribuições (que tem prioridade)."""
    reg = body.regime or None
    if reg not in (None, "LUCRO_REAL", "LUCRO_PRESUMIDO", "SIMPLES_NACIONAL"):
        raise HTTPException(400, "Regime inválido.")
    with db.tx() as con:
        con.execute("UPDATE empresas SET regime_manual=? WHERE id=?", (reg, eid))
        con.execute("UPDATE analises SET desatualizada=1 WHERE empresa_id=?", (eid,))
        from .importador import atualizar_regime
        atualizar_regime(con, eid)
    return {"ok": True}


@app.delete("/api/empresas/{eid}")
def excluir_empresa(eid: int):
    """Exclui a empresa e tudo dela, das tabelas filhas para a principal (mais rápido que só a cascata)."""
    try:
        with db.tx() as con:
            for sql in (
                "DELETE FROM creditos_identificados WHERE analise_id IN (SELECT id FROM analises WHERE empresa_id=?)",
                "DELETE FROM analises WHERE empresa_id=?", "DELETE FROM analitico_icms WHERE empresa_id=?",
                "DELETE FROM itens_nota WHERE empresa_id=?",
                "DELETE FROM notas_fiscais WHERE empresa_id=?", "DELETE FROM apuracoes WHERE empresa_id=?",
                "DELETE FROM ajustes_contrib WHERE empresa_id=?",
                "DELETE FROM produtos WHERE empresa_id=?", "DELETE FROM revisoes_ncm WHERE empresa_id=?",
                "DELETE FROM arquivos_sped WHERE empresa_id=?", "DELETE FROM empresas WHERE id=?",
            ):
                con.execute(sql, (eid,))
            restou = con.execute("SELECT count(*) n FROM empresas WHERE id=?", (eid,)).fetchone()["n"]
    except Exception as e:
        raise HTTPException(500, f"Não foi possível excluir a empresa: {e}") from e
    if restou:
        raise HTTPException(500, "A empresa não foi excluída. Feche e abra o programa e tente de novo.")
    return {"ok": True}


@app.delete("/api/arquivos/{aid}")
def excluir_arquivo(aid: int):
    try:
        with db.tx() as con:
            emp = con.execute("SELECT empresa_id FROM arquivos_sped WHERE id=?", (aid,)).fetchone()
            for sql in ("DELETE FROM analitico_icms WHERE arquivo_id=?", "DELETE FROM itens_nota WHERE arquivo_id=?",
                        "DELETE FROM notas_fiscais WHERE arquivo_id=?",
                        "DELETE FROM apuracoes WHERE arquivo_id=?", "DELETE FROM ajustes_contrib WHERE arquivo_id=?",
                        "DELETE FROM arquivos_sped WHERE id=?"):
                con.execute(sql, (aid,))
            if emp:  # a análise anterior deixou de refletir os arquivos
                con.execute("UPDATE analises SET desatualizada=1 WHERE empresa_id=?", (emp["empresa_id"],))
    except Exception as e:
        raise HTTPException(500, f"Não foi possível remover o arquivo: {e}") from e
    return {"ok": True}


def _periodo(ini: str | None, fim: str | None) -> tuple[str, str] | None:
    from .engine.periodo import validar
    try:
        return validar(ini, fim)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.get("/api/empresas/{eid}/periodo")
def empresa_periodo(eid: int, ini: str | None = None, fim: str | None = None):
    """Antes de analisar: mês a mês, o que há no período escolhido, o que falta e o que fica de fora."""
    from .engine.periodo import conferir_periodo, periodo_importado
    per = _periodo(ini, fim)
    with db.tx() as con:
        if not con.execute("SELECT 1 FROM empresas WHERE id=?", (eid,)).fetchone():
            raise HTTPException(404, "Empresa não encontrada")
        importado = periodo_importado(con, eid)
        per = per or importado
        return {"importado": importado, "conferencia": conferir_periodo(con, eid, *per) if per else None}


class Conferido(BaseModel):
    periodo: str
    obs: str = ""


@app.post("/api/empresas/{eid}/conferido")
def marcar_conferido(eid: int, body: Conferido, request: Request):
    """Marca (obs preenchida) ou desmarca (obs vazia) um mês já conferido pela usuária."""
    import re as _re
    if not _re.fullmatch(r"\d{4}-\d{2}", body.periodo or ""):
        raise HTTPException(400, "Mês inválido.")
    obs = (body.obs or "").strip()[:300]
    usuario = getattr(request.state, "usuario", None)
    nome = usuario.get("nome") if isinstance(usuario, dict) else None
    with db.tx() as con:
        if not con.execute("SELECT 1 FROM empresas WHERE id=?", (eid,)).fetchone():
            raise HTTPException(404, "Empresa não encontrada")
        if obs:
            con.execute("INSERT INTO periodo_conferido (empresa_id, periodo, obs, usuario) VALUES (?,?,?,?) "
                        "ON CONFLICT (empresa_id, periodo) DO UPDATE SET obs=excluded.obs, usuario=excluded.usuario, "
                        "em=CURRENT_TIMESTAMP", (eid, body.periodo, obs, nome))
        else:
            con.execute("DELETE FROM periodo_conferido WHERE empresa_id=? AND periodo=?", (eid, body.periodo))
    return {"ok": True}


class PeriodoAnalise(BaseModel):
    ini: str | None = None  # AAAA-MM; sem período, analisa tudo o que foi importado
    fim: str | None = None


@app.post("/api/empresas/{eid}/analisar")
def analisar(eid: int, body: PeriodoAnalise | None = None):
    per = _periodo(body.ini, body.fim) if body else None
    return {"job": _job(lambda progress: executar_analise(eid, progress=progress, periodo=per))}


@app.get("/api/analises/{aid}")
def analise(aid: int):
    with db.tx() as con:
        a = con.execute("SELECT * FROM analises WHERE id=?", (aid,)).fetchone()
        if not a:
            raise HTTPException(404, "Análise não encontrada")
        a = dict(a)
        e = dict(con.execute("SELECT * FROM empresas WHERE id=?", (a["empresa_id"],)).fetchone())
        ncms = db.rows(con, """
            SELECT c.ncm, c.tese, min(c.descricao) descricao, count(*) itens, round(sum(c.valor_recuperar), 2) valor,
                   min(c.regra_codigo) regra,
                   CASE WHEN sum(c.confianca <> 'ALTA') > 0 THEN 'BAIXA' ELSE 'ALTA' END confianca, r.decisao
            FROM creditos_identificados c
            LEFT JOIN revisoes_ncm r ON r.empresa_id=? AND r.ncm=c.ncm AND r.tese=c.tese
            WHERE c.analise_id=? AND c.ncm IS NOT NULL AND c.ncm <> ''
              AND c.tese IN ('PISCOF_MONO_SAIDA','PISCOF_ALIQ_ZERO_SAIDA','PISCOF_CREDITO_ENTRADA',
                             'ICMS_ST_TRIBUTADO_SAIDA','ICMS_ALIQ_ACIMA','RISCO_SAIDA_ZERO_SEM_REGRA')
            GROUP BY c.ncm, c.tese ORDER BY valor DESC LIMIT 400""", (a["empresa_id"], aid))
    a["resumo"] = json.loads(a.pop("resumo_json") or "{}")
    a["avisos"] = json.loads(a.pop("avisos_json") or "[]")
    base = carregar()
    a["teses_info"] = {k: {"nome": v["nome"], "via": v["via"], "roteiro": v["roteiro"], "fundamento": v["fundamento"]}
                       for k, v in base.teses.items()}
    return {"analise": a, "empresa": e, "ncms": ncms}


@app.get("/api/analises/{aid}/creditos")
def creditos(aid: int, tese: str | None = None, tributo: str | None = None, natureza: str | None = None,
             confianca: str | None = None, busca: str | None = None, operacao: str | None = None,
             pagina: int = 1, por_pagina: int = 100):
    from .engine.comum import TESES_SAIDA
    where, params = ["analise_id = ?"], [aid]
    if operacao in ("SAIDA", "ENTRADA"):
        marcas = ",".join("?" * len(TESES_SAIDA))
        cond = (f"(substr(cfop,1,1) IN ('5','6','7') OR ((cfop IS NULL OR cfop = '') AND tese IN ({marcas})))")
        where.append(cond if operacao == "SAIDA" else f"NOT {cond}")
        params += list(TESES_SAIDA)
    for campo, valor in (("tese", tese), ("tributo", tributo), ("natureza", natureza), ("confianca", confianca)):
        if valor:
            where.append(f"{campo} = ?")
            params.append(valor)
    if busca:
        where.append("(chave LIKE ? OR ncm LIKE ? OR descricao LIKE ? OR cod_item LIKE ?)")
        params += [f"%{busca}%"] * 4
    w = " AND ".join(where)
    with db.tx() as con:
        total = con.execute(f"SELECT count(*) n FROM creditos_identificados WHERE {w}", params).fetchone()["n"]
        itens = db.rows(con, f"SELECT * FROM creditos_identificados WHERE {w} ORDER BY valor_recuperar DESC "
                             f"LIMIT ? OFFSET ?", params + [por_pagina, (pagina - 1) * por_pagina])
    return {"total": total, "pagina": pagina, "itens": itens}


@app.get("/api/analises/{aid}/compras")
def compras(aid: int, situacao: str | None = None, busca: str | None = None, pagina: int = 1, por_pagina: int = 100):
    """Todos os produtos de compra do período da análise: destacado pelo fornecedor x creditado na EFD."""
    from .engine import compras as cp
    with db.tx() as con:
        a = con.execute("SELECT empresa_id, periodo_ini, periodo_fim FROM analises WHERE id=?", (aid,)).fetchone()
        if not a:
            raise HTTPException(404, "Análise não encontrada")
        linhas = cp.listar(con, a["empresa_id"], a["periodo_ini"], a["periodo_fim"])
    res = cp.resumo(linhas)
    if situacao:
        linhas = [r for r in linhas if r["situacao"] == situacao]
    if busca:
        b = busca.upper()
        linhas = [r for r in linhas if any(b in str(r[c] or "").upper()
                                           for c in ("descricao", "ncm", "nota", "chave", "cod_item"))]
    ini = (pagina - 1) * por_pagina
    return {"total": len(linhas), "pagina": pagina, "resumo": res, "situacoes": cp.SITUACOES,
            "itens": linhas[ini:ini + por_pagina]}


class Revisao(BaseModel):
    ncm: str
    tese: str
    decisao: str  # CONFIRMADO, DESCARTADO ou LIMPAR


@app.post("/api/analises/{aid}/revisao")
def revisar(aid: int, body: Revisao):
    with db.tx() as con:
        emp = con.execute("SELECT empresa_id FROM analises WHERE id=?", (aid,)).fetchone()["empresa_id"]
        if body.decisao == "LIMPAR":
            con.execute("DELETE FROM revisoes_ncm WHERE empresa_id=? AND ncm=? AND tese=?", (emp, body.ncm, body.tese))
        else:
            con.execute("INSERT INTO revisoes_ncm (empresa_id, ncm, tese, decisao) VALUES (?,?,?,?) "
                        "ON CONFLICT(empresa_id, ncm, tese) DO UPDATE SET decisao=excluded.decisao, "
                        "revisado_em=CURRENT_TIMESTAMP", (emp, body.ncm, body.tese, body.decisao))
    return {"job": _job(lambda progress: recalcular(aid))}


@app.get("/api/empresas/{eid}/cadastro")
def cadastro(eid: int, so_divergentes: bool = False):
    linhas = gerar_cadastro(eid)
    base = carregar()
    resumo = {
        "produtos": len(linhas),
        "com_divergencia": sum(1 for x in linhas if x["divergencias"]),
        "nao_comprovados": sum(1 for x in linhas if x["comprovacao"] != "ALTA"),
        "tabela_cclasstrib": base.ibs.get("versao_tabela_cclasstrib"),
    }
    if so_divergentes:
        linhas = [x for x in linhas if x["divergencias"]]
    return {"resumo": resumo, "linhas": linhas}


@app.get("/api/empresas/{eid}/cadastro/excel")
def cadastro_excel(eid: int):
    p = gerar_excel_cadastro(eid)
    return FileResponse(p, filename=p.name,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


def _exigir_liquido(aid: int) -> None:
    """Análise feita antes do cálculo do líquido mostraria ao cliente um total sem o desconto do crédito errado."""
    with db.tx() as con:
        a = con.execute("SELECT resumo_json FROM analises WHERE id=?", (aid,)).fetchone()
    if not a:
        raise HTTPException(404, "Análise não encontrada")
    if "liquido" not in json.loads(a["resumo_json"] or "{}"):
        raise HTTPException(409, "Esta análise foi feita numa versão anterior, sem o desconto do crédito tomado errado "
                                 "nas compras. Clique em \"Analisar de novo\" e gere o relatório da nova análise.")


@app.get("/api/analises/{aid}/excel")
def excel(aid: int):
    _exigir_liquido(aid)
    p = gerar_excel(aid)
    return FileResponse(p, filename=p.name,
                        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.get("/api/analises/{aid}/pdf")
def pdf(aid: int):
    _exigir_liquido(aid)
    p = gerar_pdf(aid)
    return FileResponse(p, filename=p.name, media_type="application/pdf")


def _abrir(p: Path, request: Request | None = None) -> dict:
    """Abre o arquivo direto no programa padrão (Excel, leitor de PDF) em vez de depender do download da janela.
    Acesso de outro computador: só gera; a tela baixa o arquivo."""
    aberto = False
    if request is not None and not _local(request):
        return {"caminho": "", "nome": p.name, "aberto": False, "remoto": True}
    if sys.platform.startswith("win"):
        try:
            import os
            os.startfile(str(p))  # noqa: S606
            aberto = True
        except OSError:
            subprocess.Popen(["explorer", "/select,", str(p)])
    return {"caminho": str(p), "nome": p.name, "aberto": aberto}


class Tipo(BaseModel):
    tipo: str  # excel ou pdf


@app.post("/api/analises/{aid}/abrir")
def abrir_relatorio(aid: int, body: Tipo, request: Request):
    _exigir_liquido(aid)
    return _abrir(gerar_pdf(aid) if body.tipo == "pdf" else gerar_excel(aid), request)


# ------------------------------------------------------------------------- provas para o PER/DCOMP
@app.get("/api/analises/{aid}/perdcomp")
def perdcomp_fichas(aid: int):
    from .engine import perdcomp
    _exigir_liquido(aid)
    with db.tx() as con:
        return perdcomp.fichas(con, aid)


class Darf(BaseModel):
    periodo: str
    tributo: str
    data_pagto: str | None = None
    principal: float | None = None
    multa: float | None = None
    juros: float | None = None
    num_darf: str | None = None
    efd_retificada: bool = False
    dctf_retificada: bool = False
    num_perdcomp: str | None = None


@app.post("/api/analises/{aid}/perdcomp/darf")
def perdcomp_darf(aid: int, body: Darf):
    from .engine import perdcomp
    _exigir_liquido(aid)
    with db.tx() as con:
        eid = con.execute("SELECT empresa_id FROM analises WHERE id=?", (aid,)).fetchone()["empresa_id"]
        try:
            perdcomp.salvar_darf(con, eid, body.periodo, body.tributo, body.model_dump())
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return perdcomp.fichas(con, aid)


@app.post("/api/analises/{aid}/perdcomp/pagamentos")
async def perdcomp_pagamentos(aid: int, files: list[UploadFile]):
    """Lista de pagamentos do e-CAC (PDF): preenche data, valor e número dos DARFs de todos os meses."""
    from .engine import pagamentos_ecac, perdcomp
    _exigir_liquido(aid)
    arquivos = [(f.filename or "arquivo", await f.read()) for f in files]
    with db.tx() as con:
        eid = con.execute("SELECT empresa_id FROM analises WHERE id=?", (aid,)).fetchone()["empresa_id"]
        try:
            r = pagamentos_ecac.importar(con, eid, arquivos)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {**r, "fichas": perdcomp.fichas(con, aid)}


@app.post("/api/analises/{aid}/perdcomp/lista")
def perdcomp_lista(aid: int):
    """Excel com uma linha por DARF, para usar na hora do pedido no e-CAC."""
    from .reports.provas import lista_pedidos
    _exigir_liquido(aid)
    try:
        return lista_pedidos(aid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/analises/{aid}/perdcomp/pacote")
def perdcomp_pacote(aid: int):
    """Monta o ZIP das provas (pode demorar: leva os itens e os XMLs); a tela baixa quando termina."""
    from .reports.provas import gerar_pacote
    _exigir_liquido(aid)
    return {"job": _job(lambda progress: gerar_pacote(aid, progress=progress))}


# ------------------------------------------------------------------------- dossiê, contrato e cadastros
class Cadastro(BaseModel):
    empresa: dict | None = None
    contabilidade: dict | None = None


class TextoContrato(BaseModel):
    texto: str | None = None


def _empresa_da_analise(aid: int) -> int:
    with db.tx() as con:
        r = con.execute("SELECT empresa_id FROM analises WHERE id=?", (aid,)).fetchone()
    if not r:
        raise HTTPException(404, "Análise não encontrada")
    return r["empresa_id"]


@app.get("/api/analises/{aid}/cadastro")
def dossie_cadastro(aid: int):
    from .reports import dossie
    return dossie.cadastro(_empresa_da_analise(aid))


@app.post("/api/analises/{aid}/cadastro")
def dossie_salvar_cadastro(aid: int, body: Cadastro):
    from .reports import dossie
    return dossie.salvar_cadastro(_empresa_da_analise(aid), body.empresa, body.contabilidade)


@app.get("/api/analises/{aid}/contrato")
def dossie_contrato(aid: int):
    from .reports import dossie
    try:
        return dossie.contrato(aid)
    except ValueError as e:
        raise HTTPException(400, str(e)) from e


@app.post("/api/analises/{aid}/contrato")
def dossie_salvar_contrato(aid: int, body: TextoContrato):
    from .reports import dossie
    return dossie.salvar_contrato(aid, body.texto)


@app.post("/api/analises/{aid}/contrato/{formato}")
def dossie_contrato_arquivo(aid: int, formato: str):
    from .reports import dossie
    if formato not in ("pdf", "doc"):
        raise HTTPException(400, "Formato inválido.")
    fn = dossie.contrato_pdf if formato == "pdf" else dossie.contrato_doc
    return {"job": _job(lambda progress: fn(aid), doc=True)}


@app.post("/api/analises/{aid}/dossie")
def dossie_pdf(aid: int):
    from .reports import dossie
    return {"job": _job(lambda progress: dossie.dossie_pdf(aid, progress), doc=True)}


@app.post("/api/analises/{aid}/efd-retificadas")
def efd_retificadas(aid: int, periodo: str | None = None):
    """Gera o ZIP com a EFD-Contribuições corrigida de cada mês refeito, ou só o .txt de um mês (periodo=AAAA-MM)."""
    from .reports.efd_retificada import gerar
    _exigir_liquido(aid)
    if periodo and not re.fullmatch(r"\d{4}-\d{2}", periodo):
        raise HTTPException(400, "Mês inválido.")
    return {"job": _job(lambda progress: gerar(aid, progress=progress, periodo=periodo), rapido=bool(periodo))}


class RespostaApuracao(BaseModel):
    pergunta: str
    valor: str   # vazio apaga a resposta


@app.post("/api/empresas/{eid}/apuracao/resposta")
def responder_apuracao(eid: int, body: RespostaApuracao, request: Request):
    """Guarda o que nenhum arquivo do cliente diz (quem recebe o aluguel). Vale na próxima análise."""
    if body.pergunta != "aluguel" or body.valor not in ("EMPRESA", "PESSOA", ""):
        raise HTTPException(400, "Resposta inválida.")
    with db.tx() as con:
        if not con.execute("SELECT 1 FROM empresas WHERE id=?", (eid,)).fetchone():
            raise HTTPException(404, "Empresa não encontrada")
        usuario = getattr(request.state, "usuario", None)
        con.execute("DELETE FROM apuracao_respostas WHERE empresa_id=? AND pergunta=?", (eid, body.pergunta))
        if body.valor:
            con.execute("INSERT INTO apuracao_respostas (empresa_id, pergunta, valor, usuario) VALUES (?,?,?,?)",
                        (eid, body.pergunta, body.valor, usuario.get("nome") if isinstance(usuario, dict) else None))
        con.execute("UPDATE analises SET desatualizada=1 WHERE empresa_id=?", (eid,))
    return {"ok": True}


@app.post("/api/empresas/{eid}/cadastro/abrir")
def abrir_cadastro(eid: int, request: Request):
    return _abrir(gerar_excel_cadastro(eid), request)


@app.post("/api/abrir-pasta")
def abrir_pasta():
    pasta = config.DATA_DIR / "relatorios"
    pasta.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win"):
        try:
            os.startfile(str(pasta))  # noqa: S606
        except OSError:
            subprocess.Popen(["explorer", str(pasta)])
    return {"pasta": str(pasta)}


@app.get("/api/relatorios/{nome}")
def baixar_relatorio(nome: str):
    """Entrega o relatório pela própria janela: vai para a pasta Downloads, mesmo quando o Windows não abre o Excel."""
    pasta = (config.DATA_DIR / "relatorios").resolve()
    p = (pasta / nome).resolve()
    if p.parent != pasta or not p.is_file():
        raise HTTPException(404, "Relatório não encontrado.")
    return FileResponse(p, filename=p.name)


# ------------------------------------------------------------------------- consulta de NCM (IBS/CBS)
@app.get("/api/ncm/tabela")
def ncm_tabela():
    return consulta_ncm.info()


@app.get("/api/ncm/buscar")
def ncm_buscar(q: str):
    t = consulta_ncm.tabela()
    do_catalogo = []
    if not q.replace(".", "").replace(" ", "").isdigit():
        for x in catalogo.buscar(q):
            if t.ncm_vigente(x["ncm"], __import__("datetime").date.today().isoformat()):
                do_catalogo.append({"ncm": x["ncm"], "descricao": consulta_ncm._limpa(t.ncm[x["ncm"]][0]),
                                    "produto": x["descricao"], "catalogo": True,
                                    "caminho": " > ".join(c["descricao"][:60] for c in t.caminho(x["ncm"])[:-1])})
    vistos = {x["ncm"] for x in do_catalogo}
    return do_catalogo + [x for x in t.buscar(q, sinonimos=carregar().sinonimos_ncm) if x["ncm"] not in vistos]


class Escolhas(BaseModel):
    lote: str
    escolhas: list[dict]


@app.post("/api/ncm/escolhas")
def ncm_escolhas(body: Escolhas, request: Request):
    u = request.state.usuario
    try:
        return {"linhas": consulta_lote.salvar_escolhas(body.lote, body.escolhas, u.get("nome") or "")}
    except ValueError as e:
        raise HTTPException(400, str(e))


class LoteRef(BaseModel):
    lote: str


@app.post("/api/ncm/planilha-cliente")
def ncm_planilha_cliente(body: LoteRef):
    try:
        return consulta_lote.planilha_cliente(body.lote)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/ncm/correcoes")
def ncm_correcoes():
    from .engine import correcoes
    return correcoes.listar()


@app.delete("/api/ncm/correcoes/{item_id}")
def ncm_correcoes_excluir(item_id: int):
    from .engine import correcoes
    correcoes.excluir(item_id)
    return {"ok": True}


# ------------------------------------------------------------------------- precificação
@app.get("/api/precificacao/clientes")
def prec_clientes():
    return {"clientes": precificacao.clientes(), "regimes": precificacao.REGIMES}


@app.post("/api/precificacao/clientes")
def prec_salvar_cliente(body: dict):
    try:
        return precificacao.salvar_cliente(body)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.delete("/api/precificacao/clientes/{cid}")
def prec_excluir_cliente(cid: int):
    precificacao.excluir_cliente(cid)
    return {"ok": True}


class PrecItem(BaseModel):
    cliente_id: int
    item: dict
    margem: float | None = None


@app.post("/api/precificacao/calcular")
def prec_calcular(body: PrecItem):
    c = precificacao.cliente(body.cliente_id)
    if not c:
        raise HTTPException(404, "Cliente não encontrado.")
    try:
        return precificacao.calcular(c, body.item, body.margem)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/precificacao/entradas")
async def prec_entradas(files: list[UploadFile], cliente_id: int | None = None, por_produto: bool | None = None):
    destino = config.DATA_DIR / "uploads" / ("prec-" + uuid.uuid4().hex[:8])
    destino.mkdir(parents=True)
    caminhos = []
    for f in files:
        nome = Path(f.filename or "arquivo").name
        with (destino / nome).open("wb") as out:
            while chunk := await f.read(1024 * 1024):
                out.write(chunk)
        caminhos.append(destino / nome)
    try:
        r = precificacao.precificar_entradas(caminhos, cliente_id, por_produto)
    except ValueError as e:
        raise HTTPException(400, str(e))
    r["pasta"] = destino.name
    return r


class PrecPasta(BaseModel):
    pasta: str
    cliente_id: int
    por_produto: bool | None = None


@app.post("/api/precificacao/entradas/recalcular")
def prec_recalcular(body: PrecPasta):
    pasta = (config.DATA_DIR / "uploads" / "".join(c for c in body.pasta if c.isalnum() or c == "-")).resolve()
    if not pasta.is_dir():
        raise HTTPException(404, "Arquivos não encontrados. Envie as notas de novo.")
    try:
        return dict(precificacao.precificar_entradas(sorted(pasta.iterdir()), body.cliente_id, body.por_produto),
                    pasta=pasta.name)
    except ValueError as e:
        raise HTTPException(400, str(e))


class SalvarCatalogo(BaseModel):
    lote: str
    indices: list[int] | None = None


@app.post("/api/ncm/catalogo/salvar")
def ncm_catalogo_salvar(body: SalvarCatalogo):
    return {"salvos": catalogo.salvar_lote(body.lote, body.indices)}


@app.post("/api/ncm/catalogo/descartar")
def ncm_catalogo_descartar(body: SalvarCatalogo):
    return {"salvos": catalogo.salvar_lote(body.lote, [])}


@app.get("/api/ncm/catalogo")
def ncm_catalogo(q: str = "", pagina: int = 1):
    return catalogo.listar(q, pagina)


@app.delete("/api/ncm/catalogo/{item_id}")
def ncm_catalogo_excluir(item_id: int):
    catalogo.excluir(item_id)
    return {"ok": True}


@app.get("/api/ncm/consulta")
def ncm_consulta(ncm: str, descricao: str = "", data: str | None = None, valor: str = ""):
    r = consulta_ncm.consultar(ncm, descricao, data or None, carregar())
    if valor and r.get("sugestao"):
        t = consulta_ncm.tabela()
        c = t.classificacao(r["sugestao"]["cclasstrib"], r["data"])
        v = valor.replace(".", "").replace(",", ".") if "," in valor else valor
        calc = consulta_ncm.calcular(t, dict(c, codigo=r["sugestao"]["cclasstrib"]), v, r["data"])
        r["calculo"] = {"base": float(calc["base"]),
                        "valores": {k: (None if x is None else float(x)) for k, x in calc["valores"].items()}}
    return r


@app.post("/api/ncm/lote")
async def ncm_lote(files: list[UploadFile], data: str = ""):
    destino = config.DATA_DIR / "uploads" / ("ncm-" + uuid.uuid4().hex[:8])
    destino.mkdir(parents=True)
    caminhos = []
    for f in files:
        nome = Path(f.filename or "arquivo").name
        with (destino / nome).open("wb") as out:
            while chunk := await f.read(1024 * 1024):
                out.write(chunk)
        caminhos.append(destino / nome)
    return {"job": _job(lambda progress: consulta_lote.processar(caminhos, data or None, progress))}


@app.post("/api/comparar")
async def comparar_notas(a: list[UploadFile], b: list[UploadFile], cnpj: str = "", de: str = "", ate: str = ""):
    """Compara duas listas de notas (planilhas, planilha do DF-e, SPED ou XMLs): o que está numa e falta na outra."""
    destino = config.DATA_DIR / "uploads" / ("cmp-" + uuid.uuid4().hex[:8])
    lados = {}
    for lado, arquivos in (("a", a), ("b", b)):
        pasta = destino / lado
        pasta.mkdir(parents=True)
        caminhos = []
        for f in arquivos:
            nome = Path(f.filename or "arquivo").name
            with (pasta / nome).open("wb") as out:
                while chunk := await f.read(1024 * 1024):
                    out.write(chunk)
            caminhos.append(pasta / nome)
        lados[lado] = caminhos

    def rodar(progress):
        from .engine import comparar
        notas, nomes = {}, {}
        for i, lado in enumerate(("a", "b")):
            progress(f"Lendo a lista {lado.upper()}", 0.1 + 0.4 * i)
            ns, tipos = [], []
            for p in lados[lado]:
                lidos, tipo = comparar.ler(p)
                ns += lidos
                tipos.append(f"{p.name} ({tipo})")
            notas[lado], nomes[lado] = ns, "; ".join(tipos)
        progress("Comparando", 0.9)
        r = comparar.comparar(notas["a"], notas["b"], cnpj, de or None, ate or None)
        x = comparar.gerar_excel(r, nomes["a"], nomes["b"], config.DATA_DIR / "relatorios")
        copias.guardar(lados["a"] + lados["b"], [x])
        return {**r, "nome_a": nomes["a"], "nome_b": nomes["b"], "excel": {"nome": x.name, "caminho": str(x)}}
    return {"job": _job(rodar)}


@app.post("/api/validar-sped")
async def validar_sped(arquivo: UploadFile, corrigir: bool = True):
    """Pré-validação da EFD ICMS/IPI no padrão do PVA e correção automática do que tem correção pela regra."""
    destino = config.DATA_DIR / "uploads" / ("val-" + uuid.uuid4().hex[:8])
    destino.mkdir(parents=True)
    nome = Path(arquivo.filename or "sped.txt").name
    with (destino / nome).open("wb") as out:
        while chunk := await arquivo.read(1024 * 1024):
            out.write(chunk)
    return {"job": _job(lambda progress: _validar_sped(destino, nome, corrigir, {}, progress))}


class EscolhasValidacao(BaseModel):
    escolhas: dict[str, dict]
    corrigir: bool = True


@app.post("/api/validar-sped/{lote}/escolhas")
def validar_sped_escolhas(lote: str, body: EscolhasValidacao):
    """Valida de novo o mesmo arquivo com as correções escolhidas na tela para as notas que o programa não corrigiu
    sozinho (chave certa, nota cancelada, número inutilizado, CST 20/70 sem redução, CFOP trocado de UF)."""
    import re as _re
    from .engine import correcao_validacao as cv
    destino = config.DATA_DIR / "uploads" / lote
    if not _re.fullmatch(r"val-[0-9a-f]{8}", lote) or not destino.is_dir():
        raise HTTPException(404, "Validação não encontrada: escolha o arquivo e valide de novo.")
    arqs = [p for p in destino.iterdir() if p.is_file()]
    if len(arqs) != 1:
        raise HTTPException(404, "Validação não encontrada: escolha o arquivo e valide de novo.")
    prob = cv.conferir_escolhas(body.escolhas)
    if prob:
        raise HTTPException(400, prob)
    return {"job": _job(lambda progress: _validar_sped(destino, arqs[0].name, body.corrigir, body.escolhas, progress,
                                                       da_tela=True))}


@app.get("/api/validar-sped/{lote}/nota")
def validar_sped_nota(lote: str, ref: str):
    """Itens da nota para corrigir na tela: os C170 do arquivo ou, na NF-e própria sem C170, os itens do XML."""
    import re as _re
    from .engine import correcao_validacao as cv
    from .engine.validador_sped import campos, g, ler
    destino = config.DATA_DIR / "uploads" / lote
    if not _re.fullmatch(r"val-[0-9a-f]{8}", lote) or not destino.is_dir():
        raise HTTPException(404, "Validação não encontrada: escolha o arquivo e valide de novo.")
    arqs = [p for p in destino.iterdir() if p.is_file()]
    if len(arqs) != 1:
        raise HTTPException(404, "Validação não encontrada: escolha o arquivo e valide de novo.")
    L = campos(ler(arqs[0])[0])
    feito, L1 = _saida_validada(arqs[0].name), []
    if feito.is_file():
        L1 = campos(ler(feito)[0])
        if not L1 or any(g(L1[0], n) != g(L[0], n) for n in (4, 5, 7)):                # outro arquivo com o mesmo nome (outra empresa ou outro mês)
            L1 = []
    with db.tx() as con:
        emp = con.execute("SELECT id FROM empresas WHERE cnpj=?", (g(L[0], 7),)).fetchone()
        return cv.itens_como_ficou(L, L1, ref, con, emp["id"] if emp else None)


@app.get("/api/validar-sped/{lote}/nota-sefaz")
def validar_sped_nota_sefaz(lote: str, chave: str):
    """Itens da nota da SEFAZ (planilha do DF-e ou XML) que não está no arquivo validado."""
    import re as _re
    from .engine import sefaz_sped
    from .engine.validador_sped import campos, g, ler
    destino = config.DATA_DIR / "uploads" / lote
    if not _re.fullmatch(r"val-[0-9a-f]{8}", lote) or not destino.is_dir():
        raise HTTPException(404, "Validação não encontrada: escolha o arquivo e valide de novo.")
    arqs = [p for p in destino.iterdir() if p.is_file()]
    if len(arqs) != 1:
        raise HTTPException(404, "Validação não encontrada: escolha o arquivo e valide de novo.")
    cnpj = g(campos(ler(arqs[0])[0][:1])[0], 7)
    with db.tx() as con:
        emp = con.execute("SELECT id FROM empresas WHERE cnpj=?", (cnpj,)).fetchone()
        return sefaz_sped.itens_da_sefaz(con, emp["id"], chave) if emp else dict(itens=[], motivo="Empresa não cadastrada.")


_re_nome = __import__("re").compile(r"((_validado|_validacao)(\s*\(\d+\))?)+$")


def _saida_validada(nome: str) -> Path:
    """Arquivo corrigido que a validação grava para o arquivo recebido (sem "_validado_validado (3)" no nome)."""
    base = _re_nome.sub("", Path(nome).stem) or Path(nome).stem
    return config.DATA_DIR / "relatorios" / f"{base}_validado.txt"


def _validar_sped(destino: Path, nome: str, corrigir: bool, escolhas: dict, progress, da_tela: bool = False):
    from .engine import correcao_validacao as cv
    from .engine import itens_sefaz, sefaz_sped, uso_consumo
    from .engine.validador_sped import campos, g, ler
    entrada = destino / nome
    progress("Lendo o arquivo", 0.1)
    brutas, _, _ = ler(entrada)
    z = campos(brutas[:1])[0] if brutas else []
    if not z or z[0] != "0000":
        raise ValueError("O arquivo não é uma EFD ICMS/IPI (a primeira linha tem de ser o registro 0000).")
    progress("Validando e corrigindo", 0.4)
    saida = _saida_validada(nome)
    pasta = saida.parent
    # código de receita do E116 informado na tela num mês: fica lembrado para os próximos meses da empresa
    lembrar = config.DATA_DIR / "codigos_receita.json"
    try:
        memo = json.loads(lembrar.read_text(encoding="utf-8")) if lembrar.exists() else {}
    except ValueError:
        memo = {}
    escolhas = dict(escolhas)
    for k, e in list(escolhas.items()):
        if k.startswith("E116#") and e.get("acao") == "cod_rec" and not e.get("lembrado"):
            memo.setdefault(g(z, 7), {})[k[5:]] = "".join(ch for ch in str(e.get("codigo")) if ch.isdigit())
            lembrar.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
    for rec, cod in memo.get(g(z, 7), {}).items():
        escolhas.setdefault(f"E116#{rec}", {"acao": "cod_rec", "codigo": cod, "lembrado": True})
    # ajustes da tela de uma validação anterior do mesmo CNPJ e mês voltam sozinhos (só para a nota que não mudou)
    L0 = campos(brutas)
    # (só ao subir o arquivo: depois disso a tela já tem todos, e o que a pessoa tirou não pode voltar)
    lembradas = 0
    if not da_tela:
        escolhas, lembradas = cv.escolhas_lembradas(L0, escolhas)
        do_sefaz = {**sefaz_sped.lembradas(L0), **itens_sefaz.lembradas(g(z, 7), sefaz_sped.periodo(L0))}
        escolhas, lembradas = {**do_sefaz, **escolhas}, lembradas + len(do_sefaz)
    with db.tx() as con:
        emp = con.execute("SELECT id FROM empresas WHERE cnpj=?", (g(z, 7),)).fetchone()
        r = cv.validar_e_corrigir(entrada, saida, con, emp["id"] if emp else None, escolhas, com_sefaz=True)
        r["uso_consumo"] = uso_consumo.analisar(*r["linhas"], escolhas, con, emp["id"] if emp else None)
    sefaz_sped.guardar(r["linhas"][1], escolhas, r["sefaz_notas"])
    cv.guardar_escolhas(L0, {k: e for k, e in escolhas.items() if not k.startswith("E116#")})
    progress("Arquivo corrigido gravado; gerando o relatório em Excel", 0.9)
    x = cv.gerar_excel(r, f"{saida.stem.removesuffix('_validado')}.txt", pasta)
    out = cv.resumo_api(r, x, saida if corrigir else None)
    copias.guardar([entrada], [saida, x] if corrigir else [x])
    out["lote"] = destino.name
    out["escolhas"] = {k: e for k, e in escolhas.items() if not (k.startswith("E116#") and e.get("lembrado"))
                       and not k.startswith("UCF#")}          # o fornecedor marcado já ficou na memória dele
    out["escolhas_lembradas"] = lembradas
    out["empresa"] = g(z, 6)
    out["cnpj"] = g(z, 7)
    out["periodo"] = f"{g(z, 4)[2:4]}/{g(z, 4)[4:]}" if len(g(z, 4)) == 8 else ""
    out["assinado"] = b"SBRCAAEPDR" in entrada.read_bytes()[-200000:]
    return out


class PreviaNcm(BaseModel):
    lote: str
    idx: int
    ncm: str


class SugerirNcm(BaseModel):
    lote: str
    idx: int


@app.post("/api/ncm/sugerir")
def ncm_sugerir(body: SugerirNcm):
    try:
        return consulta_lote.sugerir_ncm(body.lote, body.idx)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.post("/api/ncm/previa")
def ncm_previa(body: PreviaNcm):
    try:
        return consulta_lote.previa_ncm(body.lote, body.idx, body.ncm)
    except ValueError as e:
        raise HTTPException(400, str(e))


@app.get("/api/ncm/lotes")
def ncm_lotes():
    return consulta_lote.listar_lotes()


@app.post("/api/ncm/lotes/{lote}/reanalisar")
def ncm_lote_reanalisar(lote: str):
    try:
        consulta_lote._ler_lote(lote)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return {"job": _job(lambda progress: consulta_lote.reanalisar(lote, progress))}


@app.delete("/api/ncm/lotes/{lote}")
def ncm_lote_excluir(lote: str):
    try:
        consulta_lote.excluir_lote(lote)
    except ValueError as e:
        raise HTTPException(404, str(e))
    return {"ok": True}


@app.post("/api/ncm/lote/caminhos")
def ncm_lote_caminhos(body: Caminhos, data: str = ""):
    paths = [Path(p) for p in body.caminhos if p]
    faltando = [str(p) for p in paths if not p.exists()]
    if faltando:
        raise HTTPException(400, f"Não encontrado: {', '.join(faltando)}")
    return {"job": _job(lambda progress: consulta_lote.processar(paths, data or None, progress))}


class Nome(BaseModel):
    nome: str


@app.post("/api/relatorios/abrir")
def abrir_relatorio_nome(body: Nome, request: Request):
    pasta = (config.DATA_DIR / "relatorios").resolve()
    p = (pasta / body.nome).resolve()
    if p.parent != pasta or not p.is_file():
        raise HTTPException(404, "Relatório não encontrado.")
    return _abrir(p, request)


@app.exception_handler(Exception)
async def erro(_, exc: Exception):
    traceback.print_exc()
    return JSONResponse(status_code=500, content={"detail": str(exc)})


@app.middleware("http")
async def sem_cache_da_tela(request, call_next):
    """A página principal nunca fica em cache: depois de atualizar o programa, a janela mostra a tela nova."""
    resp = await call_next(request)
    caminho = request.url.path
    if not caminho.startswith("/api") and not caminho.startswith("/assets/"):
        resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


if config.FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(config.FRONTEND_DIR), html=True), name="frontend")
