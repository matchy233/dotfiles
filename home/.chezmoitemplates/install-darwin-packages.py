import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


DARWIN_BIN_DIRS = (
    "/opt/zerobrew/prefix/bin",
    "/opt/zerobrew/bin",
    "/opt/homebrew/bin",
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


def _bootstrap_package_manager() -> tuple[str | None, str | None]:
    zb = shutil.which("zb")
    brew = shutil.which("brew")
    if zb or brew:
        return zb, brew
    if sys.stdin.isatty():
        subprocess.run(
            ["bash", "-c", "curl -fsSL https://zerobrew.rs/install | bash"],
            check=False,
        )
        return shutil.which("zb"), shutil.which("brew")
    print("Install zerobrew or Homebrew first:")
    print("  curl -fsSL https://zerobrew.rs/install | bash")
    return None, None


def _zb_install_missing(zb: str, missing: list[str]) -> list[str]:
    fallback: list[str] = []
    for pkg in missing:
        if subprocess.run([zb, "install", pkg], check=False).returncode != 0:
            fallback.append(pkg)
    return fallback


def _missing_formulas(formulas: list[str], zb: str | None, brew: str | None) -> list[str]:
    installed_zb = _installed_packages([zb, "list"]) if zb else set()
    installed_brew = _installed_packages([brew, "list", "--formula"]) if brew else set()
    return [pkg for pkg in formulas if pkg not in installed_zb and pkg not in installed_brew]


def _install_formulas(formulas: list[str], zb: str | None, brew: str | None) -> None:
    missing = _missing_formulas(formulas, zb, brew)
    if not missing:
        return
    fallback = _zb_install_missing(zb, missing) if zb else missing
    if fallback and brew:
        subprocess.run([brew, "install", *fallback], check=True)
    elif fallback:
        print(f"Install remaining formulas manually: {shlex.join(fallback)}", file=sys.stderr)


def _install_casks(casks: list[str], brew: str | None) -> None:
    if not brew:
        print(f"brew install --cask {shlex.join(casks)}", flush=True)
        return
    installed = _installed_packages([brew, "list", "--cask"])
    missing = [cask for cask in casks if cask not in installed]
    if missing:
        subprocess.run([brew, "install", "--cask", *missing], check=True)


def _run_unix_installer(tool: str, home: Path) -> None:
    installers = {
        "rustup": ("https://sh.rustup.rs", ["-y", "--no-modify-path", "--no-update-default-toolchain"], {}),
        "uv": ("https://astral.sh/uv/install.sh", [], {"UV_INSTALL_DIR": str(home / ".local/bin"), "UV_NO_MODIFY_PATH": "1"}),
        "pixi": ("https://pixi.sh/install.sh", [], {"PIXI_BIN_DIR": str(home / ".local/bin"), "PIXI_NO_PATH_UPDATE": "1"}),
        "mise": ("https://mise.run", [], {"MISE_INSTALL_PATH": str(home / ".local/bin/mise"), "MISE_QUIET": "1"}),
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
        if tool and not entry.get("brew") and not entry.get("cask") and not shutil.which(tool):
            print(f"Installing {tool} for the current user", flush=True)
            _run_unix_installer(tool, home)


def install_darwin_packages(home: Path, role: str, packages: list[dict]) -> None:
    use_darwin_path(home)
    (home / ".local/bin").mkdir(parents=True, exist_ok=True)
    zb, brew = _bootstrap_package_manager()
    if zb or brew:
        formulas = [e["brew"] for e in packages if e.get("brew")]
        casks = [e["cask"] for e in packages if e.get("cask")]
        if formulas:
            _install_formulas(formulas, zb, brew)
        if casks:
            _install_casks(casks, brew)
    _install_standalone_tools(home, packages)
