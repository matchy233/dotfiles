#!/usr/bin/env python3
from __future__ import annotations

import argparse
import ctypes
from dataclasses import dataclass
import math
from pathlib import Path
import struct
import sys

LARGE_SCREEN_INCHES = 24.0
CURSORS_KEY = r"Control Panel\Cursors"
SCHEMES_KEY = r"Control Panel\Cursors\Schemes"
ACCESSIBILITY_KEY = r"Software\Microsoft\Accessibility"
# Tests redirect registry reads and writes to a scratch key.
PREFIX = ""

# Ordered to match HKCU\Control Panel\Cursors\Schemes.
SCHEME_ROLES: tuple[tuple[str, str], ...] = (
    ("Arrow", "Seal_default"),
    ("Help", "Seal_default"),
    ("Appstarting", "Seal_loading"),
    ("Wait", "Seal_loading"),
    ("Crosshair", "Seal_default"),
    ("IBeam", "Seal_text"),
    ("NWPen", "Seal_default"),
    ("No", "Seal_unavailable"),
    ("SizeNS", "Seal_vertical"),
    ("SizeWE", "Seal_horizontal"),
    ("SizeNWSE", "Seal_diagonal"),
    ("SizeNESW", "Seal_diagonal2"),
    ("SizeAll", "Seal_move"),
    ("UpArrow", "Seal_default"),
    ("Hand", "Seal_link"),
)
STEMS: tuple[str, ...] = tuple(sorted({stem for _, stem in SCHEME_ROLES}))


@dataclass(frozen=True)
class Profile:
    scheme: str
    cursor_size: int
    base_size: int
    scale: int
    suffix: str


PROFILES: dict[bool, Profile] = {
    False: Profile("Seal Cursor Pack", 2, 48, 1, ""),
    True: Profile("Seal Cursor Pack 64", 3, 64, 2, "_64"),
}


def select_profile(diagonal_inches: float | None) -> Profile:
    return PROFILES[diagonal_inches is not None and diagonal_inches > LARGE_SCREEN_INCHES]


def _pack_chunk(chunk_id: bytes, body: bytes) -> bytes:
    pad = b"\x00" if len(body) & 1 else b""
    return chunk_id + struct.pack("<I", len(body)) + body + pad


def _iter_chunks(buf: bytes, start: int, end: int) -> list[tuple[bytes, bytes]]:
    chunks: list[tuple[bytes, bytes]] = []
    pos = start
    while pos + 8 <= end:
        cid = buf[pos : pos + 4]
        size = struct.unpack_from("<I", buf, pos + 4)[0]
        body = buf[pos + 8 : pos + 8 + size]
        chunks.append((cid, body))
        pos += 8 + size + (size & 1)
    return chunks


def _upscale_xor(xor_bytes: bytes, width: int, height: int) -> bytes:
    stride = width * 4
    out = bytearray()
    for y in range(height):
        row = xor_bytes[y * stride : (y + 1) * stride]
        doubled = b"".join(row[i : i + 4] * 2 for i in range(0, stride, 4))
        out.extend(doubled)
        out.extend(doubled)
    return bytes(out)


