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

    def test_second_apply_is_idempotent_and_skips_reload(self) -> None:
        self.run_script(27.0)
        self.windows.user32.SystemParametersInfoW.reset_mock()

        self.assertEqual(self.run_script(27.0), "")
        self.assertEqual(self.reloads, 0)
        self.assertIn("No changes needed", self.run_script(27.0, "--diff"))

    def test_other_systems_are_left_alone(self) -> None:
        with mock.patch("sys.platform", "linux"):
            self.assertEqual(self.run_script(27.0), "")
        self.assertEqual(self.reloads, 0)


if __name__ == "__main__":
    unittest.main()
