#!/usr/bin/env python3
"""Save the Windows Terminal color scheme picked in Settings for light or dark mode.

Pick a scheme in Windows Terminal (Settings > Defaults > Appearance), then run
`python scripts/save-terminal-scheme.py light` (or `dark`). For one profile, pick it
in that profile's Appearance and add `--profile "<name>"`. The scheme is written to
home/.chezmoidata/terminal.json, committed, pushed, and synced to every managed
device with scripts/sync-hosts.py. `--no-push` stops after the commit.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).absolute().parents[1]
DATA = "home/.chezmoidata/terminal.json"
TEMPLATE = "home/.chezmoiscripts/run_after_windows-terminal-settings.py.tmpl"
MODES = ("light", "dark")


def run(command: list, stdin: str | None = None, capture: bool = True) -> str:
    result = subprocess.run(
        [str(part) for part in command],
        input=stdin,
        capture_output=capture,
        encoding="utf-8",
        check=True,
    )
    return result.stdout or ""


def picked_scheme(root: Path, mode: str, profile: str | None) -> dict:
    template = (root / TEMPLATE).read_text(encoding="utf-8")
    rendered = run(["chezmoi", "--source", root, "execute-template"], template)
    target = ["--profile", profile] if profile else []
    return json.loads(run([sys.executable, "-", "--capture", mode, *target], rendered))


def with_scheme(data: dict, mode: str, scheme: dict, profile: str | None) -> dict:
    schemes = data["terminalSchemes"]
    if profile is None:
        changed = {"defaults": {**schemes["defaults"], mode: scheme}}
    else:
        profiles = schemes.get("profiles", {})
        changed = {"profiles": {**profiles, profile: {**profiles.get(profile, {}), mode: scheme}}}
    return {**data, "terminalSchemes": {**schemes, **changed}}


def save(mode: str, push: bool, root: Path = ROOT, profile: str | None = None) -> int:
    path = root / DATA
    data = json.loads(path.read_text(encoding="utf-8"))
    try:
        branch = run(["git", "-C", root, "branch", "--show-current"]).strip()
        if push and branch != "main":
            print(f"On {branch!r}, not main: switch to main or pass --no-push.", file=sys.stderr)
            return 1
        scheme = picked_scheme(root, mode, profile)
        updated = with_scheme(data, mode, scheme, profile)
        target = f"{scheme['name']} for {profile}" if profile else scheme["name"]
        if updated == data:
            print(f"Already saved: {target} in {mode} mode.")
            return 0
        path.write_bytes((json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode())
        message = f"feat(windows-terminal): use {target} in {mode} mode"
        run(["git", "-C", root, "commit", "-m", message, "--", DATA])
        print(f"Committed: {message}")
        if push:
            run(["git", "-C", root, "push"], capture=False)
            run([sys.executable, root / "scripts/sync-hosts.py"], capture=False)
    except subprocess.CalledProcessError as error:
        print(f"Failed: {' '.join(error.cmd)}\n{error.stderr or ''}", file=sys.stderr)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=MODES, help="the Windows mode this scheme is for")
    parser.add_argument("--profile", help="save the pick of this Terminal profile only")
    parser.add_argument("--no-push", action="store_true", help="commit only")
    args = parser.parse_args()
    return save(args.mode, not args.no_push, profile=args.profile)


if __name__ == "__main__":
    sys.exit(main())
