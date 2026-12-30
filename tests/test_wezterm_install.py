import json
from pathlib import Path
import subprocess
import unittest


ROOT = Path(__file__).absolute().parents[1]


def render(name, os_name, arch, role="desktop"):
    data = {"chezmoi": {"os": os_name, "arch": arch}, "role": role}
    path = ROOT / "home/.chezmoiscripts" / f"run_after_{name}-wezterm.{'ps1' if name == 'windows' else 'py'}.tmpl"
    return subprocess.check_output(
        ["chezmoi", "--source", str(ROOT), "execute-template",
         "--override-data", json.dumps(data), "--file", str(path)],
        text=True,
    )


class WindowsWezTermTest(unittest.TestCase):
    def test_only_x64_windows_desktops_install_the_release(self):
        script = render("windows", "windows", "amd64")
        self.assertIn("WezTerm-Windows-x64", script)
        self.assertIn("Get-FileHash", script)
        for os_name, arch, role in (
            ("windows", "arm64", "desktop"),
            ("windows", "amd64", "dev"),
            ("windows", "amd64", "server"),
            ("linux", "amd64", "desktop"),
            ("darwin", "arm64", "desktop"),
        ):
            with self.subTest(platform=(os_name, arch, role)):
                self.assertFalse(render("windows", os_name, arch, role).strip())
