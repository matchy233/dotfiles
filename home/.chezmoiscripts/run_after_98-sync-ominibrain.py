#!/usr/bin/env python3
"""Clone ominibrain when missing and schedule a silent sync."""

import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time

CONFIG_FILE = ".encrypted/ominibrain.json.age"
REPO_REL = Path(".agents/ominibrain")
LABEL = "local.ominibrain.sync"
SYSTEMD_NAME = "ominibrain-sync"
TASK_NAME = "OminibrainSync"
HOUR, MINUTE = 4, 30


def run(args):
    flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
    return subprocess.run(
        [str(arg) for arg in args],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=flags,
        check=False,
    )


def load_remote():
    info = run(["chezmoi", "data", "--format", "json"])
    if info.returncode != 0:
        print("ominibrain: cannot read chezmoi data, skipping:", info.stderr.strip())
        return None
    source_dir = Path(json.loads(info.stdout)["chezmoi"]["sourceDir"])
    decrypted = run(["chezmoi", "decrypt", source_dir / CONFIG_FILE])
    if decrypted.returncode != 0:
        print("ominibrain: cannot decrypt remote config, skipping:", decrypted.stderr.strip())
        return None
    remote = json.loads(decrypted.stdout).get("remote")
    if not remote:
        print("ominibrain: remote config is empty, skipping")
        return None
    return remote


def ensure_cloned(repo, remote):
    if (repo / ".git").is_dir():
        return True
    if repo.exists():
        print(f"ominibrain: {repo} exists without .git, skipping clone")
        return False
    repo.parent.mkdir(parents=True, exist_ok=True)
    done = run(["git", "clone", "-q", remote, repo])
    if done.returncode != 0:
        print(f"ominibrain: clone failed, skipping: {done.stderr.strip()}")
        return False
    return True


def write_if_changed(path, content):
    mode_bytes = isinstance(content, bytes)
    if path.exists():
        existing = path.read_bytes() if mode_bytes else path.read_text(encoding="utf-8")
        if existing == content:
            return False
    path.parent.mkdir(parents=True, exist_ok=True)
    if mode_bytes:
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return True


def build_launchd_plist(home, python_exe, sync_py, repo):
    path_env = ":".join([
        f"{home}/.local/bin",
        f"{home}/.local/share/mise/shims",
        "/opt/homebrew/bin",
        "/usr/local/bin",
        "/usr/bin",
        "/bin",
    ])
    env = {"PATH": path_env}
    signing_home = home / ".gnupg-automation"
    config = signing_home / "gitconfig"
    if config.is_file():
        env.update(
            GNUPGHOME=str(signing_home),
            GIT_CONFIG_COUNT="1",
            GIT_CONFIG_KEY_0="include.path",
            GIT_CONFIG_VALUE_0=str(config),
        )
    return plistlib.dumps({
        "Label": LABEL,
        "ProgramArguments": [str(python_exe), str(sync_py)],
        "WorkingDirectory": str(repo),
        "StartCalendarInterval": {"Minute": MINUTE},
        "EnvironmentVariables": env,
    })


def install_launchd(home, python_exe, sync_py, repo):
    plist = home / "Library/LaunchAgents" / f"{LABEL}.plist"
    changed = write_if_changed(plist, build_launchd_plist(home, python_exe, sync_py, repo))
    domain = f"gui/{os.getuid()}"
    service = f"{domain}/{LABEL}"
    loaded = run(["launchctl", "print", service]).returncode == 0
    if not changed and loaded:
        return
    if loaded:
        run(["launchctl", "bootout", service])
        # launchctl bootout returns before launchd finishes unloading the job.
        for _ in range(50):
            if run(["launchctl", "print", service]).returncode != 0:
                break
            time.sleep(0.1)
    boot = run(["launchctl", "bootstrap", domain, plist])
    if boot.returncode != 0:
        print(f"ominibrain: launchctl bootstrap failed: {boot.stderr.strip()}")


def systemd_quote(value):
    escaped = str(value).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def build_systemd_units(python_exe, sync_py, repo):
    service = (
        "[Unit]\n"
        "Description=Sync ominibrain\n\n"
        "[Service]\n"
        "Type=oneshot\n"
        f"WorkingDirectory={repo}\n"
        f"ExecStart={systemd_quote(python_exe)} {systemd_quote(sync_py)}\n"
    )
    timer = (
        "[Unit]\n"
        "Description=Sync ominibrain daily\n\n"
        "[Timer]\n"
        f"OnCalendar=*-*-* {HOUR:02d}:{MINUTE:02d}:00\n"
        "Persistent=true\n\n"
        "[Install]\n"
        "WantedBy=timers.target\n"
    )
    return service, timer


