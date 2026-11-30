#!/usr/bin/env python3
"""Install the Paseo plugins every daemon should have, when they are missing.

An installed plugin is left alone, so `paseo plugin update` and the app's
updates are not undone. Paseo records each install in ~/.paseo/config.json,
which chezmoi merges instead of overwriting.
"""

import json
import shutil
import subprocess
import sys

EVERYWHERE = {"t3-themes": "matchy233/t3-themes"}
# Windows devices are the ones running the desktop app.
WINDOWS = {
    "paseo-chat-polish": "lthieu96/chat-polish",
    "paseo-better-alerts": "matchy233/better-alerts",
}


def run(args, **kwargs):
    return subprocess.run(args, capture_output=True, text=True, **kwargs)


def wanted(platform):
    return {**EVERYWHERE, **(WINDOWS if platform == "win32" else {})}


def main():
    paseo = shutil.which("paseo")
    if paseo is None:
        print("paseo-plugins: paseo CLI not found, skipping")
        return 0
    listing = run([paseo, "plugin", "ls", "--json"])
    if listing.returncode != 0:
        print(f"paseo-plugins: daemon not reachable, skipping: {listing.stderr.strip()}")
        return 0
    installed = {plugin["id"]: plugin["enabled"] for plugin in json.loads(listing.stdout)}
    plugins = wanted(sys.platform)
    unlisted = sorted(plugin for plugin, enabled in installed.items() if enabled and plugin not in plugins)
    if unlisted:
        print(f"paseo-plugins: only on this machine, not in the list: {', '.join(unlisted)}")
    code = 0
    for plugin, source in plugins.items():
        if plugin in installed:
            continue
        done = run([paseo, "plugin", "install", source, "--json"], stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            print(f"paseo-plugins: installing {plugin} failed: {done.stderr.strip()}")
            code = 1
        else:
            print(f"paseo-plugins: installed {plugin} from {source}")
    return code


if __name__ == "__main__":
    sys.exit(main())
