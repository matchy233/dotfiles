#!/usr/bin/env python3
"""Fast-forward every active GitHub fork's upstream default branch.

Discovers all non-archived forks for a GitHub user via GraphQL and fast-forwards
the branch matching each upstream repository's default branch via GitHub's
merge-upstream API. Forks that are ahead, diverged, missing that branch, or hit
a conflict are skipped and reported without failing the run.
"""

import argparse
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib import error as urllib_error
from urllib import parse as urllib_parse
from urllib import request as urllib_request

API_ROOT = "https://api.github.com"
REQUEST_TIMEOUT_SECONDS = 30
DEFAULT_WORKERS = 8

FORKS_QUERY = """
query($owner: String!, $cursor: String) {
  user(login: $owner) {
    repositories(
      first: 100
      after: $cursor
      isFork: true
      ownerAffiliations: OWNER
    ) {
      pageInfo {
        hasNextPage
        endCursor
      }
      nodes {
        nameWithOwner
        isArchived
        isDisabled
        defaultBranchRef {
          name
          target {
            oid
          }
        }
        parent {
          nameWithOwner
          defaultBranchRef {
            name
            target {
              oid
            }
          }
        }
      }
    }
  }
}
"""


@dataclass(frozen=True)
class Fork:
    repo: str
    default_branch: str | None
    default_oid: str | None
    parent_repo: str
    upstream_branch: str
    upstream_oid: str | None


@dataclass(frozen=True)
class SyncOutcome:
    repo: str
    branch: str
    status: str
    detail: str


class GitHubAPIError(Exception):
    def __init__(self, status: int, message: str) -> None:
        self.status = status
        self.message = message
        prefix = f"HTTP {status}: " if status else ""
        super().__init__(f"{prefix}{message}")


class GitHubClient:
    def __init__(self, token: str) -> None:
        self._token = token

    def _request(self, method: str, url: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "dotfiles-sync-forks",
        }
        if data is not None:
            headers["Content-Type"] = "application/json"
        req = urllib_request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib_request.urlopen(req, timeout=REQUEST_TIMEOUT_SECONDS) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib_error.HTTPError as err:
            raise GitHubAPIError(err.code, _error_message(err)) from err
        except urllib_error.URLError as err:
            raise GitHubAPIError(0, str(err.reason)) from err

    def viewer_login(self) -> str:
        data = self._request("GET", f"{API_ROOT}/user")
        login = data.get("login")
        if not login:
            raise GitHubAPIError(0, "could not determine authenticated GitHub user")
        return str(login)

    def list_fork_nodes(self, owner: str) -> tuple[list[dict], list[SyncOutcome]]:
        nodes: list[dict] = []
        node_errors: list[SyncOutcome] = []
        cursor: str | None = None
        while True:
            payload = self._request(
                "POST",
                f"{API_ROOT}/graphql",
                {"query": FORKS_QUERY, "variables": {"owner": owner, "cursor": cursor}},
            )
            user = (payload.get("data") or {}).get("user")
            errors = payload.get("errors") or []
            if user is None:
                if errors:
                    messages = "; ".join(
                        str(item.get("message", item)) for item in errors
                    )
                    raise GitHubAPIError(0, f"GraphQL error: {messages}")
                raise GitHubAPIError(404, f"GitHub user '{owner}' not found")
            repos = user["repositories"]
            page_nodes = repos.get("nodes") or []
            if errors:
                page_errors, fatal = _extract_node_errors(errors, page_nodes)
                if fatal:
                    raise GitHubAPIError(0, f"GraphQL error: {'; '.join(fatal)}")
                node_errors.extend(page_errors)
            nodes.extend(page_nodes)
            page_info = repos["pageInfo"]
            if not page_info.get("hasNextPage"):
                return nodes, node_errors
            cursor = page_info.get("endCursor")

    def compare(self, fork: Fork) -> dict:
        parent_owner = fork.parent_repo.split("/", 1)[0]
        encoded_branch = urllib_parse.quote(fork.upstream_branch, safe="")
        encoded_owner = urllib_parse.quote(parent_owner, safe="")
        url = (
            f"{API_ROOT}/repos/{fork.repo}/compare/"
            f"{encoded_branch}...{encoded_owner}:{encoded_branch}"
        )
        return self._request("GET", url)

    def merge_upstream(self, repo: str, branch: str) -> dict:
        return self._request(
            "POST",
            f"{API_ROOT}/repos/{repo}/merge-upstream",
            {"branch": branch},
        )


