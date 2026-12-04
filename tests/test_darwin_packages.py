import contextlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
TEMPLATE = ROOT / "home/.chezmoitemplates/install-darwin-packages.py"
SCRIPT = ROOT / "home/.chezmoiscripts/run_onchange_after_20-install-packages.py.tmpl"


class DarwinPackagesTest(unittest.TestCase):
    def test_darwin_template_renders_via_chezmoi(self) -> None:
        if not shutil.which("chezmoi"):
            self.skipTest("chezmoi is unavailable")
        data = json.dumps({"chezmoi": {"os": "darwin", "homeDir": "/Users/someone"}, "role": "dev"})
        rendered = subprocess.run(
            [
                "chezmoi",
                "--source",
                str(ROOT),
                "execute-template",
                "--override-data",
                data,
                "--file",
                str(SCRIPT),
            ],
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout
        self.assertIn("install_darwin_packages", rendered)
        compile(rendered, str(SCRIPT), "exec")

    def test_zerobrew_installs_only_missing_formulas_and_falls_back_to_brew(self) -> None:
        module = load_script(TEMPLATE)
        commands = []

        def fake_which(command: str, path: str | None = None) -> str | None:
            if command == "zb":
                return "/opt/zerobrew/prefix/bin/zb"
            if command == "brew":
                return "/opt/homebrew/bin/brew"
            if command == "rustup":
                return "/Users/someone/.cargo/bin/rustup"
            return None

        def fake_run(command, **kwargs):
            commands.append(list(command))
            if command[:2] == ["/opt/zerobrew/prefix/bin/zb", "list"]:
                return subprocess.CompletedProcess(command, 0, stdout="starship 1.0.0\ngit 2.0.0\n", stderr="")
            if command[:3] == ["/opt/zerobrew/prefix/bin/zb", "install", "unusual-formula"]:
                return subprocess.CompletedProcess(command, 1, stdout="", stderr="unsupported")
            if command[:3] == ["/opt/homebrew/bin/brew", "list", "--formula"]:
                return subprocess.CompletedProcess(command, 0, stdout="git\n", stderr="")
            if command[:3] == ["/opt/homebrew/bin/brew", "list", "--cask"]:
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        packages = [
            {"name": "starship", "brew": "starship"},
            {"name": "mise", "brew": "mise"},
            {"name": "unusual", "brew": "unusual-formula"},
            {"name": "1password-cli", "cask": "1password-cli"},
            {"name": "rustup", "installer": "rustup"},
        ]

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with mock.patch.object(module.shutil, "which", side_effect=fake_which), \
                 mock.patch.object(module.subprocess, "run", side_effect=fake_run), \
                 mock.patch.dict(module.os.environ, {"PATH": "/usr/bin:/bin"}, clear=True):
                module.install_darwin_packages(home, "dev", packages)
                self.assertIn("/opt/zerobrew/prefix/bin", module.os.environ["PATH"])
                self.assertIn("/opt/zerobrew/bin", module.os.environ["PATH"])
                self.assertIn("/opt/homebrew/bin", module.os.environ["PATH"])

        self.assertIn(["/opt/zerobrew/prefix/bin/zb", "install", "mise"], commands)
        self.assertNotIn(["/opt/zerobrew/prefix/bin/zb", "install", "starship"], commands)
        self.assertIn(["/opt/homebrew/bin/brew", "install", "unusual-formula"], commands)
        self.assertIn(["/opt/homebrew/bin/brew", "install", "--cask", "1password-cli"], commands)

    def test_zerobrew_only_prints_pending_casks_without_failing(self) -> None:
        module = load_script(TEMPLATE)
        commands = []

        def fake_which(command: str, path: str | None = None) -> str | None:
            return "/opt/zerobrew/prefix/bin/zb" if command == "zb" else None

        def fake_run(command, **kwargs):
            commands.append(list(command))
            if command[:2] == ["/opt/zerobrew/prefix/bin/zb", "list"]:
                return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        packages = [
            {"name": "mise", "brew": "mise"},
            {"name": "1password-cli", "cask": "1password-cli"},
        ]
        stdout = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(module.shutil, "which", side_effect=fake_which), \
                 mock.patch.object(module.subprocess, "run", side_effect=fake_run), \
                 contextlib.redirect_stdout(stdout):
                module.install_darwin_packages(Path(directory), "base", packages)

        self.assertIn(["/opt/zerobrew/prefix/bin/zb", "install", "mise"], commands)
        self.assertIn("brew install --cask 1password-cli", stdout.getvalue())


if __name__ == "__main__":
    unittest.main()
