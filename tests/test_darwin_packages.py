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


ZB = "/opt/zerobrew/prefix/bin/zb"


class DarwinPackagesTest(unittest.TestCase):
    @unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
    def test_gpg_agent_asks_for_passphrases_with_pinentry_mac_only_on_macos(self) -> None:
        def render(source: str, os_name: str) -> str:
            data = json.dumps({"chezmoi": {"os": os_name}})
            return subprocess.run(
                ["chezmoi", "--source", str(ROOT), "execute-template",
                 "--override-data", data, "--file", str(ROOT / "home" / source)],
                capture_output=True, encoding="utf-8", check=True,
            ).stdout

        conf = (ROOT / "home/private_dot_gnupg/private_gpg-agent.conf").read_text(encoding="utf-8")
        self.assertEqual(conf, "pinentry-program /opt/zerobrew/bin/pinentry-mac\n")
        for os_name, ignored in (("darwin", False), ("linux", True), ("windows", True)):
            lines = render(".chezmoiignore", os_name).splitlines()
            self.assertEqual(".gnupg" in lines, ignored, os_name)

    def install(self, tools, packages, *, listed="", failing=(), tty=False, commands=None):
        """Run the installer with only `tools` found; return the module's effects."""
        module = load_script(TEMPLATE)
        commands = [] if commands is None else commands

        def fake_run(command, **kwargs):
            command = list(command)
            commands.append(command)
            if "list" in command:
                return subprocess.CompletedProcess(command, 0, stdout=listed, stderr="")
            if command[0] == ZB:
                self.assertFalse(kwargs.get("check", False), "one zb failure must not stop the rest")
            if command[0] in ("curl", "sh") or command[1:2] == ["global"]:
                self.assertTrue(kwargs.get("check"), command)
            code = int(command[0] == ZB and command[-1] in failing)
            return subprocess.CompletedProcess(command, code, stdout="", stderr="unsupported" if code else "")

        stdout, stderr = io.StringIO(), io.StringIO()
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch.object(module.shutil, "which", side_effect=lambda name, path=None: tools.get(name)), \
             mock.patch.object(module.sys.stdin, "isatty", return_value=tty), \
             mock.patch.object(module.subprocess, "run", side_effect=fake_run), \
             mock.patch.dict(module.os.environ, {"PATH": "/usr/bin:/bin"}, clear=True), \
             contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            module.install_darwin_packages(Path(directory), "dev", packages)
            path = module.os.environ["PATH"]
        return commands, stdout.getvalue(), stderr.getvalue(), path

    def test_zerobrew_installs_only_what_is_missing(self) -> None:
        packages = [
            {"name": "starship", "brew": "starship"},
            {"name": "mise", "brew": "mise"},
            {"name": "rustup", "installer": "rustup"},
        ]
        tools = {"zb": ZB, "rustup": "/Users/someone/.cargo/bin/rustup"}

        commands, _, _, path = self.install(tools, packages, listed="starship 1.0.0\n")

        for directory in ("/opt/zerobrew/prefix/bin", "/opt/zerobrew/bin"):
            self.assertIn(directory, path)
        self.assertEqual(
            [command for command in commands if "install" in command],
            [[ZB, "install", "mise"]],
        )

    def test_a_formula_that_fails_is_retried_on_the_next_apply(self) -> None:
        packages = [
            {"name": "x", "brew": "weird-pkg"},
            {"name": "jq", "brew": "jq"},
            {"name": "rustup", "installer": "rustup"},
        ]
        commands = []

        # chezmoi records a run_onchange script as done only when it exits 0.
        with self.assertRaisesRegex(SystemExit, "weird-pkg") as stopped:
            self.install({"zb": ZB}, packages, failing={"weird-pkg"}, commands=commands)

        self.assertNotIn("jq", str(stopped.exception))
        self.assertIn([ZB, "install", "jq"], commands)
        self.assertTrue(any(command[0] == "sh" and "--no-modify-path" in command for command in commands))

    def test_without_zerobrew_the_formulas_wait_for_the_next_apply(self) -> None:
        packages = [{"name": "mise", "brew": "mise"}, {"name": "quarto", "installer": "quarto"}]
        commands = []

        with self.assertRaisesRegex(SystemExit, "mise"):
            self.install({}, packages, commands=commands)

        self.assertEqual(commands, [])
        at_a_terminal = []
        self.install({}, [], tty=True, commands=at_a_terminal)
        self.assertTrue(any("zerobrew.rs/install" in " ".join(command) for command in at_a_terminal))

    def test_quarto_comes_from_conda_forge_because_zerobrew_cannot_install_its_pkg(self) -> None:
        packages = [{"name": "quarto", "installer": "quarto"}]
        pixi = "/opt/zerobrew/bin/pixi"

        commands = self.install({"zb": ZB, "pixi": pixi}, packages)[0]

        self.assertIn([pixi, "global", "install", "quarto"], commands)
        installed = self.install({"zb": ZB, "pixi": pixi, "quarto": "/Users/someone/.pixi/bin/quarto"}, packages)[0]
        self.assertNotIn([pixi, "global", "install", "quarto"], installed)

    def test_cross_platform_scripts_defer_annotations_for_macos_python39(self) -> None:
        for rel in (
            "home/.chezmoiscripts/run_onchange_after_20-install-packages.py.tmpl",
            "home/.chezmoiscripts/run_after_windows-appearance.py.tmpl",
            "home/.chezmoiscripts/run_after_windows-cursors.py",
            "home/.chezmoiscripts/run_after_windows-terminal-settings.py.tmpl",
            "home/dot_agents/hooks/reply-language.py",
            "home/dot_claude/hooks/fxtwitter-webfetch.py",
        ):
            text = (ROOT / rel).read_text(encoding="utf-8")
            self.assertIn("from __future__ import annotations", text, rel)


if __name__ == "__main__":
    unittest.main()
