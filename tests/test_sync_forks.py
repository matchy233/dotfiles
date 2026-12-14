import contextlib
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Self
from unittest import mock
from urllib import error as urllib_error

from tests.script_loading import load_script

ROOT = Path(__file__).absolute().parents[1]
SCRIPT = ROOT / "scripts/sync-forks.py"


def make_fork_node(
    repo: str,
    *,
    default_branch: str | None = "main",
    default_oid: str | None = "aaa",
    parent_repo: str | None = "upstream/repo",
    parent_branch: str | None = "main",
    parent_oid: str | None = "bbb",
    archived: bool = False,
    disabled: bool = False,
) -> dict:
    node: dict = {
        "name": repo.split("/", 1)[1],
        "nameWithOwner": repo,
        "isArchived": archived,
        "isDisabled": disabled,
        "defaultBranchRef": (
            {"name": default_branch, "target": {"oid": default_oid}}
            if default_branch is not None
            else None
        ),
        "parent": None,
    }
    if parent_repo is not None:
        node["parent"] = {
            "nameWithOwner": parent_repo,
            "defaultBranchRef": (
                {"name": parent_branch, "target": {"oid": parent_oid}}
                if parent_branch is not None
                else None
            ),
        }
    return node


class FakeResponse:
    def __init__(self, payload: dict, status: int = 200) -> None:
        self._body = json.dumps(payload).encode("utf-8")
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *args: object) -> None:
        return None


def http_error(
    url: str, code: int, message: str, *, raw_body: bytes | None = None
) -> urllib_error.HTTPError:
    body = io.BytesIO(
        raw_body
        if raw_body is not None
        else json.dumps({"message": message}).encode("utf-8")
    )
    return urllib_error.HTTPError(url, code, message, {}, body)


class FakeGitHub:
    def __init__(self) -> None:
        self.pages: list[dict | Exception] = []
        self.compares: dict[str, dict | Exception] = {}
        self.merges: dict[str, dict | Exception] = {}
        self.viewer_payload: dict | Exception = {"login": "octocat"}
        self.requests: list[tuple[str, str, dict | None]] = []

    def urlopen(self, request, timeout: int = 30) -> FakeResponse:
        url = request.full_url
        method = request.get_method()
        raw = request.data.decode("utf-8") if request.data else None
        payload = json.loads(raw) if raw else None
        self.requests.append((method, url, payload))

        if url == "https://api.github.com/user" and method == "GET":
            if isinstance(self.viewer_payload, Exception):
                raise self.viewer_payload
            return FakeResponse(self.viewer_payload)

        if url == "https://api.github.com/graphql" and method == "POST":
            cursor = (payload or {}).get("variables", {}).get("cursor")
            index = 0 if cursor is None else int(cursor)
            page = self.pages[index]
            if isinstance(page, Exception):
                raise page
            return FakeResponse(page)

        if "/compare/" in url and method == "GET":
            result = self.compares[url]
            if isinstance(result, Exception):
                raise result
            return FakeResponse(result)

        if url.endswith("/merge-upstream") and method == "POST":
            result = self.merges[url]
            if isinstance(result, Exception):
                raise result
            return FakeResponse(result)

        raise AssertionError(f"unexpected request: {method} {url}")


