from contextlib import contextmanager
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
HOOK_SCRIPT = ROOT / "home/dot_agents/hooks/check-publish.py"
TEST_IP = ".".join(("100", "65", "1", "2"))


def fake_secret() -> str:
    return "ghp_" + secrets.token_hex(18)


class CheckPublishHookTest(unittest.TestCase):
    def setUp(self) -> None:
        self.hook = load_script(HOOK_SCRIPT)
        tmp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "public-repo"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "main")
        self.git(self.repo, "config", "user.name", "Sam Developer")
        self.git(self.repo, "config", "user.email", "sam@example.org")
        self.git(self.repo, "remote", "add", "origin", "https://github.com/example/public-repo.git")
        self.commit(self.repo, "init", {"README.md": "hello\n"})

        self.private_repo = self.root / "ominibrain"
        self.private_repo.mkdir()
        self.git(self.private_repo, "init", "-q", "-b", "main")
        self.git(self.private_repo, "config", "user.name", "Sam Developer")
        self.git(self.private_repo, "config", "user.email", "sam@example.org")
        self.git(
            self.private_repo,
            "remote",
            "add",
            "origin",
            "ssh://git@example.invalid:22/matchy/ominibrain.git",
        )
        self.commit(self.private_repo, "init", {"README.md": "notes\n"})

        self.fake_home = self.root / "samhome"
        self.fake_home.mkdir()
        self.terms = ({"study-pc"}, {"deploy42"})
        self.leaks: list[str] = []

    def git(self, repo: Path, *args: str) -> str:
        return subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()

    def commit(self, repo: Path, message: str, files: dict[str, str]) -> None:
        for name, text in files.items():
            path = repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        self.git(repo, "add", "-A")
        self.git(repo, "commit", "-q", "-m", message)

    @contextmanager
    def patched_env(self):
        with (
            mock.patch.object(self.hook, "load_terms", return_value=self.terms),
            mock.patch.object(self.hook, "_chezmoi_repo_root", return_value=ROOT),
            mock.patch.object(self.hook, "scan_text_secrets", side_effect=lambda _t: list(self.leaks)),
            mock.patch.object(self.hook, "scan_commits_secrets", side_effect=lambda _r, _c: list(self.leaks)),
            mock.patch.object(self.hook.Path, "home", return_value=self.fake_home),
        ):
            yield

    def test_ordinary_commands_are_allowed_without_loading_terms(self) -> None:
        with mock.patch.object(self.hook, "load_terms", side_effect=AssertionError("should not decrypt")):
            for cmd in (
                "ls -la",
                "git status",
                "git stash push -m wip",
                'git commit -m "push the fix later"',
                "gh pr view 123",
                "gh api repos/example/public-repo",
            ):
                with self.subTest(cmd=cmd):
                    self.assertIsNone(self.hook.inspect_command(cmd, str(self.repo)))

    def test_gh_pr_create_blocks_ip_hostname_and_local_path(self) -> None:
        with self.patched_env():
            self.assertIn(
                TEST_IP,
                self.hook.inspect_command(f'gh pr create --title "fix" --body "see {TEST_IP}"', str(self.repo)),
            )
            self.assertIn(
                "study-pc",
                self.hook.inspect_command('gh pr create --title "fix on study-pc" --body "ok"', str(self.repo)),
            )
            self.assertIn(
                "/Users/samhome",
                self.hook.inspect_command('gh pr edit 1 --body "path /Users/samhome/file.py"', str(self.repo)),
            )

    def test_generic_home_users_are_not_blocked_in_local_paths(self) -> None:
        for user in ("agent", "root", "user", "runner", "ubuntu"):
            with self.subTest(user=user):
                generic_home = self.root / user
                generic_home.mkdir(exist_ok=True)
                with (
                    self.patched_env(),
                    mock.patch.object(self.hook.Path, "home", return_value=generic_home),
                ):
                    self.assertIsNone(
                        self.hook.inspect_command(
                            f'gh pr create --title "ok" --body "path /home/{user}/.pi/agent/bin"',
                            str(self.repo),
                        )
                    )

    def test_gh_pr_create_reads_body_file_and_checks_secrets(self) -> None:
        body_file = self.root / "pr.md"
        body_file.write_text("Summary mentioning study-pc host.\n", encoding="utf-8")
        with self.patched_env():
            reason = self.hook.inspect_command(f"gh pr create --title ok --body-file {body_file}", str(self.repo))
            self.assertIn("study-pc", reason)

            body_file.write_text("Clean PR summary.\n", encoding="utf-8")
            self.leaks = ["leak: fake token"]
            self.assertIn(
                "leak: fake token",
                self.hook.inspect_command(f"gh pr create --title ok --body-file {body_file}", str(self.repo)),
            )

    def test_gh_pr_targeting_ominibrain_skips_privacy_terms_but_keeps_secrets(self) -> None:
        with self.patched_env():
            self.assertIsNone(
                self.hook.inspect_command(
                    f'gh pr create -R matchy/ominibrain --title "host study-pc" --body "{TEST_IP}"',
                    str(self.repo),
                )
            )
            self.leaks = ["secret detected"]
            self.assertIn(
                "secret detected",
                self.hook.inspect_command(
                    'gh pr create -R matchy/ominibrain --title "ok" --body "clean"',
                    str(self.repo),
                ),
            )

    def test_git_push_checks_public_repo_and_allows_privacy_in_ominibrain(self) -> None:
        self.commit(self.repo, "add note", {"note.txt": f"connect {TEST_IP} /Users/samhome/a\n"})
        self.commit(self.private_repo, "add note", {"note.txt": f"host study-pc {TEST_IP}\n"})
        with self.patched_env():
            reason = self.hook.inspect_command(f"git -C {self.repo} push origin main", str(self.root))
            self.assertIsNotNone(reason)
            self.assertIn(TEST_IP, reason)
            self.assertIn("/Users/samhome", reason)

            self.assertIsNone(
                self.hook.inspect_command(f"git -C {self.private_repo} push origin main", str(self.root))
            )
            self.leaks = ["secret in commit"]
            self.assertIn(
                "secret in commit",
                self.hook.inspect_command(f"git -C {self.private_repo} push origin main", str(self.root)),
            )

    def test_git_push_skips_commits_by_other_authors(self) -> None:
        (self.repo / "foreign.txt").write_text(f"upstream {TEST_IP}\n", encoding="utf-8")
        self.git(self.repo, "add", "foreign.txt")
        self.git(self.repo, "commit", "-q", "--author=Upstream Dev <upstream@example.net>", "-m", "upstream commit")

        scanned: list[list[str]] = []
        with (
            self.patched_env(),
            mock.patch.object(
                self.hook,
                "scan_commits_secrets",
                side_effect=lambda _r, commits: scanned.append(commits) or [],
            ),
        ):
            self.leaks = ["would fail if scanned"]
            self.assertIsNone(
                self.hook.inspect_command(f"git -C {self.repo} push origin main", str(self.root))
            )
            # Only the repo's initial commit authored by sam@example.org should be scanned.
            self.assertEqual(len(scanned), 1)
            self.assertEqual(len(scanned[0]), 1)
            self.assertEqual(scanned[0][0], self.git(self.repo, "rev-parse", "HEAD~1"))

            self.commit(self.repo, "own leak", {"own.txt": f"connect {TEST_IP}\n"})
            reason = self.hook.inspect_command(f"git -C {self.repo} push origin main", str(self.root))
            self.assertIsNotNone(reason)
            self.assertIn(TEST_IP, reason)

    def branch_with_private_note(self) -> None:
        self.git(self.repo, "update-ref", "refs/remotes/origin/main", "main")
        self.git(self.repo, "switch", "-q", "-c", "leaky")
        self.commit(self.repo, "add note", {"note.txt": f"connect {TEST_IP}\n"})
        self.git(self.repo, "tag", "--no-sign", "v1")
        self.git(self.repo, "switch", "-q", "main")

    def test_git_push_checks_the_pushed_refs_instead_of_head(self) -> None:
        self.branch_with_private_note()
        with self.patched_env():
            for cmd in (
                "git push origin leaky",
                "git push -u origin leaky",
                "git push -o ci.skip origin leaky",
                "git push origin main leaky",
                "git push --force-with-lease origin +leaky:refs/heads/main 2>&1 | tail -3",
                'git push origin "refs/heads/*:refs/heads/*"',
                "git push --all origin",
                "git push origin v1",
                "git push --tags",
                "git push origin main && git push origin leaky",
                "git status; git push origin leaky; echo done",
                "git push \\\n  origin leaky",
                "git push origin leaky\necho done",
                'bash -c "git push origin leaky"',
                "(git push origin leaky)",
            ):
                with self.subTest(cmd=cmd):
                    self.assertIn(TEST_IP, self.hook.inspect_command(cmd, str(self.repo), "posix") or "")
            self.assertIn(
                TEST_IP, self.hook.inspect_command("git push `\n  origin leaky", str(self.repo), "powershell") or ""
            )

    def test_git_push_ignores_a_checked_out_branch_that_is_not_pushed(self) -> None:
        self.branch_with_private_note()
        self.git(self.repo, "switch", "-q", "leaky")
        with self.patched_env():
            for cmd in (
                "git push origin main",
                "git push origin main 2>$null",
                "git push origin main > $log",
                "git push origin --delete leaky",
                "git push origin :leaky",
            ):
                with self.subTest(cmd=cmd):
                    self.assertIsNone(self.hook.inspect_command(cmd, str(self.repo), "powershell"))
            for cmd in ("git push", "git push origin", "git push origin HEAD:main", "git push origin not-created-yet"):
                with self.subTest(cmd=cmd):
                    self.assertIn(TEST_IP, self.hook.inspect_command(cmd, str(self.repo), "powershell") or "")

    def test_git_push_named_in_a_message_does_not_rescan_published_history(self) -> None:
        self.branch_with_private_note()
        self.git(self.repo, "switch", "-q", "leaky")
        self.git(self.repo, "update-ref", "refs/remotes/origin/leaky", "leaky")
        message = 'git commit -m "explain git push checks here"'
        with self.patched_env():
            self.assertIsNone(self.hook.inspect_command(message, str(self.repo), "posix"))
            self.assertIn(
                TEST_IP,
                self.hook.inspect_command("git push https://example.org/other.git leaky", str(self.repo), "posix") or "",
            )

    def test_git_push_refuses_shell_variables_it_cannot_resolve(self) -> None:
        self.branch_with_private_note()
        with self.patched_env():
            for cmd in (
                "git push origin $branch",
                'git push origin "${new}:refs/heads/main"',
                'git push origin "$(git branch --show-current)"',
                "git push origin $(git branch --show-current)",
                "git push $remote main",
                "git -C $repo push origin main",
                'cd "$repo" && git push origin main',
            ):
                with self.subTest(cmd=cmd):
                    self.assertIn("shell variable", self.hook.inspect_command(cmd, str(self.repo), "posix") or "")

    def test_git_push_checks_all_commits_when_git_identity_unset(self) -> None:
        self.git(self.repo, "config", "--unset", "user.email")
        self.git(self.repo, "config", "--unset", "user.name")
        (self.repo / "foreign.txt").write_text(f"connect {TEST_IP}\n", encoding="utf-8")
        self.git(self.repo, "add", "foreign.txt")
        self.git(self.repo, "commit", "-q", "--author=Other <other@example.net>", "-m", "other")
        with self.patched_env(), mock.patch.object(self.hook, "_git_config", return_value=""):
            reason = self.hook.inspect_command(f"git -C {self.repo} push origin main", str(self.root))
            self.assertIsNotNone(reason)
            self.assertIn(TEST_IP, reason)

    def test_adapter_output_shapes_for_agy_claude_codex_and_pi(self) -> None:
        with self.patched_env():
            agy_out = self.hook.ADAPTERS["agy"](
                {"toolCall": {"name": "run_command", "args": {"CommandLine": f'gh pr create --body "{TEST_IP}"'}}, "cwd": str(self.repo)}
            )
            self.assertEqual(agy_out["decision"], "deny")
            self.assertIn(TEST_IP, agy_out["reason"])

            for adapter in ("claude", "codex"):
                with self.subTest(adapter=adapter):
                    out = self.hook.ADAPTERS[adapter](
                        {"tool_name": "Bash", "tool_input": {"command": f'gh pr create --body "{TEST_IP}"'}, "cwd": str(self.repo)}
                    )
                    self.assertEqual(out["hookSpecificOutput"]["hookEventName"], "PreToolUse")
                    self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "deny")
                    self.assertIn(TEST_IP, out["hookSpecificOutput"]["permissionDecisionReason"])

            pi_out = self.hook.ADAPTERS["pi"](
                {"tool_name": "bash", "tool_input": {"command": f'gh pr create --body "{TEST_IP}"'}, "cwd": str(self.repo)}
            )
            self.assertTrue(pi_out["block"])
            self.assertIn(TEST_IP, pi_out["reason"])

            self.assertIsNone(
                self.hook.ADAPTERS["agy"](
                    {"toolCall": {"name": "run_command", "args": {"CommandLine": "echo hi"}}, "cwd": str(self.repo)}
                )
            )
            self.assertIsNone(
                self.hook.ADAPTERS["pi"](
                    {"tool_name": "bash", "tool_input": {"command": "echo hi"}, "cwd": str(self.repo)}
                )
            )

    def test_powershell_push_keeps_backslashes_in_repo_path(self) -> None:
        self.commit(self.repo, "add note", {"note.txt": f"connect {TEST_IP}\n"})
        with self.patched_env():
            for adapter, tool_name in (("claude", "PowerShell"), ("codex", "PowerShell"), ("pi", "powershell")):
                with self.subTest(adapter=adapter):
                    out = self.hook.ADAPTERS[adapter](
                        {
                            "tool_name": tool_name,
                            "tool_input": {"command": f"git -C {self.repo} push origin main"},
                            "cwd": str(self.root),
                        }
                    )
                    self.assertIsNotNone(out)
                    self.assertIn(TEST_IP, json.dumps(out))

    def test_bash_push_still_unescapes_backslashes(self) -> None:
        self.commit(self.repo, "add note", {"note.txt": f"connect {TEST_IP}\n"})
        escaped = self.repo.as_posix().replace("/", "\\/")
        with self.patched_env():
            out = self.hook.ADAPTERS["claude"](
                {
                    "tool_name": "Bash",
                    "tool_input": {"command": f"git -C {escaped} push origin main"},
                    "cwd": str(self.root),
                }
            )
            self.assertIsNotNone(out)
            self.assertIn(TEST_IP, out["hookSpecificOutput"]["permissionDecisionReason"])

    def test_fail_closed_when_decrypt_fails_on_publish_command(self) -> None:
        with mock.patch.object(self.hook, "load_terms", side_effect=RuntimeError("no age key")):
            reason = self.hook.inspect_command('gh pr create --body "clean"', str(self.repo))
            self.assertIn("no age key", reason)

    def test_git_push_runs_gitleaks_from_mise_shims_missing_from_path(self) -> None:
        windows = os.name == "nt"
        shims = self.fake_home / ("AppData/Local/mise/shims" if windows else ".local/share/mise/shims")
        shims.mkdir(parents=True)
        shim = shims / ("gitleaks.cmd" if windows else "gitleaks")
        shim.write_text(
            "@echo leak from shim\n@exit /b 42\n" if windows else "#!/bin/sh\necho leak from shim\nexit 42\n",
            encoding="utf-8",
        )
        shim.chmod(0o755)
        self.commit(self.repo, "add token", {"token.txt": f"token = {fake_secret()}\n"})
        git_dir = str(Path(shutil.which("git")).parent)
        with (
            mock.patch.object(self.hook, "load_terms", return_value=self.terms),
            mock.patch.object(self.hook, "_chezmoi_repo_root", return_value=ROOT),
            mock.patch.object(self.hook.Path, "home", return_value=self.fake_home),
            mock.patch.dict(os.environ, {"PATH": git_dir}),
        ):
            reason = self.hook.inspect_command("git push origin main", str(self.repo))
        self.assertIn("publish check blocked", reason or "")

    def test_real_gitleaks_stdin_detects_constructed_token(self) -> None:
        if os.environ.get("SKIP_GITLEAKS_SMOKE"):
            self.skipTest("gitleaks smoke skipped")
        findings = self.hook.scan_text_secrets(f"token = {fake_secret()}\n")
        self.assertTrue(findings)


if __name__ == "__main__":
    unittest.main()
