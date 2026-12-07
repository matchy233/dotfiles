"""A step must not assume something that only a later step, or a person, provides."""

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]


class ApplyOrderTest(unittest.TestCase):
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
