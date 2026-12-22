@echo off
rem Cria uma senha nova para um administrador do Fiscal - TekHaas. So funciona no computador onde o programa
rem esta instalado (o servidor), porque mexe direto no banco. Antes de mudar, faz uma copia de seguranca do banco.
setlocal
chcp 65001 >nul
title Fiscal - TekHaas: senha do administrador
set "ARQ=%~f0"
set "RAIZ="
if exist "%~dp0sistema\app\auth.py" set "RAIZ=%~dp0"
if not defined RAIZ for /f "usebackq delims=" %%P in (`powershell -NoProfile -Command "(Get-CimInstance Win32_Process | Where-Object {$_.Name -like 'python*.exe' -and $_.CommandLine -like '*launcher.py*'} | Select-Object -First 1).ExecutablePath"`) do if exist "%%~dpP..\sistema\app\auth.py" set "RAIZ=%%~dpP..\"
if not defined RAIZ if exist "C:\FiscalTekHaas\sistema\app\auth.py" set "RAIZ=C:\FiscalTekHaas\"
if not defined RAIZ for /f "delims=" %%D in ('dir /b /ad "C:\FiscalTekHaas" 2^>nul') do if exist "C:\FiscalTekHaas\%%D\sistema\app\auth.py" set "RAIZ=C:\FiscalTekHaas\%%D\"
if not defined RAIZ (
  echo Nao encontrei o Fiscal - TekHaas neste computador. Nada foi alterado.
  echo Este arquivo precisa ser aberto no computador do servidor, com o programa ligado.
  echo Se este for o servidor, copie este arquivo para a pasta do programa e abra de la.
  goto fim
)
"%RAIZ%python\python.exe" -c "import os;exec(open(os.environ['ARQ'],encoding='utf-8').read().split('#PY'+'#',1)[1])"
:fim
echo.
pause
exit /b
#PY#
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(os.environ["RAIZ"]) / "sistema"))


def principal():
    from app import auth, config, db
    if not config.DB_PATH.exists():
        print("O programa está neste computador, mas o banco de dados não é deste usuário do Windows.")
        print("Entre no Windows com o usuário que liga o programa e abra este arquivo de novo. Nada foi alterado.")
        return
    usuarios = auth.listar()
    print(f"Computador: {os.environ.get('COMPUTERNAME', '')}   Banco: {config.DB_PATH}\n")
    print("Usuários cadastrados:")
    for u in usuarios:
        print(f"  {u['login']:<16}{u['nome']:<24}{'Administrador' if u['admin'] else 'Usuário'}"
              f"{'' if u['ativo'] else ' (desativado)'}")
    admins = {u["login"]: u for u in usuarios if u["admin"] and u["ativo"]}
    if not admins:
        print("\nNenhum administrador cadastrado aqui. Nada foi alterado.")
        return
    print("\nPara desistir, feche esta janela.")
    while True:
        login = input(f"Login do administrador que vai receber a senha nova ({', '.join(admins)}): ").strip().lower()
        if login in admins:
            break
        print("Esse login não é de um administrador da lista.")
    while True:
        senha = input("Senha nova (8 ou mais caracteres, letras e números; ela aparece na tela): ")
        try:
            auth.validar_senha_nova(senha)
        except ValueError as e:
            print(e)
            continue
        if input("Repita a senha nova: ") == senha:
            break
        print("As duas não são iguais. Digite de novo.")

    pasta = config.DATA_DIR / "copias"
    pasta.mkdir(exist_ok=True)
    copia = pasta / f"antes-de-trocar-senha-{datetime.now():%Y%m%d-%H%M%S}.db"
    print("\nFazendo a cópia de segurança do banco (pode levar alguns minutos)...")
    origem, destino = sqlite3.connect(str(config.DB_PATH), timeout=60), sqlite3.connect(str(copia))
    try:
        origem.backup(destino)
        if destino.execute("SELECT count(*) FROM usuarios").fetchone()[0] != len(usuarios):
            raise RuntimeError("a cópia de segurança não conferiu")
    finally:
        origem.close()
        destino.close()
    print(f"Cópia guardada em {copia}")

    uid = admins[login]["id"]
    auth.alterar(uid, {"senha": senha}, {"id": uid})   # também desbloqueia; não pede troca no próximo acesso
    with db.tx() as con:
        con.execute("DELETE FROM sessoes WHERE usuario_id=?", (uid,))
    print(f"\nPronto. Entre no programa com o login {login} e a senha nova. Nenhum outro dado foi alterado.")


try:
    principal()
except Exception as e:
    print(f"\nNão deu certo: {e}\nA senha não foi trocada. Mande uma foto desta janela.")
