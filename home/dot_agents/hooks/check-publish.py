"""PreToolUse hook shared across agents: block secrets and private machine info in outbound commands.

Usage: check-publish.py claude|codex|agy|pi   (hook event JSON on stdin)

Checks `gh pr|issue|release` writes, mutating `gh api` calls, and `git push`.
All other shell commands exit 0 immediately without decrypting the host list.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import importlib.util
from itertools import takewhile
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
from typing import Iterator, Literal

Shell = Literal["posix", "powershell"]

PRIVATE_REPOS = ("matchy/ominibrain",)
LEAKS_FOUND = 42
ANSI = re.compile(r"\x1b\[[0-9;]*m")
GITLEAKS_ERROR = re.compile(r"^\S+ (ERR|FTL) ", re.MULTILINE)
GH_PUBLISH = re.compile(
    r"\bgh\s+(?:pr\s+(?:create|edit|comment|review)|issue\s+(?:create|edit|comment)|release\s+create)\b"
)
GH_API = re.compile(r"\bgh\s+api\b")
GH_API_WRITE = re.compile(
    r"(?:(?:^|\s)(?:-X|--method)(?:=|\s+)(?:POST|PUT|PATCH)\b|(?:^|\s)(?:-f|-F|--field|--raw-field|--input)\b|\bgraphql\b)",
    re.IGNORECASE,
)
_GIT_ARG = r"""(?:"[^"]*"|'[^']*'|[^\s;&|]+)"""
# Only git's global options may sit between `git` and the `push` subcommand.
GIT_PUSH = re.compile(
    rf"\bgit(?:\.exe)?"
    rf"(?:\s+(?:-[Cc]|--(?:git-dir|work-tree|namespace|config-env))\s+{_GIT_ARG}"
    rf"|\s+--?[\w-]+(?:={_GIT_ARG})?)*"
    rf"\s+push\b"
)
PUSH_ARGS = re.compile(r"""(?:[ \t]+(?:"[^"]*"|'[^']*'|[^\s;&|()`]+))*""")
PUSH_VALUE_FLAGS = {"-o", "--push-option", "--receive-pack", "--exec", "--repo"}
PUSH_REF_GROUPS = {"--all": "--branches", "--branches": "--branches", "--tags": "--tags", "--mirror": "--all"}
REMOTE_URL = re.compile(r"[:/\\]")
REDIRECT = re.compile(r"[\d*]*[<>]")
LINE_CONTINUATION = re.compile(r"[\\`]\r?\n")
REPO_FLAG = re.compile(r"(?:^|\s)(?:-R|--repo)(?:=|\s+)['\"]?([^'\"\s]+)")
CD_PREFIX = re.compile(r"\bcd\s+(['\"]?[^;&|\n]+?['\"]?)\s*(?:&&|;)")
REMOTE_URL_REPO = re.compile(r"[:/]([^/:]+/[^/]+?)(?:\.git)?/?$")
BODY_FILE_FLAGS = {"--body-file", "-F"}
MISE_SHIMS = "AppData/Local/mise/shims" if os.name == "nt" else ".local/share/mise/shims"
FALLBACK_BIN_DIRS = (MISE_SHIMS, ".local/bin")
DARWIN_BIN_DIRS = ("/opt/homebrew/bin", "/usr/local/bin")


def _find_tool(name: str) -> str:
    dirs = [str(Path.home() / d) for d in FALLBACK_BIN_DIRS]
    if sys.platform == "darwin":
        dirs.extend(DARWIN_BIN_DIRS)
    search_path = os.pathsep.join(dict.fromkeys([os.environ.get("PATH", ""), *dirs]))
    return shutil.which(name, path=search_path) or name


def _chezmoi_repo_root() -> Path:
    try:
        out = subprocess.run(
            [_find_tool("chezmoi"), "source-path"],
            capture_output=True,
            text=True,
            check=True,
            timeout=15,
        ).stdout.strip()
        if out:
            return Path(out).parent
    except (OSError, subprocess.CalledProcessError):
        pass
    return Path.home() / ".local/share/chezmoi"


