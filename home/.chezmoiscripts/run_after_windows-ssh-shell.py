#!/usr/bin/env python3
"""Make PowerShell 7 the shell for SSH sessions into Windows.

OpenSSH starts cmd.exe by default, which never loads $PROFILE.
"""

import os
from pathlib import Path
import subprocess
import sys

try:
    import winreg
except ImportError:
    winreg = None

KEY = r"SOFTWARE\OpenSSH"
VALUE = "DefaultShell"


def current_shell():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY) as key:
            return winreg.QueryValueEx(key, VALUE)[0]
    except FileNotFoundError:
        return None


def set_shell(shell):
    try:
        with winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, VALUE, 0, winreg.REG_SZ, shell)
    except PermissionError:
        arguments = f'add HKLM\\{KEY} /v {VALUE} /d "{shell}" /f /reg:64'
        elevate = f"Start-Process reg.exe -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList '{arguments}'"
        subprocess.run(["powershell.exe", "-NoProfile", "-Command", elevate], capture_output=True, check=False)


def main():
    if sys.platform != "win32":
        return 0
    pwsh = Path(os.environ["ProgramFiles"]) / "PowerShell/7/pwsh.exe"
    if not pwsh.is_file():
        print("[windows-ssh-shell]: PowerShell 7 is missing; run install-packages.py, then chezmoi apply")
        return 0
    if current_shell() == str(pwsh):
        return 0
    set_shell(str(pwsh))
    if current_shell() != str(pwsh):
        print("[windows-ssh-shell]: DefaultShell not set; run chezmoi apply again and approve the admin prompt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
