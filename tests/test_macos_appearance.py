import contextlib
import io
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_macos-appearance.py.tmpl"
THEME_FIELD = "{{ .themeMode | quote }}"
STYLE = "AppleInterfaceStyle"
AUTO = "AppleInterfaceStyleSwitchesAutomatically"


class FakeMac:
    """Answers the defaults and osascript commands from an in-memory preference set."""

    def __init__(self, *, dark: bool, auto: bool = False, denied: bool = False):
        self.dark, self.auto, self.denied = dark, auto, denied
        self.changes: list[list[str]] = []

    def run(self, command: list[str], **_options) -> subprocess.CompletedProcess:
        def done(code: int = 0, out: str = "", err: str = ""):
            return subprocess.CompletedProcess(command, code, out, err)

        if command[:3] == ["defaults", "read", "-g"]:
            if command[3] == STYLE:
                return done(out="Dark\n") if self.dark else done(1)
            return done(out="1\n") if self.auto else done(1)
        self.changes.append(command)
        if command[0] == "osascript":
            if self.denied:
                return done(1, err="Not authorized to send Apple events. (-1743)")
            self.dark = command[-1].endswith("to true")
        else:
            self.auto = False
        return done()


class MacosAppearanceTest(unittest.TestCase):
    def load_script(self, theme: str):
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn(THEME_FIELD, source)
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        rendered = Path(directory.name) / "macos_appearance.py"
        rendered.write_text(source.replace(THEME_FIELD, json.dumps(theme)), "utf-8")
        return load_script(rendered)

    def apply(self, theme: str, mac: FakeMac, *arguments: str, platform="darwin") -> str:
        script = self.load_script(theme)
        output = io.StringIO()
        with (
            mock.patch("subprocess.run", mac.run),
            mock.patch("sys.platform", platform),
            mock.patch("sys.argv", ["script", *arguments]),
            contextlib.redirect_stdout(output),
        ):
            script.main()
        return output.getvalue()

    def test_dark_mac_on_auto_becomes_fixed_light(self) -> None:
        mac = FakeMac(dark=True, auto=True)

        self.assertEqual(self.apply("light", mac), "")

        self.assertEqual((mac.dark, mac.auto), (False, False))

    def test_light_mac_becomes_dark(self) -> None:
        mac = FakeMac(dark=False)

        self.apply("dark", mac)

        self.assertTrue(mac.dark)

    def test_matching_mac_is_not_touched(self) -> None:
        for theme in ("light", "dark"):
            mac = FakeMac(dark=theme == "dark")

            self.assertEqual(self.apply(theme, mac), "")

            self.assertEqual(mac.changes, [])

    def test_auto_switching_is_turned_off_without_an_apple_event(self) -> None:
        mac = FakeMac(dark=False, auto=True)

        self.apply("light", mac)

        self.assertFalse(mac.auto)
        self.assertEqual([command[0] for command in mac.changes], ["defaults"])

    def test_denied_automation_permission_is_explained(self) -> None:
        mac = FakeMac(dark=False, denied=True)

        output = self.apply("dark", mac)

        self.assertIn("-1743", output)
        self.assertIn("Privacy & Security > Automation", output)

    def test_unanswered_permission_prompt_does_not_stop_the_apply(self) -> None:
        mac = FakeMac(dark=False)

        def hang(command, **options):
            if command[0] == "osascript":
                raise subprocess.TimeoutExpired(command, options["timeout"])
            return mac.run(command, **options)

        stuck = mock.Mock(run=hang)

        self.assertIn("Privacy & Security > Automation", self.apply("dark", stuck))

    def test_preview_lists_changes_without_writing(self) -> None:
        mac = FakeMac(dark=True, auto=True)

        output = self.apply("light", mac, "--diff")

        self.assertIn("mode: dark -> light", output)
        self.assertIn("automatic switching: on -> off", output)
        self.assertEqual(mac.changes, [])
        matching = FakeMac(dark=False)
        self.assertIn("No changes needed", self.apply("light", matching, "--diff"))

    def test_other_systems_are_left_alone(self) -> None:
        mac = FakeMac(dark=True)

        self.apply("light", mac, platform="linux")

        self.assertEqual(mac.changes, [])

    def test_unknown_theme_is_rejected(self) -> None:
        with self.assertRaises(KeyError):
            self.load_script("sepia")


if __name__ == "__main__":
    unittest.main()
