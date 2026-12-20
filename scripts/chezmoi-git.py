#!/usr/bin/env python3
"""Git wrapper for chezmoi that prefixes `git pull` output with the repo name.

Configured via `[git] command` in chezmoi.toml so it only affects chezmoi's
own git calls and never changes normal `git` usage elsewhere.
"""

from __future__ import annotations

from pathlib import Path
import shutil
import subprocess
import sys
import threading

GLOBAL_OPTS_WITH_VALUE = frozenset(
    {
        "-C",
        "-c",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--config-env",
        "--super-prefix",
    }
)


def parse_subcommand_and_dir(args: list[str], cwd: Path) -> tuple[str | None, Path]:
    repo_dir = cwd
    i = 0
    while i < len(args):
        arg = args[i]
        if arg == "--":
            return None, repo_dir
        if arg == "-C" and i + 1 < len(args):
            repo_dir = (repo_dir / args[i + 1]).resolve()
            i += 2
            continue
        if arg.startswith("-C") and len(arg) > 2:
            repo_dir = (repo_dir / arg[2:]).resolve()
            i += 1
            continue
        if arg in GLOBAL_OPTS_WITH_VALUE and i + 1 < len(args):
            i += 2
            continue
        if arg.startswith("-"):
            i += 1
            continue
        return arg, repo_dir
    return None, repo_dir


def repo_name_from_url(url: str) -> str:
    cleaned = url.strip().rstrip("/")
    if cleaned.endswith(".git"):
        cleaned = cleaned[:-4]
    tail = cleaned.rsplit("/", 1)[-1].rsplit(":", 1)[-1]
    return tail


def repo_label(git: str, repo_dir: Path) -> str:
    result = subprocess.run(
        [git, "-C", str(repo_dir), "remote", "get-url", "origin"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if result.returncode == 0 and result.stdout.strip():
        name = repo_name_from_url(result.stdout)
        if name:
            return name
    return repo_dir.name


def run_labeled(git: str, args: list[str], label: str) -> int:
    proc = subprocess.Popen(
        [git, *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    write_lock = threading.Lock()

    def forward(src, dst) -> None:
        assert src is not None
        for line in src:
            with write_lock:
                dst.write(f"[{label}]: {line}" if line.strip() else line)
                dst.flush()

    err_thread = threading.Thread(
        target=forward,
        args=(proc.stderr, sys.stderr),
        daemon=True,
    )
    err_thread.start()
    forward(proc.stdout, sys.stdout)
    err_thread.join()
    return proc.wait()


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    git = shutil.which("git")
    if not git:
        print("chezmoi-git: git not found in PATH", file=sys.stderr)
        return 127

    subcommand, repo_dir = parse_subcommand_and_dir(args, Path.cwd())
    if subcommand != "pull":
        return subprocess.run([git, *args]).returncode

    label = repo_label(git, repo_dir)
    return run_labeled(git, args, label)


if __name__ == "__main__":
    raise SystemExit(main())
