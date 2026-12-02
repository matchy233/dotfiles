import contextlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest import mock
import uuid

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_windows-cursors.py"
CURSORS_KEY = r"Control Panel\Cursors"
SCHEMES_KEY = r"Control Panel\Cursors\Schemes"
ACCESSIBILITY_KEY = r"Software\Microsoft\Accessibility"

STEMS = (
    "Seal_default",
    "Seal_diagonal",
    "Seal_diagonal2",
    "Seal_horizontal",
    "Seal_link",
    "Seal_loading",
    "Seal_move",
    "Seal_text",
    "Seal_unavailable",
    "Seal_vertical",
)


def make_cur_frame(
    width: int,
    height: int,
    hotspot: tuple[int, int],
    pixels: list[tuple[int, int, int, int]],
) -> bytes:
    xor_bytes = bytearray()
    for b, g, r, a in pixels:
        xor_bytes.extend((b, g, r, a))
    row_bytes = ((width + 31) // 32) * 4
    and_bytes = bytearray(row_bytes * height)
    for y in range(height):
        for x in range(width):
            if pixels[y * width + x][3] == 0:
                and_bytes[y * row_bytes + x // 8] |= 1 << (7 - x % 8)
    bih = struct.pack(
        "<IiiHHIIiiII",
        40,
        width,
        height * 2,
        1,
        32,
        0,
        len(xor_bytes) + len(and_bytes),
        0,
        0,
        0,
        0,
    )
    dib = bih + bytes(xor_bytes) + bytes(and_bytes)
    header = struct.pack("<HHH", 0, 2, 1)
    entry = struct.pack(
        "<BBBBHHII",
        width & 0xFF,
        height & 0xFF,
        0,
        0,
        hotspot[0],
        hotspot[1],
        len(dib),
        22,
    )
    return header + entry + dib


def make_ani(
    frames: list[bytes],
    disp_rate: int = 5,
    width: int = 0,
    height: int = 0,
) -> bytes:
    anih = struct.pack(
        "<9I", 36, len(frames), len(frames), width, height, 0, 0, disp_rate, 1
    )
    anih_chunk = b"anih" + struct.pack("<I", len(anih)) + anih
    fram_body = bytearray(b"fram")
    for frame in frames:
        fram_body.extend(b"icon")
        fram_body.extend(struct.pack("<I", len(frame)))
        fram_body.extend(frame)
        if len(frame) & 1:
            fram_body.append(0)
    list_chunk = b"LIST" + struct.pack("<I", len(fram_body)) + bytes(fram_body)
    payload = b"ACON" + anih_chunk + list_chunk
    return b"RIFF" + struct.pack("<I", len(payload)) + payload


def parse_ani_frames(data: bytes) -> list[dict]:
    pos = 12
    result = []
    while pos + 8 <= len(data):
        cid = data[pos : pos + 4]
        sz = struct.unpack_from("<I", data, pos + 4)[0]
        if cid == b"LIST" and data[pos + 8 : pos + 12] == b"fram":
            fpos, fend = pos + 12, pos + 8 + sz
            while fpos + 8 <= fend:
                fcid = data[fpos : fpos + 4]
                fsz = struct.unpack_from("<I", data, fpos + 4)[0]
                if fcid == b"icon":
                    ico = data[fpos + 8 : fpos + 8 + fsz]
                    w, h, _, _, hx, hy, bsz, boff = struct.unpack_from(
                        "<BBBBHHII", ico, 6
                    )
                    bih_sz = struct.unpack_from("<I", ico, boff)[0]
                    xor_len = w * h * 4
                    result.append(
                        {
                            "width": w,
                            "height": h,
                            "hotspot": (hx, hy),
                            "xor": ico[boff + bih_sz : boff + bih_sz + xor_len],
                            "and": ico[boff + bih_sz + xor_len : boff + bsz],
                        }
                    )
                fpos += 8 + fsz + (fsz & 1)
        pos += 8 + sz + (sz & 1)
    return result


def populate_seal_dir(base_dir: Path, hotspot_override: tuple[int, int] = (1, 1)) -> None:
    base_dir.mkdir(parents=True, exist_ok=True)
    pixels = [
        (10, 20, 30, 255),
        (0, 0, 0, 0),
        (40, 50, 60, 255),
        (70, 80, 90, 255),
    ]
    for stem in STEMS:
        hs = hotspot_override if any(
            k in stem for k in ("diagonal", "move", "horizontal", "vertical")
        ) else (0, 0)
        frame = make_cur_frame(2, 2, hs, pixels)
        (base_dir / f"{stem}.ani").write_bytes(make_ani([frame], disp_rate=5))


class AniUpscaleTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script(SCRIPT)

    def test_upscale_ani_2x_doubles_dimensions_hotspots_pixels_and_mask(self) -> None:
        pixels = [(1, 2, 3, 255)] * 32
        pixels[1] = (0, 0, 0, 0)  # x=1 -> x2=2..3 (first mask byte)
        pixels[5] = (0, 0, 0, 0)  # x=5 -> x2=10..11 (second mask byte)
        src = make_ani([make_cur_frame(8, 4, (3, 1), pixels)], disp_rate=7)

        out = self.script.upscale_ani_2x(src)
        frames = parse_ani_frames(out)

        self.assertEqual(len(frames), 1)
        frame = frames[0]
        self.assertEqual((frame["width"], frame["height"]), (16, 8))
        self.assertEqual(frame["hotspot"], (6, 2))
        anih = struct.unpack_from("<9I", out, 20)
        self.assertEqual((anih[3], anih[4], anih[7]), (16, 8, 7))
        self.assertEqual(frame["xor"][0:8], bytes([1, 2, 3, 255] * 2))
        self.assertEqual(frame["xor"][8:16], bytes([0, 0, 0, 0] * 2))
        self.assertEqual(frame["xor"][64:128], frame["xor"][0:64])
        # Row 0 & 1: x2=2,3 transparent (byte0=0x30), x2=10,11 transparent (byte1=0x30).
        self.assertEqual(frame["and"][0:2], bytes([0x30, 0x30]))
        self.assertEqual(frame["and"][4:6], bytes([0x30, 0x30]))
        self.assertEqual(frame["and"][8:10], bytes([0x00, 0x00]))

    def test_upscale_ani_rejects_invalid_headers_and_frames(self) -> None:
        for bad in (
            b"RIFF",
            b"NOPE\x04\x00\x00\x00ACON",
            b"RIFF\x04\x00\x00\x00WAVE",
        ):
            with self.assertRaises(ValueError):
                self.script.upscale_ani_2x(bad)
        # Valid ACON with anih and no fram list leaves anih untouched.
        anih = struct.pack("<9I", 36, 0, 0, 12, 12, 0, 0, 5, 1)
        no_fram_payload = b"ACON" + b"anih" + struct.pack("<I", len(anih)) + anih
        no_fram = b"RIFF" + struct.pack("<I", len(no_fram_payload)) + no_fram_payload
        self.assertEqual(self.script.upscale_ani_2x(no_fram), no_fram)

        bad_kind = bytearray(make_cur_frame(2, 2, (0, 0), [(0, 0, 0, 0)] * 4))
        struct.pack_into("<H", bad_kind, 2, 1)
        with self.assertRaises(ValueError):
            self.script.upscale_ani_2x(make_ani([bytes(bad_kind)]))

        bad_bpp = bytearray(make_cur_frame(2, 2, (0, 0), [(0, 0, 0, 0)] * 4))
        struct.pack_into("<H", bad_bpp, 22 + 14, 24)
        with self.assertRaises(ValueError):
            self.script.upscale_ani_2x(make_ani([bytes(bad_bpp)]))

    def test_upscale_ani_preserves_extra_chunks_and_empty_chunks(self) -> None:
        frame = make_cur_frame(2, 2, (0, 0), [(1, 2, 3, 255)] * 4)
        extra_sub = b"JUNK" + struct.pack("<I", 3) + b"abc\x00"
        fram_body = b"fram" + extra_sub + b"icon" + struct.pack("<I", len(frame)) + frame
        info_chunk = b"LIST" + struct.pack("<I", 4) + b"INFO"
        empty_chunk = b"ZERO" + struct.pack("<I", 0)
        anih = struct.pack("<9I", 36, 1, 1, 0, 0, 0, 0, 5, 1)
        payload = (
            b"ACON"
            + info_chunk
            + b"anih"
            + struct.pack("<I", len(anih))
            + anih
            + b"LIST"
            + struct.pack("<I", len(fram_body))
            + fram_body
            + empty_chunk
        )
        src = b"RIFF" + struct.pack("<I", len(payload)) + payload
        out = self.script.upscale_ani_2x(src)
        self.assertIn(b"JUNK", out)
        self.assertIn(b"INFO", out)
        self.assertIn(b"ZERO", out)
        self.assertEqual(len(parse_ani_frames(out)), 1)

    def test_choose_monitor_prefers_primary_and_ignores_invalid(self) -> None:
        choose = self.script._choose_monitor_inches
        self.assertAlmostEqual(
            choose([(False, 310, 174), (True, 597, 336)]), 26.97, places=1
        )
        self.assertAlmostEqual(
            choose([(False, 0, 0), (False, 310, 174)]), 14.0, places=0
        )
        self.assertIsNone(choose([(True, 0, 0)]))
        self.assertIsNone(choose([]))

    @unittest.skipUnless(sys.platform == "win32", "uses Win32 monitor APIs")
    def test_primary_screen_inches_enumerates_monitors(self) -> None:
        inches = self.script.primary_screen_inches()
        self.assertTrue(inches is None or inches > 0)
        with mock.patch("ctypes.windll") as fake_dll:
            fake_dll.shcore.SetProcessDpiAwareness.side_effect = OSError("already set")
            fake_dll.gdi32.CreateDCW.return_value = 0
            self.assertEqual(self.script._read_monitor_mm("DISPLAY1"), (0, 0))

            def fake_enum(hdc, rect, cb, lparam):
                self.assertEqual((hdc, rect, lparam), (0, 0, 0))
                self.assertTrue(cb(1, 0, None, 0))
                self.assertTrue(cb(2, 0, None, 0))
                self.assertTrue(cb(3, 0, None, 0))
                return 1

            def fake_info(hmon, ptr):
                import ctypes

                if hmon == 1:
                    return 0
                # MonitorInfoExW: cbSize(4) + rcMonitor(16) + rcWork(16) + dwFlags(4) + szDevice
                struct_obj = ptr._obj
                struct_obj.dwFlags = 1 if hmon == 3 else 0
                struct_obj.szDevice = f"DISPLAY{hmon}"
                return 1

            sizes = {"DISPLAY2": (310, 174), "DISPLAY3": (597, 336)}
            fake_dll.user32.EnumDisplayMonitors.side_effect = fake_enum
            fake_dll.user32.GetMonitorInfoW.side_effect = fake_info
            with mock.patch.object(
                self.script, "_read_monitor_mm", side_effect=sizes.__getitem__
            ):
                self.assertAlmostEqual(
                    self.script.primary_screen_inches(), 26.97, places=1
                )


@unittest.skipUnless(sys.platform == "win32", "uses the Windows registry")
class WindowsCursorsTest(unittest.TestCase):
    def setUp(self) -> None:
        import winreg

        self.winreg = winreg
        self.scratch = f"Software\\DotfilesTest\\{uuid.uuid4()}"
        self.tempdir = tempfile.TemporaryDirectory()
        self.addCleanup(self.tempdir.cleanup)
        self.home = Path(self.tempdir.name)
        self.seal_dir = self.home / ".local/share/cursors/seal"
        self.seal64_dir = self.home / ".local/share/cursors/seal-64"
        populate_seal_dir(self.seal_dir)

        self.script = load_script(SCRIPT)
        self.script.PREFIX = self.scratch + "\\"
        self.addCleanup(self.delete_tree, self.scratch)
        self.windows = mock.MagicMock()
        for patcher in (mock.patch("ctypes.windll", self.windows),):
            patcher.start()
            self.addCleanup(patcher.stop)

    def delete_tree(self, path: str) -> None:
        hive = self.winreg.HKEY_CURRENT_USER
        try:
            with self.winreg.OpenKey(hive, path) as key:
                count = self.winreg.QueryInfoKey(key)[0]
                children = [self.winreg.EnumKey(key, i) for i in range(count)]
        except FileNotFoundError:
            return
        for child in children:
            self.delete_tree(f"{path}\\{child}")
        self.winreg.DeleteKey(hive, path)

    def value(self, key: str, name: str):
        path = f"{self.scratch}\\{key}"
        with self.winreg.OpenKey(self.winreg.HKEY_CURRENT_USER, path) as handle:
            return self.winreg.QueryValueEx(handle, name)

    def run_script(self, diagonal: float | None, *args: str) -> str:
        output = io.StringIO()
        with (
            mock.patch.object(self.script, "primary_screen_inches", return_value=diagonal),
            mock.patch.object(Path, "home", return_value=self.home),
            mock.patch("sys.argv", ["script", *args]),
            contextlib.redirect_stdout(output),
        ):
            self.script.main()
        return output.getvalue()

    @property
    def reloads(self) -> int:
        return self.windows.user32.SystemParametersInfoW.call_count

    def test_large_screen_generates_64px_and_sets_size_3(self) -> None:
        self.run_script(27.0)

        self.assertEqual(self.value(CURSORS_KEY, ""), ("Seal Cursor Pack 64", self.winreg.REG_SZ))
        self.assertEqual(self.value(CURSORS_KEY, "CursorBaseSize"), (64, self.winreg.REG_DWORD))
        self.assertEqual(self.value(CURSORS_KEY, "Scheme Source"), (1, self.winreg.REG_DWORD))
        self.assertEqual(self.value(ACCESSIBILITY_KEY, "CursorSize"), (3, self.winreg.REG_DWORD))
        expected_arrow = str(self.seal64_dir / "Seal_default_64.ani")
        self.assertEqual(self.value(CURSORS_KEY, "Arrow"), (expected_arrow, self.winreg.REG_SZ))
        self.assertTrue((self.seal64_dir / "Seal_move_64.ani").is_file())
        frames = parse_ani_frames((self.seal64_dir / "Seal_move_64.ani").read_bytes())
        self.assertEqual(frames[0]["hotspot"], (2, 2))
        scheme_val, _ = self.value(SCHEMES_KEY, "Seal Cursor Pack 64")
        self.assertTrue(scheme_val.endswith(",,"))
        self.assertIn(expected_arrow, scheme_val)
        self.assertEqual(self.reloads, 1)
        self.windows.user32.SystemParametersInfoW.assert_called_once_with(
            0x0057, 0, None, 0x03
        )

    def test_24_inch_or_smaller_uses_32px_and_sets_size_2(self) -> None:
        self.run_script(24.0)

        self.assertEqual(self.value(CURSORS_KEY, ""), ("Seal Cursor Pack", self.winreg.REG_SZ))
        self.assertEqual(self.value(CURSORS_KEY, "CursorBaseSize"), (48, self.winreg.REG_DWORD))
        self.assertEqual(self.value(ACCESSIBILITY_KEY, "CursorSize"), (2, self.winreg.REG_DWORD))
        expected_move = str(self.seal_dir / "Seal_move.ani")
        self.assertEqual(self.value(CURSORS_KEY, "SizeAll"), (expected_move, self.winreg.REG_SZ))
        self.assertFalse(self.seal64_dir.exists())
        self.assertEqual(self.reloads, 1)
        self.windows.user32.SystemParametersInfoW.assert_called_once_with(
            0x0057, 0, None, 0x03
        )

    def test_unknown_screen_size_falls_back_to_32px(self) -> None:
        self.run_script(None)

        self.assertEqual(self.value(CURSORS_KEY, "CursorBaseSize"), (48, self.winreg.REG_DWORD))
        self.assertEqual(self.value(ACCESSIBILITY_KEY, "CursorSize"), (2, self.winreg.REG_DWORD))

    def test_second_apply_is_idempotent_and_skips_reload(self) -> None:
        self.run_script(27.0)
        self.windows.user32.SystemParametersInfoW.reset_mock()

        self.assertEqual(self.run_script(27.0), "")
        self.assertEqual(self.reloads, 0)
        self.assertIn("No changes needed", self.run_script(27.0, "--diff"))

    def test_updating_source_ani_regenerates_64px_and_reloads(self) -> None:
        self.run_script(27.0)
        self.windows.user32.SystemParametersInfoW.reset_mock()
        populate_seal_dir(self.seal_dir, hotspot_override=(0, 1))

        diff_output = self.run_script(27.0, "--diff")
        self.assertIn("generate ", diff_output)
        self.assertNotIn("No changes needed", diff_output)

        self.run_script(27.0)

        frames = parse_ani_frames((self.seal64_dir / "Seal_move_64.ani").read_bytes())
        self.assertEqual(frames[0]["hotspot"], (0, 2))
        self.assertEqual(self.reloads, 1)
        self.windows.user32.SystemParametersInfoW.assert_called_once_with(
            0x0057, 0, None, 0x03
        )

    def test_diff_previews_without_writing_files_or_registry(self) -> None:
        output = self.run_script(27.0, "--diff")

        self.assertIn("CursorBaseSize", output)
        self.assertIn("Seal_move_64.ani", output)
        self.assertFalse(self.seal64_dir.exists())
        self.assertEqual(self.reloads, 0)

    def test_missing_source_dir_exits_quietly(self) -> None:
        for file in self.seal_dir.iterdir():
            file.unlink()
        self.seal_dir.rmdir()

        self.assertEqual(self.run_script(27.0), "")
        self.assertEqual(self.reloads, 0)

    def test_other_systems_are_left_alone(self) -> None:
        with mock.patch("sys.platform", "linux"):
            self.assertEqual(self.run_script(27.0), "")
        self.assertEqual(self.reloads, 0)


if __name__ == "__main__":
    unittest.main()
