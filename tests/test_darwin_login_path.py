from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).absolute().parents[1]


@unittest.skipUnless(sys.platform == "darwin", "macOS path_helper reorders PATH in /etc/zprofile")
class DarwinLoginPathTest(unittest.TestCase):
    def test_login_shell_prefers_user_python_over_the_system_one(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            python = home / ".local/bin/python3"
            python.parent.mkdir(parents=True)
            python.write_text("#!/bin/sh\n")
            python.chmod(0o755)
            shutil.copy(ROOT / "home/dot_zprofile", home / ".zprofile")

            found = subprocess.run(
                ["/bin/zsh", "-lc", "command -v python3"],
                env={"HOME": str(home), "PATH": "/usr/bin:/bin"},
                capture_output=True,
                encoding="utf-8",
                check=True,
            ).stdout.strip()

        self.assertEqual(found, str(python))


if __name__ == "__main__":
    unittest.main()
