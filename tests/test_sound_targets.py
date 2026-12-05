from pathlib import Path
import json
import shutil
import subprocess
import unittest


ROOT = Path(__file__).absolute().parents[1]


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class SoundTargetTest(unittest.TestCase):
    def ignores_sounds(self, os_name: str, role: str) -> bool:
        data = {"role": role, "chezmoi": {"os": os_name, "osRelease": {}, "kernel": {}}}
        rendered = subprocess.run(
            ["chezmoi", "--source", str(ROOT), "execute-template",
             "--override-data", json.dumps(data),
             "--file", str(ROOT / "home/.chezmoiignore")],
            capture_output=True,
            encoding="utf-8",
            check=True,
        ).stdout
        return ".local/share/sounds" in rendered.split()

    def test_machines_with_a_desktop_app_get_the_alert_sound(self) -> None:
        self.assertFalse(self.ignores_sounds("windows", "desktop"))
        self.assertFalse(self.ignores_sounds("darwin", "desktop"))

    def test_other_unix_machines_do_not(self) -> None:
        self.assertTrue(self.ignores_sounds("linux", "desktop"))
        self.assertTrue(self.ignores_sounds("darwin", "dev"))


if __name__ == "__main__":
    unittest.main()
