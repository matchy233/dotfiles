from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

COMPLETION_TOOLS: tuple[tuple[str, str, tuple[str, ...] | None, tuple[str, ...] | None], ...] = (
    ("mise", "mise", ("completion", "zsh"), ("completion", "powershell")),
    ("uv", "uv", ("generate-shell-completion", "zsh"), ("generate-shell-completion", "powershell")),
    ("uvx", "uvx", ("--generate-shell-completion", "zsh"), ("--generate-shell-completion", "powershell")),
    ("chezmoi", "chezmoi", ("completion", "zsh"), ("completion", "powershell")),
    ("gh", "gh", ("completion", "-s", "zsh"), ("completion", "-s", "powershell")),
    ("starship", "starship", ("completions", "zsh"), ("completions", "powershell")),
    ("pixi", "pixi", ("completion", "--shell", "zsh"), ("completion", "--shell", "powershell")),
    ("pnpm", "pnpm", ("completion", "zsh"), ("completion", "pwsh")),
    ("rg", "rg", ("--generate", "complete-zsh"), ("--generate", "complete-powershell")),
    ("fd", "fd", ("--gen-completions", "zsh"), ("--gen-completions", "powershell")),
    ("bat", "bat", ("--completion", "zsh"), ("--completion", "ps1")),
    ("delta", "delta", ("--generate-completion", "zsh"), ("--generate-completion", "powershell")),
    ("gitleaks", "gitleaks", ("completion", "zsh"), ("completion", "powershell")),
    ("rustup", "rustup", ("completions", "zsh"), ("completions", "powershell")),
    ("cargo", "rustup", ("completions", "zsh", "cargo"), None),
    ("codex", "codex", ("completion", "zsh"), ("completion", "powershell")),
    ("op", "op", ("completion", "zsh"), ("completion", "powershell")),
    ("typst", "typst", ("completions", "zsh"), ("completions", "powershell")),
    ("docker", "docker", ("completion", "zsh"), ("completion", "powershell")),
    ("zb", "zb", ("completion", "zsh"), ("completion", "powershell")),
    ("lazygit", "lazygit", ("completion", "zsh"), ("completion", "powershell")),
    ("tailscale", "tailscale", ("completion", "zsh"), ("completion", "powershell")),
    ("colima", "colima", ("completion", "zsh"), ("completion", "powershell")),
    ("limactl", "limactl", ("completion", "zsh"), ("completion", "powershell")),
)


def _search_path(home: Path, platform_name: str) -> str:
    sep = ";" if platform_name == "win32" else ":"
    entries = []
    if platform_name == "win32":
        local_appdata = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData/Local"))
        program_files = Path(os.environ.get("ProgramFiles") or r"C:\Program Files")
        entries.extend([
            str(local_appdata / "mise/shims"),
            str(home / ".local/bin"),
            str(home / ".cargo/bin"),
            str(home / ".pixi/bin"),
            str(local_appdata / "Microsoft/WinGet/Links"),
            str(home / "scoop/shims"),
            str(program_files / "Tailscale"),
        ])
    else:
        entries.extend([
            str(home / ".local/share/mise/shims"),
            str(home / ".local/bin"),
            str(home / ".cargo/bin"),
            str(home / ".pixi/bin"),
        ])
        if platform_name == "darwin":
            entries.extend([
                "/opt/zerobrew/bin",
                "/usr/local/bin",
                "/Applications/Tailscale.app/Contents/MacOS",
            ])

    for part in os.environ.get("PATH", "").split(sep):
        if part and not (platform_name.startswith("linux") and part.startswith("/mnt/")):
            entries.append(part)
    return sep.join(dict.fromkeys(entries))


MISE_INSTALL_DIR_BY_BIN: dict[str, str] = {
    "rg": "ripgrep",
    "uvx": "uv",
}


def _scoop_shim_target(path: Path) -> Path | None:
    shim_file = path.with_suffix(".shim")
    try:
        text = shim_file.read_text(encoding="utf-8")
    except OSError:
        return None
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip().lower() == "path":
            target = value.strip().strip('"').strip("'")
            if not target:
                return None
            target_path = Path(target)
            return target_path if target_path.is_absolute() else path.parent / target_path
    return None


def _mise_shim_stamp(path: Path) -> dict[str, object] | None:
    installs = path.parent.parent / "installs"
    if not installs.is_dir():
        return None
    tool_dir = installs / MISE_INSTALL_DIR_BY_BIN.get(path.stem, path.stem)
    if not tool_dir.is_dir():
        return None
    for marker in ("global", "latest"):
        candidate = tool_dir / marker
        if candidate.exists():
            try:
                resolved = candidate.resolve()
                stat = resolved.stat()
            except OSError:
                return None
            return {"exe": str(resolved), "mtime_ns": stat.st_mtime_ns}
    return None


def _binary_stamp(executable: str) -> dict[str, object] | None:
    path = Path(executable)
    if "shims" in path.parts:
        scoop_target = _scoop_shim_target(path)
        if scoop_target is not None:
            path = scoop_target
        else:
            return _mise_shim_stamp(path)
    try:
        resolved = path.resolve()
        stat = resolved.stat()
    except OSError:
        return None
    return {"exe": str(resolved), "size": stat.st_size, "mtime_ns": stat.st_mtime_ns}


def _load_stamp(path: Path) -> dict[str, dict[str, object]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_if_changed(target: Path, content: str) -> None:
    try:
        if target.read_text(encoding="utf-8") == content:
            return
    except OSError:
        pass
    target.write_text(content, encoding="utf-8")


def _generate_one(executable: str, args: tuple[str, ...], search_path: str) -> str | None:
    try:
        result = subprocess.run(
            [executable, *args],
            env=os.environ | {"PATH": search_path},
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0 or not result.stdout.strip():
        return None
    return result.stdout


def _sync_one(
    is_windows: bool,
    dest_dir: Path,
    search_path: str,
    stamps: dict[str, dict[str, object]],
    entry: tuple[str, str, tuple[str, ...] | None, tuple[str, ...] | None],
) -> bool:
    name, bin_name, zsh_args, pwsh_args = entry
    args = pwsh_args if is_windows else zsh_args
    if not args:
        return False
    executable = shutil.which(bin_name, path=search_path)
    if not executable:
        return False
    target = dest_dir / (f"{name}.ps1" if is_windows else f"_{name}")
    stamp = _binary_stamp(executable)
    key = str(target)
    if stamp and target.is_file() and stamps.get(key) == stamp:
        return False
    content = _generate_one(executable, args, search_path)
    if not content:
        return False
    _write_if_changed(target, content)
    if not stamp:
        return False
    stamps[key] = stamp
    return True


def install_completions(home: Path, platform_name: str = sys.platform) -> int:
    is_windows = platform_name == "win32"
    dest_dir = home / (".local/share/powershell/Completions" if is_windows else ".local/share/zsh/site-functions")
    dest_dir.mkdir(parents=True, exist_ok=True)
    stamp_path = home / ".cache/chezmoi-completions.json"
    stamps = _load_stamp(stamp_path)
    search_path = _search_path(home, platform_name)

    updated_stamp = False
    for entry in COMPLETION_TOOLS:
        if _sync_one(is_windows, dest_dir, search_path, stamps, entry):
            updated_stamp = True

    if updated_stamp:
        stamp_path.parent.mkdir(parents=True, exist_ok=True)
        stamp_path.write_text(json.dumps(stamps, indent=2) + "\n", encoding="utf-8")
    return 0