class SyncForksTest(unittest.TestCase):
    def setUp(self) -> None:
        self.script = load_script(SCRIPT)
        self.github = FakeGitHub()

    def run_cli(
        self,
        argv: list[str],
        *,
        env: dict[str, str] | None = None,
    ) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        base_env = {
            "FORK_SYNC_TOKEN": "test-only-token",
            "GITHUB_REPOSITORY_OWNER": "octocat",
        }
        if env is not None:
            base_env.update(env)
        with (
            mock.patch.dict(os.environ, base_env, clear=True),
            mock.patch.object(
                self.script.urllib_request, "urlopen", self.github.urlopen
            ),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            code = self.script.main(argv)
        return code, stdout.getvalue(), stderr.getvalue()

    def set_pages(self, *node_pages: list[dict]) -> None:
        self.github.pages = []
        for idx, nodes in enumerate(node_pages):
            has_next = idx + 1 < len(node_pages)
            self.github.pages.append(
                {
                    "data": {
                        "user": {
                            "repositories": {
                                "pageInfo": {
                                    "hasNextPage": has_next,
                                    "endCursor": str(idx + 1) if has_next else None,
                                },
                                "nodes": nodes,
                            }
                        }
                    }
                }
            )

    def test_fast_forwards_behind_forks_and_skips_up_to_date_without_compare(
        self,
    ) -> None:
        self.set_pages(
            [
                make_fork_node(
                    "octocat/same",
                    default_branch="main",
                    default_oid="111",
                    parent_repo="up/same",
                    parent_branch="main",
                    parent_oid="111",
                ),
                make_fork_node(
                    "octocat/behind",
                    default_branch="main",
                    default_oid="111",
                    parent_repo="up/behind",
                    parent_branch="main",
                    parent_oid="222",
                ),
                make_fork_node(
                    "octocat/custom-default",
                    default_branch="my-branch",
                    default_oid="999",
                    parent_repo="up/custom-default",
                    parent_branch="master",
                    parent_oid="333",
                ),
                make_fork_node("octocat/old-archived", archived=True),
                make_fork_node("octocat/disabled-fork", disabled=True),
                make_fork_node("octocat/orphaned", parent_repo=None),
            ]
        )
        self.github.compares[
            "https://api.github.com/repos/octocat/behind/compare/main...up:main"
        ] = {"status": "ahead", "ahead_by": 4, "behind_by": 0}
        self.github.merges[
            "https://api.github.com/repos/octocat/behind/merge-upstream"
        ] = {"merge_type": "fast-forward", "message": "Successfully fetched"}

        self.github.compares[
            "https://api.github.com/repos/octocat/custom-default/compare/master...up:master"
        ] = {"status": "identical", "ahead_by": 0, "behind_by": 0}

        code, out, err = self.run_cli([])

        self.assertEqual(code, 0, err)
        self.assertIn("[synced] octocat/behind (main): fast-forwarded 4 commit(s)", out)
        self.assertIn("[up_to_date] octocat/same (main): already matches upstream", out)
        self.assertIn(
            "[up_to_date] octocat/custom-default (master): already matches upstream",
            out,
        )
        self.assertIn("Summary: 1 synced, 2 up_to_date, 0 skipped, 0 errors", out)
        self.assertNotIn("old-archived", out)
        self.assertNotIn("disabled-fork", out)
        self.assertNotIn("orphaned", out)

        compare_urls = [url for _, url, _ in self.github.requests if "/compare/" in url]
        self.assertEqual(len(compare_urls), 2)
        self.assertNotIn("octocat/same", " ".join(compare_urls))
        merge_calls = [
            (url, payload)
            for method, url, payload in self.github.requests
            if method == "POST" and url.endswith("/merge-upstream")
        ]
        self.assertEqual(
            merge_calls,
            [
                (
                    "https://api.github.com/repos/octocat/behind/merge-upstream",
                    {"branch": "main"},
                )
            ],
        )

    def test_skips_ahead_diverged_missing_branch_and_conflict_without_failing(
        self,
    ) -> None:
        self.set_pages(
            [
                make_fork_node(
                    "octocat/ahead-fork",
                    default_branch="custom",
                    parent_repo="up/ahead-fork",
                    parent_branch="main",
                ),
                make_fork_node(
                    "octocat/diverged-fork",
                    parent_repo="up/diverged-fork",
                    parent_branch="main",
                ),
                make_fork_node(
                    "octocat/missing-branch",
                    default_branch="master",
                    parent_repo="up/missing-branch",
                    parent_branch="release/v2",
                ),
                make_fork_node(
                    "octocat/raced-conflict",
                    parent_repo="up/raced-conflict",
                    parent_branch="main",
                ),
            ]
        )
        self.github.compares[
            "https://api.github.com/repos/octocat/ahead-fork/compare/main...up:main"
        ] = {"status": "behind", "ahead_by": 0, "behind_by": 3}
        self.github.compares[
            "https://api.github.com/repos/octocat/diverged-fork/compare/main...up:main"
        ] = {"status": "diverged", "ahead_by": 5, "behind_by": 2}
        missing_url = (
            "https://api.github.com/repos/octocat/missing-branch/"
            "compare/release%2Fv2...up:release%2Fv2"
        )
        self.github.compares[missing_url] = http_error(missing_url, 404, "Not Found")
        self.github.compares[
            "https://api.github.com/repos/octocat/raced-conflict/compare/main...up:main"
        ] = {"status": "ahead", "ahead_by": 1, "behind_by": 0}
        conflict_url = (
            "https://api.github.com/repos/octocat/raced-conflict/merge-upstream"
        )
        self.github.merges[conflict_url] = http_error(
            conflict_url, 409, "Merge conflict"
        )

        code, out, err = self.run_cli([])

        self.assertEqual(code, 0, err)
        self.assertIn(
            "[ahead] octocat/ahead-fork (main): fork is ahead of upstream by 3 commit(s)",
            out,
        )
        self.assertIn(
            "[diverged] octocat/diverged-fork (main): fork is ahead by 2 and behind by 5 commit(s)",
            out,
        )
        self.assertIn(
            "[missing_branch] octocat/missing-branch (release/v2): branch 'release/v2' not found in fork",
            out,
        )
        self.assertIn(
            "[conflict] octocat/raced-conflict (main): merge conflict while syncing upstream",
            out,
        )
        merge_urls = [
            url for _, url, _ in self.github.requests if url.endswith("/merge-upstream")
        ]
        self.assertEqual(merge_urls, [conflict_url])

    def test_paginates_graphql_and_honors_dry_run_and_exclude(self) -> None:
        self.set_pages(
            [
                make_fork_node(
                    "octocat/one",
                    parent_repo="up/one",
                    parent_branch="main",
                )
            ],
            [
                make_fork_node(
                    "octocat/two",
                    parent_repo="up/two",
                    parent_branch="main",
                ),
                make_fork_node(
                    "octocat/three",
                    parent_repo="up/three",
                    parent_branch="main",
                ),
            ],
        )
        self.github.compares[
            "https://api.github.com/repos/octocat/one/compare/main...up:main"
        ] = {"status": "ahead", "ahead_by": 2, "behind_by": 0}

        code, out, err = self.run_cli(
            ["--dry-run", "--max-workers", "0", "--exclude", "two"],
            env={"EXCLUDE_REPOS": "octocat/three"},
        )

        self.assertEqual(code, 0, err)
        self.assertIn(
            "[dry_run] octocat/one (main): would fast-forward 2 commit(s)", out
        )
        self.assertIn("Summary: 1 would_sync, 0 up_to_date, 0 skipped, 0 errors", out)
        self.assertNotIn("octocat/two", out)
        self.assertNotIn("octocat/three", out)
        merge_urls = [
            url for _, url, _ in self.github.requests if url.endswith("/merge-upstream")
        ]
        self.assertEqual(merge_urls, [])

    def test_api_failures_exit_non_zero_and_write_markdown_summary(self) -> None:
        self.set_pages(
            [
                make_fork_node(
                    "octocat/good",
                    default_oid="aaa",
                    parent_repo="up/good",
                    parent_oid="aaa",
                ),
                make_fork_node(
                    "octocat/merge-fail",
                    parent_repo="up/merge-fail",
                    parent_branch="main",
                ),
                make_fork_node(
                    "octocat/compare-fail",
                    parent_repo="up/compare-fail",
                    parent_branch="main",
                ),
                make_fork_node(
                    "octocat/weird-status",
                    parent_repo="up/weird-status",
                    parent_branch="main",
                ),
            ]
        )
        self.github.compares[
            "https://api.github.com/repos/octocat/merge-fail/compare/main...up:main"
        ] = {"status": "ahead", "ahead_by": 2, "behind_by": 0}
        merge_url = "https://api.github.com/repos/octocat/merge-fail/merge-upstream"
        self.github.merges[merge_url] = http_error(
            merge_url, 422, "Reference update failed"
        )
        compare_url = (
            "https://api.github.com/repos/octocat/compare-fail/compare/main...up:main"
        )
        self.github.compares[compare_url] = http_error(
            compare_url, 500, "Server Error", raw_body=b"{}"
        )
        self.github.compares[
            "https://api.github.com/repos/octocat/weird-status/compare/main...up:main"
        ] = {"status": "unknown", "ahead_by": 0, "behind_by": 0}

        with tempfile.TemporaryDirectory() as directory:
            summary_path = Path(directory) / "summary.md"
            code, out, _ = self.run_cli(
                [],
                env={"GITHUB_STEP_SUMMARY": str(summary_path)},
            )
            summary = summary_path.read_text(encoding="utf-8")

        self.assertEqual(code, 1)
        self.assertIn(
            "[error] octocat/merge-fail (main): HTTP 422: Reference update failed", out
        )
        self.assertIn(
            "[error] octocat/compare-fail (main): HTTP 500: Server Error", out
        )
        self.assertIn(
            "[error] octocat/weird-status (main): unexpected compare status: unknown",
            out,
        )
        self.assertIn("Summary: 0 synced, 1 up_to_date, 0 skipped, 3 errors", out)
        self.assertIn("octocat/merge-fail", summary)
        self.assertIn("HTTP 422: Reference update failed", summary)
        self.assertIn("octocat/good", summary)
        self.assertIn("Skipped: **0** | Errors: **3**", summary)

    def test_graphql_and_network_errors_fail_cleanly(self) -> None:
        self.github.pages = [{"errors": [{"message": "rate limit exceeded"}]}]
        code, _, err = self.run_cli([])
        self.assertEqual(code, 1)
        self.assertIn("GraphQL error: rate limit exceeded", err)
        self.assertNotIn("HTTP ", err)

        self.github.pages = [{"data": {"user": None}}]
        code, _, err = self.run_cli([])
        self.assertEqual(code, 1)
        self.assertIn("HTTP 404:", err)
        self.assertIn("not found", err)

        self.github.pages = [urllib_error.URLError("connection refused")]
        code, _, err = self.run_cli([])
        self.assertEqual(code, 1)
        self.assertIn("connection refused", err)
        self.assertNotIn("HTTP ", err)

    def test_per_node_graphql_error_reports_one_repo_and_syncs_the_rest(self) -> None:
        self.github.pages = [
            {
                "data": {
                    "user": {
                        "repositories": {
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "nodes": [
                                make_fork_node(
                                    "octocat/blocked-repo",
                                    parent_repo=None,
                                ),
                                make_fork_node(
                                    "octocat/ok-repo",
                                    default_oid="111",
                                    parent_repo="up/ok-repo",
                                    parent_oid="111",
                                ),
                                make_fork_node(
                                    "octocat/ignored-blocked",
                                    parent_repo=None,
                                ),
                            ],
                        }
                    }
                },
                "errors": [
                    {
                        "type": "FORBIDDEN",
                        "path": ["user", "repositories", "nodes", 0, "parent"],
                        "message": "org forbids fine-grained PAT",
                    },
                    {
                        "type": "FORBIDDEN",
                        "path": ["user", "repositories", "nodes", 2, "parent"],
                        "message": "org forbids fine-grained PAT",
                    },
                ],
            }
        ]

        code, out, err = self.run_cli(["--exclude", "ignored-blocked"])

        self.assertEqual(code, 1)
        self.assertEqual(err, "")
        self.assertIn(
            "[up_to_date] octocat/ok-repo (main): already matches upstream", out
        )
        self.assertIn(
            "[error] octocat/blocked-repo (-): org forbids fine-grained PAT", out
        )
        self.assertNotIn("ignored-blocked", out)
        self.assertIn("Summary: 0 synced, 1 up_to_date, 0 skipped, 1 errors", out)

        # A non-node GraphQL error with partial data still fails the whole discovery.
        self.github.pages = [
            {
                "data": {
                    "user": {
                        "repositories": {
                            "pageInfo": {"hasNextPage": False, "endCursor": None},
                            "nodes": [],
                        }
                    }
                },
                "errors": [
                    {"path": ["user", "repositories", "nodes", 0], "message": "boom"}
                ],
            }
        ]
        code, _, err = self.run_cli([])
        self.assertEqual(code, 1)
        self.assertIn("GraphQL error: boom", err)
        self.assertNotIn("HTTP ", err)

    def test_explicit_owner_and_empty_fork_list(self) -> None:
        self.set_pages([])
        code, out, err = self.run_cli(["--owner", "custom-owner"])

        self.assertEqual(code, 0, err)
        self.assertIn("Summary: 0 synced, 0 up_to_date, 0 skipped, 0 errors", out)
        _, _, graphql_body = self.github.requests[0]
        self.assertEqual(graphql_body["variables"]["owner"], "custom-owner")

    def test_falls_back_to_gh_auth_token_and_viewer_login_when_env_unset(self) -> None:
        self.set_pages(
            [
                make_fork_node(
                    "octocat/same",
                    default_oid="111",
                    parent_repo="up/same",
                    parent_oid="111",
                )
            ]
        )
        stdout = io.StringIO()
        stderr = io.StringIO()
        fake_gh = subprocess.CompletedProcess(
            ["gh", "auth", "token"], 0, "local-gh-token\n", ""
        )
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(
                self.script.subprocess, "run", return_value=fake_gh
            ) as run_mock,
            mock.patch.object(
                self.script.urllib_request, "urlopen", self.github.urlopen
            ),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            code = self.script.main([])

        self.assertEqual(code, 0, stderr.getvalue())
        self.assertIn("[up_to_date] octocat/same (main)", stdout.getvalue())
        run_mock.assert_called_once_with(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )

    def test_missing_token_and_missing_viewer_login_fail_clearly(self) -> None:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            mock.patch.dict(os.environ, {}, clear=True),
            mock.patch.object(
                self.script.subprocess, "run", side_effect=FileNotFoundError("no gh")
            ),
            contextlib.redirect_stdout(stdout),
            contextlib.redirect_stderr(stderr),
        ):
            code = self.script.main([])

        self.assertEqual(code, 1)
        self.assertIn("FORK_SYNC_TOKEN", stderr.getvalue())

        self.github.viewer_payload = {}
        code, _, err = self.run_cli([], env={"GITHUB_REPOSITORY_OWNER": ""})
        self.assertEqual(code, 1)
        self.assertIn("authenticated GitHub user", err)
        self.assertNotIn("HTTP ", err)


if __name__ == "__main__":
    unittest.main()
