import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).absolute().parents[1]
PARTIAL = ROOT / "home/.chezmoitemplates/git-identity"
FINGERPRINT = "0123456789ABCDEF0123456789ABCDEF01234567"
IDENTITY = {"name": "Test Person", "email": "test@example.com", "signingkey": FINGERPRINT}


@unittest.skipUnless(shutil.which("chezmoi"), "renders with the real chezmoi")
class GitIdentityTest(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.home = self.root / "home"
        self.bin = self.root / "bin"
        self.source = self.root / "source"
        for path in (self.home, self.bin, self.source / ".encrypted"):
            path.mkdir(parents=True)
        key = self.home / "age-key.txt"
        subprocess.run(["chezmoi", "age-keygen", "--output", str(key)], check=True, capture_output=True)
        match = re.search(r"^# public key:\s*(\S+)", key.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertIsNotNone(match, "chezmoi age-keygen did not write a public key comment")
        recipient = match.group(1)
        self.config = self.root / "chezmoi.toml"
        self.config.write_text(
            f'encryption = "age"\n[age]\nidentity = "{key.as_posix()}"\nrecipient = "{recipient}"\n',
            encoding="utf-8",
        )
        encrypted = self.chezmoi("encrypt", input=json.dumps(IDENTITY))
        (self.source / ".encrypted/git-identity.json.age").write_text(encrypted, encoding="utf-8")

    def chezmoi(self, *args: str, **kwargs) -> str:
        return subprocess.run(
            [shutil.which("chezmoi"), "--config", str(self.config), "--source", str(self.source), *args],
            check=True,
            capture_output=True,
            encoding="utf-8",
            **kwargs,
        ).stdout

    def fake_gpg(self, path: Path, fingerprint: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        listing = f"fpr:::::::::{fingerprint}:"
        if sys.platform == "win32":
            path.with_suffix(".cmd").write_text(f"@echo {listing}\n", encoding="utf-8")
        else:
            path.write_text(f"#!/bin/sh\necho '{listing}'\n", encoding="utf-8")
            path.chmod(0o755)

    def git_config(self, os_name: str = "linux") -> dict[str, str]:
        data = json.dumps({"chezmoi": {"os": os_name, "homeDir": str(self.home)}})
        rendered = self.chezmoi(
            "execute-template", "--override-data", data, "--file", str(PARTIAL),
            env=os.environ | {"PATH": str(self.bin)},
        )
        config = self.root / "gitconfig"
        config.write_text(rendered, encoding="utf-8")
        listed = subprocess.run(
            ["git", "config", "--file", str(config), "--list"],
            check=True, capture_output=True, encoding="utf-8",
        ).stdout
        return dict(line.split("=", 1) for line in listed.splitlines())

    def test_identity_without_signing_when_gpg_is_missing(self) -> None:
        self.assertEqual(
            self.git_config(),
            {"user.name": "Test Person", "user.email": "test@example.com", "user.signingkey": FINGERPRINT},
        )

    def test_signs_commits_and_tags_only_with_the_matching_secret_key(self) -> None:
        self.fake_gpg(self.bin / "gpg", "F" * 40)
        missing = self.git_config()
        self.assertNotIn("commit.gpgsign", missing)
        self.assertNotIn("tag.gpgsign", missing)
        self.fake_gpg(self.bin / "gpg", FINGERPRINT)
        present = self.git_config()
        self.assertEqual(present["commit.gpgsign"], "true")
        self.assertEqual(present["tag.gpgsign"], "true")

    @unittest.skipUnless(sys.platform == "win32", "needs a Windows executable")
    def test_windows_signs_with_scoop_gpg_rather_than_the_one_on_path(self) -> None:
        scoop = self.home / "scoop/apps/gpg/current/bin/gpg.exe"
        scoop.parent.mkdir(parents=True)
        # Stands in for a scoop gpg with no keys: cmd.exe ignores these arguments
        # and exits 0 at end of input.
        shutil.copy(os.environ["ComSpec"], scoop)
        self.fake_gpg(self.bin / "gpg", FINGERPRINT)
        config = self.git_config("windows")
        self.assertEqual(config["gpg.openpgp.program"], scoop.as_posix())
        self.assertNotIn("commit.gpgsign", config)

    def test_a_machine_without_the_age_key_gets_no_identity(self) -> None:
        (self.home / "age-key.txt").rename(self.root / "elsewhere.txt")
        self.config.write_text('encryption = "age"\n', encoding="utf-8")
        self.assertEqual(self.git_config(), {})


if __name__ == "__main__":
    unittest.main()
