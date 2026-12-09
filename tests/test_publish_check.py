import contextlib
import io
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

from tests.script_loading import load_script


ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / ".githooks/check_publish.py"
ZERO = "0" * 40

HOSTS = {
    "paseoHosts": [
        {
            "label": "study-pc",
            "formerLabels": ["old study box"],
            "connection": "ssh://sam@study-alias",
            "machine": "study-machine",
        },
        {"label": "lab-server", "connection": "ssh://sjones7@lab-alias:2200"},
    ],
    "privateNames": ["thinkbox"],
}
SSH_CONFIG = """Include ~/.ssh/config.local

Host build-farm *.internal
    HostName build.example.net
    User deploy42

Host github.com
    User git

Host *
    User sam
"""


class PublishCheckTest(unittest.TestCase):
    """Pushes real commits from a scratch repository through the check."""

    def setUp(self) -> None:
        self.script = load_script(SCRIPT)
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.repo = root / "repo"
        self.repo.mkdir()
        (root / ".ssh").mkdir()
        (root / ".ssh" / "config").write_text(SSH_CONFIG, encoding="utf-8")
        (root / "gitconfig").write_text(
            "[user]\n\tname = Sam\n\temail = sam@example.org\n", encoding="utf-8"
        )
        self.decrypt_fails = False
        self.broken_ciphertext = b"unreadable"
        self.leaks: list[str] = []
        real_run = self.script.run

        def run(*args: str) -> str:
            if args[0] != "chezmoi":
                return real_run(*args)
            if self.decrypt_fails:
                raise subprocess.CalledProcessError(1, args, stderr="no identity")
            return json.dumps(HOSTS)

        def decrypt(data: bytes) -> bytes:
            """Stands in for age: git cannot see the CR a `<CR>` becomes."""
            if data == self.broken_ciphertext:
                raise subprocess.CalledProcessError(1, "decrypt", stderr=b"bad header")
            return data.replace(b"<CR>", b"\r")

        for patcher in (
            mock.patch.object(self.script, "decrypt", decrypt),
            mock.patch.dict(
                os.environ,
                {
                    "GIT_CONFIG_GLOBAL": str(root / "gitconfig"),
                    "GIT_CONFIG_NOSYSTEM": "1",
                },
            ),
            mock.patch.object(self.script, "run", run),
            mock.patch.object(
                self.script, "secret_findings", lambda commits: self.leaks
            ),
            mock.patch.object(self.script.Path, "home", return_value=root),
            mock.patch.object(
                self.script.socket, "gethostname", return_value="DEV-LAPTOP"
            ),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(self.repo)
        self.git("init", "-q", "-b", "main")
        self.commit("start", {"README.md": "hello\n"})

    def git(self, *args: str) -> str:
        done = subprocess.run(
            ["git", *args], capture_output=True, text=True, check=True
        )
        return done.stdout.strip()

    def commit(self, message: str, files: dict[str, str]) -> str:
        for name, text in files.items():
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode())
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message)
        return self.git("rev-parse", "HEAD")

    def push(self, local: str | None = None) -> tuple[int, str]:
        local = local or self.git("rev-parse", "HEAD")
        line = f"refs/heads/main {local} refs/heads/main {ZERO}\n"
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = self.script.main(["origin", "url"], io.StringIO(line))
        return code, output.getvalue()

    def assert_refused(self, term: str) -> None:
        code, output = self.push()

        self.assertEqual(code, 1, output)
        self.assertIn(term, output)
        self.assertIn(self.git("rev-parse", "--short", "HEAD"), output)

    def assert_allowed(self) -> None:
        self.assertEqual(self.push(), (0, ""))

    def test_text_that_publishes_nothing_private_is_pushed(self) -> None:
        for text in (
            "match any host name or user name",
            "mythinkbox thinkboxes",
            "*.internal and *",
            "Written by Sam <hi@sam.example>",
            "100.64.0.9 100.9.9.9 127.0.0.1",
            "git@github.com:owner/repo.git home/dot_config/git/config.tmpl",
        ):
            with self.subTest(text):
                self.commit("add a line", {"a.txt": f"{text}\n"})

                self.assert_allowed()

                self.git("reset", "-q", "--hard", "HEAD~1")

    def test_private_names_in_added_lines_are_refused(self) -> None:
        for name in (
            "study-pc",
            "Study-Machine",
            "old study box",
            "study-alias",
            "lab-server",
            "thinkbox",
            "build-farm",
            "build.example.net",
            "dev-laptop",
        ):
            with self.subTest(name):
                self.commit("add a line", {"a.txt": f"reach {name} today\n"})

                self.assert_refused(name)

                self.git("reset", "-q", "--hard", "HEAD~1")

    def test_private_name_in_a_message_path_or_plus_line_is_refused(self) -> None:
        for message, files in (
            ("feat: reach thinkbox", {"a.txt": "ok\n"}),
            ("add a file", {"hosts/thinkbox.txt": "ok\n"}),
            ("add a marker", {"a.txt": "++ thinkbox\n"}),
        ):
            with self.subTest(message):
                self.commit(message, files)

                self.assert_refused("thinkbox")

                self.git("reset", "-q", "--hard", "HEAD~1")

    def test_ssh_users_are_refused_where_they_name_a_login(self) -> None:
        for text in ("ssh://sam@somewhere", "User sam", "deploy42", "sjones7"):
            with self.subTest(text):
                self.commit("add a login", {"a.txt": f"{text}\n"})

                self.assert_refused(text.split("@")[0].removeprefix("ssh://"))

                self.git("reset", "-q", "--hard", "HEAD~1")

    def test_real_tailnet_address_is_refused(self) -> None:
        # Assembled here so the check does not refuse this file.
        address = ".".join(["100", "101", "102", "103"])
        self.commit("add an address", {"a.txt": f"ip {address}\n"})

        self.assert_refused(address)

    def test_encrypted_text_is_not_searched_but_plain_text_beside_it_is(
        self,
    ) -> None:
        armor = (
            "-----BEGIN AGE ENCRYPTED FILE-----\nab+thinkbox+cd\n"
            "-----END AGE ENCRYPTED FILE-----\n"
        )
        self.commit("add a secret", {"s.age": armor})
        self.assert_allowed()

        self.commit("add a note", {"s.age": armor + "note: thinkbox\n"})

        self.assert_refused("thinkbox")

    def test_encrypted_text_with_crlf_is_refused(self) -> None:
        self.commit("add a secret", {"my hosts/s.age": "a<CR>\nb<CR>\n"})

        code, output = self.push()

        self.assertEqual(code, 1, output)
        self.assertIn("my hosts/s.age: decrypted text has CRLF", output)

    def test_only_the_line_endings_being_published_matter(self) -> None:
        self.commit("add secrets", {"a.age": "a<CR>\n", "b.age": "b<CR>\n"})
        (self.repo / "b.age").unlink()
        self.commit("fix one, drop one", {"a.age": "a\n"})

        self.assert_allowed()

    def test_encrypted_binary_may_hold_crlf_bytes(self) -> None:
        self.commit("add a cursor", {"c.age": "RIFF\0\0<CR>\n"})

        self.assert_allowed()

    def test_encrypted_file_that_cannot_be_decrypted_stops_the_push(self) -> None:
        self.commit("add a secret", {"s.age": "unreadable"})

        code, output = self.push()

        self.assertEqual(code, 1, output)
        self.assertIn("bad header", output)

    def test_removing_a_private_name_is_allowed(self) -> None:
        leaked = self.commit("leak", {"a.txt": "thinkbox\n"})
        self.git("update-ref", "refs/remotes/origin/main", leaked)
        self.commit("remove it", {"a.txt": "gone\n"})

        self.assert_allowed()

    def test_every_unpublished_commit_is_checked(self) -> None:
        leaked = self.commit("leak", {"a.txt": "thinkbox\n"})
        self.commit("remove it", {"a.txt": "gone\n"})

        code, output = self.push()

        self.assertEqual(code, 1)
        self.assertIn(leaked[:7], output)

    def test_deleting_a_remote_branch_is_allowed(self) -> None:
        self.commit("leak", {"a.txt": "thinkbox\n"})

        self.assertEqual(self.push(ZERO), (0, ""))

    def test_commit_that_git_cannot_list_stops_the_push(self) -> None:
        with self.assertRaises(subprocess.CalledProcessError):
            self.push("deadbeef" * 5)

    def test_push_is_refused_when_the_name_list_cannot_be_read(self) -> None:
        self.decrypt_fails = True

        code, output = self.push()

        self.assertEqual(code, 1)
        self.assertIn("cannot read the private names", output)
        self.assertIn("no identity", output)

    def test_secrets_found_by_gitleaks_are_refused(self) -> None:
        self.commit("add token", {"a.txt": "hello\n"})
        self.leaks = ["Finding: token=REDACTED"]

        code, output = self.push()

        self.assertEqual(code, 1)
        self.assertIn("pre-push: Finding: token=REDACTED", output)

    def test_push_is_refused_when_gitleaks_cannot_run(self) -> None:
        missing = FileNotFoundError("gitleaks not found")

        with mock.patch.object(self.script, "secret_findings", side_effect=missing):
            code, output = self.push()

        self.assertEqual(code, 1)
        self.assertIn("cannot scan for secrets", output)
        self.assertIn("gitleaks not found", output)

    def test_interactive_stdin_or_missing_remote_fails_fast_without_blocking(self) -> None:
        tty = mock.Mock()
        tty.isatty.return_value = True
        tty.__iter__ = mock.Mock(side_effect=AssertionError("must not read interactive stdin"))
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            self.assertEqual(self.script.main(["origin"], tty), 2)
            self.assertEqual(self.script.main([], io.StringIO("")), 2)
            self.assertEqual(self.script.main(["origin", "url", "extra"], io.StringIO("")), 2)
            self.assertEqual(self.script.main(["origin/main..HEAD"], io.StringIO("")), 2)
        self.assertIn("stdin", stderr.getvalue())


