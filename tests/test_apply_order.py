"""A step must not assume something that only a later step, or a person, provides."""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPTS = ROOT / "home/.chezmoiscripts"

# chezmoi records a run_onchange script as done when it exits 0 and never runs it again.
# Add a script here only once every path that did not do the work exits non-zero,
# or the script's content changes when it can do it.
CHECKED = {
    "20-install-packages",
    "22-mise-install",
    "25-paseo-daemon",
    "30-install-fonts",
    "32-agy-auto-compact",
    "33-windows-python-utf8",
    "34-windows-python-lf",
    "90-install-agent-skills",
    "91-bootstrap-ub-tools",
    "94-enable-git-hooks",
    "96-install-default-python",
    "99-reload-paseo-config",
    "wsl-font-cache",
}


def render(name: str, **chezmoi_data: str) -> str:
    return subprocess.run(
        ["chezmoi", "--source", str(ROOT), "execute-template",
         "--override-data", json.dumps({"chezmoi": chezmoi_data}), "--file", str(SCRIPTS / name)],
        capture_output=True, encoding="utf-8", check=True,
    ).stdout


class ApplyOrderTest(unittest.TestCase):
    def test_every_run_onchange_script_was_checked_for_silent_success(self) -> None:
        found = {path.name.split("_after_")[1].split(".")[0] for path in SCRIPTS.glob("run_onchange_*")}
        self.assertEqual(found, CHECKED)

    @unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
    def test_ub_tools_that_were_not_cloned_are_built_on_a_later_apply(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            script = Path(home) / "bootstrap.py"
            script.write_text(render("run_onchange_after_91-bootstrap-ub-tools.py.tmpl", homeDir=home), encoding="utf-8")
            done = subprocess.run([sys.executable, str(script)], capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("mutator", done.stderr)

    @unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
    def test_the_paseo_daemon_script_runs_again_once_linux_has_systemd(self) -> None:
        name = "run_onchange_after_25-paseo-daemon.py.tmpl"
        state = "yes" if Path("/run/systemd/system").is_dir() else "no"
        self.assertIn(f"\n# systemd: {state}\n", render(name, os="linux"))
        self.assertNotIn("# systemd:", render(name, os="darwin"))

    @unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
    def test_linux_package_bootstrap_runs_with_the_package_list(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            fake_bin = home / "fake-bin"
            fake_bin.mkdir()
            for name, output in (
                ("dpkg-query", "installed"),
                ("chezmoi", ""),
                ("mise", ""),
                ("rustup", ""),
            ):
                fake = fake_bin / name
                fake.write_text(
                    f"#!/bin/sh\nprintf {output}\n" if output else "#!/bin/sh\nexit 0\n",
                    encoding="utf-8",
                )
                fake.chmod(0o755)
            data = json.dumps(
                {"chezmoi": {"os": "linux", "homeDir": str(home)}, "role": "server"}
            )
            script = home / "20-install-packages.py"
            script.write_text(
                subprocess.run(
                    ["chezmoi", "--source", str(ROOT), "execute-template",
                     "--override-data", data,
                     "--file", str(SCRIPTS / "run_onchange_after_20-install-packages.py.tmpl")],
                    capture_output=True, encoding="utf-8", check=True,
                ).stdout,
                encoding="utf-8",
            )
            done = subprocess.run(
                [sys.executable, str(script)],
                capture_output=True,
                text=True,
                env={"PATH": str(fake_bin), "HOME": str(home)},
            )
        self.assertEqual(done.returncode, 0, done.stderr)

    def test_apt_packages_that_could_not_be_installed_are_retried_on_the_next_apply(self) -> None:
        script = load_script(ROOT / "home/.chezmoitemplates/install-linux-packages.py")
        packages = [{"name": "jq", "apt": "jq"}, {"name": "uv", "installer": "uv"}]
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.dict("os.environ"),
            mock.patch.object(script, "apt_installed", return_value=False),
            mock.patch.object(script.sys.stdin, "isatty", return_value=False),
            mock.patch.object(script, "user_tool_exists", return_value=False),
            mock.patch.object(script, "install_user_tool") as install_user_tool,
            mock.patch("builtins.print"),
        ):
            # chezmoi records a run_onchange script as done only when it exits 0.
            with self.assertRaisesRegex(SystemExit, "apt"):
                script.install_linux_packages(Path(home), "server", packages)
        install_user_tool.assert_called_once()

    def test_nixos_verifies_declared_packages_without_apt_or_curl_installers(self) -> None:
        script = load_script(ROOT / "home/.chezmoitemplates/install-linux-packages.py")
        packages = [
            {"name": "git", "apt": "git", "nix": "git"},
            {"name": "mise", "installer": "mise"},
            {"name": "ripgrep", "nix": "ripgrep"},
            {"name": "aria2", "nix": "aria2"},
            {"name": "op", "nix": "_1password-cli"},
        ]
        present = {"git", "rg", "aria2c", "op", "gcc", "make"}
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.dict("os.environ", {"PATH": "/usr/bin:/bin"}, clear=True),
            mock.patch.object(script.shutil, "which", side_effect=lambda name, **_: f"/bin/{name}" if name in present else None),
            mock.patch.object(script, "install_user_tool") as install_user_tool,
        ):
            script.install_linux_packages(Path(home), "desktop", packages, os_id="nixos")
        install_user_tool.assert_not_called()

    def test_nixos_missing_packages_exits_nonzero_with_nixpkgs_attrs(self) -> None:
        script = load_script(ROOT / "home/.chezmoitemplates/install-linux-packages.py")
        packages = [
            {"name": "git", "nix": "git"},
            {"name": "ripgrep", "nix": "ripgrep"},
            {"name": "op", "nix": "_1password-cli"},
        ]
        with (
            tempfile.TemporaryDirectory() as home,
            mock.patch.dict("os.environ", {"PATH": "/usr/bin:/bin"}, clear=True),
            mock.patch.object(script.shutil, "which", side_effect=lambda name, **_: "/bin/git" if name == "git" else None),
        ):
            with self.assertRaisesRegex(SystemExit, r"ripgrep _1password-cli gcc gnumake"):
                script.install_linux_packages(Path(home), "desktop", packages, os_id="nixos")

    def test_nixos_is_detected_from_os_release_file(self) -> None:
        script = load_script(ROOT / "home/.chezmoitemplates/install-linux-packages.py")
        with tempfile.TemporaryDirectory() as directory:
            os_release = Path(directory) / "os-release"
            os_release.write_text('NAME=NixOS\nID="nixos"\n', encoding="utf-8")
            self.assertEqual(script.linux_os_id(os_release), "nixos")
            os_release.write_text("ID=ubuntu\n", encoding="utf-8")
            self.assertEqual(script.linux_os_id(os_release), "ubuntu")
            os_release.write_text("NAME=Unknown\n", encoding="utf-8")
            self.assertEqual(script.linux_os_id(os_release), "")
            self.assertEqual(script.linux_os_id(Path(directory) / "missing"), "")

    def test_paseo_setup_without_powershell_7_does_not_stop_apply(self) -> None:
        script = load_script(ROOT / "home/.chezmoiscripts/run_after_90-keep-paseo-daemon.py")
        with (
            tempfile.TemporaryDirectory() as program_files,
            mock.patch.dict("os.environ", {"ProgramFiles": program_files}),
            mock.patch.object(script.subprocess, "run") as run,
            mock.patch("builtins.print") as printed,
        ):
            script.register_restart_task(Path("restart-paseo.ps1"))
        run.assert_not_called()
        self.assertIn("PowerShell 7", printed.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
