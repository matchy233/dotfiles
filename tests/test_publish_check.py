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
        self.home = root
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

    def test_generic_ssh_users_are_not_refused(self) -> None:
        (self.home / ".ssh" / "config.local").write_text(
            "\n".join(
                f"Host box-{user}\n    User {user}"
                for user in ("agent", "root", "user", "runner", "ubuntu")
            )
            + "\n",
            encoding="utf-8",
        )
        self.commit(
            "feat: configure agent runner",
            {
                "a.txt": "%h/.pi/agent/bin\npi-coding-agent\nroot user runner ubuntu\n",
            },
        )

        self.assert_allowed()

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


class SecretFindingsContractTest(unittest.TestCase):
    """Tests gitleaks exit-code and output handling without requiring gitleaks."""

    def setUp(self) -> None:
        self.script = load_script(SCRIPT)

    def _completed(self, returncode: int, stdout: str = "", stderr: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(
            args=["gitleaks", "detect"],
            returncode=returncode,
            stdout=stdout,
            stderr=stderr,
        )

    def test_exit_42_always_refuses_even_with_empty_or_stderr_only_report(self) -> None:
        cases = (
            ("empty stdout and stderr", "", "", "exit 42"),
            ("whitespace-only stdout", "  \n\t\n", "", "exit 42"),
            ("stderr-only report", "", "WRN leaks found: 1\n", "leaks found: 1"),
            ("whitespace stdout with stderr report", " \n", "Finding: REDACTED\n", "Finding: REDACTED"),
            ("stdout report", "Finding: stdout-REDACTED\n", "WRN noise\n", "stdout-REDACTED"),
        )
        for label, stdout, stderr, expected in cases:
            with self.subTest(label):
                completed = self._completed(self.script.LEAKS_FOUND, stdout=stdout, stderr=stderr)
                with mock.patch.object(self.script.subprocess, "run", return_value=completed):
                    found = self.script.secret_findings(["abc1234"])
                self.assertTrue(found, label)
                self.assertTrue(any(expected in line for line in found), (label, found))

    def test_clean_exit_0_returns_empty_and_errors_raise(self) -> None:
        clean = self._completed(0, stdout="", stderr="INF no leaks found\n")
        with mock.patch.object(self.script.subprocess, "run", return_value=clean):
            self.assertEqual(self.script.secret_findings(["abc1234"]), [])

        for label, completed in (
            ("nonzero non-42 exit", self._completed(1, stderr="bad flag")),
            ("exit 0 with gitleaks ERR", self._completed(0, stderr="12:00PM ERR git error")),
        ):
            with self.subTest(label):
                with mock.patch.object(self.script.subprocess, "run", return_value=completed):
                    with self.assertRaises(subprocess.CalledProcessError):
                        self.script.secret_findings(["abc1234"])

    def test_secret_findings_chunks_large_commit_lists(self) -> None:
        commits = [f"{i:040x}" for i in range(250)]
        calls: list[list[str]] = []

        def fake_run(args, *pargs, **kwargs):
            calls.append(list(args))
            if len(calls) == 2:
                return self._completed(self.script.LEAKS_FOUND, stdout="Finding: batch-2\n")
            return self._completed(0)

        with mock.patch.object(self.script.subprocess, "run", side_effect=fake_run):
            found = self.script.secret_findings(commits)

        self.assertEqual(found, ["Finding: batch-2"])
        self.assertEqual(len(calls), 3)
        for call in calls:
            log_opts = call[call.index("--log-opts") + 1]
            self.assertLess(len(log_opts), 8_192)
        self.assertEqual(self.script.secret_findings([]), [])

    def test_push_refuses_when_gitleaks_exits_42_with_empty_stdout(self) -> None:
        temporary = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        repo = root / "repo"
        repo.mkdir()
        (root / ".ssh").mkdir()
        (root / "gitconfig").write_text("[user]\n\tname = Sam\n\temail = sam@example.org\n", encoding="utf-8")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(repo)
        env = {"GIT_CONFIG_GLOBAL": str(root / "gitconfig"), "GIT_CONFIG_NOSYSTEM": "1"}
        with mock.patch.dict(os.environ, env):
            subprocess.run(["git", "init", "-q", "-b", "main"], check=True)
            (repo / "a.txt").write_text("hello\n", encoding="utf-8")
            subprocess.run(["git", "add", "-A"], check=True)
            subprocess.run(["git", "commit", "-q", "-m", "init"], check=True)
            head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, check=True).stdout.strip()
            real_run = subprocess.run

            def fake_subprocess_run(args, *pargs, **kwargs):
                if args and args[0] == self.script.GITLEAKS:
                    return self._completed(self.script.LEAKS_FOUND, stdout="", stderr="WRN secret in stderr\n")
                return real_run(args, *pargs, **kwargs)

            real_script_run = self.script.run

            def fake_script_run(*args: str) -> str:
                if args[0] == "chezmoi":
                    return json.dumps(HOSTS)
                return real_script_run(*args)

            line = f"refs/heads/main {head} refs/heads/main {ZERO}\n"
            output = io.StringIO()
            with (
                mock.patch.object(self.script, "run", fake_script_run),
                mock.patch.object(self.script.subprocess, "run", fake_subprocess_run),
                mock.patch.object(self.script.Path, "home", return_value=root),
                mock.patch.object(self.script.socket, "gethostname", return_value="DEV-LAPTOP"),
                contextlib.redirect_stdout(output),
            ):
                code = self.script.main(["origin", "url"], io.StringIO(line))
        self.assertEqual(code, 1, output.getvalue())
        self.assertIn("secret in stderr", output.getvalue())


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
