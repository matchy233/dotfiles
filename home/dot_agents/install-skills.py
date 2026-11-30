#!/usr/bin/env python3

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from typing import Any, Callable, Dict, List, Optional


Runner = Callable[..., Any]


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

        destination = home / ".agents/skills"
        destination.mkdir(parents=True, exist_ok=True)
        for name in names:
            _replace_directory(staged_skills / name, destination / name)


if __name__ == "__main__":
    install_skills(Path.home())
