#!/usr/bin/env python3
"""Save the Windows Terminal color scheme picked in Settings for light or dark mode.

Pick a scheme in Windows Terminal (Settings > Defaults > Appearance), then run
`python scripts/save-terminal-scheme.py light` (or `dark`). The scheme is written to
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


def run(command: list, stdin: str | None = None, capture: bool = True) -> str:
    result = subprocess.run(
        [str(part) for part in command],
        input=stdin,
        capture_output=capture,
        encoding="utf-8",
        check=True,
    )
    return result.stdout or ""


def picked_scheme(root: Path) -> dict:
    template = (root / TEMPLATE).read_text(encoding="utf-8")
    rendered = run(["chezmoi", "--source", root, "execute-template"], template)
    return json.loads(run([sys.executable, "-", "--capture"], rendered))


def with_scheme(data: dict, mode: str, scheme: dict) -> dict:
    return {**data, "terminalSchemes": {**data["terminalSchemes"], mode: scheme}}


def save(mode: str, push: bool, root: Path = ROOT) -> int:
    path = root / DATA
    data = json.loads(path.read_text(encoding="utf-8"))
    try:
        branch = run(["git", "-C", root, "branch", "--show-current"]).strip()
        if push and branch != "main":
            print(f"On {branch!r}, not main: switch to main or pass --no-push.", file=sys.stderr)
            return 1
        scheme = picked_scheme(root)
        updated = with_scheme(data, mode, scheme)
        if updated == data:
            print(f"{mode} mode already uses {scheme['name']}.")
            return 0
        path.write_bytes((json.dumps(updated, ensure_ascii=False, indent=2) + "\n").encode())
        message = f"feat(windows-terminal): use {scheme['name']} in {mode} mode"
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
    modes = sorted(json.loads((ROOT / DATA).read_text(encoding="utf-8"))["terminalSchemes"])
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=modes, help="the Windows mode this scheme is for")
    parser.add_argument("--no-push", action="store_true", help="commit only")
    args = parser.parse_args()
    return save(args.mode, not args.no_push)


if __name__ == "__main__":
    sys.exit(main())