def _load_publish_module(root: Path):
    script = root / ".githooks/check_publish.py"
    spec = importlib.util.spec_from_file_location("dot_check_publish", script)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {script}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_terms() -> tuple[set[str], set[str]]:
    root = _chezmoi_repo_root()
    return _load_publish_module(root).private_terms(root)


def is_private_slug(slug: str | None) -> bool:
    return bool(slug) and slug.lower().removesuffix(".git") in PRIVATE_REPOS


def _remote_slug(repo: Path, remote: str) -> str | None:
    done = subprocess.run(
        ["git", "-C", str(repo), "remote", "get-url", remote],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if done.returncode != 0:
        return None
    match = REMOTE_URL_REPO.search(done.stdout.strip())
    return match.group(1) if match else None


def native_shell() -> Shell:
    return "powershell" if os.name == "nt" else "posix"


def tool_shell(tool_name: str) -> Shell:
    return "powershell" if tool_name.lower() == "powershell" else "posix"


def _tokens(command: str, shell: Shell) -> list[str]:
    lexer = shlex.shlex(command, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    if shell == "powershell":
        # PowerShell keeps `\` literal (Windows paths); its escape character is the backtick.
        lexer.escape = "`"
    try:
        return list(lexer)
    except ValueError:
        return command.split()


def _is_gh_publish(command: str) -> bool:
    if GH_PUBLISH.search(command):
        return True
    return bool(GH_API.search(command) and GH_API_WRITE.search(command))


def _is_publish_command(command: str) -> bool:
    return _is_gh_publish(command) or bool(GIT_PUSH.search(command))


def _local_path_patterns(
    terms: tuple[set[str], set[str]], public_users: set[str]
) -> list[re.Pattern[str]]:
    users = ({Path.home().name} | set(terms[1])) - public_users
    result = []
    for user in sorted(u for u in users if u):
        escaped = re.escape(user)
        result.append(
            re.compile(rf"(?:/Users/|/home/|[A-Za-z]:\\+Users\\+){escaped}(?![A-Za-z0-9._-])", re.IGNORECASE)
        )
    return result


def _privacy_patterns(terms: tuple[set[str], set[str]], author: str) -> list[re.Pattern[str]]:
    root = _chezmoi_repo_root()
    mod = _load_publish_module(root)
    return [*mod.patterns(terms, author), *_local_path_patterns(terms, mod.PUBLIC_USERS)]


def _text_privacy_hits(text: str, wanted: list[re.Pattern[str]], label: str) -> list[str]:
    return sorted({f"{label}: {m.group()}" for pat in wanted for m in pat.finditer(text)})


def scan_text_secrets(text: str) -> list[str]:
    done = subprocess.run(
        [_find_tool("gitleaks"), "stdin", "--no-banner", "--redact", f"--exit-code={LEAKS_FOUND}"],
        input=text,
        capture_output=True,
        text=True,
        timeout=60,
    )
    if done.returncode == LEAKS_FOUND:
        return [line for line in done.stdout.splitlines() if line.strip()] or ["secret detected by gitleaks"]
    if done.returncode or GITLEAKS_ERROR.search(ANSI.sub("", done.stderr)):
        raise RuntimeError(done.stderr.strip() or f"gitleaks exited {done.returncode}")
    return []


@contextmanager
def _chdir(path: Path) -> Iterator[None]:
    prev = Path.cwd()
    os.chdir(path)
    try:
        yield
    finally:
        os.chdir(prev)


def scan_commits_secrets(repo: Path, commits: list[str]) -> list[str]:
    mod = _load_publish_module(_chezmoi_repo_root())
    mod.GITLEAKS = _find_tool("gitleaks")
    with _chdir(repo):
        return mod.secret_findings(commits)


def _extract_body_files(command: str, cwd: Path, shell: Shell) -> list[tuple[str, str]]:
    if not GH_PUBLISH.search(command):
        return []
    tokens = _tokens(command, shell)
    loaded = []
    for idx, tok in enumerate(tokens):
        raw = None
        if tok in BODY_FILE_FLAGS and idx + 1 < len(tokens):
            raw = tokens[idx + 1]
        elif tok.startswith("--body-file="):
            raw = tok.split("=", 1)[1]
        if raw and raw != "-":
            path = Path(raw).expanduser()
            path = path if path.is_absolute() else cwd / path
            if path.is_file():
                loaded.append((str(raw), path.read_text(encoding="utf-8", errors="replace")))
    return loaded


def _git_config(repo: Path, key: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "config", key],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return done.stdout.strip()


def _git_author(repo: Path) -> str:
    return _git_config(repo, "user.name")


def _filter_own_commits(repo: Path, commits: list[str]) -> list[str]:
    if not commits:
        return []
    email = _git_config(repo, "user.email").lower()
    name = _git_config(repo, "user.name").lower()
    if not email and not name:
        return commits
    done = subprocess.run(
        ["git", "-C", str(repo), "log", "--no-walk", "--stdin", "--format=%H%x00%ae%x00%an"],
        input="\n".join(commits) + "\n",
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        timeout=30,
    )
    own: list[str] = []
    for line in done.stdout.splitlines():
        parts = line.split("\x00", 2)
        if len(parts) != 3:
            continue
        sha, author_email, author_name = parts
        if email:
            if author_email.lower() == email:
                own.append(sha)
        elif author_name.lower() == name:
            own.append(sha)
    return own


@dataclass(frozen=True)
class Push:
    repo: Path
    remote: str
    refspecs: list[str]
    ref_groups: list[str]
    deletes: bool


def _push_folder(before: str, git_args: list[str], cwd: Path) -> Path:
    folders = [cd.group(1).strip("'\"") for cd in CD_PREFIX.finditer(before)]
    folders += [value for flag, value in zip(git_args, git_args[1:]) if flag == "-C"]
    return cwd.joinpath(*(Path(folder).expanduser() for folder in folders))


def _parse_push(repo: Path, push_args: list[str]) -> Push:
    positional: list[str] = []
    ref_groups: list[str] = []
    deletes = False
    args = (arg.strip("'\"") for arg in push_args)
    for arg in takewhile(lambda arg: not REDIRECT.match(arg), args):
        if arg in PUSH_VALUE_FLAGS:
            next(args, None)
        elif arg in PUSH_REF_GROUPS:
            ref_groups.append(PUSH_REF_GROUPS[arg])
        elif arg in ("-d", "--delete"):
            deletes = True
        elif not arg.startswith("-"):
            positional.append(arg)
    if any("$" in value for value in (str(repo), *positional)):
        raise ValueError("cannot resolve a shell variable in this push; write out the folder, remote and branch")
    remote, *refspecs = positional or ["origin"]
    # git rejects a name that is neither a remote nor a URL, so this is prose such as a commit message.
    if not REMOTE_URL.search(remote) and not _git_config(repo, f"remote.{remote}.url"):
        remote = "origin"
    return Push(repo, remote, refspecs, ref_groups, deletes)


def _parse_pushes(command: str, cwd: Path, shell: Shell) -> Iterator[Push]:
    command = LINE_CONTINUATION.sub(" ", command)
    for match in GIT_PUSH.finditer(command):
        repo = _push_folder(command[: match.start()], _tokens(match.group(), shell), cwd)
        yield _parse_push(repo, _tokens(PUSH_ARGS.match(command, match.end()).group(), shell))


def _source_revs(push: Push) -> list[str]:
    if push.deletes:
        return []
    revs = list(push.ref_groups)
    for refspec in push.refspecs:
        source = refspec.removeprefix("+").partition(":")[0]
        if "*" in source:
            revs.append(f"--glob={source}")
        elif source:
            # A ref this command has yet to create starts from what is checked out now.
            revs.append(_commit_id(push.repo, source) or "HEAD")
        elif refspec.endswith(":"):
            revs.append("--branches")
    return revs if push.refspecs or revs else ["HEAD"]


def _commit_id(repo: Path, rev: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
        capture_output=True,
        text=True,
        timeout=15,
    ).stdout.strip()


def _outgoing_commits(push: Push) -> list[str]:
    revs = _source_revs(push)
    if not revs:
        return []
    done = subprocess.run(
        ["git", "-C", str(push.repo), "rev-list", *revs, "--not", f"--remotes={push.remote}"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return done.stdout.split() if done.returncode == 0 else []


def _format_problems(problems: list[str]) -> str:
    return "publish check blocked:\n" + "\n".join(f"- {p}" for p in problems[:20])


def _inspect_gh(command: str, cwd: Path, terms: tuple[set[str], set[str]], shell: Shell) -> list[str]:
    repo_match = REPO_FLAG.search(command)
    slug = repo_match.group(1) if repo_match else _remote_slug(cwd, "origin")
    payloads = [("command", command), *_extract_body_files(command, cwd, shell)]
    problems: list[str] = []
    for label, text in payloads:
        problems.extend(scan_text_secrets(text))
    if not is_private_slug(slug):
        wanted = _privacy_patterns(terms, _git_author(cwd))
        for label, text in payloads:
            problems.extend(_text_privacy_hits(text, wanted, label))
    return problems


def _inspect_git_push(push: Push, terms: tuple[set[str], set[str]]) -> list[str]:
    repo = push.repo
    commits = _filter_own_commits(repo, _outgoing_commits(push))
    if not commits:
        return []
    problems = list(scan_commits_secrets(repo, commits))
    if not is_private_slug(_remote_slug(repo, push.remote)):
        mod = _load_publish_module(_chezmoi_repo_root())
        wanted = [*mod.patterns(terms, _git_author(repo)), *_local_path_patterns(terms, mod.PUBLIC_USERS)]
        with _chdir(repo):
            for commit in commits:
                problems.extend(mod.findings(commit, wanted))
    return problems


def inspect_command(command: str, cwd: str | None, shell: Shell | None = None) -> str | None:
    if not command or not _is_publish_command(command):
        return None
    work_dir = Path(cwd) if cwd else Path.cwd()
    shell = shell or native_shell()
    try:
        terms = load_terms()
        problems: list[str] = []
        if _is_gh_publish(command):
            problems.extend(_inspect_gh(command, work_dir, terms, shell))
        for push in _parse_pushes(command, work_dir, shell):
            problems.extend(_inspect_git_push(push, terms))
    except Exception as error:
        return f"publish check failed closed: {error}"
    return _format_problems(problems) if problems else None


def agy(event: dict) -> dict | None:
    tool_call = event.get("toolCall") or {}
    if tool_call.get("name") != "run_command":
        return None
    command = (tool_call.get("args") or {}).get("CommandLine") or ""
    if reason := inspect_command(command, event.get("cwd")):
        return {"decision": "deny", "reason": reason}
    return None


def _shell_reason(event: dict, tool_names: tuple[str, ...]) -> str | None:
    tool_name = event.get("tool_name")
    if tool_name not in tool_names:
        return None
    command = (event.get("tool_input") or {}).get("command") or ""
    return inspect_command(command, event.get("cwd"), tool_shell(tool_name))


def claude(event: dict) -> dict | None:
    if reason := _shell_reason(event, ("Bash", "PowerShell")):
        return {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "deny",
                "permissionDecisionReason": reason,
            }
        }
    return None


def pi(event: dict) -> dict | None:
    if reason := _shell_reason(event, ("bash", "powershell")):
        return {"block": True, "reason": reason}
    return None


ADAPTERS = {"claude": claude, "codex": claude, "agy": agy, "pi": pi}


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[1] not in ADAPTERS:
        print(__doc__, file=sys.stderr)
        return 0 if argv[1:] in (["-h"], ["--help"]) else 1
    try:
        event = json.loads(sys.stdin.buffer.read().decode("utf-8") or "{}")
        output = ADAPTERS[argv[1]](event)
    except Exception:
        return 0
    if output is not None:
        sys.stdout.write(json.dumps(output))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
