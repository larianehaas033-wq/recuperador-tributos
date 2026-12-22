"""Acesso pela rede do escritório: o Recuperador roda num computador (o servidor) e os outros entram pelo navegador.

- Porta fixa (8765), aberta no Firewall do Windows só para a rede local (LocalSubnet), em qualquer perfil (o Windows pede confirmação).
- O servidor sobe sozinho quando o Windows inicia (atalho na pasta Inicializar do usuário), sem janela.
- Um banco só: empresas, análises e catálogo são os mesmos para todos.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

from . import config

PORTA_PADRAO = 8765
NOME_REGRA = "Fiscal - TekHaas"
NOME_ATALHO = "Fiscal - TekHaas (servidor).lnk"


def _cfg() -> dict:
    from .updater import configuracoes
    return configuracoes()


def _salvar(dados: dict) -> None:
    from .updater import configuracoes
    atual = configuracoes()
    atual.update(dados)
    config.SETTINGS_PATH.write_text(json.dumps(atual, ensure_ascii=False, indent=2), encoding="utf-8")


def porta() -> int:
    return int(_cfg().get("porta_rede") or PORTA_PADRAO)


def enderecos() -> list[str]:
    nome = socket.gethostname()
    ips = set()
    try:
        for info in socket.getaddrinfo(nome, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127."):
                ips.add(ip)
    except OSError:
        pass
    try:  # IP da placa usada para sair para a rede
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ips.add(s.getsockname()[0])
    except OSError:
        pass
    p = porta()
    return [f"http://{nome}:{p}/"] + [f"http://{ip}:{p}/" for ip in sorted(ips)]


def estado() -> dict:
    return {"modo_rede": bool(_cfg().get("modo_rede")), "porta": porta(), "enderecos": enderecos(),
            "servidor_ativo": os.environ.get("RECUPERADOR_SERVIDOR") == "1", "computador": socket.gethostname()}


def _pasta_inicializar() -> Path:
    return Path(os.environ.get("APPDATA", str(Path.home()))) / "Microsoft" / "Windows" / "Start Menu" / "Programs" / \
        "Startup"


def _powershell(script: str, elevado: bool = False) -> subprocess.CompletedProcess:
    import base64
    if elevado:  # o Windows mostra a confirmação de administrador (UAC)
        cod = base64.b64encode(script.encode("utf-16-le")).decode()
        script = ("Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList "
                  f"'-NoProfile','-ExecutionPolicy','Bypass','-EncodedCommand','{cod}'")
    cod = base64.b64encode(script.encode("utf-16-le")).decode()
    return subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-EncodedCommand", cod],
                          capture_output=True, text=True, creationflags=0x08000000, timeout=180)


def ativar() -> dict:
    p = porta()
    _salvar({"modo_rede": True, "porta_rede": p})
    avisos = []
    if sys.platform.startswith("win"):
        raiz = config.ROOT_DIR.parent
        pyw = raiz / "python" / "pythonw.exe"
        launcher = config.ROOT_DIR / "launcher.py"
        q = lambda v: "'" + str(v).replace("'", "''") + "'"  # noqa: E731
        atalho = _pasta_inicializar() / NOME_ATALHO
        r = _powershell(
            "$ws = New-Object -ComObject WScript.Shell; "
            f"$s = $ws.CreateShortcut({q(atalho)}); $s.TargetPath = {q(pyw)}; "
            f"$s.Arguments = '\"' + {q(launcher)} + '\" --servidor'; $s.WorkingDirectory = {q(raiz)}; "
            "$s.WindowStyle = 7; $s.Description = 'Fiscal - TekHaas (servidor da rede)'; $s.Save()")
        if r.returncode != 0:
            avisos.append("Não consegui criar o início automático com o Windows: " + (r.stderr or "")[:200])
        r = _powershell(
            f"Remove-NetFirewallRule -DisplayName '{NOME_REGRA}' -ErrorAction SilentlyContinue; "
            # vale em qualquer perfil de rede (servidor com a rede marcada como "Pública" é comum), mas só para
            # quem está na mesma rede local: de fora (internet) continua fechado
            f"New-NetFirewallRule -DisplayName '{NOME_REGRA}' -Direction Inbound -Action Allow -Protocol TCP "
            f"-LocalPort {p} -Profile Any -RemoteAddress LocalSubnet | Out-Null; "
            # se alguém clicou "Cancelar" no aviso do Windows para o Python, ele criou regras de BLOQUEIO, que
            # passam por cima da liberação: tira só os bloqueios de entrada do Python deste programa
            f"Get-NetFirewallApplicationFilter -Program {q(pyw)} -ErrorAction SilentlyContinue | "
            "Get-NetFirewallRule | Where-Object { $_.Action -eq 'Block' -and $_.Direction -eq 'Inbound' } | "
            "Remove-NetFirewallRule -ErrorAction SilentlyContinue", elevado=True)
        if r.returncode != 0:
            avisos.append("O Firewall do Windows não foi liberado (a confirmação de administrador foi recusada?). "
                          "Sem isso, os outros computadores não conseguem entrar.")
    return {"ok": True, "porta": p, "enderecos": enderecos(), "avisos": avisos, "reiniciar": True}


def desativar() -> dict:
    _salvar({"modo_rede": False})
    if sys.platform.startswith("win"):
        try:
            (_pasta_inicializar() / NOME_ATALHO).unlink(missing_ok=True)
        except OSError:
            pass
    return {"ok": True, "reiniciar": True}


def atalho_vbs() -> str:
    """Script que cria, no computador do colega, o atalho "Fiscal - TekHaas" com o ícone do programa, abrindo
    numa janela própria (Edge em modo aplicativo). O ícone é baixado do próprio servidor."""
    url = atalho_url().split("URL=", 1)[1].strip()
    linhas = [
        "' Cria o atalho Fiscal - TekHaas na Area de Trabalho (com o icone do programa).",
        "On Error Resume Next",
        f'url = "{url}"',
        'Set sh = CreateObject("WScript.Shell")',
        'Set fso = CreateObject("Scripting.FileSystemObject")',
        'pasta = sh.ExpandEnvironmentStrings("%LOCALAPPDATA%") & "\\FiscalTekHaas"',
        "If Not fso.FolderExists(pasta) Then fso.CreateFolder pasta",
        'icone = pasta & "\\fiscal.ico"',
        'Set http = CreateObject("MSXML2.XMLHTTP")',
        'http.Open "GET", url & "fiscal.ico", False',
        "http.Send",
        "If http.Status = 200 Then",
        '  Set st = CreateObject("ADODB.Stream")',
        "  st.Type = 1: st.Open: st.Write http.responseBody: st.SaveToFile icone, 2: st.Close",
        "End If",
        "edge = \"\"",
        'For Each c In Array(sh.ExpandEnvironmentStrings("%ProgramFiles(x86)%") & "\\Microsoft\\Edge\\Application\\msedge.exe", '
        'sh.ExpandEnvironmentStrings("%ProgramFiles%") & "\\Microsoft\\Edge\\Application\\msedge.exe")',
        "  If fso.FileExists(c) Then edge = c",
        "Next",
        'desk = sh.SpecialFolders("Desktop")',
        'If fso.FileExists(desk & "\\Fiscal - TekHaas.url") Then fso.DeleteFile desk & "\\Fiscal - TekHaas.url"',
        'If edge <> "" Then',
        '  Set lnk = sh.CreateShortcut(desk & "\\Fiscal - TekHaas.lnk")',
        "  lnk.TargetPath = edge",
        '  lnk.Arguments = "--app=" & url',
        '  If fso.FileExists(icone) Then lnk.IconLocation = icone & ",0"',
        '  lnk.Description = "Fiscal - TekHaas"',
        "  lnk.Save",
        "Else",
        '  Set f = fso.CreateTextFile(desk & "\\Fiscal - TekHaas.url", True)',
        '  f.WriteLine "[InternetShortcut]": f.WriteLine "URL=" & url',
        '  If fso.FileExists(icone) Then f.WriteLine "IconFile=" & icone: f.WriteLine "IconIndex=0"',
        "  f.Close",
        "End If",
        # atalho feito à mão pelo Edge ("Fiscal-TekHaas") fica com o ícone do Edge: põe o ícone do programa nele também
        "If fso.FileExists(icone) Then",
        "  For Each arq In fso.GetFolder(desk).Files",
        '    If LCase(fso.GetExtensionName(arq.Name)) = "lnk" And LCase(Left(arq.Name, 6)) = "fiscal" Then',
        "      Set velho = sh.CreateShortcut(arq.Path)",
        '      If InStr(LCase(velho.TargetPath), "msedge") > 0 Then',
        '        velho.IconLocation = icone & ",0"',
        "        velho.Save",
        "      End If",
        "    End If",
        "  Next",
        "End If",
        'sh.Run "ie4uinit.exe -show", 0, False',
        'MsgBox "Atalho ""Fiscal - TekHaas"" criado na Area de Trabalho.", 64, "Fiscal - TekHaas"',
    ]
    return "\r\n".join(linhas) + "\r\n"


def atalho_url() -> str:
    """Atalho para os outros computadores. Usa o número (IP) do servidor: o nome nem sempre é achado na rede."""
    ip = None
    try:  # o IP da placa que o servidor usa para falar com a rede (evita placas virtuais)
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0]
    except OSError:
        pass
    end = enderecos()
    url = f"http://{ip}:{porta()}/" if ip and not ip.startswith("127.") else (end[1] if len(end) > 1 else end[0])
    return f"[InternetShortcut]\r\nURL={url}\r\n"