def install_systemd(home, python_exe, sync_py, repo):
    if not Path("/run/systemd/system").is_dir():
        print("ominibrain: systemd is not running, skipping timer setup")
        return
    unit_dir = home / ".config/systemd/user"
    service_text, timer_text = build_systemd_units(python_exe, sync_py, repo)
    changed = write_if_changed(unit_dir / f"{SYSTEMD_NAME}.service", service_text)
    changed = write_if_changed(unit_dir / f"{SYSTEMD_NAME}.timer", timer_text) or changed
    if changed:
        reload = run(["systemctl", "--user", "daemon-reload"])
        if reload.returncode != 0:
            print(f"ominibrain: daemon-reload failed: {reload.stderr.strip()}")
            return
    timer_unit = f"{SYSTEMD_NAME}.timer"
    enabled = run(["systemctl", "--user", "is-enabled", timer_unit]).returncode == 0
    if changed or not enabled:
        done = run(["systemctl", "--user", "enable", "--now", timer_unit])
        if done.returncode != 0:
            print(f"ominibrain: could not enable {timer_unit}: {done.stderr.strip()}")


def windows_pythonw(executable):
    candidate = Path(executable).with_name("pythonw.exe")
    return candidate if candidate.is_file() else None


def ps_quote(value):
    return str(value).replace("'", "''")


def build_windows_script(pythonw, sync_py, repo):
    return (
        f"$action = New-ScheduledTaskAction -Execute '{ps_quote(pythonw)}' "
        f"-Argument '\"{ps_quote(sync_py)}\"' "
        f"-WorkingDirectory '{ps_quote(repo)}'; "
        f"$trigger = New-ScheduledTaskTrigger -Once -At '00:{MINUTE:02d}' "
        "-RepetitionInterval (New-TimeSpan -Hours 1); "
        "$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable "
        "-AllowStartIfOnBatteries -DontStopIfGoingOnBatteries; "
        "$principal = New-ScheduledTaskPrincipal -UserId $env:USERNAME -LogonType Interactive; "
        f"Register-ScheduledTask -TaskName '{TASK_NAME}' -Action $action "
        "-Trigger $trigger -Settings $settings -Principal $principal -Force | Out-Null"
    )


def windows_task_current(pwsh, pythonw, sync_py, repo):
    check = (
        f"$t = Get-ScheduledTask -TaskName '{TASK_NAME}' -ErrorAction SilentlyContinue; "
        "if ($null -eq $t) { exit 1 }; "
        "$a = $t.Actions[0]; "
        "@{Execute=$a.Execute; Arguments=$a.Arguments; WorkingDirectory=$a.WorkingDirectory; "
        "Interval=$t.Triggers[0].Repetition.Interval} "
        "| ConvertTo-Json -Compress"
    )
    done = run([pwsh, "-NoProfile", "-Command", check])
    if done.returncode != 0:
        return False
    try:
        current = json.loads(done.stdout)
    except json.JSONDecodeError:
        return False
    return current == {
        "Execute": str(pythonw),
        "Arguments": f'"{sync_py}"',
        "WorkingDirectory": str(repo),
        "Interval": "PT1H",
    }


def install_windows(python_exe, sync_py, repo):
    pythonw = windows_pythonw(python_exe)
    if pythonw is None:
        print("ominibrain: pythonw.exe not found, skipping task setup to avoid console flashes")
        return
    pwsh = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "PowerShell/7/pwsh.exe"
    if not pwsh.is_file():
        print("ominibrain: PowerShell 7 is missing, skipping task setup")
        return
    if windows_task_current(pwsh, pythonw, sync_py, repo):
        return
    done = run([pwsh, "-NoProfile", "-Command", build_windows_script(pythonw, sync_py, repo)])
    if done.returncode != 0:
        print(f"ominibrain: could not register {TASK_NAME}: {done.stderr.strip()}")


def schedule_sync(home, python_exe, repo):
    sync_py = repo / "scripts/sync.py"
    if not sync_py.is_file():
        print(f"ominibrain: {sync_py} is missing, skipping timer setup")
        return
    if sys.platform == "darwin":
        install_launchd(home, python_exe, sync_py, repo)
    elif sys.platform.startswith("linux"):
        install_systemd(home, python_exe, sync_py, repo)
    elif sys.platform == "win32":
        install_windows(python_exe, sync_py, repo)


def main():
    home = Path.home()
    repo = home / REPO_REL
    if not (repo / ".git").is_dir():
        remote = load_remote()
        if remote is None or not ensure_cloned(repo, remote):
            return
    schedule_sync(home, sys.executable, repo)


if __name__ == "__main__":
    main()
