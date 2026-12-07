#!/usr/bin/env python3
"""Install the shared fonts for the current Windows or macOS user.

Reads the font list (.chezmoidata/fonts.yaml) as JSON on stdin. A font that is
already installed is never replaced.
"""

from __future__ import annotations

import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from collections.abc import Callable
from pathlib import Path
from urllib.parse import urlsplit

ARCHIVE_SUFFIXES = (".7z", ".zip", ".gz")
REGISTRY_KEY = r"Software\Microsoft\Windows NT\CurrentVersion\Fonts"
# ALL APPLICATION PACKAGES and ALL RESTRICTED APPLICATION PACKAGES.
PACKAGED_APP_SIDS = ("*S-1-15-2-1", "*S-1-15-2-2")
MACOS_SCOPE_PERSISTENT = 2
MACOS_ALREADY_REGISTERED = 105


def missing_files(font: dict, present: set[str]) -> list[str]:
    if any(name.lower() in present for name in font.get("installed_as", [])):
        return []
    return [name for name in font["files"] if name.lower() not in present]


def download(url: str, sha256: str, destination: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "font-installer"})
    with urllib.request.urlopen(request, timeout=60) as response:
        with destination.open("wb") as output:
            shutil.copyfileobj(response, output)
    digest = hashlib.sha256()
    with destination.open("rb") as downloaded:
        while chunk := downloaded.read(1 << 20):
            digest.update(chunk)
    if digest.hexdigest() != sha256:
        raise ValueError(f"sha256 mismatch for {url}: got {digest.hexdigest()}")


def extract(archive: Path, destination: Path) -> None:
    destination.mkdir(exist_ok=True)
    # The system bsdtar reads 7z, zip and tar.gz; a GNU tar earlier on PATH does not.
    if sys.platform == "darwin":
        tar = Path("/usr/bin/tar")
    else:
        tar = Path(os.environ["SystemRoot"]) / "System32/tar.exe"
    subprocess.run([tar, "-xf", archive, "-C", destination], check=True)


def fetch(font: dict, names: list[str], workdir: Path) -> dict[str, Path]:
    suffix = Path(urlsplit(font["url"]).path).suffix.lower()
    payload = workdir / f"download{suffix}"
    download(font["url"], font["sha256"], payload)
    if suffix not in ARCHIVE_SUFFIXES:
        return {names[0]: payload}

    extracted = workdir / "extracted"
    extract(payload, extracted)
    found = {path.name: path for path in extracted.rglob("*") if path.is_file()}
    return {name: found[name] for name in names}


def place(source: Path, destination: Path, register: Callable[[Path], None]) -> None:
    staging = destination.with_name(destination.name + ".partial")
    shutil.copyfile(source, staging)
    # The file gets its final name last: a run cut off earlier is redone in full,
    # because only the final name counts as installed.
    register(destination)
    staging.replace(destination)


def install(
    fonts: list[dict],
    user_dir: Path,
    system_dirs: list[Path],
    register: Callable[[Path], None],
) -> list[str]:
    present = {
        path.name.lower()
        for directory in (user_dir, *system_dirs)
        if directory.is_dir()
        for path in directory.iterdir()
    }
    installed = []
    for font in fonts:
        names = missing_files(font, present)
        if not names:
            continue
        print(f"Downloading {font['url']}", flush=True)
        user_dir.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as workdir:
            for name, source in fetch(font, names, Path(workdir)).items():
                place(source, user_dir / name, register)
                installed.append(name)
    return installed


def register_for_user(path: Path) -> None:
    import winreg

    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, REGISTRY_KEY) as key:
        value = f"{path.stem} (TrueType)"
        winreg.SetValueEx(key, value, 0, winreg.REG_SZ, str(path))


def allow_packaged_apps(font_dir: Path) -> None:
    """Let Store apps such as Windows Terminal read per-user fonts."""
    font_dir.mkdir(parents=True, exist_ok=True)
    grants = [f"{sid}:(OI)(CI)(RX)" for sid in PACKAGED_APP_SIDS]
    subprocess.run(
        ["icacls", font_dir, "/grant", *grants],
        check=True,
        stdout=subprocess.DEVNULL,
    )


def activate(paths: list[Path]) -> None:
    """Make new fonts usable without signing out."""
    for path in paths:
        ctypes.windll.gdi32.AddFontResourceW(str(path))
    broadcast, font_change, abort_if_hung = 0xFFFF, 0x001D, 0x0002
    ctypes.windll.user32.SendMessageTimeoutW(
        broadcast, font_change, 0, 0, abort_if_hung, 1000, None
    )


def load_macos_frameworks() -> tuple[ctypes.CDLL, ctypes.CDLL]:
    cf = ctypes.CDLL(
        "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
    )
    ct = ctypes.CDLL("/System/Library/Frameworks/CoreText.framework/CoreText")
    cf.CFURLCreateFromFileSystemRepresentation.argtypes = [
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_long,
        ctypes.c_bool,
    ]
    cf.CFURLCreateFromFileSystemRepresentation.restype = ctypes.c_void_p
    cf.CFRelease.argtypes = [ctypes.c_void_p]
    cf.CFErrorGetCode.argtypes = [ctypes.c_void_p]
    cf.CFErrorGetCode.restype = ctypes.c_long
    ct.CTFontManagerRegisterFontsForURL.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    ct.CTFontManagerRegisterFontsForURL.restype = ctypes.c_bool
    return cf, ct


def register_for_macos(paths: list[Path]) -> None:
    # fontd skips ~/Library/Fonts if it did not exist at daemon start; explicit
    # registration after placement notifies fontd without requiring a reboot.
    cf, ct = load_macos_frameworks()
    for path in paths:
        raw = os.fsencode(path)
        url = cf.CFURLCreateFromFileSystemRepresentation(None, raw, len(raw), False)
        err = ctypes.c_void_p()
        try:
            if not ct.CTFontManagerRegisterFontsForURL(
                url, MACOS_SCOPE_PERSISTENT, ctypes.byref(err)
            ):
                code = cf.CFErrorGetCode(err.value) if err.value else 0
                if code != MACOS_ALREADY_REGISTERED:
                    raise OSError(f"CoreText font registration failed for {path}: {code}")
        finally:
            if err.value:
                cf.CFRelease(err.value)
            cf.CFRelease(url)


def install_for_macos(fonts: list[dict]) -> list[str]:
    user_dir = Path.home() / "Library/Fonts"
    system_dirs = [
        Path("/Library/Fonts"),
        Path("/System/Library/Fonts"),
        Path("/System/Library/Fonts/Supplemental"),
    ]
    # CoreText reads the file at its final URL, so registration runs after place().
    installed = install(fonts, user_dir, system_dirs, lambda path: None)
    if installed:
        register_for_macos([user_dir / name for name in installed])
    return installed


def install_for_windows(fonts: list[dict]) -> list[str]:
    user_dir = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/Windows/Fonts"
    system_dir = Path(os.environ["SystemRoot"]) / "Fonts"
    allow_packaged_apps(user_dir)
    installed = install(fonts, user_dir, [system_dir], register_for_user)
    if installed:
        activate([user_dir / name for name in installed])
    return installed


def main() -> None:
    fonts = json.load(sys.stdin)
    on_macos = sys.platform == "darwin"
    installer = install_for_macos if on_macos else install_for_windows
    print(f"Fonts installed: {len(installer(fonts))}")


if __name__ == "__main__":
    main()
