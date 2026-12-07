import ctypes
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
import zipfile

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/dot_local/bin/install-fonts.py"


class FontInstallerTest(unittest.TestCase):
    def setUp(self) -> None:
        self.installer = load_script(SCRIPT)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.upstream = root / "upstream"
        self.user_fonts = root / "user"
        self.system_fonts = root / "system"
        self.upstream.mkdir()
        self.system_fonts.mkdir()
        self.registered: list[Path] = []

    def entry(self, source: str, content: bytes, files: list[str], **extra) -> dict:
        path = self.upstream / source
        path.write_bytes(content)
        return {
            "url": path.as_uri(),
            "sha256": hashlib.sha256(content).hexdigest(),
            "files": files,
            **extra,
        }

    def install(self, fonts: list[dict]) -> list[str]:
        return self.installer.install(
            fonts, self.user_fonts, [self.system_fonts], self.registered.append
        )

    def test_missing_font_is_downloaded_under_its_target_name_and_registered(self) -> None:
        entry = self.entry("asset.ttf", b"glyphs", ["My Font.ttf"])

        self.assertEqual(self.install([entry]), ["My Font.ttf"])

        installed = self.user_fonts / "My Font.ttf"
        self.assertEqual(installed.read_bytes(), b"glyphs")
        self.assertEqual(self.registered, [installed])
        self.assertEqual(list(self.user_fonts.iterdir()), [installed])

    def test_second_run_changes_nothing(self) -> None:
        entry = self.entry("asset.ttf", b"glyphs", ["a.ttf"])
        self.install([entry])
        self.registered.clear()

        self.assertEqual(self.install([entry]), [])
        self.assertEqual(self.registered, [])

    def fake_macos_frameworks(
        self, register_ok: bool = True, error_ptr: int = 0, error_code: int = 0
    ) -> tuple[mock.MagicMock, mock.MagicMock]:
        cf, ct = mock.MagicMock(), mock.MagicMock()
        cf.CFURLCreateFromFileSystemRepresentation.return_value = 0x1234
        cf.CFErrorGetCode.return_value = error_code

        def register_font(url, scope, err_ref):
            if error_ptr:
                ctypes.cast(err_ref, ctypes.POINTER(ctypes.c_void_p)).contents.value = error_ptr
            return register_ok

        ct.CTFontManagerRegisterFontsForURL.side_effect = register_font
        return cf, ct

    @unittest.skipUnless(sys.platform == "darwin", "installs into a macOS home")
    def test_run_on_macos_installs_into_the_user_library_and_registers_persistently(self) -> None:
        entry = self.entry("asset.ttf", b"glyphs", ["ci-only-font.ttf"])
        home = self.user_fonts
        cf, ct = self.fake_macos_frameworks(register_ok=True)
        frameworks = {
            "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation": cf,
            "/System/Library/Frameworks/CoreText.framework/CoreText": ct,
        }

        with mock.patch.dict("os.environ", {"HOME": str(home)}):
            with mock.patch("ctypes.CDLL", side_effect=frameworks.__getitem__):
                for _ in range(2):
                    with mock.patch("sys.stdin", io.StringIO(json.dumps([entry]))):
                        self.installer.main()

        installed = home / "Library/Fonts/ci-only-font.ttf"
        self.assertEqual(installed.read_bytes(), b"glyphs")
        raw = os.fsencode(installed)
        cf.CFURLCreateFromFileSystemRepresentation.assert_called_once_with(
            None, raw, len(raw), False
        )
        ct.CTFontManagerRegisterFontsForURL.assert_called_once()
        url_arg, scope_arg, _ = ct.CTFontManagerRegisterFontsForURL.call_args.args
        self.assertEqual((url_arg, scope_arg), (0x1234, 2))
        cf.CFRelease.assert_called_once_with(0x1234)

    def test_macos_registration_accepts_already_registered_and_rejects_other_errors(self) -> None:
        font = self.user_fonts / "a.ttf"

        cf, ct = self.fake_macos_frameworks(register_ok=False, error_ptr=0x5678, error_code=105)
        with mock.patch.object(self.installer, "load_macos_frameworks", return_value=(cf, ct)):
            self.installer.register_for_macos([font])
        cf.CFErrorGetCode.assert_called_once_with(0x5678)
        self.assertEqual(cf.CFRelease.call_args_list, [mock.call(0x5678), mock.call(0x1234)])

        cf, ct = self.fake_macos_frameworks(register_ok=False, error_ptr=0x5678, error_code=104)
        with mock.patch.object(self.installer, "load_macos_frameworks", return_value=(cf, ct)):
            with self.assertRaisesRegex(OSError, r": 104$"):
                self.installer.register_for_macos([font])
        self.assertEqual(cf.CFRelease.call_args_list, [mock.call(0x5678), mock.call(0x1234)])

        cf, ct = self.fake_macos_frameworks(register_ok=False, error_ptr=0)
        with mock.patch.object(self.installer, "load_macos_frameworks", return_value=(cf, ct)):
            with self.assertRaisesRegex(OSError, r": 0$"):
                self.installer.register_for_macos([font])
        cf.CFErrorGetCode.assert_not_called()
        cf.CFRelease.assert_called_once_with(0x1234)

    @unittest.skipUnless(sys.platform == "darwin", "loads macOS CoreText frameworks")
    def test_load_macos_frameworks_binds_coretext_signatures(self) -> None:
        cf, ct = self.installer.load_macos_frameworks()
        self.assertEqual(
            cf.CFURLCreateFromFileSystemRepresentation.argtypes,
            [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_bool],
        )
        self.assertIs(cf.CFURLCreateFromFileSystemRepresentation.restype, ctypes.c_void_p)
        self.assertEqual(cf.CFRelease.argtypes, [ctypes.c_void_p])
        self.assertEqual(cf.CFErrorGetCode.argtypes, [ctypes.c_void_p])
        self.assertIs(cf.CFErrorGetCode.restype, ctypes.c_long)
        self.assertEqual(
            ct.CTFontManagerRegisterFontsForURL.argtypes,
            [ctypes.c_void_p, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p)],
        )
        self.assertIs(ct.CTFontManagerRegisterFontsForURL.restype, ctypes.c_bool)

    def test_wrong_hash_installs_nothing(self) -> None:
        entry = self.entry("asset.ttf", b"glyphs", ["a.ttf"])
        entry["sha256"] = "0" * 64

        with self.assertRaisesRegex(ValueError, "sha256"):
            self.install([entry])

        self.assertFalse((self.user_fonts / "a.ttf").exists())
        self.assertEqual(self.registered, [])

    @unittest.skipUnless(os.name == "nt", "registers fonts for a Windows user")
    def test_run_installs_for_the_current_user_and_activates_the_fonts(self) -> None:
        entry = self.entry("asset.ttf", b"glyphs", ["ci-only-font.ttf"])
        local = self.user_fonts
        registry, windows = mock.MagicMock(), mock.MagicMock()

        with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(local)}):
            with mock.patch.dict("sys.modules", {"winreg": registry}):
                with mock.patch("ctypes.windll", windows):
                    for _ in range(2):
                        stdin = io.StringIO(json.dumps([entry]))
                        with mock.patch("sys.stdin", stdin):
                            self.installer.main()

        installed = local / "Microsoft/Windows/Fonts/ci-only-font.ttf"
        self.assertEqual(installed.read_bytes(), b"glyphs")
        self.assertEqual(
            registry.SetValueEx.call_args.args[1:],
            ("ci-only-font (TrueType)", 0, registry.REG_SZ, str(installed)),
        )
        windows.gdi32.AddFontResourceW.assert_called_once_with(str(installed))
        windows.user32.SendMessageTimeoutW.assert_called_once()
        acl = subprocess.run(
            ["icacls", installed], check=True, capture_output=True
        ).stdout.upper()
        self.assertIn(b"APPLICATION PACKAGES", acl)

    @unittest.skipIf(sys.platform == "linux", "fonts are installed on Windows and macOS")
    def test_only_missing_listed_files_are_taken_from_an_archive(self) -> None:
        archive = self.upstream / "build.zip"
        with zipfile.ZipFile(archive, "w") as output:
            output.writestr("nested/Mono Regular.ttf", b"regular")
            output.writestr("nested/Mono Bold.ttf", b"bold")
            output.writestr("nested/Unused.ttf", b"unused")
        entry = {
            "url": archive.as_uri(),
            "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
            "files": ["Mono Regular.ttf", "Mono Bold.ttf"],
        }
        (self.system_fonts / "Mono Bold.ttf").write_bytes(b"older build")

        self.assertEqual(self.install([entry]), ["Mono Regular.ttf"])

        self.assertEqual(
            (self.user_fonts / "Mono Regular.ttf").read_bytes(), b"regular"
        )
        self.assertEqual(
            [path.name for path in self.user_fonts.iterdir()], ["Mono Regular.ttf"]
        )


if __name__ == "__main__":
    unittest.main()
