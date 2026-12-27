#!/usr/bin/env python3
from __future__ import annotations

import ctypes
import hashlib
import json
import os
import plistlib
import re
import subprocess
import tempfile
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

RELEASES = "https://api.github.com/repos/getpaseo/paseo/releases?per_page=30"
PREFIX = "Paseo-GPUI-NATIVE-EXPERIMENTAL"
APP_NAME = "Paseo GPUI.app"


def latest_pair(releases: list[dict]) -> tuple[dict, dict]:
    published = [r for r in releases if not r["draft"] and r.get("published_at")]
    for release in sorted(published, key=lambda r: r["published_at"], reverse=True):
        tag = release["tag_name"]
        if not re.fullmatch(r"v\d+\.\d+\.\d+-nightly\.\d{8}\.\d+", tag):
            continue
        assets = {a["name"]: a for a in release["assets"]}
        image = assets.get(f"{PREFIX}-macOS-arm64-{tag[1:]}.dmg")
        sums = assets.get(f"{PREFIX}-SHA256SUMS-{tag[1:]}.txt")
        if image and sums:
            return image, sums
    raise RuntimeError("No published GPUI nightly with a macOS image and checksums")


def check_image(image: Path, sums: str, digest: str) -> None:
    hashes = [
        parts[0]
        for line in sums.splitlines()
        if len(parts := line.split()) == 2 and parts[1] == image.name
    ]
    checksum = hashlib.sha256()
    with image.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
    if hashes != [checksum.hexdigest()] or digest != f"sha256:{checksum.hexdigest()}":
        raise ValueError(f"SHA-256 mismatch for {image.name}")


def build(app: Path) -> tuple[int, ...]:
    info = plistlib.loads((app / "Contents/Info.plist").read_bytes())
    return tuple(map(int, info["CFBundleVersion"].split(".")))


def download(url: str, destination: Path) -> None:
    subprocess.run(
        [
            "/usr/bin/curl",
            "-fsSL",
            "--proto",
            "=https",
            "--retry",
            "2",
            "--connect-timeout",
            "15",
            "--max-time",
            "300",
            "-o",
            destination,
            url,
        ],
        check=True,
    )


def swap_apps(current: Path, staged: Path) -> None:
    rename = ctypes.CDLL(None, use_errno=True).renamex_np
    rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
    # Darwin sys/stdio.h defines RENAME_SWAP for a single atomic exchange.
    if rename(os.fsencode(current), os.fsencode(staged), 0x00000002):
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def stage(image: Path, staged: Path) -> None:
    mount = image.parent / "volume"
    mount.mkdir()
    subprocess.run(
        [
            "/usr/bin/hdiutil",
            "attach",
            "-quiet",
            "-readonly",
            "-nobrowse",
            "-noautoopen",
            "-mountpoint",
            mount,
            image,
        ],
        check=True,
    )
    try:
        subprocess.run(["/usr/bin/ditto", mount / APP_NAME, staged], check=True)
    finally:
        subprocess.run(["/usr/bin/hdiutil", "detach", "-quiet", mount], check=True)
    requirement = (
        'anchor apple generic and identifier "sh.paseo.gpui" '
        'and certificate leaf[subject.OU] = "99ZMJMKU9Y"'
    )
    subprocess.run(
        [
            "/usr/bin/codesign",
            "--verify",
            "--deep",
            "--strict",
            f"-R={requirement}",
            staged,
        ],
        check=True,
    )
    subprocess.run(["/usr/sbin/spctl", "--assess", "-t", "execute", staged], check=True)


def update(
    app: Path,
    receipt: Path,
    fetch: Callable[[str, Path], None] = download,
    unpack: Callable[[Path, Path], None] = stage,
) -> str:
    current = build(app)
    with tempfile.TemporaryDirectory(dir=app.parent, prefix=".gpui-") as directory:
        work = Path(directory)
        feed = work / "releases.json"
        fetch(RELEASES, feed)
        package, sums = latest_pair(json.loads(feed.read_bytes()))
        image = work / package["name"]
        digest = package["digest"]
        if receipt.is_file() and receipt.read_text() == f"{digest} {current}":
            return f"Already verified {image.name}"
        manifest = work / sums["name"]
        fetch(sums["browser_download_url"], manifest)
        fetch(package["browser_download_url"], image)
        check_image(image, manifest.read_text(), digest)
        staged = work / APP_NAME
        unpack(image, staged)
        candidate = build(staged)
        if candidate < current:
            return f"Keeping newer local build {current}"
        if candidate > current:
            swap_apps(app, staged)
        receipt.parent.mkdir(parents=True, exist_ok=True)
        receipt.write_text(f"{digest} {candidate}")
        action = "Installed" if candidate > current else "Verified"
        return f"{action} {image.name} with build {candidate}"


if __name__ == "__main__":
    home = Path.home()
    print(datetime.now().astimezone().isoformat(), flush=True)
    print(
        update(
            home / "Applications" / APP_NAME, home / "Library/Caches/paseo-gpui.sha256"
        )
    )