@unittest.skipUnless(shutil.which("gitleaks"), "gitleaks is not installed")
class GitleaksTest(unittest.TestCase):
    """Runs the real gitleaks over commits in a scratch repository."""

    def setUp(self) -> None:
        self.script = load_script(SCRIPT)
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(temporary.name)
        isolated = {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}
        patcher = mock.patch.dict(os.environ, isolated)
        patcher.start()
        self.addCleanup(patcher.stop)
        for args in (
            ("init", "-q", "-b", "main"),
            ("config", "user.name", "Sam"),
            ("config", "user.email", "sam@example.org"),
        ):
            subprocess.run(["git", *args], check=True)

    def commit(self, text: str) -> str:
        Path("a.txt").write_text(text, encoding="utf-8")
        subprocess.run(["git", "add", "-A"], check=True)
        subprocess.run(["git", "commit", "-q", "-m", "change"], check=True)
        return subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()

    def test_only_the_given_commits_are_scanned(self) -> None:
        # Built at run time so this file holds nothing gitleaks would flag.
        token = "ghp_" + secrets.token_hex(18)
        leaked = self.commit(f"token = {token}\n")
        removed = self.commit("token removed\n")

        found = self.script.secret_findings([leaked])

        self.assertTrue(any(leaked in line for line in found), found)
        self.assertFalse(any(token in line for line in found), found)
        self.assertEqual(self.script.secret_findings([removed]), [])

    def test_gitleaks_failing_on_its_own_is_not_a_clean_scan(self) -> None:
        self.commit("hello\n")

        with self.assertRaises(subprocess.CalledProcessError):
            self.script.secret_findings(["deadbeef" * 5])

    def test_missing_gitleaks_stops_the_push(self) -> None:
        with mock.patch.object(self.script, "GITLEAKS", "no-such-gitleaks"):
            with self.assertRaises(FileNotFoundError):
                self.script.secret_findings([self.commit("hello\n")])


if __name__ == "__main__":
    unittest.main()
