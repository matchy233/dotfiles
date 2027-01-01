#!/usr/bin/env python3
"""Install age 1.3 or newer before chezmoi decrypts anything.

The repo's key is post-quantum: chezmoi's built-in age cannot read it, and
Ubuntu's apt package is too old. setup.ps1 and README.md also run this file by
hand, so keep it a plain .py.
"""

import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request

MINIMUM = (1, 3)
OS_RELEASE = Path("/etc/os-release")
RELEASE = "https://api.github.com/repos/FiloSottile/age/releases/latest"
LINUX_ARCHITECTURES = {"x86_64": "amd64", "aarch64": "arm64"}


def new_enough(age):
    if not age:
        return False
    try:
        output = subprocess.run([str(age), "--version"], capture_output=True, text=True, check=False).stdout
    except OSError:
        return False
    found = re.search(r"(\d+)\.(\d+)", output)
    return bool(found) and tuple(map(int, found.groups())) >= MINIMUM


def install_windows():
    scoop = shutil.which("scoop")
    if scoop:
        subprocess.run([scoop, "bucket", "add", "extras"], capture_output=True, check=False)
        subprocess.run([scoop, "install", "age"], check=False)


def install_darwin():
    fallbacks = [str(Path.home() / ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin"]
    search_path = os.pathsep.join([os.environ.get("PATH", ""), *fallbacks])
    brew = shutil.which("brew", path=search_path)
    if brew:
        subprocess.run([brew, "install", "age"], check=False)


def is_nixos():
    try:
        text = OS_RELEASE.read_text(encoding="utf-8")
    except OSError:
        return False
    return any(
        line.strip().lower() in ("id=nixos", 'id="nixos"')
        for line in text.splitlines()
    )


def install_linux():
    if is_nixos():
        print("[age-install]: add pkgs.age to your NixOS configuration and rebuild")
        return
    bin_dir = Path.home() / ".local/bin"
    if new_enough(bin_dir / "age"):
        return
    suffix = f"linux-{LINUX_ARCHITECTURES[platform.machine()]}.tar.gz"
    with urllib.request.urlopen(RELEASE, timeout=60) as response:
        assets = json.load(response)["assets"]
    asset = next(asset for asset in assets if asset["name"].endswith(suffix))
    with urllib.request.urlopen(asset["browser_download_url"], timeout=300) as response:
        data = response.read()
    if asset["digest"] != "sha256:" + hashlib.sha256(data).hexdigest():
        raise ValueError(f"checksum mismatch for {asset['name']}")
    bin_dir.mkdir(parents=True, exist_ok=True)
    with tarfile.open(fileobj=io.BytesIO(data)) as archive:
        # age last: its presence is what marks the install as complete.
        for name in ("age-keygen", "age"):
            partial = bin_dir / f".{name}.partial"
            partial.write_bytes(archive.extractfile(f"age/{name}").read())
            partial.chmod(0o755)
            partial.replace(bin_dir / name)


def main():
    if new_enough(shutil.which("age")):
        return 0
    install = {"win32": install_windows, "darwin": install_darwin}.get(sys.platform, install_linux)
    try:
        install()
    except (OSError, ValueError, KeyError, StopIteration, tarfile.TarError) as error:
        print(f"[age-install]: install failed: {error!r}")
    if not new_enough(shutil.which("age")):
        print("[age-install]: 1.3 or newer is not on PATH, so encrypted files cannot be decrypted")
    return 0


if __name__ == "__main__":
    sys.exit(main())
