import contextlib
import io
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_onchange_after_22-mise-install.py.tmpl"
CONFIG = ROOT / "home/dot_config/mise/config.toml"


class MiseInstallTest(unittest.TestCase):
    def test_mise_config_declares_node_lts(self) -> None:
        self.assertTrue(CONFIG.is_file(), CONFIG)
        text = CONFIG.read_text(encoding="utf-8")
        self.assertIn("[tools]", text)
        self.assertIn('node = "lts"', text)

    def test_skips_cleanly_when_mise_is_missing(self) -> None:
        script = load_script(SCRIPT)
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            stderr = io.StringIO()
            with mock.patch.object(script.shutil, "which", return_value=None), \
                 mock.patch.dict(script.os.environ, {"PATH": ""}, clear=True), \
                 contextlib.redirect_stderr(stderr):
                code = script.install_mise_tools(home)

        self.assertEqual(code, 0)
        self.assertIn("mise not found", stderr.getvalue())

    def test_finds_mise_in_local_bin_or_darwin_package_bins_and_installs(self) -> None:
        script = load_script(SCRIPT)
        calls = []

        def fake_which(command: str, path: str | None = None) -> str | None:
            if command != "mise" or not path:
                return None
            for entry in path.split(":"):
                if entry == "/opt/zerobrew/prefix/bin":
                    return "/opt/zerobrew/prefix/bin/mise"
            return None

        def fake_run(command, **kwargs):
            calls.append((command, kwargs.get("cwd")))
            return subprocess.CompletedProcess(command, 0)

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with mock.patch.object(script.sys, "platform", "darwin"), \
                 mock.patch.object(script.shutil, "which", side_effect=fake_which), \
                 mock.patch.dict(script.os.environ, {"PATH": "/usr/bin:/bin"}, clear=True):
                code = script.install_mise_tools(home, runner=fake_run)

        self.assertEqual(code, 0)
        self.assertEqual(calls, [([ "/opt/zerobrew/prefix/bin/mise", "install", "--yes" ], home)])

    def test_returns_nonzero_when_mise_install_fails(self) -> None:
        script = load_script(SCRIPT)

        def fake_run(command, **kwargs):
            return subprocess.CompletedProcess(command, 2)

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with mock.patch.object(script.shutil, "which", return_value="/usr/local/bin/mise"):
                code = script.install_mise_tools(home, runner=fake_run)

        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
