#!/usr/bin/env python3

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

HOSTS_FILE = ".encrypted/paseo-hosts.json.age"
SETTINGS_FILE = Path(".paseo/plugin-settings/hostdeck/appearance.json")
DEFAULT_CUSTOM_COLOR = "#7a6aa8"


def current_host(data):
    device = (data["chezmoi"]["hostname"].lower(), data["chezmoi"]["os"])
    for host in data.get("paseoHosts", []):
        if (host["machine"].lower(), host["os"]) == device:
            return host
    return None


def envelope(appearance):
    return {
        "version": 1,
        "values": {
            "icon": appearance["icon"],
            "color": appearance["color"],
            "customColor": appearance.get("customColor", DEFAULT_CUSTOM_COLOR),
        },
    }


def capture(*command):
    return subprocess.run(list(command), capture_output=True, text=True, timeout=60)


def load_data():
    chezmoi = capture("chezmoi", "data", "--format", "json")
    if chezmoi.returncode != 0:
        print("[hostdeck-sync]: chezmoi data failed, skipping:", chezmoi.stderr.strip())
        return None
    data = json.loads(chezmoi.stdout)
    encrypted = Path(data["chezmoi"]["sourceDir"]) / HOSTS_FILE
    hosts = capture("chezmoi", "decrypt", str(encrypted))
    if hosts.returncode != 0:
        print("[hostdeck-sync]: cannot decrypt host appearance, skipping:", hosts.stderr.strip())
        return None
    return {**data, **json.loads(hosts.stdout)}


def find_paseo():
    home = Path.home()
    fallbacks = [str(home / ".local/bin"), str(home / ".local/share/paseo/npm/bin")]
    if sys.platform == "win32":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData/Local"))
        fallbacks.append(str(local_app / "Programs/Paseo/resources/bin"))
    return shutil.which("paseo", path=os.pathsep.join([os.environ.get("PATH", ""), *fallbacks]))


def write_settings(target, desired):
    current = None
    if target.exists():
        try:
            current = json.loads(target.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            current = None
    if current == desired:
        return False
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(desired, indent=2) + "\n", encoding="utf-8", newline="\n")
    tmp.replace(target)
    return True


def main():
    data = load_data()
    if data is None:
        return 0
    host = current_host(data)
    if host is None or "hostdeck" not in host:
        return 0
    target = Path.home() / SETTINGS_FILE
    changed = write_settings(target, envelope(host["hostdeck"]))
    if not changed:
        return 0
    exe = find_paseo()
    if exe is None:
        return 0
    reloaded = capture(exe, "plugin", "reload", "hostdeck")
    if reloaded.returncode != 0:
        print("[hostdeck-sync]: reload skipped:", reloaded.stderr.strip())
    return 0


if __name__ == "__main__":
    sys.exit(main())
