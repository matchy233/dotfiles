import contextlib
import io
from pathlib import Path
import subprocess
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_macos-screenshots.py"
CLIPBOARD = {"target": "clipboard", "target-screenshot": "clipboard"}


class FakeMac:
    """Answers the defaults and killall commands from an in-memory screencapture domain."""

    def __init__(self, **preferences: str):
        self.preferences = {key.replace("_", "-"): value for key, value in preferences.items()}
        self.changes: list[list[str]] = []

    def run(self, command: list[str], **_options) -> subprocess.CompletedProcess:
        def done(code: int = 0, out: str = ""):
            return subprocess.CompletedProcess(command, code, out, "")

        if command[:3] == ["defaults", "read", "com.apple.screencapture"]:
            value = self.preferences.get(command[3])
            return done(1) if value is None else done(out=f"{value}\n")
        self.changes.append(command)
        if command[:3] == ["defaults", "write", "com.apple.screencapture"]:
            self.preferences[command[3]] = command[4]
        return done()


class MacosScreenshotsTest(unittest.TestCase):
    def apply(self, mac: FakeMac, *arguments: str, platform="darwin") -> str:
        script = load_script(SCRIPT)
        output = io.StringIO()
        with (
            mock.patch("subprocess.run", mac.run),
            mock.patch("sys.platform", platform),
            mock.patch("sys.argv", ["script", *arguments]),
            contextlib.redirect_stdout(output),
        ):
            script.main()
        return output.getvalue()

    def test_screenshots_saved_to_files_go_to_the_clipboard(self) -> None:
        # The newer per-kind key wins over "target", so both have to be set.
        mac = FakeMac(target="clipboard", target_screenshot="file", target_screenrecording="file")

        self.apply(mac)

        self.assertEqual(mac.preferences, {**CLIPBOARD, "target-screenrecording": "file"})
        self.assertIn(["killall", "SystemUIServer"], mac.changes)

    def test_fresh_mac_gets_both_keys(self) -> None:
        mac = FakeMac()

        self.apply(mac)

        self.assertEqual(mac.preferences, CLIPBOARD)

    def test_configured_mac_is_not_touched(self) -> None:
        mac = FakeMac(target="clipboard", target_screenshot="clipboard")

        self.assertEqual(self.apply(mac), "")

        self.assertEqual(mac.changes, [])

    def test_preview_lists_changes_without_writing(self) -> None:
        mac = FakeMac(target_screenshot="file")

        output = self.apply(mac, "--diff")

        self.assertIn("target: unset -> clipboard", output)
        self.assertIn("target-screenshot: file -> clipboard", output)
        self.assertEqual(mac.changes, [])
        self.assertIn("No changes needed", self.apply(FakeMac(target="clipboard", target_screenshot="clipboard"), "--diff"))

    def test_failed_write_fails_the_apply(self) -> None:
        def refuse(command, **options):
            if command[1] == "write" and options.get("check"):
                raise subprocess.CalledProcessError(1, command)
            return subprocess.CompletedProcess(command, 1, "", "")

        with self.assertRaises(subprocess.CalledProcessError):
            self.apply(mock.Mock(run=refuse))

    def test_other_systems_are_left_alone(self) -> None:
        mac = FakeMac()

        self.apply(mac, platform="linux")

        self.assertEqual(mac.changes, [])


if __name__ == "__main__":
    unittest.main()
