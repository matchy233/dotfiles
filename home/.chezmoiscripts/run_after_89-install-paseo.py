#!/usr/bin/env python3
"""Keep Windows on the latest official release of Paseo.

A missing app, a fork build (app-update.yml names another repository), or an
older official version is replaced with the latest release on the configured
channel (nightly or stable); a newer official build (including a newer stable
when tracking nightly) is left alone. A running app is only killed for that
during a remote sync (CHEZMOI_SYNC_REMOTE=1, set by scripts/sync-hosts.py),
which ends its daemon's agents and starts Paseo again; on the machine the user
is working on it is left running.
"""

import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

UPSTREAM = "getpaseo/paseo"
STABLE_RELEASE_API = f"https://api.github.com/repos/{UPSTREAM}/releases/latest"
RELEASES_API = f"https://api.github.com/repos/{UPSTREAM}/releases?per_page=20"
ARCHITECTURES = {"AMD64": "x64", "ARM64": "arm64"}
EXIT_SECONDS = 10


def feed_repository(text):
    owner = re.search(r"^owner:\s*(\S+)", text, re.MULTILINE)
    repo = re.search(r"^repo:\s*(\S+)", text, re.MULTILINE)
    return f"{owner[1]}/{repo[1]}" if owner and repo else None


def installer_url(release, machine):
    suffix = f"-{ARCHITECTURES.get(machine.upper(), machine.lower())}.exe"
    for asset in release["assets"]:
        if asset["name"].startswith("Paseo-Setup-") and asset["name"].endswith(suffix):
            return asset["browser_download_url"]
    return None


def installed_repository(feed):
    return feed_repository(feed.read_text(encoding="utf-8")) if feed.exists() else None


def paseo_running():
    listing = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq Paseo.exe", "/FO", "CSV", "/NH"],
        capture_output=True,
        text=True,
    )
    return '"Paseo.exe"' in listing.stdout


def stop_paseo():
    # Every Paseo process is Paseo.exe, including the daemon and terminal workers outside the app's tree.
    subprocess.run(["taskkill", "/F", "/IM", "Paseo.exe"], capture_output=True, text=True)
    for _ in range(EXIT_SECONDS):
        if not paseo_running():
            return
        time.sleep(1)


def start_paseo(app):
    # Inherited handles would keep an ssh session or a redirected log open until Paseo exits.
    quiet = subprocess.DEVNULL
    subprocess.Popen([str(app)], stdin=quiet, stdout=quiet, stderr=quiet)


def installed_version(app_dir):
    cli = app_dir / "resources/bin/paseo.cmd"
    return run_text([cli, "--version"]) if cli.exists() else None


def run_text(args):
    return subprocess.run([str(arg) for arg in args], capture_output=True, text=True).stdout.strip()


def version_key(version):
    """Semantic version order: a pre-release sorts before its final release."""
    core, _, pre = version.removeprefix("v").partition("-")
    identifiers = pre.split(".") if pre else []
    return (
        tuple(int(number) for number in core.split(".")),
        not identifiers,
        tuple((0, int(part), "") if part.isdigit() else (1, 0, part) for part in identifiers),
    )


def up_to_date(repository, version, target_version, channel="nightly"):
    if repository != UPSTREAM or not version:
        return False
    return version_key(version) >= version_key(target_version)


def release_channel(settings):
    try:
        channel = json.loads(settings.read_text(encoding="utf-8"))["settings"]["releaseChannel"]
    except (OSError, ValueError, KeyError, TypeError):
        return "nightly"
    return "stable" if channel == "stable" else "nightly"


NIGHTLY_TAG = re.compile(r"^v\d+\.\d+\.\d+-nightly\.\d{8}\.\d+$")


def select_nightly_release(releases):
    candidates = [
        release
        for release in releases
        if isinstance(release, dict)
        and not release.get("draft")
        and release.get("prerelease") is True
        and NIGHTLY_TAG.match(str(release.get("tag_name") or ""))
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda release: version_key(release["tag_name"]))


def latest_release(channel):
    nightly = channel == "nightly"
    url = RELEASES_API if nightly else STABLE_RELEASE_API
    try:
        with urllib.request.urlopen(url, timeout=30) as response:
            payload = json.load(response)
            if nightly:
                return select_nightly_release(payload) if isinstance(payload, list) else None
            return payload
    except (OSError, ValueError) as error:
        print(f"[paseo-install]: cannot read the latest release of {UPSTREAM}: {error}")
        return None


def download(url, destination):
    with urllib.request.urlopen(url, timeout=120) as response, open(destination, "wb") as output:
        shutil.copyfileobj(response, output)


def install(feed, release):
    url = installer_url(release, platform.machine())
    if url is None:
        print(f"[paseo-install]: {release['tag_name']} has no installer for {platform.machine()}")
        return 1
    with tempfile.TemporaryDirectory() as directory:
        installer = Path(directory) / "Paseo-Setup.exe"
        download(url, installer)
        done = subprocess.run([str(installer), "/S"])
    if done.returncode != 0:
        print(f"[paseo-install]: installer exited with {done.returncode}")
        return 1
    now = installed_repository(feed)
    if now != UPSTREAM:
        print(f"[paseo-install]: installed {release['tag_name']}, but the app still updates from {now}")
        return 1
    print(f"[paseo-install]: installed {release['tag_name']} from {UPSTREAM}")
    return 0


def main():
    if sys.platform != "win32":
        return 0
    app_dir = Path(os.environ["LOCALAPPDATA"]) / "Programs/Paseo"
    feed = app_dir / "resources/app-update.yml"
    settings = Path(os.environ["APPDATA"]) / "Paseo/desktop-settings.json"
    channel = release_channel(settings)
    release = latest_release(channel)
    if release is None:
        return 0 if feed.exists() else 1
    repository, version = installed_repository(feed), installed_version(app_dir)
    if up_to_date(repository, version, release["tag_name"], channel):
        return 0
    have = f"{repository} {version}"
    was_running = paseo_running()
    if was_running and os.environ.get("CHEZMOI_SYNC_REMOTE") != "1":
        print(f"[paseo-install]: {have} is not {UPSTREAM} {release['tag_name']}; quit Paseo and apply again to update")
        return 0
    if was_running:
        print(f"[paseo-install]: stopping Paseo ({have}) to install {release['tag_name']}")
        stop_paseo()
    code = install(feed, release)
    if was_running:
        start_paseo(app_dir / "Paseo.exe")
    return code


if __name__ == "__main__":
    sys.exit(main())
