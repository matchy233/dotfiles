#!/usr/bin/env python3
"""Make sure Windows has the Paseo desktop app built from the fork.

The app updates itself from the repository named in its app-update.yml, so a
fork build stays a fork build. Anything else (missing, or the official build)
is replaced with the fork's latest release, unless Paseo is running.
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
import urllib.request

FORK = "matchy233/paseo"
RELEASE_API = f"https://api.github.com/repos/{FORK}/releases/latest"
ARCHITECTURES = {"AMD64": "x64", "ARM64": "arm64"}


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


def download(url, destination):
    with urllib.request.urlopen(url, timeout=120) as response, open(destination, "wb") as output:
        shutil.copyfileobj(response, output)


def install(feed):
    with urllib.request.urlopen(RELEASE_API, timeout=30) as response:
        release = json.load(response)
    url = installer_url(release, platform.machine())
    if url is None:
        print(f"paseo: {release['tag_name']} has no installer for {platform.machine()}")
        return 1
    with tempfile.TemporaryDirectory() as directory:
        installer = Path(directory) / "Paseo-Setup.exe"
        download(url, installer)
        done = subprocess.run([str(installer), "/S"])
    if done.returncode != 0:
        print(f"paseo: installer exited with {done.returncode}")
        return 1
    now = installed_repository(feed)
    if now != FORK:
        print(f"paseo: installed {release['tag_name']}, but the app still updates from {now}")
        return 1
    print(f"paseo: installed {release['tag_name']} from {FORK}")
    return 0


def main():
    if sys.platform != "win32":
        return 0
    feed = Path(os.environ["LOCALAPPDATA"]) / "Programs/Paseo/resources/app-update.yml"
    current = installed_repository(feed)
    if current == FORK:
        return 0
    if paseo_running():
        print(f"paseo: this build updates from {current}, not {FORK}; quit Paseo and run chezmoi apply again")
        return 0
    return install(feed)


if __name__ == "__main__":
    sys.exit(main())
