#!/usr/bin/env python3
"""Pull the dotfiles repo and apply it on every managed device, in parallel.

Run after pushing to main: `python scripts/sync-hosts.py`. The devices are the
entries marked `chezmoi` in the encrypted host list. Exits non-zero if any failed.
Other devices get CHEZMOI_SYNC_REMOTE=1, which lets their scripts stop a running
Paseo to update it; the device running this never gets it.
"""

import argparse
import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import re
import socket
import subprocess
import sys

HOSTS_FILE = Path(__file__).parents[1] / "home/.encrypted/paseo-hosts.json.age"
TIMEOUT_SECONDS = 1200
SSH_UNREACHABLE = 255

# A file edited on the device makes chezmoi ask whether to overwrite it, and over ssh
# or in a scheduled task nobody answers. Closed input turns that question into an
# error for that file, and --keep-going applies everything else.
APPLY = "chezmoi apply --no-tty --keep-going"
SYNC_POSIX = f"chezmoi update --apply=false && {APPLY} < /dev/null"
SYNC_PWSH = f"chezmoi update --apply=false && ($null | {APPLY})"
LOCAL_EDIT = re.compile(r"(\S+) has changed since chezmoi last wrote it")

# Over ssh, Windows cannot run the scripts (scoop and uv junctions do not resolve),
# so the apply runs as a one-off task in the logged-in session.
WINDOWS_TASK = r"""
$name = 'chezmoi-sync-hosts'
$log = "$env:TEMP\$name.log"
$done = "$env:TEMP\$name.done"
$inner = "$env:TEMP\$name.ps1"
Remove-Item $log, $done -ErrorAction SilentlyContinue
Set-Content -Encoding utf8 -Path $inner -Value @'
$env:CHEZMOI_SYNC_REMOTE = '1'
@SYNC@
Set-Content -Path "$env:TEMP\chezmoi-sync-hosts.done" -Value $LASTEXITCODE
'@
$action = New-ScheduledTaskAction -Execute 'cmd.exe' -Argument "/c pwsh.exe -NoProfile -File `"$inner`" > `"$log`" 2>&1"
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive
Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -Force | Out-Null
try {
    Start-ScheduledTask -TaskName $name
    for ($i = 0; $i -lt @WAIT@ -and -not (Test-Path $done); $i++) { Start-Sleep 1 }
} finally {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
}
Get-Content $log -ErrorAction SilentlyContinue
$code = if (Test-Path $done) { [int](Get-Content $done) } else { 'the task did not finish'; 1 }
Remove-Item $log, $done, $inner -ErrorAction SilentlyContinue
exit $code
"""

Host = tuple[str, list[str]]


def remote_command(posix: bool) -> str:
    if posix:
        # A login zsh has the PATH (Node for the skills script, npm for Paseo) that scripts need.
        return f"CHEZMOI_SYNC_REMOTE=1 zsh -ilc '{SYNC_POSIX}'"
    task = WINDOWS_TASK.replace("@SYNC@", SYNC_PWSH).replace("@WAIT@", str(TIMEOUT_SECONDS - 60))
    return "pwsh -NoProfile -EncodedCommand " + base64.b64encode(task.encode("utf-16-le")).decode()


def command(entry: dict, device: tuple[str, str]) -> list[str]:
    posix = entry["os"] in ("linux", "darwin")
    if (entry["machine"].lower(), entry["os"]) != device:
        destination = entry["connection"].partition("?")[0]
        options = ["-n", "-o", "BatchMode=yes", "-o", "ConnectTimeout=15"]
        return ["ssh", *options, destination, remote_command(posix)]
    if posix:
        return ["zsh", "-ilc", SYNC_POSIX]
    return ["pwsh", "-NoProfile", "-Command", SYNC_PWSH]


def managed_hosts(entries: list[dict]) -> list[Host]:
    system = {"win32": "windows", "darwin": "darwin"}.get(sys.platform, "linux")
    host = socket.gethostname().lower()
    if system == "darwin":
        host = host.removesuffix(".local")
    device = (host, system)
    return [
        (entry["label"], command(entry, device))
        for entry in entries
        if entry.get("chezmoi")
    ]


def run(argv: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        argv,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        timeout=TIMEOUT_SECONDS,
    )


def sync(host: Host) -> tuple[str, str]:
    name, argv = host
    try:
        done = run(argv)
    except subprocess.TimeoutExpired:
        return name, f"timed out after {TIMEOUT_SECONDS}s"
    except FileNotFoundError as error:
        return name, f"cannot start: {error}"
    if done.returncode == 0:
        return name, "ok"
    edited = list(dict.fromkeys(LOCAL_EDIT.findall(done.stdout + done.stderr)))
    if edited:
        return name, f"local edits kept, not applied: {', '.join(edited)}"
    unreachable = done.returncode == SSH_UNREACHABLE
    reason = "unreachable" if unreachable else f"exit {done.returncode}"
    return name, f"{reason}: {(done.stdout + done.stderr).strip()[-300:]}"


def main(argv: list[str]) -> int:
    argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    ).parse_args(argv)
    listed = subprocess.run(
        ["chezmoi", "decrypt", str(HOSTS_FILE)], capture_output=True, text=True
    )
    if listed.returncode != 0:
        print(f"cannot decrypt the host list: {listed.stderr.strip()}")
        return 1
    hosts = managed_hosts(json.loads(listed.stdout)["paseoHosts"])
    if not hosts:
        print("no chezmoi-managed host in the host list")
        return 1
    all_ok = True
    with ThreadPoolExecutor(len(hosts)) as pool:
        futures = [pool.submit(sync, host) for host in hosts]
        for done in as_completed(futures):
            name, outcome = done.result()
            print(f"{name}: {outcome}", flush=True)
            all_ok = all_ok and outcome == "ok"
    return 0 if all_ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
