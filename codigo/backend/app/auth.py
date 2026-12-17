"""Usuários, senhas e sessões para o acesso pela rede do escritório.

- Senha guardada só como hash PBKDF2-SHA256 com sal (nunca a senha em si).
- Sessão por cookie HttpOnly, válida por 12 horas.
- 5 senhas erradas seguidas bloqueiam o usuário por 10 minutos.
- Sem nenhum usuário cadastrado, só o próprio computador do programa entra (uso individual, como antes).
"""
from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from . import db

ITERACOES = 240_000
VALIDADE = timedelta(hours=12)
MAX_FALHAS = 5
BLOQUEIO = timedelta(minutes=10)
COOKIE = "rt_sessao"


def hash_senha(senha: str) -> str:
    sal = secrets.token_hex(16)
    h = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), bytes.fromhex(sal), ITERACOES).hex()
    return f"pbkdf2_sha256${ITERACOES}${sal}${h}"


def conferir_senha(senha: str, guardado: str) -> bool:
    try:
        _alg, it, sal, h = guardado.split("$")
        calc = hashlib.pbkdf2_hmac("sha256", senha.encode("utf-8"), bytes.fromhex(sal), int(it)).hex()
        return hmac.compare_digest(calc, h)
    except (ValueError, TypeError):
        return False


def validar_senha_nova(senha: str) -> None:
    if len(senha or "") < 8:
        raise ValueError("A senha precisa ter pelo menos 8 caracteres.")
    if senha.isdigit() or senha.isalpha():
        raise ValueError("Use letras e números na senha.")


def _agora() -> str:
    return datetime.now().isoformat(timespec="seconds")


def existem_usuarios() -> bool:
    with db.tx() as con:
        return con.execute("SELECT 1 FROM usuarios WHERE ativo=1 LIMIT 1").fetchone() is not None


def _publico(r) -> dict:
    return {"id": r["id"], "nome": r["nome"], "login": r["login"], "admin": bool(r["admin"]),
            "ativo": bool(r["ativo"]), "trocar_senha": bool(r["trocar_senha"]), "ultimo_acesso": r["ultimo_acesso"],
            "bloqueado": bool(r["bloqueado_ate"] and r["bloqueado_ate"] > _agora())}


def criar_usuario(nome: str, login: str, senha: str, admin: bool, trocar_senha: bool = True) -> dict:
    login = (login or "").strip().lower()
    if not login or not (nome or "").strip():
        raise ValueError("Informe nome e usuário.")
    validar_senha_nova(senha)
    with db.tx() as con:
        if con.execute("SELECT 1 FROM usuarios WHERE login=?", (login,)).fetchone():
            raise ValueError("Já existe um usuário com esse login.")
        cur = con.execute("INSERT INTO usuarios (nome, login, senha_hash, admin, trocar_senha) VALUES (?,?,?,?,?)",
                          (nome.strip(), login, hash_senha(senha), int(admin), int(trocar_senha)))
        return _publico(con.execute("SELECT * FROM usuarios WHERE id=?", (cur.lastrowid,)).fetchone())


def listar() -> list[dict]:
    with db.tx() as con:
        return [_publico(r) for r in con.execute("SELECT * FROM usuarios ORDER BY nome")]


def alterar(uid: int, dados: dict, quem: dict) -> dict:
    with db.tx() as con:
        u = con.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone()
        if not u:
            raise ValueError("Usuário não encontrado.")
        admins = con.execute("SELECT count(*) FROM usuarios WHERE admin=1 AND ativo=1").fetchone()[0]
        tira_admin = ("admin" in dados and not dados["admin"]) or ("ativo" in dados and not dados["ativo"])
        if u["admin"] and u["ativo"] and tira_admin and admins <= 1:
            raise ValueError("É preciso manter pelo menos um administrador ativo.")
        if "nome" in dados and dados["nome"].strip():
            con.execute("UPDATE usuarios SET nome=? WHERE id=?", (dados["nome"].strip(), uid))
        if "admin" in dados:
            con.execute("UPDATE usuarios SET admin=? WHERE id=?", (int(bool(dados["admin"])), uid))
        if "ativo" in dados:
            con.execute("UPDATE usuarios SET ativo=? WHERE id=?", (int(bool(dados["ativo"])), uid))
            if not dados["ativo"]:
                con.execute("DELETE FROM sessoes WHERE usuario_id=?", (uid,))
        if dados.get("senha"):
            validar_senha_nova(dados["senha"])
            con.execute("UPDATE usuarios SET senha_hash=?, trocar_senha=?, falhas=0, bloqueado_ate=NULL WHERE id=?",
                        (hash_senha(dados["senha"]), int(uid != quem.get("id")), uid))
            con.execute("DELETE FROM sessoes WHERE usuario_id=? AND usuario_id<>?", (uid, quem.get("id") or 0))
        if dados.get("desbloquear"):
            con.execute("UPDATE usuarios SET falhas=0, bloqueado_ate=NULL WHERE id=?", (uid,))
        return _publico(con.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone())


