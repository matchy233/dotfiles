import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NIX_BINARIES = {
    "ripgrep": "rg",
    "7zip": "7zz",
    "aria2": "aria2c",
}
NIX_DEV_PACKAGES = (("gcc", "gcc"), ("gnumake", "make"))


def linux_os_id(os_release: Path = Path("/etc/os-release")) -> str:
    try:
        lines = os_release.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key == "ID":
            return value.strip().strip('"').strip("'").lower()
    return ""


def verify_nix_packages(packages: list[dict], role: str) -> None:
    desired = [
        (entry["nix"], NIX_BINARIES.get(entry["name"], entry["name"]))
        for entry in packages
        if "nix" in entry
    ]
    if role in ("dev", "desktop"):
        desired.extend(NIX_DEV_PACKAGES)
    missing = list(dict.fromkeys(
        attr for attr, binary in desired if shutil.which(binary) is None
    ))
    if missing:
        raise SystemExit(
            "NixOS packages missing from PATH; add them to your NixOS configuration and rebuild: "
            + shlex.join(missing)
        )


def apt_installed(package: str) -> bool:
    result = subprocess.run(
        ["dpkg-query", "-W", "-f=${db:Status-Status}", package],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0 and result.stdout == "installed"


def install_apt(packages: list[str]) -> bool:
    missing = [package for package in packages if not apt_installed(package)]
    if not missing:
        return True
    command = ["sudo", "apt-get", "install", "-y", *missing]
    if sys.stdin.isatty():
        subprocess.run(command, check=True)
        return True
    print(shlex.join(command), flush=True)
    return False


def download(url: str, destination: Path) -> None:
    subprocess.run(
        ["curl", "-fsSL", "--retry", "3", "-o", str(destination), url], check=True
    )


def run_installer(url: str, args: list[str], **env: str) -> None:
    with tempfile.TemporaryDirectory() as directory:
        script = Path(directory) / "install.sh"
        download(url, script)
        subprocess.run(["sh", str(script), *args], env=os.environ | env, check=True)


def install_user_tool(tool: str, home: Path) -> None:
    bin_dir = home / ".local/bin"
    if tool == "chezmoi":
        run_installer("https://get.chezmoi.io", ["-b", str(bin_dir)])
    elif tool == "rustup":
        run_installer(
            "https://sh.rustup.rs",
            ["-y", "--no-modify-path", "--no-update-default-toolchain"],
        )
    elif tool == "mise":
        run_installer(
            "https://mise.run",
            [],
            MISE_INSTALL_PATH=str(bin_dir / "mise"),
            MISE_QUIET="1",
        )


def use_system_path(home: Path) -> None:
    paths = [
        home / ".nix-profile/bin",
        home / ".local/bin",
        home / ".local/share/mise/shims",
        home / ".cargo/bin",
        home / ".pixi/bin",
    ]
    paths.extend(Path(path) for path in os.get_exec_path() if path)
    os.environ["PATH"] = os.pathsep.join(str(path) for path in dict.fromkeys(paths))


def user_tool_exists(tool: str) -> bool:
    return shutil.which(tool) is not None


def install_linux_packages(
    home: Path,
    role: str,
    packages: list[dict],
    os_id: str | None = None,
) -> None:
    use_system_path(home)
    bin_dir = home / ".local/bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    if (linux_os_id() if os_id is None else os_id) == "nixos":
        verify_nix_packages(packages, role)
        return
    apt = [entry["apt"] for entry in packages if "apt" in entry]
    if role in ("dev", "desktop"):
        apt.append("build-essential")
    apt_ready = install_apt(apt)

    for entry in packages:
        if (tool := entry.get("installer")) and not user_tool_exists(tool):
            print(f"Installing {tool} for the current user", flush=True)
            install_user_tool(tool, home)
    if not apt_ready:
        # Exit non-zero, or chezmoi never runs this run_onchange script again.
        raise SystemExit("apt packages missing and no terminal for sudo: run the command above, then chezmoi apply")
