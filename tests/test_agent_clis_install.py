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

    def test_installs_only_missing_agent_clis_on_unix_desktop(self) -> None:
        script = load_script(SCRIPT)
        commands = []

        def fake_which(command: str, path: str | None = None) -> str | None:
            if command == "claude":
                return "/Users/someone/.local/bin/claude"
            if command == "npm":
                return "/Users/someone/.local/share/mise/shims/npm"
            return None

        def fake_run(command, **kwargs):
            commands.append(list(command))
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with mock.patch.object(script.sys, "platform", "darwin"), \
                 mock.patch.object(script.shutil, "which", side_effect=fake_which), \
                 mock.patch.object(script.subprocess, "run", side_effect=AssertionError("unexpected subprocess.run")):
                code = script.install_agent_clis(home, "desktop", runner=fake_run)

        self.assertEqual(code, 0)
        joined = [" ".join(cmd) for cmd in commands]
        self.assertFalse(any("claude.ai/install" in line for line in joined))
        self.assertTrue(any("pi.dev/install.sh" in line for line in joined))
        self.assertTrue(any("antigravity.google/cli/install.sh" in line for line in joined))
        self.assertIn(
            ["/Users/someone/.local/share/mise/shims/npm", "install", "-g", "@openai/codex"],
            commands,
        )

    def test_installs_missing_agent_clis_on_windows_using_powershell_and_npm(self) -> None:
        script = load_script(SCRIPT)
        commands = []

        def fake_which(command: str, path: str | None = None) -> str | None:
            if command in ("pwsh", "powershell"):
                return "C:/Program Files/PowerShell/7/pwsh.exe"
            if command == "npm":
                return "C:/Users/someone/AppData/Local/mise/shims/npm.cmd"
            return None

        def fake_run(command, **kwargs):
            commands.append(list(command))
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with mock.patch.object(script.sys, "platform", "win32"), \
                 mock.patch.object(script.shutil, "which", side_effect=fake_which), \
                 mock.patch.object(script.subprocess, "run", side_effect=AssertionError("unexpected subprocess.run")):
                code = script.install_agent_clis(home, "dev", runner=fake_run)

        self.assertEqual(code, 0)
        joined = [" ".join(cmd) for cmd in commands]
        self.assertTrue(any("claude.ai/install.ps1" in line for line in joined))
        self.assertTrue(any("pi.dev/install.ps1" in line for line in joined))
        self.assertTrue(any("antigravity.google/cli/install.ps1" in line for line in joined))
        self.assertIn(
            ["C:/Users/someone/AppData/Local/mise/shims/npm.cmd", "install", "-g", "@openai/codex"],
            commands,
        )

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
