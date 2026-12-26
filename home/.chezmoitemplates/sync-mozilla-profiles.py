from __future__ import annotations

import argparse
import os
from pathlib import Path
import sys


def profile_roots(home: Path, platform: str, appdata: Path | None = None) -> dict[str, Path]:
    if platform == "darwin":
        return {
            "firefox": home / "Library/Application Support/Firefox/Profiles",
            "thunderbird": home / "Library/Thunderbird/Profiles",
        }
    if platform == "win32":
        roaming = appdata if appdata is not None else home / "AppData/Roaming"
        return {
            "firefox": roaming / "Mozilla/Firefox/Profiles",
            "thunderbird": roaming / "Thunderbird/Profiles",
        }
    return {}


def discover_profiles(profiles_dir: Path) -> list[Path]:
    if not profiles_dir.is_dir():
        return []
    # Profile Switcher profiles live in Profiles/ without appearing in profiles.ini,
    # while unused default placeholders lack prefs.js.
    return sorted(
        entry for entry in profiles_dir.iterdir()
        if entry.is_dir() and (entry / "prefs.js").is_file()
    )


def sync_mozilla_profiles(
    configs: dict[str, dict[str, str]],
    home: Path,
    platform: str = sys.platform,
    appdata: Path | None = None,
    dry_run: bool = False,
) -> list[Path]:
    roots = profile_roots(home, platform, appdata=appdata)
    changed: list[Path] = []
    for app, files in configs.items():
        profiles_dir = roots.get(app)
        if profiles_dir is None:
            continue
        for profile in discover_profiles(profiles_dir):
            for rel_path, content in files.items():
                target = profile / rel_path
                existing = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else None
                if existing == content:
                    continue
                changed.append(target)
                if not dry_run:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(content, encoding="utf-8", newline="\n")
    return changed


def run_cli(
    configs: dict[str, dict[str, str]],
    home: Path,
    argv: list[str] | None = None,
    platform: str = sys.platform,
    appdata: Path | None = None,
) -> int:
    parser = argparse.ArgumentParser(description="Sync Firefox and Thunderbird profile files to initialized profiles.")
    parser.add_argument("--diff", action="store_true", help="preview changes without writing")
    args = parser.parse_args(argv)
    changed = sync_mozilla_profiles(configs, home=home, platform=platform, appdata=appdata, dry_run=args.diff)
    if args.diff:
        print("\n".join(str(path) for path in changed) or "No changes needed.")
    else:
        for path in changed:
            print(f"[mozilla-user-js]: updated {path}")
    return 0
