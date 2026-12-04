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
                self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
                self.assertFalse(kwargs.get("check", True))
                return subprocess.CompletedProcess(command, 0, stdout="starship 1.0.0\ngit 2.0.0\n", stderr="")
            if command[:3] == ["/opt/zerobrew/prefix/bin/zb", "install", "unusual-formula"]:
                self.assertFalse(kwargs.get("check", True))
                return subprocess.CompletedProcess(command, 1, stdout="", stderr="unsupported")
            if command[:3] == ["/opt/zerobrew/prefix/bin/zb", "install", "unusual-cask"]:
                self.assertFalse(kwargs.get("check", True))
                return subprocess.CompletedProcess(command, 1, stdout="", stderr="unsupported")
            if command[:3] == ["/opt/homebrew/bin/brew", "list", "--formula"]:
                self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
                return subprocess.CompletedProcess(command, 0, stdout="git\n", stderr="")
            if command[:3] == ["/opt/homebrew/bin/brew", "list", "--cask"]:
                self.assertTrue(kwargs.get("capture_output") and kwargs.get("text"))
                return subprocess.CompletedProcess(command, 0, stdout="already-cask\n", stderr="")
            if command[0] == "/opt/homebrew/bin/brew" and command[1] == "install":
                self.assertTrue(kwargs.get("check"))
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        packages = [
            {"name": "starship", "brew": "starship"},
            {"name": "mise", "brew": "mise"},
            {"name": "unusual", "brew": "unusual-formula"},
            {"name": "1password-cli", "cask": "1password-cli"},
            {"name": "unusual-cask", "cask": "unusual-cask"},
            {"name": "already-cask", "cask": "already-cask"},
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
        self.assertIn(["/opt/zerobrew/prefix/bin/zb", "install", "1password-cli"], commands)
        self.assertIn(["/opt/homebrew/bin/brew", "install", "--cask", "unusual-cask"], commands)
        self.assertNotIn(["/opt/homebrew/bin/brew", "install", "--cask", "already-cask"], commands)

    def test_zerobrew_only_installs_casks_without_printing_brew_prompt(self) -> None:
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
        self.assertIn(["/opt/zerobrew/prefix/bin/zb", "install", "1password-cli"], commands)
        self.assertNotIn("brew install --cask", stdout.getvalue())

    def test_missing_managers_prints_install_hint_and_runs_standalone_installer(self) -> None:
        module = load_script(TEMPLATE)
        commands = []

        def fake_run(command, **kwargs):
            commands.append(list(command))
            if command[0] in ("curl", "sh"):
                self.assertTrue(kwargs.get("check"))
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        packages = [
            {"name": "mise", "brew": "mise"},
            {"name": "rustup", "installer": "rustup"},
        ]
        stdout = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            with mock.patch.object(module.shutil, "which", return_value=None), \
                 mock.patch.object(module.sys.stdin, "isatty", return_value=False), \
                 mock.patch.object(module.subprocess, "run", side_effect=fake_run), \
                 contextlib.redirect_stdout(stdout):
                module.install_darwin_packages(home, "dev", packages)

        self.assertIn("https://zerobrew.rs/install", stdout.getvalue())
        self.assertTrue(any(cmd[0] == "curl" and "sh.rustup.rs" in cmd[-1] for cmd in commands))
        self.assertTrue(any(cmd[0] == "sh" and "--no-modify-path" in cmd for cmd in commands))

    def test_tty_installs_zerobrew_when_both_managers_are_missing(self) -> None:
        module = load_script(TEMPLATE)
        commands = []

        def fake_run(command, **kwargs):
            commands.append(list(command))
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(module.shutil, "which", return_value=None), \
                 mock.patch.object(module.sys.stdin, "isatty", return_value=True), \
                 mock.patch.object(module.subprocess, "run", side_effect=fake_run):
                module.install_darwin_packages(Path(directory), "base", [])

        self.assertTrue(any("zerobrew.rs/install" in " ".join(cmd) for cmd in commands))

    def test_brew_only_installs_missing_formulas_and_skips_installed(self) -> None:
        module = load_script(TEMPLATE)
        commands = []

        def fake_which(command: str, path: str | None = None) -> str | None:
            return "/opt/homebrew/bin/brew" if command == "brew" else None

        def fake_run(command, **kwargs):
            commands.append(list(command))
            if command[:3] == ["/opt/homebrew/bin/brew", "list", "--formula"]:
                return subprocess.CompletedProcess(command, 0, stdout="git\n", stderr="")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        packages = [
            {"name": "git", "brew": "git"},
            {"name": "mise", "brew": "mise"},
        ]
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(module.shutil, "which", side_effect=fake_which), \
                 mock.patch.object(module.subprocess, "run", side_effect=fake_run):
                module.install_darwin_packages(Path(directory), "base", packages)

        self.assertIn(["/opt/homebrew/bin/brew", "install", "mise"], commands)
        self.assertNotIn(["/opt/homebrew/bin/brew", "install", "git"], commands)

    def test_zerobrew_failure_without_brew_prints_manual_install_hint(self) -> None:
        module = load_script(TEMPLATE)

        def fake_which(command: str, path: str | None = None) -> str | None:
            return "/opt/zerobrew/prefix/bin/zb" if command == "zb" else None

        def fake_run(command, **kwargs):
            if command[:2] == ["/opt/zerobrew/prefix/bin/zb", "install"]:
                return subprocess.CompletedProcess(command, 1, stdout="", stderr="fail")
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        stderr = io.StringIO()
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(module.shutil, "which", side_effect=fake_which), \
                 mock.patch.object(module.subprocess, "run", side_effect=fake_run), \
                 contextlib.redirect_stderr(stderr):
                module.install_darwin_packages(
                    Path(directory),
                    "base",
                    [
                        {"name": "x", "brew": "weird-pkg"},
                        {"name": "y", "cask": "weird-cask"},
                    ],
                )

        self.assertIn("formulas manually: weird-pkg", stderr.getvalue())
        self.assertIn("casks manually: weird-cask", stderr.getvalue())

    def test_zshrc_aliases_app_store_tailscale_and_zerobrew_on_darwin(self) -> None:
        zshrc = (ROOT / "home/dot_zshrc").read_text(encoding="utf-8")
        self.assertIn("alias brew='zb'", zshrc)
        self.assertIn("alias tailscale='/Applications/Tailscale.app/Contents/MacOS/Tailscale'", zshrc)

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
