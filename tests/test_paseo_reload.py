import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_onchange_after_99-reload-paseo-config.py.tmpl"


class PaseoReloadTest(unittest.TestCase):
    def setUp(self):
        self.script = load_script(SCRIPT)
        self.paseo = "/home/me/.local/bin/paseo"
        self.commands = []
        self.status_code = 0
        self.status_stdout = json.dumps({"localDaemon": "running"})
        self.status_stderr = ""
        self.reload_code = 0
        self.reload_stdout = "Configuration reloaded.\n"
        self.reload_stderr = ""

    def fake_run(self, args, **kwargs):
        self.commands.append(list(args))
        self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
        self.assertIs(kwargs.get("check"), False)
        if args[1:] == ["daemon", "status", "--json"]:
            return mock.Mock(
                returncode=self.status_code,
                stdout=self.status_stdout,
                stderr=self.status_stderr,
            )
        if args[1:] == ["daemon", "reload"]:
            return mock.Mock(
                returncode=self.reload_code,
                stdout=self.reload_stdout,
                stderr=self.reload_stderr,
            )
        raise AssertionError(f"unexpected command: {args}")

    def run_reload(self):
        with contextlib.redirect_stderr(io.StringIO()) as err, \
             mock.patch.object(self.script.shutil, "which", return_value=self.paseo), \
             mock.patch.object(self.script.subprocess, "run", side_effect=self.fake_run):
            code = self.script.reload_paseo()
        return code, err.getvalue()

    def test_missing_cli_skips_reload(self):
        self.paseo = None
        code, err = self.run_reload()
        self.assertEqual((code, err, self.commands), (0, "", []))

    def test_stopped_daemon_skips_reload(self):
        self.status_stdout = json.dumps({"localDaemon": "stopped"})
        code, err = self.run_reload()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(self.commands, [[self.paseo, "daemon", "status", "--json"]])

    def test_running_daemon_reloads_cleanly_even_with_restart_warning(self):
        self.reload_stdout = (
            "Configuration reloaded.\n\n"
            "Warning: These changes require a daemon restart:\n  plugins.token-tally.path\n"
        )
        code, err = self.run_reload()
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(
            self.commands,
            [
                [self.paseo, "daemon", "status", "--json"],
                [self.paseo, "daemon", "reload"],
            ],
        )

    def test_status_failure_or_invalid_json_exits_nonzero_for_retry(self):
        for status_code, stdout, stderr, expected in (
            (1, "", "permission denied", "permission denied"),
            (0, "not-json", "", "invalid status JSON"),
        ):
            with self.subTest(status_code=status_code, stdout=stdout):
                self.commands.clear()
                self.status_code = status_code
                self.status_stdout = stdout
                self.status_stderr = stderr
                code, err = self.run_reload()
                self.assertEqual(code, 1)
                self.assertIn(expected, err)
                self.assertEqual(self.commands, [[self.paseo, "daemon", "status", "--json"]])

    def test_find_paseo_checks_windows_app_bin_only_on_windows(self):
        with mock.patch.object(self.script.sys, "platform", "linux"), \
             mock.patch.object(self.script.shutil, "which", return_value="/bin/paseo") as which:
            self.script.find_paseo()
            linux_path = which.call_args.kwargs["path"]
        self.assertNotIn("Programs/Paseo/resources/bin", linux_path)

        with mock.patch.object(self.script.sys, "platform", "win32"), \
             mock.patch.dict(self.script.os.environ, {"LOCALAPPDATA": "/custom/local"}, clear=True), \
             mock.patch.object(self.script.shutil, "which", return_value="paseo.exe") as which:
            self.script.find_paseo()
            win_path = which.call_args.kwargs["path"]
        self.assertIn(str(Path("/custom/local") / "Programs/Paseo/resources/bin"), win_path)

        with mock.patch.object(self.script.sys, "platform", "win32"), \
             mock.patch.dict(self.script.os.environ, {}, clear=True), \
             mock.patch.object(self.script.Path, "home", return_value=Path("/u")), \
             mock.patch.object(self.script.shutil, "which", return_value="paseo.exe") as which:
            self.script.find_paseo()
            fallback_path = which.call_args.kwargs["path"]
        self.assertIn(str(Path("/u") / "AppData/Local" / "Programs/Paseo/resources/bin"), fallback_path)

    def test_reload_failure_exits_nonzero_for_retry(self):
        self.reload_code = 1
        self.reload_stdout = ""
        self.reload_stderr = "invalid config.json"
        code, err = self.run_reload()
        self.assertEqual(code, 1)
        self.assertIn("invalid config.json", err)

    @unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
    def test_template_embeds_config_sha256(self):
        rendered = subprocess.run(
            [
                "chezmoi", "--source", str(ROOT), "execute-template",
                "--override-data", json.dumps({"chezmoi": {"os": "darwin"}}),
                "--file", str(SCRIPT),
            ],
            capture_output=True, encoding="utf-8", check=True,
        ).stdout
        self.assertRegex(rendered, r"# paseo-config-sha256: [0-9a-f]{64}\n")


if __name__ == "__main__":
    unittest.main()
