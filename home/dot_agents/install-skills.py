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
FRONTMATTER_KEY = re.compile(
    r"""^(?:disable-model-invocation|"disable-model-invocation"|'disable-model-invocation')[ \t]*:"""
)
POLICY_HEADER = re.compile(r"^policy[ \t]*:(.*)$")
_POLICY_KEY_NAME = (
    r"""(?:allow_implicit_invocation|"allow_implicit_invocation"|'allow_implicit_invocation')"""
)
POLICY_KEY = re.compile(rf"^([ \t]+){_POLICY_KEY_NAME}[ \t]*:")
FLOW_POLICY_KEY = re.compile(rf"^{_POLICY_KEY_NAME}[ \t]*:")
FLOW_TOKEN = re.compile(
    r'"(?:\\.|[^"\\])*"|\'(?:\'\'|[^\'])*\'|[{}[\],]|(?:^|(?<=[ \t]))#[^\r\n]*'
)
TOP_LEVEL_KEY = re.compile(r"^[^\s#]")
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


def _split_frontmatter(lines: List[str]) -> Optional[Tuple[List[str], int]]:
    if not lines or lines[0].rstrip(" \t\r\n") != "---":
        return None
    for index in range(1, len(lines)):
        if lines[index].rstrip(" \t\r\n") in {"---", "..."}:
            return lines[1:index], index
    return None


def _set_frontmatter_flag(text: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    flag_line = f"disable-model-invocation: true{newline}"
    lines = text.splitlines(keepends=True)
    parsed = _split_frontmatter(lines)
    if parsed is None:
        if not text:
            return f"---{newline}{flag_line}---{newline}"
        return f"---{newline}{flag_line}---{newline}{newline}{text}"
    fm_lines, close_idx = parsed
    updated: List[str] = []
    replaced = False
    for line in fm_lines:
        if FRONTMATTER_KEY.match(line):
            if not replaced:
                updated.append(flag_line)
                replaced = True
        else:
            updated.append(line)
    if not replaced:
        updated.append(flag_line)
    return "".join([lines[0], *updated, *lines[close_idx:]])


def _find_policy_span(lines: List[str]) -> Optional[Tuple[int, int]]:
    for start, line in enumerate(lines):
        if POLICY_HEADER.match(line):
            end = start + 1
            while end < len(lines) and not TOP_LEVEL_KEY.match(lines[end]):
                end += 1
            return start, end
    return None


def _block_indent(body: List[str]) -> str:
    for line in body:
        stripped = line.lstrip(" \t")
        if stripped.strip() and not stripped.startswith("#"):
            return line[: len(line) - len(stripped)] or "  "
    return "  "


def _insert_policy_flag(body: List[str], indent: str, newline: str) -> List[str]:
    insert_at = len(body)
    while insert_at > 0 and not body[insert_at - 1].strip():
        insert_at -= 1
    return [
        *body[:insert_at],
        f"{indent}allow_implicit_invocation: false{newline}",
        *body[insert_at:],
    ]


def _strip_flow_comment(text: str) -> Tuple[str, str]:
    for match in FLOW_TOKEN.finditer(text):
        if match.group(0).startswith("#"):
            return text[: match.start()].rstrip(), text[match.start() :]
    return text.rstrip(), ""


def _split_flow_entries(inner: str) -> List[str]:
    entries: List[str] = []
    depth = 0
    start = 0
    for match in FLOW_TOKEN.finditer(inner):
        token = match.group(0)
        if token in {"{", "["}:
            depth += 1
        elif token in {"}", "]"}:
            depth -= 1
        elif token == "," and depth == 0:
            entries.append(inner[start : match.start()].strip())
            start = match.end()
    entries.append(inner[start:].strip())
    return [entry for entry in entries if entry]


def _update_flow_policy(rest: str, newline: str) -> Optional[str]:
    code, comment = _strip_flow_comment(rest)
    if not (code.startswith("{") and code.endswith("}")):
        return None
    updated: List[str] = []
    replaced = False
    for entry in _split_flow_entries(code[1:-1]):
        if FLOW_POLICY_KEY.match(entry):
            if not replaced:
                updated.append("allow_implicit_invocation: false")
                replaced = True
        else:
            updated.append(entry)
    if not replaced:
        updated.append("allow_implicit_invocation: false")
    suffix = f" {comment}" if comment else ""
    return f"policy: {{{', '.join(updated)}}}{suffix}{newline}"


def _update_policy_block(block: List[str], newline: str) -> List[str]:
    match = POLICY_HEADER.match(block[0])
    rest = match.group(1).strip() if match else ""
    if rest not in {"", "{}", "null", "~"}:
        flow_header = _update_flow_policy(rest, newline)
        if flow_header is not None:
            return [flow_header, *block[1:]]
    header = f"policy:{newline}" if rest in {"{}", "null", "~"} else block[0]
    body = block[1:]
    child_indent = _block_indent(body)
    updated: List[str] = []
    replaced = False
    for line in body:
        key_match = POLICY_KEY.match(line)
        if key_match and key_match.group(1) == child_indent:
            if not replaced:
                updated.append(
                    f"{child_indent}allow_implicit_invocation: false{newline}"
                )
                replaced = True
        else:
            updated.append(line)
    if not replaced:
        updated = _insert_policy_flag(updated, child_indent, newline)
    return [header, *updated]


def _set_openai_policy(text: str) -> str:
    newline = "\r\n" if "\r\n" in text else "\n"
    default_block = f"policy:{newline}  allow_implicit_invocation: false{newline}"
    if not text.strip():
        return default_block
    normalized = text if text.endswith(("\n", "\r\n")) else f"{text}{newline}"
    lines = normalized.splitlines(keepends=True)
    span = _find_policy_span(lines)
    if span is None:
        return f"{normalized}{default_block}"
    start, end = span
    return "".join(
        [*lines[:start], *_update_policy_block(lines[start:end], newline), *lines[end:]]
    )


def _hide_from_model(skill: Path) -> None:
    # Claude Code and pi read the frontmatter flag; Codex reads agents/openai.yaml.
    skill_file = skill / "SKILL.md"
    text = skill_file.read_text(encoding="utf-8")
    skill_file.write_text(_set_frontmatter_flag(text), encoding="utf-8")
    policy = skill / "agents/openai.yaml"
    policy.parent.mkdir(exist_ok=True)
    existing = policy.read_text(encoding="utf-8") if policy.is_file() else ""
    policy.write_text(_set_openai_policy(existing), encoding="utf-8")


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


def _preferred_npx_dirs(root: Path) -> List[str]:
    if sys.platform == "win32":
        local_appdata = Path(os.environ.get("LOCALAPPDATA") or (root / "AppData/Local"))
        return [str(local_appdata / "mise/shims"), str(root / "scoop/shims")]
    dirs = [str(root / ".local/share/mise/shims"), str(root / ".local/bin")]
    if sys.platform == "darwin":
        dirs.extend([
            "/opt/zerobrew/bin",
            "/usr/local/bin",
        ])
    return dirs


def _find_npx(home: Optional[Path] = None) -> Optional[str]:
    root = home or Path.home()
    entries = _preferred_npx_dirs(root)
    sep = ";" if sys.platform == "win32" else ":"
    for part in os.environ.get("PATH", "").split(sep):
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
