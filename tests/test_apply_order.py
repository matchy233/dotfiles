"""A step must not assume something that only a later step, or a person, provides."""

from pathlib import Path
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]


class ApplyOrderTest(unittest.TestCase):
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