def _extract_node_errors(
    errors: list[dict], page_nodes: list[dict]
) -> tuple[list[SyncOutcome], list[str]]:
    outcomes: list[SyncOutcome] = []
    fatal: list[str] = []
    for item in errors:
        message = str(item.get("message", item))
        match item.get("path"):
            case ["user", "repositories", "nodes", int(idx), *_] if (
                0 <= idx < len(page_nodes)
            ):
                repo = str(page_nodes[idx]["nameWithOwner"])
                outcomes.append(SyncOutcome(repo, "-", "error", message))
            case _:
                fatal.append(message)
    return outcomes, fatal


def _is_excluded(repo: str, excluded: set[str]) -> bool:
    name = repo.split("/", 1)[1]
    return repo.lower() in excluded or name.lower() in excluded


def _error_message(err: urllib_error.HTTPError) -> str:
    try:
        body = err.read().decode("utf-8", errors="replace")
        parsed = json.loads(body)
        if isinstance(parsed, dict) and parsed.get("message"):
            return str(parsed["message"])
    except (OSError, ValueError):
        pass
    finally:
        err.close()
    return str(err.reason)


def parse_exclude_list(values: list[str], env_value: str) -> set[str]:
    excluded: set[str] = set()
    for raw in (*values, env_value):
        for part in raw.split(","):
            name = part.strip().lower()
            if name:
                excluded.add(name)
    return excluded


def _ref_name_and_oid(ref: dict | None) -> tuple[str | None, str | None]:
    if not ref:
        return None, None
    target = ref.get("target")
    return ref.get("name"), target.get("oid") if target else None


def parse_fork_node(node: dict, excluded: set[str]) -> Fork | None:
    if node.get("isArchived") or node.get("isDisabled"):
        return None
    parent = node.get("parent")
    if not parent:
        return None
    upstream_branch, upstream_oid = _ref_name_and_oid(parent.get("defaultBranchRef"))
    if not upstream_branch:
        return None
    repo = str(node["nameWithOwner"])
    if _is_excluded(repo, excluded):
        return None
    default_branch, default_oid = _ref_name_and_oid(node.get("defaultBranchRef"))
    return Fork(
        repo=repo,
        default_branch=default_branch,
        default_oid=default_oid,
        parent_repo=str(parent["nameWithOwner"]),
        upstream_branch=upstream_branch,
        upstream_oid=upstream_oid,
    )


def parse_forks(nodes: list[dict], excluded: set[str]) -> list[Fork]:
    forks = [
        fork for node in nodes if (fork := parse_fork_node(node, excluded)) is not None
    ]
    return sorted(forks, key=lambda fork: fork.repo.lower())


def classify_compare(comparison: dict) -> tuple[str, str]:
    status = comparison.get("status")
    ahead_by = int(comparison["ahead_by"])
    behind_by = int(comparison["behind_by"])
    if status == "identical":
        return "up_to_date", "already matches upstream"
    if status == "ahead" and behind_by == 0:
        if ahead_by == 0:
            return "up_to_date", "already matches upstream"
        return "sync", f"fast-forward {ahead_by} commit(s)"
    if status == "behind":
        return "ahead", f"fork is ahead of upstream by {behind_by} commit(s)"
    if status == "diverged":
        return (
            "diverged",
            f"fork is ahead by {behind_by} and behind by {ahead_by} commit(s)",
        )
    return "error", f"unexpected compare status: {status}"


def sync_fork(client: GitHubClient, fork: Fork, *, dry_run: bool) -> SyncOutcome:
    branch = fork.upstream_branch
    if (
        fork.default_branch == branch
        and fork.default_oid is not None
        and fork.default_oid == fork.upstream_oid
    ):
        return SyncOutcome(fork.repo, branch, "up_to_date", "already matches upstream")

    try:
        comparison = client.compare(fork)
    except GitHubAPIError as err:
        if err.status == 404:
            return SyncOutcome(
                fork.repo,
                branch,
                "missing_branch",
                f"branch '{branch}' not found in fork",
            )
        return SyncOutcome(fork.repo, branch, "error", str(err))

    kind, detail = classify_compare(comparison)
    if kind != "sync":
        return SyncOutcome(fork.repo, branch, kind, detail)
    if dry_run:
        return SyncOutcome(fork.repo, branch, "dry_run", f"would {detail}")

    try:
        client.merge_upstream(fork.repo, branch)
    except GitHubAPIError as err:
        if err.status == 409:
            return SyncOutcome(
                fork.repo, branch, "conflict", "merge conflict while syncing upstream"
            )
        return SyncOutcome(fork.repo, branch, "error", str(err))

    ahead_by = int(comparison["ahead_by"])
    return SyncOutcome(
        fork.repo, branch, "synced", f"fast-forwarded {ahead_by} commit(s)"
    )


def resolve_token() -> str:
    for var in ("FORK_SYNC_TOKEN", "GH_TOKEN", "GITHUB_TOKEN"):
        value = os.environ.get(var, "").strip()
        if value:
            return value
    try:
        done = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
    except (FileNotFoundError, subprocess.SubprocessError):
        return ""
    return done.stdout.strip() if done.returncode == 0 else ""


