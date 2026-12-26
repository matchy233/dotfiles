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
import html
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
CLIXML_BLOCK = re.compile(r"(?:#< CLIXML\r?\n)?<Objs\b[^>]*>.*?</Objs>", re.DOTALL)
CLIXML_ERROR = re.compile(r'<S S="Error">(.*?)</S>', re.DOTALL)
ERROR_LINE = re.compile(
    r"exit status|error|failed|exception|eperm|ebusy|eacces|denied|traceback|fatal|cannot|not found|timed out",
    re.IGNORECASE,
)
SUMMARY_LIMIT = 300

# Over ssh, Windows cannot run the scripts (scoop and uv junctions do not resolve),
# so the apply runs as a one-off task in the logged-in session.
# Suppress progress records here as well as passing -OutputFormat Text to pwsh;
# PowerShell 7 still emits CLIXML when only one of the two is set.
WINDOWS_TASK = r"""
$ProgressPreference = 'SilentlyContinue'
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
# Running cmd.exe/pwsh directly in an interactive task opens Windows Terminal.
$action = New-ScheduledTaskAction -Execute 'conhost.exe' -Argument "--headless cmd.exe /c pwsh.exe -NoProfile -File `"$inner`" > `"$log`" 2>&1"
$user = [Security.Principal.WindowsIdentity]::GetCurrent().Name
$principal = New-ScheduledTaskPrincipal -UserId $user -LogonType Interactive
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $name -Action $action -Principal $principal -Settings $settings -Force | Out-Null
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
    return "pwsh -NoProfile -OutputFormat Text -EncodedCommand " + base64.b64encode(task.encode("utf-16-le")).decode()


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


def clean_clixml(text: str) -> str:
    def keep_errors(match: re.Match[str]) -> str:
        errors = [
            html.unescape(item.replace("_x000D__x000A_", "\n").replace("_x000A_", "\n")).strip()
            for item in CLIXML_ERROR.findall(match.group(0))
        ]
        return "\n".join(error for error in errors if error)

    return CLIXML_BLOCK.sub(keep_errors, text)


def remaining_output(text: str, edited: list[str]) -> str:
    cleaned = text
    for path in edited:
        escaped = re.escape(path)
        cleaned = re.sub(
            rf"{escaped} has changed since chezmoi last wrote it[^\n?]*\?\s*|chezmoi: {escaped}: EOF",
            "",
            cleaned,
        )
    return "\n".join(
        line for line in cleaned.splitlines() if not line.lstrip().startswith("Updating ")
    )


def summarize_output(stdout: str, stderr: str) -> str:
    out, err = stdout.strip(), stderr.strip()
    combined = "\n".join(part for part in (out, err) if part)
    if len(combined) <= SUMMARY_LIMIT:
        return combined
    matched = list(
        dict.fromkeys(
            line.strip() for line in combined.splitlines() if ERROR_LINE.search(line)
        )
    )
    if matched:
        return " | ".join(matched)[:SUMMARY_LIMIT]
    return (err or out)[-SUMMARY_LIMIT:]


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
    stdout = clean_clixml(done.stdout)
    stderr = clean_clixml(done.stderr)
    combined = "\n".join(part for part in (stdout.strip(), stderr.strip()) if part)
    edited = list(dict.fromkeys(LOCAL_EDIT.findall(combined)))
    unreachable = done.returncode == SSH_UNREACHABLE
    reason = "unreachable" if unreachable else f"exit {done.returncode}"
    if edited:
        extra = summarize_output(
            remaining_output(stdout, edited),
            remaining_output(stderr, edited),
        )
        summary = f"local edits kept, not applied: {', '.join(edited)}"
        return name, f"{summary}; {reason}: {extra}" if extra else summary
    return name, f"{reason}: {summarize_output(stdout, stderr)}"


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
