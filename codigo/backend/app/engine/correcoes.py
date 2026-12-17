"""Correções do cadastro de produtos escolhidas na Consulta de NCM.

Cada correção vale para o cliente (CNPJ do emitente) e o produto (descrição + NCM que veio no arquivo). Na próxima
consulta, o produto já aparece com o NCM e o cClassTrib escolhidos, como "Confirmado". As correções viram a planilha
que vai para o cliente atualizar o sistema dele (e para o escritório ajustar o Domínio, se for o caso).
"""
from __future__ import annotations

from .. import db
from .catalogo import chave


def buscar(cnpj: str, descricao: str, ncm_informado: str) -> dict | None:
    with db.tx() as con:
        r = con.execute("SELECT * FROM correcoes_produtos WHERE desc_norm=? AND ncm_informado=? AND cnpj IN (?, '') "
                        "ORDER BY cnpj DESC LIMIT 1", (chave(descricao), ncm_informado, cnpj or "")).fetchone()
    return dict(r) if r else None


def salvar(cnpj: str, empresa: str, codigo: str, descricao: str, ncm_informado: str, ncm_correto: str,
           cclasstrib: str, usuario: str) -> None:
    with db.tx() as con:
        con.execute(
            "INSERT INTO correcoes_produtos (cnpj, empresa, codigo, descricao, desc_norm, ncm_informado, ncm_correto, "
            "cclasstrib, usuario) VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(cnpj, desc_norm, ncm_informado) DO UPDATE SET "
            # correção diferente da que foi enviada: precisa ir de novo para o cliente
            "enviado_em=CASE WHEN ncm_correto=excluded.ncm_correto AND cclasstrib=excluded.cclasstrib "
            "THEN enviado_em ELSE NULL END, "
            "ncm_correto=excluded.ncm_correto, cclasstrib=excluded.cclasstrib, "
            "usuario=COALESCE(NULLIF(excluded.usuario, ''), usuario), "
            "codigo=excluded.codigo, criado_em=CURRENT_TIMESTAMP",
            (cnpj or "", empresa or "", codigo or "", descricao, chave(descricao), ncm_informado, ncm_correto,
             cclasstrib, usuario or ""))


def listar(cnpj: str | None = None) -> list[dict]:
    with db.tx() as con:
        if cnpj is None:
            return db.rows(con, "SELECT * FROM correcoes_produtos ORDER BY id DESC")
        return db.rows(con, "SELECT * FROM correcoes_produtos WHERE cnpj=? ORDER BY descricao", (cnpj,))


def excluir(item_id: int) -> None:
    with db.tx() as con:
        con.execute("DELETE FROM correcoes_produtos WHERE id=?", (item_id,))


def marcar_enviado(cnpj: str, descricao: str, ncm_informado: str, quando: str) -> None:
    with db.tx() as con:
        con.execute("UPDATE correcoes_produtos SET enviado_em=? WHERE cnpj=? AND desc_norm=? AND ncm_informado=?",
                    (quando, cnpj or "", chave(descricao), ncm_informado))
