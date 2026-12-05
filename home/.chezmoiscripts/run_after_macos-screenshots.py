#!/usr/bin/env python3
"""Send macOS screenshots to the clipboard instead of the Desktop.

Screen recordings are still saved as files.

Run this file with --diff to preview the changes without writing.
"""

from __future__ import annotations

import argparse
import subprocess
import sys

DOMAIN = "com.apple.screencapture"
# "target-screenshot" wins over "target" where macOS has it, so both are set.
KEYS = ("target", "target-screenshot")
DESTINATION = "clipboard"


def run(command: list[str], **options) -> subprocess.CompletedProcess:
    return subprocess.run(command, capture_output=True, text=True, **options)


def preference(key: str) -> str:
    result = run(["defaults", "read", DOMAIN, key])
    return result.stdout.strip() if result.returncode == 0 else ""


def pending() -> dict[str, str]:
    """The keys to change, with their current values."""
    current = {key: preference(key) for key in KEYS}
    return {key: value for key, value in current.items() if value != DESTINATION}


def apply() -> None:
    changes = pending()
    for key in changes:
        run(["defaults", "write", DOMAIN, key, DESTINATION], check=True)
    if changes:
        run(["killall", "SystemUIServer"])


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--diff", action="store_true", help="preview changes")
    args = parser.parse_args()
    if sys.platform != "darwin":
        return

    if args.diff:
        lines = [f"{key}: {value or 'unset'} -> {DESTINATION}" for key, value in pending().items()]
        print("\n".join(lines) or "No changes needed.")
    else:
        apply()


if __name__ == "__main__":
    main()
