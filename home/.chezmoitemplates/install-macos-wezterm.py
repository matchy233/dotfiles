from __future__ import annotations

import hashlib
import json
import os
import plistlib
import shutil
import subprocess
import tempfile
from pathlib import Path
from string import Template

REVISION = "b4897e2e4abad193d7b6f75ce1ca82a9c913f30d"
STAMP = "20261229-230420"
VERSION = f"{STAMP},{REVISION[:8]}"
REPO = "https://github.com/matchy233/wezterm"
TAP = "matchy233/local"
TOKEN = "wezterm-fork"
CASK = f"{TAP}/{TOKEN}"
PREFIX = Path("/opt/homebrew")
APP = Path("/Applications/WezTerm.app")
BINARIES = ("wezterm", "wezterm-gui", "wezterm-mux-server", "strip-ansi-escapes")


def run(*args: str | Path, cwd: Path | None = None) -> None:
    subprocess.run(args, cwd=cwd, check=True)


def build(work: Path) -> Path:
    src = work / "src"
    run(
        "git",
        "clone",
        "--depth=1",
        "--revision",
        REVISION,
        "--recurse-submodules",
        "--shallow-submodules",
        REPO,
        src,
    )
    rustup = shutil.which("rustup") or Path.home() / ".cargo/bin/rustup"
    run(
        rustup,
        "run",
        "--install",
        "1.98.1",
        "cargo",
        "build",
        "--locked",
        "--release",
        "--target-dir",
        work / "target",
        *(arg for name in BINARIES for arg in ("-p", name)),
        cwd=src,
    )
    app = work / APP.name
    contents = app / "Contents"
    assets = src / "assets"
    shutil.copytree(assets / "macos/WezTerm.app/Contents", contents)
    info = contents / "Info.plist"
    data = plistlib.loads(info.read_bytes())
    data["CFBundleVersion"] = data["CFBundleShortVersionString"] = STAMP.replace(
        "-", "."
    )
    info.write_bytes(plistlib.dumps(data))
    binaries = contents / "MacOS"
    binaries.mkdir()
    for name in BINARIES:
        shutil.copy2(work / "target/release" / name, binaries)
    resources = contents / "Resources"
    shutil.copytree(assets / "shell-integration", resources, dirs_exist_ok=True)
    shutil.copytree(assets / "shell-completion", resources / "shell-completion")
    run(
        "tic",
        "-xe",
        "wezterm",
        "-o",
        resources / "terminfo",
        src / "termwiz/data/wezterm.terminfo",
    )
    run("codesign", "--force", "--deep", "--sign", "-", app)
    run("codesign", "--verify", "--deep", "--strict", app)
    version = subprocess.check_output([binaries / "wezterm", "--version"], text=True)
    if version.strip() != f"wezterm {STAMP}-{REVISION[:8]}":
        raise RuntimeError(f"Unexpected WezTerm version: {version.strip()}")
    return app


CASK_TEMPLATE = Template("""cask "wezterm-fork" do
  version "$version"
  sha256 "$sha256"

  url "file://#{HOMEBREW_PREFIX}/Library/Taps/matchy233/homebrew-local/archives/WezTerm-$sha256.zip"
  name "WezTerm"
  desc "Terminal emulator with WebGPU transparency on Metal"
  homepage "https://github.com/matchy233/wezterm"

  conflicts_with cask: "wezterm"
  depends_on arch: :arm64

  app "WezTerm.app"
  binary "#{appdir}/WezTerm.app/Contents/MacOS/wezterm"
  binary "#{appdir}/WezTerm.app/Contents/MacOS/wezterm-gui"
  binary "#{appdir}/WezTerm.app/Contents/MacOS/wezterm-mux-server"
  binary "#{appdir}/WezTerm.app/Contents/MacOS/strip-ansi-escapes"
  binary "#{appdir}/WezTerm.app/Contents/Resources/wezterm.sh", target: "#{HOMEBREW_PREFIX}/etc/profile.d/wezterm.sh"
  bash_completion "#{appdir}/WezTerm.app/Contents/Resources/shell-completion/bash", target: "wezterm"
  zsh_completion "#{appdir}/WezTerm.app/Contents/Resources/shell-completion/zsh", target: "_wezterm"
  fish_completion "#{appdir}/WezTerm.app/Contents/Resources/shell-completion/fish", target: "wezterm.fish"
end
""")