def _build_and_mask(xor_bytes: bytes, width: int, height: int) -> bytes:
    row_bytes = ((width + 31) // 32) * 4
    mask = bytearray(row_bytes * height)
    for y in range(height):
        row_offset = y * width * 4
        mask_offset = y * row_bytes
        for x in range(width):
            if xor_bytes[row_offset + x * 4 + 3] == 0:
                mask[mask_offset + x // 8] |= 1 << (7 - (x & 7))
    return bytes(mask)


def _upscale_cur_2x(ico: bytes) -> tuple[bytes, int, int]:
    rsv, kind, count = struct.unpack_from("<HHH", ico, 0)
    w, h, colors, r2, hx, hy, _, boff = struct.unpack_from("<BBBBHHII", ico, 6)
    width = w or 256
    height = h or 256
    bih_size, _, _, _, bpp = struct.unpack_from("<IiiHH", ico, boff)
    if kind != 2 or count != 1 or bpp != 32:
        raise ValueError("expected single 32bpp cursor frame")
    xor_start = boff + bih_size
    xor_src = ico[xor_start : xor_start + width * height * 4]
    w2, h2 = width * 2, height * 2
    xor2 = _upscale_xor(xor_src, width, height)
    and2 = _build_and_mask(xor2, w2, h2)
    bih2 = struct.pack(
        "<IiiHHIIiiII", 40, w2, h2 * 2, 1, 32, 0, len(xor2) + len(and2), 0, 0, 0, 0
    )
    dib2 = bih2 + xor2 + and2
    header = struct.pack("<HHH", rsv, kind, count)
    entry = struct.pack(
        "<BBBBHHII", w2 & 0xFF, h2 & 0xFF, colors, r2, hx * 2, hy * 2, len(dib2), 22
    )
    return header + entry + dib2, w2, h2


def _upscale_fram_list(body: bytes) -> tuple[bytes, tuple[int, int] | None]:
    out = bytearray(b"fram")
    frame_size: tuple[int, int] | None = None
    for cid, sub in _iter_chunks(body, 4, len(body)):
        if cid == b"icon":
            scaled, w2, h2 = _upscale_cur_2x(sub)
            frame_size = (w2, h2)
            out.extend(_pack_chunk(cid, scaled))
        else:
            out.extend(_pack_chunk(cid, sub))
    return bytes(out), frame_size


def _patch_anih(body: bytes, frame_size: tuple[int, int] | None) -> bytes:
    if frame_size is None or len(body) < 36:
        return body
    fields = list(struct.unpack_from("<9I", body, 0))
    fields[3], fields[4] = frame_size
    return struct.pack("<9I", *fields) + body[36:]


def upscale_ani_2x(data: bytes) -> bytes:
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"ACON":
        raise ValueError("not a RIFF ACON cursor")
    rebuilt: list[tuple[bytes, bytes]] = []
    frame_size: tuple[int, int] | None = None
    for cid, body in _iter_chunks(data, 12, len(data)):
        if cid == b"LIST" and body[:4] == b"fram":
            body, frame_size = _upscale_fram_list(body)
        rebuilt.append((cid, body))
    payload = bytearray(b"ACON")
    for cid, body in rebuilt:
        if cid == b"anih":
            body = _patch_anih(body, frame_size)
        payload.extend(_pack_chunk(cid, body))
    return b"RIFF" + struct.pack("<I", len(payload)) + bytes(payload)


def _choose_monitor_inches(monitors: list[tuple[bool, int, int]]) -> float | None:
    valid = [
        (is_primary, math.hypot(w_mm, h_mm) / 25.4)
        for is_primary, w_mm, h_mm in monitors
        if w_mm > 0 and h_mm > 0
    ]
    for is_primary, inches in valid:
        if is_primary:
            return inches
    return valid[0][1] if valid else None


def _read_monitor_mm(device: str) -> tuple[int, int]:
    gdi32 = ctypes.windll.gdi32
    dc = gdi32.CreateDCW("DISPLAY", device, None, None)
    if not dc:
        return 0, 0
    try:
        return gdi32.GetDeviceCaps(dc, 4), gdi32.GetDeviceCaps(dc, 6)
    finally:
        gdi32.DeleteDC(dc)


def primary_screen_inches() -> float | None:
    import ctypes.wintypes as wt

    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        pass

    class MonitorInfoExW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wt.DWORD),
            ("rcMonitor", wt.RECT),
            ("rcWork", wt.RECT),
            ("dwFlags", wt.DWORD),
            ("szDevice", wt.WCHAR * 32),
        ]

    user32 = ctypes.windll.user32
    monitors: list[tuple[bool, int, int]] = []

    @ctypes.WINFUNCTYPE(wt.BOOL, wt.HMONITOR, wt.HDC, ctypes.POINTER(wt.RECT), wt.LPARAM)
    def callback(hmon: int, _hdc: int, _rect: object, _lparam: int) -> bool:
        info = MonitorInfoExW()
        info.cbSize = ctypes.sizeof(info)
        if user32.GetMonitorInfoW(hmon, ctypes.byref(info)):
            w_mm, h_mm = _read_monitor_mm(info.szDevice)
            monitors.append((bool(info.dwFlags & 1), w_mm, h_mm))
        return True

    user32.EnumDisplayMonitors(0, 0, callback, 0)
    return _choose_monitor_inches(monitors)


