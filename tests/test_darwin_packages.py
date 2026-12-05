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
BREW = "/opt/homebrew/bin/brew"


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

        conf = render("private_dot_gnupg/private_gpg-agent.conf.tmpl", "darwin")
        self.assertRegex(conf, r"\Apinentry-program /opt/[a-z]+/bin/pinentry-mac\s*\Z")
        for os_name, ignored in (("darwin", False), ("linux", True), ("windows", True)):
            lines = render(".chezmoiignore", os_name).splitlines()
            self.assertEqual(".gnupg" in lines, ignored, os_name)

    def install(self, tools, packages, *, listed=None, failing=(), tty=False):
        """Run the installer with only `tools` found; return the module's effects."""
        module = load_script(TEMPLATE)
        commands = []

        def fake_run(command, **kwargs):
            command = list(command)
            commands.append(command)
            if "list" in command:
                stdout = (listed or {}).get(tuple(command[:3])) or (listed or {}).get(tuple(command[:2]), "")
                return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")
            if command[0] == ZB:
                self.assertFalse(kwargs.get("check", False), "a zb failure must fall through to brew")
            if command[:2] == [BREW, "install"] or command[0] in ("curl", "sh"):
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

    def test_zerobrew_is_preferred_with_brew_as_fallback_and_installed_ones_skipped(self) -> None:
        packages = [
            {"name": "starship", "brew": "starship"},
            {"name": "mise", "brew": "mise"},
            {"name": "unusual", "brew": "unusual-formula"},
            {"name": "1password-cli", "cask": "1password-cli"},
            {"name": "unusual-cask", "cask": "unusual-cask"},
            {"name": "already-cask", "cask": "already-cask"},
            {"name": "rustup", "installer": "rustup"},
        ]
        listed = {
            (ZB, "list"): "starship 1.0.0\n",
            (BREW, "list", "--formula"): "git\n",
            (BREW, "list", "--cask"): "already-cask\n",
        }
        tools = {"zb": ZB, "brew": BREW, "rustup": "/Users/someone/.cargo/bin/rustup"}

        commands, _, _, path = self.install(tools, packages, listed=listed, failing={"unusual-formula", "unusual-cask"})

        for directory in ("/opt/zerobrew/prefix/bin", "/opt/zerobrew/bin", "/opt/homebrew/bin"):
            self.assertIn(directory, path)
        self.assertIn([ZB, "install", "mise"], commands)
        self.assertIn([ZB, "install", "1password-cli"], commands)
        self.assertIn([BREW, "install", "unusual-formula"], commands)
        self.assertIn([BREW, "install", "--cask", "unusual-cask"], commands)
        self.assertNotIn([ZB, "install", "starship"], commands)
        self.assertNotIn([BREW, "install", "--cask", "already-cask"], commands)
        self.assertEqual([command for command in commands if command[0] == "curl"], [])

        brew_only = self.install({"brew": BREW}, packages[:2], listed={(BREW, "list", "--formula"): "starship\n"})[0]
        self.assertIn([BREW, "install", "mise"], brew_only)
        self.assertNotIn([BREW, "install", "starship"], brew_only)

        rerun = self.install({"brew": BREW}, packages[:2], listed={(BREW, "list", "--formula"): "starship\nmise\n"})[0]
        self.assertEqual([command for command in rerun if "install" in command], [])

    def test_what_cannot_be_installed_is_explained(self) -> None:
        packages = [{"name": "mise", "brew": "mise"}, {"name": "rustup", "installer": "rustup"}]

        commands, stdout, _, _ = self.install({}, packages)

        self.assertIn("https://zerobrew.rs/install", stdout)
        self.assertTrue(any(command[0] == "curl" and "sh.rustup.rs" in command[-1] for command in commands))
        self.assertTrue(any(command[0] == "sh" and "--no-modify-path" in command for command in commands))

        at_a_terminal = self.install({}, [], tty=True)[0]
        self.assertTrue(any("zerobrew.rs/install" in " ".join(command) for command in at_a_terminal))

        stderr = self.install(
            {"zb": ZB},
            [{"name": "x", "brew": "weird-pkg"}, {"name": "y", "cask": "weird-cask"}],
            failing={"weird-pkg", "weird-cask"},
        )[2]
        self.assertIn("formulas manually: weird-pkg", stderr)
        self.assertIn("casks manually: weird-cask", stderr)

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
