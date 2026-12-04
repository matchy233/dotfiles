import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import tomllib
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "home/.chezmoiscripts/run_onchange_after_22-mise-install.py.tmpl"
CONFIG = ROOT / "home/dot_config/mise/config.toml.tmpl"


def mise_tools(os_name: str, role: str, release: str = "generic") -> dict:
    data = json.dumps({"chezmoi": {"os": os_name, "kernel": {"osrelease": release}}, "role": role})
    rendered = subprocess.run(
        ["chezmoi", "--source", str(ROOT), "execute-template", "--override-data", data, "--file", str(CONFIG)],
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout
    return tomllib.loads(rendered)["tools"]


WSL = "microsoft-standard-WSL2"
LINUX_BASE = {"delta", "gitleaks", "lazygit", "pnpm", "starship"}
LINUX_DEV = {"pixi", "typst"}
EXPECTED_TOOLS = {
    ("windows", "desktop", "generic"): {"node"},
    ("darwin", "server", "generic"): {"node", "op"},
    ("darwin", "desktop", "generic"): {"node", "op", "codex"},
    ("linux", "server", "generic"): {"node", "op"} | LINUX_BASE,
    ("linux", "desktop", "generic"): {"node", "op", "codex"} | LINUX_BASE | LINUX_DEV,
    ("linux", "server", WSL): {"node"} | LINUX_BASE,
    ("linux", "dev", WSL): {"node", "codex"} | LINUX_BASE | LINUX_DEV,
}


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class MiseConfigTest(unittest.TestCase):
    def test_each_machine_gets_its_tools_from_mise(self) -> None:
        for (os_name, role, release), expected in EXPECTED_TOOLS.items():
            with self.subTest(os=os_name, role=role, release=release):
                tools = mise_tools(os_name, role, release)
                self.assertEqual(set(tools), expected)
                self.assertEqual(tools["node"], "lts")
                self.assertTrue(all(tools[name] == "latest" for name in expected - {"node"}))


class MiseInstallTest(unittest.TestCase):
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
