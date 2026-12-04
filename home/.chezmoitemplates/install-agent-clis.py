import os
from pathlib import Path
import shutil
import subprocess
import sys
from typing import Callable, Optional


Runner = Callable[..., subprocess.CompletedProcess[str]]

UNIX_INSTALLERS = {
    "claude": ("bash", "https://claude.ai/install.sh"),
    "pi": ("sh", "https://pi.dev/install.sh"),
    "agy": ("bash", "https://antigravity.google/cli/install.sh"),
}
WINDOWS_INSTALLERS = {
    "claude": "https://claude.ai/install.ps1",
    "pi": "https://pi.dev/install.ps1",
    "agy": "https://antigravity.google/cli/install.ps1",
}


def _agent_search_path(home: Path) -> str:
    sep = ";" if sys.platform == "win32" else ":"
    if sys.platform == "win32":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData/Local"))
        entries = [
            str(home / ".local/bin"),
            str(home / ".pi/agent/bin"),
            str(local_app / "agy/bin"),
            str(local_app / "Programs/OpenAI/Codex/bin"),
            str(local_app / "mise/shims"),
            str(home / "scoop/shims"),
        ]
    else:
        entries = [
            str(home / ".local/bin"),
            str(home / ".pi/agent/bin"),
            str(home / ".local/share/mise/shims"),
        ]
        if sys.platform == "darwin":
            entries.extend([
                "/opt/zerobrew/prefix/bin",
                "/opt/zerobrew/bin",
                "/opt/homebrew/bin",
                "/usr/local/bin",
            ])

    for part in os.environ.get("PATH", "").split(sep):
        if part and not (sys.platform.startswith("linux") and part.startswith("/mnt/")):
            entries.append(part)
    return sep.join(dict.fromkeys(entries))


def _run_shell_installer(name: str, search_path: str, runner: Runner) -> int:
    if sys.platform == "win32":
        shell = shutil.which("pwsh", path=search_path) or shutil.which("powershell", path=search_path)
        if shell is None:
            print(f"agent-clis: PowerShell missing, skipped {name}", file=sys.stderr)
            return 1
        url = WINDOWS_INSTALLERS[name]
        return runner([shell, "-NoProfile", "-Command", f"irm {url} | iex"], check=False).returncode

    shell_bin, url = UNIX_INSTALLERS[name]
    return runner([shell_bin, "-c", f"curl -fsSL {url} | {shell_bin}"], check=False).returncode


def _install_codex(search_path: str, runner: Runner) -> int:
    npm = shutil.which("npm", path=search_path)
    if npm is None:
        print("agent-clis: npm missing, skipped codex", file=sys.stderr)
        return 1
    return runner([npm, "install", "-g", "@openai/codex"], check=False).returncode


def install_agent_clis(home: Path, role: str, runner: Optional[Runner] = None) -> int:
    if role not in ("dev", "desktop"):
        return 0
    run = runner or subprocess.run
    search_path = _agent_search_path(home)
    failed = False
    for name in ("claude", "pi", "agy"):
        if shutil.which(name, path=search_path) is None:
            print(f"Installing {name} CLI", flush=True)
            if _run_shell_installer(name, search_path, run) != 0:
                failed = True
    if shutil.which("codex", path=search_path) is None:
        print("Installing codex CLI", flush=True)
        if _install_codex(search_path, run) != 0:
            failed = True
    return 1 if failed else 0
