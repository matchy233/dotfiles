#!/usr/bin/env python3
"""Keep the Windows Paseo daemon reachable from other hosts after logon.

Paseo starts at logon and its daemon keeps running after the window closes.
Desktop stays the daemon's manager: it replaces only daemons it launched when
the app updates, so a `paseo daemon start` daemon would stay on the old version.
Restart-Paseo runs the PaseoRestart task so the daemon starts in the desktop
session: one started from an SSH key logon cannot read Credential Manager.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import xml.etree.ElementTree as ET

try:
    import winreg
except ImportError:
    winreg = None

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RESTART_TASK = "PaseoRestart"
# pwsh -WindowStyle Hidden still opens a window when Windows Terminal is the default terminal.
HIDDEN_CONSOLE = "conhost.exe"


def restart_arguments(pwsh, script):
    return f'--headless "{pwsh}" -NoProfile -File "{script}"'


def start_at_logon(app):
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, "Paseo", 0, winreg.REG_SZ, f'"{app}"')


def task_xml_matches(xml_text, pwsh, script):
    try:
        root = ET.fromstring(xml_text.strip())
    except ET.ParseError:
        return False
    expected_cmd = HIDDEN_CONSOLE.lower()
    expected_args = restart_arguments(pwsh, script).lower()
    logon_type = next((el.text.strip() for el in root.iter() if el.tag.endswith("LogonType") and el.text), "")
    disallow_battery = next(
        (el.text.strip().lower() for el in root.iter() if el.tag.endswith("DisallowStartIfOnBatteries") and el.text),
        "",
    )
    stop_battery = next(
        (el.text.strip().lower() for el in root.iter() if el.tag.endswith("StopIfGoingOnBatteries") and el.text),
        "",
    )
    command = next((el.text.strip() for el in root.iter() if el.tag.endswith("Command") and el.text), "")
    arguments = next((el.text.strip() for el in root.iter() if el.tag.endswith("Arguments") and el.text), "")
    return (
        logon_type == "InteractiveToken"
        and disallow_battery == "false"
        and stop_battery == "false"
        and command.lower() == expected_cmd
        and arguments.lower() == expected_args
    )


def restart_task_matches(pwsh, script):
    try:
        query = subprocess.run(
            ["schtasks", "/Query", "/TN", RESTART_TASK, "/XML"],
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:
        return False
    return query.returncode == 0 and task_xml_matches(query.stdout, pwsh, script)


def register_restart_task(script):
    # Not PATH: in the apply that installs PowerShell 7, PATH does not have it yet.
    pwsh = Path(os.environ["ProgramFiles"]) / "PowerShell/7/pwsh.exe"
    if not pwsh.is_file():
        print("[paseo-keep-daemon]: PowerShell 7 is missing, so Restart-Paseo is not set up")
        return
    if restart_task_matches(pwsh, script):
        return
    register = (
        f"$action = New-ScheduledTaskAction -Execute '{HIDDEN_CONSOLE}' "
        f"-Argument '{restart_arguments(pwsh, script)}'; "
        "$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive; "
        "$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries; "
        f"Register-ScheduledTask -TaskName {RESTART_TASK} -Action $action -Principal $principal -Settings $settings -Force | Out-Null"
    )
    result = subprocess.run([pwsh, "-NoProfile", "-Command", register], capture_output=True, text=True, check=False)
    if result.returncode != 0:
        print(f"[paseo-keep-daemon]: could not register the {RESTART_TASK} task: {result.stderr.strip()}")


def keeps_daemon_after_quit(settings_file):
    if not settings_file.is_file():
        return False
    document = json.loads(settings_file.read_text(encoding="utf-8"))
    return document["settings"]["daemon"].get("keepRunningAfterQuit") is True


def main():
    if sys.platform != "win32":
        return 0
    app = Path(os.environ["LOCALAPPDATA"]) / "Programs/Paseo/Paseo.exe"
    settings_file = Path(os.environ["APPDATA"]) / "Paseo/desktop-settings.json"
    if not app.is_file():
        return 0
    start_at_logon(app)
    register_restart_task(Path(os.environ["USERPROFILE"]) / ".config/powershell/restart-paseo.ps1")
    # Desktop caches its settings and writes them back, so the user flips this one in the app.
    if not keeps_daemon_after_quit(settings_file):
        print("[paseo-keep-daemon]: turn on Settings > Daemon > Keep daemon running after quit")
    return 0


if __name__ == "__main__":
    sys.exit(main())