def excluir(uid: int, quem: dict) -> None:
    if uid == quem.get("id"):
        raise ValueError("Você não pode excluir o próprio usuário.")
    with db.tx() as con:
        u = con.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone()
        if u and u["admin"] and con.execute("SELECT count(*) FROM usuarios WHERE admin=1 AND ativo=1").fetchone()[0] <= 1:
            raise ValueError("É preciso manter pelo menos um administrador ativo.")
        con.execute("DELETE FROM usuarios WHERE id=?", (uid,))


def entrar(login: str, senha: str, ip: str) -> tuple[str, dict]:
    login = (login or "").strip().lower()
    erro = None
    with db.tx() as con:   # o erro só é levantado depois do commit, senão a contagem de falhas se perde
        u = con.execute("SELECT * FROM usuarios WHERE login=?", (login,)).fetchone()
        if not u or not u["ativo"]:
            hash_senha("tempo-constante")  # não revela se o usuário existe
            erro = "Usuário ou senha incorretos."
        elif u["bloqueado_ate"] and u["bloqueado_ate"] > _agora():
            erro = ("Usuário bloqueado por senhas erradas. Tente em alguns minutos ou peça ao administrador para "
                    "desbloquear.")
        elif not conferir_senha(senha or "", u["senha_hash"]):
            falhas = (u["falhas"] or 0) + 1
            ate = (datetime.now() + BLOQUEIO).isoformat(timespec="seconds") if falhas >= MAX_FALHAS else None
            con.execute("UPDATE usuarios SET falhas=?, bloqueado_ate=? WHERE id=?",
                        (0 if ate else falhas, ate, u["id"]))
            erro = "Usuário ou senha incorretos."
        else:
            token = secrets.token_urlsafe(32)
            con.execute("UPDATE usuarios SET falhas=0, bloqueado_ate=NULL, ultimo_acesso=? WHERE id=?",
                        (_agora(), u["id"]))
            con.execute("DELETE FROM sessoes WHERE expira_em < ?", (_agora(),))
            con.execute("INSERT INTO sessoes (token, usuario_id, expira_em, ip) VALUES (?,?,?,?)",
                        (hashlib.sha256(token.encode()).hexdigest(), u["id"],
                         (datetime.now() + VALIDADE).isoformat(timespec="seconds"), ip))
            usuario = _publico(u)
    if erro:
        raise PermissionError(erro)
    return token, usuario


def sessao(token: str | None) -> dict | None:
    if not token:
        return None
    with db.tx() as con:
        r = con.execute("SELECT u.* FROM sessoes s JOIN usuarios u ON u.id=s.usuario_id WHERE s.token=? "
                        "AND s.expira_em > ? AND u.ativo=1", (hashlib.sha256(token.encode()).hexdigest(),
                                                               _agora())).fetchone()
        return _publico(r) if r else None


def sair(token: str | None) -> None:
    if token:
        with db.tx() as con:
            con.execute("DELETE FROM sessoes WHERE token=?", (hashlib.sha256(token.encode()).hexdigest(),))


def trocar_propria_senha(uid: int, atual: str, nova: str) -> None:
    with db.tx() as con:
        u = con.execute("SELECT * FROM usuarios WHERE id=?", (uid,)).fetchone()
        if not u or not conferir_senha(atual or "", u["senha_hash"]):
            raise PermissionError("Senha atual incorreta.")
        validar_senha_nova(nova)
        con.execute("UPDATE usuarios SET senha_hash=?, trocar_senha=0 WHERE id=?", (hash_senha(nova), uid))
