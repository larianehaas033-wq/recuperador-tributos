"""Login, permissões e acesso de outros computadores."""
import os
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("RECUPERADOR_DATA", str(Path(tempfile.mkdtemp()) / "dados"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import auth, db  # noqa: E402
from app.main import app  # noqa: E402

LOCAL = ("127.0.0.1", 50000)
REMOTO = ("192.168.0.20", 50000)


@pytest.fixture()
def limpo():
    with db.tx() as con:
        con.execute("DELETE FROM sessoes"); con.execute("DELETE FROM usuarios")
    yield
    with db.tx() as con:
        con.execute("DELETE FROM sessoes"); con.execute("DELETE FROM usuarios")


def test_senha_guardada_so_como_hash():
    h = auth.hash_senha("Segredo123")
    assert "Segredo123" not in h and auth.conferir_senha("Segredo123", h) and not auth.conferir_senha("x", h)


def test_sem_usuarios_so_o_proprio_computador_entra(limpo):
    assert TestClient(app, client=LOCAL).get("/api/status").status_code == 200
    r = TestClient(app, client=REMOTO).get("/api/status")
    assert r.status_code == 401


def test_fluxo_admin_usuario_comum_e_rede(limpo):
    local = TestClient(app, client=LOCAL)
    r = local.post("/api/usuarios", json={"nome": "Lariane", "login": "Lariane", "senha": "senha1234"})
    assert r.status_code == 200 and r.json()["admin"] and not r.json()["trocar_senha"]
    # com usuário criado, até o próprio computador pede login (o cookie do primeiro já veio)
    assert local.get("/api/status").status_code == 200
    assert TestClient(app, client=LOCAL).get("/api/status").status_code == 401
    # admin cria usuária comum com senha provisória
    assert local.post("/api/usuarios", json={"nome": "Maria", "login": "maria", "senha": "provisoria1"}).status_code == 200
    remoto = TestClient(app, client=REMOTO)
    assert remoto.post("/api/auth/login", json={"login": "maria", "senha": "errada"}).status_code == 401
    r = remoto.post("/api/auth/login", json={"login": "MARIA", "senha": "provisoria1"})
    assert r.status_code == 200 and r.json()["usuario"]["trocar_senha"]
    est = remoto.get("/api/auth/estado").json()
    assert est["logado"] and not est["local"]
    assert remoto.get("/api/status").json()["remoto"] is True
    # usuária comum: consulta sim; configurações, exclusões e usuários não
    assert remoto.get("/api/ncm/consulta?ncm=10063021").status_code == 200
    assert remoto.post("/api/configuracoes", json={"catalogo_automatico": True}).status_code == 403
    assert remoto.delete("/api/empresas/1").status_code == 403
    assert remoto.get("/api/usuarios").status_code == 403
    # de outro computador, nada que abra pasta ou janela no servidor
    assert remoto.post("/api/selecionar").status_code == 403
    assert remoto.post("/api/importar", json={"caminhos": ["C:/"]}).status_code == 403
    # troca a senha provisória
    assert remoto.post("/api/auth/senha", json={"atual": "provisoria1", "nova": "minhasenha9"}).status_code == 200
    assert not remoto.get("/api/auth/estado").json()["usuario"]["trocar_senha"]
    remoto.post("/api/auth/logout")
    assert remoto.get("/api/status").status_code == 401


def test_bloqueio_apos_senhas_erradas(limpo):
    auth.criar_usuario("Ana", "ana", "senha1234", admin=False)
    c = TestClient(app, client=REMOTO)
    for _ in range(5):
        assert c.post("/api/auth/login", json={"login": "ana", "senha": "nao"}).status_code == 401
    r = c.post("/api/auth/login", json={"login": "ana", "senha": "senha1234"})
    assert r.status_code == 401 and "bloqueado" in r.json()["detail"]


def test_nao_fica_sem_administrador(limpo):
    local = TestClient(app, client=LOCAL)
    uid = local.post("/api/usuarios", json={"nome": "Lariane", "login": "lari", "senha": "senha1234"}).json()["id"]
    r = local.put(f"/api/usuarios/{uid}", json={"admin": False})
    assert r.status_code == 400


def test_rede_exige_admin_criado(limpo):
    assert TestClient(app, client=LOCAL).post("/api/rede/ativar").status_code == 400


def test_perfil_novo_vale_sem_entrar_de_novo_e_versao_aparece_antes_do_login(limpo):
    """A usuária virou administrador com a tela aberta: o status já devolve o perfil novo e ela pode atualizar."""
    from app import config
    local = TestClient(app, client=LOCAL)
    local.post("/api/usuarios", json={"nome": "Lariane", "login": "lari", "senha": "senha1234"})
    uid = local.post("/api/usuarios", json={"nome": "Joana", "login": "joana", "senha": "provisoria1"}).json()["id"]
    remoto = TestClient(app, client=REMOTO)
    assert remoto.get("/api/auth/estado").json()["versao_programa"] == config.VERSION
    remoto.post("/api/auth/login", json={"login": "joana", "senha": "provisoria1"})
    assert remoto.get("/api/status").json()["usuario"]["admin"] is False
    assert remoto.post("/api/atualizar-programa").status_code == 403
    assert local.put(f"/api/usuarios/{uid}", json={"admin": True}).status_code == 200
    assert remoto.get("/api/status").json()["usuario"]["admin"] is True
    assert remoto.get("/api/usuarios").status_code == 200


def test_atalho_baixado_sem_login_troca_icone_do_atalho_do_edge(limpo):
    auth.criar_usuario("Lariane", "lari", "senha1234", admin=True)
    remoto = TestClient(app, client=REMOTO)
    vbs = remoto.get("/api/rede/atalho")
    assert vbs.status_code == 200 and "velho.IconLocation" in vbs.text
    assert remoto.get("/fiscal.ico").content[:4] == b"\x00\x00\x01\x00"
