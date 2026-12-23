"""Abre o Recuperador de Tributos: sobe a API local e abre a janela própria do programa.

A janela usa o Microsoft Edge em modo aplicativo (sem barra de endereço, abas ou favoritos), que já vem
instalado em todo Windows 10 e 11. Fechando a janela, o programa encerra.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

AQUI = Path(__file__).resolve().parent


def aplicar_atualizacao_pendente() -> None:
    """Se uma nova versão foi baixada (pasta sistema_nova), troca as pastas e reabre o programa.
    A versão anterior fica em 'sistema_anterior' para voltar atrás se precisar."""
    raiz = AQUI.parent
    nova = raiz / "sistema_nova"
    if not (nova / "launcher.py").exists():
        return
    anterior = raiz / "sistema_anterior"
    try:
        import shutil
        shutil.rmtree(anterior, ignore_errors=True)
        AQUI.rename(anterior)
        try:
            nova.rename(AQUI)
        except OSError:
            anterior.rename(AQUI)  # desfaz se não conseguir trocar
            raise
    except OSError as e:
        try:
            log = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / "RecuperadorTributos" / "registro.log"
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(f"Não foi possível aplicar a atualização: {e}\n")
        except OSError:
            pass
        return
    subprocess.Popen([sys.executable, str(AQUI / "launcher.py"), *sys.argv[1:]], cwd=str(raiz))
    sys.exit(0)


def _porta_reinicio() -> int | None:
    """'--reiniciar <porta>': reinício pedido pela própria tela após baixar uma versão nova."""
    if "--reiniciar" in sys.argv:
        try:
            return int(sys.argv[sys.argv.index("--reiniciar") + 1])
        except (IndexError, ValueError):
            return 0
    return None


def _esperar_porta_livre(porta: int, segundos: float = 20) -> None:
    """Espera o processo anterior sair (a porta dele fica livre) antes de trocar as pastas."""
    fim = time.time() + segundos
    while time.time() < fim:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", porta)) != 0:
                time.sleep(1.0)  # dá tempo de o Windows soltar os arquivos do processo anterior
                return
        time.sleep(0.3)


if __name__ == "__main__":
    _p = _porta_reinicio()
    if _p:
        _esperar_porta_livre(_p)
    aplicar_atualizacao_pendente()

sys.path.insert(0, str(AQUI))

from app import config  # noqa: E402

LOG = config.DATA_DIR / "registro.log"
LOCK = config.DATA_DIR / "instancia.json"

if sys.stdout is None or sys.stderr is None:  # pythonw.exe não tem console
    fh = open(LOG, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    sys.stdout = sys.stderr = fh


def _ativo(porta: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/api/status", timeout=2) as r:
            return r.status == 200
    except Exception:
        return False


def _versao_em(porta: int) -> str | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{porta}/api/status", timeout=5) as r:
            return json.loads(r.read().decode("utf-8")).get("versao_programa")
    except Exception:
        return None


def _encerrar(pid, porta: int) -> None:
    """Fecha o servidor de uma versão anterior que ficou rodando (troca de versão sem reiniciar o computador)."""
    if pid:
        try:
            if sys.platform.startswith("win"):
                subprocess.run(["taskkill", "/PID", str(pid), "/F", "/T"], capture_output=True,
                               creationflags=0x08000000, timeout=15)
            else:
                os.kill(int(pid), 9)
        except Exception:
            pass
    fim = time.time() + 15
    while time.time() < fim and _ativo(porta):
        time.sleep(0.3)
    time.sleep(1.0)


def _porta_disponivel(porta: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        try:
            s.bind(("127.0.0.1", porta))
            return True
        except OSError:
            return False


def _porta_livre() -> int:
    for p in range(8765, 8800):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            if s.connect_ex(("127.0.0.1", p)) != 0:
                return p
    raise RuntimeError("Nenhuma porta livre entre 8765 e 8800.")


def _edge() -> str | None:
    candidatos = [
        Path(os.environ.get("PROGRAMFILES(X86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("PROGRAMFILES", r"C:\Program Files")) / "Microsoft/Edge/Application/msedge.exe",
        Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Edge/Application/msedge.exe",
    ]
    for c in candidatos:
        if c.exists():
            return str(c)
    return None


def abrir_janela(url: str) -> subprocess.Popen | None:
    edge = _edge()
    if not edge:
        webbrowser.open(f"{url}{'&' if '?' in url else '?'}v={config.VERSION}")
        return None
    perfil = config.DATA_DIR / "janela"
    # versão no endereço: a janela nunca reaproveita a tela guardada de uma versão anterior
    url = f"{url}{'&' if '?' in url else '?'}v={config.VERSION}"
    return subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={perfil}", "--no-first-run",
                             "--no-default-browser-check", "--disable-features=Translate", "--window-size=1440,920"])


def aplicar_icone_atalho() -> None:
    """Coloca o ícone do programa no atalho da Área de Trabalho (uma vez por versão do ícone)."""
    if not sys.platform.startswith("win"):
        return
    icone = AQUI / "app" / "recuperador.ico"
    marca = config.DATA_DIR / "icone_aplicado.txt"
    chave = f"{icone}|Fiscal - TekHaas"   # muda o nome do atalho uma vez (antes: Recuperador de Tributos)
    if not icone.exists() or (marca.exists() and marca.read_text(encoding="utf-8") == chave):
        return
    raiz = AQUI.parent

    def q(v) -> str:  # texto entre aspas simples do PowerShell
        return "'" + str(v).replace("'", "''") + "'"

    ps = (
        "$ws = New-Object -ComObject WScript.Shell; "
        "$d = [Environment]::GetFolderPath('Desktop'); $l = Join-Path $d 'Fiscal - TekHaas.lnk'; "
        f"$s = $ws.CreateShortcut($l); $s.TargetPath = {q(raiz / 'python' / 'pythonw.exe')}; "
        f"$s.Arguments = '\"' + {q(AQUI / 'launcher.py')} + '\"'; $s.WorkingDirectory = {q(raiz)}; "
        f"$s.IconLocation = {q(str(icone) + ',0')}; $s.Description = 'Fiscal - TekHaas'; $s.Save(); "
        "Remove-Item -LiteralPath (Join-Path $d 'Recuperador de Tributos.lnk') -ErrorAction SilentlyContinue"
    )
    import base64
    codificado = base64.b64encode(ps.encode("utf-16-le")).decode()
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", codificado],
                           capture_output=True, text=True, creationflags=0x08000000, timeout=30)
        if r.returncode == 0:
            marca.write_text(chave, encoding="utf-8")
            # avisa o Windows para redesenhar os ícones
            subprocess.run(["ie4uinit.exe", "-show"], capture_output=True, creationflags=0x08000000, timeout=15)
        else:
            print("Ícone do atalho:", r.stderr)
    except Exception as e:
        print("Ícone do atalho:", e)


def _modo_rede() -> tuple[bool, int]:
    try:
        from app import updater
        cfg = updater.configuracoes()
        return bool(cfg.get("modo_rede")), int(cfg.get("porta_rede") or 8765)
    except Exception:
        return False, 8765


def servidor_rede(porta: int) -> None:
    """Modo servidor: escuta na rede do escritório, sem janela, até o Windows desligar."""
    import uvicorn
    os.environ["RECUPERADOR_SERVIDOR"] = "1"
    from app import copias
    from app.main import app
    LOCK.write_text(json.dumps({"porta": porta, "pid": os.getpid(), "rede": True}))
    threading.Thread(target=_auto_atualizar, kwargs={"porta": porta, "servidor": True}, daemon=True).start()
    threading.Thread(target=copias.iniciar, daemon=True).start()
    from app import captura
    threading.Thread(target=captura.laco, daemon=True).start()   # NFC-e e NF-e da SEF/SC, se a captura estiver ligada
    try:
        uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=porta, log_level="warning", log_config=None)).run()
    finally:
        try:
            LOCK.unlink()
        except FileNotFoundError:
            pass


def hora_de_tentar(agora: time.struct_time, tentativas: dict) -> bool:
    """Seg a sex, entre 8h e 9h: 1ª tentativa às 8h00, 2ª a partir de 8h20, 3ª a partir de 8h40, se a anterior falhou."""
    dia = time.strftime("%Y-%m-%d", agora)
    if tentativas.get("dia") != dia:
        tentativas.update(dia=dia, feitas=0, ok=False)
    if agora.tm_wday > 4 or agora.tm_hour != 8 or tentativas["ok"] or tentativas["feitas"] >= 3:
        return False
    return agora.tm_min >= 20 * tentativas["feitas"]


def _auto_atualizar(porta: int | None = None, servidor: bool = False):
    from app import updater

    def regras_do_dia():
        cfg = updater.configuracoes()
        horas = updater.horas_desde_ultima()
        if cfg.get("atualizacao_automatica", True) and (horas is None or horas > 20):
            updater.atualizar_tudo()

    try:
        updater.verificar_versao()  # procura versão nova toda vez que o programa abre
    except Exception as e:
        print("Verificação de versão falhou:", e)
    try:
        regras_do_dia()
    except Exception as e:  # sem internet, segue sem atualizar
        print("Atualização automática falhou:", e)
    # no servidor, a versão nova do programa entra sozinha de segunda a sexta, entre 8h e 9h:
    # até 3 tentativas (8h00, 8h20, 8h40) caso a primeira falhe (sem internet, GitHub fora etc.)
    tentativas = {"dia": None, "feitas": 0, "ok": False}
    ultima_verificacao = time.time()
    while True:
        time.sleep(5 * 60)
        agora = time.localtime()
        estado = {}
        if time.time() - ultima_verificacao >= 30 * 60:   # procura versão nova a cada 30 minutos
            ultima_verificacao = time.time()
            try:
                estado = updater.verificar_versao()
            except Exception:
                estado = {}
            try:  # servidor fica ligado o dia todo: regras e tabelas renovadas uma vez por dia
                regras_do_dia()
            except Exception:
                pass
        if not servidor or not porta or not updater.configuracoes().get("programa_automatico", True):
            continue
        if not hora_de_tentar(agora, tentativas):
            continue
        tentativas["feitas"] += 1
        try:
            estado = estado or updater.verificar_versao()
            if not estado.get("nova"):
                tentativas["ok"] = True                  # nada novo hoje
                continue
            r = updater.baixar_versao()
            if r.get("reiniciar"):
                tentativas["ok"] = True
                import subprocess
                subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--reiniciar", str(porta),
                                  "--servidor"], cwd=str(Path(__file__).resolve().parent.parent))
                time.sleep(1)
                os._exit(0)
        except Exception as e:
            print(f"Atualização do programa falhou (tentativa {tentativas['feitas']} de 3):", e)


def main() -> None:
    reinicio = _porta_reinicio()
    rede, porta_rede = _modo_rede()
    if rede:
        if "--servidor" in sys.argv:
            if _ativo(porta_rede):
                return  # já está rodando
            servidor_rede(porta_rede)
            return
        # atalho aberto no próprio servidor: garante o servidor em segundo plano e abre a janela nele
        if not _ativo(porta_rede):
            if LOCK.exists():
                try:
                    info = json.loads(LOCK.read_text())
                    if not info.get("rede") and _ativo(info["porta"]):
                        _encerrar(info.get("pid"), info["porta"])   # janela antiga do modo individual
                except Exception:
                    pass
            subprocess.Popen([sys.executable, str(AQUI / "launcher.py"), "--servidor"], cwd=str(AQUI.parent),
                             creationflags=0x08000000 if sys.platform.startswith("win") else 0)
            for _ in range(150):
                if _ativo(porta_rede):
                    break
                time.sleep(0.2)
        elif _versao_em(porta_rede) != config.VERSION:
            try:
                info = json.loads(LOCK.read_text())
                _encerrar(info.get("pid"), porta_rede)
            except Exception:
                pass
            subprocess.Popen([sys.executable, str(AQUI / "launcher.py"), "--servidor"], cwd=str(AQUI.parent),
                             creationflags=0x08000000 if sys.platform.startswith("win") else 0)
            for _ in range(150):
                if _ativo(porta_rede):
                    break
                time.sleep(0.2)
        abrir_janela(f"http://127.0.0.1:{porta_rede}/")
        return

    if LOCK.exists() and reinicio is None:
        try:
            info = json.loads(LOCK.read_text())
            porta = info["porta"]
            if _ativo(porta):
                if _versao_em(porta) == config.VERSION:
                    abrir_janela(f"http://127.0.0.1:{porta}/")
                    return
                # processo de uma versão anterior ficou aberto em segundo plano: encerra e sobe o novo
                _encerrar(info.get("pid"), porta)
        except Exception:
            pass

    import uvicorn

    from app import copias
    from app.main import app

    porta = reinicio if reinicio and _porta_disponivel(reinicio) else _porta_livre()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=porta, log_level="warning",
                                           log_config=None))
    t = threading.Thread(target=server.run, daemon=True)
    t.start()
    for _ in range(100):
        if _ativo(porta):
            break
        time.sleep(0.1)
    LOCK.write_text(json.dumps({"porta": porta, "pid": os.getpid()}))

    auto_atualizar = _auto_atualizar
    threading.Thread(target=auto_atualizar, daemon=True).start()
    threading.Thread(target=aplicar_icone_atalho, daemon=True).start()
    threading.Thread(target=copias.iniciar, daemon=True).start()

    # reinício na mesma porta com a janela ainda aberta: ela mesma recarrega, não abre outra
    if reinicio and porta == reinicio and _janela_aberta():
        janela = None
        try:
            while _janela_aberta():
                time.sleep(2)
        finally:
            server.should_exit = True
            try:
                LOCK.unlink()
            except FileNotFoundError:
                pass
        return
    janela = abrir_janela(f"http://127.0.0.1:{porta}/")
    try:
        if janela is not None:
            janela.wait()
            # o Edge às vezes devolve o processo inicial antes da janela fechar; espera a pasta do perfil liberar
            time.sleep(2)
            while _janela_aberta():
                time.sleep(2)
        else:
            t.join()
    finally:
        server.should_exit = True
        try:
            LOCK.unlink()
        except FileNotFoundError:
            pass


def _janela_aberta() -> bool:
    """Confere se ainda há um msedge usando o perfil do programa (Windows)."""
    if not sys.platform.startswith("win"):
        return False
    perfil = str(config.DATA_DIR / "janela").lower()
    try:
        out = subprocess.run(
            ["wmic", "process", "where", "name='msedge.exe'", "get", "CommandLine"],
            capture_output=True, text=True, creationflags=0x08000000, timeout=10,
        ).stdout.lower()
        return perfil in out
    except Exception:
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-Command",
                 "Get-CimInstance Win32_Process -Filter \"name='msedge.exe'\" | Select -Expand CommandLine"],
                capture_output=True, text=True, creationflags=0x08000000, timeout=15,
            ).stdout.lower()
            return perfil in out
        except Exception:
            return False


if __name__ == "__main__":
    main()
