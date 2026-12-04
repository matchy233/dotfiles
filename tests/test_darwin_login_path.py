from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).absolute().parents[1]


def render(source: str, live: str = "") -> str:
    return subprocess.run(
        [
            "chezmoi", "--source", str(ROOT), "execute-template",
            "--file", "--with-stdin", str(ROOT / "home" / source),
        ],
        input=live,
        capture_output=True,
        encoding="utf-8",
        check=True,
    ).stdout


@unittest.skipUnless(sys.platform == "darwin", "macOS path_helper reorders PATH in /etc/profile and /etc/zprofile")
@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class DarwinLoginPathTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name)
        self.python = self.home / ".local/bin/python3"
        self.python.parent.mkdir(parents=True)
        self.python.write_text("#!/bin/sh\n")
        self.python.chmod(0o755)

    def test_login_shells_prefer_user_python_over_the_system_one(self) -> None:
        (self.home / ".zprofile").write_text(render("dot_zprofile.tmpl"))
        (self.home / ".profile").write_text(render("modify_dot_profile"))

        for shell in ("/bin/zsh", "/bin/bash", "/bin/sh"):
            with self.subTest(shell=shell):
                found = subprocess.run(
                    [shell, "-lc", "command -v python3"],
                    env={"HOME": str(self.home), "PATH": "/usr/bin:/bin"},
                    capture_output=True,
                    encoding="utf-8",
                    check=True,
                ).stdout.strip()
                self.assertEqual(found, str(self.python))

    def test_profile_keeps_local_content_and_is_stable_on_reapply(self) -> None:
        modified = render("modify_dot_profile", 'export LOCAL_SETTING="profile"')

        self.assertTrue(modified.startswith('export LOCAL_SETTING="profile"\n'))
        self.assertEqual(render("modify_dot_profile", modified), modified)


if __name__ == "__main__":
    unittest.main()
