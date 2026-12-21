import contextlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_after_96-sync-hostdeck.py"

HOSTS = [
    {
        "label": "desk",
        "machine": "Desk",
        "os": "windows",
        "hostdeck": {"icon": "desktop", "color": "indigo"},
    },
    {
        "label": "desk-wsl",
        "machine": "desk",
        "os": "linux",
        "hostdeck": {"icon": "server", "color": "none"},
    },
    {
        "label": "mini",
        "machine": "mini",
        "os": "darwin",
        "hostdeck": {"icon": "mini", "color": "custom", "customColor": "#123456"},
    },
    {
        "label": "plain",
        "machine": "plain",
        "os": "linux",
    },
]


class HostdeckSyncTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)

    def run_main(self, hostname, os_name, existing=None, decrypt_code=0, reload_code=0, paseo="/bin/paseo"):
        calls = []
        chezmoi_data = {"chezmoi": {"hostname": hostname, "os": os_name, "sourceDir": "/src/home"}}

        def fake_run(args, **kwargs):
            calls.append(list(args))
            if args[:2] == ["chezmoi", "data"]:
                return mock.Mock(returncode=0, stdout=json.dumps(chezmoi_data), stderr="")
            if args[:2] == ["chezmoi", "decrypt"]:
                return mock.Mock(returncode=decrypt_code, stdout=json.dumps({"paseoHosts": HOSTS}), stderr="no key")
            if args[1:] == ["plugin", "reload", "hostdeck"]:
                return mock.Mock(returncode=reload_code, stdout="", stderr="down")
            raise AssertionError(f"unexpected command: {args}")

        with tempfile.TemporaryDirectory() as home, contextlib.redirect_stdout(io.StringIO()) as out:
            target = Path(home) / self.script.SETTINGS_FILE
            if existing is not None:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(json.dumps(existing), encoding="utf-8")
            with mock.patch.object(self.script.Path, "home", return_value=Path(home)), \
                 mock.patch.object(self.script.shutil, "which", return_value=paseo), \
                 mock.patch.object(self.script.subprocess, "run", side_effect=fake_run):
                code = self.script.main()
            written = json.loads(target.read_text(encoding="utf-8")) if target.exists() else None
        return code, written, calls, out.getvalue()

    def test_writes_matching_host_appearance_and_reloads_hostdeck(self):
        code, written, calls, _ = self.run_main("DESK", "windows")

        self.assertEqual(code, 0)
        self.assertEqual(
            written,
            {"version": 1, "values": {"icon": "desktop", "color": "indigo", "customColor": "#7a6aa8"}},
        )
        self.assertIn(["/bin/paseo", "plugin", "reload", "hostdeck"], calls)

    def test_distinguishes_wsl_from_windows_on_the_same_machine(self):
        code, written, _, _ = self.run_main("desk", "linux")

        self.assertEqual(code, 0)
        self.assertEqual(
            written,
            {"version": 1, "values": {"icon": "server", "color": "none", "customColor": "#7a6aa8"}},
        )

    def test_preserves_custom_hex_color(self):
        code, written, _, _ = self.run_main("mini", "darwin")

        self.assertEqual(code, 0)
        self.assertEqual(written["values"]["customColor"], "#123456")

    def test_skips_write_and_reload_when_already_matching(self):
        existing = {"version": 1, "values": {"icon": "desktop", "color": "indigo", "customColor": "#7a6aa8"}}

        code, _, calls, _ = self.run_main("desk", "windows", existing=existing)

        self.assertEqual(code, 0)
        self.assertFalse(any("reload" in c for c in calls))

    def test_skips_hosts_without_hostdeck_settings_or_without_key(self):
        for hostname, os_name, decrypt_code in (("plain", "linux", 0), ("desk", "windows", 1), ("other", "linux", 0)):
            with self.subTest(hostname=hostname, decrypt_code=decrypt_code):
                code, written, calls, _ = self.run_main(hostname, os_name, decrypt_code=decrypt_code)
                self.assertEqual((code, written), (0, None))
                self.assertFalse(any("reload" in c for c in calls))


if __name__ == "__main__":
    unittest.main()
