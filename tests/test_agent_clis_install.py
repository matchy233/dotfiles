from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoitemplates/install-agent-clis.py"


class AgentClisInstallTest(unittest.TestCase):
    def test_server_role_skips_agent_cli_installs(self) -> None:
        script = load_script(SCRIPT)
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(script.shutil, "which", return_value=None):
                code = script.install_agent_clis(Path(directory), "server")
        self.assertEqual(code, 0)

    def installer_commands(self, platform: str, role: str, installed: dict[str, str]) -> list[str]:
        script = load_script(SCRIPT)
        commands = []

        def fake_run(command, **kwargs):
            self.assertIs(kwargs.get("check"), False)
            commands.append(" ".join(command))
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(script.sys, "platform", platform),                  mock.patch.object(script.shutil, "which", side_effect=lambda command, path=None: installed.get(command)),                  mock.patch.object(script.subprocess, "run", side_effect=AssertionError("unexpected subprocess.run")):
                code = script.install_agent_clis(Path(directory), role, runner=fake_run)
        self.assertEqual(code, 0)
        return commands

    def test_installs_only_missing_agent_clis_and_never_codex(self) -> None:
        cases = (
            ("darwin", "desktop", {"claude": "/Users/someone/.local/bin/claude"},
             ["pi.dev/install.sh", "antigravity.google/cli/install.sh"]),
            ("win32", "dev", {"pwsh": "C:/Program Files/PowerShell/7/pwsh.exe"},
             ["claude.ai/install.ps1", "pi.dev/install.ps1", "antigravity.google/cli/install.ps1"]),
        )
        for platform, role, installed, urls in cases:
            with self.subTest(platform=platform):
                commands = self.installer_commands(platform, role, installed)
                self.assertEqual(len(commands), len(urls))
                for url in urls:
                    self.assertTrue(any(url in command for command in commands), url)
                self.assertFalse(any("codex" in command for command in commands))

    def test_returns_nonzero_when_installers_fail_or_prerequisites_missing(self) -> None:
        script = load_script(SCRIPT)

        def fail_run(command, **kwargs):
            self.assertFalse(kwargs.get("check", True))
            return subprocess.CompletedProcess(command, 2, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with mock.patch.object(script.sys, "platform", "linux"), \
                 mock.patch.object(script.shutil, "which", return_value=None), \
                 mock.patch.dict(script.os.environ, {"PATH": "/mnt/c/Windows:/usr/bin"}, clear=True):
                search_path = script._agent_search_path(home)
                self.assertNotIn("/mnt/c/Windows", search_path.split(":"))
                self.assertIn("/usr/bin", search_path.split(":"))
                code = script.install_agent_clis(home, "dev", runner=fail_run)
        self.assertEqual(code, 1)

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with mock.patch.object(script.sys, "platform", "win32"), \
                 mock.patch.object(script.shutil, "which", return_value=None), \
                 mock.patch.dict(script.os.environ, {"PATH": ""}, clear=True):
                search_path = script._agent_search_path(home)
                self.assertIn(str(home / "AppData/Local/agy/bin"), search_path.split(";"))
                code = script.install_agent_clis(home, "desktop", runner=fail_run)
        self.assertEqual(code, 1)

    def test_darwin_search_path_includes_zerobrew_and_homebrew(self) -> None:
        script = load_script(SCRIPT)
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(script.sys, "platform", "darwin"), \
                 mock.patch.dict(script.os.environ, {"PATH": "/usr/bin"}, clear=True):
                entries = script._agent_search_path(Path(directory)).split(":")
        self.assertIn("/opt/zerobrew/prefix/bin", entries)
        self.assertIn("/opt/homebrew/bin", entries)


if __name__ == "__main__":
    unittest.main()
