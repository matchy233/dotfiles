import json
import os
import platform
import shlex
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path


def apt_installed(package: str) -> bool:
    result = subprocess.run(
        ["dpkg-query", "-W", "-f=${db:Status-Status}", package],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.returncode == 0 and result.stdout == "installed"


def install_apt(packages: list[str]) -> None:
    missing = [package for package in packages if not apt_installed(package)]
    if not missing:
        return
    command = ["sudo", "apt-get", "install", "-y", *missing]
    if sys.stdin.isatty():
        subprocess.run(command, check=True)
    else:
        print(shlex.join(command), flush=True)


def link_executable(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target)
    except FileExistsError:
        pass


def download(url: str, destination: Path) -> None:
    subprocess.run(
        ["curl", "-fsSL", "--retry", "3", "-o", str(destination), url], check=True
    )


def run_installer(url: str, args: list[str], **env: str) -> None:
    with tempfile.TemporaryDirectory() as directory:
        script = Path(directory) / "install.sh"
        download(url, script)
        subprocess.run(["sh", str(script), *args], env=os.environ | env, check=True)


def install_pnpm(home: Path, bin_dir: Path) -> None:
    pnpm_home = home / ".local/share/pnpm"
    executable = pnpm_home / "bin/pnpm"
    if not executable.is_file():
        run_installer(
            "https://get.pnpm.io/install.sh",
            [],
            PNPM_HOME=str(pnpm_home),
            PNPM_NO_MODIFY_PATH="1",
        )
    if not executable.is_file():
        raise FileNotFoundError(executable)
    link_executable(bin_dir / "pnpm", executable)


def install_typst(bin_dir: Path, staging: Path) -> None:
    release = f"typst-{platform.machine()}-unknown-linux-musl"
    archive = staging / "typst.tar.xz"
    download(
        f"https://github.com/typst/typst/releases/latest/download/{release}.tar.xz",
        archive,
    )
    subprocess.run(
        ["tar", "-xf", str(archive), "-C", str(staging), f"{release}/typst"],
        check=True,
    )
    (staging / release / "typst").replace(bin_dir / "typst")


def install_quarto(bin_dir: Path, staging: Path) -> None:
    share = bin_dir.parent / "share"
    share.mkdir(exist_ok=True)
    quarto = share / "quarto"
    if not (quarto / "bin/quarto").is_file():
        extract_quarto(staging, quarto)
    link_executable(bin_dir / "quarto", quarto / "bin/quarto")


def extract_quarto(staging: Path, quarto: Path) -> None:
    release = staging / "release.json"
    download(
        "https://api.github.com/repos/quarto-dev/quarto-cli/releases/latest", release
    )
    arch = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
    asset = next(
        asset
        for asset in json.loads(release.read_text(encoding="utf-8"))["assets"]
        if asset["name"].endswith(f"-linux-{arch}.tar.gz")
    )
    archive = staging / "quarto.tar.gz"
    download(asset["browser_download_url"], archive)
    with tempfile.TemporaryDirectory(dir=quarto.parent) as directory:
        extracted = Path(directory) / "quarto"
        extracted.mkdir()
        subprocess.run(
            ["tar", "-xf", str(archive), "-C", str(extracted), "--strip-components=1"],
            check=True,
        )
        extracted.rename(quarto)


def install_1password(bin_dir: Path, staging: Path) -> None:
    release = staging / "release.json"
    download("https://app-updates.agilebits.com/check/1/0/CLI2/en/2.0.0/N", release)
    version = json.loads(release.read_text(encoding="utf-8"))["version"]
    arch = {"x86_64": "amd64", "aarch64": "arm64"}[platform.machine()]
    archive = staging / "op.zip"
    download(
        f"https://cache.agilebits.com/dist/1P/op2/pkg/v{version}/op_linux_{arch}_v{version}.zip",
        archive,
    )
    executable = staging / "op"
    with zipfile.ZipFile(archive) as source:
        source.extract("op", staging)
    executable.chmod(0o755)
    executable.replace(bin_dir / "op")


def install_user_tool(tool: str, home: Path) -> None:
    bin_dir = home / ".local/bin"
    if tool == "chezmoi":
        run_installer("https://get.chezmoi.io", ["-b", str(bin_dir)])
    elif tool == "uv":
        run_installer(
            "https://astral.sh/uv/install.sh",
            [],
            UV_INSTALL_DIR=str(bin_dir),
            UV_NO_MODIFY_PATH="1",
        )
    elif tool == "rustup":
        run_installer(
            "https://sh.rustup.rs",
            ["-y", "--no-modify-path", "--no-update-default-toolchain"],
        )
    elif tool == "pixi":
        run_installer(
            "https://pixi.sh/install.sh",
            [],
            PIXI_BIN_DIR=str(bin_dir),
            PIXI_NO_PATH_UPDATE="1",
        )
    elif tool == "pnpm":
        install_pnpm(home, bin_dir)
    elif tool == "mise":
        run_installer(
            "https://mise.run",
            [],
            MISE_INSTALL_PATH=str(bin_dir / "mise"),
            MISE_QUIET="1",
        )
    else:
        installers = {
            "typst": install_typst,
            "quarto": install_quarto,
            "1password-cli": install_1password,
        }
        with tempfile.TemporaryDirectory(dir=bin_dir) as directory:
            installers[tool](bin_dir, Path(directory))


def use_system_path(home: Path) -> None:
    paths = [
        home / ".local/bin",
        home / ".local/share/mise/shims",
        home / ".cargo/bin",
        home / ".pixi/bin",
    ]
    paths.extend(Path(path) for path in os.get_exec_path() if path)
    os.environ["PATH"] = os.pathsep.join(
        str(path)
        for path in dict.fromkeys(paths)
        if not path.resolve().is_relative_to("/nix")
    )


def user_tool_exists(tool: str) -> bool:
    executable = "op" if tool == "1password-cli" else tool
    return any(
        (found := shutil.which(executable, path=path))
        and not Path(found).resolve().is_relative_to("/nix")
        for path in os.get_exec_path()
    )


def install_linux_packages(home: Path, role: str, packages: list[dict]) -> None:
    use_system_path(home)
    bin_dir = home / ".local/bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    wsl = "microsoft" in platform.release().lower()
    packages = [entry for entry in packages if not (wsl and entry.get("skip_wsl"))]
    apt = [entry["apt"] for entry in packages if "apt" in entry]
    if role in ("dev", "desktop"):
        apt.append("build-essential")
    install_apt(apt)

    for entry in packages:
        if executable := entry.get("apt_executable"):
            link_executable(bin_dir / entry["name"], Path("/usr/bin") / executable)
        if (tool := entry.get("installer")) and not user_tool_exists(tool):
            print(f"Installing {tool} for the current user", flush=True)
            install_user_tool(tool, home)
