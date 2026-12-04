#!/usr/bin/env python3

import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.request


Runner = Callable[..., Any]
Fetcher = Callable[[str, str, str], bytes]

# Skills installed from the same package link into that package's docs/ tree,
# for example ../../docs/harness/claude-code.md. Only the skills/ directory is
# installed by the CLI, so those links break unless the docs come along.
LINK_TARGET = re.compile(r"\]\((\.[^)\s#]+)")
INTERNET_TIMEOUT_SECONDS = 60


def _load_skill_names(lock_path: Path) -> List[str]:
    data: Dict[str, Any] = json.loads(lock_path.read_text(encoding="utf-8"))
    skills = data.get("skills")
    if not isinstance(skills, dict):
        raise RuntimeError(f"invalid skills lock: {lock_path}")

    names = sorted(skills)
    for name in names:
        if not isinstance(name, str) or Path(name).name != name or name in {"", "."}:
            raise RuntimeError(f"invalid skill name in lock: {name!r}")
    return names


def _load_manual_names(manual_path: Path, declared: List[str]) -> List[str]:
    if not manual_path.is_file():
        return []
    names = json.loads(manual_path.read_text(encoding="utf-8"))
    unknown = [name for name in names if name not in declared]
    if unknown:
        raise RuntimeError(f"manual skills missing from the lock: {', '.join(unknown)}")
    return names


def _hide_from_model(skill: Path) -> None:
    # Claude Code and pi read the frontmatter flag; Codex reads agents/openai.yaml.
    skill_file = skill / "SKILL.md"
    text = skill_file.read_text(encoding="utf-8")
    flag = "disable-model-invocation: true"
    if flag not in text:
        head, separator, rest = text.partition("\n")
        skill_file.write_text(f"{head}{separator}{flag}\n{rest}", encoding="utf-8")
    policy = skill / "agents/openai.yaml"
    policy.parent.mkdir(exist_ok=True)
    policy.write_text("policy:\n  allow_implicit_invocation: false\n", encoding="utf-8")


def _remove_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _replace_directory(source: Path, target: Path) -> None:
    incoming = target.parent / f".{target.name}.chezmoi-new"
    backup = target.parent / f".{target.name}.chezmoi-old"
    _remove_path(incoming)
    _remove_path(backup)
    shutil.copytree(source, incoming, symlinks=True)

    had_target = target.exists() or target.is_symlink()
    if had_target:
        target.rename(backup)
    try:
        incoming.rename(target)
    except Exception:
        if had_target:
            backup.rename(target)
        raise
    finally:
        _remove_path(incoming)
    _remove_path(backup)


def _docs_targets(
    lock_path: Path, staged: Path, names: List[str], installed_root: Path
) -> List[Tuple[str, str, str, str]]:
    """Return (repository, commit, repository path, ~/.agents path) tuples."""
    data: Dict[str, Any] = json.loads(lock_path.read_text(encoding="utf-8"))
    skills = data.get("skills")
    if not isinstance(skills, dict):
        raise RuntimeError(f"invalid skills lock: {lock_path}")

    targets: List[Tuple[str, str, str, str]] = []
    seen = set()
    for name in names:
        entry = skills[name]
        skill_path = entry.get("skillPath") or ""
        source = entry.get("source") or ""
        commit = entry.get("commit") or ""
        if "/" not in source or not commit:
            continue
        skill_dir = staged / name
        for markdown in skill_dir.rglob("*.md"):
            relative = markdown.relative_to(skill_dir).as_posix()
            source_dir = posixpath.join(
                posixpath.dirname(skill_path), posixpath.dirname(relative)
            )
            install_dir = posixpath.join("skills", name, posixpath.dirname(relative))
            text = markdown.read_text(encoding="utf-8", errors="replace")
            for link in LINK_TARGET.findall(text):
                if not link.startswith("../"):
                    continue
                installed = posixpath.normpath(posixpath.join(install_dir, link))
                if installed.startswith(".."):
                    raise RuntimeError(
                        f"link escapes the skills directory in {name}: {link}"
                    )
                if not installed.startswith("docs/"):
                    if not (installed_root / installed).exists():
                        print(
                            f"link target is not installed: {name} -> {link}",
                            file=sys.stderr,
                        )
                    continue
                target = posixpath.normpath(posixpath.join(source_dir, link))
                key = (source, commit, target)
                if key in seen:
                    continue
                seen.add(key)
                targets.append((source, commit, target, installed))
    return targets


