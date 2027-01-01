"""Refuse a push that would publish a device name, ssh login, tailnet address or secret,
or leave CRLF line endings inside an encrypted text file.

The names come from the encrypted host list and ~/.ssh, so none are written here.
git passes the remote name as the first argument and one
`<local ref> <local sha> <remote ref> <remote sha>` line per ref on stdin.
"""

import json
from pathlib import Path
import re
import socket
import subprocess
import sys
from typing import TextIO

HOSTS_FILE = "home/.encrypted/paseo-hosts.json.age"
SSH_FILES = ("config", "config.local", "config.wsl")
PUBLIC_HOSTS = {"127.0.0.1", "localhost", "github.com"}
# Generic logins used by git forges, CI, containers, and VM templates.
PUBLIC_USERS = {"git", "root", "user", "runner", "ubuntu", "agent"}
# 100.64.0.0/24 is left for made-up addresses in tests.
TAILNET = re.compile(
    r"\b100\.(?!64\.0\.)(?:6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}\b"
)
CONNECTION = re.compile(r"ssh://(?:(?P<user>[^@/]+)@)?(?P<host>[^:/?]+)")
ARMOR = re.compile(r"-----(BEGIN|END) AGE ENCRYPTED FILE-----|[A-Za-z0-9+/]+={0,2}")

Terms = tuple[set[str], set[str]]


def run(*args: str) -> str:
    return subprocess.run(
        list(args),
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        check=True,
        timeout=120,
    ).stdout


def output_bytes(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(
        list(args), input=data, capture_output=True, check=True, timeout=120
    ).stdout


def decrypt(data: bytes) -> bytes:
    return output_bytes("chezmoi", "decrypt", data=data)


def host_list_terms(data: dict) -> Terms:
    names, users = set(data.get("privateNames", [])), set()
    for host in data["paseoHosts"]:
        names.update([host["label"], *host.get("formerLabels", [])])
        names.update(filter(None, [host.get("machine")]))
        found = CONNECTION.match(host["connection"])
        if found:
            names.add(found["host"])
            users.update(filter(None, [found["user"]]))
    return names, users


def ssh_config_terms(text: str) -> Terms:
    names, users = set(), set()
    for line in text.splitlines():
        words = line.replace("=", " ").split()
        if not words:
            continue
        key, values = words[0].lower(), words[1:]
        if key in ("host", "hostname"):
            names.update(value for value in values if not set("*?!%") & set(value))
        elif key == "user":
            users.update(values)
    return names, users


def private_terms(root: Path) -> Terms:
    listed = json.loads(run("chezmoi", "decrypt", str(root / HOSTS_FILE)))
    names, users = host_list_terms(listed)
    for name in SSH_FILES:
        path = Path.home() / ".ssh" / name
        if path.exists():
            more_names, more_users = ssh_config_terms(path.read_text(encoding="utf-8"))
            names |= more_names
            users |= more_users
    names.add(socket.gethostname())
    return names - PUBLIC_HOSTS, users - PUBLIC_USERS


def whole(term: str) -> str:
    return rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])"


def patterns(terms: Terms, author: str) -> list[re.Pattern[str]]:
    names, users = terms
    found = [TAILNET]
    found += [re.compile(whole(name), re.IGNORECASE) for name in sorted(names)]
    for user in sorted(users):
        login = re.escape(user)
        pattern = rf"(?<![\w.-]){login}@|\bUser[ \t]+{login}\b"
        # A login that begins the public author name cannot be hidden on its own.
        if not author.lower().startswith(user.lower()):
            pattern += "|" + whole(user)
        found.append(re.compile(pattern))
    return found


def added_lines(commit: str) -> list[tuple[str, str]]:
    """Return (path, line) for every line the commit adds."""
    patch = run(
        "git",
        "show",
        "--format=",
        "--unified=0",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--diff-merges=first-parent",
        commit,
    )
    lines, path, in_hunk = [], "", False
    for line in patch.split("\n"):
        if line.startswith("diff --git "):
            in_hunk = False
        elif line.startswith("@@"):
            in_hunk = True
        elif not in_hunk and line.startswith("+++ "):
            path = line[4:].removeprefix("b/").rstrip("\t")
        elif in_hunk and line.startswith("+"):
            lines.append((path, line[1:]))
    return lines


def published_text(commit: str) -> list[tuple[str, str]]:
    """Return (place, text) for everything the commit would make public."""
    message = run("git", "log", "-1", "--format=%B", commit)
    paths = run("git", "show", "--format=", "--name-only", commit).splitlines()
    content = [
        (path, line)
        for path, line in added_lines(commit)
        if not (path.endswith(".age") and ARMOR.fullmatch(line))
    ]
    return [
        ("commit message", message),
        *(("file name", path) for path in paths),
        *content,
    ]


def findings(commit: str, wanted: list[re.Pattern[str]]) -> list[str]:
    short = run("git", "rev-parse", "--short", commit).strip()
    return sorted(
        {
            f"{short} {place}: {match.group()}"
            for place, text in published_text(commit)
            for pattern in wanted
            for match in pattern.finditer(text)
        }
    )


