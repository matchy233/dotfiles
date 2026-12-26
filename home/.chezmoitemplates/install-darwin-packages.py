import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


DARWIN_BIN_DIRS = (
    "/opt/homebrew/bin",
    "/opt/homebrew/sbin",
    "/usr/local/bin",
)


def use_darwin_path(home: Path) -> None:
    paths = [
        str(home / ".local/bin"),
        str(home / ".local/share/mise/shims"),
        str(home / ".cargo/bin"),
        str(home / ".pixi/bin"),
        *DARWIN_BIN_DIRS,
    ]
    paths.extend(part for part in os.environ.get("PATH", "").split(":") if part)
    os.environ["PATH"] = ":".join(dict.fromkeys(paths))


def _installed_packages(command: list[str]) -> set[str]:
    result = subprocess.run(command, capture_output=True, text=True, check=False)
    if result.returncode != 0:
        return set()
    return {
        line.strip().split()[0]
        for line in result.stdout.splitlines()
        if line.strip()
    }


def _bootstrap_homebrew() -> str | None:
    brew = shutil.which("brew")
    if brew:
        return brew
    if sys.stdin.isatty():
        subprocess.run(
            ["bash", "-c", "curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh | bash"],
            check=False,
        )
        return shutil.which("brew")
    print("Install Homebrew first:")
    print('  /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"')
    return None


def _install_formulas(formulas: list[str], brew: str) -> list[str]:
    installed = _installed_packages([brew, "list", "--formula", "-1"])
    return [
        formula
        for formula in formulas
        if formula not in installed and subprocess.run([brew, "install", formula], check=False).returncode != 0
    ]


def _run_unix_installer(tool: str, home: Path) -> None:
    installers = {
        "rustup": ("https://sh.rustup.rs", ["-y", "--no-modify-path", "--no-update-default-toolchain"], {}),
    }
    if tool not in installers:
        return
    url, args, extra_env = installers[tool]
    with tempfile.TemporaryDirectory() as directory:
        script = Path(directory) / "install.sh"
        subprocess.run(["curl", "-fsSL", "--retry", "3", "-o", str(script), url], check=True)
        subprocess.run(["sh", str(script), *args], env=os.environ | extra_env, check=True)


def _install_standalone_tools(home: Path, packages: list[dict]) -> None:
    for entry in packages:
        tool = entry.get("installer")
        if tool and not entry.get("brew") and not shutil.which(tool):
            print(f"Installing {tool} for the current user", flush=True)
            _run_unix_installer(tool, home)


def install_darwin_packages(home: Path, role: str, packages: list[dict]) -> None:
    use_darwin_path(home)
    (home / ".local/bin").mkdir(parents=True, exist_ok=True)
    formulas = [e["brew"] for e in packages if e.get("brew")]
    brew = _bootstrap_homebrew()
    missing = _install_formulas(formulas, brew) if brew else formulas
    _install_standalone_tools(home, packages)
    if missing:
        raise SystemExit(f"brew packages still missing, apply again to retry: {shlex.join(missing)}")