DOCS_HOSTS = (
    "https://raw.githubusercontent.com/{source}/{commit}/{path}",
    "https://cdn.jsdelivr.net/gh/{source}@{commit}/{path}",
)


def _download(source: str, commit: str, path: str) -> bytes:
    failures: List[str] = []
    for host in DOCS_HOSTS:
        url = host.format(source=source, commit=commit, path=path)
        request = urllib.request.Request(
            url, headers={"User-Agent": "chezmoi-agent-skills"}
        )
        try:
            with urllib.request.urlopen(
                request, timeout=INTERNET_TIMEOUT_SECONDS
            ) as response:
                return response.read()
        except OSError as error:
            failures.append(f"{url}: {error}")
    raise RuntimeError(f"cannot download {path}\n" + "\n".join(failures))


def _stage_docs(
    lock_path: Path,
    staged: Path,
    names: List[str],
    destination: Path,
    fetch: Fetcher,
) -> None:
    # Fetch everything before writing, so a failed download leaves the
    # installed docs untouched.
    downloads = [
        (installed, fetch(source, commit, path))
        for source, commit, path, installed in _docs_targets(
            lock_path, staged, names, destination
        )
    ]
    for installed, content in downloads:
        target = destination / installed
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


def _find_npx(home: Optional[Path] = None) -> Optional[str]:
    root = home or Path.home()
    entries: List[str] = []
    if sys.platform == "win32":
        local_appdata = Path(os.environ.get("LOCALAPPDATA") or (root / "AppData/Local"))
        entries.extend([
            str(local_appdata / "mise/shims"),
            str(root / "scoop/shims"),
        ])
    else:
        entries.extend([
            str(root / ".local/share/mise/shims"),
            str(root / ".local/bin"),
        ])
        if sys.platform == "darwin":
            entries.extend([
                "/opt/zerobrew/prefix/bin",
                "/opt/zerobrew/bin",
                "/opt/homebrew/bin",
                "/usr/local/bin",
            ])

    sep = ";" if sys.platform == "win32" else ":"
    raw_path = os.environ.get("PATH", "")
    for part in raw_path.split(sep):
        if not part:
            continue
        if sys.platform != "win32" and part.startswith("/mnt/"):
            # WSL appends Windows folders under /mnt; a Windows npx there cannot find a Linux node.
            continue
        entries.append(part)

    return shutil.which("npx", path=sep.join(dict.fromkeys(entries)))


ATTEMPTS = 3
RETRY_DELAY_SECONDS = 60


def _run_with_retry(runner: Runner, command: List[str], stage: Path) -> None:
    # The skills CLI clones a repo once per skill, so GitHub answers 429 on big installs.
    for attempt in range(ATTEMPTS):
        try:
            runner(command, cwd=stage, check=True)
            return
        except subprocess.CalledProcessError:
            if attempt == ATTEMPTS - 1:
                raise
            time.sleep(RETRY_DELAY_SECONDS)


def install_skills(
    home: Path,
    npx_path: Optional[str] = None,
    runner: Runner = subprocess.run,
    fetch: Fetcher = _download,
) -> None:
    lock_path = home / ".agents/skills-lock.json"
    names = _load_skill_names(lock_path)
    manual = _load_manual_names(home / ".agents/manual-skills.json", names)
    npx = npx_path or _find_npx(home)
    if npx is None:
        raise SystemExit("npx is required to install agent skills; run chezmoi apply "
                         "from a shell that has Node on PATH")

    with tempfile.TemporaryDirectory(prefix="agent-skills-") as directory:
        stage = Path(directory)
        shutil.copy2(lock_path, stage / "skills-lock.json")
        _run_with_retry(runner, [npx, "--yes", "skills", "experimental_install"], stage)

        staged_skills = stage / ".agents/skills"
        missing = [name for name in names if not (staged_skills / name).is_dir()]
        if missing:
            missing_list = ", ".join(missing)
            raise RuntimeError(f"installer did not stage declared skills: {missing_list}")

        for name in manual:
            _hide_from_model(staged_skills / name)

        _stage_docs(lock_path, staged_skills, names, home / ".agents", fetch)

        destination = home / ".agents/skills"
        destination.mkdir(parents=True, exist_ok=True)
        for name in names:
            _replace_directory(staged_skills / name, destination / name)


if __name__ == "__main__":
    install_skills(Path.home())
