#!/usr/bin/env python3
"""Keep Windows user PNPM_HOME, Path, and pnpm config off scoop's junction tree."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import re
import sys
from typing import Optional, Tuple


SCOOP_CONFIG_KEYS = frozenset({
    "cachedir",
    "statedir",
    "storedir",
    "cache-dir",
    "state-dir",
    "store-dir",
})
HWND_BROADCAST = 0xFFFF
WM_SETTINGCHANGE = 0x001A
SMTO_ABORTIFHUNG = 0x0002
BROADCAST_TIMEOUT_MS = 5000


def _path_parts(value: str) -> Tuple[str, ...]:
    return tuple(part.lower() for part in re.split(r"[\\/]+", value.strip()) if part)


def is_scoop_app_path(value: str, app: str) -> bool:
    parts = _path_parts(value)
    target = ("scoop", "apps", app.lower())
    for index in range(len(parts) - 2):
        if parts[index : index + 3] == target:
            return True
    return False


def is_scoop_pnpm_path(value: str) -> bool:
    return is_scoop_app_path(value, "pnpm")


def desired_pnpm_home(current: Optional[str], default_home: str) -> str:
    if not current or not current.strip() or is_scoop_pnpm_path(current):
        return default_home
    return current.strip()


def desired_user_path(current_path: str, pnpm_bin: str, mise_shims: Optional[str] = None) -> str:
    target_parts = _path_parts(pnpm_bin)
    mise_parts = _path_parts(mise_shims) if mise_shims else None
    kept = [
        entry
        for entry in (part.strip() for part in current_path.split(";"))
        if entry and not is_scoop_pnpm_path(entry) and (mise_parts is None or _path_parts(entry) != mise_parts)
    ]
    if mise_shims:
        kept.insert(0, mise_shims)
    if not any(_path_parts(entry) == target_parts for entry in kept):
        kept.append(pnpm_bin)
    return ";".join(kept)


def _is_scoop_config_line(line: str) -> bool:
    key, sep, value = line.partition(":")
    if not sep or key.strip().lower() not in SCOOP_CONFIG_KEYS:
        return False
    cleaned = value.strip().strip("\"'")
    return is_scoop_pnpm_path(cleaned)


def clean_scoop_config_yaml(text: str) -> str:
    kept = [line for line in text.splitlines(keepends=True) if not _is_scoop_config_line(line)]
    return "".join(kept)


def reconcile_config_file(config_file: Path) -> bool:
    if not config_file.is_file():
        return False
    original = config_file.read_text(encoding="utf-8")
    cleaned = clean_scoop_config_yaml(original)
    if cleaned == original:
        return False
    if cleaned.strip():
        config_file.write_text(cleaned, encoding="utf-8")
    else:
        config_file.unlink()
    return True


def _read_reg_value(key: object, name: str) -> Tuple[Optional[str], Optional[int]]:
    import winreg

    try:
        value, reg_type = winreg.QueryValueEx(key, name)
    except FileNotFoundError:
        return None, None
    return str(value), reg_type


def _broadcast_environment_change() -> None:
    ctypes.windll.user32.SendMessageTimeoutW(
        HWND_BROADCAST,
        WM_SETTINGCHANGE,
        0,
        "Environment",
        SMTO_ABORTIFHUNG,
        BROADCAST_TIMEOUT_MS,
        None,
    )


def apply_windows_pnpm_env(local_appdata: Path) -> bool:
    import winreg

    default_home = str(local_appdata / "pnpm")
    changed = False
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        "Environment",
        0,
        winreg.KEY_READ | winreg.KEY_SET_VALUE,
    ) as key:
        current_home, _ = _read_reg_value(key, "PNPM_HOME")
        target_home = desired_pnpm_home(current_home, default_home)
        if current_home != target_home:
            winreg.SetValueEx(key, "PNPM_HOME", 0, winreg.REG_SZ, target_home)
            changed = True

        pnpm_bin = str(Path(target_home) / "bin")
        mise_shims_dir = local_appdata / "mise" / "shims"
        mise_shims = str(mise_shims_dir) if mise_shims_dir.is_dir() else None
        current_path, path_type = _read_reg_value(key, "Path")
        target_path = desired_user_path(current_path or "", pnpm_bin, mise_shims=mise_shims)
        if (current_path or "") != target_path:
            winreg.SetValueEx(
                key,
                "Path",
                0,
                path_type or winreg.REG_EXPAND_SZ,
                target_path,
            )
            changed = True

        bat_config_dir, _ = _read_reg_value(key, "BAT_CONFIG_DIR")
        if bat_config_dir and is_scoop_app_path(bat_config_dir, "bat"):
            winreg.DeleteValue(key, "BAT_CONFIG_DIR")
            changed = True

    Path(pnpm_bin).mkdir(parents=True, exist_ok=True)
    reconcile_config_file(local_appdata / "pnpm" / "config" / "config.yaml")
    if changed:
        _broadcast_environment_change()
    return changed


def main() -> int:
    if sys.platform != "win32":
        return 0
    local_appdata = Path(os.environ.get("LOCALAPPDATA") or (Path.home() / "AppData/Local"))
    apply_windows_pnpm_env(local_appdata)
    return 0


if __name__ == "__main__":
    sys.exit(main())