def format_markdown_summary(
    owner: str, outcomes: list[SyncOutcome], dry_run: bool
) -> str:
    counts = _count_outcomes(outcomes)
    mode = " (dry run)" if dry_run else ""
    sync_label = "Would sync" if dry_run else "Synced"
    lines = [
        f"## Fork Sync Summary for `{owner}`{mode}",
        "",
        (
            f"- {sync_label}: **{counts['synced']}** | "
            f"Up to date: **{counts['up_to_date']}** | "
            f"Skipped: **{counts['skipped']}** | "
            f"Errors: **{counts['error']}**"
        ),
        "",
    ]
    notable = [o for o in outcomes if o.status != "up_to_date"]
    up_to_date = [o for o in outcomes if o.status == "up_to_date"]
    if notable:
        lines.extend(
            [
                "| Repository | Branch | Status | Detail |",
                "| --- | --- | --- | --- |",
                *[
                    f"| `{o.repo}` | `{o.branch}` | `{o.status}` | {o.detail} |"
                    for o in notable
                ],
                "",
            ]
        )
    if up_to_date:
        lines.extend(
            [
                f"<details><summary>Up to date ({len(up_to_date)})</summary>",
                "",
                *[f"- `{o.repo}` (`{o.branch}`)" for o in up_to_date],
                "",
                "</details>",
                "",
            ]
        )
    return "\n".join(lines)


def _count_outcomes(outcomes: list[SyncOutcome]) -> dict[str, int]:
    synced = sum(1 for o in outcomes if o.status in ("synced", "dry_run"))
    up_to_date = sum(1 for o in outcomes if o.status == "up_to_date")
    errors = sum(1 for o in outcomes if o.status == "error")
    skipped = len(outcomes) - synced - up_to_date - errors
    return {
        "synced": synced,
        "up_to_date": up_to_date,
        "skipped": skipped,
        "error": errors,
    }


def _report_outcomes(
    owner: str,
    outcomes: list[SyncOutcome],
    *,
    dry_run: bool,
    summary_target: str,
) -> int:
    for outcome in outcomes:
        print(f"[{outcome.status}] {outcome.repo} ({outcome.branch}): {outcome.detail}")

    counts = _count_outcomes(outcomes)
    sync_label = "would_sync" if dry_run else "synced"
    print(
        f"Summary: {counts['synced']} {sync_label}, {counts['up_to_date']} up_to_date, "
        f"{counts['skipped']} skipped, {counts['error']} errors"
    )

    if summary_target:
        with Path(summary_target).open("a", encoding="utf-8") as handle:
            handle.write(format_markdown_summary(owner, outcomes, dry_run))

    return 1 if counts["error"] else 0


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--owner", default="", help="GitHub username owning the forks")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Report fast-forwards without updating any fork",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        help="Comma-separated repo names (name or owner/name) to skip",
    )
    parser.add_argument(
        "--max-workers",
        type=int,
        default=DEFAULT_WORKERS,
        help="Maximum concurrent GitHub API requests",
    )
    parser.add_argument(
        "--summary-file",
        default="",
        help="Path to write Markdown summary (defaults to GITHUB_STEP_SUMMARY)",
    )
    return parser.parse_args(argv)


def main(argv: list[str]) -> int:
    args = parse_args(argv)
    token = resolve_token()
    if not token:
        print(
            "no GitHub token found: set FORK_SYNC_TOKEN or GH_TOKEN, "
            "or sign in locally with `gh auth login`",
            file=sys.stderr,
        )
        return 1

    client = GitHubClient(token)
    try:
        owner = (
            args.owner.strip()
            or os.environ.get("GITHUB_REPOSITORY_OWNER", "").strip()
            or client.viewer_login()
        )
        nodes, node_errors = client.list_fork_nodes(owner)
    except GitHubAPIError as err:
        print(f"failed to list forks: {err}", file=sys.stderr)
        return 1

    excluded = parse_exclude_list(args.exclude, os.environ.get("EXCLUDE_REPOS", ""))
    forks = parse_forks(nodes, excluded)
    if not forks:
        outcomes: list[SyncOutcome] = []
    else:
        workers = max(1, min(args.max_workers, len(forks)))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            outcomes = list(
                pool.map(
                    lambda fork: sync_fork(client, fork, dry_run=args.dry_run), forks
                )
            )

    outcomes.extend(err for err in node_errors if not _is_excluded(err.repo, excluded))
    outcomes.sort(key=lambda outcome: outcome.repo.lower())

    summary_target = args.summary_file or os.environ.get("GITHUB_STEP_SUMMARY", "")
    return _report_outcomes(
        owner, outcomes, dry_run=args.dry_run, summary_target=summary_target
    )


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