def package(app: Path, tap: Path) -> str:
    archive = app.parent / "release.zip"
    run("ditto", "-c", "-k", "--keepParent", app, archive)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    dest = tap / "archives" / f"WezTerm-{digest}.zip"
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(archive, dest)
    return CASK_TEMPLATE.substitute(version=VERSION, sha256=digest)


def brew(*args: str) -> None:
    run("brew", *args)


def adopt(app: Path) -> None:
    if os.path.lexists(APP):
        raise FileExistsError(APP)
    # Adopt the local build so Brew doesn't quarantine its ad hoc signature.
    APP.mkdir()
    inode = APP.stat().st_ino
    try:
        shutil.copytree(app, APP, dirs_exist_ok=True)
        brew("install", "--cask", "--adopt", CASK)
    except Exception:
        if APP.exists() and APP.stat().st_ino == inode:
            shutil.rmtree(APP)
        raise


def running() -> bool:
    return subprocess.run(["pgrep", "-x", "wezterm-gui"], check=False).returncode == 0


def verify_download(recipe: Path, new: str, previous: str | None) -> None:
    recipe.write_text(new)
    try:
        brew("trust", "--cask", CASK)
        brew("fetch", "--cask", CASK)
    finally:
        if previous:
            recipe.write_text(previous)
        else:
            recipe.unlink()


def install(app: Path, tap: Path, upgrading: bool) -> None:
    recipe = tap / "Casks" / f"{TOKEN}.rb"
    previous = recipe.read_text() if recipe.exists() else None
    if upgrading and not previous:
        raise RuntimeError("Cannot upgrade without the previous local cask")
    new = package(app, tap)
    recipe.parent.mkdir(parents=True, exist_ok=True)
    verify_download(recipe, new, previous)
    backup = app.parent / "previous.app"
    if upgrading:
        if running():
            raise RuntimeError("Close WezTerm before upgrading the fork.")
        shutil.copytree(APP, backup)
        brew("uninstall", "--cask", CASK)
    recipe.write_text(new)
    try:
        adopt(app)
    except Exception:
        if previous:
            recipe.write_text(previous)
        if upgrading and not APP.exists():
            adopt(backup)
        raise


def current_version(source: dict) -> bool:
    return (
        source.get("version") == VERSION
        and (APP / "Contents/MacOS/wezterm-gui").is_file()
    )


def unmanaged(source: dict) -> bool:
    if not source and not os.path.lexists(APP):
        return False
    return APP.is_symlink() or source.get("tap") != TAP


def main() -> None:
    os.environ["PATH"] = f"{PREFIX}/bin:{os.environ['PATH']}"
    os.environ["HOMEBREW_NO_AUTO_UPDATE"] = "1"
    receipt = PREFIX / "Caskroom" / TOKEN / ".metadata/INSTALL_RECEIPT.json"
    source = json.loads(receipt.read_text())["source"] if receipt.exists() else {}
    if unmanaged(source):
        print("Leaving the unmanaged WezTerm app in place.")
        return
    if current_version(source):
        return
    if source and not APP.exists():
        raise RuntimeError(
            "Missing WezTerm app. Remove the stale cask receipt with brew uninstall --cask wezterm-fork first."
        )
    if source and running():
        raise RuntimeError("Close WezTerm before upgrading the fork.")
    tap = PREFIX / "Library/Taps/matchy233/homebrew-local"
    with tempfile.TemporaryDirectory() as temp:
        app = build(Path(temp))
        install(app, tap, bool(source))


if __name__ == "__main__":
    main()
