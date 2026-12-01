#!/usr/bin/env python3

import json
import os
from pathlib import Path
import posixpath
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import urllib.request


Runner = Callable[..., Any]
Fetcher = Callable[[str, Path], None]

# Skills installed from the same package share its docs/ tree, and their
# SKILL.md files link into it, for example ../../docs/harness/claude-code.md.
# Only the skills/ directory is installed by the CLI, so those links break
# unless the docs tree comes along.
LINK_TARGET = re.compile(r"\]\((\.[^)\s#]+)")
INTERNET_TIMEOUT_SECONDS = 300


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


def _links_to_docs(skill_dir: Path, upstream_dir: str, root: str) -> bool:
    for markdown in skill_dir.rglob("*.md"):
        relative = markdown.relative_to(skill_dir).as_posix()
        source_dir = posixpath.join(upstream_dir, posixpath.dirname(relative))
        text = markdown.read_text(encoding="utf-8", errors="replace")
        for link in LINK_TARGET.findall(text):
            if not link.startswith("../"):
                continue
            target = posixpath.normpath(posixpath.join(source_dir, link))
            inside = target[len(root) + 1:] if root else target
            if inside.startswith("docs/"):
                return True
    return False


def _skill_packages(
    lock_path: Path, staged: Path, names: List[str]
) -> List[Tuple[str, str, str]]:
    """Return (repository, commit, package root) for skills that link to docs."""
    data: Dict[str, Any] = json.loads(lock_path.read_text(encoding="utf-8"))
    skills = data.get("skills")
    if not isinstance(skills, dict):
        raise RuntimeError(f"invalid skills lock: {lock_path}")

    packages: List[Tuple[str, str, str]] = []
    for name in names:
        entry = skills[name]
        skill_path = entry.get("skillPath") or ""
        parts = skill_path.split("/")
        source = entry.get("source") or ""
        commit = entry.get("commit") or ""
        if "skills" not in parts or "/" not in source or not commit:
            continue
        root = "/".join(parts[:parts.index("skills")])
        if not _links_to_docs(staged / name, posixpath.dirname(skill_path), root):
            continue
        package = (source, commit, root)
        if package not in packages:
            packages.append(package)
    return packages


def _archive_relative_path(name: str, prefix: str) -> Optional[str]:
    # codeload tarballs nest everything under <repository>-<commit>/.
    parts = name.split("/")
    if len(parts) < 2:
        return None
    rest = "/".join(parts[1:])
    if not rest.startswith(prefix):
        return None
    relative = posixpath.normpath(rest[len(prefix):])
    if relative in {"", "."} or relative.startswith("../") or relative.startswith("/"):
        raise RuntimeError(f"unsafe docs path in {name!r}")
    return relative


def _download(url: str, destination: Path) -> None:
    request = urllib.request.Request(
        url, headers={"User-Agent": "chezmoi-agent-skills"}
    )
    with urllib.request.urlopen(request, timeout=INTERNET_TIMEOUT_SECONDS) as response:
        with open(destination, "wb") as archive:
            shutil.copyfileobj(response, archive)


def _stage_docs(
    packages: List[Tuple[str, str, str]],
    staging: Path,
    workdir: Path,
    fetch: Fetcher,
) -> None:
    owners: Dict[str, str] = {}
    for source, commit, root in packages:
        archive = workdir / f"{source.replace('/', '-')}-{commit}.tar.gz"
        fetch(f"https://codeload.github.com/{source}/tar.gz/{commit}", archive)
        prefix = f"{root}/docs/" if root else "docs/"
        owner = f"{source}@{commit}"
        with tarfile.open(archive, "r:gz") as tarball:
            for member in tarball:
                if not member.isfile():
                    continue
                relative = _archive_relative_path(member.name, prefix)
                if relative is None:
                    continue
                if owners.get(relative, owner) != owner:
                    raise RuntimeError(
                        f"docs conflict at {relative}: {owners[relative]} and {owner}"
                    )
                owners[relative] = owner
                content = tarball.extractfile(member)
                if content is None:
                    continue
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(content.read())


def _find_npx() -> Optional[str]:
    path = os.environ.get("PATH", "")
    if sys.platform != "win32":
        # WSL appends Windows folders under /mnt; a Windows npx there cannot find a Linux node.
        path = ":".join(d for d in path.split(":") if not d.startswith("/mnt/"))
    return shutil.which("npx", path=path)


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
    npx = npx_path or _find_npx()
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

        staged_docs = stage / ".agents/docs"
        _stage_docs(
            _skill_packages(lock_path, staged_skills, names), staged_docs, stage, fetch
        )

        destination = home / ".agents/skills"
        destination.mkdir(parents=True, exist_ok=True)
        for name in names:
            _replace_directory(staged_skills / name, destination / name)
        if staged_docs.is_dir():
            _replace_directory(staged_docs, home / ".agents/docs")


if __name__ == "__main__":
    install_skills(Path.home())