GITLEAKS = "gitleaks"
# gitleaks exits 1 on its own errors too, so leaks get a code of their own.
LEAKS_FOUND = 42
# Keep each `--log-opts` argument well under Windows' 32,767-char CreateProcess limit.
GITLEAKS_BATCH_SIZE = 100
ANSI = re.compile(r"\x1b\[[0-9;]*m")
GITLEAKS_ERROR = re.compile(r"^\S+ (ERR|FTL) ", re.MULTILINE)


def _secret_findings_batch(commits: list[str]) -> list[str]:
    # `detect --log-opts` is the form both Ubuntu's gitleaks 8.16 and current releases accept.
    done = subprocess.run(
        [
            GITLEAKS,
            "detect",
            "--no-banner",
            "--redact",
            "--verbose",
            f"--exit-code={LEAKS_FOUND}",
            "--log-opts",
            " ".join(["--no-walk", *commits]),
        ],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    if done.returncode == LEAKS_FOUND:
        lines = [line for line in done.stdout.splitlines() if line.strip()]
        if not lines:
            lines = [line for line in done.stderr.splitlines() if line.strip()]
        return lines or [f"gitleaks reported secrets (exit {LEAKS_FOUND})"]
    # When git fails, gitleaks logs ERR, scans nothing and still exits 0.
    if done.returncode or GITLEAKS_ERROR.search(ANSI.sub("", done.stderr)):
        raise subprocess.CalledProcessError(
            done.returncode, done.args, done.stdout, done.stderr
        )
    return []


def secret_findings(commits: list[str]) -> list[str]:
    """Return gitleaks' redacted report lines for secrets added by these commits."""
    found: list[str] = []
    for i in range(0, len(commits), GITLEAKS_BATCH_SIZE):
        found.extend(_secret_findings_batch(commits[i : i + GITLEAKS_BATCH_SIZE]))
    return found


def pushed_tips(updates: TextIO) -> list[str]:
    shas = (update.split()[1] for update in updates)
    return [sha for sha in shas if set(sha) != {"0"}]


def outgoing(remote: str, tips: list[str]) -> list[str]:
    commits: list[str] = []
    for tip in tips:
        commits += run("git", "rev-list", tip, "--not", f"--remotes={remote}").split()
    return list(dict.fromkeys(commits))


def git_paths(*args: str) -> set[str]:
    return set(output_bytes("git", *args).decode().split("\0")) - {""}


def crlf_findings(commits: list[str], tips: list[str]) -> list[str]:
    """Check the encrypted files these commits touch, as each tip leaves them.

    git cannot normalize line endings inside ciphertext, so neither
    core.autocrlf nor .gitattributes reaches them.
    """
    touched: set[str] = set()
    for commit in commits:
        touched |= git_paths(
            "show", "--format=", "--name-only", "-z", "--diff-merges=first-parent", commit
        )
    problems = []
    for tip in tips:
        kept = git_paths("ls-tree", "-r", "--name-only", "-z", tip) & touched
        for path in sorted(name for name in kept if name.endswith(".age")):
            plain = decrypt(output_bytes("git", "cat-file", "blob", f"{tip}:{path}"))
            if b"\r\n" in plain and b"\0" not in plain:
                problems.append(f"{path}: decrypted text has CRLF line endings; re-encrypt it with LF")
    return problems


def _valid_invocation(argv: list[str], updates: TextIO) -> bool:
    return bool(argv) and len(argv) <= 2 and ".." not in argv[0] and not updates.isatty()


def main(argv: list[str], updates: TextIO) -> int:
    if not _valid_invocation(argv, updates):
        print(
            "usage: check_publish.py <remote> [<url>]  (reads '<local-ref> <local-sha> <remote-ref> <remote-sha>' from stdin)",
            file=sys.stderr,
        )
        return 2
    tips = pushed_tips(updates)
    commits = outgoing(argv[0], tips)
    if not commits:
        return 0
    try:
        root = Path(run("git", "rev-parse", "--show-toplevel").strip())
        terms = private_terms(root)
        line_endings = crlf_findings(commits, tips)
    except (OSError, subprocess.CalledProcessError, ValueError) as error:
        detail = getattr(error, "stderr", None) or error
        print(f"pre-push: cannot read the private names or encrypted files, refusing to push: {detail}")
        return 1
    try:
        leaks = secret_findings(commits)
    except (OSError, subprocess.CalledProcessError) as error:
        detail = getattr(error, "stderr", None) or error
        print(f"pre-push: cannot scan for secrets with gitleaks, refusing to push: {detail}")
        return 1
    wanted = patterns(terms, run("git", "config", "user.name").strip())
    problems = [line for commit in commits for line in findings(commit, wanted)]
    problems += leaks + line_endings
    for line in problems:
        print(f"pre-push: {line}")
    if problems:
        print("pre-push: this repository is public; fix these and push again.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], sys.stdin))
