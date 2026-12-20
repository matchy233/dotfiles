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
TEMPLATE = ROOT / "home/.chezmoiscripts/run_onchange_after_96-install-default-python.py.tmpl"


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class DefaultPythonTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        rendered = subprocess.run(
            ["chezmoi", "--source", str(ROOT), "execute-template", "--file", str(TEMPLATE)],
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout
        script = self.home / "default-python.py"
        script.write_text(rendered, encoding="utf-8")
        self.script = load_script(script)
        self.calls: list[list[str]] = []

    def runner(self, command: list[str], **_: object) -> subprocess.CompletedProcess[str]:
        self.calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    def test_installs_the_declared_version_as_default_with_uv_off_path(self) -> None:
        uv = self.home / ".local/bin" / ("uv.exe" if sys.platform == "win32" else "uv")
        uv.parent.mkdir(parents=True)
        uv.write_text("")
        uv.chmod(0o755)

        with mock.patch.dict("os.environ", {"PATH": ""}):
            status = self.script.install_default_python(self.home, self.runner)

        self.assertEqual(status, 0)
        [[program, *arguments]] = self.calls
        # shutil.which on Windows takes the extension's case from PATHEXT.
        self.assertEqual(Path(program), uv)
        data = json.loads(
            subprocess.run(
                ["chezmoi", "--source", str(ROOT), "data", "--format", "json"],
                capture_output=True,
                encoding="utf-8",
                check=True,
            ).stdout
        )
        self.assertEqual(arguments, ["python", "install", data["python"]["version"], "--default"])

    def test_missing_uv_fails_so_chezmoi_retries_on_the_next_apply(self) -> None:
        with mock.patch.dict("os.environ", {"PATH": ""}), mock.patch.object(self.script, "DARWIN_UV_DIRS", ()):
            status = self.script.install_default_python(self.home, self.runner)

        self.assertNotEqual(status, 0)
        self.assertEqual(self.calls, [])


if __name__ == "__main__":
    unittest.main()