def read_reg(key: str, name: str) -> int | str | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PREFIX + key) as handle:
            return winreg.QueryValueEx(handle, name)[0]
    except FileNotFoundError:
        return None


def write_reg(key: str, name: str, value: int | str) -> None:
    import winreg

    kind = winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, PREFIX + key) as handle:
        winreg.SetValueEx(handle, name, 0, kind, value)


def _scheme_value(directory: Path, suffix: str) -> str:
    paths = [str(directory / f"{stem}{suffix}.ani") for _, stem in SCHEME_ROLES]
    return ",".join(paths) + ",,"


def desired_settings(
    profile: Profile, seal_dir: Path, seal64_dir: Path
) -> dict[str, dict[str, int | str]]:
    active_dir = seal64_dir if profile.scale == 2 else seal_dir
    cursors: dict[str, int | str] = {
        "": profile.scheme,
        "Scheme Source": 1,
        "CursorBaseSize": profile.base_size,
    }
    for role, stem in SCHEME_ROLES:
        cursors[role] = str(active_dir / f"{stem}{profile.suffix}.ani")
    schemes: dict[str, int | str] = {
        "Seal Cursor Pack": _scheme_value(seal_dir, ""),
    }
    if profile.scale == 2:
        schemes["Seal Cursor Pack 64"] = _scheme_value(seal64_dir, "_64")
    return {
        CURSORS_KEY: cursors,
        SCHEMES_KEY: schemes,
        ACCESSIBILITY_KEY: {"CursorSize": profile.cursor_size},
    }


def pending_files(
    profile: Profile, seal_dir: Path, seal64_dir: Path
) -> list[tuple[Path, bytes]]:
    if profile.scale != 2:
        return []
    updates: list[tuple[Path, bytes]] = []
    for stem in STEMS:
        src = seal_dir / f"{stem}.ani"
        dst = seal64_dir / f"{stem}_64.ani"
        scaled = upscale_ani_2x(src.read_bytes())
        if not dst.is_file() or dst.read_bytes() != scaled:
            updates.append((dst, scaled))
    return updates


def pending_registry(
    settings: dict[str, dict[str, int | str]],
) -> list[tuple[str, str, int | str | None, int | str]]:
    return [
        (key, name, current, wanted)
        for key, values in settings.items()
        for name, wanted in values.items()
        if (current := read_reg(key, name)) != wanted
    ]


def reload_cursors() -> None:
    spi_setcursors = 0x0057
    flags = 0x03
    ctypes.windll.user32.SystemParametersInfoW(spi_setcursors, 0, None, flags)


def preview(
    file_updates: list[tuple[Path, bytes]],
    reg_updates: list[tuple[str, str, int | str | None, int | str]],
) -> None:
    for path, _ in file_updates:
        print(f"generate {path}")
    for key, name, current, wanted in reg_updates:
        print(f"{key}\\{name}: {current} -> {wanted}")
    if not file_updates and not reg_updates:
        print("No changes needed.")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--diff", action="store_true", help="preview changes")
    args = parser.parse_args()
    if sys.platform != "win32":
        return

    home = Path.home()
    seal_dir = home / ".local/share/cursors/seal"
    if not all((seal_dir / f"{stem}.ani").is_file() for stem in STEMS):
        return
    seal64_dir = home / ".local/share/cursors/seal-64"
    profile = select_profile(primary_screen_inches())
    file_updates = pending_files(profile, seal_dir, seal64_dir)
    reg_updates = pending_registry(desired_settings(profile, seal_dir, seal64_dir))

    if args.diff:
        preview(file_updates, reg_updates)
        return
    if not file_updates and not reg_updates:
        return
    for path, payload in file_updates:
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(payload)
    for key, name, _, wanted in reg_updates:
        write_reg(key, name, wanted)
    reload_cursors()


if __name__ == "__main__":
    main()
