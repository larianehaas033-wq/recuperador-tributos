"""Catálogo de produtos: descrições reais (das planilhas e XMLs importados na Consulta de NCM) ligadas ao NCM.

Serve para a busca por nome achar o NCM do jeito que o produto aparece no dia a dia ("COXA SOBRECOXA SADIA 1KG")
e para preencher o NCM de planilhas que só têm código e descrição. Fica só neste computador.
"""
from __future__ import annotations

import json
import uuid

from .. import config, db
from .comum import norm

PENDENTES = config.DATA_DIR / "uploads" / "catalogo_pendente"


def _termos(texto: str) -> list[str]:
    from .consulta_ncm import PALAVRAS_VAZIAS, _raiz
    return [_raiz(t) for t in norm(texto).split() if t not in PALAVRAS_VAZIAS and len(t) > 1]


def chave(descricao: str) -> str:
    return " ".join(norm(descricao).split())


def existentes(pares: set[tuple[str, str]]) -> set[tuple[str, str]]:
    if not pares:
        return set()
    with db.tx() as con:
        tem = {(r["desc_norm"], r["ncm"]) for r in con.execute("SELECT desc_norm, ncm FROM catalogo_produtos")}
    return pares & tem


def guardar_pendentes(novos: list[dict]) -> str:
    PENDENTES.mkdir(parents=True, exist_ok=True)
    lote = uuid.uuid4().hex[:10]
    (PENDENTES / f"{lote}.json").write_text(json.dumps(novos, ensure_ascii=False), encoding="utf-8")
    return lote


def pendentes(lote: str) -> list[dict]:
    p = PENDENTES / f"{''.join(c for c in lote if c.isalnum())}.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else []


def salvar(itens: list[dict]) -> int:
    n = 0
    with db.tx() as con:
        for it in itens:
            if not it.get("descricao") or len(it.get("ncm") or "") != 8:
                continue
            cur = con.execute(
                "INSERT INTO catalogo_produtos (codigo, descricao, desc_norm, ncm, cclasstrib, origem, empresa) "
                "VALUES (?,?,?,?,?,?,?) ON CONFLICT(desc_norm, ncm) DO UPDATE SET vezes = vezes + 1",
                (it.get("codigo") or "", it["descricao"].strip(), chave(it["descricao"]), it["ncm"],
                 it.get("cclasstrib") or "", it.get("origem") or "", it.get("empresa") or ""))
            n += cur.rowcount
    return n


def salvar_lote(lote: str, indices: list[int] | None = None) -> int:
    itens = pendentes(lote)
    if indices is not None:
        itens = [itens[i] for i in indices if 0 <= i < len(itens)]
    n = salvar(itens)
    p = PENDENTES / f"{''.join(c for c in lote if c.isalnum())}.json"
    p.unlink(missing_ok=True)
    return n


def ncm_de(descricao: str, codigo: str = "") -> str | None:
    """NCM de um produto já catalogado: pela descrição exata; se não achar, pelo código do produto."""
    with db.tx() as con:
        r = con.execute("SELECT ncm FROM catalogo_produtos WHERE desc_norm=? ORDER BY vezes DESC LIMIT 1",
                        (chave(descricao),)).fetchone()
        if not r and codigo:
            r = con.execute("SELECT ncm FROM catalogo_produtos WHERE codigo=? ORDER BY vezes DESC LIMIT 1",
                            (codigo,)).fetchone()
    return r["ncm"] if r else None


def buscar(texto: str, limite: int = 15) -> list[dict]:
    termos = _termos(texto)
    if not termos:
        return []
    sql = "SELECT descricao, ncm, codigo, vezes FROM catalogo_produtos WHERE " + \
          " AND ".join("(' ' || desc_norm) LIKE ?" for _ in termos) + " ORDER BY vezes DESC, descricao LIMIT ?"
    with db.tx() as con:
        return db.rows(con, sql, [f"% {t}%" for t in termos] + [limite])


def listar(q: str = "", pagina: int = 1, por_pagina: int = 50) -> dict:
    termos = _termos(q) if q else []
    where = " AND ".join("((' ' || desc_norm) LIKE ? OR ncm LIKE ? OR codigo = ?)" for _ in termos) or "1=1"
    params = []
    for t in termos:
        params += [f"% {t}%", f"{t}%", t]
    with db.tx() as con:
        total = con.execute(f"SELECT count(*) FROM catalogo_produtos WHERE {where}", params).fetchone()[0]
        linhas = db.rows(con, f"SELECT id, codigo, descricao, ncm, cclasstrib, origem, criado_em FROM catalogo_produtos "
                              f"WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
                         params + [por_pagina, (pagina - 1) * por_pagina])
    return {"total": total, "linhas": linhas}


def excluir(item_id: int) -> None:
    with db.tx() as con:
        con.execute("DELETE FROM catalogo_produtos WHERE id=?", (item_id,))
